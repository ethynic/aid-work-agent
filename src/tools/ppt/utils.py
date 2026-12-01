"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.utils import (
    add_line as add_line,
    add_page_number as add_page_number,
    add_shape_rect as add_shape_rect,
    add_shape_rounded_rect as add_shape_rounded_rect,
    add_textbox as add_textbox,
    alignment as alignment,
    inches as inches,
    parse_color as parse_color,
    pt as pt,
    set_slide_bg as set_slide_bg,
    truncate_text as truncate_text,
)
