"""企微代理任务配置、状态机与批次事实（代理任务契约 §4，P4）。

职责边界：本模块只做本地 SQL 与状态转换；创建检查/基线读取等受信
invocation 由 API 层沿目录先例发起（结果作为参数传入，失败不写脏数据）。
监控循环与批次派发属 P5、回答 Runner 属 P6，本模块仅提供可复用的
批次建行与状态迁移函数。

状态机（契约 §4 冻结）：
- 任务 stopped|running|deleted：创建后 stopped；软删除仅可从已停止到达；
  stop_requested=true 表达"已请求停止、当前批仍在执行"，无 running 批
  （当前批结束或进入等待）后落 stopped。
- 目标 active|halted|removed：halted 保存当前无法继续的读取等异常；
  移除目标使未决批次转 ended_by_removal。
- 批次 pending|running|waiting|reconcile_hold|succeeded|failed|
  ended_by_removal|ended_by_delete|ended_by_rebind：批次表即持久队列；
  waiting 可自动恢复重排，reconcile_hold 由下一轮监控读结案。
"""
from __future__ import annotations

from psycopg2 import errors as pg_errors
from datetime import datetime, timezone

from psycopg2.extras import Json

from src.db.database import get_db_connection

from .adapters import decode_locator
from .service import ConversationServiceError, owner_clause

PROXY_SCHEMA_VERSION = 1
OPENING_MESSAGE_UNSET = object()

# 任务状态（契约 §4）
TASK_STOPPED = 'stopped'
TASK_RUNNING = 'running'
TASK_DELETED = 'deleted'

# 目标状态
TARGET_ACTIVE = 'active'
TARGET_HALTED = 'halted'
TARGET_REMOVED = 'removed'

# 兼容旧版直接保存的读取及发送失败码。
MONITOR_READ_RECOVERY_REASONS = ('EXECUTION_UNKNOWN', 'TIMEOUT')
MONITOR_SHORT_RETRY_REASONS = ('WECOM_NOT_FOUND', 'NOT_LOGGED_IN', 'SNAPSHOT_UNSTABLE', 'VERSION_PROBE_TIMEOUT')
MONITOR_ACCOUNT_PAUSE_REASONS = ('WECOM_NOT_FOUND', 'NOT_LOGGED_IN', 'KEY_SCAN_FAILED', 'VERSION_UNSUPPORTED',
                                 'LOCALDB_UNAVAILABLE', 'DEVICE_OFFLINE', 'DEVICE_UNAVAILABLE',
                                 'PROXY_CAPABILITY_MISSING', 'LOCAL_DEVICE_OFFLINE', 'LOCAL_DEVICE_NOT_READY',
                                 'LOCAL_DEVICE_UNSUPPORTED', 'IDENTITY_UNCONFIRMED')
REBASELINE_RECOVERY_REASONS = ('CURSOR_STALE', 'CURSOR_UNSUPPORTED', 'PROXY_BACKLOG_TOO_LARGE',
                               'CONTENT_UNAVAILABLE')
SUBMIT_REJECTED_PREFIX = 'submit_rejected:'
PERMISSION_REJECT_REASONS = tuple(SUBMIT_REJECTED_PREFIX + code for code in (
    'CREDIT_BLOCKED', 'AGENT_NOT_ALLOWED', 'PROFILE_FORBIDDEN', 'TENANT_FORBIDDEN',
    'TENANT_UNAVAILABLE', 'TENANT_EXPIRED', 'USER_UNAUTHORIZED'))
IDEMPOTENCY_REJECT_REASONS = ('submit_rejected:IDEMPOTENCY_INPUT_MISMATCH',
                              'submit_rejected:IDEMPOTENCY_CONFLICT')
SUBMIT_RECOVERY_BATCH_SQL = """
    b.end_json IS NULL AND b.send_results='[]'::jsonb
    AND (b.runner_id IS NULL OR EXISTS (
        SELECT 1 FROM agent_runners r WHERE r.runner_id=b.runner_id AND r.tenant_id=b.tenant_id
          AND r.user_id=b.user_id AND r.session_id=b.web_session_id
          AND r.source='wecom_proxy' AND r.service_id='wecom_proxy'
          AND r.client_request_id=b.id::text || ':' || b.retry_count::text))
    AND b.cli_error=s.halted_reason AND b.cli_error LIKE 'submit_rejected:%%'
    AND b.cli_error<>ALL(%s) AND b.status IN ('waiting','failed')
    AND jsonb_typeof(b.input_snapshot)='object' AND b.batch_end_msg_id IS NOT NULL
    AND (s.processed_position IS NULL OR b.batch_end_msg_id>s.processed_position)
    AND NOT EXISTS (
        SELECT 1 FROM bs_wecom_proxy_batches newer WHERE newer.tenant_id=b.tenant_id
          AND newer.task_id=b.task_id AND newer.session=b.session AND newer.id>b.id)
"""
MONITOR_RETRY_KEYS = ('retry_at', 'retry_reason', 'retry_attempt', 'group_pause', 'device_fingerprint')
MONITOR_SEND_RECOVERY_REASONS = ('zero_send_retry_exhausted', 'runner_failed_after_retry',
                                 'runner_cancelled_after_retry', 'runner_interrupted_after_retry',
                                 'interrupted_resume_exhausted:runner_interrupted_after_retry')
FRESH_REPLY_RETRY_ERRORS = ('zero_send_retry', 'runner_failed', 'runner_cancelled', 'runner_interrupted',
                            'interrupted_resume_exhausted:runner_interrupted', 'SEND_NOT_OBSERVED')
NON_BLOCKING_SEND_ERRORS = (*FRESH_REPLY_RETRY_ERRORS, *MONITOR_SEND_RECOVERY_REASONS,
                            'SEND_EFFECT_UNCERTAIN', 'SUPERSEDED_BY_MONITOR', 'WECOM_PROXY_REPLY_REPLACED')
MONITOR_TARGET_CONDITION = "s.status IN ('active','halted')"
# A first send waiting behind its own session's previous work must leave room
# for the monitor to settle that work. Other sessions keep their existing turn.
PERMISSION_REJECTION_SQL = ','.join(f"'{reason}'" for reason in PERMISSION_REJECT_REASONS)
TASK_SUBMISSION_ALLOWED_SQL = f"""NOT EXISTS (
    SELECT 1 FROM bs_wecom_proxy_task_sessions blocked
    WHERE blocked.tenant_id=s.tenant_id AND blocked.task_id=s.task_id AND blocked.status='halted'
      AND blocked.halted_reason IN ({PERMISSION_REJECTION_SQL}))"""
OPENING_BLOCKS_GROUP_SQL = f"""(s.opening_send_status='sending' OR
    (s.opening_send_status='pending' AND s.status='active' AND {TASK_SUBMISSION_ALLOWED_SQL}
      AND NOT EXISTS (
        SELECT 1 FROM bs_wecom_proxy_batches b WHERE b.tenant_id=s.tenant_id AND b.session=s.session
          AND b.task_id<>s.task_id AND b.status IN ('pending','running','waiting','reconcile_hold'))
      AND NOT EXISTS (
        SELECT 1 FROM bs_wecom_proxy_task_sessions old WHERE old.tenant_id=s.tenant_id
          AND old.session=s.session AND old.id<>s.id AND old.opening_send_status IN ('sending','unknown','unconfirmed'))))"""

# 批次状态（契约 §4 冻结清单）
BATCH_PENDING = 'pending'
BATCH_RUNNING = 'running'
BATCH_WAITING = 'waiting'
BATCH_RECONCILE_HOLD = 'reconcile_hold'
BATCH_SUCCEEDED = 'succeeded'
BATCH_FAILED = 'failed'
BATCH_ENDED_BY_REMOVAL = 'ended_by_removal'
BATCH_ENDED_BY_DELETE = 'ended_by_delete'
BATCH_ENDED_BY_REBIND = 'ended_by_rebind'

BATCH_UNDECIDED = (BATCH_PENDING, BATCH_WAITING, BATCH_RECONCILE_HOLD)
BATCH_TERMINAL = (BATCH_SUCCEEDED, BATCH_FAILED, BATCH_ENDED_BY_REMOVAL, BATCH_ENDED_BY_DELETE,
                  BATCH_ENDED_BY_REBIND)

# 未决批次结束映射（移除目标/软删除/换绑设备；含 waiting、reconcile_hold 中的
# 未发送批次，不得再恢复发送）
BATCH_END_STATUSES = (BATCH_ENDED_BY_REMOVAL, BATCH_ENDED_BY_DELETE, BATCH_ENDED_BY_REBIND)

# 批次状态迁移白名单：reconcile_hold 由独立只读观察结案；
# 失败后重新读取，使用新批次保存后续执行。
# running→pending 仅承载 P6 派发提交失败的回退（批次未真正开始执行，回队列重排）
# 换绑设备（ended_by_rebind）同移除/删除一样结案未决批次：旧设备不再可达，
# 对账与回执无法收敛，按已保存结果结案，不重放。
BATCH_TRANSITIONS = {
    BATCH_PENDING: {BATCH_RUNNING, BATCH_FAILED, BATCH_ENDED_BY_REMOVAL, BATCH_ENDED_BY_DELETE,
                    BATCH_ENDED_BY_REBIND},
    BATCH_RUNNING: {BATCH_PENDING, BATCH_WAITING, BATCH_RECONCILE_HOLD, BATCH_SUCCEEDED,
                    BATCH_FAILED},
    BATCH_WAITING: {BATCH_PENDING, BATCH_RUNNING, BATCH_FAILED,
                    BATCH_ENDED_BY_REMOVAL, BATCH_ENDED_BY_DELETE, BATCH_ENDED_BY_REBIND},
    BATCH_RECONCILE_HOLD: {BATCH_SUCCEEDED, BATCH_FAILED,
                           BATCH_ENDED_BY_REMOVAL, BATCH_ENDED_BY_DELETE, BATCH_ENDED_BY_REBIND},
    BATCH_FAILED: set(),
    BATCH_SUCCEEDED: set(),
    BATCH_ENDED_BY_REMOVAL: set(),
    BATCH_ENDED_BY_DELETE: set(),
    BATCH_ENDED_BY_REBIND: set(),
}

