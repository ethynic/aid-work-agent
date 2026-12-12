"""文件上传、腾讯文档和乐享导入共用的任务归属及批次事务。"""

import asyncio
from contextlib import asynccontextmanager

from loguru import logger

from src.db.database import get_db_connection

HEARTBEAT_SECONDS = 20


@asynccontextmanager
async def keep_import_lease(repo, item):
    """续租只维持本轮的执行权。失联期间允许接管，提交事务再次核对归属。"""
    async def heartbeat():
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                if not await asyncio.to_thread(repo.renew, item):
                    return
            except Exception:
                logger.opt(exception=True).warning("知识库导入续租异常，下一轮重试")

    task = asyncio.create_task(heartbeat())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class ImportLease:
    """子类固定表名及运行态，执行标识取自 claim 返回行，不从 HTTP 接收。"""

    running = "running"

    @classmethod
    def lease_seconds(cls):
        return 300

    @classmethod
    def _owned(cls, item):
        return item["id"], item["tenant_id"], cls.running, item["claim_version"]

    _WHERE_OWNED = """id=%s AND tenant_id=%s AND status=%s AND claim_version=%s
                      AND lease_until>clock_timestamp()"""

    @classmethod
    def renew(cls, item):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(f"""UPDATE {cls.table}
                SET lease_until=clock_timestamp()+make_interval(secs=>%s)
                WHERE {cls._WHERE_OWNED}""", (cls.lease_seconds(), *cls._owned(item)))
            renewed = cur.rowcount == 1
            conn.commit()
            return renewed

    @classmethod
    def _finish(cls, item, cur, fields, args):
        cur.execute(f"""UPDATE {cls.table} SET {fields}, lease_until=NULL, updated_at=now()
            WHERE {cls._WHERE_OWNED} RETURNING *""", (*args, *cls._owned(item)))
        return cur.fetchone()


def refresh_batch(cur, source, batch_id):
    """同一批次先锁批次行，再以新语句读取已提交的其他项，避免最后两项互相漏算。"""
    cur.execute(f"SELECT batch_id FROM {source}_import_batches WHERE batch_id=%s FOR UPDATE",
                (batch_id,))
    cur.execute(f"""
        UPDATE {source}_import_batches b SET
            success_count=s.ok, fail_count=s.failed, skip_count=s.skipped,
            status=CASE WHEN s.remaining>0 THEN 'running'
                        WHEN s.failed=0 AND s.ok>0 THEN 'succeeded'
                        WHEN s.ok=0 AND s.failed>0 THEN 'failed'
                        ELSE 'partial' END, updated_at=now()
        FROM (
            SELECT count(*) FILTER (WHERE status='succeeded') AS ok,
                   count(*) FILTER (WHERE status='failed') AS failed,
                   count(*) FILTER (WHERE status='skipped') AS skipped,
                   count(*) FILTER (WHERE status NOT IN ('succeeded','failed','skipped')) AS remaining
            FROM {source}_import_items WHERE batch_id=%s
        ) s WHERE b.batch_id=%s RETURNING b.*
    """, (batch_id, batch_id))
    return cur.fetchone()


class ImportBatches:
    @classmethod
    def claim_queued(cls, limit=10):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(f"""SELECT batch_id FROM {cls.source}_import_batches
                WHERE status='queued' ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED""",
                        (limit,))
            # 全部跳过或预检失败的批次没有可领项，在这里直接收尾。
            rows = [refresh_batch(cur, cls.source, r["batch_id"]) for r in cur.fetchall()]
            conn.commit()
            return rows


