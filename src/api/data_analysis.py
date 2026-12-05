"""
数据分析 - 数据源导入 API

提供数据连接器管理、Excel 上传解析、Schema 管理和关联关系推断功能。
"""

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from loguru import logger
from pydantic import AliasChoices, BaseModel, Field

from src.db.database import get_db_connection
from src.core.text_sanitizer import sanitize_text, sanitize_value
from src.knowledge.embedding.embedding_client import TextEmbeddingV3Client
from src.knowledge.vector_db.vector_db import get_vector_db
from src.saas.context import get_current_tenant_id
from src.services.data_analysis.access_scope import (
    ALLOWED_AGENT_IDS_FIELD,
    DATA_TABLE_TITLE_PREFIX,
    normalize_agent_scope_ids,
    standardize_display_ids,
    valid_data_table_condition,
    validate_agent_ids_against_catalog,
)
from src.services.data_analysis.crypto import encrypt_password
from src.services.data_analysis.database_source import (
    DATABASE_CONNECTOR_ID_SQL,
    database_source_info,
    get_connector_config,
    get_imported_table_registry,
    get_tenant_imported_tables,
    read_database_source,
    resolve_database_table_name,
)
from src.services.data_analysis.db_connector import DatabaseConnector
from src.services.data_analysis.excel_validator import (
    VERDICT_ERROR,
    VERDICT_FIXABLE,
    normalize_workbook,
    validate_workbook,
)
from src.services.data_analysis.schema_extractor import SchemaExtractor
from src.services.data_analysis.schema_saver import generate_schema_text, save_schema_to_knowledge
from src.services.data_analysis.sheet_parser import SheetParser
from src.services.locale_resolver import resolve_tenant_locale

class _DataAnalysisRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def valid_request(request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                if not request.url.path.startswith("/api/data-analysis/connectors"):
                    raise
                # 默认校验响应会把失败请求的原始输入（可能含连接密码）回显。
                fields = [".".join(map(str, item["loc"])) for item in error.errors()]
                return _error_response("请求参数有误，请检查填写内容", debug=", ".join(fields), status_code=422)

        return valid_request


router = APIRouter(prefix="/api/data-analysis", tags=["数据分析"], route_class=_DataAnalysisRoute)

# 全局实例
sheet_parser = SheetParser()
schema_extractor = SchemaExtractor()
db_connector = DatabaseConnector()


# ============== 敏感信息过滤 ==============

SENSITIVE_PATTERNS = [
    r'password["\s:=]+\S+',
    r'passwd["\s:=]+\S+',
    r'api[_-]?key["\s:=]+\S+',
    r'token["\s:=]+\S+',
    r'(mysql|postgresql)://\S+:\S+@',
]


def sanitize_error_info(error_msg: str) -> str:
    """过滤错误信息中的敏感信息"""
    if not error_msg:
        return error_msg
    for pattern in SENSITIVE_PATTERNS:
        error_msg = re.sub(
            pattern,
            lambda m: "[已过滤]",
            error_msg,
            flags=re.IGNORECASE,
        )
    return error_msg


def _error_response(error: str, debug: str = "", status_code: int = 500) -> JSONResponse:
    """构建标准错误响应"""
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "error": error,
            "debug": sanitize_error_info(debug),
        },
    )


def _ensure_scope_admin(request: Request, tenant_id: Optional[str]) -> Optional[JSONResponse]:
    """可用智能体名单写入的身份校验（含旧接口名单字段保护），通过返回 None。

    认证与代管切换复用现有 require_admin：未登录 401；platform_admin 的
    X-Tenant-Id 目标租户由其校验存在并把 admin["tenant_id"] 切到目标租户。
    但 get_current_admin 对 role=user 的普通用户同样返回 dict，不能只凭调用
    require_admin 认定已是管理员，因此取得 admin 后必须显式校验角色集合
    （tenant_admin/platform_admin）与目标租户：名单写入恒需已验证的目标租户，
    禁止无租户的平台全局配置。角色判定与前端 useTenantAuth().admin.role 同口径。
    """
    from src.saas.api.tenant_auth import require_admin
    from src.saas.permissions.checker import is_tenant_admin

    admin = require_admin(request)
    if not admin:
        # 正常情况下 require_admin 内部已抛 401；此处防御统一认证语义
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    if (
        not tenant_id
        or not is_tenant_admin(admin)
        or not admin.get("tenant_id")
        or admin["tenant_id"] != tenant_id
    ):
        return _error_response(
            "仅租户管理员或代管当前租户的平台管理员可修改可用智能体名单",
            status_code=403,
        )
    return None


def _normalize_scope_ids(allowed_agent_ids: Any) -> tuple:
    """标准化名单形态（去重/类型校验），不做租户目录校验。

    Returns:
        (ids, error)：error 非 None 时为 422 错误响应。
    """
    try:
        return normalize_agent_scope_ids(allowed_agent_ids), None
    except ValueError as e:
        return [], _error_response(str(e), status_code=422)


def _validate_scope_ids_against_catalog(
    ids: List[str], tenant_id: Optional[str], existing_ids: Optional[List[str]] = None
) -> tuple:
    """管理员名单的租户目录校验（仅约束本次新提交的 ID）。

    Returns:
        (ids, error)：error 非 None 时为 422 错误响应。
    """
    try:
        return validate_agent_ids_against_catalog(ids, tenant_id, existing_ids), None
    except ValueError as e:
        return [], _error_response(str(e), status_code=422)


# ============== Pydantic Models ==============


class ConnectorConnection(BaseModel):
    db_type: str = Field(..., description="数据库类型: mysql / postgresql")
    host: str = Field(..., description="主机地址")
    port: int = Field(..., description="端口")
    database_name: str = Field(..., description="数据库名")
    username: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")


class ConnectorCreate(ConnectorConnection):
    name: str = Field(..., description="连接器名称")


class ConnectorImport(BaseModel):
    table_names: List[str] = Field(default_factory=list, validation_alias=AliasChoices("table_names", "tables"))


class ConnectorUpdate(BaseModel):
    name: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    database_name: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class SchemaSave(BaseModel):
    table_name: str = Field(..., description="表名")
    description: str = Field("", description="表描述")
    source_info: str = Field("", description="来源信息（文件名或连接描述）")
    columns: List[Dict[str, Any]] = Field(..., description="列定义列表")
    connector_id: Optional[str] = None
    source: Optional[dict] = Field(None, description="数据源定位信息，如 {type:'excel', file_path:'...', sheet_name:'...'} 或 {type:'database', connector_id:'...', db_table_name:'...'}")
    allowed_agent_ids: Optional[List[str]] = Field(
        None,
        description="可用智能体名单（可选）：未传/null/[] 按本租户共享创建；"
        "非空名单仅租户管理员/代管平台管理员可设置",
    )


class AgentScopeUpdate(BaseModel):
    """PUT /schemas/{doc_id}/agent-scope 请求体：字段必传（缺失 422），
    显式 null 或 [] 表示恢复本租户全部智能体共享。"""

    allowed_agent_ids: Optional[List[str]] = Field(
        ...,
        description="可用智能体名单（必传）；null 或 [] 表示恢复共享",
    )


