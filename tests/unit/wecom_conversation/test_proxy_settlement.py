"""覆盖企微批次的发送核对、处理位置提交、重读和 Runner 请求。"""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture(autouse=True)
def _require_db(db_ready):
    yield


from src.db.database import get_db_connection
from src.wecom_conversation import proxy_settlement, proxy_tasks
from src.wecom_conversation.proxy_settlement import classify_send_facts, evaluate_end, parse_end_json
from .test_scheduled_delivery import scheduled  # noqa: F401 shared real pool and Runtime fixtures

DEVICE = '11111111-1111-1111-1111-111111111111'
ACCOUNT = 'acc1'
USER = 'user-1'


def _locator(number, account=ACCOUNT):
    import base64
    value = {'account': account, 'conversation_id': f'R:group-{number}'}
    return 'ws1.' + base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')


def _peer(msg_id, text='在吗', **overrides):
    message = {'msg_id': msg_id, 'side': 'peer', 'system': False, 'text': text,
               'sender_id': 'customer-1', 'sender_name': '客户',
               'sender_platform': 'wecom', 'send_time': 1760000000,
               'mentions': [], 'mentions_complete': True}
    message.update(overrides)
    return message


def _register(tenant_id, locator, device=DEVICE):
    from src.wecom_conversation import archive

    with get_db_connection() as conn:
        archive.register_scope(conn, tenant_id, USER, locator, name='售前群', kind='group',
                               device_id=device, reason='manual_add')
        conn.commit()


def _create_started(tenant_id, locators, *, account=ACCOUNT, device=DEVICE):
    task = proxy_tasks.create_task(
        tenant_id, USER, device_id=device, account=account, self_user_id=account,
        title='售前群代理', agent_id='agent-a', instruction='有客户提问时回答',
        sessions=locators)
    baselines = {locator: {'cursor': f'wb1.base-{index}', 'generation': 'gen-1',
                           'watermark': 100}
                 for index, locator in enumerate(locators)}
    return proxy_tasks.complete_start(tenant_id, USER, task['id'], device_id=device,
                                      self_user_id=account, baselines=baselines)


def _make_batch(tenant_id, task_id, session, *, end=100, messages=None, web_session_id=None,
                runner_id=None, status='pending'):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if web_session_id is None:
            cursor.execute('''SELECT web_session_id FROM bs_wecom_proxy_task_sessions
                              WHERE tenant_id=%s AND task_id=%s AND session=%s''',
                           (tenant_id, task_id, session))
            web_session_id = cursor.fetchone()['web_session_id']
        batch = proxy_tasks.create_batch_in_tx(
            cursor, tenant_id, USER, task_id=task_id, session=session, batch_end_msg_id=end,
            input_snapshot={'schema_version': 1, 'session': session,
                            'source_generation': 'gen-2',
                            'messages': messages if messages is not None else [_peer(99)]},
            agent_id='agent-a', instruction_snapshot='有客户提问时回答',
            web_session_id=web_session_id)
        if status != 'pending' or runner_id:
            proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], status,
                                               runner_id=runner_id)
        conn.commit()
    return proxy_tasks.get_batch(tenant_id, batch['id'])


_next_runner_seq = [0]


def _insert_runner(tenant_id, session, *, status='completed', attempt=1, output=None,
                   runner_id=None, credit_cost=None):
    _next_runner_seq[0] += 1
    runner_id = runner_id or f'runner_{_next_runner_seq[0]:08d}'
    result = {'status': status, 'output': output or '', 'images': [],
              'error_code': None if status == 'completed' else 'EXECUTION_FAILED'}
    # 终态公共结果含结算积分（finalizer 落 public_result.credit_cost 的形状）
    if credit_cost is not None:
        result['credit_cost'] = credit_cost
    result = json.dumps(result, ensure_ascii=False)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''INSERT INTO agent_runners
                   (runner_id, tenant_id, scope_key, session_kind, session_id, actor_kind,
                    actor_id, user_id, service_id, source, client_request_id, input_digest,
                    input, profile_id, profile_fingerprint, checkpoint, status, attempt,
                    result, record_id)
               VALUES (%s,%s,'tenant:'||%s,'web',%s,'system','wecom_proxy',%s,
                       'wecom_proxy','wecom_proxy',%s,'d','{}'::jsonb,'agent-a','fp',
                       '{}'::jsonb,%s,%s,%s::jsonb,'rec_'||%s)''',
            (runner_id, tenant_id, tenant_id, session, USER,
             f'{runner_id}:1', status, attempt, result, str(_next_runner_seq[0])))
        conn.commit()
    return runner_id


def _insert_send(tenant_id, runner_id, *, state='succeeded', effect='none',
                 tool='wecom_message_send', session=None, started=None, text=None):
    invocation_id = str(uuid.uuid4())
    arguments = {'session': session or 'ws1.x', 'text': text or 'fixture response'}
    if tool == 'wecom_send_image':
        arguments = {'session': session or 'ws1.x', 'image_path': 'synthetic-image'}
    if tool == 'wecom_send_file':
        arguments = {'session': session or 'ws1.x', 'file_path': 'synthetic-file'}
    result = None
    if state == 'succeeded':
        result = json.dumps({'success': True, 'code': 'OK', 'effect': effect,
                             'data': {'verification': 'local-record', 'receipt_id': 'r1',
                                      'session': session or 'ws1.x',
                                      'verification_detail': {'method': 'local-record',
                                                              'message_id': 110,
                                                              'source_generation': 'gen-2'}}})
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''INSERT INTO local_tool_invocations
                   (id, tenant_id, user_id, session_id, device_id, tool_name, arguments_json,
                    state, effect, result_json, provider_key, business_kind, business_ref)
               VALUES (%s,%s,%s,'sess-proxy',%s,%s,%s::jsonb,%s,%s,%s::jsonb,'wecom',
                       'agent_runner',%s::jsonb)''',
            (invocation_id, tenant_id, USER, DEVICE, tool, json.dumps(arguments), state, effect, result,
             json.dumps({'runner_id': runner_id, 'execution_id': runner_id,
                         'tool_call_id': 'fixture-call', 'branch': 'main', 'ordinal': 0})))
        if session is not None:
            cursor.execute('''UPDATE local_tool_invocations SET arguments_json=%s::jsonb,
                                started_at=%s,finished_at=%s WHERE id=%s''',
                           (json.dumps(arguments), started,
                            started + timedelta(seconds=8), invocation_id))
        conn.commit()
    return invocation_id


