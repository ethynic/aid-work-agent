import asyncio
import inspect
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import src.services.official_site_browser_collector as browser_collector_module
from src.services import association_billing_stage as billing_stage
from src.services.association_profile_extractor import VerifiedOfficialPage
from src.services.official_site_browser_collector import (
    MAX_GOAL_DIRECTED_CANDIDATES,
    MAX_NAVIGATION_TARGETS_PER_STATE,
    NAVIGATION_SELECTOR,
    BrowserNavigationTarget,
    BrowserPageState,
    _guard_main_frame_navigation,
    _navigation_candidates,
    _parse_pick_indices,
    collect_official_pages_goal_directed_with_browser_driver,
    collect_official_pages_with_playwright,
    resolve_entry_target,
)


pytestmark = pytest.mark.unit
ENTRY = "https://www.example.org/"
DOMAIN = "www.example.org"


def target(text, href=None, occurrence=0, locator_index=None):
    return BrowserNavigationTarget(
        text=text,
        href=href,
        occurrence=occurrence,
        locator_index=locator_index,
    )


def state(url, title, content, targets=()):
    return BrowserPageState(
        url=url,
        title=title,
        content=content,
        navigation_targets=tuple(targets),
    )


def test_locator_index_is_not_part_of_navigation_identity():
    first = target("协会领导", "javascript:void(0)", locator_index=3)
    moved = target("协会领导", "javascript:void(0)", locator_index=303)

    assert first.identity == moved.identity


def test_clickable_selector_and_public_wrapper_have_no_site_specific_config():
    for selector in (
        "a",
        "button",
        "[role='button']",
        "[onclick]",
        "nav li",
        "[class*='menu' i] li",
        "[class*='nav' i] li",
    ):
        assert selector in NAVIGATION_SELECTOR
    signature = inspect.signature(collect_official_pages_with_playwright)
    assert signature.parameters["headless"].default is inspect.Parameter.empty
    source = inspect.getsource(collect_official_pages_with_playwright).lower()
    assert "crra" not in source
    assert "caapa" not in source


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_headless", [None, 0, 1, "false"])
async def test_playwright_wrapper_requires_explicit_boolean_headless(invalid_headless):
    with pytest.raises(ValueError, match="explicit boolean"):
        await collect_official_pages_with_playwright(
            ENTRY,
            DOMAIN,
            headless=invalid_headless,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_timeout", [0, -1, True, 1.5])
async def test_playwright_wrapper_rejects_invalid_navigation_timeout(invalid_timeout):
    with pytest.raises(ValueError, match="positive integer"):
        await collect_official_pages_with_playwright(
            ENTRY,
            DOMAIN,
            headless=True,
            navigation_timeout_ms=invalid_timeout,
        )


@pytest.mark.parametrize("invalid_timeout", [0, -1, True, 1.5])
def test_playwright_driver_rejects_invalid_navigation_timeout(invalid_timeout):
    with pytest.raises(ValueError, match="positive integer"):
        browser_collector_module.PlaywrightNavigationDriver(
            object(),
            navigation_timeout_ms=invalid_timeout,
        )


def test_page_fingerprint_detects_url_body_or_navigation_changes():
    base = state(ENTRY, "首页", "正文", ())
    assert state(f"{ENTRY}about", "首页", "正文", ()).fingerprint != base.fingerprint
    assert state(ENTRY, "首页", "另一正文", ()).fingerprint != base.fingerprint
    assert state(
        ENTRY, "首页", "正文", (target("关于协会"),)
    ).fingerprint != base.fingerprint


class FakeBrowserDriver:
    def __init__(self, states, transitions):
        self.states = states
        self.transitions = transitions
        self.current_key = "entry"
        self.open_count = 0
        self.activation_count = 0
        self.activated = []

    async def open(self, url):
        self.open_count += 1
        if url == ENTRY:
            self.current_key = "entry"
        else:
            matching_keys = [
                key for key, page_state in self.states.items()
                if page_state.url == url
            ]
            if not matching_keys:
                raise AssertionError(f"unexpected direct URL: {url}")
            self.current_key = matching_keys[0]
        return self.states[self.current_key]

    async def activate(self, navigation_target, previous_state):
        self.activation_count += 1
        self.activated.append(navigation_target.identity)
        next_key = self.transitions.get(
            (self.current_key, navigation_target.identity)
        )
        if next_key is None:
            return None
        self.current_key = next_key
        return self.states[next_key]


class _UrlDriver:
    """按归一化 URL 精确映射的假 driver（目标导向采集用）。

    open(url) 返回 pages[url]；activate 按 (当前页 URL, 目标文字) 映射返回，
    模拟无 href 目标的点击；完整记录调用序列供断言。
    """

    def __init__(self, pages, click_map=None):
        self.pages = pages
        self.click_map = click_map or {}
        self.opened_urls: list[str] = []
        self.activated: list[tuple[str, str]] = []

    async def open(self, url):
        self.opened_urls.append(url)
        if url not in self.pages:
            raise AssertionError(f"unexpected open: {url}")
        return self.pages[url]

    async def activate(self, navigation_target, previous_state):
        self.activated.append((previous_state.url, navigation_target.text))
        url = self.click_map.get((previous_state.url, navigation_target.text))
        if url is None:
            return None
        return self.pages[url]


class _PickGateway:
    """按调用次数返回预设 {"click":[...]} 的假 gateway。"""

    def __init__(self, picks_by_call):
        self.picks_by_call = list(picks_by_call)
        self.calls = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        index = len(self.calls) - 1
        if index >= len(self.picks_by_call):
            return {"content": '{"click":[]}'}
        return {"content": json.dumps({"click": self.picks_by_call[index]})}


class _ExplodingGateway:
    async def chat(self, **_kwargs):
        raise RuntimeError("llm down")


LEADER_CONTENT = "现任领导名单正文。" * 40 + "会长：张会长\n秘书长：王建琪"


def goal_fixture_states():
    """带直链导航的首页 + 概况/领导/联系/会员/新闻 子页。"""
    return {
        ENTRY: state(
            ENTRY,
            "协会首页",
            "欢迎访问协会官网。",
            (
                target("协会领导", "/leaders"),
                target("协会概况", "/about"),
                target("联系我们", "/contact"),
                target("会员服务", "/members"),
                target("行业新闻", "/news"),
            ),
        ),
        f"{ENTRY}leaders": state(f"{ENTRY}leaders", "协会领导", LEADER_CONTENT),
        f"{ENTRY}about": state(
            f"{ENTRY}about", "协会概况", "协会成立于2001年，业务范围覆盖全省。"
        ),
        f"{ENTRY}contact": state(
            f"{ENTRY}contact", "联系我们", "秘书处地址：北京市海淀区。"
        ),
        f"{ENTRY}members": state(
            f"{ENTRY}members", "会员服务", "现有会员767家。"
        ),
    }


def no_leadership_fixture_states():
    """首页只有概况与新闻两个直链，全部子页都不含领导特征。"""
    return {
        ENTRY: state(
            ENTRY,
            "协会首页",
            "欢迎访问协会官网。",
            (
                target("协会概况", "/about"),
                target("行业新闻", "/news"),
            ),
        ),
        f"{ENTRY}about": state(
            f"{ENTRY}about", "协会概况", "协会成立于2001年。"
        ),
        f"{ENTRY}news": state(f"{ENTRY}news", "行业新闻", "近期行业动态。"),
        "https://www.example.org/org.html": state(
            "https://www.example.org/org.html",
            "组织机构",
            "理事会与秘书处名单。",
        ),
    }


# ============ A：目标导向主流程 ============


@pytest.mark.asyncio
async def test_goal_directed_entry_first_llm_picks_opened_in_order():
    """入口页首个收录；LLM 选中的页面按给定顺序打开；全部 verified_official。"""
    driver = _UrlDriver(goal_fixture_states())
    gateway = _PickGateway([[3, 0, 2]])  # 会员服务、协会领导、联系我们（按 LLM 给定顺序）

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}members",
        f"{ENTRY}leaders",
        f"{ENTRY}contact",
    ]
    assert all(
        isinstance(page, VerifiedOfficialPage) and page.verified_official is True
        for page in pages
    )
    assert len(gateway.calls) == 1
    user_content = gateway.calls[0]["messages"][1]["content"]
    assert "协会：\n" in user_content
    assert "当前页面：协会首页" in user_content


@pytest.mark.asyncio
async def test_goal_directed_max_pages_cap_stops_opening():
    driver = _UrlDriver(goal_fixture_states())
    gateway = _PickGateway([[0, 1, 3]])  # 领导、概况、会员

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway, max_pages=3,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}leaders",
        f"{ENTRY}about",
    ]
    # 页数预算用尽后第 3 个选中目标不再打开
    assert f"{ENTRY}members" not in driver.opened_urls


