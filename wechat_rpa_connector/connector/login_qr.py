"""掉线期登录二维码捕获（断联通知附件，2026-12-24）。

背景：连接器跑在我方服务器容器，微信登录二维码只出现在 selkies 网页里，
客户（租户账号所有者）不便打开网页扫码。账号掉线期间每轮心跳经 desktop API
screenshot 抓屏 → OpenCV 定位解码 → qrcode 重渲干净 PNG → 随心跳上报平台；
平台落 Redis 短缓存，并在 account_offline 断联通知中附扫码直链。

口径（2026-12-24 定版）：
- 仅「解码成功才上报」：解码失败（QR 不在屏上/变形/暗色主题识别不出）返回
  None 跳过本轮，下轮心跳再试。不做截图裁剪回落——PNG 与 X 坐标空间不一致
  且组合会变（见 wx2 恢复手册「坐标空间陷阱」），裁剪错位会发出不可扫的废图。
- 解码成功后用 qrcode 重渲：重渲图无 UI 底噪，任何通知渠道都清晰可扫。
- 二维码 payload 校验：仅接受微信登录域（weixin/qq.com），防止把屏幕上无关
  二维码（壁纸/其他窗口）误报成登录码。
- 依赖缺失（镜像未装 opencv/qrcode）或抓取异常一律吞掉返回 None：二维码是
  通知增强项，绝不影响心跳主链路。
"""

import base64
import io
import logging
import re
from urllib.parse import urlsplit

log = logging.getLogger("wrc.login_qr")

# 心跳上报的二维码 PNG 尺寸上限（base64 字符）：重渲 QR（box_size 8）约 2-4KB，
# 超限视为异常拒绝，防止把整屏截图误塞进心跳
MAX_QR_B64_CHARS = 20000

# 微信登录二维码 payload：https?://*.weixin.qq.com/* / weixin://；host 含
# weixin 或 qq.com 即接受（login.weixin.qq.com 等历史域名形态）
_WECHAT_HOST_RE = re.compile(r"(weixin|qq\.com)", re.IGNORECASE)


def _decode_wechat_qr(png_bytes: bytes) -> str:
    """从截图中解码微信登录二维码 payload（无命中返回空串）。

    用 detectAndDecodeMulti：登录窗只有一个二维码，但多结果时可按微信域
    过滤挑出登录码，避免屏上无关二维码误报。"""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return ""
    try:
        result = cv2.QRCodeDetector().detectAndDecodeMulti(img)
    except cv2.error:
        return ""
    # OpenCV 4.5- 返回 (retval, decoded_info, points)；4.6+ 追加 straight_qrcode
    data_list = result[1] if len(result) >= 3 else []
    for data in data_list or []:
        payload = str(data or "").strip()
        if not payload or len(payload) > 512:
            continue
        parts = urlsplit(payload)
        if parts.scheme in ("http", "https") and _WECHAT_HOST_RE.search(parts.netloc):
            return payload
        if payload.startswith("weixin://"):
            return payload
    return ""


def _render_qr_png(payload: str) -> bytes:
    """payload → 干净白底黑码 PNG（qrcode 重渲，纠错 M 保证手机可扫）。"""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M

    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def capture_login_qr(desktop) -> dict | None:
    """抓取当前屏幕上的微信登录二维码（desktop = SelkiesDesktop）。

    返回 {"png_b64": ..., "source": "decoded"} 或 None（未配置/依赖缺失/
    抓取失败/无微信登录码）。desktop 为 None（未配置 desktop API）时恒 None。

    真机口径（lan-72 wx1 实测，2026-12-24）：登出后登录窗常停在「进入微信」
    一键登录页，屏上无二维码——解码失败且登录窗在时点「切换账号」换出扫码页
    再抓一次（仅掉线告警语境调用，账号本就未登录，切换登录方式无副作用）。
    """
    if desktop is None:
        return None
    try:
        png_bytes = _screenshot_png(desktop)
        if png_bytes is None:
            return None
        payload = _decode_wechat_qr(png_bytes)
        if not payload:
            # 一键登录页无 QR：换出扫码登录页重抓
            if desktop.switch_to_qr_login():
                import time
                time.sleep(1.5)
                png_bytes = _screenshot_png(desktop)
                payload = _decode_wechat_qr(png_bytes) if png_bytes else ""
        if not payload:
            log.debug("登录二维码解码失败（本轮跳过，下轮心跳重试）")
            return None
        clean_png = _render_qr_png(payload)
        png_b64_out = base64.b64encode(clean_png).decode("ascii")
        if len(png_b64_out) > MAX_QR_B64_CHARS:
            log.warning("重渲二维码超限 %d 字符，拒绝上报", len(png_b64_out))
            return None
        return {"png_b64": png_b64_out, "source": "decoded"}
    except ImportError as e:
        log.debug("二维码捕获依赖缺失（%s），跳过（镜像重建后生效）", e)
        return None
    except Exception:
        log.debug("登录二维码捕获异常（不影响心跳）", exc_info=True)
        return None


def _screenshot_png(desktop):
    """desktop API 截图 → PNG 字节（失败返回 None）。"""
    out = desktop.screenshot()
    if not isinstance(out, dict) or out.get("failed"):
        return None
    png_b64 = str(out.get("image") or "")
    if not png_b64:
        return None
    return base64.b64decode(png_b64)
