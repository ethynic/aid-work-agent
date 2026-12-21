"""条件聚合与查询截断说明单测（设计 §5.12，P1 评审修复）。

覆盖：aggregate 的 filters（先对完整数据过滤再聚合，limit 只截分组数）、
query 截断 attrs 与工具回执（query_truncation / reason=query_limit 数据范围）、
旧调用方式 query（默认 limit）→ aggregate 的截断说明、Top N/预览不受影响、
读取阶段取样与 query_limit 两类范围说明并存、延迟加载首次带 filters 聚合、
同名变量撤旧范围、带 filters 的一次聚合不落盘过滤明细。
"""

import json
import os
from unittest.mock import AsyncMock, MagicMock

import pandas as pd
import pytest

from src.tools.data_analysis.analysis_agent import AnalysisAgent
from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT, ANALYSIS_TOOLS
from src.tools.data_analysis.data_analyzer import DataAnalyzer

pytestmark = pytest.mark.tools

N = 20_000
PAID = [{"column": "status", "op": "eq", "value": "paid"}]


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """把 storage._TENANTS_ROOT 重定向到 tmp_path，产物 CSV 不污染仓库 storage/"""
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


# ============================================================
# Helpers
# ============================================================


def _orders_analyzer(workspace_dir=None):
    """登记 20,000 条订单（前 1 万华东、后 1 万华西；每区域一半已支付）的 DataAnalyzer。"""
    analyzer = DataAnalyzer(session_id="filt_agg", tenant_id="t1", workspace_dir=workspace_dir)
    frame = pd.DataFrame({
        "region": ["华东"] * (N // 2) + ["华西"] * (N // 2),
        "status": ["paid", "unpaid"] * (N // 2),
        "amount": [1.0] * N,
    })
    analyzer._tables["orders"] = analyzer._write_state(frame, "table_orders")
    analyzer._table_rows["orders"] = N
    analyzer._table_meta["orders"] = {"table_name": "订单表", "data_time": 1765400000.0}
    return analyzer


def _orders_meta():
    return {"table_id": "orders", "table_name": "订单表", "description": "订单流水",
            "row_count": N, "column_count": 3,
            "columns": [{"name": "region", "data_type": "text"},
                        {"name": "status", "data_type": "text"},
                        {"name": "amount", "data_type": "number"}],
            "source": {"type": "database", "connector_id": "c1",
                       "db_table_name": "orders", "owner_tenant_id": "t1"}}


def _make_tool_call(name: str, arguments: dict, call_id: str = None) -> dict:
    return {"id": call_id or f"call_{name}", "name": name, "arguments": arguments}


def _make_llm_response(content="分析完成", tool_calls=None):
    return {"content": content, "tool_calls": tool_calls,
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "request_id": "req_test"}


def _model_tool_results(mock_llm):
    """模型最后一轮看到的工具结果（role=tool 消息内容原样 JSON）。"""
    messages = mock_llm.chat_with_tools.call_args_list[-1].kwargs["messages"]
    return [json.loads(m["content"]) for m in messages if m.get("role") == "tool"]


def _make_agent(analyzer, metas=None, lazy=None):
    """构建 AnalysisAgent（脚本化 mock 网关，测试用 agent.llm.chat_with_tools.side_effect 编排）；
    lazy 传入延迟加载集合时，登记表在首次引用时经 analyzer.load_table 物理加载。"""
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    gateway.chat_with_tools = AsyncMock()
    agent = AnalysisAgent(gateway, analyzer, "filt-agg-agent",
                          tables_metadata=metas if metas is not None else [_orders_meta()],
                          tenant_id="t1", lazy_table_ids=lazy or set())
    agent._chart_nudge_done = True  # 跳过出图兜底，专注测本次修复的行为
    return agent


def _scope_of(result, table_id):
    """从工具/最终结果里取指定 table_id 的数据范围条目。"""
    return next(s for s in result["data_scopes"] if s["table_id"] == table_id)


# ============================================================
# DataAnalyzer.aggregate：filters 参数
# ============================================================


class TestAggregateFilters:
    def test_20000_rows_paid_by_region(self):
        """场景 1：20,000 行全量加载，filters=[status eq paid] 按区域求和各 5,000"""
        analyzer = _orders_analyzer()
        result = analyzer.aggregate("orders", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=PAID)
        assert {row.region: row.total for row in result.itertuples(index=False)} == {
            "华东": 5000.0, "华西": 5000.0}

    def test_matched_far_over_default_limit_all_rows_counted(self):
        """场景 2：匹配 15,000 行远超默认 limit，分组只有 3 个，全部匹配行参与计算"""
        analyzer = DataAnalyzer(session_id="filt_agg2", tenant_id="t1")
        n = 20_000
        # 3 组轮流出现、每 4 行匹配 3 行（共 15,000 行），金额随行号变化：
        # 只算前 100 行匹配明细时结果必然不同
        frame = pd.DataFrame({
            "region": ["华东", "华西", "华南"] * (n // 3) + ["华东"] * (n % 3),
            "status": ["paid", "paid", "paid", "unpaid"] * (n // 4),
            "amount": [float(i + 1) for i in range(n)],
        })
        analyzer._tables["orders"] = analyzer._write_state(frame, "table_orders")
        analyzer._table_rows["orders"] = n
        result = analyzer.aggregate("orders", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=[{"column": "status", "op": "eq", "value": "paid"}])
        expected = frame[frame["status"] == "paid"].groupby("region")["amount"].sum()
        got = {row.region: row.total for row in result.itertuples(index=False)}
        assert len(result) == 3
        for region, total in expected.items():
            assert got[region] == pytest.approx(float(total))
        # 若实现错误地只统计前 100 行匹配明细，华东（头部）会明显偏小
        assert got["华东"] > 1_000_000

    def test_limit_one_truncates_groups_after_full_aggregate(self):
        """场景 3：limit=1 先对全部匹配行聚合并排序，再截到 1 个分组"""
        analyzer = _orders_analyzer()
        result = analyzer.aggregate(
            "orders", ["region"],
            [{"column": "amount", "function": "sum", "alias": "total"}],
            sort_by="total", sort_order="desc", limit=1, filters=PAID)
        assert len(result) == 1
        assert result.iloc[0]["total"] == 5000.0  # 全量聚合后的第一名（并列时任一区域均为 5000）

    def test_filter_column_not_in_group_or_agg(self):
        """场景 4：过滤列既非分组列也非聚合列（按列投影读取），结果正确"""
        analyzer = DataAnalyzer(session_id="filt_agg3", tenant_id="t1")
        frame = pd.DataFrame({
            "region": ["华东", "华东", "华西", "华西"],
            "status": ["paid", "unpaid", "paid", "unpaid"],
            "amount": [1.0, 2.0, 3.0, 4.0],
            "channel": ["web", "web", "app", "app"],
        })
        analyzer._tables["orders"] = analyzer._write_state(frame, "table_orders")
        result = analyzer.aggregate("orders", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=[{"column": "channel", "op": "eq", "value": "web"}])
        # channel=web 的两行都是华东（1.0 + 2.0）
        assert {row.region: row.total for row in result.itertuples(index=False)} == {"华东": 3.0}

    def test_filter_column_duplicated_with_group_and_agg_columns(self):
        """场景 4 补充：过滤列与分组列、聚合列重复时结果正确"""
        analyzer = _orders_analyzer()
        result = analyzer.aggregate(
            "orders", ["status"],
            [{"column": "status", "function": "count", "alias": "cnt"}],
            filters=[{"column": "status", "op": "eq", "value": "paid"},
                     {"column": "region", "op": "eq", "value": "华东"}])
        assert result.iloc[0]["cnt"] == 5000

    def test_multi_condition_filters(self):
        """场景 5：多条件 AND 组合"""
        analyzer = _orders_analyzer()
        result = analyzer.aggregate(
            "orders", ["region"],
            [{"column": "amount", "function": "count", "alias": "cnt"}],
            filters=[{"column": "status", "op": "eq", "value": "paid"},
                     {"column": "region", "op": "in", "value": ["华东", "华西"]},
                     {"column": "amount", "op": "gte", "value": 1}])
        assert {row.region: row.cnt for row in result.itertuples(index=False)} == {
            "华东": 5000, "华西": 5000}

    def test_no_match_returns_empty_result(self):
        """场景 5：无匹配记录返回空的聚合结果，不报错"""
        analyzer = _orders_analyzer()
        result = analyzer.aggregate("orders", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=[{"column": "status", "op": "eq", "value": "refunded"}])
        assert len(result) == 0
        assert list(result.columns) == ["region", "total"]

    def test_null_value_filter_is_is_not(self):
        """场景 5：空值过滤 is / is_not"""
        analyzer = DataAnalyzer(session_id="filt_agg4", tenant_id="t1")
        frame = pd.DataFrame({
            "region": ["华东", "华西", "华南"],
            "amount": [1.0, None, 3.0],
        })
        analyzer._tables["t"] = analyzer._write_state(frame, "table_t")
        result = analyzer.aggregate("t", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=[{"column": "amount", "op": "is", "value": None}])
        assert list(result["region"]) == ["华西"]
        result2 = analyzer.aggregate("t", ["region"],
                                     [{"column": "amount", "function": "count", "alias": "cnt"}],
                                     filters=[{"column": "amount", "op": "is_not", "value": None}])
        assert set(result2["region"]) == {"华东", "华南"}

    def test_filter_column_missing_error_same_as_query(self):
        """场景 5：过滤列不存在，报错与 query 一致"""
        analyzer = _orders_analyzer()
        with pytest.raises(ValueError) as ei:
            analyzer.aggregate("orders", ["region"],
                               [{"column": "amount", "function": "sum", "alias": "total"}],
                               filters=[{"column": "not_exist", "op": "eq", "value": 1}])
        assert str(ei.value) == "列不存在: not_exist"
        with pytest.raises(ValueError) as eq:
            analyzer.query("orders", filters=[{"column": "not_exist", "op": "eq", "value": 1}])
        assert str(eq.value) == str(ei.value)

    def test_illegal_operator_error_same_as_query(self):
        """场景 5：非法操作符，报错与 query 一致"""
        analyzer = _orders_analyzer()
        with pytest.raises(ValueError) as ei:
            analyzer.aggregate("orders", ["region"],
                               [{"column": "amount", "function": "sum", "alias": "total"}],
                               filters=[{"column": "status", "op": "regex", "value": "p.*"}])
        assert str(ei.value) == "不支持的操作符: regex"
        with pytest.raises(ValueError) as eq:
            analyzer.query("orders", filters=[{"column": "status", "op": "regex", "value": "p.*"}])
        assert str(eq.value) == str(ei.value)

    def test_no_filters_none_and_empty_all_equivalent(self):
        """场景 6：不传 filters / None / [] 三者结果相同，且等于 pandas 直接 groupby 参照"""
        analyzer = _orders_analyzer()
        frame = analyzer._read_state(analyzer._tables["orders"])
        reference = frame.groupby("region", dropna=False)["amount"].sum().reset_index()
        reference.columns = ["region", "total"]
        r_default = analyzer.aggregate("orders", ["region"],
                                       [{"column": "amount", "function": "sum", "alias": "total"}])
        r_none = analyzer.aggregate("orders", ["region"],
                                    [{"column": "amount", "function": "sum", "alias": "total"}],
                                    filters=None)
        r_empty = analyzer.aggregate("orders", ["region"],
                                     [{"column": "amount", "function": "sum", "alias": "total"}],
                                     filters=[])
        reference_map = dict(zip(reference["region"], reference["total"]))
        for result in (r_default, r_none, r_empty):
            assert {row.region: row.total for row in result.itertuples(index=False)} == reference_map
            assert list(result.columns) == ["region", "total"]

    def test_legacy_error_messages_unchanged(self):
        """场景 6：原有校验报错文案与修改前逐字相同"""
        analyzer = _orders_analyzer()
        with pytest.raises(ValueError) as e1:
            analyzer.aggregate("orders", [], [{"column": "amount", "function": "sum"}])
        assert str(e1.value) == (
            "group_by 不能为空，必须提供至少一个分组字段。可用列: ['region', 'status', 'amount']")
        with pytest.raises(ValueError) as e2:
            analyzer.aggregate("orders", ["nope"], [{"column": "amount", "function": "sum"}])
        assert str(e2.value) == "分组列不存在: nope。可用列: ['region', 'status', 'amount']"
        with pytest.raises(ValueError) as e3:
            analyzer.aggregate("orders", ["region"], [{"column": "nope", "function": "sum"}])
        assert str(e3.value) == "聚合列不存在: nope。可用列: ['region', 'status', 'amount']"
        with pytest.raises(ValueError) as e4:
            analyzer.aggregate("orders", ["region"], [{"column": "amount", "function": "median2"}])
        assert str(e4.value).startswith("不支持的聚合函数: median2，支持: ")
        # 带 filters 时同样的校验文案不变
        with pytest.raises(ValueError) as e5:
            analyzer.aggregate("orders", ["nope"],
                               [{"column": "amount", "function": "sum"}], filters=PAID)
        assert str(e5.value) == "分组列不存在: nope。可用列: ['region', 'status', 'amount']"


# ============================================================
# DataAnalyzer.query：截断 attrs
# ============================================================


class TestQueryTruncationAttrs:
    def test_truncation_sets_attrs(self):
        analyzer = _orders_analyzer()
        df = analyzer.query("orders", columns=["region"], filters=PAID)  # 默认 limit=100
        assert len(df) == 100
        assert df.attrs["query_truncation"] == {
            "matched_rows": 10_000, "returned_rows": 100, "limit": 100}

    def test_no_truncation_no_attrs(self):
        analyzer = _orders_analyzer()
        df = analyzer.query("orders", columns=["region"], filters=PAID, limit=10_000)
        assert len(df) == 10_000
        assert "query_truncation" not in df.attrs
        df2 = analyzer.query("orders", columns=["region"], filters=PAID, limit=10_001)
        assert "query_truncation" not in df2.attrs

    def test_explicit_limit_truncation_attrs(self):
        analyzer = _orders_analyzer()
        df = analyzer.query("orders", columns=["region"], filters=PAID, limit=20)
        assert df.attrs["query_truncation"] == {
            "matched_rows": 10_000, "returned_rows": 20, "limit": 20}


# ============================================================
# AnalysisAgent：query 截断回执与数据范围
# ============================================================


class TestQueryTruncationReceipt:
    @pytest.mark.asyncio
    async def test_default_limit_truncation_receipt_with_scope(self):
        """场景 7：默认 limit 截断，回执带 query_truncation 与说明，并登记数据范围"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID,
                                          "columns": ["region", "amount"], "output_var": "q1"}),
            ]),
            _make_llm_response(content="完成"),
        ]
        await agent.run("查已支付订单")
        receipt = _model_tool_results(agent.llm)[0]
        assert receipt["success"] is True
        assert receipt["query_truncation"] == {
            "matched_rows": 10_000, "returned_rows": 100, "limit": 100}
        assert "共匹配 10,000 行" in receipt["hint"]
        assert "只覆盖部分匹配记录" in receipt["hint"]
        assert "aggregate 的 filters" in receipt["hint"]
        # 数据范围：登记进工具结果、变量映射与已用范围
        scope = _scope_of(receipt, "q1")
        assert scope == {"table_id": "q1", "table_name": "查询结果 q1",
                         "loaded_rows": 100, "matched_rows": 10_000,
                         "truncated": True, "reason": "query_limit"}
        assert agent._used_data_scopes["q1"]["reason"] == "query_limit"
        assert agent._variable_data_scopes["q1"]["q1"]["reason"] == "query_limit"

    @pytest.mark.asyncio
    async def test_explicit_limit_truncation_receipt_without_scope(self):
        """场景 7 补充：显式传 limit 的截断只在回执里告知，不登记数据范围"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID, "limit": 20,
                                          "output_var": "q1"}),
            ]),
            _make_llm_response(content="完成"),
        ]
        await agent.run("查前 20 条已支付订单")
        receipt = _model_tool_results(agent.llm)[0]
        assert receipt["query_truncation"] == {
            "matched_rows": 10_000, "returned_rows": 20, "limit": 20}
        assert "共匹配 10,000 行" in receipt["hint"]
        assert "query_limit" not in json.dumps(receipt, ensure_ascii=False)
        assert "q1" not in agent._used_data_scopes