@pytest.mark.asyncio
async def test_goal_directed_falls_back_to_top_weighted_candidates_on_empty_pick():
    driver = _UrlDriver(goal_fixture_states())

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[]]),
    )

    # 权重 >0 的前 4 个按权重降序：领导(120) 概况(85) 联系(70) 会员(20)，新闻(0) 落选
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}leaders",
        f"{ENTRY}about",
        f"{ENTRY}contact",
        f"{ENTRY}members",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("gateway", [_ExplodingGateway(), None])
async def test_goal_directed_llm_error_or_missing_gateway_uses_fallback(gateway):
    driver = _UrlDriver(goal_fixture_states())

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}leaders",
        f"{ENTRY}about",
        f"{ENTRY}contact",
        f"{ENTRY}members",
    ]


@pytest.mark.asyncio
async def test_goal_directed_zero_weight_candidates_open_nothing():
    """没有权重 >0 的候选：确定性兜底选不出目标，不打开任何页面。"""
    noisy = state(
        ENTRY,
        "首页",
        "正文",
        (target("行业新闻"), target("通知公告")),  # 无 href 且权重 0
    )
    driver = _UrlDriver({ENTRY: noisy})

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, None,
    )

    assert [str(page.url) for page in pages] == [ENTRY]
    assert driver.opened_urls == [ENTRY]
    assert driver.activated == []


@pytest.mark.asyncio
async def test_goal_directed_leadership_page_skips_targeted_search():
    """第 1 轮已收录到领导页：不再定向搜索，只有 1 次 LLM 决策。"""
    driver = _UrlDriver(goal_fixture_states())

    async def fail_search(_query):
        raise AssertionError("leadership already found; search must not run")

    gateway = _PickGateway([[0]])  # 协会领导（不足 3 个，按权重补了概况、联系我们）
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=fail_search,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY, f"{ENTRY}leaders", f"{ENTRY}about", f"{ENTRY}contact",
    ]
    assert len(gateway.calls) == 1


@pytest.mark.asyncio
async def test_goal_directed_few_llm_picks_topped_up_with_top_weighted_candidates():
    """LLM 选得少于 3 个：用词表权重最高的未选候选补足。

    真机（焊接协会）：14 个候选 LLM 只选 1 个，且没打开新页面。
    """
    driver = _UrlDriver(goal_fixture_states())
    gateway = _PickGateway([[1]])  # 只选了协会概况
    events = []

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        audit_callback=lambda **event: events.append(event),
    )

    # 补上 领导(120)、联系我们(70)；新闻(0) 不补；会员服务(20) 排在后面没轮到
    assert [str(page.url) for page in pages] == [
        ENTRY, f"{ENTRY}about", f"{ENTRY}leaders", f"{ENTRY}contact",
    ]
    decision = [event for event in events if event["kind"] == "web_nav_decision"][0]
    assert decision["detail"]["picks"] == ["协会概况", "协会领导", "联系我们"]
    assert decision["detail"]["topped_up"] == 2
    assert len(gateway.calls) == 1


@pytest.mark.asyncio
async def test_goal_directed_expanded_menu_targets_feed_round2():
    """点「关于协会」展开悬浮菜单（网址不变、页面变了）：子菜单留给第 2 轮做候选。

    真机（焊接协会）：首页「关于协会」是 JS 悬浮菜单，点开后才出现「历届理事会」等
    子项的链接；不收集展开后的导航，第 2 轮就只有搜索命中，现任名单页拿不到。
    """
    entry = state(
        ENTRY, "协会首页", "欢迎访问协会官网。",
        (target("关于协会"), target("协会概况", "/about")),
    )
    expanded = state(
        ENTRY, "协会首页", "欢迎访问协会官网。",
        (
            target("关于协会"), target("协会概况", "/about"),
            target("历届理事会", "/councils"), target("发展历程", "/course"),
        ),
    )

    class _MenuDriver(_UrlDriver):
        async def activate(self, _navigation_target, _previous_state):
            return expanded  # 点「关于协会」展开菜单：网址不变

    driver = _MenuDriver({
        ENTRY: entry,
        f"{ENTRY}about": state(f"{ENTRY}about", "协会概况", "协会成立于2001年。"),
        f"{ENTRY}councils": state(f"{ENTRY}councils", "历届理事会", LEADER_CONTENT),
        f"{ENTRY}course": state(f"{ENTRY}course", "发展历程", "协会发展历程正文。"),
    })
    queries = []

    async def fake_search(query):
        queries.append(query)
        return []

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0], [0]]),
        association_name="测试协会", web_search=fake_search,
    )

    assert queries == ["测试协会 秘书长 组织机构 领导"]
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        f"{ENTRY}councils",
        f"{ENTRY}course",
    ]


@pytest.mark.asyncio
async def test_goal_directed_round2_clicks_js_submenu_items():
    """整站 JS 导航（没有 href）的悬浮菜单站：第 2 轮能点击点开后才出现的子项。

    真机（焊接协会）：导航全部是点击事件、没有链接；点「关于协会」后才注入
    「协会介绍/历届理事会/组织架构…」子项，同样没有链接。第 2 轮选中后回到
    入口页再点击（菜单收起时由驱动悬停展开）。
    """
    entry = state(
        ENTRY, "协会首页", "欢迎访问协会官网。", (target("关于协会"),),
    )
    expanded = state(
        ENTRY, "协会首页", "欢迎访问协会官网。",
        (target("关于协会"), target("历届理事会"), target("发展历程")),
    )
    previous_states = []

    class _MenuDriver(_UrlDriver):
        async def activate(self, navigation_target, previous_state):
            previous_states.append(previous_state)
            if navigation_target.text == "关于协会":
                self.activated.append((previous_state.url, navigation_target.text))
                return expanded
            return await super().activate(navigation_target, previous_state)

    driver = _MenuDriver(
        {
            ENTRY: entry,
            f"{ENTRY}councils": state(f"{ENTRY}councils", "历届理事会", LEADER_CONTENT),
            f"{ENTRY}course": state(f"{ENTRY}course", "发展历程", "协会发展历程正文。"),
        },
        click_map={
            (ENTRY, "历届理事会"): f"{ENTRY}councils",
            (ENTRY, "发展历程"): f"{ENTRY}course",
        },
    )

    async def no_hits(_query):
        return []

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0], [0]]),
        association_name="测试协会", web_search=no_hits,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY, f"{ENTRY}councils", f"{ENTRY}course",
    ]
    # 点过的「关于协会」不再当候选；第 2 轮点子项时浏览器都在入口页（点完
    #「历届理事会」后离开了入口页，点「发展历程」前重开入口回位）
    assert [text for _url, text in driver.activated] == [
        "关于协会", "历届理事会", "发展历程",
    ]
    assert all(state.url == ENTRY for state in previous_states)
    assert driver.opened_urls == [ENTRY, ENTRY]


@pytest.mark.asyncio
async def test_goal_directed_round2_few_llm_picks_topped_up_with_remaining_hits():
    """第 2 轮 LLM 选得少于 3 个：按候选顺序补足（搜索命中在前）。

    真机（焊接协会）：定向搜索 5 条命中 LLM 只选了「协会发展历程」（2021 年的
    换届记录，秘书长已换人），漏掉现任名单页「历届理事会」；补足后两类页面
    都交给提取器。
    """
    driver = _UrlDriver(no_leadership_fixture_states())
    driver.pages.update({
        "https://www.example.org/course.html": state(
            "https://www.example.org/course.html", "协会发展历程", "2021年选举俞培根为会长，秘书长为李连胜。"
        ),
        "https://www.example.org/councils.html": state(
            "https://www.example.org/councils.html", "历届理事会", "协会秘书长郭枭"
        ),
        "https://www.example.org/intro.html": state(
            "https://www.example.org/intro.html", "协会简介", "协会简介"
        ),
        "https://www.example.org/news.html": state(
            "https://www.example.org/news.html", "行业新闻", "行业新闻"
        ),
    })
    events = []

    async def fake_search(_query):
        return [
            {"title": "协会发展历程", "content": "八届一次理事会", "url": "https://www.example.org/course.html"},
            {"title": "历届理事会", "content": "协会秘书长", "url": "https://www.example.org/councils.html"},
            {"title": "协会简介", "content": "简介", "url": "https://www.example.org/intro.html"},
            {"title": "行业新闻", "content": "新闻", "url": "https://www.example.org/news.html"},
        ]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0], [0]]),
        association_name="测试协会", web_search=fake_search,
        audit_callback=lambda **event: events.append(event),
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        "https://www.example.org/course.html",
        "https://www.example.org/councils.html",
        "https://www.example.org/intro.html",
    ]
    decision = [event for event in events if event["kind"] == "web_nav_decision"][1]
    assert decision["detail"]["round"] == 2
    assert decision["detail"]["topped_up"] == 2
    assert len(decision["detail"]["picks"]) == 3


