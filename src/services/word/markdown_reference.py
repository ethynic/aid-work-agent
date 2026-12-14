"""Build a new Word package and apply formatting from an optional reference."""

from copy import deepcopy

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.shared import Emu, Inches, Pt
from lxml import etree


_TABLE_PROPERTY_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
    "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
)
_REFERENCE_TABLE_PROPERTIES = {
    "tblStyleRowBandSize", "tblStyleColBandSize", "jc", "tblCellSpacing", "tblInd",
    "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
}
_REFERENCE_CELL_PROPERTIES = {qn(f"w:{tag}") for tag in ("tcBorders", "shd", "tcMar", "vAlign")}
_PAGE_PROPERTIES = (
    "page_width", "page_height", "orientation", "top_margin", "bottom_margin",
    "left_margin", "right_margin", "gutter", "header_distance", "footer_distance",
)
_FORMATTING_EXCLUSIONS = {
    qn(f"w:{tag}") for tag in (
        "numPr", "numId", "abstractNumId", "pPrChange", "rPrChange", "tblPrChange",
        "trPrChange", "tcPrChange", "tblGridChange", "ins", "del", "moveFrom", "moveTo", "rsid",
    )
}
_STYLE_TYPES = {"paragraph", "character", "table"}
_STYLE_LINKS = ("basedOn", "next", "link")
_WORD_NS = qn("w:style").split("}")[0] + "}"
_DRAWING_NS = qn("a:theme").split("}")[0] + "}"


def new_document(reference_doc, title, author):
    document = Document()
    _apply_defaults(document)
    sample_table = None
    if reference_doc is not None:
        reference = Document(reference_doc)
        _apply_reference_styles(document, reference)
        _apply_reference_theme(document, reference)
        for name in _PAGE_PROPERTIES:
            value = getattr(reference.sections[0], name)
            if value is not None:
                setattr(document.sections[0], name, value)
        sample_table = reference.tables[0] if reference.tables else None
    _sync_effect_styles(document)
    document.core_properties.title = title
    document.core_properties.author = author
    return document, sample_table


def _apply_defaults(document):
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(1)

    styles = document.styles
    normal = styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "SimSun")
    normal.paragraph_format.space_after = Pt(6)

    for level, size in enumerate((20, 16, 14, 12, 11, 11), start=1):
        styles[f"Heading {level}"].font.size = Pt(size)
    styles["List Paragraph"].paragraph_format.space_after = Pt(3)
    styles["Quote"].font.italic = True
    styles["Caption"].font.size = Pt(9)
    code = styles.add_style("Source Code", WD_STYLE_TYPE.PARAGRAPH)
    code.base_style = normal
    code.font.name = "Courier New"
    code.font.size = Pt(10)


def _formatting_copy(node, namespace=_WORD_NS):
    result = deepcopy(node)
    for child in list(result.iter()):
        if child is not result and (
            not isinstance(child.tag, str) or not child.tag.startswith(namespace)
            or child.tag in _FORMATTING_EXCLUSIONS or child.tag == f"{_DRAWING_NS}extLst"
        ):
            child.getparent().remove(child)
            continue
        child.text = None
        child.tail = None
        for attribute in list(child.attrib):
            if attribute.startswith("{") and not attribute.startswith(namespace):
                del child.attrib[attribute]
    return result


def _style_key(style):
    name = style.find(qn("w:name"))
    return (style.get(qn("w:type")), name.get(qn("w:val"), "").casefold() if name is not None else "")


def _apply_reference_styles(document, reference):
    target, source = document.styles.element, reference.styles.element
    defaults = source.find(qn("w:docDefaults"))
    if defaults is not None:
        existing = target.find(qn("w:docDefaults"))
        if existing is None:
            target.insert(0, _formatting_copy(defaults))
        else:
            target.replace(existing, _formatting_copy(defaults))

    copied = {}
    by_name = {}
    for style in source.findall(qn("w:style")):
        key = _style_key(style)
        style_id = style.get(qn("w:styleId"))
        if key[0] in _STYLE_TYPES and key[1] and style_id and style_id not in copied and key not in by_name:
            copied[style_id] = _formatting_copy(style)
            by_name[key] = style_id

    original_ids = {}
    retained = {}
    target_styles = target.findall(qn("w:style"))
    reserved_ids = set(copied) | {style.get(qn("w:styleId")) for style in target_styles}
    for style in target_styles:
        style_id = style.get(qn("w:styleId"))
        equivalent = by_name.get(_style_key(style))
        if equivalent is not None:
            target.remove(style)
            original_ids[style_id] = equivalent
            continue
        if style_id in copied:
            # The same ID can name a different source style. Keep the built-in role.
            new_id = f"WordService{style_id}"
            while new_id in reserved_ids:
                new_id = f"_{new_id}"
            reserved_ids.add(new_id)
            original_ids[style_id] = new_id
            style.set(qn("w:styleId"), new_id)
            style_id = new_id
        retained[style_id] = style
    for style in copied.values():
        target.append(style)

    styles = retained | copied
    default_styles = {}
    for style in [*copied.values(), *retained.values()]:
        kind = style.get(qn("w:type"))
        if style.get(qn("w:default")) in {"1", "true", "on"}:
            if kind in default_styles:
                del style.attrib[qn("w:default")]
            else:
                default_styles[kind] = style

    for style_id, style in styles.items():
        kind = style.get(qn("w:type"))
        for name in _STYLE_LINKS:
            link = style.find(qn(f"w:{name}"))
            if link is None:
                continue
            linked_id = link.get(qn("w:val"))
            if style_id in retained:
                linked_id = original_ids.get(linked_id, linked_id)
            linked = styles.get(linked_id)
            expected_type = {"paragraph": "character", "character": "paragraph"}.get(kind) if name == "link" else kind
            if linked is None or linked.get(qn("w:type")) != expected_type:
                style.remove(link)
            else:
                link.set(qn("w:val"), linked_id)

    # Blank-package numbering definitions may name the original Word styles.
    for binding in list(document.part.numbering_part.element.iter(qn("w:pStyle"))):
        style_id = binding.get(qn("w:val"))
        new_id = original_ids.get(style_id, style_id)
        if new_id in styles:
            binding.set(qn("w:val"), new_id)
        else:
            binding.getparent().remove(binding)


