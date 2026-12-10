"""Actual PostgreSQL recovery/cancel ownership; no desktop input or messages."""

import copy
import asyncio
import threading
import time
import uuid
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from psycopg2.extras import Json

from src.core.agent_engine.contracts import AgentMode, ExecutionState, ToolCall, ToolFact
from src.local_tools import repository as devices
from src.wecom_conversation.wecom_send_status import original_scope
from src.services.agent_runner.local_recovery import LocalRecoveryProof, cancel_owned_invocations, cancel_completion_status
from src.services.agent_runner.local_verification import verify_local
from src.local_tools.plugin_operations import PluginOperation
from src.wecom_conversation import operations as conversation
from .test_storage import storage, attempt
from .test_wecom_send_status_scope import RECEIPT, send_scope

pytestmark = pytest.mark.integration
CANONICAL = 'ws1.original-conversation'


def _proxy_runner(repository, db, actor, device):
    from src.config.settings import AgentRunnerConfig
    from src.services.agent_runner.authorization import RunnerAuthorizer
    from src.services.agent_runner.contracts import RunnerSubmit

    agent = 'fixture-profile'
    tenant, user = actor.tenant_id, actor.user_id
    db.rows('''INSERT INTO subscriptions(subscription_id,tenant_id,subagent_type,status,payment_status)
        VALUES(%s,%s,%s,'active','paid')''', (uuid.uuid4().hex, tenant, agent))
    db.rows('INSERT INTO user_agent_permissions(user_id,tenant_id,agent_id) VALUES(%s,%s,%s)',
        (user, tenant, agent))
    task = db.rows('''INSERT INTO bs_wecom_proxy_tasks
        (tenant_id,user_id,device_id,wecom_account_id,self_user_id,title,agent_id,instruction,status)
        VALUES(%s,%s,%s,'account','account','Synthetic',%s,'Reply','running') RETURNING id''',
        (tenant, user, device, agent))[0]['id']
    db.rows('''INSERT INTO bs_wecom_proxy_task_sessions(tenant_id,user_id,task_id,session,web_session_id)
        VALUES(%s,%s,%s,%s,%s)''', (tenant, user, task, CANONICAL, actor.session_id))
    batch = db.rows('''INSERT INTO bs_wecom_proxy_batches
        (tenant_id,user_id,task_id,session,web_session_id,batch_end_msg_id,input_snapshot,status)
        VALUES(%s,%s,%s,%s,%s,1,'{"messages":[{"msg_id":1}]}','running') RETURNING id''',
        (tenant, user, task, CANONICAL, actor.session_id))[0]['id']
    config = AgentRunnerConfig(web_service_token='fixture-token', peers={'wecom_proxy': {'sources': ['wecom_proxy']}})
    submit = RunnerSubmit(source='wecom_proxy', session={'kind': 'web', 'session_id': actor.session_id},
        client_request_id=f'{batch}:0', text='Synthetic inbound', profile_id=agent,
        request_data={'wecom_proxy_batch': {'batch_id': batch}})
    principal = RunnerAuthorizer(config, db.connect).authorize(submit, 'wecom_proxy', 'fixture-token', execute=True)
    accepted, created = repository.submit(principal, submit, agent)
    assert created
    db.rows('UPDATE bs_wecom_proxy_batches SET runner_id=%s WHERE id=%s', (accepted['runner_id'], batch))
    return accepted, principal


