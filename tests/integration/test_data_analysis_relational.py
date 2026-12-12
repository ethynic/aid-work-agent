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


# ============================================================
# Phase 4（数据分析大表）：§5.7 快照缓存端到端 / §5.8 关联保护与 SQL 对照（真实 PG + MySQL）
# ============================================================


def _mysql_admin_engine():
    """共享 MySQL 验证实例的管理连接（root，空口令，仅用于建删样例表）。

    aid_rel_reader 只有 SELECT，建删表走 root；guard 只拦 psycopg2，不受影响。
    """
    from sqlalchemy import create_engine

    return create_engine("mysql+pymysql://root@127.0.0.1:3306/aid_relational_test")


def _pg_schema(source_config):
    """PostgreSQL 参数化夹具为本用例建的独立 schema（与角色同名）。"""
    return source_config["username"]


def _p4_create_tables(source_config):
    """创建 Phase 4 样例表：snapshot_big（1.2 万行）、join_left、join_right。

    join 两表带空键与重复键。MySQL 建在共享库，调用方必须在结束时删除
    （共享库的既有表集合精确断言见 test_connector_portal_to_authorized_runtime）。
    返回清理函数。
    """
    left_rows = [(1, 10), (1, 11), (2, 12), (3, None), (None, 14), (5, 15)]
    right_rows = [(1, 100), (2, 101), (2, 102), (None, 103), (4, 104)]
    if source_config["db_type"] == "postgresql":
        schema = sql.Identifier(_pg_schema(source_config))
        for table_name, ddl in (
            ("snapshot_big", "id BIGINT PRIMARY KEY, region VARCHAR(8), amount NUMERIC(12,2)"),
            ("join_left", "lid INT, lx INT"),
            ("join_right", "rid INT, ry INT"),
        ):
            _query(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(
                schema, sql.Identifier(table_name)))
            _query(sql.SQL("CREATE TABLE {}.{} ({})").format(
                schema, sql.Identifier(table_name), sql.SQL(ddl)))
        _query(sql.SQL(
            "INSERT INTO {}.snapshot_big SELECT g,"
            " CASE WHEN g %% 2 = 0 THEN 'east' ELSE 'west' END, g * 1.5"
            " FROM generate_series(1, 12000) s(g)").format(schema))
        for table_name, rows in (("join_left", left_rows), ("join_right", right_rows)):
            key_column, value_column = ("lid", "lx") if table_name == "join_left"                 else ("rid", "ry")
            _query(sql.SQL("INSERT INTO {}.{} ({}, {}) VALUES {}").format(
                schema, sql.Identifier(table_name),
                sql.Identifier(key_column), sql.Identifier(value_column),
                sql.SQL(", ".join("(%s, %s)" for _ in rows))),
                [v for row in rows for v in row])
        # 表由 postgres 超管建在角色同名 schema 内，须显式授权（与上方 fixture 同口径）
        _query(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, schema))
        _query(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, schema))

        def cleanup():
            for table_name in ("snapshot_big", "join_left", "join_right"):
                _query(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(
                    schema, sql.Identifier(table_name)))
        return cleanup

    # 共享库无本轮专属 schema：建删样例表走 root；装配中途失败也要删净已建表，
    # 否则残留表会击穿 test_connector_portal_to_authorized_runtime 的表集合精确断言
    created = []
    try:
        with _mysql_admin_engine().begin() as conn:
            conn.exec_driver_sql("SET SESSION cte_max_recursion_depth = 15000")
            for table_name, ddl in (
                ("snapshot_big", "id BIGINT PRIMARY KEY, region VARCHAR(8), amount DECIMAL(12,2)"),
                ("join_left", "lid INT, lx INT"),
                ("join_right", "rid INT, ry INT"),
            ):
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table_name}")
                conn.exec_driver_sql(f"CREATE TABLE {table_name} ({ddl})")
                created.append(table_name)
            # pymysql 对驱动级语句也做 % 插值，取模写作 %%
            conn.exec_driver_sql(
                "INSERT INTO snapshot_big WITH RECURSIVE seq AS"
                " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 12000)"
                " SELECT g, IF(g %% 2 = 0, 'east', 'west'), g * 1.5 FROM seq")
            for table_name, rows in (("join_left", left_rows), ("join_right", right_rows)):
                conn.exec_driver_sql(
                    f"INSERT INTO {table_name} VALUES " +
                    ",".join(["(%s, %s)"] * len(rows)),
                    tuple(v for row in rows for v in row))
    except Exception:
        with _mysql_admin_engine().begin() as conn:
            for table_name in created:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table_name}")
        raise

    def cleanup_mysql():
        with _mysql_admin_engine().begin() as conn:
            for table_name in ("snapshot_big", "join_left", "join_right"):
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table_name}")
    return cleanup_mysql


def _qualified(source_config, table_name, alias=""):
    """带 schema 限定的表名（PG 按用例 schema，MySQL 用默认库）。"""
    if source_config["db_type"] == "postgresql":
        name = f"{_pg_schema(source_config)}.{table_name}"
    else:
        name = table_name
    return f"{name} {alias}".strip()


