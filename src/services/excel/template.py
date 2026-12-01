"""面向工具和业务模块的 Excel 模板检查与显式映射填充。"""

import re
from hashlib import file_digest
from itertools import groupby, islice
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from zipfile import ZipFile

from loguru import logger
from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries
from openpyxl.worksheet.cell_range import CellRange

from .template_layout import render, verify_product
from .template_formula import RowLayout
from .template_mapping import (
    FieldContract, TemplateData, TemplateError, TemplateMapping, compile_plan, excel_range, parse_request,
)
from .xlsx_package import WORKBOOK_PART, UnsupportedWorkbook, XlsxPackage, address, tag

PREVIEW_ROWS = 80
PREVIEW_COLUMNS = 40
RENDERER_VERSION = "xlsx-ooxml-v1"


def _source_path(value):
    source = Path(value)
    if source.suffix.lower() != ".xlsx":
        raise TemplateError("unsupported_format", "模板检查和显式映射填充支持 .xlsx")
    if not source.is_file():
        raise TemplateError("template_not_found", "模板文件不存在")
    return source


def inspect_template(template_file):
    """提供指纹、工作表、合并锚点、公式和明细候选的确定性摘要。"""
    try:
        source = _source_path(template_file)
        with source.open("rb") as file:
            fingerprint = file_digest(file, "sha256").hexdigest()
            file.seek(0)
            with ZipFile(file) as archive:
                package = XlsxPackage(archive)
                file.seek(0)
                workbook = load_workbook(file, read_only=True)
                try:
                    sheets = [_inspect_sheet(package, workbook[name], name) for name in package.sheets]
                finally:
                    workbook.close()
                features = []
                for prefix, feature in (
                    ("xl/charts/", "charts"), ("xl/pivotTables/", "pivot_tables"),
                    ("xl/drawings/", "drawings"), ("xl/calcChain.xml", "calculation_chain"),
                    ("xl/externalLinks/", "external_links"),
                ):
                    if any(part.startswith(prefix) for part in package.parts):
                        features.append(feature)
                names = package.root(WORKBOOK_PART).find(tag("definedNames"))
                if names is not None and any(item.get("name") in {"_xlnm.Print_Area", "_xlnm.Print_Titles"} for item in names):
                    features.append("print_layout")
        return {"success": True, "template_sha256": fingerprint, "sheets": sheets, "features": features,
                "renderer_version": RENDERER_VERSION}
    except TemplateError as exc:
        return exc.as_result()
    except UnsupportedWorkbook as exc:
        return {"success": False, "error_code": "unsupported_format", "error": str(exc)}
    except Exception as exc:
        logger.opt(exception=True).error("[ExcelTemplate] 检查模板失败")
        return {"success": False, "error_code": "invalid_workbook", "error": f"无法解析 .xlsx 模板 ({type(exc).__name__})"}


def _inspect_sheet(package, ws, name):
    original = package.worksheet(name)
    merged = [CellRange(node.get("ref")) for node in original.root.iter(tag("mergeCell"))]
    rows = list(ws.iter_rows(
        max_row=min(ws.max_row or PREVIEW_ROWS, PREVIEW_ROWS),
        max_col=min(ws.max_column or PREVIEW_COLUMNS, PREVIEW_COLUMNS),
    ))
    labels = []
    for row in rows:
        for cell in row[:-1]:
            if cell.data_type == "s" and cell.value:
                target_column = cell.column + 1
                for region in merged:
                    if region.min_row <= cell.row <= region.max_row and region.min_col <= cell.column <= region.max_col:
                        target_column = region.max_col + 1
                        break
                if target_column > PREVIEW_COLUMNS:
                    continue
                target_row = cell.row
                for region in merged:
                    if region.min_row <= target_row <= region.max_row and region.min_col <= target_column <= region.max_col:
                        target_row, target_column = region.min_row, region.min_col
                        break
                target = original.cell(target_row, target_column)
                if target is None or target.find(tag("f")) is None:
                    labels.append({"label": str(cell.value)[:120], "label_cell": cell.coordinate,
                                   "anchor": address(target_row, target_column)})
    formulas = []
    formula_count = 0
    for (row, col), cell in original.cells.items():
        formula = cell.find(tag("f"))
        if formula is None:
            continue
        formula_count += 1
        if row <= PREVIEW_ROWS and col <= PREVIEW_COLUMNS:
            cached = cell.find(tag("v"))
            available = cached is not None and (cached.text is not None or cell.get("t") == "str")
            formulas.append({"address": cell.get("r"), "formula": "=" + formula.text if formula.text else None,
                             "cache_status": "available" if available else "unknown",
                             **({"formula_type": formula.get("t")} if formula.get("t") else {})})
    detail = _detail_candidates(rows)
    for relation, part in package.relationships(package.sheets[name]).values():
        if relation.endswith("/table"):
            table = package.root(part)
            left, top, right, bottom = range_boundaries(table.get("ref"))
            detail.append({"kind": "excel_table", "area": table.get("ref"), "name": table.get("displayName"),
                           "header_row": top, "column_range": [left, right], "last_row": bottom})
    return {
        "name": name,
        "state": ws.sheet_state,
        "max_row": ws.max_row,
        "max_column": ws.max_column,
        "preview_bounds": {"rows": PREVIEW_ROWS, "columns": PREVIEW_COLUMNS},
        "merged_ranges": [region.coord for region in merged],
        "field_anchors": labels,
        "detail_candidates": detail,
        "formulas": formulas,
        "formula_count": formula_count,
    }


