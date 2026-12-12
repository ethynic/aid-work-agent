"""Explicit PostgreSQL replay: pytest -s on this file. No model, desktop or real messages."""

import asyncio
from collections import defaultdict, deque
from contextlib import contextmanager
from inspect import signature
import os
from time import monotonic

import pytest

from src.config.settings import settings
from src.local_tools import api as runtime
from src.services.agent_runner.execution_repository import ExecutionRepository
from src.wecom_conversation import proxy_batch_read, proxy_dispatcher, proxy_monitor, proxy_prepared, proxy_tasks

from .bench_proxy_scheduling import _stats
from .test_proxy_batch_read import _start
from .test_proxy_prepared import _finish_owned, _reply, prepared  # noqa: F401
from .test_proxy_reply_slots import pilot  # noqa: F401
from .test_proxy_tasks_service import _baseline, _locator
from .test_scheduled_delivery import _claim_device, _execute, _result, _started, _success, scheduled  # noqa: F401


HOT = (1, 2, 51, 52, 101, 152, 201, 252)
WAVES = (0, 1.5, 3, 4.5)
INBOUND_ONLY = os.getenv('WECOM_BENCH_INBOUND_ONLY') == '1'
READ_MS = int(os.getenv('WECOM_BENCH_READ_MS', '0'))
WRITE_MS = int(os.getenv('WECOM_BENCH_WRITE_MS', '100'))


def _traffic(numbers):
    # A shipment question from three people has one common answer. The invoice
    # question is independent, even when it arrives inside the same read range.
    arrivals, inbox = {}, defaultdict(list)
    for wave, at in enumerate(WAVES):
        for session, number in numbers.items():
            if number in HOT:
                topics = ['shipment'] * 3 + ['invoice']
            elif 10 + wave * 8 <= number < 18 + wave * 8:
                topics = ['other']
            else:
                continue
            for topic in topics:
                # Reserve more than the maximum number of writes between waves.
                msg_id = 101 + len(arrivals) + (0 if INBOUND_ONLY else 200 * wave)
                arrivals[msg_id] = at
                inbox[session].append({'msg_id': msg_id, 'side': 'peer', 'text': f'{topic}-{wave}-{number}'})
    return arrivals, inbox


def _peak(start, end):
    backlog = peak = 0
    for _, delta in sorted([(t, 1) for t in start.values()] + [(t, -1) for t in end.values()]):
        backlog += delta
        peak = max(backlog, peak)
    return peak


