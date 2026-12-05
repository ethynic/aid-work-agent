"""关联关系 origin（来源）字段单测：手动添加补 manual、批量保存补 inferred、
列表对无 origin 的存量数据按旧规则推导（relation_type=manual 即 manual）。

与 test_data_analysis_import_wizard.py 同模式：直接 await 端点函数，
mock get_db_connection，校验写入 metadata 的 JSON 与读取返回。
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from src.api import data_analysis as da
from src.api.data_analysis import RelationBatch, RelationItem

pytestmark = pytest.mark.api

TENANT = "tenant_t1"

LEGACY_META = {
    "relations": [
        # 存量手动添加：relation_type 固定为 manual，无 origin
        {"from_table": "orders", "from_column": "user_id", "to_table": "users",
         "to_column": "id", "relation_type": "manual", "description": ""},
        # 存量推断：带真实基数，无 origin
        {"from_table": "orders", "from_column": "user_id", "to_table": "users",
         "to_column": "id", "relation_type": "one_to_many", "description": ""},
        # 已带 origin 的存量行：原样返回
        {"from_table": "a", "from_column": "x", "to_table": "b", "to_column": "y",
         "relation_type": "many_to_many", "description": "", "origin": "inferred"},
    ],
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


def _stored_relations(cursor, update=True):
    """从写库参数中取出 metadata JSON 里的 relations 列表"""
    for sql, params in cursor.calls:
        if "UPDATE documents" in sql and update:
            return json.loads(params[0])["relations"]
        if "INSERT INTO documents" in sql and not update:
            return json.loads(params[4])["relations"]
    raise AssertionError("未找到关联关系写库语句")


class TestAddRelationOrigin:
    async def test_default_origin_manual(self):
        """单条添加不传 origin：按入口补 manual"""
        cursor = FakeCursor(results=[{"id": 7, "metadata": json.dumps({"relations": []}, ensure_ascii=False)}])
        cm, conn = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            result = await da.add_relation(RelationItem(
                from_table="orders", from_column="user_id", to_table="users", to_column="id",
            ), _request())

        assert result["success"] is True
        stored = _stored_relations(cursor)[0]
        assert stored["origin"] == "manual"
        assert stored["relation_type"] == "one_to_many"
        conn.commit.assert_called_once()

    async def test_explicit_origin_kept(self):
        """显式带 origin 时不被覆盖"""
        cursor = FakeCursor(results=[{"id": 7, "metadata": json.dumps({"relations": []}, ensure_ascii=False)}])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            await da.add_relation(RelationItem(
                from_table="orders", from_column="user_id", to_table="users", to_column="id",
                origin="inferred",
            ), _request())

        assert _stored_relations(cursor)[0]["origin"] == "inferred"

    async def test_new_relations_doc_also_fills_origin(self):
        """租户首条关联（INSERT 路径）同样补 origin"""
        cursor = FakeCursor(results=[None])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            await da.add_relation(RelationItem(
                from_table="orders", from_column="user_id", to_table="users", to_column="id",
            ), _request())

        assert _stored_relations(cursor, update=False)[0]["origin"] == "manual"


class TestBatchSaveRelationsOrigin:
    async def test_default_origin_inferred(self):
        """批量保存（推断入口）不传 origin：补 inferred；显式 origin 原样保留"""
        existing = {"from_table": "a", "from_column": "x", "to_table": "b",
                    "to_column": "y", "relation_type": "one_to_many", "description": ""}
        cursor = FakeCursor(results=[{"id": 7, "metadata": json.dumps({"relations": [existing]}, ensure_ascii=False)}])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            result = await da.batch_save_relations(RelationBatch(relations=[
                RelationItem(from_table="orders", from_column="user_id",
                             to_table="users", to_column="id", relation_type="many_to_one"),
                RelationItem(from_table="c", from_column="p", to_table="d",
                             to_column="q", relation_type="manual", origin="manual"),
            ]), _request())

        assert result["success"] is True
        stored = _stored_relations(cursor)
        # stored[0] 是合并前已存在的旧关系；新增两条跟在后面
        assert stored[1]["origin"] == "inferred"
        assert stored[1]["relation_type"] == "many_to_one"
        # 显式 origin 不被覆盖
        assert stored[2]["origin"] == "manual"


class TestListRelationsOrigin:
    async def test_legacy_rows_derived_by_relation_type(self):
        """无 origin 的存量数据按旧规则推导；已带 origin 的原样返回"""
        cursor = FakeCursor(results=[{"id": 7, "metadata": json.dumps(LEGACY_META, ensure_ascii=False)}])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            result = await da.list_relations(_request())

        assert result["success"] is True
        origins = [(r["relation_type"], r["origin"]) for r in result["relations"]]
        assert origins == [
            ("manual", "manual"),
            ("one_to_many", "inferred"),
            ("many_to_many", "inferred"),
        ]

    async def test_no_relations_doc_returns_empty(self):
        cursor = FakeCursor(results=[None])
        cm, _ = _conn_cm(cursor)
        with patch("src.api.data_analysis.get_current_tenant_id", return_value=TENANT), \
                patch("src.api.data_analysis.get_db_connection", return_value=cm):
            result = await da.list_relations(_request())
        assert result == {"success": True, "relations": []}
