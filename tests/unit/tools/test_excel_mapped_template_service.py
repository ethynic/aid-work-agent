"""显式映射的范围、类型和公式以真实工作簿为准。"""

from datetime import datetime
from hashlib import sha256
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "样表.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "报价"
    sheet["B3"] = "旧编号"
    sheet["D4"] = datetime(2020, 1, 1)
    sheet["D4"].number_format = "yyyy-mm-dd"
    sheet["B5"] = "旧标题"
    sheet.merge_cells("B5:C5")
    for row in (6, 7):
        sheet[f"A{row}"] = "旧样例"
        sheet[f"B{row}"] = 70
        sheet[f"C{row}"] = 90
        sheet[f"D{row}"] = f"=B{row}*C{row}"
        sheet[f"A{row}"].fill = PatternFill(fill_type="solid", fgColor="FFF570")
        sheet.row_dimensions[row].height = 20
    sheet["D8"] = "=SUM(D6:D7)"
    sheet["A10"] = "备注"
    sheet["A11"] = "删除的旧意见"
    report = workbook.create_sheet("外部 汇总")
    report["B4"] = "='报价'!$D$8"
    report["B5"] = '=IF(1=1,"报价!D8","")'
    report["B6"] = "=1"
    workbook.save(path)
    workbook.close()
    return path


def mapping_for(source):
    return {
        "template_sha256": sha256(source.read_bytes()).hexdigest(),
        "fields": {
            "code": {"sheet": "报价", "cell": "B3", "type": "text", "required": True},
            "day": {"sheet": "报价", "cell": "D4", "type": "date"},
            "title": {"sheet": "报价", "cell": "B5"},
            "remarks": {"sheet": "报价", "cell": "A11"},
        },
        "tables": {
            "lines": {
                "sheet": "报价", "area": "A6:D7", "sample_rows": [6, 7], "resize": "whole_rows",
                "columns": {"item": "A", "quantity": "B", "price": "C"},
                "column_actions": {"D": "keep_formula"},
                "empty_rows": "keep_blank",
            },
        },
    }


@pytest.mark.parametrize("items", [
    [{"item": "一", "quantity": 3, "price": 350}],
    [{"item": "一", "quantity": 2, "price": 500}, {"item": "二", "quantity": 1, "price": 800},
     {"item": "三", "quantity": 1, "price": 600}],
    [],
])
def test_grow_shrink_and_empty_preserve_types_merges_and_cross_sheet_refs(source, tmp_path, items):
    from src.services.excel import fill_template

    before = source.read_bytes()
    mapping = mapping_for(source)
    data = {"fields": {"code": "000123", "day": "2026-12-01", "title": "=这是文字"}, "tables": {"lines": items}}
    result = fill_template(source, mapping, data, output_dir=tmp_path, output_name="成品.xlsx")

    assert result["success"], result
    assert result["table_row_counts"] == {"lines": len(items)}
    assert result["formula_status"] == "pending_recalculation"
    assert source.read_bytes() == before
    output = load_workbook(result["file_path"])
    sheet = output["报价"]
    last = 5 + max(len(items), 1)
    assert sheet["B3"].value == "000123"
    assert (sheet["B5"].value, sheet["B5"].data_type) == ("=这是文字", "s")
    assert (sheet["D4"].value, sheet["D4"].number_format) == (datetime(2026, 12, 1), "yyyy-mm-dd")
    assert str(next(iter(sheet.merged_cells))) == "B5:C5"
    assert sheet[f"A{last + 3}"].value == "备注"
    assert sheet[f"A{last + 4}"].value is None
    for row, item in enumerate(items, 6):
        assert [sheet.cell(row, col).value for col in range(1, 4)] == list(item.values())
        assert sheet[f"D{row}"].value == f"=B{row}*C{row}"
        assert sheet[f"A{row}"].fill.fgColor.rgb == "00FFF570"
        assert sheet.row_dimensions[row].height == 20
    if not items:
        assert all(sheet.cell(6, col).value is None for col in range(1, 4))
    assert sheet[f"D{last + 1}"].value == f"=SUM(D6:D{last})"
    assert output["外部 汇总"]["B4"].value == f"='报价'!$D${last + 1}"
    assert output["外部 汇总"]["B5"].value == '=IF(1=1,"报价!D8","")'
    assert output.calculation.fullCalcOnLoad
    output.close()
    cached = load_workbook(result["file_path"], data_only=True, read_only=True)
    assert cached["外部 汇总"]["B4"].value is None
    cached.close()
    with ZipFile(source) as original, ZipFile(result["file_path"]) as artifact:
        for part in ("xl/styles.xml", "xl/theme/theme1.xml", "docProps/core.xml"):
            assert artifact.read(part) == original.read(part)