class RelationItem(BaseModel):
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    relation_type: str = "one_to_many"
    description: str = ""
    # 来源（manual / inferred）；留空由接口按入口补
    origin: str = ""


class RelationBatch(BaseModel):
    relations: List[RelationItem]


# ============== Connector CRUD ==============


@router.post("/connectors")
async def create_connector(req: ConnectorCreate, request: Request):
    """创建数据连接器（先测试连接，再保存）"""
    tenant_id = get_current_tenant_id()
    if not tenant_id:
        return _error_response("请登录并选择目标租户", status_code=403)

    # 构建连接配置并测试
    config = req.model_dump(exclude={"name"})

    try:
        test_result = await asyncio.to_thread(db_connector.test_connection, config)
        if not test_result["success"]:
            return _error_response(
                f"连接测试失败: {test_result['error']}",
                debug=test_result["error"],
                status_code=400,
            )
    except Exception as e:
        return _error_response("连接测试失败", debug=type(e).__name__, status_code=400)

    # 加密密码后保存
    encrypted_pwd = encrypt_password(req.password)

    try:
        def _save():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO data_connectors
                        (tenant_id, name, db_type, host, port, database_name, username, password_encrypted)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, created_at
                    """,
                    (
                        tenant_id,
                        req.name,
                        req.db_type,
                        req.host,
                        req.port,
                        req.database_name,
                        req.username,
                        encrypted_pwd,
                    ),
                )
                row = cursor.fetchone()
                conn.commit()
                return dict(row)

        result = await asyncio.to_thread(_save)
        return {"success": True, "connector": {**result, "name": req.name, "db_type": req.db_type}}

    except Exception as e:
        logger.error("创建连接器失败: {}", type(e).__name__)
        return _error_response("创建连接器失败", debug=type(e).__name__)


@router.get("/connectors")
async def list_connectors(request: Request):
    """列出当前租户的所有连接器"""
    tenant_id = get_current_tenant_id()

    def _list():
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, name, db_type, host, port, database_name, username, created_at
                FROM data_connectors
                WHERE tenant_id = %s
                ORDER BY created_at DESC
                """,
                (tenant_id,),
            )
            rows = cursor.fetchall()
            results = []
            for row in rows:
                r = dict(row)
                if r.get("created_at"):
                    r["created_at"] = r["created_at"].isoformat()
                results.append(r)
            return results

    try:
        connectors = await asyncio.to_thread(_list)
        # 已导入表按已注册文档实时计算（data_connectors.imported_tables 列从未被维护，不读）
        imported_map = await asyncio.to_thread(get_tenant_imported_tables, tenant_id)
        for connector in connectors:
            connector["imported_tables"] = imported_map.get(str(connector.get("id")), [])
        return {"success": True, "connectors": connectors}
    except Exception as e:
        logger.opt(exception=True).error(f"获取连接器列表失败: {e}")
        return _error_response("获取连接器列表失败", debug=str(e))


@router.put("/connectors/{connector_id}")
async def update_connector(connector_id: str, req: ConnectorUpdate, request: Request):
    """更新连接器"""
    tenant_id = get_current_tenant_id()

    updates = {}
    if req.name is not None:
        updates["name"] = req.name
    if req.host is not None:
        updates["host"] = req.host
    if req.port is not None:
        updates["port"] = req.port
    if req.database_name is not None:
        updates["database_name"] = req.database_name
    if req.username is not None:
        updates["username"] = req.username
    if req.password is not None:
        updates["password_encrypted"] = encrypt_password(req.password)

    if not updates:
        return _error_response("没有需要更新的字段", status_code=400)

    try:
        def _update():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                set_clause = ", ".join(f"{k} = %s" for k in updates.keys())
                values = list(updates.values()) + [connector_id, tenant_id]
                cursor.execute(
                    f"""
                    UPDATE data_connectors
                    SET {set_clause}, updated_at = NOW()
                    WHERE id = %s AND tenant_id = %s
                    """,
                    values,
                )
                conn.commit()
                return cursor.rowcount > 0

        updated = await asyncio.to_thread(_update)
        if not updated:
            return _error_response("连接器不存在或无权限", status_code=404)
        return {"success": True, "message": "更新成功"}

    except Exception as e:
        logger.opt(exception=True).error(f"更新连接器失败: {e}")
        return _error_response("更新连接器失败", debug=str(e))


@router.delete("/connectors/{connector_id}")
async def delete_connector(connector_id: uuid.UUID, request: Request):
    """删除连接器及其关联的 schema"""
    tenant_id = get_current_tenant_id()

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 与注册串行，防止删除关联文档后仍有新表引用这个连接器。
            cursor.execute(
                """
                SELECT id FROM data_connectors WHERE id = %s AND tenant_id = %s FOR UPDATE
                """,
                (str(connector_id), tenant_id),
            )
            if not cursor.fetchone():
                return _error_response("连接器不存在或无权限", status_code=404)

            valid_sql, valid_params = valid_data_table_condition(tenant_id)
            cursor.execute(
                f"SELECT id FROM documents WHERE {valid_sql} AND ({DATABASE_CONNECTOR_ID_SQL}) = %s",
                (*valid_params, str(connector_id)),
            )
            doc_ids = [row["id"] for row in cursor.fetchall()]

            if doc_ids:
                await _delete_table_documents(conn, doc_ids)

            # 删除连接器
            cursor.execute(
                "DELETE FROM data_connectors WHERE id = %s AND tenant_id = %s",
                (str(connector_id), tenant_id),
            )
            conn.commit()

        return {"success": True, "message": "删除成功"}

    except Exception as e:
        logger.opt(exception=True).error(f"删除连接器失败: {e}")
        return _error_response("删除连接器失败", debug=str(e))


@router.post("/connectors/test")
async def test_connection(req: ConnectorConnection, request: Request):
    """测试连接（不保存）"""
    if not get_current_tenant_id():
        return _error_response("请登录并选择目标租户", status_code=403)
    try:
        result = await asyncio.to_thread(db_connector.test_connection, req.model_dump())
        return {"success": result["success"], "version": result.get("version"), "error": result.get("error")}
    except Exception as e:
        return _error_response("连接测试失败", debug=type(e).__name__, status_code=400)


@router.post("/connectors/{connector_id}/test")
async def test_saved_connector(connector_id: uuid.UUID, request: Request):
    """测试已保存的连接器"""
    tenant_id = get_current_tenant_id()

    try:
        config = await asyncio.to_thread(get_connector_config, str(connector_id), tenant_id)
        if not config:
            return _error_response("连接器不存在或无权限", status_code=404)
        result = await asyncio.to_thread(db_connector.test_connection, config)
        return {"success": result["success"], "version": result.get("version"), "error": result.get("error")}
    except Exception as e:
        return _error_response("连接测试失败", debug=type(e).__name__, status_code=400)