@pytest.mark.asyncio
async def test_goal_directed_round2_guarantees_roster_nav_when_llm_picks_only_hits():
    """第 2 轮 LLM 把名额全给了搜索命中：站内还有领导名单类栏目（理事会/组织机构…）
    没被选到时，保底追加打开一个；名单类导航排在搜索命中之前。

    真机（焊接协会）：第 2 轮 LLM 时而点「历届理事会」、时而全选搜索命中
    （2021 年换届记录与两条新闻页），现任秘书长只在名单页上，结果随模型摇摆。
    """
    entry = state(
        ENTRY, "协会首页", "欢迎访问协会官网。", (target("关于协会"),),
    )
    expanded = state(
        ENTRY, "协会首页", "欢迎访问协会官网。",
        (target("关于协会"), target("历届理事会"), target("发展历程")),
    )

    class _MenuDriver(_UrlDriver):
        async def activate(self, navigation_target, previous_state):
            if navigation_target.text == "关于协会":
                self.activated.append((previous_state.url, navigation_target.text))
                return expanded
            return await super().activate(navigation_target, previous_state)

    driver = _MenuDriver(
        {
            ENTRY: entry,
            f"{ENTRY}councils": state(f"{ENTRY}councils", "历届理事会", LEADER_CONTENT),
            f"{ENTRY}course": state(
                f"{ENTRY}course", "发展历程", "2021年选举俞培根为会长，秘书长为李连胜。"
            ),
            f"{ENTRY}news1": state(f"{ENTRY}news1", "行业新闻一", "秘书长出席年会。"),
            f"{ENTRY}news2": state(f"{ENTRY}news2", "行业新闻二", "秘书长带队调研。"),
        },
        click_map={(ENTRY, "历届理事会"): f"{ENTRY}councils"},
    )

    async def fake_search(_query):
        return [
            {"title": "协会发展历程", "content": "秘书长为李连胜", "url": f"{ENTRY}course"},
            {"title": "行业新闻一", "content": "秘书长出席年会", "url": f"{ENTRY}news1"},
            {"title": "行业新闻二", "content": "秘书长带队调研", "url": f"{ENTRY}news2"},
        ]

    events = []
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0], [1, 2, 3]]),
        association_name="测试协会", web_search=fake_search,
        audit_callback=lambda **event: events.append(event),
    )

    # 候选顺序：名单类导航（历届理事会）在前，其后才是 3 条搜索命中
    decision = [event for event in events if event["kind"] == "web_nav_decision"][1]
    assert decision["detail"]["round"] == 2
    assert decision["detail"]["topped_up"] == 0
    assert decision["detail"]["guaranteed"] == "历届理事会"
    assert decision["detail"]["picks"][-1] == "导航|历届理事会"
    assert len(decision["detail"]["picks"]) == 4
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}course",
        f"{ENTRY}news1",
        f"{ENTRY}news2",
        f"{ENTRY}councils",
    ]


@pytest.mark.asyncio
async def test_goal_directed_homepage_news_mention_does_not_count_as_leadership_page():
    """首页新闻标题里的「秘书长出席…」不算已找到领导页：仍走定向搜索。

    真机（焊接协会）：首页正文含多条「秘书长…」新闻标题，内容像领导页，
    第 2 轮定向搜索被跳过，最后靠 300s 的逐层搜索才拿到秘书长。
    """
    homepage = state(
        ENTRY,
        "协会首页",
        "秘书长出席2026年年会并致辞。欢迎访问协会官网。" * 30,
        (target("协会概况", "/about"), target("行业新闻", "/news")),
    )
    driver = _UrlDriver({
        ENTRY: homepage,
        f"{ENTRY}about": state(f"{ENTRY}about", "协会概况", "协会成立于2001年。"),
        f"{ENTRY}leaders": state(f"{ENTRY}leaders", "现任领导", LEADER_CONTENT),
    })
    queries = []

    async def fake_search(query):
        queries.append(query)
        return [{
            "title": "现任领导", "content": "秘书长：王建琪", "url": f"{ENTRY}leaders",
        }]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0], [0]]),
        association_name="测试协会", web_search=fake_search,
    )

    assert queries == ["测试协会 秘书长 组织机构 领导"]
    assert [str(page.url) for page in pages] == [
        ENTRY, f"{ENTRY}about", f"{ENTRY}leaders",
    ]


@pytest.mark.asyncio
async def test_goal_directed_subpage_leadership_list_skips_targeted_search():
    """子页正文是领导名单（「领导班子：会长张三、秘书长王建琪」）即视为已找到，不再搜索。"""
    entry = state(
        ENTRY, "协会首页", "欢迎访问协会官网。", (target("协会概况", "/about"),)
    )
    about = state(
        f"{ENTRY}about", "协会概况",
        "协会简介。" * 80 + "领导班子：会长张三、秘书长王建琪",
    )
    driver = _UrlDriver({ENTRY: entry, f"{ENTRY}about": about})

    async def fail_search(_query):
        raise AssertionError("leadership already found; search must not run")

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0]]),
        association_name="测试协会", web_search=fail_search,
    )

    assert [str(page.url) for page in pages] == [ENTRY, f"{ENTRY}about"]


@pytest.mark.asyncio
async def test_goal_directed_homepage_with_secretary_binding_skips_targeted_search():
    """首页正文直接写明「秘书长：X」（小站首页即名单）：不再搜索。"""
    homepage = state(
        ENTRY, "协会首页", "协会简介。" * 40 + "秘书长：王建琪", (),
    )
    driver = _UrlDriver({ENTRY: homepage})

    async def fail_search(_query):
        raise AssertionError("leadership already found; search must not run")

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[]]),
        association_name="测试协会", web_search=fail_search,
    )

    assert [str(page.url) for page in pages] == [ENTRY]


@pytest.mark.asyncio
async def test_goal_directed_round2_targeted_search_and_llm_pick():
    """没有领导页：定向搜索一次（断言 query），第 2 轮 LLM 选中被打开，共 2 次决策。"""
    driver = _UrlDriver(no_leadership_fixture_states())
    gateway = _PickGateway([[0], [0]])
    queries = []
    events = []

    async def fake_search(query):
        queries.append(query)
        return [{
            "title": "组织机构",
            "content": "理事会与秘书处名单",
            "url": "https://www.example.org/org.html",
        }]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=fake_search,
        audit_callback=lambda **event: events.append(event),
    )

    assert queries == ["测试协会 秘书长 组织机构 领导"]
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        "https://www.example.org/org.html",
    ]
    assert len(gateway.calls) == 2
    # 第 2 轮候选：搜索命中在前、导航候选在后
    user2 = gateway.calls[1]["messages"][1]["content"]
    assert user2.index("搜索结果|") < user2.index("导航|")
    decisions = [e for e in events if e["kind"] == "web_nav_decision"]
    assert [d["detail"]["round"] for d in decisions] == [1, 2]
    assert decisions[0]["detail"] == {
        "round": 1,
        "candidates": 2,
        "picks": ["协会概况"],
        "source": "llm",
        "topped_up": 0,
    }
    assert decisions[1]["detail"]["source"] == "llm"
    assert decisions[1]["detail"]["candidates"] == 2
    assert decisions[1]["detail"]["picks"] == ["搜索结果|组织机构|理事会与秘书处名单"]


@pytest.mark.asyncio
async def test_goal_directed_search_unavailable_keeps_nav_candidates():
    """web_search 返回 None：审计 web_search_unavailable，第 2 轮只用导航候选。"""
    driver = _UrlDriver(no_leadership_fixture_states())
    events = []

    async def broken_search(_query):
        return None

    # 第 1 轮 LLM 只选协会概况；第 2 轮只剩导航候选，LLM 选中行业新闻
    gateway = _PickGateway([[0], [0]])
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=broken_search,
        audit_callback=lambda **event: events.append(event),
    )

    unavailable = [e for e in events if e["kind"] == "web_search_unavailable"]
    assert len(unavailable) == 1
    decisions = [e for e in events if e["kind"] == "web_nav_decision"]
    assert [d["detail"]["round"] for d in decisions] == [1, 2]
    assert decisions[1]["detail"]["picks"] == ["导航|行业新闻"]
    # 第 2 轮候选里没有搜索命中，LLM 选中的导航被打开
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        f"{ENTRY}news",
    ]


class _CodedSearchError(RuntimeError):
    code = "WEB_SEARCH_DOWN"


@pytest.mark.asyncio
async def test_goal_directed_coded_search_error_audited_and_swallowed():
    """抛带 code 的「搜索不可用」异常：审计原因码并视为无命中，不中断采集。"""
    driver = _UrlDriver(no_leadership_fixture_states())
    events = []

    async def broken_search(_query):
        raise _CodedSearchError("搜索服务不可用")

    gateway = _PickGateway([[0], [0]])  # 第 2 轮只剩导航候选
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=broken_search,
        audit_callback=lambda **event: events.append(event),
    )

    unavailable = [e for e in events if e["kind"] == "web_search_unavailable"]
    assert len(unavailable) == 1
    assert unavailable[0]["summary"] == "WEB_SEARCH_DOWN"
    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        f"{ENTRY}news",
    ]


class NoCreditError(RuntimeError):
    """模拟无 code 属性的计费异常（与第 1 步 NoCreditError 同口径）。"""


