"""Internal workflows enqueue verified operations, without a server MCP registry."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.local_tools import repository
from src.local_tools.plugin_operations import PluginOperation, PluginOperationUnavailable
from src.local_tools.proxy_tool import LOCAL_PROXY_TOOL_CLASSES
from src.wecom_conversation import operations


def test_no_builtin_tool_registration():
    assert all(cls.provider_key != operations.PROVIDER for cls in LOCAL_PROXY_TOOL_CLASSES)


def test_internal_workflow_rebinds_signed_role_under_original_device_lock(monkeypatch):
    cursor = MagicMock()
    cursor.fetchone.return_value = {'id': 'original'}
    spec = PluginOperation(operations.PROVIDER, operations.SEND_TEXT,
                           {'name': 'arbitrary_signed_sender'}, 'sha256:manifest')
    monkeypatch.setattr(operations, 'required', lambda device, role: spec)
    monkeypatch.setattr(repository, 'lock_operation_admission', MagicMock())
    create = MagicMock(return_value='accepted')
    monkeypatch.setattr(repository, 'create_invocation_in_tx', create)
    result = operations.enqueue_in_tx(cursor, 'tenant', 'actor', 'original', operations.SEND_TEXT,
                                      {'session': 'ws1.fixture', 'text': 'hello'}, 'session',
                                      business_kind='scheduled', business_ref={'execution_id': 1})
    assert cursor.execute.call_args.args[1] == ('tenant', 'actor', 'original')
    assert create.call_args.args[4] == 'arbitrary_signed_sender'
    assert create.call_args.kwargs['business_ref'] == {
        'execution_id': 1, 'operation_role': operations.SEND_TEXT, 'plugin_manifest_digest': 'sha256:manifest'}
    assert result == 'accepted'


def test_internal_missing_role_enqueues_nothing(monkeypatch):
    cursor = MagicMock()
    cursor.fetchone.return_value = {'id': 'original'}
    monkeypatch.setattr(repository, 'lock_operation_admission', MagicMock())
    monkeypatch.setattr(operations, 'required', MagicMock(side_effect=PluginOperationUnavailable()))
    create = MagicMock()
    monkeypatch.setattr(repository, 'create_invocation_in_tx', create)
    with pytest.raises(repository.DeviceOperationUnresolved, match='LOCAL_DEVICE_UNSUPPORTED'):
        operations.enqueue_in_tx(cursor, 'tenant', 'actor', 'original', operations.SEND_TEXT, {'text': 'hello'})
    create.assert_not_called()


def test_plugin_role_does_not_change_server_billing_rules(monkeypatch):
    from src.local_tools import pricing

    monkeypatch.setattr(pricing.settings, 'boss_tool_billing', SimpleNamespace(
        enabled=True, default_credit_price=42, tool_credit_prices={}))
    assert pricing.tool_credit_price('arbitrary_signed_sender', provider_key=operations.PROVIDER) == 0
    assert pricing.tool_credit_price('arbitrary_signed_sender', provider_key='other') == 42
