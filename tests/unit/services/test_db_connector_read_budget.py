"""db_connector 读取期限的数据库端执行单测（设计 §5.13 P2-4，全 mock 不连库）。

覆盖：PostgreSQL 每批经驱动游标 SET LOCAL statement_timeout（值随剩余期限
递减、不用会话级语句）；MySQL 读原值、每批 SET SESSION、三种结束都还原、
还原失败作废连接；其他方言零额外语句；设置报错只记 warning 不影响加载；
期限取消错误码到读取超时的映射；小表路径零额外语句；无主键单条路径同样设置。
"""

import math
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import Integer
from sqlalchemy.engine import Connectable
from sqlalchemy.exc import OperationalError

from src.services.data_analysis import db_connector
from src.services.data_analysis.db_connector import DatabaseConnector


pytestmark = pytest.mark.unit

CONFIG = {
    "db_type": "postgresql",
    "host": "127.0.0.1",
    "port": 5432,
    "database_name": "remote",
    "username": "reader",
    "password": "",
}


# ==================== 假引擎 / 假连接 / 假时钟 ====================


class StepClock:
    """步进时钟：每次调用前进 step 秒。剩余期限随批次递减可观测。"""

    def __init__(self, step=1.0):
        self.step = step
        self.now = 0.0

    def monotonic(self):
        self.now += self.step
        return self.now


class FlipClock:
    """开关时钟：翻转前 0，翻转后恒 1000（由读取语句执行翻转，模拟期限在
    库端等待期间耗尽）。"""

    def __init__(self, flip_in_read=True):
        self.flipped = False
        self.flip_in_read = flip_in_read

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
    """驱动游标替身：记录 SET LOCAL 语句；按引擎开关抛错（设置失败场景）。"""

    def __init__(self, engine):
        self.engine = engine
        self.closed = False

    def execute(self, stmt, params=None):
        self.engine.driver_executed.append((stmt, params))
        if self.engine.driver_errors:
            error = self.engine.driver_errors.pop(0)
            if error is not None:
                raise error

    def close(self):
        self.closed = True


class FakeDriverConnection:
    def __init__(self, engine):
        self.engine = engine

    def cursor(self):
        cursor = FakeDriverCursor(self.engine)
        self.engine.driver_cursors.append(cursor)
        return cursor


class FakeConnection(Connectable):
    """读取连接替身：Select 语句按脚本出队；TextClause（会话设置 / 读会话
    变量）不消耗脚本，按引擎开关行事。"""

    def __init__(self, engine):
        self.engine = engine
        self.dialect = SimpleNamespace(name=engine.dialect)
        self.connection = SimpleNamespace(driver_connection=FakeDriverConnection(engine))
        self.invalidated = False

    def execution_options(self, **options):
        self.engine.execution_option_calls.append(options)
        return self

    def __enter__(self):
        self.engine.connections_opened += 1
        self.engine.read_connections.append(self)
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, stmt, params=None):
        self.engine.executed.append((stmt, params))
        text_stmt = str(stmt)
        if "@@session" in text_stmt:
            if self.engine.session_select_error is not None:
                raise self.engine.session_select_error
            return FakeRows([self.engine.session_variables])
        if text_stmt.startswith("SET "):
            if self.engine.set_errors:
                error = self.engine.set_errors.pop(0)
                if error is not None:
                    raise error
            return FakeRows([])
        entry = self.engine.script.pop(0)
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, Script):
            return FakeRows(entry.rows, names=entry.names)
        return FakeRows(entry)

    def invalidate(self, *_args, **_kwargs):
        self.invalidated = True


class Script:
    """脚本化语句返回行；names 指定结果列名（默认两列 id/val）。"""

    def __init__(self, rows, names=None):
        self.rows = rows
        self.names = names


class FakeEngine:
    def __init__(self, script, dialect="postgresql"):
        self.dialect = dialect
        self.script = list(script)
        self.executed = []            # conn.execute 的 (stmt, params)
        self.driver_executed = []     # 驱动游标的 (stmt, params)
        self.driver_cursors = []
        self.driver_errors = []       # 驱动游标按序抛错（None 占位跳过）
        self.set_errors = []          # SET 会话语句按序抛错（None 占位跳过）
        self.session_variables = (0, 31536000)  # (max_execution_time 毫秒, lock_wait_timeout 秒)
        self.session_select_error = None  # 读会话变量原值就报错（不支持该变量）
        self.read_connections = []
        self.connections_opened = 0
        self.execution_option_calls = []
        self.disposed = False

    def connect(self):
        return FakeConnection(self)

    def dispose(self):
        self.disposed = True


