"""Runner storage transactions. No execution tasks or transport objects live here."""

import json
import uuid

import psycopg2
from loguru import logger

from src.application_runner_lifecycle import notify_runner_terminal
from src.db.database import get_db_connection
from .contracts import RunnerError, RunnerStatus, scope_key


from .persistence_limits import capped_checkpoint_dumps, capped_snapshot_dumps
from .public_view import decoded, local_recovery_applicable, public_runner, with_local_operation_facts
from .event_repository import EventRepository

# 绕过应用的 SQL 直插可以占用 queue_order 却不推进 BIGSERIAL 序列，此后正常
# 领号将持续撞 agent_runners_queue_order_key（2026-10-13 agent1 事故根因）。
# 对齐只取 GREATEST(max(queue_order), last_value)，保证序列只前进不回退。
QUEUE_ORDER_REALIGN_SQL = """SELECT setval('agent_runners_queue_order_seq',
    GREATEST((SELECT COALESCE(max(queue_order), 0) FROM agent_runners),
             (SELECT last_value FROM agent_runners_queue_order_seq)))"""


class RunnerRepository:
    def __init__(self, connection_factory=get_db_connection):
        self.connection_factory = connection_factory

    def assert_schema(self):
        with self.connection_factory() as conn:
            cursor = conn.cursor()
            for name in ("agent_runners", "agent_runner_session_claims", "agent_runner_usage_receipts",'agent_runner_controls',
                         'agent_runner_events'):
                cursor.execute("SELECT to_regclass(%s) AS name", (name,))
                if not cursor.fetchone()["name"]:
                    raise RuntimeError("AGENT_RUNNER_SCHEMA_REQUIRED")
            cursor.execute('SELECT event_seq,event_floor_seq,wake_at FROM agent_runners LIMIT 0')
            from src.notifications.repository import NotificationRepository
            NotificationRepository.assert_schema_in_tx(cursor)

    def submit(self, principal, request, profile_fingerprint, *, resolved_profile_id=None, execution_context=None,
               load_class=None):
        with self.connection_factory() as conn:
            try:
                row,created=self.submit_in_tx(conn.cursor(),principal,request,profile_fingerprint,
                    resolved_profile_id=resolved_profile_id,execution_context=execution_context,
                    load_class=load_class)
            except psycopg2.errors.UniqueViolation as error:
                # 仅自愈 queue_order 序列滞后；幂等键等其余唯一冲突照常抛出，
                # 幂等/所有权语义不变。
                if error.diag.constraint_name != 'agent_runners_queue_order_key':
                    raise
                conn.rollback()
                cursor = conn.cursor()
                cursor.execute(QUEUE_ORDER_REALIGN_SQL)
                realigned = cursor.fetchone()["setval"]
                conn.commit()
                logger.warning('AgentRunner queue_order sequence lagged behind direct-inserted rows; '
                               'realigned sequence to {} scope={} actor={}', realigned,
                               principal.scope_key, principal.actor_id)
                row,created=self.submit_in_tx(conn.cursor(),principal,request,profile_fingerprint,
                    resolved_profile_id=resolved_profile_id,execution_context=execution_context,
                    load_class=load_class)
            conn.commit()
            return row,created

    def submit_in_tx(self, cursor, principal, request, profile_fingerprint, *, resolved_profile_id=None,
                     execution_context=None, initial_checkpoint=None, load_class=None):
        identity=principal.identity
        runner_id='runner_'+uuid.uuid4().hex
        if identity.source=='scheduled':
            self._scheduled_acceptance_guard(cursor,principal,request)
        # 公开快照只存附件展示字段（control_repository.supplementalInputs 先例）；
        # 内联 content 仍在私有 input 列供 worker 装配，接口形状不变。
        snapshot={'input':{'message_id':runner_id+':user','text':request.text,
            'attachments':[{key:item.model_dump(mode='json')[key]
                            for key in ('file_id','name','type','mime_type','size')}
                           for item in request.attachments]},
            'progress':None,'output':'','images':[]}
        checkpoint = dict(initial_checkpoint if initial_checkpoint is not None else
            ({'execution_context':execution_context} if execution_context is not None else {}))
        checkpoint.setdefault('business_round_policy',{'version':1,'default_max_iterations':50})
        if request.execution_mode == 'continuous':
            checkpoint['continuous'] = {'version':1,'enabled':True,'source':'creation','policy_revision':1}
        cursor.execute("""INSERT INTO agent_runners
            (runner_id, tenant_id, scope_key, session_kind, session_id, actor_kind, actor_id, user_id,
             service_id, source, client_request_id, input_digest, input, profile_id, profile_fingerprint,
             record_id, public_snapshot, checkpoint, load_class)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb,%s::jsonb,%s)
            ON CONFLICT (scope_key, actor_kind, actor_id, source, client_request_id) DO NOTHING
            RETURNING *""", (runner_id, identity.tenant_id, principal.scope_key,
            identity.session_kind, identity.session_id, principal.actor_kind, principal.actor_id,
            identity.user_id, principal.service_id, identity.source, request.client_request_id,
            request.digest(), json.dumps(request.intent(), ensure_ascii=False), resolved_profile_id or request.profile_id,
            profile_fingerprint, "record_" + uuid.uuid4().hex, capped_snapshot_dumps(snapshot),
            capped_checkpoint_dumps(checkpoint), load_class or 'light'))
        row = cursor.fetchone()
        created = row is not None
        if row is None:
            cursor.execute("""SELECT * FROM agent_runners WHERE scope_key=%s AND actor_kind=%s
                AND actor_id=%s AND source=%s AND client_request_id=%s""",
                (principal.scope_key, principal.actor_kind, principal.actor_id, identity.source, request.client_request_id))
            row = cursor.fetchone()
            if row is None:
                raise RunnerError("IDEMPOTENCY_CONFLICT", 409)
            if row["input_digest"] != request.digest():
                raise RunnerError("IDEMPOTENCY_INPUT_MISMATCH", 409)
            self.assert_owner(principal, row)
        if created:
            row = EventRepository.notify_in_tx(cursor, None, after=decoded(row), kind="created")
        return decoded(row),created

    def get(self, runner_id):
        with self.connection_factory() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM agent_runners WHERE runner_id=%s", (runner_id,))
            row = decoded(cursor.fetchone())
            if row is None:
                raise RunnerError("RUNNER_NOT_FOUND", 404)
            return with_local_operation_facts(cursor, row)

    def find_request(self, principal, request):
        with self.connection_factory() as conn:
            cursor = conn.cursor()
            cursor.execute("""SELECT * FROM agent_runners WHERE scope_key=%s AND actor_kind=%s
                AND actor_id=%s AND source=%s AND client_request_id=%s""",
                (principal.scope_key, principal.actor_kind, principal.actor_id,
                 principal.identity.source, request.client_request_id))
            row = decoded(cursor.fetchone())
            if row and row["input_digest"] != request.digest():
                raise RunnerError("IDEMPOTENCY_INPUT_MISMATCH", 409)
            if row:
                self.assert_owner(principal, row)
            return with_local_operation_facts(cursor, row)

    def list_session(self, principal, limit=100, before_runner_id=None):
        identity = principal.identity
        with self.connection_factory() as conn:
            cursor = conn.cursor()
            where = """scope_key=%s AND session_kind=%s AND session_id=%s
                AND actor_kind=%s AND actor_id=%s AND user_id IS NOT DISTINCT FROM %s AND source=%s"""
            parameters = (principal.scope_key, identity.session_kind, identity.session_id,
                          principal.actor_kind, principal.actor_id, identity.user_id, identity.source)
            before = None
            if before_runner_id:
                cursor.execute("SELECT queue_order FROM agent_runners WHERE " + where + " AND runner_id=%s",
                               (*parameters, before_runner_id))
                previous = cursor.fetchone()
                if not previous:
                    raise RunnerError("CURSOR_NOT_FOUND", 404)
                before = previous["queue_order"]
            page_where = where + (" AND queue_order<%s" if before is not None else "")
            page_parameters = parameters + ((before,) if before is not None else ())
            cursor.execute("SELECT * FROM agent_runners WHERE " + page_where + " ORDER BY queue_order DESC LIMIT %s",
                           (*page_parameters, limit + 1))
            rows = [decoded(row) for row in cursor.fetchall()]
            has_more = len(rows) > limit
            page = rows[:limit]
            # Active ownership is returned independently of history pagination.
            # A queue backlog cannot hide the runner a refreshed page must follow.
            cursor.execute("SELECT * FROM agent_runners WHERE " + where + """ AND status IN
                ('running','waiting','paused','interrupted','finalizing') ORDER BY queue_order DESC""", parameters)
            active = [decoded(row) for row in cursor.fetchall()]
            page = [with_local_operation_facts(cursor, row) for row in page]
            active = [with_local_operation_facts(cursor, row) for row in active]
            return {"rows": page, "active": active, "has_more": has_more,
                    "next_cursor": page[-1]["runner_id"] if has_more else None}

    def cancel(self, principal, runner_id, reason=None):
        with self.connection_factory() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM agent_runners WHERE runner_id=%s FOR UPDATE", (runner_id,))
            row = decoded(cursor.fetchone())
            if row is None:
                raise RunnerError("RUNNER_NOT_FOUND", 404)
            self.assert_owner(principal, row)
            previous = row
            # 取消来源标记（观测投影用）：engine 周期性 save_checkpoint 会整体覆盖
            # checkpoint，cancel_reason 经 _preserve_server_checkpoint 跨保存保留。
            # 占位符顺序（running 分支）：automatic -> CANCEL_CHECKPOINT_KEY -> reason。
            if row["status"] == RunnerStatus.QUEUED.value:
                # No execution/claim/usage existed. Keep accepted input in its
                # projection; no chat/record/debit is fabricated for unstarted work.
                if reason:
                    checkpoint_set = ("jsonb_set(COALESCE(checkpoint,'{}'::jsonb),ARRAY['cancel_reason'],"
                                      "to_jsonb(%s::text))")
                    params: tuple = (reason, runner_id)
                else:
                    checkpoint_set = "checkpoint"
                    params = (runner_id,)
                cursor.execute(f"""UPDATE agent_runners SET status='cancelled', cancel_requested=TRUE,
                    settlement_status='settled', revision=revision+1, view_revision=view_revision+1,
                    control_revision=control_revision+1, updated_at=CURRENT_TIMESTAMP,
                    checkpoint={checkpoint_set},
                    finished_at=CURRENT_TIMESTAMP WHERE runner_id=%s RETURNING *""", params)
                row = decoded(cursor.fetchone())
            elif row["status"] not in ("completed", "failed", "cancelled") and not row["cancel_requested"]:
                from .auto_local_recovery import CANCEL_CHECKPOINT_KEY, publicly_automatic
                from src.config.settings import settings
                automatic = (row['status'] != 'finalizing' and publicly_automatic(row, row.get('checkpoint') or {},
                    settings.agent_runner.auto_local_recovery_providers, local_recovery_applicable(row)))
                base_set = ("CASE WHEN %s THEN jsonb_set(checkpoint,ARRAY[%s], 'true'::jsonb)"
                            " ELSE checkpoint END")
                if reason:
                    checkpoint_set = ("jsonb_set(COALESCE(" + base_set + ",'{}'::jsonb),"
                                      "ARRAY['cancel_reason'],to_jsonb(%s::text))")
                    params = (automatic, CANCEL_CHECKPOINT_KEY, reason, runner_id)
                else:
                    checkpoint_set = base_set
                    params = (automatic, CANCEL_CHECKPOINT_KEY, runner_id)
                cursor.execute(f"""UPDATE agent_runners SET cancel_requested=TRUE,
                    checkpoint={checkpoint_set},
                    view_revision=view_revision+1, control_revision=control_revision+1,
                    updated_at=CURRENT_TIMESTAMP WHERE runner_id=%s RETURNING *""", params)
                row = decoded(cursor.fetchone())
            if row['cancel_requested'] or row['status'] in ('completed','failed','cancelled'):
                from .control_repository import close_pending_controls
                close_pending_controls(cursor,runner_id,'CONTROL_EXECUTION_CLOSED')
                cursor.execute('''UPDATE agent_runners SET resume_control_id=NULL,pause_requested=FALSE,wake_at=NULL
                    WHERE runner_id=%s RETURNING *''',(runner_id,))
                row = decoded(cursor.fetchone())
            row=EventRepository.notify_in_tx(cursor,previous,after=row)
            conn.commit()
        if previous["status"] == RunnerStatus.QUEUED.value:
            notify_runner_terminal(row, self.connection_factory)
        return row

    @staticmethod
    def _scheduled_acceptance_guard(cursor, principal, request):
        """scheduled 首次接单守卫（设计 §4.1/§4.3，与 INSERT 同事务、先于其执行）。

        幂等键 '{task_id}:{occurrence_key}'；对任务行 FOR UPDATE 复核
        status='active' AND pending_occurrence_key==occurrence_key，与暂停/
        删除/认领串行化。守卫失配但同键 runner 行已存在时是幂等重查（并发/
        响应丢失重试），跳过守卫走 INSERT ON CONFLICT 返回原行；否则映射
        409 SCHEDULED_TASK_NOT_ACCEPTABLE（dispatcher 按拒绝映射暂停任务）。
        """
        from src.scheduler.db import ScheduledTaskNotAcceptable, lock_for_acceptance_in_tx
        task_id, _, occurrence_key = request.client_request_id.partition(':')
        if not task_id or not occurrence_key:
            raise RunnerError('INVALID_REQUEST', 422)
        try:
            lock_for_acceptance_in_tx(cursor, task_id, occurrence_key)
        except ScheduledTaskNotAcceptable:
            cursor.execute("""SELECT 1 FROM agent_runners WHERE scope_key=%s AND actor_kind=%s
                AND actor_id=%s AND source=%s AND client_request_id=%s""",
                (principal.scope_key, principal.actor_kind, principal.actor_id,
                 principal.identity.source, request.client_request_id))
            if cursor.fetchone() is None:
                raise RunnerError('SCHEDULED_TASK_NOT_ACCEPTABLE', 409)

    @staticmethod
    def assert_owner(principal, row):
        identity = principal.identity
        expected = (principal.scope_key, identity.session_kind, identity.session_id,
                    principal.actor_kind, principal.actor_id, identity.user_id, identity.source)
        actual = (row["scope_key"], row["session_kind"], row["session_id"], row["actor_kind"],
                  row["actor_id"], row["user_id"], row["source"])
        if expected != actual or scope_key(row["tenant_id"]) != row["scope_key"]:
            raise RunnerError("RUNNER_NOT_FOUND", 404)
