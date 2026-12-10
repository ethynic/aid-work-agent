"""Resume WeCom reads and reconcile an original send without replaying it."""

import asyncio

from .operations import (
    PROVIDER, READ_MANY, READ_ONE, READ_OPERATIONS, RECONCILE, RECONCILIATION_KIND, SEND_TEXT,
    UPGRADE_MESSAGE, DeviceCall, enqueue_in_tx, observer, required,
)
from src.local_tools.plugin_operations import PluginOperationUnavailable

RESOLVE_BRANCH = 'wecom.resolve'


def named_send(role, arguments):
    return (role == SEND_TEXT and isinstance(arguments.get('session'),str)
        and not arguments['session'].startswith('ws1.'))


def resolve_arguments(arguments):
    return {'session':arguments['session'],'limit':1,'resolve_only':True}


def canonical_send_arguments(arguments, invocation):
    """The original owned DB resolution, rather than a title, fixes the target."""
    from src.local_tools.repository import observed_invocation
    observed = observed_invocation(invocation)
    session = ((observed.get('result_json') or {}).get('data') or {}).get('session')
    if observed.get('state') == 'succeeded' and isinstance(session,str) and session.startswith('ws1.'):
        return {**arguments,'session':session}
    return None


def validate_resolve_phase(arguments, ref):
    return (ref.get('branch') == RESOLVE_BRANCH and ref.get('ordinal') == 0
        and (ref.get('request') or {}).get('operation_role', READ_ONE) == READ_ONE
        and (ref.get('request') or {}).get('provider_key') == 'wecom'
        and (ref.get('request') or {}).get('arguments') == resolve_arguments(arguments))


def modern_call(role, arguments):
    return role == READ_MANY or (
        role in {READ_ONE, SEND_TEXT}
        and isinstance(arguments.get('session'), str))


def readonly_db_call(role, arguments):
    return role == READ_MANY or (role == READ_ONE
        and (isinstance(arguments.get('session'), str) or arguments.get('channel') == 'local-db'))


async def _reconcile(owner, pending, identity, progress):
    from .wecom_send_status import resolve_original, SendStatusScopeError

    await owner.authorize_operation()
    try:
        scope = await asyncio.to_thread(resolve_original, identity.tenant_id, identity.user_id,
            identity.session_id, pending['invocation_id'], device_id=pending['device_id'])
    except SendStatusScopeError:
        return None
    # Existing send-status admission validates the owned original receipt at
    # enqueue/claim/start. The deterministic key reconnects this read after a
    # server restart; it never names or creates a replacement send.
    key = ':'.join(('wecom-reconcile', owner.root.attempt.runner_id,
        owner.state.execution_id, owner.call_id, pending['invocation_id']))
    def enqueue():
        from src.services.agent_runner.ownership import lock_runner
        from src.local_tools.repository import get_invocation
        with owner.root.repository.connection_factory() as connection:
            cursor = connection.cursor()
            lock_runner(cursor, owner.root.attempt.runner_id, owner.root.attempt, dispatch=True)
            cursor.execute('''SELECT * FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s
                AND device_id=%s AND session_id=%s AND provider_key=%s AND business_kind=%s
                AND dedupe_key=%s AND business_ref->>'send_invocation_id'=%s''',
                (identity.tenant_id, identity.user_id, scope['device_id'], identity.session_id, PROVIDER,
                 RECONCILIATION_KIND, key, pending['invocation_id']))
            original = cursor.fetchone()
            if original is not None:
                return dict(original)
            invocation_id = enqueue_in_tx(cursor, identity.tenant_id, identity.user_id,
                scope['device_id'], RECONCILE, {'receipt_id': scope['receipt_id']},
                identity.session_id, business_kind=RECONCILIATION_KIND,
                business_ref={'version': 1, 'send_invocation_id': pending['invocation_id']},
                dedupe_key=key, verify_binding=True)
            connection.commit()
        return get_invocation(invocation_id, identity.tenant_id)

    async with owner.root.lock:
        owner.root._check_usage()
        invocation = await asyncio.to_thread(enqueue)
    return await DeviceCall(RECONCILE)._poll_invocation(invocation, identity.tenant_id, progress, durable=True)


