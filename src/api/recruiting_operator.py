"""招聘操作智能体简历库 API（薄壳）

保存从 BOSS 直聘 CLI 采集的候选人简历（截图图片、OCR 文本、基本信息、关联职位、获取日期），
供前端「简历库」业务页浏览 / 筛选 / 编辑状态。

分层说明（2026-08-16 架构升级）：
- 核心业务逻辑已抽至 src/services/recruiting_resume_service.py（服务层）
- 本模块只做 HTTP 适配：saas context 取租户 / auth 取用户 / ValueError → 400 / 未命中 → 404
- 智能体入库走本地工具 boss_resume_detail → 服务层，不走本 HTTP API
- 端点函数签名与响应格式保持不变（前端与既有集成测试兼容）

一套 CRUD API（表 bs_recruiting_operator_resumes）：
- 简历列表（分页 + keyword/job_name/job_id/status/fetched_at 区间筛选，轻量不含 ocr_text）
- 职位下拉（distinct job_name）
- 创建（支持 images=file_id 引用 与 images_base64 直传两路合并，base64 落盘转 file_id；job_id 硬关联）
- 详情（含 ocr_text / images / candidate_info）
- 更新（status / remark / job_name / job_id / candidate_name / candidate_info）
- 删除

一套职位库 CRUD API（表 bs_recruiting_operator_jobs / bs_recruiting_operator_job_scripts，
服务层 src/services/recruiting_job_service.py，前端「职位库」业务页）：
- 职位列表（含简历/匹配统计；不做预置数据，空职位库是合法状态）
- 职位 CRUD（删职位级联删其话术）
- 话术 CRUD（固定四分类：初次开场/了解摸底/追问细节/邀约推进）
- 职位要求档位候选（静态：经验/学历/薪资下拉，简历-职位匹配 Phase 5）

一套简历时间线 API（表 bs_recruiting_operator_resume_comm_logs / bs_recruiting_operator_resume_invitations，
服务层 src/services/recruiting_resume_timeline_service.py，第④期，前端简历详情页两 tab）：
- 沟通记录：GET/POST /resumes/{resume_id}/comm-logs、DELETE /comm-logs/{log_id}
- 邀约记录：GET/POST /resumes/{resume_id}/invitations、PATCH/DELETE /invitations/{invitation_id}
- 企微通知留痕：GET /resumes/{resume_id}/notify-logs（单候选人推送时关联该简历的留痕）
- 本期仅页面手动补录；agent 端 boss_send_to 自动回写为下一期

所有 API 必须遵循租户隔离规范（[backend_dev.md SaaS 租户隔离规范]）：
- 通过 get_current_tenant_id() 取租户
- 所有查询带 tenant_id 过滤

按账号可见（2026-12）：简历端点经 _resume_owner_user_id 计算可见范围并透传服务层——
管理员（tenant_admin / platform_admin，含平台管理员代管租户）本租户全部可见，
普通账号（role='user'）仅本人采集或录入的简历（user_id 为空的无归属简历仅管理员可见），
范围外的简历及子资源一律按「不存在」404 处理（与跨租户口径一致）。
"""
from __future__ import annotations

import asyncio
import re
from uuid import UUID
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from src.local_tools import boss_poll
from src.saas.context import get_current_tenant_id
from src.api.auth import get_current_user
from src.saas.permissions.checker import is_tenant_admin
from src.services import recruiting_resume_service as resume_service
from src.services import recruiting_job_service as job_service
from src.services import recruiting_match_service as match_service
from src.services import recruiting_notify_service as notify_service
from src.services import recruiting_resume_timeline_service as timeline_service
# 兼容再导出：既有调用方（src/db/database.py 启动初始化、集成测试）沿用旧导入路径
from src.services.recruiting_resume_service import (  # noqa: F401
    RESUME_SOURCES,
    RESUME_STATUSES,
    init_recruiting_operator_tables,
)
from src.services.recruiting_job_service import (  # noqa: F401
    SCRIPT_CATEGORIES,
    init_recruiting_job_tables,
)
from src.services.recruiting_resume_timeline_service import (  # noqa: F401
    init_recruiting_timeline_tables,
)

