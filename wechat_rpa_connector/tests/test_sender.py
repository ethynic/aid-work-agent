"""OutboundSender 单测：过期放弃、重投幂等不重复敲入、熔断、拟人间隔、ACK。"""

import time
from unittest.mock import patch

import pytest

from connector.config import Settings
from connector.sender import OutboundSender, SelkiesDesktop, _to_epoch
from connector.state import LocalState


class FakeClient:
    def __init__(self):
        self.fetched = 0
        self.acks = []

    def fetch_outbound(self, bind_id, token, cursor=0, limit=5):
        self.fetched += 1
        return {"cursor": cursor, "items": []}

    def ack_outbound(self, bind_id, token, results):
        self.acks.extend(results)
        return {"ok": True}


class FakeDesktop:
    def __init__(self, status="sent", verified=True):
        self.status = status
        self.verified = verified
        self.calls = []

    def send_text(self, chat_name, text):
        self.calls.append((chat_name, text))
        return self.status, self.verified, None if self.status == "sent" else "boom"


@pytest.fixture
def env(tmp_path):
    state = LocalState(tmp_path / "s.db")
    settings = Settings()
    settings.send_min_interval_sec = 0.0
    settings.send_max_interval_sec = 0.0
    settings.send_fail_circuit_break = 2
    yield state, settings
    state.close()


def _mk(env, desktop=None, client=None):
    state, settings = env
    s = OutboundSender(state, client or FakeClient(), settings, "b1", "tok",
                       lambda tid: "群1", desktop=desktop)
    return s


def _item(env, oid, text="回复", expire_in=600):
    state, _ = env
    state.put_outbound([{"outbound_id": oid, "target_id": "group:1@chatroom",
                         "chat_type": "group", "kind": "reply", "text": text,
                         "expire_at": time.time() + expire_in}])


class TestExpire:
    def test_expired_ack(self, env):
        state, _ = env
        s = _mk(env, desktop=FakeDesktop())
        _item(env, 1, expire_in=-1)
        s._process_one(state.pending_outbound()[0])
        assert s.state.ack_recorded(1) == ("expired", 0)
        assert state.pending_outbound() == []
        assert s.stats["expired"] == 1


class TestIdempotentResend:
    def test_already_sent_no_retype(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk(env, desktop=desktop)
        _item(env, 42)
        s._process_one(state.pending_outbound()[0])
        assert desktop.calls == [("群1", "回复")]
        # 平台未收到 ACK 时重投：不重复敲入
        state.pop_outbound(42)
        state.put_outbound([{"outbound_id": 42, "target_id": "group:1@chatroom",
                             "chat_type": "group", "text": "回复",
                             "expire_at": time.time() + 600}])
        s._process_one(state.pending_outbound()[0])
        assert desktop.calls == [("群1", "回复")]  # 只敲入一次


class TestCircuit:
    def test_open_after_consecutive_fails(self, env):
        state, settings = env
        desktop = FakeDesktop(status="failed")
        s = _mk(env, desktop=desktop)
        _item(env, 1)
        _item(env, 2)
        s._process_one(state.pending_outbound()[0])
        s._process_one(state.pending_outbound()[0])
        assert s.circuit_open is True
        assert s.consecutive_fail >= 2
        # 熔断期间保持 pending 不发送
        n = len(state.pending_outbound())
        state.put_outbound([{"outbound_id": 3, "target_id": "t", "text": "x",
                             "expire_at": time.time() + 600}])
        s._process_one(state.pending_outbound()[-1])
        assert len(state.pending_outbound()) == n + 1

    def test_sent_unverified_counts_as_fail(self, env):
        state, _ = env
        desktop = FakeDesktop(status="sent", verified=False)
        s = _mk(env, desktop=desktop)
        _item(env, 1)
        s._process_one(state.pending_outbound()[0])
        assert s.stats["sent_unverified"] == 1
        assert s.consecutive_fail == 1

    def test_success_resets(self, env):
        state, _ = env
        s = _mk(env, desktop=FakeDesktop())
        s.consecutive_fail = 2
        _item(env, 1)
        s._process_one(state.pending_outbound()[0])
        assert s.consecutive_fail == 0
        assert s.stats["sent"] == 1


class TestCursor:
    def test_persist(self, env):
        state, _ = env
        s = _mk(env)
        s.cursor = 77
        s.save_cursor()
        s2 = _mk(env)
        assert s2.load_cursor() == 77


class TestEpoch:
    def test_forms(self):
        assert _to_epoch(1734315600) == 1734315600.0
        assert _to_epoch("2030-01-01 00:00:00") > time.time()
        assert _to_epoch("garbage") == 0.0


class TestWindowPick:
    """主窗口选择与弹窗清理（2026-12-24 真机：搜一搜弹窗抢焦点清空主窗口树）。"""

    def _mk(self):
        return SelkiesDesktop("https://x", "u", "p")

    def test_prefers_appid_wechat(self):
        d = self._mk()
        windows = {"windows": [
            {"id": 12, "title": "微信", "app_id": "WeChatAppEx"},
            {"id": 10, "title": "微信", "app_id": "wechat"},
        ]}
        with patch.object(d, "_get", return_value=windows):
            assert d.find_wechat_window() == 10

    def test_title_fallback(self):
        d = self._mk()
        windows = {"windows": [
            {"id": 10, "title": "微信", "app_id": "unknown-app"},
        ]}
        with patch.object(d, "_get", return_value=windows):
            assert d.find_wechat_window() == 10

    def test_close_popups_keeps_main(self):
        d = self._mk()
        windows = {"windows": [
            {"id": 10, "title": "微信", "app_id": "wechat"},
            {"id": 12, "title": "微信", "app_id": "WeChatAppEx"},
            {"id": 13, "title": "其他页面", "app_id": "WeChatAppEx"},  # 非微信标题不关
        ]}
        calls = []

        def fake_tool(name, **kw):
            calls.append((name, kw))
            return {"text": "ok"}

        with patch.object(d, "_get", return_value=windows), \
                patch.object(d, "_tool", side_effect=fake_tool):
            d.close_popup_windows(10)
        assert calls == [("window", {"action": "close", "window": 12})]