async def run(proxy, operation, kwargs, *, device=None):
    from src.local_tools.repository import DeviceOperationUnresolved
    from .wecom_send_status import SendStatusScopeError

    owner = operation.owner
    state = owner.state
    identity = state.identity
    arguments = {key: value for key, value in kwargs.items() if not key.startswith('_')}
    role = proxy.operation_role
    if role == SEND_TEXT and arguments.get('mentions') == []:
        arguments.pop('mentions')
    progress = kwargs.get('_progress_queue')
    pending = state.resources.setdefault('wecom_pending_sends', {})
    requested = target = arguments.get('session')
    blocked_key = next((key for key, item in pending.items()
        if target is not None and target in {key, item.get('requested_session')}), None)
    expected_device = None
    if named_send(role,arguments) and blocked_key is None:
        from src.local_tools.lifecycle import LocalOperationScope
        # Only first-use names need resolution. The read's existing owned phase
        # durably records the exact locator before the main write can be bound.
        resolved = await poll_conversation(READ_ONE, LocalOperationScope(owner, RESOLVE_BRANCH, 0),
                                           resolve_arguments(arguments), identity, device, progress)
        saved = await owner.saved_phase(branch=RESOLVE_BRANCH,ordinal=0) if resolved.get('success') else None
        canonical = canonical_send_arguments(arguments,saved['invocation']) if saved else None
        if canonical is None:
            failure = ('DB_READ_INTERRUPTED' if resolved.get('effect') == 'unknown'
                or resolved.get('code') == 'EXECUTION_UNKNOWN' else resolved.get('code'))
            return {'success':False,'code':(failure if not resolved.get('success') else None)
                    or 'WECOM_SESSION_RESOLUTION_FAILED',
                'effect':'none','invocation_id':resolved.get('invocation_id'),
                'message':'目标会话尚未唯一定位，本次没有发送消息；可按原因恢复后重试，其他会话可继续。',
                'recovery_action':'retry_original_read',
                'data':{'stage':'resolve','requested_session':requested,'cause':resolved.get('code')}}
        arguments = canonical
        target = arguments['session']
        expected_device = saved['request']['device_id']
        blocked_key = next((key for key,item in pending.items()
            if target in {key,item.get('requested_session')}),None)
    blocked = pending.get(blocked_key)
    resolutions = []
    # Bound the work per tool invocation; the next ordinary read continues
    # the remaining targets without another scheduler or a model status tool.
    for session, item in list(pending.items())[:4]:
        try:
            checked = await _reconcile(owner, item, identity, progress)
        except (DeviceOperationUnresolved, SendStatusScopeError):
            checked = None
        if checked and checked.get('success') and (checked.get('data') or {}).get('send_status') == 'confirmed':
            resolutions.append({'session': session, 'invocation_id': item['invocation_id'],
                'send_status': 'confirmed', 'reconciliation': checked['data'].get('reconciliation')})
            del pending[session]
        else:
            # Persist round-robin order in the existing checkpoint map, so a
            # fifth target is not starved by four long-lived unknown sends.
            pending[session] = pending.pop(session)
    if role == SEND_TEXT and blocked is not None:
        return {'success': False, 'code': 'WECOM_SEND_PENDING' if blocked_key in pending else 'WECOM_SEND_RECONCILED',
            'effect': 'none', 'invocation_id': None,
            'message': ('该会话上一条发送仍待核对，本次没有再次发送；可继续读取及处理其他会话。'
                if blocked_key in pending else '上一条发送已确认，本次没有再次发送；请按最新会话内容判断后续回复。'),
            'data': {'session': target, 'send_invocation_id': blocked['invocation_id'], 'reconciled_sends': resolutions}}
    recovery = []
    reading = role in READ_OPERATIONS and not arguments.get('attachment')
    if reading:
        from .wecom_inbound import before_read

        async def reread(item):
            from src.local_tools.lifecycle import LocalOperationScope
            return await poll_conversation(READ_ONE,
                LocalOperationScope(owner, 'wecom.inbound.' + item['source_invocation_id'] + '.' + str(item['msg_id']), 0),
                {'session': item['session'], 'cursor': item['recovery_cursor'], 'limit': 1},
                identity, device, progress, expected_device_id=owner.bound_product_device(PROVIDER))

        recovery = await before_read(owner, reread)
    result = await poll_conversation(role, operation, arguments, identity, device, progress,
                                     expected_device_id=expected_device, claimed_tool=proxy)
    unknown = result.get('effect') == 'unknown' or result.get('code') == 'EXECUTION_UNKNOWN'
    if unknown and readonly_db_call(role, arguments):
        result = {**result, 'success': False, 'code': 'DB_READ_INTERRUPTED', 'effect': 'none',
            'message': '数据库读取中断，未发送消息、未推进游标；保留原游标后重读即可。',
            'recovery_action': 'retry_original_read'}
    elif unknown and role == SEND_TEXT:
        original = await owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
        if original and result.get('invocation_id'):
            canonical = target if target.startswith('ws1.') else (result.get('data') or {}).get('session') or target
            pending[canonical] = {'invocation_id': result['invocation_id'], 'requested_session': requested,
                'device_id': original['request']['device_id']}
        result = {**result, 'message': '该次发送可能已发生，原任务会只读对账；勿重发，其他独立会话可继续。',
            'recovery_action': 'reconcile_original_send'}
    if reading:
        from .wecom_inbound import after_read
        result = await after_read(owner, result, arguments, recovery=recovery)
    if reading and result.get('success'):
        result['_no_truncate'] = True
    if resolutions:
        result = {**result, 'data': {**(result.get('data') or {}), 'reconciled_sends': resolutions}}
    return result


