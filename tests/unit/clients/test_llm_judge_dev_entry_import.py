"""runtime.llm_judge 在开发期包装入口的导入环境必须可加载（回归）。

开发模式第 4 步 `-UseProjectLlm` 由 PowerShell spawn
clients/association-client-cli/scripts/llm_judge.py，它只把
clients/association-client-cli 加进 sys.path；仓库根要等 run_judge 的
`gateway is None` 分支此刻才会加。因此 runtime.llm_judge 模块顶部不得
import src.*——否则模块加载即 ModuleNotFoundError（打包 exe 冻结环境
不受影响，开发模式会坏）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_ROOT = REPO_ROOT / "clients" / "association-client-cli"


def _cli_or_src_names():
    return [
        name
        for name in sys.modules
        if name == "runtime" or name.startswith("runtime.")
        or name == "src" or name.startswith("src.")
    ]


def test_llm_judge_importable_with_only_cli_root_on_sys_path():
    """模拟开发期包装入口：sys.path 只有 CLI 根与站点包、无仓库根，
    且清掉已缓存的 runtime.* / src.* 模块后，`import runtime.llm_judge`
    必须成功（模块顶部 import src.* 会让它在此环境直接失败）。"""
    saved_path = list(sys.path)
    saved_modules = {name: sys.modules[name] for name in _cli_or_src_names()}
    # 只留站点包条目：去掉仓库根、cwd、pytest 注入的 rootdir 等路径
    site_paths = [
        entry for entry in saved_path
        if "site-packages" in entry or "dist-packages" in entry
    ]
    sys.path[:] = [str(CLI_ROOT), *site_paths]
    for name in _cli_or_src_names():
        del sys.modules[name]
    try:
        import runtime.llm_judge as judge

        assert judge.JUDGE_INSTRUCTIONS
        assert callable(judge.run_judge)
    finally:
        sys.path[:] = saved_path
        # 丢弃测试期间新导入的 runtime.* / src.*，恢复原缓存状态
        for name in _cli_or_src_names():
            del sys.modules[name]
        sys.modules.update(saved_modules)
