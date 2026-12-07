# -*- coding: utf-8 -*-
"""Q155-B：PPT 真实配图——火山方舟文生图 provider（Agent Plan 通道）。

设计契约（与任务书 B 对齐）：
- `build_ark_image_provider()` 读取 `ARK_PLAN_API_KEY`（系统默认 agent-plan 通道，
  与 llm_gateway 的 `LLMConfig.from_env` 语义对齐），兼容依次回退
  `ARK_API_KEY`（payg）与旧名 `CORPGM_MODEL_API_KEY`；无 Key 返回 `None`；
  有 Key 返回闭包 `provider(image_prompt, seed, theme) -> PNG bytes`。
- 端点固定走 Agent Plan 通道 `/api/plan/v3/images/generations`（host 沿用网关的
  `ARK_HOST` 拼接风格，不新增厂商主机字面量）。
- seed 只进 URL query 参数（`?seed=...`）；**请求 body 不带 seed 字段**
  （Q156 实测：plan 通道 body+seed=400 InvalidParameter / query+seed=200 / no seed=200）。
- provider 被调用时才发起网络请求；模块顶层零副作用（导入不碰网络、不读环境以外信息）。
- 任何网络失败（4xx/5xx/超时/下载失败/解码失败）一律抛异常，由 native._placeholder_bytes
  的异常回落兜底（出片不中断）。provider 本身不做重试。
- 网络层只用标准库 urllib.request（禁 requests/http.client/subprocess/os.system），
  超时 <= 40s；图片下载后 Pillow 解码 → 中心裁剪/缩放为目标纵横比 → PNG bytes。
"""
from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

# 文生图请求端点（Agent Plan 通道，OpenAI 兼容 /images/generations）。
# 主机优先复用网关 llm_gateway.ARK_HOST（CorpGm 部署环境）；脱离该部署时
# 回退环境变量 ARK_HOST，再回退方舟默认域名——保证技能可独立运行（Q164）。
try:
    from corpgm.llm_gateway import ARK_HOST
except Exception:  # 无 corpgm 部署（独立技能环境）时不影响 provider 装配
    ARK_HOST = os.environ.get("ARK_HOST") or "ark.cn-beijing.volces.com"

ARK_IMAGE_ENDPOINT = f"https://{ARK_HOST}/api/plan/v3/images/generations"
# 默认模型（flash 版，快且省；env CORPGM_ARK_IMAGE_MODEL 可覆盖）
DEFAULT_IMAGE_MODEL = "doubao-seedream-5-0-flash-260915"
# 支持的生成尺寸（OpenAI images 接口的合法 size 值）
SUPPORTED_SIZES = ("1024x1024", "768x1024", "1024x768")
DEFAULT_SIZE = "1024x1024"
# 目标输出纵横比：宽 16:9（约 640x360），与本地占位图一致
TARGET_SIZE = (640, 360)
# Q164：下载后按短边缩放到该尺寸，纵横比保持模型原样（槽位裁切交给渲染端）
TARGET_MIN_SIDE = 1024
# 超时上限（任务书要求 <= 40s）
REQUEST_TIMEOUT = 40

# 稳定后缀（Q164）：photo 版式要的是实景照片，不是插画。原来写"扁平商务
# 插画风格"会把模型拉回矢量插画，配图位看起来像图标/示意图。
_PROMPT_SUFFIX = ("，真实商业摄影，自然光线，真实场景实拍质感，浅景深，"
                  "无文字，无水印，无插画感，无 3D 渲染感")

# 主题名 -> 主题色语义（prompt 注入用；值来自 native.DECK_THEMES 的
# bg/accent/ink 三色，暗色与亮色主题用词不同）
_THEME_COLOR_HINTS = {
    "business_navy": "深海军蓝背景配金色强调色，商务稳重",
    "creative_amber": "暖橙焦糖色系，创意明快",
    "tech_dark": "科技暗色背景配青绿强调色，未来感",
    "minimal_gray": "浅灰白底配蓝色强调色，极简干净",
}


def _api_key(env=None) -> str:
    """Key 读取优先级（与网关 LLMConfig.from_env 的 agent-plan 通道语义对齐）：

    `ARK_PLAN_API_KEY`（Agent Plan 专属 Key，系统默认通道）→
    `ARK_API_KEY`（payg 按量付费）→ 旧名 `CORPGM_MODEL_API_KEY`。
    """
    env = os.environ if env is None else env
    return (env.get("ARK_PLAN_API_KEY") or env.get("ARK_API_KEY")
            or env.get("CORPGM_MODEL_API_KEY") or "").strip()


