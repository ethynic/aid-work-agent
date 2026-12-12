"""大表取数 Phase 3 独立验证（真实 PostgreSQL / MySQL）。

补独立测试盲区：smart 路径端到端精确性、分批读取的事务快照一致性、
取到首块后的超时退回与同进程恢复、读取中连接被断开的连接类文案、
估算驱动与读取驱动两种超限退回、复合主键单条路径、MySQL information_schema 估算。
复用 test_data_analysis_relational 的 fixture 与工具函数。
"""

import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import warnings

import pandas as pd
import pytest
from sqlalchemy import create_engine as sa_create_engine
from sqlalchemy import event, text

from src.services.data_analysis import db_connector
from src.services.data_analysis.db_connector import (
    DatabaseConnector,
    big_table_slot,
    connector_slot,
)
from src.tools.data_analysis.analysis_agent import (
    AnalysisAgent,
    fetch_table_metadata_from_db,
)
from src.tools.data_analysis.data_analyzer import DataAnalyzer

from tests.integration.test_data_analysis_relational import (  # noqa: F401
    _assert_same_rows,
    _db_document,
    _query,
    _read_full,
    portal,
    source_config,
)
from tests.integration.test_data_analysis_relational import _counting_connector

pytestmark = pytest.mark.integration

BIG_ROWS = 12001


@pytest.fixture(scope="module", autouse=True)
def _drop_mysql_sample_tables():
    """模块结束时删除本文件在共享 MySQL 库创建的两张样例表。

    共享库 `aid_relational_test` 没有本轮专属 schema，`sales_big` / `comp_pk`
    由本文件按需自建；不删除会让 test_data_analysis_relational 的「连接器列出
    的表集合精确等于样例表集合」断言在同容器重跑或按文件名字母序入口下失败。
    仅在 MySQL 模式清理；清理阶段连不上或出错只记警告，不影响测试会话本身。
    """
    yield
    if os.getenv("AID_TEST_RELATIONAL_MYSQL") != "1":
        return
    try:
        import pymysql

        conn = pymysql.connect(host="127.0.0.1", port=3306, user="root",
                               password="", database="aid_relational_test")
        try:
            with conn.cursor() as cur:
                for table_name in ("sales_big", "comp_pk"):
                    cur.execute(f"DROP TABLE IF EXISTS `{table_name}`")
            conn.commit()
        finally:
            conn.close()
    except Exception as error:  # 清理失败不改变测试结果
        warnings.warn(f"MySQL 样例表清理失败（不影响测试结果）：{error}")


# ==================== 样例表装配 ====================

def _mysql_ensure_table(table_name, create_sql, fill_sql, expected_rows):
    """MySQL 无本轮专属 schema：按手册容器口径用 root 空口令确保样例表存在。"""
    import pymysql

    conn = pymysql.connect(host="127.0.0.1", port=3306, user="root",
                           password="", database="aid_relational_test")
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION cte_max_recursion_depth = 30000")
            cur.execute("SHOW TABLES LIKE %s", (table_name,))
            if cur.fetchone() is None:
                cur.execute(create_sql)
            cur.execute(f"SELECT COUNT(*) FROM `{table_name}`")
            if cur.fetchone()[0] < expected_rows:
                cur.execute(fill_sql)
        conn.commit()
    finally:
        conn.close()


def _pg_ensure_table(source_config, table_name, ddl, fill_sql, fill_params=()):
    """本轮专属 schema 里建表并授权（fixture 只授权 fixture 自建的表）。"""
    from psycopg2 import sql

    schema = source_config["username"]
    _query(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(
        sql.Identifier(schema), sql.Identifier(table_name)))
    _query(sql.SQL(ddl).format(qualified=sql.Identifier(schema, table_name)))
    if fill_sql:
        _query(sql.SQL(fill_sql).format(qualified=sql.Identifier(schema, table_name)),
               fill_params)
    _query(sql.SQL("GRANT SELECT ON {}.{} TO {}").format(
        sql.Identifier(schema), sql.Identifier(table_name), sql.Identifier(schema)))


SALES_BIG_DDL = (
    "CREATE TABLE {qualified} ("
    " id BIGINT PRIMARY KEY, region VARCHAR(16), amount NUMERIC(12,2))"
)
SALES_BIG_FILL = (
    "INSERT INTO {qualified} SELECT g, 'r' || (g %% 4), ((g %% 40) * 0.25)::numeric"
    " FROM generate_series(1, %s) s(g)"
)
SALES_BIG_DDL_MYSQL = (
    "CREATE TABLE sales_big ("
    " id BIGINT PRIMARY KEY, region VARCHAR(16), amount DECIMAL(12,2))"
)
SALES_BIG_FILL_MYSQL = (
    "INSERT INTO sales_big (id, region, amount) WITH RECURSIVE seq AS "
    " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 12001) "
    " SELECT g, CONCAT('r', g % 4), (g % 40) * 0.25 FROM seq"
)


def _ensure_sales_big(source_config):
    if source_config["db_type"] == "mysql":
        _mysql_ensure_table("sales_big", SALES_BIG_DDL_MYSQL, SALES_BIG_FILL_MYSQL, BIG_ROWS)
        return
    _pg_ensure_table(source_config, "sales_big", SALES_BIG_DDL, SALES_BIG_FILL,
                     (BIG_ROWS,))


def _register_sales_big(source_config, portal, tmp_path, monkeypatch):
    """注册 sales_big 并返回 (client, auth, doc_id, tenant)。"""
    client, actors = portal
    (tenant, auth), (_other, _other_auth) = actors
    key = client.post("connectors", headers=auth,
                      json={**source_config, "name": "独立验证连接器"}).json()["connector"]["id"]
    schemas = client.post(f"connectors/{key}/import", headers=auth,
                          json={"table_names": ["sales_big"]}).json()["schemas"]
    doc_id = client.post("schemas", headers=auth, json=schemas[0]).json()["doc_id"]
    monkeypatch.setattr(
        "src.tools.data_analysis.analysis_agent.schedule_persist", lambda *_: None)
    return client, auth, str(doc_id), tenant


# ==================== B1 端到端精确性（smart 真实路径） ====================