def test_inspect_returns_coordinate_facts(source):
    from src.services.excel import inspect_template

    result = inspect_template(source)
    assert result["success"], result
    assert result["template_sha256"] == sha256(source.read_bytes()).hexdigest()
    sheet = result["sheets"][0]
    assert sheet["name"] == "报价"
    assert sheet["merged_ranges"] == ["B5:C5"]
    assert any(region["area"] == "A6:D7" for region in sheet["detail_candidates"])
    assert any(formula["address"] == "D8" for formula in sheet["formulas"])


def test_errors_are_actionable_and_leave_no_product(source, tmp_path):
    from src.services.excel import fill_template

    mapping = mapping_for(source)
    data = {"fields": {}, "tables": {"lines": []}}
    directory = tmp_path / "out"
    missing = fill_template(source, mapping, data, output_dir=directory)
    assert missing["error_code"] == "missing_data"
    assert missing["field_path"] == "data.fields.code"

    data["fields"]["code"] = "0000"
    mapping["fields"]["title"]["cell"] = "C5"
    merged = fill_template(source, mapping, data, output_dir=directory)
    assert merged["error_code"] == "invalid_mapping"
    assert merged["field_path"] == "mapping.fields.title.cell"
    assert "B5" in merged["error"]

    mapping["template_sha256"] = "0" * 64
    assert fill_template(source, mapping, data, output_dir=directory)["error_code"] == "template_changed"
    assert not directory.exists()


def test_fixed_siblings_and_same_sheet_edit_plan_keep_real_layout(source, tmp_path):
    from src.services.excel import fill_template

    workbook = load_workbook(source)
    worksheet = workbook["报价"]
    worksheet["A12"] = "旧二"
    worksheet["A13"] = "旧二"
    worksheet["B12"] = 70
    worksheet["B13"] = 80
    worksheet["C12"] = "固定"
    worksheet["C13"] = "固定"
    worksheet["F10"] = "另一个固定备注"
    worksheet["A15"] = "下方标题"
    workbook["外部 汇总"]["C4"] = "='报价'!$B$13+'报价'!$D$8"
    workbook.save(source)
    workbook.close()
    mapping = mapping_for(source)
    mapping["tables"]["extra"] = {
        "sheet": "报价", "area": "A12:C13", "sample_rows": [12, 13], "resize": "whole_rows",
        "columns": {"item": "A", "quantity": "B"}, "column_actions": {"C": "keep_fixed"},
    }
    data = {"fields": {"code": "0007", "day": "2026-12-01"}, "tables": {
        "lines": [{"item": str(i), "quantity": 1, "price": 100} for i in range(3)],
        "extra": [{"item": "改为一行", "quantity": 0}],
    }}

    # 跨表的单格引用点不能被删成指向下方标题，故先诊断。
    result = fill_template(source, mapping, data, output_dir=tmp_path / "invalid")
    assert result["error_code"] == "unsupported_layout"
    assert (result["sheet"], result["cell"]) == ("外部 汇总", "C4")
    assert not (tmp_path / "invalid").exists()
    workbook = load_workbook(source)
    workbook["外部 汇总"]["C4"] = "=SUM('报价'!$B$12:$B$13)+'报价'!$D$8"
    workbook.save(source)
    workbook.close()
    mapping["template_sha256"] = sha256(source.read_bytes()).hexdigest()

    result = fill_template(source, mapping, data, output_dir=tmp_path)
    assert result["success"], result
    workbook = load_workbook(result["file_path"])
    output = workbook["报价"]
    assert (output["F11"].value, output["A13"].value, output["B13"].value, output["C13"].value) == (
        "另一个固定备注", "改为一行", 0, "固定",
    )
    assert output["A15"].value == "下方标题"
    assert workbook["外部 汇总"]["C4"].value == "=SUM('报价'!$B$13:$B$13)+'报价'!$D$9"
    workbook.close()

    mapping["tables"]["extra"].update(
        area="F6:G7", sample_rows=[6, 7], columns={"item": "F", "quantity": "G"}, column_actions={},
    )
    result = fill_template(source, mapping, data, output_dir=tmp_path / "invalid")
    assert result["error_code"] == "unsupported_layout"
    assert "并排" in result["error"]


