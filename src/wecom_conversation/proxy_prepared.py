"""Durable preparation and serial delivery of automatic replies."""

import json
import re
from collections.abc import Mapping

from jsonschema import ValidationError, validate
from jsonschema.validators import validator_for
from loguru import logger
from psycopg2.extras import Json

from src.config.settings import settings
from src.db.database import get_db_connection
from src.local_tools import repository
from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE
from src.local_tools.plugin_operations import PluginOperationUnavailable, signed_agent_definition

from . import proxy_send_recovery, proxy_settlement, proxy_tasks
from .operations import (READ_OPERATIONS, RECONCILE, RECONCILIATION_KIND, SEND_TEXT,
                         device_operation_in_tx, enqueue_in_tx, required)
from .wecom_send_status import SendStatusScopeError, original_scope


PREPARE = 'prepare'
SEND_KIND = 'wecom_proxy_prepared_send'
STOPPED_BEFORE_START = 'WECOM_PROXY_SEND_STOPPED'
REPLACED = 'WECOM_PROXY_REPLY_REPLACED'
SLOTS = 2


def pilot_groups():
    return {(item.tenant_id, item.device_id, item.account) for item in settings.wecom_proxy.prepared_reply_groups}


def is_prepare_request(identity, request_data):
    descriptor = request_data.get('wecom_proxy_batch') if isinstance(request_data, Mapping) else None
    return (identity.source == 'wecom_proxy' and isinstance(descriptor, Mapping)
            and descriptor.get('reply_mode') == PREPARE)


def allows_request(identity, role, request_data):
    return not is_prepare_request(identity, request_data) or role in READ_OPERATIONS


def prompt(batch):
    return ('仅准备当前会话的回复计划，不调用发送工具。结合原始消息、前文和任务指令判断。'
            '明确 @ 当前账号的入站必须有回复。仅输出以下结构的合法 JSON，不加代码围栏：'
            + json.dumps({'schema_version': 1, 'batch_id': str(batch['id']), 'task_id': str(batch['task_id']),
                          'session': batch['session'], 'batch_end_msg_id': batch['batch_end_msg_id']}, ensure_ascii=False)[:-1]
            + ',"needs_reply":true,"replies":[{"message_ids":[消息ID],"text":"回复正文","mentions":[]}],'
            '"unanswered":[{"msg_id":消息ID,"reason":"不回复原因"}]}。'
            '只引用本批原始消息 ID。不要输出回执、发送状态或工具调用 ID。'
            '全批无需回复时 needs_reply=false 且 replies=[]。')


def signed_send_contract(device):
    if device is None:
        return '', None
    try:
        definition = required(device, SEND_TEXT).definition
    except PluginOperationUnavailable:
        return '', None
    tool = signed_agent_definition(definition)
    if tool is None or 'mentions' not in tool['inputSchema'].get('properties', {}):
        return '', definition['inputSchema']
    guidance = ('\n\n企业微信插件对回复文本和提及的说明：\n' + tool['description']
                + '\n群聊需要提及时使用 "mentions":[{"user_id":"发言人的十进制 sender_id"}]，'
                '保留原始 ID 字符串，不使用姓名、数字或字符串数组。无需提及时填 []。')
    return guidance, definition['inputSchema']


def _scope(batch):
    return {message['msg_id']: message for message in (batch['input_snapshot'] or {}).get('messages', ())}


def _must_reply(batch, inbound):
    body = batch.get('input_snapshot') or {}
    me = body.get('self_user_id') or batch.get('self_user_id')
    return {source_id for source_id, message in inbound.items()
            if me and any(isinstance(item, dict) and item.get('kind') == 'user' and item.get('user_id') == me
                          for item in message.get('mentions', ()) or ())}


