"""Inspect DOCX sample structure without resolving files or creating parts."""

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from docx import Document


def open_template(template_path):
    with Path(template_path).open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
        source.seek(0)
        return Document(source), digest


def default_header_footer(document):
    """Yield the existing default header and footer of each section, including links."""
    header, footer = (), ()
    for section in document.sections:
        if not section.header.is_linked_to_previous:
            header = section.header.paragraphs
        if not section.footer.is_linked_to_previous:
            footer = section.footer.paragraphs
        yield header, footer


@dataclass(frozen=True)
class LayoutRegion:
    coord: str
    locator: dict
    paragraphs: tuple

    @property
    def text(self):
        return "\n".join(paragraph.text for paragraph in self.paragraphs)


def body_regions(document):
    for index, paragraph in enumerate(document.paragraphs):
        yield LayoutRegion(f"P{index:03d}", {
            "kind": "paragraph", "where": "body", "paragraph_index": index, "index": index,
        }, (paragraph,))


def cell_region(table, row, col, cell):
    return LayoutRegion(f"T{table} R{row:02d} C{col:02d}", {
        "kind": "cell", "where": "cell", "table": table, "row": row, "col": col,
    }, tuple(cell.paragraphs))


def header_footer_regions(document):
    for section, (header, footer) in enumerate(default_header_footer(document)):
        for prefix, part, paragraphs in (("H", "header", header), ("F", "footer", footer)):
            for index, paragraph in enumerate(paragraphs):
                yield LayoutRegion(f"{prefix}{section}-{index}", {
                    "kind": "paragraph", "where": "headerfooter", "section": section, "part": part, "index": index,
                }, (paragraph,))


def layout_regions(document):
    yield from body_regions(document)
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            for col_index, cell in enumerate(row.cells):
                yield cell_region(table_index, row_index, col_index, cell)
    yield from header_footer_regions(document)


def inspect_layout(template_path):
    """Return source coordinates, short table previews and the source digest."""
    document, digest = open_template(template_path)
    structure = {
        "paragraphs": [], "tables": [], "headers": [], "footers": [],
    }
    anchors = []
    compact_dump = []

    def add_anchor(region, text, *, merged=False):
        if text.strip():
            compact_dump.append(f"{region.coord}|{text}")
        if not merged:
            anchors.append({
                "coord": region.coord, "text": text, "repr": repr(text),
                "locator": {**region.locator, "expected_text": text},
            })

    for region in body_regions(document):
        text = region.text
        if text.strip():
            structure["paragraphs"].append({"index": region.locator["index"], "text": text})
        add_anchor(region, text)

    tables_schema = []
    for table_index, table in enumerate(document.tables):
        rows = []
        for row_index, row in enumerate(table.rows):
            seen = set()
            cells = []
            for column, cell in enumerate(row.cells):
                merged = cell._tc in seen
                seen.add(cell._tc)
                region = cell_region(table_index, row_index, column, cell)
                text = region.text
                cells.append({"col": column, "text": text, "merged": merged})
                add_anchor(region, text, merged=merged)
            rows.append({"row": row_index, "cells": cells})
        structure["tables"].append({"index": table_index, "rows": rows})
        tables_schema.append({
            "table": table_index,
            "rows": len(rows),
            "cols": len(table.columns),
            "preview_rows": [[cell["text"] for cell in row["cells"]] for row in rows[:4]],
        })

    for region in header_footer_regions(document):
        text = region.text
        coordinate = region.locator
        if text.strip():
            structure[coordinate["part"] + "s"].append({
                "section": coordinate["section"], "index": coordinate["index"], "text": text,
            })
        add_anchor(region, text)

    return {
        "template_sha256": digest,
        "structure": structure,
        "text": "\n".join(compact_dump),
        "compact_dump": compact_dump,
        "anchors": anchors,
        "tables_schema": tables_schema,
    }