class TestOldStyleQueryThenAggregate:
    @pytest.mark.asyncio
    async def test_query_default_limit_then_aggregate_has_note(self):
        """场景 8：旧调用方式 query（默认 limit）→ aggregate → 立即总结带截断说明"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID,
                                          "output_var": "q1"}),
            ]),
            _make_llm_response(tool_calls=[
                _make_tool_call("aggregate", {"source": "q1", "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "sum",
                                                                "alias": "total"}],
                                              "output_var": "regional"}),
            ]),
            _make_llm_response(content="以上为全部已支付订单的统计。"),
        ]
        result = await agent.run("统计各区域已支付订单销售额")
        assert result["success"] is True
        # 聚合工具结果带结构化 query_limit 范围（继承自 q1）
        agg_receipt = _model_tool_results(agent.llm)[1]
        scope = _scope_of(agg_receipt, "q1")
        assert scope["reason"] == "query_limit"
        assert scope["loaded_rows"] == 100 and scope["matched_rows"] == 10_000
        # 最终结果：data_scope_note + 结论前缀
        assert "data_scope_note" in result
        assert result["conclusion"].startswith(result["data_scope_note"])
        assert "查询结果 q1" in result["data_scope_note"]
        assert "100" in result["data_scope_note"]
        assert "10,000" in result["data_scope_note"]
        assert "只覆盖部分匹配记录" in result["data_scope_note"]


class TestTopNAndPreviewUnaffected:
    @pytest.mark.asyncio
    async def test_top_n_no_note(self):
        """场景 9：Top N（query sort_by+limit → to_table）不受影响"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "sort_by": "amount",
                                          "sort_order": "desc", "limit": 10,
                                          "output_var": "top10"}),
            ]),
            _make_llm_response(tool_calls=[
                _make_tool_call("to_table", {"source": "top10", "output_var": "table_1"}),
            ]),
            _make_llm_response(content="Top 10 已生成。"),
        ]
        result = await agent.run("金额最高的 10 条订单")
        assert result["success"] is True
        assert "data_scope_note" not in result
        assert result["conclusion"] == "Top 10 已生成。"

    @pytest.mark.asyncio
    async def test_preview_limit_5_no_note(self):
        """场景 9：明细预览（query limit=5）不受影响"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "limit": 5, "output_var": "q1"}),
            ]),
            _make_llm_response(content="样本如上。"),
        ]
        result = await agent.run("看几条样本")
        assert result["success"] is True
        assert "data_scope_note" not in result

    @pytest.mark.asyncio
    async def test_explicit_limited_query_then_aggregate_no_note(self):
        """场景 9：主动限定行数（query filters limit=20 → aggregate）后聚合不加说明"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID, "limit": 20,
                                          "output_var": "q1"}),
            ]),
            _make_llm_response(tool_calls=[
                _make_tool_call("aggregate", {"source": "q1", "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "count",
                                                                "alias": "cnt"}],
                                              "output_var": "agg"}),
            ]),
            _make_llm_response(content="前 20 条已支付订单的区域分布如上。"),
        ]
        result = await agent.run("前 20 条已支付订单按区域计数")
        assert result["success"] is True
        assert "data_scope_note" not in result
        receipt = _model_tool_results(agent.llm)[0]
        assert "query_truncation" in receipt  # 回执仍告知匹配行数


