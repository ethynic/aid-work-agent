"""短时快照缓存单测（设计 §5.7，Phase 4）。

覆盖：未命中发布 / 命中硬链接（不连源库、归属校验不被跳过）、不进缓存的情形、
过期与淘汰、容量淘汰、残留清理、硬链接降级与失败回退、发布失败退回现状、
元信息不含连接信息、cleanup_tenant_temp / cleanup_state_dir 与快照目录的边界。
"""

import json
import os
import time
from unittest.mock import patch

import pandas as pd
import pytest

from src.services.data_analysis.db_connector import TableLoadResult
from src.services.data_analysis.table_snapshot_cache import (
    SNAPSHOT_META_VERSION,
    TableSnapshotCache,
)
from src.tools.data_analysis.data_analyzer import DataAnalyzer

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    """快照目录一律隔离到 tmp_path（与 test_large_table_gates_indep 同做法）。"""
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


OWNER = "t_src"  # 连接器归属租户（source.owner_tenant_id）
CONNECTOR = "c1"
TABLE = "orders"
CONNECTOR_CONFIG = {
    "name": "测试连接器", "db_type": "postgresql", "host": "10.0.0.8", "port": 5432,
    "database_name": "db", "username": "u", "password": "P4-UNIQUE-SECRET-pw",
}


def _snapshot_dir(tenant=OWNER):
    from src.core import storage as storage_mod
    return os.path.join(str(storage_mod._TENANTS_ROOT), tenant, "temp", "table_snapshots")


def _big_frame(rows=12_000):
    return pd.DataFrame({
        "id": range(1, rows + 1),
        "region": ["华东" if i % 2 == 0 else "华北" for i in range(rows)],
        "amount": [float(i) for i in range(rows)],
    })


def _db_source():
    return {"type": "database", "connector_id": CONNECTOR, "db_table_name": TABLE,
            "owner_tenant_id": OWNER}


def _make_analyzer(session="p4-cache", tenant=None):
    return DataAnalyzer(session_id=session, tenant_id=tenant or "")


def _install_db_loader(monkeypatch, frame):
    """打桩连接器配置回查与取数：返回 (配置回查记录, 取数记录)。"""
    config_calls = []

    def fake_config(connector_id, tenant_id):
        config_calls.append((connector_id, tenant_id))
        return dict(CONNECTOR_CONFIG)

    load_calls = []

    def fake_load_table(self, config, table_name, **kwargs):
        load_calls.append(table_name)
        return TableLoadResult(frame=frame.copy(), truncated=False)

    monkeypatch.setattr(
        "src.tools.data_analysis.data_analyzer.get_connector_config", fake_config)
    monkeypatch.setattr(
        "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
        fake_load_table)
    return config_calls, load_calls


def _snapshot_paths():
    return TableSnapshotCache._paths(OWNER, CONNECTOR, TABLE)


def _fixed_data(paths):
    """直接构造布局用的固定数据文件路径（publish 生成的名字带 uuid，这里只用于
    手工搭快照文件的用例，sweep 把它当普通数据文件）。"""
    return os.path.join(paths["dir"],
                        os.path.basename(paths["meta"])[:-len(".json")] + ".parquet")


