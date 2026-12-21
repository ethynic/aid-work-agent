"""腾讯文档知识库导入：凭据绑定 + 导入批次/批次项 + 租户级导入映射（数据库访问）

表：tdoc_credentials / tdoc_import_batches / tdoc_import_items / tdoc_imported_docs
（deploy/init-postgres.sql 知识库表段，增量见 db_update.yaml 2026-10-20 批次）

敏感字段 access_token/refresh_token 加密存储由调用方（credentials.py）完成，
本模块只做透明 CRUD，不接触明文语义。
"""

from typing import Any, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection
from src.db.knowledge_import import ImportBatches, ImportItems

# item 终态（调度器据此判断批次是否收敛）
ITEM_TERMINAL_STATUSES = ("succeeded", "failed", "skipped")


class TdocCredentialDB:
    """凭据绑定 CRUD（加密字段原样存取）"""

    @staticmethod
    def upsert(tenant_id: str, user_id: str, record: Dict[str, Any]) -> bool:
        """按 (tenant_id, user_id) UPSERT 凭据绑定。

        record 需含：client_id / access_token_enc / open_id，可选 refresh_token_enc
        及 OAuth 字段（auth_type / expires_at / refresh_expires_at / union_id / nick / scope）。
        未提供的 OAuth 字段重置为 personal 语义默认值（手工绑定覆盖 OAuth 绑定属预期）。
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO tdoc_credentials (
                    tenant_id, user_id, client_id, access_token_enc,
                    refresh_token_enc, open_id, auth_type,
                    expires_at, refresh_expires_at, union_id, nick, scope, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'active')
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                    client_id = EXCLUDED.client_id,
                    access_token_enc = EXCLUDED.access_token_enc,
                    refresh_token_enc = EXCLUDED.refresh_token_enc,
                    open_id = EXCLUDED.open_id,
                    auth_type = EXCLUDED.auth_type,
                    expires_at = EXCLUDED.expires_at,
                    refresh_expires_at = EXCLUDED.refresh_expires_at,
                    union_id = EXCLUDED.union_id,
                    nick = EXCLUDED.nick,
                    scope = EXCLUDED.scope,
                    status = 'active',
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    tenant_id,
                    user_id,
                    record["client_id"],
                    record["access_token_enc"],
                    record.get("refresh_token_enc"),
                    record["open_id"],
                    record.get("auth_type") or "personal",
                    record.get("expires_at"),
                    record.get("refresh_expires_at"),
                    record.get("union_id"),
                    record.get("nick"),
                    record.get("scope"),
                ),
            )
            conn.commit()
            return True

    @staticmethod
    def update_access_token(
        tenant_id: str, user_id: str, access_token_enc: str, expires_at: Any
    ) -> None:
        """刷新流程落新 access_token（refresh_token 沿用旧值，官方刷新不换新）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE tdoc_credentials
                SET access_token_enc = %s, expires_at = %s, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = %s AND user_id = %s
                """,
                (access_token_enc, expires_at, tenant_id, user_id),
            )
            conn.commit()


    @staticmethod
    def get(tenant_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tdoc_credentials WHERE tenant_id = %s AND user_id = %s",
                (tenant_id, user_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def delete(tenant_id: str, user_id: str) -> bool:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM tdoc_credentials WHERE tenant_id = %s AND user_id = %s",
                (tenant_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def mark_expired(tenant_id: str, user_id: str) -> None:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE tdoc_credentials SET status = 'expired', updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = %s AND user_id = %s
                """,
                (tenant_id, user_id),
            )
            conn.commit()


