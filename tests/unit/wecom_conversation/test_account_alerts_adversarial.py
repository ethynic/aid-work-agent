"""企微账号掉线推送（P77）独立对抗用例：沿真实入口验证触发口径、并发去重、
发布失败隔离与清除路径（独立测试智能体，与开发者自测 test_account_alerts.py 互补）：

- 短重试原因（NOT_LOGGED_IN / WECOM_NOT_FOUND）沿 _finish_read_failure 真实
  路径首次失败不停住、不推送，第二次失败才 halted 并推送；
- 其余掉线类原因首次失败即推送（逐原因参数化）；
- 设备闸门 checked=False 观测路径（_run_group 设备离线分支的真实入口
  _defer_recoverable_read）group_pause 落停并推送；
- 并行两个不同目标同时进入 halted（真实 _finish_read_failure 双连接并发）
  只发布一条（配置行 FOR UPDATE 去重）；
- 发布失败发生在参数采集阶段时保存点同样回滚：无事件行、无标记、目标仍落 halted；
- early=True（立即检测/设备指纹变化）不清除标记；非 early 清除后目标未恢复
  （仍 halted）的重复失败不推送，目标恢复再掉线才推送新事件（键唯一）；
- 清除与发布按租户隔离：他租户同设备同账号的标记不受影响。
"""

import asyncio
import threading
from uuid import uuid4

import pytest

from src.db.database import get_db_connection
from src.notifications.repository import WECOM_ACCOUNT_ALERT_RULE_TYPE, unprotect
from src.wecom_conversation import account_alerts, proxy_monitor, proxy_tasks

from .test_proxy_monitor import _create_started
from .test_proxy_tasks_service import ACCOUNT, USER, _locator, _register


@pytest.fixture(autouse=True)
def _require_db_and_notif_cleanup(db_ready, tenant_id):
    """掉线推送会在通知表留痕（conftest 清理清单不含通知表），逐用例清理，
    避免残留 pending 消息挤占通知 expand 批量（影响同会话后续通知用例）。"""
    yield
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''DELETE FROM notification_deliveries WHERE notification_id IN
            (SELECT notification_id FROM notification_messages WHERE tenant_id=%s)''',
                       (tenant_id,))
        for table in ('notification_messages', 'notification_targets',
                      'notification_rules', 'bs_wecom_account_alerts'):
            cursor.execute(f'DELETE FROM {table} WHERE tenant_id = %s', (tenant_id,))
        conn.commit()


def _execute(sql, params=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _insert_rule(tenant_id, rule_id, *, enabled=True, name=None,
                 event_type=WECOM_ACCOUNT_ALERT_RULE_TYPE):
    _execute('''INSERT INTO notification_rules
            (rule_id,tenant_id,event_type,name,enabled,is_system,conditions,recipient_mode)
            VALUES (%s,%s,%s,%s,%s,FALSE,'{}'::jsonb,'task_owner')
            ON CONFLICT (tenant_id,event_type,name) DO NOTHING''',
             (rule_id, tenant_id, event_type, name or ('掉线推送-' + rule_id), enabled))


def _setup(tenant_id, *, count=1):
    device = str(uuid4())
    _execute('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash)
                VALUES (%s,%s,%s,%s,%s)''', (device, tenant_id, USER, '对抗设备', device))
    tasks = []
    for index in range(count):
        locator = _locator(300 + index)
        _register(tenant_id, locator, device=device)
        tasks.append(_create_started(tenant_id, [locator], device=device))
    return device, tasks


def _messages(tenant_id):
    rows = _execute('''SELECT recipient_user_id,event_type,resource_ref,event_key,
               parameters_encrypted,occurred_at,expires_at
        FROM notification_messages WHERE tenant_id=%s ORDER BY created_at''', (tenant_id,))
    result = []
    for row in rows:
        entry = dict(row)
        entry['parameters'] = unprotect(entry.pop('parameters_encrypted'))
        result.append(entry)
    return result