# 创建检查要求配置工具能力；启动只核对运行条件（既有工具能力，不要求配置工具，
# 契约 §3：已存在任务不因缺少创建专用配置能力失去运行路径）
from .operations import APPLY_SETUP, INSPECT_SETUP, READ_MANY, READ_ONE, SEND_TEXT

CONFIG_TOOL_NAMES = (INSPECT_SETUP, APPLY_SETUP)
RUNTIME_TOOL_NAMES = (READ_MANY, READ_ONE, SEND_TEXT)

TITLE_MAX = 100
INSTRUCTION_MAX = 5000
SESSIONS_MAX = 50


def _err(code, message, status=409):
    return ConversationServiceError(code, message, status)


def _row(row):
    return dict(row) if row is not None else None


# ==================== 创建检查就绪判定（契约 §2.1/§2.2 服务端消费规则） ====================

def _int_point(point):
    """坐标须为整数像素（契约 §2.2：坐标为整数像素）。"""
    if not isinstance(point, dict):
        return None
    x, y = point.get('x'), point.get('y')
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        return None
    return (x, y)


def evaluate_creation_readiness(doctor_data, calibrate_data):
    """契约就绪判定：全部满足才允许保存；返回具体不满足项列表（空=通过）。

    success/localdb_ready/mode=db/runtime_readiness/账号非空＋标定双点坐标；
    doctor 的 self_user_id 是创建页账号核定值（Q2），须与标定账号一致。
    """
    problems = []
    if not isinstance(doctor_data, dict) or doctor_data.get('schema_version') != 1:
        return ['配置检查结果结构无效，请升级客户端后再试']
    if doctor_data.get('success') is not True:
        problems.append('配置检查未通过（success=false），请按诊断项处理本机环境')
    localdb = doctor_data.get('localdb')
    if not isinstance(localdb, dict) or localdb.get('localdb_ready') is not True:
        problems.append('本地库通道未就绪（localdb_ready≠true）')
    mode_decision = localdb.get('mode_decision') if isinstance(localdb, dict) else None
    if not isinstance(mode_decision, dict) or mode_decision.get('mode') != 'db':
        problems.append('本地库读取模式不是 db（mode_decision.mode≠db），代理任务不可用')
    readiness = doctor_data.get('runtime_readiness')
    if not isinstance(readiness, dict) or readiness.get('ready') is not True:
        problems.append('桌面运行条件未就绪（runtime_readiness.ready≠true）')
    account = doctor_data.get('self_user_id')
    if not isinstance(account, str) or not account:
        problems.append('当前登录账号未确认（self_user_id 缺省），无法核定企微账号')
    if not isinstance(calibrate_data, dict) or calibrate_data.get('schema_version') != 1:
        problems.append('双点标定结果结构无效，请升级客户端后再试')
        return problems
    if _int_point(calibrate_data.get('title_point')) is None:
        problems.append('标题点坐标缺失或非整数像素，标定未完成')
    if _int_point(calibrate_data.get('input_point')) is None:
        problems.append('输入点坐标缺失或非整数像素，标定未完成')
    calibrate_account = calibrate_data.get('self_user_id')
    if not isinstance(calibrate_account, str) or not calibrate_account:
        problems.append('标定未确认当前登录账号（self_user_id 缺省）')
    elif account and calibrate_account != account:
        problems.append('标定账号与配置检查账号不一致，请核对企微登录状态')
    return problems


# ==================== 入参校验 ====================

def _validate_title(value):
    if not isinstance(value, str) or not value.strip():
        raise _err('VALIDATION_FAILED', '请填写任务标题', 400)
    value = value.strip()
    if len(value) > TITLE_MAX:
        raise _err('VALIDATION_FAILED', f'任务标题不超过 {TITLE_MAX} 字', 400)
    return value


def _validate_instruction(value):
    if not isinstance(value, str) or not value.strip():
        raise _err('VALIDATION_FAILED', '请填写代理指令', 400)
    value = value.strip()
    if len(value) > INSTRUCTION_MAX:
        raise _err('VALIDATION_FAILED', f'代理指令不超过 {INSTRUCTION_MAX} 字', 400)
    return value


def validate_opening_message(value, *, field_name='首次发送消息'):
    """The existing CLI send limit uses UTF-16 units. Preserve the original text."""
    if value is None:
        return None
    if (not isinstance(value, str) or len(value) > 2000 or not value.strip() or '\0' in value
            or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
            or len(value.encode('utf-16-le')) > 4000):
        raise _err('VALIDATION_FAILED', f'{field_name}须为 1–2000 字的非空文本', 400)
    return value


def _validate_sessions(value):
    """会话目标多选：ws1. 稳定 locator 清单，去重保序。"""
    if not isinstance(value, list) or not value or len(value) > SESSIONS_MAX or any(
            not isinstance(item, str) or not item.startswith('ws1.') or len(item) > 2048
            for item in value):
        raise _err('VALIDATION_FAILED', f'请选择 1–{SESSIONS_MAX} 个本地目录返回的稳定会话标识', 400)
    return list(dict.fromkeys(value))


def _validate_agent_id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise _err('VALIDATION_FAILED', '请选择租户内有权使用的智能体', 400)
    return value.strip()


def _validated_targets(cursor, tenant_id, user_id, locators, *, account, device_id):
    """校验会话目标归属同租户/用户/账号/设备（复用 bs_wecom_conversations 登记）。"""
    decoded = [decode_locator(locator) for locator in locators]
    if any(item is None for item in decoded):
        raise _err('VALIDATION_FAILED', '会话标识无效，请重新从本地目录选择', 400)
    cursor.execute(
        '''SELECT id, session_locator, source_account_id, device_id FROM bs_wecom_conversations
           WHERE tenant_id=%s AND user_id=%s
             AND (source_account_id, source_conversation_id) IN (
                 SELECT * FROM unnest(%s::text[], %s::text[]))''',
        (tenant_id, user_id, [item[0] for item in decoded], [item[1] for item in decoded]))
    by_locator = {row['session_locator']: row for row in cursor.fetchall()}
    for locator in locators:
        row = by_locator.get(locator)
        if row is None:
            raise _err('PROXY_SESSION_INVALID', '会话尚未登记，请先在会话目录中添加', 409)
        if row['source_account_id'] != account:
            raise _err('PROXY_SESSION_INVALID', '所选会话不属于当前企微账号', 409)
        if row['device_id'] is None or str(row['device_id']) != str(device_id):
            raise _err('PROXY_SESSION_INVALID', '所选会话不属于当前设备', 409)
    return by_locator


def _task_for_update(cursor, tenant_id, user_id, task_id):
    cursor.execute(
        '''SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s AND user_id=%s FOR UPDATE''',
        (task_id, tenant_id, user_id))
    task = _row(cursor.fetchone())
    if task is None:
        raise _err('PROXY_NOT_FOUND', '代理任务不存在或无权访问', 404)
    return task


def _task_targets(cursor, tenant_id, task_id, *, statuses=None, for_update=False):
    sql = '''SELECT * FROM bs_wecom_proxy_task_sessions WHERE tenant_id=%s AND task_id=%s'''
    params = [tenant_id, task_id]
    if statuses:
        sql += ' AND status=ANY(%s)'
        params.append(list(statuses))
    sql += ' ORDER BY id'
    if for_update:
        sql += ' FOR UPDATE'
    cursor.execute(sql, tuple(params))
    return [_row(item) for item in cursor.fetchall()]


def make_retry_scan(previous, code, now, *, purpose, device_fingerprint=None):
    attempt = int(previous.get('retry_attempt', 0)) + 1 if previous.get('retry_reason') == code else 1
    if code in MONITOR_SHORT_RETRY_REASONS:
        delay = 30
    elif code == 'KEY_SCAN_FAILED':
        delay = 600
    else:
        delay = min(300, 60 * (2 ** min(attempt - 1, 3)))
    scan = {'purpose': purpose, 'retry_at': now + delay, 'retry_reason': code,
            'retry_attempt': attempt}
    if device_fingerprint is not None:
        scan['device_fingerprint'] = device_fingerprint
    if code in MONITOR_ACCOUNT_PAUSE_REASONS:
        scan['group_pause'] = True
    return scan


def _cursor_recovery_reason(target):
    reason = target.get('halted_reason')
    if reason in MONITOR_SEND_RECOVERY_REASONS:
        # Keep the sending marker for ordinary observation while exposing a
        # physical cursor failure that prevents observation of the old source.
        reason = (target.get('monitor_scan') or {}).get('retry_reason')
    return reason if reason in REBASELINE_RECOVERY_REASONS else None


def _public_monitor_retry(target):
    reason = _cursor_recovery_reason(target) or target.get('halted_reason')
    if (target['status'] != TARGET_HALTED or not reason
            or reason in (*MONITOR_SEND_RECOVERY_REASONS, *IDEMPOTENCY_REJECT_REASONS)):
        return None
    scan = target.get('monitor_scan') or {}
    permission = reason in PERMISSION_REJECT_REASONS
    category = ('permission' if permission else
                'cursor_invalid' if reason in REBASELINE_RECOVERY_REASONS else 'client_env')
    retry_at = scan.get('retry_at')
    return {'reason': reason, 'category': category,
            'next_retry_at': datetime.fromtimestamp(retry_at, tz=timezone.utc).isoformat()
            if retry_at else None,
            'attempt': scan.get('retry_attempt') or 0,
            'scope': 'task' if permission else 'group' if reason in MONITOR_ACCOUNT_PAUSE_REASONS else 'session'}


