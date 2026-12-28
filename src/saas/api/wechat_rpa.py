"""微信 RPA 渠道连接器接口（设计 §5）。

形态对齐 wecom_kf callback：入站带鉴权批量 POST，出站轮询 + ACK，心跳 60s。
入站同步收口（评审定版 2026-12-22）：鉴权 → Redis SETNX 幂等预检 → 同步批量落库
→ create_task 后台判定/回答。无队列、无消费 worker（渠道纪律：不新增专用投递管线）。
"""

import asyncio
import datetime
import json
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request
from loguru import logger

from src.core.cache_utils import CacheKeys, delete_cached, get_cached, redis_client, set_cached
from src.core.temp_logger import tlog
from src.models.message import ChannelType
from src.saas.db.channel_config_db import ChannelConfigDB

router = APIRouter(prefix="/api/channels/wechat_rpa", tags=["微信RPA渠道"])

CHANNEL_TYPE = ChannelType.WECHAT_RPA.value
BIND_CONFIG_CACHE_TTL = 60      # 绑定配置缓存 TTL 上界 = 心跳间隔（设计 §4.1）
IDEMPOTENT_TTL = 300            # Redis 幂等预检 TTL（DB 主键为最终防线）
RECENT_CHATS_TTL = 600
HEARTBEAT_TTL = 300
MAX_BATCH = 100                 # 单批硬上限（与连接器配置一致）
REPLY_POLL_LIMIT_MAX = 20
LOGIN_QR_TTL = 180              # 掉线期登录二维码缓存 TTL（> 心跳间隔 60s，随心跳刷新）
LOGIN_QR_MAX_B64_CHARS = 20000  # 与连接器 login_qr.MAX_QR_B64_CHARS 一致（重渲 QR 约 2-4KB）

# 媒体支持（M2，设计 §3.1）：入站 media 字段解码上限与类型白名单
MEDIA_MAX_BYTES = 10 * 1024 * 1024
MEDIA_TYPES = ("image", "voice")
# 图片输出下发上限（M3，设计 §3.4）：单条 media_b64 ≤10MB
IMAGE_OUT_MAX_BYTES = 10 * 1024 * 1024

_IMAGE_MIME_BY_EXT = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "gif": "image/gif",
}
_VOICE_MIME_BY_EXT = {
    "wav": "audio/wav", "amr": "audio/amr", "mp3": "audio/mpeg",
    "silk": "audio/silk", "ogg": "audio/ogg",
}


def _guess_media_mime(media_type: str, filename: str) -> str:
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    table = _IMAGE_MIME_BY_EXT if media_type == "image" else _VOICE_MIME_BY_EXT
    return table.get(ext) or ("image/jpeg" if media_type == "image" else "audio/wav")


def _decode_media_payload(media: Any) -> Optional[Dict[str, Any]]:
    """解析连接器上报的 media 载荷：类型白名单 + base64 解码 + 10MB 上限。

    非法/超限返回 None（调用方降级占位落库，不阻塞消息）。
    """
    if not isinstance(media, dict):
        return None
    media_type = str(media.get("media_type") or "").strip().lower()
    if media_type not in MEDIA_TYPES:
        return None
    data_b64 = media.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64:
        return None
    import base64 as _b64
    try:
        raw = _b64.b64decode(data_b64, validate=False)
    except Exception:
        return None
    if not raw or len(raw) > MEDIA_MAX_BYTES:
        return None
    return {
        "media_type": media_type,
        "raw": raw,
        "filename": str(media.get("filename") or "")[:128],
    }


