"""
DataAnalyzer 单元测试

测试范围：数据加载、变量管理、9 个分析方法、安全表达式求值
"""

import os

import numpy as np
import pandas as pd
import pytest
from unittest.mock import patch

from src.services.data_analysis.db_connector import TableLoadResult
from src.tools.data_analysis.data_analyzer import (
    AGG_FUNC_WHITELIST,
    CHART_THEMES,
    DEFAULT_CHART_THEME,
    FILTER_OP_WHITELIST,
    DataAnalyzer,
)

pytestmark = pytest.mark.tools


# ==================== Fixtures ====================


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """把 storage._TENANTS_ROOT 重定向到 tmp_path，chart/data 产物不污染仓库 storage/"""
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


@pytest.fixture
def analyzer():
    """干净的 DataAnalyzer 实例"""
    return DataAnalyzer(session_id="test-session")


@pytest.fixture
def sample_df():
    """通用测试数据"""
    return pd.DataFrame({
        "region": ["华东", "华东", "华北", "华北", "华南", "华南", "华东", "华北"],
        "product": ["A", "B", "A", "B", "A", "B", "A", "A"],
        "sales": [100, 200, 150, 250, 180, 220, 120, 130],
        "cost": [60, 110, 80, 140, 90, 120, 70, 65],
        "date": [
            "2024-01-15", "2024-02-20", "2024-01-10", "2024-03-15",
            "2024-02-25", "2024-03-30", "2024-04-10", "2024-05-20",
        ],
    })


@pytest.fixture
def loaded_analyzer(analyzer, sample_df):
    """已注册测试表的 analyzer"""
    analyzer._tables["t1"] = analyzer._write_state(sample_df, "table_t1")
    analyzer._table_rows["t1"] = len(sample_df)
    analyzer._table_meta["t1"] = {"table_name": "sales_data", "relations": []}
    return analyzer


# ==================== 初始化 ====================


class TestDataAnalyzerInit:

    def test_default_session_id(self):
        da = DataAnalyzer()
        assert da.session_id == ""

    def test_custom_session_id(self):
        da = DataAnalyzer(session_id="s123")
        assert da.session_id == "s123"

    def test_empty_state(self):
        da = DataAnalyzer()
        assert da._variables == {}
        assert da._tables == {}
        assert da._table_meta == {}


# ==================== 数据加载：load_table ====================


class TestLoadTable:

    @pytest.mark.asyncio
    async def test_load_csv_file(self, analyzer, tmp_path):
        csv_path = str(tmp_path / "test.csv")
        pd.DataFrame({"a": [1, 2], "b": [3, 4]}).to_csv(csv_path, index=False)

        tid = await analyzer.load_table({
            "table_id": "csv1",
            "source": {"type": "excel", "file_path": csv_path},
        })
        assert tid == "csv1"
        assert "csv1" in analyzer._tables
        assert len(analyzer._resolve_source("csv1")) == 2

    @pytest.mark.asyncio
    async def test_load_excel_file(self, analyzer, tmp_path):
        xlsx_path = str(tmp_path / "test.xlsx")
        pd.DataFrame({"x": [10, 20], "y": [30, 40]}).to_excel(xlsx_path, index=False)

        tid = await analyzer.load_table({
            "table_id": "xlsx1",
            "source": {"type": "excel", "file_path": xlsx_path},
        })
        assert tid == "xlsx1"
        assert len(analyzer._resolve_source("xlsx1")) == 2

    @pytest.mark.asyncio
    async def test_load_with_doc_id_fallback(self, analyzer, tmp_path):
        csv_path = str(tmp_path / "test.csv")
        pd.DataFrame({"a": [1]}).to_csv(csv_path, index=False)

        tid = await analyzer.load_table({
            "doc_id": "fallback_id",
            "source": {"type": "excel", "file_path": csv_path},
        })
        assert tid == "fallback_id"

    @pytest.mark.asyncio
    async def test_load_file_not_found_raises(self, analyzer):
        """源文件不存在时必须显式抛异常，避免静默成功让错误延迟到 aggregate 才暴露"""
        with pytest.raises(ValueError, match="源数据不存在或无法读取"):
            await analyzer.load_table({
                "table_id": "missing",
                "source": {"type": "excel", "file_path": "/nonexistent/path.csv"},
            })
        assert "missing" not in analyzer._tables

    @pytest.mark.asyncio
    async def test_load_missing_table_id_raises(self, analyzer):
        with pytest.raises(ValueError, match="缺少 table_id"):
            await analyzer.load_table({"source": {"type": "excel"}})

    @pytest.mark.asyncio
    async def test_load_database_missing_params_raises(self, analyzer):
        """数据库加载缺少 connector_id 必须显式抛异常。
        Phase 2（§5.5）：database source 的加载失败统一为 DatabaseTableLoadError
        （非连接类，触发本次分析整体失败），不再折叠成「源数据不存在」的 ValueError"""
        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError

        with pytest.raises(DatabaseTableLoadError) as exc_info:
            await analyzer.load_table({
                "table_id": "db1", "table_name": "缺配置的表",
                "source": {"type": "database"},
            })
        assert exc_info.value.connection_failure is False
        assert exc_info.value.table_name == "缺配置的表"
        assert "db1" not in analyzer._tables

    @pytest.mark.asyncio
    async def test_load_database_connector_tenant_mismatch_raises(self):
        """连接器租户 ≠ 表来源租户（owner_tenant_id）→ 显式拒绝。
        Phase 2（§5.5）：拒绝也统一为 DatabaseTableLoadError（非连接类，固定文案
        不外泄校验细节），拒绝原因进日志。"""
        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError

        class _Cur:
            def execute(self, sql, params=None):
                assert "WHERE id = %s AND tenant_id = %s" in sql
                assert params == ("c1", "t_src")

            def fetchone(self):
                return None

        class _Conn:
            def cursor(self, *a, **k):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        analyzer = DataAnalyzer(session_id="s")
        with patch("src.db.database.get_db_connection", return_value=_Conn()):
            with pytest.raises(DatabaseTableLoadError) as exc_info:
                await analyzer.load_table({
                    "table_id": "db1", "table_name": "跨租户表",
                    "source": {
                        "type": "database", "connector_id": "c1",
                        "db_table_name": "orders",
                        "owner_tenant_id": "t_src",
                    },
                })
        assert exc_info.value.connection_failure is False
        assert exc_info.value.table_name == "跨租户表"
        assert "db1" not in analyzer._tables

    @pytest.mark.asyncio
    async def test_load_database_shared_source_uses_owner_tenant(self):
        """跨租户共享表：连接器租户 = 来源租户（owner_tenant_id）时放行读取"""
        connector_row = {
            "db_type": "postgresql", "host": "h", "port": 5432,
            "database_name": "db", "username": "u", "password_encrypted": "x",
            "tenant_id": "t_src",
        }

        class _Cur:
            def execute(self, sql, params=None):
                assert "WHERE id = %s AND tenant_id = %s" in sql
                assert params == ("c1", "t_src")

            def fetchone(self):
                return connector_row

        class _Conn:
            def cursor(self, *a, **k):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        analyzer = DataAnalyzer(session_id="s")
        df = pd.DataFrame({"a": [1, 2]})
        with patch("src.db.database.get_db_connection", return_value=_Conn()), \
             patch("src.services.data_analysis.database_source.decrypt_password", return_value="pw"), \
             patch("src.services.data_analysis.db_connector.DatabaseConnector.load_table",
                   return_value=TableLoadResult(frame=df)):
            table_id = await analyzer.load_table({
                "table_id": "db1",
                "source": {
                    "type": "database", "connector_id": "c1",
                    "db_table_name": "orders",
                    "owner_tenant_id": "t_src",
                },
            })
        assert table_id == "db1"
        assert len(analyzer._resolve_source("db1")) == 2


