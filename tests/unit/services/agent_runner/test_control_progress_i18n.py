"""Runner 控制工具进度文案 i18n（2026-12-03 反馈：英文界面出现固定中文）。

契约：
- ControlToolAdapter 的进度事件文案走 src/core/i18n 的 t()，locale 按 agent
  默认链显式解析（Runner 无 HTTP 链路，i18n 规范 §3）；无租户上下文回落 zh-CN。
- use_skill / skill_execute / delegate_to_subagent / create_plan / clarify /
  ask_user / checkout_session_file 的进度自由文本不再硬编码中文。
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.agent

from src.services.agent_runner.runtime.controls import ControlToolAdapter
from src.tools.context import ToolExecutionContext


def _adapter():
    return ControlToolAdapter(
        controls={}, skills=SimpleNamespace(check=lambda state, skill: None),
        registry=None, plan_manager=None, clarification_store=None,
        context=ToolExecutionContext(tenant_id=None, user_id=None, session_id="s1"),
        user_input="x")


class TestControlProgressI18n:
    def test_no_tenant_context_falls_back_to_zh(self):
        """无租户上下文（DB 解析全空）回落 zh-CN，且不触发 DB 查询。"""
        adapter = _adapter()
        assert adapter._locale() == "zh-CN"
        assert adapter._text("skill_loaded", name="web-search-pro") == "📦 已加载技能: web-search-pro"

    def test_agent_locale_resolved_and_explicitly_passed(self):
        """有租户/实例上下文时按 agent 默认链解析并显式传 locale（fail-open 由 resolver 保证）。"""
        adapter = _adapter()
        adapter.context = ToolExecutionContext(tenant_id="tenant_1", user_id=None, session_id="s1",
                                               subagent_id="ai-lead-gen")
        with patch("src.services.locale_resolver.resolve_agent_default_locale",
                   return_value="en") as mock_resolve:
            text = adapter._text("skill_execute_failed", name="web-search-pro", preview="boom")
        assert text == '❌ Skill "web-search-pro" failed: boom'
        mock_resolve.assert_called_once_with("tenant_1", "ai-lead-gen")

    @pytest.mark.asyncio
    async def test_use_skill_event_uses_localized_text(self):
        """use_skill 进度事件 data 为 t() 产物，不再是 f-string 硬编码。"""
        from src.core.agent_events import make_event

        adapter = _adapter()
        state = SimpleNamespace(
            identity=SimpleNamespace(tenant_id=None, user_id=None, session_id="s1"),
            resources={}, loaded_skills={})

        async def _execute(**kwargs):
            return {"success": True, "content": "guide", "skill_version": "1.0.0"}

        adapter.controls = {"use_skill": SimpleNamespace(execute=_execute)}
        with patch("src.services.locale_resolver.resolve_agent_default_locale",
                   return_value="en"):
            adapter.context = ToolExecutionContext(tenant_id="tenant_1", user_id=None,
                                                   session_id="s1", subagent_id="ai-lead-gen")
            adapter.registry = SimpleNamespace(get=lambda name: None)
            call = SimpleNamespace(id="call-1", name="use_skill",
                                   arguments={"skill": "web-search-pro"})
            events = [item async for item in adapter.execute(state, call)]
        progress = [e for e in events if isinstance(e, dict) and e.get("type") == "progress"]
        assert progress, "use_skill 应产出 progress 事件"
        assert progress[0]["data"] == "📦 Skill loaded: web-search-pro"
        # 其余事件构造不受影响（make_event 基线）
        assert make_event("progress", data="x")["type"] == "progress"

    def test_clarify_and_reexec_texts_localized(self):
        """delegate 子执行澄清回复文案与重试失败 final_output 走 t()（P2-1 修复）。"""
        adapter = _adapter()
        assert adapter._text("clarify_fallback") == "需要补充信息"
        assert adapter._text("clarify_response", name="ai-lead-gen", question="要几个公司？") == (
            "\n❓ **ai-lead-gen** 需要补充信息：要几个公司？\n请提供以上信息，系统将自动继续执行任务。")
        assert adapter._text("reexec_failed", error=adapter._text("reexec_failed_error")) == (
            "\n❌ 重新执行任务失败：重新执行失败")
        with patch("src.services.locale_resolver.resolve_agent_default_locale",
                   return_value="en"):
            assert adapter._text("clarify_fallback") == "Additional information needed"
            assert adapter._text("reexec_failed", error="boom") == "\n❌ Failed to re-run the task: boom"
