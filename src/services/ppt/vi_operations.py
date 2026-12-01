"""Deterministic VI, template and edit operations for Tool and API callers."""

import shutil
import tempfile
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from loguru import logger
from PIL import Image
from pptx import Presentation
from pptx.exc import PackageNotFoundError

from src.services.ppt.image_assets import ALLOWED_IMAGE_EXTENSIONS, MAX_IMAGE_SIZE_BYTES
from src.services.ppt.input_normalizer import PptInputNormalizer
from src.services.ppt.models import PptArtifact, PptContext, PptResult
from src.services.ppt.ppt_config import get_ppt_config
from src.services.ppt.quality_validator import PPTQualityValidator
from src.services.ppt.template_analyzer import TemplateAnalyzer
from src.services.ppt.vi_engine.editor import edit_deck
from src.services.ppt.vi_engine.generator import generate
from src.services.ppt.vi_engine.native import NATIVE_RENDERERS
from src.services.ppt.vi_engine.pipeline import generate_from_vi, preview_pngs
from src.services.ppt.vi_engine.template_analyzer import analyze
from src.services.ppt.vi_models import (
    AnalyzeTemplateRequest, EditPptRequest, FillTemplateRequest, GenerateViRequest, PptViRequest,
)


class PptViInputError(ValueError):
    """Invalid operation input with a safe message."""


class PptViAssetError(PptViInputError):
    """A reference outside the authorized resources or to an unreadable file."""


def _asset(ref, context: PptContext, *, image: bool = False, base: Path | None = None) -> Path:
    anchors = tuple(root.resolve() for root in (*context.asset_roots, context.output_dir))

    label = "图片" if image else "PPTX 文件"
    if not isinstance(ref, str) or not ref.strip():
        raise PptViAssetError(f"{label}引用无效")
    path = Path(ref)
    candidates = [path] if path.is_absolute() else [
        root / path for root in ((base,) + anchors if base else anchors)
    ]
    allowed = ALLOWED_IMAGE_EXTENSIONS if image else {".pptx"}
    limit = MAX_IMAGE_SIZE_BYTES if image else TemplateAnalyzer.MAX_TEMPLATE_BYTES
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            if (
                resolved.suffix.lower() not in allowed
                or not any(resolved.is_relative_to(root) for root in anchors)
                or not resolved.is_file()
                or not 0 < resolved.stat().st_size <= limit
            ):
                continue
            if image:
                with Image.open(resolved) as opened:
                    opened.verify()
            return resolved
        except (ValueError, OSError, RuntimeError, Image.DecompressionBombError):
            continue
    raise PptViAssetError(f"{label}不存在、格式不支持或不在授权目录内")


