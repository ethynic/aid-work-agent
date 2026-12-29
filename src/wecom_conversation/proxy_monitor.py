"""企微代理任务后台监控循环与持久队列（代理任务契约 §3/§4，设计 §9.3，P5）。

宿主（契约 Q1 裁决）：background_runner 进程内 APScheduler 轮询（注册见
src/scheduler/manager.py，间隔 10s，max_instances=1 整轮未完成不重叠）；
调度器有 manager 级 Redis 锁，同一设备/账号全集群只有一个循环持有者。
每个 tick 汇总 running 任务和监控目标，按（租户/用户/设备/企微账号）分组；
已声明并行读的设备用独立调用槽，旧设备沿组锁串行。触发为固定 10s 栅格
（max_instances=1），错过的触发合并为至多一次补跑（coalesce，宽限 300s），
不承诺每会话严格 10s（设计 §9.3）。

wb1_cursor 是下一轮可用的原始源游标；入站分页读至末页或读段上限后冻结候选与时间线。
批次结案成功时核定同时提交源游标和单独的入站处理上界；失败保留源游标重新读取。
latest_seen_msg_id 记录最近读到的位置。同会话只有一个未决批，旧发送的观察只用于核对。
"""
from __future__ import annotations

import asyncio
import json
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import time as _recovery_clock

from loguru import logger

from . import proxy_batch_read, proxy_settlement, proxy_tasks
from .proxy_api import MONITOR_PAGE_SIZE, READ_MAX_PAGES

# 监控读只核对读取能力（发送核对属 P6 派发路径，契约 §3 启动条件已含三者）
from .operations import READ_MANY, parallel_monitor_operation

_MONITOR_REQUIRED_TOOLS = (READ_MANY,)

# Occupied device turns and vanished read slots remain transient queue conditions.
_TRANSIENT_READ_CODES = frozenset({
    'BUSY', 'LOCAL_RECOVERY_BUSY', 'WECOM_MONITOR_READ_LOST', 'WECOM_SCHEDULED_TURN',
})

_ANSWER_READ_BLOCKING_STATUSES = (
    proxy_tasks.BATCH_PENDING, proxy_tasks.BATCH_RUNNING, proxy_tasks.BATCH_WAITING,
    proxy_tasks.BATCH_FAILED,
)


def _proxy_api():
    """受信读取与设备闸门沿 P4 API 层（延迟导入，保持本模块轻量可测）。"""
    from . import proxy_api
    return proxy_api


# 组级互斥锁（P6 派发协调）：同进程内监控组读与派发器的"占用＋提交"临界区
# 互斥（try-acquire，抢不到本轮跳过），双向不与对方抢占同一设备 CLI；跨进程
# 单持有者由调度器 manager 级 Redis 锁保证（Q1）。
_group_locks_guard = threading.Lock()
_group_locks: dict = {}
_dispatch_turns: set = set()
_read_round_offsets: dict = {}
@dataclass(frozen=True)
class _ReadOutcome:
    healthy: bool = False
    retry_at: float | None = None
    account_failure: bool = False
    in_flight: str | None = None
    batch_created: bool = False
    change_detected: bool = False
    priority_matches: tuple = ()


_NO_READ = _ReadOutcome()
_READ_OK = _ReadOutcome(healthy=True)
_READ_FAILED = _ReadOutcome()


def clear_retry_backoff(key, target_id=None, *, all_group=False, early=False):
    """Release matching persisted pauses without invalidating an outstanding read."""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        changes = proxy_tasks._clear_retry_backoff_in_tx(conn.cursor(), key, target_id=target_id,
                                                         all_group=all_group, early=early)
        conn.commit()
    return changes


def _device_fingerprint(device):
    digests = (device.get('capabilities_json') or {}).get('plugin_manifest_digests') or {}
    return f"{device.get('runtime_version') or ''}:{digests.get('wecom') or ''}"


def group_lock(key):
    """同设备/账号组的互斥锁（监控读与 P6 派发共用，惰性创建）。"""
    with _group_locks_guard:
        lock = _group_locks.get(key)
        if lock is None:
            lock = _group_locks[key] = threading.Lock()
        return lock


def request_dispatch_turn(key):
    """派发抢锁失败后，请监控下一轮给本设备一次派发机会。"""
    with _group_locks_guard:
        _dispatch_turns.add(key)


def clear_dispatch_turn(key):
    with _group_locks_guard:
        _dispatch_turns.discard(key)


def dispatch_turn_requested(key):
    with _group_locks_guard:
        return key in _dispatch_turns


def _error_parts(error):
    """_err 返回（JSONResponse 或测试桩 dict）→ (code, message)。"""
    if isinstance(error, dict):
        return error.get('code') or 'PROXY_READ_FAILED', error.get('message') or ''
    body = getattr(error, 'body', None)
    if isinstance(body, (bytes, bytearray)):
        try:
            payload = json.loads(bytes(body).decode('utf-8'))
            return payload.get('code') or 'PROXY_READ_FAILED', payload.get('error') or ''
        except ValueError:
            pass
    return 'PROXY_READ_FAILED', ''


# ==================== tick：加载 → 停止收敛 → 等待批重排 → 分组读 ====================

async def run_tick(group_key=None, *, receipt_wake=False, defer_idle=None) -> bool:
    """单设备监控轮：停止收敛、waiting 重排和监控读取。

    返回本轮是否提交了新批次。单组/单步异常只记日志不中断整轮，下轮从持久事实继续。
    """
    if group_key is None:
        tasks = await asyncio.to_thread(_load_running_tasks)
        items = await asyncio.to_thread(_load_work_items)
    else:
        tasks = await asyncio.to_thread(_load_running_tasks, group_key)
        items = await asyncio.to_thread(_load_work_items, group_key)
    if not tasks and not items:
        return False
    logger.debug(f'后端日志：企微代理监控 tick tasks={len(tasks)} targets={len(items)}')
    try:
        await asyncio.to_thread(_settle_stop_requested, tasks)
    except Exception as e:  # noqa: BLE001 单步失败不中断整轮
        logger.opt(exception=True).error(f'后端日志：企微代理停止收敛异常: {e}')
    try:
        await asyncio.to_thread(_requeue_waiting, tasks)
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).error(f'后端日志：企微代理等待批重排异常: {e}')
    batch_created = False
    for group in _group_items(items).values():
        try:
            if await _run_group(group, receipt_wake=receipt_wake, defer_idle=defer_idle):
                batch_created = True
        except Exception as e:  # noqa: BLE001 单组失败不中断其他组
            logger.opt(exception=True).error(f'后端日志：企微代理监控组处理异常: {e}')
    return batch_created


def _load_running_tasks(group_key=None):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        query = 'SELECT * FROM bs_wecom_proxy_tasks WHERE status=%s'
        params = [proxy_tasks.TASK_RUNNING]
        if group_key is not None:
            query += ' AND tenant_id=%s AND device_id=%s AND wecom_account_id=%s'
            params.extend(group_key)
        cursor.execute(query + ' ORDER BY id', params)
        return [dict(row) for row in cursor.fetchall()]


