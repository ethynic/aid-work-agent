"""channel_runtime_scope web_c 分支 kf_config 注入单元测试（2026-12-07）

验证 web_c 执行上下文按渠道配置注入：
- lead_assignee_user_id -> kf_config.tenant_user_id（留资归属，存量语义不回归）
- advisor_qr_file_id -> kf_config.employee_qr_file_id（send_advisor_qr 消费键名
  与 wecom_kf 同名同语义；未配置不注入该键）
"""
import json
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

pytestmark = [pytest.mark.unit]


class _FakeCursor:
    """按 execute 次序回放 fetchone 结果（dict 行，模拟 RealDictCursor）"""

    def __init__(self, results):
        self._results = list(results)
        self.rowcount = 1

    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return self._results.pop(0) if self._results else None


def _run_scope(row):
    """驱动 channel_runtime_scope web_c 分支，返回 scope 内的 kf context"""
    import asyncio

    from src.services.agent_runner.channel_context import channel_runtime_scope
    from src.channels.wecom_kf.context import get_kf_context

    connection_factory = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value = _FakeCursor(row["_db_results"])
    connection_factory.return_value = _fake_conn_ctx(conn)
    ctx_holder = {}

    async def _drive():
        async with channel_runtime_scope(row, connection_factory):
            ctx_holder["ctx"] = get_kf_context()

    asyncio.run(_drive())
    return ctx_holder["ctx"]


@contextmanager
def _fake_conn_ctx(conn):
    yield conn


def _make_row(session, config):
    return {
        "source": "web_c",
        "session_id": "tenant_abc_web_c_ext_u1_pre-sales",
        "tenant_id": "tenant_abc",
        "channel_user_id": "ext_u1",
        "client_request_id": "req_1",
        "input": {"text": "你好", "session": {"kind": "channel",
                                             "session_id": "tenant_abc_web_c_ext_u1_pre-sales"},
                  "request_data": {"channel_config_id": "cfg_webc_1"}},
        "channel_chat_id": None,
        "_db_results": [
            # load()：channel_sessions 会话行
            {"session_id": "tenant_abc_web_c_ext_u1_pre-sales", "tenant_id": "tenant_abc",
             "channel_user_id": "ext_u1", "user_id": "u1", "channel_chat_id": None,
             "metadata": json.dumps({"lead_capture": {"lead_id": 1}})},
            # web_c_binding()：tenant_channel_configs 渠道配置行
            {"subagent_type": "main", "config": json.dumps({"enabled": True, **config})},
        ],
    }


class TestWebCRuntimeScopeKfConfig:
    def test_assignee_and_advisor_qr_injected(self):
        row = _make_row(
            session=None,
            config={"lead_assignee_user_id": "emp_001", "advisor_qr_file_id": "file_qr_1"},
        )
        ctx = _run_scope(row)
        assert ctx is not None
        assert ctx["kf_config"] == {"tenant_user_id": "emp_001", "employee_qr_file_id": "file_qr_1"}
        assert ctx["adapter"] is None
        assert ctx["open_kfid"] is None
        assert ctx["kf_config_id"] == "cfg_webc_1"
        assert ctx["lead_capture"] == {"lead_id": 1}

    def test_no_assignee_no_qr_empty_kf_config(self):
        row = _make_row(session=None, config={})
        ctx = _run_scope(row)
        assert ctx["kf_config"] == {}

    def test_only_assignee_configured(self):
        row = _make_row(session=None, config={"lead_assignee_user_id": "emp_001"})
        ctx = _run_scope(row)
        assert ctx["kf_config"] == {"tenant_user_id": "emp_001"}

    def test_only_advisor_qr_configured(self):
        row = _make_row(session=None, config={"advisor_qr_file_id": "file_qr_1"})
        ctx = _run_scope(row)
        assert ctx["kf_config"] == {"employee_qr_file_id": "file_qr_1"}

    def test_blank_advisor_qr_not_injected(self):
        row = _make_row(session=None, config={"advisor_qr_file_id": "  "})
        ctx = _run_scope(row)
        assert "employee_qr_file_id" not in ctx["kf_config"]
