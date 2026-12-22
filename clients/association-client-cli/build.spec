# PyInstaller 打包配置 —— 协会信息收集客户端 CLI
# 打包命令：python package_win.py（带门禁）；直接 pyinstaller build.spec 也可，
# 两者产出一致的瘦身包（排除逻辑都在本 spec 内）
# 产出：dist/association-cli.exe

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

# 静态可达性分析：从 CLI 入口（main + runtime/*）沿 import 可达的项目模块
# 才进包，其余 src/ 模块自动进 excludes（机制见 build_reach.py 模块注释，
# 开发约定见 docs/tools/association-client-design.md §3.7）。
sys.path.insert(0, SPECPATH)
import build_reach

# 人工登记入口：build_reach 报告「无法解析的属性导入」时，把对应模块名加进
# 这个清单（package_win.py 会失败并提示到这里登记）。
EXTRA_PROJECT_MODULES: list[str] = []

_reach = build_reach.analyze(Path(SPECPATH), Path(SPECPATH).parents[1] / "src")
if _reach.unresolvable:
    # 与 package_win.py 同一口径：直接 pyinstaller build.spec 也在这里失败
    raise SystemExit(
        "[build.spec] 存在无法解析的属性导入，先在 build.spec 的 "
        "EXTRA_PROJECT_MODULES 登记对应模块（属性名 → 模块名）：\n  "
        + "\n  ".join(_reach.unresolvable)
    )
# 登记的补充模块连同真实存在的祖先包一起从排除清单剔除，保证真的能进包
# （口径与 package_win.py 共用：build_reach.with_ancestors）
_files = build_reach.module_files(Path(SPECPATH), Path(SPECPATH).parents[1] / "src")
_extra = build_reach.with_ancestors(EXTRA_PROJECT_MODULES, _files)
REACHABLE_PROJECT_MODULES = sorted(_reach.reachable | _extra)
EXCLUDED_PROJECT_MODULES = sorted(set(_reach.excluded) - _extra)

block_cipher = None

datas = []
binaries = []
hiddenimports = []

# Playwright Python 包（不含浏览器二进制，浏览器由客户预装）
pw_datas, pw_binaries, pw_hidden = collect_all("playwright")
datas += pw_datas
binaries += pw_binaries
hiddenimports += pw_hidden

# 必须带入的脚本文件
scripts_dir = "scripts"
datas += [
    ("scripts/wechat-souyisou.ps1", "scripts"),
    ("scripts/wechat-souyisou-lib.ps1", "scripts"),
    ("scripts/extract-mobile.ps1", "scripts"),
    ("scripts/read-artifact.ps1", "scripts"),
    ("scripts/llm_judge.py", "scripts"),
    ("scripts/ocr_adapter.py", "scripts"),
]

# 必须带入的 runtime 模块
datas += [
    ("runtime", "runtime"),
]

# hidden imports —— 协会收集核心模块 + runtime
# （这些条目 PyInstaller 静态分析本就能追到，显式登记只为清楚；不登记服务端
# 模块——排除由可达性分析自动完成）
hiddenimports += [
    "runtime",
    "runtime.proxy_gateway",
    "runtime.config",
    "runtime.progress_reporter",
    "runtime.powershell_runner",
    "runtime.playwright_check",
    "runtime.collector_browser",
    "runtime.llm_judge",
    "runtime.stop_flag",
    "src.services.association_batch_enrichment",
    "src.services.association_enrichment_providers",
    "src.services.association_profile_extractor",
    "src.services.official_site_browser_collector",
    "src.services.official_site_page_collector",
    "src.llm.gateway",
]

a = Analysis(
    ["main.py"],
    pathex=["..", "../.."],  # clients/ 目录 + 项目根目录（让 src.* 可 import）
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "PIL",
        "numpy",
        # pymupdf 由 src.services.web_search 的导入链带入（只在网页搜索处理 PDF 时
        # 懒加载），协会采集走不到，却让 exe 多出约 61MB
        "fitz",
        "pymupdf",
        # openpyxl 的可选加速依赖 lxml（连带 bs4）与 pygments 的可选依赖 chardet，
        # CLI 都用不到
        "lxml",
        "chardet",
        # pytest 仅测试用：anyio 的测试辅助函数里有函数级 import _pytest
        #（仅 pytest 插件路径执行），PyInstaller 按字节码保守拉入，这里排除
        "pytest",
        "_pytest",
    ]
    # CLI 用不到的项目模块：build_reach 按可达性自动算出，代码变了打包时重算，
    # 不靠人工维护清单
    + EXCLUDED_PROJECT_MODULES,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="association-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    onefile=True,
)
