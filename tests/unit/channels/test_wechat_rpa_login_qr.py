"""wechat_rpa 掉线期登录二维码链路单测（断联通知附件，2026-12-24）：

- 心跳落库 _store_login_qr：在线即删 / 离线合法 PNG 落库 / 非法载荷拒绝
- producer _login_qr_url：二维码在途 + public_base_url 配置 → 票据直链；
  二维码缺失 / base_url 未配置 → 空串不附链接
- producer publish_binding_alert（config_drift）：登录账号不符按断联触达，
  expected_account_name 进参数
- events 渲染：qr_line 追加 / 漂移双账号名文案
"""

import base64
import time
from unittest.mock import MagicMock, patch

import pytest

from src.channels.wechat_rpa import alerts
from src.core.redis_client import _InMemoryFallback

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png_b64():
    # 1x1 最小 PNG（占位：落库校验只看魔数，解码渲染由连接器侧完成）
    return base64.b64encode(PNG_MAGIC + b"fake-png-body").decode("ascii")


@pytest.fixture
def fake_redis(monkeypatch):
    f = _InMemoryFallback()

    class FakeClient:
        def make_key(self, prefix, rest=""):
            return "%s:%s" % (prefix, rest) if rest else prefix

        def __getattr__(self, name):
            return getattr(f, name)

    fake = FakeClient()
    monkeypatch.setattr("src.core.cache_utils.redis_client", fake)
    # from-import 副本逐个替换（与 test_wechat_rpa_alerts.py 同手法）
    monkeypatch.setattr("src.channels.wechat_rpa.alerts.redis_client", fake)
    monkeypatch.setattr("src.channels.wechat_rpa.rate_limit.redis_client", fake)
    return f


class TestStoreLoginQr:
    def _hb_body(self, online=False, login_qr=None):
        body = {"wechat_online": online}
        if login_qr is not None:
            body["login_qr"] = login_qr
        return body

    def test_offline_valid_png_stored(self, fake_redis):
        from src.saas.api.wechat_rpa import _store_login_qr
        from src.core.cache_utils import CacheKeys, get_cached
        _store_login_qr("b1", self._hb_body(login_qr={"png_b64": _png_b64(), "source": "decoded"}),
                        wechat_online=False)
        cached = get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1")
        assert cached and cached["png_b64"] == _png_b64()
        assert cached["source"] == "decoded"
        assert cached["ts"] <= int(time.time())

    def test_online_deletes(self, fake_redis):
        from src.saas.api.wechat_rpa import _store_login_qr
        from src.core.cache_utils import CacheKeys, get_cached, set_cached
        set_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1", value={"png_b64": _png_b64()}, ttl=180)
        _store_login_qr("b1", self._hb_body(online=True), wechat_online=True)
        assert get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1") is None

    def test_invalid_payload_rejected(self, fake_redis):
        from src.saas.api.wechat_rpa import _store_login_qr
        from src.core.cache_utils import CacheKeys, get_cached
        # 非 PNG 头
        bad = base64.b64encode(b"not-png-at-all").decode("ascii")
        _store_login_qr("b1", self._hb_body(login_qr={"png_b64": bad}), wechat_online=False)
        assert get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1") is None
        # 超限
        huge = "A" * 30000
        _store_login_qr("b1", self._hb_body(login_qr={"png_b64": huge}), wechat_online=False)
        assert get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1") is None
        # 载荷缺失不影响
        _store_login_qr("b1", self._hb_body(), wechat_online=False)
        assert get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1") is None


