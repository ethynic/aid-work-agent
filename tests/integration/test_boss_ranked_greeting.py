"""Real PostgreSQL admission, cursor inheritance and single-card receipt replay."""

import uuid

import pytest

from .test_local_tools_api import users, tenants

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("skipped_reason", [dict(already_greeted=True), dict(missing_names=["同名"])])
async def test_segment_locks_order_and_budget_across_real_invocations(users, skipped_reason):
    from src.local_tools import repository, ranked_greeting
    from src.local_tools.proxy_tool import BossGreetSelectedTool, BossResumeBatchTool
    from src.local_tools.resume_continuation import prepare_next
    from src.services import recruiting_job_service

    user = users[0]
    tenant, owner = user["tenant_id"], user["user_id"]
    device = str(repository.create_device(tenant, owner, uuid.uuid4().hex)["id"])
    session = str(uuid.uuid4())
    recruiting_job_service.ensure_tables()
    job = recruiting_job_service.create_job(tenant, job_name="离线职位", greeting_mode="ranked")
    config = dict(job_id=job["id"], contact_limit=1, segment_size=3, segment_limit=2)
    identity = dict(_trusted_tenant_id=tenant, _trusted_user_id=owner, _session_id=session)

    def create(tool, args, sid=session):
        return repository.create_invocation(tenant, owner, device, tool, args, sid)

    def receipt(identifier, data, effect="none"):
        claim = repository.claim_next(device, tenant, "test", 60)
        assert str(claim["id"]) == identifier
        return repository.write_result(identifier, tenant, "test", True, data=data, effect=effect)

    async def batch(args, entries):
        tool = "boss_resume_next" if "continue_from" in args else "boss_resume_batch"
        batch_id = create(tool,args)
        raw = dict(job_name=job["job_name"], ranked_scope="a"*64, stop_reason="limit_reached",
                   resumes=[dict(card_key=str(i)*64, candidate_name="同名") for i,_ in entries])
        if tool == "boss_resume_batch":
            raw.update(processed_cards=["1"*64, "f"*64], failures=[dict(name="候选人", error="单份失败")])
        receipt(batch_id, raw)
        original = BossResumeBatchTool()._map_terminal(repository.get_invocation(batch_id, tenant))
        result = dict(success=True, message="已读取", data=dict(failures=raw.get("failures", []), resumes=[
            dict(candidate_name="同名", match_status="matched", match_score=score,
                 resume_id=str(uuid.uuid4()), job_id=job["id"]) for _,score in entries]))
        return await ranked_greeting.finish_batch({**identity, **args}, original, result)

    first = await batch(dict(ranked=config, limit=1), [(1,80)])
    assert first["data"]["ranking"]["screened"] == 1
    args, error = await prepare_next({**identity, **first["data"]["ranking"]["arguments"]})
    assert not error and args['ranked'] == config and args['exclude_cards'] == ["1"*64, "f"*64]
    second = await batch({k:v for k,v in args.items() if not k.startswith("_")}, [(2,98),(3,90)])
    step = second["data"]["ranking"]
    assert step["score"] == 98
    selected = step["arguments"]
    BossGreetSelectedTool.InputModel.model_validate(selected)
    assert selected["candidate_ref"].endswith("2"*64)
    with pytest.raises(repository.DeviceOperationUnresolved):
        create(step["tool"], selected, sid="other-session")
    with pytest.raises(repository.DeviceOperationUnresolved):
        create(step["tool"], dict(selected, candidate_ref=selected["candidate_ref"][:-64]+"1"*64))
    with pytest.raises(repository.DeviceOperationUnresolved):
        create("boss_resume_next", dict(args,continue_from=selected['candidate_ref'].split(':')[1]))
    skipped = create(step["tool"], selected)
    receipt(skipped, dict(greeted=0, greeted_names=[], **skipped_reason))
    skipped_row = repository.get_invocation(skipped, tenant)
    response = await BossGreetSelectedTool()._poll_invocation(skipped_row, tenant, None)
    next_step = response["data"]["ranking"]
    assert next_step["score"] == 90 and next_step["contacted"] == 0
    sent = create(next_step["tool"], next_step["arguments"])
    with pytest.raises(repository.DeviceOperationUnresolved):
        create(next_step["tool"], next_step["arguments"])
    data = dict(greeted=1, greeted_names=["同名"])
    receipt(sent,data,"applied")
    repository.write_result(sent, tenant, "test", True, data=data, effect="applied")
    final = ranked_greeting.after_greeting(repository.get_invocation(sent,tenant))
    assert final["contacted"] == 1 and final["tool"] is None
    with pytest.raises(repository.DeviceOperationUnresolved):
        create(step["tool"], selected)
    recruiting_job_service.delete_job(tenant,job["id"])
