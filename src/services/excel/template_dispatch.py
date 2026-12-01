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


async def inspect_template_async(template_file: str | Path, *, context=None, structured_errors=False) -> dict[str, Any]:
    """检查已通过调用方授权的模板。远程模式接收共享卷绝对路径。"""
    if not excel_remote_enabled():
        from .template import inspect_template

        return await asyncio.to_thread(inspect_template, template_file)
    return await _dispatch("inspect_template", {"template_file": str(template_file)}, context, structured_errors)


async def fill_template_async(template_file: str | Path, mapping, data, *, context=None, structured_errors=False,
                              **options) -> dict[str, Any]:
    """配置后台和已发布模板共用已授权文件的确定性渲染调度。"""
    if not excel_remote_enabled():
        from .template import fill_template

        return await asyncio.to_thread(fill_template, template_file, mapping, data, **options)
    params = {"template_file": str(template_file), "mapping": mapping, "data": data, **options}
    if params.get("output_dir") is not None:
        params["output_dir"] = str(params["output_dir"])
    return await _dispatch("fill_template_render", params, context, structured_errors)


async def _dispatch(handler, params, context, structured_errors):
    from src.services.heavy_tool_service import client
    from src.services.heavy_tool_service.client import HeavyToolBusy, HeavyToolUnavailable
    from src.tools.context import current_tool_execution_context

    context = context if context is not None else current_tool_execution_context()
    # 工作区授权已在调用端完成，远程 HTTP 只需校验实际传入的文件路径。
    remote_context = context.derive(skill_workdir=None) if context is not None else None
    try:
        return await client.execute(
            tool="excel_process", handler=handler, params=params, context=remote_context,
        )
    except HeavyToolBusy as exc:
        logger.warning(f"[ExcelTemplate] 重工具服务繁忙 {handler}: {exc}")
        code, message = "processor_busy", str(exc)
    except HeavyToolUnavailable as exc:
        logger.error(f"[ExcelTemplate] 重工具服务不可用 {handler}: {exc}")
        code, message = "processor_unavailable", "处理未完成，请稍后重试"
    result = {"success": False, "error": message}
    if structured_errors:
        result["error_code"] = code
    return result
