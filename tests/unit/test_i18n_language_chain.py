"""DB 语言链解析与提示词语言规则单元测试（i18n 设计 §3.2/§6，2026-12-01 P3）。

覆盖：
- locale_resolver 三条链（作用域 A / 作用域 B / agent 默认链）的优先级与 fail-open
- set_locale_scoped/reset_locale 作用域恢复
- PromptSources 语言跟随规则的拼装位置（租户定制需求之前，保证 extra_prompt 可覆盖）
"""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.core import i18n
from src.services.locale_resolver import (
    locale_display_name,
    resolve_agent_default_locale,
    resolve_agent_locale,
    resolve_tenant_locale,
    resolve_user_locale,
)


class _FakeCursor:
    """按 SQL 目标表返回预设行的假 cursor"""

    def __init__(self, rows_by_table):
        self.rows_by_table = rows_by_table
        self._pending = None

    def execute(self, sql, params=None):
        sql_l = sql.lower()
        if "from users" in sql_l:
            self._pending = self.rows_by_table.get("users")
        elif "tenant_agent_instances" in sql_l:
            self._pending = self.rows_by_table.get("instance")
        elif "from tenants" in sql_l:
            self._pending = self.rows_by_table.get("tenants")
        else:
            self._pending = None

    def fetchone(self):
        row = self._pending
        self._pending = None
        return row

    def fetchall(self):
        return []


class _FakeConn:
    def __init__(self, rows_by_table):
        self._cursor = _FakeCursor(rows_by_table)

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _patch_db(rows_by_table):
    return patch(
        "src.db.database.get_db_connection",
        side_effect=lambda: _FakeConn(rows_by_table),
    )


class TestResolveUserLocale:
    """作用域 A：users.locale > tenants.default_locale > zh-CN"""

    def test_user_pref_wins(self):
        with _patch_db({"users": {"locale": "en"}, "tenants": {"default_locale": "zh-CN"}}):
            assert resolve_user_locale("u1", "t1") == "en"

    def test_tenant_default_when_no_user_pref(self):
        with _patch_db({"users": {"locale": None}, "tenants": {"default_locale": "en"}}):
            assert resolve_user_locale("u1", "t1") == "en"

    def test_unsupported_user_value_falls_to_tenant(self):
        with _patch_db({"users": {"locale": "ja"}, "tenants": {"default_locale": "en"}}):
            assert resolve_user_locale("u1", "t1") == "en"

    def test_defaults_to_zh(self):
        with _patch_db({}):
            assert resolve_user_locale("u1", "t1") == "zh-CN"

    def test_db_error_fail_open(self):
        with patch(
            "src.db.database.get_db_connection", side_effect=RuntimeError("db down")
        ):
            assert resolve_user_locale("u1", "t1") == "zh-CN"


class TestResolveAgentLocale:
    """作用域 B：users.locale > agent 默认 > 租户默认 > zh-CN"""

    def test_user_pref_wins_over_agent(self):
        with _patch_db({
            "users": {"locale": "zh-CN"},
            "instance": {"default_locale": "en"},
            "tenants": {"default_locale": "en"},
        }):
            assert resolve_agent_locale("u1", "t1", "agent-1") == "zh-CN"

    def test_agent_default_beats_tenant(self):
        with _patch_db({
            "users": {"locale": None},
            "instance": {"default_locale": "en"},
            "tenants": {"default_locale": "zh-CN"},
        }):
            assert resolve_agent_locale("u1", "t1", "agent-1") == "en"

    def test_no_instance_falls_to_tenant(self):
        with _patch_db({"users": {"locale": None}, "tenants": {"default_locale": "en"}}):
            assert resolve_agent_locale("u1", "t1", "agent-1") == "en"

    def test_no_agent_id_skips_instance(self):
        with _patch_db({"users": {"locale": None}, "tenants": {"default_locale": "en"}}):
            assert resolve_agent_locale("u1", "t1", None) == "en"

    def test_db_error_fail_open(self):
        with patch(
            "src.db.database.get_db_connection", side_effect=RuntimeError("db down")
        ):
            assert resolve_agent_locale("u1", "t1", "agent-1") == "zh-CN"


