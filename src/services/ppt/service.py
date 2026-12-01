"""通用 PPT 生成、转换与交付质检。"""

import asyncio
import json
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from pydantic import ValidationError

from src.services.ppt.image_assets import (
    ImageAsset,
    normalize_spec_image_paths,
    reconcile_image_slides,
    validate_images,
)
from src.services.ppt.input_normalizer import NormalizedPptInput, PptInputNormalizer
from src.services.ppt.models import PptArtifact, PptContext, PptRequest, PptResult
from src.services.ppt.ppt_config import get_ppt_config
from src.services.ppt.vi_models import PptViRequest

if TYPE_CHECKING:
    from src.services.ppt.planner import PPTPlanner
    from src.services.ppt.spec import SlideDeckSpec
    from src.services.ppt.theme import PPTTheme


class PptService:
    def __init__(self):
        self._normalizer = PptInputNormalizer()

    async def process(self, request: PptRequest | PptViRequest, context: PptContext) -> PptResult:
        """处理入口已校验的请求，传统 file_paths 由调用方解析和授权。"""
        if not isinstance(request, PptRequest):
            from src.services.ppt.vi_operations import process_vi_operation

            return await asyncio.to_thread(process_vi_operation, request, context)

        normalized = self._normalizer.normalize(**request.model_dump(exclude={"images"}))
        if not normalized.content and not normalized.file_paths:
            return PptResult(False, error="请提供主题或内容（content），或提供模板文件（file_paths）")

        mode = self._detect_mode(normalized)
        if request.images and mode not in {"topic_to_pptx", "outline_to_pptx"}:
            return PptResult(
                False, mode, error="images 仅支持主题/大纲生成模式；模板、HTML 与 spec 模式不支持传入图片资产"
            )
        try:
            validated_images = []
            if request.images:
                validated_images, errors = await asyncio.to_thread(
                    validate_images,
                    [item.model_dump() for item in request.images],
                    context.image_root,
                )
                if errors:
                    return PptResult(False, mode, error="图片资产校验失败：" + "；".join(errors))

            if mode == "html_to_pptx":
                result = await self._handle_html(normalized, context)
            elif mode == "spec_to_pptx":
                result = await self._handle_spec(normalized, context)
            else:
                if context.planner is None:
                    return PptResult(False, mode, error="当前入口未配置 PPT 内容规划")
                planner = context.planner()
                if mode == "template":
                    result = await self._handle_template(normalized, planner, context.output_dir)
                else:
                    result = await self._handle_auto(
                        normalized, mode, validated_images, planner, context.output_dir
                    )
            mode = result.get("mode", mode)
            if result["success"]:
                result = await asyncio.to_thread(self._apply_quality_validation, result)
            return self._finalize_result(mode, result)
        except Exception as error:
            logger.error(f"[PptService] 执行失败: {type(error).__name__}")
            return PptResult(False, mode, error=self._format_user_error(error))

    @staticmethod
    def _finalize_result(mode: str, result: dict[str, Any]) -> PptResult:
        export_mode = result.get("export_mode")
        artifacts = ()
        if result["success"]:
            primary_role: Literal["primary", "editable", "high_fidelity"] = "primary"
            if export_mode in {"both", "editable"}:
                primary_role = "editable"
            elif export_mode == "high_fidelity":
                primary_role = "high_fidelity"
            artifacts = (PptArtifact(result["file_path"], primary_role),)
            if alternate := result.get("alternate_file_path"):
                artifacts += (PptArtifact(alternate, "high_fidelity"),)
        return PptResult(
            success=result["success"],
            mode=mode,
            error=result.get("error"),
            artifacts=artifacts,
            slide_count=result.get("slide_count"),
            renderer=result.get("renderer"),
            qa_summary=result.get("qa_summary"),
            alternate_qa_summary=result.get("alternate_qa_summary"),
            warnings=result.get("warnings"),
            export_mode=export_mode,
            screenshots=result.get("screenshots"),
            image_slide_count=result.get("image_slide_count"),
        )

    def _detect_mode(self, normalized: NormalizedPptInput) -> str:
        """检测生成模式。"""
        if normalized.file_paths:
            for fp in normalized.file_paths:
                if Path(fp).suffix.lower() == ".pptx":
                    return "template"
            if any(Path(fp).suffix.lower() in {".html", ".htm"} for fp in normalized.file_paths):
                return "html_to_pptx"
        if normalized.content_type == "html":
            return "html_to_pptx"
        if normalized.content_type == "slide_deck_spec":
            return "spec_to_pptx"
        if normalized.content and self._looks_like_outline(normalized.content):
            return "outline_to_pptx"
        return "topic_to_pptx"

    async def _handle_html(
        self, normalized: NormalizedPptInput, context: PptContext
    ) -> dict[str, Any]:
        """Render an HTML deck in high-fidelity, editable, or combined mode."""
        from src.services.ppt.html_exporter import HtmlExporter

        config = get_ppt_config()
        if not config.enable_html_export:
            return {
                "success": False,
                "error": "HTML 转 PPTX 功能未启用（PPT_ENABLE_HTML_EXPORT=false）",
            }
        export_mode = normalized.export_mode or "high_fidelity"
        if not await asyncio.to_thread(self._check_node_renderer_ready):
            return {"success": False, "error": "HTML 转 PPTX 所需的 Node 渲染器不可用"}

        source: str | Path | None = normalized.content
        source_is_file = False
        for file_path in normalized.file_paths:
            if Path(file_path).suffix.lower() in {".html", ".htm"}:
                source = Path(file_path)
                source_is_file = True
                break
        if source is None:
            return {"success": False, "error": "请提供 HTML 内容或 .html/.htm 文件"}

        title = (
            self._normalizer.output_title(normalized.output_name)
            or normalized.extracted_title
            or (Path(source).stem if source_is_file else None)
            or "HTML 演示文稿"
        )
        output_dir = context.output_dir
        safe_asset_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
        exporter = HtmlExporter(
            viewport_width=config.html_viewport_width,
            viewport_height=config.html_viewport_height,
            image_format=config.html_image_format,
            jpeg_quality=config.html_jpeg_quality,
            timeout_ms=config.html_timeout_ms,
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=f".{safe_asset_name or 'html_deck'}_html_assets-",
            dir=output_dir,
        ) as capture_dir:
            exported = await asyncio.to_thread(
                exporter.export,
                source,
                capture_dir,
                title=title,
                source_is_file=source_is_file,
                include_editable=export_mode in {"editable", "both"},
            )
            if export_mode == "high_fidelity":
                result = await asyncio.to_thread(self._render_node_spec, exported.spec, output_dir)
            elif export_mode == "editable":
                if exported.editable_spec is None:
                    raise RuntimeError("HTML editable extraction failed")
                result = await asyncio.to_thread(
                    self._render_node_spec,
                    exported.editable_spec,
                    output_dir,
                    output_stem=f"{safe_asset_name}_editable",
                )
            else:
                if exported.editable_spec is None:
                    raise RuntimeError("HTML editable extraction failed")
                result = await asyncio.to_thread(
                    self._render_node_spec,
                    exported.editable_spec,
                    output_dir,
                    output_stem=f"{safe_asset_name}_editable",
                )
                high_fidelity = await asyncio.to_thread(
                    self._render_node_spec,
                    exported.spec,
                    output_dir,
                    output_stem=f"{safe_asset_name}_high_fidelity",
                )
                result["alternate_file_path"] = high_fidelity["file_path"]
                result["_alternate_layout_qa"] = high_fidelity.get("_layout_qa")
        output_paths = [Path(result["file_path"])]
        if result.get("alternate_file_path"):
            output_paths.append(Path(result["alternate_file_path"]))
        if any(not path.is_file() or path.stat().st_size < 10 * 1024 for path in output_paths):
            raise RuntimeError("HTML PPTX QA failed")
        result.update(
            {
                "export_mode": export_mode,
                "screenshots": exported.screenshot_manifest(include_paths=False),
                "qa_summary": {
                    **result["qa_summary"],
                    "screenshot_count": len(exported.screenshots),
                    "screenshots_nonempty": True,
                    "pptx_size_bytes": output_paths[0].stat().st_size,
                    **(exported.editability or {}),
                },
            }
        )
        if len(output_paths) > 1:
            result["qa_summary"]["alternate_pptx_size_bytes"] = output_paths[1].stat().st_size
        return result

    async def _handle_auto(
        self,
        normalized: NormalizedPptInput,
        mode: str,
        images: list[ImageAsset],
        planner: "PPTPlanner",
        output_dir: Path,
    ) -> dict[str, Any]:
        """一键生成模式。"""
        content = normalized.content

        if normalized.file_paths:
            # 有文件但不是 pptx（可能是 md/txt），读取内容
            for fp in normalized.file_paths:
                if Path(fp).suffix.lower() in (".md", ".txt"):
                    try:
                        file_content = await asyncio.to_thread(Path(fp).read_text, encoding="utf-8")
                        content = f"{content}\n\n{file_content}" if content else file_content
                    except Exception:
                        pass

        merged_mode = (
            "outline_to_pptx"
            if content and self._looks_like_outline(content)
            else mode
        )
        if merged_mode == "outline_to_pptx":
            plan = await planner.plan_from_content(
                content, images=images, instruction=normalized.instruction, auto=True
            )
        else:
            plan = await planner.plan_from_topic(
                content or "演示文稿", images=images, instruction=normalized.instruction
            )

        if "error" in plan:
            return {"success": False, "error": plan["error"], "mode": merged_mode}

        image_warnings: list[str] = []
        if images:
            plan, image_warnings = reconcile_image_slides(plan, images)

        plan["title"] = (
            self._normalizer.output_title(normalized.output_name)
            or self._normalizer.extract_title(content, normalized.content_type)
            or plan.get("title")
            or "演示文稿"
        )
        plan.setdefault("style", "soft")

        # 生成 PPT
        result = await self._generate_ppt(plan, output_dir)
        result["mode"] = merged_mode
        if result.get("success") and images:
            result["image_slide_count"] = sum(
                1
                for slide in plan.get("slides", [])
                if isinstance(slide, dict)
                and str(slide.get("layout") or slide.get("type") or "").lower() == "image"
            )
        if image_warnings and result.get("success"):
            result["warnings"] = [*result.get("warnings", []), *image_warnings]
        return result

    async def _handle_template(
        self, normalized: NormalizedPptInput, planner: "PPTPlanner", output_dir: Path
    ) -> dict[str, Any]:
        """模板生成模式。"""
        if not normalized.file_paths:
            return {"success": False, "error": "模板模式需要提供 .pptx 模板文件"}

        template_path = None
        for fp in normalized.file_paths:
            if Path(fp).suffix.lower() == ".pptx":
                template_path = fp
                break

        if not template_path:
            return {"success": False, "error": "未找到 .pptx 模板文件"}

        # LLM 规划内容大纲
        plan = await planner.plan_from_content(normalized.content or "演示文稿")
        if "error" in plan:
            return {"success": False, "error": plan["error"]}
        plan["title"] = (
            self._normalizer.output_title(normalized.output_name)
            or normalized.extracted_title
            or plan.get("title")
            or "演示文稿"
        )

        return await asyncio.to_thread(
            self._render_template, template_path, plan, output_dir
        )

    @staticmethod
    def _render_template(template_path: str, plan: dict, output_dir: Path) -> dict[str, Any]:
        from src.services.ppt.template_analyzer import TemplateAnalyzer

        # 分析模板 + 匹配内容 + 生成
        analyzer = TemplateAnalyzer()
        with tempfile.TemporaryDirectory(prefix="ppt-template-audit-") as artifact_dir:
            analysis = analyzer.analyze(template_path, artifact_dir=artifact_dir)
            matches = analyzer.match_content_to_layouts(
                plan, analysis, artifact_dir=artifact_dir
            )
            output_path = analyzer.generate_from_template(
                template_path, matches, plan, artifact_dir=artifact_dir, output_dir=output_dir
            )
        result = {
            "success": True,
            "file_path": output_path,
            "slide_count": len(matches),
            "qa_summary": {
                "template_audit_created": True,
                "frame_map_created": True,
                "deviation_log_created": True,
                "deviation_count": len(analyzer.deviations),
            },
            "renderer": "python_pptx",
        }
        if analyzer.deviations:
            result["warnings"] = [
                item["message"] for item in analyzer.deviations
            ]

        return result

    async def _handle_spec(
        self, normalized: NormalizedPptInput, context: PptContext
    ) -> dict[str, Any]:
        """Validate and render a SlideDeckSpec without invoking the planner."""
        from src.services.ppt.spec import SlideDeckSpec

        try:
            raw_spec = json.loads(normalized.content or "")
            spec = SlideDeckSpec.model_validate(raw_spec)
        except (json.JSONDecodeError, ValidationError):
            return {"success": False, "error": "SlideDeckSpec 格式或内容无效"}

        output_title = self._normalizer.output_title(normalized.output_name)
        if output_title:
            spec = spec.model_copy(update={"title": output_title})

        spec_errors = await asyncio.to_thread(normalize_spec_image_paths, spec, context.image_root)
        if spec_errors:
            return {
                "success": False,
                "error": "spec 图片路径校验失败：" + "；".join(spec_errors),
            }
        return await asyncio.to_thread(self._render_node_spec, spec, context.output_dir)

    async def _generate_ppt(self, plan: dict, output_dir: Path) -> dict[str, Any]:
        """根据大纲生成 PPT 文件。"""
        from src.services.ppt.spec_builder import SlideDeckSpecBuilder
        from src.services.ppt.theme import get_theme

        config = get_ppt_config()
        builder = SlideDeckSpecBuilder()
        if config.renderer == "pptxgenjs":
            try:
                if not await asyncio.to_thread(self._check_node_renderer_ready):
                    raise RuntimeError("node renderer unavailable")
                spec = await asyncio.to_thread(builder.from_planner, plan)
                return await asyncio.to_thread(self._render_node_spec, spec, output_dir)
            except Exception as e:
                logger.error(f"[PptService] PptxGenJS 渲染失败: {type(e).__name__}")
                if not config.renderer_fallback:
                    return {"success": False, "error": "PPT渲染服务暂不可用，请稍后重试"}
                warning = (
                    "PptxGenJS 渲染器依赖不可用，已回退到 python-pptx 路径"
                    if not await asyncio.to_thread(self._check_node_renderer_ready)
                    else "PptxGenJS 渲染失败，已回退到 python-pptx 路径"
                )

        theme = get_theme(plan.get("theme_id"), plan.get("style", "soft"))
        prepared = builder.prepare_plan(plan)
        output_path = await asyncio.to_thread(self._render_python, prepared, theme, output_dir)

        result = {
            "success": True,
            "file_path": output_path,
            "slide_count": len(prepared["slides"]),
            "renderer": "python_pptx",
        }
        warnings = prepared["warnings"]
        if config.renderer == "pptxgenjs":
            warnings = [warning, *warnings]
        if warnings:
            result["warnings"] = warnings

        return result

    @staticmethod
    def _render_python(plan: dict, theme: "PPTTheme", output_dir: Path) -> str:
        from src.services.ppt.generator import PPTGenerator

        return PPTGenerator(theme).generate(plan, output_dir=output_dir)

    def _render_node_spec(
        self, spec: "SlideDeckSpec", output_dir: Path, output_stem: str | None = None
    ) -> dict[str, Any]:
        from src.services.ppt.renderer import NodePptRenderer

        safe_name = "".join(
            character if character.isalnum() or character in "._- " else "_"
            for character in (output_stem or spec.title)
        ).strip() or "演示文稿"
        output_path = output_dir / f"{safe_name}.pptx"
        rendered = NodePptRenderer().render(spec, output_path)
        qa = rendered["qa"]
        return {
            "success": True,
            "file_path": rendered["file_path"],
            "slide_count": qa.get("slide_count", len(spec.slides)),
            "renderer": "pptxgenjs",
            "qa_summary": {
                "slide_count": qa.get("slide_count", len(spec.slides)),
                "node_count": qa.get("node_count", 0),
            },
            "_layout_qa": qa,
            "warnings": spec.warnings,
        }

    def _apply_quality_validation(self, result: dict[str, Any]) -> dict[str, Any]:
        from src.services.ppt.quality_validator import PPTQualityValidator

        strict = get_ppt_config().qa_strict
        validator = PPTQualityValidator()
        existing_summary = result.get("qa_summary", {})
        existing_warnings = result.get("warnings", [])
        report = validator.validate(
            result["file_path"],
            expected_slide_count=result.get("slide_count"),
            layout=result.pop("_layout_qa", None),
            editable_ratio=existing_summary.get("editable_ratio"),
            warnings=existing_warnings,
            strict=strict,
        )
        result["qa_summary"] = {**existing_summary, **report["summary"]}
        combined_warnings = [
            *report["warnings"],
            *(f"QA: {message}" for message in report["errors"]),
        ]

        alternate_path = result.get("alternate_file_path")
        alternate_report = None
        if alternate_path:
            alternate_report = validator.validate(
                alternate_path,
                expected_slide_count=result.get("slide_count"),
                layout=result.pop("_alternate_layout_qa", None),
                strict=strict,
            )
            result["alternate_qa_summary"] = alternate_report["summary"]
            combined_warnings.extend(
                f"备用文件 QA: {message}"
                for message in alternate_report["warnings"]
            )
            combined_warnings.extend(
                f"备用文件 QA: {message}" for message in alternate_report["errors"]
            )
        else:
            result.pop("_alternate_layout_qa", None)

        combined_warnings = list(dict.fromkeys(combined_warnings))
        if combined_warnings:
            result["warnings"] = combined_warnings
        else:
            result.pop("warnings", None)

        strict_failed = not report["summary"]["deliverable"] or (
            alternate_report is not None
            and not alternate_report["summary"]["deliverable"]
        )
        if strict_failed:
            failed_paths = [result.get("file_path"), result.get("alternate_file_path")]
            for failed_path in failed_paths:
                if not failed_path:
                    continue
                path = Path(failed_path)
                for artifact in (
                    path,
                    path.with_suffix(".layout.json"),
                    path.with_suffix(".qa-report.json"),
                ):
                    try:
                        artifact.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("[PptService] 无法清理未通过 QA 的输出文件")
            return {
                "success": False,
                "error": "PPT 质量检查未通过，已阻止交付",
                "qa_summary": result["qa_summary"],
                **(
                    {"alternate_qa_summary": result["alternate_qa_summary"]}
                    if "alternate_qa_summary" in result
                    else {}
                ),
                "warnings": combined_warnings,
            }
        return result

    def _check_node_renderer_ready(self) -> bool:
        """返回 Node 渲染器依赖是否可用。"""
        from src.services.ppt.ppt_capabilities import NODE_RENDERER_DIR, probe_node_renderer

        try:
            return bool(probe_node_renderer(NODE_RENDERER_DIR)["available"])
        except Exception as e:
            logger.warning(f"[PptService] Node 渲染器依赖探测失败: {type(e).__name__}")
            return False

    def _format_user_error(self, error: Exception) -> str:
        """生成用户可读错误，避免泄漏异常堆栈。"""
        from src.services.ppt.html_exporter import (
            HtmlExportDependencyError,
            HtmlExportError,
            HtmlExportSecurityError,
            HtmlExportTimeoutError,
        )
        from src.services.ppt.renderer import PptRendererError
        from src.services.ppt.template_analyzer import TemplateAnalysisError

        if isinstance(error, HtmlExportDependencyError):
            return "HTML 转 PPTX 所需的浏览器依赖不可用，请联系管理员检查 Playwright/Chromium"
        if isinstance(error, HtmlExportTimeoutError):
            return "HTML 页面渲染超时，请简化页面后重试"
        if isinstance(error, HtmlExportSecurityError):
            safe_security_errors = {
                "HTML 内容超过 10MB 安全限制",
                "HTML 文件不存在或不可访问",
                "仅支持本地 .html/.htm 文件",
                "HTML 文件超过 10MB 安全限制",
            }
            message = str(error)
            return (
                message
                if message in safe_security_errors
                else "HTML 文件未通过安全检查"
            )
        if isinstance(error, HtmlExportError):
            return "HTML 转 PPTX 失败，请检查页面内容或 workspace 文件"
        if isinstance(error, TemplateAnalysisError):
            safe_template_errors = {
                "PPTX 模板无效或无法读取",
                "模板缺少可用版式，无法安全生成",
                "模板 PPTX 输出失败",
                "模板审计产物不完整，已停止生成",
                "PPTX 模板不存在或不可访问",
                "PPTX 模板无效或超过 50MB 限制",
            }
            message = str(error)
            return (
                message
                if message in safe_template_errors
                else "PPTX 模板处理失败，请检查模板文件"
            )
        if isinstance(error, PptRendererError):
            return "PPTX 渲染器不可用或生成失败，请稍后重试"
        return "PPT生成失败，请检查输入内容或稍后重试"

    def _looks_like_outline(self, text: str) -> bool:
        """判断文本是否像结构化大纲。"""
        # 包含 markdown 标题或编号列表
        has_headings = bool(
            re.search(r"^#{1,3}\s", text, re.MULTILINE)
        )
        has_numbering = bool(
            re.search(r"^(\d+[\.\)、]|[-*]\s)", text, re.MULTILINE)
        )
        return has_headings or has_numbering or len(text) > 200
