"""Atomic original-invocation binding for durable local-tool adapters.

The adapter supplies a branch/ordinal for each actual desktop operation. This
repository owns no tool heuristics, polling, healing or local-tool billing.
It is not yet installed in RuntimeFactory; recovery adapters will consume these
facts rather than restarting an entire proxy operation.
"""

import copy
from dataclasses import dataclass
import hashlib
import json
import uuid

from src.db.database import get_db_connection
from src.local_tools.repository import (create_invocation_in_tx, ResumeContinuationConflict,
    DeviceOperationUnresolved)
from .ownership import LeaseLost, lock_runner
from .repository import decoded
from .persistence_limits import capped_checkpoint_dumps


class LocalDispatchRejected(Exception):
    """A typed admission rejection whose entire binding transaction rolled back."""
    def __init__(self, reason):
        super().__init__('LOCAL_DISPATCH_REJECTED')
        self.reason = reason


def dispatch_rejection_result(reason):
    """Only typed, rollback-proven admission failures enter this business result."""
    stale = isinstance(reason, ResumeContinuationConflict)
    from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE, PLUGIN_CHANGED_MESSAGE
    message = ('该筛选引用已有后续批次，请使用最新结果；本次未派发。' if stale else
               '原设备未就绪或仍有待核对操作，本次未派发；请检查原设备及回执。')
    if str(reason) == 'RANKED_ACTION_CHANGED':
        from src.local_tools.ranked_greeting import MESSAGE
        message = MESSAGE
    if str(reason) == PLUGIN_CHANGED_CODE:
        message = PLUGIN_CHANGED_MESSAGE
    return {'success': False, 'code': 'STALE_CONTINUATION' if stale else str(reason),
        'effect': 'none', 'invocation_id': None,
        'data': {'latest_invocation_id': reason.invocation_id} if stale else None,
        'message': message}


def phase_binding(cursor, row, phase):
    """Find an original binding by both durable keys, including legacy torn facts."""
    reference = dict(runner_id=row['runner_id'], execution_id=phase.execution_id,
        tool_call_id=phase.tool_call_id, branch=phase.branch, ordinal=phase.ordinal)
    cursor.execute('''SELECT * FROM local_tool_invocations WHERE tenant_id=%s
        AND business_kind='agent_runner' AND (dedupe_key=%s OR business_ref @> %s::jsonb)''',
        (row['tenant_id'], phase.key(row['runner_id']), json.dumps(reference)))
    matches = cursor.fetchall()
    if len(matches) > 1:
        raise LeaseLost('LOCAL_PHASE_INVOCATION_CHANGED')
    return dict(matches[0]) if matches else None


@dataclass(frozen=True)
class LocalPhase:
    execution_id: str
    tool_call_id: str
    branch: str
    ordinal: int

    def __post_init__(self):
        if not all(isinstance(value, str) and value for value in (
                self.execution_id, self.tool_call_id, self.branch)):
            raise ValueError('LOCAL_PHASE_INVALID')
        if type(self.ordinal) is not int or self.ordinal < 0:
            raise ValueError('LOCAL_PHASE_INVALID')

    def key(self, runner_id):
        # JSON avoids ambiguous separators in call ids or adapter phase names.
        owner = json.dumps([runner_id, self.execution_id, self.tool_call_id,
                            self.branch, self.ordinal], separators=(',', ':'))
        return uuid.uuid5(uuid.NAMESPACE_URL, owner).hex


def _execution(checkpoint, expected_id, runner_id):
    root = checkpoint.get('execution')
    if not isinstance(root, dict):
        raise LeaseLost('LOCAL_EXECUTION_NOT_CHECKPOINTED')
    if root.get('execution_id') != runner_id:
        raise LeaseLost('LOCAL_ROOT_OWNER_MISMATCH')
    matches = []

    def visit(node):
        if node.get('execution_id') == expected_id:
            matches.append(node)
        for fact in node.get('children', {}).values():
            child = fact.get('checkpoint')
            if isinstance(child, dict):
                if child.get('execution_id') != fact.get('execution_id'):
                    raise LeaseLost('LOCAL_CHILD_OWNER_MISMATCH')
                visit(child)

    visit(root)
    if len(matches) != 1:
        raise LeaseLost('LOCAL_EXECUTION_OWNER_MISMATCH')
    return matches[0]