class TestLoginQrUrl:
    def test_url_built_with_ticket(self, fake_redis):
        from src.notifications.wechat_rpa_producer import _login_qr_url
        from src.core.cache_utils import CacheKeys, set_cached
        set_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1",
                   value={"png_b64": _png_b64(), "source": "decoded"}, ttl=180)
        with patch("src.config.settings.settings.app.public_base_url", "https://agent.example.com"):
            url = _login_qr_url("t1", "b1")
        assert url.startswith("https://agent.example.com/api/saas/channels/wechat-rpa/b1/login-qr?ticket=")
        # 票据可验签且绑定路径与租户
        from src.core.download_ticket import validate_download_ticket
        ticket = url.split("ticket=")[1]
        payload = validate_download_ticket(ticket, "/api/saas/channels/wechat-rpa/b1/login-qr")
        assert payload and payload["tenant_id"] == "t1"
        assert payload["role"] == "tenant_admin"

    def test_no_qr_returns_empty(self, fake_redis):
        from src.notifications.wechat_rpa_producer import _login_qr_url
        with patch("src.config.settings.settings.app.public_base_url", "https://agent.example.com"):
            assert _login_qr_url("t1", "missing") == ""

    def test_no_base_url_returns_empty(self, fake_redis):
        from src.notifications.wechat_rpa_producer import _login_qr_url
        from src.core.cache_utils import CacheKeys, set_cached
        set_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "b1", value={"png_b64": _png_b64()}, ttl=180)
        with patch("src.config.settings.settings.app.public_base_url", ""):
            assert _login_qr_url("t1", "b1") == ""