@pytest.fixture
def named_scope(storage,actors,service_database,monkeypatch,request):
    from src.local_tools.proxy_tool import LocalToolProxyTool
    from src.services.agent_runner.durable_control import DurableControl
    from src.services.agent_runner.local_owner import RunnerLocalLifecycle
    from src.services.agent_runner.runtime_manifest import configuration_fingerprint
    from src.config.settings import settings
    monkeypatch.setattr(settings.agent_runner,'durable_sleep_enabled',True)
    repository,executions,submit = storage
    actor = actors['a']
    device = devices.create_device(actor.tenant_id,actor.user_id,uuid.uuid4().hex)
    identifier = str(device['id'])
    proxy = getattr(request, 'param', None) == 'wecom_proxy'
    accepted,principal = (_proxy_runner(repository, service_database, actor, identifier) if proxy else submit(actor))
    row = executions.acquire('original-name-owner',60)
    assert row['runner_id'] == accepted['runner_id']
    state = ExecutionState(principal.identity,row['runner_id'],AgentMode.MASTER,'accepted role',[],profile_id='main')
    state.resources['configuration_fingerprint'] = configuration_fingerprint('fixture-profile')
    call = ToolCall('named-original','wecom_message_send', {
        'session': CANONICAL if proxy else 'Complete group name', 'text': 'first reply'})
    state.tools[call.id] = ToolFact(call,phase='dispatching')
    state.pending = [call]
    row = executions.save_checkpoint(attempt(row),row['revision'],{
        'continuous':{'version':1,'enabled':True},'execution':state.checkpoint()})
    names = {conversation.SEND_TEXT: 'wecom_message_send', conversation.READ_ONE: 'wecom_read_session',
             conversation.READ_MANY: 'wecom_read_sessions', conversation.RECONCILE: 'wecom_send_status'}
    digest = 'sha256:' + 'a' * 64
    caps = {'providers': ['wecom'], 'capabilities': ['tool_declarations_v1'],
            'declared_tools': {'wecom': list(names.values())}, 'plugin_manifest_digests': {'wecom': digest}}
    service_database.rows('UPDATE local_tool_devices SET selected=TRUE,last_seen_at=NOW(),capabilities_json=%s WHERE id=%s',
        (Json(caps),identifier))
    actor_device = {'id': identifier, 'selected': True, 'status': 'active', 'capabilities_json': caps}
    mentions_schema = {'type': 'array', 'items': {'type': 'object', 'properties': {'user_id': {'type': 'string'}}}}
    monkeypatch.setattr(conversation, 'required', lambda device, role: PluginOperation(
        'wecom', role, {'name': names[role], 'operation': {'role': role, 'version': 1},
                        'agent': {'description': 'Signed fixture', 'inputSchema': {'type': 'object'}},
                        'inputSchema': {'type': 'object', 'properties': {'mentions': mentions_schema}}}, digest))
    monkeypatch.setattr('src.wecom_conversation.wecom_flow.required', conversation.required)
    writes,reads,send_outcomes = [],[],[]
    async def local_result(tool,invocation,tenant_id,progress,*,durable=False):
        raw = devices.get_invocation(str(invocation['id']),tenant_id)
        if raw['state'] == 'queued':
            token = uuid.uuid4().hex
            assert devices.claim_next(identifier,tenant_id,token,60,['wecom'],expected_invocation_id=str(raw['id']), plugin_manifest_digests={'wecom': digest})
            assert devices.mark_started(str(raw['id']),tenant_id,token)
            if tool.name == 'wecom_message_send':
                writes.append(dict(raw))
                default = 'EXECUTION_UNKNOWN' if raw['arguments_json']['text'] == 'first reply' else 'OK'
                code = send_outcomes.pop(0) if send_outcomes else default
                effect = {'OK': 'applied', 'UI_CHANGED': 'none', 'EXECUTION_UNKNOWN': 'unknown'}[code]
                data = {'session': raw['arguments_json']['session'],
                        'verification_detail': {'method': 'local-record', 'message_id': len(writes)}} if code == 'OK' else None
                if proxy and code == 'EXECUTION_UNKNOWN':
                    data = {'session': raw['arguments_json']['session'], 'receipt_id': RECEIPT}
                devices.write_result(str(raw['id']),tenant_id,token,code == 'OK',
                    code=code,effect=effect,data=data,device_id=identifier,
                    message='Synthetic send succeeded' if code == 'OK' else None)
            else:
                reads.append(dict(raw))
                if tool.name == 'wecom_send_status':
                    data = {'receipt_id': RECEIPT, 'send_status': 'confirmed',
                            'reconciliation': {'message_id': 1}}
                else:
                    data = ({'session':CANONICAL,'resolve_only':True} if raw['arguments_json'].get('resolve_only')
                        else {'sessions':[{'session':CANONICAL,'messages':[]}],'cursor':'same-native-cursor','baseline':False})
                devices.write_result(str(raw['id']),tenant_id,token,True,code='OK',effect='none',data=data,device_id=identifier)
            raw = devices.get_invocation(str(raw['id']),tenant_id)
        return tool._map_terminal(raw)
    monkeypatch.setattr(LocalToolProxyTool,'_poll_invocation',local_result)
    def owner(row,state,call_id):
        control = DurableControl(executions,attempt(row),row)
        control.state = state
        return RunnerLocalLifecycle(control,state,call_id)
    source = SimpleNamespace(repository=repository,executions=executions,principal=principal,
        row=row,state=state,owner=owner(row,state,call.id),new_owner=owner,writes=writes,reads=reads,
        send_outcomes=send_outcomes,device=identifier,actor_device=actor_device)
    try:
        yield source
    finally:
        if proxy:
            for table in ('bs_wecom_proxy_batches', 'bs_wecom_proxy_task_sessions', 'bs_wecom_proxy_tasks'):
                service_database.rows(f'DELETE FROM {table} WHERE tenant_id=%s', (actor.tenant_id,))
        service_database.rows('DELETE FROM local_tool_events WHERE invocation_id IN (SELECT id FROM local_tool_invocations WHERE device_id=%s)',(identifier,))
        service_database.rows('DELETE FROM local_tool_invocations WHERE device_id=%s',(identifier,))
        service_database.rows('DELETE FROM local_tool_devices WHERE id=%s',(identifier,))