@router.get("/connectors/{connector_id}/tables")
async def get_connector_tables(connector_id: uuid.UUID, request: Request):
    """获取连接器的远程表列表"""
    tenant_id = get_current_tenant_id()

    try:
        config = await asyncio.to_thread(get_connector_config, str(connector_id), tenant_id)
        if not config:
            return _error_response("连接器不存在或无权限", status_code=404)

        tables = await asyncio.to_thread(db_connector.list_tables, config)
        # 已注册的表实时登记，供前端禁选已导入的表
        imported = await asyncio.to_thread(
            get_imported_table_registry, str(connector_id), tenant_id, config
        )
        for table in tables:
            imported_at = imported.get(table.get("table_name"))
            table["is_imported"] = imported_at is not None
            table["imported_at"] = imported_at
        return {"success": True, "tables": tables}
    except Exception as e:
        logger.error("获取远程表列表失败: {}", type(e).__name__)
        return _error_response("获取远程表列表失败，请检查连接和数据库权限", debug=type(e).__name__)


@router.post("/connectors/{connector_id}/import")
async def import_connector_tables(connector_id: uuid.UUID, req: ConnectorImport, request: Request):
    """从当前连接器采样所选物理表，返回供用户审核的 schema。"""
    tenant_id = get_current_tenant_id()
    table_names = list(dict.fromkeys(req.table_names))

    if not table_names:
        return _error_response("请选择要导入的表", status_code=400)

    try:
        connector_key = str(connector_id)
        config = await asyncio.to_thread(get_connector_config, connector_key, tenant_id)
        if not config:
            return _error_response("连接器不存在或无权限", status_code=404)
        available = set(await asyncio.to_thread(db_connector.list_table_names, config))
        if any(name not in available for name in table_names):
            return _error_response("选中的表已不可用，请刷新连接器表列表后重新选择", status_code=400)

        # 推断生成文字的语言跟随租户默认语言（函数内部 fail-open 兜底，不抛异常）
        locale = await asyncio.to_thread(resolve_tenant_locale, tenant_id)

        schemas = []
        for table_name in table_names:
            # 获取采样数据
            sample_result = await asyncio.to_thread(
                db_connector.get_table_sample, config, table_name
            )

            # 转换为 schema_extractor 可接受的格式
            sheet_info = {
                "sheet_name": table_name,
                "rows": sample_result["rows"],
                "columns": [col["name"] for col in sample_result["columns"]],
                "sample_data": sample_result["sample_data"],
                "data_types": {
                    col["name"]: _map_db_type(col["type"])
                    for col in sample_result["columns"]
                },
                # 表注释与字段注释原文送给推断（schema_extractor 按注释提炼语义名称）
                "table_comment": sample_result.get("table_comment") or "",
                "column_comments": {
                    col["name"]: col.get("comment") or ""
                    for col in sample_result["columns"]
                },
            }

            # LLM 推断 schema（失败时 extractor 内部已回退为基础结构）
            schema = await schema_extractor.extract_schema(
                sheet_info=sheet_info,
                table_name_hint=table_name,
                locale=locale,
            )

            # 采样得到的字段注释与主外键标记并入 source_meta，供审核页删除字段保护与来源标记
            _attach_column_flags(schema, sample_result)
            schema["source_type"] = "database"
            schema["connector_id"] = connector_key
            schema["source"] = {"type": "database", "connector_id": connector_key, "db_table_name": table_name}
            schema["source_info"] = database_source_info(config, table_name)
            schemas.append(schema)

        return {"success": True, "schemas": schemas}

    except Exception as e:
        logger.error("导入表结构失败: {}", type(e).__name__)
        return _error_response("导入表结构失败，请检查连接和所选表的读取权限", debug=type(e).__name__)


def _attach_column_flags(schema: Dict[str, Any], sample_result: Dict[str, Any]) -> None:
    """把采样得到的字段注释与主外键标记并入 source_meta（按列名对齐；增量字段，不入库）。"""
    flags = {col["name"]: col for col in sample_result["columns"]}
    for entry in schema["source_meta"]["columns"]:
        col = flags[entry["name"]]
        entry["comment"] = col.get("comment") or ""
        entry["is_primary_key"] = bool(col.get("is_primary_key"))
        entry["is_foreign_key"] = bool(col.get("is_foreign_key"))


def _map_db_type(db_type_str: str) -> str:
    """将数据库类型字符串映射为基本类型"""
    t = db_type_str.upper()
    if any(kw in t for kw in ("INT", "SERIAL", "BIGINT", "SMALLINT")):
        return "integer"
    if any(kw in t for kw in ("DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL")):
        return "decimal"
    if any(kw in t for kw in ("DATE", "TIMESTAMP", "TIME")):
        return "date"
    if any(kw in t for kw in ("BOOL",)):
        return "boolean"
    if any(kw in t for kw in ("JSON", "JSONB")):
        return "json"
    return "text"


# ============== Excel Upload ==============


def _sse_event(event: Dict[str, Any]) -> str:
    """格式化为 SSE 事件帧。"""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/upload")
async def upload_excel(
    file: UploadFile = File(...),
    confirm_on_error: int = Form(0),
    request: Request = None,
):
    """
    上传 Excel/CSV 文件，解析结构并用 LLM 推断 schema，返回供用户确认。
    不保存到知识库。源文件持久化到 storage/tenants/{tenant_id}/data_sources/，
    供后续数据分析时加载数据使用。

    采用 SSE 流式响应：推送解析、推断进度，最终 complete 事件携带 schemas。
    上传时先做结构校验（excel_validator，确定性代码无 LLM）：
    - 全部 sheet ok -> 继续常规管线；
    - 存在 fixable sheet，或新前端带 confirm_on_error=1 且存在 error sheet
      （能力协商字段，旧前端不带时缺省 0、行为不变）-> 推 validation +
      needs_confirmation 后结束，前端展示"检测+预览+确认"，确认后调
      /upload/confirm 继续；
    - 全部 sheet error -> 推 validation + error，流结束。
    """
    tenant_id = get_current_tenant_id()

    # 验证文件格式（在生成器外，便于直接返回错误）
    ext = Path(file.filename or "unknown").suffix.lower()
    if ext not in (".xlsx", ".xls", ".csv"):
        return _error_response(f"不支持的文件格式: {ext}，仅支持 .xlsx、.xls、.csv", status_code=400)

    filename = file.filename or "unknown"

    async def event_generator():
        total_start = time.monotonic()
        try:
            # 持久化源文件到 storage/tenants/{tenant_id}/data_sources/
            from src.core.storage import ensure_tenant_storage_dir
            persist_dir = Path(ensure_tenant_storage_dir(tenant_id or "_anonymous", "data_sources")).absolute()
            file_id = uuid.uuid4().hex[:12]
            persist_path = persist_dir / f"{file_id}{ext}"

            with open(persist_path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)

            logger.info(f"[upload_excel] tenant={tenant_id} file={filename} persisted to {persist_path}")
            yield _sse_event({"type": "connected", "filename": filename})

            # 阶段 0：结构校验（确定性代码，无 LLM）
            yield _sse_event({"type": "progress", "stage": "validating", "message": "正在校验表格结构..."})
            validation = await asyncio.to_thread(validate_workbook, str(persist_path))
            sheets_v = validation.get("sheets", [])
            yield _sse_event({"type": "validation", "sheets": sheets_v})
            logger.info(f"[upload_excel] validation done: {[(s['sheet_name'], s['verdict']) for s in sheets_v]}")

            if sheets_v and all(s["verdict"] == VERDICT_ERROR for s in sheets_v):
                yield _sse_event({
                    "type": "error",
                    "message": "文件格式不符合导入要求，请按校验结果修改后重新上传",
                    "validation": {"sheets": sheets_v},
                })
                return

            # 新前端带 confirm_on_error=1 时，ok+error 混合簿也停在确认，用户能看到
            # error 工作表的原因；全部 error 仍走上面的 error 事件
            if any(s["verdict"] == VERDICT_FIXABLE for s in sheets_v) or (
                confirm_on_error == 1 and any(s["verdict"] == VERDICT_ERROR for s in sheets_v)
            ):
                yield _sse_event({
                    "type": "needs_confirmation",
                    "file_id": file_id,
                    "filename": filename,
                })
                return

            # 全部 ok -> 常规管线（解析 + schema 推断）
            async for event in _schema_pipeline_events(persist_path, filename, tenant_id):
                yield event

        except ValueError as e:
            logger.warning(f"[upload_excel] value error: {e}")
            yield _sse_event({"type": "error", "message": str(e)})
        except Exception as e:
            logger.opt(exception=True).error(f"上传文件解析失败: {e}")
            yield _sse_event({"type": "error", "message": "文件解析失败"})
        finally:
            try:
                await file.close()
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


