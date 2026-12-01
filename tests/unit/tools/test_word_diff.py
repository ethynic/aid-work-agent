"""Word 正文段落和顶层表格文本对比回归。"""

from docx import Document
import pytest

from src.tools.word.word_differ import diff

pytestmark = pytest.mark.tools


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
