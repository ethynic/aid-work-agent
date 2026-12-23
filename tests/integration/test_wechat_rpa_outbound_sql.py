"""wechat_rpa 隔离库 SQL 用例（经 docker-compose.test-db.yml / --isolated-db 入口运行）。

覆盖（plan M2 验收）：
1. wechat_rpa_outbound 建表 + 入队/轮询过滤（draft 不可见）+ ACK 更新；
2. channel_message_dedup 幂等键 ON CONFLICT：重复批次不产生重复落库、duplicates 计数正确；
3. 幂等重放（整批重发）不产生重复行。
"""

import json
import time

import pytest

from src.db.database import get_db_connection

pytestmark = pytest.mark.integration

BIND = "bind_sqltest"
TENANT = "tenant_wrc_sqltest"


@pytest.fixture
def wrc_tables():
    """创建本轮所需最小表结构（隔离库自清理）。"""
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("DROP TABLE IF EXISTS wechat_rpa_outbound")
        cur.execute("DROP TABLE IF EXISTS channel_message_dedup")
        cur.execute("DROP TABLE IF EXISTS channel_messages")
        cur.execute("DROP TABLE IF EXISTS channel_sessions")
        cur.execute("""
            CREATE TABLE wechat_rpa_outbound (
                id SERIAL PRIMARY KEY,
                outbound_id BIGINT,
                bind_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                target_id TEXT NOT NULL,
                chat_type TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'reply',
                reply_to_client_msg_id TEXT,
                text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                verified INTEGER DEFAULT 0,
                error TEXT,
                expire_at TIMESTAMP,
                metadata JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                sent_at TIMESTAMP,
                acked_at TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX idx_wrc_out_test ON wechat_rpa_outbound(bind_id, status, id)")
        cur.execute("""
            CREATE TABLE channel_message_dedup (
                message_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (message_id)
            )
        """)
        cur.execute("""
            CREATE TABLE channel_messages (
                message_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                tenant_id TEXT,
                role TEXT,
                content TEXT,
                message_type TEXT,
                metadata JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE channel_sessions (
                session_id TEXT PRIMARY KEY,
                tenant_id TEXT,
                channel_type TEXT,
                channel_user_id TEXT,
                subagent_id TEXT,
                channel_chat_id TEXT,
                metadata JSONB,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_message_at TIMESTAMP
            )
        """)
        conn.commit()
    yield
    with get_db_connection() as conn:
        conn.cursor().execute("DROP TABLE IF EXISTS wechat_rpa_outbound")
        conn.cursor().execute("DROP TABLE IF EXISTS channel_message_dedup")
        conn.cursor().execute("DROP TABLE IF EXISTS channel_messages")
        conn.cursor().execute("DROP TABLE IF EXISTS channel_sessions")
        conn.commit()


def _one(cur):
    """隔离库游标返回 dict 行；取第一列值。"""
    row = cur.fetchone()
    return list(row.values())[0] if row is not None else None


def _enqueue(cur, oid, text, draft=False):
    cur.execute(
        "INSERT INTO wechat_rpa_outbound"
        " (bind_id, tenant_id, target_id, chat_type, kind, reply_to_client_msg_id,"
        "  text, status, expire_at, metadata)"
        " VALUES (%s,%s,%s,%s,'reply',%s,%s,'pending',NOW() + interval '10 minutes',%s)"
        " RETURNING id",
        (BIND, TENANT, "group:1@chatroom", "group", "1@chatroom_107", text,
         json.dumps({"draft": True, "draft_reason": "sensitive"}) if draft else None))
    rid = _one(cur)
    cur.execute("UPDATE wechat_rpa_outbound SET outbound_id = %s WHERE id = %s", (oid, rid))
    return rid


class TestOutboundTable:
    def test_enqueue_poll_draft_filter(self, wrc_tables):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _enqueue(cur, 1, "普通回复")
            _enqueue(cur, 2, "草稿回复", draft=True)
            conn.commit()
            cur.execute(
                "SELECT outbound_id, text FROM wechat_rpa_outbound"
                " WHERE bind_id=%s AND status='pending'"
                "   AND (metadata IS NULL OR metadata::jsonb->>'draft' IS NULL)"
                " ORDER BY id", (BIND,))
            rows = cur.fetchall()
        assert [r["outbound_id"] for r in rows] == [1]
        assert rows[0]["text"] == "普通回复"

    def test_ack_updates(self, wrc_tables):
        with get_db_connection() as conn:
            cur = conn.cursor()
            rid = _enqueue(cur, 10, "@陆伟 已回复")
            cur.execute(
                "UPDATE wechat_rpa_outbound SET status='sent', verified=1, sent_at=NOW(),"
                " acked_at=NOW() WHERE outbound_id=%s AND bind_id=%s AND status='pending'",
                (10, BIND))
            conn.commit()
            cur.execute("SELECT status, verified FROM wechat_rpa_outbound WHERE id=%s", (rid,))
            row = cur.fetchone()
            assert (row["status"], row["verified"]) == ("sent", 1)
            # 重复 ACK 不再变更（status 条件保护）
            cur.execute(
                "UPDATE wechat_rpa_outbound SET status='failed' WHERE outbound_id=%s"
                " AND bind_id=%s AND status='pending'", (10, BIND))
            assert cur.rowcount == 0


def _persist_message(cur, client_msg_id, session_id):
    """模拟入站同步落库单条（dedup ON CONFLICT + channel_messages）。"""
    cur.execute(
        "INSERT INTO channel_message_dedup (message_id, created_at)"
        " VALUES (%s, %s) ON CONFLICT (message_id) DO NOTHING",
        (client_msg_id, time.time()))
    if cur.rowcount == 0:
        return False
    cur.execute(
        "INSERT INTO channel_messages (message_id, session_id, tenant_id, role, content,"
        " message_type, metadata) VALUES (%s, %s, %s, 'user', %s, 'text', %s)"
        " ON CONFLICT (message_id) DO NOTHING",
        ("msg_%s" % client_msg_id, session_id, TENANT, "hello",
         json.dumps({"client_msg_id": client_msg_id})))
    return True


class TestDedup:
    def test_replay_no_duplicate(self, wrc_tables):
        """整批重发（连接器失败重试语义）：幂等键去重，不产生重复落库。"""
        ids = ["1@chatroom_%d" % i for i in range(3)]
        with get_db_connection() as conn:
            cur = conn.cursor()
            first = [_persist_message(cur, cid, "s1") for cid in ids]
            conn.commit()
            # 重放同一批
            second = [_persist_message(cur, cid, "s1") for cid in ids]
            conn.commit()
            cur.execute("SELECT COUNT(*) FROM channel_messages WHERE session_id='s1'")
            msg_count = _one(cur)
            cur.execute("SELECT COUNT(*) FROM channel_message_dedup")
            dedup_count = _one(cur)
        assert first == [True, True, True]
        assert second == [False, False, False]
        assert msg_count == 3
        assert dedup_count == 3

    def test_partial_new_batch(self, wrc_tables):
        """重复批次中夹带新消息：旧消息去重、新消息正常落库（duplicates 计数依据）。"""
        with get_db_connection() as conn:
            cur = conn.cursor()
            r1 = _persist_message(cur, "1@chatroom_1", "s1")
            r2 = _persist_message(cur, "1@chatroom_1", "s1")
            r3 = _persist_message(cur, "1@chatroom_2", "s1")
            conn.commit()
        assert (r1, r2, r3) == (True, False, True)


class TestDraftLifecycle:
    """M5 草稿人工确认闭环（设计 §6.3 / §12「低置信草稿人工确认闭环」）：

    确认 = 清 draft 标记回 pending（连接器轮询可见）；丢弃 = status=discarded。
    语句与 src/saas/api/wechat_rpa_admin.py 的 draft_confirm/draft_discard 同源。
    """

    def test_confirm_clears_draft_marker(self, wrc_tables):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _enqueue(cur, 1, "草稿A", draft=True)
            _enqueue(cur, 2, "正常回复")
            conn.commit()
            # 确认草稿 A：清除 draft/draft_reason 并打人工确认标记
            cur.execute(
                "UPDATE wechat_rpa_outbound"
                " SET metadata = jsonb_set(metadata - 'draft' - 'draft_reason',"
                "                         '{confirmed_by_manual}', 'true')"
                " WHERE outbound_id = 1 AND bind_id = %s AND status = 'pending'"
                "   AND metadata::jsonb->>'draft' IS NOT NULL", (BIND,))
            assert cur.rowcount == 1
            conn.commit()
            cur.execute(
                "SELECT metadata->>'confirmed_by_manual' AS confirmed, metadata->>'draft' AS draft_flag"
                " FROM wechat_rpa_outbound WHERE outbound_id = 1")
            row = cur.fetchone()
            assert row["confirmed"] == 'true' and row["draft_flag"] is None
            # 轮询口径：确认后可见，正常回复与确认草稿都取得到
            cur.execute(
                "SELECT outbound_id FROM wechat_rpa_outbound"
                " WHERE bind_id = %s AND status = 'pending'"
                "   AND (metadata IS NULL OR metadata::jsonb->>'draft' IS NULL)"
                " ORDER BY id", (BIND,))
            visible = [r["outbound_id"] for r in cur.fetchall()]
        assert visible == [1, 2]

    def test_discard_marks_discarded(self, wrc_tables):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _enqueue(cur, 3, "草稿B", draft=True)
            conn.commit()
            cur.execute(
                "UPDATE wechat_rpa_outbound SET status = 'discarded'"
                " WHERE outbound_id = 3 AND bind_id = %s AND status = 'pending'"
                "   AND metadata::jsonb->>'draft' IS NOT NULL", (BIND,))
            assert cur.rowcount == 1
            conn.commit()
            cur.execute("SELECT status FROM wechat_rpa_outbound WHERE outbound_id = 3")
            assert cur.fetchone()["status"] == 'discarded'
            # 轮询不可见、ACK 也不再命中（status 过滤 pending）
            cur.execute(
                "SELECT COUNT(*) FROM wechat_rpa_outbound"
                " WHERE bind_id = %s AND status = 'pending'", (BIND,))
            assert cur.fetchone()["count"] == 0

    def test_confirm_non_draft_noop(self, wrc_tables):
        """正常回复（无 draft 标记）不能被确认/丢弃入口误伤。"""
        with get_db_connection() as conn:
            cur = conn.cursor()
            _enqueue(cur, 4, "正常回复")
            conn.commit()
            cur.execute(
                "UPDATE wechat_rpa_outbound SET status = 'discarded'"
                " WHERE outbound_id = 4 AND bind_id = %s AND status = 'pending'"
                "   AND metadata::jsonb->>'draft' IS NOT NULL", (BIND,))
            assert cur.rowcount == 0
            cur.execute("SELECT status FROM wechat_rpa_outbound WHERE outbound_id = 4")
            assert cur.fetchone()["status"] == 'pending'
