"""wechat_rpa 媒体链路单测（M2/M3）：入站 media 解码落盘、语音 ASR/转写/开关、
图片附件、回答链路计费外补不双计、回图收集与入队降级。

LLM/ASR/DB/Redis 全 mock（单元层不调网关不落库）；隔离库 SQL 用例见
tests/integration/test_wechat_rpa_outbound_sql.py。
"""

import base64
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import src.channels.wechat_rpa.pipeline as pipeline
from src.channels.wechat_rpa.pipeline import (
    IMAGE_ATTACHMENT_PLACEHOLDER,
    IMAGE_UNREADABLE_PLACEHOLDER,
    VOICE_ASR_FAIL_PLACEHOLDER,
    _as_question_message,
    _collect_reply_images,
    _merge_question,
    _placeholder_only,
    _prepare_media_inputs,
    answer_session,
    enqueue_outbound,
    get_media_switches,
)
from src.saas.api.wechat_rpa import (
    _decode_media_payload,
    _persist_media_file,
)


# ---- 输入构造 ----

def _bind(**config_extra):
    config = {"account_name": "小团长", "account_wxid": "wxid_a"}
    config.update(config_extra)
    return {"config_id": "bind1", "subagent_type": "sales", "config": config}


def _qm(mid, text, media=None, transcript="", sender="陆伟"):
    return {"message_id": mid, "sender_name": sender, "text": text,
            "media": media or {}, "voice_transcript": transcript}


def _voice_media(path, **extra):
    return {"media_type": "voice", "file_path": path, "file_size": 100,
            "filename": "wrc_voice.wav", "mime_type": "audio/wav", **extra}


def _image_media(path, **extra):
    return {"media_type": "image", "file_path": path, "file_size": 3,
            "filename": "wrc_img.jpg", "mime_type": "image/jpeg",
            "file_id": "file_img1", **extra}


class TestDecodeMediaPayload:
    def test_valid_image(self):
        raw = b"\x89PNG"
        out = _decode_media_payload({"media_type": "image", "filename": "a.png",
                                     "data_b64": base64.b64encode(raw).decode()})
        assert out is not None
        assert out["media_type"] == "image"
        assert out["raw"] == raw
        assert out["filename"] == "a.png"

    def test_oversize_rejected(self, monkeypatch):
        monkeypatch.setattr("src.saas.api.wechat_rpa.MEDIA_MAX_BYTES", 5)
        out = _decode_media_payload(
            {"media_type": "image", "data_b64": base64.b64encode(b"123456").decode()})
        assert out is None

    def test_bad_type_rejected(self):
        assert _decode_media_payload({"media_type": "video", "data_b64": "AAAA"}) is None
        assert _decode_media_payload({"media_type": "", "data_b64": "AAAA"}) is None

    def test_bad_b64_rejected(self):
        assert _decode_media_payload({"media_type": "image", "data_b64": "!!!"}) is None

    def test_empty_bytes_rejected(self):
        assert _decode_media_payload({"media_type": "voice", "data_b64": ""}) is None

    def test_non_dict_rejected(self):
        assert _decode_media_payload("image") is None
        assert _decode_media_payload(None) is None


