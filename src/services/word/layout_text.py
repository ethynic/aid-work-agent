"""Edit text ranges without replacing the surrounding OOXML runs."""

from bisect import bisect_right
import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn


TEXT_TAG = qn("w:t")
SPACE_ATTR = qn("xml:space")
_RUN = qn("w:r")
_HYPERLINK = qn("w:hyperlink")
_FIELD_CHAR = qn("w:fldChar")
_BREAK, _CARRIAGE_RETURN, _TAB = map(qn, ("w:br", "w:cr", "w:tab"))
_HARD_BOUNDARIES = set(map(qn, ("w:drawing", "w:pict", "w:object", "w:instrText")))
_REPLACEMENT_CONTROLS = re.compile(r"(\r\n|[\r\n\t])")


def _set_text(node, value):
    node.text = value
    if value != value.strip():
        node.set(SPACE_ATTR, "preserve")
    else:
        node.attrib.pop(SPACE_ATTR, None)


def _write_value(node, prefix, value, suffix):
    parts = _REPLACEMENT_CONTROLS.split(value)
    if len(parts) == 1:
        _set_text(node, prefix + value + suffix)
        return
    _set_text(node, prefix + parts[0])
    parts[-1] += suffix
    for index, part in enumerate(parts[1:], start=1):
        if index % 2:
            addition = OxmlElement("w:tab" if part == "\t" else "w:br")
        elif part:
            addition = OxmlElement("w:t")
            _set_text(addition, part)
        else:
            continue
        node.addnext(addition)
        node = addition
        yield addition


class TextGroup:
    def __init__(self, nodes):
        self.nodes = nodes
        self.text = "".join(node.text or "" for node in nodes)
        self.offsets = [0]
        for node in nodes:
            self.offsets.append(self.offsets[-1] + len(node.text or ""))
        self.edits = []
        # A tab/soft line break separates editable groups. None means a protected boundary.
        self.separator = ""

    def schedule(self, start, end, value):
        for old_start, old_end, _ in self.edits:
            if start == old_start or (start < old_end and old_start < end):
                raise ValueError("重叠的文本定位")
        self.edits.append((start, end, value))

    def apply(self):
        for start, end, value in sorted(self.edits, reverse=True):
            first = min(bisect_right(self.offsets, start) - 1, len(self.nodes) - 1)
            for index in range(first, len(self.nodes)):
                node_start = self.offsets[index]
                if index != first and node_start >= end:
                    break
                node = self.nodes[index]
                current = node.text or ""
                prefix = current[:max(0, start - node_start)]
                suffix = current[max(0, end - node_start):]
                yield from _write_value(node, prefix, value if index == first else "", suffix)


def text_groups(paragraph):
    """Collect text across adjacent runs, with boundaries at protected controls."""
    groups, pending = [], []
    field_depth = 0

    def flush():
        if pending:
            groups.append(TextGroup(list(pending)))
            pending.clear()

    def separate(separator=None):
        flush()
        if groups and groups[-1].separator is not None:
            groups[-1].separator = None if separator is None else groups[-1].separator + separator

    def visit(run):
        nonlocal field_depth
        for node in run:
            if node.tag == _FIELD_CHAR:
                separate()
                kind = node.get(qn("w:fldCharType"))
                if kind == "begin":
                    field_depth += 1
                elif kind == "end":
                    field_depth = max(0, field_depth - 1)
            elif node.tag in _HARD_BOUNDARIES:
                separate()
            elif node.tag == _TAB:
                separate("\t")
            elif node.tag == _CARRIAGE_RETURN:
                separate("\n")
            elif node.tag == _BREAK:
                separate("\n" if node.get(qn("w:type"), "textWrapping") == "textWrapping" else None)
            elif node.tag == TEXT_TAG and not field_depth:
                pending.append(node)

    for element in paragraph._p:
        if element.tag == _RUN:
            visit(element)
        elif element.tag == _HYPERLINK:
            separate()
            for run in element.iterchildren(_RUN):
                visit(run)
            separate()
        elif element.tag == qn("w:fldSimple"):
            separate()
    flush()
    return groups
