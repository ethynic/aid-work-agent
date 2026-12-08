"""Explicit Host observation, separate from restoring an unknown business action."""

from uuid import uuid4
from datetime import datetime, timedelta
from .contracts import RunnerError
from .ownership import lock_runner
from .persistence_limits import capped_checkpoint_dumps
from .repository import decoded

CAPABILITY = 'runtime_recovery_observe_v2'
STOP_CAPABILITY = 'runtime_recovery_stop_v1'


def stop_continue_admission(cursor, row, ids, *, capability, fence, online):
    """R8 契约「停止与接续」：stop_and_continue 投影与 verify_local 受理共用判断。

    只读：单一受支持 provider 且单设备、设备 active 且具备所需能力；`online=True` 时设备
    必须当前在线（离线不投影也不受理——命令排队只会静默等待并在期限后过期）、
    `fence=True` 时停止栅栏排除本 scope 原调用（本任务自己的原调用——含待协作
    取消的运行中行——不属于「另一任务占用」）。
    通过返回 (originals, device, provider, device_id)；不可受理抛 RunnerError，
    投影侧统一捕获为不可投影。
    """
    from src.local_tools import repository as local
    from src.local_tools.product_policy import product_policy
    cursor.execute('SELECT * FROM local_tool_invocations WHERE tenant_id=%s AND id=ANY(%s::uuid[])',
        (row['tenant_id'], sorted(ids)))
    originals = [dict(item) for item in cursor.fetchall()]
    devices = {str(item['device_id']) for item in originals}
    if len(originals) != len(ids) or len(devices) != 1:
        raise RunnerError('LOCAL_VERIFICATION_DEVICE_SCOPE_REQUIRED', 409)
    device_id = devices.pop()
    cursor.execute('SELECT * FROM local_tool_devices WHERE id=%s AND tenant_id=%s AND user_id=%s AND status=\'active\' FOR SHARE',
        (device_id, row['tenant_id'], row['user_id']))
    device = cursor.fetchone()
    providers = {(item.get('provider_key') or 'boss-recruiting') for item in originals}
    if len(providers) != 1:
        raise RunnerError('LOCAL_VERIFICATION_PROVIDER_UNSUPPORTED', 409)
    provider = next(iter(providers))
    policy = product_policy(provider)
    if provider != 'boss-recruiting' and not policy.get('resource_observation'):
        raise RunnerError('LOCAL_VERIFICATION_PROVIDER_UNSUPPORTED', 409)
    capabilities = ((device or {}).get('capabilities_json') or {}).get('capabilities') or []
    if (required := policy.get('resource_observation_capability')) and required not in capabilities:
        raise RunnerError('LOCAL_VERIFICATION_RUNTIME_UPGRADE_REQUIRED', 409)
    if not device or capability not in capabilities:
        raise RunnerError('LOCAL_VERIFICATION_RUNTIME_UPGRADE_REQUIRED', 409)
    if online:
        # 与 device_policy.ONLINE_THRESHOLD_SECONDS 同一口径；SQL 内与时钟比较。
        cursor.execute("""SELECT EXISTS (SELECT 1 FROM local_tool_devices WHERE id=%s AND tenant_id=%s
              AND last_seen_at IS NOT NULL
              AND last_seen_at > clock_timestamp() - INTERVAL '30 seconds') AS online""",
            (device_id, row['tenant_id']))
        if not cursor.fetchone()['online']:
            raise RunnerError('LOCAL_VERIFICATION_DEVICE_OFFLINE', 409)
    if fence:
        # 本 scope 原调用是受管停止的目标：排除后其他任务的真实占用仍栅栏。
        try:
            local.assert_device_stop_available(cursor, row['tenant_id'], device_id, exclude_ids=sorted(set(ids)))
        except local.DeviceOperationUnresolved as error:
            raise RunnerError('LOCAL_RECOVERY_BUSY', 409) from error
    return originals, device, provider, device_id