router = APIRouter(prefix="/api/recruiting-operator", tags=["招聘操作智能体-简历库"])


# ============== HTTP 适配工具函数 ==============

def _sanitize_error_info(error_msg: str) -> str:
    """过滤错误信息中的敏感信息"""
    if not error_msg:
        return error_msg
    patterns = [
        r'password["\s:=]+\S+',
        r'api[_-]?key["\s:=]+\S+',
        r'token["\s:=]+\S+',
        r'secret["\s:=]+\S+',
    ]
    sanitized = error_msg
    for pattern in patterns:
        sanitized = re.sub(pattern, lambda m: m.group(0).split('=')[0] + '=***', sanitized, flags=re.IGNORECASE)
    return sanitized


def _error_response(error: str, debug: str, status_code: int = 500) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "error": error, "debug": _sanitize_error_info(debug)},
    )


def _require_tenant() -> Optional[str]:
    """获取当前租户 ID（SaaS 模式下必填）"""
    tenant_id = get_current_tenant_id()
    return tenant_id


def _resume_owner_user_id(request: Request) -> Optional[str]:
    """简历可见范围。

    管理员（tenant_admin / platform_admin，含平台管理员代管租户）返回 None = 本租户全部可见；
    普通账号返回自身 user_id = 仅本人采集或录入的简历，范围外的简历按不存在处理。
    """
    user = get_current_user(request)
    return None if is_tenant_admin(user) else user["user_id"]


# ============== 请求模型 ==============

class ResumeImageRef(BaseModel):
    """已上传图片引用（前端先调 /api/upload 拿 file_id）"""
    file_id: str = Field(..., description="已上传文件的 file_id")
    name: Optional[str] = Field(None, description="显示名")


class ResumeImageBase64(BaseModel):
    """base64 直传图片（CLI 采集截图入库用）"""
    data: str = Field(..., description="base64 数据，兼容 data:image/png;base64, 前缀")
    name: Optional[str] = Field(None, description="显示名")
    mime_type: str = Field(..., description="MIME 类型，必须 image/*")


class CreateResumeRequest(BaseModel):
    candidate_name: str = Field(..., description="候选人姓名")
    job_name: Optional[str] = Field(None, description="关联职位名（显示用；与 job_id 二选一，job_id 优先回填规范名）")
    job_id: Optional[str] = Field(None, description="关联职位 id（硬关联，须为本租户职位；服务层校验并回填规范职位名）")
    candidate_info: Optional[Dict[str, Any]] = Field(None, description="基本信息（学历/工作年限/期望薪资/城市等，key 灵活）")
    ocr_text: Optional[str] = Field(None, description="OCR 全文")
    images: Optional[List[ResumeImageRef]] = Field(None, description="已上传图片引用列表（有序）")
    images_base64: Optional[List[ResumeImageBase64]] = Field(None, description="base64 图片直传列表（服务端落盘转 file_id）")
    source: str = Field("manual", description="来源：boss=CLI 入库 / boss_inbound=牛人主动 CLI 入库 / manual=页面补录")
    fetched_at: Optional[str] = Field(None, description="获取简历日期（ISO 字符串，缺省为当前时间）")
    remark: Optional[str] = Field(None, description="备注")


class UpdateResumeRequest(BaseModel):
    candidate_name: Optional[str] = Field(None, description="候选人姓名")
    job_name: Optional[str] = Field(None, description="关联职位名（显示用）")
    job_id: Optional[str] = Field(
        None,
        description=(
            "关联职位 id 三态：不传=不修改；空串=清除关联（job_id/job_name 置 NULL）；"
            "非空=校验属本租户后硬关联并回填规范职位名"
        ),
    )
    candidate_info: Optional[Dict[str, Any]] = Field(None, description="基本信息")
    status: Optional[str] = Field(None, description="状态：new/viewed/shortlisted/interviewed/rejected")
    remark: Optional[str] = Field(None, description="备注")