def _alert_row(tenant_id):
    rows = _execute('''SELECT notification_rule_id,alerted_at,alerted_reason,user_id
        FROM bs_wecom_account_alerts WHERE tenant_id=%s''', (tenant_id,))
    return rows[0] if rows else None


def _load_items(tenant_id, device):
    items = proxy_monitor._load_work_items((tenant_id, str(device), ACCOUNT))
    assert items, '监控工作项为空'
    return items


def _fail(item, reason, scan=None):
    assert proxy_monitor._finish_read_failure(item, reason, scan) is True


def _offline_scan(item, reason, now=1000.0):
    return proxy_tasks.make_retry_scan(item['monitor_scan'] or {}, reason, now, purpose='inbound')


def _halted(item):
    row = _execute('''SELECT status FROM bs_wecom_proxy_task_sessions
        WHERE tenant_id=%s AND id=%s''', (item['tenant_id'], item['target_id']))
    return row[0]['status'] == 'halted'


def _clear(tenant_id, device, *, early=False):
    key = (tenant_id, USER, device, ACCOUNT)
    with get_db_connection() as conn:
        proxy_tasks._clear_retry_backoff_in_tx(conn.cursor(), key, early=early)
        conn.commit()


def _config_rule(tenant_id, task_id):
    rule_id = 'rule_' + uuid4().hex[:12]
    _insert_rule(tenant_id, rule_id)
    account_alerts.set_config(tenant_id, USER, task_id, rule_id)
    return rule_id


def _revive_targets(tenant_id):
    _execute('''UPDATE bs_wecom_proxy_task_sessions
        SET status='active', halted_reason=NULL, halted_at=NULL, monitor_scan=NULL
        WHERE tenant_id=%s''', (tenant_id,))


# ==================== 短重试原因：第二次失败才推送 ====================

def test_short_retry_reason_pushes_on_second_failure_only(tenant_id):
    device, tasks = _setup(tenant_id)
    _config_rule(tenant_id, tasks[0]['id'])
    items = _load_items(tenant_id, device)
    for reason in ('NOT_LOGGED_IN', 'WECOM_NOT_FOUND'):
        before = len(_messages(tenant_id))
        _fail(items[0], reason, _offline_scan(items[0], reason, 1000.0))
        assert len(_messages(tenant_id)) == before
        assert not _halted(items[0])
        fresh = _load_items(tenant_id, device)
        second = next(item for item in fresh if item['target_id'] == items[0]['target_id'])
        assert (second['monitor_scan'] or {}).get('retry_reason') == reason
        _fail(second, reason, _offline_scan(second, reason, 2000.0))
        messages = _messages(tenant_id)
        assert len(messages) == before + 1
        assert messages[-1]['parameters']['reason_code'] == reason
        assert _halted(second)
        assert _alert_row(tenant_id)['alerted_reason'] == reason
        # 账号恢复（健康清除＋目标回 active）后进入下一原因轮次
        _clear(tenant_id, device)
        assert _alert_row(tenant_id)['alerted_at'] is None
        _revive_targets(tenant_id)
        items = _load_items(tenant_id, device)
        assert len(_messages(tenant_id)) == before + 1


# ==================== 其余掉线类原因：首次失败即推送 ====================

@pytest.mark.parametrize('reason', ['IDENTITY_UNCONFIRMED', 'DEVICE_OFFLINE',
                                    'LOCAL_DEVICE_OFFLINE', 'DEVICE_UNAVAILABLE',
                                    'LOCAL_DEVICE_NOT_READY'])
def test_immediate_halt_reasons_push_on_first_failure(tenant_id, reason):
    device, tasks = _setup(tenant_id)
    rule_id = _config_rule(tenant_id, tasks[0]['id'])
    item = _load_items(tenant_id, device)[0]
    scan = _offline_scan(item, reason)
    if reason in proxy_tasks.MONITOR_ACCOUNT_PAUSE_REASONS:
        assert scan.get('group_pause') is True
    _fail(item, reason, scan)
    assert _halted(item)
    messages = _messages(tenant_id)
    assert len(messages) == 1
    parameters = messages[0]['parameters']
    assert parameters['reason_code'] == reason
    assert parameters['notify_rule_id'] == rule_id
    assert parameters['task_id'] == str(tasks[0]['id'])
    assert _alert_row(tenant_id)['alerted_at'] is not None


