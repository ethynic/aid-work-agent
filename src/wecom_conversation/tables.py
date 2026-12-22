"""bs_wecom_* 业务表 DDL（设计 §6 最小边界＋代理任务契约 §4 三表）。

四处同步：本模块 / deploy/init-postgres.sql / deploy/db_update.yaml（增量块）/
tests/unit/wecom_conversation。业务表规范列 tenant_id/user_id/created_at；
无外键/触发器，引用完整性在 Python 层校验（database_dev 规范）。

唯一键（设计 §3.2/§5.2）：
- 会话 UNIQUE(tenant_id, user_id, source_account_id, source_conversation_id)
- 消息 UNIQUE(tenant_id, conversation_id, source_generation, source_message_id)
- 日报 UNIQUE(tenant_id, conversation_id, business_date)

旧列兼容保留、停止业务读写：is_followed/followed_at（人工开关已删）、
collection_runner_id/last_read_invocation_id（采集生命周期与业务恢复游标已删）、
generation_* / refreshed_at / refresh_invocation_id / input_watermark（生成状态
机与刷新证明已删）、handling（工单状态已删）。不为字段整洁 DROP/重建。
"""
from __future__ import annotations

CONVERSATIONS_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_conversations (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    source_account_id TEXT NOT NULL,
    source_conversation_id TEXT NOT NULL,
    session_locator TEXT NOT NULL,
    name TEXT,
    kind TEXT,
    peer_platform TEXT,
    device_id UUID,
    is_followed BOOLEAN NOT NULL DEFAULT TRUE,
    followed_at TIMESTAMPTZ,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    collection_runner_id TEXT,
    last_read_invocation_id UUID,
    last_checked_at TIMESTAMPTZ,
    last_archived_at TIMESTAMPTZ,
    enroll_reasons JSONB,
    daily_plan_task_id TEXT,
    coverage JSONB,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (tenant_id, user_id, source_account_id, source_conversation_id)
)
"""

CONVERSATIONS_OWNER_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_conversations_owner
    ON bs_wecom_conversations (tenant_id, user_id, updated_at DESC)
"""

CONVERSATIONS_PLAN_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_conversations_plan
    ON bs_wecom_conversations (tenant_id, user_id, daily_plan_task_id)
"""

MESSAGES_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_messages (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    conversation_id BIGINT NOT NULL,
    source_generation TEXT NOT NULL,
    source_message_id BIGINT NOT NULL,
    server_id TEXT,
    source_invocation_id UUID,
    sender_id TEXT,
    sender_name TEXT,
    name_source TEXT,
    sender_platform TEXT NOT NULL DEFAULT 'unknown',
    sender_side TEXT NOT NULL,
    kind TEXT,
    text TEXT,
    text_format TEXT,
    system BOOLEAN NOT NULL DEFAULT FALSE,
    parse_trusted BOOLEAN NOT NULL DEFAULT FALSE,
    baseline BOOLEAN NOT NULL DEFAULT FALSE,
    sent_at TIMESTAMPTZ,
    source_time_text TEXT,
    source_fields JSONB,
    attachment_ref JSONB,
    send_origin TEXT,
    origin_evidence JSONB,
    send_invocation_id UUID,
    handling TEXT,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (tenant_id, conversation_id, source_generation, source_message_id)
)
"""

MESSAGES_TIMELINE_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_messages_timeline
    ON bs_wecom_messages (tenant_id, conversation_id, sent_at, id)
"""

DAILY_SUMMARIES_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_daily_summaries (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    conversation_id BIGINT NOT NULL,
    business_date DATE NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    generation_runner_id TEXT,
    generation_started_at TIMESTAMPTZ,
    generation_status TEXT NOT NULL DEFAULT 'refreshing',
    last_error TEXT,
    refreshed_at TIMESTAMPTZ,
    refresh_invocation_id UUID,
    input_watermark BIGINT,
    snapshot_at TIMESTAMPTZ,
    generated_at TIMESTAMPTZ,
    source_runner_id TEXT,
    coverage JSONB,
    summary JSONB,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (tenant_id, conversation_id, business_date)
)
"""

