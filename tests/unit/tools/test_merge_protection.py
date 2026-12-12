"""merge 关联保护单测（设计 §5.8，Phase 4）。

覆盖：关联时指定列、膨胀预检（四种 how 精确、超限拒绝、拒绝时不读其他列）、
空键不参与关联（与数据库预期一致、无空键时与改动前实现逐行一致）、校验顺序
与文案不变、merge_info 回执与未匹配过半提示。
"""

import collections
from datetime import datetime
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from src.tools.data_analysis import data_analyzer as da_mod
from src.tools.data_analysis.data_analyzer import DataAnalyzer

pytestmark = pytest.mark.tools


@pytest.fixture(autouse=True)
def _isolated_tenants_root(tmp_path, monkeypatch):
    from src.core import storage as storage_mod
    monkeypatch.setattr(storage_mod, "_TENANTS_ROOT", str(tmp_path / "tenants"))
    return tmp_path


@pytest.fixture
def analyzer():
    return DataAnalyzer(session_id="p4-merge")


def _register(analyzer, name, frame):
    analyzer.store_dataframe(name, frame)
    return name


def _agent(analyzer):
    """AnalysisAgent 实例（_handle_data_method 差分用，LLM 网关为替身）。"""
    from src.tools.data_analysis.analysis_agent import AnalysisAgent
    gateway = MagicMock()
    gateway.get_model_name = MagicMock(return_value="test-model")
    gateway.get_provider_name = MagicMock(return_value="test-provider")
    return AnalysisAgent(gateway, analyzer, "p4-merge-agent", tables_metadata=[])


# 改动前（commit cecc00f02）的 merge 方法代码原文（git show HEAD 提取，方法 docstring
# 已剥离——含三引号无法嵌入；对行为无影响），作无空键场景的行为差分基准。
# 容器内没有 git，无法在测试运行时调 git show，故生成后嵌入本文件。
_OLD_MERGE_METHOD = """
    def merge(
        self,
        left_ref: str,
        right_ref: str,
        left_on: str,
        right_on: str,
        how: str = "left",
    ) -> pd.DataFrame:
        left_df = self._resolve_source(left_ref)
        if left_df is None:
            raise ValueError(f"左表不存在: {left_ref}")
        right_df = self._resolve_source(right_ref)
        if right_df is None:
            raise ValueError(f"右表不存在: {right_ref}")

        if left_on not in left_df.columns:
            raise ValueError(f"左表关联列不存在: {left_on}")
        if right_on not in right_df.columns:
            raise ValueError(f"右表关联列不存在: {right_on}")

        if how not in ("left", "inner", "outer", "right"):
            raise ValueError(f"不支持的关联方式: {how}")

        result = pd.merge(left_df, right_df, left_on=left_on, right_on=right_on, how=how)
        return result.reset_index(drop=True)
"""


class _OldMergeBaseline:
    """旧实现的 merge 方法宿主：_resolve_source 返回注入的完整帧。"""

    def __init__(self, sources):
        self._sources = sources

    def _resolve_source(self, ref, columns=None):
        return self._sources[ref]


def _old_merge(left_df, right_df, left_on, right_on, how):
    import textwrap
    exec_ns = {"pd": pd}
    exec(textwrap.dedent(_OLD_MERGE_METHOD), exec_ns)
    shim = _OldMergeBaseline({"l": left_df, "r": right_df})
    return exec_ns["merge"](shim, "l", "r", left_on, right_on, how)