def _public_target(target, task_status):
    retry = _public_monitor_retry(target)
    target = {key: value for key, value in target.items()
              if key not in {'pending_inbound', 'monitor_invocation_id', 'monitor_scan'}}
    target['startable'] = target['status'] in (TARGET_ACTIVE, TARGET_HALTED)
    target['monitor_retry'] = retry
    actions = []
    if retry and task_status != TASK_DELETED:
        if task_status == TASK_RUNNING:
            actions.append('probe')
        if retry['category'] == 'cursor_invalid':
            actions.append('rebaseline')
    target['recovery_actions'] = actions
    return target


def _clear_retry_backoff_in_tx(cursor, key, *, target_id=None, all_group=False, early=False):
    tenant_id, user_id, device_id, account = key
    cursor.execute(
        """WITH targets AS (
               SELECT s.id FROM bs_wecom_proxy_task_sessions s
                JOIN bs_wecom_proxy_tasks t ON t.id=s.task_id AND t.tenant_id=s.tenant_id
                                           AND t.user_id=s.user_id
               WHERE s.tenant_id=%s AND s.user_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                 AND s.monitor_invocation_id IS NULL AND s.monitor_scan ? 'retry_at'
                 AND (s.monitor_scan @> '{"group_pause": true}'::jsonb OR s.id=%s OR %s)
                 AND (s.id=%s OR NOT COALESCE(s.halted_reason LIKE 'submit_rejected:%%', FALSE))
               FOR UPDATE OF s SKIP LOCKED
           )
           UPDATE bs_wecom_proxy_task_sessions s
              SET monitor_scan=CASE WHEN %s THEN jsonb_set(s.monitor_scan, '{retry_at}', '0'::jsonb)
                                    ELSE NULLIF(s.monitor_scan - %s::text[], '{}'::jsonb) END
             FROM targets WHERE s.id=targets.id RETURNING s.id,s.monitor_scan""",
        (tenant_id, user_id, str(device_id), account, target_id, all_group, target_id, early, list(MONITOR_RETRY_KEYS)))
    changes = {row['id']: row['monitor_scan'] for row in cursor.fetchall()}
    # 非提前重试路径代表账号恢复健康（健康监控结果/手动从最新消息恢复/任务
    # 启动/配置检查通过），清除掉线推送标记；「立即检测」(early=True) 与设备
    # 指纹变化不算健康证据，不清除（P77，设计 §9.3）。
    if not early:
        from . import account_alerts

        account_alerts.clear_in_tx(cursor, tenant_id, str(device_id), account)
    return changes


def task_submission_paused_in_tx(cursor, tenant_id, task_id):
    cursor.execute(
        '''SELECT 1 FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND task_id=%s AND status='halted' AND halted_reason=ANY(%s) LIMIT 1''',
        (tenant_id, task_id, list(PERMISSION_REJECT_REASONS)))
    return cursor.fetchone() is not None


def has_stopped_submission_recovery(tenant_id, user_id, task_id):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'''SELECT 1 FROM bs_wecom_proxy_tasks t
                  JOIN bs_wecom_proxy_task_sessions s ON s.task_id=t.id AND s.tenant_id=t.tenant_id
                  JOIN bs_wecom_proxy_batches b ON b.tenant_id=t.tenant_id AND b.task_id=t.id AND b.session=s.session
                 WHERE t.id=%s AND t.tenant_id=%s AND t.user_id=%s AND t.status='stopped' AND t.has_started
                   AND s.status='halted' AND s.wb1_cursor IS NOT NULL AND s.source_generation IS NOT NULL
                   AND {SUBMIT_RECOVERY_BATCH_SQL} LIMIT 1''',
            (task_id, tenant_id, user_id, list(IDEMPOTENCY_REJECT_REASONS)))
        return cursor.fetchone() is not None


def _running_session_owners(cursor, tenant_id, account, task_id, sessions):
    """同租户同账号下，与给定稳定会话重叠的其他 running 任务归属。"""
    if not sessions:
        return []
    cursor.execute(
        '''SELECT DISTINCT t.id AS task_id, t.title, s.session
           FROM bs_wecom_proxy_task_sessions s
           JOIN bs_wecom_proxy_tasks t ON t.id=s.task_id AND t.tenant_id=s.tenant_id
           WHERE s.tenant_id=%s AND t.status='running' AND t.wecom_account_id=%s
             AND t.id != %s AND s.status='active' AND s.session=ANY(%s)
           ORDER BY t.id, s.session''',
        (tenant_id, account, task_id, list(sessions)))
    return [_row(item) for item in cursor.fetchall()]


def _lock_start(cursor, tenant_id, account):
    """同账号启动串行化（并发启动唯一归属检查与翻转同事务）。"""
    cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                   (f'bs_wecom_proxy:start:{tenant_id}:{account}',))


def lock_device_group_in_tx(cursor, task):
    """Fence device admission across processes, after locking the owning task."""
    cursor.execute(
        """SELECT pg_advisory_xact_lock(hashtextextended(
               'bs_wecom_proxy:device-group:' || json_build_array(%s::text,%s::text,%s::text)::text, 0))""",
        (task['tenant_id'], str(task['device_id']), task['wecom_account_id']))


def device_group_busy_in_tx(cursor, task, *, include_pending_opening, reply_slots=1):
    """Read persisted occupancy while holding the same device group fence."""
    group = (task['tenant_id'], str(task['device_id']), task['wecom_account_id'])
    opening_blocks = OPENING_BLOCKS_GROUP_SQL if include_pending_opening else "s.opening_send_status='sending'"
    cursor.execute(
        f'''(SELECT 1 FROM bs_wecom_proxy_batches b
              JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
                                         AND t.user_id=b.user_id
             WHERE t.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s AND b.status=%s
               AND (b.reply_mode IS DISTINCT FROM 'prepare' OR b.reply_plan IS NOT NULL)
             OFFSET %s LIMIT 1)
            UNION ALL
           SELECT 1 FROM bs_wecom_proxy_task_sessions s
             JOIN bs_wecom_proxy_tasks t ON t.id=s.task_id AND t.tenant_id=s.tenant_id
                                        AND t.user_id=s.user_id
            WHERE t.tenant_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
              AND {opening_blocks} LIMIT 1''',
        (*group, BATCH_RUNNING, reply_slots - 1, *group))
    return cursor.fetchone() is not None


def proxy_web_session_id(tenant_id, user_id, task_id, locator):
    """任务＋目标固定 web_session_id（新任务不复用旧智能体会话历史，契约 §6）。"""
    from .plans import business_session_id
    return business_session_id(tenant_id, user_id, 'proxy', f'{task_id}|{locator}')


def _register_web_session_in_tx(cursor, tenant_id, user_id, task_id, title, locator):
    """登记 web_session_id（复用现有 Web 会话存储与 ops 元数据语义，不另造存储）。"""
    from .plans import _ensure_session
    session_id = proxy_web_session_id(tenant_id, user_id, task_id, locator)
    _ensure_session(cursor, tenant_id=tenant_id, user_id=user_id, session_id=session_id,
                    title=f'企微代理：{title}'[:100])
    return session_id


# ==================== 创建 / 查询 ====================

def create_task(tenant_id, user_id, *, device_id, account, self_user_id, title, agent_id,
                instruction, sessions, profile_id='main', instance_id=None, opening_message=None):
    """创建代理任务（固定 Runtime/账号/智能体；初始目标待首次启动建基线）。"""
    title = _validate_title(title)
    instruction = _validate_instruction(instruction)
    opening_message = validate_opening_message(opening_message)
    agent_id = _validate_agent_id(agent_id)
    locators = _validate_sessions(sessions)
    profile_id = profile_id if isinstance(profile_id, str) and profile_id.strip() else 'main'
    if len(profile_id) > 64 or (instance_id is not None and (
            not isinstance(instance_id, str) or not instance_id.strip() or len(instance_id) > 64)):
        raise _err('VALIDATION_FAILED', 'profile 或实例标识无效', 400)
    if not account or self_user_id != account:
        raise _err('PROXY_ACCOUNT_MISMATCH', '配置检查账号与标定账号不一致，未创建任务')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        _validated_targets(cursor, tenant_id, user_id, locators,
                           account=account, device_id=device_id)
        cursor.execute(
            '''INSERT INTO bs_wecom_proxy_tasks
                   (tenant_id, user_id, profile_id, instance_id, device_id, wecom_account_id,
                    self_user_id, title, agent_id, instruction, opening_message, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'stopped') RETURNING *''',
            (tenant_id, user_id, profile_id, instance_id, str(device_id), account,
             self_user_id, title, agent_id, instruction, opening_message))
        task = _row(cursor.fetchone())
        for locator in locators:
            cursor.execute(
                '''INSERT INTO bs_wecom_proxy_task_sessions
                       (tenant_id, user_id, task_id, session, status)
                   VALUES (%s,%s,%s,%s,'active')''',
                (tenant_id, user_id, task['id'], locator))
        conn.commit()
    return task


def get_task(tenant_id, user_id, task_id, *, include_targets=True):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            '''SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s AND tenant_id=%s AND user_id=%s''',
            (task_id, tenant_id, user_id))
        task = _row(cursor.fetchone())
        if task is None:
            return None
        targets = _task_targets(cursor, tenant_id, task_id) if include_targets else []
    if include_targets:
        task['targets'] = [_public_target(target, task['status']) for target in targets]
    return task