DAILY_SUMMARIES_RANGE_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_daily_summaries_range
    ON bs_wecom_daily_summaries (tenant_id, user_id, business_date DESC)
"""

# ==================== 企微代理任务三表（代理任务契约 §4，P4） ====================
# 状态机由服务端维护（无触发器/外键；database_dev 规范）；Runtime/账号/智能体
# 创建后固定，换任何一项须另建任务；批次表即持久队列，不另建队列表。

PROXY_TASKS_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_proxy_tasks (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT 'main',
    instance_id TEXT,
    device_id UUID NOT NULL,
    wecom_account_id TEXT NOT NULL,
    self_user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    instruction TEXT NOT NULL,
    opening_message TEXT,
    has_started BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL DEFAULT 'stopped',
    stop_requested BOOLEAN NOT NULL DEFAULT FALSE,
    revision BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    deleted_at TIMESTAMPTZ
)
"""

PROXY_TASKS_OWNER_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_tasks_owner
    ON bs_wecom_proxy_tasks (tenant_id, user_id, status, updated_at DESC)
"""

PROXY_TASKS_ACCOUNT_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_tasks_account
    ON bs_wecom_proxy_tasks (tenant_id, wecom_account_id, status)
"""

PROXY_TASK_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_proxy_task_sessions (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    task_id BIGINT NOT NULL,
    session TEXT NOT NULL,
    web_session_id TEXT,
    source_generation TEXT,
    wb1_cursor TEXT,
    baseline_origin TEXT,
    processed_position BIGINT,
    latest_seen_msg_id BIGINT,
    pending_inbound JSONB NOT NULL DEFAULT '[]'::jsonb,
    monitor_invocation_id UUID,
    monitor_scan JSONB,
    -- P7 评审补充（加性）：无候选仅推游标的监控轮次数（空闲读取，零回答 Runner）
    idle_read_count INTEGER NOT NULL DEFAULT 0,
    -- P7 评审补充（加性）：最近一次实际监控读取时刻（仅真实读取写入，新建/核定不写）
    last_checked_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'active',
    halted_reason TEXT,
    halted_at TIMESTAMPTZ,
    opening_send_status TEXT,
    opening_send_retry_count INTEGER NOT NULL DEFAULT 0,
    opening_send_invocation_id UUID,
    opening_send_reconcile_id UUID,
    opening_send_error TEXT,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (tenant_id, task_id, session)
)
"""

PROXY_TASK_SESSIONS_TASK_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_task_sessions_task
    ON bs_wecom_proxy_task_sessions (tenant_id, task_id, status)
"""

PROXY_BATCHES_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_proxy_batches (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    task_id BIGINT NOT NULL,
    session TEXT NOT NULL,
    batch_end_msg_id BIGINT,
    input_snapshot JSONB,
    agent_id TEXT,
    instruction_snapshot TEXT,
    web_session_id TEXT,
    runner_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    submit_text TEXT,
    reply_mode TEXT,
    reply_plan JSONB,
    send_results JSONB NOT NULL DEFAULT '[]'::jsonb,
    end_json JSONB,
    cli_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    -- P7 评审补充（加性）：本批回答 Runner 结算积分累计（重试跨 attempt 累加；
    -- 取 Runner 终态 public_result.credit_cost，权威仍在 chat_records）
    credit_cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
)
"""

PROXY_BATCHES_QUEUE_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_batches_queue
    ON bs_wecom_proxy_batches (tenant_id, task_id, session, status)
"""

PROXY_BATCHES_TASK_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_batches_task
    ON bs_wecom_proxy_batches (tenant_id, task_id, status)