MAX_HEADER_SCAN_ROWS_LIMIT = 10  # UploadConfirmItem.header_row 上限（与检测扫描行数一致）


class UploadConfirmItem(BaseModel):
    """单 sheet 的规范化决策（表头行以用户确认结果为准，不再重新检测）。"""

    sheet_name: str = Field(..., description="工作表名")
    header_row: int = Field(default=1, ge=1, le=MAX_HEADER_SCAN_ROWS_LIMIT, description="表头行号（1 起）")
    selected: bool = Field(default=True, description="是否导入该 sheet")


class UploadConfirmRequest(BaseModel):
    file_id: str = Field(..., description="上传阶段返回的 file_id")
    sheets: List[UploadConfirmItem] = Field(..., description="逐 sheet 决策")
    filename: Optional[str] = Field(
        default=None,
        max_length=200,
        description="用户原始文件名（上传阶段 needs_confirmation 事件回传），仅用于展示与表名提示",
    )
    parse_sheets: Optional[List[str]] = Field(
        default=None,
        description=(
            "本次要解析的工作表名（继续解析/单张重新解析的能力协商字段，旧前端缺省不传）："
            "规范化始终按 selected 生成完整派生文件，解析只处理列出且选中的工作表；"
            "缺省=解析全部选中工作表"
        ),
    )


@router.post("/upload/confirm")
async def confirm_upload(
    payload: UploadConfirmRequest,
    request: Request = None,
):
    """
    用户确认修复决策后继续上传管线：按决策生成规范化派生文件
    （data_sources/{file_id}_n.xlsx，原文件不动），再走解析 + schema 推断。
    SSE 事件与 /upload 一致（无 validation 阶段）。
    规范化始终生成完整派生文件（幂等覆盖）；parse_sheets 只缩小本次解析范围
    （继续解析/单张重新解析场景），缺省解析全部选中工作表（旧前端行为不变）。
    """
    tenant_id = get_current_tenant_id()

    # file_id 形态白名单（12 位 hex），杜绝路径拼接注入
    if not re.fullmatch(r"[0-9a-f]{12}", payload.file_id):
        return _error_response("无效的 file_id", status_code=400)
    if not any(item.selected for item in payload.sheets):
        return _error_response("至少需要选择一个工作表", status_code=400)

    # 租户归属校验：源文件必须位于当前租户 data_sources 目录内（防跨租户路径枚举）
    from src.core.storage import ensure_tenant_storage_dir
    base_dir = Path(ensure_tenant_storage_dir(tenant_id or "_anonymous", "data_sources")).absolute()
    candidates = [
        p for p in base_dir.glob(f"{payload.file_id}.*")
        if p.suffix.lower() in (".xlsx", ".xls", ".csv")
    ]
    if not candidates:
        return _error_response("源文件不存在或已失效，请重新上传", status_code=404)
    src_path = candidates[0]
    # resolve 后必须仍在租户目录内（双保险）
    if not src_path.resolve().is_relative_to(base_dir):
        return _error_response("源文件不存在或已失效，请重新上传", status_code=404)

    # 优先使用用户原始文件名（上传阶段经 needs_confirmation 回传）；
    # 未携带或形态异常时回退为持久化文件名（旧前端兼容），仅丢展示名不影响功能
    filename = (payload.filename or "").strip()
    filename = Path(filename).name  # 只取 basename，杜绝路径分隔符
    if not filename or filename in (".", "..") or len(filename) > 200:
        filename = src_path.name
    # 后缀与源文件不一致时以源文件后缀为准（防止展示名与实际可下载文件类型矛盾）
    if src_path.suffix and Path(filename).suffix.lower() != src_path.suffix.lower():
        filename = Path(filename).stem + src_path.suffix
    decisions = [
        {"sheet_name": item.sheet_name, "header_row": item.header_row, "selected": item.selected}
        for item in payload.sheets
    ]

    async def event_generator():
        try:
            yield _sse_event({"type": "connected", "filename": filename})
            yield _sse_event({"type": "progress", "stage": "normalizing", "message": "正在按确认结果整理表格..."})
            t0 = time.monotonic()
            normalized_path = await asyncio.to_thread(normalize_workbook, str(src_path), decisions)
            logger.info(f"[upload_confirm] tenant={tenant_id} normalized in {time.monotonic() - t0:.2f}s -> {normalized_path}")

            async for event in _schema_pipeline_events(Path(normalized_path), filename, tenant_id, payload.parse_sheets):
                yield event
        except ValueError as e:
            logger.warning(f"[upload_confirm] value error: {e}")
            yield _sse_event({"type": "error", "message": str(e)})
        except Exception as e:
            logger.opt(exception=True).error(f"确认修复并解析失败: {e}")
            yield _sse_event({"type": "error", "message": "文件解析失败"})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _schema_pipeline_events(
    persist_path: Path,
    filename: str,
    tenant_id: Optional[str],
    parse_sheets: Optional[List[str]] = None,
):
    """共享管线：解析文件结构 + LLM 推断各 sheet schema（SSE 事件流）。

    parse_sheets：可选的工作表名过滤（继续解析/单张重新解析场景，能力协商字段）——
    只解析列出且存在的工作表，过滤后为空直接发 complete（schemas 为空数组）；
    缺省 None=不过滤（旧行为）。
    """
    total_start = time.monotonic()
    try:
        # 阶段 1：解析文件
        yield _sse_event({"type": "progress", "stage": "parsing", "message": "正在解析文件结构..."})
        t0 = time.monotonic()
        sheets = await asyncio.to_thread(sheet_parser.parse_file, str(persist_path))
        # 表名后缀（table_hint）按派生文件里的全部工作表数判断，与首次解析保持一致：
        # parse_sheets 过滤只缩小本次解析范围，不改变表名风格
        total_in_file = len(sheets)
        if parse_sheets is not None:
            requested = set(parse_sheets)
            sheets = [s for s in sheets if s["sheet_name"] in requested]
        logger.info(f"[upload_excel] parsing done in {time.monotonic() - t0:.2f}s, {len(sheets)} sheets: {[s['sheet_name'] for s in sheets]}")

        if not sheets:
            yield _sse_event({"type": "complete", "schemas": []})
            return

        # 推断生成文字的语言跟随租户默认语言（函数内部 fail-open 兜底，不抛异常）
        locale = await asyncio.to_thread(resolve_tenant_locale, tenant_id)

        # 阶段 2：LLM 推断每个 sheet 的 schema
        yield _sse_event({
            "type": "progress",
            "stage": "extracting",
            "message": f"正在分析 {len(sheets)} 张工作表..." if len(sheets) > 1 else "正在分析工作表结构...",
        })

        schemas = []
        total = len(sheets)
        for idx, sheet_info in enumerate(sheets):
            sheet_name = sheet_info.get("sheet_name", f"sheet_{idx + 1}")
            table_hint = Path(filename).stem
            if total_in_file > 1:
                table_hint = f"{table_hint}_{sheet_name}"

            yield _sse_event({
                "type": "sheet_progress",
                "current": idx + 1,
                "total": total,
                "sheet_name": sheet_name,
            })

            t1 = time.monotonic()
            schema = await schema_extractor.extract_schema(
                sheet_info=sheet_info,
                table_name_hint=table_hint,
                locale=locale,
            )
            logger.info(f"[upload_excel] schema extracted ({idx + 1}/{total}) sheet='{sheet_name}' table='{schema.get('table_name')}' in {time.monotonic() - t1:.2f}s")

            schema["source_type"] = "file"
            schema["source_info"] = filename
            schema["source"] = {
                "type": "excel",
                "file_path": str(persist_path),
                "sheet_name": sheet_name,
            }
            schemas.append(schema)

            # 附带该表完整 schema，供前端边解析边审核
            yield _sse_event({
                "type": "sheet_done",
                "current": idx + 1,
                "total": total,
                "sheet_name": sheet_name,
                "table_name": schema.get("table_name", ""),
                "schema": schema,
            })

        logger.info(f"[upload_excel] complete: {len(schemas)} schemas, total {time.monotonic() - total_start:.2f}s")
        yield _sse_event({"type": "complete", "schemas": schemas})

    except ValueError as e:
        logger.warning(f"[upload_excel] pipeline value error: {e}")
        yield _sse_event({"type": "error", "message": str(e)})
        return
    except Exception as e:
        logger.opt(exception=True).error(f"上传文件解析失败: {e}")
        yield _sse_event({"type": "error", "message": "文件解析失败"})
        return


