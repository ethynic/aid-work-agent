"""掉线期登录二维码捕获单测：解码→重渲→上报口径与失败降级。

依赖 opencv/qrcode 仅在测试环境安装（生产镜像 requirements 已含；
未装环境用 pytest.importorskip 跳过解码用例，降级用例仍生效）。
"""

import base64
import io
from unittest.mock import MagicMock

import pytest

from connector.login_qr import (
    MAX_QR_B64_CHARS,
    _decode_wechat_qr,
    _render_qr_png,
    capture_login_qr,
)

LOGIN_PAYLOAD = "https://login.weixin.qq.com/j/x8kQ2mN1AbCd"


def _png_b64_with_qr(payload, box_size=6):
    """合成一张含指定 payload 二维码的截图 PNG（白底 + 周边灰边模拟桌面）。"""
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    qr_png = _render_qr_png(payload)
    arr = cv2.imdecode(np.frombuffer(qr_png, dtype=np.uint8), cv2.IMREAD_COLOR)
    canvas = np.full((600, 900, 3), 200, dtype=np.uint8)
    h, w = arr.shape[:2]
    canvas[100:100 + h, 200:200 + w] = arr
    ok, buf = cv2.imencode(".png", canvas)
    assert ok
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _desktopReturning(png_b64, failed=False):
    d = MagicMock()
    d.screenshot.return_value = {"failed": failed, "image": png_b64}
    return d


class TestDecodeWechatQr:
    def test_decode_login_qr_payload(self):
        pytest.importorskip("cv2")
        png_b64 = _png_b64_with_qr(LOGIN_PAYLOAD)
        assert _decode_wechat_qr(base64.b64decode(png_b64)) == LOGIN_PAYLOAD

    def test_rejects_non_wechat_qr(self):
        pytest.importorskip("cv2")
        png_b64 = _png_b64_with_qr("https://example.com/some-random-qr")
        assert _decode_wechat_qr(base64.b64decode(png_b64)) == ""

    def test_accepts_weixin_scheme(self):
        pytest.importorskip("cv2")
        payload = "weixin://dl/business/abc123"
        png_b64 = _png_b64_with_qr(payload)
        assert _decode_wechat_qr(base64.b64decode(png_b64)) == payload

    def test_no_qr_returns_empty(self):
        pytest.importorskip("cv2")
        np = pytest.importorskip("numpy")
        import cv2
        blank = np.full((400, 400, 3), 255, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", blank)
        assert ok
        assert _decode_wechat_qr(buf.tobytes()) == ""

    def test_invalid_png_returns_empty(self):
        assert _decode_wechat_qr(b"not-a-png") == ""

    def test_render_qr_png_roundtrip(self):
        pytest.importorskip("cv2")
        np = pytest.importorskip("numpy")
        import cv2
        png = _render_qr_png(LOGIN_PAYLOAD)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        # 重渲图必须能被再次解码还原 payload（可扫性自证）
        img = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
        result = cv2.QRCodeDetector().detectAndDecodeMulti(img)
        data_list = result[1] if len(result) >= 3 else []
        assert LOGIN_PAYLOAD in [str(d) for d in (data_list or [])]

    def test_render_size_within_limit(self):
        pytest.importorskip("qrcode")
        b64 = base64.b64encode(_render_qr_png(LOGIN_PAYLOAD)).decode("ascii")
        assert len(b64) <= MAX_QR_B64_CHARS


class TestCaptureLoginQr:
    def test_none_desktop_returns_none(self):
        assert capture_login_qr(None) is None

    def test_success_returns_decoded(self):
        pytest.importorskip("cv2")
        out = capture_login_qr(_desktopReturning(_png_b64_with_qr(LOGIN_PAYLOAD)))
        assert out is not None
        assert out["source"] == "decoded"
        png = base64.b64decode(out["png_b64"])
        assert png[:8] == b"\x89PNG\r\n\x1a\n"

    def test_no_qr_on_screen_returns_none(self):
        pytest.importorskip("cv2")
        np = pytest.importorskip("numpy")
        import cv2
        blank = np.full((400, 400, 3), 255, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", blank)
        assert ok
        png_b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        assert capture_login_qr(_desktopReturning(png_b64)) is None

    def test_failed_screenshot_returns_none(self):
        assert capture_login_qr(_desktopReturning("", failed=True)) is None

    def test_screenshot_exception_swallows(self):
        d = MagicMock()
        d.screenshot.side_effect = RuntimeError("desktop api down")
        assert capture_login_qr(d) is None

    def test_missing_dependency_swallows(self, monkeypatch):
        import builtins
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name in ("cv2", "qrcode"):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        assert capture_login_qr(_desktopReturning("AAAA")) is None

    def test_oversized_render_rejected(self, monkeypatch):
        monkeypatch.setattr("connector.login_qr.MAX_QR_B64_CHARS", 10)
        out = capture_login_qr(_desktopReturning(_png_b64_with_qr(LOGIN_PAYLOAD)))
        assert out is None


class TestSwitchToQrLogin:
    """一键登录页 → 切换账号唤出扫码页（真机口径：登录窗无 QR 需切换）。"""

    def test_decode_fails_then_switch_succeeds(self, monkeypatch):
        pytest.importorskip("cv2")
        import cv2
        import numpy as np
        from connector.sender import SelkiesDesktop
        import time as _time
        monkeypatch.setattr(_time, "sleep", lambda *a: None)
        d = SelkiesDesktop("http://x", "u", "p")
        blank = np.full((400, 400, 3), 255, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", blank)
        assert ok
        blank_b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        monkeypatch.setattr(d, "screenshot", MagicMock(side_effect=[
            {"failed": False, "image": blank_b64},          # 第一次：一键登录页无 QR
            {"failed": False, "image": _png_b64_with_qr(LOGIN_PAYLOAD)},  # 切换后
        ]))
        monkeypatch.setattr(d, "find_wechat_window", lambda: 3)
        looks = iter([
            '[e1] button "进入微信"\n[e2] button "切换账号"',   # switch 内首次 look
            '[e1] label "扫码登录"\n[e2] button "二维码"',      # switch 内点击后核验
        ])
        monkeypatch.setattr(d, "_look", lambda window=None: next(looks))
        monkeypatch.setattr(d, "_find_line",
                            lambda out, needle, role=None: ("e2", 'button "切换账号"')
                            if needle == "切换账号" else (None, None))
        clicks = MagicMock()
        monkeypatch.setattr(d, "click", clicks)
        out = capture_login_qr(d)
        assert out is not None and out["source"] == "decoded"
        clicks.assert_called_once()  # 真实走到「切换账号」点击

    def test_switch_failure_returns_none(self):
        d = _desktopReturning("")
        d.screenshot.return_value = {"failed": False, "image": "AAAA"}
        d.find_wechat_window.return_value = None
        out = capture_login_qr(d)
        assert out is None
