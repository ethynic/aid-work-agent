"""Owner-scoped HTTP adapter for the shared PPT service."""

import json
import re
import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from src.api.auth import get_current_user
from src.api.message_share import content_disposition_header
from src.core import storage
from src.saas.context import get_current_tenant_id, get_current_user_id
from src.services.files.asset_store import PPT_ARTIFACT_SOURCE, get_owned_file_asset, insert_owned_file_assets
from src.services.ppt.image_assets import ALLOWED_IMAGE_EXTENSIONS
from src.services.ppt.input_normalizer import PptInputNormalizer
from src.services.ppt.models import PptContext, PptPlanningUnavailable, PptRequest, PptResult
from src.services.ppt.service import PptService
from src.services.ppt.vi_models import (
    VI_REQUEST_MODELS, AnalyzeTemplateRequest, EditPptRequest, FillTemplateRequest, GenerateViRequest,
)


router = APIRouter(prefix="/api/ppt", tags=["PPT"])
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_GENERATE_SUFFIXES = {".pptx", ".html", ".htm", ".txt", ".md"}
_MIME_TYPES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".png": "image/png",
}


def _subject(request: Request, user=Depends(get_current_user)) -> tuple[str, str]:
    if not user or not getattr(request.state, "user_role", None):
        raise HTTPException(401, "未登录")
    tenant_id = get_current_tenant_id()
    if not tenant_id or get_current_user_id() != user["user_id"]:
        raise HTTPException(403, "缺少租户上下文")
    return tenant_id, user["user_id"]


def _error(status, code, message):
    return HTTPException(status, detail={"code": code, "message": message})


def _missing():
    return _error(404, "file_not_found", "文件不存在或已过期")


def _storage_directory(tenant_id: str, scene: str) -> Path:
    root = (storage.configured_storage_root() / "tenants" / storage.normalize_tenant_id(tenant_id)
            / scene / "ppt_api")
    if root.resolve() != root:
        raise OSError("PPT storage is outside its assigned directory")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _owned_file(subject, file_id, *, artifact=False):
    if not isinstance(file_id, str) or not _FILE_ID.fullmatch(file_id):
        if artifact:
            raise _missing()
        raise _error(422, "invalid_input", "文件引用必须是文件 ID")
    record = get_owned_file_asset(file_id, *subject)
    if not record or not record["path"] or (artifact and record["source"] != PPT_ARTIFACT_SOURCE):
        raise _missing()
    path = Path(record["path"]).absolute()
    scoped = storage.resolve_scoped_uploaded_file(path.name, subject[0], metadata=record)
    if not scoped or scoped["path"] != str(path.resolve()) or not path.is_file():
        raise _missing()
    return Path(scoped["path"]), record


class _InputFiles:
    def __init__(self, subject: tuple[str, str], root: Path):
        self.subject = subject
        self.root = root
        self.materialized: dict[str, Path] = {}

    def copy(self, file_id, suffixes: set[str]) -> str:
        path = self.materialized.get(file_id) if isinstance(file_id, str) else None
        if path is None:
            source, record = _owned_file(self.subject, file_id)
            suffix = source.suffix.lower()
            if suffix not in suffixes:
                raise _error(422, "invalid_input", "文件类型不支持该 PPT 操作")
            name = PptInputNormalizer.output_title(record.get("name")) or file_id
            if Path(name).suffix.lower() == suffix:
                name = Path(name).stem
            directory = self.root / file_id
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{name}{suffix}"
            shutil.copyfile(source, path)
            self.materialized[file_id] = path
        if path.suffix.lower() not in suffixes:
            raise _error(422, "invalid_input", "文件类型不支持该 PPT 操作")
        return str(path)

    def page(self, page: dict) -> dict:
        page = dict(page)
        if page.get("image") is not None:
            page["image"] = self.copy(page["image"], ALLOWED_IMAGE_EXTENSIONS)
        if isinstance(page.get("images"), list):
            page["images"] = [
                {**entry, "src": self.copy(entry.get("src"), ALLOWED_IMAGE_EXTENSIONS)}
                if isinstance(entry, dict) else self.copy(entry, ALLOWED_IMAGE_EXTENSIONS)
                for entry in page["images"]
            ]
        return page


def _parse_request(body):
    operation = body.get("operation", "generate")
    if not isinstance(operation, str) or (operation != "generate" and operation not in VI_REQUEST_MODELS):
        raise _error(422, "invalid_input", "不支持的 PPT 操作")
    if operation == "generate":
        if isinstance(body.get("content"), dict):
            if body.get("content_type") not in (None, "auto", "slide_deck_spec", "json", "spec"):
                raise _error(422, "invalid_input", "JSON 页稿必须使用 SlideDeckSpec 内容类型")
            body = {**body, "content": json.dumps(body["content"], ensure_ascii=False)}
        model = PptRequest
    else:
        model = VI_REQUEST_MODELS[operation]
    try:
        return model.model_validate(body)
    except ValidationError:
        raise _error(422, "invalid_input", "PPT 操作参数无效") from None


