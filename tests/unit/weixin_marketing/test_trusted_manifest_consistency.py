"""受信清单一致性（P5 R59① 残留锚：catalog.py vs Runtime providers.ts，boss 侧）

锚点：
- src/local_tools/catalog.py TRUSTED_PROVIDERS['boss-recruiting'].tools（服务端
  受信清单，import 读取）
- clients/shared/local-tool-host-core/src/legacy/providers.ts BOSS_TOOLS（Runtime
  共用清单唯一来源，agent-tool-runtime/src/providers.ts 仅重新导出；读文件
  正则解析——不 import TS，避免构建依赖）

断言：boss 侧设备执行工具 ⊆ Runtime providers.ts BOSS_TOOLS——历史兼容锚，
防 Runtime 清单误删设备工具（排除 catalog 含 boss_interview_notify/
boss_jobs_list 两个云端代理工具，注释已声明不进 Runtime manifestVerifier）。

微信侧三方交叉断言已随 Windows 微信 CLI（clients/weixin-cli）删除移除：
Runtime weixin manifest 与安装手册微信段均已不存在；服务端 catalog 保留
`weixin` 条目以继续接纳旧 Runtime 上报的能力与回执，不再有可对账的
设备侧白名单（见 docs/plans/plan-weixin-cli-removal.md）。
"""

import re
from pathlib import Path

import pytest

from src.local_tools.catalog import TRUSTED_PROVIDERS

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).parents[3]
_PROVIDERS_TS = (
    _REPO_ROOT / "clients" / "shared" / "local-tool-host-core" / "src" / "legacy" / "providers.ts"
)


def _ts_tool_list(source: str, const_name: str) -> set:
    """解析 providers.ts 的 `const NAME = [ 'a', 'b', ... ] as const` 工具集"""
    match = re.search(
        rf"const {const_name}\s*=\s*\[(.*?)\]\s*as\s*const", source, re.DOTALL
    )
    assert match, f"providers.ts 未找到 {const_name}"
    return set(re.findall(r"'([^']+)'", match.group(1)))


@pytest.fixture(scope="module")
def providers_ts() -> str:
    assert _PROVIDERS_TS.is_file(), f"缺少 Runtime providers.ts: {_PROVIDERS_TS}"
    return _PROVIDERS_TS.read_text(encoding="utf-8")


class TestBossManifestConsistency:
    def test_runtime_boss_tools_cover_catalog_device_tools(self, providers_ts):
        """boss 侧设备执行工具（排除 catalog 注释声明的两个云端代理工具）⊆
        Runtime BOSS_TOOLS——历史兼容锚，防 Runtime 清单误删设备工具"""
        runtime_boss = _ts_tool_list(providers_ts, "BOSS_TOOLS")
        cloud_only = {"boss_interview_notify", "boss_jobs_list"}
        catalog_boss = set(TRUSTED_PROVIDERS["boss-recruiting"]["tools"]) - cloud_only
        missing = catalog_boss - runtime_boss
        assert not missing, f"catalog boss 设备工具不在 Runtime manifest: {missing}"
