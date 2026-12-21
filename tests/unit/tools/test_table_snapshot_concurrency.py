"""表快照缓存并发发布一致性单测（设计 §5.13 P2-5，Phase B）。

覆盖：同步点固定两种交错顺序（最终元信息与数据同方、发布方硬链接自己的数据）、
「已改名数据、未切换元信息」窗口内的命中不混搭、两线程自然并发发布、发布方
元信息与自己硬链接到的数据一致、未被引用数据文件的保留 / 过期删除 / 计入容量、
版本 1 旧快照按未命中并被清理、元信息指向的数据文件不存在时删元信息、元信息
缺 data_file 字段不命中。
"""

import json
import os
import shutil
import threading
import time
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
import pytest

from src.services.data_analysis.table_snapshot_cache import (
    SNAPSHOT_META_VERSION,
    TableSnapshotCache,
)

pytestmark = pytest.mark.tools

OWNER = "t_con"
CONNECTOR = "c_con"
TABLE = "orders"


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """快照目录一律隔离到 tmp_path（与 test_table_snapshot_cache 同做法）。"""
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


def _snapshot_dir():
    from src.core import storage as storage_mod
    return os.path.join(str(storage_mod._TENANTS_ROOT), OWNER, "temp", "table_snapshots")


def _paths():
    return TableSnapshotCache._paths(OWNER, CONNECTOR, TABLE)


def _frame(rows, amount):
    """身份可区分的数据：行数与 amount 取值唯一对应发布方。"""
    return pd.DataFrame({"id": range(1, rows + 1), "amount": [float(amount)] * rows})


def _marker(frame):
    return (len(frame), sorted(set(frame["amount"])))


def _read_meta():
    with open(_paths()["meta"], "r", encoding="utf-8") as f:
        return json.load(f)


def _pair_of(published):
    """发布结果的 (元信息, 数据身份)。"""
    return published["meta"], _marker(pd.read_parquet(published["parquet"]))


def _lookup_pair():
    """lookup 并返回 (元信息, 数据身份)；未命中返回 None。"""
    result = TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600)
    if result is None:
        return None
    return result["meta"], _marker(pd.read_parquet(result["parquet"]))


def _assert_same_side(pair, rows):
    """元信息与数据来自同一方：rows 是元信息声明的行数，数据身份与之匹配。"""
    meta, marker = pair
    assert meta["rows"] == rows
    assert marker == (rows, [1.0] if rows in (10_001, 101) else [2.0])


# ==================== 1. 同步点固定交错顺序 ====================


