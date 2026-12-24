"""wechat_rpa 管线单测：token 校验、at_self 短路判定、渲染、敏感词、粗筛、合并窗口。

LLM 判定与回答链路走 mock（单元层不调网关）。
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.channels.wechat_rpa.pipeline import (
    coarse_filter,
    is_sensitive,
    mode_triggered,
    render_reply,
    resolve_chat_id,
    strip_own_mention,
    strip_reply_mention_echo,
    try_acquire_merge_window,
    verify_connector_token,
    _merge_question,
    _parse_judge_content,
)


def _config(token="tok"):
    import hashlib
    return {"connector_token_hash": "sha256:" + hashlib.sha256(token.encode()).hexdigest()}


class TestToken:
    def test_ok(self):
        assert verify_connector_token(_config(), "tok") is True

    def test_wrong(self):
        assert verify_connector_token(_config(), "bad") is False

    def test_missing(self):
        assert verify_connector_token({}, "tok") is False
        assert verify_connector_token(_config(), "") is False


class TestModeTriggered:
    def test_mention_only(self):
        assert mode_triggered("mention_only", True, "group") == (True, "at_self")
        assert mode_triggered("mention_only", False, "group") == (False, "not_at_self")

    def test_all(self):
        assert mode_triggered("all", False, "group") == (True, "mode_all")

    def test_direct_chat(self):
        assert mode_triggered("mention_or_business", False, "direct") == (True, "direct_chat")

    def test_group_no_at_needs_llm(self):
        assert mode_triggered("mention_or_business", False, "group") is None

    def test_group_at_self(self):
        assert mode_triggered("mention_or_business", True, "group") == (True, "at_self")

    def test_invalid_mode_fallback(self):
        assert mode_triggered("bogus", True, "group") == (True, "at_self")


class TestRender:
    def test_group_at_sender(self):
        out = render_reply("篮球鞋 159.9 元", "陆伟", "group")
        assert out.startswith("@陆伟" + chr(0x2005))
        assert chr(0x2005) in out
        assert "159.9" in out

    def test_direct_no_at(self):
        assert render_reply("好的", "陆伟", "direct") == "好的"

    def test_already_at(self):
        assert render_reply("@陆伟 好", "陆伟", "group") == "@陆伟 好"


class TestStripMention:
    """自身 @提及剥离（2026-12-24 真机事故：回复回显 @机器人 导致前缀错乱）。"""

    def test_strip_own_mention_u2005(self):
        # 微信原生形态：@昵称 + U+2005 + 正文
        text = "@小团长" + chr(0x2005) + "你好"
        assert strip_own_mention(text, "小团长") == "你好"

    def test_strip_own_mention_space(self):
        assert strip_own_mention("@小团长 你好", "小团长") == "你好"

    def test_no_own_mention(self):
        assert strip_own_mention("@其他人 你好", "小团长") == "@其他人 你好"
        assert strip_own_mention("你好", "小团长") == "你好"

    def test_empty_account(self):
        assert strip_own_mention("@小团长 你好", "") == "@小团长 你好"

    def test_mention_only(self):
        assert strip_own_mention("@小团长" + chr(0x2005), "小团长") == ""

    def test_strip_reply_echo(self):
        text = "@小团长 您好～我在线"
        assert strip_reply_mention_echo(text, "小团长", "高方") == "您好～我在线"

    def test_strip_reply_echo_sender(self):
        # LLM 直接 @提问者 回显时同样剥离，交给 render_reply 统一补前缀
        text = "@高方 您好～我在线"
        assert strip_reply_mention_echo(text, "小团长", "高方") == "您好～我在线"

    def test_strip_reply_no_echo(self):
        assert strip_reply_mention_echo("您好", "小团长", "高方") == "您好"


class TestMergeQuestionStrip:
    def test_merge_strips_own_mention(self):
        msgs = [
            {"text": "@小团长" + chr(0x2005) + "你好", "metadata": {"sender_name": "高方"}},
            {"text": "在吗", "metadata": {"sender_name": "陆伟"}},
        ]
        out = _merge_question(msgs, "小团长")
        assert "高方: 你好" in out
        assert "陆伟: 在吗" in out
        assert "小团长" not in out

    def test_merge_keeps_raw_without_account(self):
        msgs = [{"text": "@小团长 你好", "metadata": {"sender_name": "高方"}}]
        assert _merge_question(msgs) == "高方: @小团长 你好"


class TestSensitive:
    def test_words(self):
        for w in ("退款", "投诉", "发票", "合同", "报价单"):
            assert is_sensitive("关于%s的问题" % w)

    def test_clean(self):
        assert is_sensitive("篮球鞋多少钱") is False

    def test_tenant_words_override(self):
        from src.channels.wechat_rpa.pipeline import resolve_sensitive_words
        # 租户自定义词表覆盖默认
        words = resolve_sensitive_words({"sensitive_words": ["押金", "换电"]})
        assert is_sensitive("押金什么时候退", words)
        assert is_sensitive("关于退款的问题", words) is False  # 默认词不在自定义表内

    def test_tenant_words_str_form(self):
        from src.channels.wechat_rpa.pipeline import resolve_sensitive_words
        # 字符串形态（手工改库兼容）：中英分隔符均可
        words = resolve_sensitive_words({"sensitive_words": "押金，投诉、违约;发票"})
        assert "押金" in words and "投诉" in words and "违约" in words and "发票" in words

    def test_tenant_words_empty_falls_back_to_default(self):
        from src.channels.wechat_rpa.pipeline import SENSITIVE_WORDS, resolve_sensitive_words
        # 未配置 / 空 / 全空白 → 回落默认词表（fail-closed）
        for cfg in ({}, {"sensitive_words": []}, {"sensitive_words": [" ", ""]},
                    {"sensitive_words": ""}, {"sensitive_words": 123}):
            assert resolve_sensitive_words(cfg) == SENSITIVE_WORDS

    def test_first_hit_returns_matched_word(self):
        from src.channels.wechat_rpa.pipeline import first_sensitive_hit
        assert first_sensitive_hit("我想投诉快递", ("投诉", "发票")) == "投诉"
        assert first_sensitive_hit("正常咨询", ("投诉", "发票")) == ""


class TestCoarseFilter:
    def test_self_message(self):
        assert coarse_filter({"sender_wxid": "wx1", "text": "hi"}, "wx1") == "self_message"

    def test_empty(self):
        assert coarse_filter({"sender_wxid": "wx1", "text": "  "}, "wx0") == "empty_text"

    def test_emoji(self):
        assert coarse_filter({"sender_wxid": "wx1", "text": "😂🤣👍"}, "wx0") == "emoji_only"

    def test_pass(self):
        assert coarse_filter({"sender_wxid": "wx1", "text": "多少钱"}, "wx0") is None


class TestResolveTarget:
    def test_group(self):
        assert resolve_chat_id("group:123@chatroom") == ("group", "123@chatroom")

    def test_direct(self):
        assert resolve_chat_id("direct:wxid_a") == ("direct", "wxid_a")

    def test_no_prefix(self):
        assert resolve_chat_id("123@chatroom") == ("group", "123@chatroom")


class TestParseJudge:
    def test_json(self):
        assert _parse_judge_content('{"triggered": true, "reason": "产品咨询"}') == (True, "产品咨询")

    def test_broken(self):
        assert _parse_judge_content("not json") == (False, "parse_failed")


class TestMergeWindow:
    def test_setnx_once(self, monkeypatch):
        from src.core import cache_utils
        store = {}

        class FakeRedis:
            def make_key(self, prefix, rest):
                return "%s:%s" % (prefix, rest)

            def set_nx(self, key, value, ex=None):
                if key in store:
                    return False
                store[key] = value
                return True

        monkeypatch.setattr("src.channels.wechat_rpa.pipeline.redis_client", FakeRedis())
        assert try_acquire_merge_window("b1", "s1") is True
        assert try_acquire_merge_window("b1", "s1") is False
        assert try_acquire_merge_window("b1", "s2") is True


class TestFetchWindowMessages:
    """合并窗口消息读取：DictCursor dict 行取列名（2026-12-24 真机 KeyError:2 事故回归）。"""

    def _run(self, fetchall):
        from contextlib import contextmanager

        from src.channels.wechat_rpa import pipeline

        class FakeCursor:
            def execute(self, *a, **k):
                pass

            def fetchall(self):
                return fetchall()

        class FakeConn:
            def cursor(self):
                return FakeCursor()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        @contextmanager
        def fake_conn():
            yield FakeConn()

        with patch("src.channels.wechat_rpa.pipeline.get_db_connection", fake_conn):
            return pipeline.fetch_window_messages("s1", 0.0)

    def test_dict_rows(self):
        rows = self._run(lambda: [
            {"message_id": "m1", "content": "你好", "metadata": '{"sender_name": "高方"}',
             "created_at": "2026-12-24 09:00:00"},
            {"message_id": "m2", "content": "在吗", "metadata": None,
             "created_at": "2026-12-24 09:00:05"},
        ])
        assert rows[0]["message_id"] == "m1"
        assert rows[0]["text"] == "你好"
        assert rows[0]["metadata"].get("sender_name") == "高方"
        assert rows[1]["metadata"] == {}

    def test_tuple_rows(self):
        rows = self._run(lambda: [("m1", "你好", '{"a": 1}', "2026-12-24 09:00:00")])
        assert rows[0]["message_id"] == "m1"
        assert rows[0]["metadata"] == {"a": 1}

    def test_broken_meta_json(self):
        rows = self._run(lambda: [("m1", "你好", "not-json", "2026-12-24 09:00:00")])
        assert rows[0]["metadata"] == {}
