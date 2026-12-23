"""wechat_rpa 风控限频（设计 §8.1，M4）。

计数器全部存 Redis（Gunicorn 多 worker 内存隔离规范）；键前缀 wrc_rate 已登记
CacheKeys/cache_usage.md。熔断期间入站照常落库、只暂停回复（恢复不补发）。
"""

import time
from typing import Any, Dict, Optional

from loguru import logger

from src.core.cache_utils import CacheKeys, redis_client

# 风控参数表默认值（设计 §8.1，可按 rate_profile 调整——Phase 1 单档）
ACCOUNT_DAILY_LIMIT = 200      # 单账号日发送上限
GROUP_DAILY_LIMIT = 30         # 单群单日回复上限
BURST_WINDOW_SEC = 600         # 突发窗口 10 分钟
BURST_LIMIT = 15               # 10 分钟内 >15 条触发熔断
BURST_PAUSE_SEC = 1800         # 熔断暂停 30 分钟
NIGHT_QUIET_HOURS = (23, 7)    # 夜间静默（Phase 1 无主动消息，仅占位）

# 融断/限流标注（落 outbound.metadata 与审计）
SUPPRESS_RATE_LIMIT = "suppressed_rate_limit"


def _day_key(bind_id: str, scope: str, key: str) -> str:
    day = time.strftime("%Y%m%d")
    return redis_client.make_key(CacheKeys.WECHAT_RPA_RATE,
                                 "%s:%s:%s:%s" % (bind_id, scope, key, day))


def _burst_key(bind_id: str) -> str:
    # 滑动近似：按 10 分钟桶计数（整点分桶，粒度足够）
    bucket = int(time.time() // BURST_WINDOW_SEC)
    return redis_client.make_key(CacheKeys.WECHAT_RPA_RATE,
                                 "%s:burst:%s" % (bind_id, bucket))


def _circuit_key(bind_id: str) -> str:
    return redis_client.make_key(CacheKeys.WECHAT_RPA_RATE, "%s:circuit" % bind_id)


def is_circuit_open(bind_id: str) -> bool:
    """发送失败熔断 / 突发熔断在途。"""
    return redis_client.exists(_circuit_key(bind_id))


def open_circuit(bind_id: str, reason: str, pause_sec: int = BURST_PAUSE_SEC) -> None:
    """打开熔断（发送失败连续 5 次由连接器经 ACK error 计数触发，或突发触发）。"""
    redis_client.set(_circuit_key(bind_id), {"reason": reason, "ts": int(time.time())},
                     ex=pause_sec)
    logger.warning("wechat_rpa 熔断打开 bind=%s reason=%s pause=%ss", bind_id, reason, pause_sec)


def check_and_count(bind_id: str, chat_id: str) -> Optional[Dict[str, Any]]:
    """出队前风控检查并计数（account/group 日限 + 突发熔断）。

    返回 None = 允许发送；返回 dict = 被限流，含 reason（调用方落 suppressed 标注）。
    """
    if is_circuit_open(bind_id):
        return {"reason": "circuit_open"}
    # 突发熔断（计数含本条：超限即本条暂停且打开熔断）
    burst = redis_client.incr(_burst_key(bind_id), ex=BURST_WINDOW_SEC)
    if burst > BURST_LIMIT:
        open_circuit(bind_id, "burst_%d_in_10min" % burst)
        return {"reason": SUPPRESS_RATE_LIMIT, "detail": "burst"}
    # 单账号日上限
    account_cnt = redis_client.incr(_day_key(bind_id, "acct", "all"), ex=86400 * 2)
    if account_cnt > ACCOUNT_DAILY_LIMIT:
        return {"reason": SUPPRESS_RATE_LIMIT, "detail": "account_daily"}
    # 单群单日上限
    group_cnt = redis_client.incr(_day_key(bind_id, "grp", chat_id), ex=86400 * 2)
    if group_cnt > GROUP_DAILY_LIMIT:
        return {"reason": SUPPRESS_RATE_LIMIT, "detail": "group_daily"}
    return None


def rate_snapshot(bind_id: str) -> Dict[str, Any]:
    """心跳/详情页观测快照（只读不计数）。"""
    circuit = redis_client.get(_circuit_key(bind_id))
    return {
        "circuit_open": bool(circuit),
        "circuit": circuit or {},
        "account_today": int(redis_client.get(_day_key(bind_id, "acct", "all")) or 0),
    }
