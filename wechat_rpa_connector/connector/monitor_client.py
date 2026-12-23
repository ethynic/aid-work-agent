"""监控器子进程管理：spawn vendored wx_monitor_v2（JSON 行模式），崩溃独立重启。

边界纪律（设计 §3.2）：监控器与连接器互不 import，只走 stdout JSON 行 + 状态文件。
"""

import logging
import os
import subprocess
import sys
import threading
import time
import json

from .config import VENDOR_DIR

log = logging.getLogger("wrc.monitor")

MONITOR_SCRIPT = VENDOR_DIR / "wx_monitor_v2.py"


class MonitorSupervisor:
    """每绑定一个实例；run() 阻塞在调用线程，stop() 由主线程触发。"""

    def __init__(self, bind_id, db_storage, keys_file, status_file,
                 restart_backoff_max=30.0, output_timeout_sec=120.0,
                 on_message=None, popen=None):
        self.bind_id = bind_id
        self.db_storage = db_storage
        self.keys_file = keys_file
        self.status_file = str(status_file)
        self.restart_backoff_max = restart_backoff_max
        self.output_timeout_sec = output_timeout_sec
        self.on_message = on_message  # callable(dict) 摄入回调
        self._popen_factory = popen or self._default_popen
        self._proc = None
        self._stop = threading.Event()
        self.restarts = 0
        self.last_exit_code = None
        self.last_output_ts = 0.0
        self.last_message_ts = 0.0
        self.messages_seen = 0

    def _default_popen(self, cmd, env):
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env)

    def _env(self):
        env = dict(os.environ)
        env["WX_MONITOR_JSON"] = "1"
        env["WX_MONITOR_STATUS_FILE"] = self.status_file
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def run(self):
        backoff = 1.0
        while not self._stop.is_set():
            cmd = [sys.executable, "-I", str(MONITOR_SCRIPT), self.db_storage, self.keys_file]
            log.info("monitor 启动 bind=%s cmd=%s", self.bind_id, cmd[:4] + ["..."])
            try:
                self._proc = self._popen_factory(cmd, self._env())
            except Exception as e:
                log.error("monitor 启动失败 bind=%s: %s", self.bind_id, e)
                self.last_exit_code = -1
            else:
                backoff = 1.0
                self._pump_output()
            if self._stop.is_set():
                break
            self.restarts += 1
            log.warning("monitor 退出 bind=%s exit=%s，%.1fs 后重启（第 %d 次）",
                        self.bind_id, self.last_exit_code, backoff, self.restarts)
            self._stop.wait(backoff)
            backoff = min(backoff * 2, self.restart_backoff_max)
        self._kill()

    def _pump_output(self):
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        for raw in proc.stdout:
            self.last_output_ts = time.time()
            self.last_message_ts = self.last_output_ts
            self.messages_seen += 1
            # 临时调试：泵循环收到的每一行（定位消息静默丢弃，修复后删除）
            log.info("临时调试 pump line bind=%s len=%s prefix=%r",
                     self.bind_id, len(raw), raw[:80])
            if self.on_message:
                try:
                    obj = json.loads(raw.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    # 临时调试：监控器行解析失败（定位 22:09 消息静默丢弃，修复后删除）
                    log.warning("临时调试 monitor 行 JSON 解析失败 bind=%s line=%r",
                                self.bind_id, raw[:120])
                    continue
                # 临时调试：解析结果类型与 kind
                log.info("临时调试 pump obj bind=%s type=%s kind=%r",
                         self.bind_id, type(obj).__name__,
                         obj.get("kind") if isinstance(obj, dict) else None)
                if isinstance(obj, dict) and obj.get("kind") == "msg":
                    try:
                        self.on_message(obj)
                    except Exception:
                        log.exception("on_message 回调异常 bind=%s", self.bind_id)
            if self._stop.is_set():
                break
        # stdout 关闭 = 进程即将退出
        self.last_exit_code = proc.wait()

    def stop(self, timeout=5.0):
        self._stop.set()
        self._kill(timeout)

    def _kill(self, timeout=5.0):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def output_stale(self) -> bool:
        """输出超时（监控器可能卡死）——心跳上报观测，不自动杀进程。"""
        if not self.alive():
            return False
        if self.last_output_ts == 0.0:
            return False
        return (time.time() - self.last_output_ts) > self.output_timeout_sec

    def read_status_file(self):
        """读取监控器状态文件（水位/近期会话/last_error）；不存在或损坏返回 None。"""
        try:
            with open(self.status_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
