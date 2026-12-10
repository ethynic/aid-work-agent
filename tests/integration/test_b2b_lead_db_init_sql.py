"""b2b-lead-research init_tables 真实 SQL 集成测试（隔离测试库）。

P3-4 deadlock 修复回归：快路径只读检查（零 DDL）与完整 DDL 路径在真实
PostgreSQL 上的行为，含「缺一项回落全量 DDL」的升级路径。
"""

import sys
from pathlib import Path

import pytest
from psycopg2.extras import NamedTupleCursor

pytestmark = pytest.mark.integration

SKILL_SCRIPTS = (Path(__file__).resolve().parents[2]
                 / "src" / "skills" / "b2b-lead-research-1.0.0" / "scripts")
sys.path.insert(0, str(SKILL_SCRIPTS))

import lead_db  # noqa: E402

TABLES = [
    "bs_ai_lead_gen_campaigns", "bs_ai_lead_gen_leads",
    "bs_ai_lead_gen_contacts", "bs_ai_lead_gen_emails",
    "bs_ai_lead_gen_replies", "bs_ai_lead_gen_opens",
    "bs_ai_lead_gen_contact_channels", "bs_ai_lead_gen_messages",
]
INDEXES = [
    "idx_bs_ailg_campaigns_tenant", "idx_bs_ailg_leads_campaign",
    "idx_bs_ailg_contacts_campaign", "idx_bs_ailg_emails_campaign",
    "idx_bs_ailg_replies_campaign", "ux_bs_ailg_replies_tenant_message",
    "idx_bs_ailg_opens_track", "idx_bs_ailg_opens_tenant",
    "idx_bs_ailg_channels_campaign", "idx_bs_ailg_channels_contact",
    "idx_bs_ailg_messages_campaign", "idx_bs_ailg_messages_contact",
]


def _existing(cur, rel):
    cur.execute("SELECT to_regclass(%s)", (f"public.{rel}",))
    return cur.fetchone()[0] is not None


class RecordingConn:
    """代理真实连接并记录 execute 的 SQL（验证快路径零 DDL）。

    get_db_connection() 返回的是 context manager，进入时才产出真实连接，
    因此这里持有工厂函数、在 __enter__ 时展开。
    """

    def __init__(self, factory, sink):
        self._factory = factory
        self._real_cm = None
        self._real = None
        self.sqls = sink

    def cursor(self, *args, **kwargs):
        return _RecordingCursor(self._real.cursor(*args, **kwargs), self.sqls)

    def commit(self):
        self._real.commit()

    def rollback(self):
        self._real.rollback()

    def __enter__(self):
        self._real_cm = self._factory()
        self._real = self._real_cm.__enter__()
        return self

    def __exit__(self, *args):
        return self._real_cm.__exit__(*args)


class _RecordingCursor:
    def __init__(self, real, sink):
        self._real = real
        self._sink = sink

    def execute(self, sql, params=None):
        self._sink.append(" ".join(sql.split()))
        return self._real.execute(sql, params)

    def fetchone(self):
        return self._real.fetchone()

    def fetchall(self):
        return self._real.fetchall()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self._real.__exit__(*args)


def test_init_tables_full_ddl_then_fast_path(monkeypatch):
    from src.db.database import get_db_connection

    # 第一次：全新库走完整 DDL
    lead_db.init_tables()
    with lead_db.get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        for rel in TABLES + INDEXES:
            assert _existing(cur, rel), f"缺关系: {rel}"
        cur.execute(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'bs_ai_lead_gen_emails' "
            "AND column_name = ANY(%s)",
            (["opens_at", "open_count", "hook_id"],))
        assert cur.fetchone()[0] == 3
        cur.execute(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'bs_ai_lead_gen_leads' "
            "AND column_name = ANY(%s)",
            (["summary", "profile_md"],))
        assert cur.fetchone()[0] == 2

    # 第二次：全部就绪走快路径，零 DDL（就绪性检查是纯 catalog 只读）
    executed = []
    monkeypatch.setattr(lead_db, "get_conn",
                        lambda: RecordingConn(get_db_connection, executed))
    lead_db.init_tables()
    ddl = [s for s in executed
           if s.startswith(("CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE", "ALTER TABLE"))]
    assert ddl == []

    # 缺一项（模拟升级丢索引）：回落完整幂等 DDL 并补齐
    monkeypatch.setattr(lead_db, "get_conn", get_db_connection)
    with lead_db.get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        cur.execute("DROP INDEX IF EXISTS idx_bs_ailg_messages_contact")
        conn.commit()
    lead_db.init_tables()
    with lead_db.get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        assert _existing(cur, "idx_bs_ailg_messages_contact")