# ============================================================
# 读取阶段取样与 query_limit 两类范围
# ============================================================


class TestSamplingScopeWithFiltersAggregate:
    @pytest.mark.asyncio
    async def test_sampled_table_filters_aggregate_keeps_scope_note(self):
        """场景 10：读取阶段已退回取样（over_limit）的表再带 filters 聚合，仍说明取样范围"""
        analyzer = DataAnalyzer(session_id="filt_agg5", tenant_id="t1")
        frame = pd.DataFrame({
            "region": ["华东", "华西"] * 15,
            "status": ["paid", "unpaid"] * 15,
            "amount": [1.0] * 30,
        })
        analyzer._tables["orders"] = analyzer._write_state(frame, "table_orders")
        analyzer._table_rows["orders"] = 40_000
        analyzer._table_meta["orders"] = {
            "table_name": "订单表", "data_time": 1765400000.0,
            "data_scope": {"table_id": "orders", "table_name": "订单表",
                           "loaded_rows": 30, "truncated": True, "reason": "over_limit"}}
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("aggregate", {"source": "orders", "filters": PAID,
                                              "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "sum",
                                                                "alias": "total"}],
                                              "output_var": "agg"}),
            ]),
            _make_llm_response(content="已完成。"),
        ]
        result = await agent.run("各区域已支付订单销售额")
        assert result["success"] is True
        # 聚合工具结果带结构化取样范围（非延迟表无加载回执，可读说明在最终结论）
        receipt = _model_tool_results(agent.llm)[0]
        scope = _scope_of(receipt, "orders")
        assert scope["reason"] == "over_limit"
        assert result["conclusion"].startswith(result["data_scope_note"])
        assert "数据库读取达到行数上限" in result["data_scope_note"]


