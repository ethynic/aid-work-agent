"""导入服务单测：批次创建（预检/配额闸门/无变化跳过）+ item 执行编排（全 mock，不连库不联网）"""

import os
from unittest.mock import AsyncMock

import pytest

import src.services.tencent_docs.import_service as svc_mod
from src.services.tencent_docs.client import (
    TencentDocsError,
    TencentDocsRateLimitError,
    TencentDocsScopeError,
    TencentDocsUnmarshalError,
)
from src.services.tencent_docs.import_service import (
    create_batch,
    ensure_tdoc_category,
    execute_item,
)
from src.services.tencent_docs.models import ExportResult, TencentDocsCredentials

CREDS = TencentDocsCredentials(client_id="cid", access_token="tok", open_id="oid")


# ------------------------------- 打桩设施 -------------------------------

class FakeImportedDocs:
    def __init__(self):
        self.store = {}

    def get(self, tenant_id, file_id):
        return self.store.get((tenant_id, file_id))

    def upsert(self, tenant_id, file_id, document_id, title, last_modify_time):
        self.store[(tenant_id, file_id)] = {
            "document_id": document_id, "title": title, "last_modify_time": last_modify_time,
        }


class FakeItemsDB:
    def __init__(self):
        self.calls = []

    def mark_succeeded(self, item_id, document_id):
        self.calls.append(("succeeded", item_id, document_id))

    def mark_failed(self, item_id, error_message, retry_delay_seconds=None):
        self.calls.append(("failed", item_id, error_message, retry_delay_seconds))

    def refresh_progress(self, batch_id):
        self.calls.append(("refresh", batch_id))


class FakeBatchesDB:
    def __init__(self):
        self.created = []
        self.refreshed = []
        self.keep_original = False

    def create(self, batch_id, tenant_id, user_id, items, error_message="", keep_original=False):
        self.created.append({"batch_id": batch_id, "items": items, "error": error_message})
        self.keep_original = keep_original
        return batch_id

    def get(self, batch_id, tenant_id=None):
        return {"batch_id": batch_id, "keep_original": self.keep_original}

    def refresh_progress(self, batch_id):
        self.refreshed.append(batch_id)


class FakeKnowledgeService:
    def __init__(self):
        self.uploads = []
        self.deleted = []
        self.originals = []
        self.categories = set()
        self.upload_result = {"success": True, "document_id": 101}
        self.delete_result = {"success": True}
        # doc_id -> 文档详情（get_document_detail 返回值）；缺省 None = 文档不存在
        self.docs = {}
        # 模拟子分类已被删除等非法场景
        self.invalid_sub_category = False

    def attach_original_file(self, document_id, tenant_id, file_path, filename):
        self.originals.append({"doc": document_id, "path": file_path, "name": filename})

    async def upload_document(self, file_path, file_filename, user_id=None, tenant_id=None,
                              source_type=None, sub_category=None):
        self.uploads.append({
            "file_path": file_path, "filename": file_filename, "user_id": user_id,
            "tenant_id": tenant_id, "source_type": source_type,
            "sub_category": sub_category,
        })
        return dict(self.upload_result)

    async def delete_document(self, doc_id, tenant_id=None, global_view=False):
        # 模拟真实租户作用域：已登记且租户不匹配的文档删除失败
        doc = self.docs.get(doc_id)
        if doc is not None and doc.get("tenant_id") != tenant_id:
            return {"success": False, "error": "文档不存在"}
        self.deleted.append(doc_id)
        return dict(self.delete_result)

    def list_categories(self, tenant_id):
        return [{"source_type": s} for s in self.categories]

    def create_category(self, tenant_id, source_type=None, display_name=None, parent_id=None):
        self.categories.add(source_type)
        return {"success": True}

    def get_document_detail(self, doc_id, tenant_id=None, global_view=False,
                            include_deleted=False):
        doc = self.docs.get(doc_id)
        if doc is not None and doc.get("tenant_id") != tenant_id:
            return None
        return dict(doc) if doc else None

    def _validate_sub_category(self, tenant_id, source_type, sub_category):
        if self.invalid_sub_category:
            raise ValueError("子分类不存在")


