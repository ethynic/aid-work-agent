"""Q152 配色解析：模型只给 3 个真实色，其余全部派生。

模型契约：``{"bg": "#..", "accent": "#..", "ink": "#.."}``（``accent2`` 可选）。
本模块只认这三个基础色，其它键（bg_top/bg_bottom/accent2/body/muted/
darktxt/card/card_alt/table_ink）一律由这三个色派生，派生感知明暗：
深底给浅字、浅底给深字，卡片面板跟随底色明暗而不是恒为白色。

可读性兜底：用 WCAG 相对亮度公式算 ink 与 bg 的对比度，< 4.5 时在保持色相
的前提下逐步加深/提亮 ink（必要时再小幅推动 bg），并把最终对比度写进
``"_contrast"`` 供测试断言。兜底只做"沿黑/白方向混色"，不会引入新色相，
也不会把输入的 bg 变成纯黑/纯白。
"""
import colorsys

WHITE = "FFFFFF"
BLACK = "000000"

# 模型什么都没给、调用方也没有 fallback 时的兜底三色（深底浅字）。
DEFAULT_BASE = {"bg": "0A1E33", "accent": "FFB545", "ink": WHITE}

MIN_CONTRAST = 4.5

_HEX_DIGITS = set("0123456789ABCDEFabcdef")


def normalize_hex(value):
    """``#RGB`` / ``#RRGGBB`` / 不带 ``#`` 均可；非法值返回 None（调用方走 fallback）。"""
    if not isinstance(value, str):
        return None
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or not all(ch in _HEX_DIGITS for ch in text):
        return None
    return text.upper()


def _clamp(value):
    return max(0, min(255, int(round(value))))


def to_rgb(hex_or_rgb):
    """hex 字符串 -> (r, g, b)；也接受已经是三元组的输入。"""
    if isinstance(hex_or_rgb, (tuple, list)) and len(hex_or_rgb) >= 3:
        return tuple(_clamp(c) for c in hex_or_rgb[:3])
    text = normalize_hex(hex_or_rgb) or BLACK
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def from_rgb(rgb):
    return "".join("%02X" % _clamp(c) for c in rgb)


def mix(a, b, t):
    """在 RGB 空间混色（t=0 取 a，t=1 取 b）。"""
    ca, cb = to_rgb(a), to_rgb(b)
    t = max(0.0, min(1.0, float(t)))
    return from_rgb(tuple(ca[i] + (cb[i] - ca[i]) * t for i in range(3)))


def relative_luminance(color):
    """WCAG 2.x 相对亮度。"""
    rgb = to_rgb(color)
    channels = []
    for c in rgb:
        v = c / 255.0
        channels.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(a, b):
    """两个色的 WCAG 对比度（1.0 ~ 21.0）。"""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def is_dark(color, threshold=0.42):
    return relative_luminance(color) < threshold


def _hue_shift(color, degrees, sat_boost=0.0, light_shift=0.0):
    """保持明度基调的色相偏移（accent2 派生用，不引入新色族）。"""
    r, g, b = (c / 255.0 for c in to_rgb(color))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    h = (h + degrees / 360.0) % 1.0
    s = max(0.0, min(1.0, s + sat_boost))
    v = max(0.0, min(1.0, v + light_shift))
    return from_rgb(tuple(c * 255.0 for c in colorsys.hsv_to_rgb(h, s, v)))


def _fallback_base(fallback):
    """把调用方给的 fallback 规范成 bg/accent/ink（+ 可选 accent2/bg_top/bg_bottom）。"""
    fallback = fallback if isinstance(fallback, dict) else {}
    base = {}
    for key in ("bg", "accent", "ink", "accent2"):
        value = normalize_hex(fallback.get(key))
        if value:
            base[key] = value
    # 兼容旧主题 palette（top/bottom/gold）与模板 VI（brand/dark）
    for src, dst in (("top", "bg_top"), ("bottom", "bg_bottom"),
                     ("gold", "accent"), ("brand", "accent"), ("dark", "bg")):
        if dst in base:
            continue
        value = normalize_hex(fallback.get(src))
        if value:
            base[dst] = value
    return base


def _pick(colors, fallback_base, key):
    value = normalize_hex((colors or {}).get(key))
    return value or fallback_base.get(key)


