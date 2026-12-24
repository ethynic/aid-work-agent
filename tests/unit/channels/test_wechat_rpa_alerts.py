"""wechat_rpa 绑定告警扫描单测（M5）：离线计数/掉线计数/漂移/熔断/通知翻转。"""

import time
from unittest.mock import patch

import pytest

from src.channels.wechat_rpa import alerts
from src.core.redis_client import _InMemoryFallback


@pytest.fixture
def fake_redis(monkeypatch):
    """内存降级 Redis：cache_utils 命名空间整体替换（alerts 经 get_cached/set_cached
    走 cache_utils.redis_client，rate_limit 经自身命名空间引用，一并覆盖）。"""
    f = _InMemoryFallback()

    class FakeClient:
        def make_key(self, prefix, rest=""):
            return "%s:%s" % (prefix, rest) if rest else prefix

        def __getattr__(self, name):
            return getattr(f, name)

    fake = FakeClient()
    monkeypatch.setattr("src.channels.wechat_rpa.alerts.redis_client", fake)
    monkeypatch.setattr("src.core.cache_utils.redis_client", fake)
    monkeypatch.setattr("src.channels.wechat_rpa.rate_limit.redis_client", fake)
    return f


def _bind(config_id="bind_1", status="active", tenant_id="t1", account_name="小团长"):
    return {"config_id": config_id, "status": status, "tenant_id": tenant_id,
            "name": "绑定一", "config": {"account_name": account_name,
                                          "monitored_targets": []}}


def _hb(online=True, ts=None, drift=False, circuit_open=False):
    return {"ts": ts if ts is not None else int(time.time()),
            "wechat_online": online, "config_drift": drift,
            "account_name": "小团长", "account_wxid": "wx_1",
            "sender": {"circuit_open": circuit_open}}


class TestScanOnce:
    def test_fresh_heartbeat_no_alerts(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", _hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            summary = alerts.scan_once()
        assert summary["total"] == 1
        assert summary["offline"] == 0 and summary["account_offline"] == 0
        pub.assert_not_called()
        state = alerts.load_state("bind_1")
        assert state["hb_miss"] == 0 and state["offline_cnt"] == 0
        assert state["alerts"] == {}

    def test_connector_offline_after_3_misses(self, fake_redis):
        # 心跳见过一次后消失（陈旧）：连续 3 轮扫描后连接器离线告警在途 + 通知发布
        fake_redis.set("wrc_hb:bind_1", _hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()  # 首轮新鲜心跳：见过但不告警
            fake_redis.delete("wrc_hb:bind_1")
            for _ in range(2):
                alerts.scan_once()
                assert "connector_offline" not in alerts.load_state("bind_1")["alerts"]
            alerts.scan_once()
            state = alerts.load_state("bind_1")
            assert "connector_offline" in state["alerts"]
            assert pub.call_count == 1
            args = pub.call_args
            assert args.args[1] == "connector_offline" and args.args[2] == "bind_1"
        summary = alerts.get_summary()
        assert summary["offline"] == 1

    def test_recovery_clears_alert(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", _hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert"):
            alerts.scan_once()
            fake_redis.delete("wrc_hb:bind_1")
            for _ in range(3):
                alerts.scan_once()
            assert "connector_offline" in alerts.load_state("bind_1")["alerts"]
            fake_redis.set("wrc_hb:bind_1", _hb(), ex=300)
            alerts.scan_once()
            state = alerts.load_state("bind_1")
            assert "connector_offline" not in state["alerts"]
            assert state["hb_miss"] == 0

    def test_account_offline_after_3_rounds(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", _hb(online=False), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
            alerts.scan_once()
            assert "account_offline" not in alerts.load_state("bind_1")["alerts"]
            alerts.scan_once()
            assert "account_offline" in alerts.load_state("bind_1")["alerts"]
            # 连接器在线（快照新鲜），只发掉线通知不发离线通知
            assert pub.call_count == 1
            assert pub.call_args.args[1] == "account_offline"

    def test_config_drift_notification(self, fake_redis):
        # 2026-12-24 用户裁决：登录账号与接管账号不符也算断联，按断联通知触达
        fake_redis.set("wrc_hb:bind_1", _hb(drift=True), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
        state = alerts.load_state("bind_1")
        assert "config_drift" in state["alerts"]
        assert pub.call_count == 1
        assert pub.call_args.args[1] == "config_drift"
        assert alerts.is_drift("bind_1") is True
        assert alerts.get_summary()["drift"] == 1

    def test_circuit_from_platform_rate_limit(self, fake_redis):
        from src.channels.wechat_rpa import rate_limit
        rate_limit.open_circuit("bind_1", "burst_16_in_10min")
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert") as pub:
            alerts.scan_once()
        assert "circuit" in alerts.load_state("bind_1")["alerts"]
        pub.assert_not_called()
        assert alerts.get_summary()["circuit"] == 1

    def test_circuit_from_connector_sender(self, fake_redis):
        fake_redis.set("wrc_hb:bind_1", _hb(circuit_open=True), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert"):
            alerts.scan_once()
        assert "circuit" in alerts.load_state("bind_1")["alerts"]

    def test_draft_and_disabled_not_scanned(self, fake_redis):
        binds = [_bind("bind_d", status="draft"), _bind("bind_x", status="disabled")]
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=binds), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert"):
            summary = alerts.scan_once()
        assert summary["total"] == 0
        # disabled 绑定的告警态键被清理
        assert alerts.load_state("bind_x")["alerts"] == {}

    def test_notify_publish_failure_marks_notified(self, fake_redis):
        # 通知发布失败不重试轰炸：置位 _notified，下轮不再发布
        fake_redis.set("wrc_hb:bind_1", _hb(), ex=300)
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind()]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert",
                   return_value=False) as pub:
            alerts.scan_once()  # 见过心跳
            fake_redis.delete("wrc_hb:bind_1")
            for _ in range(3):
                alerts.scan_once()
            assert pub.call_count == 1
            for _ in range(3):
                alerts.scan_once()
            assert pub.call_count == 1


class TestPendingNeverConnected:
    def test_pending_without_heartbeat_no_offline_alert(self, fake_redis):
        """待连接（pending）且连接器从未接入：不累计离线、不告警（待连接 ≠ 离线）。"""
        binds = [_bind("bind_p", status="pending")]
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=binds), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert"):
            for _ in range(5):
                alerts.scan_once()
        state = alerts.load_state("bind_p")
        assert state["hb_miss"] == 0
        assert "connector_offline" not in state["alerts"]

    def test_offline_counting_starts_after_first_heartbeat(self, fake_redis):
        """一旦见过心跳，后续缺失恢复正常累计（disable→enable 重启用场景）。"""
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_channel_type",
                   return_value=[_bind("bind_q", status="pending")]), \
             patch("src.notifications.wechat_rpa_producer.publish_binding_alert"):
            fake_redis.set("wrc_hb:bind_q", _hb(), ex=300)
            alerts.scan_once()
            assert alerts.load_state("bind_q").get("hb_ever_seen") is True
            fake_redis.delete("wrc_hb:bind_q")
            for _ in range(3):
                alerts.scan_once()
            assert "connector_offline" in alerts.load_state("bind_q")["alerts"]