def _allowed_mentions(batch):
    snapshot = batch['input_snapshot'] or {}
    context = (snapshot.get('recent_context') or {}).get('messages', ())
    return {member for message in (*_scope(batch).values(), *(snapshot.get('timeline') or ()), *context)
            for member in (message.get('sender_id'), *(item.get('user_id') for item in message.get('mentions', ()) or ()
                                                       if isinstance(item, dict) and item.get('kind') == 'user'))
            if isinstance(member, str) and member != batch.get('self_user_id')}


def _arguments(session, reply, schema, *, validator=None):
    arguments = {'session': session, 'text': reply['text']}
    if reply.get('mentions'):
        if 'mentions' not in schema.get('properties', {}):
            raise ValidationError('The signed operation does not accept mentions')
        arguments['mentions'] = reply['mentions']
    if validator is None:
        validate(instance=arguments, schema=schema)
    else:
        validator.validate(arguments)
    return arguments


def _plan(end, batch):
    """Validate each original reply, then combine equal bodies in first-seen order."""
    if end is None or end['needs_reply'] != bool(end['replies']):
        raise ValueError('invalid reply plan')
    inbound = _scope(batch)
    schema = (batch['input_snapshot'] or {}).get('reply_send_schema')
    covered, planned, merged_mentions = set(), {}, {}
    if len(end['replies']) > len(inbound) or len(end['unanswered']) > len(inbound):
        raise ValueError('too many planned replies')
    validator = None
    if schema and len(end['replies']) > 1:
        cls = validator_for(schema)
        cls.check_schema(schema)
        validator = cls(schema)
    members = _allowed_mentions(batch)
    for reply in end['replies']:
        if not isinstance(reply, dict) or set(reply) - {'message_ids', 'text', 'mentions'}:
            raise ValueError('unexpected reply fields')
        ids, body, mentions = reply.get('message_ids'), reply.get('text'), reply.get('mentions', [])
        if (not isinstance(ids, list) or not ids or any(type(item) is not int or item not in inbound for item in ids)
                or not isinstance(body, str) or not body.strip() or not isinstance(mentions, list)):
            raise ValueError('invalid reply scope')
        # Some plans return bare sender IDs. Only the sender of a covered message is unambiguous.
        if any(isinstance(item, str) for item in mentions):
            senders = {inbound[i].get('sender_id') for i in ids}
            me = batch['input_snapshot'].get('self_user_id') or batch.get('self_user_id')
            for item in mentions:
                if isinstance(item, str) and (item not in senders or item == me
                                              or not re.fullmatch(r'[1-9][0-9]{0,19}', item) or int(item) >= 2**64):
                    raise ValueError('invalid reply scope')
            mentions = [{'user_id': item} if isinstance(item, str) else item for item in mentions]
            reply = {**reply, 'mentions': mentions}
        if any(not isinstance(item, dict) or not isinstance(item.get('user_id'), str)
               or item['user_id'] not in members for item in mentions):
            raise ValueError('invalid reply scope')
        if schema:
            _arguments(batch['session'], reply, schema, validator=validator)
        text = body.replace('\r\n', '\n').replace('\r', '\n')
        covered.update(ids)
        if text in planned:
            answer = planned[text]
            answer['inbound_msg_ids'] = list(dict.fromkeys((*answer['inbound_msg_ids'], *ids)))
            recipients = merged_mentions.setdefault(text, {})
            for mention in (*answer['mentions'], *mentions):
                recipients.setdefault(mention['user_id'], mention)
        else:
            planned[text] = {'inbound_msg_ids': list(dict.fromkeys(ids)), 'text': body, 'mentions': mentions, 'attempt': 0}
    for text, recipients in merged_mentions.items():
        answer = planned[text]
        answer['mentions'] = list(recipients.values())
        # Each original list may fit the signed limit while their union does not.
        if validator is not None and answer['mentions']:
            _arguments(batch['session'], answer, schema, validator=validator)
    if _must_reply(batch, inbound) - covered:
        raise ValueError('explicit mention without reply')
    unanswered = {}
    for item in end['unanswered']:
        if (not isinstance(item, dict) or type(item.get('msg_id')) is not int or item['msg_id'] not in inbound
                or not isinstance(item.get('reason'), str) or not item['reason'].strip()):
            raise ValueError('invalid no-reply decision')
        if item['msg_id'] not in covered:
            unanswered[item['msg_id']] = {'msg_id': item['msg_id'], 'reason': item['reason'][:300]}
    if set(inbound) - covered - unanswered.keys():
        raise ValueError('missing message decision')
    return {'version': 1, 'replies': list(planned.values()), 'unanswered': list(unanswered.values())}


