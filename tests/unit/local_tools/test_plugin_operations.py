"""The product consumes verified roles and user grants independent of MCP naming."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.config.settings import settings
from src.core.agent_engine.contracts import AgentMode, Identity
from src.local_tools import repository
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, sync_plugin_manifests
from src.local_tools.plugin_operations import PluginOperationUnavailable, device_operations, require_operation
from src.services.agent_runner.runtime.tool_catalog import ToolCatalog
from src.tools.registry import ToolRegistry
from src.wecom_conversation.operations import PROVIDER, READ_MANY, READ_ONE, SEND_TEXT, invocation_role, product_agent_policy
from tests.fixtures.runtime_plugin_registry import definition, signed_registry


@pytest.fixture
def signed_device(tmp_path, monkeypatch):
    sign = signed_registry(tmp_path, provider=PROVIDER)
    root = str(tmp_path / 'trust-roots.json')
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', root)

    def build(device_id, roles, *, selected=False, mutate=False):
        native = tuple({**definition('session', name=name),
                        'annotations': {'readOnlyHint': role in (READ_ONE, READ_MANY, 'reconcile_send')}}
                       for name, role in roles.items())
        agent = {tool['name']: {'description': 'Signed ' + tool['name'],
                 'inputSchema': tool['inputSchema'], 'aliases': ['wecom_message_send' if roles[tool['name']] == SEND_TEXT else 'wecom_read_session', 'legacy_identifier']} for tool in native
                 if roles[tool['name']] != 'reconcile_send'}
        bundle = sign(*native, agent=agent,
                      operations={name: {'version': 1, 'role': role} for name, role in roles.items()})
        reported = {'capabilities': ['tool_declarations_v1'], 'declared_tools': {PROVIDER: list(roles)},
                    MANIFEST_DIGESTS: {PROVIDER: bundle['envelope']['manifest_digest']}}
        capabilities, missing = sync_plugin_manifests(root, device_id, reported, None, {PROVIDER: bundle})
        assert not missing
        if mutate:
            capabilities['_verified_plugin_manifests'][PROVIDER]['manifest'] += ' '
        return {'id': device_id, 'status': 'active', 'selected': selected, 'capabilities_json': capabilities}
    return build


def test_operation_renaming_and_duplicate_or_tampered_roles(signed_device):
    alpha = signed_device('a', {'rename_after_upgrade': SEND_TEXT})
    assert require_operation(alpha, PROVIDER, SEND_TEXT).tool_name == 'rename_after_upgrade'
    duplicate = signed_device('b', {'first': SEND_TEXT, 'second': SEND_TEXT, 'identifiable': READ_ONE})
    with pytest.raises(PluginOperationUnavailable):
        require_operation(duplicate, PROVIDER, SEND_TEXT)
    assert require_operation(duplicate, PROVIDER, READ_ONE).tool_name == 'identifiable'
    tampered = signed_device('c', {'rename_after_upgrade': SEND_TEXT}, mutate=True)
    assert device_operations(tampered, PROVIDER) == {}


def test_legacy_batch_alias_cannot_override_a_signed_write_of_the_same_name(signed_device):
    stored = {'tenant_id': 'tenant', 'user_id': 'user', 'device_id': 'device', 'provider_key': PROVIDER,
              'business_kind': 'agent_runner', 'tool_name': 'legacy_identifier', 'arguments_json': {},
              'business_ref': {'runner_id': 'r', 'execution_id': 'r', 'tool_call_id': 'read', 'branch': 'main'}}
    selected = signed_device('device', {'renamed_batch': READ_MANY})
    cursor = SimpleNamespace(execute=lambda *args: None, fetchone=lambda: selected)
    assert invocation_role(stored, cursor=cursor) == READ_MANY
    selected = signed_device('device', {'renamed_batch': READ_MANY, 'legacy_identifier': SEND_TEXT})
    assert invocation_role(stored, cursor=cursor) is None


def make_catalog(*, configured=(), excluded=(), inherit=False):
    controls = SimpleNamespace(get=lambda name: None, definitions=lambda **kwargs: [])
    return ToolCatalog(AgentMode.MASTER, ToolRegistry(), controls, SimpleNamespace(available=lambda: []),
        configured_tools=configured, excluded_tools=excluded, product_providers=product_agent_policy(),
        inherit_product_tools=inherit)


@pytest.mark.asyncio
async def test_bound_device_and_historical_alias_for_agent_projection(signed_device):
    selected = signed_device('a', {'current_send': SEND_TEXT}, selected=True)
    original = signed_device('b', {'original_read': READ_ONE, 'status_internal': 'reconcile_send'})
    identity = Identity('tenant', 'user', 'session', source='chat', session_kind='web')
    catalog = make_catalog(configured=('legacy_identifier',))
    with patch.object(repository, 'list_devices', return_value=[selected, original]):
        await catalog.prime_local_tools(identity, {PROVIDER: 'b'})
        assert [tool['name'] for tool in catalog._get_tools()] == ['original_read']
        assert catalog.runtime_plugin_bindings()['original_read'][:2] == ['b', PROVIDER]
        await catalog.prime_local_tools(identity, {PROVIDER: 'revoked'})
        assert catalog._get_tools() == []
    ignored = make_catalog(configured=('an_unrelated_old_name',), excluded=('legacy_identifier',))
    with patch.object(repository, 'list_devices', return_value=[selected]):
        await ignored.prime_local_tools(identity)
        assert ignored._get_tools() == []


@pytest.mark.asyncio
async def test_product_task_role_grants_stay_narrow(signed_device):
    active = signed_device('a', {'available_batch': READ_MANY, 'available_write': SEND_TEXT,
                                 'other_signer_operation': 'apply_setup'}, selected=True)
    identity = Identity('tenant', 'user', 'session', source='wecom_proxy', session_kind='web')
    with patch.object(repository, 'list_devices', return_value=[active]):
        catalog = make_catalog()
        await catalog.prime_local_tools(identity)
    assert {tool['name'] for tool in catalog._get_tools()} == {'available_batch', 'available_write'}


@pytest.mark.asyncio
async def test_prepared_product_turn_keeps_signed_read_and_hides_send(signed_device):
    active = signed_device('a', {'available_batch': READ_MANY, 'available_write': SEND_TEXT}, selected=True)
    identity = Identity('tenant', 'user', 'session', source='wecom_proxy', session_kind='web')
    catalog = make_catalog(configured=('boss_send_to',))
    definitions = catalog.tool_registry.get_tool_definitions
    catalog.tool_registry.get_tool_definitions = lambda: [*definitions(), {'name': 'boss_send_to'}]
    with patch.object(repository, 'list_devices', return_value=[active]):
        await catalog.prime_local_tools(identity, request_data={'wecom_proxy_batch': {'reply_mode': 'prepare'}})
        assert {tool['name'] for tool in catalog._get_tools()} == {'available_batch'}
        await catalog.prime_local_tools(identity)
        assert {tool['name'] for tool in catalog._get_tools()} == {'available_batch', 'available_write', 'boss_send_to'}


@pytest.mark.asyncio
async def test_unchanged_builtin_profile_gets_signed_definitions_without_legacy_tool_registration(signed_device):
    from pathlib import Path
    from src.subagents.loader import SubagentLoader

    profile = SubagentLoader().parse_subagent_md(
        Path(__file__).resolve().parents[3] / 'subagents/recruiting-operator/SUBAGENT.md')
    device = signed_device('a', {'signed_send_replacement': SEND_TEXT, 'signed_read_replacement': READ_ONE,
                                 'signed_setup': 'apply_setup'}, selected=True)
    catalog = make_catalog(configured=profile.get_allowed_tools(), excluded=profile.get_excluded_tools())
    identity = Identity('tenant', 'user', 'session', source='chat', session_kind='web')
    with patch.object(repository, 'list_devices', return_value=[device]):
        await catalog.prime_local_tools(identity)
    tools = {tool['name']: tool for tool in catalog._get_tools()}
    assert set(tools) == {'signed_send_replacement', 'signed_read_replacement'}
    assert tools['signed_send_replacement']['input_schema']['required'] == ['session']
    assert 'target_ref' not in tools['signed_send_replacement']['input_schema']['properties']


@pytest.mark.asyncio
async def test_admin_picker_grant_is_scoped_and_survives_signed_tool_rename(signed_device, monkeypatch):
    from fastapi import FastAPI, Request
    from httpx import ASGITransport, AsyncClient
    from src.api import agent_definitions
    from src.core import agent
    from src.local_tools.plugin_operations import operation_grant

    device = signed_device('a', {'signed_send': SEND_TEXT, 'internal_status': 'reconcile_send'}, selected=True)
    other = signed_device('b', {'other_read': READ_ONE}, selected=True)
    devices = {('tenant', 'admin'): [device], ('other_tenant', 'another_user'): [other]}
    monkeypatch.setattr(repository, 'list_devices', lambda tenant, user: devices.get((tenant, user), []))
    monkeypatch.setattr(agent_definitions, 'get_current_user',
                        lambda request: {'user_id': 'admin', 'role': 'platform_admin'})
    monkeypatch.setattr(agent, 'master_agent', SimpleNamespace(
        tool_registry=ToolRegistry(), _tool_controls=SimpleNamespace(get=lambda name: None)))
    app = FastAPI()
    app.include_router(agent_definitions.router)

    @app.middleware('http')
    async def selected_tenant(request: Request, call_next):
        request.state.tenant_id = request.headers.get('test-tenant')
        return await call_next(request)

    url = '/api/admin/agent-definitions/meta/tools'
    grant = operation_grant(PROVIDER, SEND_TEXT)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get(url, headers={'test-tenant': 'tenant'})
        assert response.json()['data'] == [{'id': grant, 'name': 'signed_send', 'description': 'Signed signed_send'}]
        assert (await client.get(url)).json()['data'] == []
        assert (await client.get(url, headers={'test-tenant': 'other_tenant'})).json()['data'] == []
        for changed in (signed_device('a', {'forged_send': SEND_TEXT}, selected=True, mutate=True),
                        signed_device('a', {'unselected_send': SEND_TEXT})):
            devices['tenant', 'admin'] = [changed]
            assert (await client.get(url, headers={'test-tenant': 'tenant'})).json()['data'] == []

        upgraded = signed_device('a', {'replacement_send': SEND_TEXT, 'available_read': READ_ONE}, selected=True)
        devices['tenant', 'admin'] = [upgraded]
        response = await client.get(url, headers={'test-tenant': 'tenant'})
        assert {item['name']: item['id'] for item in response.json()['data']}['replacement_send'] == grant

    catalog = make_catalog(configured=(grant,))
    await catalog.prime_local_tools(Identity('tenant', 'admin', 'session'))
    assert [tool['name'] for tool in catalog._get_tools()] == ['replacement_send']


@pytest.mark.asyncio
async def test_missing_role_wait_preserves_cursor_then_reprobes_after_upgrade(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from src.wecom_conversation import proxy_api, proxy_monitor, proxy_tasks

    target = {'tenant_id': 'tenant', 'user_id': 'actor', 'device_id': 'original',
              'wecom_account_id': 'account', 'target_id': 1, 'task_id': 2,
              'status': proxy_tasks.TARGET_ACTIVE, 'stop_requested': False, 'halted_reason': None,
              'wb1_cursor': 'saved-unread-position', 'monitor_invocation_id': None, 'monitor_scan': None}
    device = {'id': 'original', 'status': 'active', 'capabilities_json': {}}
    problem = SimpleNamespace(code='PROXY_CAPABILITY_MISSING', detail='upgrade')
    monkeypatch.setattr(proxy_api, '_task_device', AsyncMock(side_effect=[(device, problem), (device, None)]))
    monkeypatch.setattr(proxy_monitor, '_error_parts', lambda error: (error.code, error.detail))
    monkeypatch.setattr(proxy_monitor, '_read_purpose', lambda item: 'inbound')
    defer = AsyncMock()
    monkeypatch.setattr(proxy_monitor, '_defer_recoverable_read', defer)
    fresh = AsyncMock()
    monkeypatch.setattr(proxy_monitor, '_run_group_locked', fresh)
    monkeypatch.setattr(proxy_monitor, 'parallel_monitor_operation', lambda caps: None)
    monkeypatch.setattr(proxy_monitor, 'clear_retry_backoff', Mock(return_value={1: None}))

    await proxy_monitor._run_group([target])
    defer.assert_awaited_once_with(target, 'inbound', 'PROXY_CAPABILITY_MISSING', device, checked=False)
    fresh.assert_not_awaited()
    assert target['status'] == proxy_tasks.TARGET_ACTIVE
    assert target['wb1_cursor'] == 'saved-unread-position'

    target['monitor_scan'] = {'retry_at': 999, 'retry_reason': 'PROXY_CAPABILITY_MISSING'}
    await proxy_monitor._run_group([target])
    assert target['monitor_scan'] is None
    fresh.assert_awaited_once_with([target], device)
    assert target['wb1_cursor'] == 'saved-unread-position'
