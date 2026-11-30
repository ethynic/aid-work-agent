"""Select one tenant app for a personal task notification and pin the delivery."""
import json
from dataclasses import dataclass, field
from datetime import datetime


# Dict order resolves ties across enabled channels.
APP_CHANNEL_TYPES = {
    'wecom_app': 'wecom',
    'feishu_app': 'feishu',
    'dingtalk_app': 'dingtalk',
}
APP_TASK_EVENTS = ('task.completed', 'task.failed', 'task.waiting_input')


@dataclass(frozen=True)
class AppRoute:
    config_id: str
    provider: str
    usage: str
    profile_id: str
    created_at: datetime
    updated_at: datetime
    credentials: object = field(repr=False)

    def snapshot(self):
        return {'config_id': self.config_id, 'usage': self.usage,
                'app': self.credentials.app_identity}


def _credentials(tenant_id, channel, config):
    if channel in ('wecom', 'wecom_app_notify'):
        from .wecom_app import _credentials_from_channel_config

        if channel == 'wecom_app_notify':
            from src.wechat_mp.config_codec import decrypt_sensitive_fields

            return _credentials_from_channel_config(
                tenant_id, decrypt_sensitive_fields(config), 'agentid')
        return _credentials_from_channel_config(tenant_id, config, 'agent_id')
    if channel == 'feishu':
        from .feishu_app import _credentials_from_channel_config
    else:
        from .dingtalk_app import _credentials_from_channel_config
    return _credentials_from_channel_config(tenant_id, config)


def tenant_apps(cursor, tenant_id, providers):
    if not tenant_id or not providers:
        return []
    channel_types = {APP_CHANNEL_TYPES[provider]: provider for provider in providers}
    if 'wecom_app' in providers:
        channel_types['wecom_app_notify'] = 'wecom_app'
    cursor.execute('''SELECT config_id,channel_type,config,subagent_type,
        created_at::timestamptz AS created_at,updated_at::timestamptz AS updated_at
        FROM tenant_channel_configs WHERE tenant_id=%s AND channel_type=ANY(%s) ORDER BY id DESC''',
        (tenant_id, list(channel_types)))
    apps = []
    for row in cursor.fetchall():
        channel = row['channel_type']
        config = json.loads(row['config'] or '{}')
        usage = 'legacy' if channel == 'wecom_app_notify' else config.get('notify_usage')
        if usage not in ('both', 'notify_only', 'legacy'):
            continue
        credentials = _credentials(tenant_id, channel, config)
        if credentials is not None:
            apps.append(AppRoute(row['config_id'], channel_types[channel], usage,
                                 row['subagent_type'] or 'main', row['created_at'], row['updated_at'],
                                 credentials))
    return apps


def _original_app(apps, target):
    # Old targets do not carry their source. Only configurations that were present at
    # binding time can be used to infer it. The old binding resolver preferred legacy WeCom.
    candidates = [app for app in apps if app.provider == target['provider']
                  and app.created_at and target['enabled_since']
                  and app.created_at <= target['enabled_since']]
    return next((app for app in candidates if app.usage == 'legacy'),
                candidates[0] if candidates else None)


def _recipient(cursor, apps, app, target, configuration):
    """Build transient send data. Phone verification is done by the adapter outside DB locks."""
    bound_app = configuration.get('binding_app')
    origin = (next((item for item in apps if item.provider == app.provider
                    and item.credentials.app_identity == bound_app), None)
              if bound_app else _original_app(apps, target))
    identity = app.credentials.app_identity
    # Historical WeCom and DingTalk member IDs can repeat across organizations.
    # A surviving configuration does not prove which organization issued the ID.
    if (not bound_app and app.provider == 'feishu_app' and origin and origin.updated_at
            and origin.updated_at <= target['enabled_since']):
        bound_app = origin.credentials.app_identity
    result = {
        **configuration,
        '_app_credentials': app.credentials,
        '_app_not_binding_source': bound_app != identity,
    }
    if bound_app == identity and (configuration.get('binding_app') or origin.config_id == app.config_id):
        return result
    if app.provider == 'wecom_app' and configuration.get('binding_app'):
        # WeCom UserID is scoped to a corporation, including OAuth bindings without a phone.
        return result if bound_app.rsplit('/', 1)[0] == app.credentials.corp_id else None

    if origin is None:
        return None
    cursor.execute('SELECT phone FROM users WHERE user_id=%s', (target['recipient_user_id'],))
    user = cursor.fetchone()
    phone = (user or {}).get('phone')
    if not phone:
        return None
    # Prove that the phone still matches the stored recipient before doing any
    # directory lookup in a different application namespace.
    result['_app_origin_credentials'] = origin.credentials
    result['_app_lookup_phone'] = phone
    return result


def eligible_apps(cursor, apps, resource, targets, configurations, *, candidates=None):
    by_provider = {target['provider']: target for target in targets}
    candidates = apps if candidates is None else candidates
    for usage in ('both', 'notify_only', 'legacy'):
        for provider in APP_CHANNEL_TYPES:
            target = by_provider.get(provider)
            if target is None:
                continue
            for app in candidates:
                if app.provider != provider or app.usage != usage:
                    continue
                if usage == 'both' and app.profile_id != resource['profile_id']:
                    continue
                configuration = _recipient(cursor, apps, app, target, configurations[target['target_id']])
                if configuration is not None:
                    yield app, target, configuration
