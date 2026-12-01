"""Excel 预览与区域回读应保留各自的坐标语义。"""

from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.styles import PatternFill

from src.tools.excel.excel_reader import read_sheet
from src.tools.file.excel_reader import ExcelReader


@pytest.fixture
def workbook_path(tmp_path):
    path = tmp_path / "位置.xlsx"
    workbook = Workbook()
    first = workbook.active
    first.title = "预览"
    first["A1"] = "第一张表"
    target = workbook.create_sheet("业务 表")
    workbook.active = target
    target.append(["名称", None, "金额"])
    target["A3"] = "桥梁"
    target["B3"] = "=7-7"
    target["C3"] = "=TRUE()"
    target["D3"] = "=1+1"
    target["E3"] = '=""'
    target["F3"] = "=1/0"
    target["A4"].fill = PatternFill(fill_type="solid", fgColor="FFFFFF")
    target["A5"] = "小计"
    target.merge_cells("A5:B6")
    workbook.save(path)
    workbook.close()

    # openpyxl 不计算公式。用文件已有缓存模拟 Excel 保存后的工作簿。
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    sheet_name = "xl/worksheets/sheet2.xml"
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    sheet = ElementTree.fromstring(parts[sheet_name])
    for address, formula_type, value in [
        ("B3", "n", "0"), ("C3", "b", "1"), ("E3", "str", None), ("F3", "e", "#DIV/0!"),
    ]:
        cell = sheet.find(f".//{namespace}c[@r='{address}']")
        cell.set("t", formula_type)
        cell.find(f"{namespace}v").text = value
    parts[sheet_name] = ElementTree.tostring(sheet)
    with ZipFile(path, "w") as archive:
        for name, part in parts.items():
            archive.writestr(name, part)
    return path


def test_legacy_document_selects_first_and_range_selects_active(workbook_path):
    reader = ExcelReader()
    document = reader.read_excel_document(workbook_path)
    selected = reader.read_excel_document(workbook_path, sheet_name="业务 表")
    missing = reader.read_excel_document(workbook_path, sheet_name="拼错")

    assert document["document_info"]["active_sheet"] == "业务 表"
    assert document["current_sheet"] == "预览"
    assert selected["current_sheet"] == "业务 表"
    assert selected["content"] == document["content"]
    assert selected["sheet_data"]["rows"][1] == [None] * 6
    assert missing == {"success": False, "error": "工作表不存在: 拼错，可用工作表: 预览, 业务 表"}

    result = read_sheet(workbook_path, sheet_name="拼错", cell_range="A1:D3", include_formulas=True)

    assert result == {
        "success": True,
        "file_name": workbook_path.name,
        "sheets": ["预览", "业务 表"],
        "active_sheet": "业务 表",
        "headers": ["名称", "", "金额", ""],
        "rows": [["桥梁", "=7-7", "=TRUE()", "=1+1"]],
        "row_count": 1,
        "column_count": 4,
        "merged_cells": [],
        "formulas": {"B3": "=7-7", "C3": "=TRUE()", "D3": "=1+1"},
    }


def test_legacy_single_cell_projects_the_same_header_as_single_cell_rectangle(workbook_path):
    single = read_sheet(workbook_path, cell_range="B3", include_formulas=True)
    rectangle = read_sheet(workbook_path, cell_range="B3:B3", include_formulas=True)

    assert single == rectangle
    assert single["headers"] == ["=7-7"]
    assert single["rows"] == []
    assert single["formulas"] == {"B3": "=7-7"}


def test_agent_read_wire_accepts_workbook_dates_in_both_projections(tmp_path):
    import json
    from datetime import date, time, timedelta
    from src.services.excel.legacy import read_tool_data

    path = tmp_path / "审批.xlsx"
    workbook = Workbook()
    workbook.active.append(["日期", "时间", "时长"])
    workbook.active.append([date(2026, 12, 14), time(9, 30), timedelta(days=1, seconds=6)])
    workbook.active["C2"].number_format = "[h]:mm:ss"
    workbook.save(path)
    workbook.close()

    preview = json.loads(json.dumps(read_tool_data(str(path), {})))
    expected = ["2026-12-14T00:00:00", "09:30:00", 86406.0]
    assert preview["sheet_data"]["rows"][1] == expected
    selected = json.loads(json.dumps(read_tool_data(str(path), {"range": "A1:C2"})))
    assert selected["headers"] == ["日期", "时间", "时长"]
    assert selected["rows"] == [expected]

    from src.services.excel import read_range
    precise = read_range(path, sheet_name="Sheet", cell_range="A2:C2")
    assert precise["cells"][2]["value"] == timedelta(days=1, seconds=6)


@pytest.mark.asyncio
async def test_file_read_formats_the_shared_document_preview(workbook_path):
    from src.services.excel import read_document
    from src.tools.file.read_tool import ReadTool

    expected = read_document(workbook_path)
    result = await ReadTool().execute(file_path=str(workbook_path))

    assert result["read_lines"] == result["total_lines"] == expected["total_lines"]
    assert [line.split("\t", 1)[1] for line in result["content"].splitlines()] == expected["content"].splitlines()


