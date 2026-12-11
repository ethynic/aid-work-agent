"""P27 uses the issued device invocation and the existing per-target answer checkpoint."""
import asyncio
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from psycopg2.errors import LockNotAvailable

from src.config.settings import WecomProxyPilotGroup, settings
from src.core.redis_client import redis_client
from src.db.database import get_db_connection
from src.local_tools import api as runtime
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, sync_plugin_manifests
from src.wecom_conversation import proxy_dispatcher, proxy_monitor, proxy_tasks
from src.wecom_conversation.operations import READ_MANY
from tests.fixtures.runtime_plugin_registry import signed_registry

from .test_proxy_tasks_service import USER, _baseline, _locator, _register
from .test_proxy_monitor_wake import _SPAWN_RESULT_CALLBACK, _submit_receipt
from .test_scheduled_delivery import _claim_parallel_monitor, _execute, _result, scheduled  # noqa: F401


def _enable_signed_batch(group, auth, monkeypatch, tmp_path, tool=None):
    name = 'wecom_read_sessions'
    sign = signed_registry(tmp_path, 'wecom')
    manifest = sign(tool or {'name': name, 'description': 'Monitor', 'annotations': {'readOnlyHint': True},
        'inputSchema': {'type': 'object', 'properties': {'monitor_batch': {'type': 'object',
            'properties': {'version': {'const': 1}}}}}}, operations={name: {'role': READ_MANY, 'version': 1}})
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
        'monitor_batch': {'version': 1, 'targets': [{'index': 0, 'status': 'ok'}]}})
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
    assert fresh['arguments']['monitor_batch']['targets'] == [{'session': locator, 'cursor': old['cursor']}]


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