async def poll_conversation(role, operation, arguments, identity, device, progress, *,
                            expected_device_id=None, claimed_tool=None):
    from src.local_tools.durable_flow import LocalContinuationRequired
    from src.local_tools.lifecycle import local_operation_scope
    from src.local_tools.plugin_tool import RuntimePluginTool

    owner = operation.owner
    saved = await owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
    with local_operation_scope(owner, branch=operation.branch, ordinal=operation.ordinal):
        if saved:
            request, original = saved['request'], saved['invocation']
            if (request['arguments'] != arguments or request['provider_key'] != PROVIDER
                    or request.get('operation_role', role) != role
                    or expected_device_id is not None and request['device_id'] != expected_device_id):
                raise LocalContinuationRequired('LOCAL_PHASE_INTENT_CHANGED', str(original['id']))
            tool = observer(role, original)
            tool._push_progress(progress, {'type': 'started', 'invocation_id': str(original['id']),
                                           'text': '正在等待原本机操作'})
            return await tool._poll_invocation(original, identity.tenant_id, progress, durable=True)
        if role == SEND_TEXT and identity.source == 'wecom_proxy':
            from .proxy_settlement import confirmed_duplicate_reply

            # A batch Runner finishes each tool before it dispatches the next.
            # Its durable receipt survives worker recovery and a new model call ID.
            original, readback = await asyncio.to_thread(confirmed_duplicate_reply, identity.tenant_id,
                owner.root.attempt.runner_id, arguments.get('session'), arguments.get('text'))
            if original is not None:
                await owner.authorize_operation()
                if original['state'] != 'succeeded':
                    invocation_id = str(original['id'])
                    return {'success': False, 'code': 'WECOM_SEND_RECONCILED', 'effect': 'none', 'invocation_id': None,
                        'message': '上一条发送已确认，本次没有再次发送。',
                        'data': {'session': arguments['session'], 'send_invocation_id': invocation_id,
                                 'reconciled_sends': [{'session': arguments['session'], 'invocation_id': invocation_id,
                                     'send_status': 'confirmed', 'reconciliation': readback}]}}
                return observer(role, original)._map_terminal(original)
        if device is None:
            return {'success': False, 'code': 'LOCAL_NOT_DISPATCHED', 'effect': 'none',
                    'message': '原设备操作尚未派发'}
        device_id = str(device['id'])
        if expected_device_id is not None and expected_device_id != device_id:
            return {'success': False, 'code': 'DEVICE_UNAVAILABLE', 'effect': 'none',
                    'message': '原设备已变化，本次未派发'}
        try:
            resolved = await asyncio.to_thread(required, device, role)
        except PluginOperationUnavailable:
            return {'success': False, 'code': 'TOOL_NOT_SUPPORTED', 'effect': 'none', 'message': UPGRADE_MESSAGE}
        if role == SEND_TEXT and arguments.get('mentions'):
            mentions = (resolved.definition['inputSchema'].get('properties') or {}).get('mentions') or {}
            member = ((mentions.get('items') or {}).get('properties') or {}).get('user_id') or {}
            if mentions.get('type') != 'array' or member.get('type') != 'string':
                return {'success': False, 'code': 'WECOM_MENTION_CAPABILITY_REQUIRED', 'effect': 'none',
                        'message': UPGRADE_MESSAGE + '请勿改成纯文本重发这条消息。'}
        if claimed_tool is not None and claimed_tool.plugin_manifest_digest is not None and (
                claimed_tool.name != resolved.tool_name or claimed_tool.plugin_manifest_digest != resolved.digest):
            from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE, PLUGIN_CHANGED_MESSAGE
            return {'success': False, 'code': PLUGIN_CHANGED_CODE, 'effect': 'none', 'message': PLUGIN_CHANGED_MESSAGE}
        tool = RuntimePluginTool(device_id=device_id, provider_key=PROVIDER,
                                 definition=resolved.definition, plugin_manifest_digest=resolved.digest)
        return await tool._dispatch_and_wait(identity.tenant_id, identity.user_id, identity.session_id,
                                            device, arguments, progress)


