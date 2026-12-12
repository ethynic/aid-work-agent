"""value_cleaner 值级确定性清洗单测（设计 docs/subagent/data-analysis/excel-upload-validation-design.md §7.2）。

Phase 1 清洗快速路径（docs/system/design-data-analysis-large-table-design.md §5.3）的
差分测试与预判行为测试见文件尾部的 TestCleanDataframeFastPath。
"""

import sys
from datetime import date

import numpy as np
import pandas as pd
import pytest

import src.services.data_analysis.value_cleaner as value_cleaner
from src.services.data_analysis.value_cleaner import (
    _clean_dataframe_cellwise,
    clean_cell,
    clean_dataframe,
    column_warnings_from_quality,
    quality_summary_for_llm,
)


class TestCleanCell:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("2021 -1-20", "date"),  # 日期杂空格
            ("2023年 10月", "date_month"),  # 中文年月 -> 月粒度
            ("2023-10-01", "date"),
            ("2023/10/1", "date"),
            ("2023年10月1日", "date"),
        ],
    )
    def test_date_forms(self, raw, expected):
        cleaned, action = clean_cell(raw)
        assert action == expected
        assert cleaned is not None

    def test_date_month_value(self):
        cleaned, action = clean_cell("2023年 10月")
        assert action == "date_month"
        assert (cleaned.year, cleaned.month, cleaned.day) == (2023, 10, 1)

    def test_invalid_date_becomes_null(self):
        cleaned, action = clean_cell("2023-2-30")  # 形态像日期但日历非法
        assert cleaned is None
        assert action == "invalid_date"

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("10万", 100_000),
            ("3.5亿", 350_000_000),
            ("1,234.50", 1234.5),
            ("¥88", 88.0),
            ("50%", 0.5),
            ("１２３", 123.0),  # 全角数字
            ("120元", 120.0),
            ("-5,000", -5000.0),
        ],
    )
    def test_number_forms(self, raw, expected):
        cleaned, action = clean_cell(raw)
        assert action == "number"
        assert cleaned == pytest.approx(expected)

    @pytest.mark.parametrize("raw", ["-", "—", "/", "无", "N/A", "", "  "])
    def test_missing_markers(self, raw):
        cleaned, action = clean_cell(raw)
        assert cleaned is None
        assert action == "missing"

    def test_embedded_text_untouched(self):
        """嵌入文本不转换（整格匹配红线）。"""
        for raw in ["预算10万", "约30", "abc", "2021年（下半年）"]:
            cleaned, action = clean_cell(raw)
            assert action == ""
            assert cleaned == raw

    def test_none_and_numeric_passthrough(self):
        assert clean_cell(None) == (None, "")
        assert clean_cell(3.14) == (3.14, "")


class TestCleanDataFrame:
    def test_numeric_column_with_units(self):
        df = pd.DataFrame({"单价": ["10万", "20万", "3.5", "-", "5"]})
        cleaned, quality = clean_dataframe(df)
        assert quality["单价"]["dtype"] in ("decimal", "integer")
        assert quality["单价"]["converted"] == 4  # '10万'/'20万'/'3.5'/'5'（'-' 置空）
        assert quality["单价"]["to_null"] == 1
        values = [None if pd.isna(v) else v for v in cleaned["单价"]]
        assert values == [100_000.0, 200_000.0, 3.5, None, 5.0]

    def test_mixed_text_column_not_converted(self):
        """多数为文本的列不整列转数值，但整格可转换的值仍被转换单元格级处理。"""
        df = pd.DataFrame({"备注": ["预算10万", "正常", "加急", "2023-2-30", "其他"]})
        cleaned, quality = clean_dataframe(df)
        assert quality["备注"]["dtype"] == "text"
        assert quality["备注"]["to_null"] == 1  # 非法日期置空
        assert quality["备注"]["examples_failed"] == ["2023-2-30"]
        # 嵌入文本保持原样
        assert cleaned["备注"].iloc[0] == "预算10万"

    def test_date_column_granularity_reported(self):
        df = pd.DataFrame({"月份": ["2023年 1月", "2023年 10月", "2024-02-01"]})
        cleaned, quality = clean_dataframe(df)
        assert quality["月份"]["dtype"] == "date"
        assert quality["月份"]["granularity"] == "month"
        assert cleaned["月份"].notna().all()

    def test_missing_marker_column(self):
        df = pd.DataFrame({"值": [1.0, "-", 2.0, 3.0]})
        cleaned, quality = clean_dataframe(df)
        assert quality["值"]["to_null"] == 1
        assert cleaned["值"].isna().sum() == 1

    def test_percent_note(self):
        df = pd.DataFrame({"占比": ["50%", "60%", "70%", "80%"]})
        cleaned, quality = clean_dataframe(df)
        assert quality["占比"]["note"] == "百分比已换算为小数"
        assert cleaned["占比"].tolist() == [0.5, 0.6, 0.7, 0.8]

    def test_original_df_not_mutated(self):
        df = pd.DataFrame({"v": ["10万", "20万"]})
        original = df.copy()
        clean_dataframe(df)
        assert df["v"].tolist() == original["v"].tolist()


