"""Personal enterprise app delivery with the isolated PostgreSQL schema."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config.settings import NotificationsConfig, settings
from src.core.agent_engine.contracts import Identity
from src.notifications.api import create_router
from src.notifications.contracts import (
    AdapterRegistry, DingtalkAppTargetRegistration, FeishuAppTargetRegistration,
    NotificationError, PreferenceRequest,
    SendResult, Subject, WecomAppTargetRegistration,
)
from src.notifications.dingtalk_app import DingTalkAppAdapter
from src.notifications.feishu_app import FeishuAppAdapter
from src.notifications.repository import NotificationRepository, unprotect
from src.notifications.wecom_app import WecomAppAdapter
from src.saas.db import channel_config_db as channels
from src.services.agent_runner.contracts import Principal, RunnerSubmit
from src.services.agent_runner.control_contracts import RunnerControl
from src.services.agent_runner.control_repository import ControlRepository
from src.services.agent_runner.execution_repository import ExecutionRepository
from src.services.agent_runner.ownership import Attempt
from src.services.agent_runner.recovery_repository import RecoveryRepository
from src.services.agent_runner.repository import RunnerRepository

from .test_notifications import terminal


pytestmark = pytest.mark.integration


@pytest.fixture
def enterprise_repo(service_database, actors, monkeypatch):
    config = NotificationsConfig()
    monkeypatch.setattr(settings, 'notifications', config)
    monkeypatch.setattr(settings.app, 'public_base_url', 'https://console.example.test')
    monkeypatch.setattr(channels, 'get_db_connection', service_database.connect)
    repo = NotificationRepository(
        config, AdapterRegistry([WecomAppAdapter(), FeishuAppAdapter(), DingTalkAppAdapter()]),
        service_database.connect)
    repo.assert_schema()
    yield repo
    with service_database.connect() as conn, conn.cursor() as cursor:
        recipients = [actor.user_id for actor in actors.values()]
        cursor.execute('''DELETE FROM notification_deliveries WHERE notification_id IN (
            SELECT notification_id FROM notification_messages WHERE recipient_user_id=ANY(%s))''',
            (recipients,))
        for table in ('notification_messages', 'notification_preferences', 'notification_targets'):
            cursor.execute(f'DELETE FROM {table} WHERE recipient_user_id=ANY(%s)', (recipients,))
        cursor.execute('DELETE FROM tenant_channel_configs WHERE tenant_id=ANY(%s)',
                       (list({actor.tenant_id for actor in actors.values() if actor.tenant_id}),))


def wecom(tenant, app_id, usage, profile=None, *, corp='corp-fixture'):
    return channels.ChannelConfigDB.create(
        tenant, 'wecom', {'corp_id': corp, 'agent_id': app_id, 'secret': 'fixture-secret',
                          'notify_usage': usage}, subagent_type=profile)['config_id']


def feishu(tenant, app_id, usage, profile=None):
    return channels.ChannelConfigDB.create(
        tenant, 'feishu', {'app_id': app_id, 'app_secret': 'fixture-secret', 'notify_usage': usage},
        subagent_type=profile)['config_id']


def subscribe(repo, actor, registration, *, enabled=True):
    subject = Subject(actor.user_id, actor.tenant_id)
    target = repo.register_target(subject, registration, identity_preverified=True)
    repo.set_preference(subject, PreferenceRequest(
        category='task', channel=registration.channel, provider=registration.provider, enabled=enabled))
    return target['target_id']


def wecom_target(repo, actor, app_identity='corp-fixture/1000001', *, enabled=True):
    return subscribe(repo, actor, WecomAppTargetRegistration(
        installation_ref='wecom-fixture-' + actor.user_id,
        configuration={'wecom_userid': 'employee', 'tenant_id': actor.tenant_id,
                       'binding_app': app_identity}), enabled=enabled)


def feishu_target(repo, actor, app_identity):
    return subscribe(repo, actor, FeishuAppTargetRegistration(
        installation_ref='feishu-fixture-' + actor.user_id,
        configuration={'feishu_open_id': 'ou_11111111111111111111111111111111', 'tenant_id': actor.tenant_id,
                       'binding_app': app_identity}))


def notification_client(repo, actor):
    app = FastAPI()
    app.include_router(create_router(config=repo.config, repository=repo,
                                     user_loader=lambda _: {'user_id': actor.user_id, 'role': 'user',
                                                            'tenant_id': actor.tenant_id}))
    return TestClient(app)


@pytest.mark.parametrize('channel_type,generic_config', [
    ('wecom', {'corp_id': 'corp-fixture', 'agent_id': 1000001, 'secret': 'fixture-secret'}),
    ('feishu', {'app_id': 'cli_generic', 'app_secret': 'fixture-secret'}),
    ('dingtalk', {'app_key': 'ding_generic', 'app_secret': 'fixture-secret', 'agent_id': 1000001}),
])
def test_default_app_prefers_the_generic_configuration_regardless_of_creation_order(
        enterprise_repo, actors, channel_type, generic_config):
    tenant = actors['a'].tenant_id
    create = channels.ChannelConfigDB.create
    get_default = getattr(channels.ChannelConfigDB, f'get_latest_{channel_type}_notify_usage_decrypted')

    generic = create(tenant, channel_type, dict(generic_config, notify_usage='notify_only'))
    create(tenant, channel_type, dict(generic_config, notify_usage='both'), subagent_type='another-agent')
    latest = create(tenant, channel_type, dict(generic_config, notify_usage='both'), subagent_type='last-agent')
    assert get_default(tenant)['config_id'] == generic['config_id']

    assert channels.ChannelConfigDB.delete(generic['config_id'])
    assert get_default(tenant)['config_id'] == latest['config_id']


def test_wecom_generic_app_can_bind_and_notify_a_user_outside_the_latest_agent_app(
        enterprise_repo, actors, service_database, monkeypatch):
    actor = actors['a']
    generic = wecom(actor.tenant_id, 1000001, 'notify_only')
    wecom(actor.tenant_id, 1000002, 'both', 'other-agent')
    service_database.rows('UPDATE users SET phone=%s WHERE user_id=%s',
                          ('13800000000', actor.user_id))

    class Directory:
        def __init__(self, credentials, timeout_seconds):
            self.agent_id = credentials.agentid

        def userid_by_phone(self, phone):
            return 'employee' if self.agent_id == 1000001 else None

        def member(self, userid):
            return {'name': 'Fixture Employee', 'status': 1} if self.agent_id == 1000001 else None

    monkeypatch.setattr('src.notifications.wecom_bind.WecomClient', Directory)
    client = notification_client(enterprise_repo, actor)
    response = client.get('/api/notifications/wecom/bind/suggest')
    assert response.json() == {'matched': True, 'userid': 'employee', 'name': 'Fixture Employee'}
    response = client.post('/api/notifications/wecom/bind/confirm', json={'userid': 'employee'})
    assert response.json()['target_registered'] is True
    response = client.put('/api/notifications/preferences', json={
        'category': 'task', 'channel': 'wecom_app', 'provider': 'wecom_app', 'enabled': True,
    })
    assert response.json()['enabled'] is True

    terminal(service_database, actor, profile_id='main')
    enterprise_repo.expand()
    [claim] = enterprise_repo.claim('fixture-generic-app', 2)
    _, configuration, _, _ = enterprise_repo.prepare_send(claim)
    assert configuration['wecom_userid'] == 'employee'
    assert configuration['_app_credentials'].agentid == 1000001
    [message] = service_database.rows(
        'SELECT route_snapshot FROM notification_messages WHERE notification_id=%s', (claim['notification_id'],))
    assert [item['channel_config_id'] for item in message['route_snapshot']] == [generic]


def test_matching_agent_app_wins_once_and_selected_config_is_pinned(
        enterprise_repo, actors, service_database, monkeypatch):
    actor = actors['a']
    wecom(actor.tenant_id, 1000001, 'notify_only')
    matching = wecom(actor.tenant_id, 1000002, 'both', 'matching')
    wecom(actor.tenant_id, 1000003, 'both', 'unrelated')
    feishu(actor.tenant_id, 'cli_generic', 'notify_only')
    target = wecom_target(enterprise_repo, actor)
    feishu_target(enterprise_repo, actor, 'cli_generic')
    terminal(service_database, actor, 'failed', profile_id='matching', duration_seconds=1)

    assert enterprise_repo.expand() == 1
    [claim] = enterprise_repo.claim('fixture-delivery', 8)
    assert claim['target_id'] == target
    adapter, configuration, payload, ttl = enterprise_repo.prepare_send(claim)
    sent = []
    monkeypatch.setattr('src.notifications.wecom_app.public_addresses', lambda host: ['192.0.2.1'])
    monkeypatch.setattr(adapter, '_exchange', lambda address, credentials, body:
                        sent.append((credentials.agentid, json.loads(body))) or SendResult('accepted'))
    assert adapter.send(configuration, payload, ttl).outcome == 'accepted'
    assert [(agentid, body['touser']) for agentid, body in sent] == [(1000002, 'employee')]
    assert '执行失败' in sent[0][1]['textcard']['title']
    assert enterprise_repo.finish(claim, SendResult('accepted'))
    [row] = service_database.rows(
        'SELECT route_snapshot FROM notification_messages WHERE recipient_user_id=%s', (actor.user_id,))
    assert [item['channel_config_id'] for item in row['route_snapshot']] == [matching]


def test_route_change_drops_selected_delivery_and_a_new_task_uses_the_generic_app(
        enterprise_repo, actors, service_database):
    actor = actors['a']
    fallback = wecom(actor.tenant_id, 1000001, 'notify_only')
    matching = wecom(actor.tenant_id, 1000002, 'both', 'matching')
    wecom_target(enterprise_repo, actor)
    terminal(service_database, actor, profile_id='matching')
    enterprise_repo.expand()

    assert channels.ChannelConfigDB.update(matching, {
        'corp_id': 'corp-fixture', 'agent_id': 1000002, 'secret': 'fixture-secret', 'notify_usage': 'both',
    }, subagent_type='different')
    [claim] = enterprise_repo.claim('fixture-old-delivery', 8)
    assert enterprise_repo.prepare_send(claim) is None
    [delivery] = service_database.rows(
        'SELECT state,error_class FROM notification_deliveries WHERE notification_id=%s',
        (claim['notification_id'],))
    assert delivery == {'state': 'skipped', 'error_class': 'app_route_changed'}

    terminal(service_database, actor, profile_id='matching')
    enterprise_repo.expand()
    [claim] = enterprise_repo.claim('fixture-new-delivery', 8)
    _, configuration, _, _ = enterprise_repo.prepare_send(claim)
    assert configuration['_app_credentials'].agentid == 1000001
    [message] = service_database.rows(
        'SELECT route_snapshot FROM notification_messages WHERE notification_id=%s', (claim['notification_id'],))
    assert [item['channel_config_id'] for item in message['route_snapshot']] == [fallback]


def test_scoped_wecom_binding_cannot_be_used_in_another_corporation(
        enterprise_repo, actors, service_database):
    actor = actors['a']
    service_database.rows('UPDATE users SET phone=%s WHERE user_id=%s',
                          ('13800000000', actor.user_id))
    original = wecom(actor.tenant_id, 1000001, 'notify_only')
    target = wecom_target(enterprise_repo, actor)
    wecom(actor.tenant_id, 1000002, 'both', 'main', corp='another-corp')

    terminal(service_database, actor)
    enterprise_repo.expand()
    [claim] = enterprise_repo.claim('fixture-old-binding', 8)
    _, configuration, _, _ = enterprise_repo.prepare_send(claim)
    assert claim['target_id'] == target
    assert configuration['_app_credentials'].corp_id == 'corp-fixture'
    assert enterprise_repo.finish(claim, SendResult('accepted'))

    assert channels.ChannelConfigDB.update(original, {
        'corp_id': 'another-corp', 'agent_id': 1000001,
        'secret': 'fixture-new-secret', 'notify_usage': 'notify_only',
    })
    terminal(service_database, actor)
    enterprise_repo.expand()
    assert enterprise_repo.claim('fixture-new-company', 8) == []


@pytest.mark.parametrize('provider', ['wecom', 'dingtalk'])
def test_historical_userid_is_verified_even_when_the_original_app_was_deleted(
        enterprise_repo, actors, service_database, monkeypatch, provider):
    actor = actors['a']
    service_database.rows('UPDATE users SET phone=%s WHERE user_id=%s',
                          ('13800000000', actor.user_id))
    if provider == 'wecom':
        wecom(actor.tenant_id, 1000001, 'notify_only', corp='org-A')
        original = wecom(actor.tenant_id, 1000002, 'both', 'main', corp='org-B')
        wecom_target(enterprise_repo, actor, app_identity='')
        original_identity = 'org-B/1000002'
    else:
        create = channels.ChannelConfigDB.create
        create(actor.tenant_id, 'dingtalk', {'app_key': 'org-A-app', 'agent_id': 1000001,
                                              'app_secret': 'fixture-secret', 'notify_usage': 'notify_only'})
        original = create(actor.tenant_id, 'dingtalk', {'app_key': 'org-B-app', 'agent_id': 1000002,
                          'app_secret': 'fixture-secret', 'notify_usage': 'both'}, subagent_type='main')['config_id']
        subscribe(enterprise_repo, actor, DingtalkAppTargetRegistration(
            installation_ref='dingtalk-fixture-' + actor.user_id,
            configuration={'dingtalk_userid': 'employee', 'tenant_id': actor.tenant_id}))
        original_identity = 'org-B-app/1000002'

    lookups = []

    class Directory:
        def __init__(self, credentials, timeout_seconds):
            self.app = credentials.app_identity

        def userid_by_phone(self, phone):
            lookups.append(self.app)
            return 'employee' if self.app == original_identity else 'other-employee'

        userid_by_mobile = userid_by_phone

    binding_client = 'wecom_bind.WecomClient' if provider == 'wecom' else 'dingtalk_bind.DingtalkClient'
    monkeypatch.setattr('src.notifications.' + binding_client, Directory)
    monkeypatch.setattr(f'src.notifications.{provider}_app.public_addresses', lambda host: ['192.0.2.1'])
    adapter = enterprise_repo.registry.get(provider + '_app', provider + '_app')
    sent = []
    monkeypatch.setattr(adapter, '_exchange', lambda address, credentials, body:
                        sent.append(credentials.app_identity) or SendResult('accepted'))

    terminal(service_database, actor)
    enterprise_repo.expand()
    [first] = enterprise_repo.claim('fixture-original-old-binding', 2)
    adapter, configuration, payload, ttl = enterprise_repo.prepare_send(first)
    assert adapter.send(configuration, payload, ttl).outcome == 'accepted'
    assert enterprise_repo.finish(first, SendResult('accepted'))

    assert channels.ChannelConfigDB.delete(original)
    terminal(service_database, actor)
    enterprise_repo.expand()
    [second] = enterprise_repo.claim('fixture-deleted-original', 2)
    adapter, configuration, payload, ttl = enterprise_repo.prepare_send(second)
    outcome = adapter.send(configuration, payload, ttl)
    assert (outcome.outcome, outcome.error_class) == ('permanent_failure', 'provider_recipient_unverified')
    assert len(lookups) == 2 and lookups[0] == original_identity and lookups[1] != original_identity
    assert sent == [original_identity]


def test_wecom_legacy_binding_without_phone_requests_rebind(
        enterprise_repo, actors, service_database):
    actor = actors['a']
    wecom(actor.tenant_id, 1000001, 'notify_only')
    service_database.rows('UPDATE users SET wecom_userid=%s WHERE user_id=%s', ('employee', actor.user_id))
    wecom_target(enterprise_repo, actor, app_identity='')

    response = notification_client(enterprise_repo, actor).get('/api/notifications/wecom/bind/status')
    assert response.json() == {'app_available': True, 'bound': True, 'name': None, 'target_state': 'invalid'}
    terminal(service_database, actor)
    enterprise_repo.expand()
    assert enterprise_repo.claim('fixture-no-phone', 8) == []


def test_cross_app_feishu_looks_up_recipient_with_selected_app(
        enterprise_repo, actors, service_database, monkeypatch):
    actor = actors['a']
    phone = '13800000000'
    service_database.rows('UPDATE users SET phone=%s WHERE user_id=%s', (phone, actor.user_id))
    feishu(actor.tenant_id, 'cli_generic', 'notify_only')
    feishu(actor.tenant_id, 'cli_dedicated', 'both', 'main')
    feishu_target(enterprise_repo, actor, 'cli_generic')
    terminal(service_database, actor)
    enterprise_repo.expand()
    [claim] = enterprise_repo.claim('fixture-feishu', 8)
    adapter, configuration, payload, ttl = enterprise_repo.prepare_send(claim)
    assert configuration['_app_credentials'].app_id == 'cli_dedicated'
    looked_up = []
    class StubDirectory:
        def __init__(self, credentials, timeout):
            self.app = credentials.app_id

        def open_id_by_phone(self, mobile):
            looked_up.append((self.app, mobile))
            return 'ou_11111111111111111111111111111111' if self.app == 'cli_generic' else 'ou_22222222222222222222222222222222'

    sent = []
    monkeypatch.setattr('src.notifications.feishu_bind.FeishuClient', StubDirectory)
    monkeypatch.setattr('src.notifications.feishu_app.public_addresses', lambda host: ['192.0.2.1'])
    monkeypatch.setattr(adapter, '_exchange', lambda address, credentials, body:
                        sent.append(json.loads(body)['receive_id']) or SendResult('accepted'))
    assert adapter.send(configuration, payload, ttl).outcome == 'accepted'
    assert looked_up == [('cli_generic', phone), ('cli_dedicated', phone)]
    assert sent == ['ou_22222222222222222222222222222222']

    # If the same number now belongs to a different member, do not resolve or
    # send to that member on the selected app.
    monkeypatch.setattr(StubDirectory, 'open_id_by_phone', lambda _client, _phone: 'ou_33333333333333333333333333333333')
    sent.clear()
    outcome = adapter.send(configuration, payload, ttl)
    assert (outcome.outcome, outcome.error_class) == ('permanent_failure', 'provider_recipient_unverified')
    assert sent == []


@pytest.mark.parametrize('stale', ['another_wait', 'answered', 'running', 'completed', 'failed'])
def test_waiting_notification_keeps_its_session_link_but_only_sends_while_actionable(
        enterprise_repo, actors, service_database, stale):
    actor = actors['a']
    wecom(actor.tenant_id, 1000001, 'notify_only')
    wecom_target(enterprise_repo, actor)
    principal = Principal(Identity(actor.tenant_id, actor.user_id, actor.session_id),
                          'user', actor.user_id, 'notification_fixture')
    runner, _ = RunnerRepository(service_database.connect).submit(
        principal, RunnerSubmit(client_request_id=uuid.uuid4().hex, text='fixture',
                                session={'kind': 'web', 'session_id': actor.session_id}), 'fixture')
    execution = ExecutionRepository(service_database.connect)
    owned = execution.acquire('fixture-ask-worker', 30)
    assert owned['runner_id'] == runner['runner_id']
    attempt = Attempt(owned['runner_id'], owned['worker_id'], owned['attempt'])
    snapshot = {'waiting': {'kind': 'clarification', 'form': {
        'wait_id': 'wait-1', 'title': '内部问题', 'questions': [{'prompt': '输入内部口径'}],
    }}}
    checkpoint = {'execution': {'execution_id': 'fixture-execution',
                                'waiting': {**snapshot['waiting'], 'wait_id': 'wait-1'}}}
    parked = execution.park(attempt, owned['revision'], 'waiting', checkpoint, snapshot)
    [message] = service_database.rows(
        'SELECT notification_ref FROM notification_messages WHERE recipient_user_id=%s', (actor.user_id,))
    message_url = '/api/notifications/messages/' + message['notification_ref']
    client = notification_client(enterprise_repo, actor)
    assert client.get(message_url).json()['resource']['session_id'] == actor.session_id
    assert enterprise_repo.expand() == 1
    [claim] = enterprise_repo.claim('fixture-ask-delivery', 8)
    _, _, payload, _ = enterprise_repo.prepare_send(claim)
    assert '提问待回答' in payload['title']
    assert '内部问题' not in json.dumps(payload, ensure_ascii=False)

    if stale != 'another_wait':
        control, accepted = ControlRepository(service_database.connect).submit(
            principal, runner['runner_id'], RunnerControl(
                client_request_id=uuid.uuid4().hex, action='reply', wait_id='wait-1',
                target_execution_id='fixture-execution', answer='回答已提交'))
        assert accepted
        [row] = service_database.rows(
            'SELECT status,resume_control_id FROM agent_runners WHERE runner_id=%s', (runner['runner_id'],))
        assert row['status'] == 'waiting' and row['resume_control_id']
        if stale != 'answered':
            resumed = RecoveryRepository(service_database.connect).claim_resume(
                runner['runner_id'], 'fixture-resume-worker', 30, revision=parked['revision'],
                control_id=control['control_id'],
                checkpoint={'applied_control_id': control['control_id'],
                            'execution': {'execution_id': 'fixture-execution'}})
            assert resumed['status'] == 'running'
            if stale in ('completed', 'failed'):
                service_database.rows('''UPDATE agent_runners
                    SET status=%s,finished_at=clock_timestamp(),worker_id=NULL,lease_until=NULL
                    WHERE runner_id=%s''', (stale, runner['runner_id']))
    else:
        # A resumed runner can enter another wait before queued delivery retries.
        snapshot['waiting']['form']['wait_id'] = 'wait-2'
        service_database.rows('UPDATE agent_runners SET public_snapshot=%s::jsonb WHERE runner_id=%s',
                              (json.dumps(snapshot), runner['runner_id']))
    assert enterprise_repo.prepare_send(claim) is None
    [delivery] = service_database.rows(
        'SELECT state,error_class FROM notification_deliveries WHERE notification_id=%s',
        (claim['notification_id'],))
    assert delivery == {'state': 'skipped', 'error_class': 'resource_revoked'}
    response = client.get(message_url)
    assert response.status_code == 200
    resource = response.json()['resource']
    assert (resource['session_id'], resource['runner_id']) == (actor.session_id, runner['runner_id'])

    if stale == 'completed':
        assert notification_client(enterprise_repo, actors['a_other']).get(message_url).status_code == 404
        assert notification_client(enterprise_repo, actors['b']).get(message_url).status_code == 404
        assert client.get(message_url, headers={'X-Tenant-Id': actors['b'].tenant_id}).status_code == 403
        service_database.rows('DELETE FROM chat_sessions WHERE session_id=%s', (actor.session_id,))
        assert client.get(message_url).status_code == 404


def test_notify_only_create_and_mode_switch_are_atomic(
        enterprise_repo, actors, service_database, monkeypatch):
    from src.core import secret_crypto

    monkeypatch.setenv('RPA_SECRET_KEY', 'isolated-tests-enterprise-notification-key')
    monkeypatch.setattr(secret_crypto, '_fernet', None)
    tenant = actors['a'].tenant_id
    existing = wecom(tenant, 1000001, 'both', 'main')
    barrier = threading.Barrier(2, timeout=5)

    def reserve(operation):
        barrier.wait()
        try:
            operation()
            return 'saved'
        except channels.NotifyOnlyConflict:
            return 'conflict'

    def change_mode():
        assert channels.ChannelConfigDB.update(existing, {
            'corp_id': 'corp-fixture', 'agent_id': 1000001,
            'secret': 'fixture-secret', 'notify_usage': 'notify_only',
        })

    def legacy_create():
        assert channels.ChannelConfigDB.create(tenant, 'wecom_app_notify', {
            'corp_id': 'corp-fixture', 'agentid': 1000002, 'secret': 'fixture-legacy-secret',
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, (change_mode, legacy_create)))
    assert sorted(results) == ['conflict', 'saved']
    [winner] = service_database.rows('''SELECT config_id,channel_type FROM tenant_channel_configs
        WHERE tenant_id=%s AND (channel_type='wecom_app_notify' OR config::jsonb->>'notify_usage'='notify_only')''',
        (tenant,))
    assert winner['channel_type'] in ('wecom_app_notify', 'wecom')
    assert feishu(tenant, 'cli_isolated', 'notify_only')
    assert wecom(actors['b'].tenant_id, 1000001, 'notify_only')
    with pytest.raises(channels.NotifyOnlyConflict):
        wecom(tenant, 1000003, 'notify_only')


def test_wecom_preference_cannot_enable_before_an_active_binding(
        enterprise_repo, actors):
    actor = actors['a']
    wecom(actor.tenant_id, 1000001, 'notify_only')
    subject = Subject(actor.user_id, actor.tenant_id)
    body = PreferenceRequest(category='task', channel='wecom_app', provider='wecom_app', enabled=True)
    with pytest.raises(NotificationError, match='NOTIFICATION_WECOM_BINDING_REQUIRED'):
        enterprise_repo.set_preference(subject, body)