async def business_call(source,name,arguments,*,new_call=False):
    from src.wecom_conversation import wecom_flow
    from src.local_tools.lifecycle import LocalOperationScope,local_operation_scope
    if new_call:
        old = source.state.tools[source.owner.call_id]
        old.phase,old.result_recorded = 'completed',True
        source.state.pending = []
        call = ToolCall(uuid.uuid4().hex,name,arguments)
        source.state.tools[call.id] = ToolFact(call,phase='dispatching')
        source.state.pending = [call]
        await source.owner.control.save(source.state,'after_tool')
        source.owner = source.new_owner(source.repository.get(source.row['runner_id']),source.state,call.id)
    role = conversation.SEND_TEXT if name == 'wecom_message_send' else conversation.READ_MANY
    from src.local_tools.plugin_tool import RuntimePluginTool
    resolved = conversation.required(source.actor_device, role)
    tool = RuntimePluginTool(device_id=source.device, provider_key='wecom',
        definition=resolved.definition, plugin_manifest_digest=resolved.digest)
    with local_operation_scope(source.owner):
        return await wecom_flow.run(tool,LocalOperationScope(source.owner,'main',0),arguments,device=source.actor_device)


@pytest.mark.asyncio
@pytest.mark.parametrize('named_scope', ['wecom_proxy'], indirect=True)
@pytest.mark.parametrize('retry_then_plain', [False, True])
async def test_proxy_same_reply_returns_original_success_without_second_device_send(
        named_scope, service_database, retry_then_plain):
    from src.wecom_conversation.proxy_settlement import _send_invocation_rows, classify_send_facts

    source = named_scope
    body = {'session': CANONICAL, 'text': 'Synthetic confirmed reply'}
    rich = {**body, 'mentions': [{'user_id': 'member'}]}
    if retry_then_plain:
        source.send_outcomes.append('UI_CHANGED')
        failure = await business_call(source, 'wecom_message_send', rich, new_call=True)
        assert failure['code'] == 'UI_CHANGED' and failure['effect'] == 'none'
    successful = await business_call(source, 'wecom_message_send', rich, new_call=True)
    assert successful['success'] and successful['data']['verification_detail']['method'] == 'local-record'

    # Restore from the persisted checkpoint and poll the owned original
    # before considering any sibling call for deduplication.
    stored = source.repository.get(source.row['runner_id'])
    source.state = ExecutionState.restore(stored['checkpoint']['execution'])
    source.owner = source.new_owner(stored, source.state, source.owner.call_id)
    restored = await business_call(source, 'wecom_message_send', rich)
    assert restored == successful

    # Each model call has a distinct durable call ID. Removing the mention
    # after success must still return the receipt for the original device send.
    duplicate = await business_call(source, 'wecom_message_send',
        body if retry_then_plain else rich, new_call=True)
    assert duplicate == successful
    expected_count = 2 if retry_then_plain else 1
    assert len(source.writes) == expected_count
    assert len(service_database.rows('SELECT id FROM local_tool_invocations WHERE device_id=%s',
        (source.device,))) == expected_count
    confirmed, unprovable = classify_send_facts(_send_invocation_rows(source.row['tenant_id'], source.row['runner_id']))
    assert [str(item['id']) for item in confirmed] == [successful['invocation_id']]
    assert not unprovable

    # The current batch can still issue a second, genuinely different reply.
    distinct = await business_call(source, 'wecom_message_send',
        {**body, 'text': 'Different reply'}, new_call=True)
    assert distinct['success'] and distinct['invocation_id'] != successful['invocation_id']
    assert len(source.writes) == expected_count + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('named_scope', ['wecom_proxy'], indirect=True)
