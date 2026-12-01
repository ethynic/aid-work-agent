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
_HARD_BOUNDARIES = set(map(qn, (
    "w:drawing", "w:pict", "w:object", "w:instrText", "w:noBreakHyphen",
    "w:footnoteReference", "w:endnoteReference", "w:sym",
)))
_PROTECTED_WRAPPERS = set(map(qn, ("w:fldSimple", "w:sdt", "w:ins", "w:del", "w:smartTag", "w:customXml")))
_RUN_TEXT_NODES = "w:br | w:cr | w:noBreakHyphen | w:ptab | w:t | w:tab"
_REPLACEMENT_CONTROLS = re.compile(r"([\n\t])")


class OverlappingEdits(ValueError):
    pass


def normalize_line_breaks(value):
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _set_text(node, value):
    node.text = value
    if value != value.strip():
        node.set(SPACE_ATTR, "preserve")
    else:
        node.attrib.pop(SPACE_ATTR, None)


def _display_text(node):
    return (node.text or "") if node.tag == TEXT_TAG else str(node)


def _write_value(node, prefix, value, suffix):
    if node.tag != TEXT_TAG:
        parent = node.getparent()
        if not (prefix or value or suffix):
            parent.remove(node)
            return
        replacement = OxmlElement("w:t")
        parent.replace(node, replacement)
        node = replacement
        yield node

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
    def __init__(self, nodes, *, merge_crlf=True):
        self.nodes = nodes
        texts = [_display_text(node) for node in nodes]
        self.text = "".join(texts)
        self.offsets = [0]
        for text in texts:
            self.offsets.append(self.offsets[-1] + len(text))
        self.edits = []
        self._merge_crlf = merge_crlf
        # A tab/soft line break separates editable groups. None means a protected boundary.
        self.separator = ""

    @classmethod
    def from_runs(cls, runs):
        """Match the python-docx Run.text projection and its line-break behavior."""
        nodes = [
            node for run in runs for node in run._element.xpath(_RUN_TEXT_NODES)
            if _display_text(node)
        ]
        return cls(nodes, merge_crlf=False)

    def _replacement_text(self, value):
        return normalize_line_breaks(value) if self._merge_crlf else value.replace("\r", "\n")

    def schedule(self, start, end, value):
        for old_start, old_end, _ in self.edits:
            if start == old_start or (start < old_end and old_start < end):
                raise OverlappingEdits("重叠的文本定位")
        self.edits.append((start, end, value))

    def expected_text(self):
        parts = []
        previous = 0
        for start, end, value in sorted(self.edits):
            parts.extend((self.text[previous:start], self._replacement_text(value)))
            previous = end
        return "".join(parts) + self.text[previous:]

    def apply(self):
        for start, end, value in sorted(self.edits, reverse=True):
            value = self._replacement_text(value)
            first = min(bisect_right(self.offsets, start) - 1, len(self.nodes) - 1)
            for index in range(first, len(self.nodes)):
                node_start = self.offsets[index]
                if index != first and node_start >= end:
                    break
                node = self.nodes[index]
                current = _display_text(node)
                prefix = current[:max(0, start - node_start)]
                suffix = current[max(0, end - node_start):]
                yield from _write_value(node, prefix, value if index == first else "", suffix)


def paragraph_content(paragraph, replacements, appended):
    """Project text and inline controls directly from an OOXML paragraph."""
    def collect(node):
        if node.tag == TEXT_TAG:
            return replacements.get(node, node.text or "")
        if node.tag in (_TAB, _CARRIAGE_RETURN, _BREAK) and node.getparent().tag == _RUN:
            if node.tag == _TAB:
                return "\t"
            if node.tag == _CARRIAGE_RETURN or node.get(qn("w:type"), "textWrapping") == "textWrapping":
                return "\n"
        if node is not paragraph and node.tag == qn("w:p"):
            return ""
        return "".join(collect(child) for child in node)

    return collect(paragraph) + appended.get(paragraph, "")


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
        elif element.tag in _PROTECTED_WRAPPERS:
            separate()
    flush()
    return groups