class TestCleanDataFrameNativeDatetime:
    """原生时间/时长列不得被清洗抹空（数据库 DATETIME 列、Excel 真实日期单元格回归）。

    根因：逐格清洗把 datetime64 列转成 object 列后，列级重推断的
    pd.Series(new_values) 被 pandas 自动推成 datetime64，pd.to_numeric
    将其换算为微秒整数，numeric_ratio==1.0 误走数值分支，
    to_numeric 作用在 object 列上把 Timestamp 全部置 NaN。
    """

    def test_datetime64_column_with_nat_preserved(self):
        df = pd.DataFrame({
            "下单时间": pd.to_datetime(["2024-01-01 09:00:00", None, "2024-03-15 18:30:00"]),
            "数量": [1, 2, 3],
        })
        cleaned, quality = clean_dataframe(df)
        assert pd.api.types.is_datetime64_any_dtype(cleaned["下单时间"])
        assert cleaned["下单时间"].notna().sum() == 2
        assert cleaned["下单时间"].iloc[0] == pd.Timestamp("2024-01-01 09:00:00")
        assert quality["下单时间"] == {"dtype": "date"}
        assert "to_null" not in quality["下单时间"]

    def test_datetime64_tz_column_preserved(self):
        ser = pd.to_datetime(
            ["2024-01-01 09:00:00", "2024-06-01 10:30:00"]
        ).tz_localize("Asia/Shanghai")
        df = pd.DataFrame({"时间": ser})
        cleaned, quality = clean_dataframe(df)
        assert pd.api.types.is_datetime64_any_dtype(cleaned["时间"])
        assert str(cleaned["时间"].dt.tz) == "Asia/Shanghai"
        assert list(cleaned["时间"]) == list(ser)
        assert quality["时间"] == {"dtype": "date"}

    def test_timedelta64_column_preserved(self):
        df = pd.DataFrame({"耗时": pd.to_timedelta(["1 days", "2 days 03:00:00", None])})
        cleaned, quality = clean_dataframe(df)
        assert pd.api.types.is_timedelta64_dtype(cleaned["耗时"])
        assert cleaned["耗时"].iloc[0] == pd.Timedelta(days=1)
        assert cleaned["耗时"].iloc[1] == pd.Timedelta(days=2, hours=3)
        assert pd.isna(cleaned["耗时"].iloc[2])
        assert quality["耗时"] == {"dtype": "duration"}

    def test_object_datetime_column_kept_via_date_branch(self):
        """object 列里全是 datetime.datetime（未经 pandas 推断成 datetime64 的时间列）：走日期分支保留（修复前实现会整列置空）"""
        from datetime import datetime

        df = pd.DataFrame({
            "时间": pd.Series(
                [datetime(2024, 1, 1, 9, 0), datetime(2024, 3, 15, 18, 30), datetime(2024, 6, 1, 8, 0)],
                dtype=object,
            ),
        })
        cleaned, quality = clean_dataframe(df)
        assert quality["时间"] == {"dtype": "date"}
        assert cleaned["时间"].notna().all()
        assert cleaned["时间"].iloc[0] == datetime(2024, 1, 1, 9, 0)
        assert cleaned["时间"].iloc[2] == datetime(2024, 6, 1, 8, 0)

    def test_mixed_datetime_object_column_converts_and_reports(self):
        """datetime 对象 + 日期字符串 + 普通文本：走日期分支，文本置空并留样例（回归保护）"""
        from datetime import datetime

        df = pd.DataFrame({
            "时间": pd.Series(
                [datetime(2024, 1, 1, 9, 0), "2024-03-15", "待定"],
                dtype=object,
            ),
        })
        cleaned, quality = clean_dataframe(df)
        assert quality["时间"]["dtype"] == "date"
        assert quality["时间"]["to_null"] == 1
        assert quality["时间"]["examples_failed"] == ["待定"]
        assert cleaned["时间"].notna().sum() == 2
        assert cleaned["时间"].iloc[0] == datetime(2024, 1, 1, 9, 0)
        assert cleaned["时间"].iloc[1] == datetime(2024, 3, 15)

    def test_excel_real_date_cells_preserved(self, tmp_path):
        """Excel 真实日期单元格（datetime + number_format）按 _load_from_path 读法清洗后非空"""
        from datetime import datetime

        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(["订单号", "下单时间"])
        rows = [
            datetime(2024, 1, 1, 9, 0),
            datetime(2024, 2, 15, 14, 30),
            datetime(2024, 3, 20, 8, 5),
        ]
        for i, d in enumerate(rows):
            ws.append([f"O{i}", d])
            ws.cell(row=i + 2, column=2).number_format = "yyyy-mm-dd hh:mm:ss"
        xlsx_path = str(tmp_path / "orders.xlsx")
        wb.save(xlsx_path)

        # 与 DataAnalyzer._load_from_path 相同的读法
        df = pd.read_excel(xlsx_path, sheet_name=0)
        cleaned, quality = clean_dataframe(df)
        assert quality["下单时间"]["dtype"] == "date"
        assert "to_null" not in quality["下单时间"]
        assert cleaned["下单时间"].notna().sum() == 3


