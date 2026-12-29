"""Prepared replies follow the production runner and signed Runtime paths."""

import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from time import monotonic
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from apscheduler.schedulers.background import BackgroundScheduler
import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from jsonschema.validators import validator_for
from psycopg2.extras import Json, RealDictCursor

from src.config.settings import WecomProxyPilotGroup, settings
from src.core.cache_utils import invalidate_user_cache
from src.db.database import get_db_connection
from src.local_tools import repository
from src.local_tools.api import router as runtime_router, sha256_hex
from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE, sync_plugin_manifests
from src.scheduler.manager import ScheduledTaskManager
from src.services.agent_runner.execution_repository import ExecutionRepository
from src.services.agent_runner.finalizer import RunnerFinalizer
from src.services.agent_runner.ownership import Attempt
from src.wecom_conversation import proxy_api, proxy_dispatcher, proxy_monitor, proxy_prepared, proxy_tasks
from src.wecom_conversation.operations import PROVIDER, READ_MANY, READ_ONE, RECONCILE, SEND_TEXT, enqueue_in_tx
from tests.fixtures.runtime_plugin_registry import signed_registry

from .test_proxy_dispatch_wake import _submit
from .test_proxy_dispatcher import USER, _batch_row, _grant_agent, _locator, _register, _target_row
from .test_proxy_reply_slots import _batches, pilot  # noqa: F401
from .test_proxy_tasks_service import _baseline
from .test_scheduled_delivery import _claim_device, _execute, _plan, _result, _started, _success, scheduled  # noqa: F401
from .test_scheduled_delivery import _claim_parallel_monitor, _parallel_read_result


@pytest.fixture
def prepared(pilot, monkeypatch, tmp_path, request):
    group, _ = pilot
    opts = WecomProxyPilotGroup(tenant_id=group[0], device_id=group[1], account=group[2])
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [opts])
    root = tmp_path / 'prepare-declarations'
    root.mkdir()
    mentions = {'type': 'array', 'items': {'type': 'object', 'properties': {'user_id': {'type': 'string'}},
                                          'required': ['user_id'], 'additionalProperties': False}}
    schema = {'type': 'object', 'properties': {'session': {'type': 'string'}, 'text': {'type': 'string'},
                                               'mentions': mentions}, 'required': ['session', 'text'],
              'additionalProperties': False}
    monitor = {'type': 'object', 'properties': {'monitor_batch': {'type': 'object', 'properties': {
        'version': {'const': 1}, 'change_token': {'type': 'string'},
        'wait_for_change_ms': {'type': 'integer', 'minimum': 1, 'maximum': 55000}}}}}
    schemas = {SEND_TEXT: schema, READ_MANY: monitor, RECONCILE: {'type': 'object'}}
    tools = [{'name': name, 'description': 'Fixture', 'inputSchema': schemas[role],
              'annotations': {'readOnlyHint': role != SEND_TEXT}}
             for name, role in (('wecom_message_send', SEND_TEXT), ('wecom_read_sessions', READ_MANY),
                               ('wecom_send_status', RECONCILE))]
    agent = {'wecom_message_send': {'description': '签名指引测试：正文邮箱不变，按稳定成员 ID 提及。',
                                     'inputSchema': schema}}
    operations = {tool['name']: {'role': role, 'version': 1}
                  for tool, role in zip(tools, (SEND_TEXT, READ_MANY, RECONCILE))}
    ordinary = getattr(request, 'param', None)
    if ordinary:
        monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
        monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [])
        attachment = {'type': 'object', 'properties': {'message_id': {'type': 'integer'}}, 'required': ['message_id']}
        properties = {'session': {'type': 'string'}}
        if ordinary != 'no_attachment':
            properties['attachment'] = {'anyOf': [attachment, {'type': 'null'}]}
        read = {'description': '读取会话', 'inputSchema': {'type': 'object', 'properties': properties}}
        tools.append({'name': 'wecom_read_session', **read, 'annotations': {'readOnlyHint': True}})
        agent['wecom_read_session'] = read
        operations['wecom_read_session'] = {'role': READ_ONE, 'version': 1}
        if ordinary == 'no_reconcile':
            tools = [tool for tool in tools if tool['name'] != 'wecom_send_status']
            del operations['wecom_send_status']
    manifest = signed_registry(root, provider=PROVIDER)(*tools, agent=agent, operations=operations)
    trust = str(root / 'trust-roots.json')
    reported = {'providers': [PROVIDER], 'capabilities': ['tool_declarations_v1'],
                'declared_tools': {PROVIDER: list(operations)},
                'parallel_tools': {PROVIDER: ['wecom_read_sessions']},
                'plugin_manifest_digests': {PROVIDER: manifest['envelope']['manifest_digest']}}
    capabilities, missing = sync_plugin_manifests(trust, group[1], reported, None, {PROVIDER: manifest})
    assert not missing
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', trust)
    _execute('UPDATE local_tool_devices SET capabilities_json=%s WHERE id=%s', (Json(capabilities), group[1]))
    _grant_agent(group[0])
    invalidate_user_cache(USER)
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', AsyncMock(return_value=[]))

    async def submit(batch, submit_text):
        row, _principal = await asyncio.to_thread(_submit, group, batch, submit_text)
        return {'runner': row}

    monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
    auth = {'tenant_id': group[0], 'id': group[1], 'user_id': USER, 'capabilities_json': capabilities}
    monkeypatch.setattr(proxy_api, '_task_device', AsyncMock(return_value=(auth, None)))
    return group, auth


def _terminal(group, batch, replies, *, unanswered=()):
    batch = _batch_row(group[0], batch['id'])
    owned = ExecutionRepository().acquire('p28-prepare-fixture', 120)
    assert owned['runner_id'] == batch['runner_id']
    return _finish_owned(batch, owned, replies, unanswered)


def _finish_owned(batch, owned, replies, unanswered=()):
    execution = ExecutionRepository()
    attempt = Attempt(owned['runner_id'], owned['worker_id'], owned['attempt'])
    output = json.dumps(dict(schema_version=1, batch_id=str(batch['id']), task_id=str(batch['task_id']),
        session=batch['session'], batch_end_msg_id=batch['batch_end_msg_id'], needs_reply=bool(replies),
        replies=replies, unanswered=unanswered))
    execution.stage_finalization(attempt, owned['revision'], {},
        {'status': 'completed', 'output': output, 'messages': []}, owned['public_snapshot'])
    return RunnerFinalizer().finalize(attempt)


def _reply(body='请联系 service@example.com', ids=None, mentions=None):
    return {'message_ids': ids or [101], 'text': body, **({'mentions': mentions} if mentions else {})}


def _enrich(group, batch, *, extra=False):
    row = _batch_row(group[0], batch['id'])
    snapshot = row['input_snapshot']
    snapshot['messages'][0].update(sender_id='123', mentions=[{'kind': 'user', 'user_id': group[2]}])
    if extra:
        snapshot['messages'].append({**snapshot['messages'][0], 'msg_id': 102})
    _execute('UPDATE bs_wecom_proxy_batches SET input_snapshot=%s,batch_end_msg_id=%s WHERE id=%s',
             (Json(snapshot), 102 if extra else 101, batch['id']))


def _with_image(group, batch, *, extra=None):
    snapshot = _batch_row(group[0], batch['id'])['input_snapshot']
    message = snapshot['messages'][0]
    message.update(text='[图片]', content_type=101, kind='image', parse_trusted=False,
                   attachment={'status': 'available', 'kind': 'image', 'mime_type': 'image/png', 'size_bytes': 1200})
    if extra:
        snapshot['messages'].append(dict(message, msg_id=102) if extra == 'image'
                                    else {'msg_id': 102, 'side': 'peer', 'text': extra})
    _execute('UPDATE bs_wecom_proxy_batches SET input_snapshot=%s,batch_end_msg_id=%s WHERE id=%s',
             (Json(snapshot), 102 if extra else 101, batch['id']))


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', ['ordinary'], indirect=True)
async def test_single_image_prepares_only_its_own_reply_and_releases_ordinary_group_after_receipt(prepared):
    group, auth = prepared
    image, text = _batches(group, [1, 2])
    _with_image(group, image, extra='哪里错了？')
    await proxy_dispatcher.run_tick(group, lane='device')
    first = _batch_row(group[0], image['id'])
    assert first['reply_mode'] == 'prepare' and first['input_snapshot']['image_read_message_id'] == 101
    assert '哪里错了？' in first['submit_text'] and '签名指引测试' in first['submit_text']
    assert not _batch_row(group[0], text['id'])['runner_id']
    assert await _claim_device(auth) is None
    _terminal(group, image, [_reply('请检查错误码', [101, 102])])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    assert _batch_row(group[0], image['id'])['status'] == 'pending'
    assert not _batch_row(group[0], text['id'])['runner_id']
    assert not proxy_dispatcher._occupy_batch(text, auth), 'a ready plan retains the ordinary slot'
    await proxy_dispatcher.run_tick(group, lane='device')
    send = await _claim_device(auth)
    assert send['arguments'] == {'session': image['session'], 'text': '请检查错误码'}
    assert _target_row(group[0], image['task_id'], image['session'])['processed_position'] == 100
    assert not _batch_row(group[0], text['id'])['runner_id']
    await _started(auth, send)
    await _result(auth, send, **_success(image['session']))
    await proxy_dispatcher.run_tick(group, lane='device')
    assert _target_row(group[0], image['task_id'], image['session'])['processed_position'] == 102
    following = _batch_row(group[0], text['id'])
    assert following['runner_id'] and following['reply_mode'] is None
    assert await _claim_device(auth) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', ['ordinary'], indirect=True)
