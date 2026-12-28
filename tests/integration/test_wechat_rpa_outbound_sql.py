"""wechat_rpa 隔离库 SQL 用例（经 docker-compose.test-db.yml / --isolated-db 入口运行）。

覆盖（plan M2/M3 验收）：
1. wechat_rpa_outbound 建表（含媒体三列）+ 入队/轮询过滤（存量草稿行不可见）+ ACK 更新；
2. channel_message_dedup 幂等键 ON CONFLICT：重复批次不产生重复落库、duplicates 计数正确；
3. 幂等重放（整批重发）不产生重复行；
4. 媒体支持：media_type/media_path/media_b64 列读写（enqueue_outbound 真实 INSERT +
   轮询同源 SELECT）、channel_messages.message_type 落 image/voice。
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
    """创建本轮所需最小表结构（隔离库自清理；列结构与 init-postgres.sql 同源）。"""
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
                media_type TEXT NOT NULL DEFAULT 'text',
                media_path TEXT,
                media_b64 TEXT,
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


class TestLegacyDraftInvisible:
    """人工草稿闸门已按产品裁决移除（2026-12-24）；轮询 SQL 保留 draft 过滤作为
    存量防线——历史草稿行（含备份恢复场景）永不被连接器取走，正常回复不受影响。
    """

    def test_legacy_draft_still_invisible(self, wrc_tables):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _enqueue(cur, 1, "历史草稿", draft=True)
            _enqueue(cur, 2, "正常回复")
            conn.commit()
            # 轮询口径（与 src/saas/api/wechat_rpa.py outbound_poll 同源）：
            # 带遗留 draft 标记的行不可见，正常回复可见
            cur.execute(
                "SELECT outbound_id FROM wechat_rpa_outbound"
                " WHERE bind_id = %s AND status = 'pending'"
                "   AND (metadata IS NULL OR metadata::jsonb->>'draft' IS NULL)"
                " ORDER BY id", (BIND,))
            visible = [r["outbound_id"] for r in cur.fetchall()]
        assert visible == [2]


class TestMediaOutbound:
    """媒体支持（M3）：enqueue_outbound 真实 INSERT 媒体三列 + 轮询同源 SELECT。"""

    def test_enqueue_media_row_and_poll_semantics(self, wrc_tables):
        from src.channels.wechat_rpa.pipeline import enqueue_outbound as enqueue

        # 文本条目：缺省 media_type=text，媒体列为空
        text_id = enqueue(BIND, TENANT, "group:1@chatroom", "group",
                          "@陆伟 已回复", "c1")
        assert text_id
        # 图片条目：media_b64 下发、media_path 仅审计
        img_id = enqueue(BIND, TENANT, "group:1@chatroom", "group",
                         "", "c1", media_type="image",
                         media_path="storage/tenants/t1/conversation/x.png",
                         media_b64="aW1nX2RhdGE=")
        assert img_id
        with get_db_connection() as conn:
            cur = conn.cursor()
            # 轮询 SELECT 与 src/saas/api/wechat_rpa.py outbound_poll 同源
            cur.execute(
                "SELECT id, outbound_id, text, media_type, media_path, media_b64"
                " FROM wechat_rpa_outbound"
                " WHERE bind_id = %s AND status = 'pending' AND id > %s"
                "   AND (metadata IS NULL OR metadata::jsonb->>'draft' IS NULL)"
                " ORDER BY id", (BIND, 0))
            rows = cur.fetchall()
        assert len(rows) == 2
        first, second = rows
        assert first["media_type"] == "text"
        assert first["media_b64"] is None
        assert second["media_type"] == "image"
        assert second["text"] == ""
        assert second["media_b64"] == "aW1nX2RhdGE="
        assert second["media_path"] == "storage/tenants/t1/conversation/x.png"
        # 文本先行（入队顺序即发送顺序）
        assert first["id"] < second["id"]

    def test_message_type_media_columns(self, wrc_tables):
        """channel_messages.message_type 落 image/voice（M2 落库口径）。"""
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO channel_messages"
                " (message_id, session_id, tenant_id, role, content, message_type,"
                "  metadata) VALUES ('msg_img1', 's1', %s, 'user', '[图片]', 'image',"
                "  %s), ('msg_voice1', 's1', %s, 'user', '[语音]', 'voice',"
                "  %s), ('msg_t1', 's1', %s, 'user', '你好', 'text', %s)",
                (TENANT, json.dumps({"media": {"media_type": "image",
                                               "file_id": "file_x"}}),
                 TENANT, json.dumps({"media": {"media_type": "voice"}}),
                 TENANT, json.dumps({})))
            conn.commit()
            cur.execute(
                "SELECT message_type, metadata FROM channel_messages"
                " WHERE session_id='s1' ORDER BY message_id")
            rows = cur.fetchall()
        by_type = {r["message_type"] for r in rows}
        assert by_type == {"image", "voice", "text"}
        img_meta = next(r["metadata"] for r in rows if r["message_type"] == "image")
        assert img_meta["media"]["file_id"] == "file_x"