def _data_path(paths=None):
    """当前元信息指向的数据文件路径；元信息不存在或缺 data_file 时返回一个
    不存在的占位路径。"""
    p = paths or _snapshot_paths()
    try:
        with open(p["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        return os.path.join(p["dir"], meta["data_file"])
    except (OSError, ValueError, KeyError, TypeError):
        return os.path.join(p["dir"], "__no_data__.parquet")


def _read_state_frame(analyzer, table_id):
    return analyzer._read_state(analyzer._tables[table_id])


def _write_meta(data_time, rows=None, digest_paths=None, **overrides):
    """直接改写快照元信息（过期 / 损坏场景用）；默认按当前版本布局，data_file
    指向固定名数据文件（直接构造数据的用例用 _fixed_data 落数据）。"""
    paths = digest_paths or _snapshot_paths()
    meta = {
        "version": SNAPSHOT_META_VERSION, "connector_id": CONNECTOR,
        "table_name": TABLE,
        "data_time": data_time, "rows": rows if rows is not None else 12_000,
        "columns": ["id", "region", "amount"], "column_quality": {},
        "data_file": os.path.basename(_fixed_data(paths)),
    }
    meta.update(overrides)
    with open(paths["meta"], "w", encoding="utf-8") as f:
        json.dump(meta, f)
    return meta


# ==================== 1. 未命中 → 读库 → 发布；再次加载命中 ====================


class TestPublishAndHit:
    @pytest.mark.asyncio
    async def test_miss_publishes_then_hit_skips_db(self, monkeypatch):
        frame = _big_frame()
        config_calls, load_calls = _install_db_loader(monkeypatch, frame)

        analyzer = _make_analyzer("p4-miss")
        table_id = await analyzer.load_table({
            "table_id": "doc1", "table_name": "订单", "source": _db_source(),
        })
        # 未命中：读库一次并发布快照
        assert len(load_calls) == 1
        paths = _snapshot_paths()
        assert os.path.isfile(_data_path(paths)) and os.path.isfile(paths["meta"])
        assert not analyzer._tables[table_id].startswith(paths["dir"])  # 状态文件不在快照目录
        meta = analyzer._table_meta[table_id]
        assert meta["data_from_cache"] is False
        assert meta["data_time"] > 0
        with open(paths["meta"], "r", encoding="utf-8") as f:
            snapshot_meta = json.load(f)
        assert snapshot_meta["rows"] == len(frame)
        assert snapshot_meta["connector_id"] == CONNECTOR
        assert snapshot_meta["table_name"] == TABLE

        # 命中：新 analyzer 加载同一张表，不创建引擎、不调用 load_table
        from src.services.data_analysis.db_connector import DatabaseConnector
        engine_calls = []

        def refuse_engine(self, cfg):
            engine_calls.append(cfg)
            raise AssertionError("命中路径不得创建引擎")

        with patch.object(DatabaseConnector, "_create_engine", refuse_engine):
            analyzer2 = _make_analyzer("p4-hit")
            table_id2 = await analyzer2.load_table({
                "table_id": "doc1", "table_name": "订单", "source": _db_source(),
            })
        assert engine_calls == []
        assert len(load_calls) == 1  # 未再读库
        assert len(config_calls) == 2  # 命中路径仍经过归属校验
        hit_meta = analyzer2._table_meta[table_id2]
        assert hit_meta["data_from_cache"] is True
        assert hit_meta["data_time"] == snapshot_meta["data_time"]
        assert hit_meta["column_quality"] == snapshot_meta["column_quality"]
        assert analyzer2.table_rows(table_id2) == len(frame)
        # 状态文件是快照的硬链接（同一 inode）
        assert os.stat(analyzer2._tables[table_id2]).st_ino == os.stat(_data_path(paths)).st_ino

        # 命中后聚合结果与未命中时相同
        def agg(a, tid):
            return a.aggregate(tid, ["region"], [
                {"column": "amount", "function": "sum", "alias": "amount_sum"}])
        first, second = agg(analyzer, table_id), agg(analyzer2, table_id2)
        pd.testing.assert_frame_equal(first, second)

    @pytest.mark.asyncio
    async def test_hit_after_evicted_snapshot_rereads(self, monkeypatch):
        """快照被淘汰后命中失败：当作未命中照常读库。"""
        frame = _big_frame()
        _, load_calls = _install_db_loader(monkeypatch, frame)
        analyzer = _make_analyzer("p4-evict")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})
        paths = _snapshot_paths()
        os.remove(_data_path(paths))  # 模拟快照数据被容量淘汰
        analyzer2 = _make_analyzer("p4-evict2")
        await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                    "source": _db_source()})
        assert len(load_calls) == 2
        assert analyzer2._table_meta["doc1"]["data_from_cache"] is False


