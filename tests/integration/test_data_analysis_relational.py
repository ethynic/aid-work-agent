"""Real data source registration against the disposable PostgreSQL test database.

Pass AID_TEST_RELATIONAL_MYSQL=1 to the SQL test container when the isolated
MySQL fixture is present on loopback. No remote LLM or embedding calls are used.
"""

from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
from psycopg2 import sql
import pytest
from sqlalchemy import text

from scripts.testing_db_guard import SAFE_NO_DB_URL, target_url
from src.api import data_analysis
from src.db.database import get_db_connection
from src.saas.middleware import TenantContextMiddleware
from src.services.data_analysis import schema_saver
from src.services.data_analysis.db_connector import DatabaseConnector
from src.tools.data_analysis.analysis_agent import AnalysisAgent, fetch_table_metadata_from_db
from src.tools.data_analysis.data_analyzer import DataAnalyzer


pytestmark = pytest.mark.integration
TABLES = ("regional_orders", "Regional Orders", "limit_exact", "limit_over")
# Phase 3 大表取数样例（设计 §5.1）：pk_uuid/pk_numeric 为 PostgreSQL 专属
# （uuid 主键；NUMERIC 主键精度不可靠须走单条路径）
PHASE3_TABLES = ("pk_big", "pk_varchar", "pk_uuid", "pk_numeric")


def _query(statement, values=()):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(statement, values)
        rows = cursor.fetchall() if cursor.description else []
        conn.commit()
        return rows


@pytest.fixture
def source_config(request):
    url = os.environ["DATABASE_URL"]
    if url == SAFE_NO_DB_URL:
        pytest.skip("Use the isolated SQL test container")
    if request.param == "mysql":
        if os.getenv("AID_TEST_RELATIONAL_MYSQL") != "1":
            pytest.skip("Requires the isolated MySQL loopback fixture")
        yield {"db_type": "mysql", "host": "127.0.0.1", "port": 3306,
               "database_name": "aid_relational_test", "username": "aid_rel_reader", "password": ""}
        return

    target = target_url(url)
    name = sql.Identifier("aid_rel_" + uuid.uuid4().hex[:12])
    _query(sql.SQL("CREATE ROLE {} LOGIN").format(name))
    try:
        _query(sql.SQL("CREATE SCHEMA {}").format(name))
        _query(sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path TO {}").format(
            name, sql.Identifier(target.database), name,
        ))
        for table_name in TABLES[:2]:
            qualified = sql.Identifier(name.string, table_name)
            _query(sql.SQL("CREATE TABLE {} (region text, booked date, amount numeric(10,2))").format(qualified))
            south_amount = "13.25" if table_name == TABLES[0] else "3.25"
            _query(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s), (%s, %s, %s), (%s, %s, %s)").format(qualified),
                   ("south", "2026-11-01", south_amount, "north", "2026-11-01", "12.50", "north", "2026-11-02", "7.50"))
        for table_name, count in zip(TABLES[2:], (10000, 10001)):
            _query(sql.SQL("CREATE TABLE {} AS SELECT n FROM generate_series(1, %s) s(n)").format(
                sql.Identifier(name.string, table_name),
            ), (count,))
        # Phase 3 大表取数样例：单列主键有间隔、多列、NULL 集中在头 1.2 万行
        # （第一读取块全为 NULL，检验分块读取后的类型归一）
        enum_type = sql.Identifier(name.string, "status_enum")
        _query(sql.SQL("CREATE TYPE {} AS ENUM ('new', 'paid')").format(enum_type))
        _query(sql.SQL(
            "CREATE TABLE {} ("
            " id BIGINT PRIMARY KEY, int_col INTEGER, bigint_col BIGINT,"
            " float_col DOUBLE PRECISION, decimal_col NUMERIC(12,2),"
            " char_col CHAR(8), varchar_col VARCHAR(64), date_col DATE,"
            " ts_col TIMESTAMP, tstz_col TIMESTAMPTZ, bool_col BOOLEAN,"
            " binary_col BYTEA, json_col JSONB, uuid_col UUID, enum_col {})"
        ).format(sql.Identifier(name.string, "pk_big"), enum_type))
        _query(sql.SQL(
            "INSERT INTO {} SELECT g * 3,"
            " CASE WHEN g <= 12000 THEN NULL ELSE g END,"
            " g::bigint * 1000000, g / 7.0, ROUND((g / 3.0)::numeric, 2),"
            " LEFT('c' || g, 8), '名称-' || g,"
            " DATE '2024-01-01' + g,"
            " TIMESTAMP '2024-01-01 00:00:00' + g * INTERVAL '1 minute',"
            " TIMESTAMPTZ '2024-01-01 00:00:00+00' + g * INTERVAL '1 minute',"
            " g %% 2 = 1, decode(md5(g::text), 'hex'), json_build_object('n', g),"
            " md5(g::text)::uuid,"
            " (CASE WHEN g %% 2 = 0 THEN 'new' ELSE 'paid' END)::{}.status_enum"
            " FROM generate_series(1, 25001) s(g)"
        ).format(sql.Identifier(name.string, "pk_big"), sql.Identifier(name.string)))
        _query(sql.SQL("CREATE TABLE {} (id VARCHAR(32) PRIMARY KEY, val INTEGER)").format(
            sql.Identifier(name.string, "pk_varchar")))
        _query(sql.SQL(
            "INSERT INTO {} SELECT 'k' || g, g FROM generate_series(1, 12001) s(g)"
        ).format(sql.Identifier(name.string, "pk_varchar")))
        _query(sql.SQL("CREATE TABLE {} (id UUID PRIMARY KEY, val INTEGER)").format(
            sql.Identifier(name.string, "pk_uuid")))
        _query(sql.SQL(
            "INSERT INTO {} SELECT md5(g::text)::uuid, g FROM generate_series(1, 12001) s(g)"
        ).format(sql.Identifier(name.string, "pk_uuid")))
        # NUMERIC 主键：值超过 2^53，验证按无主键路径读取且与整表读取一致（R10）
        _query(sql.SQL("CREATE TABLE {} (id NUMERIC(20,0) PRIMARY KEY, val INTEGER)").format(
            sql.Identifier(name.string, "pk_numeric")))
        _query(sql.SQL(
            "INSERT INTO {} SELECT 9300000000000000000 + g * 7, g"
            " FROM generate_series(1, 12001) s(g)"
        ).format(sql.Identifier(name.string, "pk_numeric")))
        _query(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(name, name))
        _query(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(name, name))
        yield {"db_type": "postgresql", "host": target.host, "port": target.port,
               "database_name": target.database, "username": name.string, "password": ""}
    finally:
        _query(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(name))
        _query(sql.SQL("DROP ROLE {}").format(name))


