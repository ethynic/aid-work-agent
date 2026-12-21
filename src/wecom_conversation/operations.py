"""Operation roles and readiness for cloud-owned conversation workflows."""

import asyncio
from datetime import datetime, timezone

from src.local_tools.device_policy import device_ready_error
from src.local_tools.plugin_operations import (
    PluginOperationUnavailable, device_operations, operation_ref, require_operation,
)


PROVIDER = 'wecom'
READ_ONE = 'read_one'
READ_MANY = 'read_many'
SEND_TEXT = 'send_text'
SEND_IMAGE = 'send_image'
SEND_FILE = 'send_file'
RECONCILE = 'reconcile_send'
DIRECTORY = 'directory'
POLL_GROUP = 'poll_group'
INSPECT_SETUP = 'inspect_setup'
APPLY_SETUP = 'apply_setup'
SEND_OPERATIONS = frozenset({SEND_TEXT, SEND_IMAGE, SEND_FILE})
READ_OPERATIONS = frozenset({READ_ONE, READ_MANY})
TASK_AGENT_OPERATIONS = frozenset({READ_ONE, READ_MANY, SEND_TEXT})
# Persistent business kind, independent of the plugin's tool identity.
RECONCILIATION_KIND = 'wecom_send_status'

UPGRADE_MESSAGE = '当前设备的企微插件缺少所需操作声明。请更新并启用插件，再从原任务继续。'


def operations(device):
    return device_operations(device, PROVIDER)


def required(device, role, *, verified=None):
    operation = require_operation(device, PROVIDER, role) if verified is None else verified.get(role)
    if operation is None:
        raise PluginOperationUnavailable(role)
    if role in READ_OPERATIONS | {DIRECTORY, RECONCILE, INSPECT_SETUP, POLL_GROUP}:
        annotations = operation.definition.get('annotations')
        if not isinstance(annotations, dict) or annotations.get('readOnlyHint') is not True:
            raise PluginOperationUnavailable(role)
    return operation


def ready_error(device, roles, *, require_selected=True):
    if device.get('status') != 'active' or require_selected and not device.get('selected'):
        return 'not_selected'
    for role in roles:
        try:
            operation = required(device, role)
        except PluginOperationUnavailable:
            return 'unsupported'
        problem = device_ready_error(device, operation.tool_name, datetime.now(timezone.utc),
            require_selected=require_selected, declared_provider=PROVIDER)
        if problem:
            return problem
    return None


def parallel_monitor_operation(capabilities):
    from src.local_tools.catalog import parallel_tools_for_device

    try:
        operation = required({'capabilities_json': capabilities}, READ_MANY)
    except PluginOperationUnavailable:
        return None
    if operation.tool_name in parallel_tools_for_device(capabilities).get(PROVIDER, ()):
        return operation
    return None


def parallel_monitor_in_tx(cursor, tenant_id, device_id):
    cursor.execute("""SELECT capabilities_json FROM local_tool_devices
                      WHERE tenant_id=%s AND id=%s AND status='active'""", (tenant_id, device_id))
    device = cursor.fetchone()
    return parallel_monitor_operation(device['capabilities_json']) if device is not None else None


def authorized_parallel_read(cursor, tenant_id, device_id, invocation):
    if (invocation.get('business_kind') != 'wecom_proxy_monitor_read'
            or (invocation.get('business_ref') or {}).get('parallel') is not True):
        return False
    operation = parallel_monitor_in_tx(cursor, tenant_id, device_id)
    return operation is not None and operation.tool_name == invocation.get('tool_name')


