"""整行位移涉及的工作表关联部件和工作簿名。"""

from lxml import etree

from .template_formula import shift_formula, shift_reference
from .template_mapping import TemplateError, excel_range
from .xlsx_package import WORKBOOK_PART, tag

_CHART_FORMULA = "{http://schemas.openxmlformats.org/drawingml/2006/chart}f"
_DRAWING_ROW = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}row"


def relocate_layout_parts(package, worksheets, layouts):
    for sheet, worksheet in worksheets.items():
        part = package.sheets[sheet]
        layout = layouts.get(sheet.casefold())
        if _relocate_worksheet_metadata(worksheet.root, sheet, layouts):
            package.modified.add(part)
        if layout:
            _relocate_sheet_relationships(package, sheet, part, layout, layouts)

    book = package.root(WORKBOOK_PART)
    all_sheet_names = [item.get("name") for item in book.find(tag("sheets"))]
    for node in book.iter(tag("definedName")):
        scoped = node.get("localSheetId")
        sheet = all_sheet_names[int(scoped)] if scoped is not None else None
        name = node.get("name")
        text = shift_formula(node.text, sheet, layouts, name)
        if text != node.text:
            node.text = text
            package.modified.add(WORKBOOK_PART)

    for part in sorted(package.parts):
        if part.startswith("xl/charts/") and part.endswith(".xml"):
            for node in package.root(part).iter(_CHART_FORMULA):
                shifted = shift_formula(node.text, None, layouts, part)
                if shifted != node.text:
                    node.text = shifted
                    package.modified.add(part)
        if part.startswith("xl/pivotCache/") and part.endswith(".xml"):
            for source in package.root(part).iter(tag("worksheetSource")):
                sheet = source.get("sheet")
                ref = source.get("ref")
                if ref and shift_reference(ref, sheet, layouts, part) != ref:
                    raise TemplateError("unsupported_layout", "整行伸缩会改动透视缓存的源区域", sheet=sheet, area=ref)


def _relocate_worksheet_metadata(root, sheet, layouts):
    changed = False
    # sheetData 的单元格和合并定义在行布局遍历中统一处理。
    descriptors = {"autoFilter": "ref", "sortState": "ref", "sortCondition": "ref",
                   "dataValidation": "sqref", "conditionalFormatting": "sqref",
                   "protectedRange": "sqref", "ignoredError": "sqref", "hyperlink": "ref"}
    for kind, attr in descriptors.items():
        for node in root.iter(tag(kind)):
            value = node.get(attr)
            if value:
                new_value = " ".join(shift_reference(ref, sheet, layouts, ref) for ref in value.split())
                if new_value != value:
                    node.set(attr, new_value)
                    changed = True
    for kind in ("formula", "formula1", "formula2"):
        for node in root.iter(tag(kind)):
            parent = node.getparent()
            area = parent.get("sqref") or parent.getparent().get("sqref")
            result = shift_formula(node.text, sheet, layouts, area)
            if result != node.text:
                node.text = result
                changed = True
    for node in root.iter(tag("hyperlink")):
        target = node.get("location")
        if target:
            result = shift_reference(target, sheet, layouts, node.get("ref"))
            if result != target:
                node.set("location", result)
                changed = True

    layout = layouts.get(sheet.casefold())
    if not layout:
        return changed
    for breaks in root.iter(tag("rowBreaks")):
        for point in breaks:
            row = int(point.get("id"))
            if layout.row(row) != row:
                raise TemplateError("unsupported_layout", "整行伸缩会改动手工分页位置", sheet=sheet, area=str(row))
    extensions = root.find(tag("extLst"))
    if extensions is not None:
        for node in extensions.iter():
            values = [node.get("sqref"), node.get("ref")]
            if etree.QName(node).localname == "sqref":
                values.append(node.text)
            for value in filter(None, values):
                if any(shift_reference(ref, sheet, layouts, ref) != ref for ref in value.split()):
                    raise TemplateError("unsupported_layout", "整行伸缩会改动此工作表扩展使用的范围",
                                        sheet=sheet, area=value)
    return changed


def _relocate_sheet_relationships(package, sheet, sheet_part, layout, layouts):
    for kind, part in package.relationships(sheet_part).values():
        if kind.endswith("/table"):
            root = package.root(part)
            source = root.get("ref")
            area = excel_range(source, f"{sheet}!{source}")
            if any(area.min_row <= table.bounds.max_row and table.bounds.min_row <= area.max_row for table in layout.edits):
                raise TemplateError("unsupported_layout", "整行伸缩与原生 Excel 表格冲突；可使用固定槽位",
                                    sheet=sheet, area=source)
            for node in root.iter():
                old = node.get("ref")
                if old:
                    result = shift_reference(old, sheet, layouts, old)
                    if result != old:
                        node.set("ref", result)
                        package.modified.add(part)
        elif kind.endswith("/drawing"):
            for node in package.root(part).iter(_DRAWING_ROW):
                original = int(node.text) + 1
                final = layout.row(original)
                if final is None:
                    raise TemplateError("unsupported_layout", "行删除会移除绘图锚点",
                                        sheet=sheet, area=str(original))
                if final != original:
                    node.text = str(final - 1)
                    package.modified.add(part)
        elif kind.endswith("/comments"):
            for comment in package.root(part).iter(tag("comment")):
                anchor = comment.get("ref")
                if shift_reference(anchor, sheet, layouts, anchor) != anchor:
                    raise TemplateError("unsupported_layout", "整行伸缩会移动批注锚点", sheet=sheet, cell=anchor)
