"""P27 uses the issued device invocation and the existing per-target answer checkpoint."""
import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import AsyncMock, Mock

import pytest
from psycopg2.errors import LockNotAvailable
from psycopg2.extras import RealDictCursor

from src.config.settings import WecomProxyPilotGroup, settings
from src.core.redis_client import redis_client
from src.db import database
from src.db.database import get_db_connection
from src.local_tools import api as runtime
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, sync_plugin_manifests
from src.wecom_conversation import proxy_batch_read, proxy_dispatcher, proxy_monitor, proxy_tasks
from src.wecom_conversation.operations import READ_MANY
from tests.fixtures.runtime_plugin_registry import signed_registry

from .test_proxy_tasks_service import USER, _baseline, _locator, _register
from .test_proxy_monitor_wake import _SPAWN_RESULT_CALLBACK, _submit_receipt
from .test_scheduled_delivery import _claim_parallel_monitor, _execute, _result, scheduled  # noqa: F401


def _enable_signed_batch(group, auth, monkeypatch, tmp_path, tool=None, *, wait=False, priority=False):
    name = 'wecom_read_sessions'
    sign = signed_registry(tmp_path, 'wecom')
    properties = {'version': {'const': 1}}
    if wait:
        properties.update(wait_for_change_ms={'type': 'integer', 'minimum': 1, 'maximum': 55000},
                          change_token={'type': 'string'})
    if priority:
        properties['priority_candidates'] = {'type': 'array', 'maxItems': 500, 'items': {'type': 'string'}}
    manifest = sign(tool or {'name': name, 'description': 'Monitor', 'annotations': {'readOnlyHint': True},
        'inputSchema': {'type': 'object', 'properties': {'monitor_batch': {'type': 'object',
            'properties': properties}}}}, operations={name: {'role': READ_MANY, 'version': 1}})
    trust = str(tmp_path / 'trust-roots.json')
    capabilities, missing = sync_plugin_manifests(trust, group[1], {
        'providers': ['wecom'], 'capabilities': ['tool_declarations_v1'], 'declared_tools': {'wecom': [name]},
        'parallel_tools': {'wecom': [name]}, MANIFEST_DIGESTS: {'wecom': manifest['envelope']['manifest_digest']},
    }, None, {'wecom': manifest})
    assert not missing
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', trust)
    monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', [WecomProxyPilotGroup(
        tenant_id=group[0], device_id=group[1], account=group[2])])
    auth['capabilities_json'] = capabilities
    _execute('UPDATE local_tool_devices SET capabilities_json=%s::jsonb WHERE id=%s', (json.dumps(capabilities), group[1]))


def _start(group, baselines):
    tenant, device, account = group
    for locator in baselines:
        _register(tenant, locator, device=device)
    task = proxy_tasks.create_task(tenant, USER, device_id=device, account=account, self_user_id=account,
        title='batch monitor', agent_id='agent-a', instruction='reply', sessions=list(baselines))
    proxy_tasks.complete_start(tenant, USER, task['id'], device_id=device, self_user_id=account, baselines=baselines)
    return task['id']


@pytest.mark.asyncio
async def test_early_target_settlement_and_stopping_a_sibling_keep_source_positions(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    left, right = (_locator(n) for n in (3, 4))
    old = _baseline()
    first = _start(group, {left: old})
    second = _start(group, {right: old})
    assert await proxy_monitor.run_tick(group) is False
    assert proxy_tasks.request_stop(group[0], USER, second)['stop_settled']
    invocation = await _claim_parallel_monitor(auth)
    targets = invocation['arguments']['monitor_batch']['targets']
    assert {target['session'] for target in targets} == {left, right}
    assert {target['cursor'] for target in targets} == {old['cursor']}
    results = [{'index': index, 'status': 'ok', 'next_cursor': f'wb1.new-{index}', 'has_more': True,
                'messages': [{'msg_id': 101 + index, 'side': 'peer', 'text': 'reply'}]}
               for index in range(len(targets))]
    await _result(auth, invocation, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'],
        'monitor_batch': {'version': 1, 'targets': results}})
    assert await proxy_monitor.run_tick(group) is True
    assert await proxy_monitor.run_tick(group) is False
    row, = _execute('''SELECT task_id,input_snapshot FROM bs_wecom_proxy_batches
                          WHERE tenant_id=%s AND task_id=ANY(%s)''', (group[0], [first, second]))
    assert row['task_id'] == first
    index = next(index for index, target in enumerate(targets) if target['session'] == left)
    assert row['input_snapshot']['read_range'] == {'start_cursor': old['cursor'], 'end_cursor': f'wb1.new-{index}'}
    state = _execute('SELECT processed_position,wb1_cursor FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s '
                     'AND task_id=ANY(%s)', (group[0], [first, second]))
    assert [(item['processed_position'], item['wb1_cursor']) for item in state] == [(100, old['cursor'])] * 2


