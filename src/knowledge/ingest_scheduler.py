"""知识库异步上传调度器（background runner 单副本运行）

- 上传 API 只做「保存文件 + 入队 + 秒回」（src/knowledge/api.py），解析/嵌入/
  落库全部由本调度器在 background 容器执行——万行级 Excel 处理 30+ 分钟，
  同步 HTTP 必超 nginx 超时引发用户重试重复入库（诺度 2026-12-11 事故，
  docs/system/knowledge-base/excel-large-upload-memory-audit.md P1）。
- 单副本 Redis 锁（对齐 tdoc/wechat_mp 调度器模式）：抢不到仍启动驱动任务，
  循环内每 30s 重试接管；Redis 不可用拒绝启动，runner 整体不因此挂掉。
- 并发闸门：settings.knowledge_ingest.concurrency（默认 1），同时只处理 N 个
  任务——10 个大 Excel 连传也是排队逐个处理，内存峰值恒为单文档量级。
- DB 队列唯一事实源：processing 超时（进程崩溃残留）由 reset_stale 置回
  pending 重跑；终态任务按保留期清理（失败任务残留文件一并 unlink）。
"""

from __future__ import annotations

import asyncio
import uuid
from functools import partial
from typing import Any, Dict, Optional, Set

from loguru import logger

from src.core.cache_utils import CacheKeys
from src.db.knowledge_ingest import KnowledgeIngestTaskDB
from src.db.knowledge_import import keep_import_lease

DRIVER_LOCK_TTL_SECONDS = 300
LOCK_RETRY_SECONDS = 30
SCAN_INTERVAL_SECONDS = 10
CLEANUP_INTERVAL_SECONDS = 3600  # 终态任务清理周期
STOP_JOIN_TIMEOUT_SECONDS = 30


