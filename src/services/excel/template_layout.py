"""显式映射在原包中迁移行、公式和版式。"""

from copy import deepcopy
from datetime import date, datetime

from lxml import etree
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
from openpyxl.utils.datetime import from_excel, to_excel
from openpyxl.worksheet.cell_range import CellRange

from .template_formula import RowLayout, expand_shared_formulas, shift_formula, shift_reference, translate_formula
from .template_mapping import TemplateError
from .xlsx_package import WORKBOOK_PART, address, tag

_STYLES_PART = "xl/styles.xml"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def render(package, fields, tables):
    worksheets = {name: package.worksheet(name) for name in package.sheets}
    by_sheet = {name: [] for name in worksheets}
    for table in tables:
        if table.sheet not in worksheets:
            _mapping_error(f"mapping.tables.{table.key}.sheet", "工作表不存在", table.sheet)
        by_sheet[table.sheet].append(table)
    _validate_targets(worksheets, by_sheet, fields)
    layouts = {name.casefold(): RowLayout(plans) for name, plans in by_sheet.items() if any(p.delta for p in plans)}

    if layouts:
        from .template_parts import relocate_layout_parts

        relocate_layout_parts(package, worksheets, layouts)
    formulas, merge_sets = _move_workbook_rows(package, worksheets, layouts)
    formats = _date_style_ids(package)
    expected_cells = {name: {} for name in worksheets}

    for binding in fields:
        worksheet = worksheets[binding.sheet]
        layout = layouts.get(binding.sheet.casefold())
        row = layout.row(binding.row) if layout else binding.row
        if row > 1048576:
            _layout_error(binding.sheet, address(binding.row, binding.column), "整行伸缩使字段超出 Excel 最大行号")
        position = address(row, binding.column)
        cell = worksheet.cell(row, binding.column, create=True)
        path = f"data.fields.{binding.key}"
        _write_cell(cell, binding.value, package.epoch, formats, binding.sheet, path)
        expected_cells[binding.sheet][position] = _signature(cell)
        package.modified.add(package.sheets[binding.sheet])

    for table in tables:
        if not table.output_slots:
            continue
        worksheet = worksheets[table.sheet]
        layout = layouts.get(table.sheet.casefold())
        start = layout.output_start(table) if layout else table.bounds.min_row
        for index in range(table.output_slots):
            record = table.rows[index] if index < len(table.rows) else {}
            for column, action in table.actions.items():
                if action not in ("write", "clear"):
                    continue
                value = record.get(column) if action == "write" else None
                cell = worksheet.cell(start + index, column, create=value is not None)
                cell_address = address(start + index, column)
                if cell is not None:
                    field = table.field_by_column.get(column)
                    path = (f"data.tables.{table.key}.{index}.{field}" if field
                            else f"mapping.tables.{table.key}.column_actions")
                    _write_cell(cell, value, package.epoch, formats, table.sheet, path)
                expected_cells[table.sheet][cell_address] = _signature(cell)
        package.modified.add(package.sheets[table.sheet])

    for name, worksheet in worksheets.items():
        if expected_cells[name] or name.casefold() in layouts:
            worksheet.update_dimension()
    if layouts or any(formulas.values()):
        package.recalculate()
    return expected_cells, formulas, merge_sets


def _mapping_error(path, message, sheet, **location):
    raise TemplateError("invalid_mapping", message, path, sheet=sheet, **location)


def _layout_error(sheet, area, message):
    raise TemplateError("unsupported_layout", message, sheet=sheet, area=area)


def _contains(bounds, row, column):
    return bounds.min_row <= row <= bounds.max_row and bounds.min_col <= column <= bounds.max_col


def _merge_ranges(worksheet):
    return [CellRange(node.get("ref")) for node in worksheet.root.iter(tag("mergeCell"))]


def _formula_ranges(worksheet):
    return [
        CellRange(formula.get("ref")) for cell in worksheet.cells.values()
        if (formula := cell.find(tag("f"))) is not None
        and formula.get("t") in ("array", "dataTable") and formula.get("ref")
    ]


