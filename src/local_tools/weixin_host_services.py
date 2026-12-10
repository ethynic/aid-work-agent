"""Recognize the signed WeChat release that requires Runtime-local backend forwarding."""

from src.local_tools.catalog import WEIXIN_FRIEND_ADD, WEIXIN_GROUP_RANGE_SUMMARY, WEIXIN_SUMMARY_TOOLS, declared_tools_for_device
from src.local_tools.plugin_manifests import load_device_tools

CAPABILITY = 'weixin_host_services_v1'
ERROR_CODE = 'WEIXIN_HOST_SERVICES_UNAVAILABLE'
ERROR_MESSAGE = '此微信插件需要新版 Runtime 才能进行群聊总结或提交好友申请，请更新 Runtime。'
TOOLS = sorted(WEIXIN_SUMMARY_TOOLS | {WEIXIN_FRIEND_ADD})
_RANGE_REQUIRED = {'target_name', 'start_at', 'end_at'}


def _is_host_service_release(tools):
    for provider, tool in tools:
        if provider != 'weixin' or tool.get('name') != WEIXIN_GROUP_RANGE_SUMMARY:
            continue
        schema = tool.get('inputSchema') or {}
        required = schema.get('required')
        properties = schema.get('properties')
        return (schema.get('type') == 'object' and schema.get('additionalProperties', False) is False
                and isinstance(required, list) and len(required) == len(_RANGE_REQUIRED)
                and all(name in required for name in _RANGE_REQUIRED)
                and isinstance(properties, dict) and _RANGE_REQUIRED <= set(properties)
                and set(properties) <= _RANGE_REQUIRED | {'allow_open_group'}
                and all(isinstance(properties[name], dict) and properties[name].get('type') == 'string'
                        for name in _RANGE_REQUIRED))
    return False


def unavailable(capabilities, signed_tools=None, *, trust_roots=None):
    reported = capabilities.get('capabilities') if isinstance(capabilities, dict) else None
    if isinstance(reported, list) and CAPABILITY in reported:
        return False
    if signed_tools is None:
        declared = (declared_tools_for_device(capabilities) or {}).get('weixin', ())
        if WEIXIN_GROUP_RANGE_SUMMARY not in declared:
            return False
        from src.config.settings import settings

        path = settings.agent_runner.plugin_trust_roots if trust_roots is None else trust_roots
        signed_tools = load_device_tools(path, capabilities, {'weixin': [WEIXIN_GROUP_RANGE_SUMMARY]})
    return _is_host_service_release(signed_tools)
