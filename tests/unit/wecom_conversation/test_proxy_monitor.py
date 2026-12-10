"""代理任务监控循环测试（隔离库＋假 Runtime 回执）：位置三事实、队列占用与
单未决批不变式、重启恢复、停止语义、失败分流。受信调用沿 P4 API 测试的 mock 缝
（proxy_api._read_sessions_call / _task_device）。"""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture(autouse=True)
def _require_db(db_ready):
    yield


from src.db.database import get_db_connection
from src.wecom_conversation import archive, proxy_api, proxy_monitor, proxy_tasks
from src.wecom_conversation.service import ConversationServiceError

DEVICE = '11111111-1111-1111-1111-111111111111'
ACCOUNT = 'acc1'
USER = 'user-1'


# ==================== 构造工具 ====================

def _locator(number, account=ACCOUNT):
    value = {'account': account, 'conversation_id': f'R:group-{number}'}
    return 'ws1.' + base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')


def _register(tenant_id, locator, device=DEVICE):
    with get_db_connection() as conn:
        row, _ = archive.register_scope(conn, tenant_id, USER, locator,
                                        name='售前群', kind='group', device_id=device,
                                        reason='manual_add')
        conn.commit()
    return row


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


def _peer(msg_id, text='在吗', **overrides):
    message = {'msg_id': msg_id, 'side': 'peer', 'system': False, 'text': text,
               'sender_id': 'customer-1', 'sender_name': '客户',
               'sender_platform': 'wecom', 'send_time': 1760000000,
               'mentions': [], 'mentions_complete': True}
    message.update(overrides)
    return message


def _self(msg_id, **overrides):
    return _peer(msg_id, side='self', **overrides)


def _system_msg(msg_id):
    return _peer(msg_id, system=True)


def _page(locator, messages, *, cursor='wb1.next', generation='gen-1',
          has_more=False, failed=None):
    return {'self_user_id': ACCOUNT, 'source_generation': generation, 'cursor': cursor,
            'has_more': has_more, 'failed': list(failed or []),
            'sessions': [{'session': locator, 'messages': list(messages)}]}


def _err_stub(message, code):
    return {'code': code, 'message': message}


async def _tick(read_pages, *, batch_created=None):
    """跑一轮监控；read_pages 为 _read_sessions_call 的返回序列 [(data, error)]。"""
    with patch.object(proxy_api, '_task_device', AsyncMock(
            return_value=({'id': DEVICE}, None))), \
         patch.object(proxy_api, '_read_sessions_call',
                      AsyncMock(side_effect=read_pages)) as read:
        created = await proxy_monitor.run_tick()
    if batch_created is not None:
        assert created is batch_created
    return read


def _make_batch(tenant_id, task_id, session, *, web_session_id='wecom_proxy_x'):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        batch = proxy_tasks.create_batch_in_tx(
            cursor, tenant_id, USER, task_id=task_id, session=session,
            batch_end_msg_id=100, input_snapshot=None, agent_id='agent-a',
            instruction_snapshot='I', web_session_id=web_session_id)
        conn.commit()
    return batch


def _task_row(tenant_id, task_id):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s',
                       (task_id, tenant_id))
        return dict(cursor.fetchone())


def _target_rows(tenant_id, task_id):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT * FROM bs_wecom_proxy_task_sessions
                          WHERE tenant_id=%s AND task_id=%s ORDER BY id''',
                       (tenant_id, task_id))
        return [dict(row) for row in cursor.fetchall()]


def _target(tenant_id, task_id, locator):
    return [item for item in _target_rows(tenant_id, task_id)
            if item['session'] == locator][0]


def _batch_rows(tenant_id, task_id):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT * FROM bs_wecom_proxy_batches
                          WHERE tenant_id=%s AND task_id=%s ORDER BY id''',
                       (tenant_id, task_id))
        return [dict(row) for row in cursor.fetchall()]


# ==================== 1. 位置三事实与候选消费 ====================

@pytest.mark.asyncio
async def test_candidates_freeze_both_positions_until_adjudication(tenant_id):
    """候选与完整读取范围落入新批，两个已确认位置等批次结案再推进。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    read = await _tick([(_page(locator, [_peer(101), _self(107), _peer(105)],
                               cursor='wb1.pos-1'), None)], batch_created=True)
    read.assert_awaited_once()
    assert not proxy_monitor.group_lock((tenant_id, DEVICE, ACCOUNT)).locked()
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 1 and batches[0]['status'] == 'pending'
    assert batches[0]['batch_end_msg_id'] == 105  # 本批候选最大 msg_id（≤ 读取位置 107）
    snapshot = batches[0]['input_snapshot']
    assert snapshot['schema_version'] == 1 and snapshot['session'] == locator
    assert [item['msg_id'] for item in snapshot['messages']] == [101, 105]  # 自己 107 不入批
    assert snapshot['messages'][0]['sender_id'] == 'customer-1'  # 原文与身份入快照
    assert snapshot['messages'][0]['text'] == '在吗'
    target = _target(tenant_id, task['id'], locator)
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert snapshot['read_range'] == {'start_cursor': 'wb1.base-0', 'end_cursor': 'wb1.pos-1'}
    assert target['processed_position'] == 100  # 保持（推进语义属 P6 核定）
    assert target['latest_seen_msg_id'] == 107  # 本轮最大 msg_id（含自己消息）
    assert target['source_generation'] == 'gen-1'


@pytest.mark.asyncio
async def test_no_candidates_creates_zero_batch(tenant_id):
    """无候选（自己/系统消息）：零批次，只更新 latest_seen 与读取游标。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    await _tick([(_page(locator, [_self(103), _system_msg(104)],
                        cursor='wb1.pos-2'), None)], batch_created=False)
    assert _batch_rows(tenant_id, task['id']) == []
    target = _target(tenant_id, task['id'], locator)
    assert target['wb1_cursor'] == 'wb1.pos-2'
    assert target['latest_seen_msg_id'] == 104
    assert target['processed_position'] == 100


