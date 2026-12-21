"""核定 Runner 原发送回执，并在下轮监控读为未结案发送补充可信证据。"""

from __future__ import annotations

import asyncio
import json

from loguru import logger

from src.local_tools.repository import observed_invocation

from . import proxy_send_recovery, proxy_tasks

END_JSON_SCHEMA_VERSION = 1

# 结束 JSON 必需字段（契约 §5；缺失记批次失败，不猜成功）
END_JSON_REQUIRED_FIELDS = ('schema_version', 'batch_id', 'task_id', 'session',
                            'batch_end_msg_id', 'needs_reply', 'replies', 'unanswered')

from .operations import SEND_OPERATIONS, SEND_TEXT, invocation_role


# 中断 Runner 的恢复 attempt 上限；耗尽后由监控读接续核定原发送。
MAX_RESUME_ATTEMPT = 5


def classify_send_facts(rows):
    """发送调用回执 → (confirmed, unprovable) 明细。

    - confirmed：回执 state=succeeded（write_result 仅 CLI 确认成功落该态，
      文本发送成功回执自带 verification='local-record' 本机库证据）；
    - unprovable：unknown，或 failed/cancelled 但 effect≠'none'（无法证明未
      执行发送动作），或仍非终态（防御：核定只在 Runner 终态/恢复耗尽后执行）；
    - 其余（failed/cancelled 且 effect='none'）：明确证明未发送，不计入两类。
    """
    confirmed, unprovable = [], []
    for row in rows:
        state = row.get('state')
        effect = row.get('effect')
        if state == 'succeeded':
            confirmed.append(row)
        elif state in ('failed', 'cancelled', 'expired') and effect == 'none':
            continue
        else:
            unprovable.append(row)
    return confirmed, unprovable


def parse_end_json(end_raw, batch):
    """Runner 最终输出 → 结束 JSON（非 JSON/缺必需字段/标识不符返回 None）。

    严格解析：不接受围栏包裹或前后杂文（契约 §5"非 JSON、缺必需字段记批次
    失败，不猜成功"）；batch_id/task_id/session/batch_end_msg_id 须与批次
    冻结事实一致，防串批。
    """
    if not isinstance(end_raw, str) or not end_raw.strip():
        return None
    try:
        value = json.loads(end_raw.strip())
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get('schema_version') != END_JSON_SCHEMA_VERSION:
        return None
    if any(field not in value for field in END_JSON_REQUIRED_FIELDS):
        return None
    if (str(value.get('batch_id')) != str(batch['id'])
            or str(value.get('task_id')) != str(batch['task_id'])
            or value.get('session') != batch['session']
            or value.get('batch_end_msg_id') != batch['batch_end_msg_id']):
        return None
    if not isinstance(value.get('replies'), list) or not isinstance(value.get('unanswered'), list):
        return None
    if not isinstance(value.get('needs_reply'), bool):
        return None
    return value


def evaluate_end(runner_status, end_raw, send_rows, *, retry_count, batch):
    """按实际发送和结构化模型决定核定，供监控安排下一次读取。

    返回 {'action': 'advance'|'retry'|'fail'|'reconcile_hold', 'reason': str,
    'end_json': dict|None}。end_json 原样保存（解析失败为 None）。
    """
    end_json = parse_end_json(end_raw, batch) if runner_status == 'completed' else None
    confirmed, unprovable = classify_send_facts(send_rows)
    needs_reply = end_json.get('needs_reply') if end_json is not None else None

    # 已确认发送且其余调用都已确定，推进到本批冻结上界。
    if confirmed and not unprovable:
        return {'action': 'advance', 'reason': 'confirmed_send', 'end_json': end_json}
    # 提及信息由 Runner 结合往来判断，服务端核对其结束记录和真实发送事实。
    if (runner_status == 'completed' and end_json is not None
            and needs_reply is False and not end_json['replies']
            and not send_rows):
        return {'action': 'advance', 'reason': 'no_reply_needed', 'end_json': end_json}
    # 未确定效果的调用交给独立观察，在此不重发或推进本批。
    if unprovable:
        detail = unprovable[0]
        return {'action': 'reconcile_hold',
                'reason': 'send_effect_unproven:' + str(detail.get('error_code')
                                                        or detail.get('state') or 'UNKNOWN'),
                'end_json': end_json}
    # 到此没有已发生的发送，下一次从已提交的读取位置重读。
    if runner_status != 'completed':
        if retry_count == 0:
            return {'action': 'retry', 'reason': f'runner_{runner_status}', 'end_json': end_json}
        return {'action': 'fail', 'reason': f'runner_{runner_status}_after_retry',
                'end_json': end_json}
    if retry_count == 0:
        return {'action': 'retry', 'reason': 'zero_send_retry', 'end_json': end_json}
    return {'action': 'fail', 'reason': 'zero_send_retry_exhausted', 'end_json': end_json}


