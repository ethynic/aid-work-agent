"""Q154 母版注册表（100 种大气风格）：只管页面背景构造，不含任何颜色。

母版 = 纯几何骨架。本文件内不出现任何颜色字面量（没有 ``#RRGGBB`` 常量，
也没有自带色值表），所有填充/描边颜色都以 ``pal`` 字典的键传入
（``pal["accent"]`` / ``pal["accent2"]`` / ``pal["ink"]`` / ``pal["card"]``
等，由 ``palette.py`` 派生或由调用方给的真实色）。

四件套随母版切换，缺一不可：
    background  页面背景层（最底层几何，不含渐变本体）
    hero        封面/章节/金句/尾页的标题区装饰
    title       标题区几何（x/y/可用宽度/对齐/字号 + 该母版特有的色块标记）
    footer      页脚几何（机构名位置、页码位置 + 页脚色块标记）

绘制后端只要求 4 个原语（``Backend`` 协议）：rect / oval / poly / line。
native.py 注入 python-pptx 后端，dark_theme.py 注入 Pillow 后端，两处共用
这一份几何，因此预览与 deck 不可能漂移。alpha 一律是**百分比 0~100**。

正交性承诺：每个绘制函数只看 ``pal`` 的**颜色键**，不看颜色明暗、不做条件
分支，因此同一母版换任意配色时，形状的 type/left/top/width/height 序列逐项
相等，只有填充与描边色不同。
"""
from typing import Any, Dict, List, Optional, Sequence, Tuple

W, H = 1920, 1080
MARGIN = 120
FOOTER_Y = 1000


# ------------------------------------------------------------------ backend
class Backend:
    """母版几何的最小绘制后端（不是 ABC，只为文档与鸭子类型约定）。"""

    def rect(self, x: float, y: float, w: float, h: float, fill: Optional[str],
             alpha: float = 100, line: Optional[str] = None,
             line_alpha: float = 100, line_w: float = 1.0,
             radius: Optional[float] = None) -> Any:
        raise NotImplementedError

    def oval(self, cx: float, cy: float, r: float, fill: Optional[str],
             alpha: float = 100) -> Any:
        raise NotImplementedError

    def poly(self, points: Sequence[Tuple[float, float]], fill: Optional[str],
             alpha: float = 100, line: Optional[str] = None,
             line_alpha: float = 100, line_w: float = 1.0) -> Any:
        raise NotImplementedError

    def line(self, x1: float, y1: float, x2: float, y2: float,
             fill: str, alpha: float = 100, width: float = 1.0) -> Any:
        raise NotImplementedError


# ------------------------------------------------------------------ helpers
def _accent(pal): return pal["accent"]


def _accent2(pal): return pal["accent2"]


def _ink(pal): return pal["ink"]


def _card(pal): return pal["card"]


def _rule(b, x1, x2, y, color, alpha=45, width=1.0):
    """水平细线（用 rect 保证两种后端都是同一块几何）。"""
    b.line(x1, y, x2, y, color, alpha, width)


def _vrule(b, x, y1, y2, color, alpha=45, width=1.0):
    b.line(x, y1, x, y2, color, alpha, width)


# ---------------------------------------------------------------- 新版大气母版
# 设计语言（Q153）：大面积低透明色块 + 柔和球面光晕 + 强留白 + 零细线。
# 所有装饰绘制在文字下层；title/footer 返回值逐点对齐历史基线，内容排版零位移。
# 仍遵守颜色正交：只用 pal 的颜色键，不含任何颜色字面量。


def _panel(b, x, y, w, h, color, alpha=14, radius=0.16):
    """大气圆角面板：低透明大色块，替代过去的细线框。"""
    b.rect(x, y, w, h, color, alpha, radius=radius)


def _glow(b, cx, cy, r, color, alpha=12, rings=4):
    """柔和球面光晕：同心圆由内向外递减，替代过去的细线网格。"""
    for i in range(rings):
        rr = r - i * r * 0.2
        if rr > 6:
            b.oval(cx, cy, rr, color, max(4, alpha - i * 2))


# ------------------------------------------------------- 1. side_rail 侧栏
# Q162：左侧竖条（168/300 宽的半透明 accent 带）在深色渐变上会变成一块
# 发灰的"遮罩"，与背景之间留一道硬边，用户明确要求去掉。侧栏母版改为
# 「纯渐变 + 左侧大留白」，装饰只保留标题的强调色签（_title_side_rail）。
def _bg_side_rail(b, pal):
    return


def _hero_side_rail(b, pal):
    return


def _title_side_rail(b, pal):
    _panel(b, 120, 100, 64, 64, _accent(pal), 100, 0.24)
    return {"x": 248, "y": 96, "w": W - 248 - MARGIN, "h": 84, "size": 56,
            "align": "left", "style": "rail_tick", "content_top": 208,
            "lead": {"x": 248, "y": 190, "w": W - 248 - MARGIN - 80, "size": 30}}


