"""
会话管理API
包括会话CRUD、消息CRUD等

涉及的两个核心表：
1. chat_messages 表 - 存储单条消息，用于前端展示聊天历史和构建对话上下文
2. chat_records 表 - 存储完整对话记录，用于用量统计、计费、审计和性能监控

两个表的区别：
- 存储粒度：单条消息 vs 完整对话交互
- 使用场景：消息展示和上下文构建 vs 用量统计、计费、审计
- 数据结构：简单的 role/content/metadata vs 包含token统计、执行详情等完整信息

两个表存在内容冗余但设计合理，服务于不同的业务目的。
"""

import asyncio
from typing import Annotated, Literal, Optional, List

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from loguru import logger

from src.api.auth import get_current_user
from src.db.models import SessionDB, MessageDB, ChatRecordDB
from src.saas.context import get_current_tenant_id
from src.saas.models.enums import BehaviorAction, BehaviorResourceType
from src.services.behavior_log import audit_action

router = APIRouter(prefix="/api/sessions", tags=["会话管理"])


def _attach_subagent_display_names(sessions: list) -> None:
    """从注册表解析会话智能体显示名（原地补充 subagent_name / subagent_name_i18n）。

    名称来自全部智能体定义（文件版 + DB 定义），不依赖租户授权列表——
    数字员工被取消授权后，其历史会话仍能显示原名（AI获客），而不是
    前端兜底冒名显示第一个可用智能体。解析失败的行保持无该字段（前端回退
    显示 subagent_id）。
    """
    if not sessions:
        return
    try:
        from src.core.agent import master_agent
        registry = master_agent.subagent_registry
        if not registry:
            return
        ids = {s.get("subagent_id") for s in sessions if s.get("subagent_id")}
        resolved = {}
        for agent_id in ids:
            config = registry.get(agent_id)
            if config is None:
                continue
            entry = {"subagent_name": config.name}
            if getattr(config, "name_i18n", None):
                entry["subagent_name_i18n"] = config.name_i18n
            resolved[agent_id] = entry
        for s in sessions:
            entry = resolved.get(s.get("subagent_id"))
            if entry:
                s.update(entry)
    except Exception as e:
        # 显示名增强失败不影响会话列表/详情主流程
        logger.opt(exception=True).error(f"后端日志：解析会话智能体显示名失败: {e}")


# ============== 请求/响应模型 ==============

class CreateSessionRequest(BaseModel):
    title: Optional[str] = None
    context_data: Optional[dict] = None
    subagent_id: Optional[str] = None


class UpdateSessionRequest(BaseModel):
    title: Optional[str] = None
    context_data: Optional[dict] = None
    subagent_id: Optional[str] = None


class CreateMessageRequest(BaseModel):
    role: str
    content: str
    metadata: Optional[dict] = None


class FailedMessageAction(BaseModel):
    action: Literal['hide', 'retry']
    client_request_id: Optional[str] = Field(default=None, min_length=1, max_length=128)

    class Config:
        extra = 'forbid'


class SessionResponse(BaseModel):
    session_id: str
    user_id: str
    tenant_id: Optional[str] = None
    subagent_id: Optional[str] = None
    title: str
    context_data: Optional[dict] = None
    created_at: str
    updated_at: str


class MessageResponse(BaseModel):
    message_id: str
    session_id: str
    role: str
    content: str
    metadata: Optional[dict] = None
    created_at: str


# ============== API 端点 ==============

@router.get("")
async def list_sessions(request: Request, page: int = 1, page_size: int = 20):
    """获取当前用户的会话列表（支持租户隔离、分页）"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    tenant_id = get_current_tenant_id()
    result = SessionDB.list_by_user(user["user_id"], page=page, page_size=page_size, tenant_id=tenant_id)
    _attach_subagent_display_names(result.get("sessions") or [])
    return result


@router.post("")
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.SESSION)
async def create_session(request: Request, body: CreateSessionRequest = None):
    """创建新会话（支持租户隔离）"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    title = body.title if body else None
    context_data = body.context_data if body else None
    subagent_id = body.subagent_id if body else None

    # 如果有context_data，添加用户基础信息
    if context_data is None:
        context_data = {}
    context_data["user_info"] = {
        "user_id": user["user_id"],
        "username": user["username"],
        "phone": user.get("phone")
    }

    tenant_id = get_current_tenant_id()
    session = SessionDB.create(user["user_id"], title, context_data, tenant_id=tenant_id, subagent_id=subagent_id)
    if session:
        return session
    raise HTTPException(status_code=500, detail="创建会话失败")


