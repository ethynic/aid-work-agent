"""乐享导入调度器复用单测：TdocImportScheduler 注入 Lxkb DB 类后走乐享队列（全 mock）"""

import asyncio

import pytest

from src.services.tencent_docs.import_scheduler import (
    DRIVER_LOCK_PREFIX,
    TdocImportScheduler,
)


class FakeRedis:
    """最小 Redis 替身：锁语义恒成功"""

    def __init__(self):
        self.keys = []

    def is_available(self):
        return True

    def make_key(self, prefix):
        return f"test:{prefix}"

    def acquire_lock(self, key, owner, ex=None, ttl=None):
        self.keys.append(key)
        return True

    def renew_lock(self, key, owner, ttl=None):
        return True

    def release_lock(self, key, owner):
        return True


class FakeBatchDB:
    def __init__(self):
        self.claimed = 0

    def claim_queued(self, limit):
        self.claimed += 1
        return []

    def get(self, batch_id):
        return {"user_id": "u1"}


class FakeItemDB:
    def __init__(self, items):
        self.items = items
        self.claimed = 0

    def claim_due(self, limit):
        self.claimed += 1
        items, self.items = self.items[:limit], self.items[limit:]
        return items

    def renew(self, item):
        return True


async def test_injected_db_classes_are_used():
    """注入 Lxkb DB 替身后，扫描轮走注入类而非 tdoc 表"""
    executed = []

    async def fake_execute_item(item):
        executed.append(item)

    batch_db = FakeBatchDB()
    item_db = FakeItemDB([{"id": 1, "batch_id": "lxkbb_x", "tenant_id": "t1"}])
    sched = TdocImportScheduler(
        redis=FakeRedis(),
        execute_item=fake_execute_item,
        batch_db=batch_db,
        item_db=item_db,
        lock_prefix="lxkb_scheduler_lock",
        log_name="乐享知识库导入调度器",
    )
    # 锁 key 使用注入前缀（CacheKeys.LXKB_SCHEDULER_LOCK）
    assert sched._lock_prefix == "lxkb_scheduler_lock"
    assert sched._lock_prefix != DRIVER_LOCK_PREFIX

    await sched._scan_round()
    assert batch_db.claimed == 1
    assert item_db.claimed == 1
    assert executed == [{"id": 1, "batch_id": "lxkbb_x", "tenant_id": "t1", "user_id": "u1"}]


async def test_default_db_classes_untouched(monkeypatch):
    """不注入时保持 tdoc 行为（懒加载 TdocImportBatchDB/ItemDB；类方法打桩不触真库）"""
    import src.db.tdoc_import as tdoc_db_mod
    from src.db.tdoc_import import TdocImportBatchDB, TdocImportItemDB

    monkeypatch.setattr(TdocImportBatchDB, "claim_queued", staticmethod(lambda limit: []))
    monkeypatch.setattr(TdocImportItemDB, "claim_due", staticmethod(lambda limit: []))

    sched = TdocImportScheduler(redis=FakeRedis())
    await sched._scan_round()  # 空队列，仅验证懒加载路径不报错
    assert sched._batch_db is TdocImportBatchDB
    assert sched._item_db is TdocImportItemDB
    assert sched._lock_prefix == DRIVER_LOCK_PREFIX