async def test_proxy_reconfirmed_unknown_reply_still_blocks_later_retry(named_scope):
    source = named_scope
    body = {'session': CANONICAL, 'text': 'First send took effect, but its ACK is unknown'}
    source.send_outcomes.append('EXECUTION_UNKNOWN')
    original = await business_call(source, 'wecom_message_send', body, new_call=True)
    assert original['effect'] == 'unknown'
    checked = await business_call(source, 'wecom_message_send', body, new_call=True)
    assert checked['code'] == 'WECOM_SEND_RECONCILED' and checked['effect'] == 'none'
    assert checked['data']['send_invocation_id'] == original['invocation_id']
    # The first reconciliation consumed the pending entry. A subsequent
    # new call in this batch must still honor the stored readback evidence.
    repeated = await business_call(source, 'wecom_message_send', body, new_call=True)
    assert repeated['code'] == 'WECOM_SEND_RECONCILED' and repeated['effect'] == 'none'
    assert repeated['data']['send_invocation_id'] == original['invocation_id']
    assert len(source.writes) == len(source.reads) == 1


@pytest.mark.asyncio
async def test_manual_chat_can_send_same_body_twice(named_scope):
    body = {'session': CANONICAL, 'text': 'A deliberately repeated manual reply'}
    first = await business_call(named_scope, 'wecom_message_send', body, new_call=True)
    second = await business_call(named_scope, 'wecom_message_send', body, new_call=True)
    assert first['success'] and second['success']
    assert first['invocation_id'] != second['invocation_id']
    assert len(named_scope.writes) == 2


@pytest.mark.asyncio
async def test_named_unknown_without_returned_target_is_blocked_after_a_read_exposes_stable_id_and_other_target_runs(named_scope):
    source = named_scope
    first = await business_call(source,'wecom_message_send',source.state.pending[0].arguments)
    assert first['effect'] == 'unknown' and not first.get('data')
    assert source.reads[0]['arguments_json'] == {'session':'Complete group name','limit':1,'resolve_only':True}
    assert source.writes[0]['arguments_json']['session'] == CANONICAL
    read = await business_call(source,'wecom_read_sessions',{},new_call=True)
    stable = read['data']['sessions'][0]['session']
    duplicate = await business_call(source,'wecom_message_send',{'session':stable,'text':'duplicate'},new_call=True)
    assert duplicate['code'] == 'WECOM_SEND_PENDING' and duplicate['effect'] == 'none'
    assert len(source.writes) == 1
    other = await business_call(source,'wecom_message_send',{'session':'ws1.other','text':'independent'},new_call=True)
    assert other['success'] and len(source.writes) == 2
    assert len(source.reads) == 2, 'Stable sends must not add another resolution read'


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary',['resolved_before_main','main_unknown'])
async def test_fresh_attempt_reuses_owned_resolution_without_changing_model_intent(named_scope,service_database,monkeypatch,boundary):
    from src.wecom_conversation import wecom_flow
    from src.services.agent_runner.recovery import RecoveryCoordinator
    from src.services.agent_runner.recovery_repository import RecoveryRepository
    source = named_scope
    original_poll = wecom_flow.poll_conversation
    async def interrupted(role,operation,arguments,*args,**kwargs):
        if role == conversation.SEND_TEXT:
            raise InterruptedError('fixture server publication before main bind')
        return await original_poll(role,operation,arguments,*args,**kwargs)
    if boundary == 'resolved_before_main':
        monkeypatch.setattr(wecom_flow,'poll_conversation',interrupted)
        with pytest.raises(InterruptedError):
            await business_call(source,'wecom_message_send',source.state.pending[0].arguments)
        monkeypatch.setattr(wecom_flow,'poll_conversation',original_poll)
    else:
        await business_call(source,'wecom_message_send',source.state.pending[0].arguments)
    row = source.executions.interrupt_attempt(source.owner.root.attempt)
    proof = LocalRecoveryProof(service_database.connect)
    authorizer = SimpleNamespace(authorize_persisted=lambda *a,**k:source.principal,assert_credit=lambda p:None)
    profiles = SimpleNamespace(resolve=lambda *a:(None,'fixture-profile'))
    prepared = RecoveryCoordinator(authorizer,profiles,tool_recovery=proof).prepare(row,continuous_trigger=True)
    resumed = RecoveryRepository(service_database.connect).claim_continuous(row,'fresh-name-owner',60,prepared.checkpoint)
    assert resumed and resumed['attempt'] == row['attempt']+1
    source.state = ExecutionState.restore(resumed['checkpoint']['execution'])
    source.owner = source.new_owner(resumed,source.state,'named-original')
    result = await business_call(source,'wecom_message_send',source.state.pending[0].arguments)
    assert result['effect'] == 'unknown' and len(source.reads) == len(source.writes) == 1
    assert source.state.tools['named-original'].call.arguments['session'] == 'Complete group name'
    assert set(source.state.resources['wecom_pending_sends']) == {CANONICAL}
    invocations = service_database.rows('SELECT tool_name,arguments_json FROM local_tool_invocations WHERE device_id=%s',
        (source.device,))
    assert len(invocations) == 2
    assert next(row for row in invocations if row['tool_name']=='wecom_message_send')['arguments_json']['session'] == CANONICAL