def _persist_media_file(tenant_id: str, user_id: str, decoded: Dict[str, Any]) -> Dict[str, Any]:
    """媒体字节落盘租户 conversation 目录（存储规范：{prefix}_{uuid12}.{ext}）。

    图片另经 ImageRegistry 登记拿跨轮 file_id（source=user_upload，usage=attachment
    ——cleanup_temp 不清 attachment 用途；Redis 索引过期后 worker 侧有磁盘兜底）。
    失败抛异常，由调用方降级占位落库。
    """
    import os
    import uuid as _uuid

    from src.core.storage import ensure_tenant_storage_dir, get_tenant_storage_path

    media_type = decoded["media_type"]
    raw = decoded["raw"]
    filename = decoded["filename"]
    ext = (filename.rsplit(".", 1)[-1].lower() if "." in filename else "")
    if media_type == "image":
        ext = ext if ext in _IMAGE_MIME_BY_EXT else "jpg"
        prefix = "wrc_img"
    else:
        ext = ext if ext in _VOICE_MIME_BY_EXT else "wav"
        prefix = "wrc_voice"
    ensure_tenant_storage_dir(tenant_id, "conversation")
    file_path = get_tenant_storage_path(
        tenant_id, "conversation", "%s_%s.%s" % (prefix, _uuid.uuid4().hex[:12], ext))
    with open(file_path, "wb") as f:
        f.write(raw)
    info = {
        "media_type": media_type,
        "file_path": file_path,
        "file_size": len(raw),
        "filename": filename or ("%s.%s" % (prefix, ext)),
        "mime_type": _guess_media_mime(media_type, filename),
    }
    if media_type == "image":
        from src.core.image_asset import get_image_registry
        ref = get_image_registry().register_sync(
            source_path=file_path, tenant_id=tenant_id, user_id=user_id or None,
            display_name=info["filename"], source="user_upload", usage="attachment",
            source_ref="wechat_rpa_inbound", move=False)
        info["file_id"] = ref.file_id
    return info


def _store_login_qr(bind_id: str, body: dict, wechat_online: bool) -> None:
    """心跳携带的掉线期登录二维码落 Redis（wrc_qr:{bind_id}）。

    在线即删（连接器不携带后旧图随 TTL 自然过期，主动删保证通知侧拿不到
    已恢复账号的陈旧二维码）；非法载荷（超限/非 base64 PNG）拒绝且不影响
    心跳快照落库。"""
    try:
        if wechat_online:
            delete_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, bind_id)
            return
        login_qr = body.get("login_qr")
        if not isinstance(login_qr, dict):
            return
        png_b64 = str(login_qr.get("png_b64") or "")
        if not png_b64 or len(png_b64) > LOGIN_QR_MAX_B64_CHARS:
            logger.warning("wechat_rpa 心跳登录二维码载荷非法（超限/为空）bind=%s", bind_id)
            return
        import base64 as _b64
        decoded = _b64.b64decode(png_b64, validate=False)
        if not decoded.startswith(b"\x89PNG"):
            logger.warning("wechat_rpa 心跳登录二维码非 PNG bind=%s", bind_id)
            return
        set_cached(CacheKeys.WECHAT_RPA_LOGIN_QR, bind_id, value={
            "png_b64": png_b64,
            "source": str(login_qr.get("source") or "")[:32],
            "ts": int(time.time()),
        }, ttl=LOGIN_QR_TTL)
        logger.debug("wechat_rpa 掉线期登录二维码已刷新 bind=%s source=%s",
                     bind_id, login_qr.get("source") or "")
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 心跳登录二维码落库失败 bind=%s", bind_id)


class _AuthError(HTTPException):
    pass


def _bearer_token(request: Request) -> str:
    auth = request.headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        raise _AuthError(status_code=401, detail="缺少 Bearer token")
    return auth[7:].strip()


def _load_bind(bind_id: str, token: str) -> Dict[str, Any]:
    """绑定配置加载（进程内短缓存 TTL≤心跳间隔）+ token 哈希比对。"""
    cache_key_parts = (bind_id,)
    cached = get_cached(CacheKeys.WECHAT_RPA_BIND_CONFIG, *cache_key_parts)
    if cached is not None:
        row = cached
    else:
        row = ChannelConfigDB.get_by_id(bind_id)
        if not row or row.get("channel_type") != CHANNEL_TYPE:
            raise _AuthError(status_code=404, detail="绑定不存在")
        # 只缓存鉴权所需最小字段，避免整行（含敏感字段）驻留 Redis
        row = {
            "config_id": row.get("config_id"),
            "tenant_id": row.get("tenant_id"),
            "subagent_type": row.get("subagent_type"),
            "status": row.get("status"),
            "config": row.get("config") or {},
        }
        set_cached(CacheKeys.WECHAT_RPA_BIND_CONFIG, *cache_key_parts,
                   value=row, ttl=BIND_CONFIG_CACHE_TTL)
    from src.channels.wechat_rpa.pipeline import verify_connector_token
    if not verify_connector_token(row.get("config") or {}, token):
        raise _AuthError(status_code=401, detail="token 校验失败")
    if row.get("status") in ("disabled", "deleted", "draft"):
        raise _AuthError(status_code=403, detail="绑定未启用")
    return row


