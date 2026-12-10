"""数据分析 - 表快照缓存（设计 §5.7 短时快照缓存）。

同一张全量精确取回的大表在有效期内只读一次源库：加载并清洗后发布为 parquet
快照，有效期内再次加载直接把快照硬链接进本次分析的状态目录，不连源库、不清洗。

本模块只管快照文件（查找 / 发布 / 淘汰），不碰数据库：
- 键是连接器 ID + 物理表名，文件名为键的 SHA-256 前 32 位十六进制，物理表名
  不进文件名（键含列清单需要每次连库反射列才能算键，命中省不掉连库，放弃）。
- 元信息 JSON 记录格式版本、键、取数时间（epoch 秒）、行数、列名与列质量，
  不得出现任何连接配置（主机 / 账号 / 口令）。
- 写入一律先写临时文件再改名，元信息后写：没有元信息的 parquet 按残留清理。
- 淘汰与发布、命中并发时文件已被别人删掉，静默跳过；缓存是尽力而为，任何
  失败都不让加载失败。
"""

import hashlib
import json
import os
import time
from typing import Any, Dict, List, Optional
from uuid import uuid4

from loguru import logger

from src.core.storage import get_tenant_storage_dir, get_tenants_storage_root

# 元信息格式版本：结构变化时递增，不认识的版本按未命中 / 残留处理
SNAPSHOT_META_VERSION = 1
_SNAPSHOT_DIR_NAME = "table_snapshots"


