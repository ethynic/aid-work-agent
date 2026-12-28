"""media_extract 单测：转写 protobuf 解析、SILK BLOB 提取、wxgf NAL 剥离、
ffmpeg 解码（mock subprocess）、密钥加载（WRCKEY1 平文/加密）、build_media 降级。"""

import base64
import json
import struct
import sys
import time
from unittest.mock import patch

import pytest

from connector import media_extract as me
from connector.keysop import encrypt_file
from connector.media_extract import (
    MediaExtractError,
    MediaExtractor,
    chat_md5_from_chat_id,
    decode_wxgf,
    extract_voice_blob,
    extract_voice_transcript,
    load_db_keys,
    parse_record,
    parse_voice_transcript,
    resolve_wxgf_path,
    silk_to_wav,
    strip_wxgf_header,
    varint,
)

SILK_BLOB = b"\x02#!SILK_V3" + b"\xa1" * 80


@pytest.fixture
def db_root(tmp_path):
    """假 db_storage：message/media_0.db 与 message/message_0.db 盘上存在
    （提取函数有存在性前置检查，页读取由 FakeReader mock）。"""
    d = tmp_path / "db_storage" / "message"
    d.mkdir(parents=True)
    (d / "media_0.db").write_bytes(b"x")
    (d / "message_0.db").write_bytes(b"x")
    return str(tmp_path / "db_storage")


def _pb_varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _pb_bytes(fno, payload):
    return _pb_varint((fno << 3) | 2) + _pb_varint(len(payload)) + payload


def _pb_varint_field(fno, value):
    return _pb_varint((fno << 3) | 0) + _pb_varint(value)


def _make_transcript_ext(text):
    """f5 { f1: varint, f2: text } 结构（M0 附录 A2 实测）。"""
    inner = _pb_varint_field(1, 1) + _pb_bytes(2, text.encode("utf-8"))
    return _pb_bytes(5, inner)


class FakeReader:
    """DbReader 假身：walk_btree 按 canned 数据产出（master + 目标表行）。

    master/rows 为类属性，各用例直接覆写（instance 不再遮蔽）。
    """

    instances = []
    master = [("Msg_abc", 5), ("VoiceInfo", 6)]
    rows = {5: [], 6: []}

    def __init__(self, path, key):
        self.path = path
        self.key = key
        FakeReader.instances.append(self)

    def poll(self):
        return {}, {}

    def walk_btree(self, root, plain, overlay):
        if root == 1:
            for i, (name, rt) in enumerate(self.master, start=1):
                yield ("main", i, ["table", name, "t", rt, 0, 0], None, 1)
            return
        for rowid, vals in self.rows.get(root, []):
            yield ("main", rowid, vals, None, root)


class TestVarintRecord:
    def test_varint_two_bytes(self, ):
        # SQLite varint 为大端 7-bit 分组：150 = [0x81, 0x16]
        assert varint(b"\x81\x16", 0) == (150, 2)

    def test_varint_single(self):
        assert varint(b"\x05", 0) == (5, 1)

    def test_parse_record_text_and_int(self):
        # header: hlen=3, types=[19(text len3), 1(int8)] payload "abc" + b"\x05"
        buf = b"\x03" + _pb_varint(19) + b"\x01" + b"abc" + b"\x05"
        assert parse_record(buf) == ["abc", 5]


class TestVoiceTranscript:
    def test_parse_transcript(self):
        blob = _make_transcript_ext("有这样的运动鞋吗？给我推荐一双。")
        assert parse_voice_transcript(blob) == "有这样的运动鞋吗？给我推荐一双。"

    def test_parse_no_transcript(self):
        blob = _pb_bytes(5, _pb_varint_field(1, 1))  # f5 内无 f2
        assert parse_voice_transcript(blob) == ""

    def test_parse_garbage(self):
        assert parse_voice_transcript(b"\xff\xff\xff") == ""
        assert parse_voice_transcript(None) == ""
        assert parse_voice_transcript("text") == ""

    def test_extract_from_msg_row(self, db_root):
        blob = _make_transcript_ext("转写文本")
        FakeReader.instances = []
        FakeReader.master = [("Msg_abc", 5)]
        FakeReader.rows = {5: [(107, [0] * 14 + [blob])]}
        out = extract_voice_transcript(db_root, b"k" * 32, "abc", 107, reader_cls=FakeReader)
        assert out == "转写文本"

    def test_extract_row_missing(self, db_root):
        FakeReader.instances = []
        FakeReader.master = [("Msg_abc", 5)]
        FakeReader.rows = {5: []}
        assert extract_voice_transcript(db_root, b"k" * 32, "abc", 999,
                                        reader_cls=FakeReader) == ""