@pytest.mark.asyncio
@pytest.mark.parametrize('observation,expected', [('exact', 'succeeded'), ('one_newline', 'succeeded'),
                                                  ('archived', 'succeeded'), ('original_fragment', 'succeeded'),
                                                  ('ambiguous', 'failed'),
                                                  ('outside_window', 'failed'), ('no_outbound', 'failed'),
                                                  ('still_running', 'reconcile_hold'),
                                                  ('pre_completion_read', 'reconcile_hold')])
async def test_next_read_settles_legacy_send_without_restarting_stopped_owner(tenant_id, observation, expected):
    locator = _locator(1)
    _register(tenant_id, locator)
    old = _create_started(tenant_id, [locator])
    old_target = _target_row(tenant_id, old['id'], locator)
    runner_id = _insert_runner(tenant_id, old_target['web_session_id'])
    batch = _make_batch(tenant_id, old['id'], locator, end=101, runner_id=runner_id, status='running')
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
    invocation_id = _insert_send(tenant_id, runner_id, state='unknown', effect='unknown',
                                 session=locator, started=started, text='请核对这个版本\n')
    proxy_settlement.adjudicate_batch(batch)
    assert proxy_tasks.request_stop(tenant_id, USER, old['id'])['status'] == 'stopped'
    new = _create_started(tenant_id, [locator])
    target = _target_row(tenant_id, new['id'], locator)
    item = {**target, 'target_id': target['id'], 'device_id': DEVICE, 'wecom_account_id': ACCOUNT}
    outgoing = {'msg_id': 102, 'side': 'self', 'sender_id': ACCOUNT, 'parse_trusted': True,
                'kind': 'text', 'text': '请核对这个版本\n', 'send_time': int(started.timestamp()) + 2}
    messages = []
    if observation == 'exact':
        messages = [outgoing]
    elif observation == 'one_newline':
        messages = [{**outgoing, 'text': outgoing['text'][:-1]}]
    elif observation == 'ambiguous':
        messages = [outgoing, {**outgoing, 'msg_id': 103}]
    elif observation == 'outside_window':
        messages = [{**outgoing, 'send_time': outgoing['send_time'] - 60}]
    elif observation == 'still_running':
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE local_tool_invocations SET state='running' WHERE id=%s", (invocation_id,))
            conn.commit()
    elif observation == 'pre_completion_read':
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE local_tool_invocations SET finished_at=%s WHERE id=%s',
                           (started + timedelta(seconds=8, milliseconds=250), invocation_id))
            cursor.execute('''INSERT INTO local_tool_invocations
                                (tenant_id,user_id,device_id,tool_name,arguments_json,state,business_kind,started_at)
                               VALUES (%s,%s,%s,'wecom_read_sessions','{}'::jsonb,'succeeded',
                                       'wecom_proxy_monitor_read',%s) RETURNING id''',
                           (tenant_id, USER, DEVICE, started + timedelta(seconds=8, milliseconds=100)))
            item['monitor_invocation_id'] = cursor.fetchone()['id']
            conn.commit()
    elif observation == 'archived':
        from src.wecom_conversation.archive import store_read_result

        stats = store_read_result(get_db_connection, tenant_id, USER,
            {'self_user_id': ACCOUNT, 'source_generation': 'gen-2',
             'sessions': [{'session': locator, 'messages': [outgoing]}]}, {'sessions': [locator]},
            device_id=DEVICE, invocation_id=str(uuid.uuid4()))
        assert stats['messages'] == 1
    elif observation == 'original_fragment':
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE local_tool_invocations SET result_json=%s::jsonb WHERE id=%s',
                           (json.dumps({'data': {'observed_chat': {'session': locator,
                               'source_generation': 'gen-2', 'messages': [outgoing]}}}), invocation_id))
            conn.commit()
    pages = [{'self_user_id': ACCOUNT, 'source_generation': 'gen-2', 'has_more': False,
              'sessions': [{'session': locator, 'messages': messages}]}]
    may_dispatch = await proxy_settlement.reconcile_target(item, {'id': DEVICE}, pages)
    assert may_dispatch is (expected != 'reconcile_hold')
    settled = proxy_tasks.get_batch(tenant_id, batch['id'])
    assert settled['status'] == expected and settled['runner_id'] == runner_id
    assert proxy_tasks.get_task(tenant_id, USER, old['id'])['status'] == 'stopped'
    if expected != 'reconcile_hold':
        assert settled['send_results'][0]['status'] == ('sent' if expected == 'succeeded' else 'not_sent')
        # The next turn can reserve the same session; the old send was never replayed.
        assert _make_batch(tenant_id, new['id'], locator, end=103)['status'] == 'pending'
    elif observation == 'pre_completion_read':
        # A parallel read that started before the send finished cannot settle
        # a missing outbound message. The next fresh read remains usable.
        item['monitor_invocation_id'] = None
        pages[0]['sessions'][0]['messages'] = [outgoing]
        assert await proxy_settlement.reconcile_target(item, {'id': DEVICE}, pages)
        assert proxy_tasks.get_batch(tenant_id, batch['id'])['status'] == 'succeeded'


