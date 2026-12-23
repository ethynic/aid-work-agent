"""租户渠道配置 CRUD 操作

wechat_mp 类型配置的特殊处理（公众号内容入知识库 WP4，设计 §4）：
- 敏感字段（secret / encoding_aes_key / callback_token）Fernet 加密
  （复用 src.wechat_mp.config_codec，无 listen_mode 副作用）
- callback_token 默认服务端生成（secrets.token_urlsafe）；WP11 起支持可选自定义
  （3~32 位字母数字，is_valid_callback_token 校验，留空/缺省仍服务端生成）
- 同租户同 appid 唯一（应用层检查 + DB 部分唯一索引兜底）
- 敏感字段不允许清空：缺失/空串/掩码/null 一律保留旧值
- 运行时三态字段（config_verified_at / last_event_at / last_error）更新时保留
- API 响应给前端时返回掩码

调用方约定：
- 服务端内部需要明文凭证时（callback_handler / verify 等），调
  get_by_id_decrypted 或直接用 wechat_mp_codec.decrypt_sensitive_fields
- API 响应给前端时调 get_by_id / list_by_tenant（敏感字段掩码）
"""

import json
import secrets
import uuid
from typing import Any, Dict, List, Optional

from loguru import logger

try:
    from psycopg2 import IntegrityError
except ImportError:  # psycopg2 未安装（开发/测试场景）
    IntegrityError = None  # type: ignore[assignment,misc]

from src.db.database import get_db_connection
from src.wechat_mp import config_codec as wechat_mp_codec

# 需要特殊处理的渠道类型
_WECHAT_MP_CHANNEL_TYPE = "wechat_mp"
# 企业微信应用通知（长任务企微应用通知，租户自备凭据；secret 加密/脱敏与
# wechat_mp 共用 wechat_mp_codec 机制，无 callback_token 服务端生成等 mp 特有逻辑）
_WECOM_APP_NOTIFY_CHANNEL_TYPE = "wecom_app_notify"
# 企微应用消息渠道（agent 对话接入；secret 明文存储——敏感字段加密机制不含该类型）
_WECOM_CHANNEL_TYPE = "wecom"
# 飞书应用消息渠道（agent 对话接入；secret 明文存储——同 wecom 不在加密范围）
_FEISHU_CHANNEL_TYPE = "feishu"
# 钉钉应用消息渠道（agent 对话接入；secret 明文存储——同 wecom/feishu 不在加密范围；
# 钉钉通知接入 2026-11-16 起支持通知用途）
_DINGTALK_CHANNEL_TYPE = "dingtalk"

# wechat_mp 运行时/三态字段：更新配置时若调用方未提供则保留旧值
# WP13-r1（CR P2-3 修复）：纳入清单源运行时状态与租户选择字段——前端旧快照
# 整体覆盖 update 时不再把绑定状态/回填进度/首次回填上限静默抹掉；
# list_last_sync_at 同为对账运行时写入场（CR 补全：旧快照保存不再丢失
# 「上次同步时间」，下次对账自愈前的展示口径）
_WECHAT_MP_RUNTIME_FIELDS = (
    "config_verified_at",
    "last_event_at",
    "last_error",
    "credential_version",
    "list_sync_status",
    "list_sync_mode",
    "list_session_at",
    "list_session_expire_at",
    "list_account_nickname",
    "list_sync_max_articles",
    "list_backfill_done",
    "list_last_sync_at",
)

# 清单源服务端拥有字段：由绑定/对账/模式切换等经 write_list_config_fields 写入，
# update 一律以库内值为准。前端配置快照可能携带扫码/同步前的旧状态，原样回传会把
# 刚扫码绑定写入的新状态覆盖回旧值（2026-09-21 agent2「扫码成功后一点保存又显示
# 已过期」事故根因），故 update 时传入值无条件丢弃。list_sync_max_articles 是
# 租户偏好（表单可编辑），不在此列。
_WECHAT_MP_SERVER_OWNED_LIST_FIELDS = (
    "list_sync_status",
    "list_session_at",
    "list_session_expire_at",
    "list_last_sync_at",
    "list_account_nickname",
    "list_sync_mode",
    "list_backfill_done",
)


