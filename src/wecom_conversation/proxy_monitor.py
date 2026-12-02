"""企微代理任务后台监控循环与持久队列（代理任务契约 §3/§4，设计 §9.3，P5）。

宿主（契约 Q1 裁决）：background_runner 进程内 APScheduler 轮询（注册见
src/scheduler/manager.py，间隔 10s，max_instances=1 整轮未完成不重叠）；
调度器有 manager 级 Redis 锁，同一设备/账号全集群只有一个循环持有者。
每个 tick 汇总 running 任务和监控目标，按（租户/用户/设备/企微账号）分组；
已声明并行读的设备用独立调用槽，旧设备沿组锁串行。触发为固定 10s 栅格
（max_instances=1），错过的触发合并为至多一次补跑（coalesce，宽限 300s），
不承诺每会话严格 10s（设计 §9.3）。

位置三事实（契约 §4，不可混用）：wb1_cursor＝下次监控读起点，每次成功排空后
随候选持久化同一事务推进；processed_position＝已确认处理位置，由批次核定推进，
监控只读不写；latest_seen_msg_id＝最近一次实际读取观测的库内最新位置。
批次表即持久队列（Q4），同会话仅一个未决批次由部分唯一索引强制（见 tables.py）。
已采集尚未入批的消息保存在监控目标。入批后由批次快照持有；一场回答执行期间
仍可采集下一批，缓冲满后从原游标保留后续消息。
"""
from __future__ import annotations

import asyncio
import json
import threading
from collections import OrderedDict

from loguru import logger

from . import proxy_settlement, proxy_tasks
from .proxy_api import MONITOR_PAGE_SIZE, READ_MAX_PAGES

# 监控读只核对读取能力（发送核对属 P6 派发路径，契约 §3 启动条件已含三者）
_MONITOR_REQUIRED_TOOLS = ('wecom_read_sessions',)
_MAX_PENDING_MESSAGES = READ_MAX_PAGES * MONITOR_PAGE_SIZE

# 瞬态失败：本轮跳过等待重试，不判会话失败不 halt（外部 BUSY 等待重试，
# Runtime 离线恢复后自动从原位置继续；设备生命周期问题不转嫁为会话 halted）。
# IDENTITY_UNCONFIRMED＝企微切号（§9.3：中断且不改绑定，原账号重新登录后自动
# 继续）；PROXY_CAPABILITY_MISSING 为 invocation 级重映射码，与 failed 路径的
# LOCAL_DEVICE_UNSUPPORTED 对齐——缺读能力属环境条件，升级后恢复
_TRANSIENT_READ_CODES = frozenset({
    'BUSY', 'LOCAL_RECOVERY_BUSY',
    'DEVICE_OFFLINE', 'DEVICE_UNAVAILABLE', 'PROXY_CAPABILITY_MISSING',
    'LOCAL_DEVICE_OFFLINE', 'LOCAL_DEVICE_UNSUPPORTED', 'LOCAL_DEVICE_NOT_READY',
    'IDENTITY_UNCONFIRMED', 'WECOM_MONITOR_READ_LOST', 'WECOM_SCHEDULED_TURN',
    *proxy_tasks.MONITOR_READ_RECOVERY_REASONS,
})