def _load_work_items(group_key=None, *, previous=None):
    """running 任务＋active 目标（含任务停止标志与位置三事实快照）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        query = f'''SELECT t.id AS task_id, t.tenant_id, t.user_id, t.device_id,
                      t.wecom_account_id, t.agent_id, t.instruction, t.stop_requested, t.revision AS task_revision,
                      s.id AS target_id, s.session, s.web_session_id, s.source_generation,
                      s.status, s.halted_reason,
                      s.wb1_cursor, s.processed_position, s.last_checked_at, s.idle_read_count,
                      s.monitor_invocation_id, s.monitor_scan, t.xmin::text || ':' || s.xmin::text AS row_version
               FROM bs_wecom_proxy_tasks t
               JOIN bs_wecom_proxy_task_sessions s
                 ON s.tenant_id=t.tenant_id AND s.task_id=t.id
               WHERE t.status=%s AND {proxy_tasks.MONITOR_TARGET_CONDITION}'''
        params = [proxy_tasks.TASK_RUNNING]
        if group_key is not None:
            query += ' AND t.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s'
            params.extend(group_key)
        if previous is not None:
            # Compare both row versions only inside this tick. A concurrent
            # answer can move a cursor without changing the timestamp.
            known = {item['target_id']: item for item in previous if not item['monitor_invocation_id']}
            query += ' AND t.id=ANY(%s) AND s.monitor_invocation_id IS NULL'
            params.extend([list({item['task_id'] for item in previous}), list(known),
                           [item['row_version'] for item in known.values()]])
            cursor.execute(f'''WITH live AS ({query})
                SELECT live.*, prior.id AS prior_id
                FROM live FULL JOIN unnest(%s::bigint[], %s::text[]) prior(id,version)
                  ON live.target_id=prior.id
                WHERE live.row_version IS DISTINCT FROM prior.version''', params)
            for row in cursor.fetchall():
                if row['target_id'] is None:
                    del known[row['prior_id']]
                else:
                    known[row['target_id']] = dict(row)
            return sorted(known.values(), key=lambda item: (item['task_id'], item['target_id']))
        # An already active monitor gets precedence over a historical halted target.
        cursor.execute(query + " ORDER BY (s.status='active') DESC, t.id, s.id", params)
        return [dict(row) for row in cursor.fetchall()]


def _group_items(items):
    """按（租户/用户/设备/企微账号）分组；设备绑定租户/用户，同组即同设备/账号。"""
    groups = OrderedDict()
    for item in items:
        key = (item['tenant_id'], item['user_id'], str(item['device_id']),
               item['wecom_account_id'])
        groups.setdefault(key, []).append(item)
    return groups


def _settle_stop_requested(tasks):
    """stop_requested 收敛落 stopped（契约 §4：当前批结束或进入等待后）。

    settle_stop_in_tx 内部核对无 running 批：停止请求不阻断已运行批次；组内
    已无未决批时本 tick 直接落 stopped，有等待批也收敛（等待批保留、停止期间
    不恢复，留待下次"启动"后排队——P4 test_settle_stop_waits_for_running_batch 语义）。
    """
    pending = [task for task in tasks if task.get('stop_requested')]
    if not pending:
        return
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        for task in pending:
            cursor.execute(
                '''SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s FOR UPDATE''',
                (task['id'], task['tenant_id']))
            row = cursor.fetchone()
            if row is not None and proxy_tasks.settle_stop_in_tx(cursor, dict(row)):
                logger.info(f'后端日志：企微代理任务停止收敛 task={task["id"]}')
        conn.commit()


def _requeue_waiting(tasks):
    """组内任务的 waiting 批次恢复重排（stop_requested 任务不恢复）。"""
    task_ids_by_tenant = {}
    for task in tasks:
        if not task.get('stop_requested'):
            task_ids_by_tenant.setdefault(task['tenant_id'], []).append(task['id'])
    for tenant_id, task_ids in task_ids_by_tenant.items():
        from src.db.database import get_db_connection

        with get_db_connection() as conn:
            cursor = conn.cursor()
            requeued = proxy_tasks.requeue_waiting_batches_in_tx(cursor, tenant_id,
                                                                 task_ids=task_ids)
            conn.commit()
        if requeued:
            logger.info(f'后端日志：企微代理等待批重排 tenant={tenant_id} count={requeued}')


# ==================== 组处理：设备闸门 → 占用核对 → 逐目标受信读 ====================

def _group_runner_busy(tenant_id, device_id, account):
    """组级占用：同组有运行中的回答批次或未完成的首启发送时整组本轮不读。

    设计 §9.3：队列占用覆盖监控读与回答两阶段，Runner 运行时不发起下一轮
    监控读（避免监控读与自己的 Runner 抢 CLI），结束或进入等待后再补读。
    等待核销的首前置发送释放组锁，下一次受信读取可以核销。
    """
    from src.db.database import get_db_connection
    from .scheduled_sends import group_has_turn_in_tx

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'''SELECT 1 FROM bs_wecom_proxy_batches b
               JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
               WHERE b.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                 AND b.status=%s
               UNION ALL
               SELECT 1 FROM bs_wecom_proxy_task_sessions s
               JOIN bs_wecom_proxy_tasks t ON t.id=s.task_id AND t.tenant_id=s.tenant_id
               WHERE s.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                 AND {proxy_tasks.OPENING_BLOCKS_GROUP_SQL} LIMIT 1''',
            (tenant_id, device_id, account, proxy_tasks.BATCH_RUNNING, tenant_id, device_id, account))
        return (cursor.fetchone() is not None
                or group_has_turn_in_tx(cursor, (tenant_id, device_id, account), include_queued=True))


async def _run_group(items, *, receipt_wake=False, defer_idle=None) -> bool:
    """Validate the bound device and choose its declared monitoring path."""
    paused_tasks = {item['task_id'] for item in items if item['status'] == proxy_tasks.TARGET_HALTED
                    and item['halted_reason'] in proxy_tasks.PERMISSION_REJECT_REASONS}
    items = [item for item in items if not item['stop_requested'] and item['task_id'] not in paused_tasks
             and not (item['halted_reason'] or '').startswith(proxy_tasks.SUBMIT_REJECTED_PREFIX)]
    if not items:
        return False
    first = items[0]
    key = (first['tenant_id'], str(first['device_id']), first['wecom_account_id'])
    pause_key = (key[0], first['user_id'], key[1], key[2])
    proxy_api = _proxy_api()
    device, error = await proxy_api._task_device(key[0], first['user_id'], key[1], _MONITOR_REQUIRED_TOOLS)
    if error:
        batch_created = False
        code, _ = _error_parts(error)
        if code == 'PROXY_CAPABILITY_MISSING' and device is not None:
            # The original receipt can be consumed while a new package is
            # pending. This path never creates another monitor invocation.
            pending = [item for item in items if item['monitor_invocation_id']]
            if pending:
                batch_created = await _run_targets(pending, device, parallel=True)
        # A device gate observation must not suspend an already accepted send.
        candidates = sorted(items, key=lambda item: not (item['monitor_scan'] or {}).get('group_pause'))
        for anchor in candidates:
            if anchor['monitor_invocation_id'] or not await asyncio.to_thread(_read_purpose, anchor):
                continue
            scan = anchor['monitor_scan'] or {}
            if scan.get('retry_reason') != code or _recovery_clock() >= scan.get('retry_at', 0):
                await _defer_recoverable_read(anchor, scan.get('purpose') or 'inbound', code, device,
                                              checked=False)
            break
        return batch_created
    fingerprint = _device_fingerprint(device)
    if any(
            (scan := item['monitor_scan'] or {}).get('retry_at')
            and ((scan.get('device_fingerprint') is None and scan.get('retry_reason') in (
                'DEVICE_OFFLINE', 'DEVICE_UNAVAILABLE', 'PROXY_CAPABILITY_MISSING'))
                 or (scan.get('device_fingerprint') is not None and scan['device_fingerprint'] != fingerprint))
            for item in items):
        changed = await asyncio.to_thread(clear_retry_backoff, pause_key, all_group=True, early=True)
        for item in items:
            if item['target_id'] in changed:
                item['monitor_scan'] = changed[item['target_id']]

    operation = parallel_monitor_operation(device.get('capabilities_json'))
    if operation:
        with _group_locks_guard:
            offset = _read_round_offsets.get(key, 0) % len(items)
            _read_round_offsets[key] = (offset + 1) % len(items)
        batch = proxy_batch_read.batch_enabled(pause_key, operation)
        return await _run_targets(items[offset:] + items[:offset], device, parallel=True, batch=batch,
                                  wait_enabled=batch and proxy_batch_read.supports_wait(operation),
                                  receipt_wake=receipt_wake, defer_idle=defer_idle)
    # 派发器确实抢锁失败过才让位；平时等待中的其他会话仍可继续读。
    if dispatch_turn_requested(key):
        if await asyncio.to_thread(_group_has_pending, *key):
            return False
        clear_dispatch_turn(key)  # 批次已停止/移除，旧让位请求失效
    lock = group_lock(key)
    if not lock.acquire(blocking=False):
        # P6 派发器正占用/提交该组批次：本轮跳过，下轮再读
        logger.info(f'后端日志：企微代理派发器占用组级锁，本轮跳过读取 '
                    f'device={key[1]} account={key[2]}')
        return False
    try:
        return await _run_group_locked(items, device)
    finally:
        lock.release()


def _group_has_pending(tenant_id, device_id, account):
    """确认先前抢锁失败的批次仍可派发，避免旧请求一直阻断读取。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'''SELECT 1 FROM bs_wecom_proxy_batches b
               JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
               JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=b.tenant_id
                    AND s.task_id=b.task_id AND s.session=b.session
               WHERE b.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                 AND b.status=%s AND t.status=%s AND t.stop_requested=FALSE
                 AND s.status=%s AND {proxy_tasks.TASK_SUBMISSION_ALLOWED_SQL} LIMIT 1''',
            (tenant_id, device_id, account, proxy_tasks.BATCH_PENDING,
             proxy_tasks.TASK_RUNNING, proxy_tasks.TARGET_ACTIVE))
        return cursor.fetchone() is not None


