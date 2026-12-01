"""Surgical edits for already-generated decks.

edit_deck(pptx_path, edit_spec, out_path) applies sequential edits to a new
copy of an existing .pptx. Untouched slides retain their content and formatting.

edit_spec:
    {
      "palette": {"gold": "...", "top": "...", "bottom": "..."},   # optional
      "ops": [
        {"op": "replace_text", "find": "1,897", "replace": "1,999",
         "scope": 6},                                   # 1-based page or "deck"
        {"op": "set_text", "slide": 1, "match": "成交额分析",
         "text": "成交额复盘"},
        {"op": "add_slide", "after": 5, "role": "bullets",
         "page": {"title": "...", "lead": "...",
                  "items": [{"h": "...", "d": "..."}]}},
        {"op": "replace_slide", "slide": 5, "role": "twocol",
         "page": {"title": "...", "left": {...}, "right": {...}}},
        {"op": "delete_slide", "slide": 8},
        {"op": "move_slide", "slide": 8, "to": 3},
        {"op": "recolor", "accent": "#E4572E"}          # or "map": {old: new}
      ]
    }

replace_text / set_text / delete / move / recolor also work on arbitrary
(non-skill) pptx files; add_slide / replace_slide render with the skill's
native layout and palette. Footer page numbers refresh automatically after
structural ops.
"""
import copy
import os
import re
from collections import Counter
from zipfile import ZipFile

from pptx import Presentation
from pptx.oxml.ns import qn

from .content_filler import normalize_legacy_opacity
from .fonts import embed_fonts, remap_presentation
from .native import EMU_PX, _hex, add_page_slide

# colors that are never the "accent" when sniffing a deck's palette
_NON_ACCENT = {"FFFFFF", "E8F0F8", "A9C2DA", "0A1E33", "CDDCEF", "5A6B7E",
               "14395F", "FFB545", "35B8D9", "000000"}

_PAGENO_RE = re.compile(r"^\d{1,2}\s*/\s*\d{1,2}$")


# ---------------------------------------------------------------- helpers
def _frame_text(tf):
    return "\n".join(p.text for p in tf.paragraphs)


def _set_para_text(p, s):
    if p.runs:
        p.runs[0].text = s
        for r in p.runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        p.add_run().text = s


def _set_frame_text(tf, text):
    """Replace a text frame's content, keeping the first run's formatting."""
    lines = str(text).split("\n")
    while len(tf.paragraphs) < len(lines):
        last = tf.paragraphs[-1]._p
        last.addnext(copy.deepcopy(last))
    for i, p in enumerate(tf.paragraphs):
        if i < len(lines):
            _set_para_text(p, lines[i])
        else:
            p._p.getparent().remove(p._p)


def _replace_in_frame(tf, find, repl):
    hits = 0
    for p in tf.paragraphs:
        runs = p.runs
        if not runs:
            continue
        original = "".join(r.text for r in runs)
        n = original.count(find)
        if not n:
            continue
        hits += n
        in_run = sum(r.text.count(find) for r in runs)
        if in_run == n:
            # 所有命中都完整落在单个 run 内，逐 run 替换（保留各 run 格式）
            for r in runs:
                r.text = r.text.replace(find, repl)
        else:
            # 存在跨 run 边界的命中 -> 合并整段替换（保留首 run 格式）。
            # 判定必须用替换前的原始文本，否则 repl 含 find 时会误判残留导致二次替换
            runs[0].text = original.replace(find, repl)
            for r in runs[1:]:
                r.text = ""
    return hits


class EditOperationError(ValueError):
    """A validation error whose message is safe to display."""


def _slide_index(prs, value):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= len(prs.slides):
        raise EditOperationError("页码超出当前文稿范围")
    return value - 1


def _resolve_slides(prs, scope):
    if scope in (None, "deck", "all"):
        return list(enumerate(prs.slides))
    index = _slide_index(prs, scope)
    return [(index, prs.slides[index])]


def _resolve_image(page, base_dir):
    ref = page.get("image")
    if not ref:
        return None
    p = ref if os.path.isabs(ref) else os.path.join(base_dir, ref)
    return p if os.path.exists(p) else None


def _move(prs, from0, to0):
    lst = prs.slides._sldIdLst
    el = list(lst)[from0]
    lst.remove(el)
    lst.insert(to0, el)


def _delete_at(prs, idx0):
    lst = prs.slides._sldIdLst
    el = list(lst)[idx0]
    prs.part.drop_rel(el.get(qn("r:id")))
    lst.remove(el)


