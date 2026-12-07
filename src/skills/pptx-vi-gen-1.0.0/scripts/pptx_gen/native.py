"""Route 3: native editable PPTX generation.

Same content.json schema and VI palette as the Pillow renderer, but every
page is built from native PPTX shapes (text boxes / rounded rects / ovals /
pictures) laid out on a 1920x1080 grid (1 px = 6350 EMU, 1 px = 0.5 pt), so
all text stays fully editable in PowerPoint / WPS.

Public API:
    generate_native(template_path, content, out_path,
                    vi_override=None, base_dir=None)
        -> {"out": path, "slides": n}
"""
import hashlib
import io
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from .fonts import (FONT_NAME, FONT_NAME_LATIN, font_file, latin_font_file,
                     is_cjk, remap_presentation)
from .fonts import embed_fonts as _embed_fonts
from .icons import draw_icon, icon_badge, item_icon
from .masters import (DEFAULT_MASTER, MASTERS, draw_background, draw_footer,
                      draw_hero, draw_title, resolve_master)
from .palette import resolve_palette, resolve_type_colors
from .template_resolver import resolve_template
from .vi import extract_vi

EMU_PX = 6350                     # 12192000 EMU / 1920 px  (144 px per inch)
W, H = 1920, 1080
MARGIN = 120
FOOTER_Y = 1000
# 字体族名统一由 fonts.py 决定（思源黑体 CN + Noto Sans，均为 OFL 商用免费）；
# 这里只做别名引用，不在渲染层另立字体名。
FONT = FONT_NAME
FONT_LATIN = FONT_NAME_LATIN

_NO_LINE_START = "，。、；：！？）〕］｝〉》」』】’”%·…,.;:!?)]}"
INK, BODY, MUTED = "FFFFFF", "E8F0F8", "A9C2DA"
DARKTXT, CYAN = "0A1E33", "35B8D9"

# Q152 -------------------------------------------------------------------
# 母版（纯几何）与配色（纯颜色）拆成两条正交轴：
#   * 母版 = MASTERS 里的一份背景/hero/标题区/页脚几何（masters.py，零色值）
#   * 配色 = 模型给的 bg/accent/ink 三色（palette.py 派生其余）
# DECK_THEMES 降级为**兼容层**：旧 4 个 theme id 仍然可用，每个映射到
# master + palette（palette 即该主题的 bg/accent/ink 三色，另外 4 个字段
# 保留原值以满足 Q151 的字段与三元组断言），渲染时走同一套母版分派。
DECK_THEMES = {
    "business_navy": {
        "label": "商务深蓝",
        "palette": {},  # 空 = 沿用模板 VI（brand/accent/dark）
        "header": "bar",
        "decoration": "orbs",
        "footer": "rule",
        "master": "legacy_orbs",
        "colors": {"bg": "#0A1E33", "accent": "", "ink": "#FFFFFF"},
    },
    "creative_amber": {
        "label": "创意暖橙",
        "palette": {
            "gold": "FF7A45", "top": "7A2E1E", "bottom": "35120C",
            "ink": "FFF6EE", "body": "FFE6D6", "muted": "E6B49A",
            "darktxt": "35120C", "cyan": "FFB08A",
            "card": "FFF7F1", "card_alt": "FBE7DA", "table_ink": "4A2418",
        },
        "header": "band",
        "decoration": "arcs",
        "footer": "pill",
        "master": "legacy_arcs",
        "colors": {"bg": "#7A2E1E", "accent": "#FF7A45", "ink": "#FFF6EE"},
    },
    "tech_dark": {
        "label": "科技暗色",
        "palette": {
            "gold": "43E0C0", "top": "0C2233", "bottom": "050B12",
            "ink": "E9FFFA", "body": "C4E8E1", "muted": "82B8AF",
            "darktxt": "052018", "cyan": "4DA3FF",
            "card": "F2FFFC", "card_alt": "E2F4F0", "table_ink": "12312B",
        },
        "header": "underline",
        "decoration": "grid",
        "footer": "bracket",
        "master": "legacy_grid",
        "colors": {"bg": "#0C2233", "accent": "#43E0C0", "ink": "#E9FFFA"},
    },
    "minimal_gray": {
        "label": "极简灰白",
        "palette": {
            "gold": "2F6FED", "top": "E9EDF4", "bottom": "CFD7E3",
            "ink": "1B2433", "body": "364258", "muted": "63718A",
            "darktxt": "FFFFFF", "cyan": "2F6FED",
            "card": "FFFFFF", "card_alt": "F2F5FA", "table_ink": "1B2433",
        },
        "header": "outline",
        "decoration": "corner",
        "footer": "minimal",
        "master": "legacy_corner",
        "colors": {"bg": "#E9EDF4", "accent": "#2F6FED", "ink": "#1B2433"},
    },
}
DEFAULT_THEME = "business_navy"
DEFAULT_COLORS = {
    "ink": INK, "body": BODY, "muted": MUTED, "darktxt": DARKTXT, "cyan": CYAN,
    "card": "FFFFFF", "card_alt": "EDF2F9", "table_ink": "1F2937",
}


def resolve_deck_theme(name):
    """非法 theme 一律降级默认值，保证不崩、不空页。"""
    return name if name in DECK_THEMES else DEFAULT_THEME


def theme_master(theme):
    """旧 theme id -> 兼容母版 id（缺失/非法回落默认母版）。"""
    spec = DECK_THEMES.get(resolve_deck_theme(theme)) or {}
    return resolve_master(spec.get("master"))


# 页面版式变体（page 级）：每个 role ≥3 种真实几何组合（Q153 扩充，
# 既有 16 个 variant 全部保留，语义与几何不变）。
ROLE_VARIANTS = {
    "bullets": ("stack", "cards", "image_text", "image_grid",
                "icon_grid", "pyramid",
                "icon_rows", "icon_cols", "icon_tiles", "tiles",
                "ladder", "hex6"),
    "stats": ("cards", "compare", "hero_number", "dashboard",
              "icon_cards", "strip"),
    "twocol": ("cards", "stack", "versus"),
    "image_text": ("side", "overlay", "split_2_1"),
    "image_grid": ("grid", "mosaic", "film_strip"),
    "timeline": ("axis", "cards", "roadmap", "dense"),
    "process": ("cards", "rail", "funnel", "loop", "chevron", "grid"),
    "quote": ("callout", "banner", "sidebar"),
    "table": ("zebra", "matrix", "ledger"),
}


def resolve_variant(role, name):
    """返回该 role 的合法 variant；role 无变体或值非法时返回 None。"""
    allowed = ROLE_VARIANTS.get(role)
    if not allowed:
        return None
    return name if name in allowed else allowed[0]


