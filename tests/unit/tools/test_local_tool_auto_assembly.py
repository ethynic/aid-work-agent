"""Business visibility follows actor devices, without becoming a recovery gate."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from src.core.agent_engine.contracts import AgentMode
from src.local_tools import catalog
from src.services.agent_runner.runtime.tool_catalog import ToolCatalog
from src.tools.assembly import ToolAssemblyRequest, ToolAssemblyRole, assemble_agent_tools


IDENTITY = SimpleNamespace(tenant_id='tenant', user_id='user', session_id='session',
                          source='chat', session_kind='web')


def bundle(config=None):
    return assemble_agent_tools(ToolAssemblyRequest(
        role=ToolAssemblyRole.SUBAGENT if config else ToolAssemblyRole.MASTER,
        subagent_config=config, plan_manager=object(), skill_registry=object(),
        skill_executor=object(), subagent_registry=object()))


def tool_catalog(config=None):
    tools = bundle(config)
    controls = SimpleNamespace(definitions=lambda **kw: [], usage_guides=lambda: '', get=lambda name: None)
    return ToolCatalog(AgentMode.MASTER, tools.registry, controls,
                       SimpleNamespace(available=lambda: []),
                       configured_tools=config.get_allowed_tools() if config else ())


def device(key, *, device_id='selected', selected=True, status='active'):
    # No heartbeat: known installation remains visible while offline.
    return {'id': device_id, 'selected': selected, 'status': status,
            'capabilities_json': {'providers': [key]}}



def names(tools):
    return {item['name'] for item in tools._get_tools()}


def config(allowed=(), excluded=(), inherit=False):
    return SimpleNamespace(tools={'inherit': inherit}, get_allowed_tools=lambda: list(allowed),
                           get_excluded_tools=lambda: list(excluded))


@pytest.mark.asyncio
async def test_weixin_chat_latest_follows_signed_declaration_and_keeps_legacy_dispatch(monkeypatch):
    tools = tool_catalog()
    old_caps = {'providers': ['weixin']}
    new_caps = {
        'providers': ['weixin'],
        'capabilities': ['tool_declarations_v1'],
        'declared_tools': {'weixin': ['weixin_probe', 'weixin_chat_latest']},
    }
    lookup = Mock(side_effect=[
        [{**device('weixin'), 'capabilities_json': old_caps}],
        [{**device('weixin'), 'capabilities_json': new_caps}],
    ])
    monkeypatch.setattr('src.local_tools.repository.list_devices', lookup)
    await tools.prime_local_tools(IDENTITY)
    assert 'weixin_chat_latest' not in names(tools)
    assert catalog.is_tool_allowed_for_device(old_caps, 'weixin', 'weixin_name_resolve')
    assert not catalog.is_tool_allowed_for_device(old_caps, 'weixin', 'weixin_chat_latest')
    await tools.prime_local_tools(IDENTITY)
    assert 'weixin_chat_latest' in names(tools)
    assert 'weixin_name_resolve' not in names(tools)
    assert catalog.is_tool_allowed_for_device(new_caps, 'weixin', 'weixin_chat_latest')
    assert not catalog.is_tool_allowed_for_device(new_caps, 'weixin', 'weixin_history_read')


@pytest.mark.asyncio
async def test_weixin_chat_latest_proxy_only_dispatches_to_a_declaring_device(monkeypatch):
    from src.local_tools.proxy_tool import WeixinChatLatestTool

    tool = WeixinChatLatestTool()
    selected = {**device('weixin'), 'last_seen_at': datetime.now(timezone.utc)}
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=[selected]))
    dispatch = AsyncMock(return_value={'success': True})
    monkeypatch.setattr(tool, '_dispatch_and_wait', dispatch)
    args = dict(_trusted_tenant_id='tenant', _trusted_user_id='user', target_name='fixture contact')
    assert (await tool.execute(**args))['code'] == 'DEVICE_UNAVAILABLE'
    dispatch.assert_not_awaited()
    selected['capabilities_json'].update(
        capabilities=['tool_declarations_v1'], declared_tools={'weixin': ['weixin_chat_latest']})
    assert (await tool.execute(**args))['success']
    assert tool.invocation_provider_key == 'weixin'
    dispatch.assert_awaited_once_with('tenant', 'user', None, selected, {'target_name': 'fixture contact'}, None)


@pytest.mark.asyncio
async def test_metadata_without_actor_does_not_query_devices(monkeypatch):
    tools = tool_catalog()
    lookup = Mock()
    monkeypatch.setattr('src.local_tools.repository.list_devices', lookup)
    await tools.prime_local_tools(SimpleNamespace(tenant_id=None, user_id=None))
    lookup.assert_not_called()
    assert 'wecom_read_sessions' not in names(tools)


@pytest.mark.asyncio
async def test_temporary_capability_query_error_does_not_kill_unrelated_agent_work(monkeypatch):
    tools = tool_catalog()
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(side_effect=RuntimeError('temporary')))
    await tools.prime_local_tools(IDENTITY)
    assert 'wecom_read_sessions' not in names(tools)
    assert '可用性未知' in tools._collect_tool_usage_guides()
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=[]))
    await tools.prime_local_tools(IDENTITY)
    assert '可用性未知' not in tools._collect_tool_usage_guides()


@pytest.mark.asyncio
async def test_new_catalog_provider_uses_same_assembly_and_visibility_path(monkeypatch):
    from src.local_tools.proxy_tool import LocalToolProxyTool
    class ExampleTool(LocalToolProxyTool):
        name = 'example_business_read'
        provider_key = 'example'
    monkeypatch.setitem(catalog.TRUSTED_PROVIDERS, 'example', {
        'provider_id': 'example.provider', 'tools': ['example_business_read']})
    monkeypatch.setattr('src.local_tools.proxy_tool.LOCAL_PROXY_TOOL_CLASSES', (ExampleTool,))
    tools = tool_catalog()
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=[device('example')]))
    await tools.prime_local_tools(IDENTITY)
    assert 'example_business_read' in names(tools)


@pytest.mark.asyncio
async def test_child_refresh_reuses_existing_domain_pin_without_rebinding_other_providers():
    from src.services.agent_runner.runtime.executor import RuntimeExecution
    from src.wecom_conversation.wecom_device_binding import RESOURCE
    identity = vars(IDENTITY)
    root = SimpleNamespace(durable_owner=True, attempt=SimpleNamespace(runner_id='root'),
        envelope={'execution': {'execution_id': 'root', 'identity': identity, 'resources': {
            RESOURCE: {'version': 2, 'runner_id': 'root', 'identity': identity, 'device_id': 'original'}}}})
    execution = object.__new__(RuntimeExecution)
    execution.control = SimpleNamespace(parent_control=root)
    execution.identity = IDENTITY
    execution.catalog = SimpleNamespace(prime_local_tools=AsyncMock())
    await execution._prime_local_tools()
    execution.catalog.prime_local_tools.assert_awaited_once_with(
        IDENTITY, {'wecom': 'original'}, include_runtime_plugins=True, allow_unselected_providers={'wecom'})


@pytest.mark.asyncio
async def test_server_only_upgrade_keeps_boss_visible_for_old_provider_id(monkeypatch):
    tools = tool_catalog()
    legacy = {**device('unused'), 'capabilities_json': {'provider_id': 'ai.aidwork.boss-recruiting'}}
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=[legacy]))
    await tools.prime_local_tools(IDENTITY)
    assert set(catalog.agent_tools('boss-recruiting')) <= names(tools)
    assert 'wecom_read_sessions' not in names(tools)


@pytest.mark.asyncio
@pytest.mark.parametrize('devices', [[], [device('wecom')], [
    {**device('unused'), 'capabilities_json': {}}]])
async def test_explicit_legacy_profile_tools_survive_missing_capability_metadata(monkeypatch, devices):
    tools = tool_catalog(config(['boss_filter', 'boss_send_to', 'boss_read_chat', 'boss_jobs_list'],
                                excluded=['boss_filter']))
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=devices))
    await tools.prime_local_tools(IDENTITY)
    assert names(tools) == {'boss_send_to', 'boss_read_chat', 'boss_jobs_list'}
    assert not tools.tool_registry.has_tool('boss_filter')


@pytest.mark.asyncio
async def test_production_execution_uses_real_recruiting_profile_for_legacy_visibility(monkeypatch, tmp_path):
    from pathlib import Path
    from src.core.agent_engine.contracts import Identity
    from src.core.skill_registry import SkillRegistry
    from src.services.agent_runner.runtime.executor import RuntimeExecution
    from src.services.agent_runner.runtime.profile import RuntimeResources
    from src.subagents.loader import SubagentLoader
    profile = SubagentLoader().parse_subagent_md(
        Path(__file__).resolve().parents[3] / 'subagents/recruiting-operator/SUBAGENT.md')
    # Keep the production profile/assembly path, without initializing unrelated
    # tenant skill tables during this device-visibility regression.
    empty_skills = SkillRegistry()
    monkeypatch.setattr('src.services.agent_runner.runtime.profile.cached_skill_registry',
                        lambda allowed: empty_skills)
    resources = RuntimeResources(is_master=False, subagent_config=profile,
        tenant_id='tenant', user_id='user', session_id='session', resource_directory=tmp_path)
    runtime = RuntimeExecution(resources, Identity('tenant', 'user', 'session'))
    monkeypatch.setattr('src.local_tools.repository.list_devices', Mock(return_value=[]))
    await runtime._prime_local_tools()
    # 牛人主动三件（boss_inbound_scan / boss_inbound_read / boss_inbound_reply）已入静态目录、
    # 随 main 档案可执行（durable 链路），生产 recruiting-operator 白名单按计划 Phase 4.1 才开放
    # （plan-boss-inbound-greeting.md）；开放前在此显式豁免，Phase 4 移除豁免恢复全量。
    assert (set(catalog.agent_tools('boss-recruiting'))
            - {'boss_inbound_scan', 'boss_inbound_read', 'boss_inbound_reply'}) <= names(runtime.catalog)
    assert 'boss_overlay_inspect' not in names(runtime.catalog)