# ==================== 设备闸门 checked=False 观测路径 ====================

def test_device_gate_checked_false_pushes_once(tenant_id):
    """_run_group 设备闸门分支的真实入口：checked=False 且目标带持久 purpose。"""
    device, tasks = _setup(tenant_id)
    _config_rule(tenant_id, tasks[0]['id'])
    item = _load_items(tenant_id, device)[0]
    # 模拟已持久化的读取目的（真实监控轮次里 monitor_scan.purpose 非空）
    _execute('''UPDATE bs_wecom_proxy_task_sessions
        SET monitor_scan='{"purpose":"inbound"}'::jsonb WHERE tenant_id=%s AND id=%s''',
             (item['tenant_id'], item['target_id']))
    fresh = _load_items(tenant_id, device)[0]
    outcome = asyncio.run(proxy_monitor._defer_recoverable_read(
        fresh, 'inbound', 'DEVICE_OFFLINE', None, checked=False))
    assert outcome.account_failure is True
    assert _halted(fresh)
    messages = _messages(tenant_id)
    assert len(messages) == 1
    assert messages[0]['parameters']['reason_code'] == 'DEVICE_OFFLINE'
    row = _execute('''SELECT monitor_scan FROM bs_wecom_proxy_task_sessions
        WHERE tenant_id=%s AND id=%s''', (fresh['tenant_id'], fresh['target_id']))
    assert row[0]['monitor_scan']['group_pause'] is True


# ==================== 并发两个不同目标同时进入 halted ====================

def test_two_targets_concurrent_halt_publish_once(tenant_id):
    device, tasks = _setup(tenant_id, count=2)
    _config_rule(tenant_id, tasks[0]['id'])
    items = _load_items(tenant_id, device)
    assert len(items) == 2
    errors = []

    def fail_in_thread(item):
        try:
            _fail(item, 'DEVICE_OFFLINE', _offline_scan(item, 'DEVICE_OFFLINE'))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=fail_in_thread, args=(item,)) for item in items]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    assert errors == []
    assert len(_messages(tenant_id)) == 1
    assert all(_halted(item) for item in items)


# ==================== 发布失败发生在参数采集阶段 ====================

