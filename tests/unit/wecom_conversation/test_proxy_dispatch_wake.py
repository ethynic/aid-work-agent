import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

from apscheduler.schedulers.background import BackgroundScheduler
import pytest

from src.config.settings import settings
from src.core.agent_engine.contracts import CheckpointFailure, Identity
from src.core.redis_client import redis_client
from src.db.database import get_db_connection
from src.scheduler.manager import ScheduledTaskManager
from src.services.agent_runner.contracts import Principal, RunnerSubmit
from src.services.agent_runner.event_repository import EventRepository
from src.services.agent_runner.execution_repository import ExecutionRepository
from src.services.agent_runner.finalizer import RunnerFinalizer
from src.services.agent_runner.ownership import Attempt
from src.services.agent_runner.repository import RunnerRepository
from src.wecom_conversation import monitor_wake, proxy_dispatcher, proxy_monitor, proxy_tasks

from .test_proxy_dispatcher import USER
from .test_proxy_reply_slots import _batches, _statuses, pilot  # noqa: F401
from .test_scheduled_delivery import _execute, scheduled  # noqa: F401


def _submit(group, batch, submit_text=None, *, source='wecom_proxy'):
    principal = Principal(
        Identity(group[0], USER, batch['web_session_id'], source, 'web'),
        'system', 'wecom_proxy', 'wecom_proxy')
    request = RunnerSubmit.model_validate(proxy_dispatcher.build_submit_body(
        {**batch, 'device_id': group[1]}, submit_text))
    row, _ = RunnerRepository().submit(principal, request, 'fixture-profile')
    return row, principal


def _occupy(group, batch):
    with get_db_connection() as conn:
        proxy_tasks.start_batch_in_tx(conn.cursor(), group[0], batch['id'])
        conn.commit()


def _stage_completion(batch, runner_id):
    execution = ExecutionRepository()
    owned = execution.acquire('p26-wake-fixture', 60)
    assert owned['runner_id'] == runner_id
    attempt = Attempt(runner_id, owned['worker_id'], owned['attempt'])
    output = json.dumps({
        'schema_version': 1, 'batch_id': str(batch['id']), 'task_id': str(batch['task_id']),
        'session': batch['session'], 'batch_end_msg_id': batch['batch_end_msg_id'],
        'needs_reply': False, 'replies': [], 'unanswered': []})
    execution.stage_finalization(attempt, owned['revision'], {},
        {'status': 'completed', 'output': output, 'messages': []}, owned['public_snapshot'])
    return attempt


@pytest.mark.parametrize('kind,module', [('dispatch', proxy_dispatcher), ('monitor', proxy_monitor)])
def test_terminal_hint_rearms_group_once_after_busy_tick(monkeypatch, kind, module):
    """A terminal observed after the first tick's snapshot must not wait for the poll."""
    manager = ScheduledTaskManager()
    scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    group = ('tenant', 'device', 'account')
    other = ('tenant', 'other-device', 'account')
    monkeypatch.setattr('src.scheduler.manager.BackgroundScheduler', lambda **_kwargs: scheduler)
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group, other])
    monkeypatch.setattr(manager, '_register_system_jobs', lambda: None)

    busy, release, followed = Event(), Event(), Event()
    calls = []

    async def tick(key, *, defer_idle=None, **kwargs):
        if kind == 'monitor' and kwargs.get('receipt_wake'):
            assert callable(defer_idle)
        calls.append((key, kwargs))
        if len(calls) == 1:
            busy.set()
            assert release.wait(5)
        else:
            followed.set()

    monkeypatch.setattr(module, 'run_tick', tick)
    manager._start_scheduler_locked()
    try:
        scheduler.pause()
        manager._refresh_wecom_proxy_group_jobs()
        later = datetime.now(scheduler.timezone) + timedelta(seconds=30)
        group_job = scheduler.get_job(f'job_system_wecom_proxy_{kind}:' + ':'.join(group))
        other_job = scheduler.get_job(f'job_system_wecom_proxy_{kind}:' + ':'.join(other))
        for job in scheduler.get_jobs():
            job.modify(next_run_time=later)
        group_job.modify(next_run_time=datetime.now(scheduler.timezone))
        scheduler.resume()
        assert busy.wait(3)
        wake = manager._wake_wecom_proxy_dispatch if kind == 'dispatch' else manager._wake_wecom_proxy_batch_monitor
        wake(group)
        wake(group)
        assert calls == [(group, {})]
        release.set()
        assert followed.wait(2), 'terminal hint lost until the 10-second fallback'
        assert calls == [(group, {}), (group, {'receipt_wake': True} if kind == 'monitor' else {})]
        assert other_job.next_run_time == later
    finally:
        release.set()
        manager.shutdown()