async def test_waiting_image_resumes_only_after_the_other_ordinary_image_releases_its_slot(prepared, monkeypatch):
    group, _ = prepared
    first, second = _batches(group, [5, 6])
    for batch in first, second:
        _with_image(group, batch)
    await proxy_dispatcher.run_tick(group)
    frozen = _batch_row(group[0], first['id'])
    assert frozen['reply_mode'] == 'prepare' and not _batch_row(group[0], second['id'])['runner_id']
    _execute("UPDATE agent_runners SET status='waiting' WHERE runner_id=%s", (frozen['runner_id'],))
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], second['id'])['runner_id']
    with get_db_connection() as conn:
        proxy_tasks.requeue_waiting_batches_in_tx(conn.cursor(), group[0], task_ids=[first['task_id']])
        conn.commit()
    resume = AsyncMock()
    monkeypatch.setattr(proxy_dispatcher, '_post_resume', resume)
    await proxy_dispatcher.run_tick(group)
    resume.assert_not_awaited()
    assert _batch_row(group[0], first['id'])['status'] == 'pending'
    assert not proxy_dispatcher._occupy_batch(first, prepare_only=True), 'stale slot counts cannot admit a second runner'
    _terminal(group, second, [], unanswered=[{'msg_id': 101, 'reason': '表情'}])
    await proxy_dispatcher.run_tick(group)
    resumed = _batch_row(group[0], first['id'])
    assert resumed['runner_id'] == frozen['runner_id'] and resumed['reply_mode'] == 'prepare'
    resume.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', ['ordinary'], indirect=True)
async def test_dual_slot_pilot_keeps_legacy_images_alongside_a_legacy_writer(prepared, monkeypatch):
    group, _ = prepared
    monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [
        WecomProxyPilotGroup(tenant_id=group[0], device_id=group[1], account=group[2])])
    text, image = _batches(group, [7, 8])
    _with_image(group, image)
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], text['id'])['runner_id']
    row = _batch_row(group[0], image['id'])
    assert row['runner_id'] and row['reply_mode'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', ['ordinary'], indirect=True)
async def test_single_sticker_can_finish_without_a_write_outside_pilot(prepared):
    group, auth = prepared
    batch, = _batches(group, [3])
    _with_image(group, batch)
    await proxy_dispatcher.run_tick(group)
    first = _batch_row(group[0], batch['id'])
    assert first['reply_mode'] == 'prepare'
    _, marker, guidance = first['submit_text'].partition('attachment.status=ignored')
    assert marker and '纯表情或贴纸' in guidance and '不得要求重发' in guidance
    assert '提及按本批回复规则判断' in guidance and '其他文字' in guidance
    assert 'needs_reply=false' in guidance and 'unanswered' in guidance
    _terminal(group, batch, [], unanswered=[{'msg_id': 101, 'reason': '表情'}])
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'
    assert await _claim_device(auth) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared,case', [('no_attachment', 'old'), ('no_reconcile', 'old'),
                                          ('ordinary', 'multiple'), ('ordinary', 'retry')], indirect=['prepared'])
async def test_image_does_not_change_old_device_multiple_or_retried_runner_mode(prepared, case):
    group, _ = prepared
    batch, = _batches(group, [4])
    _with_image(group, batch, extra='image' if case == 'multiple' else None)
    if case == 'retry':
        _execute('UPDATE bs_wecom_proxy_batches SET retry_count=1 WHERE id=%s', (batch['id'],))
    await proxy_dispatcher.run_tick(group)
    row = _batch_row(group[0], batch['id'])
    assert row['runner_id'] and row['reply_mode'] is None


async def _probe_response(group, auth, call, *entries, account=None):
    await _result(auth, call, success=True, effect='none', data={
        'self_user_id': account or group[2], 'source_generation': _baseline()['generation'],
        'monitor_batch': {'version': 1, 'targets': list(entries)}})


async def _prepare_probe(prepared, monkeypatch, *, pending=False, multiple=False):
    from .test_proxy_batch_read import _start

    group, auth = prepared
    monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', settings.wecom_proxy.prepared_reply_groups)
    hot, cold = [_locator(i, account=group[2]) for i in range(2)]
    task = _start(group, {hot: _baseline()})
    await proxy_monitor.run_tick(group)
    messages = [{'msg_id': 101, 'side': 'peer', 'text': 'first'}]
    if multiple:
        messages.append({'msg_id': 102, 'side': 'peer', 'text': 'independent'})
    await _probe_response(group, auth, await _claim_parallel_monitor(auth), {
        'index': 0, 'status': 'ok', 'next_cursor': 'wb1.once', 'messages': messages})
    assert await proxy_monitor.run_tick(group, receipt_wake=True)
    await proxy_dispatcher.run_tick(group, lane='prepare')
    batch, = _execute('SELECT id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    if pending:
        _terminal(group, batch, [_reply()])
        await proxy_dispatcher.run_tick(group, lane='prepare')
        assert _batch_row(group[0], batch['id'])['status'] == 'pending'
    _start(group, {cold: _baseline()})
    return hot, cold, task, batch


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['occupied', 'pilot_disabled'])
async def test_unavailable_probe_never_blocks_ordinary_slot(prepared, monkeypatch, case):
    group, auth = prepared
    hot, cold, _, _ = await _prepare_probe(prepared, monkeypatch)
    if case == 'occupied':
        check = proxy_api._active_monitor_reads

        def occupied(db, tenant, device, sessions):
            return {**check(db, tenant, device, sessions), 'same_session': hot in sessions, 'busy': 1}

        monkeypatch.setattr(proxy_api, '_active_monitor_reads', occupied)
    else:
        monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
    await proxy_monitor.run_tick(group)
    call = await _claim_parallel_monitor(auth)
    assert call['arguments']['monitor_batch']['targets'] == [{'session': cold, 'cursor': _baseline()['cursor']}]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['failed', 'missing_side', 'wrong_account', 'halted', 'stopped', 'self', 'empty'])