def _register_one_table(client, auth, tenant, connector_id, table_name):
    """连接器导入并保存一张表的数据表文档，返回 (doc_id, 完整 metadata)。"""
    schemas = _success(client.post(f"connectors/{connector_id}/import", headers=auth,
                                   json={"table_names": [table_name]}))["schemas"]
    doc = _success(client.post("schemas", headers=auth, json=schemas[0]))["doc_id"]
    return str(doc), fetch_table_metadata_from_db(str(doc), tenant, None, "main")


def _rows_as_tuples(frame, columns):
    """DataFrame 行转多重集合（NaN -> None），供与 SQL 结果逐行对照。"""
    import collections
    counter = collections.Counter()
    for row in frame[columns].itertuples(index=False):
        counter[tuple(None if pd.isna(v) else v for v in row)] += 1
    return counter


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_snapshot_cache_end_to_end(source_config, portal, tmp_path, monkeypatch):
    """快照缓存端到端：第一次分析读源库，有效期内第二次分析不向源库发任何
    语句、聚合结果相同且回执标明来自缓存；有效期调成很短后第三次重新读库。"""
    from src.config.settings import settings

    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _p4_create_tables(source_config)
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "Snapshot cache test"}))["connector"]["id"]
        doc, meta = _register_one_table(client, auth, tenant, key, "snapshot_big")
        connector, statements, engine = _counting_connector(monkeypatch, source_config)
        try:
            analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
            table_id = await analyzer.load_table(meta)
            assert analyzer.table_rows(table_id) == 12000
            first_load_statements = len(statements)
            assert first_load_statements > 0
            assert analyzer._table_meta[table_id]["data_from_cache"] is False
            assert analyzer._table_meta[table_id]["data_time"] > 0

            # 快照已发布；元信息只含行数/列/取数时间，不含连接信息
            from src.services.data_analysis.table_snapshot_cache import TableSnapshotCache
            source = meta["source"]
            paths = TableSnapshotCache._paths(source["owner_tenant_id"],
                                              source["connector_id"], "snapshot_big")
            with open(paths["meta"], "r", encoding="utf-8") as f:
                data_file = json.load(f)["data_file"]
            assert os.path.isfile(os.path.join(paths["dir"], data_file))
            assert os.path.isfile(paths["meta"])
            with open(paths["meta"], "r", encoding="utf-8") as f:
                snapshot_meta = json.load(f)
            assert snapshot_meta["rows"] == 12000
            assert snapshot_meta["data_time"] == analyzer._table_meta[table_id]["data_time"]
            assert "password" not in json.dumps(snapshot_meta)
            assert source_config["database_name"] not in json.dumps(snapshot_meta)

            first_agg = analyzer.aggregate(table_id, ["region"], [
                {"column": "amount", "function": "sum", "alias": "amount_sum"}])

            # 有效期内第二次分析：不向源库发任何语句，聚合结果相同，回执标明来自缓存
            analyzer2 = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
            table_id2 = await analyzer2.load_table(meta)
            assert len(statements) == first_load_statements
            assert analyzer2.table_rows(table_id2) == 12000
            hit_meta = analyzer2._table_meta[table_id2]
            assert hit_meta["data_from_cache"] is True
            assert hit_meta["data_time"] == snapshot_meta["data_time"]
            second_agg = analyzer2.aggregate(table_id2, ["region"], [
                {"column": "amount", "function": "sum", "alias": "amount_sum"}])
            pd.testing.assert_frame_equal(first_agg, second_agg)

            agent = AnalysisAgent(None, analyzer2, "p4-cache-receipt", [meta], tenant,
                                  agent_id="main")
            agent._loaded_table_ids.add(str(doc))
            receipt = await agent._handle_load_table(str(doc))
            assert receipt["data_from_cache"] is True
            assert receipt["data_note"].startswith("数据取自缓存快照")
            assert receipt["data_time"]
            assert "large_table_note" in receipt

            # 有效期调成很短：快照过期，第三次分析重新读库
            monkeypatch.setattr(settings.data_analysis, "snapshot_ttl_seconds", 1)
            import time as _time
            _time.sleep(1.1)
            analyzer3 = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
            table_id3 = await analyzer3.load_table(meta)
            assert len(statements) > first_load_statements
            assert analyzer3._table_meta[table_id3]["data_from_cache"] is False
        finally:
            engine.dispose()
    finally:
        cleanup()


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_merge_protection_matches_sql_join(source_config, portal, tmp_path):
    """关联保护与 SQL 对照：left/inner/right 与 LEFT/INNER/RIGHT JOIN 一致
    （PostgreSQL 上 outer 与 FULL OUTER JOIN 一致），空键不参与关联、重复键
    正确展开；指定列关联与 SQL 选择同样列一致；MySQL 样例表结束时删除。"""
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _p4_create_tables(source_config)
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "Merge protection test"}))["connector"]["id"]
        left_doc, left_meta = _register_one_table(client, auth, tenant, key, "join_left")
        right_doc, right_meta = _register_one_table(client, auth, tenant, key, "join_right")
        analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
        left_id = await analyzer.load_table(left_meta)
        right_id = await analyzer.load_table(right_meta)

        engine = DatabaseConnector()._create_engine(source_config)
        try:
            def sql_rows(join_sql):
                return pd.read_sql(text(
                    f"SELECT l.lid, l.lx, r.rid, r.ry FROM "
                    f"{_qualified(source_config, 'join_left', 'l')} {join_sql} "
                    f"{_qualified(source_config, 'join_right', 'r')} ON l.lid = r.rid"), engine)

            hows = [("left", "LEFT JOIN"), ("inner", "INNER JOIN"), ("right", "RIGHT JOIN")]
            if source_config["db_type"] == "postgresql":
                hows.append(("outer", "FULL OUTER JOIN"))
            columns = ["lid", "lx", "rid", "ry"]
            for how, join_sql in hows:
                result = analyzer.merge(left_id, right_id, "lid", "rid", how=how)
                assert list(result.columns) == columns, how
                assert _rows_as_tuples(result, columns) == _rows_as_tuples(sql_rows(join_sql), columns), how
                # 回执带匹配情况，且未匹配口径自洽
                info = result.attrs["merge_info"]
                assert info["result_rows"] == len(result)
                assert info["left_unmatched"] == info["left_rows"] - info["left_matched"]
                assert info["right_unmatched"] == info["right_rows"] - info["right_matched"]

            # 指定列关联与 SQL 选择同样列一致（两侧只读关联列加指定列）
            for how, join_sql in hows:
                result = analyzer.merge(left_id, right_id, "lid", "rid", how=how,
                                        left_columns=["lx"], right_columns=["ry"])
                assert list(result.columns) == columns, how
                assert _rows_as_tuples(result, columns) == _rows_as_tuples(sql_rows(join_sql), columns), how
        finally:
            engine.dispose()
    finally:
        cleanup()

    if source_config["db_type"] == "mysql":
        # 样例表删除后共享库不再包含它们（test_connector_portal_to_authorized_runtime
        # 的既有表集合精确断言依赖此清理）
        tables = DatabaseConnector().list_tables(source_config)
        names = {t["table_name"] for t in tables}
        assert not ({"snapshot_big", "join_left", "join_right"} & names)


