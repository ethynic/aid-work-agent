"""真实 PostgreSQL 导入故障窗口。用数据库时钟推进租约，不依赖墙钟等待。"""
import runpy
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from threading import Barrier
from uuid import uuid4

import pytest

from src.db.database import _load_db_update_blocks, get_db_connection
from src.db.models import ChatRecordDB
from src.knowledge.ingest_scheduler import KnowledgeIngestScheduler
from src.db.knowledge_ingest import KnowledgeIngestTaskDB as Files
from src.db.lxkb_import import LxkbImportBatchDB, LxkbImportItemDB
from src.db.tdoc_import import TdocImportBatchDB, TdocImportItemDB
from src.knowledge.api import _enqueue_upload_task
from src.knowledge.service import knowledge_service
from src.services.tencent_docs.import_scheduler import TdocImportScheduler

pytestmark = [pytest.mark.integration, pytest.mark.db]
SOURCES = [
    ("tdoc", TdocImportBatchDB, TdocImportItemDB, "tdoc_file_id"),
    ("lxkb", LxkbImportBatchDB, LxkbImportItemDB, "lxkb_entry_id"),
]


def sql(stmt, *args):
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(stmt, args)
        rows = cur.fetchall() if cur.description else []
        conn.commit()
        return rows


@pytest.fixture
def tenant(monkeypatch):
    # 根 conftest 把向量模块换成了空实现，这里实际写入 pgvector 并检验事务回滚。
    vector = runpy.run_path(str(Path(__file__).parents[2] / "src/knowledge/vector_db/vector_db.py"))
    monkeypatch.setattr("src.knowledge.service.get_vector_db", vector["get_vector_db"])
    tid = "test_import_" + uuid4().hex
    sql("INSERT INTO tenants (tenant_id, credit_balance) VALUES (%s,100)", tid)
    yield tid
    sql("DELETE FROM chunks_vec WHERE chunk_id IN (SELECT c.id FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE tenant_id=%s)", tid)
    sql("DELETE FROM chunks WHERE doc_id IN (SELECT id FROM documents WHERE tenant_id=%s)", tid)
    for table in ["knowledge_ingest_tasks", "tdoc_import_items", "tdoc_import_batches",
                  "lxkb_import_items", "lxkb_import_batches", "tdoc_imported_docs",
                  "lxkb_imported_docs", "documents", "chat_records", "tenants"]:
        sql(f"DELETE FROM {table} WHERE tenant_id=%s", tid)


def persist(tenant, repo, item):
    return knowledge_service._persist_document_sync(
        tenant_id=tenant, user_id=None, source_type="file", sub_category=None,
        file_filename="test.txt", file_path=item.get("file_path", "/tmp/test.txt"),
        chunks=[dict(index=0, text="proof", tokens=1)], embeddings=[[0.01] * 1024],
        raw_text="proof", metadata={}, summary="", embedding_tokens=100000,
        on_persist=partial(repo.mark_succeeded, item),
    )


