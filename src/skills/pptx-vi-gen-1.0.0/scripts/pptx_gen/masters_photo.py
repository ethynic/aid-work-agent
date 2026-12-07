"""Q157 图片母版：封面/目录页带全幅背景图（20 个，按标签一个一个）。

每个母版 = 「photo_ + 标签拼音」。页面骨架沿用 side_rail 的**标题/页脚几何**
（title/footer 返回值与其逐点一致），但 bg/hero 不画任何侧栏色块——
Q162 起 side_rail 也去掉了左侧竖条，图片母版与几何母版一样是
「纯渐变/全幅图 + 左侧大留白」。bg/hero 只增加一层全幅背景图 + 自适应明暗遮罩：

- 原生端：图片置于渐变之上、装饰之下；遮罩用 pal 的 bg 色按图片亮度
  动态算 alpha（图片越亮遮罩越重），保证任意配色下文字对比充足。
- 预览端：同一遮罩公式，Pillow 合成，与原生观感对齐。

图片来源由 master_bg_assets.pick_bg_image 决定（确定性）；
页面可显式传 ``bg_image`` 或 ``bg_image_tag`` 覆盖。
"""
from typing import Any, Callable, Dict, Tuple

from .master_bg_assets import PHOTO_TAGS, TAG_PROMPTS

W, H = 1920, 1080
MARGIN = 120
FOOTER_Y = 1000

# 标签 → 拼音母版名
_TAG_PINYIN = {
    "商务": "business", "融资路演": "pitch", "产品发布": "launch",
    "科技": "tech", "数据汇报": "data", "品牌营销": "brand",
    "教育培训": "edu", "医疗健康": "health", "设计创意": "design",
    "制造工程": "industry", "政务公文": "gov", "活动演出": "show",
    "战略愿景": "vision", "金融投资": "finance", "文旅出行": "travel",
    "环保农业": "eco", "体育运动": "sport", "美食生活": "food",
    "地产建筑": "realestate", "法律咨询": "legal",
}

PHOTO_MASTER_BY_TAG: Dict[str, str] = {
    tag: "photo_" + py for tag, py in _TAG_PINYIN.items()}
TAG_BY_PHOTO_MASTER: Dict[str, str] = {
    v: k for k, v in PHOTO_MASTER_BY_TAG.items()}

# 浅色图片池（实测平均亮度 > 0.7）：这些标签的背景图以浅色调为主，
# 配深色 theme 时白字会被浅图淹没。pipeline 在用户未显式指定 theme 时
# 按此表自动改用浅底 theme（minimal_gray：浅底深字），保证文字可读。
LIGHT_TAGS: Tuple[str, ...] = (
    "品牌营销", "教育培训", "医疗健康", "设计创意", "文旅出行", "环保农业", "美食生活",
)
LIGHT_PHOTO_MASTERS: frozenset = frozenset(
    PHOTO_MASTER_BY_TAG[t] for t in LIGHT_TAGS)
DEFAULT_LIGHT_THEME = "minimal_gray"


def default_theme_for(master: str) -> str:
    """图片母版的推荐 theme：浅色图池 → minimal_gray，其余 → None（沿用默认）。"""
    if master in LIGHT_PHOTO_MASTERS:
        return DEFAULT_LIGHT_THEME
    return ""


# 会铺全幅背景图的页面角色：这些页面上不能再压侧栏色块，
# 否则半透明色块在照片上留硬边接缝（看起来像一道脏阴影）。
PHOTO_ROLES: Tuple[str, ...] = ("cover", "toc", "quote", "section", "end")


def on_photo_page(pal: Dict[str, Any]) -> bool:
    """当前页是否会铺全幅背景图（据此关闭侧栏骨架装饰）。"""
    ctx = pal.get("_photo_ctx") or {}
    return ctx.get("role") in PHOTO_ROLES


# ------------------------------------------------------------------ 遮罩
def overlay_alpha_for(img_brightness: float, dark_bg: bool) -> int:
    """按图片亮度算遮罩 alpha（0~100）。

    img_brightness: 0~1（1 为全白）。dark_bg=True 表示 deck 是深底。
    """
    if dark_bg:
        # 深底：亮图压 62，暗图压 34，线性过渡
        return int(34 + 28 * max(0.0, min(1.0, img_brightness)))
    # 浅底：暗图压 60，亮图压 42（下限从 30 提高，保证浅图上文字可读）
    return int(60 - 18 * max(0.0, min(1.0, img_brightness)))


# ------------------------------------------------------- 骨架（对齐 side_rail）
# Q162：左侧 168/300 宽的半透明色带在渐变上会变成一块发灰的"遮罩"，
# 与背景之间留一道硬边；用户在 side_rail 上已明确要求去掉。图片母版同步
# 留空，避免这条竖条从任何一个入口再长回来（曾因这里没清而"复发"）。
def _skeleton_bg(b, pal):
    return


def _skeleton_hero(b, pal):
    return


def _skeleton_title(b, pal):
    b.rect(120, 100, 64, 64, pal["accent"], 100, radius=0.24)
    return {"x": 248, "y": 96, "w": W - 248 - MARGIN, "h": 84, "size": 56,
            "align": "left", "style": "rail_tick", "content_top": 208,
            "lead": {"x": 248, "y": 190, "w": W - 248 - MARGIN - 80, "size": 30}}


def _skeleton_footer(b, pal):
    # 图片母版不留左下角色块：保持"图片即装饰"的极简观感
    return {"style": "rail_block",
            "org": (MARGIN, FOOTER_Y, 820, 40, "left"),
            "page": (W - MARGIN - 220, FOOTER_Y, 220, 40, "right")}


# ------------------------------------------------------------------ 构建
def build_specs(skeleton_bg: Callable, skeleton_hero: Callable) -> Dict[str, Dict[str, Any]]:
    """生成 20 个图片母版注册项。

    骨架与 side_rail 逐点一致（由 masters.py 注入）；背景图与遮罩层不在
    本模块画——原生端在 native.bg()/native._hero_decor 里先行绘制，
    预览端在 dark_theme 的 photo 处理里合成，保证图片永远在骨架之下。
    """
    out: Dict[str, Dict[str, Any]] = {}
    for tag in PHOTO_TAGS:
        mid = PHOTO_MASTER_BY_TAG[tag]
        out[mid] = {
            "label": f"图景·{tag}",
            "label_en": f"Photo {tag}",
            "family": "photo",
            "tags": ["封面图", "目录图", tag, "商务" if tag in
                     ("商务", "金融投资", "法律咨询", "政务公文", "地产建筑")
                     else "场景"],
            "desc": f"{tag}标签背景图池（5 张），封面/目录/章节/金句/尾页全幅图 + 自适应遮罩，正文纯渐变，不画侧栏色块",
            "bg": skeleton_bg, "hero": skeleton_hero,
            "title": _skeleton_title, "footer": _skeleton_footer,
        }
    return out


def photo_catalog_rows() -> Tuple[Tuple[str, str, str], ...]:
    """(master, 标签, 图片池画像) 给文档目录用。"""
    return tuple((PHOTO_MASTER_BY_TAG[t], t, TAG_PROMPTS[t])
                 for t in PHOTO_TAGS)
