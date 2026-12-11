"""
知识库 API 路由
"""

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Optional, List

from fastapi import APIRouter, Depends, UploadFile, File, Form, Request
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from pydantic import BaseModel
from loguru import logger

from src.api import auth
from src.api.api_errors import ApiError
from src.knowledge.service import knowledge_service
from src.db.knowledge_ingest import KnowledgeIngestTaskDB
from src.saas.context import get_current_tenant_id
from src.saas.models.enums import BehaviorAction, BehaviorResourceType
from src.config.settings import settings
from src.db.database import get_db_connection
from src.services.behavior_log import audit_action

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

# 允许的文件扩展名
ALLOWED_EXTENSIONS = {
    ".docx", ".xlsx", ".pptx", ".pdf",  # Office 和 PDF
    ".txt", ".md", ".json",             # 纯文本 / Markdown / JSON
    ".yaml", ".yml",                    # YAML 配置
    ".log",                             # 日志文件
    ".csv",                             # CSV 数据
    ".xml",                             # XML 数据
    ".ini", ".properties", ".conf", ".config",  # 各类配置文件
}


class UploadResponse(BaseModel):
    document_id: int
    title: str
    total_chunks: int
    status: str
    message: str


def _compute_file_md5(path) -> str:
    """流式计算文件内容 md5（入队判重，防同文件重复上传/重试风暴）"""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _enqueue_upload_task(
    tenant_id: str,
    user_id: Optional[str],
    file_path,
    file_filename: str,
    source_type: Optional[str],
    sub_category: Optional[str],
):
    """内容判重 + 入队；返回 (task, None) 或 (None, (status_code, error_code, error))"""
    content_hash = _compute_file_md5(file_path)

    dup_task = KnowledgeIngestTaskDB.find_active_duplicate(tenant_id, content_hash)
    if dup_task:
        return None, (
            409,
            "document_ingest_in_progress",
            f"相同文件「{dup_task['file_filename']}」正在处理中，请勿重复上传；"
            "完成后将自动出现在文档列表",
        )
    dup_doc = KnowledgeIngestTaskDB.find_succeeded_active_doc(tenant_id, content_hash)
    if dup_doc:
        return None, (
            409,
            "document_duplicate_exists",
            f"相同文件已存在于知识库（文档 {dup_doc['doc_id']}），请勿重复上传；"
            "如需更新内容请先删除原文档",
        )

    task = KnowledgeIngestTaskDB.create(
        tenant_id=tenant_id,
        user_id=user_id,
        file_path=str(file_path),
        file_filename=file_filename,
        content_hash=content_hash,
        source_type=source_type,
        sub_category=sub_category,
    )
    logger.info(
        f"后端日志：知识库上传任务已入队: task={task['task_uuid']}, file={file_filename}, "
        f"tenant={tenant_id}, hash={content_hash[:12]}"
    )
    return task, None


class BatchUploadResponse(BaseModel):
    success: bool
    results: list[UploadResponse]
    errors: list[dict[str, str]]


class DocumentResponse(BaseModel):
    id: int
    title: Optional[str] = None
    source_type: Optional[str] = None
    sub_category: Optional[str] = None
    file_type: Optional[str] = None
    file_path: Optional[str] = None
    file_size: Optional[int] = None
    total_chunks: int = 0
    created_at: Optional[str] = None
    summary: Optional[str] = None
    origin: Optional[str] = None
    status: Optional[str] = None
    expires_at: Optional[str] = None
    disabled: bool = False


class SetDocumentDisabledRequest(BaseModel):
    disabled: bool


class SearchRequest(BaseModel):
    query: str
    top_k: Optional[int] = 10
    source_type: Optional[str] = None  # 顶级分类代号，选中分类时限定搜索范围
    sub_category: Optional[str] = None  # 直接选中分类代号，后端展开为含其所有子级


class SearchResultItem(BaseModel):
    doc_id: int
    chunk_id: int
    text: str
    title: str
    file_type: str
    file_path: Optional[str] = None
    score: float


class SearchResponse(BaseModel):
    success: bool
    results: List[SearchResultItem]
    count: int
    error: Optional[str] = None
    debug: Optional[str] = None


class CategoryResponse(BaseModel):
    id: int
    source_type: str
    display_name: Optional[str] = None
    parent_id: Optional[int] = None
    document_count: int = 0
    created_at: Optional[str] = None