class TestLazyFirstCallWithFilters:
    @pytest.mark.asyncio
    async def test_lazy_sampled_table_first_call_filters_aggregate(self):
        """场景 11：延迟加载取样表首次直接带 filters 聚合后总结，三处说明齐备"""
        analyzer = DataAnalyzer(session_id="filt_agg6", tenant_id="t1")

        async def fake_load_table(meta):
            frame = pd.DataFrame({
                "region": ["华东", "华西"] * 15,
                "status": ["paid", "unpaid"] * 15,
                "amount": [1.0] * 30,
            })
            analyzer._tables["orders"] = analyzer._write_state(frame, "table_orders")
            analyzer._table_rows["orders"] = 40_000
            analyzer._table_meta["orders"] = {
                "table_name": "订单表", "data_time": 1765400000.0,
                "data_scope": {"table_id": "orders", "table_name": "订单表",
                               "loaded_rows": 30, "truncated": True, "reason": "over_limit"}}
            return "orders"

        agent = _make_agent(analyzer, lazy={"orders"})
        agent.analyzer.load_table = AsyncMock(side_effect=fake_load_table)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("aggregate", {"source": "orders", "filters": PAID,
                                              "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "sum",
                                                                "alias": "total"}],
                                              "output_var": "agg"}),
            ]),
            _make_llm_response(content="已完成。"),
        ]
        result = await agent.run("各区域已支付订单销售额")
        assert result["success"] is True
        receipt = _model_tool_results(agent.llm)[0]
        # 加载回执：取数时间 + 取样说明
        assert receipt["data_time"]
        assert "仅覆盖已读取" in receipt["data_scope_note"]
        # 最终结果说明 + 结论前缀（三处齐备）
        assert "数据库读取达到行数上限" in result["data_scope_note"]
        assert result["conclusion"].startswith(result["data_scope_note"])


