"""企微工作区四页签管理员全租户只读可见性（需求单 #28）。

租户管理员（含带 X-Tenant-Id 的平台管理员）在 12 个 GET 接口放开为全租户
只读并标注属主；写接口与普通用户属主范围不变（对他人资源 404）。
真实 PG 运行（dev_test.sh --isolated-db / compose sql lane）。
"""

from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from src.db.database import get_db_connection
from src.saas.middleware import TenantContextMiddleware
from src.wecom_conversation import (api, archive, proxy_api, proxy_tasks, scheduled_api,
                                    scheduled_sends, service)

from .conftest import _cleanup_tenant
from .test_proxy_tasks_service import ACCOUNT, _locator

BASE = '/api/wecom-conversations'
PROXY = '/api/wecom-proxy-tasks'
SCHEDULED = '/api/wecom-conversations/scheduled-sends'
BUSINESS_DATE = date(2026, 1, 5)
FUTURE = '2099-05-01 09:00:00'


def _run(sql, args=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, args)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _authenticated(tenant_id, role):
    uid, token = str(uuid4()), str(uuid4())
    _run('INSERT INTO users (user_id, tenant_id, role, username, phone) VALUES (%s,%s,%s,%s,%s)',
         (uid, tenant_id, role, f'用户-{uid[:6]}', f'138{uuid4().hex[:8]}'))
    _run("INSERT INTO tokens (user_id, token, expires_at) VALUES (%s,%s,NOW()+INTERVAL '8 days')", (uid, token))
    return uid, {'Authorization': f'Bearer {token}'}


def _register(tenant_id, user_id, device, locator, name):
    with get_db_connection() as conn:
        row, _ = archive.register_scope(conn, tenant_id, user_id, locator,
                                        name=name, kind='group', device_id=device,
                                        reason='manual_add')
        conn.commit()
    return row['id']


def _plan_write(device, locator):
    return {'name': '改名后的计划', 'text': '新正文', 'sessions': [locator],
            'schedule_type': 'once', 'time_config': {'run_at': FUTURE},
            'expected_device_id': device, 'expected_source_generation': 'gen-a'}


