"""Exercise the public Word tool and cp on a real DOCX with scoped files."""

import json
from pathlib import Path

from docx import Document
from docx.shared import Inches
import pytest

from src.tools.context import ToolExecutionContext, tool_execution_scope
from src.tools.file.cp_tool import CpTool
from src.tools.file.read_tool import ReadTool
from src.tools.word.word_process_tool import WordProcessTool
from tests.unit.test_doc_layout_clone import SCRIPTS, _run


def _save_document(path, paragraphs):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    document.save(path)


def _save_sample(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    project = doc.add_paragraph("Project:")
    project.add_run("\tOLD ").bold = True
    project.add_run("CLIENT").italic = True
    project.add_run(" / fixed")
    doc.add_paragraph("unchanged")
    section = doc.sections[0]
    section.left_margin = Inches(1.25)
    section.header.paragraphs[0].text = "Prepared for OLD HEADER"
    table = doc.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    table.columns[0].width = Inches(2)
    for row, values in zip(table.rows, [
        ["Item", "Quantity", "Amount"], ["SAMPLE ITEM", "1", "19"], ["Total", "", "19"],
    ], strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    table.cell(1, 2).paragraphs[0].runs[0].italic = True
    doc.save(path)


def _legacy_fill(template, work_dir, fields, answers):
    work_dir.mkdir()
    prepared = _run([SCRIPTS / "prep.py", "--work", work_dir, "--templates", template], cwd=work_dir)
    assert prepared.returncode == 0, prepared.stderr
    prep = json.loads(prepared.stdout)
    assert "P000|Project:\\tOLD CLIENT / fixed" in prep["compact_dump"]
    assert "H0-0|Prepared for OLD HEADER" in prep["compact_dump"]
    assert prep["tables_schema"][0]["rows"] == 3
    analysis, output = work_dir / "analysis.json", work_dir / "filled.docx"
    analysis.write_text(json.dumps({
        "fields": fields,
        "list_tables": [{
            "table_index": 0, "sample_rows": [1], "footer_rows": [2],
            "columns": [
                {"col": 0, "key": "name"}, {"col": 1, "key": "quantity"},
                {"col": 2, "key": "amount", "formula": "quantity*unit_price"},
            ],
            "total_cells": [{"footer_index": 0, "col": 2, "formula": "sum:amount"}],
        }],
    }), encoding="utf-8")
    filled = _run([SCRIPTS / "fill_doc.py", prep["working_template"], analysis, "-", output,
                   "--cache-dir", work_dir / "cache", "--cache-key", prep["selected"]["hash"]],
                  stdin=json.dumps(answers, ensure_ascii=False), cwd=work_dir)
    assert filled.returncode == 0, filled.stdout + filled.stderr
    report = json.loads(filled.stdout)
    assert report["ok"] and report["layout"]["identical"], report
    return output


@pytest.mark.asyncio
async def test_layout_inspect_fill_and_cp_match_independent_skill_on_same_sample(tmp_path, monkeypatch):
    from src.services.files import asset_store, download_registry

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(asset_store, "get_file_asset", lambda _: None)
    registration = {}

    def register(path, **metadata):
        registration.update(path=path, **metadata)

    monkeypatch.setattr(download_registry, "register_download_metadata", register)
    template = tmp_path / "tenants" / "acme" / "conversation" / "file_sample.docx"
    _save_sample(template)
    original = template.read_bytes()
    answers = {"project": "NEW CLIENT", "header": "ACME", "items": [
        {"name": "Setup", "quantity": 2, "unit_price": 15},
        {"name": "Support", "quantity": 3, "unit_price": 25},
    ]}
    fields = [
        {"key": "project", "required": True, "locators": [
            {"kind": "literal", "where": "body", "paragraph_index": 0, "text": "OLD CLIENT"},
        ]},
        {"key": "header", "required": True, "locators": [
            {"kind": "literal", "where": "headerfooter", "text": "OLD HEADER"},
        ]},
    ]
    legacy = _legacy_fill(template, tmp_path / "legacy", fields, answers)
    amounts = [item["quantity"] * item["unit_price"] for item in answers["items"]]
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="tenant_acme", user_id="user")):
        checked = await tool.execute(layout_action="inspect", file_paths=["file_sample"])
        assert checked["success"], checked
        anchors = {anchor["coord"]: anchor["text"] for anchor in checked["anchors"]}
        assert anchors["P000"] == "Project:\tOLD CLIENT / fixed"
        assert anchors["H0-0"] == "Prepared for OLD HEADER"
        assert anchors["T0 R01 C00"] == "SAMPLE ITEM"
        assert checked["tables_schema"][0]["rows"] == 3
        plan = {
            "template_sha256": checked["template_sha256"],
            "sample_values": ["OLD CLIENT", "OLD HEADER", "SAMPLE ITEM"],
            "fields": [{**field, "value": answers[field["key"]]} for field in fields],
            "tables": [{
                "table_index": 0, "sample_rows": [1], "footer_rows": [2],
                "rows": [[{"col": 0, "value": item["name"]}, {"col": 1, "value": item["quantity"]},
                          {"col": 2, "value": amount}]
                         for item, amount in zip(answers["items"], amounts, strict=True)],
                "total_cells": [{"footer_index": 0, "col": 2, "value": sum(amounts)}],
            }],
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
    source = Document(template)
    for output in (legacy, registration["path"]):
        saved = Document(output)
        assert [p.text for p in saved.paragraphs] == ["Project:\tNEW CLIENT / fixed", "unchanged"]
        assert next(run for run in saved.paragraphs[0].runs if "NEW CLIENT" in run.text).bold
        assert saved.sections[0].header.paragraphs[0].text == "Prepared for ACME"
        assert saved.sections[0].left_margin == source.sections[0].left_margin
        table = saved.tables[0]
        assert table.style.name == source.tables[0].style.name
        assert table.columns[0].width == source.tables[0].columns[0].width
        assert [[cell.text for cell in row.cells] for row in table.rows] == [
            ["Item", "Quantity", "Amount"], ["Setup", "2", "30"], ["Support", "3", "75"], ["Total", "", "105"],
        ]
        assert all(table.cell(row, 2).paragraphs[0].runs[0].italic for row in (1, 2))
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
    assert not list((tmp_path / "tenants" / "acme" / "conversation").glob("*.docx"))


def test_waiting_policy_only_matches_layout_fill():
    tool = WordProcessTool()
    assert tool.get_user_feedback({"layout_action": "fill"}).start_message == (
        "正在按模板生成 Word 文档，可能需要一些时间，请耐心等待。"
    )
    assert tool.get_user_feedback({"layout_action": "inspect"}) is None
    assert tool.get_user_feedback({"context": "导出 Word"}) is None