# Legacy serial monitors still wait for their own pending/running/waiting work.
# A reconcile hold needs the next trusted read, including on a serial device.
_SERIAL_READ_BLOCKING_STATUSES = (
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

async def run_tick(group_key=None):
    """单设备监控轮：停止收敛、waiting 重排和监控读取。

    单组/单步异常只记日志不中断整轮（下 tick 从持久事实继续）；无任务时空转。
    """
    if group_key is None:
        tasks = await asyncio.to_thread(_load_running_tasks)
        items = await asyncio.to_thread(_load_work_items)
    else:
        tasks = await asyncio.to_thread(_load_running_tasks, group_key)
        items = await asyncio.to_thread(_load_work_items, group_key)
    if not tasks and not items:
        return
    logger.debug(f'后端日志：企微代理监控 tick tasks={len(tasks)} targets={len(items)}')
    try:
        await asyncio.to_thread(_settle_stop_requested, tasks)
    except Exception as e:  # noqa: BLE001 单步失败不中断整轮
        logger.opt(exception=True).error(f'后端日志：企微代理停止收敛异常: {e}')
    try:
        await asyncio.to_thread(_requeue_waiting, tasks)
    except Exception as e:  # noqa: BLE001
        logger.opt(exception=True).error(f'后端日志：企微代理等待批重排异常: {e}')
    for group in _group_items(items).values():
        try:
            await _run_group(group)
        except Exception as e:  # noqa: BLE001 单组失败不中断其他组
            logger.opt(exception=True).error(f'后端日志：企微代理监控组处理异常: {e}')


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


def _load_work_items(group_key=None):
    """running 任务＋active 目标（含任务停止标志与位置三事实快照）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        query = f'''SELECT t.id AS task_id, t.tenant_id, t.user_id, t.device_id,
                      t.wecom_account_id, t.agent_id, t.instruction, t.stop_requested,
                      s.id AS target_id, s.session, s.web_session_id, s.source_generation,
                      s.status, s.halted_reason,
                      s.wb1_cursor, s.processed_position, s.last_checked_at,
                      s.monitor_invocation_id, s.monitor_scan,
                      jsonb_array_length(s.pending_inbound) AS pending_count
               FROM bs_wecom_proxy_tasks t
               JOIN bs_wecom_proxy_task_sessions s
                 ON s.tenant_id=t.tenant_id AND s.task_id=t.id
               WHERE t.status=%s AND {proxy_tasks.MONITOR_TARGET_CONDITION}'''
        params = [proxy_tasks.TASK_RUNNING, list(proxy_tasks.MONITOR_RECOVERY_REASONS)]
        if group_key is not None:
            query += ' AND t.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s'
            params.extend(group_key)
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


async def _run_group(items):
    """Validate the bound device and choose its declared monitoring path."""
    first = items[0]
    key = (first['tenant_id'], str(first['device_id']), first['wecom_account_id'])
    proxy_api = _proxy_api()
    device, error = await proxy_api._task_device(key[0], first['user_id'], key[1], _MONITOR_REQUIRED_TOOLS)
    if error:
        code, message = _error_parts(error)
        logger.warning(f'后端日志：企微代理监控设备不可用本轮跳过 device={key[1]} '
                       f'code={code} message={message}')
        return
    from src.local_tools.repository import wecom_monitor_parallel_capable

    if wecom_monitor_parallel_capable(device.get('capabilities_json')):
        with _group_locks_guard:
            offset = _read_round_offsets.get(key, 0) % len(items)
            _read_round_offsets[key] = (offset + 1) % len(items)
        await _run_targets(items[offset:] + items[:offset], device, parallel=True)
        return
    # 派发器确实抢锁失败过才让位；平时等待中的其他会话仍可继续读。
    if dispatch_turn_requested(key):
        if await asyncio.to_thread(_group_has_pending, *key):
            return
        clear_dispatch_turn(key)  # 批次已停止/移除，旧让位请求失效
    lock = group_lock(key)
    if not lock.acquire(blocking=False):
        # P6 派发器正占用/提交该组批次：本轮跳过，下轮再读
        logger.info(f'后端日志：企微代理派发器占用组级锁，本轮跳过读取 '
                    f'device={key[1]} account={key[2]}')
        return
    try:
        await _run_group_locked(items, device)
    finally:
        lock.release()


def _group_has_pending(tenant_id, device_id, account):
    """确认先前抢锁失败的批次仍可派发，避免旧请求一直阻断读取。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''SELECT 1 FROM bs_wecom_proxy_batches b
               JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
               JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=b.tenant_id
                    AND s.task_id=b.task_id AND s.session=b.session
               WHERE b.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                 AND b.status=%s AND t.status=%s AND t.stop_requested=FALSE
                 AND s.status=%s LIMIT 1''',
            (tenant_id, device_id, account, proxy_tasks.BATCH_PENDING,
             proxy_tasks.TASK_RUNNING, proxy_tasks.TARGET_ACTIVE))
        return cursor.fetchone() is not None


async def _run_group_locked(items, device):
    """组级锁内的单组处理体。"""
    first = items[0]
    tenant_id = first['tenant_id']
    device_id = str(first['device_id'])
    if await asyncio.to_thread(_group_runner_busy, tenant_id, device_id,
                               first['wecom_account_id']):
        logger.info(f'后端日志：企微代理组内回答 Runner 执行中，本轮整组不读 '
                    f'device={device_id} account={first["wecom_account_id"]}')
        return
    await _run_targets(items, device, parallel=False)


async def _run_targets(items, device, *, parallel):
    occupied = set() if parallel else await asyncio.to_thread(
        _occupied_sessions, items[0]['tenant_id'], [item['session'] for item in items])
    # Prefer an active owner over a recovering historical target for the same
    # session without affecting cross-session rotation.
    active_sessions = {item['session'] for item in items
                       if item['status'] == proxy_tasks.TARGET_ACTIVE and not item['stop_requested']}
    handled = set()
    for item in items:
        locator = item['session']
        if locator in handled or item['stop_requested']:
            continue  # 同组同会话只读一次（设计 §9.3；启动归属唯一性下的防御）
        if locator in active_sessions and item['status'] != proxy_tasks.TARGET_ACTIVE:
            continue
        handled.add(locator)
        if locator in occupied:
            continue
        try:
            if proxy_tasks.monitor_target_needs_baseline(item):
                if await asyncio.to_thread(_baseline_has_active_batch, item):
                    continue
                await _resume_target_baseline(item, device, parallel=parallel)
            elif item['wb1_cursor']:
                await _process_target(item, device, parallel=parallel)
            else:
                logger.warning(f'后端日志：企微代理目标缺少基线游标 '
                               f'task={item["task_id"]} target={item["target_id"]}')
        except Exception as error:
            logger.error(f'后端日志：企微代理监控目标读取异常 task={item["task_id"]} '
                         f'target={item["target_id"]} error={type(error).__name__}')


async def _resume_target_baseline(item, device, *, parallel):
    locator, account = item['session'], item['wecom_account_id']
    proxy_api = _proxy_api()
    if parallel or item['monitor_invocation_id']:
        data, call_error = await proxy_api._parallel_monitor_read(item, limit=MONITOR_PAGE_SIZE, purpose='baseline')
        if data is None and call_error is None:
            return
        error = _error_parts(call_error) if call_error is not None else _read_page_error(data, account)
        scan = item['monitor_scan'] or {}
        if not error:
            observed = (*(data.get('sessions') or []), *(data.get('resolved_targets') or []))
            if (not any(isinstance(row, dict) and row.get('session') == locator for row in observed)
                    or (scan.get('generation') and scan['generation'] != data['source_generation'])):
                error = ('PROXY_READ_INVALID', '本地读取未完整确认原会话基线')
        if error:
            await asyncio.to_thread(_finish_read_failure, item)
            logger.warning(f'后端日志：企微原监控恢复基线待重试 task={item["task_id"]} code={error[0]}')
            return
        watermark = proxy_tasks.session_watermark(data, locator)
        watermark = max((value for value in (scan.get('watermark'), watermark) if value is not None), default=None)
        if data.get('has_more') is True:
            pages = scan.get('pages', 0) + 1
            if pages >= READ_MAX_PAGES:
                await asyncio.to_thread(_finish_read_failure, item, 'PROXY_BACKLOG_TOO_LARGE')
                return
            await asyncio.to_thread(_record_monitor_scan, item, {
                'purpose': 'baseline', 'cursor': data['cursor'], 'generation': data['source_generation'],
                'watermark': watermark, 'pages': pages})
            return
        baseline = {'cursor': data['cursor'], 'generation': data['source_generation'], 'self_user_id': account,
                    'watermark': watermark}
    else:
        baseline, error = await proxy_api._baseline_read(
            item['tenant_id'], item['user_id'], device, locator, monitor_account=account)
        if error is not None:
            code, _ = _error_parts(error)
            logger.warning(f'后端日志：企微原监控恢复基线待重试 task={item["task_id"]} code={code}')
            return
    if await asyncio.to_thread(proxy_tasks.resume_running_monitor_target, item, baseline):
        logger.info(f'后端日志：企微原监控已从当前水位恢复 task={item["task_id"]} target={item["target_id"]}')


def _occupied_sessions(tenant_id, sessions):
    """未决批占用会话；失败批仅在原目标仍活动且未被新批取代时占用。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''SELECT DISTINCT b.session FROM bs_wecom_proxy_batches b
               JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
               WHERE b.tenant_id=%s AND b.session=ANY(%s) AND b.status=ANY(%s)
                  AND t.status=%s AND NOT t.stop_requested
                  AND (b.status<>%s OR (COALESCE(b.cli_error,'')<>ALL(%s) AND EXISTS (
                      SELECT 1 FROM bs_wecom_proxy_task_sessions owner
                       WHERE owner.tenant_id=b.tenant_id AND owner.task_id=b.task_id
                         AND owner.session=b.session AND owner.status=%s)
                    AND NOT EXISTS (
                      SELECT 1 FROM bs_wecom_proxy_batches newer
                       WHERE newer.tenant_id=b.tenant_id AND newer.task_id=b.task_id
                         AND newer.session=b.session AND newer.id>b.id)))''',
            (tenant_id, list(sessions), list(_SERIAL_READ_BLOCKING_STATUSES),
             proxy_tasks.TASK_RUNNING, proxy_tasks.BATCH_FAILED,
             list(proxy_tasks.NON_BLOCKING_SEND_ERRORS), proxy_tasks.TARGET_ACTIVE))
        return {row['session'] for row in cursor.fetchall()}


