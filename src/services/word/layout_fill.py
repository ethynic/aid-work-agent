"""Apply a deterministic DOCX layout plan and publish the verified result."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.table import _Row
from lxml import etree

from .layout import default_header_footer, open_template
from .layout_text import SPACE_ATTR, TEXT_TAG, TextGroup, text_groups


def _records(data, key):
    records = data.get(key, [])
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise ValueError(f"{key} 缺少对象列表")
    return records


def _index(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("文档坐标必须为非负整数")
    return value


def _value(value):
    if not isinstance(value, (str, int, float, bool)):
        raise ValueError("回填值必须为文本、数字或布尔值")
    return str(value)


def _layout_parts(doc, inserted=()):
    """Fingerprint the package structure while ignoring only mutable display text."""
    parts = {}
    for part in doc.part.package.parts:
        if part is doc.part or part.content_type.endswith((".header+xml", ".footer+xml")):
            root = deepcopy(part.element)
            if inserted:
                copies = [
                    copy for original, copy in zip(part.element.iter(), root.iter(), strict=True)
                    if original in inserted
                ]
                for copy in copies:
                    copy.getparent().remove(copy)
            for node in root.iter(TEXT_TAG):
                node.text = None
                node.attrib.pop(SPACE_ATTR, None)
            data = etree.tostring(root, method="c14n")
        else:
            data = part.blob
        parts[str(part.partname)] = (
            sha256(data).digest(),
            frozenset((r.rId, r.reltype, r.target_ref, r.is_external) for r in part.rels.values()),
        )
    return parts


def _contexts(doc):
    for index, paragraph in enumerate(doc.paragraphs):
        yield paragraph, {"where": "body", "paragraph_index": index}
    for table_index, table in enumerate(doc.tables):
        for row_index, row in enumerate(table.rows):
            for col_index, cell in enumerate(row.cells):
                for paragraph in cell.paragraphs:
                    yield paragraph, {"where": "cell", "table": table_index, "row": row_index, "col": col_index}
    for index, (header, footer) in enumerate(default_header_footer(doc)):
        for kind, paragraphs in (("header", header), ("footer", footer)):
            for paragraph_index, paragraph in enumerate(paragraphs):
                yield paragraph, {
                    "where": "headerfooter", "section": index, "part": kind, "index": paragraph_index,
                }


def _in_scope(paragraph, coordinate, locator):
    keys = ("where", "paragraph_index", "table", "row", "col", "section", "part", "index")
    if any(locator.get(key) is not None and locator[key] != coordinate.get(key) for key in keys):
        return False
    contains = locator.get("contains")
    return not contains or contains in paragraph.text


def _after_label(groups, locator, value):
    label = locator["label"]
    if not label:
        raise ValueError("定位标签不能为空")
    for index, group in enumerate(groups):
        position = group.text.find(label)
        if position >= 0:
            break
    else:
        return 0

    # Search the suffix across soft separators without making their nodes writable.
    spans, parts, offset = [], [], 0
    start = position + len(label)
    for group in groups[index:]:
        text = group.text[start:]
        spans.append((group, start, offset))
        parts.append(text)
        offset += len(text)
        if not group.separator:
            break
        parts.append(group.separator)
        offset += len(group.separator)
        start = 0
    suffix = "".join(parts)

    stops = locator.get("stop", [])
    if isinstance(stops, str):
        stops = [stops]
    positions = [suffix.find(stop) for stop in stops if stop]
    stop = min((position for position in positions if position >= 0), default=None)
    eligible = []
    replacements = []
    for group, start, offset in spans:
        if stop is not None and offset > stop:
            break
        end = len(group.text) if stop is None else min(len(group.text), start + stop - offset)
        span = (group, start, end)
        eligible.append(span)
        if group.text[start:end].strip():
            replacements.append(span)
            if stop is None:
                break

    if not replacements:
        group, start, end = eligible[-1]
        if stop is None and group.separator != "":
            # An empty slot before a protected object or a trailing control
            # does not identify the text after that object as the field's value.
            return 0
        replacements.append((group, start, end))
    for index, (group, start, end) in enumerate(replacements):
        group.schedule(start, end, value if index == 0 else "")
    return 1


class _DocumentEdits:
    def __init__(self, doc):
        self.doc = doc
        self.paragraphs = {}

    def groups(self, paragraph):
        if paragraph._p not in self.paragraphs:
            self.paragraphs[paragraph._p] = text_groups(paragraph)
        return self.paragraphs[paragraph._p]

    def replace_whole(self, paragraphs, value):
        groups = [group for paragraph in paragraphs for group in self.groups(paragraph)]
        if not groups:
            if not value:
                return
            paragraph = paragraphs[0]
            node = OxmlElement("w:t")
            paragraph.add_run()._r.append(node)
            groups = [TextGroup([node])]
            self.paragraphs[paragraph._p] = groups
        for index, group in enumerate(groups):
            group.schedule(0, len(group.text), value if index == 0 else "")

    def cell(self, cell, locator, value):
        paragraphs = cell.paragraphs
        if "sample" not in locator:
            self.replace_whole(paragraphs, value)
            return 1
        sample = locator["sample"]
        for paragraph in paragraphs:
            count = self.match(paragraph, {"kind": "literal", "text": sample}, value, None)
            if count:
                return count
        return 0

    def match(self, paragraph, locator, value, limit):
        kind = locator.get("kind", "literal")
        groups = self.groups(paragraph)
        if kind == "after_label":
            return _after_label(groups, locator, value)
        pattern = re.escape(locator["text"]) if kind == "literal" else locator["pattern"]
        if kind == "literal" and not pattern:
            raise ValueError("原文字串不能为空")
        hits = 0
        for group in groups:
            for match in re.finditer(pattern, group.text):
                replacement = value.replace("{m0}", match.group(0)) if kind == "regex" else value
                group.schedule(*match.span(), replacement)
                hits += 1
                if limit is not None and hits >= limit:
                    return hits
        return hits

    def locate(self, locator, value, contexts):
        kind = locator.get("kind", "literal")
        if kind == "cell":
            return self.cell(_cell(self.doc, locator), locator, value)
        if kind == "paragraph":
            self.replace_whole([self.doc.paragraphs[_index(locator["index"])]], value)
            return 1
        if kind not in {"literal", "regex", "after_label"}:
            raise ValueError(f"不支持的定位类型 {kind}")
        scope = locator.get("scope", "all")
        limit = None if scope in (None, "all") else 1 if scope == "first" else _index(scope)
        if limit == 0:
            return 0
        hits, seen = 0, set()
        for paragraph, coordinate in contexts:
            if paragraph._p in seen or not _in_scope(paragraph, coordinate, locator):
                continue
            seen.add(paragraph._p)
            hits += self.match(paragraph, locator, value, None if limit is None else limit - hits)
            if limit is not None and hits >= limit:
                break
        return hits

    def apply(self):
        for groups in self.paragraphs.values():
            for group in groups:
                yield from group.apply()


def _cell(doc, coordinates):
    table = doc.tables[_index(coordinates["table"])]
    row = table.rows[_index(coordinates["row"])]
    return row.cells[_index(coordinates["col"])]


def _unmatched(report, field, index, locator):
    report["unmatched_locators"].append({"field": field, "index": index, "locator": locator})


def _fields(edits, plan, report):
    contexts = list(_contexts(edits.doc))
    for field in _records(plan, "fields"):
        key = field["key"]
        value = field.get("value")
        if value is None or value == "":
            if field.get("required"):
                report["missing_required"].append(key)
            continue
        locators = _records(field, "locators")
        if not locators:
            _unmatched(report, key, None, None)
            continue
        complete = True
        for index, locator in enumerate(locators):
            try:
                hits = edits.locate(locator, _value(locator.get("value", value)), contexts)
            except IndexError:
                hits = 0
            if not hits:
                _unmatched(report, key, index, locator)
                complete = False
        if complete:
            report["fields_filled"] += 1


def _set_cells(edits, row, updates, report, location):
    for index, update in enumerate(updates):
        if not isinstance(update, dict):
            raise ValueError("表格写入项必须为对象")
        try:
            count = edits.cell(row.cells[_index(update["col"])], update, _value(update["value"]))
        except IndexError:
            count = 0
        if not count:
            _unmatched(report, location, index, update)


def _expand_tables(edits, plan, report):
    seen = set()
    for config in _records(plan, "tables"):
        index = _index(config["table_index"])
        if index in seen:
            raise ValueError("同一表格只可声明一个动态区域")
        seen.add(index)
        table = edits.doc.tables[index]
        table_rows = list(table.rows)
        sample_indexes = list(map(_index, config["sample_rows"]))
        footer_indexes = list(map(_index, config.get("footer_rows", [])))
        if not sample_indexes or len(set(sample_indexes + footer_indexes)) != len(sample_indexes + footer_indexes):
            raise ValueError("样板行列表为空或与表尾行重复")
        sample = [table_rows[i]._tr for i in sample_indexes]
        footer = [table_rows[i]._tr for i in footer_indexes]
        rows = config["rows"]
        if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
            raise ValueError("动态表格的 rows 必须为二维列表")
        if any(row.find(".//" + qn("w:vMerge")) is not None for row in sample):
            report["errors"].append({"code": "unsupported_vertical_merge", "table": index})
            continue
        if any(
            group.edits
            for row in sample
            for paragraph in row.iter(qn("w:p"))
            for group in edits.paragraphs.get(paragraph, [])
        ):
            report["errors"].append({"code": "target_removed_by_table_expansion", "table": index})
            continue
        prototype = sample[0]
        insertion = table_rows[min(sample_indexes)]._tr
        for edits_per_row in rows:
            clone = deepcopy(prototype)
            insertion.addprevious(clone)
            _set_cells(edits, _Row(clone, table), edits_per_row, report, f"T{index}")
        for row in sample:
            table._tbl.remove(row)
        for total in _records(config, "total_cells"):
            if "footer_index" in total:
                row = _Row(footer[_index(total["footer_index"])], table)
            else:
                row = table.rows[_index(total["row"])]
            _set_cells(edits, row, [total], report, f"T{index} 合计")
        report["tables"].append({
            "table": index, "rows_before": len(table_rows), "rows_after": len(table.rows), "items": len(rows),
        })


def _sample_residue(doc, samples):
    if not isinstance(samples, list) or any(not isinstance(s, str) or not s for s in samples):
        raise ValueError("样例值必须为非空文本列表")
    texts = [paragraph.text for paragraph, _ in _contexts(doc)]
    return [sample for sample in samples if any(sample in text for text in texts)]


def _record_layout(report, expected, actual):
    changed = sorted(part for part in expected.keys() | actual.keys() if expected.get(part) != actual.get(part))
    report["layout"] = {"identical": not changed, "differences": changed}
    if changed:
        report["errors"].append({"code": "layout_drift", "parts": changed})
    return not changed


def _verify_and_publish(doc, edits, output, plan, report):
    expected = _layout_parts(doc)
    inserted = set(edits.apply())
    if inserted:
        # Only the nodes introduced by the requested line breaks/tabs may differ
        # from the planned layout. The saved document must retain those nodes too.
        if not _record_layout(report, expected, _layout_parts(doc, inserted)):
            return
        expected = _layout_parts(doc)
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".docx", delete=False) as scratch:
        temporary = Path(scratch.name)
    try:
        doc.save(temporary)
        saved = Document(temporary)
        _record_layout(report, expected, _layout_parts(saved))
        report["sample_residue"] = _sample_residue(saved, plan.get("sample_values", []))
        if report["sample_residue"]:
            report["errors"].append({"code": "sample_residue", "values": report["sample_residue"]})
        if not report["errors"]:
            temporary.replace(output)
            report.update(ok=True, output=str(output))
    finally:
        temporary.unlink(missing_ok=True)


def fill_layout(template_path, output_path, plan):
    """Fill an authorized sample using resolved values and a JSON-compatible plan."""
    report = {
        "ok": False, "output": None, "fields_total": 0, "fields_filled": 0,
        "missing_required": [], "unmatched_locators": [], "tables": [],
        "errors": [], "layout": None, "sample_residue": [],
    }
    try:
        source, output = Path(template_path).resolve(), Path(output_path).resolve()
        if source == output or (output.exists() and source.samefile(output)):
            report["errors"].append({"code": "source_overwrite"})
            return report
        if not isinstance(plan, dict):
            raise ValueError("回填计划必须为对象")
        doc, digest = open_template(source)
        if "template_sha256" in plan and plan["template_sha256"] != digest:
            report["errors"].append({"code": "template_mismatch"})
            return report
        report["fields_total"] = len(_records(plan, "fields"))
        edits = _DocumentEdits(doc)
        _fields(edits, plan, report)
        _expand_tables(edits, plan, report)
        for index, update in enumerate(_records(plan, "cell_updates")):
            try:
                count = edits.cell(_cell(doc, update), update, _value(update["value"]))
            except IndexError:
                count = 0
            if not count:
                _unmatched(report, "cell_updates", index, update)
        for key in ("missing_required", "unmatched_locators"):
            if report[key]:
                report["errors"].append({"code": key})
        if not report["errors"]:
            _verify_and_publish(doc, edits, output, plan, report)
    except (BadZipFile, PackageNotFoundError, etree.XMLSyntaxError, OSError) as error:
        report["errors"].append({"code": "document_io_error", "detail": str(error)})
    except (IndexError, KeyError, TypeError, ValueError, re.error) as error:
        report["errors"].append({"code": "invalid_plan", "detail": str(error)})
    return report