# ============== 简历库 API ==============

@router.get("/resumes")
async def list_resumes(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = Query(None, description="按候选人姓名模糊搜索"),
    job_name: Optional[str] = Query(None, description="按关联职位名筛选（文本精确匹配）"),
    job_id: Optional[str] = Query(None, description="按关联职位 id 筛选（硬关联精确匹配）"),
    status: Optional[str] = Query(None, description="按状态筛选"),
    fetched_at_from: Optional[str] = Query(None, description="获取日期起（YYYY-MM-DD 或 ISO）"),
    fetched_at_to: Optional[str] = Query(None, description="获取日期止（YYYY-MM-DD 或 ISO）"),
):
    """简历列表（分页 + 筛选，轻量不含 ocr_text，按 created_at DESC；按账号可见）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        owner_user_id = _resume_owner_user_id(request)

        try:
            data = resume_service.list_resumes(
                tenant_id,
                page=page, page_size=page_size, keyword=keyword, job_name=job_name,
                job_id=job_id, status=status,
                fetched_at_from=fetched_at_from, fetched_at_to=fetched_at_to,
                owner_user_id=owner_user_id,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)

        return {"success": True, "data": data}
    except Exception as e:
        logger.opt(exception=True).error(f"简历列表查询失败: {e}")
        return _error_response("简历列表查询失败", str(e))


@router.get("/resumes/jobs")
async def list_resume_jobs(request: Request):
    """该租户已录入的 distinct 职位列表（筛选下拉用；按账号可见范围）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        jobs = resume_service.list_distinct_jobs(
            tenant_id, owner_user_id=_resume_owner_user_id(request)
        )
        return {"success": True, "data": {"jobs": jobs}}
    except Exception as e:
        logger.opt(exception=True).error(f"简历职位列表查询失败: {e}")
        return _error_response("简历职位列表查询失败", str(e))


@router.post("/resumes")
async def create_resume(req: CreateResumeRequest, request: Request):
    """创建简历记录（images 引用路与 images_base64 直传路合并入库，base64 优先落盘转 file_id）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)

        user = get_current_user(request)
        user_id = user.get("user_id") if user else None

        try:
            record = resume_service.create_resume_record(
                tenant_id,
                user_id,
                candidate_name=req.candidate_name,
                job_name=req.job_name,
                job_id=req.job_id,
                candidate_info=req.candidate_info,
                ocr_text=req.ocr_text,
                images=[item.model_dump() for item in (req.images or [])],
                images_base64=[item.model_dump() for item in (req.images_base64 or [])],
                source=req.source,
                fetched_at=req.fetched_at,
                remark=req.remark,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)

        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"简历创建失败: {e}")
        return _error_response("简历创建失败", str(e))


@router.get("/resumes/{resume_id}")
async def get_resume(resume_id: int, request: Request):
    """简历详情（含 ocr_text / images / candidate_info；按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        record = resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        )
        if record is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"简历详情查询失败: {e}")
        return _error_response("简历详情查询失败", str(e))


@router.patch("/resumes/{resume_id}")
async def update_resume(resume_id: int, req: UpdateResumeRequest, request: Request):
    """更新简历（仅传的字段：status/remark/job_name/job_id/candidate_name/candidate_info），updated_at=NOW()"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)

        try:
            record = resume_service.update_resume(
                tenant_id,
                resume_id,
                candidate_name=req.candidate_name,
                job_name=req.job_name,
                job_id=req.job_id,
                candidate_info=req.candidate_info,
                status=req.status,
                remark=req.remark,
                owner_user_id=_resume_owner_user_id(request),
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if record is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)

        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"简历更新失败: {e}")
        return _error_response("简历更新失败", str(e))


@router.delete("/resumes/{resume_id}")
async def delete_resume(resume_id: int, request: Request):
    """删除简历（仅删除库记录，不删除底层图片文件；按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if not resume_service.delete_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ):
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        return {"success": True}
    except Exception as e:
        logger.opt(exception=True).error(f"简历删除失败: {e}")
        return _error_response("简历删除失败", str(e))