@pytest.mark.asyncio
@pytest.mark.parametrize('scope', ['all', 'odd', 'even'])
@pytest.mark.parametrize('combine', [False, True], ids=['separate', 'combined'])
async def test_sustained_inbound(prepared, monkeypatch, combine, scope):
    group, auth = prepared
    monkeypatch.setattr(settings.wecom_proxy, 'batch_monitor_groups', settings.wecom_proxy.prepared_reply_groups)
    numbers = {_locator(i, account=group[2]): i for i in range(1, 301)}
    arrivals, inbox = _traffic(numbers)
    all_arrivals = arrivals
    # Partition only after assigning the global message IDs and arrival times.
    if scope != 'all':
        numbers = {s: i for s, i in numbers.items() if i % 2 == (scope == 'odd')}
        inbox = {s: rows for s, rows in inbox.items() if s in numbers}
        arrivals = {m['msg_id']: arrivals[m['msg_id']] for rows in inbox.values() for m in rows}
    devices = 1 if scope == 'all' else 2
    assert len(arrivals) == 160 // devices and len(inbox) == 40 // devices
    cursors = {s: f'wb1.old{i}' for s, i in numbers.items()}
    for offset in range(0, len(numbers), 50):
        _start(group, {s: _baseline(cursor=cursors[s]) for s in list(numbers)[offset:offset + 50]})
    execution = ExecutionRepository()
    observed, acquired, ready, started, confirmed = {}, {}, {}, {}, {}
    probe_pages, early = {}, {}
    hinted, released, claimed = {}, {}, {}
    expected = defaultdict(deque)
    last = dict.fromkeys(numbers, 100)
    outbox, emitted, read_back = defaultdict(list), set(), set()
    surveyed, reads = set(), []
    scheduled_reads = deque()
    empty = deferred = 0
    wake = asyncio.Event()
    settled = asyncio.Event()
    waiting = None
    persist = proxy_monitor._persist_read_result
    settle_probes = getattr(proxy_batch_read, 'settle_probes', None)  # Also replay the pre-probe baseline.
    finish = proxy_tasks.finish_answer_read_in_tx
    connect = proxy_prepared.get_db_connection
    finishing = {}
    loop = asyncio.get_running_loop()
    wakes = []

    def now():
        return monotonic() - origin

    def note_finish(cursor, batch):
        finish(cursor, batch)
        finishing[cursor] = batch['id']

    @contextmanager
    def timed_connection():
        # The final device receipt can precede the answer transaction. Timestamp
        # only the commit that actually releases the frozen position.
        with connect() as conn:
            commit = conn.commit

            def timed_commit():
                commit()
                batch_id = finishing.pop(conn.cursor(), None)
                if batch_id is not None:
                    released[batch_id] = now()

            conn.commit = timed_commit
            yield conn

    def wake_monitor(key):
        wakes.append(key)
        loop.call_soon_threadsafe(wake.set)

    device_options = {'wake_monitor': wake_monitor} if 'wake_monitor' in signature(proxy_dispatcher.run_tick).parameters else {}

    def note_commit(item, cursor, generation, messages, **kwargs):
        result = persist(item, cursor, generation, messages, **kwargs)
        if result == 'batch':
            observed.update(dict.fromkeys((m['msg_id'] for m in messages if m['side'] == 'peer'), now()))
        return result

    def note_probes(items, invocation):
        accepted = settle_probes(items, invocation)
        at = now()  # Only the server's committed decision counts, never the capture time.
        for item in items:
            if item['session'] not in accepted:
                continue
            ids = probe_pages[str(invocation['id']), item['session']]
            hinted[item['monitor_scan']['probe_batch_id']] = min(ids)
            for msg_id in ids:
                early.setdefault(msg_id, at)
        return accepted

    def token(at):
        return f'{len(emitted) * 10 + sum(t <= at for t in WAVES):064x}'

    async def serve_read(call):
        nonlocal waiting, empty
        claim_at = now()
        await _started(auth, call)
        request = call['arguments']['monitor_batch']
        if 'wait_for_change_ms' in request:
            assert waiting is None
            waiting = call
            return
        probes = {r['session'] for r in _execute(
            """SELECT session FROM bs_wecom_proxy_task_sessions
               WHERE tenant_id=%s AND monitor_invocation_id=%s AND monitor_scan ? 'probe_batch_id'""",
            (group[0], call['invocation_id']))}
        at = now()
        rows = []
        for index, target in enumerate(request['targets']):
            session = target['session']
            assert target['cursor'] == cursors[session]
            if session not in probes:
                assert last[session] == 100 or last[session] in confirmed or last[session] in read_back
                surveyed.add(session)
            messages = [m for m in inbox.get(session, ())
                        if last[session] < m['msg_id'] and arrivals[m['msg_id']] <= at]
            for own in outbox[session]:
                if own['msg_id'] > last[session]:
                    assert own['msg_id'] not in read_back
                    if session not in probes:
                        read_back.add(own['msg_id'])
                    messages.append(own)
            messages.sort(key=lambda m: m['msg_id'])
            entry = {'index': index, 'status': 'ok'}
            if session in probes:
                probe_pages[call['invocation_id'], session] = [m['msg_id'] for m in messages if m['side'] == 'peer']
            else:
                for message in messages:
                    if message['side'] == 'peer':
                        claimed.setdefault(message['msg_id'], claim_at)
            if messages:
                next_cursor = f"wb1.next{messages[-1]['msg_id']}"
                if session not in probes:
                    last[session] = messages[-1]['msg_id']
                    cursors[session] = next_cursor
                entry.update(next_cursor=next_cursor, messages=messages)
            rows.append(entry)
        reads.append(len(rows))
        empty += sum(not row.get('messages') for row in rows)
        # Freeze each page and its file token now, even if more messages arrive in flight.
        data = {'self_user_id': group[2], 'source_generation': 'gen-1',
                'monitor_batch': {'version': 1, 'change_token': token(at), 'targets': rows}}
        if READ_MS:
            scheduled_reads.append((at + READ_MS / 1000, call, data))
        else:
            await _result(auth, call, success=True, effect='none', data=data)
            wake.set()

    async def monitor():
        nonlocal waiting
        next_poll = 0

        def defer_idle(delay):
            nonlocal next_poll, deferred
            if settled.is_set():
                return False
            next_poll = min(next_poll, now() + delay)
            deferred += 1
            return True

        while True:
            assert now() < 180, (len(emitted), len(read_back))
            while scheduled_reads and scheduled_reads[0][0] <= now():
                _, call, data = scheduled_reads.popleft()
                await _result(auth, call, success=True, effect='none', data=data)
                wake.set()
            if waiting and waiting['arguments']['monitor_batch']['change_token'] != token(now()):
                await _result(auth, waiting, success=True, effect='none', data={'self_user_id': group[2],
                    'monitor_batch': {'version': 1, 'targets': [], 'change_status': 'changed'}})
                waiting = None
                wake.set()
            # Once all writes have settled, flush any outstanding reads and sample
            # the final cursors outside the measured delivery interval.
            if not wake.is_set():
                if settled.is_set() and not scheduled_reads and read_back == emitted:
                    break
                if (settled.is_set() and scheduled_reads) or (not settled.is_set() and now() < next_poll):
                    await asyncio.sleep(.01)
                    continue
            regular = now() >= next_poll or settled.is_set()
            if regular:
                next_poll = now() + 10
            wake.clear()
            await proxy_monitor.run_tick(group, receipt_wake=not regular, defer_idle=None if regular else defer_idle)
            while True:
                call = await runtime.runtime_claim(wait=0, parallel_only=True, device=auth, body=runtime.ClaimRequest(
                    plugin_manifest_digests=auth['capabilities_json']['plugin_manifest_digests']))
                if not call.get('invocation_id'):
                    break
                await serve_read(call)

    def plan(batch):
        session = batch['session']
        topics = defaultdict(list)
        for m in batch['input_snapshot']['messages']:
            msg_id = m['msg_id']
            assert msg_id in arrivals and msg_id not in acquired
            assert any(row['msg_id'] == msg_id and row['text'] == m['text'] for row in inbox[session])
            acquired[msg_id] = now()
            topic = m['text'] if combine else f"{m['text']}-{msg_id}"
            topics[topic].append(msg_id)
        return [_reply(f'answer-{topic}', ids) for topic, ids in topics.items()]

    async def deliver():
        active, pending = None, []
        while len(confirmed) < len(arrivals):
            assert now() < 180, (len(observed), len(acquired), len(ready), len(started), len(confirmed))
            if len(observed) == len(confirmed) and active is None:
                await asyncio.sleep(.01)
                continue
            await proxy_dispatcher.run_tick(group, lane='prepare')
            while (owned := execution.acquire('p40-worker', 120)) is not None:
                batch, = _execute('''SELECT id, task_id, session, batch_end_msg_id, input_snapshot
                                     FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND runner_id=%s''',
                                  (group[0], owned['runner_id']))
                pending.append((now() + .04, batch, owned, plan(batch)))
                assert len(pending) <= 2
            await proxy_dispatcher.run_tick(group, lane='device', **device_options)
            if active is None and (call := await _claim_device(auth)):
                if call['tool_name'] == 'wecom_read_sessions':
                    await serve_read(call)
                else:
                    assert call['tool_name'] == 'wecom_message_send'
                    session = call['arguments']['session']
                    reply = expected[session].popleft()
                    assert call['arguments']['text'] == reply['text']
                    ids = reply['message_ids']
                    assert not started.keys() & set(ids)
                    await _started(auth, call)
                    started.update(dict.fromkeys(ids, now()))
                    active = (now() + WRITE_MS / 1000, call, ids)
            deadlines = [job[0] for job in pending] + ([active[0]] if active else [])
            await asyncio.sleep(max(0, min(deadlines) - now()) if deadlines else .01)
            if active and now() >= active[0]:
                _, call, ids = active
                session = call['arguments']['session']
                await _result(auth, call, **_success(session))
                at = now()
                confirmed.update(dict.fromkeys(ids, at))
                if not INBOUND_ONLY:
                    newest = max(i for i, t in all_arrivals.items() if t <= at)
                    outbound_id = max(newest, max(emitted, default=100)) + 1
                    emitted.add(outbound_id)
                    outbox[session].append({'msg_id': outbound_id, 'side': 'self', 'text': call['arguments']['text']})
                active = None
                if len(confirmed) == len(observed) < len(arrivals):
                    await proxy_dispatcher.run_tick(group, lane='device', **device_options)
            for job in list(pending):
                if now() >= job[0]:
                    pending.remove(job)
                    _, batch, owned, replies = job
                    _finish_owned(batch, owned, replies)
                    for reply in replies:
                        expected[batch['session']].append(reply)
                        ready.update(dict.fromkeys(reply['message_ids'], now()))
        await proxy_dispatcher.run_tick(group, lane='device', **device_options)
        settled.set()
        return now()

    monkeypatch.setattr(proxy_monitor, '_persist_read_result', note_commit)
    monkeypatch.setattr(proxy_tasks, 'finish_answer_read_in_tx', note_finish)
    monkeypatch.setattr(proxy_prepared, 'get_db_connection', timed_connection)
    if settle_probes:
        monkeypatch.setattr(proxy_batch_read, 'settle_probes', note_probes)
    origin = monotonic()
    _, finish = await asyncio.gather(monitor(), deliver())
    assert surveyed == numbers.keys() and not any(expected.values())
    assert arrivals.keys() == observed.keys() == acquired.keys() == ready.keys() == started.keys() == confirmed.keys()
    assert all(arrivals[i] <= at <= observed[i] for i, at in early.items())
    batches = _execute('SELECT id,status,reply_plan FROM bs_wecom_proxy_batches WHERE tenant_id=%s', (group[0],))
    assert all(b['status'] == 'succeeded' for b in batches)
    assert released.keys() == {b['id'] for b in batches}
    # One sample per released answer, not per message. Late hints are measured
    # by first_seen but cannot have caused an earlier settlement wake.
    samples = [(released[b], i) for b, i in hinted.items() if early[i] < released[b]]
    assert all(at <= claimed[i] <= observed[i] for at, i in samples)
    assert wakes == [group] * (len(samples) if device_options else 0)
    print('P43', scope, 'samples', len(samples), 'wakes', len(wakes),
          'release_to_claim', _stats(claimed[i] - at for at, i in samples) if samples else [],
          'release_to_batch', _stats(observed[i] - at for at, i in samples) if samples else [])
    covered = [i for b in batches for r in b['reply_plan']['replies'] for i in r['inbound_msg_ids']]
    assert sorted(covered) == sorted(arrivals)
    writes = _execute('SELECT state FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s',
                      (group[0], proxy_prepared.SEND_KIND))
    assert len(writes) == (96 if combine else 160) // devices and all(r['state'] == 'succeeded' for r in writes)
    assert read_back == emitted and len(emitted) == (0 if INBOUND_ONLY else len(writes))
    targets = proxy_monitor._load_work_items(group)
    assert len(targets) == len(numbers)
    for row in targets:
        s = row['session']
        inbound = inbox[s][-1]['msg_id'] if s in inbox else 100
        assert row['status'] == 'active' and row['wb1_cursor'] == cursors[s] and row['processed_position'] == inbound
    hot = {m['msg_id'] for s in inbox if numbers[s] in HOT for m in inbox[s]}
    overlap = sum(observed[i] < WAVES[1] < confirmed[i] for i in hot)
    assert overlap, 'second wave must arrive before the first hot replies have settled'
    print('P40', scope, 'combined' if combine else 'separate', 'reads', len(reads), 'targets', sum(reads),
          'read_ms', READ_MS, 'write_ms', WRITE_MS, 'empty', empty, 'deferred', deferred,
          'probes', len(probe_pages), 'early', len(early),
          'lead', _stats(observed[i] - at for i, at in early.items()) if early else [],
          'overlap', overlap, 'batches', len(batches), 'writes', len(writes), 'read_back', len(read_back),
          'settled', round(finish, 3), 'drain', round(finish - WAVES[-1], 3),
          'pending_at_stop', sum(at > WAVES[-1] for at in confirmed.values()),
          'peaks', {'unread': _peak(arrivals, observed), 'prepare': _peak(observed, ready),
                    'write': _peak(ready, started), 'inflight': _peak(started, confirmed),
                    'total': _peak(arrivals, confirmed)})
    for label, ids in [('hot', hot), ('cold', arrivals.keys() - hot)]:
        print('P40', scope, label, len(ids), 'discovery', _stats(observed[i] - arrivals[i] for i in ids),
              'first_seen', _stats(early.get(i, observed[i]) - arrivals[i] for i in ids),
              'early', len(early.keys() & ids),
              'write_wait', _stats(started[i] - ready[i] for i in ids),
              'confirmation', _stats(confirmed[i] - arrivals[i] for i in ids))

    # Each combined write shares one pair of timestamps. Count it once for
    # device utilization, but retain all its inbound messages for latency.
    intervals = sorted({(started[i], confirmed[i]) for i in arrivals})
    assert len(intervals) == len(writes)
    gaps = [right[0] - left[1] for left, right in zip(intervals, intervals[1:])]
    tails = [released[b['id']] - max(confirmed[i] for reply in b['reply_plan']['replies']
                                     for i in reply['inbound_msg_ids']) for b in batches]
    assert min(gaps) >= 0 and min(tails) >= 0
    mode = 'combined' if combine else 'separate'
    print('P46', scope, mode, 'write_gap', _stats(gaps), 'gap_total', round(sum(gaps), 3),
          'last_receipt_to_commit', _stats(tails))
    stages = (arrivals, observed, acquired, ready, started, confirmed)
    for label, ids in [('total', arrivals.keys()), ('hot', hot), ('cold', arrivals.keys() - hot)]:
        assert all(a[i] <= b[i] for a, b in zip(stages, stages[1:]) for i in ids)
        means = [round(sum(b[i] - a[i] for i in ids) / len(ids), 4) for a, b in zip(stages, stages[1:])]
        print('P46', scope, mode, label, len(ids), 'mean_discovery_prepare_wait_model_write_wait_receipt', means,
              'confirmation_p95', _stats(confirmed[i] - arrivals[i] for i in ids)[3])
