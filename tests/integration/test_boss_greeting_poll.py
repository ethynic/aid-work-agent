"""A signed, serial device follows new greetings for 24 hours, five at a time."""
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
    assert config['interval_minutes'] == 15
    assert client.put(job_url, headers=auth, json={'enabled':True}).status_code == 400
    assert client.put(job_url, headers=auth, json={'enabled':True, 'channel':'both'}).status_code == 400
    for options in ({'scope':'ranked20'}, {'scope':'window', 'window_hours':12}, {'interval_minutes':1440}):
        assert client.put(job_url, headers=auth, json={'enabled':True, **options}).status_code == 422
    assert client.put(job_url, headers=auth, json={'enabled':False, 'scope':'ranked20'}).status_code == 200


@pytest.mark.asyncio
async def test_all_new_greetings_until_expiry_or_exchange(users, tmp_path, monkeypatch):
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
    with pytest.raises(repo.DeviceOperationUnresolved):
        repo.create_invocation(*identity, device, poll.TOOL, {}, session)
    assert not poll.get(tenant, users[1]['user_id'], job['id'])['enabled']

    def claim():
        return repo.claim_next(device, tenant, 'test', 60, plugin_manifest_digests=digests)

    def receipt(iid, data, effect='none'):
        return repo.write_result(iid, tenant, 'test', True, data=data, effect=effect)

    def run(tool, args, data, effect='none'):
        iid = repo.create_invocation(*identity, device, tool, args, session)
        assert str(claim()['id']) == iid
        receipt(iid, data, effect)
        return repo.get_invocation(iid, tenant)

    def advance(minutes):
        # Move every timestamp together so a greeting keeps its order relative to enabling.
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""UPDATE bs_recruiting_operator_boss_polls
                SET enabled_at=enabled_at-%s*interval '1 minute'
                WHERE tenant_id=%s AND user_id=%s AND job_id=%s""", (minutes, *scope))
            cursor.execute("""UPDATE bs_recruiting_operator_resumes
                SET boss_followup=boss_followup||jsonb_strip_nulls(jsonb_build_object(
                    'greeted_at',(boss_followup->>'greeted_at')::timestamp-%s*interval '1 minute',
                    'checked_at',(boss_followup->>'checked_at')::timestamp-%s*interval '1 minute'))
                WHERE tenant_id=%s AND user_id=%s AND job_id=%s AND boss_followup IS NOT NULL""",
                (minutes, minutes, *scope))
            conn.commit()

    def greet(index, candidate_ref=None):
        name = '候选'+str(index)
        tool = 'boss_greet_selected' if candidate_ref else 'boss_greet'
        args = dict(name=name, candidate_ref=candidate_ref) if candidate_ref else dict(names=[name])
        return run(tool, args, dict(greeted=1, greeted_names=[name],
            confirmed_items=[dict(name=name, greeted=True, boss_target=targets[name])]), 'applied')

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
    greet(14)  # Before enabling, even though the ranking is already in progress.
    assert poll.save(*scope, poll.PollSettings(enabled=True))['channel'] == 'wechat'
    for i in reversed(range(15, 20)):
        name = '候选'+str(i)
        assert step['arguments']['name'] == name
        row = run(step['tool'], step['arguments'], dict(greeted=1, greeted_names=[name],
            confirmed_items = [dict(name=name, greeted=True, boss_target=targets[name])]), 'applied')
        step = ranked_greeting.after_greeting(row)
    assert step['contacted'] == 5 and step['tool'] is None
    # A second, shorter ranking and the direct and manually selected paths all count.
    args = dict(ranked=dict(job_id=job['id'], contact_limit=1, screen_limit=1), limit=1)
    row = run('boss_resume_batch', args, dict(job_name=job['job_name'], ranked_scope='b'*64,
        stop_reason='limit_reached', resumes=[dict(candidate_name='候选13', card_key=targets['候选13']['card'])]))
    result = await ranked_greeting.finish_batch({**trusted, **args}, BossResumeBatchTool()._map_terminal(row),
        dict(success=True, message='已读', data=dict(resumes=[dict(candidate_name='候选13', match_score=88,
            match_status='matched', resume_id=ids[13], job_id=job['id'])])))
    greet(13, result['data']['ranking']['arguments']['candidate_ref'])
    run('boss_greet_detail', dict(name='候选0', greet_in_detail=True), dict(name='候选0', greeted=True,
        confirmed_items=[dict(name='候选0', greeted=True, boss_target=targets['候选0'])]), 'applied')
    greet(1, 'boss-card-v1:1797331200000:' + targets['候选1']['card'])
    poll.run_tick()
    assert not claim()
    advance(16)
    # Saving while enabled must retain the original start time.
    poll.save(*scope, poll.PollSettings(enabled=True, interval_minutes=10))
    busy = repo.create_invocation(*identity, device, 'boss_read_chat', {}, session)
    poll.run_tick()
    assert repo.request_cancel(busy, tenant)
    assert not claim()
    other_greetings = [ids[0], ids[1], ids[13]]
    for page in (other_greetings + ids[-5:-3], ids[-3:]):
        poll.run_tick()
        poll.run_tick()
        first = claim()
        assert first['tool_name'] == poll.TOOL
        batch = first['arguments_json']
        assert batch['channel'] == 'wechat' and [item['resume_id'] for item in batch['items']] == page
        receipt(str(first['id']), dict(items=[dict(resume_id=i, replied=True, wechat='not_sent', existing='phone')
            if i in other_greetings else dict(resume_id=i, replied=False, wechat='not_sent') for i in page]))
    poll.run_tick()
    assert not claim()
    advance(11)
    poll.run_tick()
    second = claim()
    assert second['arguments_json']['channel'] == 'wechat'
    assert [item['resume_id'] for item in second['arguments_json']['items']] == ids[-5:]
    receipt(str(second['id']), dict(items=[dict(resume_id=i, replied=True, wechat=status) for i, status in
        zip(ids[-5:], ('requested', 'disabled', 'not_sent', 'unknown', 'requested'))]), 'partial')
    status = resumes.get_resume(tenant, ids[-1])['boss_followup']
    assert status['replied_at'] and status['wechat'] == 'requested' and 'phone' not in status
    advance(11)
    poll.run_tick()
    third = claim()
    assert {i['resume_id'] for i in third['arguments_json']['items']} == set(ids[-4:-2])
    assert all(i['replied'] for i in third['arguments_json']['items'])
    receipt(str(third['id']), dict(items=[dict(resume_id=i, replied=True, wechat='disabled') for i in ids[-4:-2]]))
    advance(1440 - 16 - 11 - 11 - 1)
    poll.run_tick()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""SELECT 1 FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s
            AND business_kind=%s AND state='queued'""", (*identity, poll.KIND))
        assert cursor.fetchone()  # Still eligible at 23h59.
    advance(1)
    assert not claim()  # Expired between dispatch and claim.
    poll.run_tick()
    assert not claim()
    greet(2)
    advance(16)
    poll.run_tick()
    poll.save(*scope, poll.PollSettings(enabled=False))
    assert not claim()
    greet(3)
    poll.save(*scope, poll.PollSettings(enabled=True, channel='phone'))
    for i in range(4, 10):
        greet(i)
    advance(16)
    # No catch-up for greetings from before shutdown or while switched off.
    for page in (ids[4:9], ids[9:10]):
        poll.run_tick()
        row = claim()
        assert row['arguments_json']['channel'] == 'phone'
        assert [i['resume_id'] for i in row['arguments_json']['items']] == page
        receipt(str(row['id']), dict(items=[dict(resume_id=i, replied=True, phone='not_sent', existing='wechat') for i in page]))
    advance(16)
    poll.run_tick()
    assert not claim()
    # A stored grant for fewer people or fewer hours cannot silently become broader.
    greet(10)
    advance(16)
    for legacy_scope, hours in (('ranked20', 24), ('window', 12)):
        with get_db_connection() as conn:
            conn.cursor().execute("""UPDATE bs_recruiting_operator_boss_polls
                SET scope=%s,window_hours=%s WHERE tenant_id=%s AND user_id=%s AND job_id=%s""",
                (legacy_scope, hours, *scope))
            conn.commit()
        assert not poll.get(*scope)['enabled']
        poll.run_tick()
        assert not claim()
    poll.save(*scope, poll.PollSettings(enabled=True))
    poll.run_tick()
    assert not claim()
    jobs.delete_job(tenant, job['id'])
    assert not poll.get(*scope)['enabled']