async def execute(proxy, operation, device, arguments, progress):
    if operation is None:
        from src.tools.context import current_tool_execution_context
        context = current_tool_execution_context()
        result = await DeviceCall(proxy.operation_role)._dispatch_and_wait(
            context.tenant_id, context.user_id, context.session_id, device, arguments, progress,
            expected_digest=proxy.plugin_manifest_digest, require_selected=not proxy.allow_unselected)
        if proxy.operation_role in READ_OPERATIONS and result.get('success'):
            result['_no_truncate'] = True
        return result
    if arguments is None:
        arguments = operation.owner.state.tools[operation.owner.call_id].call.arguments
        if proxy.operation_role == SEND_TEXT and named_send(SEND_TEXT, arguments):
            owner = operation.owner
            original = await owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
            if original is None:
                from src.local_tools import repository
                from src.local_tools.plugin_operations import signed_agent_definition
                devices = await asyncio.to_thread(repository.list_devices, owner.state.identity.tenant_id,
                                                 owner.state.identity.user_id)
                device = next((item for item in devices if str(item['id']) == proxy.device_id
                               and item.get('status') == 'active'), None)
                if device is not None:
                    try:
                        resolved = await asyncio.to_thread(required, device, SEND_TEXT)
                    except PluginOperationUnavailable:
                        return {'success': False, 'code': 'TOOL_NOT_SUPPORTED', 'effect': 'none', 'message': UPGRADE_MESSAGE}
                    accepts_original = signed_agent_definition(resolved.definition, (proxy.name,), unrestricted=False)
                    if accepts_original is None or (proxy.plugin_manifest_digest is not None
                                                    and resolved.digest != proxy.plugin_manifest_digest):
                        from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE, PLUGIN_CHANGED_MESSAGE
                        return {'success': False, 'code': PLUGIN_CHANGED_CODE, 'effect': 'none',
                                'message': PLUGIN_CHANGED_MESSAGE}
                    proxy.name = resolved.tool_name
                    proxy.plugin_manifest_digest = resolved.digest
        if proxy.operation_role == RECONCILE:
            saved = await operation.owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
            if saved:
                from src.local_tools.durable_flow import LocalContinuationRequired
                from .wecom_send_status import SendStatusScopeError, rejected_before_dispatch, resolve_original
                request, invocation = saved['request'], saved['invocation']
                if not rejected_before_dispatch(invocation, arguments, request):
                    identity = operation.owner.state.identity
                    try:
                        status = await asyncio.to_thread(resolve_original, identity.tenant_id, identity.user_id,
                            identity.session_id, arguments.get('send_invocation_id'), device_id=request['device_id'])
                    except SendStatusScopeError as error:
                        raise LocalContinuationRequired('LOCAL_PHASE_INTENT_CHANGED', str(invocation['id'])) from error
                    if request['arguments'] != {'receipt_id': status['receipt_id']}:
                        raise LocalContinuationRequired('LOCAL_PHASE_INTENT_CHANGED', str(invocation['id']))
                arguments = request['arguments']
    if modern_call(proxy.operation_role, arguments):
        return await run(proxy, operation, {**arguments, '_progress_queue': progress}, device=device)
    return await poll_conversation(proxy.operation_role, operation, arguments, operation.owner.state.identity,
                                    device, progress, claimed_tool=proxy)