@pytest.mark.parametrize('outbound_on', ['single_page', 'first_page', 'last_page'])
@pytest.mark.asyncio
async def test_monitor_does_not_replay_stopped_owners_inbound(scheduled, outbound_on):
    from .test_scheduled_delivery import _start_parallel_monitor, _claim_parallel_monitor, _result, _execute, _baseline
    from src.wecom_conversation import proxy_monitor

    group, auth = scheduled
    tenant_id, device_id, account = group
    locator = _locator(27)
    old = _start_parallel_monitor(scheduled, [locator])
    original_target = _target_row(tenant_id, old['id'], locator)
    runner = _insert_runner(tenant_id, original_target['web_session_id'])
    original = _make_batch(tenant_id, old['id'], locator, end=101, messages=[_peer(101)], runner_id=runner,
                           status='running')
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
    call = _insert_send(tenant_id, runner, state='unknown', effect='unknown', session=locator,
                        started=started, text='原消息已回复')
    _execute('UPDATE local_tool_invocations SET device_id=%s WHERE id=%s', (device_id, call))
    generation = _baseline()['generation']
    _execute("UPDATE bs_wecom_proxy_batches SET input_snapshot=jsonb_set(input_snapshot,'{source_generation}',to_jsonb(%s::text)) WHERE id=%s",
             (generation, original['id']))
    proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(tenant_id, original['id']))
    assert proxy_tasks.request_stop(tenant_id, USER, old['id'])['status'] == 'stopped'
    current = _start_parallel_monitor(scheduled, [locator])
    outbound = {'msg_id': 102, 'side': 'self', 'sender_id': account, 'parse_trusted': True,
                'kind': 'text', 'text': '原消息已回复', 'send_time': int(started.timestamp()) + 1}

    async def observe(messages, has_more):
        await proxy_monitor.run_tick(group)
        read = await _claim_parallel_monitor(auth)
        await _result(auth, read, success=True, effect='none', data={
            'cursor': 'wb1.more' if has_more else 'wb1.complete', 'source_generation': generation,
            'self_user_id': account, 'has_more': has_more,
            'sessions': [{'session': locator, 'messages': messages}],
        })
        await proxy_monitor.run_tick(group)

    if outbound_on == 'single_page':
        await observe([_peer(101), outbound, _peer(103), _peer(103)], False)
    else:
        first = [_peer(101), outbound] if outbound_on == 'first_page' else [_peer(101)]
        await observe(first, True)
        assert proxy_tasks.get_batch(tenant_id, original['id'])['status'] == 'reconcile_hold'
        second = [outbound, _peer(103)] if outbound_on == 'last_page' else [_peer(103)]
        await observe(second, False)
    settled = proxy_tasks.get_batch(tenant_id, original['id'])
    assert settled['status'] == 'succeeded' and settled['send_results'][0]['status'] == 'sent'
    assert proxy_tasks.get_task(tenant_id, USER, old['id'])['status'] == 'stopped'
    assert not _execute('SELECT 1 FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s',
                        (tenant_id, current['id']))
    await observe([_peer(101), _peer(103)], False)
    created = _execute('SELECT input_snapshot FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s',
                       (tenant_id, current['id']))
    assert [[message['msg_id'] for message in row['input_snapshot']['messages']] for row in created] == [[103]]
    assert next(message for message in created[0]['input_snapshot']['timeline']
                if message['msg_id'] == 102)['text'] == outbound['text']


