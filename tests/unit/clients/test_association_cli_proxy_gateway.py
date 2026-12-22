"""ProxyLLMGateway.web_search（POST /api/client/v1/web-search）的单元测试。

契约（docs/tools/association-client-design.md §2.2.5 / §3.3）：
- 200 → {"results", "provider", "count"}，billing 记入 last_billing
- 402 → NoCreditError；401 → UnauthorizedError（原样抛出，由批次熔断处理）
- 旧服务端没有该路由（404）与其他非 2xx → WebSearchError(code=WEB_SEARCH_HTTP_{status})
- 连接失败/超时 → WebSearchError(code=WEB_SEARCH_UNAVAILABLE)，不抛裸 httpx 异常
- payload 只带非 None 的可选字段；association 不传时用 current_association
"""

import json
import sys
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


@pytest.fixture()
def gateway_module(monkeypatch):
    """加载真实的 runtime.proxy_gateway（每次全新 import）。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for name in ("runtime.proxy_gateway", "runtime"):
        sys.modules.pop(name, None)
    import runtime.proxy_gateway as module

    yield module
    for name in ("runtime.proxy_gateway", "runtime"):
        sys.modules.pop(name, None)


@pytest.fixture()
def gateway(gateway_module):
    return gateway_module.ProxyLLMGateway("http://test-server", "token")


def _transport_gateway(gateway, handler):
    """把网关内部 httpx.Client 换成 MockTransport，拦截请求。"""
    gateway._client = httpx.Client(transport=httpx.MockTransport(handler))


def _search_payload(captured, status_code=200, body=None):
    """构造捕获请求并返回固定响应的 handler。"""

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            status_code,
            json=body
            if body is not None
            else {
                "query": captured[-1]["query"],
                "provider": "deepseek",
                "results": [
                    {
                        "title": "中国钢铁工业协会官方网站",
                        "url": "https://www.chinaisa.org.cn/",
                        "content": "中国钢铁工业协会官网",
                        "source": "中国钢铁工业协会",
                        "score": 2.5,
                    }
                ],
                "count": 1,
                "billing": {
                    "raw_credit_cost": 0.2,
                    "credit_cost": 0.2,
                    "balance_after": 99.8,
                },
            },
        )

    return handler


@pytest.mark.asyncio
async def test_web_search_success_returns_results_and_records_billing(gateway):
    captured = []
    _transport_gateway(gateway, _search_payload(captured))

    data = await gateway.web_search("中国钢铁工业协会 官网", max_results=8)

    assert captured[0]["query"] == "中国钢铁工业协会 官网"
    assert data["provider"] == "deepseek"
    assert data["count"] == 1
    assert data["results"][0]["url"] == "https://www.chinaisa.org.cn/"
    # source（站点名）原样透传，缺字段时不报错
    assert data["results"][0]["source"] == "中国钢铁工业协会"
    assert gateway.last_billing == {
        "raw_credit_cost": 0.2,
        "credit_cost": 0.2,
        "balance_after": 99.8,
    }


@pytest.mark.asyncio
async def test_web_search_402_maps_to_no_credit_error(gateway):
    from runtime.proxy_gateway import NoCreditError

    captured = []
    _transport_gateway(
        gateway,
        _search_payload(captured, status_code=402, body={"detail": "积分余额不足"}),
    )

    with pytest.raises(NoCreditError):
        await gateway.web_search("协会 官网")


@pytest.mark.asyncio
async def test_web_search_401_maps_to_unauthorized_error(gateway):
    from runtime.proxy_gateway import UnauthorizedError

    captured = []
    _transport_gateway(gateway, _search_payload(captured, status_code=401))

    with pytest.raises(UnauthorizedError):
        await gateway.web_search("协会 官网")


@pytest.mark.asyncio
async def test_web_search_404_old_server_maps_to_web_search_error(gateway):
    from runtime.proxy_gateway import WebSearchError

    captured = []
    _transport_gateway(
        gateway, _search_payload(captured, status_code=404, body={"detail": "Not Found"})
    )

    with pytest.raises(WebSearchError) as exc_info:
        await gateway.web_search("协会 官网")

    assert exc_info.value.code == "WEB_SEARCH_HTTP_404"


@pytest.mark.asyncio
async def test_web_search_502_provider_error_maps_to_web_search_error(gateway):
    from runtime.proxy_gateway import WebSearchError

    captured = []
    _transport_gateway(gateway, _search_payload(captured, status_code=502))

    with pytest.raises(WebSearchError) as exc_info:
        await gateway.web_search("协会 官网")

    assert exc_info.value.code == "WEB_SEARCH_HTTP_502"


@pytest.mark.asyncio
async def test_web_search_connection_failure_maps_to_unavailable(gateway):
    from runtime.proxy_gateway import WebSearchError

    def handler(_request):
        raise httpx.ConnectError("connection refused")

    _transport_gateway(gateway, handler)

    with pytest.raises(WebSearchError) as exc_info:
        await gateway.web_search("协会 官网")

    assert exc_info.value.code == "WEB_SEARCH_UNAVAILABLE"


@pytest.mark.asyncio
async def test_web_search_timeout_maps_to_unavailable(gateway):
    from runtime.proxy_gateway import WebSearchError

    def handler(_request):
        raise httpx.TimeoutException("timed out")

    _transport_gateway(gateway, handler)

    with pytest.raises(WebSearchError) as exc_info:
        await gateway.web_search("协会 官网")

    assert exc_info.value.code == "WEB_SEARCH_UNAVAILABLE"


@pytest.mark.asyncio
async def test_web_search_omits_unset_optional_fields_from_payload(gateway):
    captured = []
    _transport_gateway(gateway, _search_payload(captured))

    await gateway.web_search("协会 官网")

    assert set(captured[0]) == {"query"}
    assert captured[0].get("max_results") is None
    assert captured[0].get("include_domains") is None
    assert captured[0].get("search_depth") is None


@pytest.mark.asyncio
async def test_web_search_defaults_association_to_current_context(gateway):
    captured = []
    _transport_gateway(gateway, _search_payload(captured))
    gateway.current_association = "中国钢铁工业协会"

    await gateway.web_search("官网")

    assert captured[0]["association"] == "中国钢铁工业协会"


@pytest.mark.asyncio
async def test_web_search_explicit_association_overrides_context(gateway):
    captured = []
    _transport_gateway(gateway, _search_payload(captured))
    gateway.current_association = "上下文协会"

    await gateway.web_search("官网", association="显式协会", search_depth="advanced")

    assert captured[0]["association"] == "显式协会"
    assert captured[0]["search_depth"] == "advanced"
