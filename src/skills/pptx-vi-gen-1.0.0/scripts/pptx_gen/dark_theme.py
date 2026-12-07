"""Dark-navy default theme for route 2 previews (QA only, never deck output).

render.py installs DARK_RENDERERS as the default RENDERERS after defining
the original light renderers (kept as render.LIGHT_RENDERERS). Palette is
resolved from the extracted VI (accent / brand / dark) with navy-gold
defaults as fallback, so vi_override can recolor a dark deck.

Every renderer here mirrors native.py's layout geometry parameter-for-
parameter (native.py is the deck source of truth; this module only paints
the same layout with Pillow for eyeball QA).
"""
import io
import math

from PIL import Image, ImageDraw

from .icons import icon_badge_pil, item_icon
from .masters import draw_background as _draw_background
from .masters import draw_footer as _draw_footer
from .masters import draw_hero as _draw_hero
from .masters import draw_title as _draw_title
from .masters import resolve_master as _resolve_master
from .native import (DECK_THEMES, DEFAULT_COLORS, DEFAULT_THEME,
                     _cells_2col, neutral_photo_placeholder,
                     placeholder_png_bytes, resolve_deck_theme, theme_master)
from .native import _palette as _native_palette
from .preview_backend import backend_for

W, H = 1920, 1080
MARGIN = 120
FOOTER_Y = 1000

INK = "#FFFFFF"       # headings on dark
BODY = "#E8F0F8"      # body text on dark
MUTED = "#A9C2DA"     # secondary text on dark
DARKTXT = "#0A1E33"   # text on gold fills
CYAN = "#35B8D9"      # fixed secondary accent
ONWHITE = "#5A6B7E"   # muted text inside white cards
CELLTXT = "#1F2937"   # table body text

DEFAULTS = {"gold": "#FFB545", "top": "#14395F", "bottom": "#0A1E33"}


def _cos(ang):
    return math.cos(ang)


def _sin(ang):
    return math.sin(ang)


def _pal(c):
    """预览配色与原生 deck 走同一个 _palette（母版 + 三色两条轴）。"""
    vi = dict(c.vi)
    vi.setdefault("brand", DEFAULTS["top"])
    vi.setdefault("accent", DEFAULTS["gold"])
    vi.setdefault("dark", DEFAULTS["bottom"])
    pal = _native_palette(vi)
    # 兼容旧调用方：预览侧仍用 gold/top/bottom 命名。
    # Q161：gold 跟随"分割线语义色"（默认即主色，贴底色时才加深），
    # 否则预览端会把原生端算好的分割线色覆盖回未经修正的主色。
    pal["gold"] = pal.get("t_rule") or pal.get("accent") or DEFAULTS["gold"]
    pal["top"] = pal.get("bg_top") or DEFAULTS["top"]
    pal["bottom"] = pal.get("bg_bottom") or DEFAULTS["bottom"]
    # 页面语境透传：图片母版的骨架装饰按 role 关闭，与原生端一致
    ctx = getattr(c, "_page_ctx", None)
    if ctx:
        pal["_photo_ctx"] = ctx
    # Q160：deck 级标题区隔线形态（vi 里带了才透传，否则按母版样式取默认）
    if c.vi.get("title_rule") is not None:
        pal["title_rule"] = c.vi["title_rule"]
    return pal


def _bind(pal):
    """主题色绑定为局部变量，渲染函数正文无需逐处改写。"""
    colors = dict(DEFAULT_COLORS)
    colors.update(DECK_THEMES[resolve_deck_theme(pal.get("theme"))]["palette"])
    for key in DEFAULT_COLORS:
        if key in pal:
            colors[key] = pal[key]
    if pal.get("accent2"):
        colors["cyan"] = pal["accent2"]
    if pal.get("accent"):
        colors["gold"] = pal["accent"]
    # Q161：四类语义色与原生端同一套（主标题/分割线/正文），保证逐点一致
    colors["ink"] = pal.get("t_title") or colors["ink"]
    colors["body"] = pal.get("t_text") or colors["body"]
    colors["gold"] = pal.get("t_rule") or colors["gold"]
    return (colors["ink"], colors["body"], colors["muted"],
            colors["darktxt"], colors["cyan"],
            colors["card_alt"], colors["table_ink"])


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


def _master_of(pal):
    """预览与 deck 同一份母版解析：pal["master"] 优先，回落旧 theme 映射。"""
    return _resolve_master(pal.get("master") or theme_master(pal.get("theme")))


def _master_pal(pal):
    """masters.py 只认颜色键；alpha 语义与原生端一致（百分比）。"""
    return {
        "accent": pal.get("gold"),
        "accent2": pal.get("cyan"),
        "ink": pal.get("ink"),
        "card": pal.get("card") or DEFAULT_COLORS["card"],
        "bg_top": pal.get("top"),
        "bg_bottom": pal.get("bottom"),
        # 页面语境必须透传：图片母版的骨架装饰按 role 关闭
        "_photo_ctx": pal.get("_photo_ctx"),
        # Q160：标题区隔线形态是 deck 级选择，预览端必须与原生端同值
        "title_rule": pal.get("title_rule"),
        # Q161：分割线语义色（默认 = 主色 / 主色浅调）。白名单漏了这两个键，
        # 预览会退回 accent2（色相偏移的辅色），出现"原生端浅琥珀、预览端
        # 橄榄绿"的双端不一致。
        "t_rule": pal.get("t_rule"),
        "t_rule2": pal.get("t_rule2"),
    }


def _page_decor(c, pal):
    """页面背景装饰骨架：调用 masters.py 的同一份几何（Pillow 后端）。"""
    _draw_background(backend_for(c), _master_of(pal), _master_pal(pal))


# Q157 图片母版：预览端合成全幅背景图 + 自适应遮罩（与原生同一遮罩公式）。
def _photo_layer_preview(c, pal, hero: bool):
    from .master_bg_assets import pick_bg_image
    ctx = getattr(c, "_page_ctx", None) or {}
    role = ctx.get("role")
    if hero and role in ("cover", "toc"):
        return
    if not hero and role not in ("cover", "toc"):
        return
    master = _master_of(pal)
    if not master.startswith("photo_"):
        return
    img_path = pick_bg_image(ctx, master, ctx.get("index", 0),
                             ctx.get("base_dir"))
    if not img_path:
        return
    mp = _master_pal(pal)
    from .palette import is_dark as _isdark
    dark_bg = _isdark(mp.get("bg") or mp.get("bg_top") or "0A1E33")
    bright = 0.4
    try:
        from PIL import Image as _PILImage, ImageStat as _Stat
        with _PILImage.open(img_path) as im:
            bright = sum(_Stat.Stat(im.convert("L")).mean) / 255.0
    except Exception:
        return
    from .masters_photo import overlay_alpha_for
    from .render import _rgba as _rgba_from_render, _hex as _hex_from_render
    base = _hex_from_render(mp.get("bg") or mp.get("bg_top") or mp.get("accent"))
    a = overlay_alpha_for(bright, dark_bg)
    im = Image.open(img_path).convert("RGBA").resize((c.w, c.h))
    c.img.paste(im, (0, 0), im)
    # 半透明遮罩：按图片亮度自适应，压住背景图保证文字可读。
    overlay = Image.new("RGBA", (c.w, c.h),
                        _rgba_from_render(base, int(a * 255 / 100)))
    c.img = Image.alpha_composite(c.img.convert("RGBA"), overlay).convert("RGB")
    # img 引用已替换，必须重建 ImageDraw，否则后续文字会画到被丢弃的旧图上。
    c.d = ImageDraw.Draw(c.img, "RGBA")
    if role == "toc":
        # Q160：目录项多时排到图片下半部亮区 → 底部再叠一道分带渐隐
        # 压暗色取"安全端"：深底用 bottom（更暗），浅底用 top（更亮）
        scrim = ((mp.get("bg_bottom") or mp.get("bottom")) if dark_bg
                 else (mp.get("bg_top") or mp.get("top"))) or base
        _scrim_bottom_preview(c, scrim, a)


def _scrim_bottom_preview(c, fill, a, top=400, bands=22):
    """与原生端 _scrim_bottom 同一份几何/透明度曲线。"""
    hh = (c.h - top) / float(bands)
    sa = max(float(a), 62.0)
    for k in range(bands):
        t = (k + 1) / float(bands)
        al = int(sa * 0.95 * (t ** 1.1))
        if al > 0:
            y0 = top + k * hh
            c.card([0, y0, c.w, y0 + hh + 1], fill, alpha=_a(al), radius=0)


def _hero_decor_preview(c, pal):
    """封面/章节/金句/尾页的标题区装饰：同一份 masters 几何。"""
    _photo_layer_preview(c, pal, hero=True)
    _draw_hero(backend_for(c), _master_of(pal), _master_pal(pal))


def page_bg(c):
    """主题渐变 + 母版装饰骨架（与原生 deck 逐形状一致）。"""
    p = _pal(c)
    c.vgrad(p["top"], p["bottom"])
    # Q157：图片母版的封面/目录在渐变之上、骨架之下铺背景图。
    _photo_layer_preview(c, p, hero=False)
    _page_decor(c, p)


def _title_spec(c, pal):
    return _draw_title(backend_for(c), _master_of(pal), _master_pal(pal))


def dark_header(c, title, lead=None):
    p = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(p)
    spec = _title_spec(c, p)
    ts = c.fit_line_size(title, "title", spec["size"], spec["w"])
    anchor = "ma" if spec["align"] == "center" else "la"
    c.text((spec["x"] if spec["align"] != "center" else spec["x"] + spec["w"] // 2,
            spec["y"] + 6), title, ts, INK, kind="title", anchor=anchor)
    # Q160：标题区隔线画在标题框下沿；导语若与之相撞，整体下移让位
    ry = spec.get("_rule_y")
    shift = 0
    if ry is not None and lead and spec.get("lead"):
        shift = max(0, int(round(ry + 14 - spec["lead"]["y"])))
    if lead:
        ls = spec["lead"]
        # Q161：导语用"子标题"语义色（主色同族），与原生端同值
        c.text((ls["x"], ls["y"] + shift), lead, ls["size"],
               p.get("t_sub") or MUTED,
               max_w=ls["w"] - 40, fit=True, max_h=60)
        return spec["content_top"] + 43 + shift
    return spec["content_top"] + shift


