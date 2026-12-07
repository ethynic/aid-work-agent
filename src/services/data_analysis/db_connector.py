"""
数据分析 - 数据库连接器

支持 MySQL 和 PostgreSQL 的远程数据库连接、表结构探测和数据采样。
"""

from typing import Any, Dict, List

from loguru import logger
from sqlalchemy import URL, create_engine, func, inspect, literal_column, select, table, text
from sqlalchemy.sql import quoted_name


class DatabaseConnector:
    """远程数据库连接器"""

    # 连接超时（秒）
    CONNECT_TIMEOUT = 10
    ANALYSIS_ROW_LIMIT = 10_000

    def _create_engine(self, config: Dict[str, Any]):
        return create_engine(
            self._build_url(config),
            connect_args={"connect_timeout": self.CONNECT_TIMEOUT},
            pool_pre_ping=True,
        )

    @staticmethod
    def _table(table_name: str, schema: str):
        return table(quoted_name(table_name, True), schema=quoted_name(schema, True))

    def list_table_names(self, config: Dict[str, Any]) -> List[str]:
        engine = self._create_engine(config)
        try:
            with engine.connect() as conn:
                inspector = inspect(conn)
                return inspector.get_table_names(schema=inspector.default_schema_name)
        finally:
            engine.dispose()

    def load_table(self, config: Dict[str, Any], table_name: str):
        """按分析资源边界读取，用额外一行确认有无截断。"""
        import pandas as pd

        engine = self._create_engine(config)
        try:
            with engine.connect() as conn:
                target = self._table(table_name, inspect(conn).default_schema_name)
                query = select(literal_column("*")).select_from(target).limit(self.ANALYSIS_ROW_LIMIT + 1)
                frame = pd.read_sql(query, conn)
                truncated = len(frame) > self.ANALYSIS_ROW_LIMIT
                return frame.iloc[:self.ANALYSIS_ROW_LIMIT], truncated
        finally:
            engine.dispose()

    def test_connection(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        测试数据库连接。

        Args:
            config: {
                db_type, host, port, database_name, username, password
            }

        Returns:
            {"success": True/False, "version": "...", "error": "..."}
        """
        engine = None
        try:
            engine = self._create_engine(config)
            with engine.connect() as conn:
                result = conn.execute(text("SELECT version()"))
                version_info = result.scalar()
                return {"success": True, "version": str(version_info)}
        except Exception as e:
            logger.warning("数据库连接测试失败: {}", type(e).__name__)
            return {"success": False, "error": "无法连接数据库，请检查地址、端口、数据库名称、账号权限和网络"}
        finally:
            if engine:
                engine.dispose()

    def list_tables(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        列出远程数据库的所有表及其列信息。

        Args:
            config: 连接配置字典

        Returns:
            [{"table_name": str, "row_count": int, "comment": str,
              "columns": [{"name": str, "type": str}]}]
        """
        engine = None
        try:
            engine = self._create_engine(config)
            results = []
            with engine.connect() as conn:
                inspector = inspect(conn)
                schema = inspector.default_schema_name
                for table_name in inspector.get_table_names(schema=schema):
                    # 获取列信息
                    columns_info = inspector.get_columns(table_name, schema=schema)
                    columns = [
                        {"name": col["name"], "type": str(col["type"])}
                        for col in columns_info
                    ]

                    # 获取行数估算
                    row_count = self._get_row_count(conn, self._table(table_name, schema))

                    results.append({
                        "table_name": table_name,
                        "row_count": row_count,
                        "comment": self._get_table_comment(inspector, table_name, schema),
                        "columns": columns,
                    })

            return results
        finally:
            if engine:
                engine.dispose()

    def _get_table_comment(self, inspector, table_name: str, schema: str) -> str:
        """读取表注释（COMMENT），取不到不影响列表"""
        try:
            return inspector.get_table_comment(table_name, schema=schema).get("text") or ""
        except Exception as e:
            logger.debug("读取表 {} 注释失败（方言不支持或无权限）: {}", table_name, type(e).__name__)
            return ""

    def get_table_ddl(
        self, config: Dict[str, Any], table_name: str
    ) -> str:
        """
        获取远程表的 DDL（CREATE TABLE 语句）。

        Args:
            config: 连接配置字典
            table_name: 表名

        Returns:
            DDL 字符串
        """
        engine = None
        try:
            engine = self._create_engine(config)
            db_type = config["db_type"]

            with engine.connect() as conn:
                if db_type == "postgresql":
                    result = conn.execute(
                        text(
                            "SELECT pg_get_tabledef(CAST(:t AS text))"
                        ),
                        {"t": table_name},
                    )
                    row = result.fetchone()
                    if row:
                        return str(row[0])

                elif db_type == "mysql":
                    result = conn.execute(
                        text("SHOW CREATE TABLE :t"),
                        {"t": table_name},
                    )
                    row = result.fetchone()
                    if row:
                        return str(row[1])  # 第二列是 CREATE TABLE 语句

                # 通用 fallback: 用 inspector 构建
                return self._build_ddl_from_inspector(engine, table_name)

        except Exception as e:
            logger.warning(f"获取 DDL 失败，使用 inspector 构建: {e}")
            try:
                return self._build_ddl_from_inspector(engine, table_name)
            except Exception as e2:
                logger.error(f"构建 DDL 也失败: {e2}")
                return f"-- 无法获取 {table_name} 的 DDL: {e}"
        finally:
            if engine:
                engine.dispose()

    def get_table_sample(
        self, config: Dict[str, Any], table_name: str, limit: int = 20
    ) -> Dict[str, Any]:
        """
        获取远程表的采样数据。

        Args:
            config: 连接配置字典
            table_name: 表名
            limit: 采样行数

        Returns:
            {"columns": [{"name": str, "type": str, "comment": str,
                          "is_primary_key": bool, "is_foreign_key": bool}],
             "sample_data": List[List], "rows": int, "table_comment": str}
        """
        engine = None
        try:
            engine = self._create_engine(config)
            with engine.connect() as conn:
                inspector = inspect(conn)
                schema = inspector.default_schema_name
                target = self._table(table_name, schema)
                columns_info = inspector.get_columns(table_name, schema=schema)
                # 主外键约束按列名集合展开成逐列标记（供审核页删除字段保护）
                pk_columns = set(
                    (inspector.get_pk_constraint(table_name, schema=schema) or {}).get("constrained_columns") or []
                )
                fk_columns = set()
                for fk in inspector.get_foreign_keys(table_name, schema=schema) or []:
                    fk_columns.update(fk.get("constrained_columns") or [])
                columns = [
                    {
                        "name": col["name"],
                        "type": str(col["type"]),
                        "comment": col.get("comment") or "",
                        "is_primary_key": col["name"] in pk_columns,
                        "is_foreign_key": col["name"] in fk_columns,
                    }
                    for col in columns_info
                ]
                result = conn.execute(select(literal_column("*")).select_from(target).limit(limit))
                rows = result.fetchall()
                sample_data = []
                for row in rows:
                    sample_data.append([self._clean_value(v) for v in row])

                # 行数
                row_count = self._get_row_count(conn, target)
                table_comment = self._get_table_comment(inspector, table_name, schema)

            return {
                "columns": columns,
                "sample_data": sample_data,
                "rows": row_count,
                "table_comment": table_comment,
            }
        finally:
            if engine:
                engine.dispose()

    def _build_url(self, config: Dict[str, Any]) -> URL:
        """构建 SQLAlchemy 连接 URL"""
        db_type = config["db_type"]
        host = config.get("host", "localhost")
        port = config.get("port")
        database = config.get("database_name", "")
        username = config.get("username", "")
        password = config.get("password", "")

        if db_type == "postgresql":
            default_port = 5432
            driver = "postgresql+psycopg2"
        elif db_type == "mysql":
            default_port = 3306
            driver = "mysql+pymysql"
        else:
            raise ValueError(f"不支持的数据库类型: {db_type}")

        return URL.create(driver, username=username, password=password, host=host,
                          port=port or default_port, database=database)

    def _get_row_count(self, conn, target) -> int:
        """获取表的行数估算"""
        try:
            if conn.dialect.name == "postgresql":
                # 使用 pg_class 估算（快，不扫描全表）
                result = conn.execute(
                    text(
                        "SELECT c.reltuples::bigint FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE c.relname = :table_name AND n.nspname = :schema"
                    ),
                    {"table_name": target.name, "schema": target.schema},
                )
                row = result.fetchone()
                if row and row[0] is not None and row[0] >= 0:
                    return int(row[0])

            # fallback: COUNT(*)
            with conn.begin_nested():
                return conn.scalar(select(func.count()).select_from(target))
        except Exception:
            return -1

    def _build_ddl_from_inspector(self, engine, table_name: str) -> str:
        """用 SQLAlchemy inspector 构建 CREATE TABLE DDL"""
        inspector = inspect(engine)
        columns_info = inspector.get_columns(table_name)
        pk_info = inspector.get_pk_constraint(table_name)

        pk_columns = pk_info.get("constrained_columns", []) if pk_info else []

        lines = [f"CREATE TABLE {table_name} ("]
        col_lines = []
        for col in columns_info:
            col_def = f"  {col['name']} {col['type']}"
            if col.get("primary_key") or col["name"] in pk_columns:
                col_def += " PRIMARY KEY"
            if not col.get("nullable", True):
                col_def += " NOT NULL"
            col_lines.append(col_def)

        lines.append(",\n".join(col_lines))
        lines.append(");")
        return "\n".join(lines)

    @staticmethod
    def _clean_value(value) -> Any:
        """清洗值为 JSON 可序列化格式"""
        if value is None:
            return None
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value