class TableSnapshotCache:
    """库表短时快照缓存（纯文件操作，不连源库）。"""

    @staticmethod
    def _digest(connector_id: str, table_name: str) -> str:
        """缓存键（连接器 ID + 物理表名）的文件名摘要：SHA-256 前 32 位十六进制。"""
        raw = f"{connector_id}\n{table_name}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:32]

    @staticmethod
    def _cache_dir(owner_tenant_id: str) -> str:
        """快照目录：连接器归属租户 temp 下的 table_snapshots/。"""
        return os.path.join(
            get_tenant_storage_dir(owner_tenant_id, "temp"), _SNAPSHOT_DIR_NAME)

    @staticmethod
    def _paths(owner_tenant_id: str, connector_id: str, table_name: str) -> Dict[str, str]:
        cache_dir = TableSnapshotCache._cache_dir(owner_tenant_id)
        digest = TableSnapshotCache._digest(connector_id, table_name)
        return {
            "dir": cache_dir,
            "parquet": os.path.join(cache_dir, f"{digest}.parquet"),
            "meta": os.path.join(cache_dir, f"{digest}.json"),
        }

    @staticmethod
    def lookup(owner_tenant_id: str, connector_id: str, table_name: str,
               ttl_seconds: float) -> Optional[Dict[str, Any]]:
        """查找有效快照。命中返回 {"parquet": 路径, "meta": 元信息}，否则 None。

        命中条件：元信息读得到、connector_id 与物理表名都相等、当前时间减
        data_time 不超过有效期、parquet 文件存在。元信息损坏视为未命中。
        """
        try:
            paths = TableSnapshotCache._paths(owner_tenant_id, connector_id, table_name)
            with open(paths["meta"], "r", encoding="utf-8") as f:
                meta = json.load(f)
            if not isinstance(meta, dict):
                return None
            # 滚动升级期间新旧版本容器共用 storage：不认识的元信息结构按未命中处理，
            # 不把它当 v1 读取（缺字段会取到 rows=0、列质量丢失）
            if meta.get("version") != SNAPSHOT_META_VERSION:
                return None
            if meta.get("connector_id") != str(connector_id):
                return None
            if meta.get("table_name") != table_name:
                return None
            data_time = meta.get("data_time")
            if not isinstance(data_time, (int, float)) or isinstance(data_time, bool):
                return None
            if time.time() - float(data_time) > ttl_seconds:
                return None
            if not os.path.isfile(paths["parquet"]):
                return None
            return {"parquet": paths["parquet"], "meta": meta}
        except (OSError, ValueError):
            # 元信息缺失 / 损坏 / 目录不可读：一律按未命中处理
            return None
        except Exception as e:  # noqa: BLE001 缓存尽力而为，不让加载失败
            logger.warning(f"[TableSnapshotCache] 快照查找异常（按未命中处理）: {e}")
            return None

    @staticmethod
    def publish(owner_tenant_id: str, connector_id: str, table_name: str,
                frame, column_quality: Dict[str, Any], data_time: float) -> Optional[Dict[str, Any]]:
        """发布快照（§5.7）：parquet 与元信息都先写临时文件再改名，元信息后改名。

        多个 runner worker 容器共用同一宿主机 storage 目录、进程间没有共同的锁，
        同一张表可能被并发发布同一个键：临时文件名每次发布唯一（仍以 .tmp 结尾，
        沿用残留清理规则），并发下各写各的临时文件，最终改名后恰好是其中一方的
        完整内容。改名顺序为先写好两份临时文件、再改名 parquet、最后改名元信息——
        「有 parquet、没有元信息」的窗口只有一次改名，不会把刚发布的快照当残留
        删掉。任何一步失败删掉本次产生的临时文件并返回 None（调用方退回现状写
        状态目录），不抛异常。发布成功后执行一次全租户淘汰（过期 / 残留 / 容量）。
        无 pyarrow 或混合类型列写 parquet 失败的表不进缓存。
        """
        paths = TableSnapshotCache._paths(owner_tenant_id, connector_id, table_name)
        parquet_tmp = f"{paths['parquet']}.{uuid4().hex}.tmp"
        meta_tmp = f"{paths['meta']}.{uuid4().hex}.tmp"
        try:
            os.makedirs(paths["dir"], exist_ok=True)
            frame.to_parquet(parquet_tmp, index=False)
            meta = {
                "version": SNAPSHOT_META_VERSION,
                "connector_id": str(connector_id),
                "table_name": table_name,
                "data_time": float(data_time),
                "rows": int(len(frame)),
                "columns": [str(c) for c in frame.columns],
                "column_quality": column_quality or {},
            }
            with open(meta_tmp, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            os.replace(parquet_tmp, paths["parquet"])
            os.replace(meta_tmp, paths["meta"])
        except Exception as e:  # noqa: BLE001 缓存尽力而为，不让加载失败
            logger.warning(f"[TableSnapshotCache] 快照发布失败（按未发布处理）: {e}")
            for tmp in (parquet_tmp, meta_tmp):
                try:
                    os.remove(tmp)  # 本次产生的临时文件即刻清理，不等残留清理
                except OSError:
                    pass  # 已被并发方或其他流程删掉
            return None
        try:
            TableSnapshotCache.evict()
        except Exception as e:  # noqa: BLE001 淘汰失败不影响发布
            logger.warning(f"[TableSnapshotCache] 发布后淘汰失败（跳过本轮）: {e}")
        return {"parquet": paths["parquet"], "meta": meta}

    @staticmethod
    def evict(ttl_seconds: Optional[float] = None, max_bytes: Optional[int] = None) -> None:
        """全租户淘汰（§5.7，每次发布后执行一次）。

        删除所有租户快照目录里的过期条目、缺元信息或缺 parquet 的残留、超过
        有效期仍留下的 *.tmp；然后 parquet 总大小超过上限时按 data_time 从旧到
        新删到不超过为止。并发下文件已被别人删掉时静默跳过。
        """
        if ttl_seconds is None or max_bytes is None:
            from src.config.settings import settings
            ttl_seconds = settings.data_analysis.snapshot_ttl_seconds if ttl_seconds is None \
                else ttl_seconds
            max_bytes = int(settings.data_analysis.snapshot_cache_max_gb) * (1 << 30) \
                if max_bytes is None else max_bytes
        now = time.time()
        kept: List[Dict[str, Any]] = []
        for tenant_id in TableSnapshotCache._tenant_ids():
            for entry in TableSnapshotCache._sweep_tenant(tenant_id, ttl_seconds, now):
                entry["tenant"] = tenant_id
                kept.append(entry)
        total = sum(entry["size"] for entry in kept)
        if total <= max_bytes:
            return
        kept.sort(key=lambda entry: entry["data_time"])
        for entry in kept:
            if total <= max_bytes:
                break
            TableSnapshotCache._remove_files(entry["parquet"], entry["meta"])
            total -= entry["size"]
            logger.info(f"[TableSnapshotCache] 容量淘汰快照 tenant={entry['tenant']} "
                        f"data_time={entry['data_time']:.0f}")

    @staticmethod
    def evict_tenant(owner_tenant_id: str, ttl_seconds: float) -> None:
        """单租户过期清理（§5.7，cleanup_tenant_temp 顺带调用）：只读小 JSON，
        不读 parquet，不做容量淘汰。目录不存在静默返回。"""
        TableSnapshotCache._sweep_tenant(owner_tenant_id, ttl_seconds, time.time())

    # ==================== 内部工具 ====================

    @staticmethod
    def _tenant_ids() -> List[str]:
        """租户存储根下的目录名列表（快照按连接器归属租户落盘）。"""
        try:
            return [name for name in os.listdir(get_tenants_storage_root())
                    if os.path.isdir(os.path.join(get_tenants_storage_root(), name))]
        except OSError:
            return []

    @staticmethod
    def _sweep_tenant(tenant_id: str, ttl_seconds: float, now: float) -> List[Dict[str, Any]]:
        """清理一个租户快照目录：过期条目、残缺条目、过期 tmp；返回保留条目。

        保留条目形如 {"parquet": 路径, "meta": 元信息路径, "data_time": 秒,
        "size": parquet 字节数}，供容量淘汰使用。
        """
        cache_dir = os.path.join(
            get_tenant_storage_dir(tenant_id, "temp"), _SNAPSHOT_DIR_NAME)
        try:
            names = os.listdir(cache_dir)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as e:
            logger.warning(f"[TableSnapshotCache] 快照目录列举失败（跳过）: {e}")
            return []

        parquet_by_digest: Dict[str, str] = {}
        meta_by_digest: Dict[str, str] = {}
        for name in names:
            path = os.path.join(cache_dir, name)
            if name.endswith(".tmp"):
                # 超过有效期仍留下的临时文件按残留清理（mtime 判定）
                try:
                    if now - os.path.getmtime(path) > ttl_seconds:
                        os.remove(path)
                except OSError:
                    pass  # 已被并发淘汰删除
                continue
            if name.endswith(".parquet"):
                parquet_by_digest[name[: -len(".parquet")]] = path
            elif name.endswith(".json"):
                meta_by_digest[name[: -len(".json")]] = path

        kept: List[Dict[str, Any]] = []
        for digest, parquet_path in parquet_by_digest.items():
            meta_path = meta_by_digest.pop(digest, None)
            meta = None
            if meta_path:
                try:
                    with open(meta_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                except (OSError, ValueError):
                    meta = None
            # 残留（缺元信息、元信息损坏或版本不认识——滚动升级期间另一版本容器
            # 写的结构）与过期条目删除；并发下已被删则跳过。删掉新版本容器写的
            # 快照没有副作用：对方重新读库并发布
            version_ok = isinstance(meta, dict) and meta.get("version") == SNAPSHOT_META_VERSION
            data_time = meta.get("data_time") if isinstance(meta, dict) else None
            expired = (not version_ok) or not isinstance(data_time, (int, float)) \
                or isinstance(data_time, bool) or now - float(data_time) > ttl_seconds
            if expired:
                TableSnapshotCache._remove_files(parquet_path, meta_path)
                continue
            try:
                size = os.path.getsize(parquet_path)
            except OSError:
                continue  # 已被并发淘汰删除
            kept.append({"parquet": parquet_path, "meta": meta_path,
                         "data_time": float(data_time), "size": size})
        # 只有元信息没有 parquet 的残留
        for meta_path in meta_by_digest.values():
            TableSnapshotCache._remove_files(None, meta_path)
        return kept

    @staticmethod
    def _remove_files(parquet_path: Optional[str], meta_path: Optional[str]) -> None:
        """删除快照文件；已被并发淘汰删除时静默跳过，其余失败只写日志。"""
        for path in (parquet_path, meta_path):
            if not path:
                continue
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as e:
                logger.warning(f"[TableSnapshotCache] 快照文件删除失败（跳过）: {e}")