@pytest.mark.asyncio
async def test_peer_messages_at_or_below_processed_position_not_candidates(tenant_id):
    """msg_id ≤ processed_position 的 peer 消息不重复激活（去重幂等）。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    await _tick([(_page(_locator(1), [_peer(99), _peer(100)],
                        cursor='wb1.pos-3'), None)])
    assert _batch_rows(tenant_id, task['id']) == []


@pytest.mark.asyncio
async def test_multi_page_drain_merges_single_batch(tenant_id):
    """has_more 有界排空：多页候选合并一个批次，游标取末页读取位置。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    page1 = _page(locator, [_peer(101)], cursor='wb1.mid', has_more=True)
    page2 = _page(locator, [_peer(105), _self(106)], cursor='wb1.tail')
    await _tick([(page1, None), (page2, None)])
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 1
    assert batches[0]['batch_end_msg_id'] == 105
    assert [item['msg_id'] for item in batches[0]['input_snapshot']['messages']] == [101, 105]
    target = _target(tenant_id, task['id'], locator)
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert batches[0]['input_snapshot']['read_range']['end_cursor'] == 'wb1.tail'
    assert target['latest_seen_msg_id'] == 106


# ==================== 2. 竞争：单未决批不变式与队列占用 ====================

@pytest.mark.asyncio
async def test_same_session_single_undecided_batch_invariant(tenant_id):
    """同会话单未决批不变式：重复/并发触发下不双建（部分唯一索引判出）。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        with pytest.raises(ConversationServiceError) as exc:
            proxy_tasks.create_batch_in_tx(
                cursor, tenant_id, USER, task_id=task['id'], session=locator,
                batch_end_msg_id=105, input_snapshot=None, agent_id='agent-a',
                instruction_snapshot='I', web_session_id='wecom_proxy_x')
        assert exc.value.code == 'PROXY_BATCH_OCCUPIED'
    assert len(_batch_rows(tenant_id, task['id'])) == 1


@pytest.mark.asyncio
async def test_running_batch_blocks_whole_group_read(tenant_id):
    """A 会话有 running 批（Runner 执行中）：整组本轮零读取（设计 §9.3 队列占用
    覆盖监控读与回答两阶段），B 会话也不读，Runner 结束或进入等待后再补读。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    task = _create_started(tenant_id, [_locator(1), _locator(2)])
    locator1, locator2 = _locator(1), _locator(2)
    batch = _make_batch(tenant_id, task['id'], locator1)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        conn.commit()
    read = await _tick([(_page(locator2, [_peer(201)], cursor='wb1.p2'), None)])
    read.assert_not_awaited()  # 组级占用：B 会话也不读
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 1 and batches[0]['status'] == 'running'  # 不新建批


@pytest.mark.asyncio
async def test_session_level_occupation_skips_only_that_session(tenant_id):
    """waiting（Runner 已释放）不阻塞组级读取：A 会话不读，B 会话正常读建批。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    task = _create_started(tenant_id, [_locator(1), _locator(2)])
    locator1, locator2 = _locator(1), _locator(2)
    batch = _make_batch(tenant_id, task['id'], locator1)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'waiting')
        conn.commit()
    read = await _tick([(_page(locator2, [_peer(201)], cursor='wb1.p2'), None)])
    assert read.await_count == 1  # 组未被 running 批阻塞
    assert read.await_args.args[3]['sessions'] == [locator2]  # 仅占用会话跳过
    batches = _batch_rows(tenant_id, task['id'])
    assert len([item for item in batches if item['session'] == locator1]) == 1  # A 不重读重建
    # （tick 内恢复机制把 waiting 重排为 pending 属设计行为；A 的会话仍被该批占用）
    assert [item for item in batches
            if item['session'] == locator2][0]['batch_end_msg_id'] == 201


@pytest.mark.asyncio
async def test_serial_monitor_reads_reconcile_hold_behind_pending_and_waiting(tenant_id):
    """旧设备排队时仍可读取需核销的会话，并消费其后新的入站。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    _register(tenant_id, _locator(3))
    task = _create_started(tenant_id, [_locator(1), _locator(2), _locator(3)])
    statuses = {'pending': _locator(1), 'waiting': _locator(2),
                'reconcile_hold': _locator(3)}
    for status, locator in statuses.items():
        batch = _make_batch(tenant_id, task['id'], locator)
        with get_db_connection() as conn:
            cursor = conn.cursor()
            if status != 'pending':
                proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
                proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], status)
            conn.commit()
    locator = statuses['reconcile_hold']
    read = await _tick([(_page(locator, [_peer(101)]), None)], batch_created=False)
    read.assert_awaited_once()
    assert read.await_args.args[3]['sessions'] == [locator]
    assert [(row['status'], row['batch_end_msg_id']) for row in _batch_rows(tenant_id, task['id'])] == [
        ('pending', 100), ('pending', 100), ('failed', 100)]
    fresh = await _tick([(_page(locator, [_peer(101)]), None)])
    assert fresh.await_args.args[3]['cursor'] == 'wb1.base-2'
    assert [row['batch_end_msg_id'] for row in _batch_rows(tenant_id, task['id'])] == [100, 100, 100, 101]


