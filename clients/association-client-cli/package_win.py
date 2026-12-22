"""协会客户端 Windows 一条命令打包 + 门禁。

用法（用构建环境的 Python 执行，需能 import PyInstaller 与 py7zr）：
    python package_win.py            # CLI exe + 安装包
    python package_win.py --cli-only # 只构建并校验 CLI exe

任一门禁失败即非零退出并打印原因，不会悄悄打出反弹的包：
  1) 预检（Node/npm、PyInstaller、py7zr）
  2) 可达性（build_reach；无法解析的属性导入 → 失败并提示登记）
  3) 构建 CLI（PyInstaller build.spec）
  4) 校验 CLI：包内 6 个脚本与仓库逐字节一致；PYZ 项目模块与可达集合相等；
     禁入第三方顶层包不得出现；体积上限；--help 与 self-check 冒烟
  5) 构建安装包（npm run package:win）
  6) 校验安装包：内嵌 7z 里 CLI 与 app.asar 的 CRC32/大小同构建产物一致；
     体积上限
  7) 汇总产物字节数、SHA256、修改时间，提示登记版本表
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_DIR = REPO_ROOT / "clients" / "association-client-cli"
CLIENT_DIR = REPO_ROOT / "clients" / "association-client"
BUILD_SPEC = CLI_DIR / "build.spec"
CLI_EXE = CLI_DIR / "dist" / "association-cli.exe"

# 门禁数值 —— 瘦身后正常值（2026-12-22 1.3.2 实测）：CLI 约 63.5MB，安装包约
# 162.2MB（Electron 壳约 98MB + CLI）。上限在正常值之上留余量：依赖小幅增长
# 不误伤，而排除机制失效（CLI 反弹回 160MB+、安装包回 260MB+）一定拦下。
CLI_EXE_MAX_BYTES = 80 * 1024 * 1024
INSTALLER_MAX_BYTES = 185 * 1024 * 1024

# 禁入的第三方顶层包：瘦身后 CLI 用不到的依赖。包内出现说明排除没生效或
# hiddenimports 误登记了服务端模块。
FORBIDDEN_TOP_LEVEL = frozenset({
    "onnxruntime", "pyarrow", "pandas", "numpy", "sqlalchemy", "psycopg2",
    "psycopg2_binary", "redis", "dashscope", "fastapi", "starlette",
    "gunicorn", "uvicorn", "apscheduler", "aiohttp", "lxml", "bs4",
    "chardet", "pdfminer", "pdfplumber", "pypdf", "pypdfium2", "fitz",
    "pymupdf", "markitdown", "magika", "pptx", "docx", "matplotlib",
    "PIL", "tkinter", "tiktoken", "requests", "pymysql", "cryptography",
    "bcrypt", "fontTools", "pytest", "_pytest",
})

# build.spec datas 带入的脚本，包内必须与仓库逐字节一致
REQUIRED_SCRIPTS = (
    "wechat-souyisou.ps1", "wechat-souyisou-lib.ps1", "extract-mobile.ps1",
    "read-artifact.ps1", "llm_judge.py", "ocr_adapter.py",
)

SEVEN_ZIP_SIGNATURE = b"7z\xbc\xaf\x27\x1c"


class GateError(Exception):
    pass


# ============== 纯逻辑门禁（可单测） ==============

def gate_size(actual: int, limit: int) -> str | None:
    if actual > limit:
        return f"超出上限：{actual:,} 字节 > 上限 {limit:,} 字节"
    return None


def _top_level(entry: str) -> str:
    # PYZ 里是点号模块名，CArchive 里是带 / 或 \\ 的路径
    return re.split(r"[./\\]", entry)[0]


def forbidden_top_level_present(entry_names: Iterable[str]) -> list[str]:
    present = {_top_level(name) for name in entry_names} & FORBIDDEN_TOP_LEVEL
    return sorted(present)


def project_module_diff(
    expected: set[str], actual: set[str]
) -> tuple[list[str], list[str]]:
    return sorted(expected - actual), sorted(actual - expected)


def installer_member_issues(
    entries: dict[str, tuple[int, int]], expected: dict[str, tuple[int, int]]
) -> list[str]:
    """entries / expected：归档成员名 → (CRC32, 未压缩大小)。"""
    issues = []
    for name in expected:
        if name not in entries:
            issues.append(f"安装包内缺少: {name}")
            continue
        archived_crc, archived_size = entries[name]
        local_crc, local_size = expected[name]
        if archived_crc != local_crc:
            issues.append(f"CRC32 不一致: {name}")
        elif archived_size != local_size:
            issues.append(f"大小不一致: {name}")
    return issues


def largest_top_level(
    entry_sizes: Iterable[tuple[str, int]], count: int
) -> list[tuple[str, int]]:
    totals: dict[str, int] = defaultdict(int)
    for name, size in entry_sizes:
        totals[_top_level(name)] += size
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:count]


def read_extra_modules(spec_text: str) -> list[str]:
    """从 build.spec 源码里解析 EXTRA_PROJECT_MODULES 字面量清单。"""
    for node in ast.parse(spec_text).body:
        target_id = None
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            target_id = names[0] if len(names) == 1 else None
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_id = node.target.id
        if target_id == "EXTRA_PROJECT_MODULES" and isinstance(node.value, ast.List):
            return [
                elt.value for elt in node.value.elts if isinstance(elt, ast.Constant)
            ]
    return []


# ============== 归档读取（完整打包时执行，不在此单测） ==============

def open_cli_archive(exe: Path):
    from PyInstaller.archive.readers import CArchiveReader

    return CArchiveReader(str(exe))


def read_pyz_modules(reader) -> set[str]:
    pyz_names = [name for name in reader.toc if name.startswith("PYZ")]
    if not pyz_names:
        raise GateError("CLI 归档里找不到 PYZ")
    return set(reader.open_embedded_archive(pyz_names[0]).toc)


def read_packaged_script(reader, script: str) -> bytes | None:
    for key in (f"scripts\\{script}", f"scripts/{script}"):
        if key in reader.toc:
            return reader.extract(key)
    return None


def read_installer_entries(installer: Path) -> dict[str, tuple[int, int]]:
    """读安装包内嵌 7z 归档的成员 CRC32 与未压缩大小。

    该归档用 BCJ2 过滤，py7zr 解不出内容，所以只比元数据（够核对产物一致）。
    """
    import py7zr

    data = installer.read_bytes()
    offset = data.find(SEVEN_ZIP_SIGNATURE)
    if offset < 0:
        raise GateError("安装包里找不到内嵌 7z 归档头")
    entries: dict[str, tuple[int, int]] = {}
    with py7zr.SevenZipFile(io.BytesIO(data[offset:])) as archive:
        for info in archive.list():
            if info.crc32 is None:  # 目录项无 CRC
                continue
            entries[info.filename.replace("\\", "/")] = (
                info.crc32, info.uncompressed,
            )
    return entries


def file_crc_and_size(path: Path) -> tuple[int, int]:
    crc = 0
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            crc = zlib.crc32(chunk, crc)
            size += len(chunk)
    return crc, size


# ============== 打包步骤 ==============

def preflight(build_installer: bool) -> None:
    for module_name in ("PyInstaller", "py7zr"):
        try:
            __import__(module_name)
        except ImportError as exc:
            raise GateError(
                f"当前 Python 缺少 {module_name}，请用构建环境的 Python 执行（{exc}）"
            )
    if build_installer:
        for tool in ("node", "npm"):
            if shutil.which(tool) is None:
                raise GateError(f"打安装包需要 {tool} 在 PATH 中")


def run_reachability(extras: list[str]) -> set[str]:
    import build_reach

    result = build_reach.analyze(CLI_DIR, REPO_ROOT / "src")
    if result.unresolvable:
        raise GateError(
            "存在无法解析的属性导入，先在 build.spec 的 EXTRA_PROJECT_MODULES "
            "登记对应模块（属性名 → 模块名）：\n  " + "\n  ".join(result.unresolvable)
        )
    # 登记补充模块时祖先包口径与 build.spec 共用（with_ancestors），
    # 否则祖先包没进包，登记的子模块在冻结环境里导不进
    files = build_reach.module_files(CLI_DIR, REPO_ROOT / "src")
    expected = set(result.reachable) | build_reach.with_ancestors(extras, files)
    print(
        f"[可达性] 保留项目模块 {len(expected)} 个，排除 {len(result.excluded)} 个"
    )
    return expected


def build_cli() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", BUILD_SPEC.name,
         "--noconfirm", "--clean"],
        cwd=CLI_DIR,
    )
    if result.returncode != 0:
        raise GateError(f"PyInstaller 退出码 {result.returncode}")


def validate_cli(expected_modules: set[str]) -> None:
    if not CLI_EXE.is_file():
        raise GateError(f"CLI exe 不存在: {CLI_EXE}")
    size_issue = gate_size(CLI_EXE.stat().st_size, CLI_EXE_MAX_BYTES)
    if size_issue:
        reader = open_cli_archive(CLI_EXE)
        top = largest_top_level(
            ((name, entry[1]) for name, entry in reader.toc.items()), count=20
        )
        lines = "\n".join(f"  {name}: {size:,} 字节" for name, size in top)
        raise GateError(
            f"CLI exe {size_issue}。压缩后占用最大的前 20 个顶层包：\n{lines}"
        )

    reader = open_cli_archive(CLI_EXE)
    for script in REQUIRED_SCRIPTS:
        packaged = read_packaged_script(reader, script)
        local = (CLI_DIR / "scripts" / script).read_bytes()
        if packaged != local:
            raise GateError(f"包内脚本与仓库源码不一致: scripts/{script}")

    pyz_modules = read_pyz_modules(reader)
    actual = {
        name for name in pyz_modules
        if name == "main" or name.startswith(("src", "runtime"))
    }
    expected = {name for name in expected_modules if name != "main"}
    missing, extra = project_module_diff(expected, actual)
    if missing or extra:
        raise GateError(
            "PYZ 项目模块与可达集合不相等"
            f"（缺 {len(missing)} 个: {missing[:10]}…"
            f" 多出 {len(extra)} 个: {extra[:10]}…），多出说明排除没生效"
        )

    present = forbidden_top_level_present(list(pyz_modules) + list(reader.toc))
    if present:
        raise GateError(f"禁入的第三方顶层包出现在包内: {', '.join(present)}")

    help_run = subprocess.run(
        [str(CLI_EXE), "--help"], capture_output=True, timeout=300,
    )
    if help_run.returncode != 0:
        raise GateError(f"association-cli.exe --help 退出码 {help_run.returncode}")

    check_payload = json.dumps(sorted(expected_modules - {"main"}))
    check_run = subprocess.run(
        [str(CLI_EXE), "self-check"], input=check_payload, capture_output=True,
        text=True, encoding="utf-8", timeout=600,
    )
    if check_run.returncode != 0:
        # 失败模块与原因在 stdout 的报告 JSON 里（main.py 已把 stdout 配成 UTF-8）
        raise GateError(
            f"self-check 退出码 {check_run.returncode}，"
            f"stdout: {check_run.stdout.strip()[-500:]}, "
            f"stderr: {check_run.stderr[-300:]}"
        )
    report = json.loads(check_run.stdout.strip().splitlines()[-1])
    if not report.get("ok"):
        raise GateError(
            "self-check 报告失败: "
            + json.dumps(report, ensure_ascii=False)[:1000]
        )


def build_installer() -> None:
    result = subprocess.run("npm run package:win", cwd=CLIENT_DIR, shell=True)
    if result.returncode != 0:
        raise GateError(f"npm run package:win 退出码 {result.returncode}")


def validate_installer() -> Path:
    version = json.loads(
        (CLIENT_DIR / "package.json").read_text(encoding="utf-8")
    )["version"]
    installer = CLIENT_DIR / "release" / f"AssociationClient-{version}-win-x64.exe"
    if not installer.is_file():
        raise GateError(f"安装包不存在: {installer}")
    size_issue = gate_size(installer.stat().st_size, INSTALLER_MAX_BYTES)
    if size_issue:
        raise GateError(f"安装包 {size_issue}")
    asar = CLIENT_DIR / "release" / "win-unpacked" / "resources" / "app.asar"
    expected = {
        "resources/cli/association-cli.exe": file_crc_and_size(CLI_EXE),
        "resources/app.asar": file_crc_and_size(asar),
    }
    issues = installer_member_issues(read_installer_entries(installer), expected)
    if issues:
        raise GateError("安装包成员与构建产物不一致：\n  " + "\n  ".join(issues))
    return installer


def describe(path: Path) -> str:
    mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return f"{path}: {path.stat().st_size:,} 字节, SHA256 {digest}, 修改时间 {mtime}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli-only", action="store_true", help="只构建并校验 CLI exe")
    args = parser.parse_args()
    try:
        preflight(not args.cli_only)
        spec_text = BUILD_SPEC.read_text(encoding="utf-8")
        expected_modules = run_reachability(read_extra_modules(spec_text))
        build_cli()
        validate_cli(expected_modules)
        print(f"[CLI] 校验通过: {CLI_EXE.name} {CLI_EXE.stat().st_size:,} 字节")
        if args.cli_only:
            print(describe(CLI_EXE))
            return 0
        build_installer()
        installer = validate_installer()
        print(describe(CLI_EXE))
        print(describe(installer))
        print(
            "请把这一版登记到 docs/guides/clients/association-client-deployment.md "
            "的「版本与打包记录」表"
        )
        return 0
    except GateError as exc:
        print(f"[门禁失败] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