class TestVoiceBlob:
    def test_extract_ok(self, db_root):
        FakeReader.instances = []
        FakeReader.master = [("VoiceInfo", 6)]
        FakeReader.rows = {6: [(1, ["chat", 100, 107, 900001, SILK_BLOB])]}
        out = extract_voice_blob(db_root, b"k" * 32, 107, reader_cls=FakeReader)
        assert out == SILK_BLOB

    def test_header_mismatch_returns_none(self, db_root):
        FakeReader.instances = []
        FakeReader.master = [("VoiceInfo", 6)]
        FakeReader.rows = {6: [(1, ["chat", 100, 107, 900001, b"AMR-xx" + b"0" * 80])]}
        assert extract_voice_blob(db_root, b"k" * 32, 107, reader_cls=FakeReader) is None

    def test_no_matching_row(self, db_root):
        FakeReader.instances = []
        FakeReader.master = [("VoiceInfo", 6)]
        FakeReader.rows = {6: [(1, ["chat", 100, 108, 900001, SILK_BLOB])]}
        assert extract_voice_blob(db_root, b"k" * 32, 107, reader_cls=FakeReader) is None

    def test_voice_table_missing(self, db_root):
        FakeReader.instances = []
        FakeReader.master = [("Name2Id", 6)]
        FakeReader.rows = {}
        assert extract_voice_blob(db_root, b"k" * 32, 107, reader_cls=FakeReader) is None

    def test_db_missing_returns_none(self, tmp_path):
        assert extract_voice_blob(str(tmp_path / "nope"), b"k" * 32, 1,
                                  reader_cls=FakeReader) is None


