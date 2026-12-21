"""collect_official_profile 采纳新域名后提取/审计域名的单元测试。

官网旧域名整站 302 到新域名且页面含协会名时，采集器采纳新域名继续采集。
页面 URL 落在新域名上，extract_association_profile 逐页校验 verified_domain
（_same_verified_domain），传旧域名会判 UNVERIFIED_INPUT、全部字段拿不到——
后续主提取、领导提取与审计必须用采纳后的域名；领导页搜索保持传原始入口
（它自己会打开并采纳）。
"""

from types import SimpleNamespace

import pytest

import src.services.association_enrichment_providers as providers_module
from src.services.association_profile_extractor import (
    PROFILE_FIELDS,
    VerifiedOfficialPage,
)

pytestmark = pytest.mark.unit

ENTRY = "https://www.cmif.org.cn/"
OLD_DOMAIN = "www.cmif.org.cn"
NEW_ENTRY = "https://www.mei.net.cn/"
NEW_DOMAIN = "www.mei.net.cn"


def _profile(**overrides) -> SimpleNamespace:
    values = {name: None for name in PROFILE_FIELDS}
    values.update(overrides)
    return SimpleNamespace(**values)


def _make_providers(events: list) -> providers_module.ProjectAssociationProviders:
    return providers_module.ProjectAssociationProviders(
        repository_root=".",
        audit_callback=lambda **event: events.append(event),
        gateway=SimpleNamespace(),
    )


def _install_fakes(monkeypatch, *, adopt, entry_calls, extract_domains, leadership_domains):
    """替换采集/提取/领导搜索三个依赖，记录各自收到的域名。"""

    async def fake_collect(entry_url, verified_domain, *, headless, **kwargs):
        entry_calls.append((entry_url, verified_domain))
        if adopt:
            kwargs["entry_adopted_callback"](NEW_ENTRY, NEW_DOMAIN)
        return [
            VerifiedOfficialPage(
                url=NEW_ENTRY if adopt else ENTRY,
                title="机经网",
                content="协会正文",
                verified_official=True,
            )
        ]

    async def fake_extract(pages, verified_domain, gateway=None):
        extract_domains.append(verified_domain)
        # 秘书长缺失 → 触发领导页兜底提取与领导页搜索路径
        return SimpleNamespace(
            status="success",
            profile=_profile(member_director_name="会员部张三"),
        )

    async def fake_leadership(self, pages, verified_domain):
        leadership_domains.append(verified_domain)
        return {}

    async def fake_leadership_search(entry_url, verified_domain, gateway, **kwargs):
        entry_calls.append(("leadership_search", entry_url, verified_domain))
        return []

    monkeypatch.setattr(
        providers_module, "collect_official_pages_with_playwright", fake_collect
    )
    monkeypatch.setattr(
        providers_module, "extract_association_profile", fake_extract
    )
    monkeypatch.setattr(
        providers_module.ProjectAssociationProviders,
        "_extract_leadership",
        fake_leadership,
    )
    monkeypatch.setattr(
        "src.services.official_site_leadership_search."
        "search_leadership_pages_with_playwright",
        fake_leadership_search,
    )


@pytest.mark.asyncio
async def test_collect_official_profile_uses_adopted_domain(monkeypatch):
    """采纳新域名后：主提取/领导提取用新域名，审计归到新域名，
    领导页搜索仍收原始入口（它自己打开并采纳）。"""
    entry_calls = []
    extract_domains = []
    leadership_domains = []
    events = []
    _install_fakes(
        monkeypatch,
        adopt=True,
        entry_calls=entry_calls,
        extract_domains=extract_domains,
        leadership_domains=leadership_domains,
    )
    providers = _make_providers(events)

    values = await providers.collect_official_profile(
        ENTRY, False, association_name="中国机械工业联合会"
    )

    assert entry_calls[0] == (ENTRY, OLD_DOMAIN)
    assert extract_domains == [NEW_DOMAIN]
    assert leadership_domains == [NEW_DOMAIN]
    assert ("leadership_search", ENTRY, OLD_DOMAIN) in entry_calls
    miss = [event for event in events if event["kind"] == "official_secretary_miss"]
    assert len(miss) == 1
    # association 传协会名时归协会名；summary 里的域名是采纳后的
    assert miss[0]["association"] == "中国机械工业联合会"
    assert miss[0]["summary"] == f"官网未拿到秘书长：{NEW_DOMAIN}"
    assert miss[0]["detail"]["official_url"] == ENTRY
    assert values["member_director_name"] == "会员部张三"


@pytest.mark.asyncio
async def test_collect_official_profile_keeps_original_domain_without_adoption(
    monkeypatch,
):
    """未采纳（落地页就在原域名内）：所有提取与审计仍是原域名；
    association_name 为空时审计归到域名。"""
    entry_calls = []
    extract_domains = []
    leadership_domains = []
    events = []
    _install_fakes(
        monkeypatch,
        adopt=False,
        entry_calls=entry_calls,
        extract_domains=extract_domains,
        leadership_domains=leadership_domains,
    )
    providers = _make_providers(events)

    await providers.collect_official_profile(ENTRY, False, association_name="")

    assert entry_calls[0] == (ENTRY, OLD_DOMAIN)
    assert extract_domains == [OLD_DOMAIN]
    assert leadership_domains == [OLD_DOMAIN]
    assert ("leadership_search", ENTRY, OLD_DOMAIN) in entry_calls
    miss = [event for event in events if event["kind"] == "official_secretary_miss"]
    assert len(miss) == 1
    assert miss[0]["association"] == OLD_DOMAIN
    assert miss[0]["summary"] == f"官网未拿到秘书长：{OLD_DOMAIN}"
