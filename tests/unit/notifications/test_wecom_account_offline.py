"""企微账号掉线推送通知侧单测（P77，wecom-conversation 设计 §9.3 /
notification-rule-engine 设计 §16）：

- 事件 wecom.account_offline 校验（资源类型不符被拒、参数越界被拒）；
- 中英文渲染含设备/账号/原因文案/任务标题，未知原因码回落通用 key；
- 外发文本配置 public_base_url 时附任务链接、未配置时不附且不抛错；
- 资源归属 wecom_account_alert：配置人放行、他人或他租户拒绝；
- 站内信 _inbox_link 直达代理任务详情；
- wecom.account_alert 规则类型：创建白名单、conditions 必须为空、
  recipient_mode 固定 task_owner；
- list_task_rules 按类型过滤（新类型仅返回有生效目标的规则）；
- 任务级规则快照展开：路由到规则下各目标、规则停用留痕 skipped；
- prepare_send 对该消息（接收人=配置人、规则级目标）不拦截。
"""
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from src.config.settings import NotificationsConfig
from src.notifications.authorization import NotificationError, resource_in_tx
from src.notifications.contracts import AdapterCapabilities, Subject
from src.notifications.events import (EVENTS, WECOM_ACCOUNT_OFFLINE_REASONS,
                                      WecomAccountOfflineParameters,
                                      render_inbox_text,
                                      wecom_account_alert_link,
                                      wecom_account_reason_key)
from src.notifications.im_webhook import FeishuBotAdapter
from src.notifications.repository import (
    RULE_EVENT_TYPES,
    SCHEDULED_TASK_RULE_TYPE,
    WECOM_ACCOUNT_ALERT_RULE_TYPE,
    NotificationRepository,
    protected,
    rule_selectable,
)

T1 = 't1'
DEVICE = '11111111-1111-1111-1111-111111111111'
NOW = datetime(2026, 12, 22, 12, 0)


def make_repo(registry=None):
    repo = NotificationRepository.__new__(NotificationRepository)
    repo.config = NotificationsConfig(batch_size=10)
    repo.registry = registry if registry is not None else MagicMock()
    return repo


class StubAdapter:
    channel = 'im_webhook'
    capabilities = AdapterCapabilities()

    def available(self):
        return True

    def render(self, message, target):
        return {'text': 'body'}


def account_params(**over):
    params = {'task_id': '123', 'task_title': '售前群代理',
              'device_name': '售前电脑', 'wecom_account_id': 'acc1',
              'wecom_account_name': '售前客服',
              'reason_code': 'NOT_LOGGED_IN',
              'affected_task_titles': ['售前群代理', '售后群代理'],
              'notify_rule_id': 'rule_w1'}
    params.update(over)
    return params


def account_message(**over):
    message = {'notification_id': 'notification_w1', 'notification_ref': 'w1',
               'recipient_user_id': 'u1', 'tenant_id': T1, 'scope_key': 'tenant:' + T1,
               'schema_version': 1, 'policy_key': 'accepted_before_enabled',
               'category': 'task', 'event_type': 'wecom.account_offline',
               'event_key': 'account-offline:dev:acc1:abc',
               'parameters_encrypted': protected(account_params()),
               'resource_ref': {'type': 'wecom_account_alert',
                                'id': f'{DEVICE}:acc1'},
               'template_key': 'wecom_account_offline',
               'producer': 'wecom-proxy-monitor',
               'occurred_at': NOW, 'accepted_at': NOW, 'created_at': NOW,
               'expires_at': datetime(2026, 12, 23), 'priority': 0,
               'database_now': NOW}
    message.update(over)
    return message


# ==================== 事件校验 ====================

def test_event_registered_with_dedicated_resource_type():
    definition = EVENTS.definitions['wecom.account_offline']
    assert definition.resource_type == 'wecom_account_alert'
    assert definition.template_key == 'wecom_account_offline'


def test_event_rejects_wrong_resource_type():
    with pytest.raises(ValueError) as exc:
        EVENTS.validate('wecom.account_offline', account_params(),
                        {'type': 'scheduled_task', 'id': '123'})
    assert str(exc.value) == 'NOTIFICATION_EVENT_UNSUPPORTED'


def test_event_rejects_oversized_affected_titles():
    with pytest.raises(Exception):
        WecomAccountOfflineParameters.model_validate(
            account_params(affected_task_titles=[f'任务{n}' for n in range(21)]))