def list_tasks(tenant_id, user_id, *, include_deleted=False, limit=50, offset=0):
    """任务列表（历史含软删除只读可查；最新在前）。

    P7 评审补充的运行信息聚合（均只读相关子查询，随分页同查询返回）：
    - active_target_count＝active 目标数；
    - last_checked_at＝目标行最近更新时间（MAX(updated_at)；监控读每轮刷新，
      未运行任务以目标行创建/编辑时间兜底）；
    - latest_seen_msg_id＝目标观测的最新消息位置（MAX，仅 active 目标）；
    - idle_read_count＝空闲读取轮次合计（SUM，监控无候选推游标时累加）；
    - credit_cost＝批次回答积分合计（SUM，核定落库跨重试累加）；
    - last_error＝最近错误（目标 halted_reason 与最近批次 cli_error 按时间
      最新一条 COALESCE；无错误为 NULL）。
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        clause = '' if include_deleted else " AND status != 'deleted'"
        owner, owner_values = owner_clause(user_id, alias='t.')
        cursor.execute(
            f'''SELECT t.*, (
                    SELECT count(*) FROM bs_wecom_proxy_task_sessions s
                    WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id AND s.status='active'
                ) AS active_target_count,
                (
                    SELECT jsonb_build_object('status',s.status,'halted_reason',s.halted_reason,
                              'monitor_scan',jsonb_build_object('retry_at',s.monitor_scan->'retry_at',
                                  'retry_attempt',s.monitor_scan->'retry_attempt',
                                  'retry_reason',s.monitor_scan->'retry_reason'))
                    FROM bs_wecom_proxy_task_sessions s
                    WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id AND s.status='halted'
                      AND s.halted_reason IS NOT NULL
                      AND (s.halted_reason<>ALL(%s) OR (s.halted_reason=ANY(%s)
                           AND s.monitor_scan->>'retry_reason'=ANY(%s)))
                    ORDER BY s.halted_at DESC NULLS LAST, s.id LIMIT 1
                ) AS monitor_target,
                (
                    -- P7 评审补充：最近检查取实际监控读取时刻（新建/核定不写，NULL=从未检查）
                    SELECT MAX(s.last_checked_at) FROM bs_wecom_proxy_task_sessions s
                    WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id AND s.status='active'
                ) AS last_checked_at,
                (
                    SELECT MAX(s.latest_seen_msg_id) FROM bs_wecom_proxy_task_sessions s
                    WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id AND s.status='active'
                ) AS latest_seen_msg_id,
                COALESCE((
                    SELECT SUM(s.idle_read_count) FROM bs_wecom_proxy_task_sessions s
                    WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id
                ), 0) AS idle_read_count,
                COALESCE((
                    SELECT SUM(b.credit_cost) FROM bs_wecom_proxy_batches b
                    WHERE b.tenant_id=t.tenant_id AND b.task_id=t.id
                ), 0) AS credit_cost,
                (
                    SELECT v.reason FROM (
                        (SELECT s.halted_reason AS reason, s.halted_at AS checked_at
                          FROM bs_wecom_proxy_task_sessions s
                         WHERE s.tenant_id=t.tenant_id AND s.task_id=t.id
                           AND s.status='halted' AND s.halted_reason IS NOT NULL
                         ORDER BY s.halted_at DESC LIMIT 1)
                        UNION ALL
                        (SELECT b.cli_error, COALESCE(b.finished_at, b.updated_at) AS checked_at
                          FROM bs_wecom_proxy_batches b
                         WHERE b.tenant_id=t.tenant_id AND b.task_id=t.id
                           AND b.cli_error IS NOT NULL
                         ORDER BY checked_at DESC LIMIT 1)
                    ) v ORDER BY v.checked_at DESC NULLS LAST LIMIT 1
                ) AS last_error
                FROM bs_wecom_proxy_tasks t
                WHERE t.tenant_id=%s{owner}{clause}
                ORDER BY t.updated_at DESC LIMIT %s OFFSET %s''',
            (list((*MONITOR_SEND_RECOVERY_REASONS, *IDEMPOTENCY_REJECT_REASONS)),
             list(MONITOR_SEND_RECOVERY_REASONS), list(REBASELINE_RECOVERY_REASONS),
             tenant_id, *owner_values, min(int(limit), 200), int(offset)))
        tasks = [_row(item) for item in cursor.fetchall()]
    for task in tasks:
        target = task.pop('monitor_target')
        task['monitor_retry'] = _public_monitor_retry(target) if target else None
    return tasks


def _reply_inbound_messages(end_json, snapshot):
    """只投影本批回复明确引用的原文，不返回完整运行快照。"""
    if not isinstance(end_json, dict) or not isinstance(snapshot, dict):
        return []
    replies = end_json.get('replies')
    messages = snapshot.get('messages')
    if not isinstance(replies, list) or not isinstance(messages, list):
        return []
    covered_ids = set()
    for reply in replies:
        ids = reply.get('inbound_msg_ids') if isinstance(reply, dict) else None
        if isinstance(ids, list):
            covered_ids.update(msg_id for msg_id in ids if type(msg_id) is int)
    return [
        {'msg_id': message['msg_id'],
         'sender_name': message['sender_name'] if isinstance(message.get('sender_name'), str) else None,
         'text': message['text'] if isinstance(message.get('text'), str) else None}
        for message in messages
        if isinstance(message, dict) and type(message.get('msg_id')) is int
        and message['msg_id'] in covered_ids
    ]


def get_task_detail(tenant_id, user_id, task_id, *, batch_limit=50, batch_offset=0):
    """任务详情：配置＋每目标位置只读投影＋最近批次（历史只读可查）。

    P7 评审补充：批次分页（batch_offset/batch_limit，新批次在前）；
    batches_has_more 按取到条数==limit 判定，前端据此渲染"加载更多批次"。
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        owner, owner_values = owner_clause(user_id, alias='t.')
        cursor.execute(
            f'''SELECT t.*, d.name AS device_name,
                      (SELECT m.sender_name
                       FROM bs_wecom_conversations c
                       JOIN bs_wecom_messages m ON m.conversation_id=c.id
                         AND m.tenant_id=c.tenant_id AND m.user_id=c.user_id
                       WHERE c.tenant_id=t.tenant_id AND c.user_id=t.user_id
                         AND c.source_account_id=t.wecom_account_id
                         AND m.sender_side='self' AND m.sender_id=t.self_user_id
                         AND m.name_source='user_table' AND BTRIM(m.sender_name) <> ''
                       ORDER BY m.sent_at DESC NULLS LAST, m.id DESC LIMIT 1
                      ) AS wecom_account_name
               FROM bs_wecom_proxy_tasks t
               LEFT JOIN local_tool_devices d ON d.id=t.device_id
                 AND d.tenant_id=t.tenant_id AND d.user_id=t.user_id
               WHERE t.id=%s AND t.tenant_id=%s{owner}''',
            (task_id, tenant_id, *owner_values))
        task = _row(cursor.fetchone())
        if task is None:
            return None
        # 管理员全租户只读（user_id=None）时，批次与会话名按任务属主取行
        target_owner = user_id if user_id is not None else task['user_id']
        targets = _task_targets(cursor, tenant_id, task_id)
        cursor.execute(
            '''SELECT id, task_id, session, batch_end_msg_id, agent_id, web_session_id,
                      runner_id, status, end_json, send_results, input_snapshot, cli_error, retry_count, credit_cost,
                      created_at, updated_at, started_at, finished_at
               FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND user_id=%s AND task_id=%s
               ORDER BY id DESC LIMIT %s OFFSET %s''',
            (tenant_id, target_owner, task_id, min(int(batch_limit), 200), max(int(batch_offset), 0)))
        batches = [_row(item) for item in cursor.fetchall()]
        sessions = {item['session'] for item in targets + batches}
        names = {}
        if sessions:
            cursor.execute(
                '''SELECT session_locator, name FROM bs_wecom_conversations
                   WHERE tenant_id=%s AND user_id=%s AND source_account_id=%s
                     AND session_locator=ANY(%s)''',
                (tenant_id, target_owner, task['wecom_account_id'], list(sessions)))
            names = {row['session_locator']: row['name'] for row in cursor.fetchall()}
    for item in targets + batches:
        item['conversation_name'] = names.get(item['session'])
    for batch in batches:
        batch['inbound_messages'] = _reply_inbound_messages(batch['end_json'], batch.pop('input_snapshot'))
    task['targets'] = [_public_target(target, task['status']) for target in targets]
    halted = sorted(targets, key=lambda row: (row['halted_at'] is not None, row['halted_at']),
                    reverse=True)
    task['monitor_retry'] = next((retry for target in halted if (retry := _public_monitor_retry(target))), None)
    task['batches'] = batches
    task['batches_has_more'] = len(batches) == min(int(batch_limit), 200)
    return task


# ==================== 启动（基线与 web_session 登记） ====================

def monitor_target_needs_baseline(target):
    """Initialize legacy halted targets only if they have no saved read position."""
    scan = target.get('monitor_scan') or {}
    return (target.get('status') == TARGET_HALTED
            and target.get('wb1_cursor') is None
            and (scan.get('purpose') == 'baseline'
                 or (not scan.get('purpose') and target.get('halted_reason') in MONITOR_READ_RECOVERY_REASONS)))


def monitor_target_resumes_cursor(target):
    reason = target.get('halted_reason') or ''
    return (target.get('status') == TARGET_HALTED and not monitor_target_needs_baseline(target)
            and reason not in MONITOR_SEND_RECOVERY_REASONS and not reason.startswith(SUBMIT_REJECTED_PREFIX))


def _start_targets(cursor, tenant_id, task_id, *, for_update=False):
    return _task_targets(cursor, tenant_id, task_id, statuses=(TARGET_ACTIVE, TARGET_HALTED),
                         for_update=for_update)