# 连接器可连接的状态（pending=待连接：token 已下发、等首次心跳核对后转 active）
_CONNECTABLE_STATUSES = (None, "", "active", "enabled", "verified", "pending")


def _require_enabled(row: Dict[str, Any]) -> None:
    if row.get("status") not in _CONNECTABLE_STATUSES:
        raise _AuthError(status_code=403, detail="绑定未启用")


def _expire_epoch(value) -> Optional[int]:
    """expire_at → 绝对 epoch 秒（在 api 进程内按本地时区解释，与入队侧同基准）。

    兼容 psycopg datetime 对象 / 字符串 / 已是 epoch 三种形态；None=不限期。
    """
    if not value:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, datetime.datetime):
        return int(value.timestamp())
    try:
        return int(datetime.datetime.strptime(str(value)[:19],
                                              "%Y-%m-%d %H:%M:%S").timestamp())
    except ValueError:
        return None


# ============== 绑定详情（连接器自举首拉，设计 §3.5）==============

@router.get("/bind/{bind_id}")
async def get_bind_detail(bind_id: str, request: Request):
    row = _load_bind(bind_id, _bearer_token(request))
    config = row.get("config") or {}
    return {
        "bind_id": bind_id,
        "status": row.get("status") or "active",
        "tenant_id": row.get("tenant_id"),
        "config": {
            "monitored_targets": config.get("monitored_targets") or [],
            "trigger_mode": config.get("trigger_mode") or "mention_or_business",
            "rate_profile": config.get("rate_profile") or "default",
            "selkies_endpoint": config.get("selkies_endpoint") or "",
            "account_wxid": config.get("account_wxid") or "",
            "account_name": config.get("account_name") or "",
        },
        "poll_interval_sec": config.get("poll_interval_sec") or 60,
    }


# ============== 入站上报（同步收口，设计 §5.4）==============

def _parse_inbound_message(raw: Any, bind_id: str) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    client_msg_id = str(raw.get("client_msg_id") or "").strip()
    target_id = str(raw.get("target_id") or "").strip()
    text = raw.get("text")
    if not client_msg_id or not target_id or text is None:
        return None
    if len(client_msg_id) > 256 or not isinstance(text, str):
        return None
    msg = dict(raw)
    msg["client_msg_id"] = client_msg_id
    msg["target_id"] = target_id
    return msg


