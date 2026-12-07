"""Attempt-owned Boss overlay continuation; legacy proxy flow remains separate."""

import asyncio
import hashlib
import json

from .durable_flow import LocalContinuationRequired, requires_healing, healing_requires_verification
from .lifecycle import local_operation_scope


def _wecom_task_device_hint(proxy):
    """Trusted per-task device from the accepted request data (R05).

    request_data 只能由服务端受信提交写入（Web 网关/调度器均不透传任意字段），
    经 ToolExecutionContext 到达工具执行；绑定提示不是模型权限。
    AgentRequestContext 会把 request_data 冻结为 MappingProxyType，
    判断必须走 Mapping 而不是 dict。
    """
    try:
        from collections.abc import Mapping

        from src.tools.context import current_tool_execution_context
        context = current_tool_execution_context()
        data = getattr(context, 'request_data', None)
        device_id = data.get('wecom_task_device') if isinstance(data, Mapping) else None
        return str(device_id) if device_id else None
    except Exception:
        return None


def _accepted_daily_device_hint(operation, tenant_id, user_id, session_id):
    """Use request data only for the matching durable Runner owner."""
    from collections.abc import Mapping

    from src.services.agent_runner.wecom_device_binding import accepted_daily_device
    from src.tools.context import current_tool_execution_context

    context = current_tool_execution_context()
    owner = operation.owner
    identity = owner.state.identity
    if (context is None or context.tenant_id != tenant_id or context.user_id != user_id
            or context.session_id != session_id or identity.tenant_id != tenant_id
            or identity.user_id != user_id or identity.session_id != session_id
            or identity.session_kind != 'web'
            or identity.source not in ('chat', 'scheduled')
            or not isinstance(context.request_data, Mapping)):
        return None
    return accepted_daily_device(context.request_data)


async def _ready_device_by_id(proxy, tenant_id, user_id, device_id, *, require_selected=True):
    """Resolve the bound device with the same readiness gates as selected-device dispatch."""
    from datetime import datetime, timezone

    from . import repository
    from .device_policy import device_ready_error

    devices = await asyncio.to_thread(repository.list_devices, tenant_id, user_id)
    device = next((item for item in devices if str(item.get('id')) == str(device_id)), None)
    if device is None:
        return None, '设备不属于当前账号或已解绑'
    if device.get('status') != 'active':
        return None, '设备已停用'
    ready_error = device_ready_error(device, proxy.name, datetime.now(timezone.utc),
                                    require_selected=require_selected)
    if ready_error == 'offline':
        return None, '设备离线（Runtime 未运行或不可达）'
    if ready_error == 'unsupported':
        return None, proxy.unsupported_provider_message
    return device, None


def _known(result, proxy=None):
    if proxy is not None and getattr(proxy, 'provider_key', None) == 'wecom':
        from .lifecycle import current_local_operation
        from .wecom_flow import modern_call
        operation = current_local_operation()
        call = operation.owner.state.tools[operation.owner.call_id].call if operation else None
        if call is not None and modern_call(proxy.name, call.arguments):
            return result
    from .boss_visual_recovery import cli_owns_recovery
    if cli_owns_recovery(result):
        return result  # Preserve unknown as unknown; local recovery has already finished.
    if result.get('code')=='EXECUTION_UNKNOWN' or result.get('effect')=='unknown':
        from .boss_visual_recovery import is_visual_failure
        if proxy is not None and is_visual_failure(proxy, result):
            return result
        # R8 接续语义（契约「停止与接续」）：_runtime_completion 结束证据（Phase 3
        # write_result 能力核验后原样落库）证明执行已停稳——未知业务效果作为事实交回
        # 原任务，依赖步骤保持先核对；无证据的 unknown 语义不动（效果未知不重放）。
        from .repository import runtime_completion_evidence
        if result.get('invocation_id') and runtime_completion_evidence(result.get('data')) is not None:
            return result
        # R9 停稳证明同权：v3 停稳已核（invocation ∈ Runner checkpoint
        # verified_local_invocations，随领取经 DurableControl.envelope 载入本 attempt）
        # 覆盖原业务回执已丢的场景——未知效果保留为事实交回原任务，不产生新派发
        #（未知发送仍不得重发，unknown 语义不动）；无 owner 上下文（旧链路/测试）跳过。
        if result.get('invocation_id'):
            from .lifecycle import current_local_operation
            operation = current_local_operation()
            envelope = getattr(getattr(getattr(operation, 'owner', None), 'root', None),
                'envelope', None) or {}
            if str(result['invocation_id']) in (envelope.get('verified_local_invocations') or []):
                return result
        raise LocalContinuationRequired('LOCAL_EFFECT_VERIFICATION_REQUIRED',result.get('invocation_id'))
    return result


