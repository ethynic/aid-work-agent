"""Pure original Runner row codec and public DTO allowlist, independent of DAL."""

import json


def decoded(row):
    if row is None:
        return None
    value = dict(row)
    for key in ("input", "checkpoint", "public_snapshot", "result"):
        if isinstance(value.get(key), str):
            value[key] = json.loads(value[key])
    return value


def _display_fields(value, keys):
    """Display fields have scalar values; nested execution facts are private."""
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in keys if key in value
            and (value[key] is None or isinstance(value[key], (str, int, float, bool)))}


def _display_items(values, keys):
    return [_display_fields(value, keys) for value in values if isinstance(value, dict)] if isinstance(values, list) else []


def _public_images(values):
    return _display_items(values, ('file_id', 'download_url', 'display_name', 'width', 'height',
                                  'mime_type', 'size_bytes', 'source', 'usage', 'placement'))


def _public_presentation(value):
    value = value if isinstance(value, dict) else {}
    result = {}
    for key, fields in (
        ('downloadableFiles', ('file_id', 'file_name', 'file_size', 'download_url', 'mime_type')),
        ('verboseMessages', ('eventId', 'data', 'source', 'timestamp', 'delivery')),
    ):
        if key in value:
            result[key] = _display_items(value[key], fields)
    if isinstance(value.get('progressMessages'),list):
        from .presentation import progress_display
        result['progressMessages'] = [progress_display(item) for item in value['progressMessages'] if isinstance(item,dict)]
    return result


def _public_form(value):
    """AskForm 白名单投影（结构化提问卡片数据源）；畸形字段直接丢弃。"""
    result = _display_fields(value, ('form_id', 'wait_id', 'title', 'intro',
                                     'allow_skip', 'expires_at'))
    questions = []
    for question in value.get('questions') or []:
        if not isinstance(question, dict):
            continue
        item = _display_fields(question, ('id', 'tag', 'prompt', 'type', 'required',
            'allow_custom_text', 'custom_placeholder', 'placeholder', 'max_select'))
        item['options'] = _display_items(question.get('options'), ('key', 'label', 'description'))
        questions.append(item)
    result['questions'] = questions
    return result


def _public_answers(values):
    """结构化答案摘要投影（历史只读卡片），仅 question_id/selected_keys/text。"""
    result = []
    for item in values:
        if not isinstance(item, dict):
            continue
        entry = _display_fields(item, ('question_id', 'text'))
        if isinstance(item.get('selected_keys'), list):
            entry['selected_keys'] = [key for key in item['selected_keys'] if isinstance(key, str)]
        result.append(entry)
    return result


def _public_waiting(value):
    if not isinstance(value, dict):
        return None
    result = _display_fields(value, ('kind', 'question', 'tool_call_id', 'execution_id',
        'invocation_id', 'assistance_id', 'child_status','wait_id','target_execution_id',
        'seconds','reason','wake_at','version'))
    if isinstance(value.get('missing_info'), list):
        result['missing_info'] = [item for item in value['missing_info'] if isinstance(item, str)]
    if isinstance(value.get('form'), dict):
        result['form'] = _public_form(value['form'])
    if isinstance(value.get('child_wait'), dict):
        result['child_wait'] = _public_waiting(value['child_wait'])
    return result