def test_fixed_slot_cleans_only_writable_sample_and_reports_capacity(source, tmp_path):
    from src.services.excel import fill_template

    mapping = mapping_for(source)
    mapping["tables"]["lines"]["resize"] = "fixed"
    row = {"item": "保留一行", "quantity": 0, "price": 5}
    data = {"fields": {"code": "0000", "day": "2026-12-01"}, "tables": {"lines": [row]}}
    result = fill_template(source, mapping, data, output_dir=tmp_path)
    assert result["success"], result
    workbook = load_workbook(result["file_path"])
    sheet = workbook["报价"]
    assert tuple(sheet[f"{column}7"].value for column in "ABCD") == (None, None, None, "=B7*C7")
    workbook.close()

    data["tables"]["lines"] = [row] * 3
    result = fill_template(source, mapping, data, output_dir=tmp_path / "invalid")
    assert (result["error_code"], result["capacity"], result["actual_rows"]) == ("capacity_exceeded", 2, 3)
    assert result["field_path"] == "data.tables.lines"
    assert not (tmp_path / "invalid").exists()


def test_shared_formula_and_old_calculation_chain_are_migrated_together(source, tmp_path):
    from lxml import etree

    from src.services.excel import fill_template
    from src.services.excel.xlsx_package import CONTENT_TYPES_PART, tag

    sheet_part = "xl/worksheets/sheet1.xml"
    rel_part = "xl/_rels/workbook.xml.rels"
    calc_part = "xl/calcChain.xml"
    with ZipFile(source) as archive:
        parts = {part: archive.read(part) for part in archive.namelist()}
    sheet = etree.fromstring(parts[sheet_part])
    for row in (6, 7):
        cell = sheet.find(f".//{tag('c')}[@r='D{row}']")
        formula = cell.find(tag("f"))
        formula.attrib.update({"t": "shared", "si": "2"})
        if row == 6:
            formula.set("ref", "D6:D7")
        else:
            formula.text = None
        cell.find(tag("v")).text = "6300"
    parts[sheet_part] = etree.tostring(sheet)
    relations = etree.fromstring(parts[rel_part])
    pkg_rel = etree.QName(relations).namespace
    etree.SubElement(relations, f"{{{pkg_rel}}}Relationship", Id="rIdCalc",
                     Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain",
                     Target="calcChain.xml")
    parts[rel_part] = etree.tostring(relations)
    types = etree.fromstring(parts[CONTENT_TYPES_PART])
    content_type_ns = etree.QName(types).namespace
    etree.SubElement(types, f"{{{content_type_ns}}}Override", PartName="/xl/calcChain.xml",
                     ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml")
    parts[CONTENT_TYPES_PART] = etree.tostring(types)
    chain = etree.Element(tag("calcChain"))
    etree.SubElement(chain, tag("c"), r="D6", i="1")
    etree.SubElement(chain, tag("c"), r="D7", i="1")
    parts[calc_part] = etree.tostring(chain)
    with ZipFile(source, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)

    mapping = mapping_for(source)
    source_before = source.read_bytes()
    data = {"fields": {"code": "0010", "day": "2026-12-01"}, "tables": {"lines": [
        {"item": "测试", "quantity": 1, "price": 5} for _ in range(3)
    ]}}
    result = fill_template(source, mapping, data, output_dir=tmp_path)
    assert result["success"], result
    with ZipFile(result["file_path"]) as archive:
        assert calc_part not in archive.namelist()
        assert b"calcChain" not in archive.read(rel_part)
        assert b"calcChain" not in archive.read(CONTENT_TYPES_PART)
        actual_sheet = etree.fromstring(archive.read(sheet_part))
        assert all(formula.get("t") != "shared" for formula in actual_sheet.iter(tag("f")))
    workbook = load_workbook(result["file_path"])
    assert [workbook["报价"][f"D{i}"].value for i in (6, 7, 8, 9)] == [
        "=B6*C6", "=B7*C7", "=B8*C8", "=SUM(D6:D8)",
    ]
    workbook.close()
    assert source.read_bytes() == source_before


def test_mac_date_system_keeps_calendar_date_and_numeric_value(tmp_path):
    from openpyxl.utils.datetime import MAC_EPOCH, to_excel

    from src.services.excel import fill_template

    source = tmp_path / "date1904.xlsx"
    workbook = Workbook()
    workbook.epoch = MAC_EPOCH
    workbook.active["B1"] = datetime(2020, 1, 1)
    workbook.active["B1"].number_format = "yyyy-mm-dd"
    workbook.save(source)
    workbook.close()
    mapping = {"template_sha256": sha256(source.read_bytes()).hexdigest(), "fields": {
        "day": {"sheet": "Sheet", "cell": "B1", "type": "date"},
    }}
    result = fill_template(source, mapping, {"fields": {"day": "2026-12-01"}}, output_dir=tmp_path)
    assert result["success"], result
    workbook = load_workbook(result["file_path"])
    assert workbook.epoch == MAC_EPOCH
    assert workbook.active["B1"].value == datetime(2026, 12, 1)
    workbook.close()
    with ZipFile(result["file_path"]) as archive:
        assert f"<v>{to_excel(datetime(2026, 12, 1), MAC_EPOCH)}</v>".encode() in archive.read("xl/worksheets/sheet1.xml")


def test_empty_remove_preserves_fixed_content(tmp_path):
    from src.services.excel import fill_template

    source = tmp_path / "empty.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet["A2"] = "旧一"
    sheet["A3"] = "旧二"
    sheet["A4"] = "保留页脚"
    workbook.save(source)
    workbook.close()
    mapping = {
        "template_sha256": sha256(source.read_bytes()).hexdigest(),
        "tables": {"lines": {"sheet": "Sheet", "resize": "whole_rows", "area": "A2:A3",
                            "sample_rows": [2, 3], "columns": {"item": "A"}, "empty_rows": "remove"}},
    }
    result = fill_template(source, mapping, {"tables": {"lines": []}}, output_dir=tmp_path)
    assert result["success"], result
    workbook = load_workbook(result["file_path"])
    assert workbook.active["A2"].value == "保留页脚"
    assert len(workbook.active["A"]) == 2
    workbook.close()


def test_rebased_chart_source_and_untouched_chart_part_follow_layout(source, tmp_path):
    from openpyxl.chart import BarChart, Reference

    from src.services.excel import fill_template

    workbook = load_workbook(source)
    quote, summary = workbook["报价"], workbook["外部 汇总"]
    dependent = BarChart()
    dependent.add_data(Reference(quote, min_col=4, min_row=6, max_row=7))
    summary.add_chart(dependent, "D4")
    unchanged = BarChart()
    unchanged.add_data(Reference(summary, min_col=2, min_row=4, max_row=6))
    summary.add_chart(unchanged, "D16")
    workbook.save(source)
    workbook.close()

    result = fill_template(source, mapping_for(source), {
        "fields": {"code": "0"},
        "tables": {"lines": [{"item": "测试", "quantity": 1, "price": 3}] * 3},
    }, output_dir=tmp_path)
    assert result["success"], result
    with ZipFile(source) as original, ZipFile(result["file_path"]) as product:
        chart = "xl/charts/chart1.xml"
        assert b"$D$6:$D$7" in original.read(chart)
        assert b"$D$6:$D$8" in product.read(chart)
        for part in ("xl/charts/chart2.xml", "xl/drawings/drawing1.xml", "xl/drawings/_rels/drawing1.xml.rels"):
            assert product.read(part) == original.read(part)


def test_missing_required_fields_are_returned_in_one_round(source, tmp_path):
    from src.services.excel import fill_template

    mapping = mapping_for(source)
    mapping["fields"]["day"]["required"] = True
    result = fill_template(source, mapping, {}, output_dir=tmp_path / "invalid")

    assert result["error_code"] == "missing_data"
    assert [missing["field_path"] for missing in result["missing_fields"]] == [
        "data.fields.code", "data.fields.day", "data.tables.lines",
    ]
    assert not (tmp_path / "invalid").exists()


@pytest.fixture
def detail_formula_book(tmp_path):
    def create(sample_count, summary_formula=None):
        source = tmp_path / "subtotal-source.xlsx"
        workbook = Workbook()
        detail = workbook.active
        detail.title = "Detail"
        for row in range(2, 2 + sample_count):
            detail[f"A{row}"] = "Old example"
            detail[f"B{row}"], detail[f"C{row}"] = 1, 2
            detail[f"D{row}"] = f"=SUM(B{row}:C{row})"
        final = sample_count + 2
        detail[f"D{final}"] = f"=SUM(D2:D{final - 1})"
        detail[f"A{final}"] = "Total"
        report = workbook.create_sheet("Report")
        report["A1"] = summary_formula or f"=Detail!D{final}"
        report["A2"] = "=SUM(Detail!B2:C2)"
        workbook.create_sheet("Other")["B1"] = 7
        workbook["Other"]["B2"] = 11
        workbook.save(source)
        workbook.close()
        mapping = {"template_sha256": sha256(source.read_bytes()).hexdigest(), "tables": {"lines": {
            "sheet": "Detail", "area": f"A2:D{final - 1}", "sample_rows": list(range(2, final)),
            "resize": "whole_rows", "columns": {"label": "A", "left": "B", "right": "C"},
            "column_actions": {"D": "keep_formula"},
        }}}
        return source, mapping

    return create


def _fill_formula_book(source, mapping, directory, count):
    from src.services.excel import fill_template

    values = [(4, 8), (5, 13), (7, 15)]
    data = {"tables": {"lines": [
        {"label": str(index), "left": left, "right": right}
        for index, (left, right) in enumerate(values[:count])
    ]}}
    return fill_template(source, mapping, data, output_dir=directory)


@pytest.mark.parametrize("original,count", [(1, 3), (2, 3), (2, 1)])
def test_detail_row_sum_stays_horizontal_while_external_total_follows_resize(
    detail_formula_book, tmp_path, original, count,
):
    source, mapping = detail_formula_book(original)
    result = _fill_formula_book(source, mapping, tmp_path, count)

    assert result["success"], result
    output = load_workbook(result["file_path"])
    try:
        detail = output["Detail"]
        last = count + 1
        assert [detail[f"D{row}"].value for row in range(2, last + 1)] == [
            f"=SUM(B{row}:C{row})" for row in range(2, last + 1)
        ]
        assert detail[f"D{last + 1}"].value == f"=SUM(D2:D{last})"
        assert detail[f"A{last + 1}"].value == "Total"
        assert output["Report"]["A1"].value == f"=Detail!D{last + 1}"
        assert output["Report"]["A2"].value == "=SUM(Detail!B2:C2)"
        assert sum(detail[f"{col}{row}"].value for row in range(2, last + 1) for col in "BC") == (
            52 if count == 3 else 12
        )
    finally:
        output.close()


def test_explicit_single_cell_range_in_detail_formula_is_copied_row_by_row(detail_formula_book, tmp_path):
    source, mapping = detail_formula_book(1)
    workbook = load_workbook(source)
    workbook["Detail"]["D2"] = "=SUM(B2:B2)+C2"
    workbook.save(source)
    workbook.close()
    mapping["template_sha256"] = sha256(source.read_bytes()).hexdigest()

    result = _fill_formula_book(source, mapping, tmp_path, 3)
    assert result["success"], result
    output = load_workbook(result["file_path"])
    try:
        assert [output["Detail"][f"D{row}"].value for row in (2, 3, 4, 5)] == [
            "=SUM(B2:B2)+C2", "=SUM(B3:B3)+C3", "=SUM(B4:B4)+C4", "=SUM(D2:D4)",
        ]
    finally:
        output.close()


def test_single_sample_preserves_equivalent_horizontal_ranges_and_print_titles(detail_formula_book, tmp_path):
    source, mapping = detail_formula_book(1, '=COUNTIF(Detail!2:2,"ACTIVE")')
    workbook = load_workbook(source)
    workbook["Detail"].print_title_rows = "2:2"
    workbook["Report"]["A2"] = '=COUNTIF(Detail!A2:XFD2,"ACTIVE")'
    workbook.save(source)
    workbook.close()
    mapping["template_sha256"] = sha256(source.read_bytes()).hexdigest()

    result = _fill_formula_book(source, mapping, tmp_path, 3)

    assert result["success"], result
    output = load_workbook(result["file_path"])
    try:
        assert output["Report"]["A1"].value == '=COUNTIF(Detail!2:2,"ACTIVE")'
        assert output["Report"]["A2"].value == '=COUNTIF(Detail!A2:XFD2,"ACTIVE")'
        assert output["Detail"].print_title_rows == "$2:$2"
        assert output["Detail"]["D5"].value == "=SUM(D2:D4)"
    finally:
        output.close()


@pytest.mark.parametrize("formula, expected", [
    ("=SUM(Detail!B2:C3)", "=SUM(Detail!B2:C4)"),
    ("=SUM(Detail!B3:C3)", "=SUM(Detail!B3:C3)"),
    ("=SUM(Detail!B3:B3)", "=SUM(Detail!B3:B3)"),
    ("=Detail!D3", "=Detail!D3"),
    ("=SUM(OFFSET(Other!B1,0,0,2,1))", "=SUM(OFFSET(Other!B1,0,0,2,1))"),
    ("=SUM(OFFSET( Detail!B1, 0, 0, 2, 1 ))", "=SUM(OFFSET( Detail!B1, 0, 0, 2, 1 ))"),
    ("=INDEX(Other!B:B,2)", "=INDEX(Other!B:B,2)"),
    ("=INDEX({10;20;30},2)", "=INDEX({10;20;30},2)"),
    ('=INDEX({10,-20;TRUE,"text"},2,2)', '=INDEX({10,-20;TRUE,"text"},2,2)'),
    ('=INDIRECT("Other!B1")', '=INDIRECT("Other!B1")'),
    ("=INDEX(Detail!D:D,1)", "=INDEX(Detail!D:D,1)"),
    ("=INDEX(Detail!D4:D5,1)", "=INDEX(Detail!D5:D6,1)"),
])
def test_formula_references_retain_their_intent_when_detail_grows(
    detail_formula_book, tmp_path, formula, expected,
):
    source, mapping = detail_formula_book(2, formula)
    result = _fill_formula_book(source, mapping, tmp_path, 3)

    assert result["success"], result
    output = load_workbook(result["file_path"])
    try:
        assert output["Report"]["A1"].value == expected
    finally:
        output.close()


@pytest.mark.parametrize("function,formula", [
    ("INDEX", "=INDEX(Detail!D:D,4)"),
    ("INDEX", "=INDEX(IF(Other!B1,Detail!D:D,Other!B:B),4)"),
    ("OFFSET", "=OFFSET(Detail!D1,3,0)"),
    ("INDIRECT", '=INDIRECT("Detail!D4")'),
    ("INDIRECT", '=INDIRECT("Detail!"&"D4")'),
])
def test_positional_reference_that_would_retarget_never_publishes_product(
    detail_formula_book, tmp_path, function, formula,
):
    source, mapping = detail_formula_book(2, formula)
    destination = tmp_path / "must-not-exist"
    result = _fill_formula_book(source, mapping, destination, 3)

    assert result["error_code"] == "unsupported_layout", result
    assert function in result["error"]
    assert (result["sheet"], result["cell"]) == ("Report", "A1")
    assert not destination.exists()
