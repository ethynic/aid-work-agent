from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.local_tools import boss_followup, proxy_tool
from src.local_tools.lifecycle import local_operation_scope
from src.local_tools.service import LocalInvocationService

pytestmark = pytest.mark.unit

IDENTITY = dict(_trusted_tenant_id='tenant', _trusted_user_id='user', _session_id='session')
TARGET = dict(name='候选人', job='职位', avatar='a'*64, account='b'*64, resume_id=42)


@pytest.mark.asyncio
@pytest.mark.parametrize('sending',[False,True])
async def test_signed_extension_is_optional_and_server_owned(tmp_path, monkeypatch, sending):
    from test_boss_card_age_filter import age_tool, boss_device
    tool = proxy_tool.BossSendToTool() if sending else proxy_tool.BossReadChatTool()
    schema = age_tool(tool.name)
    old = boss_device(tmp_path,monkeypatch,schema)
    lookup = Mock(return_value=TARGET)
    queue = Mock(return_value={'id':'one'})
    log = AsyncMock()
    monkeypatch.setattr(boss_followup, 'resolve', lookup)
    monkeypatch.setattr(LocalInvocationService,'enqueue',queue)
    monkeypatch.setattr(proxy_tool,'_writeback_send_to_comm_log',log)
    monkeypatch.setattr(tool,'_find_ready_device',AsyncMock(return_value=(old,None)))
    monkeypatch.setattr(tool,'_poll_invocation',AsyncMock(return_value={'success':True,'data':{}}))
    monkeypatch.setattr(tool,'_tenant_credit_blocked',AsyncMock(return_value=None))
    args = dict(followup_resume_id=42)
    if sending:
        args.update(to=TARGET['name'],exchange='phone')
    assert (await tool.execute(**IDENTITY, **args))['code'] == 'LOCAL_DEVICE_UNSUPPORTED'
    assert (await tool.execute(**IDENTITY, **args, message='不可混用'))['code'] == 'INVALID_ARGS'
    assert (await tool.execute(**IDENTITY, followup=TARGET))['code'] == 'INVALID_ARGS'
    queue.assert_not_called()
    lookup.assert_not_called()

    schema['inputSchema']['properties']['followup']={'type':'object'}
    if sending:
        schema['inputSchema']['properties']['exchange']={'type':'string'}
    new = boss_device(tmp_path,monkeypatch,schema)
    tool._find_ready_device.return_value=(new,None)
    assert (await tool.execute(**IDENTITY, **args))['success']
    lookup.assert_called_once_with('tenant','user',42)
    sent = queue.call_args.kwargs
    assert sent['provider_key']=='boss-recruiting'
    assert sent['business_ref']['plugin_manifest_digest']==new['capabilities_json']['plugin_manifest_digests']['boss-recruiting']
    assert sent['arguments']==dict(followup=TARGET, **({k:args[k] for k in ('to','exchange')} if sending else {}))
    log.assert_not_called()

    # Old plain chat still reaches the old plugin with its original arguments and provider.
    tool._find_ready_device.return_value=(old,None)
    plain = dict(to='候选人',message='测试') if sending else dict(contact='候选人')
    assert (await tool.execute(**IDENTITY, **plain))['success']
    assert queue.call_args.kwargs['arguments']==plain and queue.call_args.kwargs['provider_key'] is None


@pytest.mark.asyncio
async def test_owned_exchange_polls_original_after_restart_without_rebinding_or_logging(tmp_path,monkeypatch):
    from test_boss_card_age_filter import age_tool, boss_device
    tool=proxy_tool.BossSendToTool()
    schema=age_tool(tool.name)
    schema['inputSchema']['properties'].update(followup={'type':'object'},exchange={'type':'string'})
    device=boss_device(tmp_path,monkeypatch,schema)
    lookup=Mock(return_value=TARGET)
    monkeypatch.setattr(boss_followup,'resolve',lookup)
    monkeypatch.setattr(tool,'_find_ready_device',AsyncMock(return_value=(device,None)))
    monkeypatch.setattr(tool,'_tenant_credit_blocked',AsyncMock(return_value=None))
    monkeypatch.setattr(tool,'_poll_invocation',AsyncMock(return_value={'success':True,'data':{'status':'requested'}}))
    owner=SimpleNamespace(saved_phase=AsyncMock(return_value=None),bind_invocation=AsyncMock(return_value={'id':'original'}))
    with local_operation_scope(owner):
        args=dict(**IDENTITY, to='候选人', followup_resume_id=42,exchange='wechat')
        assert (await tool.execute(**args))['success']
        request=owner.bind_invocation.call_args.kwargs
        assert request['provider_key']=='boss-recruiting' and request['arguments']['followup']==TARGET
        owner.saved_phase.return_value=dict(request=request,invocation={'id':'original'})
        assert (await tool.execute(**args))['success']
    assert tool._poll_invocation.await_count == 2
    owner.bind_invocation.assert_awaited_once()
    lookup.assert_called_once()


@pytest.mark.parametrize("sending", [False, True])
def test_runner_recovery_proves_original_followup_without_resolving_another_target(monkeypatch, sending):
    from src.core.agent_engine.contracts import AgentMode, ExecutionState, Identity, ToolCall, ToolFact
    from src.local_tools import repository
    from src.services.agent_runner.contracts import RunnerError
    from src.services.agent_runner.local_invocations import LocalPhase
    from src.services.agent_runner.local_recovery import LocalRecoveryProof

    identity = Identity('tenant', 'user', 'session')
    state = ExecutionState(identity, 'runner', AgentMode.STANDALONE, '', [])
    fields = dict(to=TARGET['name'], exchange='wechat') if sending else {}
    tool = 'boss_send_to' if sending else 'boss_read_chat'
    args = dict(followup_resume_id=42, **fields)
    call = ToolCall('original', tool, args)
    state.tools[call.id] = ToolFact(call, phase='dispatching')
    phase = LocalPhase('runner', call.id, 'main', 0)
    owner = dict(runner_id='runner', execution_id='runner', tool_call_id=call.id, branch='main', ordinal=0)
    request = dict(tool_name=tool, device_id='device', arguments=dict(followup=TARGET, **fields))
    state.resources['local_invocations'] = {phase.key('runner'): dict(
        **owner, request=request, invocation_id='original-invocation')}
    invocation = dict(id='original-invocation', tenant_id='tenant', user_id='user', session_id='session',
        device_id='device', tool_name=tool, arguments_json=request['arguments'], business_kind='agent_runner',
        business_ref=owner, dedupe_key=phase.key('runner'), state='succeeded', effect='applied' if sending else 'none')
    monkeypatch.setattr(repository, 'get_invocation', Mock(return_value=invocation))
    lookup = Mock(side_effect=AssertionError('恢复不得重新查询目标'))
    monkeypatch.setattr(boss_followup, 'resolve', lookup)
    restored = ExecutionState.restore(state.checkpoint())
    proof = LocalRecoveryProof()
    row = dict(runner_id='runner', tenant_id='tenant')
    assert proof.can_restore(row, restored, restored.tools[call.id])
    for change in (dict(followup_resume_id=43), dict(to='另一人'), dict(exchange='phone')):
        altered = ToolFact(ToolCall(call.id, tool, {**args, **change}), phase='dispatching')
        with pytest.raises(RunnerError, match='LOCAL_PHASE_INTENT_CHANGED'):
            proof.can_restore(row, restored, altered)
    lookup.assert_not_called()