# ==================== 2. 不进缓存的情形 ====================


class TestNotCached:
    def _snapshot_files(self):
        cache_dir = _snapshot_dir()
        if not os.path.isdir(cache_dir):
            return []
        return sorted(os.listdir(cache_dir))

    @pytest.mark.asyncio
    async def test_small_table_not_cached(self, monkeypatch):
        _install_db_loader(monkeypatch, _big_frame(rows=100))
        analyzer = _make_analyzer("p4-small")
        await analyzer.load_table({"table_id": "doc1", "table_name": "小表",
                                   "source": _db_source()})
        assert self._snapshot_files() == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("reason", ["over_limit", "timeout", "insufficient_memory"])
    async def test_fallback_sample_not_cached(self, monkeypatch, reason):
        """三种退回取样（超限、超时、内存不足）都不进缓存。"""
        frame = _big_frame(rows=10_000)

        def fake_load_table(self, config, table_name, **kwargs):
            return TableLoadResult(frame=frame.copy(), truncated=True,
                                   fallback_reason=reason)

        monkeypatch.setattr(
            "src.tools.data_analysis.data_analyzer.get_connector_config",
            lambda connector_id, tenant_id: dict(CONNECTOR_CONFIG))
        monkeypatch.setattr(
            "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
            fake_load_table)
        analyzer = _make_analyzer("p4-fallback")
        await analyzer.load_table({"table_id": "doc1", "table_name": "退回表",
                                   "source": _db_source()})
        assert analyzer._table_meta["doc1"]["data_scope"]["reason"] == reason
        assert self._snapshot_files() == []

    @pytest.mark.asyncio
    async def test_excel_source_not_cached(self, tmp_path):
        csv_path = str(tmp_path / "big.csv")
        _big_frame().to_csv(csv_path, index=False)
        analyzer = _make_analyzer("p4-excel")
        await analyzer.load_table({
            "table_id": "doc_x", "table_name": "上传表",
            "source": {"type": "excel", "file_path": csv_path}})
        assert self._snapshot_files() == []


# ==================== 3. 过期 ====================


class TestExpiry:
    def _publish(self, data_time):
        frame = _big_frame()
        result = TableSnapshotCache.publish(OWNER, CONNECTOR, TABLE, frame, {}, data_time)
        assert result is not None
        return result

    def test_expired_meta_not_hit(self):
        self._publish(time.time())
        _write_meta(time.time() - 10_000)
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None

    def test_fresh_meta_hit(self):
        result = self._publish(time.time())
        assert result is not None
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is not None

    def test_publish_evicts_expired_entries(self):
        """发布后的淘汰删掉过期条目，保留有效条目。"""
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        _big_frame(rows=50).to_parquet(_fixed_data(paths), index=False)
        _write_meta(time.time() - 10_000)  # 过期条目
        os.utime(_fixed_data(paths), (time.time() - 10_000,) * 2)  # 数据同批过期
        other = TableSnapshotCache._paths(OWNER, CONNECTOR, "other_table")
        _big_frame(rows=50).to_parquet(_fixed_data(other), index=False)
        _write_meta(time.time(), digest_paths=other)  # 有效条目
        # 发布一张新表触发淘汰
        fresh = TableSnapshotCache.publish(OWNER, CONNECTOR, "fresh",
                                           _big_frame(rows=50), {}, time.time())
        # 用例写入的数据文件路径（元信息已删，不能再经元信息解析）
        assert not os.path.exists(_fixed_data(paths)) and not os.path.exists(paths["meta"])
        assert os.path.isfile(_data_path(other))
        assert os.path.isfile(fresh["parquet"])

    @pytest.mark.asyncio
    async def test_expired_cache_rereads_source(self, monkeypatch):
        """过期快照视为未命中：重新读库并重新发布。"""
        frame = _big_frame()
        _, load_calls = _install_db_loader(monkeypatch, frame)
        analyzer = _make_analyzer("p4-exp")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})
        # 把元信息改旧
        _write_meta(time.time() - 10_000)
        analyzer2 = _make_analyzer("p4-exp2")
        await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                    "source": _db_source()})
        assert len(load_calls) == 2
        assert analyzer2._table_meta["doc1"]["data_from_cache"] is False