class TestLoadTableDatetimePreservation:
    """load_table 经 clean_dataframe 后时间列不得被整列抹空。

    agent2 生产复现：数据库 DATETIME/TIMESTAMP 列 54 行下单时间清洗后全空，
    模型回答"数据里没有时间"。根因是列级重推断把纯时间对象误判为数值列
    （详见 tests/unit/services/test_value_cleaner.py::TestCleanDataFrameNativeDatetime）。
    """

    def _assert_datetime_roundtrip(self, analyzer, back, col, expected):
        """状态文件读回后时间列非空且为 datetime。

        parquet 介导保 datetime64 dtype；CSV 介导（无 pyarrow 环境）读回无
        dtype，按值校验可完整解析回等值时间戳。Series.equals 使 NaT==NaT 成立，
        避免逐元素 == 把 NaT 判为不等。
        """
        expected_ts = pd.to_datetime(pd.Series(expected, dtype=object))
        assert back[col].notna().sum() == int(expected_ts.notna().sum())
        if analyzer._state_engine() == "parquet":
            assert pd.api.types.is_datetime64_any_dtype(back[col])
        assert pd.to_datetime(back[col]).equals(expected_ts)

    @pytest.mark.asyncio
    async def test_load_excel_preserves_datetime_column(self, analyzer, tmp_path):
        from datetime import datetime

        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(["订单号", "下单时间", "数量"])
        rows = [
            datetime(2024, 1, 1, 9, 0),
            datetime(2024, 2, 15, 14, 30),
            datetime(2024, 3, 20, 8, 5),
        ]
        for i, d in enumerate(rows):
            ws.append([f"O{i}", d, i + 1])
            ws.cell(row=i + 2, column=2).number_format = "yyyy-mm-dd hh:mm:ss"
        xlsx_path = str(tmp_path / "orders.xlsx")
        wb.save(xlsx_path)

        tid = await analyzer.load_table({
            "table_id": "xlsx_dt",
            "source": {"type": "excel", "file_path": xlsx_path},
        })
        assert tid == "xlsx_dt"
        back = analyzer._resolve_source(tid)
        self._assert_datetime_roundtrip(analyzer, back, "下单时间", rows)
        assert analyzer._table_meta[tid]["column_quality"]["下单时间"] == {"dtype": "date"}

    @pytest.mark.asyncio
    async def test_load_database_preserves_datetime_column(self, analyzer, monkeypatch):
        """模拟 pd.read_sql 结果：datetime64 列含 NaT，读回仍非空且为 datetime"""
        from src.services.data_analysis.db_connector import TableLoadResult
        from src.tools.data_analysis.data_analyzer import _DatabaseLoadOutcome

        async def fake_load_database(source, state_stem):
            return _DatabaseLoadOutcome(result=TableLoadResult(frame=pd.DataFrame({
                "订单号": ["A", "B", "C"],
                "下单时间": pd.to_datetime(["2024-01-01 09:00:00", None, "2024-03-15 18:30:00"]),
            })))

        monkeypatch.setattr(analyzer, "_load_database", fake_load_database)
        tid = await analyzer.load_table({
            "table_id": "db_dt",
            "source": {
                "type": "database", "connector_id": "x",
                "owner_tenant_id": "t", "db_table_name": "orders",
            },
        })
        assert tid == "db_dt"
        back = analyzer._resolve_source(tid)
        self._assert_datetime_roundtrip(
            analyzer, back, "下单时间",
            ["2024-01-01 09:00:00", None, "2024-03-15 18:30:00"],
        )
        assert analyzer._table_meta[tid]["column_quality"]["下单时间"] == {"dtype": "date"}


# ==================== 变量管理：_resolve_source / _store ====================


class TestVariableManagement:

    def test_resolve_from_variables(self, analyzer):
        df = pd.DataFrame({"a": [1]})
        analyzer.store_dataframe("v1", df)
        result = analyzer._resolve_source("v1")
        assert result is not None
        assert len(result) == 1
        # 状态文件介导（§5.1）：每次读取全新读盘，修改不影响持久状态
        result["a"] = 999
        assert analyzer._resolve_source("v1")["a"].iloc[0] == 1

    def test_resolve_from_tables(self, analyzer):
        df = pd.DataFrame({"a": [1]})
        analyzer._tables["t1"] = analyzer._write_state(df, "table_t1")
        result = analyzer._resolve_source("t1")
        assert result is not None

    def test_resolve_priority_variable_over_table(self, analyzer):
        analyzer.store_dataframe("x", pd.DataFrame({"val": [1]}))
        analyzer._tables["x"] = analyzer._write_state(pd.DataFrame({"val": [2]}), "table_x")
        result = analyzer._resolve_source("x")
        assert result["val"].iloc[0] == 1

    def test_resolve_from_csv_file_with_escape_enabled(self, tmp_path):
        """低层逃生开关显式开启时：文件路径 source 可读（离线/低层测试兼容语义）"""
        csv_path = str(tmp_path / "data.csv")
        pd.DataFrame({"col": [42]}).to_csv(csv_path, index=False)
        analyzer = DataAnalyzer(session_id="s", allow_arbitrary_path_source=True)
        result = analyzer._resolve_source(csv_path)
        assert result is not None
        assert result["col"].iloc[0] == 42

    def test_resolve_from_csv_file_blocked_by_default(self, tmp_path):
        """生产语义：默认关闭任意路径逃生——文件路径 source 返回 None（显式入参绕过面）"""
        csv_path = str(tmp_path / "data.csv")
        pd.DataFrame({"col": [42]}).to_csv(csv_path, index=False)
        analyzer = DataAnalyzer(session_id="s")
        assert analyzer.allow_arbitrary_path_source is False
        assert analyzer._resolve_source(csv_path) is None

    def test_resolve_nonexistent_returns_none(self, analyzer):
        assert analyzer._resolve_source("no_such_var") is None

    def test_resolve_empty_string_returns_none(self, analyzer):
        assert analyzer._resolve_source("") is None

    def test_store_returns_path(self, analyzer):
        df = pd.DataFrame({"a": [1, 2, 3]})
        path = analyzer._store("my_var", df)
        assert os.path.basename(path).startswith("analysis_output_")
        assert analyzer._artifact_paths["my_var"] == path
        assert os.path.exists(path)

    def test_store_preserves_data(self, analyzer, tmp_path):
        df = pd.DataFrame({"x": [10, 20]})
        analyzer._store("s1", df)
        assert "s1" in analyzer._variables
        assert len(analyzer._resolve_source("s1")) == 2

    def test_store_csv_readable(self, analyzer):
        df = pd.DataFrame({"name": ["张三", "李四"], "age": [25, 30]})
        path = analyzer._store("chinese", df)
        loaded = pd.read_csv(path)
        assert loaded["name"].iloc[0] == "张三"


# ==================== 状态介导（§5.1 去内存驻留） ====================


class TestStateMediation:

    def test_store_writes_state_file_not_memory(self, analyzer):
        """_store 落状态文件 + 最终产物 CSV 双轨：_variables 只存路径（不驻留 DataFrame）"""
        df = pd.DataFrame({"a": [1, 2]})
        analyzer._store("v", df)
        path = analyzer._variables["v"]
        assert isinstance(path, str) and os.path.exists(path)
        assert path.startswith(analyzer.state_dir)
        # 最终产物 CSV 维持 temp 现状（§5.5 目录双轨）
        assert analyzer._artifact_paths["v"].startswith(analyzer.data_output_dir)
        assert len(analyzer._resolve_source("v")) == 2

    def test_state_engine_parquet_preferred(self, analyzer):
        """有 pyarrow 时落 parquet；缺失时降级 CSV（两者均为文件介导）"""
        engine = analyzer._state_engine()
        path = analyzer._write_state(pd.DataFrame({"a": [1]}), "x")
        assert path.endswith("." + engine)

    def test_workspace_dir_preferred_over_temp(self, tmp_path):
        """显式 workspace 注入时状态目录随 workspace 生命周期（§5.5）"""
        da = DataAnalyzer(session_id="s", tenant_id="t1", workspace_dir=str(tmp_path / "ws"))
        assert da.state_dir.startswith(str(tmp_path / "ws"))
        da.store_dataframe("v", pd.DataFrame({"a": [1]}))
        assert da._variables["v"].startswith(str(tmp_path / "ws"))

    @pytest.mark.asyncio
    async def test_load_table_does_not_retain_dataframe(self, analyzer, tmp_path):
        """load_table 落盘后立即释放：行数可查但内存不再持有表"""
        csv_path = str(tmp_path / "t.csv")
        pd.DataFrame({"a": [1, 2, 3]}).to_csv(csv_path, index=False)
        tid = await analyzer.load_table({"table_id": "tt", "source": {"type": "excel", "file_path": csv_path}})
        assert analyzer.table_rows("tt") == 3
        assert isinstance(analyzer._tables["tt"], str)
        assert len(analyzer._resolve_source("tt")) == 3

    def test_store_dataframe_no_artifact_csv(self, analyzer):
        """store_dataframe 只写工作状态，不产生最终产物 CSV（load_output 复用路径）"""
        analyzer.store_dataframe("v", pd.DataFrame({"a": [1]}))
        assert "v" in analyzer._variables
        assert "v" not in analyzer._artifact_paths


class TestStateMediationMixedColumn:
    """混合列（数字 + 占位符）降级场景：2026-11-20 生产事故回归

    根因：to_parquet 遇 object 混合列（如单价列同时含数字与 — 占位符）
    报 ArrowInvalid，load_table 直接失败。修复：parquet 写失败降级 CSV。
    """

    @pytest.fixture
    def mixed_df(self):
        """模拟生产事故形态：pd.read_excel 读出的 object 混合列"""
        return pd.DataFrame({
            "成本项": ["原料", "人工", "能耗"],
            "单价(元)": [12.5, "—", 8.3],
        })

    def test_write_state_mixed_column_falls_back_to_csv(self, analyzer, mixed_df):
        if analyzer._state_engine() != "parquet":
            pytest.skip("无 pyarrow 环境本就走 CSV，降级逻辑不触发")
        path = analyzer._write_state(mixed_df, "table_mixed")
        assert path.endswith(".csv"), f"混合列应降级为 CSV，实际: {path}"
        assert os.path.exists(path)
        # 半截 parquet 残留必须清理
        parquet_path = path[:-4] + ".parquet"
        assert not os.path.exists(parquet_path)

    def test_write_state_mixed_column_roundtrip(self, analyzer, mixed_df):
        if analyzer._state_engine() != "parquet":
            pytest.skip("无 pyarrow 环境本就走 CSV，降级逻辑不触发")
        path = analyzer._write_state(mixed_df, "table_mixed")
        back = analyzer._read_state(path)
        assert list(back.columns) == ["成本项", "单价(元)"]
        assert len(back) == 3
        # 占位符原值保留（读回为 CSV 文本形态）
        assert str(back.loc[1, "单价(元)"]).strip() == "—"

    def test_store_dataframe_mixed_column(self, analyzer, mixed_df):
        """store_dataframe 同走 _write_state，混合列不炸（LLM transform 产物路径）"""
        path = analyzer.store_dataframe("v_mixed", mixed_df)
        assert os.path.exists(path)
        assert len(analyzer._resolve_source("v_mixed")) == 3

    @pytest.mark.asyncio
    async def test_load_table_mixed_excel_column(self, analyzer, tmp_path, mixed_df):
        """端到端复现生产事故：Excel 单价列含数字 + — 占位符，load_table 不再失败"""
        if analyzer._state_engine() != "parquet":
            pytest.skip("无 pyarrow 环境本就走 CSV，降级逻辑不触发")
        xlsx = str(tmp_path / "cost_baseline.xlsx")
        mixed_df.to_excel(xlsx, index=False)
        tid = await analyzer.load_table({
            "table_id": "4462",
            "source": {"type": "excel", "file_path": xlsx},
        })
        assert tid == "4462"
        assert analyzer.table_rows("4462") == 3
        df = analyzer._resolve_source("4462")
        assert list(df.columns) == ["成本项", "单价(元)"]

    def test_write_state_numeric_column_still_parquet(self, analyzer):
        """纯数字列（含 None）不受影响，仍走 parquet 快路径"""
        if analyzer._state_engine() != "parquet":
            pytest.skip("无 pyarrow 环境本就走 CSV")
        path = analyzer._write_state(pd.DataFrame({"a": [1.5, None, 2.5]}), "table_num")
        assert path.endswith(".parquet")