async def _run_group_locked(items, device) -> bool:
    """组级锁内的单组处理体。"""
    first = items[0]
    tenant_id = first['tenant_id']
    device_id = str(first['device_id'])
    if await asyncio.to_thread(_group_runner_busy, tenant_id, device_id,
                               first['wecom_account_id']):
        logger.info(f'后端日志：企微代理组内回答 Runner 执行中，本轮整组不读 '
                    f'device={device_id} account={first["wecom_account_id"]}')
        return False
    return await _run_targets(items, device, parallel=False)


async def _run_targets(items, device, *, parallel, batch=False, wait_enabled=False, receipt_wake=False,
                       defer_idle=None) -> bool:
    active_sessions = {item['session'] for item in items if item['status'] == proxy_tasks.TARGET_ACTIVE}
    first = items[0]
    key = (first['tenant_id'], first['user_id'], str(first['device_id']), first['wecom_account_id'])
    group_pauses = [(item['monitor_scan'] or {}) for item in items
                    if (item['monitor_scan'] or {}).get('group_pause')]
    group_retry_at = max((scan['retry_at'] for scan in group_pauses), default=None)
    probe_in_flight = False
    batch_created = False
    handled = set()
    candidates = []
    batch_invocations = {}
    empty_receipts = {}
    unoccupied = None
    change_detected = False
    priority_order = {}
    # Skip freshly completed empty reads only while a batch receipt is filling
    # released slots. The regular poll must not depend on the prior write time.
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=10) if batch and receipt_wake else None
    # Consume outstanding results before admitting the next probe.
    for item in sorted(items, key=lambda target: (bool(target['monitor_invocation_id']),
                                                   bool((target['monitor_scan'] or {}).get('group_pause'))),
                       reverse=True):
        locator = item['session']
        in_flight = item['monitor_invocation_id']
        if locator in active_sessions and item['status'] != proxy_tasks.TARGET_ACTIVE:
            if in_flight:
                await asyncio.to_thread(_record_monitor_scan, item, None)
            continue
        if locator in handled:
            continue
        scan = item['monitor_scan'] or {}
        if not in_flight and (
                _recovery_clock() < scan.get('retry_at', 0)
                or (group_retry_at is not None and (probe_in_flight or _recovery_clock() < group_retry_at))):
            continue
        handled.add(locator)
        if batch and group_retry_at is None and proxy_batch_read.batch_candidate(item):
            if (cutoff is None or not item['idle_read_count'] or item['last_checked_at'] is None or item['last_checked_at'] <= cutoff
                    or scan.get('batch_deferred') or (wait_enabled and scan.get('change_token'))):
                candidates.append(item)
            continue
        try:
            if 'probe_batch_id' in scan and item['status'] != proxy_tasks.TARGET_ACTIVE:
                await asyncio.to_thread(_record_monitor_scan, item, None)
                continue
            if proxy_tasks.monitor_target_needs_baseline(item):
                if await asyncio.to_thread(_read_purpose, item) != 'inbound':
                    if in_flight:
                        await asyncio.to_thread(_record_monitor_scan, item, None)
                    outcome = _NO_READ
                else:
                    outcome = await _resume_target_baseline(item, device, parallel=parallel)
            elif item['wb1_cursor']:
                if in_flight and type(scan.get('batch_index')) is int:
                    if in_flight not in batch_invocations:
                        from src.local_tools import repository
                        receipt = await asyncio.to_thread(repository.get_invocation, in_flight, item['tenant_id'])
                        batch_invocations[in_flight] = receipt
                        subscribers = [row for row in items if row['monitor_invocation_id'] == in_flight]
                        probes = [row for row in subscribers if 'probe_batch_id' in (row['monitor_scan'] or {})]
                        if probes:
                            if not receipt or receipt['state'] in repository.TERMINAL_STATES:
                                await asyncio.to_thread(proxy_batch_read.settle_probes, probes,
                                                        receipt if batch and group_retry_at is None else None)
                            elif datetime.now(timezone.utc) >= receipt['deadline_at']:
                                await asyncio.to_thread(repository.request_cancel, in_flight, item['tenant_id'])
                        if batch and group_retry_at is None and receipt and receipt['state'] == 'succeeded':
                            if len(subscribers) > 1:
                                try:
                                    empty_receipts.update(await asyncio.to_thread(
                                        proxy_batch_read.settle_empty_batch, subscribers, receipt))
                                except Exception as error:
                                    logger.warning(f'后端日志：企微监控空回执将逐项处理 error={type(error).__name__}')
                    invocation = batch_invocations[in_flight]
                    if 'probe_batch_id' in scan:
                        continue
                    if batch and group_retry_at is None and proxy_batch_read.waiting_for_batch(item, invocation):
                        # Occupied and changed routes still resolve the current purpose per target.
                        if unoccupied is None:
                            pending = [row for row in items if row['monitor_invocation_id']
                                       and row['status'] == proxy_tasks.TARGET_ACTIVE]
                            ordinary, _, _ = await asyncio.to_thread(proxy_batch_read.split_candidates, pending)
                            unoccupied = {row['target_id'] for row in ordinary}
                        if item['target_id'] in unoccupied:
                            continue
                    if item['target_id'] in empty_receipts:
                        outcome = _ReadOutcome(healthy=True, priority_matches=empty_receipts[item['target_id']])
                    else:
                        outcome = await _process_target(item, device, parallel=parallel, batch_invocation=invocation)
                else:
                    outcome = await _process_target(item, device, parallel=parallel)
            else:
                outcome = await _defer_recoverable_read(item, 'inbound', 'PROXY_CURSOR_MISSING', device)
        except Exception as error:
            logger.opt(exception=True).error(f'后端日志：企微代理监控目标读取异常 task={item["task_id"]} '
                                             f'target={item["target_id"]} error={type(error).__name__}')
            continue
        batch_created |= outcome.batch_created
        change_detected |= outcome.change_detected
        for matched in outcome.priority_matches:
            priority_order.setdefault(matched, len(priority_order))
        if outcome.account_failure:
            group_retry_at = max(group_retry_at or 0, outcome.retry_at)
        elif group_retry_at is not None and outcome.healthy:
            changed = await asyncio.to_thread(clear_retry_backoff, key)
            for sibling in items:
                if sibling['target_id'] in changed:
                    sibling['monitor_scan'] = changed[sibling['target_id']]
            group_retry_at = None
            probe_in_flight = False
        elif group_retry_at is not None:
            probe_in_flight |= outcome.in_flight is not None
            if outcome.retry_at is not None:
                group_retry_at = max(group_retry_at, outcome.retry_at)
    if batch and group_retry_at is None and any(
            row and row['state'] in ('succeeded', 'failed', 'cancelled', 'unknown', 'expired')
            for row in batch_invocations.values()):
        current = await asyncio.to_thread(_load_work_items, (key[0], key[2], key[3]), previous=items)
        available = {row['target_id']: row for row in current if row['user_id'] == key[1]
                     and not row['stop_requested'] and proxy_batch_read.batch_candidate(row)}
        # A concurrent reply can commit a new cursor while receipts are consumed.
        # Refresh existing candidates in rotation order before deciding whether idle chats can wait.
        refreshed = []
        for item in candidates:
            row = available.pop(item['target_id'], None)
            if row and all(row[k] == item[k] for k in ('task_id', 'task_revision', 'session', 'source_generation')):
                refreshed.append(row)
        candidates = [row for row in available.values() if change_detected
                      or (row['monitor_scan'] or {}).get('batch_deferred')
                      or (wait_enabled and (row['monitor_scan'] or {}).get('change_token'))] + refreshed
    if candidates and group_retry_at is None:
        from src.local_tools import repository
        from .proxy_api import MONITOR_MAX_IN_FLIGHT
        candidates, singles, probes = await asyncio.to_thread(proxy_batch_read.split_candidates, candidates)
        for item in singles:
            outcome = await _process_target(item, device, parallel=True)
            batch_created |= outcome.batch_created
        candidates.sort(key=lambda target: (not (target['monitor_scan'] or {}).get('batch_deferred'),
                                            target['last_checked_at'] or datetime.min.replace(tzinfo=timezone.utc)))
        wait_ms = 0
        if wait_enabled:
            waiting = any(row and row['state'] not in repository.TERMINAL_STATES
                          and 'wait_for_change_ms' in (row['arguments_json'].get('monitor_batch') or {})
                          for row in batch_invocations.values())
            candidates, wait_ms = await asyncio.to_thread(proxy_batch_read.next_reads, candidates,
                datetime.now(timezone.utc), changed=change_detected, waiting=waiting, defer_idle=defer_idle)
        if priority_order:
            candidates.sort(key=lambda item: priority_order.get(proxy_batch_read.priority_key(item), len(priority_order)))
        # Let any first-wave receipt order the next free slot. No extra read
        # and no persistent scheduling state are needed.
        priority_candidates = None
        if wait_enabled and change_detected and len(candidates) > MONITOR_MAX_IN_FLIGHT * proxy_batch_read.BATCH_MAX_TARGETS:
            priority_candidates = [proxy_batch_read.priority_key(item) for item in candidates[:500]]
        for chunk in proxy_batch_read.candidate_chunks(candidates, MONITOR_MAX_IN_FLIGHT):
            try:
                rejected = await asyncio.to_thread(proxy_batch_read.start_batch, chunk, wait_ms=wait_ms,
                                                   priority_candidates=priority_candidates,
                                                   probes=probes if chunk[-1] is candidates[-1] else ())
            except repository.DeviceOperationUnresolved:
                break
            if rejected is None:  # No monitor slot left on this device.
                break
            for item in chunk:
                if item['target_id'] in rejected:
                    outcome = await _process_target(item, device, parallel=True)
                    batch_created |= outcome.batch_created
    return batch_created


