"""Generate independent native Word numbering for Markdown lists."""

from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.parts.numbering import NumberingPart


INDENT_STEP = 360  # quarter inch, in twips
MAX_LIST_LEVEL = 8


def element(tag, **attributes):
    node = OxmlElement(f"w:{tag}")
    for key, value in attributes.items():
        node.set(qn(f"w:{key}"), str(value))
    return node


class MarkdownNumbering:
    def __init__(self, document):
        self.document = document
        self.definitions = {}

    def list_id(self, ordered, marker, level, start):
        document_part = self.document.part
        try:
            part = document_part.part_related_by(RT.NUMBERING)
        except KeyError:
            part = NumberingPart(
                PackURI("/word/numbering.xml"), CT.WML_NUMBERING, element("numbering"), document_part.package
            )
            document_part.relate_to(part, RT.NUMBERING)
        numbering = part.element
        key = (ordered, marker if ordered else "")
        if key not in self.definitions:
            existing = [int(item.get(qn("w:abstractNumId"))) for item in numbering.findall(qn("w:abstractNum"))]
            abstract_id = max(existing, default=-1) + 1
            definition = element("abstractNum", abstractNumId=abstract_id)
            definition.append(element("multiLevelType", val="multilevel"))
            for index in range(MAX_LIST_LEVEL + 1):
                definition.append(self._level(index, ordered, marker))
            numbering.insert_element_before(definition, "w:num", "w:numIdMacAtCleanup")
            self.definitions[key] = abstract_id
        instance = numbering.add_num(self.definitions[key])
        if ordered and start != 1:
            instance.add_lvlOverride(level).add_startOverride(start)
        return instance.numId

    @staticmethod
    def _level(index, ordered, marker):
        level = element("lvl", ilvl=index)
        level.append(element("start", val=1))
        level.append(element("numFmt", val="decimal" if ordered else "bullet"))
        level.append(element("lvlText", val=f"%{index + 1}{marker}" if ordered else "•"))
        level.append(element("lvlJc", val="left"))
        properties = element("pPr")
        tab_position = (index + 2) * INDENT_STEP
        tabs = element("tabs")
        tabs.append(element("tab", val="num", pos=tab_position))
        properties.append(tabs)
        properties.append(element("ind", left=tab_position, hanging=INDENT_STEP))
        level.append(properties)
        return level


def set_number(paragraph, list_id, level):
    properties = paragraph._p.get_or_add_pPr().get_or_add_numPr()
    properties.get_or_add_ilvl().val = level
    properties.get_or_add_numId().val = list_id
