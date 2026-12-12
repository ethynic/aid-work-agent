"""DataAnalyzer 大表支持单测（设计 §5.4 按列读取 / §5.6 大表操作门禁 / 退回说明 / 配置）。

覆盖：各操作列集合推导、query 输出列校验顺序与文案、列子集读取 dtype 与整表一致
（parquet 与 CSV）、大表操作识别、data_scope.reason 与三种说明文案、配置默认值与参数覆盖。
"""

import pytest
import pandas as pd
import numpy as np
from contextlib import nullcontext

from src.tools.data_analysis.data_analyzer import DataAnalyzer
from src.services.data_analysis.db_connector import (
    BigTableQueueTimeout,
    TableLoadResult,
    big_table_slot,
)

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


WIDE_FRAME = pd.DataFrame({
    "id": np.arange(6, dtype="int64"),
    "region": ["华东", "华北", "华东", "华南", "华北", "华东"],
    "sales": [100.0, 200.5, np.nan, 150.0, 180.0, np.nan],
    "qty": np.array([3, 1, 4, 2, 6, 5], dtype="int64"),
    "flag": [True, False, True, False, True, False],
    "day": pd.to_datetime([
        "2024-01-01", "2024-01-02", "2024-01-03",
        "2024-01-04", "2024-01-05", "2024-01-06",
    ]),
})


def _register(analyzer, table_id="w", frame=None):
    frame = WIDE_FRAME if frame is None else frame
    analyzer._tables[table_id] = analyzer._write_state(frame, f"table_{table_id}")
    analyzer._table_rows[table_id] = len(frame)
    analyzer._table_meta[table_id] = {"table_name": "wide", "relations": []}
    return analyzer


@pytest.fixture
def wide_analyzer():
    analyzer = DataAnalyzer(session_id="lt-parquet")
    return _register(analyzer)


@pytest.fixture
def csv_analyzer(tmp_path, monkeypatch):
    """CSV 降级状态介导的同构 analyzer。"""
    monkeypatch.setattr(DataAnalyzer, "_state_engine", staticmethod(lambda: "csv"))
    analyzer = DataAnalyzer(session_id="lt-csv")
    return _register(analyzer)


# ==================== _source_columns / 列子集读取（§5.4 C.1） ====================


class TestSourceColumns:
    def test_all_columns_in_file_order(self, wide_analyzer):
        assert wide_analyzer._source_columns("w") == list(WIDE_FRAME.columns)

    def test_variable_ref_supported(self, wide_analyzer):
        wide_analyzer.store_dataframe("v", WIDE_FRAME)
        assert wide_analyzer._source_columns("v") == list(WIDE_FRAME.columns)

    def test_unknown_ref_returns_none(self, wide_analyzer):
        assert wide_analyzer._source_columns("missing") is None

    def test_csv_header_only(self, csv_analyzer):
        assert csv_analyzer._source_columns("w") == list(WIDE_FRAME.columns)


class TestProjectedRead:
    @pytest.mark.parametrize("columns", [
        ["region", "day"],
        ["day", "region"],           # 请求顺序不同：读取按状态文件原顺序
        ["sales"],
        ["id", "region", "sales", "qty", "flag", "day"],
    ])
    def test_parquet_subset_dtypes_match_full_read(self, wide_analyzer, columns):
        full = wide_analyzer._resolve_source("w")
        sub = wide_analyzer._resolve_source("w", columns=columns)
        assert list(sub.columns) == [c for c in WIDE_FRAME.columns if c in columns]
        for col in sub.columns:
            assert sub[col].dtype == full[col].dtype, col
        pd.testing.assert_frame_equal(
            sub.reset_index(drop=True),
            full[[c for c in WIDE_FRAME.columns if c in columns]].reset_index(drop=True),
        )

    @pytest.mark.parametrize("columns", [["region", "day"], ["sales"], ["qty", "flag"]])
    def test_csv_subset_dtypes_match_full_read(self, csv_analyzer, columns):
        full = csv_analyzer._resolve_source("w")
        sub = csv_analyzer._resolve_source("w", columns=columns)
        assert list(sub.columns) == [c for c in WIDE_FRAME.columns if c in columns]
        for col in sub.columns:
            assert sub[col].dtype == full[col].dtype, col
        pd.testing.assert_frame_equal(
            sub.reset_index(drop=True),
            full[list(sub.columns)].reset_index(drop=True),
        )

    def test_missing_columns_dropped_from_read(self, wide_analyzer):
        sub = wide_analyzer._resolve_source("w", columns=["region", "ghost"])
        assert list(sub.columns) == ["region"]

    def test_none_reads_all(self, wide_analyzer):
        assert list(wide_analyzer._resolve_source("w").columns) == list(WIDE_FRAME.columns)


