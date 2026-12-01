"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.ppt_config import (
    PPTConfig as PPTConfig,
    SUPPORTED_RENDERERS as SUPPORTED_RENDERERS,
    get_ppt_config as get_ppt_config,
)
