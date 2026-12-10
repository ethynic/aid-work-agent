"""Monitoring read recovery via the Runtime claim and result endpoints."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.db.database import get_db_connection
from src.local_tools import api as runtime, proxy_tool
from src.scheduler.manager import ScheduledTaskManager
from src.wecom_conversation import proxy_api, proxy_dispatcher, proxy_monitor, proxy_settlement, proxy_tasks
from tests.fixtures.runtime_plugin_registry import signed_registry

from .test_proxy_settlement import _end_json, _insert_runner, _insert_send
from .test_proxy_tasks_service import ACCOUNT, USER, _baseline, _create, _locator, _register
from .test_scheduled_delivery import (
    _claim_device, _claim_parallel_monitor, _execute, _parallel_read_result, _result,
    _start_parallel_monitor, _started, scheduled,
)


@pytest.fixture
def recovery_clock(monkeypatch):
    now = [10_000.0]
    monkeypatch.setattr(proxy_monitor, '_recovery_clock', lambda: now[0], raising=False)

    def advance(seconds):
        now[0] += seconds

    return advance


def _target(group, task):
    return proxy_tasks.get_task(group[0], USER, task['id'])['targets'][0]


def _batches(group, task):
    return _execute('SELECT * FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s ORDER BY id',
                    (group[0], task['id']))


async def _empty_claim(auth):
    return not (await runtime.runtime_claim(wait=0, parallel_only=True, device=auth)).get('invocation_id')


@pytest.mark.asyncio
@pytest.mark.parametrize('mode,proof', [
    ('parallel', 'valid'), ('parallel', 'empty'), ('parallel', 'truncated'),
    ('parallel', 'wrong_boundary'), ('parallel', 'old_plugin'), ('serial', 'valid'),
])
async def test_signed_monitor_recent_context_freezes_first_page_and_skips_extra_device_read(
        scheduled, monkeypatch, tmp_path, mode, proof):
    from src.config.settings import settings
    from src.local_tools.plugin_manifests import sync_plugin_manifests

    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    supports_context = proof != 'old_plugin'
    if supports_context:
        tool = 'wecom_read_sessions'
        manifest = signed_registry(tmp_path, provider='wecom')({
            'name': tool, 'description': 'Synthetic trusted monitor',
            'inputSchema': {'type': 'object', 'properties': {'include_recent_context': {'type': 'boolean'}}},
            'annotations': {'readOnlyHint': True},
        }, operations={tool: {'role': 'read_many', 'version': 1}})
        reported = {**auth['capabilities_json'], 'declared_tools': {'wecom': [tool]},
                    'plugin_manifest_digests': {'wecom': manifest['envelope']['manifest_digest']}}
        trust = str(tmp_path / 'trust-roots.json')
        capabilities, missing = sync_plugin_manifests(trust, group[1], reported, None, {'wecom': manifest})
        assert not missing
        monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', trust)
        auth['capabilities_json'] = capabilities
    if mode == 'serial':
        auth['capabilities_json'].pop('parallel_tools', None)
    _execute('UPDATE local_tool_devices SET capabilities_json=%s::jsonb WHERE id=%s',
             (json.dumps(auth['capabilities_json']), group[1]))

    async def serial_claim():
        async with asyncio.timeout(5):
            while not (invocation := await _claim_device(auth)):
                await asyncio.sleep(.01)
            await _started(auth, invocation)
            return invocation

    async def result(invocation, msg_id, cursor, has_more, recent):
        await _result(auth, invocation, success=True, code='OK', effect='none', data={
            'self_user_id': ACCOUNT, 'source_generation': _baseline()['generation'],
            'cursor': cursor, 'has_more': has_more, 'history_truncated': proof == 'truncated',
            'sessions': [{'session': locator, 'messages': [{'msg_id': msg_id, 'side': 'peer', 'text': 'inbound'}],
                          'recent_context': recent}],
        })

    first_recent = {'complete': True, 'before_msg_id': 100 if proof == 'wrong_boundary' else 101,
                    'messages': [] if proof == 'empty' else [{'msg_id': 90, 'side': 'peer', 'text': 'first prefix'}]}
    if mode == 'parallel':
        await proxy_monitor.run_tick(group)
        first = await _claim_parallel_monitor(auth)
        assert first['arguments'].get('include_recent_context', False) == supports_context
        await result(first, 101, 'wb1.p23first', True, first_recent)
        assert await proxy_monitor.run_tick(group) is False
        await proxy_monitor.run_tick(group)
        second = await _claim_parallel_monitor(auth)
        assert second['arguments']['cursor'] == 'wb1.p23first'
        assert 'include_recent_context' not in second['arguments']
        await result(second, 102, 'wb1.p23last', False, {'complete': True, 'before_msg_id': 102, 'messages': [
            {'msg_id': 99, 'side': 'peer', 'text': 'replacement prefix'}]})
        assert await proxy_monitor.run_tick(group) is True
    else:
        monitor = asyncio.create_task(proxy_monitor.run_tick(group))
        try:
            first = await serial_claim()
            assert first['arguments']['include_recent_context'] is True
            await result(first, 101, 'wb1.p23last', False, first_recent)
            assert await asyncio.wait_for(monitor, timeout=5) is True
        finally:
            if not monitor.done():
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)

    batch, = _batches(group, task)
    snapshot = batch['input_snapshot']
    assert [item['msg_id'] for item in snapshot['messages']] == ([101, 102] if mode == 'parallel' else [101])
    assert snapshot['read_range']['end_cursor'] == 'wb1.p23last'
    assert all(item['msg_id'] != 90 for item in snapshot['timeline'])
    reuse = proof in ('valid', 'empty')
    assert snapshot.get('recent_context') == (first_recent if reuse else None)
    fallback = AsyncMock(return_value=[{'msg_id': 92, 'side': 'peer', 'text': 'legacy fallback'}])
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', fallback)
    text = await proxy_dispatcher._resolve_submit_text(batch, auth)
    assert ('first prefix' in text) == (proof == 'valid')
    assert 'replacement prefix' not in text
    assert ('legacy fallback' in text) is not reuse
    assert fallback.await_count == (0 if reuse else 1)
    reloaded, = _batches(group, task)
    assert await proxy_dispatcher._resolve_submit_text(reloaded, auth) == text
    assert fallback.await_count == (0 if reuse else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('code,data', [
    ('WECOM_NOT_FOUND', {}), ('NOT_LOGGED_IN', {}), ('SNAPSHOT_UNSTABLE', {}),
    ('LOCALDB_UNAVAILABLE', {'reason': 'VERSION_PROBE_TIMEOUT'}),
])
async def test_read_failure_retries_saved_cursor_and_answers_backlog_once(scheduled, recovery_clock, code, data):
    group, auth = scheduled
    task = _start_parallel_monitor(scheduled, [_locator(3)])
    original = _target(group, task)
    assert await proxy_monitor.run_tick(group) is False  # 在途的读取还没有建批
    first = await _claim_parallel_monitor(auth)
    await _parallel_read_result(auth, first, 'wb1.partial', 101, has_more=True)
    assert await proxy_monitor.run_tick(group) is False  # 部分页尚未冻结最终读段
    await proxy_monitor.run_tick(group)
    second = await _claim_parallel_monitor(auth)
    assert second['arguments']['cursor'] == 'wb1.partial'
    await _result(auth, second, success=False, effect='none', code=code, data=data)
    assert await proxy_monitor.run_tick(group) is False
    after_failure = _target(group, task)
    for key in ('wb1_cursor', 'processed_position', 'latest_seen_msg_id', 'source_generation', 'web_session_id'):
        assert after_failure[key] == original[key]
    assert _batches(group, task) == []
    assert group in ScheduledTaskManager()._load_wecom_proxy_groups()
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)

    recovery_clock(30)
    await proxy_monitor.run_tick(group)
    recovered = await _claim_parallel_monitor(auth)
    assert recovered['arguments']['cursor'] == original['wb1_cursor']
    await _parallel_read_result(auth, recovered, 'wb1.recovered', 101, 103)
    assert await proxy_monitor.run_tick(group) is True  # 原游标补读后已成功建批
    batch, = _batches(group, task)
    assert batch['web_session_id'] == original['web_session_id']
    assert [row['msg_id'] for row in batch['input_snapshot']['messages']] == [101, 103]
    assert _target(group, task)['status'] == 'active'
    assert batch['input_snapshot']['read_range']['start_cursor'] == original['wb1_cursor']
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    assert [row['id'] for row in _batches(group, task)] == [batch['id']]
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, group[0], batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, group[0], batch['id'], 'succeeded')
        proxy_tasks.finish_answer_read_in_tx(cursor, batch)
        conn.commit()
    await proxy_monitor.run_tick(group)
    continued = await _claim_parallel_monitor(auth)
    assert continued['arguments']['cursor'] == 'wb1.recovered'
    await _parallel_read_result(auth, continued, 'wb1.recovered', 101, 103)
    await proxy_monitor.run_tick(group)
    assert [row['id'] for row in _batches(group, task)] == [batch['id']]


@pytest.mark.asyncio
async def test_device_account_outage_sends_one_probe_and_leaves_other_device_readable(
        scheduled, monkeypatch, recovery_clock):
    group, auth = scheduled
    locators = [_locator(number) for number in range(3, 3 + proxy_api.MONITOR_MAX_IN_FLIGHT)]
    _start_parallel_monitor(scheduled, locators)
    other_device = str(uuid4())
    other_group = (group[0], other_device, ACCOUNT)
    other_auth = {**auth, 'id': other_device}
    _execute('INSERT INTO local_tool_devices (id,tenant_id,user_id,token_hash) VALUES (%s,%s,%s,%s)',
             (other_device, group[0], USER, other_device))
    other_task = _start_parallel_monitor((other_group, other_auth), [_locator(99)])
    monkeypatch.setattr(proxy_api, '_task_device', AsyncMock(side_effect=lambda tenant, user, device, tools:
                                                           ({auth['id']: auth, other_device: other_auth}[device], None)))

    await proxy_monitor.run_tick(group)
    failed = [await _claim_parallel_monitor(auth) for _ in locators]
    for read in failed:
        await _result(auth, read, success=False, effect='none', code='WECOM_NOT_FOUND', data={})
    await proxy_monitor.run_tick(group)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    assert set(ScheduledTaskManager()._load_wecom_proxy_groups()) == {group, other_group}
    await proxy_monitor.run_tick(other_group)
    independent = await _claim_parallel_monitor(other_auth)
    await _parallel_read_result(other_auth, independent, 'wb1.other', 101)
    await proxy_monitor.run_tick(other_group)
    assert [row['batch_end_msg_id'] for row in _batches(other_group, other_task)] == [101]

    recovery_clock(30)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert await _empty_claim(auth)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    await _result(auth, probe, success=True, effect='none', data={
        'self_user_id': 'other-account', 'source_generation': 'gen-1', 'cursor': 'wb1.wrong-account',
        'sessions': [{'session': probe['arguments']['sessions'][0], 'messages': []}]})
    await proxy_monitor.run_tick(group)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)

    recovery_clock(60)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert await _empty_claim(auth)
    await _parallel_read_result(auth, probe, 'wb1.probe')
    await proxy_monitor.run_tick(group)
    reads = [await _claim_parallel_monitor(auth) for _ in range(len(locators) - 1)]
    assert {read['arguments']['sessions'][0] for read in reads} == set(locators) - set(probe['arguments']['sessions'])


@pytest.mark.asyncio
@pytest.mark.parametrize('reason,stopped', [('WECOM_NOT_FOUND', False), ('NOT_LOGGED_IN', True),
                                            ('SNAPSHOT_UNSTABLE', True)])
async def test_historical_target_retries_from_its_original_cursor(scheduled, monkeypatch, reason, stopped):
    group, auth = scheduled
    task = _start_parallel_monitor(scheduled, [_locator(3)])
    original = _target(group, task)
    _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason=%s WHERE id=%s",
             (reason, original['id']))
    if stopped:
        proxy_tasks.request_stop(group[0], USER, task['id'])
        assert group not in ScheduledTaskManager()._load_wecom_proxy_groups()
        monkeypatch.setattr(proxy_api, '_current_user_context', AsyncMock(return_value=(group[0], USER, {})))
        monkeypatch.setattr(proxy_api, '_agent_allowed', AsyncMock(return_value=True))
        response = await proxy_api.start_proxy_task(task['id'], object())
        assert response.status_code == 200, json.loads(response.body)
    assert group in ScheduledTaskManager()._load_wecom_proxy_groups()
    before_read = _target(group, task)
    assert before_read['processed_position'] == original['processed_position']
    assert before_read['wb1_cursor'] == original['wb1_cursor']
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    assert read['arguments']['cursor'] == original['wb1_cursor']
    await _parallel_read_result(auth, read, 'wb1.restored', 104)
    await proxy_monitor.run_tick(group)
    assert _target(group, task)['status'] == 'active'
    batch, = _batches(group, task)
    assert batch['batch_end_msg_id'] == 104
    assert batch['web_session_id'] == original['web_session_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('code,data', [
    ('LOCALDB_UNAVAILABLE', {}), ('LOCALDB_UNAVAILABLE', {'reason': 'OTHER_TIMEOUT'}),
    ('VERSION_UNSUPPORTED', {}), ('KEY_SCAN_FAILED', {}), ('CURSOR_UNSUPPORTED', {}),
    ('CONTENT_UNAVAILABLE', {}), ('TARGET_NOT_FOUND', {}), ('UNRECOGNIZED_READ_ERROR', {}),
])
async def test_read_failure_stays_scheduled_until_original_cursor_recovers(scheduled, recovery_clock, code, data):
    group, auth = scheduled
    task = _start_parallel_monitor(scheduled, [_locator(3)])
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    await _result(auth, read, success=False, effect='none', code=code, data=data)
    await proxy_monitor.run_tick(group)
    target = _target(group, task)
    assert target['status'] == 'halted' and target['halted_reason'] == code
    assert group in ScheduledTaskManager()._load_wecom_proxy_groups()
    delay = 600 if code == 'KEY_SCAN_FAILED' else 60
    recovery_clock(delay - 1)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    recovery_clock(1)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['cursor'] == target['wb1_cursor']
    await _parallel_read_result(auth, probe, 'wb1.healthy', 102)
    await proxy_monitor.run_tick(group)
    recovered = _target(group, task)
    assert recovered['status'] == 'active' and recovered['halted_reason'] is None
    assert [batch['batch_end_msg_id'] for batch in _batches(group, task)] == [102]


@pytest.mark.asyncio
async def test_key_scan_pause_wakes_after_runtime_heartbeat_changes(scheduled, recovery_clock, monkeypatch):
    group, auth = scheduled
    task = _start_parallel_monitor(scheduled, [_locator(3)])
    device = {**auth, 'runtime_version': '2.0.0'}
    monkeypatch.setattr(proxy_api, '_task_device', AsyncMock(return_value=(device, None)))
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    await _result(auth, read, success=False, effect='none', code='KEY_SCAN_FAILED', data={})
    await proxy_monitor.run_tick(group)
    assert _target(group, task)['halted_reason'] == 'KEY_SCAN_FAILED'
    recovery_clock(9)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    device['runtime_version'] = '2.0.1'
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['cursor'] == read['arguments']['cursor']
    await _parallel_read_result(auth, probe, 'wb1.after-upgrade', 101)
    await proxy_monitor.run_tick(group)
    assert _target(group, task)['status'] == 'active'
    assert [batch['batch_end_msg_id'] for batch in _batches(group, task)] == [101]


@pytest.mark.asyncio
async def test_short_fault_repeats_then_refreshes_reason_on_next_probe(scheduled, recovery_clock):
    group, auth = scheduled
    task = _start_parallel_monitor(scheduled, [_locator(3)])
    for index, code in enumerate(('WECOM_NOT_FOUND', 'WECOM_NOT_FOUND', 'NOT_LOGGED_IN')):
        await proxy_monitor.run_tick(group)
        read = await _claim_parallel_monitor(auth)
        await _result(auth, read, success=False, effect='none', code=code, data={})
        await proxy_monitor.run_tick(group)
        target = _target(group, task)
        assert target['status'] == ('active' if index == 0 else 'halted')
        assert target['halted_reason'] == (None if index == 0 else code)
        recovery_clock(30)


@pytest.mark.asyncio
async def test_owner_conflict_clears_retry_scan_without_rebaselining_saved_cursor(scheduled, recovery_clock):
    group, auth = scheduled
    tenant_id, _, account = group
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    original = _target(group, task)
    await proxy_monitor.run_tick(group)
    initial = await _claim_parallel_monitor(auth)
    await _result(auth, initial, success=False, effect='none', code='TIMEOUT', data={})
    await proxy_monitor.run_tick(group)
    paused, = _execute('SELECT monitor_scan FROM bs_wecom_proxy_task_sessions WHERE id=%s', (original['id'],))
    assert paused['monitor_scan']['purpose'] == 'inbound'
    assert _target(group, task)['halted_reason'] == 'TIMEOUT'

    # The halted task released the conversation. Another bound device can take
    # ownership while the original monitor is still waiting to retry.
    successor_device = str(uuid4())
    _execute('INSERT INTO local_tool_devices (id,tenant_id,user_id,token_hash) VALUES (%s,%s,%s,%s)',
             (successor_device, tenant_id, USER, successor_device))
    _register(tenant_id, locator, device=successor_device)
    successor = _create(tenant_id, [locator], device=successor_device)
    proxy_tasks.complete_start(tenant_id, USER, successor['id'], device_id=successor_device,
                               self_user_id=account, baselines={locator: _baseline(110, 'wb1.successor')})
    recovery_clock(60)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)
    cleared, = _execute('SELECT monitor_scan FROM bs_wecom_proxy_task_sessions WHERE id=%s', (original['id'],))
    assert cleared['monitor_scan'] is None
    blocked = _target(group, task)
    assert blocked['halted_reason'] == 'TIMEOUT'
    assert blocked['wb1_cursor'] == original['wb1_cursor']
    assert blocked['processed_position'] == original['processed_position']

    assert proxy_tasks.request_stop(tenant_id, USER, successor['id'])['status'] == 'stopped'
    await proxy_monitor.run_tick(group)
    recovered = await _claim_parallel_monitor(auth)
    assert recovered['arguments']['cursor'] == original['wb1_cursor']
    await _parallel_read_result(auth, recovered, 'wb1.recovered', 101, 110)
    await proxy_monitor.run_tick(group)
    batch, = _batches(group, task)
    assert [message['msg_id'] for message in batch['input_snapshot']['messages']] == [101, 110]
    assert _target(group, task)['processed_position'] == original['processed_position']


@pytest.mark.asyncio
@pytest.mark.parametrize('stopped_for_edit', [False, True])
async def test_probe_and_rebaseline_recover_same_target_via_api(scheduled, monkeypatch, stopped_for_edit):
    from types import SimpleNamespace

    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    initial = _target(group, task)
    monkeypatch.setattr(proxy_api, '_current_user_and_tenant', AsyncMock(return_value=(group[0], USER)))
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    await _result(auth, read, success=False, effect='none', code='CURSOR_STALE', data={})
    await proxy_monitor.run_tick(group)
    summary = proxy_tasks.list_tasks(group[0], USER)[0]['monitor_retry']
    assert summary['category'] == 'cursor_invalid' and summary['next_retry_at']
    assert proxy_tasks.get_task_detail(group[0], USER, task['id'])['targets'][0]['recovery_actions'] == [
        'probe', 'rebaseline']
    assert await _empty_claim(auth)

    probe_request = SimpleNamespace(body=AsyncMock(return_value=b'{"mode":"probe"}'))
    response = await proxy_api.recover_proxy_target(task['id'], initial['id'], probe_request)
    assert response.status_code == 200
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['cursor'] == initial['wb1_cursor']
    await _result(auth, probe, success=False, effect='none', code='CURSOR_STALE', data={})
    await proxy_monitor.run_tick(group)

    read_baseline = AsyncMock(return_value=({
        'self_user_id': ACCOUNT, 'source_generation': 'gen-new', 'cursor': 'wb1.fresh',
        'sessions': [{'session': locator, 'messages': [{'msg_id': 301}]}]}, None))
    monkeypatch.setattr(proxy_api, '_read_sessions_call', read_baseline)
    if stopped_for_edit:
        assert (await proxy_api.stop_proxy_task(task['id'], object())).status_code == 200
        edit = SimpleNamespace(json=AsyncMock(return_value={'title': '编辑后的任务'}))
        assert (await proxy_api.edit_proxy_task(task['id'], edit)).status_code == 200
        read_baseline.assert_not_awaited()
        unchanged = _target(group, task)
        assert unchanged['halted_reason'] == 'CURSOR_STALE'
        assert unchanged['wb1_cursor'] == initial['wb1_cursor']
        assert unchanged['processed_position'] == initial['processed_position']
        assert unchanged['recovery_actions'] == ['rebaseline']
    rebaseline_request = SimpleNamespace(body=AsyncMock(return_value=b'{"mode":"rebaseline"}'))
    response = await proxy_api.recover_proxy_target(task['id'], initial['id'], rebaseline_request)
    assert response.status_code == 200
    assert 'cursor' not in read_baseline.await_args.args[3]
    assert read_baseline.await_args.kwargs['monitor_account'] == ACCOUNT
    target = _target(group, task)
    assert target['id'] == initial['id'] and target['web_session_id'] == initial['web_session_id']
    assert target['status'] == 'active' and target['wb1_cursor'] == 'wb1.fresh'
    assert target['processed_position'] == 301 and target['source_generation'] == 'gen-new'
    assert _batches(group, task) == []


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_send_halt', [False, True])
async def test_rebaseline_keeps_failed_history_without_reusing_its_message_ids(
        scheduled, monkeypatch, legacy_send_halt):
    from types import SimpleNamespace

    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    original = _target(group, task)
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    await _parallel_read_result(auth, read, 'wb1.previous-source', 101)
    await proxy_monitor.run_tick(group)
    old, = _batches(group, task)
    runner_id = _insert_runner(group[0], original['web_session_id'], status='failed')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE bs_wecom_proxy_batches SET retry_count=1 WHERE id=%s', (old['id'],))
        proxy_tasks.transition_batch_in_tx(cursor, group[0], old['id'], 'running', runner_id=runner_id)
        conn.commit()
    proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(group[0], old['id']))
    failed = _batches(group, task)[0]
    assert failed['status'] == 'failed' and failed['cli_error'] == 'runner_failed_after_retry'
    if legacy_send_halt:
        with get_db_connection() as conn:
            assert proxy_tasks.mark_target_halted_in_tx(
                conn.cursor(), group[0], task['id'], locator, failed['cli_error'])
            conn.commit()

    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    await _result(auth, probe, success=False, effect='none', code='CURSOR_UNSUPPORTED', data={})
    await proxy_monitor.run_tick(group)
    halted = _target(group, task)
    assert halted['halted_reason'] == (failed['cli_error'] if legacy_send_halt else 'CURSOR_UNSUPPORTED')
    assert halted['monitor_retry']['reason'] == 'CURSOR_UNSUPPORTED'
    assert halted['recovery_actions'] == ['probe', 'rebaseline']
    assert proxy_tasks.list_tasks(group[0], USER)[0]['monitor_retry']['reason'] == 'CURSOR_UNSUPPORTED'

    monkeypatch.setattr(proxy_api, '_current_user_and_tenant', AsyncMock(return_value=(group[0], USER)))
    monkeypatch.setattr(proxy_api, '_read_sessions_call', AsyncMock(return_value=({
        'self_user_id': ACCOUNT, 'source_generation': 'gen-new', 'cursor': 'wb1.new-baseline',
        'sessions': [{'session': locator, 'messages': [{'msg_id': 90}]}]}, None)))
    request = SimpleNamespace(body=AsyncMock(return_value=b'{"mode":"rebaseline"}'))
    response = await proxy_api.recover_proxy_target(task['id'], original['id'], request)
    assert response.status_code == 200
    assert _target(group, task)['processed_position'] == 90

    await proxy_monitor.run_tick(group)
    idle = await _claim_parallel_monitor(auth)
    assert idle['arguments']['cursor'] == 'wb1.new-baseline'
    await _result(auth, idle, success=True, effect='none', data={
        'self_user_id': ACCOUNT, 'source_generation': 'gen-new', 'cursor': 'wb1.new-idle',
        'sessions': [{'session': locator, 'messages': []}]})
    await proxy_monitor.run_tick(group)
    assert _target(group, task)['wb1_cursor'] == 'wb1.new-idle'

    await proxy_monitor.run_tick(group)
    new_read = await _claim_parallel_monitor(auth)
    assert new_read['arguments']['cursor'] == 'wb1.new-idle'
    await _result(auth, new_read, success=True, effect='none', data={
        'self_user_id': ACCOUNT, 'source_generation': 'gen-new', 'cursor': 'wb1.new-message',
        'sessions': [{'session': locator, 'messages': [
            {'msg_id': 101, 'side': 'peer', 'kind': 'text', 'text': '新库中的消息'}]}]})
    await proxy_monitor.run_tick(group)
    prior, pending = _batches(group, task)
    assert prior == failed
    assert pending['status'] == 'pending' and pending['retry_count'] == 0
    assert pending['input_snapshot']['source_generation'] == 'gen-new'
    assert [entry['msg_id'] for entry in pending['input_snapshot']['messages']] == [101]


@pytest.mark.asyncio
async def test_rebaseline_does_not_displace_new_running_owner(scheduled, monkeypatch):
    from types import SimpleNamespace
    import json

    group, _auth = scheduled
    locator = _locator(3)
    original = _start_parallel_monitor(scheduled, [locator])
    target = _target(group, original)
    _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted',halted_reason='CURSOR_STALE' WHERE id=%s",
             (target['id'],))
    successor = _create(group[0], [locator], device=group[1])
    proxy_tasks.complete_start(group[0], USER, successor['id'], device_id=group[1], self_user_id=ACCOUNT,
                               baselines={locator: _baseline()})
    monkeypatch.setattr(proxy_api, '_current_user_and_tenant', AsyncMock(return_value=(group[0], USER)))
    baseline = AsyncMock()
    monkeypatch.setattr(proxy_api, '_baseline_read', baseline)
    request = SimpleNamespace(body=AsyncMock(return_value=b'{"mode":"rebaseline"}'))
    response = await proxy_api.recover_proxy_target(original['id'], target['id'], request)
    assert response.status_code == 409 and json.loads(response.body)['code'] == 'PROXY_SESSION_OWNED'
    baseline.assert_not_called()


@pytest.mark.asyncio
async def test_historical_recovery_rejects_wrong_account_and_halts_on_new_source(scheduled, recovery_clock):
    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    original = _target(group, task)
    _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason='WECOM_NOT_FOUND' WHERE id=%s",
             (original['id'],))

    for account, generation, error in [('different-account', 'gen-1', 'IDENTITY_UNCONFIRMED'),
                                       (ACCOUNT, 'different-generation', 'CURSOR_STALE')]:
        await proxy_monitor.run_tick(group)
        read = await _claim_parallel_monitor(auth)
        assert read['arguments']['cursor'] == original['wb1_cursor']
        await _result(auth, read, success=True, effect='none', data={
            'self_user_id': account, 'source_generation': generation, 'cursor': 'wb1.wrong-source',
            'sessions': [{'session': locator, 'messages': [{'msg_id': 200, 'side': 'peer'}]}]})
        await proxy_monitor.run_tick(group)
        target = _target(group, task)
        assert target['status'] == 'halted' and target['halted_reason'] == error
        assert target['wb1_cursor'] == original['wb1_cursor']
        assert target['processed_position'] == original['processed_position']
        assert _batches(group, task) == []
        recovery_clock(60)
    assert group in ScheduledTaskManager()._load_wecom_proxy_groups()


@pytest.mark.asyncio
async def test_account_pause_keeps_other_account_on_same_device_readable(scheduled):
    group, auth = scheduled
    _start_parallel_monitor(scheduled, [_locator(3)])
    other_account = 'acc-other'
    other_group = (*group[:2], other_account)
    other_locator = _locator(3, account=other_account)
    _register(group[0], other_locator, device=group[1])
    other_task = _create(group[0], [other_locator], account=other_account, device=group[1])
    proxy_tasks.complete_start(group[0], USER, other_task['id'], device_id=group[1],
                               self_user_id=other_account, baselines={other_locator: _baseline()})

    await proxy_monitor.run_tick(group)
    failed = await _claim_parallel_monitor(auth)
    await _result(auth, failed, success=False, effect='none', code='NOT_LOGGED_IN', data={})
    await proxy_monitor.run_tick(group)
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)

    await proxy_monitor.run_tick(other_group)
    independent = await _claim_parallel_monitor(auth)
    assert independent['arguments']['sessions'] == [other_locator]
    await _result(auth, independent, success=True, effect='none', data={
        'self_user_id': other_account, 'source_generation': 'gen-1', 'cursor': 'wb1.other-account',
        'sessions': [{'session': other_locator, 'messages': [{'msg_id': 101, 'side': 'peer'}]}]})
    await proxy_monitor.run_tick(other_group)
    assert [row['batch_end_msg_id'] for row in _batches(other_group, other_task)] == [101]


@pytest.mark.asyncio
async def test_account_probe_skips_running_answer_and_leaves_when_its_task_stops(scheduled, recovery_clock):
    group, auth = scheduled
    busy_locator, probe_locator = _locator(3), _locator(4)
    busy_task = _start_parallel_monitor(scheduled, [busy_locator])
    probe_task = _start_parallel_monitor(scheduled, [probe_locator])
    await proxy_monitor.run_tick(group)
    initial_reads = {}
    for _ in range(2):
        read = await _claim_parallel_monitor(auth)
        initial_reads[read['arguments']['sessions'][0]] = read
    await _parallel_read_result(auth, initial_reads[busy_locator], 'wb1.busy', 101)
    await _result(auth, initial_reads[probe_locator], success=False, effect='none', code='NOT_LOGGED_IN', data={})
    await proxy_monitor.run_tick(group)
    batch, = _batches(group, busy_task)
    with get_db_connection() as conn:
        proxy_tasks.transition_batch_in_tx(conn.cursor(), group[0], batch['id'], 'running')
        conn.commit()

    recovery_clock(30)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['sessions'] == [probe_locator]
    assert await _empty_claim(auth)
    original = _target(group, probe_task)
    proxy_tasks.request_stop(group[0], USER, probe_task['id'])
    await proxy_monitor.run_tick(group)
    assert await _empty_claim(auth)

    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, group[0], batch['id'], 'succeeded')
        proxy_tasks.finish_answer_read_in_tx(cursor, batch)
        conn.commit()
    await proxy_monitor.run_tick(group)
    next_probe = await _claim_parallel_monitor(auth)
    assert next_probe['arguments']['sessions'] == [busy_locator]
    assert next_probe['arguments']['cursor'] == 'wb1.busy'
    await _parallel_read_result(auth, probe, 'wb1.late', 999)
    await _parallel_read_result(auth, next_probe, 'wb1.continued', 102)
    await proxy_monitor.run_tick(group)
    assert _target(group, probe_task)['wb1_cursor'] == original['wb1_cursor']
    assert _batches(group, probe_task) == []
    assert [row['batch_end_msg_id'] for row in _batches(group, busy_task)] == [101, 102]


@pytest.mark.asyncio
async def test_snapshot_backoff_and_failed_send_observation_leave_other_chat_readable(scheduled, recovery_clock):
    group, auth = scheduled
    locator, other = _locator(3), _locator(4)
    task = _start_parallel_monitor(scheduled, [locator, other])
    original = _target(group, task)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        batch = proxy_tasks.create_batch_in_tx(
            cursor, group[0], USER, task_id=task['id'], session=locator, batch_end_msg_id=101,
            input_snapshot={'messages': [{'msg_id': 101, 'text': 'original'}]},
            agent_id=task['agent_id'], instruction_snapshot=task['instruction'],
            web_session_id=original['web_session_id'])
        proxy_tasks.transition_batch_in_tx(cursor, group[0], batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, group[0], batch['id'], 'reconcile_hold')
        conn.commit()
    frozen, = _batches(group, task)

    await proxy_monitor.run_tick(group)
    reads = {}
    for _ in range(2):
        read = await _claim_parallel_monitor(auth)
        reads[read['arguments']['sessions'][0]] = read
    await _result(auth, reads[locator], success=False, effect='none', code='SNAPSHOT_UNSTABLE', data={})
    await _parallel_read_result(auth, reads[other], 'wb1.healthy')
    await proxy_monitor.run_tick(group)
    await proxy_monitor.run_tick(group)
    other_read = await _claim_parallel_monitor(auth)
    assert other_read['arguments']['sessions'] == [other]
    await _parallel_read_result(auth, other_read, 'wb1.healthy-next', 102)
    assert await _empty_claim(auth)
    await proxy_monitor.run_tick(group)
    unchanged, other_batch = _batches(group, task)
    assert unchanged == frozen  # An unavailable observation cannot classify or replay the send.
    assert other_batch['session'] == other and other_batch['batch_end_msg_id'] == 102
    assert _target(group, task)['wb1_cursor'] == original['wb1_cursor']

    recovery_clock(30)
    await proxy_monitor.run_tick(group)
    observation = await _claim_parallel_monitor(auth)
    assert observation['arguments']['sessions'] == [locator]
    assert observation['arguments']['cursor'] == original['wb1_cursor']


@pytest.mark.asyncio
async def test_historical_recovery_cannot_take_session_from_new_active_owner(scheduled):
    group, auth = scheduled
    locator = _locator(3)
    historical = _start_parallel_monitor(scheduled, [locator])
    old = _target(group, historical)
    _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason='WECOM_NOT_FOUND' WHERE id=%s",
             (old['id'],))
    await proxy_monitor.run_tick(group)
    old_read = await _claim_parallel_monitor(auth)
    new_owner = _start_parallel_monitor(scheduled, [locator])
    await _parallel_read_result(auth, old_read, 'wb1.stale-owner', 101)
    await proxy_monitor.run_tick(group)
    new_read = await _claim_parallel_monitor(auth)
    await _parallel_read_result(auth, new_read, 'wb1.new-owner', 101, 102)
    await proxy_monitor.run_tick(group)

    assert _target(group, historical)['status'] == 'halted'
    assert _target(group, historical)['wb1_cursor'] == old['wb1_cursor']
    assert _batches(group, historical) == []
    assert _execute('SELECT monitor_invocation_id FROM bs_wecom_proxy_task_sessions WHERE id=%s',
                    (old['id'],))[0]['monitor_invocation_id'] is None
    batch, = _batches(group, new_owner)
    assert batch['batch_end_msg_id'] == 102


@pytest.mark.asyncio
async def test_historical_read_halt_keeps_confirmed_answer_from_being_replayed(scheduled):
    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    target = _target(group, task)
    await proxy_monitor.run_tick(group)
    inbound = await _claim_parallel_monitor(auth)
    await _parallel_read_result(auth, inbound, 'wb1.original-answer', 101)
    await proxy_monitor.run_tick(group)
    batch, = _batches(group, task)
    runner_id = _insert_runner(group[0], target['web_session_id'])
    with get_db_connection() as conn:
        proxy_tasks.transition_batch_in_tx(conn.cursor(), group[0], batch['id'], 'running', runner_id=runner_id)
        conn.commit()
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
    send = _insert_send(group[0], runner_id, state='unknown', effect='unknown', session=locator,
                        started=started, text='Reply to 101')
    _execute('UPDATE local_tool_invocations SET device_id=%s WHERE id=%s', (group[1], send))
    proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(group[0], batch['id']))
    assert _batches(group, task)[0]['status'] == 'reconcile_hold'
    # P18 persisted this halt when its send-observation read failed.
    _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason='WECOM_NOT_FOUND' WHERE id=%s",
             (target['id'],))

    await proxy_monitor.run_tick(group)
    observation = await _claim_parallel_monitor(auth)
    assert observation['arguments']['cursor'] == target['wb1_cursor']
    await _result(auth, observation, success=True, effect='none', data={
        'self_user_id': ACCOUNT, 'source_generation': 'gen-1', 'cursor': 'wb1.observation',
        'sessions': [{'session': locator, 'messages': [
            {'msg_id': 102, 'side': 'self', 'sender_id': ACCOUNT, 'parse_trusted': True,
             'kind': 'text', 'text': 'Reply to 101', 'send_time': int(started.timestamp()) + 1}]}]})
    await proxy_monitor.run_tick(group)
    assert _batches(group, task)[0]['status'] == 'succeeded'
    restored = _target(group, task)
    assert restored['status'] == 'active'
    assert restored['processed_position'] == 101
    assert restored['wb1_cursor'] == 'wb1.original-answer'

    await proxy_monitor.run_tick(group)
    following = await _claim_parallel_monitor(auth)
    assert following['arguments']['cursor'] == 'wb1.original-answer'
    await _parallel_read_result(auth, following, 'wb1.next', 101, 103)
    await proxy_monitor.run_tick(group)
    previous, current = _batches(group, task)
    assert previous['id'] == batch['id']
    assert [msg['msg_id'] for msg in current['input_snapshot']['messages']] == [103]


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['confirmed', 'no_reply', 'reconcile', 'different_source', 'later_segment'])
async def test_historical_recovery_keeps_gaps_below_a_new_owners_processed_messages(
        scheduled, monkeypatch, outcome):
    group, auth = scheduled
    tenant_id, device_id, account = group
    locator = _locator(3)
    original = _start_parallel_monitor(scheduled, [locator])
    original_target = _target(group, original)
    with get_db_connection() as conn:
        assert proxy_tasks.mark_target_halted_in_tx(conn.cursor(), tenant_id, original['id'],
                                                    locator, 'WECOM_NOT_FOUND')
        conn.commit()

    # Message 101 arrives after A stops reading and before B starts.
    # B's start marks 101 as history. Only 102 is actually handled by B.
    generation = 'gen-2' if outcome == 'different_source' else 'gen-1'
    successor = _create(tenant_id, [locator], device=device_id)
    proxy_tasks.complete_start(tenant_id, USER, successor['id'], device_id=device_id, self_user_id=account,
                               baselines={locator: _baseline(101, 'wb1.successor-base', generation)})
    await proxy_monitor.run_tick(group)
    successor_read = await _claim_parallel_monitor(auth)
    assert successor_read['arguments']['cursor'] == 'wb1.successor-base'
    await _result(auth, successor_read, success=True, effect='none', data={
        'self_user_id': account, 'source_generation': generation, 'cursor': 'wb1.successor-done',
        'sessions': [{'session': locator, 'messages': [{'msg_id': 102, 'side': 'peer'}]}]})
    await proxy_monitor.run_tick(group)
    handled, = _batches(group, successor)
    needs_reply = outcome != 'no_reply'
    runner = _insert_runner(tenant_id, handled['web_session_id'],
                            output=json.dumps(_end_json(handled, needs_reply=needs_reply)))
    with get_db_connection() as conn:
        proxy_tasks.transition_batch_in_tx(conn.cursor(), tenant_id, handled['id'], 'running', runner_id=runner)
        conn.commit()
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=1)
    if needs_reply:
        known = outcome != 'reconcile'
        send = _insert_send(tenant_id, runner, session=locator, text='Reply to 102', started=started,
                            state='succeeded' if known else 'unknown', effect='applied' if known else 'unknown')
        _execute('UPDATE local_tool_invocations SET device_id=%s WHERE id=%s', (device_id, send))
    proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(tenant_id, handled['id']))
    assert _batches(group, successor)[0]['status'] == ('reconcile_hold' if outcome == 'reconcile' else 'succeeded')
    assert proxy_tasks.request_stop(tenant_id, USER, successor['id'])['status'] == 'stopped'

    if outcome == 'reconcile':
        await proxy_monitor.run_tick(group)
        observation = await _claim_parallel_monitor(auth)
        assert observation['arguments']['cursor'] == original_target['wb1_cursor']
        await _result(auth, observation, success=True, effect='none', data={
            'self_user_id': account, 'source_generation': 'gen-1', 'cursor': 'wb1.observation',
            'sessions': [{'session': locator, 'messages': [
                {'msg_id': 103, 'side': 'self', 'sender_id': account, 'parse_trusted': True,
                 'kind': 'text', 'text': 'Reply to 102', 'send_time': int(started.timestamp()) + 1}]}]})
        await proxy_monitor.run_tick(group)
        assert _batches(group, successor)[0]['status'] == 'succeeded'
        assert _target(group, original)['processed_position'] == 100

    expected_cursor = original_target['wb1_cursor']
    messages = [101, 102, 104]
    expected = [101, 102, 104] if outcome == 'different_source' else [101, 104]
    if outcome == 'later_segment':
        monkeypatch.setattr(proxy_monitor, 'READ_MAX_PAGES', 1)
        await proxy_monitor.run_tick(group)
        first = await _claim_parallel_monitor(auth)
        assert first['arguments']['cursor'] == expected_cursor
        await _parallel_read_result(auth, first, 'wb1.first-segment', 101, has_more=True)
        await proxy_monitor.run_tick(group)
        first_batch, = _batches(group, original)
        assert first_batch['batch_end_msg_id'] == 101
        runner = _insert_runner(tenant_id, first_batch['web_session_id'],
                                output=json.dumps(_end_json(first_batch, needs_reply=False)))
        with get_db_connection() as conn:
            proxy_tasks.transition_batch_in_tx(conn.cursor(), tenant_id, first_batch['id'], 'running', runner_id=runner)
            conn.commit()
        proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(tenant_id, first_batch['id']))
        expected_cursor, messages, expected = 'wb1.first-segment', [102, 104], [104]

    await proxy_monitor.run_tick(group)
    recovered_read = await _claim_parallel_monitor(auth)
    assert recovered_read['arguments']['cursor'] == expected_cursor
    await _parallel_read_result(auth, recovered_read, 'wb1.original-recovers', *messages)
    await proxy_monitor.run_tick(group)
    recovered = _batches(group, original)[-1]
    assert [msg['msg_id'] for msg in recovered['input_snapshot']['messages']] == expected
    assert recovered['web_session_id'] == original_target['web_session_id']


@pytest.mark.asyncio
async def test_serial_runtime_retries_structured_timeout_and_refuses_different_source(
        scheduled, monkeypatch, recovery_clock):
    group, auth = scheduled
    locator = _locator(3)
    _register(group[0], locator, device=group[1])
    task = _create(group[0], [locator], device=group[1])
    proxy_tasks.complete_start(group[0], USER, task['id'], device_id=group[1],
                               self_user_id=ACCOUNT, baselines={locator: _baseline()})
    monkeypatch.setattr(proxy_tool, 'POLL_INTERVAL_SECONDS', .01)

    async def claim():
        async with asyncio.timeout(3):
            while (invocation := await _claim_device(auth)) is None:
                await asyncio.sleep(.01)
        await _started(auth, invocation)
        return invocation

    tick = asyncio.create_task(proxy_monitor.run_tick(group))
    failed = await claim()
    await _result(auth, failed, success=False, effect='none', code='LOCALDB_UNAVAILABLE',
                  data={'reason': 'VERSION_PROBE_TIMEOUT'})
    await asyncio.wait_for(tick, 3)
    await asyncio.wait_for(proxy_monitor.run_tick(group), 1)
    assert await _claim_device(auth) is None

    recovery_clock(30)
    tick = asyncio.create_task(proxy_monitor.run_tick(group))
    recovered = await claim()
    assert recovered['arguments']['cursor'] == _baseline()['cursor']
    await _result(auth, recovered, success=True, effect='none', data={
        'self_user_id': ACCOUNT, 'source_generation': 'new-source', 'cursor': 'wb1.new-source',
        'sessions': [{'session': locator, 'messages': [{'msg_id': 200, 'side': 'peer'}]}]})
    await asyncio.wait_for(tick, 3)
    target = _target(group, task)
    assert target['status'] == 'halted' and target['halted_reason'] == 'CURSOR_STALE'
    assert target['wb1_cursor'] == _baseline()['cursor']
    assert _batches(group, task) == []
