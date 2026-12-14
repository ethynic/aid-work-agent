"""Evaluate the service against a synthetic DOCX and independently read OOXML."""

from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches
from lxml import etree
import pytest

from src.services.word import fill_layout, inspect_layout


PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO"
    "+/W84AAAAASUVORK5CYII="
)
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _template(tmp_path):
    path = tmp_path / "template.docx"
    doc = Document()
    body = doc.add_paragraph("项目：")
    body.add_run("样例").bold = True
    body.add_run("项目").italic = True
    body.add_run("（固定）").add_picture(BytesIO(PNG), width=Inches(.15))
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), "section")
    run = OxmlElement("w:r")
    link_text = OxmlElement("w:t")
    link_text.text = "内部链接"
    run.append(link_text)
    link.append(run)
    body._p.append(link)
    doc.add_paragraph("备份：样例项目")
    doc.add_paragraph("编号 A-42；数量 9")
    doc.add_paragraph()
    doc.sections[0].header.paragraphs[0].text = "客户：样例甲"
    footer = doc.sections[0].footer.paragraphs[0]
    footer.text = "页码："
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    table = doc.add_table(rows=4, cols=3)
    table.style = "Table Grid"
    table.columns[0].width = Inches(.75)
    table.cell(0, 0).text = "名称"
    table.cell(0, 1).text = "合并列"
    table.cell(0, 2).text = "数量"
    table.cell(1, 0).merge(table.cell(1, 1)).text = "样例条目"
    table.cell(1, 2).text = "9"
    table.cell(1, 0).paragraphs[0].runs[0].italic = True
    table.cell(2, 0).text = "另一条样例"
    table.cell(3, 0).text = "合计"
    table.cell(3, 2).text = "9"
    doc.add_section(WD_SECTION_START.NEW_PAGE)
    doc.sections[-1].left_margin = Inches(1.2)
    doc.add_paragraph("第二节静态内容")
    doc.save(path)
    return path


def _plan(template, names):
    return {
        "template_sha256": sha256(template.read_bytes()).hexdigest(),
        "fields": [
            {"key": "project", "required": True, "value": "正式 Project",
             "locators": [{"kind": "literal", "text": "样例项目", "where": "body", "paragraph_index": 0}]},
            {"key": "number", "value": "B-7",
             "locators": [{"kind": "regex", "pattern": r"A-\d+", "where": "body"}]},
            {"key": "customer", "value": "新客户",
             "locators": [{"kind": "after_label", "label": "客户：", "where": "headerfooter",
                           "section": 0, "index": 0}]},
            {"key": "zero", "value": 0,
             "locators": [{"kind": "literal", "where": "body", "paragraph_index": 2, "text": "9"}]},
            {"key": "false", "value": False,
             "locators": [{"kind": "paragraph", "index": 3}]},
        ],
        "tables": [{
            "table_index": 0, "sample_rows": [1, 2], "footer_rows": [3],
            "rows": [[{"col": 0, "sample": "样例条目", "value": name},
                      {"col": 2, "sample": "9", "value": index}]
                     for index, name in enumerate(names, start=1)],
            "total_cells": [{"footer_index": 0, "col": 2, "sample": "9", "value": len(names)}],
        }],
        "sample_values": ["样例条目", "另一条样例", "样例甲"],
    }


def _xml(path, member="word/document.xml"):
    with ZipFile(path) as bundle:
        return etree.fromstring(bundle.read(member))


def _markup(root, xpath):
    return [etree.tostring(node, method="c14n", exclusive=True) for node in root.xpath(xpath, namespaces=NS)]


