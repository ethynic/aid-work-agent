"""智能体显示名解析。

会话表只存 subagent_id（dir_name / 副本实例 id），展示前需反查中文名。
名称来源优先级（高 -> 低）：

1. 租户实例覆盖 `tenant_agent_instances.display_name`（含直用实例改名、副本实例）
2. 子智能体注册表：内置 `subagents/*/SUBAGENT.md` + DB 自定义定义
3. `subagent_definitions.name`（注册表未加载或该定义已不在注册表时的兜底）
4. 原样返回 agent_id

注意：`subagent_definitions` 只存管理后台保存过的定义，内置数字员工
（如 recruiting-operator）没有行，只查该表会退化成显示英文 id。

多语言（2026-12-02 定版）：
- 平台层译名来自 SUBAGENT.md frontmatter / `subagent_definitions.name_i18n`；
  租户层译名来自 `tenant_agent_instances.display_name_i18n`（定制弹框编辑）
- 展示层 fallback 链由 compose_effective_i18n 统一收口，产出**完整 per-locale
  映射**返回给前端（前端只做 `i18n[locale] || 原字段` 取值，不重复实现链路）：
  - zh-CN：租户译名 > 租户原文 > 平台译名 > 平台原文
  - 其他 locale：租户译名 > 平台译名 > 平台 zh-CN 译名 > 平台原文
    （用户裁决 2026-12-02：租户只写中文覆盖名时，英文界面回落平台译名，跳过租户中文原文）
"""

from typing import Dict, Iterable, Optional

from loguru import logger

# UI 壳层支持的语言（BCP 47）；新增 locale 时在此登记
SUPPORTED_UI_LOCALES = ("zh-CN", "en")