# ============== Schema Management ==============


@router.post("/schemas")
async def save_schema(req: SchemaSave, request: Request):
    """
    保存确认的 schema 到知识库（documents + chunks + 向量）。
    这是用户确认后的最终步骤。

    名单权限矩阵：普通用户可不传名单或传 null/[]（按共享创建），
    提交非空名单恒需管理员（403）；管理员非空名单须属于目标租户可用目录（422）。
    """
    tenant_id = get_current_tenant_id()

    # 校验顺序：形态 422 → 权限 403 → 目录 422；
    # 普通用户提交任意非空名单都以 403 拒绝，不触发目录查询
    scope_ids, scope_err = _normalize_scope_ids(req.allowed_agent_ids)
    if scope_err is not None:
        return scope_err
    if scope_ids:
        err = _ensure_scope_admin(request, tenant_id)
        if err:
            return err
        scope_ids, scope_err = _validate_scope_ids_against_catalog(scope_ids, tenant_id)
        if scope_err is not None:
            return scope_err

    source = req.source
    connector_id = req.connector_id
    source_info = req.source_info
    database_source = read_database_source(req.model_dump())
    if database_source:
        try:
            connector_id = str(uuid.UUID(database_source["connector_id"] or ""))
        except ValueError:
            return _error_response("数据库来源需要有效的连接器 ID", status_code=400)
        try:
            config = await asyncio.to_thread(get_connector_config, connector_id, tenant_id)
            if not config:
                return _error_response("连接器不存在或无权限", status_code=404)
            table_name = resolve_database_table_name(database_source, config)
            if not table_name or table_name not in await asyncio.to_thread(db_connector.list_table_names, config):
                return _error_response("无法确认物理表，请在数据库连接器中重新选择原表导入", status_code=400)
            source = {"type": "database", "connector_id": connector_id, "db_table_name": table_name}
            source_info = database_source_info(config, table_name)
        except Exception as e:
            return _error_response("无法核对数据库来源，请检查连接后重试", debug=type(e).__name__)

    result = await save_schema_to_knowledge(
        tenant_id=tenant_id,
        table_name=req.table_name,
        description=req.description,
        columns=req.columns,
        source_info=source_info or "",
        connector_id=connector_id,
        source=source,
        allowed_agent_ids=scope_ids or None,
    )

    if not result["success"]:
        return _error_response("保存 schema 失败", debug=result.get("error", ""))
    return result


def _resolve_schema_source_status(meta: dict, valid_connector_ids: set) -> str:
    """判断 schema 的源数据是否仍然可用，返回 available / missing / unknown。

    用于在数据源列表中暴露孤儿元数据（源文件丢失或连接器已删），
    避免用户和分析智能体误用已失效的数据表。
    """
    source = meta.get("source")

    database_source = read_database_source(meta)
    if database_source:
        return "available" if database_source["connector_id"] in valid_connector_ids else "missing"

    # 1. 结构化文件来源（API 上传）
    if isinstance(source, dict):
        file_path = source.get("file_path")
        if file_path:
            return "available" if os.path.exists(file_path) else "missing"

    # 2. 兜底：source_info 文件路径（兼容 "file:" 前缀），数据库连接串跳过
    source_info = meta.get("source_info")
    if isinstance(source_info, str) and source_info:
        if not source_info.startswith(("postgresql", "mysql", "gauss", "opengauss")):
            path = source_info[5:] if source_info.startswith("file:") else source_info
            return "available" if os.path.exists(path) else "missing"

    return "unknown"


