"""Build signed declarations with ephemeral test keys. No external files are needed."""

import base64
import hashlib
import json

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


PROVIDER = 'sample-mcp'
TOOL = 'sample_mcp_action'


def definition(field, description='原生 MCP 工具描述', *, name=TOOL):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': {field: {'type': 'string'}},
        'required': [field], 'additionalProperties': False,
    }}


def signed_registry(root, provider=None):
    if provider is None:
        provider = PROVIDER
    key = Ed25519PrivateKey.generate()
    provider_id = f'ai.aidwork.{provider}'

    def write(path, payload):
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf8')

    write(root / 'trust-roots.json', {'schemaVersion': 1, 'profile': 'production', 'roots': [{
        'key_id': 'publisher', 'providers': [provider_id],
        'public_key': key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode('ascii'),
    }]})

    def sign(*tools, declared=None, agent=None, operations=None):
        manifest = {'manifest_version': 1, 'provider_id': provider_id, 'provider_version': '1.0.0',
                    'protocol': 'mcp', 'transport': 'stdio', 'execution_target': 'local_required',
                    'tools': list(tools), 'tool_declaration': {'version': 1, 'tools': [
                        {'name': tool['name'],
                         **({'agent': agent[tool['name']]} if agent and tool['name'] in agent else {}),
                         **({'operation': operations[tool['name']]}
                            if operations and tool['name'] in operations else {})}
                        for tool in tools if declared is None or tool['name'] in declared]}}
        envelope = {'envelope_version': 1, 'package_format': 'zip', 'signature_algorithm': 'Ed25519',
                    'publisher_key_id': 'publisher', 'provider_id': provider_id, 'provider_version': '1.0.0',
                    'manifest_digest': f'sha256:{hashlib.sha256(rfc8785.dumps(manifest)).hexdigest()}'}
        envelope['signature'] = 'base64:' + base64.b64encode(key.sign(rfc8785.dumps(envelope))).decode('ascii')
        return {'envelope': envelope, 'manifest': manifest}

    return sign


def signed_operation_manifest(root, roles, read_only=(), parallel=()):
    from src.local_tools.plugin_manifests import MANIFEST_DIGESTS
    from src.wecom_conversation.operations import PROVIDER

    tools = [{'name': name, 'description': 'Fixture tool', 'inputSchema': {'type': 'object'},
              'annotations': {'readOnlyHint': role in read_only}} for name, role in roles.items()]
    manifest = signed_registry(root, provider=PROVIDER)(*tools,
        operations={name: {'role': role, 'version': 1} for name, role in roles.items()})
    reported = {'providers': [PROVIDER], 'capabilities': ['tool_declarations_v1'],
                'declared_tools': {PROVIDER: list(roles)},
                MANIFEST_DIGESTS: {PROVIDER: manifest['envelope']['manifest_digest']}}
    if parallel:
        reported['parallel_tools'] = {PROVIDER: list(parallel)}
    return str(root / 'trust-roots.json'), reported, {PROVIDER: manifest}


def signed_operation_capabilities(root, device_id, roles, read_only=(), parallel=()):
    """Build the verified capability row expected after the existing heartbeat."""
    from src.local_tools.plugin_manifests import sync_plugin_manifests

    trust_roots, reported, manifests = signed_operation_manifest(root, roles, read_only=read_only, parallel=parallel)
    capabilities, missing = sync_plugin_manifests(trust_roots, device_id, reported, None, manifests)
    assert not missing
    return trust_roots, capabilities
