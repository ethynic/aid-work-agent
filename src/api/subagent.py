"""
数字员工公开 API

提供数字员工（子智能体）的列表查询、详情查询等接口。
仅包含只读 GET 操作。
"""

import json
import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request
from loguru import logger

from src.core.agent import master_agent
from src.core.cache_utils import CacheKeys, get_cached, set_cached
from src.core.i18n import get_locale
from src.llm.gateway import llm_gateway
from src.reports.summarizer import get_lite_model
from src.saas.context import get_current_tenant_id
from src.saas.permissions.checker import get_allowed_agent_ids_for_user

router = APIRouter(prefix="/api/subagents", tags=["数字员工"])

# 数字员工空态摘要缓存 TTL（7 天）：智能体能力变更低频，长缓存避免重复计费
_GREETING_TTL = 7 * 24 * 3600
# 快捷按钮上限：空态固定展示 2 个
_GREETING_MAX_PROMPTS = 2


# ============== API 接口（只读） ==============

# 副本实例列表项与直用实例覆盖合并统一由 src/saas/services/tenant_agent_instance_service.py 提供
# （/api/subagents 列表、新会话页允许列表、用户管理授权列表共用同一实现）
from src.saas.services.tenant_agent_instance_service import (
    apply_direct_customization_overrides,
    build_tenant_instance_items,
)


@router.get("")
async def list_subagents(request: Request):
    """列出所有数字员工（内置+定制，标记类型）"""
    try:
        registry = master_agent.subagent_registry
        if not registry:
            return {"success": False, "error": "子智能体注册表未初始化", "debug": "subagent_registry is None"}

        # 多 worker 部署时从 DB 刷新定制 subagent
        registry.load_from_db()

        items = registry.get_all_subagents_with_type()

        # 租户模式下按权限过滤（fail-closed：租户上下文或用户身份解析失败时
        # 拒绝返回，绝不退化为全量内置列表——否则 token 校验偶发失败时租户
        # 用户会看到全部内置数字员工）
        tenant_id = get_current_tenant_id()
        from src.api.auth import get_current_user
        user = get_current_user(request)

        if tenant_id is None:
            # 无租户上下文：仅平台管理员全局视图（/portal 非租户路由）允许全量，
            # 其余（未认证 / token 失效 / 中间件解析失败）一律拒绝
            if user and user.get("role") == "platform_admin":
                return {"success": True, "data": items}
            return {
                "success": False,
                "error": "无法确认租户身份，请重新登录",
                "debug": "tenant context unresolved and user not platform_admin",
            }

        if not user:
            # 有租户上下文但用户身份失效：fail-closed
            return {
                "success": False,
                "error": "登录状态已失效，请重新登录",
                "debug": "tenant context present but user unresolved",
            }

        # 传递 tenant_id 作为 target_tenant_id，确保平台管理员代管租户时
        # 按目标租户的订阅过滤，而不是 fallback 到 user["tenant_id"]（平台管理员为 NULL）
        # allowed_ids 已由 checker 展开附加本租户副本实例（订阅继承）
        allowed_ids = set(get_allowed_agent_ids_for_user(user, target_tenant_id=tenant_id))
        items = [item for item in items if item["agent_id"] in allowed_ids]
        items.extend(build_tenant_instance_items(tenant_id, allowed_ids))
        items = apply_direct_customization_overrides(tenant_id, items)
        # 如果主智能体在允许列表中，添加到结果中
        if "main" in allowed_ids:
            items.append({
                "agent_id": "main",
                "name": "CEO智能体",
                "description": "系统主智能体，具备通用能力和工具",
                "name_i18n": {"zh-CN": "CEO智能体", "en": "CEO Agent"},
                "description_i18n": {
                    "zh-CN": "系统主智能体，具备通用能力和工具",
                    "en": "System main agent with general-purpose capabilities and tools",
                },
                "type": "builtin",
                "business_pages": []
            })

        return {"success": True, "data": items}

    except Exception as e:
        logger.opt(exception=True).error(f"列出数字员工失败: {e}")
        return {"success": False, "error": "列出数字员工失败", "debug": str(e)}


