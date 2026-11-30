"""Exercise native Word output independently of the Word tool and REST API."""

from base64 import b64decode
from zipfile import ZipFile

from PIL import Image
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from lxml import etree

from src.services.word import render_markdown


PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+kMTsAAAAASUVORK5CYII="
)
WORD = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _round_trip(doc, path):
    doc.save(path)
    return Document(path)


def _part(path, part):
    with ZipFile(path) as archive:
        return etree.fromstring(archive.read(part))


def test_headings_and_inline_elements_remain_native_after_reopen(tmp_path):
    source = "# 项目\n\n**加粗 *斜体***，`code`，[说明](https://example.com/abc)。\n\n> 备注"
    doc = _round_trip(render_markdown(source, title="报告", author="作者"), tmp_path / "report.docx")
    title, paragraph, quote = doc.paragraphs
    assert title.style.name == "Heading 1"
    assert paragraph.text == "加粗 斜体，code，说明。"
    assert (paragraph.runs[0].text, paragraph.runs[0].bold) == ("加粗 ", True)
    assert (paragraph.runs[1].text, paragraph.runs[1].italic) == ("斜体", True)
    assert paragraph.hyperlinks[0].url == "https://example.com/abc"
    assert quote.text == "备注" and quote.style.name == "Quote"
    assert (doc.core_properties.title, doc.core_properties.author) == ("报告", "作者")


def test_list_numbering_preserves_nested_levels_restarts_and_start_value(tmp_path):
    path = tmp_path / "list.docx"
    source = "4. 第一项\n   - 子项\n5. 第二项\n\n说明\n\n1. 另一个列表"
    doc = _round_trip(render_markdown(source), path)
    assert [p.text for p in doc.paragraphs] == ["第一项", "子项", "第二项", "说明", "另一个列表"]
    num_properties = [p._p.pPr.numPr for p in doc.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None]
    levels = [props.ilvl.val for props in num_properties]
    ids = [props.numId.val for props in num_properties]
    assert levels == [0, 1, 0, 0]
    assert ids[0] == ids[2]
    assert len({ids[0], ids[1], ids[3]}) == 3
    numbers = _part(path, "word/numbering.xml")
    starts = numbers.xpath(f"//w:num[@w:numId='{ids[0]}']/w:lvlOverride/w:startOverride/@w:val", namespaces=WORD)
    assert starts == ["4"]


def test_table_preserves_alignment_styles_and_approved_image(tmp_path):
    picture = tmp_path / "source.png"
    picture.write_bytes(PNG)
    source = (
        "| 名称 | 金额 |\n| :--- | ---: |\n"
        "| **甲**<BR>第二行 | 12 |\n"
        "| ![授权图](asset:one) | [网址](https://example.com/) |"
    )
    out = tmp_path / "table.docx"
    doc = _round_trip(render_markdown(source, image_paths={"asset:one": picture}), out)
    table = doc.tables[0]
    cell = table.cell(1, 0).paragraphs[0]
    assert cell.text == "甲\n第二行" and cell.runs[0].bold
    assert table.cell(1, 1).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert table.cell(2, 1).paragraphs[0].hyperlinks[0].url == "https://example.com/"
    assert len(doc.inline_shapes) == 1
    assert _part(out, "word/document.xml").xpath("//w:tr[1]/w:trPr/w:tblHeader", namespaces=WORD)


def test_self_closing_html_breaks_and_images_inside_table(tmp_path):
    image = tmp_path / "image.png"
    image.write_bytes(PNG)
    source = (
        '| Value | Image |\n|---|---|\n'
        '| First<br/>Second<br />Third<BR />Fourth | <img src="approved" alt="Photo" /> |\n'
        '| Other | <img src="unapproved" alt="Unavailable" /> |'
    )
    doc = _round_trip(render_markdown(source, image_paths={"approved": image}), tmp_path / "table.docx")
    assert doc.tables[0].cell(1, 0).text == "First\nSecond\nThird\nFourth"
    assert len(doc.inline_shapes) == 1
    assert doc.tables[0].cell(2, 1).text == "Unavailable"


def test_images_require_explicit_authorization_and_keep_alt_for_bad_sources(tmp_path):
    existing = tmp_path / "existing.png"
    existing.write_bytes(PNG)
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"not an image")
    source = f"![私有路径]({existing.as_posix()}) ![不可访问](https://example.com/remote.png) ![损坏](known)"
    doc = render_markdown(source, image_paths={"known": bad})
    assert len(doc.inline_shapes) == 0
    assert doc.paragraphs[0].text == "私有路径 不可访问 损坏"


