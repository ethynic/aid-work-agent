#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Excel 智能模板填充（无状态）

设计文档：docs/tools/excel/excel-template-ai-design.md

核心契约：
- 无状态。调用方每次必传样例文件路径，工具读样例 → 数据感知分析结构 → 按样例版式填充数据。
- 行数不匹配：样例明细区 K 行、本次 data.rows M 行，多/少/相等都正确处理，
  **输出明细区不得残留任何样例示例数据**（行级 + 单元格级强校验）。
- 样式保留：以克隆样例为基底，填充只写 .value 不重建样式；插入行复制模板行样式 + 行高；
  行增删后显式重锚定合并单元格范围（openpyxl insert/delete_rows 不自动平移）。
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import openpyxl
from openpyxl.utils import get_column_letter
from loguru import logger

from src.core.cache_utils import CacheKeys
from src.services.excel.files import ExcelFileHandler
from src.services.excel.sample_render import (
    ColumnBinding,
    FillData,
    GroupRegion,
    MetaField,
    SheetStructure,
    TotalCell,
    _deserialize_structure,
    _format_row_ranges,
    _serialize_structure,
    _validate_cell_scalars,
    _verify_render,
    render_with_structure,
)


# ============================================================
# 样例读取
# ============================================================


def read_sample_grid(file_path: str, max_rows: int = 200, max_cols: int = 40) -> Dict[str, Any]:
    """读取样例文件的结构化网格（供 LLM 分析），不改原文件。

    返回：
      cells: [{row, col, value, bold, fill_rgb}]
      merges: [(min_col, min_row, max_col, max_row)]
      max_row / max_col
      row_heights: {row: height}（仅记录有自定义行高的行）
    """
    wb, _ = ExcelFileHandler.copy_and_open(file_path)
    try:
        ws = wb.active
        cells: List[Dict[str, Any]] = []
        for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, max_rows),
                                min_col=1, max_col=min(ws.max_column, max_cols)):
            for cell in row:
                if cell.value is None:
                    continue
                bold = bool(cell.font and cell.font.bold)
                fill_rgb = ""
                try:
                    if cell.fill and cell.fill.start_color and cell.fill.start_color.rgb:
                        rgb = str(cell.fill.start_color.rgb)
                        if rgb and rgb != "00000000":
                            fill_rgb = rgb
                except Exception:
                    fill_rgb = ""
                cells.append({
                    "row": cell.row,
                    "col": cell.column,
                    "value": str(cell.value),
                    "bold": bold,
                    "fill": fill_rgb,
                })

        merges = []
        for mr in ws.merged_cells.ranges:
            merges.append((mr.min_col, mr.min_row, mr.max_col, mr.max_row))

        row_heights = {}
        for r, dim in ws.row_dimensions.items():
            if dim.height is not None:
                row_heights[r] = dim.height

        return {
            "sheet_name": ws.title,
            "cells": cells,
            "merges": merges,
            "max_row": ws.max_row,
            "max_col": ws.max_column,
            "row_heights": row_heights,
        }
    finally:
        wb.close()


def _grid_to_text(grid: Dict[str, Any]) -> str:
    """把网格渲染成 LLM 易读的文本（带坐标 + 样式标记 + 合并区）"""
    lines = []
    lines.append(f"工作表: {grid['sheet_name']}  最大行={grid['max_row']}  最大列={grid['max_col']}")
    lines.append("单元格（格式 R行C列: 值 [粗体] [填充色]）:")
    for c in grid["cells"]:
        marks = []
        if c["bold"]:
            marks.append("粗体")
        if c["fill"]:
            marks.append(f"填充={c['fill']}")
        tag = f" [{','.join(marks)}]" if marks else ""
        lines.append(f"  R{c['row']}C{c['col']}: {c['value']}{tag}")
    if grid["merges"]:
        lines.append("合并单元格（min_col,min_row,max_col,max_row）:")
        for mc, mr, xc, xr in grid["merges"]:
            a = f"{get_column_letter(mc)}{mr}"
            b = f"{get_column_letter(xc)}{xr}"
            lines.append(f"  {a}:{b}")
    return "\n".join(lines)


