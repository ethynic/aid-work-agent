"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.layout_registry import (
    Frame as Frame,
    LAYOUT_IDS as LAYOUT_IDS,
    LAYOUT_REGISTRY as LAYOUT_REGISTRY,
    LayoutDefinition as LayoutDefinition,
    TextDensity as TextDensity,
    get_layout as get_layout,
)