def _persist_batch(row: Dict[str, Any], bind_id: str, batch_id: str,
                   messages: List[Dict[str, Any]]) -> tuple:
    """同步落库：channel_sessions（session 组装）+ channel_messages + channel_message_dedup。

    幂等键映射（设计 §5.1）：client_msg_id → channel_message_dedup 主键列 message_id。
    channel_messages.message_id 用平台格式（msg_），client_msg_id 存 metadata。
    返回 (accepted_ids, duplicates_count)。
    """
    from src.channels.session import channel_session_manager
    from src.db.database import get_db_connection

    tenant_id = row.get("tenant_id") or ""
    subagent_id = row.get("subagent_type") or ""
    config = row.get("config") or {}
    account_wxid = config.get("account_wxid") or ""

    accepted: List[Dict[str, Any]] = []
    duplicates = 0
    sessions_cache: Dict[str, Dict[str, Any]] = {}
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    with get_db_connection() as conn:
        cur = conn.cursor()
        for msg in messages:
            client_msg_id = msg["client_msg_id"]
            # 批内 dedup（同批重复条目）
            if any(a["client_msg_id"] == client_msg_id for a in accepted):
                duplicates += 1
                continue
            chat_type, chat_id = _resolve_target(msg["target_id"])
            # 会话组装：群聊 user_id=绑定账号 wxid（会话归属=绑定账号视角，设计 §6）；
            # 单聊填对端用户。渠道表分离规则：只写 channel_sessions/channel_messages。
            session_user_id = account_wxid if chat_type == "group" else chat_id
            cache_key = (chat_id, session_user_id)
            if cache_key not in sessions_cache:
                sessions_cache[cache_key] = channel_session_manager.get_or_create_session(
                    channel_type=CHANNEL_TYPE,
                    channel_user_id=session_user_id,
                    tenant_id=tenant_id,
                    channel_chat_id=chat_id,
                    subagent_id=subagent_id,
                    metadata={"bind_id": bind_id, "target_id": msg["target_id"],
                              "chat_type": chat_type},
                )
            session = sessions_cache[cache_key]
            session_id = session["session_id"]
            cur.execute(
                "INSERT INTO channel_message_dedup (message_id, created_at)"
                " VALUES (%s, %s) ON CONFLICT (message_id) DO NOTHING",
                (client_msg_id, time.time()))
            if cur.rowcount == 0:
                duplicates += 1
                continue
            message_id = "msg_%s" % uuid.uuid4().hex[:16]
            metadata = {
                "client_msg_id": client_msg_id,
                "bind_id": bind_id,
                "batch_id": batch_id,
                "target_id": msg["target_id"],
                "chat_type": chat_type,
                "chat_id": chat_id,
                "sender_wxid": msg.get("sender_wxid") or "",
                "sender_name": msg.get("sender_name") or "",
                "at_self": bool(msg.get("at_self")),
                "source_msg_ts": msg.get("msg_ts"),
            }
            # 媒体支持（M2，设计 §3.1）：有 media 时落盘 conversation 目录，
            # message_type 落 image/voice，metadata 记 file_path/file_id（图片经
            # ImageRegistry 登记）。落盘/登记失败降级为占位落库（message_type=text
            # + dropped 标记），不阻塞消息判定。
            media_info: Optional[Dict[str, Any]] = None
            raw_media = msg.get("media")
            if raw_media:
                decoded = _decode_media_payload(raw_media)
                if decoded is None:
                    metadata["media"] = {
                        "media_type": str(
                            raw_media.get("media_type") or "")[:32] if isinstance(raw_media, dict) else "?",
                        "dropped": True,
                        "reason": "invalid_or_oversize",
                    }
                else:
                    try:
                        media_info = _persist_media_file(tenant_id, session_user_id, decoded)
                        metadata["media"] = media_info
                    except Exception:
                        logger.opt(exception=True).error(
                            "wechat_rpa 入站媒体落盘失败 bind=%s msg=%s", bind_id, client_msg_id)
                        metadata["media"] = {
                            "media_type": decoded["media_type"],
                            "dropped": True,
                            "reason": "persist_failed",
                        }
            if msg.get("voice_transcript"):
                # 微信自带语音转写（连接器 protobuf f5.f2 直采），管线侧跳过 ASR
                metadata["voice_transcript"] = str(msg["voice_transcript"])[:2000]
            cur.execute(
                "INSERT INTO channel_messages"
                " (message_id, session_id, tenant_id, role, content, message_type, metadata,"
                "  created_at)"
                " VALUES (%s, %s, %s, 'user', %s, %s, %s, %s)"
                " ON CONFLICT (message_id) DO NOTHING",
                (message_id, session_id, tenant_id, msg.get("text") or "",
                 (media_info or {}).get("media_type") or "text",
                 json.dumps(metadata, ensure_ascii=False), now))
            cur.execute(
                "UPDATE channel_sessions SET last_message_at = %s, updated_at = %s"
                " WHERE session_id = %s", (now, now, session_id))
            accepted.append({
                "client_msg_id": client_msg_id,
                "message_id": message_id,
                "session_id": session_id,
                "chat_id": chat_id,
                "chat_type": chat_type,
                "session_user_id": session_user_id,
                "text": msg.get("text") or "",
                "sender_name": msg.get("sender_name") or "",
                "sender_wxid": msg.get("sender_wxid") or "",
                "at_self": bool(msg.get("at_self")),
                "target_id": msg["target_id"],
                "media": media_info,
                "voice_transcript": metadata.get("voice_transcript"),
            })
        conn.commit()
    return accepted, duplicates


def _resolve_target(target_id: str) -> tuple:
    from src.channels.wechat_rpa.pipeline import resolve_chat_id
    return resolve_chat_id(target_id)