"""

# 同会话单未决批不变式（代理任务契约 §9.3，P4 CR 备注③）：事务内 SELECT FOR
# UPDATE 锁不住不存在的行（幻影），部分唯一索引在 READ COMMITTED 下原子判重，
# 并覆盖 P6 全部写入路径；failed→pending 重试一次不受影响（failed 不在谓词内）
PROXY_BATCHES_UNDECIDED_UNIQUE_DDL = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_bs_wecom_proxy_batches_session_undecided
    ON bs_wecom_proxy_batches (tenant_id, session)
    WHERE status IN ('pending', 'running', 'waiting', 'reconcile_hold')
"""

# 已按旧未交付 DDL 建表的环境补齐新列（幂等；与 CREATE TABLE 同步维护）
_ALTER_STATEMENTS = (
    "ALTER TABLE bs_wecom_conversations ADD COLUMN IF NOT EXISTS enroll_reasons JSONB",
    "ALTER TABLE bs_wecom_conversations ADD COLUMN IF NOT EXISTS daily_plan_task_id TEXT",
    "ALTER TABLE bs_wecom_daily_summaries ADD COLUMN IF NOT EXISTS snapshot_at TIMESTAMPTZ",
    "ALTER TABLE bs_wecom_daily_summaries ADD COLUMN IF NOT EXISTS generated_at TIMESTAMPTZ",
    "ALTER TABLE bs_wecom_daily_summaries ADD COLUMN IF NOT EXISTS source_runner_id TEXT",
    # P6 评审补充：持久化提交意图（submit_text），服务端重启后孤儿重提原样使用
    "ALTER TABLE bs_wecom_proxy_batches ADD COLUMN IF NOT EXISTS submit_text TEXT",
    "ALTER TABLE bs_wecom_proxy_batches ADD COLUMN IF NOT EXISTS reply_mode TEXT",
    "ALTER TABLE bs_wecom_proxy_batches ADD COLUMN IF NOT EXISTS reply_plan JSONB",
    "ALTER TABLE bs_wecom_proxy_batches ADD COLUMN IF NOT EXISTS send_results JSONB NOT NULL DEFAULT '[]'::jsonb",
    # P7 评审补充（加性）：空闲读取轮次计数与批次回答积分累计
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS idle_read_count INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMPTZ",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS pending_inbound JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS monitor_invocation_id UUID",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS monitor_scan JSONB",
    "ALTER TABLE bs_wecom_proxy_batches ADD COLUMN IF NOT EXISTS credit_cost DOUBLE PRECISION NOT NULL DEFAULT 0",
    "ALTER TABLE bs_wecom_proxy_tasks ADD COLUMN IF NOT EXISTS opening_message TEXT",
    "ALTER TABLE bs_wecom_proxy_tasks ADD COLUMN IF NOT EXISTS has_started BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS opening_send_status TEXT",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS opening_send_retry_count INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS opening_send_invocation_id UUID",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS opening_send_reconcile_id UUID",
    "ALTER TABLE bs_wecom_proxy_task_sessions ADD COLUMN IF NOT EXISTS opening_send_error TEXT",
    """CREATE INDEX IF NOT EXISTS idx_bs_wecom_proxy_opening_pending
          ON bs_wecom_proxy_task_sessions (tenant_id, task_id)
          WHERE opening_send_status IN ('pending','sending','unknown')""",
    """UPDATE bs_wecom_proxy_tasks t SET has_started=TRUE
         WHERE NOT t.has_started AND EXISTS (
           SELECT 1 FROM bs_wecom_proxy_task_sessions s
            WHERE s.tenant_id=t.tenant_id AND s.user_id=t.user_id AND s.task_id=t.id
              AND s.web_session_id IS NOT NULL
         )""",
)

