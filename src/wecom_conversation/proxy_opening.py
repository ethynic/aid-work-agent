"""Persisted one-shot WeCom sends owned by the existing proxy device dispatcher."""
from __future__ import annotations

import asyncio

from loguru import logger

from src.db.database import get_db_connection
from src.local_tools import repository
from src.wecom_conversation.wecom_send_status import SendStatusScopeError, original_scope

from . import proxy_send_recovery, proxy_tasks
from .scheduled_sends import group_has_turn_in_tx

from .operations import RECONCILE, RECONCILIATION_KIND, SEND_TEXT, DeviceCall, enqueue_in_tx

SEND_KIND = 'wecom_proxy_opening'
SCOPE_REJECTED = 'WECOM_SEND_SCOPE_INVALID'


def _completed_data(alias):
    # Match the successful part of repository.observed_invocation. SQL only
    # selects a turn; the dispatcher still validates the accepted result.
    return f'''(CASE WHEN {alias}.state='succeeded' THEN {alias}.result_json->'data'
                WHEN {alias}.state='unknown'
                  AND {alias}.result_json->'_late_result'->'success'='true'::jsonb
                  AND {alias}.result_json->'_late_result'->>'effect' IN ('none','applied')
                THEN {alias}.result_json->'_late_result'->'data' END)'''


_original_data = _completed_data('i')
_reconcile_data = _completed_data('r')
OPENING_RECONCILIATION_WORK = f'''(s.opening_send_status='unknown' AND (
    ({_original_data}->>'verification'='local-record' AND {_original_data}->>'session'=s.session)
    OR {_reconcile_data}->>'send_status'='confirmed'
    OR r.state IN ('queued','claimed','running','cancel_requested')
    OR (s.opening_send_reconcile_id IS NULL AND s.opening_send_error IS DISTINCT FROM '{SCOPE_REJECTED}'
        AND i.effect IN ('unknown','applied','partial')
        AND (i.result_json->'data' ? 'receipt_id' OR i.result_json->'_late_result'->'data' ? 'receipt_id'))))'''


def _load_group(key):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'''SELECT s.id AS target_id,s.task_id,s.session,s.web_session_id,s.opening_send_status,s.opening_send_retry_count,
                      s.opening_send_invocation_id,s.opening_send_reconcile_id,
                      t.tenant_id,t.user_id,t.device_id,t.opening_message,
                      to_jsonb(i) AS invocation,to_jsonb(r) AS reconciliation
                 FROM bs_wecom_proxy_task_sessions s JOIN bs_wecom_proxy_tasks t
                   ON t.tenant_id=s.tenant_id AND t.user_id=s.user_id AND t.id=s.task_id
                 LEFT JOIN local_tool_invocations i ON i.id=s.opening_send_invocation_id
                   AND i.tenant_id=s.tenant_id AND i.user_id=s.user_id
                 LEFT JOIN local_tool_invocations r ON r.id=s.opening_send_reconcile_id
                   AND r.tenant_id=s.tenant_id AND r.user_id=s.user_id
                WHERE t.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                  AND ({proxy_tasks.OPENING_BLOCKS_GROUP_SQL}
                    OR {OPENING_RECONCILIATION_WORK})
                ORDER BY s.id''', key)
        return [dict(row) for row in cursor.fetchall()]


def _finish(row, previous, status, error=None):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if previous == 'pending':
            task = proxy_tasks._task_for_update(cursor, row['tenant_id'], row['user_id'], row['task_id'])
            proxy_tasks.lock_device_group_in_tx(cursor, task)
            key = (task['tenant_id'], str(task['device_id']), task['wecom_account_id'])
            if (proxy_tasks.device_group_busy_in_tx(cursor, task, include_pending_opening=False)
                    or group_has_turn_in_tx(cursor, key, include_queued=True)):
                return False  # A stale readiness failure cannot skip someone else's turn.
        cursor.execute(
            '''UPDATE bs_wecom_proxy_task_sessions
                  SET opening_send_status=%s,opening_send_error=%s
                WHERE tenant_id=%s AND user_id=%s AND task_id=%s AND id=%s
                  AND opening_send_status=%s''',
            (status, error, row['tenant_id'], row['user_id'], row['task_id'], row['target_id'], previous))
        changed = cursor.rowcount
        conn.commit()
    if changed and error:
        logger.warning(f'后端日志：企微首启发送 task={row["task_id"]} target={row["target_id"]} '
                       f'invocation={row["opening_send_invocation_id"]} code={error}')
    return bool(changed)


