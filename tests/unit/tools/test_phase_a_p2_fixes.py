"""Phase A（设计 §5.13）：评审遗留三项 P2 的修复测试。

P2-1 显式指定库表时开局表清单带上取数时间与缓存来源；
P2-2 CSV 状态文件的表头改用标准 CSV 解析器（表头单元格含换行可分析）；
P2-3 延迟表首次操作失败后，加载回执在该表下次成功使用时补发。

P2-1/P2-3 断言模型实际收到的初始消息与工具回执
（mock_llm.chat_with_tools.call_args_list[-1].kwargs["messages"]），
不只断言分析器内部登记。
"""

import json
import os
import time
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest

from src.services.data_analysis.table_snapshot_cache import TableSnapshotCache
from src.tools.data_analysis.analysis_agent import AnalysisAgent
from src.tools.data_analysis.data_analyzer import DataAnalyzer
from src.tools.data_analysis.smart_analysis_tool import SmartDataAnalysisTool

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

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """storage._TENANTS_ROOT 重定向到 tmp_path（快照/状态文件隔离）。"""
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


DATA_TIME_LINE_PREFIX = "数据取数时间: "
CACHE_SUFFIX = "（数据取自缓存快照，回答中请注明数据截至该时间）"
AGG_RECEIPT_KEYS = ("data_time", "data_from_cache", "data_note",
                    "large_table_note", "column_quality_note")


# ============================================================
# Helpers
# ============================================================


def _db_meta(table_id: str, name: str = "订单") -> dict:
    """显式指定路径的库表 metadata（lazy_table_ids 不含它）。"""
    return {"table_id": table_id, "table_name": name, "description": f"{name}数据",
            "row_count": 2,
            "columns": [{"name": "region", "data_type": "text"},
                        {"name": "amount", "data_type": "number"}],
            "source": {"type": "database", "connector_id": "c1",
                       "db_table_name": "orders", "owner_tenant_id": "t1"}}


def _register_explicit_table(analyzer, table_id, *, cache, data_time=FIXED_EPOCH):
    """按 load_table 落盘口径登记一张已物理加载的库表（data_time/缓存标记）。"""
    df = pd.DataFrame({"region": ["华东", "华北"], "amount": [1.0, 2.0]})
    analyzer._tables[table_id] = analyzer._write_state(df, f"table_{table_id}")
    analyzer._table_rows[table_id] = len(df)
    meta = {"table_name": "订单", "data_time": data_time}
    if cache:
        meta["data_from_cache"] = True
    analyzer._table_meta[table_id] = meta


def _initial_message(mock_llm) -> str:
    """模型最后一轮看到的初始用户消息（messages[0] 首条用户消息）。"""
    messages = mock_llm.chat_with_tools.call_args_list[-1].kwargs["messages"]
    return messages[0]["content"]


def _table_blocks(message: str) -> dict:
    """按「### 表: 」切分开局清单，返回 table_id → 该表块文本。"""
    blocks = {}
    for chunk in message.split("### 表: ")[1:]:
        head, _, body = chunk.partition("\n")
        table_id = head.rsplit("table_id: ", 1)[-1].rstrip(")")
        blocks[table_id] = body
    return blocks


def _agg_tool_call(source="db_a", output_var="agg1"):
    return _make_tool_call("aggregate", {
        "source": source, "group_by": ["region"],
        "aggregations": [{"column": "amount", "function": "sum", "alias": "amount"}],
        "output_var": output_var})


def _agg_bad_tool_call(source="db_a", output_var="agg_bad"):
    return _make_tool_call("aggregate", {
        "source": source, "group_by": ["不存在"],
        "aggregations": [{"column": "amount", "function": "sum", "alias": "amount"}],
        "output_var": output_var})


async def _run_aggregate_flow(mock_llm, agent, source="db_a"):
    """aggregate 一步后立即总结的最小分析流程。"""
    mock_llm.chat_with_tools.side_effect = [
        _make_llm_response(tool_calls=[_agg_tool_call(source)]),
        _make_llm_response(content="完成。"),
    ]
    return await agent.run("各区域合计")


# ============================================================
# P2-1 显式指定库表：开局表清单带取数时间与缓存来源
# ============================================================


