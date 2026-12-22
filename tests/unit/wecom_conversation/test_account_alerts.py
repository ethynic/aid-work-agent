"""企微账号掉线推送（P77，设计 §9.3）真实 SQL 测试（隔离库）：

- alert_category 开关：掉线类原因推送、非掉线类（本地库/提交拒绝/游标）不推送；
- 未配置账号不发布；已配置账号首次进入 halted 发布一条（事件/接收人/参数），
  同账号其他目标与已 halted 目标再次失败不重复；
- 发布抛异常时 _finish_read_failure 不外抛，目标仍落 halted，标记保持空；
- _clear_retry_backoff_in_tx 的 early=True 不清除、early=False 清除，
  清除后再次掉线产生新的一条；
- 两个数据库会话并发对同一账号触发只产生一条消息；
- 配置读写与规则校验（他租户/停用/类型不符被拒，rule 摘要与清除语义）。
"""

import json
import threading
import time
from uuid import uuid4

import pytest


@pytest.fixture(autouse=True)
def _require_db(db_ready):
    yield


from src.db.database import get_db_connection
from src.notifications.repository import (
    SCHEDULED_TASK_RULE_TYPE,
    WECOM_ACCOUNT_ALERT_RULE_TYPE,
    unprotect,
)
from src.wecom_conversation import account_alerts, proxy_monitor, proxy_tasks
from src.wecom_conversation.service import ConversationServiceError

from .test_proxy_monitor import _create_started
from .test_proxy_tasks_service import ACCOUNT, USER, _locator, _register