@router.post("/inbound/{bind_id}")
async def inbound(bind_id: str, request: Request):
    body = await request.json()
    row = _load_bind(bind_id, _bearer_token(request))
    _require_enabled(row)
    batch_id = str(body.get("batch_id") or "")
    raw_messages = body.get("messages") or []
    if not batch_id or not isinstance(raw_messages, list):
        raise HTTPException(status_code=400, detail="batch_id 与 messages 必填")
    if len(raw_messages) > MAX_BATCH:
        raise HTTPException(status_code=400, detail="单批超过 %d 条" % MAX_BATCH)
    messages = [m for m in (_parse_inbound_message(r, bind_id) for r in raw_messages) if m]
    # 零成本粗筛（设计 §6.4）：self_message（机器人自己的回复被监控器读回）
    # 不入库不判定——防回复自环（lan-72 实测）；粗筛命中按 duplicates 口径回报
    from src.channels.wechat_rpa.pipeline import coarse_filter
    _cfg = row.get("config") or {}
    _pre_filter = len(messages)
    messages = [m for m in messages
                if not coarse_filter(m, _cfg.get("account_wxid") or "",
                                     _cfg.get("account_name") or "")]
    coarse_skipped = _pre_filter - len(messages)
    # 批次原始报文 tlog（设计 §5.1，排查用；INFO 纪律：主日志 DEBUG）
    tlog("wechat_rpa入站", "batch={batch} bind={bind} count={count}",
         batch=batch_id[:64], bind=bind_id, count=len(messages))
    logger.debug("wechat_rpa inbound bind=%s batch=%s count=%s", bind_id, batch_id, len(messages))

    # Redis SETNX 幂等预检（DB 主键为最终防线）；Redis 不可用时降级跳过预检
    pre_passed: List[Dict[str, Any]] = []
    pre_dups = 0
    for msg in messages:
        key = redis_client.make_key(CacheKeys.WECHAT_RPA_IDEMPOTENT,
                                    "%s:%s" % (bind_id, msg["client_msg_id"]))
        if redis_client.set_nx(key, 1, ex=IDEMPOTENT_TTL):
            pre_passed.append(msg)
        else:
            pre_dups += 1
    messages = pre_passed

    if messages:
        # 落库失败时回滚 SETNX 预检键：否则连接器重试会被幂等预检吞掉（accepted=0
        # 但连接器视为已上报），消息在 SETNX→落库的失败窗口内被静默丢弃
        try:
            accepted, _db_dups = _persist_batch(row, bind_id, batch_id, messages)
        except Exception:
            for msg in messages:
                try:
                    delete_cached(CacheKeys.WECHAT_RPA_IDEMPOTENT,
                                  "%s:%s" % (bind_id, msg["client_msg_id"]))
                except Exception:
                    logger.warning("wechat_rpa inbound 幂等键回滚失败 bind=%s msg=%s",
                                   bind_id, msg.get("client_msg_id"))
            raise
        # duplicates = 预检去重 + 批内/DB 冲突未接受数
        duplicates = pre_dups + (len(messages) - len(accepted))
    else:
        accepted = []
        duplicates = pre_dups

    # 后台判定/回答（与既有渠道「立即 2xx + create_task」形态一致）
    tenant_id = row.get("tenant_id") or ""
    for msg in accepted:
        asyncio.create_task(_schedule_safe(row, msg, tenant_id))

    return {"accepted": len(accepted), "duplicates": duplicates + coarse_skipped}


async def _schedule_safe(row: Dict[str, Any], msg: Dict[str, Any], tenant_id: str) -> None:
    from src.channels.wechat_rpa.pipeline import schedule_judgment
    try:
        await schedule_judgment(row, msg, msg["session_id"], tenant_id,
                                msg["chat_id"], msg["chat_type"])
    except Exception:
        logger.opt(exception=True).error(
            "wechat_rpa 后台判定调度失败 bind=%s msg=%s", row.get("config_id"),
            msg.get("client_msg_id"))


# ============== 出站轮询与 ACK（设计 §5.2）==============

