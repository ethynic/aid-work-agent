"""对 XLSX 包执行局部 XML 修改，未编辑部件按原始字节复制。"""

from copy import copy
from pathlib import PurePosixPath
from posixpath import join, normpath
from shutil import copyfileobj
from zipfile import ZipFile

from lxml import etree
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.utils.datetime import MAC_EPOCH, WINDOWS_EPOCH

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOCUMENT_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WORKBOOK_PART = "xl/workbook.xml"
CONTENT_TYPES_PART = "[Content_Types].xml"


class UnsupportedWorkbook(ValueError):
    """包内工作簿格式超出显式映射支持范围。"""


def tag(name: str) -> str:
    return f"{{{MAIN_NS}}}{name}"


def address(row: int, column: int) -> str:
    return f"{get_column_letter(column)}{row}"


def relationship_part(part: str) -> str:
    path = PurePosixPath(part)
    return str(path.parent / "_rels" / (path.name + ".rels"))


def related_part(part: str, target: str) -> str:
    return normpath(target.lstrip("/") if target.startswith("/") else join(str(PurePosixPath(part).parent), target))


class XlsxPackage:
    """工作簿关系、工作表 XML 及增量保存。调用方管理源 ZipFile 生命周期。"""

    def __init__(self, archive: ZipFile):
        self.archive = archive
        self.parts = set(archive.namelist())
        self._roots = {}
        self.modified = set()
        self.removed = set()
        if not any(
            item.get("PartName") == "/" + WORKBOOK_PART and item.get("ContentType") ==
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
            for item in self.root(CONTENT_TYPES_PART)
        ):
            raise UnsupportedWorkbook("仅支持标准 .xlsx 工作簿，不能通过更改文件扩展名转换")
        book = self.root(WORKBOOK_PART)
        if book.tag != tag("workbook"):
            raise UnsupportedWorkbook("仅支持标准 .xlsx 工作簿")
        rels = self.relationships(WORKBOOK_PART)
        self.sheets = {}
        for elm in book.find(tag("sheets")):
            rel_type, part = rels[elm.get(f"{{{DOCUMENT_REL_NS}}}id")]
            if rel_type.endswith("/worksheet"):
                self.sheets[elm.get("name")] = part
        settings = book.find(tag("workbookPr"))
        date1904 = settings is not None and settings.get("date1904") in ("1", "true")
        self.epoch = MAC_EPOCH if date1904 else WINDOWS_EPOCH

    def root(self, part: str):
        if part not in self._roots:
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            self._roots[part] = etree.fromstring(self.archive.read(part), parser=parser)
        return self._roots[part]

    def relationships(self, part: str):
        rel_part = relationship_part(part)
        if rel_part not in self.parts:
            return {}
        return {
            elm.get("Id"): (elm.get("Type"), related_part(part, elm.get("Target")))
            for elm in self.root(rel_part)
            if elm.get("TargetMode") != "External"
        }

    def worksheet(self, name: str):
        return WorksheetXml(self.root(self.sheets[name]))

    def recalculate(self):
        """作废旧计算链，要求桌面 Excel 用本次数据重新计算。"""
        book = self.root(WORKBOOK_PART)
        calc = book.find(tag("calcPr"))
        if calc is None:
            calc = etree.Element(tag("calcPr"), calcId="0")
            predecessors = {"fileVersion", "fileSharing", "workbookPr", "workbookProtection",
                            "bookViews", "sheets", "functionGroups", "externalReferences", "definedNames"}
            last_index = max(i for i, el in enumerate(book) if etree.QName(el).localname in predecessors)
            book.insert(last_index + 1, calc)
        calc.attrib.update({"calcMode": "auto", "fullCalcOnLoad": "1", "forceFullCalc": "1"})
        self.modified.add(WORKBOOK_PART)

        relations = relationship_part(WORKBOOK_PART)
        for elm in list(self.root(relations)):
            if elm.get("Type", "").endswith("/calcChain"):
                self.removed.add(related_part(WORKBOOK_PART, elm.get("Target")))
                self.root(relations).remove(elm)
                self.modified.add(relations)
        if self.removed:
            types = self.root(CONTENT_TYPES_PART)
            for elm in list(types):
                if (elm.get("PartName") or "").lstrip("/") in self.removed:
                    types.remove(elm)
                    self.modified.add(CONTENT_TYPES_PART)

    def save(self, destination):
        with ZipFile(destination, "w") as output:
            for original in self.archive.infolist():
                part = original.filename
                if part in self.removed:
                    continue
                info = copy(original)
                if part in self.modified:
                    data = etree.tostring(self.root(part), encoding="UTF-8", xml_declaration=True)
                    output.writestr(info, data)
                else:
                    with self.archive.open(original) as src, output.open(info, "w") as dst:
                        copyfileobj(src, dst)


class WorksheetXml:
    def __init__(self, root):
        self.root = root
        self.data = root.find(tag("sheetData"))
        self.index_rows()

    def index_rows(self):
        self.rows = {int(row.get("r")): row for row in self.data.findall(tag("row"))}
        self.cells = {
            coordinate_to_tuple(cell.get("r")): cell
            for row in self.rows.values() for cell in row.findall(tag("c"))
        }

    def cell(self, row: int, column: int, *, create: bool = False):
        existing = self.cells.get((row, column))
        if existing is not None or not create:
            return existing
        row_element = self.rows.get(row)
        if row_element is None:
            row_element = etree.Element(tag("row"), r=str(row))
            for i, other in enumerate(self.data):
                if int(other.get("r")) > row:
                    self.data.insert(i, row_element)
                    break
            else:
                self.data.append(row_element)
            self.rows[row] = row_element
        cell = etree.Element(tag("c"), r=address(row, column))
        row_element.attrib.pop("spans", None)
        for i, other in enumerate(row_element):
            if other.tag != tag("c") or coordinate_to_tuple(other.get("r"))[1] > column:
                row_element.insert(i, cell)
                break
        else:
            row_element.append(cell)
        self.cells[row, column] = cell
        return cell

    def update_dimension(self):
        dimension = self.root.find(tag("dimension"))
        if dimension is None or not self.cells:
            return
        min_row = min(row for row, _ in self.cells)
        max_row = max(row for row, _ in self.cells)
        min_col = min(col for _, col in self.cells)
        max_col = max(col for _, col in self.cells)
        first, last = address(min_row, min_col), address(max_row, max_col)
        dimension.set("ref", first if first == last else f"{first}:{last}")
