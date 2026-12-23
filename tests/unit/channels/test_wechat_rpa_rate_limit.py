"""wechat_rpa 风控限频单测（Redis 内存降级后端）：日限/突发熔断/熔断恢复。"""

from unittest.mock import patch

import pytest

from src.channels.wechat_rpa import rate_limit
from src.core.redis_client import _InMemoryFallback


@pytest.fixture
def fake_redis(monkeypatch):
    f = _InMemoryFallback()

    class FakeClient:
        def make_key(self, prefix, rest):
            return "%s:%s" % (prefix, rest)

        def __getattr__(self, name):
            return getattr(f, name)

    monkeypatch.setattr("src.channels.wechat_rpa.rate_limit.redis_client", FakeClient())
    return f


class TestDailyLimit:
    def test_within_limit(self, fake_redis, monkeypatch):
        monkeypatch.setattr(rate_limit, "BURST_LIMIT", 10 ** 9)  # 本用例只测日限
        for i in range(30):
            r = rate_limit.check_and_count("b1", "1@chatroom")
            if i < 29:
                assert r is None
        # 第 31 条超单群日限 30
        assert rate_limit.check_and_count("b1", "1@chatroom")["detail"] == "group_daily"
        # 其他群不受影响
        assert rate_limit.check_and_count("b1", "2@chatroom") is None

    def test_account_daily(self, fake_redis, monkeypatch):
        monkeypatch.setattr(rate_limit, "BURST_LIMIT", 10 ** 9)
        for i in range(rate_limit.ACCOUNT_DAILY_LIMIT):
            # 每条换群，绕开单群日限，专测账号日限
            assert rate_limit.check_and_count("b2", "g%d" % i) is None
        assert rate_limit.check_and_count("b2", "g_new")["detail"] == "account_daily"


class TestBurst:
    def test_burst_opens_circuit(self, fake_redis):
        for _ in range(rate_limit.BURST_LIMIT):
            rate_limit.check_and_count("b3", "g1")
        result = rate_limit.check_and_count("b3", "g1")
        assert result is not None
        assert rate_limit.is_circuit_open("b3") is True
        # 熔断期间一切请求被拒
        assert rate_limit.check_and_count("b3", "other")["reason"] == "circuit_open"

    def test_open_circuit_expires(self, fake_redis, monkeypatch):
        rate_limit.open_circuit("b4", "test", pause_sec=1)
        assert rate_limit.is_circuit_open("b4") is True
        fake_redis._ttls[list(fake_redis._data.keys())[0]] = 0
        assert rate_limit.is_circuit_open("b4") is False


class TestSnapshot:
    def test_shape(self, fake_redis):
        snap = rate_limit.rate_snapshot("b5")
        assert set(snap.keys()) == {"circuit_open", "circuit", "account_today"}
        assert snap["circuit_open"] is False