# ==================== 4. 容量淘汰 ====================


class TestCapacity:
    def _publish_n(self, count):
        """发布 count 张表，data_time 依次变新，返回各自发布结果。"""
        metas = []
        base = time.time() - 100
        for i in range(count):
            result = TableSnapshotCache.publish(OWNER, CONNECTOR, f"tbl_{i}",
                                                _big_frame(rows=100), {}, base + i)
            assert result is not None
            metas.append(result)
        return metas

    def test_capacity_evicts_oldest_first(self):
        metas = self._publish_n(3)
        sizes = [os.path.getsize(m["parquet"]) for m in metas]
        total = sum(sizes)
        # 上限恰好容不下最旧的一条：删 tbl_0 后即达标
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=total - sizes[0] + 1)
        assert not os.path.exists(metas[0]["parquet"])
        assert os.path.exists(metas[1]["parquet"])
        assert os.path.exists(metas[2]["parquet"])

    @pytest.mark.asyncio
    async def test_hardlinked_analysis_survives_eviction(self, monkeypatch):
        """被删的快照若是某次分析已硬链接的，那次分析照常读取（链接持有数据）。"""
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-cap")
        table_id = await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                              "source": _db_source()})
        data = _data_path()
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1)  # 删光所有快照
        assert not os.path.exists(data)
        # 分析持有的硬链接仍在，数据可读
        back = _read_state_frame(analyzer, table_id)
        assert len(back) == 12_000


# ==================== 5. 残留 ====================