@pytest.mark.asyncio
async def test_new_task_retires_stopped_owners_pending_batch(tenant_id):
    """停止后的旧待处理批不可复活占用新监控任务的会话。"""
    locator = _locator(1)
    _register(tenant_id, locator)
    other = _create_started(tenant_id, [locator])
    _make_batch(tenant_id, other['id'], locator, web_session_id='wecom_proxy_a')
    assert proxy_tasks.request_stop(tenant_id, USER, other['id'])['stop_settled']
    task_b = _create_started(tenant_id, [locator])  # A 非 running：B 可启动
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.x'), None)])
    read.assert_awaited_once()
    assert [entry['status'] for entry in _batch_rows(tenant_id, other['id'])] == ['failed']
    assert _batch_rows(tenant_id, task_b['id']) == []
    fresh = await _tick([(_page(locator, [_peer(101)], cursor='wb1.y'), None)])
    assert fresh.await_args.args[3]['cursor'] == 'wb1.base-0'
    assert [entry['batch_end_msg_id'] for entry in _batch_rows(tenant_id, task_b['id'])] == [101]


@pytest.mark.asyncio
@pytest.mark.parametrize('old_status', ['stopped', 'deleted'])
async def test_old_task_failed_batch_does_not_block_new_running_task(tenant_id, old_status):
    """旧任务终态失败只留历史；新任务应读新消息并建批，不能被旧失败卡住。"""
    locator = _locator(1)
    _register(tenant_id, locator)
    old_task = _create_started(tenant_id, [locator])
    old_batch = _make_batch(tenant_id, old_task['id'], locator,
                            web_session_id='wecom_proxy_old')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, old_batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, old_batch['id'], 'failed',
                                           cli_error='SEND_FAILED')
        cursor.execute('UPDATE bs_wecom_proxy_tasks SET status=%s WHERE id=%s',
                       (old_status, old_task['id']))
        conn.commit()
    new_task = _create_started(tenant_id, [locator])

    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.new'), None)])

    read.assert_awaited_once()
    assert _batch_rows(tenant_id, old_task['id'])[0]['status'] == 'failed'
    new_batches = _batch_rows(tenant_id, new_task['id'])
    assert len(new_batches) == 1
    assert new_batches[0]['batch_end_msg_id'] == 101


@pytest.mark.asyncio
async def test_halted_old_target_failed_batch_does_not_block_new_task(tenant_id):
    """旧任务仍运行但目标已停住时，新任务获准接管该会话后必须能读新消息。"""
    locator = _locator(1)
    _register(tenant_id, locator)
    old_task = _create_started(tenant_id, [locator])
    old_batch = _make_batch(tenant_id, old_task['id'], locator,
                            web_session_id='wecom_proxy_old')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, old_batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, old_batch['id'], 'failed',
                                           cli_error='zero_send_retry_exhausted')
        assert proxy_tasks.mark_target_halted_in_tx(
            cursor, tenant_id, old_task['id'], locator, 'zero_send_retry_exhausted')
        conn.commit()
    new_task = _create_started(tenant_id, [locator])
    assert _task_row(tenant_id, old_task['id'])['status'] == 'running'

    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.takeover'), None)])

    read.assert_awaited_once()
    assert _batch_rows(tenant_id, old_task['id'])[0]['status'] == 'failed'
    new_batches = _batch_rows(tenant_id, new_task['id'])
    assert len(new_batches) == 1
    assert new_batches[0]['batch_end_msg_id'] == 101


