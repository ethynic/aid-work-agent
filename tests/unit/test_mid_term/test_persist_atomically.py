"""_persist_atomically 原子事务测试"""

import pytest

from src.memory.mid_term import ContextCompressionService


@pytest.fixture
def service(mid_term_settings):
    return ContextCompressionService(settings_cfg=mid_term_settings)


def test_persist_success_all_three_steps(service, fake_db_connection):
    """成功路径：三步 SQL 都执行，事务 commit，返回 summary_id。

    P1-3 后：summary_version 由 INSERT...SELECT COALESCE(MAX,0)+1 单 SQL 计算，
    原 SELECT MAX 已合并到 INSERT，SQL 总数减少 1。
    """
    mock_conn, mock_cursor = fake_db_connection

    # fetchall（旧 active summary）返回空（无前驱）
    mock_cursor.fetchall.return_value = []
    mock_cursor.rowcount = 5

    summary_id = service._persist_atomically(
        session_id="session_test1",
        source_type="chat",
        tenant_id="tenant_a",
        user_id="user_a",
        subagent_id=None,
        summary_text="some summary",
        compressed_message_ids=[1, 2, 3, 4, 5],
        original_token_count=1000,
        compressed_token_count=200,
        fallback_used=False,
        llm_tokens_used=50,
    )
    assert summary_id.startswith("csum_")
    # commit 被调用
    assert mock_conn.commit.called
    assert not mock_conn.rollback.called
    # 执行了多步 SQL：active 查询 + INSERT + UPDATE compacted
    assert mock_cursor.execute.call_count >= 3


def test_persist_failure_triggers_rollback(service, fake_db_connection):
    """失败路径：INSERT 失败，事务回滚，前面步骤不生效。

    2026-12-21 顺序修复后：SQL 顺序为 active 查询(1) + 降级旧 active(2)
    + INSERT(3) + UPDATE compacted(4)。让 INSERT（第 3 次）抛异常。
    """
    mock_conn, mock_cursor = fake_db_connection

    execute_call_count = [0]

    def fake_execute(sql, args=None):
        execute_call_count[0] += 1
        # 第 1 次：active 查询 fetchall
        # 第 2 次：降级旧 active（本次 fetchall 为空，无操作）
        # 第 3 次：INSERT 新 summary → 抛异常
        if execute_call_count[0] == 3:
            raise RuntimeError("disk full on INSERT")

    mock_cursor.execute.side_effect = fake_execute
    mock_cursor.fetchall.return_value = []

    with pytest.raises(RuntimeError, match="disk full"):
        service._persist_atomically(
            session_id="session_test2",
            source_type="chat",
            tenant_id=None,
            user_id=None,
            subagent_id=None,
            summary_text="x",
            compressed_message_ids=[1, 2],
            original_token_count=100,
            compressed_token_count=20,
        )

    # 回滚被调用
    assert mock_conn.rollback.called
    # commit 不应被调用
    assert not mock_conn.commit.called


def test_persist_supersedes_old_active(service, fake_db_connection):
    """旧 active summary 被置 superseded"""
    mock_conn, mock_cursor = fake_db_connection

    # 模拟有一条旧的 active summary
    mock_cursor.fetchall.return_value = [{"summary_id": "csum_old123"}]
    mock_cursor.rowcount = 3

    summary_id = service._persist_atomically(
        session_id="session_test3",
        source_type="wecom_kf",
        tenant_id="tenant_b",
        user_id="user_b",
        subagent_id="sub_x",
        summary_text="new summary",
        compressed_message_ids=[10, 11, 12],
        original_token_count=500,
        compressed_token_count=100,
    )
    assert summary_id.startswith("csum_")
    assert mock_conn.commit.called

    # 验证执行过的 SQL 包含 superseded 状态更新
    all_sql = " ".join(str(call.args[0]) for call in mock_cursor.execute.call_args_list)
    assert "superseded" in all_sql.lower()


def _sql_seq(mock_cursor):
    """返回按序排列的 (序号, SQL 小写) 列表"""
    return [
        (i, str(call.args[0]).lower())
        for i, call in enumerate(mock_cursor.execute.call_args_list)
    ]


def test_persist_demotes_old_active_before_insert(service, fake_db_connection):
    """2026-12-21 顺序修复回归：已有 active summary 时，降级 UPDATE 必须先于
    INSERT 执行。

    背景：idx_ccs_session_active 是 (session_id, source_type)
    WHERE status='active' 部分唯一索引，旧 active 未降级就 INSERT 第二条
    active 必然违反约束 → 该会话第二次及以后的压缩 100% 落库失败
    （agent.aidingyi.cn wecom_proxy_204eb 会话 2026-12-21 事故：compacted
    写不进去 → 200 条滑动窗口每轮前移 → 跨轮前缀缓存永久失效）。
    """
    mock_conn, mock_cursor = fake_db_connection

    # 模拟已存在一条旧 active summary
    mock_cursor.fetchall.return_value = [{"summary_id": "csum_old123"}]
    mock_cursor.rowcount = 3

    service._persist_atomically(
        session_id="session_order",
        source_type="chat",
        tenant_id="tenant_a",
        user_id="user_a",
        subagent_id=None,
        summary_text="new summary",
        compressed_message_ids=[1, 2, 3],
        original_token_count=500,
        compressed_token_count=100,
    )
    assert mock_conn.commit.called
    assert not mock_conn.rollback.called

    seq = _sql_seq(mock_cursor)
    # 找到降级 UPDATE（含 superseded）与 INSERT（INSERT INTO chat_context_summaries）的位置
    demote_idx = next(i for i, sql in seq if "superseded" in sql and "insert" not in sql)
    insert_idx = next(i for i, sql in seq if "insert into chat_context_summaries" in sql)
    assert demote_idx < insert_idx, (
        f"降级 UPDATE（第 {demote_idx} 步）必须先于 INSERT（第 {insert_idx} 步），"
        "否则违反 idx_ccs_session_active 部分唯一索引"
    )


def test_persist_old_active_demote_targets_only_active_rows(service, fake_db_connection):
    """降级 UPDATE 必须带 status='active' 条件（并发下幂等，重复降级为空操作）"""
    mock_conn, mock_cursor = fake_db_connection

    mock_cursor.fetchall.return_value = [{"summary_id": "csum_old123"}]
    mock_cursor.rowcount = 3

    service._persist_atomically(
        session_id="session_demote_where",
        source_type="chat",
        tenant_id="tenant_a",
        user_id="user_a",
        subagent_id=None,
        summary_text="new summary",
        compressed_message_ids=[1, 2],
        original_token_count=100,
        compressed_token_count=20,
    )

    demote_sqls = [
        sql for _, sql in _sql_seq(mock_cursor)
        if "superseded" in sql and "insert" not in sql
    ]
    assert demote_sqls, "应存在降级 UPDATE"
    for sql in demote_sqls:
        assert "status = 'active'" in sql, "降级 UPDATE 必须限定 status='active'"
