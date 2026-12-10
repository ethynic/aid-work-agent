"""Prioritize committed inbound monitor receipts without replacing the poll."""

import asyncio
import json
import threading
from datetime import datetime, timedelta
from queue import Empty, Queue
from unittest.mock import Mock

import pytest

from src.config.settings import settings
from src.core.redis_client import redis_client
from src.local_tools import api as runtime, repository
from src.wecom_conversation import proxy_monitor, proxy_tasks

from .test_proxy_tasks_service import USER, _baseline, _locator
from .test_scheduled_delivery import (
    _claim_parallel_monitor, _execute, _result, _start_parallel_monitor, scheduled,
)


_SPAWN_RESULT_CALLBACK = runtime._spawn_result_callback


def _read_data(group, locator):
    return {'self_user_id': group[2], 'source_generation': _baseline()['generation'],
            'cursor': 'wb1.read', 'has_more': False,
            'sessions': [{'session': locator, 'messages': [{'msg_id': 101, 'side': 'peer', 'text': 'fixture'}]}]}


async def _submit_receipt(auth, invocation, data, *, success=True):
    await _result(auth, invocation, success=success, effect='none', data=data)
    if runtime._result_callback_tasks:
        await asyncio.gather(*runtime._result_callback_tasks)


@pytest.mark.asyncio
@pytest.mark.parametrize('late', [False, True])
async def test_runtime_receipt_hints_current_group_after_commit_and_ignores_replays_after_consumption(
        scheduled, monkeypatch, late):
    monkeypatch.setattr(settings.redis, 'enabled', True)
    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    assert await proxy_monitor.run_tick(group) is False
    invocation = await _claim_parallel_monitor(auth)
    if late:
        _execute("UPDATE local_tool_invocations SET lease_expires_at=NOW()-INTERVAL '1 second' WHERE id=%s",
                 (invocation['invocation_id'],))
        repository.expire_stale_claims()
    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    published = []

    def record(channel, payload):
        persisted, = _execute('SELECT state,result_json FROM local_tool_invocations WHERE id=%s AND tenant_id=%s',
                              (invocation['invocation_id'], group[0]))
        assert persisted['state'] == ('unknown' if late else 'succeeded')
        assert repository.observed_invocation(persisted)['state'] == 'succeeded'
        published.append((channel, json.loads(payload)))

    monkeypatch.setattr(redis_client, 'publish', record)
    data = _read_data(group, locator)
    await _submit_receipt(auth, invocation, data)
    assert published == [(redis_client.make_key('wecom_proxy_monitor_wake', str(settings.redis.db)), list(group))]
    await _submit_receipt(auth, invocation, data)  # ACK 重投早于消费
    assert await proxy_monitor.run_tick(group) is True
    handled = list(published)
    await _submit_receipt(auth, invocation, data)  # 已消费的旧回执不再唤醒
    assert published == handled
    assert await proxy_monitor.run_tick(group) is False
    batches = _execute('SELECT batch_end_msg_id FROM bs_wecom_proxy_batches WHERE task_id=%s AND tenant_id=%s',
                       (task['id'], group[0]))
    assert [batch['batch_end_msg_id'] for batch in batches] == [101]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['empty', 'own', 'system', 'old_position', 'other_session',
                                  'other_account', 'other_generation', 'failure', 'stopped',
                                  'baseline', 'observation', 'redis_disabled'])
