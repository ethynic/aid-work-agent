"""联网搜索代理单测（POST /api/client/v1/web-search，设计文档 §2.2.5）。

全 mock（搜索 provider / 台账 DB），不起服务、不发真实搜索请求。覆盖：
- 鉴权：无/坏令牌 401，合法 binding 才进入
- 参数校验：query 空/超长、include_domains 非纯域名 → 400 SEARCH_REQUEST_INVALID
  且不调 provider 不计费；pydantic 层（max_results 越界 / search_depth 非法 / 域名超 3 个）
  保持 FastAPI 默认 422
- 余额预检：余额 0 → 402 且不调 provider
- provider 失败 → 502 SEARCH_PROVIDER_ERROR 不计费
- provider 成功 → 固定扣费 credit_cost_override=settings.client.web_search_credit_cost，
  model=web_search、stage 为可读名称（无/有 include_domains 两个名称，
  见 src/services/association_billing_stage.py），results 透传五个字段（title/url/content/score/source，
  source 缺省空串），billing 原样返回台账结果
- 零结果同样扣费；计费落库异常不吞
- SearchRequest 参数透传（keyword 去空白 / max_results / include_domains 规范化 /
  search_depth / topic / include_answer / time_range / exclude_domains）
- provider 名取自 settings.client.web_search_provider（默认 deepseek），不是
  settings.tools.search.provider
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import client_routes

pytestmark = [pytest.mark.unit, pytest.mark.api]


# provider 成功 payload：结果项带附加键（content_kind/authority），断言被丢弃；
# source（DeepSeek site_name，判断协会官网的关键信号）透传
SUCCESS_PAYLOAD = {
    "success": True,
    "provider": "deepseek",
    "results": [
        {
            "title": "中国钢铁工业协会",
            "url": "https://www.chinaisa.org.cn",
            "content": "官网首页",
            "score": 2.5,
            "content_kind": "snippet",
            "source": "chinaisa",
            "authority": 3,
        },
        {
            "title": "协会简介",
            "url": "https://www.chinaisa.org.cn/xhjj/",
            "content": "协会概况",
            "score": 1.8,
        },
    ],
    "count": 2,
    "message": "找到2条相关结果（DeepSeek搜索）",
    "truncated": False,
    "applied_filters": {"include_domains": []},
}


def _binding(balance: float = 100.0) -> SimpleNamespace:
    return SimpleNamespace(
        binding_id="cb_ws",
        tenant_id="tenant_ws",
        client_name="association-cli",
        tenant={"credit_balance": balance},
    )


class _FakeProvider:
    """记录 SearchRequest 调用参数，按序返回 payload（Exception=该次抛出）。"""

    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = []

    async def search(self, request):
        self.calls.append(request)
        payload = self.payloads[len(self.calls) - 1]
        if isinstance(payload, Exception):
            raise payload
        return payload


def _usage_db_mock(charged: float = 0.2) -> MagicMock:
    """mock ClientUsageLogDB：record_llm_usage 返回固定台账三元组。"""
    db = MagicMock()
    db.record_llm_usage.return_value = {
        "raw_credit_cost": charged, "credit_cost": charged, "balance_after": 99.8,
    }
    return db


@pytest.fixture
def api(monkeypatch):
    """仅挂 client_routes 路由的 app；Bearer test-token 返回合法 binding。"""
    binding = _binding()
    monkeypatch.setattr(
        client_routes, "verify_client_token",
        lambda token: binding if token == "test-token" else None,
    )
    app = FastAPI()
    app.include_router(client_routes.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, binding=binding)


def _post(api, body: dict, token: str = "test-token"):
    return api.client.post(
        "/api/client/v1/web-search", json=body,
        headers={"Authorization": f"Bearer {token}"},
    )


def _run(api, monkeypatch, payloads, settings_ns=None):
    """接管 create_provider / ClientUsageLogDB，可选替换 client_routes.settings。"""
    provider = _FakeProvider(payloads)
    names: list[str] = []

    def _factory(name, settings):
        names.append(name)
        return provider

    usage_db = _usage_db_mock()
    monkeypatch.setattr(client_routes, "create_provider", _factory)
    monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)
    if settings_ns is not None:
        monkeypatch.setattr(client_routes, "settings", settings_ns)
    return SimpleNamespace(provider=provider, usage_db=usage_db, names=names)


# ============== 鉴权 ==============

class TestWebSearchAuth:

    def test_missing_or_bad_token_unauthorized(self, api, monkeypatch):
        """无 Authorization 头 / 坏 token → 401，不创建 provider、不计费"""
        provider = MagicMock()
        usage_db = MagicMock()
        monkeypatch.setattr(client_routes, "create_provider", provider)
        monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)

        resp = api.client.post("/api/client/v1/web-search", json={"query": "测试"})
        assert resp.status_code == 401
        resp = _post(api, {"query": "测试"}, token="bad-token")
        assert resp.status_code == 401
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()


# ============== 参数校验 ==============

class TestWebSearchValidation:

    def _block(self, api, monkeypatch):
        provider = MagicMock()
        usage_db = MagicMock()
        monkeypatch.setattr(client_routes, "create_provider", provider)
        monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)
        return provider, usage_db

    @pytest.mark.parametrize("query", ["", "   ", "x" * 101])
    def test_invalid_query_rejected_400(self, api, monkeypatch, query):
        """query 去首尾空白后为空 / 超过 100 字符 → 400 SEARCH_REQUEST_INVALID"""
        provider, usage_db = self._block(api, monkeypatch)
        resp = _post(api, {"query": query})
        assert resp.status_code == 400
        assert "SEARCH_REQUEST_INVALID" in resp.json()["detail"]
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()

    def test_query_length_boundary_100_ok(self, api, monkeypatch):
        """恰好 100 字符放行（1–100 闭区间）"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {"query": "协" * 100})
        assert resp.status_code == 200
        assert run.provider.calls[0].keyword == "协" * 100

    def test_non_pure_domain_rejected_400(self, api, monkeypatch):
        """include_domains 含协议+路径（https://x.com/a）→ 400，不调 provider 不计费"""
        provider, usage_db = self._block(api, monkeypatch)
        resp = _post(api, {"query": "协会官网", "include_domains": ["https://x.com/a"]})
        assert resp.status_code == 400
        assert "SEARCH_REQUEST_INVALID" in resp.json()["detail"]
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()

    def test_too_many_domains_rejected_422(self, api, monkeypatch):
        """include_domains 超过 3 个：pydantic 层 422（FastAPI 默认，不重复造校验）"""
        provider, usage_db = self._block(api, monkeypatch)
        resp = _post(api, {"query": "q", "include_domains": ["a.com", "b.com", "c.com", "d.com"]})
        assert resp.status_code == 422
        provider.assert_not_called()

    def test_max_results_out_of_range_rejected_422(self, api, monkeypatch):
        """max_results=11 越界：pydantic 层 422"""
        provider, usage_db = self._block(api, monkeypatch)
        resp = _post(api, {"query": "协会官网", "max_results": 11})
        assert resp.status_code == 422
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()

    def test_invalid_search_depth_rejected_422(self, api, monkeypatch):
        """search_depth 非法字面量：pydantic 层 422"""
        provider, _ = self._block(api, monkeypatch)
        resp = _post(api, {"query": "协会官网", "search_depth": "deep"})
        assert resp.status_code == 422
        provider.assert_not_called()


