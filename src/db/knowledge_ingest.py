"""知识库异步上传任务队列（数据库访问）

表：knowledge_ingest_tasks（deploy/init-postgres.sql 知识库表段，增量见
db_update.yaml 2026-12-11 批次）。

设计动机（诺度 2026-12-11 事故，excel-large-upload-memory-audit.md P1）：
万行级 Excel 同步上传耗时 30+ 分钟必超 nginx 超时，用户重试导致重复入库
重复计费。上传接口改为秒回入队，后台容器按并发闸门逐个处理；同租户同
内容 hash 的任务在队/在处理/已存在 active 文档时拒绝重复入队。

DB 队列是唯一事实源：processing 卡死（进程崩溃）由 reset_stale 按
started_at 超时回收重跑（文件级幂等：重跑会重新解析入库，产生新 doc，
旧半成品不落库因为事务未提交——upload_document 的落库是单事务）。
"""

from typing import Any, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection

# 任务终态
TASK_TERMINAL_STATUSES = ("succeeded", "failed")

# 处理中（非终态、占并发槽位）
TASK_ACTIVE_STATUSES = ("pending", "processing")


class KnowledgeIngestTaskDB:
    """knowledge_ingest_tasks CRUD 与队列操作"""

    @staticmethod
    def create(
        tenant_id: str,
        user_id: Optional[str],
        file_path: str,
        file_filename: str,
        content_hash: str,
        source_type: Optional[str] = None,
        sub_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """入队一条 pending 任务，返回任务行"""
        import uuid as _uuid

        with get_db_connection() as conn:
            cursor = conn.cursor()
            task_uuid = f"kit_{_uuid.uuid4().hex[:12]}"
            cursor.execute(
                """
                INSERT INTO knowledge_ingest_tasks (
                    task_uuid, tenant_id, user_id, file_path, file_filename,
                    content_hash, source_type, sub_category, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                RETURNING id, task_uuid, tenant_id, user_id, file_path,
                          file_filename, content_hash, source_type,
                          sub_category, status, created_at
                """,
                (task_uuid, tenant_id, user_id, file_path, file_filename,
                 content_hash, source_type, sub_category),
            )
            row = cursor.fetchone()
            conn.commit()
            return row

    @staticmethod
    def find_active_duplicate(tenant_id: str, content_hash: str) -> Optional[Dict[str, Any]]:
        """同租户同内容 hash 且仍在队/在处理的任务（入队判重）"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, task_uuid, file_filename, status, created_at
                FROM knowledge_ingest_tasks
                WHERE tenant_id = %s AND content_hash = %s AND status = ANY(%s)
                ORDER BY id DESC LIMIT 1
                """,
                (tenant_id, content_hash, list(TASK_ACTIVE_STATUSES)),
            )
            return cursor.fetchone()

    @staticmethod
    def find_succeeded_active_doc(tenant_id: str, content_hash: str) -> Optional[Dict[str, Any]]:
        """同租户同内容 hash 已成功且关联文档仍 active（入队判重）"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT t.id, t.task_uuid, t.file_filename, t.doc_id, d.status AS doc_status
                FROM knowledge_ingest_tasks t
                JOIN documents d ON d.id = t.doc_id
                WHERE t.tenant_id = %s AND t.content_hash = %s
                  AND t.status = 'succeeded' AND d.status = 'active'
                ORDER BY t.id DESC LIMIT 1
                """,
                (tenant_id, content_hash),
            )
            return cursor.fetchone()

    @staticmethod
    def claim_next(slots: int = 1) -> List[Dict[str, Any]]:
        """领取 pending 任务置 processing（FOR UPDATE SKIP LOCKED 防多副本/多轮并发抢同一行）"""
        if slots <= 0:
            return []
        claimed: List[Dict[str, Any]] = []
        with get_db_connection() as conn:
            cursor = conn.cursor()
            for _ in range(slots):
                cursor.execute(
                    """
                    SELECT id, task_uuid, tenant_id, user_id, file_path,
                           file_filename, content_hash, source_type, sub_category
                    FROM knowledge_ingest_tasks
                    WHERE status = 'pending'
                    ORDER BY id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                    """
                )
                row = cursor.fetchone()
                if not row:
                    break
                cursor.execute(
                    """
                    UPDATE knowledge_ingest_tasks
                    SET status = 'processing', started_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    RETURNING id, task_uuid, tenant_id, user_id, file_path,
                              file_filename, content_hash, source_type,
                              sub_category, status, started_at
                    """,
                    (row["id"],),
                )
                claimed.append(cursor.fetchone())
            conn.commit()
        return claimed

    @staticmethod
    def count_processing() -> int:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS n FROM knowledge_ingest_tasks WHERE status = 'processing'"
            )
            return int(cursor.fetchone()["n"])

    @staticmethod
    def mark_succeeded(task_id: int, doc_id: int) -> None:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE knowledge_ingest_tasks
                SET status = 'succeeded', doc_id = %s,
                    finished_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (doc_id, task_id),
            )
            conn.commit()

    @staticmethod
    def mark_failed(task_id: int, error: str, error_code: Optional[str] = None) -> None:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE knowledge_ingest_tasks
                SET status = 'failed', error = %s, error_code = %s,
                    finished_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (error[:2000], error_code, task_id),
            )
            conn.commit()

    @staticmethod
    def reset_stale(stale_minutes: int) -> int:
        """processing 超时回收（进程崩溃残留）置回 pending；返回回收条数"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE knowledge_ingest_tasks
                SET status = 'pending', started_at = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE status = 'processing'
                  AND started_at < CURRENT_TIMESTAMP - (%s || ' minutes')::interval
                """,
                (str(int(stale_minutes)),),
            )
            count = cursor.rowcount
            conn.commit()
            if count:
                logger.warning(f"后端日志：知识库上传任务超时回收 {count} 条（stale={stale_minutes}min）")
            return count

    @staticmethod
    def list_recent(tenant_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        """最近任务列表（前端轮询排队/处理状态）"""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT task_uuid, file_filename, status, error, error_code,
                       doc_id, created_at, finished_at
                FROM knowledge_ingest_tasks
                WHERE tenant_id = %s
                ORDER BY id DESC
                LIMIT %s
                """,
                (tenant_id, limit),
            )
            return cursor.fetchall()

    @staticmethod
    def cleanup_expired(days: int) -> List[str]:
        """清理超过保留期的终态任务；返回失败任务残留文件路径（成功任务的
        file_path 被 documents.file_path 引用，绝不能删）。由调度器 unlink 文件。"""
        file_paths: List[str] = []
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT file_path FROM knowledge_ingest_tasks
                WHERE status = 'failed'
                  AND finished_at < CURRENT_TIMESTAMP - (%s || ' days')::interval
                """
                ,
                (str(int(days)),),
            )
            file_paths = [r["file_path"] for r in cursor.fetchall()]
            cursor.execute(
                """
                DELETE FROM knowledge_ingest_tasks
                WHERE status = ANY(%s)
                  AND finished_at < CURRENT_TIMESTAMP - (%s || ' days')::interval
                """,
                (list(TASK_TERMINAL_STATUSES), str(int(days))),
            )
            conn.commit()
        return file_paths
