"""企微账号掉线推送（P77，wecom-conversation 设计 §9.3）。

掉线是「租户＋固定设备＋企微账号」维度的事实：同一账号下所有运行中任务
共用一次事件、一份配置（bs_wecom_account_alerts）。通知模块的导入全部延迟
到函数内（避免启动链路循环依赖）；发布失败只记日志，绝不影响目标异常状态
落库。
"""
from __future__ import annotations

from uuid import uuid4

from loguru import logger

from .service import ConversationServiceError, owner_clause


def alert_category(reason) -> str | None:
    """原因分类（「哪些原因要推送」的唯一开关，设计 §9.3）：原因登记在
    notifications.events.WECOM_ACCOUNT_OFFLINE_REASONS（掉线类）返回
    'offline'，否则 None 不推送。后续开放环境异常、权限/积分类时只扩该
    映射并注册对应事件，规则类型、配置表和投递链路不变。"""
    from src.notifications.events import WECOM_ACCOUNT_OFFLINE_REASONS

    return 'offline' if reason in WECOM_ACCOUNT_OFFLINE_REASONS else None


def on_target_halted_in_tx(db, item, reason) -> None:
    """目标由非 halted 变为 halted 且原因属于掉线类时，在同一事务发布
    wecom.account_offline 通知并写「本次掉线已推送」标记。

    - 配置行 FOR UPDATE 后再判断：并行读取设备上多个目标同时进入 halted
      时，行锁保证只有一个事务能发布（其余读到非空 alerted_at 跳过）；
    - 发布与标记写入包在保存点内，任何异常 ROLLBACK TO SAVEPOINT 后只记
      日志，不影响调用方目标异常状态的落库与提交。
    """
    if alert_category(reason) is None:
        return
    tenant_id = item['tenant_id']
    device_id = str(item['device_id'])
    account = item['wecom_account_id']
    db.execute('''SELECT * FROM bs_wecom_account_alerts
        WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s FOR UPDATE''',
        (tenant_id, device_id, account))
    row = db.fetchone()
    if row is None or row['notification_rule_id'] is None or row['alerted_at'] is not None:
        return
    db.execute('SAVEPOINT wecom_account_alert')
    try:
        _publish_alert_in_tx(db, row, tenant_id, device_id, account, item, reason)
        db.execute('''UPDATE bs_wecom_account_alerts
            SET alerted_at=clock_timestamp(), alerted_reason=%s, updated_at=clock_timestamp()
            WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s''',
            (reason, tenant_id, device_id, account))
        db.execute('RELEASE SAVEPOINT wecom_account_alert')
    except Exception as error:  # noqa: BLE001 通知失败不影响目标状态落库
        db.execute('ROLLBACK TO SAVEPOINT wecom_account_alert')
        db.execute('RELEASE SAVEPOINT wecom_account_alert')
        logger.opt(exception=True).warning(
            '后端日志：企微账号掉线推送发布失败 tenant={} device={} account={} 异常类型={}',
            tenant_id, device_id, account, type(error).__name__)


def _publish_alert_in_tx(db, row, tenant_id, device_id, account, item, reason) -> None:
    from datetime import timedelta
    from src.config.settings import settings
    from src.notifications.contracts import Subject
    from src.notifications.events import publish_in_tx

    db.execute('SELECT clock_timestamp() AS now')
    now = db.fetchone()['now']
    parameters = _alert_parameters(db, row, tenant_id, device_id, account, item, reason)
    publish_in_tx(
        db, subject=Subject(row['user_id'], tenant_id), producer='wecom-proxy-monitor',
        event_type='wecom.account_offline',
        event_key=f'account-offline:{device_id}:{account}:{uuid4().hex}',
        resource_ref={'type': 'wecom_account_alert', 'id': f'{device_id}:{account}'},
        parameters=parameters, occurred_at=now, accepted_at=now,
        expires_at=now + timedelta(seconds=settings.notifications.ttl_seconds))