class MoveDocumentsRequest(BaseModel):
    doc_ids: List[int]
    source_type: str  # 目标顶级分类代号（必须传）
    sub_category: Optional[str] = None  # 目标直接所属子分类代号，顶级分类下为 None


class MoveCategoryRequest(BaseModel):
    target_parent_id: int  # 目标父分类 ID（顶级分类不可移动，目标不能是自身或其子孙）


class CreateCategoryRequest(BaseModel):
    source_type: Optional[str] = None  # 分类英文代号，不传时后端自动生成
    display_name: Optional[str] = None
    parent_id: Optional[int] = None


class UpdateCategoryRequest(BaseModel):
    display_name: str


def _is_global_admin_view(http_request: Optional[Request]) -> bool:
    """平台管理员全局视图判定：认证后 role=platform_admin 且当前无租户上下文
    （未通过 X-Tenant-Id 代管指定租户，platform_admin 自身 tenant_id 为空）。

    True 时知识库 list/count/search/delete/chunks 恢复无租户过滤的全局口径；
    未认证、普通用户、admin 代管指定租户、非 SaaS 模式（中间件未挂载，
    state 恒无 user_role）一律 False，保持 NULL 收窄防泄漏行为。
    """
    if http_request is None:
        return False
    return (
        getattr(http_request.state, "user_role", None) == "platform_admin"
        and get_current_tenant_id() is None
    )


def _is_platform_admin(http_request: Optional[Request]) -> bool:
    """platform_admin 角色判定（不限定全局视图）：代管指定租户时同样成立，
    用于 include_deleted 审计能力（软删除文档可见但不可改）。"""
    if http_request is None:
        return False
    return getattr(http_request.state, "user_role", None) == "platform_admin"


def _doc_original_url(doc_row: dict) -> Optional[str]:
    """从 documents.metadata（TEXT JSON）提取原文 URL（外部来源文档下载错误响应用）"""
    try:
        meta = json.loads(doc_row.get("metadata") or "{}")
    except (TypeError, ValueError):
        return None
    return meta.get("original_url") if isinstance(meta, dict) else None


@router.get("/categories")
async def list_categories(http_request: Request = None):
    """获取知识库分类列表"""
    tenant_id = get_current_tenant_id()
    categories = knowledge_service.list_categories(tenant_id)
    return {"items": [CategoryResponse(**c) for c in categories]}


@router.post("/categories")
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.KNOWLEDGE_CATEGORY, name_arg="display_name")
async def create_category(request: CreateCategoryRequest, http_request: Request = None):
    """创建知识库分类"""
    tenant_id = get_current_tenant_id()
    result = knowledge_service.create_category(
        tenant_id=tenant_id,
        source_type=request.source_type,
        display_name=request.display_name,
        parent_id=request.parent_id
    )
    if not result.get("success"):
        status_code = result.get("status", 400)
        return JSONResponse(status_code=status_code, content={"success": False, "error": result.get("error", "创建失败")})
    return result


@router.put("/categories/{category_id}")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.KNOWLEDGE_CATEGORY, id_arg="category_id", name_arg="display_name")
async def update_category(category_id: int, request: UpdateCategoryRequest, http_request: Request = None):
    """更新分类名称"""
    tenant_id = get_current_tenant_id()
    result = knowledge_service.update_category(category_id, tenant_id, request.display_name)
    if not result.get("success"):
        return JSONResponse(status_code=404, content={"success": False, "error": result.get("error", "更新失败")})
    return {"success": True}


@router.post("/categories/{category_id}/move")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.KNOWLEDGE_CATEGORY, id_arg="category_id")
async def move_category(category_id: int, request: MoveCategoryRequest, http_request: Request = None):
    """移动分类到目标父分类下（顶级分类不可移动；跨顶级移动时同步回填子树文档 source_type）"""
    tenant_id = get_current_tenant_id()
    result = knowledge_service.move_category(category_id, tenant_id, request.target_parent_id)
    if not result.get("success"):
        status_code = result.get("status", 400)
        return JSONResponse(status_code=status_code, content={
            "success": False,
            "error": result.get("error", "移动失败"),
            "debug": result.get("debug", result.get("error", ""))
        })
    return result


@router.delete("/categories/{category_id}")
@audit_action(BehaviorAction.DELETE, BehaviorResourceType.KNOWLEDGE_CATEGORY, id_arg="category_id")
async def delete_category(category_id: int, http_request: Request = None):
    """删除分类（不删除文档）"""
    tenant_id = get_current_tenant_id()
    result = knowledge_service.delete_category(category_id, tenant_id)
    if not result.get("success"):
        return JSONResponse(status_code=404, content={"success": False, "error": result.get("error", "删除失败")})
    return {"success": True}


