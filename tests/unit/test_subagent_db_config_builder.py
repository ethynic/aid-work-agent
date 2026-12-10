"""
DB 子智能体定义加载一致性单元测试（指纹漂移金丝雀）

背景：2026-12-08 生产 PROFILE_CHANGED_AFTER_ACCEPT 间歇性拒单——
registry.load_from_db（启动批加载）与 factory._load_single_from_db
（执行期按需重载）构造 SubagentConfig 的字段集合不一致（前者含
name_i18n/description_i18n，后者漏传），DB 行 i18n 非空时两路径
config.model_dump() 不同，Runner profile_fingerprint 漂移。

修复后两条路径统一走 db_config_builder.build_db_subagent_config。
本测试的核心断言是「两路径指纹等值」：后续任何人改回单侧构造
（或在某条路径单独补字段）都会被这里拦下。

覆盖：
1. 两路径产出 config 的 model_dump 与指纹完全一致（含 i18n 字段非空行）
2. name_i18n / description_i18n 透传
3. system_prompt 解析为空时两路径各自兜底语义（registry 跳过 / factory 返回 None）
"""

import hashlib
import json
from unittest.mock import patch

ROW_WITH_I18N = {
    "agent_id": "custom-agent",
    "name": "自定义智能体",
    "name_i18n": {"en": "Custom Agent"},
    "description": "test",
    "description_i18n": {"en": "test desc"},
    "version": "1.0.0",
    "author": "admin",
    "triggers": {},
    "tools": {},
    "skills": {},
    "context": {},
    "delegatable_to": [],
    "allow_delegation": True,
    "llm_provider": None,
    "enable_thinking": None,
    "reply_style": None,
    "business_pages": None,
    "chat_toolbar": [],
    "upload_accept": None,
    "knowledge_sources": [],
    "recap": {},
}


def _fingerprint(config) -> str:
    # 与 src/services/agent_runner/profiles.py 的指纹算法保持一致
    from src.services.agent_runner.contracts import canonical_json
    return hashlib.sha256(
        canonical_json(config.model_dump(mode="json")).encode()
    ).hexdigest()


def _load_via_registry(row):
    """启动批加载路径：SubagentRegistry.load_from_db"""
    from src.subagents.registry import SubagentRegistry

    registry = SubagentRegistry()
    with patch("src.db.subagent_definition_db.SubagentDefinitionDB.list_active",
               return_value=[row]), \
         patch("src.prompts.prompt_resolver.prompt_resolver.resolve",
               return_value="system prompt content"):
        registry.load_from_db()
    return registry.get("自定义智能体")


def _load_via_factory(row):
    """执行期按需重载路径：AgentFactory._load_single_from_db"""
    from src.subagents.factory import AgentFactory
    from src.subagents.registry import SubagentRegistry

    registry = SubagentRegistry()
    with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
               return_value=row), \
         patch("src.prompts.prompt_resolver.prompt_resolver.resolve",
               return_value="system prompt content"):
        return AgentFactory._load_single_from_db(registry, "custom-agent")


class TestDbConfigPathsConsistency:
    def test_two_paths_identical_config_with_i18n(self):
        """i18n 字段非空行：两路径 model_dump 完全一致（指纹漂移金丝雀）"""
        batch_config = _load_via_registry(ROW_WITH_I18N)
        ondemand_config = _load_via_factory(ROW_WITH_I18N)

        assert batch_config is not None
        assert ondemand_config is not None
        assert batch_config.model_dump(mode="json") == ondemand_config.model_dump(mode="json")
        assert _fingerprint(batch_config) == _fingerprint(ondemand_config)

    def test_two_paths_identical_config_without_i18n(self):
        """i18n 字段缺失（旧行）时两路径同样一致"""
        import copy
        row = copy.deepcopy(ROW_WITH_I18N)
        row.pop("name_i18n")
        row.pop("description_i18n")

        batch_config = _load_via_registry(row)
        ondemand_config = _load_via_factory(row)

        assert batch_config.model_dump(mode="json") == ondemand_config.model_dump(mode="json")

    def test_i18n_fields_passthrough(self):
        """name_i18n / description_i18n 从 DB 行透传到 config（两路径都不丢）"""
        for config in (_load_via_registry(ROW_WITH_I18N), _load_via_factory(ROW_WITH_I18N)):
            assert config.name_i18n == {"en": "Custom Agent"}
            assert config.description_i18n == {"en": "test desc"}


class TestDbConfigBuilderEdgeCases:
    def test_builder_returns_none_without_prompt(self):
        """system_prompt 解析为空时公共构造器返回 None"""
        from src.subagents.db_config_builder import build_db_subagent_config

        with patch("src.prompts.prompt_resolver.prompt_resolver.resolve",
                   return_value=None):
            assert build_db_subagent_config(ROW_WITH_I18N, "custom-agent") is None

    def test_registry_skips_row_without_prompt(self):
        """registry 路径：prompt 为空时跳过该行（保留文件系统兜底），不抛异常"""
        from src.subagents.registry import SubagentRegistry

        registry = SubagentRegistry()
        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.list_active",
                   return_value=[dict(ROW_WITH_I18N)]), \
             patch("src.prompts.prompt_resolver.prompt_resolver.resolve",
                   return_value=None):
            loaded = registry.load_from_db()

        assert loaded == 0
        assert registry.get("自定义智能体") is None

    def test_factory_returns_none_without_prompt(self):
        """factory 路径：prompt 为空时返回 None（上层回退内存旧配置）"""
        from src.subagents.factory import AgentFactory
        from src.subagents.registry import SubagentRegistry

        registry = SubagentRegistry()
        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   return_value=dict(ROW_WITH_I18N)), \
             patch("src.prompts.prompt_resolver.prompt_resolver.resolve",
                   return_value=None):
            assert AgentFactory._load_single_from_db(registry, "custom-agent") is None
