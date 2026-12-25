"""BindRuntime 单测：自举详情应用、心跳载荷、响应配置下发消费、404 删除语义。

不 spawn 真实监控器（local.db_storage 留空即跳过监控线程）。
"""

import json
import time

import pytest
from unittest.mock import MagicMock

from connector.config import Settings
from connector.platform_client import PlatformError
from connector.runner import BindRuntime
from connector.state import LocalState


class FakeClient:
    def __init__(self, detail=None, hb_resp=None, hb_fail_404=False):
        self.detail = detail or {}
        self.hb_resp = hb_resp or {}
        self.hb_fail_404 = hb_fail_404
        self.heartbeats = []
        self.detail_calls = 0

    def fetch_bind_detail(self, bind_id, token):
        self.detail_calls += 1
        return self.detail

    def heartbeat(self, bind_id, token, payload):
        if self.hb_fail_404:
            raise PlatformError("deleted", status_code=404)
        self.heartbeats.append(payload)
        return self.hb_resp


@pytest.fixture
def env(tmp_path):
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    settings.ensure_dirs()
    state = LocalState(tmp_path / "state.db")
    yield settings, state
    state.close()


def _entry(**local):
    return {"bind_id": "bind_a", "connector_token": "tok",
            "local": {**{"db_storage": "", "keys_file": ""}, **local}}


DETAIL = {
    "bind_id": "bind_a",
    "status": "active",
    "config": {
        "monitored_targets": [{"target_type": "group", "chat_name": "群1",
                               "chat_id": "123@chatroom"}],
        "trigger_mode": "mention_only",
        "selkies_endpoint": "http://127.0.0.1:3101",
    },
}


class TestDetail:
    def test_apply(self, env):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, FakeClient(DETAIL))
        rt.fetch_detail()
        assert rt.trigger_mode == "mention_only"
        assert [t["chat_id"] for t in rt.target_filter.targets] == ["123@chatroom"]
        assert rt.disabled is False

    def test_suspended_disables(self, env):
        settings, state = env
        d = dict(DETAIL, status="suspended")
        rt = BindRuntime(_entry(), settings, state, FakeClient(d))
        rt.fetch_detail()
        assert rt.disabled is True


class TestHeartbeat:
    def _mk(self, env, client):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, client)
        rt.fetch_detail()
        return rt

    def test_payload_shape(self, env):
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)
        rt._send_heartbeat()
        hb = client.heartbeats[0]
        assert hb["account_wxid"] == "" or hb["account_wxid"]
        for key in ("connector_version", "account_name", "account_wxid", "wechat_online",
                    "targets_status", "recent_chats", "pending_buffer", "monitor"):
            assert key in hb
        assert hb["targets_status"][0]["target_id"] == "group:123@chatroom"
        assert hb["monitor"]["restarts"] == 0

    def test_response_consumption(self, env):
        resp = {"ok": True,
                "targets_updated": [{"target_type": "group", "chat_name": "新群",
                                     "chat_id": "999@chatroom"}],
                "poll_interval_sec": 120}
        rt = self._mk(env, FakeClient(DETAIL, resp))
        rt._send_heartbeat()
        assert [t["chat_id"] for t in rt.target_filter.targets] == ["999@chatroom"]
        assert rt.poll_interval_sec == 120

    def test_poll_interval_reaches_sender(self, env):
        """平台下发 poll_interval_sec 须同步注入出站发送线程（2026-12-24 断链修复）。"""
        rt = self._mk(env, FakeClient(DETAIL))
        # 绑定详情下发路径
        rt.apply_detail(dict(DETAIL, poll_interval_sec=10))
        assert rt.sender.poll_interval_sec == 10
        # 心跳响应下发路径
        rt._consume_heartbeat_response({"ok": True, "poll_interval_sec": 15})
        assert rt.sender.poll_interval_sec == 15

    def test_disabled_flag_in_response(self, env):
        rt = self._mk(env, FakeClient(DETAIL, {"ok": True, "disabled": True}))
        rt._send_heartbeat()
        assert rt.disabled is True

    def test_config_drift_pauses_sender(self, env):
        """M5：心跳响应 config_drift=true 暂停发送 driver，解除后恢复。"""
        rt = self._mk(env, FakeClient(DETAIL, {"ok": True, "config_drift": True}))
        rt._send_heartbeat()
        assert rt.config_drift is True
        assert rt.sender.paused is True
        rt.client.hb_resp = {"ok": True, "config_drift": False}
        rt._send_heartbeat()
        assert rt.config_drift is False
        assert rt.sender.paused is False

    def test_disabled_pauses_sender(self, env):
        rt = self._mk(env, FakeClient(DETAIL, {"ok": True, "disabled": True}))
        rt._send_heartbeat()
        assert rt.sender.paused is True

    def test_404_marks_deleted(self, env):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, FakeClient(DETAIL, hb_fail_404=True))
        rt.fetch_detail()
        with pytest.raises(PlatformError):
            rt._send_heartbeat()
        # 404 判定在心跳循环层
        import threading
        rt.stop_event.clear()
        t = threading.Thread(target=rt._heartbeat_loop, daemon=True)
        t.start()
        deadline = time.time() + 2.0
        while not rt.deleted and time.time() < deadline:
            time.sleep(0.01)
        rt.stop_event.set()
        assert rt.deleted is True

    def test_wechat_online_false_without_monitor(self, env):
        rt = self._mk(env, FakeClient(DETAIL))
        rt._send_heartbeat()
        assert client_heartbeats(rt)[-1]["wechat_online"] is False


