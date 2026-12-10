#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate a pptx-vi-gen content.json before handing it off for rendering.

Usage:
    python validate_content.py <content.json> [--no-template]

Exit code 0 = valid (warnings allowed), 1 = invalid, 2 = bad arguments.

容量上限表来源（与我方 pptx-vi-gen 渲染器对齐）：
- 硬截断上限取自 native.py 渲染函数的 `[:N]` 切片——超限条目被静默丢弃且不报错；
- 建议上限取自 variant_catalog.py 的 n_seg 区间——不截断但超了会拥挤。
process.loop 目录标 (3,6) 但渲染器 steps[:5]，以渲染器实测为准。
"""
from __future__ import annotations

import argparse
import json
import sys

ROLES = {
    "cover", "toc", "section", "bullets", "stats", "twocol", "image",
    "table", "image_text", "image_grid", "timeline", "process", "quote", "end",
}

VARIANTS = {
    "bullets": {"stack", "cards", "image_text", "image_grid", "icon_grid",
                "pyramid", "icon_rows", "icon_cols", "icon_tiles", "tiles",
                "ladder", "hex6"},
    "stats": {"cards", "compare", "hero_number", "dashboard", "icon_cards", "strip"},
    "twocol": {"cards", "stack", "versus"},
    "image_text": {"side", "overlay", "split_2_1"},
    "image_grid": {"grid", "mosaic", "film_strip"},
    "timeline": {"axis", "cards", "roadmap", "dense"},
    "process": {"cards", "rail", "funnel", "loop", "chevron", "grid"},
    "quote": {"callout", "banner", "sidebar"},
    "table": {"zebra", "matrix", "ledger"},
}

# (role, variant 或 None=全变体) -> (字段路径, 硬上限截断, 建议上限)
# 字段路径: "items" / "stats" / "steps" / "points" / "images" / "left+right" / "head_rows"
# 硬上限为 None 表示渲染器不截断，仅按建议上限给 WARN。
CAPACITY = {
    ("bullets", "stack"): ("items", None, 6),
    ("bullets", "cards"): ("items", 4, 4),
    ("bullets", "image_text"): ("points", 4, 4),
    ("bullets", "image_grid"): ("points", 4, 4),
    ("bullets", "icon_grid"): ("items", 4, 4),
    ("bullets", "pyramid"): ("items", 4, 4),
    ("bullets", "icon_rows"): ("items", None, 7),
    ("bullets", "icon_cols"): ("items", 5, 5),
    ("bullets", "icon_tiles"): ("items", None, 7),
    ("bullets", "tiles"): ("items", None, 7),
    ("bullets", "ladder"): ("items", 5, 5),
    ("bullets", "hex6"): ("items", None, 6),
    ("bullets", None): ("items", None, 6),
    ("stats", "cards"): ("stats", None, 4),
    ("stats", "compare"): ("stats", None, 6),
    ("stats", "hero_number"): ("stats", None, 4),
    ("stats", "dashboard"): ("stats", 4, 4),
    ("stats", "icon_cards"): ("stats", 4, 4),
    ("stats", "strip"): ("stats", 6, 6),
    ("stats", None): ("stats", None, 4),
    ("twocol", "cards"): ("left+right", None, 4),
    ("twocol", "stack"): ("left+right", 4, 4),
    ("twocol", "versus"): ("left+right", 4, 4),
    ("twocol", None): ("left+right", None, 4),
    ("image_text", "side"): ("points", None, 4),
    ("image_text", "overlay"): ("points", 4, 4),
    ("image_text", "split_2_1"): ("points", None, 3),
    ("image_text", None): ("points", None, 4),
    ("timeline", "axis"): ("items", None, 5),
    ("timeline", "cards"): ("items", None, 4),
    ("timeline", "roadmap"): ("items", None, 4),
    ("timeline", "dense"): ("items", 7, 7),
    ("timeline", None): ("items", None, 5),
    ("process", "cards"): ("steps", None, 4),
    ("process", "rail"): ("steps", None, 5),
    ("process", "funnel"): ("steps", 5, 5),
    ("process", "loop"): ("steps", 5, 5),
    ("process", "chevron"): ("steps", 6, 6),
    ("process", "grid"): ("steps", 6, 6),
    ("process", None): ("steps", None, 5),
    ("toc", None): ("items", None, 6),
}

# image_grid 各变体的图片张数硬约束（渲染器/生成器均按此校验）
IMAGE_GRID_COUNT = {"grid": (2, 4), "mosaic": (3, 3), "film_strip": (3, 3)}

REQUIRED_FIELDS = {
    "cover": ["title"],
    "toc": ["items"],
    "section": ["title"],
    "bullets": ["title", "items"],
    "stats": ["title", "stats"],
    "twocol": ["title", "left", "right"],
    "image": ["title"],
    "table": ["title", "head", "rows"],
    "image_text": ["title"],
    "image_grid": ["title", "images"],
    "timeline": ["title", "items"],
    "process": ["title", "steps"],
    "quote": ["quote"],
    "end": [],
}


class Report:
    def __init__(self):
        self.errors: list[str] = []
        self.warns: list[str] = []

    def error(self, msg: str):
        self.errors.append(msg)

    def warn(self, msg: str):
        self.warns.append(msg)


def _count_items(page: dict, field: str) -> int:
    if field == "left+right":
        left = page.get("left") or {}
        right = page.get("right") or {}
        li = left.get("items") if isinstance(left, dict) else None
        ri = right.get("items") if isinstance(right, dict) else None
        return max(
            len(li) if isinstance(li, list) else 0,
            len(ri) if isinstance(ri, list) else 0,
        )
    if field == "points":
        # bullets.image_text / image_text 的要点可能叫 points 或 items
        for key in ("points", "items"):
            v = page.get(key)
            if isinstance(v, list):
                return len(v)
        return 0
    v = page.get(field)
    return len(v) if isinstance(v, list) else 0


def check_page(page: dict, idx: int, rep: Report) -> None:
    where = f"slides[{idx}]"
    if not isinstance(page, dict):
        rep.error(f"{where}: 页必须是对象，实际 {type(page).__name__}")
        return
    role = page.get("role")
    if role not in ROLES:
        rep.error(f"{where}: 非法 role={role!r}（合法：{sorted(ROLES)}）")
        return
    where = f"slides[{idx}]({role})"

    # 必填字段
    for field in REQUIRED_FIELDS[role]:
        v = page.get(field)
        if v is None or (isinstance(v, str) and not v.strip()):
            rep.error(f"{where}: 缺必填字段 {field}")
        elif isinstance(v, list) and not v:
            rep.error(f"{where}: 必填字段 {field} 是空列表")

    # variant 合法性
    variant = page.get("variant")
    if variant is not None:
        if not isinstance(variant, str) or variant not in VARIANTS.get(role, set()):
            rep.error(
                f"{where}: 非法 variant={variant!r}"
                f"（{role} 合法：{sorted(VARIANTS.get(role, set()))}）"
            )
            variant = None

    # quote 用 quote 字段作正文（渲染器不认 title）
    if role == "quote" and page.get("title") and not page.get("quote"):
        rep.error(f"{where}: quote 页正文必须写在 `quote` 字段，不是 `title`")

    # 容量核对
    hard_key = (role, variant)
    soft_key = (role, None)
    field_path, hard, soft = CAPACITY.get(hard_key, CAPACITY.get(soft_key, (None, None, None)))
    if field_path:
        n = _count_items(page, field_path)
        if hard is not None and n > hard:
            rep.error(
                f"{where}: {field_path} 共 {n} 条，超过 {role}.{variant or '默认'} "
                f"硬上限 {hard}——渲染器会静默截断丢失内容。拆页 / 换 bullets.stack / 合并条目"
            )
        elif soft is not None and n > soft:
            rep.warn(
                f"{where}: {field_path} 共 {n} 条，超过建议上限 {soft}"
                f"（不截断但页面拥挤）"
            )

    # image_grid 张数硬约束
    if role == "image_grid":
        images = page.get("images")
        n = len(images) if isinstance(images, list) else 0
        lo, hi = IMAGE_GRID_COUNT.get(variant or "grid", (2, 4))
        if n and not (lo <= n <= hi):
            rep.error(
                f"{where}: images 共 {n} 张，{role}.{variant or 'grid'} 要求 {lo}~{hi} 张"
            )

    # 占位空串
    for key, v in page.items():
        if isinstance(v, str) and v.strip() == "" and key != "variant":
            rep.warn(f"{where}: 字段 {key} 是空字符串占位，应直接省略该字段")

    # stats 口径提示
    if role == "stats":
        for i, s in enumerate(page.get("stats") or []):
            if isinstance(s, dict) and s.get("num") is not None and not s.get("desc"):
                rep.warn(f"{where}: stats[{i}] 缺 desc（建议交代口径/时间/来源）")


def validate(content: dict, no_template: bool, rep: Report) -> None:
    slides = content.get("slides")
    if not isinstance(slides, list) or not slides:
        rep.error("顶层缺少非空 slides 列表")
        return
    for i, page in enumerate(slides):
        check_page(page, i, rep)

    # 无模板时的视觉三件套
    visual = [k for k in ("theme", "master", "colors") if not content.get(k)]
    if visual:
        msg = f"顶层缺少 {', '.join(visual)}（无模板时三项是唯一视觉来源，缺失会降级默认视觉）"
        if no_template:
            rep.error(msg)
        else:
            rep.warn(msg + "；若出片传 --template 可忽略")


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate pptx-vi-gen content.json")
    ap.add_argument("content", help="content.json 路径")
    ap.add_argument("--no-template", action="store_true",
                    help="本次走无模板路径：theme/master/colors 缺失按 ERROR 处理")
    args = ap.parse_args()

    try:
        with open(args.content, encoding="utf-8") as f:
            content = json.load(f)
    except OSError as e:
        print(f"ERROR: 无法读取 {args.content}: {e}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"ERROR: JSON 解析失败: {e}", file=sys.stderr)
        return 1

    if not isinstance(content, dict):
        print("ERROR: 顶层必须是 JSON 对象", file=sys.stderr)
        return 1

    rep = Report()
    validate(content, args.no_template, rep)

    for w in rep.warns:
        print(f"WARN: {w}")
    for e in rep.errors:
        print(f"ERROR: {e}")
    total = len(rep.errors)
    print(f"{'PASS' if total == 0 else 'FAIL'}: {total} error(s), {len(rep.warns)} warning(s)")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
