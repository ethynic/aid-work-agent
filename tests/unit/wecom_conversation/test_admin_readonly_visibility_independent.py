"""企微管理员全租户只读放开 —— 独立测试智能体补充用例（不重复开发者主路径）。

聚焦开发者 test_admin_readonly_visibility.py 之外的场景：
- 跨租户隔离全入口核对（另一租户管理员各读接口空/404；指定他人或不存在的
  X-Tenant-Id 被拒 403；平台管理员无 X-Tenant-Id 的实际行为留档）
- 管理员对他人资源每个写入口 404 且无副作用（行级快照比对）
- 数据层可选属主回归：真实 user_id 只返回本人行；None 返回全租户行且
  绝不跨租户；_owned_plan(lock=True) 写路径查不到他人计划
- owner_names 回落（用户名/手机号/双空为 null/不存在用户）与
  owner_clause 参数化（用户输入不进 SQL 文本）
- 列表细节：include_deleted 软删除、executions task_id 过滤、
  daily-reports last_generation 本人口径、conversations 跨用户分页
真实 PG 运行（compose sql lane / dev_test.sh --isolated-db）。
"""

import json
from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from src.db.database import get_db_connection
from src.saas.middleware import TenantContextMiddleware
from src.wecom_conversation import (account_alerts, api, proxy_api, proxy_tasks,
                                    scheduled_api, scheduled_sends, service)

from .conftest import _cleanup_tenant
from .test_proxy_tasks_service import ACCOUNT, _locator

BASE = '/api/wecom-conversations'
PROXY = '/api/wecom-proxy-tasks'
SCHEDULED = '/api/wecom-conversations/scheduled-sends'
BUSINESS_DATE = date(2026, 2, 8)
FUTURE = '2099-06-01 09:00:00'


def _run(sql, args=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, args)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _one(sql, args=()):
    rows = _run(sql, args)
    if not rows:
        return None
    row = rows[0]
    return list(row.values())[0] if isinstance(row, dict) else row[0]


def _user(tenant_id, role, username=None, phone='auto'):
    """建用户与 token；phone='auto' 生成随机手机号，None 表示不写手机号。"""
    uid, token = str(uuid4()), str(uuid4())
    if phone == 'auto':
        phone = f'139{uuid4().hex[:8]}'
    _run('INSERT INTO users (user_id, tenant_id, role, username, phone) VALUES (%s,%s,%s,%s,%s)',
         (uid, tenant_id, role, username, phone))
    _run("INSERT INTO tokens (user_id, token, expires_at) VALUES (%s,%s,NOW()+INTERVAL '8 days')",
         (uid, token))
    return uid, {'Authorization': f'Bearer {token}'}


def _register(tenant_id, user_id, device, locator, name):
    from src.wecom_conversation import archive
    with get_db_connection() as conn:
        row, _ = archive.register_scope(conn, tenant_id, user_id, locator,
                                        name=name, kind='group', device_id=device,
                                        reason='manual_add')
        conn.commit()
    return row['id']


def _plan_write(device, locator):
    return {'name': '管理员改名尝试', 'text': '新正文', 'sessions': [locator],
            'schedule_type': 'once', 'time_config': {'run_at': FUTURE},
            'expected_device_id': device, 'expected_source_generation': 'gen-a'}


def _snapshot_task(task_id):
    return _run('SELECT status, revision, stop_requested, deleted_at, title '
                'FROM bs_wecom_proxy_tasks WHERE id=%s', (task_id,))


def _snapshot_plan(task_id):
    return _run('SELECT status, updated_at FROM scheduled_tasks WHERE task_id=%s', (task_id,))


