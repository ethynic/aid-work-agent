"""Runner 分段 trace 详情语义：trace_id 解析与段续接判定。"""

import re
from src.api.monitor import RunnerSegment, _parse_runner_attempt_trace


def test_parse_runner_attempt_trace_matches_runner_segments():
    assert _parse_runner_attempt_trace(
        "tr_runner_9d23349790814145a95e6f767b80b143:1"
    ) == "runner_9d23349790814145a95e6f767b80b143"
    assert _parse_runner_attempt_trace("tr_runner_abc123:12") == "runner_abc123"


def test_parse_runner_attempt_trace_rejects_non_segment_ids():
    # 普通 chat trace：tr_{hex16}，无段号
    assert _parse_runner_attempt_trace("tr_0f46abc012345678") is None
    assert _parse_runner_attempt_trace("") is None
    assert _parse_runner_attempt_trace(None) is None
    # 冒号后非数字（其他命名空间）不算分段
    assert _parse_runner_attempt_trace("tr_runner_x:user") is None


def _attempt_of(trace_id: str) -> int:
    m = re.search(r":(\d+)$", trace_id)
    return int(m.group(1)) if m else 0


def test_newer_segment_filter_matches_frontend_logic():
    """前端横幅只对段号大于当前段的追踪段给跳转按钮。"""
    segments = [
        RunnerSegment(trace_id="tr_runner_x:1", status="waiting", duration_ms=100),
        RunnerSegment(trace_id="tr_runner_x:2", status="waiting", duration_ms=100),
        RunnerSegment(trace_id="tr_runner_x:3", status="completed", duration_ms=100),
    ]
    current = 1
    newer = [s for s in segments if _attempt_of(s.trace_id) > current]
    assert [s.trace_id for s in newer] == ["tr_runner_x:2", "tr_runner_x:3"]
    # 查看最新段（:3）时不再有更新段，横幅仅剩静态文案
    assert [s for s in segments if _attempt_of(s.trace_id) > 3] == []
