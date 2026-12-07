"""
知识库解析器不阻塞事件循环 + 大 PDF 远程派发回归测试

事故背景（2026-12-07 生产）：44MB / 296 页投标 PDF 上传，PDFParser.parse 在
事件循环内同步执行 pypdf 逐页 extract_text，gunicorn worker 心跳被堵死触发
WORKER TIMEOUT（pid 被强杀），前端提示「服务器响应异常」。

回归点：
1. pdf / word / ppt / excel 解析器的同步重活必须经 asyncio.to_thread 在
   工作线程执行（与 test_knowledge_upload_nonblocking.py 的落库线程口径一致）；
2. HEAVY_TOOLS_MODE=remote 且文件 ≥10MB 时 PDF 解析经重工具服务远程派发
   （tool=knowledge_parse），繁忙/不可用回退本地 to_thread，上传不失败；
3. heavy_tool_service.handlers 注册 knowledge_parse（产物写新文件，文本不走
   HTTP 内容）。
"""

import asyncio
import threading
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

from src.knowledge.parsers import ParseResult
from src.knowledge.parsers.excel_parser import ExcelParser
from src.knowledge.parsers.pdf_parser import (
    HEAVY_REMOTE_MIN_BYTES,
    PDFParser,
)
from src.knowledge.parsers.ppt_parser import PPTParser
from src.knowledge.parsers.word_parser import WordParser


def _make_pdf(tmp_path, pages: int = 1) -> str:
    from pypdf import PdfWriter

    path = tmp_path / "sample.pdf"
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    with open(path, "wb") as fh:
        writer.write(fh)
    return str(path)


class _ThreadRecordingReader:
    """PdfReader 替身：记录解析执行所在线程，页面返回固定文本"""

    seen_thread_ids = []

    def __init__(self, file_path):
        _ThreadRecordingReader.seen_thread_ids.append(threading.get_ident())
        self.pages = [_FakePage(f"page-{i} text") for i in range(3)]


class _FakePage:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text


class TestParseRunsOffEventLoop:
    """解析重活必须在工作线程执行，不阻塞事件循环"""

    @pytest.mark.asyncio
    async def test_pdf_parse_runs_in_worker_thread(self, tmp_path):
        path = _make_pdf(tmp_path)
        loop_thread_id = threading.get_ident()
        _ThreadRecordingReader.seen_thread_ids = []

        with patch("pypdf.PdfReader", _ThreadRecordingReader):
            result = await PDFParser().parse(path)

        assert isinstance(result, ParseResult)
        assert result.metadata["page_count"] == 3
        # 解析发生在工作线程，而非事件循环线程
        assert _ThreadRecordingReader.seen_thread_ids
        assert all(tid != loop_thread_id for tid in _ThreadRecordingReader.seen_thread_ids)

    @pytest.mark.asyncio
    async def test_word_parse_runs_in_worker_thread(self, tmp_path):
        from docx import Document

        path = tmp_path / "sample.docx"
        Document().save(path)

        loop_thread_id = threading.get_ident()
        seen = []

        real_document = __import__("docx", fromlist=["Document"]).Document

        def recording_document(*args, **kwargs):
            seen.append(threading.get_ident())
            return real_document(*args, **kwargs)

        with patch("docx.Document", recording_document):
            result = await WordParser().parse(str(path))

        assert isinstance(result, ParseResult)
        assert seen and all(tid != loop_thread_id for tid in seen)

    @pytest.mark.asyncio
    async def test_ppt_parse_runs_in_worker_thread(self, tmp_path):
        from pptx import Presentation

        path = tmp_path / "sample.pptx"
        Presentation().save(path)

        loop_thread_id = threading.get_ident()
        seen = []

        real_presentation = __import__("pptx", fromlist=["Presentation"]).Presentation

        def recording_presentation(*args, **kwargs):
            seen.append(threading.get_ident())
            return real_presentation(*args, **kwargs)

        with patch("pptx.Presentation", recording_presentation):
            result = await PPTParser().parse(str(path))

        assert isinstance(result, ParseResult)
        assert seen and all(tid != loop_thread_id for tid in seen)


