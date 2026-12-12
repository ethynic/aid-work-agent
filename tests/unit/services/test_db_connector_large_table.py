"""db_connector 大表取数单测（设计 §5.1 路由与分批 / §5.6 准入门禁，全 mock 不连库）。

覆盖：小表只发探测语句、主键分批、无主键单条、超限退回、估算偏大直接退回、
批行数与行上限计算、游标值类型转换、内存门禁文件解析、超时退回、锁语义。
"""

import threading
import time as _time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import BigInteger, Integer, Numeric, String, Uuid
from sqlalchemy.engine import Connectable
from sqlalchemy.exc import OperationalError

from src.services.data_analysis import db_connector
from src.services.data_analysis.db_connector import (
    LOCK_WAIT_SECONDS,
    BigTableQueueTimeout,
    DatabaseConnector,
    MemoryGate,
    big_table_slot,
    connector_lock_key,
    connector_slot,
)


pytestmark = pytest.mark.unit

CONFIG = {
    "db_type": "postgresql",
    "host": "127.0.0.1",
    "port": 5432,
    "database_name": "remote",
    "username": "reader",
    "password": "",
}


# ==================== 假引擎 / 假连接 ====================


class SwitchClock:
    """开关式时钟：翻转前返回 0，翻转后恒返回 1000（由语义事件翻转，
    不按调用次序返回预设读数；恒值时钟下 deadline 与 started 同步前移，
    随后的检查不会误超时）。"""

    def __init__(self):
        self.flipped = False

    def monotonic(self):
        return 1000.0 if self.flipped else 0.0


class FakeRows:
    def __init__(self, rows, names=("id", "val")):
        self._rows = list(rows)
        self._names = tuple(names)
        self._pos = 0

    def fetchmany(self, size):
        chunk = self._rows[self._pos:self._pos + size]
        self._pos += size
        return chunk

    def keys(self):
        return self._names

    def fetchone(self):
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row


class FakeDriverCursor:
    """驱动游标替身：记录经游标执行的语句（pg_settings 原值读取 / SET LOCAL），
    pg_settings 原值返回 0（不限制）。execute 返回 None，与 psycopg2 真实
    行为一致（取行另调 fetchone）。"""

    def __init__(self, engine):
        self.engine = engine

    def execute(self, stmt, params=None):
        self.engine.driver_executed.append((stmt, params))

    def fetchone(self):
        return (self.engine.pg_settings_value,)

    def close(self):
        pass


class FakeDriverConnection:
    def __init__(self, engine):
        self.engine = engine

    def cursor(self):
        return FakeDriverCursor(self.engine)

    def rollback(self):
        self.engine.driver_rollbacks.append(True)


class FakeConnection(Connectable):
    """继承 sqlalchemy Connectable：pandas 按 SQLAlchemy 连接直连读取。"""

    def __init__(self, engine):
        self.engine = engine
        self.dialect = SimpleNamespace(name="postgresql")
        self.connection = SimpleNamespace(driver_connection=FakeDriverConnection(engine))

    def execution_options(self, **options):
        self.engine.execution_option_calls.append(options)
        return self

    def __enter__(self):
        self.engine.connections_opened += 1
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, stmt, params=None):
        self.engine.executed.append((stmt, params))
        entry = self.engine.script.pop(0)
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, Script):
            return FakeRows(entry.rows, names=entry.names)
        return FakeRows(entry)


class Script:
    """脚本化语句返回行；names 指定结果列名（默认两列 id/val）。"""

    def __init__(self, rows, names=None):
        self.rows = rows
        self.names = names


class FakeEngine:
    def __init__(self, script):
        self.script = list(script)
        self.executed = []            # conn.execute 的 (stmt, params)
        self.driver_executed = []     # 驱动游标的 (stmt, params)
        self.driver_rollbacks = []    # 驱动连接上的回滚记录
        self.pg_settings_value = 0    # pg_settings 读出的 statement_timeout 原值（毫秒）
        self.read_sql_statements = []  # 探测语句（pd.read_sql）
        self.connections_opened = 0
        self.execution_option_calls = []
        self.disposed = False

    def connect(self):
        return FakeConnection(self)

    def dispose(self):
        self.disposed = True