async def poll_operation(proxy, operation, arguments, *, tenant_id, user_id, session_id, progress_queue,
                         expected_device_id=None, allow_visual_input_unknown=False):
    """Only a new original phase selects a device; saved phases poll their old ID."""
    if proxy.name == 'wecom_message_send' and arguments.get('mentions') == []:
        arguments = {key: value for key, value in arguments.items() if key != 'mentions'}
    original = await operation.owner.saved_phase(branch=operation.branch,ordinal=operation.ordinal)
    if original is not None:
        request, invocation = original['request'],original['invocation']
        compared_arguments = arguments
        from .proxy_tool import WecomSendStatusTool
        if type(proxy) is WecomSendStatusTool:
            from .wecom_send_status import SendStatusScopeError, rejected_before_dispatch
            try:
                compared_arguments = request['arguments'] if rejected_before_dispatch(invocation, arguments, request) else (
                    await proxy.native_arguments(tenant_id, user_id, session_id, arguments, request['device_id']))
            except SendStatusScopeError as error:
                raise LocalContinuationRequired('LOCAL_PHASE_INTENT_CHANGED', str(invocation['id'])) from error
        if (request['arguments']!=compared_arguments or request['tool_name']!=proxy.name
                or expected_device_id is not None and request['device_id']!=expected_device_id):
            raise LocalContinuationRequired('LOCAL_PHASE_INTENT_CHANGED',str(invocation['id']))
        proxy._push_progress(progress_queue,{'type':'started','invocation_id':str(invocation['id']),
            'text':f'⏳ 正在等待原本机操作：{proxy.display_name}'})
        with local_operation_scope(operation.owner, branch=operation.branch, ordinal=operation.ordinal):
            result = await proxy._poll_invocation(invocation,tenant_id,progress_queue,
                durable=True)
        if allow_visual_input_unknown and proxy.name == 'boss_overlay_dismiss' and arguments.get('recovery_ref'):
            return result
        return _known(result, proxy)
    if not tenant_id or not user_id:
        return {'success':False,'code':'NO_IDENTITY','message':'无法确定用户身份，请重新登录后再试'}
    # Recovery metadata is validated/bound by the CLI, not a domain input field.
    error = proxy._validate_args({key: value for key, value in arguments.items() if key not in {'_boss_target_ref', '_boss_expected_contact_ref'}})
    if error:
        return {'success':False,'code':'INVALID_ARGS','message':error}
    daily_device = (_accepted_daily_device_hint(operation, tenant_id, user_id, session_id)
                    if getattr(proxy, 'provider_key', None) == 'wecom' else None)
    bound_task_device = daily_device or (
        _wecom_task_device_hint(proxy) if getattr(proxy, 'provider_key', None) == 'wecom' else None)
    if bound_task_device:
        # Trusted task device ownership (R05): business-submitted tasks carry the
        # original device in request_data; refuse instead of silently switching.
        device, error = await _ready_device_by_id(proxy, tenant_id, user_id,
                                                 bound_task_device,
                                                 require_selected=daily_device is None)
        if device is None:
            return {'success':False,'code':'DEVICE_UNAVAILABLE','effect':'none',
                'recovery_action':'connect_original_device',
                'message':f'本任务绑定的原设备当前不可用（{error or "设备不在线"}）。'
                          + ('请在原设备启动 Runtime 后再继续；本任务不会改用其他电脑。'
                             if daily_device else
                             '请在原设备启动 Runtime 并保持选定后再继续；本任务不会改用其他电脑。')}
    else:
        device, error = await proxy._find_ready_device(tenant_id,user_id)
    if device is None:
        return {'success':False,'code':'DEVICE_UNAVAILABLE','effect':'none',
            'recovery_action':'connect_original_device',
            'message':f'{error or "原执行设备不可用"}。请确认原执行电脑的 Runtime 已启动、联网且设备可用，再在本会话继续。'}
    if expected_device_id is not None and str(device['id'])!=expected_device_id:
        return {'success':False,'code':'DEVICE_UNAVAILABLE','message':'原操作的设备已变更，未派发后续操作'}
    if proxy._tool_credit_price()>0:
        error = await proxy._tenant_credit_blocked(tenant_id)
        if error:
            return {'success':False,'code':'NO_CREDIT','message':error,'effect':None,'data':None,'invocation_id':None}
    with local_operation_scope(operation.owner,branch=operation.branch,ordinal=operation.ordinal):
        result = await proxy._dispatch_and_wait(tenant_id,user_id,session_id,device,arguments,progress_queue)
        if allow_visual_input_unknown and proxy.name == 'boss_overlay_dismiss' and arguments.get('recovery_ref'):
            return result
        return _known(result, proxy)