# ==================== 各操作列集合推导（§5.4 C.2/C.3） ====================


class TestQueryProjection:
    def test_result_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.query(
            "w", columns=["region", "sales"],
            filters=[{"column": "sales", "op": "gt", "value": 150}],
            sort_by="sales", sort_order="asc", limit=5,
        )
        full = wide_analyzer._resolve_source("w")
        expected = full[full["sales"] > 150][["region", "sales"]] \
            .sort_values("sales", ascending=True).head(5).reset_index(drop=True)
        pd.testing.assert_frame_equal(result, expected)

    def test_filter_column_not_in_output(self, wide_analyzer):
        """过滤列不进输出列，但参与过滤（排序列不在输出列时按现状报错）。"""
        result = wide_analyzer.query(
            "w", columns=["region"],
            filters=[{"column": "qty", "op": "gte", "value": 3}],
            sort_by="region", sort_order="asc",
        )
        assert list(result.columns) == ["region"]
        assert len(result) == (wide_analyzer._resolve_source("w")["qty"] >= 3).sum()

    def test_sort_column_outside_output_columns_raises(self, wide_analyzer):
        """排序列必须在输出列内（保持现状）。"""
        with pytest.raises(ValueError, match="排序列不存在"):
            wide_analyzer.query("w", columns=["region"], sort_by="sales")

    def test_filter_error_precedes_output_column_check(self, wide_analyzer):
        """报错顺序与旧版一致：过滤错误（列不存在/操作符不支持）先于
        「指定的列均不存在」。"""
        with pytest.raises(ValueError, match="列不存在: bad"):
            wide_analyzer.query(
                "w", columns=["nope"],
                filters=[{"column": "bad", "op": "eq", "value": 1}],
            )
        with pytest.raises(ValueError, match="不支持的操作符"):
            wide_analyzer.query(
                "w", columns=["nope"],
                filters=[{"column": "sales", "op": "invalid", "value": 1}],
            )

    def test_partial_invalid_output_columns_silently_dropped(self, wide_analyzer):
        result = wide_analyzer.query("w", columns=["region", "ghost"])
        assert list(result.columns) == ["region"]

    def test_invalid_filter_column_raises(self, wide_analyzer):
        with pytest.raises(ValueError, match="列不存在"):
            wide_analyzer.query("w", filters=[{"column": "ghost", "op": "eq", "value": 1}])

    def test_no_output_columns_reads_all(self, wide_analyzer):
        result = wide_analyzer.query("w")
        assert list(result.columns) == list(WIDE_FRAME.columns)


class TestAggregateProjection:
    def test_result_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.aggregate(
            "w", group_by=["region"],
            aggregations=[{"column": "sales", "function": "sum", "alias": "total"}],
            sort_by="total", sort_order="asc",
        )
        full = wide_analyzer._resolve_source("w")
        expected = full.groupby("region", dropna=False).agg({"sales": "sum"}) \
            .rename(columns={"sales": "total"}).reset_index() \
            .sort_values("total", ascending=True).reset_index(drop=True)
        pd.testing.assert_frame_equal(result, expected)

    def test_missing_group_column_lists_all_source_columns(self, wide_analyzer):
        """错误文案的「可用列」是数据源全部列，不是投影后的列。"""
        with pytest.raises(ValueError) as exc_info:
            wide_analyzer.aggregate(
                "w", group_by=["ghost"],
                aggregations=[{"column": "sales", "function": "sum"}],
            )
        message = str(exc_info.value)
        for col in WIDE_FRAME.columns:
            assert col in message

    def test_missing_aggregation_column_lists_all_source_columns(self, wide_analyzer):
        with pytest.raises(ValueError) as exc_info:
            wide_analyzer.aggregate(
                "w", group_by=["region"],
                aggregations=[{"column": "ghost", "function": "sum"}],
            )
        for col in WIDE_FRAME.columns:
            assert col in str(exc_info.value)

    def test_sort_by_alias_not_in_source_still_sorts(self, wide_analyzer):
        result = wide_analyzer.aggregate(
            "w", group_by=["region"],
            aggregations=[{"column": "qty", "function": "sum", "alias": "qty_sum"}],
            sort_by="qty_sum",
        )
        values = list(result["qty_sum"])
        assert values == sorted(values, reverse=True)