@router.post("/upload", response_model=UploadResponse)
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.KNOWLEDGE_DOC)
async def upload_document(
    file: UploadFile = File(...),
    source_type: Optional[str] = Form(None),
    sub_category: Optional[str] = Form(None),
    http_request: Request = None
):
    """
    上传知识库文档（单文件）

    - 支持格式：docx, xlsx, pptx, pdf, txt, md, json, yaml, yml, log, csv, xml, ini, properties, conf, config
    - 异步处理：保存文件 + 内容判重 + 入队后秒回；解析/分块/向量化由后台调度器
      执行（万行级 Excel 处理 30+ 分钟，同步必超 nginx 超时引发重复上传，
      见 docs/system/knowledge-base/excel-large-upload-memory-audit.md P1）
    - source_type: 顶级分类代号；sub_category: 直接所属子分类代号（可选）
    """
    # 验证文件格式
    ext = Path(file.filename or "unknown").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ApiError(
            status_code=400,
            error=f"不支持的文件格式: {ext}，支持的格式：{', '.join(ALLOWED_EXTENSIONS)}",
            error_code="invalid_params",
        )

    # 验证文件大小
    max_size = settings.storage.max_knowledge_file_size
    if file.size and file.size > max_size:
        max_size_mb = max_size / 1024 / 1024
        return JSONResponse(
            status_code=200,
            content={"success": False, "error_code": "file_too_large",
                     "error": f"文件过大，最大支持 {max_size_mb:.0f}MB"}
        )

    # 获取用户 ID
    user_id = None
    current_user = auth.get_current_user(http_request) if http_request else None
    if current_user:
        user_id = current_user.get("user_id")

    # 获取租户 ID，决定上传目录
    tenant_id = get_current_tenant_id()

    # 保存文件（使用统一存储结构）
    file_id = f"kb_{uuid.uuid4().hex[:12]}"
    upload_dir = knowledge_service._get_upload_path(tenant_id)
    file_path = upload_dir / f"{file_id}{ext}"

    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        logger.info(f"后端日志：文件保存成功: {file_path}")

        # 内容判重 + 入队（秒回；处理由后台调度器执行）
        task, dup_error = _enqueue_upload_task(
            tenant_id=tenant_id,
            user_id=str(user_id) if user_id is not None else None,
            file_path=file_path,
            file_filename=file.filename or "unknown",
            source_type=source_type,
            sub_category=sub_category,
        )
        if dup_error is not None:
            status_code, error_code, error = dup_error
            if file_path.exists():
                file_path.unlink()
            return JSONResponse(
                status_code=status_code,
                content={"success": False, "error_code": error_code, "error": error}
            )

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "async": True,
                "task_id": task["task_uuid"],
                "status": "pending",
                "title": file.filename or "unknown",
                "message": "已提交后台处理，完成后将出现在文档列表",
            }
        )

    except Exception as e:
        logger.opt(exception=True).error(f"后端日志：文档上传入队失败: {e}")
        # 清理已保存的文件
        if file_path.exists():
            file_path.unlink()
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error_code": "upload_failed",
                "error": "文档上传失败",
                "debug": str(e)
            }
        )


@router.get("/ingest/tasks")
async def list_ingest_tasks(http_request: Request = None, limit: int = 20):
    """最近上传任务状态（前端轮询排队/处理进度）"""
    tenant_id = get_current_tenant_id()
    if not tenant_id:
        raise ApiError(status_code=401, error="缺少租户上下文", error_code="invalid_params")
    tasks = KnowledgeIngestTaskDB.list_recent(tenant_id, limit=min(max(limit, 1), 100))
    return {"success": True, "tasks": tasks}


