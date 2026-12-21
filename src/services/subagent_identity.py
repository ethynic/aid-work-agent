"""数字员工身份模式解析（assignee_proxy / visitor_self）。

背景（2026-12-11 AI系统助手身份串用事故）：wecom_kf 渠道承载两种语义——
1. 售前咨询（assignee_proxy）：智能体以接待归属员工身份（assignee_phone 委托登录）
   登记微信访客的留资线索；
2. 员工自助/自动填表（visitor_self）：微信侧访客即数据主人（B 端员工借用渠道），
   短信验证绑定本人手机号后以本人身份操作，归属员工字段不参与。

身份语义属于数字员工（技能声明驱动，见 SKILL.md frontmatter identity_mode），
不属于渠道。工具层按模式硬隔离：
- visitor_self：get_channel_user_info 不透出 assignee 字段；record_lead_capture 拒绝；
  delegate_login（form-filling-api 版）硬校验 mobile 与短信验证绑定手机号一致。

解析优先级：subagent_definitions.identity_mode（保存时定版）> 按已勾选技能的
SKILL.md 声明推导（存量定义兜底）> 默认 assignee_proxy（兼容存量行为）。
副本实例按 base_agent_id 回溯基础定义；文件版（内置）子智能体直读
subagents/<agent_id>/SUBAGENT.md 的技能声明。

注意：推导链刻意不依赖 master_agent 单例（Runner worker 链路没有它，
get_master_agent() 会顺手构造模型网关+全量工具，代价过高）。
"""
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from src.saas.models.enums import AgentIdentityMode

IDENTITY_MODE_ASSIGNEE_PROXY = AgentIdentityMode.ASSIGNEE_PROXY.value
IDENTITY_MODE_VISITOR_SELF = AgentIdentityMode.VISITOR_SELF.value
IDENTITY_MODE_DEFAULT = IDENTITY_MODE_ASSIGNEE_PROXY

_REPO_ROOT = Path(__file__).resolve().parents[2]


def normalize_identity_mode(value: Any) -> Optional[str]:
    """归一化 identity_mode 值，非法返回 None"""
    v = str(value or "").strip()
    if v in (IDENTITY_MODE_ASSIGNEE_PROXY, IDENTITY_MODE_VISITOR_SELF):
        return v
    return None


def _get_skill_identity_mode(skill_name: str) -> Optional[str]:
    """读单个技能的 identity_mode 声明。

    1) 全局技能注册表（进程内已加载则零成本，含租户 overlay 场景外的内置技能）；
    2) 直读内置技能目录（单技能解析，避免拉起 master_agent 单例）。
    """
    try:
        from src.core.skill_registry import skill_registry as global_registry

        skill = global_registry.get_all_skill(skill_name)
        if skill is not None:
            return getattr(skill, "identity_mode", None)
    except Exception as e:
        logger.debug(f"身份模式推导读全局技能注册表失败: skill={skill_name}, err={e}")

    # 直读内置技能目录：目录名形如 <base-name>-<version>（如 form-filling-api-1.0.0）
    try:
        from src.core.skill_loader import SkillLoader

        builtin_dir = _REPO_ROOT / "src" / "skills"
        if not builtin_dir.is_dir():
            return None
        candidates = sorted(builtin_dir.glob(f"{skill_name}-*")) or (
            [builtin_dir / skill_name] if (builtin_dir / skill_name).is_dir() else []
        )
        for skill_dir in candidates:
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.is_file():
                continue
            skill = SkillLoader(builtin_dir).parse_skill_md(skill_md)
            if skill is not None and skill.name == skill_name:
                return skill.identity_mode
    except Exception as e:
        logger.debug(f"身份模式推导读内置技能目录失败: skill={skill_name}, err={e}")
    return None


def derive_identity_mode_from_skills(allowed_skills: List[str]) -> Optional[str]:
    """按已勾选技能的 SKILL.md identity_mode 声明推导模式。

    返回 None 表示无任何声明（调用方用默认值）。
    """
    if not allowed_skills:
        return None

    modes = set()
    for skill_name in allowed_skills or []:
        mode = normalize_identity_mode(_get_skill_identity_mode(str(skill_name)))
        if mode:
            modes.add(mode)
    if len(modes) == 1:
        return modes.pop()
    if len(modes) > 1:
        # 冲突在保存入口（apply_skill_requirements）拦截；运行期不裁决，返回 None 用默认
        logger.warning(f"技能身份模式声明冲突: {sorted(modes)}（skills={allowed_skills}）")
    return None


def resolve_identity_mode(subagent_id: Optional[str]) -> str:
    """解析当前数字员工的身份模式（工具层门禁入口）。

    subagent_id 为空（主智能体等）返回默认 assignee_proxy（行为不回归）。
    任何异常都降级为默认值，不阻断工具调用。注意降级方向是旧行为
    （assignee_proxy），事故主洞由 delegate_login 硬门禁兜住（与模式无关）。
    """
    if not subagent_id:
        return IDENTITY_MODE_DEFAULT
    try:
        definition = _load_definition(subagent_id)
        if not definition:
            return IDENTITY_MODE_DEFAULT

        persisted = normalize_identity_mode(definition.get("identity_mode"))
        if persisted:
            return persisted

        # 存量定义兜底：identity_mode 列为空时按技能声明推导
        skills = definition.get("skills") if isinstance(definition.get("skills"), dict) else {}
        derived = derive_identity_mode_from_skills(skills.get("allowed") or [])
        return derived or IDENTITY_MODE_DEFAULT
    except Exception as e:
        logger.warning(f"身份模式解析失败（降级默认 assignee_proxy）: subagent_id={subagent_id}, err={e}")
        return IDENTITY_MODE_DEFAULT


def _load_definition(agent_id: str) -> Optional[Dict[str, Any]]:
    """读数字员工定义：DB 定义 > 副本实例回溯 > 文件版（内置）SUBAGENT.md 兜底"""
    from src.db.subagent_definition_db import SubagentDefinitionDB

    definition = SubagentDefinitionDB.get_by_agent_id(agent_id)
    if definition:
        return definition

    # 副本实例：agent_id != base_agent_id，回溯基础定义
    try:
        from src.db.database import get_db_connection

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT base_agent_id FROM tenant_agent_instances "
                "WHERE agent_id = %s AND base_agent_id <> agent_id LIMIT 1",
                (agent_id,),
            )
            row = cursor.fetchone()
        if row and row.get("base_agent_id"):
            base_definition = SubagentDefinitionDB.get_by_agent_id(row["base_agent_id"])
            if base_definition:
                return base_definition
    except Exception as e:
        logger.debug(f"副本实例回溯基础定义失败: agent_id={agent_id}, err={e}")

    # 文件版（内置）子智能体：DB 无定义时直读 subagents/<agent_id>/SUBAGENT.md
    try:
        subagent_md = _REPO_ROOT / "subagents" / agent_id / "SUBAGENT.md"
        if subagent_md.is_file():
            from src.subagents.loader import SubagentLoader

            config = SubagentLoader(_REPO_ROOT / "subagents").parse_subagent_md(subagent_md)
            if config is not None:
                skills = config.skills if isinstance(config.skills, dict) else {}
                return {
                    "identity_mode": None,
                    "skills": {"allowed": skills.get("allowed") or []},
                }
    except Exception as e:
        logger.debug(f"文件版子智能体声明读取失败: agent_id={agent_id}, err={e}")
    return None