class TestStaleScopeRemoval:
    @pytest.mark.asyncio
    async def test_overwritten_untruncated_query_drops_old_scope(self):
        """同名变量先截断后未截断：撤掉 reason=query_limit 的旧范围"""
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools = AsyncMock()
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID,
                                          "output_var": "q1"}),
            ]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "orders", "filters": PAID, "limit": 10_000,
                                          "output_var": "q1"}),
            ]),
            _make_llm_response(content="完成"),
        ]
        result = await agent.run("查已支付订单")
        assert result["success"] is True
        assert "q1" not in agent._used_data_scopes
        assert "q1" not in agent._variable_data_scopes["q1"]  # 变量映射仍在，query_limit 范围已无
        assert "data_scope_note" not in result

    @pytest.mark.asyncio
    async def test_overwrite_keeps_same_named_sampling_scope(self):
        """同名原始表取样范围不被误删：未截断查询的输出变量与取样表同名时，
        只撤 reason=query_limit 的旧范围，取样表（over_limit）的范围保留"""
        analyzer = DataAnalyzer(session_id="filt_agg7", tenant_id="t1")
        sampled = pd.DataFrame({"region": ["华东", "华西"] * 15, "amount": [1.0] * 30})
        analyzer._tables["t1"] = analyzer._write_state(sampled, "table_t1")
        analyzer._table_rows["t1"] = 40_000
        analyzer._table_meta["t1"] = {
            "table_name": "订单表", "data_time": 1765400000.0,
            "data_scope": {"table_id": "t1", "table_name": "订单表",
                           "loaded_rows": 30, "truncated": True, "reason": "over_limit"}}
        ordinary = pd.DataFrame({"region": ["华东", "华西"], "amount": [1.0, 2.0]})
        analyzer._tables["t2"] = analyzer._write_state(ordinary, "table_t2")
        analyzer._table_rows["t2"] = 2
        analyzer._table_meta["t2"] = {"table_name": "普通表", "data_time": 1765400000.0}
        metas = [
            {"table_id": "t1", "table_name": "订单表", "description": "取样订单表",
             "columns": [{"name": "region", "data_type": "text"},
                         {"name": "amount", "data_type": "number"}],
             "source": {"type": "database", "connector_id": "c1", "db_table_name": "orders",
                        "owner_tenant_id": "t1"}},
            {"table_id": "t2", "table_name": "普通表", "description": "普通表",
             "columns": [{"name": "region", "data_type": "text"},
                         {"name": "amount", "data_type": "number"}],
             "source": {"type": "database", "connector_id": "c1", "db_table_name": "t2",
                        "owner_tenant_id": "t1"}},
        ]
        agent = _make_agent(analyzer, metas=metas)
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                # 第一步基于取样表聚合：t1 的取样范围进入已用范围
                _make_tool_call("aggregate", {"source": "t1", "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "count",
                                                                "alias": "cnt"}],
                                              "output_var": "agg0"}),
            ]),
            _make_llm_response(tool_calls=[
                # 第二步未截断查询的输出变量与取样表同名（t1），不得误撤取样范围
                _make_tool_call("query", {"source": "t2", "output_var": "t1"}),
            ]),
            _make_llm_response(content="完成"),
        ]
        result = await agent.run("各区域合计")
        assert result["success"] is True
        # 取样表的范围没被同名变量覆盖撤掉（只有 reason=query_limit 的旧范围才撤）
        assert agent._used_data_scopes["t1"]["reason"] == "over_limit"
        assert "数据库读取达到行数上限" in result["data_scope_note"]
        assert "查询结果按行数上限截断" not in result["data_scope_note"]