async def test_occupied_probe_releases_without_hint_or_single_read_on_unusable_receipt(prepared, monkeypatch, case):
    group, auth = prepared
    hot, _, task, _ = await _prepare_probe(prepared, monkeypatch)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['monitor_batch']['targets'][1]['session'] == hot
    if case == 'halted':
        _execute("UPDATE bs_wecom_proxy_task_sessions SET status='halted',halted_reason='runner_failed_after_retry' "
                 "WHERE tenant_id=%s AND task_id=%s", (group[0], task))
    if case == 'stopped':
        proxy_tasks.request_stop(group[0], USER, task)
    msg = {'msg_id': 102, 'side': 'self' if case == 'self' else 'peer', 'text': 'unusable'}
    if case == 'missing_side':
        msg.pop('side')
    extra = {'index': 1, 'status': 'failed' if case == 'failed' else 'ok'}
    if case not in ('empty', 'failed'):
        extra.update(next_cursor='wb1.speculative', messages=[msg])
    await _probe_response(group, auth, probe, {'index': 0, 'status': 'ok'}, extra,
                          account='other-account' if case == 'wrong_account' else None)
    assert not await proxy_monitor.run_tick(group, receipt_wake=True)
    state, = _execute('''SELECT monitor_invocation_id,monitor_scan,wb1_cursor,processed_position
                         FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s AND task_id=%s''', (group[0], task))
    assert state['monitor_invocation_id'] is None and state['monitor_scan'] is None
    assert state['wb1_cursor'] == _baseline()['cursor'] and state['processed_position'] == 100
    assert len(_execute('SELECT id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['preparing', 'pending', 'released'])
async def test_occupied_probe_only_schedules_fresh_read_after_reply(prepared, monkeypatch, case):
    from .test_proxy_batch_read import _start

    group, auth = prepared
    hot, cold, task, batch = await _prepare_probe(prepared, monkeypatch, pending=case == 'pending')
    old = _baseline()
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    assert probe['arguments']['monitor_batch']['targets'] == [
        {'session': cold, 'cursor': old['cursor']}, {'session': hot, 'cursor': 'wb1.once'}]
    assert not await proxy_monitor.run_tick(group)
    later = {'msg_id': 102, 'side': 'peer', 'text': 'second'}
    notices = []

    def wake_monitor(key):
        notices.append((key, _batch_row(group[0], batch['id'])['status'], _target_row(group[0], task, hot)['wb1_cursor']))

    async def release():
        if case != 'pending':
            _terminal(group, batch, [_reply()])
        await proxy_dispatcher.run_tick(group, lane='device')
        send = await _claim_device(auth)
        assert send['arguments']['session'] == hot
        await _started(auth, send)
        await _result(auth, send, **_success(hot))
        await proxy_dispatcher.run_tick(group, lane='device', wake_monitor=wake_monitor)
        await proxy_dispatcher.run_tick(group, lane='device', wake_monitor=wake_monitor)
        assert notices == ([] if case == 'released' else [(group, 'succeeded', 'wb1.once')])

    if case == 'released':
        await release()
    await _probe_response(group, auth, probe, {'index': 0, 'status': 'ok'},
                          {'index': 1, 'status': 'ok', 'next_cursor': 'wb1.speculative',
                           'has_more': True, 'messages': [later]})
    assert not await proxy_monitor.run_tick(group, receipt_wake=True)
    assert len(_execute('SELECT id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))) == 1
    if case != 'released':
        row = next(row for row in proxy_monitor._load_work_items(group) if row['session'] == hot)
        assert row['monitor_scan']['batch_deferred'] and not row['monitor_invocation_id']
        assert row['wb1_cursor'] == old['cursor'] and row['processed_position'] == 100
        # Even with another spare slot, the accepted hint must not create more probes.
        another = _locator(2, account=group[2])
        _start(group, {another: old})
        assert not await proxy_monitor.run_tick(group, receipt_wake=True)
        ordinary = await _claim_parallel_monitor(auth)
        assert ordinary['arguments']['monitor_batch']['targets'] == [{'session': another, 'cursor': old['cursor']}]
        await _probe_response(group, auth, ordinary, {'index': 0, 'status': 'ok'})
        await release()
        await proxy_monitor.run_tick(group, receipt_wake=True)
    assert _target_row(group[0], task, hot)['wb1_cursor'] == 'wb1.once'
    fresh = await _claim_parallel_monitor(auth)
    assert fresh['arguments']['monitor_batch']['targets'] == [{'session': hot, 'cursor': 'wb1.once'}]
    own = {'msg_id': 103, 'side': 'self', 'text': 'first answer'}
    await _probe_response(group, auth, fresh, {'index': 0, 'status': 'ok', 'next_cursor': 'wb1.fresh', 'messages': [later, own]})
    assert await proxy_monitor.run_tick(group, receipt_wake=True)
    second, = _execute("SELECT input_snapshot FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND status='pending'",
                       (group[0],))
    assert second['input_snapshot']['read_range'] == {'start_cursor': 'wb1.once', 'end_cursor': 'wb1.fresh'}
    assert second['input_snapshot']['messages'] == [later]
    assert second['input_snapshot']['timeline'] == [later, own]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['success', 'no_hint', 'stopped', 'uncertain', 'retry', 'callback_error'])
async def test_probe_wake_requires_all_prepared_replies_and_is_best_effort(prepared, monkeypatch, case):
    group, auth = prepared
    hot, _, task, batch = await _prepare_probe(prepared, monkeypatch, multiple=True)
    await proxy_monitor.run_tick(group)
    probe = await _claim_parallel_monitor(auth)
    extra = {'index': 1, 'status': 'ok'}
    if case != 'no_hint':
        extra.update(next_cursor='wb1.next', messages=[{'msg_id': 103, 'side': 'peer', 'text': 'next'}])
    await _probe_response(group, auth, probe, {'index': 0, 'status': 'ok'}, extra)
    assert not await proxy_monitor.run_tick(group, receipt_wake=True)
    _terminal(group, batch, [_reply('first', [101]), _reply('second', [102])])
    notices = []

    def wake_monitor(key):
        notices.append(key)
        if case == 'callback_error':
            raise RuntimeError('monitor temporarily unavailable')

    async def dispatch():
        await proxy_dispatcher.run_tick(group, lane='device', wake_monitor=wake_monitor)

    await dispatch()
    first = await _claim_device(auth)
    await _started(auth, first)
    await _result(auth, first, **_success(hot))
    await dispatch()
    assert not notices
    second = await _claim_device(auth)
    await _started(auth, second)
    if case == 'callback_error':
        other, = _batches(group, [44])
        await proxy_dispatcher.run_tick(group, lane='prepare')
        _terminal(group, other, [_reply('unrelated')])
        await proxy_dispatcher.run_tick(group, lane='prepare')
    if case == 'stopped':
        proxy_tasks.request_stop(group[0], USER, task)
    if case == 'uncertain':
        await _result(auth, second, success=False, effect='unknown', code='SEND_VERIFY_UNKNOWN')
    elif case == 'retry':
        await _result(auth, second, success=False, effect='none', code='UI_CHANGED')
        await dispatch()
        assert not notices
        retry = await _claim_device(auth)
        await _started(auth, retry)
        await _result(auth, retry, success=False, effect='none', code='UI_CHANGED')
    else:
        await _result(auth, second, **_success(hot))
    await dispatch()
    assert notices == ([group] if case in ('success', 'callback_error') else [])
    assert _batch_row(group[0], batch['id'])['status'] == ('reconcile_hold' if case == 'uncertain' else 'succeeded')
    if case == 'callback_error':
        next_send = await _claim_device(auth)
        assert next_send['arguments']['session'] == other['session']


@pytest.mark.asyncio
async def test_dispatch_advances_existing_monitor_for_committed_probe_only(prepared, monkeypatch):
    group, auth = prepared
    hot, _, _, batch = await _prepare_probe(prepared, monkeypatch)
    await proxy_monitor.run_tick(group)
    await _probe_response(group, auth, await _claim_parallel_monitor(auth), {'index': 0, 'status': 'ok'},
                          {'index': 1, 'status': 'ok', 'next_cursor': 'wb1.speculative',
                           'messages': [{'msg_id': 102, 'side': 'peer', 'text': 'later'}]})
    await proxy_monitor.run_tick(group, receipt_wake=True)
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group, lane='device')
    send = await _claim_device(auth)
    await _started(auth, send)
    await _result(auth, send, **_success(hot))
    manager = ScheduledTaskManager()
    scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    manager._scheduler = scheduler
    scheduler.start(paused=True)
    try:
        manager._refresh_wecom_proxy_group_jobs()
        monitor = scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(group))
        monitor.modify(next_run_time=datetime.now(scheduler.timezone) + timedelta(seconds=10))
        await asyncio.to_thread(manager._run_wecom_proxy_dispatch, group)
        assert monitor.next_run_time <= datetime.now(scheduler.timezone)
        await asyncio.to_thread(manager._run_wecom_proxy_monitor, group)
        fresh = await _claim_parallel_monitor(auth)
        assert fresh['arguments']['monitor_batch']['targets'] == [{'session': hot, 'cursor': 'wb1.once'}]
    finally:
        scheduler.shutdown()


@pytest.mark.asyncio
async def test_settlement_during_monitor_receipt_refills_from_the_committed_cursor(prepared, monkeypatch):
    from .test_proxy_batch_read import _start

    group, auth = prepared
    monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', settings.wecom_proxy.prepared_reply_groups)
    hot, idle, late = [_locator(i, account=group[2]) for i in range(3)]
    task = _start(group, {s: _baseline() for s in (hot, idle, late)})

    async def respond(call, token, entries):
        await _result(auth, call, success=True, effect='none', data={
            'self_user_id': group[2], 'source_generation': _baseline()['generation'],
            'monitor_batch': {'version': 1, 'change_token': token * 64, 'targets': entries}})

    await proxy_monitor.run_tick(group)
    initial = await _claim_parallel_monitor(auth)
    assert [t['session'] for t in initial['arguments']['monitor_batch']['targets']] == [hot, idle, late]
    await respond(initial, 'a', [
        {'index': 0, 'status': 'ok', 'next_cursor': 'wb1.answered',
         'messages': [{'msg_id': 101, 'side': 'peer', 'text': 'question'}]},
        {'index': 1, 'status': 'ok'}, {'index': 2, 'status': 'deferred'}])
    assert await proxy_monitor.run_tick(group, receipt_wake=True)
    refill = await _claim_parallel_monitor(auth)
    assert refill['arguments']['monitor_batch']['targets'] == [{'session': late, 'cursor': _baseline()['cursor']}]
    await proxy_dispatcher.run_tick(group, lane='prepare')
    batch, = _execute('SELECT id FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group, lane='device')
    send = await _claim_device(auth)
    assert send['arguments']['session'] == hot
    await _started(auth, send)
    await _result(auth, send, **_success(hot))
    await respond(refill, 'b', [{'index': 0, 'status': 'ok'}])

    # Interleave the real device turn after the monitor's first snapshot, before its refill.
    original = proxy_monitor._process_target

    async def settle_during_read(item, *args, **kwargs):
        if item['session'] == late:
            assert _target_row(group[0], task, hot)['wb1_cursor'] == _baseline()['cursor']
            await proxy_dispatcher.run_tick(group, lane='device')
            assert _target_row(group[0], task, hot)['wb1_cursor'] == 'wb1.answered'
        return await original(item, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(proxy_monitor, '_process_target', settle_during_read)
        await proxy_monitor.run_tick(group, receipt_wake=True)
    current = await _claim_device(auth)
    assert current, 'a stale refill must not leave the entire group asleep until the next poll'
    assert current['arguments']['monitor_batch']['targets'] == [{'session': hot, 'cursor': 'wb1.answered'}]
    await _started(auth, current)
    await respond(current, 'b', [{'index': 0, 'status': 'ok'}])
    await proxy_monitor.run_tick(group, receipt_wake=True)
    # Different file tokens require a follow-up sweep as soon as the ready chat is read.
    sweep = await _claim_parallel_monitor(auth)
    assert {t['session'] for t in sweep['arguments']['monitor_batch']['targets']} == {hot, idle, late}


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
async def test_new_reply_instructions_override_platform_bias_without_changing_old_submissions(monkeypatch, reply_mode):
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    batch = {'tenant_id': 'tenant', 'id': 1, 'task_id': 2, 'session': 'group', 'batch_end_msg_id': 102,
             'agent_id': 'assistant', 'web_session_id': 'web', 'device_id': 'device', 'reply_mode': reply_mode,
             'instruction_snapshot': '只回答业务相关的问题',
             'input_snapshot': {'messages': [{'msg_id': 102, 'sender_platform': 'wecom'}]}}
    text = await proxy_dispatcher._resolve_submit_text(batch)
    old = {**batch, 'submit_text': text, 'input_snapshot': {'reply_policy': 'ai_decides'}}
    before = proxy_dispatcher.build_submit_body(old, text)['prompt_augmentations']
    prompts = proxy_dispatcher.build_submit_body(batch, text)['prompt_augmentations']
    assert prompts[0] == before[0] == batch['instruction_snapshot']
    assert 'sender_platform' not in before[1], 'a replay must retain the old Runner request digest'
    assert 'sender_platform' in prompts[1] and '不得' in prompts[1] and '同事' in prompts[1]
    assert '同等' in prompts[1] and '明确限定' in prompts[1] and '业务' in prompts[1]
    assert '范围外' in prompts[1] and '不回复' in prompts[1] and 'unanswered' in prompts[1]
    assert 'wechat' in prompts[1] and 'wecom' in prompts[1] and '默认优先服务微信客户' not in prompts[1]
    assert '历史批次的 unanswered' in prompts[1] and '不沿用按平台忽略提问的旧结论' in prompts[1]
    assert '严禁用 JSON 代替发送' not in before[1]
    if reply_mode == 'prepare':
        assert '不调用发送工具' in prompts[1] and '必须实际调用发送工具' not in prompts[1]
    else:
        assert '完成必要的信息核对后，必须实际调用发送工具' in prompts[1]
        assert '拿到工具结果后才生成结案 JSON' in prompts[1] and '严禁用 JSON 代替发送' in prompts[1]
        assert '若调用结果未知' in prompts[1] and '不得补发' in prompts[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
async def test_repeated_questions_are_answered_again_only_for_new_submissions(monkeypatch, reply_mode):
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    batch = {'tenant_id': 'tenant', 'id': 1, 'task_id': 2, 'session': 'group', 'batch_end_msg_id': 102,
             'agent_id': 'assistant', 'web_session_id': 'web', 'device_id': 'device', 'reply_mode': reply_mode,
             'instruction_snapshot': '', 'input_snapshot': {'messages': [{'msg_id': 102}]}}
    text = await proxy_dispatcher._resolve_submit_text(batch)
    old = {**batch, 'submit_text': text,
           'input_snapshot': {'reply_policy': 'ai_decides', 'audience_policy': 'platform_neutral'}}
    before = proxy_dispatcher.build_submit_body(old, text)['prompt_augmentations'][1]
    prompts = proxy_dispatcher.build_submit_body(batch, text)['prompt_augmentations'][1]
    # A snapshot frozen before the rule keeps the old template, so an orphan resubmit keeps its Runner digest.
    if reply_mode == 'prepare':
        assert before.startswith(proxy_prepared.prompt(old))
    else:
        assert '（如重复问题、礼貌收尾）' in before
    assert '再次耐心答复' not in before
    assert 'repeat_policy' not in old['input_snapshot'] and batch['input_snapshot']['repeat_policy'] == 'answer_again'
    assert '重复问题' not in prompts
    for expected in ('像首次提问一样再次耐心答复', '不以"已答复过""重复"为由', '历史批次同类 unanswered 不作为先例',
                     '微信原名', '按可能在 @ 当前账号处理', '可以回答就照常答复', '群成员之间互相 @ 的闲聊不回复'):
        assert expected in prompts
    assert '必须回复' not in prompts
    restored = (prompts.replace('\n' + proxy_dispatcher._REPEAT_RULE, '')
                .replace(proxy_dispatcher._MENTION_RULE, '')
                .replace('\n' + proxy_dispatcher._UNANSWERED_RULE, '')
                .replace('（如礼貌收尾、群成员之间的闲聊）', '（如重复问题、礼貌收尾）'))
    assert restored == before, 'only the no-reply example and the new rules may differ'


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
async def test_mention_prefix_rule_applies_only_to_new_submissions(monkeypatch, reply_mode):
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    batch = {'tenant_id': 'tenant', 'id': 1, 'task_id': 2, 'session': 'group', 'batch_end_msg_id': 102,
             'agent_id': 'assistant', 'web_session_id': 'web', 'device_id': 'device', 'reply_mode': reply_mode,
             'instruction_snapshot': '', 'input_snapshot': {'messages': [{'msg_id': 102}]}}
    text = await proxy_dispatcher._resolve_submit_text(batch)
    old = {**batch, 'submit_text': text,
           'input_snapshot': {'reply_policy': 'ai_decides', 'audience_policy': 'platform_neutral',
                              'repeat_policy': 'answer_again'}}
    before = proxy_dispatcher.build_submit_body(old, text)['prompt_augmentations'][1]
    prompts = proxy_dispatcher.build_submit_body(batch, text)['prompt_augmentations'][1]
    # A snapshot frozen before the rule keeps the old template, so an orphan resubmit keeps its Runner digest.
    assert proxy_dispatcher._MENTION_RULE not in before and 'mention_policy' not in old['input_snapshot']
    assert batch['input_snapshot']['mention_policy'] == 'mentions_only'
    assert 'mentions' in proxy_dispatcher._MENTION_RULE and '@昵称' in proxy_dispatcher._MENTION_RULE
    assert prompts.count(proxy_dispatcher._MENTION_RULE) == 1
    assert prompts.replace(proxy_dispatcher._MENTION_RULE, '').replace(
        '\n' + proxy_dispatcher._UNANSWERED_RULE, '') == before, 'only the mention rule may differ'


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
async def test_unanswered_scope_rule_applies_only_to_new_submissions(monkeypatch, reply_mode):
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    batch = {'tenant_id': 'tenant', 'id': 1, 'task_id': 2, 'session': 'group', 'batch_end_msg_id': 102,
             'agent_id': 'assistant', 'web_session_id': 'web', 'device_id': 'device', 'reply_mode': reply_mode,
             'instruction_snapshot': '', 'input_snapshot': {'messages': [{'msg_id': 102}]}}
    text = await proxy_dispatcher._resolve_submit_text(batch)
    old = {**batch, 'submit_text': text,
           'input_snapshot': {'reply_policy': 'ai_decides', 'audience_policy': 'platform_neutral',
                              'repeat_policy': 'answer_again', 'mention_policy': 'mentions_only'}}
    before = proxy_dispatcher.build_submit_body(old, text)['prompt_augmentations'][1]
    prompts = proxy_dispatcher.build_submit_body(batch, text)['prompt_augmentations'][1]
    # P81：a snapshot frozen before the rule keeps the old template, so an orphan resubmit keeps its Runner digest.
    assert proxy_dispatcher._UNANSWERED_RULE not in before and 'unanswered_policy' not in old['input_snapshot']
    assert batch['input_snapshot']['unanswered_policy'] == 'inbound_only'
    for expected in ('只用本批待处理入站', '不再列入 unanswered', '不要在回复正文里复述之前哪些消息未回复'):
        assert expected in prompts
    assert prompts.count(proxy_dispatcher._UNANSWERED_RULE) == 1
    assert prompts.replace('\n' + proxy_dispatcher._UNANSWERED_RULE, '') == before, 'only the unanswered rule may differ'


@pytest.mark.asyncio
async def test_combined_answer_guidance_is_frozen_only_for_new_multi_message_preparations(monkeypatch):
    store = Mock()
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', store)
    batch = {'tenant_id': 'tenant', 'id': 1, 'session': 'group', 'batch_end_msg_id': 102,
             'input_snapshot': {'messages': [{'msg_id': 101}, {'msg_id': 102}]}}
    legacy = await proxy_dispatcher._resolve_submit_text(dict(batch))
    assert legacy == proxy_dispatcher.render_batch_text(batch)
    batch['reply_mode'] = 'prepare'
    single = {**batch, 'input_snapshot': {'messages': [{'msg_id': 102}]}}
    assert await proxy_dispatcher._resolve_submit_text(single) == proxy_dispatcher.render_batch_text(single)
    text = await proxy_dispatcher._resolve_submit_text(dict(batch))
    assert 'message_ids' in text and '独立' in text and 'mentions' not in text
    assert store.call_args.args[-1] == text
    store.reset_mock()
    assert await proxy_dispatcher._resolve_submit_text({**batch, 'submit_text': legacy}) == legacy
    store.assert_not_called()


@pytest.mark.asyncio
async def test_prepared_equal_answers_keep_all_explicit_members_and_one_send_per_body(prepared):
    group, auth = prepared
    batch, = _batches(group, [1])
    left, right = {'user_id': '123'}, {'user_id': '456'}
    snapshot = _batch_row(group[0], batch['id'])['input_snapshot']
    snapshot['messages'] = [{**snapshot['messages'][0], 'msg_id': i, 'sender_id': member, 'sender_name': '同名'}
                            for i, member in enumerate(('123', '456', '789'), 101)]
    _execute('UPDATE bs_wecom_proxy_batches SET input_snapshot=%s,batch_end_msg_id=103 WHERE id=%s',
             (Json(snapshot), batch['id']))
    await proxy_dispatcher.run_tick(group, lane='prepare')
    original = '第一行\r\n第二行'
    _terminal(group, batch, [_reply(original, [101], [left]), _reply('独立问题', [103]),
                             _reply('第一行\n第二行', [102, 101], [right, left])])
    for arguments in ({'text': original, 'mentions': [left, right]}, {'text': '独立问题'}):
        await proxy_dispatcher.run_tick(group, lane='device')
        call = await _claim_device(auth)
        assert call['arguments'] == {'session': batch['session'], **arguments}
        await _started(auth, call)
        await _result(auth, call, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group, lane='device')
    assert await _claim_device(auth) is None
    stored = _batch_row(group[0], batch['id'])
    assert stored['status'] == 'succeeded'
    assert 'message_ids' in stored['submit_text'] and 'mentions' in stored['submit_text']
    assert [r['inbound_msg_ids'] for r in stored['reply_plan']['replies']] == [[101, 102], [103]]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['foreign', 'extra_field', 'limit', 'unsupported'])
async def test_prepared_invalid_duplicate_or_excess_mentions_never_send_a_partial_answer(prepared, case):
    group, auth = prepared
    batch, = _batches(group, [1])
    _enrich(group, batch, extra=True)
    await proxy_dispatcher.run_tick(group, lane='prepare')
    snapshot = _batch_row(group[0], batch['id'])['input_snapshot']
    snapshot['messages'][1]['sender_id'] = '456'
    properties = snapshot['reply_send_schema']['properties']
    if case == 'limit':
        properties['mentions']['maxItems'] = 1
    elif case == 'unsupported':
        del properties['mentions']
    _execute('UPDATE bs_wecom_proxy_batches SET input_snapshot=%s WHERE id=%s', (Json(snapshot), batch['id']))
    second = {'foreign': {'user_id': '999'}, 'extra_field': {'user_id': '123', 'unexpected': 1}}
    _terminal(group, batch, [_reply('共同答复', [101], [{'user_id': '123'}]),
                             _reply('共同答复', [102], [second.get(case, {'user_id': '456'})])])
    await proxy_dispatcher.run_tick(group, lane='device')
    assert await _claim_device(auth) is None
    stored = _batch_row(group[0], batch['id'])
    assert stored['status'] == 'failed' and stored['reply_plan'] is None and stored['cli_error'] == 'zero_send_retry'
    assert _target_row(group[0], batch['task_id'], batch['session'])['processed_position'] == 100


@pytest.mark.parametrize('member', ['9007199254740997', '123', '0', '007', '群友', '１２３', 456, ' 456', '456 ',
                                    '18446744073709551616'])
def test_prepared_string_mentions_reject_unrelated_or_noncanonical_ids(member):
    batch = {'session': 'group', 'self_user_id': '9007199254740997', 'input_snapshot': {
        'messages': [{'msg_id': 101, 'sender_id': '456' if member == '123' else str(member)},
                     {'msg_id': 102, 'sender_id': '123'}]}}
    end = {'needs_reply': True, 'replies': [_reply(mentions=[member]), _reply('另一条', [102])], 'unanswered': []}
    with pytest.raises(ValueError, match='invalid reply scope'):
        proxy_prepared._plan(end, batch)


def test_prepared_string_mentions_follow_each_reply_scope_across_grouped_messages():
    a, b = '9007199254740997', '9007199254740999'
    messages = [{'msg_id': i, 'sender_id': sender} for i, sender in enumerate([a, b, b, a, a, b], start=1)]
    batch = {'session': 'group', 'input_snapshot': {'messages': messages}}
    replies = [_reply(str(ids), ids, [sender]) for ids, sender in [([1], a), ([4], a), ([5], a), ([2, 3, 6], b)]]
    plan = proxy_prepared._plan({'needs_reply': True, 'replies': replies, 'unanswered': []}, batch)
    assert [r['mentions'] for r in plan['replies']] == [[{'user_id': sender}] for sender in (a, a, a, b)]


def test_prepared_string_mentions_keep_exact_ids_and_validate_normalized_arguments():
    member = '9007199254740999'
    schema = {'properties': {'mentions': {'items': {'type': 'object'}, 'maxItems': 2}}}
    batch = {'session': 'group', 'input_snapshot': {'reply_send_schema': schema,
             'messages': [{'msg_id': 101, 'sender_id': member}, {'msg_id': 102, 'sender_id': '456'}]}}
    end = {'needs_reply': True, 'replies': [_reply(ids=[101, 102], mentions=[member, {'user_id': '456'}])],
           'unanswered': []}
    reply, = proxy_prepared._plan(end, batch)['replies']
    assert reply['mentions'] == [{'user_id': member}, {'user_id': '456'}]
    assert end['replies'][0]['mentions'][0] == member
    schema['properties']['mentions']['maxItems'] = 1
    with pytest.raises(proxy_prepared.ValidationError):
        proxy_prepared._plan(end, batch)


def test_prepared_single_reply_keeps_the_exact_validated_mention_list():
    schema = {'properties': {'mentions': {'type': 'array', 'minItems': 2}}}
    batch = {'session': 'group', 'input_snapshot': {'messages': [{'msg_id': 101, 'sender_id': '123'}],
                                                   'reply_send_schema': schema}}
    mentions = [{'user_id': '123'}, {'user_id': '123'}]
    end = {'needs_reply': True, 'replies': [_reply(mentions=mentions)], 'unanswered': []}
    reply, = proxy_prepared._plan(end, batch)['replies']
    assert reply['mentions'] == mentions


def test_prepared_plan_checks_frozen_schema_once_for_fifty_equal_answers(monkeypatch):
    schema = {'type': 'object', 'properties': {'session': {'type': 'string'}, 'text': {'type': 'string'}}}
    cls = validator_for(schema)
    check = Mock(wraps=cls.check_schema)
    monkeypatch.setattr(cls, 'check_schema', check)
    ids = list(range(101, 151))
    batch = {'session': 'group', 'input_snapshot': {'messages': [{'msg_id': i} for i in ids],
                                                   'reply_send_schema': schema}}
    end = {'needs_reply': True, 'replies': [_reply('同一个答案', [i]) for i in ids], 'unanswered': []}
    start = monotonic()
    reply, = proxy_prepared._plan(end, batch)['replies']
    print(f'P47 plan_ms={(monotonic() - start) * 1000:.2f} schema_checks={check.call_count}')
    assert reply['inbound_msg_ids'] == ids and check.call_count == 1


@pytest.mark.asyncio
async def test_ready_replies_skip_unused_preparation_slots_and_empty_scheduled_queue(prepared, monkeypatch):
    from src.wecom_conversation import scheduled_dispatch

    group, auth = prepared
    batches = _batches(group, [1, 2, 3])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    for batch in batches[:2]:
        _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    _terminal(group, batches[2], [_reply()])

    slots = Mock(wraps=proxy_dispatcher._load_reply_slots)
    head = Mock(wraps=scheduled_dispatch._head)
    monkeypatch.setattr(proxy_dispatcher, '_load_reply_slots', slots)
    monkeypatch.setattr(scheduled_dispatch, '_head', head)
    execute = RealDictCursor.execute
    queries = 0

    def counted(cursor, sql, *args, **kwargs):
        nonlocal queries
        queries += 1
        return execute(cursor, sql, *args, **kwargs)

    elapsed = []
    for batch in batches:
        with monkeypatch.context() as spy:
            spy.setattr(RealDictCursor, 'execute', counted)
            start = monotonic()
            await proxy_dispatcher.run_tick(group, lane='prepare')
            await proxy_dispatcher.run_tick(group, lane='device')
            elapsed.append(round((monotonic() - start) * 1000, 1))
        call = await _claim_device(auth)
        assert call['arguments']['session'] == batch['session']
        await _started(auth, call)
        await _result(auth, call, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group, lane='device')
    assert all(_batch_row(group[0], b['id'])['status'] == 'succeeded' for b in batches)
    print(f'P46 dispatch_ms={elapsed} sql={queries} slots={slots.call_count} scheduled_heads={head.call_count}')
    slots.assert_not_called()
    head.assert_not_called()


@pytest.mark.asyncio
async def test_due_send_after_empty_scheduled_check_precedes_a_plan_from_disabled_pilot(prepared, monkeypatch):
    group, auth = prepared
    batch, = _batches(group, [81])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
    monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [])
    due = _locator(82, account=group[2])
    deliver = proxy_dispatcher._deliver_ready

    async def race(key):
        # The schedule is committed after the queue looked empty, before
        # admission of a plan retained across a pilot change.
        _plan(key, [due])
        await deliver(key)

    with monkeypatch.context() as spy:
        spy.setattr(proxy_dispatcher, '_deliver_ready', race)
        await proxy_dispatcher.run_tick(group, lane='device')
    assert await _claim_device(auth) is None
    for session in (due, batch['session']):
        await proxy_dispatcher.run_tick(group, lane='device')
        call = await _claim_device(auth)
        assert call['arguments']['session'] == session
        await _started(auth, call)
        await _result(auth, call, **_success(session))
    await proxy_dispatcher.run_tick(group, lane='device')
    assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'


@pytest.mark.asyncio
@pytest.mark.parametrize('member', [{'user_id': '123'}, '123'])
async def test_third_runner_starts_before_first_device_receipt_and_signed_body_is_preserved(prepared, member):
    group, auth = prepared
    batches = _batches(group, range(1, 11))
    _enrich(group, batches[0])
    await proxy_dispatcher.run_tick(group)
    initial = [_batch_row(group[0], batch['id']) for batch in batches]
    assert [row['reply_mode'] for row in initial[:3]] == ['prepare', 'prepare', None]
    assert '签名指引测试' in initial[0]['submit_text']
    assert await _claim_device(auth) is None
    assert '"mentions":[{"user_id":' in initial[0]['submit_text']
    _terminal(group, batches[0], [_reply(mentions=[member])])
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batches[2]['id'])['runner_id']
    send = await _claim_device(auth)
    assert send['arguments'] == {'session': batches[0]['session'], 'text': '请联系 service@example.com',
                                 'mentions': [{'user_id': '123'}]}
    await _started(auth, send)
    await proxy_dispatcher.run_tick(group)
    assert await _claim_device(auth) is None
    assert _batch_row(group[0], batches[0]['id'])['status'] == 'running'
    assert _target_row(group[0], batches[0]['task_id'], batches[0]['session'])['processed_position'] == 100
    await _result(auth, send, **_success(batches[0]['session']))
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batches[0]['id'])['status'] == 'succeeded'
    assert _target_row(group[0], batches[0]['task_id'], batches[0]['session'])['processed_position'] == 101