def _verified_legacy_batch(cursor, invocation):
    from src.config.settings import settings
    from src.local_tools.catalog import declared_tools_for_device
    from src.local_tools.plugin_manifests import load_device_tools
    from src.local_tools.plugin_operations import operation_role

    cursor.execute('''SELECT capabilities_json FROM local_tool_devices
        WHERE tenant_id=%s AND user_id=%s AND id=%s''',
        (invocation.get('tenant_id'), invocation.get('user_id'), invocation.get('device_id')))
    device = cursor.fetchone()
    capabilities = (device or {}).get('capabilities_json') or {}
    declared = (declared_tools_for_device(capabilities) or {}).get(PROVIDER)
    name = invocation.get('tool_name')
    tools = [tool for _, tool in load_device_tools(settings.agent_runner.plugin_trust_roots, capabilities,
                                                    {PROVIDER: declared}, metadata=True)]
    exact = [tool for tool in tools if tool['name'] == name]
    for tool in exact or tools:
        annotations = tool.get('annotations')
        if not isinstance(annotations, dict) or annotations.get('readOnlyHint') is not True:
            continue
        role = operation_role(tool)
        if role == READ_MANY:
            agent = tool.get('agent')
            aliases = agent.get('aliases') if isinstance(agent, dict) else None
            if name == tool['name'] or (isinstance(aliases, list) and name in aliases):
                return True
        if role is None and name == tool['name']:
            props = tool['inputSchema'].get('properties') or {}
            if all((props.get(field) or {}).get('type') == value for field, value in
                   (('sessions', 'array'), ('cursor', 'string'), ('limit', 'integer'))):
                return True
    return False


def invocation_role(row, *, cursor=None):
    """Interpret durable product evidence for invocations created before role metadata."""
    if row.get('provider_key') != PROVIDER:
        return None
    evidence = row.get('business_ref') or {}
    current = operation_ref(row)
    if current:
        return current if evidence.get('plugin_manifest_digest') else None
    kind = row.get('business_kind')
    if kind == RECONCILIATION_KIND:
        return RECONCILE
    if kind in ('wecom_scheduled_send', 'wecom_proxy_opening'):
        return SEND_TEXT
    if kind == 'wecom_proxy_monitor_read':
        return READ_MANY
    if kind not in (None, 'agent_runner') or evidence.get('branch') == 'runtime_plugin':
        return None

    arguments = row.get('arguments_json') or {}
    data = ((row.get('result_json') or {}).get('data') or {})
    owned_phase = kind == 'agent_runner' and (
        all(evidence.get(key) for key in ('runner_id', 'execution_id', 'tool_call_id'))
        and (evidence.get('branch') == 'main' or str(evidence.get('branch', '')).startswith('wecom.')))
    late = ((row.get('result_json') or {}).get('_late_result') or {}).get('data') or {}
    direct_receipt = kind is None and any(isinstance(payload, dict) and isinstance(payload.get('receipt_id'), str)
                                          and payload['receipt_id'] for payload in (data, late))
    target = any(isinstance(arguments.get(field), str) and bool(arguments[field])
                 for field in ('session', 'target_name', 'target_ref'))
    if target and (owned_phase or direct_receipt):
        if isinstance(arguments.get('text'), str):
            return SEND_TEXT
        if isinstance(arguments.get('image_path'), str):
            return SEND_IMAGE
        if isinstance(arguments.get('file_path'), str):
            return SEND_FILE
    db_read_result = isinstance(data, dict) and data.get('channel') == 'local-db'
    if (owned_phase and isinstance(arguments.get('sessions'), list)
            or db_read_result and isinstance(data.get('sessions'), list)):
        return READ_MANY
    # A historical batch may omit sessions. The empty shape alone is also valid
    # for internal write operations, so require its original device's signed definition.
    if (cursor is not None and owned_phase and evidence.get('branch') == 'main'
            and set(arguments) <= {'sessions', 'cursor', 'limit'} and _verified_legacy_batch(cursor, row)):
        return READ_MANY
    if 'mode' not in arguments and (owned_phase and isinstance(arguments.get('session'), str)
            or db_read_result and isinstance(data.get('messages'), list)):
        return READ_ONE
    return None


def device_operation_in_tx(cursor, tenant_id, user_id, device_id, role, *, require_selected=False):
    from src.local_tools import repository

    repository.lock_operation_admission(cursor, tenant_id)
    cursor.execute("""SELECT id, selected, status, last_seen_at, capabilities_json FROM local_tool_devices
        WHERE tenant_id=%s AND user_id=%s AND id=%s AND status='active' FOR SHARE""",
        (tenant_id, user_id, device_id))
    device = cursor.fetchone()
    if not device:
        raise repository.DeviceOperationUnresolved('LOCAL_DEVICE_NOT_READY')
    if require_selected and not device.get('selected'):
        raise repository.DeviceOperationUnresolved('LOCAL_DEVICE_NOT_SELECTED')
    try:
        return required(dict(device), role)
    except PluginOperationUnavailable as error:
        raise repository.DeviceOperationUnresolved('LOCAL_DEVICE_UNSUPPORTED') from error


