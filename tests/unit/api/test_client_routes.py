"""
协会客户端服务端 API 单测。

重点覆盖：
- 计费 ×10 公式（record_llm_usage：raw_credit × multiplier = credit_cost）
- 激活码生成格式与 hash 校验
- 鉴权中间件 verify_client_token 逻辑
- 激活流程状态流转
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from src.db.client_binding_db import (
    ClientActivationCodeDB,
    ClientBindingDB,
    ClientUsageLogDB,
    _client_credit_multiplier,
)


# ============== 计费 ×10 公式 ==============

class TestClientCreditMultiplier:
    """客户端积分膨胀系数测试。"""

    def test_multiplier_default_is_5(self):
        """默认系数 5.0"""
        assert _client_credit_multiplier() == 10.0

    def test_multiplier_from_settings(self):
        """从 settings.client.credit_multiplier 读取"""
        with patch("src.db.client_binding_db.settings") as mock_settings:
            mock_settings.client.credit_multiplier = 8.0
            assert _client_credit_multiplier() == 8.0

    def test_multiplier_fallback_on_error(self):
        """settings 异常时回退到 10.0"""
        with patch("src.db.client_binding_db.settings") as mock_settings:
            # 让 getattr 触发异常（PropertyAccessError 或任意异常）
            type(mock_settings.client).credit_multiplier = property(lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
            assert _client_credit_multiplier() == 10.0


class TestRecordLlmUsageBilling:
    """record_llm_usage 计费公式：raw_credit × 10 = credit_cost，2位小数向上取整。"""

    @patch("src.db.client_binding_db.calculate_credit_cost")
    @patch("src.db.client_binding_db.get_db_connection")
    def test_credit_cost_is_10x_raw(self, mock_conn, mock_calc):
        """credit_cost = ceil(raw_credit × 10 × 100) / 100"""
        mock_calc.return_value = 0.40  # 标准积分
        cursor = MagicMock()
        # UPDATE RETURNING 的 fetchone（INSERT RETURNING 结果未被消费）
        cursor.fetchone.return_value = {"credit_balance": 98.0}
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        result = ClientUsageLogDB.record_llm_usage(
            tenant_id="tenant_test",
            binding_id="cb_test",
            model="deepseek-flash",
            provider="deepseek",
            usage={"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
        )

        assert result["raw_credit_cost"] == 0.40
        # 0.40 × 10 = 4.00
        assert result["credit_cost"] == 4.00
        assert result["balance_after"] == 98.0

    @patch("src.db.client_binding_db.calculate_credit_cost")
    @patch("src.db.client_binding_db.get_db_connection")
    def test_credit_cost_rounds_up(self, mock_conn, mock_calc):
        """2位小数向上取整：0.001 × 10 = 0.01"""
        mock_calc.return_value = 0.001
        cursor = MagicMock()
        cursor.fetchone.return_value = {"credit_balance": 99.99}
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        result = ClientUsageLogDB.record_llm_usage(
            tenant_id="t", binding_id="b", model="m", provider="p",
            usage={"prompt_tokens": 1},
        )
        # ceil(0.001 × 10 × 100) / 100 = ceil(1.0) / 100 = 0.01
        assert result["credit_cost"] == 0.01

    @patch("src.db.client_binding_db.calculate_credit_cost")
    @patch("src.db.client_binding_db.get_db_connection")
    def test_zero_raw_gives_zero_credit(self, mock_conn, mock_calc):
        """raw_credit=0 时不扣费"""
        mock_calc.return_value = 0.0
        cursor = MagicMock()
        cursor.fetchone.return_value = {"id": 1}
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        result = ClientUsageLogDB.record_llm_usage(
            tenant_id="t", binding_id="b", model="m", provider="p",
            usage={"prompt_tokens": 0, "completion_tokens": 0},
        )
        assert result["credit_cost"] == 0.0
        assert result["raw_credit_cost"] == 0.0

    @patch("src.db.client_binding_db.calculate_credit_cost")
    @patch("src.db.client_binding_db.get_db_connection")
    def test_balance_after_returned_when_deducted(self, mock_conn, mock_calc):
        """扣费后返回 balance_after"""
        mock_calc.return_value = 1.0  # raw=1, cost=10
        cursor = MagicMock()
        cursor.fetchone.return_value = {"credit_balance": 90.0}
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        result = ClientUsageLogDB.record_llm_usage(
            tenant_id="t", binding_id="b", model="m", provider="p",
            usage={"prompt_tokens": 100},
        )
        assert result["credit_cost"] == 10.0
        assert result["balance_after"] == 90.0


# ============== 余额预检 402 响应可渲染（真实 ASGI 路径回归） ==============

class TestCheckCredit402ResponseRendering:
    """_check_credit 的 402 异常必须能经真实 ASGI 响应渲染。

    回归背景：X-Reason 曾为中文文案，Starlette init_headers 以 latin-1 编码
    header 值时抛 UnicodeEncodeError，客户端实收 500 而非 402。
    """

    @staticmethod
    def _binding(balance: float):
        from types import SimpleNamespace
        return SimpleNamespace(
            binding_id="cb_credit", tenant_id="tenant_credit",
            tenant={"credit_balance": balance},
        )

    def test_zero_balance_402_renders_via_real_asgi(self):
        """余额 0：_check_credit 抛 402，JSONResponse(…, headers=exc.headers) 能成功写出"""
        import asyncio

        from fastapi import HTTPException
        from fastapi.responses import JSONResponse

        from src.api.client_routes import _check_credit

        with pytest.raises(HTTPException) as ei:
            _check_credit(self._binding(0.0))
        exc = ei.value
        assert exc.status_code == 402
        assert exc.detail == "NO_CREDIT"

        response = JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers,
        )
        messages: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            messages.append(message)

        scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""}
        asyncio.run(response(scope, receive, send))

        start = messages[0]
        assert start["type"] == "http.response.start"
        assert start["status"] == 402
        body = b"".join(
            m.get("body", b"") for m in messages if m["type"] == "http.response.body"
        )
        assert b"NO_CREDIT" in body

    def test_positive_balance_does_not_raise(self):
        """余额 > 0：_check_credit 直接放行不抛异常"""
        from src.api.client_routes import _check_credit

        _check_credit(self._binding(0.01))
        _check_credit(self._binding(100.0))


# ============== 客户端 model 白名单路由（GLM-5.3-Flash → zhipu） ==============

class TestClientModelWhitelist:
    """LlmChatRequest.model 白名单 + 定价 fail closed 校验。"""

    def test_model_not_in_whitelist_rejected(self):
        """白名单外模型（如 gpt-4o）→ 400 MODEL_NOT_ALLOWED"""
        from fastapi import HTTPException

        from src.api.client_routes import _get_model_gateway

        with pytest.raises(HTTPException) as exc:
            _get_model_gateway("gpt-4o")
        assert exc.value.status_code == 400
        assert "MODEL_NOT_ALLOWED" in exc.value.detail

    def test_kimi_k3_disabled(self):
        """2026-11-05 起 Kimi 禁用：白名单已清空，kimi-k3 → 400 MODEL_NOT_ALLOWED"""
        from fastapi import HTTPException

        from src.api.client_routes import _get_model_gateway

        with pytest.raises(HTTPException) as exc:
            _get_model_gateway("kimi-k3")
        assert exc.value.status_code == 400
        assert "MODEL_NOT_ALLOWED" in exc.value.detail

    @patch("src.db.models.TokenCostPriceDB.get_by_model_name")
    def test_model_without_price_rejected(self, mock_price):
        """白名单模型无定价行 → 400 MODEL_NOT_PRICED（无单价 = 免单，fail closed）"""
        from fastapi import HTTPException

        from src.api.client_routes import _get_model_gateway

        mock_price.return_value = None
        with pytest.raises(HTTPException) as exc:
            _get_model_gateway("GLM-5.3-Flash")
        assert exc.value.status_code == 400
        assert "MODEL_NOT_PRICED" in exc.value.detail

        # 单价为 0 同样拒绝
        mock_price.return_value = {"model_name": "GLM-5.3-Flash", "input_price_per_m": 0, "output_price_per_m": 0}
        with pytest.raises(HTTPException) as exc:
            _get_model_gateway("GLM-5.3-Flash")
        assert exc.value.status_code == 400

    @patch("src.api.client_routes.LLMGateway")
    @patch("src.db.models.TokenCostPriceDB.get_by_model_name")
    def test_whitelisted_model_routes_to_dedicated_gateway(self, mock_price, mock_gw_cls):
        """白名单模型有定价行 → 构建对应专用网关（model_codes 覆盖）"""
        from src.api import client_routes

        mock_price.return_value = {
            "model_name": "GLM-5.3-Flash", "input_price_per_m": 0.8, "output_price_per_m": 2.8,
        }
        client_routes._model_gateways.pop("GLM-5.3-Flash", None)
        try:
            client_routes._get_model_gateway("GLM-5.3-Flash")
            mock_gw_cls.assert_called_once_with(
                provider_name="zhipu", model_codes={"zhipu": "GLM-5.3-Flash"}, use_failover=False,
            )
            # 第二次调用复用缓存实例，不重复构建
            client_routes._get_model_gateway("GLM-5.3-Flash")
            assert mock_gw_cls.call_count == 1
        finally:
            client_routes._model_gateways.pop("GLM-5.3-Flash", None)


def test_client_glm_title_coordinate_uses_supported_reasoning_mode():
    """GLM 强制思考；标题定位请求使用 max，不传通用关闭参数。"""
    from types import SimpleNamespace

    from src.api.client_routes import LlmChatRequest, llm_chat

    seen = {}

    async def fake_chat(**kwargs):
        seen.update(kwargs)
        return {"content": '{"x":433,"y":38}', "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    gateway = SimpleNamespace(chat=fake_chat, get_model_name=lambda: "GLM-5.3-Flash",
                              get_provider_name=lambda: "zhipu")
    binding = SimpleNamespace(binding_id="cb_test", tenant_id="tenant_test")
    req = LlmChatRequest(messages=[{"role": "user", "content": "locate"}],
                         model="GLM-5.3-Flash", purpose="wecom-title-coordinate")
    with patch("src.api.client_routes._check_credit"), \
         patch("src.api.client_routes._get_model_gateway", return_value=gateway), \
         patch("src.api.client_routes.ClientUsageLogDB.record_llm_usage", return_value={
             "raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 99.9,
         }):
        asyncio.run(llm_chat(req, binding))

    assert seen["reasoning_effort"] == "max"
    assert "enable_thinking" not in seen


class TestClientLlmChatMoonshotBilling:
    """kimi-k3 代理调用的计费链路：record_llm_usage 按响应 model=kimi-k3 计价 ×10。"""

    @patch("src.db.client_binding_db.get_db_connection")
    @patch("src.db.client_binding_db.calculate_credit_cost")
    @patch("src.api.client_routes._get_model_gateway")
    def test_kimi_k3_chat_billed_with_response_model(self, mock_get_gw, mock_calc, mock_conn):
        """扣费 = calculate_credit_cost(kimi-k3 usage) × 10，ceil 2 位；model/provider 记 kimi-k3/moonshot"""
        import asyncio
        from types import SimpleNamespace

        from src.api.client_routes import LlmChatRequest, llm_chat

        # 模拟 moonshot 网关：返回 kimi-k3 的 usage
        gateway = SimpleNamespace()
        gateway.get_model_name = lambda: "kimi-k3"
        gateway.get_provider_name = lambda: "moonshot"

        async def fake_chat(**kwargs):
            return {
                "content": '{"x": 100, "y": 200, "found": true}',
                "usage": {"prompt_tokens": 1500, "completion_tokens": 50, "total_tokens": 1550},
            }

        gateway.chat = fake_chat
        mock_get_gw.return_value = gateway

        # 计费：raw=2.15 → credit = ceil(2.15×10×100)/100 = 21.5
        mock_calc.return_value = 2.15
        cursor = MagicMock()
        cursor.fetchone.return_value = {"credit_balance": 978.5}
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        binding = SimpleNamespace(
            binding_id="cb_client", tenant_id="tenant_client",
            tenant={"credit_balance": 1000.0},
        )
        req = LlmChatRequest(
            messages=[{"role": "user", "content": [{"type": "text", "text": "locate"}]}],
            max_tokens=4096,
            purpose="vision-locate-test",
            model="kimi-k3",
        )
        result = asyncio.run(llm_chat(req, binding))

        # 计费函数按 kimi-k3 调用（model 来自网关 get_model_name）
        assert mock_calc.call_args.kwargs["model"] == "kimi-k3"
        assert result["model"] == "kimi-k3"
        assert result["provider"] == "moonshot"
        assert result["billing"]["raw_credit_cost"] == 2.15
        assert result["billing"]["credit_cost"] == 21.5
        assert result["billing"]["balance_after"] == 978.5

    @patch("src.api.client_routes._get_model_gateway")
    def test_no_model_uses_default_gateway(self, mock_get_gw):
        """未传 model 时不走白名单路由（_get_model_gateway 不被调用）"""
        import asyncio
        from types import SimpleNamespace

        from src.api import client_routes
        from src.api.client_routes import LlmChatRequest

        gateway = SimpleNamespace()
        gateway.get_model_name = lambda: "deepseek-flash"
        gateway.get_provider_name = lambda: "deepseek"
        seen = {}

        async def fake_chat(**kwargs):
            seen.update(kwargs)
            return {"content": "ok", "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

        gateway.chat = fake_chat

        binding = SimpleNamespace(
            binding_id="cb_1", tenant_id="t1", tenant={"credit_balance": 100.0},
        )
        req = LlmChatRequest(messages=[{"role": "user", "content": "hi"}])

        with patch.object(client_routes, "llm_gateway", gateway), \
             patch("src.db.client_binding_db.get_db_connection") as mock_conn, \
             patch("src.db.client_binding_db.calculate_credit_cost", return_value=0.01):
            cursor = MagicMock()
            cursor.fetchone.return_value = {"credit_balance": 99.9}
            mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor
            result = asyncio.run(client_routes.llm_chat(req, binding))

        mock_get_gw.assert_not_called()
        assert result["model"] == "deepseek-flash"
        assert seen["enable_thinking"] is False
        assert "reasoning_effort" not in seen


# ============== 激活码生成与校验 ==============

class TestActivationCodeGeneration:
    """激活码格式与 hash 校验。"""

    def test_generate_code_format(self):
        """格式：AC- + 12 位去混淆字符"""
        for _ in range(50):  # 跑50次确认格式稳定
            code = ClientActivationCodeDB.generate_code()
            assert code.startswith("AC-")
            body = code[3:]
            assert len(body) == 12
            # 不含易混淆字符 0/O/1/I/l
            forbidden = set("01OoilI")
            assert not (forbidden & set(body)), f"code={code} 含易混淆字符"

    def test_hash_and_verify_roundtrip(self):
        """hash → verify 往返"""
        code = "AC-ABCDEFGHJKM2"
        h = ClientActivationCodeDB.hash_code(code)
        assert ClientActivationCodeDB.verify_code(code, h) is True
        assert ClientActivationCodeDB.verify_code("AC-WRONGCODE00", h) is False

    def test_verify_handles_malformed_hash(self):
        """损坏的 hash 不崩溃，返回 False"""
        assert ClientActivationCodeDB.verify_code("AC-TEST", "not-a-hash") is False


# ============== 鉴权中间件 ==============

class TestVerifyClientToken:
    """verify_client_token 逻辑（mock DB）。"""

    def test_empty_token_returns_none(self):
        from src.api.client_auth import verify_client_token
        assert verify_client_token("") is None
        assert verify_client_token("   ") is None
        assert verify_client_token(None) is None

    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_invalid_token_returns_none(self, mock_get):
        """token 查不到绑定返回 None"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = None
        assert verify_client_token("invalid-token") is None

    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_disabled_binding_returns_none(self, mock_get, mock_tenant):
        """绑定 status != active 返回 None"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_1", "tenant_id": "t1", "status": "disabled",
            "access_token": "tok", "client_name": None,
        }
        assert verify_client_token("tok") is None

    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_inactive_tenant_returns_none(self, mock_get, mock_tenant):
        """租户 status != active 返回 None"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_1", "tenant_id": "t1", "status": "active",
            "access_token": "tok", "client_name": None, "expires_at": None,
        }
        mock_tenant.return_value = {"status": "suspended", "credit_balance": 100}
        assert verify_client_token("tok") is None

    @patch("src.api.client_auth.ClientBindingDB.update_last_seen")
    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_valid_token_returns_binding(self, mock_get, mock_tenant, mock_seen):
        """有效 token + active 绑定 + active 租户 → 返回 ClientBinding"""
        from src.api.client_auth import verify_client_token, ClientBinding
        mock_get.return_value = {
            "binding_id": "cb_1", "tenant_id": "tenant_abc", "status": "active",
            "access_token": "valid-tok", "client_name": "测试电脑", "expires_at": None,
        }
        mock_tenant.return_value = {
            "status": "active", "credit_balance": 5000.0, "company_name": "测试协会",
        }
        binding = verify_client_token("valid-tok")
        assert binding is not None
        assert binding.binding_id == "cb_1"
        assert binding.tenant_id == "tenant_abc"
        assert binding.tenant["credit_balance"] == 5000.0

    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_expired_binding_returns_none(self, mock_get, mock_tenant):
        """绑定已过期返回 None"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_1", "tenant_id": "t1", "status": "active",
            "access_token": "tok", "client_name": None,
            "expires_at": datetime.now() - timedelta(days=1),  # 昨天过期
        }
        assert verify_client_token("tok") is None

    @patch("src.api.client_auth.ClientBindingDB.update_last_seen")
    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_static_token_skips_expiry_check(self, mock_get, mock_tenant, mock_seen):
        """M10c：token_type='static' 的长期 token 跳过过期检查（expires_at 残留值也放行）"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_static", "tenant_id": "t1", "status": "active",
            "access_token": "tok-static", "client_name": "wecom-cli@PC",
            "token_type": "static",
            "expires_at": datetime.now() - timedelta(days=1),  # 即使残留过期时间也放行
        }
        mock_tenant.return_value = {"status": "active", "credit_balance": 100.0}
        binding = verify_client_token("tok-static")
        assert binding is not None
        assert binding.binding_id == "cb_static"
        assert binding.tenant_id == "t1"

    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_missing_token_type_defaults_activated_and_expires(self, mock_get, mock_tenant):
        """token_type 缺省（NULL/迁移前旧行）按 activated 处理：过期仍拒绝"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_old", "tenant_id": "t1", "status": "active",
            "access_token": "tok-old", "client_name": None,
            "token_type": None,
            "expires_at": datetime.now() - timedelta(days=1),
        }
        assert verify_client_token("tok-old") is None

    @patch("src.api.client_auth.ClientBindingDB.update_last_seen")
    @patch("src.api.client_auth.TenantDB.get_by_id")
    @patch("src.api.client_auth.ClientBindingDB.get_by_token")
    def test_activated_token_with_future_expiry_passes(self, mock_get, mock_tenant, mock_seen):
        """activated 且未过期：行为与改动前完全一致（防回归）"""
        from src.api.client_auth import verify_client_token
        mock_get.return_value = {
            "binding_id": "cb_act", "tenant_id": "t1", "status": "active",
            "access_token": "tok-act", "client_name": None,
            "token_type": "activated",
            "expires_at": datetime.now() + timedelta(days=30),
        }
        mock_tenant.return_value = {"status": "active", "credit_balance": 100.0}
        assert verify_client_token("tok-act") is not None


class TestCreateStaticBinding:
    """ClientBindingDB.create_static（M10c）：INSERT 带 token_type='static' 且无过期时间。"""

    @patch("src.db.client_binding_db.get_db_connection")
    def test_create_static_inserts_token_type_static(self, mock_conn):
        from src.db.client_binding_db import ClientBindingDB

        row = {
            "binding_id": "cb_static", "tenant_id": "t1", "access_token": "tok-plain",
            "token_type": "static", "expires_at": None, "created_at": datetime.now(),
        }
        cursor = MagicMock()
        cursor.fetchone.return_value = row
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor

        result = ClientBindingDB.create_static(tenant_id="t1", client_name="wecom-cli@PC")

        sql = cursor.execute.call_args[0][0]
        assert "token_type" in sql
        assert "'static'" in sql
        assert result["access_token"] == "tok-plain"  # 明文 token 返回给调用方（仅此一次）


class TestCreateStaticBindingRoute:
    """POST /api/saas/client-bindings/static（M10c）：仅 platform_admin 可签发（防跨租户签发）。"""

    def _make_req(self):
        from src.saas.api.client_activation_mgmt import StaticBindingCreateRequest
        return StaticBindingCreateRequest(tenant_id="t1", client_name="wecom-cli@PC")

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.create_static")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_platform_admin_can_issue(self, mock_admin, mock_create):
        import asyncio

        from src.saas.api.client_activation_mgmt import create_static_binding

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_create.return_value = {
            "binding_id": "cb_static", "access_token": "tok-plain", "tenant_id": "t1",
            "client_name": "wecom-cli@PC", "token_type": "static",
            "created_at": datetime.now(),
        }
        resp = asyncio.run(create_static_binding(self._make_req(), MagicMock()))
        assert resp["access_token"] == "tok-plain"
        assert resp["token_type"] == "static"
        mock_create.assert_called_once()

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.create_static")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_non_platform_admin_rejected_403(self, mock_admin, mock_create):
        """require_admin 放行 user/tenant_admin：签发不过期 token 必须再显式校验角色"""
        import asyncio

        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import create_static_binding

        for role in ("user", "tenant_admin"):
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(create_static_binding(self._make_req(), MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_create.assert_not_called()  # 拒绝时不得落库签发


class TestActivationMgmtPlatformAdminOnly:
    """R1 越权收口：client_activation_mgmt 其余端点统一仅 platform_admin（照 static 端点 2 例模式）。

    require_admin 只校验登录（放行 user/tenant_admin），激活码（含明文 code）与绑定
    （含 access_token）是平台级跨租户资源，非 platform_admin 一律 403 且不触发 DB 副作用。
    """

    ROLES_REJECTED = ("user", "tenant_admin")

    # ---- POST /api/saas/client-activations 生成激活码 ----

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.create")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_create_activation_code_platform_admin_ok(self, mock_admin, mock_create):
        from src.saas.api.client_activation_mgmt import (
            ActivationCodeCreateRequest,
            create_activation_code,
        )

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_create.return_value = {
            "id": 1, "code": "AC-PLAIN", "tenant_id": "t1", "client_name": "wecom-cli@PC",
            "status": "active", "max_uses": 1, "expires_at": None, "created_at": datetime.now(),
        }
        resp = asyncio.run(
            create_activation_code(
                ActivationCodeCreateRequest(tenant_id="t1", client_name="wecom-cli@PC"),
                MagicMock(),
            )
        )
        assert resp["code"] == "AC-PLAIN"
        mock_create.assert_called_once()

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.create")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_create_activation_code_non_platform_admin_403(self, mock_admin, mock_create):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import (
            ActivationCodeCreateRequest,
            create_activation_code,
        )

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(
                    create_activation_code(
                        ActivationCodeCreateRequest(tenant_id="t1"), MagicMock()
                    )
                )
            assert exc_info.value.status_code == 403, role
        mock_create.assert_not_called()

    # ---- GET /api/saas/client-activations/list 激活码列表（明文 code 跨租户泄露面） ----

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.list_by_tenant")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_list_activation_codes_platform_admin_ok(self, mock_admin, mock_list):
        from src.saas.api.client_activation_mgmt import list_activation_codes

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_list.return_value = []
        resp = asyncio.run(list_activation_codes(MagicMock(), tenant_id="t1"))
        assert resp == []
        mock_list.assert_called_once_with("t1")

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.list_by_tenant")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_list_activation_codes_non_platform_admin_403(self, mock_admin, mock_list):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import list_activation_codes

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(list_activation_codes(MagicMock(), tenant_id="t1"))
            assert exc_info.value.status_code == 403, role
        mock_list.assert_not_called()

    # ---- GET /api/saas/client-activations/{code_id} 激活码详情 ----

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_get_activation_code_platform_admin_ok(self, mock_admin, mock_get):
        from src.saas.api.client_activation_mgmt import get_activation_code

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_get.return_value = {
            "id": 1, "code": "AC-PLAIN", "tenant_id": "t1", "status": "active",
            "max_uses": 1, "used_count": 0, "created_at": datetime.now(),
        }
        resp = asyncio.run(get_activation_code(1, MagicMock()))
        assert resp["code"] == "AC-PLAIN"

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_get_activation_code_non_platform_admin_403(self, mock_admin, mock_get):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import get_activation_code

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(get_activation_code(1, MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_get.assert_not_called()

    # ---- DELETE /api/saas/client-activations/{code_id} 禁用激活码 ----

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.disable")
    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_disable_activation_code_platform_admin_ok(self, mock_admin, mock_get, mock_disable):
        from src.saas.api.client_activation_mgmt import disable_activation_code

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_get.return_value = {"id": 1, "tenant_id": "t1"}
        resp = asyncio.run(disable_activation_code(1, MagicMock()))
        assert resp == {"ok": True}
        mock_disable.assert_called_once_with(1)

    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.disable")
    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_disable_activation_code_non_platform_admin_403(self, mock_admin, mock_get, mock_disable):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import disable_activation_code

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(disable_activation_code(1, MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_get.assert_not_called()
        mock_disable.assert_not_called()

    # ---- POST /api/saas/client-activations/{code_id}/revoke 吊销绑定 ----

    @patch("src.db.database.get_db_connection")
    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_revoke_binding_platform_admin_ok(self, mock_admin, mock_get, mock_conn):
        from src.saas.api.client_activation_mgmt import revoke_binding_by_code

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_get.return_value = {"id": 1, "tenant_id": "t1"}
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor
        resp = asyncio.run(revoke_binding_by_code(1, MagicMock()))
        assert resp == {"ok": True, "revoked_count": 0}

    @patch("src.db.database.get_db_connection")
    @patch("src.saas.api.client_activation_mgmt.ClientActivationCodeDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_revoke_binding_non_platform_admin_403(self, mock_admin, mock_get, mock_conn):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import revoke_binding_by_code

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(revoke_binding_by_code(1, MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_get.assert_not_called()
        mock_conn.assert_not_called()

    # ---- GET /api/saas/client-bindings/list 绑定列表 ----

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.list_by_tenant")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_list_bindings_platform_admin_ok(self, mock_admin, mock_list):
        from src.saas.api.client_activation_mgmt import list_bindings

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_list.return_value = []
        resp = asyncio.run(list_bindings(MagicMock(), tenant_id="t1"))
        assert resp == []
        mock_list.assert_called_once_with("t1")

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.list_by_tenant")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_list_bindings_non_platform_admin_403(self, mock_admin, mock_list):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import list_bindings

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(list_bindings(MagicMock(), tenant_id="t1"))
            assert exc_info.value.status_code == 403, role
        mock_list.assert_not_called()

    # ---- POST /api/saas/client-bindings/{binding_id}/disable 禁用绑定 ----

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.disable")
    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_disable_binding_platform_admin_ok(self, mock_admin, mock_get, mock_disable):
        from src.saas.api.client_activation_mgmt import disable_binding

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_get.return_value = {"binding_id": "cb1", "tenant_id": "t1", "status": "active"}
        resp = asyncio.run(disable_binding("cb1", MagicMock()))
        assert resp == {"ok": True}
        mock_disable.assert_called_once_with("cb1")

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.disable")
    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.get_by_id")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_disable_binding_non_platform_admin_403(self, mock_admin, mock_get, mock_disable):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import disable_binding

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(disable_binding("cb1", MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_get.assert_not_called()
        mock_disable.assert_not_called()

    # ---- POST /api/saas/client-bindings/{binding_id}/rotate-token 轮换令牌 ----

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.rotate_token")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_rotate_token_platform_admin_ok(self, mock_admin, mock_rotate):
        from src.saas.api.client_activation_mgmt import rotate_token

        mock_admin.return_value = {"user_id": "u1", "role": "platform_admin"}
        mock_rotate.return_value = {"binding_id": "cb1", "access_token": "tok-new"}
        resp = asyncio.run(rotate_token("cb1", MagicMock()))
        assert resp == {"ok": True, "access_token": "tok-new"}
        mock_rotate.assert_called_once_with("cb1")

    @patch("src.saas.api.client_activation_mgmt.ClientBindingDB.rotate_token")
    @patch("src.saas.api.client_activation_mgmt.require_admin")
    def test_rotate_token_non_platform_admin_403(self, mock_admin, mock_rotate):
        from fastapi import HTTPException
        from src.saas.api.client_activation_mgmt import rotate_token

        for role in self.ROLES_REJECTED:
            mock_admin.return_value = {"user_id": "u2", "role": role}
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(rotate_token("cb1", MagicMock()))
            assert exc_info.value.status_code == 403, role
        mock_rotate.assert_not_called()


class TestGetClientTokenFromHeader:
    """Authorization 头解析。"""

    def test_valid_bearer(self):
        from src.api.client_auth import get_client_token_from_header
        assert get_client_token_from_header("Bearer abc123") == "abc123"
        assert get_client_token_from_header("bearer abc123") == "abc123"  # 大小写不敏感

    def test_missing_header(self):
        from src.api.client_auth import get_client_token_from_header
        assert get_client_token_from_header(None) is None
        assert get_client_token_from_header("") is None

    def test_wrong_scheme(self):
        from src.api.client_auth import get_client_token_from_header
        assert get_client_token_from_header("Basic abc123") is None

    def test_no_token_part(self):
        from src.api.client_auth import get_client_token_from_header
        assert get_client_token_from_header("Bearer") is None