def _load_owned(cursor, batch):
    task = proxy_tasks._task_for_update(cursor, batch['tenant_id'], batch['user_id'], batch['task_id'])
    cursor.execute('''SELECT b.*,s.status AS target_status,t.device_id,t.wecom_account_id,t.self_user_id,
        s.monitor_scan @> '{"purpose":"inbound","batch_deferred":true}'::jsonb AS pending_read
        FROM bs_wecom_proxy_batches b JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
        JOIN bs_wecom_proxy_task_sessions s ON s.task_id=b.task_id AND s.tenant_id=b.tenant_id AND s.session=b.session
        WHERE b.id=%s AND b.tenant_id=%s AND b.user_id=%s AND b.reply_mode=%s FOR UPDATE OF b''',
        (batch['id'], batch['tenant_id'], batch['user_id'], PREPARE))
    persisted = cursor.fetchone()
    return task, dict(persisted) if persisted else None


def prepare_finished(batch, runner):
    """A terminal Runner can be observed repeatedly, but writes a plan and its credit only once."""
    result = runner.get('result') or {}
    end = proxy_settlement.parse_end_json(result.get('output'), batch) if runner['status'] == 'completed' else None
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task, current = _load_owned(cursor, batch)
        if (not current or current['status'] != 'running' or current['reply_plan'] is not None
                or current['runner_id'] != batch['runner_id']):
            return
        credit = proxy_settlement._runner_credit_cost(result)
        try:
            if end is None:
                raise ValueError('invalid terminal')
            plan = _plan(end, current)
        except (ValueError, ValidationError):
            verdict = {'action': 'retry' if not current['retry_count'] else 'fail',
                       'end_json': None, 'reason': 'zero_send_retry' if not current['retry_count']
                       else 'zero_send_retry_exhausted'}
            proxy_settlement._apply_verdict(cursor, current, verdict, [], credit_cost=credit)
        else:
            if not plan['replies']:
                verdict = {'action': 'advance', 'end_json': {**end, 'unanswered': plan['unanswered']},
                           'reason': 'no_reply_needed'}
                proxy_settlement._apply_verdict(cursor, current, verdict, [], credit_cost=credit)
            else:
                cursor.execute('''UPDATE bs_wecom_proxy_batches SET reply_plan=%s,
                                      credit_cost=credit_cost+%s WHERE id=%s AND tenant_id=%s''',
                               (Json(plan), credit or 0, current['id'], current['tenant_id']))
                proxy_tasks.transition_batch_in_tx(cursor, current['tenant_id'], current['id'], 'pending')
                proxy_tasks.settle_stop_in_tx(cursor, task)
        conn.commit()


def _ready(task, batch):
    return task['status'] == 'running' and not task['stop_requested'] and batch['target_status'] == 'active'


def _next(plan):
    return next(((ordinal, reply) for ordinal, reply in enumerate(plan['replies']) if not reply.get('outcome')), (None, None))


def _store_plan(cursor, batch, plan):
    cursor.execute('''UPDATE bs_wecom_proxy_batches SET reply_plan=%s WHERE id=%s AND tenant_id=%s''',
                   (Json(plan), batch['id'], batch['tenant_id']))


