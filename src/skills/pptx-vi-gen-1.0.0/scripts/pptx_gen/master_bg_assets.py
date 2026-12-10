"""Q157 图片母版资产层：封面/目录页背景图池 + 选图逻辑。

资产目录约定：``assets/master_bg/<标签>/<1-5>.jpg``。
每个标签 5 张抽象质感背景图（ImageGen 生成、统一后处理压暗 + 降饱和），
尺寸统一为 1536x1024，出片时按页面语义确定性选图。

选图规则（确定性，可复现）：
1. 页面 ``bg_image`` 显式路径 → 直接用（绝对或相对 content 基目录）。
2. 页面 ``bg_image_tag`` 指定标签 → 从该标签池按 seed 选。
3. 都没有 → 按 ``bg_image_key``（默认 ``master:标签``）字符串 hash 选，
   同一母版 + 同一标题稳定命中同一张，且整份 deck 各页尽量分散。
"""
import hashlib
import os
from typing import Dict, List, Optional, Tuple

# 20 个图片母版对应的标签池；与 masters_extended 的场景标签对齐
PHOTO_TAGS: Tuple[str, ...] = (
    "商务", "融资路演", "产品发布", "科技", "数据汇报",
    "品牌营销", "教育培训", "医疗健康", "设计创意", "制造工程",
    "政务公文", "活动演出", "战略愿景", "金融投资", "文旅出行",
    "环保农业", "体育运动", "美食生活", "地产建筑", "法律咨询",
)

# 每个标签的关键词画像（生成 prompt 与文档描述共用）
TAG_PROMPTS: Dict[str, str] = {
    "商务": "deep navy blue abstract background, soft golden light bokeh, smooth flowing gradient waves, subtle geometric shapes, premium corporate feel, dark elegant, no text",
    "融资路演": "dark stage spotlight abstract background, dramatic amber light beams on deep charcoal, soft glow particles, premium pitch atmosphere, no text",
    "产品发布": "futuristic product launch abstract background, glowing cyan light streaks on dark gradient, floating soft orbs, sleek premium tech event feel, no text",
    "科技": "deep blue-black abstract tech background, glowing circuit-like light traces, soft data particle bokeh, futuristic calm, no text",
    "数据汇报": "dark abstract data visualization background, soft glowing bars and dots pattern, blue and gold gradient light, clean corporate analytics mood, no text",
    "品牌营销": "warm cream abstract background, soft orange gradient blobs, playful rounded shapes, modern brand mood, bright and friendly, no text",
    "教育培训": "soft light blue abstract background, gentle floating rounded shapes, open book like soft light forms, calm learning mood, no text",
    "医疗健康": "clean white-blue abstract background, soft cross-like light glow, gentle circles, fresh healing atmosphere, no text",
    "设计创意": "off-white abstract background, elegant purple gradient brush strokes, artistic soft shapes, gallery minimal mood, no text",
    "制造工程": "dark steel abstract background, amber industrial light accents, soft gear-like geometric silhouettes, solid engineering mood, no text",
    "政务公文": "deep red-gold abstract background, solemn soft light rays, dignified geometric arch shapes, formal official mood, no text",
    "活动演出": "dark violet abstract background, dynamic stage light bursts, soft confetti bokeh, festive celebration energy, no text",
    "战略愿景": "deep indigo abstract background, radiant horizon glow, ascending soft light arcs, visionary summit mood, no text",
    "金融投资": "dark green-gold abstract background, rising soft chart-like light curves, premium wealth mood, no text",
    "文旅出行": "soft sunrise gradient abstract background, layered mountain-like soft silhouettes, warm travel mood, no text",
    "环保农业": "fresh green abstract background, soft leaf-like light shapes, natural sunlight gradient, sustainable mood, no text",
    "体育运动": "energetic dark abstract background, dynamic diagonal light streaks, stadium glow mood, no text",
    "美食生活": "warm caramel abstract background, soft rounded food-like shapes, cozy appetizing light, no text",
    "地产建筑": "dusk blue-gold abstract background, architectural geometric light frames, premium skyline mood, no text",
    "法律咨询": "deep slate abstract background, balanced golden vertical light panels, trustworthy formal mood, no text",
}

MASTER_BY_TAG: Dict[str, str] = {}
TAG_BY_MASTER: Dict[str, str] = {}


def register_photo_masters(masters_spec: Dict[str, dict]) -> None:
    """把 PHOTO_MASTERS 注册表（masters_photo.py 构建后传入）与标签互查表接上。"""
    for mid, tag in masters_spec.items():
        MASTER_BY_TAG[tag] = mid
        TAG_BY_MASTER[mid] = tag


def bg_dir(base_dir: Optional[str] = None) -> str:
    """图片池根目录（assets/master_bg）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, os.pardir, "assets", "master_bg"))


def pool_for(tag: str, base_dir: Optional[str] = None) -> List[str]:
    """某标签的图片池（按 1..5 顺序，仅返回存在的文件）。"""
    root = bg_dir()
    out: List[str] = []
    for k in range(1, 6):
        for ext in (".jpg", ".png"):
            p = os.path.join(root, tag, "%d%s" % (k, ext))
            if os.path.exists(p):
                out.append(p)
                break
    return out


def pick_bg_image(page: dict, master: str, index: int,
                  base_dir: Optional[str] = None) -> Optional[str]:
    """确定性选一张封面/目录背景图；池空或显式路径不存在时返回 None。"""
    # 1) 显式路径优先（支持相对 content 目录）
    ref = page.get("bg_image")
    if ref:
        p = ref if os.path.isabs(ref) else os.path.join(base_dir or os.getcwd(), ref)
        if os.path.exists(p):
            return p
        return None
    # 2) 标签池确定性选图
    tag = page.get("bg_image_tag") or TAG_BY_MASTER.get(master)
    if not tag:
        return None
    pool = pool_for(tag)
    if not pool:
        return None
    key = "%s|%s|%s" % (master, page.get("title", ""), index)
    digest = hashlib.md5(key.encode("utf-8")).hexdigest()
    # hash 位 + index 混入：同 deck 内相邻页尽量落到不同图（步长 1 而非 3）
    slot = int(digest[:8], 16) % len(pool)
    if index and len(pool) > 1:
        slot = (slot + index) % len(pool)
    return pool[slot]
