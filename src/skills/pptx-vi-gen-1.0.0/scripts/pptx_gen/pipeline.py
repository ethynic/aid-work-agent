"""End-to-end: template VI + content spec -> native editable .pptx.

All decks produced by this skill are native and fully editable: this entry
delegates to native.generate_native (identical signature and return shape).
The Pillow renderer (render.py / dark_theme.py) is kept for QA previews
only -- it never produces deck output.
"""
import io
import os
import sys

from PIL import Image

from .native import (content_aware_placeholder, generate_native,
                     neutral_photo_placeholder, placeholder_png_bytes,
                     resolve_deck_theme)
from .render import render as _render_page_png
from .template_resolver import resolve_template
from .vi import extract_vi


def generate_from_vi(template_path, content, out_path, vi_override=None,
                     base_dir=None, remap_fonts=True, embed_fonts=False,
                     scene_dir=None):
    """Route 2 entry -> native editable deck (see native.generate_native).

    Fonts: every run is written as the commercially-free Source Han Sans CN
    (SIL OFL 1.1). remap_fonts=True is an idempotent safety net; embed_fonts
    embeds the OTFs into the file (+17 MB) for machines without the font.
    """
    return generate_native(template_path, content, out_path,
                           vi_override=vi_override, base_dir=base_dir,
                           remap_fonts=remap_fonts,
                           embed_fonts=embed_fonts, scene_dir=scene_dir)


def preview_pngs(template_path, content, out_dir, vi_override=None,
                 base_dir=None):
    """QA-only: render the content to 1920x1080 PNG previews.

    Previews approximate the native deck's layout for a quick eyeball check.
    They are NOT deck output -- decks are always native & editable.
    Returns the list of PNG paths.
    """
    template_path, _template_source = resolve_template(template_path)
    base_dir = base_dir or (os.path.dirname(os.path.abspath(template_path))
                            if template_path else os.getcwd())
    vi = extract_vi(template_path)
    vi["_base_dir"] = base_dir  # Q157：图片母版解析 bg_image 相对路径用
    if vi_override:
        vi.update(vi_override)
    # Q151: deck theme 由 content 顶层决定（与原生 deck 同一份 theme），
    # 未显式给出时沿用 vi_override / 模板 VI，非法值降级默认。
    theme = content.get("theme") if isinstance(content, dict) else None
    # Q157：图片母版的浅色图池需要浅底 theme（深字）才可读——用户未显式
    # 指定 theme 时按母版自动推导，显式指定则完全尊重用户选择。
    if theme is None and isinstance(content, dict):
        _pm = content.get("master") or vi.get("master")
        if _pm:
            from .masters_photo import default_theme_for
            theme = default_theme_for(_pm) or None
    vi["theme"] = resolve_deck_theme(theme if theme is not None else vi.get("theme"))
    # Q152: 母版与配色两条轴同样由 content 顶层决定，与原生 deck 同源——
    # 预览必须随 deck.master / deck.colors 真实变化（非法值由渲染端降级）。
    if isinstance(content, dict):
        if content.get("master") is not None:
            vi["master"] = content["master"]
        if content.get("colors") is not None:
            vi["colors"] = content["colors"]
        # Q160：deck 级标题区隔线形态，预览必须与原生 deck 同值
        if content.get("title_rule") is not None:
            vi["title_rule"] = content["title_rule"]
    # 预览必须与 deck 用同一份商用免费字体（assets/fonts/ 内的思源黑体 OTF
    # 与 Noto Sans TTF）：CJK→思源、拉丁→Noto Sans
    if not vi.get("font_title") or not vi.get("font_body"):
        from .fonts import font_file
        vi["font_title"] = vi.get("font_title") or font_file(bold=True)
        vi["font_body"] = vi.get("font_body") or font_file(bold=False)
    if not vi.get("font_latin_title") or not vi.get("font_latin_body"):
        from .fonts import latin_font_file
        vi["font_latin_title"] = (vi.get("font_latin_title")
                                  or latin_font_file(bold=True))
        vi["font_latin_body"] = (vi.get("font_latin_body")
                                 or latin_font_file(bold=False))
    # 这四个键必须是"存在的字体文件路径"——若上游塞入了字体名等非路径值，
    # 一律纠正为随包字体，避免预览回退成微型点阵字体
    from .fonts import font_file as _ff, latin_font_file as _lf
    for k, resolver in (("font_title", lambda: _ff(True)),
                        ("font_body", lambda: _ff(False)),
                        ("font_latin_title", lambda: _lf(True)),
                        ("font_latin_body", lambda: _lf(False))):
        v = vi.get(k)
        if not v or not os.path.exists(v):
            vi[k] = resolver()
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    missing = []
    total = len(content["slides"])
    for i, page in enumerate(content["slides"], 1):
        img = None
        seed = "%02d-%s" % (i, page.get("role", "page"))
        ref = page.get("image")
        if ref:
            p = ref if os.path.isabs(ref) else os.path.join(base_dir, ref)
            if os.path.exists(p):
                img = Image.open(p).convert("RGBA")
            else:
                # 确定性本地占位：无外链、无网络请求，预览不空页。
                img = Image.open(io.BytesIO(
                    placeholder_png_bytes(seed, theme=vi["theme"]))).convert("RGBA")
                missing.append("slide %d: image %r" % (i, ref))
        # multi-image roles: page["images"] entries are paths or
        # {"src": ..., "caption": ...}. 无 src 条目（如 bullets:image_grid
        # 适配层只产 caption）不得崩：与 native 端 _img_panel 对齐，
        # 用页面语义输入（image_prompt / caption）走内容关联占位图。
        imgs = []
        for k, r in enumerate(page.get("images") or ([] if not ref else [ref])):
            p = (r if isinstance(r, str)
                 else (r.get("src") or r.get("path")))
            entry_prompt = None if isinstance(r, str) else (
                r.get("image_prompt") or r.get("caption"))
            if p and os.path.exists(p if os.path.isabs(p)
                                    else os.path.join(base_dir, p)):
                imgs.append(Image.open(p if os.path.isabs(p)
                                       else os.path.join(base_dir, p))
                            .convert("RGBA"))
            elif not p and (page.get("image_prompt") or entry_prompt):
                # Q164：实景配图版式缺图 → 中性灰片（与原生端一致），
                # 不再用抽象图形族冒充实景图。
                prompt = page.get("image_prompt") or entry_prompt
                imgs.append(Image.open(io.BytesIO(neutral_photo_placeholder(
                    size=(640, 360), theme=vi["theme"]))).convert("RGBA"))
                missing.append("slide %d: images[%d] 缺实景图 %r"
                               % (i, k, prompt))
            else:
                imgs.append(Image.open(io.BytesIO(
                    placeholder_png_bytes("%s-%d" % (seed, k),
                                          theme=vi["theme"]))).convert("RGBA"))
                missing.append("slide %d: images[%d] %r" % (i, k, p))
        canvas = _render_page_png(vi, page, i, total, page_image=img,
                                  page_images=imgs)
        png = os.path.join(out_dir, f"slide_{i:02d}.png")
        canvas.save(png)
        paths.append(png)
    if missing:
        sys.stderr.write("WARNING: preview image(s) not found: %s\n"
                         % "; ".join(missing))
    return paths


if __name__ == "__main__":
    import json
    import sys
    tpl, spec, out = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(spec, encoding="utf-8") as f:
        content = json.load(f)
    print(json.dumps(generate_from_vi(tpl, content, out),
                     ensure_ascii=False, indent=2))
