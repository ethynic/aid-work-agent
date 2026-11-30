"""Build a new Word document from the formatting of a reference document."""

from copy import deepcopy
import re

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.shared import Emu, Inches


_STYLE_RELATIONSHIPS = {
    "styles", "stylesWithEffects", "settings", "webSettings", "fontTable", "theme", "numbering",
}
_TABLE_PROPERTY_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
    "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
)
_REFERENCE_TABLE_PROPERTIES = {
    "tblStyleRowBandSize", "tblStyleColBandSize", "jc", "tblCellSpacing", "tblInd",
    "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
}
_REFERENCE_CELL_PROPERTIES = {qn(f"w:{tag}") for tag in ("tcBorders", "shd", "tcMar", "vAlign")}
_DOCVARIABLE_FIELD = re.compile(r'^\s*DOCVARIABLE\s+(?:"([^"]+)"|([^\s\\"]+))', re.IGNORECASE)
_SIMPLE_FIELD = qn("w:fldSimple")
_FIELD_CHARACTER = qn("w:fldChar")
_FIELD_INSTRUCTION = qn("w:instrText")


def new_document(reference_doc, title, author):
    if reference_doc is None:
        document = Document()
        sample_table = None
    else:
        document = Document(reference_doc)
        sample_table = document.tables[0] if document.tables else None
        # Existing generation uses the first reference section and a single new body.
        first_section = deepcopy(document.sections[0]._sectPr)
        for change in first_section.findall(qn("w:sectPrChange")):
            first_section.remove(change)
        body = document._element.body
        for child in list(body):
            body.remove(child)
        body.append(first_section)
        stationery_ids = {
            child.get(qn("r:id"))
            for tag in ("w:headerReference", "w:footerReference")
            for child in first_section.findall(qn(tag))
        }
        _trim_document_variables(document, stationery_ids)
        for rid, rel in list(document.part.rels.items()):
            if rid not in stationery_ids and rel.reltype.rsplit("/", 1)[-1] not in _STYLE_RELATIONSHIPS:
                del document.part.rels[rid]
        package_rels = document.part.package.rels
        for rid, rel in list(package_rels.items()):
            if rel.reltype.rsplit("/", 1)[-1] != "officeDocument":
                del package_rels[rid]
    document.core_properties.title = title
    document.core_properties.author = author
    return document, sample_table


def _stationery_field_codes(root):
    stack = []
    for node in root.iter(_SIMPLE_FIELD, _FIELD_CHARACTER, _FIELD_INSTRUCTION):
        if node.tag == _SIMPLE_FIELD:
            yield node.get(qn("w:instr"), "")
        elif node.tag == _FIELD_CHARACTER:
            kind = node.get(qn("w:fldCharType"))
            if kind == "begin":
                stack.append([])
            elif stack and kind in {"separate", "end"}:
                instruction = stack.pop()
                if instruction is not None:
                    yield "".join(instruction)
                if kind == "separate":
                    stack.append(None)
        elif stack and stack[-1] is not None:
            stack[-1].append(node.text or "")


def _trim_document_variables(document, stationery_ids):
    try:
        settings = document.part.part_related_by(RT.SETTINGS).element
    except KeyError:
        return
    variables = settings.find(qn("w:docVars"))
    if variables is None:
        return
    used = set()
    for rel in document.part.rels.values():
        if rel.rId in stationery_ids and not rel.is_external and rel.reltype in {RT.HEADER, RT.FOOTER}:
            for code in _stationery_field_codes(rel.target_part.element):
                match = _DOCVARIABLE_FIELD.match(code)
                if match:
                    used.add((match[1] or match[2]).casefold())
    for variable in variables.findall(qn("w:docVar")):
        if variable.get(qn("w:name"), "").casefold() not in used:
            variables.remove(variable)
    if not len(variables):
        settings.remove(variables)


def _east_asia(fonts):
    if fonts is not None:
        return fonts.get(qn("w:eastAsia")) or fonts.get(qn("w:eastAsiaTheme"))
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


def set_run_east_asia(run, default_font):
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    if not _east_asia(fonts):
        fonts.set(qn("w:eastAsia"), default_font)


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
    table.style = sample.style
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
            deepcopy(inherited), *(f"w:{later}" for later in _TABLE_PROPERTY_ORDER[index + 1:])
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
                properties.append(deepcopy(child))
    paragraph = sample_cell.paragraphs[0]
    run = next((run for run in paragraph.runs if run.text.strip()), None)
    return paragraph, run