@router.get("/schemas/name-index")
async def name_index(request: Request):
    """当前租户全部已注册表的精简索引（文件重复表入库前判重用，不分页）。

    只返回满足文件判重键的行（有效数据表条件 + 标题 = 前缀拼接 metadata 表名），
    table_name / source_info 取自 metadata（缺失为空串）。
    """
    tenant_id = get_current_tenant_id()

    def _list():
        with get_db_connection() as conn:
            cursor = conn.cursor()
            valid_sql, valid_params = valid_data_table_condition(tenant_id)
            cursor.execute(
                f"""
                SELECT id,
                       metadata::jsonb->>'table_name' AS table_name,
                       COALESCE(metadata::jsonb->>'source_info', '') AS source_info
                FROM documents
                WHERE {valid_sql}
                  AND title = %s || (metadata::jsonb->>'table_name')
                ORDER BY id
                """,
                (*valid_params, DATA_TABLE_TITLE_PREFIX),
            )
            return [
                {
                    "doc_id": row["id"],
                    "table_name": row["table_name"] or "",
                    "source_info": row["source_info"] or "",
                }
                for row in cursor.fetchall()
            ]

    try:
        tables = await asyncio.to_thread(_list)
        return {"success": True, "tables": tables}
    except Exception as e:
        logger.opt(exception=True).error(f"获取已注册表索引失败: {e}")
        return _error_response("获取已注册表索引失败", debug=str(e))