@pytest.mark.asyncio
async def test_explicit_cached_listing_has_data_time_and_cache_note(mock_llm):
    """显式指定、命中缓存的库表：清单带取数时间与缓存说明；Excel 表块没有；
    aggregate 工具回执键集合与修改前一致。"""
    analyzer = DataAnalyzer(session_id="p2a-cache-list")
    _register_explicit_table(analyzer, "db_cached", cache=True)
    agent = _lazy_agent(mock_llm, analyzer=analyzer,
                        metas=[_db_meta("db_cached"), _excel_meta_sales()],
                        lazy_table_ids=set())
    await _run_aggregate_flow(mock_llm, agent, source="db_cached")
    blocks = _table_blocks(_initial_message(mock_llm))
    # 「行数/列数」之后紧跟取数时间行，命中缓存时带缓存说明
    assert f"行数: 2, 列数: 2\n{DATA_TIME_LINE_PREFIX}{EXPECTED_DATA_TIME}{CACHE_SUFFIX}" \
        in blocks["db_cached"]
    # 同一清单里的 Excel 表块没有这一行
    assert DATA_TIME_LINE_PREFIX not in blocks["tbl_sales"]
    # aggregate 的工具回执键集合与修改前一致（显式路径不在工具结果里补回执）
    tool_result = _model_tool_results(mock_llm)[0]
    assert tool_result["success"] is True
    assert set(tool_result.keys()) == {
        "success", "output_var", "file_path", "rows", "columns",
        "preview_columns", "preview_rows", "hint"}


@pytest.mark.asyncio
async def test_explicit_realtime_listing_has_data_time_no_cache_note(mock_llm):
    analyzer = DataAnalyzer(session_id="p2a-live-list")
    _register_explicit_table(analyzer, "db_live", cache=False)
    agent = _lazy_agent(mock_llm, analyzer=analyzer, metas=[_db_meta("db_live")],
                        lazy_table_ids=set())
    await _run_aggregate_flow(mock_llm, agent, source="db_live")
    blocks = _table_blocks(_initial_message(mock_llm))
    assert f"{DATA_TIME_LINE_PREFIX}{EXPECTED_DATA_TIME}" in blocks["db_live"]
    assert "缓存快照" not in blocks["db_live"]


@pytest.mark.asyncio
async def test_mixed_tables_each_block_uses_own_meta(mock_llm):
    """缓存表与实时表（取数时间不同）加一张 Excel 表：逐表块断言各自时间与标记。"""
    analyzer = DataAnalyzer(session_id="p2a-mixed-list")
    _register_explicit_table(analyzer, "db_cached", cache=True, data_time=FIXED_EPOCH)
    live_epoch = FIXED_EPOCH + 3600
    _register_explicit_table(analyzer, "db_live", cache=False, data_time=live_epoch)
    live_time = datetime.fromtimestamp(live_epoch).strftime("%Y-%m-%d %H:%M:%S")
    agent = _lazy_agent(mock_llm, analyzer=analyzer,
                        metas=[_db_meta("db_cached", "订单"),
                               _db_meta("db_live", "库存"), _excel_meta_sales()],
                        lazy_table_ids=set())
    await _run_aggregate_flow(mock_llm, agent, source="db_cached")
    blocks = _table_blocks(_initial_message(mock_llm))
    assert f"{DATA_TIME_LINE_PREFIX}{EXPECTED_DATA_TIME}{CACHE_SUFFIX}" in blocks["db_cached"]
    assert f"{DATA_TIME_LINE_PREFIX}{live_time}" in blocks["db_live"]
    assert "缓存快照" not in blocks["db_live"]
    assert DATA_TIME_LINE_PREFIX not in blocks["tbl_sales"]


@pytest.mark.asyncio
async def test_lazy_listing_has_no_data_time_and_first_use_receipt_kept(mock_llm):
    """延迟表开局清单没有取数时间行；首次使用的工具回执仍带回执（a8ce6db31 无回归）。"""
    agent = _lazy_agent(mock_llm)  # db_a/db_b 延迟 + tbl_sales 已加载
    calls = []
    agent.analyzer.load_table = AsyncMock(
        side_effect=_sampled_loader(agent.analyzer, calls, cache=True))
    await _run_aggregate_flow(mock_llm, agent, source="db_a")
    blocks = _table_blocks(_initial_message(mock_llm))
    assert DATA_TIME_LINE_PREFIX not in blocks["db_a"]
    assert DATA_TIME_LINE_PREFIX not in blocks["db_b"]
    tool_result = _model_tool_results(mock_llm)[0]
    assert tool_result["data_time"] == EXPECTED_DATA_TIME
    assert tool_result["data_from_cache"] is True
    assert tool_result["data_note"].startswith("数据取自缓存快照")
    assert calls == ["db_a"]


# ---------- 真实 DataAnalyzer.load_table + 真实快照缓存 ----------

