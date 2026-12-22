"""Phase 8e 独立验证：ProxyLLMGateway 的 purpose 契约与进度上报行为。

覆盖开发测试未直接覆盖的两端：
- ProxyLLMGateway.chat 负载里的 purpose：显式传入原样携带；未传时回退
  current_stage，再回退 "llm"（用 httpx.MockTransport 拦截，不发真实请求）。
- CliProgressReporter.__call__ 不再写 gateway.current_stage（计费段名称改为
  调用点显式传），仍同步 current_association，进度事件 step 推断不变。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


def _load_cli_module(monkeypatch, name):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop(name, None)
    module = __import__(name, fromlist=["*"])
    yield module
    sys.modules.pop(name, None)


@pytest.fixture()
def proxy_module(monkeypatch):
    yield from _load_cli_module(monkeypatch, "runtime.proxy_gateway")


@pytest.fixture()
def reporter_module(monkeypatch):
    yield from _load_cli_module(monkeypatch, "runtime.progress_reporter")


def _chat_payload(captured, body=None):
    """拦截 POST /llm/chat 并记录 JSON 负载的 MockTransport handler。"""

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json=body
            if body is not None
            else {
                "content": "ok",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "model": "deepseek-chat",
                "provider": "deepseek",
                "billing": {"raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 9.9},
            },
        )

    return handler


class TestProxyChatPurposeContract:

    def test_class_marks_accepts_billing_purpose(self, proxy_module):
        """类标记 accepts_billing_purpose=True：billing_chat_kwargs 据此传 purpose。"""
        from src.services.association_billing_stage import billing_chat_kwargs

        assert proxy_module.ProxyLLMGateway.accepts_billing_purpose is True
        gateway = proxy_module.ProxyLLMGateway("http://test-server", "token")
        assert billing_chat_kwargs(gateway, "任意名称") == {"purpose": "任意名称"}

    def test_explicit_purpose_carried_in_payload(self, proxy_module):
        """显式 purpose 原样进入负载（服务端落账 stage=purpose）。"""
        captured: list = []
        gateway = proxy_module.ProxyLLMGateway("http://test-server", "token")
        gateway._client = httpx.Client(transport=httpx.MockTransport(_chat_payload(captured)))
        gateway.current_stage = "绝不能出现"

        import asyncio

        asyncio.run(gateway.chat(
            messages=[{"role": "user", "content": "hi"}],
            purpose="协会信息收集·提取官网页面信息",
        ))

        assert captured[0]["purpose"] == "协会信息收集·提取官网页面信息"

    @pytest.mark.asyncio
    async def test_missing_purpose_falls_back_to_current_stage(self, proxy_module):
        """未显式传 purpose 时回退 current_stage（兼容旧调用方式）。"""
        captured: list = []
        gateway = proxy_module.ProxyLLMGateway("http://test-server", "token")
        gateway._client = httpx.Client(transport=httpx.MockTransport(_chat_payload(captured)))
        gateway.current_stage = "search_profile"

        await gateway.chat(messages=[{"role": "user", "content": "hi"}])

        assert captured[0]["purpose"] == "search_profile"

    @pytest.mark.asyncio
    async def test_missing_purpose_and_stage_falls_back_to_llm(self, proxy_module):
        """未传 purpose 且 current_stage 为空时回退 "llm"。"""
        captured: list = []
        gateway = proxy_module.ProxyLLMGateway("http://test-server", "token")
        gateway._client = httpx.Client(transport=httpx.MockTransport(_chat_payload(captured)))

        await gateway.chat(messages=[{"role": "user", "content": "hi"}])

        assert captured[0]["purpose"] == "llm"

    @pytest.mark.asyncio
    async def test_explicit_unknown_purpose_is_treated_as_unset(self, proxy_module):
        """显式 purpose="unknown" 视为未设置（"unknown" 不是有效计费段名称）。"""
        captured: list = []
        gateway = proxy_module.ProxyLLMGateway("http://test-server", "token")
        gateway._client = httpx.Client(transport=httpx.MockTransport(_chat_payload(captured)))
        gateway.current_stage = "official_profile"

        await gateway.chat(messages=[{"role": "user", "content": "hi"}], purpose="unknown")

        assert captured[0]["purpose"] == "official_profile"


class TestProgressReporterNoStageWrites:

    def test_callback_syncs_association_but_never_writes_current_stage(self, reporter_module):
        """进度回调只同步 current_association；current_stage 保持调用点原值不被覆盖。"""
        reporter = reporter_module.CliProgressReporter()
        gateway = SimpleNamespace(current_association="", current_stage="KEEP_ME")
        reporter.gateway = gateway

        reporter("[测试协会] 正在采集官网信息")

        assert gateway.current_association == "测试协会"
        assert gateway.current_stage == "KEEP_ME"

    def test_step_inference_unchanged(self, reporter_module, monkeypatch):
        """进度事件的 step 推断不变（界面进度图标用，与计费无关）。"""
        events: list = []
        monkeypatch.setattr(reporter_module, "emit_progress", lambda **kw: events.append(kw))
        reporter = reporter_module.CliProgressReporter()
        reporter.gateway = SimpleNamespace(current_association="", current_stage="")

        reporter("[协会A] 正在采集基础信息")
        reporter("[协会B] 正在打开官网采集：首页")
        reporter("[协会C] 正在微信搜索秘书长")
        reporter("[协会D] 正在微信检索联系电话")

        assert [e["step"] for e in events] == [
            "search_profile", "official_profile", "wechat_search_leader", "wechat_mobile",
        ]
