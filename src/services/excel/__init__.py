"""Excel 文件读取服务。"""

from .document import read_document

__all__ = ["read_document", "read_range"]


def __getattr__(name):
    # 文档入口历史上允许 openpyxl 缺失，并在实际读取时给出提示。
    if name == "read_range":
        from .range import read_range

        return read_range
    raise AttributeError(name)