class TestResidue:
    def _prepare(self):
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        _big_frame(rows=50).to_parquet(_fixed_data(paths), index=False)
        return paths

    def test_unreferenced_data_file_removed_after_ttl(self):
        """没有元信息引用的数据文件按残留处理，超过有效期（mtime）后删除。"""
        paths = self._prepare()
        old = time.time() - 10_000
        os.utime(_fixed_data(paths), (old, old))
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(_fixed_data(paths))

    def test_fresh_unreferenced_data_file_kept_until_ttl(self):
        """未超期的未引用数据文件不删（并发发布「已改名、未切换元信息」的文件
        不能被另一方的清理误删）。"""
        self._prepare()
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert os.path.exists(_fixed_data(_snapshot_paths()))

    def test_meta_without_parquet_removed(self):
        paths = self._prepare()
        os.remove(_fixed_data(paths))
        _write_meta(time.time())
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(paths["meta"])

    def test_stale_tmp_removed(self):
        paths = self._prepare()
        _write_meta(time.time())
        tmp = _fixed_data(paths) + ".tmp"
        with open(tmp, "wb") as f:
            f.write(b"x")
        old = time.time() - 10_000
        os.utime(tmp, (old, old))
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(tmp)
        assert os.path.exists(_data_path(paths))  # 有效条目不受影响

    def test_unknown_meta_version_removed_and_not_hit(self):
        """元信息版本号不认识（如滚动升级期间另一版本容器写的结构）：
        不命中，元信息当残留清掉；数据文件转为未引用，超期后删。"""
        paths = self._prepare()
        _write_meta(time.time(), version=999)
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None
        # 缺 version 字段同样不命中（旧于引入版本号的条目）
        _write_meta(time.time())
        with open(paths["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        del meta["version"]
        with open(paths["meta"], "w", encoding="utf-8") as f:
            json.dump(meta, f)
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None
        old = time.time() - 10_000
        os.utime(_fixed_data(paths), (old, old))
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(_fixed_data(paths))
        assert not os.path.exists(paths["meta"])

    def test_corrupt_meta_removed_and_not_hit(self):
        paths = self._prepare()
        with open(paths["meta"], "w", encoding="utf-8") as f:
            f.write("{broken json")
        assert TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600) is None
        old = time.time() - 10_000
        os.utime(_fixed_data(paths), (old, old))
        TableSnapshotCache.evict(ttl_seconds=600, max_bytes=1 << 30)
        assert not os.path.exists(_fixed_data(paths)) and not os.path.exists(paths["meta"])


# ==================== 6. 硬链接 ====================


class TestHardLink:
    @pytest.mark.asyncio
    async def test_hit_links_snapshot(self, monkeypatch):
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-link")
        table_id = await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                              "source": _db_source()})
        analyzer2 = _make_analyzer("p4-link2")
        table_id2 = await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                                "source": _db_source()})
        state = analyzer2._tables[table_id2]
        paths = _snapshot_paths()
        assert os.stat(state).st_nlink >= 2
        assert os.stat(state).st_ino == os.stat(_data_path(paths)).st_ino

    @pytest.mark.asyncio
    async def test_link_failure_falls_back_to_copy(self, monkeypatch):
        """os.link 抛 OSError 时改为复制：状态文件可读且独立于快照。"""
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-copy")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})

        import src.tools.data_analysis.data_analyzer as da_mod

        def broken_link(*args, **kwargs):
            raise OSError("cross-device")

        with patch.object(da_mod.os, "link", broken_link):
            analyzer2 = _make_analyzer("p4-copy2")
            table_id2 = await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                                    "source": _db_source()})
        state = analyzer2._tables[table_id2]
        assert os.stat(state).st_nlink == 1  # 复制件不与快照共享 inode
        back = _read_state_frame(analyzer2, table_id2)
        assert len(back) == 12_000

    @pytest.mark.asyncio
    async def test_link_and_copy_failure_treated_as_miss(self, monkeypatch):
        """链接与复制都失败：当作未命中，照常读库。"""
        frame = _big_frame()
        _, load_calls = _install_db_loader(monkeypatch, frame)
        analyzer = _make_analyzer("p4-bothfail")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})

        import src.tools.data_analysis.data_analyzer as da_mod

        def broken(*args, **kwargs):
            raise OSError("no space")

        with patch.object(da_mod.os, "link", broken), \
             patch.object(da_mod.shutil, "copyfile", broken):
            analyzer2 = _make_analyzer("p4-bothfail2")
            await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                        "source": _db_source()})
        assert len(load_calls) == 2
        assert analyzer2._table_meta["doc1"]["data_from_cache"] is False

    @pytest.mark.asyncio
    async def test_double_hit_in_same_analysis_keeps_snapshot(self, monkeypatch):
        """同一分析内对同一张表加载两次：快照内容不被改写。"""
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-twice")
        first = await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                           "source": _db_source()})
        data = _data_path()
        before = open(data, "rb").read()
        second = await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                            "source": _db_source()})
        after = open(data, "rb").read()
        assert before == after
        assert analyzer._tables[first] == analyzer._tables[second]
        assert os.stat(analyzer._tables[first]).st_ino == os.stat(data).st_ino


# ==================== 7. 发布失败退回现状 ====================


