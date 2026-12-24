"""wechat_rpa 绑定管理后台 API（M5，设计 §4.1/§4.2 + §5.3）。

绑定详情（心跳状态/告警态/风控快照）、监控对象 chat_id 回填候选清单、出站记录、
token 轮换、状态机流转。归属 /api/saas/channels 前缀下，
鉴权与租户隔离同 channel_config.py（require_admin + tenant 校验）。
「低置信/敏感词人工草稿」功能已按产品裁决移除（2026-12-24）。

连接器侧接口（inbound/outbound/heartbeat）在 src/saas/api/wechat_rpa.py，勿混。
"""

import time
from typing import Any, Dict

from fastapi import APIRouter, Request
from loguru import logger

from src.api.api_errors import ApiError
from src.core.cache_utils import CacheKeys, delete_cached, get_cached, set_cached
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
                "expire_at": str(row["expire_at"]) if row["expire_at"] else None,
                "created_at": str(row["created_at"]) if row["created_at"] else None,
                "sent_at": str(row["sent_at"]) if row["sent_at"] else None,
                "acked_at": str(row["acked_at"]) if row["acked_at"] else None,
            })
    return {"success": True, "items": items}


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


# ============== 掉线期登录二维码（断联通知附件，2026-12-24）==============

# 断联通知里的扫码直链票据 TTL：二维码本体随心跳持续刷新（Redis TTL 180s），
# 票据有效期须覆盖「通知发出 → 客户点开」的间隔（IM 通知可能积压数分钟后才看），
# 与通知文本中的有效期提示保持一致
LOGIN_QR_TICKET_TTL_SECONDS = 3600


def _admin_or_ticket(request: Request, row: Dict[str, Any]) -> None:
    """require_admin（绑定归属校验）或下载票据兜底（middleware 已验签，
    此处只核对票据租户与绑定归属一致）。"""
    from fastapi import HTTPException as _HTTPException
    try:
        _load_own_bind(request, row["config_id"])
        return
    except (_HTTPException, ApiError):
        pass
    from src.core.download_ticket import payload_is_admin
    payload = getattr(request.state, "ticket_payload", None)
    if payload_is_admin(payload) and payload.get("tenant_id") == row.get("tenant_id"):
        return
    raise ApiError(status_code=403, error="无权访问此绑定的登录二维码",
                   error_code="forbidden")


@router.get("/{config_id}/login-qr")
async def login_qr(config_id: str, request: Request):
    """掉线期登录二维码 PNG 直出（管理员认证或下载票据）。

    断联通知（account_offline）附的扫码直链指向本端点：管理员认证访问供
    绑定详情页 <img> 使用；通知外发场景用 login-qr_ticket 换票据直链
    （IM 内置浏览器/新窗口无法携带认证 header）。二维码由连接器心跳在
    wechat_online=false 时持续刷新（Redis TTL 180s），已过期/连接器也离线
    时返回 404——通知文本须说明「过期请稍后再试或打开 selkies 网页扫码」。
    """
    row = ChannelConfigDB.get_by_id(config_id)
    if not row or row.get("channel_type") != CHANNEL_TYPE:
        raise ApiError(status_code=404, error="绑定不存在", error_code="not_found")
    _admin_or_ticket(request, row)
    cached = get_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, config_id)
    png_b64 = cached.get("png_b64") if isinstance(cached, dict) else ""
    if not png_b64:
        raise ApiError(status_code=404, error="登录二维码不可用（已过期或连接器未上报）",
                       error_code="login_qr_unavailable")
    import base64 as _b64
    from fastapi import Response
    png = _b64.b64decode(png_b64)
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "no-store"})


@router.post("/{config_id}/login-qr_ticket")
async def login_qr_ticket(config_id: str, request: Request):
    """签发登录二维码票据直链（管理员认证）。"""
    from src.core.download_ticket import issue_download_ticket
    admin = require_admin(request)
    row = ChannelConfigDB.get_by_id(config_id)
    if not row or row.get("channel_type") != CHANNEL_TYPE:
        raise ApiError(status_code=404, error="绑定不存在", error_code="not_found")
    if row.get("tenant_id") != admin.get("tenant_id"):
        raise ApiError(status_code=403, error="无权操作此绑定", error_code="forbidden")
    path = f"/api/saas/channels/wechat-rpa/{config_id}/login-qr"
    ticket = issue_download_ticket(path, row.get("tenant_id"), admin.get("user_id"),
                                   admin.get("role"),
                                   ttl_seconds=LOGIN_QR_TICKET_TTL_SECONDS)
    return {"success": True, "ticket": ticket,
            "expires_in": LOGIN_QR_TICKET_TTL_SECONDS}


@router.post("/{config_id}/logout-relogin")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.CONFIG, id_arg="config_id")
async def logout_relogin(config_id: str, request: Request):
    """漂移恢复「退出并重新登录」：置连接器指令信箱（心跳响应下发，读即删）。

    连接器 RPA 退出当前登录账号 → 登录窗出现 → 掉线态心跳抓登录二维码上报
    → 本页二维码卡与断联通知出示二维码 → 用绑定的微信扫码恢复，漂移清除。
    连接器离线期间指令 TTL 600s 兜底过期，恢复后需重新触发。
    """
    _load_own_bind(request, config_id)
    from src.core.cache_utils import CacheKeys, get_cached, set_cached
    existing = get_cached(CacheKeys.WECHAT_RPA_CMD, config_id)
    if isinstance(existing, dict) and existing.get("action") == "logout_relogin":
        return {"success": True, "already_pending": True,
                "message": "退出指令已在途（等待连接器心跳拉取，约 1 分钟）"}
    set_cached(CacheKeys.WECHAT_RPA_CMD, config_id, value={
        "action": "logout_relogin",
        "ts": int(time.time()),
    }, ttl=600)
    logger.info("wechat_rpa 漂移恢复指令已置入 bind=%s (by %s)",
                config_id, require_admin(request).get("user_id"))
    return {"success": True, "already_pending": False,
            "message": "退出指令已下发：连接器将在 1 分钟内退出当前账号，"
                       "随后本页与断联通知将出示登录二维码"}