# ============== 余额预检 / provider 失败 ==============

class TestWebSearchPrecheckAndFailure:

    def test_zero_balance_blocked_402(self, api, monkeypatch):
        """余额 0：402 NO_CREDIT，不创建 provider、不计费

        与 test_client_session_history.py 一致走路由函数直调（免起 HTTP 栈的
        单元级断言）；真实 ASGI 响应渲染路径由下一条 TestClient 用例覆盖。
        """
        from fastapi import HTTPException

        from src.api.client_routes import WebSearchRequest, web_search

        provider = MagicMock()
        usage_db = MagicMock()
        monkeypatch.setattr(client_routes, "create_provider", provider)
        monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)

        with pytest.raises(HTTPException) as ei:
            asyncio.run(web_search(WebSearchRequest(query="协会官网"), binding=_binding(balance=0.0)))
        assert ei.value.status_code == 402
        assert ei.value.detail == "NO_CREDIT"
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()

    def test_zero_balance_402_over_http(self, api, monkeypatch):
        """回归（真实 ASGI 响应路径）：/web-search 余额 0 → 402，JSON detail=NO_CREDIT

        X-Reason 改 ASCII 前，中文 header 值在 Starlette init_headers latin-1 编码
        时抛 UnicodeEncodeError，客户端实收 500。
        """
        provider = MagicMock()
        usage_db = MagicMock()
        monkeypatch.setattr(client_routes, "create_provider", provider)
        monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)
        api.binding.tenant["credit_balance"] = 0.0

        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 402
        assert resp.json()["detail"] == "NO_CREDIT"
        provider.assert_not_called()
        usage_db.record_llm_usage.assert_not_called()

    def test_unknown_provider_502(self, api, monkeypatch):
        """create_provider 返回 None（配置了未注册 provider）→ 502，不计费"""
        usage_db = MagicMock()
        monkeypatch.setattr(client_routes, "create_provider", lambda name, settings: None)
        monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)

        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 502
        assert "SEARCH_PROVIDER_ERROR" in resp.json()["detail"]
        usage_db.record_llm_usage.assert_not_called()

    def test_provider_failure_502_no_billing(self, api, monkeypatch):
        """provider success=False → 502 detail 以 SEARCH_PROVIDER_ERROR: 开头，不计费"""
        run = _run(api, monkeypatch, [
            {"success": False, "error": "DeepSeek搜索请求超时，请稍后重试", "debug": "timeout"},
        ])
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 502
        assert resp.json()["detail"].startswith("SEARCH_PROVIDER_ERROR:")
        assert "超时" in resp.json()["detail"]
        assert len(run.provider.calls) == 1  # 只调用一次，不重试
        run.usage_db.record_llm_usage.assert_not_called()


