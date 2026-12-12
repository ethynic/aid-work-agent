"""Apply a deterministic DOCX layout plan and publish the verified result."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import _Row
from lxml import etree

from .layout import cell_region, layout_regions, open_template
from .layout_review import compare_review, review_snapshot
from .layout_text import (
    SPACE_ATTR, TEXT_TAG, OverlappingEdits, normalize_line_breaks, paragraph_content, text_groups,
)
from .placeholders import iter_placeholder_spans

_PARAGRAPH = qn("w:p")


def _is_story_part(part, doc):
    return part is doc.part or part.content_type.endswith((".header+xml", ".footer+xml"))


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
        if _is_story_part(part, doc):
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


def _content_parts(doc, replacements=None, appended=None):
    replacements, appended = replacements or {}, appended or {}
    return {
        str(part.partname): [
            paragraph_content(paragraph, replacements, appended) for paragraph in part.element.iter(_PARAGRAPH)
        ]
        for part in doc.part.package.parts if _is_story_part(part, doc)
    }


def _in_scope(coordinate, locator):
    keys = ("where", "paragraph_index", "table", "row", "col", "section", "part", "index")
    return all(locator.get(key) is None or locator[key] == coordinate.get(key) for key in keys)


def _after_label_ranges(groups, index, start, stops):
    # Search the suffix across soft separators without making their nodes writable.
    spans, parts, offset = [], [], 0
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
            return []
        replacements.append((group, start, end))
    return replacements


@dataclass(frozen=True)
class _Match:
    coord: str
    ranges: tuple = ()
    append_to: object = None
    appended_text: str = ""


class _UnexpectedSourceText(ValueError):
    def __init__(self, region):
        self.coord = region.coord
        self.actual = region.text


class _CoordinateError(ValueError):
    def __init__(self, code, coord):
        self.code = code
        self.coord = coord


class _DocumentEdits:
    def __init__(self, doc):
        self.doc = doc
        self.paragraphs = {}
        self.appended = {}
        self.match_ranges = []
        self.source_regions = {}
        self.source_cells = {}
        self.source_coords = {}
        for region in layout_regions(doc):
            address = region.locator
            self.source_coords[region.coord] = region
            self.source_regions.setdefault(address["where"], []).append(region)
            if address["where"] == "cell":
                self.source_cells[address["table"], address["row"], address["col"]] = region

    def groups(self, paragraph):
        if paragraph._p not in self.paragraphs:
            self.paragraphs[paragraph._p] = text_groups(paragraph)
        return self.paragraphs[paragraph._p]

    @staticmethod
    def check_source(region, locator):
        if "expected_text" in locator and locator["expected_text"] != region.text:
            raise _UnexpectedSourceText(region)

    def whole(self, region, value):
        groups = [group for paragraph in region.paragraphs for group in self.groups(paragraph)]
        if groups:
            return _Match(region.coord, tuple(
                (group, 0, len(group.text), value if index == 0 else "")
                for index, group in enumerate(groups)
            ))
        return _Match(region.coord, append_to=region.paragraphs[0], appended_text=value)

    def cell(self, region, locator, value):
        self.check_source(region, locator)
        if "sample" not in locator:
            return [self.whole(region, value)]
        search = {"kind": "literal", "text": locator["sample"]}
        matches = []
        for paragraph in region.paragraphs:
            matches.extend(self.match(paragraph, region.coord, search, value))
            if matches and "expected_count" not in locator:
                break
        return matches

    def match(self, paragraph, coord, locator, value):
        kind = locator.get("kind", "literal")
        groups = self.groups(paragraph)
        if kind == "after_label":
            label = locator["label"]
            if not label:
                raise ValueError("定位标签不能为空")
            stops = locator.get("stop", [])
            if isinstance(stops, str):
                stops = [stops]
            check_all = "expected_count" in locator
            if check_all:
                stops = [*stops, label]
            for index, group in enumerate(groups):
                for label_match in re.finditer(re.escape(label), group.text):
                    spans = _after_label_ranges(groups, index, label_match.end(), stops)
                    if spans:
                        yield _Match(coord, tuple(
                            (target, start, end, value if offset == 0 else "")
                            for offset, (target, start, end) in enumerate(spans)
                        ))
                    if not check_all:
                        return
            return
        pattern = re.escape(locator["text"]) if kind == "literal" else locator["pattern"]
        if kind == "literal" and not pattern:
            raise ValueError("原文字串不能为空")
        placeholder = locator.get("placeholder") if kind == "literal" else None
        if placeholder is not None:
            if not isinstance(placeholder, dict) or not all(key in placeholder for key in ("name", "syntax")):
                raise ValueError("占位符定位需要变量名和语法")
            for group in groups:
                for start, end, name, syntax in iter_placeholder_spans(group.text):
                    if (group.text[start:end], name, syntax) == (
                        locator["text"], placeholder["name"], placeholder["syntax"],
                    ):
                        yield _Match(coord, ((group, start, end, value),))
            return
        for group in groups:
            for match in re.finditer(pattern, group.text):
                replacement = value.replace("{m0}", match.group(0)) if kind == "regex" else value
                yield _Match(coord, ((group, *match.span(), replacement),))

    def locate(self, locator, value):
        kind = locator.get("kind", "literal")
        if "coord" in locator:
            coord = locator["coord"]
            region = self.source_coords.get(coord) if isinstance(coord, str) else None
            if region is None:
                raise _CoordinateError("unknown_coordinate", coord)
            if not _in_scope(region.locator, locator) or (
                kind in {"cell", "paragraph"} and kind != region.locator["kind"]
            ):
                raise _CoordinateError("coordinate_conflict", coord)
            if kind == "cell":
                yield from self.cell(region, locator, value)
            elif kind == "paragraph":
                self.check_source(region, locator)
                yield self.whole(region, value)
            else:
                yield from self.search_regions((region,), locator, value)
            return
        if kind == "cell":
            key = tuple(_index(locator[part]) for part in ("table", "row", "col"))
            region = self.source_cells.get(key)
            if region is not None:
                yield from self.cell(region, locator, value)
            return
        if kind == "paragraph":
            where = locator.get("where", "body")
            if where not in {"body", "headerfooter"}:
                raise ValueError("paragraph 仅支持正文、页眉和页脚")
            _index(locator["index"])
            if where == "headerfooter":
                _index(locator["section"])
                if locator["part"] not in {"header", "footer"}:
                    raise ValueError("页眉页脚定位需要明确的 part")
            for region in self.source_regions.get(where, []):
                if _in_scope(region.locator, locator):
                    self.check_source(region, locator)
                    yield self.whole(region, value)
            return
        where = locator.get("where")
        scopes = [self.source_regions.get(where, [])] if where else self.source_regions.values()
        regions = (region for scope in scopes for region in scope if _in_scope(region.locator, locator))
        yield from self.search_regions(regions, locator, value)

    def search_regions(self, regions, locator, value):
        kind = locator.get("kind", "literal")
        if kind not in {"literal", "regex", "after_label"}:
            raise ValueError(f"不支持的定位类型 {kind}")
        seen, contains = set(), locator.get("contains")
        for region in regions:
            for paragraph in region.paragraphs:
                if paragraph._p in seen or (contains and contains not in paragraph.text):
                    continue
                seen.add(paragraph._p)
                yield from self.match(paragraph, region.coord, locator, value)

    def schedule(self, match):
        if match.append_to is not None:
            paragraph = match.append_to
            if paragraph._p in self.appended:
                raise OverlappingEdits("重叠的文本定位")
            self.appended[paragraph._p] = (paragraph, match.appended_text)
        for group, start, end, value in match.ranges:
            group.schedule(start, end, value)
        if match.ranges:
            self.match_ranges.append(match.ranges)

    def expected_content(self):
        replacements = {}
        for groups in self.paragraphs.values():
            for group in groups:
                if group.edits:
                    replacements.update(dict.fromkeys(group.nodes, ""))
                    replacements[group.nodes[0]] = group.expected_text()
        appended = {element: normalize_line_breaks(value) for element, (_, value) in self.appended.items()}
        return _content_parts(self.doc, replacements, appended)

    def apply(self):
        for paragraph, value in self.appended.values():
            if value:
                yield paragraph.add_run(normalize_line_breaks(value))._r
        for groups in self.paragraphs.values():
            for group in groups:
                yield from group.apply()


def _output_cell(doc, coordinates):
    table, row, col = (_index(coordinates[key]) for key in ("table", "row", "col"))
    return cell_region(table, row, col, doc.tables[table].rows[row].cells[col])


def _unmatched(report, field, index, locator):
    report["unmatched_locators"].append({"field": field, "index": index, "locator": locator})


def _schedule_locator(edits, report, field, index, locator, find_matches):
    details = {"field": field, "index": index}
    try:
        candidates = list(find_matches())
    except IndexError:
        candidates = []
    except _CoordinateError as error:
        locations = [error.coord] if isinstance(error.coord, str) else []
        report["errors"].append({"code": error.code, **details, "locations": locations})
        return None
    except _UnexpectedSourceText as error:
        report["errors"].append({
            "code": "unexpected_source_text", **details, "locations": [error.coord],
            "expected_text": locator["expected_text"], "actual_text": error.actual,
        })
        return None

    guarded_count = "expected_count" in locator
    if guarded_count:
        expected = _index(locator["expected_count"])
        if len(candidates) != expected:
            report["errors"].append({
                "code": "unexpected_match_count", **details,
                "expected_count": expected, "actual_count": len(candidates),
                "locations": [candidate.coord for candidate in candidates],
            })
            return None

    scope = locator.get("scope", "all")
    if not guarded_count and locator.get("kind") in {"cell", "paragraph"}:
        scope = "all"
    limit = None if scope in (None, "all") else 1 if scope == "first" else _index(scope)
    chosen = candidates[:limit]
    if not chosen and not (guarded_count and expected == 0):
        _unmatched(report, field, index, locator)
        return None
    for match in chosen:
        try:
            edits.schedule(match)
        except OverlappingEdits:
            report["errors"].append({"code": "overlapping_edits", **details, "locations": [match.coord]})
            return None
    report["matches"].append({
        **details, "actual_count": len(candidates), "locations": [candidate.coord for candidate in chosen],
    })
    return len(chosen)


def _fields(edits, plan, report):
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
        complete, matched = True, False
        for index, locator in enumerate(locators):
            replacement = _value(locator.get("value", value))
            count = _schedule_locator(
                edits, report, key, index, locator, lambda: edits.locate(locator, replacement)
            )
            if count is None:
                complete = False
            elif count:
                matched = True
        if complete and matched:
            report["fields_filled"] += 1


def _set_cells(edits, table, row_index, row, updates, report, location):
    for index, update in enumerate(updates):
        if not isinstance(update, dict):
            raise ValueError("表格写入项必须为对象")
        col, value = _index(update["col"]), _value(update["value"])
        _schedule_locator(
            edits, report, location, index, update,
            lambda: edits.cell(cell_region(table, row_index, col, row.cells[col]), update, value),
        )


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
            paragraph in edits.appended or any(group.edits for group in edits.paragraphs.get(paragraph, []))
            for row in sample
            for paragraph in row.iter(_PARAGRAPH)
        ):
            report["errors"].append({"code": "target_removed_by_table_expansion", "table": index})
            continue
        prototype = sample[0]
        insertion_index = min(sample_indexes)
        insertion = table_rows[insertion_index]._tr
        for row_index, edits_per_row in enumerate(rows, start=insertion_index):
            clone = deepcopy(prototype)
            insertion.addprevious(clone)
            _set_cells(edits, index, row_index, _Row(clone, table), edits_per_row, report, f"T{index}")
        for row in sample:
            table._tbl.remove(row)
        final_rows = list(table.rows)
        final_indexes = {row._tr: position for position, row in enumerate(final_rows)}
        for total in _records(config, "total_cells"):
            if "footer_index" in total:
                row_index = final_indexes[footer[_index(total["footer_index"])]]
            else:
                row_index = _index(total["row"])
            _set_cells(edits, index, row_index, final_rows[row_index], [total], report, f"T{index} 合计")
        report["tables"].append({
            "table": index, "rows_before": len(table_rows),
            "rows_after": len(table_rows) - len(sample_indexes) + len(rows), "items": len(rows),
        })


def _sample_residue(doc, contents, samples):
    if not isinstance(samples, list) or any(not isinstance(s, str) or not s for s in samples):
        raise ValueError("样例值必须为非空文本列表")
    found, hits = [], []
    for sample_index, sample in enumerate(samples):
        start = len(hits)
        for part, paragraphs in contents.items():
            for index, text in enumerate(paragraphs):
                count = text.count(sample)
                if count:
                    hits.append((sample_index, part, index, count))
        if len(hits) > start:
            found.append(sample)
    if not hits:
        return found, []

    coordinates = {}
    for region in layout_regions(doc):
        for paragraph in region.paragraphs:
            coordinates.setdefault(paragraph._p, region.coord)
    parts = {
        str(part.partname): list(part.element.iter(_PARAGRAPH))
        for part in doc.part.package.parts if _is_story_part(part, doc)
    }
    locations = []
    for sample_index, part, index, count in hits:
        coord = coordinates.get(parts[part][index])
        position = {"coord": coord} if coord else {"part": part, "paragraph_index": index}
        locations.append({"sample_index": sample_index, **position, "count": count})
    return found, locations


def _record_layout(report, expected, actual):
    changed = sorted(part for part in expected.keys() | actual.keys() if expected.get(part) != actual.get(part))
    report["layout"] = {"identical": not changed, "differences": changed}
    if changed:
        report["errors"].append({"code": "layout_drift", "parts": changed})
    return not changed


def _record_content(report, expected, actual, doc):
    differences = []
    for part in sorted(expected.keys() | actual.keys()):
        before, after = expected.get(part, []), actual.get(part, [])
        for index, (old, new) in enumerate(zip_longest(before, after)):
            if old != new:
                differences.append({"part": part, "paragraph_index": index})
    if differences:
        report["errors"].append({
            "code": "content_mismatch", "locations": differences[:20], "affected_count": len(differences),
        })

    verified = not differences
    for table in report["tables"]:
        index = table["table"]
        actual_rows = len(doc.tables[index].rows) if index < len(doc.tables) else 0
        if actual_rows != table["rows_after"]:
            report["errors"].append({
                "code": "table_row_count_mismatch", "table": index,
                "expected_count": table["rows_after"], "actual_count": actual_rows,
            })
            verified = False
    report["content_verified"] = verified


def _verify_and_publish(doc, edits, output, plan, report):
    preserve = plan.get("preserve_placeholders", [])
    if not isinstance(preserve, list) or any(not isinstance(name, str) or not name for name in preserve):
        raise ValueError("保留的占位符必须为非空变量名列表")
    samples = plan.get("sample_values", [])
    source_review = review_snapshot(doc, edits)
    expected_content = edits.expected_content()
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
        actual_content = _content_parts(saved)
        _record_content(report, expected_content, actual_content, saved)
        report["sample_residue"], report["sample_residue_locations"] = _sample_residue(saved, actual_content, samples)
        if report["sample_residue"]:
            report["errors"].append({"code": "sample_residue", "values": report["sample_residue"]})
        compare_review(source_review, review_snapshot(saved), set(preserve), samples, report)
        if not report["errors"]:
            temporary.replace(output)
            report.update(ok=True, output=str(output))
    finally:
        temporary.unlink(missing_ok=True)


def fill_layout(template_path, output_path, plan, *, require_writes=False):
    """Fill an authorized sample using resolved values and a JSON-compatible plan."""
    report = {
        "ok": False, "output": None, "fields_total": 0, "fields_filled": 0,
        "missing_required": [], "unmatched_locators": [], "tables": [],
        "errors": [], "layout": None, "sample_residue": [], "sample_residue_locations": [],
        "unfilled_placeholders": [], "possible_unfilled_placeholders": [], "suspected_sample_locations": [],
        "matches": [], "content_verified": False,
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
            replacement = _value(update["value"])
            _schedule_locator(
                edits, report, "cell_updates", index, update,
                lambda: edits.cell(_output_cell(doc, update), update, replacement),
            )
        for key in ("missing_required", "unmatched_locators"):
            if report[key]:
                report["errors"].append({"code": key})
        if require_writes and not report["errors"] and not (
            report["tables"] or any(match["locations"] for match in report["matches"])
        ):
            report["errors"].append({"code": "no_effective_writes"})
        if not report["errors"]:
            _verify_and_publish(doc, edits, output, plan, report)
    except (BadZipFile, PackageNotFoundError, etree.XMLSyntaxError, OSError) as error:
        report["errors"].append({"code": "document_io_error", "detail": str(error)})
    except (IndexError, KeyError, TypeError, ValueError, re.error) as error:
        report["errors"].append({"code": "invalid_plan", "detail": str(error)})
    return report
