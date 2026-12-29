"""配置换绑到当前设备（设计 §9.7）独立补充验证（隔离库）。

独立测试工程师补充用例，与开发者 test_device_rebind.py 互补，不复述已覆盖的
汇总分组、子集选择、属主/租户隔离与基本四类换绑路径，聚焦换绑后下游链路
真实可用、状态机收敛、错误透传与事务原子性。
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from src.db.database import get_db_connection
from src.wecom_conversation import (account_alerts, api, archive, device_rebind, plans, proxy_tasks,
                                    scheduled_sends, service)
from src.wecom_conversation.operations import DeviceCall, DIRECTORY
from src.wecom_conversation.proxy_monitor import _inbound_handled_by_other_tasks
from src.wecom_conversation.service import ConversationServiceError
from src.saas.middleware import TenantContextMiddleware

from .test_proxy_tasks_service import ACCOUNT, _locator

BASE = '/api/wecom-conversations/device-rebind'
OTHER = 'acc-other'


def _run(sql, args=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, args)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _authenticated(tenant_id, role='tenant_admin'):
    uid, token = str(uuid4()), str(uuid4())
    _run('INSERT INTO users (user_id,tenant_id,role) VALUES (%s,%s,%s)', (uid, tenant_id, role))
    _run("INSERT INTO tokens (user_id,token,expires_at) VALUES (%s,%s,NOW()+INTERVAL '8 days')", (uid, token))
    return uid, {'Authorization': f'Bearer {token}'}


@pytest.fixture
def rebind_env(db_ready, tenant_id, monkeypatch):
    _run("INSERT INTO tenants (tenant_id,tenant_type) VALUES (%s,'real')", (tenant_id,))
    user, headers = _authenticated(tenant_id)
    new_device, old_device, revoked_device = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setattr('src.wecom_conversation.operations.ready_error',
                        lambda device, roles, **kwargs: None if roles == (DIRECTORY,) else 'unsupported')
    capabilities = Json({'providers': ['wecom'], 'capabilities': ['wecom_session_directory']})
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'新设备',%s,%s,TRUE,NOW(),'active')''',
         (new_device, tenant_id, user, new_device, capabilities))
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'旧电脑',%s,%s,FALSE,NOW() - INTERVAL '1 hour','active')''',
         (old_device, tenant_id, user, old_device, capabilities))
    _run('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash,capabilities_json,selected,last_seen_at,status)
            VALUES (%s,%s,%s,'已撤销设备',%s,%s,FALSE,NOW(),'revoked')''',
         (revoked_device, tenant_id, user, revoked_device, capabilities))
    source = {'account': ACCOUNT, 'result': {'success': True}}

    async def directory(self, tenant, uid, session, selected, arguments, progress):
        result = dict(source['result'])
        if result.get('success'):
            result.setdefault('data', {'schema_version': 1, 'self_user_id': source['account'],
                                       'source_generation': 'gen-a', 'conversations': [], 'next_cursor': None})
        return result

    monkeypatch.setattr(DeviceCall, '_dispatch_and_wait', directory)
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(api.router)
    yield TestClient(app), user, headers, new_device, old_device, revoked_device, source
    _run('DELETE FROM local_tool_devices WHERE tenant_id=%s', (tenant_id,))
    _run('DELETE FROM tokens WHERE user_id IN (SELECT user_id FROM users WHERE tenant_id=%s)', (tenant_id,))


def _register(tenant_id, user_id, locator, device, name='售前群'):
    with get_db_connection() as conn:
        row, _ = archive.register_scope(conn, tenant_id, user_id, locator, name=name, kind='group',
                                                device_id=device, reason='manual_add')
        conn.commit()
    return row


def _task(tenant_id, user_id, device, sessions, *, account=ACCOUNT, title='售前群代理'):
    return proxy_tasks.create_task(tenant_id, user_id, device_id=device, account=account, self_user_id=account,
                                   title=title, agent_id='agent-a', instruction='有客户提问时回答',
                                   sessions=sessions)


def _body(old_device, new_device, **overrides):
    return {'from_device_id': old_device, 'expected_device_id': new_device, **overrides}


def _batch(tenant_id, user_id, task_id, session, *, end_msg, messages, generation='gen-1', reply_mode=None):
    with get_db_connection() as conn:
        batch = proxy_tasks.create_batch_in_tx(
            conn.cursor(), tenant_id, user_id, task_id=task_id, session=session, batch_end_msg_id=end_msg,
            input_snapshot={'messages': messages, 'source_generation': generation}, agent_id='agent-a',
            instruction_snapshot='有客户提问时回答', web_session_id=None, reply_mode=reply_mode)
        conn.commit()
    return batch


def _send_plan(tenant_id, user_id, device, account=ACCOUNT, name='晨间通知', session=None, *, due_now=False):
    task_id = f'sched_{uuid4().hex}'
    definition = {'version': 1, 'device_id': str(device), 'account': account,
                  'sessions': [session or _locator(1)], 'text': '你好'}
    run_at = '2099-11-17 09:00:00'
    if due_now:  # 到期但在 10 分钟发送窗口内：freeze 入队不判过期
        run_at = datetime.now() - timedelta(minutes=2)
    _run('''INSERT INTO scheduled_tasks (task_id,tenant_id,user_id,name,task_prompt,attachments,
                profile_id,schedule_type,run_at,next_due_at,session_id,status)
            VALUES (%s,%s,%s,%s,%s,'[]'::jsonb,'main','once',%s,%s,%s,%s)''',
         (task_id, tenant_id, user_id, name, scheduled_sends._prompt(definition),
          run_at, run_at, f'wecom_scheduled_plan:{task_id}', 'paused'))
    return task_id


def _send_definition(task_id):
    row = _run('SELECT task_prompt, status, next_due_at FROM scheduled_tasks WHERE task_id=%s', (task_id,))[0]
    return (scheduled_sends._read_definition({'task_prompt': row['task_prompt']}),
            row['status'], row['next_due_at'])


def _alert(tenant_id, device, rule='rule-1', user_id=None):
    _run('''INSERT INTO bs_wecom_account_alerts (tenant_id,device_id,wecom_account_id,user_id,notification_rule_id)
            VALUES (%s,%s,%s,%s,%s)''', (tenant_id, device, ACCOUNT, user_id, rule))


# ==================== 换绑后下游真实可用 ====================

def test_daily_plan_scope_freeze_resolves_on_new_device(rebind_env, tenant_id):
    """换绑后日报计划 scope 冻结按新设备解析：selected 范围成员关系保持。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    first = _register(tenant_id, user, _locator(1), old_device)
    second = _register(tenant_id, user, _locator(2), old_device)
    plan = plans.save_daily_plan(tenant_id, user, create=True, account=ACCOUNT, device=old_device,
                                 target_day='yesterday', scope_mode='selected',
                                 conversation_ids=[first['id'], second['id']])
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert data['daily_plan'] is True
    with get_db_connection() as conn:
        task = dict(_run('SELECT * FROM scheduled_tasks WHERE task_id=%s', (plan['task_id'],))[0])
        descriptor, scope_error = plans.freeze_scheduled_plan_in_tx(conn.cursor(), task)
    assert scope_error is None
    assert descriptor['device'] == new_device and descriptor['account'] == ACCOUNT
    assert descriptor['conversation_ids'] == [first['id'], second['id']]
    members = _run('SELECT id FROM bs_wecom_conversations WHERE daily_plan_task_id=%s ORDER BY id', (plan['task_id'],))
    assert [row['id'] for row in members] == [first['id'], second['id']]