@router.get("/schemas")
async def list_schemas(
    request: Request,
    page: int = 1,
    page_size: int = 20,
    keyword: str = "",
):
    """分页列出知识库中所有数据分析 schema，并标注每条 schema 的源数据是否仍可用"""
    tenant_id = get_current_tenant_id()
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    keyword = (keyword or "").strip()

    def _list():
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 批量预查该租户的有效连接器 id，用于判断数据库型 schema 源是否仍存在
            cursor.execute("SELECT id FROM data_connectors WHERE tenant_id = %s", (tenant_id,))
            valid_connector_ids = {str(dict(row)["id"]) for row in cursor.fetchall()}

            # 有效数据表识别：原 source_type 或本租户 [数据表] 前缀移动兜底
            # （要求结构性 metadata），排除仅标题前缀相同的普通文档；
            # 列表与计数共用同一条件，已移动的表仍可在本页管理
            valid_sql, valid_params = valid_data_table_condition(tenant_id)
            where_sql = f"tenant_id = %s AND {valid_sql}"
            params: list = [tenant_id, *valid_params]
            if keyword:
                where_sql += " AND title ILIKE %s"
                params.append(f"%{keyword}%")

            cursor.execute(f"SELECT COUNT(*) AS cnt FROM documents WHERE {where_sql}", tuple(params))
            total = int(dict(cursor.fetchone())["cnt"])

            cursor.execute(
                f"""
                SELECT id, title, source_type, metadata, summary, created_at
                FROM documents
                WHERE {where_sql}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [page_size, (page - 1) * page_size]),
            )
            results = []
            for row in cursor.fetchall():
                r = dict(row)
                if r.get("created_at"):
                    r["created_at"] = r["created_at"].isoformat()
                # 解析 metadata JSON
                meta = r.get("metadata")
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except json.JSONDecodeError:
                        meta = {}
                # 名单只在顶层标准化返回，不在 metadata 里嵌套；
                # 异常配置按共享展示为 []，原始值保留待管理员排查
                r["allowed_agent_ids"] = standardize_display_ids(meta)
                meta.pop(ALLOWED_AGENT_IDS_FIELD, None)
                r["metadata"] = meta
                # 标注源数据是否仍可用（防止孤儿元数据误导用户和分析智能体）
                r["source_status"] = _resolve_schema_source_status(meta, valid_connector_ids)
                results.append(r)

            # 租户级出向知识共享布尔值（from_tenant_id=当前租户=共享方）：
            # 同一连接内一次 EXISTS，仅用于前端条件文案，
            # 不逐表查询外部租户、不返回外部租户名单/计数
            cursor.execute(
                "SELECT EXISTS(SELECT 1 FROM tenant_knowledge_shares "
                "WHERE from_tenant_id = %s) AS has_share",
                (tenant_id,),
            )
            has_outbound_share = bool(dict(cursor.fetchone())["has_share"])
            return results, total, has_outbound_share

    try:
        schemas, total, has_outbound_share = await asyncio.to_thread(_list)
        return {
            "success": True,
            "schemas": schemas,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_outbound_knowledge_share": has_outbound_share,
        }
    except Exception as e:
        logger.opt(exception=True).error(f"获取 schema 列表失败: {e}")
        return _error_response("获取 schema 列表失败", debug=str(e))


@router.put("/schemas/{doc_id}")
async def update_schema(doc_id: int, req: SchemaSave, request: Request):
    """更新 schema（重新生成嵌入）。

    名单权限矩阵：普通用户未提交名单字段 → 保留原值不变；显式提交名单字段
    （含 null/[]）恒需管理员（403，防止借 Schema 编辑改变名单）；管理员显式
    null/[] 恢复共享、显式非空替换（须属目标租户可用目录）、未提交保留原值。
    """
    tenant_id = get_current_tenant_id()

    # 用 model_fields_set 区分「未提交」与「显式提交（含 null）」：
    # 未提交绝不能覆盖原名单（包括并发保存的名单）
    submitted_fields = set(req.model_fields_set)
    scope_submitted = "allowed_agent_ids" in submitted_fields
    scope_ids: Optional[List[str]] = None
    if scope_submitted:
        scope_ids, scope_err = _normalize_scope_ids(req.allowed_agent_ids)
        if scope_err is not None:
            return scope_err
        # 显式提交（含 null/[] 恢复共享）恒需管理员，普通用户不得借 Schema
        # 编辑改变名单；管理员非空名单再按目标租户可用目录校验
        err = _ensure_scope_admin(request, tenant_id)
        if err:
            return err

    # 请求体可能携带孤立代理字符，写库/向量化前统一清洗
    req.table_name = sanitize_text(req.table_name, source="data_analysis_api")
    req.description = sanitize_text(req.description, source="data_analysis_api")
    req.source_info = sanitize_text(req.source_info, source="data_analysis_api")
    req.columns = sanitize_value(req.columns, source="data_analysis_api")
    schema_text = generate_schema_text(req.table_name, req.description, req.columns)

    try:
        from src.config.settings import get_embedding_api_key
        embedding_api_key = get_embedding_api_key()
        embedding_client = TextEmbeddingV3Client(api_key=embedding_api_key)
        embedding_client.reset_usage()
        embeddings = await embedding_client.embed_batch([schema_text])

        # 补计费：schema 重新向量化消耗（管理后台独立落库）
        if int(getattr(embedding_client, "last_usage_tokens", 0) or 0) > 0:
            try:
                from src.services.session_record import record_admin_embedding_usage
                record_admin_embedding_usage(
                    embedding_client,
                    tenant_id=tenant_id,
                    user_id=getattr(request.state, "user_id", None),
                    source_label="update_schema",
                )
            except Exception:
                logger.opt(exception=True).debug("Failed to record schema embedding usage")

        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 短事务：FOR UPDATE 锁定行并读取最新 metadata，合并本次修改后写回。
            # 名单由 agent-scope 接口并发原子写入，必须读锁内最新值合并，
            # 不能把并发保存的名单覆盖掉；同一名单并发修改按最后提交生效
            valid_sql, valid_params = valid_data_table_condition(tenant_id)
            cursor.execute(
                f"SELECT id, metadata FROM documents WHERE id = %s AND {valid_sql} FOR UPDATE",
                (doc_id, *valid_params),
            )
            current_row = cursor.fetchone()
            if not current_row:
                return _error_response("Schema 不存在或无权限", status_code=404)
            latest_meta = current_row.get("metadata")
            if isinstance(latest_meta, str):
                try:
                    latest_meta = json.loads(latest_meta)
                except (json.JSONDecodeError, TypeError):
                    latest_meta = {}
            if not isinstance(latest_meta, dict):
                latest_meta = {}

            # 仅合并明确提交的字段；源定位及并发名单来自锁内最新记录。
            metadata = dict(latest_meta)
            source_fields = ("connector_id", "source_info", "source")
            if read_database_source(latest_meta):
                # 编辑只改展示信息，数据库绑定由连接器的选表入口管理。
                source_fields = ()
            elif read_database_source(req.model_dump()):
                return _error_response("请从数据库连接器导入数据库表", status_code=400)
            for field in ("table_name", "columns", *source_fields):
                if field in submitted_fields:
                    metadata[field] = getattr(req, field)
            if scope_submitted:
                existing_ids = standardize_display_ids(latest_meta)
                scope_ids, scope_err = _validate_scope_ids_against_catalog(
                    scope_ids, tenant_id, existing_ids
                )
                if scope_err is not None:
                    return scope_err
                metadata[ALLOWED_AGENT_IDS_FIELD] = scope_ids

            # 更新文档
            cursor.execute(
                """
                UPDATE documents
                SET title = %s, raw_text = %s, metadata = %s, summary = %s
                WHERE id = %s
                """,
                (
                    f"[数据表] {req.table_name}",
                    schema_text,
                    json.dumps(metadata, ensure_ascii=False),
                    req.description,
                    doc_id,
                ),
            )

            # 更新 chunk
            cursor.execute(
                """
                UPDATE chunks
                SET text = %s, tokens = %s
                WHERE doc_id = %s AND chunk_index = 0
                RETURNING id
                """,
                (schema_text, len(schema_text), doc_id),
            )
            chunk_row = cursor.fetchone()
            if chunk_row:
                # 重新生成向量
                chunk_id = chunk_row["id"]
                vector_db = get_vector_db(dimension=1024, conn=conn)
                await vector_db.delete_by_doc(doc_id)
                await vector_db.insert([chunk_id], embeddings)

            conn.commit()

        return {"success": True, "message": "Schema 已更新"}

    except Exception as e:
        logger.opt(exception=True).error(f"更新 schema 失败: {e}")
        return _error_response("更新 schema 失败", debug=str(e))


@router.delete("/schemas/{doc_id}")
async def delete_schema(doc_id: int, request: Request):
    """删除 schema 及其 chunks 和向量。

    删除不设名单门槛、仍可删除已限定名单的表：沿用既有数据管理权限的
    明确取舍（本次区分的是「改变名单」而非数据编辑/删除 ACL）。
    定位改用有效数据表识别条件，使移动后的表仍可删除。
    """
    tenant_id = get_current_tenant_id()

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 验证归属（有效数据表条件兼容已移动表）
            valid_sql, valid_params = valid_data_table_condition(tenant_id)
            cursor.execute(
                f"SELECT id FROM documents WHERE id = %s AND {valid_sql}",
                (doc_id, *valid_params),
            )
            if not cursor.fetchone():
                return _error_response("Schema 不存在或无权限", status_code=404)

            await _delete_table_documents(conn, [doc_id])
            conn.commit()

        return {"success": True, "message": "Schema 已删除"}
    except Exception as e:
        logger.opt(exception=True).error(f"删除 schema 失败: {e}")
        return _error_response("删除 schema 失败", debug=str(e))


async def _delete_table_documents(conn, doc_ids: List[int]) -> None:
    vector_db = get_vector_db(dimension=1024, conn=conn)
    for doc_id in doc_ids:
        await vector_db.delete_by_doc(doc_id)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM chunks WHERE doc_id = ANY(%s)", (doc_ids,))
    cursor.execute("DELETE FROM documents WHERE id = ANY(%s)", (doc_ids,))


@router.put("/schemas/{doc_id}/agent-scope")
async def update_schema_agent_scope(doc_id: int, req: AgentScopeUpdate, request: Request):
    """仅更新数据表可用智能体名单（恒需租户管理员/代管平台管理员）。

    - 请求体 allowed_agent_ids 必传（缺失 422）；显式 null 或 [] 恢复本租户共享；
    - 只改名单，不重新生成描述/chunks/向量；
    - 单条 UPDATE 经 jsonb_set 原子写名单并保留其余 metadata 字段，
      与普通 Schema 编辑（短事务合并）交错时名单均不丢失；
    - 按当前解析租户 + 有效数据表条件定位行，404 不区分不存在/其他租户；
    - 新增 ID 须属目标租户可用目录（422），已保存的失效 ID 原样保留。
    """
    tenant_id = get_current_tenant_id()

    err = _ensure_scope_admin(request, tenant_id)
    if err:
        return err
    scope_ids, scope_err = _normalize_scope_ids(req.allowed_agent_ids)
    if scope_err is not None:
        return scope_err

    try:
        def _update():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                valid_sql, valid_params = valid_data_table_condition(tenant_id)
                cursor.execute(
                    f"SELECT id, metadata FROM documents WHERE id = %s AND {valid_sql} FOR UPDATE",
                    (doc_id, *valid_params),
                )
                current = cursor.fetchone()
                if not current:
                    return _error_response("Schema 不存在或无权限", status_code=404)
                metadata = current.get("metadata") or {}
                if isinstance(metadata, str):
                    metadata = json.loads(metadata)
                _, scope_error = _validate_scope_ids_against_catalog(
                    scope_ids, tenant_id, standardize_display_ids(metadata)
                )
                if scope_error is not None:
                    return scope_error
                cursor.execute(
                    f"""
                    UPDATE documents
                    SET metadata = jsonb_set(
                        metadata::jsonb,
                        '{{{ALLOWED_AGENT_IDS_FIELD}}}',
                        %s::jsonb
                    )::text
                    WHERE id = %s AND {valid_sql}
                    """,
                    (json.dumps(scope_ids, ensure_ascii=False), doc_id, *valid_params),
                )
                conn.commit()
                return True

        updated = await asyncio.to_thread(_update)
        if isinstance(updated, JSONResponse):
            return updated
        if not updated:
            return _error_response("Schema 不存在或无权限", status_code=404)
        return {"success": True, "doc_id": doc_id, "allowed_agent_ids": scope_ids}

    except Exception as e:
        logger.opt(exception=True).error(f"更新数据表可用智能体名单失败: {e}")
        return _error_response("更新数据表可用智能体名单失败", debug=str(e))


# ============== Relations ==============


@router.post("/relations/infer")
async def infer_relations(request: Request):
    """
    使用 LLM 推断 schema 之间的关联关系。

    请求体: {"schemas": [{table_name, columns: [{name, semantic_name, ...}]}]}
    """
    body = await request.json()
    schemas = body.get("schemas", [])

    if len(schemas) < 2:
        return _error_response("至少需要 2 个 schema 才能推断关联关系", status_code=400)

    try:
        relations = await schema_extractor.infer_relations(schemas)
        return {"success": True, "relations": relations}
    except Exception as e:
        logger.opt(exception=True).error(f"推断关联关系失败: {e}")
        return _error_response("推断关联关系失败", debug=str(e))


@router.post("/relations/batch")
async def batch_save_relations(req: RelationBatch, request: Request):
    """
    批量保存关联关系。

    关联关系存储在 documents 表的 metadata JSONB 字段中，
    以 "data-analysis-relations" 为 key 存储在一张虚拟文档里。
    """
    tenant_id = get_current_tenant_id()

    try:
        relations_data = sanitize_value(
            [{**r.dict(), "origin": r.origin or "inferred"} for r in req.relations],
            source="data_analysis_api",
        )

        def _save():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                # 查找是否已有 relations 文档
                cursor.execute(
                    """
                    SELECT id, metadata FROM documents
                    WHERE tenant_id = %s AND source_type = 'data-analysis-relations'
                    LIMIT 1
                    """,
                    (tenant_id,),
                )
                row = cursor.fetchone()

                if row:
                    # 合并已有关系
                    existing = {}
                    if row.get("metadata") and isinstance(row["metadata"], str):
                        try:
                            existing = json.loads(row["metadata"])
                        except json.JSONDecodeError:
                            pass
                    elif isinstance(row.get("metadata"), dict):
                        existing = row["metadata"]

                    existing_relations = existing.get("relations", [])
                    # 追加新关系（去重）
                    existing_keys = {
                        (r.get("from_table"), r.get("from_column"), r.get("to_table"), r.get("to_column"))
                        for r in existing_relations
                    }
                    for r in relations_data:
                        key = (r["from_table"], r["from_column"], r["to_table"], r["to_column"])
                        if key not in existing_keys:
                            existing_relations.append(r)

                    existing["relations"] = existing_relations
                    cursor.execute(
                        "UPDATE documents SET metadata = %s WHERE id = %s",
                        (json.dumps(existing, ensure_ascii=False), row["id"]),
                    )
                else:
                    # 创建 relations 文档
                    metadata = {"relations": relations_data}
                    cursor.execute(
                        """
                        INSERT INTO documents (tenant_id, title, source_type, total_chunks, metadata)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            tenant_id,
                            "[关联关系] 数据表关联",
                            "data-analysis-relations",
                            0,
                            json.dumps(metadata, ensure_ascii=False),
                        ),
                    )

                conn.commit()

        await asyncio.to_thread(_save)
        return {"success": True, "message": f"已保存 {len(req.relations)} 条关联关系"}

    except Exception as e:
        logger.opt(exception=True).error(f"批量保存关联关系失败: {e}")
        return _error_response("保存关联关系失败", debug=str(e))


