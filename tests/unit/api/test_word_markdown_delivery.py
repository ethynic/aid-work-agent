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