class TestReports:
    def test_column_warnings_text(self):
        quality = {"单价": {"dtype": "decimal", "converted": 3, "to_null": 1}}
        warnings = column_warnings_from_quality(quality)
        assert len(warnings) == 1
        assert "单价" in warnings[0] and "3 个值" in warnings[0]

    def test_warnings_skip_clean_columns(self):
        assert column_warnings_from_quality({"a": {"dtype": "text"}}) == []

    def test_llm_summary(self):
        quality = {
            "月份": {"dtype": "date", "converted": 2, "granularity": "month"},
            "备注": {"dtype": "text", "to_null": 1, "examples_failed": ["2023-2-30"]},
        }
        summary = quality_summary_for_llm(quality)
        assert "月份" in summary and "月粒度" in summary
        assert "2023-2-30" in summary

    def test_llm_summary_empty(self):
        assert quality_summary_for_llm({}) == ""


# ==================== Phase 1 清洗快速路径（设计 docs/system/design-data-analysis-large-table-design.md §5.3） ====================


def _assert_fast_equals_cellwise(df: pd.DataFrame) -> None:
    """差分断言：快速路径与逐格实现的值、column_quality 逐项一致。

    dtype 唯一允许的差异：未发生数值/日期转换的文本列在快速路径下保持 str
    （逐格实现会膨胀成 object）；发生转换时两者 dtype 必须相同。
    """
    fast_df, fast_q = clean_dataframe(df.copy())
    ref_df, ref_q = _clean_dataframe_cellwise(df.copy())
    assert fast_q == ref_q
    assert fast_df.index.equals(df.index), "快速路径必须保持输入索引"
    for col in df.columns:
        fast_col = fast_df[col]
        ref_col = ref_df[col]
        fast_is_str = isinstance(fast_col.dtype, pd.StringDtype)
        ref_is_object = str(ref_col.dtype) == "object"
        if not (fast_is_str and ref_is_object):
            assert fast_col.dtype == ref_col.dtype, f"{col}: dtype {fast_col.dtype} != {ref_col.dtype}"

        fast_vals = fast_col.reset_index(drop=True)
        ref_vals = ref_col.reset_index(drop=True)
        fast_na = fast_vals.isna()
        ref_na = ref_vals.isna()
        assert fast_na.equals(ref_na), f"{col}: 缺失位置不一致"
        for i in range(len(fast_vals)):
            if fast_na.iat[i]:
                continue
            a, b = fast_vals.iat[i], ref_vals.iat[i]
            assert a == b, f"{col}[{i}]: {a!r} != {b!r}"


