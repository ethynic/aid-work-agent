"""
PDF 文档解析器

执行路径（2026-12-07 WORKER TIMEOUT 事故修复）：
- pypdf 逐页 extract_text 是 CPU 密集同步计算，async 入口必须经
  asyncio.to_thread 在工作线程执行，严禁阻塞事件循环（大文件会把
  gunicorn worker 心跳堵死触发 WORKER TIMEOUT，请求被强杀）；
- HEAVY_TOOLS_MODE=remote 且文件 ≥ HEAVY_REMOTE_MIN_BYTES 时经重工具服务
  远程解析（knowledge_parse/pdf，handler 见 src/services/heavy_tool_service/
  handlers.py）；大文件远程失败时**不本地兜底**，直接拒绝并提示（2026-12-07
  agent2 事故：43MB 投标 PDF 远程失败后本地兜底，pypdf 解析撑爆轻容器
  1GiB cgroup，连续 OOM 杀掉两个 gunicorn worker）。
"""

import asyncio
import gc
import os
import threading
from typing import List, Optional
from loguru import logger
from . import BaseParser, DocumentParseError, ParseResult

# 远程派发的文件大小阈值：100 页级文本 PDF 通常在 10MB 量级以上（页数只有
# 解析后才知道，以文件大小作代理判定）；小文件本地 to_thread 解析毫秒~秒级
HEAVY_REMOTE_MIN_BYTES = 10 * 1024 * 1024

# 逐页解析内存水位阈值（MB）：pypdf 解析对象含循环引用（DictionaryObject 与
# IndirectObject 互指），分代 GC 攒够阈值才批量回收，病态文件逐页高水位可达
# GB 级（2026-12-07 实测 maxrss 5GB、gc.collect() 后回落 461MB）。逐页检测
# RSS 超限即主动回收：正常文件（实测 9MB PDF 峰值 53MB）永不触发、零开销
_PARSE_GC_RSS_THRESHOLD_MB = 512

# ---------------------------------------------------------------------------
# pypdf ToUnicode CMap 跨字体缓存补丁（2026-12-07 投标 PDF OOM 事故）
#
# 事故：转换工具生成的 PDF 每页资源表挂 66 个重复 SimSun 子集字体（同名、
# ToUnicode 字节相同），pypdf _extract_text 全量解析资源表所有字体
# （_page.py:1914，不看内容流是否引用）且无跨页缓存，每个 CMap 展开约 2.9 万
# 码点条目 -> 单页 ~500MB 分配 + 0.2~12s，296 页直接撞爆容器 cgroup。
#
# 补丁：monkeypatch pypdf.generic._font.get_encoding（from_font_resource 的
# 唯一 CMap 入口，占解析耗时 93%），按 get_encoding 的全部输入
# （BaseFont/Subtype/Encoding/ToUnicode/嵌入 Type1 字体文件）内容缓存
# (encoding, character_map)。宽度收集、FontDescriptor 等不缓存、逐页现算，
# 保证零正确性风险。输出 dict 为只读共享：pypdf 6.x/7.x 中构建期写入仅发生
# 在 get_encoding 内部，下游（TextExtraction/_collect_*_widths）只读——
# 升级 pypdf 时需复核此不变量。
# ---------------------------------------------------------------------------

_cmap_cache_lock = threading.Lock()
_cmap_cache: "dict | None" = None
_CMAP_CACHE_MAX = 128
_original_get_encoding = None


def _font_cmap_cache_key(font_dict) -> tuple:
    """get_encoding 输出全部输入的规范化键；序列化异常抛给调用方降级直解"""
    tu = font_dict.get("/ToUnicode")
    tu_bytes = tu.get_object().get_data() if tu is not None else b""
    # 无 ToUnicode 时 pypdf 会解析嵌入 Type1 字体文件（_parse_to_unicode），
    # 文件数据必须入键；有 ToUnicode 时嵌入文件不影响 get_encoding 输出
    ff_component = b""
    if tu is None:
        fd = font_dict.get("/FontDescriptor")
        if fd is not None:
            fdo = fd.get_object()
            for key in ("/FontFile", "/FontFile3"):
                ff = fdo.get(key)
                if ff is not None:
                    obj = ff.get_object()
                    if hasattr(obj, "get_data"):
                        ff_component = (key.encode(), obj.get_data())
                    break
    enc = font_dict.get("/Encoding")
    if enc is None:
        enc_key = None
    else:
        eo = enc.get_object()
        if isinstance(eo, str):
            enc_key = str(eo)
        else:
            diffs = eo.get("/Differences")
            enc_key = (
                str(eo.get("/BaseEncoding")) if eo.get("/BaseEncoding") is not None else None,
                tuple(str(x) if isinstance(x, str) else int(x) for x in diffs) if diffs is not None else None,
            )
    return (
        str(font_dict.get("/BaseFont", "")),
        str(font_dict.get("/Subtype", "")),
        enc_key,
        tu_bytes,
        ff_component,
    )


