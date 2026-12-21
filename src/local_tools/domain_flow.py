"""Finite registered Local domain composition; no Engine or Runner imports.

Device invocation continuation and domain postprocessing share one operation
owner. Cloud read branches reuse their original DTO and trusted tenant scope.
"""

from .durable_flow import LocalContinuationRequired


def domain_classes():
    from .proxy_tool import (BossResumeDetailTool, BossResumeBatchTool, BossResumeNextTool,
        BossJobsListTool, BossSendToTool, BossSendCurrentTool, BossInterviewNotifyTool,
        BossInboundScanTool, BossInboundReadTool)
    return (BossResumeDetailTool, BossResumeBatchTool, BossResumeNextTool, BossJobsListTool,
        BossSendToTool, BossSendCurrentTool, BossInterviewNotifyTool,
        BossInboundScanTool, BossInboundReadTool)


def supports_owned_device_class(cls):
    from .proxy_tool import LocalToolProxyTool, BossJobsListTool, BossInterviewNotifyTool
    return (cls.execute is LocalToolProxyTool.execute
        or cls in domain_classes() and cls not in (BossJobsListTool,BossInterviewNotifyTool))


def supports_owned_tool(tool):
    from .durable_flow import supports_original_invocation
    return supports_original_invocation(tool) or type(tool) in domain_classes()


def cloud_read_branch(cls, arguments):
    from .proxy_tool import BossJobsListTool, BossSendToTool, BossSendCurrentTool
    if cls is BossJobsListTool:
        return 'cloud.jobs'
    if cls in (BossSendToTool, BossSendCurrentTool) and str(arguments.get('script_title') or '').strip():
        return 'cloud.script'
    return None


async def recover_owned_tool(proxy, operation, progress_queue, *, arguments):
    from src.tools.context import current_tool_execution_context
    from src.tools.executor import normalize_provided_parameters
    from .durable_flow import supports_original_invocation, recover_original
    if supports_original_invocation(proxy):
        return await recover_original(proxy, operation, progress_queue, arguments=arguments)
    if type(proxy) not in domain_classes():
        raise LocalContinuationRequired('LOCAL_DOMAIN_CONTINUATION_REQUIRED')
    context = current_tool_execution_context()
    kwargs = {**normalize_provided_parameters(proxy, arguments),
        '_trusted_tenant_id': context.tenant_id, '_trusted_user_id': context.user_id,
        '_session_id': context.session_id, '_progress_queue': progress_queue}
    return await execute_domain(proxy, operation, kwargs)


async def execute_domain(proxy, operation, kwargs):
    from .cloud_flow import read_original, send_message
    from .proxy_tool import (BossResumeDetailTool, BossResumeBatchTool, BossResumeNextTool,
        BossSendToTool, BossSendCurrentTool, BossInterviewNotifyTool,
        BossInboundScanTool, BossInboundReadTool)
    if type(proxy) is BossInterviewNotifyTool:
        return await notify_result(proxy,operation,kwargs)
    arguments = {key: value for key, value in kwargs.items() if not key.startswith('_')}
    if type(proxy) is BossSendToTool and any(k in arguments for k in ('exchange','followup_resume_id','followup')):
        from .overlay_flow import run_base
        return await run_base(proxy, operation, kwargs)
    branch = cloud_read_branch(type(proxy), arguments)
    if branch:
        return await read_original(operation.owner, branch=branch, intent=arguments,
            invoke=lambda: proxy._execute_legacy(**kwargs))
    if type(proxy) in (BossSendToTool, BossSendCurrentTool):
        if not str(kwargs.get('message') or '').strip():
            return {'success': False, 'code': 'INVALID_ARGS',
                'message': '缺少 message（最终消息全文）；或改用 script_title 话术模式'}
        return await send_message(proxy, operation, kwargs, write_back=type(proxy) is BossSendToTool)
    if type(proxy) in (BossInboundScanTool, BossInboundReadTool):
        # 牛人主动：durable 阶段参数恰为 CLI 参数，且每次可由模型入参确定性重新导出
        # （job_id → 本租户职位名；limit 不进阶段，scan 后处理时从模型入参取）
        phase_kwargs, failure = await proxy.derive_phase_arguments(kwargs)
        if failure:
            return failure
        if type(proxy) is BossInboundScanTool:
            return await inbound_scan_result(proxy, operation, kwargs, phase_kwargs)
        return await inbound_read_result(proxy, operation, phase_kwargs)
    if type(proxy) not in (BossResumeDetailTool, BossResumeBatchTool, BossResumeNextTool):
        raise LocalContinuationRequired('LOCAL_DOMAIN_CONTINUATION_REQUIRED')
    return await resume_result(proxy, operation, kwargs, batch=type(proxy) in (BossResumeBatchTool, BossResumeNextTool))


