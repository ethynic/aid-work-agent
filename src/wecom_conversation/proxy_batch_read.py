"""P27 monitor transport. The original per-session checkpoint remains authoritative."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from uuid import uuid4

from loguru import logger

from src.config.settings import settings
from src.db.database import get_db_connection

from .operations import DeviceCall, READ_MANY, enqueue_in_tx, invocation_role, parallel_monitor_in_tx


BATCH_MAX_TARGETS = 50
BATCH_MAX_ARGUMENT_BYTES = 64 * 1024
WAIT_MAX_MS = 55000
IDLE_RECHECK_SECONDS = 120
IDLE_MERGE_SECONDS = 2


def supports_batch(operation):
    schema = (operation.definition['inputSchema'].get('properties') or {}).get('monitor_batch') or {}
    version = (schema.get('properties') or {}).get('version') or {}
    return schema.get('type') == 'object' and (version.get('const') == 1 or version.get('enum') == [1])


def supports_wait(operation):
    schema = (operation.definition['inputSchema'].get('properties') or {}).get('monitor_batch') or {}
    properties = schema.get('properties') or {}
    duration = properties.get('wait_for_change_ms') or {}
    return (duration.get('type') == 'integer' and duration.get('maximum', WAIT_MAX_MS) == WAIT_MAX_MS
            and (properties.get('change_token') or {}).get('type') == 'string')


def priority_key(item):
    return sha256(item['session'].encode('utf-8')).hexdigest()[:16]


def _supports_priority(operation):
    batch = operation.definition['inputSchema']['properties']['monitor_batch']
    schema = batch['properties'].get('priority_candidates') or {}
    return (supports_wait(operation) and schema.get('type') == 'array' and schema.get('maxItems') == 500
            and (schema.get('items') or {}).get('type') == 'string')


def batch_enabled(key, operation):
    tenant, _, device, account = key
    return (any((group.tenant_id, group.device_id, group.account) == (tenant, device, account)
                for group in settings.wecom_proxy.batch_monitor_groups)
            and supports_batch(operation))


def batch_candidate(item):
    scan = item['monitor_scan'] or {}
    return (item['status'] == 'active' and item['session'].startswith('ws1.') and item['source_generation']
            and (item['wb1_cursor'] or '').startswith('wb1.') and not item['monitor_invocation_id']
            and (not scan or scan.get('batch_deferred') is True or 'change_token' in scan))


def _request(targets, limit):
    return {'monitor_batch': {'version': 1, 'targets': targets}, 'limit': limit}


def candidate_chunks(items, limit):
    chunk = []
    # Leave room for the surrounding object and separators of the frozen request.
    size = 128
    for item in items:
        target = {'session': item['session'], 'cursor': item['wb1_cursor']}
        target_size = len(json.dumps(target, ensure_ascii=False).encode('utf-8')) + 2
        if chunk and (len(chunk) >= BATCH_MAX_TARGETS or size + target_size > BATCH_MAX_ARGUMENT_BYTES):
            yield chunk
            limit -= 1
            if not limit:
                return
            chunk, size = [], 128
        chunk.append(item)
        size += target_size
    if chunk:
        yield chunk


def _routes(cursor, items):
    """Leave exceptional reads to the existing per-target recovery path."""
    first = items[0]
    scope = (first['tenant_id'], first['wecom_account_id'], [item['session'] for item in items])
    owners = {item['session']: item['task_id'] for item in items}
    busy, single, preparing = set(), set(), set()
    cursor.execute("""SELECT b.task_id,b.session,b.status,b.reply_mode,t.status AS task_status,t.stop_requested,
                             s.status AS target_status
        FROM bs_wecom_proxy_batches b
        JOIN bs_wecom_proxy_tasks t ON t.tenant_id=b.tenant_id AND t.id=b.task_id
        JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=b.tenant_id AND s.task_id=b.task_id AND s.session=b.session
        WHERE b.tenant_id=%s AND t.wecom_account_id=%s AND b.session=ANY(%s)
          AND (b.status IN ('pending','running','waiting','reconcile_hold')
               OR (b.status='failed' AND b.cli_error IS DISTINCT FROM 'WECOM_PROXY_REPLY_REPLACED'
                   AND COALESCE(b.cli_error,'') NOT LIKE 'submit_rejected:%%'
                   AND NOT EXISTS (SELECT 1 FROM bs_wecom_proxy_batches newer
                       WHERE newer.tenant_id=b.tenant_id AND newer.task_id=b.task_id
                         AND newer.session=b.session AND newer.id>b.id)))""", scope)
    for row in cursor.fetchall():
        session = row['session']
        if row['status'] == 'running' or (row['status'] in ('pending', 'waiting') and
                row['task_status'] == 'running' and not row['stop_requested'] and row['target_status'] == 'active'):
            busy.add(session)
            if row['task_id'] == owners[session] and row['reply_mode'] == 'prepare' and row['status'] != 'waiting':
                preparing.add(session)
        elif row['status'] != 'failed' or row['task_id'] == owners[session]:
            single.add(session)
    cursor.execute("""SELECT s.session FROM bs_wecom_proxy_task_sessions s
        JOIN bs_wecom_proxy_tasks t ON t.tenant_id=s.tenant_id AND t.id=s.task_id
        WHERE s.tenant_id=%s AND t.wecom_account_id=%s AND s.session=ANY(%s)
          AND s.opening_send_status IN ('pending','sending','unknown','unconfirmed')""", scope)
    single.update(row['session'] for row in cursor.fetchall())
    return busy, single, preparing - single


def split_candidates(items):
    with get_db_connection() as conn:
        busy, single, preparing = _routes(conn.cursor(), items)
    excluded = busy | single
    single -= busy
    return ([item for item in items if item['session'] not in excluded],
            [item for item in items if item['session'] in single],
            [item for item in items if item['session'] in preparing and not item['monitor_scan']])


def _wake_idle(items):
    """Persist the wake for later pages even when all four read slots fill."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""WITH idle AS (
            SELECT id FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND id=ANY(%s) AND status='active'
              AND monitor_invocation_id IS NULL AND monitor_scan ? 'change_token'
            ORDER BY task_id,id FOR UPDATE)
            UPDATE bs_wecom_proxy_task_sessions s
            SET monitor_scan='{"purpose":"inbound","batch_deferred":true}'::jsonb
            FROM idle WHERE s.id=idle.id AND s.tenant_id=%s RETURNING s.id,s.monitor_scan""",
            (items[0]['tenant_id'], [item['target_id'] for item in items], items[0]['tenant_id']))
        changed = {row['id']: row['monitor_scan'] for row in cursor.fetchall()}
        conn.commit()
    return [{**item, 'monitor_scan': changed[item['target_id']]} for item in items if item['target_id'] in changed]


def next_reads(candidates, now, *, changed, waiting, defer_idle=None):
    """Keep the oldest empty proof as the group's bounded wait anchor."""
    idle, ready = [], []
    for item in candidates:
        if (item['monitor_scan'] or {}).get('change_token') and item['last_checked_at']:
            idle.append(item)
        else:
            ready.append(item)
    if not idle:
        return ready, 0
    oldest = idle[0]
    age = (now - oldest['last_checked_at']).total_seconds()
    remaining_ms = int((IDLE_RECHECK_SECONDS - age) * 1000)
    if changed or remaining_ms <= 0:
        return ready + _wake_idle(idle), 0
    if ready or waiting:
        return ready, 0
    # Keep the original per-chat proofs until the scheduled check. New receipts
    # can run sooner, but cannot push the oldest proof's deadline forward.
    if defer_idle and len(idle) > BATCH_MAX_TARGETS and 0 <= age < IDLE_MERGE_SECONDS:
        try:
            if defer_idle(IDLE_MERGE_SECONDS - age):
                return [], 0
        except Exception as error:
            logger.warning(f'后端日志：企微空闲监控无法提前调度，继续本轮读取 error={type(error).__name__}')
    # Finish the backlog first. Different captures during a scan must not
    # repeatedly preempt later pages when the database is busy.
    if len({item['monitor_scan']['change_token'] for item in idle}) > 1:
        return _wake_idle(idle), 0
    return [oldest], min(WAIT_MAX_MS, remaining_ms)