def _execute(sql, params=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _rule_id():
    """notification_rules 主键 rule_id 全局唯一，逐用例生成。"""
    return 'rule_' + uuid4().hex[:12]


def _insert_rule(tenant_id, rule_id, *, enabled=True,
                 event_type=WECOM_ACCOUNT_ALERT_RULE_TYPE, name='掉线推送'):
    _execute('''INSERT INTO notification_rules
            (rule_id,tenant_id,event_type,name,enabled,is_system,conditions,recipient_mode)
            VALUES (%s,%s,%s,%s,%s,FALSE,'{}'::jsonb,'task_owner')
            ON CONFLICT (tenant_id,event_type,name) DO NOTHING''',
             (rule_id, tenant_id, event_type, name, enabled))


def _insert_rule_target(tenant_id, rule_id, target_id):
    from src.notifications.repository import protected

    _execute('''INSERT INTO notification_targets
            (target_id,scope_key,tenant_id,recipient_user_id,channel,provider,
             installation_ref,identity_digest,configuration_encrypted,rule_id)
            VALUES (%s,%s,%s,NULL,'im_webhook','wecom_bot',%s,%s,%s,%s)''',
             (target_id, 'tenant:' + tenant_id, tenant_id, 'inst-' + target_id,
              target_id,
              protected({'webhook_url': 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abcdef1234ab12'}),
              rule_id))


def _setup_device(tenant_id, device):
    _execute('''INSERT INTO local_tool_devices (id,tenant_id,user_id,name,token_hash)
                VALUES (%s,%s,%s,%s,%s)''', (device, tenant_id, USER, '售前电脑', device))


def _messages(tenant_id):
    rows = _execute('''SELECT recipient_user_id,event_type,resource_ref,parameters_encrypted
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


def _load_items(tenant_id, device, account=ACCOUNT):
    items = proxy_monitor._load_work_items((tenant_id, str(device), account))
    assert items, '监控工作项为空'
    return items


def _fail(item, reason, scan=None):
    assert proxy_monitor._finish_read_failure(item, reason, scan) is True


def _halted(item):
    row = _execute('''SELECT status FROM bs_wecom_proxy_task_sessions
        WHERE tenant_id=%s AND id=%s''', (item['tenant_id'], item['target_id']))
    return row[0]['status'] == 'halted'


# ==================== 分类开关与未配置 ====================

def test_alert_category_only_offline_reasons_publish(tenant_id):
    assert account_alerts.alert_category('DEVICE_OFFLINE') == 'offline'
    assert account_alerts.alert_category('IDENTITY_UNCONFIRMED') == 'offline'
    for reason in ('LOCALDB_UNAVAILABLE', 'submit_rejected:CREDIT_BLOCKED', 'CURSOR_STALE'):
        assert account_alerts.alert_category(reason) is None


def test_unconfigured_account_and_non_offline_reasons_do_not_publish(tenant_id):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator1, locator2 = _locator(1), _locator(2)
    _register(tenant_id, locator1, device=device)
    _register(tenant_id, locator2, device=device)
    task = _create_started(tenant_id, [locator1], device=device)
    other = _create_started(tenant_id, [locator2], device=device)
    items = _load_items(tenant_id, device)
    # 未配置账号：设备离线进入 halted 也不发布
    _fail(items[0], 'DEVICE_OFFLINE')
    assert _messages(tenant_id) == []
    assert _alert_row(tenant_id) is None
    # 已配置账号但非掉线类原因：本地库原因首次失败即 halted，但不发布
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    account_alerts.set_config(tenant_id, USER, other['id'], rule_w1)
    fresh = _load_items(tenant_id, device)
    active = [item for item in fresh if item['status'] == 'active']
    assert active
    _fail(active[0], 'LOCALDB_UNAVAILABLE')
    # 类别开关直测：提交拒绝与游标类不进入发布
    item2 = next(item for item in fresh if item['task_id'] == other['id'])
    with get_db_connection() as conn:
        for reason in ('submit_rejected:CREDIT_BLOCKED', 'CURSOR_STALE'):
            account_alerts.on_target_halted_in_tx(conn.cursor(), item2, reason)
        conn.commit()
    assert _messages(tenant_id) == []
    assert _alert_row(tenant_id)['alerted_at'] is None
    assert task['id'] == items[0]['task_id']


# ==================== 首次进入 halted 发布一次 ====================

def test_configured_account_publishes_once_per_episode(tenant_id):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator1, locator2 = _locator(1), _locator(2)
    _register(tenant_id, locator1, device=device)
    _register(tenant_id, locator2, device=device)
    task1 = _create_started(tenant_id, [locator1], device=device)
    task2 = _create_started(tenant_id, [locator2], device=device)
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    account_alerts.set_config(tenant_id, USER, task1['id'], rule_w1)
    assert _alert_row(tenant_id)['alerted_at'] is None

    items = _load_items(tenant_id, device)
    # 未登录短重试口径：首次失败不暂停、不推送，只记录重试原因
    _fail(items[0], 'NOT_LOGGED_IN', {'purpose': 'inbound', 'retry_at': 1,
                                      'retry_reason': 'NOT_LOGGED_IN'})
    assert _messages(tenant_id) == []
    assert not _halted(items[0])
    # 第二次连续失败进入 halted → 发布
    reloaded = _load_items(tenant_id, device)
    second = next(item for item in reloaded if item['target_id'] == items[0]['target_id'])
    assert (second['monitor_scan'] or {}).get('retry_reason') == 'NOT_LOGGED_IN'
    _fail(second, 'NOT_LOGGED_IN', {'purpose': 'inbound', 'retry_at': 2,
                                    'retry_reason': 'NOT_LOGGED_IN'})
    messages = _messages(tenant_id)
    assert len(messages) == 1
    message = messages[0]
    assert message['event_type'] == 'wecom.account_offline'
    assert message['recipient_user_id'] == USER
    assert message['resource_ref'] == {'type': 'wecom_account_alert',
                                       'id': f'{device}:{ACCOUNT}'}
    assert message['parameters']['notify_rule_id'] == rule_w1
    assert message['parameters']['reason_code'] == 'NOT_LOGGED_IN'
    assert message['parameters']['wecom_account_id'] == ACCOUNT
    assert '售前群代理' in message['parameters']['affected_task_titles']
    assert _alert_row(tenant_id)['alerted_at'] is not None
    assert _halted(items[0])

    # 同账号另一目标随后进入 halted：不重复发布
    _fail(items[1], 'DEVICE_OFFLINE')
    assert len(_messages(tenant_id)) == 1

    # 已 halted 的目标再次失败：不发布
    reloaded = _load_items(tenant_id, device)
    halted_items = [item for item in reloaded if item['status'] == 'halted']
    assert halted_items
    _fail(halted_items[0], 'NOT_LOGGED_IN', {'purpose': 'inbound', 'retry_at': 2,
                                             'retry_reason': 'NOT_LOGGED_IN'})
    assert len(_messages(tenant_id)) == 1
    assert task1['id'] and task2['id']


# ==================== 发布失败不影响目标落库 ====================

def test_publish_failure_keeps_target_halted_without_marker(tenant_id, monkeypatch):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator = _locator(3)
    _register(tenant_id, locator, device=device)
    task = _create_started(tenant_id, [locator], device=device)
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    account_alerts.set_config(tenant_id, USER, task['id'], rule_w1)

    def boom(*args, **kwargs):
        raise RuntimeError('publish boom')

    monkeypatch.setattr('src.notifications.events.publish_in_tx', boom)
    item = _load_items(tenant_id, device)[0]
    _fail(item, 'DEVICE_OFFLINE')  # 不向外抛
    assert _halted(item)
    row = _alert_row(tenant_id)
    assert row['alerted_at'] is None
    assert _messages(tenant_id) == []


# ==================== 清除标记与再次推送 ====================

def test_clear_marker_only_on_non_early_reset_and_republish(tenant_id):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator = _locator(4)
    _register(tenant_id, locator, device=device)
    task = _create_started(tenant_id, [locator], device=device)
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    account_alerts.set_config(tenant_id, USER, task['id'], rule_w1)

    item = _load_items(tenant_id, device)[0]
    _fail(item, 'DEVICE_OFFLINE')
    assert len(_messages(tenant_id)) == 1
    key = (tenant_id, USER, device, ACCOUNT)
    with get_db_connection() as conn:
        # 「立即检测」early=True：不清除
        proxy_tasks._clear_retry_backoff_in_tx(conn.cursor(), key, early=True)
        conn.commit()
    assert _alert_row(tenant_id)['alerted_at'] is not None
    with get_db_connection() as conn:
        # 非提前路径（健康证据）：清除
        proxy_tasks._clear_retry_backoff_in_tx(conn.cursor(), key)
        conn.commit()
    assert _alert_row(tenant_id)['alerted_at'] is None

    # 目标恢复 active 后再次掉线 → 新的一条
    _execute('''UPDATE bs_wecom_proxy_task_sessions
        SET status='active', halted_reason=NULL, halted_at=NULL, monitor_scan=NULL
        WHERE tenant_id=%s AND task_id=%s''', (tenant_id, task['id']))
    item = _load_items(tenant_id, device)[0]
    _fail(item, 'DEVICE_OFFLINE')
    assert len(_messages(tenant_id)) == 2
    assert _alert_row(tenant_id)['alerted_reason'] == 'DEVICE_OFFLINE'


# ==================== 并发去重 ====================

def test_concurrent_halts_publish_single_message(tenant_id):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator = _locator(5)
    _register(tenant_id, locator, device=device)
    task = _create_started(tenant_id, [locator], device=device)
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    account_alerts.set_config(tenant_id, USER, task['id'], rule_w1)
    item = _load_items(tenant_id, device)[0]
    second = {'done': False}

    def second_session():
        with get_db_connection() as conn:
            account_alerts.on_target_halted_in_tx(conn.cursor(), item, 'DEVICE_OFFLINE')
            conn.commit()
        second['done'] = True

    with get_db_connection() as conn:
        db = conn.cursor()
        account_alerts.on_target_halted_in_tx(db, item, 'DEVICE_OFFLINE')
        thread = threading.Thread(target=second_session)
        thread.start()
        time.sleep(0.5)
        assert not second['done']  # 第二个会话阻塞在配置行锁上
        conn.commit()  # 释放锁后第二会话读到已推送标记并直接返回
        thread.join(30)
    assert second['done']
    assert len(_messages(tenant_id)) == 1


# ==================== 配置读写与规则校验 ====================

def test_set_and_get_config_with_rule_validation(tenant_id):
    device = str(uuid4())
    _setup_device(tenant_id, device)
    locator = _locator(6)
    _register(tenant_id, locator, device=device)
    task = proxy_tasks.create_task(
        tenant_id, USER, device_id=device, account=ACCOUNT, self_user_id=ACCOUNT,
        title='售前群代理', agent_id='agent-a', instruction='有客户提问时回答',
        sessions=[locator])
    detail = account_alerts.get_config(tenant_id, USER, task['id'])
    assert detail == {'device_id': device, 'wecom_account_id': ACCOUNT,
                      'notification_rule_id': None, 'rule': None,
                      'alerted_at': None, 'alerted_reason': None}

    other_tenant = tenant_id + '-other'
    _insert_rule(other_tenant, _rule_id(), name='他租户规则')
    with pytest.raises(ConversationServiceError) as exc:
        account_alerts.set_config(tenant_id, USER, task['id'], _rule_id())
    assert exc.value.code == 'PROXY_ALERT_RULE_UNAVAILABLE'

    disabled = _rule_id()
    _insert_rule(tenant_id, disabled, enabled=False, name='停用规则')
    with pytest.raises(ConversationServiceError) as exc:
        account_alerts.set_config(tenant_id, USER, task['id'], disabled)
    assert exc.value.code == 'PROXY_ALERT_RULE_UNAVAILABLE'

    scheduled = _rule_id()
    _insert_rule(tenant_id, scheduled, event_type=SCHEDULED_TASK_RULE_TYPE,
                 name='定时任务规则')
    with pytest.raises(ConversationServiceError) as exc:
        account_alerts.set_config(tenant_id, USER, task['id'], scheduled)
    assert exc.value.code == 'PROXY_ALERT_RULE_UNAVAILABLE'

    # 规则暂无生效目标：写入成功，rule 摘要为 null
    rule_w1 = _rule_id()
    _insert_rule(tenant_id, rule_w1)
    detail = account_alerts.set_config(tenant_id, USER, task['id'], rule_w1)
    assert detail['notification_rule_id'] == rule_w1
    assert detail['rule'] is None
    row = _alert_row(tenant_id)
    assert row['notification_rule_id'] == rule_w1 and row['user_id'] == USER

    # 登记生效目标后 rule 摘要返回脱敏目标（不含 webhook 原文）
    _insert_rule_target(tenant_id, rule_w1, 'target_' + uuid4().hex[:8])
    detail = account_alerts.get_config(tenant_id, USER, task['id'])
    assert detail['rule']['rule_id'] == rule_w1
    assert detail['rule']['targets'][0]['provider'] == 'wecom_bot'
    assert 'abcdef1234ab12' not in json.dumps(detail['rule'], default=str)

    # 清除（null）：规则引用置空
    detail = account_alerts.set_config(tenant_id, USER, task['id'], None)
    assert detail['notification_rule_id'] is None and detail['rule'] is None

    # 任务不存在/他用户：返回 None（API 层转 404）
    assert account_alerts.get_config(tenant_id, USER, 999999) is None
    assert account_alerts.set_config(tenant_id, USER, 999999, rule_w1) is None
    assert account_alerts.get_config(tenant_id, 'someone-else', task['id']) is None
    _execute('DELETE FROM notification_rules WHERE tenant_id=%s', (other_tenant,))