@pytest.mark.asyncio
async def test_goal_directed_no_credit_error_propagates():
    driver = _UrlDriver(no_leadership_fixture_states())

    async def no_credit_search(_query):
        raise NoCreditError("积分余额不足")

    with pytest.raises(NoCreditError):
        await collect_official_pages_goal_directed_with_browser_driver(
            ENTRY, DOMAIN, driver, None,
            association_name="测试协会",
            web_search=no_credit_search,
        )


@pytest.mark.asyncio
async def test_goal_directed_cross_domain_targets_and_hits_are_dropped():
    """跨域直链、跨域搜索命中、已收录 URL 都被丢弃，不会调用 driver.open。"""
    pages_map = {
        ENTRY: state(
            ENTRY,
            "首页",
            "正文",
            (
                target("协会领导", "https://evil.example/leaders"),
                target("协会概况", "/about"),
            ),
        ),
        f"{ENTRY}about": state(f"{ENTRY}about", "协会概况", "成立于2001年。"),
        "https://www.example.org/org.html": state(
            "https://www.example.org/org.html", "组织机构", "理事会名单。"
        ),
    }
    driver = _UrlDriver(pages_map)
    gateway = _PickGateway([[], [0]])

    async def fake_search(_query):
        return [
            {"title": "外站", "content": "名单", "url": "https://evil.example/leaders"},
            {"title": "首页", "content": "重复的入口页", "url": ENTRY},
            {
                "title": "组织机构",
                "content": "理事会名单",
                "url": "https://www.example.org/org.html",
            },
        ]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=fake_search,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        "https://www.example.org/org.html",
    ]
    assert all("evil.example" not in url for url in driver.opened_urls)
    assert ENTRY not in driver.opened_urls[1:]


@pytest.mark.asyncio
async def test_goal_directed_js_targets_activate_with_reposition():
    """无 href 目标走 activate；浏览器离开入口页后先回位再点击。

    候选按权重降序（现任领导 120 > 关于协会 85）：先点击「现任领导」把
    浏览器带到领导页，再点「关于协会」（展开悬浮菜单，URL 不变）前必须
    重开入口回位。
    """
    entry = state(
        ENTRY, "首页", "正文", (target("关于协会"), target("现任领导")),
    )
    leaders = state(f"{ENTRY}leaders", "现任领导", LEADER_CONTENT)
    driver = _UrlDriver(
        {ENTRY: entry, f"{ENTRY}leaders": leaders},
        click_map={
            (ENTRY, "现任领导"): f"{ENTRY}leaders",
            # 「关于协会」展开悬浮菜单：URL 不变（同页结果不重复收录）
            (ENTRY, "关于协会"): ENTRY,
        },
    )
    gateway = _PickGateway([[0, 1]])

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
    )

    assert driver.activated == [(ENTRY, "现任领导"), (ENTRY, "关于协会")]
    # JS 目标经 activate 打开（领导页来自点击而非 open）；
    # 第 2 个 JS 目标点击前浏览器已被第 1 次点击带走 → 先重开入口回位
    assert driver.opened_urls == [ENTRY, ENTRY]
    assert [str(page.url) for page in pages] == [ENTRY, f"{ENTRY}leaders"]


@pytest.mark.asyncio
async def test_goal_directed_activate_compares_against_repositioned_state():
    """回位后点击以「刚重开的入口页」为对比基准，而不是最初的入口页。

    PlaywrightNavigationDriver.activate 靠「点击后的页面指纹 ≠ previous_state
    指纹」判断点击是否生效；首页有轮播/动态内容时，重开后的指纹与最初的不同，
    拿旧页面做基准会把「点击没生效」误判成「已跳转」。
    """
    entry = state(
        ENTRY, "首页", "正文", (target("现任领导"), target("关于协会"))
    )
    leaders = state(f"{ENTRY}leaders", "现任领导", LEADER_CONTENT)
    refreshed_entry = state(
        ENTRY, "首页", "正文（轮播已更新）", (target("现任领导"), target("关于协会"))
    )
    previous_states = []

    class _RefreshingDriver(_UrlDriver):
        async def open(self, url):
            page_state = await super().open(url)
            if url == ENTRY and self.opened_urls.count(ENTRY) == 2:
                return refreshed_entry
            return page_state

        async def activate(self, navigation_target, previous_state):
            previous_states.append(previous_state)
            return await super().activate(navigation_target, previous_state)

    driver = _RefreshingDriver(
        {ENTRY: entry, f"{ENTRY}leaders": leaders},
        click_map={(ENTRY, "现任领导"): f"{ENTRY}leaders"},
    )

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, _PickGateway([[0, 1]])
    )

    assert previous_states[0] is entry
    assert previous_states[1] is refreshed_entry
    assert [str(page.url) for page in pages] == [ENTRY, f"{ENTRY}leaders"]


@pytest.mark.asyncio
async def test_goal_directed_hanging_open_cancelled_by_total_deadline(monkeypatch):
    """总时长预算用尽后不再打开：挂起的导航打开被取消，只返回入口页。"""
    navigation_target = target("协会领导", "/leaders")

    class HangingNavDriver:
        def __init__(self):
            self.opens = 0
            self.cancelled = False

        async def open(self, _url):
            self.opens += 1
            if self.opens == 1:
                return state(ENTRY, "首页", "首页正文", (navigation_target,))
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

        async def activate(self, _target, _state):
            raise AssertionError("must not activate")

    driver = HangingNavDriver()
    monkeypatch.setattr(browser_collector_module, "MAX_SINGLE_PATH_SECONDS", 0.01)
    monkeypatch.setattr(browser_collector_module, "MAX_COLLECTION_SECONDS", 0.02)

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver,
    )

    assert [str(page.url) for page in pages] == [ENTRY]
    assert driver.cancelled is True


@pytest.mark.asyncio
async def test_hanging_initial_open_is_bounded_by_total_collection_deadline(
    monkeypatch,
):
    class HangingEntryDriver:
        def __init__(self):
            self.cancelled = False

        async def open(self, _url):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

        async def activate(self, _target, _state):
            raise AssertionError("entry never loaded")

    driver = HangingEntryDriver()
    monkeypatch.setattr(browser_collector_module, "MAX_SINGLE_PATH_SECONDS", 0.02)
    monkeypatch.setattr(browser_collector_module, "MAX_COLLECTION_SECONDS", 0.01)

    with pytest.raises(TimeoutError):
        await collect_official_pages_goal_directed_with_browser_driver(
            ENTRY, DOMAIN, driver
        )

    assert driver.cancelled is True


@pytest.mark.asyncio
async def test_audit_callback_keeps_urls_in_encrypted_detail_not_summary():
    events = []
    driver = _UrlDriver(goal_fixture_states())
    await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY,
        DOMAIN,
        driver,
        None,
        max_pages=2,
        audit_callback=lambda **event: events.append(event),
    )
    assert any(event["kind"] == "web_page" for event in events)
    assert any(
        isinstance(event.get("detail"), dict)
        and event["detail"].get("url", "").startswith("https://")
        for event in events
    )
    assert all("https://" not in event["summary"] for event in events)


@pytest.mark.asyncio
async def test_total_character_budget_skips_navigation_and_keeps_entry():
    driver = _UrlDriver(goal_fixture_states())
    entry_length = len(driver.pages[ENTRY].content)

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY,
        DOMAIN,
        driver,
        None,
        max_total_chars=entry_length,
    )

    assert len(pages) == 1
    assert pages[0].content == driver.pages[ENTRY].content
    # 字数预算已满：不发起 LLM 决策、不打开任何导航
    assert driver.opened_urls == [ENTRY]


@pytest.mark.asyncio
async def test_high_value_words_do_not_authorize_action_buttons():
    dangerous = (
        target("会员登录"),
        target("会员注册"),
        target("删除会员"),
        target("Download member list"),
    )
    driver = FakeBrowserDriver(
        {"entry": state(ENTRY, "首页", "首页", dangerous)},
        {},
    )
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver,
    )
    assert [str(page.url) for page in pages] == [ENTRY]
    assert driver.activated == []


@pytest.mark.asyncio
async def test_javascript_click_that_navigates_cross_domain_is_rejected():
    js_target = target("协会介绍", "javascript:void(0)")
    driver = FakeBrowserDriver(
        {
            "entry": state(ENTRY, "首页", "首页", (js_target,)),
            "evil": state(
                "https://evil.example/about", "伪官网", "不可信正文", ()
            ),
        },
        {("entry", js_target.identity): "evil"},
    )
    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver,
    )
    assert [str(page.url) for page in pages] == [ENTRY]


