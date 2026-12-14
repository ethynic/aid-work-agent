"""A frozen image hint can prepare a real tool step only for the already bound root Runner."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.core.agent_engine.contracts import AgentMode, ExecutionState, Identity
from src.core.agent_engine.engine import AgentEngine
from src.local_tools import plugin_operations, product_policy
from src.local_tools.plugin_tool import PLUGIN_BINDINGS, RuntimePluginTool
from src.services.agent_runner.runtime.executor import RuntimeExecution
from src.services.agent_runner.runtime.tools import ToolDispatcher
from src.tools.registry import ToolRegistry
from src.wecom_conversation import operations, proxy_dispatcher

from .test_proxy_dispatcher import (DEVICE, USER, _batch_row, _create_started, _locator, _make_batch,
                                    _peer, _register)


@pytest.fixture
def reader(monkeypatch):
    schema = {'type': 'object', 'properties': {'session': {'type': 'string'}, 'attachment': {
        'type': 'object', 'properties': {'message_id': {'type': 'integer'}}, 'required': ['message_id']}}}
    definition = {'name': 'fixture_read_one', 'operation': {'version': 1, 'role': operations.READ_ONE},
                  'annotations': {'readOnlyHint': True}, 'inputSchema': schema,
                  'agent': {'description': 'Read', 'inputSchema': schema}}
    operation = plugin_operations.PluginOperation('wecom', operations.READ_ONE, definition, 'signed')
    monkeypatch.setattr(plugin_operations, 'device_operations', lambda *_: {operations.READ_ONE: operation})
    monkeypatch.setattr(product_policy, 'product_policies', operations.product_agent_policy)
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', AsyncMock(return_value=[]))
    return RuntimePluginTool(device_id=DEVICE, provider_key='wecom', definition=definition,
                             plugin_manifest_digest=operation.digest)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', [None, 'prepare'])
async def test_early_read_needs_frozen_batch_and_current_plugin_then_restores_before_first_model(
        tenant_id, reader, mode):
    session = _locator(1)
    _register(tenant_id, session)
    task = _create_started(tenant_id, [session])
    image = _peer(98, '[图片]', content_type=101, attachment={
        'kind': 'image', 'status': 'available', 'mime_type': 'image/png', 'size_bytes': 500})
    batch = _make_batch(tenant_id, task['id'], session, status='running', messages=[image, _peer(99)])
    batch.update(device_id=DEVICE, reply_mode=mode)
    text = await proxy_dispatcher._resolve_submit_text(batch, {'id': DEVICE})
    body = proxy_dispatcher.build_submit_body(batch, text)
    data = body['request_data']
    descriptor = data['wecom_proxy_batch']
    assert descriptor['image_read_message_id'] == 98
    restored = {**_batch_row(tenant_id, batch['id']), 'device_id': DEVICE, 'reply_mode': mode}
    assert proxy_dispatcher.build_submit_body(restored, await proxy_dispatcher._resolve_submit_text(restored)) == body

    identity = Identity(tenant_id, USER, batch['web_session_id'], 'wecom_proxy')
    state = ExecutionState(identity, 'runner', AgentMode.STANDALONE, '', [{'role': 'user', 'content': text}])
    registry = ToolRegistry()
    registry.register(reader)
    catalog = SimpleNamespace(tool_registry=registry, _get_tools=registry.get_tool_definitions,
        runtime_plugin_bindings=lambda: {reader.name: reader.manifest_binding},
        _get_tool_display_name=lambda *args: 'read')
    control = SimpleNamespace(attempt=SimpleNamespace(runner_id='runner'), durable_owner=True,
        authorize_dispatch=AsyncMock(), command=lambda: None, save=AsyncMock())
    runtime = SimpleNamespace(state=state, identity=identity, catalog=catalog, control=control)
    prepare = RuntimeExecution._prepare_initial_tool
    await prepare(runtime, data)
    assert not state.pending, 'HTTP accept can race the runner_id writeback, never wait or read early'
    proxy_dispatcher._record_runner_id(tenant_id, batch['id'], 'runner')
    for change in ({'session': _locator(2)}, {'image_read_message_id': 99}, {'image_read_message_id': None}):
        await prepare(runtime, {**data, 'wecom_proxy_batch': {**descriptor, **change}})
        assert not state.pending
    await prepare(runtime, {**data, 'wecom_task_device': 'other'})
    reader.plugin_manifest_digest = 'replaced'
    await prepare(runtime, data)
    assert not state.pending
    reader.plugin_manifest_digest = 'signed'
    catalog._get_tools = lambda: []
    await prepare(runtime, data)
    assert not state.pending, 'the signed tool must also be visible to this agent'
    catalog._get_tools = registry.get_tool_definitions
    await prepare(runtime, data)
    call, = state.pending
    assert call.name == reader.name and call.arguments == {'session': session, 'attachment': {'message_id': 98}}
    assert state.resources[PLUGIN_BINDINGS][call.name] == reader.manifest_binding
    assert not state.model_calls and state.iteration == 0
    assert state.messages[-1]['tool_calls'] == [call.message_call()]
    state = ExecutionState.restore(state.checkpoint())

    async def local(name, arguments, *args, **kwargs):
        assert name == reader.name and arguments == call.arguments
        assert control.save.await_args.args[1] == 'before_tool'
        yield 'result', {'success': True, 'data': {'attachment': {'description': 'E1042'}}}

    dispatcher = ToolDispatcher(catalog=catalog, registry=registry, executor=None,
        control_tools=SimpleNamespace(controls={}, context=Mock()),
        local=SimpleNamespace(_run_local_required_tool=local), skills=None, plan_manager=Mock(
            get_plan=Mock(return_value=None), get_next_pending_task=Mock(return_value=None)),
        subagent_config=None, control=control)
    observer = SimpleNamespace(event=AsyncMock(), model_usage=AsyncMock())
    model = SimpleNamespace(complete=AsyncMock(return_value={'content': 'done'}))
    _ = [event async for event in AgentEngine().run(state, model, dispatcher, control, observer)]
    control.authorize_dispatch.assert_awaited_once()
    assert state.tools[call.id].result_recorded and not state.pending
    assert state.messages[-2]['tool_call_id'] == call.id and 'E1042' in state.messages[-2]['content']
    assert len(state.model_calls) == state.iteration == 1
    observer.model_usage.assert_awaited_once()
