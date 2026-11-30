"""Markdown-to-Word adaptation for tenant files, image assets and Word Service."""

import asyncio
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlsplit

from docx import Document
from loguru import logger


# ============== 公共 API ==============

# 默认样式参考文档路径
_DEFAULT_REFERENCE_DOC = Path(__file__).parent / "assets" / "reference" / "default.docx"
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def resolve_word_input(reference: str, tenant_id: Optional[str]) -> Path:
    """Resolve a Word conversion input within the scoped storage or local file sandbox."""
    from src.core.storage import configured_storage_root, normalize_tenant_id, resolve_scoped_uploaded_file
    from src.core.tenant_path_guard import find_foreign_tenant_owner
    from src.services.files.session_file_checkout import resolve_tenant_file_record
    from src.tools.image._path_guard import guard_local_image_path

    path = Path(reference)
    configured_root = configured_storage_root()
    project_storage = (_PROJECT_ROOT / "storage").resolve()
    if path.name == reference and reference.startswith("file_"):
        record = resolve_tenant_file_record(reference, tenant_id)
        if not record and project_storage != configured_root:
            record = resolve_tenant_file_record(reference, tenant_id, storage_root=project_storage)
        if not record:
            raise PermissionError("无法访问指定文件")
        return Path(record["path"])

    if not path.is_absolute():
        path = _PROJECT_ROOT / path
    resolved = path.resolve()
    storage_roots = {configured_root, project_storage}
    for root in storage_roots:
        if any(candidate.is_relative_to(root / kind) for candidate in (path, resolved)
               for kind in ("tenants", "uploads")):
            record = resolve_scoped_uploaded_file(
                path.name, tenant_id, storage_root=root, metadata={"path": str(path)}
            )
            if not record or Path(record["path"]) != resolved:
                raise PermissionError("无法访问指定文件")
            return resolved

    owner = normalize_tenant_id(tenant_id or "_anonymous")
    if find_foreign_tenant_owner(path, owner) or find_foreign_tenant_owner(resolved, owner):
        raise PermissionError("无法访问指定文件")
    try:
        source = guard_local_image_path(path, owner)
    except ValueError as error:
        raise PermissionError("无法访问指定文件") from error
    if not source.is_file():
        raise FileNotFoundError("找不到指定文件")
    return source


def _reference_doc(template: Optional[str], tenant_id: Optional[str]) -> Optional[Path]:
    if template and (template.lower().endswith(".docx") or template.startswith("file_")):
        try:
            source = resolve_word_input(template, tenant_id)
        except FileNotFoundError:
            if template.lower() != "default.docx":
                raise
        else:
            if source.suffix.lower() != ".docx":
                raise ValueError("格式参考模板仅支持 DOCX 文件")
            return source
    return _DEFAULT_REFERENCE_DOC if _DEFAULT_REFERENCE_DOC.exists() else None


def _image_inputs(md_text: str, tenant_id: Optional[str]) -> tuple[Dict[str, Path], list[str]]:
    from src.services.word.markdown import markdown_image_sources

    if "![" not in md_text and "<img" not in md_text.lower():
        return {}, []
    images = {}
    remote_sources = []
    for source in markdown_image_sources(md_text):
        if source.startswith(("http://", "https://")):
            remote_sources.append(source)
            continue
        path = unquote(source)
        try:
            if path.startswith("file_id:file_"):
                path = path.removeprefix("file_id:")
            elif not Path(path).is_absolute() and urlsplit(path).scheme:
                continue
            images[source] = resolve_word_input(path, tenant_id)
        except (OSError, ValueError, RuntimeError):
            continue
    return images, remote_sources


async def _resolve_remote_image(source: str, tenant_id: str, user_id: Optional[str]) -> Optional[Path]:
    from src.core.image_asset import get_image_registry

    try:
        registry = get_image_registry()
        ref = await registry.fetch_to_local(source, tenant_id=tenant_id, user_id=user_id, public_only=True)
        path = await registry.resolve_local_path(ref)
        return await asyncio.to_thread(resolve_word_input, str(path), tenant_id)
    except Exception as error:
        logger.warning("[md_to_word] 无法取得远程图片 ({})", type(error).__name__)
        return None


def _convert_sync(md_text: str, template: Optional[str] = None,
                  title: str = "", author: str = "", tenant_id: Optional[str] = None,
                  image_paths: Optional[Dict[str, Path]] = None) -> Document:
    from src.services.word import render_markdown

    if image_paths is None:
        image_paths, _ = _image_inputs(md_text, tenant_id)
    return render_markdown(
        md_text, reference_doc=_reference_doc(template, tenant_id), title=title, author=author,
        image_paths=image_paths,
    )


async def convert_async(md_text: str, template: Optional[str] = None,
                        title: str = "", author: str = "",
                        tenant_id: Optional[str] = None,
                        user_id: Optional[str] = None) -> Document:
    """Resolve rendered image references under the caller's identity and render the original text."""
    image_paths, remote_sources = await asyncio.to_thread(_image_inputs, md_text, tenant_id)
    if tenant_id and remote_sources:
        remote_paths = await asyncio.gather(*(
            _resolve_remote_image(source, tenant_id, user_id) for source in remote_sources
        ))
        image_paths.update((source, path) for source, path in zip(remote_sources, remote_paths) if path)
    return await asyncio.to_thread(
        _convert_sync, md_text, template=template, title=title, author=author, tenant_id=tenant_id,
        image_paths=image_paths,
    )


def convert(md_text: str, template: Optional[str] = None,
            title: str = "", author: str = "",
            tenant_id: Optional[str] = None,
            user_id: Optional[str] = None) -> Document:
    """将 Markdown 文本转换为 python-docx Document（同步包装）。

    tenant_id 提供时走异步路径，解析图片引用后进行原生渲染，否则直接渲染本地输入。
    向后兼容：不传 tenant_id 时行为与改造前完全一致。

    在运行中的 event loop 内调用时，会用线程池跑独立 loop，避免 nested event loop；
    无运行中的 loop 时直接 asyncio.run。

    Args:
        md_text: Markdown 文本内容
        template: 可选 .docx 模板文件路径
        title: 文档标题
        author: 文档作者
        tenant_id: 租户 ID，提供时可下载公开远程图
        user_id: 用户 ID
    """
    if tenant_id:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                convert_async(md_text, template, title, author, tenant_id, user_id)
            )
        else:
            # 在运行中的 event loop 内，无法 asyncio.run —— 用线程池跑独立 loop
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(
                    asyncio.run,
                    convert_async(md_text, template, title, author, tenant_id, user_id),
                ).result()
    return _convert_sync(md_text, template=template, title=title, author=author)


def convert_file(md_path: str, template: Optional[str] = None,
                 title: str = "", author: str = "") -> Document:
    """从 Markdown 文件创建 Word Document（向后兼容，不传 tenant_id）"""
    md_text = Path(md_path).read_text(encoding="utf-8")
    return convert(md_text, template=template, title=title, author=author)


def save_as(doc: Document, file_name: Optional[str] = None,
            output_dir: Optional[str] = None) -> Dict[str, Any]:
    """保存 Document 到文件"""
    from src.tools.word.word_lib import WordFileHandler
    return WordFileHandler.save_temp(doc, file_name=file_name, output_dir=output_dir)