async def _process_target(item, device, *, parallel=False):
    """消费已准备的入站，独立派发或收取本目标的下一页。"""
    tenant_id, locator = item['tenant_id'], item['session']
    purpose = 'inbound'
    if item['pending_count']:
        outcome = await asyncio.to_thread(_persist_read_result, item)
        if outcome == 'skipped':
            return
        if (outcome != 'batch' and not item['monitor_invocation_id']
                and item['pending_count'] >= _MAX_PENDING_MESSAGES):
            if not await asyncio.to_thread(_monitor_has_reconciliation_need, item):
                return
            purpose = 'observation'
    if parallel or item['monitor_invocation_id']:
        if item['monitor_invocation_id'] and (item['monitor_scan'] or {}).get('purpose') == 'observation':
            purpose = 'observation'
        remaining = _MAX_PENDING_MESSAGES - item['pending_count'] if purpose == 'inbound' else MONITOR_PAGE_SIZE
        limit = min(MONITOR_PAGE_SIZE, remaining) if remaining > 0 else MONITOR_PAGE_SIZE
        data, call_error = await _proxy_api()._parallel_monitor_read(item, limit=limit, purpose=purpose)
        if data is None and call_error is None:
            return  # This target's operation is still pending or awaits a free slot.
        error = (_error_parts(call_error) if call_error is not None
                 else _read_page_error(data, item['wecom_account_id']))
        if error is None and item['source_generation'] and data['source_generation'] != item['source_generation']:
            error = ('CURSOR_STALE', '本地读取来源与已保存的游标代次不一致')
        pages = [data] if error is None else None
    else:
        pages, error = await _drain_read(tenant_id, item['user_id'], device, locator,
                                        item['wb1_cursor'], account=item['wecom_account_id'])
    if error is not None:
        code, message = error
        if code in _TRANSIENT_READ_CODES:
            if item['monitor_invocation_id']:
                await asyncio.to_thread(_finish_read_failure, item)
            logger.warning(f'后端日志：企微代理监控读瞬态失败本轮跳过 '
                           f'task={item["task_id"]} session={locator[:60]} code={code}')
            return
        # 源库代际/游标失效、目标读取失败等：halted 该会话并显示原因，其他会话继续
        # （监控读不重试到成功；halted_reason 记 CLI 失败码）
        logger.error(f'后端日志：企微代理目标停住待人工 task={item["task_id"]} '
                     f'session={locator[:60]} code={code} message={message}')
        await asyncio.to_thread(_finish_read_failure, item, code)
        return
    ready = await proxy_settlement.reconcile_target(item, device, pages)
    if purpose == 'observation' and (parallel or item['monitor_invocation_id']):
        # Pages may include new inbound messages for which capacity is still
        # unavailable. The independent scanner can prove an outbound fact while
        # the ordinary read later replays from the last durably accepted cursor.
        scan = ({'purpose': purpose, 'cursor': pages[-1]['cursor']}
                if pages[-1].get('has_more') is True and not ready else None)
        await asyncio.to_thread(_record_monitor_scan, item, scan)
        return
    candidates, max_seen = _collect_candidates(pages, locator, item['processed_position'])
    cursor, generation = _final_read_position(pages)
    try:
        outcome = await asyncio.to_thread(
            _persist_read_result, item, cursor, generation, max_seen, candidates, ready)
    except proxy_tasks.ConversationServiceError as exc:
        if exc.code == 'PROXY_BATCH_OCCUPIED':
            # 并发下同会话未决批已由他方创建（部分唯一索引判出）：回滚已由
            # 连接上下文完成，下轮按占用跳过
            logger.info(f'后端日志：企微代理建批遇会话占用，下轮跳过 '
                        f'task={item["task_id"]} session={locator[:60]}')
            return
        raise
    if outcome == 'batch':
        logger.info(f'后端日志：企微代理监控建批 task={item["task_id"]} '
                    f'session={locator[:60]}')


