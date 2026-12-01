"""Excel 表格投影与精确坐标读取。"""

import csv
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Optional

import openpyxl
from loguru import logger
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.xml.constants import SHEET_MAIN_NS
from openpyxl.xml.functions import iterparse

from .document import MAX_NORMAL_ROWS, STREAM_EMPTY_TAIL, STREAM_MAX_SCAN_ROWS

# 坐标结果逐格返回元数据。限制返回格数，不限制单格可定位的行号。
MAX_COORDINATE_CELLS = 20000
_CELL_TYPES = {
    "s": "string",
    "str": "string",
    "inlineStr": "string",
    "n": "number",
    "b": "boolean",
    "d": "date",
    "e": "error",
}
_SHEET_TAG = f"{{{SHEET_MAIN_NS}}}"


def read_range(file_path: str, sheet_name: Optional[str] = None,
               cell_range: Optional[str] = None, *, projection: str = "cells",
               include_formulas: bool = False) -> Dict[str, Any]:
    """读取 A1 坐标，或用 table 投影读取表头和数据行。

    cells 要求明确给出 Sheet 和范围，按行返回每个坐标（包括空格），
    公式格的 value 是已有缓存，cache_status 说明缓存是否可用。
    include_formulas 仅用于 table 投影，控制其读取公式文本还是缓存值。
    """
    if projection not in ("cells", "table"):
        return {"success": False, "error": f"不支持的读取投影: {projection}"}
    return _read_range(file_path, sheet_name, cell_range, projection, include_formulas)


def read_sheet(file_path: str, sheet_name: Optional[str] = None,
               cell_range: Optional[str] = None,
               include_formulas: bool = False) -> Dict[str, Any]:
    """兼容旧工具的表头投影、活动表回退和 CSV 读取。"""
    return _read_range(file_path, sheet_name, cell_range, "table", include_formulas, legacy=True)


def _read_range(file_path, sheet_name, cell_range, projection, include_formulas, *, legacy=False):
    src = Path(file_path)
    if not src.exists():
        return {"success": False, "error": f"文件不存在: {file_path}"}

    extension = src.suffix.lower()
    if extension == ".csv":
        if projection == "cells":
            return {"success": False, "error": "CSV 仅支持表格投影，不支持 Sheet 和 A1 坐标读取"}
        return _read_csv(src)
    if extension == ".xls":
        return {"success": False, "error": "不支持 .xls 格式，请转换为 .xlsx 后重试"}
    if extension not in (".xlsx", ".xlsm"):
        return {"success": False, "error": f"不支持的文件格式: {extension.lstrip('.') or 'unknown'}"}

    coordinates = projection == "cells"
    if coordinates and not sheet_name:
        return {"success": False, "error": "坐标读取需要指定 Sheet 名称和 A1 范围"}

    try:
        bounds = None
        if not legacy and (cell_range or coordinates):
            bounds = _a1_bounds(cell_range)
            if coordinates and bounds.size["rows"] * bounds.size["columns"] > MAX_COORDINATE_CELLS:
                return {
                    "success": False,
                    "error": f"坐标范围超过 {MAX_COORDINATE_CELLS} 格，请拆分后读取",
                }

        data_only = not (coordinates or include_formulas)
        with closing(openpyxl.load_workbook(src, data_only=data_only, read_only=True)) as wb:
            sheets = wb.sheetnames
            if sheet_name in sheets:
                ws = wb[sheet_name]
            elif not legacy and sheet_name is not None:
                return {
                    "success": False,
                    "error": f"工作表不存在: {sheet_name}，可用工作表: {', '.join(sheets)}",
                    "sheet_names": sheets,
                }
            else:
                ws = wb.active

            if coordinates:
                return _read_cells(src, ws, bounds)
            table_bounds = bounds.bounds if bounds else _table_bounds(ws, cell_range)
            return _read_table(src, ws, sheets, table_bounds, include_formulas)
    except Exception as e:
        logger.opt(exception=True).error(f"[ExcelReader] 读取失败: {e}")
        return {"success": False, "error": f"读取 Excel 失败: {e}"}


