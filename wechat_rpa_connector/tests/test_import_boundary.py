"""import 边界检查（设计 §3.2/M0）：连接器代码禁止 import 平台 src/ 与 tests/。

该测试同时充当 CI 静态检查入口；CI 接入命令：
    python -m pytest wechat_rpa_connector/tests/test_import_boundary.py -q
"""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
FORBIDDEN_TOP_MODULES = {"src", "tests"}


def _iter_py_files():
    for base in (APP_DIR / "connector", APP_DIR / "tests", APP_DIR / "vendor"):
        yield from sorted(base.rglob("*.py"))


def _top_module(node):
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.name.split(".")[0]
    elif isinstance(node, ast.ImportFrom):
        if node.level > 0:
            # 相对导入：只允许包内（connector 内部模块），vendor 为独立脚本无相对导入
            if node.module:
                yield node.module.split(".")[0]
            return
        if node.module:
            yield node.module.split(".")[0]


def test_no_forbidden_imports():
    offenders = []
    for path in _iter_py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            for top in _top_module(node):
                if top in FORBIDDEN_TOP_MODULES:
                    offenders.append("%s: %s" % (path.relative_to(APP_DIR), top))
    assert offenders == [], "连接器 import 边界违规:\n" + "\n".join(offenders)


def test_vendor_scripts_are_standalone():
    """vendor 脚本必须可独立运行（无平台依赖、无相对导入）。"""
    for name in ("wx_monitor_v2.py", "passive_scan_poc.py", "wx_key_validate.py"):
        tree = ast.parse((APP_DIR / "vendor" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            assert not isinstance(node, ast.ImportFrom) or node.level == 0, \
                "%s 出现相对导入" % name