async def _resume_target_baseline(item, device, *, parallel):
    locator, account = item['session'], item['wecom_account_id']
    proxy_api = _proxy_api()
    if parallel or item['monitor_invocation_id']:
        data, call_error, in_flight = await proxy_api._parallel_monitor_read(
            item, limit=MONITOR_PAGE_SIZE, purpose='baseline')
        if data is None and call_error is None:
            return _ReadOutcome(in_flight=in_flight)
        error = _error_parts(call_error) if call_error is not None else _read_page_error(data, account)
        scan = item['monitor_scan'] or {}
        if not error:
            observed = (*(data.get('sessions') or []), *(data.get('resolved_targets') or []))
            if (not any(isinstance(row, dict) and row.get('session') == locator for row in observed)
                    or (scan.get('generation') and scan['generation'] != data['source_generation'])):
                error = ('PROXY_READ_INVALID', '本地读取未完整确认原会话基线')
        if error:
            return await _handle_read_failure(item, 'baseline', error[0], device)
        watermark = proxy_tasks.session_watermark(data, locator)
        watermark = max((value for value in (scan.get('watermark'), watermark) if value is not None), default=None)
        if data.get('has_more') is True:
            pages = scan.get('pages', 0) + 1
            if pages >= READ_MAX_PAGES:
                return await _defer_recoverable_read(item, 'baseline', 'PROXY_BACKLOG_TOO_LARGE', device)
            await asyncio.to_thread(_record_monitor_scan, item, {
                'purpose': 'baseline', 'cursor': data['cursor'], 'generation': data['source_generation'],
                'watermark': watermark, 'pages': pages})
            return _READ_OK
        baseline = {'cursor': data['cursor'], 'generation': data['source_generation'], 'self_user_id': account,
                    'watermark': watermark}
    else:
        baseline, error = await proxy_api._baseline_read(
            item['tenant_id'], item['user_id'], device, locator, monitor_account=account)
        if error is not None:
            code, _ = _error_parts(error)
            return await _handle_read_failure(item, 'baseline', code, device)
    if await asyncio.to_thread(proxy_tasks.resume_running_monitor_target, item, baseline):
        logger.info(f'后端日志：企微原监控已从当前水位恢复 task={item["task_id"]} target={item["target_id"]}')
    return _READ_OK


