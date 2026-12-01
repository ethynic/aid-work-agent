"""PPT analysis must reach the model as valid, bounded JSON."""

import json
from types import SimpleNamespace

from pptx import Presentation
import pytest

from src.services.agent_runner.runtime.executor import CompatibilityControl
from src.services.agent_runner.runtime.tools import ToolDispatcher
from src.services.ppt import AnalyzeTemplateRequest, PptContext, PptService
from src.tools.context import ToolExecutionContext
from src.tools.executor import ToolExecutor
from src.tools.ppt import PptProcessTool
from src.tools.registry import ToolRegistry
from tests.unit._agent_runtime_seam import Model, call, completion, execution_state, run_engine, tool_messages_of


@pytest.fixture
def analysis_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(PptProcessTool, "_get_output_dir", lambda self: tmp_path)
    registry = ToolRegistry()
    registry.register(PptProcessTool())
    dispatcher = ToolDispatcher(
        catalog=SimpleNamespace(
            _get_tools=registry.get_tool_definitions,
            _get_tool_display_name=lambda *_: "PPT生成",
        ),
        registry=registry,
        executor=ToolExecutor(registry),
        control_tools=SimpleNamespace(controls={}, context=ToolExecutionContext()),
        local=None,
        skills=None,
        plan_manager=SimpleNamespace(get_plan=lambda _: None, get_next_pending_task=lambda _: None),
        subagent_config=None,
        control=CompatibilityControl(),
    )

    async def analyze(path, cursor=None):
        arguments = {"operation": "analyze_template", "template": str(path)}
        if cursor is not None:
            arguments["analysis_cursor"] = cursor
        model = Model(completion("", [call("analyze", "ppt_process", arguments)]), completion("完成"))
        state = execution_state()
        await run_engine(state, model, dispatcher)
        return tool_messages_of(model)[0]["content"], state.tools["analyze"]

    return analyze


def _template(tmp_path, bodies):
    ppt = Presentation()
    for index, body in enumerate(bodies):
        slide = ppt.slides.add_slide(ppt.slide_layouts[1])
        slide.shapes.title.text = f"来源页 {index}"
        slide.placeholders[1].text = body
    path = tmp_path / "guide.pptx"
    ppt.save(path)
    return path


@pytest.mark.asyncio
async def test_analysis_over_generic_truncation_threshold_keeps_middle_slide_evidence(tmp_path, analysis_dispatch):
    bodies = [f"填充依据{i} " + "轨" * 520 for i in range(15)]
    raw, fact = await analysis_dispatch(_template(tmp_path, bodies))

    assert "已截断" not in raw
    assert 12_000 < len(raw) <= 16_000
    assert fact.preserve_content
    payload = json.loads(raw)
    assert "_no_truncate" not in payload
    assert len(payload["analysis"]["slides"]) == 15
    assert [record["texts"][1]["text"] for record in payload["analysis"]["slides"]] == bodies


@pytest.mark.asyncio
async def test_large_analysis_lists_sources_and_can_read_a_middle_slide_without_losing_service_data(
    tmp_path, analysis_dispatch
):
    bodies = [f"替换依据{i} " + "足" * 1400 for i in range(41)]
    path = _template(tmp_path, bodies)
    raw, _ = await analysis_dispatch(path)
    assert "已截断" not in raw
    assert len(raw) <= 16_000
    catalog = json.loads(raw)["analysis"]
    assert catalog["view"] == "catalog"
    assert catalog["slide_count"] == 41
    assert catalog["next_cursor"]
    assert bodies[0] not in raw

    seen = set()
    while next_cursor := catalog.get("next_cursor"):
        assert next_cursor not in seen
        seen.add(next_cursor)
        later, _ = await analysis_dispatch(path, next_cursor)
        catalog = json.loads(later)["analysis"]
    assert catalog["slides"][-1]["index"] == 40

    raw, _ = await analysis_dispatch(path, "slides:30")
    assert len(raw) <= 16_000
    selected = json.loads(raw)["analysis"]["slides"]
    assert [item["index"] for item in selected] == [30]
    assert selected[0]["texts"][1]["text"] == bodies[30]

    raw, _ = await analysis_dispatch(path, "layouts:1")
    layout = json.loads(raw)["analysis"]["layouts"][0]
    assert layout["index"] == 1
    assert any(item["idx"] == 0 and item["has_text"] for item in layout["placeholders"])

    direct = await PptService().process(AnalyzeTemplateRequest(template=str(path)), PptContext(tmp_path, tmp_path))
    assert len(direct.details["analysis"]["slides"]) == 41
    assert direct.details["analysis"]["slides"][30]["texts"][1]["text"] == bodies[30]


@pytest.mark.asyncio
async def test_single_oversized_text_shape_can_be_read_in_bounded_fragments(tmp_path, analysis_dispatch):
    body = "长文" * 17000 + "末尾填充依据"
    path = _template(tmp_path, [body])
    raw, _ = await analysis_dispatch(path, "slides:0")
    strings = []
    seen = set()
    while True:
        assert "已截断" not in raw
        assert len(raw) <= 16_000
        analysis = json.loads(raw)["analysis"]
        strings.extend(item["text"] for item in analysis["slides"][0]["texts"] if item["shape"] == "Content Placeholder 2")
        cursor = analysis.get("next_cursor")
        if cursor is None:
            break
        assert cursor not in seen
        seen.add(cursor)
        raw, _ = await analysis_dispatch(path, cursor)
    assert "".join(strings) == body