def _rgb(value):
    value = (value or "").lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _blend(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _placeholder_colors(theme):
    """Q151-B: 占位图配色跟随 deck 主题，business_navy 沿用模板 VI 默认。"""
    spec = DECK_THEMES[resolve_deck_theme(theme)]
    colors = {"top": "14395F", "bottom": "0A1E33", "gold": "FFB545",
              "cyan": CYAN, "ink": INK}
    for key in colors:
        if spec["palette"].get(key):
            colors[key] = spec["palette"][key]
    return colors


PHOTO_MISSING = []          # 本轮构建中缺实景图的槽位（prompt 列表）


def neutral_photo_placeholder(size=(640, 360), theme=None):
    """中性灰片占位：只有渐变 + 暗角 + 细颗粒，不画任何图形。

    Q164：photo 版式缺图时用它兜底。宁可留一张"待补图"的灰片，也不能用
    图标/抽象线稿/几何隐喻冒充实景图——那会让配图版式退化成图标版式。
    """
    w, h = max(16, int(size[0])), max(16, int(size[1]))
    c = _placeholder_colors(resolve_deck_theme(theme))
    top, bottom = _rgb(c["top"]), _rgb(c["bottom"])
    image = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(image)
    for y in range(h):
        t = y / max(1, h - 1)
        draw.line([(0, y), (w, y)],
                  fill=(int(top[0] + (bottom[0] - top[0]) * t),
                        int(top[1] + (bottom[1] - top[1]) * t),
                        int(top[2] + (bottom[2] - top[2]) * t)))
    # 径向暗角：中心透、四周压暗，模拟镜头成像的亮度衰减
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    steps = 28
    for i in range(steps):
        f = i / float(steps)
        px, py = int(w * 0.5 * f), int(h * 0.5 * f)
        md.ellipse([px, py, w - px, h - py], fill=int(150 * (1.0 - f) ** 2))
    mask = mask.filter(ImageFilter.GaussianBlur(max(2, min(w, h) // 24)))
    image = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), image, mask)
    # 细颗粒：避免大片纯色渐变看起来像"没加载出来"
    noise = Image.effect_noise((w, h), 9).convert("RGB")
    image = Image.blend(image, noise, 0.05)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _cover_image_bytes(src, w, h):
    """把任意图源按 cover 方式填满 w×h（居中裁切，不拉伸、不留黑边）。

    Q164：实景图槽必须铺满——原来的 contain 布局会留黑边、直接给宽高又会
    拉伸变形，两种在成片里都像"图放错了"。
    """
    w, h = max(8, int(w)), max(8, int(h))
    img = Image.open(src)
    img = img.convert("RGB")
    sw, sh = img.size
    tr = w / float(h)
    sr = sw / float(sh)
    if sr > tr + 1e-6:
        cw = max(1, int(round(sh * tr)))
        left = (sw - cw) // 2
        img = img.crop((left, 0, left + cw, sh))
    elif sr < tr - 1e-6:
        chh = max(1, int(round(sw / tr)))
        top = (sh - chh) // 2
        img = img.crop((0, top, sw, top + chh))
    img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def placeholder_png_bytes(seed="placeholder", theme=None):
    """确定性主题化占位图：本地 PIL 生成，无外链、无网络请求。

    主题色渐变底 + 斜向色带 + 网格 + 数据条 + 环形标记 + 边角刻度，
    同 seed/theme 字节一致；深色主题不出现刺眼白块。
    """
    name = resolve_deck_theme(theme)
    digest = hashlib.sha256(("%s|%s" % (seed, name)).encode("utf-8")).digest()
    c = _placeholder_colors(name)
    top, bottom = _rgb(c["top"]), _rgb(c["bottom"])
    gold, cyan, ink = _rgb(c["gold"]), _rgb(c["cyan"]), _rgb(c["ink"])
    image = Image.new("RGB", (640, 360))
    draw = ImageDraw.Draw(image)
    for y in range(360):
        draw.line([(0, y), (639, y)], fill=_blend(top, bottom, y / 359.0))
    ribbon = _blend(bottom, cyan, 0.22)
    for k in range(3):
        off = -420 + (digest[k] % 4) * 180
        draw.polygon([(off, 360), (off + 74, 360),
                      (off + 306, 0), (off + 232, 0)], fill=ribbon)
    grid = _blend(bottom, ink, 0.16)
    for x in range(40, 640, 80):
        draw.line([(x, 0), (x, 359)], fill=grid)
    for y in range(48, 360, 72):
        draw.line([(0, y), (639, y)], fill=grid)
    bars = 5 + digest[5] % 3
    slot = 440 // bars
    for i in range(bars):
        height = 74 + digest[(i + 6) % len(digest)] % 148
        x0 = 100 + i * slot + 8
        y1 = 306
        draw.rounded_rectangle(
            [x0, y1 - height, x0 + slot - 20, y1], radius=10,
            fill=_blend(bottom, gold if i % 2 == 0 else cyan, 0.76),
            outline=_blend(bottom, ink, 0.42), width=2)
    cx, cy = 112 + digest[9] % 66, 96 + digest[10] % 30
    draw.ellipse([cx - 44, cy - 44, cx + 44, cy + 44],
                 outline=_blend(bottom, gold, 0.92), width=7)
    draw.ellipse([cx - 12, cy - 12, cx + 12, cy + 12],
                 fill=_blend(bottom, cyan, 0.94))
    draw.line([(24, 24), (24, 76)], fill=gold, width=6)
    draw.line([(24, 24), (80, 24)], fill=gold, width=6)
    draw.line([(615, 336), (615, 284)], fill=cyan, width=6)
    draw.line([(615, 336), (559, 336)], fill=cyan, width=6)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


# Q153 -------------------------------------------------------------------
# 关联配图：预留真实文生图接口。IMAGE_PROVIDER 为 None 时走本地确定性
# 占位（content_aware_placeholder，零外链/零模型调用）；未来注入
# callable(image_prompt, seed, theme) -> PNG bytes 的 provider 时，
# _img_panel 无需改签名即可切换真实配图。本轮不接任何真实模型。
IMAGE_PROVIDER = None


def install_ark_image_provider(env=None):
    """Q155-B：把火山方舟文生图 provider 装配进 IMAGE_PROVIDER 钩子。

    Key 读取优先级 `ARK_PLAN_API_KEY`（系统默认 agent-plan 通道）→
    `ARK_API_KEY`（payg）→ 旧名 `CORPGM_MODEL_API_KEY`（与网关
    LLMConfig.from_env 的 agent-plan 通道语义对齐）；无任何 Key 时保持
    IMAGE_PROVIDER 为 None——默认不激活，一切既有离线行为与禁网测试不受
    影响；显式提供 Key 后才切真实配图。任何网络失败由 _placeholder_bytes
    捕获回落本地占位，出片永不中断。不改 _placeholder_bytes 分派逻辑
    （见其 docstring）。
    """
    global IMAGE_PROVIDER
    try:
        from .ark_image_provider import build_ark_image_provider
    except Exception:  # 导入期兜底：缺失依赖也不阻塞装配
        IMAGE_PROVIDER = None
        return
    IMAGE_PROVIDER = build_ark_image_provider(env=env)


# 视觉隐喻图形族（Q153）：prompt 关键词哈希映射到 ≥6 个抽象几何构图，
# 每族渲染函数签名统一，颜色一律取自主题派生色，禁止写死色值。
_PLACEHOLDER_FAMILIES = ("flywheel", "stairs", "funnel", "network",
                         "growth", "city", "orbit", "layers")
# 确定性中文停用词（jieba-free 分词的过滤表）。
_PLACEHOLDER_STOPWORDS = (
    "的", "了", "和", "是", "在", "与", "及", "或", "一个", "我们", "你们",
    "他们", "这个", "那个", "并且", "但是", "可以", "需要", "进行", "通过",
    "对于", "关于", "以及", "还有", "同时", "应该", "使用", "采用", "让",
    "把", "被", "从", "到", "为", "以", "等", "中", "上", "下", "不", "都",
    "也", "就", "会", "能", "要", "有", "无", "图", "画面", "风格", "配图",
)


def _placeholder_tokens(prompt):
    """确定性语义摘要：连续中文段切词 + 停用词过滤 + 2 字以下丢弃。

    输出按（长度降序、出现顺序）稳定排序，同 prompt 永远同关键词序列。
    """
    text = "".join(ch if ("\u4e00" <= ch <= "\u9fff" or ch.isalnum())
                   else " " for ch in str(prompt or ""))
    seen, tokens = set(), []
    for seg in text.split():
        if not seg or len(seg) < 2 or seg in _PLACEHOLDER_STOPWORDS:
            continue
        if seg.isdigit() or seg.isascii():
            if len(seg) >= 2 and seg not in seen:
                seen.add(seg)
                tokens.append(seg)
            continue
        # 中文长段滑窗切成 2~3 字词（确定性：固定窗口、固定顺序）
        for size in (3, 2):
            for start in range(0, max(1, len(seg) - size + 1), size):
                word = seg[start:start + size]
                if (len(word) >= size and word not in _PLACEHOLDER_STOPWORDS
                        and word not in seen):
                    seen.add(word)
                    tokens.append(word)
            if tokens:
                break
    order = {word: idx for idx, word in enumerate(tokens)}
    tokens.sort(key=lambda w: (-len(w), order[w]))
    return tokens or ["placeholder"]


def placeholder_family(prompt):
    """prompt -> 图形族 id（同 prompt 恒同族，不同 prompt 高概率异族）。"""
    tokens = _placeholder_tokens(prompt)
    digest = hashlib.sha256("|".join(tokens[:4]).encode("utf-8")).digest()
    return _PLACEHOLDER_FAMILIES[digest[0] % len(_PLACEHOLDER_FAMILIES)]


def content_aware_placeholder(prompt="", seed="placeholder", theme=None,
                              size=(640, 360)):
    """确定性内容关联占位图：prompt 语义摘要 -> 视觉隐喻图形族。

    同 (prompt, seed, theme) 字节一致；prompt 不同 -> 关键词/图形族/
    构图参数不同（可辨识差异）。深浅主题自适应（颜色全部由主题派生）。
    """
    name = resolve_deck_theme(theme)
    family = placeholder_family(prompt)
    tokens = _placeholder_tokens(prompt)
    digest = hashlib.sha256(
        ("%s|%s|%s|%s" % (seed, name, family,
                          "|".join(tokens[:6]))).encode("utf-8")).digest()
    c = _placeholder_colors(name)
    top, bottom = _rgb(c["top"]), _rgb(c["bottom"])
    gold, cyan, ink = _rgb(c["gold"]), _rgb(c["cyan"]), _rgb(c["ink"])
    w, h = size
    image = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(image)
    for y in range(h):
        draw.line([(0, y), (w - 1, y)], fill=_blend(top, bottom, y / max(1, h - 1)))
    # 弱网格背景（所有族共用，随 seed 微移）
    grid = _blend(bottom, ink, 0.14)
    gx = 40 + digest[1] % 3 * 20
    for x in range(gx, w, 80):
        draw.line([(x, 0), (x, h - 1)], fill=grid)
    for y in range(44, h, 72):
        draw.line([(0, y), (w - 1, y)], fill=grid)
    accent_a = _blend(bottom, gold, 0.82)
    accent_b = _blend(bottom, cyan, 0.82)
    line_soft = _blend(bottom, ink, 0.42)
    cx, cy = w // 2, h // 2 + (digest[2] % 21) - 10
    span = min(w, h) * 0.62

    if family == "flywheel":
        # 飞轮：外环 + 轮辐 + 中心毂（循环/闭环/迭代语义）
        r_out, r_in = span // 2, span // 5
        draw.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out],
                     outline=accent_a, width=max(6, w // 90))
        draw.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in],
                     fill=_blend(bottom, gold, 0.9))
        for k in range(4):
            ang = 3.14159 * k / 2 + digest[3] % 4 * 0.22
            dx, dy = cos_sin(ang)
            draw.line([(cx + dx * r_in, cy + dy * r_in),
                       (cx + dx * r_out, cy + dy * r_out)],
                      fill=accent_b, width=max(4, w // 130))
    elif family == "stairs":
        # 阶梯：四级上升台阶（阶段/推进/路线语义）
        steps = 4
        sw = (w * 0.66) // steps
        base_y = int(h * 0.78)
        for k in range(steps):
            x0 = int(w * 0.14) + k * sw
            top_y = base_y - int((h * 0.5) * (k + 1) / steps)
            draw.rectangle([x0, top_y, x0 + sw - 12, base_y],
                           fill=accent_a if k == steps - 1 else _blend(
                               bottom, gold if k % 2 else cyan, 0.45 + k * 0.12),
                           outline=line_soft, width=2)
    elif family == "funnel":
        # 漏斗：逐层收窄梯形（转化/筛选/分层语义）
        layers = 4
        fh = int(h * 0.56)
        top_y = int(h * 0.2)
        for k in range(layers):
            wide = int(w * 0.62 * (1 - k * 0.21))
            narrow = int(w * 0.62 * (1 - (k + 1) * 0.21))
            y0 = top_y + k * fh // layers
            y1 = top_y + (k + 1) * fh // layers
            draw.polygon([(cx - wide // 2, y0), (cx + wide // 2, y0),
                          (cx + narrow // 2, y1), (cx - narrow // 2, y1)],
                         fill=_blend(bottom, gold if k % 2 == 0 else cyan,
                                     0.4 + k * 0.15),
                         outline=line_soft)
    elif family == "network":
        # 网络节点：中心大点 + 环绕小点 + 连线（协同/连接/架构语义）
        r_out = span // 2 - 10
        nodes = 5 + digest[4] % 3
        pts = []
        for k in range(nodes):
            ang = 6.28318 * k / nodes + digest[5] % 5 * 0.15
            dx, dy = cos_sin(ang)
            pts.append((int(cx + dx * r_out), int(cy + dy * r_out)))
        for px, py in pts:
            draw.line([(cx, cy), (px, py)], fill=accent_b, width=3)
        for k, (px, py) in enumerate(pts):
            rr = 14 + digest[(k + 6) % len(digest)] % 10
            draw.ellipse([px - rr, py - rr, px + rr, py + rr],
                         fill=accent_a if k % 2 else _blend(bottom, cyan, 0.7),
                         outline=line_soft, width=2)
        draw.ellipse([cx - 26, cy - 26, cx + 26, cy + 26], fill=accent_a)
    elif family == "growth":
        # 增长曲线：上升折线 + 数据点 + 底部面积（趋势/收益/指标语义）
        x0, x1 = int(w * 0.12), int(w * 0.88)
        y_base = int(h * 0.82)
        n = 6
        pts = []
        for k in range(n):
            t = k / (n - 1)
            wob = (digest[(k + 2) % len(digest)] % 30) / 100.0
            yy = y_base - int((h * 0.52) * (0.18 + 0.82 * t) * (1 + wob * 0.2))
            pts.append((int(x0 + (x1 - x0) * t), yy))
        draw.polygon(pts + [(x1, y_base), (x0, y_base)],
                     fill=_blend(bottom, cyan, 0.3))
        draw.line(pts, fill=accent_a, width=max(5, w // 100))
        for px, py in pts:
            draw.ellipse([px - 9, py - 9, px + 9, py + 9], fill=accent_a)
    elif family == "city":
        # 城市方块：错落楼宇剪影（规模/布局/组织语义）
        base_y = int(h * 0.84)
        x = int(w * 0.1)
        idx = 0
        while x < w * 0.9:
            bw = 40 + digest[(idx + 3) % len(digest)] % 36
            bh = int(h * (0.22 + (digest[(idx + 5) % len(digest)] % 42) / 100.0))
            draw.rectangle([x, base_y - bh, min(x + bw, int(w * 0.9)), base_y],
                           fill=_blend(bottom, gold if idx % 2 else cyan,
                                       0.42 + (idx % 3) * 0.16),
                           outline=line_soft, width=2)
            for wy in range(base_y - bh + 16, base_y - 10, 26):
                draw.line([(x + 8, wy), (x + bw - 10 if x + bw - 10 > x + 8
                                         else x + 10, wy)],
                          fill=_blend(bottom, ink, 0.35), width=2)
            x += bw + 14
            idx += 1
    elif family == "orbit":
        # 轨道：三个交叉椭圆 + 中心核（平台/生态/多线并行语义）
        for k in range(3):
            ang = 3.14159 * k / 3 + digest[6] % 4 * 0.14
            dx, dy = cos_sin(ang)
            rx, ry = span // 2, span // 5
            ex, ey = dx * 14, dy * 14
            draw.ellipse([cx - rx, cy - ry + ey, cx + rx, cy + ry + ey],
                         outline=accent_a if k == 0 else accent_b, width=4)
        draw.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=accent_a)
    else:  # layers
        # 层叠：错位半透明面板（结构/堆叠/体系语义）
        panels = 4
        for k in range(panels):
            off = k * 34
            pw, ph = int(w * 0.52), int(h * 0.16)
            px, py = cx - pw // 2 - off // 2, int(h * 0.24) + off
            draw.rounded_rectangle(
                [px, py, px + pw, py + ph], radius=12,
                fill=_blend(bottom, gold if k % 2 == 0 else cyan,
                            0.35 + k * 0.15),
                outline=line_soft, width=2)
    # 角标刻度（与 Q151-B 既有占位图一致的视觉锚点）
    draw.line([(24, 24), (24, 76)], fill=gold, width=6)
    draw.line([(24, 24), (80, 24)], fill=gold, width=6)
    draw.line([(w - 25, h - 25), (w - 25, h - 79)], fill=cyan, width=6)
    draw.line([(w - 25, h - 25), (w - 81, h - 25)], fill=cyan, width=6)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def cos_sin(ang):
    """轻量三角辅助：返回 (cos, sin)。"""
    return math.cos(ang), math.sin(ang)


# ---------------------------------------------------------------- helpers
def _px(v):
    return Emu(int(round(v * EMU_PX)))


def _pt(v):
    return Pt(v * 0.5)            # 144 px/in, 72 pt/in


def _hex(c):
    c = (c or "").lstrip("#").upper()
    return c if len(c) == 6 else "000000"


def _alpha(parent, pct):
    """Append <a:alpha> to the srgbClr inside parent's a:solidFill."""
    sf = parent.find(qn("a:solidFill"))
    if sf is None:
        return
    clr = sf.find(qn("a:srgbClr"))
    if clr is None:
        return
    clr.append(clr.makeelement(qn("a:alpha"), {"val": str(int(pct * 1000))}))


def _em(ch):
    """Glyph advance of `ch` in em units — fallback only when no font file.

    思源黑体的实测值（size 1000）：CJK 满格 1.0、数字 0.555、句点 0.278、
    % 0.921、括号 0.338、空格 0.224、大写拉丁约 0.608。Noto Sans 的拉丁字形
    与此近似，故兜底模型对两种字体通用。
    """
    o = ord(ch)
    if o >= 0x2E80 or ch in "·—…“”‘’":
        return 1.0
    if ch.isdigit():
        return 0.555
    if ch in ".,:;'!|":
        return 0.278
    if ch == "%":
        return 0.921
    if ch in "+-":
        return 0.555
    if ch in "()[]{}<>/":
        return 0.338
    if ch == " ":
        return 0.224
    return 0.608


_PIL_FONT_CACHE = {}


def _pil_font(size, bold=False, cjk=False):
    """Load the right bundled font for a script (CJK→思源, 拉丁→Noto Sans)."""
    key = (int(round(size)), bool(bold), cjk)
    if key not in _PIL_FONT_CACHE:
        path = (font_file(bold) if cjk else latin_font_file(bold))
        font = None
        if path:
            try:
                font = ImageFont.truetype(path, max(4, key[0]))
            except (OSError, ValueError):
                # unreadable/missing font file -> em-model fallback only.
                # NOTE: never use a bare `except Exception` here: it once
                # silently swallowed a NameError and disabled real-font
                # measurement entirely (text wrapped in PowerPoint).
                font = None
        _PIL_FONT_CACHE[key] = font
    return _PIL_FONT_CACHE[key]


def measure(s, size, bold=False):
    """Real glyph-advance width (px) — per character with its OWN font.

    CJK chars are measured from Source Han Sans CN, Latin/digits from Noto
    Sans, so the overflow protection matches what PowerPoint actually renders
    (it picks the typeface per character by script). The em-model in _em() is
    only the last-resort fallback when a font file is unavailable.
    """
    s = str(s)
    total = 0.0
    for ch in s:
        cjk = is_cjk(ch)
        f = _pil_font(size, bold, cjk=cjk)
        if f is not None:
            total += f.getlength(ch)
        else:
            total += _em(ch) * size
    return total


def est_w(s, size, bold=False):
    return measure(s, size, bold)


def _wrap_est(s, size, w, bold=False):
    """Greedy width wrap via real measurement (CJK breaks anywhere)."""
    lines = []
    for para in str(s).split("\n"):
        cur = ""
        for ch in para:
            if measure(cur + ch, size, bold) <= w or not cur:
                cur += ch
            elif ch in _NO_LINE_START:
                cur += ch          # 禁则：标点不另起一行
            else:
                lines.append(cur)
                cur = ch
        lines.append(cur)
    return lines


def fit_size(s, size, w, h=None, lh=1.35, max_lines=None, min_size=12,
             bold=False, safety=0.97):
    """Largest size <= `size` whose (wrapped) text fits box w x h px.

    Width budget = w * safety (3% headroom for renderer rounding), height
    budget = h. Guards against the 'fixed font overflows / wraps' failure
    mode: long KPI numbers shrink to one line; long paragraphs shrink
    until the wrapped block fits the box.
    """
    s = str(s)
    w_budget = w * safety
    while size > min_size:
        lines = _wrap_est(s, size, w_budget, bold)
        if max_lines is not None and len(lines) > max_lines:
            size -= 2
            continue
        if h is not None and len(lines) * size * lh > h:
            size -= 2
            continue
        break
    # Q163：末行只剩标点（"……目标市场\n。"）是最刺眼的孤字行——再收一档
    # 字号直到末行有实字，最多收到 min_size。
    while size > min_size:
        lines = _wrap_est(s, size, w_budget, bold)
        if len(lines) <= 1:
            break
        if lines[-1].strip("。，、；：！？,.;:!?）)」』】》"):
            break
        size -= 1
    # Q163：末行只剩 1–2 个实字（"…增长飞轮。"折成"…增长飞\n轮。"）同属孤字行。
    # 再收一档字号使每行容量变小、末行回填到 3 字以上；最多收 3 档，避免窄栏
    # 正文被压得过小。
    for _ in range(3):
        if size <= min_size:
            break
        lines = _wrap_est(s, size, w_budget, bold)
        if len(lines) <= 1 or len(lines[-1].strip()) >= 3:
            break
        size -= 1
    return max(size, min_size)


def rect(slide, x, y, w, h, fill=None, alpha=None, radius=None,
         line=None, line_alpha=None, line_w=1.0):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    sp = slide.shapes.add_shape(kind, _px(x), _px(y), _px(w), _px(h))
    if radius:
        try:
            sp.adjustments[0] = min(0.5, float(radius))
        except Exception:
            pass
    if fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = RGBColor.from_string(_hex(fill))
        if alpha is not None:
            _alpha(sp._element.spPr, alpha)
    else:
        sp.fill.background()
    if line:
        sp.line.color.rgb = RGBColor.from_string(_hex(line))
        sp.line.width = Pt(line_w)
        if line_alpha is not None:
            ln = sp._element.spPr.find(qn("a:ln"))
            if ln is not None:
                _alpha(ln, line_alpha)
    else:
        sp.line.fill.background()
    sp.shadow.inherit = False
    return sp


def oval(slide, cx, cy, r, fill, alpha=None):
    sp = slide.shapes.add_shape(MSO_SHAPE.OVAL, _px(cx - r), _px(cy - r),
                                _px(2 * r), _px(2 * r))
    sp.fill.solid()
    sp.fill.fore_color.rgb = RGBColor.from_string(_hex(fill))
    if alpha is not None:
        _alpha(sp._element.spPr, alpha)
    sp.line.fill.background()
    sp.shadow.inherit = False
    return sp


def _colors(pal):
    """Palette with all text colors present (editor 传入的三色 pal 也能渲染)。"""
    colors = dict(DEFAULT_COLORS)
    theme = resolve_deck_theme(pal.get("theme"))
    colors.update(DECK_THEMES[theme]["palette"])
    for key in DEFAULT_COLORS:
        if key in pal:
            colors[key] = pal[key]
    # Q152：模型三色只给 accent，辅色 accent2 派生；渲染器里的 CYAN 一律取
    # accent2，这样"只给一个强调色"也能让整套辅助几何跟着变。
    if pal.get("accent2"):
        colors["cyan"] = pal["accent2"]
    if pal.get("accent"):
        colors["gold"] = pal["accent"]
    # Q161：四类语义色覆盖（主标题/子标题/分割线/正文）——palette 里已算好
    # 的 t_* 优先，未算过时（editor 直传三色）就地推导一次。
    if not pal.get("t_title"):
        _apply_type_colors(pal)
    colors["ink"] = pal.get("t_title") or colors["ink"]
    colors["body"] = pal.get("t_text") or colors["body"]
    colors["gold"] = pal.get("t_rule") or colors["gold"]
    return (colors["ink"], colors["body"], colors["muted"],
            colors["darktxt"], colors["cyan"], colors)


_TYPE_KEY_MAP = {"title": "t_title", "subtitle": "t_sub",
                 "rule": "t_rule", "rule2": "t_rule2", "text": "t_text"}


def _apply_type_colors(pal, overrides=None, explicit_accent2=False):
    """Q161：把四类语义色写进 pal，并让旧键 gold/cyan 跟随分割线。"""
    resolved = resolve_type_colors(pal, overrides, explicit_accent2)
    for src, dst in _TYPE_KEY_MAP.items():
        pal[dst] = resolved[src]
    # gold 是"强调/分割线"的旧别名 → 跟随分割线色（贴底色时已被推到可见）；
    # cyan 是**装饰副色**（统计数字/箭头/第二色带），不跟 rule2——rule2 只是
    # 分割线的收尾段，默认是主色浅调，拿去做装饰会整体褪色。
    pal["gold"] = pal["t_rule"]
    return pal


def _theme_spec(pal):
    return DECK_THEMES[resolve_deck_theme(pal.get("theme"))]


def _master_of(pal):
    """pal["master"] 优先；缺失/非法时回落到旧 theme 映射的母版。"""
    return resolve_master(pal.get("master") or theme_master(pal.get("theme")))


# ------------------------------------------------ Q152 python-pptx 母版后端
class _PptxBackend(object):
    """把 masters.py 需要的 4 个原语映射到 python-pptx 形状。

    alpha 用百分比（0~100），与 python-pptx 的 a:alpha val（千分比）换算。
    """

    def __init__(self, slide):
        self.slide = slide

    def rect(self, x, y, w, h, fill, alpha=100, line=None, line_alpha=100,
             line_w=1.0, radius=None):
        return rect(self.slide, x, y, w, h, fill=fill,
                    alpha=None if alpha >= 100 else alpha,
                    radius=radius, line=line,
                    line_alpha=None if line_alpha >= 100 else line_alpha,
                    line_w=line_w)

    def oval(self, cx, cy, r, fill, alpha=100):
        return oval(self.slide, cx, cy, r, fill,
                    alpha=None if alpha >= 100 else alpha)

    def poly(self, points, fill, alpha=100, line=None, line_alpha=100,
             line_w=1.0):
        """任意多边形（对角切分/折角等母版需要真实三角面）。"""
        pts = [(float(p[0]), float(p[1])) for p in points]
        fb = self.slide.shapes.build_freeform(pts[0][0] * EMU_PX,
                                              pts[0][1] * EMU_PX,
                                              scale=1)
        fb.add_line_segments([(p[0] * EMU_PX, p[1] * EMU_PX) for p in pts[1:]],
                             close=True)
        sp = fb.convert_to_shape()
        if fill:
            sp.fill.solid()
            sp.fill.fore_color.rgb = RGBColor.from_string(_hex(fill))
            if alpha < 100:
                _alpha(sp._element.spPr, alpha)
        else:
            sp.fill.background()
        if line:
            sp.line.color.rgb = RGBColor.from_string(_hex(line))
            sp.line.width = Pt(line_w)
            if line_alpha < 100:
                ln = sp._element.spPr.find(qn("a:ln"))
                if ln is not None:
                    _alpha(ln, line_alpha)
        else:
            sp.line.fill.background()
        sp.shadow.inherit = False
        return sp

    def line(self, x1, y1, x2, y2, fill, alpha=100, width=1.0):
        w = max(1.0, abs(x2 - x1))
        h = max(1.0, abs(y2 - y1))
        return self.rect(min(x1, x2), min(y1, y2), w, h, fill, alpha,
                         line_w=width)


def _backend(slide):
    return _PptxBackend(slide)


def _master_pal(pal):
    """masters.py 只认颜色键：accent/accent2/ink/card + 底色（票根齿孔用）。"""
    ink, body, muted, darktxt, cyan, colors = _colors(pal)
    out = dict(pal)
    out.setdefault("accent", colors.get("gold"))
    out.setdefault("accent2", colors.get("cyan"))
    out.setdefault("ink", colors.get("ink"))
    out.setdefault("card", colors.get("card"))
    out.setdefault("bg_bottom", pal.get("bottom"))
    return out


def _decorate(slide, pal):
    """页面背景装饰骨架：按 pal["master"] 分派到 masters.py（唯一几何定义）。"""
    draw_background(_backend(slide), _master_of(pal), _master_pal(pal))


# Q157 图片母版：pal["_photo_ctx"] 由页面循环注入（role/index/title/base_dir）；
# 缺省时图片母版自动退化为侧栏骨架（无图不空页）。
def _photo_layer(slide, pal, hero: bool):
    from .master_bg_assets import pick_bg_image
    ctx = pal.get("_photo_ctx") or {}
    role = ctx.get("role")
    # 封面/目录：图片在 bg()（渐变之上、骨架之下）铺；
    # quote/section/end：图片在 hero()（无 bg 重绘）铺。
    if hero and role in ("cover", "toc"):
        return
    if not hero and role not in ("cover", "toc"):
        return
    master = _master_of(pal)
    if not master.startswith("photo_"):
        return
    img_path = pick_bg_image(ctx, master, ctx.get("index", 0),
                             ctx.get("base_dir"))
    if not img_path or not os.path.exists(img_path):
        return
    slide.shapes.add_picture(img_path, 0, 0, _px(W), _px(H))
    mp = _master_pal(pal)
    from .palette import is_dark as _isdark
    dark_bg = _isdark(mp.get("bg") or mp.get("bg_top") or "0A1E33")
    bright = 0.4
    try:
        from PIL import Image as _PILImage, ImageStat as _Stat
        with _PILImage.open(img_path) as im:
            bright = sum(_Stat.Stat(im.convert("L")).mean) / 255.0
    except Exception:
        pass
    from .masters_photo import overlay_alpha_for
    base_fill = mp.get("bg") or mp.get("bg_top") or mp.get("accent")
    a = overlay_alpha_for(bright, dark_bg)
    rect(slide, 0, 0, W, H, fill=base_fill, alpha=a)
    if hero:
        # 底部渐进压暗，保证金句/尾页文字可读
        rect(slide, 0, H - 420, W, 420, fill=base_fill, alpha=int(a * 0.55))
    elif role == "toc":
        # Q160：目录项多时会排到图片下半部的亮区（海浪/光斑），单层遮罩不够
        # → 底部再叠一道分带渐隐，无硬边接缝，保证末几行标题可读。
        # 压暗色取"安全端"：深底用 bottom（更暗），浅底用 top（更亮）。
        scrim = ((mp.get("bg_bottom") or mp.get("bottom")) if dark_bg
                 else (mp.get("bg_top") or mp.get("top"))) or base_fill
        _scrim_bottom(slide, scrim, a)


def _scrim_bottom(slide, fill, a, top=400, bands=22):
    """底部渐隐遮罩：分带线性加浓，避免整块 alpha 在图上留硬边。"""
    hh = (H - top) / float(bands)
    # 均值亮度会低估"整体暗但局部有亮带"的图（海浪/光斑）：目录页取一个下限，
    # 保证末几行标题始终落在压得住的底色上。
    sa = max(float(a), 62.0)
    for k in range(bands):
        t = (k + 1) / float(bands)
        al = int(sa * 0.95 * (t ** 1.1))
        if al > 0:
            rect(slide, 0, top + k * hh, W, hh + 1, fill=fill, alpha=al)


def _hero_decor(slide, pal):
    """封面/章节/金句/尾页的标题区装饰：同一份 masters 几何。"""
    _photo_layer(slide, pal, hero=True)
    draw_hero(_backend(slide), _master_of(pal), _master_pal(pal))


def bg(slide, pal):
    """Full-bleed vertical gradient + master-specific decoration skeleton."""
    top = pal.get("top") or pal.get("bg_top") or pal.get("bg") or INK
    bottom = pal.get("bottom") or pal.get("bg_bottom") or INK
    g = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, _px(W), _px(H))
    try:
        g.fill.gradient()
        stops = g.fill.gradient_stops
        n = len(stops)
        for i in range(n):
            stops[i].color.rgb = RGBColor.from_string(
                _hex(top if i == 0 else bottom if i == n - 1 else top))
        # pin the angle via XML: python-pptx's gradient_angle setter writes
        # 270 deg for an input of 90; ang=5400000 (90 deg) puts stop 0 on top
        grad = g._element.spPr.find(qn("a:gradFill"))
        lin = grad.find(qn("a:lin")) if grad is not None else None
        if lin is not None:
            lin.set("ang", "5400000")
    except Exception:
        g.fill.solid()
        g.fill.fore_color.rgb = RGBColor.from_string(_hex(bottom))
    g.line.fill.background()
    g.shadow.inherit = False
    # Q157：图片母版的封面/目录在渐变之上、装饰骨架之下插入全幅图 + 遮罩。
    if _master_of(pal).startswith("photo_"):
        _photo_layer(slide, pal, hero=False)
    _decorate(slide, pal)
    return g


def _set_run(r, text, size, color, bold=False, alpha=None):
    r.text = text
    f = r.font
    f.size = _pt(size)
    f.bold = bold
    f.color.rgb = RGBColor.from_string(_hex(color))
    f.name = FONT_LATIN                 # latin（数字/字母）→ Noto Sans
    rPr = r._r.get_or_add_rPr()
    # ea（CJK）→ 思源黑体；cs（复杂脚本）→ Noto Sans，与 latin 一致
    for tag, fam in (("a:ea", FONT), ("a:cs", FONT_LATIN)):
        e = rPr.find(qn(tag))
        if e is None:
            e = rPr.makeelement(qn(tag), {})
            rPr.append(e)
        e.set("typeface", fam)
    if alpha is not None:
        sf = rPr.find(qn("a:solidFill"))
        if sf is not None:
            clr = sf.find(qn("a:srgbClr"))
            if clr is not None:
                clr.append(clr.makeelement(qn("a:alpha"),
                                           {"val": str(int(alpha * 1000))}))


def _fill_tf(tf, s, size, color, bold, align, anchor, lh, alpha, wrap=True):
    tf.word_wrap = wrap
    try:
        tf.auto_size = MSO_AUTO_SIZE.NONE
    except Exception:
        pass
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for i, ln in enumerate(str(s).split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        try:
            p.line_spacing = max(0.5, lh / 1.2)   # PowerPoint single ~1.2em
        except Exception:
            pass
        _set_run(p.add_run(), ln, size, color, bold, alpha)


def text(slide, x, y, w, h, s, size, color, bold=False,
         align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, lh=1.35, alpha=None,
         fit=False, max_lines=None):
    if fit:
        # single-line elements get a tighter width budget: the viewer's font
        # may be wider than the measured one, and a wrapped KPI number is
        # the worst visual failure
        safety = 0.92 if max_lines == 1 else 0.97
        size = fit_size(s, size, w, h, lh, max_lines=max_lines, bold=bold,
                        safety=safety)
    tb = slide.shapes.add_textbox(_px(x), _px(y), _px(w), _px(h))
    # hard guarantee: max_lines=1 boxes can never wrap, whatever font the
    # viewer substitutes (fit_size keeps them close enough to stay in-card)
    _fill_tf(tb.text_frame, s, size, color, bold, align, anchor, lh, alpha,
             wrap=max_lines != 1)
    return tb


def shape_text(sp, s, size, color, bold=False, align=PP_ALIGN.CENTER,
               anchor=MSO_ANCHOR.MIDDLE, lh=1.0):
    """Text attached to an autoshape (moves with the shape when edited)."""
    _fill_tf(sp.text_frame, s, size, color, bold, align, anchor, lh, None)
    return sp


def header(slide, pal, title, lead=None):
    """母版标题区：几何由 masters.py 决定（对齐/可用宽度/标尺线随母版）。"""
    ink, body, muted, darktxt, cyan, colors = _colors(pal)
    spec = draw_title(_backend(slide), _master_of(pal), _master_pal(pal))
    text(slide, spec["x"], spec["y"], spec["w"], spec["h"], title, spec["size"],
         ink, bold=True, lh=1.2, fit=True, max_lines=1,
         align=(PP_ALIGN.CENTER if spec["align"] == "center" else PP_ALIGN.LEFT))
    # Q160：标题区隔线画在标题框下沿；导语若与之相撞，整体下移让位
    ry = spec.get("_rule_y")
    shift = 0
    if ry is not None and lead and spec.get("lead"):
        shift = max(0, int(round(ry + 14 - spec["lead"]["y"])))
    if lead:
        ls = spec["lead"]
        # Q161：导语用"子标题"语义色（主色同族），不再用中性灰
        text(slide, ls["x"], ls["y"] + shift, ls["w"], 60, lead, ls["size"],
             pal.get("t_sub") or muted, lh=1.35, fit=True)
        return spec["content_top"] + 43 + shift
    return spec["content_top"] + shift


def footer(slide, page, i, n, pal=None):
    """母版页脚：几何（机构名/页码位置）由 masters.py 决定，pal 省略走默认。"""
    pal = pal or {}
    ink, body, muted, darktxt, cyan, colors = _colors(pal)
    # Q161：页脚用**原始 ink**，不跟主标题色——agent 显式改了 title 时，
    # 页码/机构名不该跟着变色。
    foot_ink = pal.get("ink") or ink
    spec = draw_footer(_backend(slide), _master_of(pal), _master_pal(pal))
    align = {"left": PP_ALIGN.LEFT, "right": PP_ALIGN.RIGHT,
             "center": PP_ALIGN.CENTER}[spec["org"][4]]
    ox, oy, ow, oh, _a = spec["org"]
    text(slide, ox, oy, ow, oh, page.get("org", ""), 24, foot_ink, alpha=150,
         lh=1.2, align=align)
    # named so editor.py can refresh page numbers after add/delete/move
    px, py, pw, ph, pa = spec["page"]
    tb = text(slide, px, py, pw, ph, f"{i:02d} / {n:02d}", 24, foot_ink, alpha=150,
              align={"left": PP_ALIGN.LEFT, "right": PP_ALIGN.RIGHT,
                     "center": PP_ALIGN.CENTER}[pa], lh=1.2)
    tb.name = "pptxgen_pageno"


# ------------------------------------------------------------- renderers
def render_cover(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    # Q156 封面突出：主标题超大字号、上下强分隔、母版 hero 装饰充分展现。
    rect(slide, MARGIN, 300, 220, 14, fill=pal["gold"])
    # 主标题：更靠上、字号加大（92→120），层级高于正文
    text(slide, MARGIN, 330, W - 2 * MARGIN, 210, page["title"], 120, INK,
         bold=True, lh=1.12, fit=True, max_lines=1)
    # 副标题紧随主标题，对比色高亮（accent 而非旧 muted 灰）
    if page.get("subtitle"):
        # Q161：封面副标题走"子标题"语义色（主色同族，深底为浅调）
        text(slide, MARGIN, 560, W - 2 * MARGIN, 66, page["subtitle"], 42,
             pal.get("t_sub") or CYAN, lh=1.3, fit=True, max_lines=1)
    # key-number chips (content-driven: page["chips"])——更大、更醒目
    x, y = MARGIN, 660
    for t in page.get("chips", []):
        tw = est_w(t, 32)
        cw = tw + 64
        chip = rect(slide, x, y, cw, 72, fill=INK, alpha=14, radius=0.5,
                    line=pal["gold"], line_alpha=95, line_w=2.0)
        shape_text(chip, t, 32, INK)
        x += cw + 26
    meta = "   ·   ".join(t for t in (page.get("date"), page.get("org")) if t)
    if meta:
        text(slide, MARGIN, 820, W - 2 * MARGIN, 48, meta, 32, MUTED,
             alpha=235, lh=1.3)
    # 封面底部强对比基线：accent 细条 + 全宽基线，突出"从业务目标到可控落地"
    rect(slide, MARGIN, 900, W - 2 * MARGIN, 3, fill=pal["gold"], alpha=90)
    rect(slide, MARGIN, 903, 120, 8, fill=CYAN, alpha=70)


def render_section(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    text(slide, MARGIN, 230, 900, 300, page.get("no", f"{i:02d}"), 210,
         pal["gold"], bold=True, lh=1.1)
    rect(slide, MARGIN, 500, 130, 10, fill=pal["gold"])
    text(slide, MARGIN, 546, W - 2 * MARGIN - 200, 120, page["title"], 78,
         INK, bold=True, lh=1.2, fit=True, max_lines=1)
    if page.get("lead"):
        text(slide, MARGIN, 700, W - 2 * MARGIN - 240, 70, page["lead"], 34,
             pal.get("t_sub") or MUTED, lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_stats(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"]
    cols = min(len(stats), 4)
    gap = 36
    cw = (W - 2 * MARGIN - gap * (cols - 1)) // cols

    def _card_h(s):
        # content: strip@30 + num slot(74..218) + label slot(218..274) + desc
        d = s.get("desc", "")
        d_h = 0
        if d:
            ds = fit_size(d, 25, cw - 52, 130, 1.3)
            d_h = len(_wrap_est(d, ds, (cw - 52) * 0.97)) * ds * 1.3
        return int(274 + d_h + 34)

    ch = max(_card_h(s) for s in stats)
    avail_bot = FOOTER_Y - 60
    y = top + 56 + max(0, (avail_bot - top - 56 - ch) // 2)
    x = MARGIN
    for s in stats:
        rect(slide, x, y, cw, ch, fill=INK, alpha=12, radius=26.0 / ch,
             line=INK, line_alpha=30, line_w=1.0)
        rect(slide, x + 26, y + 30, 60, 6, fill=pal["gold"])
        text(slide, x + 26, y + 74, cw - 52, 140, s["num"], 104, pal["gold"],
             bold=True, lh=1.15, fit=True, max_lines=1)
        text(slide, x + 26, y + 218, cw - 52, 50, s["label"], 32, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        if s.get("desc"):
            text(slide, x + 26, y + 274, cw - 52, ch - 274 - 28, s["desc"],
                 25, BODY, lh=1.3, fit=True)
        x += cw + gap
    footer(slide, page, i, n, pal)


def render_bullets(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = page["items"]
    if not _master_of(pal).startswith("photo_"):
        # 几何母版：内容区有母版装饰，铺面板会与之打架 → 沿用行式排版
        avail = FOOTER_Y - 40 - top
        rh = min(190, avail // max(1, len(items)))
        y = top + 16
        for idx, it in enumerate(items):
            dot = oval(slide, MARGIN + 36, y + 42, 34, pal["gold"])
            shape_text(dot, str(idx + 1), 30, DARKTXT, bold=True)
            rect(slide, MARGIN + 80, y + 16, 3, rh - 52, fill=CYAN, alpha=55)
            text(slide, MARGIN + 96, y, W - MARGIN - 96 - MARGIN, 60,
                 it["h"], 38, INK, bold=True, lh=1.25, fit=True, max_lines=1)
            text(slide, MARGIN + 96, y + 56, W - MARGIN - 96 - MARGIN, 110,
                 it.get("d", ""), 28, BODY, lh=1.35, fit=True)
            y += rh
        footer(slide, page, i, n, pal)
        return
    # 图片母版：内容区是干净渐变 → 卡片行铺满版面，对齐由构造保证
    avail = max(180, FOOTER_Y - 60 - top)
    rows = max(1, len(items))
    gap = 18
    # 行高按可用高度均分（上限 230），整组垂直居中：版面被填满而不是挤在顶部
    rh = min(210, int(avail / rows))
    ph = rh - gap
    y0 = top + 16 + max(0, (avail - rows * rh) // 2)
    head = 46 if ph >= 190 else 40 if ph >= 150 else 34
    bsz = 30 if ph >= 190 else 28 if ph >= 150 else 24
    rad = 30 if ph >= 150 else 26
    x0, x1 = MARGIN, W - MARGIN
    for idx, it in enumerate(items):
        y = y0 + idx * rh
        rect(slide, x0, y, x1 - x0, ph, fill=INK, alpha=7,
             radius=18.0 / ph, line=INK, line_alpha=20, line_w=1.0)
        cx, cy = x0 + 44 + rad, y + ph / 2
        dot = oval(slide, cx, cy, rad, pal["gold"])
        shape_text(dot, str(idx + 1), 28, DARKTXT, bold=True)
        # 标题与正文同一起点 tx，整体在面板内垂直居中 → 对齐由构造保证
        tx = cx + rad + 44
        tw = x1 - tx - 44
        block_h = head * 1.3 + ((bsz * 1.35 + 12) if it.get("d") else 0)
        by = cy - block_h / 2
        text(slide, tx, by, tw, head * 1.4, it["h"], head, INK, bold=True,
             lh=1.25, fit=True, max_lines=1)
        if it.get("d"):
            text(slide, tx, by + head * 1.3 + 12, tw,
                 max(30, ph - head * 1.3 - 40), it["d"], bsz, BODY,
                 lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_twocol(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    cols = [page["left"], page["right"]]
    gap = 48
    cw = (W - 2 * MARGIN - gap) // 2
    bottom = FOOTER_Y - 60
    strip = [CYAN, pal["gold"]]
    item_h = 92
    n_max = max(len(c["items"]) for c in cols)
    card_h = 150 + n_max * item_h + 36
    y0 = top + 12 + max(0, (bottom - top - 12 - card_h) // 2)
    for k, col in enumerate(cols):
        x = MARGIN + k * (cw + gap)
        rect(slide, x, y0, cw, card_h, fill=INK, alpha=12,
             radius=26.0 / card_h, line=INK, line_alpha=28, line_w=1.0)
        rect(slide, x, y0, cw, 10, fill=strip[k], radius=0.5)
        text(slide, x + 36, y0 + 52, cw - 72, 64, col["h"], 40, strip[k],
             bold=True, lh=1.25, fit=True, max_lines=1)
        for j, it in enumerate(col["items"]):
            yy = y0 + 150 + j * item_h + (item_h - 44) // 2
            oval(slide, x + 46, yy + 20, 7, strip[k])
            text(slide, x + 70, yy, cw - 106, 44, it, 28, BODY, lh=1.34,
                 fit=True)
    footer(slide, page, i, n, pal)


def render_image(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    box_top = top + 16
    box_bottom = FOOTER_Y - 90
    avail_h = box_bottom - box_top
    cap_h = 76 if page.get("caption") else 0
    if img_path and os.path.exists(img_path):
        img = Image.open(img_path)
        max_iw, max_ih = W - 2 * MARGIN, avail_h - 56 - cap_h
        r = min(max_iw / img.width, max_ih / img.height)
        iw, ih = int(img.width * r), int(img.height * r)
        # card hugs the image (no giant side voids for wide/short charts)
        card_w = min(W - 2 * MARGIN, iw + 56)
        card_h = ih + 56 + cap_h
        cx = MARGIN + (W - 2 * MARGIN - card_w) // 2
        cy = box_top + max(0, (avail_h - card_h) // 2)
        rect(slide, cx, cy, card_w, card_h, fill="FFFFFF",
             radius=26.0 / card_h, line=pal["gold"], line_alpha=120, line_w=1.0)
        slide.shapes.add_picture(img_path, _px(cx + (card_w - iw) // 2),
                                 _px(cy + 28), _px(iw), _px(ih))
        if page.get("caption"):
            text(slide, cx + 28, cy + card_h - 62, card_w - 56, 44,
                 page["caption"], 26, "5A6B7E", lh=1.3, fit=True, max_lines=1)
    else:
        card_h = avail_h
        rect(slide, MARGIN, box_top, W - 2 * MARGIN, card_h, fill="FFFFFF",
             radius=26.0 / card_h, line=pal["gold"], line_alpha=120, line_w=1.0)
        _img_panel(slide, MARGIN + 28, box_top + 28, W - 2 * MARGIN - 56,
                   card_h - 56, None, pal)
    footer(slide, page, i, n, pal)


def render_end(slide, page, i, n, pal, img_path):
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    rect(slide, W // 2 - 75, 468, 150, 10, fill=pal["gold"])
    text(slide, MARGIN, 540, W - 2 * MARGIN, 130, page.get("title", "谢谢观看"),
         84, INK, bold=True, align=PP_ALIGN.CENTER, lh=1.2, fit=True,
         max_lines=1)
    if page.get("subtitle"):
        # Q161：尾页副标题同样走"子标题"语义色，全 deck 一致
        text(slide, MARGIN, 680, W - 2 * MARGIN, 64, page["subtitle"], 36,
             pal.get("t_sub") or BODY, align=PP_ALIGN.CENTER, lh=1.3,
             fit=True, max_lines=1)
    if page.get("contact"):
        text(slide, MARGIN, 800, W - 2 * MARGIN, 48, page["contact"], 30,
             MUTED, alpha=230, align=PP_ALIGN.CENTER, lh=1.3, fit=True,
             max_lines=1)


# ---------------------------------------------------------- table helpers
def _plain_table(tbl):
    """Strip the default python-pptx table style (we paint every cell)."""
    tbl.first_row = False
    tbl.horz_banding = False
    tblPr = tbl._tbl.tblPr
    for el in tblPr.findall(qn("a:tableStyleId")):
        tblPr.remove(el)
    sid = tblPr.makeelement(qn("a:tableStyleId"), {})
    sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"   # No Style, No Grid
    tblPr.append(sid)


def _is_num(s):
    t = str(s).strip().replace(",", "").replace("¥", "").replace("$", "")
    if t.endswith("%"):
        t = t[:-1]
    if t.startswith("+"):
        t = t[1:]
    try:
        float(t)
        return True
    except ValueError:
        return False


def _cell_text(cell, s, size, color, bold=False, align=PP_ALIGN.LEFT,
               col_w=None, row_h=None):
    """Write one table cell with margins, vertical centering and font fit."""
    tf = cell.text_frame
    tf.word_wrap = True
    try:
        tf.auto_size = MSO_AUTO_SIZE.NONE
    except Exception:
        pass
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = cell.margin_right = _px(14)
    cell.margin_top = cell.margin_bottom = _px(6)
    if col_w and row_h:
        while size > 14:
            lines = _wrap_est(s, size, col_w - 28, bold)
            if len(lines) * size * 1.25 <= row_h - 12:
                break
            size -= 2
    for i, ln in enumerate(str(s).split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        try:
            p.line_spacing = 1.1
        except Exception:
            pass
        _set_run(p.add_run(), ln, size, color, bold, None)


def _img_panel(slide, x, y, w, h, img_path, pal, radius_frac=26.0, seed=None,
               image_prompt=None):
    """Exhibit card with a fitted image; deterministic local placeholder when
    the file is missing (no external link, no network request).

    Q153: image_prompt 非空时占位图走内容关联族（content_aware_placeholder），
    同 prompt 恒同图；IMAGE_PROVIDER 注入后无需改签名即切真实配图。
    """
    ink, body, muted, darktxt, cyan, colors = _colors(pal)
    rect(slide, x, y, w, h, fill=pal["top"], radius=radius_frac / max(h, 1),
         line=pal["gold"], line_alpha=110, line_w=1.0)
    pad = 20
    ix, iy = x + pad, y + pad
    iw, ih = w - 2 * pad, h - 2 * pad
    # Q164：实景图槽一律 cover 裁切填满（居中裁切），不拉伸、不留黑边。
    if img_path and os.path.exists(img_path):
        src = img_path
    else:
        # 真实插入一张 PICTURE（而非空框）；缺图时是中性灰片，不是图标。
        src = io.BytesIO(_placeholder_bytes(seed or "pptxgen-placeholder",
                                            image_prompt, pal, (iw, ih)))
    slide.shapes.add_picture(_cover_image_bytes(src, iw, ih),
                             _px(ix), _px(iy), _px(iw), _px(ih))


def _placeholder_bytes(seed, image_prompt, pal, size):
    """按是否有 image_prompt 分派：内容关联占位 / 旧版主题占位。

    IMAGE_PROVIDER 钩子：非 None 时交给外部 provider（未来真实文生图），
    provider 异常时回落本地确定性占位，永不阻塞出片。
    """
    theme = pal.get("theme")
    if image_prompt and callable(IMAGE_PROVIDER):
        try:
            blob = IMAGE_PROVIDER(str(image_prompt), str(seed), theme)
            if isinstance(blob, (bytes, bytearray)) and blob:
                return bytes(blob)
        except Exception:
            pass  # provider 故障回落，出片不中断
    # Q164：实景图槽缺图 → 中性灰片 + 登记待补图；不再用抽象图形族冒充。
    if image_prompt:
        PHOTO_MISSING.append(str(image_prompt))
    return neutral_photo_placeholder(size=(int(size[0]), int(size[1])),
                                     theme=theme)


def render_table(slide, page, i, n, pal, img_path):
    """Data table: VI-brand header row, zebra body, numeric right-align."""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    head, rows = page["head"], page["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, W - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    if page.get("caption"):
        area_bot -= 60
    nrow = len(rows) + 1
    rh = max(44, min(92, (area_bot - area_top) // nrow))
    # column widths proportional to the widest content per column
    weights = []
    for c in range(ncol):
        m = measure(str(head[c]), 26, True)
        for r in rows:
            m = max(m, measure(str(r[c]), 24, False))
        weights.append(m)
    tot = sum(weights) or 1
    # 每列先留最小宽度再按权重分剩余量，避免长文本权重集中时末列变负宽度。
    floor = min(120, area_w // max(1, ncol))
    extra = max(0, area_w - floor * ncol)
    col_w = [floor + int(extra * wgt / tot) for wgt in weights]
    col_w[-1] += area_w - sum(col_w)
    gf = slide.shapes.add_table(nrow, ncol, _px(area_x), _px(area_top),
                                _px(area_w), _px(rh * nrow))
    tbl = gf.table
    _plain_table(tbl)
    for c in range(ncol):
        tbl.columns[c].width = _px(col_w[c])
    tbl.rows[0].height = _px(rh + 6)
    for r in range(1, nrow):
        tbl.rows[r].height = _px(rh)
    for c, htxt in enumerate(head):
        cell = tbl.cell(0, c)
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor.from_string(_hex(pal["gold"]))
        _cell_text(cell, htxt, 26, colors["darktxt"], bold=True,
                   align=PP_ALIGN.CENTER, col_w=col_w[c], row_h=rh + 6)
    for r, row in enumerate(rows, 1):
        for c in range(ncol):
            val = str(row[c])
            cell = tbl.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(
                colors["card"] if r % 2 else colors["card_alt"])
            if _is_num(val):
                align = PP_ALIGN.RIGHT
            elif c == 0:
                align = PP_ALIGN.LEFT
            else:
                align = PP_ALIGN.CENTER
            _cell_text(cell, val, 24, colors["table_ink"], align=align,
                       col_w=col_w[c], row_h=rh)
    # accent rule under the header row
    rect(slide, area_x, area_top + rh + 6, area_w, 4, fill=pal["gold"])
    if page.get("caption"):
        text(slide, area_x, area_top + rh * nrow + 18, area_w, 44,
             page["caption"], 24, MUTED, lh=1.3, fit=True, max_lines=1)
    footer(slide, page, i, n, pal)


def render_image_text(slide, page, i, n, pal, img_path):
    """Image + text side by side (page["side"] = "left" | "right")."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 60
    gap = 56
    img_w = int((W - 2 * MARGIN - gap) * 0.52)
    txt_w = W - 2 * MARGIN - gap - img_w
    side = page.get("side", "left")
    ix = MARGIN if side == "left" else MARGIN + txt_w + gap
    tx = MARGIN if side == "right" else MARGIN + img_w + gap
    _img_panel(slide, ix, top + 16, img_w, bottom - top - 16, img_path, pal,
               seed=page.get("_placeholder_seed"),
               image_prompt=page.get("image_prompt"))
    y = top + 44
    if page.get("h"):
        text(slide, tx, y, txt_w, 60, page["h"], 40, INK, bold=True,
             lh=1.25, fit=True, max_lines=1)
        y += 78
    pts = page.get("points", [])
    chips = page.get("chips") or []
    area_bot = bottom - 84 if chips else bottom - 16
    slot = (area_bot - y) // max(1, len(pts))
    for j, pt in enumerate(pts):
        py = y + j * slot
        if isinstance(pt, dict):
            oval(slide, tx + 10, py + 20, 7, pal["gold"])
            text(slide, tx + 34, py, txt_w - 34, 52, pt.get("h", ""), 30,
                 INK, bold=True, lh=1.25, fit=True, max_lines=1)
            if pt.get("d"):
                text(slide, tx + 34, py + 58, txt_w - 34, slot - 66, pt["d"],
                     26, BODY, lh=1.35, fit=True)
        else:
            oval(slide, tx + 10, py + 18, 7, pal["gold"])
            text(slide, tx + 34, py, txt_w - 34, slot - 16, str(pt), 28,
                 BODY, lh=1.34, fit=True)
    chips = page.get("chips") or []
    if chips:
        cx = tx
        for t in chips:
            cw_ = est_w(t, 26) + 48
            if cx + cw_ > tx + txt_w:
                break
            rect(slide, cx, bottom - 76, cw_, 56, fill=INK, alpha=14,
                 radius=0.5, line=pal["gold"], line_alpha=70, line_w=1.0)
            text(slide, cx + 24, bottom - 76 + 14, cw_ - 48, 30, t, 26, INK,
                 lh=1.2, fit=True, max_lines=1)
            cx += cw_ + 20
    footer(slide, page, i, n, pal)


def render_image_grid(slide, page, i, n, pal, img_path):
    """2~4 images in a grid, each with its own caption."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 80
    if page.get("caption"):
        bottom -= 56
    imgs = page.get("images") or ([page["image"]] if page.get("image") else [])
    paths = page.get("_img_paths") or ([img_path] if img_path else [])
    k = len(imgs)
    if k == 4:
        cols, rows_n = 2, 2
    elif k == 3:
        cols, rows_n = 3, 1
    elif k == 2:
        cols, rows_n = 2, 1
    else:
        cols, rows_n = 1, 1
    gap = 36
    cw = (W - 2 * MARGIN - gap * (cols - 1)) // cols
    ch = (bottom - top - gap * (rows_n - 1)) // rows_n
    for idx in range(cols * rows_n):
        r, c = divmod(idx, cols)
        x = MARGIN + c * (cw + gap)
        y = top + r * (ch + gap)
        p = paths[idx] if idx < len(paths) else None
        prompts = page.get("_image_prompts") or []
        _img_panel(slide, x, y, cw, ch - 66, p, pal,
                   seed="%s-%d" % (page.get("_placeholder_seed") or "grid", idx),
                   image_prompt=prompts[idx] if idx < len(prompts)
                   else page.get("image_prompt"))
        cap = imgs[idx] if idx < k else None
        cap = cap.get("caption", "") if isinstance(cap, dict) else ""
        if cap:
            text(slide, x, y + ch - 58, cw, 48, cap, 24, MUTED,
                 lh=1.3, fit=True, max_lines=1)
    if page.get("caption"):
        text(slide, MARGIN, bottom + 8, W - 2 * MARGIN, 44, page["caption"],
             24, MUTED, lh=1.3, fit=True, max_lines=1)
    footer(slide, page, i, n, pal)


def render_timeline(slide, page, i, n, pal, img_path):
    """Horizontal timeline: time + title + description per node."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = page["items"]
    k = len(items)
    axis_y = top + 210
    rect(slide, MARGIN + 30, axis_y, W - 2 * MARGIN - 60, 4, fill=INK,
         alpha=60)
    span = (W - 2 * MARGIN - 80) // k
    for idx, it in enumerate(items):
        cx = MARGIN + 40 + span * idx + span // 2
        oval(slide, cx, axis_y + 2, 18, pal["gold"])
        oval(slide, cx, axis_y + 2, 9, pal["top"])
        bw = span - 28
        bx = cx - bw // 2
        text(slide, bx, axis_y - 96, bw, 44, it.get("t", ""), 26,
             pal["gold"], bold=True, align=PP_ALIGN.CENTER, lh=1.2,
             fit=True, max_lines=1)
        text(slide, bx, axis_y + 44, bw, 56, it.get("h", ""), 32, INK,
             bold=True, align=PP_ALIGN.CENTER, lh=1.25, fit=True,
             max_lines=1)
        if it.get("d"):
            text(slide, bx, axis_y + 108, bw, 120, it["d"], 22, BODY,
                 align=PP_ALIGN.CENTER, lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_process(slide, page, i, n, pal, img_path):
    """Step flow: numbered cards with chevrons between them."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    avail_bot = FOOTER_Y - 90
    steps = page["steps"]
    k = len(steps)
    gap = 76
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    ch = 390
    y = top + 30 + max(0, (avail_bot - top - 30 - ch) // 2)
    for idx, st in enumerate(steps):
        x = MARGIN + idx * (cw + gap)
        rect(slide, x, y, cw, ch, fill=INK, alpha=12, radius=0.06,
             line=INK, line_alpha=30, line_w=1.0)
        rect(slide, x + 30, y + 34, 64, 64, fill=pal["gold"], radius=0.5)
        text(slide, x + 30, y + 48, 64, 40, f"{idx + 1}", 32, DARKTXT,
             bold=True, align=PP_ALIGN.CENTER, lh=1.2)
        text(slide, x + 30, y + 126, cw - 60, 60, st.get("h", ""), 34, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        if st.get("d"):
            text(slide, x + 30, y + 196, cw - 60, ch - 226, st["d"], 26,
                 BODY, lh=1.35, fit=True)
        if idx < k - 1:
            ch_shape = slide.shapes.add_shape(
                MSO_SHAPE.CHEVRON, _px(x + cw + 18), _px(y + ch // 2 - 18),
                _px(40), _px(36))
            ch_shape.fill.solid()
            ch_shape.fill.fore_color.rgb = RGBColor.from_string(
                _hex(pal["gold"]))
            ch_shape.line.fill.background()
            ch_shape.shadow.inherit = False
    footer(slide, page, i, n, pal)


def render_quote(slide, page, i, n, pal, img_path):
    """Full-page statement / quote."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    text(slide, MARGIN, 150, 400, 300, "\u201c", 200, pal["gold"],
         alpha=90, lh=1.0)
    text(slide, MARGIN + 90, 330, W - 2 * MARGIN - 180, 420,
         page["quote"], 48, INK, lh=1.5, fit=True)
    rect(slide, MARGIN + 90, 800, 120, 8, fill=pal["gold"])
    if page.get("author"):
        text(slide, MARGIN + 90, 840, W - 2 * MARGIN - 180, 56,
             page["author"], 32, BODY, bold=True, lh=1.3, fit=True,
             max_lines=1)
    if page.get("title"):
        text(slide, MARGIN + 90, 900, W - 2 * MARGIN - 180, 48,
             page["title"], 26, MUTED, lh=1.3, fit=True, max_lines=1)


def render_toc(slide, page, i, n, pal, img_path):
    """Agenda / table of contents with numbered entries."""
    INK, BODY, MUTED, DARKTXT, CYAN, _ = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page.get("title", "目录"), page.get("lead"))
    items = page["items"]
    bottom = FOOTER_Y - 70
    avail = max(140, bottom - top)
    # Q160 分栏：页内 columns 显式指定优先；否则 ≤6 项单列（2 列会出现
    # 3+2 的残缺列），≥7 项自动两列，列内自上而下、左右等宽等高。
    ncol = page.get("columns")
    if ncol not in (1, 2):
        ncol = 2 if len(items) >= 7 else 1
    rows = (len(items) + ncol - 1) // ncol
    gap_x = 96 if ncol == 2 else 0
    col_w = (W - 2 * MARGIN - gap_x * (ncol - 1)) // ncol
    rh = avail / max(1, rows)
    # 字号随行高自适应：行越少字越大，行数多时收回
    num_sz = 64 if rh >= 150 else 54 if rh >= 118 else 46
    lab_sz = 42 if rh >= 150 else 36 if rh >= 118 else 32
    desc_sz = 28 if rh >= 150 else 25
    num_w = 130 if ncol == 1 else 112
    if ncol == 2:
        # 分栏竖线：两列之间的留白中线，把"分栏"这件事画实
        gx = MARGIN + col_w + gap_x // 2
        rect(slide, gx, top + 16, 1, max(40, rows * rh - 32), fill=INK,
             alpha=16)
    for idx, it in enumerate(items):
        c, r = divmod(idx, rows)
        x = MARGIN + c * (col_w + gap_x)
        y = top + r * rh
        cy = y + rh / 2
        h = it.get("h", "") if isinstance(it, dict) else str(it)
        d = it.get("d", "") if isinstance(it, dict) else ""
        text(slide, x, cy - 60, num_w, 120, f"{idx + 1:02d}", num_sz,
             pal["gold"], bold=True, anchor=MSO_ANCHOR.MIDDLE, lh=1.1,
             fit=True, max_lines=1)
        lab_w = col_w - num_w
        block_h = lab_sz * 1.3 + ((desc_sz * 1.35 + 12) if d else 0)
        by = cy - block_h / 2
        text(slide, x + num_w, by, lab_w, lab_sz * 1.4, h, lab_sz, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        if d:
            # Q160：目录项说明用 BODY 而非 MUTED——图片母版目录页下半部
            # 压在背景图亮区上，MUTED 会糊掉，BODY 才够读。
            # 高度按"到分隔线为止"收口，说明写长也不会压线。
            dy = by + lab_sz * 1.3 + 12
            dh = max(30, min(rh - lab_sz * 1.3 - 30, y + rh - 12 - dy))
            text(slide, x + num_w, dy, lab_w, dh, d, desc_sz, BODY,
                 lh=1.35, fit=True)
        rect(slide, x, y + rh - 6, col_w, 1, fill=INK, alpha=20)
    footer(slide, page, i, n, pal)


# --------------------------------------------------------- Q151 variants
def _bullets_points(page):
    items = page.get("items") or []
    return items or [{"h": page.get("title", "要点"),
                      "d": page.get("lead", "围绕业务场景展开具体动作。")}]


def render_bullets_cards(slide, page, i, n, pal, img_path):
    """卡片网格：2 列 × N 行，每卡独立边框/序号/标题/描述。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _bullets_points(page)[:4]
    rows = (len(items) + 1) // 2
    gap = 28
    cw = (W - 2 * MARGIN - gap) // 2
    avail = FOOTER_Y - 70 - top
    ch = min(320, (avail - gap * (rows - 1)) // rows)
    y0 = top + 18 + max(0, (avail - rows * ch - gap * (rows - 1)) // 2)
    for idx, item in enumerate(items):
        r, c = divmod(idx, 2)
        x, y = MARGIN + c * (cw + gap), y0 + r * (ch + gap)
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=94, radius=0.08,
             line=pal["gold"], line_alpha=70, line_w=1.0)
        rect(slide, x, y, cw, 8, fill=pal["gold"] if c == 0 else CYAN)
        text(slide, x + 28, y + 24, 100, 70, f"{idx + 1:02d}", 52, pal["gold"],
             bold=True, lh=1.1, fit=True, max_lines=1)
        text(slide, x + 28, y + 106, cw - 56, 56, item.get("h", ""), 34, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        text(slide, x + 28, y + 174, cw - 56, ch - 200, item.get("d", ""), 25,
             colors["table_ink"], lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_bullets_image_text(slide, page, i, n, pal, img_path):
    """图文组合（生产可选）：把要点改成单图 + 正文，图片为确定性占位。"""
    points = _bullets_points(page)
    adapted = dict(page)
    adapted["h"] = page.get("title", "")
    adapted["points"] = [{"h": item.get("h", ""), "d": item.get("d", "")}
                         for item in points]
    adapted["chips"] = [item.get("h", "") for item in points[:2]]
    adapted["_placeholder_seed"] = "image-text-%s" % page.get("title", "")
    render_image_text(slide, adapted, i, n, pal, img_path)


def render_bullets_image_grid(slide, page, i, n, pal, img_path):
    """图文组合（生产可选）：把要点改成 2~4 图网格，每图带要点标题。"""
    points = _bullets_points(page)
    adapted = dict(page)
    adapted["images"] = [{"caption": item.get("h", "")} for item in points[:4]]
    adapted.pop("image", None)
    adapted["_placeholder_seed"] = "image-grid-%s" % page.get("title", "")
    render_image_grid(slide, adapted, i, n, pal, None)


def render_stats_compare(slide, page, i, n, pal, img_path):
    """横向对比：指标名 + 条形 + 数值，几何与卡片网格完全不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"]
    k = len(stats)
    bottom = FOOTER_Y - 80
    row_h = min(150, (bottom - top - 30) // max(1, k))
    bar_x, bar_w = MARGIN + 300, W - 2 * MARGIN - 520
    for idx, stat in enumerate(stats):
        y = top + 30 + idx * row_h
        text(slide, MARGIN, y + 8, 280, 56, stat["label"], 30, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        rect(slide, bar_x, y + 16, bar_w, 42, fill=colors["card"], alpha=60,
             radius=0.5)
        frac = max(0.18, 1.0 - idx * 0.22)
        rect(slide, bar_x, y + 16, int(bar_w * frac), 42,
             fill=pal["gold"] if idx % 2 == 0 else CYAN, alpha=88, radius=0.5)
        text(slide, bar_x + bar_w + 24, y + 8, 180, 56, stat["num"], 34,
             pal["gold"], bold=True, lh=1.15, fit=True, max_lines=1)
        if stat.get("desc"):
            text(slide, MARGIN, y + 70, W - 2 * MARGIN, row_h - 80,
                 stat["desc"], 23, colors["table_ink"], lh=1.3, fit=True)
    footer(slide, page, i, n, pal)


def render_twocol_stack(slide, page, i, n, pal, img_path):
    """上下分栏：左右两栏改为两条整宽横带，条目横向排布。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 60
    band_h = (bottom - top - 28) // 2
    for row, col in enumerate((page["left"], page["right"])):
        y = top + 14 + row * (band_h + 28)
        rect(slide, MARGIN, y, W - 2 * MARGIN, band_h, fill=colors["card"],
             alpha=94, radius=0.04, line=pal["gold"], line_alpha=60, line_w=1.0)
        rect(slide, MARGIN, y, 12, band_h, fill=CYAN if row == 0 else pal["gold"])
        text(slide, MARGIN + 36, y + 18, 320, 60, col["h"], 36, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        items = col["items"][:4]
        slot = (W - 2 * MARGIN - 420) // max(1, len(items))
        for j, item in enumerate(items):
            x = MARGIN + 400 + j * slot
            rect(slide, x, y + 24, slot - 18, band_h - 48,
                 fill=colors["card_alt"], radius=0.08)
            text(slide, x + 12, y + 36, slot - 42, band_h - 72, str(item), 24,
                 colors["table_ink"], lh=1.3, fit=True)
        if row == 0:
            rect(slide, MARGIN + 20, y + band_h + 12,
                 W - 2 * MARGIN - 40, 3, fill=pal["gold"], alpha=50)
    footer(slide, page, i, n, pal)


def render_image_text_overlay(slide, page, i, n, pal, img_path):
    """覆盖式图文：左侧整幅图 + 右侧独立说明面板（与 side 变体几何不同）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 60
    img_w = int((W - 2 * MARGIN - 40) * 0.58)
    _img_panel(slide, MARGIN, top + 16, img_w, bottom - top - 16, img_path,
               pal, radius_frac=0.03, seed=page.get("_placeholder_seed") or "overlay")
    px = MARGIN + img_w + 40
    pw = W - MARGIN - px
    rect(slide, px, top + 16, pw, bottom - top - 16, fill=colors["card"],
         alpha=96, radius=0.05, line=pal["gold"], line_alpha=80, line_w=1.0)
    y = top + 44
    if page.get("h"):
        text(slide, px + 30, y, pw - 60, 60, page["h"], 36, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        y += 76
    for pt in page.get("points", [])[:4]:
        h = pt.get("h", "") if isinstance(pt, dict) else str(pt)
        d = pt.get("d", "") if isinstance(pt, dict) else ""
        oval(slide, px + 42, y + 18, 8, pal["gold"])
        text(slide, px + 64, y, pw - 94, 46, h, 27, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        if d:
            text(slide, px + 64, y + 50, pw - 94, 80, d, 23,
                 colors["table_ink"], lh=1.35, fit=True)
        y += 138
    footer(slide, page, i, n, pal)


def render_image_grid_mosaic(slide, page, i, n, pal, img_path):
    """马赛克网格：左大图 + 右侧两张小图，与等分网格几何不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 100
    gap = 28
    big_w = int((W - 2 * MARGIN - gap) * 0.62)
    small_w = W - 2 * MARGIN - gap - big_w
    small_h = (bottom - top - gap) // 2
    imgs = page.get("images") or []
    paths = page.get("_img_paths") or []
    prompts = page.get("_image_prompts") or []
    seed = page.get("_placeholder_seed") or "mosaic"
    _img_panel(slide, MARGIN, top + 16, big_w, bottom - top - 16,
               paths[0] if paths else None, pal, radius_frac=0.03,
               seed=seed + "-0",
               image_prompt=prompts[0] if prompts else page.get("image_prompt"))
    big_cap = imgs[0] if imgs else None
    big_cap = big_cap.get("caption", "") if isinstance(big_cap, dict) else ""
    if big_cap:
        text(slide, MARGIN, bottom + 4, big_w, 40, big_cap, 23,
             colors["table_ink"], lh=1.2, fit=True, max_lines=1)
    for j in range(2):
        y = top + 16 + j * (small_h + gap)
        _img_panel(slide, MARGIN + big_w + gap, y, small_w, small_h,
                   paths[j + 1] if len(paths) > j + 1 else None, pal,
                   radius_frac=0.05, seed="%s-%d" % (seed, j + 1),
                   image_prompt=prompts[j + 1] if len(prompts) > j + 1
                   else page.get("image_prompt"))
        cap = imgs[j + 1] if len(imgs) > j + 1 else None
        cap = cap.get("caption", "") if isinstance(cap, dict) else ""
        if cap:
            text(slide, MARGIN + big_w + gap, y + small_h + 4, small_w, 36,
                 cap, 21, colors["table_ink"], lh=1.2, fit=True, max_lines=1)
    if page.get("caption"):
        text(slide, MARGIN, FOOTER_Y - 46, W - 2 * MARGIN, 36,
             page["caption"], 22, colors["table_ink"], lh=1.2, fit=True,
             max_lines=1)
    footer(slide, page, i, n, pal)


def render_timeline_cards(slide, page, i, n, pal, img_path):
    """时间轴卡片：时间点作为卡片徽标，无贯穿轴线/节点圆。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = page["items"]
    k = len(items)
    gap = 30
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    card_h = min(430, FOOTER_Y - 90 - top - 40)
    y = top + 30 + max(0, (FOOTER_Y - 80 - top - 30 - card_h) // 2)
    for idx, item in enumerate(items):
        x = MARGIN + idx * (cw + gap)
        rect(slide, x, y, cw, card_h, fill=colors["card"], alpha=95,
             radius=0.06, line=pal["gold"], line_alpha=65, line_w=1.0)
        rect(slide, x, y, cw, 10, fill=CYAN if idx % 2 == 0 else pal["gold"])
        rect(slide, x + 22, y + 30, cw - 44, 52, fill=pal["gold"],
             alpha=18, radius=0.5)
        text(slide, x + 32, y + 40, cw - 64, 40, item.get("t", ""), 27,
             pal["gold"], bold=True, lh=1.15, fit=True, max_lines=1)
        text(slide, x + 24, y + 106, cw - 48, 64, item.get("h", ""), 30,
             INK, bold=True, lh=1.25, fit=True, max_lines=1)
        text(slide, x + 24, y + 184, cw - 48, card_h - 210,
             item.get("d", ""), 23, colors["table_ink"], lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_process_rail(slide, page, i, n, pal, img_path):
    """纵向步骤轨道：左侧竖线 + 步骤圆点 + 整宽说明条（无 chevron）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    steps = page["steps"]
    bottom = FOOTER_Y - 70
    row_h = (bottom - top - 30) // max(1, len(steps))
    rail_x = MARGIN + 46
    rect(slide, rail_x, top + 30, 4, row_h * len(steps) - 20, fill=CYAN,
         alpha=60)
    for idx, step in enumerate(steps):
        y = top + 30 + idx * row_h
        dot = oval(slide, rail_x + 2, y + 34, 26, pal["gold"])
        shape_text(dot, str(idx + 1), 22, DARKTXT, bold=True)
        rect(slide, MARGIN + 110, y + 10, W - MARGIN - 110 - MARGIN,
             row_h - 26, fill=colors["card"], alpha=94, radius=0.06,
             line=pal["gold"], line_alpha=55, line_w=1.0)
        text(slide, MARGIN + 144, y + 24, W - 2 * MARGIN - 180, 52,
             step.get("h", ""), 31, INK, bold=True, lh=1.25, fit=True,
             max_lines=1)
        text(slide, MARGIN + 144, y + 82, W - 2 * MARGIN - 180,
             row_h - 100, step.get("d", ""), 24, colors["table_ink"],
             lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


# ------------------------------------------------------- Q153 new variants
def _bullets_icon_grid(slide, page, i, n, pal, img_path):
    """图标网格：2×2 图标位 + 标题 + 描述，与卡片网格几何不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _bullets_points(page)[:4]
    rows = (len(items) + 1) // 2
    gap = 32
    cw = (W - 2 * MARGIN - gap) // 2
    avail = FOOTER_Y - 70 - top
    ch = min(300, (avail - gap * (rows - 1)) // rows)
    y0 = top + 18 + max(0, (avail - rows * ch - gap * (rows - 1)) // 2)
    for idx, item in enumerate(items):
        r, c = divmod(idx, 2)
        x, y = MARGIN + c * (cw + gap), y0 + r * (ch + gap)
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=94,
             radius=0.1, line=CYAN, line_alpha=55, line_w=1.0)
        icon = rect(slide, x + 28, y + 26, 72, 72, fill=pal["gold"],
                    alpha=26, radius=0.3, line=pal["gold"], line_alpha=90,
                    line_w=1.5)
        shape_text(icon, f"{idx + 1}", 30, pal["gold"], bold=True)
        text(slide, x + 118, y + 32, cw - 146, 60, item.get("h", ""), 32, INK,
             bold=True, lh=1.25, fit=True, max_lines=1)
        text(slide, x + 28, y + 118, cw - 56, ch - 140, item.get("d", ""), 25,
             colors["table_ink"], lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def _bullets_pyramid(slide, page, i, n, pal, img_path):
    """金字塔层级：条目从宽到窄堆叠，宽度随序号递减。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _bullets_points(page)[:4]
    k = len(items)
    avail = FOOTER_Y - 60 - top
    band_h = min(150, (avail - 16 * (k - 1)) // k)
    total_w = W - 2 * MARGIN
    cx = W // 2
    for idx, item in enumerate(items):
        frac = 1.0 - idx * (0.68 / max(1, k))
        bw = int(total_w * frac)
        y = top + 12 + idx * (band_h + 16)
        band = rect(slide, cx - bw // 2, y, bw, band_h,
                    fill=_blend_layer(pal, idx), alpha=94,
                    radius=0.16, line=pal["gold"],
                    line_alpha=70 - idx * 12, line_w=1.2)
        text(slide, cx - bw // 2 + 30, y + band_h // 2 - 32, bw - 200, 56,
             item.get("h", ""), 31, INK, bold=True, lh=1.2, fit=True,
             max_lines=1)
        d = item.get("d", "")
        if d:
            text(slide, cx - bw // 2 + 30, y + band_h // 2 + 18, bw - 200,
                 band_h - 24 - band_h // 2, d, 23,
                 colors["table_ink"], lh=1.3, fit=True)
    footer(slide, page, i, n, pal)


def _blend_layer(pal, idx):
    """金字塔逐层强调色（从 pal 派生，不写死色值）。"""
    source = pal["gold"] if idx % 2 == 0 else pal.get("cyan") or pal["gold"]
    return source


def _stats_hero_number(slide, page, i, n, pal, img_path):
    """大数字高亮：首位指标巨型化，其余弱化为副行。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"]
    hero, rest = stats[0], stats[1:]
    hero_h = FOOTER_Y - 80 - top
    hx = MARGIN
    hw = int((W - 2 * MARGIN) * 0.46)
    rect(slide, hx, top + 10, hw, hero_h, fill=pal["gold"], alpha=18,
         radius=0.1, line=pal["gold"], line_alpha=95, line_w=2.0)
    text(slide, hx + 30, top + hero_h // 2 - 150, hw - 60, 220, hero["num"],
         168, pal["gold"], bold=True, lh=1.05, fit=True, max_lines=1)
    text(slide, hx + 30, top + hero_h // 2 + 66, hw - 60, 56, hero["label"],
         40, INK, bold=True, lh=1.2, fit=True, max_lines=1)
    text(slide, hx + 30, top + hero_h // 2 + 130, hw - 60, 80,
         hero.get("desc", ""), 24, BODY, lh=1.3, fit=True)
    rx = hx + hw + 44
    rw = W - MARGIN - rx
    slot = (hero_h - 20) // max(1, len(rest))
    for idx, s in enumerate(rest):
        y = top + 22 + idx * slot
        rect(slide, rx, y + slot // 2 - 3, 46, 6, fill=CYAN, alpha=90)
        text(slide, rx + 66, y + slot // 2 - 44, 220, 56, s["num"], 42,
             CYAN, bold=True, lh=1.1, fit=True, max_lines=1)
        text(slide, rx + 300, y + slot // 2 - 40, rw - 320, 52, s["label"],
             30, INK, bold=True, lh=1.2, fit=True, max_lines=1)
        if s.get("desc") and slot > 120:
            text(slide, rx + 66, y + slot // 2 + 12, rw - 96, slot - 70,
                 s["desc"], 22, BODY, lh=1.3, fit=True)
        if idx < len(rest) - 1:
            rect(slide, rx, y + slot - 4, rw, 1, fill=INK, alpha=36)
    footer(slide, page, i, n, pal)


def _stats_dashboard(slide, page, i, n, pal, img_path):
    """KPI 仪表盘：2×2 格 + 每格迷你趋势条，与卡片/对比几何不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"][:4]
    gap = 30
    avail = FOOTER_Y - 70 - top - 12
    # Q165：原来固定 2×2，只有 3 条时补一格"待补指标"假数据。现在按实际
    # 条数排（3 条上二下一），版式适配内容而不是让内容迁就版式。
    # 条数少时卡片别撑满整页：内容只占上部、下部空一大片
    cap = 320 if len(stats) <= 2 else (360 if len(stats) == 3 else None)
    cells = _cells_2col(len(stats), MARGIN, top + 12, W - 2 * MARGIN,
                        avail, gap, max_h=cap)
    for idx, s in enumerate(stats):
        x, y, cw, ch = cells[idx]
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=92,
             radius=0.09, line=INK, line_alpha=32, line_w=1.0)
        rect(slide, x, y, cw, 8, fill=pal["gold"] if idx % 2 == 0 else CYAN)
        text(slide, x + 28, y + 24, cw - 56, 92, s["num"], 66,
             pal["gold"] if idx % 2 == 0 else CYAN, bold=True, lh=1.1,
             fit=True, max_lines=1)
        text(slide, x + 28, y + 118, cw - 56, 46, s["label"], 29, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 28, y + 168, cw - 56, ch - 260, s.get("desc", ""),
             22, colors["table_ink"], lh=1.3, fit=True)
        bars = 6
        slot = (cw - 56) // bars
        base = y + ch - 40
        for b in range(bars):
            bh = 10 + pal_digest(s["label"], b) % 26
            rect(slide, x + 28 + b * slot, base - bh, slot - 8, bh,
                 fill=CYAN if b < bars - 1 else pal["gold"], alpha=80,
                 radius=0.4)
    footer(slide, page, i, n, pal)


def pal_digest(label, k):
    """确定性伪随机（键控）：仪表盘迷你条高/漏斗参数等微变化用。"""
    digest = hashlib.sha256(("%s|%d" % (label, k)).encode("utf-8")).digest()
    return digest[0]


def _twocol_versus(slide, page, i, n, pal, img_path):
    """VS 对峙：左右两大面板 + 中缝 VS 圆徽，与卡片/横带几何不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    cols = [page["left"], page["right"]]
    bottom = FOOTER_Y - 60
    gap = 140
    cw = (W - 2 * MARGIN - gap) // 2
    panel_h = bottom - top - 20
    for k2, col in enumerate(cols):
        x = MARGIN + k2 * (cw + gap)
        fill_c = CYAN if k2 == 0 else pal["gold"]
        rect(slide, x, top + 10, cw, panel_h, fill=fill_c, alpha=16,
             radius=0.06, line=fill_c, line_alpha=90, line_w=2.0)
        rect(slide, x, top + 10, cw, 64, fill=fill_c, alpha=88)
        text(slide, x, top + 24, cw, 40, col["h"], 34,
             DARKTXT, bold=True, align=PP_ALIGN.CENTER, lh=1.15, fit=True,
             max_lines=1)
        for j, it in enumerate(col["items"][:4]):
            yy = top + 108 + j * (panel_h - 110) // 4
            oval(slide, x + 36, yy + 16, 7, fill_c)
            text(slide, x + 60, yy, cw - 90, (panel_h - 110) // 4 - 14,
                 str(it), 26, INK, lh=1.32, fit=True)
    vs_r = 52
    vs_cx = W // 2
    vs_cy = top + 10 + panel_h // 2
    oval(slide, vs_cx, vs_cy, vs_r, pal["gold"])
    oval(slide, vs_cx, vs_cy, vs_r - 8, pal["top"])
    text(slide, vs_cx - vs_r, vs_cy - 20, vs_r * 2, 40, "VS", 34, pal["gold"],
         bold=True, align=PP_ALIGN.CENTER, lh=1.1)
    footer(slide, page, i, n, pal)


def _image_text_split_2_1(slide, page, i, n, pal, img_path):
    """2/3 图 + 1/3 文不对称杂志分栏（图文同侧竞品 different from side）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 60
    gap = 36
    img_w = int((W - 2 * MARGIN - gap) * 0.64)
    txt_w = W - 2 * MARGIN - gap - img_w
    _img_panel(slide, MARGIN, top + 12, img_w, bottom - top - 12, img_path,
               pal, radius_frac=0.03, seed=page.get("_placeholder_seed"),
               image_prompt=page.get("image_prompt"))
    tx = MARGIN + img_w + gap
    text(slide, tx, top + 20, txt_w, 60, page.get("h", page.get("title", "")),
         36, INK, bold=True, lh=1.22, fit=True, max_lines=1)
    rect(slide, tx, top + 96, 84, 8, fill=pal["gold"])
    pts = page.get("points", [])
    slot = (bottom - top - 130) // max(1, len(pts))
    for j, pt in enumerate(pts):
        py = top + 124 + j * slot
        text(slide, tx, py, txt_w, 40, str(pt.get("h", "") if isinstance(
            pt, dict) else pt), 26, INK, bold=True, lh=1.25, fit=True,
            max_lines=1)
        d = pt.get("d", "") if isinstance(pt, dict) else ""
        if d:
            text(slide, tx, py + 44, txt_w, slot - 52, d, 22, BODY,
                 lh=1.32, fit=True)
    footer(slide, page, i, n, pal)


def _image_grid_film_strip(slide, page, i, n, pal, img_path):
    """胶带条三联图：横向三格窄幅 + 上下胶带压边，每格独立 image_prompt。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    bottom = FOOTER_Y - 80
    strip_h = (bottom - top - 40) - 0
    strip_top = top + 12
    frame_h = strip_h - 48
    gap = 34
    k = 3
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    paths = page.get("_img_paths") or []
    imgs = page.get("images") or []
    prompts = page.get("_image_prompts") or []
    seed = page.get("_placeholder_seed") or "strip"
    for idx in range(k):
        x = MARGIN + idx * (cw + gap)
        _img_panel(slide, x, strip_top, cw, frame_h,
                   paths[idx] if idx < len(paths) else None, pal,
                   radius_frac=0.04,
                   seed="%s-%d" % (seed, idx),
                   image_prompt=prompts[idx] if idx < len(prompts)
                   else page.get("image_prompt"))
        # 胶带压边（上/下两条短胶带，从 pal 派生色 + 低透明）
        tape = pal["gold"] if idx % 2 == 0 else CYAN
        rect(slide, x + cw // 2 - 70, strip_top - 12, 140, 26, fill=tape,
             alpha=72, radius=0.4)
        rect(slide, x + cw // 2 - 70, strip_top + frame_h - 14, 140, 26,
             fill=tape, alpha=72, radius=0.4)
        cap = imgs[idx] if idx < len(imgs) else None
        cap = cap.get("caption", "") if isinstance(cap, dict) else ""
        if cap:
            text(slide, x, strip_top + frame_h + 22, cw, 44, cap, 24, MUTED,
                 lh=1.3, fit=True, max_lines=1)
    if page.get("caption"):
        text(slide, MARGIN, bottom + 4, W - 2 * MARGIN, 44, page["caption"],
             24, MUTED, lh=1.3, fit=True, max_lines=1)
    footer(slide, page, i, n, pal)


def _timeline_roadmap(slide, page, i, n, pal, img_path):
    """2×2 路线图四象限：NOW/NEXT/LATER/VISION 阶段象限卡。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = page["items"][:4]
    # Q165：象限标签不再写死英文 NOW/NEXT/LATER/VISION（中文稿里突兀），
    # 默认中文、可用 page["stage_labels"] 覆盖；条数不足不再补假条目。
    labels = tuple(page.get("stage_labels")
                   or ("现在", "接下来", "稍后", "愿景"))
    gap = 30
    avail = FOOTER_Y - 70 - top - 12
    cap = 340 if len(items) <= 2 else (380 if len(items) == 3 else 520)
    cells = _cells_2col(len(items), MARGIN, top + 12, W - 2 * MARGIN,
                        avail, gap, max_h=cap)
    for idx, it in enumerate(items):
        x, y, cw, ch = cells[idx]
        accent = CYAN if idx % 2 == 0 else pal["gold"]
        label = labels[idx] if idx < len(labels) else "%02d" % (idx + 1)
        rect(slide, x, y, cw, ch, fill=accent, alpha=14, radius=0.07,
             line=accent, line_alpha=85, line_w=1.6)
        rect(slide, x + 24, y + 22, cw - 48, 44, fill=accent, alpha=88)
        text(slide, x + 24, y + 30, cw - 48, 32, label, 26, DARKTXT,
             bold=True, align=PP_ALIGN.CENTER, lh=1.15)
        text(slide, x + 24, y + 82, cw - 48, 44, it.get("t", ""), 27,
             accent, bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 24, y + 130, cw - 48, 50, it.get("h", ""), 30, INK,
             bold=True, lh=1.22, fit=True, max_lines=1)
        text(slide, x + 24, y + 186, cw - 48, ch - 208, it.get("d", ""), 22,
             colors["table_ink"], lh=1.3, fit=True)
    footer(slide, page, i, n, pal)


def _process_funnel(slide, page, i, n, pal, img_path):
    """漏斗流程：步骤逐层收窄，右侧留转化率标注位。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    steps = page["steps"][:5]
    k = len(steps)
    bottom = FOOTER_Y - 70
    # Q165：层高原来固定 min(120, …)，3 步时只占上半页、下半页大片空白。
    # 改为按可用高度自适应（96–200 夹紧）并整块垂直居中。
    avail = bottom - top - 14
    band_h = max(96, min(200, (avail - 12 * (k - 1)) // max(1, k)))
    block_h = band_h * k + 12 * (k - 1)
    y_start = top + 14 + max(0, (avail - block_h) // 2)
    total_w = W - 2 * MARGIN - 200
    cx = MARGIN + total_w // 2 - 60
    note_x = MARGIN + total_w + 80
    for idx, st in enumerate(steps):
        frac = 1.0 - idx * (0.62 / max(1, k - 1))
        bw = max(280, int(total_w * frac))
        y = y_start + idx * (band_h + 12)
        fill_c = pal["gold"] if idx % 2 == 0 else CYAN
        rect(slide, cx - bw // 2, y, bw, band_h, fill=fill_c, alpha=22,
             radius=0.14, line=fill_c, line_alpha=90, line_w=1.6)
        text(slide, cx - bw // 2 + 26, y + band_h // 2 - 26, bw - 120, 44,
             st.get("h", ""), 28, INK, bold=True, lh=1.2, fit=True,
             max_lines=1)
        d = st.get("d", "")
        if d:
            text(slide, cx - bw // 2 + 26, y + band_h // 2 + 16, bw - 120,
                 max(20, band_h - band_h // 2 - 22), d, 21, BODY, lh=1.28,
                 fit=True)
        # Q165：原来用公式编一个假转化率（100%/90%/…）。现在只显示内容里
        # 真实给出的 rate/pct，没给就留空——不编造业务数字。
        rate = st.get("rate", st.get("pct"))
        if rate not in (None, ""):
            note = str(rate)
            if not note.endswith(("%", "％")):
                note += "%"
            text(slide, cx + bw // 2 + 16, y + band_h // 2 - 20, note_x - cx
                 - bw // 2 - 24, 40, note, 26, fill_c, bold=True,
                 align=PP_ALIGN.LEFT, lh=1.1, max_lines=1)
    footer(slide, page, i, n, pal)


def _process_loop(slide, page, i, n, pal, img_path):
    """环形循环流程：中心枢纽 + 环绕步骤节点（闭环迭代语义）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    steps = page["steps"][:5]
    k = len(steps)
    bottom = FOOTER_Y - 60
    avail_h = bottom - top - 20
    cx = W // 2
    cy = top + 20 + avail_h // 2
    r_out = min(240, avail_h // 2 - 30)
    for idx in range(k):
        ang = 2 * 3.14159 * idx / k - 3.14159 / 2
        nx = cx + int(round(math.cos(ang) * r_out))
        ny = cy + int(round(math.sin(ang) * r_out * 0.62))
        nang = 2 * 3.14159 * ((idx + 1) % k) / k - 3.14159 / 2
        mx2 = cx + int(round(math.cos(nang) * r_out))
        my2 = cy + int(round(math.sin(nang) * r_out * 0.62))
        rect(slide, min(nx, mx2), min(ny, my2) - 2,
             max(2, abs(mx2 - nx)), max(2, abs(my2 - ny)) + 4, fill=CYAN,
             alpha=48)
    hub_r = 96
    oval(slide, cx, cy, hub_r, pal["gold"])
    oval(slide, cx, cy, hub_r - 10, pal["top"])
    text(slide, cx - hub_r, cy - 26, hub_r * 2, 52, page.get("title", "循环"),
         30, pal["gold"], bold=True, align=PP_ALIGN.CENTER, lh=1.2,
         fit=True, max_lines=1)
    for idx, st in enumerate(steps):
        ang = 2 * 3.14159 * idx / k - 3.14159 / 2
        nx = cx + int(round(math.cos(ang) * r_out))
        ny = cy + int(round(math.sin(ang) * r_out * 0.62))
        card_w, card_h = 330, 118
        rect(slide, nx - card_w // 2, ny - card_h // 2, card_w, card_h,
             fill=colors["card"], alpha=94, radius=0.14, line=pal["gold"],
             line_alpha=70, line_w=1.2)
        badge = oval(slide, nx - card_w // 2 + 28, ny - card_h // 2 + 22, 20,
                     pal["gold"])
        shape_text(badge, str(idx + 1), 18, DARKTXT, bold=True)
        text(slide, nx - card_w // 2 + 56, ny - card_h // 2 + 8, card_w - 76,
             36, st.get("h", ""), 25, INK, bold=True, lh=1.2, fit=True,
             max_lines=1)
        text(slide, nx - card_w // 2 + 24, ny + 4, card_w - 48, card_h - 44,
             st.get("d", ""), 19, colors["table_ink"], lh=1.26, fit=True)
    footer(slide, page, i, n, pal)


def _quote_callout(slide, page, i, n, pal, img_path):
    """引言标注：左侧引言 + 右侧竖向标注条与出处徽标（与满幅金句不同）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    qx = MARGIN + 60
    qw = int((W - 2 * MARGIN) * 0.62)
    text(slide, MARGIN, 170, 300, 240, "\u201c", 170, pal["gold"], alpha=90,
         lh=1.0)
    text(slide, qx, 330, qw, 430, page["quote"], 42, INK, lh=1.5, fit=True)
    rect(slide, qx, 800, 110, 8, fill=pal["gold"])
    if page.get("author"):
        text(slide, qx, 840, qw, 54, page["author"], 30, BODY, bold=True,
             lh=1.3, fit=True, max_lines=1)
    note_x = MARGIN + qw + 140
    note_w = W - MARGIN - note_x
    rect(slide, note_x, 300, 10, 380, fill=CYAN, alpha=85)
    rect(slide, note_x + 40, 300, note_w - 40, 380, fill=colors["card"],
         alpha=90, radius=0.1, line=CYAN, line_alpha=70, line_w=1.2)
    text(slide, note_x + 70, 330, note_w - 100, 44, page.get("title", "要点"),
         28, CYAN, bold=True, lh=1.2, fit=True, max_lines=1)
    text(slide, note_x + 70, 390, note_w - 100, 260, page.get("lead", ""),
         24, colors["table_ink"], lh=1.4, fit=True)


def _quote_banner(slide, page, i, n, pal, img_path):
    """满版横幅大字：整宽金句带 + 大号居中文字（宣言/口号场景）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    _hero_decor(slide, pal)
    band_top, band_h = 330, 420
    rect(slide, MARGIN, band_top, W - 2 * MARGIN, band_h, fill=pal["gold"],
         alpha=16, radius=0.06, line=pal["gold"], line_alpha=90, line_w=2.0)
    text(slide, MARGIN + 80, band_top + 60, W - 2 * MARGIN - 160,
         band_h - 120, page["quote"], 56, INK, bold=True,
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, lh=1.4, fit=True)
    if page.get("author"):
        text(slide, MARGIN, band_top + band_h + 40, W - 2 * MARGIN, 56,
             "—— " + page["author"], 30, pal["gold"], bold=True,
             align=PP_ALIGN.CENTER, lh=1.3, fit=True, max_lines=1)


def _quote_sidebar(slide, page, i, n, pal, img_path):
    """侧栏引言：左侧竖色栏 + 右侧正文区，引言按行高排布（第三种几何）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    rect(slide, MARGIN, 170, 90, 700, fill=pal["gold"], alpha=88)
    rect(slide, MARGIN + 30, 250, 30, 540, fill=DARKTXT, alpha=60)
    qx = MARGIN + 180
    qw = W - MARGIN - qx
    text(slide, qx, 200, qw, 60, page.get("title", ""), 30, CYAN, bold=True,
         lh=1.2, fit=True, max_lines=1)
    text(slide, qx, 290, qw, 420, page["quote"], 44, INK, lh=1.5, fit=True)
    rect(slide, qx, 750, 110, 8, fill=pal["gold"])
    if page.get("author"):
        text(slide, qx, 792, qw, 54, page["author"], 30, BODY, bold=True,
             lh=1.3, fit=True, max_lines=1)
    if page.get("lead"):
        text(slide, qx, 862, qw, 60, page["lead"], 22, MUTED, lh=1.3,
             fit=True)


def _table_zebra(slide, page, i, n, pal, img_path):
    """斑马纹行表：整行交替底色 + 左侧首列加重，与默认金色表头几何不同。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    head, rows = page["head"], page["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, W - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    nrow = len(rows) + 1
    rh = max(48, min(96, (area_bot - area_top) // nrow))
    col_w = [area_w // ncol] * ncol
    col_w[-1] += area_w - sum(col_w)
    x = area_x
    for c in range(ncol):
        rect(slide, x, area_top, col_w[c] - 6, rh + 4,
             fill=CYAN if c == 0 else colors["card"], alpha=96)
        text(slide, x + 16, area_top + rh // 2 - 18, col_w[c] - 40, 40,
             str(head[c]), 26, DARKTXT if c == 0 else INK, bold=True,
             lh=1.15, fit=True, max_lines=1)
        x += col_w[c]
    for r, row in enumerate(rows):
        y = area_top + rh + 10 + r * (rh + 6)
        rect(slide, area_x, y, area_w, rh,
             fill=colors["card"] if r % 2 == 0 else colors["card_alt"],
             alpha=94, radius=0.1)
        x = area_x
        for c in range(ncol):
            color = INK if c == 0 else colors["table_ink"]
            weight = 1.6 if c == 0 else 1.0
            text(slide, x + 16, y + rh // 2 - 16, col_w[c] - 40, 40,
                 str(row[c]), 23, color, bold=c == 0, lh=1.2, fit=True,
                 max_lines=1)
            x += col_w[c]
    if page.get("caption"):
        text(slide, area_x, area_top + rh + 10 + len(rows) * (rh + 6) + 10,
             area_w, 40, page["caption"], 23, MUTED, lh=1.25, fit=True,
             max_lines=1)
    footer(slide, page, i, n, pal)


def _table_matrix(slide, page, i, n, pal, img_path):
    """勾叉特征矩阵：首列为维度名，其余格画勾/叉徽标（非文本表格）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    head, rows = page["head"], page["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, W - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 90
    nrow = len(rows)
    name_w = int(area_w * 0.3)
    cell_w = (area_w - name_w) // max(1, ncol - 1)
    rh = min(120, (area_bot - area_top) // max(1, nrow + 1))
    text(slide, area_x, area_top, name_w - 20, rh, str(head[0]), 25, CYAN,
         bold=True, anchor=MSO_ANCHOR.MIDDLE, lh=1.15, fit=True)
    for c in range(1, ncol):
        x = area_x + name_w + (c - 1) * cell_w
        text(slide, x, area_top, cell_w, rh, str(head[c]), 24, INK,
             bold=True, align=PP_ALIGN.CENTER,
             anchor=MSO_ANCHOR.MIDDLE, lh=1.15, fit=True)
    rect(slide, area_x, area_top + rh, area_w, 3, fill=CYAN, alpha=80)
    for r, row in enumerate(rows):
        y = area_top + rh + 12 + r * (rh + 10)
        rect(slide, area_x, y, area_w, rh, fill=colors["card"], alpha=88,
             radius=0.12)
        text(slide, area_x + 20, y, name_w - 40, rh, str(row[0]), 24, INK,
             bold=True, anchor=MSO_ANCHOR.MIDDLE, lh=1.18, fit=True)
        for c in range(1, ncol):
            x = area_x + name_w + (c - 1) * cell_w
            cell_cx = x + cell_w // 2
            cell_cy = y + rh // 2
            ok = _matrix_cell_positive(row[c])
            color = CYAN if ok else pal["gold"]
            badge = oval(slide, cell_cx, cell_cy, 22, color)
            shape_text(badge, "✓" if ok else "×", 20,
                       DARKTXT, bold=True)
    if page.get("caption"):
        text(slide, area_x, area_top + rh + 12 + nrow * (rh + 10) + 6,
             area_w, 40, page["caption"], 22, MUTED, lh=1.25, fit=True,
             max_lines=1)
    footer(slide, page, i, n, pal)


def _matrix_cell_positive(value):
    """确定性判定：单元格文本含"是/有/✓/支持/√/Y"视为勾，其余视为叉。"""
    text_low = str(value).strip().lower()
    return any(token in text_low for token in
               ("是", "有", "✓", "√", "支持", "y", "yes", "true", "具备"))


def _table_ledger(slide, page, i, n, pal, img_path):
    """台账行式表：左侧金色行序徽标 + 行卡片，弱化列头（清单型数据）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    head, rows = page["head"], page["rows"]
    area_x, area_w = MARGIN, W - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    text(slide, area_x, area_top, area_w, 40, "｜".join(str(h) for h in head),
         24, CYAN, bold=True, lh=1.2, fit=True, max_lines=1)
    nrow = len(rows)
    rh = min(140, (area_bot - area_top - 50) // max(1, nrow))
    for r, row in enumerate(rows):
        y = area_top + 52 + r * (rh + 12)
        badge = oval(slide, area_x + 34, y + rh // 2, 26, pal["gold"])
        shape_text(badge, str(r + 1), 22, DARKTXT, bold=True)
        rect(slide, area_x + 74, y, area_w - 74, rh, fill=colors["card"],
             alpha=92, radius=0.1, line=pal["gold"], line_alpha=48,
             line_w=1.0)
        cw = (area_w - 74 - 48) // max(1, len(row))
        x = area_x + 74 + 24
        for c, cell in enumerate(row):
            text(slide, x, y + rh // 2 - 30, cw - 20, 32,
                 str(cell) if c else str(cell), 23,
                 INK if c == 0 else colors["table_ink"], bold=c == 0,
                 lh=1.2, fit=True, max_lines=2)
            x += cw
    if page.get("caption"):
        text(slide, area_x, area_top + 52 + nrow * (rh + 12) + 2, area_w, 40,
             page["caption"], 22, MUTED, lh=1.25, fit=True, max_lines=1)
    footer(slide, page, i, n, pal)


# ------------------------------------------------ Q163 图标 / 多段内容版式
# 背景：内容页长期只有"编号圆点 + 标题 + 段落"，缺图标语义、缺 2~7 段的
# 组合骨架。本节补齐 11 个版式，全部走同一套 0–100 网格矢量图标（icons.py），
# 图标由内容关键词确定性推导（item["icon"] 可显式覆盖）。
def _seg_items(page, cap=7):
    """取 2–7 段内容条目（兼容 items / points 两种写法）。"""
    return _bullets_points(page)[:cap]


def _grid_cols(k):
    """2–7 段的列数：2→2 / 3→3 / 4→4 / 5→3 / 6→3 / 7→4。"""
    return {2: 2, 3: 3, 4: 4, 5: 3, 6: 3, 7: 4}.get(k, 3)


def _cells_2col(n, x0, y0, avail_w, avail_h, gap, max_h=None):
    """把 n 个卡片排成两列网格，末行不足时整行居中。

    Q165：dashboard / roadmap 原来是写死的 2×2，条数不足时靠"补一格假数据"
    （"待补指标""持续评估"）凑满——那是把版式约束转嫁给内容。现在按实际
    条数排布：4 条 2×2、3 条上二下一、2 条一行两列（卡片更高）。
    返回 [(x, y, w, h)]。
    """
    n = max(1, int(n))
    rows = 2 if n > 2 else 1
    cols = 2
    cw = (avail_w - gap) // cols
    ch = (avail_h - gap * (rows - 1)) // rows
    if max_h:
        ch = min(ch, int(max_h))
    used_h = ch * rows + gap * (rows - 1)
    top = y0 + max(0, (avail_h - used_h) // 2)
    out = []
    for idx in range(n):
        r, c = divmod(idx, cols)
        cnt = min(cols, n - r * cols)
        row_w = cnt * cw + (cnt - 1) * gap
        rx = x0 + (avail_w - row_w) // 2
        out.append((rx + c * (cw + gap), top + r * (ch + gap), cw, ch))
    return out


def _hex_shape(slide, x, y, w, h, fill=None, alpha=None, line=None,
               line_alpha=None, line_w=1.0):
    """六边形面板（蜂窝版式用）。"""
    sp = slide.shapes.add_shape(MSO_SHAPE.HEXAGON, _px(x), _px(y),
                                _px(w), _px(h))
    try:
        sp.adjustments[0] = 0.22
    except Exception:
        pass
    if fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = RGBColor.from_string(_hex(fill))
        if alpha is not None:
            _alpha(sp._element.spPr, alpha)
    else:
        sp.fill.background()
    if line:
        sp.line.color.rgb = RGBColor.from_string(_hex(line))
        sp.line.width = Pt(line_w)
        if line_alpha is not None:
            ln = sp._element.spPr.find(qn("a:ln"))
            if ln is not None:
                _alpha(ln, line_alpha)
    else:
        sp.line.fill.background()
    sp.shadow.inherit = False
    return sp


def render_bullets_icon_rows(slide, page, i, n, pal, img_path):
    """图标行式（2–7 行）：左侧圆形图标牌 + 标题 + 右侧说明，行间细分隔线。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)
    k = max(1, len(items))
    bottom = FOOTER_Y - 60
    rh = min(240 if k <= 2 else (190 if k <= 3 else 150),
             (bottom - top - 20) // k)
    y0 = top + 14 + max(0, (bottom - top - 14 - rh * k) // 2)
    stacked = k >= 6
    r = max(20, min(46 if k <= 3 else 36,
                    int(rh * 0.38) if stacked else rh // 2 - 6))
    t_size = 36 if k <= 3 else (32 if k == 4 else (28 if k == 5 else 25))
    d_size = 26 if k <= 3 else (24 if k == 4 else (22 if k == 5 else 20))
    for idx, item in enumerate(items):
        y = y0 + idx * rh
        cy = y + rh // 2
        # 堆叠模式下图标与标题行对齐，而不是落在行中（否则会贴着说明行）
        icy = y + int(t_size * 0.72) + 10 if stacked else cy
        icon_badge(slide, item_icon(item, idx, page), MARGIN + r, icy, r, pal)
        tx = MARGIN + 2 * r + 34
        if stacked:
            text(slide, tx, y + 8, W - MARGIN - tx, t_size + 12,
                 item.get("h", ""), t_size, INK, bold=True, lh=1.2,
                 fit=True, max_lines=1)
            text(slide, tx, y + t_size + 26, W - MARGIN - tx,
                 rh - t_size - 34, item.get("d", ""), d_size,
                 colors["table_ink"], lh=1.35, fit=True)
        else:
            text(slide, tx, y + 8, 420, rh - 16, item.get("h", ""), t_size,
                 INK, bold=True, anchor=MSO_ANCHOR.MIDDLE, lh=1.2, fit=True,
                 max_lines=2)
            dx = MARGIN + 520
            dh = min(rh - 30, 96)
            rect(slide, dx - 36, cy - dh // 2, 1, dh, fill=INK, alpha=16)
            text(slide, dx, y + 8, W - MARGIN - dx, rh - 16,
                 item.get("d", ""), d_size, colors["table_ink"],
                 anchor=MSO_ANCHOR.MIDDLE, lh=1.45, fit=True)
        if idx < k - 1:
            rect(slide, MARGIN, y + rh - 1, W - 2 * MARGIN, 1, fill=INK,
                 alpha=10)
    footer(slide, page, i, n, pal)


def _est_desc_h(text, size, w, cap):
    """粗估一段说明在给定宽度下的高度（用于内容自适应卡片高度）。"""
    s = str(text or "")
    if not s:
        return 0
    per = max(6.0, (w - 4) / max(1.0, size * 1.02))
    lines = int(math.ceil(len(s) / per))
    return int(min(cap, max(1, lines) * size * 1.42))


def render_bullets_icon_cols(slide, page, i, n, pal, img_path):
    """图标纵列（3–5 列）：图标在上、标题与说明在下，整组垂直居中。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)[:5]
    k = max(1, len(items))
    bottom = FOOTER_Y - 70
    gap = 40
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    r = max(26, min(46, cw // 5))
    est = max([_est_desc_h(it.get("d", ""), 21, cw - 12, 170)
               for it in items] or [0])
    block = 2 * r + 26 + 44 + 30 + est
    cy = top + 20 + max(0, (bottom - top - 20 - block) // 2) + r
    for idx, item in enumerate(items):
        x = MARGIN + idx * (cw + gap)
        cx = x + cw // 2
        rect(slide, cx - 22, cy - r - 30, 44, 4, fill=pal["gold"], alpha=85)
        icon_badge(slide, item_icon(item, idx, page), cx, cy, r, pal, ring=True)
        text(slide, x, cy + r + 26, cw, 44, item.get("h", ""), 29, INK,
             bold=True, lh=1.2, fit=True, max_lines=1, align=PP_ALIGN.CENTER)
        text(slide, x + 6, cy + r + 76, cw - 12, est + 10,
             item.get("d", ""), 21, colors["table_ink"], lh=1.42, fit=True,
             align=PP_ALIGN.CENTER)
    footer(slide, page, i, n, pal)


def render_bullets_icon_tiles(slide, page, i, n, pal, img_path):
    """图标方格（2–7 格）：图标 + 标题 + 说明，列数随段数自适应。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)
    k = max(1, len(items))
    cols = _grid_cols(k)
    rows = (k + cols - 1) // cols
    gap = 24
    avail_w = W - 2 * MARGIN
    cw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
    est = max([_est_desc_h(it.get("d", ""), 21, cw - 52, 170)
               for it in items] or [0])
    ch = min(360, 150 + est)
    room = bottom - top - 16 - gap * (rows - 1)
    if ch * rows > room:
        ch = max(140, room // rows)
    y0 = top + 16 + max(0, (bottom - top - 16 - rows * ch
                            - gap * (rows - 1)) // 2)
    for idx, item in enumerate(items):
        r_, c_ = divmod(idx, cols)
        cnt = min(cols, k - r_ * cols)
        row_w = cnt * cw + (cnt - 1) * gap
        x = MARGIN + (avail_w - row_w) // 2 + c_ * (cw + gap)
        y = y0 + r_ * (ch + gap)
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=94, radius=0.06,
             line=pal["gold"], line_alpha=55, line_w=1.0)
        rect(slide, x, y, cw, 6, fill=pal["gold"] if idx % 2 == 0 else CYAN)
        block = 52 + 20 + 38 + 8 + est
        sy = y + max(18, (ch - block) // 2)
        icon_badge(slide, item_icon(item, idx, page), x + 34, sy + 26, 26, pal)
        text(slide, x + 26, sy + 70, cw - 52, 38, item.get("h", ""), 27, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 26, sy + 116, cw - 52, est + 8, item.get("d", ""), 21,
             colors["table_ink"], lh=1.42, fit=True)
    footer(slide, page, i, n, pal)


def render_bullets_tiles(slide, page, i, n, pal, img_path):
    """纯文字方格（2–7 格）：大号序号 + 标题 + 说明，无卡片边框的轻量排布。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)
    k = max(1, len(items))
    cols = _grid_cols(k)
    rows = (k + cols - 1) // cols
    gap = 44
    avail_w = W - 2 * MARGIN
    cw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
    # 单行排布（k<=cols）时列很宽而内容只有两三行，会缩成一条细带悬在页面
    # 中部；放大序号/标题字号并把序号做成大字水印，让单行版式站得住。
    big = rows == 1
    n_size = 68 if big else 40
    t_size = 34 if big else 28
    d_size = 24 if big else 21
    n_h = int(n_size * 1.24)
    t_h = int(t_size * 1.5)
    est = max([_est_desc_h(it.get("d", ""), d_size, cw, 170)
               for it in items] or [0])
    ch = n_h + 22 + t_h + 12 + est + 22
    room = bottom - top - 16 - gap * (rows - 1)
    if ch * rows > room:
        ch = max(150, room // rows)
    y0 = top + 16 + int(max(0, (bottom - top - 16 - rows * ch
                                - gap * (rows - 1))) * 0.42)
    div_h = min(ch - 16, n_h + 22 + t_h + est + 10)
    for idx, item in enumerate(items):
        r_, c_ = divmod(idx, cols)
        cnt = min(cols, k - r_ * cols)
        row_w = cnt * cw + (cnt - 1) * gap
        x = MARGIN + (avail_w - row_w) // 2 + c_ * (cw + gap)
        y = y0 + r_ * (ch + gap)
        text(slide, x, y, 200, n_h, "%02d" % (idx + 1), n_size, pal["gold"],
             bold=True, alpha=90 if big else 88, lh=1.0, fit=True,
             max_lines=1)
        rect(slide, x, y + n_h, 46, 3, fill=pal["gold"], alpha=70)
        text(slide, x, y + n_h + 22, cw, t_h, item.get("h", ""), t_size, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x, y + n_h + 22 + t_h + 12, cw, est + 8,
             item.get("d", ""), d_size, colors["table_ink"], lh=1.42,
             fit=True)
        if c_ < cnt - 1:
            rect(slide, x + cw + gap // 2 - 1, y + 8, 1, div_h, fill=INK,
                 alpha=12)
    footer(slide, page, i, n, pal)


def render_bullets_ladder(slide, page, i, n, pal, img_path):
    """阶梯递进（3–5 级）：柱高逐级抬升，柱顶序号与图标、分隔线、柱底标题与说明。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)[:5]
    k = max(1, len(items))
    gap = 26
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    baseline = FOOTER_Y - 78
    # 柱高上限 430：再高会让柱身中部出现大片空腔（Q163 目检结论）
    full = min(430, baseline - top - 30)
    # 内容组（序号/图标 → 分隔线 → 标题 → 说明）整体以 baseline 为锚向下贴底，
    # 柱顶多出来的高度就是"阶梯抬升量"，空白留在柱顶才读作高度，留在柱身中部
    # 则像排版失误。
    tsz = max(26, min(34, int(cw * 0.062)))
    dsz = max(20, min(26, int(cw * 0.042)))
    for idx, item in enumerate(items):
        frac = 0.62 + 0.38 * (idx / max(1, k - 1))
        bh = int(full * frac)
        x = MARGIN + idx * (cw + gap)
        y = baseline - bh
        rect(slide, x, y, cw, bh, fill=pal["gold"], alpha=14, radius=0.04,
             line=pal["gold"], line_alpha=45, line_w=1.0)
        rect(slide, x, y, cw, 6, fill=pal["gold"])
        text(slide, x + 22, baseline - 244, 130, 56, "%02d" % (idx + 1),
             tsz + 12, pal["gold"], bold=True, alpha=85, lh=1.0, fit=True,
             max_lines=1)
        icon_badge(slide, item_icon(item, idx, page), x + cw - 40,
                   baseline - 216, 23, pal)
        # 分隔线把柱身切成「序号/图标」与「标题/说明」两区。
        rect(slide, x + 22, baseline - 170, cw - 44, 1, fill=pal["gold"],
             alpha=26)
        text(slide, x + 22, baseline - 152, cw - 44, 64, item.get("h", ""),
             tsz, INK, bold=True, lh=1.2, fit=True, max_lines=2)
        text(slide, x + 22, baseline - 80, cw - 44, 64, item.get("d", ""),
             dsz, colors["table_ink"], lh=1.35, fit=True)
    footer(slide, page, i, n, pal)


def render_bullets_hex6(slide, page, i, n, pal, img_path):
    """蜂窝六格：3×2 六边形面板，图标 + 标题 + 说明（恰好 6 段的组合）。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = _seg_items(page)
    items = (items + [{}] * 6)[:6]
    cols, gap = 3, 26
    avail_w = W - 2 * MARGIN
    hw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
    hh = min(310, (bottom - top - 16 - gap) // 2)
    y0 = top + 16 + max(0, (bottom - top - 16 - 2 * hh - gap) // 2)
    for idx, item in enumerate(items):
        r_, c_ = divmod(idx, cols)
        x = MARGIN + c_ * (hw + gap)
        y = y0 + r_ * (hh + gap)
        _hex_shape(slide, x, y, hw, hh, fill=colors["card"], alpha=92,
                   line=pal["gold"], line_alpha=50, line_w=1.0)
        icon_badge(slide, item_icon(item, idx, page), x + hw // 2,
                   y + hh // 2 - 52, 26, pal)
        text(slide, x + 80, y + hh // 2 + 2, hw - 160, 40,
             item.get("h", ""), 26, INK, bold=True, lh=1.2, fit=True,
             max_lines=1, align=PP_ALIGN.CENTER)
        text(slide, x + 86, y + hh // 2 + 48, hw - 172, hh // 2 - 62,
             item.get("d", ""), 20, colors["table_ink"], lh=1.35, fit=True,
             align=PP_ALIGN.CENTER)
    footer(slide, page, i, n, pal)


def render_stats_icon_cards(slide, page, i, n, pal, img_path):
    """图标指标卡（3–4 个）：图标 + 大数字 + 标签 + 说明。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"][:4]
    k = max(1, len(stats))
    gap = 32
    cw = (W - 2 * MARGIN - gap * (k - 1)) // k
    bottom = FOOTER_Y - 60
    est = max([_est_desc_h(s.get("desc", ""), 21, cw - 60, 170)
               for s in stats] or [0])
    # Q165：卡片高度按内容估行数，但设 360 下限——4 张短说明的卡只有 320
    # 高时会缩成页面中部一条，上下各空 200+；下限让卡片有分量，整块再按
    # 0.42 偏置（内容块略偏上比几何居中更稳）。
    ch = max(360, min(520, 258 + est + 34))
    room = bottom - top - 20
    if ch > room:
        ch = max(240, room)
    y = top + 20 + int(max(0, (bottom - top - 20 - ch)) * 0.42)
    for idx, s in enumerate(stats):
        x = MARGIN + idx * (cw + gap)
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=94, radius=0.06,
             line=pal["gold"], line_alpha=60, line_w=1.0)
        rect(slide, x, y, cw, 8, fill=pal["gold"] if idx % 2 == 0 else CYAN)
        icon_badge(slide, item_icon(s, idx, page), x + 40, y + 54, 27, pal)
        text(slide, x + 30, y + 104, cw - 60, 96, str(s.get("num", "")), 62,
             pal["gold"], bold=True, lh=1.05, fit=True, max_lines=1)
        text(slide, x + 30, y + 206, cw - 60, 44, s.get("label", ""), 27, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 30, y + 254, cw - 60, ch - 280, s.get("desc", ""), 21,
             colors["table_ink"], lh=1.4, fit=True)
    footer(slide, page, i, n, pal)


def render_stats_strip(slide, page, i, n, pal, img_path):
    """指标横带（4–6 个）：整幅一条横向面板，竖线分隔，数字主导。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    stats = page["stats"][:6]
    k = max(1, len(stats))
    bottom = FOOTER_Y - 70
    cw = (W - 2 * MARGIN) // k
    est = max([_est_desc_h(s.get("desc", ""), 20, cw - 56, 120)
               for s in stats] or [0])
    band_h = min(330, 190 + est + 40)
    room = bottom - top - 20
    if band_h > room:
        band_h = max(200, room)
    y = top + 20 + max(0, (bottom - top - 20 - band_h) // 2)
    rect(slide, MARGIN, y, W - 2 * MARGIN, band_h, fill=colors["card"],
         alpha=90, radius=0.04, line=pal["gold"], line_alpha=45, line_w=1.0)
    for idx, s in enumerate(stats):
        x = MARGIN + idx * cw
        if idx:
            rect(slide, x, y + 26, 1, band_h - 52, fill=INK, alpha=18)
        text(slide, x + 28, y + 34, cw - 56, 92, str(s.get("num", "")), 54,
             pal["gold"], bold=True, lh=1.05, fit=True, max_lines=1)
        text(slide, x + 28, y + 134, cw - 56, 38, s.get("label", ""), 25, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 28, y + 178, cw - 56, est + 8,
             s.get("desc", ""), 20, colors["table_ink"], lh=1.38, fit=True)
    footer(slide, page, i, n, pal)


def render_process_chevron(slide, page, i, n, pal, img_path):
    """箭头链（3–6 步）：首段五边形 + 后续 chevron 咬合，说明在链下。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    steps = page["steps"][:6]
    k = max(1, len(steps))
    avail_w = W - 2 * MARGIN
    # 链高随内容区高度自适应（固定 156 在 16:9 上偏扁，上下留白过大）；
    # 咬合深度与链高联动，保证箭头尖角正好被下一块的缺口咬住。
    # 链高按段数取比例：3 段每块极宽，扁带会显得拉伸；6 段则要压扁
    ratio = {3: 0.40, 4: 0.33}.get(k, 0.26)
    h = min(300, max(150, int((FOOTER_Y - 70 - top) * ratio)))
    overlap = int(h * 0.32)
    cw = (avail_w + overlap * (k - 1)) // k
    # 说明列必须避开 chevron 的咬合重叠区，否则相邻两段文字会串在一起
    desc_w = cw - overlap - 40
    t_size = 25 if k <= 4 else 22
    est = max([_est_desc_h(st.get("d", ""), 20, desc_w, 150)
               for st in steps] or [0])
    block = h + 18 + est
    # 同 icon_cards：0.42 偏置，避免"上方贴着导语、下方空一大截"
    y = top + 22 + int(max(0, (FOOTER_Y - 70 - top - 22 - block)) * 0.42)
    for idx, st in enumerate(steps):
        x = MARGIN + idx * (cw - overlap)
        kind = MSO_SHAPE.PENTAGON if idx == 0 else MSO_SHAPE.CHEVRON
        sp = slide.shapes.add_shape(kind, _px(x), _px(y), _px(cw), _px(h))
        try:
            sp.adjustments[0] = 0.32
        except Exception:
            pass
        sp.fill.solid()
        sp.fill.fore_color.rgb = RGBColor.from_string(_hex(pal["gold"]))
        _alpha(sp._element.spPr, 16 + idx * 9)
        sp.line.color.rgb = RGBColor.from_string(_hex(pal["gold"]))
        sp.line.width = Pt(1.0)
        _alpha(sp._element.spPr.find(qn("a:ln")), 55)
        sp.shadow.inherit = False
        tx = x + (46 if idx == 0 else 58)
        # 序号 + 标题按实际行数成组在链高内垂直居中（标题多为 1 行，固定
        # 2 行占位会让块内上密下空）
        nl = min(2, len(_wrap_est(st.get("h", ""), t_size, cw - 104, True)))
        ny = y + max(14, (h - (32 + int(nl * t_size * 1.2))) // 2)
        text(slide, tx, ny, cw - 90, 30, "%02d" % (idx + 1), 19,
             INK, bold=True, alpha=80, lh=1.0, fit=True, max_lines=1)
        text(slide, tx, ny + 32, cw - 104, 72, st.get("h", ""),
             t_size, INK, bold=True, lh=1.2, fit=True, max_lines=2)
        if st.get("d"):
            text(slide, x + 34, y + h + 18, desc_w, est + 8,
                 st.get("d", ""), 20, colors["table_ink"], lh=1.42, fit=True)
    footer(slide, page, i, n, pal)


def render_process_grid(slide, page, i, n, pal, img_path):
    """步骤网格（4–6 步）：3 列网格，卡间箭头指向下一步。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    steps = page["steps"][:6]
    k = max(1, len(steps))
    cols = 3
    rows = (k + cols - 1) // cols
    gap = 44
    avail_w = W - 2 * MARGIN
    cw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
    est = max([_est_desc_h(st.get("d", ""), 21, cw - 60, 150)
               for st in steps] or [0])
    ch = 116 + est + 26
    room = bottom - top - 16 - gap * (rows - 1)
    if ch * rows > room:
        ch = max(150, room // rows)
    y0 = top + 16 + max(0, (bottom - top - 16 - rows * ch
                            - gap * (rows - 1)) // 2)
    for idx, st in enumerate(steps):
        r_, c_ = divmod(idx, cols)
        x = MARGIN + c_ * (cw + gap)
        y = y0 + r_ * (ch + gap)
        rect(slide, x, y, cw, ch, fill=colors["card"], alpha=94, radius=0.05,
             line=pal["gold"], line_alpha=55, line_w=1.0)
        rect(slide, x, y, 6, ch, fill=pal["gold"] if idx % 2 == 0 else CYAN)
        oval(slide, x + 54, y + 52, 26, pal["gold"], alpha=22)
        text(slide, x + 28, y + 34, 52, 40, "%02d" % (idx + 1), 24, pal["gold"],
             bold=True, lh=1.0, fit=True, max_lines=1)
        text(slide, x + 96, y + 34, cw - 128, 44, st.get("h", ""), 26, INK,
             bold=True, lh=1.2, fit=True, max_lines=1)
        text(slide, x + 30, y + 96, cw - 60, est + 8, st.get("d", ""), 21,
             colors["table_ink"], lh=1.42, fit=True)
        if c_ < cols - 1 and idx + 1 < k:
            cy = y + ch // 2
            ax = x + cw + 8
            rect(slide, ax, cy - 1, gap - 30, 2, fill=pal["gold"], alpha=45)
            tri = slide.shapes.add_shape(
                MSO_SHAPE.ISOSCELES_TRIANGLE, _px(ax + gap - 32), _px(cy - 8),
                _px(15), _px(15))
            tri.rotation = 90
            tri.fill.solid()
            tri.fill.fore_color.rgb = RGBColor.from_string(_hex(pal["gold"]))
            _alpha(tri._element.spPr, 60)
            tri.line.fill.background()
            tri.shadow.inherit = False
    footer(slide, page, i, n, pal)


def render_timeline_dense(slide, page, i, n, pal, img_path):
    """密集里程碑（5–7 个）：等距节点 + 上方时间 + 下方标题与说明。"""
    INK, BODY, MUTED, DARKTXT, CYAN, colors = _colors(pal)
    bg(slide, pal)
    top = header(slide, pal, page["title"], page.get("lead"))
    items = page["items"][:7]
    k = max(1, len(items))
    avail_w = W - 2 * MARGIN
    step = avail_w // k
    bottom = FOOTER_Y - 70
    # 内容块高度 = 时间标签 54 + 节点/标题 100 + 说明估高，整体在内容区按 0.42
    # 的偏置居中：既不贴着导语，也不把下半页留成一片空场（Q163 目检结论）。
    est = max([_est_desc_h(it.get("d"), 19, step - 24, 3) for it in items] or [54])
    block_h = 54 + 100 + est + 10
    axis_y = top + int((bottom - top - block_h) * 0.42) + 54
    rect(slide, MARGIN + 8, axis_y, avail_w - 16, 2, fill=pal["gold"],
         alpha=50)
    rail_bot = axis_y + 100 + est + 8
    for idx, item in enumerate(items):
        cx = MARGIN + step // 2 + idx * step
        # 节点下方的细竖轨只包住内容块，不再拖到页底形成悬空的空场
        rect(slide, cx - 1, axis_y + 14, 2, max(0, rail_bot - axis_y - 14),
             fill=INK, alpha=12)
        if item.get("t"):
            text(slide, cx - step // 2 + 10, axis_y - 54, step - 20, 34,
                 item.get("t", ""), 22, pal["gold"], bold=True, lh=1.2,
                 fit=True, max_lines=1, align=PP_ALIGN.CENTER)
        oval(slide, cx, axis_y + 1, 9, pal["gold"])
        oval(slide, cx, axis_y + 1, 4, INK)
        text(slide, cx - step // 2 + 12, axis_y + 30, step - 24, 66,
             item.get("h", ""), 24, INK, bold=True, lh=1.25, fit=True,
             max_lines=2, align=PP_ALIGN.CENTER)
        text(slide, cx - step // 2 + 12, axis_y + 100, step - 24,
             bottom - (axis_y + 100), item.get("d", ""), 19,
             colors["table_ink"], lh=1.42, fit=True, align=PP_ALIGN.CENTER)
    footer(slide, page, i, n, pal)


NATIVE_RENDERERS = {
    "cover": render_cover,
    "section": render_section,
    "bullets": render_bullets,
    "stats": render_stats,
    "twocol": render_twocol,
    "image": render_image,
    "table": render_table,
    "image_text": render_image_text,
    "image_grid": render_image_grid,
    "timeline": render_timeline,
    "process": render_process,
    "quote": render_quote,
    "toc": render_toc,
    "end": render_end,
    # Q151 page variants: 键 = "role:variant"，主链路按 page["variant"] 查表；
    # DARK_RENDERERS 注册同名键，QA 预览逐变体对齐。
    "bullets:stack": render_bullets,
    "bullets:cards": render_bullets_cards,
    "bullets:image_text": render_bullets_image_text,
    "bullets:image_grid": render_bullets_image_grid,
    "bullets:icon_grid": _bullets_icon_grid,
    "bullets:pyramid": _bullets_pyramid,
    "stats:cards": render_stats,
    "stats:compare": render_stats_compare,
    "stats:hero_number": _stats_hero_number,
    "stats:dashboard": _stats_dashboard,
    "twocol:cards": render_twocol,
    "twocol:stack": render_twocol_stack,
    "twocol:versus": _twocol_versus,
    "image_text:side": render_image_text,
    "image_text:overlay": render_image_text_overlay,
    "image_text:split_2_1": _image_text_split_2_1,
    "image_grid:grid": render_image_grid,
    "image_grid:mosaic": render_image_grid_mosaic,
    "image_grid:film_strip": _image_grid_film_strip,
    "timeline:axis": render_timeline,
    "timeline:cards": render_timeline_cards,
    "timeline:roadmap": _timeline_roadmap,
    "process:cards": render_process,
    "process:rail": render_process_rail,
    "process:funnel": _process_funnel,
    "process:loop": _process_loop,
    "quote:callout": render_quote,
    "quote:banner": _quote_banner,
    "quote:sidebar": _quote_sidebar,
    "table:zebra": render_table,
    "table:matrix": _table_matrix,
    "table:ledger": _table_ledger,
    # Q163：图标 + 多段内容版式（2–7 段），预览端 dark_theme.py 同名登记。
    "bullets:icon_rows": render_bullets_icon_rows,
    "bullets:icon_cols": render_bullets_icon_cols,
    "bullets:icon_tiles": render_bullets_icon_tiles,
    "bullets:tiles": render_bullets_tiles,
    "bullets:ladder": render_bullets_ladder,
    "bullets:hex6": render_bullets_hex6,
    "stats:icon_cards": render_stats_icon_cards,
    "stats:strip": render_stats_strip,
    "process:chevron": render_process_chevron,
    "process:grid": render_process_grid,
    "timeline:dense": render_timeline_dense,
}
VARIANT_RENDERERS = {key: fn for key, fn in NATIVE_RENDERERS.items() if ":" in key}


def _resolve_img(ref, base_dir):
    if not ref:
        return None
    p = ref if os.path.isabs(ref) else os.path.join(base_dir, ref)
    return p if os.path.exists(p) else None


def _normalize_pal(pal):
    """补齐 editor 传入的三色 pal：master / 派生色 / theme 一个都不少。"""
    pal = dict(pal or {})
    # Q157：图片母版的浅色图池需要浅底 theme（深字）才可读——pal 未显式
    # 带 theme 时按母版自动推导，显式指定则完全尊重用户选择。
    if not pal.get("theme"):
        _pm = _master_of(pal)
        if _pm:
            from .masters_photo import default_theme_for
            _t = default_theme_for(_pm)
            if _t:
                pal["theme"] = _t
    pal["theme"] = resolve_deck_theme(pal.get("theme"))
    pal["master"] = _master_of(pal)
    # Q157：theme 调色板须先于 DEFAULT_COLORS 兜底——否则浅底 theme
    # （minimal_gray 的深色 ink）会被默认白色 ink 抢占，浅底图上文字不可读。
    for key, value in DECK_THEMES[pal["theme"]]["palette"].items():
        pal.setdefault(key, value)
    for key, value in DEFAULT_COLORS.items():
        pal.setdefault(key, value)
    # Q152 派生色（accent2/bg_top/bg_bottom/card_alt 等）以模型三色或主题
    # 三色为源补一遍，editor 只传 gold/top/bottom 时也不会 KeyError。
    derived = resolve_palette(None, fallback=_fallback_for(pal))
    for key in ("bg_top", "bg_bottom", "accent2", "card_alt"):
        pal.setdefault(key, derived[key])
    for key, src in (("accent", "gold"), ("accent2", "cyan"),
                     ("ink", "ink"), ("card", "card"), ("bg_bottom", "bottom"),
                     ("bg_top", "top")):
        pal.setdefault(key, pal.get(src))
    # Q161：四类语义色（主标题/子标题/分割线/正文）——_palette 已算过则沿用，
    # editor 直传三色时在这里补一次，保证每个渲染器都能读到。
    if not pal.get("t_title"):
        _apply_type_colors(pal)
    return pal


def _renderer_for(page):
    """按 role + variant 选渲染器；非法 variant 降级该 role 默认版式。"""
    role = page["role"]
    if role not in NATIVE_RENDERERS:
        raise ValueError("unknown role %r; available: %s"
                         % (role, ", ".join(sorted(NATIVE_RENDERERS))))
    variant = resolve_variant(role, page.get("variant"))
    key = f"{role}:{variant}" if variant else role
    return NATIVE_RENDERERS.get(key, NATIVE_RENDERERS[role])


def add_page_slide(prs, page, pal, img_path=None):
    """Append one native slide built from a role spec (used by editor ops).

    Page numbers get refreshed by the editor after structural ops; pass
    "no" explicitly for section pages so the big number stays right.
    """
    renderer = _renderer_for(page)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    n = len(prs.slides._sldIdLst)
    renderer(slide, page, n, n, _normalize_pal(pal), img_path)
    return slide


# ---------------------------------------------------------------- pipeline
def _fallback_for(pal):
    """把已有 pal / 旧主题 palette 整理成 palette.py 认的 fallback 三色。"""
    theme_pal = dict(DECK_THEMES[resolve_deck_theme(pal.get("theme"))]["palette"])

    def pick(*keys):
        for key in keys:
            value = pal.get(key) or theme_pal.get(key)
            if value:
                return value
        return ""

    return {"bg": pick("bg", "top", "dark") or "0A1E33",
            "bg_top": pick("bg_top", "top"),
            "bg_bottom": pick("bg_bottom", "bottom"),
            "accent": pick("accent", "gold") or "#FFB545",
            "ink": pick("ink", "darktxt") or "FFFFFF",
            "accent2": pick("accent2", "cyan")}


def _palette(vi):
    """母版 + 配色两条轴合成一份 pal。

    master：vi["master"]（缺失/非法回落旧 theme 映射的母版）。
    colors：vi["colors"]（模型三色）优先，缺省用旧 theme 自带配色，再缺省用
            模板 VI（brand→bg，accent→accent）；其余派生色由
            palette.resolve_palette 统一算。输出同时含 master / theme /
    全部颜色键与旧键别名（gold/top/bottom/cyan），兼容旧调用方。
    """
    theme = resolve_deck_theme(vi.get("theme"))
    spec = DECK_THEMES[theme]
    brand = (vi.get("brand") or "").lstrip("#")
    dark = (vi.get("dark") or "").lstrip("#")
    fallback = {
        "bg": brand or "0A1E33",
        "top": brand,
        "bottom": dark,
        "accent": (vi.get("accent") or "").lstrip("#") or "FFB545",
        "ink": "FFFFFF",
    }
    fallback.update({k: v for k, v in spec["colors"].items() if v})
    # Q161：主题自带 palette 的渐变两端优先于模板 VI——否则会出现
    # "bg 是浅灰（minimal_gray）但 bg_top/bg_bottom 还是模板 VI 的蓝"，
    # 文字按浅底推成深色、却压在中蓝渐变上，直接不可读。
    for _k in ("top", "bottom"):
        if spec["palette"].get(_k):
            fallback[_k] = spec["palette"][_k]
    colors = resolve_palette(vi.get("colors"), fallback=fallback)

    pal = dict(colors)
    pal["gold"] = pal["accent"]
    pal["top"] = pal["bg_top"]
    pal["bottom"] = pal["bg_bottom"]
    pal["cyan"] = pal["accent2"]
    if not vi.get("colors"):
        # 无模型配色 = 走旧主题路径：文字/面板/辅色沿用旧表，保证视觉回归；
        # 主题自带 palette 再叠加一次（gold/cyan/top/bottom 同步别名）。
        for key, value in DEFAULT_COLORS.items():
            pal[key] = value
        for key, value in spec["palette"].items():
            pal[key] = value
        for src, alias in (("gold", "accent"), ("cyan", "accent2"),
                           ("top", "bg_top"), ("bottom", "bg_bottom")):
            if src in spec["palette"]:
                pal[alias] = spec["palette"][src]
        pal["cyan"] = spec["palette"].get("cyan") or CYAN
        pal["accent2"] = pal["cyan"]
        pal["bg"] = pal["bg_top"]
    pal["theme"] = theme
    pal["master"] = resolve_master(vi.get("master") or spec["master"])
    # Q161：主标题/子标题/分割线/正文的默认搭配由主色推导；content 的
    # colors 里显式写了 title/subtitle/rule/rule2/text 则原样采用。
    # 旧主题自带 palette 视为"已设计好的双色"，显式给 accent2 才用第二主色。
    _explicit2 = bool((vi.get("colors") or {}).get("accent2")) or not vi.get("colors")
    _apply_type_colors(pal, vi.get("colors"), _explicit2)
    return pal


def generate_native(template_path, content, out_path, vi_override=None,
                    base_dir=None, remap_fonts=True, embed_fonts=False,
                    scene_dir=None):
    """Route 3 entry: build a fully editable .pptx from structured content.

    remap_fonts: 把 deck 内任何残留字体名统一为商用免费字体
                （latin/cs→Noto Sans，ea→思源黑体；本路线输出本就只用这套
                 ﻿双轨字体，属幂等保险）。
    embed_fonts: 把思源黑体 + Noto Sans 嵌入 pptx（+18MB），未装这些字体的
                 机器也能原样渲染（opt-in）。
    """
    template_path, _template_source = resolve_template(template_path)
    base_dir = base_dir or (os.path.dirname(os.path.abspath(template_path))
                            if template_path else os.getcwd())
    vi = extract_vi(template_path)
    # Q152：content 顶层可带 master / colors / theme，与 vi_override 并列。
    # 非法值一律降级（masters.resolve_master / palette.resolve_palette），不崩。
    if isinstance(content, dict):
        for key in ("theme", "master", "colors"):
            if content.get(key) is not None:
                vi[key] = content[key]
        # Q160：deck 级标题区隔线形态（bar/bar_split/hair/fade/double/none）
        if content.get("title_rule") is not None:
            vi["title_rule"] = content["title_rule"]
    # Q157：图片母版的浅色图池需要浅底 theme（深字）才可读——未显式
    # 指定 theme 时按母版自动推导，显式指定则完全尊重用户选择。
    if not vi.get("theme") and vi.get("master"):
        from .masters_photo import default_theme_for
        _dt = default_theme_for(vi["master"])
        if _dt:
            vi["theme"] = _dt
    if vi_override:
        vi.update(vi_override)
    # Q164：实景配图按内容动态出图——先按 prompt 哈希回填缓存里的图片，
    # 缺图的槽位记下来，由构建流程提示"先出图"（绝不回退成图标/线稿）。
    from .scene_images import ensure as _scene_ensure
    from .scene_images import report_lines as _scene_report
    # 实景图缓存默认放在 deck 同级 assets_scene/（与出片文件放在一起，
    # 换机器/换目录时跟着走）；调用方可显式覆盖。
    scene_dir = scene_dir or os.path.join(
        os.path.dirname(os.path.abspath(out_path)), "assets_scene")
    _scene_missing = _scene_ensure(content, scene_dir)
    pal = _palette(vi)
    pal["_base_dir"] = base_dir  # Q157：图片母版解析 bg_image 相对路径用
    # Q160：标题区隔线形态在 deck 级定一次，全篇内容页共用同一条
    if vi.get("title_rule") is not None:
        pal["title_rule"] = vi["title_rule"]

    prs = Presentation()
    prs.slide_width = Emu(12192000)   # 16:9
    prs.slide_height = Emu(6858000)
    blank = prs.slide_layouts[6]

    slides = content["slides"]
    total = len(slides)
    missing = []
    PHOTO_MISSING.clear()
    for i, page in enumerate(slides, 1):
        slide = prs.slides.add_slide(blank)
        role = page["role"]
        if role not in NATIVE_RENDERERS:
            raise ValueError("unknown role %r on slide %d; available: %s"
                             % (role, i, ", ".join(sorted(NATIVE_RENDERERS))))
        img_path = None
        ref = page.get("image")
        if ref:
            img_path = _resolve_img(ref, base_dir)
            if img_path is None:
                missing.append("slide %d: image %r" % (i, ref))
        # multi-image roles (image_grid): resolve page["images"] into a list;
        # entries may be plain path strings or {"src": ..., "caption": ...}
        refs = page.get("images") or ([ref] if ref else [])
        # Q164：images 条目支持 {"path": ...}（scene_images.ensure 回填）与
        # {"src": ...}（用户显式素材）两种键。
        page["_img_paths"] = [
            _resolve_img(r if isinstance(r, str)
                         else (r.get("src") or r.get("path")), base_dir)
            for r in refs]
        for k, p in enumerate(page["_img_paths"]):
            if p is None and k < len(refs):
                missing.append("slide %d: images[%d] %r"
                               % (i, k, refs[k] if isinstance(refs[k], str)
                                  else (refs[k].get("src")
                                        or refs[k].get("path"))))
        page.setdefault("_placeholder_seed", "%02d-%s" % (i, role))
        # Q157：图片母版需要页面语境来确定性选背景图。
        pal["_photo_ctx"] = {"role": role, "index": i,
                             "title": page.get("title", ""),
                             "bg_image": page.get("bg_image"),
                             "bg_image_tag": page.get("bg_image_tag"),
                             "base_dir": base_dir}
        _renderer_for(page)(slide, page, i, total, pal, img_path)

    if missing:
        sys.stderr.write("WARNING: image file(s) not found (layout kept with "
                         "placeholder panels): %s\n" % "; ".join(missing))
    if _scene_missing:
        sys.stderr.write("WARNING: %d 个实景图槽缺图（已用中性灰片占位，"
                         "请先按 prompt 出图再重建）：\n  %s\n"
                         % (len(_scene_missing),
                            "\n  ".join(_scene_report(_scene_missing))))

    font_report = remap_presentation(prs) if remap_fonts else None
    try:
        prs.core_properties.title = slides[0].get("title", "PPT")
    except Exception:
        pass
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    prs.save(out_path)
    embed_report = _embed_fonts(out_path) if embed_fonts else None
    return {"out": out_path, "slides": total, "fonts": font_report,
            "embedded": embed_report,
            "photo_missing": [s["prompt"] for s in _scene_missing]}
