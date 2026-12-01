"""Shared lexical rules for Word placeholders and row-loop markers."""

import re
from typing import Iterator, List, Tuple


# 占位符语法集：(语法名, 编译正则)，按优先级排序——高优先级语法命中的区间
# 不再被低优先级语法重复匹配（如 {{x}} 内部的 {x} 不重复识别）。
# 注意：%x% 语法因共享分隔符易跨匹配（"10%，折扣：%折扣%" 会先匹配出 "%，折扣：%"
# 吞掉真占位符），不在此列，由 _iter_percent_spans 逐起点单独处理
PLACEHOLDER_SYNTAXES: List[Tuple[str, "re.Pattern[str]"]] = [
    # {{变量名}}：允许内侧空格，{{ name }} 与 {{name}} 等价
    ("double_brace", re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")),
    # {变量名}：排除内部再含花括号和 % 的串（避免误吞 {{x}} 和 100% 附近的文本）
    ("single_brace", re.compile(r"\{([^{}%]+?)\}")),
    # 【变量名】（中文全角方括号）
    ("fullwidth_bracket", re.compile(r"【([^【】]+?)】")),
    # [变量名]（半角方括号，正文引用 [1] 等易误报，配合启发式过滤）
    ("square_bracket", re.compile(r"\[([^\[\]]+?)\]")),
]

# 误报风险高的语法（正文方括号引用、百分数），扫描/填充时应用启发式过滤
LOOSE_SYNTAXES = {"square_bracket", "percent"}

# 表格行循环标记：{{#列表名}} 开始 / {{/列表名}} 结束（同一行内或跨行均可）
ROW_LOOP_START_RE = re.compile(r"\{\{\s*#\s*([^{}\s]+?)\s*\}\}")
ROW_LOOP_END_RE = re.compile(r"\{\{\s*/\s*([^{}\s]+?)\s*\}\}")

# 启发式过滤：变量名须为标识符样式（字母/数字/下划线/中文），长度 >= 2 且至少含一个
# 字母/中文/下划线（剔除 [1] 纯数字、%，折扣：% 这类含标点的跨匹配误报）
_VAR_NAME_TOKEN_RE = re.compile(r"[A-Za-z0-9_\u4e00-\u9fff]+")
_VAR_NAME_HINT_RE = re.compile(r"[A-Za-z_\u4e00-\u9fff]")


def _looks_like_var_name(name: str) -> bool:
    """[x] / %x% 语法的启发式变量名过滤，降低正文误报"""
    return (
        len(name) >= 2
        and bool(_VAR_NAME_HINT_RE.search(name))
        and _VAR_NAME_TOKEN_RE.fullmatch(name) is not None
    )


def iter_placeholder_spans(text: str) -> Iterator[Tuple[int, int, str, str]]:
    """
    按语法优先级产出 (开始位置, 结束位置, 变量名, 语法名)。

    已被高优先级语法命中的字符区间不再被低优先级语法重复匹配
    （如 {{name}} 只按 double_brace 识别一次，内部 {name} 不重复识别）。
    高误报语法的启发式不通过的匹配（如 50%-60%、[1]）既不产出也不占用区间，
    避免吞掉后面真正的 %变量% / [变量]。
    """
    claimed_spans: List[Tuple[int, int]] = []
    for syntax, regex in PLACEHOLDER_SYNTAXES:
        for m in regex.finditer(text):
            start, end = m.span()
            # 与已命中区间重叠则跳过
            if any(start < e and end > s for s, e in claimed_spans):
                continue
            name = m.group(1).strip()
            if syntax in LOOSE_SYNTAXES and not _looks_like_var_name(name):
                continue
            claimed_spans.append((start, end))
            yield start, end, name, syntax
    yield from _iter_percent_spans(text, claimed_spans)


def _iter_percent_spans(
    text: str, claimed_spans: List[Tuple[int, int]],
) -> Iterator[Tuple[int, int, str, str]]:
    """%变量名% 逐起点匹配（优先级最低，最后处理）。

    不用 finditer：其对共享分隔符的非重叠推进会先吞出 "%，折扣：% 这类误报"
    并跳过其后的真占位符。这里逐个 % 起点（升序）尝试配对到下一个 %，
    启发式不通过的起点不占用区间，后续起点仍可命中真占位符。
    """
    percent_positions = [i for i, ch in enumerate(text) if ch == "%"]
    for i in percent_positions:
        j = text.find("%", i + 1)
        if j == -1:
            break  # 该起点之后再无闭合 %，更靠后的起点也不可能配对
        start, end = i, j + 1
        if any(start < e and end > s for s, e in claimed_spans):
            continue
        name = text[i + 1:j].strip()
        if not _looks_like_var_name(name):
            continue
        claimed_spans.append((start, end))
        yield start, end, name, "percent"


def iter_placeholder_matches(text: str) -> Iterator[Tuple[str, str, str]]:
    """Return the exact spelling, variable name, and syntax of each match."""
    for start, end, name, syntax in iter_placeholder_spans(text):
        yield text[start:end], name, syntax


def iter_scalar_placeholder_spans(text: str) -> Iterator[Tuple[int, int, str, str]]:
    """Recognize the editable variables while leaving table loop markers to inspection."""
    for start, end, name, syntax in iter_placeholder_spans(text):
        marker = text[start:end]
        if name and not (ROW_LOOP_START_RE.fullmatch(marker) or ROW_LOOP_END_RE.fullmatch(marker)):
            yield start, end, name, syntax


def iter_row_loop_markers(text: str) -> Iterator[Tuple[str, str, str]]:
    """Yield marker text, name and direction in text order."""
    markers = sorted(
        (match.start(), match.group(0), match.group(1), kind)
        for kind, pattern in (("start", ROW_LOOP_START_RE), ("end", ROW_LOOP_END_RE))
        for match in pattern.finditer(text)
    )
    for _, marker, name, kind in markers:
        yield marker, name, kind