@router.get("/outbound/{bind_id}")
async def outbound_poll(bind_id: str, request: Request,
                        cursor: int = Query(0, ge=0),
                        limit: int = Query(5, ge=1, le=REPLY_POLL_LIMIT_MAX)):
    row = _load_bind(bind_id, _bearer_token(request))
    _require_enabled(row)
    from src.db.database import get_db_connection
    _COLS = ("id", "outbound_id", "target_id", "chat_type", "kind",
             "reply_to_client_msg_id", "text", "expire_at", "media_type", "media_b64")
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, outbound_id, target_id, chat_type, kind, reply_to_client_msg_id,"
            " text, expire_at, media_type, media_b64 FROM wechat_rpa_outbound"
            " WHERE bind_id = %s AND status = 'pending' AND id > %s"
            # draft 过滤保留为存量防线：人工草稿闸门已按产品裁决移除（2026-12-24），
            # 该条件保证任何遗留/恢复出的草稿行永不被连接器取走
            "   AND (metadata IS NULL OR metadata::jsonb->>'draft' IS NULL)"
            " ORDER BY id LIMIT %s",
            (bind_id, cursor, limit))
        items = []
        for r in cur.fetchall():
            # 游标可能为 dict 行（DictCursor）或 tuple 行——统一按列名取值
            if isinstance(r, dict):
                row = r
            else:
                row = dict(zip(_COLS, r))
            items.append({
                "outbound_id": row["outbound_id"] or row["id"],
                # 游标推进必须基于 serial id（轮询 WHERE id > cursor 同基准）。
                # 用 outbound_id 会在手工数据 outbound_id≠id 时把队列顶死：
                # cursor=900001 后 WHERE id > 900001 永远为空（2026-12-24 TC-07 踩坑）
                "_row_id": row["id"],
                "target_id": row["target_id"],
                "chat_type": row["chat_type"],
                "kind": row["kind"],
                "reply_to_client_msg_id": row["reply_to_client_msg_id"],
                "text": row["text"],
                # expire_at 在 api 进程内转绝对 epoch 秒（naive datetime.timestamp()
                # 按进程本地时区解释，与入队侧 time.localtime 同基准，恒一致）。
                # 不可用 extract(epoch from ...)：PG 对无时区 timestamp 按 UTC 解释，
                # 比本地时间快 8h；也不可下发原始时间串：连接器容器时区可能是 UTC，
                # 字符串解析同样歪 8h（2026-12-24 真机 TC-07 两次踩坑定版）
                "expire_at": _expire_epoch(row["expire_at"]),
                # 媒体支持（M3）：media_type=text|image；media_b64 仅图片条目携带
                # （≤10MB）；media_path 不下发（平台本地路径，仅审计用途）
                "media_type": row.get("media_type") or "text",
                "media_b64": row.get("media_b64"),
                "reference_msg": None,
            })
    # 游标基于 serial id（见上注释），_row_id 仅用于游标计算，不下发连接器
    next_cursor = items[-1]["_row_id"] if items else cursor
    for it in items:
        it.pop("_row_id", None)
    return {"cursor": next_cursor, "items": items}


@router.post("/outbound/{bind_id}/ack")
async def outbound_ack(bind_id: str, request: Request):
    row = _load_bind(bind_id, _bearer_token(request))
    body = await request.json()
    results = body.get("results") or []
    if not isinstance(results, list):
        raise HTTPException(status_code=400, detail="results 必须为数组")
    from src.db.database import get_db_connection
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    updated = 0
    with get_db_connection() as conn:
        cur = conn.cursor()
        for r in results:
            if not isinstance(r, dict):
                continue
            oid = r.get("outbound_id")
            status = r.get("status")
            if not oid or status not in ("sent", "failed", "expired"):
                continue
            verified = 1 if r.get("verified") else 0
            sent_at = now if status == "sent" else None
            cur.execute(
                "UPDATE wechat_rpa_outbound SET status = %s, verified = %s, error = %s,"
                " sent_at = COALESCE(%s, sent_at), acked_at = %s"
                " WHERE outbound_id = %s AND bind_id = %s AND status = 'pending'",
                (status, verified, r.get("error"), sent_at, now, oid, bind_id))
            updated += cur.rowcount
        conn.commit()
    return {"ok": True, "updated": updated}


# ============== 心跳（设计 §5.3）==============

