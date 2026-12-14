"""知识库异步上传任务队列（数据库访问）

表：knowledge_ingest_tasks（deploy/init-postgres.sql 知识库表段，增量见
db_update.yaml 2026-12-11 批次）。

设计动机（诺度 2026-12-11 事故，excel-large-upload-memory-audit.md P1）：
万行级 Excel 同步上传耗时 30+ 分钟必超 nginx 超时，用户重试导致重复入库
重复计费。上传接口改为秒回入队，后台容器按并发闸门逐个处理；同租户同
内容 hash 的任务在队/在处理/已存在 active 文档时拒绝重复入队。

执行中按轮次续租，文档、费用和任务结果同事务提交。过期执行不再允许写回。
"""

from typing import Any, Dict, List, Optional

from loguru import logger

from src.db.database import get_db_connection
from src.db.knowledge_import import ImportLease

# 任务终态
TASK_TERMINAL_STATUSES = ("succeeded", "failed")

# 处理中（非终态、占并发槽位）
TASK_ACTIVE_STATUSES = ("pending", "processing")


class DuplicateUpload(Exception):
    def __init__(self, existing):
        super().__init__("重复上传")
        self.existing = existing


class KnowledgeIngestTaskDB(ImportLease):
    """knowledge_ingest_tasks CRUD 与队列操作"""

    table = "knowledge_ingest_tasks"
    running = "processing"

    @classmethod
    def lease_seconds(cls):
        from src.config.settings import settings
        return settings.knowledge_ingest.stale_processing_minutes * 60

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
            # 同租户同内容串行受理。先看活动任务再查文档，二者转换在同一入库事务内。
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s),hashtext(%s))",
                           (tenant_id, content_hash))
            cursor.execute("""SELECT id, file_filename FROM knowledge_ingest_tasks
                WHERE tenant_id=%s AND content_hash=%s AND status=ANY(%s) LIMIT 1""",
                (tenant_id, content_hash, list(TASK_ACTIVE_STATUSES)))
            active = cursor.fetchone()
            if active:
                raise DuplicateUpload(active)
            cursor.execute("""SELECT id AS doc_id FROM documents
                WHERE tenant_id=%s AND upload_content_hash=%s AND status='active' LIMIT 1""",
                (tenant_id, content_hash))
            doc = cursor.fetchone()
            if doc:
                raise DuplicateUpload(doc)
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

    @classmethod
    def claim_next(cls, slots: int = 1) -> List[Dict[str, Any]]:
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
                        claim_version=claim_version+1, lease_until=clock_timestamp()+make_interval(secs=>%s),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    RETURNING id, task_uuid, tenant_id, user_id, file_path,
                              file_filename, content_hash, source_type,
                              sub_category, status, started_at, claim_version
                    """,
                    (cls.lease_seconds(), row["id"]),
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

    @classmethod
    def mark_succeeded(cls, item, cur, doc_id):
        row = cls._finish(item, cur, "status='succeeded',doc_id=%s,finished_at=now()", (doc_id,))
        if not row:
            raise RuntimeError("上传执行权已失效")
        cur.execute("UPDATE documents SET upload_content_hash=%s WHERE id=%s AND tenant_id=%s",
                    (row["content_hash"], doc_id, row["tenant_id"]))
        if not cur.rowcount:
            raise RuntimeError("上传文档与租户不匹配")

    @classmethod
    def mark_failed(cls, item, error: str, error_code: Optional[str] = None) -> None:
        with get_db_connection() as conn:
            cls._finish(item, conn.cursor(), "status='failed',error=%s,error_code=%s,finished_at=now()",
                        (error[:2000], error_code))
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
                  AND COALESCE(lease_until, started_at + (%s || ' minutes')::interval) <= clock_timestamp()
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
                  AND NOT EXISTS (SELECT 1 FROM documents d
                      WHERE d.tenant_id=knowledge_ingest_tasks.tenant_id
                        AND d.file_path=knowledge_ingest_tasks.file_path)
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