def test_scheduled_send_due_freeze_enqueues_on_new_device_group(rebind_env, tenant_id):
    """换绑后定时发送到期入队落到新设备账号组，窗口内不判过期。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    _register(tenant_id, user, _locator(1), old_device)
    send_id = _send_plan(tenant_id, user, old_device, due_now=True)
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    definition, status, next_due = _send_definition(send_id)
    assert definition['device_id'] == new_device and status == 'paused'
    task = dict(_run('SELECT * FROM scheduled_tasks WHERE task_id=%s', (send_id,))[0])
    with get_db_connection() as conn:
        cursor = conn.cursor()
        scheduled_sends.freeze_due_in_tx(cursor, task)
        conn.commit()
    rows = _run('SELECT device_id, account, session, session_name, status, error_code FROM bs_wecom_scheduled_sends '
                'WHERE task_id=%s', (send_id,))
    assert len(rows) == 1
    row = rows[0]
    assert (str(row['device_id']), row['account']) == (new_device, ACCOUNT)
    assert row['status'] == 'queued' and row['error_code'] is None
    assert row['session'] == _locator(1) and row['session_name'] == '售前群'
    definition, status, next_due = _send_definition(send_id)
    assert status == 'active' and next_due is None  # once 消费后状态落 active、无下次到期


def test_create_task_and_directory_add_accept_rebound_rows(rebind_env, tenant_id):
    """换绑后旧会话可在新设备建任务、目录添加不再报 DEVICE_MISMATCH。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    locator = _locator(1)
    conversation = _register(tenant_id, user, locator, old_device)
    targets = [{'session': locator, 'name': '售前群', 'kind': 'group'}]
    with pytest.raises(ConversationServiceError) as mismatch:
        service.add_verified_conversations(tenant_id, user, targets, account=ACCOUNT, device_id=new_device)
    assert mismatch.value.code == 'DEVICE_MISMATCH'
    with pytest.raises(ConversationServiceError) as invalid:
        _task(tenant_id, user, new_device, [locator])
    assert invalid.value.code == 'PROXY_SESSION_INVALID'
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    rows = service.add_verified_conversations(tenant_id, user, targets, account=ACCOUNT, device_id=new_device)
    assert rows[0]['conversation']['id'] == conversation['id']
    created = proxy_tasks.create_task(tenant_id, user, device_id=new_device, account=ACCOUNT,
                                      self_user_id=ACCOUNT, title='新设备任务', agent_id='agent-a',
                                      instruction='有客户提问时回答', sessions=[locator])
    assert str(created['device_id']) == new_device