class TdocImportBatchDB(ImportBatches):
    """导入批次 CRUD"""

    source = "tdoc"

    @staticmethod
    def create(
        batch_id: str,
        tenant_id: str,
        user_id: str,
        items: List[Dict[str, Any]],
        error_message: str = "",
        keep_original: bool = False,
    ) -> str:
        """创建批次 + items（单事务）。items 每项含：
        tdoc_file_id / title / doc_type / status / last_modify_time / error_message。

        keep_original：批次级「同时保留 Word 原件」开关（tree 路径文档导出 DOCX
        作附件，每篇额外消耗 1 次导出配额）；sheet/pdf 文档本身即原文件，不受影响。

        skip_count 在创建时即落定（无变化跳过在预检阶段判定）；其余计数由
        _refresh_batch_progress 在执行期滚动更新。
        """
        skip_count = sum(1 for i in items if i["status"] == "skipped")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO tdoc_import_batches (
                    batch_id, tenant_id, user_id, status,
                    total_count, skip_count, error_message, keep_original
                ) VALUES (%s, %s, %s, 'queued', %s, %s, %s, %s)
                """,
                (batch_id, tenant_id, user_id, len(items), skip_count, error_message, keep_original),
            )
            for item in items:
                cursor.execute(
                    """
                    INSERT INTO tdoc_import_items (
                        batch_id, tenant_id, tdoc_file_id, title, doc_type,
                        status, last_modify_time, error_message
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        batch_id,
                        tenant_id,
                        item["tdoc_file_id"],
                        item.get("title"),
                        item.get("doc_type"),
                        item["status"],
                        item.get("last_modify_time"),
                        item.get("error_message"),
                    ),
                )
            conn.commit()
            logger.info(f"腾讯文档导入批次已创建 batch_id={batch_id} total={len(items)} skip={skip_count}")
            return batch_id

    @staticmethod
    def get(batch_id: str, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """tenant_id 传 None 供后台驱动按 batch_id 直查（调度器无租户上下文）；
        API 侧必须传 tenant_id 严格隔离。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            if tenant_id is None:
                cursor.execute(
                    "SELECT * FROM tdoc_import_batches WHERE batch_id = %s",
                    (batch_id,),
                )
            else:
                cursor.execute(
                    "SELECT * FROM tdoc_import_batches WHERE batch_id = %s AND tenant_id = %s",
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
                "SELECT COUNT(*) AS c FROM tdoc_import_batches WHERE tenant_id = %s",
                (tenant_id,),
            )
            total = int(cursor.fetchone()["c"])
            offset = (page - 1) * page_size
            cursor.execute(
                """
                SELECT * FROM tdoc_import_batches WHERE tenant_id = %s
                ORDER BY created_at DESC LIMIT %s OFFSET %s
                """,
                (tenant_id, page_size, offset),
            )
            return [dict(r) for r in cursor.fetchall()], total


class TdocImportItemDB(ImportItems):
    source = "tdoc"
    table = "tdoc_import_items"
    external_key = "tdoc_file_id"
    external_revision = "last_modify_time"

    @staticmethod
    def list_by_batch(batch_id: str) -> List[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tdoc_import_items WHERE batch_id = %s ORDER BY id ASC",
                (batch_id,),
            )
            return [dict(r) for r in cursor.fetchall()]


class TdocImportedDocDB:
    """租户级导入映射（覆盖更新/跳过判断的唯一依据）"""

    @staticmethod
    def get(tenant_id: str, tdoc_file_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tdoc_imported_docs WHERE tenant_id = %s AND tdoc_file_id = %s",
                (tenant_id, tdoc_file_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def get_all(tenant_id: str) -> Dict[str, Dict[str, Any]]:
        """租户全量映射（文件选择器标注 imported 状态用）。key = tdoc_file_id。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM tdoc_imported_docs WHERE tenant_id = %s",
                (tenant_id,),
            )
            return {r["tdoc_file_id"]: dict(r) for r in cursor.fetchall()}

    @staticmethod
    def list_document_ids(tenant_id: str) -> List[int]:
        """租户映射的全部 document_id（级联删除校验用）。"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT document_id FROM tdoc_imported_docs WHERE tenant_id = %s",
                (tenant_id,),
            )
            return [int(r["document_id"]) for r in cursor.fetchall()]