def test_reason_map_covers_offline_codes_and_falls_back_generic():
    assert wecom_account_reason_key('WECOM_NOT_FOUND') == 'wecom_not_running'
    assert wecom_account_reason_key('LOCAL_DEVICE_OFFLINE') == 'device_offline'
    assert wecom_account_reason_key('LOCALDB_UNAVAILABLE') == 'generic'
    assert wecom_account_reason_key('submit_rejected:CREDIT_BLOCKED') == 'generic'
    assert 'LOCALDB_UNAVAILABLE' not in WECOM_ACCOUNT_OFFLINE_REASONS


# ==================== 渲染 ====================

def test_render_zh_contains_device_account_reason_and_tasks():
    title, body = render_inbox_text('wecom.account_offline', account_params(),
                                    locale='zh-CN')
    assert title == '企微客服已掉线'
    assert '售前电脑' in body and '售前客服' in body
    assert '企业微信未登录' in body
    assert '售前群代理' in body and '售后群代理' in body
    assert '请在绑定电脑上登录任务原来绑定的企业微信账号。' in body


def test_render_en_contains_translated_details():
    title, body = render_inbox_text('wecom.account_offline', account_params(),
                                    locale='en')
    assert title == 'WeCom service account offline'
    assert 'is signed out' in body
    assert 'Sign in to the original WeCom account on the linked computer.' in body


def test_render_unknown_reason_falls_back_generic_texts():
    _, body = render_inbox_text('wecom.account_offline',
                                account_params(reason_code='LOCALDB_UNAVAILABLE'),
                                locale='zh-CN')
    assert '出现异常' in body
    assert '请在绑定电脑上检查企业微信与 Runtime 的运行状态。' in body


def test_render_empty_account_name_falls_back_account_id():
    _, body = render_inbox_text('wecom.account_offline',
                                account_params(wecom_account_name=''),
                                locale='zh-CN')
    assert 'acc1' in body


# ==================== 外发链接 ====================

def _settings_with_base(base):
    mock = MagicMock()
    mock.app.public_base_url = base
    return mock


def test_wecom_account_alert_link_with_base_url():
    message = {'event_type': 'wecom.account_offline', 'tenant_id': T1,
               'parameters': {'task_id': '123'}}
    with patch('src.config.settings.settings', _settings_with_base('https://app.example.com')):
        link = wecom_account_alert_link(message)
    assert link == 'https://app.example.com/t/t1/wecom-agent/proxy?task=123'


def test_wecom_account_alert_link_without_base_url_is_none():
    message = {'event_type': 'wecom.account_offline', 'tenant_id': T1,
               'parameters': {'task_id': '123'}}
    with patch('src.config.settings.settings', _settings_with_base('')):
        assert wecom_account_alert_link(message) is None


def test_other_events_get_no_account_link():
    message = {'event_type': 'task.completed', 'tenant_id': T1,
               'parameters': {'task_id': '123'}}
    with patch('src.config.settings.settings', _settings_with_base('https://app.example.com')):
        assert wecom_account_alert_link(message) is None


def test_webhook_text_appends_link_when_base_url_set():
    message = account_message(parameters=account_params(), _locale='zh-CN')
    with patch('src.config.settings.settings', _settings_with_base('https://app.example.com')):
        payload = FeishuBotAdapter().render(message, {})
    assert payload['text'].startswith('【AI通知】企微客服已掉线')
    assert '查看任务：https://app.example.com/t/t1/wecom-agent/proxy?task=123' in payload['text']


def test_webhook_text_without_base_url_still_delivers_without_link():
    message = account_message(parameters=account_params(), _locale='zh-CN')
    with patch('src.config.settings.settings', _settings_with_base('')):
        payload = FeishuBotAdapter().render(message, {})
    assert '查看任务' not in payload['text']
    assert '企微客服已掉线' in payload['text']


# ==================== 资源归属 ====================

def _resource_cursor(alert_row):
    cursor = MagicMock()

    def execute_dispatch(sql, params=None):
        if 'FROM users' in sql:
            cursor.fetchone = lambda: {'user_id': 'u1', 'tenant_id': T1,
                                       'role': 'user', 'status': 'active'}
        elif "FROM tenants WHERE tenant_id=%s AND status='active'" in sql:
            cursor.fetchone = lambda: {'ok': 1}
        elif 'FROM bs_wecom_account_alerts' in sql:
            cursor.fetchone = lambda: alert_row

    cursor.execute.side_effect = execute_dispatch
    return cursor