@pytest.fixture
def portal(monkeypatch, tmp_path):
    # The root test conftest stubs vector IO. Use the production implementation
    # here to prove chunks and their real pgvector rows are removed together.
    source = Path(__file__).resolve().parents[2] / "src/knowledge/vector_db/vector_db.py"
    spec = importlib.util.spec_from_file_location("data_analysis_test_real_vector_db", source)
    vectors = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vectors)
    for module in (data_analysis, schema_saver):
        monkeypatch.setattr(module, "get_vector_db", vectors.get_vector_db)
        monkeypatch.setattr(module, "TextEmbeddingV3Client", lambda **_: type("Embedding", (), {
            "reset_usage": lambda self: None,
            "embed_batch": AsyncMock(return_value=[[0.01] * 1024]),
            "last_usage_tokens": 0,
        })())
    monkeypatch.setattr(importlib.import_module("src.config.settings"), "get_embedding_api_key", lambda: "test")
    monkeypatch.setattr("src.core.storage._TENANTS_ROOT", str(tmp_path))

    async def sample_schema(sheet_info, table_name_hint="", locale=None):
        return data_analysis.schema_extractor._build_fallback_schema(sheet_info, table_name_hint)

    monkeypatch.setattr(data_analysis.schema_extractor, "extract_schema", sample_schema)
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(data_analysis.router)

    actors = []
    for _ in range(2):
        tenant = "tenant_rel_" + uuid.uuid4().hex
        user = "user_rel_" + uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        _query("INSERT INTO tenants (tenant_id, company_name, tenant_code) VALUES (%s, %s, %s)",
               (tenant, tenant, uuid.uuid4().hex[:12]))
        _query("INSERT INTO users (user_id, tenant_id, role, status, username) VALUES (%s, %s, %s, %s, %s)",
               (user, tenant, "tenant_admin", "active", user))
        _query("INSERT INTO tokens (token, user_id, expires_at) VALUES (%s, %s, %s)",
               (token, user, datetime.now() + timedelta(days=1)))
        actors.append((tenant, {"Authorization": "Bearer " + token}))

    with TestClient(app, base_url="http://testserver/api/data-analysis/") as client:
        yield client, actors


