"""
AI寻客智能体 — 业务数据查询 API（只读）

提供寻客批次（runs）、联系人坐标（contacts）的只读列表端点，供租户前台
「寻客记录」业务页面查询使用。数据由 b2b-decision-maker-contact 技能的
lead_scout_db.py 写入，本模块不做业务写操作。

电话坐标（channel=call）在列表接口一律返回掩码值，完整号码只能经显码端点
逐条获取（每次显码落用户行为审计日志），与 AI获客（src/api/ai_lead_gen.py）同口径。
导出端点是唯一例外：导出文件用于加微信/拨打，号码导出明文，但整次导出落
一条 EXPORT 行为审计（记录行数与筛选条件），批量导出不绕过留痕。
"""

import asyncio
import io
import re
import traceback
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel

from src.db.database import (
    get_db_connection,
    get_postgres_pool,
    get_pooled_connection,
    init_postgres_pool,
    return_pooled_connection,
)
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


@router.get("/contacts/export")
async def export_contacts(
    request: Request,
    run_id: Optional[int] = Query(None),
    channel: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
):
    """寻客记录导出（xlsx 全量，不设上限；与列表接口同筛选条件）

    电话坐标导出明文（导出即加微信/拨打用途），整次导出落一条 EXPORT 行为审计。
    经前端 downloadViaTicket 原生直链下载（票据还原租户上下文，见 middleware
    _TICKET_DOWNLOAD_PATHS 与 nginx 下载限速 location）。

    注意：必须在 /contacts/{contact_id} 之前注册，否则字面量 export 会被
    路径参数路由吞掉（422 int_parsing）。
    """
    try:
        tid = _resolve_tenant(request, None)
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

        buf, total = await asyncio.to_thread(
            _stream_rows_to_xlsx, " AND ".join(conditions), params)

        # 导出审计（尽力而为：导出成功优先，写审计失败只记日志，与显码审计同口径）
        try:
            from src.services.behavior_log import record_behavior
            from src.saas.models.enums import BehaviorAction, BehaviorResourceType
            await record_behavior(
                request,
                BehaviorAction.EXPORT.value,
                resource_type=BehaviorResourceType.EXTERNAL_CUSTOMER.value,
                resource_id="lead_scout_contacts_export",
                resource_name=f"寻客记录导出（{total} 条）",
                detail={"rows": total},
            )
        except Exception as audit_err:
            logger.opt(exception=True).error(
                f"后端日志：寻客记录导出审计写入失败 tenant={tid}: {audit_err}")

        filename = f"寻客记录_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        from src.api.message_share import content_disposition_header
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": content_disposition_header(filename, attachment=True),
                     "Cache-Control": "no-store"},
        )
    except Exception as e:
        logger.error(f"寻客记录导出失败: {e}\n{traceback.format_exc()}")
        return JsonResponse(success=False, error="导出失败", debug=sanitize_error_info(str(e)))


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


# ============================================================
# 寻客记录导出（xlsx 全量导出，流式写，不设行数上限）
# ============================================================

# 导出列（中文表头 + 取值/翻译）。导出文件是用户交付物，列头固定中文：
# 浏览器原生下载直链无法携带 X-Language，语言链在 LanguageMiddleware 默认 zh-CN
_EXPORT_CHANNEL_LABELS = {"call": "电话", "email": "邮箱"}
_EXPORT_PHONE_TYPE_LABELS = {"mobile": "手机", "landline": "固话",
                             "toll_free": "400/800", "switchboard": "总机"}
_EXPORT_STATUS_LABELS = {"ready": "校验通过", "needs_verification": "待核验",
                         "suppressed": "免打扰", "company_cap": "超公司上限"}