def _is_wechat_mp(channel_type: Optional[str]) -> bool:
    return channel_type == _WECHAT_MP_CHANNEL_TYPE


def _is_wecom_app_notify(channel_type: Optional[str]) -> bool:
    return channel_type == _WECOM_APP_NOTIFY_CHANNEL_TYPE


def _has_sensitive_fields(channel_type: Optional[str]) -> bool:
    """该渠道类型 config 含需加密/脱敏的敏感字段（共用 wechat_mp codec 机制）。"""
    return _is_wechat_mp(channel_type) or _is_wecom_app_notify(channel_type)


class NotifyOnlyConflict(ValueError):
    "同一个租户和渠道已有仅通知配置。"


def _uses_notify_only(channel_type, config):
    return channel_type == "wecom_app_notify" or (
        channel_type in ("wecom", "feishu", "dingtalk") and config.get("notify_usage") == "notify_only"
    )


def _lock_notify_only(cursor, tenant_id, channel_type):
    family = "wecom" if channel_type == "wecom_app_notify" else channel_type
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                   (f"notify_only:{family}", tenant_id))
    return family


def _assert_notify_only_available(cursor, tenant_id, family, config_id=None):
    types = [family, "wecom_app_notify"] if family == "wecom" else [family]
    cursor.execute(
        '''SELECT 1 FROM tenant_channel_configs WHERE tenant_id=%s AND channel_type=ANY(%s)
           AND (%s::text IS NULL OR config_id<>%s)
           AND (channel_type='wecom_app_notify' OR config::jsonb->>'notify_usage'='notify_only')
           LIMIT 1''', (tenant_id, types, config_id, config_id))
    if cursor.fetchone():
        raise NotifyOnlyConflict("已有其他同渠道应用配置了仅通知，无法配置")