def compose_effective_i18n(
    base_text: Optional[str],
    base_i18n: Optional[Dict[str, str]],
    tenant_text: Optional[str] = None,
    tenant_i18n: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """合成每个 locale 的最终展示文本（已含 fallback，前端直接 `[locale]` 取值）。

    Args:
        base_text: 平台层原文（zh-CN 基准，如 SUBAGENT.md name / DB name）
        base_i18n: 平台层译名映射（frontmatter name_i18n / DB name_i18n）
        tenant_text: 租户覆盖原文（tenant_agent_instances.display_name）
        tenant_i18n: 租户覆盖译名映射（display_name_i18n）

    Returns:
        {locale: 最终展示文本}，覆盖 SUPPORTED_UI_LOCALES 全部语言，永不返回空值
        （base_text 为空时该 locale 值为空串，由调用方决定再兜底）
    """
    def _clean(m: Optional[Dict[str, str]]) -> Dict[str, str]:
        if not isinstance(m, dict):
            return {}
        return {
            str(k): str(v).strip()
            for k, v in m.items()
            if isinstance(v, str) and v.strip()
        }

    base_map = _clean(base_i18n)
    tenant_map = _clean(tenant_i18n)
    base_text = (base_text or "").strip() or None

    result: Dict[str, str] = {}
    for loc in SUPPORTED_UI_LOCALES:
        if loc == "zh-CN":
            val = tenant_map.get(loc) or tenant_text or base_map.get(loc) or base_text
        else:
            val = tenant_map.get(loc) or base_map.get(loc) or base_map.get("zh-CN") or base_text
        result[loc] = val or ""
    return result


def resolve_agent_names(
    tenant_id: Optional[str],
    agent_ids: Iterable[str],
) -> Dict[str, str]:
    """批量解析 agent_id -> 显示名。

    Args:
        tenant_id: 租户 ID；用于读取租户实例覆盖项，为空时跳过该层
        agent_ids: agent_id 集合，None/空串自动忽略，重复项去重

    Returns:
        每个入参 agent_id 都有值的映射（兜底为 agent_id 本身）
    """
    ids = [aid for aid in dict.fromkeys(agent_ids) if aid]
    if not ids:
        return {}

    names: Dict[str, str] = {}

    # 1) 租户实例覆盖（直用实例行 + 副本实例行；archived 行不覆盖）
    if tenant_id:
        try:
            from src.db.tenant_agent_instance_db import TenantAgentInstanceDB

            for row in TenantAgentInstanceDB.list_active_by_tenant(tenant_id):
                display_name = row.get("display_name")
                if display_name:
                    names[row["agent_id"]] = display_name
        except Exception as e:
            logger.opt(exception=True).error(f"查询租户数字员工实例失败 tenant={tenant_id}: {e}")

    # 2) 注册表（内置 SUBAGENT.md + DB 自定义）
    registry = None
    try:
        from src.core.agent import master_agent

        registry = master_agent.subagent_registry
    except Exception as e:
        logger.opt(exception=True).error(f"获取子智能体注册表失败: {e}")

    pending = [aid for aid in ids if aid not in names]
    if registry:
        for aid in pending:
            config = registry.get(aid) if aid in registry else None
            if config is not None and config.name:
                names[aid] = config.name

    # 3) subagent_definitions 兜底（注册表未加载 / 定义已被移出注册表）
    pending = [aid for aid in ids if aid not in names]
    if pending:
        try:
            from src.db.subagent_definition_db import SubagentDefinitionDB

            for aid, name in SubagentDefinitionDB.get_name_map(pending).items():
                if name:
                    names[aid] = name
        except Exception as e:
            logger.opt(exception=True).error(f"查询智能体定义名称失败: {e}")

    # 4) 兜底原样返回
    for aid in ids:
        names.setdefault(aid, aid)

    return names


def resolve_agent_name_i18n_maps(
    tenant_id: Optional[str],
    agent_ids: Iterable[str],
) -> Dict[str, Dict[str, str]]:
    """批量解析 agent_id -> {locale: 最终显示名}（多语言版 resolve_agent_names）。

    与 resolve_agent_names 同源（租户实例 > 注册表 > DB 定义 > agent_id），
    每层译名经 compose_effective_i18n 收口为完整 per-locale 映射。
    调用方（会话列表等）把映射整体放进响应字段 `name_i18n`，前端按 locale 取值。
    """
    ids = [aid for aid in dict.fromkeys(agent_ids) if aid]
    if not ids:
        return {}

    # 1) 租户实例覆盖层（含译名；archived 行不覆盖）
    tenant_layer: Dict[str, Dict[str, Optional[str]]] = {}
    if tenant_id:
        try:
            from src.db.tenant_agent_instance_db import TenantAgentInstanceDB

            for row in TenantAgentInstanceDB.list_active_by_tenant(tenant_id):
                tenant_layer[row["agent_id"]] = {
                    "text": row.get("display_name"),
                    "i18n": row.get("display_name_i18n"),
                }
        except Exception as e:
            logger.opt(exception=True).error(f"查询租户数字员工实例失败 tenant={tenant_id}: {e}")

    # 2) 平台层：注册表（内置 SUBAGENT.md + DB 自定义）
    registry = None
    try:
        from src.core.agent import master_agent

        registry = master_agent.subagent_registry
    except Exception as e:
        logger.opt(exception=True).error(f"获取子智能体注册表失败: {e}")

    base_layer: Dict[str, Dict[str, Optional[str]]] = {}
    # 平台层查找覆盖全部 id（与租户层独立，不互斥——fallback 链需要两层合成）
    if registry:
        for aid in ids:
            config = registry.get(aid) if aid in registry else None
            if config is not None and config.name:
                base_layer[aid] = {
                    "text": config.name,
                    "i18n": getattr(config, "name_i18n", None),
                }

    # 3) subagent_definitions 兜底（注册表未命中的 id）
    pending = [aid for aid in ids if aid not in base_layer]
    if pending:
        try:
            from src.db.subagent_definition_db import SubagentDefinitionDB

            for aid, name in SubagentDefinitionDB.get_name_map(pending).items():
                if name:
                    base_layer[aid] = {"text": name, "i18n": None}
        except Exception as e:
            logger.opt(exception=True).error(f"查询智能体定义名称失败: {e}")

    # 4) 兜底原样返回 agent_id
    result: Dict[str, Dict[str, str]] = {}
    for aid in ids:
        base = base_layer.get(aid) or {"text": aid, "i18n": None}
        tenant = tenant_layer.get(aid) or {}
        result[aid] = compose_effective_i18n(
            base.get("text"), base.get("i18n"),
            tenant.get("text"), tenant.get("i18n"),
        )
    return result
