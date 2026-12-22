"""Phase 8 独立补测：目标导向采集第 2 轮 LLM 空选时的确定性兜底顺序。

契约（docs/tools/association-profile-enrichment-design.md Phase 8 实现要点）：
「第 2 轮先取搜索命中再补导航」且选中上限 3。现有用例覆盖了「LLM 选得少于
3 个按候选顺序补足」与「搜索不可用只剩导航」，未覆盖「搜索有命中 + 第 2 轮
空选」的组合——该组合若顺序颠倒（导航在前）或漏掉 [:3] 截断，会把预算花在
权重 0 的新闻页并漏开现任名单页，直接决定秘书长字段能否拿到。
"""

from __future__ import annotations

import json

import pytest

from src.services.official_site_browser_collector import (
    BrowserNavigationTarget,
    BrowserPageState,
    collect_official_pages_goal_directed_with_browser_driver,
)

pytestmark = pytest.mark.unit

ENTRY = "https://www.example.org/"
DOMAIN = "www.example.org"


class _Target:
    def __init__(self, text, href):
        self.target = BrowserNavigationTarget(text=text, href=href, occurrence=0)


def _state(url, title, content, targets=()):
    return BrowserPageState(
        url=url,
        title=title,
        content=content,
        navigation_targets=tuple(targets),
    )


class _UrlDriver:
    def __init__(self, pages):
        self.pages = pages
        self.opened_urls = []

    async def open(self, url):
        self.opened_urls.append(url)
        return self.pages[url]

    async def activate(self, target, previous_state):
        raise AssertionError("本用例不应走 activate（全部为直链目标）")


class _PickGateway:
    def __init__(self, picks_by_call):
        self.picks_by_call = list(picks_by_call)
        self.calls = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        index = len(self.calls) - 1
        if index >= len(self.picks_by_call):
            return {"content": '{"click":[]}'}
        return {"content": json.dumps({"click": self.picks_by_call[index]})}


@pytest.mark.asyncio
async def test_round2_empty_pick_opens_search_hits_before_nav_capped_at_three():
    driver = _UrlDriver({
        ENTRY: _state(
            ENTRY, "协会首页", "欢迎访问协会官网。",
            (_Target("协会概况", "/about").target, _Target("行业新闻", "/news").target),
        ),
        f"{ENTRY}about": _state(f"{ENTRY}about", "协会概况", "协会成立于2001年。"),
        "https://www.example.org/s1.html": _state(
            "https://www.example.org/s1.html", "组织机构", "秘书处设置。"
        ),
        "https://www.example.org/s2.html": _state(
            "https://www.example.org/s2.html", "理事会", "理事会名单。"
        ),
        "https://www.example.org/s3.html": _state(
            "https://www.example.org/s3.html", "会员部", "会员服务部门。"
        ),
        "https://www.example.org/s4.html": _state(
            "https://www.example.org/s4.html", "培训通知", "培训活动。"
        ),
        "https://www.example.org/news": _state(
            "https://www.example.org/news", "行业新闻", "行业新闻列表。"
        ),
    })
    gateway = _PickGateway([[0], []])  # 第 1 轮选协会概况；第 2 轮空选 → 兜底

    async def fake_search(_query):
        return [
            {"title": "s1", "content": "c", "url": "https://www.example.org/s1.html"},
            {"title": "s2", "content": "c", "url": "https://www.example.org/s2.html"},
            {"title": "s3", "content": "c", "url": "https://www.example.org/s3.html"},
            {"title": "s4", "content": "c", "url": "https://www.example.org/s4.html"},
        ]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=fake_search,
    )

    # 兜底：搜索命中按顺序取前 3；导航（行业新闻，权重 0）排在命中之后、
    # 被截断不掉进名额；第 4 条命中 s4 同样被截断
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        "https://www.example.org/s1.html",
        "https://www.example.org/s2.html",
        "https://www.example.org/s3.html",
    ]
    assert "https://www.example.org/news" not in driver.opened_urls