def _sql(stmt):
    """渲染语句文本：无额外绑定值时内联字面量，便于断言 LIMIT 数值。"""
    try:
        return str(stmt.compile(compile_kwargs={"literal_binds": True}))
    except Exception:
        return str(stmt)


def _inspector(columns, pk):
    return SimpleNamespace(
        default_schema_name="public",
        get_columns=lambda name, schema=None: columns,
        get_pk_constraint=lambda name, schema=None: pk,
    )


def _load(engine, inspector, probe_frame, cell_limit=None, memory_gate=None,
          batch_rows=None, clock=None):
    """统一驱动 load_table：替换引擎/反射/read_sql/时钟。"""
    read_sql_statements = []

    def fake_read_sql(stmt, conn, *args, **kwargs):
        read_sql_statements.append(stmt)
        return probe_frame

    connectors = [
        patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
        patch("src.services.data_analysis.db_connector.inspect", lambda conn=None: inspector),
        patch("pandas.read_sql", fake_read_sql),
    ]
    if clock is not None:
        connectors.append(patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)))
    connector = DatabaseConnector()
    kwargs = {}
    if cell_limit is not None:
        kwargs["cell_limit"] = cell_limit
    if memory_gate is not None:
        kwargs["memory_gate"] = memory_gate
    if batch_rows is not None:
        kwargs["batch_rows"] = batch_rows
    with _stack(connectors):
        result = connector.load_table(CONFIG, "orders", **kwargs)
    return result, engine, read_sql_statements


class _stack:
    """按顺序进入/退出多个 patch 上下文。"""

    def __init__(self, patchers):
        self.patchers = patchers

    def __enter__(self):
        return [p.__enter__() for p in self.patchers]

    def __exit__(self, *exc):
        for p in reversed(self.patchers):
            p.__exit__(*exc)


class FakeGate:
    """内存门禁替身：按序出队判定结果，缺省放行。"""

    def __init__(self, decisions=()):
        self.calls = []
        self._decisions = list(decisions)

    def sufficient(self, value_count):
        self.calls.append(value_count)
        return self._decisions.pop(0) if self._decisions else True


TWO_COLUMNS = [
    {"name": "id", "type": Integer()},
    {"name": "val", "type": Integer()},
]


def _probe_frame(rows):
    return pd.DataFrame(rows, columns=["id", "val"])


# ==================== 路由（§5.1 A.1–A.5） ====================