@pytest.mark.parametrize('ambiguous_receipt', [False, True])
@pytest.mark.asyncio
async def test_lost_reply_receipt_is_observed_then_inbound_is_read_afresh(scheduled, ambiguous_receipt):
    from .test_scheduled_delivery import _start_parallel_monitor, _claim_parallel_monitor, _result, _execute, _baseline
    from src.wecom_conversation import proxy_dispatcher, proxy_monitor

    group, auth = scheduled
    tenant_id, device_id, account = group
    locator = _locator(28)
    task = _start_parallel_monitor(scheduled, [locator])
    target = _target_row(tenant_id, task['id'], locator)
    generation = _baseline()['generation']
    runner = _insert_runner(tenant_id, target['web_session_id'])
    original = _make_batch(tenant_id, task['id'], locator, end=101, messages=[_peer(101)], runner_id=runner,
                           status='running')
    _execute("UPDATE bs_wecom_proxy_batches SET input_snapshot=jsonb_set(input_snapshot,'{source_generation}',to_jsonb(%s::text)) WHERE id=%s",
             (generation, original['id']))

    async def read_round(purpose, cursor, *messages):
        await proxy_monitor.run_tick(group)
        read = await _claim_parallel_monitor(auth)
        saved = _execute('SELECT arguments_json,business_ref FROM local_tool_invocations WHERE tenant_id=%s AND id=%s',
                         (tenant_id, read['invocation_id']))[0]
        assert saved['business_ref']['monitor_purpose'] == purpose
        assert saved['arguments_json']['cursor'] == _baseline()['cursor']
        await _result(auth, read, success=True, effect='none', data={
            'cursor': cursor, 'source_generation': generation, 'self_user_id': account, 'has_more': False,
            'sessions': [{'session': locator, 'messages': list(messages)}],
        })
        await proxy_monitor.run_tick(group)

    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
    invocation = _insert_send(tenant_id, runner, state='unknown', effect='unknown', session=locator,
                              started=started, text='待核定原回复')
    _execute('UPDATE local_tool_invocations SET device_id=%s WHERE id=%s', (device_id, invocation))
    if ambiguous_receipt:
        _execute('UPDATE local_tool_invocations SET result_json=%s::jsonb WHERE id=%s',
                 (json.dumps({'data': {'localdb_verification': [{'reason': 'ambiguous'}]}}), invocation))
    await proxy_dispatcher.run_tick(group)
    assert proxy_tasks.get_batch(tenant_id, original['id'])['status'] == 'reconcile_hold'
    await read_round('observation', 'wb1.observation-only', _peer(102))
    retired = proxy_tasks.get_batch(tenant_id, original['id'])
    assert retired['status'] == 'failed' and retired['runner_id'] == runner
    evidence = 'SEND_OUTBOUND_AMBIGUOUS' if ambiguous_receipt else 'SEND_NOT_OBSERVED'
    assert retired['send_results'][0]['evidence'] == evidence
    assert _target_row(tenant_id, task['id'], locator)['processed_position'] == 100
    assert not _execute('SELECT 1 FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND id<>%s',
                        (tenant_id, original['id']))

    await read_round('inbound', 'wb1.inbound', _peer(103))
    newer, = _execute('SELECT input_snapshot FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND id<>%s',
                      (tenant_id, original['id']))
    assert [message['msg_id'] for message in newer['input_snapshot']['messages']] == [101, 103]
    assert newer['input_snapshot']['unconfirmed_send'] is ambiguous_receipt


def _batch_row(tenant_id, batch_id):
    return proxy_tasks.get_batch(tenant_id, batch_id)