@router.post("/resumes/{resume_id}/re-evaluate")
async def re_evaluate_resume(resume_id: int, request: Request):
    """重新评分（前端「重新评分」按钮）：v2 优先 VL 看库中简历图评估（含总结回写）；
    无图历史记录回退文本评分路径。失败不抛错：返回 data 带 note 说明原因（库中原值保留）。
    """
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        result = await match_service.re_evaluate(tenant_id, resume_id)
        return {"success": True, "data": result}
    except Exception as e:
        logger.opt(exception=True).error(f"简历重新评分失败: {e}")
        return _error_response("简历重新评分失败", str(e))


# ============== 简历时间线（沟通记录 / 邀约记录）请求模型（第④期） ==============

class CreateCommLogRequest(BaseModel):
    direction: str = Field(..., description="沟通方向：out=我方发出 / in=候选人来信")
    channel: str = Field("boss", description="沟通渠道：boss=BOSS直聘 / wecom=企业微信 / phone=电话 / other=其他")
    content: str = Field(..., description="沟通内容全文")
    occurred_at: Optional[str] = Field(
        None,
        description="沟通发生时间（ISO 字符串，可选）——回写历史聊天时传原始时间戳；缺省=当前时间",
    )


class CreateInvitationRequest(BaseModel):
    interview_at: Optional[str] = Field(None, description="面试时间（ISO 字符串，可空）")
    interviewer: Optional[str] = Field(None, description="面试官")
    method: Optional[str] = Field(None, description="面试方式（自由文本：现场/电话/视频面试等）")
    status: str = Field(
        "pending",
        description="邀约状态：pending=待确认 / confirmed=已确认 / done=已到面 / noshow=未到面 / cancelled=已取消",
    )
    notes: Optional[str] = Field(None, description="备注")


class UpdateInvitationRequest(BaseModel):
    """仅传的字段更新（None=不修改该字段）"""

    interview_at: Optional[str] = Field(None, description="面试时间（ISO 字符串；不传=不修改）")
    interviewer: Optional[str] = Field(None, description="面试官（不传=不修改）")
    method: Optional[str] = Field(None, description="面试方式（不传=不修改）")
    status: Optional[str] = Field(None, description="邀约状态（不传=不修改）")
    notes: Optional[str] = Field(None, description="备注（不传=不修改）")


# ============== 简历时间线 API（沟通记录 / 邀约记录，第④期） ==============

@router.get("/resumes/{resume_id}/comm-logs")
async def list_comm_logs(resume_id: int, request: Request):
    """某简历的沟通记录列表（created_at DESC；按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        items = timeline_service.list_comm_logs(tenant_id, resume_id)
        return {"success": True, "data": {"items": items}}
    except Exception as e:
        logger.opt(exception=True).error(f"沟通记录列表查询失败: {e}")
        return _error_response("沟通记录列表查询失败", str(e))


@router.post("/resumes/{resume_id}/comm-logs")
async def create_comm_log(resume_id: int, req: CreateCommLogRequest, request: Request):
    """补录一条沟通记录（操作人取当前登录用户；按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)

        user = get_current_user(request)
        user_id = user.get("user_id") if user else None

        try:
            record = timeline_service.create_comm_log(
                tenant_id, resume_id,
                direction=req.direction, channel=req.channel,
                content=req.content, user_id=user_id,
                occurred_at=req.occurred_at,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)

        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"沟通记录补录失败: {e}")
        return _error_response("沟通记录补录失败", str(e))