class TestRemoteDispatchGate:
    """remote 模式 + 大文件才走重工具服务；local 模式零行为变化"""

    def _write_big_file(self, tmp_path) -> str:
        path = tmp_path / "big.pdf"
        path.write_bytes(b"%PDF-fake " + b"\0" * HEAVY_REMOTE_MIN_BYTES)
        return str(path)

    def test_gate_closed_in_local_mode(self, tmp_path):
        path = self._write_big_file(tmp_path)
        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=False):
            assert PDFParser._should_dispatch_remote(path) is False

    def test_gate_closed_for_small_file(self, tmp_path):
        path = _make_pdf(tmp_path)
        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=True):
            assert PDFParser._should_dispatch_remote(path) is False

    def test_gate_open_for_remote_mode_and_big_file(self, tmp_path):
        path = self._write_big_file(tmp_path)
        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=True):
            assert PDFParser._should_dispatch_remote(path) is True

    @pytest.mark.asyncio
    async def test_parse_remote_success_reads_product_file(self, tmp_path):
        # 远程路径不实际读 PDF 内容（解析在重容器），用大文件过大小阈值即可
        path = self._write_big_file(tmp_path)
        output_file = f"{path}.kbtext"
        remote_params = {}

        async def fake_execute(**kwargs):
            remote_params.update(kwargs)
            # 模拟重容器写产物文件
            with open(output_file, "w", encoding="utf-8") as fh:
                fh.write("remote parsed text")
            return {"success": True, "page_count": 7, "char_count": 17}

        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=True), \
                patch("src.services.heavy_tool_service.client.execute", side_effect=fake_execute):
            result = await PDFParser().parse(path)

        assert result.text == "remote parsed text"
        assert result.metadata["parse_via"] == "heavy_service"
        assert result.metadata["page_count"] == 7
        assert remote_params["tool"] == "knowledge_parse"
        assert remote_params["handler"] == "pdf"
        assert remote_params["params"]["output_file"] == output_file
        # 产物文件读后即删，不留残留
        import os
        assert not os.path.exists(output_file)

    @pytest.mark.asyncio
    async def test_parse_busy_falls_back_to_local(self, tmp_path):
        from src.services.heavy_tool_service.client import HeavyToolBusy

        path = _make_pdf(tmp_path)

        async def busy_execute(**kwargs):
            raise HeavyToolBusy()

        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=True), \
                patch("src.services.heavy_tool_service.client.execute", side_effect=busy_execute), \
                patch("pypdf.PdfReader", _ThreadRecordingReader):
            result = await PDFParser().parse(path)

        # 繁忙不失败：本地 to_thread 兜底出结果
        assert isinstance(result, ParseResult)
        assert result.metadata["page_count"] == 3
        assert "parse_via" not in result.metadata

    @pytest.mark.asyncio
    async def test_parse_remote_business_failure_falls_back(self, tmp_path):
        path = _make_pdf(tmp_path)

        async def fail_execute(**kwargs):
            return {"success": False, "error": "PDF 解析失败: encrypted"}

        with patch("src.services.heavy_tool_service.config.is_remote_mode", return_value=True), \
                patch("src.services.heavy_tool_service.client.execute", side_effect=fail_execute), \
                patch("pypdf.PdfReader", _ThreadRecordingReader):
            result = await PDFParser().parse(path)

        assert isinstance(result, ParseResult)
        assert result.metadata["page_count"] == 3


class TestExcelOffloopSplit:
    """Excel 两段线程拆分后行为与老路径一致"""

    @pytest.mark.asyncio
    async def test_excel_parse_row_chunks(self, tmp_path):
        from openpyxl import Workbook

        path = tmp_path / "sample.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "数据"
        ws.append(["名称", "数量"])
        ws.append(["苹果", "3"])
        ws.append(["香蕉", "5"])
        wb.save(path)

        result = await ExcelParser().parse(str(path))

        assert isinstance(result, ParseResult)
        # 首行判定为表头：数据行按「字段: 值」展开为行级 chunk
        texts = [c.text for c in result.precomputed_chunks]
        assert "名称: 苹果 | 数量: 3" in texts
        assert "名称: 香蕉 | 数量: 5" in texts
        assert result.metadata["sheet_count"] == 1

    @pytest.mark.asyncio
    async def test_excel_parse_encrypted_raises_friendly_error(self, tmp_path):
        from src.knowledge.parsers import DocumentParseError

        path = tmp_path / "fake.xlsx"
        path.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 512)

        with pytest.raises(DocumentParseError) as exc_info:
            await ExcelParser().parse(str(path))
        assert "另存为" in str(exc_info.value)


class TestKnowledgeParseHandler:
    """重容器侧 knowledge_parse handler 注册与产物文件语义"""

    def test_dispatch_unknown_handler_rejected(self):
        from src.services.heavy_tool_service import handlers

        result = handlers.dispatch(tool="knowledge_parse", handler="docx",
                                   params={"file_path": "/app/storage/x.pdf",
                                           "output_file": "/app/storage/x.kbtext"})
        assert result["success"] is False
        assert "不支持远程 handler" in result["error"]

    def test_dispatch_missing_output_file_rejected(self, tmp_path):
        from src.services.heavy_tool_service import handlers

        pdf_path = _make_pdf(tmp_path)
        result = handlers.dispatch(tool="knowledge_parse", handler="pdf",
                                   params={"file_path": pdf_path, "output_file": ""})
        assert result["success"] is False
        assert "output_file" in result["error"]

    def test_dispatch_missing_file_rejected(self):
        from src.services.heavy_tool_service import handlers

        result = handlers.dispatch(tool="knowledge_parse", handler="pdf",
                                   params={"file_path": "/nonexistent/a.pdf",
                                           "output_file": "/app/storage/a.kbtext"})
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_dispatch_pdf_writes_product_file(self, tmp_path):
        import os

        from src.services.heavy_tool_service import handlers

        pdf_path = _make_pdf(tmp_path, pages=2)
        output_file = str(tmp_path / "out.kbtext")
        result = handlers.dispatch(tool="knowledge_parse", handler="pdf",
                                   params={"file_path": pdf_path, "output_file": output_file})

        assert result["success"] is True
        assert result["text_file"] == output_file
        assert result["page_count"] == 2
        assert os.path.exists(output_file)
        # 空白页文本为空，产物文件可读
        with open(output_file, "r", encoding="utf-8") as fh:
            assert fh.read() == ""
        # 收尾：产物被调用方读取后删除，这里模拟清理
        os.remove(output_file)

    def test_output_file_in_path_allowlist_keys(self):
        """产物路径必须纳入 allowlist 校验字段，防止越权写盘"""
        from src.services.heavy_tool_service import handlers

        assert "output_file" in handlers.PATH_PARAM_KEYS