@pytest.fixture
def bound_api(db_ready, tenant_id):
    _run("INSERT INTO tenants (tenant_id, tenant_type) VALUES (%s,'real')", (tenant_id,))
    other_tenant = f"wecom_test_{uuid4().hex[:12]}"
    _run("INSERT INTO tenants (tenant_id, tenant_type) VALUES (%s,'real')", (other_tenant,))

    admin, admin_headers = _authenticated(tenant_id, 'tenant_admin')
    user_a, a_headers = _authenticated(tenant_id, 'user')
    user_b, b_headers = _authenticated(tenant_id, 'user')
    platform, platform_headers = _authenticated(None, 'platform_admin')
    other_admin, other_admin_headers = _authenticated(other_tenant, 'tenant_admin')

    device_a, device_b = str(uuid4()), str(uuid4())
    locator_a, locator_b = _locator(1), _locator(2, account='acc-b')
    conv_a = _register(tenant_id, user_a, device_a, locator_a, name='A 的会话')
    conv_b = _register(tenant_id, user_b, device_b, locator_b, name='B 的会话')
    for device_id, owner, name in [(device_a, user_a, 'A 的设备'), (device_b, user_b, 'B 的设备')]:
        _run('''INSERT INTO local_tool_devices (id, tenant_id, user_id, name, token_hash)
                VALUES (%s,%s,%s,%s,%s)''', (device_id, tenant_id, owner, name, device_id))

    (msg_a,) = _run('''INSERT INTO bs_wecom_messages
        (tenant_id, user_id, conversation_id, source_generation, source_message_id,
         sender_id, sender_name, name_source, sender_side, sent_at)
        VALUES (%s,%s,%s,'g1',1,%s,%s,'user_table','peer','2026-01-05 10:00') RETURNING id''',
        (tenant_id, user_a, conv_a, 'peer-a', '访客甲'))
    (msg_b,) = _run('''INSERT INTO bs_wecom_messages
        (tenant_id, user_id, conversation_id, source_generation, source_message_id,
         sender_id, sender_name, name_source, sender_side, sent_at)
        VALUES (%s,%s,%s,'g1',1,%s,%s,'user_table','peer','2026-01-05 11:00') RETURNING id''',
        (tenant_id, user_b, conv_b, 'peer-b', '访客乙'))
    for owner, conversation_id in [(user_a, conv_a), (user_b, conv_b)]:
        _run('''INSERT INTO bs_wecom_daily_summaries
            (tenant_id, user_id, conversation_id, business_date, timezone, summary)
            VALUES (%s,%s,%s,%s,'Asia/Shanghai',%s)''',
            (tenant_id, owner, conversation_id, BUSINESS_DATE, Json({'overview': '当日要点'})))

    task_a = proxy_tasks.create_task(tenant_id, user_a, device_id=device_a, account=ACCOUNT,
                                     self_user_id=ACCOUNT, title='A 的任务', agent_id='agent-a',
                                     instruction='I', sessions=[locator_a])
    task_b = proxy_tasks.create_task(tenant_id, user_b, device_id=device_b, account='acc-b',
                                     self_user_id='acc-b', title='B 的任务', agent_id='agent-a',
                                     instruction='I', sessions=[locator_b])
    (target_b,) = _run('SELECT id FROM bs_wecom_proxy_task_sessions WHERE task_id=%s', (task_b['id'],))

    plan_a = scheduled_sends.create_plan(tenant_id, user_a, device_id=device_a, account=ACCOUNT,
                                         name='A 的计划', sessions=[locator_a], text='你好',
                                         schedule_type='once', time_config={'run_at': FUTURE})
    plan_b = scheduled_sends.create_plan(tenant_id, user_b, device_id=device_b, account='acc-b',
                                         name='B 的计划', sessions=[locator_b], text='你好',
                                         schedule_type='once', time_config={'run_at': FUTURE})
    for owner, plan, device, locator, session_name in [
            (user_a, plan_a, device_a, locator_a, 'A 的会话'),
            (user_b, plan_b, device_b, locator_b, 'B 的会话')]:
        _run('''INSERT INTO bs_wecom_scheduled_sends
            (tenant_id, user_id, task_id, plan_order, plan_name, due_at, deadline_at,
             target_order, device_id, account, session, session_name, text, status)
            VALUES (%s,%s,%s,0,%s,'2026-01-06 09:00','2026-01-06 09:10',0,%s,%s,%s,%s,'你好','failed')''',
            (tenant_id, owner, plan['task_id'], plan['name'], device, plan['account'],
             locator, session_name))

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(api.router)
    app.include_router(proxy_api.router)
    app.include_router(scheduled_api.router)
    ids = {'tenant': tenant_id, 'admin_headers': admin_headers, 'a_headers': a_headers,
           'b_headers': b_headers, 'platform_headers': platform_headers,
           'other_admin_headers': other_admin_headers, 'user_a': user_a, 'user_b': user_b,
           'conv_a': conv_a, 'conv_b': conv_b, 'msg_a': msg_a['id'], 'msg_b': msg_b['id'],
           'task_a': task_a['id'], 'task_b': task_b['id'], 'target_b': target_b['id'],
           'plan_a': plan_a['task_id'], 'plan_b': plan_b['task_id'],
           'device_a': device_a, 'device_b': device_b, 'locator_b': locator_b}
    yield TestClient(app), ids
    for owned_tenant in (tenant_id, other_tenant):
        _cleanup_tenant(owned_tenant)
    _run('DELETE FROM tokens WHERE user_id = ANY(%s)', ([admin, user_a, user_b, platform, other_admin],))
    _run('DELETE FROM users WHERE user_id = ANY(%s)', ([admin, user_a, user_b, platform, other_admin],))
    _run('DELETE FROM tenants WHERE tenant_id = ANY(%s)', ([tenant_id, other_tenant],))