class TestResolveAgentDefaultLocale:
    """agent 默认链（LLM 回复兜底）：实例 > 租户 > zh-CN，不含用户偏好"""

    def test_instance_beats_tenant(self):
        with _patch_db({
            "instance": {"default_locale": "en"},
            "tenants": {"default_locale": "zh-CN"},
            "users": {"locale": "zh-CN"},
        }):
            assert resolve_agent_default_locale("t1", "agent-1") == "en"

    def test_tenant_only(self):
        with _patch_db({"tenants": {"default_locale": "en"}}):
            assert resolve_agent_default_locale("t1", "agent-1") == "en"

    def test_defaults_zh(self):
        with _patch_db({}):
            assert resolve_agent_default_locale("t1", "agent-1") == "zh-CN"


class TestResolveTenantLocale:
    def test_tenant_default(self):
        with _patch_db({"tenants": {"default_locale": "en"}}):
            assert resolve_tenant_locale("t1") == "en"

    def test_defaults_zh(self):
        with _patch_db({}):
            assert resolve_tenant_locale("t1") == "zh-CN"


class TestScopedLocale:
    """set_locale_scoped/reset_locale：入口 set、finally reset 恢复原值"""

    def test_scoped_set_and_reset(self):
        i18n.clear_locale()
        token = i18n.set_locale_scoped("en")
        try:
            assert i18n.get_locale() == "en"
            # 嵌套作用域：内层恢复到外层值
            inner = i18n.set_locale_scoped("zh-CN")
            i18n.reset_locale(inner)
            assert i18n.get_locale() == "en"
        finally:
            i18n.reset_locale(token)
        assert i18n.get_locale() == "zh-CN"

    def test_display_name(self):
        assert locale_display_name("zh-CN") == "简体中文"
        assert locale_display_name("en-US") == "English"
        assert locale_display_name(None) == "简体中文"


class TestLanguageRuleInPrompt:
    """语言跟随规则拼装位置：租户定制需求之前（extra_prompt 可显式覆盖）"""

    def _make_sources(self):
        from src.models.subagent import SubagentConfig
        from src.services.agent_runner.runtime.prompt_sources import PromptSources
        from src.core.agent_engine.contracts import AgentMode

        config = SubagentConfig(
            name="数据分析",
            dir_name="data-analysis",
            description="数据分析",
            system_prompt="BASE",
            from_db=False,
        )
        return PromptSources(
            mode=AgentMode.SUBAGENT, subagent_config=config, tenant_id="t1",
            skill_registry=None, style_manager=None, prompt_manager=None,
            tool_controls=None, subagent_registry=None,
            tools=lambda: [], available_subagents=[], usage_guides=lambda: "",
        )

    def test_rule_before_extra_prompt(self):
        from contextlib import ExitStack

        sources = self._make_sources()
        captured = {}

        def fake_base(self, include_delegation=True, subagent_constraint="", user=None):
            captured["constraint"] = subagent_constraint
            return "BASEPROMPT"

        with ExitStack() as stack:
            stack.enter_context(patch.object(
                type(sources), "_build_base_system_prompt", fake_base))
            stack.enter_context(patch.object(
                type(sources), "_load_knowledge_sources", lambda self: []))
            stack.enter_context(patch.object(
                type(sources), "_load_extra_md", lambda self: "EXTRA"))
            stack.enter_context(patch.object(
                type(sources), "_load_template_files", lambda self: []))
            stack.enter_context(patch(
                "src.services.locale_resolver.resolve_agent_default_locale",
                return_value="en"))
            sources._build_system_prompt(user=None)

        constraint = captured["constraint"]
        rule_idx = constraint.find("## 语言要求")
        extra_idx = constraint.find("## 租户定制需求")
        assert rule_idx != -1 and extra_idx != -1
        assert rule_idx < extra_idx
        # agent 默认链解析为 en 时兜底语言写进规则
        assert "English" in constraint

    def test_master_mode_appends_rule(self):
        from src.core.agent_engine.contracts import AgentMode
        from src.services.agent_runner.runtime.prompt_sources import PromptSources

        sources = PromptSources(
            mode=AgentMode.MASTER, subagent_config=None, tenant_id="t1",
            skill_registry=None, style_manager=None, prompt_manager=None,
            tool_controls=None, subagent_registry=None,
            tools=lambda: [], available_subagents=[], usage_guides=lambda: "",
        )
        with patch.object(
            type(sources), "_build_base_system_prompt",
            lambda self, include_delegation=True, subagent_constraint="", user=None: "BASEPROMPT",
        ), patch("src.services.locale_resolver.resolve_agent_default_locale",
                 return_value="zh-CN"):
            result = sources._build_system_prompt(user=None)
        assert result.startswith("BASEPROMPT")
        assert "## 语言要求" in result
        assert "简体中文" in result