def _ensure_contrast(ink, bg):
    """把 ink 推向黑/白直到与 bg 的对比度 >= 4.5，保持输入色相不改。"""
    ink, bg = normalize_hex(ink), normalize_hex(bg)
    ratio = contrast_ratio(ink, bg)
    if ratio >= MIN_CONTRAST:
        return ink, bg, ratio
    toward = WHITE if is_dark(bg) else BLACK
    # 浅底→字往黑走；深底→字往白走（保持色相，只降/提明度）
    for step in range(1, 25):
        candidate = mix(ink, toward, step / 24.0)
        ratio = contrast_ratio(candidate, bg)
        if ratio >= MIN_CONTRAST:
            return candidate, bg, ratio
    candidate = toward
    ratio = contrast_ratio(candidate, bg)
    if ratio >= MIN_CONTRAST:
        return candidate, bg, ratio
    # 极端中间灰：小幅推动 bg（最多 45%，不会变成纯黑/纯白）远离文字方向
    away = WHITE if toward == BLACK else BLACK
    best_ink, best_bg, best_ratio = candidate, bg, ratio
    for step in range(1, 10):
        bg2 = mix(bg, away, step * 0.05)
        ratio2 = contrast_ratio(toward, bg2)
        if ratio2 >= MIN_CONTRAST:
            return toward, bg2, ratio2
        if ratio2 > best_ratio:
            best_ink, best_bg, best_ratio = toward, bg2, ratio2
    return best_ink, best_bg, best_ratio


def _text_on(panel):
    """在给定面板色上放文字：返回带面板色相的深/浅文字色（非纯黑纯白）。"""
    if is_dark(panel):
        return mix(WHITE, panel, 0.08)
    return mix(BLACK, panel, 0.10)


# ------------------------------------------------------- Q161 四类语义色
# 主标题 / 子标题 / 分割线 / 正文：外部 agent 不指定时，由**主色（accent）**
# 与底色（bg）推出一套互相成体系的默认搭配，而不是各取一个随机灰：
#   主标题 = 墨色提纯（最深/最亮的那一层，负责"先被读到"）
#   子标题 = 主色向墨色收（深底得主色的浅调、浅底得主色的深调，与主色同族）
#   分割线 = 主色本体（对比不足时向墨色推，保证线真的看得见）
#   正文   = 墨色向底色收一档（比标题轻、比子标题中性，长文不刺眼）
# 显式给值（colors.title/subtitle/rule/rule2/text）时完全尊重，不做二次修正。
TYPE_KEYS = ("title", "subtitle", "rule", "rule2", "text")

# 各类色的最低对比度（相对底色）。标题要求最高，分割线只需"看得见"。
TYPE_MIN_CONTRAST = {"title": 7.0, "subtitle": 3.6, "rule": 2.2,
                     "rule2": 2.0, "text": 4.5}


def _push_to_contrast(color, toward, bg, target):
    """保持色相把 color 推向 toward，直到与 bg 的对比度达到 target。"""
    color = normalize_hex(color) or BLACK
    if contrast_ratio(color, bg) >= target:
        return color
    for step in range(1, 25):
        candidate = mix(color, toward, step / 24.0)
        if contrast_ratio(candidate, bg) >= target:
            return candidate
    return normalize_hex(toward)


