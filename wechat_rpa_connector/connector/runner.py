"""绑定实例管理器与守护进程组装（设计 §3.4/§3.5）。

一个连接器进程 = 一台主机 = N 个绑定实例；每绑定实例：
  监控器子进程 ×1（崩溃独立重启）+ 攒批 flusher ×1 + 心跳 ×1。
自举：引导文件（bind_id+token）→ 平台首拉绑定详情 → 待连接 → 启用。
"""

import json
import logging
import os
import threading
import time

from . import bootstrap as bootstrap_mod
from .buffer import InboundBuffer
from .ingest import TargetFilter, message_from_monitor_obj
from .monitor_client import MonitorSupervisor
from .platform_client import PlatformClient, PlatformError
from .state import LocalState

log = logging.getLogger("wrc.runner")

ACCOUNT_VISIBLE_WINDOW_SEC = 900  # 目标近 15 分钟有消息视为 visible


class BindRuntime:
    def __init__(self, entry, settings, state: LocalState, client: PlatformClient,
                 connector_version="0"):
        self.entry = entry
        self.settings = settings
        self.state = state
        self.client = client
        self.bind_id = entry["bind_id"]
        self.token = entry["connector_token"]
        self.local = entry.get("local") or {}
        self.connector_version = connector_version

        self._targets_sig = None  # 监控对象列表签名（变化检测）
        self.detail = None
        self.target_filter = TargetFilter([])
        self.trigger_mode = ""
        self.poll_interval_sec = settings.default_poll_interval_sec
        self.disabled = False
        self.config_drift = False
        self.deleted = False
        self.stop_event = threading.Event()

        self.db_storage = self.local.get("db_storage") or ""
        self.account_wxid = self.local.get("account_wxid") or os.path.basename(
            self.db_storage.rstrip("/"))
        self.account_name = self.local.get("account_name") or ""
        # 媒体提取（M1）：db_storage + keys_file 齐备才启用；缺失/构造失败降级 None
        #（媒体消息走占位上报，不影响文本链路）
        self.media_extractor = self._build_media_extractor()

        status_file = settings.status_dir / ("monitor_%s.json" % self.bind_id)
        self.monitor = MonitorSupervisor(
            self.bind_id, self.db_storage, self.local.get("keys_file") or "",
            status_file, settings.monitor_restart_backoff_max,
            settings.monitor_output_timeout_sec, on_message=self._ingest)
        self.buffer = InboundBuffer(state, client, settings, self.bind_id, self.token)
        # 出站发送消费者（M3）：selkies desktop 配置在引导文件 local（连接器主机凭据）
        self.sender = self._build_sender(settings, client)
        self.threads = []
        self.last_heartbeat_ok = False

    def _build_sender(self, settings, client):
        from .sender import OutboundSender
        desktop = None
        base = self.local.get("desktop_api_base") or ""
        if base:
            from .sender import SelkiesDesktop, DockerClipboardOps
            from .logout import resolve_wechat_container
            # 图片粘贴通道（M1）：容器名走既有白名单解析（wechat-selkies-*），
            # 不在白名单时空串——send_image 会拒绝发送并按 failed 走熔断语义
            desktop = SelkiesDesktop(
                base, self.local.get("selkies_user") or "",
                self.local.get("selkies_password") or "",
                container_name=resolve_wechat_container(self.local),
                docker_ops=DockerClipboardOps())
        return OutboundSender(self.state, client, settings, self.bind_id, self.token,
                              self._resolve_chat_name, desktop=desktop)

    def _build_media_extractor(self):
        """媒体提取器（M1）：db_storage 与 keys_file 齐备才启用，失败降级 None。"""
        if not self.db_storage or not self.local.get("keys_file"):
            return None
        try:
            from .media_extract import MediaExtractor
            return MediaExtractor(self.db_storage, self.local["keys_file"])
        except Exception:
            log.exception("bind=%s 媒体提取器构造失败（媒体消息将按占位上报）", self.bind_id)
            return None

    def _resolve_chat_name(self, target_id: str) -> str:
        """target_id → 会话名（RPA 搜索定位用）：监控器实时名优先，绑定配置兜底。

        2026-12-25 真机：群改名后绑定配置里的旧名搜不到会话（input box not found），
        监控器 seen_chats 持续跟随 contact 昵称刷新，是最接近实时的会话名；
        监控器重启后静群会话可能缺席，回落绑定配置名。
        """
        chat_id = target_id.split(":", 1)[-1]
        status = self.monitor.read_status_file() or {}
        for c in status.get("chats") or []:
            if c.get("chat_id") == chat_id and c.get("chat_name"):
                return c["chat_name"]
        for t in self.target_filter.targets:
            if (t.get("chat_id") or "") == chat_id and t.get("chat_name"):
                return t["chat_name"]
        return chat_id

    # ---- 自举与配置下发消费 ----

    def fetch_detail(self):
        detail = self.client.fetch_bind_detail(self.bind_id, self.token)
        self.apply_detail(detail)
        return detail

    def apply_detail(self, detail: dict):
        self.detail = detail
        config = detail.get("config") or {}
        self._apply_targets(config.get("monitored_targets") or [], "detail")
        self.trigger_mode = config.get("trigger_mode") or "mention_or_business"
        self.poll_interval_sec = float(
            detail.get("poll_interval_sec") or self.settings.default_poll_interval_sec)
        # 出站发送线程独立循环，轮询间隔须同步注入（否则 sender 恒用默认 60s）
        self.sender.poll_interval_sec = self.poll_interval_sec
        if config.get("account_name") and not self.local.get("account_name"):
            self.account_name = config["account_name"]
        status = detail.get("status") or "active"
        self.disabled = status in ("suspended", "disabled", "stopped")

    # ---- 摄入 ----

    def _ingest(self, obj: dict):
        msg = message_from_monitor_obj(
            obj, self.account_name, self.account_wxid, self.target_filter,
            self.settings.text_truncate_chars, media_extractor=self.media_extractor)
        if msg is None:
            return
        log.debug("inbound 缓冲 bind=%s msg=%s at_self=%s",
                  self.bind_id, msg["client_msg_id"], msg["at_self"])
        if self.buffer.add(msg):
            log.debug("inbound 缓冲 bind=%s msg=%s at_self=%s",
                      self.bind_id, msg["client_msg_id"], msg["at_self"])

    # ---- 线程体 ----

    def start(self):
        if not self.db_storage:
            log.error("bind=%s 缺少 local.db_storage，跳过监控器", self.bind_id)
        elif not self.disabled:
            t = threading.Thread(target=self.monitor.run, name="mon-%s" % self.bind_id,
                                 daemon=True)
            t.start()
            self.threads.append(t)
        self.threads.append(threading.Thread(target=self._flusher_loop,
                                             name="flush-%s" % self.bind_id, daemon=True))
        self.threads.append(threading.Thread(target=self._heartbeat_loop,
                                             name="hb-%s" % self.bind_id, daemon=True))
        if self.sender.desktop is not None:
            self.threads.append(threading.Thread(target=self.sender.run,
                                                 name="send-%s" % self.bind_id, daemon=True))
        for t in self.threads[-3:]:
            t.start()

    def stop(self):
        self.stop_event.set()
        self.monitor.stop()
        self.sender.stop()

    # flusher：攒批 0.5s 粒度轮询；失败退避
    def _flusher_loop(self):
        while not self.stop_event.is_set():
            if self.disabled:
                self.stop_event.wait(5.0)
                continue
            try:
                self.buffer.flush_once()
            except Exception:
                log.exception("flusher 异常 bind=%s", self.bind_id)
            wait = 0.5
            bw = self.buffer.should_wait_after_failure()
            if bw > 0:
                wait = min(bw, 5.0)
            self.stop_event.wait(wait)
            # 已上报缓冲清理（每小时一次粒度即可，成本低直接每轮跑）
            try:
                self.state.cleanup_uploaded(86400)
            except Exception:
                pass

    # 心跳：60s 间隔，尽力而为；响应消费配置下发
    def _heartbeat_loop(self):
        # 首次心跳前先拉绑定详情（自举）；失败随心跳周期重试
        detail_fetched = False
        while not self.stop_event.is_set():
            interval = self.settings.heartbeat_interval_sec
            try:
                if not detail_fetched:
                    self.fetch_detail()
                    detail_fetched = True
                    log.info("bind=%s 详情已拉取 status=%s targets=%d",
                             self.bind_id, (self.detail or {}).get("status"),
                             len(self.target_filter.targets))
                if self.disabled:
                    log.info("bind=%s 平台侧已停用，暂停监控与回复", self.bind_id)
                    self.monitor.stop()
                else:
                    self._send_heartbeat()
            except PlatformError as e:
                self.last_heartbeat_ok = False
                if getattr(e, "status_code", None) == 404:
                    self.deleted = True
                    log.error("bind=%s 平台侧已删除（404），停止实例；引导凭据保留待运营清理",
                              self.bind_id)
                    self.monitor.stop()
                    return
                log.warning("心跳/详情失败 bind=%s: %s", self.bind_id, e)
                interval = min(interval, 15.0)
            except Exception:
                log.exception("心跳循环异常 bind=%s", self.bind_id)
            self.stop_event.wait(interval)

    def _send_heartbeat(self):
        status = self.monitor.read_status_file() or {}
        online = self._wechat_online(status)
        payload = {
            "connector_version": self.connector_version,
            "account_name": self.account_name or self.account_wxid,
            "account_wxid": self.account_wxid,
            "wechat_online": online,
            "monitor": {
                "alive": self.monitor.alive(),
                "restarts": self.monitor.restarts,
                "baseline_ready": bool(status.get("baseline_ready")),
                "last_error": status.get("last_error"),
                "rounds": status.get("rounds", 0),
            },
            "sender": {
                "circuit_open": self.sender.circuit_open,
                "consecutive_fail": self.sender.consecutive_fail,
                "unverified_streak": self.sender.unverified_streak,
                **self.sender.stats,
            },
            "targets_status": self._targets_status(status),
            "recent_chats": (status.get("chats") or [])[:100],
            "pending_buffer": self.state.pending_count(self.bind_id),
        }
        # 掉线期登录二维码捕获（断联通知附件）：仅掉线且解码成功才携带；
        # 失败返回 None 不携带，绝不影响心跳主链路（capture_login_qr 内部吞异常）
        if not online:
            from .login_qr import capture_login_qr
            login_qr = capture_login_qr(self.sender.desktop)
            if login_qr:
                payload["login_qr"] = login_qr
                log.info("bind=%s 掉线期登录二维码已捕获上报（source=%s）",
                         self.bind_id, login_qr.get("source"))
        resp = self.client.heartbeat(self.bind_id, self.token, payload)
        self.last_heartbeat_ok = True
        if isinstance(resp, dict):
            self._consume_heartbeat_response(resp)

    def _apply_targets(self, targets, source):
        """应用监控对象列表；仅在列表实际变化时替换 filter 并打日志
        （心跳每轮携带全量 targets，逐轮打「监控对象变更」属噪音）。"""
        sig = json.dumps(targets, sort_keys=True, ensure_ascii=False)
        if sig == self._targets_sig:
            return
        self._targets_sig = sig
        self.target_filter = TargetFilter(targets)
        log.info("bind=%s 监控对象变更(%s)，当前 %d 个", self.bind_id, source,
                 len(targets))

    def _consume_heartbeat_response(self, resp: dict):
        updated = resp.get("targets_updated")
        if isinstance(updated, list):
            self._apply_targets(updated, "heartbeat")
        poll = resp.get("poll_interval_sec")
        if isinstance(poll, (int, float)) and poll > 0:
            self.poll_interval_sec = float(poll)
            self.sender.poll_interval_sec = self.poll_interval_sec
        if resp.get("disabled"):
            self.disabled = True
        # 配置漂移（M5，设计 §4.2）：绑定进入漂移告警态期间不自动回复——
        # 平台侧已门控回答管线，此处同步暂停发送 driver（漂移解除后下轮心跳自然恢复）
        if resp.get("config_drift"):
            if not self.config_drift:
                log.warning("bind=%s 配置漂移：账号昵称与绑定配置不符，暂停发送直至核对", self.bind_id)
            self.config_drift = True
        else:
            self.config_drift = False
        self.sender.paused = bool(self.config_drift) or bool(self.disabled)
        # 退出重登指令（漂移恢复，2026-12-24）：租户管理员在绑定详情页触发，
        # 平台经心跳响应下发；执行后下轮心跳自然判掉线并抓二维码上报
        if resp.get("logout_requested"):
            self._execute_logout_command()

    def _execute_logout_command(self):
        from .logout import execute_logout, resolve_wechat_container
        container = resolve_wechat_container(self.local)
        if not container:
            log.error("bind=%s 退出重登失败：微信容器名无法解析/不在白名单"
                      "（引导文件 local.wechat_container 或 db_storage 路径）", self.bind_id)
            return
        log.info("bind=%s 收到退出重登指令，重启微信容器 %s", self.bind_id, container)
        result = execute_logout(self.sender.desktop, container)
        if result.get("ok"):
            log.info("bind=%s 退出重登完成（restarts=%s via=%s），登录窗已出现，等待扫码",
                     self.bind_id, result.get("restarts"), result.get("via"))
        else:
            log.warning("bind=%s 退出重登未完成 restarts=%s err=%s（租户可重按按钮，指令需重新下发）",
                        self.bind_id, result.get("restarts"), result.get("error"))

    def _wechat_online(self, status: dict) -> bool:
        if not self.monitor.alive():
            return False
        ts = status.get("ts") or 0
        if not ts:
            return True  # 状态文件未生成（启动初期）不误报掉线
        if (time.time() - ts) >= (self.settings.monitor_output_timeout_sec * 2):
            return False
        # F3（2026-12-24 真机发现）：微信客户端进程死亡但监控器仍活跃、状态文件
        # 照常刷新的形态下，旧语义（仅看监控器存活+状态新鲜）恒报在线，
        # account_offline 告警永不触发（wx1 实测客户端死亡 3.5h 无告警）。
        # 补 desktop 主窗口存在性判据——与 sender 发送路径同源：窗口不在即发不了，
        # 运营上就是掉线。desktop API 异常时保持在线语义（API 抖动不误报），
        # 平台侧 account_offline 本就要求连续 3 轮心跳为 false 才告警，单次抖动安全。
        # 2026-12-24 断联测试补充：登出后登录窗 app_id/标题与主窗口相同（app_id=
        # 'wechat'，标题「微信」），仅看窗口存在会把登录窗判成在线——补 look 登录
        # 特征判别（进入微信/当前登录用户/扫码登录），命中即掉线。
        desktop = self.sender.desktop
        if desktop is None:
            return True
        try:
            wid = desktop.find_wechat_window()
            if wid is None:
                return False
            if desktop.is_login_window(wid):
                return False
            return True
        except Exception:
            log.debug("bind=%s wechat_online desktop 探测失败（按在线处理）", self.bind_id)
            return True

    def _targets_status(self, status: dict):
        chats = {c.get("chat_id"): c for c in (status.get("chats") or [])}
        now = time.time()
        out = []
        for t in self.target_filter.targets:
            chat_id = t.get("chat_id") or ""
            info = chats.get(chat_id)
            visible = bool(info and (now - (info.get("last_ts") or 0)) < ACCOUNT_VISIBLE_WINDOW_SEC)
            chat_type = (info.get("chat_type") if info else None) or t.get("target_type", "group")
            out.append({
                "target_id": ("%s:%s" % (chat_type, chat_id)) if chat_id else t.get("target_id", ""),
                "visible": visible,
                "resolved_by": "chat_id" if chat_id else "chat_name",
            })
        return out


