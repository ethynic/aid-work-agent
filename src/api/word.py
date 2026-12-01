"""
Word 文档处理 API

提供 Markdown→Word、Word→Markdown 等文档转换的 HTTP 接口
"""

import asyncio
import re
from functools import partial
from pathlib import Path
from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from loguru import logger

from src.api.auth import get_current_user

router = APIRouter(prefix="/api/word", tags=["word"])


# ============== 请求/响应模型 ==============

class MdToDocxRequest(BaseModel):
    """Markdown 转 Word 请求"""
    markdown_content: str = Field(..., description="Markdown 文本内容")
    filename: Optional[str] = Field(None, description="输出文件名，如 会议纪要.docx")
    template: Optional[str] = Field(None, description="可选的 .docx 格式参考文件路径或 file_id")
    title: Optional[str] = Field(None, description="文档标题")


class DocxToMdRequest(BaseModel):
    """Word 转 Markdown 请求"""
    file_path: str = Field(..., description="当前租户的 Word 文件路径或 file_id")


class WordReadRequest(BaseModel):
    """Word 文档读取请求"""
    file_path: str = Field(..., description="当前租户的 Word 文件路径或 file_id")


class WordModifyRequest(BaseModel):
    """Word 文档修改请求"""
    file_path: str = Field(..., description="当前租户的 Word 文件路径或 file_id")
    operations: list = Field(..., description="修改操作列表")
    output_name: Optional[str] = Field(None, description="输出文件名")


class WordFormatRequest(BaseModel):
    """Word 文档格式化请求"""
    file_path: str = Field(..., description="当前租户的 Word 文件路径或 file_id")
    format_operations: list = Field(..., description="格式化操作列表")
    output_name: Optional[str] = Field(None, description="输出文件名")


class WordFillTemplateRequest(BaseModel):
    """Word 模板填充请求"""
    file_path: str = Field(..., description="当前租户的模板文件路径或 file_id")
    variables: dict = Field(..., description="变量名→值的映射")
    output_name: Optional[str] = Field(None, description="输出文件名")


class WordDiffRequest(BaseModel):
    """Word 文档对比请求"""
    file_path_old: str = Field(..., description="当前租户的旧版本文档路径或 file_id")
    file_path_new: str = Field(..., description="当前租户的新版本文档路径或 file_id")
    output_format: Optional[str] = Field("text", description="差异报告格式：text 或 markdown")


# ============== 辅助函数 ==============

def sanitize_error_info(error_msg: str) -> str:
    if not error_msg:
        return error_msg
    sensitive_patterns = [
        r'password["\s:=]+\S+',
        r'token["\s:=]+\S+',
        r'api[_-]?key["\s:=]+\S+',
    ]
    sanitized = error_msg
    for pattern in sensitive_patterns:
        sanitized = re.sub(
            pattern,
            lambda m: m.group(0).split('=')[0] + '=***',
            sanitized,
            flags=re.IGNORECASE,
        )
    return sanitized


def _require_word_identity(
    request: Request,
    current_user: Optional[dict] = Depends(get_current_user),
) -> tuple[Optional[str], str]:
    if not current_user or not current_user.get("user_id"):
        raise HTTPException(status_code=401, detail="请先登录")
    user_id = current_user["user_id"]
    if getattr(request.state, "user_id", None) == user_id:
        # The tenant middleware has already validated any administrator tenant selection.
        return request.state.tenant_id, user_id
    return current_user.get("tenant_id"), user_id


def _resolve_rest_input(reference: str, tenant_id: Optional[str]) -> Path:
    from src.tools.word.md_to_word import resolve_word_input

    try:
        return resolve_word_input(reference, tenant_id, tenant_storage_only=True)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail="无权访问指定文档") from error


def _publish_docx(document, filename, tenant_id, user_id):
    from src.core.storage import get_conversation_dir
    from src.services.files.download_registry import register_download_metadata
    from src.tools.context import ToolExecutionContext, tool_execution_scope
    from src.tools.word.word_lib import WordFileHandler

    display_name = WordFileHandler.safe_output_name(filename or "document.docx")
    file_id = f"file_{uuid4().hex[:12]}"
    path = get_conversation_dir(tenant_id) / f"{file_id}.docx"
    output = path.open("xb")
    try:
        with output:
            document.save(output)
        with tool_execution_scope(ToolExecutionContext(tenant_id=tenant_id, user_id=user_id)):
            metadata = register_download_metadata(
                path, file_id=file_id, display_name=display_name,
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                identity={"tenant_id": tenant_id, "user_id": user_id}, verify=True,
            )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {
        "success": True,
        "file_path": str(path),
        "file_size": metadata["size"],
        "file_id": file_id,
        "download_url": f"/api/files/{file_id}/download",
    }


# ============== API 端点 ==============