def _statement_texts(engine):
    """连接上发过的全部语句文本。"""
    return [str(stmt) for stmt, _ in engine.executed]


def _set_statements(engine):
    return [(str(stmt), params) for stmt, params in engine.executed
            if str(stmt).startswith("SET ")]


def _inspector(columns, pk):
    return SimpleNamespace(
        default_schema_name="public",
        get_columns=lambda name, schema=None: columns,
        get_pk_constraint=lambda name, schema=None: pk,
    )


TWO_COLUMNS = [
    {"name": "id", "type": Integer()},
    {"name": "val", "type": Integer()},
]

# probe 10001 行；batch_rows=6000 → 三批（6000 / 6000 / 1500 后取尽）
BATCH_SCRIPT = [
    [(i, i * 2) for i in range(1, 6001)],
    [(i, i * 2) for i in range(6001, 12001)],
    [(i, i * 2) for i in range(12001, 13501)],
]
PROBE = [(i, i * 2) for i in range(1, 10002)]


class _stack:
    """按顺序进入/退出多个 patch 上下文。"""

    def __init__(self, patchers):
        self.patchers = patchers

    def __enter__(self):
        return [p.__enter__() for p in self.patchers]

    def __exit__(self, *exc):
        for p in reversed(self.patchers):
            p.__exit__(*exc)


def _load(engine, clock=None, batch_rows=6_000, cell_limit=1_000_000):
    """统一驱动 load_table：替换引擎/反射/read_sql/估算/时钟。"""
    probe = pd.DataFrame(PROBE, columns=["id", "val"])
    patches = [
        patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
        patch("src.services.data_analysis.db_connector.inspect",
              lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
        patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
        patch.object(DatabaseConnector, "_estimate_row_count",
                     lambda self, conn, target, schema: -1),
    ]
    if clock is not None:
        patches.append(patch.object(db_connector, "time",
                                    SimpleNamespace(monotonic=clock.monotonic)))
    with _stack(patches):
        result = DatabaseConnector().load_table(CONFIG, "orders",
                                                cell_limit=cell_limit, batch_rows=batch_rows)
    return result, engine


def _wrapped_driver_error(cause):
    """模拟 pandas 把执行期异常包成 DatabaseError（cause 链）。"""
    error = pd.errors.DatabaseError("Execution failed on sql")
    error.__cause__ = cause
    return error


def _pg_error(sqlstate):
    """psycopg2 形态的驱动异常：SQLSTATE 在 orig.pgcode。"""
    return OperationalError("SELECT 1", {}, SimpleNamespace(pgcode=sqlstate))


def _mysql_error(errno):
    """PyMySQL 形态的驱动异常：errno 在 orig.args[0]。"""
    return OperationalError("SELECT 1", {}, SimpleNamespace(args=(errno, "timeout")))


# ==================== PostgreSQL：驱动游标 SET LOCAL ====================


class TestPostgresDeadline:
    def test_set_local_per_batch_via_driver_cursor_decreasing(self):
        """每批语句前经驱动游标执行 SET LOCAL statement_timeout，值为剩余毫秒
        （随批次递减，不是每批重置的 180 秒）；游标用完关闭。"""
        engine = FakeEngine(BATCH_SCRIPT)
        clock = StepClock()
        result, engine = _load(engine, clock=clock)

        assert result.truncated is False and result.fallback_reason is None
        assert len(result.frame) == 13_500
        sets = engine.driver_executed
        assert len(sets) == 3
        values = []
        for stmt, params in sets:
            assert stmt == "SET LOCAL statement_timeout = %s"
            assert len(params) == 1
            values.append(params[0])
        assert values[0] > values[1] > values[2] > 0
        assert all(cursor.closed for cursor in engine.driver_cursors)
        # 连接上没有任何 SET SESSION / 会话变量读取
        assert all("SET " not in t and "@@session" not in t
                   for t in _statement_texts(engine))

    def test_driver_set_failure_logs_and_loads(self):
        """设置语句本身报错：记 warning 后不再尝试，加载照常成功（只用客户端
        期限检查）。"""
        engine = FakeEngine(BATCH_SCRIPT)
        engine.driver_errors = [RuntimeError("SET LOCAL not permitted")]
        result, engine = _load(engine)
        assert result.truncated is False and result.fallback_reason is None
        assert len(result.frame) == 13_500
        assert len(engine.driver_executed) == 1  # 只尝试一次
        assert engine.read_connections[0].invalidated is False

    def test_small_table_has_no_extra_statements(self):
        """小表路径（探测直接返回）：没有驱动游标、没有会话语句。"""
        engine = FakeEngine([])
        probe = pd.DataFrame([(i, i * 2) for i in range(3)], columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
        ]
        with _stack(patches):
            result = DatabaseConnector().load_table(CONFIG, "orders", cell_limit=1_000_000)
        assert result.truncated is False
        assert engine.executed == [] and engine.driver_executed == []
        assert engine.connections_opened == 1 and engine.disposed is True

    def test_no_pk_single_statement_path_also_sets(self):
        """无主键单条语句路径同样把剩余期限交给数据库端。"""
        engine = FakeEngine([Script([(i,) for i in range(10001)], names=["n"])])
        probe = pd.DataFrame({"n": list(range(10001))})
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector([{"name": "n", "type": Integer()}], {})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
        ]
        with _stack(patches):
            result = DatabaseConnector().load_table(CONFIG, "orders", cell_limit=1_000_000)
        assert result.truncated is False and result.fallback_reason is None
        assert len(engine.driver_executed) == 1
        assert engine.driver_executed[0][0] == "SET LOCAL statement_timeout = %s"