async def inbound_scan_result(proxy, operation, model_kwargs, phase_kwargs):
    """durable：run_base（阶段参数=CLI 参数）后共用 legacy 同一结果处理
    （过滤已处理 + 按 limit 截取，boss_target 不进模型上下文）。"""
    from .overlay_flow import run_base
    from .proxy_tool import finalize_inbound_scan
    original = await run_base(proxy, operation, phase_kwargs)
    return await finalize_inbound_scan(model_kwargs, original)


async def inbound_read_result(proxy, operation, phase_kwargs):
    """durable：skipped → INBOUND_SKIPPED；带简历图时走 process_item（source='boss_inbound'，
    身份四元组核验与 boss_followup 处理记录在扣费前/入库同事务内完成）。"""
    from .overlay_flow import run_base
    from .proxy_tool import inbound_skipped_result
    from .resume_flow import process_item
    from .boss_visual_recovery import public_recovery_metadata
    from src.tools.context import current_tool_execution_context
    original = await run_base(proxy, operation, phase_kwargs)
    if not original.get('success'):
        return {**original, 'data': public_recovery_metadata(original) or None}
    payload = original.get('data')
    if isinstance(payload, dict) and payload.get('skipped'):
        return inbound_skipped_result(original, payload['skipped'])
    context = current_tool_execution_context()
    ref = await operation.owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
    metadata = public_recovery_metadata(original)
    outcome = await process_item(operation.owner, tenant_id=context.tenant_id,
        execution_id=context.agent_execution_id, tool_call_id=context.tool_call_id,
        invocation_id=original['invocation_id'], device_id=ref['request']['device_id'],
        item_ordinal=0, payload=payload if isinstance(payload, dict) else {}, source='boss_inbound',
        user_id=context.user_id)
    if not outcome['success']:
        return {**original, **outcome, 'data': metadata or None}
    summary = outcome['data']
    if summary.get('already_stored'):
        # 查重命中（评审修复问题 3）：返回既有简历摘要，未重复识别和计费
        message = f"该牛人简历已在简历库（此前已处理），未重复识别和计费：{summary['candidate_name']}"
    else:
        message = f"简历已存入简历库：{summary['candidate_name']}"
    if summary.get('job_name'):
        message += f" · {summary['job_name']}"
    message += f" · {summary['image_count']} 张截图"
    if summary.get('warning'):
        message += '；' + summary['warning']
    return {**original, 'data': {**metadata, **summary}, 'message': message}


