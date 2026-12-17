"""
GLM Flash 模型名别名映射单测

背景：七牛代理（qnaigc.com）只认 z-ai/glm-5.3-flash，智谱直连认 GLM-5.3-Flash。
2026-12-15 的修复只挂了 chat_direct(use_glm_alias=True)，2026-12-17 企微标定走
gateway.chat -> _call_with_pool -> _build_provider 链路再度踩坑（model_not_found）。

修复设计：映射统一收口在 gateway._build_provider（所有 provider 构建路径的唯一
 choke 点），计费模型名不变（zhipu 解析响应不带 model 字段，调用方回退
gateway.get_model_name()）；客户端白名单/简历 VL 白名单放行别名拼写并归一。
"""

from unittest.mock import patch

import pytest

from src.config.settings import settings as _settings


class TestGlmRequestModel:
    """glm_request_model 映射规则"""

    def test_zhipu_plain_name_maps_to_configured_alias(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("zhipu", "GLM-5.3-Flash") == "z-ai/glm-5.3-flash"

    def test_zhipu_plain_name_lowercase_also_maps(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("zhipu", "glm-5.3-flash") == "z-ai/glm-5.3-flash"

    def test_zhipu_alias_name_passthrough(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("zhipu", "z-ai/glm-5.3-flash") == "z-ai/glm-5.3-flash"

    def test_zhipu_direct_config_keeps_plain_name(self, monkeypatch):
        # 智谱直连（configured 非 z-ai 别名）：plain 名不映射
        monkeypatch.setattr(_settings.llm.zhipu, "model", "GLM-5.3-Flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("zhipu", "GLM-5.3-Flash") == "GLM-5.3-Flash"

    def test_other_provider_never_maps(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("qwen", "GLM-5.3-Flash") == "GLM-5.3-Flash"

    def test_zhipu_other_model_never_maps(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import glm_request_model
        assert glm_request_model("zhipu", "glm-5.3-flashx") == "glm-5.3-flashx"


class TestBuildProviderMapping:
    """_build_provider 收口：zhipu 分支应用 glm_request_model"""

    def test_zhipu_plain_name_mapped_at_build(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import _build_provider
        provider = _build_provider("zhipu", "fake-key", model="GLM-5.3-Flash")
        assert provider.model == "z-ai/glm-5.3-flash"

    def test_zhipu_alias_name_builds_as_is(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import _build_provider
        provider = _build_provider("zhipu", "fake-key", model="z-ai/glm-5.3-flash")
        assert provider.model == "z-ai/glm-5.3-flash"

    def test_zhipu_none_model_falls_back_to_configured(self, monkeypatch):
        monkeypatch.setattr(_settings.llm.zhipu, "model", "z-ai/glm-5.3-flash")
        from src.llm.gateway import _build_provider
        provider = _build_provider("zhipu", "fake-key", model=None)
        assert provider.model == "z-ai/glm-5.3-flash"

    def test_zhipu_direct_config_builds_plain(self, monkeypatch):
        # 智谱直连配置：plain 名原样构建（直连端点认识）
        monkeypatch.setattr(_settings.llm.zhipu, "model", "GLM-5.3-Flash")
        from src.llm.gateway import _build_provider
        provider = _build_provider("zhipu", "fake-key", model="GLM-5.3-Flash")
        assert provider.model == "GLM-5.3-Flash"


class TestCanonicalClientModel:
    """client_routes 白名单入口的别名归一"""

    def test_alias_normalized(self):
        from src.api.client_routes import _canonical_client_model
        assert _canonical_client_model("z-ai/glm-5.3-flash") == "GLM-5.3-Flash"
        assert _canonical_client_model("Z-AI/GLM-5.3-FLASH") == "GLM-5.3-Flash"
        assert _canonical_client_model(" z-ai/glm-5.3-flash ") == "GLM-5.3-Flash"

    def test_canonical_and_other_names_unchanged(self):
        from src.api.client_routes import _canonical_client_model
        assert _canonical_client_model("GLM-5.3-Flash") == "GLM-5.3-Flash"
        assert _canonical_client_model("kimi-k3") == "kimi-k3"

    def test_none_and_empty_unchanged(self):
        from src.api.client_routes import _canonical_client_model
        assert _canonical_client_model(None) is None
        assert _canonical_client_model("") == ""

    def test_get_model_gateway_accepts_alias(self, monkeypatch):
        # 白名单 + 价目查询 + 网关冻结名全落 GLM-5.3-Flash（价目行 mock 返回非零单价）
        from src.api import client_routes
        monkeypatch.setitem(client_routes.CLIENT_MODEL_PROVIDER_MAP, "GLM-5.3-Flash", "zhipu")
        price = {"input_price_per_m": "1", "output_price_per_m": "2"}
        with patch("src.db.models.TokenCostPriceDB.get_by_model_name", return_value=price):
            client_routes._model_gateways.clear()
            gateway = client_routes._get_model_gateway("z-ai/glm-5.3-flash")
            assert gateway.get_model_name() == "GLM-5.3-Flash"
        client_routes._model_gateways.clear()


class TestResumeVLModelSpecAlias:
    """简历 VL 白名单入口的别名归一"""

    def test_alias_spec_with_provider_prefix_normalized(self):
        from src.services.resume_vl_service import _canonical_glm_flash_spec
        assert _canonical_glm_flash_spec("zhipu/z-ai/glm-5.3-flash") == "zhipu/GLM-5.3-Flash"

    def test_alias_spec_without_prefix_normalized(self):
        from src.services.resume_vl_service import _canonical_glm_flash_spec
        assert _canonical_glm_flash_spec("z-ai/glm-5.3-flash") == "GLM-5.3-Flash"

    def test_other_spec_unchanged(self):
        from src.services.resume_vl_service import _canonical_glm_flash_spec
        assert _canonical_glm_flash_spec("zhipu/GLM-5.3-Flash") == "zhipu/GLM-5.3-Flash"
        assert _canonical_glm_flash_spec("zhipu/glm-5.3-flashx") == "zhipu/glm-5.3-flashx"

    def test_resolve_model_spec_accepts_alias(self):
        from src.services.resume_vl_service import resolve_model_spec, ResumeVLModelError
        provider, model = resolve_model_spec("zhipu/z-ai/glm-5.3-flash")
        assert (provider, model) == ("zhipu", "GLM-5.3-Flash")

    def test_resolve_model_spec_still_rejects_unlisted(self):
        from src.services.resume_vl_service import resolve_model_spec, ResumeVLModelError
        with pytest.raises(ResumeVLModelError):
            resolve_model_spec("zhipu/glm-5.3-flashx")