@pytest.fixture
def indep_api(db_ready, tenant_id):
    _run("INSERT INTO tenants (tenant_id, tenant_type) VALUES (%s,'real')", (tenant_id,))
    other_tenant = f"wecom_test_{uuid4().hex[:12]}"
    _run("INSERT INTO tenants (tenant_id, tenant_type) VALUES (%s,'real')", (other_tenant,))

    admin, admin_headers = _user(tenant_id, 'tenant_admin')
    user_a, a_headers = _user(tenant_id, 'user', username='独立-甲')
    user_b, b_headers = _user(tenant_id, 'user', username='')
    # 属主显示名回落用：用户名与手机号皆空（COALESCE 落空 → owner_name null）
    user_c, _ = _user(tenant_id, 'user', username='', phone=None)
    platform, platform_headers = _user(None, 'platform_admin')
    other_admin, other_admin_headers = _user(other_tenant, 'tenant_admin')
    all_users = [admin, user_a, user_b, user_c, platform, other_admin]

    device_a, device_b, device_c = str(uuid4()), str(uuid4()), str(uuid4())
    locator_a, locator_b = _locator(11), _locator(12, account='acc-b')
    locator_c = _locator(13, account='acc-c')
    conv_a = _register(tenant_id, user_a, device_a, locator_a, name='甲会话')
    conv_b = _register(tenant_id, user_b, device_b, locator_b, name='乙会话')
    conv_c = _register(tenant_id, user_c, device_c, locator_c, name='丙会话')
    for device_id, owner, name in [(device_a, user_a, '甲设备'), (device_b, user_b, '乙设备'),
                                   (device_c, user_c, '丙设备')]:
        _run('''INSERT INTO local_tool_devices (id, tenant_id, user_id, name, token_hash)
                VALUES (%s,%s,%s,%s,%s)''', (device_id, tenant_id, owner, name, device_id))

    (msg_a,) = _run('''INSERT INTO bs_wecom_messages
        (tenant_id, user_id, conversation_id, source_generation, source_message_id,
         sender_id, sender_name, name_source, sender_side, sent_at)
        VALUES (%s,%s,%s,'g1',1,%s,%s,'user_table','peer','2026-02-08 10:00') RETURNING id''',
        (tenant_id, user_a, conv_a, 'peer-a', '访客甲'))
    (msg_b,) = _run('''INSERT INTO bs_wecom_messages
        (tenant_id, user_id, conversation_id, source_generation, source_message_id,
         sender_id, sender_name, name_source, sender_side, sent_at)
        VALUES (%s,%s,%s,'g1',1,%s,%s,'user_table','peer','2026-02-08 11:00') RETURNING id''',
        (tenant_id, user_b, conv_b, 'peer-b', '访客乙'))
    for owner, conversation_id in [(user_a, conv_a), (user_b, conv_b), (user_c, conv_c)]:
        _run('''INSERT INTO bs_wecom_daily_summaries
            (tenant_id, user_id, conversation_id, business_date, timezone, summary)
            VALUES (%s,%s,%s,%s,'Asia/Shanghai',%s)''',
            (tenant_id, owner, conversation_id, BUSINESS_DATE, Json({'overview': '要点'})))

    task_a = proxy_tasks.create_task(tenant_id, user_a, device_id=device_a, account=ACCOUNT,
                                     self_user_id=ACCOUNT, title='甲任务', agent_id='agent-a',
                                     instruction='I', sessions=[locator_a])
    task_b = proxy_tasks.create_task(tenant_id, user_b, device_id=device_b, account='acc-b',
                                     self_user_id='acc-b', title='乙任务', agent_id='agent-a',
                                     instruction='I', sessions=[locator_b])
    (target_b,) = _run('SELECT id FROM bs_wecom_proxy_task_sessions WHERE task_id=%s', (task_b['id'],))

    plan_a = scheduled_sends.create_plan(tenant_id, user_a, device_id=device_a, account=ACCOUNT,
                                         name='甲计划', sessions=[locator_a], text='hi',
                                         schedule_type='once', time_config={'run_at': FUTURE})
    plan_b = scheduled_sends.create_plan(tenant_id, user_b, device_id=device_b, account='acc-b',
                                         name='乙计划', sessions=[locator_b], text='hi',
                                         schedule_type='once', time_config={'run_at': FUTURE})
    for owner, plan, device, locator, session_name in [
            (user_a, plan_a, device_a, locator_a, '甲会话'),
            (user_b, plan_b, device_b, locator_b, '乙会话')]:
        _run('''INSERT INTO bs_wecom_scheduled_sends
            (tenant_id, user_id, task_id, plan_order, plan_name, due_at, deadline_at,
             target_order, device_id, account, session, session_name, text, status)
            VALUES (%s,%s,%s,0,%s,'2026-02-09 09:00','2026-02-09 09:10',0,%s,%s,%s,%s,'hi','failed')''',
            (tenant_id, owner, plan['task_id'], plan['name'], device, plan['account'],
             locator, session_name))

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(api.router)
    app.include_router(proxy_api.router)
    app.include_router(scheduled_api.router)
    ids = {'tenant': tenant_id, 'other_tenant': other_tenant,
           'admin_headers': admin_headers, 'a_headers': a_headers, 'b_headers': b_headers,
           'platform_headers': platform_headers, 'other_admin_headers': other_admin_headers,
           'admin': admin, 'user_a': user_a, 'user_b': user_b, 'user_c': user_c,
           'conv_a': conv_a, 'conv_b': conv_b, 'conv_c': conv_c,
           'msg_a': msg_a['id'], 'msg_b': msg_b['id'],
           'task_a': task_a['id'], 'task_b': task_b['id'], 'target_b': target_b['id'],
           'plan_a': plan_a['task_id'], 'plan_b': plan_b['task_id'],
           'device_a': device_a, 'locator_a': locator_a, 'locator_b': locator_b}
    yield TestClient(app), ids
    for owned_tenant in (tenant_id, other_tenant):
        _cleanup_tenant(owned_tenant)
    _run('DELETE FROM tokens WHERE user_id = ANY(%s)', (all_users,))
    _run('DELETE FROM users WHERE user_id = ANY(%s)', (all_users,))
    _run('DELETE FROM tenants WHERE tenant_id = ANY(%s)', ([tenant_id, other_tenant],))