SCHEDULED_SENDS_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_scheduled_sends (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    plan_order INTEGER NOT NULL,
    plan_name TEXT NOT NULL,
    due_at TIMESTAMPTZ NOT NULL,
    deadline_at TIMESTAMPTZ NOT NULL,
    target_order INTEGER NOT NULL,
    device_id UUID NOT NULL,
    account TEXT NOT NULL,
    session TEXT NOT NULL,
    session_name TEXT,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    invocation_id UUID,
    reconcile_invocation_id UUID,
    started_at TIMESTAMPTZ,
    released_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    unit_price NUMERIC(12,2),
    billed_at TIMESTAMPTZ,
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant_id, task_id, due_at, session)
)
"""

SCHEDULED_SENDS_QUEUE_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_scheduled_sends_queue
    ON bs_wecom_scheduled_sends (tenant_id, device_id, account, due_at, plan_order, target_order)
    WHERE status IN ('queued', 'dispatched', 'running', 'unknown')
"""

SCHEDULED_SENDS_HISTORY_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_bs_wecom_scheduled_sends_history
    ON bs_wecom_scheduled_sends (tenant_id, user_id, due_at DESC, plan_order, target_order)
"""

SCHEDULED_SEND_SETTINGS_DDL = """
CREATE TABLE IF NOT EXISTS wecom_scheduled_send_settings (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    unit_price NUMERIC(12,2) CHECK (unit_price >= 0)
)
"""

# 企微账号掉线推送配置（P77，wecom-conversation 设计 §9.3）：主键即
# 「租户＋固定设备＋企微账号」。user_id 是配置人（站内信接收人）；
# notification_rule_id 为空表示不推送；alerted_at/alerted_reason 是
# 「本次掉线已推送」的标记，账号恢复健康时清除。
ACCOUNT_ALERTS_DDL = """
CREATE TABLE IF NOT EXISTS bs_wecom_account_alerts (
    tenant_id TEXT NOT NULL,
    device_id UUID NOT NULL,
    wecom_account_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    notification_rule_id TEXT,
    alerted_at TIMESTAMPTZ,
    alerted_reason TEXT,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (tenant_id, device_id, wecom_account_id)
)
"""

_DDL_ITEMS = (
    CONVERSATIONS_DDL,
    CONVERSATIONS_OWNER_INDEX_DDL,
    CONVERSATIONS_PLAN_INDEX_DDL,
    MESSAGES_DDL,
    MESSAGES_TIMELINE_INDEX_DDL,
    DAILY_SUMMARIES_DDL,
    DAILY_SUMMARIES_RANGE_INDEX_DDL,
    PROXY_TASKS_DDL,
    PROXY_TASKS_OWNER_INDEX_DDL,
    PROXY_TASKS_ACCOUNT_INDEX_DDL,
    PROXY_TASK_SESSIONS_DDL,
    PROXY_TASK_SESSIONS_TASK_INDEX_DDL,
    PROXY_BATCHES_DDL,
    PROXY_BATCHES_QUEUE_INDEX_DDL,
    PROXY_BATCHES_TASK_INDEX_DDL,
    PROXY_BATCHES_UNDECIDED_UNIQUE_DDL,
    SCHEDULED_SENDS_DDL,
    SCHEDULED_SENDS_QUEUE_INDEX_DDL,
    SCHEDULED_SENDS_HISTORY_INDEX_DDL,
    SCHEDULED_SEND_SETTINGS_DDL,
    ACCOUNT_ALERTS_DDL,
)


def init_tables(conn) -> None:  # noqa: ANN001 - psycopg RealDictConnection
    """幂等建表（可重复执行；兼容全新初始化与既有库增量两条路径）。"""
    cursor = conn.cursor()
    for ddl in _DDL_ITEMS:
        cursor.execute(ddl)
    for statement in _ALTER_STATEMENTS:
        cursor.execute(statement)
    conn.commit()


def ensure_tables() -> None:
    """自开连接兜底建表（Skill 加载 / 启动初始化 / 测试用）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        init_tables(conn)