def test_prepare_inbound_handled_after_rebind_like_delete(rebind_env, tenant_id):
    """准备模式未决批次转 ended_by_rebind 后，已答复入站消息视为已处理，与 ended_by_delete 同口径。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    locator_a, locator_b = _locator(1), _locator(2)
    _register(tenant_id, user, locator_a, old_device)
    _register(tenant_id, user, locator_b, old_device, name='值班群')
    task = _task(tenant_id, user, old_device, [locator_a])
    other = _task(tenant_id, user, old_device, [locator_b], title='值班群代理')
    rebound = _batch(tenant_id, user, task['id'], locator_a, end_msg=8,
                     messages=[{'msg_id': 7}, {'msg_id': 8}], reply_mode='prepare')
    deleted = _batch(tenant_id, user, other['id'], locator_b, end_msg=9,
                     messages=[{'msg_id': 9}], reply_mode='prepare')
    _run('''UPDATE bs_wecom_proxy_batches SET status='reconcile_hold', end_json=%s WHERE id=%s''',
         (Json({'replies': [{'inbound_msg_ids': [7], 'text': '已答复'}]}), rebound['id']))
    _run('''UPDATE bs_wecom_proxy_batches SET status='waiting', end_json=%s WHERE id=%s''',
         (Json({'replies': [{'inbound_msg_ids': [9], 'text': '已答复'}]}), deleted['id']))
    with get_db_connection() as conn:  # 既有删除路径：未决批次转 ended_by_delete（同款结案）
        proxy_tasks.end_undecided_batches_in_tx(conn.cursor(), tenant_id, other['id'], [locator_b],
                                                proxy_tasks.BATCH_ENDED_BY_DELETE)
        conn.commit()
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    statuses = {row['id']: row['status'] for row in
                _run('SELECT id, status FROM bs_wecom_proxy_batches WHERE id=ANY(%s)',
                     ([rebound['id'], deleted['id']],))}
    assert statuses[rebound['id']] == proxy_tasks.BATCH_ENDED_BY_REBIND
    assert statuses[deleted['id']] == proxy_tasks.BATCH_ENDED_BY_DELETE
    assert proxy_tasks.BATCH_TRANSITIONS[proxy_tasks.BATCH_RECONCILE_HOLD] >= {proxy_tasks.BATCH_ENDED_BY_REBIND}

    def handled(batch_id, msg_ids):
        with get_db_connection() as conn:
            item = {**dict(_run('SELECT * FROM bs_wecom_proxy_batches WHERE id=%s', (batch_id,))[0]),
                    'wecom_account_id': ACCOUNT, 'user_id': user, 'tenant_id': tenant_id}
            return _inbound_handled_by_other_tasks(conn.cursor(), item, 'gen-1', msg_ids)

    assert handled(rebound['id'], [{'msg_id': 7}, {'msg_id': 8}]) == {7}
    assert handled(deleted['id'], [{'msg_id': 9}]) == {9}


# ==================== 启动与停止收敛 ====================

def test_stop_requested_task_rebinds_then_starts_clean(rebind_env, tenant_id):
    """stop_requested 收敛后换绑：再启动清零停止标记并按 initial 建基线，账号组退避随启动清理。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    locator = _locator(1)
    _register(tenant_id, user, locator, old_device)
    task = _task(tenant_id, user, old_device, [locator])
    _run('''UPDATE bs_wecom_proxy_tasks SET status='running', has_started=TRUE WHERE id=%s''', (task['id'],))
    _run('''UPDATE bs_wecom_proxy_task_sessions SET monitor_scan=%s WHERE task_id=%s''',
         (Json({'retry_at': 5, 'retry_reason': 'DEVICE_OFFLINE', 'retry_attempt': 2, 'group_pause': True}), task['id']))
    stopped = proxy_tasks.request_stop(tenant_id, user, task['id'])
    assert stopped['stop_settled'] is True and stopped['stop_requested'] is True
    _alert(tenant_id, new_device, rule='rule-new', user_id=user)
    _run('''UPDATE bs_wecom_account_alerts SET alerted_at=NOW(), alerted_reason='DEVICE_OFFLINE'
             WHERE device_id=%s''', (new_device,))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert [item['id'] for item in data['proxy_tasks']] == [task['id']] and data['skipped_tasks'] == []
    started = proxy_tasks.complete_start(tenant_id, user, task['id'], device_id=new_device, self_user_id=ACCOUNT,
                                         baselines={locator: {'cursor': 'c9', 'generation': 'g9', 'watermark': 900}})
    assert started['status'] == 'running' and started['stop_requested'] is False
    target = _run('''SELECT wb1_cursor, source_generation, baseline_origin, monitor_scan
                      FROM bs_wecom_proxy_task_sessions WHERE task_id=%s''', (task['id'],))[0]
    assert (target['wb1_cursor'], target['source_generation'], target['baseline_origin']) == ('c9', 'g9', 'initial')
    assert target['monitor_scan'] is None  # 组暂停退避随启动在新设备账号组清理
    alert = _run('SELECT alerted_at FROM bs_wecom_account_alerts WHERE device_id=%s', (new_device,))[0]
    assert alert['alerted_at'] is None  # 启动代表账号恢复健康，掉线推送标记清除