@pytest.mark.asyncio
@pytest.mark.parametrize("gateway", [_ExplodingGateway(), None])
async def test_fallback_picks_respect_dedup_and_cross_domain_filters(gateway):
    """跨域直链、不安全词、同文字同链接去重后按权重兜底；只打开域内页面。"""
    entry = state(
        ENTRY,
        "首页",
        "正文",
        (
            target("会员登录", "/login"),
            target("协会领导", "https://evil.example/leaders"),
            target("协会介绍", "/about"),
            target("协会介绍", "/about#top"),
            target("联系我们", "/contact"),
        ),
    )
    about = state(f"{ENTRY}about", "协会介绍", "协会成立于2001年。")
    contact = state(f"{ENTRY}contact", "联系我们", "秘书处地址：北京市海淀区。")
    driver = _UrlDriver(
        {ENTRY: entry, f"{ENTRY}about": about, f"{ENTRY}contact": contact},
    )

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
    )

    assert [str(page.url) for page in pages] == [
        ENTRY,
        f"{ENTRY}about",
        f"{ENTRY}contact",
    ]
    assert all("evil.example" not in url for url in driver.opened_urls)
    assert "/login" not in "".join(driver.opened_urls)


# ============ B：参数校验与审计 ============


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_pages": 0},
        {"max_pages": 51},
        {"max_total_chars": 0},
        {"max_total_chars": 10**9},
    ],
)
async def test_goal_directed_rejects_invalid_limits(kwargs):
    driver = _UrlDriver({ENTRY: state(ENTRY, "首页", "正文")})
    with pytest.raises(ValueError, match="invalid browser collector limits"):
        await collect_official_pages_goal_directed_with_browser_driver(
            ENTRY, DOMAIN, driver, None, **kwargs,
        )


@pytest.mark.asyncio
async def test_goal_directed_rejects_entry_outside_verified_domain():
    driver = _UrlDriver({ENTRY: state(ENTRY, "首页", "正文")})
    with pytest.raises(ValueError, match="outside verified domain"):
        await collect_official_pages_goal_directed_with_browser_driver(
            ENTRY, "other.example.org", driver, None,
        )


@pytest.mark.asyncio
async def test_goal_directed_rejects_untrusted_or_empty_entry():
    landing = state("https://www.mei.net.cn/", "机经网", "与协会无关的正文", ())

    class _RedirectDriver:
        async def open(self, _url):
            return landing

        async def activate(self, _target, _state):
            return None

    with pytest.raises(ValueError, match="not trusted or empty"):
        await collect_official_pages_goal_directed_with_browser_driver(
            "https://www.cmif.org.cn/",
            "www.cmif.org.cn",
            _RedirectDriver(),
            association_name="中国机械工业联合会",
        )


# ============ C：LLM 选航解析公共函数 ============


def test_parse_pick_indices_filters_dedupes_and_truncates():
    assert _parse_pick_indices('{"click":[3,1,1,9,true,"x",-1,2]}', 4) == [3, 1, 2]
    assert _parse_pick_indices('{"click":[0,1,2,3,4]}', 3) == [0, 1, 2]
    assert _parse_pick_indices('{"click":[]}', 4) == []
    assert _parse_pick_indices('{"other":1}', 4) == []
    assert _parse_pick_indices('{"click":[2]}', 0) == []


def test_parse_pick_indices_accepts_fenced_json():
    assert _parse_pick_indices('```json\n{"click":[1,0]}\n```', 5) == [1, 0]


@pytest.mark.asyncio
async def test_llm_pick_swallows_garbage_and_errors():
    class _Gateway:
        def __init__(self, content):
            self._content = content

        async def chat(self, **_kwargs):
            return {"content": self._content}

    class _Boom:
        async def chat(self, **_kwargs):
            raise RuntimeError("boom")

    messages = [{"role": "user", "content": "候选"}]
    assert await browser_collector_module._llm_pick(
        _Gateway('{"click":[1,0]}'), messages, 5,
        stage=billing_stage.OFFICIAL_NAV_PICK,
    ) == [1, 0]
    # 聊天参数固定：temperature=0、max_tokens=4000、关闭思考；
    # stage 是必填关键字参数（计费段名称）
    captured = {}

    class _RecordingGateway:
        async def chat(self, **kwargs):
            captured.update(kwargs)
            return {"content": '{"click":[]}'}

    await browser_collector_module._llm_pick(
        _RecordingGateway(), messages, 5,
        stage=billing_stage.OFFICIAL_TARGETED_PICK,
    )
    assert captured["temperature"] == 0
    assert captured["max_tokens"] == 4000
    assert captured["enable_thinking"] is False
    assert await browser_collector_module._llm_pick(
        _Gateway("不是JSON"), messages, 5,
        stage=billing_stage.OFFICIAL_NAV_PICK,
    ) == []
    assert await browser_collector_module._llm_pick(
        _Boom(), messages, 5, stage=billing_stage.OFFICIAL_NAV_PICK,
    ) == []
    assert await browser_collector_module._llm_pick(
        None, messages, 5, stage=billing_stage.OFFICIAL_NAV_PICK,
    ) == []


# ============ D：候选构造 ============


def test_navigation_candidates_filter_dedupe_and_order():
    targets = (
        target("行业新闻", "/news"),                        # 权重 0，DOM 在前
        target("会员登录"),                                  # 不安全词剔除
        target("协会领导", "https://evil.example/leaders"),  # 跨域直链剔除
        target("协会介绍", "/about"),
        target("协会介绍", "/about#top"),                    # 归一化同 URL 去重
        target("联系我们", "/contact"),
        target("组织机构"),                                  # 无 href 保留（走点击）
    )
    candidates = _navigation_candidates(
        state(ENTRY, "首页", "正文", targets), ENTRY, DOMAIN
    )
    assert [(c.text, c.href) for c in candidates] == [
        ("组织机构", None),
        ("协会介绍", "/about"),
        ("联系我们", "/contact"),
        ("行业新闻", "/news"),
    ]


def test_navigation_candidates_js_targets_dedupe_by_text():
    targets = (
        target("理事会领导", "javascript:void(0)"),
        target("理事会领导"),  # 同文字、归一化链接都为空 → 去重
    )
    candidates = _navigation_candidates(
        state(ENTRY, "首页", "正文", targets), ENTRY, DOMAIN
    )
    assert [c.text for c in candidates] == ["理事会领导"]


def test_navigation_candidates_cap_at_60():
    targets = tuple(target(f"栏目{i}", f"/topic{i}") for i in range(70))
    candidates = _navigation_candidates(
        state(ENTRY, "首页", "正文", targets), ENTRY, DOMAIN
    )
    assert len(candidates) == MAX_GOAL_DIRECTED_CANDIDATES


# ============ E：Playwright 包装与 route guard ============


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "is_navigation", "is_main_frame", "expected"),
    [
        ("https://evil.example/about", True, True, "abort"),
        ("https://www.example.org/about", True, True, "continue"),
        ("https://cdn.example.net/app.js", False, True, "continue"),
        ("https://evil.example/frame", True, False, "abort"),
    ],
)
async def test_playwright_request_guard_blocks_cross_domain_navigation(
    url, is_navigation, is_main_frame, expected,
):
    calls = []

    class Route:
        async def abort(self):
            calls.append("abort")

        async def continue_(self):
            calls.append("continue")

    frame = SimpleNamespace(
        parent_frame=None if is_main_frame else object(),
    )
    request = SimpleNamespace(
        url=url,
        frame=frame,
        is_navigation_request=lambda: is_navigation,
    )
    await _guard_main_frame_navigation(
        Route(),
        request,
        entry_url=ENTRY,
        verified_domain=DOMAIN,
    )
    assert calls == [expected]


@pytest.mark.asyncio
async def test_playwright_wrapper_uses_cdp_and_always_closes(monkeypatch):
    connected = []

    class FakeBrowser:
        def __init__(self):
            self.closed = False

        async def new_page(self):
            raise RuntimeError("page failed")

        async def close(self):
            self.closed = True

    browser = FakeBrowser()

    class FakePlaywright:
        def __init__(self):
            self.chromium = SimpleNamespace(connect_over_cdp=self.connect_over_cdp)

        async def connect_over_cdp(self, endpoint_url):
            connected.append(endpoint_url)
            return browser

    class FakeContext:
        async def __aenter__(self):
            return FakePlaywright()

        async def __aexit__(self, *_args):
            return None

    fake_async_api = SimpleNamespace(async_playwright=lambda: FakeContext())
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api)

    with pytest.raises(RuntimeError, match="page failed"):
        await collect_official_pages_with_playwright(
            ENTRY, DOMAIN, headless=False,
        )
    # 复用 9333 常驻 CDP 浏览器（协会专用端口，不与 BOSS 简历助手共用 9222）
    assert connected == ["http://localhost:9333"]
    assert browser.closed is True


