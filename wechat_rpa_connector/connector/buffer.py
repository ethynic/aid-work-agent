"""上报缓冲：攒批策略（设计 §5.1）+ 整批重试。

- 普通消息攒批 batch_window_sec 内或 batch_max_msgs 条先发
- at_self=true 消息即时单发（时延优先）
- 单批硬上限 batch_hard_limit；上报失败整批保留，指数退避重试（幂等键去重兜底）
"""

import logging
import random
import time
import uuid

log = logging.getLogger("wrc.buffer")


class ReportBackoff:
    """上报失败退避：指数 + 抖动，成功后复位。"""

    def __init__(self, base=2.0, max_sec=60.0):
        self.base = base
        self.max_sec = max_sec
        self.value = 0.0

    def on_failure(self):
        if self.value <= 0:
            self.value = self.base
        else:
            self.value = min(self.value * 2, self.max_sec)
        return self.value * (0.8 + 0.4 * random.random())

    def on_success(self):
        self.value = 0.0


class InboundBuffer:
    def __init__(self, state, client, settings, bind_id, token):
        self.state = state
        self.client = client
        self.settings = settings
        self.bind_id = bind_id
        self.token = token
        self.backoff = ReportBackoff(settings.report_retry_backoff_base,
                                     settings.report_retry_backoff_max)
        self.last_flush_attempt = 0.0
        self.last_success_ts = 0.0
        self.stats = {"flushed_batches": 0, "flushed_msgs": 0, "failed_batches": 0}

    def add(self, msg: dict) -> bool:
        return self.state.insert_inbound(self.bind_id, msg)

    def _send_batch(self, rows) -> bool:
        batch_id = "conn-%s" % uuid.uuid4().hex
        messages = []
        for r in rows:
            messages.append({
                "client_msg_id": r["client_msg_id"],
                "target_id": r["target_id"],
                "chat_type": r["chat_type"],
                "sender_name": r["sender_name"],
                "text": r["text"],
                "msg_ts": r["msg_ts"],
                "at_self": bool(r["at_self"]),
            })
        try:
            resp = self.client.report_inbound(self.bind_id, self.token, batch_id, messages)
        except Exception as e:
            self.stats["failed_batches"] += 1
            wait = self.backoff.on_failure()
            log.warning("inbound 上报失败 bind=%s batch=%s rows=%s 保留重试: %s，退避 %.1fs",
                        self.bind_id, batch_id, len(rows), e, wait)
            self.last_flush_attempt = time.time()
            return False
        self.backoff.on_success()
        self.state.mark_uploaded([r["id"] for r in rows])
        self.last_success_ts = time.time()
        self.stats["flushed_batches"] += 1
        self.stats["flushed_msgs"] += len(rows)
        log.debug("inbound 上报成功 bind=%s batch=%s accepted=%s duplicates=%s",
                  self.bind_id, batch_id,
                  (resp or {}).get("accepted"), (resp or {}).get("duplicates"))
        return True

    def flush_once(self) -> bool:
        """一轮攒批判定。True=本轮有成功上报。"""
        rows = self.state.pending_rows(self.bind_id, limit=self.settings.batch_hard_limit)
        if not rows:
            return False
        # at_self 即时单发（只取第一条，下一轮继续）
        for r in rows:
            if r["at_self"]:
                return self._send_batch([r])
        now = time.time()
        self.last_flush_attempt = self.last_flush_attempt or now
        oldest_age = now - min(r["created_at"] for r in rows)
        if len(rows) >= self.settings.batch_max_msgs or oldest_age >= self.settings.batch_window_sec:
            take = rows[: self.settings.batch_max_msgs]
            return self._send_batch(take)
        return False

    def should_wait_after_failure(self) -> float:
        """失败退避等待秒数（供 flusher 循环 sleep）。"""
        return self.backoff.value