async def test_no_wake_for_receipt_without_current_inbound_work(scheduled, monkeypatch, case):
    from src.db.database import get_db_connection

    monkeypatch.setattr(settings.redis, 'enabled', case != 'redis_disabled')
    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    if case == 'baseline':
        _execute("""UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason='TIMEOUT',
                           wb1_cursor=NULL WHERE task_id=%s AND tenant_id=%s""", (task['id'], group[0]))
    elif case == 'observation':
        with get_db_connection() as conn:
            cursor = conn.cursor()
            batch_id = proxy_tasks.create_batch_in_tx(
                cursor, group[0], USER, task_id=task['id'], session=locator,
                batch_end_msg_id=100, input_snapshot=None, agent_id='agent-a',
                instruction_snapshot='reply', web_session_id='wecom_proxy_fixture')['id']
            proxy_tasks.transition_batch_in_tx(cursor, group[0], batch_id, 'running')
            proxy_tasks.transition_batch_in_tx(cursor, group[0], batch_id, 'reconcile_hold')
            conn.commit()
    await proxy_monitor.run_tick(group)
    invocation = await _claim_parallel_monitor(auth)
    if case in ('baseline', 'observation'):
        row, = _execute('SELECT business_ref FROM local_tool_invocations WHERE id=%s',
                        (invocation['invocation_id'],))
        assert row['business_ref']['monitor_purpose'] == case
    if case == 'stopped':
        assert proxy_tasks.request_stop(group[0], USER, task['id'])['stop_settled']

    data = _read_data(group, locator)
    session = data['sessions'][0]
    if case == 'empty':
        session['messages'] = []
    elif case == 'own':
        session['messages'][0]['side'] = 'self'
    elif case == 'system':
        session['messages'][0]['system'] = True
    elif case == 'old_position':
        session['messages'][0]['msg_id'] = _baseline()['watermark']
    elif case == 'other_session':
        session['session'] = _locator(4)
    elif case == 'other_account':
        data['self_user_id'] = 'wrong'
    elif case == 'other_generation':
        data['source_generation'] = 'wrong'
    publish = Mock()
    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    monkeypatch.setattr(redis_client, 'publish', publish)
    await _submit_receipt(auth, invocation, data, success=case != 'failure')
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_publish_error_does_not_delay_archival_or_break_poll_fallback(scheduled, monkeypatch):
    from src.wecom_conversation import logsink

    monkeypatch.setattr(settings.redis, 'enabled', True)
    group, auth = scheduled
    locator = _locator(3)
    _start_parallel_monitor(scheduled, [locator])
    assert await proxy_monitor.run_tick(group) is False
    invocation = await _claim_parallel_monitor(auth)
    started = threading.Event()
    release = threading.Event()
    archived = asyncio.Event()

    def publish(*_args):
        started.set()
        assert release.wait(5)
        raise ConnectionError('isolated broker failure')

    async def archive(_row):
        archived.set()

    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    monkeypatch.setattr(redis_client, 'publish', publish)
    monkeypatch.setattr(logsink, '_handle_read', archive)
    try:
        pending = asyncio.create_task(_submit_receipt(auth, invocation, _read_data(group, locator)))
        assert await asyncio.to_thread(started.wait, 3)
        await asyncio.wait_for(archived.wait(), timeout=3)
        assert not pending.done()
    finally:
        release.set()
        await pending
    assert await proxy_monitor.run_tick(group) is True


def test_listener_resubscribes_after_failure_and_only_passes_valid_group_hint(monkeypatch):
    from src.wecom_conversation.monitor_wake import start_monitor_wake_listener

    class Subscription:
        def __init__(self, messages):
            self.closed = threading.Event()
            self.inbox = Queue()
            for message in messages:
                self.inbox.put(message)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.closed.set()

        def subscribe(self, channel):
            assert channel == redis_client.make_key('wecom_proxy_monitor_wake', str(settings.redis.db))

        def get_message(self, *, ignore_subscribe_messages, timeout):
            try:
                message = self.inbox.get(timeout=timeout)
            except Empty:
                return None
            if isinstance(message, Exception):
                raise message
            return {'type': 'message', 'data': message}

    group = ('tenant', 'device', 'account')
    first = Subscription([ConnectionError('lost broker')])
    second = Subscription(['invalid', '["tenant", "device", 3]', json.dumps(group)])
    next_subscription = iter((first, second))
    handled = threading.Event()
    received = []

    def wake(key):
        received.append(key)
        handled.set()

    if not settings.redis.enabled:
        assert start_monitor_wake_listener(wake) is None
    monkeypatch.setattr(settings.redis, 'enabled', True)
    monkeypatch.setattr(redis_client, 'subscribe', lambda _channel: next(next_subscription))
    listener = start_monitor_wake_listener(wake)
    try:
        assert first.closed.wait(2)
        assert handled.wait(8), 'listener never recovered after losing its first subscription'
        assert received == [group]
    finally:
        listener.stop()
    assert second.closed.is_set()


def test_listener_stop_does_not_wait_for_blocked_redis_reconnect(monkeypatch):
    from src.wecom_conversation.monitor_wake import start_monitor_wake_listener

    reconnecting = threading.Event()
    release = threading.Event()
    stopped = threading.Event()
    subscribe = Mock(return_value=None)
    wake = Mock()

    def reconnect():
        reconnecting.set()
        assert release.wait(8)
        return True

    def stop_listener():
        listener.stop()
        stopped.set()

    monkeypatch.setattr(settings.redis, 'enabled', True)
    monkeypatch.setattr(redis_client, 'subscribe', subscribe)
    monkeypatch.setattr(redis_client, 'is_available', reconnect)
    listener = start_monitor_wake_listener(wake)
    stopper = threading.Thread(target=stop_listener, daemon=True)
    try:
        assert reconnecting.wait(2)
        stopper.start()
        assert stopped.wait(3), 'shutdown must continue while Redis reconnect is blocked'
    finally:
        release.set()
        listener._thread.join(3)
        if stopper.ident is not None:
            stopper.join(3)
    assert not listener._thread.is_alive()
    subscribe.assert_called_once()
    wake.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('overlap', [False, True])