def test_admin_sees_all_tenant_rows_with_owner_across_twelve_get_endpoints(bound_api):
    client, ids = bound_api
    admin = ids['admin_headers']

    conversations = client.get(f'{BASE}/conversations', headers=admin).json()['data']['conversations']
    assert {row['user_id'] for row in conversations} == {ids['user_a'], ids['user_b']}
    assert all(row['owner_name'] for row in conversations)

    detail = client.get(f"{BASE}/conversations/{ids['conv_a']}", headers=admin)
    assert detail.status_code == 200
    assert detail.json()['data']['conversation']['user_id'] == ids['user_a']
    timeline = client.get(f"{BASE}/conversations/{ids['conv_a']}/messages", headers=admin)
    assert timeline.status_code == 200 and timeline.json()['data']['messages']
    assert client.get(f"{BASE}/messages/{ids['msg_a']}", headers=admin).status_code == 200

    reports = client.get(f'{BASE}/daily-reports', headers=admin,
                         params={'business_date': BUSINESS_DATE.isoformat()}).json()['data']['reports']
    assert {row['user_id'] for row in reports} == {ids['user_a'], ids['user_b']}
    assert all(row['owner_name'] for row in reports)
    summaries = client.get(f"{BASE}/conversations/{ids['conv_b']}/daily-summaries", headers=admin)
    assert summaries.status_code == 200 and summaries.json()['data']['summaries']

    tasks = client.get(PROXY, headers=admin).json()['data']['tasks']
    assert {row['user_id'] for row in tasks} == {ids['user_a'], ids['user_b']}
    assert all(row['owner_name'] for row in tasks)
    assert client.get(f"{PROXY}/{ids['task_a']}", headers=admin).status_code == 200
    assert client.get(f"{PROXY}/{ids['task_b']}", headers=admin).json()['data']['task']['user_id'] == ids['user_b']
    alert = client.get(f"{PROXY}/{ids['task_b']}/account_alert", headers=admin)
    assert alert.status_code == 200 and alert.json()['data']['account_alert']['device_id'] == ids['device_b']

    plans = client.get(SCHEDULED, headers=admin).json()['data']['plans']
    assert {row['user_id'] for row in plans} == {ids['user_a'], ids['user_b']}
    assert all(row['owner_name'] for row in plans)
    # 会话/设备名按各自属主解析（严格签名，不跨属主取行）
    assert all(plan['device_name'] for plan in plans)
    assert all(any(plan['session_names'].values()) for plan in plans)
    assert client.get(f"{SCHEDULED}/{ids['plan_a']}", headers=admin).json()['data']['plan']['user_id'] == ids['user_a']

    executions = client.get(f'{SCHEDULED}/executions', headers=admin).json()['data']['executions']
    assert {row['user_id'] for row in executions} == {ids['user_a'], ids['user_b']}
    assert all(row['owner_name'] for row in executions)


def test_ordinary_user_stays_owner_scoped_and_other_details_404(bound_api):
    client, ids = bound_api
    user_a = ids['a_headers']

    conversations = client.get(f'{BASE}/conversations', headers=user_a).json()['data']['conversations']
    assert {row['user_id'] for row in conversations} == {ids['user_a']}
    assert all(row['owner_name'] for row in conversations)
    assert client.get(f"{BASE}/conversations/{ids['conv_b']}", headers=user_a).status_code == 404
    assert client.get(f"{BASE}/conversations/{ids['conv_b']}/messages", headers=user_a).status_code == 404
    assert client.get(f"{BASE}/messages/{ids['msg_b']}", headers=user_a).status_code == 404
    reports = client.get(f'{BASE}/daily-reports', headers=user_a,
                         params={'business_date': BUSINESS_DATE.isoformat()}).json()['data']['reports']
    assert {row['user_id'] for row in reports} == {ids['user_a']}
    # 他人会话的日报历史：普通用户查不到任何行（既有空列表行为不变）
    others = client.get(f"{BASE}/conversations/{ids['conv_b']}/daily-summaries", headers=user_a)
    assert others.status_code == 200 and others.json()['data']['summaries'] == []

    tasks = client.get(PROXY, headers=user_a).json()['data']['tasks']
    assert {row['user_id'] for row in tasks} == {ids['user_a']}
    assert client.get(f"{PROXY}/{ids['task_b']}", headers=user_a).status_code == 404
    assert client.get(f"{PROXY}/{ids['task_b']}/account_alert", headers=user_a).status_code == 404

    plans = client.get(SCHEDULED, headers=user_a).json()['data']['plans']
    assert {row['user_id'] for row in plans} == {ids['user_a']}
    assert client.get(f"{SCHEDULED}/{ids['plan_b']}", headers=user_a).status_code == 404
    executions = client.get(f'{SCHEDULED}/executions', headers=user_a).json()['data']['executions']
    assert {row['user_id'] for row in executions} == {ids['user_a']}