@router.post("/upload/batch", response_model=BatchUploadResponse)
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.KNOWLEDGE_DOC)
async def upload_documents_batch(
    files: list[UploadFile] = File(...),
    source_type: Optional[str] = Form(None),
    sub_category: Optional[str] = Form(None),
    http_request: Request = None
):
    """
    批量上传知识库文档（多文件）

    - 支持格式：docx, xlsx, pptx, pdf, txt, md, json, yaml, yml, log, csv, xml, ini, properties, conf, config
    - 自动解析、分块、向量化
    - 返回每个文件的处理结果和错误信息
    - source_type: 顶级分类代号；sub_category: 直接所属子分类代号（可选）
    """
    max_size = settings.storage.max_knowledge_file_size
    max_size_mb = max_size / 1024 / 1024

    # 获取用户 ID
    user_id = None
    current_user = auth.get_current_user(http_request) if http_request else None
    if current_user:
        user_id = current_user.get("user_id")

    # 获取租户 ID
    tenant_id = get_current_tenant_id()
    upload_dir = knowledge_service._get_upload_path(tenant_id)

    results: list[UploadResponse] = []
    errors: list[dict[str, str]] = []

    for file in files:
        filename = file.filename or "unknown"
        ext = Path(filename).suffix.lower()

        # 验证文件格式
        if ext not in ALLOWED_EXTENSIONS:
            errors.append({
                "filename": filename,
                "error": f"不支持的文件格式: {ext}",
                "error_code": "invalid_params"
            })
            continue

        # 验证文件大小
        if file.size and file.size > max_size:
            errors.append({
                "filename": filename,
                "error": f"文件过大，最大支持 {max_size_mb:.0f}MB",
                "error_code": "file_too_large"
            })
            continue

        # 保存并入队（与单文件上传同一异步链路：处理由后台调度器执行）
        file_id = f"kb_{uuid.uuid4().hex[:12]}"
        file_path = upload_dir / f"{file_id}{ext}"

        try:
            with open(file_path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)

            logger.info(f"后端日志：文件保存成功: {file_path}")

            task, dup_error = _enqueue_upload_task(
                tenant_id=tenant_id,
                user_id=str(user_id) if user_id is not None else None,
                file_path=file_path,
                file_filename=filename,
                source_type=source_type,
                sub_category=sub_category,
            )
            if dup_error is not None:
                status_code, error_code, error = dup_error
                if file_path.exists():
                    file_path.unlink()
                errors.append({
                    "filename": filename,
                    "error": error,
                    "error_code": error_code
                })
            else:
                results.append(UploadResponse(
                    document_id=0,
                    title=filename,
                    total_chunks=0,
                    status="pending",
                    message=f"已提交后台处理（任务 {task['task_uuid']}）"
                ))

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：文档上传入队失败: {filename}: {e}")
            # 清理已保存的文件
            if file_path.exists():
                file_path.unlink()
            errors.append({
                "filename": filename,
                "error": str(e),
                "error_code": "upload_failed"
            })

    return BatchUploadResponse(
        success=len(errors) == 0,
        results=results,
        errors=errors
    )


@router.get("/documents")
async def list_documents(
    limit: int = 100,
    offset: int = 0,
    source_type: Optional[str] = None,
    sub_category: Optional[str] = None,
    origin: Optional[str] = None,
    include_deleted: bool = False,
    include_subcategories: bool = True,
    http_request: Request = None
):
    """
    获取知识库文档列表

    - 支持分页查询
    - 支持按 source_type 过滤（顶级分类）
    - 支持按 sub_category 过滤（子分类）
    - 支持按 origin 过滤来源（manual_upload / wechat_mp 等）
    - include_subcategories=false 时只返回选中分类的直接文档（不展开子分类）
    - 默认只返回 active 文档；include_deleted=true 仅 platform_admin 生效
      （审计用途），其他角色传入时静默忽略（与 global_view 收窄风格一致）
    - 返回 {items, total} 格式
    - 仅做租户隔离，同一租户内所有用户共享可见
    """
    tenant_id = get_current_tenant_id()
    include_deleted = include_deleted and _is_platform_admin(http_request)

    documents = knowledge_service.list_documents(
        tenant_id=tenant_id,
        limit=limit,
        offset=offset,
        source_type=source_type,
        sub_category=sub_category,
        global_view=_is_global_admin_view(http_request),
        include_deleted=include_deleted,
        origin=origin,
        include_subcategories=include_subcategories,
    )
    total = knowledge_service.count_documents(
        tenant_id=tenant_id, source_type=source_type, sub_category=sub_category,
        global_view=_is_global_admin_view(http_request),
        include_deleted=include_deleted,
        origin=origin,
        include_subcategories=include_subcategories,
    )

    return {
        "items": [DocumentResponse(**doc) for doc in documents],
        "total": total
    }