class TestOtherMethodProjection:
    def test_trend_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.trend("w", date_column="day", value_column="sales", freq="D")
        full = wide_analyzer._resolve_source("w")
        df = full.copy()
        df["day"] = pd.to_datetime(df["day"], errors="coerce")
        df = df.dropna(subset=["day"])
        df["period"] = df["day"].dt.to_period("D")
        expected = df.groupby("period", dropna=False).agg({"sales": "sum"}).reset_index()
        expected["period"] = expected["period"].astype(str)
        expected["环比变化率"] = expected["sales"].pct_change()
        expected = expected.reset_index(drop=True)
        pd.testing.assert_frame_equal(result.reset_index(drop=True), expected)

    def test_pivot_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.pivot("w", index="region", columns="flag", values="sales")
        full = wide_analyzer._resolve_source("w")
        expected = pd.pivot_table(full, index="region", columns="flag", values="sales", aggfunc="sum").reset_index()
        expected.columns = [str(c) for c in expected.columns]
        pd.testing.assert_frame_equal(result.reset_index(drop=True), expected)

    def test_compare_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.compare("w", compare_column="region", value_column="qty", top_n=5)
        full = wide_analyzer._resolve_source("w")
        expected = full.groupby("region", dropna=False).agg({"qty": "sum"}).reset_index() \
            .sort_values(by="qty", ascending=False).head(5)
        assert list(result["region"]) == list(expected["region"])
        assert list(result["qty"]) == list(expected["qty"])

    def test_compare_missing_baseline_column_silently_skipped(self, wide_analyzer):
        result = wide_analyzer.compare(
            "w", compare_column="region", value_column="qty", baseline_column="ghost")
        assert "比率" not in result.columns

    def test_extract_hierarchy_matches_full_read(self, wide_analyzer):
        frame = pd.DataFrame({
            "path": ["公司/事业部/中心", "公司/事业部/中心2", "公司/事业部2/中心3"],
            "amount": [10.0, 20.0, 30.0],
        })
        analyzer = _register(DataAnalyzer(session_id="lt-hier"), "h", frame)
        result = analyzer.extract_hierarchy("h", path_column="path", target_level=2,
                                            value_column="amount", sort_by=None)
        expected = analyzer._resolve_source("h")
        # 结果与全量读取路径一致：两个二级节点，聚合值正确
        assert list(result["完整路径"]) == ["公司/事业部", "公司/事业部2"]
        assert list(result["amount(sum)"]) == [30.0, 30.0]
        assert len(expected) == 3

    def test_extract_hierarchy_missing_value_column_maps_only(self, wide_analyzer):
        result = wide_analyzer.extract_hierarchy(
            "w", path_column="region", target_level=1, value_column="ghost")
        assert "完整路径" in result.columns

    def test_to_table_projection_matches_full_read(self, wide_analyzer):
        result = wide_analyzer.to_table("w", columns=["region", "qty"], max_rows=4)
        assert result["columns"] == ["region", "qty"]
        assert result["total_count"] == 6
        full = wide_analyzer._resolve_source("w")
        assert result["rows"][0][0] == full["region"].iloc[0]

    def test_to_table_invalid_columns_silently_dropped(self, wide_analyzer):
        result = wide_analyzer.to_table("w", columns=["region", "ghost"])
        assert result["columns"] == ["region"]

    def test_to_table_all_invalid_columns_returns_full(self, wide_analyzer):
        """指定的列全部不存在：读全部列（旧语义 valid_cols 为空不选列，R1）。"""
        result = wide_analyzer.to_table("w", columns=["ghost1", "ghost2"])
        assert result["columns"] == list(WIDE_FRAME.columns)
        assert result["row_count"] == 6
        assert result["total_count"] == 6
        assert len(result["rows"]) == 6
        assert len(result["rows"][0]) == len(WIDE_FRAME.columns)

    def test_describe_still_reads_all_columns(self, wide_analyzer):
        result = wide_analyzer.describe("w")
        assert result["column_count"] == len(WIDE_FRAME.columns)


# ==================== 大表操作识别与门禁（§5.6 B.4） ====================


def _register_big_vars(analyzer):
    """登记大变量（>1 万行）与小变量（恰 1 万行，不算大表）。"""
    analyzer.store_dataframe("big", pd.DataFrame({"a": range(10_001)}))
    analyzer.store_dataframe("small", pd.DataFrame({"a": range(10_000)}))


