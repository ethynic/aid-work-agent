"""乐享知识库导入服务单测：批次创建（预检/无变化跳过）+ item 执行编排（全 mock，不连库不联网）"""

from unittest.mock import AsyncMock

import pytest

import src.services.lexiang_kb.import_service as svc_mod
from src.services.lexiang_kb.client import (
    LexiangCredentials,
    LexiangError,
    LexiangRateLimitError,
)
from src.services.lexiang_kb.import_service import (
    create_batch,
    ensure_lexiang_category,
    execute_item,
)

CREDS = LexiangCredentials(app_key="ak", app_secret="sk")


# ------------------------------- 打桩设施 -------------------------------

class FakeImportedDocs:
    def __init__(self):
        self.store = {}

    def get(self, tenant_id, entry_id):
        return self.store.get((tenant_id, entry_id))

    def upsert(self, tenant_id, entry_id, document_id, title, updated_at):
        self.store[(tenant_id, entry_id)] = {
            "document_id": document_id, "title": title, "entry_updated_at": updated_at,
        }


class FakeItemsDB:
    def __init__(self):
        self.calls = []

    def mark_succeeded(self, item_id, document_id):
        self.calls.append(("succeeded", item_id, document_id))

    def mark_failed(self, item_id, error_message, retry_delay_seconds=None):
        self.calls.append(("failed", item_id, error_message, retry_delay_seconds))


class FakeBatchesDB:
    def __init__(self):
        self.created = []
        self.refreshed = []

    def create(self, batch_id, tenant_id, user_id, items, error_message=""):
        self.created.append({"batch_id": batch_id, "items": items, "error": error_message})
        return batch_id

    def refresh_progress(self, batch_id):
        self.refreshed.append(batch_id)


class FakeKnowledgeService:
    def __init__(self):
        self.uploads = []
        self.deleted = []
        self.categories = set()
        self.upload_result = {"success": True, "document_id": 201}
        self.delete_result = {"success": True}

    async def upload_document(self, file_path, file_filename, user_id=None, tenant_id=None,
                              source_type=None, sub_category=None):
        self.uploads.append({
            "file_path": file_path, "filename": file_filename, "user_id": user_id,
            "tenant_id": tenant_id, "source_type": source_type,
        })
        return dict(self.upload_result)

    async def delete_document(self, doc_id, tenant_id=None, global_view=False):
        self.deleted.append(doc_id)
        return dict(self.delete_result)

    def list_categories(self, tenant_id):
        return [{"source_type": s} for s in self.categories]

    def create_category(self, tenant_id, source_type=None, display_name=None, parent_id=None):
        self.categories.add(source_type)
        return {"success": True}


