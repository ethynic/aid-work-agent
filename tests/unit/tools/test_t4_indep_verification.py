"""独立测试子智能体补充验证（Phase 4：快照缓存 / 关联保护 / 回执与提示词）。

独立于开发方自测的第二视角，重点补：
- 快照缓存：命中等价（含 dtype/取值/行序/query/merge）、归属校验先于缓存查找、
  共享表快照只落连接器归属租户目录、写穿防护、硬链接降级矩阵、淘汰规则矩阵、
  cleanup 边界、配置默认值与非法值、元信息结构与口令不泄露；
- 关联保护：膨胀拒绝文案的列数口径（指定列、同名键减 1）、int/float 混合键与
  Int64/category 键的预检精确性、未匹配过半提示的阈值边界、大表门禁内执行；
- 回执与提示词：large_table_note 的 1 万行阈值边界、row_count 口径变化、
  _store 的 2000 万值阈值边界（含恰好等于）、sample_hint 阈值、schema 与提示词。
"""

import json
import os
import time
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from src.core import storage as storage_mod
from src.services.data_analysis.db_connector import TableLoadResult
from src.services.data_analysis.table_snapshot_cache import TableSnapshotCache
from src.tools.data_analysis import data_analyzer as da_mod
from src.tools.data_analysis.data_analyzer import DataAnalyzer

pytestmark = pytest.mark.tools

OWNER = "t_owner"          # 连接器归属租户
OTHER = "t_caller"         # 调用方租户（共享表使用方）
CONNECTOR = "c-t4"
TABLE = "t4_orders"
SECRET = "T4-UNIQUE-PASSWORD-x7Q"
CONFIG = {
    "name": "独立验证连接器", "db_type": "postgresql", "host": "10.9.8.7", "port": 5432,
    "database_name": "t4db", "username": "t4user", "password": SECRET,
}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


def _snap_dir(tenant=OWNER):
    return os.path.join(str(storage_mod._TENANTS_ROOT), tenant, "temp", "table_snapshots")


def _paths(connector=CONNECTOR, table=TABLE, tenant=OWNER):
    return TableSnapshotCache._paths(tenant, connector, table)


def _data_path(connector=CONNECTOR, table=TABLE, tenant=OWNER):
    """当前元信息指向的数据文件路径；元信息不存在或缺 data_file 时返回一个
    不存在的占位路径。"""
    return _data_path_from(_paths(connector, table, tenant))


