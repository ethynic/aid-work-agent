"""Exercise the public Word tool and cp on a real DOCX with scoped files."""

import json
from pathlib import Path

from docx import Document
import pytest

from src.tools.context import ToolExecutionContext, tool_execution_scope
from src.tools.file.cp_tool import CpTool
from src.tools.file.read_tool import ReadTool
from src.tools.word.word_process_tool import WordProcessTool


def _save_document(path, paragraphs):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    document.save(path)


@pytest.mark.asyncio
async def test_layout_file_id_inspect_fill_and_cp_publish_same_service_output(tmp_path, monkeypatch):
    from src.services.files import asset_store, download_registry

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(asset_store, "get_file_asset", lambda _: None)
    registration = {}

    def register(path, **metadata):
        registration.update(path=path, **metadata)

    monkeypatch.setattr(download_registry, "register_download_metadata", register)
    template = tmp_path / "tenants" / "acme" / "conversation" / "file_sample.docx"
    _save_document(template, ["Project:\tOLD CLIENT", "unchanged"])
    original = template.read_bytes()
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="tenant_acme", user_id="user")):
        checked = await tool.execute(layout_action="inspect", file_paths=["file_sample"])
        assert checked["success"], checked
        assert checked["anchors"][0]["text"] == "Project:\tOLD CLIENT"
        template_sha256 = checked["template_sha256"]
        plan = {
            "template_sha256": template_sha256, "sample_values": ["OLD CLIENT"],
            "fields": [{"key": "project", "required": True, "value": "NEW CLIENT",
                        "locators": [{"kind": "after_label", "label": "Project:"}]}],
        }
        first = await tool.execute(layout_action="fill", file_paths=["file_sample"],
                                   layout_plan=plan, output_name="../交付.docx")
        second = await tool.execute(layout_action="fill", file_paths=["file_sample"],
                                    layout_plan=plan, output_name="交付.docx")
        assert first["success"] and second["success"], (first, second)
        assert first["file_path"] != second["file_path"]
        assert Path(first["file_path"]).parent == template.parent
        assert first["file_name"] == "交付.docx"
        delivered = await CpTool().execute(source_file_path=first["file_path"], display_name=first["file_name"])
    assert "error" not in delivered, delivered
    assert delivered["download_url"].endswith("/download")
    assert registration["display_name"] == "交付.docx"
    assert [p.text for p in Document(registration["path"]).paragraphs] == ["Project:\tNEW CLIENT", "unchanged"]
    assert template.read_bytes() == original


@pytest.mark.asyncio
async def test_layout_inspect_spills_complete_anchors_to_readable_file(tmp_path, monkeypatch):
    from src.tools import _spill

    spill_dir = tmp_path / "spill"
    spill_dir.mkdir()
    monkeypatch.setattr(_spill, "_get_spill_dir", lambda: spill_dir)
    source = tmp_path / "large.docx"
    _save_document(source, [f"section {i:03d} " + ("x" * 80) for i in range(75)])
    inspected = await WordProcessTool().execute(layout_action="inspect", file_paths=[str(source)])
    assert inspected["success"] and inspected["truncated"]
    assert "file_path" not in inspected
    read_back = await ReadTool().execute(file_path=inspected["layout_content_file"], offset=366, limit=16)
    assert "error" not in read_back, read_back
    contents = json.loads(Path(inspected["layout_content_file"]).read_text(encoding="utf-8"))
    assert contents["anchors"][-1]["coord"] == "P074"
    assert "section 074" in read_back["content"]


@pytest.mark.asyncio
async def test_layout_rejects_unowned_attachments_and_non_docx_and_sanitizes_reports(tmp_path, monkeypatch):
    from src.services.files import asset_store

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(asset_store, "get_file_asset", lambda _: None)
    foreign = tmp_path / "tenants" / "other" / "conversation" / "file_foreign.docx"
    foreign_legacy = tmp_path / "uploads" / "other" / "file_legacy.docx"
    source = tmp_path / "source.docx"
    pdf = tmp_path / "wrong.pdf"
    _save_document(foreign, ["foreign"])
    _save_document(foreign_legacy, ["foreign legacy"])
    _save_document(source, ["Project: OLD CLIENT"])
    _save_document(pdf, ["wrong suffix"])
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        for filename in (str(foreign), "file_foreign", str(foreign_legacy)):
            rejected = await tool.execute(layout_action="inspect", file_paths=[filename])
            assert rejected == {"success": False, "error": "样版不可访问，请使用当前会话中已授权的文件。"}
        assert (await tool.execute(layout_action="inspect", file_paths=[str(pdf)]))["success"] is False
        assert (await tool.execute(layout_action="inspect", file_paths=[str(source), str(source)]))["success"] is False
        assert (await tool.execute(layout_action="fill", file_paths=[str(source)]))["success"] is False
        result = await tool.execute(layout_action="fill", file_paths=[str(source)], layout_plan={
            "fields": [{"key": "project", "value": "Sample", "locators": [{"text": "internal raw selector"}]}],
        })
    assert not result["success"]
    assert result["error_codes"] == ["unmatched_locators"]
    assert result["unmatched_locators"] == [{"field": "project", "index": 0}]
    assert "internal raw selector" not in json.dumps(result)
    assert "file_path" not in result


def test_waiting_policy_only_matches_layout_fill():
    tool = WordProcessTool()
    assert tool.get_user_feedback({"layout_action": "fill"}).start_message == (
        "正在按模板生成 Word 文档，可能需要一些时间，请耐心等待。"
    )
    assert tool.get_user_feedback({"layout_action": "inspect"}) is None
    assert tool.get_user_feedback({"context": "导出 Word"}) is None