@pytest.mark.asyncio
async def test_prepared_send_uses_existing_authenticated_http_runtime_contract(prepared):
    group, auth = prepared
    batch = _batches(group, [22])[0]
    token = uuid4().hex
    _execute('UPDATE local_tool_devices SET token_hash=%s WHERE id=%s', (sha256_hex(token), group[1]))
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group)
    app = FastAPI()
    app.include_router(runtime_router)
    base = '/api/local-tools/runtime'
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://localhost') as client:
        declared = {'plugin_manifest_digests': auth['capabilities_json']['plugin_manifest_digests']}
        assert (await client.post(base + '/claim?wait=0', json=declared)).status_code == 401
        headers = {'Authorization': f'Bearer {token}'}
        response = await client.post(base + '/claim?wait=0', headers=headers, json=declared)
        assert response.status_code == 200
        invocation = response.json()
        path = base + '/invocations/' + invocation['invocation_id']
        claim = {'claim_token': invocation['claim_token']}
        assert (await client.post(path + '/started', headers=headers, json=claim)).json()['state'] == 'running'
        result = {**claim, **_success(batch['session'])}
        assert (await client.post(path + '/result', headers=headers, json=result)).status_code == 200
        assert (await client.post(path + '/result', headers=headers, json=result)).status_code == 200
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'
    assert _execute('SELECT 1 FROM client_usage_logs WHERE tenant_id=%s', (group[0],)) == []