class TestContent:
    def test_inspect_exposes_actual_anchors_and_merged_grid(self, tmp_path):
        template = _template(tmp_path)
        source_bytes = template.read_bytes()
        result = inspect_layout(template)
        anchors = {anchor["coord"] for anchor in result["anchors"]}
        assert {"P000", "T0 R01 C00", "H0-0", "F0-0"} <= anchors
        assert "项目：样例项目" in result["text"]
        assert result["tables_schema"][0]["cols"] == 3
        assert result["structure"]["tables"][0]["rows"][1]["cells"][1]["merged"] is True
        assert result["template_sha256"] == sha256(source_bytes).hexdigest()
        assert template.read_bytes() == source_bytes

    @pytest.mark.parametrize("names", [[], ["一号"], ["一号", "二号", "三号"]])
    def test_content_fills_only_target_areas_and_expands_rows(self, tmp_path, names):
        template = _template(tmp_path)
        old = template.read_bytes()
        out = tmp_path / "result.docx"
        result = fill_layout(template, out, _plan(template, names))
        assert result["ok"] and result["content_verified"], result
        doc = Document(out)
        assert doc.paragraphs[0].text == "项目：正式 Project（固定）内部链接"
        assert doc.paragraphs[1].text == "备份：样例项目"
        assert doc.paragraphs[2].text == "编号 B-7；数量 0"
        assert doc.paragraphs[3].text == "False"
        assert doc.sections[0].header.paragraphs[0].text == "客户：新客户"
        rows = doc.tables[0].rows
        assert [row.cells[0].text for row in rows] == ["名称", *names, "合计"]
        assert rows[-1].cells[2].text == str(len(names))
        assert template.read_bytes() == old

    @pytest.mark.parametrize("error,plan_key", [
        ("template_mismatch", "template_sha256"),
        ("missing_required", "fields"),
        ("unmatched_locators", "cell_updates"),
        ("sample_residue", "sample_values"),
    ])
    def test_invalid_result_does_not_publish_output(self, tmp_path, error, plan_key):
        template = _template(tmp_path)
        out = tmp_path / "result.docx"
        out.write_bytes(b"previous result")
        values = {
            "template_sha256": "bad",
            "fields": [{"key": "missing", "required": True, "locators": []}],
            "cell_updates": [{"table": 0, "row": 3, "col": 2, "sample": "changed source", "value": 1}],
            "sample_values": ["样例甲"],
        }
        report = fill_layout(template, out, {plan_key: values[plan_key]})
        assert report["ok"] is False
        assert report["output"] is None
        assert any(item["code"] == error for item in report["errors"])
        assert out.read_bytes() == b"previous result"

    def test_sample_coordinates_required_and_static_cell_targets_exact_text(self, tmp_path):
        template = _template(tmp_path)
        out = tmp_path / "result.docx"
        report = fill_layout(template, out, {"fields": [{
            "key": "a", "value": "变更", "locators": [
                {"kind": "cell", "table": 0, "row": 3, "col": 0, "sample": "合计"},
            ],
        }]})
        assert report["ok"] is True
        assert Document(out).tables[0].cell(3, 0).text == "变更"

    def test_replacements_only_match_original_text_even_in_linked_headers(self, tmp_path):
        template = _template(tmp_path)
        out = tmp_path / "result.docx"
        loc = {"where": "headerfooter", "part": "header"}
        report = fill_layout(template, out, {"fields": [
            {"key": "customer", "value": "客户", "locators": [{**loc, "text": "样例甲"}]},
            {"key": "label", "value": "单位", "locators": [{**loc, "text": "客户"}]},
        ]})
        assert report["ok"], report
        saved = Document(out)
        assert len(saved.sections) == 2
        assert saved.sections[1].header.is_linked_to_previous
        assert saved.sections[0].header.paragraphs[0].text == "单位：客户"

    @pytest.mark.parametrize("separator", ["\t", "\n"])
    def test_after_label_fills_value_after_a_word_separator(self, tmp_path, separator):
        template, out = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        paragraph = doc.add_paragraph("Project:")
        paragraph.add_run(separator + "OLD CLIENT").bold = True
        doc.save(template)
        report = fill_layout(template, out, {"fields": [
            {"key": "project", "required": True, "value": "NEW CLIENT",
             "locators": [{"kind": "after_label", "label": "Project:", "where": "body"}]},
        ]})
        assert report["ok"], report
        paragraph = Document(out).paragraphs[0]
        assert paragraph.text == "Project:" + separator + "NEW CLIENT"
        assert paragraph.runs[1].bold

    def test_after_label_replaces_text_before_stop_and_preserves_word_controls(self, tmp_path):
        template, out = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        paragraph = doc.add_paragraph("Project:")
        paragraph.add_run("\tOLD CLIENT\nOld continuation; Notes: unchanged")
        doc.save(template)
        report = fill_layout(template, out, {"fields": [
            {"key": "project", "required": True, "value": "NEW CLIENT", "locators": [
                {"kind": "after_label", "label": "Project:", "stop": "; Notes:", "where": "body"},
            ]},
        ]})
        assert report["ok"], report
        assert Document(out).paragraphs[0].text == "Project:\tNEW CLIENT\n; Notes: unchanged"
        for xpath in ("//w:tab", "//w:br"):
            assert _markup(_xml(template), xpath) == _markup(_xml(out), xpath)

    @pytest.mark.parametrize("protected", ["field", "link", "drawing"])
    def test_after_label_without_editable_slot_does_not_cross_protected_markup(self, tmp_path, protected):
        template, out = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        paragraph = doc.add_paragraph("Project:")
        if protected == "field":
            field = OxmlElement("w:fldSimple")
            field.set(qn("w:instr"), "DATE")
            paragraph._p.append(field)
        elif protected == "link":
            link = OxmlElement("w:hyperlink")
            link.set(qn("w:anchor"), "section")
            paragraph._p.append(link)
        else:
            paragraph.add_run().add_picture(BytesIO(PNG), width=Inches(.15))
        paragraph.add_run("OLD CLIENT")
        doc.save(template)
        report = fill_layout(template, out, {"fields": [
            {"key": "project", "required": True, "value": "NEW CLIENT",
             "locators": [{"kind": "after_label", "label": "Project:", "where": "body"}]},
        ]})
        assert not report["ok"]
        assert report["unmatched_locators"][0]["field"] == "project"
        assert not out.exists()