def _busy(cursor, batch):
    cursor.execute('''SELECT 1 FROM local_tool_invocations i JOIN local_tool_devices d ON d.id=i.device_id
        WHERE i.tenant_id=%s AND i.device_id=%s
        AND ((i.business_kind=%s AND i.state IN ('queued','claimed','running','cancel_requested')) OR
             (i.state='queued' AND i.provider_key='wecom' AND COALESCE(i.execution_lane,'standard')='standard'
               AND (i.business_ref->>'parallel'='true') IS NOT TRUE
               AND (i.business_ref->>'plugin_manifest_digest' IS NULL OR
                    i.business_ref->>'plugin_manifest_digest'=d.capabilities_json->'plugin_manifest_digests'->>'wecom')))
        LIMIT 1''',
        (batch['tenant_id'], str(batch['device_id']), SEND_KIND))
    return cursor.fetchone() is not None


def bind_send(candidate):
    """True if sent to the queue, False to skip this candidate, None if the whole device must wait."""
    from .scheduled_sends import group_has_turn_in_tx
    from .wecom_device_binding import _agent_has_access

    tenant, device = candidate['tenant_id'], str(candidate['device_id'])
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant)
        if not repository.lock_active_device(cursor, tenant, device) or _busy(cursor, candidate):
            return None
        task, batch = _load_owned(cursor, candidate)
        if not batch or batch['status'] != 'pending' or not batch['reply_plan'] or not _ready(task, batch):
            return False
        group = (tenant, device, batch['wecom_account_id'])
        if (group_has_turn_in_tx(cursor, group, include_queued=True)
                or proxy_tasks.device_group_busy_in_tx(cursor, task, include_pending_opening=True)):
            return None
        if not _agent_has_access(cursor, batch['agent_id'], batch['user_id']):
            cursor.execute('UPDATE bs_wecom_proxy_tasks SET stop_requested=TRUE WHERE id=%s AND tenant_id=%s',
                           (task['id'], tenant))
            proxy_tasks.settle_stop_in_tx(cursor, {**task, 'stop_requested': True})
            conn.commit()
            return False
        plan = batch['reply_plan']
        ordinal, reply = _next(plan)
        operation = device_operation_in_tx(cursor, tenant, batch['user_id'], device, SEND_TEXT)
        arguments = _arguments(batch['session'], reply, operation.definition['inputSchema'])
        binding = {'version': 1, 'batch_id': batch['id'], 'ordinal': ordinal, 'attempt': reply['attempt']}
        reply['invocation_id'] = str(enqueue_in_tx(cursor, tenant, batch['user_id'], device, SEND_TEXT,
            arguments, batch['web_session_id'], business_kind=SEND_KIND, business_ref=binding,
            dedupe_key=f'proxy-prepared:{batch["id"]}:{ordinal}:{reply["attempt"]}', verify_binding=True))
        _store_plan(cursor, batch, plan)
        proxy_tasks.transition_batch_in_tx(cursor, tenant, batch['id'], 'running')
        conn.commit()
        return True