@pytest.mark.asyncio
async def test_one_hundred_confirmed_groups_keep_two_preparations_while_writes_are_blocked(prepared):
    group, auth = prepared
    batches = _batches(group, range(1, 51)) + _batches(group, range(51, 101))
    assert len({batch['task_id'] for batch in batches}) == 2  # The normal configuration limit is 50 per task.
    expected = {}
    for index, batch in enumerate(batches, 101):
        snapshot = batch['input_snapshot']
        snapshot['messages'][0]['msg_id'] = index
        _execute('UPDATE bs_wecom_proxy_batches SET input_snapshot=%s,batch_end_msg_id=%s WHERE id=%s',
                 (Json(snapshot), index, batch['id']))
        expected[batch['session']] = (index, f'reply to original inbound {index}')

    def active_writes():
        return _execute('''SELECT id,state FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s
            AND state IN ('queued','claimed','running','cancel_requested')''', (group[0], proxy_prepared.SEND_KIND))

    first = None
    for prepared_count in range(0, 100, 2):
        await proxy_dispatcher.run_tick(group, lane='prepare')
        generating = {row['runner_id']: row for row in _execute('''SELECT * FROM bs_wecom_proxy_batches
            WHERE tenant_id=%s AND status='running' AND reply_mode='prepare' AND reply_plan IS NULL''', (group[0],))}
        assert len(generating) == 2, f'write backlog stopped replenishing both slots after {prepared_count} plans'
        execution = ExecutionRepository()
        for _ in range(2):
            owned = execution.acquire('p28-100-group-fixture', 120)
            batch = generating.pop(owned['runner_id'])
            inbound, body = expected[batch['session']]
            _finish_owned(batch, owned, [_reply(body, [inbound])])
        await proxy_dispatcher.run_tick(group, lane='device')
        if first is None:
            first = await _claim_device(auth)
            await _started(auth, first)
        assert [(str(row['id']), row['state']) for row in active_writes()] == [(first['invocation_id'], 'running')]

    plans = _execute('SELECT session,reply_plan,send_results FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    assert len(plans) == 100 and all(not row['send_results'] for row in plans)
    assert {row['session']: (row['reply_plan']['replies'][0]['inbound_msg_ids'][0],
                              row['reply_plan']['replies'][0]['text']) for row in plans} == expected
    assert await _claim_device(auth) is None
    # The 99 frozen plans are a device queue. Preparation must no longer
    # deserialize their input/Runner payloads on every wake.
    remaining = proxy_dispatcher._load_active_batches(group)
    assert len(remaining) == 1 and remaining[0]['status'] == 'running'

    received = {}
    invocation = first
    for _ in range(100):
        session, body = (invocation['arguments'][field] for field in ('session', 'text'))
        assert session not in received and body == expected[session][1]
        assert [(str(row['id']), row['state']) for row in active_writes()] == [(invocation['invocation_id'], 'running')]
        received[session] = body
        await _result(auth, invocation, **_success(session))
        await proxy_dispatcher.run_tick(group, lane='device')
        if len(received) < 100:
            invocation = await _claim_device(auth)
            await _started(auth, invocation)

    assert received == {session: body for session, (_, body) in expected.items()}
    assert not active_writes() and await _claim_device(auth) is None
    settled = _execute('''SELECT s.session,s.processed_position,b.status FROM bs_wecom_proxy_task_sessions s
        JOIN bs_wecom_proxy_batches b ON b.tenant_id=s.tenant_id AND b.task_id=s.task_id AND b.session=s.session
        WHERE s.tenant_id=%s''', (group[0],))
    assert {(row['session'], row['processed_position'], row['status']) for row in settled} == {
        (session, inbound, 'succeeded') for session, (inbound, _) in expected.items()}


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['resume','edit'])
async def test_stop_preserves_started_proof_and_releases_only_unstarted_tail(prepared, action):
    group, auth = prepared
    batch = _batches(group, [31])[0]
    _enrich(group, batch, extra=True)
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batch, [_reply('first', [101]), _reply('second', [102])])
    await proxy_dispatcher.run_tick(group)
    first = await _claim_device(auth)
    await _started(auth, first)
    await _result(auth, first, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group)
    tail = await _claim_device(auth)
    assert tail['arguments']['text'] == 'second'
    proxy_tasks.request_stop(group[0], USER, batch['task_id'])
    with pytest.raises(HTTPException) as refused:
        await _started(auth, tail)
    assert refused.value.status_code == 409
    await proxy_dispatcher.run_tick(group)
    stored = _batch_row(group[0], batch['id'])
    assert stored['status'] == 'pending' and stored['send_results'][0]['status'] == 'sent'
    assert await _claim_device(auth) is None
    if action == 'edit':
        proxy_tasks.edit_stopped_task(group[0], USER, batch['task_id'], instruction='新指令')
    proxy_tasks.complete_start(group[0], USER, batch['task_id'], device_id=group[1], self_user_id=group[2], baselines={})
    await proxy_dispatcher.run_tick(group)
    if action == 'edit':
        assert await _claim_device(auth) is None
        from src.wecom_conversation.proxy_monitor import _inbound_handled_by_other_tasks

        with get_db_connection() as conn:
            assert _inbound_handled_by_other_tasks(conn.cursor(), {**batch, 'wecom_account_id': group[2]},
                                                   'gen-2', [{'msg_id': 101}, {'msg_id': 102}]) == {101}
    else:
        resumed = await _claim_device(auth)
        assert resumed['invocation_id'] not in {first['invocation_id'], tail['invocation_id']}
        assert resumed['arguments']['text'] == 'second'
        await _started(auth, resumed)
        await _result(auth, resumed, **_success(batch['session']))
        await proxy_dispatcher.run_tick(group)
        assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', [None, 'ordinary'], indirect=True)