def _footer_side_rail(b, pal):
    # 底部 168×84 的色带同样去掉：只剩机构名与页码，页脚回到干净状态。
    return {"style": "rail_block",
            "org": (MARGIN, FOOTER_Y, 820, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


# ------------------------------------------------------- 2. top_band 报头带
def _bg_top_band(b, pal):
    b.rect(0, 0, W, 224, _accent(pal), 13)
    _glow(b, W - 220, 112, 208, _accent2(pal), 8, 3)
    _panel(b, W - 360, 760, 240, 120, _card(pal), 16, 0.18)


def _hero_top_band(b, pal):
    b.rect(0, 0, W, 400, _accent(pal), 17)
    _glow(b, W - 260, 200, 300, _accent2(pal), 9, 4)
    _panel(b, 120, 760, 300, 160, _card(pal), 18, 0.2)


def _title_top_band(b, pal):
    _panel(b, MARGIN, 146, 168, 28, _accent(pal), 80, 0.5)
    return {"x": MARGIN, "y": 34, "w": W - 2 * MARGIN, "h": 92, "size": 52,
            "align": "left", "style": "band_inset", "content_top": 236,
            "lead": {"x": MARGIN, "y": 186, "w": W - 2 * MARGIN - 120, "size": 30}}


def _footer_top_band(b, pal):
    _panel(b, W // 2 - 90, FOOTER_Y - 24, 180, 32, _accent(pal), 26, 0.5)
    return {"style": "band_center",
            "org": (MARGIN, FOOTER_Y, 760, 40, "left"),
            "page": (W // 2 - 110, FOOTER_Y + 8, 220, 36, "center")}


# --------------------------------------------------- 3. bottom_anchor 压舱
def _bg_bottom_anchor(b, pal):
    b.rect(0, H - 288, W, 288, _accent(pal), 13)
    _glow(b, 300, H - 96, 240, _accent2(pal), 9, 3)
    _panel(b, W - 460, 300, 340, 200, _card(pal), 14, 0.18)


def _hero_bottom_anchor(b, pal):
    b.rect(0, H - 420, W, 420, _accent(pal), 17)
    _glow(b, 360, H - 180, 320, _accent2(pal), 10, 4)
    _panel(b, W - 620, 180, 480, 240, _card(pal), 16, 0.2)


def _title_bottom_anchor(b, pal):
    _panel(b, 120, 96, 20, 72, _accent(pal), 100, 0.5)
    return {"x": MARGIN + 26, "y": 82, "w": W - 2 * MARGIN - 26, "h": 88,
            "size": 58, "align": "left", "style": "anchor_flag",
            "content_top": 200,
            "lead": {"x": MARGIN + 26, "y": 182, "w": W - 2 * MARGIN - 120, "size": 30}}


def _footer_bottom_anchor(b, pal):
    b.rect(0, H - 84, W, 84, _accent(pal), 18)
    b.oval(MARGIN + 20, H - 42, 14, _accent2(pal), 45)
    return {"style": "anchor_block",
            "org": (MARGIN + 20, H - 58, 820, 36, "left"),
            "page": (W - MARGIN - 220, H - 58, 220, 36, "right")}


# ---------------------------------------------------- 4. frame_border 框选
def _bg_frame_border(b, pal):
    b.rect(64, 64, W - 128, H - 128, None, 100, _accent(pal), 20, 2.0,
           radius=0.035)
    _panel(b, MARGIN, 64, 240, 32, _accent(pal), 30, 0.5)
    _glow(b, W - 180, H - 180, 168, _accent2(pal), 8, 3)


def _hero_frame_border(b, pal):
    b.rect(96, 96, W - 192, H - 192, None, 100, _accent(pal), 28, 2.5,
           radius=0.045)
    _panel(b, W // 2 - 200, 160, 400, 40, _accent(pal), 26, 0.5)
    _glow(b, W // 2, H // 2, 300, _accent2(pal), 7, 4)


def _title_frame_border(b, pal):
    _panel(b, 120, 100, 20, 68, _accent(pal), 100, 0.5)
    return {"x": MARGIN + 24, "y": 92, "w": W - 2 * MARGIN - 60, "h": 84,
            "size": 54, "align": "left", "style": "frame_slot",
            "content_top": 234,
            "lead": {"x": MARGIN + 24, "y": 186, "w": W - 2 * MARGIN - 140, "size": 30}}


def _footer_frame_border(b, pal):
    _panel(b, MARGIN, FOOTER_Y - 24, 140, 28, _accent(pal), 24, 0.5)
    return {"style": "frame_gap",
            "org": (MARGIN, FOOTER_Y - 6, 820, 36, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y - 6, 220, 36, "right")}


# ----------------------------------------------------- 5. corner_fold 折角
def _bg_corner_fold(b, pal):
    b.poly([(W - 520, 0), (W, 0), (W, 420)], _accent(pal), 13)
    b.poly([(0, H), (0, H - 300), (340, H)], _accent2(pal), 10)
    _glow(b, W - 200, 180, 190, _accent(pal), 8, 3)


def _hero_corner_fold(b, pal):
    b.poly([(W - 760, 0), (W, 0), (W, 600)], _accent(pal), 17)
    b.poly([(0, H), (0, H - 440), (500, H)], _accent2(pal), 12)
    _glow(b, W // 2, 420, 280, _accent(pal), 8, 4)


def _title_corner_fold(b, pal):
    _panel(b, 120, 100, 18, 68, _accent(pal), 100, 0.5)
    return {"x": MARGIN + 22, "y": 92, "w": W - MARGIN - 22 - 400, "h": 82,
            "size": 56, "align": "left", "style": "fold_notch",
            "content_top": 206,
            "lead": {"x": MARGIN + 22, "y": 184, "w": W - MARGIN - 22 - 420,
                     "size": 30}}


def _footer_corner_fold(b, pal):
    b.poly([(W - 240, H), (W, H - 140), (W, H)], _accent(pal), 20)
    return {"style": "fold_tail",
            "org": (MARGIN, FOOTER_Y, 760, 40, "left"),
            "page": (W - 340, FOOTER_Y, 160, 40, "right")}


# --------------------------------------------------- 6. diagonal_cut 对角切
def _bg_diagonal_cut(b, pal):
    b.poly([(0, 0), (W, 0), (0, H)], _accent(pal), 9)
    b.poly([(W, 0), (W, H), (0, H)], _accent2(pal), 10)
    _glow(b, W // 2, H // 2, 200, _accent(pal), 7, 3)


def _hero_diagonal_cut(b, pal):
    b.poly([(0, 0), (W, 0), (0, H)], _accent(pal), 13)
    b.poly([(W, 0), (W, H), (0, H)], _accent2(pal), 14)
    _glow(b, W // 2, H // 2, 260, _accent(pal), 8, 4)


def _title_diagonal_cut(b, pal):
    _panel(b, MARGIN, 40, 150, 26, _accent(pal), 55, 0.5)
    return {"x": MARGIN, "y": 96, "w": W - 2 * MARGIN - 260, "h": 86,
            "size": 56, "align": "left", "style": "diagonal_wedge",
            "content_top": 214,
            "lead": {"x": MARGIN, "y": 188, "w": W - 2 * MARGIN - 300, "size": 30}}


def _footer_diagonal_cut(b, pal):
    b.poly([(0, H), (300, H), (0, H - 140)], _accent2(pal), 24)
    return {"style": "diag_tail",
            "org": (MARGIN + 40, FOOTER_Y, 760, 40, "left"),
            "page": (W - MARGIN - 260, FOOTER_Y, 220, 40, "right")}


# ------------------------------------------------------- 7. dot_grid 点阵
def _bg_dot_grid(b, pal):
    for row in range(4):
        for col in range(8):
            b.oval(160 + col * 240, 160 + row * 240, 6, _ink(pal), 20)
    _glow(b, W - 200, 240, 180, _accent(pal), 9, 3)


def _hero_dot_grid(b, pal):
    for row in range(5):
        for col in range(9):
            b.oval(140 + col * 210, 140 + row * 210, 7, _accent(pal), 20)
    _glow(b, W - 280, 320, 240, _accent2(pal), 10, 4)


def _title_dot_grid(b, pal):
    for i in range(5):
        b.oval(MARGIN + 16 + i * 34, 44, 8, _accent(pal), 55)
    return {"x": MARGIN, "y": 96, "w": W - 2 * MARGIN, "h": 84, "size": 55,
            "align": "left", "style": "dot_ticks", "content_top": 208,
            "lead": {"x": MARGIN, "y": 190, "w": W - 2 * MARGIN - 120, "size": 30}}


def _footer_dot_grid(b, pal):
    for i in range(5):
        b.oval(MARGIN + 12 + i * 30, FOOTER_Y + 16, 7, _accent(pal), 34)
    return {"style": "dot_center",
            "org": (MARGIN, FOOTER_Y - 4, 820, 36, "left"),
            "page": (W // 2 - 110, FOOTER_Y - 4, 220, 36, "center")}


# -------------------------------------------------- 8. blueprint_grid 蓝图
def _bg_blueprint_grid(b, pal):
    for x in range(0, W, 320):
        b.rect(x, 0, 3, H, _accent(pal), 9)
    for y in range(0, H, 320):
        b.rect(0, y, W, 3, _accent(pal), 9)
    _panel(b, W - 380, H - 240, 300, 160, _card(pal), 16, 0.12)


def _hero_blueprint_grid(b, pal):
    for x in range(0, W, 320):
        b.rect(x, 0, 4, H, _accent(pal), 11)
    for y in range(0, H, 320):
        b.rect(0, y, W, 4, _accent(pal), 11)
    _glow(b, W // 2, H // 2, 260, _accent2(pal), 8, 4)


def _title_blueprint_grid(b, pal):
    _panel(b, 64, 108, 28, 72, _accent(pal), 100, 0.3)
    return {"x": MARGIN, "y": 104, "w": W - 2 * MARGIN, "h": 84, "size": 54,
            "align": "left", "style": "blueprint_ruler", "content_top": 216,
            "lead": {"x": MARGIN, "y": 196, "w": W - 2 * MARGIN - 100, "size": 29}}


def _footer_blueprint_grid(b, pal):
    for i in range(5):
        b.oval(MARGIN + 14 + i * 24, FOOTER_Y + 14, 8, _accent2(pal), 32)
    return {"style": "blueprint_ticks",
            "org": (MARGIN, FOOTER_Y, 820, 36, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 36, "right")}


# ------------------------------------------------------ 9. arch_window 拱窗
def _bg_arch_window(b, pal):
    b.rect(W - 620, 300, 500, H - 300, _accent(pal), 10, radius=0.22)
    b.oval(W - 370, 300, 250, _accent(pal), 10)
    _glow(b, W - 370, 560, 160, _accent2(pal), 8, 3)


def _hero_arch_window(b, pal):
    b.rect(W - 880, 0, 880, H, _accent(pal), 15, radius=0.2)
    b.oval(W - 440, 0, 440, _accent(pal), 15)
    _glow(b, W - 440, 480, 260, _accent2(pal), 9, 4)


def _title_arch_window(b, pal):
    _panel(b, 120, 104, 18, 72, _accent(pal), 100, 0.5)
    return {"x": MARGIN + 30, "y": 100, "w": W - MARGIN - 30 - 540, "h": 86,
            "size": 56, "align": "left", "style": "arch_portal",
            "content_top": 206,
            "lead": {"x": MARGIN + 30, "y": 190, "w": W - MARGIN - 30 - 560,
                     "size": 29}}


def _footer_arch_window(b, pal):
    b.oval(W - 130, FOOTER_Y + 8, 30, _accent2(pal), 30)
    return {"style": "arch_pill",
            "org": (MARGIN, FOOTER_Y, 760, 40, "left"),
            "page": (W - 560, FOOTER_Y, 220, 40, "right")}


# ------------------------------------------------ 10. editorial_split 分栏
def _bg_editorial_split(b, pal):
    col = (W - 2 * MARGIN) // 3
    for i in (1, 2):
        b.rect(MARGIN + col * i, 220, 8, H - 440, _ink(pal), 10)
    _panel(b, MARGIN, 64, 220, 30, _accent(pal), 45, 0.5)
    _glow(b, W - 200, H - 200, 190, _accent2(pal), 8, 3)


def _hero_editorial_split(b, pal):
    b.rect(0, 0, W // 2, H, _accent(pal), 13)
    _glow(b, W // 2, H // 2, 280, _accent2(pal), 9, 4)
    _panel(b, W // 2 + 160, 300, 360, 220, _card(pal), 16, 0.18)


def _title_editorial_split(b, pal):
    _panel(b, MARGIN, 44, 180, 26, _accent(pal), 60, 0.5)
    return {"x": MARGIN, "y": 92, "w": W - 2 * MARGIN - 120, "h": 84,
            "size": 55, "align": "left", "style": "column_kicker",
            "content_top": 236,
            "lead": {"x": MARGIN, "y": 174, "w": W - 2 * MARGIN - 140, "size": 28}}


def _footer_editorial_split(b, pal):
    col = (W - 2 * MARGIN) // 3
    _panel(b, MARGIN + col * 2, FOOTER_Y - 22, col - 40, 30, _accent(pal), 22, 0.5)
    return {"style": "column_foot",
            "org": (MARGIN, FOOTER_Y, 760, 36, "left"),
            "page": (MARGIN + col * 2, FOOTER_Y, col - 20, 36, "right")}


# ------------------------------------------------------ 11. bento_grid 便当
def _bg_bento_grid(b, pal):
    _panel(b, 60, 60, 560, 220, _accent(pal), 11, 0.12)
    _panel(b, W - 620, 60, 560, 220, _accent2(pal), 10, 0.12)
    _panel(b, 60, H - 280, 420, 200, _accent2(pal), 10, 0.12)
    _panel(b, W - 620, H - 280, 560, 200, _accent(pal), 11, 0.12)


def _hero_bento_grid(b, pal):
    boxes = ((520, 0, 680, 340), (1200, 0, 720, 200), (1200, 200, 720, 280),
             (520, 340, 700, 300), (1220, 480, 700, 300), (0, 0, 520, 640))
    for idx, box in enumerate(boxes):
        _panel(b, box[0], box[1], box[2], box[3],
               _accent(pal) if idx % 2 else _accent2(pal), 12, 0.1)


def _title_bento_grid(b, pal):
    _panel(b, 100, 96, 28, 76, _accent(pal), 100, 0.3)
    return {"x": MARGIN + 18, "y": 96, "w": W - 2 * MARGIN - 40, "h": 88,
            "size": 54, "align": "left", "style": "bento_cell",
            "content_top": 232,
            "lead": {"x": MARGIN + 18, "y": 190, "w": W - 2 * MARGIN - 120, "size": 29}}


def _footer_bento_grid(b, pal):
    _panel(b, MARGIN, FOOTER_Y - 20, 260, 44, _accent(pal), 20, 0.35)
    _panel(b, W - MARGIN - 260, FOOTER_Y - 20, 260, 44, _accent2(pal), 18, 0.35)
    return {"style": "bento_pair",
            "org": (MARGIN + 14, FOOTER_Y, 260, 32, "left"),
            "page": (W - MARGIN - 110, FOOTER_Y, 96, 32, "center")}


# ------------------------------------------------------ 12. ticket_stub 票根
def _bg_ticket_stub(b, pal):
    b.rect(W - 280, 0, 280, H, _card(pal), 18, radius=0.1)
    _glow(b, W - 140, 220, 120, _accent(pal), 12, 3)
    _panel(b, W - 250, 760, 220, 140, _accent(pal), 18, 0.16)


def _hero_ticket_stub(b, pal):
    b.rect(0, 0, 320, H, _accent(pal), 15)
    _glow(b, 160, 320, 200, _accent2(pal), 9, 4)
    _panel(b, W - 460, 300, 380, 260, _card(pal), 18, 0.18)


def _title_ticket_stub(b, pal):
    _panel(b, 120, 102, 26, 68, _accent(pal), 100, 0.32)
    return {"x": MARGIN + 40, "y": 98, "w": W - MARGIN - 40 - 360, "h": 84,
            "size": 55, "align": "left", "style": "stub_notches",
            "content_top": 210,
            "lead": {"x": MARGIN + 40, "y": 188, "w": W - MARGIN - 40 - 380,
                     "size": 29}}


def _footer_ticket_stub(b, pal):
    _panel(b, W - 300, H - 140, 280, 100, _accent(pal), 20, 0.18)
    return {"style": "stub_pocket",
            "org": (MARGIN, FOOTER_Y - 4, 720, 36, "left"),
            "page": (W - 290, H - 92, 250, 40, "center")}


# ------------------------------------------------------- 13. spotlight 聚光
def _bg_spotlight(b, pal):
    _glow(b, W - 260, 240, 300, _accent(pal), 9, 5)
    _glow(b, 180, H - 120, 200, _accent2(pal), 7, 3)


def _hero_spotlight(b, pal):
    _glow(b, W // 2, H // 2, 480, _accent(pal), 8, 7)


def _title_spotlight(b, pal):
    _glow(b, W // 2, 44, 80, _accent(pal), 26, 2)
    return {"x": MARGIN, "y": 96, "w": W - 2 * MARGIN, "h": 84, "size": 56,
            "align": "center", "style": "spot_center", "content_top": 216,
            "lead": {"x": MARGIN, "y": 200, "w": W - 2 * MARGIN - 140, "size": 29}}


def _footer_spotlight(b, pal):
    _glow(b, W // 2, FOOTER_Y + 16, 120, _accent(pal), 9, 3)
    return {"style": "spot_center_foot",
            "org": (MARGIN, FOOTER_Y, 700, 36, "left"),
            "page": (W // 2 - 90, FOOTER_Y + 2, 180, 36, "center")}


# ----------------------------------------------------- 14. swiss_rules 瑞士
def _bg_swiss_rules(b, pal):
    b.rect(W - 300, 0, 300, H, _accent(pal), 9)
    _panel(b, MARGIN, 64, 200, 28, _accent(pal), 40, 0.5)
    _glow(b, W - 150, H - 160, 170, _accent2(pal), 8, 3)


def _hero_swiss_rules(b, pal):
    b.rect(0, 0, 360, H, _accent(pal), 14)
    _glow(b, 360, H // 2, 260, _accent2(pal), 9, 4)
    _panel(b, W - 620, 180, 500, 300, _card(pal), 16, 0.16)


def _title_swiss_rules(b, pal):
    _panel(b, 64, 168, 140, 40, _accent(pal), 55, 0.3)
    return {"x": 240, "y": 160, "w": W - 480, "h": 96, "size": 52, "align": "left",
            "style": "swiss_hair", "content_top": 300,
            "lead": {"x": 240, "y": 268, "w": W - 480 - 80, "size": 28}}


def _footer_swiss_rules(b, pal):
    _panel(b, MARGIN, FOOTER_Y - 20, 200, 30, _accent(pal), 22, 0.5)
    return {"style": "swiss_void",
            "org": (240, FOOTER_Y - 2, 700, 36, "left"),
            "page": (W - 240 - 160, FOOTER_Y - 2, 160, 36, "right")}


# ---------------------------------------------------- 15. strip_column 竖条
def _bg_strip_column(b, pal):
    for i in range(8):
        hgt = 120 + (i % 4) * 70
        b.rect(72 + i * 42, H - 160 - hgt, 24, hgt,
               _accent(pal) if i % 3 == 0 else _accent2(pal),
               16 if i % 3 == 0 else 10, radius=0.3)
    _glow(b, W - 200, 220, 180, _accent(pal), 8, 3)


def _hero_strip_column(b, pal):
    for i in range(12):
        hgt = 240 + (i % 5) * 110
        b.rect(60 + i * 44, H - 100 - hgt, 32, hgt,
               _accent(pal) if i % 4 == 0 else _accent2(pal),
               14 if i % 4 == 0 else 9, radius=0.3)


def _title_strip_column(b, pal):
    for i in range(4):
        _panel(b, 280 + i * 22, 100, 16, 64 - i * 6, _accent(pal), 60, 0.4)
    return {"x": 372, "y": 96, "w": W - 372 - MARGIN, "h": 84, "size": 56,
            "align": "left", "style": "strip_scale", "content_top": 208,
            "lead": {"x": 372, "y": 188, "w": W - 372 - MARGIN - 80, "size": 30}}


def _footer_strip_column(b, pal):
    for i in range(6):
        b.oval(284 + i * 26, FOOTER_Y + 14, 9, _accent2(pal), 34)
    return {"style": "strip_bar",
            "org": (280, FOOTER_Y + 2, 700, 36, "left"),
            "page": (W - MARGIN - 200, FOOTER_Y + 2, 200, 36, "right")}


# --------------------------------------------------- 16. mosaic_blocks 镶嵌
def _bg_mosaic_blocks(b, pal):
    blocks = ((0, 0, 480, 160, 16), (W - 620, 0, 620, 200, 13),
              (0, 240, 140, 360, 12), (W - 140, 260, 140, 380, 12),
              (0, H - 180, 620, 180, 15), (W - 760, H - 180, 760, 180, 12))
    for idx, box in enumerate(blocks):
        _panel(b, box[0], box[1], box[2], box[3],
               _accent(pal) if idx % 2 == 0 else _accent2(pal), box[4], 0.1)


def _hero_mosaic_blocks(b, pal):
    blocks = ((0, 0, W, 240, 14), (0, H - 380, 460, 380, 17),
              (W - 560, 0, 560, 420, 15), (W - 360, H - 300, 360, 300, 12))
    for idx, box in enumerate(blocks):
        _panel(b, box[0], box[1], box[2], box[3],
               _accent(pal) if idx % 2 else _accent2(pal), box[4], 0.1)


def _title_mosaic_blocks(b, pal):
    _panel(b, 100, 96, 30, 78, _accent(pal), 100, 0.3)
    return {"x": MARGIN + 20, "y": 96, "w": W - 2 * MARGIN - 60, "h": 90,
            "size": 54, "align": "left", "style": "mosaic_tile",
            "content_top": 226,
            "lead": {"x": MARGIN + 20, "y": 190, "w": W - 2 * MARGIN - 120, "size": 29}}


def _footer_mosaic_blocks(b, pal):
    b.rect(0, H - 72, 420, 72, _accent(pal), 16)
    return {"style": "mosaic_foot",
            "org": (MARGIN, H - 58, 520, 36, "left"),
            "page": (W - MARGIN - 260, H - 58, 220, 36, "center")}


# ------------------------------------ 17. magazine_spread 杂志跨页
def _bg_magazine_spread(b, pal):
    b.rect(0, 0, W, 140, _accent(pal), 13)
    b.rect(0, H - 120, W, 120, _accent(pal), 13)
    _glow(b, W - 200, H // 2, 200, _accent2(pal), 8, 3)


def _hero_magazine_spread(b, pal):
    b.rect(0, 0, W, 340, _accent(pal), 17)
    b.rect(0, H - 260, W, 260, _accent2(pal), 11)
    _glow(b, W // 2, H // 2, 280, _accent(pal), 8, 4)


def _title_magazine_spread(b, pal):
    _panel(b, MARGIN, 42, 180, 26, _accent(pal), 60, 0.5)
    return {"x": MARGIN, "y": 104, "w": W - 2 * MARGIN - 120, "h": 88,
            "size": 54, "align": "left", "style": "magazine_kicker",
            "content_top": 232,
            "lead": {"x": MARGIN, "y": 176, "w": W - 2 * MARGIN - 140, "size": 30}}


def _footer_magazine_spread(b, pal):
    b.rect(0, H - 64, W, 64, _accent(pal), 16)
    return {"style": "magazine_foot",
            "org": (MARGIN + 18, H - 44, 820, 34, "left"),
            "page": (W - MARGIN - 220, H - 44, 220, 34, "right")}


# ------------------------------------ 18. card_stack 卡片叠层
def _bg_card_stack(b, pal):
    for i in range(3):
        off = i * 32
        _panel(b, W - 560 + off, 120 + off, 460, 260,
               _accent(pal) if i % 2 else _accent2(pal), 11, 0.08)
    _panel(b, W - 640, 620, 520, 200, _accent(pal), 12, 0.12)


def _hero_card_stack(b, pal):
    for i in range(4):
        off = i * 38
        _panel(b, W - 660 + off, 80 + off, 540, 280,
               _accent(pal) if i % 2 else _accent2(pal), 14, 0.08)
    _glow(b, 240, H - 200, 220, _accent2(pal), 8, 3)


def _title_card_stack(b, pal):
    _panel(b, 100, 100, 30, 76, _accent(pal), 100, 0.3)
    return {"x": MARGIN + 20, "y": 98, "w": W - 2 * MARGIN - 40, "h": 86,
            "size": 56, "align": "left", "style": "stack_plaque",
            "content_top": 224,
            "lead": {"x": MARGIN + 20, "y": 186, "w": W - 2 * MARGIN - 120, "size": 30}}


def _footer_card_stack(b, pal):
    _panel(b, MARGIN, FOOTER_Y - 24, 240, 48, _accent(pal), 20, 0.35)
    _panel(b, W - MARGIN - 240, FOOTER_Y - 24, 240, 48, _accent2(pal), 18, 0.35)
    return {"style": "stack_pair",
            "org": (MARGIN + 16, FOOTER_Y - 14, 220, 36, "left"),
            "page": (W - MARGIN - 110, FOOTER_Y - 14, 100, 36, "center")}


# ------------------------------------ 19. ring_focus 环形焦点
def _bg_ring_focus(b, pal):
    _glow(b, W - 300, H - 300, 280, _accent(pal), 7, 5)
    _glow(b, 240, 240, 200, _accent2(pal), 7, 4)


def _hero_ring_focus(b, pal):
    _glow(b, W // 2, H // 2, 440, _accent(pal), 7, 7)


def _title_ring_focus(b, pal):
    _glow(b, W - 140, 140, 100, _accent(pal), 24, 2)
    return {"x": MARGIN, "y": 96, "w": W - 2 * MARGIN - 260, "h": 84,
            "size": 55, "align": "left", "style": "ring_center",
            "content_top": 214,
            "lead": {"x": MARGIN, "y": 186, "w": W - 2 * MARGIN - 300, "size": 29}}


def _footer_ring_focus(b, pal):
    _glow(b, W // 2, FOOTER_Y + 12, 100, _accent(pal), 9, 3)
    return {"style": "ring_center_foot",
            "org": (MARGIN, FOOTER_Y, 720, 36, "left"),
            "page": (W // 2 - 90, FOOTER_Y + 2, 180, 36, "center")}


# ------------------------------------ 20. data_wall 数据墙
def _bg_data_wall(b, pal):
    for i in range(6):
        _panel(b, 48 + i * ((W - 96) // 6), 100, (W - 96) // 6 - 24, 150,
               _accent(pal) if i % 2 else _accent2(pal), 10, 0.1)
    _panel(b, 0, H - 180, W, 180, _accent(pal), 9, 0.0)


def _hero_data_wall(b, pal):
    for i in range(8):
        _panel(b, 40 + i * ((W - 80) // 8), 0, (W - 80) // 8 - 20, 200,
               _accent(pal) if i % 2 else _accent2(pal), 13, 0.1)
    _glow(b, W // 2, H // 2, 280, _accent(pal), 8, 4)


def _title_data_wall(b, pal):
    for i in range(4):
        _panel(b, MARGIN + i * 34, 42, 24, 22, _accent(pal), 55, 0.35)
    return {"x": MARGIN, "y": 96, "w": W - 2 * MARGIN - 260, "h": 84,
            "size": 55, "align": "left", "style": "wall_bars",
            "content_top": 212,
            "lead": {"x": MARGIN, "y": 184, "w": W - 2 * MARGIN - 300, "size": 29}}


def _footer_data_wall(b, pal):
    for i in range(5):
        b.oval(MARGIN + 12 + i * 26, FOOTER_Y + 14, 8, _accent2(pal), 34)
    return {"style": "wall_foot",
            "org": (MARGIN, FOOTER_Y + 2, 820, 36, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y + 2, 220, 36, "right")}


# ------------------------------------------------ legacy 旧 4 主题兼容几何
# 与 Q151 之前的 4 支硬编码逐坐标一致：把旧的 orbs / arcs / grid / corner
# 原样搬进注册表，让旧 theme 走同一份母版分派路径（视觉回归）。
def _bg_legacy_orbs(b, pal):
    b.oval(W - 140, 80, 300, _accent(pal), 16)
    b.oval(30, H - 30, 240, _accent2(pal), 11)


def _bg_legacy_arcs(b, pal):
    b.oval(W - 60, 40, 380, _accent(pal), 20)
    b.oval(W - 260, 240, 150, _accent2(pal), 14)
    b.rect(0, H - 26, W // 2, 26, _accent(pal), 28)
    b.rect(W // 2, 0, 18, 150, _accent2(pal), 40)


def _bg_legacy_grid(b, pal):
    for x in range(0, W, 160):
        b.rect(x, 0, 1, H, _accent2(pal), 10)
    for y in range(0, H, 160):
        b.rect(0, y, W, 1, _accent2(pal), 8)
    b.rect(W - 26, 0, 26, H // 2, _accent(pal), 30)


def _bg_legacy_corner(b, pal):
    b.rect(W - 360, 56, 280, 220, None, 100, _accent(pal), 45, 1.2)
    b.rect(W - 300, 96, 220, 180, None, 100, _accent2(pal), 30, 1.2)
    b.rect(MARGIN, H - 34, 160, 4, _accent(pal), 100)


def _hero_legacy_orbs(b, pal):
    b.oval(W - 130, 100, 330, _accent(pal), 18)
    b.oval(W - 40, H - 40, 250, _accent2(pal), 12)
    b.oval(40, H - 220, 190, _accent2(pal), 8)


def _hero_legacy_arcs(b, pal):
    b.oval(W - 20, 60, 460, _accent(pal), 22)
    b.oval(W - 420, 480, 260, _accent2(pal), 12)
    b.rect(0, 0, 24, H, _accent(pal), 100)


def _hero_legacy_grid(b, pal):
    for x in range(0, W, 120):
        b.rect(x, 0, 1, H, _accent2(pal), 8)
    b.rect(0, 0, W, 10, _accent(pal), 100)
    b.rect(0, H - 10, W // 3, 10, _accent2(pal), 100)


def _hero_legacy_corner(b, pal):
    b.rect(W - 420, 0, 420, H, _card(pal), 18)
    b.rect(W - 400, 80, 300, 2, _accent(pal), 100)
    b.rect(W - 400, H - 80, 300, 2, _accent2(pal), 100)


def _title_legacy_bar(b, pal):
    b.rect(MARGIN, 96, 10, 86, _accent(pal), 100)
    return {"x": MARGIN, "y": 90, "w": W - 2 * MARGIN - 40, "h": 80, "size": 58,
            "align": "left", "style": "legacy_bar", "content_top": 202,
            "lead": {"x": MARGIN + 34, "y": 188, "w": W - 2 * MARGIN - 120, "size": 30}}


def _title_legacy_band(b, pal):
    b.rect(0, 84, W, 8, _accent(pal), 100)
    b.rect(MARGIN, 108, 16, 56, _accent2(pal), 100, radius=0.5)
    return {"x": MARGIN + 24, "y": 90, "w": W - 2 * MARGIN - 64, "h": 80, "size": 58,
            "align": "left", "style": "legacy_band", "content_top": 202,
            "lead": {"x": MARGIN + 34, "y": 188, "w": W - 2 * MARGIN - 120, "size": 30}}


def _title_legacy_underline(b, pal):
    b.rect(MARGIN, 178, 150, 4, _accent(pal), 100)
    b.rect(MARGIN + 166, 178, 46, 4, _accent2(pal), 70)
    return {"x": MARGIN, "y": 90, "w": W - 2 * MARGIN - 40, "h": 80, "size": 58,
            "align": "left", "style": "legacy_underline", "content_top": 202,
            "lead": {"x": MARGIN + 34, "y": 188, "w": W - 2 * MARGIN - 120, "size": 30}}


def _title_legacy_outline(b, pal):
    b.rect(MARGIN - 16, 78, W - 2 * MARGIN + 32, 112, None, 100,
           _accent(pal), 55, 1.2)
    b.rect(W - MARGIN - 96, 78, 96, 8, _accent2(pal), 100)
    return {"x": MARGIN, "y": 90, "w": W - 2 * MARGIN - 40, "h": 80, "size": 58,
            "align": "left", "style": "legacy_outline", "content_top": 202,
            "lead": {"x": MARGIN + 34, "y": 188, "w": W - 2 * MARGIN - 120, "size": 30}}


def _footer_legacy_rule(b, pal):
    b.rect(MARGIN, FOOTER_Y - 26, W - 2 * MARGIN, 1, _ink(pal), 55)
    return {"style": "legacy_rule",
            "org": (MARGIN, FOOTER_Y, 900, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


def _footer_legacy_pill(b, pal):
    b.rect(MARGIN, FOOTER_Y - 32, 8, 8, _accent(pal), 100, radius=0.5)
    b.rect(W - MARGIN - 280, FOOTER_Y - 34, 280, 56, _ink(pal), 12, radius=0.5)
    return {"style": "legacy_pill",
            "org": (MARGIN, FOOTER_Y, 900, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


def _footer_legacy_bracket(b, pal):
    b.rect(MARGIN, FOOTER_Y - 26, 220, 3, _accent(pal), 100)
    b.rect(W - MARGIN - 220, FOOTER_Y - 26, 220, 3, _accent2(pal), 100)
    return {"style": "legacy_bracket",
            "org": (MARGIN, FOOTER_Y, 900, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


def _footer_legacy_minimal(b, pal):
    return {"style": "legacy_minimal",
            "org": (MARGIN, FOOTER_Y, 900, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


# ----------------------------------------------------------------- registry
MASTERS: Dict[str, Dict[str, Any]] = {
    "side_rail": {
        "label": "侧栏", "label_en": "Side Rail", "family": "structural",
        "desc": "左侧大半透明色带 + 柔和球面光晕，内容整体右移，留白干净",
        "bg": _bg_side_rail, "hero": _hero_side_rail,
        "title": _title_side_rail, "footer": _footer_side_rail,
    },
    "top_band": {
        "label": "报头带", "label_en": "Top Band", "family": "structural",
        "desc": "顶部大色带承标题，右侧球面点缀，正文从带下开始",
        "bg": _bg_top_band, "hero": _hero_top_band,
        "title": _title_top_band, "footer": _footer_top_band,
    },
    "bottom_anchor": {
        "label": "底部压舱", "label_en": "Bottom Anchor", "family": "structural",
        "desc": "底部大色台承页脚，球面柔和过渡，内容整体上浮",
        "bg": _bg_bottom_anchor, "hero": _hero_bottom_anchor,
        "title": _title_bottom_anchor, "footer": _footer_bottom_anchor,
    },
    "frame_border": {
        "label": "框选", "label_en": "Frame Border", "family": "structural",
        "desc": "整页大圆角描边框 + 顶部圆角色块，标题嵌在框内",
        "bg": _bg_frame_border, "hero": _hero_frame_border,
        "title": _title_frame_border, "footer": _footer_frame_border,
    },
    "corner_fold": {
        "label": "折角", "label_en": "Corner Fold", "family": "structural",
        "desc": "右上/左下大三角色面咬合，无折线阴影，页脚收成色块",
        "bg": _bg_corner_fold, "hero": _hero_corner_fold,
        "title": _title_corner_fold, "footer": _footer_corner_fold,
    },
    "diagonal_cut": {
        "label": "对角切分", "label_en": "Diagonal Cut", "family": "spatial",
        "desc": "对角两大低透明面 + 中心光晕，标题落在楔形区",
        "bg": _bg_diagonal_cut, "hero": _hero_diagonal_cut,
        "title": _title_diagonal_cut, "footer": _footer_diagonal_cut,
    },
    "dot_grid": {
        "label": "点阵", "label_en": "Dot Grid", "family": "pattern",
        "desc": "疏朗大圆点 + 右上球面，标题下点一组大圆点",
        "bg": _bg_dot_grid, "hero": _hero_dot_grid,
        "title": _title_dot_grid, "footer": _footer_dot_grid,
    },
    "blueprint_grid": {
        "label": "蓝图网格", "label_en": "Blueprint Grid", "family": "pattern",
        "desc": "稀疏大格块 + 右下圆角图签，无密集网格线与刻度",
        "bg": _bg_blueprint_grid, "hero": _hero_blueprint_grid,
        "title": _title_blueprint_grid, "footer": _footer_blueprint_grid,
    },
    "arch_window": {
        "label": "拱窗", "label_en": "Arch Window", "family": "spatial",
        "desc": "右侧大圆角拱面色块 + 光晕，标题区收窄让出窗口",
        "bg": _bg_arch_window, "hero": _hero_arch_window,
        "title": _title_arch_window, "footer": _footer_arch_window,
    },
    "editorial_split": {
        "label": "杂志分栏", "label_en": "Editorial Split", "family": "typographic",
        "desc": "三栏宽色块分隔 + 圆角栏头，页脚按栏右收",
        "bg": _bg_editorial_split, "hero": _hero_editorial_split,
        "title": _title_editorial_split, "footer": _footer_editorial_split,
    },
    "bento_grid": {
        "label": "便当格", "label_en": "Bento Grid", "family": "pattern",
        "desc": "大圆角模块错落排布，中区留白给内容",
        "bg": _bg_bento_grid, "hero": _hero_bento_grid,
        "title": _title_bento_grid, "footer": _footer_bento_grid,
    },
    "ticket_stub": {
        "label": "票根", "label_en": "Ticket Stub", "family": "spatial",
        "desc": "右侧大圆角票根 + 圆孔，页码落在票根口袋里",
        "bg": _bg_ticket_stub, "hero": _hero_ticket_stub,
        "title": _title_ticket_stub, "footer": _footer_ticket_stub,
    },
    "spotlight": {
        "label": "聚光", "label_en": "Spotlight", "family": "spatial",
        "desc": "多层柔和同心光晕，标题居中，页脚居中收束",
        "bg": _bg_spotlight, "hero": _hero_spotlight,
        "title": _title_spotlight, "footer": _footer_spotlight,
    },
    "swiss_rules": {
        "label": "瑞士网格", "label_en": "Swiss Rules", "family": "typographic",
        "desc": "大色块 + 强留白，标题区整体下沉",
        "bg": _bg_swiss_rules, "hero": _hero_swiss_rules,
        "title": _title_swiss_rules, "footer": _footer_swiss_rules,
    },
    "strip_column": {
        "label": "竖条列", "label_en": "Strip Column", "family": "typographic",
        "desc": "一组宽圆角竖条，标题右移，页脚用大圆点",
        "bg": _bg_strip_column, "hero": _hero_strip_column,
        "title": _title_strip_column, "footer": _footer_strip_column,
    },
    "mosaic_blocks": {
        "label": "镶嵌块", "label_en": "Mosaic Blocks", "family": "pattern",
        "desc": "边缘大圆角色块咬合排布，中区留白给内容",
        "bg": _bg_mosaic_blocks, "hero": _hero_mosaic_blocks,
        "title": _title_mosaic_blocks, "footer": _footer_mosaic_blocks,
    },
    "magazine_spread": {
        "label": "杂志跨页", "label_en": "Magazine Spread", "family": "typographic",
        "desc": "顶/底大色带 + 球面，模拟杂志跨页气场",
        "bg": _bg_magazine_spread, "hero": _hero_magazine_spread,
        "title": _title_magazine_spread, "footer": _footer_magazine_spread,
    },
    "card_stack": {
        "label": "卡片叠层", "label_en": "Card Stack", "family": "spatial",
        "desc": "右侧大圆角卡片错位叠压，标题落在色块名牌上",
        "bg": _bg_card_stack, "hero": _hero_card_stack,
        "title": _title_card_stack, "footer": _footer_card_stack,
    },
    "ring_focus": {
        "label": "环形焦点", "label_en": "Ring Focus", "family": "spatial",
        "desc": "同心球面光晕向焦点收束，标题旁留一枚光点",
        "bg": _bg_ring_focus, "hero": _hero_ring_focus,
        "title": _title_ring_focus, "footer": _footer_ring_focus,
    },
    "data_wall": {
        "label": "数据墙", "label_en": "Data Wall", "family": "pattern",
        "desc": "顶部大色块阵 + 底部大色台，标题下压一组圆角色块",
        "bg": _bg_data_wall, "hero": _hero_data_wall,
        "title": _title_data_wall, "footer": _footer_data_wall,
    },
    # ---- legacy：仅服务旧 4 主题的视觉回归，不在模型可选清单里 ----
    "legacy_orbs": {
        "label": "旧版光球", "label_en": "Legacy Orbs", "family": "legacy",
        "desc": "Q151 之前 business_navy 的角部光球 + 左侧竖条标题 + 细线页脚",
        "bg": _bg_legacy_orbs, "hero": _hero_legacy_orbs,
        "title": _title_legacy_bar, "footer": _footer_legacy_rule,
    },
    "legacy_arcs": {
        "label": "旧版圆弧", "label_en": "Legacy Arcs", "family": "legacy",
        "desc": "Q151 之前 creative_amber 的大圆弧 + 顶部色带标题 + 胶囊页码",
        "bg": _bg_legacy_arcs, "hero": _hero_legacy_arcs,
        "title": _title_legacy_band, "footer": _footer_legacy_pill,
    },
    "legacy_grid": {
        "label": "旧版网格", "label_en": "Legacy Grid", "family": "legacy",
        "desc": "Q151 之前 tech_dark 的网格线 + 下划线标题 + 括号页脚",
        "bg": _bg_legacy_grid, "hero": _hero_legacy_grid,
        "title": _title_legacy_underline, "footer": _footer_legacy_bracket,
    },
    "legacy_corner": {
        "label": "旧版折角框", "label_en": "Legacy Corner", "family": "legacy",
        "desc": "Q151 之前 minimal_gray 的直角框 + 描边标题 + 无横线页脚",
        "bg": _bg_legacy_corner, "hero": _hero_legacy_corner,
        "title": _title_legacy_outline, "footer": _footer_legacy_minimal,
    },
}

# Q154：并入 80 个扩展母版，并给全部公开母版打标签。
from .masters_extended import EXTENDED_SPECS as _EXTENDED_SPECS
from .masters_extended import TAGS as _EXTENDED_TAGS
from .masters_extended import SCENARIO_TAGS as _SCENARIO_TAGS

MASTERS.update(_EXTENDED_SPECS)
for _mid, _tags in _EXTENDED_TAGS.items():
    if _mid in MASTERS:
        MASTERS[_mid]["tags"] = list(_tags)

# Q157：并入 20 个图片母版（封面/目录带背景图池，标签一个一个）。
# 图片层由 native.bg() / native._hero_decor 先画（渐变之上、骨架之下），
# 这里只挂 side_rail 同款骨架与 title/footer。
from . import masters_photo as _masters_photo


def _skeleton_rail_bg(b, pal):
    """图片母版的背景装饰：留空。

    图片母版的语言是「纯渐变/全幅图 + 极简文字」，不压侧栏色块——
    半透明竖条在照片上会留硬边接缝，在渐变上会多出孤立的灰色圆角块，
    两者都不够大气。装饰只保留 title 的强调色签与横线（见 _skeleton_title）。
    """
    return


def _skeleton_rail_hero(b, pal):
    """章节/金句/尾页同样留空，图片即装饰。"""
    return


_PHOTO_SPECS = _masters_photo.build_specs(_skeleton_rail_bg, _skeleton_rail_hero)
MASTERS.update(_PHOTO_SPECS)
from .master_bg_assets import register_photo_masters as _reg_photo
_reg_photo({mid: _masters_photo.TAG_BY_PHOTO_MASTER[mid]
            for mid in _PHOTO_SPECS if mid in _masters_photo.TAG_BY_PHOTO_MASTER})

# 对外（模型 prompt / manifest）可选的 100 个母版；legacy_* 不在此列。
PUBLIC_MASTERS: Tuple[str, ...] = tuple(k for k, v in MASTERS.items()
                                        if v["family"] != "legacy")
DEFAULT_MASTER = "side_rail"
FAMILIES: Tuple[str, ...] = ("structural", "pattern", "spatial", "typographic",
                             "extended", "legacy")


def resolve_master(name) -> str:
    """非法/缺失母版降级默认，保证不崩、不空页。"""
    return name if name in MASTERS else DEFAULT_MASTER


def draw_background(backend, master, pal):
    MASTERS[resolve_master(master)]["bg"](backend, pal)


def draw_hero(backend, master, pal):
    MASTERS[resolve_master(master)]["hero"](backend, pal)


# ---------------------------------------------------- Q160 标题区隔线（下划线）
# 内容页标题下方的一条"下划线区隔"：同一份 deck 内形态恒定，换母版即换形态。
# 只依赖 spec 里的 y/size/x/w/align/style，原生端与预览端共用这一份几何，
# 因此两端逐点一致；颜色只用 pal 的 accent/accent2/ink，无任何字面色。
TITLE_RULES: Tuple[str, ...] = ("bar", "bar_split", "hair", "fade", "double")

# 母版 title 样式 → 区隔线形态（呼应各母版的装饰语言）
_RULE_BY_STYLE: Dict[str, Optional[str]] = {
    "rail_tick": "bar_split",       # 侧栏体系：主色短杠 + 副色点题
    "band_inset": "hair",           # 顶部色带：整幅细线收口
    "anchor_flag": "bar",
    "frame_slot": "double",
    "fold_notch": "bar",
    "diagonal_wedge": "fade",       # 斜切：渐隐线接住斜向动势
    "dot_ticks": "bar_split",
    "blueprint_ruler": "hair",
    "arch_portal": "bar",
    "column_kicker": "fade",
    "bento_cell": "bar_split",
    "stub_notches": "bar",
    "spot_center": "hair",          # 居中标题：居中的整幅细线
    "swiss_hair": "hair",
    "strip_scale": "bar_split",
    "mosaic_tile": "double",
    "magazine_kicker": "fade",
    "stack_plaque": "bar",
    "ring_center": "bar_split",
    "wall_bars": "double",
    "extended_tab": "bar",
    # 旧版母版已自带下划线/外框，不再叠加第二条
    "legacy_underline": None,
    "legacy_band": None,
    "legacy_outline": None,
}


def pick_title_rule(spec: Dict[str, Any], override: Optional[str] = None
                    ) -> Optional[str]:
    """按母版 title 样式选区隔线形态；override 为 deck 级显式指定。

    override 取值：TITLE_RULES 之一，或 "none"（显式关闭）。
    返回 None 表示该页不画区隔线。
    """
    if override is not None and str(override).strip():
        val = str(override).strip().lower()
        if val in ("none", "off", "false", "no", "0"):
            return None
        if val in TITLE_RULES:
            return val
        # 非法值：回落到该母版的默认形态，不崩
    style = spec.get("style")
    if style in _RULE_BY_STYLE:
        return _RULE_BY_STYLE[style]
    return "bar"


def _rule_geom(spec: Dict[str, Any], override=None):
    """(variant, y, x, w, centered)；variant 为 None 表示该页不画。"""
    variant = pick_title_rule(spec, override)
    if not variant:
        return None, 0.0, 0.0, 0.0, False
    # 锚在标题框下沿再落 8px：CJK 字形下沿在框内约 1.3em 处，
    # 用框高比用字号稳（各母版 title 框高 80~96，字 52~58，比值固定）。
    y = float(spec.get("y") or 96) + float(spec.get("h") or 84) + 8
    x = float(spec.get("x") or MARGIN)
    w = float(spec.get("w") or (W - 2 * MARGIN))
    return variant, y, x, w, spec.get("align") == "center"


def title_rule_y(spec: Dict[str, Any], override=None) -> Optional[float]:
    """区隔线的 y（供 header 决定导语是否下移）；None 表示不画。"""
    variant, ry, _x, _w, _c = _rule_geom(spec, override)
    return ry if variant else None


def _draw_title_rule(b, spec: Dict[str, Any], pal, override=None) -> Optional[float]:
    """在标题框下沿画区隔线。几何完全由 spec 推导，两端共用。"""
    variant, ry, x, w, center = _rule_geom(spec, override)
    if not variant:
        return None
    # Q161：分割线取"分割线语义色"（默认 = 主色，贴底色时自动加深以保证可见）
    gold = pal.get("t_rule") or _accent(pal)
    accent2 = pal.get("t_rule2") or _accent2(pal)
    ink = _ink(pal)

    if variant == "bar":
        bw = 140.0
        x0 = x + (w - bw) / 2 if center else x
        b.rect(x0, ry, bw, 6, gold, 100)
    elif variant == "bar_split":
        bw, gap = 140.0, 16.0
        total = bw + gap + 44.0
        x0 = x + (w - total) / 2 if center else x
        b.rect(x0, ry, bw, 6, gold, 100)
        b.rect(x0 + bw + gap, ry, 44, 6, accent2, 78)
    elif variant == "hair":
        b.rect(x, ry, w, 1, ink, 26)
        x0 = x + (w - 104) / 2 if center else x
        b.rect(x0, ry - 1.5, 104, 4, gold, 100)
    elif variant == "fade":
        n = 18
        seg = w / n
        for i in range(n):
            # 线性衰减到几乎透明：起笔实、收笔虚，长标题下也不压版面
            a = 62.0 * (1 - i / (n - 1.0)) ** 1.35
            if a >= 1:
                b.rect(x + i * seg, ry, seg + 0.6, 3, gold, round(a))
    elif variant == "double":
        b.rect(x, ry, w, 1, ink, 26)
        b.rect(x, ry + 7, w, 1, ink, 13)
        b.rect(x, ry - 1, 92, 3, gold, 100)
    return ry


class _TitleRecorder:
    """记录母版 title 阶段画出的图元，用来判断"母版自带区隔线"。

    只是个薄代理：几何仍由 masters 原样下发，两种后端都走同一条路径，
    因此原生端与预览端的判断结果必然一致。
    """

    def __init__(self, inner):
        self.inner = inner
        self.boxes = []            # (x1, y1, x2, y2)

    def rect(self, x, y, w, h, *a, **k):
        self.boxes.append((x, y, x + w, y + h))
        return self.inner.rect(x, y, w, h, *a, **k)

    def oval(self, cx, cy, r, *a, **k):
        self.boxes.append((cx - r, cy - r, cx + r, cy + r))
        return self.inner.oval(cx, cy, r, *a, **k)

    def poly(self, points, *a, **k):
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        self.boxes.append((min(xs), min(ys), max(xs), max(ys)))
        return self.inner.poly(points, *a, **k)

    def line(self, x1, y1, x2, y2, *a, **k):
        self.boxes.append((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))
        return self.inner.line(x1, y1, x2, y2, *a, **k)


def _has_own_rule(spec: Dict[str, Any], boxes) -> bool:
    """母版是否已在标题下沿画了一条横向色条（那条本身就是区隔线）。

    只认"长条"：宽 ≥120 且高 ≤44，且纵向落在标题下沿到导语之间、横向落在
    标题列内。左侧方块（rail_tick 的 64×64）、竖条（strip_column）、
    外框（frame_border）都不算，仍由我们补线。
    """
    y0 = float(spec.get("y") or 96)
    y1 = y0 + float(spec.get("h") or 84)
    lead = spec.get("lead") or {}
    ly = float(lead.get("y") or spec.get("content_top") or (y1 + 60))
    tx1 = float(spec.get("x") or MARGIN)
    tx2 = tx1 + float(spec.get("w") or (W - 2 * MARGIN))
    for bx1, by1, bx2, by2 in boxes:
        if (bx2 - bx1) < 120 or (by2 - by1) > 44:
            continue
        if bx2 <= tx1 + 8 or bx1 >= tx2 - 8:
            continue
        cy = (by1 + by2) / 2.0
        if y1 - 24 <= cy <= ly + 12:
            return True
    return False


def draw_title(backend, master, pal):
    rec = _TitleRecorder(backend)
    spec = MASTERS[resolve_master(master)]["title"](rec, pal)
    override = pal.get("title_rule")
    # 显式指定就照办；否则母版自带的横向色条即区隔线，不再叠第二条
    if override is None and _has_own_rule(spec, rec.boxes):
        spec["_rule_y"] = None
        return spec
    spec["_rule_y"] = _draw_title_rule(backend, spec, pal, override)
    return spec


def draw_footer(backend, master, pal):
    return MASTERS[resolve_master(master)]["footer"](backend, pal)


def master_list() -> List[Dict[str, Any]]:
    """给文档/测试用的清单（id + 中文名 + family + 标签 + 一句话说明）。"""
    return [{"id": key, "label": spec["label"], "family": spec["family"],
             "tags": list(spec.get("tags", [])), "desc": spec["desc"]}
            for key, spec in MASTERS.items()]


def all_tags() -> Tuple[str, ...]:
    """全部可用标签（按先出现顺序去重）。"""
    seen: List[str] = []
    for spec in MASTERS.values():
        for tag in spec.get("tags", []):
            if tag not in seen:
                seen.append(tag)
    return tuple(seen)


def masters_by_tag(*tags: str, match: str = "any") -> Tuple[str, ...]:
    """按标签筛选公开母版。match='any' 命中任一标签，'all' 需全部命中。"""
    wanted = [t for t in tags if t]
    if not wanted:
        return PUBLIC_MASTERS
    out = []
    for key in PUBLIC_MASTERS:
        have = MASTERS[key].get("tags", [])
        hit = any(t in have for t in wanted) if match == "any" else all(t in have for t in wanted)
        if hit:
            out.append(key)
    return tuple(out)


def recommend_masters(scenario: str, limit: int = 5) -> Tuple[str, ...]:
    """按 PPT 类型/场景推荐母版，按标签优先级排序。"""
    tags = _SCENARIO_TAGS.get(scenario)
    if not tags:
        tags = tuple(t for t in scenario.replace(",", " ").replace("，", " ").split() if t)
    ranked: List[Tuple[int, str]] = []
    for key in PUBLIC_MASTERS:
        have = MASTERS[key].get("tags", [])
        score = sum((len(tags) - i) for i, t in enumerate(tags) if t in have)
        if score:
            ranked.append((score, key))
    ranked.sort(key=lambda kv: (-kv[0], PUBLIC_MASTERS.index(kv[1])))
    return tuple(k for _, k in ranked[:limit])