def saved_product_phases(state, call_id):
    return [(key, ref) for key, ref in (state.resources.get('local_invocations') or {}).items()
            if ref.get('tool_call_id') == call_id and (ref.get('request') or {}).get('provider_key') == PROVIDER]


async def recovery_tool(state, call):
    from src.local_tools.plugin_tool import RuntimePluginTool
    from .operations import project_operation_result

    phases = saved_product_phases(state, call.id)
    main = next((ref for _, ref in phases if ref.get('branch') == 'main' and ref.get('ordinal') == 0), None)
    if main is None:
        main = next((ref for _, ref in phases if ref.get('branch') == RESOLVE_BRANCH), None)
        if main is None or not named_send(SEND_TEXT, call.arguments):
            return None
        request = main['request']
        return RuntimePluginTool(device_id=request['device_id'], provider_key=PROVIDER,
            definition={'name': call.name, 'operation': {'version': 1, 'role': SEND_TEXT}},
            plugin_manifest_digest=request.get('plugin_manifest_digest'), product_execution=execute,
            result_transform=project_operation_result, allow_unselected=True)
    request = main['request']
    role = request.get('operation_role')
    if role is None:
        native = request.get('arguments') or {}
        from .operations import invocation_role
        record = {'provider_key': PROVIDER, 'business_kind': 'agent_runner', 'business_ref': main,
                  'arguments_json': native, 'tool_name': request['tool_name'], 'device_id': request['device_id'],
                  'tenant_id': state.identity.tenant_id, 'user_id': state.identity.user_id}
        role = invocation_role(record)
        if role is None and set(native) <= {'sessions', 'cursor', 'limit'}:
            from src.db.database import get_db_connection

            def historical_role():
                with get_db_connection() as connection, connection.cursor() as cursor:
                    return invocation_role(record, cursor=cursor)

            role = await asyncio.to_thread(historical_role)
        if set(native) == {'receipt_id'}:
            role = RECONCILE
    definition = {'name': request['tool_name']}
    if role is not None:
        definition['operation'] = {'version': 1, 'role': role}
    return RuntimePluginTool(device_id=request['device_id'], provider_key=PROVIDER, definition=definition,
        plugin_manifest_digest=request.get('plugin_manifest_digest'), product_execution=execute,
        result_transform=project_operation_result)


