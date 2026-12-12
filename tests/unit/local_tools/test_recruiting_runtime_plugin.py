"""The built-in recruiting profile gets one signed provider, never a tool-name wildcard."""

from datetime import datetime, timezone
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.config.settings import settings
from src.core.agent_engine.contracts import AgentMode, Identity
from src.core.skill_loader import SkillLoader
from src.core.skill_registry import SkillRegistry
from src.local_tools import repository
from src.local_tools.lifecycle import local_operation_scope
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, VERIFIED_MANIFESTS, sync_plugin_manifests
from src.local_tools.plugin_tool import RuntimePluginTool
from src.models.subagent import SubagentConfig
from src.services.agent_runner.runtime.executor import CompatibilityControl, RuntimeExecution
from src.services.agent_runner.runtime.profile import RuntimeResources
from src.subagents.registry import SubagentRegistry
from src.subagents.tenant_resolver import resolve_tenant_config
from src.tools.context import ExecutionContextFactory
from tests.fixtures.runtime_plugin_registry import definition, signed_registry


pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
ROOT = Path(__file__).resolve().parents[3]
PROFILE = 'recruiting-operator'
PROVIDER = 'zhaopin-recruiting'
SKILL = 'zhaopin-recruiting'
ACTOR = Identity('t', 'user', 'session')


@pytest.fixture
def recruitment(tmp_path, monkeypatch):
    registry = SubagentRegistry(ROOT / 'subagents')
    builtin = registry.get(PROFILE)
    device = {'id': str(uuid4()), 'selected': True, 'status': 'active',
              'last_seen_at': datetime.now(timezone.utc), 'capabilities_json': {}}
    monkeypatch.setattr(repository, 'list_devices', lambda tenant, user: [device])
    trust = str(tmp_path / 'trust-roots.json')
    monkeypatch.setattr(settings.agent_runner, 'plugin_trust_roots', trust)

    def install(name, provider=PROVIDER, *, declared=True):
        tool = definition('role_ref', '合成招聘能力', name=name)
        signed = signed_registry(tmp_path, provider=provider)(tool)
        report = {'providers': ['boss-recruiting', provider], 'capabilities': ['tool_declarations_v1'],
                  'declared_tools': {provider: [name] if declared else []},
                  MANIFEST_DIGESTS: {provider: signed['envelope']['manifest_digest']}}
        device['capabilities_json'], _ = sync_plugin_manifests(trust, device['id'], report, None, {provider: signed})

    loader = SkillLoader(ROOT / 'src/skills', include={SKILL}, run_init=False)

    def skills(allowed):
        result = SkillRegistry()
        result.load_from_sources(loader, [], {}, allowed=allowed)
        return result

    monkeypatch.setattr('src.services.agent_runner.runtime.profile.cached_skill_registry', skills)
    monkeypatch.setattr('src.services.agent_runner.runtime.profile.cached_builtin_subagent_registry', lambda _: registry)

    async def activate(config=builtin, *, durable=True, identity=ACTOR, mode=AgentMode.STANDALONE):
        resources = RuntimeResources(mode=mode, subagent_config=config, tenant_id='t', user_id=identity.user_id,
                                     session_id='session', resource_directory=tmp_path, source=identity.source)
        control = CompatibilityControl()
        control.durable_owner = durable
        runtime = RuntimeExecution(resources, identity, control=control)
        await runtime._prime_local_tools()
        return runtime

    return registry, device, install, activate


async def test_recruiting_uses_verified_schema_and_preserves_partial_receipt(recruitment, monkeypatch):
    registry, device, install, activate = recruitment
    original = registry.get(PROFILE).model_dump(mode='json')
    runtime = await activate()
    assert runtime.resources.tool_registry.has_tool('boss_list_jobs')
    assert not runtime.catalog.runtime_plugin_bindings()
    install('brand_new_listing')
    await runtime._prime_local_tools()
    tool = runtime.resources.tool_registry.get_tool('brand_new_listing')
    assert isinstance(tool, RuntimePluginTool)
    assert tool.parameters_schema == definition('role_ref')['inputSchema']
    invocation = {'id':'test', 'tenant_id':'t', 'effect':'none', 'state':'failed', 'error_code':'PARTIAL_RESULT',
                  'result_json':{'message':'已读一份', 'data':{'remaining':2,'next_cursor':'C'}}}
    monkeypatch.setattr(repository, 'get_invocation', lambda *args: invocation)
    monkeypatch.setattr(repository, 'list_events', lambda *args: [])
    bind = AsyncMock(return_value=invocation)
    owner = SimpleNamespace(saved_phase=AsyncMock(return_value=None), bind_invocation=bind)
    context = ExecutionContextFactory.for_agent_call(tenant_id='t', user_id='user', session_id='session', channel='chat')

    async def call():
        with local_operation_scope(owner):
            return await runtime.resources.tool_executor.execute(tool.name, {'role_ref':'J'}, context=context)

    result = await call()
    assert result['code'] == 'PARTIAL_RESULT' and result['data'] == invocation['result_json']['data']
    request = bind.await_args.kwargs
    assert request['provider_key'] == PROVIDER and request['device']['id'] == device['id']
    assert request['plugin_manifest_digest'] == device['capabilities_json'][MANIFEST_DIGESTS][PROVIDER]
    device['selected'] = False
    assert (await call())['code'] == 'DEVICE_UNAVAILABLE'
    bind.assert_awaited_once()
    device['selected'] = True
    install('renamed_without_prefix')
    await runtime._prime_local_tools()
    assert set(runtime.catalog.runtime_plugin_bindings()) == {'renamed_without_prefix'}
    assert not runtime.resources.tool_registry.has_tool('brand_new_listing')
    install('renamed_without_prefix',declared=False)
    await runtime._prime_local_tools()
    assert not runtime.catalog.runtime_plugin_bindings()
    assert registry.get(PROFILE).model_dump(mode='json') == original