def _restore_monitor_target(cursor, tenant_id, task_id, target_id, baseline, reasons):
    # A fresh baseline must never advance over an undecided reply or unknown send.
    cursor.execute(
        '''UPDATE bs_wecom_proxy_task_sessions s
           SET status=%s, halted_reason=NULL, halted_at=NULL, wb1_cursor=%s,
               source_generation=%s, latest_seen_msg_id=%s, processed_position=%s,
               pending_inbound='[]'::jsonb, monitor_invocation_id=NULL, monitor_scan=NULL,
               updated_at=CURRENT_TIMESTAMP, last_checked_at=CURRENT_TIMESTAMP
           WHERE s.id=%s AND s.tenant_id=%s AND s.task_id=%s
             AND s.status=%s AND s.halted_reason=ANY(%s)
             AND NOT EXISTS (
                 SELECT 1 FROM bs_wecom_proxy_batches b
                  WHERE b.tenant_id=s.tenant_id AND b.session=s.session AND b.status=ANY(%s)
             )''',
        (TARGET_ACTIVE, baseline['cursor'], baseline['generation'], baseline['watermark'],
         baseline['watermark'], target_id, tenant_id, task_id, TARGET_HALTED,
         list(reasons), [*BATCH_UNDECIDED, BATCH_RUNNING]))
    return cursor.rowcount == 1


def resume_running_monitor_target(item, baseline):
    """Record a verified fresh watermark on the same running task and target."""
    from .proxy_monitor import _lock_read_position

    with get_db_connection() as conn:
        cursor = conn.cursor()
        if (item['wecom_account_id'] != baseline['self_user_id']
                or not _lock_read_position(cursor, item)):
            return False
        _lock_start(cursor, item['tenant_id'], item['wecom_account_id'])
        if _running_session_owners(cursor, item['tenant_id'], item['wecom_account_id'],
                                   item['task_id'], [item['session']]):
            return False
        if not _restore_monitor_target(cursor, item['tenant_id'], item['task_id'], item['target_id'], baseline,
                                       [item['halted_reason']]):
            return False
        conn.commit()
    return True


def restore_monitor_cursor_in_tx(cursor, item):
    """Reactivate the original target after a verified read at its saved position."""
    tenant_id, account = item['tenant_id'], item['wecom_account_id']
    _lock_start(cursor, tenant_id, account)
    if _running_session_owners(cursor, tenant_id, account, item['task_id'], [item['session']]):
        return False
    cursor.execute(
        """UPDATE bs_wecom_proxy_task_sessions SET status='active',halted_reason=NULL,halted_at=NULL
            WHERE tenant_id=%s AND id=%s AND status='halted' AND halted_reason=%s""",
        (tenant_id, item['target_id'], item['halted_reason']))
    return cursor.rowcount == 1


def start_prep(tenant_id, user_id, task_id):
    """启动前置核对（DB 侧）：状态、目标与同账号同会话归属冲突预检。

    设备在线/能力核对与受信基线读取由 API 层执行；归属唯一性在
    complete_start 事务内权威复核（预检仅为提前给出明确错误）。
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED:
            raise _err('PROXY_TASK_DELETED', '任务已删除，不可启动')
        if task['status'] == TASK_RUNNING:
            raise _err('PROXY_STATE_CONFLICT', '任务已在运行中')
        targets = _start_targets(cursor, tenant_id, task_id)
        if not targets:
            raise _err('PROXY_NO_TARGETS', '任务没有启用的会话目标，请先编辑添加', 409)
        conflicts = _running_session_owners(cursor, tenant_id, task['wecom_account_id'],
                                            task_id, [item['session'] for item in targets])
    return task, targets, conflicts


def _recovery_batch(cursor, tenant_id, task_id, target):
    """只接受零发送耗尽的最后失败批及其冻结输入。"""
    cursor.execute(
        '''SELECT * FROM bs_wecom_proxy_batches
           WHERE tenant_id=%s AND task_id=%s AND session=%s
           ORDER BY id DESC LIMIT 1''',
        (tenant_id, task_id, target['session']))
    batch = _row(cursor.fetchone())
    if not batch or batch['status'] != BATCH_FAILED \
            or batch['cli_error'] != 'zero_send_retry_exhausted' \
            or not isinstance(batch['input_snapshot'], dict) \
            or not isinstance(batch['batch_end_msg_id'], int) \
            or (target['processed_position'] is not None
                and batch['batch_end_msg_id'] <= target['processed_position']):
        raise _err('PROXY_RECOVERY_UNAVAILABLE',
                   '原失败批次已不符合安全重试条件，请查看批次记录')
    return batch


def _request_zero_send_recovery(tenant_id, user_id, task_id, target_id):
    """显式恢复请求：只标记为可启动；待原启动核对成功时才建批。"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] != TASK_STOPPED:
            raise _err('PROXY_STATE_CONFLICT', '请等待任务完全停止后再恢复')
        cursor.execute(
            '''SELECT * FROM bs_wecom_proxy_task_sessions
               WHERE tenant_id=%s AND user_id=%s AND task_id=%s AND id=%s FOR UPDATE''',
            (tenant_id, user_id, task_id, target_id))
        target = _row(cursor.fetchone())
        if not target or target['status'] != TARGET_HALTED \
                or target['halted_reason'] != 'zero_send_retry_exhausted':
            raise _err('PROXY_RECOVERY_UNAVAILABLE', '这个会话当前不能恢复重试')
        _recovery_batch(cursor, tenant_id, task_id, target)
        _lock_start(cursor, tenant_id, task['wecom_account_id'])
        conflicts = _running_session_owners(cursor, tenant_id, task['wecom_account_id'],
                                            task_id, [target['session']])
        if conflicts:
            raise _err('PROXY_SESSION_OWNED',
                       f'同一企微账号的会话已由运行中的任务 #{conflicts[0]["task_id"]} 监控')
        cursor.execute(
            '''UPDATE bs_wecom_proxy_task_sessions SET status=%s,
                   updated_at=CURRENT_TIMESTAMP WHERE id=%s RETURNING *''',
            (TARGET_ACTIVE, target_id))
        target = _row(cursor.fetchone())
        conn.commit()
    return _public_target(target, task['status'])


def _recovery_target(cursor, tenant_id, user_id, task_id, target_id):
    cursor.execute(
        """SELECT * FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND user_id=%s AND task_id=%s AND id=%s FOR UPDATE""",
        (tenant_id, user_id, task_id, target_id))
    target = _row(cursor.fetchone())
    if not target or target['status'] != TARGET_HALTED:
        raise _err('PROXY_RECOVERY_UNAVAILABLE', '这个会话当前不能恢复')
    return target


def _check_rebaseline_in_tx(cursor, task, target):
    if not _cursor_recovery_reason(target):
        raise _err('PROXY_RECOVERY_UNAVAILABLE', '这个会话当前不能重建基线')
    tenant_id, account = task['tenant_id'], task['wecom_account_id']
    if _running_session_owners(cursor, tenant_id, account, task['id'], [target['session']]):
        raise _err('PROXY_SESSION_OWNED', '同一企微账号的会话已由其他运行中的任务监控')
    cursor.execute(
        """SELECT 1 FROM bs_wecom_proxy_batches
            WHERE tenant_id=%s AND session=%s AND status=ANY(%s)
            UNION ALL
           SELECT 1 FROM bs_wecom_proxy_task_sessions
            WHERE tenant_id=%s AND session=%s AND opening_send_status IN ('sending','unknown','unconfirmed')
            UNION ALL
           SELECT 1 FROM bs_wecom_proxy_task_sessions s
             JOIN local_tool_invocations i ON i.tenant_id=s.tenant_id AND i.user_id=s.user_id
                      AND i.id=s.monitor_invocation_id
            WHERE s.id=%s AND i.state IN ('queued','claimed','running','cancel_requested')
            LIMIT 1""",
        (tenant_id, target['session'], [*BATCH_UNDECIDED, BATCH_RUNNING],
         tenant_id, target['session'], target['id']))
    if cursor.fetchone():
        raise _err('PROXY_BATCH_OCCUPIED', '会话仍有未完成的读写或回答，暂不能重建基线')


def request_target_recovery(tenant_id, user_id, task_id, target_id, *, mode=None,
                            expected=None, baseline=None):
    if mode is None:
        return _request_zero_send_recovery(tenant_id, user_id, task_id, target_id)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED or (task['status'] == TASK_RUNNING and task['stop_requested']):
            raise _err('PROXY_STATE_CONFLICT', '请等待任务完全停止后再恢复')
        target = _recovery_target(cursor, tenant_id, user_id, task_id, target_id)
        key = (tenant_id, user_id, task['device_id'], task['wecom_account_id'])
        if mode == 'probe':
            if task['status'] != TASK_RUNNING or not _public_monitor_retry(target):
                raise _err('PROXY_RECOVERY_UNAVAILABLE', '这个会话当前不能立即检测')
            _clear_retry_backoff_in_tx(cursor, key, target_id=target_id, early=True)
        elif mode == 'rebaseline':
            _lock_start(cursor, tenant_id, task['wecom_account_id'])
            _check_rebaseline_in_tx(cursor, task, target)
            if baseline is None:
                return task, target
            old_task, old_target = expected
            relevant = ('status', 'halted_reason', 'wb1_cursor', 'source_generation',
                        'processed_position', 'last_checked_at', 'monitor_invocation_id')
            if task['revision'] != old_task['revision'] or task['status'] != old_task['status'] or any(
                    target[field] != old_target[field] for field in relevant):
                raise _err('PROXY_STATE_CONFLICT', '会话读取状态已变化，请重新检测')
            if baseline['self_user_id'] != task['wecom_account_id']:
                raise _err('PROXY_ACCOUNT_MISMATCH', '设备当前企微账号与任务固定账号不一致')
            if not _restore_monitor_target(cursor, tenant_id, task_id, target_id, baseline,
                                           [target['halted_reason']]):
                raise _err('PROXY_BATCH_OCCUPIED', '会话仍有未完成的回答，暂不能重建基线')
            _clear_retry_backoff_in_tx(cursor, key)
        else:
            raise _err('VALIDATION_FAILED', '恢复方式无效', 400)
        cursor.execute('SELECT * FROM bs_wecom_proxy_task_sessions WHERE id=%s', (target_id,))
        target = _row(cursor.fetchone())
        conn.commit()
    return _public_target(target, task['status'])