# ============== 成功 + 固定计费 ==============

class TestWebSearchSuccessBilling:

    def test_success_fixed_billing_and_response_shape(self, api, monkeypatch):
        """成功：固定 0.2 积分落账（stage/model=web_search），results 只透传四字段"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {"query": "中国钢铁工业协会 官网", "association": "中国钢铁工业协会"})
        assert resp.status_code == 200

        body = resp.json()
        assert body["query"] == "中国钢铁工业协会 官网"
        assert body["provider"] == "deepseek"
        assert body["count"] == 2
        assert body["results"] == [
            {"title": "中国钢铁工业协会", "url": "https://www.chinaisa.org.cn",
             "content": "官网首页", "score": 2.5, "source": "chinaisa"},
            {"title": "协会简介", "url": "https://www.chinaisa.org.cn/xhjj/",
             "content": "协会概况", "score": 1.8, "source": ""},
        ]
        # billing 原样返回台账三元组
        assert body["billing"] == {"raw_credit_cost": 0.2, "credit_cost": 0.2, "balance_after": 99.8}

        kwargs = run.usage_db.record_llm_usage.call_args.kwargs
        from src.services.association_billing_stage import WEB_SEARCH

        assert kwargs["credit_cost_override"] == 0.2
        assert kwargs["stage"] == WEB_SEARCH  # 无 include_domains：联网搜索协会官网
        assert kwargs["model"] == "web_search"
        assert kwargs["association_name"] == "中国钢铁工业协会"
        assert kwargs["usage"] == {}
        assert kwargs["provider"] == "deepseek"
        assert kwargs["detail"]["query"] == "中国钢铁工业协会 官网"
        assert kwargs["detail"]["result_count"] == 2
        assert kwargs["detail"]["search_depth"] == "basic"
        assert run.usage_db.record_llm_usage.call_count == 1

    def test_include_domains_billed_as_in_site_search_stage(self, api, monkeypatch):
        """带 include_domains（限定官网域名）→ stage 为「官网内搜索领导页」"""
        from src.services.association_billing_stage import WEB_SEARCH_IN_SITE

        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {
            "query": "测试协会 秘书长 组织机构 领导",
            "include_domains": ["example.org"],
        })
        assert resp.status_code == 200
        kwargs = run.usage_db.record_llm_usage.call_args.kwargs
        assert kwargs["stage"] == WEB_SEARCH_IN_SITE
        assert kwargs["model"] == "web_search"
        assert kwargs["detail"]["include_domains"] == ["example.org"]

    def test_source_missing_defaults_to_empty_string(self, api, monkeypatch):
        """source（provider 的 site_name 信号）缺省输出空串；五个字段之外仍丢弃"""
        run = _run(api, monkeypatch, [{
            "success": True,
            "provider": "deepseek",
            "results": [
                {"title": "无来源", "url": "https://example.com", "content": "c", "score": 1,
                 "content_kind": "snippet", "authority": 2},
                {"title": "有来源", "url": "https://example.org", "content": "d", "score": 0,
                 "source": "微信公众平台"},
            ],
            "count": 2,
        }])
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 200
        assert resp.json()["results"] == [
            {"title": "无来源", "url": "https://example.com", "content": "c", "score": 1,
             "source": ""},
            {"title": "有来源", "url": "https://example.org", "content": "d", "score": 0,
             "source": "微信公众平台"},
        ]

    def test_zero_results_still_billed(self, api, monkeypatch):
        """搜索成功但零结果：仍固定扣费，响应 results == []"""
        run = _run(api, monkeypatch, [
            {"success": True, "provider": "deepseek", "results": [], "count": 0},
        ])
        resp = _post(api, {"query": "冷门协会"})
        assert resp.status_code == 200
        assert resp.json()["results"] == []
        assert resp.json()["count"] == 0
        kwargs = run.usage_db.record_llm_usage.call_args.kwargs
        assert kwargs["credit_cost_override"] == 0.2
        assert kwargs["detail"]["result_count"] == 0

    def test_billing_exception_propagates(self, api, monkeypatch):
        """计费落库异常不吞（与 /llm/chat 一致，让它抛出）"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        run.usage_db.record_llm_usage.side_effect = RuntimeError("db down")
        with pytest.raises(RuntimeError, match="db down"):
            _post(api, {"query": "协会官网"})

    def test_fixed_credit_cost_exact_no_x10(self, api, monkeypatch):
        """取整回归：credit_cost_override 原样 0.2（浮点无偏差），不经 calculate_credit_cost（无 ×10）"""
        def _boom(*args, **kwargs):
            raise AssertionError("固定积分路径不得调用 calculate_credit_cost")

        monkeypatch.setattr("src.db.client_binding_db.calculate_credit_cost", _boom)
        fake_settings = SimpleNamespace(
            client=SimpleNamespace(web_search_provider="deepseek", web_search_credit_cost=0.2),
        )
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD], settings_ns=fake_settings)
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 200
        kwargs = run.usage_db.record_llm_usage.call_args.kwargs
        assert kwargs["credit_cost_override"] == 0.2
        assert resp.json()["billing"] == {"raw_credit_cost": 0.2, "credit_cost": 0.2, "balance_after": 99.8}

    def test_provider_name_from_client_settings(self, api, monkeypatch):
        """provider 名取 settings.client.web_search_provider，不读 settings.tools.search.provider"""
        fake_settings = SimpleNamespace(
            client=SimpleNamespace(web_search_provider="tavily", web_search_credit_cost=0.2),
            tools=SimpleNamespace(search=SimpleNamespace(provider="baidu")),
        )
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD], settings_ns=fake_settings)
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 200
        assert run.names == ["tavily"]

    def test_default_provider_name_is_deepseek(self, api, monkeypatch):
        """默认配置（config.yaml 无 client 段）：create_provider 收到 deepseek"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 200
        assert run.names == ["deepseek"]


# ============== SearchRequest 透传 ==============

class TestWebSearchRequestPassthrough:

    def test_params_pass_to_search_request(self, api, monkeypatch):
        """max_results / include_domains（规范化）/ search_depth 原样进入 SearchRequest；
        topic=general、include_answer 假、time_range/exclude_domains=None"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {
            "query": "  中国钢铁工业协会 官网  ",
            "max_results": 3,
            "include_domains": ["ChinaISA.org.cn"],
            "search_depth": "advanced",
        })
        assert resp.status_code == 200
        assert len(run.provider.calls) == 1
        req = run.provider.calls[0]
        assert req.keyword == "中国钢铁工业协会 官网"  # 去首尾空白
        assert req.max_results == 3
        assert req.include_domains == ["chinaisa.org.cn"]  # normalize_domains 规范化
        assert req.search_depth == "advanced"
        assert req.topic == "general"
        assert not req.include_answer
        assert req.time_range is None
        assert req.exclude_domains is None

    def test_default_params(self, api, monkeypatch):
        """缺省参数：max_results=8、search_depth=basic、include_domains=None"""
        run = _run(api, monkeypatch, [SUCCESS_PAYLOAD])
        resp = _post(api, {"query": "协会官网"})
        assert resp.status_code == 200
        req = run.provider.calls[0]
        assert req.max_results == 8
        assert req.search_depth == "basic"
        assert req.include_domains is None
