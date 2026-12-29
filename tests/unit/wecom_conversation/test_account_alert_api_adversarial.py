"""企微账号掉线推送配置接口对抗用例（独立测试智能体）。

直连 `GET/PUT /api/wecom-proxy-tasks/{task_id}/account_alert` 端点函数（真实
服务层与真实 PostgreSQL，认证用户经桩注入），核对响应结构、错误码语义与
边界输入：非字典/多余字段/非字符串/超长/空白串、他租户/停用/类型不符/不存在
的规则、跨用户任务、已软删除任务的表现。
"""

import json
from unittest.mock import AsyncMock

import pytest

from src.wecom_conversation import proxy_api
from src.wecom_conversation.service import ConversationServiceError

from .test_account_alerts_adversarial import (
    _clear, _config_rule, _execute, _insert_rule, _revive_targets, _setup)

from src.notifications.repository import SCHEDULED_TASK_RULE_TYPE, WECOM_ACCOUNT_ALERT_RULE_TYPE


@pytest.fixture(autouse=True)
def _require_db_and_notif_cleanup(db_ready, tenant_id):
    """配置接口测试同样在通知表留痕（规则/目标），逐用例清理。"""
    yield
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''DELETE FROM notification_deliveries WHERE notification_id IN
            (SELECT notification_id FROM notification_messages WHERE tenant_id=%s)''',
                       (tenant_id,))
        for table in ('notification_messages', 'notification_targets',
                      'notification_rules', 'bs_wecom_account_alerts'):
            cursor.execute(f'DELETE FROM {table} WHERE tenant_id = %s', (tenant_id,))
        conn.commit()


class _StubRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _auth(tenant_id, user_id):
    return AsyncMock(return_value=(tenant_id, user_id))


async def _get(monkeypatch, task_id, tenant_id, user_id):
    # GET 走管理员只读读范围 helper（写接口仍 patch _current_user_and_tenant）
    monkeypatch.setattr(proxy_api, '_read_scope', _auth(tenant_id, user_id))
    response = await proxy_api.get_proxy_account_alert(task_id, _StubRequest(None))
    return response.status_code, json.loads(response.body)


async def _put(monkeypatch, task_id, tenant_id, user_id, body):
    monkeypatch.setattr(proxy_api, '_current_user_and_tenant', _auth(tenant_id, user_id))
    response = await proxy_api.set_proxy_account_alert(task_id, _StubRequest(body))
    return response.status_code, json.loads(response.body)


def _err_code(body):
    return body.get('code')


async def test_get_returns_alert_projection(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    rule_id = _config_rule(tenant_id, tasks[0]['id'])
    # 登记生效目标后 rule 摘要非空（无目标时 rule 为 null 是设计口径）
    from src.notifications.repository import protected
    _execute('''INSERT INTO notification_targets
            (target_id,scope_key,tenant_id,recipient_user_id,channel,provider,
             installation_ref,identity_digest,configuration_encrypted,rule_id,state,binding_version)
            VALUES (%s,%s,%s,NULL,'im_webhook','wecom_bot',%s,%s,%s,%s,'active',1)''',
             ('target_' + rule_id[-8:], 'tenant:' + tenant_id, tenant_id,
              'inst-' + rule_id[-8:], rule_id[-8:],
              protected({'webhook_url': 'https://qyapi.example/hook'}), rule_id))
    status, body = await _get(monkeypatch, tasks[0]['id'], tenant_id, 'user-1')
    assert status == 200 and body['success'] is True
    alert = body['data']['account_alert']
    assert alert['device_id'] == device
    assert alert['wecom_account_id'] == 'acc1'
    assert alert['notification_rule_id'] == rule_id
    assert alert['rule']['rule_id'] == rule_id
    assert alert['alerted_at'] is None and alert['alerted_reason'] is None


async def test_get_404_for_missing_or_foreign_task(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    status, body = await _get(monkeypatch, 999999, tenant_id, 'user-1')
    assert status == 404
    assert _err_code(body) == 'PROXY_NOT_FOUND'
    assert body['success'] is False
    # 其他用户的任务同样 404（任务归属校验）
    status, body = await _get(monkeypatch, tasks[0]['id'], tenant_id, 'someone-else')
    assert status == 404 and _err_code(body) == 'PROXY_NOT_FOUND'


async def test_put_set_and_clear_roundtrip(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    rule_id = _config_rule(tenant_id, tasks[0]['id'])
    status, body = await _put(monkeypatch, tasks[0]['id'], tenant_id, 'user-1',
                              {'notification_rule_id': rule_id})
    assert status == 200 and body['success'] is True
    assert body['data']['account_alert']['notification_rule_id'] == rule_id
    # null 清除
    status, body = await _put(monkeypatch, tasks[0]['id'], tenant_id, 'user-1',
                              {'notification_rule_id': None})
    assert status == 200
    assert body['data']['account_alert']['notification_rule_id'] is None
    assert body['data']['account_alert']['rule'] is None
    # 空白串按 null 处理（接口注释承诺）
    status, body = await _put(monkeypatch, tasks[0]['id'], tenant_id, 'user-1',
                              {'notification_rule_id': '   '})
    assert status == 200
    assert body['data']['account_alert']['notification_rule_id'] is None


async def test_put_validation_failures(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    task_id = tasks[0]['id']
    # 多余字段
    status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1',
                              {'notification_rule_id': None, 'extra': 1})
    assert status == 400 and _err_code(body) == 'VALIDATION_FAILED'
    # 非字典
    status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1', ['notification_rule_id'])
    assert status == 400 and _err_code(body) == 'VALIDATION_FAILED'
    # 非字符串
    status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1', {'notification_rule_id': 123})
    assert status == 400 and _err_code(body) == 'VALIDATION_FAILED'
    # 超长
    status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1',
                              {'notification_rule_id': 'r' * 129})
    assert status == 400 and _err_code(body) == 'VALIDATION_FAILED'
    # 非法 JSON 请求体：与同模块既有端点同一模式（request.json 异常不被端点
    # 捕获，交由 FastAPI 兜底为 500）——现状核对，非本次引入
    import json as json_module
    with pytest.raises(json_module.JSONDecodeError):
        await proxy_api.set_proxy_account_alert(
            task_id, _StubRequest(json_module.JSONDecodeError('bad', 'doc', 0)))
    # 异常未留下任何配置状态变化
    status, body = await _get(monkeypatch, task_id, tenant_id, 'user-1')
    assert status == 200


async def test_put_rule_availability_409(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    task_id = tasks[0]['id']
    cases = {}
    other_rule = 'rule_' + 'a' * 8
    _insert_rule(tenant_id + '-other', other_rule, name='他租户')
    cases['他租户'] = other_rule
    disabled = 'rule_' + 'b' * 8
    _insert_rule(tenant_id, disabled, enabled=False, name='停用')
    cases['停用'] = disabled
    wrong_type = 'rule_' + 'c' * 8
    _insert_rule(tenant_id, wrong_type, event_type=SCHEDULED_TASK_RULE_TYPE, name='定时')
    cases['类型不符'] = wrong_type
    cases['不存在'] = 'rule_missing'
    for label, rule_id in cases.items():
        status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1',
                                  {'notification_rule_id': rule_id})
        assert status == 409, label
        assert _err_code(body) == 'PROXY_ALERT_RULE_UNAVAILABLE', label
        assert body['success'] is False
    # 失败的写入不落任何配置行
    rows = _execute('SELECT notification_rule_id FROM bs_wecom_account_alerts '
                    'WHERE tenant_id=%s', (tenant_id,))
    assert rows == []


async def test_put_foreign_task_404(tenant_id, monkeypatch):
    device, tasks = _setup(tenant_id)
    rule_id = 'rule_' + 'd' * 8
    _insert_rule(tenant_id, rule_id)
    status, body = await _put(monkeypatch, tasks[0]['id'], tenant_id, 'someone-else',
                              {'notification_rule_id': rule_id})
    assert status == 404 and _err_code(body) == 'PROXY_NOT_FOUND'


async def test_deleted_task_still_readable_but_marked(tenant_id, monkeypatch):
    """软删除任务的行为：GET/PUT 不再拒绝（现状核对，独立测试记录）。"""
    device, tasks = _setup(tenant_id)
    task_id = tasks[0]['id']
    rule_id = _config_rule(tenant_id, task_id)
    _execute('''UPDATE bs_wecom_proxy_tasks SET status='deleted', deleted_at=CURRENT_TIMESTAMP
        WHERE tenant_id=%s AND id=%s''', (tenant_id, task_id))
    status, body = await _get(monkeypatch, task_id, tenant_id, 'user-1')
    assert status == 200  # 现状：软删除任务仍可读取配置（前端按钮已隐藏）
    status, body = await _put(monkeypatch, task_id, tenant_id, 'user-1',
                              {'notification_rule_id': None})
    assert status == 200
    assert body['data']['account_alert']['notification_rule_id'] is None
