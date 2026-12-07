"""Q154 扩展母版库：20 种几何母题 × 4 个变体 = 80 个新母版。

设计语言与 Q153 一致：大色块、柔和球面、强留白、零细线。
本模块不依赖 masters.py，只输出可直接并入 MASTERS 注册的 EXTENDED_SPECS，
以及标签体系 TAGS / 场景映射 SCENARIO_TAGS。

颜色正交：只使用 pal 字典的颜色键（accent / accent2 / ink / card），
不写任何颜色字面量，也不根据颜色明暗做分支。
"""
from typing import Any, Callable, Dict, List, Sequence, Tuple

W, H = 1920, 1080
ANCHORS: Tuple[str, ...] = ("nw", "ne", "sw", "se")


# ------------------------------------------------------------------ helpers
def _c(pal: Dict[str, Any], key: str) -> str:
    v = pal.get(key)
    return v if v else pal.get("accent")


def _flip_pt(x: float, y: float, anchor: str) -> Tuple[float, float]:
    if "e" in anchor:
        x = W - x
    if "s" in anchor:
        y = H - y
    return x, y


def _flip_box(x: float, y: float, w: float, h: float,
              anchor: str) -> Tuple[float, float, float, float]:
    if "e" in anchor:
        x = W - x - w
    if "s" in anchor:
        y = H - y - h
    return x, y, w, h


def _panel(b, x, y, w, h, pal, key="accent", alpha=14, radius=0.2):
    x, y, w, h = _flip_box(x, y, w, h, b._anchor)
    b.rect(x, y, w, h, _c(pal, key), alpha, radius=radius)


def _oval(b, cx, cy, r, pal, key="accent", alpha=12):
    cx, cy = _flip_pt(cx, cy, b._anchor)
    b.oval(cx, cy, r, _c(pal, key), alpha)


def _glow(b, cx, cy, r, pal, key="accent", alpha=12, rings=4):
    for i in range(rings):
        rr = r - i * r * 0.2
        if rr > 8:
            _oval(b, cx, cy, rr, pal, key, max(4, alpha - i * 2))


def _poly(b, pts: Sequence[Tuple[float, float]], pal, key="accent", alpha=12):
    b.poly([_flip_pt(x, y, b._anchor) for x, y in pts], _c(pal, key), alpha)


class _MotifBackend:
    """把每个母版的变体锚点注入绘制几何，避免为每个方向写一套坐标。"""

    def __init__(self, backend, anchor: str):
        self._raw = backend
        self._anchor = anchor

    def rect(self, *a, **k): return self._raw.rect(*a, **k)
    def oval(self, *a, **k): return self._raw.oval(*a, **k)
    def poly(self, *a, **k): return self._raw.poly(*a, **k)
    def line(self, *a, **k): return self._raw.line(*a, **k)


# ------------------------------------------------------------------ motifs
# 每个母题函数签名 (b, pal, cfg, big)，big=True 为封面/章节/金句页加强版。
# cfg: {"p": 主色键, "s": 副色键, "f": 填充键, "anchor": 锚点}