async def _drain_read(tenant_id, user_id, device, locator, cursor, *, account):
    """单目标受信读按 has_more 有界排空（沿 _baseline_read 的页数上限）。

    返回 (页列表, None)；失败返回 (None, (code, message))——单目标 failed 数组
    透传 CLI 失败码，invocation 级错误透传其失败码。
    """
    proxy_api = _proxy_api()
    pages = []
    for _ in range(READ_MAX_PAGES):
        arguments = {'sessions': [locator], 'limit': 50}
        if cursor:
            arguments['cursor'] = cursor
        data, call_error = await proxy_api._read_sessions_call(tenant_id, user_id,
                                                               device, arguments, monitor_account=account)
        if call_error is not None:
            return None, _error_parts(call_error)
        error = _read_page_error(data, account)
        if error:
            return None, error
        if pages and data['source_generation'] != pages[0]['source_generation']:
            return None, ('CURSOR_STALE', '分页读取期间本地源切换')
        pages.append(data)
        cursor = data['cursor']
        if data.get('has_more') is not True:
            return pages, None
    return None, ('PROXY_BACKLOG_TOO_LARGE',
                  '会话积压超过单次读取上限（20 页×50 条），请先消化积压后重试')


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


def _collect_candidates(pages, locator, processed_position):
    """读取页 → (候选消息列表, 本轮最大 msg_id)。

    候选＝side=peer、非系统、msg_id > processed_position（设计 §9.3：本机自己
    发送与系统消息不激活；群聊不按关键词预判，多个成员一并入批）。同页内按
    msg_id 去重保持原顺序，输入快照取原消息 dict（原文＋身份字段原样）。
    """
    candidates_by_id = {}
    max_seen = None
    for data in pages:
        for message in _page_messages(data, locator):
            msg_id = message.get('msg_id')
            if not isinstance(msg_id, int) or isinstance(msg_id, bool):
                continue
            if max_seen is None or msg_id > max_seen:
                max_seen = msg_id
            if message.get('side') != 'peer' or message.get('system') is True:
                continue
            if processed_position is not None and msg_id <= processed_position:
                continue
            candidates_by_id.setdefault(msg_id, message)
    candidates = [candidates_by_id[key] for key in sorted(candidates_by_id)]
    return candidates, max_seen


