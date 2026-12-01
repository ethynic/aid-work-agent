"""excel_process 本地与远程入口共用的旧读取投影。"""

from datetime import date, time, timedelta
from typing import Any, Dict

from .document import ExcelReader


def _wire_values(value):
    """Keep the old read layout while making Excel temporal values JSON serializable."""
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, dict):
        return {key: _wire_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_wire_values(item) for item in value]
    return value


def read_tool_data(file_path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    sheet_name = params.get("sheet_name")
    cell_range = params.get("range")
    include_formulas = params.get("include_formulas", False)
    if cell_range or include_formulas:
        from .range import read_sheet

        return _wire_values(read_sheet(file_path, sheet_name, cell_range, include_formulas))
    return _wire_values(ExcelReader().read_excel_document(str(file_path), sheet_name))
