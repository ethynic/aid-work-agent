"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.theme import (
    CANVAS_HEIGHT as CANVAS_HEIGHT,
    CANVAS_WIDTH as CANVAS_WIDTH,
    FONT_SIZES as FONT_SIZES,
    PAGE_NUMBER_X as PAGE_NUMBER_X,
    PAGE_NUMBER_Y as PAGE_NUMBER_Y,
    PPTTheme as PPTTheme,
    SAFE_MARGIN as SAFE_MARGIN,
    auto_select_theme as auto_select_theme,
    get_theme as get_theme,
    list_themes as list_themes,
)