def _continue_settled_scope(connection, cursor, row, checkpoint, request_id, scope, automatic_key=None):
    """R9 修复2（契约「停止与接续」）：点击时 scope 原调用已全部完成判定成立
    （可信回执先到）——停止无需派发（与 R8 superseded 同一语义：可信终态回执本身
    证明执行已停稳），直接执行与停稳回执同一事务语义的接续编排。

    返回刷新后的行；scope 设备无法唯一确定时返回 None，调用方沿既有幂等刷新返回。
    """
    from .public_view import with_local_operation_facts
    cursor.execute('SELECT DISTINCT device_id::text AS device_id FROM local_tool_invocations '
        'WHERE tenant_id=%s AND id=ANY(%s::uuid[])', (row['tenant_id'], scope))
    devices = [item['device_id'] for item in cursor.fetchall()]
    if len(devices) != 1:
        return None
    binding = {'runner_id': row['runner_id'], 'version': 3, 'scope_id': str(uuid4()),
        'request_id': request_id, 'original_invocation_ids': scope, 'device_id': devices[0],
        'continue_after_stop': True}
    if automatic_key is not None:
        binding['automatic_key'] = automatic_key
    checkpoint['local_verification'] = {**binding, 'invocation_id': None, 'state': 'succeeded',
        'resource_stopped': True, 'page_observed': False, 'stop_error_code': None,
        'page_summary': None, 'target_relation': None, 'error_code': None}
    checkpoint['verified_local_invocations'] = sorted(
        set(checkpoint.get('verified_local_invocations') or []) | set(scope))
    cursor.execute('UPDATE agent_runners SET checkpoint=%s::jsonb,view_revision=view_revision+1,'
        'updated_at=clock_timestamp() WHERE runner_id=%s RETURNING *',
        (capped_checkpoint_dumps(checkpoint), row['runner_id']))
    result = decoded(cursor.fetchone())
    from .event_repository import EventRepository
    result = EventRepository.notify_in_tx(cursor, row, after=result)
    # 与停稳回执同一事务语义：编排失败只跳过，不影响 verified 合并与占用解除。
    cursor.execute('SAVEPOINT continue_after_stop')
    try:
        from .stop_continue import dispatch_continue_resume_in_tx
        dispatch_continue_resume_in_tx(cursor, result, checkpoint)
        cursor.execute('RELEASE SAVEPOINT continue_after_stop')
    except Exception as error:  # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT continue_after_stop')
        from loguru import logger
        logger.opt(exception=True).warning(
            'AgentRunner continue-after-stop orchestration skipped: {!r}', error)
    connection.commit()
    return with_local_operation_facts(cursor, result)