class TestPersistMediaFile:
    def test_voice_saved_no_registry(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        info = _persist_media_file("t1", "wxid_a", {
            "media_type": "voice", "raw": b"RIFFxxxxWAVE", "filename": "v.wav"})
        assert info["media_type"] == "voice"
        assert "storage/tenants/t1/conversation/wrc_voice_" in info["file_path"]
        assert info["file_path"].endswith(".wav")
        assert info["mime_type"] == "audio/wav"
        assert "file_id" not in info
        with open(info["file_path"], "rb") as f:
            assert f.read() == b"RIFFxxxxWAVE"

    def test_image_registers_file_id(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ref = SimpleNamespace(file_id="file_abc")
        reg = MagicMock()
        reg.register_sync.return_value = ref
        with patch("src.core.image_asset.get_image_registry", return_value=reg):
            info = _persist_media_file("t1", "wxid_a", {
                "media_type": "image", "raw": b"\x89PNG", "filename": "p.png"})
        assert info["file_id"] == "file_abc"
        assert info["file_path"].endswith(".png")
        assert info["mime_type"] == "image/png"
        reg.register_sync.assert_called_once()
        kwargs = reg.register_sync.call_args.kwargs
        assert kwargs["source"] == "user_upload"
        assert kwargs["usage"] == "attachment"
        assert kwargs["tenant_id"] == "t1"

    def test_unknown_ext_fallback(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        info = _persist_media_file("t1", "", {
            "media_type": "image", "raw": b"xx", "filename": "noext"})
        assert info["file_path"].endswith(".jpg")


class TestMediaSwitches:
    def test_defaults(self):
        assert get_media_switches({}) == {"asr_enabled": True,
                                          "image_recognition_enabled": False}

    def test_from_config(self):
        sw = {"asr_enabled": False}
        assert get_media_switches({"media_switches": sw}) is sw

    def test_empty_falls_back(self):
        assert get_media_switches({"media_switches": {}})["asr_enabled"] is True


class TestPlaceholderOnly:
    def test_pure_placeholder(self):
        assert _placeholder_only("[语音]") is True
        assert _placeholder_only("@小团长" + chr(0x2005) + "[图片]") is True

    def test_real_text(self):
        assert _placeholder_only("@小团长" + chr(0x2005) + "这鞋多少钱") is False
        assert _placeholder_only("[语音] 多少钱") is False


class TestPrepareMediaInputs:
    """语音 ASR / 转写直采 / 图片附件 / 开关关闭。"""

    @pytest.fixture(autouse=True)
    def _no_locale_db(self):
        with patch("src.services.locale_resolver.resolve_agent_locale",
                   return_value="zh-CN"):
            yield

    @staticmethod
    def _asr_tool(text=None, success=True):
        tool_instance = MagicMock()
        tool_instance.execute = AsyncMock(return_value={
            "success": success, "text": text or ""})
        return MagicMock(return_value=tool_instance)

    @pytest.mark.asyncio
    async def test_asr_success_short_gets_prefix(self, tmp_path):
        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF....WAVE")
        with patch("src.tools.asr.speech_to_text_tool.SpeechToTextTool",
                   self._asr_tool(text="多少钱")):
            out = await _prepare_media_inputs(
                _bind(), "t1", [_qm("m1", "[语音]", _voice_media(str(f)))])
        assert out["question_override"] == "陆伟: [ASR识别结果] 多少钱"
        assert out["asr_success_ids"] == {"m1"}
        assert out["attachments"] == []
        assert out["disabled_only"] is False

    @pytest.mark.asyncio
    async def test_asr_success_long_no_prefix(self, tmp_path):
        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF....WAVE")
        long_text = "请帮我推荐一双适合跑步的运动鞋，价格五百以内"
        with patch("src.tools.asr.speech_to_text_tool.SpeechToTextTool",
                   self._asr_tool(text=long_text)):
            out = await _prepare_media_inputs(
                _bind(), "t1", [_qm("m1", "[语音]", _voice_media(str(f)))])
        assert long_text in out["question_override"]
        assert "[ASR识别结果]" not in out["question_override"]

    @pytest.mark.asyncio
    async def test_asr_failure_placeholder(self, tmp_path):
        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF....WAVE")
        with patch("src.tools.asr.speech_to_text_tool.SpeechToTextTool",
                   self._asr_tool(success=False)):
            out = await _prepare_media_inputs(
                _bind(), "t1", [_qm("m1", "[语音]", _voice_media(str(f)))])
        assert VOICE_ASR_FAIL_PLACEHOLDER in out["question_override"]
        assert out["asr_success_ids"] == set()

    @pytest.mark.asyncio
    async def test_voice_file_missing_placeholder(self):
        out = await _prepare_media_inputs(
            _bind(), "t1", [_qm("m1", "[语音]", _voice_media("/nonexistent/v.wav"))])
        assert "语音消息" in out["question_override"]
        assert out["asr_success_ids"] == set()

    @pytest.mark.asyncio
    async def test_transcript_adopted_no_asr(self):
        """微信自带转写直采：跳过 ASR、不计费（asr_success_ids 为空）。"""
        tool_cls = MagicMock(side_effect=AssertionError("不应调用 ASR"))
        with patch("src.tools.asr.speech_to_text_tool.SpeechToTextTool", tool_cls):
            out = await _prepare_media_inputs(
                _bind(), "t1",
                [_qm("m1", "[语音]", _voice_media("/nonexistent/x.wav"),
                     transcript="有这样的运动鞋吗")])
        assert out["question_override"] == "陆伟: 有这样的运动鞋吗"
        assert out["asr_success_ids"] == set()

    @pytest.mark.asyncio
    async def test_asr_disabled_fixed_text(self):
        """ASR 开关关闭：不调 ASR、收集固定话术、纯占位 → disabled_only。"""
        tool_cls = MagicMock(side_effect=AssertionError("不应调用 ASR"))
        with patch("src.tools.asr.speech_to_text_tool.SpeechToTextTool", tool_cls):
            out = await _prepare_media_inputs(
                _bind(media_switches={"asr_enabled": False}), "t1",
                [_qm("m1", "[语音]", _voice_media("/nonexistent/v.wav"))])
        assert len(out["disabled_texts"]) == 1
        assert "语音" in out["disabled_texts"][0]
        assert out["disabled_only"] is True
        assert out["asr_success_ids"] == set()

    @pytest.mark.asyncio
    async def test_image_enabled_builds_attachment(self, tmp_path):
        f = tmp_path / "p.jpg"
        f.write_bytes(b"\xff\xd8\xff\xe0fake")
        out = await _prepare_media_inputs(
            _bind(media_switches={"image_recognition_enabled": True}), "t1",
            [_qm("m1", "[图片]", _image_media(str(f)))])
        assert len(out["attachments"]) == 1
        att = out["attachments"][0]
        assert att["type"] == "image"
        assert att["mime_type"] == "image/jpeg"
        assert base64.b64decode(att["content"]) == b"\xff\xd8\xff\xe0fake"
        assert IMAGE_ATTACHMENT_PLACEHOLDER in out["question_override"]
        assert out["disabled_only"] is False

    @pytest.mark.asyncio
    async def test_image_disabled_fixed_text(self):
        out = await _prepare_media_inputs(
            _bind(media_switches={"image_recognition_enabled": False}), "t1",
            [_qm("m1", "[图片]", _image_media("/nonexistent/x.jpg"))])
        assert len(out["disabled_texts"]) == 1
        assert "图片" in out["disabled_texts"][0]
        assert out["disabled_only"] is True
        assert out["attachments"] == []

    @pytest.mark.asyncio
    async def test_image_disabled_but_real_text_not_disabled_only(self):
        """媒体开关关闭但窗口内有真实文本：不直接回固定话术，正常进 Agent。"""
        out = await _prepare_media_inputs(
            _bind(media_switches={"image_recognition_enabled": False}), "t1",
            [_qm("m1", "[图片]", _image_media("/nonexistent/x.jpg")),
             _qm("m2", "这鞋多少钱")])
        assert out["disabled_only"] is False
        assert out["attachments"] == []

    @pytest.mark.asyncio
    async def test_image_file_missing_unreadable_placeholder(self):
        out = await _prepare_media_inputs(
            _bind(media_switches={"image_recognition_enabled": True}), "t1",
            [_qm("m1", "[图片]", _image_media("/nonexistent/g.jpg"))])
        assert IMAGE_UNREADABLE_PLACEHOLDER in out["question_override"]
        assert out["attachments"] == []

    @pytest.mark.asyncio
    async def test_no_media_passthrough(self):
        out = await _prepare_media_inputs(_bind(), "t1", [_qm("m1", "你好")])
        assert out["question_override"] is None
        assert out["attachments"] == []
        assert out["disabled_texts"] == []


# ---- answer_session 集成（mock 全外部依赖）----

def _make_record_service(order=None):
    rs = MagicMock()
    rs.skip_save = False
    if order is not None:
        rs.add_asr_usage.side_effect = \
            lambda calls=1: order.append("add_asr_usage:%d" % calls)
    return rs


def _patch_answer_env(agent_instance, record_service, srm):
    """answer_session 全外部依赖 mock（Agent/计费/风控/出站/落库）。

    返回 (patches, mocks)：mocks["enqueue"] 供出站断言。
    """
    agent_cls = MagicMock(return_value=agent_instance)
    enqueue_mock = MagicMock(return_value=501)
    patches = [
        patch("src.saas.services.credit_gate.check_tenant_credit_blocked",
              return_value=None),
        patch("src.channels.runner_agent.ChannelRunnerAgent", agent_cls),
        patch("src.services.session_record.SessionRecordManager", srm),
        patch("src.channels.wechat_rpa.rate_limit.check_and_count", return_value=None),
        patch.object(pipeline, "enqueue_outbound", enqueue_mock),
        patch.object(pipeline, "update_messages_metadata", MagicMock()),
        patch.object(pipeline, "write_audit_record", MagicMock()),
        patch.object(pipeline, "_last_sender_name", MagicMock(return_value="陆伟")),
        patch.object(pipeline, "_enqueue_reply_images", AsyncMock()),
        patch.object(pipeline, "get_db_connection", MagicMock()),
    ]
    return patches, {"enqueue": enqueue_mock}


class _AgentInstance:
    def __init__(self, reply="好的，已推荐"):
        self._reply = reply
        self.calls = []

    async def process_message_sync(self, *, user_input, session_id, attachments=None, **kw):
        self.calls.append({"user_input": user_input, "attachments": attachments})
        return self._reply


class TestAnswerSessionMedia:
    """ASR 计费外补不双计（billing_audit §3.3/§4.4）+ 开关关闭固定话术。"""

    @staticmethod
    def _make_srm(record_service, order=None):
        srm = MagicMock()
        if order is not None:
            srm.start_record.side_effect = \
                lambda **kw: order.append("start_record") or record_service
        else:
            srm.start_record.return_value = record_service
        return srm

    @pytest.mark.asyncio
    async def test_asr_success_billed_once_after_start_record(self, tmp_path):
        """ASR 成功：start_record 之后外补 add_asr_usage(calls=1)，不双计；
        语音附件不传 Agent，问题文本用 ASR 结果。"""
        import contextlib

        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF....WAVE")   # 真实存在：读文件阶段须通过才会调 ASR
        order = []
        agent = _AgentInstance()
        rs = _make_record_service(order)
        srm = self._make_srm(rs, order)
        patches, mocks = _patch_answer_env(agent, rs, srm)
        qm = _qm("m1", "[语音]", _voice_media(str(f)))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(patch(
                "src.tools.asr.speech_to_text_tool.SpeechToTextTool",
                TestPrepareMediaInputs._asr_tool(text="多少钱")))
            await answer_session(
                _bind(), "sess1", "t1", "1@chatroom", "group", "[语音]",
                ["m1"], source_client_msg_id="c1", question_messages=[qm])
        assert order == ["start_record", "add_asr_usage:1"]
        # 语音识别成功：附件不传 Agent（ASR 结果已进问题文本）
        assert agent.calls[0]["attachments"] is None
        assert "[ASR识别结果] 多少钱" in agent.calls[0]["user_input"]

    @pytest.mark.asyncio
    async def test_transcript_path_not_billed(self):
        """微信自带转写直采：无 ASR 调用不计费，转写文本直接进问题。"""
        import contextlib

        agent = _AgentInstance()
        rs = _make_record_service()
        srm = self._make_srm(rs)
        patches, mocks = _patch_answer_env(agent, rs, srm)
        qm = _qm("m1", "[语音]", _voice_media("/nonexistent.wav"),
                 transcript="有这样的运动鞋吗")
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            await answer_session(
                _bind(), "sess1", "t1", "1@chatroom", "group", "[语音]",
                ["m1"], source_client_msg_id="c1", question_messages=[qm])
        rs.add_asr_usage.assert_not_called()
        assert "有这样的运动鞋吗" in agent.calls[0]["user_input"]

    @pytest.mark.asyncio
    async def test_image_attachment_passed_to_agent(self, tmp_path):
        import contextlib

        agent = _AgentInstance()
        rs = _make_record_service()
        srm = self._make_srm(rs)
        patches, mocks = _patch_answer_env(agent, rs, srm)
        f = tmp_path / "p.jpg"
        f.write_bytes(b"\xff\xd8fake")
        qm = _qm("m1", "[图片]", _image_media(str(f)))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            await answer_session(
                _bind(media_switches={"image_recognition_enabled": True}),
                "sess1", "t1", "1@chatroom", "group", "[图片]",
                ["m1"], source_client_msg_id="c1", question_messages=[qm])
        rs.add_asr_usage.assert_not_called()
        atts = agent.calls[0]["attachments"]
        assert len(atts) == 1 and atts[0]["type"] == "image"
        assert IMAGE_ATTACHMENT_PLACEHOLDER in agent.calls[0]["user_input"]

    @pytest.mark.asyncio
    async def test_disabled_only_replies_fixed_text_no_agent(self):
        """媒体开关关闭且纯占位：不进 Agent（零消耗），回复 i18n 固定话术。"""
        import contextlib

        agent = _AgentInstance()
        rs = _make_record_service()
        srm = self._make_srm(rs)
        patches, mocks = _patch_answer_env(agent, rs, srm)
        qm = _qm("m1", "[图片]", _image_media("/nonexistent/x.jpg"))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(patch(
                "src.services.locale_resolver.resolve_agent_locale",
                return_value="zh-CN"))
            await answer_session(
                _bind(media_switches={"image_recognition_enabled": False}),
                "sess1", "t1", "1@chatroom", "group", "[图片]",
                ["m1"], source_client_msg_id="c1", question_messages=[qm])
        assert agent.calls == []
        rs.add_asr_usage.assert_not_called()
        enqueue_mock = mocks["enqueue"]
        args, kwargs = enqueue_mock.call_args
        assert "图片" in args[4]  # text 参数为固定话术
        assert kwargs.get("media_type", "text") == "text"


# ---- 回图收集（M3）----

def _resp(images=(), files=()):
    return SimpleNamespace(images=tuple(images), files=tuple(files))


class TestCollectReplyImages:
    @pytest.mark.asyncio
    async def test_image_ref_resolved(self, tmp_path):
        p = tmp_path / "a.png"
        p.write_bytes(b"pngdata")
        ref = {"file_id": "f1", "mime_type": "image/png"}
        with patch("src.channels._image_reply.resolve_image_ref_local_path",
                   AsyncMock(return_value=p)):
            out = await _collect_reply_images(_resp(images=[ref]), "t1")
        assert len(out) == 1
        assert out[0]["path"] == str(p)
        assert out[0]["mime_type"] == "image/png"

    @pytest.mark.asyncio
    async def test_downloadable_image_file(self, tmp_path):
        p = tmp_path / "b.jpg"
        p.write_bytes(b"jpg")
        finfo = {"file_id": "f2", "mime_type": "image/jpeg", "file_name": "b.jpg"}
        with patch("src.channels._image_reply.resolve_downloadable_file_local_path",
                   MagicMock(return_value=str(p))):
            out = await _collect_reply_images(_resp(files=[finfo]), "t1")
        assert len(out) == 1 and out[0]["path"] == str(p)

    @pytest.mark.asyncio
    async def test_non_image_file_skipped(self):
        finfo = {"file_id": "f3", "mime_type": "application/pdf"}
        out = await _collect_reply_images(_resp(files=[finfo]), "t1")
        assert out == []

    @pytest.mark.asyncio
    async def test_oversize_skipped(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pipeline, "MEDIA_OUT_MAX_BYTES", 5)
        p = tmp_path / "big.png"
        p.write_bytes(b"x" * 20)
        ref = {"file_id": "f4", "mime_type": "image/png"}
        with patch("src.channels._image_reply.resolve_image_ref_local_path",
                   AsyncMock(return_value=p)):
            out = await _collect_reply_images(_resp(images=[ref]), "t1")
        assert out == []

    @pytest.mark.asyncio
    async def test_dedupe_by_file_id(self, tmp_path):
        p = tmp_path / "d.png"
        p.write_bytes(b"z")
        ref = {"file_id": "f5", "mime_type": "image/png"}
        finfo = {"file_id": "f5", "mime_type": "image/png"}
        with patch("src.channels._image_reply.resolve_image_ref_local_path",
                   AsyncMock(return_value=p)), \
             patch("src.channels._image_reply.resolve_downloadable_file_local_path",
                   MagicMock(return_value=str(p))):
            out = await _collect_reply_images(
                _resp(images=[ref], files=[finfo]), "t1")
        assert len(out) == 1

    @pytest.mark.asyncio
    async def test_resolve_failure_skipped(self):
        ref = {"file_id": "f6", "mime_type": "image/png"}
        with patch("src.channels._image_reply.resolve_image_ref_local_path",
                   AsyncMock(return_value=None)):
            out = await _collect_reply_images(_resp(images=[ref]), "t1")
        assert out == []

    @pytest.mark.asyncio
    async def test_plain_response_no_images(self):
        out = await _collect_reply_images("纯文本回复", "t1")
        assert out == []


class TestEnqueueOutboundMediaColumns:
    def test_signature_defaults_text(self):
        """不传媒体参数时 media_type 缺省 text（向后兼容）。"""
        sig = inspect.signature(enqueue_outbound)
        assert sig.parameters["media_type"].default == "text"
        assert sig.parameters["media_path"].default is None
        assert sig.parameters["media_b64"].default is None


# ---- question_messages 组装 ----

class TestAsQuestionMessage:
    def test_from_accepted_dict(self):
        msg = {"message_id": "m1", "sender_name": "陆伟", "text": "[语音]",
               "media": {"media_type": "voice"}, "voice_transcript": "你好"}
        qm = _as_question_message(msg)
        assert qm["media"]["media_type"] == "voice"
        assert qm["voice_transcript"] == "你好"

    def test_from_window_row_metadata(self):
        msg = {"message_id": "m2", "text": "[图片]",
               "metadata": {"sender_name": "陆伟",
                            "media": {"media_type": "image", "file_path": "/p"}}}
        qm = _as_question_message(msg)
        assert qm["sender_name"] == "陆伟"
        assert qm["media"]["file_path"] == "/p"


class TestMergeQuestionSenderCompat:
    def test_top_level_sender(self):
        out = _merge_question([{"message_id": "m", "sender_name": "陆伟",
                                "text": "你好"}])
        assert out == "陆伟: 你好"

    def test_metadata_sender(self):
        out = _merge_question([{"message_id": "m", "text": "你好",
                                "metadata": {"sender_name": "陆伟"}}])
        assert out == "陆伟: 你好"


class TestPreJudgmentTranscription:
    """M4 真机修复：合并判定前语音转写——judge 看真实文本，ASR 费用随判定记录。"""

    def _voice_msg(self, mid, file_path=None, transcript=None):
        meta = {}
        if file_path:
            meta["media"] = {"file_path": file_path}
        if transcript:
            meta["voice_transcript"] = transcript
        return {"message_id": mid, "message_type": "voice", "text": "[语音]",
                "metadata": meta}

    @pytest.mark.asyncio
    async def test_asr_before_judge_returns_override_and_calls(self, tmp_path):
        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF")
        with patch.object(pipeline, "_transcribe_voice_file",
                          AsyncMock(return_value=("今天天气怎么样", True))):
            overrides, calls = await pipeline._transcribe_voice_pre_judgment(
                _bind(), [self._voice_msg("m1", str(f))])
        assert calls == 1
        assert overrides["m1"] == "[ASR识别结果] 今天天气怎么样"

    @pytest.mark.asyncio
    async def test_transcript_direct_no_asr(self):
        with patch.object(pipeline, "_transcribe_voice_file", AsyncMock()) as m:
            overrides, calls = await pipeline._transcribe_voice_pre_judgment(
                _bind(), [self._voice_msg("m1", transcript="直采文本")])
        assert calls == 0
        assert overrides["m1"] == "直采文本"
        m.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_asr_disabled_skips(self, tmp_path):
        f = tmp_path / "v.wav"
        f.write_bytes(b"RIFF")
        bind = _bind()
        bind["config"]["media_switches"] = {"asr_enabled": False}
        with patch.object(pipeline, "_transcribe_voice_file", AsyncMock()) as m:
            overrides, calls = await pipeline._transcribe_voice_pre_judgment(
                bind, [self._voice_msg("m1", str(f))])
        assert calls == 0 and overrides == {}
        m.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_answer_path_reuses_pre_transcribed_text(self, tmp_path):
        """回答路径直采 voice_text：不二次 ASR、asr_success_ids 不含该消息（不双计）。"""
        out = await _prepare_media_inputs(
            _bind(), "t1", [{"message_id": "m1", "sender_name": "陆伟",
                             "text": "[语音]", "media": {"media_type": "voice"},
                             "voice_transcript": "", "voice_text": "[ASR识别结果] 今天天气怎么样"}])
        assert "今天天气怎么样" in out["question_override"]
        assert out["asr_success_ids"] == set()

    def test_trigger_billing_includes_asr_calls(self):
        """判定前 ASR 次数并入判定记录 credit_cost（调用即计费，billing_audit §3.3）。"""
        created = {}
        with patch("src.db.models.ChatRecordDB") as db, \
             patch("src.services.billing.calculate_credit_cost", return_value=0.02), \
             patch("src.services.billing.calculate_asr_credit_cost",
                   return_value=0.1) as asr_cost:
            db.create.side_effect = lambda **kw: created.update(kw)
            pipeline.record_trigger_billing(
                "t1", "u1", "s1", {"prompt_tokens": 10, "completion_tokens": 5},
                [{"text": "hi"}], asr_calls=2)
        assert asr_cost.called
        assert created["credit_cost"] == pytest.approx(0.12)