@pytest.mark.asyncio
async def test_playwright_context_route_handler_uses_single_route_argument(monkeypatch):
    route_calls = []

    class FakeRoute:
        def __init__(self):
            self.request = SimpleNamespace(
                url="https://evil.example/about",
                frame=SimpleNamespace(parent_frame=None),
                is_navigation_request=lambda: True,
            )

        async def abort(self):
            route_calls.append("abort")

        async def continue_(self):
            route_calls.append("continue")

    class FakePageContext:
        async def route(self, pattern, handler):
            assert pattern == "**/*"
            await handler(FakeRoute())

    page = SimpleNamespace(context=FakePageContext())

    class FakeBrowser:
        def __init__(self):
            self.closed = False

        async def new_page(self):
            return page

        async def close(self):
            self.closed = True

    browser = FakeBrowser()
    playwright = SimpleNamespace(
        chromium=SimpleNamespace(
            connect_over_cdp=AsyncMock(return_value=browser),
        )
    )

    class FakeContext:
        async def __aenter__(self):
            return playwright

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setitem(
        sys.modules,
        "playwright.async_api",
        SimpleNamespace(async_playwright=lambda: FakeContext()),
    )
    collect = AsyncMock(return_value=[])
    monkeypatch.setattr(
        browser_collector_module,
        "collect_official_pages_goal_directed_with_browser_driver",
        collect,
    )

    result = await collect_official_pages_with_playwright(
        ENTRY, DOMAIN, headless=True,
    )

    assert result == []
    assert route_calls == ["abort"]
    assert browser.closed is True
    collect.assert_awaited_once()


@pytest.mark.asyncio
async def test_playwright_open_waits_for_delayed_spa_content_and_navigation():
    waits = []

    class FakePage:
        async def goto(self, url, **kwargs):
            assert url == ENTRY
            assert kwargs["wait_until"] == "domcontentloaded"

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    delayed_target = target("协会介绍")
    final = state(ENTRY, "首页", "SPA最终正文", (delayed_target,))
    states = [
        state(ENTRY, "首页", "", ()),
        state(ENTRY, "首页", "壳页面", ()),
        final,
        # 导航数量稳定确认轮（真机：冶金教育学会菜单渐进渲染 1→8，
        # 首轮条件即满足会提前返回壳状态，需连续两轮数量一致才算完成）
        final,
    ]
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(side_effect=states)

    result = await driver.open(ENTRY)

    assert result.content == "SPA最终正文"
    assert result.navigation_targets == (delayed_target,)
    assert waits == [250, 250, 250]
    assert driver._state.await_count == 4


@pytest.mark.asyncio
async def test_playwright_open_recovers_timeout_when_same_page_dom_is_readable():
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    class FakePage:
        async def goto(self, *_args, **_kwargs):
            raise PlaywrightTimeoutError("DOMContentLoaded timed out")

        async def wait_for_timeout(self, _milliseconds):
            raise AssertionError("readable state with navigation must return")

    readable = state(
        ENTRY,
        "协会首页",
        "协会正文已经可读",
        (target("协会介绍", "/about.html"),),
    )
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(return_value=readable)

    assert await driver.open(ENTRY) == readable
    driver._state.assert_awaited_once()


@pytest.mark.asyncio
async def test_playwright_open_timeout_comparison_ignores_fragment_and_trailing_slash():
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    class FakePage:
        async def goto(self, *_args, **_kwargs):
            raise PlaywrightTimeoutError("DOMContentLoaded timed out")

        async def wait_for_timeout(self, _milliseconds):
            raise AssertionError("readable state with navigation must return")

    readable = state(
        f"{ENTRY}#leadership",
        "协会首页",
        "协会正文已经可读",
        (target("协会领导", "#leadership"),),
    )
    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())
    driver._state = AsyncMock(return_value=readable)

    assert await driver.open(ENTRY.rstrip("/")) == readable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "recovery",
    [
        state(ENTRY, "协会首页", "", ()),
        state("https://www.example.org/other", "其他页", "正文", ()),
        state("https://evil.example/", "跨域页", "正文", ()),
        RuntimeError("DOM cannot be read"),
    ],
)
async def test_playwright_open_preserves_timeout_when_dom_cannot_prove_success(
    recovery,
):
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    class FakePage:
        async def goto(self, *_args, **_kwargs):
            raise PlaywrightTimeoutError("DOMContentLoaded timed out")

    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())
    if isinstance(recovery, Exception):
        driver._state = AsyncMock(side_effect=recovery)
    else:
        driver._state = AsyncMock(return_value=recovery)

    with pytest.raises(PlaywrightTimeoutError, match="DOMContentLoaded"):
        await driver.open(ENTRY)


@pytest.mark.asyncio
async def test_playwright_open_does_not_swallow_non_timeout_navigation_error():
    class FakePage:
        async def goto(self, *_args, **_kwargs):
            raise ConnectionError("DNS lookup failed")

    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())
    driver._state = AsyncMock()

    with pytest.raises(ConnectionError, match="DNS lookup"):
        await driver.open(ENTRY)
    driver._state.assert_not_awaited()


@pytest.mark.asyncio
async def test_playwright_open_preserves_error_when_lazy_import_is_unavailable(
    monkeypatch,
):
    class FakePage:
        async def goto(self, *_args, **_kwargs):
            raise ConnectionError("DNS lookup failed")

    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())
    driver._state = AsyncMock()

    with pytest.raises(ConnectionError, match="DNS lookup"):
        await driver.open(ENTRY)
    driver._state.assert_not_awaited()


@pytest.mark.asyncio
async def test_sub_250ms_open_timeout_does_not_overshoot_with_fixed_sleep():
    class FakePage:
        async def goto(self, *_args, **_kwargs):
            return None

        async def wait_for_timeout(self, _milliseconds):
            raise AssertionError("must not sleep past a sub-250ms budget")

    initial = state(ENTRY, "首页", "", ())
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=100,
    )
    driver._state = AsyncMock(return_value=initial)
    assert await driver.open(ENTRY) == initial
    driver._state.assert_awaited_once()


@pytest.mark.asyncio
async def test_sub_250ms_activate_observes_immediate_state_without_sleep():
    navigation_target = target("协会介绍")
    previous = state(ENTRY, "首页", "旧正文", (navigation_target,))
    changed = state(ENTRY, "首页", "新正文", ())

    class FakeElement:
        async def is_visible(self):
            return True

        async def inner_text(self):
            return navigation_target.text

        async def get_attribute(self, _name):
            return navigation_target.href

        async def click(self, **_kwargs):
            return None

    class FakeLocator:
        async def count(self):
            return 1

        def nth(self, _index):
            return FakeElement()

    class FakePage:
        def locator(self, _selector):
            return FakeLocator()

        async def wait_for_load_state(self, **_kwargs):
            return None

        async def wait_for_timeout(self, _milliseconds):
            raise AssertionError("must not sleep past a sub-250ms budget")

    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=100,
    )
    driver._state = AsyncMock(return_value=changed)
    assert await driver.activate(navigation_target, previous) == changed
    driver._state.assert_awaited_once()


@pytest.mark.asyncio
async def test_activate_waits_for_async_render_after_click():
    """点击后 SPA 数据异步渲染：页面壳与完整页之间有停顿时，等渲染完成再返回。

    真机（焊接协会）：点「历届理事会」后页面壳先出、名单约 0.5s 后才渲染；
    连续两次采样一致就返回会拿到 583 字的无名单页面（完整页 1352 字），
    专项提取拿不到秘书长，白跑一遍 300s 的逐层搜索。
    """
    navigation_target = target("历届理事会", "javascript:void(0)")
    previous = state(ENTRY, "首页", "旧正文", (navigation_target,))
    url = "http://www.china-weldnet.com/about/councils"
    shell = state(url, "协会历届理事会", "页面壳")
    full = state(url, "协会历届理事会", "协会秘书长（以姓氏笔画为序） 郭枭")
    samples = [shell, shell, full, full, full, full]
    load_states = []

    class FakeElement:
        async def click(self, **_kwargs):
            return None

    class FakeLocator:
        async def evaluate_all(self, _script, _limit):
            return [{
                "index": 0, "visible": True,
                "text": "历届理事会", "href": "javascript:void(0)",
            }]

        def nth(self, _index):
            return FakeElement()

    class FakePage:
        def locator(self, _selector):
            return FakeLocator()

        async def wait_for_load_state(self, state_name, **_kwargs):
            load_states.append(state_name)

        async def wait_for_timeout(self, _ms):
            return None

    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())

    async def fake_state():
        return samples.pop(0) if len(samples) > 1 else samples[0]

    driver._state = fake_state

    assert await driver.activate(navigation_target, previous) == full
    assert "networkidle" in load_states


@pytest.mark.asyncio
async def test_playwright_state_caps_navigation_candidates():
    class FakeElement:
        async def is_visible(self):
            return True

        async def inner_text(self):
            return "协会介绍"

        async def get_attribute(self, _name):
            return None

    class FakeLocator:
        async def count(self):
            return MAX_NAVIGATION_TARGETS_PER_STATE + 500

        def nth(self, _index):
            return FakeElement()

        async def inner_text(self):
            return "正文"

    class FakePage:
        url = ENTRY

        def locator(self, _selector):
            return FakeLocator()

        async def title(self):
            return "首页"

    from src.services.official_site_browser_collector import PlaywrightNavigationDriver

    page_state = await PlaywrightNavigationDriver(FakePage())._state()
    assert len(page_state.navigation_targets) == MAX_NAVIGATION_TARGETS_PER_STATE