@router.post("/search_documents", response_model=SearchResponse)
async def search_documents(
    request: SearchRequest,
    http_request: Request = None
):
    """
    根据内容搜索文档（混合检索：向量 + FTS5 + RRF）

    - 支持关键词、语义搜索
    - 返回相关文档片段
    """
    user_id = None
    current_user = auth.get_current_user(http_request) if http_request else None
    if current_user:
        user_id = current_user.get("user_id")

    tenant_id = get_current_tenant_id()

    result = await knowledge_service.search_documents(
        query=request.query,
        user_id=user_id,
        tenant_id=tenant_id,
        top_k=request.top_k or 10,
        source_type=request.source_type,
        sub_category=request.sub_category,
        global_view=_is_global_admin_view(http_request),
    )

    if not result.get("success"):
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error_code": "internal_error",
                "result": result,
                "count": 0
            }
        )

    return SearchResponse(
        success=True,
        results=[SearchResultItem(**r) for r in result.get("results", [])],
        count=result.get("count", 0)
    )


@router.post("/documents/move")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.KNOWLEDGE_DOC)
async def move_documents(request: MoveDocumentsRequest, http_request: Request = None):
    """批量移动文档到目标分类（更新 source_type + sub_category，chunks/向量无需改动）"""
    tenant_id = get_current_tenant_id()
    result = knowledge_service.move_documents(
        tenant_id=tenant_id,
        doc_ids=request.doc_ids,
        source_type=request.source_type,
        sub_category=request.sub_category
    )
    if not result.get("success"):
        status = result.get("status", 400)
        # 按 HTTP 状态映射机器可读错误码（设计 §5.2）
        status_code_map = {400: "invalid_params", 403: "forbidden", 404: "not_found"}
        return JSONResponse(
            status_code=status,
            content={
                "success": False,
                "error_code": status_code_map.get(status, "internal_error"),
                "error": result.get("error", "移动失败"),
                "debug": result.get("debug", result.get("error", ""))
            }
        )
    return JSONResponse(content={"success": True, "moved": result["moved"], "skipped": result["skipped"]})


@router.delete("/documents/{doc_id}")
@audit_action(BehaviorAction.DELETE, BehaviorResourceType.KNOWLEDGE_DOC, id_arg="doc_id")
async def delete_document(doc_id: int, http_request: Request = None):
    """
    删除知识库文档

    - 级联删除所有 chunks
    - 级联删除所有向量
    - 删除文件
    - 对象级租户校验：跨租户文档统一按「文档不存在」响应，不泄漏存在性
    - 外部来源文档（公众号同步等）可删除：物理删除 documents/chunks/向量，
      并联动标记同步任务文章行 deleted，防止后续复核重建
    """
    # 租户上下文由 TenantMiddleware 注入；service 层 SQL 本体再校验一次（防 TOCTOU）
    result = await knowledge_service.delete_document(
        doc_id, tenant_id=get_current_tenant_id(),
        global_view=_is_global_admin_view(http_request),
    )

    if not result.get("success"):
        status = result.get("status", 404)
        # 按 HTTP 状态映射机器可读错误码（设计 §5.2）
        status_code_map = {400: "invalid_params", 403: "forbidden", 404: "not_found"}
        return JSONResponse(
            status_code=status,
            content={
                "success": False,
                "error_code": status_code_map.get(status, "internal_error"),
                "error": result.get("error", "删除失败"),
                "debug": result.get("error", "")
            }
        )

    return JSONResponse(content={"success": True, "message": result.get("message", "已删除")})


@router.post("/documents/{doc_id}/set_disabled")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.KNOWLEDGE_DOC, id_arg="doc_id")
async def set_document_disabled(doc_id: int, request: SetDocumentDisabledRequest, http_request: Request = None):
    """
    设置知识库文档禁用/启用（检索级临时下架）

    - 禁用后智能体检索（向量/FTS/标题检索/跨租户共享）立即不可见
    - 管理列表仍可见，可重新启用；与删除（物理级联）正交
    - 对象级租户校验：跨租户文档统一按「文档不存在」响应，不泄漏存在性
    """
    row = knowledge_service.set_document_disabled(
        doc_id, request.disabled,
        tenant_id=get_current_tenant_id(),
        global_view=_is_global_admin_view(http_request),
    )
    if row is None:
        return JSONResponse(
            status_code=404,
            content={"success": False, "error_code": "not_found",
                     "error": "文档不存在", "debug": "文档不存在"}
        )
    return JSONResponse(content={
        "success": True,
        "message": "已禁用，智能体检索不再使用该文档" if request.disabled else "已启用，恢复正常检索",
        "document": row,
    })


