"""Phase 8 独立补测：ProxyLLMGateway.web_search 的状态码映射与 payload 完整性。

补现有 test_association_cli_proxy_gateway.py 的缺口：
- 403/500/503 等其余非 2xx 一律映射 WebSearchError(code=WEB_SEARCH_HTTP_<status>)
  （现有用例只测了 404/502，映射分支本身被覆盖，但按状态生成 code 的口径
  未被固定）；
- 全部可选字段同时给出时 payload 恰好带这 5 个键（非空才带的另一半契约）。
"""

from __future__ import annotations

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
    gateway._client = httpx.Client(transport=httpx.MockTransport(handler))


def _status_handler(captured, status_code):
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(status_code, json={"detail": "down"})

    return handler


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [403, 500, 503])
async def test_other_error_statuses_map_to_web_search_error_with_status_code(
    gateway, status_code
):
    """403/500/503 → WebSearchError 且 code=WEB_SEARCH_HTTP_<status>。"""
    from runtime.proxy_gateway import WebSearchError

    captured = []
    _transport_gateway(gateway, _status_handler(captured, status_code))

    with pytest.raises(WebSearchError) as exc_info:
        await gateway.web_search("协会 官网")

    assert exc_info.value.code == f"WEB_SEARCH_HTTP_{status_code}"


@pytest.mark.asyncio
async def test_web_search_payload_carries_all_given_optional_fields(gateway):
    """可选字段给了就都进 payload（association/max_results/include_domains/search_depth）。"""
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"results": [], "provider": "deepseek", "count": 0})

    _transport_gateway(gateway, handler)

    await gateway.web_search(
        "协会 官网",
        association="测试协会",
        max_results=5,
        include_domains=["cst.org.cn"],
        search_depth="advanced",
    )

    assert captured[0] == {
        "query": "协会 官网",
        "association": "测试协会",
        "max_results": 5,
        "include_domains": ["cst.org.cn"],
        "search_depth": "advanced",
    }