def test_batch_running_guard_skips_with_reason(rebind_env, tenant_id):
    """防御分支：停止状态的任务仍有执行中批次时按 batch_running 跳过且不改设备。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    locator = _locator(1)
    _register(tenant_id, user, locator, old_device)
    task = _task(tenant_id, user, old_device, [locator])
    batch = _batch(tenant_id, user, task['id'], locator, end_msg=5, messages=[{'msg_id': 5}])
    _run("UPDATE bs_wecom_proxy_batches SET status='running' WHERE id=%s", (batch['id'],))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert data['skipped_tasks'] == [{'id': task['id'], 'title': '售前群代理', 'reason': 'batch_running'}]
    row = _run('SELECT status, device_id, revision FROM bs_wecom_proxy_tasks WHERE id=%s', (task['id'],))[0]
    assert (row['status'], str(row['device_id']), row['revision']) == ('stopped', old_device, 0)


# ==================== 错误与边界 ====================

def test_rebind_from_revoked_source_device_succeeds(rebind_env, tenant_id):
    """旧设备已撤销（revoked）仍可换绑：配置仍在旧设备键上即可搬。"""
    client, user, headers, new_device, _old, revoked_device, _source = rebind_env
    locator = _locator(1)
    conversation = _register(tenant_id, user, locator, revoked_device)
    task = _task(tenant_id, user, revoked_device, [locator])
    data = client.post(BASE, headers=headers, json=_body(revoked_device, new_device)).json()['data']
    assert data['conversations'] == 1 and [item['id'] for item in data['proxy_tasks']] == [task['id']]
    assert str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation['id'],))[0]['device_id']) == new_device


def test_no_selected_device_summary_null_and_post_409(rebind_env, tenant_id):
    """没有选定设备：汇总 current_device 为 null；POST 409 DEVICE_UNAVAILABLE。"""
    client, user, headers, _new, old_device, _revoked, _source = rebind_env
    conversation = _register(tenant_id, user, _locator(1), old_device)
    _run('UPDATE local_tool_devices SET selected=FALSE WHERE tenant_id=%s', (tenant_id,))
    data = client.get(BASE, headers=headers).json()['data']
    assert data['current_device'] is None
    assert [group['device_id'] for group in data['bindings']] == [old_device]
    response = client.post(BASE, headers=headers, json=_body(old_device, str(uuid4())))
    assert response.status_code == 409 and response.json()['code'] == 'DEVICE_UNAVAILABLE'
    assert str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation['id'],))[0]['device_id']) == old_device


def test_directory_failure_passes_through_and_keeps_data(rebind_env, tenant_id):
    """受信目录读取失败：错误码与文案原样透出，任何数据不变。"""
    client, user, headers, new_device, old_device, _revoked, source = rebind_env
    conversation = _register(tenant_id, user, _locator(1), old_device)
    source['result'] = {'success': False, 'code': 'DIRECTORY_DOWN', 'message': '目录暂时不可用'}
    response = client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert response.status_code == 409
    assert response.json()['code'] == 'DIRECTORY_DOWN' and response.json()['error'] == '目录暂时不可用'
    assert str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation['id'],))[0]['device_id']) == old_device


def test_second_rebind_returns_404_and_changes_nothing(rebind_env, tenant_id):
    """同一旧设备连续换绑：第二次 404 REBIND_SOURCE_NOT_FOUND 且数据不变。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    conversation = _register(tenant_id, user, _locator(1), old_device)
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    again = client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert again.status_code == 404 and again.json()['code'] == 'REBIND_SOURCE_NOT_FOUND'
    assert str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation['id'],))[0]['device_id']) == new_device