def test_resource_in_tx_owner_passes():
    cursor = _resource_cursor({'tenant_id': T1, 'user_id': 'u1'})
    resource = resource_in_tx(cursor, account_message())
    assert resource['type'] == 'wecom_account_alert'
    assert resource['device_id'] == DEVICE
    assert resource['wecom_account_id'] == 'acc1'


def test_resource_in_tx_rejects_non_config_user():
    cursor = _resource_cursor({'tenant_id': T1, 'user_id': 'someone-else'})
    with pytest.raises(NotificationError) as exc:
        resource_in_tx(cursor, account_message())
    assert exc.value.code == 'NOTIFICATION_RESOURCE_UNAVAILABLE'


def test_resource_in_tx_rejects_missing_row():
    cursor = _resource_cursor(None)
    with pytest.raises(NotificationError) as exc:
        resource_in_tx(cursor, account_message())
    assert exc.value.code == 'NOTIFICATION_RESOURCE_UNAVAILABLE'


def test_resource_in_tx_rejects_malformed_identifier():
    cursor = _resource_cursor({'tenant_id': T1, 'user_id': 'u1'})
    message = account_message(resource_ref={'type': 'wecom_account_alert', 'id': 'no-colon'})
    with pytest.raises(NotificationError) as exc:
        resource_in_tx(cursor, message)
    assert exc.value.code == 'NOTIFICATION_RESOURCE_UNAVAILABLE'


# ==================== 站内信链接 ====================

def test_inbox_link_routes_to_proxy_task_detail():
    link = NotificationRepository._inbox_link(
        'wecom.account_offline', account_params(), Subject('u1', T1))
    assert link == '/t/t1/wecom-agent/proxy?task=123'


def test_inbox_link_without_task_id_returns_none():
    assert NotificationRepository._inbox_link(
        'wecom.account_offline', account_params(task_id=''), Subject('u1', T1)) is None


# ==================== 规则类型边界 ====================

def test_wecom_rule_type_in_create_whitelist():
    assert WECOM_ACCOUNT_ALERT_RULE_TYPE in RULE_EVENT_TYPES
    assert SCHEDULED_TASK_RULE_TYPE in RULE_EVENT_TYPES


def test_wecom_rule_conditions_must_be_empty():
    repo = make_repo()
    # create_rule 以 body.conditions or {} 调用，None 到校验层前已归一为 {}
    assert repo._validate_rule_conditions(WECOM_ACCOUNT_ALERT_RULE_TYPE, {}) == {}
    with pytest.raises(NotificationError):
        repo._validate_rule_conditions(WECOM_ACCOUNT_ALERT_RULE_TYPE,
                                       {'events': ['task.completed']})
    with pytest.raises(NotificationError):
        repo._validate_rule_conditions(WECOM_ACCOUNT_ALERT_RULE_TYPE, {'scope': 'channel'})


def test_wecom_rule_recipient_mode_fixed_task_owner():
    repo = make_repo()
    repo._validate_rule_recipient_mode(WECOM_ACCOUNT_ALERT_RULE_TYPE, 'task_owner')
    with pytest.raises(NotificationError):
        repo._validate_rule_recipient_mode(WECOM_ACCOUNT_ALERT_RULE_TYPE, 'tenant_admins')
    with pytest.raises(NotificationError):
        repo._validate_rule_recipient_mode(WECOM_ACCOUNT_ALERT_RULE_TYPE, 'kf_assignee')


def test_rule_selectable_checks_tenant_enabled_and_type():
    cursor = MagicMock()
    cursor.fetchone = lambda: {'ok': 1}
    assert rule_selectable(cursor, 'rule_w1', T1, WECOM_ACCOUNT_ALERT_RULE_TYPE)
    for call in (lambda: rule_selectable(cursor, '', T1, WECOM_ACCOUNT_ALERT_RULE_TYPE),
                 lambda: rule_selectable(cursor, 'rule_w1', None, WECOM_ACCOUNT_ALERT_RULE_TYPE)):
        assert not call()


# ==================== list_task_rules 按类型过滤 ====================

_TARGET_WITH = {'target_id': 'target_1', 'scope_key': 'tenant:' + T1, 'tenant_id': T1,
                'recipient_user_id': None, 'state': 'active', 'binding_version': 1,
                'channel': 'im_webhook', 'provider': 'wecom_bot', 'rule_id': 'rule_with',
                'installation_ref': 'x', 'enabled_since': NOW,
                'configuration_encrypted': None}