def enqueue_in_tx(cursor, tenant_id, user_id, device_id, role, arguments, session_id=None, *,
                  business_ref=None, require_selected=False, expected_digest=None, **options):
    from src.local_tools import repository

    operation = device_operation_in_tx(cursor, tenant_id, user_id, device_id, role,
                                       require_selected=require_selected)
    if expected_digest is not None and operation.digest != expected_digest:
        from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE
        raise repository.DeviceOperationUnresolved(PLUGIN_CHANGED_CODE)
    return repository.create_invocation_in_tx(
        cursor, tenant_id, user_id, device_id, operation.tool_name, arguments, session_id,
        provider_key=operation.provider, business_ref=operation.bind(business_ref), **options)


async def selected_device(tenant_id, user_id, role):
    from src.local_tools import repository

    devices = await asyncio.to_thread(repository.list_devices, tenant_id, user_id)
    selected = next((row for row in devices if row.get('status') == 'active' and row.get('selected')), None)
    if selected is None:
        return None, '尚未选定可用的本地设备'
    problem = await asyncio.to_thread(ready_error, selected, (role,))
    if problem:
        return None, UPGRADE_MESSAGE if problem == 'unsupported' else '原设备当前离线，请启动本机 Runtime'
    return selected, None


def observer(role, invocation=None):
    """Observe the stored execution using its actual device tool identity."""
    from src.local_tools.proxy_tool import LocalToolProxyTool

    proxy = LocalToolProxyTool()
    proxy.name = (invocation or {}).get('tool_name') or role
    proxy.provider_key = proxy.invocation_provider_key = PROVIDER
    proxy.heal_eligible = proxy.boss_login_recovery = False
    proxy.unknown_effect_notice = ''
    proxy.operation_role = role
    proxy.timeout_seconds = 300 if role in SEND_OPERATIONS else 600 if role in (READ_ONE, POLL_GROUP) else 180
    return proxy


class DeviceCall:
    """Cloud workflow entry point; plugin declarations provide the concrete tool."""

    def __init__(self, role):
        self.role = role

    @property
    def timeout_seconds(self):
        return observer(self.role).timeout_seconds

    async def _find_ready_device(self, tenant_id, user_id):
        return await selected_device(tenant_id, user_id, self.role)

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, arguments, progress, *,
                                 expected_digest=None, require_selected=False):
        from src.local_tools import repository
        from src.db.database import get_db_connection

        def enqueue():
            with get_db_connection() as connection:
                invocation_id = enqueue_in_tx(connection.cursor(), tenant_id, user_id, str(device['id']),
                                               self.role, arguments, session_id,
                                               expected_digest=expected_digest,
                                               require_selected=require_selected or self.role in (DIRECTORY, INSPECT_SETUP, APPLY_SETUP))
                connection.commit()
            return repository.get_invocation(invocation_id, tenant_id)

        try:
            invocation = await asyncio.to_thread(enqueue)
        except repository.DeviceOperationUnresolved as error:
            return {'success': False, 'code': str(error), 'effect': 'none',
                    'message': UPGRADE_MESSAGE if str(error) == 'LOCAL_DEVICE_UNSUPPORTED' else '原设备暂不能执行本次操作'}
        proxy = observer(self.role, invocation)
        proxy._push_progress(progress, {'type': 'started', 'invocation_id': str(invocation['id']),
                                       'text': '已下发原设备处理'})
        return await proxy._poll_invocation(invocation, tenant_id, progress)

    async def _poll_invocation(self, invocation, tenant_id, progress, *, durable=False):
        return await observer(self.role, invocation)._poll_invocation(invocation, tenant_id, progress, durable=durable)

    def _map_terminal(self, invocation):
        return observer(self.role, invocation)._map_terminal(invocation)


async def project_operation_result(tool, result, arguments, **context):
    if tool.operation_role == READ_ONE:
        from src.wecom_conversation.wecom_attachments import materialize_attachment
        return await materialize_attachment(result, arguments, **context)
    return result


def terminal_data(invocation, data):
    recovered = (invocation.get('result_json') or {}).get('_wecom_recovered')
    return {**(data or {}), 'recovered_messages': recovered} if recovered else data


