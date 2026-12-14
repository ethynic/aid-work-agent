"""第二轮回修（设计 §5.13）：一次 merge / append 引用多张表的加载回执不再逐字段混并。

两张及以上待交付回执时写 result["source_receipts"]（按 refs 顺序每张表一条，
只放该表回执里实际存在的键），不写顶层回执字段；只有一张待交付时与修改前
完全一致（顶层字段、已有键不覆盖）；data_scopes / data_scope_note 的合并不变。
断言模型实际收到的工具结果（mock_llm.chat_with_tools 消息里的 role=tool 内容）。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT

from tests.unit.tools.test_analysis_agent import (
    EXPECTED_DATA_TIME,
    FIXED_EPOCH,
    _db_meta_a,
    _db_meta_b,
    _excel_meta_sales,
    _lazy_agent,
    _make_llm_response,
    _make_tool_call,
    _model_tool_results,
    _sampled_loader,
)
from tests.unit.tools.test_phase_a_p2_fixes import AGG_RECEIPT_KEYS

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """storage._TENANTS_ROOT 重定向到 tmp_path（状态文件隔离）。"""
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


@pytest.fixture
def mock_llm():
    """Mock LLM Gateway（与 test_analysis_agent 同构造；fixture 不随 import 传递）。"""
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    gateway.chat_with_tools = AsyncMock()
    return gateway


CACHED_DATA_TIME = datetime.fromtimestamp(FIXED_EPOCH + 3600).strftime("%Y-%m-%d %H:%M:%S")
THIRD_DATA_TIME = datetime.fromtimestamp(FIXED_EPOCH + 7200).strftime("%Y-%m-%d %H:%M:%S")
TOP_RECEIPT_KEYS = AGG_RECEIPT_KEYS + ("source_receipts",)


def _db_meta_c():
    return {"table_id": "db_c", "table_name": "物流", "description": "物流数据",
            "columns": [{"name": "region", "data_type": "text"}],
            "source": {"type": "database", "connector_id": "c3",
                       "db_table_name": "shipment", "owner_tenant_id": "t1"}}


def _distinct_loader(analyzer, calls, *, cache_ids=(), large_ids=(), quality_ids=(),
                     times=None):
    """按表登记可区分的回执形态：缓存集合 / 大表集合 / 清洗集合 / 取数时间表。"""
    cached = _sampled_loader(analyzer, calls, cache=True)
    plain = _sampled_loader(analyzer, calls)
    large = _sampled_loader(analyzer, calls, truncated=False, row_count=12_000)
    quality = _sampled_loader(analyzer, calls, quality=True)

    async def fake_load_table(meta):
        tid = str(meta.get("table_id", meta.get("doc_id", "")))
        if tid in large_ids:
            loaded = await large(meta)
        elif tid in quality_ids:
            loaded = await quality(meta)
        elif tid in cache_ids:
            loaded = await cached(meta)
        else:
            loaded = await plain(meta)
        if times and tid in times:
            # 加载后改写 _table_meta 的取数时间：两张表的回执取数时间可区分
            analyzer._table_meta[tid]["data_time"] = times[tid]
        return loaded

    return fake_load_table


def _merge_call(left="db_a", right="db_b", right_on="region", output_var="m1"):
    return _make_tool_call("merge", {"left_ref": left, "right_ref": right,
                                     "left_on": "region", "right_on": right_on,
                                     "output_var": output_var})


# ============================================================
# merge 首次同时使用两张延迟表并成功
# ============================================================


class TestMergeFirstUseTwoTables:
    @pytest.mark.asyncio
    async def test_two_lazy_tables_receipts_per_table(self, mock_llm):
        """左表实时、右表缓存且取数时间不同：没有顶层回执字段；source_receipts
        两条、按左/右顺序，每条的字段都是同一张表自己的。"""
        agent = _lazy_agent(mock_llm)  # db_a/db_b 延迟 + tbl_sales 已加载
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, cache_ids={"db_b"},
            times={"db_a": FIXED_EPOCH, "db_b": FIXED_EPOCH + 3600}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_merge_call()]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("关联订单与库存")

        merged = _model_tool_results(mock_llm)[0]
        assert merged["success"] is True
        for key in AGG_RECEIPT_KEYS:  # 顶层回执字段不写（source_receipts 由下方单独断言）
            assert key not in merged
        receipts = merged["source_receipts"]
        assert [r["table_id"] for r in receipts] == ["db_a", "db_b"]
        left, right = receipts
        assert left["table_name"] == "订单"
        assert left["data_time"] == EXPECTED_DATA_TIME
        assert set(left.keys()) == {"table_id", "table_name", "data_time"}
        assert right["table_name"] == "库存"
        assert right["data_time"] == CACHED_DATA_TIME
        assert right["data_from_cache"] is True
        assert right["data_note"].startswith("数据取自缓存快照")
        assert CACHED_DATA_TIME in right["data_note"]
        assert set(right.keys()) == {"table_id", "table_name", "data_time",
                                     "data_from_cache", "data_note"}
        # data_scopes 合并、取样说明按本次交付的所有表合并成一句：写法不变
        assert [s["table_id"] for s in merged["data_scopes"]] == ["db_a", "db_b"]
        assert "订单" in merged["data_scope_note"] and "库存" in merged["data_scope_note"]

    @pytest.mark.asyncio
    async def test_fail_then_corrected_then_no_repeat(self, mock_llm):
        """复核方流程：merge 写错列名失败 → 失败结果只有错误信息 → 改正后成功
        带两条各自一致的回执 → 之后再成功使用不带任何回执。"""
        agent = _lazy_agent(mock_llm)
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, cache_ids={"db_b"},
            times={"db_a": FIXED_EPOCH, "db_b": FIXED_EPOCH + 3600}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_merge_call(right_on="不存在")]),
            _make_llm_response(tool_calls=[_merge_call()]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_a", "limit": 5,
                                          "output_var": "q1"})]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("关联订单与库存")

        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a", "db_b"]  # 物理加载保持一次
        failed = tool_results[0]
        assert failed["success"] is False
        for key in TOP_RECEIPT_KEYS:
            assert key not in failed
        merged = tool_results[1]
        assert merged["success"] is True
        receipts = merged["source_receipts"]
        assert [r["table_id"] for r in receipts] == ["db_a", "db_b"]
        assert receipts[0]["data_time"] == EXPECTED_DATA_TIME
        assert "data_from_cache" not in receipts[0]
        assert receipts[1]["data_time"] == CACHED_DATA_TIME
        assert receipts[1]["data_from_cache"] is True
        for key in AGG_RECEIPT_KEYS:
            assert key not in merged
        later = tool_results[2]
        assert later["success"] is True
        for key in TOP_RECEIPT_KEYS:
            assert key not in later

    @pytest.mark.asyncio
    async def test_large_note_and_quality_note_stay_in_own_entries(self, mock_llm):
        """一张表有大表说明、另一张有清洗说明：说明留在各自的条目里，顶层不出现。"""
        agent = _lazy_agent(mock_llm)
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, large_ids={"db_a"}, quality_ids={"db_b"}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_merge_call()]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("关联订单与库存")

        merged = _model_tool_results(mock_llm)[0]
        assert merged["success"] is True
        for key in AGG_RECEIPT_KEYS:
            assert key not in merged
        receipts = merged["source_receipts"]
        assert set(receipts[0].keys()) == {"table_id", "table_name", "data_time",
                                           "large_table_note"}
        assert "不要用 query 取整表明细" in receipts[0]["large_table_note"]
        assert "column_quality_note" not in receipts[0]
        assert set(receipts[1].keys()) == {"table_id", "table_name", "data_time",
                                           "column_quality_note"}
        assert "值级清洗报告" in receipts[1]["column_quality_note"]
        assert "large_table_note" not in receipts[1]


# ============================================================
# append 多张表 / 只有一张待交付 / 自关联
# ============================================================


class TestAppendAndSingleReceiptCases:
    @pytest.mark.asyncio
    async def test_append_three_lazy_tables_three_receipts_in_order(self, mock_llm):
        """append 三张延迟表（两张缓存时间不同 + 一张实时）：三条，顺序与 sources
        一致，每条是各自表的回执。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _db_meta_b(), _db_meta_c()],
                            lazy_table_ids={"db_a", "db_b", "db_c"})
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, cache_ids={"db_a", "db_b"},
            times={"db_a": FIXED_EPOCH, "db_b": FIXED_EPOCH + 3600,
                   "db_c": FIXED_EPOCH + 7200}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("append", {"sources": ["db_a", "db_b", "db_c"],
                                           "output_var": "ap1"})]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("拼接三张表")

        appended = _model_tool_results(mock_llm)[0]
        assert appended["success"] is True
        for key in AGG_RECEIPT_KEYS:
            assert key not in appended
        receipts = appended["source_receipts"]
        assert [r["table_id"] for r in receipts] == ["db_a", "db_b", "db_c"]
        assert [r["data_time"] for r in receipts] == [
            EXPECTED_DATA_TIME, CACHED_DATA_TIME, THIRD_DATA_TIME]
        assert receipts[0]["data_from_cache"] is True
        assert receipts[1]["data_from_cache"] is True
        assert "data_from_cache" not in receipts[2]

    @pytest.mark.asyncio
    async def test_multi_table_call_with_single_undelivered_keeps_top_level(self, mock_llm):
        """多表调用里只有一张表有待交付回执（另一张已交付过）：保持现有顶层字段，
        内容是那一张表的，不写 source_receipts。"""
        agent = _lazy_agent(mock_llm)
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, cache_ids={"db_b"},
            times={"db_a": FIXED_EPOCH, "db_b": FIXED_EPOCH + 3600}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_merge_call(right_on="不存在")]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_b", "limit": 5,
                                          "output_var": "q1"})]),
            _make_llm_response(tool_calls=[_merge_call()]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("关联订单与库存")

        tool_results = _model_tool_results(mock_llm)
        # 失败不交付；db_b 单独成功时顶层字段是 db_b 自己的（缓存表）
        assert tool_results[0]["success"] is False
        delivered_b = tool_results[1]
        assert delivered_b["success"] is True
        assert delivered_b["data_time"] == CACHED_DATA_TIME
        assert delivered_b["data_from_cache"] is True
        assert "source_receipts" not in delivered_b
        # 改正后的 merge 只补发 db_a（实时表）：顶层字段、无缓存标记、无列表
        merged = tool_results[2]
        assert merged["success"] is True
        assert merged["data_time"] == EXPECTED_DATA_TIME
        assert "data_from_cache" not in merged and "data_note" not in merged
        for key in ("large_table_note", "column_quality_note", "source_receipts"):
            assert key not in merged

    @pytest.mark.asyncio
    async def test_self_reference_merge_keeps_top_level_once(self, mock_llm):
        """自关联 merge（左右同一张表）：保持现有顶层字段，只交付一次。"""
        agent = _lazy_agent(mock_llm)
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_distinct_loader(
            agent.analyzer, calls, times={"db_a": FIXED_EPOCH}))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_merge_call(left="db_a", right="db_a")]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("自关联订单")

        merge_result = _model_tool_results(mock_llm)[0]
        assert merge_result["success"] is True
        assert merge_result["data_time"] == EXPECTED_DATA_TIME
        assert "source_receipts" not in merge_result
        assert len(merge_result["data_scopes"]) == 1
        assert calls == ["db_a"]


# ============================================================
# 系统提示执行原则第 11 条
# ============================================================


def test_system_prompt_rule11_mentions_source_receipts():
    """第 11 条末尾补充 source_receipts 的逐张判断说明，原句文字仍在。"""
    lines = [line for line in ANALYSIS_SYSTEM_PROMPT.splitlines()
             if line.startswith("11. ")]
    assert len(lines) == 1
    rule = lines[0]
    assert "data_from_cache" in rule and "data_time" in rule
    assert "source_receipts" in rule
    assert "逐张" in rule