# ==================== 过滤引擎：_apply_filters ====================


class TestApplyFilters:

    def test_eq(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "eq", "value": "华东"}],
        )
        assert all(result["region"] == "华东")
        assert len(result) == 3

    def test_neq(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "neq", "value": "华东"}],
        )
        assert all(result["region"] != "华东")

    def test_gt(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "sales", "op": "gt", "value": 150}],
        )
        assert all(result["sales"] > 150)

    def test_gte(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "sales", "op": "gte", "value": 200}],
        )
        assert all(result["sales"] >= 200)

    def test_lt(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "sales", "op": "lt", "value": 150}],
        )
        assert all(result["sales"] < 150)

    def test_lte(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "sales", "op": "lte", "value": 130}],
        )
        assert all(result["sales"] <= 130)

    def test_in_with_list(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "in", "value": ["华东", "华南"]}],
        )
        assert set(result["region"]).issubset({"华东", "华南"})

    def test_in_with_single_value(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "in", "value": "华东"}],
        )
        assert all(result["region"] == "华东")

    def test_not_in(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "not_in", "value": ["华东"]}],
        )
        assert "华东" not in result["region"].values

    def test_contains(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "contains", "value": "华"}],
        )
        assert len(result) == 8  # 所有区域都含"华"

    def test_startswith(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [{"column": "region", "op": "startswith", "value": "华东"}],
        )
        assert all(result["region"].str.startswith("华东"))

    def test_unsupported_op_raises(self, loaded_analyzer):
        with pytest.raises(ValueError, match="不支持的操作符"):
            loaded_analyzer._apply_filters(
                loaded_analyzer._resolve_source("t1"),
                [{"column": "sales", "op": "regex", "value": ".*"}],
            )

    def test_missing_column_raises(self, loaded_analyzer):
        with pytest.raises(ValueError, match="列不存在"):
            loaded_analyzer._apply_filters(
                loaded_analyzer._resolve_source("t1"),
                [{"column": "no_col", "op": "eq", "value": 1}],
            )

    def test_empty_filters_returns_all(self, loaded_analyzer):
        df = loaded_analyzer._resolve_source("t1")
        result = loaded_analyzer._apply_filters(df, [])
        assert len(result) == len(df)

    def test_multiple_filters_combined(self, loaded_analyzer):
        result = loaded_analyzer._apply_filters(
            loaded_analyzer._resolve_source("t1"),
            [
                {"column": "region", "op": "eq", "value": "华东"},
                {"column": "sales", "op": "gt", "value": 100},
            ],
        )
        assert all(result["region"] == "华东")
        assert all(result["sales"] > 100)


# ==================== query ====================


class TestQuery:

    def test_basic_query(self, loaded_analyzer):
        result = loaded_analyzer.query("t1")
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 8

    def test_query_with_columns(self, loaded_analyzer):
        result = loaded_analyzer.query("t1", columns=["region", "sales"])
        assert list(result.columns) == ["region", "sales"]

    def test_query_with_filter(self, loaded_analyzer):
        result = loaded_analyzer.query(
            "t1", filters=[{"column": "region", "op": "eq", "value": "华东"}]
        )
        assert all(result["region"] == "华东")

    def test_query_with_sort_desc(self, loaded_analyzer):
        result = loaded_analyzer.query("t1", sort_by="sales", sort_order="desc")
        assert result["sales"].iloc[0] == 250

    def test_query_with_sort_asc(self, loaded_analyzer):
        result = loaded_analyzer.query("t1", sort_by="sales", sort_order="asc")
        assert result["sales"].iloc[0] == 100

    def test_query_with_limit(self, loaded_analyzer):
        result = loaded_analyzer.query("t1", limit=3)
        assert len(result) == 3

    def test_query_combined(self, loaded_analyzer):
        result = loaded_analyzer.query(
            "t1",
            columns=["region", "sales"],
            filters=[{"column": "sales", "op": "gte", "value": 150}],
            sort_by="sales",
            sort_order="desc",
            limit=2,
        )
        assert len(result) == 2
        assert result["sales"].iloc[0] >= result["sales"].iloc[1]

    def test_query_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.query("no_table")

    def test_query_invalid_sort_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="排序列不存在"):
            loaded_analyzer.query("t1", sort_by="no_col")

    def test_query_all_invalid_columns(self, loaded_analyzer):
        with pytest.raises(ValueError, match="指定的列均不存在"):
            loaded_analyzer.query("t1", columns=["xxx", "yyy"])

    def test_query_invalid_filter_op(self, loaded_analyzer):
        with pytest.raises(ValueError, match="不支持的操作符"):
            loaded_analyzer.query(
                "t1",
                filters=[{"column": "sales", "op": "invalid", "value": 1}],
            )


# ==================== aggregate ====================


class TestAggregate:

    def test_single_agg(self, loaded_analyzer):
        result = loaded_analyzer.aggregate(
            "t1",
            group_by=["region"],
            aggregations=[{"column": "sales", "function": "sum", "alias": "总销售额"}],
        )
        assert "总销售额" in result.columns
        assert "region" in result.columns

    def test_multiple_agg_functions(self, loaded_analyzer):
        result = loaded_analyzer.aggregate(
            "t1",
            group_by=["region"],
            aggregations=[
                {"column": "sales", "function": "sum", "alias": "total"},
                {"column": "sales", "function": "mean", "alias": "avg"},
                {"column": "sales", "function": "count", "alias": "cnt"},
            ],
        )
        assert "total" in result.columns
        assert "avg" in result.columns
        assert "cnt" in result.columns

    def test_default_alias(self, loaded_analyzer):
        result = loaded_analyzer.aggregate(
            "t1",
            group_by=["region"],
            aggregations=[{"column": "sales", "function": "sum"}],
        )
        assert "sales_sum" in result.columns

    def test_agg_with_sort(self, loaded_analyzer):
        result = loaded_analyzer.aggregate(
            "t1",
            group_by=["region"],
            aggregations=[{"column": "sales", "function": "sum", "alias": "total"}],
            sort_by="total",
            sort_order="desc",
        )
        assert result["total"].iloc[0] > result["total"].iloc[-1]

    def test_agg_with_limit(self, loaded_analyzer):
        result = loaded_analyzer.aggregate(
            "t1",
            group_by=["region"],
            aggregations=[{"column": "sales", "function": "sum"}],
            limit=2,
        )
        assert len(result) == 2

    def test_agg_invalid_group_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="分组列不存在"):
            loaded_analyzer.aggregate(
                "t1",
                group_by=["no_col"],
                aggregations=[{"column": "sales", "function": "sum"}],
            )

    def test_agg_invalid_agg_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="聚合列不存在"):
            loaded_analyzer.aggregate(
                "t1",
                group_by=["region"],
                aggregations=[{"column": "no_col", "function": "sum"}],
            )

    def test_agg_unsupported_function(self, loaded_analyzer):
        with pytest.raises(ValueError, match="不支持的聚合函数"):
            loaded_analyzer.aggregate(
                "t1",
                group_by=["region"],
                aggregations=[{"column": "sales", "function": "custom_func"}],
            )

    def test_agg_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.aggregate(
                "no_table",
                group_by=["region"],
                aggregations=[{"column": "sales", "function": "sum"}],
            )


# ==================== merge ====================


class TestMerge:

    def test_left_merge(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1, 2, 3], "name": ["A", "B", "C"]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1, 2, 4], "score": [90, 85, 70]}))
        result = analyzer.merge("left", "right", "id", "id", how="left")
        assert len(result) == 3
        assert result["score"].iloc[2] is np.nan or pd.isna(result["score"].iloc[2])

    def test_inner_merge(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1, 2, 3], "a": [10, 20, 30]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1, 2, 4], "b": [40, 50, 60]}))
        result = analyzer.merge("left", "right", "id", "id", how="inner")
        assert len(result) == 2

    def test_outer_merge(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1, 3], "a": [10, 30]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [2, 3], "b": [50, 60]}))
        result = analyzer.merge("left", "right", "id", "id", how="outer")
        assert len(result) == 3

    def test_merge_left_table_not_found(self, analyzer):
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="左表不存在"):
            analyzer.merge("no_left", "right", "id", "id")

    def test_merge_right_table_not_found(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="右表不存在"):
            analyzer.merge("left", "no_right", "id", "id")

    def test_merge_left_column_not_found(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1], "v": [1]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="左表关联列不存在"):
            analyzer.merge("left", "right", "no_col", "id")

    def test_merge_right_column_not_found(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1], "v": [1]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="右表关联列不存在"):
            analyzer.merge("left", "right", "id", "no_col")

    def test_merge_invalid_how(self, analyzer):
        analyzer.store_dataframe("left", pd.DataFrame({"id": [1], "v": [1]}))
        analyzer.store_dataframe("right", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="不支持的关联方式"):
            analyzer.merge("left", "right", "id", "id", how="cross")


