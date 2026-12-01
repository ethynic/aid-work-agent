"""数字员工 Excel 模板配置、试填、发布和授权下载 API。"""

import asyncio
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from loguru import logger
from pydantic import BaseModel, Field, FiniteFloat

from src.api.message_share import content_disposition_header
from src.core.download_ticket import TICKET_TTL_SECONDS, issue_download_ticket
from src.db import excel_template_db as db
from src.saas.api.tenant_auth import require_admin
from src.saas.permissions.checker import get_allowed_agent_ids_for_user
from src.services.excel import employee_templates as service
from src.services.excel.template_mapping import TemplateError
from src.tools.context import ToolExecutionContext

router = APIRouter(prefix="/api/saas/tenant", tags=["employee-excel-templates"])
_EMPLOYEE = "/subagent-excel-templates/{agent_id}"
_ARTIFACT = "/excel-template-artifacts/{artifact_id}"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class Actor:
    tenant_id: str
    user_id: str
    agent_id: str

    def context(self):
        return ToolExecutionContext(tenant_id=self.tenant_id, user_id=self.user_id, subagent_id=self.agent_id,
                                    channel="web", tool_call_id=f"excel_admin_{uuid4().hex}")


def _authorization(user, agent_id, management):
    tenant_id = user.get("tenant_id")
    user_id = user.get("user_id")
    if not tenant_id or not user_id:
        raise HTTPException(403, detail={"error": "缺少有效租户身份", "debug": "tenant_identity_required"})
    if management and user.get("role") not in ("tenant_admin", "platform_admin"):
        raise HTTPException(403, detail={"error": "只有管理员可以管理模板", "debug": "template_admin_required"})
    if agent_id not in get_allowed_agent_ids_for_user(user, target_tenant_id=tenant_id):
        raise HTTPException(403, detail={"error": "无权访问该数字员工", "debug": "agent_not_allowed"})
    return Actor(tenant_id, user_id, agent_id)


def _manager(agent_id: str, user=Depends(require_admin)):
    return _authorization(user, agent_id, True)


def _operator(agent_id: str, user=Depends(require_admin)):
    return _authorization(user, agent_id, False)


class FormulaTarget(BaseModel):
    sheet: str = Field(min_length=1, max_length=31)
    cell: str = Field(min_length=1, max_length=20)


class FormulaReview(BaseModel):
    mode: Literal["preserve", "verify_results"]
    targets: list[FormulaTarget] = Field(default_factory=list, max_length=30)


class DraftBody(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    file_id: str = Field(min_length=1, max_length=110)
    revision: int = Field(0, ge=0)
    field_contract: dict[str, Any] = Field(default_factory=dict)
    mapping: dict[str, Any] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)
    formula_review: FormulaReview | None = None


class RevisionBody(BaseModel):
    revision: int = Field(ge=0)


class SuggestBody(RevisionBody):
    hint: str = Field("", max_length=1000)


class FormulaCheck(FormulaTarget):
    expected: FiniteFloat


class TrialBody(RevisionBody):
    data: dict[str, Any]
    formula_checks: list[FormulaCheck] = Field(default_factory=list, max_length=30)


class ConfirmBody(RevisionBody):
    measured: list[FiniteFloat] = Field(default_factory=list, max_length=30)
    desktop_confirmed: bool = False


class RollbackBody(RevisionBody):
    current_version: int = Field(ge=1)
    previous_version: int = Field(ge=1)


class GenerateBody(BaseModel):
    data: dict[str, Any]
    output_name: str | None = Field(None, max_length=120)


def _failure(exc):
    if isinstance(exc, db.ExcelBindingError):
        result = exc.as_result()
        status = exc.status
    elif isinstance(exc, TemplateError):
        result = exc.as_result()
        status = 400
    else:
        logger.opt(exception=True).error("数字员工 Excel 请求失败")
        result = {"success": False, "error_code": "template_operation_failed", "error": "模板操作失败，请稍后重试"}
        status = 500
    return HTTPException(status, detail={**result, "debug": result["error_code"]})


async def _reply(operation):
    try:
        return {"success": True, "data": await operation}
    except Exception as exc:
        raise _failure(exc) from exc


@router.get(_EMPLOYEE)
async def list_bindings(actor: Actor = Depends(_manager)):
    return await _reply(asyncio.to_thread(db.list_bindings, actor.tenant_id, actor.agent_id))


@router.post(_EMPLOYEE)
async def create_draft(body: DraftBody, actor: Actor = Depends(_manager)):
    return await _reply(service.save_draft(actor.tenant_id, actor.agent_id, None, body.model_dump(), actor.context()))


@router.put(_EMPLOYEE + "/{key}")
async def update_draft(key: str, body: DraftBody, actor: Actor = Depends(_manager)):
    return await _reply(service.save_draft(actor.tenant_id, actor.agent_id, key, body.model_dump(), actor.context()))