async def observed_model(owner, branch, ordinal, *, intent, invoke):
    """A saved provider response is a domain fact, never an Engine model step."""
    return await owner.model_phase(branch=branch,ordinal=ordinal,intent=intent,invoke=invoke)


async def run_base(proxy, operation, kwargs):
    if getattr(proxy, 'provider_key', None) == 'wecom':
        from .wecom_flow import modern_call, run
        if modern_call(proxy.name, kwargs):
            return await run(proxy, operation, kwargs)
    from .lifecycle import LocalOperationScope
    from .proxy_tool import BossOverlayInspectTool, BossOverlayDismissTool, settings, OVERLAY_HEAL_TOOL_NAME
    from src.services import overlay_heal_service
    from .domain_fee import write_domain_fee, invalidate_domain_fee_cache
    tenant_id,user_id,session_id = (kwargs.get(key) for key in ('_trusted_tenant_id','_trusted_user_id','_session_id'))
    progress = kwargs.get('_progress_queue')
    arguments = {key:value for key,value in kwargs.items() if not key.startswith('_')}
    original = await poll_operation(proxy,operation,arguments,tenant_id=tenant_id,user_id=user_id,
        session_id=session_id,progress_queue=progress,
        expected_device_id=kwargs.get('_resume_expected_device_id'))
    from .boss_visual_recovery import cli_owns_recovery, is_visual_failure, recover_operation, recovery_arguments
    from .execution_receipts import has_receipt_effect_conflict
    if has_receipt_effect_conflict(original):
        return original
    from src.services.agent_runner.auto_local_recovery import CHECKPOINT_KEY
    phase = operation.owner._phase(operation.branch, operation.ordinal) if hasattr(operation.owner, '_phase') else None
    if phase and ((operation.owner.root.envelope.get(CHECKPOINT_KEY) or {}).get(
            phase.key(operation.owner.root.attempt.runner_id)) or {}).get('status') == 'failed':
        return original
    if cli_owns_recovery(original):
        return original
    if is_visual_failure(proxy, original):
        saved = await operation.owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
        device_id = saved['request']['device_id']
        async def dispatch(name, branch, args):
            tool = proxy if name == proxy.name else BossOverlayInspectTool() if name == 'boss_overlay_inspect' else BossOverlayDismissTool()
            return await poll_operation(tool, LocalOperationScope(operation.owner, f'heal.visual.{branch}', operation.ordinal),
                recovery_arguments(original, arguments, args), tenant_id=tenant_id,user_id=user_id,
                session_id=session_id,progress_queue=progress,expected_device_id=device_id,
                allow_visual_input_unknown=name == 'boss_overlay_dismiss')
        return await recover_operation(proxy, original, dispatch)
    if isinstance(original.get('data'), dict) and 'operation_recovery' in original['data']:
        return original
    if original.get('success') or not requires_healing(proxy,original.get('code')):
        return original
    # A retry repeats the original requested action. Its error code does not
    # prove that action had no effect (partial/applied/missing are unsafe).
    if healing_requires_verification(proxy,original.get('code'),original.get('effect')):
        raise LocalContinuationRequired('LOCAL_HEAL_EFFECT_VERIFICATION_REQUIRED',original.get('invocation_id'))
    original_phase = await operation.owner.saved_phase(branch=operation.branch,ordinal=operation.ordinal)
    original_device_id = original_phase['request']['device_id']
    policy = await operation.owner.saved_domain(branch='heal.policy',ordinal=operation.ordinal)
    if policy is None:
        enabled = bool(settings.boss_tool_billing.overlay_heal_enabled)
        policy_result = await operation.owner.complete_phase(branch='heal.policy',ordinal=operation.ordinal,
            intent={'invocation_id':original['invocation_id']},
            result={'enabled':enabled,'credit_cost':proxy._heal_price()})
    else:
        policy_result = policy['result']
        enabled = policy_result['enabled']
    if not enabled:
        return original
    proxy._push_progress(progress,{'type':'progress','text':'检测到页面异常（疑似弹层遮挡），正在尝试智能识别关闭…'})
    inspect = await poll_operation(BossOverlayInspectTool(),LocalOperationScope(operation.owner,'heal.inspect',operation.ordinal),{},
        tenant_id=tenant_id,user_id=user_id,session_id=session_id,progress_queue=progress,
        expected_device_id=original_device_id)
    data = (inspect.get('data') or {}) if inspect.get('success') else {}
    candidates, icons = data.get('candidates') or [],data.get('icon_candidates') or []
    if not candidates and not icons:
        return proxy._with_heal_info(original,dismissed_text=None,llm_used=False)
    text = overlay_heal_service.pick_heuristic(candidates,icons)
    used_llm = not bool(text)
    if used_llm:
        digest = hashlib.sha256(json.dumps([candidates,icons],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        async def model_call(index, invoke):
            return await observed_model(operation.owner,'heal.choice',operation.ordinal*2+index,
                intent={'invocation_id':inspect['invocation_id'],'candidates_digest':digest},invoke=invoke)
        text = await overlay_heal_service.pick_dismiss_text_with_llm(tenant_id,user_id,candidates,icons,
            model_call=model_call)
    if not text:
        return proxy._with_heal_info(original,dismissed_text=None,llm_used=used_llm)
    dismiss = await poll_operation(BossOverlayDismissTool(),LocalOperationScope(operation.owner,'heal.dismiss',operation.ordinal),
        {'text':text},tenant_id=tenant_id,user_id=user_id,session_id=session_id,progress_queue=progress,
        expected_device_id=original_device_id)
    if not dismiss.get('success'):
        return proxy._with_heal_info(original,dismissed_text=text,llm_used=used_llm,dismissed=False)
    retry = await poll_operation(proxy,LocalOperationScope(operation.owner,'heal.retry',operation.ordinal),arguments,
        tenant_id=tenant_id,user_id=user_id,session_id=session_id,progress_queue=progress,
        expected_device_id=original_device_id)
    healed = bool(retry.get('success'))
    if healed:
        previous = await operation.owner.saved_domain(branch='heal.fee',ordinal=operation.ordinal)
        if previous is None:
            saved = await operation.owner.saved_phase(branch='heal.retry',ordinal=operation.ordinal)
            intent = {'billing_tool_name':OVERLAY_HEAL_TOOL_NAME,'credit_cost':policy_result['credit_cost'],
                'invocation_id':retry['invocation_id'],'device_id':saved['request']['device_id']}
        else:
            intent = previous['request']
        billed = await operation.owner.commit_domain(branch='heal.fee',ordinal=operation.ordinal,
            intent=intent,writer=write_domain_fee)
        invalidate_domain_fee_cache(tenant_id,billed)
    return proxy._with_heal_info(retry,dismissed_text=text,llm_used=used_llm,dismissed=True,healed=healed)