def authorize_start(cursor, owner):
    """Device API already holds tenant admission and the device lock."""
    from .wecom_device_binding import _agent_has_access

    binding = owner.get('business_ref') or {}
    cursor.execute('''SELECT id,task_id,user_id,tenant_id FROM bs_wecom_proxy_batches
        WHERE id=%s AND tenant_id=%s AND user_id=%s AND reply_mode=%s''',
        (binding.get('batch_id'), owner['tenant_id'], owner['user_id'], PREPARE))
    scope = cursor.fetchone()
    if not scope:
        return None
    task, batch = _load_owned(cursor, scope)
    if (not batch or batch['status'] != 'running' or not batch['reply_plan']
            or batch['web_session_id'] != owner['session_id'] or str(batch['device_id']) != str(owner['device_id'])):
        return None
    ordinal, reply = _next(batch['reply_plan'])
    if (reply is None or ordinal != binding.get('ordinal') or binding.get('attempt') != reply['attempt']
            or reply.get('invocation_id') != str(owner['id'])
            or (owner.get('arguments_json') or {}).get('session') != batch['session']):
        return None
    cursor.execute('SELECT * FROM local_tool_invocations WHERE tenant_id=%s AND id=%s FOR UPDATE',
                   (owner['tenant_id'], owner['id']))
    invocation = cursor.fetchone()
    if not invocation or invocation['claim_token_hash'] != owner['claim_token_hash']:
        return None
    if invocation['state'] != 'claimed':
        return invocation
    error = None
    if not _ready(task, batch):
        error = STOPPED_BEFORE_START
    elif not _agent_has_access(cursor, batch['agent_id'], batch['user_id']):
        error = 'WECOM_PROXY_AGENT_REVOKED'
        cursor.execute('UPDATE bs_wecom_proxy_tasks SET stop_requested=TRUE WHERE id=%s AND tenant_id=%s',
                       (task['id'], owner['tenant_id']))
    if error:
        cursor.execute('''UPDATE local_tool_invocations SET state='cancelled',effect='none',error_code=%s,
            finished_at=clock_timestamp() WHERE id=%s AND tenant_id=%s RETURNING *''',
            (error, owner['id'], owner['tenant_id']))
        return cursor.fetchone()
    try:
        operation = device_operation_in_tx(cursor, owner['tenant_id'], owner['user_id'], str(owner['device_id']), SEND_TEXT)
        claimable = binding.get('plugin_manifest_digest') == operation.digest
    except repository.DeviceOperationUnresolved:
        claimable = False
    if not claimable:
        cursor.execute('''UPDATE local_tool_invocations SET state='cancelled',effect='none',error_code=%s,
            finished_at=clock_timestamp() WHERE id=%s AND tenant_id=%s RETURNING *''',
            (PLUGIN_CHANGED_CODE, owner['id'], owner['tenant_id']))
        return cursor.fetchone()
    repository.assert_device_operations_settled(cursor, owner['tenant_id'], str(owner['device_id']))
    cursor.execute('''UPDATE local_tool_invocations SET state='running',started_at=clock_timestamp()
        WHERE id=%s AND tenant_id=%s AND lease_expires_at>clock_timestamp() RETURNING *''',
        (owner['id'], owner['tenant_id']))
    return cursor.fetchone()


def stop_unstarted_in_tx(cursor, task):
    cursor.execute('''UPDATE local_tool_invocations i SET state='cancelled',effect='none',error_code=%s,
                finished_at=clock_timestamp()
        FROM bs_wecom_proxy_batches b WHERE b.tenant_id=%s AND b.user_id=%s AND b.task_id=%s AND b.reply_mode=%s
          AND i.tenant_id=b.tenant_id AND i.user_id=b.user_id AND i.business_kind=%s
          AND i.business_ref->>'batch_id'=b.id::text AND i.state IN ('queued','claimed') AND i.started_at IS NULL''',
        (STOPPED_BEFORE_START, task['tenant_id'], task['user_id'], task['id'], PREPARE, SEND_KIND))


def _send_row(cursor, batch, invocation_id):
    cursor.execute(f'''SELECT {proxy_send_recovery.SEND_COLUMNS} FROM local_tool_invocations i
        WHERE i.tenant_id=%s AND i.user_id=%s AND i.device_id=%s AND i.session_id=%s AND i.id=%s
          AND i.business_kind=%s AND i.business_ref->>'batch_id'=%s''',
        (batch['tenant_id'], batch['user_id'], str(batch['device_id']), batch['web_session_id'], invocation_id,
         SEND_KIND, str(batch['id'])))
    row = cursor.fetchone()
    return dict(row) if row else None


def _retry(reply, *, charge_retry):
    reply.setdefault('previous_invocations', []).append(reply.pop('invocation_id'))
    reply['attempt'] += 1
    if charge_retry:
        reply['retried'] = True


