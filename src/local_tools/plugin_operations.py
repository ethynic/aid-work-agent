"""Resolve product operation roles from the existing verified Runtime manifest."""

from dataclasses import dataclass

from src.config.settings import settings
from .catalog import declared_tools_for_device
from .plugin_manifests import MANIFEST_DIGESTS, load_device_tools


OPERATION_ROLE = 'operation_role'


class PluginOperationUnavailable(RuntimeError):
    """The current device cannot provide the required version of an operation."""


@dataclass(frozen=True)
class PluginOperation:
    provider: str
    role: str
    definition: dict
    digest: str

    @property
    def tool_name(self):
        return self.definition['name']

    def bind(self, evidence=None):
        return {**(evidence or {}), OPERATION_ROLE: self.role, 'plugin_manifest_digest': self.digest}


def operation_role(definition):
    entry = definition.get('operation')
    if not isinstance(entry, dict) or type(entry.get('version')) is not int or entry['version'] != 1:
        return None
    role = entry.get('role')
    return role if isinstance(role, str) and role else None


def operation_ref(invocation):
    evidence = invocation.get('business_ref')
    return evidence.get(OPERATION_ROLE) if isinstance(evidence, dict) else None


def operation_grant(provider, role):
    return f'operation:{provider}:{role}'


def device_operations(device, provider):
    capabilities = (device or {}).get('capabilities_json') or {}
    declared = declared_tools_for_device(capabilities) or {}
    loaded = load_device_tools(settings.agent_runner.plugin_trust_roots, capabilities,
                               {provider: declared.get(provider)}, metadata=True)
    if not loaded:
        return {}
    digest = capabilities[MANIFEST_DIGESTS][provider]
    result, duplicate_roles = {}, set()
    for _, definition in loaded:
        role = operation_role(definition)
        if role is None:
            continue
        if role in result:
            duplicate_roles.add(role)
        result[role] = PluginOperation(provider, role, definition, digest)
    for role in duplicate_roles:
        del result[role]
    return result


def require_operation(device, provider, role):
    operation = device_operations(device, provider).get(role)
    if operation is None:
        raise PluginOperationUnavailable(role)
    return operation


def signed_agent_definition(definition, allowed=(), excluded=(), *, unrestricted=True, provider=None):
    """The signed Agent definition can narrow the native MCP input surface."""
    agent = definition.get('agent')
    if not isinstance(agent, dict):
        return None
    description, schema = agent.get('description'), agent.get('inputSchema')
    if not isinstance(description, str) or not description.strip() or not isinstance(schema, dict) or schema.get('type') != 'object':
        return None
    aliases = agent.get('aliases', ())
    if not isinstance(aliases, (list, tuple)) or any(not isinstance(alias, str) or not alias for alias in aliases):
        return None
    names = {definition['name'], *aliases}
    if provider and (role := operation_role(definition)):
        names.add(operation_grant(provider, role))
    if (not unrestricted and not names.intersection(allowed)) or names.intersection(excluded):
        return None
    return {**definition, 'description': description, 'inputSchema': schema}