class TestExactPlanning:
    def test_inspected_variables_reuse_exact_editable_matches_and_report_table_metadata(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        body = doc.add_paragraph("{{cli")
        body.add_run("ent}}").bold = True
        body.add_run(" / {{client}} [owner] {{[owner]}} [1] 50%-60% {{BLO")
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), " DATE ")
        field_run = OxmlElement("w:r")
        field_text = OxmlElement("w:t")
        field_text.text = "{{protected}}"
        field_run.append(field_text)
        field.append(field_run)
        body._p.append(field)
        body.add_run("CKED}}")

        table = doc.add_table(rows=3, cols=3)
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        disabled_header = OxmlElement("w:tblHeader")
        disabled_header.set(qn("w:val"), "0")
        table.rows[1]._tr.get_or_add_trPr().append(disabled_header)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "{{client}}"
        table.cell(0, 2).merge(table.cell(1, 2)).text = "{{client}}"
        table.cell(1, 0).text = "{{#items}}"
        table.cell(1, 1).text = "{{amount}}"
        table.cell(2, 0).text = "{{/items}}"
        doc.sections[0].header.paragraphs[0].text = "{{client}}"
        doc.add_section(WD_SECTION_START.NEW_PAGE)
        doc.save(source)
        original = source.read_bytes()

        inspection = inspect_layout(source)
        variables = inspection["placeholders"]
        assert {(item["coord"], item["name"]): item["count"] for item in variables} == {
            ("P000", "client"): 2, ("P000", "owner"): 1, ("P000", "[owner]"): 1,
            ("T0 R00 C00", "client"): 1, ("T0 R00 C02", "client"): 1, ("T0 R01 C01", "amount"): 1,
            ("H0-0", "client"): 1,
        }
        schema = inspection["tables_schema"][0]
        assert (schema["rows"], schema["cols"], schema["header_rows"]) == (3, 3, [0])
        assert schema["merged_cells"] == [
            {"row": 0, "col": 0, "row_span": 1, "col_span": 2},
            {"row": 0, "col": 2, "row_span": 2, "col_span": 1},
        ]
        assert schema["row_loop_markers"] == [
            {"kind": "start", "name": "items", "text": "{{#items}}", "coord": "T0 R01 C00"},
            {"kind": "end", "name": "items", "text": "{{/items}}", "coord": "T0 R02 C00"},
        ]
        values = {"client": "Acme", "owner": "Plain", "[owner]": "Double", "amount": 0}
        report = fill_layout(source, output, {"template_sha256": inspection["template_sha256"], "fields": [
            {"key": name, "value": value, "locators": [item["locator"] for item in variables if item["name"] == name]}
            for name, value in values.items()
        ]})
        assert report["ok"] and report["content_verified"], report
        result = Document(output)
        assert result.paragraphs[0].text == "Acme / Acme Plain Double [1] 50%-60% {{BLOCKED}}"
        assert result.sections[1].header.paragraphs[0].text == "Acme"
        assert result.tables[0].cell(0, 1).text == "Acme"
        assert result.tables[0].cell(1, 2).text == "Acme"
        assert result.tables[0].cell(1, 0).text == "{{#items}}"
        assert result.tables[0].cell(1, 1).text == "0"
        assert _markup(_xml(source), "//w:fldSimple") == _markup(_xml(output), "//w:fldSimple")
        assert source.read_bytes() == original

    def test_saved_sample_diagnostics_locate_physical_regions_without_publishing(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("SAMPLE SAMPLE")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "SAMPLE"
        section = doc.sections[0]
        section.header.paragraphs[0].text = "SAMPLE"
        section.footer.paragraphs[0].text = "SAMPLE"
        section.different_first_page_header_footer = True
        section.first_page_header.paragraphs[0].text = "FIRST PAGE"
        doc.save(source)
        original = source.read_bytes()
        output.write_bytes(b"earlier result")

        plan = {"sample_values": ["SAMPLE", "FIRST PAGE"]}
        rejected = fill_layout(source, output, plan)
        assert not rejected["ok"] and rejected["output"] is None, rejected
        assert rejected["sample_residue"] == ["SAMPLE", "FIRST PAGE"]
        entries = rejected["sample_residue_locations"]
        assert {item["coord"]: item["count"] for item in entries if "coord" in item} == {
            "P000": 2, "T0 R00 C00": 1, "H0-0": 1, "F0-0": 1,
        }
        assert [item for item in entries if "part" in item] == [
            {"sample_index": 1, "part": "/word/header2.xml", "paragraph_index": 0, "count": 1},
        ]
        assert [item["sample_index"] for item in entries] == [0, 0, 0, 0, 1]
        assert output.read_bytes() == b"earlier result"

        plan["sample_values"] = ["SAMPLE"]
        plan["fields"] = [{"key": "body", "value": "Replaced", "locators": [
            {"text": "SAMPLE", "expected_count": 5},
        ]}]
        corrected = fill_layout(source, output, plan)
        assert corrected["ok"] and corrected["sample_residue_locations"] == [], corrected
        assert Document(output).paragraphs[0].text == "Replaced Replaced"
        assert source.read_bytes() == original

    def test_inspection_coordinates_reuse_cross_run_token_empty_cell_and_header(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        para = doc.add_paragraph("Client: ")
        para.add_run("{{CLI").bold = True
        para.add_run("ENT}}").italic = True
        para.add_run(" / fixed")
        doc.sections[0].header.paragraphs[0].text = "Header sample"
        doc.add_table(rows=1, cols=1)
        doc.save(source)
        source_bytes = source.read_bytes()
        inspected = inspect_layout(source)
        anchors = {anchor["coord"]: anchor for anchor in inspected["anchors"]}
        assert anchors["P000"]["text"] == "Client: {{CLIENT}} / fixed"
        assert anchors["T0 R00 C00"]["locator"]["expected_text"] == ""
        assert anchors["H0-0"]["locator"]["part"] == "header"
        token = {**anchors["P000"]["locator"], "kind": "literal", "text": "{{CLIENT}}", "expected_count": 1}
        result = fill_layout(source, output, {
            "template_sha256": inspected["template_sha256"],
            "fields": [
                {"key": "client", "value": "ACME", "locators": [token]},
                {"key": "price", "value": 0, "locators": [anchors["T0 R00 C00"]["locator"]]},
                {"key": "header", "value": "New header", "locators": [anchors["H0-0"]["locator"]]},
            ],
            "sample_values": ["{{CLIENT}}", "Header sample"],
        })
        assert result["ok"] and result["content_verified"], result
        assert [item["locations"] for item in result["matches"]] == [["P000"], ["T0 R00 C00"], ["H0-0"]]
        saved = Document(output)
        assert saved.paragraphs[0].text == "Client: ACME / fixed"
        assert next(run for run in saved.paragraphs[0].runs if run.text == "ACME").bold
        assert saved.tables[0].cell(0, 0).text == "0"
        assert saved.sections[0].header.paragraphs[0].text == "New header"
        assert source.read_bytes() == source_bytes

    def test_coord_limits_search_to_the_requested_region_and_supports_merged_cell_aliases(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("Sample")
        doc.add_paragraph("Sample")
        table = doc.add_table(rows=1, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "Sample"
        table.cell(0, 2).text = "Sample"
        doc.sections[0].header.paragraphs[0].text = "Name: Sample"
        doc.sections[0].footer.paragraphs[0].text = "Sample"
        doc.save(source)
        inspected = inspect_layout(source)
        anchors = {anchor["coord"]: anchor for anchor in inspected["anchors"]}

        result = fill_layout(source, output, {"fields": [
            {"key": "literal", "value": "New body", "locators": [
                {"coord": anchors["P000"]["coord"], "text": "Sample"},
            ]},
            {"key": "regex", "value": "New cell", "locators": [
                {"kind": "regex", "coord": "T0 R00 C01", "pattern": "Sam.le", "expected_count": 1},
            ]},
            {"key": "label", "value": " New header", "locators": [
                {"kind": "after_label", "coord": anchors["H0-0"]["coord"], "label": "Name:"},
            ]},
            {"key": "whole_cell", "value": "New whole cell", "locators": [
                {"kind": "cell", "coord": anchors["T0 R00 C02"]["coord"], "expected_text": "Sample"},
            ]},
            {"key": "whole_paragraph", "value": "New footer", "locators": [
                {"kind": "paragraph", "coord": anchors["F0-0"]["coord"], "expected_text": "Sample"},
            ]},
        ]})

        assert result["ok"] and result["content_verified"], result
        assert [item["locations"] for item in result["matches"]] == [
            ["P000"], ["T0 R00 C01"], ["H0-0"], ["T0 R00 C02"], ["F0-0"],
        ]
        saved = Document(output)
        assert [paragraph.text for paragraph in saved.paragraphs] == ["New body", "Sample"]
        assert [cell.text for cell in saved.tables[0].rows[0].cells] == ["New cell", "New cell", "New whole cell"]
        assert saved.sections[0].header.paragraphs[0].text == "Name: New header"
        assert saved.sections[0].footer.paragraphs[0].text == "New footer"

    @pytest.mark.parametrize(("locator", "code"), [
        ({"coord": "P010", "text": "Absent", "expected_count": 0}, "unknown_coordinate"),
        ({"coord": "P000", "where": "body", "paragraph_index": 1, "text": "Sample"}, "coordinate_conflict"),
        ({"kind": "paragraph", "coord": "P000", "index": 1}, "coordinate_conflict"),
        ({"kind": "paragraph", "coord": "T0 R00 C00", "index": 0}, "coordinate_conflict"),
        ({"kind": "cell", "coord": "T0 R00 C00", "table": 0, "row": 0, "col": 1}, "coordinate_conflict"),
    ])
    def test_bad_coord_does_not_write_to_other_matches(self, tmp_path, locator, code):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("Sample")
        doc.add_paragraph("Sample")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = table.cell(0, 1).text = "Sample"
        doc.save(source)
        original = source.read_bytes()
        output.write_bytes(b"earlier result")

        result = fill_layout(source, output, {"fields": [{
            "key": "field", "value": "New", "locators": [locator],
        }]})

        assert result["errors"] == [{"code": code, "field": "field", "index": 0, "locations": [locator["coord"]]}]
        assert result["output"] is None and output.read_bytes() == b"earlier result"
        assert source.read_bytes() == original

    def test_zero_match_assertions_do_not_count_as_filled_and_can_accompany_a_write(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("Company: Sample")
        doc.save(source)
        assertion = {"coord": "P000", "text": "Obsolete text", "expected_count": 0}
        plan = {"fields": [{"key": "assertion", "value": "Verified", "locators": [assertion]}]}

        check = fill_layout(source, output, plan)

        assert check["ok"] and check["content_verified"] and check["fields_filled"] == 0, check
        assert check["matches"] == [{"field": "assertion", "index": 0, "actual_count": 0, "locations": []}]
        assert Document(output).paragraphs[0].text == "Company: Sample"

        plan["fields"].append({"key": "company", "value": "New", "locators": [
            assertion, {"coord": "P000", "text": "Sample", "expected_count": 1},
        ]})
        result = fill_layout(source, output, plan)

        assert result["ok"] and result["fields_filled"] == 1, result
        assert Document(output).paragraphs[0].text == "Company: New"

    @pytest.mark.parametrize("kind", ["literal", "after_label"])
    def test_expected_count_cannot_be_hidden_by_scope_first(self, tmp_path, kind):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("Name: Sample | Name: Sample")
        doc.add_paragraph("Name: Sample")
        doc.save(source)
        output.write_bytes(b"earlier result")
        locator = {"kind": kind, "where": "body", "scope": "first", "expected_count": 1}
        locator.update({"text": "Sample"} if kind == "literal" else {"label": "Name:", "stop": " | "})
        field = {"key": "client", "value": "NEW", "locators": [locator]}
        rejected = fill_layout(source, output, {"fields": [field]})
        assert rejected["errors"] == [{
            "code": "unexpected_match_count", "field": "client", "index": 0, "expected_count": 1,
            "actual_count": 3, "locations": ["P000", "P000", "P001"],
        }]
        assert rejected["output"] is None and output.read_bytes() == b"earlier result"
        locator["paragraph_index"] = 1
        result = fill_layout(source, output, {"fields": [field]})
        assert result["ok"] and result["content_verified"] and result["matches"][0]["locations"] == ["P001"]
        assert Document(output).paragraphs[0].text == "Name: Sample | Name: Sample"
        assert Document(output).paragraphs[1].text.endswith("NEW")

    @pytest.mark.parametrize("coord", ["P000", "T0 R01 C00"])
    def test_stale_whole_text_is_reported_without_overwriting(self, tmp_path, coord):
        source, output = _template(tmp_path), tmp_path / "result.docx"
        anchor = next(item for item in inspect_layout(source)["anchors"] if item["coord"] == coord)
        locator = {**anchor["locator"], "expected_text": "outdated text"}
        output.write_bytes(b"earlier result")
        result = fill_layout(source, output, {"fields": [{"key": "a", "value": "new", "locators": [locator]}]})
        assert not result["ok"] and not result["content_verified"] and result["output"] is None
        assert result["errors"] == [{
            "code": "unexpected_source_text", "field": "a", "index": 0, "locations": [coord],
            "expected_text": "outdated text", "actual_text": anchor["text"],
        }]
        assert output.read_bytes() == b"earlier result"

    def test_overlap_diagnostic_names_the_field_and_original_position(self, tmp_path):
        source, output = _template(tmp_path), tmp_path / "result.docx"
        original = source.read_bytes()
        body = {"where": "body", "paragraph_index": 0, "expected_count": 1}
        result = fill_layout(source, output, {"fields": [
            {"key": "first", "value": "new", "locators": [{**body, "text": "样例项目"}]},
            {"key": "second", "value": "other", "locators": [{**body, "text": "项目（固定）"}]},
        ]})
        assert result["errors"] == [{
            "code": "overlapping_edits", "field": "second", "index": 0, "locations": ["P000"],
        }]
        assert not output.exists() and source.read_bytes() == original

    def test_literal_does_not_join_text_across_unedited_revision(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        paragraph = doc.add_paragraph("{{CLI")
        tracked = OxmlElement("w:ins")
        tracked.set(qn("w:id"), "6")
        tracked.set(qn("w:author"), "Reviewer")
        revision_run = OxmlElement("w:r")
        revision_text = OxmlElement("w:t")
        revision_text.text = "protected revision"
        revision_run.append(revision_text)
        tracked.append(revision_run)
        paragraph._p.append(tracked)
        paragraph.add_run("ENT}}")
        doc.save(source)
        result = fill_layout(source, output, {"fields": [
            {"key": "target", "value": "new", "locators": [
                {"where": "body", "paragraph_index": 0, "text": "{{CLIENT}}", "expected_count": 1},
            ]},
        ]})
        assert result["errors"][0]["code"] == "unexpected_match_count"
        assert result["errors"][0]["actual_count"] == 0 and not output.exists()

    def test_readback_rejects_written_layout_when_target_text_is_unchanged(self, tmp_path, monkeypatch):
        from src.services.word.layout_text import TextGroup

        source, output = _template(tmp_path), tmp_path / "result.docx"
        output.write_bytes(b"earlier result")
        monkeypatch.setattr(TextGroup, "apply", lambda group: iter(()))
        result = fill_layout(source, output, {"fields": [
            {"key": "target", "value": "new", "locators": [
                {"where": "body", "paragraph_index": 0, "text": "样例项目", "expected_count": 1},
            ]},
        ]})
        assert result["layout"]["identical"] and not result["content_verified"]
        assert result["errors"] == [{
            "code": "content_mismatch", "affected_count": 1,
            "locations": [{"part": "/word/document.xml", "paragraph_index": 0}],
        }]
        assert result["output"] is None and output.read_bytes() == b"earlier result"


class TestFillReview:
    @pytest.mark.parametrize("whole", [False, True])
    def test_rewriting_with_the_same_markers_requires_explicit_preservation(self, tmp_path, whole):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        document = Document()
        para = document.add_paragraph("Order:\t{{ord")
        para.add_run("er}} / {{order}}")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "{{order}}"
        document.sections[0].header.paragraphs[0].text = "{{order}}"
        document.add_section(WD_SECTION_START.NEW_PAGE)
        document.add_paragraph("[policy] / [1] / 2026年12月")
        document.save(source)
        original = source.read_bytes()
        output.write_bytes(b"earlier result")

        loc = {"kind": "paragraph", "index": 0} if whole else {
            "kind": "literal", "where": "body", "text": "{{order}}", "expected_count": 2,
        }
        value = "Order pending:\t{{order}} / {{order}}" if whole else "{{order}}"
        plan = {"fields": [{"key": "order", "value": value, "locators": [loc]}], "preserve_placeholders": ["Order"]}
        rejected = fill_layout(source, output, plan)
        assert not rejected["ok"] and rejected["output"] is None, rejected
        assert rejected["errors"] == [{"code": "unfilled_placeholders", "affected_count": 4}]
        assert rejected["unfilled_placeholders"] == [
            {"name": "order", "syntax": "double_brace", "coord": "P000", "count": 2},
            {"name": "order", "syntax": "double_brace", "coord": "T0 R00 C00", "count": 1},
            {"name": "order", "syntax": "double_brace", "coord": "H0-0", "count": 1},
        ]
        assert rejected["possible_unfilled_placeholders"] == [
            {"name": "policy", "syntax": "square_bracket", "coord": "P002", "count": 1},
        ]
        assert rejected["suspected_sample_locations"] == []
        assert output.read_bytes() == b"earlier result"

        plan["preserve_placeholders"] = ["order"]
        accepted = fill_layout(source, output, plan)
        assert accepted["ok"] and accepted["unfilled_placeholders"] == [], accepted
        assert accepted["possible_unfilled_placeholders"] == rejected["possible_unfilled_placeholders"]
        assert source.read_bytes() == original

    def test_new_same_named_marker_in_other_position_is_user_content(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        document = Document()
        document.add_paragraph("Source memo | Order: {{order}} | fixed {{   }}")
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), " DOCPROPERTY Protected ")
        field_run = OxmlElement("w:r")
        field_text = OxmlElement("w:t")
        field_text.text = "{{protected}} costs 839万元"
        field_run.append(field_text)
        field.append(field_run)
        document.paragraphs[0]._p.append(field)
        document.save(source)

        assert [item["name"] for item in inspect_layout(source)["placeholders"]] == ["order"]
        accepted = fill_layout(source, output, {"fields": [
            {"key": "memo", "value": "Notes:\n{{order}}\tfrom input", "locators": [{"text": "Source memo"}]},
            {"key": "order", "value": "ORD-27", "locators": [{"text": "{{order}}"}]},
        ]})
        assert accepted["ok"] and accepted["unfilled_placeholders"] == [], accepted
        assert accepted["suspected_sample_locations"] == []
        assert Document(output).paragraphs[0].text == "Notes:\n{{order}}\tfrom input | Order: ORD-27 | fixed {{   }}"
        assert _markup(_xml(output), "//w:fldSimple") == _markup(_xml(source), "//w:fldSimple")

    @pytest.mark.parametrize("row_count", [0, 2])
    def test_dynamic_table_review_uses_assembled_rows_and_ignores_loop_markers(self, tmp_path, row_count):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        document = Document()
        table = document.add_table(rows=3, cols=2)
        table.cell(0, 0).text = "Item"
        table.cell(0, 1).text = "Amount"
        table.cell(1, 0).text = "{{#items}}{{item}}{{/items}}"
        table.cell(1, 1).text = "{{amount}}"
        table.cell(2, 0).text = "Total"
        table.cell(2, 1).text = "{{total}}"
        document.save(source)

        result = fill_layout(source, output, {"tables": [{
            "table_index": 0, "sample_rows": [1], "footer_rows": [2],
            "rows": [[{"col": 0, "sample": "{{item}}", "value": f"item {i}"}] for i in range(row_count)],
            "total_cells": [{"footer_index": 0, "col": 1, "value": 0}],
        }]})
        assert result["unfilled_placeholders"] == [
            {"name": "amount", "syntax": "double_brace", "coord": f"T0 R{i:02d} C01", "count": 1}
            for i in range(1, row_count + 1)
        ]
        if row_count:
            assert not result["ok"] and not output.exists(), result
        else:
            assert result["ok"] and Document(output).tables[0].cell(1, 1).text == "0", result

    def test_business_value_review_counts_only_retained_paragraph_values(self, tmp_path):
        source, output = tmp_path / "source.docx", tmp_path / "result.docx"
        document = Document()
        document.add_paragraph("Old sum 31,200元 / fixed 5 人 / 固定，5 人 / fee $1,200. / fee 200 USD")
        duration = document.add_paragraph("Estimated duration 60")
        duration.add_run("\t工作日")
        document.add_paragraph("Estimated duration 75 天")
        document.add_paragraph("New projection TBD")
        document.add_paragraph("Section 1.2, report year 2026年12月1日")
        document.save(source)

        plan = {"fields": [
            {"key": "sum", "value": "45,600元", "locators": [{"text": "31,200元"}]},
            {"key": "duration", "value": "80 天", "locators": [{"text": "75 天"}]},
            {"key": "projection", "value": "75 天", "locators": [{"text": "TBD"}]},
        ]}
        report = fill_layout(source, output, plan)
        assert report["ok"] and report["suspected_sample_locations"] == [
            {"coord": "P000", "count": 4}, {"coord": "P001", "count": 1},
        ], report
        before = output.read_bytes()
        plan["sample_values"] = ["60\t工作日"]
        rejected = fill_layout(source, output, plan)
        assert rejected["errors"] == [{"code": "sample_residue", "values": ["60\t工作日"]}]
        assert rejected["sample_residue_locations"] == [{"sample_index": 0, "coord": "P001", "count": 1}]
        assert rejected["suspected_sample_locations"] == [{"coord": "P000", "count": 4}]
        assert output.read_bytes() == before


class TestLayout:
    @pytest.mark.parametrize("line_break", ["\n", "\r", "\r\n"])
    def test_inserted_line_break_and_tab_are_renderable_and_keep_run_style(self, tmp_path, line_break):
        template = _template(tmp_path)
        out = tmp_path / "result.docx"
        report = fill_layout(template, out, {"fields": [
            {"key": "project", "value": f"FIRSTLINE{line_break}SECONDLINE\tTAG",
             "locators": [{"text": "样例项目", "where": "body", "paragraph_index": 0}]},
        ]})
        assert report["ok"] and report["layout"]["identical"], report
        paragraph = Document(out).paragraphs[0]
        assert paragraph.text == "项目：FIRSTLINE\nSECONDLINE\tTAG（固定）内部链接"
        before, after = _xml(template), _xml(out)
        first_run = "/w:document/w:body/w:p[1]/w:r[w:rPr/w:b]"
        assert len(_markup(after, first_run + "/w:br")) == 1
        assert len(_markup(after, first_run + "/w:tab")) == 1
        for xpath in ("//w:rPr", "//w:drawing", "//w:hyperlink"):
            assert _markup(before, xpath) == _markup(after, xpath)

    def test_independent_xml_checks_preserve_width_runs_sections_fields_and_image(self, tmp_path):
        template = _template(tmp_path)
        out = tmp_path / "result.docx"
        assert fill_layout(template, out, _plan(template, ["甲项", "乙项"]))["ok"]
        before, after = _xml(template), _xml(out)
        for xpath in (
            "//w:sectPr",
            "//w:tblGrid",
            "//w:tblPr",
            "/w:document/w:body/w:p[1]/w:r/w:rPr",
            "//w:hyperlink",
            "//w:drawing",
        ):
            assert _markup(before, xpath), xpath
            assert _markup(before, xpath) == _markup(after, xpath), xpath
        assert _markup(_xml(template, "word/footer1.xml"), "//w:fldSimple") == _markup(
            _xml(out, "word/footer1.xml"), "//w:fldSimple"
        )
        assert _markup(before, "//w:tr[2]/w:tc[1]/w:tcPr") == _markup(
            after, "//w:tr[2]/w:tc[1]/w:tcPr"
        ) == _markup(after, "//w:tr[3]/w:tc[1]/w:tcPr")
        with ZipFile(template) as source, ZipFile(out) as result:
            assert source.read("word/media/image1.png") == result.read("word/media/image1.png")

    def test_independent_xml_checks_detect_actual_style_and_width_drift(self, tmp_path):
        template = _template(tmp_path)
        changed = tmp_path / "changed.docx"
        doc = Document(template)
        doc.paragraphs[0].runs[1].bold = False
        doc.tables[0].columns[0].width = Inches(1.5)
        doc.save(changed)
        assert _markup(_xml(template), "//w:rPr/w:b") != _markup(_xml(changed), "//w:rPr/w:b")
        assert _markup(_xml(template), "//w:tblGrid") != _markup(_xml(changed), "//w:tblGrid")

    def test_vertically_merged_sample_rows_fail_without_writing(self, tmp_path):
        template = _template(tmp_path)
        doc = Document(template)
        doc.tables[0].cell(1, 2).merge(doc.tables[0].cell(2, 2))
        doc.save(template)
        out = tmp_path / "result.docx"
        report = fill_layout(template, out, _plan(template, ["甲项"]))
        assert not report["ok"]
        assert any(item["code"] == "unsupported_vertical_merge" for item in report["errors"])
        assert not out.exists()

    def test_absent_headers_and_footers_stay_absent_after_inspection_and_fill(self, tmp_path):
        template, out = tmp_path / "source.docx", tmp_path / "result.docx"
        doc = Document()
        doc.add_paragraph("项目：示例")
        doc.save(template)
        inspected = inspect_layout(template)
        assert inspected["structure"]["headers"] == inspected["structure"]["footers"] == []
        report = fill_layout(template, out, {"fields": [
            {"key": "project", "value": "实际", "locators": [{"text": "示例"}]},
        ]})
        assert report["ok"], report
        with ZipFile(template) as source, ZipFile(out) as result:
            assert set(source.namelist()) == set(result.namelist())
            assert not any(name.startswith(("word/header", "word/footer")) for name in result.namelist())
