"""
AI寻客智能体 — 业务数据查询 API（只读）

提供寻客批次（runs）、联系人坐标（contacts）的只读列表端点，供租户前台
「寻客记录」业务页面查询使用。数据由 b2b-decision-maker-contact 技能的
lead_scout_db.py 写入，本模块不做业务写操作。

电话坐标（channel=call）在列表接口一律返回掩码值，完整号码只能经显码端点
逐条获取（每次显码落用户行为审计日志），与 AI获客（src/api/ai_lead_gen.py）同口径。
"""

import re
import traceback
from typing import Any, Optional

from fastapi import APIRouter, Query, Request
from loguru import logger
from pydantic import BaseModel

from src.db.database import get_db_connection
from src.utils.masking import mask_phone


def sanitize_error_info(error_msg: str) -> str:
    if not error_msg:
        return error_msg
    patterns = [
        r'password["\s:=]+\S+',
        r'api[_-]?key["\s:=]+\S+',
        r'token["\s:=]+\S+',
        r'secret["\s:=]+\S+',
    ]
    for p in patterns:
        error_msg = re.sub(p, lambda m: m.group(0).split('=')[0] + '=***', error_msg, flags=re.IGNORECASE)
    return error_msg


def _get_tenant(request: Request) -> Optional[str]:
    """从 request.state 获取 tenant_id（由 TenantContextMiddleware 设置）"""
    return getattr(request.state, 'tenant_id', None) if hasattr(request, 'state') else None


def _resolve_tenant(request: Request, tenant_id: Optional[str]) -> Optional[str]:
    """解析租户：无租户上下文返回 None，由调用方拒绝（防止漏 X-Tenant-Id 时查全库）"""
    return tenant_id or _get_tenant(request)


def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    if isinstance(row, dict):
        result = {}
        for k, v in row.items():
            if hasattr(v, 'isoformat'):
                result[k] = v.isoformat()
            else:
                result[k] = v
        return result
    return dict(row)


router = APIRouter(prefix="/api/lead-scout", tags=["AI寻客"])


class JsonResponse(BaseModel):
    success: bool
    data: Optional[Any] = None
    error: Optional[str] = None
    debug: Optional[str] = None