OWNER = "t_src"
CONNECTOR = "c1"
TABLE = "orders"
CONNECTOR_CONFIG = {
    "name": "测试连接器", "db_type": "postgresql", "host": "10.0.0.8", "port": 5432,
    "database_name": "db", "username": "u", "password": "P2A-TEST-pw",
}


def _real_db_meta():
    return {"table_id": "doc1", "table_name": "订单", "row_count": 12_000,
            "columns": [{"name": "region", "data_type": "text"},
                        {"name": "amount", "data_type": "number"}],
            "source": {"type": "database", "connector_id": CONNECTOR,
                       "db_table_name": TABLE, "owner_tenant_id": OWNER}}


def _big_frame(rows=12_000):
    return pd.DataFrame({
        "region": ["华东" if i % 2 == 0 else "华北" for i in range(rows)],
        "amount": [float(i) for i in range(rows)],
    })


def _install_db_loader(monkeypatch, frame, load_calls):
    def fake_config(connector_id, tenant_id):
        return dict(CONNECTOR_CONFIG)

    from src.services.data_analysis.db_connector import TableLoadResult

    def fake_load_table(self, config, table_name, **kwargs):
        load_calls.append(table_name)
        return TableLoadResult(frame=frame.copy(), truncated=False)

    monkeypatch.setattr(
        "src.tools.data_analysis.data_analyzer.get_connector_config", fake_config)
    monkeypatch.setattr(
        "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
        fake_load_table)


def _snapshot_meta_paths():
    return TableSnapshotCache._paths(OWNER, CONNECTOR, TABLE)


async def _load_via_analyzer(analyzer, meta):
    return await analyzer.load_table(dict(meta))


async def _run_explicit_agent_listing(mock_llm, analyzer):
    """显式指定路径（表已由外层加载）：run 一步 aggregate，返回开局表块。"""
    agent = _lazy_agent(mock_llm, analyzer=analyzer, metas=[_real_db_meta()],
                        lazy_table_ids=set())
    await _run_aggregate_flow(mock_llm, agent, source="doc1")
    return _table_blocks(_initial_message(mock_llm))


@pytest.mark.asyncio
async def test_real_snapshot_cache_roundtrip_listing(mock_llm, monkeypatch):
    """真实加载链路：首读发布快照；二次命中不读库，清单显示快照时间与缓存说明；
    过期后重读，清单显示新时间、无缓存说明。"""
    frame = _big_frame()
    load_calls = []
    _install_db_loader(monkeypatch, frame, load_calls)

    # 第一次：读库并发布快照（未命中：有取数时间行、无缓存说明）
    analyzer1 = DataAnalyzer(session_id="p2a-real-miss")
    meta = _real_db_meta()
    await _load_via_analyzer(analyzer1, meta)
    assert load_calls == [TABLE]
    snapshot_time = datetime.fromtimestamp(
        analyzer1._table_meta["doc1"]["data_time"]).strftime("%Y-%m-%d %H:%M:%S")
    snapshot_epoch = analyzer1._table_meta["doc1"]["data_time"]
    blocks = await _run_explicit_agent_listing(mock_llm, analyzer1)
    assert f"{DATA_TIME_LINE_PREFIX}{snapshot_time}" in blocks["doc1"]
    assert "缓存快照" not in blocks["doc1"]

    # 第二次：命中缓存，load_table 打桩成抛错证明没有读库
    from src.services.data_analysis.db_connector import DatabaseConnector

    def refuse_load_table(self, config, table_name, **kwargs):
        raise AssertionError("命中缓存不得读库")

    with patch.object(DatabaseConnector, "load_table", refuse_load_table):
        analyzer2 = DataAnalyzer(session_id="p2a-real-hit")
        await _load_via_analyzer(analyzer2, meta)
        assert analyzer2._table_meta["doc1"]["data_from_cache"] is True
        blocks = await _run_explicit_agent_listing(mock_llm, analyzer2)
    assert f"{DATA_TIME_LINE_PREFIX}{snapshot_time}{CACHE_SUFFIX}" in blocks["doc1"]

    # 缓存过期：改写快照元信息取数时间为 TTL 之前，重新读库
    paths = _snapshot_meta_paths()
    with open(paths["meta"], "r", encoding="utf-8") as f:
        snapshot_meta = json.load(f)
    snapshot_meta["data_time"] = time.time() - 601
    with open(paths["meta"], "w", encoding="utf-8") as f:
        json.dump(snapshot_meta, f)
    analyzer3 = DataAnalyzer(session_id="p2a-real-expired")
    await _load_via_analyzer(analyzer3, meta)
    assert len(load_calls) == 2  # 过期后重新读库
    new_epoch = analyzer3._table_meta["doc1"]["data_time"]
    assert new_epoch > snapshot_epoch  # 取数时间是重新读库的时刻
    new_time = datetime.fromtimestamp(new_epoch).strftime("%Y-%m-%d %H:%M:%S")
    blocks = await _run_explicit_agent_listing(mock_llm, analyzer3)
    assert f"{DATA_TIME_LINE_PREFIX}{new_time}" in blocks["doc1"]
    assert "缓存快照" not in blocks["doc1"]


