"""DB 大字段治理：终态 runner checkpoint 与终态工具回执 result_json 定期瘦身。

背景（2026-12-10 243 磁盘审计）：主库备份日增 10 天内从 ~1M/天涨到 33M/天，根因
两处终态大 payload 无保留期：

- ``agent_runners.checkpoint``：completed 行累计携带执行树 payload 文本 ~356MB，
  终态后仅剩展示用途，执行树永不再读；
- ``local_tool_invocations.result_json``：B2B ``boss_resume_batch/next`` 单条回执
  MB 级，终态后调用方早已取走结果，落账仅剩审计小字段。

治理口径（绝不丢计费、不破坏终态语义）：

1. runner checkpoint 只清「已结算」的终态行——``status IN (completed, failed,
   cancelled)`` 且 ``settlement_status='settled'`` 且无未应用的 observed 回执
   （与 ``RunnerFinalizer.settle_ready`` 的补结算候选条件互补：待补结算行一律
   不碰）。清理后仅保留 ``cancel_reason`` 键（web_c 停止来源展示，
   public_runner 白名单读取）。
2. 工具回执 ``result_json`` 对全部终态行置空；``state/effect/error_code/
   credit_cost/finished_at`` 等审计字段原样保留。终态超过保留期后无任何读取方
   （调用方结果轮询在终态瞬间完成；dedupe 只比对绑定字段不读 result_json）。
3. 双侧均只清 payload 文本超过 ``PAYLOAD_MIN_BYTES`` 的行：小行不值得 UPDATE，
   也保证「保留 cancel_reason 后的残余行」不会每晚被重复选中改写。

调度：``src/scheduler/manager.py`` 注册每日 03:40 cron 调用 :func:`run_once`。
SQL 单批 ``LIMIT`` + ``FOR UPDATE SKIP LOCKED``，避免长事务与锁放大。
"""

from __future__ import annotations

from typing import Dict

from loguru import logger

from src.db.database import get_db_connection

# 保留期（天）：终态超过该时长的执行树/回执正文不再有任何消费方。
RETENTION_DAYS = 7

# 只清 payload 文本超过该阈值的行（字节）；小于该值的终态行保留原样。
PAYLOAD_MIN_BYTES = 4096

# 单批行数：批间提交，控制单事务持锁行数与 WAL 放大。
BATCH_SIZE = 500

# local_tool_invocations 终态集合（与 repository.TERMINAL_STATES 同值；
# 此处独立定义避免 import 拉起 repository 全链依赖）
_TERMINAL_STATES = ("succeeded", "failed", "cancelled", "unknown", "expired")


def cleanup_runner_checkpoints(retention_days: int = RETENTION_DAYS,
                               batch_size: int = BATCH_SIZE) -> int:
    """清空已结算终态 runner 的 checkpoint 执行树（保留 cancel_reason）。

    返回清理行数。补结算候选（settlement_status='pending' 或存在未应用 observed
    回执）一律跳过，保证 ``RunnerFinalizer.settle_pending_usage`` 读 checkpoint
    补结算的路径不受影响（计费不丢）。
    """
    total = 0
    while True:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE agent_runners
                SET checkpoint = CASE WHEN checkpoint ? 'cancel_reason'
                        THEN jsonb_build_object('cancel_reason', checkpoint->'cancel_reason')
                        ELSE NULL END
                WHERE runner_id IN (
                    SELECT runner_id FROM agent_runners
                    WHERE status IN ('completed', 'failed', 'cancelled')
                      AND settlement_status = 'settled'
                      AND updated_at < clock_timestamp() - make_interval(days => %s)
                      AND checkpoint IS NOT NULL
                      AND length(checkpoint::text) > %s
                      AND NOT EXISTS (
                          SELECT 1 FROM agent_runner_usage_receipts u
                          WHERE u.runner_id = agent_runners.runner_id
                            AND u.phase = 'observed' AND NOT u.applied)
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING runner_id
                """,
                (retention_days, PAYLOAD_MIN_BYTES, batch_size),
            )
            cleaned = len(cursor.fetchall())
            conn.commit()
        total += cleaned
        if cleaned < batch_size:
            break
    return total


def cleanup_tool_result_json(retention_days: int = RETENTION_DAYS,
                             batch_size: int = BATCH_SIZE) -> int:
    """置空终态工具回执的 result_json（保留 state/effect/error/credit_cost 审计字段）。

    返回清理行数。按 COALESCE(finished_at, claimed_at, created_at) 判龄，覆盖
    终态但 finished_at 为 NULL 的历史行。'unknown' 终态行置空后若再收到极晚回执，
    走 write_result 的 fresh late-result 路径新建 result_json，语义不变。
    """
    states = ",".join(f"'{s}'" for s in _TERMINAL_STATES)
    total = 0
    while True:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                UPDATE local_tool_invocations
                SET result_json = NULL
                WHERE id IN (
                    SELECT id FROM local_tool_invocations
                    WHERE state IN ({states})
                      AND result_json IS NOT NULL
                      AND COALESCE(finished_at, claimed_at, created_at)
                            < clock_timestamp() - make_interval(days => %s)
                      AND length(result_json::text) > %s
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id
                """,
                (retention_days, PAYLOAD_MIN_BYTES, batch_size),
            )
            cleaned = len(cursor.fetchall())
            conn.commit()
        total += cleaned
        if cleaned < batch_size:
            break
    return total


def run_once() -> Dict[str, int]:
    """执行一轮大字段治理（调度入口），返回 {checkpoints, result_json} 清理行数。"""
    checkpoints = cleanup_runner_checkpoints()
    result_json = cleanup_tool_result_json()
    if checkpoints or result_json:
        logger.info(
            f"后端日志：DB 大字段治理完成 checkpoint 清理 {checkpoints} 行, "
            f"result_json 清理 {result_json} 行 (retention={RETENTION_DAYS}d)"
        )
    else:
        logger.debug("后端日志：DB 大字段治理本轮无可清理行")
    return {"checkpoints": checkpoints, "result_json": result_json}