@router.get("/runs", response_model=JsonResponse)
async def list_runs(
    request: Request,
    keyword: Optional[str] = Query(None),
    tenant_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """寻客批次列表（最新在前）"""
    try:
        tid = _resolve_tenant(request, tenant_id)
        if not tid:
            return JsonResponse(success=False, error="缺少租户上下文")
        conditions = ["tenant_id = %s"]
        params: list = [tid]
        if keyword:
            conditions.append("(label ILIKE %s OR campaign ILIKE %s OR business ILIKE %s)")
            kw = f"%{keyword}%"
            params.extend([kw, kw, kw])
        where = " AND ".join(conditions)
        offset = (page - 1) * page_size
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT count(*) FROM bs_ai_lead_scout_runs WHERE {where}", params)
            # 平台默认游标为字典行（RealDictCursor），计数必须按键名取（[0] 会 KeyError）
            total = cursor.fetchone()["count"]
            cursor.execute(f"""
                SELECT id, campaign, label, market, business, companies_total,
                       contacts_new, contacts_skipped, validation_status, pack_dir, created_at
                FROM bs_ai_lead_scout_runs
                WHERE {where}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
            """, params + [page_size, offset])
            rows = cursor.fetchall()
        items = [_row_to_dict(row) for row in rows]
        return JsonResponse(success=True, data={"items": items, "total": total,
                                                "page": page, "page_size": page_size})
    except Exception as e:
        logger.error(f"查询寻客批次列表失败: {e}\n{traceback.format_exc()}")
        return JsonResponse(success=False, error="查询失败", debug=sanitize_error_info(str(e)))


@router.get("/contacts", response_model=JsonResponse)
async def list_contacts(
    request: Request,
    run_id: Optional[int] = Query(None),
    channel: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    tenant_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """联系人坐标列表（最新在前；电话坐标返回掩码，完整号码走显码端点）"""
    try:
        tid = _resolve_tenant(request, tenant_id)
        if not tid:
            return JsonResponse(success=False, error="缺少租户上下文")
        if channel and channel not in ("email", "call"):
            return JsonResponse(success=False, error=f"非法的 channel 参数: {channel}",
                                debug="allowed=['email', 'call']")
        conditions = ["tenant_id = %s"]
        params: list = [tid]
        if run_id is not None:
            conditions.append("run_id = %s")
            params.append(run_id)
        if channel:
            conditions.append("channel = %s")
            params.append(channel)
        if status:
            conditions.append("status = %s")
            params.append(status)
        if keyword:
            conditions.append("(company_name ILIKE %s OR contact_name ILIKE %s OR value ILIKE %s)")
            kw = f"%{keyword}%"
            params.extend([kw, kw, kw])
        where = " AND ".join(conditions)
        offset = (page - 1) * page_size
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT count(*) FROM bs_ai_lead_scout_contacts WHERE {where}", params)
            # 平台默认游标为字典行（RealDictCursor），计数必须按键名取（[0] 会 KeyError）
            total = cursor.fetchone()["count"]
            cursor.execute(f"""
                SELECT id, run_id, company_name, country, city, industry,
                       contact_name, title, role_level, channel, value, phone_type,
                       source, source_url, confidence, status, status_note,
                       created_at
                FROM bs_ai_lead_scout_contacts
                WHERE {where}
                ORDER BY created_at DESC, id DESC
                LIMIT %s OFFSET %s
            """, params + [page_size, offset])
            rows = cursor.fetchall()
        items = []
        for row in rows:
            item = _row_to_dict(row)
            # evidence 摘录不在列表返回（可能较长），详情/预览按需取；电话坐标掩码
            if item.get("channel") == "call" and item.get("value"):
                item["value"] = mask_phone(item["value"])
            items.append(item)
        return JsonResponse(success=True, data={"items": items, "total": total,
                                                "page": page, "page_size": page_size})
    except Exception as e:
        logger.error(f"查询寻客联系人列表失败: {e}\n{traceback.format_exc()}")
        return JsonResponse(success=False, error="查询失败", debug=sanitize_error_info(str(e)))


@router.get("/contacts/{contact_id}", response_model=JsonResponse)
async def get_contact_detail(
    request: Request,
    contact_id: int,
    tenant_id: Optional[str] = Query(None),
):
    """联系人坐标详情（含证据摘录；电话坐标返回掩码）"""
    try:
        tid = _resolve_tenant(request, tenant_id)
        if not tid:
            return JsonResponse(success=False, error="缺少租户上下文")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, run_id, company_name, country, city, industry,
                       contact_name, title, role_level, channel, value, phone_type,
                       source, source_url, confidence, evidence, status, status_note,
                       notes, created_at
                FROM bs_ai_lead_scout_contacts
                WHERE id = %s AND tenant_id = %s
            """, (contact_id, tid))
            row = cursor.fetchone()
        if not row:
            return JsonResponse(success=False, error="记录不存在")
        item = _row_to_dict(row)
        if item.get("channel") == "call" and item.get("value"):
            item["value"] = mask_phone(item["value"])
        return JsonResponse(success=True, data=item)
    except Exception as e:
        logger.error(f"查询寻客联系人详情失败: {e}\n{traceback.format_exc()}")
        return JsonResponse(success=False, error="查询失败", debug=sanitize_error_info(str(e)))


@router.get("/contacts/{contact_id}/reveal_phone", response_model=JsonResponse)
async def reveal_contact_phone(
    request: Request,
    contact_id: int,
    tenant_id: Optional[str] = Query(None),
):
    """电话坐标显码（逐条，每次显码落用户行为审计日志，审计 detail 不含号码本身）"""
    try:
        tid = _resolve_tenant(request, tenant_id)
        if not tid:
            return JsonResponse(success=False, error="缺少租户上下文")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, contact_name, value
                FROM bs_ai_lead_scout_contacts
                WHERE id = %s AND tenant_id = %s AND channel = 'call'
            """, (contact_id, tid))
            row = cursor.fetchone()
        if not row:
            return JsonResponse(success=False, error="记录不存在")
        contact = _row_to_dict(row)
        phone = contact.get("value")
        if not phone:
            return JsonResponse(success=True, data={"contact_id": contact_id, "phone": None})

        try:
            from src.services.behavior_log import record_behavior
            from src.saas.models.enums import BehaviorAction, BehaviorResourceType
            await record_behavior(
                request,
                BehaviorAction.PHONE_VIEW.value,
                resource_type=BehaviorResourceType.EXTERNAL_CUSTOMER.value,
                resource_id=str(contact_id),
                resource_name=contact.get("contact_name"),
            )
        except Exception as audit_err:
            # 审计尽力而为：显码成功优先，写审计失败只记日志（与 ai_lead_gen 同口径）
            logger.opt(exception=True).error(
                f"后端日志：寻客联系人显码审计写入失败 contact_id={contact_id}: {audit_err}")

        return JsonResponse(success=True, data={"contact_id": contact_id, "phone": phone})
    except Exception as e:
        logger.error(f"寻客联系人手机号显码失败: {e}\n{traceback.format_exc()}")
        return JsonResponse(success=False, error="查询失败", debug=sanitize_error_info(str(e)))
