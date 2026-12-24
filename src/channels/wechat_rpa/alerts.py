"""wechat_rpa 绑定运维告警扫描（M5，设计 §5.3/§9.2）。

由 APScheduler 每 60s 在 background 容器执行（src/scheduler/manager.py 注册），
逐个启用态绑定评估四类告警态：

- connector_offline  连接器离线：心跳快照缺失/陈旧连续 3 次（hb_miss 计数）
- account_offline    账号掉线：心跳 wechat_online=false 连续 3 次（掉线需账号
                     所有者手机确认，通知触达租户管理员，复用通知规则双闸门）
- config_drift       配置漂移：心跳上报账号昵称与绑定配置不符（平台侧心跳
                     handler 判定落快照；漂移期间不自动回复，见 pipeline.py 门控）
- circuit            发送熔断：风控突发熔断在途（平台侧 Redis）或连接器发送
                     driver 连续失败熔断（心跳 sender.circuit_open 上报）

告警态与计数全部存 Redis（wrc_alert 前缀，CacheKeys.WECHAT_RPA_ALERT），
不写进程内存（Gunicorn 多 worker 隔离规范）。通知只在告警态翻转（恢复 -> 在途）
瞬间发布；连接器离线/账号掉线/配置漂移触达通知（漂移 2026-12-24 用户裁决按
断联处理），发送熔断只进健康页告警合并不触达。账号掉线通知附登录二维码扫码
直链（掉线期连接器心跳持续上报，见 wechat_rpa_producer._login_qr_url）。

健康页消费：扫描结束写 wrc_alert:summary 汇总（TTL 150s），采集器
system_health/collector.py 的 _collect_wechat_rpa_section 只读该汇总。
"""

import json
import time
from typing import Any, Dict, List, Optional

from loguru import logger

from src.core.cache_utils import CacheKeys, delete_cached_pattern, get_cached, redis_client, set_cached

CHANNEL_TYPE = "wechat_rpa"

# 心跳判定参数（设计 §5.3：心跳间隔 60s，连续 3 次超时 → 连接器离线）
HEARTBEAT_INTERVAL_SEC = 60
HB_STALE_SEC = HEARTBEAT_INTERVAL_SEC * 3      # 快照 ts 距今超过 3 个间隔 = 陈旧
OFFLINE_ALERT_THRESHOLD = 3                    # 连续 3 次 → 告警在途
SCAN_INTERVAL_SEC = 60                         # 与调度间隔一致（manager.py）
STATE_TTL_SEC = 86400 * 2                      # 计数与告警态保留 2 天
SUMMARY_TTL_SEC = 150                          # 汇总快照 TTL（> 扫描间隔，健康页 15s 采集读）

ALERT_TYPES = ("connector_offline", "account_offline", "config_drift", "circuit")
# 需要通知触达的告警类型（2026-12-24 起 config_drift 也按断联触达：扫码登录
# 账号与接管账号配置不符 = 该绑定对租户不可用；circuit 仍仅健康页展示）
NOTIFY_ALERT_TYPES = ("connector_offline", "account_offline", "config_drift")

# 启用态绑定（连接器可连接 + 告警扫描范围）；draft 未连接、disabled/deleted 不扫
ENABLED_STATUSES = (None, "", "active", "enabled", "verified", "pending")


def _state_key(bind_id: str) -> str:
    return redis_client.make_key(CacheKeys.WECHAT_RPA_ALERT, "%s:state" % bind_id)


def summary_key() -> str:
    return redis_client.make_key(CacheKeys.WECHAT_RPA_ALERT, "summary")


def _empty_state() -> Dict[str, Any]:
    return {"hb_miss": 0, "offline_cnt": 0, "alerts": {}, "updated_at": int(time.time())}


def load_state(bind_id: str) -> Dict[str, Any]:
    raw = redis_client.get(_state_key(bind_id))
    if isinstance(raw, dict):
        state = raw
    elif isinstance(raw, str):
        try:
            state = json.loads(raw)
        except (ValueError, TypeError):
            state = {}
    else:
        state = {}
    merged = _empty_state()
    merged.update(state if isinstance(state, dict) else {})
    merged.setdefault("alerts", {})
    return merged


