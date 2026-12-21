"""Compose shared cursor-only DAL operations; caller owns commit and rollback."""

import json
from datetime import timedelta
from decimal import Decimal
from src.core.agent_engine.contracts import CheckpointFailure
from src.db.models import MessageDB, ChatRecordDB
from src.db.channel_message_repository import insert_message, touch_session
from src.core.agent_events import mask_tool_args
from .presentation import PLUGIN_TOOL_NAMES


def write_history(cursor, runner, result):
    session_id = runner['session_id']
    execution = (runner.get('checkpoint') or {}).get('execution') or {}
    plugin_names = execution.get('resources', {}).get(PLUGIN_TOOL_NAMES, ())
    table = 'chat_sessions' if runner['session_kind'] == 'web' else 'channel_sessions'
    cursor.execute(f'SELECT * FROM {table} WHERE session_id=%s FOR UPDATE', (session_id,))
    session = cursor.fetchone()
    if (not session or session['tenant_id'] != runner['tenant_id']
            or session.get('user_id') != runner['user_id']):
        raise CheckpointFailure('FINALIZE_SESSION_OWNER_CHANGED')
    cursor.execute('SELECT clock_timestamp() AS now')
    now = cursor.fetchone()['now']
    # 回合块顺序：上一轮未终结时提交的后续回合，其提交时刻早于上一轮回复的
    # 落库时刻，而 web 历史按 created_at 排序。主 user 消息钳制到会话已有消息
    # 之后，保证每个回复紧跟自己的问题；顺序提交场景 accepted_at 更晚，仍显示
    # 真实发送时间（460620f0 的修复目标不变）。会话行已 FOR UPDATE，MAX 可靠。
    user_floor = None
    if runner['session_kind'] == 'web':
        cursor.execute('SELECT MAX(created_at) AS latest FROM chat_messages WHERE session_id=%s',(session_id,))
        latest = cursor.fetchone()['latest']
        if latest is not None:
            user_floor = max(runner['accepted_at'].replace(tzinfo=None),
                             latest.replace(tzinfo=None)+timedelta(microseconds=1))
    user_metadata = {'attachments':runner['input'].get('attachments',[]),
                     'accepted_at':runner['accepted_at'].isoformat()}
    if runner.get('source') == 'scheduled':
        # scheduled 来源投影 request_data.scheduled（task_id/trigger）进
        # user 消息 metadata（设计 §5.5：任务视图展示触发原因用，非敏感）。
        scheduled = ((runner['input'].get('request_data') or {}).get('scheduled'))
        if isinstance(scheduled, dict):
            projected = {key:scheduled[key] for key in ('task_id','trigger')
                         if scheduled.get(key) is not None}
            if projected:
                user_metadata['scheduled'] = projected
    # 实发形态（2026-12-21 前缀缓存失配修复）：装配阶段记录的时间戳前缀、
    # prompt_augmentations、附件注入不落库会导致下一轮重建与实发前缀失配，
    # DeepSeek 缓存从上一轮用户消息起全失效。存进主 user 消息 metadata，
    # 重建读出口经 replay_wire_group 复现；内容保持原文（展示/审计不受影响）。
    wire_user = (execution.get('resources') or {}).get('wire_user') or {}
    if isinstance(wire_user, dict):
        wire_content = wire_user.get('content')
        if isinstance(wire_content, str) and wire_content and wire_content != runner['input']['text']:
            user_metadata['wire_content'] = wire_content
        wire_augs = wire_user.get('augmentations')
        if isinstance(wire_augs, list) and wire_augs:
            user_metadata['wire_augmentations'] = [a for a in wire_augs if isinstance(a, str) and a]
        wire_injection = wire_user.get('injection')
        if isinstance(wire_injection, str) and wire_injection:
            user_metadata['wire_injection'] = wire_injection
    messages = [{'role':'user','content':runner['input']['text'],
                 'attachments':runner['input'].get('attachments',[]),
                 'metadata':user_metadata}]
    messages.extend(result.get('messages') or [])
    recorded_controls = {(message.get('metadata') or {}).get('control_id')
                         for message in messages if message.get('role')=='user'}
    # Accepted controls are display facts, not proof of model application. A
    # completed parent may consume only the child's reply, so inspect the whole
    # private tree for the actually paired/applied supplemental user message.
    def applied_controls(state):
        for message in state.get('messages',[]):
            if message.get('role')=='user':
                yield (message.get('metadata') or {}).get('control_id')
        for child in state.get('children',{}).values():
            yield from applied_controls(child.get('checkpoint') or {})
    applied = set(applied_controls((runner.get('checkpoint') or {}).get('execution') or {}))
    supplements = [] if result.get('archival') else (runner.get('checkpoint') or {}).get('supplemental_inputs') or []
    for item in supplements:
        control_id = item.get('control_id')
        if not control_id or control_id not in applied or control_id in recorded_controls:
            continue
        recorded_controls.add(control_id)
        messages.append({'role':'user','content':item.get('text',''),
            'metadata':{'control_id':control_id,'accepted_at':item.get('accepted_at'),
                        'attachments':item.get('attachments') or []}})
    if not result.get('archival') and (result.get('output') or result.get('images') or result.get('status') == 'cancelled'):
        metadata = {**(result.get('assistant_metadata') or {}),'images':result.get('images') or []}
        if result.get('status') == 'cancelled':
            metadata['cancelled'] = True
        final = {'role':'assistant','content':result.get('output',''),'metadata':metadata}
        if ((runner.get('checkpoint') or {}).get('execution') or {}).get('resources',{}).get('history_version') == 1:
            final['_history_id'] = runner['runner_id']+':final'
        messages.append(final)
    normalized = []
    for index,message in enumerate(messages):
        control_id = (message.get('metadata') or {}).get('control_id')
        message_id = control_id+':user' if control_id and message['role']=='user' else (message.get('_history_id') or (
            runner['runner_id'] + (':user' if index == 0 else f':message:{index}'))
        )
        metadata = {**(message.get('metadata') or {}),'runner_id':runner['runner_id'],
                    'runner_queue_order':runner['queue_order']}
        for key in ('tool_calls','tool_call_id','reasoning_content'):
            if key in message:
                metadata[key] = message[key]
        if plugin_names and message.get('tool_calls'):
            used_plugins = {call['function']['name'] for call in message['tool_calls']
                            if (call.get('function') or {}).get('name') in plugin_names}
            if used_plugins:
                metadata[PLUGIN_TOOL_NAMES] = sorted(used_plugins)
        content = '' if message.get('tool_calls') else message.get('content','')
        if not isinstance(content,str):
            content = json.dumps(content,ensure_ascii=False)
        # 主 user 消息用任务提交时刻（用户实际发送时间）；tool/assistant 仍用落库时刻
        if index == 0:
            created = user_floor if user_floor is not None else runner['accepted_at'].replace(tzinfo=None)
        else:
            created = now.replace(tzinfo=None)+timedelta(microseconds=index)
        normalized.append({'message_id':message_id,'role':message['role'],'content':content,
                           'metadata':metadata,'created_at':created,'idempotent':True})
        if runner['session_kind'] == 'channel':
            insert_message(cursor,message_id=message_id,session_id=session_id,tenant_id=runner['tenant_id'],
                role=message['role'],content=content,message_type=message.get('message_type','text'),
                attachments=message.get('attachments'),metadata=metadata,created_at=created,idempotent=True,
                is_recalled=bool(message.get('is_recalled')))
    if runner['session_kind'] == 'web':
        MessageDB.create_batch_in_tx(cursor,session_id,normalized)
        cursor.execute('UPDATE chat_sessions SET updated_at=clock_timestamp() WHERE session_id=%s',(session_id,))
    else:
        touch_session(cursor,session_id)


