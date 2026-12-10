"""乐享知识库导入任务框架：批次创建（预检 + 无变化跳过）+ item 执行编排
（骨架对齐 src/services/tencent_docs/import_service.py）

创建批次（API 进程，同步快速返回）：
- 预检不逐项调 API（乐享 content 接口无腾讯文档 400010 类降级路径，
  真实错误执行期处理），只做本地校验：entry_id 存在 + entry_type 支持
- 已导入且 entry updated_at 未变 -> item 直接 skipped（覆盖更新语义下
  无变化节点不重复入库、不删旧版）

执行 item（background runner 调度器进程，DB 类注入复用 tdoc 调度器）：
- page  -> get_entry_content(html) -> markdownify 转 Markdown 写 .md
- file  -> get_entry 详情取 links.download（60 分钟有效，取到即下载）原文件
- KnowledgeService.upload_document 全管线入库（source_type=lexiang_kb）
- 覆盖更新：先建新文档，成功后删旧文档并 UPSERT 映射（中途失败保留旧版）
- 频控错误退避重试（60s 起 x2，上限 1h，最多 5 次）；单篇失败不阻塞整批
"""

import asyncio
import os
import uuid
from typing import Any, Dict, List, Optional

from loguru import logger

from src.core.storage import get_tenant_storage_path
from src.db.lxkb_import import (
    LxkbImportBatchDB,
    LxkbImportItemDB,
    LxkbImportedDocDB,
)
from src.knowledge.service import knowledge_service

from .client import (
    LexiangClient,
    LexiangError,
    LexiangRateLimitError,
)
from .credentials import CredentialsNotBoundError, get_credentials

LXKB_SOURCE_TYPE = "lexiang_kb"
LXKB_CATEGORY_NAME = "乐享知识库导入"
# Phase 1 支持 page（HTML 转 Markdown）+ file（下载原件走解析管线）；
# folder 仅作树导航不导入，video/audio/smartsheet 预检即拒绝
SUPPORTED_ENTRY_TYPES = {"page", "file"}

RETRY_BASE_SECONDS = 60  # 乐享业务接口按分钟窗口限流，60s 起退避
RETRY_MAX_SECONDS = 3600
MAX_RETRIES = 5


class ImportPreflightError(Exception):
    """创建批次被拒绝，整批不创建。"""


# ------------------------------- 分类登记 -------------------------------

def ensure_lexiang_category(tenant_id: str) -> None:
    """幂等登记租户顶级分类 lexiang_kb（入库前调用；失败仅告警不阻塞导入）。"""
    try:
        categories = knowledge_service.list_categories(tenant_id)
        if any(c.get("source_type") == LXKB_SOURCE_TYPE for c in categories):
            return
        result = knowledge_service.create_category(
            tenant_id=tenant_id, source_type=LXKB_SOURCE_TYPE, display_name=LXKB_CATEGORY_NAME
        )
        if result.get("success"):
            logger.info(f"乐享知识库导入分类已登记 tenant_id={tenant_id}")
        else:
            # 409（并发已建）等情况视为成功
            logger.warning(f"乐享知识库导入分类登记未成功（可接受）: {result.get('error')}")
    except Exception as e:
        logger.opt(exception=True).warning(f"乐享知识库导入分类登记异常（不阻塞导入）: {e}")


# ------------------------------- 无变化判定 -------------------------------

def _is_unchanged(mapped: Optional[Dict[str, Any]], entry_updated_at: Optional[str]) -> bool:
    """已导入且乐享侧节点更新时间未变（两侧都非空且字符串相等）。"""
    return bool(
        mapped
        and entry_updated_at
        and mapped.get("entry_updated_at")
        and str(mapped["entry_updated_at"]) == str(entry_updated_at)
    )


# ------------------------------- 创建批次 -------------------------------