def test_alert_copy_skips_rows_without_rule(rebind_env, tenant_id):
    """旧设备推送规则已被清空（rule=NULL 的配置行）不复制到新设备。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    _register(tenant_id, user, _locator(1), old_device)
    _task(tenant_id, user, old_device, [_locator(1)])
    _alert(tenant_id, old_device, rule=None, user_id=user)
    assert client.post(BASE, headers=headers, json=_body(old_device, new_device)).status_code == 200
    assert _run('SELECT 1 FROM bs_wecom_account_alerts WHERE device_id=%s', (new_device,)) == []
    assert _run('SELECT 1 FROM bs_wecom_account_alerts WHERE device_id=%s', (old_device,))


def test_other_account_send_plans_untouched(rebind_env, tenant_id):
    """账号过滤覆盖定时发送计划：他人账号的定时发送计划留在旧设备（日报计划
    每用户仅一行，无法构造同设备双账号并存，账号过滤由单行不变量保证）。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    _register(tenant_id, user, _locator(1), old_device)
    _register(tenant_id, user, _locator(2, account=OTHER), old_device, name='同事群')
    mine_daily = plans.save_daily_plan(tenant_id, user, create=True, account=ACCOUNT, device=old_device,
                                       target_day='yesterday', scope_mode='all', conversation_ids=[])
    mine_send = _send_plan(tenant_id, user, old_device, name='我的通知')
    other_send = _send_plan(tenant_id, user, old_device, account=OTHER, name='同事通知', session=_locator(2, account=OTHER))
    data = client.post(BASE, headers=headers, json=_body(old_device, new_device)).json()['data']
    assert data['daily_plan'] is True
    assert [item['task_id'] for item in data['scheduled_plans']] == [mine_send]
    assert plans.parse_plan_prompt(_run('SELECT task_prompt FROM scheduled_tasks WHERE task_id=%s',
                                        (mine_daily['task_id'],))[0]['task_prompt'])['device'] == new_device
    assert _send_definition(mine_send)[0]['device_id'] == new_device
    assert _send_definition(other_send)[0]['device_id'] == old_device


