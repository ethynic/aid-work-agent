"""Explicit SQL benchmark, run with pytest -s on this file. Only model and device replies are simulated."""

import asyncio
from math import ceil
from time import monotonic

import pytest

from src.config.settings import settings
from src.services.agent_runner.execution_repository import ExecutionRepository
from src.wecom_conversation import proxy_dispatcher, proxy_monitor, proxy_prepared

from .test_proxy_batch_read import _start
from .test_proxy_prepared import _finish_owned, _reply, prepared  # noqa: F401
from .test_proxy_reply_slots import pilot  # noqa: F401
from .test_proxy_tasks_service import _baseline, _locator
from .test_scheduled_delivery import _claim_device, _claim_parallel_monitor, _execute, _result, _started, _success, scheduled  # noqa: F401


def _stats(values):
    """First, p50, p90, p95, last in seconds (nearest rank)."""
    ordered = sorted(values)
    return [round(ordered[0], 3)] + [round(ordered[ceil(len(ordered) * p) - 1], 3) for p in (.5, .9, .95, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize('n', [1, 30, 300])
async def test_monitor_to_receipt(prepared, monkeypatch, n):
    group, auth = prepared
    monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', settings.wecom_proxy.prepared_reply_groups)
    ids = {_locator(i, account=group[2]): i for i in range(1, 301)}
    for offset in range(0, 300, 50):
        _start(group, {s: _baseline(cursor=f'wb1.old{ids[s]}') for s in list(ids)[offset:offset + 50]})
    wanted = {s for s, i in ids.items() if i % (300 // n) == 0}
    execution = ExecutionRepository()
    discovered, generated, ready, started, receipts = {}, {}, {}, {}, {}
    reads, seen, follow_up = [], set(), []
    waiting = asyncio.Event()
    claim_lock = asyncio.Lock()
    persist = proxy_monitor._persist_read_result

    def now():
        return monotonic() - origin

    def note_commit(item, *args, **kwargs):
        result = persist(item, *args, **kwargs)
        if result == 'batch':
            discovered[item['session']] = now()
        return result

    def batches():
        return _execute('''SELECT id, task_id, session, web_session_id, status, batch_end_msg_id
                           FROM bs_wecom_proxy_batches WHERE tenant_id=%s''', (group[0],))

    async def return_read(call, *, initial):
        targets = call['arguments']['monitor_batch']['targets']
        if initial:
            assert len(targets) == 50
        replies = []
        for index, target in enumerate(targets):
            session = target['session']
            number = ids[session]
            entry = {'index': index, 'status': 'ok'}
            if initial:
                assert session not in seen and target['cursor'] == f'wb1.old{number}'
                seen.add(session)
                if session in wanted:
                    entry.update(next_cursor=f'wb1.next{number}', messages=[
                        {'msg_id': 100 + number, 'side': 'peer', 'text': f'in-{number}'}])
            else:
                # A settled chat can re-enter monitoring while other answers are still running.
                assert session in receipts and target['cursor'] == f'wb1.next{number}'
                follow_up.append(session)
            replies.append(entry)
        await _result(auth, call, success=True, effect='none', data={
            'self_user_id': group[2], 'source_generation': 'gen-1',
            'monitor_batch': {'version': 1, 'change_token': 'a' * 64, 'targets': replies}})

    async def scan():
        await proxy_monitor.run_tick(group)
        reads.extend([await _claim_parallel_monitor(auth) for _ in range(4)])
        start = now()
        await proxy_monitor.run_tick(group)
        busy = now() - start
        ticks = []
        for k in range(6):
            await return_read(reads[k], initial=True)
            start = now()
            await proxy_monitor.run_tick(group, receipt_wake=True)
            ticks.append(round(1000 * (now() - start)))
            async with claim_lock:
                if k < 2 and len(reads) < k + 5:
                    reads.append(await _claim_parallel_monitor(auth))
                assert len(reads) == min(6, k + 5)
            if discovered:
                waiting.set()
        assert seen == ids.keys() and discovered.keys() == wanted
        print('P39 scan', n, 'sec', round(now(), 3), 'busy_ms', round(1000 * busy), 'tick_ms', ticks, flush=True)

    async def claim_write():
        # The normal Runtime claim can also receive one of the monitor refills.
        async with claim_lock:
            call = await _claim_device(auth)
            if not call or call['tool_name'] != 'wecom_read_sessions':
                return call
            await _started(auth, call)
            if len(reads) < 6:
                reads.append(call)
            elif 'wait_for_change_ms' not in call['arguments']['monitor_batch']:
                await return_read(call, initial=False)
        return None

    async def auto():
        await asyncio.wait_for(waiting.wait(), 30)
        active, peak = None, 0
        pending, by_web_session = [], {}
        while len(receipts) < n:
            assert now() < 180, 'scheduler did not drain within 180s'
            if len(by_web_session) < n:
                by_web_session = {b['web_session_id']: b for b in batches()}
            await proxy_dispatcher.run_tick(group, lane='prepare')
            while (own := execution.acquire('p39-worker', 120)) is not None:
                if own['session_id'] not in by_web_session:
                    by_web_session = {b['web_session_id']: b for b in batches()}
                batch = by_web_session[own['session_id']]
                session = batch['session']
                assert session in wanted and session not in generated and batch['batch_end_msg_id'] == 100 + ids[session]
                generated[session] = now()
                pending.append((now() + .04, batch, own))
                peak = max(peak, len(pending))
                assert peak <= 2
            await proxy_dispatcher.run_tick(group, lane='device')
            if active is None and (call := await claim_write()):
                assert call['tool_name'] == 'wecom_message_send'
                session = call['arguments']['session']
                assert session in ready and session not in started and call['arguments']['text'] == f'out-{ids[session]}'
                await _started(auth, call)
                started[session] = now()
                active = (now() + .1, session, call)
            deadlines = [r[0] for r in pending] + ([active[0]] if active else [])
            await asyncio.sleep(max(0, min(deadlines) - now()) if deadlines else .01)
            if active and now() >= active[0]:
                _, session, call = active
                await _result(auth, call, **_success(session))
                receipts[session] = now()
                active = None
            for job in list(pending):
                if now() >= job[0]:
                    pending.remove(job)
                    _, batch, own = job
                    session = batch['session']
                    _finish_owned(batch, own, [_reply(f'out-{ids[session]}', [100 + ids[session]])])
                    ready[session] = now()
        await proxy_dispatcher.run_tick(group, lane='device')
        assert peak == min(n, 2)

    monkeypatch.setattr(proxy_monitor, '_persist_read_result', note_commit)
    origin = monotonic()
    await asyncio.gather(scan(), auto())
    elapsed = now()
    rows = batches()
    assert len(rows) == n and all(row['status'] == 'succeeded' for row in rows)
    assert started.keys() == receipts.keys() == generated.keys() == ready.keys() == wanted
    writes = _execute('''SELECT state FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s''',
                      (group[0], proxy_prepared.SEND_KIND))
    assert len(writes) == n and all(row['state'] == 'succeeded' for row in writes)
    targets = proxy_monitor._load_work_items(group)
    assert len(targets) == 300 and {row['session'] for row in targets} == ids.keys()
    for row in targets:
        session = row['session']
        number = ids[session]
        assert row['status'] == 'active'
        assert row['processed_position'] == (100 + number if session in wanted else 100)
        assert row['wb1_cursor'] == (f'wb1.next{number}' if session in wanted else f'wb1.old{number}')
    print('P39 done', n, 'follow_up', len(follow_up), 'settled', round(elapsed, 3),
          'visibility', _stats(discovered.values()), 'acquire', _stats(generated.values()),
          'wait_write', _stats(started[s] - ready[s] for s in wanted), 'receipt', _stats(receipts.values()),
          'delivery', _stats(receipts[s] - started[s] for s in wanted), flush=True)
