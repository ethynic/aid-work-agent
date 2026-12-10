"""database_source 已注册表登记查询单测（导入向导增量，全 mock）。

- get_imported_table_registry：单连接器的「物理表名 -> 注册时间」映射，
  判重口径与 schema_saver._find_database_schema 一致（旧元数据经 source_info 回溯）；
- get_tenant_imported_tables：按租户一次查出「连接器 ID -> 物理表名列表」。
"""

from datetime import datetime
import uuid
from unittest.mock import MagicMock, patch

import pytest

from src.services.data_analysis import database_source
from src.services.data_analysis.database_source import (
    get_imported_table_registry,
    get_tenant_imported_tables,
)

pytestmark = pytest.mark.unit

TENANT = "tenant_t1"
CID = "11111111-1111-1111-1111-111111111111"
CID2 = "22222222-2222-2222-2222-222222222222"

CONFIG = {"db_type": "postgresql", "host": "db.host", "port": 5432, "database_name": "shop"}


class FakeCursor:
    """按 execute 次序消费结果的游标 mock；记录全部 SQL 与参数"""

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
        return item if isinstance(item, list) else []


def _conn_cm(cursor):
    conn = MagicMock()
    conn.cursor.return_value = cursor
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=conn)
    cm.__exit__ = MagicMock(return_value=None)
    return cm, conn


def _structured_row(table_name, connector_id=CID, created_at=None):
    return {
        "metadata": {
            "connector_id": connector_id,
            "source": {"type": "database", "connector_id": connector_id, "db_table_name": table_name},
            "table_name": table_name,
            "columns": [],
        },
        "created_at": created_at,
    }


def _legacy_row(table_name, connector_id=CID, created_at=None):
    info = f"{CONFIG['db_type']}://{CONFIG['host']}:{CONFIG['port']}/{CONFIG['database_name']}/{table_name}"
    return {
        "metadata": {"connector_id": connector_id, "source_info": info, "table_name": table_name, "columns": []},
        "created_at": created_at,
    }


class TestGetImportedTableRegistry:
    def test_structured_and_legacy_metadata_resolved(self):
        rows = [
            _structured_row("orders", created_at=datetime(2026, 12, 1, 10, 0, 0)),
            _legacy_row("legacy_tbl", created_at=datetime(2026, 12, 2, 8, 30, 0)),
        ]
        cursor = FakeCursor(results=[rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.db.database.get_db_connection", return_value=cm):
            registry = get_imported_table_registry(CID, TENANT, CONFIG)

        assert registry == {
            "orders": "2026-12-01T10:00:00",
            "legacy_tbl": "2026-12-02T08:30:00",
        }
        sql, params = cursor.calls[0]
        # 有效数据表条件 + 连接器过滤，参数以连接器 ID 结尾
        assert "source_type = %s AND tenant_id = %s" in sql
        assert "title ILIKE %s" in sql
        assert params[-1] == CID
        assert params[1] == TENANT and params[2] == TENANT

    def test_unresolvable_row_skipped_and_null_created_at_kept(self):
        rows = [
            # 旧元数据 source_info 与当前连接配置对不上：回溯不出原表名，跳过
            {"metadata": {"connector_id": CID, "source_info": "mysql://other:3306/x/t", "columns": []},
             "created_at": datetime(2026, 1, 1)},
            # 无注册时间：值保留为 None
            _structured_row("orders", created_at=None),
        ]
        cursor = FakeCursor(results=[rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.db.database.get_db_connection", return_value=cm):
            registry = get_imported_table_registry(CID, TENANT, CONFIG)

        assert registry == {"orders": None}


class TestGetTenantImportedTables:
    def test_grouped_by_connector_in_one_call(self):
        connectors = [
            {"id": uuid.UUID(CID), "db_type": "postgresql", "host": CONFIG["host"], "port": CONFIG["port"],
             "database_name": CONFIG["database_name"]},
            {"id": uuid.UUID(CID2), "db_type": "mysql", "host": CONFIG["host"], "port": 3306,
             "database_name": CONFIG["database_name"]},
        ]
        doc_rows = [
            _structured_row("orders"),
            # CID2 的旧元数据按其自身连接配置（mysql://...:3306/shop/）回溯
            {"metadata": {
                "connector_id": CID2,
                "source_info": f"mysql://{CONFIG['host']}:3306/{CONFIG['database_name']}/legacy_tbl",
                "table_name": "legacy_tbl", "columns": [],
            }, "created_at": None},
            {"metadata": {"source_info": "a.xlsx", "table_name": "file_tbl", "columns": []}, "created_at": None},
        ]
        cursor = FakeCursor(results=[connectors, doc_rows])
        cm, _ = _conn_cm(cursor)
        with patch("src.db.database.get_db_connection", return_value=cm):
            grouped = get_tenant_imported_tables(TENANT)

        assert grouped == {CID: ["orders"], CID2: ["legacy_tbl"]}
        assert len(cursor.calls) == 2
        doc_sql, doc_params = cursor.calls[1]
        # 一次查询覆盖全部连接器，条件只带租户（有效数据表四参），不带连接器过滤
        assert "source_type = %s AND tenant_id = %s" in doc_sql
        assert list(doc_params) == [
            "data-analysis-metadata", TENANT, TENANT, "[数据表] %",
        ]

    def test_no_connectors_returns_empty(self):
        cursor = FakeCursor(results=[[], []])
        cm, _ = _conn_cm(cursor)
        with patch("src.db.database.get_db_connection", return_value=cm):
            grouped = get_tenant_imported_tables(TENANT)
        assert grouped == {}