class ImportItems(ImportLease):
    @classmethod
    def claim_due(cls, limit=10):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(f"""
                UPDATE {cls.table} SET status='running', updated_at=now(),
                    claim_version=claim_version+1, lease_until=clock_timestamp()+make_interval(secs=>%s)
                WHERE id IN (
                    SELECT i.id FROM {cls.table} i
                    JOIN {cls.source}_import_batches b USING(batch_id,tenant_id)
                    WHERE b.status='running' AND (
                        (i.status='pending' AND (next_retry_at IS NULL OR next_retry_at<=now()))
                        OR (i.status='running' AND (lease_until IS NULL OR lease_until<=clock_timestamp()))
                    )
                    ORDER BY i.id LIMIT %s FOR UPDATE OF i SKIP LOCKED
                ) RETURNING *
            """, (cls.lease_seconds(), limit))
            rows = [dict(row) for row in cur.fetchall()]
            conn.commit()
            return rows

    @classmethod
    def mark_failed(cls, item, error_message, retry_delay_seconds=None):
        with get_db_connection() as conn:
            cur = conn.cursor()
            if retry_delay_seconds is not None and item["retry_count"] < 5:
                row = cls._finish(item, cur, """status='pending',error_message=%s,
                    retry_count=retry_count+1,next_retry_at=clock_timestamp()+make_interval(secs=>%s)""",
                    (error_message, retry_delay_seconds))
            else:
                row = cls._finish(item, cur, "status='failed',error_message=%s", (error_message,))
            if row:
                refresh_batch(cur, cls.source, row["batch_id"])
            conn.commit()

    @classmethod
    def mark_succeeded(cls, item, cur, doc_id):
        row = cls._finish(item, cur, "status='succeeded',document_id=%s,error_message=NULL", (doc_id,))
        if not row:
            raise RuntimeError("导入执行权已失效")
        path = cls._replace_mapping(cur, row, doc_id)
        refresh_batch(cur, cls.source, row["batch_id"])
        return path

    @classmethod
    def _replace_mapping(cls, cur, row, doc_id):
        """不同批次可同时导入同一来源。先争用同一映射，再读取本次实际替代的旧文档。"""
        key, revision = cls.external_key, cls.external_revision
        identity = (row["tenant_id"], row[key])
        mapping = f"{cls.source}_imported_docs"
        cur.execute(f"""INSERT INTO {mapping}(tenant_id,{key},document_id,title,{revision})
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (tenant_id,{key}) DO NOTHING""",
            (*identity, doc_id, row["title"] or row[key], row[revision]))
        if cur.rowcount:
            return None
        cur.execute(f"""SELECT document_id FROM {mapping}
            WHERE tenant_id=%s AND {key}=%s FOR UPDATE""", identity)
        old_id = cur.fetchone()["document_id"]
        cur.execute(f"""UPDATE {mapping} SET document_id=%s,title=%s,{revision}=%s,imported_at=now()
            WHERE tenant_id=%s AND {key}=%s""",
            (doc_id, row["title"] or row[key], row[revision], *identity))
        # 只清理确属当前租户的旧文档。任一步失败均回滚本次替换，磁盘文件提交后清理。
        cur.execute("SELECT file_path FROM documents WHERE tenant_id=%s AND id=%s FOR UPDATE",
                    (row["tenant_id"], old_id))
        old = cur.fetchone()
        if not old:
            return None
        cur.execute("DELETE FROM chunks_vec WHERE chunk_id IN (SELECT id FROM chunks WHERE doc_id=%s)",
                    (old_id,))
        cur.execute("DELETE FROM chunks WHERE doc_id=%s", (old_id,))
        cur.execute("DELETE FROM documents WHERE tenant_id=%s AND id=%s", (row["tenant_id"], old_id))
        return old["file_path"]

    @classmethod
    def reset_failed_for_retry(cls, batch_id):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(f"""UPDATE {cls.table} SET status='pending',error_message=NULL,
                next_retry_at=NULL,updated_at=now() WHERE batch_id=%s AND status='failed'""",
                (batch_id,))
            reset = cur.rowcount
            if reset:
                refresh_batch(cur, cls.source, batch_id)
            conn.commit()
            return reset