def _is_pageno(sh):
    """Named footer page-number box, or a legacy one found heuristically
    (right-bottom corner + 'NN / NN' text) so pre-naming decks also refresh."""
    if not sh.has_text_frame:
        return False
    if sh.name == "pptxgen_pageno":
        return True
    if not _PAGENO_RE.match(sh.text_frame.text.strip()):
        return False
    x = (sh.left or 0) / EMU_PX
    y = (sh.top or 0) / EMU_PX
    return 1400 < x < 1800 and 950 < y < 1050


def _refresh_page_numbers(prs):
    n = len(prs.slides._sldIdLst)
    for i, slide in enumerate(prs.slides, 1):
        for sh in slide.shapes:
            if _is_pageno(sh):
                sh.name = "pptxgen_pageno"     # tag legacy decks too
                _set_frame_text(sh.text_frame, f"{i:02d} / {n:02d}")


def derive_palette(prs):
    """Best-effort palette read-back: gradient stops + accent sniff."""
    pal = {"gold": "FFB545", "top": "14395F", "bottom": "0A1E33"}
    try:
        s1 = prs.slides[0]
        for sh in s1.shapes:
            grad = sh._element.spPr.find(qn("a:gradFill"))
            if grad is not None:
                gs = grad.find(qn("a:gsLst")).findall(qn("a:gs"))
                cols = [g.find(qn("a:srgbClr")).get("val").upper() for g in gs]
                if len(cols) >= 2:
                    pal["top"], pal["bottom"] = cols[0], cols[-1]
                break
        cnt = Counter()
        for sh in s1.shapes:
            for clr in sh._element.iter(qn("a:srgbClr")):
                v = (clr.get("val") or "").upper()
                if v and v not in _NON_ACCENT:
                    cnt[v] += 1
        if cnt:
            pal["gold"] = cnt.most_common(1)[0][0]
    except Exception:
        pass
    return pal


# ------------------------------------------------------------------- ops
def _op_replace_text(prs, op):
    find, repl = op.get("find"), op.get("replace")
    if not isinstance(find, str) or not find or not isinstance(repl, str):
        raise EditOperationError("find 必须是非空文本，replace 必须是文本")
    hits = 0
    for _, slide in _resolve_slides(prs, op.get("scope", "deck")):
        for sh in slide.shapes:
            if sh.has_text_frame and find in _frame_text(sh.text_frame):
                hits += _replace_in_frame(sh.text_frame, find, repl)
    return hits


def _op_set_text(prs, op):
    slide = prs.slides[_slide_index(prs, op.get("slide"))]
    if not isinstance(op.get("text"), str):
        raise EditOperationError("text 必须是文本")
    target = None
    if "shape" in op:
        frames = [sh for sh in slide.shapes if sh.has_text_frame]
        shape = op["shape"]
        if not isinstance(shape, int) or isinstance(shape, bool) or not 0 <= shape < len(frames):
            raise EditOperationError("shape 超出当前页文本对象范围")
        target = frames[shape]
    else:
        match = op.get("match")
        if not isinstance(match, str) or not match:
            raise EditOperationError("请提供非空 match 或 shape 索引")
        for sh in slide.shapes:
            if sh.has_text_frame and match in _frame_text(sh.text_frame):
                target = sh
                break
    if target is None:
        return 0
    _set_frame_text(target.text_frame, op["text"])
    # new text may be longer than the old one: enable wrap + shrink-to-fit
    # so it can never spill out of the shape / page
    from .content_filler import _safe_text
    _safe_text(target.text_frame)
    return 1


def _op_add_slide(prs, op, pal, base_dir):
    after = op.get("after", len(prs.slides))
    if not isinstance(after, int) or isinstance(after, bool) or not 0 <= after <= len(prs.slides):
        raise EditOperationError("插入位置超出当前文稿范围")
    page = op["page"]
    add_page_slide(prs, page, pal, _resolve_image(page, base_dir))
    _move(prs, len(prs.slides) - 1, after)


def _op_replace_slide(prs, op, pal, base_dir):
    old = _slide_index(prs, op.get("slide"))
    page = op["page"]
    add_page_slide(prs, page, pal, _resolve_image(page, base_dir))
    _move(prs, len(prs.slides) - 1, old)
    _delete_at(prs, old + 1)


