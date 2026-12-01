"""DB 语言链解析（无 HTTP 上下文场景：渠道消息、通知渲染、Runner 任务、greeting）。

设计见 docs/system/design-i18n-multilanguage-support.md §3.2 双作用域语言链：

- 作用域 A（UI 固定文案，通知/邮件模板）：users.locale > tenants.default_locale > zh-CN
- 作用域 B（对话服务固定文案，渠道消息/greeting 兜底）：
  users.locale > agent 默认(tenant_agent_instances.default_locale) > tenants.default_locale > zh-CN
- agent 默认链（不含用户偏好，LLM 回复兜底语言）：
  tenant_agent_instances.default_locale > tenants.default_locale > zh-CN

HTTP 链路不走本模块（LanguageMiddleware 已把 X-Language 写入 ContextVar，
src/core/i18n.get_locale() 读取）。所有查询 fail-open：DB 异常回落 zh-CN 并告警，
不抛异常（语言解析失败不应阻塞业务）。

注意：查询轻量（点查 + 主键/租户索引），通知/渠道为低频路径，不做进程内缓存，
保证偏好修改即时生效（与授权撤销立即生效同语义）。
"""

from typing import Optional

from loguru import logger


def _tenant_default_locale(tenant_id: Optional[str]) -> Optional[str]:
    """读 tenants.default_locale；tenant_id 为空或行不存在返回 None"""
    if not tenant_id:
        return None
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT default_locale FROM tenants WHERE tenant_id = %s", (tenant_id,)
        )
        row = cursor.fetchone()
        return (row.get("default_locale") if row else None) or None


def _user_pref_locale(user_id: Optional[str]) -> Optional[str]:
    """读 users.locale；user_id 为空或行不存在返回 None"""
    if not user_id:
        return None
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT locale FROM users WHERE user_id = %s", (user_id,))
        row = cursor.fetchone()
        return (row.get("locale") if row else None) or None


def _agent_default_locale(tenant_id: Optional[str], agent_id: Optional[str]) -> Optional[str]:
    """读 tenant_agent_instances.default_locale（实例行覆盖项）；无实例行返回 None"""
    if not tenant_id or not agent_id:
        return None
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT default_locale FROM tenant_agent_instances "
            "WHERE tenant_id = %s AND agent_id = %s",
            (tenant_id, agent_id),
        )
        row = cursor.fetchone()
        return (row.get("default_locale") if row else None) or None


def resolve_user_locale(user_id: Optional[str], tenant_id: Optional[str]) -> str:
    """作用域 A 链（通知/邮件/固定文案的渲染语言）：
    users.locale > tenants.default_locale > zh-CN"""
    from src.core.i18n import DEFAULT_LOCALE, normalize_locale

    try:
        candidates = (_user_pref_locale(user_id), _tenant_default_locale(tenant_id))
    except Exception as e:
        logger.opt(exception=True).warning(f"语言链解析失败（回落 zh-CN）: {e}")
        return DEFAULT_LOCALE
    for value in candidates:
        normalized = normalize_locale(value)
        if normalized:
            return normalized
    return DEFAULT_LOCALE


def resolve_agent_locale(
    user_id: Optional[str], tenant_id: Optional[str], agent_id: Optional[str]
) -> str:
    """作用域 B 链（渠道消息固定文案、greeting 的渲染语言）：
    users.locale > agent 默认 > tenants.default_locale > zh-CN"""
    from src.core.i18n import DEFAULT_LOCALE, normalize_locale

    try:
        candidates = (
            _user_pref_locale(user_id),
            _agent_default_locale(tenant_id, agent_id),
            _tenant_default_locale(tenant_id),
        )
    except Exception as e:
        logger.opt(exception=True).warning(f"语言链解析失败（回落 zh-CN）: {e}")
        return DEFAULT_LOCALE
    for value in candidates:
        normalized = normalize_locale(value)
        if normalized:
            return normalized
    return DEFAULT_LOCALE


def resolve_tenant_locale(tenant_id: Optional[str]) -> str:
    """租户级链（异常兜底路径，users/instance 上下文不可靠时用）：
    tenants.default_locale > zh-CN"""
    from src.core.i18n import DEFAULT_LOCALE, normalize_locale

    try:
        normalized = normalize_locale(_tenant_default_locale(tenant_id))
    except Exception as e:
        logger.opt(exception=True).warning(f"语言链解析失败（回落 zh-CN）: {e}")
        return DEFAULT_LOCALE
    return normalized or DEFAULT_LOCALE


def resolve_agent_default_locale(
    tenant_id: Optional[str], agent_id: Optional[str]
) -> str:
    """agent 默认链（LLM 回复兜底语言，不含用户偏好）：
    tenant_agent_instances.default_locale > tenants.default_locale > zh-CN"""
    from src.core.i18n import DEFAULT_LOCALE, normalize_locale

    try:
        candidates = (
            _agent_default_locale(tenant_id, agent_id),
            _tenant_default_locale(tenant_id),
        )
    except Exception as e:
        logger.opt(exception=True).warning(f"语言链解析失败（回落 zh-CN）: {e}")
        return DEFAULT_LOCALE
    for value in candidates:
        normalized = normalize_locale(value)
        if normalized:
            return normalized
    return DEFAULT_LOCALE


def locale_display_name(locale: Optional[str]) -> str:
    """语言的人类可读名（写进提示词语言规则用）"""
    from src.core.i18n import normalize_locale

    return {"zh-CN": "简体中文", "en": "English"}.get(
        normalize_locale(locale) or "", "简体中文"
    )