@pytest.mark.asyncio
async def test_permission_rejection_detaches_only_the_rejected_tasks_subscribers(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    trigger, affected, healthy, staged, already_started = (_locator(n) for n in (3, 4, 5, 6, 7))
    tenant = group[0]
    old = _baseline()
    rejected_task = _start(group, {trigger: old, affected: old, staged: old, already_started: old})
    healthy_task = _start(group, {healthy: old})
    retry_scan = {'purpose': 'inbound', 'retry_inbound': [{'msg_id': 101, 'side': 'peer', 'text': 'staged before pause'}],
                  'retry_at': datetime.now().timestamp() + 120, 'retry_reason': 'TIMEOUT'}
    active_scan = {'purpose': 'inbound', 'retry_inbound': retry_scan['retry_inbound']}
    for session, scan in ((staged, retry_scan), (already_started, active_scan)):
        _execute('UPDATE bs_wecom_proxy_task_sessions SET monitor_scan=%s::jsonb WHERE tenant_id=%s AND task_id=%s AND session=%s',
                 (json.dumps(scan), tenant, rejected_task, session))
    target, = _execute('SELECT web_session_id FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s AND session=%s',
                       (tenant, trigger))
    with get_db_connection() as conn:
        proxy_tasks.create_batch_in_tx(conn.cursor(), tenant, USER, task_id=rejected_task, session=trigger,
            batch_end_msg_id=101, input_snapshot=None, agent_id='agent-a', instruction_snapshot='reply',
            web_session_id=target['web_session_id'])
        conn.commit()
    assert await proxy_monitor.run_tick(group) is False
    running = await _claim_parallel_monitor(auth)
    assert running['arguments']['sessions'] == [already_started]
    monkeypatch.setattr(proxy_dispatcher, '_agent_allowed', AsyncMock(return_value=False))
    await proxy_dispatcher.run_tick(group)
    rejection, = _execute('SELECT status,cli_error FROM bs_wecom_proxy_batches WHERE task_id=%s AND tenant_id=%s',
                          (rejected_task, tenant))
    assert rejection == {'status': 'waiting', 'cli_error': 'submit_rejected:AGENT_NOT_ALLOWED'}
    detached, = _execute('''SELECT monitor_invocation_id,wb1_cursor FROM bs_wecom_proxy_task_sessions
                             WHERE task_id=%s AND tenant_id=%s AND session=%s''', (rejected_task, tenant, affected))
    assert detached == {'monitor_invocation_id': None, 'wb1_cursor': old['cursor']}
    remaining = _execute('''SELECT session,monitor_invocation_id,monitor_scan FROM bs_wecom_proxy_task_sessions
                           WHERE task_id=%s AND tenant_id=%s AND session=ANY(%s)''',
                         (rejected_task, tenant, [staged, already_started]))
    by_session = {row['session']: row for row in remaining}
    assert by_session[staged] == {'session': staged, 'monitor_invocation_id': None, 'monitor_scan': retry_scan}
    assert str(by_session[already_started]['monitor_invocation_id']) == running['invocation_id']
    assert by_session[already_started]['monitor_scan'] == active_scan

    invocation = await _claim_parallel_monitor(auth)
    targets = invocation['arguments']['monitor_batch']['targets']
    assert {target['session'] for target in targets} == {affected, healthy}
    await _result(auth, invocation, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'], 'monitor_batch': {'version': 1,
            'targets': [{'index': index, 'status': 'ok', 'next_cursor': f'wb1.page-{index}',
                         'messages': [{'msg_id': 102 + index, 'side': 'peer', 'text': 'queued before rejection'}]}
                        for index in range(len(targets))]}})
    assert await proxy_monitor.run_tick(group) is True
    rows = _execute('SELECT session FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=ANY(%s) ORDER BY id',
                    (tenant, [rejected_task, healthy_task]))
    assert [row['session'] for row in rows] == [trigger, healthy]


@pytest.mark.asyncio
@pytest.mark.parametrize('concurrent', [False, True])
async def test_reset_cancels_a_queued_read_only_after_its_last_subscriber(scheduled, monkeypatch, tmp_path, concurrent):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    left, right = (_locator(n) for n in (3, 4))
    old = _baseline()
    if concurrent:
        _start(group, {left: old})
        _start(group, {right: old})
    else:
        _start(group, {left: old, right: old})
    assert await proxy_monitor.run_tick(group) is False
    targets = proxy_monitor._load_work_items(group)
    first, second = targets
    invocation = first['monitor_invocation_id']
    assert invocation and invocation == second['monitor_invocation_id']
    if concurrent:
        assert await asyncio.gather(*(asyncio.to_thread(proxy_monitor._record_monitor_scan, item, None)
                                      for item in targets)) == [True, True]
    else:
        assert proxy_monitor._record_monitor_scan(first, None)
        row, = _execute('SELECT state FROM local_tool_invocations WHERE tenant_id=%s AND id=%s', (group[0], invocation))
        assert row['state'] == 'queued'
        assert proxy_monitor._record_monitor_scan(second, None)
    row, = _execute('SELECT state,effect FROM local_tool_invocations WHERE tenant_id=%s AND id=%s', (group[0], invocation))
    assert row == {'state': 'cancelled', 'effect': 'none'}


@pytest.mark.asyncio
async def test_regular_poll_reads_after_empty_result_recorded_slightly_later_than_tick_start(
        scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    locator = _locator(3)
    old = _baseline()
    task_id = _start(group, {locator: old})
    assert await proxy_monitor.run_tick(group) is False
    invocation = await _claim_parallel_monitor(auth)
    await _result(auth, invocation, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'],
        'monitor_batch': {'version': 1, 'change_token': 'a' * 64, 'targets': [{'index': 0, 'status': 'ok'}]}})
    assert await proxy_monitor.run_tick(group) is False
    target, = _execute('SELECT last_checked_at FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s AND task_id=%s',
                       (group[0], task_id))

    class NextRegularTick(datetime):
        @classmethod
        def now(cls, tz=None):
            return target['last_checked_at'] + timedelta(seconds=9.95)

    monkeypatch.setattr(proxy_monitor, 'datetime', NextRegularTick)
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is False
    outstanding, = _execute('''SELECT monitor_invocation_id FROM bs_wecom_proxy_task_sessions
                                WHERE tenant_id=%s AND task_id=%s''', (group[0], task_id))
    assert outstanding['monitor_invocation_id'] is None
    # The preceding poll saved the empty receipt 50 ms after its start. The
    # next 10-second scheduler tick still has to read this healthy session.
    assert await proxy_monitor.run_tick(group) is False
    fresh = await _claim_parallel_monitor(auth)
    assert fresh['invocation_id'] != invocation['invocation_id']
    assert set(fresh['arguments']['monitor_batch']) == {'version', 'targets'}
    assert fresh['arguments']['monitor_batch']['targets'] == [{'session': locator, 'cursor': old['cursor']}]


