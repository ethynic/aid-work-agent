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
    definition = {'name': 'signed_image_reader', 'annotations': {'readOnlyHint': True},
                  'agent': {'description': 'Read only', 'inputSchema': {'type': 'object', 'properties': properties}}}
    monkeypatch.setattr(plugin_operations, 'device_operations',
                        lambda device, provider: {READ_ONE: SimpleNamespace(definition=definition)} if device else {})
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