# ==================== MySQL：会话变量原值 + SET SESSION + 还原 ====================


class TestMysqlDeadline:
    def test_reads_originals_sets_per_batch_and_restores(self):
        """读取前读出原值；每批 SET SESSION max_execution_time/lock_wait_timeout
        为剩余值（毫秒向上取整、秒向上取整且至少 1，随批次递减）；结束后还原。"""
        engine = FakeEngine(BATCH_SCRIPT, dialect="mysql")
        clock = StepClock(step=0.5)
        result, engine = _load(engine, clock=clock)

        assert result.truncated is False and result.fallback_reason is None
        texts = _statement_texts(engine)
        assert texts[0] == "SELECT @@session.max_execution_time, @@session.lock_wait_timeout"
        sets = _set_statements(engine)
        assert len(sets) == 4  # 三批 + 还原
        ms_values = []
        for stmt, params in sets[:3]:
            assert stmt == "SET SESSION max_execution_time = :ms, lock_wait_timeout = :s"
            assert params["s"] == max(1, math.ceil(params["ms"] / 1000))
            assert params["s"] >= 1 and params["ms"] >= 1
            ms_values.append(params["ms"])
        assert any(ms % 1000 != 0 for ms in ms_values)  # 走到了向上取整
        assert ms_values[0] > ms_values[1] > ms_values[2]  # 剩余期限递减，不是重置
        # 还原成读到的原值；连接未作废
        assert sets[3][0].startswith("SET SESSION")
        assert sets[3][1] == {"ms": 0, "s": 31536000}
        assert engine.read_connections[0].invalidated is False

    def test_restore_runs_when_statement_fails(self):
        """批语句失败（非期限类）抛出前仍还原会话变量。"""
        engine = FakeEngine([
            [(i, i * 2) for i in range(1, 6001)],
            RuntimeError("connection lost"),
        ], dialect="mysql")
        with pytest.raises(RuntimeError):
            _load(engine)
        sets = _set_statements(engine)
        assert sets[-1][1] == {"ms": 0, "s": 31536000}
        assert engine.read_connections[0].invalidated is False

    def test_restore_runs_on_timeout_fallback(self):
        """期限取消映射为读取超时退回取样后，同样还原会话变量。"""
        engine = FakeEngine([[(i, i * 2) for i in range(1, 6001)]], dialect="mysql")
        clock = FlipClock(flip_in_read=True)

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            clock.flipped = True
            raise _wrapped_driver_error(_mysql_error(3024))

        probe = pd.DataFrame(PROBE, columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
            patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)),
        ]
        with _stack(patches):
            result = DatabaseConnector().load_table(CONFIG, "orders",
                                                    cell_limit=1_000_000, batch_rows=6_000)
        assert result.truncated is True and result.fallback_reason == "timeout"
        assert len(result.frame) == 10_000
        sets = _set_statements(engine)
        assert sets[-1][1] == {"ms": 0, "s": 31536000}

    def test_restore_failure_invalidates_connection(self):
        """还原抛错：作废这条连接，不让带着会话变量的连接回到连接池。"""
        engine = FakeEngine(BATCH_SCRIPT, dialect="mysql")
        engine.set_errors = [None, None, None, RuntimeError("restore failed")]
        result, engine = _load(engine)
        assert result.truncated is False
        assert engine.read_connections[-1].invalidated is True  # 读取连接（最后打开）

    def test_session_vars_unreadable_loads_normally(self):
        """读会话原值就报错（如 MariaDB 没有该变量）：记 warning 后照常加载。"""
        engine = FakeEngine(BATCH_SCRIPT, dialect="mysql")
        engine.session_select_error = OperationalError(
            "SELECT @@session.x", {}, RuntimeError("unknown variable"))
        result, engine = _load(engine)
        assert result.truncated is False and len(result.frame) == 13_500
        # 会话变量没读成，也没有任何 SET
        assert _set_statements(engine) == []
        assert engine.read_connections[0].invalidated is False


