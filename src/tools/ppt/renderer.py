"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.renderer import (
    NodePptRenderer as NodePptRenderer,
    PptRendererError as PptRendererError,
)