# ============================================================
# 独立测试子智能体补充（Phase 4）：更丰富的键类型 SQL 对照 + 真实执行路径
# ============================================================

# 左右样例行：字符串键含大小写不同（PostgreSQL 大小写敏感可比对；MySQL 默认
# 排序规则不分大小写，语义不同，MySQL 侧去掉大小写行）、空字符串键、重复键、
# 单边键、NULL 键；数值与日期作载荷列。
_RJ_LEFT_ROWS = [
    ("a", "10.50", "2026-01-01"),
    ("A", "11.00", None),
    ("", "12.00", "2026-01-03"),
    ("b", None, None),
    ("dup", "13.00", "2026-01-05"),
    ("dup", "14.00", None),
    ("zz", "15.00", "2026-01-06"),
    (None, "16.00", "2026-01-07"),
    ("甲", "17.00", None),
]
_RJ_RIGHT_ROWS = [
    ("a", "100.00", "2026-02-01"),
    ("A", "101.00", None),
    ("", None, "2026-02-03"),
    ("b", "103.00", None),
    ("dup", "104.00", "2026-02-05"),
    ("dup", "105.00", "2026-02-06"),
    ("dup", "106.00", None),
    ("q", "107.00", "2026-02-08"),
    (None, "108.00", None),
    ("乙", None, "2026-02-10"),
]
# 日期键样例（单独一对表，关联列即日期）：含 NULL、重复、单边
_RJ_DATE_LEFT = [("2026-01-01", 1), ("2026-01-02", 2), ("2026-01-02", 3),
                 (None, 4), ("2026-01-09", 5)]
_RJ_DATE_RIGHT = [("2026-01-02", 10), ("2026-01-02", 11), ("2026-01-03", 12),
                  (None, 13), ("2026-01-08", 14)]