def _read_purpose(item):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        return _read_purpose_in_tx(conn.cursor(), item)


def _read_purpose_in_tx(db, item):
    """Choose ordinary input, separate outbound observation, or an occupied round."""
    if proxy_tasks.task_submission_paused_in_tx(db, item['tenant_id'], item['task_id']):
        return None
    if item['status'] == proxy_tasks.TARGET_HALTED and proxy_tasks._running_session_owners(
            db, item['tenant_id'], item['wecom_account_id'], item['task_id'], [item['session']]):
        return None
    db.execute(
        """SELECT b.task_id,b.status,t.status AS task_status,t.stop_requested,s.status AS target_status
             FROM bs_wecom_proxy_batches b
             JOIN bs_wecom_proxy_tasks t ON t.tenant_id=b.tenant_id AND t.id=b.task_id
             JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=b.tenant_id AND s.task_id=b.task_id AND s.session=b.session
            WHERE b.tenant_id=%s AND t.wecom_account_id=%s AND b.session=%s
              AND (b.status IN ('pending','running','waiting','reconcile_hold')
                OR (b.task_id=%s AND b.status='failed' AND COALESCE(b.cli_error,'')<>ALL(%s)
                    AND COALESCE(b.cli_error,'') NOT LIKE 'submit_rejected:%%'
                    AND (s.source_generation IS NULL
                         OR COALESCE(b.input_snapshot->>'source_generation','') IN ('',s.source_generation))
                    AND NOT EXISTS (SELECT 1 FROM bs_wecom_proxy_batches newer
                         WHERE newer.tenant_id=b.tenant_id AND newer.task_id=b.task_id
                           AND newer.session=b.session AND newer.id>b.id)))""",
        (item['tenant_id'], item['wecom_account_id'], item['session'], item['task_id'],
         list(proxy_tasks.NON_BLOCKING_SEND_ERRORS)))
    observation = item['halted_reason'] in proxy_tasks.MONITOR_SEND_RECOVERY_REASONS
    for batch in db.fetchall():
        if batch['status'] == proxy_tasks.BATCH_RUNNING or (
                batch['status'] in _ANSWER_READ_BLOCKING_STATUSES
                and batch['task_status'] == proxy_tasks.TASK_RUNNING
                and not batch['stop_requested'] and batch['target_status'] == proxy_tasks.TARGET_ACTIVE):
            return None
        observation = True
    db.execute(
        """SELECT s.task_id,s.opening_send_status FROM bs_wecom_proxy_task_sessions s
             JOIN bs_wecom_proxy_tasks t ON t.tenant_id=s.tenant_id AND t.id=s.task_id
            WHERE s.tenant_id=%s AND t.wecom_account_id=%s AND s.session=%s
              AND s.opening_send_status IN ('pending','sending','unknown','unconfirmed')""",
        (item['tenant_id'], item['wecom_account_id'], item['session']))
    openings = db.fetchall()
    observation |= any(row['opening_send_status'] in ('unknown', 'unconfirmed') for row in openings)
    if proxy_tasks.monitor_target_resumes_cursor(item):
        # A pending first greeting needs an active owner. A read-only probe may
        # restore it, then the normal greeting still precedes the first answer.
        observation |= any(row['opening_send_status'] == 'pending' and row['task_id'] == item['task_id']
                           for row in openings)
    if any(row['opening_send_status'] == 'sending' or (
            row['opening_send_status'] == 'pending' and row['task_id'] == item['task_id'] and not observation)
            for row in openings):
        return None
    return 'observation' if observation else 'inbound'