class ConnectorRunner:
    def __init__(self, settings, client=None, state=None, connector_version="0"):
        self.settings = settings
        self.client = client or PlatformClient(settings)
        self.state = state or LocalState(settings.state_db_path)
        self.connector_version = connector_version
        self.runtimes = {}
        self._stop = threading.Event()

    def start(self):
        self.settings.ensure_dirs()
        entries = bootstrap_mod.load(self.settings.data_dir)
        if not entries:
            log.warning("引导文件为空（%s），无绑定可启动", self.settings.bootstrap_path)
        for entry in entries:
            self._start_bind(entry)
        if not self.runtimes:
            log.warning("无活跃绑定实例，进程空转等待（bootstrap add 后重启生效）")

    def _start_bind(self, entry):
        try:
            rt = BindRuntime(entry, self.settings, self.state, self.client,
                             connector_version=self.connector_version)
            rt.start()
            self.runtimes[entry["bind_id"]] = rt
            log.info("bind=%s 实例已启动", entry["bind_id"])
        except Exception:
            log.exception("bind=%s 启动失败", entry.get("bind_id"))

    def run_forever(self):
        self.start()
        try:
            while not self._stop.is_set():
                self._stop.wait(5.0)
        finally:
            self.shutdown()

    def shutdown(self):
        for rt in self.runtimes.values():
            rt.stop()
        self.client.close()
        try:
            self.state.close()
        except Exception:
            pass
        log.info("连接器已停止")