@router.get("/relations")
async def list_relations(request: Request):
    """列出所有关联关系"""
    tenant_id = get_current_tenant_id()

    def _list():
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, metadata, created_at
                FROM documents
                WHERE tenant_id = %s AND source_type = 'data-analysis-relations'
                LIMIT 1
                """,
                (tenant_id,),
            )
            row = cursor.fetchone()
            if not row:
                return []

            meta = row.get("metadata")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except json.JSONDecodeError:
                    meta = {}
            relations = meta.get("relations", [])
            # 兼容存量数据：无 origin 的按旧规则推导（relation_type=manual 即手动添加）
            for relation in relations:
                if not relation.get("origin"):
                    relation["origin"] = "manual" if relation.get("relation_type") == "manual" else "inferred"
            return relations

    try:
        relations = await asyncio.to_thread(_list)
        return {"success": True, "relations": relations}
    except Exception as e:
        logger.opt(exception=True).error(f"获取关联关系列表失败: {e}")
        return _error_response("获取关联关系列表失败", debug=str(e))


@router.post("/relations")
async def add_relation(req: RelationItem, request: Request):
    """添加单条关联关系"""
    tenant_id = get_current_tenant_id()

    try:
        relation_data = sanitize_value(
            {**req.dict(), "origin": req.origin or "manual"}, source="data_analysis_api"
        )

        def _add():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, metadata FROM documents
                    WHERE tenant_id = %s AND source_type = 'data-analysis-relations'
                    LIMIT 1
                    """,
                    (tenant_id,),
                )
                row = cursor.fetchone()

                if row:
                    meta = row.get("metadata")
                    if isinstance(meta, str):
                        try:
                            meta = json.loads(meta)
                        except json.JSONDecodeError:
                            meta = {}
                    relations = meta.get("relations", [])
                    relations.append(relation_data)
                    meta["relations"] = relations
                    cursor.execute(
                        "UPDATE documents SET metadata = %s WHERE id = %s",
                        (json.dumps(meta, ensure_ascii=False), row["id"]),
                    )
                else:
                    metadata = {"relations": [relation_data]}
                    cursor.execute(
                        """
                        INSERT INTO documents (tenant_id, title, source_type, total_chunks, metadata)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            tenant_id,
                            "[关联关系] 数据表关联",
                            "data-analysis-relations",
                            0,
                            json.dumps(metadata, ensure_ascii=False),
                        ),
                    )

                conn.commit()

        await asyncio.to_thread(_add)
        return {"success": True, "message": "关联关系已添加"}

    except Exception as e:
        logger.opt(exception=True).error(f"添加关联关系失败: {e}")
        return _error_response("添加关联关系失败", debug=str(e))


@router.delete("/relations")
async def delete_relation(request: Request):
    """
    删除一条关联关系。

    请求体: {"from_table": "...", "from_column": "...", "to_table": "...", "to_column": "..."}
    """
    tenant_id = get_current_tenant_id()
    body = await request.json()

    try:
        def _delete():
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, metadata FROM documents
                    WHERE tenant_id = %s AND source_type = 'data-analysis-relations'
                    LIMIT 1
                    """,
                    (tenant_id,),
                )
                row = cursor.fetchone()
                if not row:
                    return

                meta = row.get("metadata")
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except json.JSONDecodeError:
                        meta = {}

                relations = meta.get("relations", [])
                # 过滤掉匹配的关系
                filtered = [
                    r for r in relations
                    if not (
                        r.get("from_table") == body.get("from_table")
                        and r.get("from_column") == body.get("from_column")
                        and r.get("to_table") == body.get("to_table")
                        and r.get("to_column") == body.get("to_column")
                    )
                ]

                meta["relations"] = filtered
                cursor.execute(
                    "UPDATE documents SET metadata = %s WHERE id = %s",
                    (json.dumps(meta, ensure_ascii=False), row["id"]),
                )
                conn.commit()

        await asyncio.to_thread(_delete)
        return {"success": True, "message": "关联关系已删除"}

    except Exception as e:
        logger.opt(exception=True).error(f"删除关联关系失败: {e}")
        return _error_response("删除关联关系失败", debug=str(e))


# ============== Helper Functions ==============
