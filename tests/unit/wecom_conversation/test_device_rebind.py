"""配置换绑到当前设备（设计 §9.7）：汇总、四类换绑、校验与隔离（隔离库）。

覆盖：按旧设备分组汇总、四类配置单事务换绑、换绑后可启动、账号不一致不动、
IDENTITY_UNCONFIRMED / REBIND_SOURCE_NOT_FOUND / DEVICE_MISMATCH、运行中任务
停止收敛、属主与租户隔离、子集选择、推送规则复制不覆盖。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from src.db.database import get_db_connection
from src.wecom_conversation import api, archive, plans, proxy_tasks, scheduled_sends
from src.wecom_conversation.operations import DeviceCall, DIRECTORY
from src.wecom_conversation.service import ConversationServiceError
from src.saas.middleware import TenantContextMiddleware

from .test_proxy_tasks_service import ACCOUNT, _locator

BASE = '/api/wecom-conversations/device-rebind'
OTHER = 'acc-other'
DAILY_EXTRA = '附：突出未处理事项'


def _run(sql, args=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, args)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _authenticated(tenant_id, role):
    uid, token = str(uuid4()), str(uuid4())
    _run('INSERT INTO users (user_id,tenant_id,role) VALUES (%s,%s,%s)', (uid, tenant_id, role))
    _run("INSERT INTO tokens (user_id,token,expires_at) VALUES (%s,%s,NOW()+INTERVAL '8 days')", (uid, token))
    return uid, {'Authorization': f'Bearer {token}'}


@pytest.fixture
def rebind_api(db_ready, tenant_id, monkeypatch):
    _run("INSERT INTO tenants (tenant_id,tenant_type) VALUES (%s,'real')", (tenant_id,))
    user, headers = _authenticated(tenant_id, 'tenant_admin')
    peer, peer_headers = _authenticated(tenant_id, 'user')
    new_device, old_device, revoked_device = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setattr('src.wecom_conversation.operations.ready_error',
                        lambda device, roles, **kwargs: None if roles == (DIRECTORY,) else 'unsupported')
    capabilities = Json({'providers': ['wecom'], 'capabilities': ['wecom_session_directory']})
    # 当前设备在线；旧设备一小时前见过（离线）；撤销设备状态 revoked
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'新设备',%s,%s,TRUE,NOW(),'active')''',
         (new_device, tenant_id, user, new_device, capabilities))
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'旧电脑',%s,%s,FALSE,NOW() - INTERVAL '1 hour','active')''',
         (old_device, tenant_id, user, old_device, capabilities))
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'已撤销设备',%s,%s,FALSE,NOW(),'revoked')''',
         (revoked_device, tenant_id, user, revoked_device, capabilities))
    source = {'account': ACCOUNT, 'generation': 'gen-a', 'calls': []}

    async def directory(self, tenant, uid, session, selected, arguments, progress):
        source['calls'].append((tenant, uid, str(selected['id']), arguments))
        return {'success': True, 'data': {'schema_version': 1, 'self_user_id': source['account'],
                'source_generation': source['generation'], 'conversations': [], 'next_cursor': None}}

    monkeypatch.setattr(DeviceCall, '_dispatch_and_wait', directory)
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(api.router)
    yield TestClient(app), user, headers, peer_headers, new_device, old_device, revoked_device, source, peer
    _run('DELETE FROM local_tool_devices WHERE tenant_id=%s', (tenant_id,))
    _run('DELETE FROM tokens WHERE user_id IN (SELECT user_id FROM users WHERE tenant_id=%s)', (tenant_id,))


def _register(tenant_id, user_id, locator, device, name='售前群'):
    with get_db_connection() as conn:
        row, _ = archive.register_scope(conn, tenant_id, user_id, locator, name=name, kind='group',
                                        device_id=device, reason='manual_add')
        conn.commit()
    return row


def _conversation_device(conversation_id):
    return str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation_id,))[0]['device_id'])


def _task(tenant_id, user_id, device, sessions, *, account=ACCOUNT, title='售前群代理'):
    return proxy_tasks.create_task(tenant_id, user_id, device_id=device, account=account, self_user_id=account,
                                   title=title, agent_id='agent-a', instruction='有客户提问时回答',
                                   sessions=sessions)


def _task_device(task_id):
    return str(_run('SELECT device_id FROM bs_wecom_proxy_tasks WHERE id=%s', (task_id,))[0]['device_id'])


def _set_target(tenant_id, task_id, locator, **fields):
    sets = ', '.join(f'{key}=%s' for key in fields)
    _run(f'''UPDATE bs_wecom_proxy_task_sessions SET {sets}
             WHERE tenant_id=%s AND task_id=%s AND session=%s''',
         (*fields.values(), tenant_id, task_id, locator))


def _batch(tenant_id, user_id, task_id, session, *, end_msg=101, reply_mode=None):
    with get_db_connection() as conn:
        batch = proxy_tasks.create_batch_in_tx(
            conn.cursor(), tenant_id, user_id, task_id=task_id, session=session, batch_end_msg_id=end_msg,
            input_snapshot={'messages': [], 'source_generation': 'gen-1'}, agent_id='agent-a',
            instruction_snapshot='有客户提问时回答', web_session_id=None, reply_mode=reply_mode)
        conn.commit()
    return batch


def _daily_plan(tenant_id, user_id, device, extra=DAILY_EXTRA):
    plan = plans.save_daily_plan(tenant_id, user_id, create=True, account=ACCOUNT, device=device,
                                 target_day='yesterday', scope_mode='all', conversation_ids=[])
    if extra:
        _run('UPDATE scheduled_tasks SET task_prompt=%s WHERE task_id=%s',
             (plan['task_prompt'] + '\n' + extra, plan['task_id']))
    return plan['task_id']


def _send_plan(tenant_id, user_id, device, name='晨间通知', session=None):
    task_id = f'sched_{uuid4().hex}'
    definition = {'version': 1, 'device_id': str(device), 'account': ACCOUNT,
                  'sessions': [session or _locator(1)], 'text': '你好'}
    _run('''INSERT INTO scheduled_tasks (task_id,tenant_id,user_id,name,task_prompt,attachments,
                profile_id,schedule_type,run_at,session_id,status)
            VALUES (%s,%s,%s,%s,%s,'[]'::jsonb,'main','once','2099-11-17 09:00:00',%s,'paused')''',
         (task_id, tenant_id, user_id, name, scheduled_sends._prompt(definition),
          f'wecom_scheduled_plan:{task_id}'))
    return task_id


def _send_definition(task_id):
    row = _run('SELECT task_prompt, status FROM scheduled_tasks WHERE task_id=%s', (task_id,))[0]
    return scheduled_sends._read_definition({'task_prompt': row['task_prompt']}), row['status']


def _alert(tenant_id, device, rule='rule-1', user_id=None):
    _run('''INSERT INTO bs_wecom_account_alerts (tenant_id,device_id,wecom_account_id,user_id,notification_rule_id)
            VALUES (%s,%s,%s,%s,%s)''', (tenant_id, device, ACCOUNT, user_id, rule))


def _alert_rules(tenant_id):
    return {str(row['device_id']): (row['notification_rule_id'], row['alerted_at'])
            for row in _run('''SELECT device_id, notification_rule_id, alerted_at FROM bs_wecom_account_alerts
                               WHERE tenant_id=%s AND wecom_account_id=%s''', (tenant_id, ACCOUNT))}


def _body(old_device, new_device, **overrides):
    return {'from_device_id': old_device, 'expected_device_id': new_device, **overrides}


# ==================== 汇总 ====================

def test_summary_groups_old_device_bindings_and_ignores_current(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, revoked_device, *_ = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2), old_device)
    _register(tenant_id, user, _locator(3), new_device)
    task = _task(tenant_id, user, old_device, [_locator(1)])
    _daily_plan(tenant_id, user, old_device, extra=None)
    send_id = _send_plan(tenant_id, user, revoked_device, name='晚间提醒')
    data = client.get(BASE, headers=headers).json()['data']
    assert data['current_device'] == {'device_id': new_device, 'name': '新设备', 'status': 'active', 'online': True}
    groups = {group['device_id']: group for group in data['bindings']}
    assert set(groups) == {old_device, revoked_device}
    old = groups[old_device]
    assert (old['name'], old['status'], old['online']) == ('旧电脑', 'active', False)
    assert old['conversation_count'] == 2 and old['daily_plan'] is True
    assert old['proxy_tasks'] == [{'id': task['id'], 'title': '售前群代理', 'status': 'stopped'}]
    assert old['scheduled_plans'] == []
    revoked = groups[revoked_device]
    assert (revoked['name'], revoked['status'], revoked['online']) == ('已撤销设备', 'revoked', False)
    assert revoked['conversation_count'] == 0 and revoked['daily_plan'] is False
    assert revoked['proxy_tasks'] == []
    assert revoked['scheduled_plans'] == [{'task_id': send_id, 'name': '晚间提醒', 'status': 'paused'}]


def test_summary_empty_when_everything_on_current_device(rebind_api, tenant_id):
    client, user, headers, _, new_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), new_device)
    _send_plan(tenant_id, user, new_device, session=_locator(1))
    data = client.get(BASE, headers=headers).json()['data']
    assert data['bindings'] == [] and data['current_device']['device_id'] == new_device


# ==================== 四类换绑 ====================

def test_rebind_moves_all_four_config_groups_in_one_request(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, _revoked, source, _peer = rebind_api
    for number in (1, 2, 3, 4):
        _register(tenant_id, user, _locator(number), old_device)
    task = _task(tenant_id, user, old_device, [_locator(1), _locator(2), _locator(3), _locator(4)])
    _set_target(tenant_id, task['id'], _locator(1), wb1_cursor='wb1.abc', source_generation='gen-1',
                latest_seen_msg_id=105, processed_position=103, baseline_origin='initial',
                pending_inbound=Json([{'msg_id': 104}]), monitor_scan=Json({'retry_at': 5}))
    _set_target(tenant_id, task['id'], _locator(2), status='halted', halted_reason='DEVICE_OFFLINE')
    _set_target(tenant_id, task['id'], _locator(4), status='removed')
    pending = _batch(tenant_id, user, task['id'], _locator(1))
    waiting = _batch(tenant_id, user, task['id'], _locator(2), end_msg=102)
    hold = _batch(tenant_id, user, task['id'], _locator(3), end_msg=103, reply_mode='prepare')
    _run("UPDATE bs_wecom_proxy_batches SET status='waiting' WHERE id=%s", (waiting['id'],))
    _run("UPDATE bs_wecom_proxy_batches SET status='reconcile_hold' WHERE id=%s", (hold['id'],))
    end_json = {'replies': [{'inbound_msg_ids': [103], 'text': '预留回答'}], 'needs_reply': False}
    _run("UPDATE bs_wecom_proxy_batches SET end_json=%s WHERE id=%s", (Json(end_json), hold['id']))
    succeeded = _run('''INSERT INTO bs_wecom_proxy_batches (tenant_id,user_id,task_id,session,batch_end_msg_id,status)
                        VALUES (%s,%s,%s,%s,201,'succeeded') RETURNING id''',
                     (tenant_id, user, task['id'], _locator(1)))[0]['id']
    failed = _run('''INSERT INTO bs_wecom_proxy_batches (tenant_id,user_id,task_id,session,batch_end_msg_id,status)
                     VALUES (%s,%s,%s,%s,202,'failed') RETURNING id''',
                  (tenant_id, user, task['id'], _locator(2)))[0]['id']
    daily_id = _daily_plan(tenant_id, user, old_device)
    send_id = _send_plan(tenant_id, user, old_device, session=_locator(1))
    _alert(tenant_id, old_device, user_id=user)
    _run('UPDATE bs_wecom_account_alerts SET alerted_at=NOW(), alerted_reason=%s WHERE device_id=%s',
         ('DEVICE_OFFLINE', old_device))

    response = client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert (data['from_device_id'], data['device_id'], data['account']) == (old_device, new_device, ACCOUNT)
    assert data['conversations'] == 4
    assert data['daily_plan'] is True
    assert data['proxy_tasks'] == [{'id': task['id'], 'title': '售前群代理'}]
    assert data['scheduled_plans'] == [{'task_id': send_id, 'name': '晨间通知'}]
    assert data['skipped_tasks'] == []
    assert source['calls'] == [(tenant_id, user, new_device, {'mode': 'list', 'query': '', 'limit': 1})]

    assert all(_conversation_device(row['id']) == new_device
               for row in _run('SELECT id FROM bs_wecom_conversations WHERE tenant_id=%s', (tenant_id,)))
    targets = {row['session']: row for row in _run(
        '''SELECT session, status, halted_reason, wb1_cursor, source_generation, latest_seen_msg_id,
                  processed_position, baseline_origin, pending_inbound, monitor_scan, monitor_invocation_id
             FROM bs_wecom_proxy_task_sessions WHERE task_id=%s''', (task['id'],))}
    moved = targets[_locator(1)]
    assert moved['status'] == 'active' and moved['halted_reason'] is None
    assert (moved['wb1_cursor'], moved['source_generation'], moved['latest_seen_msg_id'],
            moved['processed_position'], moved['baseline_origin']) == (None, None, None, None, None)
    assert moved['pending_inbound'] == [] and moved['monitor_scan'] is None and moved['monitor_invocation_id'] is None
    assert targets[_locator(2)]['status'] == 'active' and targets[_locator(2)]['halted_reason'] is None
    assert targets[_locator(4)]['status'] == 'removed'
    task_row = _run('SELECT device_id, revision, status FROM bs_wecom_proxy_tasks WHERE id=%s', (task['id'],))[0]
    assert (str(task_row['device_id']), task_row['status']) == (new_device, 'stopped') and task_row['revision'] == 1
    batches = {row['id']: row for row in _run(
        'SELECT id, status, finished_at, end_json FROM bs_wecom_proxy_batches WHERE task_id=%s', (task['id'],))}
    assert {batches[pending['id']]['status'], batches[waiting['id']]['status'],
            batches[hold['id']]['status']} == {'ended_by_rebind'}
    assert batches[hold['id']]['end_json'] == end_json
    assert all(batches[key]['finished_at'] is not None for key in (pending['id'], waiting['id'], hold['id']))
    assert batches[succeeded]['status'] == 'succeeded' and batches[failed]['status'] == 'failed'

    plan_row = _run('SELECT task_prompt FROM scheduled_tasks WHERE task_id=%s', (daily_id,))[0]
    config = plans.parse_plan_prompt(plan_row['task_prompt'])
    assert (config['device'], config['account'], config['target_day'], config['scope_mode']) == (
        new_device, ACCOUNT, 'yesterday', 'all')
    assert config['requirements'] == DAILY_EXTRA
    definition, status = _send_definition(send_id)
    assert (definition['device_id'], definition['account'], definition['sessions'], definition['text']) == (
        new_device, ACCOUNT, [_locator(1)], '你好')
    assert status == 'paused'
    alerts = _alert_rules(tenant_id)
    assert alerts[old_device][0] == 'rule-1' and alerts[old_device][1] is not None
    assert alerts[new_device] == ('rule-1', None)


def test_rebound_task_can_start_again_on_new_device(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    task = _task(tenant_id, user, old_device, [_locator(1)])
    with pytest.raises(ConversationServiceError) as exc:
        with get_db_connection() as conn:
            proxy_tasks._validated_targets(conn.cursor(), tenant_id, user, [_locator(1)],
                                           account=ACCOUNT, device_id=new_device)
    assert exc.value.code == 'PROXY_SESSION_INVALID'
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    with get_db_connection() as conn:
        proxy_tasks._validated_targets(conn.cursor(), tenant_id, user, [_locator(1)],
                                       account=ACCOUNT, device_id=new_device)
    started = proxy_tasks.complete_start(tenant_id, user, task['id'], device_id=new_device, self_user_id=ACCOUNT,
                                         baselines={_locator(1): {'cursor': 'c1', 'generation': 'g1', 'watermark': 101}})
    assert started['status'] == 'running'
    target = _run('''SELECT wb1_cursor, baseline_origin FROM bs_wecom_proxy_task_sessions
                     WHERE task_id=%s''', (task['id'],))[0]
    assert target['wb1_cursor'] == 'c1' and target['baseline_origin'] == 'initial'


def test_rebind_leaves_other_account_configs_untouched(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    own = _register(tenant_id, user, _locator(1), old_device)
    foreign = _register(tenant_id, user, _locator(2, account=OTHER), old_device, name='同事群')
    foreign_task = _task(tenant_id, user, old_device, [_locator(2, account=OTHER)], account=OTHER, title='他人任务')
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert data['conversations'] == 1
    assert data['proxy_tasks'] == []
    assert data['skipped_tasks'] == [{'id': foreign_task['id'], 'title': '他人任务', 'reason': 'account_mismatch'}]
    assert _conversation_device(own['id']) == new_device
    assert _conversation_device(foreign['id']) == old_device
    assert _task_device(foreign_task['id']) == old_device


def test_rebind_does_not_stop_other_account_running_tasks(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2, account=OTHER), old_device, name='同事群')
    foreign_task = _task(tenant_id, user, old_device, [_locator(2, account=OTHER)], account=OTHER, title='他人任务')
    _run("UPDATE bs_wecom_proxy_tasks SET status='running', has_started=TRUE WHERE id=%s", (foreign_task['id'],))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert data['skipped_tasks'] == [{'id': foreign_task['id'], 'title': '他人任务', 'reason': 'account_mismatch'}]
    row = _run('SELECT status, device_id, stop_requested FROM bs_wecom_proxy_tasks WHERE id=%s', (foreign_task['id'],))[0]
    assert (row['status'], str(row['device_id']), row['stop_requested']) == ('running', old_device, False)


def test_identity_unconfirmed_does_not_stop_running_tasks(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, _revoked, source, _peer = rebind_api
    conversation = _register(tenant_id, user, _locator(1), old_device)
    task = _task(tenant_id, user, old_device, [_locator(1)])
    _run("UPDATE bs_wecom_proxy_tasks SET status='running', has_started=TRUE WHERE id=%s", (task['id'],))
    source['account'] = 'fresh-account'
    response = client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert response.status_code == 409 and response.json()['code'] == 'IDENTITY_UNCONFIRMED'
    row = _run('SELECT status, device_id, stop_requested FROM bs_wecom_proxy_tasks WHERE id=%s', (task['id'],))[0]
    assert (row['status'], str(row['device_id']), row['stop_requested']) == ('running', old_device, False)
    assert _conversation_device(conversation['id']) == old_device


# ==================== 校验与错误 ====================

def test_rebind_rejects_account_without_configs_on_old_device(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, _revoked, source, _peer = rebind_api
    conversation = _register(tenant_id, user, _locator(1), old_device)
    source['account'] = 'fresh-account'
    response = client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert response.status_code == 409 and response.json()['code'] == 'IDENTITY_UNCONFIRMED'
    assert _conversation_device(conversation['id']) == old_device


def test_rebind_reports_missing_source_configs(rebind_api, tenant_id):
    client, user, headers, _, new_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), new_device)
    response = client.post(BASE, headers=headers, json=_body(str(uuid4()), new_device))
    assert response.status_code == 404 and response.json()['code'] == 'REBIND_SOURCE_NOT_FOUND'


def test_rebind_rejects_non_uuid_device_ids(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    for body in (_body('not-a-uuid', new_device), _body(old_device, 'not-a-uuid')):
        response = client.post(BASE, headers=headers, json=body)
        assert response.status_code == 400 and response.json()['code'] == 'VALIDATION_FAILED'


def test_empty_selection_moves_conversations_only(rebind_api, tenant_id):
    """全部取消勾选（空清单＝一个都不选，省略字段才是全部）：会话照常换绑，任务与计划不动。"""
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2), old_device)
    task = _task(tenant_id, user, old_device, [_locator(1)])
    daily_id = _daily_plan(tenant_id, user, old_device, extra=None)
    send_id = _send_plan(tenant_id, user, old_device, session=_locator(1))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device, task_ids=[],
                                                         scheduled_task_ids=[],
                                                         include_daily_plan=False)).json()['data']
    assert data['conversations'] == 2 and data['daily_plan'] is False
    assert data['proxy_tasks'] == [] and data['scheduled_plans'] == []
    assert data['skipped_tasks'] == []
    assert _task_device(task['id']) == old_device
    assert _send_definition(send_id)[0]['device_id'] == old_device
    config = plans.parse_plan_prompt(_run('SELECT task_prompt FROM scheduled_tasks WHERE task_id=%s',
                                          (daily_id,))[0]['task_prompt'])
    assert config['device'] == old_device


def test_rebind_requires_expected_device_and_distinct_source(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    conversation = _register(tenant_id, user, _locator(1), old_device)
    mismatched = client.post(BASE, headers=headers, json=_body(old_device, str(uuid4())))
    assert mismatched.status_code == 409 and mismatched.json()['code'] == 'DEVICE_MISMATCH'
    same = client.post(BASE, headers=headers, json=_body(new_device, new_device))
    assert same.status_code == 400 and same.json()['code'] == 'VALIDATION_FAILED'
    assert _conversation_device(conversation['id']) == old_device


def test_rebind_stops_running_tasks_and_skips_unsettled_ones(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2), old_device)
    task_a = _task(tenant_id, user, old_device, [_locator(1)], title='执行中任务')
    task_b = _task(tenant_id, user, old_device, [_locator(2)], title='待停止任务')
    _run("UPDATE bs_wecom_proxy_tasks SET status='running', has_started=TRUE WHERE id=%s OR id=%s",
         (task_a['id'], task_b['id']))
    batch = _batch(tenant_id, user, task_a['id'], _locator(1))
    _run("UPDATE bs_wecom_proxy_batches SET status='running' WHERE id=%s", (batch['id'],))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    skipped = {item['id']: item for item in data['skipped_tasks']}
    assert skipped[task_a['id']]['reason'] == 'stop_pending'
    row_a = _run('SELECT status, device_id, stop_requested FROM bs_wecom_proxy_tasks WHERE id=%s', (task_a['id'],))[0]
    assert (row_a['status'], str(row_a['device_id']), row_a['stop_requested']) == ('running', old_device, True)
    assert [item['id'] for item in data['proxy_tasks']] == [task_b['id']]
    row_b = _run('SELECT status, device_id FROM bs_wecom_proxy_tasks WHERE id=%s', (task_b['id'],))[0]
    assert (row_b['status'], str(row_b['device_id'])) == ('stopped', new_device)


# ==================== 隔离与子集 ====================

def test_rebind_is_owner_scoped_and_tenant_isolated(rebind_api, tenant_id):
    client, user, headers, peer_headers, new_device, old_device, *_rest, peer = rebind_api
    peer_device = str(uuid4())
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'同事设备',%s,%s,TRUE,NOW(),'active')''',
         (peer_device, tenant_id, peer, peer_device,
          Json({'providers': ['wecom'], 'capabilities': ['wecom_session_directory']})))
    _register(tenant_id, user, _locator(1), old_device)
    assert client.get(BASE, headers=peer_headers).json()['data']['bindings'] == []
    foreign = client.post(BASE, headers=peer_headers, json=_body(old_device, peer_device))
    assert foreign.status_code == 404 and foreign.json()['code'] == 'REBIND_SOURCE_NOT_FOUND'
    assert client.get(BASE, headers={**headers, 'X-Tenant-Id': 'other-tenant'}).status_code == 403


def test_rebind_moves_only_selected_subset(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2), old_device)
    task_keep = _task(tenant_id, user, old_device, [_locator(1)], title='保留任务')
    task_move = _task(tenant_id, user, old_device, [_locator(2)], title='换绑任务')
    daily_id = _daily_plan(tenant_id, user, old_device, extra=None)
    send_keep = _send_plan(tenant_id, user, old_device, name='保留计划', session=_locator(1))
    send_move = _send_plan(tenant_id, user, old_device, name='换绑计划', session=_locator(2))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device, task_ids=[task_move['id']],
                                                         scheduled_task_ids=[send_move],
                                                         include_daily_plan=False)).json()['data']
    assert data['conversations'] == 2 and data['daily_plan'] is False
    assert [item['id'] for item in data['proxy_tasks']] == [task_move['id']]
    assert [item['task_id'] for item in data['scheduled_plans']] == [send_move]
    assert (_task_device(task_move['id']), _task_device(task_keep['id'])) == (new_device, old_device)
    config = plans.parse_plan_prompt(_run('SELECT task_prompt FROM scheduled_tasks WHERE task_id=%s',
                                          (daily_id,))[0]['task_prompt'])
    assert config['device'] == old_device
    assert _send_definition(send_keep)[0]['device_id'] == old_device
    assert _send_definition(send_move)[0]['device_id'] == new_device


def test_rebind_does_not_overwrite_existing_alert_config_on_new_device(rebind_api, tenant_id):
    client, user, headers, _, new_device, old_device, *_rest = rebind_api
    _register(tenant_id, user, _locator(1), old_device)
    _task(tenant_id, user, old_device, [_locator(1)])
    _alert(tenant_id, old_device, user_id=user)
    _alert(tenant_id, new_device, rule='rule-2', user_id=user)
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    rules = {device: value for device, (value, _) in _alert_rules(tenant_id).items()}
    assert rules == {old_device: 'rule-1', new_device: 'rule-2'}
