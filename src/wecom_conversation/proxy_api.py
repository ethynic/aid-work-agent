"""企微代理任务配置 API（代理任务契约 §2/§3/§4，`/api/wecom-proxy-tasks` 前缀）。

沿 `/api/wecom-conversations` 的认证与错误处理风格：只接受当前认证用户并核对
租户归属；服务端受信 local-tool invocation 沿 D1 页面目录先例
（`_directory_device`/`_directory_call`），配置检查与水位读取不进模型工具集。
监控循环属 P5、回答 Runner 属 P6，本模块不做。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request

from src.session_tasks.api import (_current_user_and_tenant, _err, _from_service_error, _ok,
                                   _read_scope)
from src.session_tasks.constants import SessionTaskError

from . import account_alerts, proxy_tasks, service
from .api import _annotate_owner_names
from .operations import (APPLY_SETUP, INSPECT_SETUP, READ_MANY, UPGRADE_MESSAGE, DeviceCall,
                         device_operation_in_tx, enqueue_in_tx, invocation_role, parallel_monitor_in_tx,
                         ready_error)

router = APIRouter(prefix="/api/wecom-proxy-tasks", tags=["wecom-proxy-tasks"])

# 本地执行失败码中代表"客户端缺少该工具能力"的子集（沿目录先例映射为需升级）
_CLIENT_UPGRADE_CODES = ('TOOL_NOT_SUPPORTED', 'TOOL_NOT_ALLOWED', 'LOCAL_DEVICE_UNSUPPORTED')

# 受信读取排空页数上限（基线读取与 P5 监控读同上限；超限明确报错不静默截断）
READ_MAX_PAGES = 20
MONITOR_PAGE_SIZE = 50
MONITOR_MAX_IN_FLIGHT = 4


def _service_error(exc: service.ConversationServiceError):
    return _err(exc.status, str(exc), exc.code)


async def _current_user_context(request: Request):
    """当前认证用户与租户（含用户信息，供智能体权限核对）。"""
    from src.session_tasks.api import _get_current_user_sync

    user = await asyncio.to_thread(_get_current_user_sync, request)
    tenant_id = getattr(request.state, 'tenant_id', None)
    if not tenant_id:
        raise SessionTaskError('缺少租户上下文', 'VALIDATION_FAILED', 400)
    user_id = user.get('user_id') or user.get('id')
    if not user_id:
        raise SessionTaskError('无法识别当前用户', 'UNAUTHORIZED', 401)
    return tenant_id, str(user_id), user


async def _agent_allowed(user, agent_id):
    from src.saas.permissions.checker import check_agent_access
    return await asyncio.to_thread(check_agent_access, agent_id, user)


async def _config_device(tenant_id, user_id):
    device, error = await _doctor_tool()._find_ready_device(tenant_id, user_id)
    if device is None:
        return None, _err(409, error or '当前选定设备不可用',
                          'PROXY_CLIENT_UPGRADE' if error == UPGRADE_MESSAGE else 'DEVICE_UNAVAILABLE')
    if await asyncio.to_thread(ready_error, device, (APPLY_SETUP,)):
        return None, _err(409, UPGRADE_MESSAGE, 'PROXY_CLIENT_UPGRADE')
    return device, None


def _doctor_tool():
    return DeviceCall(INSPECT_SETUP)


def _calibrate_tool():
    return DeviceCall(APPLY_SETUP)


async def _config_call(tool, tenant_id, user_id, device):
    """受信配置 invocation（doctor/calibrate 无参固定执行）。"""
    result = await tool._dispatch_and_wait(tenant_id, user_id, None, device, {}, None)
    if not result.get('success'):
        code = result.get('code') or 'CONFIG_CHECK_FAILED'
        if code in _CLIENT_UPGRADE_CODES:
            return None, _err(409, '客户端需升级：当前设备缺少配置检查能力，'
                              '请安装最新版 Runtime 和 CLI', 'PROXY_CLIENT_UPGRADE')
        return None, _err(409, result.get('message') or '本机配置检查执行失败', code)
    data = result.get('data')
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        return None, _err(409, '配置检查结果结构无效，请升级客户端后再试', 'PROXY_CLIENT_UPGRADE')
    localdb = data.get('localdb') or {}
    mode = localdb.get('mode_decision') if isinstance(localdb, dict) else None
    if (tool.role == INSPECT_SETUP and data.get('success') is True
            and isinstance(data.get('self_user_id'), str) and data['self_user_id']
            and isinstance(mode, dict) and mode.get('mode') == 'db' and localdb.get('localdb_ready') is True):
        from .proxy_monitor import clear_retry_backoff

        await asyncio.to_thread(clear_retry_backoff,
                                (tenant_id, user_id, str(device['id']), data['self_user_id']))
    return data, None


async def _task_device(tenant_id, user_id, device_id, required_operations):
    """任务固定设备闸门：active＋在线＋provider 覆盖＋能力串（不要求选定该设备）。"""
    from src.local_tools import repository

    devices = await asyncio.to_thread(repository.list_devices, tenant_id, user_id)
    device = next((item for item in devices if str(item['id']) == str(device_id)), None)
    if device is None:
        return None, _err(409, '任务固定的设备已不存在或已解绑，请检查设备', 'DEVICE_UNAVAILABLE')
    problem = await asyncio.to_thread(ready_error, device, required_operations, require_selected=False)
    if problem == 'offline':
        return None, _err(409, '任务固定的设备当前离线，请保持本机 Runtime 在线后再试',
                          'DEVICE_OFFLINE')
    if problem == 'unsupported':
        return device, _err(409, '任务固定的设备缺少所需能力，请安装最新版 Runtime 和 CLI',
                          'PROXY_CAPABILITY_MISSING')
    if problem:
        # require_selected=False 下仅剩设备非 active（解绑/撤销）：及时明确拒绝，
        # 不让受信 invocation 派发到不可领取的设备后空等到超时
        return None, _err(409, '任务固定的设备已解绑或被撤销，请检查设备绑定状态',
                          'DEVICE_UNAVAILABLE')
    return device, None


def _monitor_read_arguments(arguments, operation):
    sessions = arguments['sessions']
    properties = operation.definition['inputSchema'].get('properties') or {}
    if (len(sessions) == 1 and sessions[0].startswith('ws1.') and arguments.get('cursor', '').startswith('wb1.')
            and properties.get('include_recent_context', {}).get('type') == 'boolean'):
        return {**arguments, 'include_recent_context': True}
    return arguments


def _enqueue_monitor_read(tenant_id, user_id, device_id, account, arguments, *, include_recent_context=False):
    from uuid import uuid4

    from src.db.database import get_db_connection
    from .scheduled_sends import _group_task, group_has_turn_in_tx

    group = (tenant_id, device_id, account)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        proxy_tasks.lock_device_group_in_tx(cursor, _group_task(group))
        if group_has_turn_in_tx(cursor, group, include_queued=True):
            return None
        operation = None
        if include_recent_context:
            operation = device_operation_in_tx(cursor, tenant_id, user_id, device_id, READ_MANY)
            arguments = _monitor_read_arguments(arguments, operation)
        cursor.execute('SELECT clock_timestamp()+(%s*interval \'1 second\') AS deadline',
                       (DeviceCall(READ_MANY).timeout_seconds,))
        deadline = cursor.fetchone()['deadline']
        invocation_id = enqueue_in_tx(
            cursor, tenant_id, user_id, device_id, READ_MANY, arguments, None,
            business_kind='wecom_proxy_monitor_read', dedupe_key=uuid4().hex,
            deadline_at=deadline, expected_digest=operation.digest if operation else None)
        conn.commit()
        return {'id': invocation_id, 'include_recent_context': arguments.get('include_recent_context') is True}


async def _read_sessions_call(tenant_id, user_id, device, arguments, *, monitor_account=None,
                              include_recent_context=False):
    """受信监控读取（批量读取只读；与监控循环共用同设备串行占用）。"""

    tool = DeviceCall(READ_MANY)
    context_requested = False
    if monitor_account is None:
        result = await tool._dispatch_and_wait(tenant_id, user_id, None, device, arguments, None)
    else:
        from src.local_tools import repository

        try:
            invocation = await asyncio.to_thread(_enqueue_monitor_read, tenant_id, user_id,
                                                 str(device['id']), monitor_account, arguments,
                                                 include_recent_context=include_recent_context)
        except repository.DeviceOperationUnresolved as error:
            return None, _err(409, '设备暂不能开始监控读取，下轮重试', str(error))
        if invocation is None:
            return None, _err(409, '定时消息已到期，监控本轮让位', 'WECOM_SCHEDULED_TURN')
        result = await tool._poll_invocation(invocation, tenant_id, None)
        context_requested = invocation['include_recent_context']
    return _monitor_read_response(result, for_monitor=monitor_account is not None,
                                  context_requested=context_requested)


def _monitor_read_response(result, *, for_monitor=False, context_requested=False):
    if not result.get('success'):
        code = result.get('code') or 'PROXY_READ_FAILED'
        if code in _CLIENT_UPGRADE_CODES:
            return None, _err(409, '当前设备缺少监控读取能力，请安装最新版 Runtime 和 CLI',
                              'PROXY_CAPABILITY_MISSING')
        data = result.get('data')
        if (for_monitor and code == 'LOCALDB_UNAVAILABLE' and isinstance(data, dict)
                and data.get('reason') == 'VERSION_PROBE_TIMEOUT'):
            code = 'VERSION_PROBE_TIMEOUT'
        return None, _err(409, result.get('message') or '本地会话读取失败', code)
    data = result.get('data')
    if not isinstance(data, dict) or not data.get('self_user_id'):
        return None, _err(409, '本地读取结果不完整，请升级企业微信插件', 'PROXY_READ_INVALID')
    if not context_requested and isinstance(data.get('sessions'), list) and any(
            isinstance(row, dict) and 'recent_context' in row for row in data['sessions']):
        data = {**data, 'sessions': [{key: value for key, value in row.items() if key != 'recent_context'}
                                    if isinstance(row, dict) else row for row in data['sessions']]}
    return data, None


def _active_monitor_reads(cursor, tenant_id, device_id, sessions):
    cursor.execute('''SELECT COUNT(*) AS busy,
        BOOL_OR(arguments_json#>'{monitor_batch,wait_for_change_ms}' IS NOT NULL) AS waiting,
        COALESCE(BOOL_OR(
        jsonb_exists_any(arguments_json->'sessions', %s::text[]) OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(COALESCE(arguments_json#>'{monitor_batch,targets}', '[]')) AS target
             WHERE target->>'session'=ANY(%s::text[]))), FALSE) AS same_session
          FROM local_tool_invocations
         WHERE tenant_id=%s AND device_id=%s AND business_kind='wecom_proxy_monitor_read'
           AND (state IN ('claimed','running','cancel_requested')
             OR (state='queued' AND deadline_at>=clock_timestamp()))''', (sessions, sessions, tenant_id, device_id))
    return cursor.fetchone()


def _start_parallel_monitor_read(item, arguments, purpose, scan):
    """Bind one read to the target and original cursor before making it claimable."""
    from uuid import uuid4

    from psycopg2.extras import Json
    from src.db.database import get_db_connection
    from src.local_tools import repository
    from .proxy_monitor import _read_purpose_in_tx

    scan = scan or {}
    tenant_id, device_id = item['tenant_id'], str(item['device_id'])
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant_id)
        if not repository.lock_active_device(cursor, tenant_id, device_id):
            return
        cursor.execute('''SELECT s.monitor_invocation_id FROM bs_wecom_proxy_tasks t
            JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=t.tenant_id AND s.task_id=t.id
                                              AND s.user_id=t.user_id
            WHERE t.tenant_id=%s AND t.user_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
              AND t.id=%s AND t.status='running' AND NOT t.stop_requested
              AND t.revision=%s
              AND s.id=%s AND s.session=%s AND s.status=%s
              AND s.wb1_cursor IS NOT DISTINCT FROM %s AND s.last_checked_at IS NOT DISTINCT FROM %s
              AND s.monitor_scan IS NOT DISTINCT FROM %s
            FOR UPDATE OF t,s''', (tenant_id, item['user_id'], device_id, item['wecom_account_id'],
                                  item['task_id'], item['task_revision'], item['target_id'], item['session'], item['status'],
                                  item['wb1_cursor'], item['last_checked_at'],
                                  Json(item['monitor_scan']) if item['monitor_scan'] else None))
        target = cursor.fetchone()
        if not target or target['monitor_invocation_id']:
            return
        required_purpose = 'inbound' if purpose == 'baseline' else purpose
        if _read_purpose_in_tx(cursor, item) != required_purpose:
            return
        operation = parallel_monitor_in_tx(cursor, tenant_id, device_id)
        if operation is None:
            return
        active = _active_monitor_reads(cursor, tenant_id, device_id, arguments['sessions'])
        if active['same_session'] or active['busy'] >= MONITOR_MAX_IN_FLIGHT:
            return
        if purpose == 'inbound' and arguments.get('cursor') and not scan.get('messages') and 'retry_inbound' not in scan:
            arguments = _monitor_read_arguments(arguments, operation)
        cursor.execute("SELECT clock_timestamp()+(%s*interval '1 second') AS deadline",
                       (DeviceCall(READ_MANY).timeout_seconds,))
        invocation = enqueue_in_tx(
            cursor, tenant_id, item['user_id'], device_id, READ_MANY, arguments, None,
            business_kind='wecom_proxy_monitor_read', dedupe_key=uuid4().hex,
            business_ref={'parallel': True, 'target_id': item['target_id'], 'monitor_purpose': purpose},
            deadline_at=cursor.fetchone()['deadline'], expected_digest=operation.digest)
        cursor.execute('''UPDATE bs_wecom_proxy_task_sessions SET monitor_invocation_id=%s,monitor_scan=%s
                          WHERE tenant_id=%s AND id=%s''',
                       (invocation, Json(scan) if scan else None, tenant_id, item['target_id']))
        conn.commit()
        return str(invocation)


async def _parallel_monitor_read(item, *, limit, purpose='inbound'):
    """Return (data, error, in-flight ID). A slow read keeps its slot across ticks."""
    from src.local_tools import repository

    invocation_id = item['monitor_invocation_id']
    if not invocation_id:
        arguments = {'sessions': [item['session']], 'limit': limit}
        scan = item['monitor_scan'] or {}
        if scan.get('purpose') != purpose:
            scan = {'purpose': purpose}
        cursor = scan.get('cursor')
        if cursor is None and purpose != 'baseline':
            cursor = item['wb1_cursor']
        if cursor:
            arguments['cursor'] = cursor
        try:
            invocation_id = await asyncio.to_thread(_start_parallel_monitor_read, item, arguments, purpose, scan)
        except repository.DeviceOperationUnresolved:
            pass  # A device stop fence gets its own turn.
        return None, None, invocation_id
    invocation = await asyncio.to_thread(repository.get_invocation, invocation_id, item['tenant_id'])
    if (not invocation or invocation_role(invocation) != READ_MANY
            or str(invocation['device_id']) != str(item['device_id']) or invocation['user_id'] != item['user_id']
            or (invocation.get('arguments_json') or {}).get('sessions') != [item['session']]):
        return None, _err(409, '监控读取回执已失效，下轮重试', 'WECOM_MONITOR_READ_LOST'), None
    if invocation['state'] not in repository.TERMINAL_STATES:
        if datetime.now(timezone.utc) >= invocation['deadline_at']:
            await asyncio.to_thread(repository.request_cancel, invocation_id, item['tenant_id'])
        return None, None, str(invocation_id)
    recorded_purpose = (invocation.get('business_ref') or {}).get('monitor_purpose')
    if not recorded_purpose:  # Queued by the earlier monitor format.
        recorded_purpose = 'inbound' if 'cursor' in invocation['arguments_json'] else 'baseline'
    if purpose != recorded_purpose:
        return None, _err(409, '监控读取阶段已变化，下轮重新读取', 'WECOM_MONITOR_READ_LOST'), None
    tool = DeviceCall(READ_MANY)
    result = tool._map_terminal(invocation)
    if not result.get('success') and invocation['state'] in ('unknown', 'expired', 'cancelled'):
        return None, _err(409, '监控读取回执已失效，下轮重试', 'WECOM_MONITOR_READ_LOST'), None
    data, error = _monitor_read_response(result, for_monitor=True,
        context_requested=(invocation['arguments_json'].get('include_recent_context') is True))
    return data, error, None


async def _baseline_read(tenant_id, user_id, device, locator, *, monitor_account=None):
    """单目标无游标首读记水位（initial 基线/编辑加入共用；按 has_more 有界排空）。

    返回 ({'cursor','generation','watermark','self_user_id'}, None)；游标逐目标
    独立（单会话读取，与 P5 监控读同形状）。
    """
    cursor = None
    generation = None
    watermark = None
    self_user_id = None
    drained = False
    for _ in range(READ_MAX_PAGES):
        arguments = {'sessions': [locator], 'limit': 50}
        if cursor:
            arguments['cursor'] = cursor
        if monitor_account is None:
            data, error = await _read_sessions_call(tenant_id, user_id, device, arguments)
        else:
            data, error = await _read_sessions_call(
                tenant_id, user_id, device, arguments, monitor_account=monitor_account)
        if error:
            return None, error
        # CLI 批量读对单目标失败仍返回总体成功＋failed 数组，且游标照常返回
        # （sessions.ts 结果组装路径）：建基线必须确认本目标真实读到，失败即拒绝，
        # 不保存游标/水位、不把该会话当已建基线启动
        failed = data.get('failed')
        if isinstance(failed, list) and failed:
            first = failed[0] if isinstance(failed[0], dict) else {}
            code = first.get('code') or 'PROXY_READ_FAILED'
            return None, _err(409, '目标会话本地读取未完成，未建立基线；请核对会话状态后重试', code)
        self_user_id = data.get('self_user_id')
        source_generation = data.get('source_generation')
        if monitor_account is not None:
            if self_user_id != monitor_account:
                return None, _err(409, '设备当前企微账号与任务固定账号不一致，未恢复',
                                  'PROXY_ACCOUNT_MISMATCH')
            observed = (*(data.get('sessions') or []), *(data.get('resolved_targets') or []))
            if not source_generation or not any(isinstance(row, dict) and row.get('session') == locator
                                                for row in observed):
                return None, _err(409, '本地读取结果未确认原会话，未恢复', 'PROXY_READ_INVALID')
            if generation is not None and source_generation != generation:
                return None, _err(409, '分页读取期间本地聊天库已变更，请重试', 'CURSOR_STALE')
        generation = source_generation
        cursor = data.get('cursor')
        if not isinstance(cursor, str) or not cursor:
            return None, _err(409, '本地读取结果缺少游标，无法记录基线', 'PROXY_CURSOR_MISSING')
        value = proxy_tasks.session_watermark(data, locator)
        if value is not None and (watermark is None or value > watermark):
            watermark = value
        if data.get('has_more') is not True:
            drained = True
            break
    if not drained:
        # P4 遗留①：排空页数用尽仍 has_more=true → 明确报错，不静默截断末页
        return None, _err(409, '会话积压超过单次读取上限（20 页×50 条），请先消化积压后重试',
                          'PROXY_BACKLOG_TOO_LARGE')
    return {'cursor': cursor, 'generation': generation, 'watermark': watermark,
            'self_user_id': self_user_id}, None


async def _identity_probe(tenant_id, user_id, device, locator):
    """单页只读探测当前登录账号（启动运行条件核对；不落任何位置）。"""
    data, error = await _read_sessions_call(
        tenant_id, user_id, device, {'sessions': [locator], 'limit': 1})
    if error:
        return None, error
    return data.get('self_user_id'), None


# ==================== 创建 / 查询 ====================

@router.post('')
async def create_proxy_task(request: Request):
    """创建：先经受信真实执行 doctor＋标定，就绪判定全部满足才允许保存。"""
    try:
        tenant_id, user_id, user = await _current_user_context(request)
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {
                'title', 'instruction', 'agent_id', 'sessions', 'profile_id', 'instance_id',
                'opening_message'}:
            return _err(400, '任务配置字段无效', 'VALIDATION_FAILED')
        opening = ({'opening_message': proxy_tasks.validate_opening_message(body['opening_message'])}
                   if 'opening_message' in body else {})
        agent_id = body.get('agent_id')
        if not await _agent_allowed(user, agent_id if isinstance(agent_id, str) else ''):
            return _err(409, '所选智能体不存在或当前用户无权使用', 'AGENT_NOT_ALLOWED')
        device, error = await _config_device(tenant_id, user_id)
        if error:
            return error
        doctor_data, error = await _config_call(_doctor_tool(), tenant_id, user_id, device)
        if error:
            return error
        calibrate_data, error = await _config_call(_calibrate_tool(), tenant_id, user_id, device)
        if error:
            return error
        problems = proxy_tasks.evaluate_creation_readiness(doctor_data, calibrate_data)
        if problems:
            return _err(409, '；'.join(problems), 'PROXY_NOT_READY', field_errors=problems)
        account = doctor_data['self_user_id']
        task = await asyncio.to_thread(
            proxy_tasks.create_task, tenant_id, user_id,
            device_id=str(device['id']), account=account, self_user_id=account,
            title=body.get('title'), agent_id=agent_id, instruction=body.get('instruction'),
            sessions=body.get('sessions'), profile_id=body.get('profile_id'),
            instance_id=body.get('instance_id'), **opening)
        return _ok({'task': task}, status_code=201)
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.get('')
async def list_proxy_tasks(request: Request, include_deleted: bool = False,
                           limit: int = Query(50, ge=1, le=200),
                           offset: int = Query(0, ge=0)):
    """任务列表（软删除历史带 include_deleted 只读可查；管理员全租户只读并标注属主）。"""
    try:
        tenant_id, owner = await _read_scope(request)

        def _load():
            return _annotate_owner_names(
                proxy_tasks.list_tasks(tenant_id, owner, include_deleted=include_deleted,
                                       limit=limit, offset=offset))
        return _ok({'tasks': await asyncio.to_thread(_load)})
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.get('/{task_id}')
async def get_proxy_task_detail(task_id: int, request: Request,
                                batch_limit: int = Query(50, ge=1, le=200),
                                batch_offset: int = Query(0, ge=0)):
    """详情：配置＋每目标位置只读投影＋最近批次（批次分页 batch_offset/batch_limit）。"""
    try:
        tenant_id, owner = await _read_scope(request)

        def _load():
            task = proxy_tasks.get_task_detail(tenant_id, owner, task_id, batch_limit=batch_limit,
                                               batch_offset=batch_offset)
            return _annotate_owner_names([task])[0] if task is not None else None
        task = await asyncio.to_thread(_load)
        if task is None:
            return _err(404, '代理任务不存在或无权访问', 'PROXY_NOT_FOUND')
        return _ok({'task': task})
    except SessionTaskError as exc:
        return _from_service_error(exc)


# ==================== 账号异常推送配置（P77，设计 §9.3） ====================

@router.get('/{task_id}/account_alert')
async def get_proxy_account_alert(task_id: int, request: Request):
    """任务固定账号的当前推送配置：规则与外发目标脱敏摘要、最近推送时间与
    原因。任务不存在返回 404。管理员全租户只读可查看。"""
    try:
        tenant_id, owner = await _read_scope(request)
        detail = await asyncio.to_thread(account_alerts.get_config, tenant_id, owner, task_id)
        if detail is None:
            return _err(404, '代理任务不存在或无权访问', 'PROXY_NOT_FOUND')
        return _ok({'account_alert': detail})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.put('/{task_id}/account_alert')
async def set_proxy_account_alert(task_id: int, request: Request):
    """设置或清除账号推送配置（请求体严格为
    {"notification_rule_id": "<规则ID>" | null}，空串按 null 处理）。规则不可用
    返回 409 PROXY_ALERT_RULE_UNAVAILABLE；任务不存在返回 404。不属于任务
    编辑，运行中的任务也允许修改。"""
    try:
        tenant_id, user_id = await _current_user_and_tenant(request)
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {'notification_rule_id'}:
            return _err(400, '推送配置字段无效', 'VALIDATION_FAILED')
        rule_id = body.get('notification_rule_id')
        if rule_id is not None:
            if not isinstance(rule_id, str):
                return _err(400, '推送配置字段无效', 'VALIDATION_FAILED')
            if not rule_id.strip():
                rule_id = None
            elif len(rule_id) > 128:
                return _err(400, '推送配置字段无效', 'VALIDATION_FAILED')
        detail = await asyncio.to_thread(account_alerts.set_config, tenant_id, user_id,
                                         task_id, rule_id)
        if detail is None:
            return _err(404, '代理任务不存在或无权访问', 'PROXY_NOT_FOUND')
        return _ok({'account_alert': detail})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


# ==================== 启动 / 停止 / 编辑 / 软删除 ====================

@router.post('/{task_id}/targets/{target_id}/recover')
async def recover_proxy_target(task_id: int, target_id: int, request: Request):
    """Release a retry delay or reset a physically invalid cursor after confirmation."""
    try:
        tenant_id, user_id = await _current_user_and_tenant(request)
        body = await request.body()
        mode = None
        if body:
            try:
                payload = json.loads(body)
            except (ValueError, UnicodeError):
                return _err(400, '恢复方式无效', 'VALIDATION_FAILED')
            if not isinstance(payload, dict) or set(payload) - {'mode'}:
                return _err(400, '恢复方式无效', 'VALIDATION_FAILED')
            mode = payload.get('mode')
            if 'mode' in payload and mode not in ('probe', 'rebaseline'):
                return _err(400, '恢复方式无效', 'VALIDATION_FAILED')
        if mode == 'rebaseline':
            expected = await asyncio.to_thread(proxy_tasks.request_target_recovery,
                                               tenant_id, user_id, task_id, target_id, mode=mode)
            task, target = expected
            device, error = await _task_device(tenant_id, user_id, task['device_id'], (READ_MANY,))
            if error:
                return error
            baseline, error = await _baseline_read(tenant_id, user_id, device, target['session'],
                                                   monitor_account=task['wecom_account_id'])
            if error:
                return error
            target = await asyncio.to_thread(proxy_tasks.request_target_recovery,
                                             tenant_id, user_id, task_id, target_id, mode=mode,
                                             expected=expected, baseline=baseline)
        else:
            target = await asyncio.to_thread(proxy_tasks.request_target_recovery,
                                             tenant_id, user_id, task_id, target_id, mode=mode)
        return _ok({'target': target})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.post('/{task_id}/start')
async def start_proxy_task(task_id: int, request: Request):
    """启动：核对运行条件（不要求配置工具能力）；首次启动为 initial 目标建基线。"""
    try:
        tenant_id, user_id, user = await _current_user_context(request)
        task = await asyncio.to_thread(proxy_tasks.get_task, tenant_id, user_id, task_id,
                                       include_targets=True)
        if task is None:
            return _err(404, '代理任务不存在或无权访问', 'PROXY_NOT_FOUND')
        if task['status'] == proxy_tasks.TASK_DELETED:
            return _err(409, '任务已删除，不可启动', 'PROXY_TASK_DELETED')
        if not await _agent_allowed(user, task['agent_id']) and not await asyncio.to_thread(
                proxy_tasks.has_stopped_submission_recovery, tenant_id, user_id, task_id):
            return _err(409, '所选智能体已被删除或当前用户已无权使用，无法启动', 'AGENT_NOT_ALLOWED')
        task, targets, conflicts = await asyncio.to_thread(
            proxy_tasks.start_prep, tenant_id, user_id, task_id)
        if conflicts:
            owner = conflicts[0]['task_id']
            return _err(409, f'同一企微账号的会话已由运行中的任务 #{owner} 监控，'
                        '请先停止该任务或调整会话', 'PROXY_SESSION_OWNED')
        device, error = await _task_device(tenant_id, user_id, task['device_id'],
                                           proxy_tasks.RUNTIME_TOOL_NAMES)
        if error:
            return error
        pending = [item for item in targets
                   if item['wb1_cursor'] is None or proxy_tasks.monitor_target_needs_baseline(item)]
        baselines = {}
        identity = None
        for target in pending:
            if proxy_tasks.monitor_target_needs_baseline(target):
                baseline, error = await _baseline_read(
                    tenant_id, user_id, device, target['session'], monitor_account=task['wecom_account_id'])
            else:
                baseline, error = await _baseline_read(tenant_id, user_id, device, target['session'])
            if error:
                return error
            # 逐基线核对当前登录账号（P4 遗留②，与编辑路径一致），不取最后一个基线
            if baseline['self_user_id'] != task['wecom_account_id']:
                return _err(409, '设备当前企微账号与任务固定账号不一致，未启动',
                            'PROXY_ACCOUNT_MISMATCH')
            baselines[target['session']] = baseline
            identity = baseline['self_user_id']
        if identity is None and targets:
            identity, error = await _identity_probe(tenant_id, user_id, device, targets[0]['session'])
            if error:
                return error
        task = await asyncio.to_thread(
            proxy_tasks.complete_start, tenant_id, user_id, task_id,
            device_id=str(device['id']), self_user_id=identity, baselines=baselines)
        return _ok({'task': task})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.post('/{task_id}/stop')
async def stop_proxy_task(task_id: int, request: Request):
    """停止：置 stop_requested；当前无执行时立即落 stopped（停止期间可编辑）。"""
    try:
        tenant_id, user_id = await _current_user_and_tenant(request)
        task = await asyncio.to_thread(proxy_tasks.request_stop, tenant_id, user_id, task_id)
        return _ok({'task': task})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.put('/{task_id}')
async def edit_proxy_task(task_id: int, request: Request):
    """已停止编辑：标题/指令；新增目标经受信一次性读取记水位（edit_join_read）。"""
    try:
        tenant_id, user_id = await _current_user_and_tenant(request)
        body = await request.json()
        if not isinstance(body, dict) or not body or set(body) - {
                'title', 'instruction', 'add_sessions', 'remove_sessions', 'opening_message'}:
            return _err(400, '编辑字段无效', 'VALIDATION_FAILED')
        opening = ({'opening_message': proxy_tasks.validate_opening_message(body['opening_message'])}
                   if 'opening_message' in body else {})
        task = await asyncio.to_thread(proxy_tasks.get_task, tenant_id, user_id, task_id,
                                       include_targets=False)
        if task is None:
            return _err(404, '代理任务不存在或无权访问', 'PROXY_NOT_FOUND')
        add_sessions = body.get('add_sessions')
        add_baselines = None
        if add_sessions:
            device, error = await _task_device(tenant_id, user_id, task['device_id'],
                                               (READ_MANY,))
            if error:
                return error
            add_baselines = {}
            for locator in add_sessions if isinstance(add_sessions, list) else []:
                baseline, error = await _baseline_read(tenant_id, user_id, device, locator)
                if error:
                    return error
                if baseline['self_user_id'] != task['wecom_account_id']:
                    return _err(409, '设备当前企微账号与任务固定账号不一致，未加入会话',
                                'PROXY_ACCOUNT_MISMATCH')
                add_baselines[locator] = baseline
        task = await asyncio.to_thread(
            proxy_tasks.edit_stopped_task, tenant_id, user_id, task_id,
            title=body.get('title'), instruction=body.get('instruction'),
            add_sessions=add_sessions, add_baselines=add_baselines,
            remove_sessions=body.get('remove_sessions'), **opening)
        return _ok({'task': task})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)


@router.delete('/{task_id}')
async def delete_proxy_task(task_id: int, request: Request):
    """软删除：仅已停止可删；未决批次转 ended_by_delete，历史只读可查。"""
    try:
        tenant_id, user_id = await _current_user_and_tenant(request)
        task = await asyncio.to_thread(proxy_tasks.soft_delete_task, tenant_id, user_id, task_id)
        return _ok({'task': task})
    except service.ConversationServiceError as exc:
        return _service_error(exc)
    except SessionTaskError as exc:
        return _from_service_error(exc)