def _data_path_from(paths):
    try:
        with open(paths["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        return os.path.join(paths["dir"], meta["data_file"])
    except (OSError, ValueError, KeyError, TypeError):
        return os.path.join(paths["dir"], "__no_data__.parquet")


def _db_source(owner=OWNER):
    return {"type": "database", "connector_id": CONNECTOR, "db_table_name": TABLE,
            "owner_tenant_id": owner}


def _analyzer(session, tenant=None, workspace=None):
    return DataAnalyzer(session_id=session, tenant_id=tenant or "",
                        workspace_dir=str(workspace) if workspace else None)


def _install_loader(monkeypatch, frame, allowed_owner=OWNER, truncated=False):
    """打桩归属校验与取数；返回 (归属校验调用序列, 取数调用序列)。"""
    seq = []

    def fake_config(connector_id, tenant_id):
        seq.append(("config", str(connector_id), str(tenant_id)))
        if str(tenant_id) != str(allowed_owner):
            return None
        return dict(CONFIG)

    loads = []

    def fake_load(self, config, table_name, **kwargs):
        loads.append((str(config.get("host")), table_name))
        return TableLoadResult(frame=frame.copy(), truncated=truncated)

    monkeypatch.setattr(da_mod, "get_connector_config", fake_config)
    monkeypatch.setattr(
        "src.services.data_analysis.db_connector.DatabaseConnector.load_table", fake_load)
    return seq, loads


def _rich_frame(rows=12_000):
    rng = np.random.RandomState(3)
    return pd.DataFrame({
        "id": np.arange(rows, dtype="int64"),
        "city": [f"城{i % 7}" for i in range(rows)],
        "amount": [float(i) if i % 11 else np.nan for i in range(rows)],
        "made_at": pd.to_datetime(pd.Series(
            [f"2026-0{1 + i % 9}-15 08:00" for i in range(rows)])),
    })


# ==================== B1 命中等价 ====================

class TestHitEquivalence:
    @pytest.mark.asyncio
    async def test_hit_frame_equals_miss_frame_and_downstream(self, tmp_path, monkeypatch):
        """命中加载与未命中读库：状态帧逐列 dtype/取值/行序一致、column_quality
        一致，query 与 merge 结果一致；命中不创建引擎。"""
        frame = _rich_frame()
        seq, loads = _install_loader(monkeypatch, frame)
        analyzer1 = _analyzer("t4-eq1", tenant=OWNER, workspace=tmp_path / "w1")
        tid1 = await analyzer1.load_table({"table_id": "doc", "source": _db_source()})
        assert len(loads) == 1
        from src.services.data_analysis.value_cleaner import clean_dataframe
        _, quality = clean_dataframe(frame)

        # 命中前先破坏引擎创建（命中路径绝不建引擎）
        from src.services.data_analysis.db_connector import DatabaseConnector
        with patch.object(DatabaseConnector, "_create_engine",
                          side_effect=AssertionError("命中不得创建引擎")):
            analyzer2 = _analyzer("t4-eq2", tenant=OWNER, workspace=tmp_path / "w2")
            tid2 = await analyzer2.load_table({"table_id": "doc", "source": _db_source()})
        assert len(loads) == 1 and len(seq) == 2  # 归属校验两次，取数一次
        f1 = analyzer1._read_state(analyzer1._tables[tid1])
        f2 = analyzer2._read_state(analyzer2._tables[tid2])
        pd.testing.assert_frame_equal(f1, f2)
        assert list(f1.dtypes) == list(f2.dtypes)
        q1 = analyzer1._table_meta[tid1].get("column_quality") or {}
        q2 = analyzer2._table_meta[tid2].get("column_quality") or {}
        assert q1 == q2
        # 下游 query 与 merge 一致
        r1 = analyzer1.query(tid1, filters=[{"column": "amount", "op": "gt", "value": 100}],
                             limit=5000)
        r2 = analyzer2.query(tid2, filters=[{"column": "amount", "op": "gt", "value": 100}],
                             limit=5000)
        pd.testing.assert_frame_equal(r1.reset_index(drop=True), r2.reset_index(drop=True))
        analyzer1.store_dataframe("v1", r1.head(50))
        analyzer2.store_dataframe("v2", r2.head(50))
        m1 = analyzer1.merge("v1", "v1", "id", "id", how="inner")
        m2 = analyzer2.merge("v2", "v2", "id", "id", how="inner")
        pd.testing.assert_frame_equal(m1, m2)
        assert m1.attrs["merge_info"]["result_rows"] == len(m1)

    @pytest.mark.asyncio
    async def test_hit_rows_and_quality_from_meta(self, tmp_path, monkeypatch):
        """命中加载的行数与列质量取自快照元信息（不重读数据文件）。"""
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame)
        analyzer1 = _analyzer("t4-meta1", tenant=OWNER, workspace=tmp_path / "w1")
        await analyzer1.load_table({"table_id": "doc", "source": _db_source()})
        # 元信息里记的行数与列质量与发布时一致
        with open(_paths()["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        assert meta["rows"] == 11_000
        assert set(meta["columns"]) == set(frame.columns)
        analyzer2 = _analyzer("t4-meta2", tenant=OWNER, workspace=tmp_path / "w2")
        tid2 = await analyzer2.load_table({"table_id": "doc", "source": _db_source()})
        assert analyzer2.table_rows(tid2) == meta["rows"]
        assert (analyzer2._table_meta[tid2].get("column_quality") or {}) == \
            (meta.get("column_quality") or {})
        assert analyzer2._table_meta[tid2]["data_from_cache"] is True


# ==================== B2 安全：归属校验、目录归属、元信息 ====================

class TestCacheSafety:
    @pytest.mark.asyncio
    async def test_owner_mismatch_rejected_before_cache_lookup(self, tmp_path, monkeypatch):
        """来源租户与连接器归属不一致：在任何缓存查找之前被拒绝——即使该租户
        目录下存在同键快照也不能命中。"""
        # 在「错误租户」目录下种一个本可命中的同键快照
        wrong = "t_evil"
        frame = _rich_frame(11_000)
        TableSnapshotCache.publish(wrong, CONNECTOR, TABLE, frame, {}, time.time())
        assert os.path.isfile(_data_path(tenant=wrong))
        seq, loads = _install_loader(monkeypatch, frame, allowed_owner=OWNER)
        lookup_calls = []
        real_lookup = TableSnapshotCache.lookup

        def spy_lookup(*args, **kwargs):
            lookup_calls.append(args)
            return real_lookup(*args, **kwargs)

        monkeypatch.setattr(TableSnapshotCache, "lookup",
                            staticmethod(spy_lookup))
        from src.tools.data_analysis.data_analyzer import DatabaseTableLoadError
        analyzer = _analyzer("t4-safe", tenant=wrong, workspace=tmp_path / "w")
        with pytest.raises(DatabaseTableLoadError):
            await analyzer.load_table({"table_id": "doc", "source": _db_source(owner=wrong)})
        assert lookup_calls == []          # 缓存查找从未发生
        assert loads == []                 # 也没有读库
        assert seq == [("config", CONNECTOR, wrong)]  # 只做了归属校验

    @pytest.mark.asyncio
    async def test_config_precedes_lookup_on_legit_path(self, tmp_path, monkeypatch):
        """合法路径：归属校验先于缓存查找（顺序可观测）。"""
        frame = _rich_frame(11_000)
        order = []
        real_lookup = TableSnapshotCache.lookup

        def fake_config(connector_id, tenant_id):
            order.append("config")
            return dict(CONFIG)

        def spy_lookup(*args, **kwargs):
            order.append("lookup")
            return real_lookup(*args, **kwargs)

        monkeypatch.setattr(da_mod, "get_connector_config", fake_config)
        monkeypatch.setattr(TableSnapshotCache, "lookup", staticmethod(spy_lookup))
        monkeypatch.setattr(
            "src.services.data_analysis.db_connector.DatabaseConnector.load_table",
            lambda self, config, table_name, **kw:
                TableLoadResult(frame=frame.copy(), truncated=False))
        analyzer = _analyzer("t4-order", tenant=OWNER, workspace=tmp_path / "w")
        await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        assert order == ["config", "lookup"]

    @pytest.mark.asyncio
    async def test_shared_connector_snapshot_only_in_owner_dir(self, tmp_path, monkeypatch):
        """连接器归属租户 A 的表被租户 B 通过共享表使用：快照只落 A 的目录，
        B 能命中，B 的目录下没有快照文件。"""
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame, allowed_owner=OWNER)
        # 调用方租户 OTHER 的分析（状态目录隔离在 B 的 workspace）
        analyzer_b1 = _analyzer("t4-share1", tenant=OTHER, workspace=tmp_path / "b1")
        tid = await analyzer_b1.load_table({"table_id": "doc", "source": _db_source()})
        assert os.path.isfile(_data_path(tenant=OWNER))
        assert os.path.isfile(_paths(tenant=OWNER)["meta"])
        other_snap = _snap_dir(OTHER)
        assert not os.path.isdir(other_snap) or not os.listdir(other_snap)
        # B 的第二次分析命中 A 目录里的快照
        analyzer_b2 = _analyzer("t4-share2", tenant=OTHER, workspace=tmp_path / "b2")
        tid2 = await analyzer_b2.load_table({"table_id": "doc", "source": _db_source()})
        assert analyzer_b2._table_meta[tid2]["data_from_cache"] is True

    @pytest.mark.asyncio
    async def test_meta_shape_and_no_secrets(self, tmp_path, monkeypatch):
        """元信息只含白名单字段；连接口令、主机、库名、账号不出现在快照目录
        任何文件（含 parquet 底层字节）里。"""
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame)
        analyzer = _analyzer("t4-secret", tenant=OWNER, workspace=tmp_path / "w")
        await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        for name in os.listdir(_snap_dir()):
            with open(os.path.join(_snap_dir(), name), "rb") as f:
                blob = f.read()
            for needle in (SECRET.encode(), b"10.9.8.7", b"t4db", b"t4user"):
                assert needle not in blob, (name, needle)
        with open(_paths()["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        assert set(meta) == {"version", "connector_id", "table_name", "data_time",
                             "rows", "columns", "column_quality", "data_file"}


# ==================== B3 写穿与硬链接降级 ====================

class TestCacheHazards:
    @pytest.mark.asyncio
    async def test_state_overwrite_does_not_write_through_snapshot(self, tmp_path, monkeypatch):
        """命中留下的状态文件被覆盖写时，不会写穿到快照（§5.7 先删再写）。"""
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame)
        analyzer = _analyzer("t4-wt", tenant=OWNER, workspace=tmp_path / "w")
        tid = await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        data = _data_path()
        before = open(data, "rb").read()
        state = analyzer._tables[tid]
        assert os.stat(state).st_ino == os.stat(data).st_ino  # 是硬链接
        # 同名状态文件覆盖写不同内容
        analyzer._write_state(pd.DataFrame({"id": [1, 2, 3]}), os.path.basename(state).rsplit(".", 1)[0])
        after = open(data, "rb").read()
        assert before == after  # 快照内容不变

    @pytest.mark.asyncio
    async def test_expired_reload_in_same_analysis_succeeds(self, tmp_path, monkeypatch):
        """同一分析内：命中后快照过期再重新加载（未命中读库），加载成功且新的
        状态文件是重新发布快照的硬链接；先前命中的链接被先删再写，不经旧链接
        写穿快照。"""
        from src.config.settings import settings
        frame = _rich_frame(11_000)
        _, loads = _install_loader(monkeypatch, frame)
        analyzer = _analyzer("t4-wt2", tenant=OWNER, workspace=tmp_path / "w")
        tid = await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        assert analyzer._table_meta[tid]["data_from_cache"] is False
        monkeypatch.setattr(settings.data_analysis, "snapshot_ttl_seconds", 1)
        time.sleep(1.05)
        tid2 = await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        assert len(loads) == 2  # 未命中重新读库
        assert analyzer._table_meta[tid2]["data_from_cache"] is False
        # 新状态文件是重新发布的快照的硬链接，行数正确
        assert os.stat(analyzer._tables[tid2]).st_ino == os.stat(_data_path()).st_ino
        assert len(analyzer._read_state(analyzer._tables[tid2])) == 11_000

    @pytest.mark.asyncio
    async def test_hardlink_fallback_to_copy(self, tmp_path, monkeypatch):
        """os.link 抛 OSError：改为复制，内容一致且与快照独立。"""
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame)
        monkeypatch.setattr(da_mod.os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError("no links")))
        analyzer1 = _analyzer("t4-copy1", tenant=OWNER, workspace=tmp_path / "w1")
        await analyzer1.load_table({"table_id": "doc", "source": _db_source()})
        analyzer2 = _analyzer("t4-copy2", tenant=OWNER, workspace=tmp_path / "w2")
        tid2 = await analyzer2.load_table({"table_id": "doc", "source": _db_source()})
        state = analyzer2._tables[tid2]
        assert os.stat(state).st_ino != os.stat(_data_path()).st_ino  # 复制而非链接
        assert open(state, "rb").read() == open(_data_path(), "rb").read()
        assert analyzer2._table_meta[tid2]["data_from_cache"] is True

    @pytest.mark.asyncio
    async def test_link_and_copy_both_fail_falls_back_to_db(self, tmp_path, monkeypatch):
        """链接与复制都失败（如快照刚好被淘汰）：当作未命中，照常读库。"""
        frame = _rich_frame(11_000)
        _, loads = _install_loader(monkeypatch, frame)
        monkeypatch.setattr(da_mod.os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError("no links")))
        monkeypatch.setattr(da_mod.shutil, "copyfile",
                            lambda *a, **k: (_ for _ in ()).throw(OSError("no copy")))
        analyzer = _analyzer("t4-fail", tenant=OWNER, workspace=tmp_path / "w")
        tid = await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        assert len(loads) == 1
        assert analyzer._table_meta[tid]["data_from_cache"] is False
        # 加载本身成功且状态文件可读
        assert len(analyzer._read_state(analyzer._tables[tid])) == 11_000

    @pytest.mark.asyncio
    async def test_evicted_snapshot_not_breaking_running_analysis(self, tmp_path, monkeypatch):
        """被淘汰或重新发布的快照不影响已经链接它的分析：链接前后内容摘要不变。"""
        import hashlib
        frame = _rich_frame(11_000)
        _install_loader(monkeypatch, frame)
        analyzer = _analyzer("t4-evict-live", tenant=OWNER, workspace=tmp_path / "w")
        tid = await analyzer.load_table({"table_id": "doc", "source": _db_source()})
        state = analyzer._tables[tid]
        digest_before = hashlib.sha256(open(state, "rb").read()).hexdigest()
        data = _data_path()  # 清理前记下数据文件路径
        # 淘汰当前租户全部快照（模拟容量淘汰 / 过期清理）
        TableSnapshotCache.evict_tenant(OWNER, ttl_seconds=0)
        assert not os.path.exists(data)
        digest_after = hashlib.sha256(open(state, "rb").read()).hexdigest()
        assert digest_before == digest_after