def modern_cancel(source, database):
    checkpoint = copy.deepcopy(source['row']['checkpoint'])
    checkpoint.pop('detached_local_wait', None)
    checkpoint.pop('detached_local_invocations', None)
    root = checkpoint['execution']
    root.setdefault('resources', {})['wecom_task_device'] = {'version': 2,
        'runner_id': source['row']['runner_id'], 'identity': root['identity'], 'device_id': source['device']}
    database.rows('UPDATE agent_runners SET checkpoint=%s WHERE runner_id=%s',
        (Json(checkpoint), source['row']['runner_id']))
    return source['executions'].acquire('modern-cancel-owner', 60)


def test_interrupted_before_main_binding_can_resume_the_same_modern_read(storage, actors):
    repository, executions, submit = storage
    row, principal = submit(actors['a'])
    owned = executions.acquire('pre-read-owner', 60)
    state = ExecutionState(principal.identity, row['runner_id'], AgentMode.MASTER, 'accepted role', [], profile_id='main')
    call = ToolCall('same-read', 'wecom_read_sessions', {})
    state.tools[call.id] = ToolFact(call, phase='dispatching')
    state.pending = [call]
    executions.save_checkpoint(attempt(owned), owned['revision'], {'execution':state.checkpoint()})
    interrupted = executions.interrupt_attempt(attempt(owned))
    assert not LocalRecoveryProof(repository.connection_factory).can_restore(interrupted, state, state.tools[call.id])
    assert not state.resources.get('local_invocations'), 'an old unbound tool name alone grants no dispatch'


def test_user_stop_ends_modern_cloud_wait_but_preserves_unknown_physical_hold(send_scope, service_database):
    source = send_scope
    owned = modern_cancel(source, service_database)
    facts = cancel_owned_invocations(service_database.connect, attempt(owned))
    assert facts.row['checkpoint']['detached_local_invocations'] == [source['original']]
    assert cancel_completion_status(facts, detached_local_wait=True) == (True, None)
    raw = devices.get_invocation(source['original'], source['actor'].tenant_id)
    assert raw['state'] == raw['effect'] == 'unknown'
    with pytest.raises(devices.DeviceOperationUnresolved):
        devices.create_invocation(source['actor'].tenant_id, source['actor'].user_id, source['device'],
            'wecom_message_send', {'target_name':'Other', 'text':'must not dispatch'}, provider_key='wecom')