def build_ark_image_provider(env=None):
    """装配：有 Key 返回 provider 闭包，无 Key 返回 None（默认不激活）。"""
    key = _api_key(env)
    if not key:
        return None
    model = (os.environ if env is None else env).get(
        "CORPGM_ARK_IMAGE_MODEL") or DEFAULT_IMAGE_MODEL
    size = (os.environ if env is None else env).get(
        "CORPGM_ARK_IMAGE_SIZE") or DEFAULT_SIZE

    def provider(image_prompt, seed, theme):
        """callable(image_prompt, seed, theme) -> PNG bytes。

        请求失败/下载失败/解码失败一律抛异常，由上层 _placeholder_bytes 回落。
        """
        prompt = _build_prompt(str(image_prompt or ""), theme)
        body = {
            "model": model,
            "prompt": prompt,
            "size": size,
            "response_format": "url",
            "watermark": True,
        }
        # Q156：seed 只放 query 参数（?seed=...）；body 不得带 seed——
        # plan 通道实测 body+seed 返回 400 InvalidParameter，query+seed 返回 200。
        url = ARK_IMAGE_ENDPOINT
        if seed:
            url += "?" + urllib.parse.urlencode({"seed": str(seed)})
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url, data=data, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + key})
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
        entries = (payload or {}).get("data") or []
        image_url = entries[0].get("url") if entries else None
        if not image_url:
            raise RuntimeError("ark image generations: empty data[0].url")
        return _download_and_decode(image_url)

    return provider


def _build_prompt(image_prompt, theme):
    """image_prompt + 主题色语义 → 生成 prompt（≤约 500 字符）。"""
    theme_hint = _THEME_COLOR_HINTS.get(
        (theme or "").strip() or "business_navy") or _THEME_COLOR_HINTS["business_navy"]
    # Q165：默认值不能写"示意图"——photo 版式要的是实景照片，写"示意图"
    # 会把模型拉回抽象图示。
    subject = (image_prompt or "与页面主题一致的商务工作场景").strip()
    if len(subject) > 160:
        subject = subject[:160]
    return subject + _PROMPT_SUFFIX + "，主色：" + theme_hint


def _download_and_decode(image_url):
    """下载 data[0].url 字节 → Pillow 解码 → 目标纵横比 → PNG bytes。"""
    with urllib.request.urlopen(image_url, timeout=REQUEST_TIMEOUT) as response:
        raw = response.read()
    if not raw:
        raise RuntimeError("ark image download: empty body")
    with Image.open(io.BytesIO(raw)) as image:
        image = image.convert("RGB")
        # Q164：保留模型给出的构图，只做等比缩放；具体槽位的纵横比由
        # native._cover_image_bytes 按 PHOTO_SPEC 居中裁切，避免二次裁切
        # 把主体裁掉。
        w, h = image.size
        scale = TARGET_MIN_SIDE / float(max(1, min(w, h)))
        if scale < 1.0:
            image = image.resize((max(1, int(w * scale)),
                                  max(1, int(h * scale))), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="PNG")
    return out.getvalue()


def _fit(image, target_w, target_h):
    """中心裁剪 + 缩放为目标纵横比，保持构图主体在画面中央。"""
    src_w, src_h = image.size
    target_ratio = target_w / target_h
    src_ratio = src_w / src_h
    if src_ratio > target_ratio:
        # 源图更宽：按高度裁剪宽度（中心）
        crop_w = int(src_h * target_ratio)
        left = (src_w - crop_w) // 2
        image = image.crop((left, 0, left + crop_w, src_h))
    elif src_ratio < target_ratio:
        # 源图更高：按宽度裁剪高度（中心）
        crop_h = int(src_w / target_ratio)
        top = (src_h - crop_h) // 2
        image = image.crop((0, top, src_w, top + crop_h))
    return image.resize((target_w, target_h), Image.LANCZOS)


__all__ = [
    "ARK_IMAGE_ENDPOINT",
    "DEFAULT_IMAGE_MODEL",
    "DEFAULT_SIZE",
    "SUPPORTED_SIZES",
    "TARGET_SIZE",
    "REQUEST_TIMEOUT",
    "build_ark_image_provider",
]