def _success(response):
    assert response.is_success, response.status_code
    assert response.json()["success"], response.json().get("error")
    return response.json()


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_connector_portal_to_authorized_runtime(source_config, portal, tmp_path, monkeypatch):
    client, ((tenant, auth), (other_tenant, other_auth)) = portal
    assert _success(client.post("connectors/test", headers=auth, json=source_config))["version"]
    fake_password = secrets.token_hex(16)
    invalid = client.post("connectors", headers=auth, json={**source_config, "password": fake_password})
    assert invalid.status_code == 422 and fake_password not in invalid.text
    create_body = {**source_config, "name": "Orders test"}
    key = _success(client.post("connectors", headers=auth, json=create_body))["connector"]["id"]
    base = f"connectors/{key}"
    assert str(uuid.UUID(key)) == key
    assert _success(client.post(base + "/test", headers=auth))["version"]
    assert client.post(base + "/test", headers=other_auth).status_code == 404
    tables = _success(client.get(base + "/tables", headers=auth))["tables"]
    expected_tables = set(TABLES) | set(PHASE3_TABLES)
    if source_config["db_type"] == "mysql":
        # uuid/numeric 主键为 PostgreSQL 专属样例
        expected_tables.discard("pk_uuid")
        expected_tables.discard("pk_numeric")
    assert {t["table_name"] for t in tables} == expected_tables
    assert client.post(base + "/import", headers=auth, json={"table_names": []}).status_code == 400
    assert client.post(base + "/import", headers=auth, json={"tables": ["not selected"]}).status_code == 400

    expected = {"north": (2, 20.00), "south": (1, 3.25)}
    connector = DatabaseConnector()
    engine = connector._create_engine(source_config)
    try:
        with engine.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(TABLES[1])
            rows = conn.execute(text(f"SELECT region, count(*), sum(amount) FROM {quoted} GROUP BY region"))
            assert {row[0]: (row[1], float(row[2])) for row in rows} == expected
    finally:
        engine.dispose()

    schemas = _success(client.post(base + "/import", headers=auth,
                                   json={"table_names": list(TABLES)}))["schemas"]
    assert [schema["source"]["db_table_name"] for schema in schemas] == list(TABLES)
    assert _success(client.post(base + "/import", headers=auth,
                                json={"tables": [TABLES[1]]}))["schemas"][0]["source"] == schemas[1]["source"]
    assert client.post("schemas", headers=other_auth, json=schemas[1]).status_code == 404
    schemas[1]["table_name"] = "已审核订单"
    docs = [_success(client.post("schemas", headers=auth, json=schema))["doc_id"] for schema in schemas]

    # A reopened display label may coincide with a different physical table.
    schemas[1]["table_name"] = TABLES[0]
    _success(client.put(f"schemas/{docs[1]}", headers=auth, json={**schemas[1], "source": schemas[0]["source"]}))
    reopened = _success(client.get("schemas", headers=auth, params={"keyword": TABLES[0]}))["schemas"]
    assert next(doc for doc in reopened if doc["id"] == docs[1])["metadata"]["source"] == schemas[1]["source"]
    duplicate = _success(client.post("schemas", headers=auth, json={**schemas[1], "table_name": "重复名称"}))
    assert duplicate["existing"] and duplicate["doc_id"] == docs[1]
    _query("UPDATE documents SET metadata = (metadata::jsonb - 'source')::text WHERE id = %s", (docs[0],))
    rebound = _success(client.post("schemas", headers=auth, json=schemas[0]))
    assert rebound["existing"] and rebound["doc_id"] == docs[0]
    rebound_row = _query("SELECT metadata::jsonb->'source' AS source FROM documents WHERE id = %s", (docs[0],))[0]
    assert rebound_row["source"] == schemas[0]["source"]

    analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
    # Phase 3 后 limit_over（10001 行 × 1 列）在无主键取数上限内会被完整读取；
    # 压小无主键上限维持本测「超 1 万行退回取样」场景（设计 §5.1 超限退回）
    from src.services.data_analysis import db_connector as _dc
    monkeypatch.setattr(_dc, "NO_PK_CELL_LIMIT", 10_000)
    # A stored scope is evaluated when looking up the registered document.
    _query("UPDATE documents SET metadata = jsonb_set(metadata::jsonb, '{allowed_agent_ids}', %s::jsonb)::text WHERE id = %s",
           (json.dumps(["main"]), docs[1]))
    assert fetch_table_metadata_from_db(str(docs[1]), tenant, None, "other-agent") is None
    assert fetch_table_metadata_from_db(str(docs[1]), other_tenant, None, "main") is None
    metas = [fetch_table_metadata_from_db(str(doc), tenant, None, "main") for doc in docs]
    for meta in metas:
        await analyzer.load_table(meta)
    for doc, south_amount in zip(docs[:2], (13.25, 3.25)):
        totals = analyzer.aggregate(str(doc), ["region"], [
            {"column": "amount", "function": "count", "alias": "count"},
            {"column": "amount", "function": "sum", "alias": "amount"},
        ])
        assert {row.region: (row.count, row.amount) for row in totals.itertuples(index=False)} == {
            **expected, "south": (1, south_amount),
        }
        first_day = analyzer.query(str(doc), filters=[
            {"column": "booked", "op": "gte", "value": "2026-11-01"},
            {"column": "booked", "op": "lt", "value": "2026-11-02"},
        ])
        assert first_day["amount"].sum() == 12.50 + south_amount
    assert analyzer.table_rows(str(docs[2])) == analyzer.table_rows(str(docs[3])) == 10000
    assert "data_scope" not in analyzer._table_meta[str(docs[2])]
    assert analyzer._table_meta[str(docs[3])]["data_scope"]["truncated"]

    monkeypatch.setattr("src.tools.data_analysis.analysis_agent.schedule_persist", lambda *_: None)

    async def summarize(preloaded, table_name, tool_calls=None):
        response = {"content": f"{table_name}有 10,000 行"}
        responses = [{"content": "", "tool_calls": tool_calls}, response] if tool_calls else [response]
        gateway = SimpleNamespace(
            chat_with_tools=AsyncMock(side_effect=responses),
            get_model_name=lambda: "test",
            get_provider_name=lambda: "test",
        )
        agent = AnalysisAgent(gateway, analyzer, "scope-summary", preloaded, tenant, agent_id="main")
        return await agent.run(f"{table_name}有几行？")

    direct_partial = await summarize(metas[3:4], TABLES[3])
    assert direct_partial["success"] and direct_partial["analysis_meta"]["iterations"] == 1
    assert direct_partial["data_scopes"][0]["table_id"] == str(docs[3])
    assert direct_partial["data_scope_note"] in direct_partial["conclusion"]
    assert "无法据此得到全表统计" in direct_partial["conclusion"]

    direct_complete = await summarize(metas[2:3], TABLES[2])
    assert direct_complete["success"] and direct_complete["analysis_meta"]["iterations"] == 1
    assert "data_scope_note" not in direct_complete

    complete_only = await summarize(metas[2:4], TABLES[2], [
        {"name": "describe", "arguments": {"source": str(docs[2])}},
    ])
    assert complete_only["success"] and complete_only["analysis_meta"]["iterations"] == 2
    assert "data_scope_note" not in complete_only

    agent = AnalysisAgent(None, analyzer, "first", metas, tenant, session_id="session", agent_id="main")
    # Use query for an intermediate artifact, then verify a later analysis can
    # reuse it without losing the physical read limit.
    current = await agent._execute_tool("query", {"source": str(docs[3]), "output_var": "limited_counts"}, 1)
    assert current["data_scopes"][0]["loaded_rows"] == 10000
    assert "无法据此得到全表统计" in agent._build_result(True, "结果")["conclusion"]
    later = AnalysisAgent(None, DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path)),
                          "later", tenant_id=tenant, session_id="session", agent_id="main")
    reused = await later._execute_tool("load_output", {"output_var": "limited_counts"}, 1)
    assert reused["data_scopes"] == current["data_scopes"]

    # Old Excel, moved linked documents, another connector and another tenant
    # all exist at deletion time. Only the selected connector is cleaned up.
    excel_path = tmp_path / "old.xlsx"
    pd.DataFrame({"amount": [5, 7]}).to_excel(excel_path, index=False, sheet_name="旧表")
    excel_id = _success(client.post("schemas", headers=auth, json={
        "table_name": TABLES[0], "source_info": f"file:{excel_path}", "columns": [{"name": "amount"}],
    }))["doc_id"]
    excel_meta = fetch_table_metadata_from_db(str(excel_id), tenant, None, "main")
    await analyzer.load_table(excel_meta)
    assert analyzer.query(str(excel_id))["amount"].sum() == 12
    _query("UPDATE documents SET source_type = %s WHERE id = %s", ("moved-test-category", docs[1]))
    _query("UPDATE documents SET metadata = (metadata::jsonb - 'source')::text WHERE id = %s", (docs[0],))
    second = _success(client.post("connectors", headers=auth, json=create_body))["connector"]["id"]
    other = _success(client.post("connectors", headers=other_auth, json=create_body))["connector"]["id"]
    retained = [excel_id]
    for connector_id, headers in ((second, auth), (other, other_auth)):
        imported = _success(client.post(f"connectors/{connector_id}/import", headers=headers,
                                        json={"table_names": [TABLES[0]]}))["schemas"][0]
        retained.append(_success(client.post("schemas", headers=headers, json=imported))["doc_id"])
    chunks = [row["id"] for row in _query("SELECT id FROM chunks WHERE doc_id = ANY(%s)", (docs,))]
    assert len(_query("SELECT chunk_id FROM chunks_vec WHERE chunk_id = ANY(%s)", (chunks,))) == len(docs)
    assert client.delete(base, headers=other_auth).status_code == 404
    _success(client.delete(base, headers=auth))
    assert not _query("SELECT id FROM documents WHERE id = ANY(%s)", (docs,))
    assert not _query("SELECT id FROM chunks WHERE doc_id = ANY(%s)", (docs,))
    assert not _query("SELECT chunk_id FROM chunks_vec WHERE chunk_id = ANY(%s)", (chunks,))
    assert len(_query("SELECT id FROM documents WHERE id = ANY(%s)", (retained,))) == len(retained)