class FakeClient:
    """替身 TencentDocsClient：按 file_id 决定预检结果"""

    def __init__(self, behavior):
        self.behavior = behavior  # file_id -> "ok" | "unmarshal" | TencentDocsError

    async def get_doc_content(self, file_id):
        b = self.behavior.get(file_id, "ok")
        if b == "unmarshal":
            raise TencentDocsUnmarshalError(400010, "Unmarshal document error")
        if isinstance(b, TencentDocsError):
            raise b
        return {"document": {"type": "Document", "children": []}}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def env(monkeypatch, tmp_path):
    """import_service 全部外部依赖打桩"""
    imported = FakeImportedDocs()
    items_db = FakeItemsDB()
    batches_db = FakeBatchesDB()
    ks = FakeKnowledgeService()

    monkeypatch.setattr(svc_mod, "TdocImportedDocDB", imported)
    monkeypatch.setattr(svc_mod, "TdocImportItemDB", items_db)
    monkeypatch.setattr(svc_mod, "TdocImportBatchDB", batches_db)
    monkeypatch.setattr(svc_mod, "knowledge_service", ks)
    monkeypatch.setattr(svc_mod, "get_credentials_with_refresh", AsyncMock(return_value=CREDS))
    monkeypatch.setattr(svc_mod, "get_tenant_storage_dir", lambda tid, scene: str(tmp_path))
    monkeypatch.setattr(svc_mod, "get_tenant_storage_path",
                        lambda tid, scene, fn: os.path.join(str(tmp_path), fn))
    monkeypatch.setattr(svc_mod, "throttle_tdoc_call", _noop_throttle)
    monkeypatch.setattr(svc_mod, "get_export_quota_used", lambda open_id: 0)
    return {"imported": imported, "items": items_db, "batches": batches_db, "ks": ks,
            "tmp_path": tmp_path}


async def _noop_throttle():
    return None


def _patch_client(monkeypatch, behavior):
    monkeypatch.setattr(svc_mod, "TencentDocsClient", lambda creds: FakeClient(behavior))


# ------------------------------- 创建批次 -------------------------------