class TestRouting:
    def test_small_table_sends_probe_only(self):
        """小表：只发探测语句，不发估算、不读第二次。"""
        engine = FakeEngine([])
        probe = _probe_frame([(i, i * 2) for i in range(3)])
        result, engine, read_sql_statements = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe)

        assert len(result.frame) == 3
        assert result.truncated is False
        assert result.fallback_reason is None
        assert len(read_sql_statements) == 1
        assert read_sql_statements[0]._limit == 10_001
        assert engine.executed == []          # 无估算等任何其他语句
        assert engine.connections_opened == 1  # 只有探测连接
        assert engine.disposed is True

    def test_pk_batches_full_read(self):
        """有单列主键：键集分批取尽全表，第二批起 WHERE pk > 游标。"""
        # probe 10001 行（大表）；max_rows = 30000//2 = 15000；批行数 6000
        # 估算 10000 行 × 2 列 = 20000 ≤ 15000 × 1.5，不触发估算预检退回
        engine = FakeEngine([
            [(10_000,)],                                  # reltuples 估算
            [(i, i * 2) for i in range(1, 6001)],         # 批1 LIMIT 6000
            [(i, i * 2) for i in range(6001, 12001)],     # 批2 WHERE id > 6000
            [(i, i * 2) for i in range(12001, 13501)],    # 批3 LIMIT 3001，1500 行后取尽
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=30_000, batch_rows=6_000)

        assert result.truncated is False
        assert result.fallback_reason is None
        assert len(result.frame) == 13500
        assert list(result.frame["id"]) == list(range(1, 13501))
        assert list(result.frame.columns) == ["id", "val"]

        estimate_stmt, _ = engine.executed[0]
        assert "reltuples" in str(estimate_stmt)
        batch1_stmt, batch1_params = engine.executed[1]
        assert "LIMIT 6000" in _sql(batch1_stmt) and "WHERE" not in _sql(batch1_stmt)
        assert batch1_params is None
        batch2_stmt, batch2_params = engine.executed[2]
        assert batch2_stmt._limit == 6000 and "WHERE" in str(batch2_stmt)
        assert batch2_params == {"pk_cursor": 6000}
        batch3_stmt, batch3_params = engine.executed[3]
        assert batch3_stmt._limit == 3001  # min(批行数, 剩余 + 1)
        assert batch3_params == {"pk_cursor": 12000}
        # 大表读取使用独立连接，声明 REPEATABLE READ 且经服务端游标分块读取
        assert engine.execution_option_calls == [
            {"isolation_level": "REPEATABLE READ", "yield_per": 10_000}]
        assert engine.connections_opened == 2

    def test_no_pk_single_statement_full_read(self):
        """无主键：单条语句流式取回，与探测语句互不影响。"""
        one_column = [{"name": "n", "type": Integer()}]
        engine = FakeEngine([
            [(-1,)],                                # 估算未知
            Script([(i,) for i in range(10001)], names=["n"]),  # 单条 LIMIT max_rows + 1
        ])
        probe = pd.DataFrame({"n": list(range(10001))})
        inspector = _inspector(one_column, {})
        result, engine, read_sql_statements = _load(engine, inspector, probe)
        assert result.truncated is False
        assert result.fallback_reason is None
        assert len(result.frame) == 10001
        assert len(read_sql_statements) == 1
        single_stmt, params = engine.executed[1]
        assert single_stmt._limit == 4_000_001 and "WHERE" not in str(single_stmt)
        assert params is None

    def test_numeric_pk_uses_single_pass(self):
        """NUMERIC/DECIMAL 主键经 coerce_float 精度不可靠（>2^53 相邻键塌缩）：
        按无单列主键处理，走单条语句路径（R10）。"""
        numeric_pk = [{"name": "id", "type": Numeric(20, 0)}, {"name": "val", "type": Integer()}]
        engine = FakeEngine([
            [(-1,)],
            Script([(i, i) for i in range(10001)], names=["id", "val"]),
        ])
        probe = _probe_frame([(i, i) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(numeric_pk, {"constrained_columns": ["id"]}), probe)
        assert result.path == "single"
        assert result.fallback_reason is None
        single_stmt, _ = engine.executed[1]
        # 无主键上限 400 万值 // 2 列 = 200 万行
        assert single_stmt._limit == 2_000_001 and "ORDER BY" not in str(single_stmt)

    @pytest.mark.parametrize("pk_type", [Integer, BigInteger, String, Uuid])
    def test_non_numeric_pk_uses_keyset(self, pk_type):
        """BIGINT/INTEGER/VARCHAR/UUID 等非 NUMERIC 主键仍走键集分批。"""
        columns = [{"name": "id", "type": pk_type()}, {"name": "val", "type": Integer()}]
        engine = FakeEngine([
            [(-1,)],
            [(i, i) for i in range(1, 6001)],
            Script([], names=["id", "val"]),   # 第二批 0 行：取尽
        ])
        probe = _probe_frame([(i, i) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(columns, {"constrained_columns": ["id"]}), probe,
            cell_limit=1_000_000, batch_rows=6_000)
        assert result.path == "pk"
        batch_stmt, _ = engine.executed[1]
        assert "ORDER BY" in str(batch_stmt)

    def test_empty_read_returns_empty_frame_with_columns(self):
        """读取结果 0 行（探测后表被清空）：返回带列名的空表（R6）。"""
        engine = FakeEngine([
            [(-1,)],
            Script([], names=["id", "val"]),
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=1_000_000, batch_rows=6_000)
        assert result.truncated is False and result.fallback_reason is None
        assert len(result.frame) == 0
        assert list(result.frame.columns) == ["id", "val"]

    def test_pandas_database_error_unwraps_to_driver_error(self):
        """pandas 把 SQLAlchemyError 包成 DatabaseError（cause 链）：读取路径还原
        原始异常再抛，第二阶段连接类/非连接类分类不受影响（R4）。"""
        engine = FakeEngine([
            [(-1,)],
            Script([(i, i) for i in range(1, 6001)], names=["id", "val"]),
        ])
        probe = _probe_frame([(i, i) for i in range(1, 10002)])

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            wrapped = pd.errors.DatabaseError("Execution failed on sql")
            wrapped.__cause__ = OperationalError("SELECT 1", {}, Exception("boom"))
            raise wrapped

        inspector = _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})
        connector = DatabaseConnector()
        with _stack([
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect", lambda conn=None: inspector),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
        ]):
            with pytest.raises(OperationalError):
                connector.load_table(CONFIG, "orders", cell_limit=1_000_000, batch_rows=6_000)

    def test_cell_limit_defaults_from_settings_at_call_time(self, monkeypatch):
        """上限在调用时读 settings（不固化模块常量）：小值触发超限退回（R7）。"""
        from src.config.settings import settings
        monkeypatch.setattr(settings.data_analysis, "large_table_cell_limit", 20_000)
        engine = FakeEngine([
            [(5_000,)],                                   # 估算 5000×2 ≤ 10000×2×1.5，不预检退回
            [(i, i * 2) for i in range(1, 6001)],
            [(i, i * 2) for i in range(6001, 10002)],     # 累计 10001 > 10000
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            batch_rows=6_000)
        assert result.truncated is True
        assert result.fallback_reason == "over_limit"
        assert len(result.frame) == 10_000

    def test_pk_over_limit_falls_back_to_sample(self):
        """读取中累计超上限：退回探测的前 1 万行，原因 over_limit。"""
        engine = FakeEngine([
            [(5000,)],
            [(i, i * 2) for i in range(1, 6001)],
            [(i, i * 2) for i in range(6001, 10002)],  # 4001 行，累计 10001 > 10000
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=20_000, batch_rows=6_000)

        assert result.truncated is True
        assert result.fallback_reason == "over_limit"
        pd.testing.assert_frame_equal(result.frame, probe.iloc[:10_000])
        assert len(engine.executed) == 3  # 估算 + 两批

    def test_estimate_over_limit_skips_read(self):
        """估算已知且明显超限（est × 列数 > 上限 × 1.5）：不读表直接退回。"""
        engine = FakeEngine([[(100_000,)]])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=20_000)

        assert result.truncated is True
        assert result.fallback_reason == "over_limit"
        pd.testing.assert_frame_equal(result.frame, probe.iloc[:10_000])
        assert len(engine.executed) == 1  # 只有估算语句
        assert engine.connections_opened == 1  # 大表读取连接未打开

    def test_composite_pk_uses_no_pk_path(self):
        """复合主键（无单列主键）：走单条语句路径。"""
        engine = FakeEngine([
            [(-1,)],
            [(i, i) for i in range(10001)],
        ])
        probe = _probe_frame([(i, i) for i in range(1, 10002)])
        inspector = _inspector(TWO_COLUMNS, {"constrained_columns": ["id", "val"]})
        result, engine, _ = _load(engine, inspector, probe)
        assert result.fallback_reason is None
        single_stmt, _ = engine.executed[1]
        assert "ORDER BY" not in str(single_stmt)


# ==================== 批行数与行上限（§6 测试 2） ====================


class TestBatchAndLimitMath:
    def test_batch_rows_formula(self):
        assert DatabaseConnector._batch_rows(12) == 100_000   # 1.2M//12 = 10 万
        assert DatabaseConnector._batch_rows(13) == 92_307
        assert DatabaseConnector._batch_rows(50) == 24_000
        assert DatabaseConnector._batch_rows(120) == 10_000   # 下限 1 万
        assert DatabaseConnector._batch_rows(200) == 10_000   # 6000 -> 提到下限

    def test_max_rows_formula_and_narrow_limits(self):
        assert DatabaseConnector._max_rows(12, True, 20_000_000) == 1_666_666
        assert DatabaseConnector._max_rows(12, False, 20_000_000) == 333_333
        # 列数极多：无主键上限不足 1 万行
        assert DatabaseConnector._max_rows(500, False, 20_000_000) == 8_000
        assert DatabaseConnector._max_rows(500, True, 20_000_000) == 40_000


# ==================== 游标值类型转换（§5.1 A.9） ====================


class TestCursorValueConversion:
    def _convert(self, value):
        return DatabaseConnector._to_cursor_value(value)

    def test_numpy_scalars(self):
        assert self._convert(np.int64(7)) == 7 and type(self._convert(np.int64(7))) is int
        assert self._convert(np.float64(1.5)) == 1.5 and type(self._convert(np.float64(1.5))) is float
        assert self._convert(np.bool_(True)) is True
        assert self._convert(np.str_("abc")) == "abc" and isinstance(self._convert(np.str_("abc")), str)
        assert self._convert(np.bytes_(b"ab")) == b"ab"

    def test_numpy_datetime_becomes_datetime(self):
        value = self._convert(np.datetime64("2026-01-02T03:04:05"))
        import datetime as _dt
        assert isinstance(value, _dt.datetime)
        assert (value.year, value.month, value.day) == (2026, 1, 2)

    def test_pandas_scalars(self):
        import datetime as _dt
        ts_value = self._convert(pd.Timestamp("2026-03-04 05:06:07"))
        assert isinstance(ts_value, _dt.datetime)
        td_value = self._convert(pd.Timedelta(days=1))
        assert isinstance(td_value, _dt.timedelta)

    def test_buffer_types_become_bytes(self):
        assert self._convert(memoryview(b"xy")) == b"xy"
        assert self._convert(bytearray(b"zw")) == b"zw"

    def test_driver_natives_pass_through(self):
        import datetime as _dt
        value = UUID("0b91ea4e-1234-5678-9abc-def012345678")
        assert self._convert(value) is value
        dec = Decimal("3.14")
        assert self._convert(dec) is dec
        day = _dt.date(2026, 1, 1)
        assert self._convert(day) is day
        moment = _dt.datetime(2026, 1, 1, 8, 0)
        assert self._convert(moment) is moment
        assert self._convert("plain") == "plain"
        assert self._convert(b"\x00\x01") == b"\x00\x01"
        assert self._convert(None) is None


# ==================== 内存门禁（§5.6 B.5） ====================


class TestMemoryGate:
    def _v2_gate(self, tmp_path, max_text, current_text, stat_text):
        (tmp_path / "memory.max").write_text(max_text)
        (tmp_path / "memory.current").write_text(current_text)
        (tmp_path / "memory.stat").write_text(stat_text)
        return MemoryGate(v2_dir=str(tmp_path), v1_dir=str(tmp_path / "none"))

    def _v1_gate(self, tmp_path, limit_text, usage_text, stat_text):
        memory_dir = tmp_path / "memory"
        memory_dir.mkdir()
        (memory_dir / "memory.limit_in_bytes").write_text(limit_text)
        (memory_dir / "memory.usage_in_bytes").write_text(usage_text)
        (memory_dir / "memory.stat").write_text(stat_text)
        return MemoryGate(v2_dir=str(tmp_path / "none"), v1_dir=str(memory_dir))

    def test_v2_inactive_file_counts_as_available(self, tmp_path):
        gate = self._v2_gate(tmp_path, "104857600\n", "41943040\n", "anon 1000\ninactive_file 1048576\n")
        assert gate.available_bytes() == 104857600 - (41943040 - 1048576)

    def test_v2_unlimited_skips(self, tmp_path):
        gate = self._v2_gate(tmp_path, "max\n", "100\n", "inactive_file 5\n")
        assert gate.available_bytes() is None
        assert gate.sufficient(10**12) is True

    def test_v1_parsing(self, tmp_path):
        gate = self._v1_gate(tmp_path, "209715200\n", "104857600\n", "total_inactive_file 1048576\n")
        assert gate.available_bytes() == 209715200 - (104857600 - 1048576)

    def test_v1_huge_limit_is_unlimited(self, tmp_path):
        gate = self._v1_gate(tmp_path, "9223372036854771712\n", "100\n", "")
        assert gate.available_bytes() is None

    def test_missing_files_skip_gate(self, tmp_path):
        gate = MemoryGate(v2_dir=str(tmp_path / "none2"), v1_dir=str(tmp_path / "none"))
        assert gate.available_bytes() is None
        assert gate.sufficient(10**12) is True

    def test_sufficient_threshold_is_values_times_40_times_1_5(self, tmp_path):
        # 可用 600 字节：100 个值需要 100×40×1.5 = 6000 -> 不足；30 个值需要 1800 -> 仍不足；
        # 9 个值需要 540 -> 足够
        gate = self._v2_gate(tmp_path, "1000\n", "400\n", "inactive_file 0\n")
        assert gate.available_bytes() == 600
        assert gate.sufficient(100) is False
        assert gate.sufficient(30) is False
        assert gate.sufficient(9) is True


class TestMemoryFallbackInLoad:
    def test_precheck_insufficient_memory_skips_read(self):
        """读取前内存预检不足：退回 insufficient_memory，不打开读取连接。"""
        engine = FakeEngine([[(12_345,)]])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        gate = FakeGate([False])
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=1_000_000, memory_gate=gate)

        assert result.truncated is True
        assert result.fallback_reason == "insufficient_memory"
        assert gate.calls == [12_345 * 2]     # 按估算行数 × 列数整体检查
        assert len(engine.executed) == 1
        assert engine.connections_opened == 1

    def test_mid_read_insufficient_memory_falls_back(self):
        """读取中每批前按「已取值个数 + 本批值个数」复查内存（估算未知时兜底）。"""
        engine = FakeEngine([
            [(-1,)],
            [(i, i * 2) for i in range(1, 6001)],
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        gate = FakeGate([False])  # 估算未知跳过读取前检查 -> 批1 前不足
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=1_000_000, memory_gate=gate, batch_rows=6_000)

        assert result.truncated is True
        assert result.fallback_reason == "insufficient_memory"
        assert gate.calls == [(0 + 6_000) * 2]
        assert len(engine.executed) == 1  # 批语句未发出


class FlipOnCheckGate:
    """内存门禁替身：sufficient() 被调用即把时钟翻转并放行。

    用语义事件制造「进入大表锁、内存预检之后、第一批语句之前时间用完」，
    不依赖 load_table 内部读时钟的次序。
    """

    def __init__(self, clock):
        self.clock = clock

    def sufficient(self, value_count):
        self.clock.flipped = True
        return True


# ==================== 超时退回（§5.1 A.10） ====================


class TestTimeoutFallback:
    def test_timeout_before_first_batch_falls_back(self):
        """大表锁内内存预检放行后、第一批语句发出前时间用完（开关时钟由
        门禁翻转）：退回取样，原因 timeout，批语句未发出。"""
        engine = FakeEngine([
            [(5_000,)],  # 估算已知，触发大表锁内的内存整体预检
        ])
        probe = _probe_frame([(i, i * 2) for i in range(1, 10002)])
        clock = SwitchClock()
        result, engine, _ = _load(
            engine, _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]}), probe,
            cell_limit=1_000_000, memory_gate=FlipOnCheckGate(clock),
            batch_rows=6_000, clock=clock)

        assert result.truncated is True
        assert result.fallback_reason == "timeout"
        pd.testing.assert_frame_equal(result.frame, probe.iloc[:10_000])
        assert len(engine.executed) == 1  # 批语句未发出


