"""compose_effective_i18n / resolve_agent_name_i18n_maps 单元测试

覆盖数字员工名称/简介多语言 fallback 链（2026-12-02 定版）：
- zh-CN：租户译名 > 租户原文 > 平台译名 > 平台原文
- 其他 locale（en）：租户译名 > 平台译名 > 平台 zh-CN 译名 > 平台原文
  （用户裁决：租户只写中文覆盖名时，英文界面回落平台译名，跳过租户中文原文）
"""

import pytest
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.saas.services.agent_name_resolver import (
    compose_effective_i18n,
    resolve_agent_name_i18n_maps,
)


class TestComposeEffectiveI18n:
    def test_platform_only_uses_translation(self):
        """无租户覆盖：en 取平台译名，zh-CN 取平台原文"""
        result = compose_effective_i18n("在线电商客服", {"en": "E-commerce Support"})
        assert result["zh-CN"] == "在线电商客服"
        assert result["en"] == "E-commerce Support"

    def test_tenant_zh_override_en_falls_back_to_platform(self):
        """租户只写中文覆盖名（无译名）：en 回落平台译名，跳过租户中文原文"""
        result = compose_effective_i18n(
            "售前咨询专员", {"en": "Pre-sales Specialist"},
            tenant_text="爱定义AI数字员工顾问",
        )
        assert result["zh-CN"] == "爱定义AI数字员工顾问"
        assert result["en"] == "Pre-sales Specialist"

    def test_tenant_i18n_overrides_all(self):
        """租户译名优先级最高（含 zh-CN）"""
        result = compose_effective_i18n(
            "售前咨询专员", {"en": "Pre-sales Specialist"},
            tenant_text="定制客服",
            tenant_i18n={"en": "Custom Support", "zh-CN": "定制售前"},
        )
        assert result["zh-CN"] == "定制售前"
        assert result["en"] == "Custom Support"

    def test_platform_missing_en_falls_to_zh_original(self):
        """平台无 en 译名：回落平台原文"""
        result = compose_effective_i18n("数据表助手", None)
        assert result["en"] == "数据表助手"
        assert result["zh-CN"] == "数据表助手"

    def test_platform_i18n_zh_cn_intermediate_fallback(self):
        """平台 en 译名缺失但有 zh-CN 译名条目：en 回落 zh-CN 译名条目"""
        result = compose_effective_i18n("原文", {"zh-CN": "中文名"})
        assert result["en"] == "中文名"

    def test_empty_base_text_returns_empty_strings(self):
        """平台原文为空且无任何译名：返回空串（调用方决定再兜底）"""
        result = compose_effective_i18n(None, None)
        assert result == {"zh-CN": "", "en": ""}

    def test_dirty_i18n_values_cleaned(self):
        """译名映射中的非字符串/空值项被剔除"""
        result = compose_effective_i18n(
            "原文", {"en": "OK", "fr": 123, "de": "", "ja": None}
        )
        assert result["en"] == "OK"
        assert "fr" not in result or result["fr"] == "原文"

    def test_tenant_zh_text_keeps_zh_display(self):
        """租户中文覆盖名在 zh-CN 下生效（不跳过）"""
        result = compose_effective_i18n("平台名", {"en": "Platform"}, tenant_text="租户名")
        assert result["zh-CN"] == "租户名"


class TestResolveAgentNameI18nMaps:
    @pytest.fixture
    def registry_with(self, monkeypatch):
        """构造带 name_i18n 的注册表 mock 并挂到 master_agent。

        注意：须直接替换真实 master_agent 对象的 subagent_registry 属性；
        monkeypatch「src.core.agent.master_agent」模块属性不生效（模块级懒加载
        __getattr__ 场景下 setattr 的值会被真实单例遮蔽）。"""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from src.core.agent import master_agent

        def _install(configs):
            registry = MagicMock()
            # MagicMock 魔术方法须经子 mock 配置（实例属性赋值对 `in` 运算符不生效）
            registry.__contains__.side_effect = lambda key: key in configs
            registry.get.side_effect = lambda key: configs.get(key)
            monkeypatch.setattr(master_agent, "subagent_registry", registry, raising=False)
            return registry

        return _install

    def test_registry_translation_flow_through(self, registry_with, monkeypatch):
        """注册表平台译名直接透传（无租户行）"""
        registry_with({
            "after-sales": SimpleNamespace(
                name="在线电商客服",
                name_i18n={"en": "E-commerce Support"},
            ),
        })
        # 无租户上下文：跳过租户实例层
        result = resolve_agent_name_i18n_maps(None, ["after-sales"])
        assert result["after-sales"]["en"] == "E-commerce Support"
        assert result["after-sales"]["zh-CN"] == "在线电商客服"

    def test_unknown_agent_falls_back_to_id(self, registry_with, monkeypatch):
        """注册表与 DB 均无该 agent：兜底 agent_id 原文"""
        registry_with({})
        monkeypatch.setattr(
            "src.db.subagent_definition_db.SubagentDefinitionDB.get_name_map",
            lambda ids: {},
            raising=False,
        )
        result = resolve_agent_name_i18n_maps(None, ["ghost-agent"])
        assert result["ghost-agent"] == {"zh-CN": "ghost-agent", "en": "ghost-agent"}

    def test_tenant_row_composes_chain(self, registry_with, monkeypatch):
        """租户实例行（中文覆盖名）+ 平台译名 → en 回落平台译名"""
        registry_with({
            "pre-sales": SimpleNamespace(
                name="售前咨询专员",
                name_i18n={"en": "Pre-sales Specialist"},
            ),
        })
        rows = [{
            "agent_id": "pre-sales",
            "display_name": "爱定义AI数字员工顾问",
            "display_name_i18n": None,
            "status": "active",
        }]
        monkeypatch.setattr(
            "src.db.tenant_agent_instance_db.TenantAgentInstanceDB.list_active_by_tenant",
            lambda tid: rows,
            raising=False,
        )
        result = resolve_agent_name_i18n_maps("t1", ["pre-sales"])
        assert result["pre-sales"]["zh-CN"] == "爱定义AI数字员工顾问"
        assert result["pre-sales"]["en"] == "Pre-sales Specialist"

    def test_registry_unavailable_uses_agent_id(self, monkeypatch):
        """注册表为空时经 DB 兜底，DB 也无则回 agent_id"""
        from src.core.agent import master_agent

        monkeypatch.setattr(master_agent, "subagent_registry", None, raising=False)
        monkeypatch.setattr(
            "src.db.subagent_definition_db.SubagentDefinitionDB.get_name_map",
            lambda ids: {},
            raising=False,
        )
        result = resolve_agent_name_i18n_maps(None, ["x-agent"])
        assert result["x-agent"]["zh-CN"] == "x-agent"
