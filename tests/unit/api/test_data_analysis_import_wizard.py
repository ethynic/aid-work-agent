"""数据分析导入向导 API 增量单测（表注释/已导入标记/连接器已导入表/name-index）。

测试策略与 test_data_analysis_agent_scope.py 同模式：直接 await 端点函数，
mock get_db_connection / connector 配置 / extract_schema / resolve_tenant_locale。
"""

import json
import uuid
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.api import data_analysis as da
from src.api.data_analysis import ConnectorImport

pytestmark = pytest.mark.api

TENANT = "tenant_t1"
CID = uuid.uuid4()
CONFIG = {
    "db_type": "postgresql", "host": "db.host", "port": 5432,
    "database_name": "shop", "username": "reader", "password": "",
}

SAMPLE_RESULT = {
    "columns": [
        {"name": "id", "type": "integer", "comment": "主键", "is_primary_key": True, "is_foreign_key": False},
        {"name": "user_id", "type": "integer", "comment": "下单用户", "is_primary_key": False, "is_foreign_key": True},
        {"name": "remark", "type": "text", "comment": "", "is_primary_key": False, "is_foreign_key": False},
    ],
    "sample_data": [[1, 9, "a"]],
    "rows": 3,
    "table_comment": "订单表",
}


class FakeCursor:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        if not self.results:
            return None
        return self.results.pop(0)

    def fetchall(self):
        if not self.results:
            return []
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, list) else []


def _conn_cm(cursor):
    conn = MagicMock()
    conn.cursor.return_value = cursor
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=conn)
    cm.__exit__ = MagicMock(return_value=None)
    return cm, conn


def _request():
    request = MagicMock()
    request.headers = {}
    return request


def _extracted_schema(**overrides):
    """extract_schema 按约定的返回形态（backend B 契约）：source_meta.columns
    与输入列一一对应、顺序一致，每列带 semantic_name_source。"""
    schema = {
        "table_name": "订单表",
        "description": "订单表",
        "columns": [
            {"name": "id", "semantic_name": "订单编号", "data_type": "integer",
             "description": "主键", "enum_values": [], "sample_values": [1]},
            {"name": "user_id", "semantic_name": "下单用户", "data_type": "integer",
             "description": "下单用户", "enum_values": [], "sample_values": [9]},
            {"name": "remark", "semantic_name": "remark", "data_type": "text",
             "description": "", "enum_values": [], "sample_values": ["a"]},
        ],
        "source_meta": {
            "table_comment": "订单表",
            "columns": [
                {"name": "id", "semantic_name_source": "comment"},
                {"name": "user_id", "semantic_name_source": "comment"},
                {"name": "remark", "semantic_name_source": "none"},
            ],
        },
    }
    schema.update(overrides)
    return schema


@contextmanager
def _patch_import_stack(extract_mock=None):
    """导入接口的公共 mock：连接器配置、可用表、采样、语言。"""
    extract = extract_mock or AsyncMock(return_value=_extracted_schema())
    with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
            patch("src.api.data_analysis.get_connector_config", return_value=dict(CONFIG)), \
            patch.object(da.db_connector, "list_table_names", return_value=["orders"]), \
            patch.object(da.db_connector, "get_table_sample", return_value=dict(SAMPLE_RESULT)), \
            patch.object(da.schema_extractor, "extract_schema", extract), \
            patch("src.api.data_analysis.resolve_tenant_locale", return_value="zh-CN"):
        yield extract


# ============== GET /connectors/{id}/tables ==============


class TestConnectorTablesImportedFlags:
    async def test_is_imported_and_imported_at(self):
        tables = [
            {"table_name": "orders", "row_count": 3, "columns": [{"name": "id", "type": "integer"}]},
            {"table_name": "users", "row_count": 1, "columns": [{"name": "id", "type": "integer"}]},
        ]
        registry = {"orders": "2026-12-01T10:00:00"}
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_connector_config", return_value=dict(CONFIG)), \
                patch.object(da.db_connector, "list_tables", return_value=tables), \
                patch("src.api.data_analysis.get_imported_table_registry",
                      return_value=registry) as registry_mock:
            result = await da.get_connector_tables(CID, _request())

        registry_mock.assert_called_once_with(str(CID), TENANT, dict(CONFIG))
        by_name = {t["table_name"]: t for t in result["tables"]}
        assert by_name["orders"]["is_imported"] is True
        assert by_name["orders"]["imported_at"] == "2026-12-01T10:00:00"
        assert by_name["users"]["is_imported"] is False
        assert by_name["users"]["imported_at"] is None

    async def test_unknown_connector_404_without_registry_call(self):
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_connector_config", return_value=None), \
                patch("src.api.data_analysis.get_imported_table_registry") as registry_mock:
            resp = await da.get_connector_tables(CID, _request())
        assert resp.status_code == 404
        registry_mock.assert_not_called()


# ============== POST /connectors/{id}/import ==============