def _apply_reference_theme(document, reference):
    try:
        source_part = reference.part.part_related_by(RT.THEME)
    except (KeyError, ValueError):
        return
    target_part = document.part.part_related_by(RT.THEME)
    source = etree.fromstring(source_part.blob).find(qn("a:themeElements"))
    target_root = etree.fromstring(target_part.blob)
    target = target_root.find(qn("a:themeElements"))
    if source is None or target is None:
        return
    for tag in ("a:clrScheme", "a:fontScheme"):
        scheme, old = source.find(qn(tag)), target.find(qn(tag))
        if scheme is not None and old is not None:
            target.replace(old, _formatting_copy(scheme, _DRAWING_NS))
    target_part._blob = _xml_bytes(target_root)


def _xml_bytes(node):
    return etree.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def _sync_effect_styles(document):
    for rel in document.part.rels.values():
        if rel.reltype.endswith("/stylesWithEffects"):
            rel.target_part._blob = _xml_bytes(document.styles.element)
            return


def _east_asia(fonts):
    if fonts is not None:
        for name in ("w:eastAsia", "w:eastAsiaTheme"):
            value = fonts.get(qn(name))
            if value:
                return qn(name), value
    return None


def style_east_asia(style):
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        properties = style.element.find(qn("w:rPr"))
        if properties is not None:
            font = _east_asia(properties.find(qn("w:rFonts")))
            if font:
                return font
        style = style.base_style
    return None


def default_east_asia(document):
    normal_font = style_east_asia(document.styles.default(WD_STYLE_TYPE.PARAGRAPH))
    if normal_font:
        return normal_font
    fonts = document.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr/w:rFonts")
    return (fonts and _east_asia(fonts[0])) or (qn("w:eastAsia"), "SimSun")


def set_run_east_asia(run, default_font):
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    if not _east_asia(fonts):
        fonts.set(*default_font)


def content_width(document):
    section = document.sections[0]
    return max(
        Inches(1),
        (section.page_width or Inches(8.5))
        - (section.left_margin or 0) - (section.right_margin or 0) - (section.gutter or 0),
    )


def format_table(table, sample, total_width):
    if sample is None:
        table.style = "Table Grid"
        return
    table.style = table.part.document.styles.get_by_id(sample.style.style_id, WD_STYLE_TYPE.TABLE)
    properties = table._tbl.tblPr
    for index, name in enumerate(_TABLE_PROPERTY_ORDER):
        if name not in _REFERENCE_TABLE_PROPERTIES:
            continue
        inherited = sample._tbl.tblPr.find(qn(f"w:{name}"))
        if inherited is None:
            continue
        current = properties.find(qn(f"w:{name}"))
        if current is not None:
            properties.remove(current)
        properties.insert_element_before(
            _formatting_copy(inherited), *(f"w:{later}" for later in _TABLE_PROPERTY_ORDER[index + 1:])
        )

    # The template's column proportions only correspond to a table of the same shape.
    columns = [column.width for column in sample.columns]
    if len(columns) == len(table.columns) and all(columns):
        template_width = sum(columns)
        widths = [Emu(min(total_width, template_width) * width // template_width) for width in columns]
        for column, width in zip(table.columns, widths):
            column.width = width
        for row in table.rows:
            for cell, width in zip(row.cells, widths):
                cell.width = width


def format_cell(cell, sample_cell):
    """Copy visual properties and return optional source paragraph/run formatting."""
    if sample_cell is None:
        return None, None
    reference_properties = sample_cell._tc.tcPr
    if reference_properties is not None:
        properties = cell._tc.get_or_add_tcPr()
        for child in reference_properties:
            if child.tag in _REFERENCE_CELL_PROPERTIES:
                properties.append(_formatting_copy(child))
    paragraph = sample_cell.paragraphs[0]
    run = next((run for run in paragraph.runs if run.text.strip()), None)
    return paragraph, run


def apply_run_formatting(run, sample):
    properties = sample._r.rPr
    if properties is not None:
        run._r.insert(0, _formatting_copy(properties))
