"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.themes import (
    DEFAULT_THEME_ID as DEFAULT_THEME_ID,
    PptTheme as PptTheme,
    format_theme_catalog as format_theme_catalog,
    get_ppt_theme as get_ppt_theme,
)