def _m_sweep_band(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    k = 1.22 if big else 1.0
    _poly(b, [(0, 0), (640 * k, 0), (260 * k, H), (0, H)], pal, p, 14 if big else 11)
    _glow(b, 180, 260, 280, pal, s, 12 if big else 9)


def _m_step_slab(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    a = 15 if big else 11
    for i in range(3):
        _panel(b, 60 + i * 300, 660 + i * 85, 300, 420 - i * 150,
               pal, p if i != 1 else s, a - i * 2, 0.22)
    _glow(b, 1460, 240, 260, pal, s, 11)


def _m_twin_orb(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    _glow(b, 420, 280, 360, pal, p, 15 if big else 11)
    _glow(b, 1480, 820, 300, pal, s, 13 if big else 10)
    _panel(b, 1120, 120, 170, 170, pal, f, 18, 0.26)


def _m_orbit_orbs(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    import math
    _glow(b, 960, 540, 520, pal, s, 9 if big else 7, 5)
    for i in range(4):
        ang = math.radians(35 + i * 90)
        _oval(b, 960 + 430 * math.cos(ang), 540 + 430 * math.sin(ang),
              74, pal, p, 18 if big else 14)


def _m_pivot_panel(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    w = 520 if big else 420
    _panel(b, 0, 0, w, H, pal, p, 15 if big else 12, 0.24)
    _glow(b, w - 80, 540, 280, pal, s, 12)
    _panel(b, w + 60, 120, 130, 130, pal, f, 18, 0.24)


def _m_pillar_row(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    for i in range(4):
        _panel(b, 70 + i * 180, 720 - i * 105, 120, 360 + i * 105,
               pal, p if i % 2 == 0 else s, 15 if big else 11, 0.24)
    _glow(b, 1500, 240, 260, pal, f, 10)


def _m_ribbon_stripe(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    a = 15 if big else 11
    _poly(b, [(0, 90), (W, -40), (W, 180), (0, 310)], pal, p, a)
    _poly(b, [(0, 770), (W, 620), (W, 790), (0, 940)], pal, s, a - 2)
    _glow(b, 1440, 420, 250, pal, f, 9)


def _m_bubble_field(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    circles = [(180, 180, 150), (520, 120, 92), (860, 250, 180),
               (1260, 160, 112), (1620, 340, 150), (340, 780, 120),
               (940, 880, 200), (1520, 840, 110)]
    for i, (cx, cy, r) in enumerate(circles):
        _glow(b, cx, cy, r * (1.15 if big else 1.0), pal,
              p if i % 2 == 0 else s, 12 if big else 9, 3)


def _m_corner_slab(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    v = 580 if big else 500
    _panel(b, 0, 0, v, v, pal, p, 15 if big else 12, 0.24)
    _panel(b, 0, v + 20, v * 0.58, H - v - 20, pal, s, 11, 0.22)
    _glow(b, v - 40, v - 40, 240, pal, f, 10)


def _m_soft_diamond(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    k = 1.15 if big else 1.0
    _poly(b, [(760 * k, -120), (1340 * k, 540), (760 * k, 1200), (180 * k, 540)],
          pal, p, 11 if big else 9)
    _glow(b, 760, 540, 300, pal, s, 13 if big else 10)
    _panel(b, 1480, 110, 130, 130, pal, f, 18, 0.24)


def _m_pedestal(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    _poly(b, [(0, H), (W, H), (W - 320, 740), (320, 740)], pal, p, 16 if big else 12)
    _glow(b, 960, 760, 320, pal, s, 12 if big else 9)
    _panel(b, 120, 120, 150, 150, pal, f, 16, 0.26)


def _m_curtain(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    left = 460 if big else 380
    _poly(b, [(0, 0), (left, 0), (left - 140, H), (0, H)], pal, s, 13 if big else 10)
    _poly(b, [(W, 0), (W - left, 0), (W - left + 140, H), (W, H)], pal, s, 13 if big else 10)
    _glow(b, 960, 540, 440, pal, p, 12 if big else 9)


def _m_petal(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    import math
    n = 6 if big else 5
    for i in range(n):
        ang = math.radians(i * 360 / n - 90)
        _oval(b, 960 + 330 * math.cos(ang), 540 + 330 * math.sin(ang),
              230, pal, p if i % 2 == 0 else s, 11 if big else 8)
    _glow(b, 960, 540, 220, pal, f, 12)


def _m_hex_cluster(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    import math
    r = 200 if big else 170
    centers = [(420, 300), (980, 520), (1520, 280), (1300, 860)]
    for i, (cx, cy) in enumerate(centers):
        pts = [(cx + r * math.cos(math.radians(60 * j + 30)),
                cy + r * math.sin(math.radians(60 * j + 30))) for j in range(6)]
        _poly(b, pts, pal, p if i % 2 == 0 else s, 13 if big else 10)
    _glow(b, 700, 900, 200, pal, f, 9)


def _m_halo_ring(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    _glow(b, 960, 540, 500 if big else 440, pal, p, 9 if big else 7, 5)
    _oval(b, 960, 540, 260, pal, f, 42)
    _oval(b, 960, 540, 170, pal, s, 22)


def _m_canvas_frame(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    v = 300 if big else 250
    for x, y, key in ((0, 0, p), (W - v, 0, p), (0, H - v, s), (W - v, H - v, s)):
        _panel(b, x, y, v, v, pal, key, 13 if big else 10, 0.26)
    _glow(b, 960, 540, 300, pal, f, 9)


def _m_wave_ribbon(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    a = 14 if big else 10
    _poly(b, [(0, 220), (480, 100), (960, 300), (1440, 130), (W, 270),
              (W, 430), (1440, 290), (960, 460), (480, 260), (0, 380)], pal, p, a)
    _poly(b, [(0, 820), (480, 700), (960, 900), (1440, 730), (W, 870),
              (W, 1010), (1440, 890), (960, 1060), (480, 860), (0, 980)], pal, s, a - 2)


def _m_mirror_split(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    _poly(b, [(0, 0), (860, 0), (660, H), (0, H)], pal, p, 13 if big else 10)
    _poly(b, [(W, 0), (1060, 0), (1260, H), (W, H)], pal, s, 13 if big else 10)
    _glow(b, 960, 540, 270, pal, f, 9)


def _m_stage_light(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    _poly(b, [(760, 0), (1160, 0), (W, H), (0, H)], pal, p, 9 if big else 7)
    _glow(b, 960, 120, 230, pal, s, 16 if big else 12)
    _panel(b, 620, H - 140, 680, 140, pal, f, 16, 0.24)


def _m_sugar_grid(b, pal, cfg, big):
    p, s, f = cfg["p"], cfg["s"], cfg["f"]
    a = 13 if big else 10
    for r in range(3):
        for col in range(4):
            if (r * 4 + col) % 5 == 3:
                continue
            _panel(b, 120 + col * 440, 110 + r * 300, 300, 180, pal,
                   p if (r + col) % 2 == 0 else s, a, 0.24)
    _glow(b, 1500, 900, 240, pal, f, 10)


# ------------------------------------------------------------------ registry data
MOTIFS: Tuple[Tuple[str, str, str, str, Callable], ...] = (
    ("sweep_band", "斜带", "Sweep Band", "商务 战略 咨询 发布", _m_sweep_band),
    ("step_slab", "阶梯", "Step Slab", "商务 增长 战略 年度", _m_step_slab),
    ("twin_orb", "双生球", "Twin Orb", "科技 AI 数据 未来", _m_twin_orb),
    ("orbit_orbs", "环轨", "Orbit Orbs", "科技 产品 互联网 发布", _m_orbit_orbs),
    ("pivot_panel", "枢轴板", "Pivot Panel", "商务 咨询 金融 极简", _m_pivot_panel),
    ("pillar_row", "柱列", "Pillar Row", "数据 分析 年报 金融", _m_pillar_row),
    ("ribbon_stripe", "柔带", "Ribbon Stripe", "品牌 营销 消费 活动", _m_ribbon_stripe),
    ("bubble_field", "气泡群", "Bubble Field", "教育 创意 社区 轻分享", _m_bubble_field),
    ("corner_slab", "角台", "Corner Slab", "商务 法律 地产 稳重", _m_corner_slab),
    ("soft_diamond", "柔菱", "Soft Diamond", "品牌 设计 时尚 创意", _m_soft_diamond),
    ("pedestal", "基座", "Pedestal", "发布 颁奖 荣誉 产品", _m_pedestal),
    ("curtain", "帷幕", "Curtain", "发布会 演出 影视 活动", _m_curtain),
    ("petal", "花瓣", "Petal", "医疗 健康 美妆 人文", _m_petal),
    ("hex_cluster", "六角群", "Hex Cluster", "科技 制造 工程 区块链", _m_hex_cluster),
    ("halo_ring", "光环", "Halo Ring", "战略 愿景 科技 未来", _m_halo_ring),
    ("canvas_frame", "画布框", "Canvas Frame", "设计 艺术 摄影 极简", _m_canvas_frame),
    ("wave_ribbon", "波浪", "Wave Ribbon", "文旅 消费 音乐 运动", _m_wave_ribbon),
    ("mirror_split", "镜面对分", "Mirror Split", "对比 选型 咨询 评估", _m_mirror_split),
    ("stage_light", "舞台光", "Stage Light", "路演 融资 发布 演讲", _m_stage_light),
    ("sugar_grid", "方糖阵", "Sugar Grid", "互联网 产品 数据 便当", _m_sugar_grid),
)

# 中心型母题：装饰集中在中部，标题用通栏而非侧栏避让。
_CENTER_MOTIFS = {"twin_orb", "orbit_orbs", "pedestal", "curtain", "petal",
                  "halo_ring", "stage_light", "mirror_split", "sugar_grid"}

_COLOR_ROLES = (
    {"p": "accent", "s": "accent2", "f": "card"},
    {"p": "accent2", "s": "accent", "f": "card"},
    {"p": "card", "s": "accent", "f": "accent2"},
    {"p": "accent", "s": "card", "f": "accent2"},
)

_ANCHOR_CN = {"nw": "左上", "ne": "右上", "sw": "左下", "se": "右下"}


# ------------------------------------------------------------ title / footer
def _title_spec(preset: str, pal, key: str) -> Dict[str, Any]:
    if preset == "L":
        x, w, align = 248, W - 248 - MARGIN, "left"
    elif preset == "N":
        x, w, align = MARGIN, 1060, "left"
    else:
        x, w, align = MARGIN, W - 2 * MARGIN, "left"
    spec = {"x": x, "y": 96, "w": w, "h": 84, "size": 56, "align": align,
            "style": "extended_tab", "content_top": 208,
            "lead": {"x": x, "y": 190, "w": w - 80, "size": 30}}
    if preset == "L":
        _raw_rect(_tab_backend, x - 56, 104, 24, 60, pal, key, 100, 0.24)
    elif preset == "N":
        _raw_rect(_tab_backend, x - 48, 112, 18, 46, pal, key, 100, 0.24)
    else:
        # 通栏标题从 x=120 起，色签必须放在标题上方，否则压住第一个字。
        _raw_rect(_tab_backend, MARGIN, 72, 64, 10, pal, key, 100, 0.3)
    return spec


class _TabBackend:
    """title 绘制时的临时后端（直接画原始坐标，不经过锚点翻转）。"""

    def __init__(self): self.raw = None

    def rect(self, x, y, w, h, color, alpha, radius=None):
        self.raw.rect(x, y, w, h, color, alpha, radius=radius)

    def oval(self, *a, **k): pass
    def poly(self, *a, **k): pass
    def line(self, *a, **k): pass


_tab_backend = _TabBackend()


def _raw_rect(tb, x, y, w, h, pal, key, alpha, radius):
    if tb.raw is not None:
        tb.rect(x, y, w, h, _c(pal, key), alpha, radius=radius)


def _footer_spec(preset: str, pal, key: str) -> Dict[str, Any]:
    if preset == "std":
        org, page = (MARGIN, 1000, 820, 40, "left"), (W - MARGIN - 220, 1000, 220, 40, "right")
        dot = (MARGIN, 1008, 18, 18)
    elif preset == "right":
        org, page = (W - MARGIN - 820, 1000, 820, 40, "right"), (MARGIN, 1000, 220, 40, "left")
        dot = (W - MARGIN - 18, 1008, 18, 18)
    elif preset == "center":
        org, page = (W // 2 - 520, 1000, 600, 40, "center"), (W // 2 + 140, 1000, 220, 40, "left")
        dot = (W // 2 - 540, 1008, 18, 18)
    else:
        org, page = (248, 1000, 820, 40, "left"), (W - 248 - 220, 1000, 220, 40, "right")
        dot = (248, 1008, 18, 18)
    if _tab_backend.raw is not None:
        _tab_backend.raw.rect(dot[0], dot[1], dot[2], dot[3], _c(pal, key), 70, radius=0.3)
    return {"style": "extended_block", "org": org, "page": page}


MARGIN = 120


# ------------------------------------------------------------------ build
def _build_one(motif: Tuple[str, str, str, str, Callable], vi: int) -> Tuple[str, Dict[str, Any]]:
    mid, label, label_en, tag_text, draw = motif
    anchor = ANCHORS[vi]
    cfg = dict(_COLOR_ROLES[vi])
    cfg["anchor"] = anchor
    key = f"{mid}_{anchor}"
    title_preset = "W" if mid in _CENTER_MOTIFS else ("L" if "w" in anchor else "N")
    footer_preset = ("std", "right", "center", "block")[vi]

    def with_anchor(backend):
        return _MotifBackend(backend, anchor)

    def bg(b, pal):
        draw(with_anchor(b), pal, cfg, False)

    def hero(b, pal):
        draw(with_anchor(b), pal, cfg, True)

    def title(b, pal):
        _tab_backend.raw = b
        try:
            return _title_spec(title_preset, pal, cfg["p"])
        finally:
            _tab_backend.raw = None

    def footer(b, pal):
        _tab_backend.raw = b
        try:
            return _footer_spec(footer_preset, pal, cfg["p"])
        finally:
            _tab_backend.raw = None

    spec = {
        "label": f"{label}·{_ANCHOR_CN[anchor]}",
        "label_en": f"{label_en} · {anchor.upper()}",
        "family": "extended",
        "tags": tag_text.split(),
        "desc": f"{label}骨架，装饰集中在{_ANCHOR_CN[anchor]}，中部留白给内容",
        "bg": bg, "hero": hero, "title": title, "footer": footer,
    }
    return key, spec


EXTENDED_SPECS: Dict[str, Dict[str, Any]] = {
    key: spec for motif in MOTIFS for vi in range(4)
    for key, spec in [_build_one(motif, vi)]
}

# 现有 20 个母版的标签（按语义分类，便于按类型筛选）
TAGS: Dict[str, List[str]] = {
    "side_rail": ["商务", "咨询", "通用", "稳重"],
    "top_band": ["汇报", "简报", "新闻", "通用"],
    "bottom_anchor": ["年报", "总结", "稳重"],
    "frame_border": ["公文", "法律", "正式", "稳重"],
    "corner_fold": ["手册", "文档", "创意"],
    "diagonal_cut": ["发布", "路演", "科技", "动感"],
    "dot_grid": ["教育", "轻分享", "创意"],
    "blueprint_grid": ["工程", "制造", "技术"],
    "arch_window": ["医疗", "地产", "人文"],
    "editorial_split": ["品牌", "媒体", "消费", "设计"],
    "bento_grid": ["互联网", "产品", "科技"],
    "ticket_stub": ["活动", "营销", "票务"],
    "spotlight": ["发布", "颁奖", "荣誉"],
    "swiss_rules": ["极简", "设计", "年报"],
    "strip_column": ["数据", "评测", "分析"],
    "mosaic_blocks": ["创意", "文娱", "设计"],
    "magazine_spread": ["品牌", "媒体", "深度"],
    "card_stack": ["产品", "服务", "套餐"],
    "ring_focus": ["战略", "愿景", "中心议题"],
    "data_wall": ["数据", "看板", "经营"],
}

# 场景 → 标签优先级（用于按 PPT 类型推荐母版）
SCENARIO_TAGS: Dict[str, Tuple[str, ...]] = {
    "商务": ("商务", "咨询", "通用", "稳重"),
    "融资路演": ("路演", "融资", "发布", "战略"),
    "产品发布": ("发布", "产品", "科技", "互联网"),
    "科技": ("科技", "AI", "数据", "技术"),
    "数据汇报": ("数据", "分析", "看板", "年报"),
    "品牌营销": ("品牌", "营销", "消费", "创意"),
    "教育培训": ("教育", "轻分享", "人文", "社区"),
    "医疗健康": ("医疗", "健康", "人文", "稳重"),
    "设计创意": ("设计", "极简", "艺术", "创意"),
    "制造工程": ("制造", "工程", "技术", "区块链"),
    "政务公文": ("公文", "法律", "正式", "稳重"),
    "活动演出": ("活动", "票务", "演出", "文旅"),
    "战略愿景": ("战略", "愿景", "未来", "中心议题"),
}


def build():
    """返回 (扩展注册表, 标签表, 场景表)，供 masters.py 在文件末尾并入。"""
    return EXTENDED_SPECS, TAGS, SCENARIO_TAGS