async def test_real_redis_hints_existing_monitor_and_preserves_poll_during_active_tick(
        scheduled, monkeypatch, overlap):
    if not settings.redis.enabled:
        pytest.skip('real Redis must be explicitly enabled for this test')

    from apscheduler.events import EVENT_JOB_MAX_INSTANCES
    from apscheduler.schedulers.background import BackgroundScheduler
    from redis import Redis

    from src.scheduler.manager import ScheduledTaskManager

    group, auth = scheduled
    locator = _locator(3)
    task = _start_parallel_monitor(scheduled, [locator])
    other = (*group[:2], 'other-account')
    manager = ScheduledTaskManager()
    scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    start_scheduler = scheduler.start
    monkeypatch.setattr(scheduler, 'start', lambda: start_scheduler(paused=True))
    monkeypatch.setattr('src.scheduler.manager.BackgroundScheduler', lambda **kwargs: scheduler)
    monkeypatch.setattr(manager, '_register_system_jobs', manager._refresh_wecom_proxy_group_jobs)
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group, other])
    monkeypatch.setattr(runtime, '_spawn_result_callback', _SPAWN_RESULT_CALLBACK)
    first_read_ready = threading.Event()
    release = threading.Event()
    skipped = threading.Event()
    consumed = threading.Event()
    received = threading.Event()
    received_groups = []
    ticks = []
    run_tick = proxy_monitor.run_tick

    async def observed_tick(key):
        ticks.append(key)
        result = await run_tick(key)
        if overlap and len(ticks) == 1:
            first_read_ready.set()
            await asyncio.to_thread(release.wait, 8)
        if result:
            consumed.set()
        return result

    monkeypatch.setattr(proxy_monitor, 'run_tick', observed_tick)
    channel = redis_client.make_key('wecom_proxy_monitor_wake', str(settings.redis.db))
    broker = Redis(host=settings.redis.host, port=settings.redis.port, db=settings.redis.db,
                   password=settings.redis.password, ssl=settings.redis.ssl, decode_responses=True)
    manager.start()
    try:
        assert manager._wecom_monitor_wake is not None
        wake = manager._wecom_monitor_wake._wake

        def observe_wake(key):
            wake(key)
            received_groups.append(key)
            if len(received_groups) == 2:
                received.set()

        monkeypatch.setattr(manager._wecom_monitor_wake, '_wake', observe_wake)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 4
        while broker.pubsub_numsub(channel) != [(channel, 1)]:
            assert loop.time() < deadline, 'group owner never subscribed'
            await asyncio.sleep(0.02)

        future = datetime.now(scheduler.timezone) + timedelta(seconds=30)
        for job in scheduler.get_jobs():
            if 'dispatch:' in job.id:
                job.pause()
            else:
                job.modify(next_run_time=future)
        monitor = scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(group))
        other_monitor = scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(other))
        other_db_channel = redis_client.make_key('wecom_proxy_monitor_wake', str(settings.redis.db + 1))
        assert broker.publish(other_db_channel, json.dumps(group)) == 0
        assert monitor.next_run_time == future
        scheduler.add_listener(lambda event: skipped.set() if event.job_id == monitor.id else None,
                               EVENT_JOB_MAX_INSTANCES)
        if overlap:
            first_due = datetime.now(scheduler.timezone) - timedelta(seconds=6)
            original_next = first_due + timedelta(seconds=10)
            monitor.modify(next_run_time=first_due, misfire_grace_time=300)
            scheduler.resume()
            assert await asyncio.to_thread(first_read_ready.wait, 3)
            assert scheduler.get_job(monitor.id).next_run_time == original_next
        else:
            assert await run_tick(group) is False
            scheduler.resume()

        invocation = await _claim_parallel_monitor(auth)
        data = _read_data(group, locator)
        await asyncio.gather(_submit_receipt(auth, invocation, data), _submit_receipt(auth, invocation, data))
        if overlap:
            assert await asyncio.to_thread(received.wait, 3)
            assert received_groups == [group, group]
            assert scheduler.get_job(monitor.id).next_run_time == original_next
            assert not skipped.is_set()
            assert ticks == [group] and not consumed.is_set()
            release.set()
        assert await asyncio.to_thread(consumed.wait, 6 if overlap else 3)
        assert ticks == [group] * (2 if overlap else 1)
        assert other_monitor.next_run_time == future
        remaining, = _execute('SELECT COUNT(*) AS count FROM bs_wecom_proxy_batches WHERE task_id=%s AND tenant_id=%s',
                              (task['id'], group[0]))
        assert remaining['count'] == 1
    finally:
        release.set()
        manager.shutdown()
        try:
            assert broker.pubsub_numsub(channel) == [(channel, 0)]
        finally:
            broker.close()