async def _process_target(item, device, *, parallel=False, batch_invocation=None):
    """Accept at most one bounded segment from a read begun after the previous answer."""
    tenant_id, locator = item['tenant_id'], item['session']
    purpose = await asyncio.to_thread(_read_purpose, item)
    scan = item['monitor_scan'] or {}
    if (item['monitor_invocation_id'] or scan) and scan.get('purpose') != purpose:
        # Old P17 inbound reads had no stored purpose. Their input could precede
        # the preceding answer, so discard that slot and start a fresh read.
        await asyncio.to_thread(_record_monitor_scan, item, None)
        return _NO_READ
    if purpose is None:
        return _NO_READ
    page_count = scan.get('pages', 0)
    batched = type(scan.get('batch_index')) is int and bool(item['monitor_invocation_id'])
    page_limit = 1 if batched or 'retry_inbound' in scan else READ_MAX_PAGES - page_count
    if parallel or item['monitor_invocation_id']:
        if batched:
            data, call_error, in_flight = await asyncio.to_thread(proxy_batch_read.read_batch, item, batch_invocation)
            if data and data.get('change_status'):
                # Reuse the original proof after a timeout. Neither the signal
                # nor the timeout is a read or a successful answer checkpoint.
                saved = await asyncio.to_thread(_record_monitor_scan, item,
                    {'purpose': 'inbound', 'change_token': data['change_token']})
                return _ReadOutcome(change_detected=saved and data['change_status'] == 'changed')
            if data and (data.get('batch_deferred') or data.get('batch_retry_single')):
                next_scan = {'purpose': 'inbound', **data}
                if await asyncio.to_thread(_record_monitor_scan, item, next_scan) and data.get('batch_retry_single'):
                    return await _process_target({**item, 'monitor_invocation_id': None, 'monitor_scan': next_scan}, device,
                                                 parallel=True)
                return _READ_OK
        else:
            data, call_error, in_flight = await _proxy_api()._parallel_monitor_read(
                item, limit=MONITOR_PAGE_SIZE, purpose=purpose)
        if data is None and call_error is None:
            return _ReadOutcome(in_flight=in_flight)
        error = (_error_parts(call_error) if call_error is not None
                 else _read_page_error(data, item['wecom_account_id']))
        if error is None and item['source_generation'] and data['source_generation'] != item['source_generation']:
            error = ('CURSOR_STALE', '本地读取来源与已保存的游标代次不一致')
        pages = [data] if error is None else None
    else:
        pages, error = await _drain_read(tenant_id, item['user_id'], device, locator,
                                        scan.get('cursor') or item['wb1_cursor'],
                                        account=item['wecom_account_id'], generation=item['source_generation'],
                                        page_limit=page_limit, include_recent_context=(
                                            purpose == 'inbound' and not scan.get('messages') and 'retry_inbound' not in scan))
    if error is not None:
        return await _handle_read_failure(item, purpose, error[0], device)
    if purpose == 'observation':
        if proxy_tasks.monitor_target_resumes_cursor(item) and not await asyncio.to_thread(
                _restore_observation_target, item):
            return _NO_READ
        ready = await proxy_settlement.reconcile_target(item, device, pages)
        scan = ({'purpose': purpose, 'cursor': pages[-1]['cursor']}
                if pages[-1].get('has_more') is True and not ready else None)
        await asyncio.to_thread(_record_monitor_scan, item, scan)
        return _READ_OK
    recent_context = scan.get('recent_context')
    if not scan.get('messages') and 'retry_inbound' not in scan:
        for page in pages:
            if _page_messages(page, locator):
                recent_context = _page_recent_context(page, locator)
                break
    messages = [*scan.get('messages', []), *(message for page in pages for message in _page_messages(page, locator))]
    cursor, generation = _final_read_position(pages)
    has_more = pages[-1].get('has_more') is True
    if has_more and len(pages) < page_limit:
        await asyncio.to_thread(_record_monitor_scan, item, {
            'purpose': purpose, 'cursor': cursor, 'pages': page_count + len(pages), 'messages': messages,
            **({'recent_context': recent_context} if recent_context is not None else {})})
        return _READ_OK
    try:
        outcome = await asyncio.to_thread(
            _persist_read_result, item, cursor, generation, messages, has_more=has_more,
            recent_context=recent_context, change_token=pages[-1].get('change_token') if batched else None)
    except proxy_tasks.ConversationServiceError as exc:
        if exc.code == 'PROXY_BATCH_OCCUPIED':
            # 并发下同会话未决批已由他方创建（部分唯一索引判出）：回滚已由
            # 连接上下文完成，下轮按占用跳过
            logger.info(f'后端日志：企微代理建批遇会话占用，下轮跳过 '
                        f'task={item["task_id"]} session={locator[:60]}')
            return _READ_OK
        raise
    if outcome == 'batch':
        logger.info(f'后端日志：企微代理监控建批 task={item["task_id"]} '
                    f'session={locator[:60]}')
    return _ReadOutcome(healthy=True, batch_created=outcome == 'batch',
                        priority_matches=pages[-1].get('priority_matches', ()) if batched else ())


async def _handle_read_failure(item, purpose, code, device):
    if code not in _TRANSIENT_READ_CODES:
        return await _defer_recoverable_read(item, purpose, code, device)
    if item['monitor_invocation_id']:
        if type((item['monitor_scan'] or {}).get('batch_index')) is int:
            await asyncio.to_thread(_record_monitor_scan, item, None)
        else:
            await asyncio.to_thread(_finish_read_failure, item)
    return _NO_READ if code == 'WECOM_MONITOR_READ_LOST' else _READ_FAILED


async def _defer_recoverable_read(item, purpose, code, device, *, checked=True):
    # Retry from the last verified cursor after discarding this interrupted segment.
    scan = proxy_tasks.make_retry_scan(item['monitor_scan'] or {}, code, _recovery_clock(), purpose=purpose,
                                       device_fingerprint=_device_fingerprint(device) if device else None)
    applied = await asyncio.to_thread(_finish_read_failure, item, code, scan, checked=checked)
    if not applied:
        return _NO_READ
    return _ReadOutcome(retry_at=scan['retry_at'], account_failure=bool(scan.get('group_pause')))


async def _drain_read(tenant_id, user_id, device, locator, cursor, *, account, generation, page_limit,
                      include_recent_context=False):
    """单目标受信读至末页或本次的页数上限，保留源续页游标。

    返回 (页列表, None)；失败返回 (None, (code, message))——单目标 failed 数组
    透传 CLI 失败码，invocation 级错误透传其失败码。
    """
    proxy_api = _proxy_api()
    pages = []
    for _ in range(page_limit):
        arguments = {'sessions': [locator], 'limit': MONITOR_PAGE_SIZE}
        if cursor:
            arguments['cursor'] = cursor
        data, call_error = await proxy_api._read_sessions_call(tenant_id, user_id,
            device, arguments, monitor_account=account,
            include_recent_context=bool(cursor and include_recent_context))
        if call_error is not None:
            return None, _error_parts(call_error)
        error = _read_page_error(data, account)
        if error:
            return None, error
        if generation and data['source_generation'] != generation:
            return None, ('CURSOR_STALE', '本地读取来源与已保存的游标代次不一致')
        if pages and data['source_generation'] != pages[0]['source_generation']:
            return None, ('CURSOR_STALE', '分页读取期间本地源切换')
        pages.append(data)
        if include_recent_context and _page_messages(data, locator):
            include_recent_context = False
        cursor = data['cursor']
        if data.get('has_more') is not True:
            break
    return pages, None


def _read_page_error(data, account):
    failed = data.get('failed')
    if isinstance(failed, list) and failed:
        first = failed[0] if isinstance(failed[0], dict) else {}
        return first.get('code') or 'PROXY_READ_FAILED', '目标会话本地读取失败'
    if data.get('self_user_id') != account:
        return 'IDENTITY_UNCONFIRMED', '设备当前企微账号与任务固定账号不一致'
    if not isinstance(data.get('cursor'), str) or not data['cursor']:
        return 'PROXY_CURSOR_MISSING', '本地读取结果缺少游标'
    if not isinstance(data.get('source_generation'), str) or not data['source_generation']:
        return 'PROXY_READ_INVALID', '本地读取结果缺少来源代次'
    return None


def _page_messages(data, locator):
    """单页读取结果中该会话的消息列表（批量形状为主，单会话形状兜底）。"""
    if not isinstance(data, dict):
        return []
    for entry in data.get('sessions') or []:
        if isinstance(entry, dict) and entry.get('session') == locator:
            return [item for item in entry.get('messages') or [] if isinstance(item, dict)]
    if data.get('session') == locator and isinstance(data.get('messages'), list):
        return [item for item in data['messages'] if isinstance(item, dict)]
    return []


def _final_read_position(pages):
    """本段读取位置是当前页返回的原始续页游标和源库代次。"""
    last = pages[-1] if pages else {}
    return last.get('cursor'), last.get('source_generation')