# ==================== B4 淘汰规则矩阵 ====================

class TestEvictionRules:
    def _publish(self, connector=CONNECTOR, table=TABLE, rows=11_000, data_time=None):
        frame = _rich_frame(rows)
        return TableSnapshotCache.publish(OWNER, connector, table, frame, {},
                                          data_time if data_time is not None else time.time())

    def _backdate(self, paths, age_seconds=3600, backdate_data=False):
        """发布后把元信息 data_time 改到过去（过期场景用）；backdate_data 时把
        数据文件 mtime 一并改旧（未被引用的数据文件按 mtime 残留规则清理）。"""
        with open(paths["meta"], "r", encoding="utf-8") as f:
            meta = json.load(f)
        meta["data_time"] = time.time() - age_seconds
        with open(paths["meta"], "w", encoding="utf-8") as f:
            json.dump(meta, f)
        if backdate_data:
            past = time.time() - age_seconds
            os.utime(_data_path_from(paths), (past, past))

    def test_expired_by_data_time_removed(self):
        self._publish()
        data = _data_path()
        assert os.path.exists(data)
        self._backdate(_paths(), backdate_data=True)
        TableSnapshotCache.evict()
        assert not os.path.exists(data)
        assert not os.path.exists(_paths()["meta"])

    def test_capacity_eviction_oldest_first_with_param(self):
        now = time.time()
        ra = self._publish("c-a", "ta", 11_000, data_time=now - 300)
        rb = self._publish("c-b", "tb", 11_000, data_time=now - 200)
        rc = self._publish("c-c", "tc", 11_000, data_time=now - 100)
        sizes = {"c-a": os.path.getsize(ra["parquet"]),
                 "c-b": os.path.getsize(rb["parquet"]),
                 "c-c": os.path.getsize(rc["parquet"])}
        total = sum(sizes.values())
        cap = total - sizes["c-a"] + 1  # 只容得下两个较新的（临界多 1 字节）
        TableSnapshotCache.evict(max_bytes=cap)
        assert not os.path.exists(ra["parquet"])   # 最旧被删
        assert os.path.exists(rb["parquet"])
        assert os.path.exists(rc["parquet"])
        assert sum(os.path.getsize(p["parquet"]) for p in (rb, rc)) <= cap

    def test_only_parquet_or_only_meta_are_residue(self):
        ra = self._publish("c-p", "tp")
        os.remove(_paths("c-p", "tp")["meta"])       # 只有数据（未被引用）
        os.utime(ra["parquet"], (time.time() - 3600,) * 2)  # 超过有效期按残留删
        rb = self._publish("c-m", "tm")
        os.remove(rb["parquet"])                     # 元信息指向的数据不存在 → 残缺
        TableSnapshotCache.evict()
        assert not os.path.exists(ra["parquet"])
        assert not os.path.exists(_paths("c-m", "tm")["meta"])

    def test_corrupt_meta_removed_and_not_hit(self):
        rx = self._publish("c-x", "tx")
        with open(_paths("c-x", "tx")["meta"], "w", encoding="utf-8") as f:
            f.write("{不是 JSON")
        assert TableSnapshotCache.lookup(OWNER, "c-x", "tx", 600) is None
        os.utime(rx["parquet"], (time.time() - 3600,) * 2)
        TableSnapshotCache.evict()
        assert not os.path.exists(rx["parquet"])
        assert not os.path.exists(_paths("c-x", "tx")["meta"])

    def test_stale_tmp_removed_fresh_tmp_kept(self):
        self._publish()
        stale = os.path.join(_paths()["dir"], "left.old.tmp")
        fresh = _paths()["meta"] + ".new.tmp"
        open(stale, "w").close()
        open(fresh, "w").close()
        past = time.time() - 7200
        os.utime(stale, (past, past))
        TableSnapshotCache.evict()
        assert not os.path.exists(stale)
        assert os.path.exists(fresh)  # 新鲜 tmp 不动
        os.remove(fresh)

    def test_evict_reads_settings(self, monkeypatch):
        from src.config.settings import settings
        self._publish()
        data = _data_path()
        assert os.path.exists(data)
        monkeypatch.setattr(settings.data_analysis, "snapshot_ttl_seconds", 1)
        time.sleep(1.05)
        TableSnapshotCache.evict()  # 不传参数时读配置
        # 元信息过期被删；数据文件转为未引用、mtime 已超过同样小的有效期
        assert not os.path.exists(data)
        assert not os.path.exists(_paths()["meta"])

    def test_cleanup_tenant_temp_only_current_tenant(self, tmp_path, monkeypatch):
        frame = _rich_frame(11_000)
        # 直接种三份新鲜快照，再把其中两份的 data_time 改到过去
        TableSnapshotCache.publish(OWNER, "c1", "t1", frame, {}, time.time())
        r2 = TableSnapshotCache.publish(OWNER, "c2", "t2", frame, {}, time.time())
        r3 = TableSnapshotCache.publish(OTHER, "c3", "t3", frame, {}, time.time())
        self._backdate(_paths("c1", "t1"), backdate_data=True)          # 当前租户过期
        self._backdate(_paths("c3", "t3", tenant=OTHER), backdate_data=True)
        expired = _data_path("c1", "t1")  # 清理前记下数据文件路径
        analyzer = DataAnalyzer(session_id="t4-clean", tenant_id=OWNER,
                                workspace_dir=str(tmp_path))
        analyzer.cleanup_tenant_temp()
        assert not os.path.exists(expired)                  # 当前租户过期被清
        assert os.path.exists(r2["parquet"])                # 新鲜保留
        assert os.path.exists(r3["parquet"])                # 其他租户过期不动

    def test_cleanup_state_dir_spares_snapshots(self, tmp_path):
        frame = _rich_frame(11_000)
        rx = TableSnapshotCache.publish(OWNER, CONNECTOR, TABLE, frame, {}, time.time())
        analyzer = _analyzer("t4-state", tenant=OWNER, workspace=tmp_path / "w")
        analyzer.cleanup_state_dir()
        assert os.path.exists(rx["parquet"])
        assert os.path.exists(_paths()["meta"])