def _op_recolor(prs, op, pal_now):
    colors = op.get("map") or {}
    if not isinstance(colors, dict):
        raise EditOperationError("map 必须由颜色映射组成")

    def color(value):
        if not isinstance(value, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
            raise EditOperationError("颜色必须为六位十六进制 HEX")
        return value.lstrip("#").upper()

    mapping = {color(k): color(v) for k, v in colors.items()}
    if not mapping:
        if op.get("accent"):
            mapping[pal_now["gold"]] = color(op["accent"])
        if op.get("brand"):
            mapping[pal_now["top"]] = color(op["brand"])
        if op.get("dark"):
            mapping[pal_now["bottom"]] = color(op["dark"])
    if not mapping:
        return 0
    n = 0
    for slide in prs.slides:
        for clr in slide._element.iter(qn("a:srgbClr")):
            v = (clr.get("val") or "").upper()
            if v in mapping:
                clr.set("val", mapping[v])
                n += 1
    return n


# ---------------------------------------------------------------- pipeline
EDIT_OPERATIONS = ("replace_text", "set_text", "add_slide", "replace_slide",
                   "delete_slide", "move_slide", "recolor")


def edit_deck(pptx_path, edit_spec, out_path, palette=None, remap_fonts=True):
    """Apply sequential edits to a new file and report each operation."""
    if os.path.abspath(out_path) == os.path.abspath(pptx_path):
        raise ValueError("edit output must differ from its source")
    prs = Presentation(pptx_path)
    base_dir = os.path.dirname(os.path.abspath(pptx_path))
    pal = dict(palette or derive_palette(prs))
    for k, v in (edit_spec.get("palette") or {}).items():
        pal[k] = _hex(v)

    applied, warnings, operations = [], [], []
    for index, op in enumerate(edit_spec["ops"], 1):
        kind = op.get("op")
        record = {"index": index, "op": kind if kind in EDIT_OPERATIONS else "unknown"}
        operations.append(record)
        try:
            hits = None
            if message := op.get("_invalid_page"):
                raise EditOperationError(message)
            if kind == "replace_text":
                hits = _op_replace_text(prs, op)
            elif kind == "set_text":
                hits = _op_set_text(prs, op)
            elif kind == "add_slide":
                _op_add_slide(prs, op, pal, base_dir)
            elif kind == "replace_slide":
                _op_replace_slide(prs, op, pal, base_dir)
            elif kind == "delete_slide":
                if len(prs.slides) == 1:
                    raise EditOperationError("文稿至少保留一页")
                _delete_at(prs, _slide_index(prs, op.get("slide")))
            elif kind == "move_slide":
                _move(prs, _slide_index(prs, op.get("slide")), _slide_index(prs, op.get("to")))
            elif kind == "recolor":
                hits = _op_recolor(prs, op, pal)
                # A valid color directive remains an applied operation even
                # when recolor does not encounter the old color.
            else:
                raise EditOperationError("不支持该编辑操作")
            if hits is not None:
                record["hits"] = hits
            if hits == 0 and kind in {"replace_text", "set_text"}:
                record.update(status="no_match", reason="没有匹配的文字")
                warnings.append(f"第 {index} 项 {kind} 未命中文字")
            else:
                record["status"] = "applied"
                applied.append(record)
        except EditOperationError as error:
            record.update(status="failed", reason=str(error))
            warnings.append(f"第 {index} 项 {record['op']} 失败：{error}")
        except Exception:
            record.update(status="failed", reason="无法完成此项操作")
            warnings.append(f"第 {index} 项 {record['op']} 失败")

    embedded = None
    if applied:
        _refresh_page_numbers(prs)
        normalize_legacy_opacity(prs)
        font_report = remap_presentation(prs) if remap_fonts else None
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        prs.save(out_path)
        # Re-serialization can discard font parts from a legacy VI deck.
        # Reapply the same bundled, remapped families when the source embeds.
        with ZipFile(pptx_path) as source:
            has_embedded_fonts = any(
                name.startswith("ppt/fonts/") and name.endswith(".fntdata")
                for name in source.namelist()
            )
        if has_embedded_fonts:
            embedded = embed_fonts(out_path)
            if not embedded["embedded"]:
                warnings.append("源文稿包含嵌入字体，当前环境无法重新嵌入")
    else:
        font_report = None
    return {"slides": len(prs.slides), "applied": applied, "operations": operations,
            "warnings": warnings, "fonts": font_report, "embedded": embedded}
