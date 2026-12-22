"""
ProxyLLMGateway —— 客户端 CLI 的 LLM 网关适配器。

将 llm_gateway.chat() 调用代理到服务端 /api/client/v1/llm/chat，
web_search() 代理到服务端 /api/client/v1/web-search，
服务端集中计费（×10 系数扣减租户余额）。

设计文档：docs/tools/association-client-design.md §3.3
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

import httpx


class NoCreditError(Exception):
    """余额不足，客户端必须停止任务。"""

    def __init__(self, message: str = "积分余额不足", balance_after: Optional[float] = None):
        super().__init__(message)
        self.balance_after = balance_after


class UnauthorizedError(Exception):
    """access_token 无效或绑定已禁用。"""


class WebSearchError(Exception):
    """联网搜索不可用（服务端未升级/搜索 provider 报错/连接失败），调用方可降级。"""

    def __init__(
        self,
        message: str = "联网搜索不可用",
        code: str = "WEB_SEARCH_UNAVAILABLE",
    ):
        super().__init__(message)
        self.code = code


class ProxyLLMGateway:
    """
    LLM Gateway 适配器：接口与 src.llm.gateway.LLMGateway 一致（chat/get_model_name/get_provider_name），
    内部走 HTTP 调用服务端代理端点。

    用法：
        gateway = ProxyLLMGateway(server_url, access_token)
        providers = ProjectAssociationProviders(repository_root=ROOT, gateway=gateway)
    """

    # 标记本网关的 chat 接受 purpose（即台账里的 stage）；
    # src/services/association_billing_stage.billing_chat_kwargs 据此决定是否传。
    accepts_billing_purpose = True

    def __init__(
        self,
        server_url: str,
        access_token: str,
        timeout: float = 120.0,
    ):
        self.server_url = server_url.rstrip("/")
        self.access_token = access_token
        self._timeout = timeout
        self._client = httpx.Client(timeout=timeout)
        # 最近一次 billing 信息（供进度上报读取）
        self.last_billing: Optional[dict[str, Any]] = None
        # 当前上下文（由 CLI 设置，用于 billing 事件补全 association/stage）
        self.current_association: str = ""
        self.current_stage: str = ""

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list] = None,
        tool_choice: Optional[Any] = None,
        temperature: float = 0,
        max_tokens: int = 4000,
        response_format: Optional[dict[str, Any]] = None,
        purpose: str = "unknown",
        **kwargs,
    ) -> dict[str, Any]:
        """
        与 LLMGateway.chat 签名兼容，返回标准化 response dict。

        Returns:
            {"content": str, "usage": {...}, "model": str, "provider": str}
        Raises:
            NoCreditError: 余额不足（402）
            UnauthorizedError: 令牌无效（401）
            httpx.HTTPStatusError: 其他 HTTP 错误
        """
        payload: dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # purpose 默认 "unknown" 无意义：调用点未显式给 purpose 时退回
            # current_stage，再退回 "llm"（协会流程的调用点现在都显式传）；
            # 同时带上 current_association，让后台「积分明细/任务摘要」能显示协会名
            "purpose": purpose if purpose and purpose != "unknown" else (self.current_stage or "llm"),
            "association": self.current_association or "",
        }
        if response_format:
            payload["response_format"] = response_format

        try:
            resp = self._client.post(
                f"{self.server_url}/api/client/v1/llm/chat",
                json=payload,
                headers=self._headers(),
            )
        except httpx.ConnectError as exc:
            raise ConnectionError(f"无法连接服务端 {self.server_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"服务端请求超时（{self._timeout}s）: {exc}") from exc

        if resp.status_code == 402:
            data = {}
            try:
                data = resp.json()
            except Exception:
                pass
            raise NoCreditError(
                data.get("detail", "积分余额不足，请充值"),
                balance_after=None,
            )
        if resp.status_code == 401:
            raise UnauthorizedError("access_token 无效或客户端绑定已禁用")
        resp.raise_for_status()

        data = resp.json()

        # 记录 billing 信息（供进度上报读取，过程中不输出到 stdout）
        self.last_billing = data.get("billing")

        return {
            "content": data.get("content", ""),
            "usage": data.get("usage", {}),
            "model": data.get("model"),
            "provider": data.get("provider"),
        }

    async def web_search(
        self,
        query: str,
        *,
        association: Optional[str] = None,
        max_results: Optional[int] = None,
        include_domains: Optional[list[str]] = None,
        search_depth: Optional[str] = None,
    ) -> dict[str, Any]:
        """联网搜索（服务端 POST /api/client/v1/web-search，每次固定计费）。

        payload 只带非 None 的可选字段；association 不传时用 current_association。

        Returns:
            {"results": [{title, url, content, score, source}], "provider": str, "count": int}，
            billing 记入 self.last_billing。
        Raises:
            NoCreditError: 余额不足（402）
            UnauthorizedError: 令牌无效（401）
            WebSearchError: 服务端未升级（404）、搜索 provider 报错（5xx）
                或连接失败/超时（code=WEB_SEARCH_UNAVAILABLE）
        """
        resolved_association = (
            association if association is not None else self.current_association
        )
        payload: dict[str, Any] = {"query": query}
        if resolved_association:
            payload["association"] = resolved_association
        if max_results is not None:
            payload["max_results"] = max_results
        if include_domains is not None:
            payload["include_domains"] = include_domains
        if search_depth is not None:
            payload["search_depth"] = search_depth

        try:
            resp = self._client.post(
                f"{self.server_url}/api/client/v1/web-search",
                json=payload,
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise WebSearchError(
                f"联网搜索请求失败（{self.server_url}）: {exc}",
                code="WEB_SEARCH_UNAVAILABLE",
            ) from exc

        if resp.status_code == 402:
            data = {}
            try:
                data = resp.json()
            except Exception:
                pass
            raise NoCreditError(
                data.get("detail", "积分余额不足，请充值"),
                balance_after=None,
            )
        if resp.status_code == 401:
            raise UnauthorizedError("access_token 无效或客户端绑定已禁用")
        if not (200 <= resp.status_code < 300):
            # 旧服务端没有该路由 → 404；搜索 provider 报错 → 502
            raise WebSearchError(
                f"联网搜索失败（HTTP {resp.status_code}）",
                code=f"WEB_SEARCH_HTTP_{resp.status_code}",
            )

        data = resp.json()

        # 记录 billing 信息（供进度上报读取，过程中不输出到 stdout）
        self.last_billing = data.get("billing")

        return {
            "results": data.get("results", []),
            "provider": data.get("provider"),
            "count": data.get("count"),
        }

    def get_model_name(self) -> str:
        return "proxy"

    def get_provider_name(self) -> str:
        return "proxy"

    def close(self) -> None:
        self._client.close()


def emit_billing_event(
    billing: Optional[dict[str, Any]],
    association: str = "",
    stage: str = "",
) -> None:
    """将 billing 事件输出为 NDJSON 行（供 Electron 解析）。

    输出格式：
        {"event":"billing","association":"...","stage":"...","raw_credit_cost":0.4,"credit_cost":2.0,"balance_after":4498.0}
    """
    if not billing:
        return
    event = {
        "event": "billing",
        "association": association,
        "stage": stage,
        "raw_credit_cost": billing.get("raw_credit_cost", 0),
        "credit_cost": billing.get("credit_cost", 0),
        "balance_after": billing.get("balance_after"),
        "model": "",
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }
    sys.stdout.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()
