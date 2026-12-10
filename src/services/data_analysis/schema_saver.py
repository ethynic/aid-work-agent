"""
数据分析 - Schema 保存共享服务

从 API 层提取的 schema 保存逻辑，供 API 端点和 Agent 工具共用。
"""

import json
import uuid
from typing import Any, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection
from src.core.text_sanitizer import sanitize_text, sanitize_value
from src.knowledge.embedding.embedding_client import TextEmbeddingV3Client
from src.knowledge.vector_db.vector_db import get_vector_db
from src.services.data_analysis.access_scope import (
    ALLOWED_AGENT_IDS_FIELD,
    normalize_agent_scope_ids,
    read_stored_agent_scope,
    valid_data_table_condition,
)
from src.services.data_analysis.constants import (
    DATA_ANALYSIS_METADATA_SOURCE_TYPE,
    DATA_SOURCE_CATEGORY_DISPLAY_NAME,
)
from src.services.data_analysis.database_source import DATABASE_CONNECTOR_ID_SQL, read_database_source


def _ensure_data_source_category(cursor, tenant_id: Optional[str]) -> None:
    """幂等创建「数据分析-数据源」知识库栏目。

    表文档 source_type='data-analysis-metadata' 必须有对应 knowledge_categories 行，
    才能出现在分类树与数字员工授权弹框中（否则只在"全部"虚拟节点可见，无法授权）。
    """
    if not tenant_id:
        return
    cursor.execute(
        """
        INSERT INTO knowledge_categories (tenant_id, source_type, display_name, uuid)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (tenant_id, source_type) DO NOTHING
        """,
        (
            tenant_id,
            DATA_ANALYSIS_METADATA_SOURCE_TYPE,
            DATA_SOURCE_CATEGORY_DISPLAY_NAME,
            f"kc_{uuid.uuid4().hex[:12]}",
        ),
    )


def generate_schema_text(
    table_name: str,
    description: str,
    columns: List[Dict[str, Any]],
) -> str:
    """
    从 schema 生成描述文本，用于嵌入。

    格式：
    表名: xxx
    描述: xxx
    列:
      - 列名(语义名): 类型, 描述, 枚举值
    """
    lines = [f"表名: {table_name}"]
    if description:
        lines.append(f"描述: {description}")
    lines.append("列:")

    for col in columns:
        name = col.get("name", "")
        semantic_name = col.get("semantic_name", "")
        data_type = col.get("data_type", "text")
        col_desc = col.get("description", "")
        enum_values = col.get("enum_values", [])

        col_line = f"  - {name}"
        if semantic_name and semantic_name != name:
            col_line += f"({semantic_name})"
        col_line += f": {data_type}"
        if col_desc:
            col_line += f", {col_desc}"
        if enum_values:
            col_line += f", 枚举值: {', '.join(str(v) for v in enum_values[:10])}"
        lines.append(col_line)

    return "\n".join(lines)