def _end_json(batch, plan):
    replies, unanswered = [], list(plan['unanswered'])
    for reply in plan['replies']:
        outcome = reply.get('outcome')
        if outcome and outcome['status'] == 'sent':
            item = {'inbound_msg_ids': reply['inbound_msg_ids'], 'text': reply['text'],
                    'invocation_id': outcome['invocation_id'], 'verification': 'local-record'}
            if outcome.get('receipt_id'):
                item['receipt_id'] = outcome['receipt_id']
            replies.append(item)
        else:
            unanswered.extend({'msg_id': source_id, 'reason': '未确认发送',
                'cli_error': {'code': outcome['evidence'], 'invocation_id': outcome['invocation_id']}}
                for source_id in reply['inbound_msg_ids'] if outcome)
    return {'schema_version': 1, 'batch_id': str(batch['id']), 'task_id': str(batch['task_id']),
            'session': batch['session'], 'batch_end_msg_id': batch['batch_end_msg_id'], 'needs_reply': True,
            'replies': replies, 'unanswered': unanswered}


def _finish_or_resume(cursor, task, batch, plan):
    _store_plan(cursor, batch, plan)
    if _next(plan)[1] is not None:
        status = ('ended_by_delete' if task['status'] == 'deleted' else
                  'ended_by_removal' if batch.get('target_status') == 'removed' else
                  'failed' if plan.get('superseded') else 'pending')
        outcomes = [reply['outcome'] for reply in plan['replies'] if reply.get('outcome')]
        proxy_tasks.transition_batch_in_tx(cursor, batch['tenant_id'], batch['id'], status,
            cli_error=REPLACED if status == 'failed' else None, end_json=_end_json(batch, plan), send_results=outcomes)
    else:
        end = _end_json(batch, plan)
        sent = bool(end['replies'])
        proxy_tasks.transition_batch_in_tx(cursor, batch['tenant_id'], batch['id'], 'succeeded' if sent else 'failed',
            end_json=end, cli_error=None if sent else 'zero_send_retry_exhausted',
            send_results=[reply['outcome'] for reply in plan['replies']])
        if sent:
            proxy_tasks.finish_answer_read_in_tx(cursor, batch)
    proxy_tasks.settle_stop_in_tx(cursor, task)


def _apply_send(cursor, task, batch, plan, reply, send, *, pages=(), read_start=None):
    if send['state'] not in repository.TERMINAL_STATES:
        return False
    generation = (batch['input_snapshot'] or {}).get('source_generation')
    status, evidence, outbound = proxy_send_recovery.observed_result(cursor, send, session=batch['session'],
        account=batch['wecom_account_id'], generation=generation, pages=pages, read_start=read_start)
    if status == 'sent':
        outcome = proxy_settlement._send_result(send, status, evidence)
        if outbound:
            outcome['outbound'] = outbound
        reply['outcome'] = outcome
    elif send['error_code'] in {STOPPED_BEFORE_START, 'WECOM_PROXY_AGENT_REVOKED', PLUGIN_CHANGED_CODE} and not send['started_at']:
        _retry(reply, charge_retry=False)
    elif not send['started_at'] or (send['effect'] == 'none' and send['state'] in {'failed','cancelled','expired'}):
        if reply.get('retried'):
            reply['outcome'] = proxy_settlement._send_result(send, 'not_sent', evidence or 'SEND_NOT_EXECUTED')
        else:
            _retry(reply, charge_retry=True)
    else:
        proxy_tasks.transition_batch_in_tx(cursor, batch['tenant_id'], batch['id'], 'reconcile_hold',
                                           cli_error='send_effect_unproven:' + (send['error_code'] or send['state']))
        proxy_tasks.settle_stop_in_tx(cursor, task)
        return False
    _finish_or_resume(cursor, task, batch, plan)
    return True