# ==================== append（纵向堆叠，UNION ALL 语义） ====================


class TestAppend:

    def test_basic_append(self, analyzer):
        """正常堆叠：行数相加，保持 sources 顺序，不排序不去重"""
        analyzer.store_dataframe("a", pd.DataFrame({"region": ["华东"], "sales": [100]}))
        analyzer.store_dataframe("b", pd.DataFrame({"region": ["华北"], "sales": [200]}))
        result = analyzer.append(["a", "b"])
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2
        assert list(result["region"]) == ["华东", "华北"]
        assert list(result["sales"]) == [100, 200]

    def test_append_column_union_fills_nan(self, analyzer):
        """列集并集：某表缺失的列补 NaN"""
        analyzer.store_dataframe("a", pd.DataFrame({"sales": [100], "cost": [60]}))
        analyzer.store_dataframe("b", pd.DataFrame({"sales": [200]}))
        result = analyzer.append(["a", "b"])
        assert set(result.columns) == {"sales", "cost"}
        assert result["cost"].iloc[0] == 60
        assert pd.isna(result["cost"].iloc[1])

    def test_append_label_columns(self, analyzer):
        """label_columns 按 sources 顺序为每张表插入常量标签列"""
        analyzer.store_dataframe("cn_1", pd.DataFrame({"v": [1]}))
        analyzer.store_dataframe("us_1", pd.DataFrame({"v": [2]}))
        result = analyzer.append(
            ["cn_1", "us_1"],
            label_columns={"国家": ["中国", "美国"], "月份": ["1月", "2月"]},
        )
        assert list(result["国家"]) == ["中国", "美国"]
        assert list(result["月份"]) == ["1月", "2月"]

    def test_append_label_length_mismatch_raises(self, analyzer):
        """label_columns 值列表长度不等于 len(sources) 时抛 ValueError"""
        analyzer.store_dataframe("a", pd.DataFrame({"v": [1]}))
        analyzer.store_dataframe("b", pd.DataFrame({"v": [2]}))
        with pytest.raises(ValueError, match="必须等于 sources 数量"):
            analyzer.append(["a", "b"], label_columns={"国家": ["中国"]})

    def test_append_source_not_found_raises(self, analyzer):
        """任一 source 不存在时抛 ValueError"""
        analyzer.store_dataframe("a", pd.DataFrame({"v": [1]}))
        with pytest.raises(ValueError, match="数据源不存在"):
            analyzer.append(["a", "no_such_source"])

    def test_append_empty_sources_raises(self, analyzer):
        with pytest.raises(ValueError, match="sources 不能为空"):
            analyzer.append([])

    def test_append_then_aggregate(self, analyzer):
        """模式G 回归：一次堆叠打标 → 一次 aggregate 按来源分组汇总"""
        analyzer.store_dataframe("cn_1", pd.DataFrame({"销售额": [100, 150]}))
        analyzer.store_dataframe("us_1", pd.DataFrame({"销售额": [200, 250]}))
        analyzer.store_dataframe("cn_2", pd.DataFrame({"销售额": [120, 180]}))
        analyzer._store(
            "all_data",
            analyzer.append(
                ["cn_1", "us_1", "cn_2"],
                label_columns={"国家": ["中国", "美国", "中国"], "月份": ["1月", "1月", "2月"]},
            ),
        )
        result = analyzer.aggregate(
            "all_data",
            group_by=["国家"],
            aggregations=[{"column": "销售额", "function": "sum"}],
        )
        totals = dict(zip(result["国家"], result["销售额_sum"]))
        assert totals["中国"] == 550  # 100+150+120+180
        assert totals["美国"] == 450  # 200+250


# ==================== pivot ====================


class TestPivot:

    def test_basic_pivot(self, loaded_analyzer):
        result = loaded_analyzer.pivot("t1", index="region", columns="product", values="sales")
        assert "region" in result.columns
        assert len(result) == 3  # 3 个区域

    def test_pivot_missing_index(self, loaded_analyzer):
        with pytest.raises(ValueError, match="index 列不存在"):
            loaded_analyzer.pivot("t1", index="no_col", columns="product", values="sales")

    def test_pivot_missing_columns(self, loaded_analyzer):
        with pytest.raises(ValueError, match="columns 列不存在"):
            loaded_analyzer.pivot("t1", index="region", columns="no_col", values="sales")

    def test_pivot_missing_values(self, loaded_analyzer):
        with pytest.raises(ValueError, match="values 列不存在"):
            loaded_analyzer.pivot("t1", index="region", columns="product", values="no_col")

    def test_pivot_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.pivot("no_table", index="a", columns="b", values="c")


# ==================== calculate ====================


class TestCalculate:

    def test_arithmetic(self, loaded_analyzer):
        result = loaded_analyzer.calculate(
            "t1",
            operations=[{"expr": "sales * 1.1", "alias": "taxed"}],
        )
        assert "taxed" in result.columns
        assert result["taxed"].iloc[0] == pytest.approx(110.0)

    def test_if_condition(self, loaded_analyzer):
        result = loaded_analyzer.calculate(
            "t1",
            operations=[{"expr": 'if(sales > 150, "high", "low")', "alias": "level"}],
        )
        assert set(result["level"].unique()) == {"high", "low"}

    def test_math_functions(self, loaded_analyzer):
        result = loaded_analyzer.calculate(
            "t1",
            operations=[
                {"expr": "round(sales / 3, 2)", "alias": "rounded"},
                {"expr": "sqrt(sales)", "alias": "root"},
            ],
        )
        assert "rounded" in result.columns
        assert "root" in result.columns
        assert result["root"].iloc[0] == pytest.approx(10.0)

    def test_nested_if(self, loaded_analyzer):
        result = loaded_analyzer.calculate(
            "t1",
            operations=[{
                "expr": 'if(sales > 200, "A", if(sales > 150, "B", "C"))',
                "alias": "grade",
            }],
        )
        assert set(result["grade"].unique()).issubset({"A", "B", "C"})

    def test_multi_column_expr(self, loaded_analyzer):
        result = loaded_analyzer.calculate(
            "t1",
            operations=[{"expr": "sales - cost", "alias": "profit"}],
        )
        assert "profit" in result.columns
        assert result["profit"].iloc[0] == 40  # 100 - 60

    def test_calculate_missing_expr(self, loaded_analyzer):
        with pytest.raises(ValueError, match="必须包含 expr 和 alias"):
            loaded_analyzer.calculate("t1", operations=[{"alias": "x"}])

    def test_calculate_missing_alias(self, loaded_analyzer):
        with pytest.raises(ValueError, match="必须包含 expr 和 alias"):
            loaded_analyzer.calculate("t1", operations=[{"expr": "1+1"}])

    def test_calculate_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.calculate("no_table", operations=[{"expr": "1", "alias": "x"}])

    def test_column_name_not_substring_replaced(self, loaded_analyzer):
        """验证短列名不会误替换长列名中的子串"""
        df = pd.DataFrame({"price": [10], "unit_price": [5]})
        analyzer = DataAnalyzer()
        analyzer.store_dataframe("test", df)
        result = analyzer.calculate(
            "test",
            operations=[{"expr": "unit_price * 2", "alias": "doubled"}],
        )
        assert result["doubled"].iloc[0] == 10


# ==================== compare ====================


class TestCompare:

    def test_basic_compare(self, loaded_analyzer):
        result = loaded_analyzer.compare("t1", compare_column="region", value_column="sales")
        assert "占比(%)" in result.columns
        assert result["占比(%)"].sum() == pytest.approx(100.0, abs=0.1)

    def test_compare_with_top_n(self, loaded_analyzer):
        result = loaded_analyzer.compare("t1", compare_column="product", value_column="sales", top_n=2)
        assert len(result) == 2

    def test_compare_with_baseline(self, loaded_analyzer):
        result = loaded_analyzer.compare(
            "t1",
            compare_column="region",
            value_column="sales",
            baseline_column="cost",
        )
        assert "比率" in result.columns
        assert "cost" in result.columns

    def test_compare_zero_total(self, analyzer):
        """总和为 0 时占比应为 0.0"""
        analyzer.store_dataframe("zeros", pd.DataFrame({"dim": ["A", "B"], "val": [0, 0]}))
        result = analyzer.compare("zeros", compare_column="dim", value_column="val")
        assert all(result["占比(%)"] == 0.0)

    def test_compare_missing_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="对比列不存在"):
            loaded_analyzer.compare("t1", compare_column="no_col", value_column="sales")

    def test_compare_missing_value_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数值列不存在"):
            loaded_analyzer.compare("t1", compare_column="region", value_column="no_col")

    def test_compare_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.compare("no_table", compare_column="a", value_column="b")


# ==================== trend ====================


