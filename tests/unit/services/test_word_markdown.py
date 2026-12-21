"""Exercise native Word output independently of the Word tool and REST API."""

from base64 import b64decode
from zipfile import ZipFile

from PIL import Image
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from lxml import etree

from src.services.word import render_markdown
from src.services.word.markdown import markdown_image_sources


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


def test_builtin_template_uses_native_styles_and_page_geometry(tmp_path):
    path = tmp_path / "default-style.docx"
    markdown = "# 标题\n\n正文\n\n1. 一\n\n> 引用\n\n```text\n代码\n```\n\n| A |\n|---|\n| B |"
    doc = _round_trip(render_markdown(markdown), path)
    assert [paragraph.style.name for paragraph in doc.paragraphs] == [
        "Heading 1", "Normal", "List Paragraph", "Quote", "Source Code",
    ]
    assert doc.styles["Normal"].font.size == Pt(11)
    assert doc.styles["Normal"].element.xpath("./w:rPr/w:rFonts/@w:eastAsia") == ["SimSun"]
    assert doc.styles["Source Code"].font.name == "Courier New"
    assert doc.styles["Caption"].font.size == Pt(9)
    assert doc.tables[0].style.name == "Table Grid"
    assert doc.sections[0].page_width == Inches(8.5)
    assert doc.sections[0].left_margin == Inches(1)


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
    restarts = numbers.xpath(f"//w:num[@w:numId='{ids[3]}']/w:lvlOverride/w:startOverride/@w:val", namespaces=WORD)
    assert restarts == ["1"]


def test_nested_ordered_lists_declare_their_own_start_level(tmp_path):
    source = "1. 第一组\n\n   3. 嵌套一\n   4. 嵌套二\n2. 同组\n\n间隔\n\n1. 第二组\n\n间隔\n\n1. 第三组"
    path = tmp_path / "nested.docx"
    doc = _round_trip(render_markdown(source), path)
    numbered = [p._p.pPr.numPr for p in doc.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None]
    ids = [props.numId.val for props in numbered]
    assert ids[0] == ids[3] and ids[1] == ids[2]
    assert len(set(ids)) == 4
    numbering = _part(path, "word/numbering.xml")
    for props, level, start in zip(numbered, (0, 1, 1, 0, 0, 0), (1, 3, 3, 1, 1, 1)):
        assert props.ilvl.val == level
        assert numbering.xpath(
            f"//w:num[@w:numId='{props.numId.val}']/w:lvlOverride[@w:ilvl='{level}']/w:startOverride/@w:val",
            namespaces=WORD,
        ) == [str(start)]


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
    assert all(cell.paragraphs[0].paragraph_format.keep_with_next for cell in table.rows[0].cells)
    assert all(cell.paragraphs[0].paragraph_format.keep_with_next is None for cell in table.rows[1].cells)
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


def test_windows_paths_keep_separators_in_prose_and_tables(tmp_path):
    drive = r"C:\new\notes.docx"
    spaced = r"D:\Program Files (x86)\new"
    unc = r"\\nas\new\notes.docx"
    source = (
        f"本地路径：{drive}，网络路径：{unc}\n\n"
        f"| 文件 | 文件夹 |\n|---|---|\n| {unc} | {spaced} |"
    )
    doc = _round_trip(render_markdown(source), tmp_path / "paths.docx")

    assert doc.paragraphs[0].text == f"本地路径：{drive}，网络路径：{unc}"
    assert [cell.text for cell in doc.tables[0].rows[1].cells] == [unc, spaced]


def test_windows_paths_keep_bracketed_and_dotted_directories(tmp_path):
    archive = r"C:\[Archive]\new\notes.docx"
    localized = r"C:\项目档案\new\notes.docx"
    dotted = r"C:\projects.v2\new folder\notes.docx"
    source = (
        f"File: {archive}.\n\n[{archive}](https://example.com/notes)\n\n"
        f"| File | Other |\n|---|---|\n| {localized} | {dotted} |"
    )
    doc = _round_trip(render_markdown(source), tmp_path / "path-directories.docx")

    assert doc.paragraphs[0].text == f"File: {archive}."
    link = doc.paragraphs[1].hyperlinks[0]
    assert (link.text, link.url) == (archive, "https://example.com/notes")
    assert [cell.text for cell in doc.tables[0].rows[1].cells] == [localized, dotted]


def test_escaped_newline_after_a_path_still_separates_the_next_sentence(tmp_path):
    first = r"C:\new\notes.docx"
    second = r"C:\work\config.ini"
    source = (
        rf"File: {first}\nNext step: Open the document."
        "\n\n"
        rf"File: {second}\nRead this."
    )
    doc = _round_trip(render_markdown(source), tmp_path / "path-instructions.docx")

    assert [paragraph.text for paragraph in doc.paragraphs] == [
        f"File: {first} Next step: Open the document.",
        f"File: {second} Read this.",
    ]