async def test_uncertain_write_only_reconciles_original_invocation(prepared):
    group, auth = prepared
    batch = _batches(group, [51])[0]
    if not settings.wecom_proxy.prepared_reply_groups:
        _with_image(group, batch)
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group)
    send = await _claim_device(auth)
    await _started(auth, send)
    receipt = 'send-2026-12-11T06-00-00-000Z'
    await _result(auth, send, success=False, effect='unknown', code='SEND_VERIFY_UNKNOWN', data={'receipt_id': receipt})
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'reconcile_hold'
    await proxy_dispatcher.run_tick(group)
    check = await _claim_device(auth)
    assert check['tool_name'] == 'wecom_send_status' and check['arguments'] == {'receipt_id': receipt}
    await _started(auth, check)
    await _result(auth, check, success=True, effect='none', data={'send_status': 'confirmed'})
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'
    assert await _claim_device(auth) is None
    assert _execute('SELECT id FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s',
                    (group[0], proxy_prepared.SEND_KIND)) == [{'id': repository.get_invocation(send['invocation_id'], group[0])['id']}]


@pytest.mark.asyncio
@pytest.mark.parametrize('readback', ['ambiguous', 'failed'])
async def test_uncertain_finished_write_does_not_block_two_other_signed_writes(prepared, readback):
    group, auth = prepared
    first = _batches(group, [55])[0]
    await proxy_dispatcher.run_tick(group, lane='prepare')
    _terminal(group, first, [_reply('original A')])
    await proxy_dispatcher.run_tick(group, lane='device')
    original = await _claim_device(auth)
    await _started(auth, original)

    second, third = _batches(group, [56, 57])
    await proxy_dispatcher.run_tick(group, lane='prepare')
    assert all(_batch_row(group[0], batch['id'])['runner_id'] for batch in (second, third))
    _terminal(group, second, [_reply('independent B')])
    await proxy_dispatcher.run_tick(group, lane='device')
    assert _batch_row(group[0], second['id'])['reply_plan']  # B is ready while A still owns the physical lane.
    assert await _claim_device(auth) is None

    receipt = 'send-2026-12-11T06-00-00-000Z'
    await _result(auth, original, success=False, effect='unknown', code='SEND_VERIFY_UNKNOWN', data={'receipt_id': receipt})
    await proxy_dispatcher.run_tick(group, lane='device')
    assert _batch_row(group[0], first['id'])['status'] == 'reconcile_hold'
    _terminal(group, third, [_reply('independent C')])

    second_send = await _claim_device(auth)
    assert second_send['arguments']['text'] == 'independent B'  # No readback or timeout precedes B.
    await _started(auth, second_send)
    await _result(auth, second_send, **_success(second['session']))
    await proxy_dispatcher.run_tick(group, lane='device')

    observation = await _claim_device(auth)
    assert observation['tool_name'] == 'wecom_send_status' and observation['arguments'] == {'receipt_id': receipt}
    await _started(auth, observation)
    if readback == 'ambiguous':
        await _result(auth, observation, success=True, effect='none', data={
            'send_status': 'unconfirmed', 'reconciliation': {'reason': 'ambiguous'}})
    else:
        await _result(auth, observation, success=False, effect='none', code='LOCALDB_UNAVAILABLE')
    await proxy_dispatcher.run_tick(group, lane='device')

    third_send = await _claim_device(auth)
    assert third_send['arguments']['text'] == 'independent C'
    await _started(auth, third_send)
    await _result(auth, third_send, **_success(third['session']))
    await proxy_dispatcher.run_tick(group, lane='device')
    assert [_batch_row(group[0], batch['id'])['status'] for batch in (first, second, third)] == [
        'reconcile_hold', 'succeeded', 'succeeded']
    assert [_target_row(group[0], batch['task_id'], batch['session'])['processed_position']
            for batch in (first, second, third)] == [100, 101, 101]
    assert _execute("SELECT id::text AS id FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s "
                    "AND business_ref->>'batch_id'=%s", (group[0], proxy_prepared.SEND_KIND, str(first['id']))) == [
        {'id': original['invocation_id']}]
    assert await _claim_device(auth) is None


