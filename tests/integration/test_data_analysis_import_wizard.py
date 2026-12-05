"""导入向导接口增量：真实 PostgreSQL（隔离测试库）下的表注释、已导入标记、
source_meta 对齐、连接器已导入表、name-index 与上传 SSE 事件。

不调用远程 LLM / embedding（stub embedding 与 extract_schema）。
"""

from datetime import datetime, timedelta
import importlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
from psycopg2 import sql
import pytest
from unittest.mock import AsyncMock

from scripts.testing_db_guard import SAFE_NO_DB_URL, target_url
from src.api import data_analysis
from src.db.database import get_db_connection
from src.saas.middleware import TenantContextMiddleware
from src.services.data_analysis import schema_saver


pytestmark = pytest.mark.integration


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
    target = target_url(url)
    name = sql.Identifier("aid_imp_" + uuid.uuid4().hex[:12])
    _query(sql.SQL("CREATE ROLE {} LOGIN").format(name))
    try:
        _query(sql.SQL("CREATE SCHEMA {}").format(name))
        _query(sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path TO {}").format(
            name, sql.Identifier(target.database), name,
        ))
        _query(sql.SQL("CREATE TABLE {}.users (id integer PRIMARY KEY)").format(name))
        _query(sql.SQL(
            "CREATE TABLE {}.orders (id integer PRIMARY KEY, user_id integer REFERENCES {}.users (id), remark text)"
        ).format(name, name))
        _query(sql.SQL("CREATE TABLE {}.plain (label text)").format(name))
        _query(sql.SQL("COMMENT ON TABLE {}.orders IS '订单表'").format(name))
        _query(sql.SQL("COMMENT ON COLUMN {}.orders.id IS '主键'").format(name))
        _query(sql.SQL("COMMENT ON COLUMN {}.orders.user_id IS '下单用户'").format(name))
        _query(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(name, name))
        _query(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(name, name))
        yield {"db_type": "postgresql", "host": target.host, "port": target.port,
               "database_name": target.database, "username": name.string, "password": ""}
    finally:
        _query(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(name))
        _query(sql.SQL("DROP ROLE {}").format(name))


@pytest.fixture
def portal(monkeypatch, tmp_path):
    # 与 test_data_analysis_relational 同模式：stub embedding，向量走真实实现
    # （根 conftest stub 了向量 IO，这里按文件重新加载生产实现）；
    # extract_schema stub 为回退结构（带 locale 参数，按与 schema_extractor 的约定）。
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
        # 与真实 extractor 的回退调用同口径：把采样得到的注释原文带进回退结构
        return data_analysis.schema_extractor._build_fallback_schema(
            sheet_info, table_name_hint,
            table_comment=sheet_info.get("table_comment") or "",
            column_comments=sheet_info.get("column_comments") or {},
        )

    monkeypatch.setattr(data_analysis.schema_extractor, "extract_schema", sample_schema)
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(data_analysis.router)

    actors = []
    for _ in range(2):
        tenant = "tenant_imp_" + uuid.uuid4().hex
        user = "user_imp_" + uuid.uuid4().hex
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
    assert response.is_success, f"{response.status_code} {response.text[:500]}"
    assert response.json()["success"], f"{response.json().get('error')} / {response.json().get('debug', '')[:300]}"
    return response.json()


def _sse_events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _register_orders(client, auth, connector_key):
    schema = _success(client.post(f"connectors/{connector_key}/import", headers=auth,
                                  json={"table_names": ["orders"]}))["schemas"][0]
    return schema, _success(client.post("schemas", headers=auth, json=schema))["doc_id"]


class TestConnectorTablesWizardFields:
    def test_comment_and_imported_flags(self, source_config, portal):
        client, ((tenant, auth), _other) = portal
        key = _success(client.post("connectors", headers=auth, json={**source_config, "name": "向导库"}))["connector"]["id"]

        tables = {t["table_name"]: t for t in _success(client.get(f"connectors/{key}/tables", headers=auth))["tables"]}
        assert set(tables) == {"users", "orders", "plain"}
        assert tables["orders"]["comment"] == "订单表"
        assert tables["plain"]["comment"] == ""
        assert all(t["is_imported"] is False and t["imported_at"] is None for t in tables.values())

        _schema, _doc_id = _register_orders(client, auth, key)

        tables = {t["table_name"]: t for t in _success(client.get(f"connectors/{key}/tables", headers=auth))["tables"]}
        assert tables["orders"]["is_imported"] is True
        assert tables["orders"]["imported_at"]
        assert tables["plain"]["is_imported"] is False and tables["plain"]["imported_at"] is None