def _rj_create_tables(source_config):
    """创建字符串键与日期键样例表，返回清理函数（MySQL 表必须删净）。"""
    rows_left, rows_right = _RJ_LEFT_ROWS, _RJ_RIGHT_ROWS
    if source_config["db_type"] == "mysql":
        # MySQL 默认排序规则大小写不敏感，'a' 与 'A' 会被 JOIN 判等而 pandas 不会，
        # 两侧语义不同（既有 merge 语义，非 Phase 4 引入）：MySQL 侧去掉大小写行
        rows_left = [r for r in rows_left if r[0] != "A"]
        rows_right = [r for r in rows_right if r[0] != "A"]
        with _mysql_admin_engine().begin() as conn:
            for name, ddl in (
                ("rj_left", "lid VARCHAR(8), lx DECIMAL(10,2), ld DATE"),
                ("rj_right", "rid VARCHAR(8), ry DECIMAL(10,2), rd DATE"),
                ("rj_date_l", "ld DATE, lv INT"),
                ("rj_date_r", "rd DATE, rv INT"),
            ):
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
                conn.exec_driver_sql(f"CREATE TABLE {name} ({ddl})")
            for name, columns, rows in (
                ("rj_left", ("lid", "lx", "ld"), rows_left),
                ("rj_right", ("rid", "ry", "rd"), rows_right),
                ("rj_date_l", ("ld", "lv"), _RJ_DATE_LEFT),
                ("rj_date_r", ("rd", "rv"), _RJ_DATE_RIGHT),
            ):
                placeholders = ",".join(["%s"] * len(columns))
                conn.exec_driver_sql(
                    f"INSERT INTO {name} ({','.join(columns)}) VALUES "
                    + ",".join([f"({placeholders})"] * len(rows)),
                    tuple(v for row in rows for v in row))

        def cleanup_mysql():
            with _mysql_admin_engine().begin() as conn:
                for name in ("rj_left", "rj_right", "rj_date_l", "rj_date_r"):
                    conn.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
        return cleanup_mysql

    schema = sql.Identifier(_pg_schema(source_config))
    for name, ddl in (
        ("rj_left", "lid VARCHAR(8), lx NUMERIC(10,2), ld DATE"),
        ("rj_right", "rid VARCHAR(8), ry NUMERIC(10,2), rd DATE"),
        ("rj_date_l", "ld DATE, lv INT"),
        ("rj_date_r", "rd DATE, rv INT"),
    ):
        _query(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(schema, sql.Identifier(name)))
        _query(sql.SQL("CREATE TABLE {}.{} ({})").format(schema, sql.Identifier(name), sql.SQL(ddl)))
    for name, columns, rows in (
        ("rj_left", ("lid", "lx", "ld"), rows_left),
        ("rj_right", ("rid", "ry", "rd"), rows_right),
        ("rj_date_l", ("ld", "lv"), _RJ_DATE_LEFT),
        ("rj_date_r", ("rd", "rv"), _RJ_DATE_RIGHT),
    ):
        ph = "(%s, %s, %s)" if len(columns) == 3 else "(%s, %s)"
        _query(sql.SQL("INSERT INTO {}.{} ({}) VALUES {}").format(
            schema, sql.Identifier(name),
            sql.SQL(", ").join(sql.Identifier(c) for c in columns),
            sql.SQL(", ").join(sql.SQL(ph) for _ in rows)),
            [v for row in rows for v in row])
    _query(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, schema))

    def cleanup_pg():
        for name in ("rj_left", "rj_right", "rj_date_l", "rj_date_r"):
            _query(sql.SQL("DROP TABLE IF EXISTS {}.{}").format(schema, sql.Identifier(name)))
    return cleanup_pg