@router.get("/latest")
async def get_latest_session(request: Request):
    """获取当前用户的最近会话（支持租户隔离）"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    tenant_id = get_current_tenant_id()
    result = SessionDB.list_by_user(user["user_id"], page=1, page_size=1, tenant_id=tenant_id)
    sessions = result["sessions"]
    if not sessions:
        return {"session": None}

    return {"session": sessions[0]}


@router.patch("/{session_id}")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.SESSION, id_arg="session_id", name_arg="title")
async def update_session(request: Request, session_id: str, body: UpdateSessionRequest):
    """更新会话"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    if body.title:
        SessionDB.update_title(session_id, body.title)
    if body.context_data:
        SessionDB.update_context(session_id, body.context_data)
    if body.subagent_id is not None:
        SessionDB.update_subagent_id(session_id, body.subagent_id)

    # 每次更新时都刷新 updated_at 时间戳
    SessionDB.touch(session_id)

    return SessionDB.get_by_id(session_id)


@router.delete("/{session_id}")
@audit_action(BehaviorAction.DELETE, BehaviorResourceType.SESSION, id_arg="session_id")
async def delete_session(request: Request, session_id: str):
    """删除会话（定时任务专属会话受守卫拒绝，需经任务管理删除）"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    # 定时任务专属会话守卫（设计 §4.3/§6）：任务会话是任务行的执行结果存储
    # 容器，单独删除会造成任务行悬挂；必须经任务管理（DELETE /api/scheduled-tasks）
    # 的事务守卫删除（连同任务与消息）。metadata 为 JSONB，psycopg 返回 dict
    # 或 None；缓存路径可能回放 JSON 字符串，按 runner 授权侧同口径归一化。
    import json as _json
    metadata = session.get("metadata")
    if isinstance(metadata, str):
        try:
            metadata = _json.loads(metadata)
        except (ValueError, TypeError):
            metadata = None
    if isinstance(metadata, dict) and metadata.get("scheduled_task"):
        raise HTTPException(
            status_code=409, detail="该会话是定时任务的执行记录，需通过任务管理删除")

    if SessionDB.delete(session_id):
        return {"success": True, "message": "会话已删除"}
    raise HTTPException(status_code=500, detail="删除失败")


@router.get("/{session_id}")
async def get_session(request: Request, session_id: str):
    """Read existing-session metadata using the same fresh ownership guard."""
    from src.api.web_subject import owned_web_session
    session = await asyncio.to_thread(owned_web_session, request.headers.get('Authorization', ''),
                                      request.headers.get('X-Tenant-Id'), session_id)
    import json
    context = session.get('context_data')
    if isinstance(context, str):
        try:
            context = json.loads(context)
        except (ValueError, TypeError):
            context = None
    # 任务专属会话权威标记（Phase 5 二轮评审第 8 项）：旧聊天链接/通知路由以
    # 详情响应的 scheduled_task（= task_id，metadata JSONB；缓存路径可能是 JSON
    # 字符串，按删除守卫同口径归一化）一次性判定，不再经任务列表匹配。
    metadata = session.get('metadata')
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (ValueError, TypeError):
            metadata = None
    scheduled_task = None
    if isinstance(metadata, dict):
        value = metadata.get('scheduled_task')
        scheduled_task = value if isinstance(value, str) and value else None
    payload = {**{key: session.get(key) for key in (
        'session_id', 'user_id', 'tenant_id', 'title', 'subagent_id', 'instance_id',
        'created_at', 'updated_at')}, 'context_data': context,
        'scheduled_task': scheduled_task}
    _attach_detail_subagent_display(session, payload)
    return {"session": payload}


def _attach_detail_subagent_display(session: dict, payload: dict) -> None:
    """详情响应补充智能体显示名（与列表同一解析口径，失败静默跳过）。"""
    subagent_id = session.get('subagent_id')
    if not subagent_id:
        return
    try:
        from src.core.agent import master_agent
        registry = master_agent.subagent_registry
        config = registry.get(subagent_id) if registry else None
        if config is not None:
            payload['subagent_name'] = config.name
            if getattr(config, 'name_i18n', None):
                payload['subagent_name_i18n'] = config.name_i18n
    except Exception as e:
        logger.opt(exception=True).error(f"后端日志：解析会话详情智能体显示名失败: {e}")


@router.get("/{session_id}/messages")
async def list_messages(request: Request, session_id: str, limit: int = 100,
        runner_id: Annotated[Optional[str],Query(min_length=1,max_length=128)] = None,
        before_id: Annotated[str,Query(pattern=r'^(0|[1-9][0-9]{0,18})$')] = '0'):
    """获取会话消息；持续任务支持有限的最新/更早展示窗口。"""
    from src.api.web_subject import owned_web_session
    session = await asyncio.to_thread(owned_web_session, request.headers.get('Authorization',''),
                            request.headers.get('X-Tenant-Id'), session_id)
    from src.api.message_projection import public_conversation_messages
    from src.services.chat_failed_messages import failed_message_ui
    if runner_id is not None:
        before = int(before_id)
        if not 1<=limit<=100 or before>2**63-1:
            raise HTTPException(status_code=422,detail='历史分页参数无效')
        page = await asyncio.to_thread(MessageDB.list_runner_history_page,session_id,runner_id,
            before_id=before,limit=limit)
        return {**page,'messages':public_conversation_messages(page['messages']),
            'failed_message_ui':failed_message_ui(session)}
    if before_id!='0':
        raise HTTPException(status_code=422,detail='历史分页需要指定原任务')
    messages = await asyncio.to_thread(MessageDB.list_by_session, session_id, limit)
    return {"messages": public_conversation_messages(messages), "failed_message_ui": failed_message_ui(session)}


@router.post('/{session_id}/failed-messages/{runner_id}')
async def failed_message_action(request: Request, session_id: str, body: FailedMessageAction,
                                runner_id: str = Path(min_length=1, max_length=128)):
    from src.api.web_subject import owned_web_session
    from src.services.chat_failed_messages import update_failed_message_ui
    if (body.action == 'retry') != (body.client_request_id is not None):
        raise HTTPException(422, 'INVALID_FAILED_MESSAGE_ACTION')
    session = await asyncio.to_thread(owned_web_session, request.headers.get('Authorization', ''),
                                      request.headers.get('X-Tenant-Id'), session_id)
    await asyncio.to_thread(update_failed_message_ui, session, runner_id, body.action, body.client_request_id)
    return {'success': True}


@router.post("/{session_id}/messages")
async def create_message(request: Request, session_id: str, body: CreateMessageRequest):
    """添加消息到会话"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    message = MessageDB.create(session_id, body.role, body.content, body.metadata)
    if message:
        return message
    raise HTTPException(status_code=500, detail="创建消息失败")


# ============== 会话记录相关API ==============

@router.get("/{session_id}/records")
async def list_session_records(request: Request, session_id: str, limit: int = 100):
    """获取会话的所有记录（每次对话的详情）"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    records = ChatRecordDB.list_by_session(session_id, limit)
    return {"records": records}


@router.get("/{session_id}/token-usage")
async def get_session_token_usage(request: Request, session_id: str):
    """获取会话的总token消耗"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    token_usage = ChatRecordDB.get_total_token_by_session(session_id)
    return {
        "session_id": session_id,
        "total_tokens": token_usage["total_tokens"],
        "prompt_tokens": token_usage["prompt_tokens"],
        "completion_tokens": token_usage["completion_tokens"]
    }


@router.get("/{session_id}/records/{record_id}")
async def get_session_record(request: Request, session_id: str, record_id: str):
    """获取指定的会话记录详情"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")

    session = SessionDB.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    if session["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="无权访问此会话")

    record = ChatRecordDB.get_by_id(record_id)
    if not record:
        raise HTTPException(status_code=404, detail="记录不存在")

    if record["session_id"] != session_id:
        raise HTTPException(status_code=404, detail="记录不存在于该会话")

    return record
