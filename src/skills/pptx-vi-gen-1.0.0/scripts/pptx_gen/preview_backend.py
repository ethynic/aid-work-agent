"""Q152 Pillow 预览后端：把同一个 masters.py 几何画到 Pillow Canvas。

本模块只是绘制后端（rect/oval/poly/line → Pillow 圆角矩形/椭圆/多边形/线段），
**不含任何母版几何定义**——几何只有 masters.py 一份，所以预览与原生 deck
不可能漂移。alpha 入参是百分比 0~100，这里换算成 Pillow 的 0~255。
"""
from .render import _rgba


def _alpha255(alpha):
    if alpha is None:
        return 255
    return max(0, min(255, int(round(float(alpha) * 2.55))))


class PillowBackend(object):
    """adapter：masters.Backend -> render.Canvas（直接走 Canvas.d）"""

    def __init__(self, canvas):
        self.c = canvas

    # ---- 4 个母版原语 ----
    def rect(self, x, y, w, h, fill, alpha=100, line=None, line_alpha=100,
             line_w=1.0, radius=None):
        if w < 0:
            x, w = x + w, -w
        if h < 0:
            y, h = y + h, -h
        box = [x, y, x + w, y + h]
        rad = 0
        if radius:
            rad = min(int(round(float(radius) * min(w, h))), int(min(w, h) // 2))
        self.c.d.rounded_rectangle(
            box, radius=max(0, rad),
            fill=(_rgba(fill, _alpha255(alpha)) if fill else None),
            outline=(_rgba(line, _alpha255(line_alpha)) if line else None),
            width=max(1, int(round(line_w))) if line else 1)
        return None

    def oval(self, cx, cy, r, fill, alpha=100):
        self.c.d.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=_rgba(fill, _alpha255(alpha)))
        return None

    def poly(self, points, fill, alpha=100, line=None, line_alpha=100,
             line_w=1.0):
        pts = [(float(p[0]), float(p[1])) for p in points]
        self.c.d.polygon(pts,
                         fill=(_rgba(fill, _alpha255(alpha)) if fill else None),
                         outline=(_rgba(line, _alpha255(line_alpha)) if line
                                  else None),
                         width=max(1, int(round(line_w))) if line else 1)
        return None

    def line(self, x1, y1, x2, y2, fill, alpha=100, width=1.0):
        self.c.d.line([(x1, y1), (x2, y2)],
                      fill=_rgba(fill, _alpha255(alpha)),
                      width=max(1, int(round(width))))
        return None


def backend_for(canvas):
    return PillowBackend(canvas)