class ChannelConfigDB:
    """租户渠道配置数据库访问类"""

    @staticmethod
    def create(
        tenant_id: str,
        channel_type: str,
        config: dict,
        subagent_type: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """创建渠道配置。

        name 字段：用户自定义渠道名称，用于区分同租户多个同类渠道；可为空。
        """
        config_id = f"chan_{uuid.uuid4().hex[:12]}"
        config_to_write = dict(config or {})

        if _is_wechat_mp(channel_type):
            # WP11：callback_token 支持可选自定义（3~32 位字母数字，公众平台 Token 规则），
            # 留空/缺省仍由服务端生成（现状行为不变）；非法格式拒绝，防弱 token / 防串配置
            incoming_token = config_to_write.get("callback_token")
            if isinstance(incoming_token, str) and incoming_token.strip():
                custom_token = incoming_token.strip()
                if not wechat_mp_codec.is_valid_callback_token(custom_token):
                    raise ValueError("回调 Token 需为 3~32 位字母或数字")
                config_to_write["callback_token"] = custom_token
            else:
                config_to_write.pop("callback_token", None)
                config_to_write["callback_token"] = secrets.token_urlsafe(24)
            config_to_write.setdefault("enabled", True)
            config_to_write.setdefault("sync_interval_hours", 6)
            config_to_write["credential_version"] = 1
            # WP13-r1：首次回填上限入库前钳制（1~500 默认 100，越界记日志）
            config_to_write["list_sync_max_articles"] = (
                wechat_mp_codec.clamp_list_sync_max_articles(
                    config_to_write.get("list_sync_max_articles")
                )
            )
            # 同租户同 appid 唯一（DB 部分唯一索引兜底并发竞争）
            appid = str(config_to_write.get("appid") or "").strip()
            if appid and ChannelConfigDB._wechat_mp_appid_exists(tenant_id, appid):
                logger.warning(
                    f"wechat_mp 渠道配置创建被拒绝（同租户同 appid 已存在）：tenant_id={tenant_id}"
                )
                return None
            config_to_write = wechat_mp_codec.encrypt_sensitive_fields(config_to_write)

        if _is_wecom_app_notify(channel_type):
            # secret Fernet 加密落库（复用 wechat_mp codec，密文跳过二次加密）
            config_to_write = wechat_mp_codec.encrypt_sensitive_fields(config_to_write)

        with get_db_connection() as conn:
            cursor = conn.cursor()
            if _uses_notify_only(channel_type, config_to_write):
                family = _lock_notify_only(cursor, tenant_id, channel_type)
                _assert_notify_only_available(cursor, tenant_id, family)
            try:
                cursor.execute(
                    """
                    INSERT INTO tenant_channel_configs (config_id, tenant_id, channel_type, name, config, subagent_type)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """,
                    (
                        config_id,
                        tenant_id,
                        channel_type,
                        name,
                        json.dumps(config_to_write, ensure_ascii=False),
                        subagent_type,
                    ),
                )
                conn.commit()
                logger.info(f"Channel config created: {config_id} ({channel_type}, name={name})")
                return ChannelConfigDB.get_by_id(config_id)
            except Exception as e:
                # IntegrityError 为部分唯一索引拦截（如 wechat_mp 同租户同 appid
                # 唯一约束的并发竞争），向上抛出由 API 层给出友好提示（区分 400 与 500）
                if IntegrityError is not None and isinstance(e, IntegrityError):
                    logger.warning(
                        f"Channel config create 触发唯一约束冲突 "
                        f"(tenant={tenant_id}, type={channel_type}): {e}"
                    )
                    raise
                logger.error(f"Failed to create channel config: {e}")
                return None

    @staticmethod
    def get_config_version(config_id: str) -> Optional[Any]:
        """获取渠道配置的 updated_at 版本（轻量查询）。

        ChannelFactory 用它做 adapter 缓存跨 worker 失效校验：比对 DB 当前版本与
        缓存时的版本，发现配置变更即强制重建 adapter（invalidate_adapter 只能清
        处理修改请求所在 worker 的进程内缓存）。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT updated_at FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return row["updated_at"] if isinstance(row, dict) else row[0]

    @staticmethod
    def get_by_id(config_id: str) -> Optional[Dict[str, Any]]:
        """根据 ID 获取渠道配置。

        wechat_mp 类型返回的 config 中的敏感字段为**掩码**（用于 API 响应）。
        服务端内部需要明文时请用 ``get_by_id_decrypted``。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.mask_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def get_by_id_decrypted(config_id: str) -> Optional[Dict[str, Any]]:
        """根据 ID 获取渠道配置（敏感字段返回**明文**，仅供服务端内部使用）。

        用于 fetcher / poller / callback_handler / verify 等需要真实凭证的场景。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def get_by_tenant_and_id(
        tenant_id: str, config_id: str
    ) -> Optional[Dict[str, Any]]:
        """按 tenant_id + config_id 双重过滤查询（回调路由层用，含明文凭证）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tenant_channel_configs WHERE tenant_id = %s AND config_id = %s",
                (tenant_id, config_id),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def resolve_by_tenant_reference(
        tenant_id: str, channel_type: str, config_reference: str
    ) -> Optional[Dict[str, Any]]:
        """按业务 config_id 或历史数字主键解析同租户渠道配置。

        ``config_reference`` 来自公开路由，必须同时约束 tenant 和 channel_type，
        避免兼容历史数字 ID 时跨租户或跨渠道命中。返回结构与
        :meth:`get_by_tenant_and_id` 一致，敏感字段仅供服务端内部解密。
        """
        reference = str(config_reference or "").strip()
        if not reference:
            return None

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM tenant_channel_configs
                WHERE tenant_id = %s
                  AND channel_type = %s
                  AND (config_id = %s OR CAST(id AS TEXT) = %s)
                """,
                (tenant_id, channel_type, reference, reference),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def list_by_tenant(
        tenant_id: str, channel_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """列出租户的渠道配置（敏感字段返回掩码）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            if channel_type:
                cursor.execute(
                    "SELECT * FROM tenant_channel_configs WHERE tenant_id = %s AND channel_type = %s ORDER BY id DESC",
                    (tenant_id, channel_type),
                )
            else:
                cursor.execute(
                    "SELECT * FROM tenant_channel_configs WHERE tenant_id = %s ORDER BY id DESC",
                    (tenant_id,),
                )
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.mask_sensitive_fields(d["config"])
                results.append(d)
            return results

    @staticmethod
    def list_by_channel_type(
        channel_type: str, verified_only: bool = False
    ) -> List[Dict[str, Any]]:
        """按 channel_type 跨租户查询（含明文凭证，wechat_mp 类型敏感字段解密）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            if verified_only:
                cursor.execute(
                    "SELECT * FROM tenant_channel_configs WHERE channel_type = %s AND verified = 1",
                    (channel_type,),
                )
            else:
                cursor.execute(
                    "SELECT * FROM tenant_channel_configs WHERE channel_type = %s",
                    (channel_type,),
                )
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                results.append(d)
            return results

    @staticmethod
    def get_by_tenant_and_type_decrypted(
        tenant_id: str, channel_type: str
    ) -> Optional[Dict[str, Any]]:
        """按 tenant_id + channel_type 取最新一条配置（敏感字段**明文**）。

        仅供服务端内部运行时使用（如企微应用通知按 target 租户读取发送凭据）；
        API 响应一律走 list_by_tenant / get_by_id（掩码）。同租户同类型多条时
        取 id 最大（最新保存）一条。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM tenant_channel_configs
                WHERE tenant_id = %s AND channel_type = %s
                ORDER BY id DESC LIMIT 1
                """,
                (tenant_id, channel_type),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def get_latest_wecom_notify_usage_decrypted(tenant_id: str) -> Optional[Dict[str, Any]]:
        """取用于绑定的企微通知应用，优先「仅通知」，同用途取最新配置。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM tenant_channel_configs
                WHERE tenant_id = %s AND channel_type = %s
                  AND (config::jsonb)->>'notify_usage' IN (%s, %s)
                ORDER BY ((config::jsonb)->>'notify_usage'='notify_only') DESC, id DESC LIMIT 1
                """,
                (tenant_id, _WECOM_CHANNEL_TYPE, "both", "notify_only"),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def get_latest_feishu_notify_usage_decrypted(tenant_id: str) -> Optional[Dict[str, Any]]:
        """取用于绑定的飞书通知应用，优先「仅通知」，同用途取最新配置。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM tenant_channel_configs
                WHERE tenant_id = %s AND channel_type = %s
                  AND (config::jsonb)->>'notify_usage' IN (%s, %s)
                ORDER BY ((config::jsonb)->>'notify_usage'='notify_only') DESC, id DESC LIMIT 1
                """,
                (tenant_id, _FEISHU_CHANNEL_TYPE, "both", "notify_only"),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def get_latest_dingtalk_notify_usage_decrypted(tenant_id: str) -> Optional[Dict[str, Any]]:
        """取用于绑定的钉钉通知应用，优先「仅通知」，同用途取最新配置。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM tenant_channel_configs
                WHERE tenant_id = %s AND channel_type = %s
                  AND (config::jsonb)->>'notify_usage' IN (%s, %s)
                ORDER BY ((config::jsonb)->>'notify_usage'='notify_only') DESC, id DESC LIMIT 1
                """,
                (tenant_id, _DINGTALK_CHANNEL_TYPE, "both", "notify_only"),
            )
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["config"] = json.loads(d["config"]) if d.get("config") else {}
                if _has_sensitive_fields(d.get("channel_type")):
                    d["config"] = wechat_mp_codec.decrypt_sensitive_fields(d["config"])
                return d
            return None

    @staticmethod
    def update(
        config_id: str, config: dict, subagent_type: Optional[str] = None, name: Optional[str] = None
    ) -> bool:
        """更新渠道配置。

        wechat_mp 类型：敏感字段缺失/空串/掩码保留旧值，运行时三态字段保留，
        凭据/身份变更递增凭据版本并撤销回调验证态。

        name 字段：传 None 时不动；传空串则清空；传非空串则更新。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()

            # 先取现有配置（用于判断类型 + 保留运行时字段）
            cursor.execute(
                "SELECT tenant_id, channel_type, config FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False

            existing_channel_type = row["channel_type"] if isinstance(row, dict) else dict(row)["channel_type"]
            existing_config_raw = row["config"] if isinstance(row, dict) else dict(row)["config"]
            existing_config = (
                json.loads(existing_config_raw) if existing_config_raw else {}
            )

            new_config = dict(config or {})
            if existing_channel_type != "wecom_app_notify" and _uses_notify_only(existing_channel_type, new_config):
                # 同一行也可能被并发切换。加锁后重读用途。
                family = _lock_notify_only(cursor, row["tenant_id"], existing_channel_type)
                cursor.execute("SELECT config FROM tenant_channel_configs WHERE config_id=%s FOR UPDATE",
                               (config_id,))
                latest = cursor.fetchone()
                if not latest:
                    return False
                existing_config = json.loads(latest["config"] or "{}")
                if not _uses_notify_only(existing_channel_type, existing_config):
                    _assert_notify_only_available(cursor, row["tenant_id"], family, config_id)
            # WP11：wechat_mp 自定义回调 Token 标记（仅 wechat_mp 分支会赋值）
            custom_token = ""

            if _is_wechat_mp(existing_channel_type):
                # 清单源服务端拥有字段：无条件丢弃传入值（防旧快照覆盖刚扫码
                # 绑定的会话状态），随后由下方运行时字段保留逻辑回填库内值
                for k in _WECHAT_MP_SERVER_OWNED_LIST_FIELDS:
                    new_config.pop(k, None)

                # 保留运行时三态字段（前端不传时用旧值，避免被重置）
                for k in _WECHAT_MP_RUNTIME_FIELDS:
                    if k not in new_config and k in existing_config:
                        new_config[k] = existing_config[k]

                # WP11：callback_token 传入合法明文视为改密（旧 Token 失效，语义与
                # rotate_wechat_mp_token 一致：版本递增 + 撤销验证态 + verified 置 0）；
                # 缺失/空串/掩码（***开头）/null 保留 DB 原值（敏感字段不可清空的既有保护不变）
                incoming_token = new_config.get("callback_token")
                token_is_mask = isinstance(incoming_token, str) and incoming_token.startswith("***")
                token_blank = not isinstance(incoming_token, str) or not incoming_token.strip()
                if not token_blank and not token_is_mask:
                    custom_token = incoming_token.strip()
                    if not wechat_mp_codec.is_valid_callback_token(custom_token):
                        raise ValueError("回调 Token 需为 3~32 位字母或数字")
                    new_config["callback_token"] = custom_token
                else:
                    new_config.pop("callback_token", None)
                if not custom_token and existing_config.get("callback_token"):
                    new_config["callback_token"] = existing_config["callback_token"]

                # 敏感字段不允许清空：字段缺失、空串、掩码（***开头）或 null 一律保留 DB 原值
                # （公众号配置没有"清除凭据"场景，防误操作丢回调能力）
                for k in wechat_mp_codec.SENSITIVE_KEYS:
                    incoming = new_config.get(k)
                    is_mask = isinstance(incoming, str) and incoming.startswith("***")
                    is_blank = not isinstance(incoming, str) or incoming == ""
                    if (incoming is None or is_mask or is_blank) and existing_config.get(k):
                        # 旧值是密文，直接搬运；加密函数对密文会跳过
                        new_config[k] = existing_config[k]

                # 身份字段缺失回填（与敏感字段同策略，防前端快照缺字段静默抹掉 appid/original_id）；
                # appid 变更放行，撞同租户唯一索引时由 DB IntegrityError 上抛（API 层转 409，与 create 对称）
                for k in ("appid", "original_id"):
                    incoming = new_config.get(k)
                    if (not isinstance(incoming, str) or not incoming.strip()) and existing_config.get(k):
                        new_config[k] = existing_config[k]

                # WP13-r1：首次回填上限更新前钳制（1~500 默认 100，越界记日志；
                # 键缺失时上方保留清单已回填旧值，此处对存量脏数据同样规整）
                if "list_sync_max_articles" in new_config:
                    new_config["list_sync_max_articles"] = (
                        wechat_mp_codec.clamp_list_sync_max_articles(
                            new_config["list_sync_max_articles"]
                        )
                    )

                # 凭据/身份变更检测：callback_token 自定义改密 / appid / original_id /
                # encoding_aes_key 变更递增凭据版本并撤销回调验证态（设计 §4 密钥轮换与三态语义）
                credential_changed = (
                    bool(custom_token)
                    or new_config.get("appid") != existing_config.get("appid")
                    or new_config.get("original_id") != existing_config.get("original_id")
                    or (
                        isinstance(new_config.get("encoding_aes_key"), str)
                        and new_config["encoding_aes_key"]
                        and new_config["encoding_aes_key"] != existing_config.get("encoding_aes_key")
                    )
                )
                if credential_changed:
                    new_config["credential_version"] = int(existing_config.get("credential_version") or 1) + 1
                    new_config.pop("config_verified_at", None)

                # 加密敏感字段（密文跳过二次加密）
                new_config = wechat_mp_codec.encrypt_sensitive_fields(new_config)

            elif _is_wecom_app_notify(existing_channel_type):
                # secret 不允许清空：缺失/空串/掩码（***开头）一律保留 DB 原值
                # （密文直接搬运，编辑页掩码回显整体保存不掉凭据），再加密落库
                for k in wechat_mp_codec.SENSITIVE_KEYS:
                    incoming = new_config.get(k)
                    is_mask = isinstance(incoming, str) and incoming.startswith("***")
                    is_blank = not isinstance(incoming, str) or incoming == ""
                    if (incoming is None or is_mask or is_blank) and existing_config.get(k):
                        new_config[k] = existing_config[k]
                new_config = wechat_mp_codec.encrypt_sensitive_fields(new_config)

            # name 处理：None 表示不改；其他值（含空串）按传入值更新
            if name is None:
                cursor.execute(
                    """
                    UPDATE tenant_channel_configs
                    SET config = %s, subagent_type = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE config_id = %s
                """,
                    (json.dumps(new_config, ensure_ascii=False), subagent_type, config_id),
                )
            else:
                cursor.execute(
                    """
                    UPDATE tenant_channel_configs
                    SET config = %s, subagent_type = %s, name = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE config_id = %s
                """,
                    (json.dumps(new_config, ensure_ascii=False), subagent_type, name, config_id),
                )
            if _is_wechat_mp(existing_channel_type) and custom_token:
                # 传入自定义回调 Token 视为改密：与 rotate_wechat_mp_token 一致撤销
                # 列表页 verified 标志（config_verified_at 已在上方凭据变更分支撤销）
                cursor.execute(
                    """
                    UPDATE tenant_channel_configs
                    SET verified = 0, updated_at = CURRENT_TIMESTAMP
                    WHERE config_id = %s
                    """,
                    (config_id,),
                )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def set_verified(config_id: str, verified: bool = True) -> bool:
        """设置验证状态。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE tenant_channel_configs
                SET verified = %s, updated_at = CURRENT_TIMESTAMP
                WHERE config_id = %s
            """,
                (1 if verified else 0, config_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    # 绑定状态机合法值（M5，设计 §4.2；其余渠道恒为默认 active，不经过此方法）
    WECHAT_RPA_STATUSES = ("draft", "pending", "active", "disabled", "deleted")

    @staticmethod
    def set_status(config_id: str, status: str) -> bool:
        """更新绑定状态（wechat_rpa 状态机：draft→pending→active→disabled→deleted）。

        仅接受合法枚举值；流转校验（哪个状态允许转到哪个）由 API 层负责，
        本层只做值合法性拦截。
        """
        if status not in ChannelConfigDB.WECHAT_RPA_STATUSES:
            logger.warning(f"set_status 拒绝非法状态 '{status}' (config_id={config_id})")
            return False
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE tenant_channel_configs
                SET status = %s, updated_at = CURRENT_TIMESTAMP
                WHERE config_id = %s
            """,
                (status, config_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def delete(config_id: str) -> bool:
        """删除渠道配置。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM tenant_channel_configs WHERE config_id = %s", (config_id,)
            )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def is_subagent_used(tenant_id: str, subagent_type: str) -> bool:
        """检查某租户是否有渠道配置引用指定数字员工实例（副本实例删除守卫用）。"""
        if not tenant_id or not subagent_type:
            return False
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM tenant_channel_configs "
                "WHERE tenant_id = %s AND subagent_type = %s LIMIT 1",
                (tenant_id, subagent_type),
            )
            return cursor.fetchone() is not None

    @staticmethod
    def update_config_field(
        config_id: str, field_name: str, field_value: Any
    ) -> bool:
        """更新 config JSON 中的单个字段（如 last_event_at 等运行时状态）。

        用于 callback_handler 更新回调时间等增量更新场景，直接读-改-写（避免影响其他字段）。

        安全约束：禁止通过此函数写入敏感字段（secret / encoding_aes_key / callback_token）
        以及 listen_mode 字段。这些字段必须走 create/update 主路径，经过加密处理（防止 API 绕过）。
        """
        # 安全护栏：防止绕过主路径写入敏感字段或 listen_mode
        _PROTECTED_FIELDS = (
            set(wechat_mp_codec.SENSITIVE_KEYS)
            | {"listen_mode"}
        )
        if field_name in _PROTECTED_FIELDS:
            logger.warning(
                f"update_config_field 拒绝写入受保护字段 '{field_name}' "
                f"(config_id={config_id})；请走 ChannelConfigDB.update"
            )
            return False

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT config FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False
            raw = row["config"] if isinstance(row, dict) else dict(row)["config"]
            cfg = json.loads(raw) if raw else {}
            cfg[field_name] = field_value
            cursor.execute(
                "UPDATE tenant_channel_configs SET config = %s, updated_at = CURRENT_TIMESTAMP WHERE config_id = %s",
                (json.dumps(cfg, ensure_ascii=False), config_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def _wechat_mp_appid_exists(tenant_id: str, appid: str) -> bool:
        """检查租户是否已有同 appid 的 wechat_mp 配置（同租户同 appid 唯一）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM tenant_channel_configs "
                "WHERE tenant_id = %s AND channel_type = %s "
                "AND (config::jsonb)->>'appid' = %s LIMIT 1",
                (tenant_id, _WECHAT_MP_CHANNEL_TYPE, appid),
            )
            return cursor.fetchone() is not None

    @staticmethod
    def rotate_wechat_mp_token(config_id: str) -> Optional[str]:
        """重置 wechat_mp 回调 Token（密钥轮换，设计 §4）。

        生成新 token 加密入库，递增 credential_version 并撤销 config_verified_at/verified
        （旧 token 的事件随之验签失败被拒收）。其他敏感字段为密文，读-改-写原样保留。

        Returns:
            新 token 明文（仅此一次返回，供前端展示复制）；配置不存在或类型不符返回 None。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT channel_type, config FROM tenant_channel_configs WHERE config_id = %s",
                (config_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            d = dict(row)
            if d.get("channel_type") != _WECHAT_MP_CHANNEL_TYPE:
                return None
            cfg = json.loads(d["config"]) if d.get("config") else {}
            new_token = secrets.token_urlsafe(24)
            cfg["callback_token"] = wechat_mp_codec.encrypt_sensitive_fields(
                {"callback_token": new_token}
            )["callback_token"]
            cfg["credential_version"] = int(cfg.get("credential_version") or 1) + 1
            cfg.pop("config_verified_at", None)
            cursor.execute(
                """
                UPDATE tenant_channel_configs
                SET config = %s, verified = 0, updated_at = CURRENT_TIMESTAMP
                WHERE config_id = %s
                """,
                (json.dumps(cfg, ensure_ascii=False), config_id),
            )
            conn.commit()
            if cursor.rowcount > 0:
                logger.info(f"wechat_mp 回调 Token 已轮换: config_id={config_id}")
                return new_token
            return None