def _save_state(bind_id: str, state: Dict[str, Any]) -> None:
    state["updated_at"] = int(time.time())
    set_cached(CacheKeys.WECHAT_RPA_ALERT, "%s:state" % bind_id,
               value=state, ttl=STATE_TTL_SEC)


def is_drift(bind_id: str) -> bool:
    """配置漂移在途（回答管线门控：漂移期间不自动回复，设计 §4.2）。"""
    return bool(load_state(bind_id).get("alerts", {}).get("config_drift"))


def _evaluate_bind(bind: Dict[str, Any]) -> Dict[str, Any]:
    """评估单个绑定的告警态（纯判定，不落存储）。返回 (state, snapshot)。"""
    bind_id = bind.get("config_id") or ""
    state = load_state(bind_id)
    snap = get_cached(CacheKeys.WECHAT_RPA_HEARTBEAT, bind_id)
    snap = snap if isinstance(snap, dict) else None
    now = int(time.time())

    alerts = state["alerts"]

    # 1) 连接器离线：快照缺失或 ts 陈旧（心跳 TTL 300s > 判定窗口，按 ts 判陈旧）。
    #    从未见过心跳（pending 待连接、连接器尚未接入）不计数——待连接 ≠ 离线；
    #    一旦见过（hb_ever_seen），快照陈旧即正常累计
    if snap:
        state["hb_ever_seen"] = True
    if state.get("hb_ever_seen"):
        hb_ts = int(snap.get("ts") or 0) if snap else 0
        hb_stale = (not snap) or (now - hb_ts > HB_STALE_SEC)
        if hb_stale:
            state["hb_miss"] = int(state.get("hb_miss") or 0) + 1
        else:
            state["hb_miss"] = 0
        if state["hb_miss"] >= OFFLINE_ALERT_THRESHOLD:
            alerts.setdefault("connector_offline", {
                "since": now,
                "reason": "heartbeat_miss_%d" % state["hb_miss"],
            })
        else:
            alerts.pop("connector_offline", None)

    # 2) 账号掉线：wechat_online=false 连续 3 次（快照缺失时计数保留不累加，
    #    由 connector_offline 主导；恢复在线立即清零并解除）
    if snap and not snap.get("wechat_online"):
        state["offline_cnt"] = int(state.get("offline_cnt") or 0) + 1
    elif snap:
        state["offline_cnt"] = 0
    if state["offline_cnt"] >= OFFLINE_ALERT_THRESHOLD:
        alerts.setdefault("account_offline", {
            "since": now,
            "reason": "wechat_online_false_%d" % state["offline_cnt"],
        })
    else:
        alerts.pop("account_offline", None)

    # 3) 配置漂移：心跳 handler 判定落快照（config_drift=True）
    if snap and snap.get("config_drift"):
        alerts.setdefault("config_drift", {"since": now, "reason": "account_name_mismatch"})
    else:
        alerts.pop("config_drift", None)

    # 4) 发送熔断：平台侧风控熔断在途，或连接器发送 driver 熔断（心跳上报）
    from .rate_limit import rate_snapshot
    sender = (snap or {}).get("sender") or {}
    try:
        rate = rate_snapshot(bind_id)
    except Exception:
        rate = {}
    if rate.get("circuit_open") or sender.get("circuit_open"):
        reason = "connector_send_fail"
        if rate.get("circuit_open") and isinstance(rate.get("circuit"), dict):
            reason = "platform_%s" % (rate["circuit"].get("reason") or "circuit")
        alerts.setdefault("circuit", {"since": now, "reason": reason})
    else:
        alerts.pop("circuit", None)

    return state