def _page_recent_context(data, locator):
    if data.get('baseline') is True or data.get('history_truncated') is True:
        return None
    for row in data.get('sessions') or []:
        if isinstance(row, dict) and row.get('session') == locator:
            recent = row.get('recent_context')
            break
    else:
        return None
    messages = _page_messages(data, locator)
    if (not messages or any(type(message.get('msg_id')) is not int or message['msg_id'] <= 0
                           or message.get('baseline') is True for message in messages)
            or not isinstance(recent, dict) or recent.get('complete') is not True):
        return None
    before = recent.get('before_msg_id')
    previous = recent.get('messages')
    if (type(before) is not int or before != min(message['msg_id'] for message in messages)
            or not isinstance(previous, list) or len(previous) + len(messages) > MONITOR_PAGE_SIZE
            or any(not isinstance(message, dict) or type(message.get('msg_id')) is not int
                   or not 0 < message['msg_id'] < before or not isinstance(message.get('text'), str)
                   or message.get('side') not in ('peer', 'self', 'timeline') for message in previous)
            or len({message['msg_id'] for message in previous}) != len(previous)):
        return None
    return {'before_msg_id': before, 'complete': True, 'messages': previous}


def _lock_read_position(db, item):
    """Serialize acceptance with stop, reset and rewards from an older read."""
    from psycopg2.extras import Json

    db.execute(
        """SELECT status, stop_requested FROM bs_wecom_proxy_tasks
           WHERE id=%s AND tenant_id=%s AND user_id=%s AND revision=%s FOR UPDATE""",
        (item['task_id'], item['tenant_id'], item['user_id'], item['task_revision']))
    task = db.fetchone()
    if not task or task['status'] != proxy_tasks.TASK_RUNNING or task['stop_requested']:
        return None
    db.execute(
        """SELECT status, processed_position, source_generation, pending_inbound
             FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND id=%s AND task_id=%s AND session=%s
              AND ((status=%s AND halted_reason IS NOT DISTINCT FROM %s)
                   OR (status='active' AND %s='halted'))
              AND wb1_cursor IS NOT DISTINCT FROM %s
              AND source_generation IS NOT DISTINCT FROM %s
              AND last_checked_at IS NOT DISTINCT FROM %s
              AND monitor_invocation_id IS NOT DISTINCT FROM %s
              AND monitor_scan IS NOT DISTINCT FROM %s
            FOR UPDATE""",
        (item['tenant_id'], item['target_id'], item['task_id'], item['session'], item['status'],
         item['halted_reason'], item['status'],
         item['wb1_cursor'], item['source_generation'], item['last_checked_at'],
         item['monitor_invocation_id'], Json(item['monitor_scan']) if item['monitor_scan'] else None))
    return db.fetchone()


def _last_failed_answer(db, item):
    """Return the latest answer only if it failed."""
    db.execute(
        """SELECT status,batch_end_msg_id,input_snapshot,cli_error,retry_count,reply_mode FROM bs_wecom_proxy_batches
            WHERE tenant_id=%s AND task_id=%s AND session=%s ORDER BY id DESC LIMIT 1""",
        (item['tenant_id'], item['task_id'], item['session']))
    row = db.fetchone()
    return row if (row and row['status'] == proxy_tasks.BATCH_FAILED and row['cli_error'] != 'WECOM_PROXY_REPLY_REPLACED'
                   and not (row['cli_error'] or '').startswith(proxy_tasks.SUBMIT_REJECTED_PREFIX)) else None


def _inbound_handled_by_other_tasks(db, item, generation, messages):
    """Use only exact frozen input from successful turns in the same source."""
    from psycopg2.extras import Json

    msg_ids = [message['msg_id'] for message in messages]
    db.execute(
        """SELECT DISTINCT inbound.message->'msg_id' AS msg_id
             FROM bs_wecom_proxy_tasks t
             JOIN bs_wecom_proxy_batches b ON b.tenant_id=t.tenant_id AND b.task_id=t.id
                                          AND b.user_id=t.user_id
             CROSS JOIN LATERAL jsonb_array_elements(b.input_snapshot->'messages') AS inbound(message)
            WHERE t.tenant_id=%s AND t.user_id=%s AND t.wecom_account_id=%s
              AND b.session=%s AND b.batch_end_msg_id>=%s
              AND b.input_snapshot->>'source_generation'=%s
              AND inbound.message->'msg_id'=ANY(%s::jsonb[])
              AND ((t.id<>%s AND b.status='succeeded') OR (
                 b.reply_mode='prepare' AND b.status IN ('failed','ended_by_removal','ended_by_delete','ended_by_rebind')
                 AND EXISTS (SELECT 1 FROM jsonb_array_elements(b.end_json->'replies') reply
                      WHERE reply->'inbound_msg_ids' @> jsonb_build_array(inbound.message->'msg_id'))))""",
        (item['tenant_id'], item['user_id'], item['wecom_account_id'], item['session'], msg_ids[0], generation,
         [Json(msg_id) for msg_id in msg_ids], item['task_id']))
    return {row['msg_id'] for row in db.fetchall()}


def _restore_observation_target(item):
    """Restore a verified target before its original send can settle and commit progress."""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        db = conn.cursor()
        if not _lock_read_position(db, item) or _read_purpose_in_tx(db, item) != 'observation':
            return False
        if not proxy_tasks.restore_monitor_cursor_in_tx(db, item):
            return False
        conn.commit()
    return True