def _validate_targets(worksheets, by_sheet, fields):
    merges = {name: _merge_ranges(sheet) for name, sheet in worksheets.items()}
    formula_ranges = {name: _formula_ranges(sheet) for name, sheet in worksheets.items()}
    occupied = set()
    for binding in fields:
        name, row, column = binding.sheet, binding.row, binding.column
        path = f"mapping.fields.{binding.key}.cell"
        if name not in worksheets:
            _mapping_error(f"mapping.fields.{binding.key}.sheet", "工作表不存在", name)
        position = address(row, column)
        key = (name, row, column)
        if key in occupied:
            _mapping_error(path, "多个字段绑定到同一单元格", name, cell=position)
        occupied.add(key)
        for merged in merges[name]:
            if _contains(merged, row, column) and (row, column) != (merged.min_row, merged.min_col):
                _mapping_error(path, f"请绑定实际合并锚点 {address(merged.min_row, merged.min_col)}",
                               name, cell=position)
        original = worksheets[name].cell(row, column)
        if ((original is not None and original.find(tag("f")) is not None)
                or any(_contains(group, row, column) for group in formula_ranges[name])):
            _mapping_error(path, "请勿把业务字段绑定到公式或其结果区域", name, cell=position)

    for name, plans in by_sheet.items():
        for i, plan in enumerate(plans):
            bounds = plan.bounds
            path = f"mapping.tables.{plan.key}.area"
            for other in plans[i + 1:]:
                shares_rows = bounds.min_row <= other.bounds.max_row and other.bounds.min_row <= bounds.max_row
                if not bounds.isdisjoint(other.bounds) or shares_rows and (plan.whole_rows or other.whole_rows):
                    _layout_error(name, bounds.coord, f"明细区域与 {other.key} ({other.bounds.coord}) 重叠或并排伸缩")
            for field_name, row, column in occupied:
                if field_name == name and bounds.min_row <= row <= bounds.max_row:
                    if plan.whole_rows:
                        _layout_error(name, bounds.coord, f"整行伸缩会移动字段 {address(row, column)}")
                    if _contains(bounds, row, column):
                        _mapping_error(path, "固定字段与明细范围重叠", name, area=bounds.coord)

            worksheet = worksheets[name]
            for merged in merges[name]:
                if merged.isdisjoint(bounds):
                    if plan.whole_rows and merged.min_row <= bounds.max_row and bounds.min_row <= merged.max_row:
                        _layout_error(name, merged.coord, "整行伸缩会移动旁侧合并区域")
                    continue
                inside = (_contains(bounds, merged.min_row, merged.min_col)
                          and _contains(bounds, merged.max_row, merged.max_col))
                if not inside or merged.min_row != merged.max_row:
                    _layout_error(name, merged.coord, "明细区域不支持跨记录合并或覆盖不完整的合并")
                if any(plan.actions[col] in ("write", "keep_formula") for col in range(merged.min_col + 1, merged.max_col + 1)):
                    _mapping_error(path, "明细列请绑定横向合并的左上锚点", name, area=merged.coord)

            for formula_range in formula_ranges[name]:
                if not formula_range.isdisjoint(bounds):
                    _layout_error(name, formula_range.coord, "明细区域包含数据表或数组公式")

            for (row, col), cell in worksheet.cells.items():
                if not bounds.min_row <= row <= bounds.max_row:
                    continue
                formula = cell.find(tag("f"))
                if bounds.min_col <= col <= bounds.max_col:
                    if formula is not None and plan.actions[col] in ("write", "clear"):
                        _mapping_error(path, "公式列需声明 keep_formula", name, cell=cell.get("r"))
                elif plan.whole_rows and _has_content(cell):
                    _layout_error(name, bounds.coord, f"整行伸缩会移动旁侧内容 {cell.get('r')}")
            for col, action in plan.actions.items():
                if action == "keep_formula":
                    for row in range(bounds.min_row, bounds.max_row + 1):
                        cell = worksheet.cell(row, col)
                        if cell is None or cell.find(tag("f")) is None:
                            _mapping_error(path, "keep_formula 对应的模板格缺少公式", name, cell=address(row, col))