def _lock_positions(cursor, items, *, invocation_id=None):
    from .proxy_tasks import TASK_SUBMISSION_ALLOWED_SQL

    first = items[0]
    cursor.execute("""SELECT id,revision FROM bs_wecom_proxy_tasks
        WHERE tenant_id=%s AND user_id=%s AND device_id=%s AND wecom_account_id=%s
          AND id=ANY(%s) AND status='running' AND NOT stop_requested ORDER BY id FOR UPDATE""",
        (first['tenant_id'], first['user_id'], first['device_id'], first['wecom_account_id'],
         sorted({item['task_id'] for item in items})))
    revisions = {row['id']: row['revision'] for row in cursor.fetchall()}
    empty_only = ("AND s.pending_inbound='[]'::jsonb AND s.halted_reason IS NULL"
                  if invocation_id and 'probe_batch_id' not in first['monitor_scan'] else '')
    cursor.execute(f"""SELECT s.id,s.task_id,s.session,s.wb1_cursor,s.source_generation,s.last_checked_at,s.monitor_scan
        FROM bs_wecom_proxy_task_sessions s
        WHERE s.tenant_id=%s AND s.task_id=ANY(%s) AND s.id=ANY(%s) AND s.status='active'
          AND s.monitor_invocation_id IS NOT DISTINCT FROM %s {empty_only} AND {TASK_SUBMISSION_ALLOWED_SQL}
        ORDER BY s.task_id,s.id FOR UPDATE""",
        (first['tenant_id'], list(revisions), [i['target_id'] for i in items], invocation_id))
    rows = {row['id']: row for row in cursor.fetchall()}
    return [item for item in items if (row := rows.get(item['target_id']))
            and all(item[key] == first[key] for key in ('tenant_id', 'user_id', 'device_id', 'wecom_account_id'))
            and revisions[row['task_id']] == item['task_revision']
            and (row['wb1_cursor'] == item['wb1_cursor'] or 'probe_batch_id' in (item['monitor_scan'] or {}))
            and all(row[key] == item[key] for key in (
                'task_id', 'session', 'source_generation', 'last_checked_at', 'monitor_scan'))]