# ==================== B5 配置 ====================

class TestConfig:
    def test_defaults(self):
        from src.config.settings import DataAnalysisConfig
        cfg = DataAnalysisConfig()
        assert cfg.snapshot_ttl_seconds == 600
        assert cfg.snapshot_cache_max_gb == 2

    @pytest.mark.parametrize("field", ["snapshot_ttl_seconds", "snapshot_cache_max_gb"])
    @pytest.mark.parametrize("bad", [0, -1, -600])
    def test_invalid_rejected(self, field, bad):
        from src.config.settings import DataAnalysisConfig
        with pytest.raises(Exception):
            DataAnalysisConfig(**{field: bad})

    def test_config_yaml_entries(self):
        import yaml
        with open(os.path.join(os.getcwd(), "configs", "config.yaml"),
                  "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        section = raw["data_analysis"]
        assert section["snapshot_ttl_seconds"] == 600
        assert section["snapshot_cache_max_gb"] == 2


# ==================== C 关联保护 ====================

class TestExpansionGuard:
    def _analyzer_with_tables(self, tmp_path, left, right):
        analyzer = _analyzer("t4-expand", workspace=tmp_path / "w")
        analyzer.store_dataframe("l", left)
        analyzer.store_dataframe("r", right)
        return analyzer

    def test_reject_message_column_count_with_columns(self, tmp_path, monkeypatch):
        """指定列后结果列数 = 左读取列 + 右读取列 -（同名键减 1），文案正确。"""
        left = pd.DataFrame({"k": [1, 2, 3], "a": [1, 2, 3], "b": [1, 2, 3]})
        right = pd.DataFrame({"k": [1, 2, 3], "x": [1, 2, 3], "y": [1, 2, 3]})
        analyzer = self._analyzer_with_tables(tmp_path, left, right)
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 2)
        # 同名键：2 + 2 - 1 = 3 列
        with pytest.raises(ValueError) as ei:
            analyzer.merge("l", "r", "k", "k", how="inner",
                           left_columns=["a"], right_columns=["x"])
        assert "× 3 列" in str(ei.value)
        # 不指定列：3 + 3 - 1 = 5 列
        with pytest.raises(ValueError) as ei2:
            analyzer.merge("l", "r", "k", "k", how="inner")
        assert "× 5 列" in str(ei2.value)
        # 不同名键：不减 1 → 2 + 2 = 4 列
        left2 = left.rename(columns={"k": "lk"})
        right2 = right.rename(columns={"k": "rk"})
        analyzer2 = self._analyzer_with_tables(tmp_path, left2, right2)
        with pytest.raises(ValueError) as ei3:
            analyzer2.merge("l", "r", "lk", "rk", how="inner",
                            left_columns=["a"], right_columns=["x"])
        assert "× 4 列" in str(ei3.value)

    @pytest.mark.parametrize("how", ["left", "inner", "right", "outer"])
    def test_estimate_exact_for_mixed_numeric_and_int64_keys(self, tmp_path, how):
        """int 与 float 混合键、可空整数键：预检行数与实际关联行数逐例相等。"""
        left = pd.DataFrame({"k": pd.Series([1, 1, 2, 3], dtype="int64"), "lv": [1, 2, 3, 4]})
        right = pd.DataFrame({"k": pd.Series([1.0, 2.0, 2.0, 9.5], dtype="float64"),
                              "rv": [10, 20, 21, 30]})
        analyzer = self._analyzer_with_tables(tmp_path, left, right)
        result = analyzer.merge("l", "r", "k", "k", how=how)
        est, _, _ = da_mod._estimate_merge_rows(left["k"], right["k"], how)
        assert est == len(result) == result.attrs["merge_info"]["result_rows"]

    @pytest.mark.parametrize("how", ["left", "inner", "right", "outer"])
    def test_estimate_exact_for_nullable_and_category_keys(self, tmp_path, how):
        left = pd.DataFrame({"k": pd.array([1, 1, None, 2], dtype="Int64"), "lv": [1, 2, 3, 4]})
        right = pd.DataFrame({"k": pd.array([1, 2, 2, None], dtype="Int64"),
                              "rv": [10, 20, 21, 30]})
        analyzer = self._analyzer_with_tables(tmp_path, left, right)
        result = analyzer.merge("l", "r", "k", "k", how=how)
        est, _, _ = da_mod._estimate_merge_rows(left["k"], right["k"], how)
        assert est == len(result)
        # category 键（左右 categories 集合不同）
        lc = pd.Categorical.from_codes([0, 0, 1, 2], categories=["a", "b", "c", "z"])
        rc = pd.Categorical.from_codes([0, 1, 1, 2], categories=["a", "b", "c"])
        analyzer2 = self._analyzer_with_tables(
            tmp_path,
            pd.DataFrame({"k": lc, "lv": [1, 2, 3, 4]}),
            pd.DataFrame({"k": rc, "rv": [10, 20, 21, 30]}))
        result2 = analyzer2.merge("l", "r", "k", "k", how=how)
        est2, _, _ = da_mod._estimate_merge_rows(
            pd.Series(lc), pd.Series(rc), how)
        assert est2 == len(result2)

    def test_rejected_does_not_read_other_columns(self, tmp_path, monkeypatch):
        """膨胀被拒时只读键列（不读指定列与其他列）。"""
        left = pd.DataFrame({"k": [1, 2, 3], "a": [1, 2, 3], "b": [1, 2, 3]})
        right = pd.DataFrame({"k": [1, 2, 3], "x": [1, 2, 3]})
        analyzer = self._analyzer_with_tables(tmp_path, left, right)
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 2)
        reads = []
        real = analyzer._resolve_source

        def spy(ref, columns=None):
            reads.append((ref, tuple(columns or ())))
            return real(ref, columns=columns)

        monkeypatch.setattr(analyzer, "_resolve_source", spy)
        with pytest.raises(ValueError):
            analyzer.merge("l", "r", "k", "k", how="inner",
                           left_columns=["a"], right_columns=["x"])
        assert reads == [("l", ("k",)), ("r", ("k",))]


