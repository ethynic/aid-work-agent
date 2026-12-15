"""metadata TEXT 格式兼容单测（2026-12-14 生产事故修复回归）

事故：chat_messages.metadata 为 TEXT（JSON 字符串），Runner 的
HistoryRepository.read_web() 返回原始 str，压缩模块
_format_messages_for_prompt 对 tool 消息调用 meta.get() 抛
AttributeError -> 压缩持续 skipped_due_to_error -> 历史窗口滑动 ->
DeepSeek 前缀缓存失效 -> 积分暴涨 8.41 倍。

覆盖：
- _metadata_dict：JSON 字符串 / dict / None / 非法 JSON / 非对象 JSON / 双编码
- _load_messages：str metadata 统一归一化 + assistant tool_calls 还原
- _format_messages_for_prompt：真实 DB TEXT 格式（str metadata）不抛异常
- HistoryRepository.read_web / read_channel：仓库边界统一解析为 dict
- MessageDB.list_by_session：非法/非对象 metadata 降级 {}，不炸整个列表
- 端到端 compress_session：230+ 条 str metadata 消息（含工具链）压缩成功
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.memory.mid_term import (
    ContextCompressionService,
    SessionMeta,
    _metadata_dict,
)


# ========== _metadata_dict 基础语义 ==========


class TestMetadataDict:
    def test_dict_passthrough(self):
        meta = {"tool_name": "weather"}
        assert _metadata_dict(meta) is meta

    def test_json_string_parsed(self):
        assert _metadata_dict('{"tool_name": "weather"}') == {"tool_name": "weather"}

    def test_invalid_json_returns_empty(self):
        assert _metadata_dict("not-json{") == {}

    def test_non_object_json_returns_empty(self):
        # 数组形态（合法 JSON 但非对象）
        assert _metadata_dict("[]") == {}
        assert _metadata_dict('[1, 2]') == {}

    def test_double_encoded_string_returns_empty(self):
        # 双编码：metadata 存的是 JSON 字符串的字面量再编码
        assert _metadata_dict(json.dumps(json.dumps({"a": 1}))) == {}

    def test_none_and_other_types_return_empty(self):
        assert _metadata_dict(None) == {}
        assert _metadata_dict(123) == {}
        assert _metadata_dict(["x"]) == {}


# ========== _load_messages 归一化 ==========


@pytest.fixture
def service(mid_term_settings, mock_llm_for_summary):
    """挂 mock gateway，防止 fallback 路径打到真实 LLM API"""
    return ContextCompressionService(settings_cfg=mid_term_settings,
                                     llm_gateway=mock_llm_for_summary)


@pytest.mark.asyncio
async def test_load_messages_normalizes_str_metadata(service, monkeypatch):
    """真实 DB 返回的 str metadata（assistant tool_calls + tool 工具名）统一归一化"""
    raw_rows = [
        {"id": 1, "role": "user", "content": "查天气",
         "metadata": json.dumps({"runner_id": "r1"})},
        {"id": 2, "role": "assistant", "content": "调用工具",
         "metadata": json.dumps({"tool_calls": [
             {"id": "call_1", "type": "function",
              "function": {"name": "weather", "arguments": '{"city": "BJ"}'}}]})},
        {"id": 3, "role": "tool", "content": "sunny",
         "metadata": json.dumps({"tool_name": "weather", "tool_call_id": "call_1"})},
        {"id": 4, "role": "assistant", "content": "北京晴天"},
    ]

    class _FakeRepo:
        def load_messages(self, session_id, source_type, limit=10000):
            return [dict(r) for r in raw_rows]

    monkeypatch.setattr(service, "_session_repository", _FakeRepo())
    msgs = await service._load_messages("sess_x", "chat", tenant_id=None)

    assert isinstance(msgs[0]["metadata"], dict)
    # assistant 的 tool_calls 从 metadata 还原到顶层
    assert msgs[1]["tool_calls"][0]["function"]["name"] == "weather"
    assert msgs[1]["metadata"]["tool_calls"][0]["id"] == "call_1"
    # tool 消息 metadata 归一化为 dict（本次事故的直接根因）
    assert msgs[2]["metadata"] == {"tool_name": "weather", "tool_call_id": "call_1"}
    # 缺 metadata 键的消息不注入新键
    assert "metadata" not in msgs[3]


@pytest.mark.asyncio
async def test_load_messages_non_object_json_degrades(service, monkeypatch):
    """非对象 JSON（数组/双编码）降级为空 dict，不抛异常"""

    class _FakeRepo:
        def load_messages(self, session_id, source_type, limit=10000):
            return [
                {"id": 1, "role": "tool", "content": "a", "metadata": "[]"},
                {"id": 2, "role": "tool", "content": "b", "metadata": "bad{"},
            ]

    monkeypatch.setattr(service, "_session_repository", _FakeRepo())
    msgs = await service._load_messages("sess_x", "chat", tenant_id=None)
    assert msgs[0]["metadata"] == {}
    assert msgs[1]["metadata"] == {}


# ========== _format_messages_for_prompt 真实 DB TEXT 格式 ==========


class TestFormatMessagesForPrompt:
    def _service(self, mid_term_settings):
        return ContextCompressionService(settings_cfg=mid_term_settings)

    def test_tool_msg_json_str_metadata(self, mid_term_settings):
        """事故原始场景：tool 消息 metadata 为 JSON 字符串，不再抛 AttributeError"""
        svc = self._service(mid_term_settings)
        messages = [
            {"role": "tool", "content": "sunny",
             "metadata": json.dumps({"tool_name": "weather"})},
        ]
        out = svc._format_messages_for_prompt(messages)
        assert "tool(weather)" in out
        assert "sunny" in out

    def test_tool_msg_invalid_and_non_object_metadata(self, mid_term_settings):
        """非法/非对象/双编码 metadata 降级为 tool 名 'tool'，保留正文"""
        svc = self._service(mid_term_settings)
        messages = [
            {"role": "tool", "content": "a", "metadata": "bad{"},
            {"role": "tool", "content": "b", "metadata": "[]"},
            {"role": "tool", "content": "c", "metadata": json.dumps("str")},
            {"role": "tool", "content": "d"},
        ]
        out = svc._format_messages_for_prompt(messages)
        assert "tool(tool): a" in out
        assert "tool(tool): b" in out
        assert "tool(tool): c" in out
        assert "tool(tool): d" in out

    def test_tool_msg_dict_metadata_still_works(self, mid_term_settings):
        """已解析 dict 形态（channel 仓库路径）行为不变"""
        svc = self._service(mid_term_settings)
        out = svc._format_messages_for_prompt([
            {"role": "tool", "content": "ok", "metadata": {"tool_name": "cp"}},
        ])
        assert "tool(cp)" in out


# ========== HistoryRepository 仓库边界 ==========


@pytest.fixture
def fake_history_db(monkeypatch):
    """mock history_repository 模块的 get_db_connection"""
    mock_cursor = MagicMock()
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        yield mock_conn

    import src.services.agent_runner.runtime.history_repository as hr_mod
    monkeypatch.setattr(hr_mod, "get_db_connection", _ctx)
    return mock_cursor


def _identity(session_kind):
    return SimpleNamespace(
        session_kind=session_kind, session_id="s1", tenant_id="t1",
        user_id="u1", source="chat" if session_kind == "web" else "wecom",
    )


class TestHistoryRepositoryMetadataDecode:
    def test_read_web_decodes_metadata_str(self, fake_history_db):
        """read_web 仓库边界统一解析 metadata 为 dict（本次事故根因边界）"""
        from src.services.agent_runner.runtime.history_repository import HistoryRepository

        fake_history_db.fetchall.return_value = [
            {"id": 2, "role": "assistant", "content": "b",
             "metadata": json.dumps({"tool_calls": [{"id": "c1"}]})},
            {"id": 1, "role": "user", "content": "a", "metadata": None},
        ]
        repo = HistoryRepository(_identity("web"))
        msgs = repo.read_web("s1", limit=100)
        assert msgs[0]["metadata"] == {}
        assert msgs[1]["metadata"] == {"tool_calls": [{"id": "c1"}]}

    def test_read_web_non_object_json_degrades(self, fake_history_db):
        from src.services.agent_runner.runtime.history_repository import HistoryRepository

        fake_history_db.fetchall.return_value = [
            {"id": 1, "role": "tool", "content": "x", "metadata": "[]"},
            {"id": 2, "role": "tool", "content": "y", "metadata": "broken{"},
        ]
        repo = HistoryRepository(_identity("web"))
        msgs = repo.read_web("s1", limit=100)
        assert msgs[0]["metadata"] == {}
        assert msgs[1]["metadata"] == {}

    def test_read_channel_metadata_dict_guaranteed(self, fake_history_db):
        from src.services.agent_runner.runtime.history_repository import HistoryRepository

        fake_history_db.fetchall.return_value = [
            {"id": 1, "role": "tool", "content": "x", "attachments": None,
             "metadata": json.dumps({"tool_call_id": "c1"})},
            {"id": 2, "role": "tool", "content": "y", "attachments": "[]",
             "metadata": "[1,2]"},
        ]
        repo = HistoryRepository(_identity("channel"))
        msgs = repo.read_channel("s1", limit=100)
        assert msgs[0]["metadata"] == {"tool_call_id": "c1"}
        assert msgs[0]["attachments"] == []
        # 非对象 JSON 降级，防止下游 meta.get() 抛 AttributeError
        assert msgs[1]["metadata"] == {}
        assert msgs[1]["attachments"] == []


# ========== MessageDB.list_by_session 容错 ==========


class TestMessageDBListBySessionTolerantMetadata:
    def test_malformed_and_non_object_metadata_degrade(self, monkeypatch):
        """非法/非对象 metadata 降级 {}，不炸整个列表（compression 默认路径可达）"""
        from contextlib import contextmanager

        import src.db.models as models_mod

        mock_cursor = MagicMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        @contextmanager
        def _ctx():
            yield mock_conn

        mock_cursor.fetchall.return_value = [
            {"id": 1, "role": "user", "content": "a", "metadata": "bad{"},
            {"id": 2, "role": "tool", "content": "b", "metadata": "[]"},
            {"id": 3, "role": "user", "content": "c",
             "metadata": json.dumps({"progressMessages": [{"data": "x"}]})},
        ]
        monkeypatch.setattr(models_mod, "get_db_connection", _ctx)
        monkeypatch.setattr(models_mod, "get_cached", lambda *a, **k: None)
        monkeypatch.setattr(models_mod, "set_cached", lambda *a, **k: None)

        msgs = models_mod.MessageDB.list_by_session("s1", limit=10)
        assert msgs[0]["metadata"] == {}
        assert msgs[1]["metadata"] == {}
        # 合法 dict 原语义保留：progressMessages.data -> content 转换仍生效
        assert msgs[2]["metadata"] == {"progressMessages": [{"content": "x"}]}


# ========== 端到端：存量长会话自动恢复压缩（验收场景 2/3） ==========


def _build_long_history_with_str_metadata(count: int):
    """构造真实 DB TEXT 形态的长会话：user / assistant(tool_calls, metadata str) /
    tool(metadata str) / assistant，模拟 read_web 原始返回"""
    msgs = []
    mid = 0
    for i in range(count):
        mid += 1
        msgs.append({"id": mid, "role": "user", "content": f"第{i}轮用户提问 " + "况" * 200,
                     "metadata": json.dumps({"runner_id": "r1"})})
        mid += 1
        msgs.append({"id": mid, "role": "assistant", "content": "查询知识库",
                     "metadata": json.dumps({"tool_calls": [
                         {"id": f"call_{mid}", "type": "function",
                          "function": {"name": "knowledge_base_search",
                                       "arguments": '{"query": "订单"}'}}]})})
        mid += 1
        msgs.append({"id": mid, "role": "tool", "content": f"检索结果{i}：" + "果" * 200,
                     "metadata": json.dumps({"tool_name": "knowledge_base_search",
                                             "tool_call_id": f"call_{mid}"})})
        mid += 1
        msgs.append({"id": mid, "role": "assistant",
                     "content": f"第{i}轮最终回复 " + "答" * 200})
    return msgs


@pytest.mark.asyncio
async def test_compress_session_over_230_str_metadata_messages(
    service, mock_llm_for_summary, fake_db_connection, monkeypatch
):
    """230+ 条未压缩消息（str metadata）修复后继续执行能自动恢复压缩：
    摘要成功生成并持久化，compressed ids 正确收集，fallback=False"""
    mock_conn, mock_cursor = fake_db_connection
    mock_cursor.fetchone.return_value = None  # get_active_by_session -> None
    mock_cursor.fetchall.return_value = []  # persist: 无旧 active summary

    msgs = _build_long_history_with_str_metadata(60)  # 240 条
    assert len(msgs) == 240

    async def _fake_resolve(session_id, source_type):
        return SessionMeta(session_id=session_id, source_type=source_type,
                           tenant_id="t1", user_id="u1", subagent_id=None,
                           context_token_count=0)

    service._resolve_session_meta = _fake_resolve
    service._model_limit_cache = 512_000

    class _FakeRepo:
        def load_messages(self, session_id, source_type, limit=10000):
            return [dict(m) for m in msgs]

    monkeypatch.setattr(service, "_session_repository", _FakeRepo())

    result = await service.compress_session(session_id="sess_legacy", source_type="chat",
                                            force=True)
    assert result is not None
    assert result.fallback_used is False  # 走真实 LLM 摘要路径（gate 通过）
    assert result.compressed_message_count > 100
