"""
DataAnalyzer — pandas/numpy 数据分析执行引擎

提供 query/aggregate/merge/append/pivot/calculate/compare/trend/to_table/to_chart
等分析方法，以及数据加载（load_table）和变量管理（_resolve_source/_store）。
"""

import asyncio
import json
import math
import os
import shutil
import time
import uuid
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch
from matplotlib.ticker import FuncFormatter
import matplotlib.patheffects as pe
import numpy as np
import pandas as pd
from loguru import logger
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as _SATimeoutError

from src.services.data_analysis.database_source import get_connector_config, resolve_database_table_name
from src.services.data_analysis.db_connector import (
    LOCK_WAIT_SECONDS,
    DatabaseConnector,
    TableLoadResult,
    big_table_slot,
)
from src.services.data_analysis.table_snapshot_cache import TableSnapshotCache


def _safe_state_stem(name: str) -> str:
    """状态文件名安全化：var_name/table_id 来自 LLM/DB，限制为文件名安全字符。"""
    stem = re.sub(r"[^\w一-鿿-]+", "_", str(name or "var")).strip("_")
    return stem[:60] or "var"


# 建连阶段失败（连接类）的异常类型（设计 §5.5）：InterfaceError/OperationalError
# 涵盖连不上、连接超时与连接中断；TimeoutError 为连接池获取超时。其余
# （ProgrammingError、表不存在、权限不足等）归非连接类。分类靠异常类型，不匹配消息文本
_DB_CONNECTION_ERROR_TYPES = (InterfaceError, OperationalError, _SATimeoutError)

# 状态目录残留保留期（设计 §5.10）：analysis_vars_* 目录 1 天，产物 CSV 7 天
STATE_DIR_RETENTION_SECONDS = 24 * 3600
ARTIFACT_CSV_RETENTION_SECONDS = 7 * 24 * 3600

# 结果规模上限（设计 §5.8 / §5.9，代码常量不配置化）：关联结果行数、关联结果
# 与中间结果「行×列」的值个数上限
MERGE_RESULT_ROW_LIMIT = 5_000_000
BIG_RESULT_CELL_LIMIT = 20_000_000


def format_data_time(epoch_seconds) -> str:
    """取数时间展示格式（设计 §5.9）：YYYY-MM-DD HH:MM:SS。非法值返回空串。

    时间用墙上时钟（time.time()）：要展示给人，也要跨进程比较。"""
    try:
        if isinstance(epoch_seconds, (int, float)) and not isinstance(epoch_seconds, bool) \
                and epoch_seconds > 0:
            return datetime.fromtimestamp(float(epoch_seconds)).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        pass
    return ""


@dataclass
class _DatabaseLoadOutcome:
    """_load_database 工作线程的结果（设计 §5.7）。

    未命中：result 为 DatabaseConnector.load_table 的返回，data_time 是发起读库
    的时刻（epoch 秒），cache_key 为 (owner_tenant_id, connector_id, 物理表名)
    供加载清洗后发布快照。快照命中：snapshot_state_path 为已硬链接进状态目录
    的文件路径，snapshot_meta 为快照元信息（行数/列质量/取数时间）。
    """

    result: Optional[TableLoadResult] = None
    data_time: float = 0.0
    cache_key: Optional[tuple] = None
    snapshot_state_path: str = ""
    snapshot_meta: Optional[Dict] = None

    @property
    def snapshot_hit(self) -> bool:
        return bool(self.snapshot_state_path)


def _estimate_merge_rows(left_key: "pd.Series", right_key: "pd.Series",
                         how: str) -> tuple:
    """膨胀预检（设计 §5.8）：value_counts 精确计算关联结果行数。

    空键不参与匹配（与数据库一致）；键列含不可哈希值时 value_counts 抛错，
    与 pd.merge 同样抛错一致，不另加处理。返回 (结果行数, 左匹配行数, 右匹配行数)。
    """
    left_counts = left_key.dropna().value_counts()
    right_counts = right_key.dropna().value_counts()
    right_aligned = right_counts.reindex(left_counts.index).fillna(0)
    paired = int((left_counts * right_aligned).sum())
    left_matched = int(left_counts[left_counts.index.isin(right_counts.index)].sum())
    right_matched = int(right_counts[right_counts.index.isin(left_counts.index)].sum())
    n_left = int(len(left_key))
    n_right = int(len(right_key))
    n_right_null = int(right_key.isna().sum())
    if how == "inner":
        rows = paired
    elif how == "left":
        rows = n_left - left_matched + paired
    elif how == "right":
        rows = (n_right - n_right_null) - right_matched + paired + n_right_null
    else:  # outer
        rows = (n_left - left_matched) + (n_right - n_right_null) \
            - right_matched + paired + n_right_null
    return rows, left_matched, right_matched


class DatabaseTableLoadError(RuntimeError):
    """数据库表加载失败（设计 §5.5 整体失败信号）。

    connection_failure=True 表示建连阶段失败（连不上/连接超时）；False 表示表级
    失败（表被删除、无读取权限、连接器配置缺失等）。source_name 为连接器显示
    名称（取不到回退 database_name），仅当本次分析涉及多个数据库数据源时进入
    用户文案；table_name 由 load_table 补齐。detail 只进日志，绝不进用户文案
    （不得暴露主机/端口/账号/原始异常信息）。
    """

    def __init__(self, detail: str, *, connection_failure: bool,
                 source_name: str = "", table_name: str = ""):
        super().__init__(detail)
        self.detail = detail
        self.connection_failure = connection_failure
        self.source_name = source_name
        self.table_name = table_name

    def user_message(self, source_count: int = 1) -> str:
        """固定用户文案：单数据源连接失败不带名称，多数据源带连接器显示名称。"""
        if self.connection_failure:
            if source_count > 1 and self.source_name:
                return f"数据库无法连接（数据源：{self.source_name}），暂时无法分析"
            return "数据库无法连接，暂时无法分析"
        return f"数据表「{self.table_name or '未知'}」无法读取，暂时无法分析"


def database_source_count(metas) -> int:
    """本次分析涉及的数据库数据源数量（按 connector_id 去重）。

    供加载失败文案决定是否带数据源名称（设计 §5.5：仅多于一个时带）。"""
    connector_ids = set()
    for meta in metas or []:
        source = meta.get("source") or {}
        if source.get("type") == "database" and source.get("connector_id"):
            connector_ids.add(str(source["connector_id"]))
    return len(connector_ids)


