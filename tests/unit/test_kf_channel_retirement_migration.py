"""退役只移除 gate；真实更新器使用假 SQL 连接验证历史保留和增量执行。"""

from pathlib import Path
from unittest.mock import patch

import pytest

from src.db.database import _apply_db_updates, _load_db_update_blocks, _split_sql_statements
from tests.unit.test_database_db_updates import FakeConn, FakeCursor


ROOT = Path(__file__).resolve().parents[2]
UPDATE_FILE = ROOT / 'deploy' / 'db_update.yaml'
RETIREMENT_TIME = '2026-10-08 15:21:10'
RETIREMENT_SQL = 'ALTER TABLE IF EXISTS agent_runner_session_claims DROP COLUMN IF EXISTS gate;'


class WatermarkCursor(FakeCursor):
    """持久化时间戳端口，第二次调用必须读取第一次执行后实际写入的值。"""

    def execute(self, sql, *args):
        super().execute(sql, *args)
        if 'INSERT INTO _db_update_applied (id, file_hash, last_datetime)' in sql:
            self._last_datetime = args[0][0]


@pytest.fixture
def blocks():
    return _load_db_update_blocks(UPDATE_FILE)


def run_updates(cursor):
    with patch('time.sleep'):
        _apply_db_updates(FakeConn(cursor), update_file=UPDATE_FILE)


def statements(blocks):
    return [sql for block in blocks for sql in _split_sql_statements(block['statements'])]


def data_calls(cursor, expected):
    allowed = set(expected)
    return [sql for sql, args in cursor.calls if sql in allowed]


def _retirement_index(blocks):
    """退役块按 datetime 定位（2026-11 后 db_update.yaml 又追加了多个合法
    增量块，退役块不再保证是最后一个块——原「必须是末块」的钉位断言已过时）。"""
    times = [block['datetime'] for block in blocks]
    assert times.count(RETIREMENT_TIME) == 1, 'retirement block must exist exactly once'
    return times.index(RETIREMENT_TIME)


def test_retirement_is_one_later_block_that_preserves_old_native_schema_and_data(blocks):
    index = _retirement_index(blocks)
    assert index > 0
    assert statements(blocks[index:index + 1]) == [RETIREMENT_SQL]
    historical = '\n'.join(block['statements'] for block in blocks[:index])
    for table in ('wecom_kf_inbox', 'wecom_kf_deliveries', 'wecom_kf_wire_operations', 'agent_runner_inputs'):
        assert table in historical, 'Retirement must not erase already shipped migration history'
    assert 'DROP TABLE' not in blocks[index]['statements'].upper()
    assert 'CASCADE' not in blocks[index]['statements'].upper()


def test_existing_database_executes_retirement_and_subsequent_blocks_then_no_ddl(blocks):
    """水位停在退役块之前：执行退役块及其后的全部合法增量块；二次启动零 DDL。"""
    index = _retirement_index(blocks)
    cursor = WatermarkCursor(last_datetime=blocks[index - 1]['datetime'])
    expected = statements(blocks)
    run_updates(cursor)
    assert data_calls(cursor, expected) == statements(blocks[index:])
    assert data_calls(cursor, expected)[0] == RETIREMENT_SQL
    assert cursor._last_datetime == blocks[-1]['datetime']
    cursor.calls.clear()
    run_updates(cursor)
    assert data_calls(cursor, expected) == []
    assert not any('INSERT INTO _db_update_applied' in sql for sql, args in cursor.calls)


def test_empty_watermark_runs_every_historical_statement(blocks):
    cursor = WatermarkCursor()
    expected = statements(blocks)
    run_updates(cursor)
    assert data_calls(cursor, expected) == expected
    assert RETIREMENT_SQL in expected and expected.count(RETIREMENT_SQL) == 1
    assert cursor._last_datetime == blocks[-1]['datetime']


def test_fresh_schema_keeps_old_tables_but_finishes_with_same_gate_retirement():
    text = (ROOT / 'deploy' / 'init-postgres.sql').read_text(encoding='utf-8')
    ddl = _split_sql_statements(text)
    # 全量累积的 init 文件中退役 DROP 之后还会追加其他 DDL（位置无关断言）
    assert ddl.count(RETIREMENT_SQL) == 1
    assert any('CREATE TABLE' in sql and 'wecom_kf_deliveries' in sql for sql in ddl)
    assert any('CREATE TABLE' in sql and 'wecom_kf_inbox' in sql for sql in ddl)
    # 退役语义完整：建表含 gate 列、退役 DROP 在建表之后（fresh schema 终态无 gate）
    create_idx = next(i for i, sql in enumerate(ddl)
                      if 'agent_runner_session_claims' in sql and 'gate' in sql)
    drop_idx = ddl.index(RETIREMENT_SQL)
    assert create_idx < drop_idx


def test_failed_gate_retirement_does_not_advance_watermark_or_drop_native_tables(blocks):
    index = _retirement_index(blocks)
    cursor = WatermarkCursor(last_datetime=blocks[index - 1]['datetime'],
        fail_sql_substr=RETIREMENT_SQL, fail_times=99, error='lock_timeout')
    run_updates(cursor)
    assert cursor._last_datetime == blocks[index - 1]['datetime']
    # 失败语句按 lock_retry_times 重试 4 次；后续块继续执行（收集失败不中断，
    # 本次不推进水位，下次启动重跑全部待执行块——2026-12 同步现行语义）
    assert data_calls(cursor, statements(blocks)) == \
        [RETIREMENT_SQL] * 4 + statements(blocks[index + 1:])
    assert not any('INSERT INTO _db_update_applied' in sql for sql, args in cursor.calls)
    # 退役块自身不得 DROP TABLE/CASCADE（后续合法增量块不受此约束）
    assert 'DROP TABLE' not in blocks[index]['statements'].upper()
    assert 'CASCADE' not in blocks[index]['statements'].upper()


def test_other_worker_completed_retirement_is_rechecked_under_migration_lock(blocks):
    class ConcurrentCursor(WatermarkCursor):
        watermark_reads = 0

        def fetchone(self):
            if 'SELECT last_datetime FROM _db_update_applied' in (self._last_sql or ''):
                self.watermark_reads += 1
                if self.watermark_reads == 2:
                    self._last_datetime = blocks[-1]['datetime']
            return super().fetchone()

    index = _retirement_index(blocks)
    cursor = ConcurrentCursor(last_datetime=blocks[index - 1]['datetime'])
    run_updates(cursor)
    assert cursor.watermark_reads == 2
    assert data_calls(cursor, statements(blocks)) == []
    assert any('pg_advisory_unlock' in sql for sql, args in cursor.calls)