def can_restore(row, state, fact, phases, connection_factory):
    """Verify stored requests and ownership without rediscovering a device or authorizing new IO."""
    from src.core.agent_engine.contracts import CheckpointFailure
    from src.services.agent_runner.contracts import RunnerError
    from src.services.agent_runner.local_invocations import LocalPhase
    from src.services.agent_runner.local_owner import RunnerLocalLifecycle
    from src.services.agent_runner.local_recovery import stored_deadline_expired
    from .operations import invocation_role
    from src.local_tools import repository
    from .wecom_inbound import validate_read_phase
    from .wecom_send_status import is_reconciliation, original_scope, rejected_before_dispatch, SendStatusScopeError

    main = None
    resolved = None
    verified = set((row.get('checkpoint') or {}).get('verified_local_invocations') or ())
    for key, reference in phases:
        phase = LocalPhase(state.execution_id, fact.call.id, reference['branch'], reference['ordinal'])
        original = repository.get_invocation(reference['invocation_id'], row['tenant_id'])
        try:
            if key != phase.key(row['runner_id']) or phase.ordinal != 0:
                raise CheckpointFailure('LOCAL_INVOCATION_OWNER_VERIFICATION_REQUIRED')
            RunnerLocalLifecycle.validate_invocation(state.identity, row['runner_id'], phase, reference, original)
        except CheckpointFailure as error:
            raise RunnerError('LOCAL_INVOCATION_OWNER_VERIFICATION_REQUIRED', 409) from error
        if stored_deadline_expired(original):
            raise RunnerError('LOCAL_DEADLINE_VERIFICATION_REQUIRED', 409)
        if phase.branch == 'main':
            main = original
        elif phase.branch == RESOLVE_BRANCH:
            if not named_send(SEND_TEXT, fact.call.arguments) or not validate_resolve_phase(fact.call.arguments, reference):
                return False
            resolved = original
        elif phase.branch.startswith('wecom.inbound.'):
            validate_read_phase(row, state, fact, reference, original)
        else:
            return False
    if main is None:
        if not resolved or canonical_send_arguments(fact.call.arguments, resolved) is None:
            return False
        from src.services.agent_runner.local_invocations import _execution, phase_binding
        from src.services.agent_runner.ownership import lock_runner
        with connection_factory() as connection:
            cursor = connection.cursor()
            current = lock_runner(cursor, row['runner_id'])
            if (current['revision'] != row['revision'] or current['lease_valid']
                    or current['status'] not in {'waiting', 'paused', 'interrupted'} or current.get('cancel_requested')):
                return False
            node = _execution(current['checkpoint'], state.execution_id, row['runner_id'])
            original = (node.get('tools') or {}).get(fact.call.id) or {}
            phase = LocalPhase(state.execution_id, fact.call.id, 'main', 0)
            return original.get('call') == vars(fact.call) and phase_binding(cursor, current, phase) is None
    arguments = dict(fact.call.arguments)
    role = invocation_role(main)
    if role is None and set(main.get('arguments_json') or {}) <= {'sessions', 'cursor', 'limit'}:
        with connection_factory() as connection, connection.cursor() as cursor:
            role = invocation_role(main, cursor=cursor)
    if main['tool_name'] != fact.call.name and not (
            resolved and named_send(role, arguments) and (main.get('business_ref') or {}).get('operation_role') == role):
        return False
    if role == SEND_TEXT and arguments.get('mentions') == []:
        arguments.pop('mentions')
    if named_send(role, arguments):
        if not resolved or str(resolved['device_id']) != str(main['device_id']):
            return False
        arguments = canonical_send_arguments(arguments, resolved)
    if is_reconciliation(main):
        try:
            request = next(ref['request'] for _, ref in phases if ref['branch'] == 'main')
            if rejected_before_dispatch(main, arguments, request):
                arguments = request['arguments']
            else:
                with connection_factory() as connection:
                    scope = original_scope(connection.cursor(), row['tenant_id'], row['user_id'], row['session_id'],
                                           arguments.get('send_invocation_id'), device_id=main['device_id'])
                arguments = {'receipt_id': scope['receipt_id']}
        except SendStatusScopeError as error:
            raise RunnerError('LOCAL_PHASE_INTENT_CHANGED', 409) from error
    if arguments != main['arguments_json']:
        raise RunnerError('LOCAL_PHASE_INTENT_CHANGED', 409)
    terminal = repository.observed_invocation(main)
    if terminal.get('effect') == 'unknown' or terminal.get('state') == 'unknown':
        return (repository.operation_completion_known(terminal) or str(main['id']) in verified
                or readonly_db_call(role, arguments) or (role == SEND_TEXT and modern_call(role, arguments)))
    return True
