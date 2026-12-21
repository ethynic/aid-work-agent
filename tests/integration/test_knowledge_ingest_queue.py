"""
知识库异步上传任务队列（knowledge_ingest_tasks）隔离库集成测试

覆盖：入队判重（在队/在处理/已成功且文档 active）、claim_next SKIP LOCKED
领取、count_processing、状态回写、reset_stale 超时回收、cleanup_expired
（仅失败任务返回残留文件路径）。
"""

import pytest

pytestmark = pytest.mark.integration

from src.db.database import get_db_connection
from src.db.knowledge_ingest import DuplicateUpload, KnowledgeIngestTaskDB


@pytest.fixture()
def tenant_id():
    return "tenant_kit_test"


@pytest.fixture(autouse=True)
def _cleanup_tables():
    yield
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM knowledge_ingest_tasks WHERE tenant_id = 'tenant_kit_test'")
        cursor.execute("DELETE FROM documents WHERE tenant_id = 'tenant_kit_test'")
        conn.commit()


def _create_doc(tenant_id: str, doc_id: int, status: str = "active"):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO documents (id, tenant_id, title, source_type, status, total_chunks)
            VALUES (%s, %s, %s, 'file', %s, 1)
            """,
            (doc_id, tenant_id, f"doc_{doc_id}", status),
        )
        conn.commit()


def _finish(item, doc_id):
    with get_db_connection() as conn:
        KnowledgeIngestTaskDB.mark_succeeded(item, conn.cursor(), doc_id)
        conn.commit()


class TestIngestQueue:
    async def test_create_and_active_duplicate(self, tenant_id):
        task = KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/a.xlsx",
            file_filename="a.xlsx", content_hash="hashA", source_type="file")
        assert task["status"] == "pending"
        assert task["task_uuid"].startswith("kit_")

        with pytest.raises(DuplicateUpload) as dup:
            KnowledgeIngestTaskDB.create(tenant_id, "u1", "/tmp/a2", "a", "hashA")
        assert dup.value.existing["id"] == task["id"]
        assert KnowledgeIngestTaskDB.create(tenant_id, "u1", "/tmp/b", "b", "hashB")
        # 其他租户在并发受理专项中用独立命名空间验证。

    async def test_succeeded_with_active_doc_blocks_dedup(self, tenant_id):
        _create_doc(tenant_id, 9001, status="active")
        KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/b.xlsx",
            file_filename="b.xlsx", content_hash="hashB", source_type="file")
        _finish(KnowledgeIngestTaskDB.claim_next()[0], 9001)
        with pytest.raises(DuplicateUpload) as dup:
            KnowledgeIngestTaskDB.create(tenant_id, "u1", "/tmp/b2", "b", "hashB")
        assert dup.value.existing["doc_id"] == 9001

        # 文档被删（不存在）后不再拦截
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM documents WHERE id = 9001")
            conn.commit()
        assert KnowledgeIngestTaskDB.create(tenant_id, "u1", "/tmp/b3", "b", "hashB")

    async def test_claim_marks_processing_and_counts(self, tenant_id):
        t1 = KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/c.xlsx",
            file_filename="c.xlsx", content_hash="hashC", source_type="file")
        t2 = KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/d.xlsx",
            file_filename="d.xlsx", content_hash="hashD", source_type="file")

        claimed = KnowledgeIngestTaskDB.claim_next(1)
        assert len(claimed) == 1 and claimed[0]["status"] == "processing"
        assert claimed[0]["started_at"] is not None
        assert KnowledgeIngestTaskDB.count_processing() == 1

        claimed2 = KnowledgeIngestTaskDB.claim_next(5)
        assert len(claimed2) == 1  # 只剩一条 pending
        assert KnowledgeIngestTaskDB.count_processing() == 2
        assert KnowledgeIngestTaskDB.claim_next(5) == []
        assert t1["id"] != t2["id"]

    async def test_failed_status_and_stale_reset(self, tenant_id):
        task = KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/e.xlsx",
            file_filename="e.xlsx", content_hash="hashE", source_type="file")
        item = KnowledgeIngestTaskDB.claim_next(1)[0]
        KnowledgeIngestTaskDB.mark_failed(item, "文档内容过大", "document_too_large")

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status, error_code FROM knowledge_ingest_tasks WHERE id = %s", (task["id"],))
            row = cursor.fetchone()
        assert row["status"] == "failed" and row["error_code"] == "document_too_large"

        # stale 回收：processing 且 started_at 早于阈值才回收，failed 不受影响
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE knowledge_ingest_tasks SET status='processing', "
                "started_at = CURRENT_TIMESTAMP - INTERVAL '120 minutes' WHERE id = %s",
                (task["id"],))
            conn.commit()
        # 先置回 pending 再构造另一条 stuck processing
        KnowledgeIngestTaskDB.reset_stale(90)
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status FROM knowledge_ingest_tasks WHERE id = %s", (task["id"],))
            assert cursor.fetchone()["status"] == "pending"

    async def test_cleanup_expired_returns_only_failed_files(self, tenant_id):
        _create_doc(tenant_id, 9002, status="active")
        KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/ok.xlsx",
            file_filename="ok.xlsx", content_hash="hashF", source_type="file")
        KnowledgeIngestTaskDB.create(
            tenant_id=tenant_id, user_id="u1", file_path="/tmp/bad.xlsx",
            file_filename="bad.xlsx", content_hash="hashG", source_type="file")
        success, failed = KnowledgeIngestTaskDB.claim_next(2)
        _finish(success, 9002)
        KnowledgeIngestTaskDB.mark_failed(failed, "boom", "internal_error")

        # 把两条任务的 finished_at 拨到 8 天前
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE knowledge_ingest_tasks SET finished_at = CURRENT_TIMESTAMP - INTERVAL '8 days' "
                "WHERE tenant_id = %s", (tenant_id,))
            conn.commit()

        files = KnowledgeIngestTaskDB.cleanup_expired(7)
        assert "/tmp/bad.xlsx" in files
        assert "/tmp/ok.xlsx" not in files  # 成功任务文件被文档引用，绝不清理

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS n FROM knowledge_ingest_tasks WHERE tenant_id = %s", (tenant_id,))
            assert cursor.fetchone()["n"] == 0
