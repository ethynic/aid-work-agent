"""
渠道适配器工厂

从租户渠道配置（tenant_channel_configs 表）动态创建 ChannelAdapter 实例。

适配器实例按 (tenant_id, channel_type, config_id) 三元组缓存，避免每次回调都重新构造
导致 token 缓存 / 速率限制 / HTTP 连接池失效。同一租户同一渠道下不同 config_id 各自
独立缓存，互不驱逐。配置变更或删除时，调用 invalidate_adapter / invalidate_tenant
主动失效。
"""

import asyncio
import json
import time
from typing import Optional, Dict, Any, Tuple

from loguru import logger

from src.saas.db.channel_config_db import ChannelConfigDB


# 缓存项：(adapter, config_id, subagent_type, created_at, lock)
# 用 asyncio.Lock 串行化同一 key 的并发创建，避免重复构造
# 键三元组 (tenant_id, channel_type, config_id) 中 config_id 可能为 None（表示未指定，
# 命中后用解析出的实际 config_id 作为缓存键），调用方显式传入 config_id 时走精确匹配
_ADAPTER_CACHE: Dict[Tuple[str, str, Optional[str]], Dict[str, Any]] = {}
_CACHE_LOCKS: Dict[Tuple[str, str, Optional[str]], asyncio.Lock] = {}

# 缓存 TTL：超过后下次获取时重建（兜底，防止配置变更未触发 invalidate）
_CACHE_TTL_SECONDS = 3600

# 应用配置「通知用途」元键（企微渠道合并 2026-11-15、飞书通知接入 2026-11-15、
# 钉钉通知接入 2026-11-16，config.notify_usage）：notify_only=仅通知（纯服务端
# API 发消息凭据源，无回调链路）——不实例化对话渠道、不接回调；agent_only/both
# 仍是对话渠道。该键是配置元数据而非 adapter 构造参数，实例化前剔除。
_NOTIFY_USAGE_KEY = "notify_usage"
_NOTIFY_ONLY = "notify_only"
# 支持「通知用途」的渠道类型（与 saas/api/channel_config.py 口径一致）
_NOTIFY_USAGE_CHANNEL_TYPES = ("wecom", "feishu", "dingtalk")

# ==================== 媒体识别开关（2026-11-19） ====================
# 租户渠道 config JSON 可选字段：ASR 语音识别（默认开）、图片识别（默认关）。
# 识别会消耗租户积分（ASR 按次、图片走多模态/image_read VL），租户可按渠道关闭。
# 与 notify_usage 同为配置元数据而非 adapter 构造参数——构造器不接受未知关键字
# 参数，实例化前剥离，经 adapter.media_switches 注入（配置变更随缓存重建生效）。
MEDIA_SWITCH_KEYS = ("asr_enabled", "image_recognition_enabled")
# 键 → 缺省值（存量配置不含键时按缺省执行：ASR 保持现状开启、图片识别默认关闭）
DEFAULT_MEDIA_SWITCHES = {"asr_enabled": True, "image_recognition_enabled": False}
# 支持媒体识别开关的渠道类型
MEDIA_SWITCH_CHANNEL_TYPES = ("wecom", "wecom_kf", "dingtalk", "feishu")


def extract_media_switches(channel_type: str, config: Optional[dict]) -> Dict[str, bool]:
    """从渠道 config 提取媒体识别开关（布尔规整，非法/缺省回退缺省值）。

    非支持渠道类型返回空 dict；支持渠道返回的 dict 恒含全部键。
    """
    if channel_type not in MEDIA_SWITCH_CHANNEL_TYPES:
        return {}
    result: Dict[str, bool] = {}
    for key, default in DEFAULT_MEDIA_SWITCHES.items():
        val = (config or {}).get(key, default)
        result[key] = val if isinstance(val, bool) else default
    return result