@pytest.mark.asyncio
async def test_stop_and_edit_while_uncertain_retains_proof_and_releases_unanswered_input(prepared):
    group, auth = prepared
    batch = _batches(group, [53])[0]
    _enrich(group, batch, extra=True)
    _execute('''UPDATE bs_wecom_proxy_batches SET input_snapshot=jsonb_set(input_snapshot,'{source_generation}','"gen-1"')
                WHERE id=%s''', (batch['id'],))
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batch, [_reply('A', [101]), _reply('B', [102])])
    await proxy_dispatcher.run_tick(group)
    send = await _claim_device(auth)
    await _started(auth, send)
    await _result(auth, send, success=False, effect='unknown', code='SEND_VERIFY_UNKNOWN',
                  data={'receipt_id': 'send-2026-12-11T06-00-00-000Z'})
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'reconcile_hold'
    assert proxy_tasks.request_stop(group[0], USER, batch['task_id'])['status'] == 'stopped'
    proxy_tasks.edit_stopped_task(group[0], USER, batch['task_id'], instruction='仅根据新口径回复')
    await proxy_dispatcher.run_tick(group)
    read = await _claim_device(auth)
    assert read['tool_name'] == 'wecom_send_status'
    await _started(auth, read)
    await _result(auth, read, success=True, effect='none', data={'send_status': 'confirmed'})
    await proxy_dispatcher.run_tick(group)
    stored = _batch_row(group[0], batch['id'])
    assert stored['status'] == 'failed' and stored['cli_error'] == proxy_prepared.REPLACED
    assert [item['inbound_msg_ids'] for item in stored['end_json']['replies']] == [[101]]
    assert stored['send_results'][0]['invocation_id'] == send['invocation_id']
    proxy_tasks.complete_start(group[0], USER, batch['task_id'], device_id=group[1], self_user_id=group[2], baselines={})
    await proxy_dispatcher.run_tick(group)
    assert await _claim_device(auth) is None
    assert _target_row(group[0], batch['task_id'], batch['session'])['processed_position'] == 100
    with pytest.raises(HTTPException) as stale:
        await _started(auth, send)
    assert stale.value.status_code == 404
    await proxy_monitor.run_tick(group)
    read = await _claim_parallel_monitor(auth)
    await _parallel_read_result(auth, read, 'wb1.fresh', 101, 102)
    assert await proxy_monitor.run_tick(group)
    fresh, = _execute('SELECT * FROM bs_wecom_proxy_batches WHERE task_id=%s AND id<>%s',
                      (batch['task_id'], batch['id']))
    assert fresh['instruction_snapshot'] == '仅根据新口径回复'
    assert [msg['msg_id'] for msg in fresh['input_snapshot']['messages']] == [102]
    await proxy_dispatcher.run_tick(group)
    _terminal(group, fresh, [_reply('按新指令回复 B', [102])])
    await proxy_dispatcher.run_tick(group)
    replacement = await _claim_device(auth)
    assert replacement['arguments']['text'] == '按新指令回复 B'
    await _started(auth, replacement)
    await _result(auth, replacement, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], fresh['id'])['status'] == 'succeeded'
    assert _target_row(group[0], batch['task_id'], batch['session'])['processed_position'] == 102


@pytest.mark.asyncio
@pytest.mark.parametrize('stop_before_terminal', [False, True])
async def test_terminal_plan_detaches_from_live_capability_and_stop_finishes(prepared, stop_before_terminal):
    group, auth = prepared
    batch = _batches(group, [54])[0]
    await proxy_dispatcher.run_tick(group)
    _execute("UPDATE local_tool_devices SET status='revoked' WHERE id=%s", (group[1],))
    if stop_before_terminal:
        assert not proxy_tasks.request_stop(group[0], USER, batch['task_id'])['stop_settled']
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group)
    stored = _batch_row(group[0], batch['id'])
    assert stored['status'] == 'pending' and stored['reply_plan']['replies'][0]['text'] == _reply()['text']
    assert _execute('SELECT id FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s',
                    (group[0], proxy_prepared.SEND_KIND)) == []
    if not stop_before_terminal:
        assert proxy_tasks.request_stop(group[0], USER, batch['task_id'])['stop_settled']
    assert proxy_tasks.get_task(group[0], USER, batch['task_id'])['status'] == 'stopped'


@pytest.mark.asyncio
async def test_unclaimed_outdated_signed_write_is_retired_without_spending_reply(prepared):
    group, auth = prepared
    batch = _batches(group, [55])[0]
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batch, [_reply()])
    await proxy_dispatcher.run_tick(group)
    stored = _batch_row(group[0], batch['id'])
    original = stored['reply_plan']['replies'][0]['invocation_id']
    _execute("UPDATE local_tool_devices SET capabilities_json='{}' WHERE id=%s", (group[1],))
    await proxy_dispatcher.run_tick(group)
    cancelled = repository.get_invocation(original, group[0])
    assert (cancelled['state'], cancelled['effect'], cancelled['error_code']) == ('cancelled', 'none', PLUGIN_CHANGED_CODE)
    assert _batch_row(group[0], batch['id'])['status'] == 'pending'
    _execute('UPDATE local_tool_devices SET capabilities_json=%s WHERE id=%s', (Json(auth['capabilities_json']), group[1]))
    await proxy_dispatcher.run_tick(group)
    send = await _claim_device(auth)
    assert send['invocation_id'] != original and send['arguments']['text'] == _reply()['text']
    await _started(auth, send)
    await _result(auth, send, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group)
    settled = _batch_row(group[0], batch['id'])
    assert settled['status'] == 'succeeded' and settled['runner_id'] == stored['runner_id']


@pytest.mark.asyncio
async def test_legacy_waiting_runner_keeps_send_authority_across_pilot_enable(prepared, monkeypatch):
    group, _ = prepared
    enabled = settings.wecom_proxy.prepared_reply_groups
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
    old = _batches(group, [71])[0]
    await proxy_dispatcher.run_tick(group)
    bound = _batch_row(group[0], old['id'])
    assert bound['runner_id'] and bound['reply_mode'] is None
    _execute("UPDATE agent_runners SET status='waiting' WHERE runner_id=%s", (bound['runner_id'],))
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], old['id'])['status'] == 'waiting'
    with get_db_connection() as conn:
        proxy_tasks.requeue_waiting_batches_in_tx(conn.cursor(), group[0], task_ids=[old['task_id']])
        conn.commit()
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', enabled)
    resume = AsyncMock()
    monkeypatch.setattr(proxy_dispatcher, '_post_resume', resume)
    await proxy_dispatcher.run_tick(group)
    resumed = _batch_row(group[0], old['id'])
    assert resumed['status'] == 'running' and resumed['reply_mode'] is None
    assert resumed['runner_id'] == bound['runner_id'] and resumed['submit_text'] == bound['submit_text']
    resume.assert_awaited_once()


@pytest.mark.asyncio
async def test_legacy_frozen_submit_remains_byte_identical_on_orphan_replay_after_enable(prepared, monkeypatch):
    group, _ = prepared
    enabled = settings.wecom_proxy.prepared_reply_groups
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
    old = _batches(group, [72])[0]
    assert proxy_dispatcher._occupy_batch(old)
    intent = await proxy_dispatcher._resolve_submit_text(_batch_row(group[0], old['id']))
    frozen = proxy_dispatcher.build_submit_body({**_batch_row(group[0], old['id']), 'device_id': group[1],
                                                'self_user_id': group[2]}, intent)
    monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', enabled)
    await proxy_dispatcher.run_tick(group)
    resumed = _batch_row(group[0], old['id'])
    assert resumed['runner_id'] and resumed['reply_mode'] is None
    stored, = _execute('SELECT input FROM agent_runners WHERE runner_id=%s', (resumed['runner_id'],))
    for key in ('text', 'prompt_augmentations', 'request_data'):
        assert stored['input'][key] == frozen[key]


@pytest.mark.asyncio
@pytest.mark.parametrize('manual_kind', ['agent_runner', None])
async def test_manual_fifo_then_scheduled_and_opening_keep_actual_device_turn(prepared, manual_kind):
    group, auth = prepared
    batches = _batches(group, [81, 82, 83])
    await proxy_dispatcher.run_tick(group)
    _terminal(group, batches[0], [_reply()])
    with get_db_connection() as conn:
        manual_id = enqueue_in_tx(conn.cursor(), group[0], USER, group[1], SEND_TEXT,
            {'session': batches[0]['session'], 'text': 'already queued manual'}, batches[0]['web_session_id'],
            business_kind=manual_kind)
        conn.commit()
    _, scheduled_targets = _plan(group)
    opening = _locator(85, account=group[2])
    _register(group[0], opening, device=group[1])
    opening_task = proxy_tasks.create_task(group[0], USER, device_id=group[1], account=group[2], self_user_id=group[2],
        title='opening', agent_id='agent-a', instruction='reply', sessions=[opening], opening_message='开场白')
    proxy_tasks.complete_start(group[0], USER, opening_task['id'], device_id=group[1],
                                self_user_id=group[2], baselines={opening: _baseline()})
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batches[2]['id'])['runner_id'], 'ready preparation must not wait for device priority turns'
    # Agent-runner calls use the ordinary FIFO, and older unbound calls retain
    # the existing NULL-kind ordering behind scheduled/opening calls.
    ordered = ([manual_id, *scheduled_targets, opening] if manual_kind else [*scheduled_targets, opening, manual_id])
    for expected in (*ordered, batches[0]['session']):
        await proxy_dispatcher.run_tick(group)
        actual = await _claim_device(auth)
        if expected == manual_id:
            assert actual['invocation_id'] == str(manual_id)
        else:
            assert actual['arguments']['session'] == expected
        await _started(auth, actual)
        await _result(auth, actual, **_success(actual['arguments']['session']))
    await proxy_dispatcher.run_tick(group)
    assert await _claim_device(auth) is None
    assert _batch_row(group[0], batches[0]['id'])['status'] == 'succeeded'


@pytest.mark.asyncio
@pytest.mark.parametrize('turn', ['prepared', 'scheduled', 'opening'])
async def test_device_turn_is_claimable_while_next_preparation_fetches_context(prepared, monkeypatch, turn):
    group, auth = prepared
    first, _, following = _batches(group, [91, 92, 93])
    await proxy_dispatcher.run_tick(group)
    _terminal(group, first, [_reply()])
    expected = _device_turn_target(group, first, turn)

    fetching, release = asyncio.Event(), asyncio.Event()

    async def fetch(_tenant, _user, _device, locator, _before):
        assert locator == following['session']
        fetching.set()
        await release.wait()
        return []

    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', fetch)
    tick = asyncio.create_task(proxy_dispatcher.run_tick(group))
    try:
        await asyncio.wait_for(fetching.wait(), 3)
        invocation = await _claim_device(auth)
        assert invocation is not None, 'ready device turn waited for another conversation\'s context'
        assert invocation['arguments']['session'] == expected
        await _started(auth, invocation)
        assert _batch_row(group[0], following['id'])['runner_id'] is None
    finally:
        release.set()
        await tick

    assert _batch_row(group[0], following['id'])['runner_id']
    actual = repository.get_invocation(invocation['invocation_id'], group[0])
    assert actual['state'] == 'running', 'preparation should not wait for completion of the admitted write'


