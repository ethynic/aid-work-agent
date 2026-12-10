"""Freeze the target and account proof for the signed marketing send tool."""

import re
from uuid import UUID

from src.config.settings import settings
from src.local_tools.catalog import declared_tools_for_device
from src.local_tools.plugin_manifests import load_device_tools
from src.weixin_marketing.constants import (
    BINDING_EVIDENCE_NAMESPACE,
    BLOCK_KIND_IMAGE,
    BLOCK_KIND_LINK,
    BLOCK_TEXT_MAX_LENGTH,
    BUSINESS_KIND_BINDING_VERIFY,
    OPERATION_MESSAGE_SEND,
    PROVIDER_KEY,
    TOOL_WEIXIN_MARKETING_VERIFY_GROUP,
)


class SendTargetUnavailable(ValueError):
    pass


def _has_signed_send_bridge(capabilities):
    declared = declared_tools_for_device(capabilities) or {}
    if PROVIDER_KEY not in declared:
        return False  # Legacy direct-connect V2 keeps its original envelope.
    manifests = capabilities.get('provider_manifests')
    manifest = manifests.get(PROVIDER_KEY) if isinstance(manifests, dict) else None
    version = manifest.get('protocol_version') if isinstance(manifest, dict) else None
    if type(version) is int and version >= 2 and OPERATION_MESSAGE_SEND in declared[PROVIDER_KEY]:
        signed = load_device_tools(settings.agent_runner.plugin_trust_roots, capabilities,
                                   {PROVIDER_KEY: [OPERATION_MESSAGE_SEND]})
        for _, tool in signed:
            schema = tool['inputSchema']
            properties = schema.get('properties')
            required = schema.get('required')
            annotations = tool.get('annotations') or {}
            if (isinstance(annotations, dict) and annotations.get('readOnlyHint') is not True
                    and schema.get('type') == 'object' and schema.get('additionalProperties') is False
                    and isinstance(required, list) and len(required) == 2
                    and 'context' in required and 'signature' in required
                    and isinstance(properties, dict) and set(properties) == {'context', 'signature'}
                    and all(isinstance(field, dict) and field.get('type') == 'string'
                            for field in properties.values())):
                return True
    raise SendTargetUnavailable('所选设备不支持微信群定时推送，请安装配套 Runtime 和微信发送插件')


def send_target_on(cursor, binding, capabilities, blocks):
    if not _has_signed_send_bridge(capabilities):
        return None
    for block in blocks:
        if block['kind'] == BLOCK_KIND_IMAGE:
            raise SendTargetUnavailable('当前设备不支持推送图片，请移除图片内容后发布或发送')
        text = block['url'] if block['kind'] == BLOCK_KIND_LINK else block['text_content']
        if (not text.replace('\ufeff', '').strip() or len(text.encode('utf-16-le')) // 2 > BLOCK_TEXT_MAX_LENGTH
                or re.search(r'[\x00-\x1f\x7f-\x9f\u2028\u2029]', text)):
            raise SendTargetUnavailable('微信发送内容须在 500 个 UTF-16 代码单元以内，且不能包含控制字符或换行')

    evidence = (binding.get('identity_evidence_ref') or '').removeprefix(BINDING_EVIDENCE_NAMESPACE + ':')
    if evidence != binding.get('identity_evidence_ref'):
        try:
            invocation_id = str(UUID(evidence))
        except ValueError:
            pass
        else:
            cursor.execute('''SELECT result_json->'data' AS data FROM local_tool_invocations
                              WHERE id=%s AND tenant_id=%s AND user_id=%s AND device_id=%s
                                AND tool_name=%s AND business_kind=%s AND state='succeeded'
                                AND business_ref->>'binding_id'=%s''',
                           (invocation_id, binding['tenant_id'], binding['user_id'], str(binding['device_id']),
                            TOOL_WEIXIN_MARKETING_VERIFY_GROUP, BUSINESS_KIND_BINDING_VERIFY, str(binding['id'])))
            row = cursor.fetchone()
            data = row['data'] if row and isinstance(row['data'], dict) else {}
            fingerprint = data.get('account_fingerprint')
            if (isinstance(fingerprint, str) and re.fullmatch(r'[0-9a-f]{64}', fingerprint)
                    and data.get('target_type') == 'group' and data.get('target_name') == binding['label']):
                return {'target_name': binding['label'], 'account_fingerprint': fingerprint}
    raise SendTargetUnavailable('所选群缺少当前微信账号的核验证据，请重新绑定该群')