@router.get("/documents/{doc_id}/chunks")
async def get_document_chunks(doc_id: int, http_request: Request = None):
    """
    获取文档的所有分块（用于调试）

    - 对象级租户校验：跨租户文档统一按 404「文档不存在或没有分块」响应，不泄漏存在性
    """
    # 租户上下文由 TenantMiddleware 注入；service 层经 JOIN documents 校验归属（防 TOCTOU）
    # 软删除文档的分块仅 platform_admin 可审计查看，租户前台一律 404
    chunks = knowledge_service.get_document_chunks(
        doc_id, tenant_id=get_current_tenant_id(),
        global_view=_is_global_admin_view(http_request),
        include_deleted=_is_platform_admin(http_request),
    )

    if not chunks:
        raise ApiError(status_code=404, error="文档不存在或没有分块", error_code="not_found")

    return JSONResponse(content={
        "success": True,
        "doc_id": doc_id,
        "chunks": chunks,
        "count": len(chunks)
    })


@router.get("/documents/{doc_id}")
async def get_document_detail(doc_id: int, http_request: Request = None):
    """
    获取文档详情（含 metadata，供前端元数据查看）

    - 对象级租户校验与分块接口同口径：跨租户/软删除文档统一 404「文档不存在」，
      不泄漏存在性；软删除文档仅 platform_admin 审计可查（include_deleted）
    - metadata 含 api-ingest 溯源（source_code/external_id/run_id/pipeline_version
      等）、metadata_only 易变字段与 raw_payload 原始记录，租户内与文档本体同可见性
    """
    detail = knowledge_service.get_document_detail(
        doc_id,
        tenant_id=get_current_tenant_id(),
        global_view=_is_global_admin_view(http_request),
        include_deleted=_is_platform_admin(http_request),
    )

    if not detail:
        raise ApiError(status_code=404, error="文档不存在", error_code="not_found")

    return JSONResponse(content={"success": True, "document": detail})