# ==================== 事务原子性 ====================

def test_rebind_rolls_back_atomically_on_midway_failure(rebind_env, tenant_id, monkeypatch):
    """推送规则复制阶段抛异常：会话、任务、批次、日报与定时计划全部回滚，无部分写入。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    locator = _locator(1)
    conversation = _register(tenant_id, user, locator, old_device)
    task = _task(tenant_id, user, old_device, [locator])
    batch = _batch(tenant_id, user, task['id'], locator, end_msg=5, messages=[{'msg_id': 5}])
    daily_id = plans.save_daily_plan(tenant_id, user, create=True, account=ACCOUNT, device=old_device,
                                     target_day='yesterday', scope_mode='all', conversation_ids=[])['task_id']
    send_id = _send_plan(tenant_id, user, old_device)
    _alert(tenant_id, old_device, user_id=user)

    def boom(*_args, **_kwargs):
        raise RuntimeError('fixture rebind_alert_failure')

    monkeypatch.setattr(account_alerts, 'rebind_in_tx', boom)
    with pytest.raises(RuntimeError, match='fixture rebind_alert_failure'):
        client.post(BASE, headers=headers, json=_body(old_device, new_device))
    assert str(_run('SELECT device_id FROM bs_wecom_conversations WHERE id=%s', (conversation['id'],))[0]['device_id']) == old_device
    task_row = _run('SELECT device_id, revision, status FROM bs_wecom_proxy_tasks WHERE id=%s', (task['id'],))[0]
    assert (str(task_row['device_id']), task_row['revision'], task_row['status']) == (old_device, 0, 'stopped')
    assert _run('SELECT status FROM bs_wecom_proxy_batches WHERE id=%s', (batch['id'],))[0]['status'] == 'pending'
    assert plans.parse_plan_prompt(_run('SELECT task_prompt FROM scheduled_tasks WHERE task_id=%s',
                                        (daily_id,))[0]['task_prompt'])['device'] == old_device
    assert _send_definition(send_id)[0]['device_id'] == old_device
    assert str(_run('SELECT device_id FROM bs_wecom_account_alerts WHERE tenant_id=%s',
                    (tenant_id,))[0]['device_id']) == old_device
    assert _run("SELECT count(*) AS n FROM bs_wecom_proxy_batches WHERE task_id=%s AND status='ended_by_rebind'",
                (task['id'],))[0]['n'] == 0


# ==================== 汇总细节（开发者用例未覆盖） ====================

def test_summary_counts_unknown_old_device_for_loose_rows(rebind_env, tenant_id):
    """配置指向已不存在的设备 ID 时汇总仍给出分组（名称缺失回退设备 ID），不报错。"""
    client, user, headers, new_device, old_device, _revoked, _source = rebind_env
    ghost_device = str(uuid4())
    conversation = _register(tenant_id, user, _locator(1), ghost_device)
    data = client.get(BASE, headers=headers).json()['data']
    assert data['current_device']['device_id'] == new_device
    assert [group['device_id'] for group in data['bindings']] == [ghost_device]
    assert data['bindings'][0]['name'] is None and data['bindings'][0]['conversation_count'] == 1
