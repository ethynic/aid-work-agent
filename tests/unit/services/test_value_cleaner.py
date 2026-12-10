"""value_cleaner 值级确定性清洗单测（设计 docs/subagent/data-analysis/excel-upload-validation-design.md §7.2）。"""

import pandas as pd
import pytest

from src.services.data_analysis.value_cleaner import (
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