def _device_turn_target(group, first, turn):
    if turn == 'scheduled':
        _, targets = _plan(group)
        return targets[0]
    if turn == 'opening':
        target = _locator(94, account=group[2])
        _register(group[0], target, device=group[1])
        task = proxy_tasks.create_task(group[0], USER, device_id=group[1], account=group[2], self_user_id=group[2],
            title='opening', agent_id='agent-a', instruction='reply', sessions=[target], opening_message='开场白')
        proxy_tasks.complete_start(group[0], USER, task['id'], device_id=group[1], self_user_id=group[2],
                                   baselines={target: _baseline()})
        return target
    return first['session']


@pytest.mark.asyncio
@pytest.mark.parametrize('turn', ['prepared', 'scheduled', 'opening'])
async def test_device_turn_is_claimable_while_prepared_orphan_runner_resubmits(prepared, monkeypatch, turn):
    group, auth = prepared
    first, orphan = _batches(group, [95, 96])
    original = proxy_dispatcher._submit_runner
    retrying, release = asyncio.Event(), asyncio.Event()
    submits = []

    async def submit(batch, text):
        if batch['id'] == orphan['id']:
            submits.append(proxy_dispatcher.build_submit_body(batch, text))
            if len(submits) == 1:
                raise TimeoutError('ordinary initial Runner POST timed out')
            retrying.set()
            await release.wait()
        return await original(batch, text)

    monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
    await proxy_dispatcher.run_tick(group)
    frozen = _batch_row(group[0], orphan['id'])
    assert frozen['status'] == 'running' and frozen['runner_id'] is None and frozen['submit_text']
    _terminal(group, first, [_reply()])
    expected = _device_turn_target(group, first, turn)

    tick = asyncio.create_task(proxy_dispatcher.run_tick(group))
    try:
        await asyncio.wait_for(retrying.wait(), 3)
        invocation = await _claim_device(auth)
        assert invocation is not None, 'ready device turn waited for another Runner to recover'
        assert invocation['arguments']['session'] == expected
        await _started(auth, invocation)
    finally:
        release.set()
        await tick
    assert submits[0] == submits[1]
    assert _batch_row(group[0], orphan['id'])['runner_id']
    assert repository.get_invocation(invocation['invocation_id'], group[0])['state'] == 'running'


@pytest.mark.asyncio
@pytest.mark.parametrize('prepared', [None, 'ordinary'], indirect=True)
async def test_reattaching_already_terminal_prepared_orphan_can_deliver_in_same_turn(prepared, monkeypatch):
    group, auth = prepared
    batch = _batches(group, [99])[0]
    if not settings.wecom_proxy.prepared_reply_groups:
        _with_image(group, batch)
    original = proxy_dispatcher._submit_runner
    submitted = []

    async def submit(row, text):
        accepted = await original(row, text)
        submitted.append(accepted['runner']['runner_id'])
        if len(submitted) == 1:
            raise TimeoutError('accepted Runner response was lost')
        return accepted

    monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
    await proxy_dispatcher.run_tick(group)
    frozen = _batch_row(group[0], batch['id'])
    assert frozen['runner_id'] is None
    owned = ExecutionRepository().acquire('terminal-orphan-fixture', 120)
    assert owned['runner_id'] == submitted[0]
    _finish_owned(frozen, owned, [_reply()])

    # There is no further timer/notification between recovery and the new claim.
    await proxy_dispatcher.run_tick(group)
    assert submitted == [submitted[0], submitted[0]]
    operation = await _claim_device(auth)
    assert operation['arguments']['session'] == batch['session']
    await _started(auth, operation)
    await _result(auth, operation, **_success(batch['session']))
    await proxy_dispatcher.run_tick(group)
    assert _batch_row(group[0], batch['id'])['status'] == 'succeeded'


@pytest.mark.asyncio
@pytest.mark.parametrize('waiting_on', ['context', 'orphan'])
async def test_real_scheduler_claims_second_ready_reply_while_a_prepare_waits(prepared, monkeypatch, waiting_on):
    group, auth = prepared
    first, second, following = _batches(group, [91, 92, 93])
    await proxy_dispatcher.run_tick(group)
    _terminal(group, first, [_reply('first')])
    _terminal(group, second, [_reply('second')])
    entered, release = Event(), Event()

    async def block():
        entered.set()
        assert await asyncio.to_thread(release.wait, 9)

    if waiting_on == 'context':
        async def fetch(_tenant, _user, _device, session, _before):
            assert session == following['session']
            await block()
            return []

        monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', fetch)
    else:
        original = proxy_dispatcher._submit_runner
        first_attempt = True

        async def submit(batch, text):
            nonlocal first_attempt
            assert batch['id'] == following['id']
            if first_attempt:
                first_attempt = False
                raise TimeoutError('ordinary initial Runner POST timed out')
            await block()
            return await original(batch, text)

        monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
        await proxy_dispatcher.run_tick(group)
        assert _batch_row(group[0], following['id'])['runner_id'] is None

    async def claim_promptly():
        deadline = monotonic() + 2
        invocation = await _claim_device(auth)
        while invocation is None and monotonic() < deadline:
            await asyncio.sleep(.02)
            invocation = await _claim_device(auth)
        return invocation

    manager = ScheduledTaskManager()
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group])
    monkeypatch.setattr(manager, '_register_system_jobs', lambda: None)
    manager._start_scheduler_locked()
    try:
        manager._scheduler.pause()
        manager._refresh_wecom_proxy_group_jobs()
        manager._scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(group)).pause()
        manager._scheduler.resume()
        assert await asyncio.to_thread(entered.wait, 3)
        first_write = await claim_promptly()
        assert first_write is not None, 'first ready write waited for an unrelated preparation job'
        assert first_write['arguments']['text'] == 'first'
        await _started(auth, first_write)
        await _result(auth, first_write, **_success(first['session']))
        # This is the same registered scheduler wake called by the Redis
        # receipt subscriber after the protocol's signed result is accepted.
        manager._wake_wecom_proxy_dispatch(group)
        second_write = await claim_promptly()
        assert second_write is not None, 'second ready write waited for an unrelated preparation job'
        assert second_write['arguments']['text'] == 'second' and not release.is_set()
        await _started(auth, second_write)
        await _result(auth, second_write, **_success(second['session']))
    finally:
        release.set()
        await asyncio.to_thread(manager.shutdown)


@pytest.mark.asyncio
@pytest.mark.parametrize('run', range(4))
@pytest.mark.parametrize('mode', ['p24', 'p28'])
@pytest.mark.parametrize('model_ms,device_ms', [(40,100), (160,80)], ids=['device-bound', 'model-bound'])
async def test_same_model_and_serial_device_comparison(prepared, monkeypatch, request, mode, run, model_ms, device_ms):
    """Both paths receive the same ten inputs, model delays and signed desktop-result gates."""
    group, auth = prepared
    if mode == 'p24':
        monkeypatch.setattr(settings.wecom_proxy, 'prepared_reply_groups', [])
    batches = _batches(group, range(1, 11))
    by_session = {batch['session']: batch for batch in batches}
    manager = ScheduledTaskManager()
    manager._scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    manager._scheduler.start(paused=True)  # The fixture advances both jobs explicitly at the same events.
    request.addfinalizer(manager.shutdown)
    manager._refresh_wecom_proxy_group_jobs()
    model_delay, write_delay = model_ms / 1000, device_ms / 1000
    pending_models, receipt_times, generation_times, finished = [], [], [], set()
    owned_by_session, device_work = {}, None
    start = monotonic()

    async def dispatch():
        await asyncio.to_thread(manager._run_wecom_proxy_dispatch, group)
        if mode == 'p28':
            await asyncio.to_thread(manager._run_wecom_proxy_prepare, group)

    execution = ExecutionRepository()
    await dispatch()
    while len(finished) < len(batches):
        assert monotonic() - start < 20, 'the group did not drain under the controlled workload'
        while (owned := execution.acquire('p28-ab-fixture', 120)) is not None:
            session = owned['session_id']
            batch = next(item for item in batches if item['web_session_id'] == session)
            owned_by_session[batch['session']] = owned
            generation_times.append(monotonic() - start)
            pending_models.append((monotonic() + model_delay, batch))

        if device_work is None and (invocation := await _claim_device(auth)) is not None:
            await _started(auth, invocation)
            device_work = (monotonic() + write_delay, invocation)
            assert len(_execute("SELECT id FROM local_tool_invocations WHERE tenant_id=%s AND state='running'", (group[0],))) == 1

        if not pending_models and device_work is None:
            await dispatch()
            continue
        next_event = min([at for at, _ in pending_models] + ([device_work[0]] if device_work else []))
        await asyncio.sleep(max(0, next_event - monotonic()))
        due_models = [item for item in pending_models if item[0] <= monotonic()]
        for item in due_models:
            _, batch = item
            pending_models.remove(item)
            owned = owned_by_session[batch['session']]
            if mode == 'p28':
                _finish_owned(batch, owned, [_reply()])
            else:
                with get_db_connection() as conn:
                    enqueue_in_tx(conn.cursor(), group[0], USER, group[1], SEND_TEXT,
                        {'session': batch['session'], 'text': _reply()['text']}, batch['web_session_id'],
                        business_kind='agent_runner', business_ref={'runner_id': owned['runner_id']})
                    conn.commit()

        if device_work and device_work[0] <= monotonic():
            _, invocation = device_work
            session = invocation['arguments']['session']
            await _result(auth, invocation, **_success(session))
            receipt_times.append(monotonic() - start)
            if mode == 'p24':
                _finish_owned(by_session[session], owned_by_session[session], [_reply()])
            assert session not in finished
            finished.add(session)
            device_work = None
        await dispatch()

    assert len(generation_times) == len(receipt_times) == 10
    if mode == 'p28':
        assert generation_times[2] < receipt_times[0]
    else:
        assert generation_times[2] >= receipt_times[0]
    assert all(_batch_row(group[0], batch['id'])['status'] == 'succeeded' for batch in batches)
    print(f'P28 comparison {mode} round={run + 1} model_ms={model_ms} device_ms={device_ms} '
          f'third_prepare_s={generation_times[2]:.4f} first_receipt_s={receipt_times[0]:.4f} '
          f'all_receipts_s={receipt_times[-1]:.4f}')
