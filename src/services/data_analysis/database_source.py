"""关系数据库表的注册定位与旧元数据兼容。"""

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
    """只读取来源租户名下的连接器，供管理 API 和分析运行时复用。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT db_type, host, port, database_name, username, password_encrypted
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
