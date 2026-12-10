"""The accepted daily device remains authoritative after selection changes."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.wecom_conversation import wecom_business_flow as flow
from src.wecom_conversation.operations import READ_ONE


@pytest.mark.asyncio
async def test_daily_preflight_accepts_healthy_original_after_selection_moves():
    identity = SimpleNamespace(tenant_id='tenant-a', user_id='user-a',
                               session_id='session-a', source='chat', session_kind='web')
    root_identity = vars(identity)
    control = SimpleNamespace(durable_owner=True, attempt=SimpleNamespace(runner_id='run-a'),
                              envelope={'execution': {'execution_id': 'run-a',
                                                      'identity': root_identity, 'resources': {}}})
    execution = SimpleNamespace(identity=identity, control=control)
    device_a = {'id': 'device-a', 'selected': False, 'status': 'active',
                'last_seen_at': datetime.now(timezone.utc)}
    device_b = {**device_a, 'id': 'device-b', 'selected': True}
    with (
        patch('src.local_tools.repository.list_devices', return_value=[device_b, device_a]),
        patch('src.wecom_conversation.operations.ready_error', return_value=None) as ready,
    ):
        await flow._verify_device_before_daily(execution, {'device': 'device-a'})
    ready.assert_called_once_with(device_a, (READ_ONE,), require_selected=False)


@pytest.mark.asyncio
async def test_daily_preflight_cannot_replace_missing_original_with_selected_device():
    identity = SimpleNamespace(tenant_id='tenant-a', user_id='user-a',
                               session_id='session-a', source='chat', session_kind='web')
    control = SimpleNamespace(durable_owner=True, attempt=SimpleNamespace(runner_id='run-a'),
        envelope={'execution': {'execution_id': 'run-a', 'identity': vars(identity), 'resources': {}}})
    execution = SimpleNamespace(identity=identity, control=control)
    with patch('src.local_tools.repository.list_devices',
               return_value=[{'id': 'device-b', 'selected': True, 'status': 'active'}]):
        with pytest.raises(flow.WecomSourceError):
            await flow._verify_device_before_daily(execution, {'device': 'device-a'})
