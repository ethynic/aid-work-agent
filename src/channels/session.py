"""
渠道会话管理

管理第三方渠道的会话信息。
支持租户隔离：tenant_id 参与 session_id 生成和所有查询，防止跨租户数据串扰。
"""

import asyncio
import inspect
import json
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection
from src.models.message import ChannelType
from src.core.cache_utils import CacheKeys, get_cached, set_cached, delete_cached, delete_cached_pattern
from src.core.temp_logger import tlog
from src.core.agent_events import extract_downloadable_file
from src.core.verbose_feedback import VerboseFeedbackConfig, VerboseFeedbackState
from src.core.llm_output_sanitizer import sanitize_llm_markdown
from src.channels.verbose_dispatcher import (
    ChannelVerboseDispatcher,
    build_channel_verbose_metadata_entries,
    final_delivery_id,
    verbose_delivery_id,
)


@asynccontextmanager
async def _hold_prepared_delivery(queue, session_id, lease_token, enabled,
                                  *, dispatcher=None, verbose_state=None):
    """Keep the existing owner through preparation, persistence and delivery."""
    if not enabled or not lease_token:
        yield lambda: None
        return
    owner = asyncio.current_task()
    lost = False

    def check():
        if not queue.renew_finalizing(session_id, lease_token):
            raise RuntimeError("CHANNEL_DELIVERY_OWNERSHIP_LOST")

    async def keepalive():
        nonlocal lost
        while True:
            await asyncio.sleep(queue.KEEPALIVE_INTERVAL)
            try:
                check()
            except Exception:
                lost = True
                logger.opt(exception=True).error("后端日志：渠道交付 ownership 丢失 session={}", session_id)
                owner.cancel()
                return

    task = None
    try:
        check()
        task = asyncio.create_task(keepalive())
        yield check
    except BaseException as error:
        # Also covers __aenter__ failing before the usual dispatcher drain.
        # A verbose worker is an independent task and must not outlive its owner.
        try:
            if dispatcher is not None:
                await dispatcher.cancel_and_await()
        except Exception as cleanup_error:
            logger.warning("[VERBOSE] 交付失主/取消收尾失败: {}", cleanup_error)
        finally:
            if verbose_state is not None:
                verbose_state.close()
        if lost and isinstance(error, asyncio.CancelledError):
            raise RuntimeError("CHANNEL_DELIVERY_OWNERSHIP_LOST") from None
        raise
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        # Atomic release won't clear a successor owner's lock or markers.
        queue.finish_processing(session_id, lease_token)


def _invoke_pre_send(pre_send: Callable[..., Any], delivery_id: str) -> None:
    """按 pre_send 签名注入 delivery_id（设计 §9.4 唯一投递 ID）。

    兼容两种钩子形态：``pre_send()``（既有零参 lambda，行为不变）与
    ``pre_send(delivery_id)``（需要把唯一投递 ID 写入外发上下文的渠道——
    该形态源于已清退的企微个人号 RPA set_reply_context(request_id=...)）。
    签名解析失败时回退零参调用。
    """
    try:
        takes_arg = False
        for param in inspect.signature(pre_send).parameters.values():
            if param.kind in (
                param.POSITIONAL_ONLY,
                param.POSITIONAL_OR_KEYWORD,
                param.KEYWORD_ONLY,
            ):
                takes_arg = True
                break
        if takes_arg:
            pre_send(delivery_id)
        else:
            pre_send()
    except (TypeError, ValueError):
        # 内建函数等无法解析签名：保守回退零参
        pre_send()


def has_successful_transfer_to_human(tool_messages: Optional[List[Dict[str, Any]]]) -> bool:
    """检查本轮 tool 消息序列中是否包含成功的 transfer_to_human 调用。

    转人工成功后微信客服会话切到人工状态，任何后续机器人消息会被
    微信客服接口拒绝（errcode=95018）。此判定有两个消费方：
    - 渠道层（channel_routes）：拦截 LLM 在 transfer_to_human 之后
      追加的多余文字回复；
    - process_and_persist：response_text 为空时区分「转人工成功后的
      设计性抑制」（降级 info、不 mark_error）与「agent 内部异常
      吞错返回空串」（保持 WARNING + mark_error）。
    """
    if not tool_messages:
        return False
    transfer_call_ids = set()
    for tm in tool_messages:
        if tm.get("role") == "assistant" and tm.get("tool_calls"):
            for tc in tm["tool_calls"]:
                fn = tc.get("function") or {}
                if fn.get("name") == "transfer_to_human":
                    call_id = tc.get("id")
                    if call_id:
                        transfer_call_ids.add(call_id)
    if not transfer_call_ids:
        return False
    for tm in tool_messages:
        if tm.get("role") != "tool":
            continue
        if tm.get("tool_call_id") not in transfer_call_ids:
            continue
        content = tm.get("content")
        if isinstance(content, str):
            try:
                data = json.loads(content)
            except Exception:
                continue
        elif isinstance(content, dict):
            data = content
        else:
            continue
        if data.get("success") is True:
            return True
    return False