@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_smart_path_aggregate_matches_full_table_sql(
        source_config, portal, tmp_path, monkeypatch):
    """超 1 万行的表经自动选表、延迟加载、聚合的真实路径：汇总值与全表 SQL 一致，
    加载成功不带 data_scope。"""
    from src.tools.data_analysis.smart_analysis_tool import SmartDataAnalysisTool

    _ensure_sales_big(source_config)
    client, auth, doc_id, tenant = _register_sales_big(
        source_config, portal, tmp_path, monkeypatch)

    analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
    selected = await SmartDataAnalysisTool._batch_select_and_load(
        analyzer, "按区域统计 sales_big 的销售额", tenant, None, "main")
    assert doc_id in {str(m["table_id"]) for m in selected}, selected
    # 自动选表只登记元数据：开局未物理加载
    assert doc_id not in analyzer._tables

    lazy_ids = {str(m["table_id"]) for m in selected
                if (m.get("source") or {}).get("type") == "database"}
    metas = [fetch_table_metadata_from_db(doc_id, tenant, None, "main")]
    assert all(metas)
    responses = [
        {"content": "", "tool_calls": [{"id": "c1", "name": "aggregate",
         "arguments": {"source": doc_id, "group_by": ["region"],
                       "aggregations": [
                           {"column": "amount", "function": "sum", "alias": "total"},
                           {"column": "amount", "function": "count", "alias": "cnt"}],
                       "output_var": "region_totals"}}]},
        {"content": "按区域统计完成"},
    ]
    gateway = SimpleNamespace(chat_with_tools=AsyncMock(side_effect=responses),
                              get_model_name=lambda: "test", get_provider_name=lambda: "test")
    agent = AnalysisAgent(gateway, analyzer, "t3-prec", metas, tenant,
                          agent_id="main", lazy_table_ids=lazy_ids)
    result = await agent.run("按区域统计 sales_big 的销售额")

    assert result["success"] is True, result.get("error")
    assert result["analysis_meta"]["iterations"] == 2
    assert set(result["analysis_meta"]["tables_used"]) == {doc_id}
    # 全量精确读取：无 data_scope 说明
    assert not result.get("data_scopes")
    assert "data_scope_note" not in result
    assert analyzer.table_rows(doc_id) == BIG_ROWS
    assert "data_scope" not in analyzer._table_meta[doc_id]

    # 聚合值与测试侧直接对全表执行的 SQL 一致
    agg = analyzer._resolve_source("region_totals")
    connector = DatabaseConnector()
    engine = connector._create_engine(source_config)
    try:
        with engine.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier("sales_big")
            rows = conn.execute(text(
                f"SELECT region, COUNT(*), SUM(amount) FROM {quoted} GROUP BY region"))
            expected = {row[0]: (row[1], float(row[2])) for row in rows}
    finally:
        engine.dispose()
    got = {row.region: (row.cnt, float(row.total)) for row in agg.itertuples(index=False)}
    assert set(got) == set(expected)
    for region, (count, total) in expected.items():
        assert got[region][0] == count, region
        assert abs(got[region][1] - total) < 1e-6, region


# ==================== B3 分批读取的同一事务快照 ====================

@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_keyset_batches_read_one_snapshot(source_config, monkeypatch):
    """第一批之后从另一个连接插入并提交：REPEATABLE READ 下最终取回与开局
    一致，不重不漏（PostgreSQL READ COMMITTED 会看到分批间变化，这里验证
    实现显式设置的隔离级别生效）。"""
    from psycopg2 import sql

    schema = source_config["username"]
    _pg_ensure_table(
        source_config, "snap_orders",
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER, hole INTEGER)",
        "INSERT INTO {qualified} SELECT g, g %% 97,"
        " CASE WHEN g <= 12000 THEN NULL ELSE g END"
        " FROM generate_series(1, 25001) s(g)")

    connector, statements, engine = _counting_connector(monkeypatch, source_config)
    # 全表开局快照（读取开始前的基准）
    baseline = _read_full(connector, source_config, "snap_orders")

    order_by_statements = []

    def hook(conn, cursor, statement, parameters, context, executemany):
        # 第 2 条批语句（ORDER BY + LIMIT）= 第 2 批即将开始：
        # 此刻从另一个连接插入并提交新行（反射语句有 ORDER BY 无 LIMIT，探测语句有 LIMIT 无 ORDER BY，均不误触）
        if "ORDER BY" in statement and "LIMIT" in statement:
            order_by_statements.append(statement)
            if len(order_by_statements) == 2:
                _query(sql.SQL(
                    "INSERT INTO {}.snap_orders SELECT g, g, g FROM"
                    " generate_series(26001, 26100) s(g)").format(sql.Identifier(schema)))

    event.listen(engine, "before_cursor_execute", hook)
    try:
        result = connector.load_table(source_config, "snap_orders",
                                      cell_limit=10_000_000, batch_rows=8_000)
    finally:
        engine.dispose()

    assert result.truncated is False and result.fallback_reason is None
    frame = result.frame
    assert len(frame) == 25001, len(frame)
    # 与读取开始前的基准逐行一致：批次之间插入的行既没有被读到（快照隔离），
    # 原有行也没有重复或丢失（键集分批正确性）
    _assert_same_rows(frame, baseline)
    assert len(order_by_statements) >= 4  # 确实发生了多批


# ==================== B5 取到首块后的超时退回 + 同进程恢复 ====================

class _SwitchClock:
    """开关式时钟：翻转前返回 0，翻转后恒返回 1000。

    由语义事件（读取语句执行完）翻转，不按调用次序脚本化读数；恒值时钟下
    deadline 与 started 同步前移，随后的加载不会误超时。
    """

    def __init__(self):
        self.flipped = False

    def monotonic(self):
        return 1000.0 if self.flipped else 0.0


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.parametrize("table_name,big_rows",
                         [("pk_big", 25001), ("limit_over", 10001)],
                         ids=["pk-path", "no-pk-path"])