class TestSilkToWav:
    def test_short_data_raises(self):
        with pytest.raises(MediaExtractError):
            silk_to_wav(b"\x02#!SILK_V3" + b"a" * 5)

    def test_pysilk_path(self):
        class FakeSilk:
            @staticmethod
            def decode(data, to_wav=False, sample_rate=16000):
                assert to_wav is False
                assert sample_rate == 16000
                return b"\x01\x02" * 100  # PCM

        with patch.dict(sys.modules, {"pysilk": FakeSilk}):
            out = silk_to_wav(SILK_BLOB)
        assert out[:4] == b"RIFF"
        assert out[8:12] == b"WAVE"

    def test_external_cmd_pcm(self):
        with patch.dict(sys.modules, {"pysilk": None}):
            # decoder_cmd 输出裸 PCM（cat 回显输入），由本模块封 WAV 头
            out = silk_to_wav(SILK_BLOB, decoder_cmd="cat")
        assert out[:4] == b"RIFF"

    def test_external_cmd_wav_passthrough(self, tmp_path):
        import io as _io
        import wave as _wave
        buf = _io.BytesIO()
        with _wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 50)
        wav = buf.getvalue()
        with patch.dict(sys.modules, {"pysilk": None}):
            out = silk_to_wav(SILK_BLOB, decoder_cmd="cat")
            # cat 输出的是 SILK 原文（非 WAV），此处单独验证 WAV 直通逻辑
        assert out != wav  # sanity：cat 路径封的是 PCM WAV
        with patch.dict(sys.modules, {"pysilk": None}), \
                patch.object(me.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = wav
            out2 = silk_to_wav(SILK_BLOB, decoder_cmd="cat")
        assert out2 == wav

    def test_no_decoder_raises(self):
        with patch.dict(sys.modules, {"pysilk": None}), \
                patch.dict("os.environ", {}, clear=False):
            import os
            env_backup = os.environ.pop("WRC_SILK_DECODE_CMD", None)
            try:
                with pytest.raises(MediaExtractError):
                    silk_to_wav(SILK_BLOB)
            finally:
                if env_backup is not None:
                    os.environ["WRC_SILK_DECODE_CMD"] = env_backup


class TestWxgf:
    NAL = b"\x00\x00\x00\x01\x40\x01" + b"\x22" * 30

    def test_strip_header(self):
        data = b"wxgf" + b"\x11" * 7 + self.NAL
        assert strip_wxgf_header(data) == self.NAL

    def test_strip_sps_nal(self):
        data = b"wxgf" + b"\x11" + b"\x00\x00\x00\x01\x42\x01" + b"payload"
        assert strip_wxgf_header(data).startswith(b"\x00\x00\x00\x01\x42\x01")

    def test_strip_no_nal(self):
        assert strip_wxgf_header(b"wxgf" + b"\x11" * 20) is None

    def test_strip_non_wxgf(self):
        assert strip_wxgf_header(b"RIFF0000") is None

    def _fake_proc(self, rc=0, stdout=b""):
        p = patch.object(me.subprocess, "run")
        mocked = p.start()
        proc = mocked.return_value
        proc.returncode = rc
        proc.stdout = stdout
        proc.stderr = b"err"
        return p, mocked

    def test_decode_direct(self):
        p, run_mock = self._fake_proc(stdout=b"jpeg-bytes")
        try:
            out = decode_wxgf(b"wxgf" + self.NAL)
            assert out == b"jpeg-bytes"
            cmd = run_mock.call_args.args[0]
            assert cmd[0] == "ffmpeg"
            assert "-frames:v" in cmd and "1" in cmd
            assert "-q:v" in cmd and "2" in cmd
            assert "scale=min(iw\\,1280):-2" in cmd  # 长边限幅（逗号转义）
        finally:
            p.stop()

    def test_decode_retry_after_strip(self):
        p, run_mock = self._fake_proc()
        try:
            run_mock.return_value.returncode = 1  # 第一次失败
            run_mock.return_value.stdout = b""
            # 第二次成功（side_effect 覆盖 returncode 序列）
            def run_side(cmd, **kw):
                m = run_mock
                if m.call_count >= 2:
                    m.return_value.returncode = 0
                    m.return_value.stdout = b"jpeg-after-strip"
                return m.return_value
            run_mock.side_effect = run_side
            out = decode_wxgf(b"wxgf" + b"\x11" * 7 + self.NAL)
            assert out == b"jpeg-after-strip"
            assert run_mock.call_count == 2
        finally:
            p.stop()

    def test_decode_failure_returns_none(self):
        p, _ = self._fake_proc(rc=1, stdout=b"")
        try:
            assert decode_wxgf(b"wxgf-no-nal") is None
            assert decode_wxgf(b"") is None
        finally:
            p.stop()

    def test_no_max_edge_no_vf(self):
        p, run_mock = self._fake_proc(stdout=b"x")
        try:
            decode_wxgf(b"wxgf" + self.NAL, max_edge=0)
            assert "-vf" not in run_mock.call_args.args[0]
        finally:
            p.stop()


class TestKeys:
    def test_plain_nested_json(self, tmp_path):
        f = tmp_path / "keys.json"
        f.write_text(json.dumps({"databases": {"message/media_0.db": "ab" * 32}}))
        assert load_db_keys(f, "pw") == {"message/media_0.db": "ab" * 32}

    def test_plain_flat_json(self, tmp_path):
        f = tmp_path / "keys.json"
        f.write_text(json.dumps({"message/message_0.db": "cd" * 32}))
        assert load_db_keys(f, "pw") == {"message/message_0.db": "cd" * 32}

    def test_wrckey1_container(self, tmp_path):
        src = tmp_path / "plain.json"
        src.write_text(json.dumps({"message/media_0.db": "ef" * 32}))
        enc = tmp_path / "keys.json.enc"
        encrypt_file(src, enc, "secret-pw")
        assert load_db_keys(enc, "secret-pw") == {"message/media_0.db": "ef" * 32}

    def test_wrckey1_no_passphrase(self, tmp_path):
        src = tmp_path / "plain.json"
        src.write_text("{}")
        enc = tmp_path / "keys.json.enc"
        encrypt_file(src, enc, "secret-pw")
        with patch.dict("os.environ", {}, clear=False):
            import os
            backup = os.environ.pop("WRC_KEYS_PASSPHRASE", None)
            try:
                with pytest.raises(MediaExtractError):
                    load_db_keys(enc)
            finally:
                if backup is not None:
                    os.environ["WRC_KEYS_PASSPHRASE"] = backup


class TestChatMd5:
    def test_md5_of_chat_id(self):
        import hashlib
        assert chat_md5_from_chat_id("123@chatroom") == \
            hashlib.md5("123@chatroom".encode()).hexdigest()

    def test_bare_table_name(self):
        assert chat_md5_from_chat_id("Msg_abc123") == "abc123"

    def test_empty(self):
        import hashlib
        assert chat_md5_from_chat_id("") == hashlib.md5(b"").hexdigest()


class TestResolveWxgfPath:
    def test_path_shape(self):
        ts = 1734312000
        month = time.strftime("%Y-%m", time.localtime(ts))
        p = resolve_wxgf_path("/wxroot", "abc123", 107, ts)
        assert p == "/wxroot/cache/%s/Message/abc123/ImageTemp/107_1734312000_mid_temp_convert" % month

    def test_zero_ts_month_uses_now(self):
        p = resolve_wxgf_path("/wxroot", "abc", 1, 0)
        month = time.strftime("%Y-%m", time.localtime())
        assert "cache/%s/Message" % month in p  # ts=0 月份目录取当前时间


@pytest.fixture
def extractor():
    ex = MediaExtractor("/selkies/wx1/db_storage", "/keys.json",
                        wx_root="/selkies/wx1", reader_cls=FakeReader)
    ex._keys = {"message/message_0.db": "ab" * 32, "message/media_0.db": "cd" * 32}
    return ex


class TestBuildMedia:
    def test_voice_transcript_preferred(self, extractor):
        with patch.object(me, "extract_voice_transcript", return_value="转写文本") as t:
            text, media = extractor.build_media("123@chatroom", 107, 1000, 34)
        assert text == "转写文本"
        assert media is None
        assert t.call_args.args[2] == chat_md5_from_chat_id("123@chatroom")

    def test_voice_wav_media(self, extractor):
        wav = b"RIFFxxxxWAVE" + b"\x00" * 60
        with patch.object(me, "extract_voice_transcript", return_value=""), \
                patch.object(me, "extract_voice_blob", return_value=SILK_BLOB), \
                patch.object(me, "silk_to_wav", return_value=wav):
            text, media = extractor.build_media("123@chatroom", 107, 1000, 34)
        assert text is None
        assert media["media_type"] == "voice"
        assert media["filename"] == "voice_107.wav"
        assert base64.b64decode(media["data_b64"]) == wav

    def test_voice_all_failed_placeholder(self, extractor):
        with patch.object(me, "extract_voice_transcript", return_value=""), \
                patch.object(me, "extract_voice_blob", return_value=None):
            assert extractor.build_media("123@chatroom", 107, 1000, 34) == (None, None)

    def test_voice_wav_oversize_degrades(self, extractor):
        extractor.max_media_bytes = 10
        wav = b"RIFFxxxxWAVE" + b"\x00" * 60
        with patch.object(me, "extract_voice_transcript", return_value=""), \
                patch.object(me, "extract_voice_blob", return_value=SILK_BLOB), \
                patch.object(me, "silk_to_wav", return_value=wav):
            assert extractor.build_media("123@chatroom", 107, 1000, 34) == (None, None)

    def test_image_ok(self, extractor, tmp_path):
        wxgf = tmp_path / "f"
        wxgf.write_bytes(b"wxgf" + b"\x00" * 30)
        with patch.object(me, "resolve_wxgf_path", return_value=str(wxgf)), \
                patch.object(me, "decode_wxgf", return_value=b"jpeg-data") as d:
            text, media = extractor.build_media("Msg_abc", 107, 1734312000, 3)
        assert text is None
        assert media["media_type"] == "image"
        assert media["filename"] == "image_107.jpg"
        assert base64.b64decode(media["data_b64"]) == b"jpeg-data"
        assert d.call_args.kwargs["max_edge"] == extractor.max_image_edge

    def test_image_file_missing(self, extractor, tmp_path):
        with patch.object(me, "resolve_wxgf_path", return_value=str(tmp_path / "nope")):
            assert extractor.build_media("Msg_abc", 107, 1000, 3) == (None, None)

    def test_image_decode_failed(self, extractor, tmp_path):
        wxgf = tmp_path / "f"
        wxgf.write_bytes(b"wxgf123")
        with patch.object(me, "resolve_wxgf_path", return_value=str(wxgf)), \
                patch.object(me, "decode_wxgf", return_value=None):
            assert extractor.build_media("Msg_abc", 107, 1000, 3) == (None, None)

    def test_keys_error_degrades_not_raises(self, extractor):
        def boom(*a, **kw):
            raise MediaExtractError("no key")
        with patch.object(extractor, "_key_for", side_effect=boom):
            # build_media 捕获一切异常降级（fail-closed）
            assert extractor.build_media("123@chatroom", 107, 1000, 34) == (None, None)

    def test_none_local_id(self, extractor):
        assert extractor.build_media("123@chatroom", None, 1000, 34) == (None, None)

    def test_non_media_type(self, extractor):
        assert extractor.build_media("123@chatroom", 107, 1000, 1) == (None, None)


class TestKeysLazy:
    def test_key_load_failure_cached(self, tmp_path):
        missing = tmp_path / "missing.json"
        ex = MediaExtractor("/db", str(missing), reader_cls=FakeReader)
        with pytest.raises(MediaExtractError):
            ex._key_for("message/media_0.db")
        first_err = ex._keys_error
        # 失败缓存：第二次直接复用（不再尝试读盘）
        with pytest.raises(MediaExtractError) as e2:
            ex._key_for("message/media_0.db")
        assert e2.value is first_err


class TestDockerDemux:
    def _demux(self):
        from connector.sender import DockerClipboardOps
        return DockerClipboardOps._demux

    def test_frames(self):
        # stdout 帧两段 + stderr 帧一段（帧头 = 1B 类型 + 3B 填充 + 4B 大端长度）
        def frame(stream, payload):
            return bytes([stream]) + b"\x00\x00\x00" + struct.pack(">I", len(payload)) + payload
        data = frame(1, b"hi") + frame(1, b"!") + frame(2, b"err")
        assert self._demux()(data) == "hi!"

    def test_raw_fallback(self):
        assert self._demux()(b"raw output") == "raw output"