# ==================== 跨租户隔离 ====================

def test_other_tenant_admin_sees_nothing_on_every_read_entry(indep_api):
    client, ids = indep_api
    other = ids['other_admin_headers']

    assert client.get(f'{BASE}/conversations', headers=other).json()['data']['conversations'] == []
    assert client.get(f"{BASE}/conversations/{ids['conv_a']}", headers=other).status_code == 404
    assert client.get(f"{BASE}/conversations/{ids['conv_a']}/messages", headers=other).status_code == 404
    assert client.get(f"{BASE}/messages/{ids['msg_a']}", headers=other).status_code == 404
    reports = client.get(f'{BASE}/daily-reports', headers=other,
                         params={'business_date': BUSINESS_DATE.isoformat()}).json()['data']
    assert reports['reports'] == [] and reports['last_generation'] is None
    summaries = client.get(f"{BASE}/conversations/{ids['conv_a']}/daily-summaries", headers=other)
    assert summaries.status_code == 200 and summaries.json()['data']['summaries'] == []
    assert client.get(PROXY, headers=other).json()['data']['tasks'] == []
    assert client.get(f"{PROXY}/{ids['task_a']}", headers=other).status_code == 404
    assert client.get(f"{PROXY}/{ids['task_a']}/account_alert", headers=other).status_code == 404
    assert client.get(SCHEDULED, headers=other).json()['data']['plans'] == []
    assert client.get(f"{SCHEDULED}/{ids['plan_a']}", headers=other).status_code == 404
    assert client.get(f'{SCHEDULED}/executions', headers=other).json()['data']['executions'] == []


def test_foreign_tenant_header_denied_403(indep_api):
    client, ids = indep_api
    foreign = {'X-Tenant-Id': ids['other_tenant']}
    # 租户管理员指定他人租户：中间件拒绝整个请求
    assert client.get(f'{BASE}/conversations',
                      headers={**ids['admin_headers'], **foreign}).status_code == 403
    # 普通用户同样不可伪造他人租户
    assert client.get(f'{BASE}/conversations',
                      headers={**ids['a_headers'], **foreign}).status_code == 403
    # 平台管理员指定不存在的租户：拒绝，不静默回退全局视图
    missing = {'X-Tenant-Id': f'wecom_test_{uuid4().hex[:12]}'}
    assert client.get(f'{BASE}/conversations',
                      headers={**ids['platform_headers'], **missing}).status_code == 403


def test_platform_admin_without_header_records_actual_behavior(indep_api):
    """平台管理员不带 X-Tenant-Id：当前中间件保持全局语义（tenant_id=None），
    端点 `_current_user_scope` 报 400「缺少租户上下文」。留档记录实际结果。"""
    client, ids = indep_api
    response = client.get(f'{BASE}/conversations', headers=ids['platform_headers'])
    assert response.status_code == 400
    assert response.json()['code'] == 'VALIDATION_FAILED'


