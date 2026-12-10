"""Keep automatic reply admission bounded while desktop writes retain priority."""

import asyncio
import json
from threading import Barrier
from uuid import uuid4

from psycopg2.extras import Json
import pytest

from src.config.settings import WecomProxyPilotGroup, settings
from src.db.database import get_db_connection
from src.wecom_conversation import proxy_dispatcher, proxy_tasks
from src.wecom_conversation.operations import READ_MANY, RECONCILE, SEND_TEXT
from tests.fixtures.runtime_plugin_registry import signed_operation_capabilities

from .test_proxy_dispatcher import (
    USER, _batch_row, _ClientStub, _create_started, _grant_agent, _insert_runner,
    _locator, _make_batch, _peer, _register, _target_row, _tick,
)
from .test_proxy_tasks_service import _baseline
from .test_scheduled_delivery import _claim_device, _execute, _plan, scheduled  # noqa: F401


@pytest.fixture
def pilot(scheduled, monkeypatch, tmp_path):
    group, auth = scheduled
    trust, capabilities = signed_operation_capabilities(tmp_path, group[1], {
        'wecom_read_sessions': READ_MANY, 'wecom_message_send': SEND_TEXT, 'wecom_send_status': RECONCILE,
    }, read_only=(READ_MANY, RECONCILE), parallel=('wecom_read_sessions',))
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', trust)
    monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [
        WecomProxyPilotGroup(tenant_id=group[0], device_id=group[1], account=group[2]),
    ])
    _execute('UPDATE local_tool_devices SET capabilities_json=%s WHERE id=%s', (Json(capabilities), group[1]))
    return group, {**auth, 'capabilities_json': capabilities}


def _batches(group, numbers):
    locators = [_locator(number, account=group[2]) for number in numbers]
    for locator in locators:
        _register(group[0], locator, device=group[1])
    task = _create_started(group[0], locators, account=group[2], device=group[1])
    return [_make_batch(group[0], task['id'], locator, end=101, messages=[_peer(101)]) for locator in locators]


def _statuses(group, batches):
    return [_batch_row(group[0], batch['id'])['status'] for batch in batches]


def _finish(group, batch, runner_id):
    end = dict(schema_version=1, batch_id=str(batch['id']), task_id=str(batch['task_id']),
               session=batch['session'], batch_end_msg_id=101, needs_reply=False,
               replies=[], unanswered=[])
    _execute("UPDATE agent_runners SET status='completed',result=%s WHERE runner_id=%s",
             (Json({'output': json.dumps(end)}), runner_id))


@pytest.mark.asyncio
async def test_two_pilot_sessions_admitted_in_one_tick_and_unrelated_group_stays_single(pilot):
    group, _ = pilot
    batches = _batches(group, [1, 2, 3])
    unrelated = group[0], str(uuid4()), 'other-account'
    other = _batches(unrelated, [1, 2])
    client = _ClientStub()
    await _tick(client)
    assert _statuses(group, batches) == ['running', 'running', 'pending']
    assert _statuses(unrelated, other) == ['running', 'pending']
    assert [int(request[2]['client_request_id'].split(':')[0]) for request in client.requests] == [
        batches[0]['id'], batches[1]['id'], other[0]['id'],
    ]
    with pytest.raises(proxy_tasks.ConversationServiceError) as duplicate:
        _make_batch(group[0], batches[0]['task_id'], batches[0]['session'], end=102, messages=[_peer(102)])
    assert duplicate.value.code == 'PROXY_BATCH_OCCUPIED'


@pytest.mark.asyncio
async def test_concurrent_transactions_admit_only_two_distinct_batches_without_runner_ids(pilot):
    group, _ = pilot
    batches = [_batches(group, [index])[0] for index in range(1, 5)]
    contenders = [batches[0], batches[0], *batches[1:]]
    barrier = Barrier(len(contenders))

    def contend(batch):
        barrier.wait(timeout=5)
        return proxy_dispatcher._occupy_batch(batch)

    admissions = await asyncio.gather(*(asyncio.to_thread(contend, item) for item in contenders))
    assert sum(admissions) == 2
    assert not all(admissions[:2]), 'two concurrent dispatchers may not admit the same pending batch twice'
    rows = [_batch_row(group[0], item['id']) for item in batches]
    running = [row for row in rows if row['status'] == 'running']
    assert len(running) == 2 and all(row['runner_id'] is None for row in running)