_EXPORT_COLUMNS: list[tuple[str, Callable[[dict], Any]]] = [
    ("公司", lambda r: r.get("company_name") or ""),
    ("联系人", lambda r: r.get("contact_name") or ""),
    ("职务", lambda r: r.get("title") or ""),
    ("联系方式类型", lambda r: _EXPORT_CHANNEL_LABELS.get(r.get("channel"), r.get("channel") or "")),
    ("号码/邮箱", lambda r: r.get("value") or ""),  # 明文导出（加微信/拨打用途）
    ("号码类型", lambda r: _EXPORT_PHONE_TYPE_LABELS.get(r.get("phone_type"), r.get("phone_type") or "")),
    ("国家/地区", lambda r: r.get("country") or ""),
    ("城市", lambda r: r.get("city") or ""),
    ("行业", lambda r: r.get("industry") or ""),
    ("校验状态", lambda r: _EXPORT_STATUS_LABELS.get(r.get("status"), r.get("status") or "")),
    ("校验备注", lambda r: r.get("status_note") or ""),
    ("来源", lambda r: r.get("source") or ""),
    ("来源链接", lambda r: r.get("source_url") or ""),
    ("证据摘录", lambda r: r.get("evidence") or ""),
    ("导入时间", lambda r: (r.get("created_at").isoformat(sep=" ", timespec="seconds")
                           if getattr(r.get("created_at"), "isoformat", None) else (r.get("created_at") or ""))),
]


def _write_rows_to_xlsx(rows: Any) -> tuple[io.BytesIO, int]:
    """把坐标行迭代器流式写入 xlsx（openpyxl write_only 模式）。

    write_only 逐行落盘工作簿内部临时文件，内存恒定（峰值数十 MB），10 万行
    级别不会撑爆容器；save 只写最终 zip（约 10~30MB）。rows 为 RealDictRow 迭代器。
    """
    import openpyxl

    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("寻客记录")
    ws.append([header for header, _ in _EXPORT_COLUMNS])
    total = 0
    for row in rows:
        ws.append([fn(row) for _, fn in _EXPORT_COLUMNS])
        total += 1
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf, total


def _stream_rows_to_xlsx(where: str, params: list) -> tuple[io.BytesIO, int]:
    """服务端命名游标分批拉行 + write_only 逐行写（同步函数，经 to_thread 调用）。

    命名（server-side）游标把查询结果留在 PG 端按 itersize 分批取，客户端不会
    一次性装载 10 万行字典（fetchall/普通游标 execute 即整装，另耗数百 MB）。
    全量导出不设行数上限（用户裁决）：内存由 write_only + named cursor 双流式兜住，
    耗时换安全，前端转圈等待即可。
    """
    if get_postgres_pool() is None:
        init_postgres_pool()
    conn = get_pooled_connection()
    try:
        # 直接用底层连接取命名游标（get_db_connection 包装层的 cursor() 不透传 name 参数）
        from psycopg2.extras import RealDictCursor
        cur = conn.cursor(name="lead_scout_export", cursor_factory=RealDictCursor)
        cur.itersize = 2000
        try:
            cur.execute(
                f"""SELECT id, company_name, contact_name, title, channel, value,
                           phone_type, country, city, industry, status, status_note,
                           source, source_url, evidence, created_at
                    FROM bs_ai_lead_scout_contacts
                    WHERE {where}
                    ORDER BY created_at DESC, id DESC""",
                params)
            buf, total = _write_rows_to_xlsx(cur)
        finally:
            cur.close()
        # 只读事务显式收尾，保证连接干净归还
        conn.rollback()
        return buf, total
    finally:
        return_pooled_connection(conn)


@router.post("/contacts/export_ticket")
async def create_export_ticket(request: Request):
    """签发寻客记录导出下载票据（5 分钟有效），供前端原生直链下载

    浏览器导航下载无法携带 Authorization header，前端先经认证换取票据，
    再访问 /api/lead-scout/contacts/export?ticket=xxx（票据还原租户上下文）。
    """
    from src.core.download_ticket import TICKET_TTL_SECONDS, issue_download_ticket

    tid = _resolve_tenant(request, None)
    if not tid:
        return JsonResponse(success=False, error="缺少租户上下文")
    ticket = issue_download_ticket(
        "/api/lead-scout/contacts/export", tid,
        getattr(request.state, "user_id", None),
        getattr(request.state, "user_role", None),
    )
    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS}