def test_standalone_image_has_one_visible_caption_only_after_successful_embedding(tmp_path):
    image = tmp_path / "approved.png"
    image.write_bytes(PNG)
    reference = tmp_path / "reference.docx"
    template = Document()
    template.styles.add_style("Image Caption", WD_STYLE_TYPE.PARAGRAPH).font.size = Pt(13)
    template.save(reference)
    source = (
        "# Sales plan\n\n![Figure: **NORTH DIVISION FORECAST**](approved)\n\nRemaining prose.\n\n"
        "Inline ![Inline alternative](approved) figure.\n\n"
        "| Picture |\n|---|\n| ![Table alternative](approved) |\n\n"
        "![Unavailable alternative](unapproved)"
    )
    output = tmp_path / "captions.docx"
    doc = _round_trip(render_markdown(source, reference_doc=reference, image_paths={"approved": image}), output)
    assert len(doc.inline_shapes) == 3
    assert [paragraph.text for paragraph in doc.paragraphs] == [
        "Sales plan", "", "Figure: NORTH DIVISION FORECAST", "Remaining prose.",
        "Inline  figure.", "Unavailable alternative",
    ]
    caption = doc.paragraphs[2]
    assert caption.style.name == "Image Caption"
    assert caption.runs[-1].bold is True
    assert doc.paragraphs[1].paragraph_format.keep_with_next is True
    assert not doc.tables[0].cell(1, 0).text
    assert _part(output, "word/document.xml").xpath(
        "//w:p[w:pPr/w:pStyle/@w:val='ImageCaption']/w:r/w:t/text()", namespaces=WORD
    ) == ["Figure: ", "NORTH DIVISION FORECAST"]


def test_code_fences_and_literal_newlines_do_not_emit_extra_page_breaks(tmp_path):
    source = "# 标题\\n\\n正文\n\n---\n\n```txt\n---\na\\nb\n| x | y |\n```\n\n底部"
    path = tmp_path / "page.docx"
    doc = _round_trip(render_markdown(source), path)
    assert doc.paragraphs[0].text == "标题"
    assert doc.paragraphs[1].text == "正文"
    assert any(p.text == "---\na\\nb\n| x | y |" for p in doc.paragraphs)
    assert not doc.tables
    assert len(_part(path, "word/document.xml").xpath("//w:br[@w:type='page']", namespaces=WORD)) == 1


def test_missing_table_divider_is_repaired_without_changing_escaped_pipes():
    doc = render_markdown("| A | B |\n| x\\|y | 7 |")
    assert len(doc.tables) == 1
    assert [[cell.text for cell in row.cells] for row in doc.tables[0].rows] == [["A", "B"], ["x|y", "7"]]


def test_links_keep_balanced_target_and_real_formatted_heading_anchor():
    doc = render_markdown(
        "# 阅读 [要求](https://example.com/spec)\n\n"
        "[回章节](#阅读-要求) 和 (https://example.com/wiki/Name_(part))."
    )
    paragraph = doc.paragraphs[1]
    assert paragraph.text == "回章节 和 (https://example.com/wiki/Name_(part))."
    anchor, external = paragraph.hyperlinks
    assert doc.paragraphs[0]._p.find(qn("w:bookmarkStart")).get(qn("w:name")) == anchor.fragment
    assert external.url == "https://example.com/wiki/Name_(part)"


def test_image_proportions_and_stationery_drawing_survive_reference_copy(tmp_path):
    logo, approved = tmp_path / "logo.png", tmp_path / "large.png"
    Image.new("RGB", (12, 12), "white").save(logo)
    Image.new("RGB", (800, 400), "black").save(approved)
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(5)
    section.left_margin = section.right_margin = Inches(1)
    section.header.paragraphs[0].add_run().add_picture(str(logo))
    doc.add_picture(str(logo))
    reference = tmp_path / "template.docx"
    doc.save(reference)

    output = _round_trip(
        render_markdown('![大图](image)\n\n<img src="image" alt="同一张图">',
                        reference_doc=reference, image_paths={"image": approved}),
        tmp_path / "report.docx",
    )
    assert len(output.sections[0].header._element.xpath(".//w:drawing")) == 1
    assert len(output.inline_shapes) == 2
    for picture in output.inline_shapes:
        assert picture.width == Inches(3)
        assert picture.height == Inches(1.5)