@router.delete("/comm-logs/{log_id}")
async def delete_comm_log(log_id: int, request: Request):
    """删除一条沟通记录（仅本租户；按账号可见，他人简历下的记录按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if not timeline_service.delete_comm_log(
            tenant_id, log_id, owner_user_id=_resume_owner_user_id(request)
        ):
            return _error_response("沟通记录不存在", f"log_id={log_id} not found", 404)
        return {"success": True}
    except Exception as e:
        logger.opt(exception=True).error(f"沟通记录删除失败: {e}")
        return _error_response("沟通记录删除失败", str(e))


@router.get("/resumes/{resume_id}/invitations")
async def list_invitations(resume_id: int, request: Request):
    """某简历的邀约记录列表（created_at DESC，一简历可多次邀约；按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        items = timeline_service.list_invitations(tenant_id, resume_id)
        return {"success": True, "data": {"items": items}}
    except Exception as e:
        logger.opt(exception=True).error(f"邀约记录列表查询失败: {e}")
        return _error_response("邀约记录列表查询失败", str(e))


@router.post("/resumes/{resume_id}/invitations")
async def create_invitation(resume_id: int, req: CreateInvitationRequest, request: Request):
    """发起一条邀约记录（按账号可见，范围外按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)

        try:
            record = timeline_service.create_invitation(
                tenant_id, resume_id,
                interview_at=req.interview_at, interviewer=req.interviewer,
                method=req.method, status=req.status, notes=req.notes,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)

        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"邀约记录创建失败: {e}")
        return _error_response("邀约记录创建失败", str(e))


@router.patch("/invitations/{invitation_id}")
async def update_invitation(invitation_id: int, req: UpdateInvitationRequest, request: Request):
    """更新邀约（仅传的字段：interview_at/interviewer/method/status/notes），updated_at=NOW()"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            record = timeline_service.update_invitation(
                tenant_id, invitation_id,
                interview_at=req.interview_at, interviewer=req.interviewer,
                method=req.method, status=req.status, notes=req.notes,
                owner_user_id=_resume_owner_user_id(request),
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if record is None:
            return _error_response("邀约记录不存在", f"invitation_id={invitation_id} not found", 404)

        return {"success": True, "data": record}
    except Exception as e:
        logger.opt(exception=True).error(f"邀约记录更新失败: {e}")
        return _error_response("邀约记录更新失败", str(e))


@router.delete("/invitations/{invitation_id}")
async def delete_invitation(invitation_id: int, request: Request):
    """删除一条邀约记录（仅本租户，误录入的邀约可删除；按账号可见，他人简历下的按不存在处理）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if not timeline_service.delete_invitation(
            tenant_id, invitation_id, owner_user_id=_resume_owner_user_id(request)
        ):
            return _error_response("邀约记录不存在", f"invitation_id={invitation_id} not found", 404)
        return {"success": True}
    except Exception as e:
        logger.opt(exception=True).error(f"邀约记录删除失败: {e}")
        return _error_response("邀约记录删除失败", str(e))


@router.get("/resumes/{resume_id}/notify-logs")
async def list_resume_notify_logs(resume_id: int, request: Request):
    """某简历的企微通知留痕列表（kind=pre 事前知会 / done 事后通报，created_at DESC，最近 20 条；按账号可见）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        if resume_service.get_resume(
            tenant_id, resume_id, owner_user_id=_resume_owner_user_id(request)
        ) is None:
            return _error_response("简历不存在", f"resume_id={resume_id} not found", 404)
        items = notify_service.list_notify_logs_by_resume(tenant_id, resume_id)
        return {"success": True, "data": {"items": items}}
    except Exception as e:
        logger.opt(exception=True).error(f"企微通知留痕查询失败: {e}")
        return _error_response("企微通知留痕查询失败", str(e))


# ============== 职位库请求模型 ==============

