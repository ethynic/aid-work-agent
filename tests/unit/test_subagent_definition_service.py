"""技能依赖自动补全（SubagentDefinitionService.apply_skill_requirements）
与 recap 配置保存校验（agent_definitions._validate_recap_config）单元测试"""

import pytest
from types import SimpleNamespace
from fastapi import HTTPException

pytestmark = pytest.mark.unit


class TestValidateRecapConfig:
    def _call(self, recap):
        from src.api.agent_definitions import _validate_recap_config
        _validate_recap_config(recap)

    def test_none_empty_pass(self):
        self._call(None)
        self._call({})
        self._call({"tasks": []})

    def test_valid_task_passes(self):
        self._call({"tasks": [{"name": "external_push", "when": "every_round", "enabled": True}]})

    def test_unknown_name_rejected(self):
        with pytest.raises(HTTPException) as ei:
            self._call({"tasks": [{"name": "no_such_task"}]})
        assert ei.value.status_code == 400
        assert "no_such_task" in ei.value.detail

    def test_invalid_when_rejected(self):
        with pytest.raises(HTTPException) as ei:
            self._call({"tasks": [{"name": "external_push", "when": "daily"}]})
        assert ei.value.status_code == 400
        assert "daily" in ei.value.detail

    def test_missing_name_rejected(self):
        with pytest.raises(HTTPException) as ei:
            self._call({"tasks": [{"when": "every_round"}]})
        assert ei.value.status_code == 400

    def test_tasks_not_list_rejected(self):
        with pytest.raises(HTTPException) as ei:
            self._call({"tasks": "external_push"})
        assert ei.value.status_code == 400


class FakeRegistry:
    def __init__(self, skill):
        self._skill = skill

    def get_all_skill(self, name):
        return self._skill if name == "pre-sales-api" else None


class FakeAgent:
    def __init__(self, skill):
        self.skill_registry = FakeRegistry(skill)


def _fake_skill():
    return SimpleNamespace(
        requires_tools=["http_api"],
        requires_recap=[{"name": "external_push", "when": "every_round"}],
    )


class TestApplySkillRequirements:
    def _call(self, monkeypatch, tools, skills, recap):
        import src.core.agent as core_agent
        monkeypatch.setattr(core_agent, "get_master_agent", lambda: FakeAgent(_fake_skill()))
        from src.services.subagent_definition_service import SubagentDefinitionService
        return SubagentDefinitionService.apply_skill_requirements(tools, skills, recap)

    def test_auto_complete_adds_missing(self, monkeypatch):
        tools, recap, applied = self._call(
            monkeypatch,
            {"inherit": True, "additional": []},
            {"allowed": ["pre-sales-api"]},
            {"tasks": []},
        )
        assert tools["additional"] == ["http_api"]
        assert recap["tasks"] == [{"name": "external_push", "when": "every_round", "enabled": True}]
        assert any("http_api" in s for s in applied)
        assert any("external_push" in s for s in applied)

    def test_existing_recap_not_overridden(self, monkeypatch):
        _, recap, applied = self._call(
            monkeypatch,
            {"inherit": True, "additional": ["http_api"]},
            {"allowed": ["pre-sales-api"]},
            {"tasks": [{"name": "external_push", "when": "every_round", "enabled": False}]},
        )
        # 同名任务已存在：保留管理员设置的 when/enabled，不覆盖
        assert recap["tasks"] == [{"name": "external_push", "when": "every_round", "enabled": False}]
        assert applied == []

    def test_idempotent_second_call_no_change(self, monkeypatch):
        tools1, recap1, _ = self._call(
            monkeypatch,
            None,
            {"allowed": ["pre-sales-api"]},
            None,
        )
        tools2, recap2, applied2 = self._call(monkeypatch, tools1, {"allowed": ["pre-sales-api"]}, recap1)
        assert applied2 == []
        assert tools2 == tools1
        assert recap2 == recap1

    def test_empty_skills_returns_unchanged(self, monkeypatch):
        tools, recap, applied = self._call(
            monkeypatch,
            {"inherit": True, "additional": []},
            {"allowed": []},
            {"tasks": []},
        )
        assert applied == []
        assert tools == {"inherit": True, "additional": []}
        assert recap == {"tasks": []}