def _public_snapshot(value):
    value = value if isinstance(value, dict) else {}
    result = _display_fields(value, ('progress', 'output', 'iteration', 'business_iterations', 'imagesPlacement'))
    if value.get('history_version') == 1:
        result['history_version'] = 1
    if type(value.get('history_revision')) is int and value['history_revision']>=0:
        result['history_revision'] = value['history_revision']
    result.update(_public_presentation(value))
    if 'images' in value:
        result['images'] = _public_images(value['images'])
    if 'waiting' in value:
        result['waiting'] = _public_waiting(value['waiting'])
    if isinstance(value.get('input'), dict):
        result['input'] = _display_fields(value['input'], ('message_id', 'text'))
        result['input']['attachments'] = _display_items(value['input'].get('attachments'),
            ('file_id', 'name', 'type', 'mime_type', 'size'))
    if isinstance(value.get('supplementalInputs'),list):
        result['supplementalInputs'] = []
        for item in value['supplementalInputs']:
            projected = _display_fields(item,('control_id','client_request_id','message_id','text','wait_id','target_execution_id','accepted_at'))
            projected['attachments'] = _display_items(item.get('attachments') if isinstance(item,dict) else None,
                ('file_id','name','type','mime_type','size'))
            if isinstance(item.get('form'),dict):
                # 结构化受理的扩展投影（§7.1 历史只读卡片）；纯文本历史不新增键。
                projected['form'] = _public_form(item['form'])
            if isinstance(item.get('answers'),list):
                projected['answers'] = _public_answers(item['answers'])
            result['supplementalInputs'].append(projected)
    if isinstance(value.get('clarificationQuestions'),list):
        result['clarificationQuestions'] = _display_items(value['clarificationQuestions'],
            ('message_id','wait_id','text','created_at','form_id'))
    return result


def _public_result(value):
    if not isinstance(value, dict):
        return None
    # credit_cost：终态结算后由 finalizer 补入（设计 §5.5，chat/scheduled 通用，
    # 非敏感聚合值；权威仍在 chat_records）
    result = _display_fields(value, ('status', 'output', 'error_code', 'credit_cost'))
    if 'images' in value:
        result['images'] = _public_images(value['images'])
    if isinstance(value.get('assistant_metadata'), dict):
        result['assistant_metadata'] = _public_presentation(value['assistant_metadata'])
    return result


def local_recovery_applicable(row):
    # scheduled 与 chat 同样适用本地恢复投影（设备核对等外部条件等待）
    if (row['session_kind'] != 'web' or row['source'] not in ('chat', 'scheduled')
            or row['status'] not in {'waiting', 'paused', 'interrupted'}
            or (row.get('checkpoint') or {}).get('detached_local_wait') is True
            or row.get('worker_id') is not None or row.get('lease_until') is not None):
        return False
    root = (row.get('checkpoint') or {}).get('execution') or {}
    def pending_local(node):
        waiting = node.get('waiting') or {}
        if waiting.get('kind') == 'clarification':
            return False
        refs = node.get('resources', {}).get('local_invocations') or {}
        return any(node.get('tools', {}).get(ref.get('tool_call_id'), {}).get('phase')
            in {'dispatching', 'waiting'} for ref in refs.values()) or any(
            fact.get('phase') in {'dispatching', 'waiting'}
            and (fact.get('call') or {}).get('name') == 'boss_resume_next'
            for fact in node.get('tools', {}).values()) or any(
            pending_local(child.get('checkpoint') or {}) for child in node.get('children', {}).values())
    return pending_local(root)


def _stop_and_continue_acceptable(cursor, row, checkpoint):
    """契约「停止与接续」：stop_and_continue 只在服务端可受理时投影。

    R8：与 verify_local 受理共用 stop_continue_admission——单一受支持 provider
    且单设备、设备在线、设备具备停止能力（runtime_recovery_stop_v1）、设备
    stop 栅栏不忙（排除本 scope 原调用：本任务运行中的原调用不算忙）、行未请求
    取消。任何不可受理都以按钮不投影表达；点击时的具体错误码由受理侧给出。
    pending 核验期间的按钮禁用由前端按 local_verification.state 处理（与既有
    四按钮一致）。
    """
    from src.local_tools.repository import owned_invocation_ids
    from .contracts import RunnerError
    from .local_verification import STOP_CAPABILITY, stop_continue_admission
    if row.get('cancel_requested'):
        return False
    ids = owned_invocation_ids(checkpoint.get('execution') or {})
    if not ids:
        return False
    try:
        stop_continue_admission(cursor, row, sorted(ids), capability=STOP_CAPABILITY,
            fence=True, online=True)
    except RunnerError:
        return False
    return True