@pytest.mark.parametrize('first_result', ['failed', 'sent', 'sent_from_receipt', 'sent_at_segment_boundary'])
@pytest.mark.parametrize('reply_to_next', [False, True])
@pytest.mark.asyncio
async def test_next_reply_reads_after_settlement_and_submits_fresh_timeline(
        scheduled, monkeypatch, first_result, reply_to_next):
    from unittest.mock import AsyncMock

    from src.local_tools import api as runtime
    from src.wecom_conversation import proxy_api, proxy_dispatcher, proxy_monitor

    from .test_proxy_dispatcher import _ClientStub, _submit_response
    from .test_scheduled_delivery import _start_parallel_monitor, _claim_parallel_monitor, _result, _execute, _baseline

    group, auth = scheduled
    tenant_id, device_id, account = group
    locator, other_locator = _locator(45), _locator(46)
    task = _start_parallel_monitor(scheduled, [locator, other_locator])
    generation = _baseline()['generation']
    base_cursor = _baseline()['cursor']
    target = _target_row(tenant_id, task['id'], locator)

    def new_runner(_body):
        return _submit_response(_insert_runner(tenant_id, target['web_session_id'], status='queued'))

    client = _ClientStub(responses=[new_runner, new_runner])
    monkeypatch.setattr(proxy_dispatcher, '_agent_allowed', AsyncMock(return_value=True))
    monkeypatch.setattr(proxy_dispatcher, '_proxy_client', lambda: client)
    monkeypatch.setattr(proxy_api, '_read_sessions_call', AsyncMock(return_value=(None, {'code': 'BUSY'})))

    async def send_page(read, cursor, *messages, has_more=False):
        await _result(auth, read, success=True, effect='none', data={
            'cursor': cursor, 'source_generation': generation, 'self_user_id': account,
            'has_more': has_more, 'sessions': [{'session': read['arguments']['sessions'][0],
                                               'messages': list(messages)}],
        })

    def batches():
        return _execute('SELECT * FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s '
                        'AND session=%s ORDER BY id', (tenant_id, task['id'], locator))

    def finish(batch, *, status='completed', needs_reply=False, send=False, outbound_id=104):
        result = {'output': json.dumps(_end_json(batch, needs_reply=needs_reply))}
        _execute('UPDATE agent_runners SET status=%s,result=%s::jsonb WHERE runner_id=%s',
                 (status, json.dumps(result), batch['runner_id']))
        if send:
            call = _insert_send(tenant_id, batch['runner_id'], state='succeeded', effect='applied', session=locator,
                                started=datetime.now(timezone.utc) - timedelta(minutes=1), text='对 101 的迟到答复')
            receipt = {'data': {'verification': 'local-record', 'session': locator, 'receipt_id': 'verified',
                                'verification_detail': {'message_id': outbound_id, 'source_generation': generation}}}
            _execute('UPDATE local_tool_invocations SET device_id=%s,result_json=%s::jsonb WHERE id=%s',
                     (device_id, json.dumps(receipt), call))

    await proxy_monitor.run_tick(group)
    first_reads = {read['arguments']['sessions'][0]: read
                   for read in [await _claim_parallel_monitor(auth), await _claim_parallel_monitor(auth)]}
    prior_message = _peer(101, '101 原问题', send_time=1760000101)
    await send_page(first_reads[locator], 'wb1.after101', prior_message)
    await send_page(first_reads[other_locator], 'wb1.other')
    await proxy_monitor.run_tick(group)
    await proxy_dispatcher.run_tick(group)
    first, = batches()
    assert first['status'] == 'running'
    assert len(client.requests) == 1

    await proxy_monitor.run_tick(group)
    other = await _claim_parallel_monitor(auth)
    assert other['arguments']['sessions'] == [other_locator]
    assert not (await runtime.runtime_claim(wait=0, parallel_only=True, device=auth)).get('invocation_id')
    await send_page(other, 'wb1.other-idle')

    failed = first_result == 'failed'
    finish(first, status='failed' if failed else 'completed', needs_reply=True, send=not failed)
    await proxy_dispatcher.run_tick(group)
    assert batches()[0]['status'] == ('failed' if failed else 'succeeded')
    assert _target_row(tenant_id, task['id'], locator)['processed_position'] == (100 if failed else 101)

    segment_boundary = first_result == 'sent_at_segment_boundary'
    if segment_boundary:
        monkeypatch.setattr(proxy_monitor, 'READ_MAX_PAGES', 1)
    await proxy_monitor.run_tick(group)
    fresh = await _claim_parallel_monitor(auth)
    assert fresh['arguments']['sessions'] == [locator]
    assert fresh['arguments']['cursor'] == (base_cursor if failed else 'wb1.after101')
    inbound = _peer(103, '103 新问题', send_time=1760000103,
                    mentions=[{'kind': 'user', 'user_id': account}])
    await send_page(fresh, 'wb1.page2', *([prior_message] if failed else []), inbound, has_more=True)
    await proxy_monitor.run_tick(group)
    if segment_boundary:
        assert len(batches()) == 2  # At the bound, the established send receipt supplies the outbound.
    else:
        assert len(batches()) == 1
        await proxy_monitor.run_tick(group)
        candidates = [await _claim_parallel_monitor(auth), await _claim_parallel_monitor(auth)]
        second_page = next(call for call in candidates if call['arguments']['sessions'] == [locator])
        assert second_page['arguments']['cursor'] == 'wb1.page2'
        outbound = _peer(104, '对 101 的迟到答复', side='self', sender_id=account, send_time=1760000104)
        await send_page(second_page, 'wb1.after104', *([outbound] if first_result == 'sent' else []))
        await proxy_monitor.run_tick(group)
    await proxy_dispatcher.run_tick(group)

    _, next_batch = batches()
    assert next_batch['id'] != first['id'] and next_batch['batch_end_msg_id'] == 103
    assert [message['msg_id'] for message in next_batch['input_snapshot']['messages']] == ([101, 103] if failed else [103])
    method, path, body = client.requests[1]
    assert (method, path) == ('POST', '/v1/runners')
    assert body['client_request_id'] != client.requests[0][2]['client_request_id']
    assert body['prompt_augmentations'][0] == 'reply'
    assert '必须回复' not in body['prompt_augmentations'][1]
    if failed:
        assert body['text'].index('101 原问题') < body['text'].index('103 新问题')
    else:
        assert body['text'].index('103 新问题') < body['text'].index('对 101 的迟到答复')
        assert '本人' in body['text']

    finish(next_batch, needs_reply=reply_to_next, send=reply_to_next, outbound_id=105)
    await proxy_dispatcher.run_tick(group)
    assert batches()[-1]['status'] == 'succeeded'
    committed = _target_row(tenant_id, task['id'], locator)
    assert committed['processed_position'] == 103
    assert committed['wb1_cursor'] == ('wb1.page2' if segment_boundary else 'wb1.after104')