def _final_read_position(pages):
    """排空后的读取位置＝末页游标与源库代次（下次监控读起点，契约 §4 三事实①）。"""
    last = pages[-1] if pages else {}
    return last.get('cursor'), last.get('source_generation')


def _lock_read_position(db, item):
    """Serialize acceptance with stop, reset and rewards from an older read."""
    from psycopg2.extras import Json

    db.execute(
        """SELECT status, stop_requested FROM bs_wecom_proxy_tasks
           WHERE id=%s AND tenant_id=%s AND user_id=%s FOR UPDATE""",
        (item['task_id'], item['tenant_id'], item['user_id']))
    task = db.fetchone()
    if not task or task['status'] != proxy_tasks.TASK_RUNNING or task['stop_requested']:
        return None
    db.execute(
        """SELECT status, processed_position, source_generation, pending_inbound
             FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND id=%s AND task_id=%s AND session=%s
              AND (status=%s OR (status='active' AND %s='halted'))
              AND wb1_cursor IS NOT DISTINCT FROM %s
              AND source_generation IS NOT DISTINCT FROM %s
              AND last_checked_at IS NOT DISTINCT FROM %s
              AND monitor_invocation_id IS NOT DISTINCT FROM %s
              AND monitor_scan IS NOT DISTINCT FROM %s
            FOR UPDATE""",
        (item['tenant_id'], item['target_id'], item['task_id'], item['session'], item['status'], item['status'],
         item['wb1_cursor'], item['source_generation'], item['last_checked_at'],
         item['monitor_invocation_id'], Json(item['monitor_scan']) if item['monitor_scan'] else None))
    return db.fetchone()


