"""Bounded template-analysis view for the model-facing PPT tool."""

import json

MAX_ANALYSIS_CHARS = 16_000
_CATALOG_ROWS = 24
_LABEL_CHARS = 64
_TEXT_FRAGMENT_CHARS = 2_000
_CURSOR_RESERVE = 180  # next_cursor and its JSON envelope


def _encoded_size(analysis):
    return len(json.dumps({"success": True, "analysis": analysis}, ensure_ascii=False))


def _catalog(analysis, start):
    layouts, slides = analysis["layouts"], analysis["slides"]
    total = len(layouts) + len(slides)
    if start >= total:
        return None
    page = {
        "view": "catalog",
        "layout_count": len(layouts),
        "slide_count": len(slides),
        "layouts": [],
        "slides": [],
        "guide": "按需读取原文和占位符：analysis_cursor='slides:页索引' 或 'layouts:版式索引'，索引从 0 开始。",
    }
    stop = min(start + _CATALOG_ROWS, total)
    for position in range(start, stop):
        if position < len(layouts):
            layout = layouts[position]
            entries = page["layouts"]
            entries.append({"index": layout["index"], "name": layout["name"][:_LABEL_CHARS]})
        else:
            slide = slides[position - len(layouts)]
            texts = slide["texts"]
            entries = page["slides"]
            entries.append({
                "index": slide["index"],
                "layout": slide["layout"][:_LABEL_CHARS],
                "heading": texts[0]["text"][:_LABEL_CHARS] if texts else "",
                "has_picture": slide["has_picture"],
            })
        if _encoded_size(page) > MAX_ANALYSIS_CHARS - _CURSOR_RESERVE:
            entries.pop()
            stop = position
            break
    if stop < total:
        page["next_cursor"] = f"catalog:{stop}"
    return page


def _detail(analysis, group, index, start, text_start):
    if index >= len(analysis[group]):
        return None
    record = analysis[group][index]
    page = {"view": "detail", "layouts": [], "slides": []}
    page[group] = [record]
    if start == text_start == 0 and _encoded_size(page) <= MAX_ANALYSIS_CHARS:
        return page

    # Paginate shape or placeholder records. Very long text uses characters
    # within the same shape, preserving exact replacement text across calls.
    field = "texts" if group == "slides" else "placeholders"
    label = "layout" if group == "slides" else "name"
    items = record[field]
    if start >= len(items):
        return None
    selected = []
    page[group] = [{**record, label: record[label][:_LABEL_CHARS], field: selected}]
    position = start
    while position < len(items):
        item = dict(items[position])
        item_label = "shape" if group == "slides" else "name"
        item[item_label] = item[item_label][:_LABEL_CHARS]
        text = item.get("text", "")
        if text_start and (group == "layouts" or text_start >= len(text)):
            return None

        if not text_start:
            selected.append(item)
            if _encoded_size(page) <= MAX_ANALYSIS_CHARS - _CURSOR_RESERVE:
                position += 1
                continue
            selected.pop()
            if selected:
                break

        end = min(text_start + _TEXT_FRAGMENT_CHARS, len(text))
        selected.append({**item, "text": text[text_start:end], "text_offset": text_start,
                         "text_length": len(text)})
        if end < len(text):
            page["next_cursor"] = f"{group}:{index}:{position}:{end}"
            return page
        position += 1
        text_start = 0

    if position < len(items):
        page["next_cursor"] = f"{group}:{index}:{position}"
    return page


def template_analysis_view(analysis, cursor):
    if cursor is None and _encoded_size(analysis) <= MAX_ANALYSIS_CHARS:
        page = analysis
    else:
        group, index, *offsets = (cursor or "catalog:0").split(":")
        if group == "catalog":
            page = _catalog(analysis, int(index))
        else:
            start = int(offsets[0]) if offsets else 0
            text_start = int(offsets[1]) if len(offsets) == 2 else 0
            page = _detail(analysis, group, int(index), start, text_start)

    if page is None:
        return {"success": False, "error": "模板分析索引超出范围，请重新获取目录或使用返回的 next_cursor"}
    # The AgentEngine bypasses its generic head/tail truncator for this JSON.
    return {"success": True, "analysis": page, "_no_truncate": True}