class FakeClient:
    """替身 LexiangClient：page 返回 HTML / file 返回下载结果 / 按需抛错"""

    def __init__(self, behavior=None):
        self.behavior = behavior or {}  # entry_id -> LexiangError
        self.content_calls = []
        self.download_calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_entry_content(self, entry_id):
        self.content_calls.append(entry_id)
        if isinstance(self.behavior.get(entry_id), Exception):
            raise self.behavior[entry_id]
        return {"name": "doc", "html_content": f"<h1>{entry_id}</h1><p>正文</p>", "has_children": False}

    async def download_file(self, entry_id, dest_path):
        self.download_calls.append((entry_id, dest_path))
        if isinstance(self.behavior.get(entry_id), Exception):
            raise self.behavior[entry_id]
        # 模拟下载产物（真实 client.download_file 会先 makedirs）
        import os

        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "wb") as f:
            f.write(b"binary")
        return {"file_path": dest_path, "size_bytes": 6, "filename": f"{entry_id}.pdf"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """import_service 全部外部依赖打桩"""
    imported = FakeImportedDocs()
    items_db = FakeItemsDB()
    batches_db = FakeBatchesDB()
    ks = FakeKnowledgeService()

    monkeypatch.setattr(svc_mod, "LxkbImportedDocDB", imported)
    monkeypatch.setattr(svc_mod, "LxkbImportItemDB", items_db)
    monkeypatch.setattr(svc_mod, "LxkbImportBatchDB", batches_db)
    monkeypatch.setattr(svc_mod, "knowledge_service", ks)
    monkeypatch.setattr(
        svc_mod, "get_tenant_storage_path",
        lambda tenant_id, scene, filename: str(tmp_path / "knowledge" / filename),
    )

    # 客户端工厂：测试用 set_client 注入替身
    holder = {"client": FakeClient()}

    def make_client(credentials, tenant_id):
        return holder["client"]

    monkeypatch.setattr(svc_mod, "LexiangClient", make_client)

    class Env:
        pass

    e = Env()
    e.imported = imported
    e.items_db = items_db
    e.batches_db = batches_db
    e.knowledge = ks
    e.holder = holder
    return e


def _mk_item(entry_id="e1", entry_type="page", updated_at="2026-12-01T00:00:00Z", **kw):
    item = {
        "id": 1, "batch_id": "bx", "tenant_id": "t1", "user_id": "u1",
        "lxkb_entry_id": entry_id, "title": f"标题{entry_id}", "entry_type": entry_type,
        "updated_at": updated_at,
    }
    item.update(kw)
    return item


# ------------------------------- create_batch -------------------------------

def test_create_batch_empty(env):
    result = create_batch("t1", "u1", [])
    assert result["success"] is False
    assert "未选择" in result["error"]


def test_create_batch_missing_entry_id(env):
    result = create_batch("t1", "u1", [{"entry_id": "", "title": "x", "entry_type": "page"}])
    assert result["success"] is False
    assert "没有可导入" in result["error"]


def test_create_batch_unsupported_type_preflight_fail(env):
    """video/smartsheet 预检即失败并给明确文案"""
    result = create_batch("t1", "u1", [
        {"entry_id": "v1", "title": "视频", "entry_type": "video"},
        {"entry_id": "s1", "title": "智能表", "entry_type": "smartsheet"},
    ])
    assert result["success"] is False
    batch = env.batches_db.created
    assert not batch  # 全部预检失败且无 skipped：整批不创建
    assert "没有可导入" in result["error"]
    assert "page" in result["error"] and "file" in result["error"]


def test_create_batch_mixed_types(env):
    """page/file 进队列，video 预检失败，folder 被拒"""
    result = create_batch("t1", "u1", [
        {"entry_id": "p1", "title": "文档", "entry_type": "page", "updated_at": "2026-12-01T00:00:00Z"},
        {"entry_id": "f1", "title": "附件", "entry_type": "file"},
        {"entry_id": "v1", "title": "视频", "entry_type": "video"},
    ])
    assert result["success"] is True
    assert result["queued"] == 2
    assert result["failed_preflight"] == 1
    items = env.batches_db.created[0]["items"]
    statuses = {i["lxkb_entry_id"]: i["status"] for i in items}
    assert statuses == {"p1": "pending", "f1": "pending", "v1": "failed"}


def test_create_batch_unchanged_skip(env):
    """已导入且 updated_at 未变 -> skipped；变更后 -> pending"""
    env.imported.store[("t1", "p1")] = {"document_id": 9, "entry_updated_at": "2026-12-01T00:00:00Z"}
    result = create_batch("t1", "u1", [
        {"entry_id": "p1", "title": "文档", "entry_type": "page", "updated_at": "2026-12-01T00:00:00Z"},
        {"entry_id": "p1", "title": "文档", "entry_type": "page", "updated_at": "2026-12-02T00:00:00Z"},
    ])
    assert result["success"] is True
    assert result["skipped"] == 1
    assert result["queued"] == 1
    statuses = [i["status"] for i in env.batches_db.created[0]["items"]]
    assert statuses == ["skipped", "pending"]


# ------------------------------- execute_item: page -------------------------------

async def test_execute_page_success(env, tmp_path):
    env.holder["client"] = FakeClient()
    item = _mk_item(entry_id="p1", entry_type="page")
    await execute_item(item, credentials=CREDS)

    assert env.items_db.calls[0][0] == "succeeded"
    upload = env.knowledge.uploads[0]
    assert upload["source_type"] == "lexiang_kb"
    assert upload["filename"] == "标题p1.md"
    assert upload["file_path"].endswith(".md")
    # 覆盖更新映射落库
    assert env.imported.store[("t1", "p1")]["document_id"] == 201
    assert env.batches_db.refreshed == ["bx"]
    # md 内容非空
    with open(upload["file_path"], encoding="utf-8") as f:
        assert "p1" in f.read()


async def test_execute_page_empty_content(env):
    env.holder["client"] = EmptyContentClient()
    item = _mk_item(entry_id="p1", entry_type="page")
    await execute_item(item, credentials=CREDS)
    assert env.items_db.calls[0][0] == "failed"
    assert "内容为空" in env.items_db.calls[0][2]


class EmptyContentClient(FakeClient):
    async def get_entry_content(self, entry_id):
        return {"name": "doc", "html_content": "", "has_children": False}


# ------------------------------- execute_item: file -------------------------------

async def test_execute_file_success(env, tmp_path):
    env.holder["client"] = FakeClient()
    item = _mk_item(entry_id="f1", entry_type="file", updated_at=None)
    await execute_item(item, credentials=CREDS)

    assert env.items_db.calls[0][0] == "succeeded"
    upload = env.knowledge.uploads[0]
    # 下载文件按原扩展名命名（title + .pdf）
    assert upload["filename"] == "标题f1.pdf"
    assert env.imported.store[("t1", "f1")]["entry_updated_at"] is None


# ------------------------------- execute_item: 失败路径 -------------------------------

async def test_execute_rate_limit_schedules_retry(env):
    env.holder["client"] = FakeClient(behavior={"p1": LexiangRateLimitError(429, "rate limited")})
    item = _mk_item(entry_id="p1", entry_type="page", retry_count=0)
    await execute_item(item, credentials=CREDS)
    kind, _, msg, delay = env.items_db.calls[0]
    assert kind == "failed" and delay == 60  # 60s 起退避，保持 pending 由 DB 重试


async def test_execute_rate_limit_gives_up_after_max(env):
    env.holder["client"] = FakeClient(behavior={"p1": LexiangRateLimitError(429, "rate limited")})
    item = _mk_item(entry_id="p1", entry_type="page", retry_count=5)
    await execute_item(item, credentials=CREDS)
    kind, _, msg, delay = env.items_db.calls[0]
    assert kind == "failed" and delay is None
    assert "重试 5 次后放弃" in msg


async def test_execute_lexiang_error_marks_failed(env):
    env.holder["client"] = FakeClient(behavior={"p1": LexiangError(500, "boom")})
    item = _mk_item(entry_id="p1", entry_type="page")
    await execute_item(item, credentials=CREDS)
    kind, _, msg, delay = env.items_db.calls[0]
    assert kind == "failed" and delay is None
    assert "boom" in msg


async def test_execute_overwrite_deletes_old_document(env):
    """覆盖更新：新文档入库成功后删旧文档"""
    env.imported.store[("t1", "p1")] = {"document_id": 99, "entry_updated_at": "2025-01-01"}
    env.holder["client"] = FakeClient()
    await execute_item(_mk_item(entry_id="p1", entry_type="page"), credentials=CREDS)
    assert env.knowledge.deleted == [99]
    assert env.imported.store[("t1", "p1")]["document_id"] == 201


async def test_execute_scheduler_row_prefers_entry_updated_at(env):
    """P1-1 回归：调度器 RETURNING 行同时含 updated_at（本表时间戳）与
    entry_updated_at（乐享侧节点更新时间），映射落库必须取后者"""
    env.holder["client"] = FakeClient()
    item = _mk_item(entry_id="p1", entry_type="page")
    item["updated_at"] = "2026-12-04 16:00:00"  # 本表行时间戳形态（恒非空）
    item["entry_updated_at"] = "2026-12-01T10:00:00+08:00"
    await execute_item(item, credentials=CREDS)
    assert env.imported.store[("t1", "p1")]["entry_updated_at"] == "2026-12-01T10:00:00+08:00"


async def test_execute_overwrite_delete_failure_rolls_back_new_doc(env):
    """P2-4 回归：旧文档删除失败 -> 回滚新导入（避免双份并存）、映射保留旧版、item 失败"""
    env.imported.store[("t1", "p1")] = {"document_id": 99, "entry_updated_at": "2025-01-01"}
    env.knowledge.delete_result = {"success": False, "error": "referenced"}
    env.holder["client"] = FakeClient()
    await execute_item(_mk_item(entry_id="p1", entry_type="page"), credentials=CREDS)
    # 删除调用：先旧文档 99（失败），再新文档 201（回滚）
    assert env.knowledge.deleted == [99, 201]
    assert env.imported.store[("t1", "p1")]["document_id"] == 99
    assert env.items_db.calls[0][0] == "failed"
    assert "覆盖更新失败" in env.items_db.calls[0][2]


async def test_execute_upload_failure_keeps_old_mapping(env):
    """入库失败不删旧文档、不更新映射（先建后删原则）"""
    env.imported.store[("t1", "p1")] = {"document_id": 99, "entry_updated_at": "2025-01-01"}
    env.knowledge.upload_result = {"success": False, "error": "parse fail"}
    env.holder["client"] = FakeClient()
    await execute_item(_mk_item(entry_id="p1", entry_type="page"), credentials=CREDS)
    assert env.knowledge.deleted == []
    assert env.imported.store[("t1", "p1")]["document_id"] == 99
    assert env.items_db.calls[0][0] == "failed"


# ------------------------------- 分类登记 -------------------------------

def test_ensure_category_idempotent(env):
    ensure_lexiang_category("t1")
    ensure_lexiang_category("t1")  # 第二次不再创建
    assert env.knowledge.categories == {"lexiang_kb"}