def _persist_read_result(item, cursor, generation, messages, *, has_more, recent_context=None, change_token=None):
    """Accept a bounded round or continue looking for new input after failure."""
    from psycopg2.extras import Json
    from src.db.database import get_db_connection

    tenant_id, task_id = item['tenant_id'], item['task_id']
    with get_db_connection() as conn:
        db = conn.cursor()
        target = _lock_read_position(db, item)
        if not target or _read_purpose_in_tx(db, item) != 'inbound':
            return 'skipped'
        floor = target['processed_position']
        pending = target['pending_inbound']
        failed = _last_failed_answer(db, item)
        failed_snapshot = (failed['input_snapshot'] or {}) if failed else {}
        failed_generation = failed_snapshot.get('source_generation')
        # A rebuilt source can reuse message IDs from the former local database.
        if failed and ((failed_generation and failed_generation != generation)
                       or (floor is not None and failed['batch_end_msg_id'] <= floor)):
            failed = None
            failed_snapshot = {}
        # Old P17 advanced its read cursor before adjudication. Only its
        # unprocessed frozen input and durable buffer precede today's read.
        legacy_inbound = (failed_snapshot.get('messages') or []) if (
            failed_snapshot.get('source_generation') == generation and not failed_snapshot.get('read_range')) else []
        if pending and generation != target['source_generation']:
            scan = proxy_tasks.make_retry_scan(item['monitor_scan'] or {}, 'CURSOR_STALE',
                                                _recovery_clock(), purpose='inbound')
            _save_read_failure_in_tx(db, item, 'CURSOR_STALE', scan)
            conn.commit()
            return 'skipped'
        if proxy_tasks.monitor_target_resumes_cursor(item) and not proxy_tasks.restore_monitor_cursor_in_tx(db, item):
            return 'skipped'

        legacy_pending = {entry['msg_id']: entry for entry in (*legacy_inbound, *pending)
                          if floor is None or entry['msg_id'] > floor}
        staged = (item['monitor_scan'] or {}).get('retry_inbound', [])
        timeline = {entry['msg_id']: entry for entry in (*legacy_pending.values(), *staged, *messages)
                    if type(entry.get('msg_id')) is int}
        work = [message for msg_id, message in sorted(timeline.items())
                if (floor is None or msg_id > floor) and message.get('side') == 'peer'
                and message.get('system') is not True]
        if work:
            already_handled = _inbound_handled_by_other_tasks(db, item, generation, work)
            work = [message for message in work if message['msg_id'] not in already_handled]
            for msg_id in already_handled:
                legacy_pending.pop(msg_id, None)
        failed_ids = {message['msg_id'] for message in failed_snapshot.get('messages') or []}
        same_input = failed and all(
            (message['msg_id'] in failed_ids if failed_ids else message['msg_id'] <= failed['batch_end_msg_id'])
            for message in work)
        retry_count, next_scan = 0, None
        if same_input and has_more:
            # Keep the refreshed original input while checking later pages.
            # Only nearby context accumulates during this lookahead.
            inbound_ids = {message['msg_id'] for message in work}
            context = [timeline[msg_id] for msg_id in sorted(timeline) if msg_id not in inbound_ids]
            next_scan = {'purpose': 'inbound', 'cursor': cursor, 'retry_inbound': work,
                         'messages': context[-MONITOR_PAGE_SIZE:]}
            if recent_context is not None:
                next_scan['recent_context'] = recent_context
            work = []
        elif same_input:
            if failed['retry_count'] or failed['cli_error'] not in proxy_tasks.FRESH_REPLY_RETRY_ERRORS:
                work = []
            else:
                retry_count = 1
        if work:
            # Read pages carry caller messages and nearby real chat on both
            # sides of the inbound upper bound, including the previous reply.
            for message in proxy_settlement.previous_confirmed_outbound_in_tx(db, item, generation):
                timeline.setdefault(message['msg_id'], message)
            proxy_tasks.create_batch_in_tx(
                db, tenant_id, item['user_id'], task_id=task_id, session=item['session'],
                batch_end_msg_id=work[-1]['msg_id'],
                input_snapshot={
                    'schema_version': proxy_tasks.PROXY_SCHEMA_VERSION,
                    'session': item['session'],
                    'source_generation': generation,
                    'messages': work,
                    'timeline': list(timeline.values()),
                    'read_range': {'start_cursor': item['wb1_cursor'], 'end_cursor': cursor},
                    'unconfirmed_send': bool(failed and failed['cli_error'] == 'SEND_EFFECT_UNCERTAIN'),
                    **({'recent_context': recent_context} if recent_context is not None
                       and recent_context['before_msg_id'] <= work[0]['msg_id'] else {}),
                },
                agent_id=item['agent_id'],
                instruction_snapshot=item['instruction'],
                web_session_id=item['web_session_id'],
                retry_count=retry_count, reply_mode=failed['reply_mode'] if retry_count and failed else None)
        if not work and not failed and has_more and type((item['monitor_scan'] or {}).get('batch_index')) is int:
            next_scan = {'purpose': 'inbound', 'batch_deferred': True}
        elif not work and not failed and change_token:
            next_scan = {'purpose': 'inbound', 'change_token': change_token}
        db.execute(
            """UPDATE bs_wecom_proxy_task_sessions SET pending_inbound=%s,
                       monitor_invocation_id=NULL, monitor_scan=%s, wb1_cursor=%s, source_generation=%s,
                       updated_at=CURRENT_TIMESTAMP, last_checked_at=CURRENT_TIMESTAMP,
                       latest_seen_msg_id=GREATEST(latest_seen_msg_id,%s),
                       idle_read_count=idle_read_count+%s
                 WHERE tenant_id=%s AND id=%s""",
            (Json(list(legacy_pending.values())), Json(next_scan) if next_scan else None,
             item['wb1_cursor'] if work or failed else cursor, generation, max(timeline, default=None),
             int(not work and not failed), tenant_id, item['target_id']))
        conn.commit()
    return 'batch' if work else 'cursor'


def _clear_read_slot(db, item):
    if item['monitor_invocation_id']:
        db.execute("""UPDATE bs_wecom_proxy_task_sessions SET monitor_invocation_id=NULL
                       WHERE tenant_id=%s AND id=%s""",
                   (item['tenant_id'], item['target_id']))


def _record_monitor_scan(item, scan):
    from psycopg2.extras import Json
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        db = conn.cursor()
        if _lock_read_position(db, item):
            if scan is None:
                proxy_tasks.reset_monitor_read_in_tx(db, item['tenant_id'], item['task_id'], item['session'])
            else:
                db.execute("""UPDATE bs_wecom_proxy_task_sessions SET monitor_invocation_id=NULL, monitor_scan=%s
                                WHERE tenant_id=%s AND id=%s""",
                           (Json(scan), item['tenant_id'], item['target_id']))
            conn.commit()
            return True
    return False


def _save_read_failure_in_tx(db, item, reason, scan, *, checked=True):
    from psycopg2.extras import Json

    # Preserve the existing sending-recovery path when an observation itself is delayed.
    # Likewise a first short fluctuation may recover before it needs an error badge.
    send_reason = item['halted_reason'] in proxy_tasks.MONITOR_SEND_RECOVERY_REASONS
    second_short = bool((item['monitor_scan'] or {}).get('retry_reason'))
    halt = not send_reason and (item['status'] == proxy_tasks.TARGET_HALTED
                               or reason not in proxy_tasks.MONITOR_SHORT_RETRY_REASONS or second_short)
    db.execute(
        """UPDATE bs_wecom_proxy_task_sessions
              SET monitor_invocation_id=NULL, monitor_scan=%s,
                  status=CASE WHEN %s THEN 'halted' ELSE status END,
                  halted_reason=CASE WHEN %s THEN %s ELSE halted_reason END,
                  halted_at=CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE halted_at END,
                  updated_at=CURRENT_TIMESTAMP,
                  last_checked_at=CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE last_checked_at END
            WHERE tenant_id=%s AND id=%s""",
        (Json(scan), halt, halt, reason[:500], halt, checked, item['tenant_id'], item['target_id']))
    # 目标由非 halted 变为 halted 时按账号维度推送掉线通知（P77，设计 §9.3）；
    # 通知失败只记日志，不影响本次异常状态落库。
    if halt and item['status'] != proxy_tasks.TARGET_HALTED:
        from . import account_alerts

        account_alerts.on_target_halted_in_tx(db, item, reason)


def _finish_read_failure(item, reason=None, scan=None, *, checked=True):
    """Only the owner of the current read may release its slot or halt the target."""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        db = conn.cursor()
        if not _lock_read_position(db, item):
            return False
        if reason:
            if not checked and not _read_purpose_in_tx(db, item):
                return False
            _save_read_failure_in_tx(db, item, reason, scan, checked=checked)
        else:
            _clear_read_slot(db, item)
        conn.commit()
    return True
