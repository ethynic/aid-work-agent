"""
知识库异步上传调度器单测（P1，excel-large-upload-memory-audit.md）

- 任务成功/失败/异常三分支状态回写
- 并发闸门：processing 占满时不领取新任务
- 每轮执行超时回收（reset_stale）
- 入队判重（api 层 _enqueue_upload_task）
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

pytestmark = pytest.mark.unit

from src.knowledge.ingest_scheduler import KnowledgeIngestScheduler


def _make_mock_task_db():
    db = MagicMock()
    db.reset_stale.return_value = 0
    db.count_processing.return_value = 0
    db.claim_next.return_value = []
    db.cleanup_expired.return_value = []
    db.mark_succeeded = MagicMock()
    db.mark_failed = MagicMock()
    return db


def _make_task_item(task_id=1, task_uuid="kit_abc", tenant_id="t1", user_id="42"):
    return {
        "id": task_id,
        "task_uuid": task_uuid,
        "tenant_id": tenant_id,
        "user_id": user_id,
        "file_path": "/tmp/fake.xlsx",
        "file_filename": "大表.xlsx",
        "content_hash": "h" * 32,
        "source_type": "file",
        "sub_category": None,
        "status": "processing",
    }


class TestProcessTask:
    """任务处理三分支状态回写"""

    @pytest.mark.asyncio
    async def test_success_marks_succeeded_with_doc_id(self):
        db = _make_mock_task_db()
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)
        item = _make_task_item()

        with patch("src.knowledge.service.knowledge_service.upload_document",
                   new=AsyncMock(return_value={"success": True, "document_id": 36, "total_chunks": 10})):
            await scheduler._process_task(item)

        db.mark_succeeded.assert_called_once_with(1, 36)
        db.mark_failed.assert_not_called()

    @pytest.mark.asyncio
    async def test_failure_dict_marks_failed_with_error_code(self):
        db = _make_mock_task_db()
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)
        item = _make_task_item()

        with patch("src.knowledge.service.knowledge_service.upload_document",
                   new=AsyncMock(return_value={"success": False, "error_code": "document_too_large",
                                               "error": "文档内容过大"})):
            await scheduler._process_task(item)

        db.mark_failed.assert_called_once_with(1, "文档内容过大", "document_too_large")
        db.mark_succeeded.assert_not_called()

    @pytest.mark.asyncio
    async def test_exception_marks_failed_internal_error(self):
        db = _make_mock_task_db()
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)
        item = _make_task_item()

        with patch("src.knowledge.service.knowledge_service.upload_document",
                   new=AsyncMock(side_effect=RuntimeError("boom"))):
            await scheduler._process_task(item)

        db.mark_failed.assert_called_once()
        args = db.mark_failed.call_args.args
        assert args[0] == 1
        assert "boom" in args[1]
        assert args[2] == "internal_error"

    @pytest.mark.asyncio
    async def test_user_id_converted_to_int(self):
        db = _make_mock_task_db()
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)
        item = _make_task_item(user_id="42")

        mock_upload = AsyncMock(return_value={"success": True, "document_id": 1, "total_chunks": 1})
        with patch("src.knowledge.service.knowledge_service.upload_document", new=mock_upload):
            await scheduler._process_task(item)

        assert mock_upload.call_args.kwargs["user_id"] == 42


class TestScanRoundGate:
    """并发闸门与回收"""

    @pytest.mark.asyncio
    async def test_no_claim_when_concurrency_full(self):
        db = _make_mock_task_db()
        db.count_processing.return_value = 1  # 并发 1 已占满
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)

        with patch("src.config.settings.settings") as mock_settings:
            mock_settings.knowledge_ingest.concurrency = 1
            mock_settings.knowledge_ingest.stale_processing_minutes = 90
            mock_settings.knowledge_ingest.task_retention_days = 7
            await scheduler._scan_round()

        db.claim_next.assert_not_called()
        db.reset_stale.assert_called_once_with(90)

    @pytest.mark.asyncio
    async def test_claims_free_slots_and_processes(self):
        db = _make_mock_task_db()
        db.count_processing.return_value = 0
        db.claim_next.return_value = [_make_task_item(task_id=7, task_uuid="kit_7")]
        scheduler = KnowledgeIngestScheduler(redis=MagicMock(), task_db=db)

        with patch("src.config.settings.settings") as mock_settings, \
             patch("src.knowledge.service.knowledge_service.upload_document",
                   new=AsyncMock(return_value={"success": True, "document_id": 9, "total_chunks": 1})):
            mock_settings.knowledge_ingest.concurrency = 2
            mock_settings.knowledge_ingest.stale_processing_minutes = 90
            mock_settings.knowledge_ingest.task_retention_days = 7
            await scheduler._scan_round()
            # 等待 in-flight 协程完成
            if scheduler._inflight:
                import asyncio
                await asyncio.gather(*list(scheduler._inflight), return_exceptions=True)

        db.claim_next.assert_called_once_with(2)
        db.mark_succeeded.assert_called_once_with(7, 9)


class TestEnqueueDedup:
    """API 层入队判重（_enqueue_upload_task）"""

    @pytest.mark.asyncio
    async def test_rejects_active_duplicate(self, tmp_path):
        from src.knowledge import api as kb_api

        f = tmp_path / "大表.xlsx"
        f.write_bytes(b"data")
        dup = {"id": 5, "task_uuid": "kit_dup", "file_filename": "大表.xlsx", "status": "processing"}

        with patch.object(kb_api.KnowledgeIngestTaskDB, "find_active_duplicate", return_value=dup), \
             patch.object(kb_api.KnowledgeIngestTaskDB, "create") as mock_create:
            task, err = kb_api._enqueue_upload_task(
                tenant_id="t1", user_id="u1", file_path=f, file_filename="大表.xlsx",
                source_type="file", sub_category=None)

        assert task is None
        assert err[0] == 409
        assert err[1] == "document_ingest_in_progress"
        mock_create.assert_not_called()

    @pytest.mark.asyncio
    async def test_rejects_existing_active_doc(self, tmp_path):
        from src.knowledge import api as kb_api

        f = tmp_path / "大表.xlsx"
        f.write_bytes(b"data")
        dup_doc = {"id": 3, "task_uuid": "kit_done", "file_filename": "大表.xlsx",
                   "doc_id": 36, "doc_status": "active"}

        with patch.object(kb_api.KnowledgeIngestTaskDB, "find_active_duplicate", return_value=None), \
             patch.object(kb_api.KnowledgeIngestTaskDB, "find_succeeded_active_doc", return_value=dup_doc), \
             patch.object(kb_api.KnowledgeIngestTaskDB, "create") as mock_create:
            task, err = kb_api._enqueue_upload_task(
                tenant_id="t1", user_id="u1", file_path=f, file_filename="大表.xlsx",
                source_type="file", sub_category=None)

        assert task is None
        assert err[0] == 409
        assert err[1] == "document_duplicate_exists"
        mock_create.assert_not_called()

    @pytest.mark.asyncio
    async def test_enqueue_ok_content_hash_is_md5(self, tmp_path):
        import hashlib
        from src.knowledge import api as kb_api

        f = tmp_path / "大表.xlsx"
        f.write_bytes(b"unique-content")
        created = {"task_uuid": "kit_new", "file_filename": "大表.xlsx"}

        with patch.object(kb_api.KnowledgeIngestTaskDB, "find_active_duplicate", return_value=None), \
             patch.object(kb_api.KnowledgeIngestTaskDB, "find_succeeded_active_doc", return_value=None), \
             patch.object(kb_api.KnowledgeIngestTaskDB, "create", return_value=created) as mock_create:
            task, err = kb_api._enqueue_upload_task(
                tenant_id="t1", user_id="u1", file_path=f, file_filename="大表.xlsx",
                source_type="file", sub_category=None)

        assert err is None
        assert task == created
        assert mock_create.call_args.kwargs["content_hash"] == \
            hashlib.md5(b"unique-content").hexdigest()
