"""网页端会话 API

路由：/api/saas/web-sessions/*
- 有网页端会话的用户列表（用户名搜索）
- 用户的网页端会话中出现过的智能体去重列表（下拉框选项）
- 用户的网页端会话列表（智能体精确筛选）
- 会话消息查询

数据源：chat_sessions / chat_messages（web 端专用表，与渠道表分离）
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from loguru import logger

from src.saas.api.tenant_auth import require_admin
from src.db.models import SessionDB, UserDB
from src.saas.services.agent_name_resolver import resolve_agent_names, resolve_agent_name_i18n_maps

router = APIRouter(prefix="/api/saas/web-sessions", tags=["网页端会话"])


@router.get("/users")
async def list_web_session_users(
    request: Request,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
):
    """获取有网页端会话的用户列表

    Args:
        keyword: 用户名/昵称搜索（可选，ILIKE 模糊匹配）
        page: 页码
        page_size: 每页数量
    """
    admin = require_admin(request)
    tenant_id = admin.get("tenant_id")

    if not tenant_id:
        raise HTTPException(status_code=400, detail="缺少租户信息")

    try:
        result = UserDB.list_web_session_users(
            tenant_id=tenant_id,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )
        return {"success": True, **result}
    except Exception as e:
        logger.opt(exception=True).error(f"网页端会话用户列表查询失败: {e}")
        raise HTTPException(status_code=500, detail="查询用户列表失败")


@router.get("/users/{user_id}/agents")
async def list_user_web_session_agents(request: Request, user_id: str):
    """获取用户网页端会话中出现过的智能体去重列表（用于会话筛选下拉框）

    Returns:
        agents: [{agent_id, agent_name, session_count}]，主智能体会话
        以 agent_id="master" 表示，排在最前
    """
    admin = require_admin(request)
    tenant_id = admin.get("tenant_id")

    if not tenant_id:
        raise HTTPException(status_code=400, detail="缺少租户信息")

    # 与 sessions 接口口径一致：仅校验用户存在，租户隔离由查询的 tenant_id 过滤保证
    user = UserDB.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    try:
        rows = UserDB.get_user_session_agent_counts(user_id=user_id, tenant_id=tenant_id)
        agent_ids = [r["subagent_id"] for r in rows if r["subagent_id"]]
        name_map = resolve_agent_names(tenant_id, agent_ids)
        i18n_map = resolve_agent_name_i18n_maps(tenant_id, agent_ids)

        agents = []
        for r in rows:
            sid = r["subagent_id"]
            if sid:
                agents.append({
                    "agent_id": sid,
                    "agent_name": name_map.get(sid, sid),
                    "agent_name_i18n": i18n_map.get(sid),
                    "session_count": r["session_count"],
                })
            else:
                agents.insert(0, {
                    "agent_id": "master",
                    "agent_name": "主智能体",
                    "agent_name_i18n": {"zh-CN": "主智能体", "en": "Main Agent"},
                    "session_count": r["session_count"],
                })
        return {"success": True, "agents": agents}
    except HTTPException:
        raise
    except Exception as e:
        logger.opt(exception=True).error(f"网页端会话智能体列表查询失败: {e}")
        raise HTTPException(status_code=500, detail="查询智能体列表失败")


@router.get("/users/{user_id}/sessions")
async def get_user_web_sessions(
    request: Request,
    user_id: str,
    subagent_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
):
    """获取用户的网页端会话列表

    Args:
        user_id: 用户ID
        subagent_id: 智能体精确筛选（可选）；"master" 表示主智能体（subagent_id 为空）
        page: 页码
        page_size: 每页数量
    """
    admin = require_admin(request)
    tenant_id = admin.get("tenant_id")

    if not tenant_id:
        raise HTTPException(status_code=400, detail="缺少租户信息")

    # 仅校验用户存在。不用 users.tenant_id 校验归属：与列表接口的 chat_sessions.tenant_id
    # 口径保持一致（测试环境共享账号的 users.tenant_id 可能为 NULL，会话却挂在多个租户下），
    # 租户隔离由下方会话查询的 tenant_id 过滤保证
    user = UserDB.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    try:
        subagent_ids = None
        master_agent_only = False
        if subagent_id == "master":
            master_agent_only = True
        elif subagent_id:
            subagent_ids = [subagent_id]

        result = UserDB.get_user_sessions(
            user_id=user_id,
            tenant_id=tenant_id,
            subagent_ids=subagent_ids,
            master_agent_only=master_agent_only,
            page=page,
            page_size=page_size,
        )

        # 批量反查智能体名称（查不到时回退 agent_id，避免前端误显示为「主智能体」）
        agent_ids = [s["subagent_id"] for s in result["sessions"] if s.get("subagent_id")]
        name_map = resolve_agent_names(tenant_id, agent_ids)
        i18n_map = resolve_agent_name_i18n_maps(tenant_id, agent_ids)
        for s in result["sessions"]:
            if s.get("subagent_id"):
                s["subagent_name"] = name_map.get(s["subagent_id"], s["subagent_id"])
                s["subagent_name_i18n"] = i18n_map.get(s["subagent_id"])

        return {"success": True, **result}
    except HTTPException:
        raise
    except Exception as e:
        logger.opt(exception=True).error(f"网页端会话列表查询失败: {e}")
        raise HTTPException(status_code=500, detail="查询会话列表失败")


@router.get("/sessions/{session_id}/messages")
async def get_web_session_messages(
    request: Request,
    session_id: str,
    content_search: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
):
    """获取网页端会话的消息列表

    Args:
        session_id: 会话ID
        content_search: 聊天内容搜索（可选）
        page: 页码
        page_size: 每页数量
    """
    admin = require_admin(request)
    tenant_id = admin.get("tenant_id")

    if not tenant_id:
        raise HTTPException(status_code=400, detail="缺少租户信息")

    # chat_messages 无 tenant_id 列，通过先校验会话归属实现租户隔离
    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    try:
        result = UserDB.get_session_messages(
            session_id=session_id,
            content_search=content_search,
            page=page,
            page_size=page_size,
            exclude_roles=["tool"],
        )
        return {"success": True, **result}
    except Exception as e:
        logger.opt(exception=True).error(f"网页端会话消息查询失败: {e}")
        raise HTTPException(status_code=500, detail="查询消息失败")