def _a1_bounds(cell_range) -> CellRange:
    error = "请指定有效的 A1 单元格或矩形范围（如 A1 或 A1:D10）"
    if not cell_range:
        raise ValueError(error)
    try:
        min_col, min_row, max_col, max_row = range_boundaries(cell_range)
    except (TypeError, ValueError):
        raise ValueError(error) from None
    if not (
        all(v is not None for v in (min_col, min_row, max_col, max_row))
        and 1 <= min_col <= max_col <= 16384
        and 1 <= min_row <= max_row <= 1048576
    ):
        raise ValueError(error)
    return CellRange(min_col=min_col, min_row=min_row, max_col=max_col, max_row=max_row)


def _table_bounds(ws, cell_range):
    if cell_range:
        if ":" not in cell_range:
            return _a1_bounds(cell_range).bounds
        return range_boundaries(cell_range)
    max_row = ws.max_row or 1
    max_col = ws.max_column or 1
    if max_row > MAX_NORMAL_ROWS or max_col > MAX_NORMAL_ROWS:
        true_rows, true_cols = _bounded_dimensions(ws)
        max_row, max_col = min(max_row, true_rows), min(max_col, true_cols)
    return 1, 1, max_col, max_row


def _bounded_dimensions(ws) -> tuple:
    """用于兼容表格投影的 used range 膨胀防护。"""
    true_max_row = 0
    true_max_col = 0
    empty_streak = 0
    for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        has_data = False
        for col_idx, value in enumerate(row, start=1):
            if value is not None and value != "":
                has_data = True
                true_max_col = max(true_max_col, col_idx)
        if has_data:
            true_max_row = row_idx
            empty_streak = 0
        elif true_max_row:
            empty_streak += 1
            if empty_streak >= STREAM_EMPTY_TAIL:
                break
        if row_idx >= STREAM_MAX_SCAN_ROWS:
            break
    return max(true_max_row, 1), max(true_max_col, 1)


def _read_table(src, ws, sheets, bounds, include_formulas):
    min_col, min_row, max_col, max_row = bounds
    headers = []
    rows = []
    formulas = {}
    for row_idx, row in enumerate(ws.iter_rows(
        min_row=min_row, max_row=max_row,
        min_col=min_col, max_col=max_col,
    )):
        values = []
        for cell in row:
            value = cell.value
            values.append("" if value is None else value)
            if include_formulas and isinstance(value, str) and value.startswith("="):
                formulas[cell.coordinate] = value
        if row_idx == 0:
            headers = [str(v) if v else "" for v in values]
        elif any(value != "" for value in values):
            rows.append(values)

    return {
        "success": True,
        "file_name": src.name,
        "sheets": sheets,
        "active_sheet": ws.title,
        "headers": headers,
        "rows": rows,
        "row_count": len(rows),
        "column_count": len(headers),
        # 原 read_only 表格投影不含合并区；坐标投影提供真实锚点和范围。
        "merged_cells": [],
        **({"formulas": formulas} if include_formulas else {}),
    }


def _read_cells(src, ws, bounds):
    merged_ranges, empty_string_caches = _sheet_metadata(ws, bounds)
    anchors = {}
    for merged in merged_ranges:
        anchor = f"{get_column_letter(merged.min_col)}{merged.min_row}"
        for row in range(max(merged.min_row, bounds.min_row), min(merged.max_row, bounds.max_row) + 1):
            for col in range(max(merged.min_col, bounds.min_col), min(merged.max_col, bounds.max_col) + 1):
                anchors[row, col] = anchor

    cells = []
    has_formulas = False
    for row, col, cell in _positioned_cells(ws, bounds):
        address = f"{get_column_letter(col)}{row}"
        record = {
            "address": address,
            "type": "blank",
            "value": None,
            "style_id": getattr(cell, "_style_id", 0),
            "number_format": getattr(cell, "number_format", None) or "General",
        }
        anchor = anchors.get((row, col))
        if anchor is not None:
            record["merge_anchor"] = anchor
        if anchor is not None and anchor != address:
            record["type"] = "merged"
        elif cell is not None and cell.data_type == "f":
            formula = cell.value
            record["type"] = "formula"
            record["formula"] = formula if isinstance(formula, str) else getattr(formula, "text", None)
            record["cache_status"] = "unknown"
            has_formulas = True
        elif cell is not None and cell.value is not None:
            record["type"] = _CELL_TYPES[cell.data_type]
            record["value"] = cell.value
        cells.append(record)

    if has_formulas:
        with closing(openpyxl.load_workbook(src, data_only=True, read_only=True)) as cached_wb:
            cache_sheet = cached_wb[ws.title]
            for index, (_, _, cached_cell) in enumerate(_positioned_cells(cache_sheet, bounds)):
                record = cells[index]
                if record["type"] != "formula":
                    continue
                cached_value = cached_cell.value if cached_cell is not None else None
                if cached_value is None and record["address"] in empty_string_caches:
                    cached_value = ""
                if cached_value is not None:
                    record["value"] = cached_value
                    record["cache_status"] = "available"

    return {
        "success": True,
        "file_name": src.name,
        "sheet_name": ws.title,
        "range": bounds.coord,
        "cells": cells,
        "merged_cells": [merged.coord for merged in merged_ranges],
    }


