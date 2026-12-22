"""Phase 8 独立补测：/web-search 余额预检的边界与 402 响应头契约。

补现有 test_client_web_search.py 的缺口：
- 余额 ≤0 含「负余额」：record_llm_usage 直接扣 credit_balance、无下限托底
  （余额 0.1 扣 0.2 后为 -0.1），负余额是生产可达状态，同样必须在调
  provider 之前 402；
- 402 响应头 X-Reason 本身经真实 ASGI 栈渲染（回归：中文 header 值曾因
  latin-1 编码失败让客户端实收 500，修复后必须为 ASCII 且可渲染）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import client_routes

pytestmark = [pytest.mark.unit, pytest.mark.api]


def _binding(balance: float) -> SimpleNamespace:
    return SimpleNamespace(
        binding_id="cb_ws",
        tenant_id="tenant_ws",
        client_name="association-cli",
        tenant={"credit_balance": balance},
    )


@pytest.fixture
def api(monkeypatch):
    binding = _binding(100.0)
    monkeypatch.setattr(
        client_routes, "verify_client_token",
        lambda token: binding if token == "test-token" else None,
    )
    app = FastAPI()
    app.include_router(client_routes.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, binding=binding)


@pytest.mark.parametrize("balance", [0.0, -0.1])
def test_nonpositive_balance_blocked_before_provider_over_http(api, monkeypatch, balance):
    """余额 ≤0（含负数）：402 NO_CREDIT，不创建 provider、不计费。"""
    provider = MagicMock()
    usage_db = MagicMock()
    monkeypatch.setattr(client_routes, "create_provider", provider)
    monkeypatch.setattr(client_routes, "ClientUsageLogDB", usage_db)
    api.binding.tenant["credit_balance"] = balance

    resp = api.client.post(
        "/api/client/v1/web-search",
        json={"query": "协会官网"},
        headers={"Authorization": "Bearer test-token"},
    )

    assert resp.status_code == 402
    assert resp.json()["detail"] == "NO_CREDIT"
    provider.assert_not_called()
    usage_db.record_llm_usage.assert_not_called()


def test_402_reason_header_is_ascii_and_rendered(api, monkeypatch):
    """X-Reason 头经真实 HTTP 栈渲染成功且为 ASCII（中文值曾致 latin-1 编码
    UnicodeEncodeError，客户端实收 500）。"""
    provider = MagicMock()
    monkeypatch.setattr(client_routes, "create_provider", provider)
    monkeypatch.setattr(client_routes, "ClientUsageLogDB", MagicMock())
    api.binding.tenant["credit_balance"] = 0.0

    resp = api.client.post(
        "/api/client/v1/web-search",
        json={"query": "协会官网"},
        headers={"Authorization": "Bearer test-token"},
    )

    assert resp.status_code == 402
    header_value = resp.headers["X-Reason"]
    assert header_value == "insufficient_credit"
    header_value.encode("latin-1")  # 能被 HTTP 栈编码即不复现 500 回归