def _has_content(cell):
    return any(cell.find(tag(child)) is not None for child in ("f", "v", "is"))


def _move_workbook_rows(package, worksheets, layouts):
    formulas = {}
    merge_sets = {}
    for name, worksheet in worksheets.items():
        part = package.sheets[name]
        layout = layouts.get(name.casefold())
        if layouts and expand_shared_formulas(worksheet, name):
            package.modified.add(part)
        for (row, _), cell in worksheet.cells.items():
            formula = cell.find(tag("f"))
            if formula is None or (layout and layout.row(row) is None):
                continue
            location = cell.get("r")
            target = shift_formula(formula.text, name, layouts, location, source_row=row)
            ref = formula.get("ref")
            if layouts and formula.get("t") in ("array", "dataTable") and (
                target != formula.text or layout and layout.row(row) != row
                or ref and shift_reference(ref, name, layouts, location) != ref
            ):
                _layout_error(name, ref or location, "无法迁移数组或数据表公式")
            if target != formula.text:
                formula.text = target
                package.modified.add(part)
            cached = cell.find(tag("v"))
            if cached is not None:
                cell.remove(cached)
                package.modified.add(part)
        if layout:
            _resize_rows(name, worksheet, layout)
            _resize_merges(name, worksheet, layout)
            package.modified.add(part)
        merge_sets[name] = {node.get("ref") for node in worksheet.root.iter(tag("mergeCell"))}
        formulas[name] = {
            cell.get("r"): _formula_signature(formula)
            for cell in worksheet.cells.values()
            if (formula := cell.find(tag("f"))) is not None
        }
    return formulas, merge_sets


def _resize_rows(sheet, worksheet, layout):
    result = {}
    for original, node in worksheet.rows.items():
        final = layout.row(original)
        if final is None:
            continue
        if final > 1048576:
            _layout_error(sheet, str(original), "整行伸缩超出 Excel 最大行号")
        _move_row(node, final, sheet)
        result[final] = node

    for table in layout.edits:
        if table.delta < 0:
            continue
        source = layout.row(table.bounds.max_row)
        template_row = result.get(source)
        for final in range(source + 1, source + table.delta + 1):
            if final > 1048576:
                _layout_error(sheet, table.bounds.coord, "整行伸缩超出 Excel 最大行号")
            node = deepcopy(template_row) if template_row is not None else etree.Element(tag("row"), r=str(final))
            _move_row(node, final, sheet, clone=True)
            result[final] = node

    for row in list(worksheet.data.findall(tag("row"))):
        worksheet.data.remove(row)
    for row in sorted(result):
        worksheet.data.append(result[row])
    worksheet.index_rows()


def _move_row(node, row, sheet, *, clone=False):
    old_row = int(node.get("r"))
    if old_row == row:
        return
    node.set("r", str(row))
    for cell in node.findall(tag("c")):
        old = cell.get("r")
        _, column = coordinate_to_tuple(old)
        final = address(row, column)
        if clone and (formula := cell.find(tag("f"))) is not None:
            formula.text = translate_formula(formula.text, old, final, sheet)
        cell.set("r", final)


def _resize_merges(name, worksheet, layout):
    parent = worksheet.root.find(tag("mergeCells"))
    if parent is None:
        return
    for node in list(parent):
        left, top, right, bottom = range_boundaries(node.get("ref"))
        new_top, new_bottom = layout.row(top), layout.row(bottom)
        if new_top is None or new_bottom is None:
            if top == bottom:
                parent.remove(node)
                continue
            _layout_error(name, node.get("ref"), "行伸缩与跨行合并冲突")
        node.set("ref", f"{address(new_top, left)}:{address(new_bottom, right)}")
        for table in layout.edits:
            if table.delta > 0 and top == bottom == table.bounds.max_row:
                for added in range(1, table.delta + 1):
                    ref = f"{address(new_top + added, left)}:{address(new_top + added, right)}"
                    etree.SubElement(parent, tag("mergeCell"), ref=ref)
    if len(parent):
        parent.set("count", str(len(parent)))
    else:
        worksheet.root.remove(parent)