@pytest.mark.asyncio
async def test_fake_locator_hidden_items_do_not_consume_visible_target_limit():
    hidden_count = MAX_NAVIGATION_TARGETS_PER_STATE + 5

    class FakeElement:
        def __init__(self, index):
            self.index = index

        async def is_visible(self):
            return self.index >= hidden_count

        async def inner_text(self):
            return "协会领导"

        async def get_attribute(self, _name):
            return f"/leaders/{self.index}"

    class FakeLocator:
        async def count(self):
            return hidden_count + 2

        def nth(self, index):
            return FakeElement(index)

        async def inner_text(self):
            return "正文"

    class FakePage:
        url = ENTRY

        def locator(self, _selector):
            return FakeLocator()

        async def title(self):
            return "首页"

    page_state = await browser_collector_module.PlaywrightNavigationDriver(
        FakePage()
    )._state()

    # 可见目标必须不被隐藏锚点挤掉（排在最前）；隐藏带 href 锚点也纳入
    # （悬浮菜单子项靠它发现），但受上限约束。
    indexes = [item.locator_index for item in page_state.navigation_targets]
    assert indexes[:2] == [hidden_count, hidden_count + 1]
    assert len(indexes) == MAX_NAVIGATION_TARGETS_PER_STATE + 2


@pytest.mark.asyncio
async def test_playwright_state_batches_dom_navigation_snapshot():
    calls = []

    class FakeLocator:
        async def evaluate_all(self, _script, limit):
            assert _script.index(".filter(") < _script.index(".slice(")
            calls.append(limit)
            return [{
                "index": 303,
                "visible": True,
                "text": "  协会   领导 ",
                "href": "/leaders",
            }]

        async def inner_text(self):
            return "页面正文"

    class FakePage:
        url = ENTRY

        def locator(self, _selector):
            return FakeLocator()

        async def title(self):
            return "首页"

    page_state = await browser_collector_module.PlaywrightNavigationDriver(
        FakePage()
    )._state()

    assert calls == [MAX_NAVIGATION_TARGETS_PER_STATE]
    assert page_state.navigation_targets == (
        target("协会 领导", "/leaders", locator_index=303),
    )


@pytest.mark.asyncio
async def test_activate_preserves_original_locator_index_after_visible_filtering():
    clicked = []
    navigation_target = target(
        "组织机构",
        "javascript:void(0)",
        locator_index=303,
    )
    previous = state(ENTRY, "首页", "旧正文", (navigation_target,))
    changed = state(ENTRY, "组织机构", "新正文")

    class FakeElement:
        async def click(self, **_kwargs):
            clicked.append(303)

    class FakeLocator:
        async def evaluate_all(self, script, limit):
            assert script.index(".filter(") < script.index(".slice(")
            assert limit == MAX_NAVIGATION_TARGETS_PER_STATE
            return [{
                "index": 303,
                "visible": True,
                "text": "组织机构",
                "href": "javascript:void(0)",
            }]

        def nth(self, index):
            assert index == 303
            return FakeElement()

    class FakePage:
        def locator(self, _selector):
            return FakeLocator()

        async def wait_for_load_state(self, **_kwargs):
            return None

        async def wait_for_timeout(self, _ms):
            return None

    driver = browser_collector_module.PlaywrightNavigationDriver(FakePage())
    driver._state = AsyncMock(return_value=changed)

    assert await driver.activate(navigation_target, previous) == changed
    assert clicked == [303]


# ============ F：首页加载后立刻脚本二次跳转，_state() 重试而非冒泡 ============


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "context_error",
    [
        RuntimeError("Execution context was destroyed, most likely because of a navigation"),
        RuntimeError("Error: Cannot find context with specified id"),
    ],
)
async def test_playwright_open_retries_state_read_after_context_destroyed_redirect(
    context_error,
):
    waits = []

    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    good = state(ENTRY, "跳转后首页", "跳转落地页的正文", (target("协会介绍"),))
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(side_effect=[context_error, good, good, good])

    result = await driver.open(ENTRY)

    assert result.content == "跳转落地页的正文"
    # 首次读状态失败后等 250ms 重读成功，随后进入正常稳定确认轮
    assert waits == [250, 250]
    assert driver._state.await_count == 3


@pytest.mark.asyncio
async def test_playwright_open_reraises_unrelated_state_errors():
    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, _milliseconds):
            raise AssertionError("unrelated error must not trigger a retry wait")

    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(side_effect=RuntimeError("DOM cannot be read"))

    with pytest.raises(RuntimeError, match="DOM cannot be read"):
        await driver.open(ENTRY)
    driver._state.assert_awaited_once()


@pytest.mark.asyncio
async def test_playwright_open_raises_last_error_when_context_never_recovers():
    """_state() 持续报上下文销毁：等待按次数计（恰好 poll_count 次
    wait_for_timeout），预算耗尽后抛最后一次异常，与读取耗时无关。"""
    waits = []

    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    context_error = RuntimeError(
        "Execution context was destroyed, most likely because of a navigation"
    )
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(side_effect=[context_error] * 10)

    with pytest.raises(RuntimeError, match="Execution context was destroyed"):
        await driver.open(ENTRY)

    # poll_count=4：每次重读消耗 1 次等待预算，共 4 次等待；第 5 次读状态
    # 时预算耗尽、抛最后一次异常（等待 ≤ poll_count，读取 = poll_count + 1）
    assert waits == [250, 250, 250, 250]
    assert driver._state.await_count == 5


@pytest.mark.asyncio
async def test_playwright_open_polling_budget_is_shared_across_reads():
    """goto 后的轮询阶段共用等待预算：中途读成功一次后再次持续报上下文
    销毁，总等待仍恰好 poll_count 次（旧实现按「外层循环 × 重读次数」叠加）。"""
    waits = []

    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    context_error = RuntimeError(
        "Execution context was destroyed, most likely because of a navigation"
    )
    good = state(ENTRY, "首页", "跳转后的正文", (target("协会介绍"),))
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,
    )
    driver._state = AsyncMock(
        side_effect=[context_error, context_error, good] + [context_error] * 10
    )

    with pytest.raises(RuntimeError, match="Execution context was destroyed"):
        await driver.open(ENTRY)

    # 预算 4 次：初读重试 2 次拿到状态 + 外层 1 轮（等 250ms + 重读消耗最后
    # 1 次预算后仍销毁、抛最后一次异常）——共 4 次等待、5 次读取
    assert waits == [250, 250, 250, 250]
    assert driver._state.await_count == 5


@pytest.mark.asyncio
async def test_playwright_open_polling_budget_counts_waits_not_read_wall_clock():
    """占位内容一直不变、每次读取模拟 600ms 耗时：等待次数仍恰好 poll_count，
    读取本身的耗时不再像旧墙钟实现那样挤占等待窗口。"""
    waits = []
    reads = {"count": 0}
    read_cost_seconds = 0.6

    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    placeholder = state(
        ENTRY, "首页", "正在加载系统资源", (target("京ICP备12345678号-1"),),
    )

    async def slow_state():
        # 模拟真实读取开销（逐个取菜单属性 + body 文本），不占用等待预算
        reads["count"] += 1
        return placeholder

    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=9_000,  # poll_count = 36
    )
    driver._state = slow_state

    result = await driver.open(ENTRY)

    assert result == placeholder
    # 预算按次数计：占位不满足返回条件时恰好等满 poll_count 次
    assert waits == [250] * 36
    assert reads["count"] == 36 + 1
    # 模拟总耗时（读取 + 等待）远超旧墙钟预算 9s，仍不减少等待次数——
    # 证明读取耗时不再影响等待机会
    simulated_seconds = reads["count"] * read_cost_seconds + sum(waits) / 1000
    assert simulated_seconds > 9.0


@pytest.mark.asyncio
async def test_playwright_open_good_stable_state_returns_after_single_confirm_wait():
    """状态一直良好且导航数量稳定：只做稳定性确认所需的最少等待
    （连续两轮数量一致即返回，不耗满预算）。"""
    waits = []

    class FakePage:
        async def goto(self, _url, **_kwargs):
            return None

        async def wait_for_timeout(self, milliseconds):
            waits.append(milliseconds)

    good = state(ENTRY, "首页", "协会正文", (target("协会介绍"),))
    driver = browser_collector_module.PlaywrightNavigationDriver(
        FakePage(), navigation_timeout_ms=1_000,  # poll_count = 4
    )
    driver._state = AsyncMock(side_effect=[good, good])

    result = await driver.open(ENTRY)

    assert result == good
    # 首轮读到位后仅等一次 250ms 复读确认数量稳定
    assert waits == [250]
    assert driver._state.await_count == 2


# ============ G：入口整站 302 到新域名时采纳新域名继续采集 ============


class _RedirectDriver:
    """open 一律返回落地页状态的假 driver（模拟整站 302）。"""

    def __init__(self, landing_state):
        self._landing = landing_state
        self.opened_urls = []

    async def open(self, url):
        self.opened_urls.append(url)
        return self._landing

    async def activate(self, _target, _state):
        return None