# ============================================================
# Phase 2（数据分析大表）：§5.5 库表延迟加载 / 连接失败整体失败（真实 PostgreSQL）
# ============================================================


def _db_document(tenant_id, table_name, connector_id, db_table_name, columns):
    """直接登记一条数据库来源的数据表文档（绕过 API：保存端点会真连源库核对，
    死连接器场景无法走 POST /schemas）。"""
    metadata = {
        "table_name": table_name,
        "columns": columns,
        "source": {"type": "database", "connector_id": str(connector_id),
                   "db_table_name": db_table_name},
    }
    return _query(
        """
        INSERT INTO documents
            (tenant_id, title, source_type, file_type, total_chunks,
             embedding_model, raw_text, metadata, summary)
        VALUES (%s, %s, 'data-analysis-metadata', 'json', 1, 'text-embedding-v3', '', %s, %s)
        RETURNING id
        """,
        (tenant_id, f"[数据表] {table_name}", json.dumps(metadata, ensure_ascii=False), table_name),
    )[0]["id"]


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
@pytest.mark.asyncio
async def test_auto_select_registers_db_tables_and_loads_on_first_use(
        source_config, portal, tmp_path, monkeypatch):
    """自动选表路径：开局只登记库表元数据不连源库（Excel 照旧读取），
    首个引用库表的数据方法触发恰好一次物理加载，再次引用不重复。"""
    from src.tools.data_analysis.smart_analysis_tool import SmartDataAnalysisTool

    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    key = _success(client.post("connectors", headers=auth,
                               json={**source_config, "name": "Lazy load test"}))["connector"]["id"]
    schemas = _success(client.post(f"connectors/{key}/import", headers=auth,
                                   json={"table_names": list(TABLES[:2])}))["schemas"]
    db_docs = [_success(client.post("schemas", headers=auth, json=s))["doc_id"] for s in schemas]

    excel_path = tmp_path / "att.csv"
    pd.DataFrame({"region": ["east"], "amount": [1]}).to_csv(excel_path, index=False)
    excel_doc = _success(client.post("schemas", headers=auth, json={
        "table_name": "附件表", "source_info": f"file:{excel_path}",
        "columns": [{"name": "region"}],
    }))["doc_id"]

    monkeypatch.setattr("src.tools.data_analysis.analysis_agent.schedule_persist", lambda *_: None)
    real_load = DatabaseConnector.load_table
    db_calls = []

    def spy(self, config, table_name, **kwargs):
        db_calls.append(table_name)
        return real_load(self, config, table_name, **kwargs)

    monkeypatch.setattr(DatabaseConnector, "load_table", spy)

    analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
    selected = await SmartDataAnalysisTool._batch_select_and_load(
        analyzer, "各区域订单情况", tenant, None, "main")

    selected_ids = {str(m["table_id"]) for m in selected}
    assert {str(d) for d in db_docs} <= selected_ids
    assert str(excel_doc) in selected_ids
    # 开局未连源库：库表不在已加载集合，Excel 表已读取
    assert db_calls == []
    assert {str(d) for d in db_docs}.isdisjoint(analyzer._tables)
    assert str(excel_doc) in analyzer._tables

    metas = [fetch_table_metadata_from_db(str(d), tenant, None, "main")
             for d in [*db_docs, excel_doc]]
    assert all(metas)
    lazy_ids = {m["table_id"] for m in metas
                if (m.get("source") or {}).get("type") == "database"}
    assert lazy_ids == {str(d) for d in db_docs}

    responses = [
        {"content": "", "tool_calls": [{"id": "c1", "name": "aggregate",
         "arguments": {"source": str(db_docs[0]), "group_by": ["region"],
                       "aggregations": [{"column": "amount", "function": "sum", "alias": "amount"}],
                       "output_var": "agg1"}}]},
        {"content": "订单表区域合计完成"},
    ]
    gateway = SimpleNamespace(chat_with_tools=AsyncMock(side_effect=responses),
                              get_model_name=lambda: "test", get_provider_name=lambda: "test")
    agent = AnalysisAgent(gateway, analyzer, "lazy-int", metas, tenant,
                          agent_id="main", lazy_table_ids=lazy_ids)
    result = await agent.run("各区域订单合计")
    assert result["success"] is True
    # 首次使用才物理加载，恰好一次
    assert db_calls == [TABLES[0]]
    assert str(db_docs[0]) in analyzer._tables
    # tables_used 只列物理加载过的表
    assert set(result["analysis_meta"]["tables_used"]) == {str(db_docs[0]), str(excel_doc)}
    # 再次引用同一张表：不重复加载
    again = await agent._execute_tool(
        "aggregate", {"source": str(db_docs[0]), "group_by": ["region"],
                      "aggregations": [{"column": "amount", "function": "sum", "alias": "amount"}],
                      "output_var": "agg2"}, 9)
    assert again["success"] is True
    assert db_calls == [TABLES[0]]


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
@pytest.mark.asyncio
async def test_unreachable_connector_fails_whole_analysis_with_fixed_message(
        source_config, portal, tmp_path, monkeypatch):
    """连接器建连立即失败：分析整体失败并返回固定文案，失败后不再调用模型，
    结果不含产物/可复用清单/数据范围。

    SQL 测试容器的连接守卫在 IO 前拒绝一切非隔离测试库目标（testing_db_guard
    安全入口），「没有监听的端口」形态无法在此构造；改用同一建连边界上立即
    失败的认证错误（libpq 报 FATAL 角色不存在 → SQLAlchemy 包装为
    OperationalError，与连接被拒绝同属建连阶段失败，按规则归连接类）。
    """
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    key = _success(client.post("connectors", headers=auth,
                               json={**source_config, "name": "Dead test"}))["connector"]["id"]
    # 创建后改用必然不存在的角色：libpq 立即报 FATAL，不会等待连接超时
    _query("UPDATE data_connectors SET username = %s WHERE id = %s",
           ("no_such_role_p2_" + uuid.uuid4().hex[:8], key))
    dead_doc = _db_document(tenant, "订单", key, "orders",
                            [{"name": "region", "data_type": "text"}])

    monkeypatch.setattr("src.tools.data_analysis.analysis_agent.schedule_persist", lambda *_: None)
    meta = fetch_table_metadata_from_db(str(dead_doc), tenant, None, "main")
    assert meta and meta["source"]["type"] == "database"

    analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
    gateway = SimpleNamespace(chat_with_tools=AsyncMock(side_effect=[
        {"content": "", "tool_calls": [{"id": "c1", "name": "describe",
                                        "arguments": {"source": str(dead_doc)}}]},
    ]), get_model_name=lambda: "test", get_provider_name=lambda: "test")
    agent = AnalysisAgent(gateway, analyzer, "dead-int", [meta], tenant,
                          agent_id="main", lazy_table_ids={str(dead_doc)})
    result = await agent.run("分析订单")

    assert result["success"] is False
    assert result["error"] == "数据库无法连接，暂时无法分析"
    assert result["conclusion"] == result["error"]
    assert "no_such_role" not in result["error"]  # 不暴露账号/原始异常
    assert "artifacts" not in result
    assert "reusable_outputs" not in result
    assert "data_scopes" not in result
    assert "data_scope_note" not in result
    assert gateway.chat_with_tools.await_count == 1  # 失败后不再调用模型


