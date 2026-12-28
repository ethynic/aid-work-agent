"""send_image / 出站媒体分支单测（M1）：docker 剪贴板通道、两段核实、
失败路径（xclip 失败/容器未配置/文件缺失）、_process_one media_type 分流。"""

import base64
import os
import time
from unittest.mock import patch

import pytest

from connector import sender as sender_module
from connector.sender import DockerClipboardOps, OutboundSender, SelkiesDesktop
from connector.state import LocalState


class FakeDockerOps:
    def __init__(self, exec_rc=0, exec_out=""):
        self.exec_rc = exec_rc
        self.exec_out = exec_out
        self.calls = []
        self.removed = []

    def put_file(self, container, local_path, remote_path):
        self.calls.append(("put_file", container, local_path, remote_path))
        self.remote = remote_path

    def exec(self, container, cmd, env=None):
        self.calls.append(("exec", container, cmd, env))
        return self.exec_rc, self.exec_out

    def remove_file(self, container, remote_path):
        self.removed.append((container, remote_path))


class FakeDesktop:
    """文本发送假身（记录调用）。"""

    def __init__(self, status="sent", verified=True):
        self.status = status
        self.verified = verified
        self.text_calls = []
        self.image_calls = []

    def send_text(self, chat_name, text):
        self.text_calls.append((chat_name, text))
        return self.status, self.verified, None if self.status == "sent" else "boom"

    def send_image(self, chat_name, image_path):
        self.image_calls.append((chat_name, image_path))
        self.image_bytes = open(image_path, "rb").read()
        if self.status == "sent":
            return "sent", self.verified, None
        return "failed", False, "paste failed"


class FakeClient:
    def fetch_outbound(self, bind_id, token, cursor=0, limit=5):
        return {"cursor": cursor, "items": []}

    def ack_outbound(self, bind_id, token, results):
        return {"ok": True}


LOOK_INPUT = '[e1] text "群1" [focused]'
LOOK_PASTED = '[e2] image "图片缩略图"\n[e3] button "发送"'
LOOK_SEND = '[e3] button "发送"'
LOOK_CLEARED = '[e1] text "群1"'


def _mk_desktop(looks, docker_ops, container="wechat-selkies-1"):
    d = SelkiesDesktop("https://x", "u", "p", container_name=container,
                       docker_ops=docker_ops)
    it = iter(looks)
    d._look = lambda window=None: next(it)
    d.find_wechat_window = lambda: 10
    d.close_popup_windows = lambda keep: None
    # 测试环境无 httpx：desktop 动作面（click/press/type）打桩并记录
    d.actions = []

    def click(ref):
        d.actions.append(("click", ref))
    d.click = click

    def press(key):
        d.actions.append(("press", key))
    d.press = press
    d.type_text = lambda t: d.actions.append(("type", t))
    return d


class TestImagePastedCheck:
    def test_image_node_hit(self):
        d = SelkiesDesktop("https://x", "u", "p")
        assert d._image_pasted_check('[e1] image "缩略图"') is True
        assert d._image_pasted_check('[e1] button "发送图片"') is True
        assert d._image_pasted_check('[e1] Image "thumb"') is True

    def test_miss(self):
        d = SelkiesDesktop("https://x", "u", "p")
        assert d._image_pasted_check('[e1] text "群1" [focused]\n[e2] button "发送"') is False