# ==================== 估算（§5.1 A.7） ====================


class TestEstimateRow:
    def test_postgresql_estimate_from_reltuples(self):
        engine = FakeEngine([[(12345,)]])
        conn = FakeConnection(engine)
        connector = DatabaseConnector()
        target = DatabaseConnector._table("orders", "public")
        assert connector._estimate_row_count(conn, target, "public") == 12345
        estimate_stmt, params = engine.executed[0]
        assert "reltuples" in str(estimate_stmt)
        assert "COUNT(*)" not in str(estimate_stmt).upper()
        assert params == {"table_name": "orders", "schema": "public"}

    def test_estimate_failure_returns_minus_one_without_count(self):
        """估算异常一律返回 -1，绝不回退 COUNT(*)。"""
        engine = FakeEngine([[RuntimeError("catalog unavailable")]])
        conn = FakeConnection(engine)
        connector = DatabaseConnector()
        target = DatabaseConnector._table("orders", "public")
        assert connector._estimate_row_count(conn, target, "public") == -1
        assert len(engine.executed) == 1  # 只发过估算语句，没有 COUNT
        assert "COUNT(*)" not in str(engine.executed[0][0]).upper()

    def test_estimate_missing_row_returns_minus_one(self):
        engine = FakeEngine([[(-1,)]])
        conn = FakeConnection(engine)
        connector = DatabaseConnector()
        target = DatabaseConnector._table("orders", "public")
        assert connector._estimate_row_count(conn, target, "public") == -1

    def test_unsupported_dialect_returns_minus_one(self):
        engine = FakeEngine([])
        conn = FakeConnection(engine)
        conn.dialect = SimpleNamespace(name="sqlite")
        connector = DatabaseConnector()
        target = DatabaseConnector._table("orders", "public")
        assert connector._estimate_row_count(conn, target, "public") == -1
        assert engine.executed == []