# ==================== 取证与落库编排 ====================

def _runner_row(runner_id):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT runner_id, status, attempt, result FROM agent_runners '
                       'WHERE runner_id=%s', (runner_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def _read_send_invocations(cursor, tenant_id, runner_id, *, reply=None):
    reply_filter = ("AND arguments_json->>'session'=%s AND arguments_json->>'text'=%s "
                    "AND state IN ('succeeded','unknown')" if reply is not None else "")
    cursor.execute(
        f'''SELECT * FROM local_tool_invocations
           WHERE tenant_id=%s AND business_kind='agent_runner'
             AND business_ref->>'runner_id'=%s
             AND provider_key='wecom' {reply_filter} ORDER BY created_at,id''',
        (tenant_id, runner_id, *(reply or ())))
    return [observed_invocation(dict(row)) for row in cursor.fetchall() if invocation_role(row) in SEND_OPERATIONS]


def _send_invocation_rows(tenant_id, runner_id):
    """本 runner 的企微发送调用事实（business_kind='agent_runner' 原回执）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        return _read_send_invocations(conn.cursor(), tenant_id, runner_id)


def confirmed_duplicate_reply(tenant_id, runner_id, session, text):
    """Return the confirmed original send and optional scoped readback evidence."""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        candidates = _read_send_invocations(cursor, tenant_id, runner_id, reply=(session, text))
        confirmed, unprovable = classify_send_facts(row for row in candidates if invocation_role(row) == SEND_TEXT)
        if confirmed:
            return confirmed[0], None
        for sent in unprovable:
            if sent['state'] == 'unknown':
                status, detail = proxy_send_recovery._status_receipt(cursor, sent)
                if status == 'confirmed':
                    return sent, detail
    return None, None


def previous_confirmed_outbound_in_tx(db, item, generation):
    """Retain the last confirmed chat entries if the fresh read does not show them yet."""
    db.execute(
        """SELECT b.runner_id,b.send_results FROM bs_wecom_proxy_batches b
             JOIN bs_wecom_proxy_tasks t ON t.tenant_id=b.tenant_id AND t.id=b.task_id
            WHERE b.tenant_id=%s AND b.user_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
              AND b.session=%s AND b.status='succeeded' AND b.input_snapshot->>'source_generation'=%s
            ORDER BY b.id DESC LIMIT 1""",
        (item['tenant_id'], item['user_id'], item['device_id'], item['wecom_account_id'],
         item['session'], generation))
    previous = db.fetchone()
    if not previous:
        return []
    messages = {result['outbound']['msg_id']: result['outbound'] for result in previous['send_results']
                if 'outbound' in result}
    db.execute(
        """SELECT * FROM local_tool_invocations
            WHERE tenant_id=%s AND user_id=%s AND device_id=%s AND business_kind='agent_runner'
              AND provider_key='wecom' AND arguments_json->>'session'=%s
              AND business_ref->>'runner_id'=%s""",
        (item['tenant_id'], item['user_id'], item['device_id'], item['session'], previous['runner_id']))
    for row in db.fetchall():
        if invocation_role(row) != SEND_TEXT:
            continue
        send = observed_invocation(dict(row))
        data = proxy_send_recovery._data(send)
        if (send['state'] != 'succeeded' or data.get('verification') != 'local-record'
                or data.get('session') != item['session']):
            continue
        message = proxy_send_recovery.confirmed_message(
            send, item['session'], item['wecom_account_id'], generation, data.get('verification_detail'))
        if message is not None:
            messages.setdefault(message['msg_id'], message)
    return messages.values()


def _lock_running_batch(cursor, batch):
    # Same task-before-batch order as stop, monitor persistence and dispatch.
    cursor.execute('SELECT id FROM bs_wecom_proxy_tasks WHERE tenant_id=%s AND id=%s FOR UPDATE',
                   (batch['tenant_id'], batch['task_id']))
    cursor.execute('SELECT status,runner_id FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND id=%s FOR UPDATE',
                   (batch['tenant_id'], batch['id']))
    row = cursor.fetchone()
    return row and row['status'] == proxy_tasks.BATCH_RUNNING and row['runner_id'] == batch['runner_id']


def _runner_credit_cost(result):
    """Runner 终态公共结果中的结算积分（finalizer 落 public_result.credit_cost）。

    P7 评审补充：批次 credit_cost 取自该字段（结算路径 `_runner_row` 已查 result，
    无需额外查询；权威仍在 chat_records，本列仅供页面列表/详情按批次展示）。
    非终态（中断未 finalize）或字段缺失返回 None，不猜 0。
    """
    if not isinstance(result, dict):
        return None
    value = result.get('credit_cost')
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _settle_stop_if_requested(cursor, tenant_id, task_id):
    """批次离开 running 后收敛 stop_requested（复用 P4 语义，尽力而为）。"""
    cursor.execute('SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s FOR UPDATE',
                   (task_id, tenant_id))
    task = cursor.fetchone()
    if task is not None:
        proxy_tasks.settle_stop_in_tx(cursor, dict(task))


def _send_result(send, status, evidence):
    body = (send.get('arguments_json') or {}).get('text')
    result = {'invocation_id': str(send['id']), 'status': status, 'evidence': evidence,
              'text': body if isinstance(body, str) else None}
    payload = (observed_invocation(send).get('result_json') or {}).get('data') or {}
    if isinstance(payload, dict) and isinstance(payload.get('receipt_id'), str):
        result['receipt_id'] = payload['receipt_id']
    return result


def _terminal_send_results(send_rows):
    return [_send_result(send, 'sent', 'local_record') if send['state'] == 'succeeded'
            else _send_result(send, 'not_sent', send['error_code'] or 'SEND_NOT_EXECUTED')
            for send in send_rows]


def _apply_verdict(cursor, batch, verdict, send_rows, *, cli_error_prefix='', credit_cost=None):
    """同一事务保存终态、结算积分与成功读取位置。"""
    tenant_id = batch['tenant_id']
    end_json = verdict['end_json']
    cli_error = (cli_error_prefix + verdict['reason']) if cli_error_prefix else verdict['reason']
    proxy_tasks.reset_monitor_read_in_tx(cursor, tenant_id, batch['task_id'], batch['session'])
    if verdict['action'] == 'advance':
        proxy_tasks.transition_batch_in_tx(
            cursor, tenant_id, batch['id'], proxy_tasks.BATCH_SUCCEEDED, end_json=end_json,
            send_results=_terminal_send_results(send_rows))
        proxy_tasks.finish_answer_read_in_tx(cursor, batch)
    elif verdict['action'] == 'reconcile_hold':
        proxy_tasks.transition_batch_in_tx(
            cursor, tenant_id, batch['id'], proxy_tasks.BATCH_RECONCILE_HOLD,
            end_json=end_json, cli_error=cli_error)
    else:
        proxy_tasks.transition_batch_in_tx(
            cursor, tenant_id, batch['id'], proxy_tasks.BATCH_FAILED,
            end_json=end_json, cli_error=cli_error, send_results=_terminal_send_results(send_rows))
    if credit_cost is not None:
        cursor.execute(
            '''UPDATE bs_wecom_proxy_batches SET credit_cost=credit_cost+%s,
                   updated_at=CURRENT_TIMESTAMP WHERE id=%s AND tenant_id=%s''',
            (credit_cost, batch['id'], tenant_id))
    _settle_stop_if_requested(cursor, tenant_id, batch['task_id'])


def adjudicate_batch(batch, *, cli_error_prefix=''):
    """Runner 终态后的核定落库（单事务）。返回裁决 dict；缺 Runner 行返回 None。"""
    tenant_id = batch['tenant_id']
    runner_id = batch.get('runner_id')
    runner = _runner_row(runner_id) if runner_id else None
    if runner is None:
        logger.error(f'后端日志：企微代理核定缺 Runner 行 batch={batch["id"]} runner={runner_id}')
        return None
    runner_status = runner['status']
    result = runner.get('result') or {}
    end_raw = result.get('output') if isinstance(result, dict) else None
    send_rows = _send_invocation_rows(tenant_id, runner_id)
    verdict = evaluate_end(
        runner_status, end_raw, send_rows,
        retry_count=int(batch.get('retry_count') or 0),
        batch=batch)
    from src.db.database import get_db_connection

    credit_cost = _runner_credit_cost(runner.get('result'))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if not _lock_running_batch(cursor, batch):
            return None
        _apply_verdict(cursor, batch, verdict, send_rows, cli_error_prefix=cli_error_prefix,
                       credit_cost=credit_cost)
        conn.commit()
    logger.info(f'后端日志：企微代理批次核定 batch={batch["id"]} action={verdict["action"]} '
                f'reason={verdict["reason"]} runner={runner_id} '
                f'credit={credit_cost}')
    return verdict


def _abandon_runner(runner_id, tenant_id, session_id, owner_id):
    """放弃中断 Runner：请求取消以释放会话执行道（interrupted 行持有
    agent_runner_session_claims，不取消会让同会话后续 Runner 永远排队）。

    cancel 仅置 cancel_requested 并关闭待消费控制；unknown 在途发送由既有
    取消核验协议收敛（不伪造回执），收敛后 worker 落 cancelled 终态释放。
    """
    from src.services.agent_runner.contracts import Identity, Principal
    from src.services.agent_runner.repository import RunnerRepository, RunnerError

    principal = Principal(
        Identity(tenant_id, owner_id, session_id, 'wecom_proxy', 'web'),
        'system', 'wecom_proxy', 'wecom_proxy')
    try:
        RunnerRepository().cancel(principal, runner_id)
        logger.info(f'后端日志：企微代理放弃中断 Runner 已请求取消 runner={runner_id}')
    except RunnerError as error:
        logger.warning(f'后端日志：企微代理放弃中断 Runner 取消失败（不阻塞核定） '
                       f'runner={runner_id} code={getattr(error, "code", "")}')


def resume_exhausted(batch):
    """中断 Runner 恢复耗尽（attempt 达上限）后的核定出口。

    中断 Runner 不是终态：派发器先幂等 resume 驱动核验收敛；attempt 达上限仍
    中断说明核验无法收敛，按事实分流（有 unknown → reconcile_hold；零发送 →
    重试/停住），批次不再占用队列；被放弃的 Runner 请求取消以释放会话执行道。
    end_json 不可得（Runner 未正常结束）。
    """
    runner = _runner_row(batch.get('runner_id')) if batch.get('runner_id') else None
    if runner is None:
        return None
    send_rows = _send_invocation_rows(batch['tenant_id'], batch['runner_id'])
    verdict = evaluate_end(
        'interrupted', None, send_rows,
        retry_count=int(batch.get('retry_count') or 0),
        batch=batch)
    if verdict['action'] == 'advance':
        # 仅来自确认发送事实（中断 Runner 不产出 end JSON，按空 end_json 推进）
        verdict = {**verdict, 'end_json': None}
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        if not _lock_running_batch(cursor, batch):
            return None
        _apply_verdict(cursor, batch, verdict, send_rows,
                       cli_error_prefix='interrupted_resume_exhausted:',
                       credit_cost=_runner_credit_cost(runner.get('result')))
        conn.commit()
    _abandon_runner(batch['runner_id'], batch['tenant_id'], batch['web_session_id'],
                    batch['user_id'])
    logger.warning(f'后端日志：企微代理中断 Runner 恢复耗尽 batch={batch["id"]} '
                   f'runner={batch.get("runner_id")} action={verdict["action"]} '
                   f'reason={verdict["reason"]}')
    return verdict


def _outcomes_for_batch(cursor, batch, item, pages):
    if not batch.get('runner_id'):
        return [], False
    cursor.execute(f'''SELECT {proxy_send_recovery.SEND_COLUMNS} FROM local_tool_invocations i
                       WHERE i.tenant_id=%s AND i.user_id=%s AND i.device_id=%s
                         AND i.business_kind='agent_runner' AND i.business_ref->>'runner_id'=%s
                         AND i.provider_key='wecom' ORDER BY i.created_at,i.id FOR UPDATE OF i''',
                   (batch['tenant_id'], batch['user_id'], batch['device_id'], batch['runner_id']))
    calls = [dict(row) for row in cursor.fetchall() if invocation_role(row) in SEND_OPERATIONS]
    read_start = proxy_send_recovery.monitor_read_start(cursor, item) if calls else None
    outcomes, all_retryable = [], bool(calls)
    for send in calls:
        # A retired runner cannot use an unclaimed old send to obtain a new turn.
        if send['state'] == 'queued':
            cursor.execute("""UPDATE local_tool_invocations SET state='cancelled',effect='none',finished_at=NOW()
                               WHERE id=%s AND tenant_id=%s""", (send['id'], send['tenant_id']))
            send.update(state='cancelled', effect='none')
        status, evidence, outbound = proxy_send_recovery.observed_result(
            cursor, send, session=batch['session'], account=item['wecom_account_id'],
            generation=(batch.get('input_snapshot') or {}).get('source_generation'),
            pages=pages if batch['user_id'] == item['user_id'] and str(batch['device_id']) == str(item['device_id']) else (),
            read_start=read_start)
        if status is None:
            return None, False
        all_retryable &= status == 'not_sent' and proxy_send_recovery.safe_to_retry(send, evidence)
        result = _send_result(send, status, evidence)
        if outbound is not None:
            result['outbound'] = {key: outbound[key] for key in (
                'msg_id', 'send_time', 'side', 'sender_id', 'sender_name', 'sender_platform', 'text')
                                  if key in outbound}
        outcomes.append(result)
    return outcomes, all_retryable


def _retire_read_batch(cursor, batch, outcomes, *, transferred, retryable):
    tenant_id = batch['tenant_id']
    sent = any(result['status'] == 'sent' for result in outcomes)
    if sent:
        reason = None
    elif transferred:
        reason = 'SUPERSEDED_BY_MONITOR'
    else:
        reason = 'SEND_NOT_OBSERVED' if retryable else 'SEND_EFFECT_UNCERTAIN'
    proxy_tasks.transition_batch_in_tx(cursor, tenant_id, batch['id'],
        proxy_tasks.BATCH_SUCCEEDED if sent else proxy_tasks.BATCH_FAILED, send_results=outcomes, cli_error=reason)
    proxy_tasks.reset_monitor_read_in_tx(cursor, tenant_id, batch['task_id'], batch['session'])
    if sent:
        proxy_tasks.finish_answer_read_in_tx(cursor, batch)


def _reconcile_target_read(item, pages):
    """Settle only the same account's target from a successfully accepted read."""
    from src.db.database import get_db_connection

    tenant_id = item['tenant_id']
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = proxy_tasks._task_for_update(cursor, tenant_id, item['user_id'], item['task_id'])
        if (task['status'] != proxy_tasks.TASK_RUNNING or task['stop_requested']
                or task['revision'] != item.get('task_revision', task['revision'])):
            return False
        cursor.execute('''SELECT status,halted_reason FROM bs_wecom_proxy_task_sessions
                           WHERE tenant_id=%s AND task_id=%s AND id=%s AND session=%s''',
                       (tenant_id, task['id'], item['target_id'], item['session']))
        target = cursor.fetchone()
        if target is None or target['status'] == proxy_tasks.TARGET_REMOVED:
            return False
        if target['status'] == proxy_tasks.TARGET_HALTED and target['halted_reason'] in proxy_tasks.MONITOR_SEND_RECOVERY_REASONS:
            proxy_tasks._lock_start(cursor, tenant_id, task['wecom_account_id'])
            if proxy_tasks._running_session_owners(cursor, tenant_id, task['wecom_account_id'], task['id'], [item['session']]):
                return False
        cursor.execute('''SELECT b.*,t.device_id
                            FROM bs_wecom_proxy_batches b JOIN bs_wecom_proxy_tasks t
                              ON t.tenant_id=b.tenant_id AND t.id=b.task_id
                           WHERE b.tenant_id=%s AND t.wecom_account_id=%s AND b.session=%s
                             AND b.status IN ('running','pending','waiting','reconcile_hold')
                           ORDER BY b.id''', (tenant_id, task['wecom_account_id'], item['session']))
        ready, cancel = True, []
        for snapshot in cursor.fetchall():
            foreign = snapshot['task_id'] != task['id']
            if snapshot['status'] == proxy_tasks.BATCH_RUNNING or (
                    not foreign and snapshot['status'] != proxy_tasks.BATCH_RECONCILE_HOLD):
                ready = False
                continue
            if foreign:
                owner = proxy_tasks._task_for_update(cursor, tenant_id, snapshot['user_id'], snapshot['task_id'])
                if (snapshot['status'] != proxy_tasks.BATCH_RECONCILE_HOLD
                        and owner['status'] == proxy_tasks.TASK_RUNNING):
                    cursor.execute('''SELECT 1 FROM bs_wecom_proxy_task_sessions
                                       WHERE tenant_id=%s AND task_id=%s AND session=%s AND status='active' ''',
                                   (tenant_id, owner['id'], item['session']))
                    if cursor.fetchone():
                        ready = False
                        continue
            cursor.execute('SELECT * FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND id=%s FOR UPDATE',
                           (tenant_id, snapshot['id']))
            batch = dict(cursor.fetchone())
            if batch['status'] != snapshot['status']:
                ready = False
                continue
            batch['device_id'] = snapshot['device_id']
            if batch.get('reply_mode') == 'prepare' and batch.get('reply_plan') is not None:
                # Prepared sends retain their own ordered intents. A monitor
                # read can confirm the original but never create a replacement.
                from . import proxy_prepared

                batch.update(wecom_account_id=task['wecom_account_id'])
                current_task = owner if foreign else task
                plan = batch['reply_plan']
                if foreign and batch['status'] == proxy_tasks.BATCH_PENDING:
                    proxy_prepared.replace_ready_in_tx(cursor, tenant_id, batch['task_id'], batch_id=batch['id'])
                    continue
                _, reply = proxy_prepared._next(plan)
                send = proxy_prepared._send_row(cursor, batch, reply['invocation_id']) if reply and reply.get('invocation_id') else None
                if batch['status'] != proxy_tasks.BATCH_RECONCILE_HOLD or not send or not proxy_prepared._apply_send(
                        cursor, current_task, batch, plan, reply, send, pages=pages,
                        read_start=proxy_send_recovery.monitor_read_start(cursor, item)):
                    ready = False
                elif proxy_prepared._next(plan)[1] is not None and not foreign:
                    ready = False
                elif foreign:
                    proxy_prepared.replace_ready_in_tx(cursor, tenant_id, batch['task_id'], batch_id=batch['id'])
                continue
            outcomes, all_retryable = _outcomes_for_batch(cursor, batch, item, pages)
            if outcomes is None:
                ready = False
                continue
            _retire_read_batch(cursor, batch, outcomes, transferred=foreign, retryable=all_retryable)
            if batch['runner_id'] and (foreign or batch['status'] == proxy_tasks.BATCH_RECONCILE_HOLD):
                cancel.append(batch)
        if ready:
            # The old read cursor and original failed snapshot remain available.
            cursor.execute('''UPDATE bs_wecom_proxy_task_sessions s SET status='active',halted_at=NULL,
                                 halted_reason=NULL,updated_at=CURRENT_TIMESTAMP
                               WHERE s.id=%s AND s.tenant_id=%s AND s.task_id=%s AND s.status='halted'
                                 AND s.halted_reason=ANY(%s)''',
                           (item['target_id'], tenant_id, task['id'],
                            list(proxy_tasks.MONITOR_SEND_RECOVERY_REASONS)))
        conn.commit()
    for batch in cancel:
        runner = _runner_row(batch['runner_id'])
        if runner and runner['status'] in ('waiting', 'paused', 'interrupted'):
            _abandon_runner(batch['runner_id'], tenant_id, batch['web_session_id'], batch['user_id'])
    return ready


async def reconcile_target(item, device, pages):
    """The next trusted monitor read cleans up legacy and newly unresolved sends."""
    from . import proxy_opening

    if not pages or any(page.get('self_user_id') != item['wecom_account_id'] for page in pages):
        return False
    if str(device['id']) != str(item['device_id']):
        return False
    ready = await asyncio.to_thread(_reconcile_target_read, item, pages)
    opening_ready = await asyncio.to_thread(proxy_opening.reconcile_target_read, item, pages)
    return ready and opening_ready