def _date_style_ids(package):
    if _STYLES_PART not in package.parts:
        return set()
    root = package.root(_STYLES_PART)
    formats = dict(BUILTIN_FORMATS)
    formats.update({int(node.get("numFmtId")): node.get("formatCode") for node in root.iter(tag("numFmt"))})
    styles = root.find(tag("cellXfs"))
    return {
        index for index, style in enumerate(styles)
        if is_date_format(formats.get(int(style.get("numFmtId", 0)), ""))
    } if styles is not None else set()


def _write_cell(cell, value, epoch, date_styles, sheet, path):
    if "cm" in cell.attrib or "vm" in cell.attrib:
        raise TemplateError("unsupported_layout", "目标格含 Excel 复杂数据类型，无法安全写入",
                            path, sheet=sheet, cell=cell.get("r"))
    for child in list(cell):
        if child.tag in (tag("v"), tag("is")):
            cell.remove(child)
    cell.attrib.pop("t", None)
    if value is None:
        return
    if isinstance(value, str):
        cell.set("t", "inlineStr")
        text = etree.SubElement(etree.SubElement(cell, tag("is")), tag("t"))
        if value != value.strip():
            text.set(_XML_SPACE, "preserve")
        text.text = value
        return
    if isinstance(value, (datetime, date)):
        if int(cell.get("s", 0)) not in date_styles:
            raise TemplateError("unsupported_layout", "日期目标格需在原模板设置日期显示格式",
                                path, sheet=sheet, cell=cell.get("r"))
        value = to_excel(value, epoch)
    if type(value) is bool:
        cell.set("t", "b")
        value = int(value)
    etree.SubElement(cell, tag("v")).text = str(value)


def _signature(cell):
    if cell is None:
        return None
    storage = cell.get("t", "n")
    if storage == "inlineStr":
        value = "".join(node.text or "" for node in cell.iter(tag("t")))
    else:
        value = cell.findtext(tag("v"))
    return storage, value, cell.get("s", "0")


def _formula_signature(formula):
    return formula.text or "", dict(formula.attrib)


def verify_product(package, expected_cells, formulas, merges, *, preview=False, field_locations=None):
    """重新打开成品校验落盘的值、类型、样式、公式及合并范围。"""
    verified = {}
    field_locations = field_locations or {}
    date_styles = _date_style_ids(package) if preview else set()
    for name, expected in expected_cells.items():
        worksheet = package.worksheet(name)
        if preview:
            verified[name] = {}
        for position, signature in expected.items():
            row, column = coordinate_to_tuple(position)
            actual = _signature(worksheet.cell(row, column))
            if actual != signature:
                raise TemplateError("verification_failed", "回读的单元格值、类型或样式与预期不一致",
                                    sheet=name, cell=position)
            if preview and (len(verified[name]) < 160 or position in field_locations.get(name, ())):
                verified[name][position] = _read_value(actual, package.epoch, date_styles)
        actual = {
            cell.get("r"): _formula_signature(formula)
            for cell in worksheet.cells.values()
            if (formula := cell.find(tag("f"))) is not None and cell.find(tag("v")) is None
        }
        if actual != formulas[name]:
            difference = sorted(set(actual) ^ set(formulas[name])
                                or {position for position in actual if actual[position] != formulas[name][position]})
            raise TemplateError("verification_failed", "回读的公式、引用或计算缓存状态与预期不一致",
                                sheet=name, cell=difference[0])
        if {node.get("ref") for node in worksheet.root.iter(tag("mergeCell"))} != merges[name]:
            raise TemplateError("verification_failed", "回读的合并范围与预期不一致", sheet=name)
    return verified


def _read_value(signature, epoch, date_styles):
    if not signature or signature[1] is None:
        return {"value": None, "type": "blank"}
    kind, value, style = signature
    if kind == "b":
        return {"value": value == "1", "type": "boolean"}
    if kind == "n":
        numeric = float(value)
        if int(style) in date_styles:
            return {"value": from_excel(numeric, epoch).isoformat(), "type": "date"}
        return {"value": numeric, "type": "number"}
    return {"value": value, "type": "text" if kind == "inlineStr" else kind}
