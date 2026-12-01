"""Excel 文件与样式操作。"""

import uuid
from copy import copy
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import openpyxl
from loguru import logger


def copy_cell_style(src_cell, dst_cell):
    """复制单元格的所有样式"""
    if src_cell.has_style:
        dst_cell.font = copy(src_cell.font)
        dst_cell.border = copy(src_cell.border)
        dst_cell.fill = copy(src_cell.fill)
        dst_cell.number_format = src_cell.number_format
        dst_cell.protection = copy(src_cell.protection)
        dst_cell.alignment = copy(src_cell.alignment)


class ExcelFileHandler:
    """Excel 文件操作管理"""

    @staticmethod
    def save_temp(wb: openpyxl.Workbook, file_name: Optional[str] = None,
                  output_dir: Optional[str] = None) -> Dict[str, Any]:
        """将 Workbook 保存到指定目录或用户会话目录"""
        if output_dir:
            save_dir = Path(output_dir)
        else:
            save_dir = ExcelFileHandler.get_session_dir()

        save_dir.mkdir(parents=True, exist_ok=True)

        if not file_name:
            file_name = f"excel_{uuid.uuid4().hex[:8]}.xlsx"
        elif not file_name.endswith(".xlsx") and not file_name.endswith(".csv"):
            file_name += ".xlsx"

        output_path = save_dir / file_name
        if output_path.exists():
            output_path = save_dir / f"{output_path.stem}_{uuid.uuid4().hex[:8]}{output_path.suffix}"
        wb.save(str(output_path))

        file_size = output_path.stat().st_size
        return {
            "file_path": str(output_path.absolute()),
            "file_size": file_size,
        }

    @staticmethod
    def get_session_dir() -> Path:
        """获取当前用户会话的文件存储目录（遵循租户附件存储规范）

        路径: storage/tenants/{tenant_id}/conversation/
        无租户时: storage/tenants/_anonymous/conversation/
        """
        from src.core.storage import get_current_conversation_dir
        from src.tools.context import current_tool_execution_context
        if current_tool_execution_context() is not None:
            return get_current_conversation_dir()
        try:
            return get_current_conversation_dir()
        except Exception as e:
            logger.warning(f"[ExcelFileHandler] 获取会话目录失败，使用临时目录: {e}")
            import tempfile
            return Path(tempfile.mkdtemp(prefix="excel_"))

    @staticmethod
    def copy_and_open(file_path: str) -> Tuple[openpyxl.Workbook, Dict[str, Any]]:
        """打开文件（不修改原文件，返回 Workbook 对象）"""
        src = Path(file_path)
        if not src.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        wb = openpyxl.load_workbook(str(src))
        info = {
            "original_path": str(src.absolute()),
            "original_name": src.name,
            "original_size": src.stat().st_size,
        }
        return wb, info

    @staticmethod
    def resolve_path(file_path: str) -> str:
        """解析文件路径（支持相对路径或 file_id）

        查找顺序：
        1. 原路径直接命中（含绝对路径）
        2. Redis 元数据命中（file_id -> uploaded_file:{file_id}.path，最可靠）
        3. 磁盘全场景扫描兜底（storage/tenants/{tenant}/{scene}/，命中后回写 Redis 自愈）
        """
        p = Path(file_path)
        # 防路径穿越：含 .. 的相对路径不得进行 exists 检查或路径拼接
        # （Path.exists() 和 Path()/.. 都会自动 resolve 后命中项目外系统文件）
        if not p.is_absolute() and ".." in p.parts:
            return str(p.absolute())
        if p.exists():
            return str(p.absolute())

        # Redis 元数据 + 磁盘全场景扫描兜底：file_id 上传时写了 uploaded_file:{file_id}
        # 元数据；元数据丢失（迁移/过期）时按文件名主干全场景扫描磁盘并自愈回写
        try:
            from src.core.storage import resolve_uploaded_file_path
            resolved = resolve_uploaded_file_path(file_path)
            if resolved:
                return resolved
        except (ImportError, AttributeError):
            pass
        return str(p.absolute())

    @staticmethod
    def detect_file_type(file_path: str) -> str:
        """检测文件类型（xlsx/csv/json）"""
        path = Path(file_path)
        ext = path.suffix.lower()
        if ext in (".xlsx", ".xlsm"):
            return "xlsx"
        elif ext == ".csv":
            return "csv"
        elif ext == ".json":
            return "json"
        elif ext == ".xls":
            return "xls"
        return ext.lstrip(".") or "unknown"