@pytest.mark.asyncio
async def test_smart_tool_explicit_path_model_sees_data_time(mock_llm, monkeypatch):
    """SmartDataAnalysisTool.execute 显式指定表路径：模型确实收到取数时间行。"""
    frame = _big_frame()
    load_calls = []
    _install_db_loader(monkeypatch, frame, load_calls)
    full_meta = _real_db_meta()
    with patch("src.tools.data_analysis.analysis_agent.fetch_table_metadata_from_db",
               return_value=full_meta), \
         patch("src.core.master_agent") as mock_master:
        mock_master.llm = mock_llm
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_tool_call("doc1", "agg1")]),
            _make_llm_response(content="完成。"),
        ]
        tool = SmartDataAnalysisTool()
        result = await tool.execute(
            requirement="按区域统计销售额",
            tables_metadata=[{"table_id": "doc1"}],
            session_id="p2a-smart",
        )
    assert result["success"] is True
    assert load_calls == [TABLE]  # 显式路径开局真实加载一次
    blocks = _table_blocks(_initial_message(mock_llm))
    assert DATA_TIME_LINE_PREFIX in blocks["doc1"]
    tool_result = _model_tool_results(mock_llm)[0]
    assert tool_result["success"] is True


# ============================================================
# P2-2 CSV 状态文件表头改用标准 CSV 解析器
# ============================================================


def _multiline_header_frame():
    """表头单元格含换行 + 混合类型列（Excel 常见形态，设计 §5.13 P2-2）。"""
    return pd.DataFrame({
        "区域\n(大区)": ["华东", "华东", "华东", "华北", "华南"],
        "金额\n(元)": [10, 20, 9, 5, 7],
        "备注": ["正常", 5, None, "退货", 1],
    })


async def _load_xlsx(analyzer, xlsx_path, table_id="t1"):
    return await analyzer.load_table({
        "table_id": table_id, "table_name": "订单",
        "source": {"type": "excel", "file_path": str(xlsx_path)}})


def _agg_sum(analyzer, table_id, region_col, amount_col):
    return analyzer.aggregate(table_id, [region_col], [
        {"column": amount_col, "function": "sum", "alias": "amount_sum"}])


def _huadong_sum(result, region_col):
    row = result[result[region_col] == "华东"]
    return float(row["amount_sum"].iloc[0])


@pytest.mark.asyncio
async def test_multiline_header_csv_engine_aggregate(tmp_path):
    """(a) patch _state_engine 恒返回 csv（模拟没有 pyarrow 的环境）：
    表头含换行的 xlsx 落 CSV 状态文件后 aggregate 按区域求和得到华东 39。"""
    xlsx = tmp_path / "orders.xlsx"
    _multiline_header_frame().to_excel(xlsx, index=False)
    analyzer = DataAnalyzer(session_id="p2a-csv-engine")
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        await _load_xlsx(analyzer, xlsx)
        assert analyzer._tables["t1"].endswith(".csv")
        result = _agg_sum(analyzer, "t1", "区域\n(大区)", "金额\n(元)")
    assert _huadong_sum(result, "区域\n(大区)") == 39
    assert len(result) == 3  # 华东/华北/华南 三个分组


@pytest.mark.asyncio
async def test_multiline_header_parquet_fallback_csv_aggregate(tmp_path):
    """(b) patch DataFrame.to_parquet 抛异常（模拟降级路径）：同样得到华东 39。"""
    xlsx = tmp_path / "orders.xlsx"
    _multiline_header_frame().to_excel(xlsx, index=False)
    analyzer = DataAnalyzer(session_id="p2a-csv-fallback")

    def raise_to_parquet(self, *args, **kwargs):
        raise ValueError("simulated parquet failure")

    with patch.object(pd.DataFrame, "to_parquet", raise_to_parquet):
        await _load_xlsx(analyzer, xlsx)
        assert analyzer._tables["t1"].endswith(".csv")
        result = _agg_sum(analyzer, "t1", "区域\n(大区)", "金额\n(元)")
    assert _huadong_sum(result, "区域\n(大区)") == 39