def client_heartbeats(rt):
    return rt.client.heartbeats


class TestTargetsChangeDetection:
    """监控对象列表签名变化检测：心跳每轮携带全量 targets，
    仅实际变化时替换 filter（否则「监控对象变更」每分钟刷屏）。"""

    def _mk(self, env, client):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, client)
        rt.fetch_detail()
        return rt

    def test_same_targets_no_churn(self, env):
        rt = self._mk(env, FakeClient(DETAIL))
        before = rt.target_filter
        same = list(DETAIL["config"]["monitored_targets"])
        rt._consume_heartbeat_response({"ok": True, "targets_updated": same})
        rt._consume_heartbeat_response({"ok": True, "targets_updated": same})
        assert rt.target_filter is before  # 相同列表不重建

    def test_changed_targets_reapplied(self, env):
        rt = self._mk(env, FakeClient(DETAIL))
        rt._consume_heartbeat_response({"ok": True, "targets_updated": [
            {"target_type": "group", "chat_name": "群B", "chat_id": "888@chatroom"}]})
        assert [t["chat_id"] for t in rt.target_filter.targets] == ["888@chatroom"]
        # 同列表再消费一次不重复打变更（filter 对象保持）
        f = rt.target_filter
        rt._consume_heartbeat_response({"ok": True, "targets_updated": [
            {"target_type": "group", "chat_name": "群B", "chat_id": "888@chatroom"}]})
        assert rt.target_filter is f


class TestHeartbeatLoginQr:
    """掉线期登录二维码随心跳上报：仅 offline 且捕获成功才携带。"""

    def _mk(self, env, client):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, client)
        rt.fetch_detail()
        return rt

    def test_offline_with_qr_carries_login_qr(self, env, monkeypatch):
        from connector.login_qr import _render_qr_png
        import base64
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)  # db_storage 空 → monitor 未启动 → offline
        rt.sender.desktop = MagicMock()
        rt.sender.desktop.screenshot.return_value = {
            "failed": False,
            "image": base64.b64encode(_render_qr_png(
                "https://login.weixin.qq.com/j/x8kQ2mN1AbCd")).decode("ascii"),
        }
        monkeypatch.setattr("connector.login_qr._decode_wechat_qr",
                            lambda png: "https://login.weixin.qq.com/j/x8kQ2mN1AbCd")
        rt._send_heartbeat()
        hb = client.heartbeats[0]
        assert hb["wechat_online"] is False
        assert hb["login_qr"]["source"] == "decoded"
        assert hb["login_qr"]["png_b64"]

    def test_online_carries_no_login_qr(self, env, monkeypatch):
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)
        rt.sender.desktop = MagicMock()
        monkeypatch.setattr(rt, "_wechat_online", lambda status: True)
        rt._send_heartbeat()
        assert client.heartbeats[0]["wechat_online"] is True
        assert "login_qr" not in client.heartbeats[0]

    def test_offline_capture_failure_omits_login_qr(self, env):
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)
        rt.sender.desktop = MagicMock()
        rt.sender.desktop.screenshot.side_effect = RuntimeError("boom")
        rt._send_heartbeat()
        assert "login_qr" not in client.heartbeats[0]