def _has_shared_access(to_tenant_id: str, from_tenant_id: str, source_type: str) -> bool:
    """校验 B 租户（to_tenant_id）是否对 A 租户（from_tenant_id）该分类拥有已启用的共享下载权限。

    与检索侧 `_load_shared_ranges` 判定一致（租户级授权 ∩ 数字员工级启用），避免
    下载权限与检索权限不一致：能搜到却不能下载，或反之。
    同时满足才放行：
    1. tenant_knowledge_shares 中存在 (from_tenant_id -> to_tenant_id)
    2. subagent_knowledge_sources.sources 中某 JSONB 项含
       owner_tenant_id=from_tenant_id 且 source_type=source_type
    """
    if not to_tenant_id or not from_tenant_id or not source_type:
        return False
    try:
        conn_cm = get_db_connection()
        conn = conn_cm.__enter__()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM tenant_knowledge_shares
                    WHERE from_tenant_id = %s AND to_tenant_id = %s
                ) AND EXISTS (
                    SELECT 1 FROM subagent_knowledge_sources
                    WHERE tenant_id = %s
                      AND sources @> %s::jsonb
                ) AS granted
            """, (
                from_tenant_id, to_tenant_id,
                to_tenant_id,
                json.dumps([{"owner_tenant_id": from_tenant_id, "source_type": source_type}],
                           ensure_ascii=False),
            ))
            row = cursor.fetchone()
            return bool(row["granted"]) if row else False
        finally:
            conn_cm.__exit__(None, None, None)
    except Exception as e:
        logger.warning(f"后端日志：校验共享下载权限失败: {e}")
        return False


def _can_download_document(doc_row: dict, current_tenant_id: Optional[str]) -> bool:
    """下载权限判定：
    - 当前租户匹配文档 tenant_id -> 允许
    - 无租户上下文 -> 仅允许无租户文档
    - 否则校验共享访问（租户级授权 ∩ 数字员工级启用）
    """
    doc_tenant_id = doc_row.get("tenant_id")
    source_type = doc_row.get("source_type") or ""
    if current_tenant_id:
        if doc_tenant_id == current_tenant_id:
            return True
        if doc_tenant_id and source_type:
            return _has_shared_access(current_tenant_id, doc_tenant_id, source_type)
        return False
    return doc_tenant_id is None


@router.post("/documents/{doc_id}/download_ticket")
async def create_download_ticket(doc_id: int, http_request: Request = None):
    """签发短期下载票据（5 分钟有效），供前端 <a>/window.open 直链原生下载

    浏览器导航下载无法携带 Authorization / X-Tenant-Id header，前端先经
    认证换取票据，再访问 /documents/{doc_id}/download?ticket=xxx。

    软删除文档仅 platform_admin 可审计下载，租户前台按「文档不存在」处理；
    外部来源文档（无本地文件）返回 200 + original_url（非错误，前端直接跳转原文）。
    """
    with knowledge_service._get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT tenant_id, source_type, file_path, origin, status, metadata FROM documents WHERE id = %s",
            (doc_id,),
        )
        row = cursor.fetchone()

    if not row:
        raise ApiError(status_code=404, error="文档不存在", error_code="not_found")

    # 软删除可见性：deleted 文档仅 platform_admin 可审计（与 chunks/详情口径一致）
    if row.get("status") != "active" and not _is_platform_admin(http_request):
        raise ApiError(status_code=404, error="文档不存在", error_code="not_found")

    if not _can_download_document(row, get_current_tenant_id()) \
            and not _is_global_admin_view(http_request):
        raise ApiError(status_code=403, error="无权访问该文档", error_code="forbidden")

    # 外部来源文档不提供原始文件下载：不签发下载票据，返回 200 + 原文 URL
    # 供前端跳转（属预期行为，非错误）。file_path 现存放原文链接（WP12 定版：
    # URL 即外部文档的"位置"字段），不能据此判定"有本地文件"——一律按 origin
    # 分支，防止把 URL 当本地文件路径打开
    if (row.get("origin") or "manual_upload") != "manual_upload":
        return {
            "success": True,
            "external": True,
            "message": "外部来源文档，请访问原文链接",
            "original_url": _doc_original_url(row),
        }

    from src.core.download_ticket import TICKET_TTL_SECONDS, issue_download_ticket
    from src.saas.context import get_current_user_id

    ticket = issue_download_ticket(
        f"/api/knowledge/documents/{doc_id}/download",
        row.get("tenant_id"),
        get_current_user_id(),
        # 携带角色：middleware 经票据还原 request.state.user_role，
        # platform_admin 走票据链路审计下载 deleted 文档时不丢身份
        role=getattr(http_request.state, "user_role", None) if http_request else None,
    )
    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS}


def _parse_doc_metadata(raw) -> dict:
    """documents.metadata 为 TEXT（JSON 字符串），安全解析为 dict"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _resolve_schema_doc_file(meta: dict, tenant_id: Optional[str]) -> Optional[dict]:
    """数据表 schema 文档的源文件兜底解析

    schema 文档（[数据表] 前缀）不落 documents.file_path，原始 Excel/CSV
    路径记录在 metadata.source.file_path（页面上传）或 metadata.source_info
    的 "file:" 前缀串（对话上传），据此还原下载路径与原始文件名。

    metadata.source / source_info 为用户可控字段，路径必须经租户附件目录
    白名单校验，防止构造任意路径实现认证后任意文件读取。
    """
    from src.core.storage import is_tenant_owned_file

    source = meta.get("source")
    if isinstance(source, dict):
        file_path = source.get("file_path")
        if file_path and is_tenant_owned_file(file_path, tenant_id or ""):
            filename = meta.get("source_info") or None
            if filename and str(filename).startswith("file:"):
                filename = None
            return {"file_path": file_path, "filename": filename}
    source_info = meta.get("source_info")
    if isinstance(source_info, str) and source_info.startswith("file:"):
        file_path = source_info[5:]
        if is_tenant_owned_file(file_path, tenant_id or ""):
            return {"file_path": file_path, "filename": os.path.basename(file_path)}
    return None


