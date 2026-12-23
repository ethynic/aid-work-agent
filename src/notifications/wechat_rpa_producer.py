"""wechat_rpa 渠道绑定告警生产者（M5，设计 §5.3）：连接器离线 / 账号掉线通知触达。

事件级消息走规则引擎（publish_event_in_tx，recipient NULL）：接收人与外发渠道由
租户通知规则决定，双闸门 = settings.notifications.tenant_events_enabled（本模块
入口拦截）+ notification_rules 匹配（expand 阶段 repository._expand_rule_event）。

发布方：src/channels/wechat_rpa/alerts.py 周期扫描（60s），仅在告警态翻转
（恢复 -> 在途）瞬间发布，event_key 含秒级时间戳保证幂等唯一。
"""

from datetime import datetime, timedelta

from loguru import logger

from .events import publish_event_in_tx
from .service import notification_repository

PRODUCER = 'wechat_rpa'

# 通知触达的告警类型（配置漂移/发送熔断只进健康页告警合并，不触达通知）
EVENT_TYPES = {
    'connector_offline': 'wechat_rpa.connector_offline',
    'account_offline': 'wechat_rpa.account_offline',
}


def publish_binding_alert(tenant_id: str, alert_type: str, bind_id: str, *,
                          account_name: str = '', account_wxid: str = '',
                          detail: str = '') -> bool:
    """发布一条绑定告警事件级消息。返回是否新落库。"""
    event_type = EVENT_TYPES.get(alert_type)
    if not event_type:
        raise ValueError(f'WECHAT_RPA_ALERT_TYPE_UNSUPPORTED: {alert_type}')
    if not tenant_id or not bind_id:
        return False
    repo = notification_repository()
    if not repo.config.tenant_events_enabled:
        return False
    now = datetime.now()
    try:
        with repo.connection_factory() as conn:
            cursor = conn.cursor()
            ref = publish_event_in_tx(
                cursor, producer=PRODUCER, event_type=event_type,
                # event_key 含秒级时间戳：每次告警态翻转到在途各一条（扫描侧已按
                # 翻转去重），避免与历史同类型告警的 event_key 冲突
                event_key=f'{alert_type}:{bind_id}:{int(now.timestamp())}',
                tenant_id=tenant_id,
                resource_ref={'type': 'wechat_rpa_binding', 'id': bind_id},
                parameters={
                    'bind_id': bind_id,
                    'account_name': (account_name or '')[:128],
                    'account_wxid': (account_wxid or '')[:128],
                    'detail': (detail or '')[:200],
                },
                occurred_at=now, accepted_at=now,
                expires_at=now + timedelta(seconds=repo.config.ttl_seconds),
                category='system', priority=1)
            conn.commit()
            if ref:
                logger.info('wechat_rpa 告警通知已发布 bind=%s type=%s tenant=%s',
                            bind_id, alert_type, tenant_id)
            return bool(ref)
    except Exception:
        # 告警通知失败不影响扫描主流程（下一轮翻转判定仍在，扫描侧日志兜底）
        logger.opt(exception=True).error(
            'wechat_rpa 告警通知发布失败 bind=%s type=%s', bind_id, alert_type)
        return False
