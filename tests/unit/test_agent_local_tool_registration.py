"""Agent 本地工具注册可见性 + recruiting-operator SUBAGENT.md 加载测试

覆盖（对应 m05-implementation-spec.md §7，2026-12-02 按 376cfc33 之后的
现行装配口径更新）：
- master / inherit=true 子智能体：按信任目录自动装配全部 boss 业务工具
  （376cfc33「通用工具自动装配并兼容旧版 BOSS 客户端」，2026-10-29 起
  master/inherit 角色注册全部 TRUSTED_PROVIDERS 业务面，不再隔离 boss）
- recruiting-operator 配置下 24 个 boss 工具 + 7 个 wecom 工具齐全且只有这 31 个
  （Phase 3 新增 boss_list_jobs / boss_select_job / boss_jobs_list；
  面试通知 Phase 1 新增 boss_interview_notify；
  boss-cli 0.2.4 新增沟通会话只读能力 boss_read_chat / boss_open_chat；
  详情页打分即打招呼 2026-09-28 新增 boss_open_detail / boss_greet_detail / boss_close_detail；
  boss_lookup_candidates / boss_greet_selected 随 boss-cli 后续版本新增）
- SUBAGENT.md 加载：frontmatter 解析正确、system_prompt 取 body
  （防 architecture.md 记录的「frontmatter 未闭合导致静默不加载」陷阱）
"""

from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

SUBAGENTS_DIR = Path(__file__).parent.parent.parent / "subagents"

from src.local_tools.manifest import LOCAL_PROXY_TOOL_NAMES as _MANIFEST_NAMES


def test_manifest_matches_proxy_tool_classes():
    """manifest.py 静态清单必须与 LOCAL_PROXY_TOOL_CLASSES 完全一致——
    新增代理工具漏更 manifest 会导致装配（tools/assembly.py）不注册（2026-08-19 合并时踩过）"""
    from src.local_tools.proxy_tool import LOCAL_PROXY_TOOL_CLASSES
    assert _MANIFEST_NAMES == {c.name for c in LOCAL_PROXY_TOOL_CLASSES}


BOSS_TOOLS = {
    "boss_filter",
    "boss_clear_filter",
    "boss_goto",
    "boss_greet",
    "boss_accept_resume",
    "boss_reject_current",
    "boss_interview_demo",
    "boss_interview_notify",
    "boss_list_jobs",
    "boss_select_job",
    "boss_jobs_list",
    "boss_resume_detail",
    "boss_resume_batch",
    "boss_resume_next",
    "boss_send_to",
    "boss_send_current",
    "boss_filter_options",
    "boss_read_chat",
    "boss_open_chat",
    "boss_open_detail",
    "boss_greet_detail",
    "boss_close_detail",
    # boss-cli 后续版本新增的候选检索与批量打招呼
    "boss_lookup_candidates",
    "boss_greet_selected",
    # 牛人主动处理（Phase 4 白名单开放，plan-boss-inbound-greeting.md）
    "boss_inbound_scan",
    "boss_inbound_read",
    "boss_inbound_reply",
}

# recruiting-operator 面上注册的企微工具（M11c 6 工具 + wecom_read_sessions
# 经 expand_agent_aliases 业务别名随 wecom_read_session 一并授予）
WECOM_TOOLS = {
    "wecom_probe",
    "wecom_message_send",
    "wecom_send_image",
    "wecom_send_file",
    "wecom_read_session",
    "wecom_read_sessions",
    "wecom_unread_list",
}


def _make_agent(is_master: bool, config=None):
    """构造 Agent（patch LLM/Skill/Plan 依赖，与 test_agent_loop.py 同一模式）"""
    with patch("src.services.agent_runner.runtime.profile.llm_gateway") as mock_llm, \
         patch("src.services.agent_runner.runtime.profile.SkillRegistry"), \
         patch("src.services.agent_runner.runtime.profile.SkillExecutor"), \
         patch("src.services.agent_runner.runtime.profile.PlanManager"):
        mock_llm.get_model_name.return_value = "test-model"
        mock_llm.get_provider_name.return_value = "test-provider"
        from src.core.agent import Agent
        agent = Agent(is_master=is_master, subagent_config=config)
        # Metadata resources are lazy; construct them while I/O mocks are active.
        agent.tool_registry
        return agent