@router.post("/md-to-docx")
async def md_to_docx(
    request: MdToDocxRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """Markdown 转 Word 文件下载"""
    from src.tools.word.md_to_word import convert_async, resolve_word_input

    tenant_id, user_id = identity
    try:
        doc = await convert_async(
            request.markdown_content,
            template=request.template,
            title=request.title or "",
            tenant_id=tenant_id,
            user_id=user_id,
            local_resolver=partial(resolve_word_input, tenant_id=tenant_id, tenant_storage_only=True),
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail="无权访问指定的参考文档") from error
    except Exception as e:
        logger.opt(exception=True).error(f"Markdown转Word失败: {e}")
        return {"success": False, "error": "转换失败，请稍后重试", "debug": sanitize_error_info(str(e))}
    try:
        return await asyncio.to_thread(_publish_docx, doc, request.filename, tenant_id, user_id)
    except Exception as e:
        logger.opt(exception=True).error(f"Word文件交付失败: {e}")
        return {"success": False, "error": "文件交付失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/docx-to-md")
def docx_to_md(
    request: DocxToMdRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """Word 转 Markdown"""
    file_path = _resolve_rest_input(request.file_path, identity[0])
    try:
        from src.tools.word.word_to_md import convert

        md_text = convert(str(file_path))
        return {"success": True, "markdown": md_text}
    except Exception as e:
        logger.opt(exception=True).error(f"Word转Markdown失败: {e}")
        return {"success": False, "error": "转换失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/read")
def read_word(
    request: WordReadRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """读取 Word 文档内容"""
    file_path = _resolve_rest_input(request.file_path, identity[0])
    try:
        from src.tools.word.word_reader import read_content

        return read_content(str(file_path))
    except Exception as e:
        logger.opt(exception=True).error(f"读取Word文档失败: {e}")
        return {"success": False, "error": "读取失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/analyze")
def analyze_word(
    request: WordReadRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """分析 Word 文档结构"""
    file_path = _resolve_rest_input(request.file_path, identity[0])
    try:
        from src.tools.word.word_reader import analyze_structure

        return analyze_structure(str(file_path))
    except Exception as e:
        logger.opt(exception=True).error(f"分析Word文档失败: {e}")
        return {"success": False, "error": "分析失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/modify")
def modify_word(
    request: WordModifyRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """修改 Word 文档内容"""
    tenant_id, user_id = identity
    file_path = _resolve_rest_input(request.file_path, tenant_id)
    try:
        from src.tools.word.word_lib import WordFileHandler
        from src.tools.word.word_modifier import batch_modify

        doc, _ = WordFileHandler.copy_and_open(str(file_path))
        result = batch_modify(doc, request.operations)
        if not result["success"]:
            return {**result, "debug": sanitize_error_info(result["error"])}
        output_name = request.output_name or f"{file_path.stem}_modified.docx"
        response = _publish_docx(doc, output_name, tenant_id, user_id)
        response["operations_applied"] = result["operations_applied"]
        return response
    except Exception as e:
        logger.opt(exception=True).error(f"修改Word文档失败: {e}")
        return {"success": False, "error": "修改失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/format")
def format_word(
    request: WordFormatRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """格式化 Word 文档"""
    tenant_id, user_id = identity
    file_path = _resolve_rest_input(request.file_path, tenant_id)
    try:
        from src.tools.word.word_lib import WordFileHandler
        from src.tools.word.word_formatter import batch_format

        doc, _ = WordFileHandler.copy_and_open(str(file_path))
        result = batch_format(doc, request.format_operations)
        if not result["success"]:
            return {**result, "debug": sanitize_error_info(result["error"])}
        output_name = request.output_name or f"{file_path.stem}_formatted.docx"
        response = _publish_docx(doc, output_name, tenant_id, user_id)
        response["operations_applied"] = result["operations_applied"]
        return response
    except Exception as e:
        logger.opt(exception=True).error(f"格式化Word文档失败: {e}")
        return {"success": False, "error": "格式化失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/fill-template")
def fill_template(
    request: WordFillTemplateRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """填充 Word 模板变量"""
    tenant_id, user_id = identity
    file_path = _resolve_rest_input(request.file_path, tenant_id)
    try:
        from src.tools.word.word_lib import WordFileHandler
        from src.tools.word.template_manager import fill_template as do_fill

        doc, _ = WordFileHandler.copy_and_open(str(file_path))
        fill_result = do_fill(doc, request.variables)
        output_name = request.output_name or f"{file_path.stem}_filled.docx"
        return {
            **_publish_docx(doc, output_name, tenant_id, user_id),
            "variables_replaced": fill_result["total"],
            "per_variable": fill_result["per_variable"],
            "unmatched_variables": fill_result["unmatched_variables"],
            "remaining_placeholders": fill_result["remaining_placeholders"],
        }
    except Exception as e:
        logger.opt(exception=True).error(f"填充模板失败: {e}")
        return {"success": False, "error": "填充失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.post("/diff")
def diff_word(
    request: WordDiffRequest,
    identity: tuple[Optional[str], str] = Depends(_require_word_identity),
):
    """对比两个 Word 文档差异"""
    file_path_old = _resolve_rest_input(request.file_path_old, identity[0])
    file_path_new = _resolve_rest_input(request.file_path_new, identity[0])
    try:
        from src.tools.word.word_differ import diff

        return diff(str(file_path_old), str(file_path_new), output_format=request.output_format)
    except Exception as e:
        logger.opt(exception=True).error(f"文档对比失败: {e}")
        return {"success": False, "error": "对比失败，请稍后重试", "debug": sanitize_error_info(str(e))}


@router.get("/templates")
async def list_templates(
    current_user: dict = Depends(get_current_user),
):
    """列出可用的文档模板"""
    try:
        from src.tools.word.template_manager import list_templates

        templates = await asyncio.to_thread(list_templates)
        return {"success": True, "templates": templates}
    except Exception as e:
        logger.opt(exception=True).error(f"获取模板列表失败: {e}")
        return {"success": False, "error": "获取模板列表失败", "debug": sanitize_error_info(str(e))}