class TestDescribeDataScopesMixed:
    """两类范围同时存在时各写一句；只读取样范围时输出与现在逐字相同。"""

    SAMPLED = {"table_id": "orders", "table_name": "订单表",
               "loaded_rows": 10_000, "truncated": True, "reason": "over_limit"}
    QUERY_CUT = {"table_id": "q1", "table_name": "查询结果 q1",
                 "loaded_rows": 100, "matched_rows": 10_000,
                 "truncated": True, "reason": "query_limit"}

    def test_sampling_only_output_unchanged(self):
        note = AnalysisAgent._describe_data_scopes([self.SAMPLED])
        # 与修改前逐字相同（f-string 在 {sources} 前后各有一个空格，原句保留）
        assert note == ("数据库读取达到行数上限，涉及 「订单表」读取的 10,000 行 "
                        "的结果仅覆盖已读取的部分数据，无法据此得到全表统计。")

    def test_query_limit_sentence(self):
        note = AnalysisAgent._describe_data_scopes([self.QUERY_CUT])
        assert note == ("查询结果按行数上限截断，涉及 「查询结果 q1」保留的 100 行"
                        "（匹配 10,000 行） 的结果只覆盖部分匹配记录，"
                        "不能当作全部匹配数据的统计。")

    def test_both_scopes_two_sentences(self):
        note = AnalysisAgent._describe_data_scopes([self.SAMPLED, self.QUERY_CUT])
        assert note.startswith("数据库读取达到行数上限")
        assert "查询结果按行数上限截断" in note
        assert note.count("。") == 2