def test_timeout_after_first_chunk_returns_sample_then_recovers(
        source_config, table_name, big_rows, monkeypatch):
    """读取语句执行完即把时钟翻到超时之后（替换 db_connector.time 的时钟，
    由语义事件翻转、不数调用次数）：无异常返回取样（10000 行）与 timeout，
    主键路径第二批语句不再发出；同进程随后的加载正常取回全表。主键分批与
    无主键单条两条路径都验证。"""
    connector, statements, engine = _counting_connector(monkeypatch, source_config)
    clock = _SwitchClock()
    limit_statements = []

    def flip_after_read(conn, cursor, statement, parameters, context, executemany):
        # 探测语句是第 1 条带 LIMIT 的语句，读取语句是第 2 条（主键路径带
        # ORDER BY，无主键路径不带）：读取语句执行完即翻转时钟。不依赖语句
        # 里的具体数字，实现内部读时钟的次序变化不会影响本测试。
        if "LIMIT" in statement:
            limit_statements.append(statement)
            if len(limit_statements) == 2:
                clock.flipped = True

    event.listen(engine, "after_cursor_execute", flip_after_read)
    monkeypatch.setattr("src.services.data_analysis.db_connector.time",
                        SimpleNamespace(monotonic=clock.monotonic))
    try:
        result = connector.load_table(source_config, table_name,
                                      cell_limit=10_000_000, batch_rows=8_000)
    finally:
        engine.dispose()
    assert result.truncated is True
    assert result.fallback_reason == "timeout"
    assert len(result.frame) == 10_000
    if table_name == "pk_big":
        # 超时发生在首块之后：第二批语句没有发出（带 ORDER BY 且带 LIMIT 的
        # 语句只有读取批 1 这 1 条）
        assert len([s for s in statements
                    if "ORDER BY" in s and "LIMIT" in s]) == 1

    # 同进程随后（恒值 1000 的时钟，deadline 同步前移不会超时）加载正常
    recovered = connector.load_table(source_config, table_name,
                                     cell_limit=10_000_000, batch_rows=8_000)
    assert recovered.truncated is False and recovered.fallback_reason is None
    assert len(recovered.frame) == big_rows


# ==================== B6 读取中连接被断开 → 连接类文案 ====================

@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
@pytest.mark.asyncio
async def test_pg_terminate_backend_mid_read_reports_connection_failure(
        source_config, portal, tmp_path, monkeypatch):
    """第一批之后 pg_terminate_backend 断开读取连接：pandas 包装的异常被还原
    后按第二阶段口径归为连接类，最终文案是「数据库无法连接，暂时无法分析」，
    不是「数据表无法读取」。"""
    from psycopg2 import sql

    schema = source_config["username"]
    _pg_ensure_table(
        source_config, "kill_orders",
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER)",
        "INSERT INTO {qualified} SELECT g, g FROM generate_series(1, 25001) s(g)")

    client, actors = portal
    (tenant, auth), (_other, _other_auth) = actors
    key = client.post("connectors", headers=auth,
                      json={**source_config, "name": "断连验证连接器"}).json()["connector"]["id"]
    doc_id = str(_db_document(tenant, "杀连接表", key, "kill_orders",
                              [{"name": "id"}, {"name": "val"}]))

    connector = DatabaseConnector()
    engine = connector._create_engine(source_config)
    order_bys = []

    def hook(conn, cursor, statement, parameters, context, executemany):
        if "ORDER BY" in statement:
            order_bys.append(statement)
            if len(order_bys) == 2:
                # 第 2 批即将开始：断开本角色的其他后端（读取连接）
                _query(sql.SQL(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND usename = %s"
                    " AND pid <> pg_backend_pid()"), (schema,))

    event.listen(engine, "before_cursor_execute", hook)
    monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: engine)
    monkeypatch.setattr(
        "src.tools.data_analysis.analysis_agent.schedule_persist", lambda *_: None)

    meta = fetch_table_metadata_from_db(doc_id, tenant, None, "main")
    assert meta
    gateway = SimpleNamespace(chat_with_tools=AsyncMock(side_effect=[
        {"content": "", "tool_calls": [{"id": "c1", "name": "describe",
                                        "arguments": {"source": doc_id}}]},
    ]), get_model_name=lambda: "test", get_provider_name=lambda: "test")
    analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
    agent = AnalysisAgent(gateway, analyzer, "t3-kill", [meta], tenant,
                          agent_id="main", lazy_table_ids={doc_id})
    try:
        result = await agent.run("描述这张表")
    finally:
        engine.dispose()

    assert result["success"] is False
    assert result["error"] == "数据库无法连接，暂时无法分析", result.get("error")
    assert "无法读取" not in result["error"]
    assert len(order_bys) >= 2  # 断开确实发生在第 2 批


# ==================== B7 估算驱动 / 读取驱动两种超限退回 ====================