def _target_row(tenant_id, task_id, session):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT * FROM bs_wecom_proxy_task_sessions
                          WHERE tenant_id=%s AND task_id=%s AND session=%s''',
                       (tenant_id, task_id, session))
        return dict(cursor.fetchone())


def _end_json(batch, *, needs_reply=True, replies=None, unanswered=None):
    return {'schema_version': 1, 'batch_id': str(batch['id']), 'task_id': str(batch['task_id']),
            'session': batch['session'], 'batch_end_msg_id': batch['batch_end_msg_id'],
            'needs_reply': needs_reply, 'replies': replies or [], 'unanswered': unanswered or []}


def test_send_facts_classification_fail_closed():
    """发送事实三分类的 fail-closed 方向：succeeded 确认；failed/cancelled 且
    effect=none 证明未发送；其余（unknown/非终态/effect 不明）不可证明。"""
    confirmed, unprovable = classify_send_facts([
        {'state': 'succeeded', 'effect': 'none'},
        {'state': 'failed', 'effect': 'none'},
        {'state': 'cancelled', 'effect': 'none'},
        {'state': 'unknown', 'effect': None},
        {'state': 'failed', 'effect': 'unknown'},
        {'state': 'running', 'effect': None},
    ])
    assert len(confirmed) == 1 and len(unprovable) == 3


def test_parse_end_json_strict():
    batch = {'id': 5, 'task_id': 9, 'session': 'ws1.abc', 'batch_end_msg_id': 100}
    good = _end_json(batch)
    assert parse_end_json(json.dumps(good), batch) == good
    # 非 JSON/围栏包裹/缺字段/标识不符 → None（不猜成功）
    assert parse_end_json('好的，处理完成', batch) is None
    assert parse_end_json('```json\n' + json.dumps(good) + '\n```', batch) is None
    missing = {k: v for k, v in good.items() if k != 'needs_reply'}
    assert parse_end_json(json.dumps(missing), batch) is None
    assert parse_end_json(json.dumps({**good, 'batch_end_msg_id': 105}), batch) is None


# ==================== 纯函数：五条按序规则 ====================

_BATCH = {'id': 5, 'task_id': 9, 'session': 'ws1.abc', 'batch_end_msg_id': 100}


def _eval(runner_status, send_rows, *, retry=0, end_raw=None):
    return evaluate_end(runner_status, end_raw, send_rows,
                        retry_count=retry, batch=_BATCH)


def test_rule1_no_reply_needed_advances():
    """模型明确无需回复且没有发送调用时保存处理位置。"""
    end_raw = json.dumps(_end_json(_BATCH, needs_reply=False), ensure_ascii=False)
    verdict = _eval('completed', [], end_raw=end_raw)
    assert verdict['action'] == 'advance' and verdict['reason'] == 'no_reply_needed'


def test_rule2_confirmed_send_waits_for_automatic_settlement_of_other_send():
    """同批还有不明发送时先核对全部原调用，无需再次回答本批。"""
    verdict = _eval('completed', [{'state': 'succeeded', 'effect': 'none'},
                                  {'state': 'unknown', 'effect': None},
                                  {'state': 'failed', 'effect': 'none'}], end_raw='不是JSON')
    assert verdict['action'] == 'reconcile_hold'
    assert verdict['end_json'] is None  # 非 JSON 不猜成功，原样不保存结构


def test_rule3_zero_send_retry_once_then_fail():
    """零发送且全部证明未发送 → 重试一次；再失败结束本批。"""
    end_raw = json.dumps(_end_json(_BATCH, needs_reply=True), ensure_ascii=False)
    first = _eval('completed', [{'state': 'failed', 'effect': 'none'}], retry=0,
                  end_raw=end_raw)
    assert first['action'] == 'retry' and first['reason'] == 'zero_send_retry'
    second = _eval('completed', [{'state': 'failed', 'effect': 'none'}], retry=1,
                   end_raw=end_raw)
    assert second['action'] == 'fail' and second['reason'] == 'zero_send_retry_exhausted'
    # 无任何发送调用同样走重试
    assert _eval('completed', [], end_raw=end_raw)['action'] == 'retry'


def test_rule3_applies_to_failed_runner_with_zero_send():
    """Runner 终态失败＋零发送 → 同③重试一次（不恢复终态 Runner，换新执行）。"""
    assert _eval('failed', [], retry=0)['action'] == 'retry'
    assert _eval('failed', [{'state': 'failed', 'effect': 'none'}], retry=0)['action'] == 'retry'
    assert _eval('failed', [], retry=1)['action'] == 'fail'


def test_rule4_unproven_send_reconcile_hold():
    """④发生过发送调用且任一次无法证明未发送且无确认 → reconcile_hold 不重发。"""
    for row in ({'state': 'unknown', 'effect': None},
                {'state': 'failed', 'effect': 'unknown'},
                {'state': 'cancelled', 'effect': 'partial'}):
        verdict = _eval('completed', [{'state': 'failed', 'effect': 'none'}, row], retry=0)
        assert verdict['action'] == 'reconcile_hold', row
    # Runner 失败＋unknown 同样规则 4（失败 Runner 也可能有在途 unknown）
    assert _eval('failed', [{'state': 'unknown', 'effect': None}], retry=0)['action'] \
        == 'reconcile_hold'


def test_rule4_precedence_over_no_reply_decision_when_send_unknown():
    """@我＋unknown 发送：规则 4 优先于规则 3/5（先对账，不自动重发）。"""
    verdict = _eval('completed', [{'state': 'unknown', 'effect': None}], retry=0)
    assert verdict['action'] == 'reconcile_hold'


# ==================== 落库编排 ====================

def _adjudicate(tenant_id, batch):
    return proxy_settlement.adjudicate_batch(batch)


def test_adjudicate_advance_updates_position_and_end_json(tenant_id):
    """核定推进：批次 succeeded＋end_json 原样落库＋processed_position→冻结上界。"""
    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    snapshot_messages = [_peer(97), _peer(100, mentions=[{'kind': 'user', 'user_id': 'c9'}])]
    batch = _make_batch(tenant_id, task['id'], locator, end=100, messages=snapshot_messages,
                        runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=True,
                                                           replies=[{'inbound_msg_ids': [97],
                                                                     'text': '好的'}]),
                                                 ensure_ascii=False))
    _insert_send(tenant_id, runner_id, state='succeeded')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'advance' and verdict['reason'] == 'confirmed_send'
    row = _batch_row(tenant_id, batch['id'])
    assert row['status'] == 'succeeded' and row['end_json']['replies'][0]['text'] == '好的'
    target = _target_row(tenant_id, task['id'], locator)
    assert target['processed_position'] == 100  # 推进只到冻结上界
    assert row['finished_at'] is not None


def test_adjudicate_position_100_next_batch_from_101(tenant_id):
    """100/101-109/110 位置语义：本批推进只到 100；101 起留给下批（监控游标已保证，
    此处验证推进值不被 end JSON 或 later_seen 覆盖）。"""
    locator = _locator(2)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(100)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=False),
                                                 ensure_ascii=False))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    target = _target_row(tenant_id, task['id'], locator)
    assert target['processed_position'] == 100


@pytest.mark.asyncio
async def test_zero_send_failure_restarts_read_once_then_waits_for_new_inbound(tenant_id):
    from .test_proxy_monitor import _page, _tick

    locator = _locator(3)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    original = _peer(101)
    base_cursor = _target_row(tenant_id, task['id'], locator)['wb1_cursor']

    def rows():
        with get_db_connection() as conn:
            db = conn.cursor()
            db.execute('SELECT * FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s ORDER BY id',
                       (tenant_id, task['id']))
            return db.fetchall()

    async def read_round(*messages):
        read = await _tick([(_page(locator, messages, cursor='wb1.replayed'), None)])
        assert read.await_args.args[3]['cursor'] == base_cursor

    for retry_count, credit in enumerate((0.30, 0.25)):
        await read_round(original)
        batch = rows()[-1]
        assert len(rows()) == retry_count + 1 and batch['retry_count'] == retry_count
        runner = _insert_runner(tenant_id, batch['web_session_id'],
                                output=json.dumps(_end_json(batch)), credit_cost=credit)
        with get_db_connection() as conn:
            proxy_tasks.transition_batch_in_tx(conn.cursor(), tenant_id, batch['id'], 'running', runner_id=runner)
            conn.commit()
        _adjudicate(tenant_id, _batch_row(tenant_id, batch['id']))
        settled = _batch_row(tenant_id, batch['id'])
        assert settled['status'] == 'failed' and settled['runner_id'] == runner
        assert settled['credit_cost'] == pytest.approx(credit)

    await read_round(original)
    await read_round(original, _peer(102, side='self'))
    assert len(rows()) == 2
    assert _target_row(tenant_id, task['id'], locator)['processed_position'] == 100
    await read_round(original, _peer(103))
    _, _, recovered = rows()
    assert recovered['status'] == 'pending' and recovered['retry_count'] == 0
    assert [entry['msg_id'] for entry in recovered['input_snapshot']['messages']] == [101, 103]


def test_adjudicate_unknown_send_reconcile_hold(tenant_id):
    """回执无法证明未发送（unknown）→ reconcile_hold，不自动重发不推进。"""
    locator = _locator(4)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=True,
                                                           replies=[], unanswered=[
                                                               {'msg_id': 99, 'reason': 'unknown'}]),
                                                 ensure_ascii=False))
    _insert_send(tenant_id, runner_id, state='unknown', effect='unknown')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'reconcile_hold'
    row = _batch_row(tenant_id, batch['id'])
    assert row['status'] == 'reconcile_hold'
    target = _target_row(tenant_id, task['id'], locator)
    assert target['status'] == 'active'  # 目标不停住，仅批次挂起待人工
    assert target['processed_position'] == 100  # 不推进


@pytest.mark.asyncio
async def test_adjudicate_mixed_results_are_resolved_per_original_call(tenant_id):
    """同一批混合成功和缺回执时保留各自结果，并在下轮放行。"""
    locator = _locator(5)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(98), _peer(100)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(
                                   _end_json(batch, needs_reply=True,
                                             replies=[{'inbound_msg_ids': [98], 'text': '在的',
                                                       'receipt_id': 'r1',
                                                       'verification': 'local-record'}],
                                             unanswered=[{'msg_id': 100, 'reason': 'send_failed',
                                                          'cli_error': {'code': 'UI_CHANGED'}}]),
                                   ensure_ascii=False))
    sent = _insert_send(tenant_id, runner_id, state='succeeded', session=locator,
                        started=datetime.now(timezone.utc), text='在的')
    _insert_send(tenant_id, runner_id, state='unknown', effect='unknown')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'reconcile_hold'
    target = _target_row(tenant_id, task['id'], locator)
    item = {**target, 'target_id': target['id'], 'device_id': DEVICE, 'wecom_account_id': ACCOUNT}
    assert await proxy_settlement.reconcile_target(item, {'id': DEVICE}, [
        {'self_user_id': ACCOUNT, 'source_generation': 'gen-2', 'sessions': []}])
    row = _batch_row(tenant_id, batch['id'])
    assert row['status'] == 'succeeded' and row['end_json']['unanswered'][0]['msg_id'] == 100
    assert {result['status'] for result in row['send_results']} == {'sent', 'not_sent'}
    assert any(result['invocation_id'] == sent and result['status'] == 'sent' for result in row['send_results'])


def test_adjudicate_mention_allows_model_no_reply_decision(tenant_id):
    """明确提及随原文提供，模型判断无需回复后允许正常结案。"""
    locator = _locator(6)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99, mentions=[{'kind': 'user', 'user_id': ACCOUNT,
                                                       'name': '我'}])],
                        runner_id=None)
    assert batch['input_snapshot']['messages'][0]['mentions'][0]['user_id'] == ACCOUNT
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=False),
                                                 ensure_ascii=False))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'advance'
    assert _batch_row(tenant_id, batch['id'])['status'] == 'succeeded'


def test_adjudicate_invalid_end_json_not_guess_success(tenant_id):
    """非 JSON 输出＋零发送：不猜成功——按规则 3 重试一次并留 cli_error。"""
    locator = _locator(7)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'], output='已处理完成。')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'retry' and verdict['end_json'] is None
    row = _batch_row(tenant_id, batch['id'])
    assert row['status'] == 'failed' and row['end_json'] is None


def test_detail_projection_returns_end_json(tenant_id):
    """任务详情投影返回批次 end_json（P4 评审缺口：回复文本＋CLI 证据可展示）。"""
    locator = _locator(8)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=False),
                                                 ensure_ascii=False))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    detail = proxy_tasks.get_task_detail(tenant_id, USER, task['id'])
    rows = [item for item in detail['batches'] if item['id'] == batch['id']]
    assert rows and rows[0]['end_json']['needs_reply'] is False
    assert rows[0]['runner_id'] == runner_id and rows[0]['status'] == 'succeeded'


def test_adjudicate_settles_stop_requested(tenant_id):
    """停止请求在批次核定离开 running 后收敛 stopped（复用 P4 语义）。"""
    locator = _locator(9)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=False),
                                                 ensure_ascii=False))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        cursor.execute('''UPDATE bs_wecom_proxy_tasks SET stop_requested=TRUE
                          WHERE id=%s AND tenant_id=%s''', (task['id'], tenant_id))
        conn.commit()
    _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT status FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s',
                       (task['id'], tenant_id))
        assert cursor.fetchone()['status'] == 'stopped'


# ==================== 批次回答积分落库（P7 评审补充，加性） ====================

def test_adjudicate_persists_runner_credit_cost(tenant_id):
    """核定推进同事务落 Runner 结算积分（public_result.credit_cost → 批次列）。"""
    locator = _locator(9)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'],
                               output=json.dumps(_end_json(batch, needs_reply=False),
                                                 ensure_ascii=False),
                               credit_cost=0.42)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    verdict = _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))
    assert verdict['action'] == 'advance'
    row = _batch_row(tenant_id, batch['id'])
    assert row['status'] == 'succeeded'
    assert row['credit_cost'] == pytest.approx(0.42)


def test_adjudicate_without_terminal_result_writes_no_credit(tenant_id):
    """中断 Runner 无终态 result（无 credit_cost 字段）：不写不猜 0，保持原值。"""
    locator = _locator(11)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    batch = _make_batch(tenant_id, task['id'], locator, end=100,
                        messages=[_peer(99)], runner_id=None)
    runner_id = _insert_runner(tenant_id, batch['web_session_id'], status='interrupted',
                               attempt=5)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running',
                                           runner_id=runner_id)
        conn.commit()
    assert _adjudicate(tenant_id, proxy_tasks.get_batch(tenant_id, batch['id']))['action'] == 'retry'
    assert _batch_row(tenant_id, batch['id'])['credit_cost'] == 0


def test_runner_credit_cost_pure_extraction():
    """非数值/缺字段返回 None；布尔与字符串不当作积分。"""
    assert proxy_settlement._runner_credit_cost({'credit_cost': 1.5}) == 1.5
    assert proxy_settlement._runner_credit_cost({'credit_cost': 2}) == 2.0
    assert proxy_settlement._runner_credit_cost({'credit_cost': True}) is None
    assert proxy_settlement._runner_credit_cost({'credit_cost': '0.5'}) is None
    assert proxy_settlement._runner_credit_cost({'output': 'x'}) is None
    assert proxy_settlement._runner_credit_cost(None) is None