def _positioned_cells(ws, bounds):
    """read_only 省略文件末尾空行，按请求范围补齐这些坐标。"""
    with closing(ws.iter_rows(
        min_row=bounds.min_row, max_row=bounds.max_row,
        min_col=bounds.min_col, max_col=bounds.max_col,
    )) as rows:
        for row_idx in range(bounds.min_row, bounds.max_row + 1):
            row = next(rows, ())
            for col_idx in range(bounds.min_col, bounds.max_col + 1):
                offset = col_idx - bounds.min_col
                yield row_idx, col_idx, row[offset] if offset < len(row) else None


def _sheet_metadata(ws, bounds):
    """流式读取合并区和 Excel 已缓存的空字符串，不加载整个工作表到内存。"""
    merged_ranges = []
    empty_string_caches = set()
    sheet_data = None
    with ws._get_source() as source:
        for event, element in iterparse(source, ("start", "end")):
            if event == "start":
                if element.tag == _SHEET_TAG + "sheetData":
                    sheet_data = element
                continue
            if element.tag == _SHEET_TAG + "row":
                row = int(element.get("r", 0))
                if not row or bounds.min_row <= row <= bounds.max_row:
                    for cell in element:
                        if cell.get("t") != "str" or cell.find(_SHEET_TAG + "f") is None:
                            continue
                        cached = cell.find(_SHEET_TAG + "v")
                        address = cell.get("r")
                        if cached is not None and cached.text is None and address:
                            cell_row, column = coordinate_to_tuple(address)
                            if bounds.min_row <= cell_row <= bounds.max_row and bounds.min_col <= column <= bounds.max_col:
                                empty_string_caches.add(address)
                sheet_data.remove(element)
            elif element.tag == _SHEET_TAG + "mergeCell":
                merged = CellRange(element.get("ref"))
                if not merged.isdisjoint(bounds):
                    merged_ranges.append(merged)
    return merged_ranges, empty_string_caches


def _read_csv(file_path: Path) -> Dict[str, Any]:
    """读取 CSV 整表，兼容已有编码和方言探测。"""
    try:
        for encoding in ("utf-8-sig", "utf-8", "gbk", "gb2312", "latin-1"):
            try:
                with file_path.open("r", encoding=encoding) as f:
                    sample = f.read(4096)
                    f.seek(0)
                    try:
                        dialect = csv.Sniffer().sniff(sample)
                    except csv.Error:
                        dialect = csv.excel
                    csv_rows = list(csv.reader(f, dialect))
                    break
            except UnicodeDecodeError:
                continue
        else:
            return {"success": False, "error": "无法识别 CSV 编码格式"}

        headers = csv_rows[0] if csv_rows else []
        rows = [row for row in csv_rows[1:] if any(cell.strip() for cell in row)]
        return {
            "success": True,
            "file_name": file_path.name,
            "sheets": ["CSV"],
            "active_sheet": "CSV",
            "headers": headers,
            "rows": rows,
            "row_count": len(rows),
            "column_count": len(headers),
            "merged_cells": [],
        }
    except Exception as e:
        logger.opt(exception=True).error(f"[ExcelReader] CSV 读取失败: {e}")
        return {"success": False, "error": f"读取 CSV 失败: {e}"}