def resource_observation_envelope(observation, binding, effect):
    version = binding['version']
    return (effect == 'none' and isinstance(observation, dict)
            and observation.get('version') == version and version in {2, 3}
            and observation.get('provider_scope') == PROVIDER
            and observation.get('scope_id') == binding.get('scope_id')
            and observation.get('device_id') == binding['device_id']
            and observation.get('original_invocation_ids') == binding['original_invocation_ids']
            and observation.get('target_relation') == 'not_applicable'
            and observation.get('browser_target_ref') is None
            and observation.get('page_summary') == {'observed': False, 'page_kind': 'not_applicable', 'result': 'unknown'})


def execution_device(root, identity, request_data):
    """A proven task pin may be used after a selection change."""
    from collections.abc import Mapping
    from src.wecom_conversation.wecom_device_binding import accepted_daily_device, bound_device

    envelope = getattr(root, 'envelope', {}).get('execution')
    if envelope is not None and getattr(root, 'durable_owner', False):
        current = bound_device(envelope, root.attempt.runner_id,
            {key: getattr(identity, key) for key in ('tenant_id', 'user_id', 'session_id', 'source', 'session_kind')})
        if current is not None:
            return current, True
    hint = request_data.get('wecom_task_device') if isinstance(request_data, Mapping) else None
    if hint:
        return str(hint), accepted_daily_device(request_data) == str(hint)
    return None, False


def product_agent_policy():
    from .wecom_attachments import initial_tool_call
    from .wecom_flow import can_restore, execute, readonly_db_call, recovery_tool, saved_product_phases
    from .wecom_device_binding import RESOURCE, assert_proxy_dispatch_in_tx, bind_or_validate, bound_device
    from .wecom_business_flow import run_wecom_business
    from .wecom_send_status import guarded_readback, no_dispatch_completion_known
    from .scheduled_delivery import SEND_KIND, authorize_in_tx, confirms_late_send
    from . import proxy_prepared
    from .logsink import on_result_accepted

    return {PROVIDER: {
        'trusted_sources': {'wecom_proxy'},
        'initial_tool_call': initial_tool_call,
        'allows': lambda identity, role: role in (TASK_AGENT_OPERATIONS if identity.source == 'wecom_proxy'
                                                  else TASK_AGENT_OPERATIONS | {DIRECTORY}),
        'allows_request': proxy_prepared.allows_request,
        'hide_legacy_device_tools': proxy_prepared.is_prepare_request,
        'execute': execute,
        'business_descriptor': 'wecom_conversation_business',
        'run_workflow': run_wecom_business,
        'execution_device': execution_device,
        'bind_device': bind_or_validate,
        'bound_device': bound_device,
        'device_checkpoint_resource': RESOURCE,
        'fenced_cancel': lambda checkpoint: (checkpoint.get('resources', {}).get(RESOURCE) or {}).get('version') == 2,
        'authorize_dispatch': assert_proxy_dispatch_in_tx,
        'authorized_parallel_read': authorized_parallel_read,
        'result_transform': project_operation_result,
        'terminal_data': terminal_data,
        'saved_phases': saved_product_phases,
        'can_restore': can_restore,
        'recovery_tool': recovery_tool,
        'safe_read': lambda cursor, invocation: readonly_db_call(invocation_role(invocation, cursor=cursor),
                                                                 invocation.get('arguments_json') or {}),
        'result_subscriber': on_result_accepted,
        'readback_scope': guarded_readback,
        'completion_proof': no_dispatch_completion_known,
        'resource_observation': resource_observation_envelope,
        'resource_observation_capability': 'runtime_recovery_wecom_v1',
        'invocation_kinds': {SEND_KIND: {'requires_start_authorization': True,
                                         'authorize_start': authorize_in_tx,
                                         'bill_on_result': False,
                                         'accept_late_result': confirms_late_send},
                             proxy_prepared.SEND_KIND: {'requires_start_authorization': True,
                                                        'authorize_start': proxy_prepared.authorize_start,
                                                        'bill_on_result': False,
                                                        'accept_late_result': confirms_late_send},
                             'wecom_proxy_monitor_read': {'claim_requires_deadline': True}},
        'bill_invocation': False,
    }}
