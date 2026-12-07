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
    assert {t["table_name"] for t in tables} == set(TABLES)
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
