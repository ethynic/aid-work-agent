"""CLI 打包瘦身：静态可达性分析（build_reach）的单元测试。

用 tmp_path 搭假包树覆盖各 import 形态；再对真实仓库断言 CLI 必需模块可达、
服务端重型模块不可达、无「无法解析的属性导入」。
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_ROOT = REPO_ROOT / "clients" / "association-client-cli"


@pytest.fixture(scope="module")
def reach():
    """加载真实 build_reach 模块（CLI 目录不在容器测试的 sys.path 上）。"""
    import sys

    sys.path.insert(0, str(CLI_ROOT))
    try:
        import build_reach

        yield build_reach
    finally:
        sys.path.remove(str(CLI_ROOT))


# ============== 假包树 ==============

MAIN_PY = textwrap.dedent(
    """
    import runtime.boot
    from src.nspkg import mod, missing_name
    from src.pkga import thing
    from src.pkga import NAME
    from src.lazy import LazyThing
    from src.services_like import Svc
    from src.attrfail import Missing


    def go():
        from src.reluser.mod import helper
        import importlib

        importlib.import_module("src.dynimp.target")
    """
)

RUNTIME_BOOT_PY = textwrap.dedent(
    """
    from src.deep.leaf import LEAF


    def load():
        __import__("src.dynimp.target2")
    """
)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")


@pytest.fixture()
def fake_tree(tmp_path: Path) -> tuple[Path, Path]:
    """搭建覆盖各 import 形态的假包树，返回 (project_dir, src_dir)。"""
    project = tmp_path / "cli"
    src = tmp_path / "src"

    _write(project / "main.py", MAIN_PY)
    _write(project / "runtime" / "__init__.py", "")
    _write(project / "runtime" / "boot.py", RUNTIME_BOOT_PY)
    # 根集合：runtime 下未被任何模块导入的模块也必须可达
    _write(project / "runtime" / "idle_module.py", "IDLE = True\n")

    _write(src / "__init__.py", "")
    # 命名空间包（目录无 __init__.py）：from src.nspkg import mod 仍要追到子模块
    _write(src / "nspkg" / "mod.py", "MOD = 1\n")
    # 深层 + 相对导入
    _write(src / "deep" / "__init__.py", "")
    _write(
        src / "deep" / "leaf.py",
        """
        from .sibling import SIBLING
        from ..pkga.thing import THING

        LEAF = True
        """,
    )
    _write(src / "deep" / "sibling.py", "SIBLING = 1\n")
    # 从未被引用的孤儿模块：必须进排除清单
    _write(src / "deep" / "orphan.py", "ORPHAN = 1\n")

    # 属性在包 __init__ 顶层有定义：`from src.pkga import NAME` 可解析
    _write(src / "pkga" / "__init__.py", 'NAME = "pkga"\n')
    _write(src / "pkga" / "thing.py", "THING = 2\n")

    # 懒导出钩子（from .x import Y 形态）：钩子体不追，映射供属性导入解析
    _write(
        src / "lazy" / "__init__.py",
        """
        def __getattr__(name):
            if name == "LazyThing":
                from .hidden import LazyThing
                return LazyThing
            raise AttributeError(name)
        """,
    )
    _write(src / "lazy" / "hidden.py", "class LazyThing:\n    pass\n")

    # 懒导出钩子（字典字面量 + import_module 形态）：只解析被用到的键
    _write(
        src / "services_like" / "__init__.py",
        """
        from importlib import import_module

        _EXPORTS = {"Svc": "impl", "Other": "impl2"}
        __all__ = list(_EXPORTS)


        def __getattr__(name):
            module = _EXPORTS.get(name)
            if module is None:
                raise AttributeError(name)
            return getattr(import_module("." + module, __name__), name)
        """,
    )
    _write(src / "services_like" / "impl.py", "class Svc:\n    pass\n")
    _write(src / "services_like" / "impl2.py", "class Other:\n    pass\n")

    # `from . import 子模块` 形态（函数内）
    _write(src / "reluser" / "__init__.py", "")
    _write(
        src / "reluser" / "mod.py",
        """
        def helper():
            from . import sibling_mod

            return sibling_mod
        """,
    )
    _write(src / "reluser" / "sibling_mod.py", "MARK = 1\n")

    # 字面量动态导入的目标
    _write(src / "dynimp" / "__init__.py", "")
    _write(src / "dynimp" / "target.py", "TARGET = 1\n")
    _write(src / "dynimp" / "target2.py", "TARGET2 = 1\n")

    # 无定义、无钩子的包：属性导入无法解析
    _write(src / "attrfail" / "__init__.py", "")
    return project, src


class TestFakeTree:
    def test_reachable_set(self, reach, fake_tree):
        project, src = fake_tree
        result = reach.analyze(project, src)

        reachable = set(result.reachable)
        # 根：main 与 runtime 包下全部模块
        assert "main" in reachable
        assert {"runtime", "runtime.boot", "runtime.idle_module"} <= reachable
        # 命名空间包（无 __init__.py）的子模块
        assert "src.nspkg.mod" in reachable
        # 目录本身不是模块条目
        assert "src.nspkg" not in reachable
        # 深层与函数内导入
        assert "src.deep.leaf" in reachable
        assert "src.pkga.thing" in reachable
        assert "src.reluser.mod" in reachable
        # 相对导入：from .sibling（模块）与 from . import sibling_mod
        assert "src.deep.sibling" in reachable
        assert "src.reluser.sibling_mod" in reachable
        # `from pkg import 子模块` 文件存在 → 子模块边
        assert "src.pkga.thing" in reachable
        # 字面量动态导入
        assert "src.dynimp.target" in reachable
        assert "src.dynimp.target2" in reachable
        # 两种懒导出映射都能解析
        assert "src.lazy.hidden" in reachable
        assert "src.services_like.impl" in reachable
        # 钩子体不追：未被解析的懒导出目标不可达
        assert "src.services_like.impl2" not in reachable
        # 属性在包顶层有定义：解析成功且无需额外边
        assert "src.pkga" in reachable
        # 祖先包都在可达集合
        for ancestor in ("src", "src.deep", "src.pkga", "src.lazy",
                         "src.services_like", "src.reluser", "src.dynimp",
                         "src.attrfail"):
            assert ancestor in reachable, ancestor

    def test_excluded_is_all_src_minus_reachable(self, reach, fake_tree):
        project, src = fake_tree
        result = reach.analyze(project, src)

        all_src = {
            "src",
            "src.nspkg.mod",
            "src.deep", "src.deep.leaf", "src.deep.sibling", "src.deep.orphan",
            "src.pkga", "src.pkga.thing",
            "src.lazy", "src.lazy.hidden",
            "src.services_like", "src.services_like.impl", "src.services_like.impl2",
            "src.reluser", "src.reluser.mod", "src.reluser.sibling_mod",
            "src.dynimp", "src.dynimp.target", "src.dynimp.target2",
            "src.attrfail",
        }
        assert set(result.excluded) == all_src - set(result.reachable)
        # 排除清单绝不出现可达模块或其祖先包
        assert not (set(result.excluded) & set(result.reachable))
        # runtime 不在排除范围（排除清单只覆盖 src/）
        assert all(not name.startswith("runtime") for name in result.excluded)

    def test_unresolvable_attribute_import_reported(self, reach, fake_tree):
        project, src = fake_tree
        result = reach.analyze(project, src)
        # 命名空间包没有 __init__ 可做属性解析：非子模块的名字记入 unresolvable
        assert list(result.unresolvable) == [
            "src.attrfail.Missing",
            "src.nspkg.missing_name",
        ]


class TestWithAncestors:
    """登记补充模块时祖先包口径（spec 与 package_win.py 共用）。"""

    FILES = {
        "src": Path("x/src/__init__.py"),
        "src.db": Path("x/src/db/__init__.py"),
        "src.db.database": Path("x/src/db/database.py"),
    }

    def test_includes_existing_ancestors(self, reach):
        # 口径：加入 files 里真实存在的全部祖先包，含顶层包
        assert reach.with_ancestors(["src.db.database"], self.FILES) == {
            "src.db.database", "src.db", "src",
        }

    def test_missing_ancestors_are_not_added(self, reach):
        files = {"src": Path("x/src/__init__.py")}
        assert reach.with_ancestors(["src.ghost.module"], files) == {
            "src.ghost.module", "src",
        }

    def test_empty_names_yield_empty(self, reach):
        assert reach.with_ancestors([], self.FILES) == set()


# ============== 真实仓库 ==============

@pytest.fixture(scope="module")
def real_result(reach):
    return reach.analyze(CLI_ROOT, REPO_ROOT / "src")


class TestRealRepo:
    def test_cli_required_modules_reachable(self, real_result):
        reachable = set(real_result.reachable)
        for name in (
            "main",
            "runtime",
            "runtime.collector_browser",
            "runtime.llm_judge",
            "runtime.proxy_gateway",
            "runtime.powershell_runner",
            "src.services.association_batch_enrichment",
            "src.services.association_enrichment_providers",
            "src.services.association_profile_extractor",
            "src.services.association_browser_endpoint",
            "src.services.official_site_browser_collector",
            "src.services.official_site_page_collector",
            "src.llm.gateway",
            "src.config.settings",
            "src.core.text_sanitizer",
        ):
            assert name in reachable, name

    def test_server_heavy_modules_not_reachable(self, real_result):
        reachable = set(real_result.reachable)
        for name in (
            "src.core.agent",
            "src.db.database",
            "src.services.billing",
            "src.tools.ocr.ocr_tool",
            "src.services.sentiment_service",
            "src.channels",
        ):
            assert name not in reachable, name

    def test_no_unresolvable_attribute_imports(self, real_result):
        assert list(real_result.unresolvable) == []

    def test_services_package_not_in_excluded(self, real_result):
        assert "src.services" not in set(real_result.excluded)
        # 排除清单与可达集合互斥，且只含 src/ 模块
        assert not (set(real_result.excluded) & set(real_result.reachable))
        assert all(name.startswith("src") for name in real_result.excluded)
        # 瘦身必须真的排掉大部分服务模块
        assert len(real_result.excluded) > 50