def _bind(row, *, reconcile=False):
    """Creation and the pointer to the original invocation commit together."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        tenant_id, user_id = row['tenant_id'], row['user_id']
        task = proxy_tasks._task_for_update(cursor, tenant_id, user_id, row['task_id'])
        if not reconcile:
            proxy_tasks.lock_device_group_in_tx(cursor, task)
            key = (task['tenant_id'], str(task['device_id']), task['wecom_account_id'])
            if (proxy_tasks.device_group_busy_in_tx(cursor, task, include_pending_opening=False)
                    or group_has_turn_in_tx(cursor, key, include_queued=True)):
                return False
        cursor.execute(
            '''SELECT * FROM bs_wecom_proxy_task_sessions
                WHERE tenant_id=%s AND user_id=%s AND task_id=%s AND id=%s FOR UPDATE''',
            (tenant_id, user_id, task['id'], row['target_id']))
        target = cursor.fetchone()
        if reconcile:
            if target['opening_send_status'] != 'unknown' or target['opening_send_reconcile_id']:
                return False
            # The repository revalidates this scope before creating and delivering the read.
            repository.lock_operation_admission(cursor, tenant_id)
            scope = original_scope(cursor, tenant_id, user_id, target['web_session_id'],
                                   str(target['opening_send_invocation_id']), device_id=str(task['device_id']))
            role, kind = RECONCILE, RECONCILIATION_KIND
            arguments = {'receipt_id': scope['receipt_id']}
            binding = {'version': 1, 'send_invocation_id': scope['send_invocation_id']}
        else:
            if (target['opening_send_status'] != 'pending' or target['status'] != proxy_tasks.TARGET_ACTIVE
                    or task['status'] != proxy_tasks.TASK_RUNNING or task['stop_requested']):
                return False
            cursor.execute(f'''SELECT 1 FROM bs_wecom_proxy_task_sessions s WHERE s.id=%s
                                AND {proxy_tasks.OPENING_BLOCKS_GROUP_SQL}''', (target['id'],))
            if cursor.fetchone() is None:
                return False
            role, kind = SEND_TEXT, SEND_KIND
            arguments = {'session': target['session'], 'text': task['opening_message']}
            binding = {'version': 1, 'task_id': task['id'], 'target_id': target['id']}
        key = f'proxy-opening:{target["id"]}'
        if target['opening_send_retry_count']:
            key += f':{target["opening_send_retry_count"]}'
        invocation_id = enqueue_in_tx(
            cursor, tenant_id, user_id, str(task['device_id']), role, arguments,
            target['web_session_id'], business_kind=kind,
            business_ref=binding, dedupe_key=key, verify_binding=True)
        if reconcile:
            cursor.execute('''UPDATE bs_wecom_proxy_task_sessions SET opening_send_reconcile_id=%s
                              WHERE id=%s''', (invocation_id, target['id']))
        else:
            cursor.execute('''UPDATE bs_wecom_proxy_task_sessions
                                 SET opening_send_invocation_id=%s,opening_send_status='sending'
                               WHERE id=%s''', (invocation_id, target['id']))
        conn.commit()
        return True


def _expire_unclaimed(invocation):
    # Same wait budget as ordinary WeCom text send. An unclaimed call cannot
    # be allowed to start indefinitely after its device went away.
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''UPDATE local_tool_invocations SET state='expired',effect='none',finished_at=NOW()
                WHERE id=%s AND tenant_id=%s AND state='queued'
                  AND created_at<=NOW()-(%s*INTERVAL '1 second')''',
            (invocation['id'], invocation['tenant_id'], DeviceCall(SEND_TEXT).timeout_seconds))
        changed = cursor.rowcount
        conn.commit()
    return changed


def _active(invocation):
    if invocation['state'] == 'queued':
        return not _expire_unclaimed(invocation)
    if invocation['state'] not in repository.TERMINAL_STATES:
        if repository.claim_lease_expired(invocation['id'], invocation['tenant_id']):
            repository.expire_stale_claims()
        return True  # Observe the new authoritative state on the next tick.
    return False


def _confirmed(invocation, row):
    data = (invocation.get('result_json') or {}).get('data') or {}
    return (invocation['state'] == 'succeeded' and data.get('verification') == 'local-record'
            and data.get('session') == row['session'])


def _settle_send(row):
    invocation = row['invocation']
    if _active(invocation):
        return False
    current = repository.observed_invocation(invocation)
    if _confirmed(current, row):
        _finish(row, 'sending', 'succeeded')
    elif current['state'] in ('failed', 'cancelled', 'expired') and (
            current['effect'] == 'none' or not current['started_at']):
        _finish(row, 'sending', 'failed' if row['opening_send_retry_count'] else 'unknown',
                current['error_code'] or 'OPENING_SEND_NOT_EXECUTED')
    elif current['state'] == 'queued':
        _finish(row, 'sending', 'failed' if row['opening_send_retry_count'] else 'unknown',
                'OPENING_SEND_NOT_EXECUTED')
    else:
        _finish(row, 'sending', 'unknown', current['error_code'] or 'EXECUTION_UNKNOWN')
    return True


async def _reconcile(row):
    original = repository.observed_invocation(row['invocation'])
    if _confirmed(original, row):
        await asyncio.to_thread(_finish, row, 'unknown', 'succeeded')
        return
    read = row['reconciliation']
    if read:
        if await asyncio.to_thread(_active, read):
            return
        read = repository.observed_invocation(read)
        data = (read.get('result_json') or {}).get('data') or {}
        confirmed = read['state'] == 'succeeded' and data.get('send_status') == 'confirmed'
        if confirmed:
            await asyncio.to_thread(_finish, row, 'unknown', 'succeeded')
        return
    try:
        await asyncio.to_thread(_bind, row, reconcile=True)
    except SendStatusScopeError:
        # Park the unusable receipt until a monitor read or a confirmed late result.
        await asyncio.to_thread(_finish, row, 'unknown', 'unknown', SCOPE_REJECTED)
    except repository.DeviceOperationUnresolved:
        # Original evidence remains durable; wait for the same device's existing admission.
        return


async def settle_active(key):
    """Release any completed send before the dispatcher selects a new queue turn."""
    rows = await asyncio.to_thread(_load_group, key)
    sending = next((row for row in rows if row['opening_send_status'] == 'sending'), None)
    busy = sending is not None and not await asyncio.to_thread(_settle_send, sending)
    return rows, busy


async def run_tick(key, *, runner_busy, rows=None):
    """Called only with the shared group lock. True leaves ordinary work behind this send."""
    from . import proxy_api

    if rows is None:
        rows, busy = await settle_active(key)
        if busy:
            return True
    for row in rows:
        if row['opening_send_status'] != 'pending':
            continue
        if runner_busy:
            return True
        tenant_id, user_id = row['tenant_id'], row['user_id']
        _, error = await proxy_api._task_device(tenant_id, user_id, row['device_id'], (SEND_TEXT,))
        code = None
        if error is not None:
            from .proxy_dispatcher import proxy_monitor_error_parts
            code, _ = proxy_monitor_error_parts(error)
        else:
            try:
                await asyncio.to_thread(_bind, row)
                # A peer can take occupancy after this tick's snapshot. Yield
                # after a rejected binding as well and reload the group next tick.
                return True
            except repository.DeviceOperationUnresolved as exc:
                code = str(exc)
        if code in ('PROXY_CAPABILITY_MISSING', 'LOCAL_DEVICE_UNSUPPORTED',
                    'LOCAL_DEVICE_NOT_SELECTED', 'LOCAL_DEVICE_PLUGIN_CHANGED'):
            return True  # No invocation was created. Keep the original opening send queued.
        failure = 'failed' if row['opening_send_retry_count'] else 'unknown'
        if code and not await asyncio.to_thread(_finish, row, 'pending', failure, code):
            return True
    if not runner_busy:
        # Reconciliation never sits ahead of a new send or holds the monitor queue.
        for row in rows:
            if row['opening_send_status'] == 'unknown':
                await _reconcile(row)
    return False


def reconcile_target_read(item, pages):
    """Settle unresolved opening sends from accepted reads without creating a send."""
    tenant_id, account, session = item['tenant_id'], item['wecom_account_id'], item['session']
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT s.*,t.device_id,t.status AS task_status,t.stop_requested FROM bs_wecom_proxy_task_sessions s
                            JOIN bs_wecom_proxy_tasks t ON t.tenant_id=s.tenant_id AND t.id=s.task_id
                           WHERE s.tenant_id=%s AND t.wecom_account_id=%s AND s.session=%s
                             AND s.opening_send_status IN ('pending','sending','unknown','unconfirmed')
                           ORDER BY s.id''', (tenant_id, account, session))
        targets = cursor.fetchall()
        ready = True
        read_start = proxy_send_recovery.monitor_read_start(cursor, item) if targets else None
        for target in targets:
            if target['opening_send_status'] == 'pending':
                ready &= target['task_id'] != item['task_id']
                continue
            cursor.execute(f'''SELECT {proxy_send_recovery.SEND_COLUMNS} FROM local_tool_invocations i
                                WHERE i.tenant_id=%s AND i.user_id=%s AND i.device_id=%s AND i.id=%s
                                  AND i.business_kind=%s''',
                           (tenant_id, target['user_id'], target['device_id'], target['opening_send_invocation_id'], SEND_KIND))
            row = cursor.fetchone()
            if row:
                original = dict(row)
                status, evidence, _ = proxy_send_recovery.observed_result(
                    cursor, original, session=session, account=account, generation=target['source_generation'],
                    pages=pages if target['user_id'] == item['user_id'] and str(target['device_id']) == str(item['device_id']) else (),
                    read_start=read_start)
            else:
                status, evidence = 'not_sent', target['opening_send_error'] or 'OPENING_SEND_NOT_EXECUTED'
            if status is None:
                ready = False
                continue
            if status == 'not_sent' and target['opening_send_reconcile_id']:
                cursor.execute('''SELECT state FROM local_tool_invocations
                                   WHERE tenant_id=%s AND id=%s''',
                               (tenant_id, target['opening_send_reconcile_id']))
                read = cursor.fetchone()
                if read and read['state'] not in repository.TERMINAL_STATES:
                    ready = False
                    continue
            repeatable = (proxy_send_recovery.safe_to_retry(original, evidence) if row is not None
                          else not target['opening_send_invocation_id'])
            retry = (status == 'not_sent' and target['task_id'] == item['task_id']
                     and target['status'] == proxy_tasks.TARGET_ACTIVE
                     and target['task_status'] == proxy_tasks.TASK_RUNNING and not target['stop_requested']
                     and not target['opening_send_retry_count'] and repeatable)
            cursor.execute('''UPDATE bs_wecom_proxy_task_sessions s SET opening_send_status=%s,opening_send_error=%s,
                                 opening_send_retry_count=opening_send_retry_count+%s,
                                 opening_send_reconcile_id=CASE WHEN %s THEN NULL ELSE opening_send_reconcile_id END
                               WHERE s.id=%s AND s.tenant_id=%s AND s.opening_send_status=%s
                                 AND s.opening_send_invocation_id IS NOT DISTINCT FROM %s
                                 AND (NOT %s OR EXISTS(SELECT 1 FROM bs_wecom_proxy_tasks t
                                     WHERE t.tenant_id=s.tenant_id AND t.id=s.task_id AND t.status='running' AND NOT t.stop_requested))''',
                           ('pending' if retry else 'succeeded' if status == 'sent' else 'failed',
                            None if status == 'sent' or retry else evidence, int(retry), retry,
                            target['id'], tenant_id, target['opening_send_status'],
                            target['opening_send_invocation_id'], retry))
            ready &= bool(cursor.rowcount)
            if retry:
                ready = False
        conn.commit()
    return ready