def dark_footer(c, page, i, n):
    p = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(p)
    # Q161：页脚用原始 ink（不跟主标题色），与原生端一致
    foot_ink = p.get("ink") or INK
    spec = _draw_footer(backend_for(c), _master_of(p), _master_pal(p))
    ox, oy, ow, oh, oa = spec["org"]
    c.text((ox if oa != "right" else ox + ow, oy), page.get("org", ""), 24,
           foot_ink, alpha=150, anchor="la" if oa == "left" else "ra")
    px, py, pw, ph, pa = spec["page"]
    anchor = {"left": "la", "right": "ra", "center": "ma"}[pa]
    x = px if pa == "left" else (px + pw if pa == "right" else px + pw // 2)
    c.text((x, py), f"{i:02d} / {n:02d}", 24, foot_ink, alpha=150, anchor=anchor)

def _paste_fit(c, img, box):
    """Paste img into box [x1,y1,x2,y2] with COVER crop (no letterbox).

    Q164：实景图必须铺满槽位——原来按 contain 缩放会留黑边，成片里看着像
    "图放错了"；cover 是居中裁切填满。
    """
    iw, ih = box[2] - box[0], box[3] - box[1]
    if iw <= 0 or ih <= 0:
        return
    tr = iw / float(ih)
    sr = img.width / float(img.height)
    if sr > tr + 1e-6:
        cwid = max(1, int(round(img.height * tr)))
        left = (img.width - cwid) // 2
        img = img.crop((left, 0, left + cwid, img.height))
    elif sr < tr - 1e-6:
        chg = max(1, int(round(img.width / tr)))
        top = (img.height - chg) // 2
        img = img.crop((0, top, img.width, top + chg))
    im = img.resize((iw, ih))
    c.img.paste(im, (box[0], box[1]), im if im.mode == "RGBA" else None)


def _img_card(c, box, img, pal):
    """主题化图片卡：缺图时填确定性占位图，不再出现纯白空白框。"""
    c.card(box, pal["top"], radius=26, outline=pal["gold"],
           outline_alpha=110, width=2)
    inner = [box[0] + 20, box[1] + 20, box[2] - 20, box[3] - 20]
    if img is not None:
        _paste_fit(c, img, inner)
    else:
        # bullets:image_text / bullets:image_grid 的预览适配层不产出 image 引用，
        # 这里直接补一张与 deck 同主题的占位图（本地生成，无外链/网络）。
        seed = "preview-%d-%d-%d-%d" % tuple(int(v) for v in inner)
        placeholder = Image.open(io.BytesIO(neutral_photo_placeholder(
            size=(inner[2] - inner[0], inner[3] - inner[1]),
            theme=pal.get("theme")))).convert("RGB")
        c.img.paste(placeholder, (inner[0], inner[1]))


# ------------------------------- renderers -------------------------------
def render_cover(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    # Q157：封面不走 page_bg()，需在此处铺背景图（对齐原生端 bg() 的行为）。
    _photo_layer_preview(c, pal, hero=False)
    _hero_decor_preview(c, pal)
    c.card([MARGIN, 300, MARGIN + 220, 314], pal["gold"], radius=7)
    ts = c.fit_line_size(p["title"], "title", 120, c.w - 2 * MARGIN)
    c.text((MARGIN, 330), p["title"], ts, INK, kind="title")
    if p.get("subtitle"):
        ss = c.fit_line_size(p["subtitle"], "body", 42, c.w - 2 * MARGIN)
        # Q161：封面副标题走"子标题"语义色（主色同族），与原生端同值
        c.text((MARGIN, 560), p["subtitle"], ss, pal.get("t_sub") or CYAN)
    # key-number chips (content-driven: page["chips"] = ["...", ...])
    x, y = MARGIN, 660
    for t in p.get("chips", []):
        tw = int(c.textwidth(t, "body", 32))
        c.card([x, y, x + tw + 64, y + 72], INK, alpha=14, radius=36,
               outline=pal["gold"], outline_alpha=95, width=2)
        c.text((x + 32, y + 36), t, 32, INK, anchor="lm")
        x += tw + 64 + 26
    meta = "   ·   ".join(t for t in (p.get("date"), p.get("org")) if t)
    if meta:
        c.text((MARGIN, 820), meta, 32, MUTED, alpha=235)
    c.card([MARGIN, 900, c.w - MARGIN, 903], pal["gold"], alpha=90)
    c.card([MARGIN, 903, MARGIN + 120, 911], CYAN, alpha=70)


def render_section(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    _hero_decor_preview(c, pal)
    c.text((MARGIN, 230), p.get("no", f"{i:02d}"), 210, pal["gold"],
           kind="title", alpha=95)
    c.card([MARGIN, 500, MARGIN + 130, 510], pal["gold"], radius=5)
    ts = c.fit_line_size(p["title"], "title", 78, c.w - 2 * MARGIN - 200)
    c.text((MARGIN, 546), p["title"], ts, INK, kind="title")
    if p.get("lead"):
        c.text((MARGIN, 700), p["lead"], 34, pal.get("t_sub") or MUTED,
               max_w=c.w - 2 * MARGIN - 240)
    dark_footer(c, p, i, n)


def render_bullets(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = p["items"]
    if not _master_of(pal).startswith("photo_"):
        # 几何母版：内容区有母版装饰，铺面板会与之打架 → 沿用行式排版
        avail = FOOTER_Y - 40 - top
        rh = min(190, avail // max(1, len(items)))
        y = top + 16
        for idx, it in enumerate(items):
            c.circle(MARGIN + 36, y + 42, 34, pal["gold"])
            c.center((MARGIN + 36, y + 42), f"{idx + 1}", 30, DARKTXT,
                     kind="title")
            c.card([MARGIN + 80, y + 16, MARGIN + 83, y + rh - 36], CYAN,
                   alpha=55, radius=2)
            hs = c.fit_line_size(it["h"], "title", 38,
                                 c.w - MARGIN - 96 - MARGIN)
            c.text((MARGIN + 96, y), it["h"], hs, INK, kind="title")
            c.text((MARGIN + 96, y + 56), it.get("d", ""), 28, BODY,
                   max_w=c.w - MARGIN - 96 - MARGIN, lh=1.35, fit=True,
                   max_h=rh - 64)
            y += rh
        dark_footer(c, p, i, n)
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
    x0, x1 = MARGIN, c.w - MARGIN
    for idx, it in enumerate(items):
        y = y0 + idx * rh
        c.card([x0, y, x1, y + ph], INK, alpha=_a(7), radius=18,
               outline=INK, outline_alpha=_a(20), width=2)
        cx, cy = x0 + 44 + rad, y + ph / 2
        c.circle(cx, cy, rad, pal["gold"])
        c.center((cx, cy), str(idx + 1), 28, DARKTXT, kind="title")
        # 标题与正文同一起点 tx，整体在面板内垂直居中 → 对齐由构造保证
        tx = cx + rad + 44
        tw = x1 - tx - 44
        block_h = head * 1.3 + ((bsz * 1.35 + 12) if it.get("d") else 0)
        by = cy - block_h / 2
        hs = c.fit_line_size(it["h"], "title", head, tw)
        c.text((tx, by), it["h"], hs, INK, kind="title")
        if it.get("d"):
            c.text((tx, by + head * 1.3 + 12), it["d"], bsz, BODY,
                   max_w=tw, lh=1.35, fit=True,
                   max_h=max(30, ph - head * 1.3 - 40))
    dark_footer(c, p, i, n)


def render_stats(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"]
    cols = min(len(stats), 4)
    gap = 36
    cw = (c.w - 2 * MARGIN - gap * (cols - 1)) // cols

    def _card_h(s):
        d = s.get("desc", "")
        d_h = 0
        if d:
            ds = c.fit_size(d, "body", 25, cw - 52, 130, 1.3)
            d_h = int(ds * 1.3) * len(c.wrap(d, "body", ds, cw - 52))
        return int(274 + d_h + 34)

    ch = max(_card_h(s) for s in stats)
    avail_bot = FOOTER_Y - 60
    y = top + 56 + max(0, (avail_bot - top - 56 - ch) // 2)
    x = MARGIN
    for s in stats:
        c.card([x, y, x + cw, y + ch], INK, alpha=12, radius=26,
               outline=INK, outline_alpha=30, width=2)
        c.card([x + 26, y + 30, x + 26 + 60, y + 36], pal["gold"], radius=3)
        ns = c.fit_line_size(s["num"], "title", 104, (cw - 52) * 0.92)
        c.text((x + 26, y + 74), s["num"], ns, pal["gold"], kind="title")
        ls = c.fit_line_size(s["label"], "title", 32, cw - 52)
        c.text((x + 26, y + 218), s["label"], ls, INK, kind="title")
        if s.get("desc"):
            c.text((x + 26, y + 274), s["desc"], 25, BODY,
                   max_w=cw - 52, lh=1.3, fit=True, max_h=ch - 274 - 28)
        x += cw + gap
    dark_footer(c, p, i, n)


def render_table(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    head, rows = p["head"], p["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, c.w - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    if p.get("caption"):
        area_bot -= 60
    nrow = len(rows) + 1
    rh = max(44, min(92, (area_bot - area_top) // nrow))
    weights = []
    for ci in range(ncol):
        m = c.textwidth(str(head[ci]), "title", 26)
        for r in rows:
            m = max(m, c.textwidth(str(r[ci]), "body", 24))
        weights.append(m)
    tot = sum(weights) or 1
    # Q151 缺陷 A：原按整宽直接比例分配会让末列在长文本权重集中时变负，
    # 改为每列先留最小宽度再分剩余量，保证每列都为正且总宽等于版面宽。
    floor = min(120, area_w // max(1, ncol))
    extra = max(0, area_w - floor * ncol)
    col_w = [floor + int(extra * wgt / tot) for wgt in weights]
    col_w[-1] += area_w - sum(col_w)
    x = area_x
    # Q162：表头/斑马纹必须跟配色走——原来写死 pal["top"] + #FFFFFF 与
    # #EDF2F9，深色 deck 上会变成"深蓝表头 + 白底白字"，与原生端完全不符。
    for ci in range(ncol):
        c.card([x, area_top, x + col_w[ci], area_top + rh + 6],
               pal.get("gold") or pal["top"], radius=0)
        c.text((x + 14, area_top + rh // 2 - 16), str(head[ci]), 26,
               DARKTXT, kind="title", max_w=col_w[ci] - 28, anchor="lm")
        x += col_w[ci]
    for r, row in enumerate(rows):
        y = area_top + rh + 6 + r * rh
        c.card([area_x, y, area_x + area_w, y + rh],
               pal.get("card") if r % 2 == 0 else pal.get("card_alt"),
               radius=0)
        x = area_x
        for ci, val in enumerate(row):
            s = str(val)
            if _is_num(s):
                c.text((x + col_w[ci] - 14, y + rh // 2 - 14), s, 24, CELLTXT,
                       max_w=col_w[ci] - 28, anchor="rm")
            elif ci == 0:
                c.text((x + 14, y + rh // 2 - 14), s, 24, CELLTXT,
                       max_w=col_w[ci] - 28, anchor="lm")
            else:
                c.text((x + col_w[ci] // 2, y + rh // 2 - 14), s, 24, CELLTXT,
                       max_w=col_w[ci] - 28, anchor="mm")
            x += col_w[ci]
    c.card([area_x, area_top + rh + 6, area_x + area_w, area_top + rh + 10],
           pal["gold"], radius=2)
    if p.get("caption"):
        c.text((area_x, area_top + rh * nrow + 18), p["caption"], 24, MUTED,
               max_w=area_w)
    dark_footer(c, p, i, n)


def render_twocol(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    cols = [p["left"], p["right"]]
    gap = 48
    cw = (c.w - 2 * MARGIN - gap) // 2
    bottom = FOOTER_Y - 60
    strip = [CYAN, pal["gold"]]
    item_h = 92
    n_max = max(len(col["items"]) for col in cols)
    card_h = 150 + n_max * item_h + 36
    y0 = top + 12 + max(0, (bottom - top - 12 - card_h) // 2)
    for k, col in enumerate(cols):
        x = MARGIN + k * (cw + gap)
        c.card([x, y0, x + cw, y0 + card_h], INK, alpha=12, radius=26,
               outline=INK, outline_alpha=28, width=2)
        c.card([x, y0, x + cw, y0 + 10], strip[k], radius=6)
        ts = c.fit_line_size(col["h"], "title", 40, cw - 72)
        c.text((x + 36, y0 + 52), col["h"], ts, strip[k], kind="title")
        for j, it in enumerate(col["items"]):
            yy = y0 + 150 + j * item_h + (item_h - 44) // 2
            c.circle(x + 46, yy + 20, 7, strip[k])
            c.text((x + 70, yy), it, 28, BODY, max_w=cw - 106, lh=1.34,
                   fit=True, max_h=44)
    dark_footer(c, p, i, n)


def render_image(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    box_top, box_bottom = top + 16, FOOTER_Y - 90
    avail_h = box_bottom - box_top
    cap_h = 76 if p.get("caption") else 0
    img = getattr(c, "_page_image", None)
    if img is not None:
        max_iw, max_ih = c.w - 2 * MARGIN, avail_h - 56 - cap_h
        r = min(max_iw / img.width, max_ih / img.height)
        nw, nh = int(img.width * r), int(img.height * r)
        card_w = min(c.w - 2 * MARGIN, nw + 56)
        card_h = nh + 56 + cap_h
        cx = MARGIN + (c.w - 2 * MARGIN - card_w) // 2
        cy = box_top + max(0, (avail_h - card_h) // 2)
        c.card([cx, cy, cx + card_w, cy + card_h], "#FFFFFF", radius=26,
               outline=pal["gold"], outline_alpha=120, width=2)
        im = img.resize((nw, nh))
        c.img.paste(im, (cx + (card_w - nw) // 2, cy + 28),
                    im if im.mode == "RGBA" else None)
        if p.get("caption"):
            c.text((cx + 28, cy + card_h - 62), p["caption"], 26, ONWHITE,
                   max_w=card_w - 56)
    else:
        c.card([MARGIN, box_top, c.w - MARGIN, box_bottom], "#FFFFFF",
               radius=26, outline=pal["gold"], outline_alpha=120, width=2)
        c.text((MARGIN + 28, box_top + avail_h // 2 - 24), "图片占位", 26,
               ONWHITE, max_w=c.w - 2 * MARGIN - 56)
    dark_footer(c, p, i, n)


def render_image_text(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 60
    gap = 56
    img_w = int((c.w - 2 * MARGIN - gap) * 0.52)
    txt_w = c.w - 2 * MARGIN - gap - img_w
    side = p.get("side", "left")
    ix = MARGIN if side == "left" else MARGIN + txt_w + gap
    tx = MARGIN if side == "right" else MARGIN + img_w + gap
    _img_card(c, [ix, top + 16, ix + img_w, bottom],
              (getattr(c, "_page_images", None) or [None])[0], pal)
    y = top + 44
    if p.get("h"):
        ts = c.fit_line_size(p["h"], "title", 40, txt_w)
        y = c.text((tx, y), p["h"], ts, INK, kind="title") + 14
    pts = p.get("points", [])
    chips = p.get("chips") or []
    area_bot = bottom - 84 if chips else bottom - 16
    slot = (area_bot - y) // max(1, len(pts))
    for j, pt in enumerate(pts):
        py = y + j * slot
        if isinstance(pt, dict):
            c.circle(tx + 10, py + 20, 7, pal["gold"])
            hs = c.fit_line_size(pt.get("h", ""), "title", 30, txt_w - 34)
            c.text((tx + 34, py), pt.get("h", ""), hs, INK, kind="title")
            if pt.get("d"):
                c.text((tx + 34, py + 58), pt["d"], 26, BODY,
                       max_w=txt_w - 34, lh=1.35, fit=True, max_h=slot - 66)
        else:
            c.circle(tx + 10, py + 18, 7, pal["gold"])
            c.text((tx + 34, py), str(pt), 28, BODY, max_w=txt_w - 34,
                   lh=1.34, fit=True, max_h=slot - 16)
    dark_footer(c, p, i, n)


def render_image_grid(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 80
    if p.get("caption"):
        bottom -= 56
    imgs = p.get("images") or ([p["image"]] if p.get("image") else [])
    images = getattr(c, "_page_images", None) or []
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
    cw = (c.w - 2 * MARGIN - gap * (cols - 1)) // cols
    ch = (bottom - top - gap * (rows_n - 1)) // rows_n
    for idx in range(cols * rows_n):
        r, cc = divmod(idx, cols)
        x = MARGIN + cc * (cw + gap)
        y = top + r * (ch + gap)
        _img_card(c, [x, y, x + cw, y + ch - 66],
                  images[idx] if idx < len(images) else None, pal)
        cap = imgs[idx] if idx < k else None
        cap = cap.get("caption", "") if isinstance(cap, dict) else ""
        if cap:
            c.text((x, y + ch - 58), cap, 24, MUTED, max_w=cw)
    if p.get("caption"):
        c.text((MARGIN, bottom + 8), p["caption"], 24, MUTED,
               max_w=c.w - 2 * MARGIN)
    dark_footer(c, p, i, n)


def render_timeline(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = p["items"]
    k = len(items)
    axis_y = top + 210
    c.card([MARGIN + 30, axis_y, c.w - MARGIN - 30, axis_y + 4], INK,
           alpha=100, radius=2)
    span = (c.w - 2 * MARGIN - 80) // k
    for idx, it in enumerate(items):
        cx = MARGIN + 40 + span * idx + span // 2
        bw = span - 28
        bx = cx - bw // 2
        ts = c.fit_line_size(it.get("t", ""), "title", 26, bw)
        c.text((bx, axis_y - 96), it.get("t", ""), ts, pal["gold"],
               kind="title", anchor="ma")
        c.circle(cx, axis_y + 2, 18, pal["gold"])
        c.circle(cx, axis_y + 2, 9, pal["top"])
        hs = c.fit_line_size(it.get("h", ""), "title", 32, bw)
        c.text((bx, axis_y + 44), it.get("h", ""), hs, INK, kind="title",
               anchor="ma")
        if it.get("d"):
            c.text((bx, axis_y + 108), it["d"], 22, BODY, anchor="ma",
                   max_w=bw, lh=1.35, fit=True, max_h=120)
    dark_footer(c, p, i, n)


def render_process(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    avail_bot = FOOTER_Y - 90
    steps = p["steps"]
    k = len(steps)
    gap = 76
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    ch = 390
    y = top + 30 + max(0, (avail_bot - top - 30 - ch) // 2)
    for idx, st in enumerate(steps):
        x = MARGIN + idx * (cw + gap)
        c.card([x, y, x + cw, y + ch], INK, alpha=12, radius=26,
               outline=INK, outline_alpha=50, width=2)
        c.card([x + 30, y + 34, x + 94, y + 98], pal["gold"], radius=32)
        c.center((x + 62, y + 66), f"{idx + 1}", 32, DARKTXT, kind="title")
        ts = c.fit_line_size(st.get("h", ""), "title", 34, cw - 60)
        c.text((x + 30, y + 126), st.get("h", ""), ts, INK, kind="title")
        if st.get("d"):
            c.text((x + 30, y + 196), st["d"], 26, BODY, max_w=cw - 60,
                   lh=1.35, fit=True, max_h=ch - 226)
        if idx < k - 1:
            cx = x + cw + gap // 2
            c.card([cx - 16, y + ch // 2 - 14, cx + 16, y + ch // 2 + 14],
                   pal["gold"], radius=6)
    dark_footer(c, p, i, n)


def render_quote(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    _hero_decor_preview(c, pal)
    c.text((MARGIN, 120), "\u201c", 200, pal["gold"], kind="title", alpha=90)
    c.text((MARGIN + 90, 330), p["quote"], 48, INK, lh=1.5,
           max_w=c.w - 2 * MARGIN - 180, fit=True, max_h=420)
    c.card([MARGIN + 90, 800, MARGIN + 210, 808], pal["gold"], radius=4)
    if p.get("author"):
        c.text((MARGIN + 90, 840), p["author"], 32, BODY, kind="title")
    if p.get("title"):
        c.text((MARGIN + 90, 900), p["title"], 26, MUTED)


def _a(pct):
    """原生端 alpha 是百分比（0-100），预览端是 0-255；统一按百分比书写。"""
    return max(0, min(255, int(round(pct * 2.55))))


def render_toc(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p.get("title", "目录"), p.get("lead"))
    items = p["items"]
    bottom = FOOTER_Y - 70
    avail = max(140, bottom - top)
    # Q160 分栏：页内 columns 显式指定优先；否则 ≤6 项单列、≥7 项自动两列
    ncol = p.get("columns")
    if ncol not in (1, 2):
        ncol = 2 if len(items) >= 7 else 1
    rows = (len(items) + ncol - 1) // ncol
    gap_x = 96 if ncol == 2 else 0
    col_w = (c.w - 2 * MARGIN - gap_x * (ncol - 1)) // ncol
    rh = avail / max(1, rows)
    # 字号随行高自适应：行越少字越大，行数多时收回
    num_sz = 64 if rh >= 150 else 54 if rh >= 118 else 46
    lab_sz = 42 if rh >= 150 else 36 if rh >= 118 else 32
    desc_sz = 28 if rh >= 150 else 25
    num_w = 130 if ncol == 1 else 112
    if ncol == 2:
        # 分栏竖线：两列之间的留白中线，把"分栏"这件事画实
        gx = MARGIN + col_w + gap_x // 2
        c.card([gx, top + 16, gx + 1, top + 16 + max(40, rows * rh - 32)],
               INK, alpha=_a(16), radius=1)
    for idx, it in enumerate(items):
        cc, r = divmod(idx, rows)
        x = MARGIN + cc * (col_w + gap_x)
        y = top + r * rh
        cy = y + rh / 2
        h = it.get("h", "") if isinstance(it, dict) else str(it)
        d = it.get("d", "") if isinstance(it, dict) else ""
        # 编号用 anchor="lm" 垂直居中，与标题块共用同一中轴
        c.text((x, cy), f"{idx + 1:02d}", num_sz, pal["gold"],
               kind="title", anchor="lm")
        lab_w = col_w - num_w
        block_h = lab_sz * 1.3 + ((desc_sz * 1.35 + 12) if d else 0)
        by = cy - block_h / 2
        ls = c.fit_line_size(h, "title", lab_sz, lab_w)
        c.text((x + num_w, by), h, ls, INK, kind="title")
        if d:
            # Q160：目录项说明用 BODY 而非 MUTED（图片母版下半部压在亮区上）
            dy = by + lab_sz * 1.3 + 12
            dh = max(30, min(rh - lab_sz * 1.3 - 30, y + rh - 12 - dy))
            c.text((x + num_w, dy), d, desc_sz, BODY,
                   max_w=lab_w, lh=1.35, fit=True, max_h=dh)
        # 分隔线贴行底，两列等宽等位
        c.card([x, y + rh - 6, x + col_w, y + rh - 5], INK, alpha=_a(20),
               radius=1)
    dark_footer(c, p, i, n)


def render_end(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    _hero_decor_preview(c, pal)
    c.card([c.w // 2 - 75, 468, c.w // 2 + 75, 478], pal["gold"], radius=5)
    ts = c.fit_line_size(p.get("title", "谢谢观看"), "title", 84,
                         c.w - 2 * MARGIN)
    c.text((c.w // 2, 540), p.get("title", "谢谢观看"), ts, INK,
           kind="title", anchor="ma")
    if p.get("subtitle"):
        ss = c.fit_line_size(p["subtitle"], "body", 36, c.w - 2 * MARGIN)
        c.text((c.w // 2, 680), p["subtitle"], ss,
               pal.get("t_sub") or BODY, anchor="ma")
    if p.get("contact"):
        c.text((c.w // 2, 800), p["contact"], 30, MUTED, anchor="ma",
               max_w=c.w - 2 * MARGIN, alpha=230)


# --------------------------- Q151 preview variants ---------------------------
def _preview_points(p):
    return p.get("items") or [{"h": p.get("title", "要点"),
                               "d": p.get("lead", "围绕业务场景展开具体动作。")}]


def dark_bullets_cards(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:4]
    rows, gap = (len(items) + 1) // 2, 28
    cw = (c.w - 2 * MARGIN - gap) // 2
    avail = FOOTER_Y - 70 - top
    ch = min(320, (avail - gap * (rows - 1)) // rows)
    y0 = top + 18 + max(0, (avail - rows * ch - gap * (rows - 1)) // 2)
    for idx, it in enumerate(items):
        r, col = divmod(idx, 2)
        x, y = MARGIN + col * (cw + gap), y0 + r * (ch + gap)
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=24, radius=18,
               outline=pal["gold"], outline_alpha=70)
        c.card([x, y, x + cw, y + 8], pal["gold"] if col == 0 else CYAN,
               radius=4)
        c.text((x + 28, y + 24), f"{idx + 1:02d}", 52, pal["gold"],
               kind="title")
        c.text((x + 28, y + 106), it.get("h", ""), 34, INK, kind="title",
               max_w=cw - 56, fit=True)
        c.text((x + 28, y + 174), it.get("d", ""), 25, CELLTXT,
               max_w=cw - 56, lh=1.35, fit=True, max_h=ch - 200)
    dark_footer(c, p, i, n)


def dark_bullets_image_text(c, p, i, n):
    points = _preview_points(p)
    adapted = dict(p)
    adapted["h"] = p.get("title", "")
    adapted["points"] = [{"h": it.get("h", ""), "d": it.get("d", "")}
                         for it in points]
    adapted["chips"] = [it.get("h", "") for it in points[:2]]
    render_image_text(c, adapted, i, n)


def dark_bullets_image_grid(c, p, i, n):
    points = _preview_points(p)
    adapted = dict(p)
    adapted["images"] = [{"caption": it.get("h", "")} for it in points[:4]]
    adapted.pop("image", None)
    render_image_grid(c, adapted, i, n)


def dark_stats_compare(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"]
    bottom = FOOTER_Y - 80
    row_h = min(150, (bottom - top - 30) // max(1, len(stats)))
    bar_x, bar_w = MARGIN + 300, c.w - 2 * MARGIN - 520
    for idx, stat in enumerate(stats):
        y = top + 30 + idx * row_h
        c.text((MARGIN, y + 8), stat["label"], 30, INK, kind="title",
               max_w=280, fit=True)
        c.card([bar_x, y + 16, bar_x + bar_w, y + 58], ONWHITE, alpha=32,
               radius=21)
        frac = max(0.18, 1.0 - idx * 0.22)
        c.card([bar_x, y + 16, bar_x + int(bar_w * frac), y + 58],
               pal["gold"] if idx % 2 == 0 else CYAN, alpha=88, radius=21)
        c.text((bar_x + bar_w + 24, y + 8), stat["num"], 34, pal["gold"],
               kind="title", max_w=180, fit=True)
        if stat.get("desc"):
            c.text((MARGIN, y + 70), stat["desc"], 23, CELLTXT,
                   max_w=c.w - 2 * MARGIN, lh=1.3, fit=True,
                   max_h=row_h - 80)
    dark_footer(c, p, i, n)


def dark_twocol_stack(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 60
    band_h = (bottom - top - 28) // 2
    for row, col in enumerate((p["left"], p["right"])):
        y = top + 14 + row * (band_h + 28)
        c.card([MARGIN, y, c.w - MARGIN, y + band_h], ONWHITE, alpha=24,
               radius=14, outline=pal["gold"], outline_alpha=60)
        c.card([MARGIN, y, MARGIN + 12, y + band_h],
               CYAN if row == 0 else pal["gold"])
        c.text((MARGIN + 36, y + 18), col["h"], 36, INK, kind="title",
               max_w=320, fit=True)
        items, slot = col["items"][:4], (c.w - 2 * MARGIN - 420) // max(1, len(col["items"][:4]))
        for j, item in enumerate(items):
            x = MARGIN + 400 + j * slot
            c.card([x, y + 24, x + slot - 18, y + band_h - 24],
                   ONWHITE, alpha=40, radius=12)
            c.text((x + 12, y + 36), str(item), 24, CELLTXT,
                   max_w=slot - 42, lh=1.3, fit=True,
                   max_h=band_h - 72)
        if row == 0:
            c.card([MARGIN + 20, y + band_h + 12, c.w - MARGIN - 20,
                    y + band_h + 15], pal["gold"], alpha=50)
    dark_footer(c, p, i, n)


def dark_image_text_overlay(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 60
    img_w = int((c.w - 2 * MARGIN - 40) * 0.58)
    _img_card(c, [MARGIN, top + 16, MARGIN + img_w, bottom],
              (getattr(c, "_page_images", None) or [None])[0], pal)
    px = MARGIN + img_w + 40
    c.card([px, top + 16, c.w - MARGIN, bottom], ONWHITE, alpha=26,
           radius=14, outline=pal["gold"], outline_alpha=80)
    y = top + 44
    if p.get("h"):
        c.text((px + 30, y), p["h"], 36, INK, kind="title",
               max_w=c.w - MARGIN - px - 60, fit=True)
        y += 76
    for pt in p.get("points", [])[:4]:
        h = pt.get("h", "") if isinstance(pt, dict) else str(pt)
        d = pt.get("d", "") if isinstance(pt, dict) else ""
        c.circle(px + 42, y + 18, 8, pal["gold"])
        c.text((px + 64, y), h, 27, INK, kind="title",
               max_w=c.w - MARGIN - px - 94, fit=True)
        if d:
            c.text((px + 64, y + 50), d, 23, CELLTXT,
                   max_w=c.w - MARGIN - px - 94, lh=1.35, fit=True, max_h=80)
        y += 138
    dark_footer(c, p, i, n)


def dark_image_grid_mosaic(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 100
    gap = 28
    big_w = int((c.w - 2 * MARGIN - gap) * 0.62)
    small_w = c.w - 2 * MARGIN - gap - big_w
    small_h = (bottom - top - gap) // 2
    imgs = getattr(c, "_page_images", None) or []
    _img_card(c, [MARGIN, top + 16, MARGIN + big_w, bottom],
              imgs[0] if imgs else None, pal)
    for j in range(2):
        y = top + 16 + j * (small_h + gap)
        _img_card(c, [MARGIN + big_w + gap, y,
                      MARGIN + big_w + gap + small_w, y + small_h],
                  imgs[j + 1] if len(imgs) > j + 1 else None, pal)
    dark_footer(c, p, i, n)


def dark_timeline_cards(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = p["items"]
    gap, k = 30, len(items)
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    card_h = min(430, FOOTER_Y - 90 - top - 40)
    y = top + 30 + max(0, (FOOTER_Y - 80 - top - 30 - card_h) // 2)
    for idx, it in enumerate(items):
        x = MARGIN + idx * (cw + gap)
        c.card([x, y, x + cw, y + card_h], ONWHITE, alpha=26, radius=16,
               outline=pal["gold"], outline_alpha=65)
        c.card([x, y, x + cw, y + 10], CYAN if idx % 2 == 0 else pal["gold"])
        c.card([x + 22, y + 30, x + cw - 22, y + 82], pal["gold"], alpha=20,
               radius=15)
        c.text((x + 32, y + 40), it.get("t", ""), 27, pal["gold"],
               kind="title", max_w=cw - 64, fit=True)
        c.text((x + 24, y + 106), it.get("h", ""), 30, INK, kind="title",
               max_w=cw - 48, fit=True)
        c.text((x + 24, y + 184), it.get("d", ""), 23, CELLTXT,
               max_w=cw - 48, lh=1.35, fit=True, max_h=card_h - 210)
    dark_footer(c, p, i, n)


def dark_process_rail(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    steps = p["steps"]
    bottom = FOOTER_Y - 70
    row_h = (bottom - top - 30) // max(1, len(steps))
    rail_x = MARGIN + 46
    c.card([rail_x, top + 30, rail_x + 4, top + 30 + row_h * len(steps) - 20],
           CYAN, alpha=60, radius=2)
    for idx, st in enumerate(steps):
        y = top + 30 + idx * row_h
        c.circle(rail_x + 2, y + 34, 26, pal["gold"])
        c.center((rail_x + 2, y + 34), str(idx + 1), 22, DARKTXT, kind="title")
        c.card([MARGIN + 110, y + 10, c.w - MARGIN, y + row_h - 16],
               ONWHITE, alpha=24, radius=14, outline=pal["gold"],
               outline_alpha=55)
        c.text((MARGIN + 144, y + 24), st.get("h", ""), 31, INK,
               kind="title", max_w=c.w - 2 * MARGIN - 180, fit=True)
        c.text((MARGIN + 144, y + 82), st.get("d", ""), 24, CELLTXT,
               max_w=c.w - 2 * MARGIN - 180, lh=1.35, fit=True,
               max_h=row_h - 100)
    dark_footer(c, p, i, n)


# --------------------------- Q153 preview variants ---------------------------
def _pv_icon_slot(c, x, y, size, idx, accent):
    """图标位方块 + 数字（预览端与 deck 的 icon 位近似同构）。"""
    c.card([x, y, x + size, y + size], accent, alpha=26, radius=14,
           outline=accent, outline_alpha=90)
    c.center((x + size // 2, y + size // 2), str(idx + 1), size // 3,
             accent, kind="title")


def dark_bullets_icon_grid(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:4]
    rows, gap = (len(items) + 1) // 2, 32
    cw = (c.w - 2 * MARGIN - gap) // 2
    avail = FOOTER_Y - 70 - top
    ch = min(300, (avail - gap * (rows - 1)) // rows)
    y0 = top + 18 + max(0, (avail - rows * ch - gap * (rows - 1)) // 2)
    for idx, it in enumerate(items):
        r, col = divmod(idx, 2)
        x, y = MARGIN + col * (cw + gap), y0 + r * (ch + gap)
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=24, radius=20,
               outline=CYAN, outline_alpha=55)
        _pv_icon_slot(c, x + 28, y + 26, 72, idx, pal["gold"])
        c.text((x + 118, y + 32), it.get("h", ""), 32, INK, kind="title",
               max_w=cw - 146, fit=True)
        c.text((x + 28, y + 118), it.get("d", ""), 25, CELLTXT,
               max_w=cw - 56, lh=1.35, fit=True, max_h=ch - 140)
    dark_footer(c, p, i, n)


def dark_bullets_pyramid(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:4]
    k = len(items)
    avail = FOOTER_Y - 60 - top
    band_h = min(150, (avail - 16 * (k - 1)) // k)
    total_w = c.w - 2 * MARGIN
    cx = c.w // 2
    for idx, it in enumerate(items):
        frac = 1.0 - idx * (0.68 / max(1, k))
        bw = int(total_w * frac)
        y = top + 12 + idx * (band_h + 16)
        accent = pal["gold"] if idx % 2 == 0 else CYAN
        c.card([cx - bw // 2, y, cx + bw // 2, y + band_h], accent, alpha=94,
               radius=20, outline=pal["gold"], outline_alpha=70 - idx * 12)
        c.text((cx - bw // 2 + 30, y + band_h // 2 - 32), it.get("h", ""),
               31, INK, kind="title", max_w=bw - 200, fit=True)
        d = it.get("d", "")
        if d:
            c.text((cx - bw // 2 + 30, y + band_h // 2 + 18), d, 23, CELLTXT,
                   max_w=bw - 200, lh=1.3, fit=True)
    dark_footer(c, p, i, n)


def dark_stats_hero_number(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"]
    hero, rest = stats[0], stats[1:]
    hero_h = FOOTER_Y - 80 - top
    hx = MARGIN
    hw = int((c.w - 2 * MARGIN) * 0.46)
    c.card([hx, top + 10, hx + hw, top + 10 + hero_h], pal["gold"], alpha=18,
           radius=30, outline=pal["gold"], outline_alpha=95)
    hs = c.fit_line_size(hero["num"], "title", 168, (hw - 60) * 0.92)
    c.text((hx + 30, top + hero_h // 2 - 150), hero["num"], hs, pal["gold"],
           kind="title")
    c.text((hx + 30, top + hero_h // 2 + 66), hero["label"], 40, INK,
           kind="title", max_w=hw - 60, fit=True)
    c.text((hx + 30, top + hero_h // 2 + 130), hero.get("desc", ""), 24,
           BODY, max_w=hw - 60, lh=1.3, fit=True, max_h=80)
    rx = hx + hw + 44
    rw = c.w - MARGIN - rx
    slot = (hero_h - 20) // max(1, len(rest))
    for idx, s in enumerate(rest):
        y = top + 22 + idx * slot
        c.card([rx, y + slot // 2 - 3, rx + 46, y + slot // 2 + 3], CYAN,
               alpha=90, radius=3)
        c.text((rx + 66, y + slot // 2 - 44), s["num"], 42, CYAN,
               kind="title", max_w=220, fit=True)
        c.text((rx + 300, y + slot // 2 - 40), s["label"], 30, INK,
               kind="title", max_w=rw - 320, fit=True)
        if s.get("desc") and slot > 120:
            c.text((rx + 66, y + slot // 2 + 12), s["desc"], 22, BODY,
                   max_w=rw - 96, lh=1.3, fit=True, max_h=slot - 70)
        if idx < len(rest) - 1:
            c.card([rx, y + slot - 4, rx + rw, y + slot - 3], INK, alpha=36)
    dark_footer(c, p, i, n)


def dark_stats_dashboard(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"][:4]
    gap = 30
    avail = FOOTER_Y - 70 - top - 12
    # 条数少时卡片别撑满整页：内容只占上部、下部空一大片
    cap = 320 if len(stats) <= 2 else (360 if len(stats) == 3 else None)
    cells = _cells_2col(len(stats), MARGIN, top + 12, c.w - 2 * MARGIN,
                        avail, gap, max_h=cap)
    for idx, s in enumerate(stats):
        x, y, cw, ch = cells[idx]
        accent = pal["gold"] if idx % 2 == 0 else CYAN
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=24, radius=18,
               outline=INK, outline_alpha=32)
        c.card([x, y, x + cw, y + 8], accent, radius=4)
        c.text((x + 28, y + 24), s["num"], 66, accent, kind="title",
               max_w=cw - 56, fit=True)
        c.text((x + 28, y + 118), s["label"], 29, INK, kind="title",
               max_w=cw - 56, fit=True)
        c.text((x + 28, y + 168), s.get("desc", ""), 22, CELLTXT,
               max_w=cw - 56, lh=1.3, fit=True, max_h=ch - 260)
        bars = 6
        slot = (cw - 56) // bars
        base = y + ch - 40
        for b in range(bars):
            bh = 10 + (b * 7 + idx * 5) % 26
            c.card([x + 28 + b * slot, base - bh, x + 28 + b * slot + slot - 8,
                    base], CYAN if b < bars - 1 else pal["gold"], alpha=80,
                   radius=5)
    dark_footer(c, p, i, n)


def dark_twocol_versus(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    cols = [p["left"], p["right"]]
    bottom = FOOTER_Y - 60
    gap = 140
    cw = (c.w - 2 * MARGIN - gap) // 2
    panel_h = bottom - top - 20
    for k2, col in enumerate(cols):
        x = MARGIN + k2 * (cw + gap)
        fill_c = CYAN if k2 == 0 else pal["gold"]
        c.card([x, top + 10, x + cw, top + 10 + panel_h], fill_c, alpha=16,
               radius=18, outline=fill_c, outline_alpha=90)
        c.card([x, top + 10, x + cw, top + 74], fill_c, alpha=88, radius=10)
        # anchor "ma" 的 x 是文字中线：必须传卡片中线，传左边界会让标题
        # 整体左移半个字宽、跑出卡头色带（原生端用 align=CENTER，本来就是对的）
        c.text((x + cw // 2, top + 24), col["h"], 34, DARKTXT, kind="title",
               max_w=cw, fit=True, anchor="ma")
        for j, it in enumerate(col["items"][:4]):
            yy = top + 108 + j * (panel_h - 110) // 4
            c.circle(x + 36, yy + 16, 7, fill_c)
            c.text((x + 60, yy), str(it), 26, INK,
                   max_w=cw - 90, lh=1.32, fit=True,
                   max_h=(panel_h - 110) // 4 - 14)
    vs_r = 52
    vs_cx = c.w // 2
    vs_cy = top + 10 + panel_h // 2
    c.circle(vs_cx, vs_cy, vs_r, pal["gold"])
    c.circle(vs_cx, vs_cy, vs_r - 8, pal["top"])
    # anchor "ma" 的 x 是文字中线（不是左边），传 vs_cx 才落在圆心上
    c.text((vs_cx, vs_cy - 17), "VS", 34, pal["gold"], kind="title",
           max_w=vs_r * 2, anchor="ma")
    dark_footer(c, p, i, n)


def dark_image_text_split_2_1(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 60
    gap = 36
    img_w = int((c.w - 2 * MARGIN - gap) * 0.64)
    txt_w = c.w - 2 * MARGIN - gap - img_w
    _img_card(c, [MARGIN, top + 12, MARGIN + img_w, bottom],
              (getattr(c, "_page_images", None) or [None])[0], pal)
    tx = MARGIN + img_w + gap
    c.text((tx, top + 20), p.get("h", p.get("title", "")), 36, INK,
           kind="title", max_w=txt_w, fit=True)
    c.card([tx, top + 96, tx + 84, top + 104], pal["gold"], radius=4)
    pts = p.get("points", [])
    slot = (bottom - top - 130) // max(1, len(pts))
    for j, pt in enumerate(pts):
        py = top + 124 + j * slot
        h = pt.get("h", "") if isinstance(pt, dict) else str(pt)
        d = pt.get("d", "") if isinstance(pt, dict) else ""
        c.text((tx, py), h, 26, INK, kind="title", max_w=txt_w, fit=True)
        if d:
            c.text((tx, py + 44), d, 22, BODY, max_w=txt_w, lh=1.32,
                   fit=True, max_h=slot - 52)
    dark_footer(c, p, i, n)


def dark_image_grid_film_strip(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    bottom = FOOTER_Y - 80
    strip_top = top + 12
    frame_h = (bottom - strip_top) - 48
    gap = 34
    k = 3
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    images = getattr(c, "_page_images", None) or []
    imgs = p.get("images") or []
    for idx in range(k):
        x = MARGIN + idx * (cw + gap)
        _img_card(c, [x, strip_top, x + cw, strip_top + frame_h],
                  images[idx] if idx < len(images) else None, pal)
        tape = pal["gold"] if idx % 2 == 0 else CYAN
        c.card([x + cw // 2 - 70, strip_top - 12, x + cw // 2 + 70,
                strip_top + 14], tape, alpha=72, radius=8)
        c.card([x + cw // 2 - 70, strip_top + frame_h - 14,
                x + cw // 2 + 70, strip_top + frame_h + 12], tape, alpha=72,
               radius=8)
        cap = imgs[idx] if idx < len(imgs) else None
        cap = cap.get("caption", "") if isinstance(cap, dict) else ""
        if cap:
            c.text((x, strip_top + frame_h + 22), cap, 24, MUTED, max_w=cw)
    dark_footer(c, p, i, n)


def dark_timeline_roadmap(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = p["items"][:4]
    labels = tuple(p.get("stage_labels")
                   or ("现在", "接下来", "稍后", "愿景"))
    gap = 30
    avail = FOOTER_Y - 70 - top - 12
    cap = 340 if len(items) <= 2 else (380 if len(items) == 3 else 520)
    cells = _cells_2col(len(items), MARGIN, top + 12, c.w - 2 * MARGIN,
                        avail, gap, max_h=cap)
    for idx, it in enumerate(items):
        x, y, cw, ch = cells[idx]
        accent = CYAN if idx % 2 == 0 else pal["gold"]
        label = labels[idx] if idx < len(labels) else "%02d" % (idx + 1)
        c.card([x, y, x + cw, y + ch], accent, alpha=14, radius=18,
               outline=accent, outline_alpha=85)
        c.card([x + 24, y + 22, x + cw - 24, y + 66], accent, alpha=88,
               radius=10)
        # anchor="ma" 的 x 是文字中线，必须传色带中线（传左边界会左移半个
        # 字宽、被色带边缘裁掉）
        c.text((x + cw // 2, y + 30), label, 26, DARKTXT, kind="title",
               max_w=cw - 48, anchor="ma")
        c.text((x + 24, y + 82), it.get("t", ""), 27, accent, kind="title",
               max_w=cw - 48, fit=True)
        c.text((x + 24, y + 130), it.get("h", ""), 30, INK, kind="title",
               max_w=cw - 48, fit=True)
        c.text((x + 24, y + 186), it.get("d", ""), 22, CELLTXT,
               max_w=cw - 48, lh=1.3, fit=True, max_h=ch - 208)
    dark_footer(c, p, i, n)


def dark_process_funnel(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    steps = p["steps"][:5]
    k = len(steps)
    bottom = FOOTER_Y - 70
    avail = bottom - top - 14
    band_h = max(96, min(200, (avail - 12 * (k - 1)) // max(1, k)))
    block_h = band_h * k + 12 * (k - 1)
    y_start = top + 14 + max(0, (avail - block_h) // 2)
    total_w = c.w - 2 * MARGIN - 200
    cx = MARGIN + total_w // 2 - 60
    note_x = MARGIN + total_w + 80
    for idx, st in enumerate(steps):
        frac = 1.0 - idx * (0.62 / max(1, k - 1))
        bw = max(280, int(total_w * frac))
        y = y_start + idx * (band_h + 12)
        fill_c = pal["gold"] if idx % 2 == 0 else CYAN
        c.card([cx - bw // 2, y, cx + bw // 2, y + band_h], fill_c, alpha=22,
               radius=20, outline=fill_c, outline_alpha=90)
        c.text((cx - bw // 2 + 26, y + band_h // 2 - 26), st.get("h", ""),
               28, INK, kind="title", max_w=bw - 120, fit=True)
        d = st.get("d", "")
        if d:
            c.text((cx - bw // 2 + 26, y + band_h // 2 + 16), d, 21, BODY,
                   max_w=bw - 120, lh=1.28, fit=True)
        rate = st.get("rate", st.get("pct"))
        if rate not in (None, ""):
            note = str(rate)
            if not note.endswith(("%", "％")):
                note += "%"
            c.text((cx + bw // 2 + 16, y + band_h // 2 - 20), note, 26,
                   fill_c, kind="title")
    dark_footer(c, p, i, n)


def dark_process_loop(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    steps = p["steps"][:5]
    k = len(steps)
    bottom = FOOTER_Y - 60
    avail_h = bottom - top - 20
    cx = c.w // 2
    cy = top + 20 + avail_h // 2
    r_out = min(240, avail_h // 2 - 30)
    for idx in range(k):
        ang = 2 * 3.14159 * idx / k - 3.14159 / 2
        nx = cx + int(round(_cos(ang) * r_out))
        ny = cy + int(round(_sin(ang) * r_out * 0.62))
        nang = 2 * 3.14159 * ((idx + 1) % k) / k - 3.14159 / 2
        mx2 = cx + int(round(_cos(nang) * r_out))
        my2 = cy + int(round(_sin(nang) * r_out * 0.62))
        c.card([min(nx, mx2), min(ny, my2) - 2,
                max(nx, mx2) + 2, max(ny, my2) + 2], CYAN, alpha=48, radius=2)
    hub_r = 96
    c.circle(cx, cy, hub_r, pal["gold"])
    c.circle(cx, cy, hub_r - 10, pal["top"])
    c.text((cx - hub_r, cy - 26), p.get("title", "循环"), 30, pal["gold"],
           kind="title", max_w=hub_r * 2, fit=True, anchor="ma")
    for idx, st in enumerate(steps):
        ang = 2 * 3.14159 * idx / k - 3.14159 / 2
        nx = cx + int(round(_cos(ang) * r_out))
        ny = cy + int(round(_sin(ang) * r_out * 0.62))
        card_w, card_h = 330, 118
        c.card([nx - card_w // 2, ny - card_h // 2, nx + card_w // 2,
                ny + card_h // 2], ONWHITE, alpha=26, radius=16,
               outline=pal["gold"], outline_alpha=70)
        c.circle(nx - card_w // 2 + 28, ny - card_h // 2 + 22, 20, pal["gold"])
        c.center((nx - card_w // 2 + 28, ny - card_h // 2 + 22), str(idx + 1),
                 18, DARKTXT, kind="title")
        c.text((nx - card_w // 2 + 56, ny - card_h // 2 + 8),
               st.get("h", ""), 25, INK, kind="title",
               max_w=card_w - 76, fit=True)
        c.text((nx - card_w // 2 + 24, ny + 4), st.get("d", ""), 19, CELLTXT,
               max_w=card_w - 48, lh=1.26, fit=True, max_h=card_h - 44)
    dark_footer(c, p, i, n)


def dark_quote_callout(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    _hero_decor_preview(c, pal)
    qx = MARGIN + 60
    qw = int((c.w - 2 * MARGIN) * 0.62)
    c.text((MARGIN, 170), "\u201c", 170, pal["gold"], kind="title", alpha=90)
    c.text((qx, 330), p["quote"], 42, INK, max_w=qw, lh=1.5, fit=True,
           max_h=430)
    c.card([qx, 800, qx + 110, 808], pal["gold"], radius=4)
    if p.get("author"):
        c.text((qx, 840), p["author"], 30, BODY, kind="title")
    note_x = MARGIN + qw + 140
    note_w = c.w - MARGIN - note_x
    c.card([note_x, 300, note_x + 10, 680], CYAN, alpha=85, radius=3)
    c.card([note_x + 40, 300, c.w - MARGIN, 680], ONWHITE, alpha=24,
           radius=14, outline=CYAN, outline_alpha=70)
    c.text((note_x + 70, 330), p.get("title", "要点"), 28, CYAN,
           kind="title", max_w=note_w - 100, fit=True)
    c.text((note_x + 70, 390), p.get("lead", ""), 24, CELLTXT,
           max_w=note_w - 100, lh=1.4, fit=True, max_h=260)


def dark_quote_banner(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    _hero_decor_preview(c, pal)
    band_top, band_h = 330, 420
    c.card([MARGIN, band_top, c.w - MARGIN, band_top + band_h], pal["gold"],
           alpha=16, radius=18, outline=pal["gold"], outline_alpha=90)
    # anchor='ma' 水平居中，x 必须是文本框中心点；传左边缘会让文字左移半个字宽被裁。
    c.text((c.w // 2, band_top + band_h // 2 - 40), p["quote"], 56, INK,
           kind="title", max_w=c.w - 2 * MARGIN - 160, lh=1.4, fit=True,
           anchor="ma")
    if p.get("author"):
        c.text((c.w // 2, band_top + band_h + 40),
               "—— " + p["author"], 30, pal["gold"], kind="title",
               max_w=c.w - 2 * MARGIN, anchor="ma")


def dark_quote_sidebar(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    c.vgrad(pal["top"], pal["bottom"])
    c.card([MARGIN, 170, MARGIN + 90, 870], pal["gold"], alpha=88, radius=6)
    c.card([MARGIN + 30, 250, MARGIN + 60, 790], DARKTXT, alpha=60, radius=4)
    qx = MARGIN + 180
    qw = c.w - MARGIN - qx
    c.text((qx, 200), p.get("title", ""), 30, CYAN, kind="title",
           max_w=qw, fit=True)
    c.text((qx, 290), p["quote"], 44, INK, max_w=qw, lh=1.5, fit=True,
           max_h=420)
    c.card([qx, 750, qx + 110, 758], pal["gold"], radius=4)
    if p.get("author"):
        c.text((qx, 792), p["author"], 30, BODY, kind="title")
    if p.get("lead"):
        c.text((qx, 862), p["lead"], 22, MUTED, max_w=qw)


def dark_table_zebra(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    head, rows = p["head"], p["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, c.w - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    nrow = len(rows) + 1
    rh = max(48, min(96, (area_bot - area_top) // nrow))
    col_w = [area_w // ncol] * ncol
    col_w[-1] += area_w - sum(col_w)
    x = area_x
    for ci in range(ncol):
        c.card([x, area_top, x + col_w[ci] - 6, area_top + rh + 4],
               CYAN if ci == 0 else ONWHITE, alpha=96, radius=4)
        c.text((x + 16, area_top + rh // 2 - 18), str(head[ci]), 26,
               DARKTXT if ci == 0 else INK, kind="title",
               max_w=col_w[ci] - 40, fit=True)
        x += col_w[ci]
    for r, row in enumerate(rows):
        y = area_top + rh + 10 + r * (rh + 6)
        c.card([area_x, y, area_x + area_w, y + rh],
               ONWHITE if r % 2 == 0 else CELLTXT, alpha=24, radius=10)
        x = area_x
        for ci in range(ncol):
            c.text((x + 16, y + rh // 2 - 16), str(row[ci]), 23,
                   INK if ci == 0 else CELLTXT, kind="title" if ci == 0
                   else "body", max_w=col_w[ci] - 40, fit=True)
            x += col_w[ci]
    if p.get("caption"):
        c.text((area_x, area_top + rh + 10 + len(rows) * (rh + 6) + 10),
               p["caption"], 23, MUTED, max_w=area_w)
    dark_footer(c, p, i, n)


def _matrix_positive(value):
    text_low = str(value).strip().lower()
    return any(token in text_low for token in
               ("是", "有", "✓", "√", "支持", "y", "yes", "true", "具备"))


def dark_table_matrix(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    head, rows = p["head"], p["rows"]
    ncol = len(head)
    area_x, area_w = MARGIN, c.w - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 90
    nrow = len(rows)
    name_w = int(area_w * 0.3)
    cell_w = (area_w - name_w) // max(1, ncol - 1)
    rh = min(120, (area_bot - area_top) // max(1, nrow + 1))
    c.text((area_x, area_top), str(head[0]), 25, CYAN, kind="title",
           max_w=name_w - 20, fit=True)
    for ci in range(1, ncol):
        x = area_x + name_w + (ci - 1) * cell_w
        c.text((x, area_top), str(head[ci]), 24, INK, kind="title",
               max_w=cell_w, fit=True, anchor="ma")
    c.card([area_x, area_top + rh, area_x + area_w, area_top + rh + 3],
           CYAN, alpha=80, radius=1)
    for r, row in enumerate(rows):
        y = area_top + rh + 12 + r * (rh + 10)
        c.card([area_x, y, area_x + area_w, y + rh], ONWHITE, alpha=20,
               radius=12)
        c.text((area_x + 20, y + rh // 2 - 16), str(row[0]), 24, INK,
               kind="title", max_w=name_w - 40, fit=True)
        for ci in range(1, ncol):
            cell_cx = area_x + name_w + (ci - 1) * cell_w + cell_w // 2
            cell_cy = y + rh // 2
            ok = _matrix_positive(row[ci])
            color = CYAN if ok else pal["gold"]
            c.circle(cell_cx, cell_cy, 22, color)
            c.center((cell_cx, cell_cy), "✓" if ok else "×", 20, DARKTXT,
                     kind="title")
    if p.get("caption"):
        c.text((area_x, area_top + rh + 12 + nrow * (rh + 10) + 6),
               p["caption"], 22, MUTED, max_w=area_w)
    dark_footer(c, p, i, n)


def dark_table_ledger(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    head, rows = p["head"], p["rows"]
    area_x, area_w = MARGIN, c.w - 2 * MARGIN
    area_top = top + 24
    area_bot = FOOTER_Y - 80
    c.text((area_x, area_top), "｜".join(str(h) for h in head), 24, CYAN,
           kind="title", max_w=area_w, fit=True)
    nrow = len(rows)
    rh = min(140, (area_bot - area_top - 50) // max(1, nrow))
    for r, row in enumerate(rows):
        y = area_top + 52 + r * (rh + 12)
        c.circle(area_x + 34, y + rh // 2, 26, pal["gold"])
        c.center((area_x + 34, y + rh // 2), str(r + 1), 22, DARKTXT,
                 kind="title")
        c.card([area_x + 74, y, c.w - MARGIN, y + rh], ONWHITE, alpha=22,
               radius=12, outline=pal["gold"], outline_alpha=48)
        cw = (area_w - 74 - 48) // max(1, len(row))
        x = area_x + 74 + 24
        for ci, cell in enumerate(row):
            c.text((x, y + rh // 2 - 30), str(cell), 23,
                   INK if ci == 0 else CELLTXT, kind="title" if ci == 0
                   else "body", max_w=cw - 20, lh=1.2, fit=True)
            x += cw
    if p.get("caption"):
        c.text((area_x, area_top + 52 + nrow * (rh + 12) + 2), p["caption"],
               22, MUTED, max_w=area_w)
    dark_footer(c, p, i, n)


# --------------------------- Q163 图标 / 多段内容版式预览 ---------------------------
def _A(pct):
    """原生端 alpha 用百分比，预览端 0-255。"""
    return int(round(max(0.0, min(100.0, float(pct))) * 2.55))


def _rgba(color, alpha=255):
    """颜色 + alpha → PIL 四元组（本模块自带，避免与 render 循环导入）。"""
    c = str(color or "000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        c = "000000"
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), int(alpha))


def _ctext(c, cx, y, s, size, color, max_w, kind="body", lh=1.35, fit=True,
           max_h=None):
    """居中文本：anchor='ma' 是垂直居中，故把 y 抬到行中心再画。"""
    c.text((cx, y + size * 0.55), s, size, color, kind=kind, anchor="ma",
           max_w=max_w, lh=lh, fit=fit, max_h=max_h)


def _hex_pts(x, y, w, h):
    inset = 0.22 * min(w, h)
    return [(x + inset, y), (x + w - inset, y), (x + w, y + h / 2.0),
            (x + w - inset, y + h), (x + inset, y + h), (x, y + h / 2.0)]


def _est_desc_h(text, size, w, cap):
    """粗估说明高度（与 native._est_desc_h 同一公式，保证双端等高）。"""
    s = str(text or "")
    if not s:
        return 0
    per = max(6.0, (w - 4) / max(1.0, size * 1.02))
    lines = int(math.ceil(len(s) / per))
    return int(min(cap, max(1, lines) * size * 1.42))


def _est_lines(text, size, w):
    """粗估一段文字在给定宽度下的行数（与 native._wrap_est 同一口径）。"""
    s = str(text or "")
    if not s:
        return 1
    per = max(6.0, (w - 4) / max(1.0, size * 1.02))
    return max(1, int(math.ceil(len(s) / per)))


def dark_bullets_icon_rows(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:7]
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
    for idx, it in enumerate(items):
        y = y0 + idx * rh
        cy = y + rh // 2
        icy = y + int(t_size * 0.72) + 10 if stacked else cy
        icon_badge_pil(c, item_icon(it, idx, p), MARGIN + r, icy, r, pal)
        tx = MARGIN + 2 * r + 34
        if stacked:
            c.text((tx, y + 8), it.get("h", ""), t_size, INK, kind="title",
                   max_w=c.w - MARGIN - tx, fit=True)
            c.text((tx, y + t_size + 26), it.get("d", ""), d_size, CELLTXT,
                   max_w=c.w - MARGIN - tx, lh=1.35, fit=True,
                   max_h=rh - t_size - 34)
        else:
            c.text((tx, cy), it.get("h", ""), t_size, INK, kind="title",
                   anchor="lm", max_w=420, fit=True, max_h=rh - 16)
            dx = MARGIN + 520
            dh = min(rh - 30, 96)
            c.card([dx - 36, cy - dh // 2, dx - 35, cy + dh // 2], INK,
                   alpha=_A(16))
            c.text((dx, cy), it.get("d", ""), d_size, CELLTXT, anchor="lm",
                   max_w=c.w - MARGIN - dx, lh=1.45, fit=True)
        if idx < k - 1:
            c.card([MARGIN, y + rh - 1, c.w - MARGIN, y + rh], INK, alpha=_A(10))
    dark_footer(c, p, i, n)


def dark_bullets_icon_cols(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:5]
    k = max(1, len(items))
    bottom = FOOTER_Y - 70
    gap = 40
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    r = max(26, min(46, cw // 5))
    est = max([_est_desc_h(it.get("d", ""), 21, cw - 12, 170)
               for it in items] or [0])
    block = 2 * r + 26 + 44 + 30 + est
    cy = top + 20 + max(0, (bottom - top - 20 - block) // 2) + r
    for idx, it in enumerate(items):
        x = MARGIN + idx * (cw + gap)
        cx = x + cw // 2
        c.card([cx - 22, cy - r - 30, cx + 22, cy - r - 26], pal["gold"],
               alpha=_A(85), radius=2)
        icon_badge_pil(c, item_icon(it, idx, p), cx, cy, r, pal, ring=True)
        _ctext(c, cx, cy + r + 26, it.get("h", ""), 29, INK, cw, kind="title",
               max_h=44)
        _ctext(c, cx, cy + r + 76, it.get("d", ""), 21, CELLTXT, cw - 12,
               lh=1.42, max_h=est + 10)
    dark_footer(c, p, i, n)


def dark_bullets_icon_tiles(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:7]
    k = max(1, len(items))
    cols = {2: 2, 3: 3, 4: 4, 5: 3, 6: 3, 7: 4}.get(k, 3)
    rows = (k + cols - 1) // cols
    gap = 24
    avail_w = c.w - 2 * MARGIN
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
    for idx, it in enumerate(items):
        r_, c_ = divmod(idx, cols)
        cnt = min(cols, k - r_ * cols)
        row_w = cnt * cw + (cnt - 1) * gap
        x = MARGIN + (avail_w - row_w) // 2 + c_ * (cw + gap)
        y = y0 + r_ * (ch + gap)
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=_A(94), radius=16,
               outline=pal["gold"], outline_alpha=_A(55))
        c.card([x, y, x + cw, y + 6], pal["gold"] if idx % 2 == 0 else CYAN,
               radius=3)
        block = 52 + 20 + 38 + 8 + est
        sy = y + max(18, (ch - block) // 2)
        icon_badge_pil(c, item_icon(it, idx, p), x + 34, sy + 26, 26, pal)
        c.text((x + 26, sy + 70), it.get("h", ""), 27, INK, kind="title",
               max_w=cw - 52, fit=True, max_h=38)
        c.text((x + 26, sy + 116), it.get("d", ""), 21, CELLTXT,
               max_w=cw - 52, lh=1.42, fit=True, max_h=est + 8)
    dark_footer(c, p, i, n)


def dark_bullets_tiles(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:7]
    k = max(1, len(items))
    cols = {2: 2, 3: 3, 4: 4, 5: 3, 6: 3, 7: 4}.get(k, 3)
    rows = (k + cols - 1) // cols
    gap = 44
    avail_w = c.w - 2 * MARGIN
    cw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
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
    for idx, it in enumerate(items):
        r_, c_ = divmod(idx, cols)
        cnt = min(cols, k - r_ * cols)
        row_w = cnt * cw + (cnt - 1) * gap
        x = MARGIN + (avail_w - row_w) // 2 + c_ * (cw + gap)
        y = y0 + r_ * (ch + gap)
        c.text((x, y), "%02d" % (idx + 1), n_size, pal["gold"], kind="title",
               alpha=_A(90) if big else _A(88), max_w=200, max_h=n_h)
        c.card([x, y + n_h, x + 46, y + n_h + 3], pal["gold"], alpha=_A(70),
               radius=2)
        c.text((x, y + n_h + 22), it.get("h", ""), t_size, INK, kind="title",
               max_w=cw, fit=True, max_h=t_h)
        c.text((x, y + n_h + 22 + t_h + 12), it.get("d", ""), d_size, CELLTXT,
               max_w=cw, lh=1.42, fit=True, max_h=est + 8)
        if c_ < cnt - 1:
            c.card([x + cw + gap // 2 - 1, y + 8, x + cw + gap // 2,
                    y + 8 + div_h], INK, alpha=_A(12))
    dark_footer(c, p, i, n)


def dark_bullets_ladder(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:5]
    k = max(1, len(items))
    gap = 26
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    baseline = FOOTER_Y - 78
    full = min(430, baseline - top - 30)
    tsz = max(26, min(34, int(cw * 0.062)))
    dsz = max(20, min(26, int(cw * 0.042)))
    for idx, it in enumerate(items):
        frac = 0.62 + 0.38 * (idx / max(1, k - 1))
        bh = int(full * frac)
        x = MARGIN + idx * (cw + gap)
        y = baseline - bh
        c.card([x, y, x + cw, y + bh], pal["gold"], alpha=_A(14), radius=12,
               outline=pal["gold"], outline_alpha=_A(45))
        c.card([x, y, x + cw, y + 6], pal["gold"], radius=3)
        c.text((x + 22, baseline - 244), "%02d" % (idx + 1), tsz + 12,
               pal["gold"], kind="title", alpha=_A(85), max_w=130, max_h=56)
        icon_badge_pil(c, item_icon(it, idx, p), x + cw - 40, baseline - 216,
                       23, pal)
        c.card([x + 22, baseline - 170, x + cw - 22, baseline - 169],
               pal["gold"], alpha=_A(26))
        c.text((x + 22, baseline - 152), it.get("h", ""), tsz, INK,
               kind="title", max_w=cw - 44, fit=True, max_h=64, lh=1.2)
        c.text((x + 22, baseline - 80), it.get("d", ""), dsz, CELLTXT,
               max_w=cw - 44, lh=1.35, fit=True, max_h=64)
    dark_footer(c, p, i, n)


def dark_bullets_hex6(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = _preview_points(p)[:6]
    items = items + [{}] * (6 - len(items))
    cols, gap = 3, 26
    avail_w = c.w - 2 * MARGIN
    hw = (avail_w - gap * (cols - 1)) // cols
    bottom = FOOTER_Y - 60
    hh = min(310, (bottom - top - 16 - gap) // 2)
    y0 = top + 16 + max(0, (bottom - top - 16 - 2 * hh - gap) // 2)
    for idx, it in enumerate(items):
        r_, c_ = divmod(idx, cols)
        x = MARGIN + c_ * (hw + gap)
        y = y0 + r_ * (hh + gap)
        c.d.polygon(_hex_pts(x, y, hw, hh), fill=_rgba(ONWHITE, _A(92)),
                    outline=_rgba(pal["gold"], _A(50)))
        icon_badge_pil(c, item_icon(it, idx, p), x + hw // 2, y + hh // 2 - 52,
                       26, pal)
        _ctext(c, x + hw // 2, y + hh // 2 + 2, it.get("h", ""), 26, INK,
               hw - 160, kind="title", max_h=40)
        _ctext(c, x + hw // 2, y + hh // 2 + 48, it.get("d", ""), 20, CELLTXT,
               hw - 172, lh=1.35, max_h=hh // 2 - 62)
    dark_footer(c, p, i, n)


def dark_stats_icon_cards(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"][:4]
    k = max(1, len(stats))
    gap = 32
    cw = (c.w - 2 * MARGIN - gap * (k - 1)) // k
    bottom = FOOTER_Y - 60
    est = max([_est_desc_h(s.get("desc", ""), 21, cw - 60, 170)
               for s in stats] or [0])
    ch = max(360, min(520, 258 + est + 34))
    room = bottom - top - 20
    if ch > room:
        ch = max(240, room)
    y = top + 20 + int(max(0, (bottom - top - 20 - ch)) * 0.42)
    for idx, s in enumerate(stats):
        x = MARGIN + idx * (cw + gap)
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=_A(94), radius=16,
               outline=pal["gold"], outline_alpha=_A(60))
        c.card([x, y, x + cw, y + 8], pal["gold"] if idx % 2 == 0 else CYAN,
               radius=4)
        icon_badge_pil(c, item_icon(s, idx, p), x + 40, y + 54, 27, pal)
        c.text((x + 30, y + 104), str(s.get("num", "")), 62, pal["gold"],
               kind="title", max_w=cw - 60, fit=True, max_h=96)
        c.text((x + 30, y + 206), s.get("label", ""), 27, INK, kind="title",
               max_w=cw - 60, fit=True, max_h=44)
        c.text((x + 30, y + 254), s.get("desc", ""), 21, CELLTXT,
               max_w=cw - 60, lh=1.4, fit=True, max_h=est + 8)
    dark_footer(c, p, i, n)


def dark_stats_strip(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    stats = p["stats"][:6]
    k = max(1, len(stats))
    bottom = FOOTER_Y - 70
    cw = (c.w - 2 * MARGIN) // k
    est = max([_est_desc_h(s.get("desc", ""), 20, cw - 56, 120)
               for s in stats] or [0])
    band_h = min(330, 190 + est + 40)
    room = bottom - top - 20
    if band_h > room:
        band_h = max(200, room)
    y = top + 20 + max(0, (bottom - top - 20 - band_h) // 2)
    c.card([MARGIN, y, c.w - MARGIN, y + band_h], ONWHITE, alpha=_A(90),
           radius=12, outline=pal["gold"], outline_alpha=_A(45))
    for idx, s in enumerate(stats):
        x = MARGIN + idx * cw
        if idx:
            c.card([x, y + 26, x + 1, y + band_h - 26], INK, alpha=_A(18))
        c.text((x + 28, y + 34), str(s.get("num", "")), 54, pal["gold"],
               kind="title", max_w=cw - 56, fit=True, max_h=92)
        c.text((x + 28, y + 134), s.get("label", ""), 25, INK, kind="title",
               max_w=cw - 56, fit=True, max_h=38)
        c.text((x + 28, y + 178), s.get("desc", ""), 20, CELLTXT,
               max_w=cw - 56, lh=1.38, fit=True, max_h=est + 8)
    dark_footer(c, p, i, n)


def dark_process_chevron(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    steps = p["steps"][:6]
    k = max(1, len(steps))
    avail_w = c.w - 2 * MARGIN
    # 链高按段数取比例：3 段每块极宽，扁带会显得拉伸；6 段则要压扁
    ratio = {3: 0.40, 4: 0.33}.get(k, 0.26)
    h = min(300, max(150, int((FOOTER_Y - 70 - top) * ratio)))
    overlap = int(h * 0.32)
    cw = (avail_w + overlap * (k - 1)) // k
    desc_w = cw - overlap - 40
    t_size = 25 if k <= 4 else 22
    est = max([_est_desc_h(st.get("d", ""), 20, desc_w, 150)
               for st in steps] or [0])
    block = h + 18 + est
    y = top + 22 + int(max(0, (FOOTER_Y - 70 - top - 22 - block)) * 0.42)
    notch = overlap
    for idx, st in enumerate(steps):
        x = MARGIN + idx * (cw - overlap)
        if idx == 0:
            pts = [(x, y), (x + cw - notch, y), (x + cw, y + h / 2.0),
                   (x + cw - notch, y + h), (x, y + h)]
        else:
            pts = [(x, y), (x + cw - notch, y), (x + cw, y + h / 2.0),
                   (x + cw - notch, y + h), (x, y + h), (x + notch, y + h / 2.0)]
        c.d.polygon(pts, fill=_rgba(pal["gold"], _A(16 + idx * 9)),
                    outline=_rgba(pal["gold"], _A(55)))
        tx = x + (46 if idx == 0 else 58)
        nl = min(2, _est_lines(st.get("h", ""), t_size, cw - 104))
        ny = y + max(14, (h - (32 + int(nl * t_size * 1.2))) // 2)
        c.text((tx, ny), "%02d" % (idx + 1), 19, INK, kind="title",
               alpha=_A(80))
        c.text((tx, ny + 32), st.get("h", ""), t_size, INK,
               kind="title", max_w=cw - 104, fit=True, max_h=72)
        if st.get("d"):
            c.text((x + 34, y + h + 18), st.get("d", ""), 20, CELLTXT,
                   max_w=desc_w, lh=1.42, fit=True, max_h=est + 8)
    dark_footer(c, p, i, n)


def dark_process_grid(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    steps = p["steps"][:6]
    k = max(1, len(steps))
    cols = 3
    rows = (k + cols - 1) // cols
    gap = 44
    avail_w = c.w - 2 * MARGIN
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
        c.card([x, y, x + cw, y + ch], ONWHITE, alpha=_A(94), radius=14,
               outline=pal["gold"], outline_alpha=_A(55))
        c.card([x, y, x + 6, y + ch], pal["gold"] if idx % 2 == 0 else CYAN,
               radius=2)
        c.circle(x + 54, y + 52, 26, pal["gold"], alpha=_A(22))
        c.text((x + 28, y + 34), "%02d" % (idx + 1), 24, pal["gold"],
               kind="title")
        c.text((x + 96, y + 34), st.get("h", ""), 26, INK, kind="title",
               max_w=cw - 128, fit=True, max_h=44)
        c.text((x + 30, y + 96), st.get("d", ""), 21, CELLTXT, max_w=cw - 60,
               lh=1.42, fit=True, max_h=est + 8)
        if c_ < cols - 1 and idx + 1 < k:
            cy = y + ch // 2
            ax = x + cw + 8
            c.card([ax, cy - 1, ax + gap - 30, cy + 1], pal["gold"],
                   alpha=_A(45))
            c.d.polygon([(ax + gap - 32, cy - 8), (ax + gap - 17, cy),
                         (ax + gap - 32, cy + 8)],
                        fill=_rgba(pal["gold"], _A(60)))
    dark_footer(c, p, i, n)


def dark_timeline_dense(c, p, i, n):
    pal = _pal(c)
    INK, BODY, MUTED, DARKTXT, CYAN, ONWHITE, CELLTXT = _bind(pal)
    page_bg(c)
    top = dark_header(c, p["title"], p.get("lead"))
    items = p["items"][:7]
    k = max(1, len(items))
    avail_w = c.w - 2 * MARGIN
    step = avail_w // k
    bottom = FOOTER_Y - 70
    est = max([_est_desc_h(it.get("d"), 19, step - 24, 3) for it in items] or [54])
    block_h = 54 + 100 + est + 10
    axis_y = top + int((bottom - top - block_h) * 0.42) + 54
    c.card([MARGIN + 8, axis_y, c.w - MARGIN - 8, axis_y + 2], pal["gold"],
           alpha=_A(50))
    rail_bot = axis_y + 100 + est + 8
    for idx, it in enumerate(items):
        cx = MARGIN + step // 2 + idx * step
        c.card([cx - 1, axis_y + 14, cx + 1, rail_bot], INK, alpha=_A(12))
        if it.get("t"):
            _ctext(c, cx, axis_y - 54, it.get("t", ""), 22, pal["gold"],
                   step - 20, kind="title", max_h=34)
        c.circle(cx, axis_y + 1, 9, pal["gold"])
        c.circle(cx, axis_y + 1, 4, INK)
        _ctext(c, cx, axis_y + 30, it.get("h", ""), 24, INK, step - 24,
               kind="title", lh=1.25, max_h=66)
        _ctext(c, cx, axis_y + 100, it.get("d", ""), 19, CELLTXT, step - 24,
               lh=1.42, max_h=bottom - (axis_y + 100))
    dark_footer(c, p, i, n)


DARK_RENDERERS = {
    "cover": render_cover,
    "toc": render_toc,
    "section": render_section,
    "bullets": render_bullets,
    "stats": render_stats,
    "table": render_table,
    "twocol": render_twocol,
    "image": render_image,
    "image_text": render_image_text,
    "image_grid": render_image_grid,
    "timeline": render_timeline,
    "process": render_process,
    "quote": render_quote,
    "end": render_end,
    # Q151: 与 native.VARIANT_RENDERERS 同名的预览变体，QA 预览逐版式对齐。
    "bullets:stack": render_bullets,
    "bullets:cards": dark_bullets_cards,
    "bullets:image_text": dark_bullets_image_text,
    "bullets:image_grid": dark_bullets_image_grid,
    "bullets:icon_grid": dark_bullets_icon_grid,
    "bullets:pyramid": dark_bullets_pyramid,
    "stats:cards": render_stats,
    "stats:compare": dark_stats_compare,
    "stats:hero_number": dark_stats_hero_number,
    "stats:dashboard": dark_stats_dashboard,
    "twocol:cards": render_twocol,
    "twocol:stack": dark_twocol_stack,
    "twocol:versus": dark_twocol_versus,
    "image_text:side": render_image_text,
    "image_text:overlay": dark_image_text_overlay,
    "image_text:split_2_1": dark_image_text_split_2_1,
    "image_grid:grid": render_image_grid,
    "image_grid:mosaic": dark_image_grid_mosaic,
    "image_grid:film_strip": dark_image_grid_film_strip,
    "timeline:axis": render_timeline,
    "timeline:cards": dark_timeline_cards,
    "timeline:roadmap": dark_timeline_roadmap,
    "process:cards": render_process,
    "process:rail": dark_process_rail,
    "process:funnel": dark_process_funnel,
    "process:loop": dark_process_loop,
    "quote:callout": render_quote,
    "quote:banner": dark_quote_banner,
    "quote:sidebar": dark_quote_sidebar,
    "table:zebra": render_table,
    "table:matrix": dark_table_matrix,
    "table:ledger": dark_table_ledger,
    # Q163：图标 + 多段内容版式，与 native.NATIVE_RENDERERS 同名对齐。
    "bullets:icon_rows": dark_bullets_icon_rows,
    "bullets:icon_cols": dark_bullets_icon_cols,
    "bullets:icon_tiles": dark_bullets_icon_tiles,
    "bullets:tiles": dark_bullets_tiles,
    "bullets:ladder": dark_bullets_ladder,
    "bullets:hex6": dark_bullets_hex6,
    "stats:icon_cards": dark_stats_icon_cards,
    "stats:strip": dark_stats_strip,
    "process:chevron": dark_process_chevron,
    "process:grid": dark_process_grid,
    "timeline:dense": dark_timeline_dense,
}
