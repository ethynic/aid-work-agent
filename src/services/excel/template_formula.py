"""统一从模板原始行坐标换算公式及相关范围。"""

import re

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.utils.cell import range_boundaries

from .template_mapping import TemplateError
from .xlsx_package import tag

_CELL = re.compile(r"(?P<col>\$?[A-Za-z]{1,3})(?P<absolute>\$?)(?P<row>[1-9][0-9]*)\Z")
_ROW = re.compile(r"(?P<absolute>\$?)(?P<row>[1-9][0-9]*)\Z")
_POSITIONAL_LOOKUPS = {"INDEX", "INDIRECT", "OFFSET"}
_MAX_ROW = 1048576


class RowLayout:
    def __init__(self, tables):
        self.edits = sorted((table for table in tables if table.delta), key=lambda t: t.bounds.min_row)

    def row(self, original):
        offset = 0
        for table in self.edits:
            if original < table.bounds.min_row:
                break
            if original <= table.bounds.max_row:
                if original >= table.bounds.min_row + table.output_slots:
                    return None
                break
            offset += table.delta
        return original + offset

    def span(self, first, last, *, extend_end=True, source_row=None):
        first_kept, last_kept = first, last
        for table in self.edits:
            if table.delta >= 0:
                continue
            removed_first = table.bounds.min_row + table.output_slots
            removed_last = table.bounds.max_row
            if removed_first <= first_kept <= removed_last:
                first_kept = removed_last + 1
        for table in reversed(self.edits):
            if table.delta >= 0:
                continue
            removed_first = table.bounds.min_row + table.output_slots
            removed_last = table.bounds.max_row
            if removed_first <= last_kept <= removed_last:
                last_kept = removed_first - 1
        if first_kept > last_kept:
            return None
        end = self.row(last_kept)
        if extend_end:
            for table in self.edits:
                top, bottom = table.bounds.min_row, table.bounds.max_row
                # 扩展覆盖完整样例区的汇总范围。明细区内的行公式随后按 Excel 复制规则平移。
                detail_formula = source_row is not None and top <= source_row <= bottom
                if table.delta > 0 and first <= top and bottom == last_kept and not detail_formula:
                    end += table.delta
        return self.row(first_kept), end

    def preserves_positions(self, first, last, target_first):
        if not (1 <= first <= last <= _MAX_ROW and 1 <= target_first <= _MAX_ROW - (last - first)):
            return False
        if self.row(first) != target_first:
            return False
        for table in self.edits:
            if table.delta > 0 and first <= table.bounds.max_row < last:
                return False
            if table.delta < 0 and first <= table.bounds.max_row and table.bounds.min_row + table.output_slots <= last:
                return False
        return True

    def output_start(self, table):
        # 最早样例行一定保留，只有整区移除时无需写入。
        return self.row(table.bounds.min_row)


def _unsupported(sheet, location, message):
    return TemplateError("unsupported_layout", message, sheet=sheet, cell=location)


def _checked_row(number, sheet, location):
    if number is None:
        raise _unsupported(sheet, location, "公式或区域引用了将被移除的明细；可改用保留空白展示行")
    if not 1 <= number <= _MAX_ROW:
        raise _unsupported(sheet, location, "行数变化使引用超出 Excel 行号范围")
    return number


def _split_reference(ref, origin_sheet):
    qualifier, separator, target = ref.rpartition("!")
    sheet = qualifier.removeprefix("'").removesuffix("'").replace("''", "'") if separator else origin_sheet
    return qualifier + separator, sheet, target


def shift_reference(ref, origin_sheet, layouts, location, *, source_row=None):
    prefix, sheet, target = _split_reference(ref, origin_sheet)
    layout = layouts.get(sheet.casefold()) if sheet else None
    if layout is None:
        if prefix and ":" in sheet and "[" not in sheet:
            raise _unsupported(origin_sheet, location, f"行数变化时无法可靠迁移三维工作表引用 {ref}")
        return ref

    first, colon, last = target.partition(":")
    pattern = _ROW if colon and _ROW.fullmatch(first) else _CELL
    start = pattern.fullmatch(first)
    end = pattern.fullmatch(last) if colon else None
    if start is None or (colon and end is None):
        if colon and any(character.isdigit() for character in target) and "[" not in target:
            raise _unsupported(origin_sheet, location, f"无法迁移此引用 {ref}")
        return ref  # 整列、定义名称和保持原表范围的结构化引用不受整行位移影响。

    def emit(match, row):
        return f"{match.groupdict().get('col', '')}{match.group('absolute')}{_checked_row(row, origin_sheet, location)}"

    start_row = int(start.group("row"))
    if end is None:
        final = layout.row(start_row)
        return prefix + emit(start, final) if final != start_row else ref

    end_row = int(end.group("row"))
    low, high = sorted((start_row, end_row))
    same_sheet = origin_sheet is not None and origin_sheet.casefold() == sheet.casefold()
    # 3:3 和 A3:XFD3 一样是横向取值。D3:D3 能表达单样例区的纵向汇总。
    horizontal = low == high and (
        pattern is _ROW or start.group("col").lstrip("$").upper() != end.group("col").lstrip("$").upper()
    )
    span = layout.span(low, high, extend_end=not horizontal, source_row=source_row if same_sheet else None)
    if span is None:
        _checked_row(None, origin_sheet, location)
    new_first, new_last = span if start_row <= end_row else span[::-1]
    if (new_first, new_last) == (start_row, end_row):
        return ref
    return f"{prefix}{emit(start, new_first)}:{emit(end, new_last)}"