@pytest.mark.asyncio
async def test_multi_task_multi_target_single_loop_serial(tenant_id):
    """同设备多任务多目标：单循环串行处理，各目标独立游标各自建批。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    _register(tenant_id, _locator(3))
    task_a = _create_started(tenant_id, [_locator(1)])
    task_b = _create_started(tenant_id, [_locator(2), _locator(3)])
    read = await _tick([
        (_page(_locator(1), [_peer(101)], cursor='wb1.a'), None),
        (_page(_locator(2), [_peer(201)], cursor='wb1.b'), None),
        (_page(_locator(3), [_peer(301)], cursor='wb1.c'), None),
    ])
    assert read.await_count == 3
    assert [item.args[3]['sessions'][0] for item in read.await_args_list] == [
        _locator(1), _locator(2), _locator(3)]  # 按任务/目标顺序串行
    assert len(_batch_rows(tenant_id, task_a['id'])) == 1
    assert len(_batch_rows(tenant_id, task_b['id'])) == 2


@pytest.mark.asyncio
async def test_failed_batch_occupies_session_until_p6_resolution(tenant_id):
    """终态失败批占用会话：监控不另建新批（重试一次属 P6 核定路径，契约 §9.3）。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    batch = _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'failed',
                                           cli_error='SEND_FAILED')
        conn.commit()
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.z'), None)])
    read.assert_not_awaited()
    assert len(_batch_rows(tenant_id, task['id'])) == 1  # 不为同消息范围另建新批


@pytest.mark.asyncio
async def test_recovered_success_no_longer_occupied_by_old_failed_batch(tenant_id):
    """人工恢复的新批成功后，旧失败批只留历史，新消息仍须进入下一批。"""
    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    failed = _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, failed['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, failed['id'], 'failed',
                                           cli_error='zero_send_retry_exhausted')
        conn.commit()
    recovered = _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, recovered['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, recovered['id'], 'succeeded')
        conn.commit()

    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.after-recovery'), None)])

    read.assert_awaited_once()
    batches = _batch_rows(tenant_id, task['id'])
    assert [batch['status'] for batch in batches] == ['failed', 'succeeded', 'pending']
    assert batches[-1]['batch_end_msg_id'] == 101


# ==================== 3. 重启：从持久事实继续 ====================

@pytest.mark.asyncio
async def test_restart_continues_from_persisted_facts(tenant_id):
    """循环重启后从持久事实继续：不重复建批、游标不回退、P6 推进后继续下批。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    await _tick([(_page(locator, [_peer(101)], cursor='wb1.r1'), None)])
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 1 and batches[0]['status'] == 'pending'
    # 服务端重启（新 tick）：pending 批占用会话 → 不重读不重建、游标不回退
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.r2'), None)])
    read.assert_not_awaited()
    assert _target(tenant_id, task['id'], locator)['wb1_cursor'] == 'wb1.base-0'
    assert len(_batch_rows(tenant_id, task['id'])) == 1
    # P6 模拟核定推进：批次成功＋processed_position 前移到冻结上界
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batches[0]['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batches[0]['id'], 'succeeded')
        proxy_tasks.finish_answer_read_in_tx(cursor, batches[0])
        conn.commit()
    fresh = await _tick([(_page(locator, [_peer(102)], cursor='wb1.r3'), None)])
    assert fresh.await_args.args[3]['cursor'] == 'wb1.r1'
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 2
    assert batches[1]['batch_end_msg_id'] == 102  # 下批从 101 之后，不重复处理 101
    assert [item['msg_id'] for item in batches[1]['input_snapshot']['messages']] == [102]


@pytest.mark.asyncio
async def test_serial_read_from_before_stop_and_restart_is_discarded(tenant_id):
    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])

    async def old_read(*_args, **_kwargs):
        assert proxy_tasks.request_stop(tenant_id, USER, task['id'])['stop_settled']
        proxy_tasks.complete_start(tenant_id, USER, task['id'], device_id=DEVICE,
                                   self_user_id=ACCOUNT, baselines={})
        return _page(locator, [_peer(101)], cursor='wb1.from-old-start'), None

    with patch.object(proxy_api, '_task_device', AsyncMock(return_value=({'id': DEVICE}, None))), \
         patch.object(proxy_api, '_read_sessions_call', old_read):
        await proxy_monitor.run_tick()
    assert _batch_rows(tenant_id, task['id']) == []
    fresh = await _tick([(_page(locator, [_peer(101), _peer(103)], cursor='wb1.fresh'), None)])
    assert fresh.await_args.args[3]['cursor'] == 'wb1.base-0'
    batch, = _batch_rows(tenant_id, task['id'])
    assert [entry['msg_id'] for entry in batch['input_snapshot']['messages']] == [101, 103]


@pytest.mark.asyncio
async def test_halted_target_stays_halted_across_ticks(tenant_id):
    """halted 会话保持 halted：后续 tick 不读不自动恢复（待人工处置）。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    task = _create_started(tenant_id, [_locator(1), _locator(2)])
    await _tick([(_page(_locator(1), [], failed=[{'code': 'TARGET_NOT_FOUND'}]), None),
                 (_page(_locator(2), [], cursor='wb1.h2'), None)])
    assert _target(tenant_id, task['id'], _locator(1))['status'] == 'halted'
    read = await _tick([(_page(_locator(2), [], cursor='wb1.h3'), None)])
    assert [item.args[3]['sessions'][0] for item in read.await_args_list] == [_locator(2)]
    assert _target(tenant_id, task['id'], _locator(1))['status'] == 'halted'


# ==================== 4. 停止语义 ====================

@pytest.mark.asyncio
async def test_stop_requested_skips_reads_and_settles_when_clear(tenant_id):
    """stop_requested：不读不建新批；组内无未决（执行）批收敛落 stopped。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    batch = _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        conn.commit()
    proxy_tasks.request_stop(tenant_id, USER, task['id'])  # running 批在：不收敛
    assert _task_row(tenant_id, task['id'])['status'] == 'running'
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.s1'), None)])
    read.assert_not_awaited()  # stop_requested 不读不建新批
    assert len(_batch_rows(tenant_id, task['id'])) == 1
    # 当前批结束 → tick 收敛落 stopped（契约 §4：当前批结束后落 stopped）
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'succeeded')
        conn.commit()
    await _tick([])
    row = _task_row(tenant_id, task['id'])
    assert row['status'] == 'stopped' and row['stop_requested'] is True  # 留痕保留


@pytest.mark.asyncio
async def test_waiting_batch_not_requeued_while_stopped_then_requeued_after_restart(tenant_id):
    """等待批：停止期间不恢复；重新启动后恢复重排（waiting→pending 回队列）。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    batch = _make_batch(tenant_id, task['id'], locator)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'waiting')
        conn.commit()
    stopped = proxy_tasks.request_stop(tenant_id, USER, task['id'])  # 批已 waiting：收敛
    assert stopped['status'] == 'stopped'
    await _tick([])  # 停止期间：等待批不恢复
    assert _batch_rows(tenant_id, task['id'])[0]['status'] == 'waiting'
    # 重新启动（基线仍在，complete_start 直接落位；start 清零 stop_requested）
    proxy_tasks.complete_start(tenant_id, USER, task['id'], device_id=DEVICE,
                               self_user_id=ACCOUNT, baselines={})
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.w1'), None)])
    assert _batch_rows(tenant_id, task['id'])[0]['status'] == 'pending'  # 恢复重排
    read.assert_not_awaited()  # 重排后仍占用会话：本轮不读（派发属 P6）


