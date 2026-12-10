"""Monitor authority lives in the original root, never in group/model data."""

import copy
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from src.wecom_conversation.operations import POLL_GROUP, READ_ONE, SEND_FILE, SEND_IMAGE, SEND_TEXT, DeviceCall
from src.local_tools.lifecycle import local_operation_scope
from src.local_tools.repository import DeviceOperationUnresolved
from src.services.agent_runner.ownership import LeaseLost
from src.wecom_conversation.wecom_device_binding import RESOURCE, bound_device, bind_or_validate


def task():
    row = dict(runner_id='root-a', tenant_id='tenant', user_id='user', session_id='session',
               source='chat', session_kind='web')
    identity = {key: row[key] for key in ('tenant_id', 'user_id', 'session_id', 'source', 'session_kind')}
    root = {'execution_id': row['runner_id'], 'identity': identity, 'resources': {}}
    return row, {'execution': root}


def pin(row, checkpoint):
    assert not bind_or_validate(checkpoint, row, POLL_GROUP, 'wecom', 'device-a', {'target_name': 'Synthetic'})


@pytest.mark.parametrize('change', ['runner_id', 'identity', 'version', 'device_id'])
def test_marker_cannot_be_borrowed_between_roots_or_identities(change):
    row, checkpoint = task()
    pin(row, checkpoint)
    marker = checkpoint['execution']['resources'][RESOURCE]
    marker[change] = {'runner_id': 'other', 'identity': {}, 'version': True, 'device_id': ''}[change]
    with pytest.raises(LeaseLost):
        bound_device(checkpoint['execution'], row['runner_id'], checkpoint['execution']['identity'])


def test_pin_is_root_only_and_wecom_scope_cannot_fall_back_to_name_or_media():
    row, checkpoint = task()
    pin(row, checkpoint)
    original = copy.deepcopy(checkpoint)
    for tool, device, args in [('wecom_probe', 'device-b', {}),
                               (SEND_TEXT, 'device-a', {'target_name': 'Synthetic', 'text': 'x'}),
                               (SEND_IMAGE, 'device-a', {}), (SEND_FILE, 'device-a', {})]:
        with pytest.raises(DeviceOperationUnresolved):
            bind_or_validate(checkpoint, row, tool, 'wecom', device, args)
    assert bind_or_validate(checkpoint, row, SEND_TEXT, 'wecom', 'device-a',
                            {'target_name': 'Synthetic', 'text': 'generated', 'group_cursor': 'opaque'})
    assert checkpoint == original
    assert not bind_or_validate(checkpoint, row, 'boss_goto', None, 'other', {})


def test_v2_daily_first_bind_uses_accepted_device_even_after_selection_changes():
    """The row locked by invocation bind fixes A; a caller cannot bind selected B."""
    row, checkpoint = task()
    row['input'] = {'request_data': {
        'wecom_task_device': 'device-a',
        'wecom_conversation_business': {'schema_version': 2, 'kind': 'daily',
                                        'device': 'device-a'}}}
    with pytest.raises(DeviceOperationUnresolved):
        bind_or_validate(checkpoint, row, READ_ONE, 'wecom',
                         'device-b', {'session': 'ws1.one'})
    assert checkpoint['execution']['resources'] == {}
    assert bind_or_validate(checkpoint, row, READ_ONE, 'wecom',
                            'device-a', {'session': 'ws1.one'})
    assert bound_device(checkpoint['execution'], row['runner_id'],
                        checkpoint['execution']['identity']) == 'device-a'


def test_poll_price_is_zero_even_when_unlisted_tool_default_is_paid(monkeypatch):
    from src.local_tools import pricing
    monkeypatch.setattr(pricing.settings.boss_tool_billing, 'enabled', True)
    monkeypatch.setattr(pricing.settings.boss_tool_billing, 'default_credit_price', 99)
    assert pricing.tool_credit_price('arbitrary_group_observation', provider_key='wecom') == 0


def test_bounded_poll_page_is_preserved_as_parseable_json_beyond_generic_tail_cut():
    data = {'context_messages': [], 'new_messages': [{'text': '匿名'*5000}], 'cursor': 'opaque-tail'}
    result = DeviceCall(POLL_GROUP)._map_terminal({'id': 'inv', 'state': 'succeeded', 'effect': 'none',
        'result_json': {'success': True, 'data': data}})
    assert result['data']['cursor'] == 'opaque-tail'


def test_repeated_fact_retirement_keeps_five_latest_group_cursors_and_one_root_pin_bounded():
    from src.core.agent_engine.contracts import AgentMode, ExecutionState, Identity, ToolCall, ToolFact
    from src.services.agent_runner.continuous_history import compact_facts
    from src.services.agent_runner.contracts import canonical_json
    row, checkpoint = task()
    pin(row, checkpoint)
    state = ExecutionState(Identity('tenant', 'user', 'session'), row['runner_id'], AgentMode.STANDALONE, 'prompt', [])
    marker = copy.deepcopy(checkpoint['execution']['resources'][RESOURCE])
    state.resources[RESOURCE] = marker
    for generation in range(100):
        for ordinal in range(50):
            group = 'Synthetic-'+str(ordinal % 5)
            call = ToolCall(
                f'{generation}-{ordinal}', 'wecom_group_poll', {'target_name': group, 'cursor': 'previous'})
            state.tools[call.id] = ToolFact(call, phase='completed', result_recorded=True,
                result={'data': {'cursor': f'cursor-{generation}-{ordinal}'}})
            state.resources.setdefault('tool_cursor_orders', {})[call.id] = [generation, ordinal]
        compact_facts(state)
        assert len(state.tools) <= 32
        assert len(state.resources['continuous_cursors']) == 5
        assert len(state.resources['tool_cursor_orders']) <= 32
        assert state.resources[RESOURCE] == marker
    for group in range(5):
        key = canonical_json(['wecom_group_poll', {'target_name': 'Synthetic-'+str(group)}])
        assert state.resources['continuous_cursors'][key]['/data/cursor'] == f'cursor-99-{45+group}'


@pytest.mark.asyncio
async def test_admin_metadata_preserves_existing_builtin_catalog(monkeypatch):
    from src.api import agent_definitions
    from src.core import agent
    from src.local_tools import repository
    from src.tools.registry import ToolRegistry

    original = ['read', 'boss_filter', 'boss_overlay_inspect']
    registry = ToolRegistry()
    for name in original:
        registry.register(SimpleNamespace(name=name, display_name=name, description=name))
    monkeypatch.setattr(agent_definitions, '_require_admin', lambda request: {'tenant_id': 't', 'user_id': 'u'})
    monkeypatch.setattr(repository, 'list_devices', lambda tenant_id, user_id: [])
    monkeypatch.setattr(agent, 'master_agent', SimpleNamespace(tool_registry=registry, _tool_controls=None))
    result = await agent_definitions.list_tools_meta(SimpleNamespace(state=SimpleNamespace(tenant_id='t')))
    items = {item['id'] for item in json.loads(result.body)['data']}
    assert items == {'read', 'boss_filter'}
    assert registry.list_tools() == original