def _install_pypdf_cmap_cache() -> None:
    """幂等安装 CMap 缓存补丁；pypdf 缺少预期内部结构时静默跳过（行为不变）"""
    global _cmap_cache, _original_get_encoding
    if _cmap_cache is not None:
        return
    with _cmap_cache_lock:
        if _cmap_cache is not None:
            return
        try:
            from pypdf.generic import _font as pypdf_font_module

            original = pypdf_font_module.get_encoding
        except Exception:  # noqa: BLE001 - pypdf 结构变化则不启用补丁
            _cmap_cache = {}
            return

        def cached_get_encoding(ft):
            try:
                key = _font_cmap_cache_key(ft)
            except Exception:  # noqa: BLE001 - 键构建失败降级为直接解析
                return original(ft)
            with _cmap_cache_lock:
                hit = _cmap_cache.get(key)
            if hit is not None:
                return hit
            result = original(ft)
            with _cmap_cache_lock:
                if len(_cmap_cache) >= _CMAP_CACHE_MAX:
                    _cmap_cache.pop(next(iter(_cmap_cache)))
                _cmap_cache[key] = result
            return result

        pypdf_font_module.get_encoding = cached_get_encoding
        _original_get_encoding = original
        _cmap_cache = {}
        logger.info("后端日志：pypdf ToUnicode CMap 跨字体缓存补丁已安装")


def _reset_pypdf_cmap_cache_for_test() -> None:
    """测试专用：还原补丁并清空缓存"""
    global _cmap_cache, _original_get_encoding
    with _cmap_cache_lock:
        if _original_get_encoding is not None:
            try:
                from pypdf.generic import _font as pypdf_font_module

                pypdf_font_module.get_encoding = _original_get_encoding
            except Exception:  # noqa: BLE001
                pass
        _cmap_cache = None
        _original_get_encoding = None


class PDFParser(BaseParser):
    """PDF 文档解析器"""

    def supported_extensions(self) -> List[str]:
        return [".pdf"]

    async def parse(self, file_path: str) -> ParseResult:
        logger.info(f"后端日志：开始解析 PDF 文档: {file_path}")
        abs_path = os.path.abspath(file_path)
        if self._should_dispatch_remote(abs_path):
            result = None
            try:
                result = await self._parse_remote(abs_path)
            except Exception as e:
                # 远程派发自身异常（网络/超时等）同样不本地兜底，统一走下方拒绝
                logger.opt(exception=True).warning(
                    f"后端日志：PDF 远程解析派发异常: {abs_path}, error: {e}")
            if result is not None:
                return result
            # 大文件拒绝本地兜底：pypdf 解析大文档内存可达 GB 级，轻容器
            # （如 agent2 api 1GiB cgroup）会被撑爆 OOM 连环杀 worker。
            # 文案经 DocumentParseError 透传给用户（service.upload_document 捕获）
            size_mb = os.path.getsize(abs_path) / 1024 / 1024
            raise DocumentParseError(
                f"文件较大（约 {size_mb:.0f}MB），解析服务暂时不可用，请稍后重试；"
                f"多次失败请联系管理员检查重工具服务状态"
            )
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
        """经重工具服务解析；不可用/繁忙/业务失败返回 None（调用方拒绝大文件，不本地兜底）"""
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
        # 病态字体结构防护（每页大量重复子集字体的转换工具产物）：
        # 同名同 ToUnicode 的字体只解析一次 CMap，避免逐页重复展开数万条目
        _install_pypdf_cmap_cache()
        try:
            from pypdf import PdfReader

            reader = PdfReader(file_path)
            total_pages = len(reader.pages)

            paragraphs = []
            for i, page in enumerate(reader.pages, 1):
                text = page.extract_text()
                self._maybe_gc_by_rss()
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

    @staticmethod
    def _maybe_gc_by_rss() -> None:
        """RSS 水位超限时主动全代回收（Linux /proc 自检；不可读时零行为）"""
        try:
            with open("/proc/self/statm", encoding="ascii") as fh:
                rss_pages = int(fh.read().split()[1])
        except (OSError, ValueError, IndexError):
            return
        if rss_pages * 4096 / 1024 / 1024 >= _PARSE_GC_RSS_THRESHOLD_MB:
            gc.collect()