def _normalize_join_value(v):
    """DataFrame 与 SQL 读回的跨表示归一：NaT/NaN -> None；date/timestamp -> ISO 串；
    Decimal 保留（等值哈希一致）。"""
    if v is None or (not isinstance(v, (str, bytes)) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    import datetime as _dt
    if isinstance(v, _dt.datetime):
        return v.date().isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    return v


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_t4_merge_matches_sql_with_rich_key_types(source_config, portal, tmp_path):
    """更丰富的键类型与 SQL 对照（独立补充）：空键在左右两侧、重复键、字符串键、
    空字符串键、大小写不同的键、单边键、数值/日期载荷；日期作关联列单独一对表；
    指定列关联与 SQL 选择同样列一致。outer 只在 PostgreSQL 上与 FULL OUTER JOIN 对照。"""
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _rj_create_tables(source_config)
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "T4 rich keys"}))["connector"]["id"]
        left_doc, left_meta = _register_one_table(client, auth, tenant, key, "rj_left")
        right_doc, right_meta = _register_one_table(client, auth, tenant, key, "rj_right")
        date_l_doc, date_l_meta = _register_one_table(client, auth, tenant, key, "rj_date_l")
        date_r_doc, date_r_meta = _register_one_table(client, auth, tenant, key, "rj_date_r")
        analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
        left_id = await analyzer.load_table(left_meta)
        right_id = await analyzer.load_table(right_meta)
        date_l_id = await analyzer.load_table(date_l_meta)
        date_r_id = await analyzer.load_table(date_r_meta)

        from src.tools.data_analysis.data_analyzer import _estimate_merge_rows
        engine = DatabaseConnector()._create_engine(source_config)
        try:
            def sql_rows(select_sql):
                return pd.read_sql(text(select_sql), engine)

            def norm(frame, columns):
                import collections
                counter = collections.Counter()
                for row in frame[columns].itertuples(index=False):
                    counter[tuple(_normalize_join_value(v) for v in row)] += 1
                return counter

            hows = [("left", "LEFT JOIN"), ("inner", "INNER JOIN"), ("right", "RIGHT JOIN")]
            if source_config["db_type"] == "postgresql":
                hows.append(("outer", "FULL OUTER JOIN"))

            # 字符串键（含空串、NULL、重复、单边；大小写行仅 PostgreSQL 有）
            # 字符串键（含空串、NULL、重复、单边；大小写行仅 PostgreSQL 有）。
            # 表加载时的值清洗把空串按缺失标记置为 NULL（value_cleaner 既有语义，
            # 非 Phase 4 引入），SQL 侧用 NULLIF 对齐清洗后的口径再对照。
            for how, join_sql in hows:
                result = analyzer.merge(left_id, right_id, "lid", "rid", how=how)
                expected = sql_rows(
                    f"SELECT NULLIF(l.lid, '') AS lid, l.lx, NULLIF(r.rid, '') AS rid, r.ry FROM "
                    f"{_qualified(source_config, 'rj_left', 'l')} {join_sql} "
                    f"{_qualified(source_config, 'rj_right', 'r')} ON NULLIF(l.lid,'') = NULLIF(r.rid,'')")
                assert norm(result, ["lid", "lx", "rid", "ry"]) == \
                    norm(expected, ["lid", "lx", "rid", "ry"]), how
                info = result.attrs["merge_info"]
                assert info["result_rows"] == len(result)
                assert info["left_unmatched"] == info["left_rows"] - info["left_matched"]
                assert info["right_unmatched"] == info["right_rows"] - info["right_matched"]
                # 指定列关联与 SQL 选择同样列一致（载荷含数值与日期列）
                result2 = analyzer.merge(left_id, right_id, "lid", "rid", how=how,
                                         left_columns=["lx", "ld"], right_columns=["ry", "rd"])
                expected2 = sql_rows(
                    f"SELECT NULLIF(l.lid, '') AS lid, l.lx, l.ld, NULLIF(r.rid, '') AS rid, r.ry, r.rd FROM "
                    f"{_qualified(source_config, 'rj_left', 'l')} {join_sql} "
                    f"{_qualified(source_config, 'rj_right', 'r')} ON NULLIF(l.lid,'') = NULLIF(r.rid,'')")
                assert list(result2.columns) == ["lid", "lx", "ld", "rid", "ry", "rd"], how
                assert norm(result2, list(result2.columns)) == \
                    norm(expected2, list(expected2.columns)), f"{how} with columns"

            # 日期作关联列：NULL 日期不参与关联，重复日期正确展开，预检与实际一致
            for how, join_sql in hows:
                result = analyzer.merge(date_l_id, date_r_id, "ld", "rd", how=how)
                expected = sql_rows(
                    f"SELECT l.ld, l.lv, r.rd, r.rv FROM "
                    f"{_qualified(source_config, 'rj_date_l', 'l')} {join_sql} "
                    f"{_qualified(source_config, 'rj_date_r', 'r')} ON l.ld = r.rd")
                assert norm(result, ["ld", "lv", "rd", "rv"]) == \
                    norm(expected, ["ld", "lv", "rd", "rv"]), f"date-key {how}"
                est, _, _ = _estimate_merge_rows(
                    analyzer._resolve_source(date_l_id, columns=["ld"])["ld"],
                    analyzer._resolve_source(date_r_id, columns=["rd"])["rd"], how)
                assert est == len(result), f"date-key estimate {how}"
        finally:
            engine.dispose()
    finally:
        cleanup()

    if source_config["db_type"] == "mysql":
        tables = DatabaseConnector().list_tables(source_config)
        names = {t["table_name"] for t in tables}
        assert not ({"rj_left", "rj_right", "rj_date_l", "rj_date_r"} & names)


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_t4_real_path_cache_and_merge_via_agent_run(source_config, portal, tmp_path, monkeypatch):
    """真实执行路径（独立补充）：AnalysisAgent.run 三步走通——首次加载大表回执带
    large_table_note；第二次分析命中缓存（回执 data_from_cache=true、不向源库发
    任何语句）；关联返回带 merge_info 与两表取数时间；最终聚合与直接 SQL 一致。"""
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _p4_create_tables(source_config)
    engine = None
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "T4 real path"}))["connector"]["id"]
        if source_config["db_type"] == "postgresql":
            schema = sql.Identifier(_pg_schema(source_config))
            _query(sql.SQL("DROP TABLE IF EXISTS {}.rp_dim").format(schema))
            _query(sql.SQL("CREATE TABLE {}.rp_dim (region VARCHAR(8), region_name VARCHAR(16))").format(schema))
            _query(sql.SQL("INSERT INTO {}.rp_dim VALUES ('east','东区'),('west','西区')").format(schema))
            _query(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, schema))
        else:
            with _mysql_admin_engine().begin() as conn:
                conn.exec_driver_sql("DROP TABLE IF EXISTS rp_dim")
                conn.exec_driver_sql(
                    "CREATE TABLE rp_dim (region VARCHAR(8), region_name VARCHAR(16))")
                conn.exec_driver_sql("INSERT INTO rp_dim VALUES ('east','东区'),('west','西区')")

        big_doc, big_meta = _register_one_table(client, auth, tenant, key, "snapshot_big")
        dim_doc, dim_meta = _register_one_table(client, auth, tenant, key, "rp_dim")
        connector, statements, engine = _counting_connector(monkeypatch, source_config)

        def _capture_tool_results(responses):
            """脚本化网关：记录每轮 messages 里的 tool 结果（JSON 解析）。"""
            calls = []

            async def chat_with_tools(**kwargs):
                captured = []
                for m in kwargs.get("messages", []):
                    if m.get("role") == "tool":
                        try:
                            captured.append(json.loads(m["content"]))
                        except (KeyError, ValueError):
                            pass
                calls.append(captured)
                return responses[len(calls) - 1]

            gateway = SimpleNamespace(
                chat_with_tools=chat_with_tools,
                get_model_name=lambda: "test", get_provider_name=lambda: "test")
            return gateway, calls

        metas = [big_meta, dim_meta]

        # ---------- 第一次分析：延迟加载大表与维表 → 关联 → 聚合 ----------
        responses = [
            {"content": "", "tool_calls": [{"id": "c1", "name": "load_table",
             "arguments": {"table_id": str(big_doc)}}]},
            {"content": "", "tool_calls": [{"id": "c2", "name": "merge",
             "arguments": {"left_ref": str(big_doc), "right_ref": str(dim_doc),
                           "left_on": "region", "right_on": "region", "how": "left",
                           "left_columns": ["amount"], "right_columns": ["region_name"],
                           "output_var": "joined"}}]},
            {"content": "", "tool_calls": [{"id": "c3", "name": "aggregate",
             "arguments": {"source": "joined", "group_by": ["region_name"],
                           "aggregations": [{"column": "amount", "function": "sum", "alias": "total"}],
                           "output_var": "final"}}]},
            {"content": "按区域统计完成"},
        ]
        gateway, calls = _capture_tool_results(responses)
        analyzer1 = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path / "a1"))
        agent1 = AnalysisAgent(gateway, analyzer1, "t4-real-1", metas, tenant,
                               agent_id="main", lazy_table_ids={str(big_doc), str(dim_doc)})
        result1 = await agent1.run("大表按区域名统计金额")
        assert result1["success"] is True, result1.get("error")

        load_receipt = next(r for c in calls for r in c
                            if r.get("table_id") == str(big_doc) and r.get("large_table_note"))
        assert "large_table_note" in load_receipt
        # 未命中缓存：回执只带 data_time，无 data_from_cache / data_note（任务书 C.1 口径）
        assert "data_from_cache" not in load_receipt
        assert "data_note" not in load_receipt
        assert load_receipt["data_time"]
        merge_receipt = next(r for c in calls for r in c if "merge_info" in r)
        info = merge_receipt["merge_info"]
        assert info["left_rows"] == 12000
        assert info["result_rows"] == info["left_rows"]  # left join 每行恰好一个区域
        assert info["left_matched"] == 12000
        assert info["left_unmatched"] == 0
        assert info["left_data_time"] and info["right_data_time"]
        assert "请检查关联键" not in merge_receipt["hint"]

        # 最终聚合与直接对源库执行 SQL 一致
        final = analyzer1._resolve_source("final")
        got = {row.region_name: float(row.total) for row in final.itertuples(index=False)}
        with engine.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier("snapshot_big")
            rows = conn.execute(text(
                f"SELECT CASE WHEN region = 'east' THEN '东区' ELSE '西区' END AS region_name,"
                f" SUM(amount) FROM {quoted} GROUP BY 1"))
            expected = {row[0]: float(row[1]) for row in rows}
        assert got == expected

        # ---------- 第二次分析：有效期内命中缓存 ----------
        stmts_before = len(statements)
        assert stmts_before > 0
        responses2 = [
            {"content": "", "tool_calls": [{"id": "d1", "name": "load_table",
             "arguments": {"table_id": str(big_doc)}}]},
            {"content": "", "tool_calls": [{"id": "d2", "name": "aggregate",
             "arguments": {"source": str(big_doc), "group_by": ["region"],
                           "aggregations": [{"column": "amount", "function": "sum", "alias": "total"}],
                           "output_var": "final2"}}]},
            {"content": "缓存命中统计完成"},
        ]
        gateway2, calls2 = _capture_tool_results(responses2)
        analyzer2 = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path / "a2"))
        agent2 = AnalysisAgent(gateway2, analyzer2, "t4-real-2", metas, tenant,
                               agent_id="main", lazy_table_ids={str(big_doc)})
        result2 = await agent2.run("再次按区域统计金额")
        assert result2["success"] is True, result2.get("error")
        load_receipt2 = next(r for c in calls2 for r in c
                             if r.get("table_id") == str(big_doc))
        assert load_receipt2.get("data_from_cache") is True
        assert load_receipt2.get("data_note", "").startswith("数据取自缓存快照")
        assert load_receipt2.get("data_time") == load_receipt.get("data_time")
        # 加载未向源库发任何语句（第二次分析全程也没有再读源库）
        assert len(statements) == stmts_before
    finally:
        if source_config["db_type"] == "mysql":
            with _mysql_admin_engine().begin() as conn:
                conn.exec_driver_sql("DROP TABLE IF EXISTS rp_dim")
        if engine is not None:
            engine.dispose()
        cleanup()


