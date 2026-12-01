"""The Runner exposes its materialized PPTX to the PPT tool in the same execution."""

import base64
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from pptx import Presentation
import pytest

from src.core.agent_engine.contracts import AgentMode, DispatchResult, ExecutionState, Identity, ToolCall
from src.services.agent_runner.resource_paths import workspace_directory
from src.services.agent_runner.runtime.attachments import AttachmentAssembler
from src.services.agent_runner.runtime.tools import ToolDispatcher
from src.tools.context import ToolExecutionContext
from src.tools.executor import ToolExecutor
from src.tools.ppt import PptProcessTool
from src.tools.registry import ToolRegistry


def _prepare_template(resource_root: Path, identity: Identity, execution_id: str, title: str):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = title
    buffer = BytesIO()
    deck.save(buffer)
    attachments = [{
        "type": "file",
        "name": "template.pptx",
        "mime_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "content": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }]
    assembler = AttachmentAssembler(workspace_directory(resource_root, identity, execution_id))
    prompt, _, workspace = assembler.prepare("请分析模板", attachments, identity, skill_registry=None)
    template = Path(workspace) / "template.pptx"
    assert str(template) in prompt
    return template, workspace


@pytest.mark.asyncio
async def test_ppt_dispatch_uses_its_own_materialized_attachment_workspace(tmp_path, monkeypatch):
    identity = Identity("ppt-tenant", "ppt-user", "ppt-session")
    resource_root = tmp_path / "resources"
    owned, workspace = _prepare_template(resource_root, identity, "ppt-current", "当前任务模板")
    other, _ = _prepare_template(resource_root, identity, "ppt-other", "其他任务模板")
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path / "storage"))
    state = ExecutionState(
        identity=identity,
        execution_id="ppt-current",
        role=AgentMode.MASTER,
        system_prompt="fixture",
        messages=[],
    )
    state.resources["workspace"] = workspace
    registry = ToolRegistry()
    registry.register(PptProcessTool())
    dispatcher = ToolDispatcher(
        catalog=SimpleNamespace(_get_tools=registry.get_tool_definitions),
        registry=registry,
        executor=ToolExecutor(registry),
        control_tools=SimpleNamespace(
            controls={},
            context=ToolExecutionContext(tenant_id=identity.tenant_id, user_id=identity.user_id),
        ),
        local=None,
        skills=None,
        plan_manager=SimpleNamespace(get_plan=lambda _: None, get_next_pending_task=lambda _: None),
        subagent_config=None,
        control=SimpleNamespace(),
    )

    async def analyze(call_id, template):
        call = ToolCall(call_id, "ppt_process", {"operation": "analyze_template", "template": str(template)})
        return [result async for result in dispatcher.dispatch(state, call)
                if isinstance(result, DispatchResult)][-1]

    result = await analyze("current-template", owned)
    assert result.success, result.content
    assert result.content["analysis"]["slides"][0]["texts"][0]["text"] == "当前任务模板"

    rejected = await analyze("other-template", other)
    assert not rejected.success
    assert "授权目录" in rejected.content["error"]
    assert str(other) not in rejected.content["error"]