def _function_arguments(tokens, start):
    arguments = [[]]
    depth = 0
    for token in tokens[start + 1:]:
        if token.subtype == "CLOSE":
            if not depth:
                return arguments
            depth -= 1
        if token.type == "SEP" and token.subtype == "ARG" and not depth:
            arguments.append([])
        elif token.type != "WHITE-SPACE":
            arguments[-1].append(token)
        if token.subtype == "OPEN":
            depth += 1
    return arguments


def _reference_rows(ref, origin_sheet):
    prefix, sheet, target = _split_reference(ref, origin_sheet)
    if sheet is None or (prefix and ":" in sheet and "[" not in sheet):
        return None
    try:
        left, first, _, last = range_boundaries(target)
    except ValueError:
        return None
    if ":" not in target and (left is None or first is None):
        return None  # 名称不提供靠得住的工作表和行范围。
    return sheet, first or 1, last or _MAX_ROW


def _integer(arguments, index):
    if index >= len(arguments):
        return None
    text = "".join(token.value for token in arguments[index])
    return int(text) if re.fullmatch(r"[+-]?\d{1,7}", text) else None


def _is_array_literal(tokens):
    if len(tokens) < 3 or (tokens[0].type, tokens[0].subtype) != ("ARRAY", "OPEN"):
        return False
    if (tokens[-1].type, tokens[-1].subtype) != ("ARRAY", "CLOSE"):
        return False
    return all(
        token.type == "OPERAND" and token.subtype in {"NUMBER", "TEXT", "LOGICAL", "ERROR"}
        or token.type == "SEP" and token.subtype in {"ARG", "ROW"}
        or token.type == "OPERATOR-PREFIX" and token.value in {"+", "-"}
        for token in tokens[1:-1]
    )


def _positional_reference_preserved(name, arguments, sheet, layouts, location, source_row):
    first_argument = arguments[0]
    if name == "INDEX" and _is_array_literal(first_argument):
        return True
    if len(first_argument) != 1 or first_argument[0].type != "OPERAND":
        return False
    token = first_argument[0]
    if name == "INDIRECT":
        if token.subtype != "TEXT" or (len(arguments) > 1 and arguments[1] and
                                      [item.value.upper() for item in arguments[1]] != ["TRUE"]):
            return False
        ref = token.value[1:-1].replace('""', '"')
    elif token.subtype == "RANGE":
        ref = token.value
    else:
        return False

    bounds = _reference_rows(ref, sheet)
    if bounds is None:
        return False
    source_sheet, first, last = bounds
    layout = layouts.get(source_sheet.casefold())
    if layout is None:
        return True

    try:
        shifted = shift_reference(ref, sheet, layouts, location, source_row=source_row)
    except TemplateError:
        return False
    _, new_first, new_last = _reference_rows(shifted, sheet)
    if name == "INDIRECT":
        # 文本地址不会被 Excel 当作 A1 引用改写，移动或改变覆盖内容都需明确诊断。
        return shifted == ref and layout.preserves_positions(first, last, first)
    if name == "INDEX":
        if last - first == new_last - new_first and layout.preserves_positions(first, last, new_first):
            return True
        offset = _integer(arguments, 1)
        if offset is None or offset < 1:
            return False
        original, translated = first + offset - 1, new_first + offset - 1
        return original <= last and translated <= new_last and layout.row(original) == translated

    offset = _integer(arguments, 1)
    if offset is None:
        return False
    if len(arguments) <= 3 or not arguments[3]:
        if last - first != new_last - new_first:
            return False
        height = last - first + 1
    else:
        height = _integer(arguments, 3)
    return height is not None and height > 0 and layout.preserves_positions(
        first + offset, first + offset + height - 1, new_first + offset,
    )


def shift_formula(text, sheet, layouts, location, *, source_row=None):
    if not layouts or not text:
        return text
    try:
        tokens = Tokenizer("=" + text).items
    except TokenizerError as exc:
        raise _unsupported(sheet, location, "行数变化时无法解析此 Excel 公式") from exc

    output = []
    changed = False
    for index, token in enumerate(tokens):
        original = token.value
        value = original
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = value[:-1].rsplit(".", 1)[-1].upper()
            if name in _POSITIONAL_LOOKUPS and not _positional_reference_preserved(
                name, _function_arguments(tokens, index), sheet, layouts, location, source_row,
            ):
                raise _unsupported(sheet, location, f"行数变化时无法可靠保留 {name} 的引用位置")
        elif token.type == "OPERAND" and token.subtype == "RANGE":
            value = shift_reference(value, sheet, layouts, location, source_row=source_row)
        changed |= original != value
        output.append(value)
    return "".join(output) if changed else text


def translate_formula(text, source, destination, sheet):
    try:
        return Translator("=" + text, origin=source).translate_formula(destination)[1:]
    except (TokenizerError, TranslatorError, ValueError) as exc:
        raise _unsupported(sheet, destination, "无法按相对坐标复制该公式") from exc


def expand_shared_formulas(worksheet, sheet):
    """文件内的共享公式先展开为逐格真实公式，再计算结构性位移。"""
    masters = {}
    formulas = []
    for cell in worksheet.cells.values():
        formula = cell.find(tag("f"))
        if formula is None or formula.get("t") != "shared":
            continue
        index = formula.get("si")
        cell_address = cell.get("r")
        if formula.text:
            masters[index] = (cell_address, formula.text)
        formulas.append((index, cell_address, formula))
    for index, cell_address, formula in formulas:
        if index not in masters:
            raise _unsupported(sheet, cell_address, "共享公式缺少锚点")
        source, text = masters[index]
        formula.text = text if source == cell_address else translate_formula(text, source, cell_address, sheet)
        for key in ("t", "si", "ref"):
            formula.attrib.pop(key, None)
    return bool(formulas)