@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
@pytest.mark.asyncio
async def test_estimate_driven_over_limit_skips_read(source_config, tmp_path,
                                                     monkeypatch):
    """已 ANALYZE 的表压小上限：估算 × 列数 > 上限 × 1.5 → 不发读取语句直接退回。"""
    _pg_ensure_table(
        source_config, "est_over",
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER)",
        "INSERT INTO {qualified} SELECT g, g FROM generate_series(1, 25001) s(g)")
    from psycopg2 import sql
    schema = source_config["username"]
    _query(sql.SQL("ANALYZE {}.est_over").format(sql.Identifier(schema)))

    connector, statements, engine = _counting_connector(monkeypatch, source_config)
    try:
        # 2 列 × 25001 行 > 15000 行上限 × 1.5
        result = connector.load_table(source_config, "est_over", cell_limit=30_000)
    finally:
        engine.dispose()
    assert result.truncated is True
    assert result.fallback_reason == "over_limit"
    assert len(result.frame) == 10_000
    assert result.path == "pk"
    # 没有任何读取语句（探测与反射之外的语句均无 LIMIT）
    assert [s for s in statements if "LIMIT" in s] and len([s for s in statements if "LIMIT" in s]) == 1

    # 全流程：data_scope 带 reason
    monkeypatch.setattr(
        "src.tools.data_analysis.data_analyzer.get_connector_config",
        lambda connector_id, tenant_id: dict(source_config))
    from src.config.settings import settings
    monkeypatch.setattr(settings.data_analysis, "large_table_cell_limit", 30_000)
    analyzer = DataAnalyzer(tenant_id="t", workspace_dir=str(tmp_path))
    big_id = await analyzer.load_table({
        "table_id": "doc_est", "table_name": "est_over",
        "source": {"type": "database", "connector_id": "c_est",
                   "db_table_name": "est_over", "owner_tenant_id": "t"},
    })
    scope = analyzer._table_meta[big_id]["data_scope"]
    assert scope["reason"] == "over_limit"


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_read_driven_over_limit_with_stale_small_estimate(source_config):
    """估算明显偏小（ANALYZE 后又插入大量行并关闭该表自动清理与分析）：预检放行，
    读取过程累计超上限 → 读取驱动退回 over_limit。"""
    from psycopg2 import sql
    schema = source_config["username"]
    _pg_ensure_table(
        source_config, "read_over",
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER)",
        "INSERT INTO {qualified} SELECT g, g FROM generate_series(1, 100) s(g)")
    _query(sql.SQL("ALTER TABLE {}.read_over SET (autovacuum_enabled = false)").format(
        sql.Identifier(schema)))
    _query(sql.SQL("ANALYZE {}.read_over").format(sql.Identifier(schema)))
    _query(sql.SQL(
        "INSERT INTO {}.read_over SELECT g, g FROM generate_series(101, 25001) s(g)"
    ).format(sql.Identifier(schema)))

    connector = DatabaseConnector()
    engine = connector._create_engine(source_config)
    try:
        with engine.connect() as conn:
            target = connector._table("read_over", schema)
            estimate = connector._estimate_row_count(conn, target, schema)
        assert 0 <= estimate <= 200, estimate  # 估算已知且明显偏小

        # max_rows = 15000 < 25001：预检放行后由读取过程兜住
        result = connector.load_table(source_config, "read_over", cell_limit=30_000,
                                      batch_rows=8_000)
    finally:
        engine.dispose()
    assert result.truncated is True
    assert result.fallback_reason == "over_limit"
    assert len(result.frame) == 10_000


# ==================== B4 复合主键走单条路径 ====================

@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_composite_pk_single_pass_full_read(source_config):
    """复合主键：无单列主键 → 单条语句路径，全量取回与整表读取一致。"""
    if source_config["db_type"] == "mysql":
        _mysql_ensure_table(
            "comp_pk",
            "CREATE TABLE comp_pk (a INT, b INT, val INT, PRIMARY KEY (a, b))",
            "INSERT INTO comp_pk (a, b, val) WITH RECURSIVE seq AS "
            " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 12001) "
            " SELECT g % 3000, g % 7, g FROM seq",
            BIG_ROWS,
        )
    else:
        _pg_ensure_table(
            source_config, "comp_pk",
            "CREATE TABLE {qualified} (a INT, b INT, val INT, PRIMARY KEY (a, b))",
            "INSERT INTO {qualified} SELECT g %% 3000, g %% 7, g"
            " FROM generate_series(1, 12001) s(g)")

    connector = DatabaseConnector()
    result = connector.load_table(source_config, "comp_pk")
    assert result.truncated is False and result.fallback_reason is None
    assert result.path == "single"
    assert len(result.frame) == BIG_ROWS
    order_by = "a, b" if source_config["db_type"] == "postgresql" else ""
    baseline = _read_full(connector, source_config, "comp_pk", order_by=order_by)
    # 单条路径语句无 ORDER BY，行序由数据库决定：两侧按主键排序后比较集合
    _assert_same_rows(result.frame.sort_values(["a", "b"]).reset_index(drop=True),
                      baseline.sort_values(["a", "b"]).reset_index(drop=True))


# ==================== B2 MySQL 行数估算走 information_schema ====================

@pytest.mark.parametrize("source_config", ["mysql"], indirect=True)
def test_mysql_estimate_from_information_schema(source_config):
    """只读账号经 information_schema.TABLES 拿到行数估算（不做 COUNT(*)）。"""
    connector = DatabaseConnector()
    engine = connector._create_engine(source_config)
    try:
        with engine.connect() as conn:
            target = connector._table("pk_big", "aid_relational_test")
            estimate = connector._estimate_row_count(conn, target, "aid_relational_test")
    finally:
        engine.dispose()
    assert estimate > 0, estimate


# ==================== B9 数据库阻塞期间的读取期限（P2-4） ====================


class _KeepPoolEngine:
    """dispose 记账不清池：load_table 结束后读取连接仍在池里，供检验会话设置
    没有残留（真实引擎池在 dispose 后取到的是新连接，验不出残留）。"""

    def __init__(self, engine):
        self._engine = engine
        self.dispose_calls = 0

    def connect(self):
        return self._engine.connect()

    def dispose(self):
        self.dispose_calls += 1


