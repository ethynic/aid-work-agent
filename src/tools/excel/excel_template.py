"""系统模板清单及旧 Excel 模板填充入口。"""

import json
from pathlib import Path
from typing import Any, Dict, List

from src.services.excel.placeholders import VAR_PATTERN, detect_variables, fill_template


def list_templates() -> List[Dict[str, Any]]:
    """列出可用的系统 Excel 模板"""
    template_dir = Path("storage/excel_templates")
    if not template_dir.exists():
        return []

    templates = []
    for xlsx_file in sorted(template_dir.glob("*.xlsx")):
        info = {"name": xlsx_file.stem, "file": str(xlsx_file)}

        # 检查是否有元数据文件
        json_file = xlsx_file.with_suffix(".json")
        if json_file.exists():
            try:
                meta = json.loads(json_file.read_text(encoding="utf-8"))
                info.update(meta)
            except json.JSONDecodeError:
                pass

        # 自动检测模板中的变量
        try:
            detected = detect_variables(str(xlsx_file))
            info["variable_count"] = detected.get("variable_count", 0)
            info["variables"] = list(detected.get("variables", {}).keys())
        except Exception:
            pass

        templates.append(info)

    return templates
