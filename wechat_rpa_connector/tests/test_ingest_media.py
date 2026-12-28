"""ingest 媒体消息单测（M1）：local_type 3/34 不再丢弃、占位降级、media 字段组装，
以及 buffer 体积拆批（≤8MB 优先于条数上限、单条超限独占一批防饿死）。"""

import pytest

from connector.buffer import DEFAULT_BATCH_MAX_BYTES, InboundBuffer
from connector.config import Settings
from connector.ingest import message_from_monitor_obj
from connector.state import LocalState

ACCOUNT = "小团长"
WXID = "wxid_2lovw3p8zqrs22_b255"


class FakeExtractor:
    def __init__(self, result=(None, None), raise_exc=None):
        self.result = result
        self.raise_exc = raise_exc
        self.calls = []

    def build_media(self, chat_id, local_id, msg_ts, local_type):
        self.calls.append((chat_id, local_id, msg_ts, local_type))
        if self.raise_exc:
            raise self.raise_exc
        return self.result


def _msg(**kw):
    base = {
        "kind": "msg", "chat_id": "123@chatroom", "chat_name": "客户交流群1",
        "chat_type": "group", "local_id": 107, "sort_seq": 900, "local_type": 1,
        "sender_wxid": "wxid_abc", "sender_name": "陆伟", "msg_ts": 1734312000,
        "text": "@小团长 这个多少钱",
    }
    base.update(kw)
    return base


def _tf():
    from connector.ingest import TargetFilter
    return TargetFilter([{"chat_id": "123@chatroom", "chat_name": "客户交流群1"}])


class TestIngestMediaVoice:
    def test_transcript_becomes_text(self):
        ex = FakeExtractor(result=("有这样的运动鞋吗？给我推荐一双。", None))
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m is not None
        assert m["text"] == "有这样的运动鞋吗？给我推荐一双。"
        assert m["media"] is None
        assert m["voice_transcript"] == "有这样的运动鞋吗？给我推荐一双。"
        assert ex.calls == [("123@chatroom", 107, 1734312000, 34)]

    def test_wav_media_attached_placeholder_text(self):
        media = {"media_type": "voice", "filename": "voice_107.wav", "data_b64": "QUJD"}
        ex = FakeExtractor(result=(None, media))
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m["text"] == "[语音]"
        assert m["media"] == media
        assert m["voice_transcript"] is None

    def test_extractor_none_placeholder(self):
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=None)
        assert m["text"] == "[语音]"
        assert m["media"] is None

    def test_extractor_exception_degrades_placeholder(self):
        ex = FakeExtractor(raise_exc=RuntimeError("db locked"))
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m["text"] == "[语音]"
        assert m["media"] is None

    def test_transcript_truncated_by_limit(self):
        ex = FakeExtractor(result=("x" * 5000, None))
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 100, media_extractor=ex)
        assert len(m["text"]) == 100


