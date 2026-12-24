"""wechat_rpa 绑定管理后台 API（M5，设计 §4.1/§4.2 + §5.3）。

绑定详情（心跳状态/告警态/风控快照）、监控对象 chat_id 回填候选清单、出站记录、
低置信草稿确认/丢弃、token 轮换、状态机流转。归属 /api/saas/channels 前缀下，
鉴权与租户隔离同 channel_config.py（require_admin + tenant 校验）。

连接器侧接口（inbound/outbound/heartbeat）在 src/saas/api/wechat_rpa.py，勿混。
"""

from typing import Any, Dict

from fastapi import APIRouter, Request
from loguru import logger

from src.api.api_errors import ApiError
from src.core.cache_utils import CacheKeys, delete_cached, get_cached
from src.channels.wechat_rpa import rate_limit
from src.channels.wechat_rpa.alerts import load_state
from src.saas.api.tenant_auth import require_admin
from src.saas.db.channel_config_db import ChannelConfigDB
from src.saas.models.enums import BehaviorAction, BehaviorResourceType
from src.services.behavior_log import audit_action


router = APIRouter(prefix="/api/saas/channels/wechat-rpa", tags=["微信RPA绑定管理"])

CHANNEL_TYPE = "wechat_rpa"

# 状态机流转表（设计 §4.2）：draft→pending（启用）→active（首次心跳自动）→
# disabled（停用）→pending（重新启用）；删除走 DELETE 渠道配置接口
STATUS_TRANSITIONS = {
    "submit": {"from": ("draft",), "to": "pending"},
    "disable": {"from": ("pending", "active", "enabled", "verified", ""), "to": "disabled"},
    "enable": {"from": ("disabled",), "to": "pending"},   # 重启后等首次心跳核对
}


def _load_own_bind(request: Request, config_id: str) -> Dict[str, Any]:
    admin = require_admin(request)
    row = ChannelConfigDB.get_by_id(config_id)
    if not row or row.get("channel_type") != CHANNEL_TYPE:
        raise ApiError(status_code=404, error="绑定不存在", error_code="not_found")
    if row.get("tenant_id") != admin["tenant_id"]:
        raise ApiError(status_code=403, error="无权操作此绑定", error_code="forbidden")
    row["_admin"] = admin
    return row


def _hb_snapshot(bind_id: str) -> Dict[str, Any]:
    snap = get_cached(CacheKeys.WECHAT_RPA_HEARTBEAT, bind_id)
    return snap if isinstance(snap, dict) else {}


@router.get("/{config_id}/detail")
async def binding_detail(config_id: str, request: Request):
    """绑定详情：状态/心跳/告警态/风控快照（绑定配置本体走既有渠道配置列表接口）。"""
    row = _load_own_bind(request, config_id)
    config = row.get("config") or {}
    snap = _hb_snapshot(config_id)
    state = load_state(config_id)
    rate = rate_limit.rate_snapshot(config_id)
    return {
        "success": True,
        "binding": {
            "config_id": config_id,
            "name": row.get("name") or "",
            "status": row.get("status") or "active",
            "subagent_type": row.get("subagent_type") or "",
            "account_name": config.get("account_name") or "",
            "account_wxid": config.get("account_wxid") or "",
            "selkies_endpoint": config.get("selkies_endpoint") or "",
            "trigger_mode": config.get("trigger_mode") or "mention_or_business",
            "rate_profile": config.get("rate_profile") or "default",
            "monitored_targets": config.get("monitored_targets") or [],
            "sensitive_words": list(config.get("sensitive_words") or []),
        },
        "heartbeat": {
            "online": bool(snap.get("wechat_online")),
            "last_seen": snap.get("ts"),
            "connector_version": snap.get("connector_version"),
            "reported_account_name": snap.get("account_name"),
            "monitor": snap.get("monitor") or {},
            "pending_buffer": snap.get("pending_buffer"),
        },
        "alerts": {
            alert: {"since": info.get("since"), "reason": info.get("reason")}
            for alert, info in (state.get("alerts") or {}).items()
        },
        "rate": rate,
    }