# ==================== 写入口 404 且无副作用 ====================

def test_admin_writes_on_others_resources_404_without_side_effects(indep_api):
    client, ids = indep_api
    admin = ids['admin_headers']
    b_task, b_plan, b_target = ids['task_b'], ids['plan_b'], ids['target_b']
    task_before = _snapshot_task(b_task)
    plan_before = _snapshot_plan(b_plan)
    target_before = _run('SELECT status, halted_reason, wb1_cursor, monitor_invocation_id '
                         'FROM bs_wecom_proxy_task_sessions WHERE id=%s', (b_target,))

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
                        json=_plan_write(ids['device_a'], ids['locator_b'])).status_code == 404
    assert client.delete(f'{SCHEDULED}/{b_plan}', headers=admin).status_code == 404

    assert _snapshot_task(b_task) == task_before
    assert _snapshot_plan(b_plan) == plan_before
    assert _run('SELECT status, halted_reason, wb1_cursor, monitor_invocation_id '
                'FROM bs_wecom_proxy_task_sessions WHERE id=%s', (b_target,)) == target_before
    assert _one('SELECT count(*) FROM bs_wecom_account_alerts WHERE tenant_id=%s '
                'AND device_id=(SELECT device_id FROM bs_wecom_proxy_tasks WHERE id=%s)',
                (ids['tenant'], b_task)) == 0

    # 对他人会话的两个写入口（管理员名下无 ready 设备时的实际结果留档）：
    # 入口在属主校验前即 409，不产生任何行
    added = client.post(f'{BASE}/conversations/add', headers=admin,
                        json={'sessions': [ids['locator_b']]})
    assert added.status_code == 409
    assert _one('SELECT count(*) FROM bs_wecom_conversations WHERE tenant_id=%s AND user_id=%s',
                (ids['tenant'], ids['admin'])) == 0
    generated = client.post(f'{BASE}/daily-reports/generate', headers=admin,
                            json={'conversation_ids': [ids['conv_b']]})
    assert generated.status_code == 409
    assert _one('SELECT count(*) FROM agent_runners WHERE tenant_id=%s AND user_id=%s',
                (ids['tenant'], ids['admin'])) == 0


# ==================== 数据层可选属主回归（真实 user_id / None / 跨租户） ====================

def test_service_owner_scoped_reads_unchanged_for_real_user_id(indep_api):
    ids = indep_api[1]
    tenant, user_a = ids['tenant'], ids['user_a']

    assert [row['id'] for row in service.list_conversations(tenant, user_a)] == [ids['conv_a']]
    assert service.get_conversation(tenant, user_a, ids['conv_b']) is None
    assert service.get_conversation(tenant, user_a, ids['conv_a'])['id'] == ids['conv_a']
    with pytest.raises(service.ConversationServiceError) as err:
        service.get_message(tenant, user_a, ids['msg_b'])
    assert err.value.status == 404

    rows = service.list_daily_summaries(tenant, user_a, ids['conv_a'])
    assert rows and all(row['conversation_id'] == ids['conv_a'] for row in rows)
    page = service.daily_summaries_for_date(tenant, user_a, BUSINESS_DATE)
    assert [row['user_id'] for row in page['reports']] == [user_a]

    assert [row['id'] for row in proxy_tasks.list_tasks(tenant, user_a)] == [ids['task_a']]
    assert proxy_tasks.get_task_detail(tenant, user_a, ids['task_b']) is None
    assert account_alerts.get_config(tenant, user_a, ids['task_b']) is None

    with get_db_connection() as conn:
        cursor = conn.cursor()
        assert scheduled_sends._owned_plan(cursor, tenant, user_a, ids['plan_b'], lock=True) is None
        assert scheduled_sends._owned_plan(cursor, tenant, user_a, ids['plan_a'], lock=True) is not None
    assert [row['task_id'] for row in scheduled_sends.list_plans(tenant, user_a)] == [ids['plan_a']]
    assert all(row['user_id'] == user_a
               for row in scheduled_sends.list_executions(tenant, user_a))