class TestMergeReceiptBoundary:
    def _merge_with(self, tmp_path, left_vals, right_vals, how):
        analyzer = _analyzer("t4-hint", workspace=tmp_path / "w")
        analyzer.store_dataframe("l", pd.DataFrame({"k": left_vals, "lv": range(len(left_vals))}))
        analyzer.store_dataframe("r", pd.DataFrame({"k": right_vals, "rv": range(len(right_vals))}))
        return analyzer, analyzer.merge("l", "r", "k", "k", how=how)

    def _agent(self, analyzer):
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        gateway = MagicMock()
        gateway.get_model_name = MagicMock(return_value="m")
        gateway.get_provider_name = MagicMock(return_value="p")
        return AnalysisAgent(gateway, analyzer, "t4-hint-agent", tables_metadata=[])

    def test_hint_exactly_half_no_hint(self, tmp_path):
        """未匹配占比恰好一半：不提示（过半才提示）。"""
        analyzer, result = self._merge_with(tmp_path, ["a", "b", "c", "d"], ["a", "b"], "left")
        out = self._agent(analyzer)._handle_data_method(
            "merge", "j", result, {"left_ref": "l", "right_ref": "r", "how": "left"})
        assert out["merge_info"]["left_unmatched"] == 2
        assert out["merge_info"]["left_rows"] == 4
        assert "请检查关联键" not in out["hint"]

    def test_hint_just_over_half_hint_appended(self, tmp_path):
        analyzer, result = self._merge_with(tmp_path, ["a", "b", "c", "d", "e"], ["a"], "left")
        out = self._agent(analyzer)._handle_data_method(
            "merge", "j", result, {"left_ref": "l", "right_ref": "r", "how": "left"})
        assert out["merge_info"]["left_unmatched"] == 4
        assert out["hint"].startswith(
            "后续步骤可通过 output_var 'j' 或文件路径")
        assert "4/5" in out["hint"] and "请检查关联键与关联方式" in out["hint"]

    def test_zero_total_no_hint(self, tmp_path):
        analyzer, result = self._merge_with(tmp_path, [], [], "left")
        out = self._agent(analyzer)._handle_data_method(
            "merge", "j", result, {"left_ref": "l", "right_ref": "r", "how": "left"})
        assert "请检查关联键" not in out["hint"]

    def test_merge_info_six_numbers_independent(self, tmp_path):
        """merge_info 六个数与独立计算一致（重复键 + 单边键 + 空键）。"""
        left = pd.DataFrame({"k": ["a", "a", "b", None, "c"], "lv": [1, 2, 3, 4, 5]})
        right = pd.DataFrame({"k": [None, "a", "b", "b", "d"], "rv": [10, 11, 12, 13, 14]})
        analyzer = _analyzer("t4-six", workspace=tmp_path / "w")
        analyzer.store_dataframe("l", left)
        analyzer.store_dataframe("r", right)
        for how in ["left", "inner", "right", "outer"]:
            result = analyzer.merge("l", "r", "k", "k", how=how)
            info = result.attrs["merge_info"]
            lc = left["k"].dropna().value_counts()
            rc = right["k"].dropna().value_counts()
            paired = int((lc * rc.reindex(lc.index).fillna(0)).sum())
            lm = int(lc[lc.index.isin(rc.index)].sum())
            rm = int(rc[rc.index.isin(lc.index)].sum())
            assert info["left_rows"] == 5 and info["right_rows"] == 5
            assert info["left_matched"] == lm and info["right_matched"] == rm
            assert info["left_unmatched"] == 5 - lm
            assert info["right_unmatched"] == 5 - rm
            assert info["result_rows"] == len(result)
            # 与数据库语义的独立预期一致（右表 5 行含 1 行空键）
            if how == "inner":
                assert len(result) == paired
            elif how == "left":
                assert len(result) == 5 - lm + paired
            elif how == "right":
                assert len(result) == (5 - 1) - rm + paired + 1  # 右表空键行放回
            else:
                assert len(result) == (5 - lm) + paired + ((5 - 1) - rm) + 1