@pytest.mark.asyncio
async def test_multiline_header_agent_flow_receipt(tmp_path, mock_llm):
    """完整分析链路：CSV 状态文件上 aggregate 的工具回执给出华东 39。"""
    xlsx = tmp_path / "orders.xlsx"
    _multiline_header_frame().to_excel(xlsx, index=False)
    analyzer = DataAnalyzer(session_id="p2a-agent-csv")
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        await _load_xlsx(analyzer, xlsx)
    agent = _lazy_agent(mock_llm, analyzer=analyzer,
                        metas=[{"table_id": "t1", "table_name": "订单",
                                "columns": [{"name": "区域\n(大区)", "data_type": "text"},
                                            {"name": "金额\n(元)", "data_type": "number"}],
                                "source": {"type": "excel", "file_path": str(xlsx)}}],
                        lazy_table_ids=set())
    mock_llm.chat_with_tools.side_effect = [
        _make_llm_response(tool_calls=[_make_tool_call("aggregate", {
            "source": "t1", "group_by": ["区域\n(大区)"],
            "aggregations": [{"column": "金额\n(元)", "function": "sum",
                              "alias": "amount_sum"}],
            "output_var": "agg1"})]),
        _make_llm_response(content="完成。"),
    ]
    await agent.run("各区域合计")
    tool_result = _model_tool_results(mock_llm)[0]
    assert tool_result["success"] is True
    # 本次分析链路实际聚合出的结果：华东 39（工具回执只带列名与行数，不带明细）
    agg_df = analyzer._read_state(analyzer._variables["agg1"])
    assert list(agg_df.columns) == ["区域\n(大区)", "amount_sum"]
    assert float(agg_df.loc[agg_df["区域\n(大区)"] == "华东", "amount_sum"].iloc[0]) == 39


@pytest.mark.asyncio
async def test_multiline_header_positions(tmp_path):
    """只有首列 / 只有中间列表头含换行，均按完整列名读取。"""
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        analyzer = DataAnalyzer(session_id="p2a-first-col")
        xlsx = tmp_path / "first.xlsx"
        pd.DataFrame({
            "区域\n(大区)": ["华东", "华北"],
            "金额(元)": [10, 20],
            "备注": ["a", "b"],
        }).to_excel(xlsx, index=False)
        await _load_xlsx(analyzer, xlsx, "t_first")
        result = _agg_sum(analyzer, "t_first", "区域\n(大区)", "金额(元)")
        assert _huadong_sum(result, "区域\n(大区)") == 10

        analyzer2 = DataAnalyzer(session_id="p2a-mid-col")
        xlsx2 = tmp_path / "mid.xlsx"
        pd.DataFrame({
            "区域": ["华东", "华北"],
            "金额\n(元)": [10.5, 20.5],
            "备注": ["a", "b"],
        }).to_excel(xlsx2, index=False)
        await _load_xlsx(analyzer2, xlsx2, "t_mid")
        result2 = _agg_sum(analyzer2, "t_mid", "区域", "金额\n(元)")
        assert float(result2[result2["区域"] == "华东"]["amount_sum"].iloc[0]) == 10.5


@pytest.mark.asyncio
async def test_header_with_comma_and_quotes(tmp_path):
    """列名含英文逗号和双引号：解析器按 CSV 规则还原，不改原始列名。"""
    col = '备注,说明"引号"'
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        analyzer = DataAnalyzer(session_id="p2a-comma-quote")
        xlsx = tmp_path / "quotes.xlsx"
        pd.DataFrame({
            "区域": ["华东", "华北"],
            col: ["x", 1],
        }).to_excel(xlsx, index=False)
        await _load_xlsx(analyzer, xlsx, "t_q")
        cols = analyzer._source_columns("t_q")
        assert cols == ["区域", col]
        df = analyzer.query("t_q", columns=[col], limit=10)
        assert list(df.columns) == [col]


@pytest.mark.asyncio
async def test_utf8_bom_first_column_name_clean(tmp_path):
    """UTF-8 BOM：首列名没有残留 BOM 字符（与写入侧 utf-8-sig 对称）。"""
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        analyzer = DataAnalyzer(session_id="p2a-bom")
        xlsx = tmp_path / "bom.xlsx"
        _multiline_header_frame().to_excel(xlsx, index=False)
        await _load_xlsx(analyzer, xlsx, "t_bom")
        cols = analyzer._source_columns("t_bom")
        assert cols[0] == "区域\n(大区)"
        assert not cols[0].startswith("\ufeff")
        assert cols[1] == "金额\n(元)"


