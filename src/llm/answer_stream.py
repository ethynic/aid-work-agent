"""Web answer previews inside one observed tools-capable completion."""

from contextlib import contextmanager
from contextvars import ContextVar
import json
from time import monotonic

import httpx

from .errors import ProviderResponseInvalid

_preview = ContextVar('answer_preview', default=None)


@contextmanager
def answer_preview(publish):
    token = _preview.set(publish)
    try:
        yield
    finally:
        _preview.reset(token)


async def post_chat(client, url, *, headers, json_body, supports_preview=True):
    """Keep the ordinary response parser, logging and physical usage receipt."""
    publish = _preview.get()
    if publish is None or not supports_preview:
        return await client.post(url, headers=headers, json=json_body)

    request = {**json_body, 'stream': True, 'stream_options': {'include_usage': True}}
    async with client.stream('POST', url, headers=headers, json=request) as response:
        # A compatible proxy may return a complete JSON answer. Do not replay it.
        if not response.is_success or 'text/event-stream' not in response.headers.get('content-type', ''):
            await response.aread()
            return response
        try:
            completion = await _collect(response, publish)
        except (json.JSONDecodeError, TypeError, KeyError, AttributeError, IndexError):
            raise ProviderResponseInvalid('Invalid chat completion stream frame') from None
        return httpx.Response(200, json=completion, request=response.request)


async def _collect(response, publish):
    fragments = {'content': []}
    tools = {}
    result = {}
    finish = None
    visible = False
    next_update = 0
    try:
        async for line in response.aiter_lines():
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                break
            frame = json.loads(data)
            if frame.get('error'):
                raise ProviderResponseInvalid('Chat completion stream error')
            if frame.get('id'):
                result['id'] = frame['id']
            if frame.get('usage') is not None:
                result['usage'] = frame['usage']
            if not frame.get('choices'):
                continue  # Qwen sends a separate, usage-only frame.
            choice = frame['choices'][0]
            finish = choice.get('finish_reason') or finish
            delta = choice.get('delta') or {}
            for key in ('content', 'reasoning_content'):
                if isinstance(delta.get(key), str):
                    fragments.setdefault(key, []).append(delta[key])
            for part in delta.get('tool_calls') or []:
                call = tools.setdefault(part['index'], {'type': 'function', 'function': {'name': '', 'arguments': ''}})
                if part.get('id'):
                    call['id'] = part['id']
                function = part.get('function') or {}
                for key in ('name', 'arguments'):
                    call['function'][key] += function.get(key) or ''

            if tools or finish in {'length', 'tool_calls', 'content_filter'}:
                if visible:
                    await publish('')
                    visible = False
            elif delta.get('content') and monotonic() >= next_update:
                text = ''.join(fragments['content'])
                # Do not expose private process markup or JSON tool echoes.
                # A Markdown link can start with the same first character.
                start = text.lstrip()
                if not start or start == '[' or (start.startswith('[') and start[1:].lstrip().startswith('{')):
                    continue
                if '<!--' in text:
                    if visible:
                        await publish('')
                        visible = False
                    continue
                await publish(text)
                visible = True
                next_update = monotonic() + 0.3
        else:
            raise ProviderResponseInvalid('Chat completion stream disconnected')
        if not finish:
            raise ProviderResponseInvalid('Chat completion stream missing finish reason')
        message = {'role': 'assistant', **{key: ''.join(parts) for key, parts in fragments.items()}}
        if tools:
            message['tool_calls'] = [tools[i] for i in sorted(tools)]
        result['choices'] = [{'message': message, 'finish_reason': finish}]
        return result
    except BaseException:
        # A retry/failover starts afresh, never as a suffix of this attempt.
        if visible:
            await publish('')
        raise