def _resolve_request(request, files: _InputFiles):
    if isinstance(request, PptRequest):
        request = request.model_copy(update={
            "file_paths": [files.copy(file_id, _GENERATE_SUFFIXES) for file_id in request.file_paths or []],
            "images": [image.model_copy(update={
                "path": files.copy(image.path, ALLOWED_IMAGE_EXTENSIONS),
            }) for image in request.images or []],
        })
        normalizer = PptInputNormalizer()
        normalized = normalizer.normalize(**request.model_dump(exclude={"images"}))
        if normalized.content_type == "html" and any(
            Path(path).suffix.lower() not in {".html", ".htm"} for path in request.file_paths or []
        ):
            raise _error(422, "invalid_input", "HTML 转换只接收 HTML 附件")
        if normalized.content_type == "slide_deck_spec":
            if request.file_paths or request.images:
                raise _error(422, "invalid_input", "SlideDeckSpec 的素材须在节点中引用")
            from src.services.ppt.spec import ImageNode, SlideDeckSpec

            try:
                spec = SlideDeckSpec.model_validate_json(normalized.content or "")
            except ValidationError:
                raise _error(422, "invalid_input", "SlideDeckSpec 格式或内容无效") from None
            for slide in spec.slides:
                for node in slide.nodes:
                    if isinstance(node, ImageNode):
                        node.path = files.copy(node.path, ALLOWED_IMAGE_EXTENSIONS)
            request = request.model_copy(update={"content": spec.model_dump_json(), "content_type": "slide_deck_spec"})
        return request
    if isinstance(request, (AnalyzeTemplateRequest, FillTemplateRequest)):
        return request.model_copy(update={"template": files.copy(request.template, {".pptx"})})
    if isinstance(request, GenerateViRequest):
        return request.model_copy(update={
            "template": files.copy(request.template, {".pptx"}) if request.template else None,
            "slides": [files.page(page) for page in request.slides],
        })
    if isinstance(request, EditPptRequest):
        source = files.copy(request.source, {".pptx"})
        ops = [{**op, "page": files.page(op["page"])}
               if op.get("op") in {"add_slide", "replace_slide"} and isinstance(op.get("page"), dict)
               else op for op in request.ops]
        return request.model_copy(update={"source": source, "ops": ops})
    return request


def _publish(subject, output: Path, result: PptResult):
    if not result.artifacts:
        return []
    # Legacy storage recovery scans only the scene and its direct subdirectories.
    # Keep protected file bytes one level deeper, with no public metadata index.
    directory = Path(mkdtemp(dir=_storage_directory(subject[0], "export"), prefix="request-"))
    try:
        metadata = []
        public = []
        for artifact in result.artifacts:
            source = Path(artifact.path).resolve(strict=True)
            if not source.is_relative_to(output.resolve()) or not source.is_file():
                raise OSError("PPT output is outside the request directory")
            suffix = source.suffix.lower()
            file_id = f"ppt_{uuid4().hex}"
            target = directory / f"{file_id}{suffix}"
            shutil.copyfile(source, target)
            mime_type = _MIME_TYPES[suffix]
            info = {"file_id": file_id, "name": source.name, "mime_type": mime_type,
                    "size": target.stat().st_size}
            metadata.append({**info, "path": str(target),
                             "type": "image" if artifact.role == "preview" else "file"})
            public.append({**info, "role": artifact.role,
                           "download_url": f"/api/ppt/artifacts/{file_id}/download"})
        insert_owned_file_assets(metadata, tenant_id=subject[0], user_id=subject[1],
                                 source=PPT_ARTIFACT_SOURCE)
        return public
    except Exception:
        shutil.rmtree(directory)
        raise


def _public_metadata(value, work_dir: Path):
    if isinstance(value, dict):
        return {key: _public_metadata(item, work_dir) for key, item in value.items()
                if key not in {"path", "file_path", "alternate_file_path"}}
    if isinstance(value, list):
        return [_public_metadata(item, work_dir) for item in value]
    if isinstance(value, str):
        return value.replace(str(work_dir), "[请求文件]")
    return value


