"""失败 span 的 error_message 回填（obs_spans.error_message 不再恒为 NULL）

背景（2026-12-14 线上排查 tr_runner_645c73f6757242aa88d362d2a239a0fb）：
trace 带 tool_error 标签、多个 span status=failed，但 obs_spans.error_message
全部为空，错误内容只藏在 output JSON 里，排查需逐个翻 output。
根因：_handle_tool_result 只落 result JSON，trace_persist 落库时 error_message
硬编码 NULL。修复后四条失败路径（tool_result 失败含恢复补记分支、执行中断
关停、LLM 失败补记、on_complete 兜底关停）都回填单行错误摘要。
"""

import json
from unittest.mock import patch

import pytest

from src.core.trace_collector import (
    TraceCollector,
    _extract_error_message,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_persist():
    """on_complete 会调度落库线程，mock 掉避免触发真实 DB 连接"""
    with patch("src.core.trace_persist.schedule_persist"):
        yield


def _collector_with_trace() -> TraceCollector:
    return TraceCollector(
        session_id="sess_test", tenant_id="tenant_test",
        user_id="user_test", input_msg="test",
    )


# ============================================================
# _extract_error_message：提取规则
# ============================================================

class TestExtractErrorMessage:
    def test_prefers_error_field(self):
        assert _extract_error_message(
            {"error": "路径超出允许范围", "error_code": "PATH_DENIED"}
        ) == "路径超出允许范围"

    def test_falls_back_to_error_code(self):
        assert _extract_error_message({"error_code": "ITERATION_LIMIT"}) == "ITERATION_LIMIT"

    def test_falls_back_to_message(self):
        assert _extract_error_message({"message": "boom"}) == "boom"

    def test_multiline_flattened_and_truncated(self):
        long = "line1\nline2\n" + "x" * 1000
        msg = _extract_error_message({"error": long})
        assert msg is not None
        assert "\n" not in msg
        assert "line1 | line2" in msg
        assert len(msg) <= 500

    def test_non_dict_or_empty_returns_none(self):
        assert _extract_error_message("raw string") is None
        assert _extract_error_message({}) is None
        assert _extract_error_message({"error": "  "}) is None
        assert _extract_error_message(None) is None


# ============================================================
# TraceCollector：四条失败路径回填
# ============================================================

class TestToolResultFailureBackfill:
    def test_failed_tool_result_sets_error_message(self):
        collector = _collector_with_trace()
        collector.on_event({
            "type": "tool_start",
            "toolName": "skill_execute",
            "toolArgs": {"command": "python scripts/qy_pipeline.py"},
        })
        collector.on_event({
            "type": "tool_result",
            "toolName": "skill_execute",
            "result": {"success": False, "error": "黄页索引抓取失败 len=0"},
            "success": False,
        })
        span = collector.trace.spans[0]
        assert span.success is False
        assert span.error_message == "黄页索引抓取失败 len=0"

    def test_recovery_branch_without_tool_start_also_backfills(self):
        """断点恢复场景无配对 tool_start，补记 span 同样要带 error_message"""
        collector = _collector_with_trace()
        collector.on_event({
            "type": "tool_result",
            "toolName": "grep",
            "result": {"success": False, "error": "路径超出允许范围: /tmp/bj_search"},
            "success": False,
        })
        assert len(collector.trace.spans) == 1
        span = collector.trace.spans[0]
        assert span.error_message == "路径超出允许范围: /tmp/bj_search"

    def test_success_tool_result_no_error_message(self):
        collector = _collector_with_trace()
        collector.on_event({
            "type": "tool_start",
            "toolName": "write",
            "toolArgs": {"path": "a.txt"},
        })
        collector.on_event({
            "type": "tool_result",
            "toolName": "write",
            "result": {"success": True},
            "success": True,
        })
        span = collector.trace.spans[0]
        assert span.success is True
        assert span.error_message is None


class TestExecutionFailureCloseOut:
    def test_active_spans_closed_with_error_message(self):
        collector = _collector_with_trace()
        collector.on_event({
            "type": "tool_start",
            "toolName": "skill_execute",
            "toolArgs": {},
        })
        # on_execution_error 只回填已知内部错误码，其余统一为 EXECUTION_INTERRUPTED
        collector.on_execution_error(RuntimeError("LOCAL_PHASE_INTENT_CHANGED"))
        span = collector.trace.spans[0]
        assert span.status == "failed"
        assert span.error_message == "LOCAL_PHASE_INTENT_CHANGED"


class TestLLMFailureSpan:
    def test_llm_failure_span_carries_error_message(self):
        collector = _collector_with_trace()
        collector.on_llm_failure({
            "error_code": "PROVIDER_TIMEOUT",
            "duration_ms": 1200,
        })
        span = collector.trace.spans[0]
        assert span.success is False
        assert span.error_message == "PROVIDER_TIMEOUT"


class TestCompleteFallbackCloseOut:
    def test_unclosed_span_gets_error_message(self):
        collector = _collector_with_trace()
        collector.on_event({
            "type": "tool_start",
            "toolName": "skill_execute",
            "toolArgs": {},
        })
        # 未发 tool_result 直接 on_complete（trace 已带失败终态）
        collector.trace.status = "failed"
        collector.on_complete(record_service=None, persist_sync=False)
        span = collector.trace.spans[0]
        assert span.success is False
        assert span.error_message == "execution_stopped: failed"


# ============================================================
# trace_persist：落库写入 error_message（不再硬编码 NULL）
# ============================================================

class TestPersistWritesErrorMessage:
    def test_span_insert_carries_error_message(self):
        """检查 _do_persist 的 INSERT 参数序列含 error_message，且不再硬编码 NULL"""
        import inspect
        from src.core import trace_persist

        src = inspect.getsource(trace_persist._do_persist)
        # VALUES 中 error_message 占位化为 %s，参数序列取自 span 对象
        assert "getattr(span, 'error_message', None)" in src
        # 不再是硬编码 NULL 占位（该 NULL 只服务于 parent_span_id）
        assert src.count("NULL") == 1