def _pinned_engine(source_config):
    """pool_size=1 的引擎：探测与读取先后复用同一条物理连接，加载结束后从池里
    取到的就是读取用过的那条连接。"""
    connector = DatabaseConnector()
    return sa_create_engine(
        connector._build_url(source_config),
        connect_args={"connect_timeout": DatabaseConnector.CONNECT_TIMEOUT},
        pool_pre_ping=True, pool_size=1, max_overflow=0)


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_pg_lock_during_read_returns_at_deadline(source_config, monkeypatch):
    """读取阶段表被另一会话 ACCESS EXCLUSIVE 锁住：读取在 3 秒期限处被数据库端
    取消，加载返回取样（原因 timeout）时锁仍未释放，进程内大表锁与连接器锁已
    让出，归还连接池的连接 statement_timeout 仍为 0（P2-4）。

    数据库端期限必须确实生效（第二轮回修后的回归防护）：读取语句发出前
    db_deadline 未停用、事务内 statement_timeout 非 0；被挡住的首批语句没有
    读到任何行（停用时会等锁释放后读到行才由客户端检查退回）。"""
    from psycopg2 import sql

    schema = source_config["username"]
    _pg_ensure_table(
        source_config, "lock_orders",
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER)",
        "INSERT INTO {qualified} SELECT g, g FROM generate_series(1, 12001) s(g)")
    # ACCESS EXCLUSIVE 的 LOCK TABLE 需要表上的 UPDATE 特权（fixture 只授了 SELECT）
    _query(sql.SQL("GRANT UPDATE ON {}.{} TO {}").format(
        sql.Identifier(schema), sql.Identifier("lock_orders"), sql.Identifier(schema)))

    monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
    engine = _pinned_engine(source_config)
    pooled = _KeepPoolEngine(engine)
    monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
    connector = DatabaseConnector()

    observed = {}
    original_apply = db_connector._DbReadDeadline.apply

    def apply_then_look(self, remaining_seconds):
        original_apply(self, remaining_seconds)
        if "before" not in observed:
            # 流式连接上经 SQLAlchemy 执行会被包成服务端游标语句，用驱动游标看
            cursor = self._conn.connection.driver_connection.cursor()
            try:
                cursor.execute("SHOW statement_timeout")
                observed["before"] = {"disabled": self._disabled,
                                      "statement_timeout": cursor.fetchone()[0]}
            finally:
                cursor.close()

    monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)

    original_consume = DatabaseConnector._consume_chunks

    def consume_and_record(self, conn, stmt, params, names, ncols, max_rows,
                           deadline, gate, db_deadline, frames, fetched_in,
                           pk_index=None):
        got, fetched_out, cursor_value, reason = original_consume(
            self, conn, stmt, params, names, ncols, max_rows, deadline, gate,
            db_deadline, frames, fetched_in, pk_index=pk_index)
        observed["consume"] = (got, fetched_out, cursor_value, reason)
        return got, fetched_out, cursor_value, reason

    monkeypatch.setattr(DatabaseConnector, "_consume_chunks", consume_and_record)

    release = threading.Event()
    lock_held = threading.Event()
    read_phase_started = threading.Event()
    blocker_error = []

    def blocker():
        conn = None
        try:
            # 读取阶段入口（探测连接已关闭）才上锁：锁在探测之前就持有属于
            # 探测期能力边界，挡不住本用例要验证的批语句期限
            assert read_phase_started.wait(60), "读取阶段未开始"
            import psycopg2
            conn = psycopg2.connect(
                host=source_config["host"], port=source_config["port"],
                dbname=source_config["database_name"],
                user=source_config["username"], password=source_config["password"])
            cur = conn.cursor()
            cur.execute(sql.SQL("LOCK TABLE {}.{} IN ACCESS EXCLUSIVE MODE").format(
                sql.Identifier(schema), sql.Identifier("lock_orders")))
            lock_held.set()
            release.wait(120)
        except Exception as error:  # 就位失败也要放行主流程并记录
            blocker_error.append(error)
            lock_held.set()
        finally:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass

    original_read = DatabaseConnector._read_pk_batches

    def hold_at_read_start(self, conn, *args, **kwargs):
        # 读取阶段入口：探测连接已关闭、读取事务已开启，此时上锁才会挡住批语句
        read_phase_started.set()
        assert lock_held.wait(60), "阻塞会话未在期限内持锁"
        return original_read(self, conn, *args, **kwargs)

    monkeypatch.setattr(DatabaseConnector, "_read_pk_batches", hold_at_read_start)

    thread = threading.Thread(target=blocker)
    thread.start()
    try:
        result = connector.load_table(source_config, "lock_orders", batch_rows=6_000)
        assert not release.is_set()  # 加载返回时锁仍未释放
        # 进程内锁已让出：DB 锁还握着也能立即拿到
        with big_table_slot(timeout=1):
            pass
        with connector_slot(source_config, timeout=1):
            pass
    finally:
        release.set()
        thread.join(30)
    assert blocker_error == [], blocker_error
    assert result.truncated is True
    assert result.fallback_reason == "timeout"
    assert result.path == "pk"
    assert len(result.frame) == 10_000
    # 数据库端期限确实生效：读取语句发出前未停用、事务内 statement_timeout 非 0，
    # 被挡住的首批语句没读到任何行（停用时会等锁释放后读到行才返回）
    assert observed["before"]["disabled"] is False
    assert observed["before"]["statement_timeout"] != "0"
    assert observed["consume"][1] == 0
    # 归还连接池的读取连接没有 statement_timeout 残留（SET LOCAL 随事务结束失效）
    with engine.connect() as conn:
        assert str(conn.execute(text("SHOW statement_timeout")).scalar()) == "0"
    engine.dispose()
    assert pooled.dispose_calls >= 1  # 加载路径仍照常 dispose（包装只记账）


