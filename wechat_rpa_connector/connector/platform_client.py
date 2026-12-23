"""平台 HTTPS 客户端：入站上报 / 出站轮询与 ACK / 心跳 / 绑定详情。

鉴权：逐绑定 Bearer token（设计 §4.1/§5）。连接失败抛 PlatformError，
由调用方决定重试（入站整批保留重试、心跳尽力而为）。
"""

import json

try:
    import httpx
except ImportError:  # pragma: no cover - 部署镜像必装，本地测试可 mock
    httpx = None


class PlatformError(Exception):
    """平台不可达 / HTTP 错误 / 响应非法。"""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class PlatformClient:
    def __init__(self, settings):
        self.settings = settings
        self._client = None

    def _http(self):
        if httpx is None:
            raise PlatformError("httpx 未安装")
        if self._client is None:
            self._client = httpx.Client(timeout=self.settings.http_timeout_sec)
        return self._client

    def close(self):
        if self._client is not None:
            self._client.close()
            self._client = None

    def _headers(self, bind_id, token):
        return {"Authorization": "Bearer %s" % token, "Content-Type": "application/json"}

    def _url(self, path):
        return self.settings.platform_base_url + self.settings.api_prefix + path

    def _request(self, method, path, bind_id, token, payload=None, params=None):
        body = json.dumps(payload, ensure_ascii=False) if payload is not None else None
        try:
            resp = self._http().request(
                method, self._url(path), headers=self._headers(bind_id, token),
                content=body, params=params)
        except Exception as e:
            raise PlatformError("平台请求失败: %r" % (e,)) from e
        if resp.status_code >= 400:
            raise PlatformError(
                "平台返回 HTTP %s: %s" % (resp.status_code, resp.text[:300]),
                status_code=resp.status_code)
        try:
            return resp.json()
        except ValueError as e:
            raise PlatformError("平台响应非 JSON: %r" % (e,), status_code=resp.status_code) from e

    # ---- 绑定详情（自举首拉，设计 §3.5）----

    def fetch_bind_detail(self, bind_id, token):
        return self._request("GET", "/bind/%s" % bind_id, bind_id, token)

    # ---- 入站上报（设计 §5.1）----

    def report_inbound(self, bind_id, token, batch_id, messages):
        return self._request(
            "POST", "/inbound/%s" % bind_id, bind_id, token,
            payload={"batch_id": batch_id, "messages": messages})

    # ---- 出站轮询与 ACK（设计 §5.2）----

    def fetch_outbound(self, bind_id, token, cursor, limit=5):
        return self._request(
            "GET", "/outbound/%s" % bind_id, bind_id, token,
            params={"cursor": cursor, "limit": limit})

    def ack_outbound(self, bind_id, token, results):
        return self._request(
            "POST", "/outbound/%s/ack" % bind_id, bind_id, token,
            payload={"results": results})

    # ---- 心跳（设计 §5.3）----

    def heartbeat(self, bind_id, token, payload):
        return self._request(
            "POST", "/heartbeat/%s" % bind_id, bind_id, token, payload=payload)