@pytest.mark.asyncio
async def test_300_empty_receipts_cost_one_position_update_per_call(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    sessions = {_locator(i): i for i in range(300)}
    for offset in range(0, 300, 50):
        _start(group, {_locator(i): _baseline(cursor=f'wb1.old-{i}') for i in range(offset, offset + 50)})
    assert await proxy_monitor.run_tick(group) is False

    queries = updates = 0
    work_rows, load_ms = [], []
    load = proxy_monitor._load_work_items
    borrow = Mock(wraps=database.get_pooled_connection)
    execute = RealDictCursor.execute

    def timed_load(*args, **kwargs):
        start = perf_counter()
        rows = load(*args, **kwargs)
        load_ms.append(round((perf_counter() - start) * 1000, 2))
        return rows

    def counted(cursor, sql, *args, **kwargs):
        nonlocal queries, updates
        queries += 1
        if 'UPDATE bs_wecom_proxy_task_sessions' in sql and 'idle_read_count' in sql:
            updates += 1
        result = execute(cursor, sql, *args, **kwargs)
        if cursor.description and {'target_id', 'task_revision', 'wb1_cursor'} <= {c.name for c in cursor.description}:
            work_rows.append(cursor.rowcount)
        return result

    expected, elapsed = {}, []
    for slots in (4, 2):
        for slot in range(slots):
            call = await _claim_parallel_monitor(auth)
            targets = call['arguments']['monitor_batch']['targets']
            assert len(targets) == 50
            batch = {'version': 1, 'targets': []}
            if slot % 2:
                batch['change_token'] = 'a' * 64
            for index, target in enumerate(targets):
                session = target['session']
                assert session not in expected and target['cursor'] == f'wb1.old-{sessions[session]}'
                cursor = f'wb1.new-{sessions[session]}'
                batch['targets'].append({'index': index, 'status': 'ok', 'next_cursor': cursor})
                expected[session] = (cursor, batch.get('change_token'))
            await _result(auth, call, success=True, effect='none', data={
                'self_user_id': group[2], 'source_generation': _baseline()['generation'], 'monitor_batch': batch})
        with monkeypatch.context() as spy:
            spy.setattr(database, 'get_pooled_connection', borrow)
            spy.setattr(RealDictCursor, 'execute', counted)
            spy.setattr(proxy_monitor, '_load_work_items', timed_load)
            start = perf_counter()
            assert await proxy_monitor.run_tick(group, receipt_wake=True) is False
            elapsed.append(round((perf_counter() - start) * 1000, 1))

    rows = proxy_monitor._load_work_items(group)
    assert len(rows) == len(expected) == 300
    assert {row['session']: (row['wb1_cursor'], (row['monitor_scan'] or {}).get('change_token'))
            for row in rows} == expected
    assert all(row['last_checked_at'] and row['idle_read_count'] == 1 and row['processed_position'] == 100
               and not row['monitor_invocation_id'] for row in rows)
    print(f'P41 receipt_ms={elapsed} sql={queries} pool_checkouts={borrow.call_count} position_updates={updates}')
    print(f'P45 work_rows={work_rows} load_ms={load_ms}')
    assert updates == 6
    # A receipt must not deserialize unchanged work for the other chats a second time.
    assert work_rows == [300, 200, 300, 100]


@pytest.mark.asyncio
async def test_receipt_refreshes_other_chat_cursors_and_drops_stale_candidates(scheduled, monkeypatch, tmp_path):
    from src.local_tools import repository

    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    reading, answered, fresh, replaced, stopped, revised, removed = [_locator(i) for i in range(7)]
    old = _baseline()
    _start(group, {name: old for name in (reading, answered, fresh, replaced, removed)})
    stop_task = _start(group, {stopped: old})
    edit_task = _start(group, {revised: old})
    assert proxy_batch_read.start_batch(proxy_monitor._load_work_items(group)[:1]) == set()
    call = await _claim_parallel_monitor(auth)
    await _result(auth, call, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'],
        'monitor_batch': {'version': 1, 'targets': [{'index': 0, 'status': 'ok'}]}})
    get_invocation = repository.get_invocation

    def concurrent_commit(invocation_id, tenant):
        receipt = get_invocation(invocation_id, tenant)
        # These changes commit after the first group snapshot. A cursor-only
        # write need not update updated_at.
        _execute("UPDATE bs_wecom_proxy_task_sessions SET wb1_cursor='wb1.answered' "
                 "WHERE tenant_id=%s AND session=%s", (tenant, answered))
        _execute("UPDATE bs_wecom_proxy_task_sessions SET source_generation='gen-2' "
                 "WHERE tenant_id=%s AND session=%s", (tenant, replaced))
        _execute("DELETE FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s AND session=%s", (tenant, removed))
        _execute("UPDATE bs_wecom_proxy_tasks SET revision=revision+1 WHERE tenant_id=%s AND id=%s", (tenant, edit_task))
        assert proxy_tasks.request_stop(tenant, USER, stop_task)['stop_settled']
        return receipt

    monkeypatch.setattr(repository, 'get_invocation', concurrent_commit)
    assert not await proxy_monitor.run_tick(group, receipt_wake=True)
    refill = await _claim_parallel_monitor(auth)
    assert refill['arguments']['monitor_batch']['targets'] == [
        {'session': answered, 'cursor': 'wb1.answered'}, {'session': fresh, 'cursor': old['cursor']}]