@pytest.mark.parametrize("source_config", ["mysql"], indirect=True)
def test_mysql_lock_during_read_returns_at_deadline(source_config, monkeypatch):
    """读取阶段表的元数据锁被排队中的 ALTER 挡住：读取在 3 秒期限处被数据库端
    取消，加载返回取样（原因 timeout）时锁仍未释放，进程锁已让出，归还连接池的
    连接 lock_wait_timeout / max_execution_time 无残留（P2-4）。

    数据库端期限必须确实生效（第二轮回修后的回归防护）：读取语句发出前
    db_deadline 未停用、会话 max_execution_time 大于 0；被挡住的首批语句没有
    读到任何行（停用时会等锁释放后读到行才由客户端检查退回）。"""
    _ensure_sales_big(source_config)
    monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
    engine = _pinned_engine(source_config)
    pooled = _KeepPoolEngine(engine)
    monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
    connector = DatabaseConnector()

    observed = {}
    original_apply = db_connector._DbReadDeadline.apply

    def apply_then_look(self, remaining_seconds):
        original_apply(self, remaining_seconds)
        if "before" not in observed:
            observed["before"] = {
                "disabled": self._disabled,
                "max_execution_time": int(self._conn.execute(text(
                    "SELECT @@session.max_execution_time")).fetchone()[0]),
            }

    monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)

    original_consume = DatabaseConnector._consume_chunks

    def consume_and_record(self, conn, stmt, params, names, ncols, max_rows,
                           deadline, gate, db_deadline, frames, fetched_in,
                           pk_index=None):
        got, fetched_out, cursor_value, reason = original_consume(
            self, conn, stmt, params, names, ncols, max_rows, deadline, gate,
            db_deadline, frames, fetched_in, pk_index=pk_index)
        observed["consume"] = (got, fetched_out, cursor_value, reason)
        return got, fetched_out, cursor_value, reason

    monkeypatch.setattr(DatabaseConnector, "_consume_chunks", consume_and_record)

    release = threading.Event()
    lock_held = threading.Event()
    read_phase_started = threading.Event()
    blocker_error = []

    def blocker():
        holder = alter_conn = helper = None
        try:
            # 读取阶段入口（探测连接已关闭）再排元数据锁：锁在探测之前就持有属于
            # 探测期能力边界，挡不住本用例要验证的批语句期限
            assert read_phase_started.wait(60), "读取阶段未开始"
            import pymysql
            params = dict(host="127.0.0.1", port=3306, user="root", password="",
                          database="aid_relational_test")
            holder = pymysql.connect(**params)
            cur1 = holder.cursor()
            cur1.execute("SELECT id FROM sales_big LIMIT 1")  # 开事务：持共享元数据锁
            cur1.fetchall()
            alter_conn = pymysql.connect(**params)
            cur2 = alter_conn.cursor()
            cur2.execute("SELECT CONNECTION_ID()")
            alter_id = int(cur2.fetchone()[0])
            cur2.execute("SET SESSION lock_wait_timeout = 300")

            def run_alter():
                try:
                    cur2.execute("ALTER TABLE sales_big ADD COLUMN p2_blocker INT")
                    alter_conn.commit()
                except Exception:
                    pass  # 预期被 KILL QUERY 打断

            alter_thread = threading.Thread(target=run_alter, daemon=True)
            alter_thread.start()
            helper = pymysql.connect(**params)
            cur3 = helper.cursor()
            waited = False
            until = time.time() + 30
            while time.time() < until:
                cur3.execute(
                    "SELECT state FROM information_schema.processlist WHERE id = %s",
                    (alter_id,))
                row = cur3.fetchone()
                if row and row[0] and "metadata lock" in str(row[0]):
                    waited = True
                    break
                time.sleep(0.2)
            if not waited:
                raise RuntimeError("ALTER 未进入元数据锁等待状态")
            lock_held.set()
            release.wait(120)
            cur3.execute(f"KILL QUERY {alter_id}")
        except Exception as error:  # 就位失败也要放行主流程并记录
            blocker_error.append(error)
            lock_held.set()
        finally:
            for conn in (holder, alter_conn, helper):
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    try:
                        conn.close()
                    except Exception:
                        pass

    original_read = DatabaseConnector._read_pk_batches

    def hold_at_read_start(self, conn, *args, **kwargs):
        read_phase_started.set()
        assert lock_held.wait(60), "阻塞会话未在期限内持锁"
        return original_read(self, conn, *args, **kwargs)

    monkeypatch.setattr(DatabaseConnector, "_read_pk_batches", hold_at_read_start)

    thread = threading.Thread(target=blocker)
    thread.start()
    try:
        result = connector.load_table(source_config, "sales_big", batch_rows=6_000)
        assert not release.is_set()  # 加载返回时锁仍未释放
        with big_table_slot(timeout=1):
            pass
        with connector_slot(source_config, timeout=1):
            pass
    finally:
        release.set()
        thread.join(30)
    assert blocker_error == [], blocker_error
    assert result.truncated is True
    assert result.fallback_reason == "timeout"
    assert result.path == "pk"
    assert len(result.frame) == 10_000
    # 数据库端期限确实生效：读取语句发出前未停用、会话 max_execution_time 大于 0，
    # 被挡住的首批语句没读到任何行（停用时会等锁释放后读到行才返回）
    assert observed["before"]["disabled"] is False
    assert observed["before"]["max_execution_time"] > 0
    assert observed["consume"][1] == 0
    # 归还连接池的读取连接没有会话变量残留（用完已还原）
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT @@session.lock_wait_timeout, @@session.max_execution_time")).one()
    assert row[0] == 31536000 and row[1] == 0, tuple(row)
    engine.dispose()


# ==================== B10 第二轮回修（5.13）：慢取数退回取样 + 客户更短时限 ====================
#
# 「慢视图」：基表 12,001 行，第 10,002 行起每行在数据库端慢 6 毫秒（全量读取
# 12 秒以上），前 10,001 行很快，探测正常通过。视图没有主键，两条路径都走
# 单条语句流式读取；取消发生在取数阶段（不经 pandas 包装）。


def _pg_ensure_slow_view(source_config, base, view, fn):
    """PostgreSQL 慢视图：基表 + 慢函数 + 视图（夹具 schema 里随夹具清理）。"""
    from psycopg2 import sql

    schema = source_config["username"]
    _query(sql.SQL("DROP VIEW IF EXISTS {}.{}").format(
        sql.Identifier(schema), sql.Identifier(view)))
    _query(sql.SQL("DROP FUNCTION IF EXISTS {}.{}(BIGINT)").format(
        sql.Identifier(schema), sql.Identifier(fn)))
    _pg_ensure_table(
        source_config, base,
        "CREATE TABLE {qualified} (id BIGINT PRIMARY KEY, val INTEGER)",
        "INSERT INTO {qualified} SELECT g, g FROM generate_series(1, 12001) s(g)")
    _query(sql.SQL(
        "CREATE FUNCTION {}.{}(v BIGINT) RETURNS BIGINT LANGUAGE plpgsql VOLATILE AS"
        " $$ BEGIN IF v > 10001 THEN PERFORM pg_sleep(0.006); END IF;"
        " RETURN v; END $$").format(sql.Identifier(schema), sql.Identifier(fn)))
    _query(sql.SQL("CREATE VIEW {}.{} AS SELECT id, val, {}.{}(id) AS mark FROM {}.{}").format(
        sql.Identifier(schema), sql.Identifier(view),
        sql.Identifier(schema), sql.Identifier(fn),
        sql.Identifier(schema), sql.Identifier(base)))
    _query(sql.SQL("GRANT SELECT ON {}.{} TO {}").format(
        sql.Identifier(schema), sql.Identifier(view), sql.Identifier(schema)))