def with_local_operation_facts(cursor, row):
    """Transient read projection; frozen IDs and unknown history remain untouched."""
    if row is None:
        return None
    checkpoint = row.get('checkpoint') or {}
    held = set(checkpoint.get('detached_local_invocations') or []) - set(checkpoint.get('verified_local_invocations') or [])
    value = row
    if held and checkpoint.get('detached_local_wait'):
        from src.local_tools.repository import operation_completion_known
        cursor.execute('SELECT * FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s AND session_id=%s AND id=ANY(%s::uuid[])',
            (row['tenant_id'], row['user_id'], row['session_id'], sorted(held)))
        settled = {str(item['id']) for item in cursor.fetchall() if operation_completion_known(dict(item))}
        value = {**row, '_unresolved_local_invocations': sorted(held - settled)}
    # scheduled 的接续编排被操作矩阵排除（设计 §5.2），投影同样不宣称；
    # 廉价前置先行短路，不满足时不触发完整 applicability 判定与设备栅栏查询。
    if (value.get('source') == 'chat' and value.get('session_kind') == 'web'
            and value.get('status') in {'waiting', 'paused', 'interrupted'}
            and not value.get('worker_id') and not value.get('lease_until')
            and not checkpoint.get('detached_local_wait')):
        value = {**value, '_stop_and_continue_available':
            _stop_and_continue_acceptable(cursor, value, checkpoint)}
    return value


