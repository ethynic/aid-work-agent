"""One serialized checkpoint owner shared by a runner and all owned children."""

import asyncio
import copy
import time
from datetime import datetime, timezone
from loguru import logger
from .ownership import LeaseLost, StopRequested
from .wait_identity import owned_wait_id
from src.core.agent_engine.contracts import CheckpointFailure


class DurableControl:
    durable_owner = True

    def __init__(self, repository, attempt, row):
        self.repository, self.attempt = repository, attempt
        self.revision = row['revision']
        self.snapshot = copy.deepcopy(row['public_snapshot'])
        self._clear_draft()
        self.lock = asyncio.Lock()
        self.cancel_requested = row['cancel_requested']
        self.pause_requested = row.get('pause_requested',False)
        self.stopped = False
        self.state = None
        self.envelope = copy.deepcopy(row.get('checkpoint') or {})
        self.usage_scope = None
        self.plan_manager = None
        self.authorization_check = None
        self.prepared_source = None
        self.tool_started = {}
        self.started_at = time.monotonic()
        self.active_attempt = row['status'] == 'running'

    def capture_duration(self, envelope=None):
        envelope = self.envelope if envelope is None else envelope
        durations = envelope.pop('attempt_durations_ms',{})
        previous_attempt = envelope.get('duration_attempt')
        if previous_attempt is None:
            envelope['completed_duration_ms'] = sum(value for key,value in durations.items()
                if str(key)!=str(self.attempt.number))
        elif previous_attempt != self.attempt.number:
            envelope['completed_duration_ms'] = envelope.get('execution_duration_ms',0)
        envelope['duration_attempt'] = self.attempt.number
        if self.active_attempt:
            envelope['execution_duration_ms'] = envelope.get('completed_duration_ms',0) + max(
                0,int((time.monotonic()-self.started_at)*1000))
        return envelope['execution_duration_ms']

    async def _authorize_execution(self, profile_id=None):
        if self.authorization_check is not None:
            await self.authorization_check(profile_id)

    def _check_usage(self):
        if self.usage_scope is not None:
            self.usage_scope.check()

    def command(self):
        return 'cancel' if self.cancel_requested else 'pause' if self.pause_requested or self.stopped else None

    async def authorize_dispatch(self, profile_id=None):
        self._check_usage()
        from .continuous_lifecycle import before_dispatch
        await before_dispatch(self)
        if self.stopped:
            raise LeaseLost('RUNNER_WORKER_STOPPED')
        await self._authorize_execution(profile_id)
        try:
            kwargs={'source_prepared':self.prepared_source} if self.prepared_source is not None else {}
            row = await asyncio.to_thread(self.repository.assert_dispatch, self.attempt,**kwargs)
        except StopRequested as error:
            if error.command == 'pause':
                self.pause_requested = True
            else:
                self.cancel_requested = True
            raise
        self.pause_requested = row.get('pause_requested',False)

    def interrupt(self):
        # Internal shutdown/lease loss is not a user cancellation of a device job.
        self.stopped = True

    def _capture(self, state):
        self.capture_duration()
        self.decorate_wait(state)
        self.state = state
        self.envelope['version'] = 1
        self.envelope.pop('unstarted', None)
        pending_inputs = self.envelope.get('pending_root_inputs') or []
        queued_ids = {(message.get('metadata') or {}).get('control_id')
                      for message in state.followup_messages + state.messages if message.get('role')=='user'}
        if any((message.get('metadata') or {}).get('control_id') not in queued_ids for message in pending_inputs):
            raise CheckpointFailure('CONTINUATION_INPUT_NOT_ATTACHED')
        self.envelope.pop('pending_root_inputs', None)
        inputs = state.resources.get('continuation_inputs',{})
        for message in state.messages:
            if message.get('role') == 'user':
                control_id = (message.get('metadata') or {}).get('control_id')
                if control_id in inputs:
                    inputs[control_id] = 'appended'
        self.envelope['execution'] = state.checkpoint()
        if state.resources.get('history_version') == 1:
            self.snapshot['history_version'] = 1
            self.snapshot['history_revision'] = sum(state.resources.get(key,0) for key in
                ('history_offset','artifact_history_offset','archived_child_count'))
        self.snapshot.update(output=state.output, images=copy.deepcopy(state.images),
                             waiting=copy.deepcopy(state.waiting), iteration=state.iteration)
        return copy.deepcopy(self.envelope), copy.deepcopy(self.snapshot)

    def decorate_wait(self, state):
        if state.waiting and state.waiting.get('kind') in {'child_wait','child_clarification'}:
            child = state.children.get(state.waiting.get('tool_call_id')) or {}
            leaf = (child.get('checkpoint') or {}).get('waiting')
            if leaf:
                state.waiting['child_wait'] = copy.deepcopy(leaf)
        if state.waiting and not state.waiting.get('wait_id'):
            wait = state.waiting
            wait['wait_id'] = owned_wait_id(self.attempt.runner_id, state.execution_id, wait)
            wait['target_execution_id'] = state.execution_id
        if state.waiting and state.waiting.get('kind')=='clarification':
            # AskForm 关联 wait_id（设计 §4.4）：form 由 ask_user 工具生成时不携带
            # 等待身份，在此统一补齐；无 form 的旧 clarify 零变化。
            form = state.waiting.get('form')
            if (isinstance(form, dict) and state.waiting.get('wait_id')
                    and not form.get('wait_id')):
                form['wait_id'] = state.waiting['wait_id']
            questions = self.snapshot.setdefault('clarificationQuestions',[])
            if not any(item['wait_id']==state.waiting['wait_id'] for item in questions):
                item = {'message_id':state.waiting['wait_id']+':assistant',
                    'wait_id':state.waiting['wait_id'],'text':state.waiting.get('question',''),
                    'created_at':datetime.now(timezone.utc).isoformat()}
                form = state.waiting.get('form')
                if isinstance(form,dict) and isinstance(form.get('form_id'),str) and form['form_id']:
                    # 表单引用：问题文本沿用既有结构，历史/通知经 form_id 定位
                    # 同一 wait 的表单元数据（wait.form 本体走快照白名单投影）。
                    item['form_id'] = form['form_id']
                questions.append(item)

    async def _save_locked(self, state, boundary):
        self._check_usage()
        if self.stopped:
            raise LeaseLost('RUNNER_WORKER_STOPPED')
        try:
            if boundary in {'before_model','before_tool','child.before_model','child.before_tool'}:
                from .continuous_lifecycle import before_dispatch
                await self._authorize_execution()
                await before_dispatch(self,state)
                activation = self.envelope.get('timer_activation')
                if activation:
                    activation['action_started'] = True
            if self.plan_manager is not None:
                plan = await asyncio.to_thread(self.plan_manager.get_plan,state.identity.session_id)
                self.envelope['business_plan'] = plan.model_dump(mode='json') if plan is not None else None
                state.plan_ref = plan.plan_id if plan is not None else None
            # Keep the last preview through usage/llm_call writes so that the
            # UI never flashes back to an empty reply before content is applied.
            if boundary not in {'model_usage', 'event'}:
                self._clear_draft()
            checkpoint, snapshot = self._capture(state)
            row = await asyncio.to_thread(self.repository.save_checkpoint, self.attempt,
                self.revision, checkpoint, snapshot,
                dispatch=boundary in {'before_model', 'before_tool'})
        except StopRequested as error:
            self.pause_requested = error.command == 'pause'
            self.cancel_requested = error.command == 'cancel'
            # This boundary precedes all IO, so the dispatch intent was never
            # committed and remains safe to retry after an acknowledged pause.
            if boundary == 'before_tool' and state.pending:
                state.tools[state.pending[0].id].phase = 'prepared'
            if boundary == 'before_model' and state.model_calls:
                state.model_calls[-1]['phase'] = 'not_started'
            raise
        self.revision = row['revision']
        self.snapshot = copy.deepcopy(row['public_snapshot'])
        self.cancel_requested = row['cancel_requested']
        self.pause_requested = row.get('pause_requested',False)

    def _clear_draft(self):
        self.snapshot.pop('draft_output', None)
        self.snapshot.pop('draft_attempt', None)

    async def publish_draft(self, text):
        """Best-effort UI only. A preview failure must not replay a billed call."""
        async with self.lock:
            if not text:
                self._clear_draft()
            if self.stopped or self.command():
                return
            try:
                await asyncio.to_thread(self.repository.save_draft, self.attempt, text)
                if text:
                    self.snapshot.update(draft_output=text, draft_attempt=self.attempt.number)
            except Exception as error:
                logger.warning("Runner 预览更新失败: {}", type(error).__name__)

    async def save(self, state, boundary):
        async with self.lock:
            # Capture inside the shared lock; a queued old child snapshot cannot
            # overwrite a newer root/child checkpoint or its event projection.
            await self._save_locked(state, boundary)

    async def project(self, state, event):
        async with self.lock:
            from src.core.agent_events import extract_downloadable_files
            kind = event.get('type')
            call_id = event.get('toolCallId')
            if kind == 'tool_start' and call_id:
                self.tool_started[call_id] = time.monotonic()
            elif kind == 'tool_result' and call_id and call_id in self.tool_started:
                self.envelope.setdefault('tool_durations',{})[call_id] = int(
                    (time.monotonic()-self.tool_started.pop(call_id))*1000)
            if kind in {'progress','tool_result','tool_start','thinking','clarification'}:
                self.envelope.setdefault('presentation',{}).setdefault('progressMessages',[]).append(copy.deepcopy(event))
                for file in extract_downloadable_files(event):
                    self.envelope['presentation'].setdefault('downloadableFiles',[]).append(file)
            elif kind == 'verbose':
                entries = self.envelope.setdefault('presentation',{}).setdefault('verboseMessages',[])
                if event.get('eventId') and not any(item['eventId']==event['eventId'] for item in entries):
                    entries.append({key:copy.deepcopy(event.get(key)) for key in ('eventId','data','source','timestamp','delivery')})
            # Public UI projection has no tool arguments, provider payloads,
            # model prompts or private execution resources.
            presentation = self.envelope.get('presentation') or {}
            from .presentation import progress_display, project_user_event
            self.snapshot['progressMessages'] = [
                progress_display(item) for item in presentation.get('progressMessages',[])]
            project_user_event(self.snapshot, event)
            self.snapshot['downloadableFiles'] = copy.deepcopy(presentation.get('downloadableFiles') or [])
            self.snapshot['verboseMessages'] = copy.deepcopy(presentation.get('verboseMessages') or [])
            if event.get('type') == 'progress':
                self.snapshot['progress'] = event.get('data')
            elif event.get('type') == 'response':
                self.snapshot['output'] = event.get('data', state.output)
            await self._save_locked(state, 'event')

    async def park(self, state, status):
        async with self.lock:
            self._check_usage()
            if self.stopped:
                raise LeaseLost('RUNNER_WORKER_STOPPED')
            from .continuous_lifecycle import before_park
            await before_park(self,state)
            self._clear_draft()
            checkpoint, snapshot = self._capture(state)
            if status == 'paused' and self.pause_requested and not getattr(self,'credit_paused',False):
                from .recovery_repository import RecoveryRepository
                row = await asyncio.to_thread(RecoveryRepository(self.repository.connection_factory).acknowledge_pause,
                    self.attempt,self.revision,checkpoint,snapshot)
            else:
                try:
                    row = await asyncio.to_thread(self.repository.park, self.attempt,
                        self.revision, status, checkpoint, snapshot)
                except Exception as error:
                    from .contracts import RunnerError
                    if not isinstance(error,RunnerError) or error.code!='SLEEP_UNSAFE_BOUNDARY':
                        raise
                    # A failed safe-point check is a failed sleep, never a
                    # timer and never proof that uncertain siblings completed.
                    from .durable_sleep import nodes
                    from src.core.agent_engine.contracts import ExecutionState,Outcome
                    for node in nodes(checkpoint['execution']):
                        wait=node.get('waiting') or {}
                        if wait.get('kind')=='timer':
                            node['tools'][wait['tool_call_id']].update(phase='completed',success=False,
                                result={'success':False,'error_code':'SLEEP_UNSAFE_BOUNDARY'})
                            node['waiting']=None
                    state=ExecutionState.restore(checkpoint['execution'])
                    state.outcome=Outcome.WAITING
                    state.waiting={'kind':'verification','reason':'SLEEP_UNSAFE_BOUNDARY'}
                    checkpoint,snapshot=self._capture(state)
                    checkpoint.pop('durable_sleep',None)
                    row=await asyncio.to_thread(self.repository.park,self.attempt,self.revision,
                        'waiting',checkpoint,snapshot)
            self.revision = row['revision']
            self.envelope = copy.deepcopy(row['checkpoint'])
            self.snapshot = copy.deepcopy(row['public_snapshot'])
            return row

    async def stage(self, state, result):
        async with self.lock:
            self._check_usage()
            self._clear_draft()
            if state is not None:
                checkpoint, snapshot = self._capture(state)
            else:
                self.capture_duration()
                checkpoint, snapshot = copy.deepcopy(self.envelope), copy.deepcopy(self.snapshot)
            result = {**result, 'duration_ms': checkpoint.get('execution_duration_ms', 0)}
            row = await asyncio.to_thread(self.repository.stage_finalization, self.attempt,
                self.revision, checkpoint, result, snapshot)
            self.envelope = row['checkpoint']
            self.revision = row['revision']
            return row


class DurableObserver:
    def __init__(self, control, context_repository=None, trace_collector=None):
        self.control, self.context_repository = control, context_repository
        self.trace_collector = trace_collector

    async def model_usage(self, state, fact):
        # Actual provider facts were committed by the provider port. Engine usage
        # is an execution projection, not a second account/record owner.
        state.usage_watermark = len(state.model_calls)
        if self.context_repository is not None and not fact.get('child_execution_id'):
            count = int(fact['usage'].get('prompt_tokens', 0)) + int(fact['usage'].get('completion_tokens', 0))
            if count:
                # This is an observation of an already dispatched call, not
                # permission to start a new call after a user cancel request.
                if self.control.cancel_requested or self.control.pause_requested or self.control.stopped:
                    return
                await self.control.authorize_dispatch()
                await asyncio.to_thread(self.context_repository.update_context_tokens, count)

    async def event(self, state, event):
        from .presentation import redact_runtime_plugin_event
        if 'child_execution_id' not in event:
            redact_runtime_plugin_event(state, event)
        if self.trace_collector is not None:
            self.trace_collector.on_event(event)
        await self.control.project(self.control.state or state, event)