@pytest.mark.parametrize('case', ['idle', 'earlier', 'receipt', 'timer_error'])
def test_empty_monitor_delay_only_advances_the_released_job(monkeypatch, case):
    manager = ScheduledTaskManager()
    scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    group = ('tenant', 'device', 'account')
    manager._scheduler = scheduler
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group])
    scheduler.start(paused=True)
    try:
        manager._refresh_wecom_proxy_group_jobs()
        job = scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(group))
        manager._wake_wecom_proxy_batch_monitor(group)
        now = datetime.now(scheduler.timezone)
        original = now + timedelta(seconds=.25 if case == 'earlier' else 10)
        job.modify(next_run_time=original)

        async def tick(key, *, receipt_wake, defer_idle):
            assert key == group and receipt_wake and defer_idle(2)
            if case == 'receipt':
                manager._wake_wecom_proxy_batch_monitor(group)

        monkeypatch.setattr(proxy_monitor, 'run_tick', tick)
        result = manager._run_wecom_proxy_monitor(group)
        assert job.next_run_time == original  # Job slot can still be occupied.
        if case == 'timer_error':
            modify = type(job).modify

            def fail_delayed(self, *, next_run_time):
                if next_run_time > datetime.now(scheduler.timezone):
                    raise RuntimeError('timer unavailable')
                return modify(self, next_run_time=next_run_time)

            monkeypatch.setattr(type(job), 'modify', fail_delayed)
        manager._after_wecom_proxy_job(SimpleNamespace(job_id=job.id, retval=result))
        if case in ('receipt', 'timer_error'):
            assert job.next_run_time <= datetime.now(scheduler.timezone)
        elif case == 'earlier':
            assert job.next_run_time == original
        else:
            assert now + timedelta(seconds=2) <= job.next_run_time < now + timedelta(seconds=3)
    finally:
        scheduler.shutdown()


def test_p27_receipt_built_batch_rearms_busy_dispatch(monkeypatch):
    manager = ScheduledTaskManager()
    scheduler = BackgroundScheduler(timezone='Asia/Shanghai')
    group = ('tenant', 'device', 'account')
    monkeypatch.setattr('src.scheduler.manager.BackgroundScheduler', lambda **_kwargs: scheduler)
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group])
    monkeypatch.setattr(manager, '_register_system_jobs', lambda: None)

    busy, release, pending, followed = Event(), Event(), Event(), Event()
    dispatches = []

    async def dispatch(key):
        dispatches.append(key)
        if len(dispatches) == 1:
            busy.set()
            assert release.wait(5)
        else:
            followed.set()

    async def monitor(key, *, receipt_wake=False, defer_idle=None):
        assert key == group and receipt_wake
        return True

    original_wake = manager._wake_wecom_proxy_dispatch

    def record_wake(key):
        original_wake(key)
        pending.set()

    monkeypatch.setattr(proxy_dispatcher, 'run_tick', dispatch)
    monkeypatch.setattr(proxy_monitor, 'run_tick', monitor)
    monkeypatch.setattr(manager, '_wake_wecom_proxy_dispatch', record_wake)
    manager._start_scheduler_locked()
    try:
        scheduler.pause()
        manager._refresh_wecom_proxy_group_jobs()
        later = datetime.now(scheduler.timezone) + timedelta(seconds=30)
        for job in scheduler.get_jobs():
            job.modify(next_run_time=later)
        job = scheduler.get_job('job_system_wecom_proxy_dispatch:' + ':'.join(group))
        job.modify(next_run_time=datetime.now(scheduler.timezone))
        scheduler.resume()
        assert busy.wait(3)
        manager._wake_wecom_proxy_batch_monitor(group)
        assert pending.wait(3)
        assert dispatches == [group]
        release.set()
        assert followed.wait(2), 'P27 batch dispatch waited for fallback poll'
        assert dispatches == [group, group]
    finally:
        release.set()
        manager.shutdown()


@pytest.mark.parametrize('transition', [
    'completed', 'terminal_failure', 'queued_cancel', 'rollback', 'other_source', 'broker_failure'])