# ============================================================
# AI 结构分析（数据感知）
# ============================================================


def analyze_structure(
    sample_file_path: str,
    data: FillData,
    *,
    llm_callable: Optional[Callable[[str], str]] = None,
) -> SheetStructure:
    """数据感知地分析样例结构。

    用 data.rows 的键、data.meta 的键辅助 LLM 判定绑定。
    llm_callable 为 None 时走内部默认 LLM（同步 SDK）；测试可注入 mock。
    """
    grid = read_sample_grid(sample_file_path)
    grid_text = _grid_to_text(grid)

    row_keys = sorted({k for row in data.rows for k in row.keys()})[:50]
    per_capita = data.totals.get("per_capita") or {}
    total_keys = sorted(set(list(data.totals.keys()) + list(per_capita.keys())))
    data_keys = {
        "row_keys": row_keys,
        "meta_keys": sorted(data.meta.keys()),
        "total_keys": total_keys,
    }

    prompt = _build_analyze_prompt(grid_text, data_keys, data)
    if llm_callable is not None:
        raw = llm_callable(prompt)
    else:
        # 结构分析是本链路成败关键且模板版式多变，默认开思考（预算见 _default_llm）；
        # M3 抽取层（excel_extract）/技能管线等确定性场景不传参保持默认关闭
        raw = _default_llm(prompt, enable_thinking=True)
    parsed = _extract_json(raw)
    structure = _coerce_structure(parsed, grid)

    has_single = (structure.detail_first_row > 0
                  and structure.detail_last_row >= structure.detail_first_row)
    if not structure.groups and not has_single:
        raise ValueError(
            "结构分析未能识别明细行区（需 groups 或 detail_first_row/detail_last_row）"
        )
    if not structure.columns:
        raise ValueError("结构分析未能识别明细列（columns 为空）")
    return structure


def _build_analyze_prompt(grid_text: str, data_keys: Dict[str, List[str]], data: FillData) -> str:
    return f"""你是 Excel 表格结构分析助手。分析下面的"样例表格"结构，输出 JSON 描述哪些单元格填什么。

## 样例表格（含示例数据）
{grid_text}

## 本次要填入的数据键（用于辅助判断绑定）
- 明细行可用的键: {data_keys['row_keys']}
- 顶部信息(meta)可用的键: {data_keys['meta_keys']}
- 合计(totals)可用的键: {data_keys['total_keys']}

## 任务
识别样例的结构，输出 JSON（只返回 JSON，不要其他文字）：
{{
  "title": {{"row": 1, "col": 1, "merge": "A1:G1"}},
  "meta_fields": [
    {{"row": 2, "col": 3, "label": "日期：", "bind": "date"}}
  ],
  "columns": [
    {{"col": 1, "header": "成本类别", "bind": "category"}},
    {{"col": 6, "header": "费用小计", "bind": "amount"}}
  ],
  "groups": [
    {{"name": "房餐车小计", "detail_first_row": 4, "detail_last_row": 7, "detail_template_row": 4, "subtotal_row": 8, "subtotal_col": 6, "match": {{"category": ["住宿", "餐饮", "用车"]}}}},
    {{"name": "门票小计", "detail_first_row": 9, "detail_last_row": 11, "detail_template_row": 9, "subtotal_row": 12, "subtotal_col": 6, "match": {{"category": ["门票/项目"]}}}}
  ],
  "totals": [
    {{"row": 13, "col": 6, "label": "合计", "bind": "grand_total"}},
    {{"row": 13, "col": 4, "label": "人均费用", "bind": "人均费用"}}
  ]
}}

## 关键规则
1. **columns 必须覆盖明细区所有列**：样例明细表头有几列就列几列；能绑到上面"明细行可用的键"的填 bind，绑不上的列 bind 填 null（渲染时清空，避免残留样例数据）。多个分组共用同一组 columns。
2. **groups（分区小计版式必填）+ 小计形态判定（关键，极易错）**：
   先判定小计是「行式」还是「列式」，二者处理方式完全不同：
   - **行式小计**：每组明细**下方有独立一行**"XX小计"（如"房餐车小计""门票小计"）。每个小计行对应一个分组：detail_first_row/detail_last_row 是该小计行**上方**紧邻的明细示例数据首末行，subtotal_row/subtotal_col 是小计行及其合计值所在列，match 用"明细行可用的键"指明哪些值归该组（常用 category）。detail_template_row 取该组明细首行。
   - **⚠️ 列式小计**：小计与明细**同行**——某列跨行竖向合并显示，如"商品类别总计/分类小计"列每组仅首行有值、下方合并居中。**此类列严禁设 subtotal_row/subtotal_col**，必须作为普通 columns 绑定列（bind=对应键名，如"商品类别总计"），组内非首行该键留空（竖向合并会自动居中显示）。误把列式小计设成 subtotal_row，会在明细行数变化时让小计落到相邻分组的残留行，触发"样例残留"报错。
   **无分区小计的简单版式，groups 填空数组，改填 detail_first_row/detail_last_row。**
3. **meta_fields 的 (row,col) 是"标题单元格"（标题文字所在格），不是值格**。这类是左右结构：标题在左格、值要填到它**右侧相邻格**。渲染器会自动把值写到 col+1，所以你只需标注标题格。例如"日期："在 C2（col=3）、值要填到 D2，则 meta_fields 写 {{row:2,col:3,bind:"date"}}（col=3 是标题格 C2，渲染器自动写到 D2）。**千万不要把 col 写成值格或写进标题格的 bind——否则值会覆盖标题。** 若某字段值不在标题紧邻右侧（如隔一列、或在合并区右端），加 value_col 显式指定值格列。
4. **totals**：合计行 + 人均/标量单元格。bind 用上面"合计可用的键"（grand_total 或 per_capita 的键名，如"人均费用"）。
5. **bind 优先用上面给出的键**；键里没有的不要编造。
6. title/meta/totals 没有对应内容时填 null / 空数组。
7. 只返回 JSON。"""


