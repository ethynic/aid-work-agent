"""write_history 实发形态（wire_user）落库单测 — 2026-12-21 前缀缓存失配修复。

- checkpoint.execution.resources.wire_user（context_assembler 记录）投影进
  主 user 消息 metadata：wire_content / wire_augmentations / wire_injection；
- content 保持原文（展示/审计口径不变）；
- 无 wire_user（旧 checkpoint / 修复前数据）时不写 wire 字段（graceful）。
"""

import copy
from datetime import datetime
from unittest.mock import patch

from src.services.agent_runner.transaction_repository import write_history

TS_PREFIX = "[当前时间: 2026年12月21日 10:40:18, Monday, 今年是2026年]\n\n"


class WriteHistoryCursor:
    def __init__(self, session_row):
        self.session_row, self._next = session_row, session_row

    def execute(self, sql, params=()):
        if "FROM chat_sessions" in sql:
            self._next = self.session_row
        elif "MAX(created_at)" in sql and "FROM chat_messages" in sql:
            self._next = {"latest": None}
        else:
            self._next = {"now": datetime(2026, 12, 21, 10, 45)}

    def fetchone(self):
        return copy.deepcopy(self._next)


def _runner(wire_user=None):
    checkpoint = {"supplemental_inputs": []}
    if wire_user is not None:
        checkpoint["execution"] = {"resources": {"wire_user": wire_user}}
    return {
        "runner_id": "runner_w", "session_id": "sess_w", "session_kind": "web",
        "tenant_id": "tenant_1", "user_id": "u1", "queue_order": 1,
        "source": "chat", "accepted_at": datetime(2026, 12, 21, 10, 40),
        "input": {"text": "目标会话：ws1.xxx", "attachments": []},
        "checkpoint": checkpoint,
    }


def _write(runner):
    captured = {}
    with patch("src.services.agent_runner.transaction_repository.MessageDB.create_batch_in_tx",
               side_effect=lambda _cursor, session_id, normalized: captured.update(
                   session_id=session_id, normalized=normalized)):
        write_history(WriteHistoryCursor({"session_id": "sess_w", "tenant_id": "tenant_1",
                                          "user_id": "u1"}),
                      runner, {"status": "completed", "output": "done", "images": []})
    return captured["normalized"][0]


def test_wire_fields_merged_into_user_metadata():
    user = _write(_runner({
        "content": TS_PREFIX + "目标会话：ws1.xxx",
        "augmentations": ["指令快照", "回复纪律"],
        "injection": "[会话文件清单] ...",
    }))
    assert user["role"] == "user"
    assert user["content"] == "目标会话：ws1.xxx"  # 原文不变
    assert user["metadata"]["wire_content"] == TS_PREFIX + "目标会话：ws1.xxx"
    assert user["metadata"]["wire_augmentations"] == ["指令快照", "回复纪律"]
    assert user["metadata"]["wire_injection"] == "[会话文件清单] ..."


def test_no_wire_user_no_wire_keys():
    user = _write(_runner(None))
    assert user["content"] == "目标会话：ws1.xxx"
    for key in ("wire_content", "wire_augmentations", "wire_injection"):
        assert key not in user["metadata"]


def test_wire_content_equal_to_text_skipped():
    """wire_content 与原文相同（无时间戳前缀的防御场景）不写，省冗余。"""
    user = _write(_runner({"content": "目标会话：ws1.xxx", "augmentations": [], "injection": None}))
    assert "wire_content" not in user["metadata"]


def test_wire_multimodal_content_skipped():
    """多模态 parts（非 str）不写 wire_content；空 augmentations 不写字段。"""
    user = _write(_runner({"content": [{"type": "text", "text": "hi"}],
                           "augmentations": [], "injection": None}))
    assert "wire_content" not in user["metadata"]
    assert "wire_augmentations" not in user["metadata"]