@pytest.mark.asyncio
async def test_terminal_failed_batch_not_requeued_by_monitor(tenant_id):
    """终态失败批不被监控/恢复路径重排（failed→pending 仅 P6 零发送重试一次）。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    batch = _make_batch(tenant_id, task['id'], _locator(1))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running')
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'failed')
        conn.commit()
    await _tick([])
    assert _batch_rows(tenant_id, task['id'])[0]['status'] == 'failed'


# ==================== 5. 失败路径分流 ====================

@pytest.mark.asyncio
async def test_target_failed_halts_session_and_continues_others(tenant_id):
    """单目标 failed → halted＋CLI 失败码原因，其他目标继续（不重试到成功）。"""
    _register(tenant_id, _locator(1))
    _register(tenant_id, _locator(2))
    task = _create_started(tenant_id, [_locator(1), _locator(2)])
    locator1, locator2 = _locator(1), _locator(2)
    await _tick([
        (_page(locator1, [], failed=[{'code': 'SOURCE_GENERATION_CHANGED'}]), None),
        (_page(locator2, [_peer(201)], cursor='wb1.f2'), None),
    ])
    halted = _target(tenant_id, task['id'], locator1)
    assert halted['status'] == 'halted'
    assert halted['halted_reason'] == 'SOURCE_GENERATION_CHANGED'
    assert halted['halted_at'] is not None
    assert _target(tenant_id, task['id'], locator2)['status'] == 'active'
    batches = _batch_rows(tenant_id, task['id'])
    assert len(batches) == 1 and batches[0]['session'] == locator2


@pytest.mark.asyncio
async def test_offline_skips_group_without_failing_task(tenant_id):
    """Runtime 离线时保留任务与读取位置，重新在线后从原游标恢复。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    with patch.object(proxy_api, '_task_device', AsyncMock(return_value=(
            None, _err_stub('设备离线', 'DEVICE_OFFLINE')))), \
         patch.object(proxy_api, '_read_sessions_call', AsyncMock()) as read:
        await proxy_monitor.run_tick()
    read.assert_not_awaited()
    assert _task_row(tenant_id, task['id'])['status'] == 'running'
    target = _target(tenant_id, task['id'], _locator(1))
    assert target['status'] == 'halted' and target['halted_reason'] == 'DEVICE_OFFLINE'
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert _batch_rows(tenant_id, task['id']) == []
    await _tick([(_page(_locator(1), [_peer(101)]), None)])
    assert _target(tenant_id, task['id'], _locator(1))['status'] == 'active'
    assert [row['batch_end_msg_id'] for row in _batch_rows(tenant_id, task['id'])] == [101]