@pytest.mark.asyncio
async def test_all_column_reads_on_multiline_header_table(tmp_path):
    """aggregate / query（指定列）/ merge（按含换行的键列）/ to_table（指定列）正常。"""
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        analyzer = DataAnalyzer(session_id="p2a-ops")
        xlsx = tmp_path / "ops.xlsx"
        _multiline_header_frame().to_excel(xlsx, index=False)
        await _load_xlsx(analyzer, xlsx, "t_left")
        await _load_xlsx(analyzer, xlsx, "t_right")

        result = _agg_sum(analyzer, "t_left", "区域\n(大区)", "金额\n(元)")
        assert _huadong_sum(result, "区域\n(大区)") == 39

        df = analyzer.query("t_left", columns=["区域\n(大区)", "金额\n(元)"], limit=10)
        assert list(df.columns) == ["区域\n(大区)", "金额\n(元)"]
        assert len(df) == 5

        merged = analyzer.merge("t_left", "t_right",
                                left_on="区域\n(大区)", right_on="区域\n(大区)",
                                left_columns=["区域\n(大区)", "金额\n(元)"],
                                right_columns=["区域\n(大区)", "备注"])
        assert "区域\n(大区)" in merged.columns

        table = analyzer.to_table("t_left", columns=["区域\n(大区)", "金额\n(元)"])
        assert table["columns"] == ["区域\n(大区)", "金额\n(元)"]
        assert table["total_count"] == 5


@pytest.mark.asyncio
async def test_plain_csv_and_parquet_unaffected(tmp_path):
    """普通 CSV（表头不含换行）结果不变；parquet 状态文件不受影响。"""
    with patch.object(DataAnalyzer, "_state_engine",
                      staticmethod(lambda: "csv")):
        analyzer = DataAnalyzer(session_id="p2a-plain")
        xlsx = tmp_path / "plain.xlsx"
        pd.DataFrame({
            "region": ["华东", "华东", "华北"],
            "amount": [30.0, 9.0, 5.0],
        }).to_excel(xlsx, index=False)
        await _load_xlsx(analyzer, xlsx, "t_plain")
        result = _agg_sum(analyzer, "t_plain", "region", "amount")
        assert _huadong_sum(result, "region") == 39

    analyzer2 = DataAnalyzer(session_id="p2a-parquet")
    xlsx2 = tmp_path / "pq.xlsx"
    _multiline_header_frame().to_excel(xlsx2, index=False)
    await _load_xlsx(analyzer2, xlsx2, "t_pq")
    assert analyzer2._tables["t_pq"].endswith(".parquet")
    assert analyzer2._source_columns("t_pq") == ["区域\n(大区)", "金额\n(元)", "备注"]
    result2 = _agg_sum(analyzer2, "t_pq", "区域\n(大区)", "金额\n(元)")
    assert _huadong_sum(result2, "区域\n(大区)") == 39


# ============================================================
# P2-3 延迟表首次操作失败后，回执在该表下次成功使用时补发
# ============================================================


def _two_way_loader(analyzer, calls):
    """db_a 按快照缓存登记、db_b 按全量大表登记：两表回执内容可区分。"""
    sampled = _sampled_loader(analyzer, calls, cache=True)
    large = _sampled_loader(analyzer, calls, truncated=False, row_count=12_000)

    async def fake_load_table(meta):
        tid = str(meta.get("table_id", meta.get("doc_id", "")))
        return await large(meta) if tid == "db_b" else await sampled(meta)

    return fake_load_table