def test_reference_uses_first_section_and_only_its_style_and_stationery(tmp_path):
    reference = tmp_path / "reference.docx"
    body_image = tmp_path / "body.png"
    body_image.write_bytes(PNG)
    doc = Document()
    first = doc.sections[0]
    first.left_margin = Inches(1)
    first.header.paragraphs[0].text = "FIRST HEADER"
    first.footer.paragraphs[0].text = "FIRST FOOTER"
    doc.styles["Heading 1"].font.size = Pt(21)
    fonts = doc.styles["Normal"].element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), "Noto Sans CJK SC")
    doc.add_paragraph("OLD BODY SECRET")
    doc.add_picture(str(body_image))
    table = doc.add_table(2, 2)
    table.style = "Light Shading Accent 1"
    cell = table.cell(0, 0)
    cell.paragraphs[0].add_run("OLD TABLE SECRET").font.size = Pt(12)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), "112233")
    cell._tc.get_or_add_tcPr().append(shading)
    second = doc.add_section()
    second.left_margin = Inches(1.5)
    second.header.is_linked_to_previous = False
    second.header.paragraphs[0].text = "LAST HEADER"
    doc.core_properties.author = "OLD OWNER SECRET"
    doc.core_properties.keywords = "OLD METADATA SECRET"
    doc.save(reference)
    original = reference.read_bytes()

    out = tmp_path / "new.docx"
    result = _round_trip(
        render_markdown("# 新标题\n\n新正文\n\n| 新列 | B |\n|---|---|\n| 新值 | 2 |", reference_doc=reference),
        out,
    )
    assert reference.read_bytes() == original
    assert len(result.sections) == 1
    section = result.sections[0]
    assert section.left_margin == Inches(1)
    assert section.header.paragraphs[0].text == "FIRST HEADER"
    assert section.footer.paragraphs[0].text == "FIRST FOOTER"
    assert result.styles["Heading 1"].font.size == Pt(21)
    assert result.styles["Normal"].element.xpath("./w:rPr/w:rFonts")[0].get(qn("w:eastAsia")) == "Noto Sans CJK SC"
    assert result.tables[0].style.name == "Light Shading Accent 1"
    assert result.tables[0].cell(0, 0).paragraphs[0].runs[0].font.size == Pt(12)
    assert len(result.inline_shapes) == 0
    assert "OLD" not in result.core_properties.author
    assert result.core_properties.keywords in (None, "")
    with ZipFile(out) as archive:
        assert not any(name.startswith("word/media/") for name in archive.namelist())
        assert not any(b"OLD " in archive.read(name) for name in archive.namelist() if name.endswith(".xml"))
    assert _part(out, "word/document.xml").xpath("//w:tcPr/w:shd/@w:fill", namespaces=WORD) == ["112233"]


def test_reference_keeps_only_variables_used_by_retained_stationery_fields(tmp_path):
    def simple_field(paragraph, expression):
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), expression)
        paragraph._p.append(field)

    def complex_field(paragraph, marker, *parts):
        for word in ("begin", "separate", "end"):
            kind = OxmlElement("w:fldChar")
            kind.set(qn("w:fldCharType"), word)
            paragraph.add_run()._r.append(kind)
            if word == "begin":
                for piece in parts:
                    node = OxmlElement("w:instrText")
                    node.text = piece
                    paragraph.add_run()._r.append(node)
            elif word == "separate":
                paragraph.add_run(marker)

    doc = Document()
    first = doc.sections[0]
    simple_field(first.header.paragraphs[0], ' DOCVARIABLE "Letterhead Name" \\* MERGEFORMAT ')
    complex_field(first.footer.paragraphs[0], "footer", " DOC", "VARIABLE footer_code ")
    simple_field(doc.add_paragraph(), ' DOCVARIABLE secret_body ')
    last = doc.add_section()
    last.header.is_linked_to_previous = False
    simple_field(last.header.paragraphs[0], " DOCVARIABLE second_header ")
    variables = OxmlElement("w:docVars")
    for name, value in {
        "letterhead name": "FIRST LOGO LABEL",
        "FOOTER_CODE": "FOOTER LABEL",
        "secret_body": "PRIVATE BODY VALUE",
        "second_header": "PRIVATE SECOND HEADER",
        "orphan": "PRIVATE ORPHAN VALUE",
    }.items():
        variable = OxmlElement("w:docVar")
        variable.set(qn("w:name"), name)
        variable.set(qn("w:val"), value)
        variables.append(variable)
    doc.settings.element.append(variables)
    reference = tmp_path / "reference.docx"
    output = tmp_path / "output.docx"
    doc.save(reference)
    original = reference.read_bytes()

    render_markdown("New content", reference_doc=reference).save(output)
    settings = _part(output, "word/settings.xml")
    assert settings.xpath("//w:docVar/@w:val", namespaces=WORD) == ["FIRST LOGO LABEL", "FOOTER LABEL"]
    assert reference.read_bytes() == original