# ============================================================
# 落盘边界：带 filters 的一次聚合不产生过滤明细的状态文件和 CSV
# ============================================================


class TestNoFilteredDetailOnDisk:
    @pytest.mark.asyncio
    async def test_filtered_aggregate_only_writes_aggregate_result(self, tmp_path):
        """场景 13：带 filters 的一次聚合前后，状态目录只新增聚合结果的状态文件，
        产物目录只新增聚合结果的 CSV，没有过滤明细的状态文件或 CSV"""
        analyzer = _orders_analyzer(workspace_dir=str(tmp_path / "ws"))
        os.makedirs(analyzer.data_output_dir, exist_ok=True)
        agent = _make_agent(analyzer)
        agent.llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("aggregate", {"source": "orders", "filters": PAID,
                                              "group_by": ["region"],
                                              "aggregations": [{"column": "amount", "function": "sum",
                                                                "alias": "total"}],
                                              "output_var": "regional"}),
            ]),
            _make_llm_response(content="完成"),
        ]
        result = await agent.run("各区域已支付订单销售额")
        assert result["success"] is True
        state_files_after = set(os.listdir(analyzer.state_dir))
        csv_after = set(os.listdir(analyzer.data_output_dir))
        # 聚合前状态目录只有原始表的状态文件（table_orders）；新增的只有聚合结果
        new_state = [name for name in state_files_after if name.startswith("var_")]
        assert len(new_state) == 1
        # 产物目录里只有聚合结果的 CSV（analysis_registry 是会话产物注册表，不算产物）
        new_csv = [name for name in csv_after if name.startswith("analysis_output_")]
        assert len(new_csv) == 1
        # 落盘的是聚合结果（两个分组），不是过滤明细（匹配 10,000 行）
        path = os.path.join(analyzer.state_dir, new_state[0])
        assert len(analyzer._read_state(path)) == 2
        csv_path = os.path.join(analyzer.data_output_dir, next(iter(new_csv)))
        with open(csv_path, encoding="utf-8-sig") as f:
            assert sum(1 for _ in f) == 3  # 表头 + 2 行分组


# ============================================================
# 工具定义与提示词
# ============================================================


def _tool(name):
    return next(t for t in ANALYSIS_TOOLS if t["function"]["name"] == name)


