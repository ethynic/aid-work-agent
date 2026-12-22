"""打包脚本 package_win.py 门禁纯逻辑的单元测试。

只测构造数据上的判断逻辑（体积、禁入包、模块集合比对、安装包成员比对、
top 包聚合、EXTRA_PROJECT_MODULES 解析）；读真实归档的函数不在此测，
由完整打包（package_win.py 全流程）覆盖。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)

MiB = 1024 * 1024


@pytest.fixture(scope="module")
def pw():
    sys.path.insert(0, str(CLI_ROOT))
    try:
        import package_win

        yield package_win
    finally:
        sys.path.remove(str(CLI_ROOT))


class TestSizeGate:
    def test_within_limit_ok(self, pw):
        assert pw.gate_size(70 * MiB, 80 * MiB) is None
        assert pw.gate_size(80 * MiB, 80 * MiB) is None

    def test_over_limit_reports_numbers(self, pw):
        message = pw.gate_size(81 * MiB, 80 * MiB)
        assert message is not None
        assert "84,934,656" in message  # 81 MiB 的字节数
        assert "83,886,080" in message  # 80 MiB 的字节数


class TestForbiddenTopLevel:
    def test_detects_forbidden_in_mixed_names(self, pw):
        names = [
            "src.services.billing",
            "main",
            "runtime.config",
            "onnxruntime\\capi\\onnxruntime_pybind11_state.pyd",
            "pandas.core.frame",
            "lxml/etree.py",
            "chardet",
            "playwright/driver/node.exe",
            "base_library.zip",
        ]
        assert pw.forbidden_top_level_present(names) == [
            "chardet", "lxml", "onnxruntime", "pandas",
        ]

    def test_clean_names_pass(self, pw):
        names = [
            "src.services.association_batch_enrichment",
            "httpx",
            "pydantic",
            "openpyxl",
            "playwright/driver/node.exe",
            "loguru",
            "yaml",
            "dotenv",
            "scripts\\llm_judge.py",
            "PYZ.pyz",
        ]
        assert pw.forbidden_top_level_present(names) == []


class TestProjectModuleDiff:
    def test_equal_sets(self, pw):
        assert pw.project_module_diff({"src.a", "runtime.b"}, {"runtime.b", "src.a"}) == ([], [])

    def test_missing_and_extra(self, pw):
        missing, extra = pw.project_module_diff(
            {"src.a", "src.b", "main"}, {"src.a", "src.leak"}
        )
        assert missing == ["main", "src.b"]
        assert extra == ["src.leak"]


class TestInstallerMemberIssues:
    def test_matching_crc_and_size_ok(self, pw):
        entries = {
            "resources/cli/association-cli.exe": (0xAABBCCDD, 1234),
            "resources/app.asar": (0x11223344, 5678),
        }
        expected = {
            "resources/cli/association-cli.exe": (0xAABBCCDD, 1234),
            "resources/app.asar": (0x11223344, 5678),
        }
        assert pw.installer_member_issues(entries, expected) == []

    def test_missing_member_reported(self, pw):
        issues = pw.installer_member_issues({}, {"resources/app.asar": (1, 2)})
        assert len(issues) == 1
        assert "resources/app.asar" in issues[0]

    def test_crc_mismatch_reported(self, pw):
        issues = pw.installer_member_issues(
            {"resources/cli/association-cli.exe": (0x1, 100)},
            {"resources/cli/association-cli.exe": (0x2, 100)},
        )
        assert issues == ["CRC32 不一致: resources/cli/association-cli.exe"]

    def test_size_mismatch_reported(self, pw):
        issues = pw.installer_member_issues(
            {"resources/cli/association-cli.exe": (0x1, 100)},
            {"resources/cli/association-cli.exe": (0x1, 200)},
        )
        assert issues == ["大小不一致: resources/cli/association-cli.exe"]


class TestLargestTopLevel:
    def test_aggregates_by_top_level_descending(self, pw):
        items = [
            ("src.services.a", 10),
            ("numpy\\f\\ufunc.py", 500),
            ("src.services.b", 40),
            ("playwright/driver/node.exe", 300),
            ("pandas", 200),
        ]
        top = pw.largest_top_level(items, count=3)
        assert top == [("numpy", 500), ("playwright", 300), ("pandas", 200)]

    def test_count_bounds_result(self, pw):
        items = [("a", 1), ("b", 2), ("c", 3)]
        assert pw.largest_top_level(items, count=2) == [("c", 3), ("b", 2)]


class TestReadExtraModules:
    def test_reads_registered_list(self, pw):
        spec = 'EXTRA_PROJECT_MODULES: list[str] = ["src.foo.bar", "src.baz"]\n'
        assert pw.read_extra_modules(spec) == ["src.foo.bar", "src.baz"]

    def test_empty_list(self, pw):
        spec = "EXTRA_PROJECT_MODULES: list[str] = []\n"
        assert pw.read_extra_modules(spec) == []

    def test_missing_assignment_yields_empty(self, pw):
        assert pw.read_extra_modules("a = 1\n") == []


class TestRunReachabilityAncestors:
    def test_registered_extra_brings_ancestors_into_expected_set(self, pw):
        """登记不可达包下的模块时，期望集合要含其祖先包（src.db 有 __init__.py）。"""
        expected = pw.run_reachability(["src.db.database"])
        assert "src.db.database" in expected
        assert "src.db" in expected

    def test_registered_extra_without_ancestors_keeps_set_exact(self, pw):
        expected = pw.run_reachability([])
        assert "src.db.database" not in expected
        assert "src.db" not in expected