class TestFixedInterleavings:
    def test_a_data_b_full_then_a_meta_stays_consistent(self):
        """A 数据改名 → B 完整发布 → A 元信息切换：最终元信息与数据同方（旧布局
        这里是 A 的元信息配 B 的数据），A 拿回并硬链接的是自己的数据。"""
        a_frame, b_frame = _frame(10_001, 1), _frame(10_002, 2)
        os.makedirs(_snapshot_dir(), exist_ok=True)
        inner = {"active": False}
        b_result = {}
        real_replace = os.replace

        def replace(src, dst):
            if inner["active"]:
                return real_replace(src, dst)
            if dst.endswith(".parquet"):
                real_replace(src, dst)  # A 的数据文件先落位
                inner["active"] = True
                try:  # B 在 A 的两次改名之间完整发布
                    b_result["value"] = TableSnapshotCache.publish(
                        OWNER, CONNECTOR, TABLE, b_frame, {}, time.time())
                finally:
                    inner["active"] = False
                return None
            return real_replace(src, dst)  # A 的元信息最后切换

        with patch("src.services.data_analysis.table_snapshot_cache.os.replace", replace):
            a_result = TableSnapshotCache.publish(
                OWNER, CONNECTOR, TABLE, a_frame, {}, time.time())

        assert a_result is not None and b_result["value"] is not None
        # 最终元信息（最后切换的是 A）指向 A 自己的数据文件
        _assert_same_side(_lookup_pair(), 10_001)
        # A 发布返回的就是自己这次的数据：硬链接进状态目录后仍是 A 的数据
        assert a_result["meta"]["rows"] == 10_001
        assert a_result["meta"]["data_file"] == os.path.basename(a_result["parquet"])
        state = os.path.join(_snapshot_dir(), "state.parquet")
        os.link(a_result["parquet"], state)
        assert _marker(pd.read_parquet(state)) == _marker(a_frame)
        # B 的元信息与 B 的数据也同方
        assert b_result["value"]["meta"]["rows"] == 10_002
        assert os.path.basename(b_result["value"]["parquet"]) == \
            b_result["value"]["meta"]["data_file"]

    def test_a_publishes_b_publishes_then_a_links_gets_own_data(self):
        """A 完整发布 → B 完整发布 → A 才建硬链接：A 的状态文件仍是 A 的数据
        （旧布局这里拿到的是 B 覆盖后的数据）。"""
        a_frame = _frame(10_001, 1)
        a_result = TableSnapshotCache.publish(
            OWNER, CONNECTOR, TABLE, a_frame, {}, time.time())
        TableSnapshotCache.publish(OWNER, CONNECTOR, TABLE, _frame(10_002, 2), {},
                                   time.time())
        state = os.path.join(_snapshot_dir(), "state.parquet")
        os.link(a_result["parquet"], state)
        assert _marker(pd.read_parquet(state)) == _marker(a_frame)
        assert a_result["meta"]["rows"] == 10_001

    def test_lookup_between_data_and_meta_switch_never_mixed(self):
        """B 改完数据、还没切换元信息的瞬间 lookup：要么旧元信息+旧数据，要么
        新元信息+新数据，不混搭。"""
        TableSnapshotCache.publish(OWNER, CONNECTOR, TABLE, _frame(10_001, 1), {},
                                   time.time())
        data_done = threading.Event()
        release_meta = threading.Event()
        real_replace = os.replace
        b_result = {}

        def replace(src, dst):
            if dst.endswith(".parquet"):
                result = real_replace(src, dst)  # B 数据已改名，元信息还没切换
                data_done.set()
                release_meta.wait(30)
                return result
            return real_replace(src, dst)

        def publish_b():
            b_result["value"] = TableSnapshotCache.publish(
                OWNER, CONNECTOR, TABLE, _frame(10_002, 2), {}, time.time())

        thread = threading.Thread(target=publish_b)
        with patch("src.services.data_analysis.table_snapshot_cache.os.replace", replace):
            thread.start()
            try:
                assert data_done.wait(30)
                pair = _lookup_pair()
            finally:
                release_meta.set()
                thread.join(30)
        assert b_result["value"] is not None
        # 窗口内读到的是 A 的完整条目（也可能 B 已切换后读到 B，两者都不混搭）
        _assert_same_side(pair, 10_001)


# ==================== 2. 自然并发 ====================