# ==================== 其他方言 / 期限取消错误映射 ====================


class TestOtherDialectAndMapping:
    def test_unsupported_dialect_sends_nothing_extra(self):
        engine = FakeEngine(BATCH_SCRIPT, dialect="sqlite")
        result, engine = _load(engine)
        assert result.truncated is False and result.fallback_reason is None
        assert engine.driver_executed == []
        assert all("SET " not in t and "@@session" not in t
                   for t in _statement_texts(engine))

    @pytest.mark.parametrize("sqlstate", ["57014", "55P03"])
    def test_pg_timeout_codes_at_deadline_map_to_timeout(self, sqlstate):
        """到读取期限后的 PostgreSQL 期限取消（57014/55P03）：按读取超时退回取样。"""
        engine = FakeEngine([[(i, i * 2) for i in range(1, 6001)]])
        clock = FlipClock(flip_in_read=True)

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            clock.flipped = True
            raise _wrapped_driver_error(_pg_error(sqlstate))

        probe = pd.DataFrame(PROBE, columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
            patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)),
        ]
        with _stack(patches):
            result = DatabaseConnector().load_table(CONFIG, "orders",
                                                    cell_limit=1_000_000, batch_rows=6_000)
        assert result.truncated is True and result.fallback_reason == "timeout"
        assert result.path == "pk"
        pd.testing.assert_frame_equal(result.frame, probe.iloc[:10_000])

    @pytest.mark.parametrize("errno", [3024, 1205])
    def test_mysql_timeout_codes_at_deadline_map_to_timeout(self, errno):
        engine = FakeEngine([[(i, i * 2) for i in range(1, 6001)]], dialect="mysql")
        clock = FlipClock(flip_in_read=True)

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            clock.flipped = True
            raise _wrapped_driver_error(_mysql_error(errno))

        probe = pd.DataFrame(PROBE, columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
            patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)),
        ]
        with _stack(patches):
            result = DatabaseConnector().load_table(CONFIG, "orders",
                                                    cell_limit=1_000_000, batch_rows=6_000)
        assert result.truncated is True and result.fallback_reason == "timeout"

    @pytest.mark.parametrize("make_error", [_pg_error, _mysql_error],
                             ids=["pg", "mysql"])
    def test_timeout_code_before_deadline_raises(self, make_error):
        """没到读取期限的期限类错误（客户库自己配置的语句时限）：照旧抛出。"""
        engine = FakeEngine([[(i, i * 2) for i in range(1, 6001)]], dialect="mysql")
        clock = FlipClock(flip_in_read=False)

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            raise _wrapped_driver_error(make_error(3024 if make_error is _mysql_error
                                                   else "57014"))

        probe = pd.DataFrame(PROBE, columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
            patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)),
        ]
        with _stack(patches):
            with pytest.raises(OperationalError):
                DatabaseConnector().load_table(CONFIG, "orders",
                                               cell_limit=1_000_000, batch_rows=6_000)

    @pytest.mark.parametrize("error", [_pg_error("42501"), _mysql_error(1045)],
                             ids=["pg-other-sqlstate", "mysql-other-errno"])
    def test_other_errors_raise_even_at_deadline(self, error):
        """非期限类错误即使已到期限也照旧抛出，分类不变。"""
        engine = FakeEngine([[(i, i * 2) for i in range(1, 6001)]])
        clock = FlipClock(flip_in_read=True)

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            clock.flipped = True
            raise _wrapped_driver_error(error)

        probe = pd.DataFrame(PROBE, columns=["id", "val"])
        patches = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, config: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(TWO_COLUMNS, {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", lambda stmt, conn, *a, **k: probe),
            patch("pandas.read_sql_query", fake_read_sql_query),
            patch.object(DatabaseConnector, "_estimate_row_count",
                         lambda self, conn, target, schema: -1),
            patch.object(db_connector, "time", SimpleNamespace(monotonic=clock.monotonic)),
        ]
        with _stack(patches):
            with pytest.raises(OperationalError):
                DatabaseConnector().load_table(CONFIG, "orders",
                                               cell_limit=1_000_000, batch_rows=6_000)