class TestConnectorImportSourceMeta:
    def test_source_meta_aligned_with_constraints(self, source_config, portal):
        client, ((_tenant, auth), _other) = portal
        key = _success(client.post("connectors", headers=auth, json={**source_config, "name": "向导库"}))["connector"]["id"]

        schemas = _success(client.post(f"connectors/{key}/import", headers=auth,
                                       json={"table_names": ["orders", "plain"]}))["schemas"]
        by_table = {s["source"]["db_table_name"]: s for s in schemas}

        orders = by_table["orders"]
        assert orders["source_meta"]["table_comment"] == "订单表"
        meta_cols = {c["name"]: c for c in orders["source_meta"]["columns"]}
        assert [c["name"] for c in orders["source_meta"]["columns"]] == ["id", "user_id", "remark"]
        assert meta_cols["id"] == {
            "name": "id", "semantic_name_source": "none", "comment": "主键",
            "is_primary_key": True, "is_foreign_key": False,
        }
        assert meta_cols["user_id"]["is_foreign_key"] is True
        assert meta_cols["user_id"]["comment"] == "下单用户"
        assert meta_cols["remark"]["comment"] == ""
        assert meta_cols["remark"]["is_primary_key"] is False and meta_cols["remark"]["is_foreign_key"] is False

        plain = by_table["plain"]
        assert plain["source_meta"]["table_comment"] == ""
        assert all(not c["is_primary_key"] and not c["is_foreign_key"] and c["comment"] == ""
                   for c in plain["source_meta"]["columns"])

        # columns[]（schema 顶层）形态不变：仍是六个既有键
        for schema in schemas:
            for col in schema["columns"]:
                assert set(col.keys()) == {"name", "semantic_name", "data_type", "description", "enum_values", "sample_values"}


class TestConnectorListAndNameIndex:
    def test_imported_tables_and_name_index(self, source_config, portal):
        client, ((tenant, auth), (other_tenant, other_auth)) = portal
        key = _success(client.post("connectors", headers=auth, json={**source_config, "name": "向导库"}))["connector"]["id"]

        assert _success(client.get("schemas/name-index", headers=auth))["tables"] == []
        assert _success(client.get("connectors", headers=auth))["connectors"][0]["imported_tables"] == []

        _schema, doc_id = _register_orders(client, auth, key)

        tables = _success(client.get("schemas/name-index", headers=auth))["tables"]
        assert tables == [{"doc_id": doc_id, "table_name": "orders",
                           "source_info": f"postgresql://{source_config['host']}:{source_config['port']}/{source_config['database_name']}/orders"}]

        connectors = _success(client.get("connectors", headers=auth))["connectors"]
        assert [c["imported_tables"] for c in connectors] == [["orders"]]

        # 其他租户不受影响
        assert _success(client.get("schemas/name-index", headers=other_auth))["tables"] == []
        assert _success(client.get("connectors", headers=other_auth))["connectors"] == []


class TestUploadSseWizardFields:
    def _write_workbook(self, path):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "数据"
        for row in (["名称", "数量"], ["甲", "5"], ["乙", "10"]):
            ws.append(row)
        ws2 = wb.create_sheet("说明")
        for row in (["标题标题标题标题标题"], ["这里是口径说明行"], ["项目", "数值"], ["a", "1"]):
            ws2.append(row)
        wb.save(path)
        return path

    def test_validation_raw_rows_and_sheet_done_schema(self, source_config, portal, tmp_path):
        client, ((_tenant, auth), _other) = portal
        path = self._write_workbook(tmp_path / "向导.xlsx")
        response = client.post("upload", headers=auth,
                               files={"file": ("向导.xlsx", path.read_bytes(),
                                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert response.is_success, response.status_code
        events = {e["type"]: e for e in _sse_events(response.text)}
        sheets = {s["sheet_name"]: s for s in events["validation"]["sheets"]}

        ok_sheet = sheets["数据"]
        assert ok_sheet["verdict"] == "ok"
        assert ok_sheet["raw_rows"][0] == ["名称", "数量"]
        assert ok_sheet["raw_rows"][1] == ["甲", "5"]

        fixable = sheets["说明"]
        assert fixable["verdict"] == "fixable"
        assert fixable["raw_rows"][0][0] == "标题标题标题标题标题"
        assert fixable["raw_rows"][2] == ["项目", "数值"]
        assert "preview" in fixable
        assert "file_id" in events["needs_confirmation"]

        # 确认修复决策后继续：sheet_done 事件附带该表完整 schema
        confirm = client.post("upload/confirm", headers=auth, json={
            "file_id": events["needs_confirmation"]["file_id"],
            "filename": "向导.xlsx",
            "sheets": [
                {"sheet_name": "数据", "header_row": 1, "selected": True},
                {"sheet_name": "说明", "header_row": 3, "selected": True},
            ],
        })
        assert confirm.is_success, confirm.status_code
        done = [e for e in _sse_events(confirm.text) if e["type"] == "sheet_done"]
        complete = next(e for e in _sse_events(confirm.text) if e["type"] == "complete")
        assert [e["sheet_name"] for e in done] == ["数据", "说明"]
        assert all(isinstance(e.get("schema"), dict) and e["schema"]["table_name"] for e in done)
        assert len(complete["schemas"]) == 2