class TestPublishFailure:
    @pytest.mark.asyncio
    async def test_publish_failure_falls_back_to_state_file(self, monkeypatch):
        """发布失败（真实 publish 内部 to_parquet 抛错时返回 None）：加载仍成功，
        退回 _write_state 写状态目录。"""
        _install_db_loader(monkeypatch, _big_frame())

        with patch.object(TableSnapshotCache, "publish", lambda *a, **k: None):
            analyzer = _make_analyzer("p4-pubfail")
            table_id = await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                                  "source": _db_source()})
        assert os.path.isfile(analyzer._tables[table_id])
        assert _snapshot_files_count() == 0
        assert len(_read_state_frame(analyzer, table_id)) == 12_000

    @pytest.mark.asyncio
    async def test_rewrite_after_hit_deletes_link_first(self, monkeypatch):
        """先命中（留下硬链接），失效后未命中且发布失败：写状态文件前先删旧
        链接，不写穿快照。"""
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-rewrite")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})
        analyzer2 = _make_analyzer("p4-rewrite2")
        table_id2 = await analyzer2.load_table({"table_id": "doc1", "table_name": "订单",
                                                "source": _db_source()})
        assert analyzer2._table_meta[table_id2]["data_from_cache"] is True
        paths = _snapshot_paths()
        data = _data_path(paths)
        snapshot_before = open(data, "rb").read()

        # 快照过期（视为未命中）且发布失败：_write_state 覆盖同名状态文件
        _write_meta(time.time() - 10_000)

        def broken_publish(*args, **kwargs):
            return None

        with patch.object(TableSnapshotCache, "publish", broken_publish):
            analyzer3 = _make_analyzer("p4-rewrite3")
            await analyzer3.load_table({"table_id": "doc1", "table_name": "订单",
                                        "source": _db_source()})
        assert open(data, "rb").read() == snapshot_before
        state3 = analyzer3._tables["doc1"]
        assert os.stat(state3).st_ino != os.stat(data).st_ino


def _snapshot_files_count():
    cache_dir = _snapshot_dir()
    if not os.path.isdir(cache_dir):
        return 0
    return len([n for n in os.listdir(cache_dir) if not n.endswith(".tmp")])


# ==================== 7b. 并发发布同一个键 ====================


