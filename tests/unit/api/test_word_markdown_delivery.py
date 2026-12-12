"""Run the actual Word Tool and Markdown REST endpoint with scoped files."""

from base64 import b64decode
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zipfile import ZipFile

from docx import Document
from docx.shared import Pt
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.api import auth, word
from src.core import image_asset, redis_client as redis_module
from src.core.redis_client import RedisClient, _InMemoryFallback
from src.core.storage import resolve_delivery_file_info
from src.services.files import asset_store, download_registry
from src.tools.context import ToolExecutionContext, tool_execution_scope
from src.tools.file.cp_tool import CpTool
from src.tools.image import _path_guard
from src.tools.word import md_to_word, word_differ, word_lib, word_reader, word_to_md
from src.tools.word.word_process_tool import WordProcessTool


PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+kMTsAAAAASUVORK5CYII="
)
HEADERS = {"Authorization": "Bearer fixture-only"}
ENDPOINT = "/api/word/md-to-docx"


def _reference(path, header):
    path.parent.mkdir(parents=True, exist_ok=True)
    template = Document()
    template.styles["Heading 1"].font.size = Pt(23)
    template.sections[0].header.paragraphs[0].text = header
    template.add_paragraph("Old template body")
    template.save(path)
    return path


@pytest.fixture
def word_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(asset_store, "get_file_asset", lambda _: None)
    return tmp_path


@pytest.fixture
def memory_redis(monkeypatch):
    redis = RedisClient()
    monkeypatch.setattr(redis, "_client", None)
    monkeypatch.setattr(redis, "_fallback", _InMemoryFallback())
    monkeypatch.setattr(redis_module, "redis_client", redis)
    return redis


@pytest.fixture
def registered(monkeypatch):
    records = []

    def register(path, **metadata):
        records.append({"path": path, **metadata})
        return {"size": path.stat().st_size}

    monkeypatch.setattr(download_registry, "register_download_metadata", register)
    return records