def _extract_json(raw: str) -> Dict[str, Any]:
    """从 LLM 输出提取 JSON（兼容 ```json 代码块）"""
    if not raw:
        raise ValueError("LLM 返回空内容")
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if m:
        raw = m.group(1)
    raw = raw.strip()
    # 截取最外层花括号
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start:end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"LLM 输出 JSON 解析失败: {e}; 原文片段: {raw[:200]}")


def _coerce_record(model_cls, d: Any):
    """单条 LLM 记录 → model。剥离 None 后构造；缺必填/类型错等不规范记录返回 None（跳过）而非整体崩溃。"""
    if not isinstance(d, dict):
        return None
    try:
        return model_cls(**d)
    except Exception as e:
        logger.debug(f"[excel_template_ai] 丢弃一条 {model_cls.__name__}（LLM 数据不规范）: {e}; raw={d}")
        return None


def _coerce_structure(parsed: Dict[str, Any], grid: Dict[str, Any]) -> SheetStructure:
    """把 LLM JSON 整理为 SheetStructure，做基本校验"""
    title = parsed.get("title")
    if title and not isinstance(title, dict):
        title = None

    meta_fields = [m for m in (_coerce_record(MetaField, mf) for mf in (parsed.get("meta_fields") or [])) if m]
    columns = [c for c in (_coerce_record(ColumnBinding, c) for c in (parsed.get("columns") or [])) if c]
    totals = [t for t in (_coerce_record(TotalCell, t) for t in (parsed.get("totals") or [])) if t]
    groups = [g for g in (_coerce_record(GroupRegion, g) for g in (parsed.get("groups") or [])) if g]

    # 分组行号一致性校验：detail_first_row 必须 <= detail_last_row，否则 K<=0 会插入超额行到错误位置
    for g in groups:
        if g.detail_first_row <= 0 or g.detail_last_row < g.detail_first_row:
            raise ValueError(
                f"分组 '{g.name}' 行号非法：detail_first_row={g.detail_first_row}, "
                f"detail_last_row={g.detail_last_row}"
            )

    first = int(parsed.get("detail_first_row") or 0)
    last = int(parsed.get("detail_last_row") or 0)
    tmpl = int(parsed.get("detail_template_row") or first)

    return SheetStructure(
        title=title,
        meta_fields=meta_fields,
        columns=columns,
        groups=groups,
        detail_first_row=first,
        detail_last_row=last,
        detail_template_row=tmpl if tmpl > 0 else first,
        totals=totals,
    )