def test_service_none_scope_returns_whole_tenant_only(indep_api):
    ids = indep_api[1]
    tenant, other = ids['tenant'], ids['other_tenant']

    assert {row['id'] for row in service.list_conversations(tenant, None)} == {
        ids['conv_a'], ids['conv_b'], ids['conv_c']}
    assert service.list_conversations(other, None) == []
    assert service.get_conversation(tenant, None, ids['conv_b'])['user_id'] == ids['user_b']
    assert service.get_conversation(other, None, ids['conv_b']) is None
    assert service.get_message(tenant, None, ids['msg_b'])['id'] == ids['msg_b']
    assert service.list_messages(tenant, None, ids['conv_b'])

    page = service.daily_summaries_for_date(tenant, None, BUSINESS_DATE)
    assert {row['user_id'] for row in page['reports']} == {
        ids['user_a'], ids['user_b'], ids['user_c']}
    assert service.daily_summaries_for_date(other, None, BUSINESS_DATE)['reports'] == []

    assert {row['id'] for row in proxy_tasks.list_tasks(tenant, None, include_deleted=True)} == {
        ids['task_a'], ids['task_b']}
    assert proxy_tasks.list_tasks(other, None) == []
    detail = proxy_tasks.get_task_detail(tenant, None, ids['task_b'])
    assert detail is not None and detail['user_id'] == ids['user_b']
    assert account_alerts.get_config(tenant, None, ids['task_b']) is not None
    assert account_alerts.get_config(other, None, ids['task_b']) is None

    assert {row['task_id'] for row in scheduled_sends.list_plans(tenant, None)} == {
        ids['plan_a'], ids['plan_b']}
    assert scheduled_sends.list_plans(other, None) == []
    assert {row['user_id'] for row in scheduled_sends.list_executions(tenant, None)} == {
        ids['user_a'], ids['user_b']}
    assert scheduled_sends.list_executions(other, None) == []


# ==================== owner_clause / owner_names ====================

def test_owner_clause_is_fixed_fragment_with_parameterized_value(indep_api):
    ids = indep_api[1]
    assert service.owner_clause(None) == ('', [])
    clause, values = service.owner_clause('u-1')
    assert clause == ' AND user_id=%s' and values == ['u-1']
    clause, values = service.owner_clause('u-1', alias='t.')
    assert clause == ' AND t.user_id=%s' and values == ['u-1']
    # 恶意字符串按参数处理：不进 SQL 文本，查询正常返回空集（不报错、不放大可见范围）
    hostile = "x' OR 1=1 --"
    assert service.owner_clause(hostile)[1] == [hostile]
    assert service.list_conversations(ids['tenant'], hostile) == []
    assert service.get_conversation(ids['tenant'], hostile, ids['conv_a']) is None


def test_owner_names_fallbacks_and_missing_user(indep_api):
    ids = indep_api[1]
    names = service.owner_names([ids['user_a'], ids['user_b'], ids['user_c'], 'ghost-user'])
    # 甲：有用户名 → 用户名；乙：无用户名但有手机号 → 手机号；丙：双空 → name 为 None
    assert names[ids['user_a']] == '独立-甲'
    assert names[ids['user_b']].startswith('139')
    assert names[ids['user_c']] is None
    assert 'ghost-user' not in names
    assert service.owner_names([]) == {}


# ==================== API 列表细节 ====================

def test_admin_include_deleted_sees_others_soft_deleted_task(indep_api):
    client, ids = indep_api
    _run("UPDATE bs_wecom_proxy_tasks SET status='deleted', deleted_at=NOW() WHERE id=%s",
         (ids['task_b'],))

    visible = client.get(PROXY, headers=ids['admin_headers']).json()['data']['tasks']
    assert {row['id'] for row in visible} == {ids['task_a']}
    with_deleted = client.get(f'{PROXY}?include_deleted=true',
                              headers=ids['admin_headers']).json()['data']['tasks']
    assert {row['id'] for row in with_deleted} == {ids['task_a'], ids['task_b']}
    deleted_row = next(row for row in with_deleted if row['id'] == ids['task_b'])
    assert deleted_row['status'] == 'deleted' and deleted_row['user_id'] == ids['user_b']
    assert deleted_row['owner_name'] is not None

    user_a_deleted = client.get(f'{PROXY}?include_deleted=true',
                                headers=ids['a_headers']).json()['data']['tasks']
    assert {row['id'] for row in user_a_deleted} == {ids['task_a']}