def test_runner_terminal_hint_observes_only_committed_owned_proxy_transition(
        scheduled, monkeypatch, transition):
    group, _auth = scheduled
    batch, = _batches(group, [1])
    _occupy(group, batch)
    row, principal = _submit(group, batch, source='chat' if transition == 'other_source' else 'wecom_proxy')
    runner_id = row['runner_id']
    observed = []

    def publish(channel, payload):
        saved = RunnerRepository().get(runner_id)
        observed.append((channel, tuple(json.loads(payload)), saved['status']))
        if transition == 'broker_failure':
            raise ConnectionError('broker unavailable')
        return 1

    monkeypatch.setattr(settings.redis, 'enabled', True)
    monkeypatch.setattr(redis_client, 'publish', publish)
    repo = RunnerRepository()
    if transition in ('queued_cancel', 'other_source'):
        repo.cancel(principal, runner_id)
        repo.cancel(principal, runner_id)  # A repeated committed cancel is not a second transition.
        expected = 'cancelled' if transition == 'queued_cancel' else None
    else:
        proxy_dispatcher._record_runner_id(group[0], batch['id'], runner_id)
        attempt = _stage_completion(batch, runner_id)
        finalizer = RunnerFinalizer()
        if transition == 'rollback':
            def reject_terminal(*_args, **_kwargs):
                raise CheckpointFailure('fixture terminal event failure')

            monkeypatch.setattr(EventRepository, 'notify_in_tx', reject_terminal)
            with pytest.raises(CheckpointFailure, match='fixture terminal event failure'):
                finalizer.finalize(attempt)
            assert repo.get(runner_id)['status'] == 'finalizing'
            expected = None
        elif transition == 'terminal_failure':
            finalizer.finalize_failed(attempt, CheckpointFailure('transient fixture'))
            assert not observed
            finalizer.finalize_failed(attempt, CheckpointFailure('FINALIZE_SESSION_OWNER_CHANGED'))
            expected = 'failed'
        else:
            finalizer.finalize(attempt)
            finalizer.settle_pending_usage(runner_id)  # A billing-only commit must not wake again.
            expected = 'completed'
    assert observed == ([(monitor_wake._dispatch_channel(), group, expected)] if expected else [])


def test_stale_terminal_cannot_wake_new_retry_or_a_differently_owned_batch(scheduled, monkeypatch):
    group, _auth = scheduled
    batch, = _batches(group, [1])
    _occupy(group, batch)
    row, _principal = _submit(group, batch)
    monkeypatch.setattr(settings.redis, 'enabled', True)
    publishes = []
    monkeypatch.setattr(redis_client, 'publish', lambda *args: publishes.append(args))
    for mismatch in ({'user_id': 'other-user'}, {'tenant_id': 'other-tenant'},
                     {'session_id': 'other-session'}, {'service_id': 'other-service'}):
        monitor_wake.publish_runner_terminal({**row, **mismatch}, get_db_connection)
    proxy_dispatcher._record_runner_id(group[0], batch['id'], 'another-runner')
    monitor_wake.publish_runner_terminal(row, get_db_connection)
    _execute('UPDATE bs_wecom_proxy_batches SET runner_id=NULL,retry_count=1 WHERE id=%s', (batch['id'],))
    monitor_wake.publish_runner_terminal(row, get_db_connection)
    assert not publishes


@pytest.mark.asyncio
async def test_terminal_before_runner_binding_is_adjudicated_after_idempotent_resubmit(scheduled, monkeypatch):
    group, _auth = scheduled
    lead, following = _batches(group, [1, 2])
    _occupy(group, lead)
    active_lead = next(batch for batch in proxy_dispatcher._load_active_batches(group)
                       if batch['id'] == lead['id'])
    text = await proxy_dispatcher._resolve_submit_text(active_lead)
    row, _principal = _submit(group, active_lead, text)
    attempt = _stage_completion(active_lead, row['runner_id'])
    monkeypatch.setattr(settings.redis, 'enabled', True)
    publications = []
    monkeypatch.setattr(redis_client, 'publish', lambda *args: publications.append(args))
    RunnerFinalizer().finalize(attempt)
    assert proxy_tasks.get_batch(group[0], lead['id'])['runner_id'] is None
    assert publications == [(monitor_wake._dispatch_channel(), json.dumps(group))]

    async def submit(batch, submit_text):
        received, _principal = await asyncio.to_thread(_submit, group, batch, submit_text)
        if batch['id'] == lead['id']:
            assert received['runner_id'] == row['runner_id']
        return {'runner': received}

    monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
    monkeypatch.setattr(proxy_dispatcher, '_agent_allowed', AsyncMock(return_value=True))
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', AsyncMock(return_value=[]))
    await proxy_dispatcher.run_tick(group)

    assert _statuses(group, [lead, following]) == ['succeeded', 'running']
    assert proxy_tasks.get_batch(group[0], lead['id'])['runner_id'] == row['runner_id']