class TestLogoutCommand:
    """退出重登指令（漂移恢复）：心跳响应消费触发 RPA 退出。"""

    def _mk(self, env, client):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, client)
        rt.fetch_detail()
        return rt

    def test_logout_requested_triggers_execute(self, env, monkeypatch):
        client = FakeClient(DETAIL)
        settings, state = env
        rt = BindRuntime(_entry(db_storage="/selkies/wx1/db_storage"), settings, state, client)
        rt.fetch_detail()
        calls = []
        monkeypatch.setattr("connector.logout.execute_logout",
                            lambda desktop, container: calls.append((desktop, container))
                            or {"ok": True, "restarts": 1, "via": "container_restart", "error": ""})
        rt.sender.desktop = MagicMock()
        rt._consume_heartbeat_response({"ok": True, "logout_requested": True})
        assert calls == [(rt.sender.desktop, "wechat-selkies-1")]  # db_storage 路径推断容器名

    def test_unresolvable_container_skips_execute(self, env, monkeypatch):
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)
        rt.local = dict(rt.local, db_storage="/other/path", wechat_container="")
        calls = []
        monkeypatch.setattr("connector.logout.execute_logout",
                            lambda desktop, container: calls.append(container) or {"ok": False})
        rt._consume_heartbeat_response({"ok": True, "logout_requested": True})
        assert calls == []

    def test_no_logout_flag_no_execute(self, env, monkeypatch):
        client = FakeClient(DETAIL)
        rt = self._mk(env, client)
        calls = []
        monkeypatch.setattr("connector.logout.execute_logout",
                            lambda desktop, container: calls.append(container) or {"ok": False})
        rt._consume_heartbeat_response({"ok": True})
        assert calls == []


class TestResolveChatName:
    """发送定位会话名：监控器实时名优先，绑定配置兜底——改群名后旧配置名搜不到会话"""

    def _mk(self, env):
        settings, state = env
        rt = BindRuntime(_entry(), settings, state, FakeClient(DETAIL))
        rt.fetch_detail()
        return rt

    def test_live_status_name_wins(self, env, tmp_path):
        rt = self._mk(env)
        status_file = rt.settings.status_dir / ("monitor_%s.json" % rt.bind_id)
        status_file.write_text(json.dumps({
            "chats": [{"chat_id": "123@chatroom", "chat_name": "新群名", "last_ts": 1}]}),
            encoding="utf-8")
        assert rt._resolve_chat_name("group:123@chatroom") == "新群名"

    def test_config_fallback_when_no_status(self, env):
        rt = self._mk(env)
        # 状态文件不存在（监控器未运行）→ 回落绑定配置名
        assert rt._resolve_chat_name("group:123@chatroom") == "群1"

    def test_config_fallback_when_chat_not_in_status(self, env, tmp_path):
        rt = self._mk(env)
        status_file = rt.settings.status_dir / ("monitor_%s.json" % rt.bind_id)
        status_file.write_text(json.dumps({
            "chats": [{"chat_id": "999@chatroom", "chat_name": "别的群", "last_ts": 1}]}),
            encoding="utf-8")
        assert rt._resolve_chat_name("group:123@chatroom") == "群1"