class TestSendImage:
    def test_happy_path(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png-bytes")
        docker = FakeDockerOps()
        d = _mk_desktop([LOOK_INPUT, LOOK_INPUT, LOOK_PASTED, LOOK_SEND, LOOK_CLEARED],
                        docker)
        status, verified, error = d.send_image("群1", str(img))
        assert (status, verified, error) == ("sent", True, None)
        # RPA 动作：聚焦输入框 + ctrl+v 粘贴 + 点发送
        assert ("press", "ctrl+v") in d.actions
        assert any(a[0] == "click" and a[1] == "e3" for a in d.actions)
        kinds = [c[0] for c in docker.calls]
        assert kinds == ["put_file", "exec"]
        _, container, cmd, env = docker.calls[1]
        assert container == "wechat-selkies-1"
        assert cmd[0] == "xclip"
        assert "-t" in cmd and "image/png" in cmd
        assert env == ["DISPLAY=:20"]
        assert docker.removed and docker.removed[0][1].startswith("/tmp/wrc_paste_")

    def test_pasted_unverified_still_sends(self, tmp_path):
        """宽松核实：粘贴后树里无图片节点按 unverified 处理，仍尝试发送。"""
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        docker = FakeDockerOps()
        d = _mk_desktop([LOOK_INPUT, LOOK_INPUT, LOOK_INPUT, LOOK_SEND, LOOK_CLEARED],
                        docker)
        status, verified, error = d.send_image("群1", str(img))
        assert status == "sent"
        assert verified is True  # 发送后节点消失 → cleared

    def test_cleared_check_failed_unverified(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        docker = FakeDockerOps()
        # 发送后图片节点仍在（look 序列 5）→ 补发一次（look 6）仍未见清空 → verified=False
        d = _mk_desktop([LOOK_INPUT, LOOK_INPUT, LOOK_PASTED, LOOK_SEND,
                         LOOK_PASTED, LOOK_PASTED], docker)
        status, verified, error = d.send_image("群1", str(img))
        assert status == "sent"
        assert verified is False

    def test_xclip_failure(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        docker = FakeDockerOps(exec_rc=1, exec_out="no display")
        d = _mk_desktop([], docker)
        status, verified, error = d.send_image("群1", str(img))
        assert status == "failed"
        assert "xclip" in error
        assert len(docker.removed) == 1  # finally 清理

    def test_send_button_missing(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        docker = FakeDockerOps()
        d = _mk_desktop([LOOK_INPUT, LOOK_INPUT, LOOK_PASTED, "[e1] text \"群1\""],
                        docker)
        status, verified, error = d.send_image("群1", str(img))
        assert status == "failed"
        assert "send button" in error

    def test_container_not_whitelisted(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        docker = FakeDockerOps()
        d = _mk_desktop([], docker, container="evil-container")
        status, verified, error = d.send_image("群1", str(img))
        assert status == "failed"
        assert "container" in error
        assert docker.calls == []

    def test_container_empty(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        d = _mk_desktop([], FakeDockerOps(), container="")
        assert d.send_image("群1", str(img))[0] == "failed"

    def test_no_docker_ops(self, tmp_path):
        img = tmp_path / "img.png"
        img.write_bytes(b"png")
        d = SelkiesDesktop("https://x", "u", "p", container_name="wechat-selkies-1")
        assert d.send_image("群1", str(img))[0] == "failed"

    def test_image_file_missing(self, tmp_path):
        docker = FakeDockerOps()
        d = _mk_desktop([], docker)
        status, _, error = d.send_image("群1", str(tmp_path / "nope.png"))
        assert status == "failed"
        assert "missing" in error
        assert docker.calls == []


@pytest.fixture
def env(tmp_path):
    state = LocalState(tmp_path / "s.db")
    from connector.config import Settings
    settings = Settings()
    settings.send_min_interval_sec = 0.0
    settings.send_max_interval_sec = 0.0
    settings.send_fail_circuit_break = 2
    yield state, settings
    state.close()


def _mk_sender(env, desktop):
    state, settings = env
    return OutboundSender(state, FakeClient(), settings, "b1", "tok",
                          lambda tid: "群1", desktop=desktop)


def _put(state, oid, media_type="text", media_b64="", text="回复"):
    state.put_outbound([{"outbound_id": oid, "target_id": "group:1@chatroom",
                         "chat_type": "group", "kind": "reply", "text": text,
                         "expire_at": time.time() + 600,
                         "media_type": media_type, "media_b64": media_b64}])


PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\npng-image-bytes").decode("ascii")


class TestOutboundMediaBranch:
    def test_image_row_routes_to_send_image(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        _put(state, 1, media_type="image", media_b64=PNG_B64)
        s._process_one(state.pending_outbound()[0])
        assert desktop.image_calls and desktop.image_calls[0][0] == "群1"
        assert desktop.image_bytes == b"\x89PNG\r\n\x1a\npng-image-bytes"
        assert desktop.text_calls == []
        assert state.ack_recorded(1) == ("sent", 1)
        assert state.pending_outbound() == []
        # 临时文件已清理
        assert not any(f.startswith("wrc_out_")
                       for f in os.listdir(os.path.dirname(desktop.image_calls[0][1])))

    def test_text_row_routes_to_send_text(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        _put(state, 2, text="文本回复")
        s._process_one(state.pending_outbound()[0])
        assert desktop.text_calls == [("群1", "文本回复")]
        assert desktop.image_calls == []

    def test_image_type_empty_b64_falls_back_text(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        _put(state, 3, media_type="image", media_b64="")
        s._process_one(state.pending_outbound()[0])
        assert desktop.text_calls == [("群1", "回复")]
        assert desktop.image_calls == []

    def test_image_send_failure_records_failed(self, env):
        state, _ = env
        desktop = FakeDesktop(status="failed")
        s = _mk_sender(env, desktop)
        _put(state, 4, media_type="image", media_b64=PNG_B64)
        s._process_one(state.pending_outbound()[0])
        assert state.ack_recorded(4) == ("failed", 0)
        assert s.consecutive_fail == 1
        # 失败保持 pending（重投语义）
        assert len(state.pending_outbound()) == 1

    def test_bad_b64_degrades_failed(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        _put(state, 5, media_type="image", media_b64="!!!not-b64!!!")
        s._process_one(state.pending_outbound()[0])
        assert state.ack_recorded(5) == ("failed", 0)
        assert desktop.image_calls == []

    def test_non_png_converted_before_send(self, env):
        """JPEG 等原始字节：先经 ffmpeg 转 PNG 再粘贴（xclip 口径 image/png）。"""
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        jpeg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0jpeg-bytes").decode("ascii")
        converted = []
        orig = sender_module._convert_to_png

        def fake_convert(src, dst):
            converted.append((src, dst))
            with open(dst, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nconverted")

        sender_module._convert_to_png = fake_convert
        try:
            _put(state, 6, media_type="image", media_b64=jpeg_b64)
            s._process_one(state.pending_outbound()[0])
        finally:
            sender_module._convert_to_png = orig
        assert len(converted) == 1
        assert desktop.image_calls and desktop.image_bytes == b"\x89PNG\r\n\x1a\nconverted"
        assert state.ack_recorded(6) == ("sent", 1)
        # 原图与转换产物临时文件均已清理
        assert not any(f.startswith("wrc_out_")
                       for f in os.listdir(os.path.dirname(desktop.image_calls[0][1])))

    def test_convert_failure_degrades_failed(self, env):
        state, _ = env
        desktop = FakeDesktop()
        s = _mk_sender(env, desktop)
        jpeg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0jpeg-bytes").decode("ascii")
        orig = sender_module._convert_to_png

        def boom(src, dst):
            raise RuntimeError("ffmpeg png convert failed: mock")

        sender_module._convert_to_png = boom
        try:
            _put(state, 7, media_type="image", media_b64=jpeg_b64)
            s._process_one(state.pending_outbound()[0])
        finally:
            sender_module._convert_to_png = orig
        assert state.ack_recorded(7) == ("failed", 0)
        assert desktop.image_calls == []


class TestDemuxUnit:
    def test_frame_demux(self):
        import struct
        def frame(stream, payload):
            return bytes([stream]) + b"\x00\x00\x00" + struct.pack(">I", len(payload)) + payload
        data = frame(1, b"hello") + frame(2, b"er")
        assert DockerClipboardOps._demux(data) == "hello"

    def test_raw_fallback(self):
        assert DockerClipboardOps._demux(b"plain") == "plain"
