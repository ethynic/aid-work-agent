from __future__ import annotations
import asyncio
from collections import Counter
from typing import List, Dict, Any
from loguru import logger
from src.core.agent_engine.contracts import AgentMode

class ToolCatalog:
    def __init__(self, mode, registry, controls, visibility, skill_registry=None, supports_sleep=False,
                 configured_tools=(), *, allow_local_runtime_tools=False, excluded_tools=(),
                 product_providers=None, inherit_product_tools=False):
        self.mode, self.tool_registry, self._tool_controls = mode, registry, controls
        self._get_available_subagents = visibility.available if visibility is not None else None
        self.skill_registry = skill_registry
        self.supports_sleep = supports_sleep
        # None is unknown availability, not a new authorization decision.
        self._device_tools = None
        self._capability_lookup_failed = False
        from src.local_tools.catalog import expand_agent_aliases
        self._configured_tools = set(expand_agent_aliases(configured_tools))
        self._allow_local_runtime_tools = allow_local_runtime_tools
        self._excluded_tools = set(expand_agent_aliases(excluded_tools))
        self._plugin_tools = set()
        self._product_providers = product_providers or {}
        self._inherit_product_tools = inherit_product_tools
        self._hide_legacy_device_tools = False

    async def prime_local_tools(self, identity, provider_devices=None, *, include_runtime_plugins=False,
                                allow_unselected_providers=(), request_data=None):
        """Refresh once per activation, using only the actor's reported capabilities."""
        from src.local_tools import catalog, repository
        self._hide_legacy_device_tools = any(
            restrict(identity, request_data) for policy in self._product_providers.values()
            if (restrict := policy.get('hide_legacy_device_tools')))
        if self._plugin_tools:
            self.tool_registry.remove_many(self._plugin_tools)
            self._plugin_tools.clear()
        self._capability_lookup_failed = False
        if not identity.tenant_id or not identity.user_id:
            self._device_tools = set()
            return
        try:
            devices = await asyncio.to_thread(repository.list_devices, identity.tenant_id, identity.user_id)
        except Exception:
            # Visibility is advisory. Preserve executable definitions and let the
            # existing dispatch path report/recover transient device failures.
            logger.opt(exception=True).warning('本地工具能力查询暂时失败，沿原调用链报告设备状态')
            self._device_tools = None
            self._capability_lookup_failed = True
            return
        selected = next((d for d in devices if d.get('selected') and d.get('status') == 'active'), None)
        overrides = provider_devices or {}
        self._device_tools = set()
        for key in catalog.TRUSTED_PROVIDERS:
            device = selected
            if key in overrides:
                device = next((d for d in devices if str(d['id']) == overrides[key]
                               and d.get('status') == 'active'), None)
            if device and key in catalog.get_provider_keys_for_device(device.get('capabilities_json')):
                visible = catalog.agent_tools(key)
                if key == 'weixin':
                    declared = catalog.declared_tools_for_device(device.get('capabilities_json')) or {}
                    if catalog.WEIXIN_CHAT_LATEST not in declared.get(key, []):
                        visible = [name for name in visible if name != catalog.WEIXIN_CHAT_LATEST]
                self._device_tools.update(visible)
        from src.config.settings import settings
        root = settings.agent_runner.plugin_trust_roots
        if root:
            allow_unregistered = (include_runtime_plugins and self._allow_local_runtime_tools and
                                  identity.source == 'chat' and identity.session_kind == 'web')
            await self._load_plugin_tools(root, selected, devices, overrides,
                                          identity=identity, allow_unregistered=allow_unregistered,
                                          allow_unselected_providers=allow_unselected_providers,
                                          request_data=request_data)

    async def _load_plugin_tools(self, root, selected, devices, overrides, *, identity, allow_unregistered,
                                 allow_unselected_providers, request_data=None):
        from jsonschema.exceptions import SchemaError
        from src.local_tools.catalog import TRUSTED_PROVIDERS, WEIXIN_CONNECTION_CENTER_TOOLS, declared_tools_for_device
        from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, load_device_tools
        from src.local_tools.plugin_operations import operation_role, signed_agent_definition
        from src.local_tools.plugin_tool import RuntimePluginTool

        selected_id = str(selected['id']) if selected else None
        candidates = []
        for device in devices:
            device_id = str(device['id'])
            if device.get('status') != 'active' or (device_id != selected_id and device_id not in overrides.values()):
                continue
            capabilities = device.get('capabilities_json') or {}
            declared = {key: names for key, names in (declared_tools_for_device(capabilities) or {}).items()
                        if overrides.get(key, selected_id) == device_id
                        and (key in self._product_providers or allow_unregistered and device_id == selected_id)}
            for key, definition in await asyncio.to_thread(
                    load_device_tools, root, capabilities, declared, metadata=True):
                candidates.append((device_id, capabilities, key, definition))
        reserved = {name for provider in TRUSTED_PROVIDERS.values() for name in provider['tools']}
        counts = Counter(definition['name'] for _, _, _, definition in candidates)
        roles = Counter((provider, operation_role(definition)) for _, _, provider, definition in candidates)
        for device_id, capabilities, provider_key, definition in candidates:
            name = definition['name']
            if name == 'boss_followup_batch' or name in WEIXIN_CONNECTION_CENTER_TOOLS or name in self._excluded_tools:
                continue
            policy = self._product_providers.get(provider_key)
            if policy:
                role = operation_role(definition)
                if role is None or roles[provider_key, role] != 1:
                    continue
                if not policy['allows'](identity, role):
                    continue
                if (allows_request := policy.get('allows_request')) and not allows_request(identity, role, request_data):
                    continue
                unrestricted = self._inherit_product_tools or identity.source in policy['trusted_sources']
                definition = signed_agent_definition(definition, self._configured_tools,
                    self._excluded_tools, unrestricted=unrestricted, provider=provider_key)
                if definition is None:
                    continue
            elif definition.get('agent') is not None:
                definition = signed_agent_definition(definition)
                if definition is None:
                    continue
            if (counts[name] != 1 or name in reserved or self.tool_registry.has_tool(name)
                    or self._tool_controls.get(name) or name in {'use_skill', 'skill_complete'}):
                logger.warning('Runtime 插件工具名称冲突，provider={}, tool={}', provider_key, name)
                continue
            try:
                tool = RuntimePluginTool(device_id=device_id, provider_key=provider_key, definition=definition,
                    plugin_manifest_digest=capabilities[MANIFEST_DIGESTS][provider_key],
                    product_execution=policy['execute'] if policy else None,
                    result_transform=policy['result_transform'] if policy else None,
                    allow_unselected=provider_key in allow_unselected_providers)
            except SchemaError:
                logger.warning('Runtime 插件工具参数定义无效，provider={}, tool={}', provider_key, name)
                continue
            self.tool_registry.register(tool)
            self._plugin_tools.add(name)

    def runtime_plugin_bindings(self):
        return {name: self.tool_registry.get_tool(name).manifest_binding for name in self._plugin_tools}

    def product_tool_options(self):
        from src.local_tools.plugin_operations import operation_grant

        options = []
        for name in sorted(self._plugin_tools):
            tool = self.tool_registry.get_tool(name)
            if tool.provider_key in self._product_providers and tool.operation_role:
                options.append({'id': operation_grant(tool.provider_key, tool.operation_role),
                                'name': tool.display_name, 'description': tool.description})
        return options

    def _visible_definitions(self):
        from src.local_tools.catalog import TRUSTED_PROVIDERS, agent_tools, project_agent_definitions
        # Discovery adds capabilities; it must not hide an existing explicit
        # profile tool (including legacy tools with a cloud-only branch).
        available = None if self._device_tools is None else self._device_tools | self._configured_tools
        definitions = self.tool_registry.get_tool_definitions()
        if self._hide_legacy_device_tools:
            names = {name for key in TRUSTED_PROVIDERS for name in agent_tools(key)}
            definitions = [item for item in definitions if item['name'] not in names]
        return project_agent_definitions(definitions, available)

    def _get_tools(self) -> List[Dict[str, Any]]:
        """
        Get tool definitions from ToolRegistry + virtual tools + dynamic tools

        Schema 来源：每个工具类通过 Pydantic InputModel 或 parameters_schema 定义。
        MASTER：包含委派工具
        SUBAGENT / STANDALONE：不包含委派工具
        """
        # 1. 从 ToolRegistry 获取所有已注册工具的 schema
        tools = self._visible_definitions()

        available_subagents = None
        if self.mode == AgentMode.MASTER and self._get_available_subagents is not None:
            available_subagents = self._get_available_subagents()
        tools.extend(self._tool_controls.definitions(
            available_subagents=available_subagents
        ))
        if not self.supports_sleep:
            tools = [tool for tool in tools if tool.get('name')!='agent_sleep']

        # 同名工具定义只保留一份（Registry 与控制层重名时，DeepSeek 等提供商
        # 会以 400 "Tool names must be unique" 拒绝整个请求）
        seen = set()
        deduped = []
        for tool in tools:
            name = tool.get('name')
            if name in seen:
                logger.warning('工具定义重名已去重: {}', name)
                continue
            seen.add(name)
            deduped.append(tool)
        return deduped

    def _get_tool_display_name(self, tool_name: str, tool_args: Dict[str, Any]) -> str:
        """
        将工具名称转换为用户友好的显示名称

        优先从 ToolRegistry / 虚拟工具实例的 get_display_name() 获取。

        Args:
            tool_name: 原始工具名称
            tool_args: 工具参数

        Returns:
            用户友好的显示名称
        """
        # 1. 从 ToolRegistry 查找
        tool = self.tool_registry.get_tool(tool_name)
        if tool:
            return tool.get_display_name(tool_args or {})

        control_name = self._tool_controls.get_display_name(tool_name, tool_args or {})
        if control_name:
            return control_name

        # 4. Fallback
        return tool_name

    def _collect_tool_usage_guides(self) -> str:
        """
        从 ToolRegistry 和虚拟工具中收集 usage_guide，合并为系统提示词文本。
        仅包含 usage_guide 非空的工具。
        """
        # 从 ToolRegistry 收集注册工具的指南
        guides = '\n\n'.join(
            f"### {item['name']}\n{guide}"
            for item in self._visible_definitions()
            if (guide := self.tool_registry.get_tool(item['name']).get_usage_guide()))
        if self._capability_lookup_failed:
            guides += '\n\n本次Runtime设备能力查询暂时失败，可用性未知；本地工具调用沿原链路返回实际状态，可稍后重试。'

        control_guides = self._tool_controls.usage_guides()
        if control_guides:
            guides = f"{guides}\n\n{control_guides}" if guides else control_guides
        if self.supports_sleep:
            guides += '\n\n### agent_sleep\n'+self._tool_controls.get('agent_sleep').get_usage_guide()

        return guides