def complete_start(tenant_id, user_id, task_id, *, device_id, self_user_id, baselines):
    """启动落位：核对账号一致与归属唯一，建缺失基线、恢复只读监控并登记 web_session_id。

    - baselines：{locator: {'cursor','generation','watermark'}}，仅用于
      尚未保存 wb1_cursor 的目标；已有游标的目标继续从原位置读取；
    - 账号一致性以受信读取返回的 self_user_id 核对（运行条件，不要求配置工具）；
    - 归属唯一性在同账号 advisory lock 事务内权威复核，冲突明确报错。
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED:
            raise _err('PROXY_TASK_DELETED', '任务已删除，不可启动')
        if task['status'] == TASK_RUNNING:
            raise _err('PROXY_STATE_CONFLICT', '任务已在运行中')
        if str(device_id) != str(task['device_id']):
            raise _err('PROXY_DEVICE_MISMATCH', '读取来源设备与任务固定设备不一致，未启动')
        if self_user_id != task['wecom_account_id']:
            raise _err('PROXY_ACCOUNT_MISMATCH', '设备当前企微账号与任务固定账号不一致，未启动')
        _lock_start(cursor, tenant_id, task['wecom_account_id'])
        publish_opening = not task['has_started'] and task['opening_message'] is not None
        if publish_opening:
            lock_device_group_in_tx(cursor, task)
        targets = _start_targets(cursor, tenant_id, task_id, for_update=True)
        if not targets:
            raise _err('PROXY_NO_TARGETS', '任务没有启用的会话目标，请先编辑添加')
        conflicts = _running_session_owners(cursor, tenant_id, task['wecom_account_id'],
                                            task_id, [item['session'] for item in targets])
        if conflicts:
            owner = conflicts[0]['task_id']
            raise _err('PROXY_SESSION_OWNED',
                       f'同一企微账号的会话已由运行中的任务 #{owner} 监控，请先停止该任务或调整会话')
        baselines = baselines or {}
        for target in targets:
            locator = target['session']
            if target['status'] == TARGET_ACTIVE and target['halted_reason'] == 'zero_send_retry_exhausted':
                batch = _recovery_batch(cursor, tenant_id, task_id, target)
                create_batch_in_tx(
                    cursor, tenant_id, user_id, task_id=task_id, session=locator,
                    batch_end_msg_id=batch['batch_end_msg_id'],
                    input_snapshot=batch['input_snapshot'], agent_id=task['agent_id'],
                    instruction_snapshot=task['instruction'],
                    web_session_id=target['web_session_id'], reply_mode=batch['reply_mode'])
                cursor.execute(
                    '''UPDATE bs_wecom_proxy_task_sessions SET halted_reason=NULL,
                           halted_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=%s''',
                    (target['id'],))
            if monitor_target_needs_baseline(target):
                baseline = baselines.get(locator)
                if baseline is None:
                    raise _err('PROXY_BASELINE_MISSING', '监控恢复需要重新读取当前会话水位')
                if not _restore_monitor_target(cursor, tenant_id, task_id, target['id'], baseline,
                                               [target['halted_reason']]):
                    raise _err('PROXY_BATCH_OCCUPIED', '会话原回答仍在执行，暂不能重建监控位置')
            elif target['wb1_cursor'] is None:
                baseline = baselines.get(locator)
                if baseline is None:
                    raise _err('PROXY_BASELINE_MISSING',
                               f'会话基线读取结果缺失，未启动：{locator[:60]}')
                cursor.execute(
                    '''UPDATE bs_wecom_proxy_task_sessions SET
                           wb1_cursor=%s, source_generation=%s, latest_seen_msg_id=%s,
                           processed_position=%s, baseline_origin='initial', updated_at=CURRENT_TIMESTAMP,
                           last_checked_at=CURRENT_TIMESTAMP
                       WHERE id=%s''',
                    (baseline.get('cursor'), baseline.get('generation'),
                     baseline.get('watermark'), baseline.get('watermark'), target['id']))
            if not target['web_session_id']:
                session_id = _register_web_session_in_tx(
                    cursor, tenant_id, user_id, task_id, task['title'], locator)
                cursor.execute(
                    '''UPDATE bs_wecom_proxy_task_sessions SET web_session_id=%s,
                           updated_at=CURRENT_TIMESTAMP WHERE id=%s''',
                    (session_id, target['id']))
        if publish_opening:
            cursor.execute(
                '''UPDATE bs_wecom_proxy_task_sessions SET opening_send_status='pending'
                    WHERE tenant_id=%s AND task_id=%s AND id=ANY(%s)''',
                (tenant_id, task_id, [item['id'] for item in targets]))
        cursor.execute(
            '''UPDATE bs_wecom_proxy_tasks SET status='running', stop_requested=FALSE, has_started=TRUE,
                   revision=revision+1, updated_at=CURRENT_TIMESTAMP WHERE id=%s RETURNING *''',
            (task_id,))
        task = _row(cursor.fetchone())
        _clear_retry_backoff_in_tx(cursor, (tenant_id, user_id, device_id, self_user_id))
        cursor.execute(
            '''UPDATE bs_wecom_proxy_task_sessions SET monitor_scan=NULLIF(monitor_scan - %s::text[], '{}'::jsonb)
                WHERE tenant_id=%s AND task_id=%s AND status IN ('active','halted')
                  AND monitor_invocation_id IS NULL AND monitor_scan ? 'retry_at' ''',
            (list(MONITOR_RETRY_KEYS), tenant_id, task_id))
        conn.commit()
    return task


# ==================== 停止 / 编辑 / 软删除 ====================

def settle_stop_in_tx(cursor, task):
    """停止收敛：stop_requested 置位且无 running 批（当前批结束或进入等待）时落 stopped。

    stop_requested 保留为请求留痕，启动时清零；P4 无真实批次时立即收敛，
    P5 批次结束后复用。返回是否发生收敛。
    """
    if not task.get('stop_requested') or task.get('status') != TASK_RUNNING:
        return False
    cursor.execute(
        '''SELECT 1 FROM bs_wecom_proxy_batches
           WHERE tenant_id=%s AND task_id=%s AND status='running' LIMIT 1''',
        (task['tenant_id'], task['id']))
    if cursor.fetchone():
        return False
    cursor.execute('''SELECT 1 FROM bs_wecom_proxy_task_sessions
                      WHERE tenant_id=%s AND task_id=%s AND opening_send_status='sending' LIMIT 1''',
                   (task['tenant_id'], task['id']))
    if cursor.fetchone():
        return False
    cursor.execute(
        '''UPDATE bs_wecom_proxy_tasks SET status='stopped', updated_at=CURRENT_TIMESTAMP
           WHERE id=%s''', (task['id'],))
    return True


def request_stop(tenant_id, user_id, task_id):
    """停止：置 stop_requested（running 中允许）；当前无执行时立即落 stopped。"""
    from .proxy_prepared import stop_unstarted_in_tx

    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED:
            raise _err('PROXY_TASK_DELETED', '任务已删除')
        if task['status'] != TASK_RUNNING:
            raise _err('PROXY_STATE_CONFLICT', '任务不在运行中')
        stop_unstarted_in_tx(cursor, task)
        # This row transition races atomically with the existing /started UPDATE.
        cursor.execute(
            '''UPDATE local_tool_invocations i SET state='cancelled', effect='none', finished_at=NOW()
                 FROM bs_wecom_proxy_task_sessions s
                WHERE s.tenant_id=%s AND s.user_id=%s AND s.task_id=%s
                  AND s.opening_send_invocation_id=i.id AND i.tenant_id=s.tenant_id
                  AND i.user_id=s.user_id AND i.business_kind='wecom_proxy_opening'
                  AND i.state IN ('queued','claimed')''',
            (tenant_id, user_id, task_id))
        cursor.execute(
            '''UPDATE bs_wecom_proxy_task_sessions s SET opening_send_status='cancelled'
                WHERE s.tenant_id=%s AND s.user_id=%s AND s.task_id=%s
                  AND (s.opening_send_status='pending' OR (s.opening_send_status='sending' AND EXISTS (
                    SELECT 1 FROM local_tool_invocations i
                    WHERE i.id=s.opening_send_invocation_id AND i.tenant_id=s.tenant_id
                      AND i.user_id=s.user_id AND i.state='cancelled' AND i.effect='none')))''',
            (tenant_id, user_id, task_id))
        reset_monitor_read_in_tx(cursor, tenant_id, task_id)
        cursor.execute(
            '''UPDATE bs_wecom_proxy_tasks SET stop_requested=TRUE, updated_at=CURRENT_TIMESTAMP
               WHERE id=%s RETURNING *''', (task_id,))
        task = _row(cursor.fetchone())
        settled = settle_stop_in_tx(cursor, task)
        if settled:
            cursor.execute('SELECT * FROM bs_wecom_proxy_tasks WHERE id=%s', (task_id,))
            task = _row(cursor.fetchone())
        conn.commit()
    task['stop_settled'] = settled
    return task


def end_undecided_batches_in_tx(cursor, tenant_id, task_id, sessions, end_status):
    """未决批次（pending/waiting/reconcile_hold）转 ended_by_*，不得再恢复发送。"""
    if end_status not in BATCH_END_STATUSES:
        raise ValueError(f'非法批次结束状态：{end_status}')
    conditions = ['tenant_id=%s', 'task_id=%s', 'status=ANY(%s)',
                  "NOT (reply_mode IS NOT DISTINCT FROM 'prepare' AND status='reconcile_hold')"]
    params = [tenant_id, task_id, list(BATCH_UNDECIDED)]
    if sessions:
        conditions.append('session=ANY(%s)')
        params.append(list(sessions))
    cursor.execute(
        f'''UPDATE bs_wecom_proxy_batches
            SET status=%s, finished_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
            WHERE {' AND '.join(conditions)}''',
        (end_status, *params))
    return cursor.rowcount


def end_batches_for_rebind_in_tx(cursor, tenant_id, task_id):
    """换绑设备：任务已停止，未决批次（含准备模式 reconcile_hold）转 ended_by_rebind。

    旧设备不再可达，对账与回执都无法收敛；按已保存的结果结案，不重放。"""
    cursor.execute(
        '''UPDATE bs_wecom_proxy_batches
            SET status=%s, finished_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
            WHERE tenant_id=%s AND task_id=%s AND status=ANY(%s)''',
        (BATCH_ENDED_BY_REBIND, tenant_id, task_id, list(BATCH_UNDECIDED)))
    return cursor.rowcount


def mark_target_halted_in_tx(cursor, tenant_id, task_id, session, reason):
    """目标停住待人工（零发送重试再失败、代际/游标失效等；其他会话继续）。P5 复用。"""
    cursor.execute(
        '''UPDATE bs_wecom_proxy_task_sessions SET status='halted', halted_reason=%s,
               halted_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
           WHERE tenant_id=%s AND task_id=%s AND session=%s AND status='active' ''',
        (reason[:500], tenant_id, task_id, session))
    return cursor.rowcount > 0


def edit_stopped_task(tenant_id, user_id, task_id, *, title=None, instruction=None,
                      add_sessions=None, add_baselines=None, remove_sessions=None,
                      opening_message=OPENING_MESSAGE_UNSET):
    """已停止编辑：标题/指令直接改；新增目标沿编辑加入水位落行；移除目标结批。

    - add_baselines：{locator: {'cursor','generation','watermark'}}，由编辑 API
      经受信一次性读取取得（Q3：baseline_origin='edit_join_read'，保存游标＋
      代际＋当时水位，后续启动不得覆盖）；
    - running 期间拒绝一切编辑（含 stop_requested 等待收敛期间）。
    """
    new_title = _validate_title(title) if title is not None else None
    new_instruction = _validate_instruction(instruction) if instruction is not None else None
    if opening_message is not OPENING_MESSAGE_UNSET:
        opening_message = validate_opening_message(opening_message)
    add_locators = _validate_sessions(add_sessions) if add_sessions else []
    remove_locators = _validate_sessions(remove_sessions) if remove_sessions else []
    overlap = set(add_locators) & set(remove_locators)
    if overlap:
        raise _err('VALIDATION_FAILED', '同一会话不能同时新增和移除', 400)
    baselines = add_baselines or {}
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED:
            raise _err('PROXY_TASK_DELETED', '任务已删除，不可编辑')
        if task['status'] != TASK_STOPPED:
            raise _err('PROXY_STATE_CONFLICT', '任务运行中不可编辑，请先停止')
        if opening_message is not OPENING_MESSAGE_UNSET and task['has_started']:
            raise _err('PROXY_STATE_CONFLICT', '任务首次启动后不能修改首次发送消息')
        existing = _task_targets(cursor, tenant_id, task_id, for_update=True)
        existing_by_session = {item['session']: item for item in existing}
        for locator in add_locators:
            current = existing_by_session.get(locator)
            if current is not None and current['status'] in (TARGET_ACTIVE, TARGET_HALTED):
                raise _err('PROXY_SESSION_INVALID', '会话已在本任务中，无需重复添加', 409)
            baseline = baselines.get(locator)
            if baseline is None:
                raise _err('PROXY_BASELINE_MISSING', f'编辑加入水位读取结果缺失：{locator[:60]}')
        if add_locators:
            _validated_targets(cursor, tenant_id, user_id, add_locators,
                               account=task['wecom_account_id'], device_id=task['device_id'])
        for locator in add_locators:
            baseline = baselines[locator]
            cursor.execute(
                '''INSERT INTO bs_wecom_proxy_task_sessions
                       (tenant_id, user_id, task_id, session, source_generation, wb1_cursor,
                        baseline_origin, processed_position, latest_seen_msg_id, status,
                        last_checked_at)
                   VALUES (%s,%s,%s,%s,%s,%s,'edit_join_read',%s,%s,'active',CURRENT_TIMESTAMP)
                   ON CONFLICT (tenant_id, task_id, session) DO UPDATE SET
                       status='active', source_generation=EXCLUDED.source_generation,
                       wb1_cursor=EXCLUDED.wb1_cursor,
                       baseline_origin='edit_join_read',
                       processed_position=EXCLUDED.processed_position,
                       latest_seen_msg_id=EXCLUDED.latest_seen_msg_id,
                       pending_inbound='[]'::jsonb, monitor_invocation_id=NULL, monitor_scan=NULL,
                       halted_reason=NULL, halted_at=NULL, updated_at=CURRENT_TIMESTAMP,
                       last_checked_at=CURRENT_TIMESTAMP''',
                (tenant_id, user_id, task_id, locator, baseline.get('generation'),
                 baseline.get('cursor'), baseline.get('watermark'), baseline.get('watermark')))
        if remove_locators:
            cursor.execute(
                '''UPDATE bs_wecom_proxy_task_sessions SET status='removed',
                       updated_at=CURRENT_TIMESTAMP
                   WHERE tenant_id=%s AND task_id=%s AND session=ANY(%s)
                     AND status IN ('active','halted')''',
                (tenant_id, task_id, remove_locators))
            end_undecided_batches_in_tx(cursor, tenant_id, task_id, remove_locators,
                                        BATCH_ENDED_BY_REMOVAL)
        fields, params = [], []
        if new_title is not None:
            fields.append('title=%s')
            params.append(new_title)
        if new_instruction is not None:
            if new_instruction != task['instruction']:
                from .proxy_prepared import replace_ready_in_tx

                replace_ready_in_tx(cursor, tenant_id, task_id)
            fields.append('instruction=%s')
            params.append(new_instruction)
        if opening_message is not OPENING_MESSAGE_UNSET:
            fields.append('opening_message=%s')
            params.append(opening_message)
        fields.append('revision=revision+1')
        fields.append('updated_at=CURRENT_TIMESTAMP')
        cursor.execute(
            f'''UPDATE bs_wecom_proxy_tasks SET {', '.join(fields)} WHERE id=%s RETURNING *''',
            (*params, task_id))
        task = _row(cursor.fetchone())
        targets = _task_targets(cursor, tenant_id, task_id)
        conn.commit()
    task['targets'] = [_public_target(target, task['status']) for target in targets]
    return task


def soft_delete_task(tenant_id, user_id, task_id):
    """软删除：仅已停止可删；置 deleted、退出归属，未决批次转 ended_by_delete。"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        task = _task_for_update(cursor, tenant_id, user_id, task_id)
        if task['status'] == TASK_DELETED:
            raise _err('PROXY_ALREADY_DELETED', '任务已删除')
        if task['status'] != TASK_STOPPED:
            raise _err('PROXY_STATE_CONFLICT', '仅已停止任务可删除，请先停止')
        cursor.execute(
            '''UPDATE bs_wecom_proxy_tasks SET status='deleted', deleted_at=CURRENT_TIMESTAMP,
                   revision=revision+1, updated_at=CURRENT_TIMESTAMP WHERE id=%s RETURNING *''',
            (task_id,))
        task = _row(cursor.fetchone())
        end_undecided_batches_in_tx(cursor, tenant_id, task_id, None, BATCH_ENDED_BY_DELETE)
        conn.commit()
    return task