class TestBigTableOperationGuard:
    def _big_var(self, analyzer):
        _register_big_vars(analyzer)

    def test_store_and_store_dataframe_record_rows(self, wide_analyzer):
        self._big_var(wide_analyzer)
        assert wide_analyzer.source_rows("big") == 10_001
        assert wide_analyzer.source_rows("small") == 10_000
        assert wide_analyzer.source_rows("w") == 6
        assert wide_analyzer.source_rows("unknown") == 0

    def test_guard_skips_small_sources(self, wide_analyzer, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        calls = []
        monkeypatch.setattr(da_mod, "big_table_slot", lambda timeout=None: calls.append(timeout) or nullcontext())
        self._big_var(wide_analyzer)
        with wide_analyzer.big_table_guard(["small", "w"]):
            pass
        assert calls == []

    def test_guard_locks_big_sources(self, wide_analyzer, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        calls = []
        real_slot = da_mod.big_table_slot

        def spy(timeout=None):
            calls.append(timeout)
            return real_slot(timeout=timeout)

        monkeypatch.setattr(da_mod, "big_table_slot", spy)
        self._big_var(wide_analyzer)
        with wide_analyzer.big_table_guard(["small", "big"]):
            pass
        assert calls == [300]

    def test_guard_timeout_raises_model_message(self, wide_analyzer):
        self._big_var(wide_analyzer)
        with big_table_slot(timeout=5):
            with pytest.raises(BigTableQueueTimeout) as exc_info:
                with wide_analyzer.big_table_guard(["big"], timeout=0.05):
                    pass
        assert str(exc_info.value) == "大表操作排队超时，请稍后重试"


class TestDispatchGuard:
    """_dispatch_tool 的大表操作包装：等锁在工作线程，错误文案进工具结果。"""

    @staticmethod
    def _agent_with(analyzer, mock_llm):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        return AnalysisAgent(mock_llm, analyzer, "t_lt_guard", tables_metadata=[])

    @pytest.fixture
    def mock_llm(self):
        from unittest.mock import MagicMock
        gateway = MagicMock()
        gateway.get_model_name = MagicMock(return_value="test-model")
        gateway.get_provider_name = MagicMock(return_value="test-provider")
        return gateway

    @pytest.mark.asyncio
    async def test_small_operation_does_not_lock(self, wide_analyzer, mock_llm, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        calls = []
        monkeypatch.setattr(da_mod, "big_table_slot", lambda timeout=None: calls.append(timeout) or nullcontext())
        agent = self._agent_with(wide_analyzer, mock_llm)
        result = await agent._dispatch_tool(
            "aggregate", {"source": "w", "group_by": ["region"],
                          "aggregations": [{"column": "qty", "function": "sum"}]}, 1)
        assert result["success"] is True
        assert calls == []

    @pytest.mark.asyncio
    async def test_big_operation_queue_timeout_becomes_tool_error(self, wide_analyzer, mock_llm, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        real_slot = da_mod.big_table_slot
        monkeypatch.setattr(da_mod, "big_table_slot", lambda timeout=None: real_slot(timeout=0.05))
        _register_big_vars(wide_analyzer)
        agent = self._agent_with(wide_analyzer, mock_llm)
        with big_table_slot(timeout=5):  # 他人占住大表锁
            result = await agent._dispatch_tool(
                "aggregate", {"source": "big", "group_by": ["a"],
                              "aggregations": [{"column": "a", "function": "sum"}]}, 1)
        assert result["success"] is False
        assert result["error"] == "大表操作排队超时，请稍后重试"

    @pytest.mark.asyncio
    async def test_describe_big_source_goes_through_guard(self, wide_analyzer, mock_llm, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        calls = []
        real_slot = da_mod.big_table_slot

        def spy(timeout=None):
            calls.append(timeout)
            return real_slot(timeout=timeout)

        monkeypatch.setattr(da_mod, "big_table_slot", spy)
        _register_big_vars(wide_analyzer)
        agent = self._agent_with(wide_analyzer, mock_llm)
        result = await agent._dispatch_tool("describe", {"source": "big"}, 1)
        assert result["success"] is True
        assert calls == [300]

    def test_load_related_guard_refs_use_table_id(self, wide_analyzer, mock_llm):
        """load_related 按主表 table_id 判定：该方法不在 ALLOWED_METHODS 白名单，
        模型调用不到，关联表不计入（R5）。"""
        wide_analyzer._table_meta["bt"] = {"table_name": "bigtable", "relations": [
            {"name": "r1", "to_table": "related", "from_column": "id", "to_column": "id"}]}
        agent = self._agent_with(wide_analyzer, mock_llm)
        assert agent._big_table_guard_refs(
            "load_related", {"table_id": "bt", "relation_name": "r1"}) == ["bt"]
        assert agent._big_table_guard_refs("load_related", {"table_id": "bt"}) == ["bt"]
        assert agent._big_table_guard_refs("load_related", {}) == []


# ==================== 退回取样的说明（§5.11 E） ====================


class TestDataScopeReason:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("reason", ["over_limit", "timeout", "insufficient_memory"])
    async def test_load_table_writes_data_scope_reason(self, reason, tmp_path):
        from src.tools.data_analysis.data_analyzer import _DatabaseLoadOutcome
        analyzer = DataAnalyzer(session_id="lt-reason")

        async def fake_load_database(source, state_stem):
            return _DatabaseLoadOutcome(result=TableLoadResult(
                frame=pd.DataFrame({"a": [1]}), truncated=True,
                fallback_reason=reason, elapsed_seconds=1.0, path="pk",
            ))

        analyzer._load_database = fake_load_database
        await analyzer.load_table({
            "table_id": "t1", "table_name": "订单表",
            "source": {"type": "database", "connector_id": "c", "owner_tenant_id": "t"},
        })
        scope = analyzer._table_meta["t1"]["data_scope"]
        assert scope["truncated"] is True
        assert scope["reason"] == reason

    def test_describe_data_scopes_by_reason(self):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        base = {"table_id": "t", "table_name": "订单", "loaded_rows": 10000, "truncated": True}
        assert AnalysisAgent._describe_data_scopes([base]).startswith("数据库读取达到行数上限")
        assert AnalysisAgent._describe_data_scopes([{**base, "reason": "over_limit"}]) \
            .startswith("数据库读取达到行数上限")
        assert AnalysisAgent._describe_data_scopes([{**base, "reason": "timeout"}]) \
            .startswith("数据库读取超时")
        assert AnalysisAgent._describe_data_scopes([{**base, "reason": "insufficient_memory"}]) \
            .startswith("执行环境可用内存不足")

    def test_reason_replaces_only_opening_sentence(self):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        scope = {"table_id": "t", "table_name": "订单", "loaded_rows": 10000,
                 "truncated": True, "reason": "timeout"}
        text = AnalysisAgent._describe_data_scopes([scope])
        assert text.endswith("的结果仅覆盖已读取的部分数据，无法据此得到全表统计。")
        assert "「订单」读取的 10,000 行" in text


# ==================== 配置（§5.11 D） ====================


class TestDataAnalysisConfig:
    def test_default_cell_limit(self):
        from src.config.settings import DataAnalysisConfig
        assert DataAnalysisConfig().large_table_cell_limit == 20_000_000

    def test_yaml_section_loaded(self):
        from src.config.settings import settings
        assert settings.data_analysis.large_table_cell_limit == 20_000_000

    def test_load_database_injects_connector_id_only(self, tmp_path):
        """_load_database 只为连接器锁补 connector_id；取数上限由连接器内部
        在调用时读 settings（R7：调用点不传）。"""
        from unittest.mock import patch
        from src.services.data_analysis import db_connector as dc

        captured = {}

        def fake_load_table(self, config, table_name, **kwargs):
            captured["config"] = config
            captured["kwargs"] = kwargs
            return TableLoadResult(frame=pd.DataFrame({"a": [1]}))

        analyzer = DataAnalyzer(session_id="lt-cfg")
        with patch("src.tools.data_analysis.data_analyzer.get_connector_config",
                   lambda connector_id, tenant_id: {
                       "name": "测试连接器", "db_type": "postgresql", "host": "127.0.0.1",
                       "port": 5432, "database_name": "db", "username": "u", "password": "",
                   }), \
             patch.object(dc.DatabaseConnector, "load_table", fake_load_table):
            import asyncio
            asyncio.run(analyzer._load_database({
                "type": "database", "connector_id": "c1",
                "owner_tenant_id": "t", "db_table_name": "orders",
            }, "orders"))
        assert captured["config"]["connector_id"] == "c1"
        assert "cell_limit" not in captured["kwargs"]
        assert "password" in captured["config"]  # 连接配置原样保留（读取用）
