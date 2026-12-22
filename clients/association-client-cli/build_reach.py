"""静态可达性分析：从 CLI 入口沿 import 边算出打包要保留的项目模块。

供 build.spec 与 package_win.py 调用：可达集合之外的 src/ 模块进 PyInstaller
excludes，机制是自动的——代码改了，打包时按可达性重新计算，不靠人工维护
排除清单。纯函数、无副作用、可单测（tests/unit/clients/
test_association_cli_build_reach.py）。

追踪规则（只追项目模块：main、runtime.*、src.*）：
- 模块顶层与函数内的 ``import a.b``；
- ``from a.b import c``：c 是子模块文件时追子模块，否则按「属性导入」解析
  （包 __init__ 顶层有定义 → 已解析；懒导出映射可解析 → 追映射到的模块；
  都不行 → 记入无法解析清单）；a.b 是命名空间包（目录无 ``__init__.py``，
  不是模块条目）时同样按子模块文件追，非子模块的名字记入无法解析清单；
- 相对导入；
- ``importlib.import_module("字面量")`` / ``__import__("字面量")``；
- 包 ``__init__.py`` 里模块级 ``__getattr__``（懒导出钩子）的函数体不沿
  import 追（否则 src/core 会把整套 Agent 拉进来），但记录映射：
  钩子体内 ``from .x import Y``（含绝对形式）→ 属性名对应模块；模块级
  字典字面量（如 src/services 的 ``_EXPORTS``）且钩子用它 ``import_module``
  → 属性名对应 ``包名.值``。
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

# 项目模块的顶层名：CLI 入口与 runtime 包在 project_dir 下，服务端在 src_dir
_MAIN_MODULE = "main"
_RUNTIME_PACKAGE = "runtime"
_SRC_PACKAGE = "src"


@dataclass(frozen=True)
class ReachResult:
    reachable: frozenset[str]
    excluded: tuple[str, ...]
    unresolvable: tuple[str, ...]


def _collect_package(root: Path, prefix: str) -> dict[str, Path]:
    """遍历 root 下的 .py（跳过 __pycache__），返回 模块名 → 文件。"""
    found: dict[str, Path] = {}
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        name = ".".join([prefix] + parts) if parts else prefix
        found[name] = path
    return found


def module_files(project_dir: Path, src_dir: Path) -> dict[str, Path]:
    """项目模块名 → 文件路径。project_dir 只收 main.py 与 runtime/ 子树。

    公开给 build.spec 与 package_win.py，配合 with_ancestors 保证登记补充
    模块时两处的祖先包口径一致。
    """
    files: dict[str, Path] = {}
    main_py = project_dir / "main.py"
    if main_py.is_file():
        files[_MAIN_MODULE] = main_py
    runtime_dir = project_dir / _RUNTIME_PACKAGE
    if runtime_dir.is_dir():
        files.update(_collect_package(runtime_dir, _RUNTIME_PACKAGE))
    if src_dir.is_dir():
        files.update(_collect_package(src_dir, _SRC_PACKAGE))
    return files


def _namespace_packages(files: dict[str, Path]) -> set[str]:
    """命名空间包 = files 里模块名的真前缀且自身不在 files 里（目录无 __init__.py）。

    预先算好供 _scan_imports 查表，避免每条 import 都扫全表。
    """
    pkgs: set[str] = set()
    for name in files:
        parts = name.split(".")
        for i in range(1, len(parts)):
            candidate = ".".join(parts[:i])
            if candidate not in files:
                pkgs.add(candidate)
    return pkgs


def with_ancestors(names: Iterable[str], files: dict[str, Path]) -> set[str]:
    """names 加上 files 里真实存在的全部祖先包（含顶层包）。

    build.spec 与 package_win.py 共用：登记补充模块时祖先包必须一起保留，
    否则子模块在冻结环境里导不进。
    """
    result: set[str] = set()
    for name in names:
        result.add(name)
        parts = name.split(".")
        for i in range(1, len(parts)):
            ancestor = ".".join(parts[:i])
            if ancestor in files:
                result.add(ancestor)
    return result


def _binding_names(stmts):
    """一层语句里的绑定名（import 别名、def/class、赋值目标）。"""
    for stmt in stmts:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                yield alias.asname or alias.name.split(".")[0]
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield stmt.name
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    yield target.id
                elif isinstance(target, ast.Tuple):
                    for elt in target.elts:
                        if isinstance(elt, ast.Name):
                            yield elt.id
        elif isinstance(stmt, ast.AnnAssign):
            if isinstance(stmt.target, ast.Name):
                yield stmt.target.id


def _top_level_stmts(tree: ast.Module):
    """模块体语句；顶层 If/Try/With 展开一层，不进函数与类。"""
    for stmt in tree.body:
        yield stmt
        if isinstance(stmt, (ast.If, ast.Try, ast.With, ast.AsyncWith)):
            yield from _body_flat(stmt)


def _body_flat(stmt):
    for attr in ("body", "orelse", "finalbody", "handlers"):
        block = getattr(stmt, attr, None)
        if block is None:
            continue
        for sub in block:
            yield sub


def _defines_name(tree: ast.Module, name: str) -> bool:
    return name in set(_binding_names(_top_level_stmts(tree)))


def _bound_anywhere(tree: ast.Module, name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == name:
                return True
        elif isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign)):
            if name in set(_binding_names([node])):
                return True
    return False


def _relative_base(mod_name: str, is_package: bool, level: int) -> str | None:
    base = mod_name if is_package else mod_name.rpartition(".")[0]
    if not base:
        return None
    for _ in range(level - 1):
        base = base.rpartition(".")[0]
        if not base:
            return None
    return base


def _lazy_export_map(
    tree: ast.Module,
    hook: ast.FunctionDef | ast.AsyncFunctionDef | None,
    mod_name: str,
) -> dict[str, str]:
    """包 __init__ 的懒导出映射：属性名 → 模块名（不做存在性校验）。"""
    mapping: dict[str, str] = {}
    if hook is None:
        return mapping
    # 钩子体内的 from x import Y / from . import x
    for node in ast.walk(hook):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            base = _relative_base(mod_name, True, node.level)
            if base is None:
                continue
            target = f"{base}.{node.module}" if node.module else base
        else:
            if not node.module:
                continue
            target = node.module
        for alias in node.names:
            if alias.name != "*":
                mapping[alias.asname or alias.name] = target
    # 模块级字典字面量且钩子引用它 + 用 import_module 动态导入
    uses_import_module = any(
        isinstance(n, ast.Call)
        and (
            (isinstance(n.func, ast.Name) and n.func.id == "import_module")
            or (isinstance(n.func, ast.Attribute) and n.func.attr == "import_module")
        )
        for n in ast.walk(hook)
    )
    hook_names = {
        n.id for n in ast.walk(hook) if isinstance(n, ast.Name)
    }
    if uses_import_module:
        for stmt in tree.body:
            if not isinstance(stmt, ast.Assign) or not isinstance(
                stmt.value, ast.Dict
            ):
                continue
            if not any(
                isinstance(t, ast.Name) and t.id in hook_names
                for t in stmt.targets
            ):
                continue
            pairs = {
                k.value: v.value
                for k, v in zip(stmt.value.keys, stmt.value.values)
                if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                and isinstance(k.value, str) and isinstance(v.value, str)
            }
            for attr, suffix in pairs.items():
                mapping.setdefault(attr, f"{mod_name}.{suffix}")
    return mapping


def _scan_imports(
    tree: ast.Module,
    mod_name: str,
    is_package: bool,
    namespace_pkgs: set[str],
    lazy_maps: dict[str, dict[str, str]],
    add_edge,
    defer_attribute,
) -> None:
    """沿一条模块的 import 边走。懒导出钩子体整体跳过。

    add_edge(name) 返回 name 是否为项目模块；为 False 时调用方决定按属性
    导入推迟解析。命名空间包（无 __init__.py，不在 files）的子模块照样追，
    非子模块的名字推迟解析后在 analyze 里记入 unresolvable。
    """
    hook = None
    if is_package:
        for stmt in tree.body:
            if isinstance(
                stmt, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and stmt.name == "__getattr__":
                hook = stmt
                break
    if hook is not None:
        lazy_maps[mod_name] = _lazy_export_map(tree, hook, mod_name)
        skip_ids = {id(n) for n in ast.walk(hook)}
    else:
        skip_ids = set()

    def resolve_attribute(pkg: str, attr: str) -> None:
        # 属性解析推迟到 BFS 之后：此时懒导出映射与模块 AST 才齐全
        # （main.py 可能在 src.lazy 被扫描前就 import 它的懒导出属性）。
        defer_attribute(pkg, attr)

    for node in ast.walk(tree):
        if id(node) in skip_ids:
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                add_edge(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = _relative_base(mod_name, is_package, node.level)
                if base is None:
                    continue
                target = f"{base}.{node.module}" if node.module else base
            else:
                if not node.module:
                    continue
                target = node.module
            # 真实包/模块由 add_edge 判定；命名空间包目录本身不是模块条目，
            # 但它的子模块仍按 alias 逐一追（add_edge 返回 False 的再走属性解析，
            # 推迟解析时因无 __init__ 自然记入 unresolvable）
            if target in namespace_pkgs or add_edge(target):
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub = f"{target}.{alias.name}"
                    if not add_edge(sub):
                        resolve_attribute(target, alias.name)
        elif isinstance(node, ast.Call):
            func = node.func
            is_dynamic = (
                isinstance(func, ast.Name) and func.id in ("import_module", "__import__")
            ) or (isinstance(func, ast.Attribute) and func.attr == "import_module")
            if not is_dynamic or not node.args:
                continue
            arg = node.args[0]
            if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                continue
            literal = arg.value
            if literal.startswith("."):
                level = len(literal) - len(literal.lstrip("."))
                base = _relative_base(mod_name, is_package, level)
                if base is None:
                    continue
                candidate = f"{base}.{literal[level:]}" if literal[level:] else base
            else:
                candidate = literal
            add_edge(candidate)


def analyze(project_dir: Path, src_dir: Path) -> ReachResult:
    """从 main 与 runtime 全部模块出发，返回可达集合、src/ 排除清单、无法解析的属性导入。"""
    files = module_files(project_dir, src_dir)
    namespace_pkgs = _namespace_packages(files)
    trees: dict[str, ast.Module | None] = {}
    lazy_maps: dict[str, dict[str, str]] = {}

    reachable: set[str] = set()
    visited: set[str] = set()
    unresolvable: set[str] = set()
    pending: list[tuple[str, str]] = []
    worklist = [
        name for name in files
        if name == _MAIN_MODULE or name.startswith(_RUNTIME_PACKAGE)
    ]

    def scan_one(name: str) -> None:
        visited.add(name)
        reachable.add(name)
        path = files[name]
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            trees[name] = None
            return
        trees[name] = tree

        def add_edge(target: str) -> bool:
            is_module = target in files
            if is_module and target not in visited:
                worklist.append(target)
            return is_module

        _scan_imports(
            tree, name, path.name == "__init__.py",
            namespace_pkgs, lazy_maps, add_edge, lambda pkg, attr: pending.append((pkg, attr)),
        )

    def drain() -> None:
        while worklist:
            scan_one(worklist.pop())

    drain()
    # 两阶段：BFS 只追模块边；属性导入等全部模块扫完后再解析（映射此时才齐）
    while pending:
        batch, pending = pending, []
        newly: list[str] = []
        for pkg, attr in sorted(set(batch)):
            mapped = lazy_maps.get(pkg, {}).get(attr)
            if mapped is not None:
                if mapped in files and mapped not in visited:
                    newly.append(mapped)
                continue
            tree = trees.get(pkg)
            if tree is not None and (
                _defines_name(tree, attr) or _bound_anywhere(tree, attr)
            ):
                continue
            unresolvable.add(f"{pkg}.{attr}")
        if newly:
            worklist.extend(newly)
            drain()

    # 补齐祖先包（与登记补充模块共用同一口径）
    full = reachable | with_ancestors(reachable, files)

    all_src = {name for name in files if name == _SRC_PACKAGE or name.startswith(f"{_SRC_PACKAGE}.")}
    excluded = sorted(all_src - full)
    return ReachResult(
        reachable=frozenset(sorted(full)),
        excluded=tuple(excluded),
        unresolvable=tuple(sorted(unresolvable)),
    )