class TestNaturalConcurrency:
    def test_two_threads_publish_200_times_self_consistent(self):
        """两个线程同时发布 200 次：每次发布方硬链接到的都是自己的数据，元信息
        行数与取数时间与自己的一致；结束后最终元信息与数据同方。"""
        os.makedirs(_snapshot_dir(), exist_ok=True)
        problems = []

        def worker(marker, rows, amount):
            for i in range(100):
                data_time = time.time()  # 有效期内：expired 的条目会被清理规则删掉
                frame = _frame(rows, amount)
                published = TableSnapshotCache.publish(
                    OWNER, CONNECTOR, TABLE, frame, {}, data_time)
                if published is None:
                    problems.append((marker, i, "发布失败"))
                    continue
                if published["meta"]["rows"] != rows:
                    problems.append((marker, i, "元信息行数与自己的数据不一致"))
                if published["meta"]["data_time"] != data_time:
                    problems.append((marker, i, "取数时间与自己的不一致"))
                if published["meta"]["data_file"] != os.path.basename(published["parquet"]):
                    problems.append((marker, i, "data_file 与返回的路径不一致"))
                state = os.path.join(_snapshot_dir(), f"state_{marker}.parquet")
                if os.path.lexists(state):
                    os.remove(state)
                try:
                    os.link(published["parquet"], state)
                except OSError:
                    shutil.copyfile(published["parquet"], state)
                if _marker(pd.read_parquet(state)) != (rows, [float(amount)]):
                    problems.append((marker, i, "硬链接到的不是自己的数据"))

        threads = [threading.Thread(target=worker, args=(1, 101, 1)),
                   threading.Thread(target=worker, args=(2, 102, 2))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        assert problems == [], problems[:5]
        pair = _lookup_pair()
        assert pair is not None
        _assert_same_side(pair, pair[0]["rows"])


# ==================== 3. 未被引用数据文件的清理与容量 ====================


class TestUnreferencedDataFiles:
    def test_fresh_unreferenced_kept_expired_removed_counted(self):
        """未被有效元信息引用的数据文件：未超期不删（并发发布的中间产物不被
        误删）、超过有效期按 mtime 删除、计入总量限制且按修改时间从旧到新删。"""
        published = TableSnapshotCache.publish(
            OWNER, CONNECTOR, TABLE, _frame(101, 1), {}, time.time())
        digest = TableSnapshotCache._digest(CONNECTOR, TABLE)
        os.makedirs(_snapshot_dir(), exist_ok=True)
        # 过期的未引用文件（mtime 早于有效期）
        stale = os.path.join(_snapshot_dir(), f"{digest}.{uuid4().hex}.parquet")
        shutil.copyfile(published["parquet"], stale)
        old = time.time() - 3600
        os.utime(stale, (old, old))
        # 未超期的未引用文件（mtime 在有效期内、比被引用条目旧）
        fresh = os.path.join(_snapshot_dir(), f"{digest}.{uuid4().hex}.parquet")
        shutil.copyfile(published["parquet"], fresh)
        os.utime(fresh, (time.time() - 100,) * 2)

        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(stale)            # 超过有效期的未引用文件被删
        assert os.path.isfile(fresh)                # 未超期不删
        assert os.path.isfile(published["parquet"])  # 被引用的不受影响

        # 计入总量：上限只容得下被引用条目时，旧 mtime 的未引用文件先删
        cap = os.path.getsize(fresh) + os.path.getsize(published["parquet"]) - 1
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=cap)
        assert not os.path.exists(fresh)
        assert os.path.isfile(published["parquet"])

    def test_v1_snapshot_missed_and_swept(self):
        """版本 1 旧布局快照（固定数据文件名、元信息无 data_file）：按未命中
        处理，元信息当残留清掉，数据文件转为未引用、超期后删。"""
        digest = TableSnapshotCache._digest(CONNECTOR, TABLE)
        os.makedirs(_snapshot_dir(), exist_ok=True)
        legacy_data = os.path.join(_snapshot_dir(), f"{digest}.parquet")
        _frame(101, 1).to_parquet(legacy_data, index=False)
        legacy_meta = {
            "version": 1, "connector_id": CONNECTOR, "table_name": TABLE,
            "data_time": time.time(), "rows": 101,
            "columns": ["id", "amount"], "column_quality": {},
        }
        with open(os.path.join(_snapshot_dir(), f"{digest}.json"), "w",
                  encoding="utf-8") as f:
            json.dump(legacy_meta, f)
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(os.path.join(_snapshot_dir(), f"{digest}.json"))
        assert os.path.isfile(legacy_data)  # 未超期的数据文件按残留保留
        os.utime(legacy_data, (time.time() - 3600,) * 2)
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(legacy_data)

    def test_meta_pointing_to_missing_data_file_swept(self):
        """元信息指向的数据文件不存在（残缺）：不命中，元信息被清掉。"""
        published = TableSnapshotCache.publish(
            OWNER, CONNECTOR, TABLE, _frame(101, 1), {}, time.time())
        os.remove(published["parquet"])
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(_paths()["meta"])

    def test_meta_without_data_file_field_not_hit(self):
        """元信息缺 data_file 字段（残缺结构）：按未命中处理。"""
        published = TableSnapshotCache.publish(
            OWNER, CONNECTOR, TABLE, _frame(101, 1), {}, time.time())
        meta = _read_meta()
        del meta["data_file"]
        with open(_paths()["meta"], "w", encoding="utf-8") as f:
            json.dump(meta, f)
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None


# ==================== 4. 元信息版本与布局 ====================


class TestLayout:
    def test_publish_meta_version_and_paths(self):
        published = TableSnapshotCache.publish(
            OWNER, CONNECTOR, TABLE, _frame(101, 1), {}, time.time())
        assert published is not None
        assert SNAPSHOT_META_VERSION == 2
        assert published["meta"]["version"] == SNAPSHOT_META_VERSION
        # 数据文件名唯一：digest + uuid + .parquet，不在元信息路径旁固定复用
        assert os.path.basename(published["parquet"]).startswith(
            TableSnapshotCache._digest(CONNECTOR, TABLE) + ".")
        assert os.path.basename(published["parquet"]) != \
            TableSnapshotCache._digest(CONNECTOR, TABLE) + ".parquet"
