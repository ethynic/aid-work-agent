"""Agent 工具入口与旧请求、交付约定。"""

import asyncio
from pathlib import Path
from typing import Any, Dict

from pydantic import ValidationError

from src.services.ppt import PptContext, PptRequest, PptResult, PptService
from src.services.ppt.models import ImageAssetInput as ImageAssetInput
from src.tools.base import BaseTool
from src.tools.ppt._legacy_context import get_ppt_output_dir


class PptProcessInput(PptRequest):
    pass


TOOL_DESCRIPTION = """PPT生成工具。根据用户需求生成可编辑的 PowerPoint 演示文稿(.pptx)。

⚠️ 触发规则 — 遇到以下场景必须调用本工具：
- 用户要求生成、制作、创建 PPT/PPTX/演示文稿/幻灯片
- 用户提供主题或内容，要求生成 PPT
- 用户上传了 .pptx 模板并要求基于模板生成
不要自己生成文件内容，一律交给本工具。

调用方式：
- 优先将操作要求放在 instruction，将主题、Markdown 大纲、HTML 或规格正文放在 content
- 不要把完整指令和正文混入 context；context 仅兼容旧调用
- HTML 转换必须传 content_type="html"，export_mode 可选：
  · high_fidelity：高保真整页截图版
  · editable：尽量可编辑版
  · both：同时返回可编辑版 file_path 和高保真版 alternate_file_path
- output_name 指定业务文件名
- 模板或 HTML 文件必须先位于当前 workspace，再将路径放入 file_paths；
  外部/临时文件先调用
  cp(source_file_path="<来源路径>", file_path="workspace/<文件名>",
     register_download=false, visible=false)，再使用 cp 返回的新路径
- images：随内容嵌入的图片资产列表（如 analyze_data 返回的图表 artifacts），每项含
  path（本租户存储内的图片文件路径，如 artifacts 的 download_path）、title（图片标题）、
  caption（图片说明：该图展示什么数据、支撑什么结论，三项必填）；图片将以 image 页
  编排进 PPT，仅主题/大纲模式支持
工具会自动判断模式并生成PPT。

📦 生成文件后必须用 cp 注册下载（重要）：
本工具生成 .pptx 文件后（返回结果中含 file_path），必须紧接着调用 cp 工具完成交付，
用户才能在前端看到并下载：
    cp(source_file_path="<本工具返回的 file_path>", display_name="<面向用户的业务文件名>")
cp 会把文件复制到下载目录、在前端对话中展示下载卡片。
display_name 必须使用用户能理解的业务文件名，不要使用工具临时文件名。
both 模式还会返回 alternate_file_path，必须对两条路径分别调用 cp，并分别提供业务化 display_name。
工具返回失败时不得声称文件已生成。"""


class PptProcessTool(BaseTool):
    name = "ppt_process"
    description = TOOL_DESCRIPTION
    display_name = "PPT生成"
    category = "file"
    InputModel = PptProcessInput

    def __init__(self):
        super().__init__()
        self._planner = None
        self._service = PptService()

    def _get_planner(self):
        if self._planner is None:
            from src.tools.ppt.planner import PPTPlanner

            self._planner = PPTPlanner()
        return self._planner

    def _get_output_dir(self) -> Path:
        return get_ppt_output_dir()

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from src.tools.ppt.image_assets import resolve_tenant_root

        try:
            payload = self.InputModel.model_validate(kwargs)
        except ValidationError as error:
            return {"success": False, "error": self._format_validation_error(error)}

        try:
            output_dir = await asyncio.to_thread(self._get_output_dir)
        except (OSError, ValueError):
            return {"success": False, "error": "PPT生成失败，请检查输入内容或稍后重试"}

        context = PptContext(
            output_dir=output_dir,
            image_root=Path(resolve_tenant_root()),
            planner=self._get_planner,
        )
        result = await self._service.process(payload, context)
        return self._tool_result(result)

    @staticmethod
    def _tool_result(result: PptResult) -> Dict[str, Any]:
        response = {"success": result.success}
        for field in ("error", "qa_summary", "alternate_qa_summary", "warnings"):
            if (value := getattr(result, field)) is not None:
                response[field] = value
        if not result.success:
            return response

        response["file_path"] = result.artifacts[0].path
        response["slide_count"] = result.slide_count
        if result.mode == "template":
            message = f"已基于模板生成PPT，共 {result.slide_count} 页"
        elif result.mode == "html_to_pptx":
            message = f"已生成 HTML PPTX，共 {len(result.screenshots or [])} 页"
            response["export_mode"] = result.export_mode
            response["screenshots"] = result.screenshots
            if len(result.artifacts) > 1:
                response["alternate_file_path"] = result.artifacts[1].path
        else:
            message = f"已生成PPT，共 {result.slide_count} 页"
            if result.image_slide_count is not None:
                message += f"，编排图片 {result.image_slide_count} 页"
        if result.mode != "template":
            response["renderer"] = result.renderer
        response["message"] = message
        return response

    @staticmethod
    def _format_validation_error(error: ValidationError) -> str:
        """将 schema 错误映射为稳定、脱敏的用户提示。"""
        invalid_fields = {
            str(item["loc"][0])
            for item in error.errors()
            if item.get("loc")
        }
        if "content_type" in invalid_fields:
            return "content_type 不受支持，请使用 auto、text、markdown、html 或 slide_deck_spec"
        if "export_mode" in invalid_fields:
            return "export_mode 不受支持，请使用 high_fidelity、editable 或 both"
        if any(field.split(".", 1)[0] == "images" for field in invalid_fields):
            return "images 参数无效：每项必须包含 path、title（图片标题）与 caption（图片说明），且不能为空"
        return "请提供主题或内容（content/context），或提供模板文件（file_paths）"