def _probe_batches(cursor, items):
    """After locking task and target, use only the current answer's frozen end.

    A successful answer may have committed while the shared read was in flight.
    Its own checkpoint must then already match the frozen end.
    """
    if not items:
        return {}
    cursor.execute("""SELECT s.id, b.id AS batch_id, b.batch_end_msg_id,
            b.input_snapshot#>>'{read_range,end_cursor}' AS end_cursor
        FROM bs_wecom_proxy_task_sessions s JOIN bs_wecom_proxy_batches b
          ON b.tenant_id=s.tenant_id AND b.user_id=s.user_id AND b.task_id=s.task_id AND b.session=s.session
        WHERE s.tenant_id=%s AND s.user_id=%s AND s.id=ANY(%s)
          AND s.halted_reason IS NULL AND s.pending_inbound='[]'::jsonb
          AND b.reply_mode='prepare' AND b.runner_id IS NOT NULL AND b.retry_count=0 AND b.cli_error IS NULL
          AND b.input_snapshot->>'source_generation'=s.source_generation
          AND ((b.status IN ('running','pending') AND s.wb1_cursor=b.input_snapshot#>>'{read_range,start_cursor}')
            OR (b.status='succeeded' AND b.id::text=s.monitor_scan->>'probe_batch_id'
                AND s.wb1_cursor=b.input_snapshot#>>'{read_range,end_cursor}'))""",
        (items[0]['tenant_id'], items[0]['user_id'], [item['target_id'] for item in items]))
    return {row['id']: row for row in cursor.fetchall() if (row['end_cursor'] or '').startswith('wb1.')}


def settle_probes(items, invocation):
    """Only a peer beyond the frozen answer can request a fresh, prioritized read."""
    from .proxy_prepared import pilot_groups

    first = items[0]
    tenant = first['tenant_id']
    matches = {}
    with get_db_connection() as conn:
        cursor = conn.cursor()
        current = _lock_positions(cursor, items, invocation_id=first['monitor_invocation_id'])
        if not current:
            return set()
        if (invocation and invocation['state'] == 'succeeded'
                and (tenant, str(first['device_id']), first['wecom_account_id']) in pilot_groups()):
            batches = _probe_batches(cursor, current)
            for item in current:
                scan = item['monitor_scan']
                batch = batches.get(item['target_id'])
                if (not batch or batch['batch_id'] != scan['probe_batch_id']
                        or item['task_revision'] != scan.get('probe_revision')):
                    continue
                data, error, _ = read_batch({**item, 'wb1_cursor': batch['end_cursor']}, invocation)
                if data and not error and data.get('sessions') and any(
                        m.get('side') == 'peer' and m.get('system') is not True and m['msg_id'] > batch['batch_end_msg_id']
                        for m in data['sessions'][0]['messages']):
                    matches[item['target_id']] = item['session']
        cursor.execute("""UPDATE bs_wecom_proxy_task_sessions
            SET monitor_invocation_id=NULL, monitor_scan=CASE WHEN id=ANY(%s)
                THEN '{"purpose":"inbound","batch_deferred":true}'::jsonb END
            WHERE tenant_id=%s AND id=ANY(%s)""",
            (list(matches), tenant, [item['target_id'] for item in current]))
        conn.commit()
    return set(matches.values())