def _response(operation, result: PptResult, work_dir: Path):
    data = {"success": result.success, "operation": operation, "mode": result.mode,
            "partial": result.partial}
    for field in ("slide_count", "renderer", "export_mode", "image_slide_count", "details",
                  "screenshots", "qa_summary", "alternate_qa_summary", "warnings"):
        if (value := getattr(result, field)) is not None:
            data[field] = _public_metadata(value, work_dir)
    if not result.success:
        status, message = {
            "invalid_input": (422, "PPT 操作参数或文件内容无效"),
            "invalid_template": (422, "PPTX 模板无效或无可用版式"),
            "invalid_text_attachment": (422, "文本附件为空或无法无损解码"),
            "unavailable": (503, "PPT 所需能力暂不可用，请稍后重试"),
            "qa_failed": (422, "PPT 质量检查未通过，已阻止交付"),
        }.get(result.error_code, (500, "PPT 处理失败，请稍后重试"))
        data.update(code=result.error_code or "processing_failed", error=message, artifacts=[])
        return JSONResponse(data, status_code=status)
    return data


@router.post("/process")
async def process_ppt(
    body: dict, subject: tuple[str, str] = Depends(_subject),
):
    request = _parse_request(body)
    operation = body.get("operation", "generate")
    try:
        work_root = await run_in_threadpool(_storage_directory, subject[0], "temp")
        with TemporaryDirectory(dir=work_root, prefix="request-") as request_dir:
            work_dir = Path(request_dir)
            files = _InputFiles(subject, work_dir / "input")
            request = await run_in_threadpool(_resolve_request, request, files)
            output = work_dir / "output"
            context = PptContext(output_dir=output, image_root=files.root, asset_roots=(files.root,),
                                 strict_text_attachments=True)
            service = PptService()
            result = await _run_ppt(service, request, context, subject)
            if isinstance(result, JSONResponse):
                return result
            response = _response(operation, result, work_dir)
            if result.success:
                try:
                    response["artifacts"] = await run_in_threadpool(_publish, subject, output, result)
                except Exception as error:
                    logger.error(f"[PPT API] 产物登记失败: {type(error).__name__}")
                    raise _error(503, "delivery_unavailable", "PPT 产物暂无法交付，请稍后重试") from None
            return response
    except HTTPException:
        raise
    except Exception as error:
        logger.error(f"[PPT API] 请求处理失败: {type(error).__name__}")
        raise _error(503, "processing_unavailable", "PPT 服务暂不可用，请稍后重试") from None


async def _run_ppt(service, request, context, subject):
    if not isinstance(request, PptRequest) or not service.needs_planner(request):
        return await service.process(request, context)

    from src.llm.call_observer import install_call_observer, reset_call_observer
    from src.llm.gateway import llm_gateway
    from src.saas.services.credit_gate import check_tenant_credit_blocked
    from src.services.ppt.api_usage import PptApiUsage
    from src.services.ppt.planner import PPTPlanner

    meter = PptApiUsage(f"ppt_api_{uuid4().hex}", *subject)
    denial = None

    async def check_credit():
        nonlocal denial
        denial = await run_in_threadpool(check_tenant_credit_blocked, subject[0])
        if denial is not None:
            raise PptPlanningUnavailable()

    token = install_call_observer(meter)
    try:
        def planner():
            return PPTPlanner(lambda: llm_gateway, meter.require_receipt, before_planning=check_credit)

        result = await service.process(request, replace(context, planner=planner))
        return denial if denial is not None else result
    finally:
        reset_call_observer(token)


def _download_subject(request: Request, user=Depends(get_current_user)) -> tuple[str, str]:
    if ticket := getattr(request.state, "ticket_payload", None):
        if ticket["tenant_id"] and ticket["user_id"]:
            return ticket["tenant_id"], ticket["user_id"]
    return _subject(request, user)


def _read_artifact(file_id: str, subject: tuple[str, str]):
    try:
        return _owned_file(subject, file_id, artifact=True)
    except HTTPException:
        raise
    except Exception as error:
        logger.error(f"[PPT API] 产物读取失败: {type(error).__name__}")
        raise _error(503, "delivery_unavailable", "PPT 产物暂无法下载，请稍后重试") from None


@router.post("/artifacts/{file_id}/download_ticket")
def create_artifact_download_ticket(file_id: str, request: Request, subject: tuple[str, str] = Depends(_subject)):
    from src.core.download_ticket import TICKET_TTL_SECONDS, issue_download_ticket

    _read_artifact(file_id, subject)
    path = f"/api/ppt/artifacts/{file_id}/download"
    ticket = issue_download_ticket(path, *subject, request.state.user_role)
    return {"success": True, "ticket": ticket, "expires_in": TICKET_TTL_SECONDS}


@router.get("/artifacts/{file_id}/download")
def download_artifact(file_id: str, subject: tuple[str, str] = Depends(_download_subject)):
    path, asset = _read_artifact(file_id, subject)
    return FileResponse(
        path, media_type=asset["mime_type"],
        headers={"Content-Disposition": content_disposition_header(asset["name"], True),
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