# ============================================================
# P1 评审修复（设计 §5.12）：aggregate 带 filters 的条件聚合（真实 PG + MySQL）
# ============================================================


def _p1_create_paid_orders(source_config):
    """创建条件聚合样例表 paid_orders（2 万行，主键 id）：前 1 万行 east、后 1 万
    行 west；每区域一半 paid；金额随行号变化（只统计部分匹配行时结果必然不同）。
    PostgreSQL 建在本用例 schema，MySQL 建在共享库（建删走 root）；调用方必须
    在结束时删除。返回清理函数。"""
    if source_config["db_type"] == "postgresql":
        schema = sql.Identifier(_pg_schema(source_config))
        _query(sql.SQL("DROP TABLE IF EXISTS {}.paid_orders").format(schema))
        _query(sql.SQL(
            "CREATE TABLE {}.paid_orders ("
            " id BIGINT PRIMARY KEY, region VARCHAR(8), status VARCHAR(8), amount NUMERIC(12,2))"
        ).format(schema))
        _query(sql.SQL(
            "INSERT INTO {}.paid_orders SELECT g,"
            " CASE WHEN g <= 10000 THEN 'east' ELSE 'west' END,"
            " CASE WHEN g %% 2 = 1 THEN 'paid' ELSE 'unpaid' END,"
            " ROUND((g %% 97) * 1.5, 2)"
            " FROM generate_series(1, 20000) s(g)").format(schema))
        # 表由 postgres 超管建在角色同名 schema 内，须显式授权（与上方 fixture 同口径）
        _query(sql.SQL("GRANT SELECT ON {}.paid_orders TO {}").format(
            schema, sql.Identifier(_pg_schema(source_config))))

        def cleanup():
            _query(sql.SQL("DROP TABLE IF EXISTS {}.paid_orders").format(schema))
        return cleanup

    created = []
    try:
        with _mysql_admin_engine().begin() as conn:
            conn.exec_driver_sql("DROP TABLE IF EXISTS paid_orders")
            conn.exec_driver_sql(
                "CREATE TABLE paid_orders ("
                " id BIGINT PRIMARY KEY, region VARCHAR(8), status VARCHAR(8), amount DECIMAL(12,2))")
            created.append("paid_orders")
            # pymysql 对驱动级语句也做 % 插值，取模写作 %%
            conn.exec_driver_sql("SET SESSION cte_max_recursion_depth = 20001")
            conn.exec_driver_sql(
                "INSERT INTO paid_orders WITH RECURSIVE seq AS"
                " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 20000)"
                " SELECT g, IF(g <= 10000, 'east', 'west'),"
                " IF(g %% 2 = 1, 'paid', 'unpaid'), ROUND((g %% 97) * 1.5, 2) FROM seq")
    except Exception:
        with _mysql_admin_engine().begin() as conn:
            for table_name in created:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table_name}")
        raise

    def cleanup_mysql():
        with _mysql_admin_engine().begin() as conn:
            conn.exec_driver_sql("DROP TABLE IF EXISTS paid_orders")
    return cleanup_mysql


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_filtered_aggregate_matches_sql_group_by(source_config, portal, tmp_path):
    """设计 §5.12：2 万行订单表真实加载后 aggregate 带 filters 按区域条件汇总，
    结果与测试侧直接查库的全量 GROUP BY 对照一致；过滤列既非分组列也非聚合列。"""
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _p1_create_paid_orders(source_config)
    engine = None
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "Filtered aggregate test"}
                                   ))["connector"]["id"]
        doc, meta = _register_one_table(client, auth, tenant, key, "paid_orders")
        analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
        table_id = await analyzer.load_table(meta)
        # 全量加载（有单列主键，2 万行不退回取样）
        assert analyzer.table_rows(table_id) == 20000
        assert not analyzer._table_meta[table_id].get("data_scope")

        result = analyzer.aggregate(table_id, ["region"], [
            {"column": "amount", "function": "sum", "alias": "total"},
            {"column": "amount", "function": "count", "alias": "cnt"},
        ], filters=[{"column": "status", "op": "eq", "value": "paid"}])
        got = {row.region: (int(row.cnt), float(row.total))
               for row in result.itertuples(index=False)}
        assert set(got) == {"east", "west"}
        assert all(cnt == 5000 for cnt, _ in got.values())

        connector = DatabaseConnector()
        engine = connector._create_engine(source_config)
        try:
            with engine.connect() as conn:
                quoted = conn.dialect.identifier_preparer.quote_identifier("paid_orders")
                rows = conn.execute(text(
                    f"SELECT region, COUNT(*), SUM(amount) FROM {quoted}"
                    f" WHERE status = 'paid' GROUP BY region"))
                expected = {row[0]: (int(row[1]), float(row[2])) for row in rows}
        finally:
            engine.dispose()
            engine = None
        assert got == expected

        # 不带 filters 的行为与旧版一致：全表按区域计数（2 万行，两区域各 1 万）
        plain = analyzer.aggregate(table_id, ["region"], [
            {"column": "amount", "function": "count", "alias": "cnt"}])
        assert {row.region: int(row.cnt) for row in plain.itertuples(index=False)} == {
            "east": 10000, "west": 10000}
    finally:
        if engine is not None:
            engine.dispose()
        cleanup()