def settle_empty_batch(items, invocation):
    """Commit ordinary empty pages together. All other subscribers keep their individual path."""
    from psycopg2.extras import Json

    # Only a prefilter: leave message pages to the individual reader without
    # parsing them twice. read_batch still verifies every accepted position.
    result = (invocation.get('result_json') or {}).get('data')
    if not isinstance(result, dict):
        return {}
    entries = result_entries(invocation['arguments_json'], result) or {}
    empty, pages = [], {}
    for item in items:
        scan = item['monitor_scan'] or {}
        index = scan.get('batch_index')
        if (item['status'] != 'active' or item['halted_reason'] or not item['wb1_cursor']
                or not item['source_generation'] or type(index) is not int
                or scan != {'purpose': 'inbound', 'batch_index': index}
                or index not in entries or entries[index].get('messages')):
            continue
        data, error, _ = read_batch(item, invocation)
        if data and not error and data.get('sessions') and not data['has_more'] and not data['sessions'][0]['messages']:
            empty.append(item)
            pages[item['target_id']] = data
    if len(empty) < 2:
        return {}

    with get_db_connection() as conn:
        cursor = conn.cursor()
        locked = _lock_positions(cursor, empty, invocation_id=invocation['id'])
        busy, single, _ = _routes(cursor, empty)
        excluded = busy | single
        admitted = [item for item in locked if item['session'] not in excluded]
        if not admitted:
            return {}
        ids = [item['target_id'] for item in admitted]
        token = pages[ids[0]]['change_token']
        scan = Json({'purpose': 'inbound', 'change_token': token}) if token else None
        cursor.execute("""UPDATE bs_wecom_proxy_task_sessions AS s
            SET monitor_invocation_id=NULL, monitor_scan=%s, wb1_cursor=bound.next_cursor,
                updated_at=CURRENT_TIMESTAMP, last_checked_at=CURRENT_TIMESTAMP,
                idle_read_count=idle_read_count+1
            FROM unnest(%s::bigint[], %s::text[]) AS bound(id,next_cursor)
            WHERE s.tenant_id=%s AND s.id=bound.id""",
            (scan, ids, [pages[i]['cursor'] for i in ids], empty[0]['tenant_id']))
        conn.commit()
    return {i: pages[i]['priority_matches'] for i in ids}