def settle_record(cursor, runner, result, cost, totals, breakdown):
    """Late facts update the original stable record and debit cumulative delta."""
    cursor.execute('SELECT * FROM chat_records WHERE record_id=%s FOR UPDATE',(runner['record_id'],))
    record = cursor.fetchone()
    if record is not None and (record['tenant_id'] != runner['tenant_id'] or record['session_id'] != runner['session_id']):
        raise CheckpointFailure('RECORD_OWNER_MISMATCH')
    previous = Decimal(str(record['credit_cost'])) if record else Decimal('0')
    delta = cost-previous
    if delta<0:
        raise CheckpointFailure('USAGE_COST_REGRESSION')
    state = (runner.get('checkpoint') or {}).get('execution') or {}
    models = sorted({group['model'] for group in breakdown['groups'] if group.get('model')})
    providers = sorted({group['provider'] for group in breakdown['groups'] if group.get('provider')})
    # 图像生成走独立落账（image_render 无网关用量回执，不进 groups），
    # 展示口径上把本会话工具计费记录中的图片模型并入模型列表，与真实调用一致
    cursor.execute("SELECT usage_breakdown FROM chat_records WHERE session_id=%s AND source_type='tool_billing'",
        (runner['session_id'],))
    for row in cursor.fetchall():
        image_model = ((row.get('usage_breakdown') or {}).get('image') or {}).get('model')
        if image_model:
            models = sorted(set(models) | {image_model})
    details = execution_statistics(state, runner['runner_id'],runner.get('checkpoint') or {})
    if record is None:
        user_message=runner['input']['text']
        ChatRecordDB.create_in_tx(cursor,runner['record_id'],session_id=runner['session_id'],
            tenant_id=runner['tenant_id'],user_id=runner['user_id'],user_message=user_message,
            assistant_message=result.get('output',''),model=','.join(models),provider=','.join(providers),
            agent_iterations=state.get('iteration',0),status=result['status'],error_message=result.get('error_code'),
            source_type=runner['source'],execution_details=details,
            subagent_calls=details['subagent_calls'] or None,duration_ms=result.get('duration_ms',0))
    cursor.execute('''UPDATE chat_records SET credit_cost=%s,prompt_tokens=%s,completion_tokens=%s,
        cached_input_tokens=%s,total_token_count=%s,embedding_tokens=%s,asr_calls=%s,
        usage_breakdown=%s::jsonb,model=%s,provider=%s,status=%s,assistant_message=%s,
        agent_iterations=%s,duration_ms=%s,execution_details=%s::jsonb,subagent_calls=%s::jsonb,error_message=%s WHERE record_id=%s''',
        (cost,totals['prompt_tokens'],totals['completion_tokens'],totals['cached_input_tokens'],
         totals['total_token_count'],totals['embedding_tokens'],totals['asr_calls'],
         json.dumps(breakdown,ensure_ascii=False,default=str),','.join(models),','.join(providers),
         result['status'],result.get('output',''),state.get('iteration',0),result.get('duration_ms',0),
         json.dumps(details,ensure_ascii=False),json.dumps(details['subagent_calls'] or None,ensure_ascii=False),
         result.get('error_code'),runner['record_id']))
    if not ChatRecordDB.debit_in_tx(cursor,runner['tenant_id'],delta):
        raise CheckpointFailure('BILLING_TENANT_NOT_FOUND')
    return delta


