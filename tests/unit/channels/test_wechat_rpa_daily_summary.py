"""wechat_rpa 每日总结单测（简版每日总结，2026-12-25）：
输入渲染/分组/目标过滤/长短路径分析/计费累加/失败落库/通知聚合。"""

import json
from datetime import datetime
from unittest.mock import patch

import pytest

from src.channels.wechat_rpa import daily_summary as ds
from src.core.redis_client import _InMemoryFallback


@pytest.fixture
def fake_redis(monkeypatch):
    f = _InMemoryFallback()

    class FakeClient:
        def make_key(self, prefix, rest=""):
            return "%s:%s" % (prefix, rest) if rest else prefix

        def __getattr__(self, name):
            return getattr(f, name)

    fake = FakeClient()
    monkeypatch.setattr("src.channels.wechat_rpa.daily_summary.redis_client", fake)
    monkeypatch.setattr("src.core.cache_utils.redis_client", fake)
    return fake


def _msg(content, hour=9, minute=30, sender="张三", role="user",
         chat_id="111@chatroom", chat_name="客户群", chat_type="group"):
    return {"role": role, "content": content,
            "metadata": {"chat_id": chat_id, "chat_name": chat_name,
                         "chat_type": chat_type, "sender_name": sender,
                         "sender_wxid": "wx_" + sender, "bind_id": "bind_1"},
            "created_at": datetime(2026, 12, 24, hour, minute)}


def _summary_json(overview="客户咨询了产品价格"):
    return json.dumps({"overview": [overview],
                       "pending_human": [{"detail": "跟进报价", "evidence": [1]}],
                       "anomalies": []}, ensure_ascii=False)


class TestDayWindow:
    def test_day_window_bounds(self):
        start, end = ds._day_window("2026-12-24")
        assert (start.year, start.month, start.day) == (2026, 12, 24)
        assert start.hour == 0 and start.minute == 0
        assert (end - start).days == 1

    def test_default_business_date_yesterday(self):
        from datetime import timedelta
        from zoneinfo import ZoneInfo
        expected = (datetime.now(ZoneInfo("Asia/Shanghai")) - timedelta(days=1)).strftime("%Y-%m-%d")
        assert ds.default_business_date() == expected


class TestGroupAndFilter:
    def test_group_by_target_keeps_order_and_merges_name(self):
        messages = [_msg("你好", 9, 0), _msg("在吗", 9, 5, sender="李四"),
                    _msg("回复内容", 9, 6, role="assistant")]
        groups = ds.group_by_target(messages)
        assert list(groups) == ["111@chatroom"]
        group = groups["111@chatroom"]
        assert group["chat_name"] == "客户群"
        assert group["chat_type"] == "group"
        assert len(group["messages"]) == 3

    def test_group_by_target_drops_missing_chat_id(self):
        msg = _msg("你好")
        msg["metadata"] = {"bind_id": "bind_1"}
        assert ds.group_by_target([msg]) == {}

    def test_filter_by_chat_id(self):
        groups = {"a@chatroom": {"chat_name": "群A", "messages": []},
                  "b@chatroom": {"chat_name": "群B", "messages": []}}
        targets = [{"chat_id": "a@chatroom"}]
        out = ds.filter_configured_targets(targets, groups)
        assert list(out) == ["a@chatroom"]

    def test_filter_by_name_fallback(self):
        groups = {"a@chatroom": {"chat_name": "群A", "messages": []}}
        targets = [{"chat_name": "群A"}]  # 未回填 chat_id
        out = ds.filter_configured_targets(targets, groups)
        assert list(out) == ["a@chatroom"]

    def test_filter_empty_config_returns_empty(self):
        groups = {"a@chatroom": {"chat_name": "群A", "messages": []}}
        assert ds.filter_configured_targets([], groups) == {}
        assert ds.filter_configured_targets(None, groups) == {}


class TestRenderAndChunks:
    def test_render_line_user_and_assistant(self):
        line = ds._render_line(3, _msg("今天发货吗", 14, 5))
        assert line == "[3][14:05] 张三: 今天发货吗"
        line2 = ds._render_line(4, _msg("已发货", 14, 6, role="assistant"))
        assert line2.startswith("[4][14:06] 本人: 已发货")

    def test_build_summary_input_truncation_note(self):
        messages = [_msg("m%d" % i) for i in range(ds.MAX_MESSAGES_PER_GROUP + 10)]
        text = ds.build_summary_input("群", "2026-12-24", messages)
        assert "仅保留最近 %d 条" % ds.MAX_MESSAGES_PER_GROUP in text
        # 截断后只渲染 MAX 条 + 3 行头尾
        assert text.count("\n[") == ds.MAX_MESSAGES_PER_GROUP

    def test_split_chunks_respects_budget_and_global_index(self):
        messages = [_msg("x" * 200, hour=9, minute=i % 60) for i in range(120)]
        chunks = ds._split_chunks(messages)
        assert len(chunks) > 1
        # 全局序号连续：第一块以 [1] 开头，后续块衔接
        first_idx = int(chunks[0][0].split("]")[0][1:])
        second_idx = int(chunks[1][0].split("]")[0][1:])
        assert first_idx == 1 and second_idx == first_idx + len(chunks[0])
        # 每组不超预算（单行本身小于预算的前提下）
        for chunk in chunks:
            assert sum(len(line) for line in chunk) <= ds.CHUNK_CHAR_LIMIT + len(chunk[0])