@router.get(_EMPLOYEE + "/source/{file_id}")
def source(file_id: str, actor: Actor = Depends(_manager)):
    try:
        path, meta = service.source_for_admin(actor.tenant_id, actor.agent_id, file_id)
        return FileResponse(path, media_type=_XLSX, filename=meta.get("original_name") or path.name,
                            headers={"Cache-Control": "private, no-store"})
    except Exception as exc:
        raise _failure(exc) from exc


@router.post(_EMPLOYEE + "/{key}/suggest")
async def suggest(key: str, body: SuggestBody, actor: Actor = Depends(_manager)):
    from src.services.excel import template_assistance

    return await _reply(template_assistance.suggest(actor.tenant_id, actor.agent_id, actor.user_id, key,
                                                   body.revision, body.hint))


@router.post(_EMPLOYEE + "/{key}/trial-data")
async def trial_data(key: str, body: RevisionBody, actor: Actor = Depends(_manager)):
    from src.services.excel import template_assistance

    return await _reply(template_assistance.trial_data(actor.tenant_id, actor.agent_id, actor.user_id, key, body.revision))


@router.get(_EMPLOYEE + "/{key}/scenarios")
def scenarios(key: str, revision: int, actor: Actor = Depends(_manager)):
    try:
        row = db.get_binding(actor.tenant_id, actor.agent_id, key)
        db.check_revision(row, revision)
        return {"success": True, "data": service._scenario_counts(row["draft"])}
    except Exception as exc:
        raise _failure(exc) from exc


@router.get(_EMPLOYEE + "/{key}/trials")
def trials(key: str, revision: int, actor: Actor = Depends(_manager)):
    try:
        rows = db.list_trials(actor.tenant_id, actor.agent_id, key, revision, actor.user_id)
        return {"success": True, "data": [service.public_artifact(row) for row in rows]}
    except Exception as exc:
        raise _failure(exc) from exc


@router.post(_EMPLOYEE + "/{key}/trials")
async def trial(key: str, body: TrialBody, actor: Actor = Depends(_manager)):
    return await _reply(service.trial(actor.tenant_id, actor.agent_id, actor.user_id, key, body.revision, body.data,
                                      checks=[check.model_dump() for check in body.formula_checks],
                                      context=actor.context()))


@router.post(_EMPLOYEE + "/{key}/trials/{artifact_id}/confirm")
def confirm_trial(key: str, artifact_id: str, body: ConfirmBody, actor: Actor = Depends(_manager)):
    try:
        service.open_artifact(actor.tenant_id, actor.user_id, artifact_id)
        row = db.confirm_trial(actor.tenant_id, actor.agent_id, actor.user_id, key, body.revision, artifact_id,
                               body.measured, body.desktop_confirmed)
        return {"success": True, "data": service.public_artifact(row)}
    except Exception as exc:
        raise _failure(exc) from exc


@router.post(_EMPLOYEE + "/{key}/publish")
async def publish(key: str, body: RevisionBody, actor: Actor = Depends(_manager)):
    return await _reply(asyncio.to_thread(service.publish, actor.tenant_id, actor.agent_id, actor.user_id, key, body.revision))


@router.post(_EMPLOYEE + "/{key}/rollback")
async def rollback(key: str, body: RollbackBody, actor: Actor = Depends(_manager)):
    return await _reply(asyncio.to_thread(service.rollback, actor.tenant_id, actor.agent_id, key, body.revision,
                                          body.current_version, body.previous_version))


@router.post(_EMPLOYEE + "/{key}/generate")
async def generate(key: str, body: GenerateBody, actor: Actor = Depends(_operator)):
    return await _reply(service.generate(actor.tenant_id, actor.agent_id, actor.user_id, key, body.data,
                                         output_name=body.output_name, context=actor.context()))


def _download_identity(request: Request):
    # The middleware verifies the ticket against this exact download path.
    return getattr(request.state, "ticket_payload", None) or require_admin(request)


def _authorized_artifact(artifact_id, user):
    try:
        if not user.get("tenant_id") or not user.get("user_id"):
            raise db.ExcelBindingError("artifact_not_found", "文件不存在或已过期", 404)
        return service.open_artifact(user["tenant_id"], user["user_id"], artifact_id)
    except Exception as exc:
        raise _failure(exc) from exc


def _file_response(path, filename, attachment):
    return FileResponse(path, media_type=_XLSX, headers={
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": content_disposition_header(filename, attachment),
    })


@router.get(_ARTIFACT + "/preview")
def preview(artifact_id: str, user=Depends(require_admin)):
    path, artifact = _authorized_artifact(artifact_id, user)
    return _file_response(path, artifact["name"], False)


@router.post(_ARTIFACT + "/download_ticket")
def download_ticket(artifact_id: str, request: Request, user=Depends(require_admin)):
    _authorized_artifact(artifact_id, user)
    ticket = issue_download_ticket(request.url.path.removesuffix("_ticket"), user["tenant_id"],
                                   user["user_id"], user.get("role"))
    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS}


@router.get(_ARTIFACT + "/download")
def download(artifact_id: str, user=Depends(_download_identity)):
    path, artifact = _authorized_artifact(artifact_id, user)
    return _file_response(path, artifact["name"], True)
