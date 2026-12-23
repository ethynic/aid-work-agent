"""MonitorSupervisor 单测：JSON 行摄入回调、崩溃独立重启、输出超时判定。"""

import io
import json
import time

import pytest

from connector.monitor_client import MonitorSupervisor


class FakeProc:
    def __init__(self, lines, exit_code=0, keep_alive=False):
        self.stdout = io.BytesIO(("\n".join(lines) + "\n").encode())
        self._exit = exit_code
        self.terminated = False
        self.keep_alive = keep_alive

    def poll(self):
        return None if (self.keep_alive and not self.terminated) else self._exit

    def wait(self, timeout=None):
        return self._exit

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


def _make(supervisor_kwargs, lines, exit_code=1):
    received = []
    proc_holder = {}

    def factory(cmd, env):
        assert env.get("WX_MONITOR_JSON") == "1"
        assert env.get("WX_MONITOR_STATUS_FILE")
        proc = FakeProc(lines, exit_code=exit_code)
        proc_holder["proc"] = proc
        return proc

    sup = MonitorSupervisor("b1", "/tmp/db", "/tmp/keys.json", "/tmp/status.json",
                            restart_backoff_max=0.01, output_timeout_sec=0.05,
                            on_message=received.append, popen=factory)
    return sup, received, proc_holder


class TestPumpAndRestart:
    def test_messages_dispatched(self):
        lines = [json.dumps({"kind": "msg", "chat_id": "1@chatroom", "local_id": 1,
                             "text": "hi", "msg_ts": 1, "sort_seq": 5}),
                 "[monitor2] not json",
                 json.dumps({"kind": "msg", "chat_id": "2@chatroom", "local_id": 2,
                             "text": "hi2", "msg_ts": 2, "sort_seq": 6})]
        sup, received, _ = _make({}, lines, exit_code=3)
        # 后台驱动 run()，等消息送达后 stop（重启退避 0.01s，不会刷屏）
        import threading
        t = threading.Thread(target=sup.run, daemon=True)
        t.start()
        deadline = time.time() + 2.0
        while len(received) < 2 and time.time() < deadline:
            time.sleep(0.01)
        sup.stop()
        assert len(received) == 2
        assert received[0]["chat_id"] == "1@chatroom"
        assert sup.last_exit_code == 3
        assert sup.restarts >= 1

    def test_stop_terminates(self):
        sup, _, holder = _make({}, [], exit_code=0)
        sup._proc = FakeProc([], keep_alive=True)
        sup._stop.clear()
        sup.stop()
        assert sup._stop.is_set()


class TestStatusFile:
    def test_read_missing(self, tmp_path):
        sup = MonitorSupervisor("b1", "/tmp/db", "/tmp/k", str(tmp_path / "nope.json"))
        assert sup.read_status_file() is None

    def test_read_ok(self, tmp_path):
        f = tmp_path / "status.json"
        f.write_text(json.dumps({"rounds": 3, "baseline_ready": True}), encoding="utf-8")
        sup = MonitorSupervisor("b1", "/tmp/db", "/tmp/k", str(f))
        assert sup.read_status_file()["rounds"] == 3


class TestHealth:
    def test_alive_and_stale(self):
        sup = MonitorSupervisor("b1", "/tmp/db", "/tmp/k", "/tmp/s.json",
                                output_timeout_sec=0.0)
        sup._proc = FakeProc([], keep_alive=True)
        assert sup.alive() is True
        sup.last_output_ts = time.time() - 999
        assert sup.output_stale() is True
        sup.last_output_ts = 0.0
        assert sup.output_stale() is False  # 从未输出不误报

    def test_not_alive(self):
        sup = MonitorSupervisor("b1", "/tmp/db", "/tmp/k", "/tmp/s.json")
        sup._proc = FakeProc([], exit_code=1)
        assert sup.alive() is False