class LocalInvocationRepository:
    def __init__(self, connection_factory=get_db_connection):
        self.connection_factory = connection_factory

    def bind(self, attempt, revision, phase, *, device_id, tool_name, arguments,
             provider_key=None, deadline_at=None, authorization_epoch=None,
             execution_lane='standard', device_policy=None, recovery_deadline=None,
             automatic_provider=None, recovery_key=None, plugin_manifest_digest=None, operation_role=None):
        with self.connection_factory() as connection:
            try:
                return self._bind(attempt, revision, phase, device_id=device_id,
                    tool_name=tool_name, arguments=arguments, provider_key=provider_key,
                    deadline_at=deadline_at, authorization_epoch=authorization_epoch,
                    execution_lane=execution_lane, device_policy=device_policy,
                    recovery_deadline=recovery_deadline, automatic_provider=automatic_provider,
                    recovery_key=recovery_key, plugin_manifest_digest=plugin_manifest_digest,
                    operation_role=operation_role, connection=connection)
            except (ResumeContinuationConflict, DeviceOperationUnresolved) as error:
                # get_db_connection logs rollback errors while preserving the
                # original exception. Require an explicit successful rollback
                # here before granting the typed no-dispatch proof.
                connection.rollback()
                raise LocalDispatchRejected(error) from error

    def _bind(self, attempt, revision, phase, *, device_id, tool_name, arguments,
              provider_key=None, deadline_at=None, authorization_epoch=None,
              execution_lane='standard', device_policy=None, recovery_deadline=None,
              automatic_provider=None, recovery_key=None, plugin_manifest_digest=None, operation_role=None, connection=None):
        """Fence, insert/dedupe and associate the phase in one transaction.

        A slow invocation unique/device lock may consume the lease. Recheck the
        database clock after those waits and before committing; rollback also
        removes the new queued invocation so no desktop can claim it.
        The composition root must call under its shared checkpoint lock, then
        replace its local revision/envelope with the returned committed row.
        """
        # Freeze the caller's request before any database lock wait. The digest
        # and actual queued invocation must describe exactly the same input.
        arguments = json.loads(json.dumps(arguments, sort_keys=True,
            separators=(',', ':'), ensure_ascii=False, allow_nan=False))
        conn = connection
        cursor = conn.cursor()
        row = lock_runner(cursor, attempt.runner_id, attempt, dispatch=True)
        if row['revision'] != revision:
            raise LeaseLost('CHECKPOINT_REVISION_CHANGED')
        checkpoint = copy.deepcopy(row.get('checkpoint') or {})
        node = _execution(checkpoint, phase.execution_id, row['runner_id'])
        identity = node.get('identity') or {}
        if identity != {key: row[key] for key in (
                'tenant_id', 'user_id', 'session_id', 'source', 'session_kind')}:
            raise LeaseLost('LOCAL_EXECUTION_IDENTITY_MISMATCH')
        if not row['tenant_id'] or not row['user_id']:
            raise LeaseLost('LOCAL_BINDING_REQUIRES_USER_TENANT')
        fact = node.get('tools', {}).get(phase.tool_call_id) or {}
        if ((fact.get('call') or {}).get('id') != phase.tool_call_id
                or fact.get('phase') not in {'dispatching', 'waiting'}):
            raise LeaseLost('LOCAL_TOOL_NOT_DISPATCHED')

        from src.local_tools.product_policy import product_policies, product_policy
        bind_device = product_policy(provider_key).get('bind_device')
        pinned = bind_device(checkpoint, row, operation_role, provider_key, device_id, arguments,
                             tool_name=tool_name, original_call=fact.get('call')) if bind_device else False
        for policy in product_policies().values():
            if row.get('source') in policy['trusted_sources'] and (authorize := policy.get('authorize_dispatch')):
                authorize(cursor, row, operation_role, arguments)

        # A pre-existing row without its atomic checkpoint is an invariant
        # failure, never evidence that it is safe to enqueue another IO.
        key = phase.key(attempt.runner_id)
        previous = (node.get('resources', {}).get('local_invocations') or {}).get(key)
        if previous is None and phase_binding(cursor, row, phase) is not None:
            raise LeaseLost('LOCAL_INVOCATION_OWNER_VERIFICATION_REQUIRED')

        from src.local_tools.repository import lock_operation_admission
        lock_operation_admission(cursor, row['tenant_id'])
        cursor.execute("""SELECT * FROM local_tool_devices WHERE id=%s
            AND tenant_id=%s AND user_id=%s AND status='active' FOR UPDATE""",
            (device_id, row['tenant_id'], row['user_id']))
        device = cursor.fetchone()
        if not device:
            raise LeaseLost('LOCAL_DEVICE_OWNER_MISMATCH')
        if pinned or device_policy is not None:
            # last_seen_at is TIMESTAMP, populated from NOW() in this DB
            # session. Compare wall clocks in that same session timezone.
            cursor.execute('SELECT clock_timestamp()::timestamp AS now')
            now = cursor.fetchone()['now']
            if pinned:
                from src.local_tools.device_policy import device_ready_error
                reason = device_ready_error(dict(device), tool_name, now, require_selected=False,
                    **({'declared_provider': provider_key, 'plugin_manifest_digest': plugin_manifest_digest}
                       if plugin_manifest_digest is not None else {}))
            else:
                reason = device_policy(dict(device), now)
            if reason is not None:
                raise DeviceOperationUnresolved('LOCAL_DEVICE_' + reason.upper())
        key = phase.key(attempt.runner_id)
        intent = dict(device_id=str(device_id), tool_name=tool_name,
                      arguments=arguments, provider_key=provider_key,
                      deadline_at=deadline_at.isoformat() if deadline_at else None,
                      authorization_epoch=authorization_epoch,
                      execution_lane=execution_lane)
        if plugin_manifest_digest is not None:
            intent['plugin_manifest_digest'] = plugin_manifest_digest
        if operation_role is not None:
            intent['operation_role'] = operation_role
        intent_json = json.dumps(intent, sort_keys=True, separators=(',', ':'),
                                 ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(intent_json.encode()).hexdigest()
        from .auto_local_recovery import CHECKPOINT_KEY, reject_unknown_replay
        reject_unknown_replay(cursor, row, tool_name, arguments)
        phases = node.setdefault('resources', {}).setdefault('local_invocations', {})
        previous = phases.get(key)
        if previous is not None and previous.get('intent_digest') != digest:
            raise LeaseLost('LOCAL_PHASE_INTENT_CHANGED')
        reference = dict(runner_id=attempt.runner_id, execution_id=phase.execution_id,
                         tool_call_id=phase.tool_call_id, branch=phase.branch,
                         ordinal=phase.ordinal)
        if plugin_manifest_digest is not None:
            reference['plugin_manifest_digest'] = plugin_manifest_digest
        if operation_role is not None:
            reference['operation_role'] = operation_role
        invocation_id = create_invocation_in_tx(
            cursor, row['tenant_id'], row['user_id'], device_id, tool_name,
            arguments, row['session_id'], provider_key=provider_key,
            business_kind='agent_runner', business_ref=reference, dedupe_key=key,
            deadline_at=deadline_at, authorization_epoch=authorization_epoch,
            execution_lane=execution_lane, verify_binding=True,
        )
        if previous is not None and previous.get('invocation_id') != invocation_id:
            raise LeaseLost('LOCAL_PHASE_INVOCATION_CHANGED')
        # Same row lock remains held, but the database wall clock must advance.
        lock_runner(cursor, attempt.runner_id, attempt, dispatch=True)
        if recovery_deadline is not None:
            cursor.execute('SELECT clock_timestamp() AS now')
            if cursor.fetchone()['now'] >= recovery_deadline:
                raise DeviceOperationUnresolved('LOCAL_RECOVERY_DEADLINE')
        if previous is not None:
            return row
        phases[key] = {**reference, 'invocation_id': invocation_id,
                       'intent_digest': digest, 'request': json.loads(intent_json)}
        if automatic_provider:
            checkpoint.setdefault(CHECKPOINT_KEY, {})[key] = {
                **reference, 'provider': automatic_provider, 'invocation_id': invocation_id,
                'status': 'observing', 'step': tool_name, 'code': None, 'deadline': None,
            }
        if recovery_key:
            checkpoint[CHECKPOINT_KEY][recovery_key]['invocation_id'] = invocation_id
        cursor.execute("""UPDATE agent_runners SET checkpoint=%s::jsonb,
            revision=revision+1,updated_at=clock_timestamp()
            WHERE runner_id=%s RETURNING *""",
            (capped_checkpoint_dumps(checkpoint), attempt.runner_id))
        committed = decoded(cursor.fetchone())
        conn.commit()
        return committed