def start_batch(items, *, wait_ms=0, priority_candidates=None, probes=()):
    from src.local_tools import repository
    from .proxy_prepared import pilot_groups
    from .proxy_api import MONITOR_MAX_IN_FLIGHT, MONITOR_PAGE_SIZE, _active_monitor_reads

    first = items[0]
    tenant_id, user_id, device_id, account = (first['tenant_id'], first['user_id'], str(first['device_id']),
                                              first['wecom_account_id'])
    with get_db_connection() as conn:
        cursor = conn.cursor()
        # Match the prepared sender's admission -> device -> task -> target order.
        repository.lock_operation_admission(cursor, tenant_id)
        if not repository.lock_active_device(cursor, tenant_id, device_id):
            return set()
        # Capacity is shared by every chunk and single read on this device.
        # A full device needs neither task locks nor more admission attempts.
        active = _active_monitor_reads(cursor, tenant_id, device_id, [item['session'] for item in items])
        if active['busy'] >= MONITOR_MAX_IN_FLIGHT:
            return None
        operation = parallel_monitor_in_tx(cursor, tenant_id, device_id)
        if operation is None or not batch_enabled((tenant_id, user_id, device_id, account), operation):
            return set()
        if wait_ms and not supports_wait(operation):
            return set()
        extras = []
        if probes and not wait_ms and (tenant_id, device_id, account) in pilot_groups():
            extras = probes[:BATCH_MAX_TARGETS - len(items)]
        locked = _lock_positions(cursor, items + extras)
        busy, single, preparing = _routes(cursor, items + extras)
        normal = {item['target_id'] for item in items}
        excluded = busy | single
        admitted = [item for item in locked if item['target_id'] in normal and item['session'] not in excluded]
        rejected = normal - {item['target_id'] for item in admitted}
        if not admitted:
            return rejected
        targets = [{'session': item['session'], 'cursor': item['wb1_cursor']} for item in admitted]
        arguments = _request(targets, MONITOR_PAGE_SIZE)
        if wait_ms:
            arguments['monitor_batch'].update(wait_for_change_ms=wait_ms, change_token=first['monitor_scan']['change_token'])
        elif priority_candidates and _supports_priority(operation):
            arguments['monitor_batch']['priority_candidates'] = priority_candidates
            if len(json.dumps(arguments, ensure_ascii=False).encode('utf-8')) > BATCH_MAX_ARGUMENT_BYTES:
                del arguments['monitor_batch']['priority_candidates']
        if len(json.dumps(arguments, ensure_ascii=False).encode('utf-8')) > BATCH_MAX_ARGUMENT_BYTES:
            return {item['target_id'] for item in items}
        if rejected and active['same_session']:
            active = _active_monitor_reads(cursor, tenant_id, device_id, [item['session'] for item in admitted])
        if active['same_session'] or (wait_ms and active['waiting']):
            return rejected
        # Spend only spare slots and bytes. Never create another invocation for a probe.
        extras = [item for item in locked if item['target_id'] not in normal and item['session'] in preparing]
        if extras and active['busy'] and _active_monitor_reads(
                cursor, tenant_id, device_id, [item['session'] for item in extras])['same_session']:
            extras = []
        batches = _probe_batches(cursor, extras)
        scans = [{'purpose': 'inbound', 'batch_index': i} for i in range(len(admitted))]
        for item in extras:
            batch = batches.get(item['target_id'])
            if not batch:
                continue
            targets.append({'session': item['session'], 'cursor': batch['end_cursor']})
            if len(json.dumps(arguments, ensure_ascii=False).encode('utf-8')) > BATCH_MAX_ARGUMENT_BYTES:
                targets.pop()
                continue
            scans.append({'purpose': 'inbound', 'batch_index': len(admitted),
                          'probe_batch_id': batch['batch_id'], 'probe_revision': item['task_revision']})
            admitted.append(item)
        cursor.execute("SELECT clock_timestamp()+(%s*interval '1 second') AS deadline",
                       (DeviceCall(READ_MANY).timeout_seconds,))
        binding = {'parallel': True, 'monitor_purpose': 'inbound', 'batch_targets': [item['target_id'] for item in admitted]}
        invocation = enqueue_in_tx(cursor, tenant_id, user_id, device_id, READ_MANY, arguments, None,
            business_kind='wecom_proxy_monitor_read', dedupe_key=uuid4().hex, business_ref=binding,
            deadline_at=cursor.fetchone()['deadline'], expected_digest=operation.digest)
        cursor.execute("""UPDATE bs_wecom_proxy_task_sessions AS s SET monitor_invocation_id=%s,
            monitor_scan=bound.scan
            FROM unnest(%s::bigint[], %s::jsonb[]) AS bound(id,scan)
            WHERE s.tenant_id=%s AND s.id=bound.id""",
            (invocation, binding['batch_targets'], [json.dumps(scan) for scan in scans], tenant_id))
        conn.commit()
        return rejected


def result_entries(arguments, data):
    source = arguments.get('monitor_batch')
    batch = data.get('monitor_batch')
    if (not isinstance(source, dict) or source.get('version') != 1 or not isinstance(source.get('targets'), list)
            or not isinstance(batch, dict) or batch.get('version') != 1 or not isinstance(batch.get('targets'), list)):
        return None
    entries = {}
    for row in batch['targets']:
        if (not isinstance(row, dict) or type(row.get('index')) is not int
                or not 0 <= row['index'] < len(source['targets']) or row['index'] in entries):
            return None
        entries[row['index']] = row
    return entries