def scan_once() -> Dict[str, Any]:
    """扫描一轮全部 wechat_rpa 绑定（APScheduler 60s 回调）。

    告警态翻转（恢复 -> 在途）时发布通知；结束写 wrc_alert:summary 供健康页读取。
    """
    from src.notifications.wechat_rpa_producer import publish_binding_alert
    from src.saas.db.channel_config_db import ChannelConfigDB

    started = time.time()
    try:
        binds = ChannelConfigDB.list_by_channel_type(CHANNEL_TYPE)
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 告警扫描读取绑定列表失败")
        return {"error": "list_bindings_failed"}

    rows: List[Dict[str, Any]] = []
    notified = 0
    for bind in binds:
        bind_id = bind.get("config_id") or ""
        if not bind_id:
            continue
        status = bind.get("status")
        if status in ("disabled", "deleted"):
            # 非启用态：清计数与告警态（删除同时清幂等/心跳等键由删除入口负责）
            delete_cached_pattern(CacheKeys.WECHAT_RPA_ALERT, bind_id + ":")
            continue
        if status not in ENABLED_STATUSES:
            # draft（草稿未连接）不扫描
            continue
        try:
            state = _evaluate_bind(bind)
        except Exception:
            logger.opt(exception=True).error("wechat_rpa 绑定告警评估失败 bind=%s", bind_id)
            continue
        _save_state(bind_id, state)
        config = bind.get("config") or {}
        snap = get_cached(CacheKeys.WECHAT_RPA_HEARTBEAT, bind_id) or {}
        row = {
            "bind_id": bind_id,
            "tenant_id": bind.get("tenant_id") or "",
            "name": bind.get("name") or "",
            "status": status or "active",
            "account_name": snap.get("account_name") or config.get("account_name") or "",
            "wechat_online": bool(snap.get("wechat_online")),
            "hb_age_sec": max(0, int(time.time()) - int(snap.get("ts") or 0)) if snap else None,
            "alerts": {k: v.get("reason") for k, v in state["alerts"].items()},
        }
        rows.append(row)
        # 告警态翻转 → 通知触达（account_name 取快照优先，缺省回落配置）
        for alert_type in NOTIFY_ALERT_TYPES:
            if alert_type in state["alerts"] and state["alerts"][alert_type].get("_notified"):
                continue
            if alert_type not in state["alerts"]:
                continue
            # 漂移通知 detail 传空：reason 码（account_name_mismatch）是运维口径，
            # 面向租户的恢复指引走 no_detail 文案（绑定详情「退出并重新登录」）
            drift_detail = "" if alert_type == "config_drift" \
                else (state["alerts"][alert_type].get("reason") or "")
            ok = publish_binding_alert(
                bind.get("tenant_id") or "", alert_type, bind_id,
                account_name=row["account_name"],
                account_wxid=snap.get("account_wxid") or config.get("account_wxid") or "",
                detail=drift_detail,
                # 漂移通知带接管账号昵称（配置侧预期值，文案与实际登录名对比）
                expected_account_name=config.get("account_name") or "")
            if ok:
                notified += 1
            # 发布失败也置位：本轮已翻转，避免每轮重复轰炸；下一轮翻转再触发
            state["alerts"][alert_type]["_notified"] = True
            _save_state(bind_id, state)

    summary = {
        "scanned_at": datetime_iso(),
        "elapsed_ms": int((time.time() - started) * 1000),
        "bindings": rows,
        "total": len(rows),
        "offline": sum(1 for r in rows if "connector_offline" in r["alerts"]),
        "account_offline": sum(1 for r in rows if "account_offline" in r["alerts"]),
        "drift": sum(1 for r in rows if "config_drift" in r["alerts"]),
        "circuit": sum(1 for r in rows if "circuit" in r["alerts"]),
        "notified": notified,
    }
    set_cached(CacheKeys.WECHAT_RPA_ALERT, "summary", value=summary, ttl=SUMMARY_TTL_SEC)
    if summary["offline"] or summary["account_offline"] or summary["drift"] or summary["circuit"]:
        logger.warning("wechat_rpa 告警扫描：offline={o} account_offline={a} drift={d} circuit={c}",
                       o=summary["offline"], a=summary["account_offline"],
                       d=summary["drift"], c=summary["circuit"])
    else:
        logger.debug("wechat_rpa 告警扫描正常 binds=%d", summary["total"])
    return summary


def get_summary() -> Optional[Dict[str, Any]]:
    """健康页采集器读取扫描汇总（只读）。"""
    cached = get_cached(CacheKeys.WECHAT_RPA_ALERT, "summary")
    return cached if isinstance(cached, dict) else None


def datetime_iso() -> str:
    import datetime as _dt
    return _dt.datetime.now().isoformat(timespec="seconds")
