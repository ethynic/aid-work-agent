"""协会信息收集客户端每段计费名称单测（Phase 8e）。

覆盖：
- 名称常量：统一「协会信息收集·」前缀、互不相同；LEGACY_STAGE_NAMES 键为四个旧代码名。
- display_stage：旧代码名读取时对照成可读名称，其余原样，空值返回空串。
- billing_chat_kwargs：只对带 accepts_billing_purpose 标记的网关附加 purpose。
- 每个模型调用点沿真实函数入口显式传正确名称（带标记的假网关记录每次 purpose）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from src.services.association_billing_stage import (
    BASIC_INFO_EXTRACT,
    LEADERSHIP_EXTRACT,
    LEGACY_STAGE_NAMES,
    OFFICIAL_LEADERSHIP_SEARCH,
    OFFICIAL_NAV_PICK,
    OFFICIAL_PROFILE_EXTRACT,
    OFFICIAL_TARGETED_PICK,
    PREFIX,
    WEB_SEARCH,
    WEB_SEARCH_IN_SITE,
    WECHAT_LEADER_NAME,
    WECHAT_MOBILE_JUDGE,
    billing_chat_kwargs,
    display_stage,
)
from src.services.association_profile_extractor import (
    PROFILE_FIELDS,
    VerifiedOfficialPage,
    extract_association_profile,
)
from src.services.association_enrichment_providers import (
    ProjectAssociationProviders,
)
from src.services.official_site_browser_collector import (
    BrowserNavigationTarget,
    BrowserPageState,
    collect_official_pages_goal_directed_with_browser_driver,
)
from src.services.official_site_leadership_search import (
    search_leadership_pages_with_driver,
)


pytestmark = pytest.mark.unit


# ============== 名称常量与工具函数 ==============

def test_all_stage_names_share_prefix_and_are_unique():
    names = [
        WEB_SEARCH,
        WEB_SEARCH_IN_SITE,
        BASIC_INFO_EXTRACT,
        OFFICIAL_NAV_PICK,
        OFFICIAL_TARGETED_PICK,
        OFFICIAL_PROFILE_EXTRACT,
        LEADERSHIP_EXTRACT,
        OFFICIAL_LEADERSHIP_SEARCH,
        WECHAT_LEADER_NAME,
        WECHAT_MOBILE_JUDGE,
    ]
    for name in names:
        assert name.startswith(PREFIX), name
    assert len(set(names)) == len(names), "各段名称必须互不相同"


def test_legacy_stage_names_keys_are_the_four_old_codes():
    assert set(LEGACY_STAGE_NAMES) == {
        "search_profile",
        "official_profile",
        "wechat_search_leader",
        "wechat_mobile",
    }


def test_display_stage_maps_legacy_codes():
    assert display_stage("search_profile") == LEGACY_STAGE_NAMES["search_profile"]
    assert display_stage("official_profile") == LEGACY_STAGE_NAMES["official_profile"]
    assert display_stage("wechat_search_leader") == WECHAT_LEADER_NAME
    assert display_stage("wechat_mobile") == WECHAT_MOBILE_JUDGE


def test_display_stage_passes_through_other_values():
    assert display_stage(BASIC_INFO_EXTRACT) == BASIC_INFO_EXTRACT
    assert display_stage("web_search") == "web_search"
    assert display_stage("llm") == "llm"


def test_display_stage_empty_values_return_empty_string():
    assert display_stage(None) == ""
    assert display_stage("") == ""


def test_billing_chat_kwargs_marks_purpose_for_marked_gateway():
    class _Marked:
        accepts_billing_purpose = True

    assert billing_chat_kwargs(_Marked(), BASIC_INFO_EXTRACT) == {
        "purpose": BASIC_INFO_EXTRACT,
    }


def test_billing_chat_kwargs_plain_gateway_returns_empty_dict():
    """项目 LLMGateway 那种 chat(messages, …, **kwargs) 签名、无标记的网关
    不认识 purpose：返回空 dict，不把额外参数转给模型提供商。"""

    class _PlainGateway:
        async def chat(self, messages, **kwargs):
            return {}

    assert billing_chat_kwargs(_PlainGateway(), BASIC_INFO_EXTRACT) == {}
    assert billing_chat_kwargs(object(), BASIC_INFO_EXTRACT) == {}


# ============== 调用点假网关 ==============

class _PurposeGateway:
    """带 accepts_billing_purpose 标记的假网关：记录每次 purpose。

    content 传 list 时按调用次序依次返回（最后一次重复返回末项）。
    """

    accepts_billing_purpose = True

    def __init__(self, content):
        self.contents = list(content) if isinstance(content, list) else [content]
        self.purposes: list = []

    async def chat(self, **kwargs):
        self.purposes.append(kwargs.get("purpose"))
        if len(self.contents) > 1:
            return {"content": self.contents.pop(0)}
        return {"content": self.contents[0]}


class _PickPurposeGateway:
    """目标导向采集用假网关：按调用次序返回 {"click":[…]} 并记录 purpose。"""

    accepts_billing_purpose = True

    def __init__(self, picks_by_call):
        self.picks_by_call = list(picks_by_call)
        self.purposes: list = []

    async def chat(self, **kwargs):
        self.purposes.append(kwargs.get("purpose"))
        index = len(self.purposes) - 1
        if index >= len(self.picks_by_call):
            return {"content": '{"click":[]}'}
        return {"content": json.dumps({"click": self.picks_by_call[index]})}


def _profile_json(**overrides) -> str:
    parsed = {name: None for name in PROFILE_FIELDS}
    parsed.update(overrides)
    return json.dumps(parsed, ensure_ascii=False)


# ============== 各调用点显式传名称 ==============

@pytest.mark.asyncio
async def test_extract_association_profile_passes_official_profile_extract():
    page = VerifiedOfficialPage(
        url="https://www.example.org/leaders",
        title="协会领导",
        content="会长：张会长\n秘书长：王秘书",
        verified_official=True,
    )
    gateway = _PurposeGateway([_profile_json()])

    result = await extract_association_profile([page], "www.example.org", gateway)

    assert result.status == "success"
    assert gateway.purposes == [OFFICIAL_PROFILE_EXTRACT]


@pytest.mark.asyncio
async def test_extract_leadership_passes_leadership_extract(tmp_path):
    page = VerifiedOfficialPage(
        url="https://www.example.org/leaders",
        title="协会领导",
        content="秘书长：王秘书",
        verified_official=True,
    )
    gateway = _PurposeGateway([
        json.dumps(
            {
                "secretary_general_name": None,
                "member_director_name": None,
                "office_director_name": None,
            },
            ensure_ascii=False,
        ),
    ])
    providers = ProjectAssociationProviders(repository_root=tmp_path, gateway=gateway)

    result = await providers._extract_leadership([page], "www.example.org")

    assert result["secretary_general_name"] is None
    assert gateway.purposes == [LEADERSHIP_EXTRACT]


@pytest.mark.asyncio
async def test_search_profile_with_results_passes_basic_info_extract(tmp_path):
    """有搜索结果：第 1 步的一次严格 JSON 抽取记「提取协会基础信息」。"""
    results = [
        {
            "title": "测试协会官网",
            "url": "https://www.example.org/",
            "content": "测试协会官方网站，现任秘书长李四。",
            "score": 2.5,
            "source": "example",
        },
    ]

    async def fake_search(query, **_kwargs):
        return results

    gateway = _PurposeGateway([
        _profile_json(official_website="https://www.example.org/"),
    ])
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, gateway=gateway, web_search=fake_search,
    )

    values = await providers.search_profile("测试协会")

    assert values["official_website"] == "https://www.example.org/"
    assert gateway.purposes == [BASIC_INFO_EXTRACT]


@pytest.mark.asyncio
async def test_search_profile_without_search_passes_basic_info_extract(tmp_path):
    """搜索适配器返回 None（不联网直出兜底）：同记「提取协会基础信息」。"""

    async def broken_search(_query, **_kwargs):
        return None

    gateway = _PurposeGateway([_profile_json()])
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, gateway=gateway, web_search=broken_search,
    )

    values = await providers.search_profile("测试协会")

    assert values["official_website"] is None
    assert gateway.purposes == [BASIC_INFO_EXTRACT]


class _CompletedProcess:
    """伪造 asyncio.create_subprocess_exec 返回的 PowerShell 子进程。"""

    def __init__(self, payload: dict):
        self.returncode = 0
        self._stdout = json.dumps(payload).encode("utf-8")

    async def communicate(self):
        return self._stdout, b""


@pytest.mark.asyncio
async def test_wechat_search_leader_name_parse_passes_wechat_leader_name(
    monkeypatch, tmp_path,
):
    """第 3 步：从搜一搜列表文本解析姓名的那次调用记「微信搜一搜提取负责人姓名」。"""
    import src.services.association_enrichment_providers as providers_module

    payload = {
        "ok": True,
        "session_closed": True,
        "status": "captured",
        "artifact_ref": "artifact.dpapi",
    }
    processes = iter([_CompletedProcess(payload)])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    async def fake_read_list_text(_artifact_ref: str) -> str:
        return "测试协会 秘书长 张三 联系方式 13900000000"

    gateway = _PurposeGateway([json.dumps({"name": "张三"}, ensure_ascii=False)])
    provider = ProjectAssociationProviders(repository_root=tmp_path, gateway=gateway)
    monkeypatch.setattr(providers_module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(provider, "_read_wechat_search_list_text", fake_read_list_text)

    assert await provider.wechat_search_leader_name("测试协会", "秘书长") == "张三"
    assert gateway.purposes == [WECHAT_LEADER_NAME]


# ---- 第 2 步：目标导向官网采集两轮选页 ----

ENTRY = "https://www.example.org/"
DOMAIN = "www.example.org"

LEADER_CONTENT = "现任领导名单正文。" * 40 + "会长：张会长\n秘书长：王建琪"


def _nav_target(text, href=None):
    return BrowserNavigationTarget(text=text, href=href, occurrence=0)


def _page_state(url, title, content, targets=()):
    return BrowserPageState(
        url=url, title=title, content=content, navigation_targets=tuple(targets),
    )


class _UrlDriver:
    """按 URL 映射的假 driver：open 返回 pages[url]，activate 按 (当前页, 文字) 映射。"""

    def __init__(self, pages, click_map=None):
        self.pages = pages
        self.click_map = click_map or {}

    async def open(self, url):
        if url not in self.pages:
            raise AssertionError(f"unexpected open: {url}")
        return self.pages[url]

    async def activate(self, navigation_target, previous_state):
        url = self.click_map.get((previous_state.url, navigation_target.text))
        if url is None:
            return None
        return self.pages[url]


def _goal_fixture_states():
    return {
        ENTRY: _page_state(
            ENTRY,
            "协会首页",
            "欢迎访问协会官网。",
            (
                _nav_target("协会领导", "/leaders"),
                _nav_target("协会概况", "/about"),
                _nav_target("联系我们", "/contact"),
            ),
        ),
        f"{ENTRY}leaders": _page_state(f"{ENTRY}leaders", "协会领导", LEADER_CONTENT),
        f"{ENTRY}about": _page_state(
            f"{ENTRY}about", "协会概况", "协会成立于2001年。"
        ),
        f"{ENTRY}contact": _page_state(
            f"{ENTRY}contact", "联系我们", "秘书处地址：北京市海淀区。"
        ),
    }


def _no_leadership_fixture_states():
    return {
        ENTRY: _page_state(
            ENTRY,
            "协会首页",
            "欢迎访问协会官网。",
            (
                _nav_target("协会概况", "/about"),
                _nav_target("行业新闻", "/news"),
            ),
        ),
        f"{ENTRY}about": _page_state(f"{ENTRY}about", "协会概况", "协会成立于2001年。"),
        f"{ENTRY}news": _page_state(f"{ENTRY}news", "行业新闻", "近期行业动态。"),
        "https://www.example.org/org.html": _page_state(
            "https://www.example.org/org.html",
            "组织机构",
            "理事会与秘书处名单。",
        ),
    }


@pytest.mark.asyncio
async def test_goal_directed_round1_passes_official_nav_pick():
    """第 1 轮首页导航选页记「官网首页导航选页」；命中领导页后无第 2 轮。"""
    driver = _UrlDriver(_goal_fixture_states())
    gateway = _PickPurposeGateway([[0]])  # 选「协会领导」

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
    )

    assert any("王建琪" in page.content for page in pages)
    assert gateway.purposes == [OFFICIAL_NAV_PICK]


@pytest.mark.asyncio
async def test_goal_directed_round2_passes_official_targeted_pick():
    """第 1 轮没命中：定向搜索后的第 2 轮选页记「官网定向搜索后选页」。"""
    driver = _UrlDriver(_no_leadership_fixture_states())
    gateway = _PickPurposeGateway([[0], [0]])

    async def fake_search(_query):
        return [{
            "title": "组织机构",
            "content": "理事会与秘书处名单",
            "url": "https://www.example.org/org.html",
        }]

    pages = await collect_official_pages_goal_directed_with_browser_driver(
        ENTRY, DOMAIN, driver, gateway,
        association_name="测试协会",
        web_search=fake_search,
    )

    assert any("org.html" in str(page.url) for page in pages)
    assert gateway.purposes == [OFFICIAL_NAV_PICK, OFFICIAL_TARGETED_PICK]


# ---- 第 2 步最后手段：逐层领导页搜索 ----

def _leadership_search_fixture():
    home = _page_state(
        "https://example.cn/",
        "首页",
        "欢迎访问。",
        (_nav_target("现任领导", "/leaders"),),
    )
    leaders = _page_state(
        "https://example.cn/leaders",
        "现任领导",
        "中国测试学会第X届理事会名单正文。" * 25 + "会长：张会长\n秘书长：王建琪",
    )
    return {home.url: home, leaders.url: leaders}


@pytest.mark.asyncio
async def test_leadership_page_search_passes_official_leadership_search():
    """逐层搜索的选页调用记「官网逐层搜索领导页」。"""
    driver = _UrlDriver(_leadership_search_fixture())
    gateway = _PickPurposeGateway([[0]])

    found = await search_leadership_pages_with_driver(
        "https://example.cn/", "example.cn", driver, gateway,
        association_name="测试学会",
    )

    assert len(found) == 1
    assert "王建琪" in found[0].content
    assert gateway.purposes == [OFFICIAL_LEADERSHIP_SEARCH]


# ---- 第 4 步：微信取证 judge（首次与重试同一名称） ----

def _judge_valid_result() -> str:
    return json.dumps(
        {
            "matched": True,
            "person_name": "张三",
            "mobile": "13900000000",
            "evidence_quote": "张三 13900000000",
            "confidence": 0.9,
            "reason": "号码与姓名同段出现且归属明确",
        },
        ensure_ascii=False,
    )


@pytest.mark.asyncio
async def test_llm_judge_run_judge_passes_wechat_mobile_judge_on_both_calls(
    monkeypatch,
):
    """run_judge 首次输出不合法 JSON 后重试：两次调用的 purpose 都是「微信搜一搜判断联系电话」。"""
    cli_root = (
        Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
    )
    monkeypatch.syspath_prepend(str(cli_root))
    sys.modules.pop("runtime.llm_judge", None)
    import runtime.llm_judge as judge

    try:
        gateway = _PurposeGateway(["这不是JSON", _judge_valid_result()])

        result = await judge.run_judge(
            {
                "association_name": "测试协会",
                "person_name": "张三",
                "text": "张三 13900000000",
            },
            gateway=gateway,
        )

        assert result["matched"] is True
        assert gateway.purposes == [WECHAT_MOBILE_JUDGE, WECHAT_MOBILE_JUDGE]
    finally:
        sys.modules.pop("runtime.llm_judge", None)