def _mysql_create_slow_view(base, view):
    """MySQL 慢视图（基表行 id > 10001 时每行 SLEEP 6 毫秒）。"""
    import pymysql

    _mysql_ensure_table(
        base,
        f"CREATE TABLE {base} (id BIGINT PRIMARY KEY, val INTEGER)",
        f"INSERT INTO {base} (id, val) WITH RECURSIVE seq AS"
        " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 12001)"
        " SELECT g, g FROM seq",
        BIG_ROWS)
    conn = pymysql.connect(host="127.0.0.1", port=3306, user="root", password="",
                           database="aid_relational_test")
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP VIEW IF EXISTS `{view}`")
            cur.execute(f"CREATE VIEW `{view}` AS SELECT id, val,"
                        f" IF(id > 10001, SLEEP(0.006), 0) AS mark FROM `{base}`")
        conn.commit()
    finally:
        conn.close()


def _mysql_drop_objects(*names):
    """用例结束删掉本用例在共享库建的视图与基表（失败路径也执行）。"""
    import pymysql

    conn = pymysql.connect(host="127.0.0.1", port=3306, user="root", password="",
                           database="aid_relational_test")
    try:
        with conn.cursor() as cur:
            for name in names:
                cur.execute(f"DROP VIEW IF EXISTS `{name}`")
                cur.execute(f"DROP TABLE IF EXISTS `{name}`")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_pg_slow_fetch_returns_sample_at_deadline(source_config, monkeypatch):
    """慢视图取数阶段被期限取消：返回取样（原因 timeout），不抛异常；读取期间
    事务隔离级别仍是 repeatable read（构造时读原值不改变隔离级别）；加载结束
    后池里的连接 statement_timeout 仍为 0。

    数据库端期限必须确实生效（第二轮回修后的回归防护）：读取语句发出前
    db_deadline 未停用、事务内 statement_timeout 非 0；语句是被数据库取消的
    而不是跑完后由客户端检查发现的——_consume_chunks 返回时累计行数等于
    第一块的 10,000 行，第二块从未返回（停用时会等满 12,001 行）。"""
    _pg_ensure_slow_view(source_config, "r2slow_base", "r2slow_v", "r2slow_fn")
    monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
    engine = _pinned_engine(source_config)
    pooled = _KeepPoolEngine(engine)
    monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
    connector = DatabaseConnector()

    observed = {}
    original_apply = db_connector._DbReadDeadline.apply

    def apply_then_look(self, remaining_seconds):
        original_apply(self, remaining_seconds)
        if "before" not in observed:
            # 流式连接上经 SQLAlchemy 执行会被包成服务端游标语句，用驱动游标看
            cursor = self._conn.connection.driver_connection.cursor()
            try:
                cursor.execute("SHOW transaction_isolation")
                isolation = cursor.fetchone()[0]
                cursor.execute("SHOW statement_timeout")
                observed["before"] = {"disabled": self._disabled,
                                      "isolation": isolation,
                                      "statement_timeout": cursor.fetchone()[0]}
            finally:
                cursor.close()

    monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)

    original_consume = DatabaseConnector._consume_chunks

    def consume_and_record(self, conn, stmt, params, names, ncols, max_rows,
                           deadline, gate, db_deadline, frames, fetched_in,
                           pk_index=None):
        got, fetched_out, cursor_value, reason = original_consume(
            self, conn, stmt, params, names, ncols, max_rows, deadline, gate,
            db_deadline, frames, fetched_in, pk_index=pk_index)
        observed["consume"] = (got, fetched_out, cursor_value, reason)
        return got, fetched_out, cursor_value, reason

    monkeypatch.setattr(DatabaseConnector, "_consume_chunks", consume_and_record)

    try:
        result = connector.load_table(source_config, "r2slow_v")
        assert observed["before"]["disabled"] is False
        assert observed["before"]["isolation"] == "repeatable read"
        assert observed["before"]["statement_timeout"] != "0"
        assert observed["consume"][1] == 10_000
        assert result.truncated is True
        assert result.fallback_reason == "timeout"
        assert result.path == "single"
        assert len(result.frame) == 10_000
        # 归还连接池的读取连接没有 statement_timeout 残留（SET LOCAL 随事务结束失效）
        with engine.connect() as conn:
            assert str(conn.execute(text("SHOW statement_timeout")).scalar()) == "0"
    finally:
        engine.dispose()


