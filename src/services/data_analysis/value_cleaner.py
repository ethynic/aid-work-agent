"""
数据分析 - 数据值级确定性清洗与列质量报告

设计见 docs/subagent/data-analysis/excel-upload-validation-design.md §7。

定位：加载后、给 LLM 前的确定性清洗层。脏数据是企业数据常态，不做上传拦截，
统一在此转换可确定性转换的形态（单位数/缺失标记/杂空格日期等），一切转换
写进 column_quality 报告，绝不静默。清洗只作用于"整格匹配"的值，
`预算10万`、`约30` 等嵌入文本保持原样交 LLM 说明。

与 excel_validator 共享常量（缺失标记表、单位倍率表、日期格式清单），
避免两处口径漂移。
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

# ============== 共享常量（excel_validator 同步引用） ==============

# 整格匹配即视为缺失值（中文业务表惯例）
MISSING_MARKERS = {"-", "—", "–", "/", "\\", "无", "N/A", "NA", "n/a", "null", "NULL", "None"}

# 单位倍率（整格匹配 "数字+单位" 时换算）
UNIT_MULTIPLIERS = {
    "万": 10_000,
    "亿": 100_000_000,
    "千": 1_000,
}

# 货币符号（去除后按数值解析）
CURRENCY_PREFIXES = ("¥", "￥", "$", "€", "£", "RMB", "CNY", "USD")

# 百分比换算口径：50% -> 0.5（报告中显式声明）
PERCENT_SUFFIX = "%"

# 全角数字/符号 -> 半角
_FULLWIDTH_TRANS = str.maketrans(
    "０１２３４５６７８９．，－＋％",
    "0123456789.,-+%",
)

# 日期格式候选清单（顺序即优先级；strptime 自带真实日历校验，
# '2023-2-30' 类非法日期在此自然失败）
# 注意：清洗前先去所有空白字符，'2021 -1-20' -> '2021-1-20'
DATE_FORMATS = [
    ("%Y-%m-%d", None),
    ("%Y/%m/%d", None),
    ("%Y.%m.%d", None),
    ("%Y年%m月%d日", None),
    ("%Y-%m", "month"),
    ("%Y/%m", "month"),
    ("%Y年%m月", "month"),
    ("%Y%m%d", None),
]

# 日期形态粗判（用于区分"非法日期"与"普通文本"：
# 形态匹配但 strptime 失败 -> 视为非法日期置空并报告，而非保留文本）
# 覆盖：2023-10-01 / 2023/10/1 / 2023.10.01 / 2023年10月1日 / 2023年10月 / 2023-10
_DATE_LIKE_RE = re.compile(
    r"^(\d{4})\s*[-/年.]\s*(\d{1,2})(?:\s*[-/月.]\s*(\d{1,2}))?\s*日?(?:月)?$"
)

# 数值形态粗判（货币符号 + 千分位 + 小数 + 可选单位/百分比）
_NUMBER_LIKE_RE = re.compile(
    r"^[¥￥$€£]?\s*-?[0-9,．，]+(?:\.[0-9]+)?\s*(?:万|亿|千|元|%|％)?$"
)

# 列类型转换阈值（与 sheet_parser._infer_type 口径一致）
NUMERIC_COLUMN_THRESHOLD = 0.8
DATE_COLUMN_THRESHOLD = 0.5

# 报告中失败样例最多保留条数
MAX_EXAMPLES = 5


# ============== 清洗快速路径常量（pyarrow 可用时启用，规则与逐格实现一致） ==============

# 直通整数 dtype 名（str(dtype) 视角）：逐格实现会把它们经 object 统一成 int64，
# 快速路径直接 astype("int64") 等价（bool/float32/float64 的直通见 _clean_dataframe_fast）
_FAST_INT_DTYPE_NAMES = frozenset({"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32"})

# Python str.strip() 会去除的全部空白字符（RE2 写法，\x{...} 为码点；已对照
# 全量 isspace 字符清单）。不能用 \s：RE2 的 \s 只含 ASCII 空白，而 Python 的
# strip 还去 \v、\x1c-\x1f、全角空格 U+3000、不间断空格 U+00A0 等。
_RE2_WS_INNER = (
    r" \t\n\v\f\r\x1c-\x1f\x85\xa0"
    r"\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}"
)
_RE2_WS = "[" + _RE2_WS_INNER + "]"

# 文本列候选检测正则：找出所有 clean_cell 可能改动或可能报告动作的字符串，
# 非候选值 clean_cell 必然原样返回且动作为空串，可跳过逐格调用。
# match_substring_regex 是"搜索"语义不自带锚点，锚点写进各分支正则。
# 各分支对应的清洗规则：
_CANDIDATE_STRIP_RE = "^" + _RE2_WS + "|" + _RE2_WS + "$|[\\x1c-\\x1f]"  # A strip/杂控制符（_normalize_cell 去首尾空白）
_CANDIDATE_FULLWIDTH_RE = "[０-９．，－＋％]"  # B 含全角字符（_FULLWIDTH_TRANS 的键，translate 可改值）
# C 整格缺失标记（normalize 后命中 MISSING_MARKERS -> missing）；
# 空串也是 missing（clean_cell 对 strip 后为空的字符串返回 (None, "missing")），
# 而本分支与 A/B/D/E 都要求至少一个字符，必须显式并入空串分支；
# 纯空白串（空格/全角空格/制表符等）由 A 分支的首尾空白匹配覆盖，
# 两条入口共同保证空串/纯空白串按 missing 置空
_CANDIDATE_MISSING_RE = (
    "^(?:" + _RE2_WS + "*(?:"
    + "|".join(re.escape(marker) for marker in sorted(MISSING_MARKERS))
    + ")" + _RE2_WS + "*|)$"
)
# D 日期形态前缀（超集）：_is_date_like 是去掉所有空白后按 _DATE_LIKE_RE 整格
# 匹配，数字之间可有空白。数字用 \p{Nd} 而非 [0-9]：Python \d 匹配全部 Unicode
# 十进制数字，pd.to_datetime 能解析阿拉伯数字日期而 strptime 拒绝（逐格实现按
# 非法日期置空），候选检测必须同样命中才能与逐格实现一致。
_CANDIDATE_DATE_RE = (
    "^[\\p{Nd}]" + _RE2_WS + "*[\\p{Nd}]" + _RE2_WS + "*[\\p{Nd}]" + _RE2_WS
    + "*[\\p{Nd}]" + _RE2_WS + "*[-/年.]" + _RE2_WS + "*[\\p{Nd}]"
)
# E 数值形态（超集）：_NUMBER_LIKE_RE 允许的全部字符（货币符号/空白/数字/
# 千分位/小数点/负号/单位/百分比），整格只含这些字符且至少有一个 ASCII 数字。
# 负号"-"是 _NUMBER_LIKE_RE 允许的前缀，放在类末尾避免成区间。
_CANDIDATE_NUMBER_INNER = "¥￥$€£" + _RE2_WS_INNER + "0-9,．，.%％万亿千元-"
_CANDIDATE_NUMBER_RE = "^[" + _CANDIDATE_NUMBER_INNER + "]*[0-9][" + _CANDIDATE_NUMBER_INNER + "]*$"

_CANDIDATE_RE = "|".join(
    [
        _CANDIDATE_STRIP_RE,
        _CANDIDATE_FULLWIDTH_RE,
        _CANDIDATE_MISSING_RE,
        _CANDIDATE_DATE_RE,
        _CANDIDATE_NUMBER_RE,
    ]
)

# 候选值清洗动作码：候选值去重后逐唯一值记一个动作码，按下标展开成逐位置码数组，
# 用 bincount 按出现次数计数（converted/to_null/month_cells 不得因去重变小）
_ACTION_CODES = {"": 0, "missing": 1, "invalid_date": 2, "date": 3, "date_month": 4, "number": 5}
_CODE_MISSING = 1
_CODE_INVALID_DATE = 2
_CODE_DATE = 3
_CODE_DATE_MONTH = 4
_CODE_NUMBER = 5

# 数值推断预判正则：pd.to_numeric 对字符串可解析写法的超集（'nan' 不算可解析，不入类）。
# 跑在清洗前的原始 arr 上：clean_cell 对字符串只做 strip 和全角平移，所以数字（含指数
# 数字）/小数点/正负号（含指数符号）都要带上全角平移的原像字符；inf 写法不分大小写，
# 首尾和符号前后都允许空白。指数段内部（e 与符号/数字之间）实测 pandas 会跳过部分
# 空白后仍可解析（如 '+44e\n9'、'+1e +8615'，规律依赖前导正号等实现细节），这里
# 统一放开为 WS*（宁可多算不漏算）。列里"形态上可能是数字"的非空值个数达不到
# NUMERIC_COLUMN_THRESHOLD 倍时，可解析占比必然低于阈值，可跳过整列 pd.to_numeric。
_NUMERIC_SHAPE_RE = (
    "^(?:"
    + _RE2_WS + "*[+\\-－＋]?"
    + "(?:[0-9０-９]+(?:[.．][0-9０-９]*)?|[.．][0-9０-９]+)"
    + "(?:[eE]" + _RE2_WS + "*[+\\-－＋]?" + _RE2_WS + "*[0-9０-９]+)?"
    + _RE2_WS + "*"
    + "|" + _RE2_WS + "*[+\\-－＋]?" + _RE2_WS + "*[iI][nN][fF](?:[iI][nN][iI][tT][yY])?" + _RE2_WS + "*"
    + ")$"
)

# 日期推断预判的等距抽样上限：判为日期列要求过半可解析，等距样本全不命中时
# 全量不可能过半，可安全跳过（设计 5.3）
_DATE_SAMPLE_SIZE = 10_000


def _normalize_cell(value: Any) -> Any:
    """基础归一化：字符串去首尾空白、全角转半角。非字符串原样返回。"""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value:
            value = value.translate(_FULLWIDTH_TRANS).strip()
    return value


def _try_parse_date(raw: str) -> Tuple[Optional[Any], Optional[str]]:
    """尝试解析日期，返回 (date_value|None, granularity|None)。

    返回 (None, None) 表示不是日期形态或解析失败，由调用方区分处理。
    """
    from datetime import datetime

    compact = re.sub(r"\s+", "", raw)
    # 先按"年月日"形态尝试 strptime（自带日历校验）
    for fmt, granularity in DATE_FORMATS:
        try:
            dt = datetime.strptime(compact, fmt)
            return dt.date(), granularity
        except ValueError:
            continue
    return None, None


def _try_parse_number(raw: str) -> Optional[float]:
    """尝试解析数值（货币符号/千分位/单位倍率/百分比），失败返回 None。"""
    compact = re.sub(r"\s+", "", raw)

    percent = False
    if compact.endswith(PERCENT_SUFFIX) or compact.endswith("％"):
        percent = True
        compact = compact.rstrip("%％")

    # 去货币前缀
    for prefix in CURRENCY_PREFIXES:
        if compact.startswith(prefix):
            compact = compact[len(prefix):]
            break

    # 单位倍率（后缀单字符）
    multiplier = 1
    if compact and compact[-1] in UNIT_MULTIPLIERS:
        multiplier = UNIT_MULTIPLIERS[compact[-1]]
        compact = compact[:-1]
    elif compact.endswith("元"):
        compact = compact[:-1]

    compact = compact.replace(",", "").replace("，", "")
    if not compact or compact in ("-", "+"):
        return None
    try:
        num = float(compact)
    except ValueError:
        return None
    num *= multiplier
    if percent:
        num = num / 100
    return num


def _is_date_like(raw: str) -> bool:
    """形态上是否像日期（含被空白打断的形态，如 '2021 -1-20'）。"""
    compact = re.sub(r"\s+", "", raw)
    return bool(_DATE_LIKE_RE.match(compact))


def clean_cell(value: Any) -> Tuple[Any, str]:
    """清洗单个单元格值。

    Returns:
        (cleaned_value, action)：action ∈
        ''              未变化
        'missing'       缺失标记/空串 -> None
        'date'          日期解析成功
        'date_month'    中文年月等月粒度日期
        'invalid_date'  形态像日期但非法（'2023-2-30'）-> None
        'number'        数值换算成功（含单位/货币/百分比）
    """
    if value is None or (isinstance(value, float) and value != value):  # NaN
        return None, ""
    if not isinstance(value, str):
        # 数值/日期类型原样返回（pandas 读出 datetime/float 的场景无需清洗）
        return value, ""

    normalized = _normalize_cell(value)
    if normalized is None or normalized == "":
        return None, "missing"
    if normalized in MISSING_MARKERS:
        return None, "missing"

    if _is_date_like(normalized):
        parsed, granularity = _try_parse_date(normalized)
        if parsed is not None:
            return parsed, ("date_month" if granularity == "month" else "date")
        return None, "invalid_date"

    if _NUMBER_LIKE_RE.match(normalized):
        num = _try_parse_number(normalized)
        if num is not None:
            return num, "number"

    return normalized, ""


def _clean_column_cellwise(series: "pd.Series") -> Tuple["pd.Series", Dict[str, Any]]:
    """对单列做逐格清洗与列级重推断（原 clean_dataframe 单列逻辑原样搬移）。

    供无 pyarrow 时的回退路径和快速路径的 object 列复用。
    """
    import pandas as pd

    converted = 0
    to_null = 0
    month_cells = 0
    invalid_examples: List[str] = []
    has_percent = False
    actions: List[str] = []  # 与 series 对齐的逐格动作

    new_values: List[Any] = []
    for v in series:
        cleaned, action = clean_cell(v)
        if action == "missing" or action == "invalid_date":
            to_null += 1
            if action == "invalid_date":
                if len(invalid_examples) < MAX_EXAMPLES:
                    invalid_examples.append(str(v))
        elif action in ("date", "date_month", "number"):
            converted += 1
            if action == "date_month":
                month_cells += 1
            if action == "number" and isinstance(v, str) and ("%" in v or "％" in v):
                has_percent = True
        new_values.append(cleaned)
        actions.append(action)

    new_series = pd.Series(new_values, index=series.index, dtype=object)

    # 列级重推断类型
    dtype = "text"
    note: Optional[str] = None
    granularity: Optional[str] = "month" if month_cells > 0 else None

    # 固定按 object 构造：若放任 pandas 自动推断，值全是 datetime 对象的列表
    # 会被推成 datetime64（datetime.date 对象不会），随后 pd.to_numeric 换算成
    # 微秒整数，numeric_ratio==1.0 误走数值分支把时间值整体置空
    non_null = pd.Series(new_values, index=series.index, dtype=object).dropna()
    if len(non_null) > 0:
        numeric_vals = pd.to_numeric(non_null, errors="coerce")
        numeric_ratio = numeric_vals.notna().mean()
        date_vals = pd.to_datetime(non_null, errors="coerce")
        date_ratio = date_vals.notna().mean()

        if numeric_ratio >= NUMERIC_COLUMN_THRESHOLD:
            coerced = pd.to_numeric(new_series, errors="coerce")
            extra_null = int(coerced.isna().sum() - new_series.isna().sum())
            if extra_null > 0:
                to_null += extra_null
            new_series = coerced
            dtype = "integer" if (numeric_vals.dropna() == numeric_vals.dropna().astype("int64")).all() else "decimal"
            if has_percent:
                note = "百分比已换算为小数"
        elif date_ratio >= DATE_COLUMN_THRESHOLD:
            coerced = pd.to_datetime(new_series, errors="coerce")
            extra_null = int(coerced.isna().sum() - new_series.isna().sum())
            if extra_null > 0:
                to_null += extra_null
                # 补充失败样例（列级转换中失败的值）
                failed_mask = coerced.isna() & new_series.notna()
                for v in new_series[failed_mask].head(MAX_EXAMPLES - len(invalid_examples)):
                    invalid_examples.append(str(v))
            new_series = coerced
            dtype = "date"
        else:
            dtype = "text"

    entry: Dict[str, Any] = {"dtype": dtype}
    if converted:
        entry["converted"] = converted
    if to_null:
        entry["to_null"] = to_null
    if invalid_examples:
        entry["examples_failed"] = invalid_examples
    if granularity:
        entry["granularity"] = granularity
    if note:
        entry["note"] = note
    return new_series, entry


def _clean_dataframe_cellwise(df: "pd.DataFrame") -> Tuple["pd.DataFrame", Dict[str, Any]]:
    """逐格实现：对每列逐值调用 clean_cell 后做列级重推断。

    作为无 pyarrow 时的回退路径和差分测试的参照实现，逻辑与原
    clean_dataframe 完全一致。
    """
    import pandas as pd

    df = df.copy()
    column_quality: Dict[str, Any] = {}

    for col in df.columns:
        # 原生时间/时长列直接保留：datetime64（含时区）与 timedelta64 列本就无需
        # 逐格清洗。若走下方通用流程，逐格清洗会把整列转成 object，列级重推断的
        # non_null 又被 pandas 自动推成 datetime64，pd.to_numeric 将其换算为微秒
        # 整数，numeric_ratio==1.0 误走数值分支，to_numeric 作用在 object 列上把
        # Timestamp 整体置 NaN——数据库 DATETIME/TIMESTAMP 列与 Excel 真实日期
        # 单元格整列被抹空（读出来即 datetime64 的列，字符串日期列不受影响）。
        is_datetime_col = pd.api.types.is_datetime64_any_dtype(df[col])
        if is_datetime_col or pd.api.types.is_timedelta64_dtype(df[col]):
            column_quality[str(col)] = {"dtype": "date" if is_datetime_col else "duration"}
            continue

        df[col], entry = _clean_column_cellwise(df[col])
        column_quality[str(col)] = entry

    return df, column_quality


def clean_dataframe(df: "pd.DataFrame") -> Tuple["pd.DataFrame", Dict[str, Any]]:
    """清洗 DataFrame 并生成列质量报告。

    清洗规则：
    0. 原生 datetime64/timedelta64 列直接保留，不清洗不重推断（报告 dtype 为 date/duration）；
    1. 单元格级：仅转换整格匹配的确定性形态（见 clean_cell）；
    2. 列级重推断类型：非空值中数值占比 >= NUMERIC_COLUMN_THRESHOLD 转 numeric，
       日期占比 >= DATE_COLUMN_THRESHOLD 转 datetime，与 sheet_parser._infer_type
       阈值口径一致；转换失败置 NaN 并计入 to_null。

    有 pyarrow 时走向量化快速路径（_clean_dataframe_fast，清洗规则不变，
    见设计 docs/system/design-data-analysis-large-table-design.md §5.3）；
    无 pyarrow 时回退逐格实现。

    Returns:
        (df_cleaned, column_quality)：column_quality 每列形如
        {"dtype": str, "converted": int, "to_null": int,
         "examples_failed": [...], "granularity": str|None, "note": str|None}
        仅 converted/to_null 为 0 且无备注的列只保留 dtype。
    """
    try:
        import pyarrow.compute  # noqa: F401
    except ImportError:
        return _clean_dataframe_cellwise(df)
    return _clean_dataframe_fast(df)


def _clean_string_column_fast(series: "pd.Series") -> Tuple["pd.Series", Dict[str, Any]]:
    """str dtype 文本列的快速清洗：arrow 候选检测 + 候选值去重清洗 + 预判版列级重推断。

    与逐格实现的唯一允许差异：未发生数值/日期转换的列保持 str dtype
    （逐格实现会把 object 挂到列上）。
    """
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.compute as pc

    arr = pa.array(series, from_pandas=True)
    if isinstance(arr, pa.ChunkedArray):
        arr = arr.combine_chunks()
    # 候选检测：null 位置匹配结果为 null，填 False 保持缺失（缺失不计入 to_null）
    mask = pc.fill_null(pc.match_substring_regex(arr, _CANDIDATE_RE), False).to_numpy(zero_copy_only=False)

    converted = 0
    to_null = 0
    month_cells = 0
    invalid_examples: List[str] = []
    has_percent = False
    converted_numbers = False
    converted_dates = False

    cand_idx: Optional[np.ndarray] = None
    uniq_pos: Optional[np.ndarray] = None  # 候选位置的唯一值下标
    codes: Optional[np.ndarray] = None  # 候选位置的逐位置动作码
    cleaned_uniq: List[Any] = []  # 唯一候选值的清洗结果
    if mask.any():
        cand_idx = np.flatnonzero(mask)
        # clean_cell 是值的纯函数：候选值去重后逐唯一值调用一次，再按下标展开。
        # 必须通过模块全局名调用 clean_cell：测试用 monkeypatch 包装它计数
        enc = pc.dictionary_encode(arr.take(cand_idx))
        uniq_pos = enc.indices.to_numpy(zero_copy_only=False)
        action_codes: List[int] = []
        for v in enc.dictionary.to_pylist():
            cleaned, action = clean_cell(v)
            cleaned_uniq.append(cleaned)
            action_codes.append(_ACTION_CODES[action])
            if action == "number" and isinstance(v, str) and ("%" in v or "％" in v):
                has_percent = True
        action_arr = np.array(action_codes, dtype=np.int64)
        codes = action_arr[uniq_pos]
        # 计数按出现次数累计，不因去重变小
        counts = np.bincount(codes, minlength=len(_ACTION_CODES))
        converted = int(counts[_CODE_DATE] + counts[_CODE_DATE_MONTH] + counts[_CODE_NUMBER])
        month_cells = int(counts[_CODE_DATE_MONTH])
        to_null = int(counts[_CODE_MISSING] + counts[_CODE_INVALID_DATE])
        converted_numbers = bool(counts[_CODE_NUMBER])
        converted_dates = bool(counts[_CODE_DATE] + counts[_CODE_DATE_MONTH])
        # 非法日期样例仍按位置顺序取前 MAX_EXAMPLES 个原值（bad_pos 是候选数组内下标，
        # 经 cand_idx 映射回原列位置）
        bad_pos = np.flatnonzero(codes == _CODE_INVALID_DATE)[:MAX_EXAMPLES]
        if len(bad_pos):
            invalid_examples = [str(v) for v in arr.take(cand_idx[bad_pos]).to_pylist()]

    def _object_series() -> "pd.Series":
        """整列展开成 object 列（缺失 None），候选位置写回清洗结果。"""
        obj = pd.Series(series.to_numpy(dtype=object, na_value=None), index=series.index, dtype=object)
        if cand_idx is not None:
            obj.iloc[cand_idx] = np.asarray(cleaned_uniq, dtype=object)[uniq_pos]
        return obj

    if converted == 0:
        # 未发生数值/日期转换：候选位置 arrow 原位写回（缺失标记/空串等置空为 null），
        # 列保持 str dtype，不为整列生成 Python 对象
        if cand_idx is not None:
            repl_uniq = pa.array(cleaned_uniq, type=arr.type, from_pandas=True)
            replaced = pc.replace_with_mask(arr, mask, repl_uniq.take(uniq_pos))
            new_series = pd.Series(replaced, index=series.index, dtype="str")
        else:
            # 没有候选：列值原样保留，不调用 strip 不做任何改写
            new_series = series
    else:
        # 出现了 number/date 等转换：整列转 object（缺失用 None），候选位置写回清洗结果
        new_series = _object_series()

    # ---- 列级重推断（预判版，独立实现不调用逐格实现，供差分测试对照） ----
    dtype = "text"
    note: Optional[str] = None
    granularity: Optional[str] = "month" if month_cells > 0 else None

    non_null = new_series.dropna()
    if len(non_null) > 0:
        # 数值推断预判：单元格级没转换出数字时，先数"形态上可能是数字"的非空值个数
        # （pd.to_numeric 可解析写法的超集正则），不足阈值倍数则占比必然达不到阈值，
        # 跳过整列 to_numeric；转换出过数字则值已是数字，照旧全量做
        run_numeric = converted_numbers
        if not run_numeric:
            shape_matched = pc.fill_null(pc.match_substring_regex(arr, _NUMERIC_SHAPE_RE), False)
            shape_count = int(np.count_nonzero(shape_matched.to_numpy(zero_copy_only=False)))
            run_numeric = shape_count >= NUMERIC_COLUMN_THRESHOLD * len(non_null)

        numeric_branch = False
        if run_numeric:
            numeric_vals = pd.to_numeric(non_null, errors="coerce")
            numeric_branch = numeric_vals.notna().mean() >= NUMERIC_COLUMN_THRESHOLD

        if numeric_branch:
            if converted == 0:
                # str 形态列先转成 object 再做列级转换，保证 dtype 与逐格实现一致
                new_series = _object_series()
            coerced = pd.to_numeric(new_series, errors="coerce")
            extra_null = int(coerced.isna().sum() - new_series.isna().sum())
            if extra_null > 0:
                to_null += extra_null
            new_series = coerced
            dtype = "integer" if (numeric_vals.dropna() == numeric_vals.dropna().astype("int64")).all() else "decimal"
            if has_percent:
                note = "百分比已换算为小数"
        else:
            # 日期推断预判：逐格转换出过日期则必须全量；否则等距抽最多 1 万个值，
            # 没有一个解析成功就跳过全量推断（判为日期列要求过半可解析）
            run_date = converted_dates
            if not run_date:
                sample_idx = np.linspace(
                    0, len(non_null) - 1, min(len(non_null), _DATE_SAMPLE_SIZE)
                ).astype(np.int64)
                sample = non_null.iloc[sample_idx]
                run_date = bool(pd.to_datetime(sample, errors="coerce").notna().any())
            if run_date:
                date_vals = pd.to_datetime(non_null, errors="coerce")
                if date_vals.notna().mean() >= DATE_COLUMN_THRESHOLD:
                    if converted == 0:
                        new_series = _object_series()
                    coerced = pd.to_datetime(new_series, errors="coerce")
                    extra_null = int(coerced.isna().sum() - new_series.isna().sum())
                    if extra_null > 0:
                        to_null += extra_null
                        # 补充失败样例（列级转换中失败的值）
                        failed_mask = coerced.isna() & new_series.notna()
                        for v in new_series[failed_mask].head(MAX_EXAMPLES - len(invalid_examples)):
                            invalid_examples.append(str(v))
                    new_series = coerced
                    dtype = "date"

    entry: Dict[str, Any] = {"dtype": dtype}
    if converted:
        entry["converted"] = converted
    if to_null:
        entry["to_null"] = to_null
    if invalid_examples:
        entry["examples_failed"] = invalid_examples
    if granularity:
        entry["granularity"] = granularity
    if note:
        entry["note"] = note
    return new_series, entry


def _clean_dataframe_fast(df: "pd.DataFrame") -> Tuple["pd.DataFrame", Dict[str, Any]]:
    """清洗快速路径（pyarrow 可用时）：规则与逐格实现一致，只改变施加方式。

    按列分三类：原生类型列直通；str 文本列 arrow 候选检测 + 候选值逐格清洗；
    其余（object、category、可空扩展、complex、uint64 等）交逐格实现处理。
    """
    import numpy as np
    import pandas as pd

    df = df.copy()
    column_quality: Dict[str, Any] = {}

    for col in df.columns:
        series = df[col]
        # 原生时间/时长列直通（判断与逐格实现一致，背景见 _clean_dataframe_cellwise 注释）
        is_datetime_col = pd.api.types.is_datetime64_any_dtype(series)
        if is_datetime_col or pd.api.types.is_timedelta64_dtype(series):
            column_quality[str(col)] = {"dtype": "date" if is_datetime_col else "duration"}
            continue

        dtype_name = str(series.dtype)
        if dtype_name in _FAST_INT_DTYPE_NAMES:
            # 窄整数直通：逐格实现经 object 后统一成 int64
            df[col] = series.astype("int64")
            column_quality[str(col)] = {"dtype": "integer"}
            continue
        if dtype_name == "bool":
            # 布尔列直通：逐格实现的 to_numeric 保留 bool，标签为 integer
            column_quality[str(col)] = {"dtype": "integer"}
            continue
        if dtype_name in ("float32", "float64"):
            non_null = series.dropna()
            if len(non_null) == 0:
                # 与逐格实现一致：全空 float 列被逐格清洗成 object(None)，dtype 报 text
                df[col] = pd.Series([None] * len(series), index=series.index, dtype=object)
                column_quality[str(col)] = {"dtype": "text"}
                continue
            if dtype_name == "float32":
                # float32 经逐格清洗统一成 float64
                series = series.astype("float64")
                df[col] = series
            numeric_vals = pd.to_numeric(series.dropna(), errors="coerce")
            all_integer = bool((numeric_vals.dropna() == numeric_vals.dropna().astype("int64")).all())
            column_quality[str(col)] = {"dtype": "integer" if all_integer else "decimal"}
            continue
        if isinstance(series.dtype, pd.StringDtype):
            df[col], entry = _clean_string_column_fast(series)
            column_quality[str(col)] = entry
            continue
        # 其余（object、category、可空扩展、complex、uint64 等）交逐格实现
        df[col], entry = _clean_column_cellwise(series)
        column_quality[str(col)] = entry

    return df, column_quality


def column_warnings_from_quality(column_quality: Dict[str, Any]) -> List[str]:
    """把列质量报告压缩为面向用户的 warning 文案列表（上传校验事件用）。"""
    warnings: List[str] = []
    for col, q in column_quality.items():
        converted = q.get("converted", 0)
        to_null = q.get("to_null", 0)
        if not converted and not to_null:
            continue
        parts = []
        if converted:
            parts.append(f"{converted} 个值已自动换算（单位/货币/百分比/日期）")
        if to_null:
            parts.append(f"{to_null} 个值无法识别已置空")
        granularity = q.get("granularity")
        if granularity == "month":
            parts.append("含仅到月份的日期（按当月 1 日处理）")
        warnings.append(f"「{col}」列：{'，'.join(parts)}")
    return warnings


def quality_summary_for_llm(column_quality: Dict[str, Any]) -> str:
    """把列质量报告压缩为给分析 LLM 的一段说明（随 load_table 元信息返回）。"""
    lines: List[str] = []
    for col, q in column_quality.items():
        bits: List[str] = []
        if q.get("converted"):
            bits.append(f"{q['converted']} 个值已确定性换算")
        if q.get("to_null"):
            bits.append(f"{q['to_null']} 个值无法识别已置空")
        examples = q.get("examples_failed")
        if examples:
            bits.append(f"失败样例: {examples}")
        if q.get("granularity") == "month":
            bits.append("该列含月粒度日期")
        if q.get("note"):
            bits.append(q["note"])
        if bits:
            lines.append(f"- {col}（{q.get('dtype', 'text')}）: {'; '.join(bits)}")
    if not lines:
        return ""
    return "值级清洗报告（转换均已应用，回答时如涉及请如实说明）:\n" + "\n".join(lines)


# 模块级惰性校验 pandas 可用（本模块依赖 pandas，延迟 import 由调用方保证）
try:
    import pandas as _pd  # noqa: F401
except ImportError as _e:  # pragma: no cover
    logger.error(f"value_cleaner 依赖 pandas 但导入失败: {_e}")