class TestValidateIdentityMode:
    """agent_definitions._validate_identity_mode 定版规则"""

    def _skill_mock(self, identity_mode):
        from unittest.mock import MagicMock
        return MagicMock(identity_mode=identity_mode)

    def _patch_registry(self, skill_map):
        """skill_map: {skill_name: identity_mode 或 None}"""
        from unittest.mock import MagicMock, patch

        registry = MagicMock()
        registry.get_all_skill.side_effect = (
            lambda name: MagicMock(identity_mode=skill_map.get(name)) if name in skill_map else None
        )
        agent = MagicMock()
        agent.skill_registry = registry
        return patch("src.core.agent.get_master_agent", return_value=agent)

    def test_auto_apply_from_single_declaration(self):
        from src.api.agent_definitions import _NO_CHANGE, _validate_identity_mode

        with self._patch_registry({"form-filling-api": "visitor_self"}):
            mode, err, _ = _validate_identity_mode(
                {"allowed": ["form-filling-api"]}, None, False)
        assert err is None
        assert mode == "visitor_self"

    def test_no_declaration_no_change(self):
        from src.api.agent_definitions import _NO_CHANGE, _validate_identity_mode

        with self._patch_registry({"some-skill": None}):
            mode, err, _ = _validate_identity_mode(
                {"allowed": ["some-skill"]}, None, False)
        assert err is None
        assert mode is _NO_CHANGE

    def test_explicit_matching_declaration_ok(self):
        from src.api.agent_definitions import _validate_identity_mode

        with self._patch_registry({"form-filling-api": "visitor_self"}):
            mode, err, _ = _validate_identity_mode(
                {"allowed": ["form-filling-api"]}, "visitor_self", True)
        assert err is None
        assert mode == "visitor_self"

    def test_explicit_conflicting_declaration_rejected(self):
        from src.api.agent_definitions import _validate_identity_mode

        with self._patch_registry({"form-filling-api": "visitor_self"}):
            mode, err, _ = _validate_identity_mode(
                {"allowed": ["form-filling-api"]}, "assignee_proxy", True)
        assert mode is None
        assert err and "冲突" in err

    def test_explicit_invalid_value_rejected(self):
        from src.api.agent_definitions import _validate_identity_mode

        mode, err, _ = _validate_identity_mode(None, "owner_proxy", True)
        assert mode is None
        assert err and "非法" in err

    def test_explicit_null_clears_to_auto(self):
        """显式 null（清除）→ 恢复自动推导；无声明时落 None"""
        from src.api.agent_definitions import _validate_identity_mode

        mode, err, _ = _validate_identity_mode(None, None, True)
        assert err is None
        assert mode is None

    def test_conflicting_skill_declarations_rejected(self):
        from src.api.agent_definitions import _validate_identity_mode

        with self._patch_registry({"form-filling-api": "visitor_self",
                                   "pre-sales-api": "assignee_proxy"}):
            mode, err, involved = _validate_identity_mode(
                {"allowed": ["form-filling-api", "pre-sales-api"]}, None, False)
        assert mode is None
        assert err and "冲突" in err
        assert "form-filling-api" in involved and "pre-sales-api" in involved

    def test_no_declaration_explicit_value_accepted(self):
        """无技能声明时管理员可显式指定（身份语义手动定版）"""
        from src.api.agent_definitions import _validate_identity_mode

        with self._patch_registry({"some-skill": None}):
            mode, err, _ = _validate_identity_mode(
                {"allowed": ["some-skill"]}, "visitor_self", True)
        assert err is None
        assert mode == "visitor_self"