@pytest.fixture
def rest_client(monkeypatch):
    monkeypatch.setattr(auth, "verify_token", lambda _: "user-a")
    monkeypatch.setattr(auth, "get_cached", lambda *_: {"user_id": "user-a", "tenant_id": "acme"})
    app = FastAPI()
    app.include_router(word.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(("endpoint", "request_data", "processor_module", "processor_name"), [
    ("read", {"file_path": "file_fixture"}, word_reader, "read_content"),
    ("analyze", {"file_path": "file_fixture"}, word_reader, "analyze_structure"),
    ("docx-to-md", {"file_path": "file_fixture"}, word_to_md, "convert"),
    ("diff", {"file_path_old": "file_fixture", "file_path_new": "file_second"}, word_differ, "diff"),
    ("modify", {"file_path": "file_fixture", "operations": []}, word_lib.WordFileHandler, "copy_and_open"),
    ("format", {"file_path": "file_fixture", "format_operations": []}, word_lib.WordFileHandler, "copy_and_open"),
    ("fill-template", {"file_path": "file_fixture", "variables": {}}, word_lib.WordFileHandler, "copy_and_open"),
])
def test_rest_authorizes_each_document_before_processing(
    rest_client, monkeypatch, endpoint, request_data, processor_module, processor_name,
):
    def resolve(reference, tenant_id, *, tenant_storage_only):
        assert tenant_id == "acme"
        assert tenant_storage_only
        if reference == "file_second" or endpoint != "diff":
            raise PermissionError("fixture has no access")
        return Path("fixture.docx")

    lookup = MagicMock(side_effect=resolve)
    process = MagicMock()
    monkeypatch.setattr(md_to_word, "resolve_word_input", lookup)
    monkeypatch.setattr(processor_module, processor_name, process)
    route = f"/api/word/{endpoint}"
    assert rest_client.post(route, json=request_data).status_code == 401
    lookup.assert_not_called()
    assert rest_client.post(route, json=request_data, headers=HEADERS).status_code == 403
    assert [call.args[0] for call in lookup.call_args_list] == [
        value for key, value in request_data.items() if key.startswith("file_path")
    ]
    process.assert_not_called()


def test_rest_uses_platform_admin_tenant_selected_by_middleware(word_storage, registered, monkeypatch):
    from src.saas.db.tenant_db import TenantDB
    from src.saas.middleware import TenantContextMiddleware

    monkeypatch.setattr(auth, "verify_token", lambda _: "admin-fixture")
    monkeypatch.setattr(auth, "get_cached", lambda *_: {"user_id": "admin-fixture", "tenant_id": None})
    monkeypatch.setattr(TenantContextMiddleware, "_authenticate_user", lambda *_: (
        "admin-fixture", "platform_admin", None,
    ))
    monkeypatch.setattr(TenantDB, "get_by_id", lambda value: {"tenant_id": value})
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(word.router)
    source = word_storage / "tenants" / "acme" / "conversation" / "file_admin_reference.docx"
    _reference(source, "Acme stationery")

    headers = {**HEADERS, "X-Tenant-Id": "tenant_acme"}
    with TestClient(app) as client:
        response = client.post(ENDPOINT, json={
            "markdown_content": "# Document", "template": source.stem,
        }, headers=headers)
        assert response.status_code == 200 and response.json()["success"]
        output = client.post("/api/word/read", json={"file_path": response.json()["file_id"]}, headers=headers)
        assert output.status_code == 200 and output.json()["content"] == "Document"
    assert registered[0]["identity"] == {"tenant_id": "tenant_acme", "user_id": "admin-fixture"}
    assert Path(registered[0]["path"]).parent == source.parent


def test_rest_reads_scoped_path_and_file_id_including_legacy_upload(rest_client, word_storage):
    current = word_storage / "tenants" / "acme" / "conversation" / "file_current.docx"
    legacy = word_storage / "uploads" / "tenant_acme" / "file_legacy.docx"
    for path, text in ((current, "Current content"), (legacy, "Older content")):
        path.parent.mkdir(parents=True)
        doc = Document()
        doc.add_heading(text, level=1)
        doc.save(path)

    def post(endpoint, **request_data):
        response = rest_client.post(f"/api/word/{endpoint}", json=request_data, headers=HEADERS)
        assert response.status_code == 200
        result = response.json()
        assert result["success"], result
        return result

    assert post("read", file_path=current.stem)["paragraphs"] == ["Current content"]
    structure = post("analyze", file_path=str(legacy))
    assert structure["sections"][0]["paragraphs"][0]["text"] == "Older content"
    assert "Current content" in post("docx-to-md", file_path=current.stem)["markdown"]
    comparison = post("diff", file_path_old=legacy.stem, file_path_new=str(current), output_format="markdown")
    assert comparison["change_count"] == 1
    assert comparison["changes"][0]["old_text"] == "Older content"
    assert comparison["changes"][0]["new_text"] == "Current content"


@pytest.fixture
def editable_word(word_storage):
    source = word_storage / "tenants" / "acme" / "conversation" / "file_editable.docx"
    source.parent.mkdir(parents=True)
    doc = Document()
    doc.add_paragraph("Draft text")
    doc.add_paragraph("{{customer}} {{customer}} {{pending}}")
    doc.save(source)
    return source


EDIT_OPERATIONS = [
    ("modify", {"operations": [{"type": "replace_text", "target": "Draft", "replacement": "Published"}]}),
    ("format", {"format_operations": [{"type": "set_font", "bold": True}]}),
    ("fill-template", {"variables": {"customer": "North", "extra": "Unmatched"}}),
]


@pytest.mark.parametrize(("endpoint", "request_data"), EDIT_OPERATIONS)
def test_rest_edits_independent_copy_and_registers_download(
    rest_client, editable_word, memory_redis, monkeypatch, endpoint, request_data,
):
    monkeypatch.setattr(asset_store, "upsert_file_asset", lambda *args, **kwargs: None)
    original = editable_word.read_bytes()
    request = {**request_data, "file_path": editable_word.stem, "output_name": "Export?.DOCX"}
    route = f"/api/word/{endpoint}"
    responses = [rest_client.post(route, json=request, headers=HEADERS) for _ in range(2)]
    assert all(response.status_code == 200 for response in responses)
    first, second = [response.json() for response in responses]
    assert first["success"] and second["success"], (first, second)
    assert first["file_path"] != second["file_path"]
    assert first["file_id"] != second["file_id"]
    assert first["download_url"] == f"/api/files/{first['file_id']}/download"
    record = memory_redis.hgetall(memory_redis.make_key("uploaded_file", first["file_id"]))
    assert record["tenant_id"] == "acme" and record["user_id"] == "user-a"
    assert record["name"] == "Export.docx"
    output = Path(record["path"])
    assert output.parent == editable_word.parent
    assert output.name == f"{first['file_id']}.docx"
    assert output.stat().st_size == first["file_size"]
    assert editable_word.read_bytes() == original
    doc = Document(output)
    if endpoint == "modify":
        assert first["operations_applied"] == 1
        assert doc.paragraphs[0].text == "Published text"
    elif endpoint == "format":
        assert first["operations_applied"] == 1
        assert doc.paragraphs[0].runs[0].bold is True
    else:
        assert first["variables_replaced"] == 2
        assert first["per_variable"] == {"customer": 2}
        assert first["unmatched_variables"] == ["extra"]
        assert first["remaining_placeholders"] == ["pending"]
        assert doc.paragraphs[1].text == "North North {{pending}}"

    reread = rest_client.post("/api/word/read", json={"file_path": first["file_id"]}, headers=HEADERS)
    assert reread.json()["paragraphs"] == [paragraph.text for paragraph in doc.paragraphs]


@pytest.mark.parametrize(("endpoint", "request_data"), EDIT_OPERATIONS)
def test_rest_removes_edited_copy_if_registration_fails(
    rest_client, editable_word, memory_redis, monkeypatch, endpoint, request_data,
):
    original = editable_word.read_bytes()
    registration_keys = []

    def reject_expiration(key, _ttl):
        registration_keys.append(key)
        return False

    monkeypatch.setattr(asset_store, "upsert_file_asset", lambda *args, **kwargs: None)
    monkeypatch.setattr(memory_redis, "expire", reject_expiration)
    response = rest_client.post(
        f"/api/word/{endpoint}", json={**request_data, "file_path": str(editable_word)}, headers=HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["success"] is False
    assert "download_url" not in response.json()
    assert len(registration_keys) == 1 and memory_redis.hgetall(registration_keys[0]) == {}
    assert list(editable_word.parent.iterdir()) == [editable_word]
    assert editable_word.read_bytes() == original


@pytest.mark.parametrize(("endpoint", "field", "operation"), [
    ("modify", "operations", EDIT_OPERATIONS[0][1]["operations"][0]),
    ("format", "format_operations", EDIT_OPERATIONS[1][1]["format_operations"][0]),
])
def test_rest_reports_partial_operation_failure_without_publishing(
    rest_client, editable_word, registered, endpoint, field, operation,
):
    original = editable_word.read_bytes()
    result = rest_client.post(
        f"/api/word/{endpoint}",
        json={field: [operation, {"type": "unrecognized_operation"}], "file_path": editable_word.stem},
        headers=HEADERS,
    ).json()
    assert result["success"] is False
    assert result["operations_applied"] == 1
    assert result["results"][1]["success"] is False
    assert "unrecognized_operation" in result["results"][1]["error"]
    assert "download_url" not in result
    assert not registered
    assert editable_word.read_bytes() == original
    assert list(editable_word.parent.iterdir()) == [editable_word]


@pytest.mark.parametrize(("endpoint", "field"), [("modify", "operations"), ("format", "format_operations")])
def test_rest_rejects_empty_edit_batch_without_publishing(rest_client, editable_word, registered, endpoint, field):
    original = editable_word.read_bytes()
    response = rest_client.post(
        f"/api/word/{endpoint}", json={"file_path": editable_word.stem, field: []}, headers=HEADERS,
    )
    assert response.status_code == 200
    result = response.json()
    assert result["success"] is False
    assert result["operations_applied"] == 0 and result["results"] == []
    assert result["debug"]
    assert not {"file_path", "file_id", "download_url"} & result.keys()
    assert not registered
    assert list(editable_word.parent.iterdir()) == [editable_word]
    assert editable_word.read_bytes() == original


@pytest.mark.parametrize(("operations", "diagnostic", "skipped"), [
    ([{"type": "set_page_margins"}], "边距", False),
    ([{"type": "set_font", "scope": "heading1", "bold": True}], "未找到", True),
    ([
        {"type": "set_font", "scope": "heading1", "bold": True},
        {"type": "set_paragraph_format", "scope": "table", "alignment": "center"},
    ], "未找到", True),
])
def test_rest_rejects_ineffective_format_batch_without_publishing(
    rest_client, editable_word, registered, operations, diagnostic, skipped,
):
    original = editable_word.read_bytes()
    response = rest_client.post("/api/word/format", json={
        "file_path": editable_word.stem, "format_operations": operations,
    }, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()
    assert result["success"] is False and result["operations_applied"] == 0
    assert len(result["results"]) == len(operations)
    for item in result["results"]:
        assert item["success"] is False and item.get("skipped", False) is skipped
        assert diagnostic in item["error"]
    assert not {"file_path", "file_id", "download_url"} & result.keys()
    assert not registered
    assert list(editable_word.parent.iterdir()) == [editable_word]
    assert editable_word.read_bytes() == original


def test_rest_applies_matching_formats_and_skips_missing_headings_and_tables(rest_client, editable_word, registered):
    original = editable_word.read_bytes()
    response = rest_client.post("/api/word/format", json={
        "file_path": editable_word.stem, "format_operations": [
            {"type": "set_font", "scope": "heading1", "italic": True},
            {"type": "set_font", "scope": "all", "bold": True},
            {"type": "set_paragraph_format", "scope": "table", "alignment": "center"},
        ],
    }, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()
    assert result["success"] and result["operations_applied"] == 1
    output, = registered
    formatted = Document(output["path"])
    assert [p.text for p in formatted.paragraphs] == ["Draft text", "{{customer}} {{customer}} {{pending}}"]
    assert all(run.bold is True and run.italic is None for p in formatted.paragraphs for run in p.runs)
    assert editable_word.read_bytes() == original


def test_rest_rejects_unmatched_replacement_without_publishing_and_retries_original(
    rest_client, editable_word, registered,
):
    original = editable_word.read_bytes()
    request = {"file_path": editable_word.stem, "operations": [
        {"type": "replace_text", "target": "Draft", "replacement": "Discarded"},
        {"type": "replace_text", "target": "Absent", "replacement": "Unused"},
    ]}
    response = rest_client.post("/api/word/modify", json=request, headers=HEADERS)
    assert response.status_code == 200
    failed = response.json()
    assert failed["success"] is False and failed["operations_applied"] == 1
    assert failed["results"][1]["replacements"] == 0
    assert "未找到" in failed["results"][1]["error"]
    assert not {"file_path", "file_id", "download_url"} & failed.keys()
    assert not registered
    assert list(editable_word.parent.iterdir()) == [editable_word]

    request["operations"] = [{"type": "replace_text", "target": "Draft", "replacement": "Published"}]
    response = rest_client.post("/api/word/modify", json=request, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()
    assert result["success"] and result["operations_applied"] == 1
    output, = registered
    assert Path(result["file_path"]) == output["path"]
    assert Document(output["path"]).paragraphs[0].text == "Published text"
    assert editable_word.read_bytes() == original


def test_rest_formats_markdown_links_without_removing_link_text_or_picture(rest_client, editable_word, registered):
    from src.services.word.markdown import render_markdown

    logo = editable_word.parent / "logo.png"
    logo.write_bytes(PNG)
    url = "https://example.org/guide"
    doc = render_markdown(
        f"[*官网*]({url})\n\n更多见[*指南*]({url}) ![标志](logo.png)", image_paths={"logo.png": logo},
    )
    doc.save(editable_word)
    original = editable_word.read_bytes()

    response = rest_client.post("/api/word/format", json={
        "file_path": editable_word.stem, "format_operations": [{"type": "set_font", "bold": True}],
    }, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()
    assert result["success"] and result["operations_applied"] == 1
    output, = registered
    formatted = Document(output["path"])
    assert [p.text for p in formatted.paragraphs] == ["官网", "更多见指南 "]
    for paragraph, label in zip(formatted.paragraphs, ("官网", "指南")):
        link, = paragraph.hyperlinks
        assert link.text == label and link.url == url
        run, = link.runs
        assert run.bold is True and run.italic is True
        assert run.underline is True and str(run.font.color.rgb) == "0563C1"
    drawing, = formatted.inline_shapes
    relationship = drawing._inline.graphic.graphicData.pic.blipFill.blip.embed
    assert formatted.part.related_parts[relationship].blob == PNG
    assert editable_word.read_bytes() == original


def test_rest_markdown_skips_paths_that_require_the_internal_tool_sandbox(
    rest_client, word_storage, registered, monkeypatch,
):
    sandbox_guard = MagicMock(side_effect=PermissionError("fixture is not a tenant attachment"))
    monkeypatch.setattr(_path_guard, "guard_local_image_path", sandbox_guard)
    registry = MagicMock(fetch_to_local=AsyncMock())
    monkeypatch.setattr(image_asset, "get_image_registry", lambda: registry)
    fixture_workspace = word_storage / "tool_workspace"
    denied = rest_client.post(ENDPOINT, json={
        "markdown_content": "![Remote illustration](https://public-image.example/photo.png)",
        "template": (fixture_workspace / "draft.docx").as_posix(),
    }, headers=HEADERS)
    assert denied.status_code == 403
    registry.fetch_to_local.assert_not_awaited()
    assert not registered
    produced = rest_client.post(ENDPOINT, json={
        "markdown_content": f"![Unavailable]({(fixture_workspace / 'picture.png').as_posix()})",
        "template": "default.docx",
    }, headers=HEADERS)
    assert produced.status_code == 200 and produced.json()["success"]
    sandbox_guard.assert_not_called()
    doc = Document(registered[0]["path"])
    assert [paragraph.text for paragraph in doc.paragraphs] == ["Unavailable"]
    assert not doc.inline_shapes


def test_rest_publishes_native_docx_with_owned_reference_and_unique_physical_name(
    rest_client, word_storage, registered
):
    own = _reference(
        word_storage / "tenants" / "acme" / "conversation" / "file_reference.docx", "Acme stationery"
    )
    photo = own.with_name("photo.png")
    photo.write_bytes(PNG)
    request = {
        "markdown_content": f"# Result\n\n![Figure]({photo.as_posix()})\n\n| A |\n|---|\n| 值 |",
        "template": "file_reference",
        "filename": "../交付?.DOCX",
        "title": "Sample",
    }
    first, second = [rest_client.post(ENDPOINT, json=request, headers=HEADERS) for _ in range(2)]
    assert first.status_code == second.status_code == 200
    a, b = first.json(), second.json()
    assert a["success"] and b["success"], (a, b)
    assert a["file_id"] != b["file_id"] and a["file_path"] != b["file_path"]
    assert a["download_url"] == f"/api/files/{a['file_id']}/download"
    metadata = registered[0]
    assert metadata["verify"] is True
    assert metadata["identity"] == {"tenant_id": "acme", "user_id": "user-a"}
    assert metadata["display_name"] == "交付.docx"
    assert Path(a["file_path"]).parent == own.parent
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user-a")):
        resolved = resolve_delivery_file_info(a["file_id"], {"path": a["file_path"]})
    restored = Document(resolved["path"])
    assert a["file_size"] == Path(resolved["path"]).stat().st_size
    assert restored.core_properties.title == "Sample"
    assert restored.styles["Heading 1"].font.size == Pt(23)
    with ZipFile(resolved["path"]) as archive:
        assert not any(name.startswith("word/header") for name in archive.namelist())
    assert "Old template body" not in [p.text for p in restored.paragraphs]
    assert restored.tables[0].cell(1, 0).text == "值"
    assert len(restored.inline_shapes) == 1


@pytest.mark.parametrize(("requested_name", "display_name"), [
    (None, "document.docx"),
    ("CON.DOCX", "_CON.docx"),
])
def test_rest_registers_a_portable_word_display_name(
    rest_client, word_storage, registered, requested_name, display_name,
):
    body = {"markdown_content": "# Result"}
    if requested_name is not None:
        body["filename"] = requested_name
    response = rest_client.post(ENDPOINT, json=body, headers=HEADERS)
    assert response.status_code == 200 and response.json()["success"]
    assert registered[0]["display_name"] == display_name


def test_rest_requires_authentication_and_rejects_cross_tenant_references(
    rest_client, word_storage, registered
):
    base = {"markdown_content": "# draft"}
    assert rest_client.post(ENDPOINT, json=base).status_code == 401
    for relative in ("tenants/other/conversation/file_foreign.docx", "uploads/other/file_legacy.docx"):
        foreign = _reference(word_storage / relative, "Other tenant")
        for reference in (str(foreign), foreign.stem):
            response = rest_client.post(ENDPOINT, json={**base, "template": reference}, headers=HEADERS)
            assert response.status_code == 403
    assert not registered


def test_rest_removes_artifact_when_delivery_is_not_registered(rest_client, word_storage, monkeypatch):
    def failed(path, **metadata):
        assert path.is_file() and metadata["verify"]
        raise RuntimeError("fixture registration failure")

    monkeypatch.setattr(download_registry, "register_download_metadata", failed)
    response = rest_client.post(ENDPOINT, json={"markdown_content": "# draft"}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["success"] is False
    assert "download_url" not in response.json()
    assert list(word_storage.rglob("*.docx")) == []


def test_rest_keeps_remote_image_examples_without_fetching(rest_client, word_storage, registered, monkeypatch):
    downloaded = word_storage / "downloaded.png"
    downloaded.write_bytes(PNG)
    registry = image_asset.ImageRegistry()
    fetch = AsyncMock(return_value=MagicMock(file_id="file_downloaded"))
    monkeypatch.setattr(registry, "fetch_to_local", fetch)
    monkeypatch.setattr(registry, "resolve_local_path", AsyncMock(return_value=downloaded))
    monkeypatch.setattr(image_asset, "get_image_registry", lambda: registry)
    example = "![example](https://code-example.invalid/example.png)"
    response = rest_client.post(
        ENDPOINT, json={"markdown_content": f"# Code\n\n```md\n{example}\n```"}, headers=HEADERS,
    )
    assert response.status_code == 200 and response.json()["success"]
    fetch.assert_not_awaited()
    doc = Document(registered[0]["path"])
    assert example in [p.text for p in doc.paragraphs]
    assert not doc.inline_shapes


def test_rest_keeps_foreign_file_id_examples_without_exposing_paths(
    rest_client, word_storage, registered, memory_redis, monkeypatch,
):
    foreign = word_storage / "tenants" / "other" / "images" / "file_secretcode.png"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(PNG)
    file_id = foreign.stem
    memory_redis.hset(memory_redis.make_key("uploaded_file", file_id), mapping={
        "file_id": file_id, "path": str(foreign), "source": "user_upload", "usage": "embedded",
    })
    asset_lookup = MagicMock(return_value=None)
    monkeypatch.setattr(asset_store, "get_file_asset", asset_lookup)
    example = f'<img src="file_id:{file_id}" alt="sample" />'
    response = rest_client.post(
        ENDPOINT, json={"markdown_content": f"# Code\n\n```html\n{example}\n```"}, headers=HEADERS,
    )
    assert response.status_code == 200 and response.json()["success"]
    doc = Document(registered[0]["path"])
    paragraphs = [p.text for p in doc.paragraphs]
    assert example in paragraphs
    assert str(foreign) not in "\n".join(paragraphs)
    asset_lookup.assert_not_called()
    assert not doc.inline_shapes


def test_rest_fetches_shared_destination_once_and_keeps_code_spans(
    rest_client, word_storage, registered, monkeypatch,
):
    downloaded = word_storage / "tenants" / "acme" / "images" / "file_downloaded.png"
    downloaded.parent.mkdir(parents=True)
    downloaded.write_bytes(PNG)
    image_url = "https://public-image.example/photo.png"
    example = f"![example]({image_url})"
    remote_ref = object()
    registry = MagicMock(
        fetch_to_local=AsyncMock(return_value=remote_ref),
        resolve_local_path=AsyncMock(return_value=downloaded),
    )
    monkeypatch.setattr(image_asset, "get_image_registry", lambda: registry)
    content = f"# Images\n\n{example}\n\n```md\n{example}\n```\n\nInline `{example}` is unchanged."
    response = rest_client.post(ENDPOINT, json={"markdown_content": content}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["success"]
    registry.fetch_to_local.assert_awaited_once_with(
        image_url, tenant_id="acme", user_id="user-a", public_only=True,
    )
    registry.resolve_local_path.assert_awaited_once_with(remote_ref)
    doc = Document(registered[0]["path"])
    assert len(doc.inline_shapes) == 1
    assert example in [p.text for p in doc.paragraphs]
    assert f"Inline {example} is unchanged." in [p.text for p in doc.paragraphs]


def test_rest_leaves_alt_without_connecting_to_nonpublic_image_host(
    rest_client, word_storage, registered, memory_redis, monkeypatch,
):
    from src.services.web_search import fetch

    monkeypatch.chdir(word_storage)
    monkeypatch.setattr(image_asset, "get_image_registry", image_asset.ImageRegistry)
    transport = MagicMock()
    monkeypatch.setattr(fetch.httpx, "AsyncClient", transport)
    response = rest_client.post(
        ENDPOINT, json={"markdown_content": "![Unavailable image](http://localhost/photo.png)"}, headers=HEADERS,
    )
    assert response.status_code == 200 and response.json()["success"]
    transport.assert_not_called()
    doc = Document(registered[0]["path"])
    assert [p.text for p in doc.paragraphs] == ["Unavailable image"]
    assert not doc.inline_shapes


@pytest.mark.asyncio
async def test_word_tool_embeds_owned_local_and_resolved_images_then_cp_delivers(
    word_storage, registered, memory_redis,
):
    owned = word_storage / "tenants" / "acme" / "conversation"
    owned.mkdir(parents=True)
    own_image = owned / "photo.png"
    own_image.write_bytes(PNG)
    external = word_storage / "uploads" / "other" / "secret.png"
    external.parent.mkdir(parents=True)
    external.write_bytes(PNG)
    for file_id, path in (("file_photo", own_image), ("file_secret", external)):
        memory_redis.hset(memory_redis.make_key("uploaded_file", file_id), mapping={
            "file_id": file_id, "path": str(path), "source": "user_upload", "usage": "embedded",
        })
    content = (
        f"# Outcome\n\n![Local]({own_image.as_posix()})\n\n![Owned asset](file_id:file_photo)\n\n"
        f"![Hidden raw]({external.as_posix()})\n\n![Hidden asset](file_id:file_secret)\n\n"
        "```text\n![example](/etc/passwd)\n```"
    )
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user-a")):
        result = await WordProcessTool().execute(
            instruction="将以下 Markdown 生成 Word 文档", content=content,
            content_type="markdown", output_name="Outcome.docx",
        )
        assert result["success"], result
        delivered = await CpTool().execute(
            source_file_path=result["file_path"], display_name="Outcome.docx",
        )
    assert delivered.get("download_url", "").endswith("/download"), delivered
    reopened = Document(registered[0]["path"])
    assert len(reopened.inline_shapes) == 2
    assert "Hidden raw" in [p.text for p in reopened.paragraphs]
    assert "Hidden asset" in [p.text for p in reopened.paragraphs]
    assert "![example](/etc/passwd)" in [p.text for p in reopened.paragraphs]