class TestMergeBigTableGate:
    @pytest.mark.asyncio
    async def test_precheck_and_merge_inside_big_table_lock(self, tmp_path, monkeypatch):
        """引用超过 1 万行的数据源时，merge 的键列预检与关联都在大表锁内执行。"""
        big = pd.DataFrame({"k": np.arange(10_001), "v": np.arange(10_001)})
        analyzer = _analyzer("t4-gate", workspace=tmp_path / "w")
        analyzer.store_dataframe("bl", big)
        analyzer.store_dataframe("br", big)
        assert analyzer.source_rows("bl") > 10_000

        held = [False]
        entered = []

        @contextmanager
        def recording_slot(timeout=None):
            entered.append("enter")
            held[0] = True
            try:
                yield
            finally:
                held[0] = False
                entered.append("exit")

        monkeypatch.setattr(da_mod, "big_table_slot", recording_slot)
        reads = []
        real = analyzer._resolve_source

        def spy(ref, columns=None):
            reads.append((ref, tuple(columns or ()), held[0]))
            return real(ref, columns=columns)

        monkeypatch.setattr(analyzer, "_resolve_source", spy)

        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        gateway = MagicMock()
        gateway.get_model_name = MagicMock(return_value="m")
        gateway.get_provider_name = MagicMock(return_value="p")
        agent = AnalysisAgent(gateway, analyzer, "t4-gate-agent", tables_metadata=[])
        out = await agent._dispatch_tool(
            "merge", {"left_ref": "bl", "right_ref": "br", "left_on": "k",
                      "right_on": "k", "how": "inner",
                      "left_columns": ["v"], "right_columns": ["v"],
                      "output_var": "j"}, 1)
        assert out["success"] is True, out
        assert entered == ["enter", "exit"]          # 全程只进一次锁、已退出
        # 四次读取（左右键列 + 左右数据列）都发生在锁内
        assert len(reads) == 4 and all(r[2] for r in reads), reads

    @pytest.mark.asyncio
    async def test_small_tables_take_no_lock(self, tmp_path, monkeypatch):
        big = pd.DataFrame({"k": [1, 2], "v": [1, 2]})
        analyzer = _analyzer("t4-gate2", workspace=tmp_path / "w")
        analyzer.store_dataframe("sl", big)
        analyzer.store_dataframe("sr", big)
        calls = []

        @contextmanager
        def refusing_slot(timeout=None):
            calls.append("enter")
            yield

        monkeypatch.setattr(da_mod, "big_table_slot", refusing_slot)
        from src.tools.data_analysis.analysis_agent import AnalysisAgent
        gateway = MagicMock()
        gateway.get_model_name = MagicMock(return_value="m")
        gateway.get_provider_name = MagicMock(return_value="p")
        agent = AnalysisAgent(gateway, analyzer, "t4-gate2-agent", tables_metadata=[])
        out = await agent._dispatch_tool(
            "merge", {"left_ref": "sl", "right_ref": "sr", "left_on": "k",
                      "right_on": "k", "how": "inner", "output_var": "j"}, 1)
        assert out["success"] is True
        assert calls == []  # 小表不加锁


