"""本地 SQLite 状态：入站缓冲（攒批持久化）、出站队列暂存、ACK/敲入去重。

崩溃重启语义（设计 §3.2/§5.1）：
- 入站缓冲已提交未上报 → 重启后继续攒批上报（幂等键 client_msg_id 去重）
- 出站已取未 ACK → 重启后重新向平台 ACK 请求重投（sent_records 保证不重复敲入）
"""

import os
import sqlite3
import threading
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbound_buffer (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bind_id TEXT NOT NULL,
    client_msg_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    chat_type TEXT NOT NULL,
    sender_wxid TEXT NOT NULL DEFAULT '',
    sender_name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    msg_ts INTEGER NOT NULL DEFAULT 0,
    at_self INTEGER NOT NULL DEFAULT 0,
    media TEXT,
    created_at REAL NOT NULL,
    uploaded INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_inbound_client
    ON inbound_buffer(bind_id, client_msg_id);

CREATE TABLE IF NOT EXISTS outbound_queue (
    outbound_id INTEGER PRIMARY KEY,
    target_id TEXT NOT NULL,
    chat_type TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'reply',
    reply_to_client_msg_id TEXT,
    text TEXT NOT NULL,
    expire_at INTEGER,
    media_type TEXT NOT NULL DEFAULT 'text',
    media_b64 TEXT,
    fetched_at REAL
);

CREATE TABLE IF NOT EXISTS sent_records (
    outbound_id INTEGER PRIMARY KEY,
    client_msg_id TEXT,
    sent_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ack_log (
    outbound_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    acked_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class LocalState:
    """线程安全的本地状态库（每绑定共用一个连接，WAL 模式）。"""

    def __init__(self, db_path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._ensure_columns()
            self._conn.commit()

    def _ensure_columns(self):
        """既有库增量列（CREATE TABLE IF NOT EXISTS 不改老表；M1 媒体字段）。"""
        for table, col, ddl in (
            ("inbound_buffer", "media", "ALTER TABLE inbound_buffer ADD COLUMN media TEXT"),
            ("outbound_queue", "media_type",
             "ALTER TABLE outbound_queue ADD COLUMN media_type TEXT NOT NULL DEFAULT 'text'"),
            ("outbound_queue", "media_b64",
             "ALTER TABLE outbound_queue ADD COLUMN media_b64 TEXT"),
        ):
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(%s)" % table)}
            if col not in cols:
                self._conn.execute(ddl)

    def close(self):
        with self._lock:
            self._conn.close()

    # ---- 入站缓冲 ----

    def insert_inbound(self, bind_id, msg: dict) -> bool:
        """写入入站缓冲。幂等键 (bind_id, client_msg_id) 冲突返回 False。

        media（dict）序列化为 JSON 文本存储，仅媒体提取成功时非空。
        """
        import json as _json
        media = msg.get("media")
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO inbound_buffer "
                "(bind_id, client_msg_id, target_id, chat_type, sender_wxid, sender_name,"
                " text, msg_ts, at_self, media, created_at, uploaded)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
                (bind_id, msg["client_msg_id"], msg["target_id"], msg["chat_type"],
                 msg.get("sender_wxid", ""), msg.get("sender_name", ""),
                 msg.get("text", ""), int(msg.get("msg_ts") or 0),
                 1 if msg.get("at_self") else 0,
                 _json.dumps(media, ensure_ascii=False) if media else None, now),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def pending_rows(self, bind_id, limit=None):
        sql = ("SELECT id, client_msg_id, target_id, chat_type, sender_wxid, sender_name,"
               " text, msg_ts, at_self, media, created_at FROM inbound_buffer "
               "WHERE bind_id=? AND uploaded=0 ORDER BY id")
        params = [bind_id]
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def pending_count(self, bind_id) -> int:
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM inbound_buffer WHERE bind_id=? AND uploaded=0",
                (bind_id,)).fetchone()[0]

    def mark_uploaded(self, row_ids):
        if not row_ids:
            return
        q = ",".join("?" * len(row_ids))
        with self._lock:
            self._conn.execute(
                "UPDATE inbound_buffer SET uploaded=1 WHERE id IN (%s)" % q, row_ids)
            self._conn.commit()

    def cleanup_uploaded(self, max_age_sec=86400) -> int:
        """清理已上报缓冲（保留 24h 供排查），返回删除行数。"""
        cutoff = time.time() - max_age_sec
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM inbound_buffer WHERE uploaded=1 AND created_at < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount

    # ---- 出站 ----

    def put_outbound(self, items) -> int:
        """缓存平台下发的出站消息（fetched 阶段），返回新增条数。

        M1 媒体出站：media_type（text|image）+ media_b64（下发用 base64，≤10MB）。
        """
        now = time.time()
        n = 0
        with self._lock:
            for it in items:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO outbound_queue "
                    "(outbound_id, target_id, chat_type, kind, reply_to_client_msg_id,"
                    " text, expire_at, media_type, media_b64, fetched_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (it["outbound_id"], it["target_id"], it.get("chat_type", "group"),
                     it.get("kind", "reply"), it.get("reply_to_client_msg_id"),
                     it.get("text", ""), it.get("expire_at"),
                     it.get("media_type") or "text", it.get("media_b64"), now),
                )
                n += cur.rowcount
            self._conn.commit()
        return n

    def pending_outbound(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT outbound_id, target_id, chat_type, kind, reply_to_client_msg_id,"
                " text, expire_at, media_type, media_b64 FROM outbound_queue"
                " ORDER BY outbound_id").fetchall()
        return rows

    def record_sent(self, outbound_id, client_msg_id=None):
        """敲入完成记录（未 ACK 重投时防重复敲入）。"""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO sent_records (outbound_id, client_msg_id, sent_at)"
                " VALUES (?,?,?)", (outbound_id, client_msg_id, time.time()))
            self._conn.commit()

    def sent_recorded(self, outbound_id) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM sent_records WHERE outbound_id=?", (outbound_id,)).fetchone()
        return row is not None

    def pop_outbound(self, outbound_id):
        with self._lock:
            self._conn.execute("DELETE FROM outbound_queue WHERE outbound_id=?", (outbound_id,))
            self._conn.commit()

    def record_ack(self, outbound_id, status, verified):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO ack_log (outbound_id, status, verified, acked_at)"
                " VALUES (?,?,?,?)",
                (outbound_id, status, 1 if verified else 0, time.time()))
            self._conn.commit()

    def ack_recorded(self, outbound_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT status, verified FROM ack_log WHERE outbound_id=?", (outbound_id,)).fetchone()
        return tuple(row) if row is not None else None

    # ---- 元数据（出站游标等）----

    def get_meta(self, key):
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key, value):
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
            self._conn.commit()