class KnowledgeIngestScheduler:
    """知识库异步上传任务调度器"""

    def __init__(self, redis: Any = None, task_db: Any = None):
        if redis is None:
            from src.core.redis_client import redis_client

            redis = redis_client
        self._redis = redis
        self._task_db = task_db  # 注入点（测试替身）；None 时用真实 DB 类
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self._owner = uuid.uuid4().hex
        self._lock_key: Optional[str] = None
        self._inflight: Set[asyncio.Task] = set()
        self._last_cleanup_ts: float = 0.0

    async def start(self) -> bool:
        """启动驱动；锁被占也启动（循环内重试接管），Redis 不可用拒绝启动。"""
        if self._task is not None and not self._task.done():
            logger.warning("知识库上传调度器已在运行，跳过重复启动")
            return True

        if not await asyncio.to_thread(self._redis.is_available):
            logger.error("后端日志：知识库上传调度器拒绝启动：Redis 不可用（不能无锁单副本驱动）")
            return False

        self._lock_key = self._redis.make_key(CacheKeys.KB_INGEST_SCHEDULER_LOCK)
        acquired = await asyncio.to_thread(
            self._redis.acquire_lock, self._lock_key, self._owner, DRIVER_LOCK_TTL_SECONDS
        )
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="kb-ingest-scheduler")
        if acquired:
            from src.config.settings import settings

            logger.info(
                "知识库上传调度器已启动 owner={} scan={}s 并发={}",
                self._owner, SCAN_INTERVAL_SECONDS, settings.knowledge_ingest.concurrency,
            )
        else:
            logger.info(
                "知识库上传调度器锁被占（可能为强杀残留幽灵锁），驱动任务已启动，"
                "循环内每 {}s 重试接管 owner={}", LOCK_RETRY_SECONDS, self._owner,
            )
        return True

    async def stop(self) -> None:
        self._stop_event.set()
        task, self._task = self._task, None
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=STOP_JOIN_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        # 等待在处理的任务协程收尾（DB 状态兜底，超时不强杀——强杀会留下
        # processing 残留，reset_stale 会回收重跑）
        if self._inflight:
            await asyncio.gather(*list(self._inflight), return_exceptions=True)
        if self._lock_key:
            try:
                self._redis.release_lock(self._lock_key, self._owner)
            except Exception as e:  # noqa: BLE001 释放失败靠 TTL 过期兜底
                logger.warning(f"知识库上传调度器锁释放失败（等待 TTL 过期）: {e}")
            self._lock_key = None
        logger.info("知识库上传调度器已停止")

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if not await self._ensure_driver_lock():
                    try:
                        await asyncio.wait_for(
                            self._stop_event.wait(), timeout=LOCK_RETRY_SECONDS
                        )
                    except asyncio.TimeoutError:
                        pass
                    continue

                await self._scan_round()
            except Exception as e:
                logger.opt(exception=True).error(f"知识库上传调度器轮次异常: {e}")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=SCAN_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
        logger.info("知识库上传调度器驱动循环退出")

    async def _ensure_driver_lock(self) -> bool:
        """续期驱动锁；失锁尝试重取，Redis 不可用暂停驱动（不无锁降级）。"""
        if not await asyncio.to_thread(self._redis.is_available):
            logger.warning("知识库上传调度器暂停驱动：Redis 不可用（恢复后自动继续）")
            return False
        renewed = await asyncio.to_thread(
            self._redis.renew_lock, self._lock_key, self._owner, DRIVER_LOCK_TTL_SECONDS
        )
        if renewed:
            return True
        return await asyncio.to_thread(
            self._redis.acquire_lock, self._lock_key, self._owner, ex=DRIVER_LOCK_TTL_SECONDS
        )

    async def _scan_round(self) -> None:
        """一轮：超时回收 → 终态清理 → 按空闲槽位领取任务并发处理"""
        from src.config.settings import settings

        task_db = self._task_db or KnowledgeIngestTaskDB

        await asyncio.to_thread(task_db.reset_stale, settings.knowledge_ingest.stale_processing_minutes)
        await self._maybe_cleanup(task_db)

        active = await asyncio.to_thread(task_db.count_processing)
        slots = settings.knowledge_ingest.concurrency - active
        if slots <= 0:
            return
        claimed = await asyncio.to_thread(task_db.claim_next, slots)
        for item in claimed:
            t = asyncio.create_task(self._process_task(item), name=f"kb-ingest-{item['task_uuid']}")
            self._inflight.add(t)
            t.add_done_callback(self._inflight.discard)
            logger.info(
                "后端日志：知识库上传任务开始处理: task={} file={} tenant={}",
                item["task_uuid"], item["file_filename"], item["tenant_id"],
            )

    async def _maybe_cleanup(self, task_db: Any) -> None:
        import time

        now = time.monotonic()
        if now - self._last_cleanup_ts < CLEANUP_INTERVAL_SECONDS:
            return
        self._last_cleanup_ts = now
        from src.config.settings import settings

        expired_files = await asyncio.to_thread(
            task_db.cleanup_expired, settings.knowledge_ingest.task_retention_days
        )
        for fp in expired_files or []:
            try:
                import os

                os.unlink(fp)
                logger.info(f"后端日志：清理过期失败任务残留文件: {fp}")
            except FileNotFoundError:
                pass
            except Exception as e:  # noqa: BLE001 清理失败不影响驱动
                logger.warning(f"后端日志：清理失败任务残留文件异常: {fp}, {e}")

    async def _process_task(self, item: Dict[str, Any]) -> None:
        """执行单个任务：复用 upload_document 全管线（解析→闸门→嵌入→落库→计费）"""
        from src.knowledge.service import knowledge_service

        task_db = self._task_db or KnowledgeIngestTaskDB
        user_id: Optional[int] = None
        raw_uid = str(item.get("user_id") or "").strip()
        if raw_uid.isdigit():
            user_id = int(raw_uid)
        try:
            async with keep_import_lease(task_db, item):
                result = await knowledge_service.upload_document(
                    file_path=item["file_path"],
                    file_filename=item["file_filename"],
                    user_id=user_id,
                    tenant_id=item["tenant_id"],
                    source_type=item.get("source_type"),
                    sub_category=item.get("sub_category"),
                    on_persist=partial(task_db.mark_succeeded, item),
                )
            if result.get("success"):
                logger.info(
                    "后端日志：知识库上传任务完成: task={} doc_id={} chunks={}",
                    item["task_uuid"], result["document_id"], result.get("total_chunks"),
                )
            else:
                # 任务表 error 列附根因（upload_document 对外只给通用文案，
                # 根因在 debug 里——配额超限/解析失败等需运营侧可诊断）
                error_text = result.get("error", "处理失败")
                debug_text = str(result.get("debug") or "").strip()
                if debug_text and debug_text != error_text:
                    error_text = f"{error_text} | 根因: {debug_text[:600]}"
                await asyncio.to_thread(task_db.mark_failed, item, error_text, result.get("error_code"))
                logger.warning(
                    "后端日志：知识库上传任务失败: task={} file={} error_code={} error={}",
                    item["task_uuid"], item["file_filename"],
                    result.get("error_code"), error_text,
                )
        except Exception as e:  # noqa: BLE001 任务级兜底，绝不拖垮调度循环
            logger.opt(exception=True).error(
                f"后端日志：知识库上传任务处理异常: task={item['task_uuid']}: {e}"
            )
            try:
                await asyncio.to_thread(task_db.mark_failed, item, f"处理异常: {e}", "internal_error")
            except Exception:  # noqa: BLE001
                logger.opt(exception=True).error(
                    f"后端日志：知识库上传任务失败状态写回失败: task={item['task_uuid']}"
                )


async def process_ingest_task_once(item: Dict[str, Any]) -> Dict[str, Any]:
    """测试辅助：同步执行单个任务并返回任务终态（直接复用调度器处理函数）"""
    scheduler = KnowledgeIngestScheduler.__new__(KnowledgeIngestScheduler)
    await scheduler._process_task(item)  # noqa: SLF001
    return item
