"""乐享知识库导入 API

- 凭据绑定（租户级 AK/SK，上传/解绑限租户管理员；GET 状态所有登录用户可看）
- 目录浏览代理（服务端持凭据调 OpenAPI，token/AppSecret 不下发前端）
- 导入批次：创建（本地预检 + 无变化跳过）/ 列表 / 详情 / 重试

认证：与 knowledge_tdoc.py 同模式（get_current_user + get_current_tenant_id）。
错误：走 ApiError（error_code 见 src/saas/models/enums.py）+ 业务拒绝返回
{"success": False, "error_code": ..., "error": ...}。
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from loguru import logger
from pydantic import BaseModel, Field

from src.api import auth
from src.api.api_errors import ApiError
from src.db.lxkb_import import LxkbImportBatchDB, LxkbImportItemDB, LxkbImportedDocDB
from src.saas.context import get_current_tenant_id
from src.services.lexiang_kb import (
    CredentialsNotBoundError,
    LexiangAuthError,
    LexiangClient,
    LexiangError,
    LexiangPermissionError,
    delete_credentials,
    get_credentials,
    get_status,
    save_credentials,
)
from src.services.lexiang_kb.import_service import create_batch

router = APIRouter(prefix="/api/knowledge/lxkb", tags=["knowledge-lxkb"])

# 单批导入节点数上限（防止单事务写入万级 items 拖垮批次创建与调度器）
_MAX_ENTRIES_PER_BATCH = 500


class SaveAuthRequest(BaseModel):
    app_key: str = Field(min_length=1, description="乐享开发者 ID（AppKey）")
    app_secret: str = Field(min_length=1, description="乐享开发者密码（AppSecret），仅上传不回显")


class ImportEntryItem(BaseModel):
    entry_id: str = Field(description="乐享知识节点 ID")
    title: str = ""
    entry_type: str = Field(default="", description="page/file/video/audio/folder/smartsheet")
    updated_at: Optional[str] = Field(default=None, description="节点更新时间（无变化跳过判定）")


class CreateImportRequest(BaseModel):
    entries: List[ImportEntryItem]


def _require_auth(http_request: Request) -> Dict[str, Any]:
    current_user = auth.get_current_user(http_request)
    if not current_user:
        raise ApiError(status_code=401, error="未登录", error_code="unauthorized")
    tenant_id = get_current_tenant_id()
    if not tenant_id:
        raise ApiError(status_code=403, error="缺少租户上下文", error_code="forbidden")
    return {"user_id": str(current_user.get("user_id")), "tenant_id": tenant_id,
            "role": current_user.get("role") or "user"}


def _require_tenant_admin(ctx: Dict[str, Any]) -> None:
    """凭据上传/解绑限租户管理员（platform_admin 代租户操作亦放行）。"""
    if ctx["role"] not in ("tenant_admin", "platform_admin"):
        raise ApiError(status_code=403, error="仅租户管理员可管理乐享知识库凭据", error_code="forbidden")


def _credentials_or_409(tenant_id: str):
    try:
        return get_credentials(tenant_id)
    except CredentialsNotBoundError as e:
        raise ApiError(status_code=409, error=str(e), error_code="forbidden")


def _lexiang_error_to_api(e: LexiangError, op: str) -> ApiError:
    """乐享 API 错误转 HTTP 响应（403 给可操作指引）。"""
    if isinstance(e, LexiangAuthError):
        return ApiError(status_code=409, error=f"乐享凭证无效，请核对或重新绑定 AppKey/AppSecret（{e.message}）",
                        error_code="forbidden")
    if isinstance(e, LexiangPermissionError):
        return ApiError(
            status_code=403,
            error=(
                f"乐享接口权限不足：{e.message}。请在乐享管理后台给该凭证勾选对应接口权限；"
                "若凭证绑定了团队授权，团队/知识库列表等公司维度接口不可调用，需调整授权范围"
            ),
            error_code="forbidden",
        )
    return ApiError(status_code=502, error=f"乐享接口错误（{op}）：{e.message}", error_code="internal_error")


# ------------------------------- 凭据绑定 -------------------------------

@router.get("/auth")
async def get_auth_status(http_request: Request):
    ctx = _require_auth(http_request)
    return {"success": True, **get_status(ctx["tenant_id"])}


@router.post("/auth")
async def save_auth(request: SaveAuthRequest, http_request: Request):
    """上传/更新租户级 AK/SK（限租户管理员；AppSecret 加密落库，不回显）。"""
    ctx = _require_auth(http_request)
    _require_tenant_admin(ctx)
    try:
        save_credentials(
            tenant_id=ctx["tenant_id"],
            app_key=request.app_key.strip(),
            app_secret=request.app_secret.strip(),
        )
    except Exception as e:
        logger.opt(exception=True).error(f"乐享知识库凭据保存失败: {e}")
        raise ApiError(status_code=500, error="凭据保存失败", error_code="internal_error")
    # 保存后即时验证：调一次团队列表（凭据无效在此暴露，避免用户浏览时才发现）
    try:
        creds = get_credentials(ctx["tenant_id"])
        async with LexiangClient(creds, ctx["tenant_id"]) as client:
            await client.list_teams(limit=1)
    except LexiangError as e:
        # 验证失败不回滚凭据（可能只是权限未勾选），返回提示由管理员自行判断
        logger.warning(f"乐享知识库凭据验证未通过 tenant_id={ctx['tenant_id']}: {e}")
        return {"success": True, "verified": False,
                "verify_error": f"凭据已保存，但验证未通过：{e.message}",
                **get_status(ctx["tenant_id"])}
    return {"success": True, "verified": True, **get_status(ctx["tenant_id"])}


@router.delete("/auth")
async def remove_auth(http_request: Request):
    ctx = _require_auth(http_request)
    _require_tenant_admin(ctx)
    deleted = delete_credentials(ctx["tenant_id"])
    return {"success": True, "deleted": deleted}


# ------------------------------- 目录浏览 -------------------------------

@router.get("/teams")
async def list_teams(http_request: Request, page_token: str = "", limit: int = 100):
    ctx = _require_auth(http_request)
    creds = _credentials_or_409(ctx["tenant_id"])
    try:
        async with LexiangClient(creds, ctx["tenant_id"]) as client:
            teams, next_token = await client.list_teams(limit=limit, page_token=page_token)
    except LexiangError as e:
        raise _lexiang_error_to_api(e, "获取团队列表")
    return {
        "success": True,
        "items": [{"team_id": t.team_id, "name": t.name, "code": t.code} for t in teams],
        "next_page_token": next_token,
    }


@router.get("/spaces")
async def list_spaces(http_request: Request, team_id: str, page_token: str = "", limit: int = 100):
    ctx = _require_auth(http_request)
    if not team_id.strip():
        raise ApiError(status_code=422, error="缺少 team_id", error_code="invalid_params")
    creds = _credentials_or_409(ctx["tenant_id"])
    try:
        async with LexiangClient(creds, ctx["tenant_id"]) as client:
            spaces, next_token = await client.list_spaces(team_id.strip(), limit=limit, page_token=page_token)
    except LexiangError as e:
        raise _lexiang_error_to_api(e, "获取知识库列表")
    return {
        "success": True,
        "items": [{"space_id": s.space_id, "name": s.name, "root_entry_id": s.root_entry_id} for s in spaces],
        "next_page_token": next_token,
    }


@router.get("/entries")
async def list_entries(
    http_request: Request, space_id: str, parent_id: str = "",
    page_token: str = "", limit: int = 100,
):
    """浏览知识节点列表（parent_id 缺省 = 知识库根目录）；标注已导入/无变化状态。"""
    ctx = _require_auth(http_request)
    if not space_id.strip():
        raise ApiError(status_code=422, error="缺少 space_id", error_code="invalid_params")
    creds = _credentials_or_409(ctx["tenant_id"])
    try:
        async with LexiangClient(creds, ctx["tenant_id"]) as client:
            entries, next_token = await client.list_entries(
                space_id.strip(), parent_id=parent_id.strip(), limit=limit, page_token=page_token
            )
    except LexiangError as e:
        raise _lexiang_error_to_api(e, "获取知识节点列表")

    # 仅根目录层标注 imported（子层按需请求，避免全量映射重复拉取）
    imported_map = LxkbImportedDocDB.get_all(ctx["tenant_id"]) if not parent_id else {}
    items = []
    for e in entries:
        mapped = imported_map.get(e.entry_id)
        unchanged = bool(mapped and mapped.get("entry_updated_at") and e.updated_at
                         and str(mapped["entry_updated_at"]) == str(e.updated_at))
        items.append({
            "entry_id": e.entry_id,
            "title": e.name,
            "entry_type": e.entry_type,
            "has_children": e.has_children,
            "updated_at": e.updated_at,
            "imported": bool(mapped),
            "unchanged": unchanged,
        })
    return {"success": True, "items": items, "next_page_token": next_token}


# ------------------------------- 导入批次 -------------------------------

@router.post("/imports")
async def create_import(request: CreateImportRequest, http_request: Request):
    """创建导入批次（本地预检 + 无变化跳过在服务端完成）。"""
    ctx = _require_auth(http_request)
    _credentials_or_409(ctx["tenant_id"])  # 未绑定先拦截，避免批次进队后全挂
    if len(request.entries) > _MAX_ENTRIES_PER_BATCH:
        raise ApiError(
            status_code=422,
            error=f"单批最多导入 {_MAX_ENTRIES_PER_BATCH} 个知识节点，请分批操作",
            error_code="invalid_params",
        )
    result = create_batch(
        tenant_id=ctx["tenant_id"],
        user_id=ctx["user_id"],
        entries=[e.model_dump() for e in request.entries],
    )
    # 业务拒绝（无可导入项）时 success=False；error_code=invalid_params 供前端本地化
    if not result.get("success"):
        result.setdefault("error_code", "invalid_params")
    return result


def _serialize_item(row: Dict[str, Any]) -> Dict[str, Any]:
    d = dict(row)
    for k in ("created_at", "updated_at", "next_retry_at"):
        if d.get(k) is not None and hasattr(d[k], "isoformat"):
            d[k] = d[k].isoformat()
    return d


@router.get("/imports")
async def list_imports(http_request: Request, page: int = 1, page_size: int = 20):
    ctx = _require_auth(http_request)
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    batches, total = LxkbImportBatchDB.list_by_tenant(ctx["tenant_id"], page, page_size)
    return {"success": True, "items": batches, "total": total, "page": page, "page_size": page_size}


@router.get("/imports/{batch_id}")
async def get_import(batch_id: str, http_request: Request):
    """批次详情 + items（前端轮询此接口，2s 间隔）。"""
    ctx = _require_auth(http_request)
    batch = LxkbImportBatchDB.get(batch_id, ctx["tenant_id"])
    if not batch:
        raise ApiError(status_code=404, error="批次不存在", error_code="not_found")
    items = LxkbImportItemDB.list_by_batch(batch_id)
    return {
        "success": True,
        "batch": batch,
        "items": [_serialize_item(i) for i in items],
    }


@router.post("/imports/{batch_id}/retry")
async def retry_import(batch_id: str, http_request: Request):
    """重试批次内 failed items（重置为 pending，调度器下一轮领取）。"""
    ctx = _require_auth(http_request)
    batch = LxkbImportBatchDB.get(batch_id, ctx["tenant_id"])
    if not batch:
        raise ApiError(status_code=404, error="批次不存在", error_code="not_found")
    if batch.get("status") == "running":
        return {"success": False, "error_code": "invalid_params", "error": "批次执行中，无法重试"}
    reset = LxkbImportItemDB.reset_failed_for_retry(batch_id)
    return {"success": True, "reset_count": reset}