@router.get("/documents/{doc_id}/download")
async def download_document(doc_id: int, http_request: Request = None):
    """
    下载/预览原始文档文件

    - 新窗口打开或下载原文
    - 做租户隔离与共享范围校验：仅本租户文档或已启用共享分类可下载
    - 软删除文档仅 platform_admin 可审计下载，租户前台按「文档不存在」处理
    - 外部来源文档（无本地文件）302 重定向到原文链接
    """
    # 查询文档的 file_path + 租户归属（用于权限校验）+ 来源/状态（外部文档与软删除边界）
    with knowledge_service._get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT file_path, title, tenant_id, source_type, origin, status, metadata FROM documents WHERE id = %s",
            (doc_id,)
        )
        row = cursor.fetchone()

    # row 是 dict: {"file_path", "title", "tenant_id", "source_type", "origin", "status", "metadata"}
    if not row:
        raise ApiError(status_code=404, error="文档不存在或文件已丢失", error_code="not_found")

    # 软删除可见性：deleted 文档仅 platform_admin 可审计（与 chunks/详情口径一致）
    if row.get("status") != "active" and not _is_platform_admin(http_request):
        raise ApiError(status_code=404, error="文档不存在或文件已丢失", error_code="not_found")

    # 权限检查必须先于来源/文件分支（与 create_download_ticket 顺序一致）：
    # 否则跨租户遍历 doc_id 探测他人外部文档会拿到 302 重定向，泄漏存在性
    if not _can_download_document(row, get_current_tenant_id()) \
            and not _is_global_admin_view(http_request):
        raise ApiError(status_code=403, error="无权访问该文档", error_code="forbidden")

    if (row.get("origin") or "manual_upload") != "manual_upload":
        # 外部来源文档无本地文件（file_path 存原文链接，非本地文件路径）：
        # 302 重定向到原文。正常前端流程经票据端点 200+original_url 跳转，
        # 不会触达这里；本分支仅兜底直接导航访问的场景
        original_url = _doc_original_url(row)
        if original_url:
            return RedirectResponse(original_url, status_code=302)
        raise ApiError(status_code=404, error="文档不存在或文件已丢失", error_code="not_found")

    # 原件下载变体（腾讯文档导入勾选「保留原件」的 MD 文档）：
    # ?variant=original 时返回 metadata.original_file 登记的 DOCX 原件。
    # 票据只绑 path 不含 query，前端复用同一张票据追加 &variant=original
    variant = (http_request.query_params.get("variant") or "").strip().lower() if http_request else ""
    if variant == "original":
        from src.core.storage import is_tenant_owned_file

        meta = _parse_doc_metadata(row.get("metadata"))
        original = meta.get("original_file") if isinstance(meta, dict) else None
        original_path = original.get("file_path") if isinstance(original, dict) else None
        if not original_path:
            raise ApiError(status_code=404, error="该文档没有可下载的原件", error_code="not_found")
        # 登记由导入器写入（非用户输入），但下载目标仍按租户目录白名单校验，
        # 防止元数据被其他写入口污染后构造任意路径读取
        if not is_tenant_owned_file(original_path, row.get("tenant_id") or ""):
            logger.warning(f"后端日志：原件下载路径未通过租户目录校验 doc_id={doc_id}")
            raise ApiError(status_code=404, error="文档不存在或文件已丢失", error_code="not_found")
        if not os.path.exists(original_path):
            logger.warning(f"后端日志：原件文件不存在 doc_id={doc_id} path={original_path}")
            raise ApiError(status_code=404, error="原件文件不存在，可能已被清理", error_code="not_found")
        original_name = original.get("filename") or (row.get("title") or f"document_{doc_id}")
        logger.info(f"后端日志：下载文档原件成功 doc_id={doc_id}")
        return FileResponse(
            path=original_path,
            filename=original_name,
            media_type='application/octet-stream'
        )

    file_path = row.get("file_path")
    # schema 文档兜底：无 documents.file_path 时从 metadata 还原源文件路径与原始文件名
    download_name_base = None
    if not file_path:
        resolved = _resolve_schema_doc_file(_parse_doc_metadata(row.get("metadata")), row.get("tenant_id"))
        if resolved:
            file_path = resolved["file_path"]
            download_name_base = resolved["filename"]
    if not file_path:
        raise ApiError(status_code=404, error="文档不存在或文件已丢失", error_code="not_found")

    title = download_name_base or row.get("title") or f"document_{doc_id}"

    if not os.path.exists(file_path):
        logger.warning(f"后端日志：下载文档失败，文件不存在: {file_path}")
        raise ApiError(status_code=404, error=f"文件不存在，可能已被删除 (路径: {file_path})", error_code="not_found")

    logger.info(f"后端日志：下载文档成功，文件路径: {file_path}")
    # 从实际文件路径提取扩展名，拼到下载文件名上
    ext = Path(file_path).suffix  # 如 ".xlsx"
    download_name = title if title.endswith(ext) else title + ext

    return FileResponse(
        path=file_path,
        filename=download_name,
        media_type='application/octet-stream'
    )
