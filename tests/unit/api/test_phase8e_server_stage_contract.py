"""Phase 8e 独立验证：服务端 /llm/chat 的 purpose 契约。

- purpose 只用于台账 stage（stage=req.purpose or "llm"），绝不转发给
  LLMGateway.chat（后者 **kwargs 会原样转给模型提供商）。
- 直连项目 LLMGateway 单例没有 accepts_billing_purpose 标记：
  billing_chat_kwargs 对它返回空 dict。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.services.association_billing_stage import (
    OFFICIAL_PROFILE_EXTRACT,
    billing_chat_kwargs,
)

pytestmark = pytest.mark.unit


class TestLlmChatPurposeContract:

    def test_purpose_not_forwarded_to_gateway_but_recorded_as_stage(self):
        """显式 purpose：网关收不到该参数，落账 stage == purpose。"""
        from src.api.client_routes import LlmChatRequest, llm_chat

        seen: dict = {}

        async def fake_chat(**kwargs):
            seen.update(kwargs)
            return {"content": "ok", "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

        gateway = SimpleNamespace(
            chat=fake_chat, get_model_name=lambda: "deepseek-chat", get_provider_name=lambda: "deepseek",
        )
        binding = SimpleNamespace(binding_id="cb_e8", tenant_id="tenant_e8")
        req = LlmChatRequest(
            messages=[{"role": "user", "content": "hi"}],
            purpose=OFFICIAL_PROFILE_EXTRACT,
        )
        recorded = {}
        with patch("src.api.client_routes._check_credit"), \
             patch("src.api.client_routes.llm_gateway", gateway), \
             patch("src.api.client_routes.ClientUsageLogDB.record_llm_usage",
                   side_effect=lambda **kw: recorded.update(kw) or {
                       "raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 9.9,
                   }):
            asyncio.run(llm_chat(req, binding))

        assert "purpose" not in seen, "purpose 不得转给模型提供商网关"
        assert recorded["stage"] == OFFICIAL_PROFILE_EXTRACT

    def test_default_purpose_falls_back_to_llm_stage(self):
        """服务端收到空 purpose 时 stage 记 "llm"（旧客户端未带名称仍可落账）。"""
        from src.api.client_routes import LlmChatRequest, llm_chat

        async def fake_chat(**kwargs):
            return {"content": "ok", "usage": {}}

        gateway = SimpleNamespace(
            chat=fake_chat, get_model_name=lambda: "deepseek-chat", get_provider_name=lambda: "deepseek",
        )
        binding = SimpleNamespace(binding_id="cb_e8", tenant_id="tenant_e8")
        req = LlmChatRequest(messages=[{"role": "user", "content": "hi"}], purpose="")
        recorded = {}
        with patch("src.api.client_routes._check_credit"), \
             patch("src.api.client_routes.llm_gateway", gateway), \
             patch("src.api.client_routes.ClientUsageLogDB.record_llm_usage",
                   side_effect=lambda **kw: recorded.update(kw) or {
                       "raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 9.9,
                   }):
            asyncio.run(llm_chat(req, binding))

        assert recorded["stage"] == "llm"


class TestRealProjectGatewayUnmarked:

    def test_real_llm_gateway_has_no_marker(self):
        """项目直连 LLMGateway 没有 accepts_billing_purpose 标记：
        billing_chat_kwargs 返回空 dict，不会把 purpose 转给提供商。"""
        from src.llm.gateway import llm_gateway

        assert getattr(llm_gateway, "accepts_billing_purpose", False) is False
        assert billing_chat_kwargs(llm_gateway, OFFICIAL_PROFILE_EXTRACT) == {}