@router.get("/{config_id}/recent-chats")
async def recent_chats(config_id: str, request: Request):
    """心跳上报的近期会话候选清单（chat_id 回填数据源，随心跳刷新 TTL 600s）。"""
    _load_own_bind(request, config_id)
    cached = get_cached(CacheKeys.WECHAT_RPA_RECENT_CHATS, config_id)
    chats = cached if isinstance(cached, list) else []
    return {"success": True, "chats": chats, "stale": not chats}


@router.get("/{config_id}/outbound")
async def outbound_records(config_id: str, request: Request, limit: int = 50):
    """出站记录（含全部状态：pending/sent/failed/expired/suppressed/discarded）。"""
    _load_own_bind(request, config_id)
    from src.db.database import get_db_connection
    limit = max(1, min(int(limit), 200))
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT outbound_id, target_id, chat_type, kind, status, verified, error,"
            " text, metadata, expire_at, created_at, sent_at, acked_at"
            " FROM wechat_rpa_outbound WHERE bind_id = %s"
            " ORDER BY id DESC LIMIT %s", (config_id, limit))
        _COLS = ("outbound_id", "target_id", "chat_type", "kind", "status", "verified",
                 "error", "text", "metadata", "expire_at", "created_at", "sent_at", "acked_at")
        items = []
        for r in cur.fetchall():
            # 游标可能为 dict 行（DictCursor）或 tuple 行——统一按列名取值
            row = r if isinstance(r, dict) else dict(zip(_COLS, r))
            metadata = row["metadata"] if isinstance(row["metadata"], dict) else {}
            if isinstance(metadata, str):
                import json as _json
                try:
                    metadata = _json.loads(metadata)
                except ValueError:
                    metadata = {}
            items.append({
                "outbound_id": row["outbound_id"],
                "target_id": row["target_id"],
                "chat_type": row["chat_type"],
                "kind": row["kind"],
                "status": row["status"],
                "verified": bool(row["verified"]),
                "error": row["error"],
                "text": row["text"],
                "draft_reason": metadata.get("draft_reason") or "",
                "expire_at": str(row["expire_at"]) if row["expire_at"] else None,
                "created_at": str(row["created_at"]) if row["created_at"] else None,
                "sent_at": str(row["sent_at"]) if row["sent_at"] else None,
                "acked_at": str(row["acked_at"]) if row["acked_at"] else None,
            })
    return {"success": True, "items": items}


@router.get("/{config_id}/drafts")
async def draft_list(config_id: str, request: Request):
    """低置信/敏感域人工草稿列表（metadata.draft 非空且仍 pending，连接器不可见）。"""
    _load_own_bind(request, config_id)
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT outbound_id, target_id, chat_type, text, metadata, expire_at, created_at"
            " FROM wechat_rpa_outbound"
            " WHERE bind_id = %s AND status = 'pending'"
            "   AND metadata IS NOT NULL AND metadata::jsonb->>'draft' IS NOT NULL"
            " ORDER BY id DESC LIMIT 100", (config_id,))
        _COLS = ("outbound_id", "target_id", "chat_type", "text", "metadata",
                 "expire_at", "created_at")
        items = []
        for r in cur.fetchall():
            # 游标可能为 dict 行（DictCursor）或 tuple 行——统一按列名取值
            row = r if isinstance(r, dict) else dict(zip(_COLS, r))
            metadata = row["metadata"] if isinstance(row["metadata"], dict) else {}
            if isinstance(metadata, str):
                import json as _json
                try:
                    metadata = _json.loads(metadata)
                except ValueError:
                    metadata = {}
            items.append({
                "outbound_id": row["outbound_id"],
                "target_id": row["target_id"],
                "chat_type": row["chat_type"],
                "text": row["text"],
                "draft_reason": metadata.get("draft_reason") or "",
                "expire_at": str(row["expire_at"]) if row["expire_at"] else None,
                "created_at": str(row["created_at"]) if row["created_at"] else None,
            })
    return {"success": True, "items": items}