def _nonblank(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _prepare_page(raw: dict[str, Any], index: int, context: PptContext, base: Path | None) -> dict:
    """Validate the required VI slots and normalize every consumed image reference."""
    page = {key: value for key, value in raw.items() if not key.startswith("_")}
    role = page.get("role")
    if not isinstance(role, str) or role not in NATIVE_RENDERERS:
        raise PptViInputError(f"第 {index} 页 role 无效")
    if role not in {"end", "toc", "quote"} and not _nonblank(page.get("title")):
        raise PptViInputError(f"第 {index} 页（{role}）缺少 title")

    def required(field):
        raise PptViInputError(f"第 {index} 页（{role}）字段无效：{field}")

    list_field = {"bullets": "items", "timeline": "items", "process": "steps", "toc": "items",
                  "stats": "stats"}.get(role)
    if list_field:
        values = page.get(list_field)
        if not isinstance(values, list) or not values:
            required(list_field)
        if role == "stats":
            if len(values) > 4 or any(
                not isinstance(value, dict) or value.get("num") in (None, "")
                or not _nonblank(value.get("label")) for value in values
            ):
                required("stats（1 至 4 张卡，每项含 num/label）")
        elif any(not isinstance(item, dict) or not _nonblank(item.get("h")) for item in values):
            required(f"{list_field}（每项含 h）")
    elif role == "twocol":
        for side in ("left", "right"):
            col = page.get(side)
            if (not isinstance(col, dict) or not _nonblank(col.get("h"))
                    or not isinstance(col.get("items"), list) or not col["items"]):
                required(f"{side}（含 h 和非空 items）")
    elif role == "table":
        head, rows = page.get("head"), page.get("rows")
        if not isinstance(head, list) or not head:
            required("head")
        if not isinstance(rows, list) or not rows or any(
            not isinstance(row, list) or len(row) != len(head) for row in rows
        ):
            required("rows（每行与表头列数一致）")
    elif role == "quote" and not _nonblank(page.get("quote")):
        required("quote")

    image = page.get("image")
    if image is not None:
        page["image"] = str(_asset(image, context, image=True, base=base))
    images = page.get("images")
    if role == "image_grid" and (not isinstance(images, list) or not 2 <= len(images) <= 4):
        required("images（2 至 4 项）")
    if images is not None:
        if not isinstance(images, list):
            required("images")
        entries, paths = [], []
        for item in images:
            path = str(_asset(item.get("src") if isinstance(item, dict) else item,
                              context, image=True, base=base))
            paths.append(path)
            entries.append({"src": path, "caption": item.get("caption", "")}
                           if isinstance(item, dict) else path)
        page["images"] = entries
        page["_img_paths"] = paths
    return page


def _generate_vi(request: GenerateViRequest, context: PptContext, output: Path) -> tuple:
    template = _asset(request.template, context) if request.template else None
    pages = {"slides": [
        _prepare_page(page, index, context, template.parent if template else None)
        for index, page in enumerate(request.slides, 1)
    ]}
    override = {key: "#" + value.lstrip("#").upper() for key, value in (
        ("brand", request.brand), ("accent", request.accent)
    ) if value}
    report = generate_from_vi(
        str(template) if template else None, pages, str(output),
        vi_override=override, embed_fonts=request.embed_fonts,
    )
    details = {"vi_summary": report["vi"], "font_report": report["fonts"],
               "embedded_fonts": report["embedded"]}
    previews = ()
    if request.preview:
        paths = preview_pngs(
            str(template) if template else None, pages, str(output.parent / "previews"),
            vi_override=override,
        )
        previews = tuple(PptArtifact(path, "preview") for path in paths)
        details["preview_source"] = "vi_layout"
    warnings = [
        f"第 {index} 页未提供图片，保留图片占位"
        for index, page in enumerate(pages["slides"], 1)
        if page["role"] in {"image", "image_text"} and not page.get("image")
    ]
    return report["slides"], details, warnings, previews


def _fill(request: FillTemplateRequest, context: PptContext, output: Path) -> tuple:
    template = _asset(request.template, context)
    source = analyze(str(template))
    deck = request.deck_spec.model_dump(exclude_none=True)
    if request.keep_template_slides is not None:
        deck["keep_template_slides"] = request.keep_template_slides
    for index, page in enumerate(deck["slides"], 1):
        if page["mode"] == "copy":
            pick = page.get("template_slide_index")
            if pick is None or pick >= len(source["slides"]):
                raise PptViInputError(f"第 {index} 页模板来源页索引无效")
        else:
            pick = page.get("layout_index")
            if pick is None or pick >= len(source["layouts"]):
                raise PptViInputError(f"第 {index} 页模板版式索引无效")
            placeholders = {str(item["idx"]) for item in source["layouts"][pick]["placeholders"]
                            if item["has_text"]}
            if not page["fields"].keys() <= placeholders:
                raise PptViInputError(f"第 {index} 页包含无法填写的文本占位符")

    report = generate(str(template), deck, str(output), embed_fonts=request.embed_fonts)
    preserved = len(source["slides"]) if deck["keep_template_slides"] else 0
    details = {"template_fill": report["slides"], "preserved_template_slides": preserved,
               "font_report": report["fonts"], "embedded_fonts": report["embedded"]}
    return report["generated"] + preserved, details, [], ()


def _edit(request: EditPptRequest, context: PptContext, output: Path) -> tuple:
    source = _asset(request.source, context)
    ops = []
    for index, raw in enumerate(request.ops, 1):
        op = {key: value for key, value in raw.items() if not key.startswith("_")}
        if op.get("op") in ("add_slide", "replace_slide"):
            try:
                page = op.get("page")
                if not isinstance(page, dict):
                    raise PptViInputError("缺少 page 对象")
                op["page"] = _prepare_page({"role": op.get("role"), **page}, index, context, source.parent)
            except PptViAssetError:
                raise
            except PptViInputError as error:
                op["_invalid_page"] = str(error)
        ops.append(op)
    report = edit_deck(str(source), {"ops": ops, "palette": request.palette}, str(output))
    details = {"applied": report["applied"], "operations": report["operations"],
               "font_report": report["fonts"], "embedded_fonts": report["embedded"]}
    return report["slides"], details, report["warnings"], ()


def process_vi_operation(request: PptViRequest, context: PptContext) -> PptResult:
    mode = request.operation
    directory = None
    keep_directory = False
    try:
        if isinstance(request, AnalyzeTemplateRequest):
            template = _asset(request.template, context)
            return PptResult(True, mode, details={"analysis": analyze(str(template))})

        title = PptInputNormalizer.output_title(request.output_name)
        if not title:
            title = {"generate_vi": "品牌演示文稿", "fill_template": "模板生成", "edit": "编辑后文稿"}[mode]
        context.output_dir.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="ppt-", dir=context.output_dir)).resolve()
        output = directory / f"{title}.pptx"
        if isinstance(request, GenerateViRequest):
            slide_count, details, warnings, previews = _generate_vi(request, context, output)
        elif isinstance(request, FillTemplateRequest):
            slide_count, details, warnings, previews = _fill(request, context, output)
        else:
            slide_count, details, warnings, previews = _edit(request, context, output)
            if not details["applied"]:
                return PptResult(False, mode, error="没有应用任何 PPT 编辑操作",
                                 details=details, warnings=warnings, error_code="invalid_input")

        qa = PPTQualityValidator().validate(
            output, expected_slide_count=slide_count, warnings=warnings,
            strict=get_ppt_config().qa_strict, vi_layout=True,
        )
        summary = qa["summary"]
        delivery_warnings = [*qa["warnings"], *(f"QA: {err}" for err in qa["errors"])]
        if not summary["openable"] or not summary["deliverable"]:
            return PptResult(False, mode, error="PPT 质量检查未通过，已阻止交付",
                             details=details, qa_summary=summary, warnings=delivery_warnings, error_code="qa_failed")
        keep_directory = True
        return PptResult(
            True, mode, artifacts=(PptArtifact(str(output), "primary"), *previews),
            slide_count=slide_count, renderer="pptx_vi", details=details,
            partial=isinstance(request, EditPptRequest)
            and any(item["status"] != "applied" for item in details["operations"]),
            qa_summary=summary, warnings=delivery_warnings or None,
        )
    except (PackageNotFoundError, BadZipFile):
        return PptResult(False, mode, error="PPTX 文件无效或无法读取", error_code="invalid_input")
    except PptViInputError as error:
        return PptResult(False, mode, error=str(error), error_code="invalid_input")
    except Exception as error:
        logger.error(f"[PptService] {mode} 失败: {type(error).__name__}")
        return PptResult(False, mode, error="PPT 操作失败，请检查文件或输入内容")
    finally:
        if directory is not None and not keep_directory:
            shutil.rmtree(directory, ignore_errors=True)