@pytest.mark.unit
class TestCreateBatch:
    @pytest.mark.asyncio
    async def test_empty_files_rejected(self, env):
        result = await create_batch("t1", "u1", [])
        assert result["success"] is False

    @pytest.mark.asyncio
    async def test_non_doc_type_failed_not_queued(self, env, monkeypatch):
        _patch_client(monkeypatch, {})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "幻灯片", "doc_type": "slide", "last_modify_time": 100},
        ])
        # 全部预检失败（无可导入项）：整批拒绝且不落库
        assert result["success"] is False
        assert "slide" in result["error"]
        assert not env["batches"].created

    @pytest.mark.asyncio
    async def test_sheet_and_pdf_queue_export_path(self, env, monkeypatch):
        # sheet/pdf 无内容读取 API：不调 doc v3，直接登记导出路径并计入配额闸门
        _patch_client(monkeypatch, {})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "表格A", "doc_type": "sheet", "last_modify_time": 1},
            {"file_id": "F2", "title": "报告.pdf", "doc_type": "pdf", "last_modify_time": 2},
        ])
        assert result["success"] is True
        assert result["queued"] == 2
        items = env["batches"].created[-1]["items"]
        assert [i["path_hint"] for i in items] == ["export", "export"]

    @pytest.mark.asyncio
    async def test_sheet_missing_export_scope_fails_preflight(self, env, monkeypatch):
        scoped = TencentDocsCredentials(
            client_id="cid", access_token="tok", open_id="oid",
            scope="scope.doc.readonly,scope.drive.readonly",
        )
        monkeypatch.setattr(svc_mod, "get_credentials_with_refresh", AsyncMock(return_value=scoped))
        _patch_client(monkeypatch, {})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "表格A", "doc_type": "sheet", "last_modify_time": 1},
        ])
        assert result["success"] is False
        assert "scope.drive.exportable" in result["error"]

    @pytest.mark.asyncio
    async def test_preflight_ok_creates_queued_batch(self, env, monkeypatch):
        _patch_client(monkeypatch, {"F1": "ok"})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "文档A", "doc_type": "doc", "last_modify_time": 100},
        ])
        assert result["success"] is True
        assert result["queued"] == 1
        batch = env["batches"].created[-1]
        assert batch["items"][0]["status"] == "pending"

    @pytest.mark.asyncio
    async def test_unmarshal_needs_export_within_quota(self, env, monkeypatch):
        _patch_client(monkeypatch, {"F1": "unmarshal"})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "含表文档", "doc_type": "doc", "last_modify_time": 1},
        ])
        assert result["success"] is True  # 1 篇 <= 剩余 9（CREDS 无 scope = 未知，fail-open 放行）

    @pytest.mark.asyncio
    async def test_missing_export_scope_fails_preflight(self, env, monkeypatch):
        # 授权串缺 scope.drive.exportable：需导出兜底的文档预检即失败并给出指引
        scoped = TencentDocsCredentials(
            client_id="cid", access_token="tok", open_id="oid",
            scope="scope.doc.readonly,scope.drive.readonly",
        )
        monkeypatch.setattr(svc_mod, "get_credentials_with_refresh", AsyncMock(return_value=scoped))
        _patch_client(monkeypatch, {"F1": "unmarshal"})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "含表文档", "doc_type": "doc", "last_modify_time": 1},
        ])
        assert result["success"] is False  # 唯一 item 预检失败 -> 整批拒绝
        assert "scope.drive.exportable" in result["error"]

    @pytest.mark.asyncio
    async def test_export_scope_present_queues_export_path(self, env, monkeypatch):
        scoped = TencentDocsCredentials(
            client_id="cid", access_token="tok", open_id="oid",
            scope="scope.doc.readonly,scope.drive.exportable",
        )
        monkeypatch.setattr(svc_mod, "get_credentials_with_refresh", AsyncMock(return_value=scoped))
        _patch_client(monkeypatch, {"F1": "unmarshal"})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "含表文档", "doc_type": "doc", "last_modify_time": 1},
        ])
        assert result["success"] is True
        assert result["queued"] == 1

    @pytest.mark.asyncio
    async def test_quota_gate_rejects_whole_batch(self, env, monkeypatch):
        _patch_client(monkeypatch, {"F1": "unmarshal", "F2": "unmarshal"})
        monkeypatch.setattr(svc_mod, "get_export_quota_used", lambda open_id: 8)  # 剩 1 < 2
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "A", "doc_type": "doc", "last_modify_time": 1},
            {"file_id": "F2", "title": "B", "doc_type": "doc", "last_modify_time": 1},
        ])
        assert result["success"] is False
        assert "导出兜底" in result["error"]
        assert not env["batches"].created  # 整批拒绝，不落库

    @pytest.mark.asyncio
    async def test_unchanged_doc_skipped(self, env, monkeypatch):
        env["imported"].store[("t1", "F1")] = {
            "document_id": 9, "last_modify_time": 100,
        }
        _patch_client(monkeypatch, {})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "旧文档", "doc_type": "doc", "last_modify_time": 100},
        ])
        assert result["success"] is True
        assert result["skipped"] == 1
        batch = env["batches"].created[-1]
        assert batch["items"][0]["status"] == "skipped"
        # 变化后（last_modify_time 推进）不再跳过
        result2 = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "旧文档", "doc_type": "doc", "last_modify_time": 200},
        ])
        assert result2["success"] is True
        assert env["batches"].created[-1]["items"][0]["status"] == "pending"

    @pytest.mark.asyncio
    async def test_keep_original_tree_counts_export_quota(self, env, monkeypatch):
        # keep_original + tree 路径：执行期原件导出计入配额闸门（占 1 次）
        _patch_client(monkeypatch, {"F1": "ok"})
        monkeypatch.setattr(svc_mod, "get_export_quota_used", lambda open_id: 9)  # 剩 0
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "A", "doc_type": "doc", "last_modify_time": 1},
        ], keep_original=True)
        assert result["success"] is False  # 1 篇需原件导出 > 剩余 0 -> 整批拒绝
        assert not env["batches"].created

    @pytest.mark.asyncio
    async def test_keep_original_unmarshal_no_extra_quota(self, env, monkeypatch):
        # 400010 降级文档复用兜底导出的 DOCX 作原件：不额外计入配额
        # （内容导出本身仍占 1 次：used=8 剩 1，1 篇恰好用尽，证明未翻倍成 2）
        _patch_client(monkeypatch, {"F1": "unmarshal"})
        monkeypatch.setattr(svc_mod, "get_export_quota_used", lambda open_id: 8)
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "A", "doc_type": "doc", "last_modify_time": 1},
        ], keep_original=True)
        assert result["success"] is True
        assert result["queued"] == 1

    @pytest.mark.asyncio
    async def test_keep_original_tree_within_quota_passes(self, env, monkeypatch):
        _patch_client(monkeypatch, {"F1": "ok"})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "A", "doc_type": "doc", "last_modify_time": 1},
        ], keep_original=True)
        assert result["success"] is True
        assert env["batches"].keep_original is True

    @pytest.mark.asyncio
    async def test_preflight_api_error_marks_failed(self, env, monkeypatch):
        _patch_client(monkeypatch, {"F1": TencentDocsError(300001, "no permission")})
        result = await create_batch("t1", "u1", [
            {"file_id": "F1", "title": "A", "doc_type": "doc", "last_modify_time": 1},
        ])
        assert result["success"] is False
        assert "预检失败" in result["error"]