@router.post("/{config_id}/drafts/{outbound_id}/confirm")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.CONFIG, id_arg="config_id")
async def draft_confirm(config_id: str, outbound_id: int, request: Request):
    """人工确认草稿发送：清除 draft 标记回到 pending，连接器下一轮轮询取走。"""
    _load_own_bind(request, config_id)
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE wechat_rpa_outbound"
            " SET metadata = jsonb_set(metadata - 'draft' - 'draft_reason',"
            "                         '{confirmed_by_manual}', 'true')"
            " WHERE outbound_id = %s AND bind_id = %s AND status = 'pending'"
            "   AND metadata::jsonb->>'draft' IS NOT NULL",
            (outbound_id, config_id))
        updated = cur.rowcount
        conn.commit()
    if not updated:
        raise ApiError(status_code=404, error="草稿不存在或已处理", error_code="not_found")
    return {"success": True, "updated": updated}


@router.post("/{config_id}/drafts/{outbound_id}/discard")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.CONFIG, id_arg="config_id")
async def draft_discard(config_id: str, outbound_id: int, request: Request):
    """丢弃草稿：status=discarded（连接器轮询只取 pending，不影响其他记录）。"""
    _load_own_bind(request, config_id)
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE wechat_rpa_outbound SET status = 'discarded'"
            " WHERE outbound_id = %s AND bind_id = %s AND status = 'pending'"
            "   AND metadata::jsonb->>'draft' IS NOT NULL",
            (outbound_id, config_id))
        updated = cur.rowcount
        conn.commit()
    if not updated:
        raise ApiError(status_code=404, error="草稿不存在或已处理", error_code="not_found")
    return {"success": True, "updated": updated}


@router.post("/{config_id}/rotate-token")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.CONFIG, id_arg="config_id")
async def rotate_token(config_id: str, request: Request):
    """轮换连接器 token：新明文仅本次响应返回一次；旧 token 失效窗口 ≤ 绑定缓存 TTL（60s）。"""
    _load_own_bind(request, config_id)
    from src.saas.api.channel_config import _generate_connector_token
    token_plain, token_hash = _generate_connector_token()
    ChannelConfigDB.update_config_field(config_id, "connector_token_hash", token_hash)
    delete_cached(CacheKeys.WECHAT_RPA_BIND_CONFIG, config_id)
    return {"success": True, "connector_token_plaintext": token_plain}


@router.post("/{config_id}/status")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.CONFIG, id_arg="config_id")
async def status_transition(config_id: str, request: Request):
    """绑定状态机流转：action = submit（草稿→待连接）/ disable（停用）/ enable（重新启用）。"""
    row = _load_own_bind(request, config_id)
    body = await request.json()
    action = str(body.get("action") or "").strip()
    rule = STATUS_TRANSITIONS.get(action)
    if not rule:
        raise ApiError(status_code=400, error=f"不支持的流转操作: {action}", error_code="invalid_params")
    current = row.get("status") or "active"
    if current not in rule["from"]:
        raise ApiError(status_code=409, error=f"当前状态 {current} 不允许执行 {action}", error_code="invalid_params")
    target = rule["to"]
    if action == "enable":
        # 重新启用前校验群唯一性（停用期间群可能被其他绑定占用）
        from src.saas.api.channel_config import _validate_wechat_rpa_target_uniqueness
        _validate_wechat_rpa_target_uniqueness(row["tenant_id"], config_id, row.get("config") or {})
    if not ChannelConfigDB.set_status(config_id, target):
        raise ApiError(status_code=500, error="状态更新失败", error_code="internal_error")
    delete_cached(CacheKeys.WECHAT_RPA_BIND_CONFIG, config_id)
    logger.info("wechat_rpa 绑定状态流转 bind=%s %s->%s (by %s)",
                config_id, current, target, row["_admin"].get("user_id"))
    return {"success": True, "status": target}