def test_resolve_entry_target_keeps_in_domain_landing():
    landing_url = "https://www.example.org/app/index.html"
    resolved = resolve_entry_target(
        ENTRY, DOMAIN, landing_url, "首页", "正文", "测试协会"
    )
    assert resolved == (landing_url, DOMAIN)


def test_resolve_entry_target_adopts_new_domain_when_association_named():
    resolved = resolve_entry_target(
        "https://www.cmif.org.cn/",
        "www.cmif.org.cn",
        "https://www.mei.net.cn/",
        "中国机械工业联合会机经网",
        "欢迎访问",
        "中国机械工业联合会",
    )
    assert resolved == ("https://www.mei.net.cn/", "www.mei.net.cn")


def test_resolve_entry_target_matches_name_after_stripping_all_whitespace():
    # 标题里的协会名被排版拆行（含空白）时，按去空白后的串匹配
    resolved = resolve_entry_target(
        ENTRY,
        DOMAIN,
        "https://www.new-example.org/",
        "中国机械工业\n联合会 机经网",
        "正文",
        "中国机械工业联合会",
    )
    assert resolved == ("https://www.new-example.org/", "www.new-example.org")


def test_resolve_entry_target_rejects_off_domain_without_name_match():
    resolved = resolve_entry_target(
        ENTRY,
        DOMAIN,
        "https://www.mei.net.cn/",
        "机经网",
        "与协会无关的正文",
        "中国机械工业联合会",
    )
    assert resolved is None


def test_resolve_entry_target_requires_association_name():
    resolved = resolve_entry_target(
        ENTRY,
        DOMAIN,
        "https://www.mei.net.cn/",
        "中国机械工业联合会机经网",
        "正文",
        "",
    )
    assert resolved is None


@pytest.mark.asyncio
async def test_browser_driver_adopts_redirect_to_new_domain():
    """旧域名 302 到新域名且页面含协会名 → 采集继续、回调带新域名、审计发出。"""
    new_entry = "https://www.mei.net.cn/"
    landing = state(
        new_entry,
        "中国机械工业联合会机经网",
        "中国机械工业联合会机经网首页正文",
        (),
    )
    driver = _RedirectDriver(landing)
    events = []
    adopted = []

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        "https://www.cmif.org.cn/",
        "www.cmif.org.cn",
        driver,
        audit_callback=lambda **event: events.append(event),
        association_name="中国机械工业联合会",
        entry_adopted_callback=lambda url, domain: adopted.append((url, domain)),
    )

    assert [str(page.url) for page in pages] == [new_entry]
    assert adopted == [(new_entry, "www.mei.net.cn")]
    redirects = [event for event in events if event["kind"] == "web_redirect"]
    assert len(redirects) == 1
    assert redirects[0]["stage"] == "官网采集"
    assert redirects[0]["summary"] == "官网入口跳转到新域名"
    assert redirects[0]["detail"] == {
        "from": "https://www.cmif.org.cn/",
        "url": new_entry,
    }
    # 审计摘要不落 URL（与既有审计约定一致）
    assert "https://" not in redirects[0]["summary"]


@pytest.mark.asyncio
async def test_browser_driver_adopts_subpages_on_new_domain():
    """采纳新域名后，同域导航照常直开 + 收录。"""
    new_entry = "https://www.mei.net.cn/"
    leaders_url = "https://www.mei.net.cn/leaders.html"
    landing = state(
        new_entry,
        "中国机械工业联合会机经网",
        "中国机械工业联合会机经网首页正文",
        (target("协会领导", "/leaders.html"),),
    )
    leaders = state(leaders_url, "协会领导", "秘书长为王建琪", ())

    class _RedirectWithNavDriver(_RedirectDriver):
        def __init__(self):
            super().__init__(landing)
            self._states = {leaders_url: leaders}

        async def open(self, url):
            self.opened_urls.append(url)
            return self._states.get(url, self._landing)

    driver = _RedirectWithNavDriver()

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        "https://www.cmif.org.cn/",
        "www.cmif.org.cn",
        driver,
        association_name="中国机械工业联合会",
    )

    assert [str(page.url) for page in pages] == [new_entry, leaders_url]
    # 首次打开仍是旧入口（采纳发生在落地页读取之后），领导页则在新域名上直开
    assert driver.opened_urls[0] == "https://www.cmif.org.cn/"
    assert leaders_url in driver.opened_urls


@pytest.mark.asyncio
async def test_browser_driver_keeps_in_domain_landing_page_as_entry():
    """落地页仍在原域名内（如跳到同域子页）：入口替换为落地页 URL 继续采集。"""
    landing_url = "https://www.example.org/app/index.html"
    leaders_url = "https://www.example.org/leaders.html"
    landing = state(
        landing_url,
        "协会首页",
        "落地页正文",
        (target("协会领导", "/leaders.html"),),
    )
    leaders = state(leaders_url, "协会领导", "秘书长为王建琪", ())

    class _LandingDriver:
        def __init__(self):
            self.opened_urls = []
            self._states = {landing_url: landing, leaders_url: leaders}

        async def open(self, url):
            self.opened_urls.append(url)
            return self._states.get(url, landing)

        async def activate(self, _target, _state):
            return None

    driver = _LandingDriver()

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver,
    )

    assert [str(page.url) for page in pages] == [landing_url, leaders_url]
    # 首次打开仍是入口，同域直开基于落地页 URL 解析相对 href
    assert driver.opened_urls == [ENTRY, leaders_url]


@pytest.mark.asyncio
async def test_browser_driver_rejects_redirect_without_association_name():
    landing = state(
        "https://www.mei.net.cn/", "机经网", "与协会无关的正文", ()
    )

    with pytest.raises(ValueError, match="not trusted or empty"):
        await collect_official_pages_goal_directed_with_browser_driver(
            "https://www.cmif.org.cn/",
            "www.cmif.org.cn",
            _RedirectDriver(landing),
            association_name="中国机械工业联合会",
        )


@pytest.mark.asyncio
async def test_browser_driver_does_not_adopt_without_association_name():
    """association_name 为空 → 不采纳，保持既有「不可信」错误。"""
    landing = state(
        "https://www.mei.net.cn/",
        "中国机械工业联合会机经网",
        "中国机械工业联合会正文",
        (),
    )

    with pytest.raises(ValueError, match="not trusted or empty"):
        await collect_official_pages_goal_directed_with_browser_driver(
            "https://www.cmif.org.cn/",
            "www.cmif.org.cn",
            _RedirectDriver(landing),
        )


@pytest.mark.asyncio
async def test_playwright_wrapper_guard_follows_adopted_entry(monkeypatch):
    """采纳新域名后 route guard 放行新域名导航，第三个域名的跨域导航仍拦截。"""
    handled = []

    class FakePageContext:
        async def route(self, pattern, handler):
            assert pattern == "**/*"
            handled.append(handler)

    page = SimpleNamespace(context=FakePageContext())

    class FakeBrowser:
        def __init__(self):
            self.closed = False

        async def new_page(self):
            return page

        async def close(self):
            self.closed = True

    browser = FakeBrowser()

    class FakePlaywright:
        def __init__(self):
            self.chromium = SimpleNamespace(
                connect_over_cdp=self.connect_over_cdp
            )

        async def connect_over_cdp(self, endpoint_url):
            assert endpoint_url == "http://localhost:9333"
            return browser

    class FakeContext:
        async def __aenter__(self):
            return FakePlaywright()

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setitem(
        sys.modules,
        "playwright.async_api",
        SimpleNamespace(async_playwright=lambda: FakeContext()),
    )

    collect = AsyncMock(return_value=[])

    async def fake_collect(entry_url, verified_domain, driver, gateway=None, **kwargs):
        assert entry_url == ENTRY
        assert verified_domain == DOMAIN
        # 模拟官网采集在入口打开后采纳了新域名
        kwargs["entry_adopted_callback"]("https://www.mei.net.cn/", "www.mei.net.cn")
        return []

    collect.side_effect = fake_collect
    monkeypatch.setattr(
        browser_collector_module,
        "collect_official_pages_goal_directed_with_browser_driver",
        collect,
    )

    result = await collect_official_pages_with_playwright(
        ENTRY, DOMAIN, headless=False,
    )

    assert result == []
    assert len(handled) == 1

    class FakeRoute:
        def __init__(self, url):
            self.request = SimpleNamespace(
                url=url,
                frame=SimpleNamespace(parent_frame=None),
                is_navigation_request=lambda: True,
            )
            self.calls = []

        async def abort(self):
            self.calls.append("abort")

        async def continue_(self):
            self.calls.append("continue")

    adopted_route = FakeRoute("https://www.mei.net.cn/about")
    await handled[0](adopted_route)
    assert adopted_route.calls == ["continue"]

    third_domain_route = FakeRoute("https://evil.example/leaders")
    await handled[0](third_domain_route)
    assert third_domain_route.calls == ["abort"]

    original_domain_route = FakeRoute("https://www.example.org/leaders")
    await handled[0](original_domain_route)
    assert original_domain_route.calls == ["abort"]
    assert browser.closed is True
    collect.assert_awaited_once()
