"""旧 SheetStructure 填充的确定性渲染与交接结构。"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

from .files import ExcelFileHandler, copy_cell_style


# ============================================================
# 数据契约 / 结构模型（Pydantic）
# ============================================================

from pydantic import BaseModel, Field, model_validator


class _NoneTolerant(BaseModel):
    """LLM 返回的 JSON 常带 null（如无表头的列 header=null）。
    构造前剥离 None 值，让字段走各自默认，避免 pydantic v2 对 str 字段拒收 None。"""

    @model_validator(mode="before")
    @classmethod
    def _drop_none_values(cls, data):
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if v is not None}
        return data


class ColumnBinding(_NoneTolerant):
    """明细列绑定：列号 + 表头 + 绑定的 data.rows 键（None 表示该列不绑键，渲染时清空）"""

    col: int
    header: Optional[str] = None
    bind: Optional[str] = None



class MetaField(_NoneTolerant):
    """顶部信息字段（左右结构：标题在左、值在右）。
    (row, col) 是**标题单元格**（标题文字所在格）；值由渲染器写到标题右侧相邻格。
    LLM 找标题文字天然可靠；让它挑"右侧值格"易错（会把值写进标题格覆盖标题）。
    若值不在标题紧邻右侧（隔列/合并区），用 value_col 显式指定值格列。"""

    row: int
    col: int  # 标题单元格列
    label: Optional[str] = None
    bind: Optional[str] = None
    value_col: Optional[int] = None  # 值单元格列；None 时取 col+1（标题右侧相邻）



class TotalCell(_NoneTolerant):
    """合计区单元格"""

    row: int
    col: int
    label: Optional[str] = None
    bind: Optional[str] = None  # grand_total 或 per_capita 的键；None=未绑定，渲染时清空



class GroupRegion(_NoneTolerant):
    """一个分组明细区 + 其小计行（Phase B）。match 按 data 行字段值归属"""

    name: Optional[str] = None  # 小计行标签，如"房餐车小计"；用作 group_subtotals 的键
    detail_first_row: int = 0
    detail_last_row: int = 0
    detail_template_row: int = 0
    subtotal_row: int = 0  # 0 = 无小计行
    subtotal_col: int = 0
    match: Dict[str, List[str]] = Field(default_factory=dict)  # {field: [values]}


class SheetStructure(BaseModel):
    """analyze_structure 产出的样例结构（瞬态，不持久化）"""

    title: Optional[Dict[str, Any]] = None  # {row, col, merge?}
    meta_fields: List[MetaField] = Field(default_factory=list)
    columns: List[ColumnBinding] = Field(default_factory=list)
    # 单明细区（Phase A 兼容 / 无分组时 fallback）
    detail_first_row: int = 0
    detail_last_row: int = 0  # 样例明细区末行（含），K = last - first + 1
    detail_template_row: int = 0  # 插入新行时复制样式的模板行
    # 多分组（Phase B）：非空时优先于单明细区
    groups: List[GroupRegion] = Field(default_factory=list)
    totals: List[TotalCell] = Field(default_factory=list)



class FillData(BaseModel):
    """fill_with_sample 的 data 参数：领域无关"""

    rows: List[Dict[str, Any]] = Field(default_factory=list)
    meta: Dict[str, Any] = Field(default_factory=dict)
    title: Optional[Any] = None  # 大标题（写入样例标题格，如 A1）；未传时保留样例原标题
    columns: Optional[List[Dict[str, Any]]] = None  # 显式列绑定（可选，优先于 LLM 推断）
    group_subtotals: Dict[str, Any] = Field(default_factory=dict)
    totals: Dict[str, Any] = Field(default_factory=dict)
    # totals 形如 {"grand_total": 10230, "per_capita": {"人均": 2280}}
    # 所有将写入单元格的值必须是标量（per_capita 的值同理）；按列/档位分列的
    # 合计没有嵌套表达方式，须拆成独立标量键（_validate_cell_scalars 前置拦截）


def _validate_cell_scalars(fill_data: "FillData") -> Optional[str]:
    """校验所有将写入单元格的值均为标量（openpyxl 只接受 str/int/float/bool/None）。

    嵌套 dict/list 直达 cell.value 会抛 "Cannot convert ... to Excel"（线上事故：
    交叉表合计按列分档传了嵌套 dict）。在 LLM 结构分析前拦截，返回带拆平指引的
    错误消息，调用方 Agent 按提示修正 data 即可重试自愈。返回 None 表示通过。
    """
    def check(path: str, value) -> Optional[str]:
        if value is None or isinstance(value, (str, int, float, bool)):
            return None
        kind = "dict" if isinstance(value, dict) else type(value).__name__
        return (
            f"data.{path} 的值必须是标量（单元格只能填 str/int/float/bool），实际是 {kind}。"
            "请拆平后重试：按列/档位分列的数值拆成独立标量键"
            "（如 合计_档位A:{'档位一':9520,'档位二':10560} 拆成 "
            "合计_档位A_档位一:9520、合计_档位A_档位二:10560），"
            "多值明细转为多行放入 rows"
        )

    err = check("title", fill_data.title)
    if err:
        return err
    for k, v in (fill_data.meta or {}).items():
        err = check(f"meta.{k}", v)
        if err:
            return err
    for idx, row in enumerate(fill_data.rows, 1):
        for k, v in row.items():
            err = check(f"rows[{idx}].{k}", v)
            if err:
                return err
    for k, v in (fill_data.group_subtotals or {}).items():
        err = check(f"group_subtotals.{k}", v)
        if err:
            return err
    for k, v in (fill_data.totals or {}).items():
        if k == "per_capita" and isinstance(v, dict):
            for pk, pv in v.items():
                err = check(f"totals.per_capita.{pk}", pv)
                if err:
                    return err
        else:
            err = check(f"totals.{k}", v)
            if err:
                return err
    return None



# ============================================================
# 渲染（行数不匹配 + 样式保留 + 合并重锚定）
# ============================================================


def _snapshot_merges(ws) -> List[Tuple[int, int, int, int]]:
    return [(mr.min_col, mr.min_row, mr.max_col, mr.max_row) for mr in ws.merged_cells.ranges]


def _copy_row_format(ws, src_row: int, dst_row: int, max_col: int):
    """复制整行格式：单元格样式 + 行高 + 隐藏状态（用于插入的新行）"""
    for col in range(1, max_col + 1):
        src_cell = ws.cell(row=src_row, column=col)
        dst_cell = ws.cell(row=dst_row, column=col)
        if src_cell.has_style:
            copy_cell_style(src_cell, dst_cell)
    src_dim = ws.row_dimensions[src_row]
    dst_dim = ws.row_dimensions[dst_row]
    if src_dim.height is not None:
        dst_dim.height = src_dim.height
    dst_dim.hidden = src_dim.hidden


def _effective_groups(structure: SheetStructure) -> List[GroupRegion]:
    """生效的分组列表：有 groups 用 groups；否则用单明细区合成一个无小计的组"""
    if structure.groups:
        return structure.groups
    if structure.detail_first_row > 0 and structure.detail_last_row >= structure.detail_first_row:
        return [GroupRegion(
            name="_default",
            detail_first_row=structure.detail_first_row,
            detail_last_row=structure.detail_last_row,
            detail_template_row=structure.detail_template_row or structure.detail_first_row,
        )]
    return []


def _row_matches_group(row: Dict[str, Any], g: GroupRegion) -> bool:
    """行是否归属该分组：row['group']==name 或 match 中某字段值命中"""
    if g.name and row.get("group") == g.name:
        return True
    for field, values in (g.match or {}).items():
        if row.get(field) in values:
            return True
    return False


def _assign_rows(rows: List[Dict[str, Any]], groups: List[GroupRegion]) -> Tuple[Dict[str, List], List]:
    """把 data.rows 按分组规则分配。返回 (assigned, unmatched)。
    单组且无 match 规则时全部归该组。"""
    assigned = {g.name: [] for g in groups}
    unmatched = []
    single_no_match = len(groups) == 1 and not groups[0].match and groups[0].name == "_default"
    for row in rows:
        if single_no_match:
            assigned[groups[0].name].append(row)
            continue
        placed = False
        for g in groups:
            if _row_matches_group(row, g):
                assigned[g.name].append(row)
                placed = True
                break
        if not placed:
            unmatched.append(row)
    if unmatched and groups:
        # 不丢弃：未匹配行并入第一个分组（避免静默丢数据）
        for row in unmatched:
            assigned[groups[0].name].append(row)
    return assigned, unmatched


def _compute_plan(structure: SheetStructure, data: FillData):
    """计算渲染计划。返回 (groups, assigned, plan, unmatched, min_col, max_col, bound_by_col)。
    plan = [(group, rows, delta)]，delta = M_group - K_group。"""
    groups = _effective_groups(structure)
    assigned, unmatched = _assign_rows(data.rows, groups)
    plan = []
    for g in groups:
        K = g.detail_last_row - g.detail_first_row + 1
        rows = assigned.get(g.name, [])
        plan.append((g, rows, len(rows) - K))
    min_col, max_col, bound_by_col = _column_span(structure)
    return groups, assigned, plan, unmatched, min_col, max_col, bound_by_col


def _final_row(orig_row: int, plan) -> int:
    """原始行号 → 渲染后行号：累加所有"末行在 orig_row 上方"的分组的 delta。
    因为分组自下而上增删，某分组的增删只影响其下方的行。"""
    return orig_row + sum(delta for (g, _rows, delta) in plan if g.detail_last_row < orig_row)


def _is_intra_detail(min_row: int, max_row: int, groups: List[GroupRegion]) -> bool:
    """合并范围是否完全落在某分组的明细区内（这类合并在行数变化后无法简单平移，本期丢弃避免错乱）"""
    for g in groups:
        if g.detail_first_row <= min_row and max_row <= g.detail_last_row:
            return True
    return False


def _row_was_deleted(orig_row: int, plan) -> bool:
    """orig_row 是否落在某个收缩分组被删除的尾部区间（这些行已不存在，恢复行高时跳过）"""
    for g, rows, delta in plan:
        if delta < 0:
            m_g = len(rows)
            if g.detail_first_row + m_g <= orig_row <= g.detail_last_row:
                return True
    return False


def _subtotal_hits_residue(final_r: int, plan) -> bool:
    """小计最终行 final_r 是否撞上某分组**最终**明细行区（列式小计误判为行式 subtotal_row 的症状）。

    fill_template 防御用：合法行式小计在本组明细下方独立成行，经 _final_row 重映射后
    不可能落进任何分组的最终明细区；列式小计（小计与明细同行、靠竖向合并显示）被误判
    成 subtotal_row 时，其"小计行"本就是明细行，重映射后必然与（本组或别组的）明细行
    重叠，写入会覆盖明细数据并触发 _verify_render"渲染不一致"硬报错。命中即由调用方
    跳过写入（该格已是明细数据或已清空）。

    注意不能拿"收缩组被删尾行的最终坐标"做判据：删行后下方内容整体上移，被删行的
    最终坐标恰好被合法小计行本身占据——按最终坐标比对会误杀所有收缩组的合法小计。
    """
    for g, rows, _delta in plan:
        if not rows:
            continue
        first_final = _final_row(g.detail_first_row, plan)
        last_final = first_final + len(rows) - 1
        if first_final <= final_r <= last_final:
            return True
    return False


def _compute_final_merges(saved, plan, groups) -> List[Tuple[int, int, int, int]]:
    """行增删后计算合并区的最终坐标（按 _final_row 平移）。
    返回 [(min_col, min_row, max_col, max_row), ...] 最终坐标。

    明细区内的合并（横向单行如备注 G4:J4、竖向跨多行如类别 A4:A7）行数随数据增删而变化、
    无法逐个平移，这里一律丢弃，改由填充后的 _apply_detail_row_merges（横向按列模式应用到
    每个最终明细行，含插入的新行）与 _apply_vertical_merges（竖向按相邻相同值合并）重建。
    """
    out = []
    for min_col, min_row, max_col, max_row in saved:
        if _is_intra_detail(min_row, max_row, groups):
            continue
        nr1 = _final_row(min_row, plan)
        nr2 = _final_row(max_row, plan)
        if nr1 <= 0 or nr2 <= 0:
            continue
        out.append((min_col, nr1, max_col, nr2))
    return out


def _apply_merges(ws, final_merges):
    """按最终坐标重新合并"""
    for min_col, min_row, max_col, max_row in final_merges:
        a = f"{get_column_letter(min_col)}{min_row}"
        b = f"{get_column_letter(max_col)}{max_row}"
        try:
            ws.merge_cells(f"{a}:{b}")
        except Exception as e:
            logger.debug(f"[excel_template_ai] 合并重锚定跳过 {a}:{b}: {e}")


def _mergeable_value(v) -> Any:
    """归一化单元格值用于"相邻相同"比较：None/空串视为 None（空值不参与合并）。"""
    if v is None or v == "":
        return None
    return v


def _collect_vmerge_cols(active_merges, groups) -> set:
    """识别样例中"明细区内竖向合并"的列：这类合并表示该列同组值相同、需合并居中显示
    （如分组类别列 A4:A5 合并成"住宿"）。条件：单列(min_col==max_col) + 跨多行
    (min_row<max_row) + 完全落在某分组明细区内。这些合并在 _compute_final_merges
    里会被丢弃（明细区行数变化无法平移），改由 _apply_vertical_merges 填充后按值合并。"""
    cols = set()
    for min_col, min_row, max_col, max_row in active_merges:
        if min_col != max_col or min_row >= max_row:
            continue
        if _is_intra_detail(min_row, max_row, groups):
            cols.add(min_col)
    return cols


def _normalize_vmerge_styles(ws, vmerge_cols: set, saved_merges, groups):
    """竖向合并列（如成本类别 A 列）样式归一：把整列每个明细格统一成"类别锚点"样式。

    样例里竖向合并的锚点格（每组首行）是粗体/居中的类别样式，续行格是默认样式（合并后
    不可见所以无所谓）。但填充时数据值可能落到续行格上，导致同列类别值样式不一致——
    有的行继承了锚点样式（粗体）、有的继承了续行样式（普通），视觉上乱。这里在增删行前
    把每个明细格都复制"该列首个竖向合并锚点"的样式，保证整列统一。必须在 unmerge 之后、
    增删行之前调用：unmerge 后单元格样式可写；此时还在原始行号上，锚点行号有效。
    """
    if not vmerge_cols:
        return
    # 每列取首个竖向合并锚点行作为类别样式基准
    anchor_by_col = {}
    for col in vmerge_cols:
        for min_col, min_row, max_col, max_row in saved_merges:
            if min_col == max_col == col and min_row < max_row and _is_intra_detail(min_row, max_row, groups):
                anchor_by_col[col] = min_row
                break
    for col, anchor_row in anchor_by_col.items():
        src = ws.cell(row=anchor_row, column=col)
        if not src.has_style:
            continue
        for g in groups:
            for r in range(g.detail_first_row, g.detail_last_row + 1):
                if r == anchor_row:
                    continue
                copy_cell_style(src, ws.cell(row=r, column=col))


def _apply_vertical_merges(ws, vmerge_cols: set, plan):
    """对需竖向合并的列，在每个分组明细最终范围内，把上下相邻且值相同(非空)的单元格
    合并并居中。只在组内合并、不跨组；空值不合并；单行不合并。

    样例的竖向合并只起"指示作用"——告诉渲染器"这列要按相邻相同值合并"；合并的实际
    行范围由填充后的真实数据决定（M 行可能比样例 K 行多/少），不照搬样例合并范围。
    """
    if not vmerge_cols:
        return
    for g, rows, _delta in plan:
        if not rows:
            continue
        first_final = _final_row(g.detail_first_row, plan)
        last_final = first_final + len(rows) - 1
        for col in sorted(vmerge_cols):
            seg_start = first_final
            for r in range(first_final, last_final + 1):
                cur = _mergeable_value(ws.cell(row=r, column=col).value)
                nxt = _mergeable_value(ws.cell(row=r + 1, column=col).value) if r < last_final else None
                if cur is not None and cur == nxt:
                    continue  # 仍在同一段相同值
                # 段 [seg_start, r] 结束（cur 为该段值）
                if r > seg_start:  # 至少 2 行才合并
                    a = f"{get_column_letter(col)}{seg_start}"
                    b = f"{get_column_letter(col)}{r}"
                    try:
                        ws.merge_cells(f"{a}:{b}")
                        anchor = ws.cell(row=seg_start, column=col)
                        prev_wrap = anchor.alignment.wrap_text if anchor.alignment else False
                        anchor.alignment = Alignment(
                            horizontal="center", vertical="center", wrap_text=prev_wrap,
                        )
                    except Exception as e:
                        logger.debug(f"[excel_template_ai] 竖向合并跳过 {a}:{b}: {e}")
                seg_start = r + 1


def _collect_hmerge_patterns(saved_merges, groups) -> set:
    """识别明细区内"横向单行合并"的列模式（如备注列 G4:J4 = (7,10)）。
    这类合并是**每行的版式模式**：明细区每行都该这样跨列（备注文字横跨到 J）。
    行数随数据增删变化（M>K 会插入新行），无法逐个平移，改为按列模式应用到每个最终明细行。"""
    patterns = set()
    for min_col, min_row, max_col, max_row in saved_merges:
        if min_row == max_row and min_col < max_col and _is_intra_detail(min_row, max_row, groups):
            patterns.add((min_col, max_col))
    return patterns


def _apply_detail_row_merges(ws, patterns: set, plan):
    """对每个最终明细行（含插入的新行）应用横向合并列模式（备注跨列等）。
    样例的横向合并表示"这一列范围在该行要合并"，每个明细行——无论来自样例还是新插入——
    都套用同一模式，保证版式一致。值已在锚点（最左列），merge_cells 保留锚点值。"""
    if not patterns:
        return
    for g, rows, _delta in plan:
        if not rows:
            continue
        first_final = _final_row(g.detail_first_row, plan)
        last_final = first_final + len(rows) - 1
        for r in range(first_final, last_final + 1):
            for c1, c2 in sorted(patterns):
                a = f"{get_column_letter(c1)}{r}"
                b = f"{get_column_letter(c2)}{r}"
                try:
                    ws.merge_cells(f"{a}:{b}")
                except Exception as e:
                    logger.debug(f"[excel_template_ai] 横向合并跳过 {a}:{b}: {e}")


def _anchor_for(row: int, col: int, final_merges) -> Tuple[int, int]:
    """(row,col) 所在合并区的锚点（左上格）；不在任何合并区则返回自身。
    值必须写到锚点，否则合并区显示锚点值、非锚点格只读。"""
    for min_col, min_row, max_col, max_row in final_merges:
        if min_row <= row <= max_row and min_col <= col <= max_col:
            return (min_row, min_col)
    return (row, col)


def _set_value(ws, row: int, col: int, value, final_merges):
    """写值到 (row,col) 所在合并区的锚点（避免 MergedCell 只读报错 + 值落在非锚点被隐藏）。"""
    r, c = _anchor_for(row, col, final_merges)
    ws.cell(row=r, column=c).value = value


def _meta_value_col(mf: MetaField, final_merges) -> int:
    """meta 值单元格列：显式 value_col 优先；否则 = 标题视觉范围右侧 +1
    （标题本身是合并区时取合并区 max_col+1，否则标题 col+1）。
    避免 col+1 落到"合并标题"的非锚点格上导致值覆盖标题。"""
    if mf.value_col:
        return mf.value_col
    end = mf.col
    for min_col, min_row, max_col, max_row in final_merges:
        if min_row <= mf.row <= max_row and min_col <= mf.col <= max_col:
            end = max_col
            break
    return end + 1


def _resolve_subtotal(g: GroupRegion, data: FillData, rows: List[Dict[str, Any]],
                      bound_by_col: Dict[int, Optional[str]]) -> Any:
    """分组小计值：优先 data.group_subtotals[name]；否则按 subtotal_col 对应键数值求和；都没有返回 None（清空）"""
    if g.name and g.name in (data.group_subtotals or {}):
        return data.group_subtotals[g.name]
    if g.subtotal_col:
        bind = bound_by_col.get(g.subtotal_col)
        if bind:
            total, found = 0.0, False
            for r in rows:
                v = r.get(bind)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total += v
                    found = True
            if found:
                return round(total, 2)
    return None


def _column_span(structure: SheetStructure) -> Tuple[int, int, Dict[int, Optional[str]]]:
    """明细列跨度 + 每列的绑定键。未列出的列（跨度内空隙）bind 为 None → 渲染时清空。
    保证整个明细列范围无残留，即使 structure.columns 只列了部分列。"""
    if not structure.columns:
        return (0, 0, {})
    cols = [c.col for c in structure.columns]
    bound_by_col = {c.col: c.bind for c in structure.columns}
    return min(cols), max(cols), bound_by_col


def _write_detail_row(ws, row: int, min_col: int, max_col: int,
                      bound_by_col: Dict[int, Optional[str]], row_data: Dict[str, Any],
                      final_merges):
    """写一行明细：跨度内每列按绑定写值或清空（bind 为 None / 键缺失 → 清空）。
    通过 _set_value 写到合并区锚点，避免 MergedCell 只读 + 值落非锚点被隐藏。"""
    for col in range(min_col, max_col + 1):
        bind = bound_by_col.get(col)
        value = row_data[bind] if (bind and bind in row_data) else None
        _set_value(ws, row, col, value, final_merges)


def _render(ws, structure: SheetStructure, data: FillData) -> int:
    """渲染到 ws（已克隆样例）。支持多分组，每组独立行数不匹配处理。
    分组自下而上增删，行号按 _final_row 重映射。返回填充的明细总行数。"""
    groups, assigned, plan, unmatched, min_col, max_col, bound_by_col = _compute_plan(structure, data)
    if unmatched:
        logger.warning(f"[excel_template_ai] {len(unmatched)} 行未匹配任何分组，并入首组: "
                       f"{[r.get('group') or r.get('category') for r in unmatched[:3]]}")
    if not groups:
        raise ValueError("结构无明细区（既无 groups 也无 detail_first_row）")

    fmt_max_col = max([c.col for c in structure.columns], default=ws.max_column)

    # 1. 快照合并 + 行维度。**只解除"明细区及以下"的合并**（这些受增删影响或需要写入）；
    #    明细区以上（标题/meta）的横向合并若没内容要填，保持不动——避免被解除后没还原。
    #    阈值 = 首个分组明细首行；max_row < 阈值的合并在标题/meta 区，一律不碰。
    saved_merges = _snapshot_merges(ws)
    threshold = min((g.detail_first_row for g in groups), default=1)
    active_merges = [m for m in saved_merges if m[3] >= threshold]  # m=(min_col,min_row,max_col,max_row)
    # 同步快照行维度：openpyxl insert/delete_rows 不平移 row_dimensions，
    # 导致插入/删除点下方已存在的行（小计/合计等）行高丢失——这里先存后恢复。
    saved_dims = [(r, dim.height, dim.hidden)
                  for r, dim in ws.row_dimensions.items()
                  if dim.height is not None or dim.hidden]
    for mr in list(ws.merged_cells.ranges):
        if mr.max_row >= threshold:
            ws.unmerge_cells(str(mr))

    # 1.5 竖向合并列样式归一（在原始行号上、增删行前）：成本类别列整列统一成锚点样式，
    #     否则数据值落到样例续行格（默认样式）上会让同列类别值有的粗体有的不粗体。
    vmerge_cols = _collect_vmerge_cols(saved_merges, groups)
    _normalize_vmerge_styles(ws, vmerge_cols, saved_merges, groups)

    # 2. 分组自下而上增删（用原始坐标；下方分组已处理不影响上方分组坐标）
    for g, rows, delta in reversed(plan):
        if delta > 0:
            ws.insert_rows(g.detail_last_row + 1, amount=delta)
            tmpl = g.detail_template_row or g.detail_first_row
            for i in range(delta):
                _copy_row_format(ws, tmpl, g.detail_last_row + 1 + i, fmt_max_col)
        elif delta < 0:
            M_g = len(rows)
            ws.delete_rows(g.detail_first_row + M_g, amount=-delta)  # 删除该组明细末尾 |delta| 行

    # 2.5 恢复行维度到偏移后位置（跳过被删除的样例行）
    for orig_row, height, hidden in saved_dims:
        if _row_was_deleted(orig_row, plan):
            continue
        new_row = _final_row(orig_row, plan)
        if new_row <= 0:
            continue
        dim = ws.row_dimensions[new_row]
        if height is not None:
            dim.height = height
        if hidden:
            dim.hidden = hidden

    # 3. 合并区最终坐标：
    #    final_merges = 全部合并（含未解除的标题/meta 合并）按 _final_row 平移——供 _set_value/
    #      _meta_value_col 定位锚点/值列（meta 区合并没有解除，但查它才能把值写到正确锚点）。
    #    active_final = 仅"被解除过的"明细区及以下合并——只有这些需要重新应用（标题/meta 未解除，
    #      不能再 merge 一次，否则 openpyxl 报已合并）。
    final_merges = _compute_final_merges(saved_merges, plan, groups)
    active_final = _compute_final_merges(active_merges, plan, groups)

    # 4-7. 填数据（此时所有合并已解除、单元格可写；用 _set_value 把值写到合并区锚点，
    #     这样合并重新应用后值显示在锚点，不会落到只读的非锚点格）
    # 4. 填各分组明细
    for g, rows, _delta in plan:
        first_final = _final_row(g.detail_first_row, plan)
        for i, row_data in enumerate(rows):
            _write_detail_row(ws, first_final + i, min_col, max_col, bound_by_col, row_data, final_merges)

    # 5. 填各分组小计（位于该组明细下方，按 _final_row 重映射；无值则清空防残留）
    for g, rows, _delta in plan:
        if g.subtotal_row and g.subtotal_col:
            r = _final_row(g.subtotal_row, plan)
            # 防御：小计最终行若撞上某分组最终明细区（列式小计误判为行式 subtotal_row 的典型症状），
            # 跳过写入避免覆盖明细数据、触发"渲染不一致"硬报错（该格已是明细行数据）
            if _subtotal_hits_residue(r, plan):
                logger.warning(
                    f"[excel_template_ai] 跳过分组 {g.name!r} 小计：最终行 R{r} 落入收缩组残留区，"
                    f"疑似列式小计被误判为 subtotal_row"
                )
                continue
            _set_value(ws, r, g.subtotal_col, _resolve_subtotal(g, data, rows, bound_by_col), final_merges)

    # 5.5 写大标题：structure.title 定位标题格，值取 data.title（兼容 meta["标题"]）。
    #     之前渲染器从不写标题格，样例残留标题（如旧产品名）会原样带入成品；
    #     调用方未传 title 时保留样例原标题。标题区合并未解除，_set_value 落锚点。
    title_value = data.title if data.title is not None else (data.meta or {}).get("标题")
    if structure.title and title_value is not None:
        _set_value(ws, structure.title["row"], structure.title["col"], title_value, final_merges)

    # 6. 填顶部 meta（左右结构：标题在 mf.col，值写到标题视觉范围右侧；标题合并时取合并区右侧+1）
    for mf in structure.meta_fields:
        if not mf.bind:
            continue
        value_col = _meta_value_col(mf, final_merges)
        _set_value(ws, mf.row, value_col, data.meta.get(mf.bind), final_merges)

    # 7. 填合计区（位于所有分组下方，按 _final_row 重映射；无值 → 清空防样例残留）
    for t in structure.totals:
        r = _final_row(t.row, plan)
        _set_value(ws, r, t.col, _resolve_total_value(t.bind, data.totals), final_merges)

    # 8. 最后才重新合并——只重应用"被解除过的"明细区及以下合并（标题/meta 区合并从未解除，不动）
    _apply_merges(ws, active_final)

    # 9. 竖向合并：样例明细区内"同组值列"（如分组类别列 A4:A5）按相邻相同值合并居中。
    #    这类合并在第3步被 _compute_final_merges 丢弃（明细区行数变化无法平移），
    #    改为填充后按实际值重新合并——结果即"同组相邻相同值合并居中显示"。
    #    vmerge_cols 已在 1.5 步算过（样式归一用），这里直接复用。
    _apply_vertical_merges(ws, vmerge_cols, plan)

    # 10. 横向合并：样例明细区内"每行跨列"模式（如备注列 G:J）应用到每个最终明细行。
    #     同样在第3步被丢弃，这里按列模式重建——含插入的新行，保证每行版式一致。
    hmerge_patterns = _collect_hmerge_patterns(saved_merges, groups)
    _apply_detail_row_merges(ws, hmerge_patterns, plan)

    return len(data.rows)


def _resolve_total_value(bind: str, totals: Dict[str, Any]) -> Any:
    """从 data.totals 解析合计值。bind='grand_total' 取标量；否则当 per_capita 键"""
    if not bind:
        return None
    if bind in totals:
        return totals[bind]
    per_capita = totals.get("per_capita") or {}
    if isinstance(per_capita, dict) and bind in per_capita:
        return per_capita[bind]
    return None


# ============================================================
# 不变式校验
# ============================================================


def _effective_value(ws, row: int, col: int):
    """读单元格"有效值"：合并区内的非锚点格读锚点值（openpyxl 合并后非锚点 value=None，
    但语义上它显示的是锚点值）。_verify_render 用它避免把"合并隐藏的非锚点格"误判为残留。"""
    for mr in ws.merged_cells.ranges:
        if mr.min_row <= row <= mr.max_row and mr.min_col <= col <= mr.max_col:
            return ws.cell(row=mr.min_row, column=mr.min_col).value
    return ws.cell(row=row, column=col).value


def _is_non_anchor_merged(ws, row: int, col: int) -> bool:
    """(row,col) 是否落在某个合并区内但不是锚点（左上格）。这些格的显示值归锚点，
    verify 不应独立校验——否则横向合并（如备注 G:J）跨进列跨度时，非锚点格读到的
    锚点值会被误判为"该未绑定列的残留"。锚点格自身会被单独校验。"""
    for mr in ws.merged_cells.ranges:
        if mr.min_row <= row <= mr.max_row and mr.min_col <= col <= mr.max_col:
            return not (row == mr.min_row and col == mr.min_col)
    return False


def _verify_render(ws, structure: SheetStructure, data: FillData):
    """断言输出明细区严格等于 data（→ 无样例残留）。

    逐分组、按 _final_row 定位，跨度内每个明细单元格必须等于 data 值或为空。
    合并区单元格用 _effective_value 读有效值（锚点值），避免竖向合并后非锚点格
    value=None 被误判为不一致；合并区内的非锚点格直接跳过（值归锚点，锚点格单独校验）。
    """
    groups, assigned, plan, _unmatched, min_col, max_col, bound_by_col = _compute_plan(structure, data)
    if min_col == 0 or not groups:
        return
    for g, rows, _delta in plan:
        first_final = _final_row(g.detail_first_row, plan)
        for i, row_data in enumerate(rows):
            for col in range(min_col, max_col + 1):
                rcell = first_final + i
                if _is_non_anchor_merged(ws, rcell, col):
                    continue  # 合并区非锚点格：显示值归锚点，锚点格会在自身位置被校验
                cell_val = _effective_value(ws, rcell, col)
                bind = bound_by_col.get(col)
                expected = row_data.get(bind) if bind else None
                if expected is None:
                    if cell_val not in (None, ""):
                        raise AssertionError(
                            f"样例残留: R{rcell}C{col} 应为空，实际={cell_val!r}"
                        )
                elif cell_val != expected:
                    raise AssertionError(
                        f"渲染不一致: R{rcell}C{col} 期望={expected!r} 实际={cell_val!r}"
                    )


# ============================================================
# 覆盖分析（供调用方提示用户：哪些数据没用上、哪些模板字段没给值）
# ============================================================


def _analyze_coverage(structure: SheetStructure, data: FillData) -> Tuple[List[str], List[Dict[str, Any]]]:
    """分析"用户数据 ↔ 模板字段"的覆盖关系，供调用方提示用户。

    返回 (unused_data_keys, missing_fields)：
    - unused_data_keys：用户提供了但模板没有对应位置的数据键。这些键不会被填（避免硬塞到错列），
      告诉用户"这些没填进去"，免得用户以为数据丢了。
    - missing_fields：模板里要填但用户没给值的字段。这些会被清空（不残留样例示例值），
      告诉用户"模板还需要这些"以便补全。
    """
    used_row = {c.bind for c in structure.columns if c.bind}
    used_meta = {m.bind for m in structure.meta_fields if m.bind}
    used_total = {t.bind for t in structure.totals if t.bind}

    # 未使用的数据键（用户给了但模板没位置）
    unused: List[str] = []
    row_keys = {k for row in data.rows for k in row.keys()}
    unused.extend(sorted(row_keys - used_row))
    # title 已被写入标题格（data.title 优先，fallback meta["标题"]），不算 unused
    title_consumed = {"标题"} if structure.title and data.title is None else set()
    unused.extend(f"meta:{k}" for k in sorted(set(data.meta or {}) - used_meta - title_consumed))
    total_provided = set(data.totals or {})
    per_capita = (data.totals or {}).get("per_capita")
    if isinstance(per_capita, dict):
        total_provided |= set(per_capita.keys())
    for k in sorted(total_provided - used_total - {"per_capita"}):
        unused.append(f"totals:{k}")

    # 缺失的模板字段（模板要填但没给值 → 会被清空）
    missing: List[Dict[str, Any]] = []
    for m in structure.meta_fields:
        if m.bind and (not data.meta or data.meta.get(m.bind) in (None, "")):
            missing.append({"type": "meta", "bind": m.bind, "label": m.label})
    for t in structure.totals:
        if t.bind and _resolve_total_value(t.bind, data.totals or {}) is None:
            missing.append({"type": "total", "bind": t.bind, "label": t.label})
    for c in structure.columns:
        # 该列绑定键在所有数据行中都不存在 → 整列空白
        if c.bind and not any(c.bind in row for row in data.rows):
            missing.append({"type": "column", "bind": c.bind, "label": c.header})
    return unused, missing


# ============================================================
# 对外入口
# ============================================================


def _detect_unmapped_numeric_rows(
    ws, structure: "SheetStructure", data: "FillData", limit: int = 20,
    max_scan_rows: int = 5000,
) -> List[int]:
    """渲染后检测「含数值但结构未映射」的行（模板其他档位/区块的示例数据残留）。

    背景（2026-11-18 聊易 trace tr_runner_2f6d4b579c2f4811813b287e053fbb2d）：
    多档位模板只识别并填充了 A 档明细区，B/C 档示例数据原样保留；_verify_render
    只校验已绑定区，调用方必须再 read 一次才发现，随后整表重填（多耗 ~79s）。
    这里把「未绑定行 + ≥2 个数值」作为提示返回，调用方一次决策即可。

    纯启发式提示，不改文件，也不保证穷尽：
    - 绑定区按渲染计划（_final_row）换算到输出坐标后整行视为已映射；
    - 模板自带的表头档位/固定数值行可能被列出（message 已注明可忽略）；
    - 每行仅 1 个数值的残留（如只填单价列）不在本提示范围；
    - 只检查 active 工作表，扫描上限 max_scan_rows 行防病态模板。
    任何异常返回空列表——提示能力绝不能影响填充本身。
    """
    try:
        groups, _assigned, plan, _unmatched, _min_col, _max_col, _bound = _compute_plan(structure, data)

        bound_rows = set()
        title = structure.title
        if isinstance(title, dict):
            try:
                title_row = int(title.get("row") or 0)
            except (TypeError, ValueError):
                title_row = 0
            if title_row > 0:
                bound_rows.add(title_row)
        for mf in structure.meta_fields:
            bound_rows.add(mf.row)  # 标题格与右侧值格同行
        for g, rows, _delta in plan:
            if rows:
                first_final = _final_row(g.detail_first_row, plan)
                bound_rows.update(range(first_final, first_final + len(rows)))
            if g.subtotal_row:
                bound_rows.add(_final_row(g.subtotal_row, plan))
        for t in structure.totals:
            bound_rows.add(_final_row(t.row, plan))

        hits: List[int] = []
        max_row = min(int(getattr(ws, "max_row", 0) or 0), max_scan_rows)
        # 列范围以结构列跨度为准加余量并封顶：openpyxl 的 ws.max_column 可能被远处
        # 带格式单元格撑到上万列，逐行实例化 Cell 会让检测本身变成 CPU/内存热点
        # （与"降耗时"目标相反）。values_only 遍历不构造 Cell 对象。
        span_max = max(
            (int(c.col) for c in structure.columns if getattr(c, "col", None)), default=0
        )
        max_col = min(max(span_max + 4, 20), 256)
        for r, values in enumerate(
            ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col, values_only=True), start=1
        ):
            if r in bound_rows:
                continue
            numeric = 0
            for v in values:
                if isinstance(v, bool):
                    continue
                if isinstance(v, (int, float)):
                    numeric += 1
                elif isinstance(v, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", v.strip()):
                    numeric += 1
            if numeric >= 2:
                hits.append(r)
                if len(hits) >= limit:
                    break
        return hits
    except Exception as e:
        logger.debug(f"[excel_template_ai] 未映射数值行检测跳过: {e}")
        return []


def _format_row_ranges(rows: List[int]) -> str:
    """行号压缩为区间文本（如 16-20、23），仅用于提示。"""
    if not rows:
        return ""
    parts: List[str] = []
    start = prev = rows[0]
    for r in rows[1:]:
        if r == prev + 1:
            prev = r
            continue
        parts.append(f"{start}" if start == prev else f"{start}-{prev}")
        start = prev = r
    parts.append(f"{start}" if start == prev else f"{start}-{prev}")
    return "、".join(parts)


def render_with_structure(
    sample_file_path: str,
    data: Any,
    structure: Any,
    output_name: Optional[str] = None,
    output_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """fill_template 拆分第二段：按已分析结构渲染（纯 openpyxl，零 LLM）。

    structure 接受 SheetStructure 或其序列化 dict（远程调用的 JSON 交接形态）。
    本函数可整体运行在重工具容器（纯计算、无凭证依赖，§7）。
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

    if isinstance(structure, SheetStructure):
        sheet_structure = structure
    else:
        try:
            sheet_structure = _deserialize_structure(structure)
        except Exception as e:
            logger.opt(exception=True).error(f"[excel_template_ai] 结构反序列化失败: {e}")
            return {"success": False, "error": f"结构描述无效: {e}"}

    wb, _ = ExcelFileHandler.copy_and_open(sample_file_path)
    try:
        ws = wb.active
        rows_rendered = _render(ws, sheet_structure, fill_data)
        _verify_render(ws, sheet_structure, fill_data)  # fail-loud：残留即 bug
        unmapped_rows = _detect_unmapped_numeric_rows(ws, sheet_structure, fill_data)

        output_name = output_name or (src.stem + "_filled.xlsx")
        save_result = ExcelFileHandler.save_temp(wb, file_name=output_name, output_dir=output_dir)
    finally:
        wb.close()

    unused, missing = _analyze_coverage(sheet_structure, fill_data)
    notes = []
    if unused:
        notes.append(f"以下数据未找到模板对应位置，已忽略：{', '.join(unused)}")
    if missing:
        labels = [f"{m.get('label') or m.get('bind')}" for m in missing]
        notes.append(f"模板中以下字段未提供数据，已清空：{', '.join(labels)}")
    if unmapped_rows:
        notes.append(
            f"输出文件第 {_format_row_ranges(unmapped_rows)} 行含未映射的数值（未纳入本次 data 填充）："
            "可能是其他档位/区块的旧示例，也可能是模板自带的档位表头、说明或固定数值。"
            "是否处理由业务要求决定：用户要求处理的区块可补全 data 或用修改类指令更新；"
            "模板固定内容或用户未要求改动的区块保持原样即可，不要为改而改"
        )

    save_result.update({
        "success": True,
        "rows_rendered": rows_rendered,
        "inferred_structure": _serialize_structure(sheet_structure),
        "unused_data_keys": unused,
        "missing_fields": missing,
        "unmapped_numeric_rows": unmapped_rows,
        "message": "；".join(notes) if notes else f"已填充 {rows_rendered} 行",
    })
    return save_result


def _serialize_structure(s: SheetStructure) -> Dict[str, Any]:
    return {
        "title": s.title,
        "meta_fields": [m.model_dump() if hasattr(m, "model_dump") else m.dict() for m in s.meta_fields],
        "columns": [c.model_dump() if hasattr(c, "model_dump") else c.dict() for c in s.columns],
        "detail_first_row": s.detail_first_row,
        "detail_last_row": s.detail_last_row,
        "detail_template_row": s.detail_template_row,
        "groups": [g.model_dump() if hasattr(g, "model_dump") else g.dict() for g in s.groups],
        "totals": [t.model_dump() if hasattr(t, "model_dump") else t.dict() for t in s.totals],
    }


def _deserialize_structure(data: Dict[str, Any]) -> SheetStructure:
    """_serialize_structure 的逆变换：JSON 交接形态 → SheetStructure。

    用于 fill_template 拆分的远程渲染段（重工具服务 §3）：结构分析段在轻容器
    完成，序列化 dict 经 HTTP 交接后在重容器重建。
    """
    return SheetStructure(**(data or {}))