class ChannelSessionManager:
    """
    渠道会话管理器

    为每个租户的每个渠道用户创建和管理独立的会话。
    会话包含：聊天记录、用户信息、渠道信息。

    租户隔离：
    - session_id 由 tenant_id + channel_type + channel_user_id + subagent_id 组成，确保跨租户跨智能体唯一
    - 所有查询均包含 tenant_id 过滤
    - 缓存 key 包含 tenant_id 和 subagent_id
    """

    _instance = None
    _initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        """初始化会话管理器（延迟初始化）"""
        pass

    def _ensure_tables(self):
        """确保数据库表存在（延迟初始化）"""
        if self._initialized:
            return
        with get_db_connection() as conn:
            cursor = conn.cursor()

            # 渠道会话表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channel_sessions (
                    id SERIAL PRIMARY KEY,
                    session_id TEXT UNIQUE NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT '',
                    channel_type TEXT NOT NULL,
                    channel_user_id TEXT NOT NULL,
                    subagent_id TEXT,
                    channel_chat_id TEXT,
                    user_id TEXT,
                    username TEXT,
                    title TEXT,
                    context_data TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_message_at TIMESTAMP,
                    metadata JSONB
                )
            """)

            # 渠道消息表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS channel_messages (
                    id SERIAL PRIMARY KEY,
                    message_id TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    message_type TEXT DEFAULT 'text',
                    attachments TEXT,
                    metadata JSONB,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    is_recalled BOOLEAN NOT NULL DEFAULT FALSE,
                    recalled_at TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'active'
                )
            """)

            # 索引：按租户+渠道+用户+智能体查找会话
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_channel_sessions_tenant_channel
                ON channel_sessions(tenant_id, channel_type, channel_user_id, subagent_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_channel_messages_session
                ON channel_messages(session_id, created_at)
            """)

            conn.commit()

        self._initialized = True
        logger.info("PostgreSQL: channel_sessions 表初始化完成")

    def _generate_session_id(
        self,
        tenant_id: str,
        channel_type: str,
        channel_user_id: str,
        subagent_id: str = "",
        channel_chat_id: str = "",
    ) -> str:
        """生成会话ID（包含租户、智能体与渠道会话信息，确保跨租户跨智能体跨客服账号唯一）。

        channel_chat_id 非空时纳入 session_id（如 wecom_kf 的 open_kfid、
        wecom/dingtalk/feishu 应用号），使同一渠道用户可在不同客服账号/群/
        应用下建立独立会话；为空时保持历史格式不变。
        """
        if channel_chat_id:
            return f"{tenant_id}_{channel_type}_{channel_chat_id}_{channel_user_id}_{subagent_id}"
        return f"{tenant_id}_{channel_type}_{channel_user_id}_{subagent_id}"

    @staticmethod
    def _session_cache_args(
        tenant_id: str,
        channel_type: str,
        channel_user_id: str,
        subagent_id: str = "",
        channel_chat_id: str = "",
    ) -> tuple:
        """构造渠道会话缓存 key 的参数列表。

        channel_chat_id 非空时纳入 key（与 session_id 拆分保持一致，
        含 wecom_kf 的 open_kfid 与 wecom/dingtalk/feishu 应用号），
        为空时保持历史 key 不变，避免旧缓存失效与其它渠道行为漂移。
        """
        parts = [tenant_id, channel_type, channel_user_id, subagent_id]
        if channel_chat_id:
            parts.append(channel_chat_id)
        return tuple(parts)

    @staticmethod
    def _parse_json_field(value: Optional[str], default: Any = None) -> Any:
        """解析数据库中的 JSON 字段，失败时 fallback"""
        if value is None:
            return default
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            # 兼容旧数据（str(dict) 格式）
            return value

    def get_or_create_session(
        self,
        channel_type: str,
        channel_user_id: str,
        tenant_id: str = "",
        user_info: Optional[Dict[str, Any]] = None,
        channel_chat_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        subagent_id: str = "",
    ) -> Dict[str, Any]:
        """
        获取或创建渠道会话（优先从 Redis 缓存读取，TTL 10分钟）

        Args:
            channel_type: 渠道类型
            channel_user_id: 渠道用户ID
            tenant_id: 租户ID（用于隔离和 session_id 生成）
            user_info: 用户信息
            channel_chat_id: 渠道会话/群ID
            metadata: 额外元数据
            subagent_id: 关联的子智能体ID

        Returns:
            会话信息字典
        """
        session_id = self._generate_session_id(tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id or "")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cache_args = self._session_cache_args(tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id or "")

        # 优先从缓存获取（缓存 key 包含 tenant_id、subagent_id，channel_chat_id 非空时亦纳入）
        cached = get_cached(CacheKeys.CHANNEL_SESSION, *cache_args)
        if cached is not None:
            # 缓存命中：仍需校验 user_id/username 是否需要同步（user_id 可能因
            # 跨租户复用修复等原因发生变化）。仅当传入新值且与缓存不同时才回写。
            new_user_id = user_info.get("user_id") if user_info else None
            new_username = user_info.get("name") if user_info else None
            need_update = False
            if new_user_id and new_user_id != cached.get("user_id"):
                cached["user_id"] = new_user_id
                need_update = True
            if new_username and new_username != cached.get("username"):
                cached["username"] = new_username
                need_update = True
            if need_update:
                # 异步回写数据库，避免阻塞主流程；同时刷新缓存
                update_fields = ["updated_at = %s"]
                update_params: list = [now]
                if new_user_id:
                    update_fields.append("user_id = %s")
                    update_params.append(new_user_id)
                if new_username:
                    update_fields.append("username = %s")
                    update_params.append(new_username)
                update_params.append(session_id)
                try:
                    with get_db_connection() as conn:
                        cur = conn.cursor()
                        cur.execute(
                            f"UPDATE channel_sessions SET {', '.join(update_fields)} WHERE session_id = %s",
                            update_params,
                        )
                        conn.commit()
                except Exception:
                    logger.warning(f"[channel_session] 缓存命中时回写 user_id 失败: session_id={session_id}")
                set_cached(CacheKeys.CHANNEL_SESSION, *cache_args, value=cached, ttl=600)
            return cached

        with get_db_connection() as conn:
            cursor = conn.cursor()

            # 按租户+渠道+用户+智能体查找已存在的会话（channel_chat_id 非空时须精确匹配，
            # 同一用户在不同客服账号/群下各自独立会话，避免复用其它账号的会话导致归属错乱）
            lookup_sql = """
                SELECT * FROM channel_sessions
                WHERE tenant_id = %s AND channel_type = %s AND channel_user_id = %s AND subagent_id = %s
            """
            lookup_params: tuple = (tenant_id, channel_type, channel_user_id, subagent_id)
            if channel_chat_id:
                lookup_sql += " AND channel_chat_id = %s"
                lookup_params = (tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id)
            else:
                # 默认会话查找只匹配 chat_id 为空（NULL/空串）且非额外会话的行：
                # 多会话渠道（web_c 新会话）的额外会话带 extra_session 标记
                # （chat_id 恒为空，与 Runner 调用口径一致），不得被默认路径命中
                lookup_sql += (" AND (channel_chat_id IS NULL OR channel_chat_id = '')"
                               " AND COALESCE(metadata->>'extra_session', '') <> '1'")
            cursor.execute(lookup_sql, lookup_params)

            row = cursor.fetchone()

            if not row:
                # 创建新会话。并发窗口防护：派生 session_id 确定且唯一，并发请求
                # （如访客页面同时触发 bootstrap + 首条消息）可能同时走到这里，
                # ON CONFLICT DO NOTHING 后回查已有行，避免唯一约束异常冒泡
                title = f"{channel_type}会话"
                if user_info and user_info.get("name"):
                    title = f"{user_info['name']}的{channel_type}会话"

                cursor.execute("""
                    INSERT INTO channel_sessions
                    (session_id, tenant_id, channel_type, channel_user_id, subagent_id,
                     channel_chat_id, user_id, username, title, context_data, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (session_id) DO NOTHING
                    RETURNING created_at, updated_at, last_message_at
                """, (
                    session_id,
                    tenant_id,
                    channel_type,
                    channel_user_id,
                    subagent_id,
                    channel_chat_id,
                    user_info.get("user_id") if user_info else None,
                    user_info.get("name") if user_info else None,
                    title,
                    "{}",  # context_data
                    json.dumps(metadata, ensure_ascii=False) if metadata else None,
                ))
                ts_row = cursor.fetchone()

                if ts_row is not None:
                    conn.commit()
                    result = {
                        "session_id": session_id,
                        "tenant_id": tenant_id,
                        "channel_type": channel_type,
                        "channel_user_id": channel_user_id,
                        "subagent_id": subagent_id,
                        "channel_chat_id": channel_chat_id,
                        "user_id": user_info.get("user_id") if user_info else None,
                        "username": user_info.get("name") if user_info else None,
                        "title": title,
                        "context_data": {},
                        "metadata": metadata,
                        "created_at": ts_row["created_at"],
                        "updated_at": ts_row["updated_at"],
                        "last_message_at": ts_row["last_message_at"],
                    }
                    set_cached(CacheKeys.CHANNEL_SESSION, *cache_args, value=result, ttl=600)
                    return result

                # 并发请求已创建同 session_id 会话：ON CONFLICT 判定冲突时对方事务
                # 必已提交（等锁后判定），回查一定可见；回查后落入下方共有更新分支
                cursor.execute(
                    "SELECT * FROM channel_sessions WHERE session_id = %s", (session_id,)
                )
                row = cursor.fetchone()
                conn.commit()
                if not row:
                    # 防御兜底：极端场景回查仍无行，显式报错而非静默返回 None
                    raise RuntimeError(f"[channel_session] 并发创建后回查失败: {session_id}")

            # 已有会话（lookup 命中 或 并发冲突回查命中）：更新最后消息时间，并同步
            # user_id/username（user_id 可能因跨租户复用修复等原因发生变化，需以
            # 本次调用方传入的为准）
            new_user_id = user_info.get("user_id") if user_info else None
            new_username = user_info.get("name") if user_info else None
            current_user_id = row.get("user_id")
            current_username = row.get("username")

            update_fields = ["last_message_at = %s", "updated_at = %s"]
            update_params: list = [now, now]
            if new_user_id and new_user_id != current_user_id:
                update_fields.append("user_id = %s")
                update_params.append(new_user_id)
            if new_username and new_username != current_username:
                update_fields.append("username = %s")
                update_params.append(new_username)
            update_params.append(session_id)

            cursor.execute(
                f"UPDATE channel_sessions SET {', '.join(update_fields)} WHERE session_id = %s",
                update_params,
            )
            conn.commit()

            result = dict(row)
            if new_user_id and new_user_id != current_user_id:
                result["user_id"] = new_user_id
            if new_username and new_username != current_username:
                result["username"] = new_username
            result["context_data"] = self._parse_json_field(result.get("context_data"), {})
            result["metadata"] = self._parse_json_field(result.get("metadata"))
            set_cached(CacheKeys.CHANNEL_SESSION, *cache_args, value=result, ttl=600)
            return result

    def create_session(
        self,
        *,
        session_id: str,
        channel_type: str,
        channel_user_id: str,
        tenant_id: str,
        channel_chat_id: Optional[str],
        user_info: Optional[Dict[str, Any]] = None,
        subagent_id: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        按显式 session_id 创建渠道会话（多会话渠道用，如 web_c「新会话」）。

        - session_id 由调用方生成并保证唯一（须满足该渠道的归属前缀约定）；
        - channel_chat_id 非空时传唯一 token：缓存 key 按 chat_id 分片互不覆盖，
          默认 get_or_create 查找（按 chat_id 为空过滤）也不会命中；
        - channel_chat_id 为空（None/空串）时调用方必须在 metadata 标记
          extra_session=1 与默认会话区分（默认查找按该标记排除）；此时本方法
          不写会话缓存（缓存 key 与默认会话相同，写入会互相覆盖，读方直查 DB）。

        Returns:
            会话信息字典（含 created_at/updated_at/last_message_at）
        """
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        title = f"{channel_type}会话"
        if user_info and user_info.get("name"):
            title = f"{user_info['name']}的{channel_type}会话"
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO channel_sessions
                (session_id, tenant_id, channel_type, channel_user_id, subagent_id,
                 channel_chat_id, user_id, username, title, context_data, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING created_at, updated_at, last_message_at
            """, (
                session_id,
                tenant_id,
                channel_type,
                channel_user_id,
                subagent_id,
                channel_chat_id,
                user_info.get("user_id") if user_info else None,
                user_info.get("name") if user_info else None,
                title,
                "{}",
                json.dumps(metadata, ensure_ascii=False) if metadata else None,
            ))
            ts_row = cursor.fetchone()
            conn.commit()

        result = {
            "session_id": session_id,
            "tenant_id": tenant_id,
            "channel_type": channel_type,
            "channel_user_id": channel_user_id,
            "subagent_id": subagent_id,
            "channel_chat_id": channel_chat_id,
            "user_id": user_info.get("user_id") if user_info else None,
            "username": user_info.get("name") if user_info else None,
            "title": title,
            "context_data": {},
            "metadata": metadata,
            "created_at": ts_row["created_at"],
            "updated_at": ts_row["updated_at"],
            "last_message_at": ts_row["last_message_at"],
        }
        # chat_id 为空时缓存 key 与默认会话相同，写入会互相覆盖——不缓存（读方直查 DB）
        if channel_chat_id:
            set_cached(CacheKeys.CHANNEL_SESSION,
                       *self._session_cache_args(tenant_id, channel_type, channel_user_id,
                                                 subagent_id, channel_chat_id),
                       value=result, ttl=600)
        return result

    def rebind_existing_session_channel_user(
        self,
        *,
        tenant_id: str,
        channel_type: str,
        old_channel_user_id: str,
        new_channel_user_id: str,
        subagent_id: str = "",
        metadata_patch: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """把旧路由键原地迁移到稳定键，保留历史 session_id 和消息关联。"""
        if not old_channel_user_id or old_channel_user_id == new_channel_user_id:
            return False
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT session_id FROM channel_sessions
                    WHERE tenant_id = %s AND channel_type = %s
                      AND channel_user_id = %s AND subagent_id = %s
                    """,
                    (tenant_id, channel_type, new_channel_user_id, subagent_id),
                )
                if cursor.fetchone():
                    return False
                cursor.execute(
                    """
                    UPDATE channel_sessions
                    SET channel_user_id = %s,
                        metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb,
                        updated_at = NOW()
                    WHERE tenant_id = %s AND channel_type = %s
                      AND channel_user_id = %s AND subagent_id = %s
                    """,
                    (
                        new_channel_user_id,
                        json.dumps(metadata_patch or {}, ensure_ascii=False),
                        tenant_id,
                        channel_type,
                        old_channel_user_id,
                        subagent_id,
                    ),
                )
                migrated = cursor.rowcount > 0
                conn.commit()
            if migrated:
                # 按渠道用户前缀清缓存：rebind 可能涉及多个 subagent / channel_chat_id 会话，
                # 用 pattern 一次性删除旧/新用户的全部缓存，避免精确 key 遗漏
                delete_cached_pattern(
                    CacheKeys.CHANNEL_SESSION, tenant_id, channel_type,
                    old_channel_user_id, "",
                )
                delete_cached_pattern(
                    CacheKeys.CHANNEL_SESSION, tenant_id, channel_type,
                    new_channel_user_id, "",
                )
            return migrated
        except Exception as e:
            logger.warning(
                f"[channel_session] legacy route rebind failed "
                f"tenant={tenant_id}, channel={channel_type}: {e}"
            )
            return False

    def get_session(
        self,
        channel_type: str,
        channel_user_id: str,
        tenant_id: str = "",
        subagent_id: str = "",
        channel_chat_id: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        获取渠道会话（优先从 Redis 缓存读取，TTL 10分钟）

        Args:
            channel_type: 渠道类型
            channel_user_id: 渠道用户ID
            tenant_id: 租户ID
            subagent_id: 关联的子智能体ID
            channel_chat_id: 渠道会话/群ID（wecom_kf 为 open_kfid），非空时精确匹配该会话

        Returns:
            会话信息字典
        """
        cache_args = self._session_cache_args(tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id or "")
        # 优先从缓存获取
        cached = get_cached(CacheKeys.CHANNEL_SESSION, *cache_args)
        if cached is not None:
            return cached

        session_id = self._generate_session_id(tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id or "")

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM channel_sessions WHERE session_id = %s
            """, (session_id,))

            row = cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            result["context_data"] = self._parse_json_field(result.get("context_data"), {})
            result["metadata"] = self._parse_json_field(result.get("metadata"))
            # 写入缓存
            set_cached(CacheKeys.CHANNEL_SESSION, *cache_args, value=result, ttl=600)
            return result

    def is_channel_session(self, session_id: str) -> bool:
        """
        判断 session_id 是否为渠道会话（在 channel_sessions 表中登记）。

        用于上下文重建时分流：渠道会话读 channel_messages，web 会话读 chat_messages，
        两者严格分离，避免历史误写导致渠道会话读到陈旧的 chat_messages。
        channel_sessions 是渠道会话的权威登记表，web 会话不会出现在此表。
        """
        if not session_id:
            return False
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT 1 FROM channel_sessions WHERE session_id = %s", (session_id,))
                return cursor.fetchone() is not None
        except Exception as e:
            logger.warning(f"后端日志：判断渠道会话失败 session={session_id}: {e}")
            return False

    def update_session(
        self,
        session_id: str,
        title: Optional[str] = None,
        context_data: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        更新会话信息

        Args:
            session_id: 会话ID
            title: 标题
            context_data: 上下文数据
            metadata: 额外数据

        Returns:
            是否成功
        """
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        updates = ["updated_at = %s"]
        values = [now]

        if title is not None:
            updates.append("title = %s")
            values.append(title)

        if context_data is not None:
            updates.append("context_data = %s")
            values.append(json.dumps(context_data, ensure_ascii=False))

        if metadata is not None:
            updates.append("metadata = %s")
            values.append(json.dumps(metadata, ensure_ascii=False))

        values.append(session_id)

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"""
                UPDATE channel_sessions
                SET {', '.join(updates)}
                WHERE session_id = %s
            """, values)
            conn.commit()

            success = cursor.rowcount > 0

            # 更新成功后清除缓存，确保下次读取获取最新数据
            if success:
                cursor.execute("""
                    SELECT tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id
                    FROM channel_sessions WHERE session_id = %s
                """, (session_id,))
                row = cursor.fetchone()
                if row:
                    delete_cached(CacheKeys.CHANNEL_SESSION, *self._session_cache_args(
                        row["tenant_id"], row["channel_type"], row["channel_user_id"],
                        row["subagent_id"] or "", row["channel_chat_id"] or "",
                    ))

            return success

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        message_type: str = "text",
        attachments: Optional[List[Dict[str, Any]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        tenant_id: str = "",
    ) -> str:
        """
        添加消息到会话

        Args:
            session_id: 会话ID
            role: 角色 (user/assistant/system)
            content: 消息内容
            message_type: 消息类型
            attachments: 附件列表
            metadata: 额外数据
            tenant_id: 租户ID

        Returns:
            消息ID
        """
        message_id = f"msg_{uuid.uuid4().hex[:16]}"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO channel_messages
                (message_id, session_id, tenant_id, role, content, message_type,
                 attachments, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                message_id,
                session_id,
                tenant_id,
                role,
                content,
                message_type,
                json.dumps(attachments, ensure_ascii=False) if attachments else None,
                json.dumps(metadata, ensure_ascii=False) if metadata else None,
            ))

            # 更新会话最后消息时间
            cursor.execute("""
                UPDATE channel_sessions
                SET last_message_at = %s, updated_at = %s
                WHERE session_id = %s
            """, (now, now, session_id))

            conn.commit()

        return message_id

    def add_messages_batch_transactional(
        self,
        session_id: str,
        tenant_id: str,
        messages: List[Dict[str, Any]],
    ) -> Optional[List[str]]:
        """
        事务性批量写入 channel_messages（P0-1）。

        所有消息作为一个原子事务写入，要么全部成功要么全部失败。
        用于同一轮对话内「user + tool 序列 + 最终 assistant」的统一持久化，
        防止部分写入导致上下文序列错乱。

        Args:
            session_id: 会话 ID
            tenant_id: 租户 ID
            messages: 消息列表，每条结构：
                {
                    "role": str,                  # user / assistant / tool
                    "content": str,
                    "message_type": str = "text",
                    "attachments": Optional[List[Dict]] = None,
                    "metadata": Optional[Dict] = None,
                }

        Returns:
            成功时返回创建的 message_id 列表（按输入顺序）；失败时 rollback 并返回 None。
        """
        if not messages:
            return []

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        created_ids: List[str] = []

        # 竞态兜底：读取 recall_pending Set，若 user 消息的 msgid 或 merged_from_msgids
        # 命中，则落库时直接打上 is_recalled=TRUE。覆盖"消息在 buffer 里被撤回、
        # 但 processor 已经跑完并进入落库"这个竞态窗口。
        recall_pending_msgids: set = set()
        try:
            from src.core.redis_client import redis_client
            pending_key = redis_client.make_key(CacheKeys.RECALL_PENDING, session_id)
            # 内存/Redis 后端都实现了 smembers 语义不一致，这里改用逐个检查更保险
            for msg in messages:
                if msg.get("role") != "user":
                    continue
                metadata = msg.get("metadata") or {}
                if not isinstance(metadata, dict):
                    continue
                candidate_msgids: List[str] = []
                single_msgid = metadata.get("msgid")
                if single_msgid:
                    candidate_msgids.append(str(single_msgid))
                merged_from = metadata.get("merged_from_msgids") or []
                for mid in merged_from:
                    if mid:
                        candidate_msgids.append(str(mid))
                for mid in candidate_msgids:
                    if redis_client.sismember(pending_key, mid):
                        recall_pending_msgids.add(mid)
        except Exception as e:
            # tlog(
            #     "撤回消息",
            #     "落库前查询 recall_pending 异常: session_id={session_id}, error={error}",
            #     session_id=session_id,
            #     error=str(e),
            #     level="ERROR",
            # )
            pass
        has_recall_col = self._has_is_recalled_column()

        # 预扫描：批次内是否有 user 命中 recall_pending；最后一条 assistant 的索引。
        # 若 user 命中撤回，配对的最终 assistant 回复也应同步标记 is_recalled=TRUE，
        # 否则下一轮上下文重建会拼接基于已撤回输入生成的回复。
        batch_has_recalled_user = False
        last_assistant_idx = -1
        for i, msg in enumerate(messages):
            role = msg.get("role")
            if role == "assistant" and last_assistant_idx < i:
                last_assistant_idx = i
            if role == "user" and recall_pending_msgids:
                metadata = msg.get("metadata") or {}
                if isinstance(metadata, dict):
                    row_msgids_pre: List[str] = []
                    if metadata.get("msgid"):
                        row_msgids_pre.append(str(metadata["msgid"]))
                    for mid in metadata.get("merged_from_msgids") or []:
                        if mid:
                            row_msgids_pre.append(str(mid))
                    if any(mid in recall_pending_msgids for mid in row_msgids_pre):
                        batch_has_recalled_user = True

        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                for i, msg in enumerate(messages):
                    role = msg.get("role")
                    content = msg.get("content", "")
                    message_type = msg.get("message_type", "text")
                    attachments = msg.get("attachments")
                    metadata = msg.get("metadata")

                    # 判断本条 user 消息是否命中 recall_pending
                    hit_recall = False
                    if role == "user" and recall_pending_msgids and isinstance(metadata, dict):
                        row_msgids: List[str] = []
                        if metadata.get("msgid"):
                            row_msgids.append(str(metadata["msgid"]))
                        for mid in metadata.get("merged_from_msgids") or []:
                            if mid:
                                row_msgids.append(str(mid))
                        hit_recall = any(mid in recall_pending_msgids for mid in row_msgids)

                    # 批次内 user 命中撤回时，最终 assistant 回复也标记撤回
                    is_recalled_assistant = (
                        i == last_assistant_idx and batch_has_recalled_user and role == "assistant"
                    )
                    mark_recalled = (hit_recall or is_recalled_assistant) and has_recall_col

                    message_id = f"msg_{uuid.uuid4().hex[:16]}"
                    from src.db.channel_message_repository import insert_message
                    insert_message(cursor,message_id=message_id,session_id=session_id,
                        tenant_id=tenant_id,role=role,content=content,message_type=message_type,
                        attachments=attachments,metadata=metadata,is_recalled=mark_recalled,
                        created_at=msg.get("created_at"))
                    created_ids.append(message_id)

                from src.db.channel_message_repository import touch_session
                touch_session(cursor,session_id,now)

                conn.commit()

                # 落库成功后，将本次已处理的 recall_pending msgid 从 Set 中移除，
                # 防止陈旧 msgid 长期占用 Redis（虽然有 TTL 兜底，但主动清理更干净）
                if recall_pending_msgids:
                    try:
                        from src.core.redis_client import redis_client
                        pending_key = redis_client.make_key(CacheKeys.RECALL_PENDING, session_id)
                        for mid in recall_pending_msgids:
                            redis_client.srem(pending_key, mid)
                        # tlog(
                        #     "撤回消息",
                        #     "落库后清理 recall_pending: session_id={session_id}, cleared={cleared}",
                        #     session_id=session_id,
                        #     cleared=list(recall_pending_msgids),
                        # )
                    except Exception as clr_err:
                        # tlog(
                        #     "撤回消息",
                        #     "清理 recall_pending 失败: session_id={session_id}, error={error}",
                        #     session_id=session_id,
                        #     error=str(clr_err),
                        #     level="ERROR",
                        # )
                        pass

                return created_ids
            except Exception as e:
                try:
                    conn.rollback()
                except Exception as rollback_err:
                    logger.error(f"Failed to rollback channel_messages batch insert: {rollback_err}")
                logger.opt(exception=True).error(
                    f"后端日志：channel_messages 批量写入失败 session={session_id}: {e}",
                )
                return None

    def get_last_message(
        self,
        session_id: str,
    ) -> Optional[Dict[str, Any]]:
        """
        获取会话最后一条消息（按 id DESC）。
        用于异常兜底场景判断末尾是否为孤立 user。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM channel_messages
                WHERE session_id = %s
                ORDER BY id DESC
                LIMIT 1
            """, (session_id,))
            row = cursor.fetchone()
            if not row:
                return None
            msg = dict(row)
            msg["attachments"] = self._parse_json_field(msg.get("attachments"), [])
            msg["metadata"] = self._parse_json_field(msg.get("metadata"))
            return msg

    async def process_and_persist(
        self,
        *,
        session_id: str,
        tenant_id: str,
        user_content: str,
        agent: "Any",
        send_response: Callable[[str, List[Dict[str, Any]]], Awaitable[bool]],
        user_metadata: Optional[Dict[str, Any]] = None,
        user_attachments: Optional[List[Dict[str, Any]]] = None,
        user_attachments_meta: Optional[List[Dict[str, Any]]] = None,
        message_type: str = "text",
        agent_user: Optional[Any] = None,
        agent_user_input: Optional[str] = None,
        agent_attachments: Optional[List[Dict[str, Any]]] = None,
        record_service: Optional[Any] = None,
        tool_messages_collected: Optional[List[Dict[str, Any]]] = None,
        assistant_metadata: Optional[Dict[str, Any]] = None,
        agent_extra_system_prompt: Optional[str] = None,
        send_verbose: Optional[Callable[[Dict[str, Any], str], Awaitable[Any]]] = None,
        verbose_feedback_config: Optional[VerboseFeedbackConfig] = None,
        prepare_response: Optional[Callable[[str, List[Dict[str, Any]]], Awaitable[Dict[str, Any]]]] = None,
    ) -> Dict[str, Any]:
        """渠道消息统一入口：先解析作用域 B 语言（users.locale > agent 默认 > 租户默认 >
        zh-CN，设计 §3.2）写入请求作用域，处理链内的 t() 固定文案按该语言渲染；
        结束后恢复原值，不污染外层上下文。"""
        from src.core.i18n import reset_locale, set_locale_scoped
        from src.services.locale_resolver import resolve_agent_locale

        # session_id 末段即 subagent（副本实例 ID 纯小写连字符无下划线，
        # 与 src/services/recap/runner.py 同口径）
        agent_id = session_id.rsplit("_", 1)[-1] if session_id else None
        locale = resolve_agent_locale(
            getattr(agent_user, "user_id", None), tenant_id, agent_id
        )
        token = set_locale_scoped(locale)
        try:
            return await self._process_and_persist_impl(
                session_id=session_id,
                tenant_id=tenant_id,
                user_content=user_content,
                agent=agent,
                send_response=send_response,
                user_metadata=user_metadata,
                user_attachments=user_attachments,
                user_attachments_meta=user_attachments_meta,
                message_type=message_type,
                agent_user=agent_user,
                agent_user_input=agent_user_input,
                agent_attachments=agent_attachments,
                record_service=record_service,
                tool_messages_collected=tool_messages_collected,
                assistant_metadata=assistant_metadata,
                agent_extra_system_prompt=agent_extra_system_prompt,
                send_verbose=send_verbose,
                verbose_feedback_config=verbose_feedback_config,
                prepare_response=prepare_response,
            )
        finally:
            reset_locale(token)

    async def _process_and_persist_impl(
        self,
        *,
        session_id: str,
        tenant_id: str,
        user_content: str,
        agent: "Any",
        send_response: Callable[[str, List[Dict[str, Any]]], Awaitable[bool]],
        user_metadata: Optional[Dict[str, Any]] = None,
        user_attachments: Optional[List[Dict[str, Any]]] = None,
        user_attachments_meta: Optional[List[Dict[str, Any]]] = None,
        message_type: str = "text",
        agent_user: Optional[Any] = None,
        agent_user_input: Optional[str] = None,
        agent_attachments: Optional[List[Dict[str, Any]]] = None,
        record_service: Optional[Any] = None,
        tool_messages_collected: Optional[List[Dict[str, Any]]] = None,
        assistant_metadata: Optional[Dict[str, Any]] = None,
        agent_extra_system_prompt: Optional[str] = None,
        send_verbose: Optional[Callable[[Dict[str, Any], str], Awaitable[Any]]] = None,
        verbose_feedback_config: Optional[VerboseFeedbackConfig] = None,
        prepare_response: Optional[Callable[[str, List[Dict[str, Any]]], Awaitable[Dict[str, Any]]]] = None,
    ) -> Dict[str, Any]:
        """
        统一渠道消息处理路径。覆盖 P0-1（事务化批量写入）+ P0-2（user 写入推迟）+ 异常兜底。

        流程：
            1. 注册 collect_files_callback 收集 downloadable_files
            2. 调用 session_queue.enqueue_and_process（user 消息此刻尚未写入）
            3. status == "merged"：直接返回，不写任何消息
            3b. status == "error"（processor 异常被 session_queue 转为 error 返回）：
               - 关闭 verbose dispatcher、mark_error 记录失败状态
               - 经 send_response 发送失败提示（不写空 assistant、不发空正文、不触发 recap）
            4. status == "success"：
               - 决定 user_to_write（合并方用 merged_input，否则用 user_content）
               - 构造 batch：[user, *tool_messages, assistant]，事务化批量写入
               - 写入失败 / send_response 失败时补一条 assistant 占位，避免下次加载出现连续 user
               - mark_responding → send_response → mark_idle

        verbose（Phase 3，设计 §7/§9/§10）：
            - owner 生命周期创建一次 VerboseFeedbackState 并显式传入每次
              process_message_sync 重跑（cancel/merge 重跑复用，已 emitted/sent 不重置）；
            - verbose 事件经 callback 旁路进入 ChannelVerboseDispatcher（惰性启动，
              容量 1 队列，串行发送，单次 5 秒超时），全程绝不调用 mark_responding；
            - final 持久化前 close_and_drain 冻结投递结果，verboseMessages 按
              eventId 去重合并进 assistant metadata（其余键保留、系统字段优先）；
            - merged follower 不执行 owner processor，不创建 dispatcher、不发 verbose。

        Args:
            session_id: 渠道会话 ID
            tenant_id: 租户 ID
            user_content: 原始用户消息文本（用于持久化）
            agent: Agent 实例
            send_response: async (response_text, downloadable_files) -> bool
                           由各渠道自行实现 UnifiedResponse 构造 + adapter.send_message
            user_metadata: 用户消息 metadata
            user_attachments: 原始附件（含 base64，不直接入库）
            user_attachments_meta: 入库用附件元数据（不含 base64）
            message_type: 用户消息类型，默认 "text"
            agent_user: 传给 agent.process_message_sync 的 user 对象（可选）
            agent_user_input: 传给 agent 的 user_input（默认与 user_content 一致；
                               语音 ASR 等场景下 agent 输入可能与持久化文本不同）
            agent_attachments: 传给 agent 的 attachments
            record_service: 会话记录服务（可选）
            tool_messages_collected: 外部预收集的 tool 消息序列（如 wecom_kf 通过
                                     progress_callback 收集）。若为 None 则内部新建列表
            assistant_metadata: 最终 assistant 消息的 metadata 覆盖。
                                若为 None，则当 downloadable_files 非空时自动构造
                                {"downloadableFiles": downloadable_files}，否则为 None。
            agent_extra_system_prompt: 渠道级额外提示词（如 wecom_kf 的渠道能力约束），
                                透传给 agent.process_message_sync → _build_system_prompt。
                                None 时行为不变（web/其他渠道默认）。
            send_verbose: async (verbose_event: dict, delivery_id: str) -> StatusDeliveryResult
                                由 make_send_verbose 构造的低优先级发送闭包；None 时
                                verbose 只记录进 metadata（delivery=suppressed_unsupported），
                                不发送。缺省行为与 Phase 2 之前完全一致。
            verbose_feedback_config: 本轮冻结配置（渠道配置解析产物）；None 时
                                process_message_sync 回落全局配置（feedback_state
                                始终显式传入，保证 owner 级复用）。
            prepare_response: 可选渠道交付准备，成功结果净化后、最终持久化前调用。
                                可追加附件并返回交付 metadata；不得截断历史正文。

        Returns:
            {
                "status": "success" | "merged" | "error",
                "response_text": str,
                "downloadable_files": List[Dict],
                "was_merged": bool,
                "merged_input": str,
            }
        """
        # user 消息原始接收时间：整轮消息在回答完成后批量落库，DB 默认时间
        # 会与 assistant 相同，user 消息必须显式携带此刻时间
        user_received_at = datetime.now()
        # 延迟导入避免循环依赖
        from src.core.session_queue import session_queue

        downloadable_files: List[Dict[str, Any]] = []
        # 若外部传入 tool_messages_collected 引用，则复用；否则新建（同时供 collect_files_callback 写入）
        if tool_messages_collected is None:
            tool_messages_collected = []

        # ===== verbose（Phase 3）：owner 生命周期状态，所有 cancel/merge 重跑复用 =====
        verbose_state = VerboseFeedbackState()
        verbose_events: List[Dict[str, Any]] = []
        dispatcher: Optional[ChannelVerboseDispatcher] = None

        # 用户停用硬阻断（防滥用处置闭环，设计 §3.4 配套依赖）：suspended 用户
        # 直接回固定话术并跳过执行，禁用对渠道流量立即生效。查询失败 fail-open
        # 放行（记 warning），限额失败不阻断业务。
        try:
            _suspended_user_id = getattr(agent_user, "user_id", None) if agent_user else None
            if _suspended_user_id:
                from src.db.models import UserDB as _UserDB
                from src.saas.models.enums import UserStatus as _UserStatus
                _user_row = _UserDB.get_by_id(_suspended_user_id)
                if _user_row is not None and _user_row.get("status") == _UserStatus.SUSPENDED.value:
                    logger.warning(
                        f"后端日志：用户已停用，阻断渠道消息 session={session_id} "
                        f"user_id={_suspended_user_id}"
                    )
                    if record_service is not None:
                        record_service.skip_save = True
                    try:
                        await send_response(
                            "您的账号已被暂停使用，如有疑问请联系管理员。",
                            [],
                        )
                    except Exception as _send_err:
                        logger.error(f"停用阻断提示发送失败 session={session_id}: {_send_err}")
                    return {
                        "status": "user_suspended",
                        "response_text": "",
                        "downloadable_files": [],
                        "was_merged": False,
                        "merged_input": "",
                    }
        except Exception as _status_err:
            logger.warning(
                f"渠道消息用户状态检查失败 session={session_id}: {_status_err}，放行继续处理"
            )

        # 积分余额硬阻断：余额 ≤ 0 拒绝渠道消息处理（#37 Phase 4）
        # 命中时通过 send_response 发送提示并返回 status='no_credit'，避免调用 LLM 扣费
        # 同时标记 record_service 跳过 save，避免后续 end_record 写入空 chat_record 噪声
        # 私有云部署跳过（客户自购 key，无积分概念，余额恒 0 不得阻断）
        try:
            from src.config.settings import settings as _settings
            if tenant_id and not _settings.deployment.private_cloud:
                from src.saas.db.tenant_db import TenantDB
                _tenant_info = TenantDB.get_by_id(tenant_id)
                if _tenant_info is not None:
                    _credit_balance = float(_tenant_info.get("credit_balance") or 0)
                    if _credit_balance <= 0:
                        logger.warning(
                            f"租户 {tenant_id} 积分余额耗尽（balance={_credit_balance}），"
                            f"阻断渠道消息 session={session_id}"
                        )
                        # 标记 record_service 跳过落库，避免 end_record 写入空 chat_record
                        if record_service is not None:
                            record_service.skip_save = True
                        try:
                            await send_response(
                                "积分余额已耗尽，无法继续对话，请联系管理员充值。",
                                [],
                            )
                        except Exception as _send_err:
                            logger.error(f"余额阻断提示发送失败 session={session_id}: {_send_err}")
                        return {
                            "status": "no_credit",
                            "response_text": "",
                            "downloadable_files": [],
                            "was_merged": False,
                            "merged_input": "",
                        }
        except Exception as _credit_err:
            logger.error(f"渠道消息积分检查失败 tenant_id={tenant_id}: {_credit_err}")
            # 检查异常时不阻断，避免误伤正常用户

        async def collect_files_callback(event):
            if not isinstance(event, dict):
                return
            event_type = event.get("type")
            if event_type == "verbose":
                # verbose 旁路（设计 §9）：只接受本轮 state 注册的本体事件
                #（policy 在 agent 内部 try_emit 后 yield，event is state.event），
                # 迟到重复/伪造事件直接丢弃，绝不影响文件/tool 收集与主流程。
                if event is verbose_state.event:
                    verbose_events.append(event)
                    if send_verbose is not None:
                        nonlocal dispatcher
                        # 惰性启动：首个 verbose 事件才创建 dispatcher（merged
                        # follower 不进 owner processor，因此永不创建 task）
                        if dispatcher is None:
                            dispatcher = ChannelVerboseDispatcher(
                                send_verbose=send_verbose,
                                state=verbose_state,
                                timeout_seconds=(
                                    verbose_feedback_config.delivery_timeout_seconds
                                    if isinstance(verbose_feedback_config, VerboseFeedbackConfig)
                                    else 5.0
                                ),
                            )
                        # callback 侧只校验 + put_nowait，绝不 await adapter
                        dispatcher.submit(event)
                return
            downloadable_file = extract_downloadable_file(event)
            if downloadable_file:
                downloadable_files.append(downloadable_file)
            elif event_type == "tool_messages":
                # 收集本轮 tool 消息序列（assistant with tool_calls + role:tool 配对）
                tool_messages_collected.extend(event.get("messages", []))

        agent_input_text = agent_user_input if agent_user_input is not None else user_content

        async def _processor(
            cancel_check, user_input_override=None, agent_attachments_override=None
        ):
            # 每次调用（含 cancel 重跑、pending 重跑）都重置收集列表，
            # 避免被取消的前一轮已生成的文件 / tool 消息泄漏到重跑轮的 send_response
            downloadable_files.clear()
            tool_messages_collected.clear()
            # 语音合并 / pending 重处理场景下，session_queue 会通过 override
            # 传入合并后的完整输入，必须优先于闭包绑定的 agent_input_text
            effective_input = user_input_override if user_input_override is not None else agent_input_text
            # if user_input_override is not None and user_input_override != agent_input_text:
                # tlog(
                #     "语音合并",
                #     "processor 使用 override 输入 session={sid}..., "
                #     "original_len={o_len}, override_len={n_len}",
                #     sid=session_id[:20],
                #     o_len=len(agent_input_text),
                #     n_len=len(user_input_override),
                # )
            kwargs = {
                "user_input": effective_input,
                "session_id": session_id,
                "record_service": record_service,
                "progress_callback": collect_files_callback,
                "cancel_check": cancel_check,
                # owner 级 verbose 状态（设计 §7）：每次重跑 attempt 显式复用同一
                # 实例，process_message_sync 收到外部 state 时禁止另建；
                # verbose_config 缺省时由 process_message_sync 回落全局配置。
                "feedback_state": verbose_state,
            }
            if isinstance(verbose_feedback_config, VerboseFeedbackConfig):
                kwargs["verbose_config"] = verbose_feedback_config
            if agent_extra_system_prompt is not None:
                kwargs["extra_system_prompt"] = agent_extra_system_prompt
            if agent_user is not None:
                kwargs["user"] = agent_user
                if getattr(agent_user, "channel_type", None) == "wecom":
                    tlog(
                        "企微用户信息",
                        "process_and_persist._processor 透传 user 给 agent: "
                        "session={sid}, user_phone={phone}, user_name={name}, "
                        "user_id={uid}",
                        sid=session_id[:20],
                        phone=(getattr(agent_user, "phone", None) or "(空)"),
                        name=(getattr(agent_user, "name", None) or "(空)"),
                        uid=getattr(agent_user, "user_id", None) or "(空)",
                    )
            effective_attachments = (
                agent_attachments_override
                if agent_attachments_override is not None
                else agent_attachments
            )
            if effective_attachments is not None:
                kwargs["attachments"] = effective_attachments
            return await agent.process_message_sync(**kwargs)

        # ===== 调用 session_queue =====
        # 从 user_metadata 提取 msgid 透传给 session_queue，供合并缓冲区记录每段 msgid
        user_msgid = (user_metadata or {}).get("msgid", "") if isinstance(user_metadata, dict) else ""
        try:
            def _mark_merged_follower_trace():
                if record_service is not None:
                    record_service.set_trace_merge_semantics(
                        termination_reason="message_merged",
                        merge_role="merged_follower",
                    )

            result = await session_queue.enqueue_and_process(
                session_id=session_id,
                user_input=agent_input_text,
                processor=_processor,
                attachments_meta=user_attachments_meta,
                msgid=user_msgid,
                on_before_reprocess=_mark_merged_follower_trace,
                agent_attachments=agent_attachments or [],
            )
        except Exception as e:
            logger.opt(exception=True).error(
                f"后端日志：process_and_persist enqueue_and_process 异常 session={session_id}: {e}",
            )
            # enqueue 异常：user 写入已推迟，调用 mark_error 记录失败
            if record_service is not None:
                try:
                    record_service.mark_error(str(e))
                except Exception as mark_err:
                    logger.warning(
                        f"后端日志：enqueue 异常后 record_service.mark_error 失败: {mark_err}"
                    )
            # 取消/异常路径显式关闭 dispatcher，不残留 task（设计 §9.2 步骤 7）
            if dispatcher is not None:
                try:
                    await dispatcher.cancel_and_await()
                except Exception as close_err:
                    logger.warning(f"[VERBOSE] dispatcher 收尾失败 session={session_id}: {close_err}")
            verbose_state.close()
            return {
                "status": "error",
                "response_text": "",
                "downloadable_files": downloadable_files,
                "was_merged": False,
                "merged_input": "",
            }

        # ===== 合并/排队：不写任何消息，直接返回 =====
        if result.status == "merged":
            # merged follower 不执行 owner processor，正常不会创建 dispatcher；
            # 防御性收尾，保证任何路径不留 task。
            if dispatcher is not None:
                try:
                    await dispatcher.cancel_and_await()
                except Exception as close_err:
                    logger.warning(f"[VERBOSE] merged 路径 dispatcher 收尾失败: {close_err}")
            verbose_state.close()
            if record_service is not None:
                record_service.set_trace_merge_semantics(
                    termination_reason="message_merged",
                    merge_role="merged_follower",
                )
            return {
                "status": "merged",
                "response_text": "",
                "downloadable_files": downloadable_files,
                "was_merged": True,
                "merged_input": result.merged_input,
            }

        # ===== status == "error"：processor 抛异常（如 ChannelRunnerAgent 抛 RunnerError），
        # 被 session_queue 转为 error_result 正常返回，必须在此显式分流，不能落入
        # success 路径：不写空 assistant、不发空正文、不触发 recap；不调用
        # record_service.complete()（保留失败状态）。merged follower 已在上方提前
        # return，不受本分支影响；取消路径由 enqueue_and_process 以空 AgentResponse
        # 走 success 语义，保持不变。runner 侧清理（远程 cancel 等）在
        # ChannelRunnerAgent 内完成，本分支只发失败提示，不重交任务、不重放工具
        # 副作用；会话锁已由 enqueue_and_process 的 error 返回路径释放，无需 finish。
        if result.status == "error":
            if dispatcher is not None:
                try:
                    await dispatcher.cancel_and_await()
                except Exception as close_err:
                    logger.warning(f"[VERBOSE] error 路径 dispatcher 收尾失败 session={session_id}: {close_err}")
            verbose_state.close()
            if record_service is not None:
                try:
                    record_service.mark_error("对话处理失败")
                except Exception as mark_err:
                    logger.warning(
                        f"后端日志：error 路径 record_service.mark_error 异常 session={session_id}: {mark_err}"
                    )
            # 失败轮用户消息补落库（2026-11-25，设计 runner-interrupt-observability-design.md §3）：
            # user 写入随 success 批量写推迟到此，processor 异常时若直接 return，
            # 用户消息在接待页历史永久缺失（聊易 trace 1c300ad9 事故：客户问过
            # 「重新出一版」无据可查）。与成功路径同构落库 user + 失败占位
            # assistant（原子事务），占位口径与 _ensure_last_not_orphan_user 一致，
            # 避免末尾孤立 user；写库失败只记日志，不影响兜底话术发送。
            # 仅受理后失败轮落库（runner_accepted 由 ChannelRunnerAgent 轮询段打标）：
            # 受理前拒绝（CHANNEL_ACTOR_FORBIDDEN / CHANNEL_SESSION_MISMATCH 等）
            # 不得写入会话历史，否则他渠道用户的消息会污染会话上下文。
            try:
                _error_user_content = (
                    result.merged_input if result.was_merged else user_content
                )
                if _error_user_content and getattr(result, 'runner_accepted', False):
                    if result.was_merged and result.merged_from_msgids:
                        _error_user_metadata = {
                            "open_kfid": (user_metadata or {}).get("open_kfid", "")
                            if isinstance(user_metadata, dict) else "",
                            "merged_from_msgids": result.merged_from_msgids,
                            "merged_segments": result.merged_segments or [],
                        }
                    else:
                        _error_user_metadata = user_metadata
                    _error_attachments = (
                        result.merged_attachments_meta
                        if result.was_merged and result.merged_attachments_meta is not None
                        else user_attachments_meta
                    )
                    _error_write_ok = self.add_messages_batch_transactional(session_id, tenant_id, [
                        {
                            "role": "user",
                            "content": _error_user_content,
                            "message_type": message_type,
                            "attachments": _error_attachments or None,
                            "metadata": _error_user_metadata,
                            "created_at": user_received_at,
                        },
                        {
                            "role": "assistant",
                            "content": "[本次回复生成失败]",
                            "message_type": "text",
                        },
                    ])
                    if _error_write_ok is None:
                        logger.warning(
                            f"后端日志：error 路径用户消息补落库失败（事务回滚）session={session_id}"
                        )
            except Exception as persist_err:
                logger.opt(exception=True).error(
                    f"后端日志：error 路径用户消息补落库异常 session={session_id}: {persist_err}",
                )
            # 发送非空失败提示（与渠道入口外层兜底文案一致）；adapter 自身故障时
            # 不能再抛，避免掩盖原始错误。文案按请求作用域语言渲染（process_and_persist
            # 入口已按作用域 B 链 set）
            try:
                from src.core.i18n import t

                await send_response(t("channels.process_error"), [])
            except Exception as send_err:
                logger.opt(exception=True).error(
                    f"后端日志：error 路径失败提示发送异常 session={session_id}: {send_err}",
                )
            return {
                "status": "error",
                "response_text": "",
                "downloadable_files": [],
                "was_merged": result.was_merged,
                "merged_input": result.merged_input or "",
            }

        # ===== status == "success" =====
        # 结构化提问分段载荷（WP5，设计 §7.2）：净化前先摘下——sanitize 返回纯
        # str 会丢附加属性；分段文本由 ask_render 确定性渲染，无需净化。
        _ask_segments = getattr(result.response_text, "ask_segments", None)
        response_text = sanitize_llm_markdown(result.response_text or "")
        if _ask_segments is not None:
            # 净化返回了新纯 str 对象时重新挂载分段载荷（惰性导入避免循环依赖）
            from src.channels.runner_agent import ChannelAskResponse

            if getattr(response_text, "ask_segments", None) is None:
                response_text = ChannelAskResponse(str(response_text), ask_segments=_ask_segments)
        lease_token = result.lease_token
        async with _hold_prepared_delivery(
            session_queue, session_id, lease_token, prepare_response is not None,
            dispatcher=dispatcher, verbose_state=verbose_state,
        ) as check_ownership:
            if result.was_merged and record_service is not None:
                record_service.set_trace_merge_semantics(merge_role="merged_owner")
            # 合并方应持久化「合并后的输入」，否则用原始 user_content
            user_to_write = result.merged_input if result.was_merged else user_content
            # 合并方持久化附件元数据：优先用 session_queue 透传的 merged_attachments_meta
            # （含被取消方的附件元数据，避免语音被并入前一条消息后附件 local_path 丢失）
            if result.was_merged and result.merged_attachments_meta is not None:
                attachments_to_write = result.merged_attachments_meta
            else:
                attachments_to_write = user_attachments_meta
            # if result.was_merged:
                # tlog(
                #     "语音合并",
                #     "持久化用户消息 session={sid}..., was_merged=True, "
                #     "user_content_len={uc_len}, merged_input_len={mi_len}, "
                #     "write_len={w_len}, write_preview={w_prev!r}, "
                #     "user_meta_count={um_n}, merged_meta_count={mm_n}, write_meta_count={wm_n}",
                #     sid=session_id[:20],
                #     uc_len=len(user_content),
                #     mi_len=len(result.merged_input),
                #     w_len=len(user_to_write),
                #     w_prev=user_to_write[:120],
                #     um_n=len(user_attachments_meta) if user_attachments_meta else 0,
                #     mm_n=len(result.merged_attachments_meta) if result.merged_attachments_meta else 0,
                #     wm_n=len(attachments_to_write) if attachments_to_write else 0,
                # )

            # ===== final 持久化前：drain dispatcher 并冻结 verbose metadata（设计 §9.2 步骤 5）=====
            # 必须在构造 DB batch 之前完成：drain 超时会 cancel 并 await 实际发送 task，
            # 保证投递结果冻结后不再有晚到发送与落库竞态。
            if dispatcher is not None:
                try:
                    drain_timeout = None
                    if isinstance(verbose_feedback_config, VerboseFeedbackConfig):
                        drain_timeout = verbose_feedback_config.delivery_timeout_seconds + 1.0
                    await dispatcher.close_and_drain(timeout=drain_timeout)
                except Exception as drain_err:
                    logger.warning(
                        f"[VERBOSE] dispatcher drain 失败 session={session_id}: {drain_err}"
                    )
            verbose_state.close()
            verbose_entries = build_channel_verbose_metadata_entries(verbose_events, dispatcher)

            # 本轮 agent 产出的图片（ImageRef，如顾问二维码）：读取须在构造 batch 之前，
            # 落库到 assistant metadata.images 供外部接待页等历史消息渲染；
            # 发送链路不变，仍由 send_response 透传渠道 adapter
            agent_images: List[Dict[str, Any]] = []
            try:
                agent_images = list(getattr(result.response_text, "images", []) or [])
            except Exception:
                agent_images = []

            # Runner 路径不产生 tool_result 事件（collect_files_callback 收集不到），
            # 可下载文件由 ChannelRunnerAgent 从 snapshot.downloadableFiles 带回，
            # 此处合并进 downloadable_files；本地路径 files 恒为空，不受影响。
            try:
                _result_files = list(getattr(result.response_text, "files", []) or [])
            except Exception:
                _result_files = []
            _known_file_ids = {f.get("file_id") for f in downloadable_files}
            for _file in _result_files:
                if (
                    isinstance(_file, dict)
                    and _file.get("file_id")
                    and _file["file_id"] not in _known_file_ids
                ):
                    downloadable_files.append(dict(_file))
                    _known_file_ids.add(_file["file_id"])

            delivery_metadata: Dict[str, Any] = {}
            delivery_preparation_failed = False
            if prepare_response is not None and _ask_segments is None:
                # 结构化提问分段轮次跳过渠道交付准备（WP5）：wecom_kf 的长图合成
                # /完整 MD 文件准备对表单分段无意义，分段走纯文本逐段直发。
                try:
                    delivery_metadata = await prepare_response(response_text, downloadable_files) or {}
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.opt(exception=True).error(
                        "后端日志：渠道交付准备失败 session={}", session_id
                    )
                    delivery_preparation_failed = True
                    delivery_metadata = {"deliveryPreparationFailed": True}
                    if record_service is not None:
                        record_service.mark_error("渠道交付准备失败")

            # 构造批量写入的消息序列
            batch: List[Dict[str, Any]] = []
            if user_to_write:
                # 合并方用 session_queue 透传的 merged_from_msgids / merged_segments 构造 metadata，
                # 供撤回时按段重建 content。单条消息保留原 user_metadata（含 msgid）。
                if result.was_merged and result.merged_from_msgids:
                    merged_user_metadata = {
                        "open_kfid": (user_metadata or {}).get("open_kfid", "") if isinstance(user_metadata, dict) else "",
                        "merged_from_msgids": result.merged_from_msgids,
                        "merged_segments": result.merged_segments or [],
                    }
                else:
                    merged_user_metadata = user_metadata
                batch.append({
                    "role": "user",
                    "content": user_to_write,
                    "message_type": message_type,
                    "attachments": attachments_to_write if attachments_to_write else None,
                    "metadata": merged_user_metadata,
                    "created_at": user_received_at,
                })

            # tool 消息序列（wecom_kf 等需要持久化 tool_calls + tool 结果）
            for tm in tool_messages_collected:
                if tm.get("role") == "assistant" and tm.get("tool_calls"):
                    tm_metadata = {"tool_calls": tm["tool_calls"]}
                    if tm.get("reasoning_content"):
                        tm_metadata["reasoning_content"] = tm["reasoning_content"]
                    batch.append({
                        "role": "assistant",
                        "content": "",
                        "message_type": "text",
                        "metadata": tm_metadata,
                    })
                elif tm.get("role") == "tool":
                    tc = tm.get("content", "")
                    if isinstance(tc, (dict, list)):
                        tc = json.dumps(tc, ensure_ascii=False, default=str)
                    batch.append({
                        "role": "tool",
                        "content": tc,
                        "message_type": "text",
                        "metadata": {"tool_call_id": tm.get("tool_call_id", "")},
                    })

            # 最终 assistant 回复
            # assistant_metadata：优先用外部传入；否则当 downloadable_files 非空时自动构造
            final_assistant_metadata = assistant_metadata
            if final_assistant_metadata is None and downloadable_files:
                final_assistant_metadata = {"downloadableFiles": downloadable_files}
            if delivery_metadata:
                final_assistant_metadata = dict(final_assistant_metadata or {})
                final_assistant_metadata.update(delivery_metadata)
                if downloadable_files:
                    final_assistant_metadata["downloadableFiles"] = downloadable_files
            # verboseMessages 合并（设计 §10）：浅复制调用方 metadata（未知字段保留），
            # verboseMessages 为系统字段，按 eventId 去重后覆盖写入。本轮无 verbose 时
            # 不写该键，metadata 结构与历史消息完全一致（verbose 关闭零行为变化）。
            if verbose_entries:
                merged_metadata = dict(final_assistant_metadata) if final_assistant_metadata else {}
                merged_metadata["verboseMessages"] = verbose_entries
                final_assistant_metadata = merged_metadata
            # images 合并：图片落库与 verboseMessages 同策略，只在有值时写入该键，
            # 历史消息 metadata 结构不变
            if agent_images:
                merged_metadata = dict(final_assistant_metadata) if final_assistant_metadata else {}
                merged_metadata["images"] = agent_images
                final_assistant_metadata = merged_metadata

            batch.append({
                "role": "assistant",
                "content": response_text,
                "message_type": "text",
                "metadata": final_assistant_metadata,
            })

            # 事务化批量写入
            # tlog(
            #     "语音合并",
            #     "[持久化] session={sid}..., was_merged={merged}, "
            #     "user_content_len={uc_len}, user_content_preview={uc_prev!r}, "
            #     "merged_input_len={mi_len}, merged_input_preview={mi_prev!r}, "
            #     "user_to_write_len={uw_len}, user_to_write_full={uw_full!r}, "
            #     "batch_roles={roles}, response_len={r_len}, response_preview={r_prev!r}",
            #     sid=session_id[:20],
            #     merged=result.was_merged,
            #     uc_len=len(user_content),
            #     uc_prev=user_content[:120],
            #     mi_len=len(result.merged_input),
            #     mi_prev=result.merged_input[:120],
            #     uw_len=len(user_to_write),
            #     uw_full=user_to_write,
            #     roles=[m.get("role") for m in batch],
            #     r_len=len(response_text),
            #     r_prev=response_text[:120],
            # )
            check_ownership()
            write_ok = self.add_messages_batch_transactional(session_id, tenant_id, batch)
            if write_ok is None:
                logger.error(
                    f"后端日志：channel_messages 批量写入失败 session={session_id}，"
                    f"user 和 assistant 均未落库"
                )
                # 兜底：防御性补占位 assistant（新流程下 user+assistant 是同事务，
                # 要么都成功要么都失败，理论上 _ensure_last_not_orphan_user 不会触发；
                # 保留是为了兼容外部预置脏数据 / 极端历史回放场景）。
                self._ensure_last_not_orphan_user(session_id, tenant_id)
                # 记录失败到 record_service
                if record_service is not None:
                    try:
                        record_service.mark_error("批量写入失败")
                    except Exception as mark_err:
                        logger.warning(
                            f"后端日志：批量写入失败后 record_service.mark_error 异常: {mark_err}"
                        )
                # 通过 send_response 告知用户失败（如渠道决定），否则静默
                try:
                    check_ownership()
                    session_queue.mark_responding(session_id)
                    await send_response("", downloadable_files)
                except Exception as send_err:
                    logger.opt(exception=True).error(
                        f"后端日志：批量写入失败后 send_response 异常 session={session_id}: {send_err}",
                    )
                finally:
                    if prepare_response is None:
                        session_queue.mark_idle(session_id)
                        session_queue.finish_processing(session_id, lease_token)
                return {
                    "status": "error",
                    "response_text": "",
                    "downloadable_files": downloadable_files,
                    "was_merged": result.was_merged,
                    "merged_input": result.merged_input,
                }

            # 回填 trace.user_message_id（user 消息对应 batch[0]），用于 monitor.py
            # 精确匹配撤回状态。双轨覆盖：set_user_message_id 覆盖 trace_persist worker
            # 未处理的场景（内存 trace 携带该值写入），update_user_message_id UPDATE
            # 覆盖 worker 已处理的场景。整个回填失败只记 debug log，不影响业务。
            user_msg_id = None
            try:
                user_msg_id = (
                    write_ok[0]
                    if write_ok and batch and batch[0].get("role") == "user"
                    else None
                )
                if user_msg_id and record_service is not None:
                    tc = getattr(record_service, "trace_collector", None)
                    trace_id = None
                    if tc is not None:
                        tc.set_user_message_id(user_msg_id)  # 覆盖 worker 未处理
                        trace_id = tc.trace_id
                    if trace_id:
                        from src.core.trace_persist import update_user_message_id
                        update_user_message_id(trace_id, user_msg_id)  # 覆盖 worker 已处理
            except Exception as e:
                logger.debug(
                    f"后端日志：trace user_message_id 回填失败 session={session_id}: {e}"
                )

            # response_text 为空：区分两种来源——
            # 1) 本轮已成功转人工：回复按设计抑制为空（微信客服接口拒收
            #    后续机器人消息），属预期行为，降级 info 且不 mark_error
            #    （2026-11-26 巡检：该 WARNING 曾把正常转人工轮误报为
            #    「agent 返回空响应」并污染错误记录，见 weekly-2026-11-26）；
            # 2) agent 内部异常被吞掉返回空字符串 → 标记错误状态
            if not response_text:
                if has_successful_transfer_to_human(tool_messages_collected):
                    logger.info(
                        f"后端日志：本轮已成功转人工，回复按设计抑制 session={session_id}"
                    )
                else:
                    logger.warning(
                        f"后端日志：agent 返回空响应 session={session_id}，可能内部异常"
                    )
                    if record_service is not None:
                        try:
                            record_service.mark_error("agent 返回空响应")
                        except Exception as mark_err:
                            logger.warning(
                                f"后端日志：空响应后 record_service.mark_error 异常: {mark_err}"
                            )

            # 批量写入成功 → 记录完成
            if record_service is not None:
                try:
                    record_service.complete(response_text)
                except Exception as e:
                    logger.warning(f"后端日志：record_service.complete 异常: {e}")

            # 发送响应
            send_ok = False
            try:
                check_ownership()
                session_queue.mark_responding(session_id)
                # Phase 2 P2.3 CodeReview P0 修复：从本次执行结果读取累积的 ImageRef
                # 列表，透传给渠道 adapter（feishu/dingtalk 拆分发送，wecom_kf 不用）
                agent_images = []
                try:
                    agent_images = list(getattr(result.response_text, "images", []) or [])
                except Exception:
                    agent_images = []
                if not delivery_preparation_failed:
                    send_ok = await send_response(response_text, downloadable_files, agent_images)
            except Exception as e:
                logger.opt(exception=True).error(
                    f"后端日志：send_response 异常 session={session_id}: {e}",
                )
            finally:
                if prepare_response is None:
                    session_queue.mark_idle(session_id)
                    session_queue.finish_processing(session_id, lease_token)

            # send_response 失败的兜底：保留 _ensure_last_not_orphan_user 作为防御性兜底
            # （新流程下 user+assistant 同事务，理论上末尾不会是孤立 user；保留是防御性）
            if not send_ok:
                self._ensure_last_not_orphan_user(session_id, tenant_id)

            # recap 轮后异步沉淀任务（全部渠道单一收口，仅回复送达的轮次触发；
            # 失败不影响对话，trigger_recap 内部吞异常。docs/subagent/recap-mechanism-design.md §4.3）
            if send_ok:
                try:
                    from src.services.recap import trigger_recap

                    trigger_recap(
                        agent=agent,
                        session_id=session_id,
                        tenant_id=tenant_id,
                        user_content=result.merged_input or user_content,
                        assistant_reply=response_text,
                        round_message_id=user_msg_id,
                        record_service=record_service,
                        # Runner 路径 AgentResponse（result.response_text）带回当轮
                        # trace id（tr_<runner_id>）；兼容 Agent 路径为 None，
                        # trigger_recap 回退 collector 提取
                        trace_id=getattr(result.response_text, "trace_id", None),
                    )
                except Exception as e:
                    logger.warning(f"后端日志：recap 触发失败（不影响对话）session={session_id}: {e}")

            return {
                "status": "success",
                "send_ok": send_ok,
                "response_text": response_text,
                "downloadable_files": downloadable_files,
                "was_merged": result.was_merged,
                "merged_input": result.merged_input,
            }

    def make_send_response(
        self,
        *,
        adapter: Any,
        message_id: str,
        reply_to: str,
        extra_content: Optional[Dict[str, Any]] = None,
        log_tag: str = "Channel",
        pre_send: Optional[Callable[..., None]] = None,
        reply_budget: Optional[Any] = None,
    ) -> Callable[..., Awaitable[bool]]:
        """
        构造 send_response 回调，供 process_and_persist 使用。

        统一封装「构造 UnifiedResponse → adapter.send_message → 返回 bool」逻辑，
        消除各渠道调用点重复的 _send_response 内联定义。

        Args:
            adapter: 渠道适配器，必须有 async send_message(response: UnifiedResponse) -> bool
            message_id: 用于构造 resp_xxx 形式的响应消息ID
            reply_to: 回复目标（用户/群会话ID）
            extra_content: 额外的 content 字段（如 dingtalk 的 conversation_type）
            log_tag: 日志前缀（如 "[Tenant WeCom]"）
            pre_send: 发送前的钩子。支持两种签名：
                      ``pre_send()``（零参，行为不变）或 ``pre_send(delivery_id)``
                      （接收唯一投递 ID ``{message_id}:final``，设计 §9.4）
            reply_budget: 可选 owner 级回复预算（如 wecom_kf WeComKfReplyBudget），
                      注入 content 私有键由 wecom_kf adapter 消费；None 时行为不变

        Returns:
            async callable (response_text: str, downloadable_files: list, images: list = []) -> bool
        """
        # 方法内部 import，避免模块加载顺序问题
        from src.models.message import UnifiedResponse, DownloadableFileInfo

        async def _send_response(
            response_text: str,
            downloadable_files: list,
            images: Optional[List[Dict[str, Any]]] = None,
        ) -> bool:
            logger.debug(
                f"{log_tag} 开始发送回复: reply_to={reply_to}, "
                f"content_len={len(response_text) if response_text else 0}, "
                f"images_count={len(images) if images else 0}"
            )
            try:
                # 结构化提问分段（WP5，设计 §7.2）：response_text 携带 ask_segments
                # 载荷时逐段发送，发送事实在逐段结果确认处记录（成功一段记一段）。
                _ask_payload = getattr(response_text, "ask_segments", None)
                if isinstance(_ask_payload, dict) and _ask_payload.get("segments"):
                    return await _send_ask_segments(_ask_payload)
                if pre_send is not None:
                    _invoke_pre_send(pre_send, final_delivery_id(message_id))
                content: Dict[str, Any] = {"text": response_text}
                if extra_content is not None:
                    content.update(extra_content)
                if reply_budget is not None:
                    # 私有约定键：仅 wecom_kf adapter 消费（owner 级 5 次回复预算），
                    # 其他渠道忽略；不入库（UnifiedResponse.content 不参与持久化）
                    content["_kf_reply_budget"] = reply_budget
                # Phase 2 P2.3 CodeReview P0 修复：把 agent 累积的 ImageRef 写入 content.images
                # 渠道适配器通过 message.get_images() 读取
                if images:
                    content["images"] = images
                response = UnifiedResponse(
                    message_id=f"resp_{message_id}",
                    reply_to=reply_to,
                    content=content,
                    downloadable_files=[DownloadableFileInfo(**f) for f in downloadable_files],
                )
                send_result = await adapter.send_message(response)
                logger.info(
                    f"{log_tag} 回复发送{'成功' if send_result else '失败'}: "
                    f"reply_to={reply_to}"
                )
                return bool(send_result)
            except Exception as e:
                logger.error(f"{log_tag} send_response 异常: {e}")
                return False

        # ==================== 结构化提问分段发送（WP5，设计 §7.2） ====================

        def _ask_adapter_limit() -> Optional[int]:
            """渠道单条消息字节上限，取 adapter 现有配置（设计 §2.3）；未知返回 None。"""
            cfg = getattr(adapter, "_msg_config", None)
            if isinstance(cfg, dict) and isinstance(cfg.get("max_bytes"), int) and cfg["max_bytes"] > 0:
                return cfg["max_bytes"]
            value = getattr(adapter, "_max_bytes", None)
            return value if isinstance(value, int) and value > 0 else None

        async def _dispatch_ask_segment(text: str, index: int) -> bool:
            """单段按渠道对应发送方法投递（wecom=markdown、dingtalk=sampleMarkdown、
            feishu=post、wecom_kf=text）。改动收口在本层，不进各 adapter 分支。"""
            if pre_send is not None:
                # 需要注入投递上下文的渠道按段注入：每段独立 delivery id
                # （幂等键分离，后段不会被渠道侧去重吞掉；机制源于已清退的
                # 企微个人号 RPA 渠道）。
                _invoke_pre_send(pre_send, f"{message_id}:final:seg{index}")
            if hasattr(adapter, "send_ask_segment"):
                # wecom_kf：纯文本直发（绕过 renderer 长图合成），成功一段扣 1 预算。
                return bool(await adapter.send_ask_segment(text, reply_to, reply_budget))
            if hasattr(adapter, "send_markdown"):
                return bool(await adapter.send_markdown(text, reply_to))
            conversation_type = (extra_content or {}).get("conversation_type")
            if conversation_type is not None and hasattr(adapter, "send_long_message"):
                return bool(await adapter.send_long_message(text, reply_to, str(conversation_type)))
            if hasattr(adapter, "send_long_message"):
                # 飞书：markdown 经 builder 自动转 post（拆分逻辑复用既有实现）。
                return bool(await adapter.send_long_message(text, reply_to))
            # 兜底（仅有 send_message 的渠道）：单段构造 UnifiedResponse。
            content: Dict[str, Any] = {"text": text}
            for key, value in (extra_content or {}).items():
                if not str(key).startswith("_"):
                    content[key] = value
            response = UnifiedResponse(
                message_id=f"resp_{message_id}_seg{index}", reply_to=reply_to, content=content,
            )
            return bool(await adapter.send_message(response))

        async def _send_ask_segments(payload: Dict[str, Any]) -> bool:
            """结构化提问发送（分段/单条 → 发送 → 事实记录的实际接线）。

            - 单条渠道（kf，payload.single=True）：一表单一条消息，预算核算
              N=1，事实为单条粒度（sent 是/否 + 失败原因；重发=整条重发）；
            - 分段渠道（wecom/dingtalk/feishu）：首次投递按 adapter 现有配置重排
              分段（runner_agent 渲染用渠道默认上限，配置覆盖时以 adapter 为准），
              随后初始化逐段发送事实；重发（resend=True）：只发缺段，不再重排。
            - 失败停止并记失败原因；不新增渠道队列/投递服务/outbox。
            """
            from src.channels import ask_delivery, ask_render

            wait_id = str(payload.get("wait_id") or "")
            session_id = str(payload.get("session_id") or "")
            items = [dict(item) for item in payload.get("segments") or []
                     if isinstance(item, dict) and item.get("text")]
            if not items:
                logger.warning(f"{log_tag} 提问分段载荷为空，跳过发送")
                return False

            if payload.get("single"):
                return await _send_ask_single(payload, items, wait_id, session_id)

            if not payload.get("resend"):
                # 1) 按渠道现有配置重排（确定性渲染，内容不丢失）
                form = payload.get("form")
                limit = _ask_adapter_limit() or payload.get("limit_bytes")
                if isinstance(form, dict) and form.get("questions") and limit:
                    try:
                        rendered = ask_render.render_segments(form, int(limit))
                        if rendered:
                            items = [{"index": i, "text": t} for i, t in enumerate(rendered)]
                    except Exception as e:  # noqa: BLE001 - 重排失败按原分段发送
                        logger.warning(f"{log_tag} 提问分段按渠道配置重排失败: {e}")
                # 2) 事实初始化：登记完整分段全文（sent 为空，失败可经「重发」
                #    续传缺段）
                if wait_id and session_id:
                    ask_delivery.init_facts(
                        session_id, wait_id, [item["text"] for item in items])
            elif wait_id and session_id:
                ask_delivery.record_resend(session_id, wait_id)

            for item in items:
                index = int(item.get("index") or 0)
                try:
                    ok = await _dispatch_ask_segment(item["text"], index)
                except Exception as e:  # noqa: BLE001 - 单段异常收敛为失败并停止
                    logger.error(f"{log_tag} 提问分段发送异常 seg={index}: {e}")
                    ok = False
                if wait_id and session_id:
                    if ok:
                        ask_delivery.record_sent(session_id, wait_id, index)
                    else:
                        ask_delivery.record_failure(session_id, wait_id, index, "adapter send failed")
                if not ok:
                    # 失败停止：只保留已确认段事实，剩余由用户明确「重发」续传
                    logger.warning(f"{log_tag} 提问分段发送失败 seg={index}，停止后续段")
                    return False
            logger.info(
                f"{log_tag} 提问分段发送完成: wait_id={wait_id or '-'}, segments={len(items)}")
            return True

        async def _send_ask_single(payload: Dict[str, Any], items: List[Dict[str, Any]],
                                   wait_id: str, session_id: str) -> bool:
            """单条渠道（kf）发送：一表单一条消息（评审修正 §7.2）。

            - 首次投递：按 adapter 现有上限重排单条合并文本（超长依次精简
              intro/重复操作提示/选项 description），先登记单条事实（零预算场景
              也登记，预算恢复后可整条重发）；kf 预算核算 N=1（提问轮次不为
              final 预留），remaining=0 不发送并记失败原因。
            - 重发：整条重发（不再重排），重投次数记一次。
            - 仍超渠道单条硬限：kf 生成 Markdown 文件（提问确认单.md）以
              既有 file 消息完整发送（题号/选项完整；临时文件入租户 temp
              目录即删；失败如实记失败事实允许重发）。
            """
            from src.channels import ask_delivery, ask_render

            text = items[0]["text"]
            limit = _ask_adapter_limit() or payload.get("limit_bytes")
            if not payload.get("resend"):
                form = payload.get("form")
                if isinstance(form, dict) and form.get("questions") and limit:
                    try:
                        text = ask_render.render_single_message(form, int(limit))
                    except Exception as e:  # noqa: BLE001 - 重排失败按原文本发送
                        logger.warning(f"{log_tag} 提问单条合并重排失败: {e}")
                if wait_id and session_id:
                    ask_delivery.init_single_facts(session_id, wait_id, text)
            elif wait_id and session_id:
                ask_delivery.record_resend(session_id, wait_id)

            # kf 预算核算（N=1）：无可用额度不发送，事实保持未发送供「重发」续传
            if (hasattr(adapter, "send_ask_segment") and reply_budget is not None
                    and int(reply_budget.remaining) <= 0):
                logger.warning(f"{log_tag} 提问单条发送预算不足（remaining=0），本轮不发送")
                if wait_id and session_id:
                    ask_delivery.record_single_failure(session_id, wait_id, "reply budget exhausted")
                return False

            over_limit = bool(limit) and len(text.encode("utf-8")) > int(limit)
            kf_channel = hasattr(adapter, "send_ask_segment")
            if over_limit and kf_channel:
                # 三轮评审修正：合并精简后仍超 kf 单条硬限时，生成 Markdown
                # 文件以既有 file 消息发送——文件内容不受单条文本/长图高度
                # 限制，题号与选项完整到达（长图后处理超 20000px 会裁切且
                # truncated 曾被误记完整发送，本路径替代长图方案）。发送成功
                # 扣 1 预算记 sent；失败如实记失败事实，用户可「重发」重试
                # （重发走同一路径重新生成文件，存的是未截断全文）。
                send_file = getattr(adapter, "send_ask_file", None)
                if callable(send_file):
                    try:
                        ok = bool(await send_file(text, reply_to, reply_budget))
                    except Exception as e:  # noqa: BLE001 - 文件链路异常收敛为失败
                        logger.error(f"{log_tag} 提问文件生成/发送异常: {e}")
                        ok = False
                    if wait_id and session_id:
                        if ok:
                            ask_delivery.record_single_sent(session_id, wait_id)
                        else:
                            ask_delivery.record_single_failure(
                                session_id, wait_id, "ask file upload/send failed")
                    logger.info(
                        f"{log_tag} 提问文件发送完成: wait_id={wait_id or '-'}, sent={ok}")
                    return ok
                # 无文件能力的形态：不截断冒充完整，如实记失败允许「重发」重试。
                if wait_id and session_id:
                    ask_delivery.record_single_failure(
                        session_id, wait_id, "over channel limit and no file fallback")
                logger.error(f"{log_tag} 提问超渠道单条上限且无文件发送能力，不发送")
                return False
            # 无条数配额的渠道超限时，沿用其 adapter 既有的发送方式兜底
            # （单条长度限制按实际渠道处理，内容不丢）。
            try:
                ok = await _dispatch_ask_segment(text, 0)
            except Exception as e:  # noqa: BLE001 - 单条异常收敛为失败
                logger.error(f"{log_tag} 提问单条发送异常: {e}")
                ok = False
            if wait_id and session_id:
                if ok:
                    ask_delivery.record_single_sent(session_id, wait_id)
                else:
                    ask_delivery.record_single_failure(session_id, wait_id, "adapter send failed")
            logger.info(
                f"{log_tag} 提问单条发送完成: wait_id={wait_id or '-'}, sent={ok}")
            return bool(ok)

        return _send_response

    def make_send_verbose(
        self,
        *,
        adapter: Any,
        event_id: str,
        reply_to: str,
        extra_content: Optional[Dict[str, Any]] = None,
        log_tag: str = "[Verbose]",
        pre_send: Optional[Callable[..., None]] = None,
        reply_budget: Optional[Any] = None,
        reserve_for_final: int = 1,
    ) -> Callable[[Dict[str, Any], str], Awaitable[Any]]:
        """构造 send_verbose 闭包（Phase 3，设计 §9.3）。

        由 ChannelVerboseDispatcher 串行调用：``send_verbose(event, delivery_id)``。
        内部走 adapter 的低优先级 ``send_status_message(reserve_for_final)``，
        只构造纯文本 UnifiedResponse，不携带文件/图片/Markdown 长图；绝不调用
        普通 send_message（否则 verbose 可能占掉内部限流器最后一个额度）。
        任何异常都收敛为 StatusDeliveryResult，不向 dispatcher 泄漏。

        Args:
            adapter: 渠道适配器（需实现 send_status_message；未实现的渠道由基类
                     默认实现返回 suppressed_unsupported，不发送）
            event_id: 渠道入站消息 ID（与 make_send_response 的 message_id 同源）
            reply_to: 回复目标（与 final 一致，群聊同规则）
            extra_content: 额外 content 字段（如 dingtalk conversation_type，
                     保证群聊投递目标/conversation type 与 final 一致）
            pre_send: 发送前钩子，接收 delivery_id ``{eventId}:verbose:1``
            reply_budget: wecom_kf owner 级回复预算（可选）
            reserve_for_final: 最终交付预留条数；KF 完整文件交付使用 2，其他渠道默认 1
        """
        from src.channels.base import StatusDeliveryResult
        from src.models.message import UnifiedResponse

        async def _send_verbose(
            verbose_event: Dict[str, Any], delivery_id: str = ""
        ) -> StatusDeliveryResult:
            event = verbose_event if isinstance(verbose_event, dict) else {}
            text = str(event.get("data") or "").strip()
            if not text:
                return StatusDeliveryResult.suppressed_unsupported("empty verbose text")
            # kill switch 第二次读取（设计 §11）：dispatcher 真正发送前再读一次
            # 全局配置，force_disabled 时抑制尚未发送的在途提示
            try:
                from src.core.verbose_feedback import default_feedback_config

                if default_feedback_config().force_disabled:
                    return StatusDeliveryResult.suppressed_unsupported("force_disabled")
            except Exception:
                pass
            try:
                if pre_send is not None:
                    _invoke_pre_send(
                        pre_send, delivery_id or verbose_delivery_id(event)
                    )
                content: Dict[str, Any] = {"text": text}
                if extra_content is not None:
                    content.update(extra_content)
                if reply_budget is not None:
                    content["_kf_reply_budget"] = reply_budget
                response = UnifiedResponse(
                    message_id=f"verbose_{event_id}",
                    reply_to=reply_to,
                    content=content,
                )
                result = await adapter.send_status_message(response, reserve_for_final=reserve_for_final)
                if isinstance(result, StatusDeliveryResult):
                    return result
                # 防御：不规范 bool 返回按真值收敛
                return (
                    StatusDeliveryResult.sent()
                    if result
                    else StatusDeliveryResult.failed("adapter returned falsy")
                )
            except Exception as e:  # noqa: BLE001 - best-effort：不向 dispatcher 泄漏
                logger.warning(f"{log_tag} send_verbose 异常 delivery_id={delivery_id}: {e}")
                return StatusDeliveryResult.failed(f"send_verbose exception: {e}")

        return _send_verbose

    def _ensure_last_not_orphan_user(self, session_id: str, tenant_id: str) -> None:
        """
        异常兜底：检查 channel_messages 末尾是否为孤立 user（前一条也是 user 或表为空且末条是 user），
        若是则补一条 assistant 占位「[本次回复生成失败]」，避免下次加载出现连续 user。
        """
        try:
            last = self.get_last_message(session_id)
            if last and last.get("role") == "user":
                logger.warning(
                    f"后端日志：检测到孤立 user 末条 session={session_id}，补写 assistant 占位"
                )
                self.add_message(
                    session_id=session_id,
                    role="assistant",
                    content="[本次回复生成失败]",
                    message_type="text",
                    tenant_id=tenant_id,
                )
        except Exception as e:
            logger.opt(exception=True).error(
                f"后端日志：_ensure_last_not_orphan_user 异常 session={session_id}: {e}",
            )

    def find_session(
        self,
        channel_type: str,
        channel_user_id: str,
        channel_chat_id: str,
        tenant_id: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        查找已存在的会话（不创建新会话）

        Args:
            channel_type: 渠道类型
            channel_user_id: 渠道用户ID
            channel_chat_id: 渠道会话/群ID
            tenant_id: 租户ID

        Returns:
            会话信息字典，不存在返回 None
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM channel_sessions
                WHERE tenant_id = %s AND channel_type = %s AND channel_user_id = %s
                  AND channel_chat_id = %s
            """, (tenant_id, channel_type, channel_user_id, channel_chat_id))
            row = cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            result["context_data"] = self._parse_json_field(result.get("context_data"), {})
            result["metadata"] = self._parse_json_field(result.get("metadata"))
            return result

    def _has_is_recalled_column(self) -> bool:
        """检查 channel_messages 表是否有 is_recalled 列（迁移兼容性）"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'channel_messages' AND column_name = 'is_recalled'
            """)
            return cursor.fetchone() is not None

    def _has_status_column(self) -> bool:
        """检查 channel_messages 表是否有 status 列（迁移兼容性，软删除标记）"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'channel_messages' AND column_name = 'status'
            """)
            return cursor.fetchone() is not None

    def get_messages(
        self,
        session_id: str,
        limit: int = 50,
        before_message_id: Optional[str] = None,
        include_recalled: bool = False,
        include_compacted: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        获取会话消息

        Args:
            session_id: 会话ID
            limit: 限制条数
            before_message_id: 分页基准消息ID
            include_recalled: 是否包含已撤回的消息（默认 False，LLM 上下文用）
            include_compacted: 是否包含 compacted=true 的消息（v3.1）。
                默认 False：前端展示和 Agent 重建 memory 都自动跳过被压缩的历史消息。

        Returns:
            消息列表（按 created_at ASC 时间正序）
        """

        with get_db_connection() as conn:
            cursor = conn.cursor()
            placeholder = "%s"
            # v3.1: 默认过滤掉 compacted=true 的消息
            compacted_clause = "" if include_compacted else " AND (compacted = FALSE OR compacted IS NULL)"

            # 撤回消息过滤条件（兼容迁移前的数据库：is_recalled 列不存在时不启用过滤）
            has_recall_column = self._has_is_recalled_column()
            recall_condition = "" if (include_recalled or not has_recall_column) else "AND is_recalled = FALSE"

            # 失效消息过滤（status='invalid'，隐藏命令"新会话"软删除标记）。
            # 失效消息不再进入 LLM 上下文，但历史记录保留供外部接待页面查看。
            has_status_column = self._has_status_column()
            status_clause = " AND status = 'active'" if has_status_column else ""

            if before_message_id:
                cursor.execute(f"""
                    SELECT * FROM channel_messages
                    WHERE session_id = {placeholder} {recall_condition} {status_clause} AND id < (
                        SELECT id FROM channel_messages WHERE message_id = {placeholder}
                    )
                    {compacted_clause}
                    ORDER BY id ASC
                    LIMIT {limit}
                """, (session_id, before_message_id))
            else:
                # 取最近 N 条（按 id 倒序取 N 条），再正序返回，保证时间正序且保留最新上下文。
                # 直接 ORDER BY id ASC LIMIT N 会返回最老的 N 条，长会话会丢掉最近一轮对话。
                # v3.1: compacted_clause 用于过滤已压缩消息（默认排除）
                cursor.execute(f"""
                    SELECT * FROM (
                        SELECT * FROM channel_messages
                        WHERE session_id = {placeholder} {recall_condition}
                        {compacted_clause}
                        {status_clause}
                        ORDER BY id DESC
                        LIMIT {limit}
                    ) AS recent
                    ORDER BY id ASC
                """, (session_id,))

            rows = cursor.fetchall()
            messages = []
            for row in rows:
                msg = dict(row)
                msg["attachments"] = self._parse_json_field(msg.get("attachments"), [])
                msg["metadata"] = self._parse_json_field(msg.get("metadata"))
                messages.append(msg)

            # 记录撤回消息过滤情况（仅当列存在时统计）
            if not include_recalled and has_recall_column:
                recalled_count = sum(1 for m in messages if m.get("is_recalled"))
                # if recalled_count > 0:
                    # tlog(
                    #     "撤回消息",
                    #     "get_messages 过滤已撤回消息: session_id={session_id}, filtered={filtered}, total={total}",
                    #     session_id=session_id,
                    #     filtered=recalled_count,
                    #     total=len(messages),
                    # )

            return messages

    def _mark_following_assistant_recalled(
        self,
        cursor,
        session_id: str,
        after_id: int,
    ) -> Optional[int]:
        """
        标记紧随某条 user 消息之后的第一条 assistant 回复为已撤回。

        用户撤回输入后，基于该输入生成的 assistant 回复在下一轮上下文重建中
        也应被排除，否则 LLM 会把已失效的回复当作历史继续拼接。

        Args:
            cursor: 数据库游标（由调用方负责 commit）
            session_id: 会话 ID
            after_id: 被撤回的 user 消息 row id

        Returns:
            被标记的 assistant 消息 row id；未找到返回 None
        """
        cursor.execute("""
            SELECT id FROM channel_messages
            WHERE session_id = %s AND id > %s AND role = 'assistant'
            ORDER BY id ASC
            LIMIT 1
        """, (session_id, after_id))
        row = cursor.fetchone()
        if not row:
            return None
        assistant_id = row["id"]
        cursor.execute("""
            UPDATE channel_messages
            SET is_recalled = TRUE, recalled_at = NOW()
            WHERE id = %s
        """, (assistant_id,))
        return assistant_id

    def mark_recalled_message(
        self,
        session_id: str,
        recall_msgid: str,
        tenant_id: str = "",
    ) -> int:
        """
        标记已撤回的消息（单条消息或合并消息的部分撤回）

        Args:
            session_id: 会话ID
            recall_msgid: 被撤回的微信原始 msgid
            tenant_id: 租户ID

        Returns:
            被标记的消息数量
        """
        import json

        # 迁移兼容：is_recalled 列不存在时，直接返回 0
        if not self._has_is_recalled_column():
            # tlog(
            #     "撤回消息",
            #     "数据库尚未迁移，is_recalled 列不存在，跳过标记: session_id={session_id}, msgid={msgid}",
            #     session_id=session_id,
            #     msgid=recall_msgid,
            # )
            return 0

        with get_db_connection() as conn:
            cursor = conn.cursor()

            # ===== 情况1：单条消息命中（metadata.msgid = recall_msgid）=====
            cursor.execute("""
                SELECT id, content, metadata FROM channel_messages
                WHERE session_id = %s AND metadata::jsonb->>'msgid' = %s
            """, (session_id, recall_msgid))
            single_row = cursor.fetchone()

            if single_row:
                cursor.execute("""
                    UPDATE channel_messages
                    SET is_recalled = TRUE, recalled_at = NOW()
                    WHERE id = %s
                """, (single_row["id"],))
                # 同步标记紧随其后的 assistant 回复：用户撤回输入后，
                # 基于该输入生成的回复在下一轮上下文里也应失效。
                assistant_row_id = self._mark_following_assistant_recalled(
                    cursor, session_id, single_row["id"]
                )
                conn.commit()
                # tlog(
                #     "撤回消息",
                #     "标记单条消息已撤回: session_id={session_id}, msgid={msgid}, "
                #     "row_id={row_id}, assistant_row_id={assistant_row_id}",
                #     session_id=session_id,
                #     msgid=recall_msgid,
                #     row_id=single_row["id"],
                #     assistant_row_id=assistant_row_id,
                # )
                return 1

            # ===== 情况2：合并消息命中（metadata.merged_from_msgids 包含 recall_msgid）=====
            cursor.execute("""
                SELECT id, content, metadata FROM channel_messages
                WHERE session_id = %s
                  AND jsonb_exists(metadata::jsonb->'merged_from_msgids', %s)
            """, (session_id, recall_msgid))
            merged_row = cursor.fetchone()

            if merged_row:
                metadata = self._parse_json_field(merged_row.get("metadata"), {})
                merged_segments = metadata.get("merged_segments", [])
                merged_from_msgids = metadata.get("merged_from_msgids", [])
                recalled_part_msgids = metadata.get("recalled_part_msgids", [])

                # 过滤掉被撤回的段，重建 content
                remaining_segments = [
                    seg for seg in merged_segments
                    if seg.get("msgid") != recall_msgid
                ]

                if len(remaining_segments) == len(merged_segments):
                    # 未找到对应段，降级为整条标记撤回
                    cursor.execute("""
                        UPDATE channel_messages
                        SET is_recalled = TRUE, recalled_at = NOW()
                        WHERE id = %s
                    """, (merged_row["id"],))
                    conn.commit()
                    # tlog(
                    #     "撤回消息",
                    #     "合并消息部分撤回降级为整条撤回（未找到对应段）: "
                    #     "session_id={session_id}, msgid={msgid}, row_id={row_id}",
                    #     session_id=session_id,
                    #     msgid=recall_msgid,
                    #     row_id=merged_row["id"],
                    # )
                    return 1

                # 更新 metadata
                recalled_part_msgids.append(recall_msgid)
                metadata["recalled_part_msgids"] = recalled_part_msgids

                # 仅首次撤回时保存原始内容
                if "original_content_before_recall" not in metadata:
                    metadata["original_content_before_recall"] = merged_row["content"]

                # 重建 content
                new_content = "\n".join([seg.get("text", "") for seg in remaining_segments])
                metadata["merged_segments"] = remaining_segments

                # 所有段都被撤回时，整条标记为已撤回
                all_recalled = len(remaining_segments) == 0
                assistant_row_id: Optional[int] = None
                if all_recalled:
                    cursor.execute("""
                        UPDATE channel_messages
                        SET is_recalled = TRUE, recalled_at = NOW(), content = %s, metadata = %s
                        WHERE id = %s
                    """, (new_content, json.dumps(metadata, ensure_ascii=False), merged_row["id"]))
                    # 合并消息整条撤回时，同样标记配对 assistant 回复
                    assistant_row_id = self._mark_following_assistant_recalled(
                        cursor, session_id, merged_row["id"]
                    )
                else:
                    cursor.execute("""
                        UPDATE channel_messages
                        SET content = %s, metadata = %s
                        WHERE id = %s
                    """, (new_content, json.dumps(metadata, ensure_ascii=False), merged_row["id"]))

                conn.commit()
                # tlog(
                #     "撤回消息",
                #     "合并消息部分撤回重建: session_id={session_id}, msgid={msgid}, "
                #     "row_id={row_id}, segments_before={before}, segments_after={after}, "
                #     "all_recalled={all_recalled}, assistant_row_id={assistant_row_id}",
                #     session_id=session_id,
                #     msgid=recall_msgid,
                #     row_id=merged_row["id"],
                #     before=len(merged_segments),
                #     after=len(remaining_segments),
                #     all_recalled=all_recalled,
                #     assistant_row_id=assistant_row_id,
                # )
                return 1

            # ===== 情况3：未命中持久化消息，兜底清理合并缓冲区 =====
            # 撤回事件可能在消息已进 session_queue 合并窗口、尚未落库时到达。
            # 此时消息在 session_merge 缓冲区里，按 msgid 移除该段。
            try:
                from src.core.session_queue import session_queue
                removed = session_queue.remove_merge_segment(session_id, recall_msgid)
            except Exception as buf_err:
                # tlog(
                #     "撤回消息",
                #     "清理合并缓冲区异常: session_id={session_id}, msgid={msgid}, error={error}",
                #     session_id=session_id,
                #     msgid=recall_msgid,
                #     error=str(buf_err),
                # )
                removed = False

            # 竞态兜底：processor 可能已经把 buffer 里的输入读走并在跑 agent，
            # 后续落库时不会再走情况1/2；此处把 msgid 写入 recall_pending Set，
            # 让 add_messages_batch_transactional 落库前查一次，命中则直接
            # 打上 is_recalled=TRUE，避免撤回消息被当正常消息保存。
            try:
                from src.core.redis_client import redis_client
                pending_key = redis_client.make_key(CacheKeys.RECALL_PENDING, session_id)
                redis_client.sadd(pending_key, recall_msgid)
                redis_client.expire(pending_key, 300)  # 300s 覆盖 processor 最长运行时间
                # tlog(
                #     "撤回消息",
                #     "已登记 recall_pending: session_id={session_id}, msgid={msgid}, pending_key={key}",
                #     session_id=session_id,
                #     msgid=recall_msgid,
                #     key=pending_key,
                # )
            except Exception as pend_err:
                # tlog(
                #     "撤回消息",
                #     "登记 recall_pending 失败: session_id={session_id}, msgid={msgid}, error={error}",
                #     session_id=session_id,
                #     msgid=recall_msgid,
                #     error=str(pend_err),
                #     level="ERROR",
                # )
                pass

            # tlog(
            #     "撤回消息",
            #     "未命中持久化消息，兜底清理合并缓冲区: "
            #     "session_id={session_id}, msgid={msgid}, buffer_removed={removed}",
            #     session_id=session_id,
            #     msgid=recall_msgid,
            #     removed=removed,
            # )
            return 0

    def count_messages_by_session(
        self,
        session_id: str,
        include_compacted: bool = False,
        include_recalled: bool = False,
    ) -> int:
        """统计会话消息条数（v3.2 新增，用于压缩阈值快路径检查）。

        只 SELECT COUNT(*)，不拉数据，走 (session_id, created_at) 索引。

        Args:
            session_id: 会话 ID
            include_compacted: 是否包含 compacted=true 的消息。默认 False。
            include_recalled: 是否包含已撤回的消息。默认 False，与 get_messages
                保持一致。撤回消息不参与压缩（既不会被摘要、也不会被打 compacted
                标记），若计入 COUNT 会导致阈值误触发 + 死循环（撤回消息永远
                compacted=FALSE，每轮 COUNT 都重新数进去）。

        Returns:
            消息条数；查询异常时返回 0（容错，让阈值判断降级到 token 缓存）
        """
        placeholder = "%s"
        compacted_clause = "" if include_compacted else " AND (compacted = FALSE OR compacted IS NULL)"
        # 撤回消息过滤条件（兼容迁移前的数据库：is_recalled 列不存在时不启用过滤）
        has_recall_column = self._has_is_recalled_column()
        recall_condition = "" if (include_recalled or not has_recall_column) else " AND is_recalled = FALSE"
        # 软删除过滤：与 get_messages 口径对齐（status='invalid' 不进入 LLM 上下文，
        # 也不应计入压缩阈值，否则 invalid 消息永远 compacted=FALSE，COUNT 永远
        # >= 阈值 → 每轮触发压缩但 COMPRESS 区近空的消息死循环）
        has_status_column = self._has_status_column()
        status_clause = " AND status = 'active'" if has_status_column else ""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT COUNT(*) AS cnt FROM channel_messages "
                    f"WHERE session_id = {placeholder}{compacted_clause}{recall_condition}{status_clause}",
                    (session_id,),
                )
                row = cursor.fetchone()
                if not row:
                    return 0
                try:
                    return int(row.get("cnt") or 0)
                except (TypeError, ValueError):
                    return 0
        except Exception as e:
            logger.warning(
                f"ChannelSessionManager.count_messages_by_session failed: "
                f"sid={session_id}, err={e}"
            )
            return 0

    def get_conversation_context(
        self,
        session_id: str,
        max_messages: int = 20,
    ) -> List[Dict[str, str]]:
        """
        获取对话上下文（用于LLM）

        Args:
            session_id: 会话ID
            max_messages: 最大消息数

        Returns:
            LLM格式的消息列表
        """
        messages = self.get_messages(session_id, limit=max_messages)

        context = []
        for msg in messages:
            role = msg["role"]
            meta = msg.get("metadata") or {}
            # 人工客服消息（source=servicer）转为 assistant，与 agent._load_channel_history
            # 口径一致：客服侧发言（AI + 人工）统一对齐到 assistant，避免与真实 user 消息
            # 形成连续 user；保留 "[人工客服] " 前缀供 LLM 区分人工同事与自身发言
            if role == "user" and isinstance(meta, dict) and meta.get("source") == "servicer":
                role = "assistant"
            context.append({
                "role": role,
                "content": msg["content"],
            })

        return context

    def list_sessions(
        self,
        channel_type: Optional[str] = None,
        user_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        channel_chat_id: Optional[str] = None,
        subagent_id: Optional[str] = None,
        channel_user_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """
        列出会话

        Args:
            channel_type: 渠道类型过滤
            user_id: 用户ID过滤
            channel_user_id: 渠道侧用户ID过滤（可选，web_c C 端按验签身份列会话用）
            tenant_id: 租户ID过滤
            channel_chat_id: 渠道会话/群ID过滤（可选）。None 不过滤；
                空串匹配 NULL 或空串（legacy 会话）；非空精确匹配
            subagent_id: 数字员工ID过滤（可选）。None 不过滤；
                空串匹配 NULL 或空串（legacy 会话）；非空精确匹配
            limit: 限制条数

        Returns:
            会话列表
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()

            conditions = []
            values = []

            if tenant_id:
                conditions.append("tenant_id = %s")
                values.append(tenant_id)

            if channel_type:
                conditions.append("channel_type = %s")
                values.append(channel_type)

            if user_id:
                conditions.append(f"user_id = %s")
                values.append(user_id)

            if channel_user_id:
                conditions.append("channel_user_id = %s")
                values.append(channel_user_id)

            if channel_chat_id is not None:
                if channel_chat_id == "":
                    conditions.append("(channel_chat_id IS NULL OR channel_chat_id = '')")
                else:
                    conditions.append("channel_chat_id = %s")
                    values.append(channel_chat_id)

            if subagent_id is not None:
                if subagent_id == "":
                    conditions.append("(subagent_id IS NULL OR subagent_id = '')")
                else:
                    conditions.append("subagent_id = %s")
                    values.append(subagent_id)

            where_clause = " AND ".join(conditions) if conditions else "1=1"

            # PostgreSQL 不支持 LIMIT %s，需要直接拼接
            cursor.execute(f"""
                SELECT * FROM channel_sessions
                WHERE {where_clause}
                ORDER BY last_message_at DESC
                LIMIT {limit}
            """, values)

            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def update_session_by_channel_user(
        self,
        tenant_id: str,
        channel_type: str,
        channel_user_id: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """
        按渠道用户更新所有匹配会话的 metadata。

        Returns:
            更新的会话数量
        """
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE channel_sessions
                SET metadata = %s, updated_at = %s
                WHERE tenant_id = %s AND channel_type = %s AND channel_user_id = %s
            """, (json.dumps(metadata, ensure_ascii=False) if metadata else None, now,
                 tenant_id, channel_type, channel_user_id))
            conn.commit()
            updated_count = cursor.rowcount

            if updated_count > 0:
                cursor.execute("""
                    SELECT subagent_id, channel_chat_id FROM channel_sessions
                    WHERE tenant_id = %s AND channel_type = %s AND channel_user_id = %s
                """, (tenant_id, channel_type, channel_user_id))
                for row in cursor.fetchall():
                    delete_cached(CacheKeys.CHANNEL_SESSION, *self._session_cache_args(
                        tenant_id, channel_type, channel_user_id,
                        row["subagent_id"] or "", row["channel_chat_id"] or "",
                    ))

            return updated_count

    def get_session_by_id(self, session_id: str) -> Optional[Dict[str, Any]]:
        """
        按 session_id 直接查询渠道会话

        Args:
            session_id: 会话ID

        Returns:
            会话信息字典，不存在返回 None
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM channel_sessions WHERE session_id = %s
            """, (session_id,))
            row = cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            result["context_data"] = self._parse_json_field(result.get("context_data"), {})
            result["metadata"] = self._parse_json_field(result.get("metadata"))
            return result

    def update_context_token_count(self, session_id: str, token_count: int) -> bool:
        """更新渠道 session 的上下文 token 缓存（v3.1）。

        Agent 主循环每次 LLM 调用后写入最后一次 prompt_tokens + completion_tokens，
        供 ContextCompressionService._should_compress 优先读取。

        Args:
            session_id: 会话 ID
            token_count: 最后一次 LLM 调用的 prompt+completion token 数

        Returns:
            是否更新成功（session 不存在时返回 False）
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "UPDATE channel_sessions SET context_token_count = %s "
                    "WHERE session_id = %s",
                    (int(token_count), session_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.exception(
                    f"Failed to update channel context_token_count: session={session_id}, err={e}"
                )
                try:
                    conn.rollback()
                except Exception as rollback_err:
                    logger.error(f"rollback failed: {rollback_err}")
                return False

    def get_messages_paginated(
        self,
        session_id: str,
        content_search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """
        分页获取渠道会话消息（支持内容搜索，后台视图用，包含已撤回消息）

        Args:
            session_id: 会话ID
            content_search: 聊天内容搜索（可选）
            page: 页码
            page_size: 每页数量

        Returns:
            {"messages": [...], "total": int, "page": int, "page_size": int}
            消息含 is_recalled / recalled_at 字段（迁移兼容：列不存在时返回 False/None），
            部分撤回的合并消息 metadata.recalled_part_msgids 非空。
        """
        offset = (page - 1) * page_size
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 当前会话下的消息，工具调用类型消息不展示，且内容不为空
            conditions = ["session_id = %s", "role != 'tool'", "content != ''"]
            params = [session_id]

            if content_search:
                conditions.append("content LIKE %s")
                params.append(f"%{content_search}%")

            where_clause = " AND ".join(conditions)

            cursor.execute(f"SELECT COUNT(*) as cnt FROM channel_messages WHERE {where_clause}", params)
            total = cursor.fetchone()["cnt"]

            # 撤回字段（迁移兼容：is_recalled 列不存在时用 NULL 占位，前端统一按 False 处理）
            has_recall_column = self._has_is_recalled_column()
            recall_select = "is_recalled, recalled_at" if has_recall_column else "FALSE AS is_recalled, NULL AS recalled_at"

            cursor.execute(f"""
                SELECT message_id, session_id, role, content, message_type, attachments, metadata, created_at,
                       {recall_select}
                FROM channel_messages
                WHERE {where_clause}
                ORDER BY id DESC
                LIMIT %s OFFSET %s
            """, params + [page_size, offset])

            messages = []
            for row in cursor.fetchall():
                msg = dict(row)
                msg["attachments"] = self._parse_json_field(msg.get("attachments"), [])
                msg["metadata"] = self._parse_json_field(msg.get("metadata"))
                # 统一 is_recalled 类型为 bool（迁移前/NULL 场景）
                msg["is_recalled"] = bool(msg.get("is_recalled"))
                messages.append(msg)

        return {"messages": messages, "total": total, "page": page, "page_size": page_size}

    def delete_session(self, session_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        删除会话。目前该方法暂时没用，启用时需要注意“接待外部客户”页面需要展示 channel_sessions 和 channel_messages 的内容，所以原则上不应删除，而只能禁用（增加状态字段控制）

        Args:
            session_id: 会话ID
            tenant_id: 租户ID（可选，提供时额外校验租户归属）

        Returns:
            是否成功
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()

            if tenant_id:
                # 带租户校验的删除
                cursor.execute("""
                    DELETE FROM channel_messages WHERE session_id = %s AND tenant_id = %s
                """, (session_id, tenant_id))
                cursor.execute("""
                    DELETE FROM channel_sessions WHERE session_id = %s AND tenant_id = %s
                """, (session_id, tenant_id))
            else:
                # 删除消息
                cursor.execute("""
                    DELETE FROM channel_messages WHERE session_id = %s
                """, (session_id,))
                # 删除会话
                cursor.execute("""
                    DELETE FROM channel_sessions WHERE session_id = %s
                """, (session_id,))

            conn.commit()

            return cursor.rowcount > 0

    def delete_messages(self, session_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        仅删除会话中的消息，保留会话本身。隐藏命令“新会话”触发本方法

        除 channel_messages 外，同步清理 chat_context_summaries 中该会话的
        压缩记忆，否则清空后重建上下文会读到旧摘要。

        Args:
            session_id: 会话ID
            tenant_id: 租户ID（可选，提供时额外校验租户归属）

        Returns:
            是否成功
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()

            if tenant_id:
                cursor.execute("""
                    DELETE FROM channel_messages WHERE session_id = %s AND tenant_id = %s
                """, (session_id, tenant_id))
                deleted = cursor.rowcount > 0
                cursor.execute("""
                    DELETE FROM chat_context_summaries WHERE session_id = %s AND tenant_id = %s
                """, (session_id, tenant_id))
            else:
                cursor.execute("""
                    DELETE FROM channel_messages WHERE session_id = %s
                """, (session_id,))
                deleted = cursor.rowcount > 0
                cursor.execute("""
                    DELETE FROM chat_context_summaries WHERE session_id = %s
                """, (session_id,))

            conn.commit()
            # 失效该会话的消息列表缓存，避免读到清空前的旧消息
            try:
                from src.core.cache_utils import delete_cached_pattern
                delete_cached_pattern(CacheKeys.SESSION_MSGS, session_id, "")
            except Exception as cache_err:
                logger.warning(
                    f"channel_messages 清空后失效 SESSION_MSGS 缓存失败: "
                    f"sid={session_id}, err={cache_err}"
                )
            logger.info(f"后端日志：channel_messages + chat_context_summaries 已清空: session_id={session_id}")
            return deleted

    def soft_delete_messages(self, session_id: str, tenant_id: Optional[str] = None) -> bool:
        """
        软删除会话中的消息（status 置为 invalid），保留历史记录供外部接待页面查看。

        隐藏命令“新会话”触发本方法：消息不物理删除，但 LLM 上下文重建
        （get_messages）会过滤 status='invalid' 的消息，达到“新会话”效果；
        同时将 chat_context_summaries 中该会话的 active 摘要置为 superseded，
        否则重建上下文会读到旧压缩摘要（且后续压缩因部分唯一索引
        (session_id, source_type) WHERE status='active' 无法插入新摘要）。

        Args:
            session_id: 会话ID
            tenant_id: 租户ID（可选，提供时额外校验租户归属）

        Returns:
            是否有消息被标记为失效
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()

            if tenant_id:
                cursor.execute("""
                    UPDATE channel_messages SET status = 'invalid'
                    WHERE session_id = %s AND tenant_id = %s
                """, (session_id, tenant_id))
                updated = cursor.rowcount > 0
                cursor.execute("""
                    UPDATE chat_context_summaries
                    SET status = 'superseded', superseded_at = CURRENT_TIMESTAMP
                    WHERE session_id = %s AND tenant_id = %s AND status = 'active'
                """, (session_id, tenant_id))
            else:
                cursor.execute("""
                    UPDATE channel_messages SET status = 'invalid'
                    WHERE session_id = %s
                """, (session_id,))
                updated = cursor.rowcount > 0
                cursor.execute("""
                    UPDATE chat_context_summaries
                    SET status = 'superseded', superseded_at = CURRENT_TIMESTAMP
                    WHERE session_id = %s AND status = 'active'
                """, (session_id,))

            conn.commit()
            # 失效该会话的消息列表缓存，避免读到软删除前的旧消息
            try:
                from src.core.cache_utils import delete_cached_pattern
                delete_cached_pattern(CacheKeys.SESSION_MSGS, session_id, "")
            except Exception as cache_err:
                logger.warning(
                    f"channel_messages 软删除后失效 SESSION_MSGS 缓存失败: "
                    f"sid={session_id}, err={cache_err}"
                )
            logger.info(f"后端日志：channel_messages 已软删除（status=invalid）: session_id={session_id}")
            return updated# 全局会话管理器
channel_session_manager = ChannelSessionManager()
