"""Word 正文段落和顶层表格文本对比回归。"""

from pathlib import Path
from unittest.mock import AsyncMock

from docx import Document
import pytest

from src.tools.word.word_differ import diff
from src.tools.word.word_process_tool import WordProcessTool

pytestmark = pytest.mark.tools


@pytest.mark.parametrize(("old_text", "new_text", "change_type"), [
    (None, "新增内容", "added"),
    ("删除内容", None, "deleted"),
    ("修改前内容", "修改后内容", "modified"),
])
@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_diff_displays_first_paragraph_as_one_and_keeps_machine_index_zero(
    tmp_path, old_text, new_text, change_type, output_format,
):
    old, new = tmp_path / "old.docx", tmp_path / "new.docx"
    for path, paragraph in ((old, old_text), (new, new_text)):
        doc = Document()
        if paragraph is not None:
            doc.add_paragraph(paragraph)
        doc.add_paragraph("固定正文")
        doc.save(path)

    result = diff(old, new, output_format=output_format)

    assert result["success"] and result["change_count"] == 1
    assert result["changes"][0]["type"] == change_type and result["changes"][0]["index"] == 0
    assert "第1段" in result["diff_text"] and "第0段" not in result["diff_text"]


@pytest.mark.asyncio
async def test_diff_spilled_report_and_appendix_use_the_same_paragraph_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    old, new = tmp_path / "old.docx", tmp_path / "new.docx"
    for path, state in ((old, "修改前"), (new, "修改后")):
        doc = Document()
        for index in range(30):
            doc.add_paragraph(state * 35 + f"第{index + 1}处完整内容")
        doc.save(path)
    tool = WordProcessTool()
    monkeypatch.setattr(tool, "_resolve_task", AsyncMock(return_value={"task": "diff"}))

    result = await tool.execute(instruction="对比两个核对文档", file_paths=[str(old), str(new)])

    assert result["success"] and result["truncated"] and result["change_count"] == 30
    contents = Path(result["diff_file_path"]).read_text(encoding="utf-8")
    assert "\n第1段：" in contents and "\n第30段：" in contents
    assert "[1] modified | paragraph | 第1段" in contents
    assert "[30] modified | paragraph | 第30段" in contents
    assert "第0段" not in contents


def test_diff_multirow_table_reports_modified_cell(tmp_path):
    old, new = tmp_path / "old.docx", tmp_path / "new.docx"
    doc = Document()
    table = doc.add_table(rows=3, cols=2)
    table.cell(1, 1).text = "待确认"
    doc.save(old)
    table.cell(1, 1).text = "已确认"
    doc.save(new)

    result = diff(old, new, output_format="markdown")

    assert result["success"] is True
    assert result["change_count"] == 1
    assert result["changes"] == [{
        "type": "modified", "location": "table_cell", "table_index": 0,
        "row": 1, "col": 1, "old_text": "待确认", "new_text": "已确认",
    }]
    assert "表1，第2行第2列" in result["diff_text"]


@pytest.mark.parametrize("change_type", ["added", "deleted"])
@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_diff_reports_each_added_or_deleted_table_once(tmp_path, change_type, output_format):
    original, expanded = tmp_path / "original.docx", tmp_path / "expanded.docx"
    doc = Document()
    doc.add_table(rows=2, cols=1)
    doc.save(original)
    doc.add_table(rows=3, cols=1)
    doc.save(expanded)

    old, new = (original, expanded) if change_type == "added" else (expanded, original)
    result = diff(old, new, output_format=output_format)

    assert result["success"] is True
    assert result["change_count"] == 1
    assert result["changes"] == [{
        "type": change_type,
        "location": "table",
        "index": 1,
        "old_text": "删除表格 (3行)" if change_type == "deleted" else "",
        "new_text": "新增表格 (3行)" if change_type == "added" else "",
    }]
    table_change = "新增表格" if change_type == "added" else "删除表格"
    assert result["diff_text"].count(f"表2 {table_change} (3行)") == 1


def test_diff_summary_describes_text_scope_when_format_and_header_differ(tmp_path):
    old, new = tmp_path / "old.docx", tmp_path / "new.docx"
    doc = Document()
    run = doc.add_paragraph().add_run("正文")
    doc.sections[0].header.paragraphs[0].text = "旧页眉"
    doc.save(old)
    run.bold = True
    doc.sections[0].header.paragraphs[0].text = "新页眉"
    doc.save(new)

    result = diff(old, new)

    assert result["success"] is True
    assert result["change_count"] == 0
    assert result["summary"] == "正文段落和顶层表格单元格文本未发现差异"
