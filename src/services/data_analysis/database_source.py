"""关系数据库表的注册定位与旧元数据兼容。"""

import json
from typing import Any, Dict, Iterator, List, Optional, Tuple

from src.services.data_analysis.access_scope import valid_data_table_condition
from src.services.data_analysis.crypto import decrypt_password


# 结构化来源优先，防止 Excel 表被遗留的顶层字段匹配。
DATABASE_CONNECTOR_ID_SQL = """
    CASE
        WHEN metadata::jsonb->'source'->>'type' = 'database'
            THEN COALESCE(metadata::jsonb->'source'->>'connector_id', metadata::jsonb->>'connector_id')
        WHEN metadata::jsonb->>'source' IS NULL
            THEN metadata::jsonb->>'connector_id'
    END
"""


def get_connector_config(connector_id: str, tenant_id: str) -> dict | None:
    """只读取来源租户名下的连接器，供管理 API 和分析运行时复用。

    name（连接器显示名称）供分析运行时在库表连接失败时拼多数据源提示文案，
    管理路径不读该列，各自按需取用。
    """
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT name, db_type, host, port, database_name, username, password_encrypted
            FROM data_connectors WHERE id = %s AND tenant_id = %s
            """,
            (connector_id, tenant_id),
        )
        row = cursor.fetchone()
    if not row:
        return None
    config = dict(row)
    config["password"] = decrypt_password(config.pop("password_encrypted"))
    return config


def read_database_source(metadata: dict) -> dict | None:
    source = metadata.get("source")
    if source is not None:
        if not isinstance(source, dict) or source.get("type") != "database":
            return None
    else:
        source = {}

    connector_id = source.get("connector_id") or metadata.get("connector_id")
    if not connector_id and source.get("type") != "database":
        return None
    return {
        "type": "database",
        "connector_id": str(connector_id) if connector_id else None,
        "db_table_name": source.get("db_table_name") or metadata.get("db_table_name"),
        "legacy_source_info": metadata.get("source_info"),
    }


def database_source_info(config: dict, table_name: str) -> str:
    return f"{config['db_type']}://{config['host']}:{config['port']}/{config['database_name']}/{table_name}"


def resolve_database_table_name(source: dict, config: dict) -> str | None:
    """旧导入路径保存了完整来源说明，从中恢复原名，避免把展示名误当表名。"""
    name = source.get("db_table_name")
    if isinstance(name, str) and name:
        return name
    info = source.get("legacy_source_info")
    prefix = database_source_info(config, "")
    if isinstance(info, str) and info.startswith(prefix):
        return info[len(prefix):] or None
    return None


# ============== 已注册表实时登记（导入向导判重口径） ==============


def _iter_imported_entries(
    rows: List[Dict[str, Any]], configs: Dict[str, Optional[dict]]
) -> Iterator[Tuple[str, str, Optional[str]]]:
    """逐行解析已注册的数据库表为 (连接器 ID, 物理表名, 注册时间 ISO)。

    判重口径与 schema_saver._find_database_schema 一致：结构化来源直接读
    db_table_name；只存了 source_info 的旧元数据经 resolve_database_table_name
    用当前连接配置回溯（配置只需 db_type/host/port/database_name）。
    回溯不出原表名的行跳过。
    """
    for row in rows:
        metadata = row.get("metadata")
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except json.JSONDecodeError:
                continue
        if not isinstance(metadata, dict):
            continue
        source = read_database_source(metadata)
        if not source:
            continue
        connector_id = source.get("connector_id") or ""
        config = configs.get(connector_id)
        name = source.get("db_table_name")
        if not name and config:
            name = resolve_database_table_name(source, config)
        if not name:
            continue
        created_at = row.get("created_at")
        yield connector_id, name, created_at.isoformat() if hasattr(created_at, "isoformat") else None


def get_imported_table_registry(connector_id: str, tenant_id: str, config: dict) -> Dict[str, Optional[str]]:
    """按租户 + 连接器查出「物理表名 -> 注册时间（ISO 字符串，缺失为 None）」。

    供表列表标注 is_imported / imported_at；同步函数，DB 访问由调用方放线程。
    """
    from src.db.database import get_db_connection

    valid_sql, valid_params = valid_data_table_condition(tenant_id)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT metadata::jsonb AS metadata, created_at
            FROM documents
            WHERE {valid_sql} AND ({DATABASE_CONNECTOR_ID_SQL}) = %s
            ORDER BY id
            """,
            (*valid_params, connector_id),
        )
        rows = cursor.fetchall()
    return {
        name: created_at
        for _, name, created_at in _iter_imported_entries(rows, {connector_id: config})
    }


def get_tenant_imported_tables(tenant_id: str) -> Dict[str, List[str]]:
    """按租户一次查出「连接器 ID -> 已注册物理表名列表」（连接器列表用）。

    两次查询覆盖全部连接器（连接器配置 + 文档行），不逐个连接器查文档；
    同步函数，DB 访问由调用方放线程。
    """
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, db_type, host, port, database_name
            FROM data_connectors WHERE tenant_id = %s
            """,
            (tenant_id,),
        )
        connectors = cursor.fetchall()
        configs = {
            str(row["id"]): {
                "db_type": row["db_type"],
                "host": row["host"],
                "port": row["port"],
                "database_name": row["database_name"],
            }
            for row in connectors
        }
        valid_sql, valid_params = valid_data_table_condition(tenant_id)
        cursor.execute(
            f"""
            SELECT ({DATABASE_CONNECTOR_ID_SQL}) AS connector_id, metadata::jsonb AS metadata
            FROM documents
            WHERE {valid_sql}
            """,
            tuple(valid_params),
        )
        rows = cursor.fetchall()
    grouped: Dict[str, List[str]] = {connector_id: [] for connector_id in configs}
    for connector_id, name, _created_at in _iter_imported_entries(rows, configs):
        grouped.setdefault(connector_id, []).append(name)
    return grouped