@pytest.mark.asyncio
async def test_300_sessions_only_recheck_purpose_for_returned_batch_targets(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    old = _baseline()
    locators = [_locator(i) for i in range(300)]
    for offset in range(0, 300, 50):
        _start(group, {session: old for session in locators[offset:offset + 50]})

    def targets(invocation):
        return invocation['arguments']['monitor_batch']['targets']

    async def complete(invocation, *, active=False):
        rows = [{'index': index, 'status': 'ok'} for index in range(50)]
        if active:
            rows[0].update(next_cursor='wb1.new', messages=[{'msg_id': 101, 'side': 'peer', 'text': 'question'}])
        await _result(auth, invocation, success=True, effect='none', data={
            'self_user_id': group[2], 'source_generation': old['generation'],
            'monitor_batch': {'version': 1, 'targets': rows}})

    assert await proxy_monitor.run_tick(group) is False
    issued = [await _claim_parallel_monitor(auth) for _ in range(4)]
    assert {row['session'] for call in issued for row in targets(call)} == set(locators[:200])
    checks = []
    original = proxy_monitor._read_purpose

    def counted(item):
        checks.append(item['session'])
        return original(item)

    monkeypatch.setattr(proxy_monitor, '_read_purpose', counted)
    before = proxy_monitor._load_work_items(group)
    elapsed = []
    sql = 0
    execute = RealDictCursor.execute

    def count_sql(cursor, query, *args, **kwargs):
        nonlocal sql
        sql += 1
        return execute(cursor, query, *args, **kwargs)

    with monkeypatch.context() as spy:
        attempts = Mock(wraps=proxy_batch_read.start_batch)
        locks = Mock(wraps=proxy_batch_read._lock_positions)
        spy.setattr(proxy_batch_read, 'start_batch', attempts)
        spy.setattr(proxy_batch_read, '_lock_positions', locks)
        spy.setattr(RealDictCursor, 'execute', count_sql)
        for _ in range(3):
            start = perf_counter()
            assert await proxy_monitor.run_tick(group) is False
            elapsed.append(round((perf_counter() - start) * 1000, 1))
    print(f'P44 waiting_ms={elapsed} sql={sql} attempts={attempts.call_count} position_locks={locks.call_count}')
    # All slots are occupied. Do not lock another 100 chats or retry every chunk.
    assert attempts.call_count <= len(elapsed)
    locks.assert_not_called()
    assert proxy_monitor._load_work_items(group) == before
    waiting_checks = len(checks)
    checks.clear()

    await complete(issued[0], active=True)
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is True
    issued.append(await _claim_parallel_monitor(auth))
    partial_checks = len(checks)
    await complete(issued[1])
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is False
    issued.append(await _claim_parallel_monitor(auth))
    assert sorted(row['session'] for call in issued for row in targets(call)) == sorted(locators)
    assert {row['cursor'] for call in issued for row in targets(call)} == {old['cursor']}
    for call in issued[2:]:
        await complete(call, active=call is issued[-1])
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is True
    batches = _execute('SELECT session FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    assert sorted(row['session'] for row in batches) == sorted(targets(call)[0]['session'] for call in (issued[0], issued[-1]))
    rows = proxy_monitor._load_work_items(group)
    assert not any(row['monitor_invocation_id'] for row in rows)
    active = {row['session'] for row in batches}
    assert all(row['wb1_cursor'] == old['cursor'] and row['idle_read_count'] == int(row['session'] not in active)
               for row in rows)
    print(f'P39 waiting_ms={elapsed} waiting_checks={waiting_checks} partial_checks={partial_checks} total_return_checks={len(checks)}')
    assert waiting_checks == 0
    assert partial_checks == 1
    assert sorted(checks) == sorted(row['session'] for row in batches)


@pytest.mark.asyncio
async def test_full_monitor_rechecks_capacity_and_conflicts_on_the_next_admission(
        scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    _start(group, {_locator(i): _baseline() for i in range(6)})
    items = proxy_monitor._load_work_items(group)
    assert proxy_batch_read.start_batch(items[:1]) == set()
    running = await _claim_parallel_monitor(auth)
    for item in items[1:4]:
        assert proxy_batch_read.start_batch([item]) == set()
    # Another worker has claimed the first chat since this candidate snapshot.
    chunk = [items[0], items[4]]
    assert proxy_batch_read.start_batch(chunk) is None
    queued = proxy_monitor._load_work_items(group)[3]['monitor_invocation_id']
    _execute("UPDATE local_tool_invocations SET deadline_at=clock_timestamp() "
             "WHERE tenant_id=%s AND id=%s AND state='queued'", (group[0], queued))
    # An expired queued call no longer occupies a slot. The rejected chat's
    # conflict must not block the other admitted chat.
    assert proxy_batch_read.start_batch(chunk) == {items[0]['target_id']}
    assert proxy_monitor._load_work_items(group)[4]['monitor_invocation_id']
    assert proxy_batch_read.start_batch(items[5:]) is None
    await _result(auth, running, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': _baseline()['generation'],
        'monitor_batch': {'version': 1, 'targets': [{'index': 0, 'status': 'ok'}]}})
    # The device slot is free even before the next monitor tick consumes the result.
    assert proxy_batch_read.start_batch(items[5:]) == set()
    assert proxy_monitor._load_work_items(group)[5]['monitor_invocation_id']


@pytest.mark.asyncio
async def test_empty_receipt_rechecks_position_occupancy_and_pending_work_after_snapshot(
        scheduled, monkeypatch, tmp_path):
    from src.local_tools import repository
    from .test_proxy_dispatcher import _make_batch

    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    old = _baseline()
    busy, replaced, pending, left, right, stopped = [_locator(i) for i in range(6)]
    task = _start(group, {name: old for name in (busy, replaced, pending, left, right)})
    sibling = _start(group, {stopped: old})
    assert await proxy_monitor.run_tick(group) is False
    call = await _claim_parallel_monitor(auth)
    targets = call['arguments']['monitor_batch']['targets']
    assert len(targets) == 6
    await _result(auth, call, success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'], 'monitor_batch': {'version': 1,
            'targets': [{'index': i, 'status': 'ok', 'next_cursor': 'wb1.new'} for i in range(6)]}})

    get_invocation = repository.get_invocation

    def race(invocation_id, tenant):
        # Commit other work after the monitor loaded its snapshot, before acceptance.
        result = get_invocation(invocation_id, tenant)
        assert str(invocation_id) == call['invocation_id']
        _make_batch(tenant, task, busy)
        assert proxy_tasks.request_stop(tenant, USER, sibling)['stop_settled']
        _execute('UPDATE bs_wecom_proxy_task_sessions SET wb1_cursor=%s WHERE tenant_id=%s AND session=%s',
                 ('wb1.replaced', tenant, replaced))
        _execute('UPDATE bs_wecom_proxy_task_sessions SET pending_inbound=%s::jsonb WHERE tenant_id=%s AND session=%s',
                 (json.dumps([{'msg_id': 101, 'side': 'peer', 'text': 'pending'}]), tenant, pending))
        return result

    monkeypatch.setattr(repository, 'get_invocation', race)
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is True
    rows = _execute('SELECT session,wb1_cursor,idle_read_count FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s',
                    (group[0],))
    assert {row['session']: (row['wb1_cursor'], row['idle_read_count']) for row in rows} == {
        busy: (old['cursor'], 0), replaced: ('wb1.replaced', 0), pending: (old['cursor'], 0),
        stopped: (old['cursor'], 0), left: ('wb1.new', 1), right: ('wb1.new', 1)}
    batches = _execute('SELECT session,batch_end_msg_id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    assert {row['session']: row['batch_end_msg_id'] for row in batches} == {busy: 100, pending: 101}


@pytest.mark.asyncio
async def test_busy_or_misbound_targets_detach_while_the_rest_of_a_running_batch_remains_cancellable(
        scheduled, monkeypatch, tmp_path):
    from .test_proxy_dispatcher import _make_batch

    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    busy, stale, sibling = [_locator(i) for i in range(3)]
    old = _baseline()
    task = _start(group, {name: old for name in (busy, stale, sibling)})
    await proxy_monitor.run_tick(group)
    call = await _claim_parallel_monitor(auth)
    _make_batch(group[0], task, busy)
    _execute('UPDATE bs_wecom_proxy_task_sessions SET wb1_cursor=%s WHERE tenant_id=%s AND session=%s',
             ('wb1.replaced', group[0], stale))
    assert await proxy_monitor.run_tick(group) is False
    rows = {row['session']: row for row in proxy_monitor._load_work_items(group)}
    assert rows[busy]['monitor_invocation_id'] is None and rows[busy]['wb1_cursor'] == old['cursor']
    assert rows[stale]['monitor_invocation_id'] is None and rows[stale]['wb1_cursor'] == 'wb1.replaced'
    assert str(rows[sibling]['monitor_invocation_id']) == call['invocation_id']
    key = (group[0], call['invocation_id'])
    _execute('UPDATE local_tool_invocations SET deadline_at=clock_timestamp() WHERE tenant_id=%s AND id=%s', key)
    assert await proxy_monitor.run_tick(group) is False
    assert _execute('SELECT state FROM local_tool_invocations WHERE tenant_id=%s AND id=%s', key) == [
        {'state': 'cancel_requested'}]


@pytest.mark.asyncio
async def test_empty_completion_refills_four_slots_without_repolling_the_same_fifty(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    old = _baseline()
    locators = [_locator(index) for index in range(1, 202)]
    for offset in range(0, len(locators), 50):
        _start(group, {locator: old for locator in locators[offset:offset + 50]})

    assert await proxy_monitor.run_tick(group) is False
    active = [await _claim_parallel_monitor(auth) for _ in range(4)]
    issued = {target['session'] for item in active for target in item['arguments']['monitor_batch']['targets']}
    assert issued == set(locators[:200])
    hints = []
    monkeypatch.setattr(settings.redis, 'enabled', True)
    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    monkeypatch.setattr(redis_client, 'publish', lambda channel, data: hints.append((channel, json.loads(data))))
    await _submit_receipt(auth, active[0], data={
        'self_user_id': group[2], 'source_generation': old['generation'], 'monitor_batch': {'version': 1,
            'targets': [{'index': index, 'status': 'ok'} for index in range(50)]}})
    assert hints == [(redis_client.make_key('wecom_proxy_batch_read_wake', str(settings.redis.db)), list(group))]
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is False
    refill = await _claim_parallel_monitor(auth)
    assert refill['arguments']['monitor_batch']['targets'] == [{'session': locators[200], 'cursor': old['cursor']}]
    await _result(auth, active[1], success=True, effect='none', data={
        'self_user_id': group[2], 'source_generation': old['generation'], 'monitor_batch': {'version': 1,
            'targets': [{'index': 0, 'status': 'ok', 'has_more': True, 'next_cursor': 'wb1.more',
                         'messages': [{'msg_id': 101, 'side': 'peer', 'text': 'answer now'}]},
                        *({'index': index, 'status': 'ok'} for index in range(1, 50))]}})
    assert await proxy_monitor.run_tick(group, receipt_wake=True) is True
    count, = _execute('SELECT COUNT(*) AS count FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    assert count['count'] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('slow_batch', [False, True])
async def test_recent_empty_batches_keep_each_proof_until_the_scheduled_sweep(
        scheduled, monkeypatch, tmp_path, slow_batch):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path, wait=True)
    sessions = [_locator(i) for i in range(101 if slow_batch else 51)]
    for offset in range(0, len(sessions), 50):
        _start(group, {name: _baseline() for name in sessions[offset:offset + 50]})
    await proxy_monitor.run_tick(group)
    for letter in 'ab':
        call = await _claim_parallel_monitor(auth)
        entries = [{'index': i, 'status': 'ok', 'next_cursor': f'wb1.{letter}'}
                   for i, _ in enumerate(call['arguments']['monitor_batch']['targets'])]
        await _result(auth, call, success=True, effect='none', data={
            'self_user_id': group[2], 'source_generation': _baseline()['generation'],
            'monitor_batch': {'version': 1, 'change_token': letter * 64, 'targets': entries}})
    pending = await _claim_parallel_monitor(auth) if slow_batch else None
    schedule = Mock(return_value=True)
    assert not await proxy_monitor.run_tick(group, receipt_wake=True, defer_idle=schedule)
    schedule.assert_called_once()
    assert 0 < schedule.call_args.args[0] <= 2
    rows = proxy_monitor._load_work_items(group)
    if pending:
        slow = pending['arguments']['monitor_batch']['targets'][0]['session']
        slow_row, = [row for row in rows if row['session'] == slow]
        assert str(slow_row['monitor_invocation_id']) == pending['invocation_id']
        rows = [row for row in rows if row['session'] != slow]
        assert len(rows) == 100
    assert all(not row['monitor_invocation_id'] and row['processed_position'] == 100
               and row['monitor_scan']['change_token'] == row['wb1_cursor'][-1] * 64 for row in rows)
    _execute("UPDATE bs_wecom_proxy_task_sessions SET last_checked_at=last_checked_at-interval '2 seconds' "
             "WHERE tenant_id=%s AND session=%s", (group[0], rows[0]['session']))
    assert not await proxy_monitor.run_tick(group, receipt_wake=True, defer_idle=schedule)
    schedule.assert_called_once()  # Later receipts cannot extend the oldest group's deadline.
    calls = [await _claim_parallel_monitor(auth) for _ in range(2)]
    assert {target['session']: target['cursor'] for call in calls
            for target in call['arguments']['monitor_batch']['targets']} == {
                row['session']: row['wb1_cursor'] for row in rows}
    if pending:
        assert slow_row == next(row for row in proxy_monitor._load_work_items(group) if row['session'] == slow)


def test_only_a_large_fresh_idle_group_can_defer_monitoring(monkeypatch):
    monkeypatch.setattr(proxy_batch_read, '_wake_idle', lambda rows: rows)
    now = datetime.now()
    idle = [{'last_checked_at': now - timedelta(seconds=1.5),
             'monitor_scan': {'change_token': 'a' * 64}} for _ in range(51)]
    schedule = Mock(return_value=True)

    def next_reads(items, changed=False):
        return proxy_batch_read.next_reads(items, now, changed=changed, waiting=False, defer_idle=schedule)

    ready = [{'monitor_scan': None}, {'monitor_scan': {'batch_deferred': True}}]
    assert next_reads(idle + ready) == (ready, 0)
    assert next_reads(idle, changed=True) == (idle, 0)
    assert next_reads(idle[:50])[1] > 0
    schedule.assert_not_called()
    assert next_reads(idle) == ([], 0)
    schedule.assert_called_once_with(.5)
    schedule.return_value = False
    assert next_reads(idle)[1] > 0
    schedule.side_effect = RuntimeError('scheduler unavailable')
    assert next_reads(idle)[1] > 0


def test_idle_hour_500_sessions_uses_at_least_90_percent_fewer_snapshot_requests(monkeypatch):
    # The real DB checkpoint and four-slot refills are covered below. Simulate
    # zero-cost receipts to compare one hour of scheduler decisions.
    monkeypatch.setattr(proxy_batch_read, '_wake_idle', lambda rows: rows)
    targets = [dict(session=_locator(index), wb1_cursor=_baseline()['cursor'], last_checked_at=None,
                    monitor_scan=None) for index in range(500)]
    start = datetime.now()
    before = after = 0
    deadline = start
    for seconds in range(0, 3600, 10):
        now = start + timedelta(seconds=seconds)
        before += len(list(proxy_batch_read.candidate_chunks(targets, 10)))
        reads, wait = proxy_batch_read.next_reads(targets, now, changed=False, waiting=now < deadline)
        if wait:
            assert len(reads) == 1
            deadline = now + timedelta(milliseconds=wait)
            continue
        after += len(list(proxy_batch_read.candidate_chunks(reads, 10)))
        for item in reads:
            item.update(last_checked_at=now, monitor_scan={'purpose': 'inbound', 'change_token': 'a' * 64})
    assert (before, after) == (3600, 300)


@pytest.mark.asyncio
async def test_new_target_and_backlog_progress_while_idle_waits_then_change_wakes_the_group(
        scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path, wait=True)
    old = _baseline()
    left, right = _locator(1), _locator(2)
    _start(group, {left: old})

    async def complete(invocation, **page):
        await _result(auth, invocation, success=True, effect='none', data={
            'self_user_id': group[2], 'source_generation': old['generation'],
            'monitor_batch': {'version': 1, 'change_token': 'a' * 64,
                              'targets': [{'index': 0, 'status': 'ok', **page}]}})
        await proxy_monitor.run_tick(group, receipt_wake=True)

    await proxy_monitor.run_tick(group)
    await complete(await _claim_parallel_monitor(auth))
    waiter = await _claim_parallel_monitor(auth)
    assert waiter['arguments']['monitor_batch']['change_token'] == 'a' * 64
    _start(group, {right: old})
    await proxy_monitor.run_tick(group)
    fresh = await _claim_parallel_monitor(auth)
    assert fresh['arguments']['monitor_batch']['targets'] == [{'session': right, 'cursor': old['cursor']}]
    await complete(fresh, has_more=True, next_cursor='wb1.more')
    backlog = await _claim_parallel_monitor(auth)
    assert backlog['arguments']['monitor_batch']['targets'] == [{'session': right, 'cursor': 'wb1.more'}]
    await complete(backlog)
    hints = []
    monkeypatch.setattr(settings.redis, 'enabled', True)
    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    monkeypatch.setattr(redis_client, 'publish', lambda channel, data: hints.append((channel, json.loads(data))))
    await _submit_receipt(auth, waiter, data={'self_user_id': group[2],
        'monitor_batch': {'version': 1, 'targets': [], 'change_status': 'changed'}})
    assert hints == [(redis_client.make_key('wecom_proxy_batch_read_wake', str(settings.redis.db)), list(group))]
    await proxy_monitor.run_tick(group, receipt_wake=True)
    wake = await _claim_parallel_monitor(auth)
    assert {row['session']: row['cursor'] for row in wake['arguments']['monitor_batch']['targets']} == {
        left: old['cursor'], right: 'wb1.more'}


@pytest.mark.asyncio
@pytest.mark.parametrize('priority', [False, True])
async def test_idle_500_sessions_use_one_wait_and_reread_every_original_cursor_on_change_or_timeout(
        scheduled, monkeypatch, tmp_path, priority):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path, wait=True, priority=priority)
    old = _baseline()
    locators = [_locator(index) for index in range(500)]
    fingerprints = [sha256(locator.encode()).hexdigest()[:16] for locator in locators]
    for offset in range(0, 500, 50):
        _start(group, {session: old for session in locators[offset:offset + 50]})

    async def settle_scan(token, *, changed=False):
        seen = []
        for turn, slots in enumerate((4, 4, 2), 1):
            for _ in range(slots):
                invocation = await _claim_parallel_monitor(auth)
                request = invocation['arguments']['monitor_batch']
                assert 'wait_for_change_ms' not in request
                assert len(json.dumps(invocation['arguments']).encode()) <= 65536
                if changed and turn == 1 and priority:
                    assert set(request['priority_candidates']) == set(fingerprints)
                else:
                    assert 'priority_candidates' not in request
                seen.extend(request['targets'])
                # Only a signed request may re-order the remaining pages.
                hints = {'priority_matches': [fingerprints[498]]} if changed and turn == 1 else {}
                await _result(auth, invocation, success=True, effect='none', data={
                    'self_user_id': group[2], 'source_generation': old['generation'],
                    'monitor_batch': {'version': 1, 'change_token': token, **hints, 'targets': [
                        {'index': index, 'status': 'ok'} for index in range(len(request['targets']))]}})
            await proxy_monitor.run_tick(group, receipt_wake=True)
        assert len(seen) == 500 and {row['session'] for row in seen} == set(locators)
        assert {row['cursor'] for row in seen} == {old['cursor']}
        if changed:
            turn = [row['session'] for row in seen].index(locators[498]) // 200 + 1
            assert turn == (2 if priority else 3)

    async def settle_wait(token, status):
        invocation = await _claim_parallel_monitor(auth)
        request = invocation['arguments']['monitor_batch']
        assert len(request['targets']) == 1 and request['change_token'] == token
        assert 0 < request['wait_for_change_ms'] <= 55000
        await _result(auth, invocation, success=True, effect='none', data={
            'self_user_id': group[2], 'monitor_batch': {'version': 1, 'targets': [], 'change_status': status}})

    await proxy_monitor.run_tick(group)
    await settle_scan('a' * 64)
    # Simulate twelve 10-second scheduler turns and lost pub/sub wakeups.
    for tick in range(1, 13):
        _execute("""UPDATE bs_wecom_proxy_task_sessions SET last_checked_at=clock_timestamp()-(%s*interval '10s')
                       WHERE tenant_id=%s""", (tick, group[0]))
        if tick in (5, 10, 12):
            await settle_wait('a' * 64, 'timeout')
        await proxy_monitor.run_tick(group)
        if tick < 12:
            assert _execute("""SELECT COUNT(*) AS busy FROM bs_wecom_proxy_task_sessions
                                WHERE tenant_id=%s AND monitor_invocation_id IS NOT NULL""", (group[0],)) == [{'busy': 1}]
    await settle_scan('a' * 64)
    # Even an immediate signal must override the 10s empty-receipt cutoff on
    # every page. The wait itself may never create a reply or advance a cursor.
    # Fix the order of the previous checks independently of SQL completion order.
    _execute("""UPDATE bs_wecom_proxy_task_sessions s
                SET last_checked_at=now()-interval '1 second'+p.idx*interval '1 millisecond'
                FROM unnest(%s::text[]) WITH ORDINALITY AS p(locator,idx)
                WHERE s.tenant_id=%s AND s.session=p.locator""", (locators, group[0]))
    await settle_wait('a' * 64, 'changed')
    await proxy_monitor.run_tick(group, receipt_wake=True)
    await settle_scan('b' * 64, changed=True)
    assert not _execute('SELECT id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))


@pytest.mark.asyncio
async def test_priority_hints_never_evict_targets_when_the_frozen_request_would_be_too_large(
        scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path, wait=True, priority=True)
    old = _baseline(cursor='wb1.' + 'x' * 1100)
    _start(group, {_locator(index): old for index in range(50)})
    items = proxy_monitor._load_work_items(group)
    hints = [sha256(_locator(index).encode()).hexdigest()[:16] for index in range(500)]
    assert not proxy_batch_read.start_batch(items, priority_candidates=hints)
    request = (await _claim_parallel_monitor(auth))['arguments']
    assert len(request['monitor_batch']['targets']) == 50
    assert 'priority_candidates' not in request['monitor_batch']
    assert len(json.dumps(request).encode()) <= 65536
    request['monitor_batch']['priority_candidates'] = hints
    assert len(json.dumps(request).encode()) > 65536


@pytest.mark.asyncio
async def test_waiting_answers_do_not_consume_read_capacity(scheduled, monkeypatch, tmp_path):
    from .test_proxy_dispatcher import _make_batch, _peer

    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    locators = [_locator(index) for index in range(300)]
    for offset in range(0, 300, 50):
        chunk = locators[offset:offset + 50]
        task = _start(group, {session: _baseline() for session in chunk})
        if offset < 200:
            for session in chunk:
                _make_batch(group[0], task, session, end=101, messages=[_peer(101)])
    await proxy_monitor.run_tick(group)
    calls = [await _claim_parallel_monitor(auth) for _ in range(2)]
    assert {target['session'] for call in calls for target in call['arguments']['monitor_batch']['targets']} == set(locators[200:])


@pytest.mark.asyncio
@pytest.mark.parametrize('batched', [True, False])
async def test_read_admission_does_not_hold_task_locks_needed_by_concurrent_delivery(
        scheduled, monkeypatch, tmp_path, batched):
    from src.local_tools import repository

    group, auth = scheduled
    _enable_signed_batch(group, auth, monkeypatch, tmp_path)
    if not batched:
        monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', [])
    task = _start(group, {_locator(1): _baseline(), _locator(2): _baseline()})
    admission = repository.lock_operation_admission
    locked = []

    def on_admission(cursor, tenant_id):
        if not locked:
            # A prepared send that already owns the tenant fence must still be
            # able to lock the same task before the monitor acquires that fence.
            with get_db_connection() as other:
                try:
                    other.cursor().execute('SELECT id FROM bs_wecom_proxy_tasks WHERE id=%s FOR UPDATE NOWAIT', (task,))
                except LockNotAvailable as exc:
                    locked.append(exc.pgcode)
                else:
                    locked.append(None)
        return admission(cursor, tenant_id)

    monkeypatch.setattr(repository, 'lock_operation_admission', on_admission)
    await proxy_monitor.run_tick(group)
    assert locked == [None]
    assert await _claim_parallel_monitor(auth)


@pytest.mark.asyncio
async def test_real_cli_fifty_targets_through_signed_device_api(scheduled, monkeypatch, tmp_path):
    fixture = os.getenv('AID_WECOM_P27_REAL_FIXTURE')
    if not fixture:
        pytest.skip('Requires synthetic encrypted CLI fixture export')
    sample = json.loads(Path(fixture).read_text(encoding='utf8'))
    old_group, auth = scheduled
    group = (*old_group[:2], sample['data']['self_user_id'])
    _enable_signed_batch(group, auth, monkeypatch, tmp_path, sample['tool'])
    saved = sample['arguments']['monitor_batch']['targets']
    assert len(saved) == 50
    task = _start(group, {item['session']: _baseline(sample['baseline'], item['cursor'], sample['data']['source_generation'])
                          for item in saved})
    assert await proxy_monitor.run_tick(group) is False
    invocation = await _claim_parallel_monitor(auth)
    actual = invocation['arguments']
    assert {item['session']: item['cursor'] for item in actual['monitor_batch']['targets']} == {
        item['session']: item['cursor'] for item in saved}
    indices = {item['session']: index for index, item in enumerate(actual['monitor_batch']['targets'])}
    for item in sample['data']['monitor_batch']['targets']:
        item['index'] = indices[saved[item['index']]['session']]
    await _result(auth, invocation, success=True, effect='none', data=sample['data'])
    assert await proxy_monitor.run_tick(group) is True
    batches = _execute('SELECT batch_end_msg_id FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s', (group[0], task))
    assert sorted(row['batch_end_msg_id'] for row in batches) == sample['expected_ids']