# ============================================================
# Phase 3（数据分析大表）：§5.1 取数路由与分批 / §5.6 退回取样与说明（真实 PG + MySQL）
# ============================================================


def _read_full(connector, config, table_name, order_by="id"):
    """pd.read_sql 整表读取（对照基准）。"""
    engine = connector._create_engine(config)
    try:
        with engine.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(table_name)
            statement = f"SELECT * FROM {quoted}"
            if order_by:
                statement += f" ORDER BY {order_by}"
            return pd.read_sql(text(statement), conn)
    finally:
        engine.dispose()


def _assert_same_rows(frame, expected, skip_columns=()):
    """逐列比较 dtype 与取值；二进制列按字节比较（memoryview 不支持值相等）。"""
    assert list(frame.columns) == list(expected.columns)
    for col in frame.columns:
        assert frame[col].dtype == expected[col].dtype, col
    left = frame.drop(columns=list(skip_columns)).reset_index(drop=True)
    right = expected.drop(columns=list(skip_columns)).reset_index(drop=True)
    pd.testing.assert_frame_equal(left, right, check_exact=False)
    for col in skip_columns:
        assert [bytes(v) for v in frame[col]] == [bytes(v) for v in expected[col]], col


def _counting_connector(monkeypatch, config):
    """给 load_table 内建引擎挂 before_cursor_execute 语句计数。"""
    connector = DatabaseConnector()
    statements = []
    engine = connector._create_engine(config)

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    from sqlalchemy import event
    event.listen(engine, "before_cursor_execute", record)
    monkeypatch.setattr(
        DatabaseConnector, "_create_engine", lambda self, cfg: engine)
    return connector, statements, engine


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_pk_batches_full_read_matches_order_by(source_config, monkeypatch):
    """有单列主键：小批参数触发多批键集分批，结果与单条 ORDER BY 逐行一致
    （覆盖整数/bigint/浮点/decimal/定长变长字符串/date/timestamp/带时区
    timestamp/布尔/二进制/JSON 的 dtype 与取值；NULL 集中在头 1.2 万行）。"""
    connector, statements, engine = _counting_connector(monkeypatch, source_config)
    try:
        result = connector.load_table(source_config, "pk_big",
                                      cell_limit=1_000_000, batch_rows=8_000)
    finally:
        engine.dispose()
    assert result.truncated is False and result.fallback_reason is None
    frame = result.frame
    assert len(frame) == 25001
    # 对表发出的读取语句：1 条探测 + 4 批（8000×3 + 1001）；反射与估算只查系统
    # 目录（语句均带 LIMIT），全程没有 COUNT(*)
    read_statements = [s for s in statements if "LIMIT" in s]
    assert len(read_statements) == 5
    assert all("COUNT" not in statement.upper() for statement in statements)
    _assert_same_rows(frame, _read_full(connector, source_config, "pk_big"),
                      skip_columns=("binary_col",))


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_varchar_pk_keyset_batches(source_config):
    """varchar 主键：游标按字符串绑定，分批取回与 ORDER BY 一致。"""
    connector = DatabaseConnector()
    result = connector.load_table(source_config, "pk_varchar",
                                  cell_limit=1_000_000, batch_rows=5_000)
    assert result.truncated is False and result.fallback_reason is None
    assert len(result.frame) == 12001
    _assert_same_rows(result.frame, _read_full(connector, source_config, "pk_varchar"))


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_uuid_pk_keyset_batches(source_config):
    """uuid 主键（PostgreSQL 专属）：游标保持 uuid 对象绑定。"""
    connector = DatabaseConnector()
    result = connector.load_table(source_config, "pk_uuid",
                                  cell_limit=1_000_000, batch_rows=5_000)
    assert result.truncated is False and result.fallback_reason is None
    assert len(result.frame) == 12001
    _assert_same_rows(result.frame, _read_full(connector, source_config, "pk_uuid"))


