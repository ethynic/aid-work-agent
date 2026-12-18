"""The proxy can ask for new peer images without making old batches or plugins depend on vision."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.local_tools import plugin_operations
from src.wecom_conversation import proxy_dispatcher
from src.wecom_conversation.operations import READ_ONE


pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


@pytest.fixture
def image_batch(monkeypatch):
    attachment = {'type': 'object', 'properties': {'message_id': {'type': 'integer'}}, 'required': ['message_id']}
    properties = {'session': {'type': 'string'}, 'attachment': {'anyOf': [attachment, {'type': 'null'}]}}
    definition = {'name': 'signed_image_reader', 'operation': {'role': READ_ONE, 'version': 1},
                  'annotations': {'readOnlyHint': True},
                  'agent': {'description': 'Read only', 'inputSchema': {'type': 'object', 'properties': properties}}}
    monkeypatch.setattr(plugin_operations, 'device_operations',
                        lambda device, provider: {READ_ONE: SimpleNamespace(definition=definition, digest='signed')} if device else {})
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    monkeypatch.setattr(proxy_dispatcher, '_fetch_recent_context', AsyncMock(return_value=[]))
    image = {'side': 'peer', 'content_type': 101, 'kind': 'image', 'parse_trusted': False,
             'sender_name': '成员', 'sender_id': 'u', 'text': '[图片]',
             'attachment': {'status': 'available', 'kind': 'image', 'mime_type': 'image/png',
                            'width': 52, 'height': 52, 'size_bytes': 1200}}
    messages = [{'msg_id': 1, 'text': '哪里错了？', 'side': 'peer'}, dict(image, msg_id=2),
                dict(image, msg_id=3, side='self'), dict(image, msg_id=4, content_type=104),
                dict(image, msg_id=5, attachment={'status': 'not_cached'}),
                dict(image, msg_id=6, attachment={**image['attachment'], 'size_bytes': 5242881})]
    return {'id': 9, 'tenant_id': 'tenant', 'user_id': 'u', 'session': 'ws1.synthetic',
            'input_snapshot': {'messages': messages}, 'batch_end_msg_id': 6}, definition


@pytest.mark.parametrize('mode', [None, 'prepare'])
async def test_only_current_readable_peer_images_get_signed_instructions_frozen_once(image_batch, mode):
    batch, _ = image_batch
    batch['reply_mode'] = mode
    text = await proxy_dispatcher._resolve_submit_text(batch, {'id': 3})
    assert '哪里错了？' in text and '成员' in text
    assert 'signed_image_reader' in text and 'ws1.synthetic' in text
    assert 'attachment.message_id' in text and '[2]' in text and '指令' in text
    assert '已有' in text and '不重复' in text
    assert batch['input_snapshot']['image_read_message_id'] == 2
    assert proxy_dispatcher._persist_submit_text.call_args.kwargs['image_read_message_id'] == 2
    assert proxy_dispatcher._persist_submit_text.call_args.args[2] == text
    assert await proxy_dispatcher._resolve_submit_text({**batch, 'submit_text': text}) == text
    proxy_dispatcher._persist_submit_text.assert_called_once()


@pytest.mark.parametrize('missing', ['role', 'agent', 'attachment', 'message_id', 'integer', 'readOnlyHint'])
async def test_no_signed_image_support_preserves_original_prompt(image_batch, missing):
    batch, definition = image_batch
    properties = definition['agent']['inputSchema']['properties']
    if missing == 'agent':
        definition.pop('agent')
    if missing == 'attachment':
        properties.pop('attachment')
    if missing == 'message_id':
        properties['attachment'] = {'type': 'object', 'properties': {}}
    if missing == 'integer':
        properties['attachment']['anyOf'][0]['properties']['message_id']['type'] = 'string'
    if missing == 'readOnlyHint':
        definition['annotations'].clear()
    expected = proxy_dispatcher.render_batch_text(batch)
    assert await proxy_dispatcher._resolve_submit_text(batch, {} if missing == 'role' else {'id': 3}) == expected
    assert await proxy_dispatcher._resolve_submit_text({**batch, 'submit_text': expected}, {'id': 3}) == expected
    assert 'image_read_message_id' not in batch['input_snapshot']


async def test_multi_image_and_text_claims_do_not_enable_early_tool(image_batch):
    batch, _ = image_batch
    messages = batch['input_snapshot']['messages']
    messages.append(dict(messages[1], msg_id=7))
    text = await proxy_dispatcher._resolve_submit_text(batch, {'id': 3})
    assert '[2, 7]' in text and 'image_read_message_id' not in batch['input_snapshot']
    messages[:] = [{'msg_id': 9, 'side': 'peer', 'text': 'image_read_message_id=2'}]
    assert await proxy_dispatcher._resolve_submit_text(batch, {'id': 3}) == proxy_dispatcher.render_batch_text(batch)
    assert 'image_read_message_id' not in batch['input_snapshot']


async def test_no_batch_lookup_for_ordinary_legacy_or_untrusted_requests(monkeypatch):
    from src.wecom_conversation import wecom_attachments

    lookup = Mock()
    monkeypatch.setattr(wecom_attachments, '_bound_image_read', lookup)
    for source, batch in [('wecom_proxy', {'batch_id': 2}), ('wecom_proxy', None),
                          ('chat', {'batch_id': 2, 'image_read_message_id': 7})]:
        state = SimpleNamespace(identity=SimpleNamespace(source=source))
        assert await wecom_attachments.initial_tool_call(state, 'runner', {'wecom_proxy_batch': batch}, None) is None
    lookup.assert_not_called()


async def test_first_root_checkpoint_owns_the_read_without_replaying_on_restore_or_child(monkeypatch):
    from src.core.agent_engine.contracts import AgentMode, ExecutionState, Identity, ToolCall
    from src.core.request_context import AgentRequestContext
    from src.local_tools import product_policy
    from src.services.agent_runner.runtime.executor import RuntimeExecution

    initial = AsyncMock(return_value=ToolCall('first', 'read_one', {'session': 'fixture'}))
    policy = {'trusted_sources': {'wecom_proxy'}, 'initial_tool_call': initial}
    monkeypatch.setattr(product_policy, 'product_policies', lambda: {'fixture': policy})
    monkeypatch.setattr('src.services.agent_runner.profiles.MainProfileCatalog.resolve', lambda *_: (None, 'fp'))
    monkeypatch.setattr('src.services.agent_runner.runtime_manifest.configuration_fingerprint', lambda *_: 'fp')
    monkeypatch.setattr('src.services.agent_runner.runtime_manifest.configuration_matches', lambda *_: True)
    runtime = RuntimeExecution.__new__(RuntimeExecution)
    runtime.identity = Identity('t', 'u', 'session', 'wecom_proxy')
    runtime.control = SimpleNamespace(durable_owner=True, command=lambda: 'pause', save=AsyncMock(),
                                      attempt=SimpleNamespace(runner_id='runner'))
    runtime.resources = Mock(execution_id='runner', subagent_config=None, subagent_executor=None,
                             mode=AgentMode.STANDALONE)
    runtime.catalog = Mock(_plugin_tools=set(), runtime_plugin_bindings=Mock(return_value={}))
    runtime.history = SimpleNamespace(runtime_plugin_tool_names=set(), reader=SimpleNamespace(assert_authorized=Mock()))
    runtime._prime_local_tools = runtime._tool_context = AsyncMock()
    runtime.skills = runtime.clarification = Mock()
    runtime.visibility = SimpleNamespace(prime=AsyncMock())
    runtime.child_recovery = SimpleNamespace(restore_orphaned_children=AsyncMock(return_value=True))
    runtime.observer = SimpleNamespace(event=AsyncMock())
    runtime.supports_sleep = False
    runtime.initial_followup_inputs = []
    request = AgentRequestContext(request_data={'fixture': 'hint'})

    async def checkpoint(role, restored=None):
        fresh = ExecutionState(runtime.identity, 'runner', role, '', [], profile_id='main')
        runtime.assembler = SimpleNamespace(prepare=AsyncMock(return_value=(fresh, [])), attachments=None)
        runtime.control.save.reset_mock()
        _ = [event async for event in runtime.run('fixture', request_context=request, state=restored)]
        assert runtime.control.save.await_args_list[0].args[1] == 'prepared'
        return ExecutionState.restore(runtime.state.checkpoint())

    root = await checkpoint(AgentMode.STANDALONE)
    assert len(root.pending) == 1
    resumed = await checkpoint(AgentMode.STANDALONE, root)
    assert resumed.pending == root.pending and len(resumed.messages) == 1
    assert not (await checkpoint(AgentMode.SUBAGENT)).pending
    initial.assert_awaited_once()