def _run_list_task_rules(rule_type):
    repo = make_repo()
    cursor = MagicMock()
    state = {'targets_pages': []}

    def execute_dispatch(sql, params=None):
        if 'FROM users' in sql:
            cursor.fetchone = lambda: {'user_id': 'u1', 'tenant_id': T1,
                                       'role': 'user', 'status': 'active'}
        elif "FROM tenants WHERE tenant_id=%s AND status='active'" in sql:
            cursor.fetchone = lambda: {'ok': 1}
        elif 'FROM notification_rules' in sql:
            cursor.fetchall = lambda: [
                {'rule_id': 'rule_with', 'name': '有目标', 'conditions': {}},
                {'rule_id': 'rule_bare', 'name': '无目标', 'conditions': {}}]
        elif 'FROM notification_targets' in sql:
            cursor.fetchall = lambda: state['targets_pages'].pop(0)

    cursor.execute.side_effect = execute_dispatch
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def factory():
        yield conn

    repo.connection_factory = factory
    # rules 查询后按 rule_with/rule_bare 顺序逐规则查目标：前者有目标，后者无
    state['targets_pages'] = [[dict(_TARGET_WITH)], []]
    return repo.list_task_rules(Subject('u1', T1), rule_type=rule_type)


def test_list_task_rules_wecom_type_only_returns_rules_with_targets():
    wecom = _run_list_task_rules(WECOM_ACCOUNT_ALERT_RULE_TYPE)
    assert [rule['rule_id'] for rule in wecom] == ['rule_with']
    assert wecom[0]['targets'][0]['provider'] == 'wecom_bot'


def test_list_task_rules_scheduled_type_keeps_targetless_rules():
    scheduled = _run_list_task_rules(SCHEDULED_TASK_RULE_TYPE)
    assert [rule['rule_id'] for rule in scheduled] == ['rule_with', 'rule_bare']


# ==================== 任务级规则快照展开 ====================

def _snapshot_cursor(rule_row, target_rows):
    cursor = MagicMock()

    def execute_dispatch(sql, params=None):
        if 'FROM notification_rules' in sql and 'WHERE rule_id=%s' in sql:
            cursor.fetchone = lambda: rule_row
        elif 'FROM notification_targets' in sql:
            cursor.fetchall = lambda: target_rows
        elif 'INSERT INTO notification_deliveries' in sql:
            cursor.fetchone = lambda: {'delivery_id': 'd1'}

    cursor.execute.side_effect = execute_dispatch
    return cursor


def test_expand_task_rule_snapshot_routes_to_rule_targets():
    registry = MagicMock()
    registry.get.return_value = StubAdapter()
    repo = make_repo(registry)
    rule_row = {'rule_id': 'rule_w1', 'name': '掉线推送', 'enabled': True,
                'conditions': {}, 'event_type': WECOM_ACCOUNT_ALERT_RULE_TYPE}
    target_rows = [
        {'target_id': 'target_1', 'scope_key': 'tenant:' + T1, 'tenant_id': T1,
         'recipient_user_id': None, 'state': 'active', 'binding_version': 1,
         'channel': 'im_webhook', 'provider': 'wecom_bot', 'rule_id': 'rule_w1',
         'installation_ref': 'x', 'enabled_since': NOW,
         'configuration_encrypted': None},
        {'target_id': 'target_2', 'scope_key': 'tenant:' + T1, 'tenant_id': T1,
         'recipient_user_id': None, 'state': 'active', 'binding_version': 1,
         'channel': 'email', 'provider': 'smtp', 'rule_id': 'rule_w1',
         'installation_ref': 'y', 'enabled_since': NOW,
         'configuration_encrypted': None}]
    route = []
    repo._expand_task_rule_snapshot(_snapshot_cursor(rule_row, target_rows),
                                    account_message(), 'rule_w1', route)
    assert [item['target_id'] for item in route] == ['target_1', 'target_2']


def test_expand_task_rule_snapshot_disabled_rule_leaves_skipped():
    registry = MagicMock()
    registry.get.return_value = StubAdapter()
    repo = make_repo(registry)
    rule_row = {'rule_id': 'rule_w1', 'name': '掉线推送', 'enabled': False,
                'conditions': {}, 'event_type': WECOM_ACCOUNT_ALERT_RULE_TYPE}
    route = []
    repo._expand_task_rule_snapshot(_snapshot_cursor(rule_row, []), account_message(),
                                    'rule_w1', route)
    assert route == [{'rule_id': 'rule_w1', 'skipped': 'rule_disabled'}]