def test_upload_one_acceptance_per_tenant_and_retention_independent_of_task_history(tenant, tmp_path):
    start = Barrier(2)

    def enqueue(n):
        p = tmp_path / str(n)
        p.write_bytes(b"same file")
        start.wait(timeout=10)
        return _enqueue_upload_task(tenant, None, p, "test.txt", "file", None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(enqueue, range(2)))
    assert [err[1] for _, err in results if err] == ["document_ingest_in_progress"]
    old = Files.claim_next()[0]
    sql("UPDATE knowledge_ingest_tasks SET lease_until=now() WHERE id=%s", old["id"])
    Files.reset_stale(90)
    current = Files.claim_next()[0]
    assert current["claim_version"] > old["claim_version"]
    with pytest.raises(RuntimeError, match="执行权"):
        persist(tenant, Files, old)
    doc_id = persist(tenant, Files, current)
    Files.mark_failed(old, "late")
    assert Files.list_recent(tenant)[0]["status"] == "succeeded"
    assert len(sql("SELECT * FROM documents WHERE tenant_id=%s", tenant)) == 1
    assert len(sql("SELECT * FROM chat_records WHERE tenant_id=%s", tenant)) == 1
    Files.cleanup_expired(0)
    assert not Files.list_recent(tenant)
    args = (None, tmp_path / "0", "test.txt", "file", None)
    assert _enqueue_upload_task(tenant, *args)[1][1] == "document_duplicate_exists"
    assert _enqueue_upload_task(tenant + "_other", *args)[0]
    sql("DELETE FROM knowledge_ingest_tasks WHERE tenant_id=%s", tenant + "_other")
    sql("DELETE FROM chunks_vec WHERE chunk_id IN (SELECT id FROM chunks WHERE doc_id=%s)", doc_id)
    sql("DELETE FROM chunks WHERE doc_id=%s", doc_id)
    sql("DELETE FROM documents WHERE id=%s", doc_id)
    assert _enqueue_upload_task(tenant, *args)[0]
    Files.mark_failed(Files.claim_next()[0], "parse failure")
    assert _enqueue_upload_task(tenant, *args)[0]


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
@pytest.mark.asyncio
async def test_reclaimed_waiter_never_starts_external_work(tenant, source, batches, items, key, monkeypatch):
    """占槽期间另一驱动已接管排队项，不能再用旧轮次启动导出。"""
    monkeypatch.setattr("src.services.tencent_docs.import_scheduler.ITEM_CONCURRENCY", 1)
    batch = uuid4().hex
    batches.create(batch, tenant, "u", [{key: doc, "status": "pending"} for doc in ("a", "b")])
    started = []

    async def execute(item):
        started.append(item["id"])
        if len(started) == 1:
            sql(f"UPDATE {source}_import_items SET lease_until=now() WHERE batch_id=%s AND id<>%s",
                batch, item["id"])
            current, = items.claim_due()
            assert current["claim_version"] == 2

    scheduler = TdocImportScheduler(redis=Mock(), batch_db=batches, item_db=items, execute_item=execute)
    await scheduler._scan_round()
    assert len(started) == 1


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
def test_import_reclaim_fences_old_writes_and_finishes_batch(tenant, source, batches, items, key):
    batch = uuid4().hex
    batches.create(batch, tenant, "u", [{key: "doc", "status": "pending"}])
    batches.claim_queued()
    old = items.claim_due()[0]
    assert not items.claim_due()
    sql(f"UPDATE {source}_import_items SET lease_until=now() WHERE id=%s", old["id"])
    current = items.claim_due()[0]
    items.mark_failed(old, "late retry", retry_delay_seconds=1)
    with pytest.raises(RuntimeError, match="执行权"):
        persist(tenant, items, old)
    assert not sql("SELECT * FROM documents WHERE tenant_id=%s", tenant)
    assert not sql("SELECT * FROM chat_records WHERE tenant_id=%s", tenant)
    new_id = persist(tenant, items, current)
    items.mark_failed(old, "late failure")
    assert batches.get(batch, tenant)["status"] == "succeeded"
    assert sql(f"SELECT document_id FROM {source}_imported_docs WHERE tenant_id=%s", tenant)[0]["document_id"] == new_id
    assert not items.claim_due()
    assert len(sql("SELECT * FROM chat_records WHERE tenant_id=%s", tenant)) == 1


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
def test_skips_and_concurrent_failure_settle_without_extra_tick(tenant, source, batches, items, key):
    skipped, mixed = uuid4().hex, uuid4().hex
    batches.create(skipped, tenant, "u", [{key: "a", "status": "skipped"}])
    batches.create(mixed, tenant, "u", [{key: k, "status": "pending"} for k in ("a", "b")])
    batches.claim_queued()
    assert batches.get(skipped, tenant)["status"] == "partial"
    active = items.claim_due()
    start = Barrier(2)

    def fail(item):
        start.wait(timeout=10)
        items.mark_failed(item, "lost credentials")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fail, active))
    row = batches.get(mixed, tenant)
    assert row["fail_count"] == 2 and row["status"] == "failed"
    assert items.reset_failed_for_retry(mixed) == 2
    assert len(items.claim_due()) == 2


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
def test_overwrite_and_charge_are_one_transaction(tenant, source, batches, items, key):
    """替换事务已删旧文档并写账后出现异常，旧版和原余额必须完整保留。"""
    def claim(version):
        batch = uuid4().hex
        batches.create(batch, tenant, "u", [{key: "doc", "status": "pending",
                       "last_modify_time": version, "updated_at": str(version)}])
        batches.claim_queued()
        return items.claim_due()[0]

    old = persist(tenant, items, claim(1))
    current = claim(2)
    balance = "SELECT credit_balance FROM tenants WHERE tenant_id=%s"
    before = sql(balance, tenant)[0]["credit_balance"]
    assert before < 100
    with patch.object(ChatRecordDB, "debit_in_tx", return_value=False):
        with pytest.raises(RuntimeError, match="计费租户"):
            persist(tenant, items, current)
    assert sql(balance, tenant)[0]["credit_balance"] == before
    assert len(sql("SELECT id FROM chat_records WHERE tenant_id=%s", tenant)) == 1
    mapping = f"SELECT * FROM {source}_imported_docs WHERE tenant_id=%s"
    assert sql(mapping, tenant)[0]["document_id"] == old
    docs = """SELECT d.id FROM documents d JOIN chunks c ON d.id=c.doc_id
              JOIN chunks_vec v ON v.chunk_id=c.id WHERE d.tenant_id=%s"""
    assert [r["id"] for r in sql(docs, tenant)] == [old]
    assert batches.get(current["batch_id"], tenant)["status"] == "running"
    new = persist(tenant, items, current)
    assert [r["id"] for r in sql(docs, tenant)] == [new]
    entry = sql(mapping, tenant)[0]
    assert entry["document_id"] == new
    assert str(entry[items.external_revision]) == "2"
    assert len(sql("SELECT id FROM chat_records WHERE tenant_id=%s", tenant)) == 2
    assert sql(balance, tenant)[0]["credit_balance"] == before * 2 - 100


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
async def test_credential_failure_finishes_and_rate_limit_defers_retry(tenant, source, batches, items, key):
    from src.services.lexiang_kb import import_service as lxkb
    from src.services.tencent_docs import import_service as tdoc

    batch = uuid4().hex
    batches.create(batch, tenant, "u", [{key: "doc", "status": "pending"}])
    batches.claim_queued()
    row = items.claim_due()[0]
    items.mark_failed(row, "rate limited", retry_delay_seconds=300)
    assert not items.claim_due()
    assert batches.get(batch, tenant)["status"] == "running"
    sql(f"UPDATE {source}_import_items SET next_retry_at=now() WHERE id=%s", row["id"])
    retry = items.claim_due()[0]
    assert retry["retry_count"] == 1
    mod = tdoc if source == "tdoc" else lxkb
    method = "get_credentials_with_refresh" if mod is tdoc else "get_credentials"
    with patch.object(mod, method, side_effect=mod.CredentialsNotBoundError("unbound")):
        await mod.execute_item(retry)
    assert batches.get(batch, tenant)["status"] == "failed"