class TestPromptAndSchema:
    def test_aggregate_has_filters_same_definition_as_query(self):
        agg_props = _tool("aggregate")["function"]["parameters"]["properties"]
        query_props = _tool("query")["function"]["parameters"]["properties"]
        assert "filters" in agg_props
        assert agg_props["filters"] == query_props["filters"]
        assert agg_props["filters"]["items"]["properties"]["op"]["enum"][0] == "eq"

    def test_limit_semantics_distinguished(self):
        agg_props = _tool("aggregate")["function"]["parameters"]["properties"]
        query_props = _tool("query")["function"]["parameters"]["properties"]
        assert "明细行数上限" in query_props["limit"]["description"]
        assert "匹配" in query_props["limit"]["description"]
        assert "分组数上限" in agg_props["limit"]["description"]
        assert "明细" in agg_props["limit"]["description"]

    def test_aggregate_description_one_step_conditional_stats(self):
        desc = _tool("aggregate")["function"]["description"]
        assert "filters" in desc
        assert "一步完成" in desc

    def test_prompt_mode_a_conditional_summary_and_example(self):
        assert "含条件汇总" in ANALYSIS_SYSTEM_PROMPT
        assert '"column": "status", "op": "eq", "value": "paid"' in ANALYSIS_SYSTEM_PROMPT
        assert "按区域统计已支付订单" in ANALYSIS_SYSTEM_PROMPT
        assert "禁止先 query 过滤再 aggregate" in ANALYSIS_SYSTEM_PROMPT

    def test_prompt_principle_10_accurate(self):
        assert "超过 1 万行的大表：不要用 query 取整表明细" in ANALYSIS_SYSTEM_PROMPT
        assert "明细行数上限" in ANALYSIS_SYSTEM_PROMPT
        assert "分组数上限" in ANALYSIS_SYSTEM_PROMPT
        assert "left_columns/right_columns" in ANALYSIS_SYSTEM_PROMPT
        # 旧的歧义表述不再出现
        assert "query/aggregate 的 limit 按分组数或实际需要的行数设置" not in ANALYSIS_SYSTEM_PROMPT

    def test_prompt_new_principle_for_methods_without_filters(self):
        assert "matched_rows" in ANALYSIS_SYSTEM_PROMPT
        assert "不支持 filters" in ANALYSIS_SYSTEM_PROMPT
        assert "调大 limit" in ANALYSIS_SYSTEM_PROMPT

    def test_prompt_mode_c_no_old_filter_hint(self):
        assert "如需过滤先query" not in ANALYSIS_SYSTEM_PROMPT

    def test_prompt_stage2_rule5_covers_query_truncation(self):
        assert "查询结果" in ANALYSIS_SYSTEM_PROMPT
        assert "截断" in ANALYSIS_SYSTEM_PROMPT

    def test_small_table_rules_untouched(self):
        assert ANALYSIS_SYSTEM_PROMPT.count("row_count 不超过 1 万的表") == 2

    def test_large_table_note_new_text(self):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent as A
        analyzer = _orders_analyzer()
        agent = _make_agent(analyzer)
        analyzer._table_rows["orders"] = 20_000
        result = {"row_count": 20_000}
        agent._apply_load_receipt(result, "orders")
        assert result["large_table_note"] == (
            "该表共 20000 行。不要用 query 取整表明细；"
            "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成，"
            "不要先 query 过滤再聚合；query 的 limit 是明细行数上限，"
            "aggregate 的 limit 是返回的分组数上限；"
            "merge 关联时用 left_columns/right_columns 只带需要的列")
        assert "不要用 query 取整表明细" in result["large_table_note"]

    def test_describe_sample_hint_new_text(self):
        analyzer = _orders_analyzer()
        # 大表（>1 万行）取整表描述会慢，直接构造小状态表放大行数标记
        analyzer._table_rows["big"] = 10_001
        big_frame = pd.DataFrame({"a": range(10_001)})
        analyzer._tables["big"] = analyzer._write_state(big_frame, "table_big")
        result = analyzer.describe("big")
        assert result["sample_hint"] == (
            "以上为前 3 行样本数据，总行数见 row_count。这是大表，不要用 query 取整表明细；"
            "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成；"
            "query 的 limit 是明细行数上限，aggregate 的 limit 是返回的分组数上限")
        # 小表提示不变
        analyzer.store_dataframe("small", pd.DataFrame({"a": [1, 2]}))
        small = analyzer.describe("small")
        assert small["sample_hint"] == (
            "以上为前 3 行样本数据，总行数见 row_count。query/filter 时请确保 limit >= row_count")