# ------------------------------- 执行 item -------------------------------

def _make_item(**overrides):
    item = {
        "id": 1, "batch_id": "tdocb_x", "tenant_id": "t1", "user_id": "u1",
        "tdoc_file_id": "300000000$AAA", "title": "测试文档",
        "doc_type": "doc", "status": "running", "last_modify_time": 100,
        "retry_count": 0,
    }
    item.update(overrides)
    return item


@pytest.mark.unit
class TestExecuteItem:
    @pytest.mark.asyncio
    async def test_tree_path_uploads_markdown(self, env, monkeypatch):
        monkeypatch.setattr(
            svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "tencent_docs"
        assert upload["filename"] == "测试文档.md"
        assert os.path.exists(upload["file_path"])
        with open(upload["file_path"], encoding="utf-8") as f:
            assert f.read() == "# 标题\n"
        # 无旧映射：不删旧文档，写入映射
        assert env["ks"].deleted == []
        assert env["imported"].store[("t1", "300000000$AAA")]["document_id"] == 101

    @pytest.mark.asyncio
    async def test_export_fallback_uploads_docx(self, env, monkeypatch):
        monkeypatch.setattr(
            svc_mod, "fetch_document_with_fallback", _fake_fetch_file)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert env["ks"].uploads[0]["filename"] == "测试文档.docx"

    @pytest.mark.asyncio
    async def test_sheet_item_uploads_xlsx(self, env, monkeypatch):
        # sheet 走导出路径：文件名扩展名取 export.export_type（xlsx）
        async def fetch_sheet(client, file_id, dest_dir, **kw):
            assert kw.get("doc_type") == "sheet"
            import os
            path = os.path.join(dest_dir, "tdoc_export.xlsx")
            with open(path, "wb") as f:
                f.write(b"PK xlsx")
            return {"path_type": "file", "export": ExportResult(
                file_id=file_id, export_type="xlsx", file_path=path, size_bytes=7)}

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", fetch_sheet)
        await execute_item(_make_item(doc_type="sheet"), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert env["ks"].uploads[0]["filename"] == "测试文档.xlsx"

    @pytest.mark.asyncio
    async def test_overwrite_deletes_old_after_new_created(self, env, monkeypatch):
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        assert env["ks"].deleted == [9]
        assert env["imported"].store[("t1", "300000000$AAA")]["document_id"] == 101

    @pytest.mark.asyncio
    async def test_reimport_keeps_moved_category(self, env, monkeypatch):
        """二次导入沿用旧文档当前栏目（用户已把旧文档移到其他分类）"""
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        env["ks"].docs[9] = {"tenant_id": "t1", "source_type": "product_manual",
                             "sub_category": None}
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "product_manual"
        assert upload["sub_category"] is None
        assert env["ks"].deleted == [9]

    @pytest.mark.asyncio
    async def test_reimport_keeps_moved_sub_category(self, env, monkeypatch):
        """二次导入沿用旧文档的子分类挂载"""
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        env["ks"].docs[9] = {"tenant_id": "t1", "source_type": "product_manual",
                             "sub_category": "product_manual_specs"}
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "product_manual"
        assert upload["sub_category"] == "product_manual_specs"

    @pytest.mark.asyncio
    async def test_reimport_falls_back_when_old_doc_gone(self, env, monkeypatch):
        """旧文档已不存在/已删除：回退 tencent_docs 默认分类"""
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "tencent_docs"
        assert upload["sub_category"] is None

    @pytest.mark.asyncio
    async def test_reimport_falls_back_when_sub_category_deleted(self, env, monkeypatch):
        """旧文档挂的子分类已被删除：预校验失败回退默认顶级分类"""
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        env["ks"].docs[9] = {"tenant_id": "t1", "source_type": "product_manual",
                             "sub_category": "gone_sub"}
        env["ks"].invalid_sub_category = True
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "tencent_docs"
        assert upload["sub_category"] is None

    @pytest.mark.asyncio
    async def test_reimport_cross_tenant_old_doc_ignored(self, env, monkeypatch):
        """映射指向其他租户文档（脏数据）：不沿用其栏目，回退默认分类"""
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        env["ks"].docs[9] = {"tenant_id": "t2", "source_type": "product_manual",
                             "sub_category": None}
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        upload = env["ks"].uploads[0]
        assert upload["source_type"] == "tencent_docs"
        # 跨租户旧文档不删除
        assert env["ks"].deleted == []

    @pytest.mark.asyncio
    async def test_upload_failure_keeps_old_mapping(self, env, monkeypatch):
        env["imported"].store[("t1", "300000000$AAA")] = {
            "document_id": 9, "title": "旧版", "last_modify_time": 50,
        }
        env["ks"].upload_result = {"success": False, "error": "embedding 失败"}
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        # 新文档入库失败：不删旧版、不更新映射、item 失败
        assert env["ks"].deleted == []
        assert env["imported"].store[("t1", "300000000$AAA")]["document_id"] == 9
        assert env["items"].calls[0][0] == "failed"

    @pytest.mark.asyncio
    async def test_rate_limit_schedules_retry(self, env, monkeypatch):
        async def fetch_rate_limit(client, file_id, dest_dir, **kw):
            raise TencentDocsRateLimitError(9998, "too many requests", retryable=True)

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", fetch_rate_limit)
        await execute_item(_make_item(retry_count=0), CREDS)
        call = env["items"].calls[0]
        assert call[0] == "failed"
        assert call[3] == 300  # 首次退避 300s

    @pytest.mark.asyncio
    async def test_quota_exceeded_marks_failed_no_retry(self, env, monkeypatch):
        async def fetch_quota(client, file_id, dest_dir, **kw):
            from src.services.tencent_docs.exporter import ExportQuotaExceededError
            raise ExportQuotaExceededError("quota used up")

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", fetch_quota)
        await execute_item(_make_item(), CREDS)
        call = env["items"].calls[0]
        assert call[0] == "failed"
        assert call[3] is None  # 无退避（非频控类失败不自动重试）
        assert "配额" in call[2]

    @pytest.mark.asyncio
    async def test_scope_error_marks_failed_with_guidance(self, env, monkeypatch):
        # 预检 tree 成功但执行期降级导出撞 scope 缺失（10017）：给可操作指引，不自动重试
        async def fetch_scope(client, file_id, dest_dir, **kw):
            raise TencentDocsScopeError(10017, "Request Scope Invalid")

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", fetch_scope)
        await execute_item(_make_item(), CREDS)
        call = env["items"].calls[0]
        assert call[0] == "failed"
        assert call[3] is None
        assert "重新授权" in call[2]

    @pytest.mark.asyncio
    async def test_keep_original_tree_exports_docx(self, env, monkeypatch):
        # tree 路径 + 批次勾选保留原件：额外导出 DOCX 并登记 original_file
        from src.services.tencent_docs.models import ExportResult

        async def fake_export(client, file_id, dest_dir, **kw):
            assert kw.get("consume_quota") is True and kw.get("doc_type") == "doc"
            import os
            path = os.path.join(dest_dir, "tdoc_orig.docx")
            with open(path, "wb") as f:
                f.write(b"PK original docx")
            return ExportResult(file_id=file_id, export_type="docx", file_path=path, size_bytes=16)

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        monkeypatch.setattr(svc_mod, "export_document", fake_export)
        env["batches"].keep_original = True
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert [o["doc"] for o in env["ks"].originals] == [101]
        assert env["ks"].originals[0]["name"] == "测试文档.docx"

    @pytest.mark.asyncio
    async def test_keep_original_export_fallback_reuses_docx(self, env, monkeypatch):
        # 400010 降级路径：复用已导出的 DOCX，不再发起第二次导出
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_file)

        async def unexpected_export(*args, **kw):
            raise AssertionError("不应再次发起导出")

        monkeypatch.setattr(svc_mod, "export_document", unexpected_export)
        env["batches"].keep_original = True
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert [o["name"] for o in env["ks"].originals] == ["测试文档.docx"]

    @pytest.mark.asyncio
    async def test_keep_original_export_failure_keeps_success(self, env, monkeypatch):
        # 原件导出失败（如配额被并发用尽）：item 仍成功，仅告警
        async def failing_export(*args, **kw):
            from src.services.tencent_docs.exporter import ExportQuotaExceededError
            raise ExportQuotaExceededError("quota used up")

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        monkeypatch.setattr(svc_mod, "export_document", failing_export)
        env["batches"].keep_original = True
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert env["ks"].originals == []

    @pytest.mark.asyncio
    async def test_no_keep_original_skips_attach(self, env, monkeypatch):
        # 未勾选保留原件：不发起导出、不登记
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)

        async def unexpected_export(*args, **kw):
            raise AssertionError("未勾选不应导出原件")

        monkeypatch.setattr(svc_mod, "export_document", unexpected_export)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0] == ("succeeded", 1, 101)
        assert env["ks"].originals == []

    @pytest.mark.asyncio
    async def test_batch_progress_refreshed_in_finally(self, env, monkeypatch):
        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", _fake_fetch_tree)
        await execute_item(_make_item(), CREDS)
        assert "tdocb_x" in env["batches"].refreshed

    @pytest.mark.asyncio
    async def test_empty_markdown_fails(self, env, monkeypatch):
        async def fetch_empty(client, file_id, dest_dir, **kw):
            return {"path_type": "tree", "document": {"type": "Document", "children": []}}

        monkeypatch.setattr(svc_mod, "fetch_document_with_fallback", fetch_empty)
        await execute_item(_make_item(), CREDS)
        assert env["items"].calls[0][0] == "failed"
        assert "为空" in env["items"].calls[0][2]