@pytest.mark.parametrize("source_config", ["postgresql"], indirect=True)
def test_numeric_pk_single_pass_full_read(source_config):
    """NUMERIC(20,0) 主键（PostgreSQL 专属）：主键值超过 2^53，精度经 coerce_float
    不可靠，按无主键路径单条读取且与整表读取逐行一致（R10）。"""
    connector = DatabaseConnector()
    result = connector.load_table(source_config, "pk_numeric")
    assert result.truncated is False and result.fallback_reason is None
    assert result.path == "single"
    assert len(result.frame) == 12001
    _assert_same_rows(result.frame, _read_full(connector, source_config, "pk_numeric"))


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_no_pk_single_pass_matches_plain_read(source_config):
    """无单列主键：单条语句流式取回 limit_over（10001 行，无主键），与平读一致。"""
    connector = DatabaseConnector()
    result = connector.load_table(source_config, "limit_over")
    assert result.truncated is False and result.fallback_reason is None
    assert len(result.frame) == 10001
    expected = _read_full(connector, source_config, "limit_over", order_by="")
    assert list(result.frame["n"]) == list(expected["n"])
    assert result.frame["n"].dtype == expected["n"].dtype


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_over_limit_fallback_keeps_sample(source_config):
    """超限退回（小上限）：返回前 1 万行、原因 over_limit。"""
    connector = DatabaseConnector()
    # max_rows = 156000 // 15 = 10400 < 25001
    result = connector.load_table(source_config, "pk_big",
                                  cell_limit=156_000, batch_rows=9_000)
    assert result.truncated is True
    assert result.fallback_reason == "over_limit"
    assert len(result.frame) == 10_000


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
def test_timeout_fallback_keeps_sample(source_config, monkeypatch):
    """超时退回：时限被压到极小时大表读取退回取样，原因 timeout。"""
    monkeypatch.setattr("src.services.data_analysis.db_connector.BIG_READ_TIMEOUT_SECONDS", 1e-6)
    connector = DatabaseConnector()
    result = connector.load_table(source_config, "pk_big",
                                  cell_limit=1_000_000, batch_rows=8_000)
    assert result.truncated is True
    assert result.fallback_reason == "timeout"
    assert len(result.frame) == 10_000


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_small_table_single_statement_and_reason_scope(
        source_config, tmp_path, monkeypatch):
    """小表路径语句数不变（仅 1 条探测）；大表全流程 data_scope 带退回原因。"""
    connector, statements, engine = _counting_connector(monkeypatch, source_config)
    try:
        result = connector.load_table(source_config, "regional_orders")
        assert result.truncated is False and result.fallback_reason is None
        assert len(result.frame) == 3
        # 对表发出的语句只有 1 条探测（默认 schema 的目录查询与改动前一致，不计）
        read_statements = [s for s in statements if "LIMIT" in s]
        assert len(read_statements) == 1
        assert "regional_orders" in read_statements[0]
        assert all("COUNT" not in statement.upper() for statement in statements)
    finally:
        engine.dispose()

    analyzer = DataAnalyzer(tenant_id="t", workspace_dir=str(tmp_path))
    monkeypatch.setattr(
        "src.tools.data_analysis.data_analyzer.get_connector_config",
        lambda connector_id, tenant_id: dict(source_config))
    # 压小有主键取数上限（调用时读 settings），让 25001 行的 pk_big 触发超限退回
    from src.config.settings import settings as _app_settings
    monkeypatch.setattr(_app_settings.data_analysis, "large_table_cell_limit", 156_000)
    big_id = await analyzer.load_table({
        "table_id": "doc_big", "table_name": "pk_big",
        "source": {"type": "database", "connector_id": "c1",
                   "db_table_name": "pk_big", "owner_tenant_id": "t"},
    })
    scope = analyzer._table_meta[big_id]["data_scope"]
    assert scope["truncated"] is True
    assert scope["reason"] == "over_limit"
    assert analyzer.table_rows(big_id) == 10000
    from src.tools.data_analysis.analysis_agent import AnalysisAgent
    assert AnalysisAgent._describe_data_scopes([scope]).startswith("数据库读取达到行数上限")
    # 清洗落盘后按列读取照常可用（§5.4 与加载链路衔接）
    totals = analyzer.aggregate(big_id, ["int_col"], [
        {"column": "bigint_col", "function": "count", "alias": "cnt"}])
    assert len(totals) > 0