def fill_with_sample(
    sample_file_path: str,
    data: Any,
    output_name: Optional[str] = None,
    output_dir: Optional[str] = None,
    *,
    llm_callable: Optional[Callable[[str], str]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """无状态：样例 + data → 按样例版式填好的 Excel。

    两段式拆分（2026-11-13 重工具服务化 §3）：结构分析（LLM，本函数内）+
    openpyxl 渲染（render_with_structure，可整体远程到重工具容器）。
    单进程执行时两段在本地串联；重工具服务化远程模式由调用方拆开发送。

    Args:
        sample_file_path: 样例 xlsx 路径（调用方提供并负责存储；工具只读不改原件）
        data: FillData 或 dict（meta/rows/columns?/group_subtotals?/totals?）
        output_name: 输出文件名
        output_dir: 输出目录（不传走 ExcelFileHandler 会话目录）
        llm_callable: 注入 LLM（测试用）

    Returns:
        {success, file_path, file_name, file_size, rows_rendered, inferred_structure,
         unused_data_keys, missing_fields, message}
    """
    structure_result = analyze_structure_safe(
        sample_file_path, data, llm_callable=llm_callable, use_cache=use_cache
    )
    if not structure_result.get("success"):
        return structure_result
    try:
        result = render_with_structure(
            sample_file_path, data, structure_result["structure"],
            output_name=output_name, output_dir=output_dir,
        )
    except Exception:
        # 结构缓存复用后渲染失败（如坏结构）：删除缓存键，避免 TTL 内持续复用
        invalidate_structure_cache(sample_file_path, data)
        raise
    if isinstance(result, dict) and not result.get("success"):
        invalidate_structure_cache(sample_file_path, data)
    return result


# ============================================================
# 结构分析缓存（同一模板 + 同 data 键集合，跨调用复用 LLM 分析结果）
# ============================================================

# 结构分析单次思考型 LLM 调用实测 79~92s（2026-11-18 聊易 trace
# tr_runner_2f6d4b579c2f4811813b287e053fbb2d），同模板重复填充时复用以省时。
# 缓存键含模板内容 hash 与 data 键签名：模板改动或数据键集合变化都不命中，
# 不会复用错的列绑定。TTL 取 1h（同一会话内多轮填充足够覆盖，模板更新后可自然失效）。
STRUCTURE_CACHE_TTL_SECONDS = 3600
_STRUCTURE_CACHE_VERSION = 1
_STRUCTURE_CACHE_MAX_FILE_BYTES = 50 * 1024 * 1024


def _structure_cache_key(sample_file_path: str, fill_data: "FillData") -> Optional[str]:
    """缓存键：模板内容 sha256 + data 键签名；无法计算（文件不可读/过大）返回 None（不缓存）。"""
    path = Path(sample_file_path)
    try:
        if path.stat().st_size > _STRUCTURE_CACHE_MAX_FILE_BYTES:
            return None
        template_hash = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
    except Exception:
        return None
    row_keys = sorted({k for row in fill_data.rows for k in (row or {}).keys()})
    meta_keys = sorted((fill_data.meta or {}).keys())
    totals = fill_data.totals or {}
    per_capita = totals.get("per_capita")
    total_keys = sorted(
        set(totals.keys()) | (set(per_capita.keys()) if isinstance(per_capita, dict) else set())
    )
    sig_raw = "\x1f".join(row_keys) + "\x1e" + "\x1f".join(meta_keys) + "\x1e" + "\x1f".join(total_keys)
    keys_sig = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:16]
    identifier = f"v{_STRUCTURE_CACHE_VERSION}:{template_hash}:{keys_sig}"
    try:
        from src.core.redis_client import redis_client

        # 走 make_key：拼 REDIS_KEY_PREFIX 实现多实例隔离，clear_all() 也能按前缀清理
        return redis_client.make_key(CacheKeys.EXCEL_STRUCTURE, identifier)
    except Exception:
        return f"{CacheKeys.EXCEL_STRUCTURE}:{identifier}"


def _load_cached_structure(cache_key: Optional[str]) -> Optional["SheetStructure"]:
    """读缓存结构；Redis 不可用/数据损坏一律返回 None（降级为重新调用 LLM）。"""
    if not cache_key:
        return None
    if cache_key in _BAD_STRUCTURE_KEYS:
        return None  # 本进程已判定该结构坏（渲染失败过），Redis 删除可能失败
    try:
        from src.core.redis_client import redis_client

        if not redis_client.is_available():
            return None
        raw = redis_client.get(cache_key)
        if not isinstance(raw, dict):
            return None
        return _deserialize_structure(raw)
    except Exception as e:
        logger.debug(f"[excel_template_ai] 结构缓存读取失败: {e}")
        return None


def _store_cached_structure(cache_key: Optional[str], structure: "SheetStructure") -> None:
    if not cache_key:
        return
    # 重新分析得到的新结构覆盖旧缓存：解除本进程的坏结构标记
    _BAD_STRUCTURE_KEYS.discard(cache_key)
    try:
        from src.core.redis_client import redis_client

        if not redis_client.is_available():
            return
        redis_client.set(
            cache_key, _serialize_structure(structure), ex=STRUCTURE_CACHE_TTL_SECONDS
        )
    except Exception as e:
        logger.debug(f"[excel_template_ai] 结构缓存写入失败: {e}")


def _delete_cached_structure(cache_key: Optional[str]) -> None:
    if not cache_key:
        return
    try:
        from src.core.redis_client import redis_client

        # 不因 is_available() 提前返回：Redis 抖动期间的渲染失败也要尽力删除，
        # 删不掉时由 _BAD_STRUCTURE_KEYS 在本进程内兜底跳过（见 _load_cached_structure）
        redis_client.delete(cache_key)
    except Exception as e:
        logger.debug(f"[excel_template_ai] 结构缓存删除失败: {e}")


# 本进程内的坏结构键黑名单：渲染失败时登记，避免 Redis 抖动导致"删除被跳过"后
# 同一进程继续命中坏结构。跨进程不共享（Redis delete 成功时本黑名单无需参与）。
_BAD_STRUCTURE_KEYS: set = set()
_BAD_STRUCTURE_KEYS_MAX = 1000


def _mark_bad_structure(cache_key: Optional[str]) -> None:
    if not cache_key:
        return
    if len(_BAD_STRUCTURE_KEYS) >= _BAD_STRUCTURE_KEYS_MAX:
        _BAD_STRUCTURE_KEYS.clear()
    _BAD_STRUCTURE_KEYS.add(cache_key)


def _cache_key_for_data(sample_file_path: str, data: Any) -> Optional[str]:
    try:
        fill_data = data if isinstance(data, FillData) else FillData(**(data or {}))
        return _structure_cache_key(sample_file_path, fill_data)
    except Exception:
        return None


def invalidate_structure_cache(sample_file_path: str, data: Any) -> None:
    """主动失效某模板 + data 键组合的结构缓存。

    用途：渲染失败时（结构绑定错误等）删除缓存，避免 1h TTL 内其它调用继续复用
    同一坏结构——原先每次重新分析天然具备的"重试自愈"能力不能因缓存而丢失。
    远程渲染路径（重容器）失败时由调用方调用本函数。
    """
    cache_key = _cache_key_for_data(sample_file_path, data)
    _mark_bad_structure(cache_key)
    _delete_cached_structure(cache_key)


def analyze_structure_safe(
    sample_file_path: str,
    data: Any,
    *,
    llm_callable: Optional[Callable[[str], str]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """fill_template 拆分第一段：样例结构分析（含 LLM 调用）。

    独立可调用，供轻容器在远程模式下先本地完成结构分析，再把序列化结构
    交给重容器渲染段（render_with_structure）。失败以 {"success": False,
    "error": ...} 返回，与 fill_with_sample 既有失败口径一致。

    use_cache=True（默认）时按「模板内容 hash + data 键签名」命中结构缓存，
    跳过思考型 LLM 调用；注入 llm_callable（测试）不读缓存。
    """
    src = Path(sample_file_path)
    if not src.exists():
        return {"success": False, "error": f"样例文件不存在: {sample_file_path}"}

    fill_data = data if isinstance(data, FillData) else FillData(**(data or {}))
    if not fill_data.rows:
        return {"success": False, "error": "data.rows 为空，无需填充"}

    err = _validate_cell_scalars(fill_data)
    if err:
        return {"success": False, "error": err}

    cache_key = _structure_cache_key(sample_file_path, fill_data) if use_cache and llm_callable is None else None
    cached = _load_cached_structure(cache_key)
    if cached is not None:
        # 显式 columns 优先于缓存/推断的列绑定（调用方已知 schema 时钉死）
        if fill_data.columns:
            cached.columns = [ColumnBinding(**c) for c in fill_data.columns]
        logger.info(
            f"[excel_template_ai] 结构分析命中缓存，跳过 LLM: rows={len(fill_data.rows)}"
        )
        return {"success": True, "structure": _serialize_structure(cached), "structure_cached": True}

    try:
        structure = analyze_structure(sample_file_path, fill_data, llm_callable=llm_callable)
    except Exception as e:
        logger.opt(exception=True).error(f"[excel_template_ai] 结构分析失败: {e}")
        return {"success": False, "error": f"样例结构分析失败: {e}"}
    # 先存 LLM 原始结构再叠加显式 columns：缓存键不含 fill_data.columns，
    # 若把叠加后的列绑定存进缓存，后续不带 columns 的调用会继承别人的钉死绑定
    _store_cached_structure(cache_key, structure)
    # 显式 columns 优先于 LLM 推断（调用方已知 schema 时钉死列绑定）
    if fill_data.columns:
        structure.columns = [ColumnBinding(**c) for c in fill_data.columns]
    return {"success": True, "structure": _serialize_structure(structure), "structure_cached": False}


# ============================================================
# 默认 LLM（同步 SDK，子进程安全；测试注入 mock 不走这里）
# ============================================================


def _default_llm(
    prompt: str,
    *,
    enable_thinking: bool = False,
    return_usage: bool = False,
):
    """默认 LLM 调用（deepseek-v4-pro 等思考模型）。

    思考开关统一命名为 enable_thinking（与网关 Provider、settings.llm 同名），
    本函数默认 False（关思考，供 M3 抽取层等确定性场景）；结构分析
    （analyze_structure）因成败关键且版式多变，显式传 True 开启思考。
    思考模型的思考 token 也计入 max_tokens，故 enable_thinking=True 时
    预算自动放大到 65536、超时放宽到 240s，避免截断。

    return_usage=True 时返回 ``(content, usage_dict)`` 而非仅 content（Excel ETL M3
    抽取层需要 usage 做计量上报）；默认 False 完全向后兼容。usage_dict 键与
    OpenAI 兼容接口一致：prompt_tokens / completion_tokens / total_tokens（缺失键补 0），
    并附加归一键：cached_tokens（prompt_tokens_details.cached_tokens /
    prompt_cache_hit_tokens 两种形态统一，缓存计费扣减用）与 model（实际调用
    模型名，计量落库取单价用——provider 可能是 qwen/zhipu，不能假设 deepseek）。
    """
    from src.config.settings import settings
    provider = settings.llm.provider
    # 预算按"开思考×4倍"原则给足：思考 token 计入 max_tokens（deepseek 计费口径），
    # 小预算会被思考吃光致 content 空/JSON 截断（真机事故 2026-08 济南无回复）
    max_tokens = 65536 if enable_thinking else 16384
    timeout = 240.0 if enable_thinking else 120.0

    if provider == "qwen":
        import httpx
        keys = settings.llm.qwen.get_effective_keys()
        if not keys:
            raise ValueError("QWEN API key 未配置")
        model = getattr(settings.llm.qwen, "model", None) or "qwen3.8-flash"
        base_url = getattr(settings.llm.qwen, "base_url", None) or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        api_url = f"{base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "max_tokens": max_tokens,
        }
        # qwen3.x 系列走 OpenAI 兼容接口（原生 Generation 端点不适用），思考开关用 enable_thinking
        if not enable_thinking:
            payload["enable_thinking"] = False
        data = _observed_skill_llm_request(api_url,payload,keys[0],timeout,provider,model)
        content = data["choices"][0]["message"]["content"]
        if return_usage:
            usage = _normalize_usage(data.get("usage"))
            usage["model"] = model
            if data.get("_runner_receipt_id"):
                usage["_runner_receipt_id"] = data["_runner_receipt_id"]
            return content, usage
        return content

    if provider in ("zhipu", "deepseek"):
        import httpx
        cfg = getattr(settings.llm, provider)
        keys = cfg.get_effective_keys()
        if not keys:
            raise ValueError(f"{provider} API key 未配置")
        model = getattr(cfg, "model", None) or ("GLM-5.3-Flash" if provider == "zhipu" else "deepseek-flash")
        base_url = getattr(cfg, "base_url", None)
        if provider == "zhipu":
            base_url = base_url or "https://open.bigmodel.cn/api/paas/v4"
        else:
            base_url = base_url or "https://api.deepseek.com"
        api_url = f"{base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "max_tokens": max_tokens,
        }
        if provider == "deepseek" and not enable_thinking:
            payload["thinking"] = {"type": "disabled"}
        data = _observed_skill_llm_request(api_url,payload,keys[0],timeout,provider,model)
        content = data["choices"][0]["message"]["content"]
        if return_usage:
            usage = _normalize_usage(data.get("usage"))
            usage["model"] = model
            if data.get("_runner_receipt_id"):
                usage["_runner_receipt_id"] = data["_runner_receipt_id"]
            return content, usage
        return content

    raise ValueError(f"不支持的 LLM 提供商: {provider}")


def _observed_skill_llm_request(api_url,payload,key,timeout,provider,model):
    import httpx
    # 2026-10-12 回退 791d1bcd 的半落地改造：其引用的 src.services.llm_model_call
    # 模块从未入库，import 即 ModuleNotFoundError（4 个单元测试失败）。
    # 恢复既有 src.llm.call_observer.observed_call_sync 链路，待 llm_model_call
    # 服务真正落地后再迁移（含 endpoint_url/response_model 观测字段）
    from src.llm.call_observer import observed_call_sync
    def request():
        response = httpx.post(api_url,headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},
                              json=payload,timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return data
    def normalize(data):
        raw = data.get('usage')
        # A missing provider count is unknown, never a fabricated free call.
        usage = dict(raw) if isinstance(raw,dict) and {'prompt_tokens','completion_tokens'} <= raw.keys() else None
        if usage is not None and 'cached_tokens' not in usage:
            details = usage.get('prompt_tokens_details')
            usage['cached_tokens'] = (details.get('cached_tokens',0) if isinstance(details,dict)
                                      else usage.get('prompt_cache_hit_tokens',0))
        return {"usage":usage,
                "request_id":data.get("id","")}
    data = observed_call_sync(request,provider=provider,model=model,kwargs={},normalize=normalize,purpose="skill")
    if isinstance(data.get("usage"),dict) and data["usage"].get("_runner_receipt_id"):
        data["_runner_receipt_id"] = data["usage"]["_runner_receipt_id"]
    return data


def _normalize_usage(raw_usage) -> Dict[str, Any]:
    """OpenAI 兼容接口的 usage dict 容错归一（计量落库用）

    保证三个基础键存在且为 int；缓存命中 token 统一归一到 ``cached_tokens``
    （兼容 qwen/OpenAI 的 ``prompt_tokens_details.cached_tokens`` 与 deepseek 的
    ``prompt_cache_hit_tokens`` 两种形态，计量按缓存单价扣减）。
    """
    usage = dict(raw_usage) if isinstance(raw_usage, dict) else {}
    prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
    completion_tokens = int(usage.get("completion_tokens", 0) or 0)
    cached = usage.get("cached_tokens")
    if not cached:
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if not cached:
        cached = usage.get("prompt_cache_hit_tokens")
    usage["cached_tokens"] = int(cached or 0)
    usage["prompt_tokens"] = prompt_tokens
    usage["completion_tokens"] = completion_tokens
    usage["total_tokens"] = int(usage.get("total_tokens", 0) or 0) or (prompt_tokens + completion_tokens)
    return usage