# ==================== D 回执与提示词 ====================

def _mk_agent(analyzer):
    from src.tools.data_analysis.analysis_agent import AnalysisAgent
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="m")
    gateway.get_provider_name = MagicMock(return_value="p")
    return AnalysisAgent(gateway, analyzer, "t4-rc", tables_metadata=[])


class TestReceiptBoundaries:
    def test_large_note_threshold(self, tmp_path):
        """恰好 1 万行无 large_table_note；1 万零 1 行有。"""
        analyzer = _analyzer("t4-th", workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        for rows, expect in ((10_000, False), (10_001, True)):
            table_id = f"t{rows}"
            analyzer._table_rows[table_id] = rows
            analyzer._table_meta[table_id] = {"data_time": 1_765_400_000.0}
            result = {"row_count": rows}
            agent._apply_load_receipt(result, table_id)
            assert ("large_table_note" in result) is expect, rows

    def test_note_suppressed_when_truncated(self, tmp_path):
        analyzer = _analyzer("t4-th2", workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        analyzer._table_rows["tx"] = 20_000
        analyzer._table_meta["tx"] = {"data_time": 1_765_400_000.0,
                                      "data_scope": {"truncated": True}}
        result = {"row_count": 20_000}
        agent._apply_load_receipt(result, "tx")
        assert "large_table_note" not in result

    def test_row_count_semantics_now_actual(self, tmp_path):
        """row_count 口径改为实际加载行数：声明 2 万实际 5000 → 无大表说明；
        声明 100 实际 10001 → 有（声明值不再决定说明）。"""
        analyzer = _analyzer("t4-th3", workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        analyzer._table_rows["ta"] = 5_000
        analyzer._table_meta["ta"] = {"row_count": 20_000, "data_time": 1_765_400_000.0}
        result = {"row_count": 5_000}
        agent._apply_load_receipt(result, "ta")
        assert "large_table_note" not in result
        analyzer._table_rows["tb"] = 10_001
        analyzer._table_meta["tb"] = {"row_count": 100, "data_time": 1_765_400_000.0}
        result2 = {"row_count": 10_001}
        agent._apply_load_receipt(result2, "tb")
        assert "large_table_note" in result2

    def test_note_text_exact(self, tmp_path):
        analyzer = _analyzer("t4-th4", workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        analyzer._table_rows["tn"] = 12_345
        analyzer._table_meta["tn"] = {"data_time": 1_765_400_000.0}
        result = {"row_count": 12_345}
        agent._apply_load_receipt(result, "tn")
        assert result["large_table_note"] == (
            f"该表共 12345 行。不要用 query 取整表明细；"
            "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成，"
            "不要先 query 过滤再聚合；query 的 limit 是明细行数上限，"
            "aggregate 的 limit 是返回的分组数上限；"
            "merge 关联时用 left_columns/right_columns 只带需要的列")

    def test_cache_note_text_and_fields(self, tmp_path):
        from datetime import datetime
        analyzer = _analyzer("t4-th5", workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        analyzer._table_rows["tc"] = 12_000
        analyzer._table_meta["tc"] = {"data_time": 1_765_400_000.0, "data_from_cache": True}
        result = {"row_count": 12_000}
        agent._apply_load_receipt(result, "tc")
        expected_time = datetime.fromtimestamp(1_765_400_000.0).strftime("%Y-%m-%d %H:%M:%S")
        assert result["data_from_cache"] is True
        assert result["data_time"] == expected_time
        assert result["data_note"] == (
            f"数据取自缓存快照，取数时间 {expected_time}，回答中请注明数据截至该时间")
        assert "large_table_note" in result


class TestStoreBoundary:
    COLS = 40  # 500_000 行 × 40 列 = 2000 万个值

    def _frame(self, rows):
        return pd.DataFrame({f"c{i}": np.arange(rows, dtype="int64")
                             for i in range(self.COLS)})

    def test_exactly_limit_still_writes_csv(self, tmp_path):
        analyzer = _analyzer("t4-store", tenant=OWNER, workspace=tmp_path / "w")
        rows = 20_000_000 // self.COLS  # 恰好 2000 万
        path = analyzer._store("ok", self._frame(rows))
        assert path is not None and os.path.isfile(path)
        assert analyzer._artifact_paths["ok"] == path

    def test_one_cell_over_skips_csv_and_registration(self, tmp_path):
        analyzer = _analyzer("t4-store2", tenant=OWNER, workspace=tmp_path / "w")
        # 先登记一个同名变量的产物，验证超限时被清掉
        small = analyzer._store("big", pd.DataFrame({"a": [1]}))
        assert small is not None
        rows = 20_000_000 // self.COLS + 1  # 多 1 个值
        path = analyzer._store("big", self._frame(rows))
        assert path is None
        assert "big" not in analyzer._artifact_paths
        # 状态文件仍在（本次分析内可继续引用）
        assert "big" in analyzer._variables
        assert len(analyzer._read_state(analyzer._variables["big"])) == rows

    def test_tool_result_file_path_none_and_hint(self, tmp_path):
        analyzer = _analyzer("t4-store3", tenant=OWNER, workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        rows = 20_000_000 // self.COLS + 1
        out = agent._handle_data_method("query", "big", self._frame(rows), {"source": "x"})
        assert out["file_path"] is None
        assert out["hint"] == ("后续步骤可通过 output_var 'big' 引用此数据"
                               "（结果过大，未产出可复用的 CSV 文件）")
        # 不登记可复用产物：load_output 无法复用
        assert all(a["output_var"] != "big" for a in agent._session_artifacts())
        reused = agent._handle_load_output("big")
        assert reused.get("success") is not True

    def test_within_threshold_hint_unchanged(self, tmp_path):
        analyzer = _analyzer("t4-store4", tenant=OWNER, workspace=tmp_path / "w")
        agent = _mk_agent(analyzer)
        out = agent._handle_data_method("query", "small", pd.DataFrame({"a": [1, 2]}), {})
        assert out["file_path"] == analyzer._artifact_paths["small"]
        assert out["hint"] == (
            f"后续步骤可通过 output_var 'small' 或文件路径 '{out['file_path']}' 引用此数据")


class TestSampleHintBoundary:
    def test_hint_threshold(self, tmp_path):
        for rows, expect_big in ((10_000, False), (10_001, True)):
            analyzer = _analyzer(f"t4-sh{rows}", workspace=tmp_path / f"w{rows}")
            analyzer.store_dataframe("t", pd.DataFrame({"a": np.arange(rows)}))
            out = analyzer.describe("t")
            if expect_big:
                assert out["sample_hint"] == (
                    "以上为前 3 行样本数据，总行数见 row_count。这是大表，不要用 query 取整表明细；"
                    "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成；"
                    "query 的 limit 是明细行数上限，aggregate 的 limit 是返回的分组数上限")
            else:
                assert out["sample_hint"] == (
                    "以上为前 3 行样本数据，总行数见 row_count。"
                    "query/filter 时请确保 limit >= row_count")


class TestPromptAndSchema:
    def test_limit_rules_scoped_in_both_places(self):
        from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT
        # 两处 limit 规则都限定为不超过 1 万行（带限定的整句保留，不带限定的旧句消失）
        assert ANALYSIS_SYSTEM_PROMPT.count("row_count 不超过 1 万") >= 2
        assert "总行数。后续 query/aggregate 的 limit 参数必须 >= row_count" not in ANALYSIS_SYSTEM_PROMPT
        assert "⚠️ query 的 limit 参数必须 >= describe 返回的 row_count，否则会截断数据。" \
            not in ANALYSIS_SYSTEM_PROMPT
        # 限定后的新句在
        assert "row_count 不超过 1 万的表，后续 query/aggregate 的 limit 参数必须 >= row_count" \
            in ANALYSIS_SYSTEM_PROMPT
        assert "row_count 不超过 1 万的表，query 的 limit 参数必须 >= describe 返回的 row_count" \
            in ANALYSIS_SYSTEM_PROMPT

    def test_two_new_principles_present(self):
        from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT
        assert "超过 1 万行的大表：不要用 query 取整表明细" in ANALYSIS_SYSTEM_PROMPT
        assert "条件统计用 aggregate 的 filters 一步完成" in ANALYSIS_SYSTEM_PROMPT
        assert "merge 关联时用 left_columns/right_columns 只带需要的列" in ANALYSIS_SYSTEM_PROMPT
        assert "data_from_cache=true" in ANALYSIS_SYSTEM_PROMPT
        assert "不得表述为实时数据" in ANALYSIS_SYSTEM_PROMPT

    def test_mode_b_example_uses_column_selection(self):
        from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT
        assert "大表关联时必须带 left_columns/right_columns" in ANALYSIS_SYSTEM_PROMPT
        assert 'left_columns=["order_no","amount"]' in ANALYSIS_SYSTEM_PROMPT

    def test_merge_schema_new_params(self):
        from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_TOOLS
        merge = next(t for t in ANALYSIS_TOOLS if t["function"]["name"] == "merge")
        props = merge["function"]["parameters"]["properties"]
        for name in ("left_columns", "right_columns"):
            assert props[name]["type"] == "array"
            assert props[name]["items"] == {"type": "string"}
        assert "500 万行或 2000 万个值" in merge["function"]["description"]

    def test_describe_rule_mentions_large_tables(self):
        from src.tools.data_analysis.analysis_tools_schema import ANALYSIS_SYSTEM_PROMPT
        assert "超过 1 万行的大表按执行原则第 10 条处理" in ANALYSIS_SYSTEM_PROMPT