class TestParseJson:
    def test_parse_summary_plain_and_fenced(self):
        raw = _summary_json()
        parsed = ds._parse_summary_json(raw)
        assert parsed["overview"] == ["客户咨询了产品价格"]
        fenced = "```json\n%s\n```" % raw
        assert ds._parse_summary_json(fenced)["overview"] == ["客户咨询了产品价格"]

    def test_parse_summary_invalid_raises(self):
        with pytest.raises(Exception):
            ds._parse_summary_json("不是 JSON")
        with pytest.raises(Exception):
            ds._parse_summary_json(json.dumps({"no_overview": 1}))

    def test_parse_chunk_json(self):
        parsed = ds._parse_chunk_json(json.dumps(
            {"digest": "a", "items": [{"kind": "event", "detail": "x", "evidence": [1]}]}))
        assert parsed["digest"] == "a" and len(parsed["items"]) == 1


class TestAnalyzeGroup:
    def test_direct_path_single_call_and_usage_acc(self):
        usage_acc = []
        messages = [_msg("hello", minute=i) for i in range(10)]
        with patch.object(ds, "_model_call",
                          new=ds._make_stub_model_call(_summary_json())):
            result = ds._run_analyze(messages, usage_acc)
        assert result["summary"]["overview"] == ["客户咨询了产品价格"]
        assert result["message_count"] == 10
        assert len(usage_acc) == 1 and usage_acc[0]["model"] == "test-model"

    def test_long_path_chunks_then_synthesis(self):
        usage_acc = []
        # 超过 DIRECT_SUMMARY_CHAR_LIMIT 的长日：每条 300 字符 x 60 条
        messages = [_msg("长" * 300, minute=i % 60, sender="s%d" % i)
                    for i in range(60)]
        stub = ds._make_stub_model_call(None)  # 自动按模板回 JSON
        with patch.object(ds, "_model_call", new=stub):
            result = ds._run_analyze(messages, usage_acc)
        assert result["summary"]["overview"]
        # 分组数 >= 2（600x60=36000 字符 > 12000 直接上限，每组预算 8000）
        assert stub.calls["calls"] >= 3  # 至少 分组N + 合成 1
        assert len(usage_acc) == stub.calls["calls"]

    def test_oversize_fails_with_code(self):
        messages = [_msg("长" * 4000, minute=i % 60, sender="s%d" % i)
                    for i in range(20)]  # 80000 字符
        # stub 返回超大 digest 模拟压缩后仍超限
        big_digest = json.dumps({"digest": "x" * (ds.PER_ITEM_CAP + 100), "items": []},
                                ensure_ascii=False)
        stub = ds._make_stub_model_call(None, chunk_payload=big_digest)
        with patch.object(ds, "_model_call", new=stub), \
             pytest.raises(ValueError, match="OVERSIZE"):
            ds._run_analyze(messages, [])


def _stub_model_call(payload=None, chunk_payload=None):
    """构造 _model_call 替身：按 system 模板区分日报/分组输出；记录调用数。"""
    state = {"calls": 0}

    async def _stub(system_prompt, user_input, usage_acc):
        state["calls"] += 1
        usage_acc.append({"usage": {"total_tokens": 10}, "model": "test-model"})
        if system_prompt == ds.CHUNK_SYSTEM_TEMPLATE:
            body = chunk_payload or json.dumps(
                {"digest": "组内摘要%d" % state["calls"], "items": []}, ensure_ascii=False)
            return body
        return payload or _summary_json("合成概览")

    _stub.calls = state
    return _stub


# 测试辅助挂到模块命名空间（供 patch.object 使用）
ds._make_stub_model_call = _stub_model_call


def _run_analyze(messages, usage_acc):
    import asyncio
    return asyncio.new_event_loop().run_until_complete(
        ds.analyze_group("客户群", "2026-12-24", messages, usage_acc))


ds._run_analyze = _run_analyze


class TestBillingAndDigest:
    def test_bill_usage_calls_per_item(self):
        recorded = []
        with patch("src.services.session_record.record_background_llm_usage",
                   lambda *a, **k: recorded.append((a, k))), \
             patch("src.wechat_mp.summarize.extract_usage",
                   lambda u: u or {}):
            ds.bill_usage_calls("t1", "wx_acc", [
                {"usage": {"prompt_tokens": 1}, "model": "m1"},
                {"usage": {"prompt_tokens": 2}, "model": "m2"}])
        assert len(recorded) == 2
        args, kwargs = recorded[0]
        assert kwargs["tenant_id"] == "t1"
        assert kwargs["user_id"] == "wx_acc"
        assert kwargs["source"] == "wechat_rpa_daily_summary"
        assert kwargs["model"] == "m1"

    def test_build_digest_truncates(self):
        items = [{"chat_name": "群%d" % i, "overview": ["概览%d" % i]}
                 for i in range(200)]
        text = ds.build_digest(items)
        assert len(text) <= ds.DIGEST_MAX_CHARS + 1  # 截断加省略号
        assert text.endswith("…")


class TestRunLock:
    def test_lock_nx_and_reentry(self, fake_redis):
        assert ds.acquire_run_lock("2026-12-24") is True
        assert ds.acquire_run_lock("2026-12-24") is False