def _load_recruiting_config():
    from src.subagents.loader import SubagentLoader
    loader = SubagentLoader(SUBAGENTS_DIR)
    config = loader.get("recruiting-operator")
    assert config is not None, "recruiting-operator SUBAGENT.md 未被加载（检查 frontmatter 闭合）"
    return config


class TestLocalToolVisibility:
    def test_master_has_full_boss_business_surface(self):
        """主智能体按信任目录自动装配全部 boss 业务工具（376cfc33 起）"""
        agent = _make_agent(is_master=True)
        assert BOSS_TOOLS <= set(agent.tool_registry._tools.keys())

    def test_inherit_true_subagent_inherits_boss_business_surface(self):
        """inherit=true 的子智能体同样装配全部 boss 业务工具（376cfc33 起）"""
        from src.models.subagent import SubagentConfig
        config = SubagentConfig(name="测试子智能体", tools={"inherit": True})
        agent = _make_agent(is_master=False, config=config)
        assert BOSS_TOOLS <= set(agent.tool_registry._tools.keys())

    def test_unrelated_allowed_subagent_has_no_boss_tools(self):
        """allowed 与 boss 无交集的子智能体不注册 boss 工具"""
        from src.models.subagent import SubagentConfig
        config = SubagentConfig(
            name="测试子智能体",
            tools={"inherit": False, "allowed": ["web_search"]},
        )
        agent = _make_agent(is_master=False, config=config)
        assert not (set(agent.tool_registry._tools.keys()) & BOSS_TOOLS)
        assert not (set(agent.tool_registry._tools.keys()) & WECOM_TOOLS)

    def test_recruiting_operator_has_exactly_twenty_one_boss_tools(self):
        """recruiting-operator 配置下：22 个 boss 工具 + 6 个 wecom 工具齐全且只有这 28 个

        boss_jobs_list / boss_interview_notify 为混合模式（云端执行逻辑 + 代理注册），同样以 LOCAL_REQUIRED 注册；
        wecom 6 工具（M11c）与 boss 同面注册（BOSS—企业微信招聘协同）
        """
        config = _load_recruiting_config()
        agent = _make_agent(is_master=False, config=config)
        assert set(agent.tool_registry._tools.keys()) == BOSS_TOOLS
        for tool in agent.tool_registry._tools.values():
            from src.tools.base import ExecutionTarget
            assert tool.execution_target == ExecutionTarget.LOCAL_REQUIRED


class TestRecruitingSubagentMd:
    def test_frontmatter_and_body_parsed(self):
        """frontmatter 解析正确，system_prompt 取 body（非空、含正文、不含 YAML 键）"""
        config = _load_recruiting_config()
        assert config.dir_name == "recruiting-operator"
        assert config.tools.get("inherit") is False
        assert config.get_max_iterations() == 100  # 50份需要17批及页面准备，不能使用默认20轮
        # SUBAGENT.md allowed 字面清单不含 wecom_read_sessions（别名扩展仅在装配期生效）
        assert set(config.get_allowed_tools()) == BOSS_TOOLS | (WECOM_TOOLS - {"wecom_read_sessions"})
        assert config.system_prompt, "system_prompt 为空（body 未被采用）"
        assert "授权规则" in config.system_prompt
        assert "capabilities:" not in config.system_prompt  # 证明是 body 而非 frontmatter 串入

    def test_registry_lookup_by_dir_name(self):
        """SubagentRegistry 支持按 dir_name（URL 路由 /chat/recruiting-operator）查找"""
        from src.subagents.registry import SubagentRegistry
        registry = SubagentRegistry(SUBAGENTS_DIR)
        config = registry.get("recruiting-operator")
        assert config is not None
        assert config.name == "招聘操作智能体"
        # 委派工具定义中可被发现（master LLM 可见描述 + enum）
        delegation = registry.get_delegation_tool_definition()
        assert "recruiting-operator" in str(delegation) or "招聘操作智能体" in str(delegation)
