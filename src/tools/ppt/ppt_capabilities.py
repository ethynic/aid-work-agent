"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.ppt_capabilities import (
    COMMANDS as COMMANDS,
    PYTHON_PACKAGES as PYTHON_PACKAGES,
    command_version as command_version,
    get_capabilities as get_capabilities,
    probe_node_renderer as probe_node_renderer,
    probe_playwright as probe_playwright,
)
