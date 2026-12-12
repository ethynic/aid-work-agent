"""
数据分析 - 数据库连接器

支持 MySQL 和 PostgreSQL 的远程数据库连接、表结构探测和数据采样。
"""

import math
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import (
    URL, Column, MetaData, Numeric, Table, bindparam, create_engine, func, inspect,
    literal_column, select, table, text,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.sql import quoted_name


# ==================== 大表取数常量（设计 §5.1 / §5.11，代码常量不配置化） ====================

# 无单列主键时的取数上限：400 万个值（行数×列数），比有主键路径更严
NO_PK_CELL_LIMIT = 4_000_000
# 每批读取的目标值个数，批行数按列数自适应并限定在 1 万到 10 万行
BATCH_CELL_BUDGET = 1_200_000
# 服务端游标按 1 万行一块读取（整批 fetchall 的元组形态每个值约 145 字节）
STREAM_CHUNK_ROWS = 10_000
# 大表读取总时限（秒）：拿到大表锁后开始计时，超时退回取样
BIG_READ_TIMEOUT_SECONDS = 180
# 锁等待上限（秒）：大表锁与连接器锁共用，等不到抛错不无限等
LOCK_WAIT_SECONDS = 300
# 内存门禁：每个值估 40 字节，要求可用内存不低于估计值的 1.5 倍
MEMORY_PER_VALUE_BYTES = 40
MEMORY_SAFETY_FACTOR = 1.5
# 行数估算余量：估算行数 × 列数 超过上限 × 1.5 即不再读表（估算只做预检）
ESTIMATE_MARGIN = 1.5


class BigTableQueueTimeout(RuntimeError):
    """大表操作排队等锁超时（设计 §5.6）：str 即模型可见错误文案。"""

    def __init__(self):
        super().__init__("大表操作排队超时，请稍后重试")


# 进程内大表锁（§5.6）：大表读取与「大表操作」同一时刻只做一个
_BIG_TABLE_LOCK = threading.Lock()
# 连接器级锁（§5.6）：同一连接器同一时刻只读一张表；按连接器 ID 建锁，
# 缺 ID 时用 db_type:host:port:database_name（不含账号密码）
_CONNECTOR_LOCKS: Dict[str, threading.Lock] = {}
_CONNECTOR_LOCKS_GUARD = threading.Lock()


@contextmanager
def big_table_slot(timeout: float = LOCK_WAIT_SECONDS):
    """进程内大表互斥（§5.6）。等锁超过上限抛 BigTableQueueTimeout，不无限等。"""
    acquired = _BIG_TABLE_LOCK.acquire(timeout=timeout)
    if not acquired:
        raise BigTableQueueTimeout()
    try:
        yield
    finally:
        _BIG_TABLE_LOCK.release()


def connector_lock_key(config: Dict[str, Any]) -> str:
    """连接器锁键：优先连接器 ID；缺 ID 时按地址四元组，不含账号密码。"""
    connector_id = config.get("connector_id") or config.get("id")
    if connector_id:
        return f"id:{connector_id}"
    return "{}:{}:{}:{}".format(
        config.get("db_type", ""), config.get("host", ""),
        config.get("port", ""), config.get("database_name", ""),
    )


@contextmanager
def connector_slot(config: Dict[str, Any], timeout: float = LOCK_WAIT_SECONDS):
    """连接器级互斥（§5.6）。等锁超过上限抛错，由加载路径转成固定表级失败文案。"""
    key = connector_lock_key(config)
    with _CONNECTOR_LOCKS_GUARD:
        lock = _CONNECTOR_LOCKS.setdefault(key, threading.Lock())
    acquired = lock.acquire(timeout=timeout)
    if not acquired:
        raise RuntimeError("同一数据连接器正在读取其他数据表，等待超时")
    try:
        yield
    finally:
        lock.release()


class MemoryGate:
    """容器内存门禁（§5.6）：可用内存 = 限额 −（当前用量 − 文件页缓存）。

    文件页缓存可回收，与 Kubernetes 口径一致。cgroup v2 读 memory.max /
    memory.current / memory.stat 的 inactive_file；v1 读 memory 目录同名文件
    （memory.stat 键为 total_inactive_file，极大限额视为不限）。读不到限额
    信息时 available_bytes 返回 None，门禁跳过。"""

    def __init__(self, v2_dir: str = "/sys/fs/cgroup", v1_dir: str = "/sys/fs/cgroup/memory"):
        self._v2_max = os.path.join(v2_dir, "memory.max")
        self._v2_current = os.path.join(v2_dir, "memory.current")
        self._v2_stat = os.path.join(v2_dir, "memory.stat")
        self._v1_limit = os.path.join(v1_dir, "memory.limit_in_bytes")
        self._v1_usage = os.path.join(v1_dir, "memory.usage_in_bytes")
        self._v1_stat = os.path.join(v1_dir, "memory.stat")

    def available_bytes(self) -> Optional[int]:
        try:
            if os.path.isfile(self._v2_max):
                return self._read_v2()
            if os.path.isfile(self._v1_limit):
                return self._read_v1()
        except (OSError, ValueError):
            pass
        return None

    def sufficient(self, value_count: int) -> bool:
        """估计需求 = 值的个数 × 40 字节，可用内存不低于其 1.5 倍才放行。"""
        available = self.available_bytes()
        if available is None:
            return True
        return available >= value_count * MEMORY_PER_VALUE_BYTES * MEMORY_SAFETY_FACTOR

    def _read_v2(self) -> Optional[int]:
        with open(self._v2_max) as f:
            limit_text = f.read().strip()
        if limit_text == "max":
            return None
        limit = int(limit_text)
        with open(self._v2_current) as f:
            current = int(f.read().strip())
        return limit - (current - self._stat_value(self._v2_stat, "inactive_file"))

    def _read_v1(self) -> Optional[int]:
        with open(self._v1_limit) as f:
            limit = int(f.read().strip())
        if limit >= (1 << 62):  # 极大值表示不限
            return None
        with open(self._v1_usage) as f:
            usage = int(f.read().strip())
        return limit - (usage - self._stat_value(self._v1_stat, "total_inactive_file"))

    @staticmethod
    def _stat_value(stat_path: str, key: str) -> int:
        with open(stat_path) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[0] == key:
                    return int(parts[1])
        return 0


@dataclass
class TableLoadResult:
    """load_table 结果（§5.1）：truncated=True 时必带 fallback_reason；
    path 为取数路径（probe=小表 / pk=主键分批 / single=单条语句），供日志使用。"""

    frame: Any  # pd.DataFrame（模块不顶层引入 pandas）
    truncated: bool = False
    fallback_reason: Optional[str] = None  # None / over_limit / timeout / insufficient_memory
    elapsed_seconds: float = 0.0
    path: str = "probe"


# 数据库端期限取消的错误形态（§5.13 P2-4）：PostgreSQL SQLSTATE / MySQL errno
_PG_DEADLINE_SQLSTATES = frozenset({"57014", "55P03"})
_MYSQL_DEADLINE_ERRNOS = frozenset({3024, 1205})


def _is_deadline_error(exc) -> bool:
    """还原出的执行异常是否数据库端期限取消类（§5.13 P2-4）。

    pandas 把执行期异常包成 DatabaseError，这里的 exc 是还原出的 SQLAlchemy
    异常，.orig 为驱动异常：psycopg2 的 SQLSTATE 在 pgcode，PyMySQL 的错误码
    在 args[0]。
    """
    orig = getattr(exc, "orig", exc)
    pgcode = getattr(orig, "pgcode", None)
    if isinstance(pgcode, str) and pgcode in _PG_DEADLINE_SQLSTATES:
        return True
    args = getattr(orig, "args", None)
    return bool(args) and isinstance(args[0], int) and args[0] in _MYSQL_DEADLINE_ERRNOS


class _DbReadDeadline:
    """把大表读取的剩余期限交给数据库端（§5.13 P2-4）。

    语句在数据库端等锁或执行时调用方拿不到返回，客户端期限检查无从生效；
    每批语句发出前由 _consume_chunks 调 apply 把剩余期限交给数据库端：
    PostgreSQL 在读取事务内经驱动游标执行 SET LOCAL statement_timeout（流式
    读取连接上 SQLAlchemy 会把普通语句包成服务端游标，直接执行会变成
    DECLARE CURSOR 语法错误）；MySQL 设置 max_execution_time /
    lock_wait_timeout，构造时记下两个会话变量的原值，读取结束时（成功、失败、
    超时都算）restore 还原，还原失败作废这条连接。实际生效时限是「客户已有
    有效时限」与「剩余期限」中较小的那个，不放宽客户数据库已有的更短时限
    （§5.13 第二轮回修）：PostgreSQL 构造时经驱动游标读出会话
    statement_timeout 原值参与取小，读不到时回滚并停用；MySQL 用读到的两个
    原值参与取小。方言不支持或设置语句报错时记 warning 后不再尝试，只保留
    原有的客户端期限检查。小表路径不创建本对象。
    """

    def __init__(self, conn):
        self._conn = conn
        self._dialect = conn.dialect.name
        self._disabled = False
        self._original = None
        self._pg_original_ms = 0
        if self._dialect == "mysql":
            self._record_mysql_originals()
        elif self._dialect == "postgresql":
            self._record_pg_original_ms()

    def apply(self, remaining_seconds: float) -> None:
        """把剩余期限交给数据库端；设置失败记 warning 并停用（改用客户端检查）。"""
        if self._disabled or self._dialect not in ("postgresql", "mysql"):
            return
        try:
            if self._dialect == "postgresql":
                self._set_pg(remaining_seconds)
            else:
                self._set_mysql(remaining_seconds)
        except Exception as e:
            logger.warning("[DatabaseConnector] 数据库端读取期限设置失败（改用客户端检查）: {}",
                           type(e).__name__)
            self._disabled = True

    def restore(self) -> None:
        """还原 MySQL 会话变量；SET LOCAL 随事务结束自动失效，无需还原。"""
        if self._original is None:
            return
        try:
            self._set_mysql_vars(*self._original)
        except Exception as e:
            logger.warning("[DatabaseConnector] MySQL 会话期限变量还原失败，作废读取连接: {}",
                           type(e).__name__)
            self._conn.invalidate()

    def _record_mysql_originals(self):
        try:
            row = self._conn.execute(text(
                "SELECT @@session.max_execution_time, @@session.lock_wait_timeout"
            )).fetchone()
            self._original = (int(row[0]), int(row[1]))
        except Exception as e:
            logger.warning("[DatabaseConnector] 读取 MySQL 会话期限变量失败（改用客户端检查）: {}",
                           type(e).__name__)
            self._disabled = True

    def _record_pg_original_ms(self):
        """读取开始前（任何 SET LOCAL 之前）经驱动游标读出会话 statement_timeout
        原值（§5.13 第二轮回修）。原值（毫秒，0 表示不限制）参与每批取小。
        读不到时：驱动游标上的失败语句已让事务进入中止状态，回滚掉这条连接的
        事务并停用数据库端期限，只保留原有的客户端期限检查。"""
        cursor = self._conn.connection.driver_connection.cursor()
        try:
            # psycopg2 的 execute 返回 None（不是游标自身），取行必须另调 fetchone
            cursor.execute(
                "SELECT setting::bigint FROM pg_settings WHERE name = 'statement_timeout'"
            )
            row = cursor.fetchone()
            self._pg_original_ms = int(row[0])
        except Exception as e:
            logger.warning("[DatabaseConnector] 读取 PostgreSQL statement_timeout 原值失败"
                           "（改用客户端检查）: {}", type(e).__name__)
            self._conn.connection.driver_connection.rollback()
            self._disabled = True
        finally:
            cursor.close()

    def _set_pg(self, remaining_seconds: float):
        ms = max(1, math.ceil(remaining_seconds * 1000))
        if self._pg_original_ms > 0:
            ms = min(ms, self._pg_original_ms)
        cursor = self._conn.connection.driver_connection.cursor()
        try:
            cursor.execute("SET LOCAL statement_timeout = %s", [ms])
        finally:
            cursor.close()

    def _set_mysql(self, remaining_seconds: float):
        ms = max(1, math.ceil(remaining_seconds * 1000))
        original_ms, original_s = self._original
        if original_ms > 0:  # 0 表示不限制
            ms = min(ms, original_ms)
        s = min(max(1, math.ceil(remaining_seconds)), original_s)
        self._set_mysql_vars(ms, s)

    def _set_mysql_vars(self, ms: int, seconds: int):
        self._conn.execute(text(
            "SET SESSION max_execution_time = :ms, lock_wait_timeout = :s"),
            {"ms": int(ms), "s": int(seconds)})


class DatabaseConnector:
    """远程数据库连接器"""

    # 连接超时（秒）
    CONNECT_TIMEOUT = 10
    ANALYSIS_ROW_LIMIT = 10_000

    def _create_engine(self, config: Dict[str, Any]):
        return create_engine(
            self._build_url(config),
            connect_args={"connect_timeout": self.CONNECT_TIMEOUT},
            pool_pre_ping=True,
        )

    @staticmethod
    def _table(table_name: str, schema: str):
        return table(quoted_name(table_name, True), schema=quoted_name(schema, True))

    def list_table_names(self, config: Dict[str, Any]) -> List[str]:
        engine = self._create_engine(config)
        try:
            with engine.connect() as conn:
                inspector = inspect(conn)
                return inspector.get_table_names(schema=inspector.default_schema_name)
        finally:
            engine.dispose()

    def load_table(self, config: Dict[str, Any], table_name: str,
                   cell_limit: Optional[int] = None,
                   memory_gate: Optional[MemoryGate] = None,
                   batch_rows: Optional[int] = None) -> TableLoadResult:
        """按分析资源边界读取（设计 §5.1 取数分层 / §5.6 准入门禁）。

        不超过 1 万行的小表与现状完全一致（单条探测语句返回）。大表在上限内
        全量精确取回：有单列主键按主键升序键集分批，否则单条语句流式读取；
        超限、超时或可用内存不足时退回前 1 万行取样并带退回原因。加载路径
        不对源表做 COUNT(*)，行数只用廉价估算做预检。

        Args:
            config: 连接配置字典
            table_name: 物理表名
            cell_limit: 有单列主键时的值的个数上限；None 读配置（测试可覆盖）
            memory_gate: 内存门禁；None 用真实 cgroup 门禁（测试/实测可注入）
            batch_rows: 主键分批的批行数；None 按列数自适应（测试可用小值触发多批）
        """
        import pandas as pd

        if cell_limit is None:
            # 配置在调用时读取，不固化为模块常量（§5.11）
            from src.config.settings import settings
            cell_limit = settings.data_analysis.large_table_cell_limit
        gate = memory_gate or MemoryGate()
        started = time.monotonic()
        engine = self._create_engine(config)
        try:
            with connector_slot(config):
                with engine.connect() as conn:
                    inspector = inspect(conn)
                    schema = inspector.default_schema_name
                    target = self._table(table_name, schema)
                    probe = pd.read_sql(
                        select(literal_column("*")).select_from(target)
                        .limit(self.ANALYSIS_ROW_LIMIT + 1), conn)
                    if len(probe) <= self.ANALYSIS_ROW_LIMIT:
                        return self._result(table_name, probe, started, "probe",
                                            truncated=False, reason=None)
                    # 大表：反射列与主键并估算行数，随后关闭探测连接再进入读取路径
                    # （§5.1：不拿空闲事务等锁）
                    sample = probe.iloc[:self.ANALYSIS_ROW_LIMIT]
                    columns_meta = inspector.get_columns(table_name, schema=schema)
                    pk_columns = (
                        (inspector.get_pk_constraint(table_name, schema=schema) or {})
                        .get("constrained_columns") or []
                    )
                    ncols = len(columns_meta)
                    estimate = self._estimate_row_count(conn, target, schema)
                single_pk = len(pk_columns) == 1 and pk_columns[0] in {c["name"] for c in columns_meta}
                if single_pk:
                    # NUMERIC/DECIMAL 主键读取经 coerce_float 会转 float，主键超过
                    # 2^53（如 19 位 NUMBER ID）相邻键塌缩，键集分批会静默丢行/重复：
                    # 按无单列主键处理，走单条语句路径（沿用更严的 400 万值上限）
                    pk_meta = next(c for c in columns_meta if c["name"] == pk_columns[0])
                    if isinstance(pk_meta["type"], Numeric):
                        single_pk = False
                path = "pk" if single_pk else "single"
                max_rows = self._max_rows(ncols, single_pk, cell_limit)
                # 估算预检（与上限同单位——值的个数）：明显超限不再读表（§5.1）。
                # 该预检不依赖内存，留在大表锁外
                if estimate >= 0 and estimate * ncols > max_rows * ncols * ESTIMATE_MARGIN:
                    return self._result(table_name, sample, started, path,
                                        truncated=True, reason="over_limit")
                # 进程内大表锁：大表读取同一时刻只做一个（§5.6，锁序：连接器锁 → 大表锁）
                with big_table_slot():
                    deadline = time.monotonic() + BIG_READ_TIMEOUT_SECONDS
                    # 内存整体预检在大表锁内做（§5.6 读取前）：预检期间可能有其他
                    # 执行体的大表读取在占内存，锁外判断会把排队中的读取误判为
                    # 内存不足退回
                    if estimate >= 0 and not gate.sufficient(estimate * ncols):
                        return self._result(table_name, sample, started, path,
                                            truncated=True, reason="insufficient_memory")
                    # 整个读取在同一连接同一事务内：REPEATABLE READ 下各批看到同一
                    # 份数据（PostgreSQL 默认 READ COMMITTED 会看到分批间变化；
                    # MySQL 默认已是 REPEATABLE READ，显式设置无害）；yield_per 让
                    # 各批经服务端游标按块读取，不做整批 fetchall
                    with engine.connect().execution_options(
                            isolation_level="REPEATABLE READ",
                            yield_per=STREAM_CHUNK_ROWS) as read_conn:
                        db_deadline = _DbReadDeadline(read_conn)
                        try:
                            if single_pk:
                                frame, reason = self._read_pk_batches(
                                    read_conn, target, columns_meta, pk_columns[0],
                                    max_rows, deadline, gate, db_deadline, batch_rows)
                            else:
                                frame, reason = self._read_single_pass(
                                    read_conn, target, columns_meta, max_rows, deadline,
                                    gate, db_deadline)
                        finally:
                            db_deadline.restore()
                if reason is not None:
                    return self._result(table_name, sample, started, path,
                                        truncated=True, reason=reason)
                return self._result(table_name, frame, started, path,
                                    truncated=False, reason=None)
        finally:
            engine.dispose()

    def _result(self, table_name: str, frame, started: float, path: str,
                truncated: bool, reason: Optional[str]) -> TableLoadResult:
        """组装结果并打一条信息日志（表名/行数/列数/路径/耗时/退回原因，不含连接信息）。"""
        elapsed = time.monotonic() - started
        logger.info(
            "[DatabaseConnector] 表 {} 读取: {} 行 × {} 列, 路径={}, 耗时={:.2f}s{}",
            table_name, len(frame), len(frame.columns), path, elapsed,
            f", 退回原因={reason}" if reason else "",
        )
        return TableLoadResult(frame=frame, truncated=truncated, fallback_reason=reason,
                               elapsed_seconds=elapsed, path=path)

    @staticmethod
    def _batch_rows(ncols: int) -> int:
        """批行数按列数自适应：每批约 120 万个值，限定 1 万到 10 万行（§5.1）。"""
        return min(100_000, max(10_000, BATCH_CELL_BUDGET // max(ncols, 1)))

    @staticmethod
    def _max_rows(ncols: int, single_pk: bool, cell_limit: int) -> int:
        """行上限按值的个数折算：有单列主键用配置上限，否则用更严的无主键上限。"""
        return (cell_limit if single_pk else NO_PK_CELL_LIMIT) // max(ncols, 1)

    def _read_pk_batches(self, conn, target, columns_meta: List[Dict], pk_name: str,
                         max_rows: int, deadline: float, gate: MemoryGate,
                         db_deadline: "_DbReadDeadline",
                         batch_rows: Optional[int] = None):
        """按主键升序键集分批读全表（§5.1）。返回 (frame, 退回原因)，取尽原因为 None。"""
        names = [c["name"] for c in columns_meta]
        ncols = len(names)
        pk_index = names.index(pk_name)
        pk_col = Column(quoted_name(pk_name, True), columns_meta[pk_index]["type"])
        step = batch_rows if batch_rows is not None else self._batch_rows(ncols)
        frames = []
        fetched = 0
        cursor = None
        while True:
            # 每批前检查总时限与内存（已取值个数 + 本批值个数）
            if time.monotonic() >= deadline:
                return None, "timeout"
            n = min(step, max_rows - fetched + 1)
            if not gate.sufficient((fetched + n) * ncols):
                return None, "insufficient_memory"
            stmt = select(literal_column("*")).select_from(target).order_by(pk_col.asc()).limit(n)
            params = None
            if cursor is not None:
                stmt = stmt.where(pk_col > bindparam("pk_cursor"))
                params = {"pk_cursor": cursor}
            got, fetched, cursor, reason = self._consume_chunks(
                conn, stmt, params, names, ncols, max_rows, deadline, gate,
                db_deadline, frames, fetched, pk_index=pk_index)
            if reason is not None:
                return None, reason
            if got == 0:
                break  # 0 行即取尽：全表精确
            if got < n:
                break  # 不足一批：已到表尾
        return self._merge_frames(frames, names), None

    def _read_single_pass(self, conn, target, columns_meta: List[Dict],
                          max_rows: int, deadline: float, gate: MemoryGate,
                          db_deadline: "_DbReadDeadline"):
        """无单列主键：单条语句 LIMIT max_rows + 1，服务端游标流式分块读取（§5.1）。"""
        names = [c["name"] for c in columns_meta]
        ncols = len(names)
        stmt = select(literal_column("*")).select_from(target).limit(max_rows + 1)
        frames = []
        _, _, _, reason = self._consume_chunks(
            conn, stmt, None, names, ncols, max_rows, deadline, gate,
            db_deadline, frames, 0)
        if reason is not None:
            return None, reason
        return self._merge_frames(frames, names), None

    @staticmethod
    def _merge_frames(frames, names):
        """合并块帧；0 行（探测后表被清空）返回带列名的空表。分块独立推断类型：
        前块全 NULL 的列被推成 object 而整表读取是数值/时间类型，合并后做一次
        类型归一（集成测试对照 dtype 验证）。"""
        import pandas as pd

        if not frames:
            return pd.DataFrame(columns=names)
        frame = frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)
        return frame.infer_objects()

    def _consume_chunks(self, conn, stmt, params, names: List[str], ncols: int,
                        max_rows: int, deadline: float, gate: MemoryGate,
                        db_deadline: "_DbReadDeadline",
                        frames: List, fetched: int, pk_index: Optional[int] = None):
        """用 pandas 分块读取一条语句（§5.1）：coerce_float 与带时区 UTC 化均与
        pd.read_sql 同口径；块间检查时限与内存，累计超上限即退回。

        语句发出前把剩余期限交给数据库端（§5.13 P2-4）：交给数据库的是
        「deadline - time.monotonic()」，总时限不因分批重置。返回 (本语句读取
        行数, 累计行数, 游标原始值, 退回原因)；原因非 None 时 frames 可能已
        部分追加，由调用方丢弃。pandas 会把执行阶段的 SQLAlchemyError 包成
        DatabaseError（cause 链），这里还原原始异常再抛，保证加载失败按
        连接类/非连接类分类（§5.5）不变；还原出的异常属于期限取消类且此刻已到
        读取期限时按读取超时退回（语句在库端等锁/执行被数据库端取消）。
        流式读取的取数阶段被数据库端取消时异常不经 pandas 包装，直接以
        SQLAlchemy 异常抛出（§5.13 第二轮回修）：属于期限取消类且此刻已到读取
        期限时同样按读取超时退回；期限之前出现的（客户自己更短的时限）与
        非期限类错误原样抛出，上层分类不变。
        """
        import pandas as pd

        db_deadline.apply(deadline - time.monotonic())
        got = 0
        cursor_value = None
        try:
            for chunk in pd.read_sql_query(stmt, conn, params=params,
                                           chunksize=STREAM_CHUNK_ROWS):
                if chunk.empty:
                    continue  # 0 行结果的空表（全 object）不入 frames
                frames.append(chunk)
                got += len(chunk)
                fetched += len(chunk)
                if pk_index is not None:
                    cursor_value = self._to_cursor_value(chunk.iat[-1, pk_index])
                if fetched > max_rows:
                    return got, fetched, cursor_value, "over_limit"
                if time.monotonic() >= deadline:
                    return got, fetched, cursor_value, "timeout"
                if not gate.sufficient((fetched + STREAM_CHUNK_ROWS) * ncols):
                    return got, fetched, cursor_value, "insufficient_memory"
        except pd.errors.DatabaseError as e:
            cause = e.__cause__
            if cause is not None and _is_deadline_error(cause) \
                    and time.monotonic() >= deadline:
                return got, fetched, cursor_value, "timeout"
            raise cause from cause
        except DBAPIError as e:
            if _is_deadline_error(e) and time.monotonic() >= deadline:
                return got, fetched, cursor_value, "timeout"
            raise
        return got, fetched, cursor_value, None

    @staticmethod
    def _to_cursor_value(value):
        """游标值转 Python 原生类型（§5.1）：numpy 标量转原生，驱动原生类型保持。"""
        import numpy as np
        import pandas as pd

        if value is None:
            return None
        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.floating):
            return float(value)
        if isinstance(value, np.bool_):
            return bool(value)
        if isinstance(value, np.datetime64):
            return pd.Timestamp(value).to_pydatetime(warn=False)
        if isinstance(value, np.str_):
            return str(value)
        if isinstance(value, (np.bytes_, memoryview, bytearray)):
            return bytes(value)
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime(warn=False)
        if isinstance(value, pd.Timedelta):
            return value.to_pytimedelta()
        # Decimal/date/datetime/str/bytes/UUID 等驱动原生类型保持
        return value

    @staticmethod
    def _reltuples(conn, target) -> Optional[int]:
        """pg_class.reltuples 行数估算（PostgreSQL 系统目录），取不到返回 None。"""
        result = conn.execute(
            text(
                "SELECT c.reltuples::bigint FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relname = :table_name AND n.nspname = :schema"
            ),
            {"table_name": target.name, "schema": target.schema},
        )
        row = result.fetchone()
        if row and row[0] is not None and row[0] >= 0:
            return int(row[0])
        return None

    def _get_row_count(self, conn, target) -> int:
        """获取表的行数估算"""
        try:
            if conn.dialect.name == "postgresql":
                # 使用 pg_class 估算（快，不扫描全表）
                estimate = self._reltuples(conn, target)
                if estimate is not None:
                    return estimate

            # fallback: COUNT(*)
            with conn.begin_nested():
                return conn.scalar(select(func.count()).select_from(target))
        except Exception:
            return -1

    def _estimate_row_count(self, conn, target, schema: str) -> int:
        """廉价行数估算（§5.1）：取不到返回 -1，绝不回退 COUNT(*)。

        PostgreSQL 沿用 pg_class.reltuples（系统目录）；MySQL 读
        information_schema.TABLES.TABLE_ROWS（InnoDB 内存统计的估算值）；
        其他方言返回 -1。估算只用于明显超限与内存的整体预检，路由以探测
        结果为准（估算偏小由读取过程中的上限兜住）。
        """
        try:
            dialect = conn.dialect.name
            if dialect == "postgresql":
                estimate = self._reltuples(conn, target)
                return estimate if estimate is not None else -1
            if dialect == "mysql":
                tables_meta = Table("TABLES", MetaData(), schema="information_schema",
                                    autoload_with=conn)
                row = conn.execute(
                    select(tables_meta.c.TABLE_ROWS).where(
                        tables_meta.c.TABLE_SCHEMA == schema,
                        tables_meta.c.TABLE_NAME == target.name,
                    )
                ).fetchone()
                if row and row[0] is not None and row[0] >= 0:
                    return int(row[0])
                return -1
            return -1
        except Exception as e:
            logger.debug("表 {} 行数估算失败（按未知处理）: {}", target.name, type(e).__name__)
            return -1

    def test_connection(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        测试数据库连接。

        Args:
            config: {
                db_type, host, port, database_name, username, password
            }

        Returns:
            {"success": True/False, "version": "...", "error": "..."}
        """
        engine = None
        try:
            engine = self._create_engine(config)
            with engine.connect() as conn:
                result = conn.execute(text("SELECT version()"))
                version_info = result.scalar()
                return {"success": True, "version": str(version_info)}
        except Exception as e:
            logger.warning("数据库连接测试失败: {}", type(e).__name__)
            return {"success": False, "error": "无法连接数据库，请检查地址、端口、数据库名称、账号权限和网络"}
        finally:
            if engine:
                engine.dispose()

    def list_tables(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        列出远程数据库的所有表及其列信息。

        Args:
            config: 连接配置字典

        Returns:
            [{"table_name": str, "row_count": int, "comment": str,
              "columns": [{"name": str, "type": str}]}]
        """
        engine = None
        try:
            engine = self._create_engine(config)
            results = []
            with engine.connect() as conn:
                inspector = inspect(conn)
                schema = inspector.default_schema_name
                for table_name in inspector.get_table_names(schema=schema):
                    # 获取列信息
                    columns_info = inspector.get_columns(table_name, schema=schema)
                    columns = [
                        {"name": col["name"], "type": str(col["type"])}
                        for col in columns_info
                    ]

                    # 获取行数估算
                    row_count = self._get_row_count(conn, self._table(table_name, schema))

                    results.append({
                        "table_name": table_name,
                        "row_count": row_count,
                        "comment": self._get_table_comment(inspector, table_name, schema),
                        "columns": columns,
                    })

            return results
        finally:
            if engine:
                engine.dispose()

    def _get_table_comment(self, inspector, table_name: str, schema: str) -> str:
        """读取表注释（COMMENT），取不到不影响列表"""
        try:
            return inspector.get_table_comment(table_name, schema=schema).get("text") or ""
        except Exception as e:
            logger.debug("读取表 {} 注释失败（方言不支持或无权限）: {}", table_name, type(e).__name__)
            return ""

    def get_table_ddl(
        self, config: Dict[str, Any], table_name: str
    ) -> str:
        """
        获取远程表的 DDL（CREATE TABLE 语句）。

        Args:
            config: 连接配置字典
            table_name: 表名

        Returns:
            DDL 字符串
        """
        engine = None
        try:
            engine = self._create_engine(config)
            db_type = config["db_type"]

            with engine.connect() as conn:
                if db_type == "postgresql":
                    result = conn.execute(
                        text(
                            "SELECT pg_get_tabledef(CAST(:t AS text))"
                        ),
                        {"t": table_name},
                    )
                    row = result.fetchone()
                    if row:
                        return str(row[0])

                elif db_type == "mysql":
                    result = conn.execute(
                        text("SHOW CREATE TABLE :t"),
                        {"t": table_name},
                    )
                    row = result.fetchone()
                    if row:
                        return str(row[1])  # 第二列是 CREATE TABLE 语句

                # 通用 fallback: 用 inspector 构建
                return self._build_ddl_from_inspector(engine, table_name)

        except Exception as e:
            logger.warning(f"获取 DDL 失败，使用 inspector 构建: {e}")
            try:
                return self._build_ddl_from_inspector(engine, table_name)
            except Exception as e2:
                logger.error(f"构建 DDL 也失败: {e2}")
                return f"-- 无法获取 {table_name} 的 DDL: {e}"
        finally:
            if engine:
                engine.dispose()

    def get_table_sample(
        self, config: Dict[str, Any], table_name: str, limit: int = 20
    ) -> Dict[str, Any]:
        """
        获取远程表的采样数据。

        Args:
            config: 连接配置字典
            table_name: 表名
            limit: 采样行数

        Returns:
            {"columns": [{"name": str, "type": str, "comment": str,
                          "is_primary_key": bool, "is_foreign_key": bool}],
             "sample_data": List[List], "rows": int, "table_comment": str}
        """
        engine = None
        try:
            engine = self._create_engine(config)
            with engine.connect() as conn:
                inspector = inspect(conn)
                schema = inspector.default_schema_name
                target = self._table(table_name, schema)
                columns_info = inspector.get_columns(table_name, schema=schema)
                # 主外键约束按列名集合展开成逐列标记（供审核页删除字段保护）
                pk_columns = set(
                    (inspector.get_pk_constraint(table_name, schema=schema) or {}).get("constrained_columns") or []
                )
                fk_columns = set()
                for fk in inspector.get_foreign_keys(table_name, schema=schema) or []:
                    fk_columns.update(fk.get("constrained_columns") or [])
                columns = [
                    {
                        "name": col["name"],
                        "type": str(col["type"]),
                        "comment": col.get("comment") or "",
                        "is_primary_key": col["name"] in pk_columns,
                        "is_foreign_key": col["name"] in fk_columns,
                    }
                    for col in columns_info
                ]
                result = conn.execute(select(literal_column("*")).select_from(target).limit(limit))
                rows = result.fetchall()
                sample_data = []
                for row in rows:
                    sample_data.append([self._clean_value(v) for v in row])

                # 行数
                row_count = self._get_row_count(conn, target)
                table_comment = self._get_table_comment(inspector, table_name, schema)

            return {
                "columns": columns,
                "sample_data": sample_data,
                "rows": row_count,
                "table_comment": table_comment,
            }
        finally:
            if engine:
                engine.dispose()

    def _build_url(self, config: Dict[str, Any]) -> URL:
        """构建 SQLAlchemy 连接 URL"""
        db_type = config["db_type"]
        host = config.get("host", "localhost")
        port = config.get("port")
        database = config.get("database_name", "")
        username = config.get("username", "")
        password = config.get("password", "")

        if db_type == "postgresql":
            default_port = 5432
            driver = "postgresql+psycopg2"
        elif db_type == "mysql":
            default_port = 3306
            driver = "mysql+pymysql"
        else:
            raise ValueError(f"不支持的数据库类型: {db_type}")

        return URL.create(driver, username=username, password=password, host=host,
                          port=port or default_port, database=database)

    def _build_ddl_from_inspector(self, engine, table_name: str) -> str:
        """用 SQLAlchemy inspector 构建 CREATE TABLE DDL"""
        inspector = inspect(engine)
        columns_info = inspector.get_columns(table_name)
        pk_info = inspector.get_pk_constraint(table_name)

        pk_columns = pk_info.get("constrained_columns", []) if pk_info else []

        lines = [f"CREATE TABLE {table_name} ("]
        col_lines = []
        for col in columns_info:
            col_def = f"  {col['name']} {col['type']}"
            if col.get("primary_key") or col["name"] in pk_columns:
                col_def += " PRIMARY KEY"
            if not col.get("nullable", True):
                col_def += " NOT NULL"
            col_lines.append(col_def)

        lines.append(",\n".join(col_lines))
        lines.append(");")
        return "\n".join(lines)

    @staticmethod
    def _clean_value(value) -> Any:
        """清洗值为 JSON 可序列化格式"""
        if value is None:
            return None
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value
