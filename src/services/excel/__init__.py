"""Excel 工作簿服务。"""

from .document import read_document

__all__ = ["read_document", "read_range", "inspect_template", "fill_template"]


def __getattr__(name):
    # 文档入口历史上允许 openpyxl 缺失，并在实际读取时给出提示。
    if name == "read_range":
        from .range import read_range

        return read_range
    if name in ("inspect_template", "fill_template"):
        from . import template

        return getattr(template, name)
    raise AttributeError(name)
