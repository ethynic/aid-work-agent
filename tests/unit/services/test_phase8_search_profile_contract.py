"""Phase 8 独立补测：第 1 步官网核对的边界与异常透传契约。

补现有 test_association_search_profile_website.py / test_association_batch_enrichment.py
的缺口：
- 官网核对接受侧：末尾标点（全角/半角）剥除后核对；漏写协议但带端口的写法
  （真实结果链接带端口时 LLM 只写主机:端口）；
- 拒绝侧：userinfo 仿冒（https://真实域名@evil.example）——host 比较不得被
  「@」前的真实域名骗过；
- 计费/鉴权类异常透传：UnauthorizedError（runtime.proxy_gateway 定义，无 code
  属性）从 search_profile 原样抛出——目标导向采集第 2 轮靠「无 code 属性」
  区分计费异常与搜索不可用，给异常类加 code 会改变整条链路口径，这里钉死；
- 联网搜索抽取分支（有结果）：三个手机号字段恒为 None（人员手机号只由微信
  搜一搜取证），模型在 JSON 里给了手机号也必须清掉。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from src.services.association_enrichment_providers import (
    ProjectAssociationProviders,
    _verified_website_root,
)
from src.services.association_profile_extractor import MOBILE_FIELDS, PROFILE_FIELDS

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)

RESULTS = [
    {
        "title": "测试协会官网",
        "url": "http://www.cst.org.cn:8000/portal/index.html",
        "source": "测试协会",
        "content": "测试协会官方网站。",
        "score": 2.5,
    },
]


# ============== 官网核对规则（_verified_website_root） ==============

@pytest.mark.parametrize(
    "website",
    [
        "https://www.cst.org.cn:8000。",
        "https://www.cst.org.cn:8000，",
        "https://www.cst.org.cn:8000.",
        "https://www.cst.org.cn:8000、",
    ],
)
def test_website_trailing_punctuation_stripped_before_matching(website):
    """LLM 照抄时句尾带上标点：剥掉末尾标点后按主机核对并归一到站点根。"""
    assert _verified_website_root(website, RESULTS) == "http://www.cst.org.cn:8000/"


def test_website_without_scheme_but_with_port_matches_result_with_port():
    """漏写协议但带端口：与结果链接的主机+端口一致即接受，协议取被核对链接的。"""
    assert (
        _verified_website_root("www.cst.org.cn:8000", RESULTS)
        == "http://www.cst.org.cn:8000/"
    )


def test_userinfo_spoofed_website_is_rejected():
    """userinfo 仿冒：@ 前放真实域名不改变 host，必须拒绝（返回 None）。"""
    spoofed = "https://www.cst.org.cn@evil.example/"
    assert _verified_website_root(spoofed, RESULTS) is None


# ============== 异常透传与手机号锁定（search_profile 全链路） ==============

class _RepeatSearch:
    def __init__(self, results=None, exc=None):
        self.results = results
        self.exc = exc
        self.calls = 0

    async def __call__(self, query, **kwargs):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return {"results": self.results, "provider": "deepseek", "count": len(self.results)}


class _RecordingGateway:
    def __init__(self, parsed):
        self._content = json.dumps(parsed, ensure_ascii=False)
        self.messages = None

    async def chat(self, **kwargs):
        self.messages = kwargs.get("messages")
        return {"content": self._content}


def _load_proxy_gateway_module(monkeypatch):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for name in ("runtime.proxy_gateway", "runtime"):
        sys.modules.pop(name, None)
    import runtime.proxy_gateway as module
    return module


@pytest.mark.asyncio
async def test_unauthorized_error_propagates_without_code(monkeypatch, tmp_path):
    """UnauthorizedError（无 code 属性）从 search_profile 原样抛出。"""
    proxy = _load_proxy_gateway_module(monkeypatch)
    assert not hasattr(proxy.UnauthorizedError("令牌无效"), "code")

    search = _RepeatSearch(exc=proxy.UnauthorizedError("令牌无效"))
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, gateway=_RecordingGateway({}), web_search=search,
    )

    with pytest.raises(proxy.UnauthorizedError):
        await providers.search_profile("测试协会")
    assert search.calls == 1  # 抛出前不做第二次搜索


@pytest.mark.asyncio
async def test_search_results_branch_locks_mobile_fields_to_none(monkeypatch, tmp_path):
    """有搜索结果的抽取分支：模型给了手机号也必须清成 None（微信搜一搜专属）。"""
    gateway = _RecordingGateway({
        **{name: None for name in PROFILE_FIELDS},
        "official_website": "https://www.cst.org.cn:8000",
        "secretary_general_mobile": "13800000000",
        "member_director_mobile": "13900000000",
        "office_director_mobile": "13700000000",
    })
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, gateway=gateway, web_search=_RepeatSearch(RESULTS),
    )

    values = await providers.search_profile("测试协会")

    for field in MOBILE_FIELDS:
        assert values[field] is None, field
    assert values["official_website"] == "http://www.cst.org.cn:8000/"