class TestTrend:

    def test_monthly_trend(self, loaded_analyzer):
        result = loaded_analyzer.trend("t1", date_column="date", value_column="sales", freq="M")
        assert "period" in result.columns
        assert "环比变化率" in result.columns
        assert len(result) >= 1

    def test_trend_with_group_by(self, loaded_analyzer):
        result = loaded_analyzer.trend(
            "t1", date_column="date", value_column="sales", freq="M", group_by="region",
        )
        assert "region" in result.columns

    def test_trend_first_row_pct_change_is_nan(self, loaded_analyzer):
        result = loaded_analyzer.trend("t1", date_column="date", value_column="sales", freq="M")
        assert pd.isna(result["环比变化率"].iloc[0])

    def test_trend_invalid_date(self, analyzer):
        """无效日期行应被自动丢弃"""
        analyzer.store_dataframe("mixed", pd.DataFrame({
            "dt": ["2024-01-01", "not-a-date", "2024-02-01"],
            "val": [10, 20, 30],
        }))
        result = analyzer.trend("mixed", date_column="dt", value_column="val", freq="M")
        assert len(result) == 2  # 只有 2 个有效日期行

    def test_trend_all_invalid_dates(self, analyzer):
        """全部无效日期应返回空 DataFrame"""
        analyzer.store_dataframe("bad", pd.DataFrame({
            "dt": ["not-a-date", "also-bad"],
            "val": [10, 20],
        }))
        result = analyzer.trend("bad", date_column="dt", value_column="val")
        assert result.empty

    def test_trend_missing_date_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="日期列不存在"):
            loaded_analyzer.trend("t1", date_column="no_col", value_column="sales")

    def test_trend_missing_value_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数值列不存在"):
            loaded_analyzer.trend("t1", date_column="date", value_column="no_col")

    def test_trend_missing_group_by_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="分组列不存在"):
            loaded_analyzer.trend("t1", date_column="date", value_column="sales", group_by="no_col")

    def test_trend_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.trend("no_table", date_column="d", value_column="v")


# ==================== to_table ====================


class TestToTable:

    def test_basic_to_table(self, loaded_analyzer):
        result = loaded_analyzer.to_table("t1")
        assert "columns" in result
        assert "rows" in result
        assert result["row_count"] == 8
        assert result["total_count"] == 8

    def test_to_table_with_columns(self, loaded_analyzer):
        result = loaded_analyzer.to_table("t1", columns=["region", "sales"])
        assert result["columns"] == ["region", "sales"]

    def test_to_table_max_rows(self, loaded_analyzer):
        result = loaded_analyzer.to_table("t1", max_rows=3)
        assert result["row_count"] == 3
        assert result["total_count"] == 8

    def test_to_table_numpy_type_conversion(self, analyzer):
        df = pd.DataFrame({
            "int_col": np.array([1, 2], dtype=np.int64),
            "float_col": np.array([1.5, 2.5], dtype=np.float64),
            "bool_col": np.array([True, False], dtype=np.bool_),
        })
        analyzer.store_dataframe("types", df)
        result = analyzer.to_table("types")
        row = result["rows"][0]
        assert isinstance(row[0], int)
        assert isinstance(row[1], float)
        assert isinstance(row[2], bool)

    def test_to_table_nan_to_none(self, analyzer):
        df = pd.DataFrame({"val": [1.0, np.nan]})
        analyzer.store_dataframe("nan_test", df)
        result = analyzer.to_table("nan_test")
        assert result["rows"][1][0] is None

    def test_to_table_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.to_table("no_table")


# ==================== to_chart ====================