async def test_builtin_grant_is_inherited_but_not_forged_by_names_db_or_channel(recruitment, monkeypatch, tmp_path):
    registry, device, install, activate = recruitment
    install('observe_only')
    monkeypatch.setattr('src.db.tenant_agent_instance_db.TenantAgentInstanceDB.get',
                        lambda *args: {'base_agent_id':PROFILE,'agent_id':'copy','status':'active','description':'团队招聘'})
    instance = resolve_tenant_config(registry,'t','copy')
    inherited = await activate(instance, mode=AgentMode.SUBAGENT)
    assert set(inherited.catalog.runtime_plugin_bindings()) == {'observe_only'}
    forged = SubagentConfig(**{**registry.get(PROFILE).model_dump(), 'from_db':True,
                              'tools':{'runtime_plugin':PROVIDER}, '_runtime_plugin':{'provider':PROVIDER}})
    copytree(ROOT / 'subagents' / PROFILE, tmp_path / 'untrusted' / PROFILE)
    copied = SubagentRegistry(tmp_path / 'untrusted').get(PROFILE)
    assert copied is not None
    for runtime in (await activate(forged), await activate(copied), await activate(None, mode=AgentMode.MASTER),
                    await activate(durable=False), await activate(identity=Identity('t',None,'session')),
                    await activate(identity=Identity('t','user','session','scheduled')),
                    await activate(identity=Identity('t','user','session','chat','channel'))):
        assert not runtime.catalog.runtime_plugin_bindings()
    device['capabilities_json'][VERIFIED_MANIFESTS][PROVIDER]['manifest'] += 'invalid'
    assert not (await activate()).catalog.runtime_plugin_bindings()
    install('unrelated',provider='browser')
    assert not (await activate()).catalog.runtime_plugin_bindings()
    custom = SubagentConfig(name='单独授权',dir_name='custom',tools={'allow_local_runtime_tools':True})
    assert set((await activate(custom)).catalog.runtime_plugin_bindings()) == {'unrelated'}


async def test_delegation_scope_and_real_use_skill_without_plugin(recruitment, monkeypatch):
    registry, _, _, activate = recruitment
    assert '智联招聘' in registry.get_delegation_tool_definition([PROFILE])['description']
    assert '智联招聘' in registry.get_descriptions([PROFILE])
    master = await activate(None, mode=AgentMode.MASTER)
    monkeypatch.setattr(master.visibility, '_available', [PROFILE])
    monkeypatch.setattr(master.prompt_sources, '_resolve_reply_style', lambda user: None)
    master_text = master.prompt_sources._build_system_prompt()
    assert any(PROFILE in line and '智联招聘' in line for line in master_text.splitlines())
    runtime = await activate()
    prompts = runtime.prompt_sources
    monkeypatch.setattr(prompts, '_resolve_reply_style', lambda user: None)
    monkeypatch.setattr(prompts, '_load_extra_md', lambda: '')
    monkeypatch.setattr(prompts, '_load_knowledge_sources', lambda: [])
    monkeypatch.setattr(prompts, '_load_template_files', lambda: [])
    text = prompts._build_system_prompt()
    assert '智联招聘' in prompts._build_scope_rule()
    assert '只能使用上方声明的 boss_* 与 wecom_*' not in text
    assert 'boss_resume_batch' in text and SKILL in text
    guide = await runtime.resources._tool_controls.get('use_skill').execute(skill=SKILL)
    assert guide['success']
    assert 'PARTIAL_RESULT' in guide['content'] and 'effect=unknown' in guide['content']
