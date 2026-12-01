"""excel_process 本地与远程入口共用的旧读取投影。"""

from typing import Any, Dict

from .document import ExcelReader


def read_tool_data(file_path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    sheet_name = params.get("sheet_name")
    cell_range = params.get("range")
    include_formulas = params.get("include_formulas", False)
    if cell_range or include_formulas:
        from .range import read_sheet

        return read_sheet(file_path, sheet_name, cell_range, include_formulas)
    return ExcelReader().read_excel_document(str(file_path), sheet_name)