def settle_send(candidate, *, pages=(), read_start=None, wake_monitor=None):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, candidate['tenant_id'])
        repository.lock_active_device(cursor, candidate['tenant_id'], str(candidate['device_id']))
        task, batch = _load_owned(cursor, candidate)
        if not batch or batch['status'] not in {'running', 'reconcile_hold'} or not batch['reply_plan']:
            return False
        plan = batch['reply_plan']
        _, reply = _next(plan)
        if not reply or 'invocation_id' not in reply:
            return False
        send = _send_row(cursor, batch, reply['invocation_id'])
        if not send:
            return False
        if send['state'] == 'queued':
            try:
                operation = device_operation_in_tx(cursor, batch['tenant_id'], batch['user_id'],
                                                   str(batch['device_id']), SEND_TEXT)
                claimable = (send.get('business_ref') or {}).get('plugin_manifest_digest') == operation.digest
            except repository.DeviceOperationUnresolved:
                claimable = False
            if not claimable:
                cursor.execute('''UPDATE local_tool_invocations SET state='cancelled',effect='none',error_code=%s,
                    finished_at=clock_timestamp() WHERE id=%s AND tenant_id=%s AND state='queued' AND started_at IS NULL''',
                    (PLUGIN_CHANGED_CODE, send['id'], send['tenant_id']))
                send = _send_row(cursor, batch, reply['invocation_id'])
        advanced = _apply_send(cursor, task, batch, plan, reply, send, pages=pages, read_start=read_start)
        conn.commit()
    # An intermediate send or retry also advances the plan. Only a completed
    # answer releases the cursor for the pending probe's fresh read.
    if (wake_monitor and advanced and batch['pending_read'] and batch['status'] == 'running'
            and _ready(task, batch) and all((r.get('outcome') or {}).get('status') == 'sent' for r in plan['replies'])):
        try:
            wake_monitor((batch['tenant_id'], str(batch['device_id']), batch['wecom_account_id']))
        except Exception as error:
            logger.warning(f'后端日志：企微回答已结案，监控待下轮复查 error={type(error).__name__}')
    return advanced


def bind_readback(candidate):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        tenant_id, device = candidate['tenant_id'], str(candidate['device_id'])
        repository.lock_operation_admission(cursor, tenant_id)
        if not repository.lock_active_device(cursor, tenant_id, device):
            return
        _, batch = _load_owned(cursor, candidate)
        if not batch or batch['status'] != 'reconcile_hold':
            return
        _, reply = _next(batch['reply_plan'])
        if reply is None or reply.get('readback_id'):
            return
        try:
            scope = original_scope(cursor, tenant_id, batch['user_id'], batch['web_session_id'],
                                   reply['invocation_id'], device_id=device)
        except SendStatusScopeError:
            return  # The existing observation scan may still prove the original effect.
        reply['readback_id'] = str(enqueue_in_tx(cursor, tenant_id, batch['user_id'], device, RECONCILE,
            {'receipt_id': scope['receipt_id']}, batch['web_session_id'], business_kind=RECONCILIATION_KIND,
            business_ref={'version': 1, 'send_invocation_id': scope['send_invocation_id']},
            dedupe_key=f'proxy-prepared-check:{scope["send_invocation_id"]}', verify_binding=True))
        _store_plan(cursor, batch, batch['reply_plan'])
        conn.commit()


def replace_ready_in_tx(cursor, tenant_id, task_id, *, batch_id=None):
    """Retire only unstarted work, leaving receipt evidence and the inbound cursor available."""
    cursor.execute('''UPDATE bs_wecom_proxy_batches SET reply_plan=reply_plan || '{"superseded":true}'::jsonb,
             updated_at=clock_timestamp() WHERE tenant_id=%s AND task_id=%s AND reply_mode=%s
           AND status='reconcile_hold' AND reply_plan IS NOT NULL AND (%s::bigint IS NULL OR id=%s)''',
        (tenant_id, task_id, PREPARE, batch_id, batch_id))
    cursor.execute('''UPDATE bs_wecom_proxy_batches SET status='failed',cli_error=%s,
             finished_at=clock_timestamp(),updated_at=clock_timestamp()
         WHERE tenant_id=%s AND task_id=%s AND reply_mode=%s AND reply_plan IS NOT NULL
           AND status='pending' AND (%s::bigint IS NULL OR id=%s)''',
        (REPLACED, tenant_id, task_id, PREPARE, batch_id, batch_id))
