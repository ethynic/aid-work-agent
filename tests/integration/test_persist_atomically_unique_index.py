"""_persist_atomically 与 idx_ccs_session_active 部分唯一索引的真实 PG 集成测试。

背景（2026-12-21 生产事故）：旧 active 降级原本排在 INSERT 之后，插入第二条
active 必然违反 (session_id, source_type) WHERE status='active' 部分唯一索引，
导致该会话第二次及以后的压缩 100% 落库失败 → compacted 写不进去 → 200 条
滑动窗口每轮前移 → DeepSeek 跨轮前缀缓存永久失效。本文件用真实 PostgreSQL
（隔离库）验证「先降级后插入」的顺序修复在真实索引约束下成立。

需要一次性测试库：bash scripts/dev_test.sh --isolated-db <本文件> 或
docker compose -f docker-compose.test-db.yml run --rm sql <本文件>
"""
import uuid

import pytest

from src.memory.mid_term import ContextCompressionService


def _service():
    return ContextCompressionService()


@pytest.fixture
def session_id():
    from src.db.database import get_db_connection
    session = f"persist_order_test_{uuid.uuid4().hex}"
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT current_database() AS name")
        assert cursor.fetchone()["name"].startswith("aid_test_"), "Disposable test DB required"
        cursor.execute("INSERT INTO chat_sessions (session_id, tenant_id, user_id) VALUES (%s,%s,%s)",
                       (session, f"tenant_{uuid.uuid4().hex}", f"user_{uuid.uuid4().hex}"))
        conn.commit()
    yield session
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM chat_context_summaries WHERE session_id = %s", (session,))
        cursor.execute("DELETE FROM chat_sessions WHERE session_id = %s", (session,))
        conn.commit()


def _insert_active_summary(session_id, text="old summary"):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO chat_context_summaries (
                   summary_id, session_id, source_type, summary_text, summary_version,
                   compressed_message_ids, compressed_message_count,
                   original_token_count, compressed_token_count, compression_ratio,
                   status
               ) VALUES (%s, %s, 'chat', %s, 1, '{}', 0, 1000, 200, 0.2, 'active')""",
            (f"csum_{uuid.uuid4().hex[:12]}", session_id, text),
        )
        conn.commit()


def _summary_rows(session_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT summary_version, status, summary_text
               FROM chat_context_summaries WHERE session_id = %s
               ORDER BY summary_version ASC""",
            (session_id,),
        )
        return [dict(r) for r in cursor.fetchall()]


def test_first_compression_persists_active_summary(session_id):
    """首次压缩（无旧 active）落库成功，version=1"""
    service = _service()
    new_id = service._persist_atomically(
        session_id=session_id, source_type="chat",
        tenant_id=None, user_id=None, subagent_id=None,
        summary_text="first summary",
        compressed_message_ids=[],  # 空 → 跳过 chat_messages 更新，本测试聚焦摘要表
        original_token_count=1000, compressed_token_count=200,
    )
    assert new_id.startswith("csum_")
    rows = _summary_rows(session_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "active"
    assert rows[0]["summary_version"] == 1


def test_second_compression_demotes_old_active_and_persists(session_id):
    """回归核心：已有 active summary 时第二次压缩必须成功（先降级后插入）。

    修复前此场景必抛 duplicate key idx_ccs_session_active，整事务回滚，
    compacted 永远写不进去（2026-12-21 agent.aidingyi.cn 事故根因）。
    """
    _insert_active_summary(session_id, "old summary")
    service = _service()

    new_id = service._persist_atomically(
        session_id=session_id, source_type="chat",
        tenant_id=None, user_id=None, subagent_id=None,
        summary_text="second summary",
        compressed_message_ids=[],
        original_token_count=2000, compressed_token_count=300,
    )
    assert new_id.startswith("csum_")

    rows = _summary_rows(session_id)
    assert len(rows) == 2
    old, new = rows[0], rows[1]
    assert old["status"] == "superseded" and old["summary_text"] == "old summary"
    assert new["status"] == "active" and new["summary_text"] == "second summary"
    assert new["summary_version"] == 2

    # 全表仍至多一条 active（唯一约束语义保持）
    active = [r for r in rows if r["status"] == "active"]
    assert len(active) == 1


def test_third_compression_keeps_single_active_chain(session_id):
    """连续三次压缩形成 version 1→2→3 链，每轮旧 active 正确降级"""
    service = _service()
    for round_no in range(1, 4):
        service._persist_atomically(
            session_id=session_id, source_type="chat",
            tenant_id=None, user_id=None, subagent_id=None,
            summary_text=f"summary v{round_no}",
            compressed_message_ids=[],
            original_token_count=1000 * round_no,
            compressed_token_count=200,
        )
    rows = _summary_rows(session_id)
    assert [r["summary_version"] for r in rows] == [1, 2, 3]
    assert [r["status"] for r in rows] == ["superseded", "superseded", "active"]
    assert rows[-1]["summary_text"] == "summary v3"