class TestConcurrentPublish:
    def test_concurrent_publish_same_key_keeps_one_intact_snapshot(self):
        """两个线程同时发布同一个键（多 worker 容器共用 storage、进程间无共同
        锁）：临时文件名唯一，两份数据文件各自完好，最终元信息与它指向的数据
        完整同方，目录无残留 tmp，命中可用。"""
        import threading
        from unittest.mock import patch as _patch

        original_to_parquet = pd.DataFrame.to_parquet
        barrier = threading.Barrier(2)

        def sync_to_parquet(df_self, path, *args, **kwargs):
            barrier.wait(timeout=30)  # 两边都进入写入后再放行，制造真实重叠
            return original_to_parquet(df_self, path, *args, **kwargs)

        outcomes = {}

        def publish(marker):
            frame = pd.DataFrame({"marker": [marker]})
            outcomes[marker] = TableSnapshotCache.publish(
                OWNER, CONNECTOR, TABLE, frame, {}, time.time())

        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        with _patch.object(pd.DataFrame, "to_parquet", sync_to_parquet):
            threads = [threading.Thread(target=publish, args=(m,)) for m in (0, 1)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        # 两边都发布成功（唯一临时文件名下改名不会互踩）
        assert outcomes[0] is not None and outcomes[1] is not None, outcomes
        # 两份数据文件各自完好且恰好是各自发布方的内容
        for marker, result in outcomes.items():
            frame = pd.read_parquet(result["parquet"])
            assert len(frame) == 1 and frame["marker"].iloc[0] == marker
        # 无残留 tmp（失败即清、成功即改名）
        leftovers = [n for n in os.listdir(paths["dir"]) if n.endswith(".tmp")]
        assert leftovers == []
        # 元信息与它指向的数据配对完整，命中可用
        hit = TableSnapshotCache.lookup(OWNER, CONNECTOR, TABLE, 600)
        assert hit is not None
        assert hit["meta"]["data_file"] == os.path.basename(hit["parquet"])
        final = pd.read_parquet(hit["parquet"])
        assert len(final) == 1
        assert final["marker"].iloc[0] in (0, 1)

    def test_publish_failure_cleans_own_tmp_files(self, monkeypatch):
        """发布中途失败：本次产生的临时文件即刻删除，不等残留清理。"""
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        # os.replace 首次调用抛错：parquet 临时文件已写好但没改成
        real_replace = os.replace
        calls = {"n": 0}

        def failing_replace(src, dst):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("disk full")
            return real_replace(src, dst)

        monkeypatch.setattr(
            "src.services.data_analysis.table_snapshot_cache.os.replace", failing_replace)
        result = TableSnapshotCache.publish(OWNER, CONNECTOR, "tmp_clean",
                                            _big_frame(rows=50), {}, time.time())
        assert result is None
        assert [n for n in os.listdir(paths["dir"]) if n.endswith(".tmp")] == []


# ==================== 8. 元信息不含连接信息 ====================


class TestNoConnectionInfo:
    @pytest.mark.asyncio
    async def test_snapshot_files_free_of_credentials(self, monkeypatch):
        secret = "P4-UNIQUE-SECRET-pw"
        assert secret in CONNECTOR_CONFIG["password"]
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-secret")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})
        cache_dir = _snapshot_dir()
        for name in os.listdir(cache_dir):
            with open(os.path.join(cache_dir, name), "rb") as f:
                assert secret.encode() not in f.read(), name
        with open(_snapshot_paths()["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        assert not ({"host", "port", "username", "password", "db_type", "database_name"}
                    & set(meta.keys()))


# ==================== 9. cleanup 边界 ====================


class TestCleanupBoundaries:
    def test_cleanup_tenant_temp_removes_expired_snapshots(self):
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        _big_frame(rows=50).to_parquet(_fixed_data(paths), index=False)
        _write_meta(time.time() - 10_000)  # 过期
        os.utime(_fixed_data(paths), (time.time() - 10_000,) * 2)  # 数据同批过期
        fresh = TableSnapshotCache._paths(OWNER, CONNECTOR, "fresh_tbl")
        _big_frame(rows=50).to_parquet(_fixed_data(fresh), index=False)
        _write_meta(time.time(), digest_paths=fresh)

        analyzer = _make_analyzer("p4-clean", tenant=OWNER)
        analyzer.cleanup_tenant_temp()
        assert not os.path.exists(_fixed_data(paths))  # 用例写入的数据文件
        assert not os.path.exists(paths["meta"])
        assert os.path.isfile(_data_path(fresh))

    def test_cleanup_tenant_temp_keeps_fresh_snapshots(self):
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        _big_frame(rows=50).to_parquet(_fixed_data(paths), index=False)
        _write_meta(time.time())
        analyzer = _make_analyzer("p4-clean2", tenant=OWNER)
        analyzer.cleanup_tenant_temp()
        assert os.path.isfile(_data_path(paths)) and os.path.isfile(paths["meta"])

    @pytest.mark.asyncio
    async def test_cleanup_state_dir_keeps_snapshots(self, monkeypatch):
        _install_db_loader(monkeypatch, _big_frame())
        analyzer = _make_analyzer("p4-state")
        await analyzer.load_table({"table_id": "doc1", "table_name": "订单",
                                   "source": _db_source()})
        state_dir = analyzer.state_dir
        assert os.path.isdir(state_dir)
        analyzer.cleanup_state_dir()
        assert not os.path.isdir(state_dir)
        assert os.path.isfile(_data_path())
        assert os.path.isfile(_snapshot_paths()["meta"])

    def test_cleanup_tenant_temp_existing_rules_unaffected(self, tmp_path):
        """现有两条清理规则不匹配 table_snapshots 目录（A.6 确认）。"""
        paths = _snapshot_paths()
        os.makedirs(paths["dir"], exist_ok=True)
        _big_frame(rows=50).to_parquet(_fixed_data(paths), index=False)
        _write_meta(time.time())
        analyzer = _make_analyzer("p4-rules", tenant=OWNER)
        analyzer.cleanup_tenant_temp()
        # 新鲜条目仍在；规则也没把快照目录误删
        assert os.path.isdir(paths["dir"]) and os.path.isfile(_data_path(paths))