def test_windows_path_text_keeps_markdown_emphasis_and_link_labels(tmp_path):
    drive = r"C:\new\notes_2026.docx"
    unc = r"\\nas\new\notes_2026.docx"
    source = f"_{drive}_ [{unc}](https://example.com/notes)\n\n{drive}"
    doc = _round_trip(render_markdown(source), tmp_path / "formatted-paths.docx")

    paragraph = doc.paragraphs[0]
    assert paragraph.text == f"{drive} {unc}"
    assert (paragraph.runs[0].text, paragraph.runs[0].italic) == (drive, True)
    assert (paragraph.hyperlinks[0].text, paragraph.hyperlinks[0].url) == (unc, "https://example.com/notes")
    assert doc.paragraphs[1].text == drive
    assert not doc.paragraphs[1].runs[0].italic


def test_escaped_line_boundaries_still_render_tables_and_discover_images(tmp_path):
    path = r"C:\new\notes.docx"
    raw_image = r"C:\new\notes.png"
    source = (
        rf"# Report\n\nFirst\nSecond: {path}\n- List item\n\n| Item |\n| {path} |\n\n"
        r"![A photograph](approved)\n\n"
        rf'<img src="{raw_image}" alt="A diagram">\n\n'
        r'Code: `![Code](ignored) \new`'
    )
    image = tmp_path / "approved.png"
    image.write_bytes(PNG)

    assert markdown_image_sources(source) == {"approved", raw_image}
    doc = _round_trip(
        render_markdown(source, image_paths={"approved": image, raw_image: image}), tmp_path / "report.docx",
    )
    assert [paragraph.text for paragraph in doc.paragraphs] == [
        "Report", f"First Second: {path}", "List item", "", "A photograph", "", r"Code: ![Code](ignored) \new",
    ]
    assert doc.paragraphs[2].style.name == "List Paragraph"
    assert [row.cells[0].text for row in doc.tables[0].rows] == ["Item", path]
    assert len(doc.inline_shapes) == 2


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


def test_image_proportions_use_reference_width_and_only_new_images_are_embedded(tmp_path):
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

    path = tmp_path / "report.docx"
    output = _round_trip(
        render_markdown('![大图](image)\n\n<img src="image" alt="同一张图">',
                        reference_doc=reference, image_paths={"image": approved}),
        path,
    )
    assert len(output.inline_shapes) == 2
    for picture in output.inline_shapes:
        assert picture.width == Inches(3)
        assert picture.height == Inches(1.5)
    with ZipFile(path) as archive:
        assert [archive.read(name) for name in archive.namelist() if name.startswith("word/media/")] == [
            approved.read_bytes(),
        ]
        assert not any(name.startswith("word/header") for name in archive.namelist())