@pytest.mark.parametrize('enable_hint', [False, True], ids=['poll-only', 'terminal-wake'])
@pytest.mark.parametrize('slots', [1, 2])
def test_real_redis_terminal_during_dispatch_advances_full_group(pilot, monkeypatch, enable_hint, slots):
    if not settings.redis.enabled:
        pytest.skip('real Redis must be explicitly enabled for this test')
    group, _auth = pilot
    if slots == 1:
        monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [])
    if not enable_hint:
        monkeypatch.setattr(monitor_wake, 'publish_runner_terminal', lambda *_args: None)
    lead, *others, following = _batches(group, list(range(1, slots + 2)))
    _occupy(group, lead)
    lead_row, _ = _submit(group, lead)
    lead_id = lead_row['runner_id']
    proxy_dispatcher._record_runner_id(group[0], lead['id'], lead_id)
    attempt = _stage_completion(lead, lead_id)
    for occupied in others:
        _occupy(group, occupied)
        occupied_row, _ = _submit(group, occupied)
        proxy_dispatcher._record_runner_id(group[0], occupied['id'], occupied_row['runner_id'])

    async def submit(batch, submit_text):
        row, _principal = await asyncio.to_thread(_submit, group, batch, submit_text)
        return {'runner': row}

    monkeypatch.setattr(proxy_dispatcher, '_submit_runner', submit)
    monkeypatch.setattr(proxy_dispatcher, '_agent_allowed', AsyncMock(return_value=True))
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', AsyncMock(return_value=[]))

    sampled, leave, delivered, following_bound = Event(), Event(), Event(), Event()
    original_load = proxy_dispatcher._load_runner_states
    original_record = proxy_dispatcher._record_runner_id

    def load(*args):
        result = original_load(*args)
        if not sampled.is_set():
            assert result[lead_id]['status'] == 'finalizing'
            assert len(result) == slots
            sampled.set()
            assert leave.wait(8)
        return result

    def record(tenant_id, batch_id, runner_id):
        original_record(tenant_id, batch_id, runner_id)
        if batch_id == following['id']:
            following_bound.set()

    manager = ScheduledTaskManager()
    original_wake = manager._wake_wecom_proxy_dispatch

    def wake(key):
        original_wake(key)
        if key == group:
            delivered.set()

    monkeypatch.setattr(proxy_dispatcher, '_load_runner_states', load)
    monkeypatch.setattr(proxy_dispatcher, '_record_runner_id', record)
    monkeypatch.setattr(manager, '_wake_wecom_proxy_dispatch', wake)
    monkeypatch.setattr(manager, '_load_wecom_proxy_groups', lambda: [group])
    monkeypatch.setattr(manager, '_register_system_jobs', lambda: None)
    manager._start_scheduler_locked()
    try:
        # Wait for Redis to report the subscription before committing terminal state.
        from redis import Redis
        from time import monotonic, sleep
        broker = Redis(host=settings.redis.host, port=settings.redis.port, db=settings.redis.db,
                       password=settings.redis.password, ssl=settings.redis.ssl, decode_responses=True)
        try:
            deadline = monotonic() + 5
            expected = [(monitor_wake._dispatch_channel(), 1)]
            while broker.pubsub_numsub(monitor_wake._dispatch_channel()) != expected:
                assert monotonic() < deadline, 'dispatch subscription not ready'
                sleep(.02)
        finally:
            broker.close()
        manager._scheduler.pause()
        manager._refresh_wecom_proxy_group_jobs()
        manager._scheduler.get_job('job_system_wecom_proxy_monitor:' + ':'.join(group)).pause()
        manager._scheduler.resume()
        assert sampled.wait(3)
        assert _statuses(group, [lead, *others, following]) == ['running'] * slots + ['pending']
        terminal = RunnerFinalizer().finalize(attempt)
        if enable_hint:
            assert delivered.wait(3), 'committed terminal hint never reached the busy dispatcher'
        assert _statuses(group, [lead, *others, following]) == ['running'] * slots + ['pending']
        leave.set()
        assert following_bound.wait(3 if enable_hint else 13)
        first = proxy_tasks.get_batch(group[0], lead['id'])
        next_batch = proxy_tasks.get_batch(group[0], following['id'])
        assert first['status'] == 'succeeded' and next_batch['status'] == 'running'
        settle_seconds = (first['finished_at'] - terminal['finished_at']).total_seconds()
        next_seconds = (next_batch['started_at'] - terminal['finished_at']).total_seconds()
        print(f'P26 slots={slots} hint={enable_hint} terminal_to_settle_s={settle_seconds:.4f} '
              f'terminal_to_next_start_s={next_seconds:.4f}')
        if enable_hint:
            assert 0 <= settle_seconds <= next_seconds < 2
        else:
            assert 8 < settle_seconds <= next_seconds
    finally:
        leave.set()
        manager.shutdown()