def resolve_type_colors(pal, overrides=None, explicit_accent2=False):
    """由主色推导四类语义色；``overrides`` 里给了的键原样透传。

    入参 ``pal`` 只需含 bg / ink / accent（accent2、body 可选），
    返回 ``{"title","subtitle","rule","rule2","text"}``，全部为 ``RRGGBB``。

    ``rule2`` 默认取**主色的浅调**（同色系收尾），只有调用方显式给了
    accent2 时才改用那个第二主色——否则色相偏移会冒出"橄榄绿配琥珀"这类
    不协调的组合。
    """
    pal = pal if isinstance(pal, dict) else {}
    overrides = overrides if isinstance(overrides, dict) else {}

    bg = (normalize_hex(pal.get("bg")) or normalize_hex(pal.get("bg_top"))
          or normalize_hex(pal.get("top")) or DEFAULT_BASE["bg"])
    ink = normalize_hex(pal.get("ink")) or WHITE
    accent = (normalize_hex(pal.get("accent")) or normalize_hex(pal.get("gold"))
              or DEFAULT_BASE["accent"])
    accent2 = normalize_hex(pal.get("accent2")) or normalize_hex(pal.get("cyan"))
    body = normalize_hex(pal.get("body")) or mix(ink, bg, 0.18)
    dark_bg = is_dark(bg)
    toward = WHITE if dark_bg else BLACK

    # 分割线副色：显式给了 accent2 才用第二主色，否则用主色的浅调（同族）
    if explicit_accent2 and accent2:
        rule2_base = accent2
    else:
        rule2_base = mix(accent, WHITE, 0.42 if dark_bg else 0.30)

    defaults = {
        # 主标题：墨色再往纯白/纯黑推一档，与正文拉开一个层级
        "title": _push_to_contrast(ink, toward, bg, TYPE_MIN_CONTRAST["title"]),
        # 子标题：主色向墨色收——深底 42%（主色浅调）、浅底 55%（主色深调）；
        # 收得太狠会褪成近白/近黑，就看不出"跟主色是一家人"了。
        # 对比不够时朝"远离底色"的方向推（深底更白、浅底更深），不能朝墨色推
        "subtitle": _push_to_contrast(
            mix(accent, ink, 0.42 if dark_bg else 0.55), toward, bg,
            TYPE_MIN_CONTRAST["subtitle"]),
        # 分割线：主色本体，太贴底色时才朝远离底色的方向推
        "rule": _push_to_contrast(accent, toward, bg, TYPE_MIN_CONTRAST["rule"]),
        "rule2": _push_to_contrast(rule2_base, toward, bg,
                                   TYPE_MIN_CONTRAST["rule2"]),
        # 正文：墨色向底色收一档
        "text": _push_to_contrast(body, toward, bg, TYPE_MIN_CONTRAST["text"]),
    }
    return {key: (normalize_hex(overrides.get(key)) or defaults[key])
            for key in TYPE_KEYS}


def resolve_palette(colors=None, fallback=None):
    """把模型的 3 色 + 兜底三色解析成完整配色 dict（全部为 ``RRGGBB``）。

    返回键：bg/bg_top/bg_bottom/accent/accent2/ink/body/muted/darktxt/
    card/card_alt/table_ink 以及 ``_contrast``（ink 与 bg 的最终对比度）。
    """
    colors = colors if isinstance(colors, dict) else {}
    base = _fallback_base(fallback)
    bg = _pick(colors, base, "bg") or DEFAULT_BASE["bg"]
    accent = _pick(colors, base, "accent") or DEFAULT_BASE["accent"]
    ink = _pick(colors, base, "ink") or DEFAULT_BASE["ink"]

    ink, bg, ratio = _ensure_contrast(ink, bg)
    dark_bg = is_dark(bg)

    # 背景两端：stop0 就是模型给的 bg（保证它的 hex 真的写进背景填充），
    # stop1 由 bg 感知明暗地压暗，形成纵向渐变的面。
    bg_top = bg
    if base.get("bg_top") and base.get("bg_bottom") and not normalize_hex(colors.get("bg")):
        bg_top, bg_bottom = base["bg_top"], base["bg_bottom"]
    else:
        bg_bottom = mix(bg, BLACK, 0.20 if dark_bg else 0.10)

    accent2 = _pick(colors, base, "accent2")
    if not accent2:
        accent2 = _hue_shift(accent, 42 if dark_bg else -34,
                             sat_boost=0.04, light_shift=-0.06 if dark_bg else 0.10)

    # 正文/次要文字：从 ink 向 bg 收，明暗由 bg 决定（深底浅字、浅底深字）
    body = mix(ink, bg, 0.18)
    muted = mix(ink, bg, 0.44)

    # 强调色上的文字（表头/序号圆/标签块）
    darktxt = _text_on(accent)

    # 卡片面板：深底给略亮的暗面板，浅底给略亮的浅面板；文字色保证可读
    if dark_bg:
        card = mix(bg, WHITE, 0.13)
        card_alt = mix(bg, WHITE, 0.07)
    else:
        card = mix(bg, WHITE, 0.62)
        card_alt = mix(bg, WHITE, 0.38)
    table_ink = _text_on(card)

    return {
        "bg": bg, "bg_top": bg_top, "bg_bottom": bg_bottom,
        "accent": accent, "accent2": accent2, "ink": ink,
        "body": body, "muted": muted, "darktxt": darktxt,
        "card": card, "card_alt": card_alt, "table_ink": table_ink,
        "_contrast": round(contrast_ratio(ink, bg), 2),
    }