# 中文字体配置
plt.rcParams["font.sans-serif"] = [
    "Noto Sans CJK SC",    # 容器环境（fonts-noto-cjk）
    "Microsoft YaHei",     # Windows
    "SimHei",              # Windows
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

# 过滤操作符白名单
FILTER_OP_WHITELIST = {
    "eq", "neq", "gt", "gte", "lt", "lte",
    "in", "not_in", "contains", "startswith", "endswith",
    "not_contains", "is", "is_not",
}

# 聚合函数白名单
AGG_FUNC_WHITELIST = {
    "sum", "mean", "count", "min", "max",
    "median", "std", "var", "nunique", "first", "last",
}

# 图表配色主题（4 套高端风格，默认 ft 财经风）
# 与白名单同构：模块级常量，简单可控。
# 每主题 10 色（前 3 色为原始主色，保持既有图表视觉不变；追加色延续主题风格，
# 同图并列可区分）。系列数超出色板时由 _series_colors 插值派生唯一色，
# 不再按色板长度取模循环——多渠道场景循环取色会导致系列同色、图例混淆。
CHART_THEMES = {
    "ft": {
        "name": "财经风",
        "palette": [
            "#990F3D", "#0F5499", "#4D8B31", "#0D7680", "#FF8833",
            "#FBBD26", "#7B4B9E", "#8C6D46", "#B2457E", "#737373",
        ],
        "bg": "#FFF1E5", "grid": "#E8D9C8", "text": "#33302E",
        "subtext": "#8C7B68", "label": "#33302E", "rounded": False,
    },
    "corporate": {
        "name": "商务深蓝",
        "palette": [
            "#1F3A5F", "#5B8FB9", "#C9A66B", "#74A089", "#A65D57",
            "#8A7CA8", "#0E7490", "#C1794F", "#8C9BA5", "#6B6B6B",
        ],
        "bg": "#FFFFFF", "grid": "#EAEEF3", "text": "#1F2D3D",
        "subtext": "#7F8C9A", "label": "#2C3E50", "rounded": False,
    },
    # morandi 为低饱和美学：追加色已按 CIE76 区分度重排（前 3 主色锚定不变），
    # 7 系列内最小色差约 ΔE 12；9+ 系列存在 ΔE≈9 的近色对，属风格固有限制
    "morandi": {
        "name": "莫兰迪",
        "palette": [
            "#6B7B8C", "#B5A28E", "#9CAE9B", "#9A8FA8", "#ADA86E",
            "#B08A93", "#978375", "#C9A9A6", "#8BA8A4", "#9B9B93",
        ],
        "bg": "#F7F5F2", "grid": "#E4DFD8", "text": "#4A4641",
        "subtext": "#8E8578", "label": "#4A4641", "rounded": True,
    },
    "dark": {
        "name": "深色科技",
        "palette": [
            "#22D3EE", "#F472B6", "#A78BFA", "#34D399", "#FBBF24",
            "#F87171", "#60A5FA", "#F97316", "#A3E635", "#94A3B8",
        ],
        "bg": "#0F1419", "grid": "#1E2730", "text": "#E6EDF3",
        "subtext": "#8B949E", "label": "#E6EDF3", "rounded": True,
    },
}
DEFAULT_CHART_THEME = "ft"


class DataAnalyzer:
    """pandas/numpy 数据分析执行引擎"""

    def __init__(
        self,
        session_id: str = None,
        tenant_id: str = "",
        allow_arbitrary_path_source: bool = False,
        workspace_dir: str = None,
    ):
        self.session_id = session_id or ""
        # 租户上下文（可能为空）：租户 temp 顺带清理的执行范围依据，无租户跳过
        self.tenant_id = tenant_id or ""
        # 产物按租户附件存储规范落盘：图表/导出表 -> report，中间聚合 CSV -> temp
        from src.core.storage import get_tenant_storage_dir
        _tid = tenant_id or "_anonymous"
        self.chart_output_dir = get_tenant_storage_dir(_tid, "report")
        self.data_output_dir = get_tenant_storage_dir(_tid, "temp")
        # 状态介导目录（2026-11-13 重工具服务化 §5.1 去内存驻留）：加载表/中间变量
        # 落 parquet（无 pyarrow 降级 CSV），_variables/_tables 只存路径映射——
        # 每次操作只读当前一张表进内存，用完释放。目录优先级：
        # 显式 workspace_dir > ToolExecutionContext.skill_workdir（runner workspace，
        # 随 workspace 生命周期清理，§5.5）> 租户 temp/analysis_vars 兜底（分析工具
        # 调用常态无 workspace 注入面，由既有 7 天 tmp 清理管辖；与最终产物 CSV
        # 不同子目录，清理归属不混淆）
        from src.tools.context import current_tool_execution_context
        _context = current_tool_execution_context()
        _workspace = (workspace_dir
                      or (getattr(_context, "skill_workdir", None) if _context else None))
        if _workspace:
            self.state_dir = os.path.join(str(_workspace), "analysis_vars")
        else:
            self.state_dir = os.path.join(self.data_output_dir, f"analysis_vars_{uuid.uuid4().hex[:8]}")
        os.makedirs(self.state_dir, exist_ok=True)
        # var_name/table_id -> 状态文件路径（非 DataFrame；§5.1 状态边界切口）
        self._variables: Dict[str, str] = {}
        self._artifact_paths: Dict[str, str] = {}
        self._tables: Dict[str, str] = {}
        self._table_meta: Dict[str, Dict] = {}
        self._table_rows: Dict[str, int] = {}
        # 变量行数（大表操作识别用，设计 §5.6）：_store/store_dataframe 落盘时记录
        self._var_rows: Dict[str, int] = {}
        # 任意文件路径 source 逃生开关：生产 analyze_data 路径必须为 False——
        # _resolve_source 的文件路径分支是未经注册表回查的读取面，LLM 可用任意
        # 路径绕过数据表名单。低层测试/内部离线计算可显式开启保持旧行为；
        # 已装入表/变量与授权加载入口 load_table 不受该开关影响。
        self.allow_arbitrary_path_source = allow_arbitrary_path_source

    # ==================== 数据加载 ====================

    async def load_table(self, metadata: dict) -> str:
        """
        根据 metadata 加载数据到状态文件（设计 §5.2：文件读取、清洗、落盘均在线程
        执行，事件循环线程只做编排——Runner 容器 1 核 + 看门狗 15 秒）。

        Args:
            metadata: 表元数据，包含 table_id/doc_id、source 等字段

        Returns:
            table_id 字符串
        """
        table_id = str(metadata.get("table_id", metadata.get("doc_id", "")))
        if not table_id:
            raise ValueError("metadata 中缺少 table_id 或 doc_id")

        source = metadata.get("source", {})
        source_type = source.get("type", "")
        table_stem = _safe_state_stem(table_id)
        df = None
        truncated = False
        db_data_time = 0.0
        db_cache_key = None

        if source_type == "excel":
            df = await asyncio.to_thread(self._load_excel, source)
        elif source_type == "database":
            try:
                loaded = await self._load_database(source, table_stem)
            except DatabaseTableLoadError as e:
                if not e.table_name:
                    e.table_name = metadata.get("table_name") or table_id
                raise
            if loaded.snapshot_hit:
                # 快照命中（§5.7）：不连源库、不清洗、不重写状态文件——行数与
                # 列质量取自快照元信息，data_time 为快照的取数时间
                snapshot_meta = loaded.snapshot_meta or {}
                self._tables[table_id] = loaded.snapshot_state_path
                self._table_rows[table_id] = int(snapshot_meta.get("rows") or 0)
                table_meta = dict(metadata)
                quality = snapshot_meta.get("column_quality") or {}
                if quality:
                    table_meta["column_quality"] = quality
                table_meta["data_time"] = snapshot_meta.get("data_time")
                table_meta["data_from_cache"] = True
                self._table_meta[table_id] = table_meta
                logger.info(f"[DataAnalyzer] 快照命中加载表 {table_id}: "
                            f"{self._table_rows[table_id]} 行（不连源库）")
                return table_id
            result = loaded.result
            db_data_time = loaded.data_time
            db_cache_key = loaded.cache_key
            df = result.frame
            truncated = result.truncated
            fallback_reason = result.fallback_reason
            if df is None:
                # database 分支的失败统一走 DatabaseTableLoadError（§5.5 整体失败），
                # 正常不应到这里；保留兜底归为非连接类表级失败
                raise DatabaseTableLoadError(
                    "数据库表加载失败", connection_failure=False,
                    table_name=metadata.get("table_name") or table_id,
                )
        else:
            # 尝试文件路径直接加载
            file_path = source.get("file_path", "")
            if file_path and os.path.exists(file_path):
                df = await asyncio.to_thread(self._load_from_path, file_path, source)

        if df is None:
            # 必须显式失败：否则调用方误以为加载成功，错误会延迟到 aggregate/query
            # 才以"数据源不存在"暴露，源头难以定位（见孤儿元数据事故）
            raise ValueError(
                f"加载数据表 {table_id} 失败：源数据不存在或无法读取，"
                f"请检查源文件/数据库连接器是否仍存在"
            )

        # 值级确定性清洗 + 状态介导落盘（均为阻塞操作，放线程执行；§5.2）。
        # 清洗（'10万'/'-'/杂空格日期等 -> 标准值）报告并入表元信息供分析 LLM 使用
        # （excel-upload-validation-design.md §7）。清洗失败退回原始 df 不阻断
        # （fail-open）。缺失标记置空同时消除混合列导致 parquet 写入 ArrowInvalid
        # 的隐患（2026-11-20 生产事故同因）。
        def _finalize() -> tuple:
            column_quality = {}
            try:
                from src.services.data_analysis.value_cleaner import clean_dataframe
                cleaned, column_quality = clean_dataframe(df)
            except Exception:
                logger.opt(exception=True).warning(f"[DataAnalyzer] 值清洗失败，使用原始数据 table={table_id}")
                cleaned, column_quality = df, {}
            # 状态介导落盘后立即释放内存（§5.1 去驻留：同时只有 1 张表在内存）。
            # 全量精确取回的大表先发布快照并硬链接进状态目录（§5.7），发布或
            # 硬链接任一步失败退回现状（_write_state），加载不因缓存失败
            row_count, column_count = len(cleaned), len(cleaned.columns)
            path = self._write_table_state(cleaned, table_stem, truncated,
                                           column_quality, db_data_time, db_cache_key)
            return column_quality, path, row_count, column_count

        column_quality, state_path, row_count, column_count = await asyncio.to_thread(_finalize)

        self._tables[table_id] = state_path
        self._table_rows[table_id] = row_count
        metadata = dict(metadata)
        if column_quality:
            metadata["column_quality"] = column_quality
        if source_type == "database":
            # 取数时间（epoch 秒）与缓存来源标记（§5.7/§5.9），供加载回执与关联回执
            metadata["data_time"] = db_data_time
            metadata["data_from_cache"] = False
        if truncated:
            # 大表退回取样必带退回原因（§5.1/§5.6）：说明文案按 reason 区分开头句
            metadata["data_scope"] = {"table_id": table_id, "table_name": metadata.get("table_name") or table_id,
                                      "loaded_rows": row_count, "truncated": True,
                                      "reason": fallback_reason}
        self._table_meta[table_id] = metadata
        logger.info(f"[DataAnalyzer] 加载表 {table_id}: {row_count} 行, {column_count} 列")
        return table_id

    def table_rows(self, table_id: str) -> int:
        """已加载表的行数（写盘时记录，不重读数据文件）。"""
        return self._table_rows.get(table_id, 0)

    def source_rows(self, source_ref: str) -> int:
        """数据源引用的行数（大表操作识别用，设计 §5.6）。

        原始表写盘时记录（_table_rows），变量在 _store/store_dataframe 落盘时
        记录（_var_rows）；未知引用返回 0（视为小表，不触发门禁）。
        """
        if source_ref in self._table_rows:
            return self._table_rows[source_ref]
        return self._var_rows.get(source_ref, 0)

    @contextmanager
    def big_table_guard(self, refs, timeout: int = None):
        """大表操作互斥（设计 §5.6）：引用的任一数据源超过 1 万行时持有进程内大表锁。

        等锁必须发生在工作线程内（调用方经 asyncio.to_thread 进入），且只包住
        分析方法本身，后续落盘/导出不在锁内；小表操作直接放行不加锁。
        """
        limit = DatabaseConnector.ANALYSIS_ROW_LIMIT
        if not any(self.source_rows(str(ref)) > limit for ref in refs):
            yield
            return
        with big_table_slot(timeout=LOCK_WAIT_SECONDS if timeout is None else timeout):
            yield

    # ==================== 状态介导（§5.1 去内存驻留） ====================

    @staticmethod
    def _state_engine() -> str:
        """状态文件格式：parquet（有 pyarrow）/ CSV（降级，dev 环境无 pyarrow 时）。"""
        try:
            import pyarrow  # noqa: F401
            return "parquet"
        except ImportError:
            return "csv"

    def _write_state(self, df: "pd.DataFrame", stem: str) -> str:
        """DataFrame 写状态文件（parquet 优先，写失败降级 CSV），返回路径；不保留内存引用。

        同名状态文件先删再写（§5.7）：它可能是先前快照命中留下的硬链接，直接
        覆盖会写穿到快照内容。
        """
        os.makedirs(self.state_dir, exist_ok=True)
        engine = self._state_engine()
        path = os.path.join(self.state_dir, f"{stem}.{engine}")
        if os.path.lexists(path):
            try:
                os.remove(path)
            except OSError as e:
                logger.warning(f"[DataAnalyzer] 旧状态文件删除失败（覆盖写入）: {e}")
        if engine == "parquet":
            try:
                df.to_parquet(path, index=False)
                return path
            except Exception as e:
                # 混合列（如数字 + “—”占位符，pd.read_excel 读成 object）pyarrow 无法
                # 推断统一列类型报 ArrowInvalid（2026-11-20 生产事故）。降级 CSV 保持
                # object 列原值落盘——与去内存驻留（07317bc3f）之前内存中 object 列的
                # 行为对齐；_read_state 按返回路径后缀自动选 read_csv，无需调用方感知
                logger.opt(exception=True).warning(
                    f"[DataAnalyzer] 状态 parquet 写入失败（列含混合类型），降级 CSV: {e}"
                )
                try:
                    os.remove(path)  # 清理 to_parquet 失败残留的半截文件
                except OSError:
                    pass
                path = os.path.join(self.state_dir, f"{stem}.csv")
        df.to_csv(path, index=False, encoding="utf-8-sig")
        return path

    def _write_table_state(self, cleaned: "pd.DataFrame", stem: str, truncated: bool,
                           column_quality: Dict[str, Any], data_time: float,
                           cache_key: Optional[tuple]) -> str:
        """库表状态落盘（设计 §5.7）：全量精确取回且行数超过 1 万的大表先发布
        快照，再把快照硬链接进状态目录登记；发布或硬链接任一步失败写日志后退回
        现状（_write_state 写状态目录）。缓存是尽力而为，不能让加载失败。"""
        if (not truncated and cache_key and data_time
                and len(cleaned) > DatabaseConnector.ANALYSIS_ROW_LIMIT):
            published = TableSnapshotCache.publish(
                cache_key[0], cache_key[1], cache_key[2],
                cleaned, column_quality, data_time)
            if published is not None:
                linked = self._materialize_snapshot(published["parquet"], stem)
                if linked is not None:
                    return linked
        return self._write_state(cleaned, stem)

    def _materialize_snapshot(self, snapshot_parquet: str, stem: str) -> Optional[str]:
        """把快照硬链接进本次分析的状态目录（§5.7），返回状态文件路径。

        目标已有同名文件先删再链接（可能是先前命中留下的链接）；硬链接失败
        （跨文件系统、文件系统不支持等 OSError）改为复制；两者都失败返回 None，
        调用方当作未命中。读取方只读不写，不经由这个链接改写快照内容。
        """
        os.makedirs(self.state_dir, exist_ok=True)
        target = os.path.join(self.state_dir, f"{stem}.parquet")
        try:
            if os.path.lexists(target):
                os.remove(target)
            try:
                os.link(snapshot_parquet, target)
            except OSError:
                shutil.copyfile(snapshot_parquet, target)
            return target
        except OSError as e:
            logger.warning(f"[DataAnalyzer] 快照硬链接进状态目录失败，按未命中处理: {e}")
            try:
                if os.path.lexists(target):
                    os.remove(target)  # 清理复制中断留下的半截文件
            except OSError:
                pass
            return None

    @staticmethod
    def _read_state(path: str, columns: Optional[List[str]] = None) -> "pd.DataFrame":
        """读状态文件（按列投影，设计 §5.4）；读取列保持状态文件原顺序。

        列子集读取的每列 dtype 与整表读取后再选列完全一致（parquet 按列存取，
        CSV 逐列推断），读取列不存在时由调用方先按 _source_columns 取交集。
        """
        if path.endswith(".parquet"):
            return pd.read_parquet(path, columns=columns)
        # utf-8-sig 与 _write_state 写入侧对称：剥离 BOM，否则首列名残留
        # ﻿ 前缀，后续按列名 merge/aggregate 报 KeyError 或静默丢列
        return pd.read_csv(path, encoding="utf-8-sig", usecols=columns)

    def _source_columns(self, source_ref: str) -> Optional[List[str]]:
        """状态文件全部列名（按文件原顺序，设计 §5.4）：parquet 读 schema，
        CSV 只读表头；引用不存在返回 None。

        供错误文案的「可用列」与列投影交集计算使用，不读取数据体。
        CSV 表头用标准解析器取第一条完整记录（设计 §5.13 P2-2）：表头单元格
        含换行时字段被引号包住，readline 只读到第一条物理行会取到半截列名。
        """
        path = self._variables.get(source_ref) or self._tables.get(source_ref)
        if path is None:
            return None
        if path.endswith(".parquet"):
            import pyarrow.parquet as pq
            return list(pq.read_schema(path).names)
        import csv as _csv
        # utf-8-sig 与 _write_state 写入侧对称：剥离 BOM，否则首列名残留
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            return next(_csv.reader(f), [])

    def _clip_columns(self, source_ref: str,
                      columns: Optional[List[str]]) -> Optional[List[str]]:
        """列投影与状态文件列取交集，按文件原顺序返回；None 表示读全部列。"""
        if columns is None:
            return None
        available = self._source_columns(source_ref)
        if available is None:
            return columns
        wanted = set(columns)
        return [c for c in available if c in wanted]

    def _read_columns_or_all(self, source_ref: str,
                             columns: Optional[List[str]]) -> Optional[List[str]]:
        """to_table 口径的列投影参数（设计 §5.4）：指定的列全部不存在时返回 None
        （读全部列，旧语义 valid_cols 为空不选列）；部分不存在静默丢弃。"""
        if not columns:
            return None
        available = self._source_columns(source_ref)
        if available is None:
            return columns
        wanted = set(columns)
        clipped = [c for c in available if c in wanted]
        return clipped or None

    def store_dataframe(self, var_name: str, df: "pd.DataFrame") -> str:
        """仅写工作状态（不写最终产物 CSV）：load_output 复用产物装入分析环境用——
        产物 CSV 已在 temp 登记在册，无需重复落最终产物（§5.5 目录双轨）。"""
        path = self._write_state(df, f"var_{_safe_state_stem(var_name)}")
        self._variables[var_name] = path
        self._var_rows[var_name] = len(df)
        return path

    def _load_excel(self, source: dict) -> Optional[pd.DataFrame]:
        """从 Excel/CSV 文件加载数据"""
        file_path = source.get("file_path", "")
        if not file_path:
            return None
        if not os.path.exists(file_path):
            logger.error(f"[DataAnalyzer] 文件不存在: {file_path}")
            return None
        return self._load_from_path(file_path, source)

    def _load_from_path(self, file_path: str, source: dict = None) -> Optional[pd.DataFrame]:
        """根据文件路径加载数据"""
        try:
            if file_path.endswith(".csv"):
                return pd.read_csv(file_path)
            else:
                sheet_name = (source or {}).get("sheet_name", 0)
                return pd.read_excel(file_path, sheet_name=sheet_name)
        except Exception as e:
            logger.opt(exception=True).error(f"[DataAnalyzer] 加载文件失败 {file_path}: {e}")
            return None

    async def _load_database(self, source: dict, state_stem: str) -> _DatabaseLoadOutcome:
        """从数据库加载数据（读取在线程执行）。

        连接器归属校验：source.owner_tenant_id（服务端回查时写入的文档来源租户
        内部字段）必须与连接器归属租户一致——跨租户共享表使用来源租户的连接器，
        而非调用租户；不一致或记录缺失显式报错，不得折叠成「源数据不存在」。

        短时快照缓存（设计 §5.7）：归属校验与物理表名解析之后才查缓存，命中时把
        快照硬链接进状态目录（不连源库、不清洗）；链接或复制失败（如快照刚好被
        淘汰）当作未命中照常读库。

        加载失败按连接类/非连接类抛出 DatabaseTableLoadError（设计 §5.5）：建连
        失败（InterfaceError/OperationalError/超时）为连接类，表不存在、权限不足
        等为非连接类；不再折叠成 (None, False) 静默失败，由调用方结束本次分析并
        返回固定文案。异常细节只进日志，不进用户文案。
        """
        connector_id = source.get("connector_id")
        owner_tenant_id = source.get("owner_tenant_id")

        if not connector_id:
            raise DatabaseTableLoadError("数据表缺少数据库连接器配置", connection_failure=False)
        if not owner_tenant_id:
            raise DatabaseTableLoadError("数据表缺少来源租户，已拒绝读取", connection_failure=False)

        # 连接器显示名称（取不到回退 database_name），供多数据源失败文案使用；
        # 线程内解析后经列表传回 except 分支
        source_name: List[str] = []

        def _load():
            config = get_connector_config(connector_id, owner_tenant_id)
            if not config:
                raise ValueError("连接器不存在或数据表来源租户与连接器归属租户不一致，已拒绝读取")
            source_name.append(config.get("name") or config.get("database_name") or "")
            table_name = resolve_database_table_name(source, config)
            if not table_name:
                raise ValueError("旧数据表缺少可确认的物理表名，请从数据库连接器重新选择原表导入")
            # 短时快照缓存（§5.7）：归属校验先于一切，命中路径也经过它
            from src.config.settings import settings
            snapshot = TableSnapshotCache.lookup(
                owner_tenant_id, str(connector_id), table_name,
                settings.data_analysis.snapshot_ttl_seconds)
            if snapshot is not None:
                state_path = self._materialize_snapshot(snapshot["parquet"], state_stem)
                if state_path is not None:
                    return _DatabaseLoadOutcome(snapshot_state_path=state_path,
                                                snapshot_meta=snapshot["meta"])
                # 硬链接与复制都失败（如快照刚好被淘汰）：当作未命中，照常读库
            # 连接器锁按连接器 ID 建键（设计 §5.6），配置里补上 ID 供锁键使用
            config = dict(config)
            config["connector_id"] = str(connector_id)
            # data_time 是发起读库的时刻（epoch 秒），命中与回执都按它展示
            data_time = time.time()
            result = DatabaseConnector().load_table(config, table_name)
            return _DatabaseLoadOutcome(result=result, data_time=data_time,
                                        cache_key=(owner_tenant_id, str(connector_id), table_name))

        try:
            return await asyncio.to_thread(_load)
        except DatabaseTableLoadError:
            raise
        except Exception as e:
            connection_failure = isinstance(e, _DB_CONNECTION_ERROR_TYPES)
            logger.opt(exception=True).error(
                f"[DataAnalyzer] 数据库表加载失败（连接类={connection_failure}）: {type(e).__name__}"
            )
            raise DatabaseTableLoadError(
                str(e) or type(e).__name__,
                connection_failure=connection_failure,
                source_name=source_name[0] if source_name else "",
            ) from e

    # ==================== 变量管理 ====================

    def _resolve_source(self, source_ref: str,
                        columns: Optional[List[str]] = None) -> Optional[pd.DataFrame]:
        """
        解析数据源引用，支持三种方式（按优先级）：
        1. 中间变量名（_variables，状态文件介导）
        2. 原始表 table_id（_tables，状态文件介导）
        3. 文件路径（仅 allow_arbitrary_path_source=True 时可用）

        columns 指定时按列投影读取（设计 §5.4 按列读取）：读取列取与状态文件
        列的交集、保持文件原顺序；错误文案的「可用列」一律用 _source_columns
        列数据源全部列。未指定时读全部列，行为与旧版一致。

        2026-11-13 重工具服务化 §5.1：状态不再驻留内存——变量/表均落
        parquet（降级 CSV）状态文件，本方法按需读入当前一张表；每次操作
        重新读盘，用完由调用方作用域释放。
        生产 analyze_data 构造的实例关闭优先级 3：任意路径读取是显式入参绕过面
        （LLM 可传文件路径读取未经名单校验的数据）；原始文件应通过已授权表的
        load_table 加载，历史产物经校验后的 load_output 装入。
        """
        if not source_ref:
            return None

        # 优先级 1: 中间变量（状态文件）
        if source_ref in self._variables:
            return self._read_state(self._variables[source_ref],
                                    self._clip_columns(source_ref, columns))

        # 优先级 2: 原始表（状态文件）
        if source_ref in self._tables:
            return self._read_state(self._tables[source_ref],
                                    self._clip_columns(source_ref, columns))

        # 优先级 3: 文件路径（逃生分支，生产路径禁用）
        if self.allow_arbitrary_path_source and os.path.exists(source_ref):
            try:
                if source_ref.endswith(".csv"):
                    df = pd.read_csv(source_ref)
                elif source_ref.endswith((".xlsx", ".xls")):
                    df = pd.read_excel(source_ref)
                else:
                    return None
                logger.info(f"[DataAnalyzer] 从文件加载: {source_ref}, {len(df)} 行")
                return df
            except Exception as e:
                logger.error(f"[DataAnalyzer] 文件加载失败 {source_ref}: {e}")
                return None

        return None

    def _store(self, var_name: str, df: pd.DataFrame) -> Optional[str]:
        """DataFrame 落盘介导（§5.1 去内存驻留 + §5.5 目录双轨）：
        - 工作状态写 parquet/CSV 到状态目录，var -> 路径映射（不驻留内存）；
        - 最终产物 CSV 维持 temp 现状（load_output 校验与 7 天清理口径不动）；
        - 禁止把两类产物混到同一目录（清理归属歧义）；
        - 行×列超过 2000 万个值的中间结果不产出 CSV 产物（§5.9）：只保留本次
          分析的状态文件，同时清掉同名变量先前登记的产物路径，返回 None。"""
        self._variables[var_name] = self._write_state(df, f"var_{_safe_state_stem(var_name)}")
        self._var_rows[var_name] = len(df)  # 大表操作识别（设计 §5.6）

        if len(df) * len(df.columns) > BIG_RESULT_CELL_LIMIT:
            self._artifact_paths.pop(var_name, None)
            logger.info(f"[DataAnalyzer] 变量 {var_name} 结果过大（{len(df)} 行 × "
                        f"{len(df.columns)} 列），不产出可复用 CSV 产物")
            return None

        os.makedirs(self.data_output_dir, exist_ok=True)
        file_path = os.path.join(self.data_output_dir, f"analysis_output_{uuid.uuid4().hex}.csv")
        df.to_csv(file_path, index=False, encoding="utf-8-sig")
        self._artifact_paths[var_name] = file_path
        logger.info(f"[DataAnalyzer] 存储变量 {var_name}: {len(df)} 行 -> {file_path}")
        return file_path

    # ==================== 清理（设计 §5.10） ====================

    def cleanup_state_dir(self) -> None:
        """删除本次分析的状态目录（分析结束后状态文件没有任何使用方）。

        两种布局下 self.state_dir 本身就是删除目标：skill_workdir 注入时是
        {workspace}/analysis_vars 子目录（workspace 其余内容不动）；兜底时是
        租户 temp/analysis_vars_{随机后缀} 整目录。失败只写日志，不影响返回。
        """
        try:
            shutil.rmtree(self.state_dir)
        except FileNotFoundError:
            pass  # 已被同容器其他执行体清理，容忍并发
        except Exception as e:
            logger.warning(f"[DataAnalyzer] 状态目录清理失败（不影响结果）: {e}")

    def cleanup_tenant_temp(self) -> None:
        """顺带清理当前租户 temp 的过期残留（每次开始分析时调用，线程内执行）。

        - 修改时间超过 1 天的 analysis_vars_* 目录（进程崩溃残留）；
        - 修改时间超过 7 天的 analysis_output_*.csv 中间产物；
        - 当前租户快照目录里的过期条目（§5.7，只读小 JSON，不读 parquet）。
        只处理当前租户目录；无租户上下文跳过。条目已被其他执行体删掉时静默跳过，
        单条清理失败只写日志，不阻断分析。
        """
        if not self.tenant_id:
            return
        now = time.time()
        try:
            names = os.listdir(self.data_output_dir)
        except FileNotFoundError:
            return
        except Exception as e:
            logger.warning(f"[DataAnalyzer] 租户 temp 清理列举失败（跳过本轮）: {e}")
            return
        for name in names:
            path = os.path.join(self.data_output_dir, name)
            try:
                age = now - os.path.getmtime(path)
            except OSError:
                continue  # 已被并发清理或不可读
            try:
                if (name.startswith("analysis_vars_") and os.path.isdir(path)
                        and age > STATE_DIR_RETENTION_SECONDS):
                    shutil.rmtree(path)
                elif (name.startswith("analysis_output_") and name.endswith(".csv")
                        and os.path.isfile(path) and age > ARTIFACT_CSV_RETENTION_SECONDS):
                    os.remove(path)
            except FileNotFoundError:
                continue  # 并发清理
            except Exception as e:
                logger.warning(f"[DataAnalyzer] 租户 temp 残留清理失败 {name}: {e}")
        # 快照目录的过期条目（table_snapshots 子目录不匹配上面两条规则，单独清理）
        try:
            from src.config.settings import settings
            TableSnapshotCache.evict_tenant(
                self.tenant_id, settings.data_analysis.snapshot_ttl_seconds)
        except Exception as e:
            logger.warning(f"[DataAnalyzer] 快照目录过期清理失败（跳过本轮）: {e}")

    # ==================== 过滤引擎 ====================

    def _apply_filters(self, df: pd.DataFrame, filters: List[dict]) -> pd.DataFrame:
        """应用过滤条件，使用操作符白名单"""
        if not filters:
            return df

        mask = pd.Series([True] * len(df), index=df.index)

        for f in filters:
            col = f.get("column", "")
            op = f.get("op", "")
            val = f.get("value")

            if col not in df.columns:
                raise ValueError(f"列不存在: {col}")
            if op not in FILTER_OP_WHITELIST:
                raise ValueError(f"不支持的操作符: {op}")

            try:
                if op == "eq":
                    mask &= (df[col] == val)
                elif op == "neq":
                    mask &= (df[col] != val)
                elif op == "gt":
                    mask &= (df[col] > val)
                elif op == "gte":
                    mask &= (df[col] >= val)
                elif op == "lt":
                    mask &= (df[col] < val)
                elif op == "lte":
                    mask &= (df[col] <= val)
                elif op == "in":
                    values = val if isinstance(val, list) else [val]
                    mask &= df[col].isin(values)
                elif op == "not_in":
                    values = val if isinstance(val, list) else [val]
                    mask &= ~df[col].isin(values)
                elif op == "contains":
                    mask &= df[col].astype(str).str.contains(str(val), na=False)
                elif op == "not_contains":
                    mask &= ~df[col].astype(str).str.contains(str(val), na=False)
                elif op == "startswith":
                    mask &= df[col].astype(str).str.startswith(str(val), na=False)
                elif op == "endswith":
                    mask &= df[col].astype(str).str.endswith(str(val), na=False)
                elif op == "is":
                    if val is None or (isinstance(val, str) and val.lower() == "null"):
                        mask &= df[col].isna()
                    else:
                        mask &= (df[col] == val)
                elif op == "is_not":
                    if val is None or (isinstance(val, str) and val.lower() == "null"):
                        mask &= df[col].notna()
                    else:
                        mask &= (df[col] != val)
            except Exception as e:
                raise ValueError(f"过滤条件执行失败 [{col} {op} {val}]: {e}")

        return df[mask]

    # ==================== 数据获取层 ====================

    def query(
        self,
        source: str,
        columns: Optional[List[str]] = None,
        filters: Optional[List[dict]] = None,
        sort_by: Optional[str] = None,
        sort_order: str = "asc",
        limit: int = 100,
    ) -> pd.DataFrame:
        """
        数据查询：过滤 + 列选择 + 排序 + limit。

        Args:
            source: 数据源引用（变量名 / table_id / 文件路径）
            columns: 返回列名列表，None 返回全部
            filters: 过滤条件列表，每项 {"column", "op", "value"}
            sort_by: 排序字段
            sort_order: "asc" | "desc"
            limit: 返回行数上限

        Returns:
            过滤后的 DataFrame
        """
        # 按列读取（设计 §5.4）：指定输出列时读「输出列 + 过滤列 + 排序列」；
        # 未指定输出列读全部列（结果要包含全部列，行为与旧版一致）
        if columns:
            wanted = [c for c in columns if c]
            wanted += [f.get("column") for f in (filters or []) if f.get("column")]
            if sort_by:
                wanted.append(sort_by)
            df = self._resolve_source(source, columns=wanted)
        else:
            df = self._resolve_source(source)
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        # 过滤（报错顺序与旧版一致：过滤错误先于输出列校验）
        df = self._apply_filters(df, filters or [])
        # 匹配行数（过滤后、截断前）：截断回执与数据范围用（设计 §5.12）
        matched = len(df)

        # 列选择（输出列全不存在报错；不存在的列静默丢弃）
        if columns:
            valid_cols = [c for c in columns if c in df.columns]
            if not valid_cols:
                raise ValueError(f"指定的列均不存在: {columns}")
            df = df[valid_cols]

        # 排序
        if sort_by:
            if sort_by not in df.columns:
                raise ValueError(f"排序列不存在: {sort_by}")
            ascending = sort_order.lower() != "desc"
            df = df.sort_values(by=sort_by, ascending=ascending)

        # limit
        df = df.head(limit).reset_index(drop=True)
        # 截断回执（设计 §5.12）：匹配行数超过返回行数时在 attrs 上带出，供
        # AnalysisAgent 写进工具回执与数据范围（默认 limit 静默截断是本次修复的根因）
        if len(df) < matched:
            df.attrs["query_truncation"] = {
                "matched_rows": int(matched),
                "returned_rows": int(len(df)),
                "limit": limit,
            }
        return df

    # ==================== 数据处理层 ====================

    def aggregate(
        self,
        source: str,
        group_by: List[str],
        aggregations: List[dict],
        sort_by: Optional[str] = None,
        sort_order: str = "desc",
        limit: int = 100,
        filters: Optional[List[dict]] = None,
    ) -> pd.DataFrame:
        """
        分组聚合：可选过滤 + groupby + agg + MultiIndex 展平。

        Args:
            source: 数据源引用
            group_by: 分组字段列表
            aggregations: 聚合操作列表，每项 {"column", "function", "alias"(可选)}
            sort_by: 排序字段
            sort_order: "asc" | "desc"
            limit: 返回的分组数上限（只截聚合结果，不限制参与聚合的明细行数）
            filters: 过滤条件列表，每项 {"column", "op", "value"}。先对完整输入
                数据过滤，再对全部匹配行分组聚合——条件统计（如已支付订单的
                分区域销售额）用一步完成，不必先 query 过滤再聚合
        """
        # 按列读取（设计 §5.4）：分组列、聚合列、过滤列、sort_by；sort_by 作用于聚合结果
        # 的列（分组列或别名），投影它不改变结果
        agg_columns = [agg.get("column", "") for agg in aggregations]
        wanted = [c for c in [*group_by, *agg_columns,
                              *[f.get("column") for f in (filters or []) if f.get("column")],
                              sort_by or ""] if c]
        df = self._resolve_source(source, columns=wanted or None)
        if df is None:
            raise ValueError(f"数据源不存在: {source}")
        # 错误文案的「可用列」是数据源全部列，不是投影后的列（设计 §5.4）
        available_columns = self._source_columns(source)
        if available_columns is None:
            available_columns = list(df.columns)

        # 空 group_by 校验：pandas 会抛出 "No group keys passed!"，对 LLM 不友好
        if not group_by:
            raise ValueError(
                f"group_by 不能为空，必须提供至少一个分组字段。可用列: {available_columns}"
            )

        # 校验 group_by 列，错误信息附带可用列名供 LLM 修正
        for col in group_by:
            if col not in df.columns:
                raise ValueError(f"分组列不存在: {col}。可用列: {available_columns}")

        # 构建聚合映射和别名
        agg_dict: Dict[str, list] = {}
        alias_map: Dict[tuple, str] = {}

        for agg in aggregations:
            col = agg.get("column", "")
            func = agg.get("function", "")
            alias = agg.get("alias", f"{col}_{func}")

            if col not in df.columns:
                raise ValueError(f"聚合列不存在: {col}。可用列: {available_columns}")
            if func not in AGG_FUNC_WHITELIST:
                raise ValueError(f"不支持的聚合函数: {func}，支持: {', '.join(sorted(AGG_FUNC_WHITELIST))}")

            if col not in agg_dict:
                agg_dict[col] = []
            agg_dict[col].append(func)
            alias_map[(col, func)] = alias

        # 条件聚合（设计 §5.12）：校验通过后先对完整输入数据过滤，全部匹配行
        # 参与聚合；报错与 query 的过滤一致（_apply_filters 原本文案）
        df = self._apply_filters(df, filters or [])

        # 执行聚合
        grouped = df.groupby(group_by, dropna=False).agg(agg_dict)

        # 展平 MultiIndex 列名
        grouped.columns = [
            alias_map.get((col, func), f"{col}_{func}")
            for col, func in grouped.columns
        ]
        result = grouped.reset_index()

        # 排序
        if sort_by:
            if sort_by in result.columns:
                ascending = sort_order.lower() != "desc"
                result = result.sort_values(by=sort_by, ascending=ascending)

        result = result.head(limit).reset_index(drop=True)
        return result

    def _merge_read_columns(self, source_ref: str, key_column: str,
                            extra_columns: Optional[List[str]]) -> Optional[List[str]]:
        """merge 的读取列（设计 §5.4/§5.8）：关联列 + 指定列。

        指定列不存在的静默丢弃（与 query、aggregate 的列投影一致），与关联列去重，
        读取列按状态文件原顺序。不传指定列时读全部列（None），行为不变。
        """
        if not extra_columns:
            return None
        wanted = [key_column, *[c for c in extra_columns if c]]
        return self._clip_columns(source_ref, wanted)

    def _source_data_time(self, source_ref: str) -> Optional[str]:
        """数据源直接引用已加载库表时的取数时间（展示格式）；其余引用返回 None。"""
        meta = self._table_meta.get(source_ref)
        if isinstance(meta, dict):
            formatted = format_data_time(meta.get("data_time"))
            return formatted or None
        return None

    def merge(
        self,
        left_ref: str,
        right_ref: str,
        left_on: str,
        right_on: str,
        how: str = "left",
        left_columns: Optional[List[str]] = None,
        right_columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        表关联：pd.merge（设计 §5.8 关联保护）。

        Args:
            left_ref: 左表引用
            right_ref: 右表引用
            left_on: 左表关联列
            right_on: 右表关联列
            how: "left" | "inner" | "outer" | "right"
            left_columns: 左表只读关联列加这些列；不存在的列静默丢弃，不传读全部列
            right_columns: 右表只读关联列加这些列；不存在的列静默丢弃，不传读全部列

        空键不参与关联（与数据库一致）：右表空键行先摘出，left/inner 不出现，
        right/outer 作为未匹配行放回（左表列补空）；左表空键行在 left/outer 里
        作为未匹配行保留。膨胀预检超过 500 万行或 2000 万个值时拒绝。

        Returns:
            关联结果；attrs["merge_info"] 带匹配情况与两表取数时间（直接引用
            已加载库表时才有）。
        """
        # 校验顺序与文案不变（§5.8）：列是否存在用 _source_columns 判断，不必先读整表；
        # 新增的膨胀拒绝排在这些之后
        left_available = self._source_columns(left_ref)
        if left_available is None and self.allow_arbitrary_path_source \
                and os.path.exists(left_ref):
            # 逃生开关的约定是低层直调保持旧行为（_resolve_source 注释）：文件路径
            # 来源没有 _source_columns 口径，经 _resolve_source 读出后取列（非生产分支）
            left_path_df = self._resolve_source(left_ref)
            left_available = list(left_path_df.columns) if left_path_df is not None else None
        if left_available is None:
            raise ValueError(f"左表不存在: {left_ref}")
        right_available = self._source_columns(right_ref)
        if right_available is None and self.allow_arbitrary_path_source \
                and os.path.exists(right_ref):
            right_path_df = self._resolve_source(right_ref)
            right_available = list(right_path_df.columns) if right_path_df is not None else None
        if right_available is None:
            raise ValueError(f"右表不存在: {right_ref}")
        if left_on not in left_available:
            raise ValueError(f"左表关联列不存在: {left_on}")
        if right_on not in right_available:
            raise ValueError(f"右表关联列不存在: {right_on}")
        if how not in ("left", "inner", "outer", "right"):
            raise ValueError(f"不支持的关联方式: {how}")

        left_read = self._merge_read_columns(left_ref, left_on, left_columns)
        right_read = self._merge_read_columns(right_ref, right_on, right_columns)

        # 膨胀预检（§5.8）：只读两边键列精确算结果行数，超限拒绝（不读其他列）
        left_key = self._resolve_source(left_ref, columns=[left_on])[left_on]
        right_key = self._resolve_source(right_ref, columns=[right_on])[right_on]
        estimate_rows, left_matched, right_matched = _estimate_merge_rows(
            left_key, right_key, how)
        # 结果列数：读取列数之和（None 表示读全部列），左右关联列同名时减 1
        left_read_count = len(left_read) if left_read is not None else len(left_available)
        right_read_count = len(right_read) if right_read is not None else len(right_available)
        result_cols = left_read_count + right_read_count - (1 if left_on == right_on else 0)
        if estimate_rows > MERGE_RESULT_ROW_LIMIT \
                or estimate_rows * result_cols > BIG_RESULT_CELL_LIMIT:
            raise ValueError(
                f"关联结果约 {estimate_rows} 行 × {result_cols} 列，超过上限"
                f"（500 万行或 2000 万个值）。请先聚合或筛选后再关联，"
                f"或用 left_columns/right_columns 只保留需要的列")

        left_df = self._resolve_source(left_ref, columns=left_read)
        right_df = self._resolve_source(right_ref, columns=right_read)

        # 空键不参与关联（§5.8）：右表空键行先摘出，pandas 对其余行的匹配与
        # 数据库一致；右表空键行在 right/outer 里作为未匹配行放回（左表列补空）
        right_null = right_df[right_df[right_on].isna()]
        if len(right_null):
            right_df = right_df[right_df[right_on].notna()]

        result = pd.merge(left_df, right_df, left_on=left_on, right_on=right_on, how=how)
        if how in ("right", "outer") and len(right_null):
            # 用「空的左表 + 右表空键行」做一次 how="right" 关联，得到与主结果
            # 列名对齐（重名列带 _x/_y 后缀）的未匹配行，再纵向拼接
            put_back = pd.merge(left_df.iloc[0:0], right_null,
                                left_on=left_on, right_on=right_on, how="right")
            result = pd.concat([result, put_back], ignore_index=True)
        result = result.reset_index(drop=True)

        # 关联回执（§5.8）：行数、匹配与未匹配行数、两表取数时间（直接引用
        # 已加载库表时才有，引用中间变量时不标）
        n_left = int(len(left_df))
        n_right = int(len(right_df)) + int(len(right_null))
        merge_info = {
            "left_rows": n_left,
            "right_rows": n_right,
            "result_rows": int(len(result)),
            "left_matched": left_matched,
            "left_unmatched": n_left - left_matched,
            "right_matched": right_matched,
            "right_unmatched": n_right - right_matched,
        }
        left_data_time = self._source_data_time(left_ref)
        right_data_time = self._source_data_time(right_ref)
        if left_data_time:
            merge_info["left_data_time"] = left_data_time
        if right_data_time:
            merge_info["right_data_time"] = right_data_time
        result.attrs["merge_info"] = merge_info
        return result

    def append(
        self,
        sources: List[str],
        label_columns: Optional[Dict[str, List[Any]]] = None,
    ) -> pd.DataFrame:
        """
        多表纵向堆叠（UNION ALL 语义）：pd.concat(ignore_index=True)。

        列取所有来源的并集，某表缺失的列补 NaN；不排序不去重，保持 sources 顺序。
        label_columns 可在一次调用中按来源顺序为每张表插入常量标签列（如国家、月份），
        供后续 aggregate 分组汇总——替代"逐表 calculate 打标签 + 逐对 merge"的低效拼法。

        Args:
            sources: 数据源引用列表（变量名 / table_id / 文件路径）
            label_columns: 可选标签列映射。键为新列名，值列表长度必须等于 len(sources)，
                第 i 个元素作为常量插入第 i 个 source 的所有行

        Raises:
            ValueError: sources 为空、任一 source 不存在，或标签值列表长度不匹配
        """
        if not sources:
            raise ValueError("sources 不能为空，必须提供至少一个数据源引用")

        dfs: List[pd.DataFrame] = []
        for src in sources:
            df = self._resolve_source(src)
            if df is None:
                raise ValueError(f"数据源不存在: {src}")
            dfs.append(df)

        if label_columns:
            for col_name, values in label_columns.items():
                if len(values) != len(sources):
                    raise ValueError(
                        f"label_columns['{col_name}'] 长度 ({len(values)}) "
                        f"必须等于 sources 数量 ({len(sources)})"
                    )
            labeled = []
            for i, df in enumerate(dfs):
                df = df.copy()
                for col_name, values in label_columns.items():
                    df[col_name] = values[i]
                labeled.append(df)
            dfs = labeled

        return pd.concat(dfs, ignore_index=True)

    def pivot(
        self,
        source: str,
        index: str,
        columns: str,
        values: str,
        agg_func: str = "sum",
    ) -> pd.DataFrame:
        """
        透视表：pd.pivot_table + 列名展平。

        Args:
            source: 数据源引用
            index: 行维度列
            columns: 列维度列
            values: 值列
            agg_func: 聚合函数
        """
        # 按列读取（设计 §5.4）：index、columns、values
        df = self._resolve_source(source, columns=[index, columns, values])
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        for col_name, col_label in [(index, "index"), (columns, "columns"), (values, "values")]:
            if col_name not in df.columns:
                raise ValueError(f"{col_label} 列不存在: {col_name}")

        result = pd.pivot_table(df, index=index, columns=columns, values=values, aggfunc=agg_func)

        # 展平列名
        if isinstance(result.columns, pd.MultiIndex):
            result.columns = ["_".join(str(c) for c in col).strip() for col in result.columns]
        else:
            result.columns = [str(c) for c in result.columns]

        return result.reset_index()

    def calculate(
        self,
        source: str,
        operations: List[dict],
    ) -> pd.DataFrame:
        """
        安全表达式求值：添加新列。

        Args:
            source: 数据源引用
            operations: 操作列表，每项 {"expr": "表达式", "alias": "新列名"}
        """
        df = self._resolve_source(source)
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        result = df.copy()
        for op in operations:
            expr = op.get("expr", "")
            alias = op.get("alias", "")
            if not expr or not alias:
                raise ValueError("每个 operation 必须包含 expr 和 alias")

            result[alias] = self._eval_expression(result, expr)

        return result

    # ==================== 分析层 ====================

    def compare(
        self,
        source: str,
        compare_column: str,
        value_column: str,
        agg_func: str = "sum",
        top_n: int = 10,
        baseline_column: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        维度对比分析：按维度分组 + 聚合 + 占比 + 可选基准对比。

        Args:
            source: 数据源引用
            compare_column: 对比维度列
            value_column: 数值列
            agg_func: 聚合函数
            top_n: 返回前 N 个
            baseline_column: 可选基准列（用于计算比率）
        """
        # 按列读取（设计 §5.4）：对比列、数值列、baseline_column（存在才用）
        wanted = [compare_column, value_column] + ([baseline_column] if baseline_column else [])
        df = self._resolve_source(source, columns=[c for c in wanted if c])
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        if compare_column not in df.columns:
            raise ValueError(f"对比列不存在: {compare_column}")
        if value_column not in df.columns:
            raise ValueError(f"数值列不存在: {value_column}")

        # 按维度聚合
        result = df.groupby(compare_column, dropna=False).agg({value_column: agg_func}).reset_index()
        result = result.sort_values(by=value_column, ascending=False).head(top_n)

        # 计算占比
        total = result[value_column].sum()
        if total != 0:
            result["占比(%)"] = (result[value_column] / total * 100).round(2)
        else:
            result["占比(%)"] = 0.0

        # 基准对比
        if baseline_column and baseline_column in df.columns:
            baseline_df = df.groupby(compare_column, dropna=False).agg({baseline_column: agg_func}).reset_index()
            result = pd.merge(result, baseline_df, on=compare_column, how="left")
            result["比率"] = np.where(
                result[baseline_column] != 0,
                (result[value_column] / result[baseline_column]).round(4),
                np.nan,
            )

        return result.reset_index(drop=True)

    def trend(
        self,
        source: str,
        date_column: str,
        value_column: str,
        freq: str = "M",
        agg_func: str = "sum",
        group_by: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        时间趋势分析：日期转换 + 周期聚合 + 环比。

        Args:
            source: 数据源引用
            date_column: 日期列
            value_column: 数值列
            freq: "D"(天) / "W"(周) / "M"(月) / "Q"(季) / "Y"(年)
            agg_func: 聚合函数
            group_by: 可选分组列
        """
        # 按列读取（设计 §5.4）：日期列、数值列、group_by
        wanted = [date_column, value_column] + ([group_by] if group_by else [])
        df = self._resolve_source(source, columns=[c for c in wanted if c])
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        if date_column not in df.columns:
            raise ValueError(f"日期列不存在: {date_column}")
        if value_column not in df.columns:
            raise ValueError(f"数值列不存在: {value_column}")

        # 日期转换
        df[date_column] = pd.to_datetime(df[date_column], errors="coerce")
        df = df.dropna(subset=[date_column])

        if df.empty:
            return pd.DataFrame()

        # 生成周期列
        df["period"] = df[date_column].dt.to_period(freq)

        # 分组聚合
        if group_by:
            if group_by not in df.columns:
                raise ValueError(f"分组列不存在: {group_by}")
            trend_df = df.groupby([group_by, "period"], dropna=False).agg({value_column: agg_func}).reset_index()
        else:
            trend_df = df.groupby("period", dropna=False).agg({value_column: agg_func}).reset_index()

        # 周期转字符串
        trend_df["period"] = trend_df["period"].astype(str)

        # 环比变化率
        if group_by:
            trend_df["环比变化率"] = trend_df.groupby(group_by)[value_column].pct_change()
        else:
            trend_df["环比变化率"] = trend_df[value_column].pct_change()

        return trend_df.reset_index(drop=True)

    def extract_hierarchy(
        self,
        source: str,
        path_column: str,
        target_level: int,
        separator: str = "/",
        value_column: Optional[str] = None,
        agg_func: str = "sum",
        sort_by: Optional[str] = None,
        sort_order: str = "desc",
    ) -> pd.DataFrame:
        """
        层级路径解析：从路径列中提取指定层级，并将子节点聚合到该层级。

        典型用途：部门层级路径 "公司/事业部/中心/部门/组" 中提取四级部门，
        并将五级（组）的数据汇总到四级（部门）。

        Args:
            source: 数据源引用
            path_column: 层级路径列名（如 "完整部门"）
            target_level: 目标层级（1-based，路径从根开始计，根为第1级）
            separator: 路径分隔符，默认 "/"
            value_column: 需要聚合的数值列（如 "签约总额"），不传则只返回层级映射
            agg_func: 聚合函数，默认 "sum"
            sort_by: 排序列名，不传则默认按聚合值降序（有 value_column 时）或按路径升序
            sort_order: 排序方向 "asc" 或 "desc"，默认 "desc"
        """
        # 按列读取（设计 §5.4）：路径列、value_column（存在才用）、sort_by
        wanted = [path_column, value_column, sort_by]
        df = self._resolve_source(source, columns=[c for c in wanted if c])
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        if path_column not in df.columns:
            raise ValueError(f"路径列不存在: {path_column}")

        # 解析路径，提取目标层级名称和完整路径
        def parse_level(path_val, level):
            if pd.isna(path_val):
                return None
            parts = str(path_val).split(separator)
            if level < 1 or level > len(parts):
                return None
            return separator.join(parts[:level])

        level_name_col = f"第{target_level}级"
        df = df.copy()
        df["_target_path"] = df[path_column].apply(lambda x: parse_level(x, target_level))
        # 提取目标层级的短名称（路径最后一段）
        df[level_name_col] = df["_target_path"].apply(
            lambda x: x.split(separator)[-1] if pd.notna(x) else None
        )
        # 记录原始路径层级深度
        df["_path_depth"] = df[path_column].apply(
            lambda x: len(str(x).split(separator)) if pd.notna(x) else 0
        )

        # 过滤掉无法解析的行
        df = df[df["_target_path"].notna()].copy()

        ascending = sort_order == "asc"

        if value_column and value_column in df.columns:
            # 按目标层级聚合数值
            agg_result = df.groupby("_target_path", dropna=False).agg(
                {value_column: agg_func}
            ).reset_index()
            agg_result[level_name_col] = agg_result["_target_path"].apply(
                lambda x: x.split(separator)[-1]
            )
            # 重命名列
            agg_col = f"{value_column}({agg_func})"
            agg_result = agg_result.rename(columns={
                "_target_path": "完整路径",
                value_column: agg_col,
            })
            # 排序
            sort_col = sort_by if sort_by and sort_by in agg_result.columns else agg_col
            agg_result = agg_result.sort_values(
                by=sort_col, ascending=ascending
            ).reset_index(drop=True)
            return agg_result
        else:
            # 只返回层级映射：短名称 -> 完整路径
            mapping = df[["_target_path", level_name_col, "_path_depth"]].drop_duplicates(
                subset=["_target_path"]
            ).sort_values(by="_target_path").reset_index(drop=True)
            mapping = mapping.rename(columns={
                "_target_path": "完整路径",
                "_path_depth": "路径深度",
            })
            return mapping

    # ==================== 输出层 ====================

    def to_table(
        self,
        source: str,
        columns: Optional[List[str]] = None,
        max_rows: int = 50,
    ) -> dict:
        """
        DataFrame 转结构化输出（含 numpy 类型转换）。

        Returns:
            {"columns": [...], "rows": [[...], ...], "row_count": int, "total_count": int}
        """
        # 按列读取（设计 §5.4）：指定的列，未指定读全部；指定的列全部不存在时
        # 读全部列（旧语义：valid_cols 为空不选列）
        df = self._resolve_source(source, columns=self._read_columns_or_all(source, columns))
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        total = len(df)

        # 列选择
        if columns:
            valid_cols = [c for c in columns if c in df.columns]
            if valid_cols:
                df = df[valid_cols]

        # 截断
        df = df.head(max_rows)

        # numpy 类型转原生
        rows = []
        for _, row in df.iterrows():
            rows.append([self._to_native(v) for v in row.values])

        return {
            "columns": list(df.columns),
            "rows": rows,
            "row_count": len(rows),
            "total_count": total,
        }

    # ==================== 图表主题与样式 ====================

    @staticmethod
    def _resolve_theme(theme: str) -> dict:
        """解析主题键；未知键回退默认主题并告警（不抛异常，保证健壮）。"""
        t = CHART_THEMES.get(theme)
        if t is None:
            logger.warning(
                f"[DataAnalyzer] 未知图表主题 {theme!r}，回退默认 {DEFAULT_CHART_THEME!r}。"
                f"可选: {list(CHART_THEMES.keys())}"
            )
            t = CHART_THEMES[DEFAULT_CHART_THEME]
        return t

    @staticmethod
    def _series_colors(t: dict, n: int) -> List[str]:
        """返回 n 个互不相同的系列色。

        n 不超过色板长度时取前 n 色（系列顺序稳定，前 3 系列与旧版视觉一致）；
        超出时在色板上不循环插值派生 n 个唯一色，保证任意系列数下
        每个系列（图例）颜色唯一，多渠道场景不混淆。
        """
        pal = t["palette"]
        if n <= len(pal):
            return pal[:n]
        from matplotlib.colors import LinearSegmentedColormap, to_hex
        cmap = LinearSegmentedColormap.from_list("_theme", pal)
        return [to_hex(cmap(i / (n - 1))) for i in range(n)]

    @staticmethod
    def _fmt_value(v) -> str:
        """数值格式化：大数值按 万/亿 缩写（中文 BI 通用惯例），避免长数字标签互相重叠。

        |v| >= 1 亿 → "X.XX亿"；>= 1 万 → "X.XX万"（去掉多余的 0）；
        小数值保持原逻辑：整数显示整数，否则保留 1 位小数。
        """
        if v != v:  # NaN
            return ""
        v = float(v)
        av = abs(v)
        if av >= 1e8:
            return f"{v / 1e8:.2f}".rstrip("0").rstrip(".") + "亿"
        if av >= 1e4:
            return f"{v / 1e4:.2f}".rstrip("0").rstrip(".") + "万"
        if v.is_integer():
            return str(int(v))
        return f"{v:.1f}"

    @staticmethod
    def _apply_axes_style(ax, t: dict):
        """统一坐标轴样式：背景色、去三边框、底部细轴、浅色横向网格、tick 配色。"""
        ax.set_facecolor(t["bg"])
        ax.tick_params(axis="x", length=0, pad=8, labelsize=10, colors=t["label"])
        ax.tick_params(axis="y", length=0, labelsize=9, colors=t["subtext"])
        # Y 轴刻度同样按 万/亿 缩写，与柱上数值标签口径一致
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: DataAnalyzer._fmt_value(v)))
        for sp in ("top", "right", "left"):
            ax.spines[sp].set_visible(False)
        ax.spines["bottom"].set_color(t["grid"])
        ax.spines["bottom"].set_linewidth(1.2)
        ax.grid(axis="y", color=t["grid"], linewidth=1)
        ax.set_axisbelow(True)

    @staticmethod
    def _style_legend(ax, t: dict, handles=None):
        """无框图例 + 文字配色。

        图例锚定在坐标区右上角外侧（绘图区上方），向上生长：
        无论数据多高、系列多少，图例都不可能进入绘图区与图形重叠。
        少系列单行横排，多系列换行，控制宽度。
        """
        n_series = len(handles) if handles is not None else len(ax.get_legend_handles_labels()[1])
        ncols = n_series if n_series <= 4 else max((n_series + 1) // 2, 1)
        leg = ax.legend(handles=handles, frameon=False, fontsize=10.5,
                        loc="lower right", bbox_to_anchor=(1.0, 1.02), ncols=ncols)
        if leg is not None:
            for txt in leg.get_texts():
                txt.set_color(t["text"])
        return leg

    @staticmethod
    def _avoid_title_legend_overlap(fig, ax, leg, title_artist):
        """图例向上生长可能碰到主标题：实测两者包围盒，重叠时把主标题上移让位。"""
        if leg is None or title_artist is None:
            return
        fig.canvas.draw()
        leg_bb = leg.get_window_extent()
        title_bb = title_artist.get_window_extent()
        if leg_bb.overlaps(title_bb):
            dy_px = leg_bb.y1 - title_bb.y0 + 10  # 留 10px 间隙（150dpi 下 15px），视觉上明显分离
            title_artist.set_y(title_artist.get_position()[1] + dy_px / ax.bbox.height)

    @staticmethod
    def _add_titles(ax, t: dict, title: str, subtitle: str = ""):
        """左对齐加粗主标题 + 灰色副标题（替代 matplotlib 默认居中标题）。"""
        ax.set_title("")
        title_artist = ax.text(0, 1.13, title, transform=ax.transAxes, fontsize=15,
                               color=t["text"], fontweight="bold")
        if subtitle:
            ax.text(0, 1.05, subtitle, transform=ax.transAxes,
                    fontsize=10, color=t["subtext"])
        return title_artist

    def _draw_bar_series(self, ax, xs, heights, width, color, t: dict):
        """画一组柱 + 柱顶/柱底数值标签。

        rounded 主题用圆角 FancyBboxPatch，但圆角不支持负高，故含负值时
        整组回退直角柱，保证负值（亏损/负增长）数据完整可见。
        """
        heights = list(heights)
        has_negative = any(h == h and h < 0 for h in heights)  # 排除 NaN
        if t.get("rounded") and not has_negative:
            for xi, h in zip(xs, heights):
                if h != h or h <= 0:  # NaN 或 0：不画柱
                    continue
                ax.add_patch(FancyBboxPatch(
                    (xi - width / 2, 0), width, h,
                    boxstyle="round,pad=0,rounding_size=0.18",
                    mutation_aspect=0.32,
                    linewidth=0, facecolor=color, zorder=3,
                ))
        else:
            ax.bar(xs, heights, width=width, color=color, linewidth=0, zorder=3)
        # 数值标签：正值标在柱顶上方，负值标在柱底下方
        # 偏移按本组数据幅度的 2% 计。不要加绝对值下限：比率类（0~1）数据下
        # 0.1 的偏移约占轴高 17%，会把标签推出坐标轴顶部（text 默认不裁剪，
        # 视觉上悬浮在图表顶端）
        pos_vals = [h for h in heights if h == h and h > 0]
        neg_vals = [h for h in heights if h == h and h < 0]
        pos_step = (max(pos_vals) if pos_vals else 1) * 0.02
        neg_step = (abs(min(neg_vals)) if neg_vals else 1) * 0.02
        # 分组柱中矮柱的标签可能被相邻高柱遮挡：加背景色描边光晕，保证任意底色上可读
        stroke = [pe.withStroke(linewidth=2.5, foreground=t["bg"])]
        for xi, h in zip(xs, heights):
            if h != h:  # NaN
                continue
            if h >= 0:
                ax.text(xi, h + pos_step, self._fmt_value(h), ha="center", va="bottom",
                        fontsize=9, color=t["label"], zorder=4, path_effects=stroke)
            else:
                ax.text(xi, h - neg_step, self._fmt_value(h), ha="center", va="top",
                        fontsize=9, color=t["label"], zorder=4, path_effects=stroke)

    def to_chart(
        self,
        source: str,
        chart_type: str,
        x_column: str,
        y_columns: Optional[List[str]] = None,
        title: str = "数据分析",
        group_by: Optional[str] = None,
        theme: str = DEFAULT_CHART_THEME,
    ) -> dict:
        """
        生成图表并保存为 PNG。

        Args:
            source: 数据源引用
            chart_type: bar/line/pie/scatter/stacked_bar/grouped_bar
            x_column: X 轴列
            y_columns: Y 轴列列表
            title: 图表标题
            group_by: 系列拆分列（可选）。传入时自动按该列 pivot 转宽表，实现多系列分组对比图

        Returns:
            {"file_path": str, "chart_type": str, "title": str, "data_columns": [...]}
        """
        df = self._resolve_source(source)
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        if x_column not in df.columns:
            raise ValueError(f"X 轴列不存在: {x_column}")

        # 若传了 group_by 且数据为长表，自动 pivot 转宽表实现多系列
        if group_by and group_by in df.columns and (not y_columns or len(y_columns) == 1):
            value_col = y_columns[0] if y_columns else None
            # 自动推断值列：group_by 之外、x_column 之外的数值列
            if not value_col:
                numeric_cols = [c for c in df.columns if c not in (x_column, group_by) and pd.api.types.is_numeric_dtype(df[c])]
                if len(numeric_cols) != 1:
                    raise ValueError(f"传 group_by 时需明确 y_columns，或数据恰好有1个数值列，当前数值列: {numeric_cols}")
                value_col = numeric_cols[0]
            if value_col not in df.columns:
                raise ValueError(f"值列不存在: {value_col}")
            # 校验三列互不相同，否则 groupby/pivot 的 reset_index 会因列名冲突报错
            if group_by == x_column:
                raise ValueError(f"group_by 不能与 x_column 相同: {group_by}")
            if group_by == value_col:
                raise ValueError(f"group_by 不能与值列相同: {group_by}")
            # 先聚合（x_column × group_by）再 pivot，避免重复行
            agg = df.groupby([x_column, group_by], dropna=False)[value_col].sum().reset_index()
            df = pd.pivot_table(agg, index=x_column, columns=group_by, values=value_col, aggfunc="sum")
            df.columns = [str(c) for c in df.columns]
            df = df.reset_index()
            y_columns = [c for c in df.columns if c != x_column]

        # 默认取所有非 x_column 的数值列
        if not y_columns:
            y_columns = [c for c in df.columns if c != x_column and pd.api.types.is_numeric_dtype(df[c])]
        if not y_columns:
            raise ValueError("未指定 y_columns 且无法自动推断数值列")

        # 校验 y_columns
        for yc in y_columns:
            if yc not in df.columns:
                raise ValueError(f"Y 轴列不存在: {yc}")

        t = self._resolve_theme(theme)
        fig, ax = plt.subplots(figsize=(12, 6))
        fig.patch.set_facecolor(t["bg"])
        x = df[x_column]
        x_range = range(len(x))
        x_labels = [str(v) for v in x]
        series_colors = self._series_colors(t, len(y_columns))
        legend_handles = [
            Patch(facecolor=series_colors[i], linewidth=0, label=yc)
            for i, yc in enumerate(y_columns)
        ]
        leg = None
        title_artist = None

        if chart_type == "pie":
            values = df[y_columns[0]]
            n_cat = len(x_labels)
            # 类目色与系列色同源：色板内直接取，超出插值派生，扇区颜色始终唯一
            colors = self._series_colors(t, n_cat)
            wedges, texts, autotexts = ax.pie(
                values, labels=x_labels, colors=colors,
                autopct="%1.1f%%", startangle=90, counterclock=False,
                wedgeprops=dict(linewidth=2.5, edgecolor=t["bg"]),
                textprops=dict(color=t["label"], fontsize=11), pctdistance=0.74,
            )
            # 百分比白字 + 主题深色描边，保证任意扇区底色上都清晰可读
            for at in autotexts:
                at.set_color("#FFFFFF")
                at.set_fontsize(10)
                at.set_fontweight("bold")
                at.set_path_effects([pe.withStroke(linewidth=2.5, foreground=t["text"])])
            ax.set_aspect("equal")
            title_artist = self._add_titles(ax, t, title, "占比构成")

        elif chart_type in ("bar", "grouped_bar"):
            width = 0.8 / len(y_columns) if len(y_columns) > 1 else 0.6
            for i, y_col in enumerate(y_columns):
                offset = (i - len(y_columns) / 2 + 0.5) * width
                xs = [xi + offset for xi in x_range]
                self._draw_bar_series(ax, xs, df[y_col].values, width * 0.88,
                                      series_colors[i], t)
            ax.set_xticks(list(x_range))
            ax.set_xticklabels(x_labels, rotation=30, ha="right")
            # 柱上数值标签需要头部空间：默认 5% 边距装不下"2% 偏移 + 文字高度"，
            # 最高柱的标签会顶出坐标区；扩大 y 边距，全正数据锚住底边为 0
            ax.margins(y=0.14)
            if not any((df[c] < 0).any() for c in y_columns):
                ax.set_ylim(bottom=0)
            self._apply_axes_style(ax, t)
            leg = self._style_legend(ax, t, handles=legend_handles)
            title_artist = self._add_titles(ax, t, title)

        elif chart_type == "stacked_bar":
            # 堆积柱有意用直角（非圆角）：FancyBboxPatch 不支持 bottom 堆叠，
            # 圆角堆积需逐段裁剪、实现复杂，此处保持直角，以数据准确性优先
            bottom = np.zeros(len(x))
            for i, y_col in enumerate(y_columns):
                ax.bar(x_range, df[y_col], width=0.62, bottom=bottom,
                       color=series_colors[i], linewidth=0, zorder=3)
                bottom += df[y_col].values
            ax.set_xticks(list(x_range))
            ax.set_xticklabels(x_labels, rotation=30, ha="right")
            self._apply_axes_style(ax, t)
            leg = self._style_legend(ax, t, handles=legend_handles)
            title_artist = self._add_titles(ax, t, title)

        elif chart_type == "line":
            # 数值/日期型 x 保留真实刻度（反映时间间隔），类别型用等距索引+标签
            x_series = df[x_column]
            is_continuous = (pd.api.types.is_numeric_dtype(x_series)
                             or pd.api.types.is_datetime64_any_dtype(x_series))
            plot_x = x_series.values if is_continuous else list(x_range)
            for i, y_col in enumerate(y_columns):
                ax.plot(plot_x, df[y_col].values, color=series_colors[i],
                        linewidth=2.6, marker="o", markersize=6, markeredgewidth=0,
                        label=y_col, zorder=3)
            if not is_continuous:
                ax.set_xticks(list(x_range))
                ax.set_xticklabels(x_labels, rotation=30, ha="right")
            self._apply_axes_style(ax, t)
            leg = self._style_legend(ax, t)
            title_artist = self._add_titles(ax, t, title)

        elif chart_type == "scatter":
            for i, y_col in enumerate(y_columns):
                ax.scatter(df[x_column], df[y_col], color=series_colors[i],
                           alpha=0.7, s=42, linewidth=0, label=y_col, zorder=3)
            self._apply_axes_style(ax, t)
            if len(y_columns) > 1:
                leg = self._style_legend(ax, t)
            title_artist = self._add_titles(ax, t, title)

        else:
            plt.close(fig)
            raise ValueError(f"不支持的图表类型: {chart_type}")

        # 图例多行/过宽时可能顶到主标题，实测包围盒让位
        self._avoid_title_legend_overlap(fig, ax, leg, title_artist)

        # 保存
        os.makedirs(self.chart_output_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_title = re.sub(r'[\\/:*?"<>|]', "_", title)
        file_path = os.path.join(self.chart_output_dir, f"{safe_title}_{timestamp}.png")
        fig.savefig(file_path, dpi=150, bbox_inches="tight", facecolor=t["bg"])
        plt.close(fig)

        logger.info(f"[DataAnalyzer] 图表已保存: {file_path}")

        return {
            "file_path": file_path,
            "chart_type": chart_type,
            "title": title,
            "theme": theme,
            "theme_name": t["name"],
            "data_columns": list(df.columns),
        }

    # ==================== 便捷方法 ====================

    def load_related(
        self,
        table_id: str,
        relation_name: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        便捷方法：根据 relations 配置自动关联加载。

        Args:
            table_id: 主表 table_id
            relation_name: 关联关系名称（None 取第一个）
        """
        meta = self._table_meta.get(table_id)
        if not meta:
            raise ValueError(f"表元数据不存在: {table_id}")

        relations = meta.get("relations", [])
        if not relations:
            raise ValueError(f"表 {table_id} 没有定义关联关系")

        # 查找关联
        rel = None
        if relation_name:
            for r in relations:
                if r.get("name") == relation_name:
                    rel = r
                    break
            if not rel:
                raise ValueError(f"关联关系不存在: {relation_name}")
        else:
            rel = relations[0]

        to_table_name = rel.get("to_table", "")
        from_column = rel.get("from_column", "")
        to_column = rel.get("to_column", "")

        if not to_table_name:
            raise ValueError("关联配置缺少 to_table")

        # 查找关联表的 table_id
        related_table_id = None
        for tid, tmeta in self._table_meta.items():
            if tmeta.get("table_name") == to_table_name:
                related_table_id = tid
                break

        if not related_table_id:
            raise ValueError(f"关联表 {to_table_name} 未加载，请先加载该表")

        # 获取数据
        left_df = self._resolve_source(table_id)
        right_df = self._resolve_source(related_table_id)
        if left_df is None or right_df is None:
            raise ValueError("关联表数据获取失败")

        result = pd.merge(
            left_df, right_df,
            left_on=from_column, right_on=to_column,
            how="left",
        )
        return result.reset_index(drop=True)

    # ==================== 表达式安全求值 ====================

    def _eval_expression(self, df: pd.DataFrame, expr: str):
        """安全表达式求值：列名替换 + if 转换 + 白名单命名空间"""
        # 列名替换（按长度降序，避免短名误替换长名子串）
        col_names = sorted(df.columns, key=len, reverse=True)
        eval_expr = expr
        for col in col_names:
            pattern = r"(?<![a-zA-Z0-9_一-鿿])" + re.escape(col) + r"(?![a-zA-Z0-9_一-鿿])"
            eval_expr = re.sub(pattern, f'__df__["{col}"]', eval_expr)

        # if → np.where 转换
        eval_expr = self._transform_if_expr(eval_expr)

        # 安全命名空间
        safe_namespace = {
            "__df__": df,
            "np": np,
            "round": round,
            "abs": abs,
            "min": min,
            "max": max,
            "len": len,
            "math": math,
            "sqrt": np.sqrt,
            "log": np.log,
            "ceil": np.ceil,
            "floor": np.floor,
            "to_float": lambda s: pd.to_numeric(s, errors="coerce"),
            "to_int": lambda s: pd.to_numeric(s, errors="coerce").astype("Int64"),
            # SQL/pandas 常用函数映射
            "null": np.nan,
            "isnull": lambda s: s.isnull(),
            "isna": lambda s: s.isna(),
            "notnull": lambda s: s.notnull(),
            "notna": lambda s: s.notna(),
            "coalesce": lambda *args: args[0].fillna(args[1]) if len(args) == 2 else pd.Series(np.where(args[0].isna(), args[1], args[0])),
            "length": lambda s: s.astype(str).str.len(),
            "len": len,
            "substr": lambda s, start, length=None: s.astype(str).str.slice(start, start + length if length else None),
            "substring": lambda s, start, length=None: s.astype(str).str.slice(start, start + length if length else None),
            "split_part": lambda s, sep, n: s.astype(str).str.split(sep).str[n - 1],
            "contains": lambda s, pat: s.astype(str).str.contains(pat, na=False),
            "startswith": lambda s, pat: s.astype(str).str.startswith(pat, na=False),
            "endswith": lambda s, pat: s.astype(str).str.endswith(pat, na=False),
            "lower": lambda s: s.astype(str).str.lower(),
            "upper": lambda s: s.astype(str).str.upper(),
            "trim": lambda s: s.astype(str).str.strip(),
            "replace": lambda s, old, new: s.astype(str).str.replace(old, new, regex=False),
            "concat": lambda *args: pd.concat([a.astype(str) for a in args], axis=1).agg("".join, axis=1),
            "cast": lambda s, dtype: s.astype(dtype),
            "date": lambda s: pd.to_datetime(s, errors="coerce"),
            "year": lambda s: pd.to_datetime(s, errors="coerce").dt.year,
            "month": lambda s: pd.to_datetime(s, errors="coerce").dt.month,
            "day": lambda s: pd.to_datetime(s, errors="coerce").dt.day,
        }

        return eval(eval_expr, {"__builtins__": {}}, safe_namespace)

    def describe(
        self,
        source: str,
        columns: Optional[List[str]] = None,
        max_unique: int = 20,
    ) -> Dict[str, Any]:
        """
        数据概览：返回指定列（或全部列）的统计摘要。
        包含 dtype、非空数、唯一值数、唯一值示例、数值列的 min/max/mean。

        Args:
            source: 数据源引用
            columns: 要统计的列名列表，None 返回全部列
            max_unique: 每列最多展示的唯一值数量
        """
        df = self._resolve_source(source)
        if df is None:
            raise ValueError(f"数据源不存在: {source}")

        target_cols = columns if columns else list(df.columns)
        col_stats = []

        for col in target_cols:
            if col not in df.columns:
                continue
            series = df[col]
            non_null = int(series.notna().sum())
            null_count = int(series.isna().sum())

            # 单元格含 list/dict 等不可哈希值（如 JSON 数组列）时，
            # nunique/unique/value_counts 会抛 TypeError，降级用序列化字符串做去重计数
            key_series = None
            try:
                nunique = int(series.nunique(dropna=True))
            except TypeError:
                dropped = series.dropna()
                key_series = dropped.map(DataAnalyzer._hashable_key)
                nunique = int(key_series.nunique())
            dtype = str(series.dtype)

            stat = {
                "column": col,
                "dtype": dtype,
                "non_null": non_null,
                "null_count": null_count,
                "unique_count": nunique,
            }

            # 唯一值示例
            if nunique <= max_unique:
                if key_series is None:
                    uniques = series.dropna().unique().tolist()
                else:
                    uniques = series.dropna().loc[key_series.drop_duplicates().index].tolist()
                stat["unique_values"] = [self._to_native(v) for v in uniques]
            else:
                if key_series is None:
                    top_vals = series.dropna().value_counts().head(max_unique)
                    stat["top_values"] = [
                        {"value": self._to_native(v), "count": int(c)}
                        for v, c in top_vals.items()
                    ]
                else:
                    top_keys = key_series.value_counts().head(max_unique)
                    stat["top_values"] = [
                        {"value": k, "count": int(c)} for k, c in top_keys.items()
                    ]

            # 数值列统计
            if pd.api.types.is_numeric_dtype(series):
                desc = series.describe()
                stat["numeric_summary"] = {
                    "min": self._to_native(desc.get("min")),
                    "max": self._to_native(desc.get("max")),
                    "mean": round(float(desc.get("mean", 0)), 2),
                    "std": round(float(desc.get("std", 0)), 2),
                    "median": self._to_native(desc.get("50%")),
                }

            col_stats.append(stat)

        # 前 3 行样本数据，帮助 LLM 快速理解数据内容
        sample_rows = self._df_to_native_rows(df.head(3))

        # 大表的样本提示（§5.9）：不再要求 limit >= row_count（会把整表明细存成
        # 中间结果），改为大表规则（§5.12：区分两个 limit，条件统计一步完成）
        if len(df) > DatabaseConnector.ANALYSIS_ROW_LIMIT:
            sample_hint = ("以上为前 3 行样本数据，总行数见 row_count。这是大表，不要用 query 取整表明细；"
                           "条件统计（过滤后分组、求和、计数等）用 aggregate 的 filters 一步完成；"
                           "query 的 limit 是明细行数上限，aggregate 的 limit 是返回的分组数上限")
        else:
            sample_hint = "以上为前 3 行样本数据，总行数见 row_count。query/filter 时请确保 limit >= row_count"

        return {
            "row_count": len(df),
            "column_count": len(df.columns),
            "columns_summary": col_stats,
            "sample_rows": sample_rows,
            "sample_hint": sample_hint,
        }

    def _transform_if_expr(self, expr: str) -> str:
        """将 if( 替换为 np.where(，支持嵌套"""
        result = []
        i = 0
        while i < len(expr):
            if expr[i:i + 3] == "if(" and (i == 0 or not expr[i - 1].isalnum()):
                result.append("np.where(")
                i += 3
            else:
                result.append(expr[i])
                i += 1
        return "".join(result)

    # ==================== 工具方法 ====================

    @staticmethod
    def _to_native(val) -> Any:
        """将 numpy 类型转为 Python 原生类型"""
        if val is None:
            return None
        if isinstance(val, np.integer):
            return int(val)
        if isinstance(val, np.floating):
            if np.isnan(val):
                return None
            return float(val)
        if isinstance(val, np.bool_):
            return bool(val)
        if isinstance(val, np.datetime64):
            return str(val)
        if isinstance(val, (pd.Timestamp,)):
            return str(val)
        try:
            if pd.isna(val):
                return None
        except (ValueError, TypeError):
            pass
        return val

    @staticmethod
    def _hashable_key(v) -> Any:
        """不可哈希值（list/dict/ndarray 等）转序列化字符串，作为去重/计数代理键"""
        try:
            hash(v)
            return v
        except TypeError:
            return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)

    @staticmethod
    def _df_to_native_rows(df) -> List[List]:
        """将 DataFrame 行转为 Python 原生类型列表。"""
        rows = []
        for _, row in df.iterrows():
            rows.append([DataAnalyzer._to_native(v) for v in row])
        return rows