def _bound_request(item, invocation):
    if (not invocation or invocation_role(invocation) != READ_MANY
            or invocation['business_kind'] != 'wecom_proxy_monitor_read'
            or invocation['user_id'] != item['user_id'] or str(invocation['device_id']) != str(item['device_id'])):
        return None
    ref = invocation.get('business_ref') or {}
    binding = ref.get('batch_targets')
    source = (invocation.get('arguments_json') or {}).get('monitor_batch') or {}
    targets = source.get('targets')
    index = item['monitor_scan']['batch_index']
    if (ref.get('monitor_purpose') != 'inbound' or ref.get('parallel') is not True or source.get('version') != 1
            or not isinstance(binding, list) or not isinstance(targets, list) or not 0 <= index < len(targets)
            or len(binding) != len(targets) or binding[index] != item['target_id']
            or targets[index] != {'session': item['session'], 'cursor': item['wb1_cursor']}):
        return None
    return source


def waiting_for_batch(item, invocation):
    if (item['status'] != 'active' or item['monitor_scan'].get('purpose') != 'inbound'
            or not invocation or invocation['state'] not in ('queued', 'claimed', 'running')
            or datetime.now(timezone.utc) >= invocation['deadline_at']):
        return False
    source = _bound_request(item, invocation)
    return source is not None and 'wait_for_change_ms' not in source


def read_batch(item, invocation):
    from src.local_tools import repository
    from .proxy_api import _err, _monitor_read_response

    invocation_id = item['monitor_invocation_id']

    def error(code='WECOM_MONITOR_READ_LOST'):
        return None, _err(409, '批量监控未确认当前会话的读取范围，保留原游标', code), None

    source = _bound_request(item, invocation)
    if source is None:
        return error()
    if invocation['state'] not in repository.TERMINAL_STATES:
        if datetime.now(timezone.utc) >= invocation['deadline_at']:
            repository.request_cancel(invocation_id, item['tenant_id'])
        return None, None, str(invocation_id)
    if invocation['state'] in ('unknown', 'expired', 'cancelled'):
        return error()
    result = DeviceCall(READ_MANY)._map_terminal(invocation)
    data, call_error = _monitor_read_response(result, for_monitor=True)
    if call_error:
        return data, call_error, None
    if data.get('self_user_id') != item['wecom_account_id']:
        return error('IDENTITY_UNCONFIRMED')
    by_index = result_entries(invocation['arguments_json'], data)
    if by_index is None:
        return error('PROXY_READ_INVALID')
    if 'wait_for_change_ms' in source:
        status = data['monitor_batch'].get('change_status')
        if by_index or status not in ('timeout', 'changed') or len(source['targets']) != 1:
            return error('PROXY_READ_INVALID')
        return {'change_status': status, 'change_token': source['change_token']}, None, None
    generation = data.get('source_generation')
    if generation != item['source_generation']:
        return error('CURSOR_STALE')
    entry = by_index.get(item['monitor_scan']['batch_index'], {'status': 'deferred'})
    if entry.get('status') == 'deferred':
        return {'batch_deferred': True}, None, None
    if entry.get('status') == 'failed':
        return {'batch_retry_single': True}, None, None
    if entry.get('status') != 'ok':
        return error('PROXY_READ_INVALID')
    messages = entry.get('messages', [])
    next_cursor = entry.get('next_cursor')
    if (not isinstance(messages, list) or len(messages) > 50 or
            any(not isinstance(msg, dict) or type(msg.get('msg_id')) is not int or msg['msg_id'] <= 0
                or msg.get('baseline') is True for msg in messages)
            or len({msg['msg_id'] for msg in messages}) != len(messages)
            or (next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor.startswith('wb1.')
                                            or len(next_cursor) > 16384))
            or (messages and (not next_cursor or next_cursor == item['wb1_cursor']))):
        return error('PROXY_READ_INVALID')
    token = data['monitor_batch'].get('change_token')
    matches = data['monitor_batch'].get('priority_matches')
    offered = set(source.get('priority_candidates', ()))
    hints = tuple(key for key in matches if isinstance(key, str) and key in offered) if (
        offered and isinstance(matches, list) and len(matches) <= 50) else ()
    return {'self_user_id': data['self_user_id'], 'source_generation': generation,
            'priority_matches': hints,
            'change_token': token if isinstance(token, str) and re.fullmatch('[0-9a-f]{64}', token) else None,
            'cursor': next_cursor or item['wb1_cursor'], 'has_more': entry.get('has_more') is True,
            'sessions': [{'session': item['session'], 'messages': messages, 'recent_context': entry.get('recent_context')}]}, None, None
