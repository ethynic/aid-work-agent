"""
Excel 工具核心库

共享的基础功能：
- 常量映射（字体、数字格式）
- 文件操作（ExcelFileHandler）
- 范围解析、自动列宽等工具函数
"""

from typing import Optional, Tuple

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.services.excel.files import ExcelFileHandler, copy_cell_style

# 常见中文字体映射
FONT_MAP = {
    "微软雅黑": "Microsoft YaHei",
    "宋体": "SimSun",
    "黑体": "SimHei",
    "楷体": "KaiTi",
    "仿宋": "FangSong",
    "Microsoft YaHei": "Microsoft YaHei",
    "SimSun": "SimSun",
    "SimHei": "SimHei",
    "KaiTi": "KaiTi",
    "FangSong": "FangSong",
}

# 数字格式映射
NUMBER_FORMATS = {
    "千分位": "#,##0.00",
    "百分比": "0.00%",
    "整数": "#,##0",
    "日期": "yyyy-mm-dd",
    "货币": "¥#,##0.00",
    "文本": "@",
}

# 默认表头样式
DEFAULT_HEADER_FONT = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=11)
DEFAULT_HEADER_FILL = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
DEFAULT_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)


def resolve_font_name(name: str) -> str:
    if not name:
        return name
    return FONT_MAP.get(name, name)


def _resolve_path_via_redis(file_id: str) -> Optional[str]:
    """[已废弃] 薄包装，调用 src.core.storage.resolve_path_via_redis

    保留是为了向后兼容（test 直接从此模块导入 _resolve_path_via_redis）。
    新代码请直接 from src.core.storage import resolve_path_via_redis。
    """
    from src.core.storage import resolve_path_via_redis
    return resolve_path_via_redis(file_id)


def parse_color(color_str: str) -> Optional[str]:
    """解析颜色字符串，返回 6 位 hex（不含 #）"""
    if not color_str:
        return None
    color_str = color_str.lstrip("#")
    if len(color_str) == 6:
        try:
            int(color_str, 16)
            return color_str
        except ValueError:
            return None
    return None


def parse_range(range_str: str) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """
    解析 Excel 范围字符串为行列索引元组。

    "A1:D10" → ((1, 1), (4, 10))  即 (min_col, min_row), (max_col, max_row)
    "A1" → ((1, 1), (1, 1))
    """
    from openpyxl.utils import range_boundaries

    if ":" in range_str:
        min_col, min_row, max_col, max_row = range_boundaries(range_str)
    else:
        col, row = range_boundaries(range_str)
        min_col = max_col = col
        min_row = max_row = row

    return (min_col, min_row), (max_col, max_row)


def auto_column_width(ws, min_width: int = 8, max_width: int = 50, sample_rows: int = 100):
    """自动调整列宽，考虑中文字符宽度（CJK 字符算 2 倍宽度）"""
    for col_cells in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col_cells[0].column)
        for cell in list(col_cells)[:sample_rows]:
            if cell.value is None:
                continue
            val = str(cell.value)
            length = sum(2 if ord(c) > 127 else 1 for c in val)
            max_len = max(max_len, length)

        adjusted = min(max(max_len + 2, min_width), max_width)
        ws.column_dimensions[col_letter].width = adjusted


def apply_table_style(ws, header_row: int = 1, data_start_row: int = 2, data_end_row: int = None):
    """应用默认表格样式：表头加粗蓝色背景、数据区域边框"""
    if data_end_row is None:
        data_end_row = ws.max_row

    max_col = ws.max_column

    # 表头样式
    for col in range(1, max_col + 1):
        cell = ws.cell(row=header_row, column=col)
        cell.font = DEFAULT_HEADER_FONT
        cell.fill = DEFAULT_HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # 数据区域边框
    for row in range(data_start_row, data_end_row + 1):
        for col in range(1, max_col + 1):
            cell = ws.cell(row=row, column=col)
            cell.border = DEFAULT_BORDER
            cell.alignment = Alignment(vertical="center")