def _batch_occupancy(db, item):
    """Return relevant occupied slots and the highest frozen input for this task."""
    db.execute(
        """SELECT b.task_id,b.batch_end_msg_id FROM bs_wecom_proxy_batches b
            WHERE b.tenant_id=%s AND b.session=%s
              AND (b.status IN ('pending','running','waiting','reconcile_hold')
                   OR (b.task_id=%s AND b.status='failed'
                       AND COALESCE(b.cli_error,'')<>ALL(%s)
                       AND NOT EXISTS (
                           SELECT 1 FROM bs_wecom_proxy_batches newer
                            WHERE newer.tenant_id=b.tenant_id AND newer.task_id=b.task_id
                              AND newer.session=b.session AND newer.id>b.id)))""",
        (item['tenant_id'], item['session'], item['task_id'], list(proxy_tasks.NON_BLOCKING_SEND_ERRORS)))
    rows = db.fetchall()
    frozen = max((row['batch_end_msg_id'] for row in rows
                  if row['task_id'] == item['task_id'] and row['batch_end_msg_id'] is not None),
                 default=None)
    return bool(rows), frozen


def _baseline_has_active_batch(item):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        occupied, _ = _batch_occupancy(conn.cursor(), item)
        return occupied


def _monitor_has_reconciliation_need(item):
    """At capacity, only a page that can settle an earlier send is useful."""
    from src.db.database import get_db_connection

    scope = (item['tenant_id'], item['wecom_account_id'], item['session'])
    with get_db_connection() as conn:
        db = conn.cursor()
        db.execute(
            """SELECT 1 FROM bs_wecom_proxy_batches b
                 JOIN bs_wecom_proxy_tasks t ON t.tenant_id=b.tenant_id AND t.id=b.task_id
                WHERE b.tenant_id=%s AND t.wecom_account_id=%s AND b.session=%s
                  AND (b.status='reconcile_hold' OR (b.status IN ('pending','waiting') AND t.status<>'running'))
               UNION ALL
               SELECT 1 FROM bs_wecom_proxy_task_sessions s
                 JOIN bs_wecom_proxy_tasks t ON t.tenant_id=s.tenant_id AND t.id=s.task_id
                WHERE s.tenant_id=%s AND t.wecom_account_id=%s AND s.session=%s
                  AND s.opening_send_status IN ('sending','unknown','unconfirmed') LIMIT 1""",
            (*scope, *scope))
        return db.fetchone() is not None


def _opening_in_flight(db, item):
    db.execute(
        """SELECT 1 FROM bs_wecom_proxy_task_sessions s
            JOIN bs_wecom_proxy_tasks t ON t.tenant_id=s.tenant_id AND t.id=s.task_id
           WHERE s.tenant_id=%s AND t.wecom_account_id=%s AND s.session=%s
             AND (s.opening_send_status IN ('sending','unknown','unconfirmed')
                  OR (s.task_id=%s AND s.opening_send_status='pending')) LIMIT 1""",
        (item['tenant_id'], item['wecom_account_id'], item['session'], item['task_id']))
    return db.fetchone() is not None