def verify_local(repository, principal, runner_id, request_id, *, stop_resources=False,
                 continue_after_stop=False, automatic_key=None):
    from src.local_tools import repository as local
    from .local_recovery import _cancel_facts
    if continue_after_stop and not stop_resources:
        # 组合校验：自动接续只与受管停止（v3）组合；纯观察无停稳事实可接续。
        raise RunnerError('LOCAL_VERIFICATION_CONTINUE_REQUIRES_STOP', 422)
    with repository.connection_factory() as connection:
        cursor = connection.cursor()
        row = lock_runner(cursor, runner_id)
        repository.assert_owner(principal, row)
        checkpoint = row.get('checkpoint') or {}
        automatic_deadline = None
        if automatic_key is not None:
            from .auto_local_recovery import CHECKPOINT_KEY
            marker = (checkpoint.get(CHECKPOINT_KEY) or {}).get(automatic_key) or {}
            if (marker.get('status') not in {'waiting', 'observing'} or not marker.get('deadline')
                    or row.get('resume_control_id') or row.get('pause_requested')):
                raise RunnerError('LOCAL_VERIFICATION_NOT_READY', 409)
            automatic_deadline = datetime.fromisoformat(marker['deadline'])
            cursor.execute('SELECT clock_timestamp() AS now')
            if cursor.fetchone()['now'] >= automatic_deadline:
                raise RunnerError('LOCAL_RECOVERY_DEADLINE', 409)
        # 设备核对入口对 scheduled 开放（设计 §5.3：非提问类等待保留既有
        # 生命周期，任务属主可处理设备确认/人工辅助），归属检查不变
        if row['session_kind'] != 'web' or row['source'] not in ('chat', 'scheduled'):
            raise RunnerError('LOCAL_VERIFICATION_FORBIDDEN', 403)
        if continue_after_stop and row['source'] != 'chat':
            # 操作矩阵（设计 §5.2）：scheduled 的 resume 仅限调度服务驱动，
            # 用户侧自动接续改变该语义，不受理（公开动作也不投影）。
            raise RunnerError('LOCAL_VERIFICATION_CONTINUE_FORBIDDEN', 409)
        if continue_after_stop and (checkpoint.get('detached_local_wait') or row['cancel_requested']):
            # 已结束云端等待或已请求取消的行沿 cancel-only 终态收敛，无接续编排。
            raise RunnerError('LOCAL_VERIFICATION_CONTINUE_NOT_APPLICABLE', 409)
        if (row.get('worker_id') is not None or row.get('lease_until') is not None
                or checkpoint.get('detached_local_wait') and row['status'] not in {'completed', 'cancelled', 'failed'}):
            raise RunnerError('LOCAL_VERIFICATION_NOT_READY', 409)
        from .public_view import local_recovery_applicable, with_local_operation_facts
        if not checkpoint.get('detached_local_wait') and not local_recovery_applicable(row):
            raise RunnerError('LOCAL_VERIFICATION_NOT_APPLICABLE', 409)
        local.lock_operation_admission(cursor, row['tenant_id'])
        cursor.execute('SELECT id,business_ref FROM local_tool_invocations WHERE tenant_id=%s AND business_kind=%s AND dedupe_key=%s',
            (row['tenant_id'], 'agent_runner_recovery', runner_id + ':' + request_id))
        accepted = cursor.fetchone()
        if accepted:
            binding = accepted.get('business_ref') or {}
            if (binding.get('version') == 3) != stop_resources or bool(binding.get('continue_after_stop')) != continue_after_stop:
                raise RunnerError('LOCAL_VERIFICATION_REQUEST_MISMATCH', 409)
            return with_local_operation_facts(cursor, row)  # Observe current facts, never replace scope.
        previous = checkpoint.get('local_verification') or {}
        if previous.get('request_id') == request_id:
            return with_local_operation_facts(cursor, row)
        facts = _cancel_facts(cursor, row, request=False)
        if any(fact.get('kind') == 'local' and not fact['completion_known']
                and fact.get('state') not in local.TERMINAL_STATES for fact in facts):
            if not continue_after_stop:
                raise RunnerError('LOCAL_VERIFICATION_ORIGINAL_ACTIVE', 409)
            # 原调用仍在运行：先协作取消（queued 即终态，claimed/running 置
            # cancel_requested 由设备观察取消；残余进程由受管停止兜底）。
            _cancel_facts(cursor, row, request=True)
            facts = _cancel_facts(cursor, row, request=False)
        ids = sorted(str(fact['id']) for fact in facts if fact.get('kind') == 'local'
            and fact.get('holdable') and not fact['completion_known']
            and str(fact['id']) not in checkpoint.get('verified_local_invocations', []))
        pending_live = False
        if previous.get('state') in {'queued', 'claimed', 'running'}:
            cursor.execute('SELECT state,deadline_at,deadline_at>clock_timestamp() AS unexpired FROM local_tool_invocations WHERE id=%s AND tenant_id=%s',
                (previous['invocation_id'], row['tenant_id']))
            pending = cursor.fetchone()
            pending_live = bool(pending and pending['state'] not in local.TERMINAL_STATES and pending['unexpired'])
        if not ids:
            # R9 修复2：点击时可信回执已覆盖整个 scope（全部 completion-known）→
            # 停止无需派发，与停稳回执走同一幂等接续编排（零输入与有输入同路径）；
            # 在途核验仍交给既有领取前复判，不重复编排。
            if continue_after_stop and not pending_live:
                scope = sorted(str(fact['id']) for fact in facts
                    if fact.get('kind') == 'local' and fact.get('holdable'))
                if scope:
                    settled = _continue_settled_scope(connection, cursor, row, checkpoint,
                        request_id, scope, automatic_key=automatic_key)
                    if settled is not None:
                        return settled
            # A late receipt may settle the hold after the page rendered its button.
            # Treat that race as an idempotent refresh, not an error or new action.
            return with_local_operation_facts(cursor, row)
        if pending_live:
            raise RunnerError('LOCAL_VERIFICATION_PENDING', 409)
        # R8：受理判断与网页投影共用 stop_continue_admission（单 scope、能力、
        # 在线、停止栅栏排除本 scope）；纯观察（v2）不栅栏也不要求在线。
        originals, device, provider, device_id = stop_continue_admission(cursor, row, ids,
            capability=STOP_CAPABILITY if stop_resources else CAPABILITY,
            fence=stop_resources, online=stop_resources and continue_after_stop)
        targets = set()
        target_unavailable = False
        for item in originals:
            receipt = item.get('result_json') or {}
            for value in (item.get('arguments_json') or {}, receipt.get('data') or {},
                    (receipt.get('_late_result') or {}).get('data') or {}):
                target = value.get('_boss_target_ref') or value.get('browser_target_ref')
                if target is not None:
                    from src.local_tools.recovery_observation import valid_uuid
                    if not valid_uuid(target):
                        if stop_resources:
                            target_unavailable = True
                            continue
                        raise RunnerError('LOCAL_VERIFICATION_TARGET_SCOPE_REQUIRED', 409)
                    targets.add(target)
        if len(targets) > 1:
            if stop_resources:
                target_unavailable = True
            else:
                raise RunnerError('LOCAL_VERIFICATION_TARGET_SCOPE_REQUIRED', 409)
        scope_id = previous.get('scope_id') if previous.get('original_invocation_ids') == ids and previous.get('device_id') == device_id and previous.get('version') == (3 if stop_resources else 2) else str(uuid4())
        version = 3 if stop_resources else 2
        arguments = {'version': version, 'scope_id': scope_id, 'device_id': device_id, 'original_invocation_ids': ids,
            'browser_target_ref': None if target_unavailable else next(iter(targets), None)}
        if provider != 'boss-recruiting':
            arguments['provider_key'] = provider
        if stop_resources:
            arguments['stop_resources'] = True
            if target_unavailable:
                arguments['page_target_unavailable'] = True
        # Expectations are derived from the original accepted operation only.
        # No arbitrary page script or automatic replay is accepted from the UI.
        if len(originals) == 1:
            original = originals[0]
            expected = None
            if original['tool_name'] == 'boss_goto':
                target = (original.get('arguments_json') or {}).get('target')
                if target in {'recommend', 'chat'}:
                    expected = {'kind': 'navigation', 'target': target}
            elif original['tool_name'] == 'boss_clear_filter':
                expected = {'kind': 'clear_filter'}
            elif original['tool_name'] == 'boss_filter':
                expected = {'kind': 'filter'}
                receipt = local.observed_invocation(original).get('result_json') or {}
                count = (receipt.get('data') or {}).get('filter_count')
                if type(count) is int and count >= 0:
                    expected['count'] = count
            if expected:
                arguments['expectation'] = expected
        binding = {'runner_id': runner_id, 'version': version, 'scope_id': scope_id, 'request_id': request_id,
            'original_invocation_ids': ids, 'device_id': device_id}
        if continue_after_stop:
            binding['continue_after_stop'] = True
        if automatic_key is not None:
            binding['automatic_key'] = automatic_key
        cursor.execute('SELECT clock_timestamp() AS database_now')
        deadline = cursor.fetchone()['database_now'] + timedelta(minutes=5)
        if automatic_deadline is not None:
            deadline = min(deadline, automatic_deadline)
        invocation_id = local.create_invocation_in_tx(cursor, row['tenant_id'], row['user_id'],
            device_id, 'runtime_recovery_observe', arguments, row['session_id'],
            provider_key='runtime-recovery', business_kind='agent_runner_recovery',
            business_ref=binding, dedupe_key=runner_id + ':' + request_id,
            deadline_at=deadline, verify_binding=True)
        checkpoint['local_verification'] = {**binding, 'invocation_id': invocation_id, 'state': 'queued', 'deadline_at': deadline.isoformat()}
        cursor.execute('UPDATE agent_runners SET checkpoint=%s::jsonb,view_revision=view_revision+1,updated_at=clock_timestamp() WHERE runner_id=%s RETURNING *',
            (capped_checkpoint_dumps(checkpoint), runner_id))
        result = decoded(cursor.fetchone())
        from .event_repository import EventRepository
        result = EventRepository.notify_in_tx(cursor, row, after=result)
        connection.commit()
        return with_local_operation_facts(cursor, result)