@pytest.mark.asyncio
async def test_busy_skips_target_without_halt(tenant_id):
    """外部 BUSY：等待重试（本轮跳过），不算失败不 halt、游标不动。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    await _tick([(None, _err_stub('企微忙碌', 'BUSY'))])
    target = _target(tenant_id, task['id'], _locator(1))
    assert target['status'] == 'active' and target['halted_reason'] is None
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert _batch_rows(tenant_id, task['id']) == []


@pytest.mark.asyncio
async def test_identity_unconfirmed_pauses_and_auto_resumes(tenant_id, monkeypatch):
    """切号时停止接受消息，原账号回来后自动从同一游标读取。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    now = [1000]
    monkeypatch.setattr(proxy_monitor, '_recovery_clock', lambda: now[0])
    await _tick([(None, _err_stub('账号已切换', 'IDENTITY_UNCONFIRMED'))])
    target = _target(tenant_id, task['id'], locator)
    assert target['status'] == 'halted' and target['halted_reason'] == 'IDENTITY_UNCONFIRMED'
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert target['halted_at'] is not None
    assert _batch_rows(tenant_id, task['id']) == []
    now[0] += 60
    read = await _tick([(_page(locator, [_peer(101)], cursor='wb1.i1'), None)])
    read.assert_awaited_once()  # 切回后自动继续
    assert len(_batch_rows(tenant_id, task['id'])) == 1
    assert _target(tenant_id, task['id'], locator)['status'] == 'active'


@pytest.mark.asyncio
async def test_identity_unconfirmed_via_failed_array_pauses(tenant_id):
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    await _tick([(_page(_locator(1), [], failed=[{'code': 'IDENTITY_UNCONFIRMED'}]), None)])
    target = _target(tenant_id, task['id'], _locator(1))
    assert target['status'] == 'halted' and target['halted_reason'] == 'IDENTITY_UNCONFIRMED'
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert _batch_rows(tenant_id, task['id']) == []


@pytest.mark.asyncio
async def test_capability_missing_waits_for_upgrade(tenant_id):
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    await _tick([(None, _err_stub('缺少监控读取能力', 'PROXY_CAPABILITY_MISSING'))])
    target = _target(tenant_id, task['id'], _locator(1))
    assert target['status'] == 'halted' and target['halted_reason'] == 'PROXY_CAPABILITY_MISSING'
    assert target['wb1_cursor'] == 'wb1.base-0'
    assert _batch_rows(tenant_id, task['id']) == []


