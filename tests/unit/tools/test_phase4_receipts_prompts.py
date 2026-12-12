"""模型侧回执与提示词单测（设计 §5.9，Phase 4）。

覆盖：三处加载确认的 data_time / data_from_cache / data_note / large_table_note、
大表与小表的 describe sample_hint、提示词 limit 规则限定与新增两条执行原则、
_store 中间结果 2000 万值阈值（阈值内写 CSV 并登记，超阈值不写不登记）。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest

from src.tools.data_analysis.analysis_agent import AnalysisAgent
from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT
from src.tools.data_analysis.data_analyzer import format_data_time
from src.tools.data_analysis.smart_analysis_tool import _load_one_table

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


def _agent(analyzer, tables_metadata=None):
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    return AnalysisAgent(gateway, analyzer, "p4-receipt-agent",
                         tables_metadata=tables_metadata or [],
                         tenant_id=getattr(analyzer, "tenant_id", "") or None)


def _make_analyzer(tenant="t1"):
    from src.tools.data_analysis.data_analyzer import DataAnalyzer
    return DataAnalyzer(session_id="p4-receipt", tenant_id=tenant)


FIXED_EPOCH = 1765400000.0


def _register_db_table(analyzer, table_id, rows, *, truncated=False, cache=False):
    """按 load_table 落盘口径登记一张库表（含 data_time / data_from_cache 元信息）。"""
    frame = pd.DataFrame({"k": range(rows), "v": [float(i) for i in range(rows)]})
    analyzer._tables[table_id] = analyzer._write_state(frame, f"table_{table_id}")
    analyzer._table_rows[table_id] = rows
    meta = {"table_name": "订单", "data_time": FIXED_EPOCH,
            "data_from_cache": cache}
    if truncated:
        meta["data_scope"] = {"table_id": table_id, "table_name": "订单",
                              "loaded_rows": rows, "truncated": True, "reason": "over_limit"}
    analyzer._table_meta[table_id] = meta
    return analyzer


EXPECTED_DATA_TIME = datetime.fromtimestamp(FIXED_EPOCH).strftime("%Y-%m-%d %H:%M:%S")


# ==================== C.1 三处加载确认 ====================


class TestLoadReceipts:
    def test_receipt_cache_hit_large_table(self):
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc1", 12_000, cache=True)
        agent = _agent(analyzer)
        result = {"success": True, "row_count": 12_000}
        agent._apply_load_receipt(result, "doc1")
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert result["data_from_cache"] is True
        assert result["data_note"] == (
            f"数据取自缓存快照，取数时间 {EXPECTED_DATA_TIME}，回答中请注明数据截至该时间")
        assert result["large_table_note"] == (
            "该表共 12000 行。不要用 query 取整表明细；"
            "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成，"
            "不要先 query 过滤再聚合；query 的 limit 是明细行数上限，"
            "aggregate 的 limit 是返回的分组数上限；"
            "merge 关联时用 left_columns/right_columns 只带需要的列")

    def test_receipt_fresh_large_table_no_data_note(self):
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc1", 12_000, cache=False)
        result = {"success": True, "row_count": 12_000}
        _agent(analyzer)._apply_load_receipt(result, "doc1")
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert "data_from_cache" not in result
        assert "data_note" not in result
        assert "large_table_note" in result

    def test_receipt_small_non_cache_only_data_time(self):
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc2", 100)
        result = {"success": True, "row_count": 100}
        _agent(analyzer)._apply_load_receipt(result, "doc2")
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert "data_from_cache" not in result
        assert "data_note" not in result
        assert "large_table_note" not in result

    def test_receipt_truncated_table_no_large_note(self):
        """带截断范围的表沿用 data_scopes，不加大表说明。"""
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc3", 10_000, truncated=True)
        result = {"success": True, "row_count": 10_000}
        _agent(analyzer)._apply_load_receipt(result, "doc3")
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert "large_table_note" not in result

    def test_receipt_non_database_table_no_fields(self):
        analyzer = _make_analyzer()
        frame = pd.DataFrame({"a": [1]})
        analyzer._tables["excel_doc"] = analyzer._write_state(frame, "table_excel_doc")
        analyzer._table_rows["excel_doc"] = 1
        analyzer._table_meta["excel_doc"] = {"table_name": "上传表"}
        result = {"success": True, "row_count": 1}
        _agent(analyzer)._apply_load_receipt(result, "excel_doc")
        assert "data_time" not in result
        assert "data_from_cache" not in result

    @pytest.mark.asyncio
    async def test_materialize_lazy_table_receipt(self):
        """延迟加载确认带 data_time / data_from_cache / 说明字段。"""
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc1", 12_000, cache=True)
        meta = {"table_id": "doc1", "table_name": "订单", "columns": [{"name": "k"}]}

        async def fake_load_one_table(a, m):
            return m["table_id"]

        with patch("src.tools.data_analysis.smart_analysis_tool._load_one_table",
                   fake_load_one_table):
            agent = _agent(analyzer, [meta])
            agent._lazy_table_ids.add("doc1")
            result = await agent._materialize_lazy_table("doc1")
        assert result["success"] is True
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert result["data_from_cache"] is True
        assert result["data_note"].startswith("数据取自缓存快照")
        assert "large_table_note" in result

    @pytest.mark.asyncio
    async def test_explicit_load_table_receipt(self):
        """显式 load_table 的加载确认口径一致。"""
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc9", 12_000, cache=False)
        meta = {"table_id": "doc9", "table_name": "订单", "description": "",
                "columns": [{"name": "k", "data_type": "int", "description": ""}]}
        agent = _agent(analyzer)

        async def fake_load_one_table(a, m):
            return m["table_id"]

        with patch("src.tools.data_analysis.smart_analysis_tool._load_one_table",
                   fake_load_one_table), \
             patch.object(agent, "_fetch_single_table_metadata", return_value=meta):
            result = await agent._handle_load_table("doc9")
        assert result["success"] is True
        assert result["data_time"] == EXPECTED_DATA_TIME
        assert "data_note" not in result
        assert "large_table_note" in result

    @pytest.mark.asyncio
    async def test_already_loaded_confirmation_receipt(self):
        """表已加载的精简确认也带口径一致的说明。"""
        analyzer = _make_analyzer()
        _register_db_table(analyzer, "doc1", 12_000, cache=True)
        meta = {"table_id": "doc1", "table_name": "订单",
                "columns": [{"name": "k"}], "row_count": 12_000}
        agent = _agent(analyzer, [meta])
        agent._loaded_table_ids.add("doc1")
        result = await agent._handle_load_table("doc1")
        assert result["success"] is True
        assert result["data_from_cache"] is True
        assert result["data_note"].startswith("数据取自缓存快照")
        assert "large_table_note" in result


# ==================== C.3 describe.sample_hint ====================


class TestSampleHint:
    def test_small_table_keeps_original_hint(self):
        analyzer = _make_analyzer()
        analyzer.store_dataframe("s", pd.DataFrame({"a": [1, 2]}))
        result = analyzer.describe("s")
        assert result["sample_hint"] == (
            "以上为前 3 行样本数据，总行数见 row_count。query/filter 时请确保 limit >= row_count")

    def test_large_table_hint(self):
        analyzer = _make_analyzer()
        analyzer.store_dataframe("big", pd.DataFrame({"a": range(10_001)}))
        result = analyzer.describe("big")
        assert result["sample_hint"] == (
            "以上为前 3 行样本数据，总行数见 row_count。这是大表，不要用 query 取整表明细；"
            "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成；"
            "query 的 limit 是明细行数上限，aggregate 的 limit 是返回的分组数上限")


# ==================== C.2 提示词 ====================


class TestSystemPrompt:
    def test_limit_rules_scoped_to_small_tables(self):
        assert ANALYSIS_SYSTEM_PROMPT.count("row_count 不超过 1 万的表") == 2
        # 旧的无限定表述不再出现
        assert "后续 query/aggregate 的 limit 参数必须 >= row_count" \
            not in ANALYSIS_SYSTEM_PROMPT.replace("row_count 不超过 1 万的表，后续 query/aggregate", "")

    def test_large_table_principle_added(self):
        assert "不要用 query 取整表明细" in ANALYSIS_SYSTEM_PROMPT
        assert "禁止先 query 过滤再 aggregate" in ANALYSIS_SYSTEM_PROMPT
        assert "query 的 limit 是明细行数上限" in ANALYSIS_SYSTEM_PROMPT
        assert "aggregate 的 limit 是返回的分组数上限" in ANALYSIS_SYSTEM_PROMPT
        assert "left_columns/right_columns" in ANALYSIS_SYSTEM_PROMPT

    def test_cache_principle_added(self):
        assert "data_from_cache=true" in ANALYSIS_SYSTEM_PROMPT
        assert "data_time" in ANALYSIS_SYSTEM_PROMPT

    def test_mode_b_example_has_column_selection(self):
        assert "merge(left_on=\"customer_id\", right_on=\"id\", left_columns=" \
            in ANALYSIS_SYSTEM_PROMPT
        assert "right_columns=" in ANALYSIS_SYSTEM_PROMPT

    def test_existing_assertions_still_pass(self):
        """既有提示词断言保持通过。"""
        assert "同构多组查询必须合并" in ANALYSIS_SYSTEM_PROMPT
        assert "group_by" in ANALYSIS_SYSTEM_PROMPT
        assert "禁止冗余 describe" in ANALYSIS_SYSTEM_PROMPT


# ==================== C.4 中间结果产物阈值 ====================


class TestStoreCellLimit:
    def test_within_threshold_writes_csv_and_registers(self):
        analyzer = _make_analyzer()
        agent = _agent(analyzer)
        df = pd.DataFrame({"a": range(100), "b": range(100)})  # 200 值
        out = agent._handle_data_method("aggregate", "ok_var", df, {"group_by": ["a"]})
        assert out["file_path"]
        assert analyzer._artifact_paths["ok_var"] == out["file_path"]
        entries = [e for e in agent._new_artifacts if e["output_var"] == "ok_var"]
        assert len(entries) == 1
        assert out["hint"].startswith("后续步骤可通过 output_var 'ok_var' 或文件路径")

    def test_over_threshold_skips_csv_and_registration(self, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        monkeypatch.setattr(da_mod, "BIG_RESULT_CELL_LIMIT", 50)
        analyzer = _make_analyzer()
        agent = _agent(analyzer)
        df = pd.DataFrame({"a": range(30), "b": range(30)})  # 30 行 × 2 列 = 60 值
        out = agent._handle_data_method("aggregate", "big_var", df, {"group_by": ["a"]})
        assert out["file_path"] is None
        assert out["hint"] == ("后续步骤可通过 output_var 'big_var' 引用此数据"
                               "（结果过大，未产出可复用的 CSV 文件）")
        assert "big_var" not in analyzer._artifact_paths
        assert not [e for e in agent._new_artifacts if e["output_var"] == "big_var"]
        # 中间结果本身仍写入状态目录（本次分析内可继续引用）
        assert analyzer._variables["big_var"]
        assert len(analyzer._resolve_source("big_var")) == 30

    def test_over_threshold_clears_previous_artifact_path(self, monkeypatch):
        import src.tools.data_analysis.data_analyzer as da_mod
        analyzer = _make_analyzer()
        df = pd.DataFrame({"a": [1, 2]})
        analyzer._store("dup_var", df)  # 先正常登记
        assert "dup_var" in analyzer._artifact_paths
        with patch.object(da_mod, "BIG_RESULT_CELL_LIMIT", 1):
            analyzer._store("dup_var", pd.DataFrame({"a": [1, 2]}))
        assert "dup_var" not in analyzer._artifact_paths


# ==================== format_data_time ====================


class TestFormatDataTime:
    def test_formats_local_time(self):
        assert format_data_time(FIXED_EPOCH) == EXPECTED_DATA_TIME

    def test_invalid_values_return_empty(self):
        assert format_data_time(0) == ""
        assert format_data_time(None) == ""
        assert format_data_time("bad") == ""
        assert format_data_time(True) == ""