class CreateJobRequest(BaseModel):
    job_name: str = Field(..., description="职位名称")
    notes: Optional[str] = Field(None, description="职位备注（技术栈/团队说明等）")
    status: Optional[str] = Field(None, description="职位状态：active=正常可选（默认）/ paused=暂停存档")
    match_threshold: Optional[int] = Field(None, description="匹配及格线 0-100（默认 70，服务层校验取值范围）")
    greeting_mode: Optional[str] = Field(None, description="自动打招呼方式 immediate / ranked，不代表发送授权")
    job_requirements: Optional[Dict[str, Any]] = Field(
        None,
        description="职位筛选模板：experiences/educations/job_statuses 多选、salary_range 手填 K 范围、vip_filters 高级筛选；兼容旧 experience/salary。keywords 为评分关键词，不是 BOSS 牛人关键词",
    )


class UpdateJobRequest(BaseModel):
    job_name: Optional[str] = Field(None, description="职位名称")
    notes: Optional[str] = Field(None, description="职位备注")
    status: Optional[str] = Field(None, description="职位状态：active/paused")
    match_threshold: Optional[int] = Field(None, description="匹配及格线 0-100（服务层校验取值范围）")
    greeting_mode: Optional[str] = Field(None, description="自动打招呼方式 immediate / ranked，不代表发送授权")
    job_requirements: Optional[Dict[str, Any]] = Field(
        None, description="结构化职位要求（结构校验同创建；传 {} 清空）"
    )


class CreateJobScriptRequest(BaseModel):
    category: str = Field(..., description="话术分类：初次开场/了解摸底/追问细节/邀约推进")
    title: str = Field(..., description="话术标题（分类内小标题）")
    content: str = Field(..., description="话术正文，支持 {{占位符}}（复制后手动替换）")
    sort_order: int = Field(0, description="分类内排序，默认 0")


class UpdateJobScriptRequest(BaseModel):
    category: Optional[str] = Field(None, description="话术分类")
    title: Optional[str] = Field(None, description="话术标题")
    content: Optional[str] = Field(None, description="话术正文")
    sort_order: Optional[int] = Field(None, description="分类内排序")


# ============== 职位库 API ==============

@router.get("/jobs")
async def list_jobs(request: Request):
    """职位列表（按 created_at DESC，含话术数与已用分类、简历数与匹配数；空职位库返回空列表。

    简历/匹配统计按当前账号可见范围计算（普通账号只统计本人简历）。）
    """
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        jobs = job_service.list_jobs(
            tenant_id, owner_user_id=_resume_owner_user_id(request)
        )
        return {"success": True, "data": {"items": jobs}}
    except Exception as e:
        logger.opt(exception=True).error(f"职位列表查询失败: {e}")
        return _error_response("职位列表查询失败", str(e))


# 职位要求档位候选（简历-职位匹配 Phase 5，前端职位弹框下拉用）。
# 静态常量（无状态数据）：参考 BOSS 常见档位给出候选，真值档位由 CLI boss_filter_options
# 在筛选链路运行时校准。普通历史档位保持兼容；新 VIP 模板按已观测选项校验。
REQUIREMENT_EXPERIENCE_OPTIONS = job_service.REQUIREMENT_EXPERIENCE_OPTIONS
REQUIREMENT_EDUCATION_OPTIONS = job_service.REQUIREMENT_EDUCATION_OPTIONS
REQUIREMENT_SALARY_OPTIONS: List[str] = ["3-5K", "5-10K", "10-15K", "15-25K", "25-50K", "50K以上"]


@router.get("/jobs/requirement-options")
async def get_requirement_options(request: Request):
    """普通/VIP 筛选模板候选，旧 experience/salary 候选键保留兼容。

    注意：本路由须声明在 /jobs/{job_id} 之前，避免 "requirement-options" 被当作 job_id 匹配。
    """
    return {
        "success": True,
        "data": {
            "experience": REQUIREMENT_EXPERIENCE_OPTIONS,
            "educations": REQUIREMENT_EDUCATION_OPTIONS,
            "salary": REQUIREMENT_SALARY_OPTIONS,
            "experiences": REQUIREMENT_EXPERIENCE_OPTIONS,
            "job_statuses": job_service.REQUIREMENT_JOB_STATUS_OPTIONS,
            "vip_filters": job_service.VIP_FILTER_OPTIONS,
        },
    }


