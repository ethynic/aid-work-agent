"""Phase 8 独立补测：文心移除后的打包与入口契约（纯源码/AST 断言）。

契约（docs/tools/association-client-design.md §3.5 2026-12-22 更新段）：
- 浏览器模块改名为 runtime/collector_browser.py，错误码 WENXIN_BROWSER_NOT_READY
  改名 BROWSER_NOT_READY → build.spec 的 hiddenimports 必须含 runtime.collector_browser
  且不含任何 wenxin 模块（漏登记会让 PyInstaller 打包缺模块、客户端启动即崩）；
- 文心网页采集整体移除 → src/ 与 clients/association-client-cli/ 的 .py 源码
  不得再有 wenxin/文心 引用；
- main.py 构造 ProjectAssociationProviders 时不再传任何 wenxin 参数
  （providers 构造签名已删 wenxin_secretary_mobile_provider）。
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_ROOT = REPO_ROOT / "clients" / "association-client-cli"


def test_build_spec_hiddenimports_cover_collector_browser_and_no_wenxin():
    spec = (CLI_ROOT / "build.spec").read_text(encoding="utf-8")
    assert "runtime.collector_browser" in spec
    assert "wenxin" not in spec.lower()


def test_server_and_cli_sources_have_no_wenxin_references():
    """src/ 与 clients/association-client-cli/ 的 .py 源码无 wenxin/文心 引用。"""
    offenders = []
    for base in (REPO_ROOT / "src", CLI_ROOT):
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            lowered = text.lower()
            if "wenxin" in lowered or "文心" in text:
                offenders.append(str(path))
    assert offenders == []


def _providers_construction_keywords():
    tree = ast.parse((CLI_ROOT / "main.py").read_text(encoding="utf-8"))
    keyword_lists = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "id", None) or getattr(func, "attr", None)
        if name == "ProjectAssociationProviders":
            keyword_lists.append([kw.arg for kw in node.keywords])
    return keyword_lists


def test_main_constructs_providers_without_wenxin_arguments():
    constructions = _providers_construction_keywords()
    assert constructions, "main.py 应构造 ProjectAssociationProviders"
    for keywords in constructions:
        assert all("wenxin" not in (name or "").lower() for name in keywords)


def test_build_spec_hiddenimports_drop_billing_and_ocr_tool():
    """瘦身契约：billing 与 ocr_tool 不再进 hiddenimports（CLI 无引用 /
    只在开发调试脚本用，见 docs/tools/association-client-design.md §3.7）。"""
    spec = (CLI_ROOT / "build.spec").read_text(encoding="utf-8")
    assert "src.services.billing" not in spec
    assert "src.tools.ocr.ocr_tool" not in spec


def test_build_spec_excludes_optional_third_party_deps():
    """openpyxl 的可选加速 lxml（连带 bs4）与 pygments 的可选 chardet 排除。"""
    spec = (CLI_ROOT / "build.spec").read_text(encoding="utf-8")
    assert '"lxml"' in spec
    assert '"chardet"' in spec


def test_build_spec_uses_build_reach_for_project_exclusions():
    """排除机制走 build_reach 静态可达性分析，并提供人工登记入口。"""
    spec = (CLI_ROOT / "build.spec").read_text(encoding="utf-8")
    assert "import build_reach" in spec
    assert "EXTRA_PROJECT_MODULES" in spec


def test_build_spec_fails_on_unresolvable_attribute_imports():
    """直接 pyinstaller build.spec 与走脚本行为一致：无法解析即失败并提示登记。"""
    spec = (CLI_ROOT / "build.spec").read_text(encoding="utf-8")
    assert "_reach.unresolvable" in spec
    assert "raise SystemExit" in spec