# ------------------------------- 分类登记 -------------------------------

@pytest.mark.unit
class TestEnsureCategory:
    def test_creates_when_missing(self, env):
        ensure_tdoc_category("t1")
        assert "tencent_docs" in env["ks"].categories

    def test_idempotent_when_exists(self, env):
        env["ks"].categories.add("tencent_docs")
        ensure_tdoc_category("t1")  # 不抛、不重复建
        assert "tencent_docs" in env["ks"].categories

    def test_failure_does_not_raise(self, env):
        async def boom(*a, **kw):
            raise RuntimeError("db down")

        env["ks"].list_categories = boom
        ensure_tdoc_category("t1")  # 吞异常不阻塞导入


# ------------------------------- fetch 替身 -------------------------------

async def _fake_fetch_tree(client, file_id, dest_dir, **kw):
    return {"path_type": "tree", "document": {
        "type": "Document", "children": [
            {"type": "Paragraph", "children": [{"type": "Text", "text": "# 标题"}]},
        ],
    }}


async def _fake_fetch_file(client, file_id, dest_dir, **kw):
    import os
    path = os.path.join(dest_dir, "tdoc_export.docx")
    with open(path, "wb") as f:
        f.write(b"PK docx")
    return {"path_type": "file", "export": ExportResult(
        file_id=file_id, export_type="docx", file_path=path, size_bytes=7)}