@pytest.mark.asyncio
@pytest.mark.parametrize('disable', ['config', 'capability'])
async def test_existing_dual_slot_batches_drain_before_legacy_single_admission(pilot, monkeypatch, disable):
    group, _ = pilot
    batches = _batches(group, [1, 2, 3])
    client = _ClientStub()
    await _tick(client, group_key=group)
    assert len(client.created) == 2
    for batch, runner_id in zip(batches, client.created):
        _insert_runner(group[0], batch['web_session_id'], status='running', runner_id=runner_id)

    if disable == 'config':
        monkeypatch.setattr(settings.wecom_proxy, 'dual_slot_groups', [])
    else:
        _execute("UPDATE local_tool_devices SET capabilities_json=capabilities_json-'parallel_tools' WHERE id=%s",
                 (group[1],))
    await _tick(client, group_key=group)
    assert _statuses(group, batches) == ['running', 'running', 'pending']
    _finish(group, batches[0], client.created[0])
    await _tick(client, group_key=group)
    assert _statuses(group, batches) == ['succeeded', 'running', 'pending']
    _finish(group, batches[1], client.created[1])
    await _tick(client, group_key=group)
    assert _statuses(group, batches) == ['succeeded', 'succeeded', 'running']


@pytest.mark.asyncio
@pytest.mark.parametrize('priority', ['scheduled', 'opening'])
async def test_due_write_keeps_priority_over_spare_reply_slot(pilot, priority):
    group, auth = pilot
    first, second = _batches(group, [81, 82])
    runner_id = _insert_runner(group[0], first['web_session_id'], status='running')
    with get_db_connection() as conn:
        proxy_tasks.transition_batch_in_tx(conn.cursor(), group[0], first['id'], 'running', runner_id=runner_id)
        conn.commit()

    if priority == 'scheduled':
        _, targets = _plan(group)
        target = targets[0]
    else:
        target = _locator(83, account=group[2])
        _register(group[0], target, device=group[1])
        task = proxy_tasks.create_task(group[0], USER, device_id=group[1], account=group[2], self_user_id=group[2],
            title='opening', agent_id='agent-a', instruction='reply', sessions=[target], opening_message='欢迎')
        proxy_tasks.complete_start(group[0], USER, task['id'], device_id=group[1],
                                  self_user_id=group[2], baselines={target: _baseline()})
    client = _ClientStub()
    await _tick(client, group_key=group)
    assert _statuses(group, [first, second]) == ['running', 'pending']
    assert await _claim_device(auth) is None
    _finish(group, first, runner_id)
    await _tick(client, group_key=group)
    claimed = await _claim_device(auth)
    assert claimed['arguments']['session'] == target
    assert not client.requests and _statuses(group, [first, second]) == ['succeeded', 'pending']


def test_submission_recovery_reserves_space_before_reactivating_an_accepted_runner(pilot, monkeypatch):
    group, _ = pilot
    monkeypatch.setattr(settings.deployment, 'private_cloud', True)
    first, second = _batches(group, [1, 2])
    recoverable = _batches(group, [3])[0]
    _grant_agent(group[0])
    reason = 'submit_rejected:AGENT_NOT_ALLOWED'
    runner_id = _insert_runner(group[0], recoverable['web_session_id'], status='waiting')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        for batch in (first, second):
            proxy_tasks.start_batch_in_tx(cursor, group[0], batch['id'])
        proxy_tasks.transition_batch_in_tx(cursor, group[0], recoverable['id'], 'running', runner_id=runner_id)
        proxy_tasks.transition_batch_in_tx(cursor, group[0], recoverable['id'], 'waiting', cli_error=reason)
        proxy_tasks.mark_target_halted_in_tx(cursor, group[0], recoverable['task_id'], recoverable['session'], reason)
        cursor.execute("UPDATE agent_runners SET status='running',client_request_id=%s WHERE runner_id=%s",
                       (f'{recoverable["id"]}:0', runner_id))
        conn.commit()
    candidate, = proxy_dispatcher._load_submission_recovery(group)
    proxy_dispatcher._check_submission_recovery(candidate, agent_allowed=True)
    assert _statuses(group, [first, second, recoverable]) == ['running', 'running', 'waiting']
    assert _target_row(group[0], recoverable['task_id'], recoverable['session'])['status'] == 'halted'

    with get_db_connection() as conn:
        proxy_tasks.transition_batch_in_tx(conn.cursor(), group[0], first['id'], 'failed')
        conn.commit()
    proxy_dispatcher._check_submission_recovery(candidate, agent_allowed=True)
    assert _statuses(group, [first, second, recoverable]) == ['failed', 'running', 'running']
    row = _batch_row(group[0], recoverable['id'])
    assert row['runner_id'] == runner_id and row['input_snapshot'] == recoverable['input_snapshot']