@router.post("/jobs")
async def create_job(req: CreateJobRequest, request: Request):
    """创建职位（tenant_id+job_name 唯一，重名 400；status/match_threshold/job_requirements 校验）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            job = job_service.create_job(
                tenant_id,
                job_name=req.job_name,
                notes=req.notes,
                status=req.status,
                match_threshold=req.match_threshold,
                job_requirements=req.job_requirements,
                greeting_mode=req.greeting_mode,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        return {"success": True, "data": job}
    except Exception as e:
        logger.opt(exception=True).error(f"职位创建失败: {e}")
        return _error_response("职位创建失败", str(e))


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request):
    """职位详情（含全部话术 scripts 平铺 + script_groups 按分类分组）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            job = job_service.get_job(tenant_id, job_id)
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if job is None:
            return _error_response("职位不存在", f"job_id={job_id} not found", 404)
        return {"success": True, "data": job}
    except Exception as e:
        logger.opt(exception=True).error(f"职位详情查询失败: {e}")
        return _error_response("职位详情查询失败", str(e))


@router.get("/jobs/{job_id}/boss-poll")
async def get_boss_poll(job_id: UUID, request: Request):
    return await _boss_poll(request, job_id)


@router.put("/jobs/{job_id}/boss-poll")
async def set_boss_poll(job_id: UUID, request: Request, body: boss_poll.PollSettings):
    return await _boss_poll(request, job_id, body)


async def _boss_poll(request, job_id, body=None):
    tenant, user = _require_tenant(), get_current_user(request)
    if not tenant or not user or not user.get("user_id"):
        return _error_response("无法确认当前用户", "Missing poll owner", 403)
    try:
        scope = tenant, user['user_id'], str(job_id)
        data = await asyncio.to_thread(boss_poll.get, *scope) if body is None else await asyncio.to_thread(
            boss_poll.save, *scope, body)
        return {"success": True, "data": data}
    except ValueError as error:
        return _error_response(str(error), "Invalid poll settings", 400)
    except Exception as error:
        logger.error("BOSS 跟进设置操作失败，error={}", type(error).__name__)
        return _error_response("跟进设置操作失败", type(error).__name__)


@router.patch("/jobs/{job_id}")
async def update_job(job_id: str, req: UpdateJobRequest, request: Request):
    """更新职位（仅传的字段：job_name/notes/status/match_threshold/job_requirements），updated_at=NOW()"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            job = job_service.update_job(
                tenant_id,
                job_id,
                job_name=req.job_name,
                notes=req.notes,
                status=req.status,
                match_threshold=req.match_threshold,
                job_requirements=req.job_requirements,
                greeting_mode=req.greeting_mode,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if job is None:
            return _error_response("职位不存在", f"job_id={job_id} not found", 404)
        return {"success": True, "data": job}
    except Exception as e:
        logger.opt(exception=True).error(f"职位更新失败: {e}")
        return _error_response("职位更新失败", str(e))


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, request: Request):
    """删除职位（物理删，级联删其全部话术）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            deleted = job_service.delete_job(tenant_id, job_id)
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if not deleted:
            return _error_response("职位不存在", f"job_id={job_id} not found", 404)
        return {"success": True}
    except Exception as e:
        logger.opt(exception=True).error(f"职位删除失败: {e}")
        return _error_response("职位删除失败", str(e))