class TestToChart:

    def test_bar_chart(self, loaded_analyzer, tmp_path):
        loaded_analyzer.chart_output_dir = str(tmp_path / "charts")
        agg = loaded_analyzer.aggregate("t1", group_by=["region"], aggregations=[
            {"column": "sales", "function": "sum", "alias": "total"},
        ])
        loaded_analyzer._store("chart_data", agg)
        result = loaded_analyzer.to_chart("chart_data", chart_type="bar", x_column="region", y_columns=["total"])
        assert os.path.exists(result["file_path"])
        assert result["chart_type"] == "bar"

    def test_line_chart(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("line_data", pd.DataFrame({
            "month": ["Jan", "Feb", "Mar"],
            "val": [10, 20, 30],
        }))
        result = analyzer.to_chart("line_data", chart_type="line", x_column="month", y_columns=["val"])
        assert os.path.exists(result["file_path"])

    def test_pie_chart(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("pie_data", pd.DataFrame({
            "label": ["A", "B", "C"],
            "value": [30, 50, 20],
        }))
        result = analyzer.to_chart("pie_data", chart_type="pie", x_column="label", y_columns=["value"])
        assert os.path.exists(result["file_path"])

    def test_scatter_chart(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("scatter_data", pd.DataFrame({
            "x": [1, 2, 3, 4, 5],
            "y": [2, 4, 5, 4, 5],
        }))
        result = analyzer.to_chart("scatter_data", chart_type="scatter", x_column="x", y_columns=["y"])
        assert os.path.exists(result["file_path"])

    def test_stacked_bar_chart(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("stacked", pd.DataFrame({
            "cat": ["A", "B"],
            "v1": [10, 20],
            "v2": [30, 40],
        }))
        result = analyzer.to_chart("stacked", chart_type="stacked_bar", x_column="cat", y_columns=["v1", "v2"])
        assert os.path.exists(result["file_path"])

    def test_grouped_bar_chart(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("grouped", pd.DataFrame({
            "cat": ["A", "B"],
            "v1": [10, 20],
            "v2": [30, 40],
        }))
        result = analyzer.to_chart("grouped", chart_type="grouped_bar", x_column="cat", y_columns=["v1", "v2"])
        assert os.path.exists(result["file_path"])

    def test_chart_auto_detect_y_columns(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("auto_y", pd.DataFrame({
            "name": ["A", "B"],
            "val1": [10, 20],
            "val2": [30, 40],
        }))
        result = analyzer.to_chart("auto_y", chart_type="bar", x_column="name")
        assert len(result["data_columns"]) >= 2

    def test_chart_missing_x_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="X 轴列不存在"):
            loaded_analyzer.to_chart("t1", chart_type="bar", x_column="no_col")

    def test_chart_missing_y_column(self, loaded_analyzer):
        with pytest.raises(ValueError, match="Y 轴列不存在"):
            loaded_analyzer.to_chart("t1", chart_type="bar", x_column="region", y_columns=["no_col"])

    def test_chart_no_numeric_columns(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("no_num", pd.DataFrame({
            "name": ["A", "B"],
            "label": ["x", "y"],
        }))
        with pytest.raises(ValueError, match="未指定 y_columns"):
            analyzer.to_chart("no_num", chart_type="bar", x_column="name")

    def test_chart_unsupported_type(self, analyzer, tmp_path):
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("chart_test", pd.DataFrame({
            "x": [1, 2], "y": [3, 4],
        }))
        with pytest.raises(ValueError, match="不支持的图表类型"):
            analyzer.to_chart("chart_test", chart_type="radar", x_column="x", y_columns=["y"])

    def test_chart_source_not_found(self, loaded_analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            loaded_analyzer.to_chart("no_table", chart_type="bar", x_column="a")

    def test_to_chart_group_by_auto_pivot(self, analyzer):
        """group_by 自动透视长表为宽表，实现多系列分组柱状图"""
        df = pd.DataFrame({
            "品类": ["T恤", "T恤", "T恤", "外套", "外套", "外套"],
            "渠道": ["淘宝", "京东", "拼多多", "淘宝", "京东", "拼多多"],
            "毛利": [10000, 8000, 5000, 20000, 15000, 9000],
        })
        analyzer._store("long_data", df)
        result = analyzer.to_chart(
            "long_data", chart_type="grouped_bar",
            x_column="品类", y_columns=["毛利"], group_by="渠道",
            title="各品类分渠道毛利对比",
        )
        assert result["chart_type"] == "grouped_bar"
        assert os.path.exists(result["file_path"])
        # 透视后 data_columns 应包含三个渠道列
        cols = result["data_columns"]
        assert "淘宝" in cols
        assert "京东" in cols
        assert "拼多多" in cols

    def test_to_chart_group_by_infer_value(self, analyzer):
        """group_by 不传 y_columns 时，自动推断唯一数值列"""
        df = pd.DataFrame({
            "品类": ["T恤", "T恤", "外套", "外套"],
            "渠道": ["淘宝", "京东", "淘宝", "京东"],
            "毛利": [10000, 8000, 20000, 15000],
        })
        analyzer._store("long2", df)
        result = analyzer.to_chart(
            "long2", chart_type="bar",
            x_column="品类", y_columns=None, group_by="渠道",
            title="自动推断值列",
        )
        assert result["chart_type"] == "bar"
        assert "淘宝" in result["data_columns"]
        assert "京东" in result["data_columns"]

    def test_to_chart_group_by_ambiguous_numeric_raises(self, analyzer):
        """group_by 存在、无 y_columns、且有多个数值列 → 抛 ValueError"""
        df = pd.DataFrame({
            "品类": ["T恤", "T恤", "外套", "外套"],
            "渠道": ["淘宝", "京东", "淘宝", "京东"],
            "毛利": [10000, 8000, 20000, 15000],
            "成本": [6000, 5000, 12000, 9000],
        })
        analyzer._store("ambig", df)
        with pytest.raises(ValueError, match="数值列"):
            analyzer.to_chart(
                "ambig", chart_type="bar",
                x_column="品类", y_columns=None, group_by="渠道",
                title="歧义",
            )

    def test_to_chart_group_by_not_in_columns_ignored(self, analyzer):
        """group_by 列不存在 → 忽略，走原逻辑不报错"""
        df = pd.DataFrame({
            "品类": ["T恤", "外套"],
            "毛利": [10000, 20000],
        })
        analyzer._store("simple", df)
        result = analyzer.to_chart(
            "simple", chart_type="bar",
            x_column="品类", y_columns=["毛利"], group_by="不存在的列",
            title="group_by忽略",
        )
        assert result["chart_type"] == "bar"
        assert os.path.exists(result["file_path"])

    def test_to_chart_group_by_conflicts_raise(self, analyzer):
        """group_by 与 x_column 或值列同名 → 抛明确错误，而非 pandas 内部异常"""
        df = pd.DataFrame({
            "品类": ["T恤", "T恤", "外套", "外套"],
            "渠道": ["淘宝", "京东", "淘宝", "京东"],
            "毛利": [100, 200, 300, 400],
        })
        analyzer._store("conflict", df)
        # group_by == x_column
        with pytest.raises(ValueError, match="x_column 相同"):
            analyzer.to_chart(
                "conflict", chart_type="bar",
                x_column="品类", y_columns=["毛利"], group_by="品类",
                title="x冲突",
            )
        # group_by == value_col
        with pytest.raises(ValueError, match="值列相同"):
            analyzer.to_chart(
                "conflict", chart_type="bar",
                x_column="品类", y_columns=["毛利"], group_by="毛利",
                title="值列冲突",
            )

    # ---------- 图表主题 ----------

    def test_chart_default_theme_is_ft(self, analyzer, tmp_path):
        """不传 theme 时默认财经风(ft)"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B"], "v": [10, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"])
        assert result["theme"] == "ft"
        assert result["theme_name"] == "财经风"
        assert os.path.exists(result["file_path"])

    def test_chart_theme_corporate(self, analyzer, tmp_path):
        """theme=corporate 商务深蓝"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B"], "v": [10, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"], theme="corporate")
        assert result["theme"] == "corporate"
        assert result["theme_name"] == "商务深蓝"
        assert os.path.exists(result["file_path"])

    def test_chart_theme_morandi(self, analyzer, tmp_path):
        """theme=morandi 莫兰迪（圆角柱）"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B"], "v": [10, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"], theme="morandi")
        assert result["theme_name"] == "莫兰迪"
        assert os.path.exists(result["file_path"])

    def test_chart_theme_dark(self, analyzer, tmp_path):
        """theme=dark 深色科技（圆角柱，深色底）"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B"], "v": [10, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"], theme="dark")
        assert result["theme_name"] == "深色科技"
        assert os.path.exists(result["file_path"])

    def test_chart_theme_dark_pie(self, analyzer, tmp_path):
        """深色主题下饼图正常（验证 wedge 边缝与百分比配色）"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B", "C"], "v": [30, 50, 20]}))
        result = analyzer.to_chart("td", chart_type="pie", x_column="cat", y_columns=["v"], theme="dark")
        assert result["theme_name"] == "深色科技"
        assert os.path.exists(result["file_path"])

    def test_chart_unknown_theme_falls_back(self, analyzer, tmp_path):
        """未知 theme 键回退默认 ft，不报错"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B"], "v": [10, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"], theme="nonexistent")
        assert result["theme_name"] == "财经风"
        assert os.path.exists(result["file_path"])

    def test_chart_negative_values_morandi(self, analyzer, tmp_path):
        """含负值数据在圆角主题(morandi)下回退直角柱，负值完整可见，不报错"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"cat": ["A", "B", "C"], "v": [10, -5, 20]}))
        result = analyzer.to_chart("td", chart_type="bar", x_column="cat", y_columns=["v"], theme="morandi")
        assert result["theme_name"] == "莫兰迪"
        assert os.path.exists(result["file_path"])

    def test_chart_line_theme_returns_theme_name(self, analyzer, tmp_path):
        """非 bar 图（line）切换主题后返回值带 theme/theme_name"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({"m": ["1月", "2月", "3月"], "v": [10, 20, 30]}))
        result = analyzer.to_chart("td", chart_type="line", x_column="m", y_columns=["v"], theme="corporate")
        assert result["theme"] == "corporate"
        assert result["theme_name"] == "商务深蓝"
        assert os.path.exists(result["file_path"])

    def test_chart_pie_more_categories_than_palette(self, analyzer, tmp_path):
        """饼图类目数 > 色板长度(10)时插值派生唯一色，生成成功"""
        analyzer.chart_output_dir = str(tmp_path / "charts")
        analyzer.store_dataframe("td", pd.DataFrame({
            "cat": [f"C{i}" for i in range(12)],
            "v": [10, 20, 15, 25, 30, 12, 18, 22, 28, 16, 24, 14],
        }))
        result = analyzer.to_chart("td", chart_type="pie", x_column="cat", y_columns=["v"], theme="ft")
        assert result["theme_name"] == "财经风"
        assert os.path.exists(result["file_path"])

    # ---------- 图例防重叠 ----------

    def test_legend_outside_plot_area(self):
        """图例锚定在绘图区外上方：无论系列数多少，包围盒都与坐标区零重叠"""
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch

        from src.tools.data_analysis.data_analyzer import CHART_THEMES, DEFAULT_CHART_THEME

        t = CHART_THEMES[DEFAULT_CHART_THEME]
        for n_series in (1, 4, 10):
            fig, ax = plt.subplots(figsize=(12, 6))
            try:
                handles = [Patch(facecolor="C0", label=f"系列{i}") for i in range(n_series)]
                leg = DataAnalyzer._style_legend(ax, t, handles=handles)
                fig.canvas.draw()
                leg_bb = leg.get_window_extent()
                ax_bb = ax.get_window_extent()
                assert not leg_bb.overlaps(ax_bb), f"{n_series} 系列：图例与绘图区重叠"
                # 图例整体位于绘图区上方，而非左侧/右侧/内部
                assert leg_bb.y0 >= ax_bb.y1, f"{n_series} 系列：图例底边低于绘图区顶边"
            finally:
                plt.close(fig)

    def test_legend_multi_row_shifts_title(self):
        """多系列多行图例向上生长顶到主标题时，标题被上移让位，两者不重叠"""
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch

        from src.tools.data_analysis.data_analyzer import CHART_THEMES, DEFAULT_CHART_THEME

        t = CHART_THEMES[DEFAULT_CHART_THEME]
        fig, ax = plt.subplots(figsize=(12, 6))
        try:
            handles = [Patch(facecolor="C0", label=f"超长系列名称第{i}项") for i in range(10)]
            leg = DataAnalyzer._style_legend(ax, t, handles=handles)
            title_artist = ax.text(0, 1.13, "这是一个非常长的主标题用于测试避让",
                                   transform=ax.transAxes, fontsize=15, fontweight="bold")
            DataAnalyzer._avoid_title_legend_overlap(fig, ax, leg, title_artist)
            fig.canvas.draw()
            assert not leg.get_window_extent().overlaps(title_artist.get_window_extent())
        finally:
            plt.close(fig)


# ==================== 系列取色（多渠道不混淆） ====================


class TestSeriesColors:

    def test_theme_palettes_unique_and_backward_compatible(self):
        """每主题色板 ≥10 色且无重复；前 3 色保持原始主色，旧图表视觉不变。"""
        original_primary = {
            "ft": ["#990F3D", "#0F5499", "#4D8B31"],
            "corporate": ["#1F3A5F", "#5B8FB9", "#C9A66B"],
            "morandi": ["#6B7B8C", "#B5A28E", "#9CAE9B"],
            "dark": ["#22D3EE", "#F472B6", "#A78BFA"],
        }
        assert set(CHART_THEMES) == set(original_primary)
        for key, t in CHART_THEMES.items():
            pal = t["palette"]
            assert len(pal) >= 10, f"主题 {key} 色板应有至少 10 色"
            assert len(set(pal)) == len(pal), f"主题 {key} 色板存在重复色"
            assert pal[:3] == original_primary[key], f"主题 {key} 前 3 主色不应变化"

    def test_series_colors_unique_within_palette(self, analyzer):
        """系列数在色板内：每系列一色、互不重复（6 渠道场景回归）。"""
        t = CHART_THEMES[DEFAULT_CHART_THEME]
        colors = analyzer._series_colors(t, 6)
        assert len(colors) == 6
        assert len(set(colors)) == 6

    def test_series_colors_first_three_match_legacy(self, analyzer):
        """前 3 系列颜色与旧版取色一致，保证存量图表视觉兼容。"""
        t = CHART_THEMES[DEFAULT_CHART_THEME]
        assert analyzer._series_colors(t, 3) == t["palette"][:3]

    def test_series_colors_derived_beyond_palette_unique(self, analyzer):
        """系列数超出色板长度：插值派生色仍然每系列唯一（hex 字符串）。"""
        t = CHART_THEMES[DEFAULT_CHART_THEME]
        n = len(t["palette"]) + 5
        colors = analyzer._series_colors(t, n)
        assert len(colors) == n
        assert len(set(colors)) == n
        assert all(isinstance(c, str) and c.startswith("#") for c in colors)

    @pytest.mark.parametrize("theme", list(CHART_THEMES.keys()))
    def test_series_colors_unique_across_themes(self, analyzer, theme):
        """4 套主题下 6 系列颜色均唯一。"""
        colors = analyzer._series_colors(CHART_THEMES[theme], 6)
        assert len(set(colors)) == 6

    def test_six_channel_grouped_bar_renders_unique_legend_colors(
            self, analyzer, tmp_path, monkeypatch):
        """端到端回归：6 渠道 group_by 分组柱状图，实际渲染图例 6 色互不相同。

        通过拦截 Figure.savefig 从渲染产物提取图例句柄颜色，
        避免"重调 _series_colors 断言自身"的恒真风险。
        """
        import matplotlib
        from matplotlib.colors import to_hex

        rendered = {}
        orig_savefig = matplotlib.figure.Figure.savefig

        def _capture_legend(self, *args, **kwargs):
            for ax in self.axes:
                leg = ax.get_legend()
                if leg is not None:
                    rendered["colors"] = [
                        to_hex(h.get_facecolor()) for h in leg.legend_handles
                    ]
            return orig_savefig(self, *args, **kwargs)

        monkeypatch.setattr(
            matplotlib.figure.Figure, "savefig", _capture_legend)

        analyzer.chart_output_dir = str(tmp_path / "charts")
        channels = ["公众号", "视频号", "抖音", "小红书", "B站", "快手"]
        rows = [
            {"month": f"2026-{m:02d}", "channel": ch, "revenue": m * 10 + i}
            for m in range(1, 7)
            for i, ch in enumerate(channels)
        ]
        analyzer.store_dataframe("channel_data", pd.DataFrame(rows))
        result = analyzer.to_chart(
            "channel_data", chart_type="grouped_bar",
            x_column="month", y_columns=["revenue"], group_by="channel",
        )
        assert os.path.exists(result["file_path"])
        assert len(result["data_columns"]) == 1 + len(channels)
        legend_colors = rendered["colors"]
        assert len(legend_colors) == len(channels)
        assert len(set(legend_colors)) == len(channels), \
            f"渲染图例存在重复色: {legend_colors}"


# ==================== _eval_expression 安全性 ====================


class TestEvalExpressionSecurity:

    @pytest.fixture
    def security_analyzer(self):
        da = DataAnalyzer()
        da.store_dataframe("sec", pd.DataFrame({"val": [1, 2, 3]}))
        return da

    def test_import_blocked(self, security_analyzer):
        with pytest.raises(NameError):
            security_analyzer._eval_expression(
                security_analyzer._resolve_source("sec"), '__import__("os").system("echo pwned")'
            )

    def test_open_blocked(self, security_analyzer):
        with pytest.raises(NameError):
            security_analyzer._eval_expression(
                security_analyzer._resolve_source("sec"), 'open("/etc/passwd").read()'
            )

    def test_exec_blocked(self, security_analyzer):
        with pytest.raises(NameError):
            security_analyzer._eval_expression(
                security_analyzer._resolve_source("sec"), 'exec("print(1)")'
            )

    def test_eval_blocked(self, security_analyzer):
        with pytest.raises(NameError):
            security_analyzer._eval_expression(
                security_analyzer._resolve_source("sec"), 'eval("1+1")'
            )

    def test_builtins_access_blocked(self, security_analyzer):
        with pytest.raises((KeyError, TypeError, NameError)):
            security_analyzer._eval_expression(
                security_analyzer._resolve_source("sec"), '__builtins__["open"]'
            )

    def test_safe_arithmetic(self, security_analyzer):
        result = security_analyzer._eval_expression(
            security_analyzer._resolve_source("sec"), "val * 2"
        )
        assert list(result) == [2, 4, 6]

    def test_safe_round(self, security_analyzer):
        result = security_analyzer._eval_expression(
            security_analyzer._resolve_source("sec"), "round(val / 3, 2)"
        )
        assert list(result) == [0.33, 0.67, 1.0]

    def test_safe_sqrt(self, security_analyzer):
        result = security_analyzer._eval_expression(
            security_analyzer._resolve_source("sec"), "sqrt(val)"
        )
        assert abs(result.iloc[0] - 1.0) < 0.01

    def test_safe_log(self, security_analyzer):
        result = security_analyzer._eval_expression(
            security_analyzer._resolve_source("sec"), "log(val)"
        )
        assert len(result) == 3


# ==================== _transform_if_expr ====================


class TestTransformIfExpr:

    def test_simple_if(self):
        da = DataAnalyzer()
        assert da._transform_if_expr("if(a, b, c)") == "np.where(a, b, c)"

    def test_nested_if(self):
        da = DataAnalyzer()
        result = da._transform_if_expr("if(a, if(b, c, d), e)")
        assert result == "np.where(a, np.where(b, c, d), e)"

    def test_no_if(self):
        da = DataAnalyzer()
        assert da._transform_if_expr("a + b") == "a + b"

    def test_endif_not_replaced(self):
        da = DataAnalyzer()
        result = da._transform_if_expr("endif(x)")
        assert result == "endif(x)"


# ==================== _to_native ====================


class TestToNative:

    def test_none(self):
        assert DataAnalyzer._to_native(None) is None

    def test_numpy_int(self):
        assert DataAnalyzer._to_native(np.int64(42)) == 42
        assert isinstance(DataAnalyzer._to_native(np.int64(42)), int)

    def test_numpy_float(self):
        assert DataAnalyzer._to_native(np.float64(3.14)) == pytest.approx(3.14)
        assert isinstance(DataAnalyzer._to_native(np.float64(3.14)), float)

    def test_numpy_nan(self):
        assert DataAnalyzer._to_native(np.float64("nan")) is None

    def test_numpy_bool(self):
        assert DataAnalyzer._to_native(np.bool_(True)) is True
        assert isinstance(DataAnalyzer._to_native(np.bool_(True)), bool)

    def test_numpy_datetime(self):
        result = DataAnalyzer._to_native(np.datetime64("2024-01-15"))
        assert isinstance(result, str)

    def test_pd_na(self):
        assert DataAnalyzer._to_native(pd.NA) is None

    def test_regular_string(self):
        assert DataAnalyzer._to_native("hello") == "hello"


# ==================== describe ====================


class TestDescribe:
    @pytest.fixture
    def list_col_analyzer(self, analyzer):
        """含 list/dict 不可哈希单元格的数据表"""
        analyzer._tables["t1"] = analyzer._write_state(pd.DataFrame({
            "tags": [[1, 2], [3], [1, 2], None],
            "info": [{"a": 1}, {"b": 2}, {"a": 1}, {"b": 2}],
            "name": ["x", "y", "x", "z"],
            "num": [1.0, 2.5, 3.5, 4.0],
        }), "table_t1")
        return analyzer

    def test_describe_unhashable_list_cells(self, list_col_analyzer):
        """list/dict 单元格不导致 describe 失败（unhashable type 回归）

        状态文件介导（§5.1）对嵌套单元格有类型归一化（parquet 读回为
        numpy array / CSV 序列化为字符串），唯一值计数语义不变，
        展示形态按字符串归一比较。"""
        result = list_col_analyzer.describe(source="t1")
        stats = {c["column"]: c for c in result["columns_summary"]}
        assert stats["tags"]["unique_count"] == 2
        normalize = lambda v: str(v).replace(",", "").replace(" ", "")
        assert sorted(normalize(v) for v in stats["tags"]["unique_values"]) == sorted(
            normalize(v) for v in ([1, 2], [3]))
        assert stats["info"]["unique_count"] == 2
        assert stats["name"]["unique_count"] == 3

    def test_describe_unhashable_top_values_branch(self, list_col_analyzer):
        """不可哈希列在超过 max_unique 时降级为序列化代理键计数"""
        result = list_col_analyzer.describe(source="t1", max_unique=1)
        stats = {c["column"]: c for c in result["columns_summary"]}
        # 介导读回的形态可能是 array/字符串，按 str 归一比较计数
        top = stats["tags"]["top_values"]
        assert len(top) == 1 and top[0]["count"] == 2

    def test_describe_normal_columns_unchanged(self, list_col_analyzer):
        """普通列与数值列统计不受降级逻辑影响"""
        result = list_col_analyzer.describe(source="t1")
        stats = {c["column"]: c for c in result["columns_summary"]}
        assert stats["num"]["numeric_summary"]["mean"] == 2.75
        assert stats["num"]["unique_values"] == [1.0, 2.5, 3.5, 4.0]

    def test_describe_missing_source(self, analyzer):
        with pytest.raises(ValueError, match="数据源不存在"):
            analyzer.describe(source="not_exist")


# ==================== Phase 2（数据分析大表）：事件循环隔离 / 加载失败分类 / 清理 ====================


class TestLoadTableOffEventLoop:
    """§5.2：load_table 的文件读取、清洗与状态落盘都必须在工作线程执行，
    事件循环线程只做编排（Runner 1 核 + 看门狗 15 秒，同步清洗曾致中断事故）。"""

    @pytest.mark.asyncio
    async def test_load_table_database_clean_and_write_off_loop(self, analyzer, monkeypatch):
        """数据库来源：clean_dataframe 与 _write_state 所在线程 ≠ 事件循环线程"""
        import threading

        df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
        monkeypatch.setattr(
            "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
            lambda self, config, table_name, **kwargs: TableLoadResult(frame=df),
        )
        idents = {}

        def fake_clean(frame):
            idents["clean"] = threading.get_ident()
            return frame, {}

        def fake_write_state(self, frame, stem):
            idents["write"] = threading.get_ident()
            return f"/tmp/fake_state_{stem}"

        monkeypatch.setattr("src.services.data_analysis.value_cleaner.clean_dataframe", fake_clean)
        monkeypatch.setattr(DataAnalyzer, "_write_state", fake_write_state)
        monkeypatch.setattr("src.services.data_analysis.database_source.decrypt_password",
                            lambda value: "pw")

        connector_row = {
            "name": "销售库", "db_type": "postgresql", "host": "h", "port": 5432,
            "database_name": "db", "username": "u", "password_encrypted": "x",
        }

        class _Cur:
            def execute(self, sql, params=None):
                pass

            def fetchone(self):
                return dict(connector_row)

        class _Conn:
            def cursor(self, *a, **k):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        main_ident = threading.get_ident()
        with patch("src.db.database.get_db_connection", return_value=_Conn()):
            await analyzer.load_table({
                "table_id": "db1",
                "source": {"type": "database", "connector_id": "c1",
                           "db_table_name": "orders", "owner_tenant_id": "t1"},
            })
        assert idents["clean"] != main_ident
        assert idents["write"] != main_ident

    @pytest.mark.asyncio
    async def test_load_table_file_clean_and_write_off_loop(self, analyzer, tmp_path, monkeypatch):
        """文件来源：clean_dataframe 与 _write_state 所在线程 ≠ 事件循环线程"""
        import threading

        csv_path = str(tmp_path / "inv.csv")
        pd.DataFrame({"sku": ["A", "B"], "qty": [1, 2]}).to_csv(csv_path, index=False)
        idents = {}

        def fake_clean(frame):
            idents["clean"] = threading.get_ident()
            return frame, {}

        def fake_write_state(self, frame, stem):
            idents["write"] = threading.get_ident()
            return f"/tmp/fake_state_{stem}"

        monkeypatch.setattr("src.services.data_analysis.value_cleaner.clean_dataframe", fake_clean)
        monkeypatch.setattr(DataAnalyzer, "_write_state", fake_write_state)

        main_ident = threading.get_ident()
        await analyzer.load_table({
            "table_id": "f1",
            "source": {"type": "excel", "file_path": csv_path},
        })
        assert idents["clean"] != main_ident
        assert idents["write"] != main_ident


class TestDatabaseLoadFailureClassification:
    """§5.5：数据库表加载失败按连接类/非连接类抛 DatabaseTableLoadError，
    不再折叠成 (None, False) 静默失败；文案固定、不带主机/账号/原始异常。"""

    def _connector_row(self):
        return {
            "name": "销售库", "db_type": "postgresql", "host": "h", "port": 5432,
            "database_name": "db", "username": "u", "password_encrypted": "x",
        }

    def _fake_conn(self):
        row = self._connector_row()

        class _Cur:
            def execute(self, sql, params=None):
                assert "name" in sql  # 连接器显示名称进入查询（多数据源文案用）

            def fetchone(self):
                return dict(row)

        class _Conn:
            def cursor(self, *a, **k):
                return _Cur()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _Conn()

    def _patch_connector(self, monkeypatch, raiser):
        monkeypatch.setattr(
            "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
            lambda self, config, table_name, **kwargs: raiser(),
        )

    @pytest.mark.asyncio
    async def test_connection_error_raises_connection_class(self, analyzer, monkeypatch):
        """OperationalError（建连失败）→ 连接类；单数据源文案不带名称，多数据源带名称"""
        from sqlalchemy.exc import OperationalError

        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError

        self._patch_connector(
            monkeypatch,
            lambda: (_ for _ in ()).throw(OperationalError("conn", {}, "connection refused")),
        )

        with patch("src.db.database.get_db_connection", return_value=self._fake_conn()), \
                patch("src.services.data_analysis.database_source.decrypt_password",
                      return_value="pw"):
            with pytest.raises(DatabaseTableLoadError) as exc_info:
                await analyzer.load_table({
                    "table_id": "db1", "table_name": "订单表",
                    "source": {"type": "database", "connector_id": "c1",
                               "db_table_name": "orders", "owner_tenant_id": "t1"},
                })
        exc = exc_info.value
        assert exc.connection_failure is True
        assert exc.source_name == "销售库"
        # 单数据源：固定文案不带名称；不暴露主机/账号/原始异常
        assert exc.user_message(1) == "数据库无法连接，暂时无法分析"
        assert exc.user_message(2) == "数据库无法连接（数据源：销售库），暂时无法分析"
        assert "connection refused" not in exc.user_message(2)

    @pytest.mark.asyncio
    async def test_programming_error_raises_table_class(self, analyzer, monkeypatch):
        """ProgrammingError（表被删除/权限不足）→ 非连接类，文案固定为表无法读取"""
        from sqlalchemy.exc import ProgrammingError

        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError

        self._patch_connector(
            monkeypatch,
            lambda: (_ for _ in ()).throw(
                ProgrammingError("stmt", {}, 'relation "orders" does not exist')),
        )

        with patch("src.db.database.get_db_connection", return_value=self._fake_conn()), \
                patch("src.services.data_analysis.database_source.decrypt_password",
                      return_value="pw"):
            with pytest.raises(DatabaseTableLoadError) as exc_info:
                await analyzer.load_table({
                    "table_id": "db1", "table_name": "订单表",
                    "source": {"type": "database", "connector_id": "c1",
                               "db_table_name": "orders", "owner_tenant_id": "t1"},
                })
        exc = exc_info.value
        assert exc.connection_failure is False
        assert exc.table_name == "订单表"
        assert exc.user_message(1) == "数据表「订单表」无法读取，暂时无法分析"
        assert "does not exist" not in exc.user_message(1)

    @pytest.mark.asyncio
    async def test_missing_connector_id_raises_table_class(self, analyzer):
        """database source 缺 connector_id：不再静默 (None, False)，按非连接类失败"""
        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError

        with pytest.raises(DatabaseTableLoadError) as exc_info:
            await analyzer.load_table({
                "table_id": "db_bad", "table_name": "坏表",
                "source": {"type": "database"},
            })
        assert exc_info.value.connection_failure is False
        assert exc_info.value.user_message(1) == "数据表「坏表」无法读取，暂时无法分析"

    def test_database_source_count_dedupes_connectors(self):
        """失败文案的名称触发条件：按 connector_id 去重统计涉及的数据源数"""
        from src.tools.data_analysis.data_analyzer import database_source_count
        metas = [
            {"source": {"type": "database", "connector_id": "c1"}},
            {"source": {"type": "database", "connector_id": "c1"}},
            {"source": {"type": "database", "connector_id": "c2"}},
            {"source": {"type": "excel", "file_path": "a.xlsx"}},
            {"table_id": "no_source"},
        ]
        assert database_source_count(metas) == 2


class TestStateDirCleanup:
    """§5.10：状态目录在分析结束后删除；租户 temp 顺带清理 1 天残留目录
    与 7 天过期产物 CSV。"""

    def test_cleanup_state_dir_removes_directory(self, analyzer):
        analyzer._write_state(pd.DataFrame({"a": [1]}), "table_x")
        assert os.path.exists(analyzer.state_dir)
        analyzer.cleanup_state_dir()
        assert not os.path.exists(analyzer.state_dir)

    def test_cleanup_state_dir_workspace_mode_keeps_workspace(self, tmp_path):
        """skill_workdir 模式：只删 analysis_vars 子目录，workspace 其余内容不动"""
        workspace = tmp_path / "ws"
        workspace.mkdir()
        (workspace / "keep.txt").write_text("data", encoding="utf-8")
        analyzer = DataAnalyzer(session_id="s", workspace_dir=str(workspace))
        analyzer._write_state(pd.DataFrame({"a": [1]}), "table_x")
        analyzer.cleanup_state_dir()
        assert not os.path.exists(analyzer.state_dir)
        assert (workspace / "keep.txt").exists()

    def test_cleanup_state_dir_missing_is_ok(self, analyzer):
        analyzer.cleanup_state_dir()
        analyzer.cleanup_state_dir()  # 重复清理不抛错（并发清理容忍）

    def test_cleanup_tenant_temp_removes_stale_only(self, tmp_path):
        import time as _time

        # 顺带清理只在有租户上下文时执行
        analyzer = DataAnalyzer(session_id="s", tenant_id="t1")
        temp_dir = analyzer.data_output_dir
        os.makedirs(temp_dir, exist_ok=True)
        old_dir = os.path.join(temp_dir, "analysis_vars_deadbeef")
        new_dir = os.path.join(temp_dir, "analysis_vars_fresh")
        os.makedirs(old_dir)
        os.makedirs(new_dir)
        old_csv = os.path.join(temp_dir, "analysis_output_a.csv")
        new_csv = os.path.join(temp_dir, "analysis_output_b.csv")
        open(old_csv, "w").close()
        open(new_csv, "w").close()
        keep_txt = os.path.join(temp_dir, "analysis_registry_sess.json")
        open(keep_txt, "w").close()
        stale = _time.time() - 2 * 24 * 3600
        ancient = _time.time() - 8 * 24 * 3600
        os.utime(old_dir, (stale, stale))
        os.utime(old_csv, (ancient, ancient))

        analyzer.cleanup_tenant_temp()

        assert not os.path.exists(old_dir)   # >1 天的 analysis_vars_* 删除
        assert os.path.exists(new_dir)       # 新目录保留
        assert not os.path.exists(old_csv)   # >7 天的产物 CSV 删除
        assert os.path.exists(new_csv)       # 新产物保留
        assert os.path.exists(keep_txt)      # 非目标文件不动

    def test_cleanup_tenant_temp_without_tenant_skips(self):
        analyzer = DataAnalyzer(session_id="s")  # tenant_id 为空
        temp_dir = analyzer.data_output_dir
        os.makedirs(temp_dir, exist_ok=True)
        stale_dir = os.path.join(temp_dir, "analysis_vars_old")
        os.makedirs(stale_dir)
        analyzer.cleanup_tenant_temp()
        assert os.path.exists(stale_dir)  # 无租户上下文不清理

    def test_cleanup_tenant_temp_swallows_list_errors(self, analyzer, monkeypatch):
        def boom(path):
            raise RuntimeError("fs broken")

        monkeypatch.setattr(os, "listdir", boom)
        analyzer.cleanup_tenant_temp()  # 清理异常不影响分析（只写日志）