def test_precise_read_preserves_empty_positions_and_formula_cache(workbook_path):
    from src.services.excel import read_range

    result = read_range(workbook_path, sheet_name="业务 表", cell_range="$A$2:$F$3")

    assert result["success"], result
    assert result["sheet_name"] == "业务 表"
    assert result["range"] == "A2:F3"
    cells = result["cells"]
    assert [cell["address"] for cell in cells] == [
        "A2", "B2", "C2", "D2", "E2", "F2", "A3", "B3", "C3", "D3", "E3", "F3",
    ]
    assert all(cell["type"] == "blank" and cell["value"] is None for cell in cells[:6])
    assert (cells[6]["type"], cells[6]["value"]) == ("string", "桥梁")
    assert [
        (cell["type"], cell["value"], cell["formula"], cell["cache_status"])
        for cell in cells[7:]
    ] == [
        ("formula", 0, "=7-7", "available"),
        ("formula", True, "=TRUE()", "available"),
        ("formula", None, "=1+1", "unknown"),
        ("formula", "", '=""', "available"),
        ("formula", "#DIV/0!", "=1/0", "available"),
    ]
    assert cells[8]["value"] is True
    one = read_range(workbook_path, "业务 表", "D3")
    assert one["range"] == "D3"
    assert one["cells"] == [cells[9]]


def test_precise_read_distinguishes_styled_blank_and_merge_anchor(workbook_path):
    from src.services.excel import read_range

    result = read_range(workbook_path, "业务 表", "A4:B6")

    assert result["success"], result
    cells = {cell["address"]: cell for cell in result["cells"]}
    assert cells["A4"]["type"] == "blank"
    assert cells["A4"]["style_id"] > 0
    assert cells["B4"]["style_id"] == 0
    assert cells["A5"]["value"] == "小计"
    assert cells["A5"]["merge_anchor"] == "A5"
    assert (cells["B6"]["type"], cells["B6"]["value"], cells["B6"]["merge_anchor"]) == (
        "merged", None, "A5",
    )
    assert read_range(workbook_path, "业务 表", "B6")["cells"] == [cells["B6"]]
    assert read_range(workbook_path, "业务 表", "XFD1048576")["cells"][0]["type"] == "blank"


@pytest.mark.parametrize("address", ["A", "A:A", "A0", "A2:A1", "XFE1", "A1048577", "乙!A1"])
def test_precise_read_requires_finite_valid_excel_addresses(workbook_path, address):
    from src.services.excel import read_range

    result = read_range(workbook_path, "业务 表", address)

    assert not result["success"]
    assert "A1" in result["error"]


def test_new_projections_require_explicit_sheet_to_match(workbook_path):
    from src.services.excel import read_range

    for projection in ("cells", "table"):
        result = read_range(workbook_path, "拼错", "A1", projection=projection)
        assert not result["success"]
        assert "拼错" in result["error"]
        assert "预览, 业务 表" in result["error"]
        assert result["sheet_names"] == ["预览", "业务 表"]
    assert not read_range(workbook_path, cell_range="A1")["success"]


def test_coordinate_limit_counts_selected_cells_not_distance_from_origin(workbook_path, monkeypatch):
    import src.services.excel.range as range_reader

    monkeypatch.setattr(range_reader, "MAX_COORDINATE_CELLS", 2)

    result = range_reader.read_range(workbook_path, "业务 表", "A1048575:A1048576")
    assert [cell["address"] for cell in result["cells"]] == ["A1048575", "A1048576"]
    result = range_reader.read_range(workbook_path, "业务 表", "A1:B2")
    assert not result["success"]
    assert "拆分" in result["error"]


def test_preview_reports_empty_tail_and_precise_range_reaches_late_cell(tmp_path):
    from src.services.excel import read_document, read_range

    path = tmp_path / "长表.xlsx"
    workbook = Workbook()
    target = workbook.active
    target["A1"] = "名称"
    target["A2"] = "预览值"
    target["D1048576"] = "实际尾部数据"
    workbook.save(path)
    workbook.close()

    preview = read_document(path)
    assert preview["success"], preview
    assert "实际尾部数据" not in preview["content"]
    assert preview["scan"] == {
        "Sheet": {"declared_max_row": 1048576, "declared_max_column": 4,
                  "scanned_max_row": 202, "scanned_max_column": 4, "stop_reason": "empty_tail"}
    }
    assert ExcelReader().read_excel_document(path)["truncated"] is False
    precise = read_range(path, "Sheet", "D1048576")
    assert precise["success"], precise
    assert precise["cells"][0]["value"] == "实际尾部数据"


def test_format_boundary_matches_document_and_table_operations(workbook_path, tmp_path):
    from src.services.excel import read_document, read_range

    macro = tmp_path / "legacy.xlsm"
    with ZipFile(workbook_path) as archive, ZipFile(macro, "w") as macro_archive:
        for name in archive.namelist():
            part = archive.read(name)
            if name == "[Content_Types].xml":
                part = part.replace(
                    b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                    b"application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                )
            macro_archive.writestr(name, part)
    xls = tmp_path / "old.xls"
    xls.touch()
    csv = tmp_path / "资料.csv"
    csv.write_text("名称,价格\n桥梁,0\n道路,1\n", encoding="utf-8")

    assert not read_document(macro)["success"]
    assert "转换" in read_document(xls)["error"]
    assert not read_document(csv)["success"]
    assert "转换" in read_range(xls, projection="table")["error"]
    assert read_range(macro, "业务 表", "A3")["cells"][0]["value"] == "桥梁"
    assert read_range(csv, projection="table")["rows"] == [["桥梁", "0"], ["道路", "1"]]
    assert read_sheet(csv, sheet_name="随意", cell_range="A2")["row_count"] == 2
    assert not read_range(csv, "CSV", "A2")["success"]