def _alert_parameters(db, config_row, tenant_id, device_id, account, item, reason) -> dict:
    """事件参数采集（设计 §9.3）：设备名取 local_tool_devices.name（任务详情
    同款关联条件，缺失兜底设备 ID）；账号显示名沿用任务详情取法，缺失留空由
    渲染回落账号 ID；affected_task_titles 取同租户同设备同账号下 running 任务
    标题（按 id 排序、去重、最多 20）。"""
    db.execute('''SELECT t.title, t.self_user_id, d.name AS device_name
        FROM bs_wecom_proxy_tasks t
        LEFT JOIN local_tool_devices d ON d.id=t.device_id
          AND d.tenant_id=t.tenant_id AND d.user_id=t.user_id
        WHERE t.id=%s AND t.tenant_id=%s''', (item['task_id'], tenant_id))
    task = db.fetchone()
    # 触发任务已被并发删除的兜底：标题回落任务 ID（参数模型要求非空）
    task_title = str((task or {}).get('title') or item['task_id'])[:100]
    device_name = str((task or {}).get('device_name') or device_id)[:128]
    self_user_id = (task or {}).get('self_user_id')
    account_name = ''
    if self_user_id:
        db.execute('''SELECT m.sender_name
            FROM bs_wecom_conversations c
            JOIN bs_wecom_messages m ON m.conversation_id=c.id
              AND m.tenant_id=c.tenant_id AND m.user_id=c.user_id
            WHERE c.tenant_id=%s AND c.user_id=%s AND c.source_account_id=%s
              AND m.sender_side='self' AND m.sender_id=%s
              AND m.name_source='user_table' AND BTRIM(m.sender_name) <> ''
            ORDER BY m.sent_at DESC NULLS LAST, m.id DESC LIMIT 1''',
            (tenant_id, item['user_id'], account, self_user_id))
        named = db.fetchone()
        account_name = str((named or {}).get('sender_name') or '')[:128]
    db.execute('''SELECT title FROM bs_wecom_proxy_tasks
        WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s AND status='running'
        ORDER BY id''', (tenant_id, device_id, account))
    titles = list(dict.fromkeys(
        str(row['title'] or '').strip()[:100] for row in db.fetchall() if str(row['title'] or '').strip()))
    return {
        'task_id': str(item['task_id']),
        'task_title': task_title,
        'device_name': device_name,
        'wecom_account_id': account,
        'wecom_account_name': account_name,
        'reason_code': str(reason)[:64],
        'affected_task_titles': titles[:20],
        'notify_rule_id': str(config_row['notification_rule_id']),
    }


def clear_in_tx(cursor, tenant_id, device_id, wecom_account_id) -> None:
    """账号恢复健康（监控健康结果、手动从最新消息恢复、任务启动、配置检查
    通过等非提前重试路径）时清除「本次掉线已推送」标记；再次掉线会重新推送。"""
    cursor.execute('''UPDATE bs_wecom_account_alerts
        SET alerted_at=NULL, alerted_reason=NULL, updated_at=clock_timestamp()
        WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s
          AND alerted_at IS NOT NULL''',
        (tenant_id, str(device_id), wecom_account_id))


def rebind_in_tx(cursor, tenant_id, user_id, old_device, account, new_device) -> None:
    """换绑设备：旧设备账号组配置了推送规则且新设备账号组尚无配置行时复制过去
    （「本次掉线已推送」标记不带过去）；新设备已有配置行则不动，旧行保留。"""
    cursor.execute('''INSERT INTO bs_wecom_account_alerts
           (tenant_id, device_id, wecom_account_id, user_id, notification_rule_id)
       SELECT tenant_id, %s::uuid, wecom_account_id, user_id, notification_rule_id
         FROM bs_wecom_account_alerts
        WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s AND notification_rule_id IS NOT NULL
       ON CONFLICT (tenant_id, device_id, wecom_account_id) DO NOTHING''',
        (str(new_device), tenant_id, str(old_device), account))


