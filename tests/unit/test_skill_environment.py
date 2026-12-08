"""skill_environment 环境注入单元测试（重点：AID_WEB_BASE_URL 注入）。

2026-12-08 事故修复：技能脚本需要前端入口域名拼用户可点的绝对链接
（record_page_url），LLM 引用相对路径时自拼 www.aidingyi.cn 落到官网 404。
"""

import pytest

from src.core.skill_environment import _bind_web_base_url, base_environment

pytestmark = pytest.mark.unit


def _set_public_base_url(monkeypatch, value):
    from src.config.settings import settings
    monkeypatch.setattr(settings.app, "public_base_url", value, raising=False)


class TestBindWebBaseUrl:
    def test_injects_from_public_base_url(self, monkeypatch):
        _set_public_base_url(monkeypatch, "https://agent.aidingyi.cn/")
        env = {}
        _bind_web_base_url(env)
        assert env["AID_WEB_BASE_URL"] == "https://agent.aidingyi.cn"

    def test_strips_trailing_slash(self, monkeypatch):
        _set_public_base_url(monkeypatch, "https://nuodu.example.com///")
        env = {}
        _bind_web_base_url(env)
        assert env["AID_WEB_BASE_URL"] == "https://nuodu.example.com"

    def test_empty_config_no_injection(self, monkeypatch):
        # 未配置时不注入，脚本端走 PUBLIC_BASE_URL / 默认值兜底
        _set_public_base_url(monkeypatch, "")
        env = {}
        _bind_web_base_url(env)
        assert "AID_WEB_BASE_URL" not in env

    def test_existing_value_not_overwritten(self, monkeypatch):
        _set_public_base_url(monkeypatch, "https://agent.aidingyi.cn")
        env = {"AID_WEB_BASE_URL": "https://agent2.aidingyi.cn"}
        _bind_web_base_url(env)
        assert env["AID_WEB_BASE_URL"] == "https://agent2.aidingyi.cn"

    def test_base_environment_carries_injection(self, monkeypatch):
        _set_public_base_url(monkeypatch, "https://agent.aidingyi.cn")
        monkeypatch.delenv("AID_WEB_BASE_URL", raising=False)
        env = base_environment()
        assert env["AID_WEB_BASE_URL"] == "https://agent.aidingyi.cn"

    def test_identity_names_still_stripped(self, monkeypatch):
        # 注入逻辑不得影响 bind_identity 的身份剥离语义（回归防护）
        from src.core.skill_environment import bind_identity
        monkeypatch.delenv("AID_TENANT_ID", raising=False)
        env = {"AID_TENANT_ID": "tenant_from_env"}
        bind_identity(env, tenant_id="tenant_ctx")
        assert env["AID_TENANT_ID"] == "tenant_ctx"