def _is_notify_only(cfg: dict) -> bool:
    """应用配置是否为「仅通知」用途（对话渠道实例化时跳过；企微/飞书/钉钉同模式）。"""
    return (
        cfg.get("channel_type") in _NOTIFY_USAGE_CHANNEL_TYPES
        and (cfg.get("config") or {}).get(_NOTIFY_USAGE_KEY) == _NOTIFY_ONLY
    )


def _get_cache_lock(
    tenant_id: str, channel_type: str, config_id: Optional[str]
) -> asyncio.Lock:
    """获取某 (tenant_id, channel_type, config_id) 的创建锁"""
    key = (tenant_id, channel_type, config_id)
    if key not in _CACHE_LOCKS:
        _CACHE_LOCKS[key] = asyncio.Lock()
    return _CACHE_LOCKS[key]


def _is_expired(entry: Dict[str, Any]) -> bool:
    """缓存项是否过期"""
    return time.time() - entry.get("created_at", 0) > _CACHE_TTL_SECONDS


async def _is_cache_stale(entry: Dict[str, Any], config_id: str) -> bool:
    """缓存配置是否已过期：比对 DB 当前 updated_at 与缓存时记录版本。

    Gunicorn 多 worker 兜底：invalidate_adapter 只清处理修改请求所在 worker 的
    进程内缓存，其他 worker 下次回调靠本方法发现配置变更并强制重建。
    DB 读取失败时保守返回 False（沿用缓存，不阻断业务）。
    该方法位于缓存命中快速路径上（每个回调都会走到），同步 DB 查询用
    asyncio.to_thread 包裹，避免阻塞事件循环。
    """
    try:
        current_updated_at = await asyncio.to_thread(
            ChannelConfigDB.get_config_version, config_id
        )
    except Exception as e:
        logger.warning(
            f"[ChannelFactory] 配置版本校验失败，沿用缓存: config={config_id}, error={e}"
        )
        return False
    if current_updated_at is None:
        # 配置已被删除：视为过期，触发重建（重建时 _load_config 返回 None 会清缓存）
        return True
    return current_updated_at != entry.get("cfg_updated_at")


async def _build_adapter(tenant_id: str, channel_type: str, config: dict) -> Any:
    """构造 adapter 实例（同步构造 + 异步后置初始化）"""
    build_config = dict(config or {})
    # 渠道级 verbose_feedback 子配置（Phase 3，设计 §11）：非敏感配置统一挂到
    # adapter 实例属性，避免每个 adapter 构造器重复实现。必须从构造参数中移除——
    # wecom/dingtalk/feishu 构造器不接受未知关键字参数。
    verbose_feedback_cfg = build_config.pop("verbose_feedback", None)
    # 媒体识别开关（2026-11-19）：同为配置元键，剥离后经 adapter.media_switches
    # 注入；媒体门控点（channel_routes）从该属性读取，缺失时回退缺省值
    media_switches = extract_media_switches(channel_type, build_config)
    for _key in MEDIA_SWITCH_KEYS:
        build_config.pop(_key, None)
    adapter = ChannelFactory.create_adapter(channel_type, build_config)
    # 若 adapter 支持接收 tenant_id（用于租户隔离存储路径等），注入
    if hasattr(adapter, "set_tenant_id"):
        try:
            await adapter.set_tenant_id(tenant_id)  # type: ignore[attr-defined]
        except Exception as e:
            logger.warning(
                f"adapter.set_tenant_id 失败: tenant={tenant_id}, type={channel_type}, error={e}"
            )
    if verbose_feedback_cfg is not None:
        try:
            adapter.verbose_feedback = verbose_feedback_cfg
        except Exception as e:
            logger.warning(
                f"adapter.verbose_feedback 注入失败: tenant={tenant_id}, "
                f"type={channel_type}, error={e}"
            )
    if media_switches:
        try:
            adapter.media_switches = media_switches
        except Exception as e:
            logger.warning(
                f"adapter.media_switches 注入失败: tenant={tenant_id}, "
                f"type={channel_type}, error={e}"
            )
    return adapter