# ==================== prepare_send 放行 ====================

def test_prepare_send_does_not_block_account_alert_message():
    """配置人接收 + 规则级租户目标：resource 归属通过、无偏好门控，投递放行。"""
    repo = make_repo()
    repo.config = NotificationsConfig()
    delivery = {'delivery_id': 'd1', 'binding_version': 1,
                'rendered_encrypted': protected({'text': 'body'})}
    target = {'target_id': 'target_1', 'scope_key': 'tenant:' + T1, 'tenant_id': T1,
              'recipient_user_id': None, 'state': 'active', 'binding_version': 1,
              'channel': 'im_webhook', 'provider': 'wecom_bot', 'rule_id': 'rule_w1',
              'installation_ref': 'x', 'enabled_since': NOW,
              'configuration_encrypted': protected({'webhook_url': 'https://qyapi.example/hook'})}
    cursor = MagicMock()

    def execute_dispatch(sql, params=None):
        if 'FROM notification_deliveries WHERE delivery_id' in sql:
            cursor.fetchone = lambda: delivery
        elif 'FROM notification_messages' in sql:
            cursor.fetchone = lambda: account_message()
        elif 'FROM notification_targets WHERE target_id' in sql:
            cursor.fetchone = lambda: target
        elif 'FROM users' in sql:
            cursor.fetchone = lambda: {'user_id': 'u1', 'tenant_id': T1,
                                       'role': 'user', 'status': 'active'}
        elif "FROM tenants WHERE tenant_id=%s AND status='active'" in sql:
            cursor.fetchone = lambda: {'ok': 1}
        elif 'FROM bs_wecom_account_alerts' in sql:
            cursor.fetchone = lambda: {'tenant_id': T1, 'user_id': 'u1'}
        elif 'FROM notification_preferences' in sql:
            cursor.fetchone = lambda: None

    cursor.execute.side_effect = execute_dispatch
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def factory():
        yield conn

    repo.connection_factory = factory
    claim = {'delivery_id': 'd1', 'owner': 'w1', 'claim_version': 1,
             'notification_id': 'notification_w1', 'target_id': 'target_1'}
    prepared = repo.prepare_send(claim)
    assert prepared is not None
    adapter, configuration, payload, ttl = prepared
    assert configuration == {'webhook_url': 'https://qyapi.example/hook'}
    assert payload == {'text': 'body'}
    assert ttl >= 1


class TestWechatRpaInboxWhitelist:
    """wechat_rpa 断联通知进收件箱（2026-12-24 真机测试补：M5 漏加白名单，
    通知落库但铃铛不显示）。"""

    def test_wechat_rpa_binding_alert_in_inbox_whitelist(self):
        # 2026-12-24 合并单事件：三类告警共用 wechat_rpa.binding_alert，租户只配一条规则
        from src.notifications.repository import NotificationRepository
        assert 'wechat_rpa.binding_alert' in NotificationRepository.INBOX_EVENT_TYPES
        # 旧三事件类型不再注册（合并后遗留规则不触达新告警）
        from src.notifications.events import EVENTS
        for legacy in ('wechat_rpa.connector_offline', 'wechat_rpa.account_offline',
                       'wechat_rpa.config_drift'):
            assert legacy not in EVENTS.definitions

    def test_inbox_link_channels_page_with_binding_deeplink(self):
        from unittest.mock import MagicMock
        from src.notifications.repository import NotificationRepository
        subject = MagicMock(tenant_id='t1')
        link = NotificationRepository._inbox_link(
            'wechat_rpa.binding_alert', {'bind_id': 'bind_1'}, subject, notification_ref='n1')
        assert link == '/t/t1/channels?binding=bind_1'
        # 缺 bind_id（异常形态）不带深链参数
        link = NotificationRepository._inbox_link(
            'wechat_rpa.binding_alert', {}, subject, notification_ref='n1')
        assert link == '/t/t1/channels'
        # 无租户（异常形态）不拼假地址
        subject_none = MagicMock(tenant_id=None)
        assert NotificationRepository._inbox_link(
            'wechat_rpa.binding_alert', {}, subject_none, notification_ref='n1') is None
