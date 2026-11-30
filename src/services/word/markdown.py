"""Render Markdown syntax as native Word paragraphs, lists, tables and images."""

from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from docx.document import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.image.exceptions import InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.shared import Emu, RGBColor, Twips
from markdown_it import MarkdownIt
from markdown_it.rules_block.table import escapedSplit
from markdown_it.tree import SyntaxTreeNode

from .markdown_numbering import INDENT_STEP, MAX_LIST_LEVEL, MarkdownNumbering, element, set_number
from .markdown_reference import (
    apply_run_formatting, content_width, default_east_asia, format_cell, format_table,
    new_document, set_run_east_asia, style_east_asia,
)


_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CODE_SPANS = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
_DIVIDER_CELL = re.compile(r":?[-—–―]+:?")
_BARE_HTTP_URL = re.compile(r'https?://[^\s<>"，。；]+')
_ALIGNMENTS = {
    "text-align:left": WD_ALIGN_PARAGRAPH.LEFT,
    "text-align:center": WD_ALIGN_PARAGRAPH.CENTER,
    "text-align:right": WD_ALIGN_PARAGRAPH.RIGHT,
}


def _code_lines(tokens):
    return {line for token in tokens if token.type in {"fence", "code_block"} and token.map
            for line in range(*token.map)}


def _expand_newlines(line):
    parts = []
    end = 0
    for match in _CODE_SPANS.finditer(line):
        parts.append(line[end:match.start()].replace("\\n", "\n"))
        parts.append(match[0])
        end = match.end()
    parts.append(line[end:].replace("\\n", "\n"))
    return "".join(parts)


def _markdown_tokens(text):
    parser = MarkdownIt("commonmark").enable(("table", "strikethrough"))
    text = _CONTROL_CHARACTERS.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    current = parser.parse(text)
    if "\\n" in text:
        code = _code_lines(current)
        text = "\n".join(line if index in code else _expand_newlines(line)
                         for index, line in enumerate(text.split("\n")))
        current = parser.parse(text)

    # Repair the LLM's common leading-pipe table shorthand. The Markdown
    # parser still owns the actual cell boundaries and alignment semantics.
    code = _code_lines(current)
    parsed_tables = {line for token in current if token.type == "table_open" for line in range(*token.map)}
    lines = text.split("\n")
    normalized = []
    for index, raw in enumerate(lines):
        line = raw.lstrip(" ")
        if (
            index in code or index in parsed_tables or len(raw) - len(line) > 3
            or not line.startswith("|") or index + 1 == len(lines)
        ):
            normalized.append(raw)
            continue
        preceding = lines[index - 1].lstrip(" ") if index else ""
        next_line = lines[index + 1].lstrip(" ")
        if preceding.startswith("|") or not next_line.startswith("|"):
            normalized.append(raw)
            continue
        cells = _pipe_cells(line)
        next_cells = _pipe_cells(next_line)
        if not cells or all(_DIVIDER_CELL.fullmatch(cell) for cell in cells):
            normalized.append(raw)
            continue
        if index and lines[index - 1].strip():
            normalized.append("")
        normalized.append(raw)
        indent = raw[:len(raw) - len(line)]
        if len(next_cells) == len(cells) and all(_DIVIDER_CELL.fullmatch(cell) for cell in next_cells):
            lines[index + 1] = indent + "|" + "|".join(re.sub("[—–―]", "-", cell) for cell in next_cells) + "|"
        else:
            normalized.append(indent + "|" + "|".join("---" for _ in cells) + "|")
    return parser.parse("\n".join(normalized)) if normalized != text.split("\n") else current


def _pipe_cells(line):
    cells = [cell.strip() for cell in escapedSplit(line.strip())]
    if cells and not cells[0]:
        cells.pop(0)
    if cells and not cells[-1]:
        cells.pop()
    return cells


def _heading_anchor(nodes):
    text = "".join(_inline_text(node) for node in nodes)
    words = re.sub(r"[^\w. -]", "", text.lower())
    return re.sub(r"\s+", "-", words.strip())


