"""A signed, serial device follows only the five confirmed winners of this user's batch."""
import uuid

import pytest

from .test_local_tools_api import _auth, users, tenants

pytestmark = pytest.mark.integration


def test_settings_require_signed_device_and_owner(users, monkeypatch):
    from fastapi.testclient import TestClient
    from src.config.settings import settings
    # The application eagerly constructs its unrelated video provider on import.
    monkeypatch.setattr(settings.video_gen.wanx, 'api_key', 'unused-in-local-tests')
    from src.main import app
    client = TestClient(app)
    job_url = f"/api/recruiting-operator/jobs/{uuid.uuid4()}/boss-poll"
    assert client.get(job_url).status_code in (401, 403)
    auth = _auth(users[0])
    response = client.get(job_url, headers=auth)
    assert response.status_code == 200
    config = response.json()['data']
    assert not config['enabled'] and not config['available']
    assert config['window_hours'] == 24 and config['interval_minutes'] == 15
    assert client.put(job_url, headers=auth, json={'enabled':True}).status_code == 400
    assert client.put(job_url, headers=auth, json={'enabled':True, 'channel':'both'}).status_code == 422


@pytest.mark.asyncio
async def test_ranked_poll_window_and_partial_exchange(users, tmp_path, monkeypatch):
    from tests.unit.local_tools.test_boss_card_age_filter import signed_boss_registry
    from src.config.settings import settings
    from src.db.database import get_db_connection
    from src.local_tools import repository as repo, ranked_greeting, boss_poll as poll
    from src.local_tools.resume_continuation import prepare_next
    from src.services import recruiting_job_service as jobs, recruiting_resume_service as resumes
    from src.local_tools.proxy_tool import BossResumeBatchTool

    tenant, owner = users[0]['tenant_id'], users[0]['user_id']
    identity = (tenant, owner)
    session = str(uuid.uuid4())
    device = str(repo.create_device(*identity, uuid.uuid4().hex)['id'])
    assert repo.select_device(*identity, device)
    with get_db_connection() as conn:
        jobs.init_recruiting_job_tables(conn)
        resumes.init_recruiting_operator_tables(conn)
        conn.commit()
    job = jobs.create_job(tenant, job_name='离线测试岗位', greeting_mode='ranked')
    scope = (*identity, job['id'])
    assert not poll.get(*scope)['enabled']
    with pytest.raises(ValueError):
        poll.save(*scope, poll.PollSettings(enabled=True))
    path = str(tmp_path/'trust-roots.json')
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', path)
    bundle = signed_boss_registry(tmp_path)({'name':poll.TOOL, 'description':'poll',
        'inputSchema':{'type':'object', 'properties':{'items':{'type':'array'}, 'channel':{'type':'string'}}},
        'annotations':{'readOnlyHint':False}})
    digests = {poll.PROVIDER:bundle['envelope']['manifest_digest']}
    caps = {'capabilities':['tool_declarations_v1'], 'providers':[poll.PROVIDER],
            'declared_tools':{poll.PROVIDER:[poll.TOOL]}, 'plugin_manifest_digests':digests}
    repo.touch_device_seen(device, tenant_id=tenant, capabilities=caps,
        plugin_manifests = {poll.PROVIDER:bundle}, plugin_trust_roots=path)
    assert poll.save(*scope, poll.PollSettings(enabled=True))['channel'] == 'wechat'
    with pytest.raises(repo.DeviceOperationUnresolved):
        repo.create_invocation(*identity, device, poll.TOOL, {}, session)
    assert not poll.get(tenant, users[1]['user_id'], job['id'])['enabled']
    with pytest.raises(ValueError):
        poll.PollSettings(enabled=True, channel='both')

    def claim():
        return repo.claim_next(device, tenant, 'test', 60, plugin_manifest_digests=digests)

    def receipt(iid, data, effect='none'):
        return repo.write_result(iid, tenant, 'test', True, data=data, effect=effect)

    def run(tool, args, data, effect='none'):
        iid = repo.create_invocation(*identity, device, tool, args, session)
        assert str(claim()['id']) == iid
        receipt(iid, data, effect)
        return repo.get_invocation(iid, tenant)

    def age(field, minutes):
        with get_db_connection() as conn:
            conn.cursor().execute("""UPDATE bs_recruiting_operator_resumes
                SET boss_followup=boss_followup||jsonb_build_object(%s::text,LOCALTIMESTAMP-%s*interval '1 minute')
                WHERE tenant_id=%s AND job_id=%s AND boss_followup IS NOT NULL""", (field, minutes, tenant, job['id']))
            conn.commit()

    config = dict(job_id=job['id'], contact_limit=5, screen_limit=20)
    trusted = dict(_trusted_tenant_id=tenant, _trusted_user_id=owner, _session_id=session)
    args = dict(ranked=config, limit=3)
    targets, ids = {}, []
    for start in range(0, 20, 3):
        raw, scores = [], []
        for i in range(start, min(20, start+3)):
            name = '候选'+str(i)
            target = targets[name] = dict(name=name, job=job['job_name'], avatar=f'{i:064x}', account='a'*64, card=f'{i:064x}')
            rid = resumes.create_resume_record(*identity, candidate_name=name, job_id=job['id'], source='boss', boss_target=target)['id']
            ids.append(rid)
            raw.append(dict(candidate_name=name, card_key=target['card']))
            scores.append(dict(candidate_name=name, match_score=75+i, match_status='matched', resume_id=rid, job_id=job['id']))
        payload = dict(job_name=job['job_name'], ranked_scope='b'*64, stop_reason='limit_reached', resumes=raw)
        row = run('boss_resume_next' if start else 'boss_resume_batch', args, payload)
        result = await ranked_greeting.finish_batch({**trusted, **args}, BossResumeBatchTool()._map_terminal(row),
            dict(success=True, message='已读', data=dict(resumes=scores)))
        step = result['data']['ranking']
        if step['tool'] == 'boss_resume_next':
            prepared, error = await prepare_next({**trusted, **step['arguments']})
            assert not error
            args = {k:v for k, v in prepared.items() if not k.startswith('_')}
    for i in reversed(range(15, 20)):
        name = '候选'+str(i)
        assert step['arguments']['name'] == name
        row = run(step['tool'], step['arguments'], dict(greeted=1, greeted_names=[name],
            confirmed_items = [dict(name=name, greeted=True, boss_target=targets[name])]), 'applied')
        step = ranked_greeting.after_greeting(row)
    assert step['contacted'] == 5 and step['tool'] is None
    run('boss_greet', dict(names=['候选0']), dict(greeted=1, greeted_names=['候选0'],
        confirmed_items = [dict(name='候选0', greeted=True, boss_target=targets['候选0'])]), 'applied')
    age('greeted_at', 16)
    busy = repo.create_invocation(*identity, device, 'boss_read_chat', {}, session)
    poll.run_tick()
    assert repo.request_cancel(busy, tenant)
    assert not claim()
    poll.run_tick()
    poll.run_tick()
    first = claim()
    assert first['tool_name'] == poll.TOOL
    batch = first['arguments_json']
    assert batch['channel'] == 'wechat' and {item['resume_id'] for item in batch['items']} == set(ids[-5:])
    receipt(str(first['id']), dict(items=[dict(resume_id=i, replied=False, wechat='not_sent') for i in ids[-5:]]))
    poll.run_tick()
    assert not claim()
    age('checked_at', 16)
    poll.run_tick()
    second = claim()
    assert second['arguments_json']['channel'] == 'wechat'
    receipt(str(second['id']), dict(items=[dict(resume_id=i, replied=True, wechat=status) for i, status in
        zip(ids[-5:], ('requested', 'disabled', 'not_sent', 'unknown', 'requested'))]), 'partial')
    status = resumes.get_resume(tenant, ids[-1])['boss_followup']
    assert status['replied_at'] and status['wechat'] == 'requested' and 'phone' not in status
    age('checked_at', 16)
    poll.run_tick()
    third = claim()
    assert {i['resume_id'] for i in third['arguments_json']['items']} == set(ids[-4:-2])
    assert all(i['replied'] for i in third['arguments_json']['items'])
    receipt(str(third['id']), dict(items=[dict(resume_id=i, replied=True, wechat='disabled') for i in ids[-4:-2]]))
    age('greeted_at', 1441)
    age('checked_at', 16)
    poll.run_tick()
    assert not claim()
    poll.save(*scope, poll.PollSettings(enabled=False))
    # Formal mode includes this job's earlier greetings, but respects cancellation
    # and must not keep selecting the same first page of five.
    for i in range(1, 7):
        name = '候选'+str(i)
        run('boss_greet', dict(names=[name]), dict(greeted=1, greeted_names=[name],
            confirmed_items = [dict(name=name, greeted=True, boss_target=targets[name])]), 'applied')
    with get_db_connection() as conn:
        conn.cursor().execute("""UPDATE bs_recruiting_operator_resumes
            SET boss_followup=boss_followup||jsonb_build_object('greeted_at',LOCALTIMESTAMP-interval '16 minute')
            WHERE tenant_id=%s AND job_id=%s AND id=ANY(%s)""", (tenant, job['id'], ids[1:7]))
        conn.commit()
    window = poll.PollSettings(enabled=True, scope='window', channel='phone')
    poll.save(*scope, window)
    poll.run_tick()
    poll.save(*scope, poll.PollSettings(enabled=False))
    assert not claim()
    poll.save(*scope, window)
    for page in (ids[1:6], ids[6:7]):
        poll.run_tick()
        row = claim()
        assert row['arguments_json']['channel'] == 'phone'
        assert [i['resume_id'] for i in row['arguments_json']['items']] == page
        receipt(str(row['id']), dict(items=[dict(resume_id=i, replied=True, phone='not_sent', existing='wechat') for i in page]))
    age('checked_at', 16)
    poll.run_tick()
    assert not claim()
    jobs.delete_job(tenant, job['id'])
    assert not poll.get(*scope)['enabled']