def get_config(tenant_id, user_id, task_id):
    """任务固定账号的异常推送配置投影（P77 API 契约）。任务不存在或不属于
    该租户用户返回 None（API 层转 404）；rule 在规则已删除/停用/类型不符或
    没有生效目标时为 null，notification_rule_id 保留配置行原值。"""
    from src.db.database import get_db_connection

    owner, owner_values = owner_clause(user_id, alias='t.')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''SELECT t.device_id, t.wecom_account_id,
                   a.notification_rule_id, a.alerted_at, a.alerted_reason
            FROM bs_wecom_proxy_tasks t
            LEFT JOIN bs_wecom_account_alerts a ON a.tenant_id=t.tenant_id
              AND a.device_id=t.device_id AND a.wecom_account_id=t.wecom_account_id
            WHERE t.id=%s AND t.tenant_id=%s{owner}''',
            (task_id, tenant_id, *owner_values))
        row = cursor.fetchone()
        if row is None:
            return None
        return {
            'device_id': str(row['device_id']),
            'wecom_account_id': row['wecom_account_id'],
            'notification_rule_id': row['notification_rule_id'],
            'rule': (_public_rule_summary(cursor, tenant_id, row['notification_rule_id'])
                     if row['notification_rule_id'] else None),
            'alerted_at': row['alerted_at'].isoformat() if row['alerted_at'] else None,
            'alerted_reason': row['alerted_reason'],
        }


def _public_rule_summary(cursor, tenant_id, rule_id):
    """所选规则摘要（名称 + 生效外发目标脱敏摘要，走 public_target 不含凭据
    原文）；规则已删除/停用/类型不符或没有生效目标时返回 None。"""
    from src.notifications.repository import (WECOM_ACCOUNT_ALERT_RULE_TYPE,
                                              public_target)

    cursor.execute('''SELECT rule_id,name FROM notification_rules
        WHERE rule_id=%s AND tenant_id=%s AND event_type=%s AND enabled''',
        (rule_id, tenant_id, WECOM_ACCOUNT_ALERT_RULE_TYPE))
    rule = cursor.fetchone()
    if rule is None:
        return None
    cursor.execute('''SELECT * FROM notification_targets
        WHERE rule_id=%s AND state='active' ORDER BY created_at''', (rule_id,))
    targets = [public_target(row) for row in cursor.fetchall()]
    if not targets:
        return None
    return {'rule_id': rule['rule_id'], 'name': rule['name'], 'targets': targets}


def set_config(tenant_id, user_id, task_id, notification_rule_id):
    """设置或清除账号推送配置并返回最新投影。任务不存在或不属于该租户用户
    返回 None（API 层转 404）；规则不可用（不存在/他租户/停用/类型不符）抛
    PROXY_ALERT_RULE_UNAVAILABLE（409）。运行中的任务也允许修改（不属于任务
    编辑）。"""
    from src.db.database import get_db_connection
    from src.notifications.repository import (WECOM_ACCOUNT_ALERT_RULE_TYPE,
                                              rule_selectable)

    if notification_rule_id is not None and not (
            isinstance(notification_rule_id, str) and notification_rule_id.strip()):
        raise ConversationServiceError('VALIDATION_FAILED', '通知规则标识无效', 400)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT * FROM bs_wecom_proxy_tasks
            WHERE id=%s AND tenant_id=%s AND user_id=%s''', (task_id, tenant_id, user_id))
        task = cursor.fetchone()
        if task is None:
            return None
        if notification_rule_id and not rule_selectable(
                cursor, notification_rule_id, tenant_id, WECOM_ACCOUNT_ALERT_RULE_TYPE):
            raise ConversationServiceError('PROXY_ALERT_RULE_UNAVAILABLE',
                                           '所选群消息配置不可用，请重新选择', 409)
        cursor.execute('''INSERT INTO bs_wecom_account_alerts
               (tenant_id, device_id, wecom_account_id, user_id, notification_rule_id)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (tenant_id, device_id, wecom_account_id) DO UPDATE SET
               notification_rule_id=EXCLUDED.notification_rule_id,
               user_id=EXCLUDED.user_id, updated_at=clock_timestamp()''',
            (tenant_id, str(task['device_id']), task['wecom_account_id'], user_id,
             notification_rule_id))
        conn.commit()
    return get_config(tenant_id, user_id, task_id)
