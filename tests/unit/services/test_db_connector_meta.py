"""db_connector 表注释、字段注释与主外键标记单测（导入向导增量，全 mock）。

list_tables 追加 comment；get_table_sample 追加 table_comment，
columns 每个元素追加 comment / is_primary_key / is_foreign_key。
"""

from unittest.mock import MagicMock, patch

import pytest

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


def _columns_meta():
    """inspector.get_columns 形态（含 comment/primary_key）。"""
    return [
        {"name": "id", "type": "INTEGER", "comment": "主键", "primary_key": True, "nullable": False},
        {"name": "user_id", "type": "INTEGER", "comment": "下单用户", "primary_key": False, "nullable": True},
        {"name": "remark", "type": "TEXT", "comment": None, "primary_key": False, "nullable": True},
    ]


def _make_inspector():
    inspector = MagicMock()
    inspector.default_schema_name = "public"
    inspector.get_table_names.return_value = ["orders"]
    inspector.get_columns.return_value = _columns_meta()
    inspector.get_table_comment.return_value = {"text": "订单表"}
    inspector.get_pk_constraint.return_value = {"constrained_columns": ["id"]}
    inspector.get_foreign_keys.return_value = [
        {"constrained_columns": ["user_id"], "referred_table": "users"},
    ]
    return inspector


def _patch_engine(inspector, sample_rows=()):
    """mock _create_engine 与 inspect：engine.connect() 得到 mock 连接。"""
    engine = MagicMock()
    conn = MagicMock()
    conn.dialect.name = "postgresql"
    result = MagicMock()
    result.fetchone.return_value = (7,)  # _get_row_count 的 reltuples
    result.fetchall.return_value = list(sample_rows)
    conn.execute.return_value = result
    engine.connect.return_value.__enter__.return_value = conn
    return (
        patch.object(DatabaseConnector, "_create_engine", return_value=engine),
        patch("src.services.data_analysis.db_connector.inspect", return_value=inspector),
    )


class TestListTablesComment:
    def test_table_comment_appended(self):
        connector = DatabaseConnector()
        inspector = _make_inspector()
        engine_patch, inspect_patch = _patch_engine(inspector)
        with engine_patch, inspect_patch:
            tables = connector.list_tables(CONFIG)

        assert len(tables) == 1
        table = tables[0]
        assert table["table_name"] == "orders"
        assert table["comment"] == "订单表"

    def test_columns_shape_unchanged(self):
        """columns 每个元素仍只有 name/type，不把注释塞进去"""
        connector = DatabaseConnector()
        inspector = _make_inspector()
        engine_patch, inspect_patch = _patch_engine(inspector)
        with engine_patch, inspect_patch:
            tables = connector.list_tables(CONFIG)

        for col in tables[0]["columns"]:
            assert set(col.keys()) == {"name", "type"}

    def test_comment_unavailable_falls_back_to_empty(self):
        """inspector 取不到表注释（含抛 NotImplementedError）时 comment 为空串"""
        connector = DatabaseConnector()
        inspector = _make_inspector()

        def _raise(name, schema=None):
            raise NotImplementedError("dialect has no comment support")

        inspector.get_table_comment.side_effect = _raise
        engine_patch, inspect_patch = _patch_engine(inspector)
        with engine_patch, inspect_patch:
            tables = connector.list_tables(CONFIG)

        assert tables[0]["comment"] == ""


class TestGetTableSampleMeta:
    def test_table_comment_and_column_flags(self):
        connector = DatabaseConnector()
        inspector = _make_inspector()
        engine_patch, inspect_patch = _patch_engine(inspector, sample_rows=[(1, 9, "a"), (2, 9, "b")])
        with engine_patch, inspect_patch:
            result = connector.get_table_sample(CONFIG, "orders")

        assert result["table_comment"] == "订单表"
        assert result["rows"] == 7
        columns = result["columns"]
        assert columns[0] == {
            "name": "id",
            "type": "INTEGER",
            "comment": "主键",
            "is_primary_key": True,
            "is_foreign_key": False,
        }
        assert columns[1]["is_primary_key"] is False
        assert columns[1]["is_foreign_key"] is True
        assert columns[2]["comment"] == ""
        assert columns[2]["is_primary_key"] is False
        assert columns[2]["is_foreign_key"] is False

    def test_no_pk_fk_constraints(self):
        """无主外键约束时标记为 False，不抛异常"""
        connector = DatabaseConnector()
        inspector = _make_inspector()
        inspector.get_pk_constraint.return_value = {}
        inspector.get_foreign_keys.return_value = []
        engine_patch, inspect_patch = _patch_engine(inspector, sample_rows=[(1, 9, "a")])
        with engine_patch, inspect_patch:
            result = connector.get_table_sample(CONFIG, "orders")

        assert all(not col["is_primary_key"] and not col["is_foreign_key"] for col in result["columns"])
        assert [col["name"] for col in result["columns"]] == ["id", "user_id", "remark"]