def test_parameter_collection_failure_rolls_back_cleanly(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    _config_rule(tenant_id, tasks[0]['id'])

    def boom(*args, **kwargs):
        raise RuntimeError('params boom')

    monkeypatch.setattr(account_alerts, '_alert_parameters', boom)
    item = _load_items(tenant_id, device)[0]
    _fail(item, 'DEVICE_OFFLINE', _offline_scan(item, 'DEVICE_OFFLINE'))
    assert _halted(item)
    row = _alert_row(tenant_id)
    assert row['alerted_at'] is None
    assert _messages(tenant_id) == []
    # 保存点回滚后事务仍可用：清除与再次发布正常
    _clear(tenant_id, device)
    assert _alert_row(tenant_id)['alerted_at'] is None


# ==================== 清除路径与再次推送 ====================

def test_early_paths_keep_marker_and_republish_after_recovery(tenant_id):
    device, tasks = _setup(tenant_id)
    _config_rule(tenant_id, tasks[0]['id'])
    item = _load_items(tenant_id, device)[0]
    _fail(item, 'DEVICE_OFFLINE', _offline_scan(item, 'DEVICE_OFFLINE'))
    assert len(_messages(tenant_id)) == 1
    # 「立即检测」early=True 不清除
    _clear(tenant_id, device, early=True)
    assert _alert_row(tenant_id)['alerted_at'] is not None
    # 设备指纹变化路径（monitor 包装的 early=True 全组重置）同样不清除
    proxy_monitor.clear_retry_backoff((tenant_id, USER, device, ACCOUNT),
                                      all_group=True, early=True)
    assert _alert_row(tenant_id)['alerted_at'] is not None
    # 健康证据：非 early 清除
    _clear(tenant_id, device)
    assert _alert_row(tenant_id)['alerted_at'] is None
    # 目标仍 halted（账号未恢复）时重复失败：无过渡不推送
    fresh = _load_items(tenant_id, device)[0]
    assert fresh['status'] == 'halted'
    _fail(fresh, 'DEVICE_OFFLINE', _offline_scan(fresh, 'DEVICE_OFFLINE'))
    assert len(_messages(tenant_id)) == 1
    # 目标恢复 active 后再次掉线：新事件键唯一、快照携带当前配置
    _revive_targets(tenant_id)
    new_rule = _config_rule(tenant_id, tasks[0]['id'])
    item2 = _load_items(tenant_id, device)[0]
    _fail(item2, 'DEVICE_OFFLINE', _offline_scan(item2, 'DEVICE_OFFLINE'))
    messages = _messages(tenant_id)
    assert len(messages) == 2
    assert messages[0]['event_key'] != messages[1]['event_key']
    assert messages[1]['parameters']['notify_rule_id'] == new_rule
    assert messages[1]['resource_ref'] == {'type': 'wecom_account_alert',
                                           'id': f'{device}:{ACCOUNT}'}
    assert _alert_row(tenant_id)['notification_rule_id'] == new_rule


# ==================== 清除/发布的租户隔离 ====================

def test_clear_and_publish_are_tenant_scoped(tenant_id):
    device, tasks = _setup(tenant_id)
    _config_rule(tenant_id, tasks[0]['id'])
    other_tenant = tenant_id + '-other'
    from src.notifications.authorization import NotificationError, resource_in_tx
    try:
        _execute('INSERT INTO tenants (tenant_id,credit_balance) VALUES (%s,10)', (other_tenant,))
        _execute('''INSERT INTO users (user_id,tenant_id,role,status)
            VALUES ('user-other',%s,'user','active'), ('user-colleague',%s,'user','active')''',
                 (other_tenant, other_tenant))
        # 他租户对同一设备+账号的配置行带未清除标记
        _execute('''INSERT INTO bs_wecom_account_alerts
                (tenant_id,device_id,wecom_account_id,user_id,notification_rule_id,
                 alerted_at,alerted_reason)
            VALUES (%s,%s,%s,'user-other',%s,clock_timestamp(),'DEVICE_OFFLINE')''',
                 (other_tenant, device, ACCOUNT, 'rule-x'))
        item = _load_items(tenant_id, device)[0]
        _fail(item, 'DEVICE_OFFLINE', _offline_scan(item, 'DEVICE_OFFLINE'))
        assert len(_messages(tenant_id)) == 1
        # 本租户健康清除不影响他租户标记
        _clear(tenant_id, device)
        rows = _execute('''SELECT alerted_at FROM bs_wecom_account_alerts
            WHERE tenant_id=%s''', (other_tenant,))
        assert rows[0]['alerted_at'] is not None
        # 他租户接收人不是该配置行的配置人：资源归属校验拒绝（展开阶段拦截）
        message = {'recipient_user_id': 'user-colleague', 'tenant_id': other_tenant,
                   'scope_key': 'tenant:' + other_tenant,
                   'resource_ref': {'type': 'wecom_account_alert', 'id': f'{device}:{ACCOUNT}'}}
        with get_db_connection() as conn:
            with pytest.raises(NotificationError) as exc:
                resource_in_tx(conn.cursor(), message)
        assert exc.value.code == 'NOTIFICATION_RESOURCE_UNAVAILABLE'
    finally:
        _execute('DELETE FROM bs_wecom_account_alerts WHERE tenant_id=%s', (other_tenant,))
        _execute('DELETE FROM notification_rules WHERE tenant_id=%s', (other_tenant,))
        _execute('DELETE FROM users WHERE tenant_id=%s', (other_tenant,))
        _execute('DELETE FROM tenants WHERE tenant_id=%s', (other_tenant,))


# ==================== 数据库迁移（三处同源与增量块幂等） ====================

def _extract_create_table(sql_text):
    """从 SQL 文本中截取 bs_wecom_account_alerts 的 CREATE TABLE 语句。"""
    marker = 'CREATE TABLE IF NOT EXISTS bs_wecom_account_alerts'
    start = sql_text.index(marker)
    candidates = [pos for pos in (sql_text.find(');', start),
                                  sql_text.find('\n)', start)) if pos >= 0]
    return sql_text[start:min(candidates)]


def _normalized_columns(sql_text):
    """CREATE TABLE 括号体内逐列规范化（去注释/空白/结尾逗号），用于三处比对。"""
    import re
    statement = _extract_create_table(sql_text)
    start = statement.index('(')
    body = statement[start + 1:statement.rindex(')')]
    lines = []
    for raw_line in body.splitlines():
        line = raw_line.split('--')[0].strip().rstrip(',').strip()
        if line:
            lines.append(re.sub(r'\s+', ' ', line))
    return lines


def test_account_alerts_ddl_consistent_across_three_sources():
    from pathlib import Path
    import yaml
    from src.wecom_conversation.tables import ACCOUNT_ALERTS_DDL

    root = Path(__file__).resolve().parents[3]
    init_sql = (root / 'deploy' / 'init-postgres.sql').read_text(encoding='utf-8')
    blocks = yaml.safe_load((root / 'deploy' / 'db_update.yaml').read_text(encoding='utf-8'))
    migration_blocks = [block for block in blocks
                        if isinstance(block, dict)
                        and 'bs_wecom_account_alerts' in str(block.get('statements', ''))]
    assert len(migration_blocks) == 1, 'db_update.yaml 恰好一个新表块'
    expected = _normalized_columns(ACCOUNT_ALERTS_DDL)
    assert _normalized_columns(init_sql) == expected
    assert _normalized_columns(migration_blocks[0]['statements']) == expected
    assert 'CREATE TABLE IF NOT EXISTS' in migration_blocks[0]['statements']


def test_db_update_block_applies_twice_and_serves_service(tenant_id):
    """临时库上实际执行新块（先删表模拟存量库），重复执行幂等，服务代码可读写。"""
    from pathlib import Path
    from src.db.database import _load_db_update_blocks
    from src.wecom_conversation.tables import ACCOUNT_ALERTS_DDL

    root = Path(__file__).resolve().parents[3]
    blocks = _load_db_update_blocks(root / 'deploy' / 'db_update.yaml')
    assert blocks[-1]['datetime'] == '2026-12-22 19:30:00'
    block = blocks[-1]
    assert 'bs_wecom_account_alerts' in block['statements']

    _execute('DROP TABLE IF EXISTS bs_wecom_account_alerts')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(block['statements'])
        cursor.execute(block['statements'])  # 幂等：重复执行无错
        conn.commit()
    rows = _execute('''SELECT column_name,data_type,is_nullable FROM information_schema.columns
        WHERE table_name='bs_wecom_account_alerts' ORDER BY ordinal_position''')
    assert [row['column_name'] for row in rows] == [
        'tenant_id', 'device_id', 'wecom_account_id', 'user_id',
        'notification_rule_id', 'alerted_at', 'alerted_reason',
        'created_at', 'updated_at']

    # 服务代码在新表上读写
    device, tasks = _setup(tenant_id)
    rule_id = _config_rule(tenant_id, tasks[0]['id'])
    detail = account_alerts.get_config(tenant_id, USER, tasks[0]['id'])
    assert detail['notification_rule_id'] == rule_id
    detail = account_alerts.set_config(tenant_id, USER, tasks[0]['id'], None)
    assert detail['notification_rule_id'] is None
    # DDL 常量本身也能直接执行（tables.py 初始化路径）
    _execute('DROP TABLE IF EXISTS bs_wecom_account_alerts')
    _execute(ACCOUNT_ALERTS_DDL)
