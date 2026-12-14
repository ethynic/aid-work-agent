"""乐享知识库导入：租户级凭据 + 导入批次/批次项 + 租户级导入映射（数据库访问）

表：lxkb_credentials / lxkb_import_batches / lxkb_import_items / lxkb_imported_docs
（deploy/init-postgres.sql 知识库表段，增量见 db_update.yaml 2026-12-04 批次）

与腾讯文档导入（tdoc_import.py）的差异：
- 凭据为租户级（tenant_id 唯一，AppKey/AppSecret 由租户管理员上传），无用户维度
- 变更检测用 entry updated_at（ISO 字符串 TEXT 原样存比对），非 last_modify_time 整数

敏感字段 app_secret_enc 加密存储由调用方（credentials.py）完成，
本模块只做透明 CRUD，不接触明文语义。
"""

from typing import Any, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection
from src.db.knowledge_import import ImportBatches, ImportItems

# item 终态（调度器据此判断批次是否收敛，与 tdoc 调度器共用语义）
LXKB_ITEM_TERMINAL_STATUSES = ("succeeded", "failed", "skipped")


class LxkbCredentialDB:
    """租户级凭据 CRUD（加密字段原样存取）"""

    @staticmethod
    def upsert(tenant_id: str, record: Dict[str, Any]) -> bool:
        """按 tenant_id UPSERT 凭据。record 需含 app_key / app_secret_enc。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO lxkb_credentials (
                    tenant_id, app_key, app_secret_enc, status
                ) VALUES (%s, %s, %s, 'active')
                ON CONFLICT (tenant_id) DO UPDATE SET
                    app_key = EXCLUDED.app_key,
                    app_secret_enc = EXCLUDED.app_secret_enc,
                    status = 'active',
                    updated_at = CURRENT_TIMESTAMP
                """,
                (tenant_id, record["app_key"], record["app_secret_enc"]),
            )
            conn.commit()
            return True

    @staticmethod
    def get(tenant_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lxkb_credentials WHERE tenant_id = %s",
                (tenant_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def delete(tenant_id: str) -> bool:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM lxkb_credentials WHERE tenant_id = %s",
                (tenant_id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def mark_expired(tenant_id: str) -> None:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE lxkb_credentials SET status = 'expired', updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = %s
                """,
                (tenant_id,),
            )
            conn.commit()


class LxkbImportBatchDB(ImportBatches):
    """导入批次 CRUD（方法面与 TdocImportBatchDB 对齐，供调度器注入复用）"""

    source = "lxkb"

    @staticmethod
    def create(
        batch_id: str,
        tenant_id: str,
        user_id: str,
        items: List[Dict[str, Any]],
        error_message: str = "",
    ) -> str:
        """创建批次 + items（单事务）。items 每项含：
        lxkb_entry_id / title / entry_type / status / updated_at / error_message。"""
        skip_count = sum(1 for i in items if i["status"] == "skipped")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO lxkb_import_batches (
                    batch_id, tenant_id, user_id, status,
                    total_count, skip_count, error_message
                ) VALUES (%s, %s, %s, 'queued', %s, %s, %s)
                """,
                (batch_id, tenant_id, user_id, len(items), skip_count, error_message),
            )
            for item in items:
                cursor.execute(
                    """
                    INSERT INTO lxkb_import_items (
                        batch_id, tenant_id, lxkb_entry_id, title, entry_type,
                        status, entry_updated_at, error_message
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        batch_id,
                        tenant_id,
                        item["lxkb_entry_id"],
                        item.get("title"),
                        item.get("entry_type"),
                        item["status"],
                        item.get("updated_at"),
                        item.get("error_message"),
                    ),
                )
            conn.commit()
            logger.info(f"乐享知识库导入批次已创建 batch_id={batch_id} total={len(items)} skip={skip_count}")
            return batch_id

    @staticmethod
    def get(batch_id: str, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """tenant_id 传 None 供后台驱动按 batch_id 直查（调度器无租户上下文）；
        API 侧必须传 tenant_id 严格隔离。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            if tenant_id is None:
                cursor.execute(
                    "SELECT * FROM lxkb_import_batches WHERE batch_id = %s",
                    (batch_id,),
                )
            else:
                cursor.execute(
                    "SELECT * FROM lxkb_import_batches WHERE batch_id = %s AND tenant_id = %s",
                    (batch_id, tenant_id),
                )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def list_by_tenant(
        tenant_id: str, page: int = 1, page_size: int = 20
    ) -> tuple[List[Dict[str, Any]], int]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS c FROM lxkb_import_batches WHERE tenant_id = %s",
                (tenant_id,),
            )
            total = int(cursor.fetchone()["c"])
            offset = (page - 1) * page_size
            cursor.execute(
                """
                SELECT * FROM lxkb_import_batches WHERE tenant_id = %s
                ORDER BY created_at DESC LIMIT %s OFFSET %s
                """,
                (tenant_id, page_size, offset),
            )
            return [dict(r) for r in cursor.fetchall()], total


class LxkbImportItemDB(ImportItems):
    source = "lxkb"
    table = "lxkb_import_items"
    external_key = "lxkb_entry_id"
    external_revision = "entry_updated_at"

    @staticmethod
    def list_by_batch(batch_id: str) -> List[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lxkb_import_items WHERE batch_id = %s ORDER BY id ASC",
                (batch_id,),
            )
            return [dict(r) for r in cursor.fetchall()]


class LxkbImportedDocDB:
    """租户级导入映射（覆盖更新/跳过判断的唯一依据）"""

    @staticmethod
    def get(tenant_id: str, lxkb_entry_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lxkb_imported_docs WHERE tenant_id = %s AND lxkb_entry_id = %s",
                (tenant_id, lxkb_entry_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def get_all(tenant_id: str) -> Dict[str, Dict[str, Any]]:
        """租户全量映射（树浏览标注 imported 状态用）。key = lxkb_entry_id。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM lxkb_imported_docs WHERE tenant_id = %s",
                (tenant_id,),
            )
            return {r["lxkb_entry_id"]: dict(r) for r in cursor.fetchall()}

    @staticmethod
    def list_document_ids(tenant_id: str) -> List[int]:
        """租户映射的全部 document_id（级联删除校验用）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT document_id FROM lxkb_imported_docs WHERE tenant_id = %s",
                (tenant_id,),
            )
            return [int(r["document_id"]) for r in cursor.fetchall()]