def _p1b_create_probe_orders(source_config):
    """创建条件聚合探针表 p1b_probe_orders（4000 行，主键 id）：金额全表唯一、
    status 含 paid/unpaid/refunded/NULL、amount 含 NULL（独立测试子智能体补充，
    覆盖 5.12 真实库空值与多状态对照；调用方必须在结束时删除）。"""
    # %% 占位转义：psycopg2 参数化与 pymysql 驱动级语句都会做 % 插值
    amount_expr = "CASE WHEN g %% 10 = 0 THEN NULL ELSE ROUND(g * 1.07, 2) END"
    status_expr = ("CASE WHEN g %% 4 = 1 THEN 'paid' WHEN g %% 4 = 2 THEN 'unpaid'"
                   " WHEN g %% 4 = 3 THEN 'refunded' ELSE NULL END")
    if source_config["db_type"] == "postgresql":
        schema = sql.Identifier(_pg_schema(source_config))
        _query(sql.SQL("DROP TABLE IF EXISTS {}.p1b_probe_orders").format(schema))
        _query(sql.SQL(
            "CREATE TABLE {}.p1b_probe_orders ("
            " id BIGINT PRIMARY KEY, region VARCHAR(8), status VARCHAR(8), amount NUMERIC(12,2))"
        ).format(schema))
        _query(sql.SQL(
            "INSERT INTO {}.p1b_probe_orders SELECT g,"
            " CASE WHEN g %% 3 = 0 THEN 'east' WHEN g %% 3 = 1 THEN 'west' ELSE 'north' END,"
            " " + status_expr + ", " + amount_expr +
            " FROM generate_series(1, 4000) s(g)").format(schema))
        _query(sql.SQL("GRANT SELECT ON {}.p1b_probe_orders TO {}").format(
            schema, sql.Identifier(_pg_schema(source_config))))

        def cleanup():
            _query(sql.SQL("DROP TABLE IF EXISTS {}.p1b_probe_orders").format(schema))
        return cleanup

    created = []
    try:
        with _mysql_admin_engine().begin() as conn:
            conn.exec_driver_sql("DROP TABLE IF EXISTS p1b_probe_orders")
            conn.exec_driver_sql(
                "CREATE TABLE p1b_probe_orders ("
                " id BIGINT PRIMARY KEY, region VARCHAR(8), status VARCHAR(8), amount DECIMAL(12,2))")
            created.append("p1b_probe_orders")
            conn.exec_driver_sql("SET SESSION cte_max_recursion_depth = 4001")
            # MySQL 的 ROUND 对 DECIMAL 输入与 PG NUMERIC 一致保留两位小数
            conn.exec_driver_sql(
                "INSERT INTO p1b_probe_orders WITH RECURSIVE seq AS"
                " (SELECT 1 AS g UNION ALL SELECT g+1 FROM seq WHERE g < 4000)"
                " SELECT g,"
                " IF(g %% 3 = 0, 'east', IF(g %% 3 = 1, 'west', 'north')),"
                " " + status_expr + ", " + amount_expr + " FROM seq")
    except Exception:
        with _mysql_admin_engine().begin() as conn:
            for table_name in created:
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table_name}")
        raise

    def cleanup_mysql():
        with _mysql_admin_engine().begin() as conn:
            conn.exec_driver_sql("DROP TABLE IF EXISTS p1b_probe_orders")
    return cleanup_mysql