class TestConfigDriftNotification:
    """登录账号与接管账号不符（config_drift）按断联触达（2026-12-24 用户裁决）。"""

    def _bind(self):
        return {"config_id": "bind_1", "status": "active", "tenant_id": "t1",
                "name": "绑定一", "config": {"account_name": "小团长",
                                            "monitored_targets": []}}

    def _hb(self, drift=True):
        return {"ts": int(time.time()), "wechat_online": True, "config_drift": drift,
                "account_name": "别人家的号", "account_wxid": "wx_other",
                "sender": {"circuit_open": False}}

    def test_drift_publishes_notification(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", self._hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[self._bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
            assert "config_drift" in alerts.load_state("bind_1")["alerts"]
            assert pub.call_count == 1
            args = pub.call_args
            assert args.args[1] == "config_drift"
            assert args.args[2] == "bind_1"
            assert args.kwargs["account_name"] == "别人家的号"
            assert args.kwargs["expected_account_name"] == "小团长"
            # 翻转置位后不重复轰炸
            alerts.scan_once()
            assert pub.call_count == 1

    def test_drift_recovery_realerts(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", self._hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[self._bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
            assert pub.call_count == 1
            # 恢复（换回正确账号）再漂移 → 第二次通知
            fake_redis.set("wrc_hb:bind_1", self._hb(drift=False), ex=300)
            alerts.scan_once()
            assert "config_drift" not in alerts.load_state("bind_1")["alerts"]
            fake_redis.set("wrc_hb:bind_1", self._hb(), ex=300)
            alerts.scan_once()
            assert pub.call_count == 2

    def test_circuit_still_not_notified(self, fake_redis):
        from src.channels.wechat_rpa import rate_limit
        rate_limit.open_circuit("bind_1", "burst_16_in_10min")
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[self._bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
        pub.assert_not_called()


class TestProducerParameters:
    def test_drift_publish_carries_expected_account(self, fake_redis):
        from src.notifications import wechat_rpa_producer as producer
        captured = {}

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def cursor(self):
                return MagicMock()  # publish_event_in_tx 已 mock，游标仅占位

            def commit(self):
                pass

        with patch.object(producer, "notification_repository") as repo, \
             patch.object(producer, "publish_event_in_tx") as pub:
            repo.return_value.config.tenant_events_enabled = True
            repo.return_value.config.ttl_seconds = 3600
            repo.return_value.connection_factory = lambda: FakeConn()
            pub.return_value = {"id": "n1"}
            ok = producer.publish_binding_alert(
                "t1", "config_drift", "bind_1",
                account_name="别人家的号", account_wxid="wx_other",
                detail="account_name_mismatch", expected_account_name="小团长")
            assert ok is True
            kwargs = pub.call_args.kwargs
            captured["params"] = kwargs["parameters"]
            assert kwargs["event_type"] == "wechat_rpa.binding_alert"
            assert kwargs["parameters"]["alert_type"] == "config_drift"
            assert captured["params"]["expected_account_name"] == "小团长"
            assert captured["params"]["qr_url"] == ""  # 漂移不附二维码（屏幕无登录码）

    def test_account_offline_publish_carries_qr_url(self, fake_redis):
        from src.notifications import wechat_rpa_producer as producer
        from src.core.cache_utils import CacheKeys, set_cached
        set_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, "bind_1",
                   value={"png_b64": _png_b64(), "source": "decoded"}, ttl=180)

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def cursor(self):
                return MagicMock()  # publish_event_in_tx 已 mock，游标仅占位

            def commit(self):
                pass

        with patch.object(producer, "notification_repository") as repo, \
             patch.object(producer, "publish_event_in_tx") as pub, \
             patch("src.config.settings.settings.app.public_base_url", "https://x.example.com"):
            repo.return_value.config.tenant_events_enabled = True
            repo.return_value.config.ttl_seconds = 3600
            repo.return_value.connection_factory = lambda: FakeConn()
            pub.return_value = {"id": "n1"}
            producer.publish_binding_alert("t1", "account_offline", "bind_1",
                                           account_name="小团长", detail="wechat_online_false_3")
            params = pub.call_args.kwargs["parameters"]
            assert params["qr_url"].startswith("https://x.example.com/api/saas/channels/wechat-rpa/bind_1/login-qr?ticket=")


class TestRender:
    def test_account_offline_qr_line_appended(self):
        from src.notifications.events import render_message_text
        title, body = render_message_text(
            "wechat_rpa.binding_alert",
            {"bind_id": "b1", "alert_type": "account_offline", "account_name": "小团长", "detail": "",
             "qr_url": "https://x.example.com/api/saas/channels/wechat-rpa/b1/login-qr?ticket=abc"})
        assert "登录二维码" in body
        assert "https://x.example.com/api/saas/channels/wechat-rpa/b1/login-qr?ticket=abc" in body

    def test_account_offline_no_qr_no_line(self):
        from src.notifications.events import render_message_text
        title, body = render_message_text(
            "wechat_rpa.binding_alert",
            {"bind_id": "b1", "alert_type": "account_offline", "account_name": "小团长", "detail": ""})
        assert "登录二维码" not in body

    def test_config_drift_render(self):
        from src.notifications.events import render_message_text
        title, body = render_message_text(
            "wechat_rpa.binding_alert",
            {"bind_id": "b1", "alert_type": "config_drift", "account_name": "别人家的号", "detail": "",
             "expected_account_name": "小团长"})
        assert "别人家的号" in body and "小团长" in body
        assert "退出并重新登录" in body  # no_detail 恢复指引（新按钮口径）

    def test_strict_dto_accepts_new_fields(self):
        from src.notifications.events import WechatRpaBindingAlertParameters
        p = WechatRpaBindingAlertParameters(
            bind_id="b1", alert_type="account_offline", qr_url="https://x/y", expected_account_name="小团长")
        assert p.qr_url == "https://x/y" and p.expected_account_name == "小团长"


class TestLogoutCmdMailbox:
    """退出重登指令信箱：读即删、非本指令动作不消费。"""

    def test_pop_consumes_once(self, fake_redis):
        from src.saas.api.wechat_rpa import _pop_logout_cmd
        from src.core.cache_utils import CacheKeys, set_cached
        set_cached(CacheKeys.WECHAT_RPA_CMD, "b1",
                   value={"action": "logout_relogin", "ts": 1}, ttl=600)
        assert _pop_logout_cmd("b1") is True
        assert _pop_logout_cmd("b1") is False  # 读即删

    def test_unknown_action_not_consumed(self, fake_redis):
        from src.saas.api.wechat_rpa import _pop_logout_cmd
        from src.core.cache_utils import CacheKeys, set_cached
        set_cached(CacheKeys.WECHAT_RPA_CMD, "b1",
                   value={"action": "other"}, ttl=600)
        assert _pop_logout_cmd("b1") is False

    def test_empty_mailbox(self, fake_redis):
        from src.saas.api.wechat_rpa import _pop_logout_cmd
        assert _pop_logout_cmd("missing") is False