def create_batch(
    tenant_id: str, user_id: str,
    entries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """创建导入批次（本地预检，无逐项 API 调用）。

    entries 每项：entry_id / title / entry_type / updated_at（树浏览接口取得）。

    Returns: {"success": True, "batch_id": ...} 或
             {"success": False, "error": ...}（整批拒绝/无有效项）。
    """
    if not entries:
        return {"success": False, "error": "未选择任何知识节点"}

    prechecked: List[Dict[str, Any]] = []
    preflight_fail_count = 0

    for e in entries:
        entry_id = (e.get("entry_id") or "").strip()
        title = (e.get("title") or e.get("entry_id") or "未命名").strip()
        entry_type = (e.get("entry_type") or "").strip()
        updated_at = e.get("updated_at") or None
        item = {
            "lxkb_entry_id": entry_id,
            "title": title,
            "entry_type": entry_type,
            "updated_at": updated_at,
            "status": "pending",
            "error_message": None,
        }

        if not entry_id:
            item.update(status="failed", error_message="缺少知识节点 ID")
            preflight_fail_count += 1
        elif entry_type not in SUPPORTED_ENTRY_TYPES:
            item.update(
                status="failed",
                error_message=f"暂不支持该节点类型（{entry_type or '未知'}），Phase 1 支持线上文档（page）与附件（file）",
            )
            preflight_fail_count += 1
        else:
            mapped = LxkbImportedDocDB.get(tenant_id, entry_id)
            if _is_unchanged(mapped, updated_at):
                item.update(status="skipped", error_message="节点自上次导入后无变化，已跳过")

        prechecked.append(item)

    queueable = [i for i in prechecked if i["status"] == "pending"]
    skipped_count = sum(1 for i in prechecked if i["status"] == "skipped")
    if not queueable and not skipped_count:
        errors = "；".join(
            f"《{i['title']}》{i['error_message']}" for i in prechecked if i["status"] == "failed"
        )
        return {"success": False, "error": f"没有可导入的知识节点：{errors}"}

    batch_id = f"lxkbb_{uuid.uuid4().hex[:12]}"
    error_summary_parts = []
    if preflight_fail_count:
        error_summary_parts.append(f"预检失败 {preflight_fail_count} 篇")
    if skipped_count:
        error_summary_parts.append(f"无变化跳过 {skipped_count} 篇")
    LxkbImportBatchDB.create(
        batch_id, tenant_id, user_id, prechecked,
        error_message="；".join(error_summary_parts),
    )
    return {
        "success": True,
        "batch_id": batch_id,
        "total": len(prechecked),
        "queued": len(queueable),
        "skipped": skipped_count,
        "failed_preflight": preflight_fail_count,
    }


# ------------------------------- 执行 item -------------------------------

def _retry_backoff(retry_count: int) -> int:
    return min(RETRY_BASE_SECONDS * (2 ** retry_count), RETRY_MAX_SECONDS)


def _html_to_markdown(html: str) -> str:
    """乐享 page 正文 HTML 转 Markdown（markdownify，ATX 标题）。"""
    from markdownify import markdownify as markdownify_html

    return markdownify_html(html, heading_style="ATX").strip()


def _suffix_of(filename: str) -> str:
    """取文件扩展名（含点，小写）；无扩展名返回空串。"""
    _, ext = os.path.splitext(filename or "")
    return ext.lower()


async def execute_item(item: Dict[str, Any], credentials: Any = None) -> None:
    """执行单个导入 item。异常全部在内部消化（落 item 状态），不向上抛。

    credentials 缺省时按 item 的 tenant_id 读取（租户级凭据）；
    调度器默认路径只传 item，测试可直接注入凭据。
    """
    item_id = item["id"]
    entry_id = item["lxkb_entry_id"]
    tenant_id = item["tenant_id"]
    user_id = item.get("user_id") or ""
    title = item.get("title") or entry_id
    entry_type = item.get("entry_type") or ""
    # 调度器行（claim_due RETURNING）同时含两键：entry_updated_at=乐享侧节点更新时间，
    # updated_at=本表行时间戳——必须优先取 entry_updated_at，否则无变化跳过恒失效
    entry_updated_at = item.get("entry_updated_at") or item.get("updated_at")

    if credentials is None:
        try:
            credentials = get_credentials(tenant_id)
        except CredentialsNotBoundError as e:
            LxkbImportItemDB.mark_failed(item_id, f"凭据不可用：{e}")
            return

    try:
        async with LexiangClient(credentials, tenant_id) as client:
            dest_dir = get_tenant_storage_path(tenant_id, "knowledge", f"lxkb_{uuid.uuid4().hex[:12]}")

            if entry_type == "page":
                content = await client.get_entry_content(entry_id)
                # markdownify 是 CPU 密集转换（大文档毫秒~百毫秒级），to_thread 包裹（假异步规范）
                markdown = await asyncio.to_thread(
                    _html_to_markdown, content.get("html_content") or ""
                )
                if not markdown.strip():
                    raise LexiangError(-1, "文档内容为空（HTML 转 Markdown 后无文本）")
                file_path = f"{dest_dir}.md"
                await asyncio.to_thread(_write_text, file_path, markdown)
                upload_name = f"{title}.md"
            else:
                downloaded = await client.download_file(entry_id, dest_dir)
                file_path = downloaded["file_path"]
                ext = _suffix_of(downloaded.get("filename") or "")
                upload_name = f"{title}{ext}" if ext else title

        ensure_lexiang_category(tenant_id)

        result = await knowledge_service.upload_document(
            file_path=file_path,
            file_filename=upload_name,
            user_id=user_id or None,
            tenant_id=tenant_id,
            source_type=LXKB_SOURCE_TYPE,
        )
        if not result.get("success") or not result.get("document_id"):
            raise LexiangError(-1, f"知识库入库失败：{result.get('error') or '未知错误'}")
        document_id = int(result["document_id"])

        # 覆盖更新：先建新（上面已成功）再删旧；删旧失败则回滚新文档（避免新旧两份
        # 并存成孤儿），item 标记失败可重试
        mapped = LxkbImportedDocDB.get(tenant_id, entry_id)
        if mapped and mapped.get("document_id"):
            old_deleted = False
            try:
                del_result = await knowledge_service.delete_document(
                    int(mapped["document_id"]), tenant_id
                )
                old_deleted = bool(del_result.get("success"))
                if not old_deleted:
                    logger.warning(
                        f"乐享覆盖更新：旧文档删除未成功 doc_id={mapped['document_id']}: "
                        f"{del_result.get('error')}"
                    )
            except Exception as e:
                logger.opt(exception=True).warning(
                    f"乐享覆盖更新：旧文档删除异常 doc_id={mapped['document_id']}: {e}"
                )
            if not old_deleted:
                try:
                    await knowledge_service.delete_document(document_id, tenant_id)
                except Exception:
                    logger.opt(exception=True).error(
                        f"乐享覆盖回滚失败：新文档删除异常 doc_id={document_id}"
                        "（与旧文档并存，需人工清理）"
                    )
                raise LexiangError(-1, "覆盖更新失败：旧文档删除未成功，已回滚新导入并保留旧版")
        LxkbImportedDocDB.upsert(tenant_id, entry_id, document_id, title, entry_updated_at)

        LxkbImportItemDB.mark_succeeded(item_id, document_id)
        logger.info(f"乐享知识库导入成功 item_id={item_id} title={title} document_id={document_id}")

    except LexiangRateLimitError as e:
        retry_count = int(item.get("retry_count") or 0)
        if retry_count + 1 <= MAX_RETRIES:
            delay = _retry_backoff(retry_count)
            LxkbImportItemDB.mark_failed(item_id, f"频控限制，将自动重试：{e.message}", retry_delay_seconds=delay)
            logger.warning(f"乐享导入频控退避 item_id={item_id} retry={retry_count + 1} delay={delay}s")
        else:
            LxkbImportItemDB.mark_failed(item_id, f"频控限制，重试 {MAX_RETRIES} 次后放弃：{e.message}")
            logger.warning(f"乐享导入频控放弃 item_id={item_id}")
    except LexiangError as e:
        LxkbImportItemDB.mark_failed(item_id, f"导入失败：{e.message}")
        logger.warning(f"乐享导入失败 item_id={item_id} title={title}: {e}")
    except Exception as e:
        logger.opt(exception=True).error(f"乐享导入失败 item_id={item_id} title={title}: {e}")
        LxkbImportItemDB.mark_failed(item_id, f"导入失败：{e}")
    finally:
        LxkbImportBatchDB.refresh_progress(item["batch_id"])


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