class TestMergeColumnSelection:
    """B.1 关联时指定列：结果只含关联列加指定列；不传读全部列；不存在的列丢弃。"""

    def test_columns_same_key_name(self, analyzer):
        left = pd.DataFrame({"id": [1, 2], "region": ["华东", "华北"], "amount": [10.0, 20.0]})
        right = pd.DataFrame({"id": [1, 2], "name": ["甲", "乙"], "memo": ["x", "y"]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "id", "id", how="inner",
                                left_columns=["amount"], right_columns=["name"])
        assert list(result.columns) == ["id", "amount", "name"]
        assert result["name"].tolist() == ["甲", "乙"]

    def test_columns_different_key_names(self, analyzer):
        left = pd.DataFrame({"lid": [1, 2], "region": ["华东", "华北"], "amount": [10.0, 20.0]})
        right = pd.DataFrame({"rid": [1, 2], "name": ["甲", "乙"]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "lid", "rid", how="inner",
                                left_columns=["region"], right_columns=["name"])
        assert list(result.columns) == ["lid", "region", "rid", "name"]

    def test_no_columns_reads_all(self, analyzer):
        left = pd.DataFrame({"id": [1], "region": ["华东"], "amount": [1.0]})
        right = pd.DataFrame({"id": [1], "name": ["甲"], "memo": ["x"]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "id", "id", how="left")
        assert list(result.columns) == ["id", "region", "amount", "name", "memo"]

    def test_missing_columns_dropped(self, analyzer):
        left = pd.DataFrame({"id": [1], "region": ["华东"]})
        right = pd.DataFrame({"id": [1], "name": ["甲"]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "id", "id", how="left",
                                left_columns=["region", "ghost", "id"],
                                right_columns=["missing"])
        # 不存在的列静默丢弃：左表读 关联列+region，右表指定列全不存在只读关联列；
        # 关联列与指定列去重
        assert list(result.columns) == ["id", "region"]

    def test_read_columns_match_file_order(self, analyzer):
        left = pd.DataFrame({"id": [1], "b": [1], "a": [2], "region": ["华东"]})
        right = pd.DataFrame({"id": [1], "name": ["甲"]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "id", "id", how="inner",
                                left_columns=["a", "region", "b"], right_columns=["name"])
        # 读取列按状态文件原顺序，不是调用方给的顺序
        assert list(result.columns) == ["id", "b", "a", "region", "name"]


class TestExpansionPrecheck:
    """B.3 膨胀预检：四种 how 下预检行数与实际关联行数逐例相等；超限被拒。"""

    CASES = [
        ("dup-both", [1, 1, 2, 2, 3], [1, 1, 2, 4]),
        ("one-side-only", [1, 2, 9], [2, 3]),
        ("nulls-both", [1, None, 2, None], [None, 2, 2, 3]),
        ("nan-none-mix", [1, np.nan, None], [np.nan, None, 2]),
        ("empty-right", [1, 2], []),
        ("no-nulls", [1, 1, 2], [2, 3, 3]),
    ]

    @pytest.mark.parametrize("how", ["left", "inner", "right", "outer"])
    @pytest.mark.parametrize("name,left_vals,right_vals", CASES)
    def test_estimate_matches_actual_rows(self, analyzer, name, left_vals, right_vals, how):
        _register(analyzer, "l", pd.DataFrame({"k": pd.Series(left_vals, dtype="object"),
                                               "x": range(len(left_vals))}))
        _register(analyzer, "r", pd.DataFrame({"k": pd.Series(right_vals, dtype="object"),
                                               "y": range(len(right_vals))}))
        result = analyzer.merge("l", "r", "k", "k", how=how)
        assert len(result) == self._expected_rows(left_vals, right_vals, how), (name, how)
        assert len(result) == result.attrs["merge_info"]["result_rows"]

    @staticmethod
    def _expected_rows(left_vals, right_vals, how):
        left_counts = collections.Counter(v for v in left_vals if v == v and v is not None)
        right_counts = collections.Counter(v for v in right_vals if v == v and v is not None)
        paired = sum(c * right_counts.get(k, 0) for k, c in left_counts.items())
        left_matched = sum(c for k, c in left_counts.items() if k in right_counts)
        right_matched = sum(c for k, c in right_counts.items() if k in left_counts)
        n_left_null = sum(1 for v in left_vals if v != v or v is None)
        n_right_null = sum(1 for v in right_vals if v != v or v is None)
        n_left = len(left_vals)
        n_right = len(right_vals)
        if how == "inner":
            return paired
        if how == "left":
            return n_left - left_matched + paired
        if how == "right":
            return (n_right - n_right_null) - right_matched + paired + n_right_null
        return (n_left - left_matched) + (n_right - n_right_null) \
            - right_matched + paired + n_right_null

    def test_row_limit_rejected(self, analyzer, monkeypatch):
        _register(analyzer, "l", pd.DataFrame({"k": [1, 2, 3], "v": [1, 2, 3]}))
        _register(analyzer, "r", pd.DataFrame({"k": [1, 2, 3], "w": [1, 2, 3]}))
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 2)
        with pytest.raises(ValueError) as exc_info:
            analyzer.merge("l", "r", "k", "k", how="inner")
        message = str(exc_info.value)
        assert message.startswith("关联结果约 3 行 × 3 列，超过上限（500 万行或 2000 万个值）。")
        assert "left_columns/right_columns" in message

    def test_cell_limit_rejected(self, analyzer, monkeypatch):
        _register(analyzer, "l", pd.DataFrame({"k": [1, 2, 3], "v1": [1, 2, 3]}))
        _register(analyzer, "r", pd.DataFrame({"k": [1, 2, 3], "w1": [1, 2, 3]}))
        # 3 行未超行数上限（10），但 3 行 × 3 列 = 9 个值超过 8 的值上限
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 10)
        monkeypatch.setattr(da_mod, "BIG_RESULT_CELL_LIMIT", 8)
        with pytest.raises(ValueError, match="超过上限"):
            analyzer.merge("l", "r", "k", "k", how="inner")

    def test_rejected_without_reading_other_columns(self, analyzer, monkeypatch):
        """膨胀被拒时只读键列，不读其他列。"""
        _register(analyzer, "l", pd.DataFrame({"k": [1, 2, 3], "v1": [1, 2, 3]}))
        _register(analyzer, "r", pd.DataFrame({"k": [1, 2, 3], "w1": [1, 2, 3]}))
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 1)
        reads = []
        real_resolve = analyzer._resolve_source

        def spy(ref, columns=None):
            reads.append((ref, tuple(columns or ())))
            return real_resolve(ref, columns=columns)

        monkeypatch.setattr(analyzer, "_resolve_source", spy)
        with pytest.raises(ValueError):
            analyzer.merge("l", "r", "k", "k", how="inner")
        # 只有两键列读取，没有带其他列的读取
        assert reads == [("l", ("k",)), ("r", ("k",))]

    def test_expansion_rejection_after_validation_order(self, analyzer, monkeypatch):
        """膨胀拒绝排在五项既有校验之后。"""
        _register(analyzer, "l", pd.DataFrame({"k": [1], "v": [1]}))
        _register(analyzer, "r", pd.DataFrame({"k": [1], "w": [1]}))
        monkeypatch.setattr(da_mod, "MERGE_RESULT_ROW_LIMIT", 0)
        # 关联方式不合法时仍报旧文案，先于膨胀拒绝
        with pytest.raises(ValueError, match="不支持的关联方式"):
            analyzer.merge("l", "r", "k", "k", how="cross")
        # 关联列缺失时先报列错误
        with pytest.raises(ValueError, match="左表关联列不存在"):
            analyzer.merge("l", "r", "missing", "k", how="inner")


class TestNullKeys:
    """B.4 空键不参与关联：四种 how 与数据库关联预期逐行一致。"""

    @pytest.mark.parametrize("how", ["left", "inner", "right", "outer"])
    def test_null_keys_match_database_semantics(self, analyzer, how):
        left = pd.DataFrame({
            "k": pd.Series(["a", "a", "b", None, "c"], dtype="object"),
            "lx": [1, 2, 3, 4, 5],
        })
        right = pd.DataFrame({
            "k": pd.Series([None, "a", "b", "b", "d"], dtype="object"),
            "ry": [10, 11, 12, 13, 14],
        })
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "k", "k", how=how)
        got = collections.Counter(
            tuple(None if pd.isna(v) else v for v in (k, lx, ry))
            for k, lx, ry in zip(result["k"], result["lx"], result["ry"])
        )
        assert got == collections.Counter(self._expected_pairs(left, right, how)), how

    @staticmethod
    def _expected_pairs(left, right, how):
        """数据库 LEFT/INNER/RIGHT/FULL OUTER JOIN 的行级预期：键相等才匹配，
        空键不匹配、不互相配对。"""
        import itertools
        left_rows = list(left.itertuples(index=False))
        right_rows = list(right.itertuples(index=False))

        def is_null(v):
            return v != v or v is None

        matched_left_keys = {lk for lk, _ in left_rows
                             if not is_null(lk) and any(
                                 not is_null(rk) and lk == rk for rk, _ in right_rows)}
        matched_right_keys = {rk for rk, _ in right_rows
                              if not is_null(rk) and any(
                                  not is_null(lk) and lk == rk for lk, _ in left_rows)}
        out = [(lk, lx, ry) for (lk, lx), (rk, ry) in itertools.product(left_rows, right_rows)
               if not is_null(lk) and not is_null(rk) and lk == rk]
        if how in ("left", "outer"):
            out += [(lk, lx, None) for lk, lx in left_rows
                    if is_null(lk) or lk not in matched_left_keys]
        if how in ("right", "outer"):
            out += [(rk, None, ry) for rk, ry in right_rows
                    if is_null(rk) or rk not in matched_right_keys]
        return out

    @pytest.mark.parametrize("how", ["left", "inner", "right", "outer"])
    @pytest.mark.parametrize("columns", [None, (["lx"], ["ry"])])
    def test_no_null_keys_matches_old_implementation(self, analyzer, how, columns):
        """没有空键时结果与改动前完全一致（列顺序、取值、行数，git HEAD 差分）。"""
        left = pd.DataFrame({"k": [1, 1, 2, 3], "lx": [10, 11, 12, 13]})
        right = pd.DataFrame({"k": [1, 2, 2, 4], "ry": [20, 21, 22, 23]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "k", "k", how=how,
                                left_columns=columns[0] if columns else None,
                                right_columns=columns[1] if columns else None)
        # 旧实现不支持列投影：按新实现的读取口径投影后交给旧实现关联
        old_left = left if not columns else left[["k", "lx"]]
        old_right = right if not columns else right[["k", "ry"]]
        old_result = _old_merge(old_left, old_right, "k", "k", how)
        assert list(result.columns) == list(old_result.columns)
        assert len(result) == len(old_result)
        pd.testing.assert_frame_equal(
            result.sort_values(list(result.columns)).reset_index(drop=True),
            old_result.sort_values(list(old_result.columns)).reset_index(drop=True),
        )

    def test_empty_string_key_still_matches(self, analyzer):
        """空字符串不算空键：空串与空串相互匹配。"""
        left = pd.DataFrame({"k": ["", "a"], "lx": [1, 2]})
        right = pd.DataFrame({"k": ["", "b"], "ry": [10, 20]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "k", "k", how="inner")
        assert len(result) == 1
        assert result["lx"].iloc[0] == 1 and result["ry"].iloc[0] == 10


class TestValidationOrder:
    """B.2 校验顺序与文案与改动前一致（5 个既有错误用例 + 优先级）。"""

    def test_left_table_not_found(self, analyzer):
        _register(analyzer, "r", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="左表不存在"):
            analyzer.merge("no_left", "r", "id", "id")

    def test_right_table_not_found(self, analyzer):
        _register(analyzer, "l", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="右表不存在"):
            analyzer.merge("l", "no_right", "id", "id")

    def test_left_table_checked_before_right(self, analyzer):
        with pytest.raises(ValueError, match="左表不存在"):
            analyzer.merge("no_left", "no_right", "id", "id")

    def test_left_column_not_found(self, analyzer):
        _register(analyzer, "l", pd.DataFrame({"id": [1], "v": [1]}))
        _register(analyzer, "r", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="左表关联列不存在"):
            analyzer.merge("l", "r", "no_col", "id")

    def test_right_column_not_found(self, analyzer):
        _register(analyzer, "l", pd.DataFrame({"id": [1], "v": [1]}))
        _register(analyzer, "r", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="右表关联列不存在"):
            analyzer.merge("l", "r", "id", "no_col")

    def test_invalid_how(self, analyzer):
        _register(analyzer, "l", pd.DataFrame({"id": [1], "v": [1]}))
        _register(analyzer, "r", pd.DataFrame({"id": [1], "v": [1]}))
        with pytest.raises(ValueError, match="不支持的关联方式"):
            analyzer.merge("l", "r", "id", "id", how="cross")


class TestArbitraryPathSourceMerge:
    """文件路径来源逃生开关保持旧行为（_resolve_source 注释约定：低层直调旧行为）。"""

    def test_merge_csv_file_paths(self, tmp_path):
        left_csv = tmp_path / "left.csv"
        pd.DataFrame({"id": [1, 2], "name": ["甲", "乙"]}).to_csv(left_csv, index=False)
        right_csv = tmp_path / "right.csv"
        pd.DataFrame({"id": [1, 3], "score": [90, 70]}).to_csv(right_csv, index=False)
        analyzer = DataAnalyzer(session_id="p4-merge-path",
                                allow_arbitrary_path_source=True)
        result = analyzer.merge(str(left_csv), str(right_csv), "id", "id", how="inner")
        # 旧行为：读全部列关联
        assert list(result.columns) == ["id", "name", "score"]
        assert len(result) == 1
        assert result["score"].iloc[0] == 90

    def test_missing_file_path_not_found(self, tmp_path):
        analyzer = DataAnalyzer(session_id="p4-merge-path2",
                                allow_arbitrary_path_source=True)
        with pytest.raises(ValueError, match="左表不存在"):
            analyzer.merge(str(tmp_path / "nope.csv"), str(tmp_path / "nope2.csv"),
                           "id", "id")

    def test_switch_off_still_rejects_file_paths(self, tmp_path):
        """生产路径开关关闭：存在的文件路径来源仍按新口径拒绝。"""
        csv_path = tmp_path / "left.csv"
        pd.DataFrame({"id": [1]}).to_csv(csv_path, index=False)
        analyzer = DataAnalyzer(session_id="p4-merge-path3")
        with pytest.raises(ValueError, match="左表不存在"):
            analyzer.merge(str(csv_path), str(csv_path), "id", "id")


class TestMergeReceipt:
    """B.5 merge_info 回执与未匹配过半提示。"""

    def _merge_result(self, analyzer):
        left = pd.DataFrame({"k": ["a", "b", "c", "d"], "lx": [1, 2, 3, 4]})
        right = pd.DataFrame({"k": ["a", "x"], "ry": [10, 20]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        return analyzer.merge("l", "r", "k", "k", how="left")

    def test_merge_info_in_attrs(self, analyzer):
        result = self._merge_result(analyzer)
        info = result.attrs["merge_info"]
        assert info["left_rows"] == 4
        assert info["right_rows"] == 2
        assert info["result_rows"] == len(result)
        assert info["left_matched"] == 1
        assert info["left_unmatched"] == 3
        assert info["right_matched"] == 1
        assert info["right_unmatched"] == 1
        # 中间变量引用：不标取数时间
        assert "left_data_time" not in info
        assert "right_data_time" not in info

    def test_merge_info_in_tool_result_with_hint(self, analyzer):
        result = self._merge_result(analyzer)
        out = _agent(analyzer)._handle_data_method(
            "merge", "joined", result,
            {"left_ref": "l", "right_ref": "r", "how": "left"})
        assert out["merge_info"]["left_unmatched"] == 3
        assert "请检查关联键与关联方式" in out["hint"]
        assert "3/4" in out["hint"]

    def test_no_hint_below_half(self, analyzer):
        left = pd.DataFrame({"k": ["a", "b", "c"], "lx": [1, 2, 3]})
        right = pd.DataFrame({"k": ["a", "b"], "ry": [10, 20]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "k", "k", how="inner")
        out = _agent(analyzer)._handle_data_method(
            "merge", "joined", result,
            {"left_ref": "l", "right_ref": "r", "how": "inner"})
        assert out["merge_info"]["left_unmatched"] == 1
        assert "请检查关联键与关联方式" not in out["hint"]

    def test_right_side_hint_for_right_join(self, analyzer):
        left = pd.DataFrame({"k": ["a"], "lx": [1]})
        right = pd.DataFrame({"k": ["a", "x", "y"], "ry": [10, 20, 30]})
        _register(analyzer, "l", left)
        _register(analyzer, "r", right)
        result = analyzer.merge("l", "r", "k", "k", how="right")
        out = _agent(analyzer)._handle_data_method(
            "merge", "joined", result,
            {"left_ref": "l", "right_ref": "r", "how": "right"})
        assert "右表有 2/3 行未匹配到任何关联行" in out["hint"]

    def test_data_time_only_for_direct_table_refs(self, analyzer):
        """直接引用已加载库表时回执带取数时间；引用中间变量时不标。"""
        big = pd.DataFrame({"k": ["a", "b"], "lx": [1, 2]})
        analyzer._tables["doc_l"] = analyzer._write_state(big, "table_doc_l")
        analyzer._table_rows["doc_l"] = len(big)
        expected_time = datetime.fromtimestamp(1765400000.0).strftime("%Y-%m-%d %H:%M:%S")
        analyzer._table_meta["doc_l"] = {"table_name": "左表", "data_time": 1765400000.0}
        analyzer.store_dataframe("r", pd.DataFrame({"k": ["a"], "ry": [10]}))
        result = analyzer.merge("doc_l", "r", "k", "k", how="inner")
        info = result.attrs["merge_info"]
        assert info["left_data_time"] == expected_time
        assert "right_data_time" not in info