@pytest.mark.parametrize("source_config", ["mysql"], indirect=True)
def test_mysql_slow_fetch_returns_sample_at_deadline(source_config, monkeypatch):
    """慢视图取数阶段被期限取消：返回取样（原因 timeout），不抛异常；结束后
    池里的连接没有会话期限变量残留。

    数据库端期限必须确实生效（第二轮回修后的回归防护）：读取语句发出前
    db_deadline 未停用、会话 max_execution_time 大于 0；语句是被数据库取消的
    而不是跑完后由客户端检查发现的——_consume_chunks 返回时累计行数等于
    第一块的 10,000 行，第二块从未返回（停用时会等满 12,001 行）。"""
    config = dict(source_config, username="root")  # 视图结构反射需要 SHOW VIEW
    monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
    engine = _pinned_engine(config)
    pooled = _KeepPoolEngine(engine)
    monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
    connector = DatabaseConnector()

    observed = {}
    original_apply = db_connector._DbReadDeadline.apply

    def apply_then_look(self, remaining_seconds):
        original_apply(self, remaining_seconds)
        if "before" not in observed:
            observed["before"] = {
                "disabled": self._disabled,
                "max_execution_time": int(self._conn.execute(text(
                    "SELECT @@session.max_execution_time")).fetchone()[0]),
            }

    monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)

    original_consume = DatabaseConnector._consume_chunks

    def consume_and_record(self, conn, stmt, params, names, ncols, max_rows,
                           deadline, gate, db_deadline, frames, fetched_in,
                           pk_index=None):
        got, fetched_out, cursor_value, reason = original_consume(
            self, conn, stmt, params, names, ncols, max_rows, deadline, gate,
            db_deadline, frames, fetched_in, pk_index=pk_index)
        observed["consume"] = (got, fetched_out, cursor_value, reason)
        return got, fetched_out, cursor_value, reason

    monkeypatch.setattr(DatabaseConnector, "_consume_chunks", consume_and_record)

    try:
        try:
            _mysql_create_slow_view("r2slow_base", "r2slow_v")
            result = connector.load_table(config, "r2slow_v")
            assert observed["before"]["disabled"] is False
            assert observed["before"]["max_execution_time"] > 0
            assert observed["consume"][1] == 10_000
            assert result.truncated is True
            assert result.fallback_reason == "timeout"
            assert result.path == "single"
            assert len(result.frame) == 10_000
            # 归还连接池的读取连接没有会话变量残留（用完已还原成会话默认值）
            with engine.connect() as conn:
                row = conn.execute(text(
                    "SELECT @@session.max_execution_time, @@session.lock_wait_timeout")).one()
            assert (int(row[0]), int(row[1])) == (0, 31536000), tuple(row)
        finally:
            _mysql_drop_objects("r2slow_v", "r2slow_base")
    finally:
        engine.dispose()


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_pg_role_short_statement_timeout_still_enforced(source_config, monkeypatch):
    """角色配置 statement_timeout = 300ms：读取期间实际生效 300ms（不放宽为剩余
    期限），慢取数被客户时限在读取期限之前取消并抛出 57014，不是放宽后成功。"""
    from psycopg2 import sql
    from sqlalchemy.exc import OperationalError

    schema = source_config["username"]
    engine = None
    try:
        _pg_ensure_slow_view(source_config, "r2short_base", "r2short_v", "r2short_fn")
        # 角色设置只影响之后新建的会话：引擎在此之后创建
        _query(sql.SQL("ALTER ROLE {} SET statement_timeout = '300ms'").format(
            sql.Identifier(schema)))
        monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
        engine = _pinned_engine(source_config)
        pooled = _KeepPoolEngine(engine)
        monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
        connector = DatabaseConnector()

        observed = {}
        original_apply = db_connector._DbReadDeadline.apply

        def apply_then_look(self, remaining_seconds):
            original_apply(self, remaining_seconds)
            if "statement_timeout" not in observed:
                # 流式连接上经 SQLAlchemy 执行会被包成服务端游标语句，用驱动游标看
                cursor = self._conn.connection.driver_connection.cursor()
                try:
                    cursor.execute("SHOW statement_timeout")
                    observed["statement_timeout"] = cursor.fetchone()[0]
                finally:
                    cursor.close()
                observed["disabled"] = self._disabled
                observed["pg_original_ms"] = self._pg_original_ms

        monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)
        with pytest.raises(OperationalError) as excinfo:
            connector.load_table(source_config, "r2short_v")
    finally:
        _query(sql.SQL("ALTER ROLE {} RESET statement_timeout").format(
            sql.Identifier(schema)))
        if engine is not None:
            engine.dispose()
    assert observed["statement_timeout"] == "300ms"
    # 「生效值不超过客户值」依赖我们的设置路径：数据库端期限未停用，
    # 且构造时从 pg_settings 读到的就是客户的 300ms 原值
    assert observed["disabled"] is False
    assert observed["pg_original_ms"] == 300
    assert excinfo.value.orig.pgcode == "57014"


@pytest.mark.parametrize("source_config", ["mysql"], indirect=True)
def test_mysql_session_short_timeouts_still_enforced(source_config, monkeypatch):
    """会话配置 max_execution_time=300 / lock_wait_timeout=1（引擎 connect 事件
    模拟客户配置）：读取期间实际生效即客户的值，慢取数被客户时限在读取期限之前
    取消并抛出 3024；加载结束后从同一引擎取连接，两个值仍是客户的原值且还是
    读取用的那条连接（还原成原值，不是作废后新连接的默认值）。"""
    from sqlalchemy.exc import OperationalError

    config = dict(source_config, username="root")  # 视图结构反射需要 SHOW VIEW
    engine = None
    try:
        _mysql_create_slow_view("r2short_base", "r2short_v")
        monkeypatch.setattr(db_connector, "BIG_READ_TIMEOUT_SECONDS", 3)
        engine = _pinned_engine(config)

        @event.listens_for(engine, "connect")
        def _apply_customer_session(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("SET SESSION max_execution_time = 300, lock_wait_timeout = 1")
            cur.close()

        pooled = _KeepPoolEngine(engine)
        monkeypatch.setattr(DatabaseConnector, "_create_engine", lambda self, cfg: pooled)
        connector = DatabaseConnector()

        observed = {}
        read_dbapi = {}
        original_apply = db_connector._DbReadDeadline.apply

        def apply_then_look(self, remaining_seconds):
            original_apply(self, remaining_seconds)
            if "session" not in observed:
                observed["session"] = self._conn.execute(text(
                    "SELECT @@session.max_execution_time, @@session.lock_wait_timeout"
                )).fetchone()
                read_dbapi["conn"] = self._conn.connection.dbapi_connection
                observed["disabled"] = self._disabled
                observed["original"] = self._original

        monkeypatch.setattr(db_connector._DbReadDeadline, "apply", apply_then_look)
        with pytest.raises(OperationalError) as excinfo:
            connector.load_table(config, "r2short_v")
        assert (int(observed["session"][0]), int(observed["session"][1])) == (300, 1)
        # 「生效值不超过客户值」依赖我们的设置路径：数据库端期限未停用，
        # 且构造时读到的原值就是客户配置 (300, 1)
        assert observed["disabled"] is False
        assert observed["original"] == (300, 1)
        assert excinfo.value.orig.args[0] == 3024
        # 还原成的是客户的原值：同一引擎取出的连接仍是读取用的那条，两个值 300 / 1
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT @@session.max_execution_time, @@session.lock_wait_timeout")).one()
            assert (int(row[0]), int(row[1])) == (300, 1), tuple(row)
            assert conn.connection.dbapi_connection is read_dbapi["conn"]
    finally:
        _mysql_drop_objects("r2short_v", "r2short_base")
        if engine is not None:
            engine.dispose()