@pytest.mark.asyncio
async def test_invocation_read_failure_halts_session(tenant_id):
    """源库代际/游标失效等读失败：halted 该会话并显示原因，其他会话继续。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    await _tick([(None, _err_stub('游标已失效', 'CURSOR_INVALID'))])
    target = _target(tenant_id, task['id'], _locator(1))
    assert target['status'] == 'halted'
    assert target['halted_reason'] == 'CURSOR_INVALID'
    assert _batch_rows(tenant_id, task['id']) == []


@pytest.mark.asyncio
async def test_serial_monitor_resumes_at_source_page_boundary_after_a_full_segment(tenant_id):
    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    pages = [(_page(locator, [_peer(101 + index)], cursor=f'wb1.p{index}', has_more=True), None)
             for index in range(proxy_api.READ_MAX_PAGES)]
    last_cursor = pages[-1][0]['cursor']
    read = await _tick(pages)
    assert read.await_count == proxy_api.READ_MAX_PAGES
    target = _target(tenant_id, task['id'], locator)
    assert target['status'] == 'active' and target['wb1_cursor'] == 'wb1.base-0'
    first, = _batch_rows(tenant_id, task['id'])
    assert first['input_snapshot']['read_range']['end_cursor'] == last_cursor
    message_ids = [entry['msg_id'] for entry in first['input_snapshot']['messages']]
    assert message_ids == list(range(101, 101 + proxy_api.READ_MAX_PAGES))

    with get_db_connection() as conn:
        db = conn.cursor()
        proxy_tasks.transition_batch_in_tx(db, tenant_id, first['id'], 'running')
        proxy_tasks.transition_batch_in_tx(db, tenant_id, first['id'], 'succeeded')
        proxy_tasks.finish_answer_read_in_tx(db, first)
        conn.commit()
    next_msg_id = first['batch_end_msg_id'] + 1
    tail = await _tick([(_page(locator, [_peer(next_msg_id)], cursor='wb1.tail'), None)])
    assert tail.await_args.args[3]['cursor'] == last_cursor
    _, second = _batch_rows(tenant_id, task['id'])
    assert [entry['msg_id'] for entry in second['input_snapshot']['messages']] == [next_msg_id]


@pytest.mark.asyncio
@pytest.mark.parametrize('read_failures', [('EXECUTION_UNKNOWN',), ('TIMEOUT', 'EXECUTION_UNKNOWN', 'TIMEOUT')])
async def test_missing_read_receipts_retry_from_original_cursor(tenant_id, read_failures, monkeypatch):
    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    original = _target(tenant_id, task['id'], locator)
    now = [1000]
    monkeypatch.setattr(proxy_monitor, '_recovery_clock', lambda: now[0])
    for code in read_failures:
        read = await _tick([(None, _err_stub('缺少读取回执', code))])
        assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
        paused = _target(tenant_id, task['id'], locator)
        assert paused['halted_reason'] == code and paused['status'] == 'halted'
        assert paused['wb1_cursor'] == original['wb1_cursor']
        assert paused['processed_position'] == original['processed_position']
        assert _batch_rows(tenant_id, task['id']) == []
        now[0] += 60
    read = await _tick([(_page(locator, [_peer(101)]), None)])
    assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
    assert [batch['batch_end_msg_id'] for batch in _batch_rows(tenant_id, task['id'])] == [101]


def _halt_for_missing_receipt(tenant_id, task_id, locator, reason):
    with get_db_connection() as conn:
        assert proxy_tasks.mark_target_halted_in_tx(
            conn.cursor(), tenant_id, task_id, locator, reason)
        conn.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('reason,unfinished_baseline', [('EXECUTION_UNKNOWN', False), ('TIMEOUT', True)])
async def test_running_legacy_target_resumes_saved_cursor(tenant_id, reason, unfinished_baseline, monkeypatch):
    from src.scheduler.manager import ScheduledTaskManager

    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    _halt_for_missing_receipt(tenant_id, task['id'], locator, reason)
    original = _target(tenant_id, task['id'], locator)
    assert (tenant_id, DEVICE, ACCOUNT) in ScheduledTaskManager()._load_wecom_proxy_groups()
    if unfinished_baseline:
        # The previous server had already started rebaselining this halted target.
        with get_db_connection() as conn:
            conn.cursor().execute(
                """UPDATE bs_wecom_proxy_task_sessions
                      SET monitor_scan='{"purpose":"baseline","cursor":"wb1.abandoned","watermark":110}'::jsonb
                    WHERE id=%s""", (original['id'],))
            conn.commit()
        read = await _tick([(_page(locator, [_peer(110)], cursor='wb1.should-not-be-used'), None)])
        read.assert_not_awaited()
        assert _target(tenant_id, task['id'], locator)['monitor_scan'] is None

    now = [1000]
    monkeypatch.setattr(proxy_monitor, '_recovery_clock', lambda: now[0])
    mismatched = _page(locator, [_peer(105)], cursor='wb1.mismatch')
    mismatched['self_user_id'] = 'other-account'
    read = await _tick([(mismatched, None)])
    assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
    paused = _target(tenant_id, task['id'], locator)
    assert paused['halted_reason'] == 'IDENTITY_UNCONFIRMED'
    assert paused['wb1_cursor'] == original['wb1_cursor']
    assert paused['processed_position'] == original['processed_position']
    assert not _batch_rows(tenant_id, task['id'])
    now[0] += 60

    read = await _tick([(_page(locator, [_peer(101), _self(109), _peer(110)], cursor='wb1.recovered'), None)])
    assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
    assert read.await_args.kwargs['monitor_account'] == ACCOUNT
    restored = _target(tenant_id, task['id'], locator)
    assert restored['id'] == original['id'] and restored['web_session_id'] == original['web_session_id']
    assert restored['status'] == 'active' and restored['halted_reason'] is None
    assert restored['wb1_cursor'] == original['wb1_cursor']
    assert restored['processed_position'] == original['processed_position']
    assert restored['latest_seen_msg_id'] == 110
    assert _task_row(tenant_id, task['id']) == task
    batch, = _batch_rows(tenant_id, task['id'])
    assert batch['web_session_id'] == original['web_session_id']
    assert [message['msg_id'] for message in batch['input_snapshot']['messages']] == [101, 110]


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['EXECUTION_UNKNOWN', 'TIMEOUT'])
async def test_stopping_after_unacknowledged_read_then_start_preserves_backlog(tenant_id, reason):
    from src.scheduler.manager import ScheduledTaskManager

    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    await _tick([(None, _err_stub('缺少读取回执', reason))])
    paused = _target(tenant_id, task['id'], locator)
    assert paused['halted_reason'] == reason and paused['monitor_scan']['purpose'] == 'inbound'

    proxy_tasks.request_stop(tenant_id, USER, task['id'])
    assert (tenant_id, DEVICE, ACCOUNT) not in ScheduledTaskManager()._load_wecom_proxy_groups()
    read = await _tick([])
    read.assert_not_awaited()
    original = _target(tenant_id, task['id'], locator)
    assert original['status'] == 'halted' and original['monitor_scan'] is None

    user = {'user_id': USER}
    with patch.object(proxy_api, '_current_user_context', AsyncMock(return_value=(tenant_id, USER, user))), \
         patch.object(proxy_api, '_agent_allowed', AsyncMock(return_value=True)), \
         patch.object(proxy_api, '_task_device', AsyncMock(return_value=({'id': DEVICE}, None))), \
         patch.object(proxy_api, '_read_sessions_call', AsyncMock(return_value=(
             _page(locator, [_peer(110)], cursor='wb1.identity-probe'), None))) as startup_read:
        response = await proxy_api.start_proxy_task(task['id'], object())
    assert response.status_code == 200
    assert startup_read.await_args.args[3] == {'sessions': [locator], 'limit': 1}
    restored = _target(tenant_id, task['id'], locator)
    assert restored['id'] == original['id'] and restored['web_session_id'] == original['web_session_id']
    assert restored['status'] == 'halted' and restored['processed_position'] == 100
    assert restored['wb1_cursor'] == original['wb1_cursor']
    assert _task_row(tenant_id, task['id'])['status'] == 'running'
    assert _batch_rows(tenant_id, task['id']) == []

    read = await _tick([(_page(locator, [_peer(101), _peer(110)], cursor='wb1.recovered'), None)])
    assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
    batch, = _batch_rows(tenant_id, task['id'])
    assert [message['msg_id'] for message in batch['input_snapshot']['messages']] == [101, 110]
    recovered = _target(tenant_id, task['id'], locator)
    assert recovered['status'] == 'active' and recovered['processed_position'] == 100


@pytest.mark.asyncio
@pytest.mark.parametrize('has_saved_cursor', [False, True])
async def test_legacy_read_recovery_keeps_unresolved_send_and_never_skips_it(tenant_id, has_saved_cursor):
    from datetime import datetime, timezone
    from src.wecom_conversation import proxy_settlement
    from .test_proxy_settlement import _insert_runner, _insert_send

    locator = _locator(1)
    _register(tenant_id, locator)
    task = _create_started(tenant_id, [locator])
    await _tick([(_page(locator, [_peer(101)], cursor='wb1.before-answer'), None)])
    batch, = _batch_rows(tenant_id, task['id'])
    runner = _insert_runner(tenant_id, batch['web_session_id'])
    send = _insert_send(tenant_id, runner, state='running', effect='unknown', session=locator,
                        text='Reply to unread message', started=datetime.now(timezone.utc))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE local_tool_invocations SET finished_at=NULL WHERE id=%s', (send,))
        proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'], 'running', runner_id=runner)
        if not has_saved_cursor:
            # Represent the original uninitialized target with no established baseline.
            cursor.execute(
                """UPDATE bs_wecom_proxy_task_sessions SET wb1_cursor=NULL,source_generation=NULL,
                       processed_position=NULL,latest_seen_msg_id=NULL WHERE task_id=%s""", (task['id'],))
        conn.commit()
    proxy_settlement.adjudicate_batch(proxy_tasks.get_batch(tenant_id, batch['id']))
    frozen, = _batch_rows(tenant_id, task['id'])
    assert frozen['status'] == 'reconcile_hold'

    _halt_for_missing_receipt(tenant_id, task['id'], locator, 'EXECUTION_UNKNOWN')
    original = _target(tenant_id, task['id'], locator)
    read = await _tick([(_page(locator, [_peer(110)], cursor='wb1.observation'), None)])
    if has_saved_cursor:
        read.assert_awaited_once()
        assert read.await_args.args[3]['cursor'] == original['wb1_cursor']
        current = _target(tenant_id, task['id'], locator)
        assert current['wb1_cursor'] == original['wb1_cursor']
        assert current['processed_position'] == original['processed_position']
    else:
        read.assert_not_awaited()
        assert _target(tenant_id, task['id'], locator) == original
    assert _batch_rows(tenant_id, task['id']) == [frozen]


# ==================== 空闲读取轮次计数（P7 评审补充，加性） ====================

@pytest.mark.asyncio
async def test_idle_read_count_increments_on_empty_reads_only(tenant_id):
    """空闲读取轮计数：无候选仅推游标的监控轮同事务 +1；建批轮不累加。"""
    _register(tenant_id, _locator(1))
    task = _create_started(tenant_id, [_locator(1)])
    locator = _locator(1)
    # 两轮空闲（自己消息与空页均无候选），一轮建批
    await _tick([(_page(locator, [_self(101)], cursor='wb1.idle-1'), None)])
    await _tick([(_page(locator, [], cursor='wb1.idle-2'), None)])
    target = _target(tenant_id, task['id'], locator)
    assert target['idle_read_count'] == 2
    assert target['wb1_cursor'] == 'wb1.idle-2'  # 空闲轮照常推进游标
    await _tick([(_page(locator, [_peer(110)], cursor='wb1.pos-2'), None)])
    target = _target(tenant_id, task['id'], locator)
    assert target['idle_read_count'] == 2  # 建批轮不累加
    assert len(_batch_rows(tenant_id, task['id'])) == 1
    # 目标停住（halt）等路径不经过计数分支，保持原值
    current = proxy_monitor._load_work_items((tenant_id, DEVICE, ACCOUNT))[0]
    await asyncio.to_thread(proxy_monitor._finish_read_failure, current, 'PROXY_CURSOR_MISSING')
    assert _target(tenant_id, task['id'], locator)['idle_read_count'] == 2