async def test_file_pipeline_renews_and_persists_before_returning(tenant, tmp_path):
    f = tmp_path / "probe.txt"
    f.write_text("knowledge content", encoding="utf8")
    Files.create(tenant, None, str(f), f.name, "hash")
    item = Files.claim_next()[0]
    sql("""UPDATE knowledge_ingest_tasks SET started_at=now()-interval '2 hours',
           lease_until=now()+interval '1 minute' WHERE id=%s""", item["id"])
    assert Files.renew(item)
    assert not Files.reset_stale(90)
    embeddings = Mock(last_usage_tokens=100000)
    embeddings.embed_batch = AsyncMock(return_value=[[0.01] * 1024])
    with patch("src.config.settings.get_embedding_api_key", return_value=""), \
         patch("src.knowledge.service.TextEmbeddingV3Client", return_value=embeddings), \
         patch.object(knowledge_service, "generate_summary", new=AsyncMock(return_value="")):
        await KnowledgeIngestScheduler(redis=Mock())._process_task(item)
    row = Files.list_recent(tenant)[0]
    assert row["status"] == "succeeded"
    assert sql("SELECT upload_content_hash FROM documents WHERE id=%s", row["doc_id"])[0]["upload_content_hash"] == "hash"
    assert len(sql("SELECT id FROM chat_records WHERE tenant_id=%s", tenant)) == 1
    assert not Files.renew(item)


def _upgrade_sql():
    blocks = _load_db_update_blocks(Path(__file__).parents[2] / "deploy/db_update.yaml")
    return next(b["statements"] for b in blocks if b["datetime"] == "2026-12-12 20:59:00")


def test_upgrade_recovers_committed_path_and_quarantines_legacy_duplicates(tenant):
    migration = _upgrade_sql()
    # 同一隔离事务下模拟旧表，再重复执行增量，退出回滚 DDL。
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("ALTER TABLE documents DROP COLUMN upload_content_hash")
        for table in ("knowledge_ingest_tasks", "tdoc_import_items", "lxkb_import_items"):
            cur.execute(f"ALTER TABLE {table} DROP COLUMN claim_version, DROP COLUMN lease_until")
        for path, content in [("a", "seen"), ("b", "seen"), ("c", "new"), ("d", "new")]:
            cur.execute("""INSERT INTO knowledge_ingest_tasks
                (task_uuid, tenant_id, file_path, file_filename, content_hash, status)
                VALUES (%s,%s,%s,'same.txt',%s,'processing')""", (uuid4().hex, tenant, path, content))
        cur.execute("INSERT INTO documents(tenant_id,file_path) VALUES (%s,'a')", (tenant,))
        cur.execute(migration)
        cur.execute(migration)
        cur.execute("SELECT status FROM knowledge_ingest_tasks WHERE tenant_id=%s ORDER BY id", (tenant,))
        assert [r["status"] for r in cur.fetchall()] == ["succeeded", "failed", "pending", "failed"]
        cur.execute("SELECT upload_content_hash FROM documents WHERE tenant_id=%s", (tenant,))
        assert cur.fetchone()["upload_content_hash"] == "seen"
        conn.rollback()


