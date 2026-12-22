"""企微账号掉线推送通知链路真实端到端对抗用例（独立测试智能体）。

开发者用例（test_wecom_account_offline.py）以桩游标验证展开逻辑；本文件用真实
PostgreSQL 走完整投递链路：发布（publish_in_tx，与监控同事务入口同一函数）→
repository.expand() → notification_deliveries 各渠道投递行与 route 留痕：

- 规则下每个外发目标各投一条（飞书/钉钉/企微群机器人/邮箱），消息 expanded；
- 规则停用 → route 留痕 rule_disabled、零投递；规则被删 → rule_not_found；
- 规则无生效目标 → 零投递、消息不滞留 pending；
- 接收人非配置人 → 资源归属拦截（真实游标），消息 expanded 但零投递；
- resource_in_tx 真实行存在/行归属核对（补桩用例的真实库面）。
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.db.database import get_db_connection
from src.notifications.contracts import Subject
from src.notifications.events import publish_in_tx
from src.notifications.service import notification_repository

OWNER = 'alert-owner'


@pytest.fixture(scope="session")
def notif_db_ready():
    import os
    db_url = os.getenv("DATABASE_URL", "")
    # 根 conftest 会把无显式 URL 的 DATABASE_URL 重写为禁用哨兵地址（
    # scripts/testing_db_guard.prepare_pytest_environment），因此与 wecom
    # conftest 的 db_ready 同口径：URL 检查之外再按连接失败跳过。
    if not db_url or db_url.endswith("aid_test_disabled"):
        pytest.skip("未配置 PostgreSQL DATABASE_URL（请用 dev_test.sh --isolated-db 运行）")
    from src.db.database import init_postgres_pool, get_postgres_pool
    if get_postgres_pool() is None:
        try:
            init_postgres_pool()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"无法连接 PostgreSQL: {exc}")
    yield


@pytest.fixture()
def notif_tenant(notif_db_ready):
    tenant_id = f"alert_test_{uuid.uuid4().hex[:12]}"
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('INSERT INTO tenants (tenant_id,credit_balance) VALUES (%s,10)',
                       (tenant_id,))
        cursor.execute('''INSERT INTO users (user_id,tenant_id,role,status)
            VALUES (%s,%s,'user','active')''', (OWNER, tenant_id))
        conn.commit()
    yield tenant_id
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''DELETE FROM notification_deliveries WHERE notification_id IN
            (SELECT notification_id FROM notification_messages WHERE tenant_id=%s)''',
                       (tenant_id,))
        cursor.execute('DELETE FROM notification_messages WHERE tenant_id=%s', (tenant_id,))
        cursor.execute('DELETE FROM notification_targets WHERE tenant_id=%s', (tenant_id,))
        cursor.execute('DELETE FROM notification_rules WHERE tenant_id=%s', (tenant_id,))
        cursor.execute('DELETE FROM bs_wecom_account_alerts WHERE tenant_id=%s', (tenant_id,))
        cursor.execute('DELETE FROM users WHERE tenant_id=%s', (tenant_id,))
        cursor.execute('DELETE FROM tenants WHERE tenant_id=%s', (tenant_id,))
        conn.commit()


def _execute(sql, params=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.description else None
        conn.commit()
        return result


def _repo():
    from src.config.settings import NotificationsConfig
    return notification_repository(NotificationsConfig(batch_size=10))


def _insert_alert_config(tenant_id, device, account, rule_id=None, *, owner=OWNER):
    _execute('''INSERT INTO bs_wecom_account_alerts
            (tenant_id,device_id,wecom_account_id,user_id,notification_rule_id)
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (tenant_id,device_id,wecom_account_id) DO UPDATE
            SET notification_rule_id=EXCLUDED.notification_rule_id, user_id=EXCLUDED.user_id''',
             (tenant_id, device, account, owner, rule_id))


def _insert_rule(tenant_id, rule_id, *, enabled=True,
                 event_type='wecom.account_alert', name=None):
    _execute('''INSERT INTO notification_rules
            (rule_id,tenant_id,event_type,name,enabled,is_system,conditions,recipient_mode)
            VALUES (%s,%s,%s,%s,%s,FALSE,'{}'::jsonb,'task_owner')''',
             (rule_id, tenant_id, event_type, name or ('掉线推送-' + rule_id), enabled))


def _insert_target(tenant_id, rule_id, provider, *, state='active'):
    target_id = 'target_' + uuid.uuid4().hex[:10]
    from src.notifications.repository import protected
    config = ({'email_address': 'ops@example.com'} if provider == 'smtp'
              else {'webhook_url': 'https://qyapi.example/hook/' + target_id})
    _execute('''INSERT INTO notification_targets
            (target_id,scope_key,tenant_id,recipient_user_id,channel,provider,
             installation_ref,identity_digest,configuration_encrypted,rule_id,state,binding_version)
            VALUES (%s,%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s,1)''',
             (target_id, 'tenant:' + tenant_id, tenant_id,
              'email' if provider == 'smtp' else 'im_webhook', provider,
              'inst-' + target_id, target_id, protected(config), rule_id, state))
    return target_id


def _publish(tenant_id, device, account, rule_id, *, recipient=OWNER, expired=False):
    now = datetime.now(timezone.utc)
    parameters = {'task_id': '42', 'task_title': '售前群代理',
                  'device_name': '对抗设备', 'wecom_account_id': account,
                  'wecom_account_name': '售前客服', 'reason_code': 'NOT_LOGGED_IN',
                  'affected_task_titles': ['售前群代理'], 'notify_rule_id': rule_id}
    with get_db_connection() as conn:
        ref = publish_in_tx(
            conn.cursor(), subject=Subject(recipient, tenant_id),
            producer='wecom-proxy-monitor', event_type='wecom.account_offline',
            event_key='account-offline:' + uuid.uuid4().hex,
            resource_ref={'type': 'wecom_account_alert', 'id': f'{device}:{account}'},
            parameters=parameters, occurred_at=now, accepted_at=now,
            expires_at=now - timedelta(seconds=1) if expired else now + timedelta(days=1))
        conn.commit()
    return ref


def _deliveries(tenant_id):
    return _execute('''SELECT d.target_id,d.state,d.error_class,t.provider
        FROM notification_deliveries d
        JOIN notification_messages m ON m.notification_id=d.notification_id
        JOIN notification_targets t ON t.target_id=d.target_id
        WHERE m.tenant_id=%s ORDER BY t.created_at''', (tenant_id,))


def _message_state(tenant_id):
    rows = _execute('''SELECT expansion_state,route_snapshot FROM notification_messages
        WHERE tenant_id=%s''', (tenant_id,))
    return rows[0] if rows else None


def test_rule_targets_each_get_delivery(notif_tenant):
    tenant = notif_tenant
    device, account = str(uuid.uuid4()), 'acc1'
    rule_id = 'rule_' + uuid.uuid4().hex[:10]
    _insert_rule(tenant, rule_id)
    # 邮箱渠道依赖 SMTP 配置，测试环境未配置即被渠道可用性跳过（不抛错），
    # 仅核对三个 im_webhook 目标各投一条。
    targets = [_insert_target(tenant, rule_id, provider) for provider in
               ('feishu_bot', 'dingtalk_bot', 'wecom_bot')]
    _insert_target(tenant, rule_id, 'smtp')
    _insert_alert_config(tenant, device, account, rule_id)
    _publish(tenant, device, account, rule_id)

    expanded = _repo().expand()
    assert expanded >= 1
    assert _message_state(tenant)['expansion_state'] == 'expanded'
    rows = _deliveries(tenant)
    assert [row['target_id'] for row in rows] == targets
    assert all(row['state'] == 'pending' and row['error_class'] is None for row in rows)


def test_disabled_rule_leaves_skipped_without_delivery(notif_tenant):
    tenant = notif_tenant
    device, account = str(uuid.uuid4()), 'acc1'
    rule_id = 'rule_' + uuid.uuid4().hex[:10]
    _insert_rule(tenant, rule_id, enabled=False)
    _insert_target(tenant, rule_id, 'wecom_bot')
    _insert_alert_config(tenant, device, account, rule_id)
    _publish(tenant, device, account, rule_id)

    _repo().expand()
    state = _message_state(tenant)
    assert state['expansion_state'] == 'expanded'
    assert state['route_snapshot'] == [{'rule_id': rule_id, 'skipped': 'rule_disabled'}]
    assert _deliveries(tenant) == []


def test_deleted_rule_leaves_rule_not_found(notif_tenant):
    tenant = notif_tenant
    device, account = str(uuid.uuid4()), 'acc1'
    rule_id = 'rule_' + uuid.uuid4().hex[:10]
    _insert_alert_config(tenant, device, account, rule_id)  # 规则从未创建
    _publish(tenant, device, account, rule_id)

    _repo().expand()
    state = _message_state(tenant)
    assert state['route_snapshot'] == [{'rule_id': rule_id, 'skipped': 'rule_not_found'}]
    assert _deliveries(tenant) == []


def test_rule_without_active_targets_delivers_nothing(notif_tenant):
    tenant = notif_tenant
    device, account = str(uuid.uuid4()), 'acc1'
    rule_id = 'rule_' + uuid.uuid4().hex[:10]
    _insert_rule(tenant, rule_id)
    _insert_target(tenant, rule_id, 'wecom_bot', state='revoked')
    _insert_alert_config(tenant, device, account, rule_id)
    _publish(tenant, device, account, rule_id)

    _repo().expand()
    state = _message_state(tenant)
    assert state['expansion_state'] == 'expanded'
    assert state['route_snapshot'] == []
    assert _deliveries(tenant) == []


def test_non_owner_recipient_blocked_by_resource_gate(notif_tenant):
    tenant = notif_tenant
    device, account = str(uuid.uuid4()), 'acc1'
    rule_id = 'rule_' + uuid.uuid4().hex[:10]
    _insert_rule(tenant, rule_id)
    _insert_target(tenant, rule_id, 'wecom_bot')
    _insert_alert_config(tenant, device, account, rule_id)
    _execute('''INSERT INTO users (user_id,tenant_id,role,status)
        VALUES ('other-user',%s,'user','active')''', (tenant,))
    try:
        _publish(tenant, device, account, rule_id, recipient='other-user')
        _repo().expand()
        state = _message_state(tenant)
        assert state['expansion_state'] == 'expanded'
        assert state['route_snapshot'] == []
        assert _deliveries(tenant) == []
        # 接收人是配置人时同一消息正常投递
        _execute('''UPDATE notification_messages SET expansion_state='pending',
            recipient_user_id=%s WHERE tenant_id=%s''', (OWNER, tenant))
        _repo().expand()
        assert len(_deliveries(tenant)) == 1
    finally:
        _execute('DELETE FROM users WHERE user_id=%s AND tenant_id=%s',
                 ('other-user', tenant))


def test_resource_in_tx_real_rows(notif_tenant):
    tenant = notif_tenant
    from src.notifications.authorization import NotificationError, resource_in_tx
    device, account = str(uuid.uuid4()), 'acc1'
    _insert_alert_config(tenant, device, account)

    def message_for(recipient, ref_id=None):
        return {'recipient_user_id': recipient, 'tenant_id': tenant,
                'scope_key': 'tenant:' + tenant,
                'resource_ref': {'type': 'wecom_account_alert',
                                 'id': ref_id or f'{device}:{account}'}}

    with get_db_connection() as conn:
        cursor = conn.cursor()
        resource = resource_in_tx(cursor, message_for(OWNER))
        assert resource == {'type': 'wecom_account_alert', 'id': f'{device}:{account}',
                            'device_id': device, 'wecom_account_id': account,
                            'tenant_id': tenant}
        with pytest.raises(NotificationError):
            resource_in_tx(cursor, message_for('stranger'))
        with pytest.raises(NotificationError):
            resource_in_tx(cursor, message_for(OWNER, ref_id='no-colon'))
        with pytest.raises(NotificationError):
            resource_in_tx(cursor, message_for(OWNER, ref_id=f'{uuid.uuid4()}:{account}'))