# ==================== 批次建行与状态迁移（P5/P6 复用） ====================

def create_batch_in_tx(cursor, tenant_id, user_id, *, task_id, session, batch_end_msg_id,
                       input_snapshot, agent_id, instruction_snapshot, web_session_id, retry_count=0, reply_mode=None):
    """建 pending 批次（冻结上界＋输入快照＋当时指令；P5 监控循环接入）。

    同会话仅一个未决批次由部分唯一索引 uq_bs_wecom_proxy_batches_session_undecided
    在事务内核对（P4 CR 备注③）：SELECT FOR UPDATE 锁不住不存在的行（幻影读），
    唯一索引在 READ COMMITTED 下原子判重且覆盖 P6 全部写入路径。并发重复建批时
    后写方收到 PROXY_BATCH_OCCUPIED（唯一冲突已中止当前事务，由调用方回滚）。
    """
    try:
        cursor.execute(
            '''INSERT INTO bs_wecom_proxy_batches
                   (tenant_id, user_id, task_id, session, batch_end_msg_id, input_snapshot,
                    agent_id, instruction_snapshot, web_session_id, retry_count, reply_mode, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending') RETURNING *''',
            (tenant_id, user_id, task_id, session, batch_end_msg_id,
             Json(input_snapshot) if input_snapshot is not None else None,
             agent_id, instruction_snapshot, web_session_id, retry_count, reply_mode))
    except pg_errors.UniqueViolation:
        raise _err('PROXY_BATCH_OCCUPIED',
                   f'该会话已有未决批次，不重复建批：{(session or "")[:60]}') from None
    return _row(cursor.fetchone())


