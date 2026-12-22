"""第 1 步联网搜索选官网的可核对规则（ProjectAssociationProviders.search_profile）。

真机教训（2026-12-22，16 家）：DeepSeek 结果链接常带「#1」片段或深层路径，LLM 照抄时
只写 https://www.xxx.org.cn 或去掉片段，被「与结果链接逐字一致」校验误判成编造，
2 家因此丢了官网、第 2 步被跳过。
规则：官网主机（含端口）必须与某条结果链接、或结果标题/摘要里出现的链接一致，
取值归一为该链接的站点根；主机对不上才拒绝。
"""

import json

import pytest

from src.services.association_enrichment_providers import ProjectAssociationProviders
from src.services.association_profile_extractor import PROFILE_FIELDS

pytestmark = pytest.mark.unit

RESULTS = [
    {
        "title": "协会章程",
        "url": "https://www.chinania.org.cn/html/xiehuigaikuang/xiehuizhangcheng/#1",
        "source": "中国有色金属工业协会",
        "content": "协会章程全文",
        "score": 2.3,
    },
    {
        "title": "协会简介",
        "url": "http://www.cnlic.org.cn/aboutus/index.html",
        "source": "中国轻工业联合会",
        "content": "协会简介",
        "score": 2.0,
    },
    {
        "title": "行业学会信息来源",
        "url": "https://mooc1.chaoxing.com/mooc-ans/visit",
        "source": "超星",
        # 真机：主站不在结果链接里，只在第三方页面的摘要里被提到（全角冒号）
        "content": "中国船舶工业行业协会的网址｜http：//www.cansi.org.cn/。该协会成立于1995年。",
        "score": 1.2,
    },
]


class _RecordingGateway:
    def __init__(self, parsed):
        self._content = json.dumps(parsed, ensure_ascii=False)
        self.messages = None

    async def chat(self, **kwargs):
        self.messages = kwargs.get("messages")
        return {"content": self._content}


class _RepeatSearch:
    """每次返回同一批结果，记录调用次数。"""

    def __init__(self, results):
        self.results = results
        self.calls = 0

    async def __call__(self, query, **kwargs):
        self.calls += 1
        return {"results": self.results, "provider": "deepseek", "count": len(self.results)}


async def _run(website, tmp_path):
    search = _RepeatSearch(RESULTS)
    gateway = _RecordingGateway({**{name: None for name in PROFILE_FIELDS}, "official_website": website})
    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, gateway=gateway, web_search=search,
        audit_callback=lambda **event: events.append(event),
    )
    values = await providers.search_profile("测试协会")
    return values["official_website"], search.calls, [event["kind"] for event in events], gateway.messages


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "website, expected",
    [
        ("https://www.chinania.org.cn", "https://www.chinania.org.cn/"),
        ("https://www.chinania.org.cn/", "https://www.chinania.org.cn/"),
        ("http://www.cnlic.org.cn/aboutus/index.html", "http://www.cnlic.org.cn/"),
        ("https://www.cnlic.org.cn/aboutus/index.html", "http://www.cnlic.org.cn/"),
        ("www.chinania.org.cn", "https://www.chinania.org.cn/"),
        ("http://www.cansi.org.cn", "http://www.cansi.org.cn/"),
        ("https://www.cansi.org.cn", "http://www.cansi.org.cn/"),
    ],
)
async def test_website_host_matching_a_result_is_accepted(website, expected, tmp_path):
    got, calls, kinds, _ = await _run(website, tmp_path)

    assert got == expected
    assert calls == 1
    assert "web_search_url_rejected" not in kinds


@pytest.mark.asyncio
async def test_listing_strips_result_fragments(tmp_path):
    """结果链接带「#1」片段时，交给 LLM 的列表里先去掉，方便照抄。"""
    _, _, _, messages = await _run("https://www.chinania.org.cn/", tmp_path)

    assert "xiehuizhangcheng#1" not in messages[1]["content"]
    assert "xiehuigaikuang/xiehuizhangcheng/|" in messages[1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "website",
    [
        "http://www.cst.org.cn/about",
        "https://chinania.org.cn.evil.example/",
        "https://www.chinania.org.cn:8443/",
        "not a url",
    ],
)
async def test_website_host_missing_from_results_is_rejected(website, tmp_path):
    got, calls, kinds, _ = await _run(website, tmp_path)

    assert got is None
    assert "web_search_url_rejected" in kinds
    assert calls == 2