def public_runner(row):
    """Explicit allowlist: tokens, checkpoints, prompts, receipts never cross API."""
    value = {
        "runner_id": row["runner_id"], "session": {"kind": row["session_kind"], "session_id": row["session_id"]},
        "source": row["source"],
        "status": row["status"], "settlement_status": row["settlement_status"],
        "client_request_id": row["client_request_id"],
        "profile_id": row['profile_id'],
        "queue_order": row['queue_order'],
        "revision": row["revision"], "cancel_requested": row["cancel_requested"],
        "pause_requested": row.get('pause_requested',False),
        "resume_requested": bool(row.get('resume_control_id')),
        "view_revision": row["view_revision"], "control_revision": row["control_revision"],
        "accepted_at": row["accepted_at"], "updated_at": row["updated_at"],
        "finished_at": row.get("finished_at"), "snapshot": _public_snapshot(row["public_snapshot"]),
        # attempt：执行回合号（每次领取/恢复 +1，恢复回合键与任务视图展示用，
        # 设计 §4.6/§5.5，通用非敏感补充）
        "attempt": row.get("attempt"),
        "result": _public_result(row.get("result")),
    }
    snapshot = row.get('public_snapshot') or {}
    if (row['source'] == 'chat' and row['session_kind'] == 'web' and row['status'] == 'running'
            and not value['cancel_requested'] and not value['pause_requested']
            and snapshot.get('draft_attempt') == row.get('attempt')
            and isinstance(snapshot.get('draft_output'), str)):
        value['snapshot']['draft_output'] = snapshot['draft_output']
    if row["source"] == "scheduled":
        # scheduled 来源公开补充（设计 §5.5）：触发原因来自 input.request_data，
        # 非敏感，运行中即可读（任务视图执行记录不依赖终态消息 metadata）。
        scheduled = ((row.get("input") or {}).get("request_data") or {}).get("scheduled")
        if isinstance(scheduled, dict):
            projected = _display_fields(scheduled, ("task_id", "trigger"))
            if projected:
                value["scheduled"] = projected
    checkpoint = row.get('checkpoint') or {}
    # 终态 cancelled 的取消来源白名单透出：仅 superseded_by_new_message /
    # superseded_by_other_client（渠道新消息/其他端取代在途执行，与 contracts 常量同值；
    # 本模块保持零依赖不 import），供 web_c 聊天页区分「用户主动停止」与「被取代」。
    # 其余取消原因不透出，防内部枚举泄漏。
    cancel_reason = checkpoint.get('cancel_reason')
    if row["status"] == "cancelled" and cancel_reason in (
        'superseded_by_new_message',
        'superseded_by_other_client',
    ):
        value['cancel_reason'] = cancel_reason
    # 仅在输入 request_data 显式携带 client_id 时透出（用于多端来源比对，旧行零变化）
    req_data = (row.get('input') or {}).get('request_data') or {}
    if isinstance(req_data, dict) and req_data.get('client_id'):
        value['client_id'] = str(req_data['client_id'])
    verification = checkpoint.get('local_verification')
    from .continuous import enabled
    if enabled(checkpoint,row.get('input')):
        value['execution_mode'] = 'continuous'
    usage = row.get('public_snapshot',{}).get('usage')
    if isinstance(usage,dict):
        value['usage'] = _display_fields(usage,('task_credits','session_credits','pending','updated_at'))
    blocked = checkpoint.get('sleep_blocked')
    if isinstance(blocked,dict) and isinstance(blocked.get('error_code'),str):
        code = blocked['error_code']
        value['sleep_blocked'] = {'error_code':code if len(code)<=128 and code.replace('_','').isalnum()
            else 'SLEEP_RECOVERY_BLOCKED'}
    if isinstance(verification, dict):
        value['local_verification'] = {key: verification.get(key) for key in
            ('invocation_id', 'state', 'resource_stopped', 'page_observed', 'target_relation', 'error_code', 'stop_error_code', 'continue_after_stop')}
        if isinstance(verification.get('page_summary'), dict):
            value['local_verification']['page_summary'] = _display_fields(verification['page_summary'],
                ('observed', 'page_kind', 'result', 'filter_count', 'panel_open', 'count_result'))
        value['local_verification']['waiting_ended'] = checkpoint.get('detached_local_wait') is True
        if verification.get('state') in {'queued', 'claimed', 'running'} and verification.get('deadline_at'):
            from datetime import datetime, timezone
            if datetime.fromisoformat(verification['deadline_at']) < datetime.now(timezone.utc):
                value['local_verification'].update(state='failed', error_code='LOCAL_VERIFICATION_FAILED')
    held = set(checkpoint.get('detached_local_invocations') or []) - set(checkpoint.get('verified_local_invocations') or [])
    held = set(row.get('_unresolved_local_invocations', held))
    if held and checkpoint.get('detached_local_wait'):
        value['local_verification_available'] = True
    local_wait = local_recovery_applicable(row)
    from .auto_local_recovery import CANCEL_CHECKPOINT_KEY, CHECKPOINT_KEY, publicly_automatic
    if checkpoint.get(CHECKPOINT_KEY) or checkpoint.get(CANCEL_CHECKPOINT_KEY):
        from src.config.settings import settings
        if publicly_automatic(row, checkpoint, settings.agent_runner.auto_local_recovery_providers, local_wait):
            value['local_recovery_mode'] = 'automatic'
    if local_wait:
        value['local_recovery'] = True
        root = checkpoint.get('execution') or {}
        from src.local_tools.repository import owned_invocation_ids
        owned = bool(owned_invocation_ids(root))
        value['local_recovery_kind'] = 'original_operation' if owned else 'dispatch_unconfirmed'
        if row['source'] == 'scheduled':
            # 操作矩阵（设计 §5.2）：scheduled 用户只有设备核对 verify/stop 与
            # 独立 cancel 入口；resume/end 仍被控制矩阵与 end-waiting 门拒绝，
            # 公开动作只宣称真实可执行的（避免"按钮可见、点击必失败"）
            value['local_recovery_actions'] = ['verify', 'stop'] if owned else []
        else:
            actions = ['verify', 'stop'] if owned else []
            if owned and row.get('_stop_and_continue_available'):
                # 契约「停止与接续」：服务端可受理才投影的一键停止并继续。
                actions.append('stop_and_continue')
            actions += ['end'] if row.get('cancel_requested') else ['resume', 'end']
            value['local_recovery_actions'] = actions
    return value