async def resume_result(proxy, operation, kwargs, *, batch):
    from .overlay_flow import run_base
    from .resume_flow import process_item
    from .ranked_greeting import check_ranked_page, finish_batch
    from .boss_visual_recovery import public_recovery_metadata
    from src.tools.context import current_tool_execution_context
    from .resume_continuation import (prepare_next, batch_metadata, duplicate_failure,
        filter_terminal_result, filter_stop_message)
    if proxy.name == 'boss_resume_next':
        kwargs, failure = await prepare_next(kwargs, operation)
        if failure:
            return failure
    original = await run_base(proxy, operation, kwargs)
    if not original.get('success'):
        return {**original, 'data': original.get('data') if original.get('code') == 'STALE_CONTINUATION' else public_recovery_metadata(original) or None}
    ref = await operation.owner.saved_phase(branch=operation.branch, ordinal=operation.ordinal)
    context = current_tool_execution_context()
    data = original.get('data') or {}
    metadata = batch_metadata(original, kwargs) if batch else public_recovery_metadata(original)
    payloads = data.get('resumes') if batch and isinstance(data, dict) else [data]
    if batch:
        if failure := await check_ranked_page(kwargs, data):
            return {**original, **failure}
        terminal = filter_terminal_result(original, metadata)
        if terminal is not None:
            return await finish_batch(kwargs, original, terminal)
    if batch and payloads == [] and data.get('stop_reason') in ('no_progress', 'search_limit', 'viewport_complete') and not data.get('failures'):
        return {**original, 'data': {**metadata, 'resumes': [], 'failures': []},
            'message': '当前列表未找到更多未处理候选人；已停止，请检查列表或调整条件'}
    if not isinstance(payloads, list) or not payloads:
        failures = [{'name': f.get('name'), 'error': str(f.get('error') or '')[:120]}
            for f in (data.get('failures') or []) if isinstance(f, dict)][:5]
        return {**original, 'success': False, 'code': 'RESUME_PAYLOAD_INVALID',
            'message': 'CLI 批量结果缺少 resumes 数组或为空（未读取到任何简历）',
            'data': {**metadata, 'failures': failures}}
    failures = [dict(f) for f in (data.get('failures') or []) if isinstance(f, dict)] if batch else []
    summaries = []
    ordinals = []
    excluded = set(kwargs.get('exclude_names') or [])
    seen = set()
    for ordinal, payload in enumerate(payloads):
        duplicate = duplicate_failure(payload, excluded, seen, kwargs.get('expected_job_name'), kwargs) if batch else None
        if duplicate:
            failures.append(duplicate)
            continue
        proxy._push_progress(kwargs.get('_progress_queue'), {'type': 'progress',
            'invocation_id': original['invocation_id'],
            'text': f'本地读取已完成，正在云端识别、评分并入库：第 {ordinal + 1}/{len(payloads)} 份；整轮任务尚未完成'})
        outcome = await process_item(operation.owner, tenant_id=context.tenant_id,
            execution_id=context.agent_execution_id, tool_call_id=context.tool_call_id,
            invocation_id=original['invocation_id'], device_id=ref['request']['device_id'],
            item_ordinal=ordinal, payload=payload)
        if not outcome['success']:
            if not batch:
                return {**original, **outcome, 'data': metadata or None}
            failures.append({'name': payload.get('candidate_name') if isinstance(payload, dict) else None,
                'error': outcome['message']})
            continue
        summary = outcome['data']
        summaries.append(summary)
        ordinals.append(ordinal)
        if batch:
            proxy._push_progress(kwargs.get('_progress_queue'), {'type': 'progress',
                'invocation_id': original['invocation_id'],
                'text': f"✅ 第 {ordinal + 1}/{len(payloads)} 份已入库：{summary['candidate_name']}"})
    if not summaries:
        return {**original, 'success': False, 'code': 'RESUME_STORE_FAILED', 'data': {**metadata, 'resumes': [], 'failures': failures},
            'message': f'本批读取 {len(payloads)} 份简历，0 份入库，已跳过 {len(failures)} 份'}
    if batch:
        message = f"已存入简历库 {len(summaries)} 份：" + '、'.join(s['candidate_name'] or '?' for s in summaries)
        if stop_note := filter_stop_message(data.get('stop_reason')):
            message += f"；{stop_note}"
        if failures:
            message += f"；已跳过 {len(failures)} 份"
        return await finish_batch(kwargs, original, {**original,
            'data': {**metadata, 'resumes': summaries, 'failures': failures}, 'message': message}, ordinals=ordinals)
    summary = summaries[0]
    message = f"简历已存入简历库：{summary['candidate_name']}"
    if summary.get('job_name'):
        message += f" · {summary['job_name']}"
    message += f" · {summary['image_count']} 张截图"
    if summary.get('warning'):
        message += '；' + summary['warning']
    return {**original, 'data': {**metadata, **summary}, 'message': message}


async def notify_result(proxy,operation,kwargs):
    import asyncio
    from pydantic import BaseModel
    from .notify_flow import push_notify
    from .recruiting_writers import write_notify_log
    tenant_id = kwargs.get('_trusted_tenant_id')
    if not tenant_id:
        return {'success':False,'code':'NO_IDENTITY','message':'无法确定用户身份，请重新登录后再试'}
    candidates = [value.model_dump(exclude_none=True) if isinstance(value,BaseModel) else value
        for value in kwargs.get('candidates') or []]
    binding = await operation.owner.saved_domain(branch='notify.binding',ordinal=0)
    resume_id = None
    if binding is None and len(candidates)==1:
        from .proxy_tool import _find_resume_id_by_name
        # 留痕关联与 legacy 路径同口径：普通账号只在本人可见简历内定位（管理员全租户）
        from src.services.recruiting_resume_service import resolve_owner_user_id
        name = str((candidates[0] or {}).get('name') or '').strip()
        if name:
            try:
                resume_id = await asyncio.to_thread(_find_resume_id_by_name,tenant_id,name,
                    resolve_owner_user_id(kwargs.get('_trusted_user_id')))
            except Exception as error:
                if (getattr(error,'authoritative_storage_failure',False)
                        or getattr(error,'tool_continuation_required',False)):
                    raise
    result = await push_notify(operation.owner,tenant_id=tenant_id,kind=kwargs.get('kind'),
        job_name=kwargs.get('job_name') or '',candidates=candidates,note=kwargs.get('note'),
        resume_id=resume_id,log_writer=write_notify_log)
    pushed = bool(result.get('pushed'))
    if pushed:
        message = '事前知会已发送至企微群' if kwargs.get('kind')=='pre' else '面试邀约通报已发送至企微群'
    elif result.get('reason')=='未启用':
        message = '企微通知未启用（可在通知设置开启），本次未发送群通知'
    else:
        message = '通知发送失败（不影响邀约，可继续）：'+(result.get('error') or result.get('reason') or '未知原因')
    return {'success':True,'code':None,'message':message,
        'data':{'pushed':pushed,'log_id':result.get('log_id')}}
