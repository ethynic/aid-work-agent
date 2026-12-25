"""wechat_rpa 渠道绑定告警生产者（M5，设计 §5.3）：连接器离线 / 账号掉线 /
登录账号不符通知触达。

三类告警合并为单事件 wechat_rpa.binding_alert（2026-12-24 用户裁决：租户只配
一条「微信渠道异常」规则，文案按 alert_type 区分）。事件级消息走规则引擎
（publish_event_in_tx，recipient NULL）：接收人与外发渠道由租户通知规则决定，
双闸门 = settings.notifications.tenant_events_enabled（本模块入口拦截）+
notification_rules 匹配（expand 阶段 repository._expand_rule_event）。

发布方：src/channels/wechat_rpa/alerts.py 周期扫描（60s），仅在告警态翻转
（恢复 -> 在途）瞬间发布，event_key 含告警类型与秒级时间戳保证幂等唯一。
"""

from datetime import datetime, timedelta

from loguru import logger

from .events import publish_event_in_tx
from .service import notification_repository

PRODUCER = 'wechat_rpa'

# 通知触达的告警类型（发送熔断只进健康页告警合并，不触达通知）
EVENT_TYPES = {
    'connector_offline': 'wechat_rpa.binding_alert',
    'account_offline': 'wechat_rpa.binding_alert',
    # 登录账号与接管账号配置不符（2026-12-24 用户裁决按断联通知触达）
    'config_drift': 'wechat_rpa.binding_alert',
}

# 断联通知扫码直链票据 TTL：须覆盖「通知发出 → 客户点开」间隔（IM 通知可能
# 积压数分钟后才看）；二维码本体随心跳持续刷新（Redis TTL 180s），票据过期
# 或二维码过期时直链返回 404，通知文本已说明恢复途径
LOGIN_QR_TICKET_TTL_SECONDS = 3600


def _login_qr_url(tenant_id: str, bind_id: str) -> str:
    """掉线期登录二维码直链（account_offline 专用，2026-12-24）。

    连接器跑在我方服务器容器，登录二维码只有 selkies 网页可见，客户不便
    打开——掉线期间连接器心跳持续上报重渲二维码（wrc_qr:{bind_id}），通知
    附票据直链让客户点开即扫码。仅配置了 app.public_base_url 且 Redis 中
    二维码在途时生成；其余情况返回空串不附链接（不影响通知投递）。
    票据绑定路径+租户+tenant_admin 角色、不含个人 user_id（事件级通知可能
    触达多名管理员）；二维码属短期登录材料且 180s 过期，1h 票据窗口风险可接受。
    """
    from src.core.cache_utils import CacheKeys, get_cached
    from src.core.download_ticket import issue_download_ticket
    from src.config.settings import settings

    cached = get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, bind_id)
    if not (isinstance(cached, dict) and cached.get('png_b64')):
        return ''
    base = (getattr(settings.app, 'public_base_url', '') or '').strip().rstrip('/')
    if not base:
        return ''
    path = f'/api/saas/channels/wechat-rpa/{bind_id}/login-qr'
    ticket = issue_download_ticket(path, tenant_id, '', 'tenant_admin',
                                   ttl_seconds=LOGIN_QR_TICKET_TTL_SECONDS)
    return f'{base}{path}?ticket={ticket}'


def publish_binding_alert(tenant_id: str, alert_type: str, bind_id: str, *,
                          account_name: str = '', account_wxid: str = '',
                          detail: str = '', expected_account_name: str = '') -> bool:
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
    # 掉线通知附扫码直链（仅 account_offline；连接器离线时二维码无法刷新不附）
    qr_url = ''
    if alert_type == 'account_offline':
        try:
            qr_url = _login_qr_url(tenant_id, bind_id)
        except Exception:
            logger.opt(exception=True).error(
                'wechat_rpa 掉线通知二维码直链生成失败 bind=%s', bind_id)
            qr_url = ''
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
                    'alert_type': alert_type[:32],
                    'account_name': (account_name or '')[:128],
                    'account_wxid': (account_wxid or '')[:128],
                    'detail': (detail or '')[:200],
                    'qr_url': qr_url[:500],
                    'expected_account_name': (expected_account_name or '')[:128],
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


def publish_daily_summary(tenant_id: str, summary_date: str, *,
                          generated: int, failed: int, digest: str = '') -> bool:
    """发布每日总结完成通知（简版每日总结，2026-12-25）。每租户每日一条，
    event_key 含业务日期保证幂等（整轮重跑覆盖同 key，不重复投递）。"""
    event_type = 'wechat_rpa.daily_summary'
    if not tenant_id:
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
                event_key=f'daily_summary:{tenant_id}:{summary_date}',
                tenant_id=tenant_id,
                resource_ref={'type': 'wechat_rpa_daily_summary', 'id': summary_date},
                parameters={
                    'summary_date': summary_date,
                    'generated': int(generated),
                    'failed': int(failed),
                    'digest': (digest or '')[:1600],
                },
                occurred_at=now, accepted_at=now,
                expires_at=now + timedelta(seconds=repo.config.ttl_seconds),
                category='system', priority=1)
            conn.commit()
            if ref:
                logger.info('wechat_rpa 每日总结通知已发布 tenant=%s date=%s '
                            'generated=%s failed=%s', tenant_id, summary_date,
                            generated, failed)
            return bool(ref)
    except Exception:
        # 通知失败不影响总结主流程（结果已落 bs_wechat_rpa_daily_summaries）
        logger.opt(exception=True).error(
            'wechat_rpa 每日总结通知发布失败 tenant=%s date=%s',
            tenant_id, summary_date)
        return False