@pytest.mark.parametrize("source_config", ("postgresql", "mysql"), indirect=True)
@pytest.mark.asyncio
async def test_filtered_aggregate_null_and_multi_status(source_config, portal, tmp_path):
    """设计 §5.12 补充对照：真实库空值（status/amount NULL）与多状态下的条件聚合，
    与测试侧直接查库的全量 GROUP BY 对照；覆盖 eq / is(NULL) / in 三类过滤。"""
    client, ((tenant, auth), (_other_tenant, _other_auth)) = portal
    cleanup = _p1b_create_probe_orders(source_config)
    engine = None
    try:
        key = _success(client.post("connectors", headers=auth,
                                   json={**source_config, "name": "P1b probe"}
                                   ))["connector"]["id"]
        doc, meta = _register_one_table(client, auth, tenant, key, "p1b_probe_orders")
        analyzer = DataAnalyzer(tenant_id=tenant, workspace_dir=str(tmp_path))
        table_id = await analyzer.load_table(meta)
        assert analyzer.table_rows(table_id) == 4000
        assert not analyzer._table_meta[table_id].get("data_scope")

        connector = DatabaseConnector()
        engine = connector._create_engine(source_config)
        try:
            with engine.connect() as conn:
                quoted = conn.dialect.identifier_preparer.quote_identifier("p1b_probe_orders")

                def sql_agg(where):
                    rows = conn.execute(text(
                        f"SELECT region, COUNT(amount), SUM(amount) FROM {quoted}"
                        f" WHERE {where} GROUP BY region"))
                    return {r[0]: (int(r[1]), float(r[2])) for r in rows}

                # eq：已支付订单（amount NULL 不参与 COUNT/SUM，pandas 与 SQL 一致跳过）
                got = analyzer.aggregate(table_id, ["region"], [
                    {"column": "amount", "function": "sum", "alias": "total"},
                    {"column": "amount", "function": "count", "alias": "cnt"},
                ], filters=[{"column": "status", "op": "eq", "value": "paid"}])
                assert {r.region: (int(r.cnt), float(r.total))
                        for r in got.itertuples(index=False)} == sql_agg("status = 'paid'")

                # is(NULL)：status 为空的订单
                got2 = analyzer.aggregate(table_id, ["region"], [
                    {"column": "amount", "function": "sum", "alias": "total"},
                    {"column": "amount", "function": "count", "alias": "cnt"},
                ], filters=[{"column": "status", "op": "is", "value": None}])
                assert {r.region: (int(r.cnt), float(r.total))
                        for r in got2.itertuples(index=False)} == sql_agg("status IS NULL")

                # in：paid 与 refunded 合并统计
                got3 = analyzer.aggregate(table_id, ["region"], [
                    {"column": "amount", "function": "sum", "alias": "total"},
                    {"column": "amount", "function": "count", "alias": "cnt"},
                ], filters=[{"column": "status", "op": "in", "value": ["paid", "refunded"]}])
                assert {r.region: (int(r.cnt), float(r.total))
                        for r in got3.itertuples(index=False)} == \
                    sql_agg("status IN ('paid', 'refunded')")
        finally:
            engine.dispose()
            engine = None
    finally:
        if engine is not None:
            engine.dispose()
        cleanup()