def test_admin_executions_filter_by_others_plan(indep_api):
    client, ids = indep_api
    admin = ids['admin_headers']
    rows = client.get(f'{SCHEDULED}/executions', headers=admin,
                      params={'task_id': ids['plan_b']}).json()['data']['executions']
    assert rows and all(row['task_id'] == ids['plan_b'] and row['user_id'] == ids['user_b']
                        for row in rows)
    assert all(row['owner_name'] for row in rows)
    mine = client.get(f'{SCHEDULED}/executions', headers=ids['a_headers'],
                      params={'task_id': ids['plan_b']}).json()['data']['executions']
    assert mine == []


def test_daily_reports_last_generation_stays_requester_own(indep_api):
    client, ids = indep_api
    params = {'business_date': BUSINESS_DATE.isoformat()}
    admin_page = client.get(f'{BASE}/daily-reports', headers=ids['admin_headers'],
                            params=params).json()['data']
    assert admin_page['last_generation'] is None
    assert {row['user_id'] for row in admin_page['reports']} == {
        ids['user_a'], ids['user_b'], ids['user_c']}

    runner_id = f'run-{uuid4().hex[:10]}'
    business_input = {'request_data': {'wecom_conversation_business': {
        'kind': 'daily', 'business_date': BUSINESS_DATE.isoformat()}}}
    _run('''INSERT INTO agent_runners (runner_id, tenant_id, scope_key, session_kind, session_id,
                actor_kind, actor_id, user_id, service_id, source, client_request_id, input_digest,
                input, profile_id, profile_fingerprint, checkpoint, status, record_id)
            VALUES (%s,%s,'tenant:'||%s,'web','sess-x','user',%s,%s,'wecom_conversation','chat',
                    'creq-x','d',%s::jsonb,'main','fp','{}'::jsonb,'completed','rec_'||%s)''',
         (runner_id, ids['tenant'], ids['tenant'], ids['admin'], ids['admin'],
          json.dumps(business_input), runner_id))

    admin_page = client.get(f'{BASE}/daily-reports', headers=ids['admin_headers'],
                            params=params).json()['data']
    assert admin_page['last_generation']['runner_id'] == runner_id
    # 报告列表仍是全租户；user_a 看不到管理员的执行
    user_page = client.get(f'{BASE}/daily-reports', headers=ids['a_headers'],
                           params=params).json()['data']
    assert user_page['last_generation'] is None
    assert [row['user_id'] for row in user_page['reports']] == [ids['user_a']]


def test_admin_conversations_pagination_across_users(indep_api):
    client, ids = indep_api
    # 固定 updated_at 排序：丙 > 乙 > 甲，跨属主分页顺序确定
    _run("UPDATE bs_wecom_conversations SET updated_at = NOW() + INTERVAL '2 hours' WHERE id=%s",
         (ids['conv_c'],))
    _run("UPDATE bs_wecom_conversations SET updated_at = NOW() + INTERVAL '1 hour' WHERE id=%s",
         (ids['conv_b'],))
    pages = [client.get(f'{BASE}/conversations', headers=ids['admin_headers'],
                        params={'limit': 1, 'offset': offset}).json()['data']['conversations']
             for offset in (0, 1, 2, 3)]
    assert [page[0]['id'] for page in pages[:3]] == [ids['conv_c'], ids['conv_b'], ids['conv_a']]
    assert pages[3] == []
    # 每页行都带属主标注字段（丙用户无用户名/手机号 → owner_name 为 null 是合法值）
    assert all('owner_name' in row for row in pages[0] + pages[1] + pages[2])


def test_owner_name_null_row_in_admin_views(indep_api):
    client, ids = indep_api
    admin = ids['admin_headers']
    conversations = client.get(f'{BASE}/conversations', headers=admin).json()['data']['conversations']
    by_owner = {row['user_id']: row['owner_name'] for row in conversations}
    assert by_owner[ids['user_a']] == '独立-甲'
    assert by_owner[ids['user_c']] is None
    reports = client.get(f'{BASE}/daily-reports', headers=admin,
                         params={'business_date': BUSINESS_DATE.isoformat()}).json()['data']['reports']
    report_owners = {row['user_id']: row['owner_name'] for row in reports}
    assert report_owners[ids['user_c']] is None
