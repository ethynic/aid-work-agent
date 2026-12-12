"""大表取数门禁与并发独立验证（设计 §5.6 / 测试重点 C）。

补独立测试盲区：同一连接器加载串行（不同连接器并行）、大表读取与大表操作
真实互斥、等大表锁期间事件循环心跳、内存整体预检发生在拿到大表锁之后、
首块之后的内存中途退回、加载路径排队超时转表级失败文案。
复用 db_connector 大表单测的假引擎与常量。
"""

import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.services.data_analysis.db_connector import (
    BigTableQueueTimeout,
    DatabaseConnector,
    big_table_slot,
)
from src.tools.data_analysis.data_analyzer import DataAnalyzer, DatabaseTableLoadError

from tests.unit.services.test_db_connector_large_table import (  # noqa: F401
    CONFIG,
    TWO_COLUMNS,
    FakeEngine,
    Script,
    _inspector,
    _probe_frame,
)


pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


@pytest.fixture
def mock_llm():
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    return gateway


def _probe_big():
    return _probe_frame([(i, i * 2) for i in range(1, 10002)])


def _run_load(engine, inspector, probe, config=None, read_sql_hook=None,
              read_sql_query_hook=None, **kwargs):
    """驱动 load_table：替换引擎/反射/read_sql，read_sql 钩子可注计时与睡眠。"""
    read_sql_statements = []

    def fake_read_sql(stmt, conn, *args, **kw):
        read_sql_statements.append(stmt)
        if read_sql_hook is not None:
            read_sql_hook(stmt)
        return probe

    def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
        if read_sql_query_hook is not None:
            read_sql_query_hook(stmt)
        chunks = read_sql_query_chunks.pop(0)
        return iter(chunks)

    read_sql_query_chunks = kwargs.pop("read_sql_query_chunks", [])
    connectors = [
        patch.object(DatabaseConnector, "_create_engine", lambda self, cfg: engine),
        patch("src.services.data_analysis.db_connector.inspect", lambda conn=None: inspector),
        patch("pandas.read_sql", fake_read_sql),
    ]
    if read_sql_query_hook is not None:
        connectors.append(patch("pandas.read_sql_query", fake_read_sql_query))
    connector = DatabaseConnector()
    with _stack(connectors):
        result = connector.load_table(config or CONFIG, "orders", **kwargs)
    return result


class _stack:
    def __init__(self, patchers):
        self.patchers = patchers

    def __enter__(self):
        return [p.__enter__() for p in self.patchers]

    def __exit__(self, *exc):
        for p in reversed(self.patchers):
            p.__exit__(*exc)