async def save_schema_to_knowledge(
    tenant_id: Optional[str],
    table_name: str,
    description: str,
    columns: List[Dict[str, Any]],
    source_info: str = "",
    connector_id: Optional[str] = None,
    source: Optional[dict] = None,
    allowed_agent_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    保存 schema 到知识库（documents + chunks + 向量），带去重。

    Args:
        allowed_agent_ids: 可选可用智能体名单。None/[] 按共享创建（不写字段，
            与既有 metadata 形态一致）；非空名单由调用方（管理 API）完成租户
            目录校验后传入，聊天附件工具不提供该参数（LLM 不可写名单）。
        去重命中时保留已有名单，不借重新上传覆盖（返回 existing=true 与实际名单）。

    Returns:
        {"success": True, "doc_id": int, "message": str, "existing": bool,
         "allowed_agent_ids": List[str]} 或
        {"success": False, "error": str}
    """
    # 上传文件/HTTP 请求体可能携带孤立代理字符（如 PDF 复制的 \ud83c），
    # 写库前统一清洗（schema_text 与 metadata 均由这些字段派生）
    table_name = sanitize_text(table_name, source="data_analysis_schema")
    description = sanitize_text(description, source="data_analysis_schema")
    source_info = sanitize_text(source_info, source="data_analysis_schema")
    columns = sanitize_value(columns, source="data_analysis_schema")
    # 名单形态兜底校验/去重（目录校验属调用方职责）；非法形态直接失败，
    # 不静默降级为共享
    try:
        scope_ids = normalize_agent_scope_ids(allowed_agent_ids)
    except ValueError as e:
        return {"success": False, "error": str(e)}
    schema_text = generate_schema_text(table_name, description, columns)

    try:
        from src.config.settings import get_embedding_api_key
        embedding_api_key = get_embedding_api_key()
        embedding_client = TextEmbeddingV3Client(api_key=embedding_api_key)
        embedding_client.reset_usage()
        embeddings = await embedding_client.embed_batch([schema_text])

        # 补计费：schema 向量化消耗（对话内累加到当前记录，管理后台独立落库）
        emb_tokens = int(getattr(embedding_client, "last_usage_tokens", 0) or 0)
        if emb_tokens > 0:
            try:
                from src.services.session_record import (
                    SessionRecordManager, record_admin_embedding_usage,
                )
                record = SessionRecordManager.get_current_record()
                if record:
                    record.add_embedding_usage(emb_tokens, model=embedding_client.model)
                else:
                    record_admin_embedding_usage(
                        embedding_client,
                        tenant_id=tenant_id,
                        source_label="save_schema_to_knowledge",
                    )
            except Exception:
                logger.opt(exception=True).debug("Failed to record schema embedding usage")

        metadata = {
            "connector_id": connector_id,
            "source_info": source_info,
            "table_name": table_name,
            "columns": columns,
        }
        if source:
            metadata["source"] = source
        if scope_ids:
            # 非空名单写入保留字段；共享（None/[]）不写字段，保持存量表形态
            metadata[ALLOWED_AGENT_IDS_FIELD] = scope_ids

        with get_db_connection() as conn:
            cursor = conn.cursor()

            # 立即提交：判重命中路径会在 with 正常退出时被 finally rollback，
            # 栏目创建必须独立落库，才能在重复上传同名表时也自愈
            _ensure_data_source_category(cursor, tenant_id)
            conn.commit()

            if source and source.get("type") == "database":
                existing = _find_database_schema(cursor, tenant_id, source, source_info)
            else:
                # Excel 沿用同名同源判重，并兼容用户移动过栏目后的表文档。
                cursor.execute(
                    """
                    SELECT id,
                           metadata::jsonb->'allowed_agent_ids' AS allowed_agent_ids
                    FROM documents
                    WHERE tenant_id IS NOT DISTINCT FROM %s
                        AND title = %s
                        AND metadata::jsonb->>'table_name' = %s
                        AND metadata::jsonb->>'source_info' = %s
                    """,
                    (tenant_id, f"[数据表] {table_name}", table_name, source_info),
                )
                existing = cursor.fetchone()
            if existing:
                # 重复注册保留已有名单，不借重新上传覆盖/恢复共享；
                # 异常配置按未配置展示为空名单（原始值仍在 metadata，待管理员修复）
                stored_raw = existing.get("allowed_agent_ids")
                if isinstance(stored_raw, str):
                    try:
                        stored_raw = json.loads(stored_raw)
                    except (json.JSONDecodeError, TypeError):
                        stored_raw = None
                _status, effective_ids = read_stored_agent_scope(
                    {ALLOWED_AGENT_IDS_FIELD: stored_raw}
                )
                conn.commit()
                return {
                    "success": True,
                    "doc_id": existing["id"],
                    "message": f"Schema '{table_name}' 已存在，跳过重复注册",
                    "existing": True,
                    "allowed_agent_ids": effective_ids,
                }

            # 插入文档
            cursor.execute(
                """
                INSERT INTO documents
                    (tenant_id, title, source_type, file_type, total_chunks,
                     embedding_model, raw_text, metadata, summary)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    tenant_id,
                    f"[数据表] {table_name}",
                    DATA_ANALYSIS_METADATA_SOURCE_TYPE,
                    "json",
                    1,
                    "text-embedding-v3",
                    schema_text,
                    json.dumps(metadata, ensure_ascii=False),
                    description,
                ),
            )
            doc_id = cursor.fetchone()["id"]

            # 插入 chunk
            cursor.execute(
                """
                INSERT INTO chunks (doc_id, chunk_index, text, tokens, metadata)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (doc_id, 0, schema_text, len(schema_text), json.dumps({"char_count": len(schema_text)})),
            )
            chunk_id = cursor.fetchone()["id"]

            # 插入向量
            vector_db = get_vector_db(dimension=1024, conn=conn)
            await vector_db.insert([chunk_id], embeddings)

            conn.commit()

        return {
            "success": True,
            "doc_id": doc_id,
            "message": "Schema 已保存到知识库",
            "existing": False,
            "allowed_agent_ids": scope_ids,
        }

    except Exception as e:
        logger.opt(exception=True).error(f"保存 schema 到知识库失败: {e}")
        return {"success": False, "error": str(e)}


def _find_database_schema(cursor, tenant_id: str, source: dict, source_info: str) -> dict | None:
    """以连接器和原表判重，串行化注册与删除。"""
    connector_id = source["connector_id"]
    cursor.execute(
        "SELECT id FROM data_connectors WHERE id = %s AND tenant_id = %s FOR UPDATE",
        (connector_id, tenant_id),
    )
    if not cursor.fetchone():
        raise ValueError("连接器不存在或无权限，请重新选择")

    valid_sql, params = valid_data_table_condition(tenant_id)
    cursor.execute(
        f"""
        SELECT id, metadata::jsonb AS metadata FROM documents
        WHERE {valid_sql} AND ({DATABASE_CONNECTOR_ID_SQL}) = %s
        ORDER BY id FOR UPDATE
        """,
        (*params, connector_id),
    )
    for row in cursor.fetchall():
        metadata = row["metadata"]
        stored_source = read_database_source(metadata)
        original_name = stored_source["db_table_name"]
        if original_name:
            matches = original_name == source["db_table_name"]
        else:
            matches = stored_source["legacy_source_info"] == source_info
        if matches:
            if metadata.get("source") != source:
                cursor.execute(
                    "UPDATE documents SET metadata = jsonb_set(metadata::jsonb, '{source}', %s::jsonb)::text WHERE id = %s",
                    (json.dumps(source, ensure_ascii=False), row["id"]),
                )
            return {"id": row["id"], "allowed_agent_ids": metadata.get(ALLOWED_AGENT_IDS_FIELD)}
    return None