class ChannelFactory:
    """
    渠道适配器工厂

    根据渠道类型和配置字典创建对应的 ChannelAdapter 实例。
    适配器实例在进程内按 (tenant_id, channel_type, config_id) 三元组缓存，
    复用 token / 连接池 / 速率限制器。同租户同渠道不同 config_id 各自独立缓存。
    """

    # 渠道类型 → 适配器类（延迟导入）
    _ADAPTER_CLASSES = {
        "wecom": "src.channels.wecom.adapter.WeComAdapter",
        "wecom_kf": "src.channels.wecom_kf.adapter.WeComKfAdapter",
        "dingtalk": "src.channels.dingtalk.adapter.DingTalkAdapter",
        "feishu": "src.channels.feishu.adapter.FeishuAdapter",
        "web_c": "src.channels.web_c.adapter.WebCAdapter",
        "wechat_rpa": "src.channels.wechat_rpa.adapter.WechatRpaAdapter",
    }

    @classmethod
    def create_adapter(cls, channel_type: str, config: dict):
        """
        根据渠道类型和配置创建适配器（每次都新建实例，不走缓存）

        Args:
            channel_type: wecom / dingtalk / feishu
            config: 渠道凭证配置字典

        Returns:
            ChannelAdapter 实例
        """
        class_path = cls._ADAPTER_CLASSES.get(channel_type)
        if not class_path:
            raise ValueError(f"Unknown channel type: {channel_type}")

        # 延迟导入
        module_path, class_name = class_path.rsplit(".", 1)
        import importlib
        module = importlib.import_module(module_path)
        adapter_class = getattr(module, class_name)

        # 传入配置参数创建实例（notify_usage / 媒体识别开关为配置元键，非构造参数，
        # 剔除防 TypeError；verify 等直连路径同样经过此处）
        build_config = {
            k: v for k, v in (config or {}).items()
            if k != _NOTIFY_USAGE_KEY and k not in MEDIA_SWITCH_KEYS
        }
        return adapter_class(**build_config)

    @classmethod
    async def create_from_tenant_config(
        cls,
        tenant_id: str,
        channel_type: str,
        config_id: Optional[str] = None,
    ):
        """
        从租户 DB 配置创建适配器（带进程内缓存）

        缓存键为 (tenant_id, channel_type, effective_config_id) 三元组，
        同一租户同一渠道下不同 config_id 各自独立缓存，互不驱逐。

        Args:
            tenant_id: 租户 ID
            channel_type: 渠道类型
            config_id: 渠道配置 ID（可选）
                - 显式传入：按 (t, c, config_id) 精确命中缓存
                - 传 None：先从 DB 解析实际使用的 config_id（取 verified 优先），
                  再以该实际 config_id 作为缓存键。这样 None 调用与显式调用命中同一缓存槽，
                  不会产生孤儿缓存

        Returns:
            (adapter, config_id, subagent_type) 或 (None, None, None)
        """
        # Step 1: 解析 effective_config_id
        # config_id 为 None 时锁外先 _load_config 解析实际 config_id，
        # 用解析结果作为缓存键（避免 None 调用产生孤儿缓存，与显式调用共享缓存槽）
        cfg = None
        used_config_id: Optional[str] = None
        if config_id is None:
            cfg, used_config_id = cls._load_config(tenant_id, channel_type, None)
            if not cfg:
                return None, None, None
            effective_config_id = used_config_id
        else:
            effective_config_id = config_id

        cache_key = (tenant_id, channel_type, effective_config_id)

        # Step 2: 快速路径（命中未过期且配置版本未变化的缓存）
        entry = _ADAPTER_CACHE.get(cache_key)
        if entry and not _is_expired(entry) and not await _is_cache_stale(entry, effective_config_id):
            return entry["adapter"], entry["config_id"], entry.get("subagent_type")

        # Step 3: 锁内双重检查 + build（锁粒度收窄到 (t, c, config_id)）
        async with _get_cache_lock(tenant_id, channel_type, effective_config_id):
            entry = _ADAPTER_CACHE.get(cache_key)
            if entry and not _is_expired(entry) and not await _is_cache_stale(entry, effective_config_id):
                return entry["adapter"], entry["config_id"], entry.get("subagent_type")
            if entry:
                # 缓存已过期（TTL 或配置版本变化）：清掉旧实例，走重建
                _ADAPTER_CACHE.pop(cache_key, None)

            # 显式调用此时才 _load_config（None 调用上面已加载过）
            if cfg is None:
                cfg, used_config_id = cls._load_config(tenant_id, channel_type, config_id)
                if not cfg:
                    # 配置不存在时清掉旧缓存，避免下次还返回旧实例
                    _ADAPTER_CACHE.pop(cache_key, None)
                    return None, None, None

            try:
                adapter = await _build_adapter(tenant_id, channel_type, cfg["config"])
            except Exception as e:
                logger.error(
                    f"Failed to create adapter for tenant {tenant_id}/{channel_type}: {e}"
                )
                return None, None, None

            entry = {
                "adapter": adapter,
                "config_id": used_config_id,
                "subagent_type": cfg.get("subagent_type"),
                "cfg_updated_at": cfg.get("updated_at"),
                "created_at": time.time(),
            }
            _ADAPTER_CACHE[cache_key] = entry
            return adapter, used_config_id, cfg.get("subagent_type")

    @classmethod
    def load_media_switches(
        cls,
        tenant_id: str,
        channel_type: str,
        config_id: Optional[str] = None,
    ) -> Dict[str, bool]:
        """按租户渠道配置读取媒体识别开关（与 _load_config 选择口径一致）。

        供无 adapter 上下文的路径（如 wecom_kf 人工期/员工消息落库）按需查询；
        与 create_from_tenant_config 同源，配置变更经 cfg_updated_at 校验自然生效。
        同步 DB 查询，异步调用方需自行 asyncio.to_thread 包裹。
        查询失败回退缺省值（ASR 开、图片识别关，调用方按需降级）。
        """
        try:
            cfg, _ = cls._load_config(tenant_id, channel_type, config_id)
        except Exception as e:
            logger.warning(
                f"[ChannelFactory] 媒体识别开关读取失败，回退缺省: "
                f"tenant={tenant_id}, type={channel_type}, error={e}"
            )
            return dict(DEFAULT_MEDIA_SWITCHES)
        return extract_media_switches(channel_type, (cfg or {}).get("config"))

    @classmethod
    def _load_config(
        cls,
        tenant_id: str,
        channel_type: str,
        config_id: Optional[str],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """
        从 DB 读取配置，返回 (cfg, used_config_id)。

        优先按 config_id 精确查找；其次取已验证的配置；最后取第一条。
        config 为空 dict 的行视为不可用（仿真同步置空凭证 / 未填写的半成品配置），
        直接返回 None，避免进入 adapter 构造后报缺参 TypeError 刷 ERROR 日志。
        """
        if config_id:
            cfg = ChannelConfigDB.get_by_id(config_id)
            if cfg and cfg.get("tenant_id") == tenant_id and cfg.get("channel_type") == channel_type:
                # 应用配置「仅通知」用途（企微/飞书）：纯通知凭据源，不实例化
                # 对话渠道、不接回调（回调路由拿到 None 走既有 404 分支，不影响
                # 其他渠道）
                if _is_notify_only(cfg):
                    logger.info(
                        f"[ChannelFactory] 应用配置为仅通知用途，跳过创建对话 adapter: "
                        f"tenant={tenant_id}, type={channel_type}, config={config_id}"
                    )
                    return None, None
                if not cfg.get("config"):
                    logger.info(
                        f"[ChannelFactory] 渠道配置为空，跳过创建 adapter: "
                        f"tenant={tenant_id}, type={channel_type}, config={config_id}"
                    )
                    return None, None
                return cfg, config_id
            return None, None

        configs = ChannelConfigDB.list_by_tenant(tenant_id, channel_type)
        configs = [c for c in configs if c.get("config") and not _is_notify_only(c)]
        if not configs:
            return None, None

        for cfg in configs:
            if cfg.get("verified"):
                return cfg, cfg["config_id"]

        cfg = configs[0]
        return cfg, cfg["config_id"]

    @classmethod
    async def invalidate_adapter(
        cls,
        tenant_id: str,
        channel_type: str,
        config_id: Optional[str] = None,
        close: bool = True,
    ) -> None:
        """
        使缓存中的 adapter 失效（配置变更 / 删除时调用）

        Args:
            tenant_id: 租户 ID
            channel_type: 渠道类型
            config_id: 渠道配置 ID
                - 非空：精确失效 (t, c, config_id) 单条缓存
                - 为空：通配失效该 (tenant_id, channel_type) 下所有 config_id 的缓存
                        （配置变更场景下 config_id 通常已知，通配分支用于租户级清理）
            close: 是否调用 adapter.close() 释放 httpx 连接池
        """
        if config_id is not None:
            # 精确失效单条
            cache_key = (tenant_id, channel_type, config_id)
            entry = _ADAPTER_CACHE.pop(cache_key, None)
            if entry and close:
                await cls._close_adapter_safe(
                    entry.get("adapter"), tenant_id, channel_type, config_id
                )
            return

        # 通配失效：遍历 pop 所有 (t, c, *) 的键
        keys_to_remove = [
            k
            for k in list(_ADAPTER_CACHE.keys())
            if k[0] == tenant_id and k[1] == channel_type
        ]
        for key in keys_to_remove:
            entry = _ADAPTER_CACHE.pop(key, None)
            if entry and close:
                await cls._close_adapter_safe(
                    entry.get("adapter"), tenant_id, channel_type, key[2]
                )

    @staticmethod
    async def _close_adapter_safe(
        adapter: Any,
        tenant_id: str,
        channel_type: str,
        config_id: Optional[str],
    ) -> None:
        """安全关闭 adapter，吞异常仅记日志"""
        if not adapter or not hasattr(adapter, "close"):
            return
        try:
            await adapter.close()
        except Exception as e:
            logger.warning(
                f"adapter.close 失败: tenant={tenant_id}, type={channel_type}, "
                f"config={config_id}, error={e}"
            )

    @classmethod
    async def invalidate_tenant(cls, tenant_id: str) -> None:
        """使某租户所有渠道所有 config 的 adapter 失效（租户删除时调用）"""
        # 委托 invalidate_adapter 的通配分支，传入 close=True
        # 收集该租户下所有 (channel_type, config_id) 唯一组合后逐个通配清理
        channels_to_clear = {
            (k[1], k[2]) for k in list(_ADAPTER_CACHE.keys()) if k[0] == tenant_id
        }
        for channel_type, _config_id in channels_to_clear:
            # invalidate_adapter(config_id=None) 已能覆盖该 channel 下所有 config，
            # 多次调用同一 channel 是幂等的（pop 已不存在的 key 返回 None）
            await cls.invalidate_adapter(tenant_id, channel_type, config_id=None, close=True)

    @classmethod
    async def close_all(cls) -> None:
        """关闭所有缓存的 adapter（应用 shutdown 时调用）"""
        keys = list(_ADAPTER_CACHE.keys())
        for key in keys:
            entry = _ADAPTER_CACHE.pop(key, None)
            if not entry:
                continue
            adapter = entry.get("adapter")
            if adapter and hasattr(adapter, "close"):
                try:
                    await adapter.close()
                except Exception as e:
                    logger.warning(
                        f"adapter.close 失败: tenant={key[0]}, type={key[1]}, "
                        f"config={key[2]}, error={e}"
                    )
        logger.info(f"ChannelFactory 已关闭 {len(keys)} 个缓存 adapter")
