"""Only a completed segment authorizes one exact next card."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from src.local_tools import proxy_tool
from src.local_tools.ranked_greeting import advance, decision

pytestmark = pytest.mark.unit

BATCH = "11111111-1111-4111-8111-111111111111"
CONFIG = dict(job_id=BATCH, contact_limit=3, segment_size=3, segment_limit=2)
SCOPE = "a" * 64


def item(index, score, status="matched"):
    return dict(name="同名", score=score, status=status, key=str(index)*64)


def test_no_early_greeting_then_stable_ties_and_skip_without_spending_slot():
    state = advance({}, CONFIG, SCOPE, [item(1, 80), item(2, 96)], "limit_reached")
    assert decision(BATCH, state, [])["tool"] == "boss_resume_next"
    state = advance(state, CONFIG, SCOPE, [item(3, 96)], "limit_reached")
    first = decision(BATCH, state, [])
    assert first["arguments"]["candidate_ref"].endswith("2"*64)
    assert decision(BATCH, state, ["skipped"])["arguments"]["candidate_ref"].endswith("3"*64)
    assert decision(BATCH, state, ["sent", "sent"])["tool"] == "boss_resume_next"
    assert decision(BATCH, state, ["unknown"])["tool"] is None


def test_tail_terminal_and_explicit_screen_cap_only_match_actual_qualified_people():
    for reason in ("search_limit", "cancelled", "no_progress", "page_operation_failed"):
        state = advance({}, CONFIG, SCOPE, [item(1, 90)], reason)
        assert decision(BATCH, state, [])["tool"] is None
    for config,reason in [({**CONFIG,"screen_limit":2},"limit_reached"),(CONFIG,"recommendations_boundary")]:
        state = advance({}, config, SCOPE, [item(1, 90),item(2, 95, "unmatched")],reason)
        assert decision(BATCH, state, [])["arguments"]["candidate_ref"].endswith("1"*64)
        assert decision(BATCH, state, ["sent"])["tool"] is None


def test_default_segment_waits_until_twenty_then_uses_at_most_five_and_remaining_total():
    config = dict(job_id=BATCH, contact_limit=6)
    state = advance({}, config, SCOPE, [item(i, 80) for i in range(19)], "limit_reached")
    assert decision(BATCH,state,[])["tool"] == "boss_resume_next"
    state = advance(state, config, SCOPE, [item(9, 99)], "limit_reached")
    assert decision(BATCH,state,["sent"]*5)["tool"] == "boss_resume_next"
    state = advance(state, config, SCOPE, [item(1, 90),item(2, 95)], "recommendations_boundary", sent=5)
    assert decision(BATCH,state,["sent"])["tool"] is None


def test_authorization_is_separate_from_job_setting_and_required_before_automatic_contacts():
    model = proxy_tool.BossResumeBatchTool.InputModel
    assert model(limit=1).ranked is None
    # A null ranked field must never be accepted then silently removed from the frozen request.
    from src.tools.executor import normalize_provided_parameters
    with pytest.raises(ValidationError):
        normalize_provided_parameters(proxy_tool.BossResumeBatchTool, {"ranked": None})
    assert normalize_provided_parameters(proxy_tool.BossResumeBatchTool, {"limit": 1}) == {"limit": 1}
    for invalid in ({"contact_limit": 0}, {"contact_limit": None}, {"segment_size": False},
                    {"segment_limit": -1}, {"screen_limit": 2.5}, {"score": 99}):
        with pytest.raises(ValidationError):
            model(ranked={**CONFIG, **invalid})
    assert model(ranked=CONFIG).ranked == CONFIG


@pytest.mark.asyncio
async def test_only_a_signed_ranked_declaration_can_dispatch_new_mode(tmp_path, monkeypatch):
    from test_boss_card_age_filter import age_tool, boss_device
    dispatch = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(proxy_tool.LocalToolProxyTool, "_dispatch_and_wait", dispatch)
    old = boss_device(tmp_path, monkeypatch, age_tool())
    tool = proxy_tool.BossResumeBatchTool()
    result = await tool._dispatch_and_wait("t", "u", "s", old, {"ranked": CONFIG}, None)
    assert result["code"] == "RANKED_CAPABILITY_REQUIRED"
    dispatch.assert_not_called()
    assert (await tool._dispatch_and_wait("t", "u", "s", old, {"limit": 1}, None))["success"]
    schema = age_tool()
    schema["inputSchema"]["properties"]["ranked"] = {"type": "object"}
    new = boss_device(tmp_path, monkeypatch, schema)
    assert (await tool._dispatch_and_wait("t", "u", "s", new, {"ranked": CONFIG}, None))["success"]


@pytest.mark.asyncio
async def test_resume_proof_recomputes_original_ranked_scope_and_contacts(monkeypatch):
    import test_boss_card_age_filter as owner
    from src.core.agent_engine.contracts import CheckpointFailure

    original = owner.parent

    def ranked_parent(**kwargs):
        data = original(**kwargs)
        data["result_json"]["data"]["ranked_scope"] = SCOPE
        data["result_json"]["data"]["resumes"][0]["card_key"] = "d"*64
        return data

    monkeypatch.setattr(owner, "parent", ranked_parent)
    node, public = await owner._dispatched_next(monkeypatch, {"ranked": CONFIG, "age": {"min": 25}})
    assert owner._prove(node) == public
    assert public["ranked_scope"] == SCOPE and public["exclude_cards"] == ["d"*64]
    saved = node["resources"]["local_domain_phases"][owner.NEXT_REQUEST_PHASE.key("runner")]["result"]
    saved["ranked"] = dict(CONFIG, contact_limit=100)
    with pytest.raises(CheckpointFailure, match="LOCAL_RESUME_CONTINUATION_PROOF_INVALID"):
        owner._prove(node)


def test_new_recruiting_prompt_distinguishes_ranked_and_manual_without_changing_accepted_profile():
    from src.services.agent_runner.runtime.prompt_sources import PromptSources
    from src.core.agent_engine.contracts import AgentMode

    config = SimpleNamespace(dir_name="recruiting-operator", system_prompt="已冻结的人工流程")
    sources = SimpleNamespace(mode=AgentMode.STANDALONE, subagent_config=config,
        _load_knowledge_sources=lambda: [], _build_scope_rule=lambda: "",
        _build_language_rule=lambda: "", _load_extra_md=lambda: "", _load_template_files=lambda: [],
        _build_base_system_prompt=lambda **kwargs: kwargs["subagent_constraint"])
    prompt = PromptSources._build_system_prompt(sources)
    assert "只筛选或人工名单优先" in prompt and "boss_greet_selected" in prompt
    assert "segment_limit" in prompt and "contact_limit" in prompt
    assert config.system_prompt == "已冻结的人工流程"
    config.dir_name = "other"
    assert PromptSources._build_system_prompt(sources) == config.system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("stop", ["limit_reached", "recommendations_boundary", "page_operation_failed"])
async def test_batch_adapters_bind_surviving_scores_by_original_ordinal(monkeypatch, durable, stop):
    from src.local_tools import domain_flow, overlay_flow, ranked_greeting, resume_flow
    import src.tools.context as context

    args = dict(_trusted_tenant_id="tenant", _trusted_user_id="user", _session_id="session",
                ranked=CONFIG, limit=3)
    raw = dict(success=True, invocation_id=BATCH, effect="none", data=dict(
        job_name="工程师", ranked_scope=SCOPE, stop_reason=stop, failures=[dict(name="已跳过", error="无法读取")],
        resumes=[dict(candidate_name="同名", card_key=str(i)*64, job_name="工程师") for i in [1,2,3]]))
    summaries = [dict(candidate_name="同名", resume_id=i, match_score=score, match_status="matched", job_id=BATCH)
                 for i, score in [(1,73),(3,97)]]
    monkeypatch.setattr(proxy_tool.recruiting_job_service, "get_job", lambda *args: dict(job_name="工程师"))
    monkeypatch.setattr(ranked_greeting, "_record", lambda batch, items, reason, scope, kwargs:
        decision(batch,advance({},kwargs["ranked"],scope,items,reason),[]))
    read = AsyncMock(return_value=raw)
    tool = proxy_tool.BossResumeBatchTool()
    if durable:
        operation = SimpleNamespace(branch="device", ordinal=0, owner=SimpleNamespace(
            saved_phase=AsyncMock(return_value={"request":{"device_id":"device"}})))
        monkeypatch.setattr(context, "current_tool_execution_context", lambda: SimpleNamespace(
            tenant_id="tenant", agent_execution_id="exec", tool_call_id="call"))
        process = AsyncMock(side_effect=[dict(success=True,data=summaries[0]),
                                       dict(success=False,message="识别失败"),
                                       dict(success=True,data=summaries[1])])
        monkeypatch.setattr(resume_flow,"process_item",process)
        monkeypatch.setattr(overlay_flow,"run_base",read)

        async def run():
            return await domain_flow.resume_result(tool, operation, args, batch=True)
    else:
        monkeypatch.setattr(proxy_tool.LocalToolProxyTool,"execute",read)
        process = AsyncMock(side_effect=[(None,None,{}), ("RESUME_VL_FAILED", "识别失败", None), (None,None,{})])
        monkeypatch.setattr(proxy_tool,"_evaluate_resume_via_vl",process)
        monkeypatch.setattr(proxy_tool,"_bill_resume_recognition",AsyncMock())
        monkeypatch.setattr(proxy_tool,"_match_fields_from_evaluation",AsyncMock(side_effect=summaries))
        monkeypatch.setattr(proxy_tool.recruiting_resume_service, "create_resume_record_from_tool_result",
                            lambda *a: dict(id=1, candidate_name="同名", job_id=BATCH))

        async def run():
            return await tool.execute(**args)

    result = await run()
    assert process.await_count == 3
    step = result["data"]["ranking"]
    assert step["screened"] == 2
    if stop == "limit_reached":
        assert step["tool"] == "boss_resume_next" and step["arguments"]["limit"] == 1
    elif stop == "recommendations_boundary":
        assert step["arguments"]["candidate_ref"].endswith("3"*64)
    else:
        assert step["tool"] is None and step["reason"] == "verification_required"
    raw["data"]["job_name"] = "其他职位"
    blocked = await run()
    assert not blocked["success"] and process.await_count == 3
