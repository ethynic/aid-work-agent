# -*- coding: utf-8 -*-
"""实景配图（photo 版式）规范 + 构建期动态出图（Q164）。

三条硬规则：

1. **photo 版式的图槽只放真实场景照片。** 占位图必须是中性灰片（模糊渐变 +
   暗角 + 细颗粒），禁止用图标、抽象线稿、几何隐喻（飞轮/漏斗/曲线）冒充
   实景图——那会让"配图版式"退化成"图标版式"。
2. **图槽几何在 `PHOTO_SPEC` 里明确定义**（数量 / 纵横比 / 裁切方式 / 说明
   文字位置），原生端与预览端按同一份 spec 渲染，裁切一律 `cover`
   （填满槽位、居中裁切），不拉伸、不留黑边。
3. **每次构建按内容动态出图。** `plan()` 把每页每个槽位的 prompt 算出来，
   生成器按 prompt 出图落到缓存；`ensure()` 按 prompt 哈希回填
   `images[i]["path"]`。内容改了 prompt 就变、哈希就变，旧图不会被误用。

出图器可以是任何 callable(prompt, aspect, out_path) -> bool：
- 本机 Agent 通道：`tools/gen_scene.py` 打印 plan，由 Agent 用图像生成工具出图；
- 文生图 API：`native.install_ark_image_provider()` 装配后的 provider；
- 手工放图：把图片按 `plan()` 给出的文件名丢进缓存目录即可。
"""
from __future__ import annotations

import hashlib
import os

# 图槽规范：key = (role, variant)。aspect = 宽/高；fit 固定 cover。
# 数值取自各渲染器的实际几何（原生端与预览端同源），改版式时需同步。
PHOTO_SPEC = {
    ("image_grid", "grid"): {
        "count": 3, "aspect": 1.00, "fit": "cover", "caption": "below"},
    ("image_grid", "film_strip"): {
        "count": 3, "aspect": 0.72, "fit": "cover", "caption": "below"},
    ("image_grid", "mosaic"): {
        "count": 3, "aspect": 0.86, "fit": "cover", "caption": "below"},
    ("image_text", "side"): {
        "count": 1, "aspect": 1.30, "fit": "cover", "caption": None},
    ("image_text", "overlay"): {
        "count": 1, "aspect": 1.78, "fit": "cover", "caption": None},
    ("image_text", "split_2_1"): {
        "count": 1, "aspect": 1.00, "fit": "cover", "caption": None},
}

DEFAULT_SPEC = {"count": 3, "aspect": 1.00, "fit": "cover", "caption": "below"}

PHOTO_ROLES = ("image_grid", "image_text")

# 出图 prompt 的统一前缀/后缀：锁定"实景摄影"语汇，避免模型回退成插画/图标。
PROMPT_PREFIX = "真实商业摄影，"
PROMPT_SUFFIX = ("，自然光线，真实场景实拍质感，浅景深，色调沉稳，"
                 "无文字，无水印，无插画感，无 3D 渲染感")

DEFAULT_SCENE_DIR = "assets_scene"


def is_photo_page(page):
    """该页是否是实景配图版式。"""
    return str(page.get("role") or "") in PHOTO_ROLES


def spec_for(page):
    role = str(page.get("role") or "")
    variant = str(page.get("variant") or "")
    return PHOTO_SPEC.get((role, variant)) or PHOTO_SPEC.get(
        (role, "grid")) or DEFAULT_SPEC


def slot_count(page):
    """该页实际图槽数：以 images 数量为准，缺省用 spec 的 count。"""
    imgs = page.get("images")
    if isinstance(imgs, list) and imgs:
        return len(imgs)
    if page.get("image"):
        return 1
    return int(spec_for(page)["count"])


def _raw_prompt(page, idx):
    imgs = page.get("images") or []
    if idx < len(imgs) and isinstance(imgs[idx], dict):
        p = (imgs[idx].get("prompt") or imgs[idx].get("image_prompt") or "")
        if str(p).strip():
            return str(p).strip()
    for key in ("image_prompts", "_image_prompts"):
        arr = page.get(key) or []
        if idx < len(arr) and str(arr[idx]).strip():
            return str(arr[idx]).strip()
    if page.get("image_prompt"):
        return str(page["image_prompt"]).strip()
    # 兜底：用说明文字 + 页标题拼一句场景描述（保证仍能出"相关内容"的实景图）
    cap = ""
    if idx < len(imgs) and isinstance(imgs[idx], dict):
        cap = str(imgs[idx].get("caption") or "").strip()
    base = cap or str(page.get("title") or "").strip()
    return base or "与页面主题一致的商务工作场景"


def build_prompt(page, idx):
    """拼出最终出图 prompt：实景语汇 + 页面语义。"""
    return PROMPT_PREFIX + _raw_prompt(page, idx) + PROMPT_SUFFIX


def cache_key(page, idx):
    """prompt + 纵横比 → 稳定短哈希；内容变了哈希就变。"""
    spec = spec_for(page)
    seed = "%s|%.2f" % (build_prompt(page, idx), float(spec["aspect"]))
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def file_name(page, idx):
    return "scene_%s_%02d.png" % (cache_key(page, idx), idx + 1)


def plan(content, scene_dir=None):
    """列出所有需要出图的槽位（供生成器/Agent 消费）。

    返回 list[dict]：page(1-based) / index / role / variant / prompt /
    aspect / path / key。
    """
    scene_dir = scene_dir or os.path.join(os.getcwd(), DEFAULT_SCENE_DIR)
    out = []
    for pno, page in enumerate(content.get("slides") or [], 1):
        if not isinstance(page, dict) or not is_photo_page(page):
            continue
        spec = spec_for(page)
        for idx in range(slot_count(page)):
            out.append({
                "page": pno,
                "index": idx,
                "role": page.get("role"),
                "variant": page.get("variant"),
                "title": page.get("title"),
                "prompt": build_prompt(page, idx),
                "aspect": spec["aspect"],
                "fit": spec["fit"],
                "key": cache_key(page, idx),
                "path": os.path.join(scene_dir, file_name(page, idx)),
            })
    return out


def ensure(content, scene_dir=None):
    """按缓存回填 images[i]["path"]，返回仍缺图的槽位列表。

    已有真实路径（images[i]["path"] 指向存在的文件）时原样保留，不覆盖用户
    指定的素材。
    """
    scene_dir = scene_dir or os.path.join(os.getcwd(), DEFAULT_SCENE_DIR)
    missing = []
    for slot in plan(content, scene_dir):
        page = content["slides"][slot["page"] - 1]
        imgs = page.setdefault("images", [])
        while len(imgs) < slot["index"] + 1:
            imgs.append({})
        item = imgs[slot["index"]]
        if not isinstance(item, dict):
            item = {}
            imgs[slot["index"]] = item
        cur = str(item.get("path") or "").strip()
        if cur and os.path.exists(cur):
            continue
        if os.path.exists(slot["path"]):
            item["path"] = slot["path"]
        else:
            missing.append(slot)
    return missing


def report_lines(missing):
    """把缺图槽位压成可读的提示行。"""
    lines = []
    for s in missing:
        lines.append("第 %d 页 · 图 %d（%s:%s，比例 %.2f）：%s" % (
            s["page"], s["index"] + 1, s["role"], s["variant"], s["aspect"],
            s["prompt"]))
    return lines
