"""在调用端按现有重工具配置调度已经授权的 Excel 模板检查。"""

import asyncio
from pathlib import Path
from typing import Any

from loguru import logger

from src.services.heavy_tool_service.config import is_remote_mode


def excel_remote_enabled() -> bool:
    if not is_remote_mode():
        return False
    try:
        from src.config.settings import settings

        return "excel_process" in set(settings.agent_runner.heavy_tools or [])
    except Exception:
        return False


async def inspect_template_async(template_file: str | Path, *, context=None) -> dict[str, Any]:
    """检查已通过调用方授权的模板。远程模式接收共享卷绝对路径。"""
    if not excel_remote_enabled():
        from .template import inspect_template

        return await asyncio.to_thread(inspect_template, template_file)

    from src.services.heavy_tool_service import client
    from src.services.heavy_tool_service.client import HeavyToolBusy, HeavyToolUnavailable
    from src.tools.context import current_tool_execution_context

    context = context if context is not None else current_tool_execution_context()
    # 工作区授权已在调用端完成，远程 HTTP 只需校验实际传入的文件路径。
    remote_context = context.derive(skill_workdir=None) if context is not None else None
    try:
        return await client.execute(
            tool="excel_process", handler="inspect_template",
            params={"template_file": str(template_file)}, context=remote_context,
        )
    except HeavyToolBusy as exc:
        logger.warning(f"[ExcelTemplate] 重工具服务繁忙 inspect_template: {exc}")
        return {"success": False, "error": str(exc)}
    except HeavyToolUnavailable as exc:
        logger.error(f"[ExcelTemplate] 重工具服务不可用 inspect_template: {exc}")
        return {"success": False, "error": "处理未完成，请稍后重试"}