def test_wecom_resource_receipt_releases_only_hold_not_original_business_unknown(send_scope, service_database):
    source = send_scope
    from src.services.agent_runner.finalizer import RunnerFinalizer
    from src.services.agent_runner.worker import execution_result
    cancellation = source['executions'].acquire('end-original-wait', 60)
    facts = cancel_owned_invocations(service_database.connect, attempt(cancellation))
    old_state = ExecutionState.restore(facts.row['checkpoint']['execution'])
    source['executions'].stage_finalization(attempt(cancellation), facts.row['revision'], facts.row['checkpoint'],
        execution_result(old_state, 'cancelled'), facts.row['public_snapshot'])
    RunnerFinalizer(service_database.connect).finalize(attempt(cancellation))
    capabilities = {'capabilities':['runtime_recovery_observe_v2', 'runtime_recovery_stop_v1', 'runtime_recovery_wecom_v1']}
    service_database.rows('UPDATE local_tool_devices SET capabilities_json=%s WHERE id=%s',
        (Json(capabilities), source['device']))
    row = verify_local(source['repository'], source['principal'], source['row']['runner_id'], 'wecom-stop', stop_resources=True)
    identifier = row['checkpoint']['local_verification']['invocation_id']
    token = uuid.uuid4().hex
    assert devices.claim_next(source['device'], source['actor'].tenant_id, token, 60,
        ['runtime-recovery'], expected_invocation_id=identifier)
    args = devices.get_invocation(identifier, source['actor'].tenant_id)['arguments_json']
    assert args['provider_key'] == 'wecom'
    observation = {'version':args['version'], 'scope_id':args['scope_id'], 'device_id':source['device'],
        'original_invocation_ids':args['original_invocation_ids'], 'provider_scope':'wecom',
        'target_relation':'not_applicable', 'browser_target_ref':None,
        'page_summary':{'observed':False, 'page_kind':'not_applicable', 'result':'unknown'},
        'resource_stopped':True, 'stop_evidence':'supervised_device_boundary',
        'resource_scope':'managed_provider_pool', 'runtime_generation':str(uuid.uuid4())}
    result = devices.write_runtime_result(identifier, source['actor'].tenant_id, token, True,
        code='OK', effect='none', data={'recovery_observation':observation}, device_id=source['device'])
    assert result['state'] == 'succeeded'
    verified = source['repository'].get(source['row']['runner_id'])['checkpoint']
    assert verified['local_verification']['resource_stopped'] is True
    assert verified['local_verification']['page_observed'] is False
    assert source['original'] in verified['verified_local_invocations']
    assert devices.get_invocation(source['original'], source['actor'].tenant_id)['state'] == 'unknown'


def test_cancel_and_status_admission_follow_same_lock_order(send_scope, service_database):
    source = send_scope
    owned = modern_cancel(source, service_database)
    locked, proceed = threading.Event(), threading.Event()
    label = 'wecom-cancel-' + uuid.uuid4().hex

    def status_claim():
        with service_database.connect() as connection:
            cursor = connection.cursor()
            devices.lock_operation_admission(cursor, source['actor'].tenant_id)
            locked.set()
            assert proceed.wait(10)
            assert original_scope(cursor, source['actor'].tenant_id, source['actor'].user_id,
                source['actor'].session_id, source['original'], device_id=source['device'])

    @contextmanager
    def cancellation_connection():
        with service_database.connect() as connection:
            connection.cursor().execute('SET application_name=%s', (label,))
            yield connection

    with ThreadPoolExecutor(max_workers=2) as pool:
        query = pool.submit(status_claim)
        assert locked.wait(10)
        cancellation = pool.submit(cancel_owned_invocations, cancellation_connection, attempt(owned))
        try:
            until = time.monotonic() + 10
            while time.monotonic() < until:
                waiting = service_database.rows("SELECT wait_event FROM pg_stat_activity WHERE application_name=%s", (label,))
                if waiting and waiting[0]['wait_event'] == 'advisory':
                    break
                time.sleep(.02)
            else:
                pytest.fail('cancel never reached the shared admission lock')
        finally:
            proceed.set()
        query.result(timeout=10)
        assert cancellation.result(timeout=10).row['checkpoint']['detached_local_wait'] is True