# ==================== 锁语义（§5.6 B.1–B.3） ====================


class TestGateLocks:
    def test_lock_wait_default_is_300_seconds(self):
        assert LOCK_WAIT_SECONDS == 300

    def test_connector_lock_key_prefers_connector_id(self):
        assert connector_lock_key({"connector_id": "c1", "db_type": "mysql"}) == "id:c1"
        key = connector_lock_key({"db_type": "postgresql", "host": "h", "port": 5432,
                                  "database_name": "db"})
        assert key == "postgresql:h:5432:db"
        assert "password" not in key

    def test_connector_slot_serializes_same_key(self):
        order = []

        def worker():
            with connector_slot(CONFIG, timeout=5):
                order.append("worker-in")
                _time.sleep(0.03)
            order.append("worker-done")

        with connector_slot(CONFIG, timeout=5):
            order.append("main-held")
            thread = threading.Thread(target=worker)
            thread.start()
            _time.sleep(0.03)
            order.append("main-released")
        thread.join(5)
        assert order == ["main-held", "main-released", "worker-in", "worker-done"]

    def test_big_table_slot_mutual_exclusion(self):
        events = []

        def worker():
            with big_table_slot(timeout=5):
                events.append("worker-in")
                _time.sleep(0.03)
            events.append("worker-done")

        with big_table_slot(timeout=5):
            events.append("main-held")
            thread = threading.Thread(target=worker)
            thread.start()
            _time.sleep(0.03)
            events.append("main-released")
        thread.join(5)
        assert events == ["main-held", "main-released", "worker-in", "worker-done"]

    def test_big_table_slot_timeout_raises(self):
        with big_table_slot(timeout=5):
            with pytest.raises(BigTableQueueTimeout) as exc_info:
                with big_table_slot(timeout=0.05):
                    pass
        assert str(exc_info.value) == "大表操作排队超时，请稍后重试"

    def test_connector_then_big_table_order_no_deadlock(self):
        """两线程都按「连接器锁 -> 大表锁」顺序获取，交错等待不死锁。"""
        release_big = threading.Event()
        done = []

        def holder():
            with big_table_slot(timeout=5):
                release_big.wait(5)

        def worker():
            with connector_slot(CONFIG, timeout=5):
                with big_table_slot(timeout=5):
                    done.append(1)

        holder_thread = threading.Thread(target=holder)
        holder_thread.start()
        _time.sleep(0.05)
        threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
        for t in threads:
            t.start()
        release_big.set()
        holder_thread.join(5)
        for t in threads:
            t.join(5)
        assert len(done) == 2

    def test_lock_released_on_error(self):
        with pytest.raises(RuntimeError):
            with big_table_slot(timeout=5):
                raise RuntimeError("boom")
        # 上面的持有者已退出，能立刻再拿到锁
        with big_table_slot(timeout=0.1):
            pass