class TestLazyReceiptRedelivery:
    """P2-3（§5.13）：首次操作失败不丢回执，该表下次成功使用时补发一次。"""

    @pytest.mark.asyncio
    async def test_cached_table_fail_then_corrected_success(self, mock_llm):
        """缓存表写错列名失败 → 改正后成功：失败结果只有错误信息；成功结果带回执。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _excel_meta_sales()],
                            lazy_table_ids={"db_a"})
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls, cache=True))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
        ]
        await agent.run("各区域合计")
        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a"]  # 物理加载保持一次
        assert tool_results[0]["success"] is False
        assert "分组列不存在" in tool_results[0]["error"]
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[0]
        assert tool_results[1]["success"] is True
        assert tool_results[1]["data_time"] == EXPECTED_DATA_TIME
        assert tool_results[1]["data_from_cache"] is True
        assert tool_results[1]["data_note"].startswith("数据取自缓存快照")

    @pytest.mark.asyncio
    async def test_sampled_table_fail_then_success_full_notes(self, mock_llm):
        """取样表失败后成功：成功结果带可读取样说明、data_scopes、清洗说明。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _excel_meta_sales()],
                            lazy_table_ids={"db_a"})
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls, quality=True))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
        ]
        await agent.run("各区域合计")
        tool_results = _model_tool_results(mock_llm)
        assert tool_results[1]["success"] is True
        assert "仅覆盖已读取" in tool_results[1]["data_scope_note"]
        assert tool_results[1]["data_scopes"][0]["table_id"] == "db_a"
        assert "值级清洗报告" in tool_results[1]["column_quality_note"]

    @pytest.mark.asyncio
    async def test_fail_on_a_then_b_then_redeliver_a(self, mock_llm):
        """表 A 首次使用失败 → 用表 B 成功：B 不带 A 的回执；再用 A 成功时补发。"""
        agent = _lazy_agent(mock_llm)  # db_a/db_b 延迟 + tbl_sales 已加载
        calls = []
        agent.analyzer.load_table = AsyncMock(side_effect=_two_way_loader(agent.analyzer, calls))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_b", "limit": 5,
                                          "output_var": "q1"})]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_a", "limit": 5,
                                          "output_var": "q2"})]),
        ]
        await agent.run("各区域合计")
        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a", "db_b"]  # 物理加载保持一次
        assert tool_results[0]["success"] is False
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[0]
        # B 的成功结果只带 B 自己的全量大表回执，不带 A 的缓存回执
        assert tool_results[1]["success"] is True
        assert "不要用 query 取整表明细" in tool_results[1]["large_table_note"]
        assert "data_from_cache" not in tool_results[1]
        assert "data_note" not in tool_results[1]
        # A 下次成功使用时补发 A 的缓存回执
        assert tool_results[2]["success"] is True
        assert tool_results[2]["data_time"] == EXPECTED_DATA_TIME
        assert tool_results[2]["data_from_cache"] is True
        assert tool_results[2]["data_note"].startswith("数据取自缓存快照")
        # 再成功使用不重复
        assert tool_results[3]["success"] is True
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[3]

    @pytest.mark.asyncio
    async def test_two_failures_then_third_success_delivers_once(self, mock_llm):
        """连续失败两次后第三次成功：补发一次，之后再成功使用不重复。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _excel_meta_sales()],
                            lazy_table_ids={"db_a"})
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls, cache=True))
        bad_col_2 = _make_tool_call("aggregate", {
            "source": "db_a", "group_by": ["region"],
            "aggregations": [{"column": "不存在", "function": "sum", "alias": "x"}],
            "output_var": "agg_bad2"})
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[bad_col_2]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_a", "limit": 5,
                                          "output_var": "q1"})]),
        ]
        await agent.run("各区域合计")
        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a"]
        assert tool_results[0]["success"] is False
        assert tool_results[1]["success"] is False
        assert tool_results[2]["success"] is True
        assert tool_results[2]["data_time"] == EXPECTED_DATA_TIME
        assert tool_results[2]["data_from_cache"] is True
        assert tool_results[3]["success"] is True
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[3]

    @pytest.mark.asyncio
    async def test_scope_propagation_and_conclusion_prefix(self, mock_llm):
        """数据范围传播与结论前缀正常：最终结果有 data_scope_note 且结论以其为前缀。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _excel_meta_sales()],
                            lazy_table_ids={"db_a"})
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
            _make_llm_response(content="各区域合计如上。"),
        ]
        result = await agent.run("各区域合计")
        assert "data_scope_note" in result
        assert "仅覆盖已读取" in result["data_scope_note"]
        assert result["conclusion"].startswith(result["data_scope_note"])
        assert calls == ["db_a"]

    @pytest.mark.asyncio
    async def test_merge_two_lazy_tables_fail_then_each_redelivers(self, mock_llm):
        """merge 同时引用两张延迟表且失败，之后分别单独成功使用：各自补发各自的回执。"""
        agent = _lazy_agent(mock_llm)  # db_a/db_b 延迟
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("merge", {"left_ref": "db_a", "right_ref": "db_b",
                                          "left_on": "region", "right_on": "不存在",
                                          "output_var": "m1"})]),
            _make_llm_response(tool_calls=[
                _make_tool_call("query", {"source": "db_b", "limit": 5,
                                          "output_var": "q1"})]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
        ]
        await agent.run("关联订单与库存")
        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a", "db_b"]  # merge 已把两张表都物理加载
        assert tool_results[0]["success"] is False
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[0]
        # db_b 单独成功：只带 db_b 自己的取样说明（表名「库存」）
        assert tool_results[1]["success"] is True
        assert "库存" in tool_results[1]["data_scope_note"]
        assert "订单" not in tool_results[1]["data_scope_note"]
        assert tool_results[1]["data_scopes"][0]["table_id"] == "db_b"
        # db_a 单独成功：补发 db_a 自己的取样说明（表名「订单」）
        assert tool_results[2]["success"] is True
        assert "订单" in tool_results[2]["data_scope_note"]
        assert "库存" not in tool_results[2]["data_scope_note"]
        assert tool_results[2]["data_scopes"][0]["table_id"] == "db_a"

    @pytest.mark.asyncio
    async def test_self_reference_first_use_scope_note_mentions_once(self, mock_llm):
        """同一张延迟表在一次调用里被引用两次（自关联 merge / 同表 append）：
        data_scopes 1 条，取样说明里表名恰好出现 1 次（回执只并入一次）。"""
        # 自关联：merge(left_ref=right_ref=db_a) 是 db_a 的首次使用
        agent = _lazy_agent(mock_llm)
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("merge", {"left_ref": "db_a", "right_ref": "db_a",
                                          "left_on": "region", "right_on": "region",
                                          "output_var": "m1"})]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("自关联订单")
        merge_result = _model_tool_results(mock_llm)[0]
        assert merge_result["success"] is True
        assert len(merge_result["data_scopes"]) == 1
        assert merge_result["data_scope_note"].count("订单") == 1
        assert calls == ["db_a"]

        # 同表拼接：append(sources=[db_a, db_a]) 是 db_a 的首次使用
        agent2 = _lazy_agent(mock_llm)
        calls2 = []
        agent2.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent2.analyzer, calls2))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[
                _make_tool_call("append", {"sources": ["db_a", "db_a"],
                                           "output_var": "ap1"})]),
            _make_llm_response(content="完成。"),
        ]
        await agent2.run("拼接订单")
        append_result = _model_tool_results(mock_llm)[0]
        assert append_result["success"] is True
        assert len(append_result["data_scopes"]) == 1
        assert append_result["data_scope_note"].count("订单") == 1
        assert calls2 == ["db_a"]

    @pytest.mark.asyncio
    async def test_explicit_load_table_after_failure_delivers_receipt_once(self, mock_llm):
        """首次使用失败后模型显式 load_table：确认并入尚未交付的回执（补可读
        取样说明与清洗说明）并标记已交付；随后的数据方法不再重复带任何回执。"""
        agent = _lazy_agent(mock_llm, metas=[_db_meta_a(), _excel_meta_sales()],
                            lazy_table_ids={"db_a"})
        calls = []
        agent.analyzer.load_table = AsyncMock(
            side_effect=_sampled_loader(agent.analyzer, calls, cache=True, quality=True))
        mock_llm.chat_with_tools.side_effect = [
            _make_llm_response(tool_calls=[_agg_bad_tool_call("db_a")]),
            _make_llm_response(tool_calls=[
                _make_tool_call("load_table", {"table_id": "db_a"})]),
            _make_llm_response(tool_calls=[_agg_tool_call("db_a")]),
            _make_llm_response(content="完成。"),
        ]
        await agent.run("各区域合计")
        tool_results = _model_tool_results(mock_llm)
        assert calls == ["db_a"]  # 物理加载保持一次（已加载确认不再读库）
        # 失败结果不带回执
        assert tool_results[0]["success"] is False
        for key in AGG_RECEIPT_KEYS:
            assert key not in tool_results[0]
        # 显式 load_table 的「已加载」确认：待交付回执并入（已有键不覆盖）
        assert tool_results[1]["success"] is True
        assert tool_results[1]["data_time"] == EXPECTED_DATA_TIME
        assert tool_results[1]["data_from_cache"] is True
        assert tool_results[1]["data_note"].startswith("数据取自缓存快照")
        assert "仅覆盖已读取" in tool_results[1]["data_scope_note"]
        assert "值级清洗报告" in tool_results[1]["column_quality_note"]
        # 随后成功的 aggregate：回执已交付，不再带任何回执键
        assert tool_results[2]["success"] is True
        for key in AGG_RECEIPT_KEYS + ("data_scope_note",):
            assert key not in tool_results[2]
