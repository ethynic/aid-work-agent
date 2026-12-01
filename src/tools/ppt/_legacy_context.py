"""旧 PPT 工具和直接渲染调用者的会话输出约定。"""

from pathlib import Path


def get_ppt_output_dir() -> Path:
    try:
        from src.core.storage import get_current_conversation_dir

        return get_current_conversation_dir()
    except (ImportError, AttributeError):
        return Path("storage/ppt")