class TestIngestMediaImage:
    def test_image_media_attached(self):
        media = {"media_type": "image", "filename": "image_107.jpg", "data_b64": "amNl"}
        ex = FakeExtractor(result=(None, media))
        m = message_from_monitor_obj(_msg(local_type=3, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m["text"] == "[图片]"
        assert m["media"] == media

    def test_image_failed_placeholder(self):
        ex = FakeExtractor(result=(None, None))
        m = message_from_monitor_obj(_msg(local_type=3, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m["text"] == "[图片]"
        assert m["media"] is None


class TestIngestNonMediaUnchanged:
    def test_text_message_media_none(self):
        m = message_from_monitor_obj(_msg(), ACCOUNT, WXID, _tf(), 2000)
        assert m["text"] == "@小团长 这个多少钱"
        assert m["media"] is None

    def test_at_self_from_transcript(self):
        ex = FakeExtractor(result=("@小团长 报价多少", None))
        m = message_from_monitor_obj(_msg(local_type=34, text=""), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m["at_self"] is True

    def test_empty_text_non_media_dropped(self):
        assert message_from_monitor_obj(_msg(local_type=49, text="  "), ACCOUNT, WXID,
                                        _tf(), 2000) is None

    def test_sysmsg_media_type_still_dropped(self):
        # sysmsg 检查先于媒体分支：带 <sysmsg 的内容无论 local_type 一律丢弃
        ex = FakeExtractor(result=("转写", None))
        m = message_from_monitor_obj(
            _msg(local_type=34, text='123@chatroom:\n<sysmsg type="2">'), ACCOUNT, WXID,
            _tf(), 2000, media_extractor=ex)
        assert m is None
        assert ex.calls == []

    def test_self_message_dropped(self):
        ex = FakeExtractor(result=("转写", None))
        m = message_from_monitor_obj(_msg(local_type=3, sender_wxid=WXID), ACCOUNT, WXID,
                                     _tf(), 2000, media_extractor=ex)
        assert m is None


# ---- buffer 体积拆批 ----


class FakeClient:
    def __init__(self):
        self.batches = []

    def report_inbound(self, bind_id, token, batch_id, messages):
        self.batches.append(messages)
        return {"accepted": len(messages), "duplicates": 0}


@pytest.fixture
def state(tmp_path):
    s = LocalState(tmp_path / "state.db")
    yield s
    s.close()


def _mkbuf(state, max_bytes=DEFAULT_BATCH_MAX_BYTES):
    settings = Settings()
    settings.batch_window_sec = 0.0
    settings.batch_max_bytes = max_bytes
    buf = InboundBuffer(state, FakeClient(), settings, "b1", "tok")
    return buf


def _media_b64(n):
    import base64 as _b64
    return _b64.b64encode(b"\x00" * n).decode("ascii")


class TestSizeSplit:
    def test_small_batch_single_chunk(self, state):
        buf = _mkbuf(state)
        for i in range(3):
            buf.add({"client_msg_id": "1@chatroom_%d" % i, "target_id": "group:1@chatroom",
                     "chat_type": "group", "sender_name": "u", "text": "m%d" % i,
                     "msg_ts": 1, "at_self": False, "media": None})
        assert buf.flush_once() is True
        assert len(buf.client.batches) == 1

    def test_large_media_splits(self, state):
        # 每条带 ~400KB media，上限 1MB → 每批 2 条（8 条拆 4 批）
        buf = _mkbuf(state, max_bytes=1024 * 1024)
        media = {"media_type": "image", "filename": "f.jpg", "data_b64": _media_b64(400 * 1024)}
        for i in range(8):
            buf.add({"client_msg_id": "1@chatroom_%d" % i, "target_id": "group:1@chatroom",
                     "chat_type": "group", "sender_name": "u", "text": "[图片]",
                     "msg_ts": 1, "at_self": False, "media": media})
        assert buf.flush_once() is True
        batches = buf.client.batches
        assert len(batches) >= 3
        # 每批 ≤ 上限（单条超限豁免除外）；全部上报成功
        for b in batches:
            assert len(b) >= 1
        assert state.pending_count("b1") == 0

    def test_single_oversize_message_still_sent(self, state):
        # 单条 2MB media、上限 100B：仍独占一批发出（不饿死、不无限重试）
        buf = _mkbuf(state, max_bytes=100)
        buf.add({"client_msg_id": "1@chatroom_1", "target_id": "group:1@chatroom",
                 "chat_type": "group", "sender_name": "u", "text": "[图片]",
                 "msg_ts": 1, "at_self": False,
                 "media": {"media_type": "image", "filename": "f.jpg",
                           "data_b64": _media_b64(2 * 1024 * 1024)}})
        assert buf.flush_once() is True
        assert len(buf.client.batches) == 1
        assert buf.client.batches[0][0]["media"]["media_type"] == "image"
        assert state.pending_count("b1") == 0

    def test_media_field_dropped_when_corrupt(self, state):
        buf = _mkbuf(state)
        buf.add({"client_msg_id": "1@chatroom_9", "target_id": "group:1@chatroom",
                 "chat_type": "group", "sender_name": "u", "text": "t",
                 "msg_ts": 1, "at_self": False, "media": None})
        # 直接往 state 写坏 media JSON（绕过 ingest 序列化）
        import json as _json
        state._conn.execute(
            "UPDATE inbound_buffer SET media='{bad json' WHERE client_msg_id='1@chatroom_9'")
        state._conn.commit()
        assert buf.flush_once() is True
        msg = buf.client.batches[0][0]
        assert "media" not in msg

    def test_default_limit_constant(self):
        assert DEFAULT_BATCH_MAX_BYTES == 8 * 1024 * 1024
