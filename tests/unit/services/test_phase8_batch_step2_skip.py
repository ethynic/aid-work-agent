"""Phase 8 独立补测：第 1 步定不出官网 → 第 2 步整体跳过（不打开任何官网）。

契约（docs/tools/association-client-design.md §3.5 2026-12-22 更新段）：
「确定不了官网时再搜一次……仍确定不了则 official_website 为空，第 2 步跳过」。
Phase 8 后官网只来自第 1 步搜索（可核对失败时为 None），该跳过路径成为常态
路径；若门控坏掉（对 None 继续打开官网），官网采集会把 None/垃圾 URL 交给
浏览器并在每家协会上白白消耗 75s 采集预算。
"""

from __future__ import annotations

import pytest

from src.services.association_batch_enrichment import AssociationBatchEnricher

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_missing_website_skips_official_collection_entirely():
    calls = []

    async def collect(_url, _headless, **kwargs):
        calls.append(_url)
        return {}

    async def fallback(_name):
        # 官网可核对失败/两次搜索都未定出 → official_website 为 None
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )
    row = await enricher.enrich_one("测试协会")

    assert calls == []  # 未定出官网：官网采集器一次都不被调用
    assert row.sources == ["web_search"]
    assert row.values["address"] == "北京市"
