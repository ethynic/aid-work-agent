"""ingest 单测：at_self 解析、目标过滤、消息构造与截断。"""

from connector.ingest import (
    TargetFilter,
    build_client_msg_id,
    build_target_id,
    message_from_monitor_obj,
    parse_at_self,
    parse_monitor_line,
    truncate_text,
)

ACCOUNT = "小团长"
WXID = "wxid_2lovw3p8zqrs22_b255"


class TestAtSelf:
    def test_u2005_suffix(self):
        assert parse_at_self("@小团长 这个多少钱", ACCOUNT) is True

    def test_u2005_mid_text(self):
        assert parse_at_self("看一下@小团长 多少钱", ACCOUNT) is True

    def test_end_of_text(self):
        assert parse_at_self("@小团长", ACCOUNT) is True

    def test_plain_space_compat(self):
        assert parse_at_self("@小团长 这个多少钱", ACCOUNT) is True

    def test_prefix_only_not_at_self(self):
        # 只有前缀相似、后接非空白（如 @小团长酱）不算
        assert parse_at_self("@小团长酱你好", ACCOUNT) is False

    def test_other_name_not_at_self(self):
        assert parse_at_self("@陆伟 这个多少钱", ACCOUNT) is False

    def test_wxid_fallback(self):
        assert parse_at_self("@%s 你好" % WXID, ACCOUNT, WXID) is True

    def test_empty(self):
        assert parse_at_self("", ACCOUNT) is False
        assert parse_at_self("@小团长", "") is False


class TestIds:
    def test_client_msg_id(self):
        assert build_client_msg_id("123@chatroom", 107) == "123@chatroom_107"

    def test_target_id(self):
        assert build_target_id("group", "123@chatroom") == "group:123@chatroom"


class TestTruncate:
    def test_truncate(self):
        assert truncate_text("a" * 3000, 2000) == "a" * 2000

    def test_no_truncate(self):
        assert truncate_text("abc", 2000) == "abc"

    def test_none(self):
        assert truncate_text(None, 100) == ""


class TestTargetFilter:
    TARGETS = [
        {"target_type": "group", "chat_name": "客户交流群1", "chat_id": "123@chatroom"},
        {"target_type": "group", "chat_name": "待回填群", "chat_id": ""},
    ]

    def test_by_chat_id(self):
        tf = TargetFilter(self.TARGETS)
        assert tf.match("123@chatroom", "别的名字") is True
        assert tf.match("999@chatroom", "客户交流群1") is False

    def test_by_name_fallback(self):
        tf = TargetFilter(self.TARGETS)
        assert tf.match("777@chatroom", "待回填群") is True
        assert tf.match("777@chatroom", "无关群") is False

    def test_empty_filter(self):
        assert TargetFilter([]).match("123@chatroom", "任意") is False


def _msg(**kw):
    base = {
        "kind": "msg", "chat_id": "123@chatroom", "chat_name": "客户交流群1",
        "chat_type": "group", "local_id": 107, "sort_seq": 900, "local_type": 1,
        "sender_wxid": "wxid_abc", "sender_name": "陆伟", "msg_ts": 1734312000,
        "text": "@小团长 这个多少钱",
    }
    base.update(kw)
    return base


class TestMessageFromMonitorObj:
    def test_full_message(self):
        tf = TargetFilter([{"chat_id": "123@chatroom", "chat_name": "客户交流群1"}])
        m = message_from_monitor_obj(_msg(), ACCOUNT, WXID, tf, 2000)
        assert m is not None
        assert m["client_msg_id"] == "123@chatroom_107"
        assert m["target_id"] == "group:123@chatroom"
        assert m["at_self"] is True
        assert m["sender_name"] == "陆伟"
        assert m["msg_ts"] == 1734312000

    def test_filter_drop(self):
        tf = TargetFilter([{"chat_id": "other@chatroom", "chat_name": "x"}])
        assert message_from_monitor_obj(_msg(), ACCOUNT, WXID, tf, 2000) is None

    def test_empty_text_drop(self):
        tf = TargetFilter([{"chat_id": "123@chatroom"}])
        assert message_from_monitor_obj(_msg(text="  "), ACCOUNT, WXID, tf, 2000) is None

    def test_non_msg_kind_drop(self):
        tf = TargetFilter([{"chat_id": "123@chatroom"}])
        assert message_from_monitor_obj({"kind": "status"}, ACCOUNT, WXID, tf, 2000) is None

    def test_text_truncated(self):
        tf = TargetFilter([{"chat_id": "123@chatroom"}])
        m = message_from_monitor_obj(_msg(text="x" * 5000), ACCOUNT, WXID, tf, 100)
        assert len(m["text"]) == 100

    def test_direct_chat_type(self):
        tf = TargetFilter([{"chat_id": "wxid_friend", "chat_name": "好友"}])
        m = message_from_monitor_obj(_msg(chat_id="wxid_friend", chat_name="好友",
                                          chat_type="direct"), ACCOUNT, WXID, tf, 2000)
        assert m["chat_type"] == "direct"
        assert m["target_id"] == "direct:wxid_friend"


class TestParseMonitorLine:
    def test_json_line(self):
        obj = parse_monitor_line(b'{"kind": "msg", "text": "hi"}')
        assert obj == {"kind": "msg", "text": "hi"}

    def test_non_json(self):
        assert parse_monitor_line(b"[monitor2] err: x") is None

    def test_bad_json(self):
        assert parse_monitor_line(b'{"kind": truncated') is None


class TestSysmsgDrop:
    """系统通知（sysmsg XML）丢弃——2026-12-25 真机：改群名通知进判定链路白烧判定 LLM"""

    def test_sysmsg_prefix_drop(self):
        tf = TargetFilter([{"chat_id": "123@chatroom", "chat_name": "客户交流群1"}])
        text = '123@chatroom:\n<sysmsg type="sysmsgtemplate">\n\t<sysmsg.newmsg>...</sysmsg.newmsg>'
        assert message_from_monitor_obj(_msg(text=text), ACCOUNT, WXID, tf, 2000) is None

    def test_plain_text_not_dropped(self):
        tf = TargetFilter([{"chat_id": "123@chatroom", "chat_name": "客户交流群1"}])
        # <sysmsg 出现在正文头部之外（超出探测窗口 120 字符）不误杀
        m = message_from_monitor_obj(_msg(text="普通正文" * 60 + "<sysmsg"), ACCOUNT, WXID, tf, 2000)
        assert m is not None