def _inline_text(node):
    if node.type in {"text", "code_inline", "image"}:
        return node.content
    return "".join(_inline_text(child) for child in node.children)


class _MediaTag(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.foreign = False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        self.foreign = True

    def handle_data(self, data):
        self.foreign |= bool(data.strip())


def markdown_image_sources(markdown: str) -> set[str]:
    """Return rendered image destinations for the caller to authorize."""
    sources = set()
    tokens = _markdown_tokens(markdown)
    while tokens:
        token = tokens.pop()
        if token.type == "image":
            sources.add(token.attrGet("src"))
        elif token.type in {"html_inline", "html_block"}:
            tag = _media_tag(token.content)
            if tag and tag[0] == "img" and tag[1].get("src"):
                sources.add(tag[1]["src"])
        tokens.extend(token.children or ())
    return sources


def _media_tag(source):
    fragment = _MediaTag()
    fragment.feed(source)
    if len(fragment.tags) == 1 and not fragment.foreign:
        return fragment.tags[0]
    return None


class _WordMarkdown:
    def __init__(self, document, sample_table, image_paths):
        self.document = document
        self.sample_table = sample_table
        self.image_paths = image_paths or {}
        self.width = content_width(document)
        self.numbering = MarkdownNumbering(document)
        self.style_fonts = {}
        self.default_font = default_east_asia(document)
        self.bookmarks = {}
        self.regions = {}

    def render(self, nodes):
        self._identify_headings(nodes)
        self._blocks(nodes)

    def _identify_headings(self, nodes):
        for node in nodes:
            if node.type == "heading":
                slug = _heading_anchor(node.children[0].children) or "section"
                anchor = slug
                suffix = 1
                while anchor in self.bookmarks:
                    anchor = f"{slug}-{suffix}"
                    suffix += 1
                bookmark = len(self.bookmarks) + 1
                self.bookmarks[anchor] = f"HeadingAnchor{bookmark}"
                self.regions[node] = (bookmark, self.bookmarks[anchor])
            self._identify_headings(node.children)

    def _paragraph(self, style=None):
        return self.document.add_paragraph(style=style if style in self.document.styles else None)

    def _blocks(self, nodes, *, quote=False, level=-1, number=None, indent=None):
        for node in nodes:
            kind = node.type
            width = max(Twips(1), self.width - (indent or 0))
            if kind == "heading":
                paragraph = self._paragraph(f"Heading {node.tag[1:]}")
                ident, name = self.regions[node]
                paragraph._p.append(element("bookmarkStart", id=ident, name=name))
                self._inlines(paragraph, node.children[0].children, width)
                paragraph._p.append(element("bookmarkEnd", id=ident))
            elif kind == "paragraph":
                paragraph = self._paragraph("List Paragraph" if number is not None else "Quote" if quote else None)
                if number is not None:
                    set_number(paragraph, number, level)
                    number = None
                elif indent is not None:
                    paragraph.paragraph_format.left_indent = indent
                inlines = node.children[0].children
                if len(inlines) == 1 and inlines[0].type == "image":
                    self._figure(paragraph, inlines[0], width)
                else:
                    self._inlines(paragraph, inlines, width)
            elif kind in {"ordered_list", "bullet_list"}:
                self._list(node, level)
            elif kind == "blockquote":
                self._blocks(node.children, quote=True, level=level, indent=indent)
            elif kind == "table":
                self._table(node)
            elif kind == "hr":
                self.document.add_page_break()
            elif kind in {"fence", "code_block"}:
                paragraph = self._paragraph("Source Code")
                if number is not None:
                    set_number(paragraph, number, level)
                    number = None
                elif indent is not None:
                    paragraph.paragraph_format.left_indent = indent
                run = paragraph.add_run(node.content.removesuffix("\n"))
                if paragraph.style.name != "Source Code":
                    run.font.name = "Courier New"
                self._east_asia(paragraph, run)
            elif kind == "html_block":
                self._html(self._paragraph(), node.content.strip(), width, {})
            else:
                self._blocks(node.children, quote=quote, level=level, indent=indent)

    def _list(self, node, previous_level):
        level = min(previous_level + 1, MAX_LIST_LEVEL)
        ordered = node.type == "ordered_list"
        list_id = self.numbering.list_id(ordered, node.markup, level, int(node.attrs.get("start", 1)))
        indent = Twips((level + 2) * INDENT_STEP)
        for item in node.children:
            blocks = item.children
            if not blocks or blocks[0].type not in {"paragraph", "fence", "code_block"}:
                set_number(self._paragraph("List Paragraph"), list_id, level)
                self._blocks(blocks, level=level, indent=indent)
            else:
                self._blocks(blocks, level=level, number=list_id, indent=indent)

    def _table(self, node):
        markdown_rows = [row for section in node.children for row in section.children]
        table = self.document.add_table(rows=len(markdown_rows), cols=len(markdown_rows[0].children))
        format_table(table, self.sample_table, self.width)
        samples = []
        if self.sample_table is not None and len(self.sample_table.rows):
            samples.append(self.sample_table.rows[0].cells)
            if len(self.sample_table.rows) > 1:
                samples.append(self.sample_table.rows[1].cells)
        for index, (row, markdown_row) in enumerate(zip(table.rows, markdown_rows)):
            is_header = index == 0
            reference_cells = samples[int(not is_header)] if len(samples) > int(not is_header) else ()
            if is_header:
                row._tr.get_or_add_trPr().append(element("tblHeader"))
            for column, (cell, markdown_cell) in enumerate(zip(row.cells, markdown_row.children)):
                sample = reference_cells[min(column, len(reference_cells) - 1)] if reference_cells else None
                reference, reference_run = format_cell(cell, sample)
                paragraph = cell.paragraphs[0]
                if reference is not None:
                    paragraph.style = self.document.styles.get_by_id(reference.style.style_id, WD_STYLE_TYPE.PARAGRAPH)
                    paragraph.alignment = reference.alignment
                if is_header and len(markdown_rows) > 1:
                    paragraph.paragraph_format.keep_with_next = True
                alignment = _ALIGNMENTS.get(markdown_cell.attrs.get("style"))
                if alignment is not None:
                    paragraph.alignment = alignment
                width = max(Twips(1), min(cell.width or self.width, self.width) - Twips(216))
                if markdown_cell.children:
                    options = {"base_run": reference_run, "bold": True if is_header and reference_run is None else None}
                    self._inlines(paragraph, markdown_cell.children[0].children, width, **options)

    def _east_asia(self, paragraph, run):
        style_id = paragraph._p.style
        if style_id not in self.style_fonts:
            self.style_fonts[style_id] = style_east_asia(paragraph.style)
        if not self.style_fonts[style_id]:
            set_run_east_asia(run, self.default_font)

    def _run(self, paragraph, text, *, base_run=None, bold=None, italic=None, strike=None, link=None, code=False):
        run = paragraph.add_run(text)
        if base_run is not None:
            apply_run_formatting(run, base_run)
        if link is not None:
            link.append(run._r)
            if "Hyperlink" in self.document.styles:
                run.style = "Hyperlink"
            else:
                run.font.color.rgb = RGBColor.from_string("0563C1")
                run.underline = True
        for name, value in (("bold", bold), ("italic", italic), ("strike", strike)):
            if value is not None:
                setattr(run.font, name, value)
        if code:
            run.font.name = "Courier New"
        self._east_asia(paragraph, run)
        return run

    def _inlines(self, paragraph, nodes, width, **options):
        for node in nodes:
            kind = node.type
            if kind == "text":
                self._text(paragraph, node.content, options)
            elif kind in {"strong", "em", "s"}:
                prop = {"strong": "bold", "em": "italic", "s": "strike"}[kind]
                self._inlines(paragraph, node.children, width, **{**options, prop: True})
            elif kind == "link":
                link = self._link(paragraph, node.attrs["href"])
                self._inlines(paragraph, node.children, width, **{**options, "link": link})
            elif kind == "image":
                alt = "".join(_inline_text(child) for child in node.children)
                self._picture(paragraph, node.attrs["src"], alt, width, options)
            elif kind == "softbreak":
                self._run(paragraph, " ", **options)
            elif kind == "hardbreak":
                self._run(paragraph, "\n", **options)
            elif kind == "code_inline":
                self._run(paragraph, node.content, **options, code=True)
            elif kind == "html_inline":
                self._html(paragraph, node.content, width, options)
            elif node.children:
                self._inlines(paragraph, node.children, width, **options)
            elif node.content:
                self._run(paragraph, node.content, **options)

    def _text(self, paragraph, text, options):
        if not text:
            return
        if options.get("link") is not None or "http" not in text:
            self._run(paragraph, text, **options)
            return
        end = 0
        for match in _BARE_HTTP_URL.finditer(text):
            target = match[0].rstrip(".,;:!?")
            while target.endswith(")") and target.count(")") > target.count("("):
                target = target[:-1]
            if end < match.start():
                self._run(paragraph, text[end:match.start()], **options)
            self._run(paragraph, target, **{**options, "link": self._link(paragraph, target)})
            end = match.start() + len(target)
        if end < len(text):
            self._run(paragraph, text[end:], **options)

    def _link(self, paragraph, target):
        if target.startswith("#"):
            anchor = self.bookmarks.get(unquote(target[1:]))
            if not anchor:
                return None
            hyperlink = element("hyperlink", anchor=anchor)
        else:
            try:
                if urlsplit(target).scheme.lower() not in {"http", "https", "mailto"}:
                    return None
            except ValueError:
                return None
            hyperlink = element("hyperlink")
            hyperlink.set(qn("r:id"), paragraph.part.relate_to(target, RT.HYPERLINK, is_external=True))
        paragraph._p.append(hyperlink)
        return hyperlink

    def _figure(self, paragraph, image, width):
        alt = "".join(_inline_text(child) for child in image.children)
        if self._picture(paragraph, image.attrs["src"], alt, width, {}) and alt.strip():
            paragraph.paragraph_format.keep_with_next = True
            style = "Image Caption" if "Image Caption" in self.document.styles else "Caption"
            self._inlines(self._paragraph(style), image.children, width)

    def _picture(self, paragraph, source, alt, width, options):
        path = self.image_paths.get(source) or self.image_paths.get(unquote(source))
        if path is None:
            if alt:
                self._run(paragraph, alt, **options)
            return False
        run = self._run(paragraph, "", **options)
        try:
            picture = run.add_picture(str(path))
        except (OSError, ValueError, InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError):
            run.text = alt
            return False
        if picture.width > width:
            picture.height = Emu(picture.height * width // picture.width)
            picture.width = Emu(width)
        properties = picture._inline.docPr
        if alt:
            properties.set("descr", alt)
        return True

    def _html(self, paragraph, source, width, options):
        media = _media_tag(source)
        if media:
            tag, attrs = media
            if tag == "br":
                self._run(paragraph, "\n", **options)
                return
            if tag == "img":
                self._picture(paragraph, attrs.get("src") or "", attrs.get("alt") or "", width, options)
                return
        self._run(paragraph, source, **options)


def render_markdown(
    markdown: str,
    *,
    reference_doc: str | Path | None = None,
    title: str = "",
    author: str = "",
    image_paths: Mapping[str, str | Path] | None = None,
) -> Document:
    """Render new content, using only explicit reference and authorized image files."""
    document, sample_table = new_document(reference_doc, title, author)
    renderer = _WordMarkdown(document, sample_table, image_paths)
    renderer.render(SyntaxTreeNode(_markdown_tokens(markdown)).children)
    return document
