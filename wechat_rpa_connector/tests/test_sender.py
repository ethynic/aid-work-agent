"""OutboundSender 单测：过期放弃、重投幂等不重复敲入、熔断、拟人间隔、ACK。"""

import time
from unittest.mock import MagicMock, patch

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

    def test_sent_unverified_uses_separate_streak(self, env):
        # F2（2026-12-24）：unverified 与 failed 分开计数，不进 consecutive_fail
        state, _ = env
        desktop = FakeDesktop(status="sent", verified=False)
        s = _mk(env, desktop=desktop)
        _item(env, 1)
        s._process_one(state.pending_outbound()[0])
        assert s.stats["sent_unverified"] == 1
        assert s.unverified_streak == 1
        assert s.consecutive_fail == 0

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


class TestInputBoxLocate:
    """输入框定位：focused text 必须校验会话名（2026-12-24 真机串群事故——
    上一发送残留会话仍打开时，focused 命中即短路导致回复发进错误会话）。"""

    def _mk(self):
        return SelkiesDesktop("https://x", "u", "p")

    LOOK_WRONG_OPEN = (
        '[e1] list item "智能体测试 时间 10:22"\n'
        '[e7] text "智能体测试" [focused]\n'
        '[e8] button "发送"\n'
    )
    LOOK_RIGHT_OPEN = (
        '[e1] list item "微信聊天AI客服 时间 10:59"\n'
        '[e7] text "微信聊天AI客服" [focused]\n'
        '[e8] button "发送"\n'
    )
    LOOK_NO_FOCUSED = (
        '[e1] list item "微信聊天AI客服 时间 10:59"\n'
        '[e5] text "微信聊天AI客服"\n'
        '[e8] button "发送"\n'
    )

    def test_focused_wrong_session_rejected(self):
        """残留会话的 focused 输入框不得命中——返回 None 走列表/搜索切会话。"""
        d = self._mk()
        assert d._find_input_box(self.LOOK_WRONG_OPEN, "微信聊天AI客服") is None

    def test_focused_matching_session_accepted(self):
        d = self._mk()
        assert d._find_input_box(self.LOOK_RIGHT_OPEN, "微信聊天AI客服") == "e7"

    def test_focused_empty_name_rejected(self):
        """focused 但 a11y 名为空（渲染未就绪）不凑数——宁可失败不可发错会话。"""
        d = self._mk()
        look = '[e7] text "" [focused]\n[e5] text "微信聊天AI客服"\n'
        assert d._find_input_box(look, "微信聊天AI客服") == "e5"

    def test_name_match_without_focused(self):
        d = self._mk()
        assert d._find_input_box(self.LOOK_NO_FOCUSED, "微信聊天AI客服") == "e5"


class TestLoginWindowDetection:
    """登录窗判别（断联通知附件）：登录特征命中即登录窗，look 异常按 False。"""

    def _mk_desktop(self, look_text):
        d = SelkiesDesktop("http://x", "u", "p")
        d._look = lambda window=None: look_text
        return d

    def test_remembered_session_login_page(self):
        d = self._mk_desktop('[e1] button\nlabel "当前登录用户小团长"\n[e2] button "进入微信"')
        assert d.is_login_window(3) is True

    def test_qr_login_page(self):
        d = self._mk_desktop('[e1] label "扫码登录"\n[e2] button "二维码"')
        assert d.is_login_window(3) is True

    def test_main_window_not_login(self):
        d = self._mk_desktop('[e1] TextBox "搜索"\n[e2] button "发送"')
        assert d.is_login_window(3) is False

    def test_look_exception_treated_false(self):
        d = SelkiesDesktop("http://x", "u", "p")
        d._look = lambda window=None: (_ for _ in ()).throw(RuntimeError("api down"))
        assert d.is_login_window(3) is False

    def test_switch_to_qr_login(self):
        d = SelkiesDesktop("http://x", "u", "p")
        looks = iter(['[e1] button "进入微信"\n[e2] button "切换账号"',
                      '[e1] label "扫码登录"'])
        d._look = lambda window=None: next(looks)
        d.find_wechat_window = lambda: 3
        d._find_line = lambda out, needle, role=None: ("e2", "切换账号") if needle == "切换账号" else (None, None)
        clicked = MagicMock()
        d.click = clicked
        assert d.switch_to_qr_login() is True
        clicked.assert_called_once()