def _persist_read_result(item, cursor=None, generation=None, max_seen=None, candidates=(), ready=True):
    """Atomically accept the read and freeze at most one batch for the same target."""
    from psycopg2.extras import Json
    from src.db.database import get_db_connection

    tenant_id, task_id = item['tenant_id'], item['task_id']
    with get_db_connection() as conn:
        db = conn.cursor()
        target = _lock_read_position(db, item)
        if not target:
            return 'skipped'
        occupied, frozen = _batch_occupancy(db, item)
        floor = max((position for position in (target['processed_position'], frozen)
                     if position is not None), default=None)
        pending = target['pending_inbound']
        if cursor and pending and generation != target['source_generation']:
            proxy_tasks.mark_target_halted_in_tx(db, tenant_id, task_id, item['session'], 'CURSOR_STALE')
            _clear_read_slot(db, item)
            conn.commit()
            return 'skipped'

        merged = {}
        for message in (*pending, *candidates):
            msg_id = message['msg_id']
            if floor is None or msg_id > floor:
                merged.setdefault(msg_id, message)
        work = [merged[key] for key in sorted(merged)]
        new_batch = []
        if work and ready and not occupied and target['status'] == proxy_tasks.TARGET_ACTIVE:
            if not _opening_in_flight(db, item):
                new_batch, work = work[:_MAX_PENDING_MESSAGES], work[_MAX_PENDING_MESSAGES:]
        if len(work) > _MAX_PENDING_MESSAGES:
            # Saturated while the original send is still live. The page can help
            # reconcile that send, but it cannot move the cursor past unstored input.
            _clear_read_slot(db, item)
            conn.commit()
            return 'backpressure'
        if new_batch:
            proxy_tasks.create_batch_in_tx(
                db, tenant_id, item['user_id'], task_id=task_id, session=item['session'],
                batch_end_msg_id=new_batch[-1]['msg_id'],
                input_snapshot={
                    'schema_version': proxy_tasks.PROXY_SCHEMA_VERSION,
                    'session': item['session'],
                    'source_generation': generation or target['source_generation'],
                    'messages': new_batch,
                },
                agent_id=item['agent_id'],
                instruction_snapshot=item['instruction'],
                web_session_id=item['web_session_id'])
        if cursor:
            db.execute(
                """UPDATE bs_wecom_proxy_task_sessions SET pending_inbound=%s,
                           monitor_invocation_id=NULL, monitor_scan=NULL, wb1_cursor=%s, source_generation=%s,
                           updated_at=CURRENT_TIMESTAMP, last_checked_at=CURRENT_TIMESTAMP,
                           latest_seen_msg_id=GREATEST(latest_seen_msg_id,%s),
                           idle_read_count=idle_read_count+%s
                   WHERE tenant_id=%s AND id=%s""",
                (Json(work), cursor, generation, max_seen, int(not work and not new_batch),
                 tenant_id, item['target_id']))
        elif work != pending:
            db.execute("""UPDATE bs_wecom_proxy_task_sessions SET pending_inbound=%s
                           WHERE tenant_id=%s AND id=%s""",
                       (Json(work), tenant_id, item['target_id']))
        conn.commit()
    return 'batch' if new_batch else 'cursor'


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
            db.execute("""UPDATE bs_wecom_proxy_task_sessions SET monitor_invocation_id=NULL, monitor_scan=%s
                            WHERE tenant_id=%s AND id=%s""",
                       (Json(scan) if scan else None, item['tenant_id'], item['target_id']))
            conn.commit()


def _finish_read_failure(item, reason=None):
    """Only the owner of the current read may release its slot or halt the target."""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        db = conn.cursor()
        if _lock_read_position(db, item):
            _clear_read_slot(db, item)
            if reason:
                proxy_tasks.mark_target_halted_in_tx(
                    db, item['tenant_id'], item['task_id'], item['session'], reason)
            conn.commit()