def _detail_candidates(rows):
    def signature(row):
        return tuple((col, cell.data_type) for col, cell in enumerate(row, 1) if cell.value is not None)

    result = []
    for pattern, contiguous in groupby(enumerate(rows, 1), key=lambda item: signature(item[1])):
        candidates = [row for row, _ in contiguous]
        if len(candidates) < 2 or len(pattern) < 2 or not any(kind in ("n", "f", "d", "b") for _, kind in pattern):
            continue
        first, last = candidates[0], candidates[-1]
        left, right = pattern[0][0], pattern[-1][0]
        result.append({"kind": "repeated_rows", "area": f"{address(first, left)}:{address(last, right)}",
                       "header_row": first - 1 or None, "sample_rows": candidates})
    return result


def fill_template(template_file, mapping, data, *, output_dir, output_name=None, field_contract=None,
                  verify_preview=False, formula_checks=None):
    """填写已授权的本地模板。仅在成品读回通过后返回独立的产物路径。"""
    staged_dir = None
    try:
        source = _source_path(template_file)
        binding = parse_request(TemplateMapping, mapping, "mapping")
        with source.open("rb") as file:
            fingerprint = file_digest(file, "sha256").hexdigest()
            if fingerprint != binding.template_sha256.lower():
                raise TemplateError("template_changed", "模板已改变，请刷新映射", "mapping.template_sha256")
            file.seek(0)
            request_data = parse_request(TemplateData, {} if data is None else data, "data")
            contract = parse_request(FieldContract, field_contract, "field_contract") if field_contract is not None else None
            fields, tables = compile_plan(binding, request_data, contract)
            with ZipFile(file) as original:
                package = XlsxPackage(original)
                expected = render(package, fields, tables)
                checks = _verify_formula_locations(formula_checks or [], tables, expected[1])
                directory = Path(output_dir)
                directory.mkdir(parents=True, exist_ok=True)
                staged_dir = Path(mkdtemp(prefix="excel_", dir=directory))
                staged_file = staged_dir / ".stage.xlsx"
                package.save(staged_file)

        review_fields, targets = [], {}
        if verify_preview:
            for field in fields:
                layout = RowLayout([table for table in tables if table.sheet == field.sheet])
                position = address(layout.row(field.row), field.column)
                targets.setdefault(field.sheet, set()).add(position)
                review_fields.append({"key": field.key, "sheet": field.sheet, "cell": position,
                                      "input": request_data.fields.get(field.key)})
        with ZipFile(staged_file) as artifact:
            readback = verify_product(XlsxPackage(artifact), *expected, preview=verify_preview, field_locations=targets)
        output = staged_dir / _output_name(output_name, source)
        file_size = staged_file.stat().st_size
        staged_file.replace(output)
        result = {
            "success": True,
            "file_name": output.name,
            "file_path": str(output.resolve()),
            "file_size": file_size,
            "table_row_counts": {table.key: len(table.rows) for table in tables},
            "formula_status": "pending_recalculation" if any(expected[1].values()) else "none",
            "template_sha256": fingerprint,
            "renderer_version": RENDERER_VERSION,
            "warnings": [],
        }
        if verify_preview:
            for field in review_fields:
                field.update(readback[field["sheet"]][field["cell"]])
            preview_items = (
                {"sheet": name, "cell": position, "formula": f"={formula[0]}" if formula[0] else None,
                 "cache_status": "pending_recalculation", "reference_check": "matched"}
                for name, cells in expected[1].items() for position, formula in islice(cells.items(), 12)
            )
            result.update(readback=readback, formula_checks=checks, fields=review_fields, formulas=list(islice(preview_items, 100)),
                          table_output_slots={table.key: table.output_slots for table in tables})
        staged_dir = None
        return result
    except TemplateError as exc:
        return exc.as_result()
    except UnsupportedWorkbook as exc:
        return {"success": False, "error_code": "unsupported_format", "error": str(exc)}
    except Exception as exc:
        logger.opt(exception=True).error("[ExcelTemplate] 显式映射填充失败")
        return {"success": False, "error_code": "render_failed", "error": f"模板渲染失败 ({type(exc).__name__})"}
    finally:
        if staged_dir is not None:
            rmtree(staged_dir, ignore_errors=True)


def _output_name(requested, source):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(requested or f"{source.stem}_filled")).strip(" .")
    if name.lower().endswith(".xlsx"):
        name = name[:-5]
    stem = name.encode("utf-8")[:230].decode("utf-8", errors="ignore").strip(" .")
    return f"{stem or 'excel'}.xlsx"


def _verify_formula_locations(checks, tables, formulas):
    results = []
    for index, check in enumerate(checks):
        sheet, cell = check["sheet"], check["cell"]
        issue = f"formula_checks.{index}.cell"
        selected = excel_range(cell, issue)
        layout = RowLayout([table for table in tables if table.sheet == sheet])
        row = layout.row(selected.min_row)
        final = address(row, selected.min_col) if row is not None and selected.min_row == selected.max_row and selected.min_col == selected.max_col else None
        formula = formulas.get(sheet, {}).get(final)
        if formula is None:
            raise TemplateError("invalid_formula_check", "验收目标在成品中没有对应公式", issue, sheet=sheet, cell=cell)
        results.append({**check, "actual_cell": final, "formula": f"={formula[0]}" if formula[0] else None,
                        "cache_status": "pending_recalculation", "reference_check": "matched"})
    return results
