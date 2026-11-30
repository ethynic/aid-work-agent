"""Inspect DOCX sample structure without resolving files or creating parts."""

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


def inspect_layout(template_path):
    """Return source coordinates, short table previews and the source digest."""
    document, digest = open_template(template_path)
    structure = {
        "paragraphs": [], "tables": [], "headers": [], "footers": [],
    }
    anchors = []
    compact_dump = []

    def add_anchor(coordinate, text, *, merged=False):
        if text.strip():
            compact_dump.append(f"{coordinate}|{text}")
            if not merged:
                anchors.append({"coord": coordinate, "text": text, "repr": repr(text)})

    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text
        if text.strip():
            structure["paragraphs"].append({"index": index, "text": text})
            add_anchor(f"P{index:03d}", text)

    tables_schema = []
    for table_index, table in enumerate(document.tables):
        rows = []
        for row_index, row in enumerate(table.rows):
            seen = set()
            cells = []
            for column, cell in enumerate(row.cells):
                merged = cell._tc in seen
                seen.add(cell._tc)
                cells.append({"col": column, "text": cell.text, "merged": merged})
                add_anchor(f"T{table_index} R{row_index:02d} C{column:02d}", cell.text, merged=merged)
            rows.append({"row": row_index, "cells": cells})
        structure["tables"].append({"index": table_index, "rows": rows})
        tables_schema.append({
            "table": table_index,
            "rows": len(rows),
            "cols": len(table.columns),
            "preview_rows": [[cell["text"] for cell in row["cells"]] for row in rows[:4]],
        })

    for section, (header, footer) in enumerate(default_header_footer(document)):
        for prefix, key, paragraphs in (("H", "headers", header), ("F", "footers", footer)):
            for index, paragraph in enumerate(paragraphs):
                if paragraph.text.strip():
                    structure[key].append({"section": section, "index": index, "text": paragraph.text})
                    add_anchor(f"{prefix}{section}-{index}", paragraph.text)

    return {
        "template_sha256": digest,
        "structure": structure,
        "text": "\n".join(compact_dump),
        "compact_dump": compact_dump,
        "anchors": anchors,
        "tables_schema": tables_schema,
    }
