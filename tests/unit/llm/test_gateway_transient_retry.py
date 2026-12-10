"""LLM Gateway 同 provider 瞬时错误重试单元测试

覆盖 _call_with_pool 的重试循环（2026-12-01 runner_9e08e018… 事故：
单 provider 环境 failover 不启用，agent 主循环一次 DeepSeek 503 直接
终结 13 分钟、42.96 积分的执行）：
- 5xx / 429 瞬时错误按退避重试，成功后返回结果
- 退避耗尽仍失败则抛出最后一次错误
- 非瞬时错误（4xx 等）立即失败，不重试
"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.llm.errors import ProviderHTTPError
from src.llm.gateway import (
    _PROVIDER_RETRY_MAX_ATTEMPTS,
    LLMGateway,
)


def _new_gateway() -> LLMGateway:
    """绕过 __init__ 构造，避免拉起 provider/KeyPool 创建"""
    return LLMGateway.__new__(LLMGateway)


def _install_pool_and_provider(gw: LLMGateway, provider_chat) -> SimpleNamespace:
    """装配最小 Key 池 + Provider，返回 provider 便于断言调用次数"""

    @asynccontextmanager
    async def acquire():
        yield "test-key"

    gw.provider_name = "deepseek"
    gw._model_codes = {}
    gw._failover_enabled = False
    gw._key_pool = SimpleNamespace(acquire=acquire)
    provider = SimpleNamespace(model="deepseek-flash", chat=provider_chat)
    return provider


class TestTransientRetry:
    async def test_503_retried_then_success(self):
        """前两次 503、第三次成功 -> 重试后返回结果"""
        calls = {"n": 0}

        async def provider_chat(**kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ProviderHTTPError("HTTP 503: Service is too busy", status_code=503)
            return {"content": "ok", "finish_reason": "stop"}

        gw = _new_gateway()
        provider = _install_pool_and_provider(gw, provider_chat)
        with patch("src.llm.gateway._build_provider", return_value=provider), \
             patch("src.llm.gateway.asyncio.sleep", new_callable=AsyncMockSpy) as mock_sleep:
            result = await gw.chat(
                [{"role": "user", "content": "hi"}], max_tokens=100,
            )
        assert result["content"] == "ok"
        assert calls["n"] == 3
        assert mock_sleep.await_count == 2  # 第 2、3 次尝试前各退避一次

    async def test_retry_exhausted_raises_last_error(self):
        """持续 503 -> 尝试 _PROVIDER_RETRY_MAX_ATTEMPTS 次后抛最后一次错误"""
        calls = {"n": 0}

        async def provider_chat(**kwargs):
            calls["n"] += 1
            raise ProviderHTTPError("HTTP 503: Service is too busy", status_code=503)

        gw = _new_gateway()
        provider = _install_pool_and_provider(gw, provider_chat)
        with patch("src.llm.gateway._build_provider", return_value=provider), \
             patch("src.llm.gateway.asyncio.sleep", new_callable=AsyncMockSpy):
            with pytest.raises(ProviderHTTPError):
                await gw.chat([{"role": "user", "content": "hi"}], max_tokens=100)
        assert calls["n"] == _PROVIDER_RETRY_MAX_ATTEMPTS

    async def test_4xx_not_retried(self):
        """4xx（除 429）非瞬时错误立即失败，不重试"""
        calls = {"n": 0}

        async def provider_chat(**kwargs):
            calls["n"] += 1
            raise ProviderHTTPError("HTTP 401: invalid key", status_code=401)

        gw = _new_gateway()
        provider = _install_pool_and_provider(gw, provider_chat)
        with patch("src.llm.gateway._build_provider", return_value=provider), \
             patch("src.llm.gateway.asyncio.sleep", new_callable=AsyncMockSpy) as mock_sleep:
            with pytest.raises(ProviderHTTPError):
                await gw.chat([{"role": "user", "content": "hi"}], max_tokens=100)
        assert calls["n"] == 1
        assert mock_sleep.await_count == 0

    async def test_429_retried(self):
        """429 限流属瞬时错误，触发重试"""
        calls = {"n": 0}

        async def provider_chat(**kwargs):
            calls["n"] += 1
            if calls["n"] < 2:
                raise ProviderHTTPError("HTTP 429: rate limited", status_code=429)
            return {"content": "ok", "finish_reason": "stop"}

        gw = _new_gateway()
        provider = _install_pool_and_provider(gw, provider_chat)
        with patch("src.llm.gateway._build_provider", return_value=provider), \
             patch("src.llm.gateway.asyncio.sleep", new_callable=AsyncMockSpy):
            result = await gw.chat([{"role": "user", "content": "hi"}], max_tokens=100)
        assert result["content"] == "ok"
        assert calls["n"] == 2

    async def test_chat_with_tools_path_also_retried(self):
        """chat_with_tools（failover 关闭时走 chat -> _call_with_pool）同样受益"""
        calls = {"n": 0}

        async def provider_chat(**kwargs):
            calls["n"] += 1
            if calls["n"] < 2:
                raise ProviderHTTPError("HTTP 502: bad gateway", status_code=502)
            return {"content": "ok", "finish_reason": "stop", "tool_calls": []}

        gw = _new_gateway()
        provider = _install_pool_and_provider(gw, provider_chat)
        with patch("src.llm.gateway._build_provider", return_value=provider), \
             patch("src.llm.gateway.asyncio.sleep", new_callable=AsyncMockSpy):
            result = await gw.chat_with_tools(
                [{"role": "user", "content": "hi"}], tools=[], max_tokens=100,
            )
        assert result["content"] == "ok"
        assert calls["n"] == 2


class AsyncMockSpy:
    """可断言 await 次数的异步空操作"""

    def __init__(self):
        self.await_count = 0

    async def __call__(self, *args, **kwargs):
        self.await_count += 1