def _wait_for_signal(present, description, timeout=10.0, interval=0.005):
    """有界等待另一线程置位的语义信号（上限 10 秒、几毫秒轮询），
    超时即失败——不用固定睡眠假设对方线程已到达某一步。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if present():
            return
        time.sleep(interval)
    raise AssertionError(f"等待信号超时（{timeout}s）：{description}")


# ==================== C1 同一连接器串行 / 不同连接器并行 ====================


class TestConnectorSerialization:
    def _run_two(self, configs, sleep_seconds, expect_overlap):
        """所有补丁包住两个线程整体（避免先完成的线程恢复补丁击中后一个）。
        小表路径每次加载恰好调用一次 read_sql，用统一的钩子记录每次读取的
        起止时间窗，排序后断言窗口重叠与否。"""
        probe = _probe_frame([(1, 2), (3, 4)])
        windows = []
        lock = threading.Lock()

        def hook(stmt, conn, *args, **kwargs):
            start = time.monotonic()
            time.sleep(sleep_seconds)
            end = time.monotonic()
            with lock:
                windows.append((start, end))
            return probe

        patchers = [
            patch.object(DatabaseConnector, "_create_engine",
                         lambda self, cfg: FakeEngine([])),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(list(TWO_COLUMNS), {})),
            patch("pandas.read_sql", hook),
        ]

        def worker(config):
            DatabaseConnector().load_table(config, "orders")

        with _stack(patchers):
            threads = [threading.Thread(target=worker, args=(config,))
                       for config in configs]
            for t in threads:
                t.start()
            for t in threads:
                t.join(15)
        assert len(windows) == len(configs), windows
        ordered = sorted(windows)
        if expect_overlap:
            assert ordered[1][0] < ordered[0][1]
        else:
            assert ordered[1][0] >= ordered[0][1] - 1e-6

    def test_same_connector_loads_serialize(self):
        """同一连接器的两次小表加载串行：第二条的读取不早于第一条结束。"""
        self._run_two([CONFIG, CONFIG], 0.3, expect_overlap=False)

    def test_distinct_connectors_load_concurrently(self):
        """不同连接器（锁键不同）的小表加载互不阻塞：第二条读取在第一条结束前开始。"""
        self._run_two([CONFIG, {**CONFIG, "host": "10.0.0.2"}], 0.4, expect_overlap=True)


# ==================== C2 大表读取与大表操作互斥 / C4 心跳 ====================


def _register_big_var(analyzer):
    analyzer.store_dataframe("big", pd.DataFrame({"a": range(10_001)}))


class TestBigReadOperationMutex:
    @pytest.mark.asyncio
    async def test_big_operation_waits_for_running_big_read(self, mock_llm):
        """大表读取持有大表锁期间，大表操作排队等锁，读取结束后才执行。"""
        from src.tools.data_analysis.analysis_agent import AnalysisAgent

        timeline = {}
        engine = FakeEngine([
            [(-1,)],                                       # 估算未知
        ])
        batch_chunks = [
            [pd.DataFrame({"id": range(1, 8001), "val": range(8001, 16001)})],
            [pd.DataFrame({"id": range(1, 1001), "val": range(1001, 2001)})],
        ]

        def read_hook(stmt):
            timeline["read_start"] = time.monotonic()
            time.sleep(0.4)
            timeline["read_end"] = time.monotonic()

        probe = _probe_big()

        def reader():
            _run_load(
                engine, _inspector(list(TWO_COLUMNS),
                                   {"constrained_columns": ["id"]}), probe,
                cell_limit=10_000_000, batch_rows=8_000,
                read_sql_query_hook=read_hook,
                read_sql_query_chunks=batch_chunks)
            timeline["load_done"] = time.monotonic()

        analyzer = DataAnalyzer(session_id="t3-mutex")
        _register_big_var(analyzer)

        real_agg = analyzer.aggregate

        def slow_agg(**kwargs):
            timeline["op_start"] = time.monotonic()
            time.sleep(0.05)
            return real_agg(**kwargs)

        analyzer.aggregate = slow_agg
        agent = AnalysisAgent(mock_llm, analyzer, "t3-mutex-agent", tables_metadata=[])

        t = threading.Thread(target=reader)
        t.start()
        # 读取钩子进入即已持大表锁：等该信号出现再派发大表操作（不固定睡眠）
        _wait_for_signal(lambda: "read_start" in timeline,
                         "读取线程进入读取钩子（已持大表锁）")
        result, ticks = await _with_heartbeat(
            agent._dispatch_tool(
                "aggregate", {"source": "big", "group_by": ["a"],
                              "aggregations": [{"column": "a", "function": "sum"}]}, 1))
        t.join(10)

        assert result["success"] is True, result.get("error")
        assert "read_end" in timeline and "op_start" in timeline
        # 大表操作等到了读取结束（持锁期间未执行）
        assert timeline["op_start"] >= timeline["read_end"]
        assert timeline["load_done"] <= timeline["op_start"] + 0.05
        assert len(ticks) >= 10  # 等锁期间事件循环心跳正常（C4）


async def _with_heartbeat(coro):
    import asyncio
    ticks = []

    async def heartbeat():
        while True:
            await asyncio.sleep(0.01)
            ticks.append(time.time())

    hb = asyncio.create_task(heartbeat())
    result = await coro
    hb.cancel()
    try:
        await hb
    except asyncio.CancelledError:
        pass
    return result, ticks


# ==================== C3 加载路径排队超时 → 表级失败文案 ====================


class TestLoadPathQueueTimeout:
    @pytest.mark.asyncio
    async def test_big_table_queue_timeout_maps_to_table_class_message(self):
        """加载路径等大表锁超时抛 BigTableQueueTimeout（非连接类）：
        经 DataAnalyzer 转成 DatabaseTableLoadError，最终文案
        「数据表「X」无法读取，暂时无法分析」。"""
        analyzer = DataAnalyzer(session_id="t3-loadtimeout")

        def fake_load_table(self, config, table_name, **kwargs):
            raise BigTableQueueTimeout()

        with patch("src.tools.data_analysis.data_analyzer.get_connector_config",
                   lambda connector_id, tenant_id: {
                       "db_type": "postgresql", "host": "127.0.0.1", "port": 5432,
                       "database_name": "db", "username": "u", "password": ""}), \
             patch.object(DatabaseConnector, "load_table", fake_load_table):
            with pytest.raises(DatabaseTableLoadError) as exc_info:
                await analyzer.load_table({
                    "table_id": "t1", "table_name": "订单表",
                    "source": {"type": "database", "connector_id": "c1",
                               "db_table_name": "orders", "owner_tenant_id": "t"},
                })
        error = exc_info.value
        assert error.connection_failure is False
        assert error.user_message(1) == "数据表「订单表」无法读取，暂时无法分析"


# ==================== C5 内存门禁时序与中途退回 ====================


class FakeGate:
    """内存门禁替身：按序出队判定结果，记录每次调用的值与时间。"""

    def __init__(self, decisions):
        self._decisions = list(decisions)
        self.calls = []
        self.times = []

    def sufficient(self, value_count):
        self.calls.append(value_count)
        self.times.append(time.monotonic())
        return self._decisions.pop(0)


class TestMemoryGateOrdering:
    def test_precheck_happens_after_big_lock(self):
        """内存整体预检发生在拿到大表锁之后：主线程持锁期间预检不发生。"""
        engine = FakeEngine([
            [(5_000,)],  # 估算已知
        ])
        probe = _probe_big()
        gate = FakeGate([False])
        lock_acquired = {}
        release_time = {}

        def holder():
            with big_table_slot(timeout=5):
                lock_acquired["t"] = time.monotonic()
                time.sleep(0.25)
                release_time["t"] = time.monotonic()

        holder_thread = threading.Thread(target=holder)
        holder_thread.start()
        # 等持锁线程确认已拿到大表锁再执行加载（不固定睡眠）
        _wait_for_signal(lambda: "t" in lock_acquired,
                         "持锁线程已进入大表锁")

        read_sql_statements = []

        def fake_read_sql(stmt, conn, *args, **kw):
            read_sql_statements.append(stmt)
            return probe

        connectors = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, cfg: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(list(TWO_COLUMNS),
                                               {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", fake_read_sql),
        ]
        connector = DatabaseConnector()
        with _stack(connectors):
            result = connector.load_table(CONFIG, "orders", cell_limit=10_000_000,
                                          memory_gate=gate)
        holder_thread.join(10)

        assert result.truncated is True
        assert result.fallback_reason == "insufficient_memory"
        # 预检发生在主线程释放大表锁之后（0.25s 持锁期间未调用）
        assert gate.times[0] >= release_time["t"] - 1e-6
        assert engine.connections_opened == 1  # 读取连接未打开

    def test_mid_read_gate_after_first_chunk(self):
        """首块读取放行后，块间复查内存不足 → 读取中途退回 insufficient_memory，
        第二批语句不再发出。"""
        engine = FakeEngine([
            [(-1,)],  # 估算未知：跳过整体预检
        ])
        probe = _probe_big()
        gate = FakeGate([True, False])
        chunks = [
            [pd.DataFrame({"id": range(1, 6001), "val": range(6001, 12001)})],
        ]

        def fake_read_sql_query(stmt, conn, params=None, chunksize=None):
            return iter(chunks.pop(0))

        read_sql_statements = []

        def fake_read_sql(stmt, conn, *args, **kw):
            read_sql_statements.append(stmt)
            return probe

        connectors = [
            patch.object(DatabaseConnector, "_create_engine", lambda self, cfg: engine),
            patch("src.services.data_analysis.db_connector.inspect",
                  lambda conn=None: _inspector(list(TWO_COLUMNS),
                                               {"constrained_columns": ["id"]})),
            patch("pandas.read_sql", fake_read_sql),
            patch("pandas.read_sql_query", fake_read_sql_query),
        ]
        connector = DatabaseConnector()
        with _stack(connectors):
            result = connector.load_table(CONFIG, "orders", cell_limit=10_000_000,
                                          batch_rows=6_000, memory_gate=gate)
        assert result.truncated is True
        assert result.fallback_reason == "insufficient_memory"
        # 批 1 前（6000+0）×2 与块 1 后（6000+10000）×2
        assert gate.calls == [(0 + 6_000) * 2, (6_000 + 10_000) * 2]
        assert len(engine.executed) == 1  # 只有估算，批 2 未发出


# ==================== C 补充：_handle_to_table 导出投影 ====================


class TestHandleToTableExport:
    """导出 Excel 的重读取按 columns 投影（§5.4 C.4）：指定的列全部不存在时
    读全部列，导出仍因 KeyError 失败且预览不受影响（与旧行为一致）。"""

    WIDE = pd.DataFrame({
        "id": [1, 2, 3],
        "region": ["华东", "华北", "华东"],
        "qty": [3, 1, 4],
    })

    def _setup(self, tmp_path, mock_llm):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        analyzer = DataAnalyzer(session_id="t3-export")
        analyzer._tables["w"] = analyzer._write_state(self.WIDE, "t3_export_w")
        analyzer._table_rows["w"] = len(self.WIDE)
        analyzer._table_meta["w"] = {"table_name": "w", "relations": []}
        agent = AnalysisAgent(mock_llm, analyzer, "t3-export-agent", tables_metadata=[])
        return analyzer, agent

    def test_export_projects_requested_columns(self, tmp_path, mock_llm):
        import glob

        analyzer, agent = self._setup(tmp_path, mock_llm)
        result = analyzer.to_table("w", columns=["region", "qty"], max_rows=3)
        out = agent._handle_to_table(
            "export_ok", result, {"source": "w", "columns": ["region", "qty"], "max_rows": 3})
        artifact = agent._artifacts[-1]
        assert artifact["download_path"]
        exported = pd.read_excel(artifact["download_path"])
        assert list(exported.columns) == ["region", "qty"]
        assert len(exported) == 3
        for path in glob.glob(os.path.join(analyzer.chart_output_dir, "export_ok_*.xlsx")):
            os.remove(path)

    def test_export_all_missing_columns_exports_full_table(self, tmp_path, mock_llm):
        """指定的列全部不存在：to_table 预览返回全部列（R1），导出同样导出全部列
        （与旧行为一致——导出列取自 to_table 结果的 columns，重读取回退全量）。"""
        import glob

        analyzer, agent = self._setup(tmp_path, mock_llm)
        result = analyzer.to_table("w", columns=["ghost1", "ghost2"], max_rows=3)
        assert result["columns"] == ["id", "region", "qty"]
        out = agent._handle_to_table(
            "export_all", result, {"source": "w", "columns": ["ghost1", "ghost2"]})
        artifact = agent._artifacts[-1]
        assert artifact["download_path"]
        assert artifact["ready_for_download"] is True
        assert artifact["preview"][0] == ["id", "region", "qty"]
        assert out["preview"][0] == [1, "华东", 3]
        assert out["row_count"] == 3
        exported = pd.read_excel(artifact["download_path"])
        assert list(exported.columns) == ["id", "region", "qty"]
        for path in glob.glob(os.path.join(analyzer.chart_output_dir, "export_all_*.xlsx")):
            os.remove(path)


# ==================== C6 补充：「预加载时」前缀 × 三种退回原因 ====================


class TestPreloadedScopeNotePrefix:
    """开局预加载表的退回说明带「预加载时」前缀，开头句仍按退回原因区分；
    没有 reason 的历史条目按超限文案。"""

    def _agent_with_preloaded_scope(self, mock_llm, reason=None):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        analyzer = DataAnalyzer(session_id="t3-prefix")
        table_id = "tbl_x"
        scope = {"table_id": table_id, "table_name": "订单",
                 "loaded_rows": 10000, "truncated": True}
        if reason is not None:
            scope["reason"] = reason
        analyzer._table_meta[table_id] = {
            "table_name": "订单", "relations": [], "data_scope": scope}
        agent = AnalysisAgent(mock_llm, analyzer, "t3-prefix-agent", tables_metadata=[])
        agent._loaded_table_ids.add(table_id)
        return agent

    @pytest.mark.parametrize("reason,opening", [
        (None, "预加载时数据库读取达到行数上限"),
        ("over_limit", "预加载时数据库读取达到行数上限"),
        ("timeout", "预加载时数据库读取超时"),
        ("insufficient_memory", "预加载时执行环境可用内存不足"),
    ])
    def test_preloaded_note_prefix_by_reason(self, mock_llm, reason, opening):
        agent = self._agent_with_preloaded_scope(mock_llm, reason)
        result = agent._build_result(True, "直接按清单回答", include_preloaded_scope=True)
        note = result["data_scope_note"]
        assert note.startswith(opening), note
        assert "「订单」读取的 10,000 行" in note
        assert note.endswith("无法据此得到全表统计。")

    def test_used_scope_note_has_no_prefix(self, mock_llm):
        """本次运行真实使用过的表：说明不带「预加载时」前缀，开头句按 reason。"""
        agent = self._agent_with_preloaded_scope(mock_llm, "timeout")
        tid = "tbl_x"
        agent._used_data_scopes[tid] = agent.analyzer._table_meta[tid]["data_scope"]
        result = agent._build_result(True, "结论", include_preloaded_scope=True)
        assert result["data_scope_note"].startswith("数据库读取超时")