def requeue_waiting_batches_in_tx(cursor, tenant_id, *, task_ids=None):
    """waiting 批次恢复重排（P5 机制，恢复 Runner 提交属 P6 挂钩）。

    任务 running、目标 active 且任务未 stop_requested 的等待批 waiting→pending
    回队列；updated_at 刷新为重排时间，派发侧（P6）按 updated_at 取队首即得
    "重排到队尾、其他会话先执行"语义。stop_requested、目标 removed 或任务
    deleted 的等待批不恢复（批次保留，留待下次启动后排队）。reconcile_hold
    和终态失败批有独立的处理路径。返回重排批次数。
    """
    sql = '''SELECT b.id FROM bs_wecom_proxy_batches b
             JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id
             JOIN bs_wecom_proxy_task_sessions s ON s.tenant_id=b.tenant_id
                    AND s.task_id=b.task_id AND s.session=b.session
             WHERE b.tenant_id=%s AND b.status=%s AND t.status=%s
               AND t.stop_requested=FALSE AND s.status=%s'''
    params = [tenant_id, BATCH_WAITING, TASK_RUNNING, TARGET_ACTIVE]
    if task_ids:
        sql += ' AND b.task_id=ANY(%s)'
        params.append(list(task_ids))
    sql += ' ORDER BY b.id'
    cursor.execute(sql, tuple(params))
    batch_ids = [row['id'] for row in cursor.fetchall()]
    requeued = 0
    for batch_id in batch_ids:
        try:
            transition_batch_in_tx(cursor, tenant_id, batch_id, BATCH_PENDING)
            requeued += 1
        except ConversationServiceError as exc:
            if exc.code != 'PROXY_BATCH_STATE_INVALID':
                raise
            # 并发下状态已变（如 P6 已恢复派发）：跳过该批，不中断重排
    return requeued


def transition_batch_in_tx(cursor, tenant_id, batch_id, to_status, *, runner_id=None,
                           cli_error=None, end_json=None, send_results=None):
    """按契约状态机推进批次；未结案发送只允许核定终态。

    - →running 记 started_at（首派 COALESCE 保留首次）；终态记 finished_at；
    - runner_id/cli_error/end_json 提供时随迁移写入。
    """
    cursor.execute(
        '''SELECT * FROM bs_wecom_proxy_batches WHERE id=%s AND tenant_id=%s FOR UPDATE''',
        (batch_id, tenant_id))
    batch = _row(cursor.fetchone())
    if batch is None:
        raise _err('PROXY_NOT_FOUND', '批次不存在或无权访问', 404)
    if batch['status'] == to_status:
        return batch
    allowed = BATCH_TRANSITIONS.get(batch['status'], set())
    prepared_resume = (batch.get('reply_mode') == 'prepare' and batch['status'] == BATCH_RECONCILE_HOLD
                       and to_status == BATCH_PENDING)
    if to_status not in allowed and not prepared_resume:
        raise _err('PROXY_BATCH_STATE_INVALID',
                   f'批次状态不允许从 {batch["status"]} 迁移到 {to_status}')
    fields = ['status=%s', 'updated_at=CURRENT_TIMESTAMP']
    params = [to_status]
    if runner_id is not None:
        fields.append('runner_id=%s')
        params.append(runner_id)
    if cli_error is not None:
        fields.append('cli_error=%s')
        params.append(cli_error)
    elif to_status == BATCH_SUCCEEDED:
        fields.append('cli_error=NULL')
    if end_json is not None:
        fields.append('end_json=%s')
        params.append(Json(end_json))
    if send_results is not None:
        fields.append('send_results=%s')
        params.append(Json(send_results))
    if to_status == BATCH_RUNNING:
        fields.append('started_at=COALESCE(started_at, CURRENT_TIMESTAMP)')
    if to_status in BATCH_TERMINAL:
        fields.append('finished_at=CURRENT_TIMESTAMP')
    cursor.execute(
        f'''UPDATE bs_wecom_proxy_batches SET {', '.join(fields)} WHERE id=%s RETURNING *''',
        (*params, batch_id))
    return _row(cursor.fetchone())


def session_watermark(data, locator):
    """从批量读取结果提取该会话已见最高 msg_id（当前水位）。"""
    if not isinstance(data, dict):
        return None
    entries = []
    if isinstance(data.get('sessions'), list):
        entries = [item for item in data['sessions'] if isinstance(item, dict)]
    elif data.get('session') == locator and isinstance(data.get('messages'), list):
        entries = [{'session': locator, 'messages': data['messages']}]
    for entry in entries:
        if entry.get('session') != locator:
            continue
        ids = [item.get('msg_id') for item in entry.get('messages') or []
               if isinstance(item, dict) and isinstance(item.get('msg_id'), int)
               and not isinstance(item.get('msg_id'), bool)]
        return max(ids) if ids else None
    return None


# ==================== 派发与核定（P6：回答 Runner 编排） ====================

def start_batch_in_tx(cursor, tenant_id, batch_id):
    """派发占用：pending→running（占用即监控组级阻塞信号，proxy_monitor 复用）。"""
    return transition_batch_in_tx(cursor, tenant_id, batch_id, BATCH_RUNNING)


def revert_batch_in_tx(cursor, tenant_id, batch_id, error):
    """派发提交失败回退：running→pending 并记 cli_error（队列不卡死）。"""
    return transition_batch_in_tx(cursor, tenant_id, batch_id, BATCH_PENDING,
                                  cli_error=error)


def get_batch(tenant_id, batch_id):
    """按 id 取批次行（核定与派发路径用）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bs_wecom_proxy_batches WHERE id=%s AND tenant_id=%s',
                       (batch_id, tenant_id))
        return _row(cursor.fetchone())


def update_processed_position_in_tx(cursor, tenant_id, task_id, session, position):
    """核定推进：processed_position → 批次冻结上界（契约 §5 推进语义）。"""
    cursor.execute(
        '''UPDATE bs_wecom_proxy_task_sessions SET processed_position=GREATEST(processed_position,%s),
               updated_at=CURRENT_TIMESTAMP
           WHERE tenant_id=%s AND task_id=%s AND session=%s AND status='active' ''',
        (position, tenant_id, task_id, session))
    return cursor.rowcount > 0


def reset_monitor_read_in_tx(cursor, tenant_id, task_id, session=None, *, queued_only=False):
    """Detach the selected subscribers and retire queued reads with no remaining owner."""
    query = """SELECT id,user_id,monitor_invocation_id FROM bs_wecom_proxy_task_sessions
                WHERE tenant_id=%s AND task_id=%s"""
    query += (' AND monitor_invocation_id IS NOT NULL' if queued_only else
              ' AND (monitor_invocation_id IS NOT NULL OR monitor_scan IS NOT NULL)')
    params = (tenant_id, task_id)
    if session is not None:
        query += ' AND session=%s'
        params += (session,)
    cursor.execute(query + ' ORDER BY id FOR UPDATE', params)
    targets = cursor.fetchall()
    if not targets:
        return
    user_id = targets[0]['user_id']
    linked = list({str(target['monitor_invocation_id']) for target in targets if target['monitor_invocation_id']})
    queued = []
    if linked:
        # Serialize detachment of the last subscribers of a shared read. Each
        # caller checks the remaining rows after it holds the invocation lock.
        cursor.execute(
            """SELECT id FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s AND id=ANY(%s::uuid[])
                 AND business_kind='wecom_proxy_monitor_read' AND state='queued' ORDER BY id FOR UPDATE""",
            (tenant_id, user_id, linked))
        queued = [str(row['id']) for row in cursor.fetchall()]
    if queued_only:
        # Authorization rejection formerly cancelled only queued reads. A read
        # claimed while waiting for the lock and standalone scan data stay put.
        queued_ids = set(queued)
        targets = [target for target in targets if str(target['monitor_invocation_id']) in queued_ids]
        if not targets:
            return
    cursor.execute(
        """UPDATE bs_wecom_proxy_task_sessions SET monitor_invocation_id=NULL,
                   monitor_scan=CASE WHEN %s AND (monitor_scan ? 'batch_index') IS NOT TRUE THEN monitor_scan END
            WHERE tenant_id=%s AND task_id=%s AND id=ANY(%s)""",
        (queued_only, tenant_id, task_id, [target['id'] for target in targets]))
    if queued:
        cursor.execute(
            f"""UPDATE local_tool_invocations i SET state='cancelled',effect='none',finished_at=NOW()
                 WHERE i.tenant_id=%s AND i.user_id=%s AND i.id=ANY(%s::uuid[]) AND i.state='queued'
                   AND NOT EXISTS (SELECT 1 FROM bs_wecom_proxy_task_sessions s JOIN bs_wecom_proxy_tasks t
                       ON t.tenant_id=s.tenant_id AND t.id=s.task_id AND t.user_id=s.user_id
                      WHERE s.tenant_id=i.tenant_id AND s.user_id=i.user_id AND s.monitor_invocation_id=i.id
                        AND t.status='running' AND NOT t.stop_requested AND {MONITOR_TARGET_CONDITION})""",
            (tenant_id, user_id, queued))


def finish_answer_read_in_tx(cursor, batch):
    """Commit the exact cursor returned by the source and the separate inbound upper bound."""
    tenant_id, task_id, session = batch['tenant_id'], batch['task_id'], batch['session']
    snapshot = batch.get('input_snapshot') or {}
    read_range = snapshot.get('read_range')
    update_processed_position_in_tx(cursor, tenant_id, task_id, session, batch['batch_end_msg_id'])
    if read_range:
        cursor.execute(
            """UPDATE bs_wecom_proxy_task_sessions SET wb1_cursor=%s
                WHERE tenant_id=%s AND task_id=%s AND session=%s AND status='active'
                  AND source_generation=%s AND wb1_cursor=%s""",
            (read_range['end_cursor'], tenant_id, task_id, session,
             snapshot['source_generation'], read_range['start_cursor']))
