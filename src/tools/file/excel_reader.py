"""兼容旧 Excel 文档读取入口。"""

from pathlib import Path

from src.services.excel.document import (
    MAX_NORMAL_ROWS,
    STREAM_EMPTY_TAIL,
    STREAM_MAX_DATA_ROWS,
    STREAM_MAX_SCAN_ROWS,
    ExcelReader,
)


def is_excel_document(file_path: str) -> bool:
    return Path(file_path).suffix.lower() in (".xlsx", ".xls")
