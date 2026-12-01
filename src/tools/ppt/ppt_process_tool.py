"""Agent 工具入口与旧请求、交付约定。"""

import asyncio
from pathlib import Path
from typing import Any, Dict

from pydantic import Field, ValidationError, model_validator

from src.services.ppt import PptContext, PptRequest, PptResult, PptService
from src.services.ppt.models import ImageAssetInput as ImageAssetInput
from src.services.ppt.vi_models import PptOperation, VI_REQUEST_MODELS
from src.tools.base import BaseTool
from src.tools.ppt._legacy_context import get_ppt_output_dir
from src.tools.ppt.template_analysis_view import template_analysis_view


class PptProcessInput(PptRequest):
    operation: PptOperation | None = Field(
        None, description="generate（默认），generate_vi，analyze_template，fill_template，edit"
    )
    slides: list[dict[str, Any]] | None = Field(
        None, description="generate_vi 的原生版式页，每页含 role 和该版式所需槽位"
    )
    template: str | None = Field(None, description="VI/分析/填充用 .pptx 模板路径")
    analysis_cursor: str | None = Field(
        None,
        pattern=r"^(catalog:[0-9]{1,9}|(slides|layouts):[0-9]{1,9}(:[0-9]{1,9}){0,2})$",
        description="仅 analyze_template 使用。大模板先返回目录，传 next_cursor 或 slides:0 / layouts:0 按零基索引读取。",
    )
    brand: str | None = Field(None, description="可选品牌色，六位十六进制 HEX")
    accent: str | None = Field(None, description="可选强调色，六位十六进制 HEX")
    preview: bool | None = Field(None, description="是否生成逐页 VI PNG 预览")
    embed_fonts: bool | None = Field(None, description="是否嵌入商用免费字体")
    deck_spec: dict[str, Any] | None = Field(None, description="fill_template 的模板页/占位符指令")
    keep_template_slides: bool | None = Field(None, description="填充时是否保留原模板页")
    source: str | None = Field(None, description="edit 使用的 .pptx 原稿")
    ops: list[dict[str, Any]] | None = Field(None, description="edit 顺序应用的操作列表，页码从 1 开始")
    palette: dict[str, str] | None = Field(None, description="edit 可指定 gold/top/bottom 颜色")

    @model_validator(mode="after")
    def require_content_or_file(self):
        if self.operation in (None, "generate"):
            return super().require_content_or_file()
        return self


TOOL_DESCRIPTION = """PPT生成工具。根据用户需求生成可编辑的 PowerPoint 演示文稿(.pptx)。

⚠️ 触发规则 — 遇到以下场景必须调用本工具：
- 用户要求生成、制作、创建 PPT/PPTX/演示文稿/幻灯片
- 用户提供主题或内容，要求生成 PPT
- 用户上传了 .pptx 模板并要求基于模板生成
不要自己生成文件内容，一律交给本工具。

调用方式：
- 优先将操作要求放在 instruction，将主题、Markdown 大纲、HTML 或规格正文放在 content
- 经营材料传原始数值、期间、单位和出处。转写结论前逐项核对真实基期和变化次数；上期缺失的首个观测只作基线，有 N 个相邻观测时只有 N−1 个相邻变化。区间增减写明起止期，页标题和总结与数据表使用同一基期。长文保留责任人、汇报对象、期限及证据。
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
- 显式操作可用：generate_vi（slides，可选 template/brand/accent/preview/embed_fonts），
  analyze_template（template），fill_template（template/deck_spec/keep_template_slides），
  edit（source/ops，可选 palette）。模板和原稿先用 cp 或 checkout_session_file 备好再传路径。
  分析返回可填对象信息；大模板按 analysis_cursor 读取来源页或版式。结构化制作和编辑直接渲染。
  preview_file_paths 可逐页交付。
工具会自动判断默认生成模式。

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
        from src.tools.context import current_tool_execution_context
        from src.tools.ppt.image_assets import resolve_tenant_root

        try:
            payload = self.InputModel.model_validate(kwargs)
        except ValidationError as error:
            return {"success": False, "error": self._format_validation_error(error)}

        if request_model := VI_REQUEST_MODELS.get(payload.operation):
            try:
                request = request_model.model_validate(payload.model_dump(exclude_none=True))
            except ValidationError as error:
                field = ".".join(map(str, error.errors()[0]["loc"]))
                return {"success": False, "error": f"{payload.operation} 参数无效：{field}"}
        else:
            request = PptRequest.model_validate(payload.model_dump(include=set(PptRequest.model_fields)))

        try:
            output_dir = await asyncio.to_thread(self._get_output_dir)
        except (OSError, ValueError):
            return {"success": False, "error": "PPT生成失败，请检查输入内容或稍后重试"}

        tool_context = current_tool_execution_context()
        workspace = Path(tool_context.skill_workdir) if tool_context and tool_context.skill_workdir else None
        context = PptContext(
            output_dir=output_dir,
            image_root=Path(resolve_tenant_root()),
            planner=self._get_planner,
            asset_roots=(workspace,) if workspace is not None else (),
        )
        result = await self._service.process(request, context)
        if result.success and result.mode == "analyze_template":
            return template_analysis_view(result.details["analysis"], payload.analysis_cursor)
        return self._tool_result(result)

    @staticmethod
    def _tool_result(result: PptResult) -> Dict[str, Any]:
        response = {"success": result.success}
        for field in ("error", "qa_summary", "alternate_qa_summary", "warnings"):
            if (value := getattr(result, field)) is not None:
                response[field] = value
        if result.details:
            response.update(result.details)
        if result.partial:
            response["partial"] = True
        if not result.success or not result.artifacts:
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
        elif result.mode == "edit":
            message = "已部分应用 PPT 编辑操作" if result.partial else "已应用 PPT 编辑操作"
        else:
            message = f"已生成PPT，共 {result.slide_count} 页"
            if result.image_slide_count is not None:
                message += f"，编排图片 {result.image_slide_count} 页"
        if previews := [item.path for item in result.artifacts if item.role == "preview"]:
            response["preview_file_paths"] = previews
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
        if "analysis_cursor" in invalid_fields:
            return "analysis_cursor 无效，请使用分析结果返回的 next_cursor，或 slides:0、layouts:0"
        if "operation" in invalid_fields:
            return "operation 不受支持，请使用 generate、generate_vi、analyze_template、fill_template 或 edit"
        if "content_type" in invalid_fields:
            return "content_type 不受支持，请使用 auto、text、markdown、html 或 slide_deck_spec"
        if "export_mode" in invalid_fields:
            return "export_mode 不受支持，请使用 high_fidelity、editable 或 both"
        if any(field.split(".", 1)[0] == "images" for field in invalid_fields):
            return "images 参数无效：每项必须包含 path、title（图片标题）与 caption（图片说明），且不能为空"
        return "请提供主题或内容（content/context），或提供模板文件（file_paths）"
