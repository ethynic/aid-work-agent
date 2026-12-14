"""Exercise the public Word tool and cp on a real DOCX with scoped files."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from docx import Document
from docx.shared import Inches, Pt
import pytest

from src.tools.context import ToolExecutionContext, tool_execution_scope
from src.tools.file.cp_tool import CpTool
from src.tools.file.read_tool import ReadTool
from src.tools.word.word_process_tool import WordProcessTool
from tests.unit.test_doc_layout_clone import SCRIPTS, _run


CLONE_REQUEST = "请用我上传的 Word 文档作为模板，保持原版式，只换内容。"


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
        checked = await tool.execute(instruction=CLONE_REQUEST, file_paths=["file_sample"])
        assert checked["success"], checked
        assert checked["operation"] == "layout_inspect"
        assert len(checked["template_sha256"]) == 64
        bold_body = checked["anchors"][0]["locator"]
        assert bold_body == {"kind": "paragraph", "where": "body", "paragraph_index": 0, "index": 0,
                             "expected_text": "Project:\tOLD CLIENT / fixed"}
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
        first = await tool.execute(layout_action="fill", template_file="file_sample", instruction=CLONE_REQUEST,
                                   layout_plan=plan, output_name="../交付.docx")
        second = await tool.execute(layout_action="fill", file_paths=["file_sample"],
                                    layout_plan=plan, output_name="交付.docx")
        assert first["success"] and second["success"], (first, second)
        assert first["file_path"] != second["file_path"]
        assert Path(first["file_path"]).parent == template.parent
        assert first["file_name"] == "交付.docx"
        assert first["content_verified"] is True
        assert first["layout"] == {"identical": True, "difference_count": 0}
        assert {"field": "project", "index": 0, "actual_count": 1, "locations": ["P000"]} in first["matches"]
        assert first["tables"] == [{"table": 0, "rows_before": 3, "rows_after": 4, "items": 2}]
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
    paragraphs = [f"section {i:03d} " + ("x" * 80) for i in range(75)]
    paragraphs[-1] += " {{owner}}"
    _save_document(source, paragraphs)
    inspected = await WordProcessTool().execute(layout_action="inspect", file_paths=[str(source)])
    assert inspected["success"] and inspected["truncated"]
    assert "file_path" not in inspected
    serialized = Path(inspected["layout_content_file"]).read_text(encoding="utf-8")
    full = json.loads(serialized)
    last = full["anchors"][-1]
    assert last["coord"] == "P074" and last["locator"]["index"] == 74
    assert [(item["coord"], item["name"]) for item in full["placeholders"]] == [("P074", "owner")]
    offset = next(i for i, line in enumerate(serialized.splitlines(), start=1) if '"coord": "P074"' in line)
    read_back = await ReadTool().execute(file_path=inspected["layout_content_file"], offset=offset, limit=16)
    assert "error" not in read_back, read_back
    assert "section 074" in read_back["content"]
    assert '"expected_text"' in read_back["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_order", [True, False])
@pytest.mark.parametrize("sample_count", [1, 120])
async def test_layout_fill_reports_omitted_placeholders_and_business_samples(
    tmp_path, monkeypatch, missing_order, sample_count,
):
    from src.tools import _spill

    spill_dir = tmp_path / "spill"
    spill_dir.mkdir()
    monkeypatch.setattr(_spill, "_get_spill_dir", lambda: spill_dir)
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    sample = "100,000 %"
    source = tmp_path / "source.docx"
    _save_document(source, ["Company: {{company}}", "Order: {{order}}"]
                   + [f"Contract total: {sample}"] * sample_count + ["[policy]"])
    original = source.read_bytes()
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        inspected = await tool.execute(layout_action="inspect", file_paths=[str(source)])
        contents = inspected
        if inspected.get("truncated"):
            contents = json.loads(Path(inspected["layout_content_file"]).read_text(encoding="utf-8"))
        values = {"company": "Acme"} if missing_order else {"company": "Acme", "order": "ORD-27"}
        result = await tool.execute(layout_action="fill", file_paths=[str(source)], layout_plan={
            "template_sha256": inspected["template_sha256"],
            "fields": [
                {"key": item["name"], "value": values[item["name"]], "locators": [item["locator"]]}
                for item in contents["placeholders"] if item["name"] in values
            ],
        })
    if missing_order:
        assert not result["success"] and result["error_codes"] == ["unfilled_placeholders"], result
        assert result["unfilled_placeholders"] == [
            {"name": "order", "syntax": "double_brace", "coord": "P001", "count": 1},
        ]
        assert "file_path" not in result
        assert not list((tmp_path / "tenants" / "acme" / "conversation").glob("*.docx"))
    else:
        assert result["success"] and Document(result["file_path"]).paragraphs[1].text == "Order: ORD-27"
    assert result["possible_unfilled_placeholders"] == [
        {"name": "policy", "syntax": "square_bracket", "coord": f"P{sample_count + 2:03d}", "count": 1},
    ]
    assert result["suspected_sample_locations"][0] == {"coord": "P002", "count": 1}
    assert result["suspected_sample_count"] == sample_count and sample not in json.dumps(result)
    if sample_count > 1:
        diagnostic_content_file = result["diagnostic_content_file"]
        serialized = Path(diagnostic_content_file).read_text(encoding="utf-8")
        assert sample not in serialized
        full = json.loads(serialized)
        assert len(full["suspected_sample_locations"]) == sample_count
        assert full["suspected_sample_locations"][-1] == {"coord": "P121", "count": 1}
        index = next(i for i, line in enumerate(serialized.splitlines(), start=1) if '"coord": "P121"' in line)
        page = await ReadTool().execute(file_path=diagnostic_content_file, offset=index, limit=2)
        assert '"coord": "P121"' in page["content"] and sample not in page["content"]
    else:
        assert "diagnostic_content_file" not in result
    assert source.read_bytes() == original


@pytest.mark.asyncio
@pytest.mark.parametrize("edit", [
    "prefix", "suffix", "whole_normalize", "inner_normalize", "partial_normalize", "retained_with_new_copy",
])
async def test_layout_fill_detects_marker_preserved_by_partial_or_normalizing_write(tmp_path, monkeypatch, edit):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    source = tmp_path / "source.docx"
    doc = Document()
    spaced = edit in {"whole_normalize", "inner_normalize", "partial_normalize"}
    para = doc.add_paragraph("Order: {{ or" if spaced else "Order: {{or")
    para.add_run("der }}" if spaced else "der}}").bold = True
    doc.save(source)
    original = source.read_bytes()
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        inspected = await tool.execute(layout_action="inspect", file_paths=[str(source)])
        if edit in {"whole_normalize", "retained_with_new_copy"}:
            locator = inspected["anchors"][0]["locator"]
            value = "Order: {{order}}" if spaced else "Notes: {{order}} / Order: {{order}}"
        else:
            text, value = {
                "prefix": ("Order: {{", "Reference: {{"),
                "suffix": ("order}}", "order}} (see annex)"),
                "inner_normalize": (" order ", "order"),
                "partial_normalize": ("Order: {{ or", "Reference: {{or"),
            }[edit]
            locator = {"kind": "literal", "where": "body", "paragraph_index": 0, "text": text, "expected_count": 1}
        result = await tool.execute(layout_action="fill", file_paths=[str(source)], layout_plan={
            "template_sha256": inspected["template_sha256"],
            "fields": [{"key": "order", "value": value, "locators": [locator]}],
        })
    assert not result["success"] and result["error_codes"] == ["unfilled_placeholders"], result
    assert result["unfilled_placeholders"] == [
        {"name": "order", "syntax": "double_brace", "coord": "P000", "count": 1},
    ]
    assert "file_path" not in result
    assert not list((tmp_path / "tenants" / "acme" / "conversation").glob("*.docx"))
    assert source.read_bytes() == original


@pytest.mark.asyncio
@pytest.mark.parametrize("residue_paragraphs", [1, 90])
async def test_layout_residue_diagnostics_are_readable_without_echoing_sample(tmp_path, monkeypatch, residue_paragraphs):
    from src.tools import _spill

    spill_dir = tmp_path / "spill"
    spill_dir.mkdir()
    monkeypatch.setattr(_spill, "_get_spill_dir", lambda: spill_dir)
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    sample = "Private example client"
    source = tmp_path / "source.docx"
    _save_document(source, ["Project {{owner}}"] + [sample] * residue_paragraphs)
    original = source.read_bytes()
    tool = WordProcessTool()
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        inspected = await tool.execute(layout_action="inspect", file_paths=[str(source)])
        contents = inspected
        if inspected.get("truncated"):
            contents = json.loads(Path(inspected["layout_content_file"]).read_text(encoding="utf-8"))
        locator = contents["placeholders"][0]["locator"]
        plan = {"template_sha256": inspected["template_sha256"], "sample_values": [sample], "fields": [
            {"key": "owner", "value": "New client", "locators": [locator]},
        ]}
        rejected = await tool.execute(layout_action="fill", file_paths=[str(source)], layout_plan=plan)
        assert not rejected["success"] and rejected["error_codes"] == ["sample_residue"], rejected
        assert rejected["sample_residue_count"] == residue_paragraphs
        assert rejected["sample_residue_locations"][0] == {"sample_index": 0, "coord": "P001", "count": 1}
        assert "file_path" not in rejected and sample not in json.dumps(rejected)
        assert not list((tmp_path / "tenants" / "acme" / "conversation").glob("*.docx"))

        if residue_paragraphs > 1:
            assert rejected["diagnostics_truncated"] and len(rejected["sample_residue_locations"]) == 10
            diagnostic_file = rejected["diagnostic_content_file"]
            diagnostic_json = Path(diagnostic_file).read_text(encoding="utf-8")
            assert sample not in diagnostic_json
            locations = json.loads(diagnostic_json)["sample_residue_locations"]
            assert len(locations) == residue_paragraphs and locations[-1]["coord"] == "P090"
            offset = next(i for i, line in enumerate(diagnostic_json.splitlines(), 1) if '"coord": "P090"' in line)
            page = await ReadTool().execute(file_path=diagnostic_file, offset=offset, limit=2)
            assert '"coord": "P090"' in page["content"] and sample not in page["content"]
        else:
            assert "diagnostic_content_file" not in rejected

        plan["fields"].append({"key": "sample", "value": "Current client", "locators": [
            {"text": sample, "expected_count": residue_paragraphs},
        ]})
        filled = await tool.execute(layout_action="fill", file_paths=[str(source)], layout_plan=plan)
    assert filled["success"], filled
    rendered = Document(filled["file_path"])
    assert rendered.paragraphs[0].text == "Project New client"
    assert all(p.text == "Current client" for p in rendered.paragraphs[1:])
    assert source.read_bytes() == original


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
            selected = await tool.execute(template_file=filename, file_paths=[str(source)])
            assert selected == rejected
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


@pytest.mark.asyncio
async def test_template_role_must_be_explicit_when_multiple_files_are_provided(tmp_path):
    template, data = tmp_path / "sample.docx", tmp_path / "data.docx"
    _save_document(template, ["{{Project}}"])
    _save_document(data, ["Supporting material"])
    tool = WordProcessTool()
    attachments = [str(data), str(template)]

    single = await tool.execute(context=CLONE_REQUEST, file_paths=[str(template)])
    needs_selection = await tool.execute(instruction=CLONE_REQUEST, file_paths=attachments,
                                         content=f"数据来源\n\n请指定 {template} 为模板")
    selected = await tool.execute(template_file=str(template), file_paths=attachments)

    assert single["operation"] == selected["operation"] == "layout_inspect"
    assert single["template_sha256"] == selected["template_sha256"]
    assert selected["anchors"][0]["text"] == "{{Project}}"
    assert needs_selection["success"] is False and "template_file" in needs_selection["error"]
    assert "file_path" not in needs_selection


@pytest.mark.asyncio
@pytest.mark.parametrize("instruction", [
    "请用上传的 Word 模板生成一份新的 Word，保留原有格式。",
    "请按附件的 Word 格式生成新的 Word，保留原有排版。",
    "照着附件这份 Word 生成一份新 Word，排版和结构保持一致。",
])
async def test_explicit_attachment_layout_requests_inspect_extensionless_file_id(instruction, tmp_path, monkeypatch):
    from src.services.files import asset_store

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(asset_store, "get_file_asset", lambda _: None)
    source = tmp_path / "tenants" / "acme" / "conversation" / "file_source.docx"
    _save_sample(source)
    tool = WordProcessTool()
    tool._get_router = Mock(side_effect=AssertionError("explicit template request should not require a model"))

    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        result = await tool.execute(instruction=instruction, file_paths=["file_source"],
                                    content_type="markdown", content="# New report\n\nNew value")

    assert result.get("operation") == "layout_inspect", result
    assert result["anchors"][0]["locator"]["expected_text"] == "Project:\tOLD CLIENT / fixed"
    assert "file_path" not in result
    tool._get_router.assert_not_called()


@pytest.mark.asyncio
async def test_layout_preflight_exposes_safe_counts_coordinates_and_rejects_wrong_template(tmp_path):
    template, other = tmp_path / "sample.docx", tmp_path / "other.docx"
    _save_document(template, ["PRIVATE SOURCE TEXT", "PRIVATE SOURCE TEXT"])
    _save_document(other, ["different sample"])
    tool = WordProcessTool()
    inspected = await tool.execute(template_file=str(template))
    plan = {"template_sha256": inspected["template_sha256"], "fields": [{
        "key": "project", "required": True, "value": "NEW VALUE", "locators": [
            {"kind": "literal", "text": "PRIVATE SOURCE TEXT", "expected_count": 1},
            {**inspected["anchors"][0]["locator"], "expected_text": "PRIVATE EXPECTED TEXT"},
        ],
    }]}
    rejected = await tool.execute(layout_action="fill", template_file=str(template), layout_plan=plan)
    wrong = await tool.execute(layout_action="fill", template_file=str(other), layout_plan=plan)

    assert not rejected["success"] and "file_path" not in rejected
    assert rejected["content_verified"] is False and rejected["layout"] is None
    assert rejected["diagnostics"] == [
        {"code": "unexpected_match_count", "field": "project", "index": 0,
         "expected_count": 1, "actual_count": 2, "locations": ["P000", "P001"]},
        {"code": "unexpected_source_text", "field": "project", "index": 1, "locations": ["P000"]},
    ]
    assert "PRIVATE" not in json.dumps(rejected)
    assert not wrong["success"] and "file_path" not in wrong
    assert wrong["error_codes"] == ["template_mismatch"]


@pytest.mark.asyncio
async def test_layout_tool_reports_malformed_coordinate_without_echoing_it(tmp_path):
    template = tmp_path / "sample.docx"
    _save_document(template, ["Sample"])

    result = await WordProcessTool().execute(layout_action="fill", template_file=str(template), layout_plan={
        "fields": [{"key": "target", "value": "New", "locators": [
            {"text": "Sample", "coord": {"part": "/word/document.xml", "private": "PRIVATE"}},
        ]}],
    })

    assert result["success"] is False and "file_path" not in result
    assert result["diagnostics"] == [{"code": "unknown_coordinate", "field": "target", "index": 0, "locations": []}]
    assert "PRIVATE" not in json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [
    {"fields": [{"key": "optional", "value": ""}]},
    {"fields": [{"key": "check", "value": "Verified", "locators": [
        {"kind": "literal", "coord": "P000", "text": "Absent", "expected_count": 0},
    ]}]},
])
async def test_layout_tool_rejects_plans_without_writes_and_can_retry(tmp_path, plan, monkeypatch):
    from src.core.storage import get_conversation_dir

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    template = tmp_path / "sample.docx"
    _save_document(template, ["Sample false, Sample zero"])
    original = template.read_bytes()
    tool = WordProcessTool()
    inspected = await tool.execute(template_file=str(template))
    conversation_dir = get_conversation_dir(tool._file_context().tenant_id)
    before = set(conversation_dir.glob("*.docx"))

    rejected = await tool.execute(layout_action="fill", template_file=str(template), layout_plan={
        "template_sha256": inspected["template_sha256"], **plan,
    })

    assert rejected["success"] is False and "file_path" not in rejected
    assert rejected["error_codes"] == ["no_effective_writes"] and rejected["fields_filled"] == 0
    assert set(conversation_dir.glob("*.docx")) == before

    correction = await tool.execute(layout_action="fill", template_file=str(template), layout_plan={
        "template_sha256": inspected["template_sha256"],
        "fields": [{"key": "optional", "value": None},
                   {"key": "flag", "value": False, "locators": [{"coord": "P000", "text": "Sample false"}]},
                   {"key": "zero", "value": 0, "locators": [{"coord": "P000", "text": "Sample zero"}]}],
    })
    assert correction["success"] and correction["fields_filled"] == 2, correction
    assert Document(correction["file_path"]).paragraphs[0].text == "False, 0"
    assert template.read_bytes() == original


@pytest.mark.asyncio
async def test_layout_tool_can_remove_sample_rows_without_text_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    template = tmp_path / "sample.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=1)
    table.cell(0, 0).text = "Header"
    table.cell(1, 0).text = "Sample row"
    doc.save(template)
    original = template.read_bytes()

    result = await WordProcessTool().execute(layout_action="fill", template_file=str(template), layout_plan={
        "tables": [{"table_index": 0, "sample_rows": [1], "rows": []}],
    })

    assert result["success"] and result["fields_filled"] == 0, result
    assert result["tables"] == [{"table": 0, "rows_before": 2, "rows_after": 1, "items": 0}]
    assert [row.cells[0].text for row in Document(result["file_path"]).tables[0].rows] == ["Header"]
    assert template.read_bytes() == original


@pytest.mark.asyncio
@pytest.mark.parametrize("read_request", [
    "请仅读取上传的 Word 文档，看看怎样将这份 Word 文档作为模板。",
    "我只是想读取附件，了解如何把这份 Word 文档作为模板。",
])
async def test_read_only_and_negated_clone_requests_preserve_existing_operations(read_request, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    sample = tmp_path / "original.docx"
    _save_document(sample, ["Original source contents"])
    tool = WordProcessTool()
    tool._router = SimpleNamespace(route=AsyncMock(return_value={"task": "read", "params": {}}))

    read = await tool.execute(instruction=read_request, file_paths=[str(sample)])
    assert read["success"] and "Original source contents" in read["content"]
    assert "file_path" not in read
    tool._router.route.assert_awaited_once_with(read_request, [str(sample)])

    request = "不要把上传的 Word 文档作为模板，请用内建样式生成新的 Word。"
    generated = await tool.execute(instruction=request, file_paths=[str(sample)], content_type="markdown",
                                   content=f"# New title\n\n{CLONE_REQUEST}")
    assert generated["success"] and "file_path" in generated
    assert [p.text for p in Document(generated["file_path"]).paragraphs] == ["New title", CLONE_REQUEST]
    tool._router.route.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("use_file_id", [False, True])
async def test_router_attachment_fallback_cannot_infer_a_style_reference_from_body(use_file_id, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    reference = tmp_path / "tenants" / "acme" / "conversation" / "file_style.docx"
    reference.parent.mkdir(parents=True)
    attachment = "file_style" if use_file_id else str(reference)
    sample = Document()
    sample.styles["Heading 1"].font.size = Pt(43)
    sample.save(reference)
    tool = WordProcessTool()
    route = AsyncMock(return_value={"task": "md_to_word", "params": {
        "template_file": str(reference), "template": str(reference),
    }})
    tool._router = SimpleNamespace(route=route)

    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        result = await tool.execute(instruction="根据资料生成 Word。", file_paths=[attachment],
                                    content=f"# Report\n\n{CLONE_REQUEST}", content_type="markdown")
    route.assert_awaited_once_with("根据资料生成 Word。", [attachment])
    assert result["success"] and "file_path" in result
    assert Document(result["file_path"]).styles["Heading 1"].font.size == Pt(20)

    route.return_value = {"task": "layout_inspect", "params": {"template_file": str(reference)}}
    ambiguous = await tool.execute(instruction="照原来的做一份。", file_paths=[attachment, "file_other"])
    assert not ambiguous["success"] and "template_file" in ambiguous["error"]

    route.reset_mock()
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        builtin = await tool.execute(instruction="请使用内建样式生成新的 Word。", file_paths=[attachment],
                                     content="# Explicit draft\n\nContent", content_type="markdown")
    route.assert_not_awaited()
    assert builtin["success"] and "file_path" in builtin
    assert Document(builtin["file_path"]).styles["Heading 1"].font.size == Pt(20)


def test_waiting_policy_only_matches_layout_fill():
    tool = WordProcessTool()
    assert tool.get_user_feedback({"layout_action": "fill"}).start_message == (
        "正在按模板生成 Word 文档，可能需要一些时间，请耐心等待。"
    )
    assert tool.get_user_feedback({"layout_action": "inspect"}) is None
    assert tool.get_user_feedback({"context": "导出 Word"}) is None