@router.post("/jobs/{job_id}/scripts")
async def create_job_script(job_id: str, req: CreateJobScriptRequest, request: Request):
    """给职位添加话术（固定四分类）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            script = job_service.create_script(
                tenant_id, job_id,
                category=req.category, title=req.title, content=req.content,
                sort_order=req.sort_order,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if script is None:
            return _error_response("职位不存在", f"job_id={job_id} not found", 404)
        return {"success": True, "data": script}
    except Exception as e:
        logger.opt(exception=True).error(f"话术创建失败: {e}")
        return _error_response("话术创建失败", str(e))


@router.patch("/scripts/{script_id}")
async def update_job_script(script_id: str, req: UpdateJobScriptRequest, request: Request):
    """更新话术（仅传的字段：category/title/content/sort_order）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            script = job_service.update_script(
                tenant_id, script_id,
                category=req.category, title=req.title, content=req.content,
                sort_order=req.sort_order,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if script is None:
            return _error_response("话术不存在", f"script_id={script_id} not found", 404)
        return {"success": True, "data": script}
    except Exception as e:
        logger.opt(exception=True).error(f"话术更新失败: {e}")
        return _error_response("话术更新失败", str(e))


@router.delete("/scripts/{script_id}")
async def delete_job_script(script_id: str, request: Request):
    """删除话术（物理删）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            deleted = job_service.delete_script(tenant_id, script_id)
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if not deleted:
            return _error_response("话术不存在", f"script_id={script_id} not found", 404)
        return {"success": True}
    except Exception as e:
        logger.opt(exception=True).error(f"话术删除失败: {e}")
        return _error_response("话术删除失败", str(e))


# ============== 面试邀约企微通知 API（Phase 1，设计 recruiting-interview-notify §3/§4） ==============

class NotifySettingsRequest(BaseModel):
    """通知设置更新请求。

    webhook_url 三态：掩码（***开头）或空串=保留旧值；null=清除；其他非空=新明文（服务层加密存储）。
    """

    enabled: Optional[bool] = Field(None, description="总开关（默认 false，未开启不发通知）")
    webhook_url: Optional[str] = Field(
        None, description="企微机器人 webhook：新明文直接传；*** 掩码或空串=保留旧值；null=清除"
    )
    at_mobiles: Optional[List[str]] = Field(None, description="事后通报 @人 手机号列表")
    pre_notify_enabled: Optional[bool] = Field(None, description="事前知会开关（默认 true）")


class NotifyResendRequest(BaseModel):
    log_id: int = Field(..., description="通知留痕日志 id（按留痕内容重发）")


@router.get("/notify-settings")
async def get_notify_settings(request: Request):
    """通知设置（webhook_url 掩码返回；无配置返回默认值结构）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        data = notify_service.get_settings_masked(tenant_id)
        return {"success": True, "data": data}
    except Exception as e:
        logger.opt(exception=True).error(f"通知设置查询失败: {e}")
        return _error_response("通知设置查询失败", str(e))


@router.put("/notify-settings")
async def update_notify_settings(req: NotifySettingsRequest, request: Request):
    """更新通知设置（掩码/空串保留旧 webhook；其余字段直更；返回掩码版）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            data = notify_service.upsert_settings(
                tenant_id,
                enabled=req.enabled,
                webhook_url=req.webhook_url,
                at_mobiles=req.at_mobiles,
                pre_notify_enabled=req.pre_notify_enabled,
            )
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        return {"success": True, "data": data}
    except Exception as e:
        logger.opt(exception=True).error(f"通知设置更新失败: {e}")
        return _error_response("通知设置更新失败", str(e))


@router.post("/notify-logs/resend")
async def resend_notify_log(req: NotifyResendRequest, request: Request):
    """按留痕补推通知：取日志 kind/content 重发并更新日志状态（用于发送失败后的补推）"""
    try:
        tenant_id = _require_tenant()
        if not tenant_id:
            return _error_response("租户 ID 缺失", "tenant_id is None", 400)
        try:
            result = await notify_service.resend_log(tenant_id, req.log_id)
        except ValueError as e:
            return _error_response(str(e), str(e), 400)
        if result is None:
            return _error_response("通知记录不存在", f"log_id={req.log_id} not found", 404)
        return {"success": True, "data": result}
    except Exception as e:
        logger.opt(exception=True).error(f"通知补推失败: {e}")
        return _error_response("通知补推失败", str(e))