def test_reference_applies_styles_geometry_and_sample_table_without_document_parts(tmp_path):
    reference = tmp_path / "reference.docx"
    body_image = tmp_path / "body.png"
    body_image.write_bytes(PNG)
    doc = Document()
    first = doc.sections[0]
    first.left_margin = Inches(1)
    first.orientation = WD_ORIENT.LANDSCAPE
    first.page_width, first.page_height = Inches(10), Inches(7)
    first.header.paragraphs[0].text = "FIRST HEADER"
    first.footer.paragraphs[0].text = "FIRST FOOTER"
    normal = doc.styles["Normal"]
    heading_style = doc.styles["Heading 1"]
    table_style = doc.styles["Light Shading Accent 1"]
    style_ids = {normal.style_id: "a1", heading_style.style_id: "1", table_style.style_id: "-1"}
    for style in doc.styles:
        for child in tuple(style.element):
            if child.tag in {qn("w:basedOn"), qn("w:next"), qn("w:link")}:
                old_id = child.get(qn("w:val"))
                if old_id in style_ids:
                    child.set(qn("w:val"), style_ids[old_id])
        if style.style_id in style_ids:
            style.style_id = style_ids[style.style_id]
    heading_style.font.size = Pt(21)
    source_list = doc.part.numbering_part.element.add_num(0).numId
    heading_style.element.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = source_list
    fonts = doc.styles["Normal"].element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), "Noto Sans CJK SC")
    default_fonts = doc.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr/w:rFonts")[0]
    default_fonts.set(qn("w:ascii"), "Verdana")
    theme_part = doc.part.part_related_by(RT.THEME)
    theme = etree.fromstring(theme_part.blob)
    namespaces = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    theme.xpath("//a:clrScheme/a:accent1/a:srgbClr", namespaces=namespaces)[0].set("val", "AA5511")
    theme.xpath("//a:fontScheme/a:minorFont/a:latin", namespaces=namespaces)[0].set("typeface", "Verdana")
    theme_part._blob = etree.tostring(theme)
    old_body = doc.add_paragraph("OLD BODY SECRET")
    doc.add_comment(old_body.runs, text="OLD COMMENT SECRET", author="OLD OWNER")
    old_link = OxmlElement("w:hyperlink")
    old_link.set(qn("r:id"), doc.part.relate_to("https://old.example/private", RT.HYPERLINK, is_external=True))
    old_body._p.append(old_link)
    doc.add_picture(str(body_image))
    table = doc.add_table(2, 2)
    table.style = "Light Shading Accent 1"
    client_cell = doc.styles.add_style("Client Cell", WD_STYLE_TYPE.PARAGRAPH)
    client_cell.base_style = normal
    client_cell.font.italic = True
    cell = table.cell(0, 0)
    cell.paragraphs[0].style = client_cell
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
    assert section.orientation == WD_ORIENT.LANDSCAPE
    assert (section.page_width, section.page_height) == (Inches(10), Inches(7))
    assert result.styles["Heading 1"].font.size == Pt(21)
    assert result.styles["Heading 1"].style_id == "1"
    assert result.styles["Heading 1"].base_style.style_id == "a1"
    assert result.paragraphs[0].style.style_id == "1"
    assert not result.styles["Heading 1"].element.xpath(".//w:numPr")
    assert [style.style_id for style in result.styles if style.name == "Normal"] == ["a1"]
    assert result.styles["Source Code"].base_style.style_id == "a1"
    assert result.styles["Normal"].element.xpath("./w:rPr/w:rFonts")[0].get(qn("w:eastAsia")) == "Noto Sans CJK SC"
    assert result.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr/w:rFonts/@w:ascii") == ["Verdana"]
    output_theme = _part(out, "word/theme/theme1.xml")
    assert output_theme.xpath("//a:clrScheme/a:accent1/a:srgbClr/@val", namespaces=namespaces) == ["AA5511"]
    assert output_theme.xpath("//a:fontScheme/a:minorFont/a:latin/@typeface", namespaces=namespaces) == ["Verdana"]
    assert result.tables[0].style.name == "Light Shading Accent 1"
    assert result.tables[0].style.style_id == "-1"
    assert result.tables[0].cell(0, 0).paragraphs[0].style.style_id == client_cell.style_id
    assert result.tables[0].cell(0, 0).paragraphs[0].runs[0].font.size == Pt(12)
    assert len(result.inline_shapes) == 0
    assert "OLD" not in result.core_properties.author
    assert result.core_properties.keywords in (None, "")
    with ZipFile(out) as archive:
        assert not any(name.startswith(("word/media/", "word/header", "word/footer", "word/comments"))
                       for name in archive.namelist())
        assert not any(b"OLD " in archive.read(name) for name in archive.namelist() if name.endswith(".xml"))
        assert b"https://old.example/private" not in archive.read("word/_rels/document.xml.rels")
    assert not _part(out, "word/numbering.xml").xpath(f"//w:num[@w:numId='{source_list}']", namespaces=WORD)
    assert _part(out, "word/document.xml").xpath("//w:tcPr/w:shd/@w:fill", namespaces=WORD) == ["112233"]


def test_reference_never_copies_fields_or_document_variables(tmp_path):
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
    assert not settings.xpath("//w:docVar", namespaces=WORD)
    with ZipFile(output) as archive:
        assert not any(name.startswith(("word/header", "word/footer")) for name in archive.namelist())
    assert reference.read_bytes() == original


def test_reference_style_id_collision_keeps_required_builtin_role(tmp_path):
    reference, output = tmp_path / "reference.docx", tmp_path / "new.docx"
    source = Document()
    source.styles["Heading 1"].delete()
    unrelated = source.styles.add_style("Client Notice", WD_STYLE_TYPE.PARAGRAPH)
    unrelated.style_id = "Heading1"
    unrelated.font.size = Pt(34)
    source.save(reference)

    doc = _round_trip(render_markdown("# New title", reference_doc=reference), output)

    assert doc.styles["Client Notice"].style_id == "Heading1"
    assert doc.styles["Client Notice"].font.size == Pt(34)
    assert doc.paragraphs[0].style.name == "Heading 1"
    assert doc.paragraphs[0].style.style_id != "Heading1"
    assert doc.paragraphs[0].style.font.size == Pt(20)