# 差分数据集：str dtype 文本列覆盖清洗规则会触及的各类形态与不受影响的形态
_DIFFERENTIAL_CASES = [
    ("missing_markers", {"标记": ["-", "—", "/", "\\", "无", "N/A", "None", " - ", "—\t", " null ", "n/a", "NA", "NULL"]}),
    ("empty_strings", {"值": ["", "", ""]}),
    ("empty_string_mixed", {"值": ["", "普通文本", "", "x"]}),
    ("fullwidth_symbols", {"标记": ["／", "＼", "－", "＋", "％", "．", "，", "－5", "１２３"]}),
    ("numbers", {"金额": ["¥1,234.50", "10万", "1.5亿", "50%", "１２３", "-5,000", "120元", "5 千", "10 万", "０.５", "．５", "3.5", ".5", "1.", "+5", "1e5", "￥２０", "-3", "500千"]}),
    ("dates", {"日期": ["2023-10-01", "2023/10/1", "2023.10.01", "2023年10月1日", "2023年10月", "2023-10", "20230101", "2021 -1-20", "20 26-1-2", "2023-2-30", "2023年 10月", "２０２３年１０月"]}),
    ("arabic_digit_dates", {"值": ["٢٠٢٣-١٠-٠١", "٢٠٢٣-١١-٠٥"]}),
    ("whitespace", {"文本": [" 中文 ", "english\t", "\u3000全角空格", "\u00a0nbsp", "line\n", "\x1cctl", "  ", "\u3000", "\v"]}),
    ("strip_only_changes", {"文本": ["  中文  ", "\u3000中文", "中文\u00a0", "中文\t "]})
    ,
    ("plain_text", {"文本": ["中文", "english", "under_score", "cust_12", "NO0000123", "预算10万", "约30", "abc１", "１２３abc", "ａｂｃ"]}),
    # inf 写法不参与数值分支（含 inf 的数值列会让逐格实现的 int64 转换抛
    # IntCastingNaNError，参照实现如此，快速路径保持一致），混入纯文本压低占比
    ("inf_as_text", {"值": ["inf", "Infinity", "-inf", "1e5", "1E5", "inf ", " inf", "普通文本", "备注"]}),
    ("scientific_numeric", {"值": ["1e5", "2e5", "3e5"]}),
    ("mixed", {"混合": ["10万", "2023-10-01", "普通文本", "-", "3.5", "2023-2-30", None, "¥5"]}),
    ("all_missing_markers", {"值": ["-", "—", "无"]}),
    ("with_nulls", {"值": ["1", None, "2", "—", "3"]}),
    ("single_row", {"值": ["x"]}),
    ("all_null", {"值": [None, None, None]}),
    ("code_column", {"编码": ["NO0000123", "NO0000124", "NO0000125", "NO0000126"]}),
    ("numeric_strings", {"值": ["1", "2", "3", "4"]}),
    ("numeric_strings_with_marker", {"值": ["1", "2", "-", "4"]}),
    ("date_strings", {"值": ["2024-01-01", "2024-01-02", "2024-01-03"]}),
    ("datetime_with_time", {"值": ["2024-01-01 09:00:00", "2024-01-02 10:30:00", "x"]}),
    ("sparse_dates", {"值": ["2023-10-01", "x1", "x2", "x3"]}),
    ("percent_column", {"占比": ["50%", "60%", "70%", "80%"]}),
]