@router.get("/skills")
async def list_available_skills(request: Request):
    """获取可选 skill 列表

    展示全部基础目录已加载 skill（未经主智能体白名单过滤），
    供前端技能选择器使用。
    """
    try:
        skill_registry = master_agent.skill_registry
        if not skill_registry:
            return {"success": True, "data": []}

        skills = skill_registry.list_all_loaded_skills()
        return {"success": True, "data": skills}

    except Exception as e:
        logger.opt(exception=True).error(f"获取技能列表失败: {e}")
        return {"success": False, "error": "获取技能列表失败", "debug": str(e)}


def _parse_greeting_llm_output(content: str) -> Optional[Dict[str, Any]]:
    """解析 LLM 生成的空态摘要 JSON，容错 markdown code fence / 前后杂质"""
    if not content:
        return None
    text = content.strip()
    # 剥离 ```json ... ``` 包裹
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        # 兜底：提取第一个 { ... } 块
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except (json.JSONDecodeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    summary = str(data.get("summary") or "").strip()
    raw_prompts = data.get("prompts")
    if not isinstance(raw_prompts, list):
        raw_prompts = []
    prompts = []
    for item in raw_prompts[: _GREETING_MAX_PROMPTS]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        message = str(item.get("message") or "").strip()
        if label and message:
            prompts.append({"label": label[:20], "message": message[:100]})
    if not summary:
        return None
    return {"summary": summary, "prompts": prompts}


def _build_greeting_input(config) -> Dict[str, Any]:
    """从 SubagentConfig 组装 LLM 输入：描述 + 可用工具/技能/业务页面"""
    allowed_tools = config.get_allowed_tools()
    excluded_tools = config.get_excluded_tools()
    tools_str = "、".join(allowed_tools) if allowed_tools else "继承主智能体工具集"
    if excluded_tools:
        tools_str += f"（排除：{'、'.join(excluded_tools)}）"
    skills = config.get_allowed_skills()
    skills_str = "、".join(skills) if skills else "无"
    pages = [p.get("title", "") for p in (config.business_pages or []) if isinstance(p, dict)]
    pages_str = "、".join(pages) if pages else "无"
    return {
        "name": config.name,
        "description": config.description,
        "tools_str": tools_str,
        "skills_str": skills_str,
        "pages_str": pages_str,
    }


def _get_instance_greeting_override(tenant_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
    """读租户实例行的简介/快捷按钮覆盖；无覆盖或 archived 返回 None（走默认链路）"""
    try:
        from src.db.tenant_agent_instance_db import TenantAgentInstanceDB
        row = TenantAgentInstanceDB.get(tenant_id, agent_id)
    except Exception as e:
        logger.opt(exception=True).error(f"查询租户数字员工实例失败 agent={agent_id}: {e}")
        return None
    if not row or row.get("status") != "active":
        return None
    summary = (row.get("greeting_summary") or "").strip()
    prompts = row.get("greeting_prompts") if isinstance(row.get("greeting_prompts"), list) else None
    if not summary and not prompts:
        return None
    return {
        "summary": summary or "输入您的问题或任务，AI助手将为您处理。",
        "prompts": prompts or [
            {"label": "帮我写一份周报", "message": "帮我写一份周报"},
            {"label": "分析上传的文件", "message": "分析上传的文件"},
        ],
    }


@router.get("/{agent_id}/greeting")
async def get_subagent_greeting(request: Request, agent_id: str):
    """获取数字员工「新会话空态」摘要与快捷操作按钮

    租户实例覆盖项优先（即时生效，不走缓存）；否则缓存优先
    （subagent_greeting:{agent_id}，租户上下文为 subagent_greeting:{tenant_id}:{agent_id}，TTL 7 天）；未命中时用
    description + tools/skills 调用小模型（lite_model）生成，并把计费
    归属到当前访问的租户用户；LLM 失败/解析失败时降级为 description + 通用按钮。
    """
    try:
        # 租户实例覆盖：简介/快捷按钮手动配置优先于缓存与 LLM 生成
        tenant_id = get_current_tenant_id()
        if tenant_id:
            override = _get_instance_greeting_override(tenant_id, agent_id)
            if override is not None:
                return {"success": True, "data": override, "source": "override"}

        # 缓存命中直接返回（租户上下文下键带租户维度：直用实例行 agent_id=基础名全局共享，防跨租户污染；
        # 键带语言维度 subagent_greeting:{tenant}:{agent}:{locale}——greeting 是主动生成内容，
        # 同一租户内中英文用户共享单键会互相串语言，见设计 §6）
        # greeting 无用户输入可跟随，语言按作用域 B 链解析（users.locale > agent 默认 > 租户默认）；
        # 无租户上下文（开发/调试）回落 HTTP 链 locale
        if tenant_id:
            from src.services.locale_resolver import resolve_agent_locale

            locale = resolve_agent_locale(
                getattr(request.state, "user_id", None), tenant_id, agent_id
            )
        else:
            locale = get_locale()
        cache_parts = (tenant_id, agent_id, locale) if tenant_id else (agent_id, locale)
        cached = get_cached(CacheKeys.SUBAGENT_GREETING, *cache_parts)
        if cached is not None:
            return {"success": True, "data": cached, "source": "cache"}

        # 主智能体无 registry 配置，直接用通用兜底
        if agent_id == "main":
            data = {"summary": "系统主智能体，具备通用能力和工具", "prompts": [
                {"label": "帮我写一份周报", "message": "帮我写一份周报"},
                {"label": "分析上传的文件", "message": "分析上传的文件"},
            ]}
            return {"success": True, "data": data, "source": "fallback"}

        registry = master_agent.subagent_registry
        if not registry:
            return {"success": False, "error": "子智能体注册表未初始化", "debug": "subagent_registry is None"}

        registry.load_from_db()
        # 租户实例优先走运行时解析（实例不进全局 registry）；非实例回退 registry.get
        config = None
        if tenant_id:
            try:
                from src.subagents.factory import AgentFactory
                config = AgentFactory.get_runtime_config(registry, agent_id, tenant_id=tenant_id)
            except Exception as e:
                logger.opt(exception=True).error(f"解析租户实例配置失败 agent={agent_id}: {e}")
        if config is None:
            config = registry.get(agent_id)
        if not config:
            # 不存在的智能体直接兜底，避免缓存无效项
            return {"success": False, "error": f"数字员工不存在: {agent_id}", "debug": f"agent_id={agent_id} not found"}

        info = _build_greeting_input(config)
        lite_model = get_lite_model()

        system_prompt = (
            "你是企业智能体系统的文案助手。请根据给定数字员工的能力信息，生成该员工在新会话页面的"
            "能力摘要文字和 2 个快捷操作按钮。\n"
            f"【数字员工名称】{info['name']}\n"
            f"【功能描述】{info['description']}\n"
            f"【可用工具】{info['tools_str']}\n"
            f"【可用技能】{info['skills_str']}\n"
            f"【业务页面】{info['pages_str']}\n"
            "【要求】\n"
            f"1. 全部输出使用{ {'zh-CN': '简体中文', 'en': 'English'}.get(locale, '简体中文')}撰写。\n"
            "2. summary：一段 40-80 字的能力摘要，向用户说明该员工能做什么，直接可展示、口语化、不啰嗦。\n"
            "3. prompts：恰好 2 个按钮。每个含 label（按钮文案，中文 ≤6 字 / English ≤20 chars）和 message（点击后发送给该员工的完整指令，"
            "必须限定在该员工能力范围内，可执行）。\n"
            "4. 只输出 JSON，不要输出任何解释文字，格式：{\"summary\": \"...\", \"prompts\": [{\"label\": \"...\", \"message\": \"...\"}]}"
        )

        usage = {}
        data = None
        try:
            result = await llm_gateway.chat_lite(
                messages=[{"role": "user", "content": system_prompt}],
                temperature=0.3,
                max_tokens=512,
            )
            usage = result.get("usage") if isinstance(result, dict) else None
            data = _parse_greeting_llm_output(result.get("content", "") or "")
        except Exception as e:
            logger.opt(exception=True).error(f"数字员工空态摘要生成失败: agent={agent_id}: {e}")
        else:
            # LLM 实际已执行，无论解析成败都计费归属当前访问者（真实 token 已消耗）
            try:
                from src.services.session_record import record_background_llm_usage
                record_background_llm_usage(
                    usage,
                    tenant_id=request.state.tenant_id,
                    user_id=request.state.user_id,
                    source="subagent_greeting",
                    user_message=f"[数字员工空态] {info['name']} 摘要生成",
                    model=lite_model,
                )
            except Exception as e:
                logger.opt(exception=True).error(f"数字员工空态摘要计费失败: {e}")

        # 生成成功：写缓存
        if data:
            set_cached(CacheKeys.SUBAGENT_GREETING, *cache_parts, value=data, ttl=_GREETING_TTL)
            return {"success": True, "data": data, "source": "llm"}

        # 兜底：description + 通用按钮，不阻塞 UI
        data = {
            "summary": info["description"] or "输入您的问题或任务，AI助手将为您处理。可以上传文件进行智能分析。",
            "prompts": [
                {"label": "帮我写一份周报", "message": "帮我写一份周报"},
                {"label": "分析上传的文件", "message": "分析上传的文件"},
            ],
        }
        return {"success": True, "data": data, "source": "fallback"}

    except Exception as e:
        logger.opt(exception=True).error(f"获取数字员工空态摘要失败: {e}")
        return {"success": False, "error": "获取数字员工空态摘要失败", "debug": str(e)}


@router.get("/{agent_id}")
async def get_subagent_detail(request: Request, agent_id: str):
    """获取单个数字员工详情"""
    try:
        registry = master_agent.subagent_registry
        if not registry:
            return {"success": False, "error": "子智能体注册表未初始化", "debug": "subagent_registry is None"}

        # 多 worker 部署时从 DB 刷新定制 subagent
        registry.load_from_db()

        # 处理主智能体请求
        if agent_id == "main":
            data = {
                "agent_id": "main",
                "name": "CEO智能体",
                "description": "系统主智能体，具备通用能力和工具",
                "name_i18n": {"zh-CN": "CEO智能体", "en": "CEO Agent"},
                "description_i18n": {
                    "zh-CN": "系统主智能体，具备通用能力和工具",
                    "en": "System main agent with general-purpose capabilities and tools",
                },
                "version": "1.0.0",
                "author": "system",
                "triggers": {},
                "tools": {},
                "skills": {},
                "context": {},
                "system_prompt": "",
                "type": "builtin",
                "business_pages": []
            }
            return {"success": True, "data": data}

        config = registry.get(agent_id)
        if not config:
            return {"success": False, "error": f"数字员工不存在: {agent_id}", "debug": f"agent_id={agent_id} not found"}

        data = {
            "agent_id": config.dir_name or agent_id,
            "name": config.name,
            "description": config.description,
            "name_i18n": getattr(config, "name_i18n", None),
            "description_i18n": getattr(config, "description_i18n", None),
            "version": config.version,
            "author": config.author,
            "triggers": config.triggers,
            "tools": config.tools,
            "skills": config.skills,
            "context": config.context,
            "system_prompt": config.system_prompt,
            "enable_thinking": getattr(config, "enable_thinking", None),
            "type": "custom" if getattr(config, "from_db", False) else "builtin",
        }
        if config.business_pages:
            data["business_pages"] = config.business_pages
        return {"success": True, "data": data}

    except Exception as e:
        logger.opt(exception=True).error(f"获取数字员工详情失败: {e}")
        return {"success": False, "error": "获取数字员工详情失败", "debug": str(e)}


@router.get("/{agent_id}/content")
async def get_subagent_content(request: Request, agent_id: str):
    """获取 SUBAGENT.md 原始内容"""
    try:
        registry = master_agent.subagent_registry
        if not registry:
            return {"success": False, "error": "子智能体注册表未初始化", "debug": "subagent_registry is None"}

        # 多 worker 部署时从 DB 刷新定制 subagent
        registry.load_from_db()

        # 处理主智能体请求
        if agent_id == "main":
            return {"success": True, "data": "# CEO智能体\n\n系统主智能体，具备通用能力和工具"}

        content = registry.get_content(agent_id)
        if not content:
            return {"success": False, "error": f"数字员工不存在: {agent_id}", "debug": f"agent_id={agent_id} not found"}

        return {"success": True, "data": content}

    except Exception as e:
        logger.opt(exception=True).error(f"获取数字员工内容失败: {e}")
        return {"success": False, "error": "获取数字员工内容失败", "debug": str(e)}


@router.get("/tools")
async def list_available_tools(request: Request):
    """获取可选工具列表"""
    try:
        tool_registry = master_agent.tool_registry
        if not tool_registry:
            return {"success": True, "data": []}

        # 获取所有工具的名称和描述
        tools = []
        for name, tool in tool_registry._tools.items():
            tools.append({
                "name": name,
                "description": getattr(tool, 'description', '') or '',
                "display_name": getattr(tool, 'display_name', name) or name,
            })
        return {"success": True, "data": tools}

    except Exception as e:
        logger.opt(exception=True).error(f"获取工具列表失败: {e}")
        return {"success": False, "error": "获取工具列表失败", "debug": str(e)}