class TestConnectorImport:
    async def test_comments_and_locale_passed_to_extractor(self):
        with _patch_import_stack() as extract:
            result = await da.import_connector_tables(CID, ConnectorImport(table_names=["orders"]), _request())

        assert result["success"] is True
        sheet_info = extract.call_args.kwargs["sheet_info"]
        assert sheet_info["table_comment"] == "订单表"
        assert sheet_info["column_comments"] == {"id": "主键", "user_id": "下单用户", "remark": ""}
        assert extract.call_args.kwargs["locale"] == "zh-CN"
        assert extract.call_args.kwargs["table_name_hint"] == "orders"

    async def test_source_meta_aligned_with_sample_columns(self):
        with _patch_import_stack():
            result = await da.import_connector_tables(CID, ConnectorImport(table_names=["orders"]), _request())

        schema = result["schemas"][0]
        meta = schema["source_meta"]
        assert meta["table_comment"] == "订单表"
        # source_meta.columns 与采样列一一对应，逐列带来源与采样标记
        assert [c["name"] for c in meta["columns"]] == ["id", "user_id", "remark"]
        by_name = {c["name"]: c for c in meta["columns"]}
        assert by_name["id"] == {
            "name": "id", "semantic_name_source": "comment", "comment": "主键",
            "is_primary_key": True, "is_foreign_key": False,
        }
        assert by_name["user_id"]["is_foreign_key"] is True
        assert by_name["user_id"]["is_primary_key"] is False
        # 推断保留的来源标记不被采样标记覆盖
        assert by_name["remark"] == {
            "name": "remark", "semantic_name_source": "none", "comment": "",
            "is_primary_key": False, "is_foreign_key": False,
        }

    async def test_schema_columns_shape_unchanged(self):
        """columns[]（schema 顶层）形态不变，不追加键"""
        with _patch_import_stack():
            result = await da.import_connector_tables(CID, ConnectorImport(table_names=["orders"]), _request())

        for col in result["schemas"][0]["columns"]:
            assert set(col.keys()) == {"name", "semantic_name", "data_type", "description", "enum_values", "sample_values"}

    async def test_extractor_failure_fails_whole_request(self):
        """extract_schema 抛未预期异常：维持原有整批失败语义，不返回部分 schemas"""
        with _patch_import_stack(extract_mock=AsyncMock(side_effect=RuntimeError("llm down"))):
            resp = await da.import_connector_tables(
                CID, ConnectorImport(table_names=["orders"]), _request()
            )

        assert resp.status_code == 500
        body = json.loads(resp.body)
        assert body["success"] is False
        assert "导入表结构失败" in body["error"]

    async def test_unavailable_table_rejected(self):
        with _patch_import_stack() as extract:
            resp = await da.import_connector_tables(CID, ConnectorImport(table_names=["ghost"]), _request())
        assert resp.status_code == 400
        extract.assert_not_awaited()


# ============== GET /connectors ==============


class TestListConnectorsImportedTables:
    async def test_imported_tables_appended(self):
        rows = [{
            "id": CID, "name": "主库", "db_type": "postgresql", "host": "db.host",
            "port": 5432, "database_name": "shop", "username": "reader",
            "created_at": datetime(2026, 11, 1),
        }]
        cursor = FakeCursor(results=[rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm), \
                patch("src.api.data_analysis.get_tenant_imported_tables",
                      return_value={str(CID): ["orders", "users"]}) as grouped_mock:
            result = await da.list_connectors(_request())

        grouped_mock.assert_called_once_with(TENANT)
        assert result["success"] is True
        assert result["connectors"][0]["imported_tables"] == ["orders", "users"]

    async def test_imported_tables_default_empty_on_lookup_miss(self):
        rows = [{"id": CID, "name": "主库", "db_type": "postgresql", "host": "h",
                 "port": 5432, "database_name": "d", "username": "u", "created_at": None}]
        cursor = FakeCursor(results=[rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm), \
                patch("src.api.data_analysis.get_tenant_imported_tables", return_value={}):
            result = await da.list_connectors(_request())
        assert result["connectors"][0]["imported_tables"] == []


# ============== GET /schemas/name-index ==============


class TestNameIndex:
    async def test_returns_file_dedup_index(self):
        rows = [
            {"id": 5, "table_name": "销售", "source_info": "a.xlsx"},
            {"id": 6, "table_name": "库存", "source_info": ""},
        ]
        cursor = FakeCursor(results=[rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            result = await da.name_index(_request())

        assert result == {
            "success": True,
            "tables": [
                {"doc_id": 5, "table_name": "销售", "source_info": "a.xlsx"},
                {"doc_id": 6, "table_name": "库存", "source_info": ""},
            ],
        }
        sql, params = cursor.calls[0]
        # 只取满足文件判重键的行：有效数据表条件 + 标题与前缀拼接表名一致
        assert "source_type = %s AND tenant_id = %s" in sql
        assert "title ILIKE %s" in sql
        assert "title = %s || (metadata::jsonb->>'table_name')" in sql
        assert params[-1] == "[数据表] "
        assert params[1] == TENANT and params[2] == TENANT

    async def test_db_error_uses_error_response(self):
        cursor = FakeCursor(results=[RuntimeError("boom password=secret123")])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            resp = await da.name_index(_request())
        assert resp.status_code == 500
        body = json.loads(resp.body)
        assert body["success"] is False
        assert "debug" in body and "secret123" not in body["debug"]