class TestCleanDataframeFastPath:
    """快速路径与逐格实现的差分一致 + 预判/计数/回退行为。"""

    @pytest.mark.parametrize("name,columns", _DIFFERENTIAL_CASES, ids=[c[0] for c in _DIFFERENTIAL_CASES])
    def test_differential_matches_cellwise(self, name, columns):
        df = pd.DataFrame(columns)
        _assert_fast_equals_cellwise(df)

    def test_multi_text_columns_differential(self):
        """多文本列同表：每列独立走候选检测与列级重推断。"""
        df = pd.DataFrame({
            "城市": ["北京", "上海", " 广州 ", None, "深圳"],
            "金额": ["10万", "3.5", "-", "20%", "1,000"],
            "日期": ["2024-01-01", "2024-02-01", None, "2024年3月", "2024-04-02"],
            "备注": ["正常", "加急", "预算10万", "待定", "已完成"],
        })
        _assert_fast_equals_cellwise(df)

    def test_passthrough_columns_match_cellwise(self):
        """原生类型列直通：dtype、值、质量报告与逐格实现完全一致。"""
        df = pd.DataFrame({
            "i8": pd.Series(np.array([1, 2], dtype="int8")),
            "i16": pd.Series(np.array([-3, 4], dtype="int16")),
            "i32": pd.Series(np.array([5, -6], dtype="int32")),
            "i64": pd.Series([7, -8], dtype="int64"),
            "u8": pd.Series(np.array([0, 255], dtype="uint8")),
            "u16": pd.Series(np.array([1, 65535], dtype="uint16")),
            "u32": pd.Series(np.array([2, 100], dtype="uint32")),
            "f32_decimal": pd.Series(np.array([1.5, np.nan], dtype="float32")),
            "f32_integer": pd.Series(np.array([1.0, 2.0], dtype="float32")),
            "f32_all_missing": pd.Series(np.array([np.nan, np.nan], dtype="float32")),
            "f64_decimal": pd.Series([2.5, np.nan]),
            "f64_integer": pd.Series([3.0, 4.0]),
            "f64_mixed_missing": pd.Series([5.0, np.nan]),
            "f64_all_missing": pd.Series([np.nan, np.nan]),
            "flag": pd.Series([True, False]),
            "下单时间": pd.to_datetime(["2024-01-01 09:00:00", None]),
            "时间_us": pd.to_datetime(["2024-01-01", "2024-03-01"]).astype("datetime64[us]"),
            "时间_tz": pd.to_datetime(["2024-01-01", "2024-03-01"]).tz_localize("Asia/Shanghai"),
            "耗时": pd.to_timedelta(["1 days", None]),
        })
        _assert_fast_equals_cellwise(df)

    def test_object_column_mixed_types_match_cellwise(self):
        """object 列（Excel 读出的混合列）交逐格实现，结果一致。"""
        df = pd.DataFrame({
            "混合": pd.Series([1, "—", "abc", date(2024, 1, 1), None], dtype=object),
        })
        _assert_fast_equals_cellwise(df)

    def test_empty_string_nulled_and_counted(self):
        """空串按 missing 置空并计入 to_null（防候选检测回归再漏检空串）。"""
        df = pd.DataFrame({"c": pd.Series(["abc", "", "def", None, ""], dtype="str")})
        cleaned, quality = clean_dataframe(df)
        assert quality == {"c": {"dtype": "text", "to_null": 2}}
        vals = cleaned["c"].reset_index(drop=True).tolist()
        assert vals[0] == "abc" and vals[2] == "def"
        assert pd.isna(vals[1]) and pd.isna(vals[3]) and pd.isna(vals[4])

    def test_whitespace_only_strings_nulled_and_counted(self):
        """纯空白串（半角空格/全角空格/制表符）同样置空并计入 to_null。"""
        df = pd.DataFrame({"c": pd.Series([" ", "\u3000", "\t"], dtype="str")})
        cleaned, quality = clean_dataframe(df)
        assert quality == {"c": {"dtype": "text", "to_null": 3}}
        assert cleaned["c"].isna().all()

    def test_non_candidate_values_skip_clean_cell(self, monkeypatch):
        """非候选值不逐格调用 clean_cell：纯文本 0 次，混入 10 个脏值恰好 10 次。"""
        n = 100_000
        base = [f"cust_{i}" for i in range(n)]
        calls = {"count": 0}
        original = value_cleaner.clean_cell

        def counting(value):
            calls["count"] += 1
            return original(value)

        monkeypatch.setattr(value_cleaner, "clean_cell", counting)

        clean_dataframe(pd.DataFrame({"编码": base}))
        assert calls["count"] == 0

        dirty_pos = list(range(0, 1000, 100))  # 10 个位置
        dirty_df = pd.DataFrame({"编码": base})
        dirty_df.loc[dirty_pos, "编码"] = ["—", "10万", "-", "50%", "1,234", "无", "3.5亿", " ¥2 ", "2023-10-01", "2023年5月"]
        clean_dataframe(dirty_df)
        assert calls["count"] == 10

    def test_date_inference_sampling_precheck(self, monkeypatch):
        """日期推断预判：无日期形态的 10 万行编码列不做全量 to_datetime（≤1 万）。"""
        n = 100_000
        lengths = []
        original = pd.to_datetime

        def spy(arg, *args, **kwargs):
            lengths.append(len(arg))
            return original(arg, *args, **kwargs)

        monkeypatch.setattr(pd, "to_datetime", spy)
        clean_dataframe(pd.DataFrame({"编码": [f"NO{i:07d}" for i in range(n)]}))
        assert lengths, "抽样预判应发生（样本推断）"
        assert max(lengths) <= 10_000

    def test_numeric_inference_precheck(self, monkeypatch):
        """数值推断预判：形态上不可能是数字的列（纯文本、含数字的编码）不调用 pd.to_numeric。"""
        original = pd.to_numeric

        def spy(arg, *args, **kwargs):
            spy.lengths.append(len(arg))
            return original(arg, *args, **kwargs)

        spy.lengths = []
        monkeypatch.setattr(pd, "to_numeric", spy)

        clean_dataframe(pd.DataFrame({"文本": ["中文内容"] * 1000}))
        clean_dataframe(pd.DataFrame({"编码": [f"编码{i}" for i in range(1000)]}))
        assert spy.lengths == []

    def test_dedup_clean_cell_call_count(self, monkeypatch):
        """候选值去重：10 万行只有 365 个日期串 + 5 个缺失标记，clean_cell 只对唯一值调用（≤370 次）。"""
        n = 100_000
        rng = np.random.default_rng(7)
        date_vals = [
            (pd.Timestamp("2024-01-01") + pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(365)
        ]
        tokens = np.array(date_vals + ["-", "无", "N/A", "/", "—"], dtype=object)
        vals = [str(v) for v in rng.choice(tokens, size=n)]
        calls = {"count": 0}
        original = value_cleaner.clean_cell

        def counting(value):
            calls["count"] += 1
            return original(value)

        monkeypatch.setattr(value_cleaner, "clean_cell", counting)
        clean_dataframe(pd.DataFrame({"日期": pd.Series(vals, dtype="str")}))
        assert calls["count"] <= 370

    def test_repeated_values_differential(self):
        """重复取值的数值/日期/缺失标记列：值与质量逐项一致，计数按出现次数累计。"""
        df = pd.DataFrame({
            "金额": ["10万"] * 500 + ["3.5"] * 300 + ["¥2"] * 199 + ["-"],
            "日期": ["2024-01-01"] * 400 + ["2024年2月"] * 350 + ["2023-2-30"] * 249 + ["备注"],
            "标记": ["-"] * 300 + ["无"] * 200 + ["备注甲"] * 499 + ["N/A"],
        })
        _assert_fast_equals_cellwise(df)
        fast_q = clean_dataframe(df.copy())[1]
        assert fast_q["金额"]["converted"] == 999 and fast_q["金额"]["to_null"] == 1
        assert fast_q["日期"]["converted"] == 750 and fast_q["日期"]["to_null"] == 250
        assert fast_q["日期"]["granularity"] == "month"
        assert fast_q["标记"]["to_null"] == 501

    def test_examples_failed_positional_order(self):
        """examples_failed 按位置顺序取前 5 个非法日期原值：同一非法值重复出现不改变顺序。"""
        bad = "2023-2-30"
        vals = [
            "2024-01-01", bad, "2024-01-02", "2024-01-03", bad, "2024-01-04",
            bad, "2024-01-05", bad, "2024-01-06", bad, "2024-01-07",
        ]
        df = pd.DataFrame({"日期": pd.Series(vals, dtype="str")})
        _assert_fast_equals_cellwise(df)
        fast_q = clean_dataframe(df.copy())[1]
        assert fast_q["日期"]["examples_failed"] == [bad] * 5

    def test_str_dtype_kept_for_null_only_columns(self):
        """仅置空未转换（缺失标记/空串/纯空白）的文本列保持 str dtype，值与质量与逐格一致。"""
        cases = [
            ["-", "无", "-", "备注"],
            ["", "", "x", ""],
            [" ", "\t", "a", "\u3000"],
            ["-", "—", "/", "无"],
        ]
        for vals in cases:
            df = pd.DataFrame({"c": pd.Series(vals, dtype="str")})
            fast_df, fast_q = clean_dataframe(df.copy())
            ref_df, ref_q = _clean_dataframe_cellwise(df.copy())
            assert isinstance(fast_df["c"].dtype, pd.StringDtype), f"{vals}: 应保持 str dtype"
            assert fast_q == ref_q
            fast_na = fast_df["c"].isna()
            ref_na = ref_df["c"].isna()
            assert fast_na.equals(ref_na)
            for i in range(len(df)):
                if fast_na.iat[i]:
                    continue
                assert fast_df["c"].iat[i] == ref_df["c"].iat[i]

    def test_numeric_shape_precheck_skips_full_to_numeric(self, monkeypatch):
        """数值形态预判：含数字但形态不像数字的 10 万行编码列不做整列 pd.to_numeric；
        科学计数法文本列仍走数值分支并被转换。"""
        n = 100_000
        lengths = []
        original = pd.to_numeric

        def spy(arg, *args, **kwargs):
            lengths.append(len(arg))
            return original(arg, *args, **kwargs)

        monkeypatch.setattr(pd, "to_numeric", spy)

        clean_dataframe(pd.DataFrame({"编码": [f"NO{i:07d}" for i in range(n)]}))
        assert not lengths or max(lengths) < n, "不应触发整列 pd.to_numeric"

        lengths.clear()
        df2 = pd.DataFrame({"值": pd.Series(["1e5", "2.5e-3", "3E2"] * 40, dtype="str")})
        cleaned, quality = clean_dataframe(df2)
        assert lengths and max(lengths) == 120, "数值占比达阈值的列应做整列推断"
        # 科学计数法 clean_cell 不转（动作空串），由列级数值推断转换，converted 不计数
        assert quality["值"] == {"dtype": "decimal"}
        assert cleaned["值"].tolist() == [100000.0, 0.0025, 300.0] * 40

    def test_exotic_numeric_forms_differential(self):
        """数值预判正则超集形态：全角指数数字、指数段内部空白、带前导空白的正号写法
        等可被 pd.to_numeric 解析为有限数，两路径的值与质量逐项一致且都走数值分支。"""
        vals = [
            "１e５",  # 全角尾数+全角指数数字 -> 1e5
            " 2E＋３ ",  # 首尾空白+全角指数符号 -> 2E+3
            "－4e－２",  # 全角首尾符号 -> -4e-2
            "\u3000＋1e ＋２",  # 前导全角空白+正号+指数段内空白 -> +1e +2
            "＋3E0",  # 全角正号
            "７e０",  # 全角尾数+全角指数数字
            "+4e\n2",  # 指数段内部空白（e 与指数数字之间）-> 4e2
            "+1.5E\n３",  # 指数段内部空白+全角指数数字 -> 1.5E+3
            " ７．5e－１ ",  # 首尾空白+全角小数点+全角指数符号 -> 7.5e-1
            "文本",  # 唯一非数值
        ]
        df = pd.DataFrame({"值": pd.Series(vals, dtype="str")})
        _assert_fast_equals_cellwise(df)
        fast_df, fast_q = clean_dataframe(df.copy())
        assert fast_q["值"]["dtype"] == "decimal", "9/10 可解析应走数值分支（预判正则不得漏命中）"
        expected = [100000.0, 2000.0, -0.04, 100.0, 3.0, 7.0, 400.0, 1500.0, 0.75]
        got = fast_df["值"].tolist()
        for i, v in enumerate(expected):
            assert got[i] == pytest.approx(v), f"第 {i} 个值 {vals[i]!r}: {got[i]!r} != {v}"
        assert pd.isna(got[9])

    def test_fallback_without_pyarrow(self, monkeypatch):
        """无 pyarrow 时回退逐格实现，结果与 _clean_dataframe_cellwise 一致。"""
        df = pd.DataFrame({
            "单价": ["10万", "20万", "-", "5"],
            "文本": [" a ", "b", " c ", "d"],
        })
        monkeypatch.setitem(sys.modules, "pyarrow.compute", None)
        fast_df, fast_q = clean_dataframe(df)
        ref_df, ref_q = _clean_dataframe_cellwise(df)
        assert fast_q == ref_q
        for col in df.columns:
            assert fast_df[col].dtype == ref_df[col].dtype
            fast_na = fast_df[col].isna()
            ref_na = ref_df[col].isna()
            assert fast_na.equals(ref_na)
            for i in range(len(fast_df)):
                if fast_na.iat[i]:
                    continue
                assert fast_df[col].iat[i] == ref_df[col].iat[i]
