"""数字员工身份模式解析与服务层定版单元测试

覆盖：
- normalize_identity_mode 归一化
- resolve_identity_mode 运行期解析（持久化值 > 技能声明推导 > 默认 assignee_proxy）
- 副本实例按 base_agent_id 回溯基础定义
- resolve_declared_identity_mode 技能声明推导与冲突检测
"""
from unittest.mock import MagicMock, patch

import pytest

pytestmark = [pytest.mark.unit]


class TestNormalizeIdentityMode:
    def test_valid_values(self):
        from src.services.subagent_identity import (
            IDENTITY_MODE_ASSIGNEE_PROXY,
            IDENTITY_MODE_VISITOR_SELF,
            normalize_identity_mode,
        )

        assert normalize_identity_mode("assignee_proxy") == IDENTITY_MODE_ASSIGNEE_PROXY
        assert normalize_identity_mode("visitor_self") == IDENTITY_MODE_VISITOR_SELF
        assert normalize_identity_mode(" visitor_self ") == IDENTITY_MODE_VISITOR_SELF

    def test_invalid_values(self):
        from src.services.subagent_identity import normalize_identity_mode

        assert normalize_identity_mode("owner_proxy") is None
        assert normalize_identity_mode("") is None
        assert normalize_identity_mode(None) is None
        assert normalize_identity_mode(123) is None


class TestResolveIdentityMode:
    def test_no_subagent_returns_default(self):
        from src.services.subagent_identity import (
            IDENTITY_MODE_DEFAULT,
            resolve_identity_mode,
        )

        assert resolve_identity_mode(None) == IDENTITY_MODE_DEFAULT
        assert resolve_identity_mode("") == IDENTITY_MODE_DEFAULT

    def test_persisted_value_wins(self):
        from src.services.subagent_identity import resolve_identity_mode

        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   return_value={"identity_mode": "visitor_self", "skills": {}}):
            assert resolve_identity_mode("auto-form-filler-v2") == "visitor_self"

    def test_empty_falls_back_to_skill_derivation(self):
        """存量定义兜底：identity_mode 列为空时按 skills.allowed 的技能声明推导"""
        from src.services.subagent_identity import resolve_identity_mode

        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   return_value={"identity_mode": None,
                                 "skills": {"allowed": ["form-filling-api"]}}), \
             patch("src.services.subagent_identity._get_skill_identity_mode",
                   return_value="visitor_self"):
            assert resolve_identity_mode("auto-form-filler-v2") == "visitor_self"

    def test_file_version_subagent_fallback(self):
        """文件版（内置）子智能体：DB 无定义时直读 SUBAGENT.md 的技能声明"""
        from src.services.subagent_identity import resolve_identity_mode

        config = MagicMock()
        config.skills = {"allowed": ["auto-form-filler-api"]}
        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   return_value=None), \
             patch("src.db.database.get_db_connection") as conn_cm, \
             patch("src.subagents.loader.SubagentLoader") as loader_cls, \
             patch("src.services.subagent_identity._get_skill_identity_mode",
                   return_value="visitor_self"):
            conn = MagicMock()
            cursor = MagicMock()
            cursor.fetchone.return_value = None
            conn.cursor.return_value = cursor
            conn_cm.return_value.__enter__.return_value = conn
            loader_cls.return_value.parse_subagent_md.return_value = config
            # 仓库内 subagents/auto-form-filler/SUBAGENT.md 真实存在，is_file 判定走真实路径
            assert resolve_identity_mode("auto-form-filler") == "visitor_self"

    def test_instance_copy_falls_back_to_base_definition(self):
        """副本实例：definitions 查不到时按 tenant_agent_instances.base_agent_id 回溯"""
        from src.services.subagent_identity import resolve_identity_mode

        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   side_effect=[None, {"identity_mode": "visitor_self", "skills": {}}]), \
             patch("src.db.database.get_db_connection") as conn_cm:
            conn = MagicMock()
            cursor = MagicMock()
            cursor.fetchone.return_value = {"base_agent_id": "auto-form-filler-v2"}
            conn.cursor.return_value = cursor
            conn_cm.return_value.__enter__.return_value = conn
            assert resolve_identity_mode("auto-form-filler-v2_ab12") == "visitor_self"

    def test_no_declaration_defaults_to_assignee_proxy(self):
        from src.services.subagent_identity import (
            IDENTITY_MODE_ASSIGNEE_PROXY,
            resolve_identity_mode,
        )

        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   return_value={"identity_mode": None, "skills": {"allowed": []}}):
            assert resolve_identity_mode("some-agent") == IDENTITY_MODE_ASSIGNEE_PROXY

    def test_db_exception_degrades_to_default(self):
        from src.services.subagent_identity import (
            IDENTITY_MODE_DEFAULT,
            resolve_identity_mode,
        )

        with patch("src.db.subagent_definition_db.SubagentDefinitionDB.get_by_agent_id",
                   side_effect=RuntimeError("db down")):
            assert resolve_identity_mode("some-agent") == IDENTITY_MODE_DEFAULT


class TestResolveDeclaredIdentityMode:
    def test_single_declaration(self):
        from src.services.subagent_definition_service import SubagentDefinitionService

        skill = MagicMock(identity_mode="visitor_self")
        registry = MagicMock()
        registry.get_all_skill.return_value = skill
        agent = MagicMock()
        agent.skill_registry = registry

        with patch("src.core.agent.get_master_agent", return_value=agent):
            mode, conflicting = SubagentDefinitionService.resolve_declared_identity_mode(
                {"allowed": ["form-filling-api"]})
        assert mode == "visitor_self"
        assert conflicting == []

    def test_conflicting_declarations(self):
        from src.services.subagent_definition_service import SubagentDefinitionService

        skills = {"form-filling-api": "visitor_self", "pre-sales-api": "assignee_proxy"}
        registry = MagicMock()
        registry.get_all_skill.side_effect = lambda name: MagicMock(identity_mode=skills[name])
        agent = MagicMock()
        agent.skill_registry = registry

        with patch("src.core.agent.get_master_agent", return_value=agent):
            mode, conflicting = SubagentDefinitionService.resolve_declared_identity_mode(
                {"allowed": ["form-filling-api", "pre-sales-api"]})
        assert mode is None
        assert sorted(conflicting) == ["form-filling-api", "pre-sales-api"]

    def test_no_declaration(self):
        from src.services.subagent_definition_service import SubagentDefinitionService

        skill = MagicMock(identity_mode=None)
        registry = MagicMock()
        registry.get_all_skill.return_value = skill
        agent = MagicMock()
        agent.skill_registry = registry

        with patch("src.core.agent.get_master_agent", return_value=agent):
            mode, conflicting = SubagentDefinitionService.resolve_declared_identity_mode(
                {"allowed": ["some-other-skill"]})
        assert mode is None
        assert conflicting == []

    def test_empty_skills(self):
        from src.services.subagent_definition_service import SubagentDefinitionService

        mode, conflicting = SubagentDefinitionService.resolve_declared_identity_mode(None)
        assert mode is None
        assert conflicting == []
        mode, conflicting = SubagentDefinitionService.resolve_declared_identity_mode(
            {"allowed": []})
        assert mode is None
        assert conflicting == []
