"""
PDF 文档解析器

执行路径（2026-12-07 WORKER TIMEOUT 事故修复）：
- pypdf 逐页 extract_text 是 CPU 密集同步计算，async 入口必须经
  asyncio.to_thread 在工作线程执行，严禁阻塞事件循环（大文件会把
  gunicorn worker 心跳堵死触发 WORKER TIMEOUT，请求被强杀）；
- HEAVY_TOOLS_MODE=remote 且文件 ≥ HEAVY_REMOTE_MIN_BYTES 时经重工具服务
  远程解析（knowledge_parse/pdf，handler 见 src/services/heavy_tool_service/
  handlers.py），失败/繁忙/不可用时本地工作线程兜底，保证上传可用性。
"""

import asyncio
import os
from typing import List, Optional
from loguru import logger
from . import BaseParser, ParseResult

# 远程派发的文件大小阈值：100 页级文本 PDF 通常在 10MB 量级以上（页数只有
# 解析后才知道，以文件大小作代理判定）；小文件本地 to_thread 解析毫秒~秒级
HEAVY_REMOTE_MIN_BYTES = 10 * 1024 * 1024


class PDFParser(BaseParser):
    """PDF 文档解析器"""

    def supported_extensions(self) -> List[str]:
        return [".pdf"]

    async def parse(self, file_path: str) -> ParseResult:
        logger.info(f"后端日志：开始解析 PDF 文档: {file_path}")
        abs_path = os.path.abspath(file_path)
        if self._should_dispatch_remote(abs_path):
            try:
                result = await self._parse_remote(abs_path)
                if result is not None:
                    return result
            except Exception as e:
                # 远程派发自身异常不终止上传：记日志后本地兜底
                logger.opt(exception=True).warning(
                    f"后端日志：PDF 远程解析派发异常，本地兜底: {abs_path}, error: {e}")
            logger.info(f"后端日志：PDF 解析转本地工作线程执行: {abs_path}")
        return await asyncio.to_thread(self._parse_sync, abs_path)

    @staticmethod
    def _should_dispatch_remote(abs_path: str) -> bool:
        """remote 模式且文件达到阈值时走重工具服务（local 模式零行为变化）"""
        try:
            from src.services.heavy_tool_service.config import is_remote_mode
        except Exception:  # noqa: BLE001 - 配置异常按本地执行
            return False
        if not is_remote_mode():
            return False
        try:
            return os.path.getsize(abs_path) >= HEAVY_REMOTE_MIN_BYTES
        except OSError:
            return False

    async def _parse_remote(self, abs_path: str) -> Optional[ParseResult]:
        """经重工具服务解析；不可用/繁忙/业务失败返回 None（调用方本地兜底）"""
        from src.services.heavy_tool_service import client
        from src.services.heavy_tool_service.client import (
            HeavyToolBusy,
            HeavyToolUnavailable,
        )

        # 产物文件：与源文件同目录（共享 storage 卷两侧可读），远程一律写新
        # 产物文件（设计 §4.1 不变量）；文本不走 HTTP 内容，调用方读后即删
        output_file = f"{abs_path}.kbtext"
        try:
            result = await client.execute(
                tool="knowledge_parse",
                handler="pdf",
                params={"file_path": abs_path, "output_file": output_file},
                timeout_seconds=600,
            )
        except (HeavyToolBusy, HeavyToolUnavailable) as e:
            logger.warning(f"后端日志：重工具服务不可用，PDF 解析本地兜底: {abs_path}, 原因: {e.message}")
            return None
        if not result.get("success"):
            logger.warning(
                f"后端日志：重工具服务 PDF 解析失败，本地兜底: {abs_path}, 原因: {result.get('error')}")
            return None

        text = await asyncio.to_thread(self._read_and_cleanup, output_file)
        if text is None:
            return None
        metadata = {
            "page_count": result.get("page_count"),
            "char_count": result.get("char_count"),
            "parse_via": "heavy_service",
        }
        logger.info(
            f"后端日志：PDF 文档解析完成: {abs_path}, 页数={metadata['page_count']}（重工具服务）")
        return ParseResult(text=text, metadata=metadata)

    @staticmethod
    def _read_and_cleanup(output_file: str) -> Optional[str]:
        """读取远程解析产物文本并删除产物文件（共享卷上的临时文件不留残留）"""
        try:
            with open(output_file, "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError as e:
            logger.opt(exception=True).error(
                f"后端日志：PDF 解析产物读取失败: {output_file}, error: {e}")
            return None
        finally:
            try:
                os.remove(output_file)
            except OSError:
                pass
        return text

    def _parse_sync(self, file_path: str) -> ParseResult:
        """同步解析（工作线程执行；抛出的异常经 to_thread 原样传播）"""
        try:
            from pypdf import PdfReader

            reader = PdfReader(file_path)
            total_pages = len(reader.pages)

            paragraphs = []
            for i, page in enumerate(reader.pages, 1):
                text = page.extract_text()
                if text:
                    paragraphs.append(f"## 第 {i} 页")
                    paragraphs.append(text.strip())
                    paragraphs.append("")

            text = "\n".join(paragraphs)
            metadata = {
                "page_count": total_pages,
                "char_count": len(text),
            }

            logger.info(f"后端日志：PDF 文档解析完成: {file_path}, 页数={total_pages}")
            return ParseResult(text=text, metadata=metadata)

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：PDF 文档解析失败: {file_path}, error: {e}")
            raise