@router.post("/heartbeat/{bind_id}")
async def heartbeat(bind_id: str, request: Request):
    row = _load_bind(bind_id, _bearer_token(request))
    body = await request.json()
    config = row.get("config") or {}
    snapshot = {
        "ts": int(time.time()),
        "connector_version": body.get("connector_version"),
        "account_name": body.get("account_name"),
        "account_wxid": body.get("account_wxid"),
        "wechat_online": bool(body.get("wechat_online")),
        "monitor": body.get("monitor") or {},
        "sender": body.get("sender") or {},   # M5：发送 driver 观测（circuit_open 等），告警扫描消费
        "targets_status": body.get("targets_status") or [],
        "pending_buffer": body.get("pending_buffer"),
    }
    set_cached(CacheKeys.WECHAT_RPA_HEARTBEAT, bind_id, value=snapshot, ttl=HEARTBEAT_TTL)
    # 掉线期登录二维码（断联通知附件，2026-12-24）：连接器仅 wechat_online=false
    # 时随心跳携带；恢复在线主动删除（连接器不再携带后旧图随 TTL 自然过期，
    # 主动删保证通知侧不会拿到已恢复账号的陈旧二维码）
    _store_login_qr(bind_id, body, snapshot["wechat_online"])
    recent_chats = body.get("recent_chats") or []
    if isinstance(recent_chats, list):
        set_cached(CacheKeys.WECHAT_RPA_RECENT_CHATS, bind_id,
                   value=recent_chats[:100], ttl=RECENT_CHATS_TTL)
    # 配置漂移核对（设计 §4.2）：账号昵称与绑定配置不符 → 告警态，不自动回复
    drift = False
    expected_name = config.get("account_name")
    if expected_name and body.get("account_name") and body["account_name"] != expected_name:
        drift = True
        logger.warning("wechat_rpa 绑定配置漂移 bind=%s expected=%s got=%s",
                       bind_id, expected_name, body["account_name"])
        snapshot["config_drift"] = True
        set_cached(CacheKeys.WECHAT_RPA_HEARTBEAT, bind_id, value=snapshot, ttl=HEARTBEAT_TTL)
    disabled = row.get("status") not in _CONNECTABLE_STATUSES
    # 待连接（pending）首次心跳核对（设计 §4.2）：微信在线且账号昵称与绑定配置
    # 一致（或配置未填，首报回填）→ pending → active；漂移态保持 pending 等人工核对
    activated = False
    if row.get("status") == "pending" and snapshot["wechat_online"] and not drift:
        try:
            from src.saas.db.channel_config_db import ChannelConfigDB
            if not (config.get("account_name") or "").strip() and snapshot.get("account_name"):
                # 配置未填账号昵称：首报回填（此后作为漂移检测基准）
                ChannelConfigDB.update_config_field(row["config_id"], "account_name",
                                                    snapshot["account_name"])
            elif not (config.get("account_wxid") or "").strip() and snapshot.get("account_wxid"):
                ChannelConfigDB.update_config_field(row["config_id"], "account_wxid",
                                                    snapshot["account_wxid"])
            if ChannelConfigDB.set_status(row["config_id"], "active"):
                activated = True
                delete_cached(CacheKeys.WECHAT_RPA_BIND_CONFIG, bind_id)
                logger.info("wechat_rpa 绑定已激活 bind=%s account=%s",
                            bind_id, snapshot.get("account_name") or "")
        except Exception:
            logger.opt(exception=True).error("wechat_rpa 绑定 pending->active 失败 bind=%s", bind_id)
    return {
        "ok": True,
        "targets_updated": config.get("monitored_targets") or [],
        "poll_interval_sec": config.get("poll_interval_sec") or 60,
        "disabled": disabled,
        "config_drift": drift,
        "activated": activated,
        # 连接器指令信箱（读即删，TTL 600s 兜底）：漂移恢复「退出并重新登录」，
        # 连接器 RPA 退出后下轮心跳判掉线并抓二维码上报
        "logout_requested": _pop_logout_cmd(bind_id),
    }


def _pop_logout_cmd(bind_id: str) -> bool:
    """读指令信箱并删除（一次性消费）。异常时按无指令处理，不影响心跳。"""
    try:
        cmd = get_cached(CacheKeys.WECHAT_RPA_CMD, bind_id)
        if isinstance(cmd, dict) and cmd.get("action") == "logout_relogin":
            delete_cached(CacheKeys.WECHAT_RPA_CMD, bind_id)
            logger.info("wechat_rpa 下发退出重登指令 bind=%s", bind_id)
            return True
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 指令信箱读取失败 bind=%s", bind_id)
    return False