@pytest.mark.parametrize("source,batches,items,key", SOURCES)
def test_upgrade_reconciles_only_proven_legacy_imports(tenant, source, batches, items, key):
    """旧驱动可能已计费并写映射，尚未来得及将 running 改为 succeeded。"""
    batch = uuid4().hex
    version = items.external_revision
    batches.create(batch, tenant, "u", [
        {key: ext, "status": "pending", "last_modify_time": 42, "updated_at": "42"}
        for ext in ("ok", "changed", "unknown", "gone", "unmapped", "new", "retry", "pending")
    ])
    batches.claim_queued()
    claimed = {row[key]: row for row in items.claim_due(7)}
    for ext in ("ok", "changed", "unknown", "gone"):
        persist(tenant, items, claimed[ext])
    items.mark_failed(claimed["retry"], "rate", retry_delay_seconds=300)
    # 恢复旧执行器崩溃窗口。new 是新执行器的正常运行项，不得被重复升级改写。
    sql(f"""UPDATE {source}_import_items SET status='running', document_id=NULL,
        claim_version=0, lease_until=NULL WHERE batch_id=%s AND {key} NOT IN ('new','retry','pending')""", batch)
    sql(f"""UPDATE {source}_imported_docs SET {version}='41'
        WHERE tenant_id=%s AND {key}='changed'""", tenant)
    sql(f"""UPDATE {source}_imported_docs SET {version}=NULL
        WHERE tenant_id=%s AND {key}='unknown'""", tenant)
    sql(f"""UPDATE documents SET status='deleted' WHERE id IN
        (SELECT document_id FROM {source}_imported_docs WHERE tenant_id=%s AND {key}='gone')""", tenant)
    migration = _upgrade_sql()
    sql(migration)
    sql(migration)
    batches.claim_queued()
    assert [row[key] for row in items.claim_due()] == ["pending"]
    by_key = {row[key]: row for row in items.list_by_batch(batch)}
    assert by_key["ok"]["status"] == "succeeded"
    assert by_key["ok"]["document_id"] == sql(f"""SELECT document_id FROM {source}_imported_docs
        WHERE tenant_id=%s AND {key}='ok'""", tenant)[0]["document_id"]
    for ext in ("changed", "unknown", "gone", "unmapped"):
        assert by_key[ext]["status"] == "failed" and "核实" in by_key[ext]["error_message"]
    assert by_key["retry"]["retry_count"] == 1 and by_key["retry"]["next_retry_at"]
    assert items.renew(claimed["new"])
    assert batches.get(batch, tenant)["fail_count"] == 4
    assert len(sql("SELECT id FROM chat_records WHERE tenant_id=%s", tenant)) == 4
    assert items.reset_failed_for_retry(batch) == 4
    assert len(items.claim_due()) == 4


async def test_original_attachment_written_off_loop_without_false_failure(tenant, tmp_path):
    from src.services.tencent_docs import import_service as tdoc

    doc_id = sql("INSERT INTO documents(tenant_id,metadata) VALUES (%s,'{}') RETURNING id", tenant)[0]["id"]
    original = tmp_path / "original.docx"
    original.write_bytes(b"original")
    thread_ids = []
    attach = knowledge_service.attach_original_file

    def record_thread(*args):
        thread_ids.append(threading.get_ident())
        return attach(*args)

    with patch.object(knowledge_service, "attach_original_file", side_effect=record_thread), \
         patch.object(tdoc, "logger") as log:
        await tdoc._attach_original_file(tenant, "f", doc_id, "doc", None, "file",
                                         Mock(export_type="docx", file_path=str(original)))
    assert len(thread_ids) == 1 and thread_ids[0] != threading.get_ident()
    log.opt.assert_not_called()
    assert sql("SELECT metadata::jsonb->'original_file'->>'file_path' AS path FROM documents WHERE id=%s",
               doc_id)[0]["path"] == str(original)
