"""Only public answer text can arrive before the final provider receipt."""
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from src.llm.errors import ProviderResponseInvalid
from src.llm.providers.deepseek import DeepSeekProvider
from src.llm.providers.qwen import QwenProvider
from src.llm.answer_stream import answer_preview


def frame(delta, finish=None, usage=None):
    choices = [] if delta is None else [{'delta': delta, 'finish_reason': finish, 'index': 0}]
    return ('data: ' + json.dumps({'id': 'response', 'choices': choices, 'usage': usage}) + '\n\n').encode()


DONE = b'data: [DONE]\n\n'
USAGE = {'prompt_tokens': 30, 'completion_tokens': 6, 'total_tokens': 36}
TOOLS = [{'type': 'function', 'function': {'name': 'read', 'parameters': {'type': 'object'}}}]


def provider_http(monkeypatch, chunks):
    requests = []

    class ResponseStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            async for part in chunks():
                yield part

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=ResponseStream())

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    return requests


@pytest.mark.asyncio
@pytest.mark.parametrize('provider_type,model', [(DeepSeekProvider, 'deepseek-chat'), (QwenProvider, 'qwen-plus')])
async def test_public_content_precedes_final_frame_but_accounting_waits_for_usage(monkeypatch, provider_type, model):
    provider = provider_type(api_key='fixture', model=model)
    release = asyncio.Event()
    published = asyncio.Event()
    previews = []

    async def preview(text):
        previews.append(text)
        published.set()

    async def chunks():
        yield frame({'reasoning_content': 'private'})
        yield frame({'content': '第一段'})
        await release.wait()
        yield frame({'content': '第二段'}, 'stop', USAGE if provider_type is DeepSeekProvider else None)
        if provider_type is QwenProvider:
            yield frame(None, usage=USAGE)
        yield DONE

    requests = provider_http(monkeypatch, chunks)
    with answer_preview(preview):
        task = asyncio.create_task(provider.chat(messages=[], tools=TOOLS))
        try:
            await asyncio.wait_for(published.wait(), 2)
            assert not task.done()
            assert previews == ['第一段']
        finally:
            release.set()
        result = await task
    assert len(requests) == 1 and requests[0]['stream'] and requests[0]['tools']
    assert result['content'] == '第一段第二段'
    assert result['usage']['completion_tokens'] == 6 and result['_provider_usage_reported']


@pytest.mark.asyncio
async def test_late_parallel_tools_withdraw_text_without_exposing_arguments(monkeypatch):
    async def chunks():
        yield frame({'content': '查询中'})
        yield frame({'tool_calls': [
            {'index': i, 'id': f'c{i}', 'function': {'name': 'read', 'arguments': '{"file":'}}
            for i in range(2)]})
        yield frame({'tool_calls': [
            {'index': i, 'function': {'arguments': str(i) + '}'}}
            for i in (1, 0)]}, 'tool_calls', USAGE)
        yield DONE

    provider_http(monkeypatch, chunks)
    preview = AsyncMock()
    with answer_preview(preview):
        result = await DeepSeekProvider(api_key='fixture').chat(messages=[], tools=TOOLS)
    assert [call.args[0] for call in preview.await_args_list] == ['查询中', '']
    assert [json.loads(call['function']['arguments']) for call in result['tool_calls']] == [
        {'file': 0}, {'file': 1}]
    assert result['finish_reason'] == 'tool_calls'


@pytest.mark.asyncio
@pytest.mark.parametrize('content', ['截断', '[{"id":"a","tool_result":"private"}]', '<!--process-->private'])
async def test_broken_stream_never_confirms_partial_text_or_publishes_tool_echo(monkeypatch, content):
    async def chunks():
        yield frame({'content': content})

    provider_http(monkeypatch, chunks)
    preview = AsyncMock()
    with answer_preview(preview), pytest.raises(ProviderResponseInvalid):
        await DeepSeekProvider(api_key='fixture').chat(messages=[], tools=TOOLS)
    assert [call.args[0] for call in preview.await_args_list] == (['截断', ''] if content == '截断' else [])


@pytest.mark.asyncio
async def test_markdown_snapshots_coalesce_tokens_and_reset_on_retry(monkeypatch):
    attempt = 0
    clock = 1

    async def chunks():
        nonlocal attempt, clock
        attempt += 1
        if attempt == 1:
            yield frame({'content': 'partial'})
            yield b'data: {invalid}\n\n'
            return
        yield frame({'content': '['})
        yield frame({'content': '链接]'})
        yield frame({'content': '(#target)'})
        clock += 1
        yield frame({'content': '。'}, 'stop', USAGE)
        yield DONE

    monkeypatch.setattr('src.llm.answer_stream.monotonic', lambda: clock)
    provider_http(monkeypatch, chunks)
    provider = DeepSeekProvider(api_key='fixture')
    preview = AsyncMock()
    with answer_preview(preview):
        with pytest.raises(ProviderResponseInvalid):
            await provider.chat(messages=[], tools=TOOLS)
        result = await provider.chat(messages=[], tools=TOOLS)
    assert [call.args[0] for call in preview.await_args_list] == ['partial', '', '[链接]', result['content']]
    assert result['content'] == '[链接](#target)。'


@pytest.mark.asyncio
@pytest.mark.parametrize('model,stream', [('qwen-plus', True), ('qwen-vl-plus', False)])
async def test_json_proxy_and_unsupported_models_deliver_once_without_preview(monkeypatch, model, stream):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'choices': [{'message': {'role': 'assistant', 'content': '一次交付'},
                                                     'finish_reason': 'stop'}], 'usage': USAGE})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    preview = AsyncMock()
    with answer_preview(preview):
        result = await QwenProvider(api_key='fixture', model=model).chat(messages=[], tools=TOOLS)
    preview.assert_not_awaited()
    assert result['content'] == '一次交付' and len(requests) == 1
    assert bool(requests[0].get('stream')) == stream and requests[0]['tools']