def execution_statistics(state, runner_id, envelope=None):
    """Existing public record shape, without serializing private child state."""
    children = []
    tools = []
    envelope = envelope or {}
    plugin_names = (state.get('resources') or {}).get(PLUGIN_TOOL_NAMES, ())
    for call_id,fact in state.get('tools',{}).items():
        call = fact.get('call') or {}
        arguments = {} if call.get('name') in plugin_names else mask_tool_args(call.get('arguments') or {})
        tools.append({'tool_name':call.get('name'),'tool_args':arguments,
                      'result':str(fact.get('result'))[:2000] if fact.get('result') is not None else None,
                      'success':fact.get('success',False),'error':None,
                      'duration_ms':(envelope.get('tool_durations') or {}).get(call_id,0)})
    for call_id,child in state.get('children',{}).items():
        checkpoint = child.get('checkpoint') or {}
        from src.core.execution_usage import execution_token_usage
        usage = execution_token_usage(checkpoint)
        call = ((state.get('tools',{}).get(call_id) or {}).get('call') or {}).get('arguments') or {}
        children.append({'execution_id':child.get('execution_id'),'status':child.get('status'),
            'subagent_name':child.get('profile_id') or checkpoint.get('profile_id'),
            'task_description':str(call.get('task_description',''))[:200],
            'success':child.get('status')=='completed','result_summary':str(checkpoint.get('output') or '')[:200],
            'token_usage':usage,'duration_ms':child.get('duration_ms',0)})
    result = {'runner_id':runner_id,'tool_executions':tools,'total_iterations':state.get('iteration',0),
            'subagent_calls':children,'plan_id':state.get('plan_ref'),
            'plan_steps':[{key:step.get(key) for key in ('task_id','tool_name','description','status')}
                          for step in (envelope.get('business_plan') or {}).get('tasks',[])]}
    for key in ('archived_tool_count','archived_child_count'):
        if key in (state.get('resources') or {}):
            result[key] = state['resources'][key]
    return result