def test_cross_tenant_admin_sees_nothing_and_platform_admin_reads_with_header(bound_api, tenant_id):
    client, ids = bound_api
    other = ids['other_admin_headers']
    assert client.get(f'{BASE}/conversations', headers=other).json()['data']['conversations'] == []
    assert client.get(f"{BASE}/conversations/{ids['conv_a']}", headers=other).status_code == 404
    assert client.get(f"{PROXY}/{ids['task_a']}", headers=other).status_code == 404
    assert client.get(f"{SCHEDULED}/{ids['plan_a']}", headers=other).status_code == 404

    platform = {**ids['platform_headers'], 'X-Tenant-Id': tenant_id}
    conversations = client.get(f'{BASE}/conversations', headers=platform).json()['data']['conversations']
    assert {row['user_id'] for row in conversations} == {ids['user_a'], ids['user_b']}
    tasks = client.get(PROXY, headers=platform).json()['data']['tasks']
    assert {row['user_id'] for row in tasks} == {ids['user_a'], ids['user_b']}
    plans = client.get(SCHEDULED, headers=platform).json()['data']['plans']
    assert {row['user_id'] for row in plans} == {ids['user_a'], ids['user_b']}


def test_admin_writes_on_others_resources_stay_404_and_own_resources_work(bound_api):
    client, ids = bound_api
    admin = ids['admin_headers']
    b_task, b_plan, b_target = ids['task_b'], ids['plan_b'], ids['target_b']

    assert client.post(f'{PROXY}/{b_task}/start', headers=admin).status_code == 404
    assert client.post(f'{PROXY}/{b_task}/stop', headers=admin).status_code == 404
    assert client.put(f'{PROXY}/{b_task}', headers=admin, json={'title': '改名'}).status_code == 404
    assert client.delete(f'{PROXY}/{b_task}', headers=admin).status_code == 404
    assert client.post(f'{PROXY}/{b_task}/targets/{b_target}/recover',
                       headers=admin, json={'mode': 'rebaseline'}).status_code == 404
    assert client.put(f'{PROXY}/{b_task}/account_alert',
                      headers=admin, json={'notification_rule_id': None}).status_code == 404

    assert client.post(f'{SCHEDULED}/{b_plan}/enable', headers=admin).status_code == 404
    assert client.post(f'{SCHEDULED}/{b_plan}/pause', headers=admin).status_code == 404
    assert client.patch(f'{SCHEDULED}/{b_plan}', headers=admin,
                        json=_plan_write(ids['device_b'], ids['locator_b'])).status_code == 404
    assert client.delete(f'{SCHEDULED}/{b_plan}', headers=admin).status_code == 404

    # 本人资源写路径不受影响
    enabled = client.post(f"{SCHEDULED}/{ids['plan_a']}/enable", headers=ids['a_headers'])
    assert enabled.json()['data']['plan']['status'] == 'active'
    deleted = client.delete(f"{PROXY}/{ids['task_a']}", headers=ids['a_headers'])
    assert deleted.status_code == 200 and deleted.json()['data']['task']['status'] == 'deleted'


def test_service_get_conversation_owner_regression(bound_api):
    _, ids = bound_api
    assert service.get_conversation(ids['tenant'], ids['user_a'], ids['conv_b']) is None
    assert service.get_conversation(ids['tenant'], ids['user_a'], ids['conv_a'])['id'] == ids['conv_a']


def test_owner_names_maps_users_and_empty_input(db_ready):
    assert service.owner_names([]) == {}
    uid, _ = _authenticated(None, 'platform_admin')
    try:
        names = service.owner_names([uid, 'missing-user'])
        assert names[uid].startswith('用户-')
        assert 'missing-user' not in names
    finally:
        _run('DELETE FROM tokens WHERE user_id=%s', (uid,))
        _run('DELETE FROM users WHERE user_id=%s', (uid,))
