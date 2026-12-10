"""乐享知识库 OpenAPI 客户端（lxapi.lexiangla.com，JSON API 1.0）

对接资料快照：ext/lexiang-openapi-integration.md（官方 https://lexiang.tencent.com/wiki/api/）

- 认证：client_credentials 换 access_token（2h 有效）；token 必须 Redis 缓存复用
  （获取接口限 20 次/10 分钟），键 lxkb_token:{tenant_id}（见 cache_usage.md §7.10）
- 业务接口频率限制 3000 次/分钟：客户端全局节流 + 429 退避由调用方（import_service）处理
- 错误分类：401 -> LexiangAuthError（凭据无效，引导重新绑定）；
  403 -> LexiangPermissionError（如 AppKey 绑定团队授权时团队列表不可调用）；
  429 -> LexiangRateLimitError；其他 -> LexiangError
- 下载链接时效 60 分钟：取到即下载，不存 URL
- 导入纯读，不需要 x-staff-id（仅写操作/AI 接口需要）
"""

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from loguru import logger

from src.core.cache_utils import CacheKeys

API_BASE = "https://lxapi.lexiangla.com/cgi-bin"
TOKEN_TTL_SECONDS = 7000  # 官方 7200s，留刷新余量

# 全局节流（单副本调度器 + API 浏览代理共用；0.2s 间隔 = 300 次/分，
# 远低于业务接口 3000 次/分上限）
_MIN_CALL_INTERVAL = 0.2
_last_call_ts = 0.0

# 节流锁在模块加载时创建；asyncio.Lock 不绑定 loop（3.10+），进程内单例安全
_throttle_lock = asyncio.Lock()


class LexiangError(Exception):
    """乐享 OpenAPI 调用错误。"""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(f"[lexiang {status_code}] {message}")


class LexiangAuthError(LexiangError):
    """凭证无效（400 app_key 无效 / 401 secret 错误 / 401 token 失效），引导重新绑定。"""


class LexiangPermissionError(LexiangError):
    """403 权限不足（凭证未勾选接口权限 / AppKey 绑定团队后公司维度接口不可调用）。"""


class LexiangRateLimitError(LexiangError):
    """429 频率限制。"""


@dataclass
class LexiangCredentials:
    """租户级 AK/SK（AppSecret 由 credentials.py 解密后注入，不落日志）。"""

    app_key: str
    app_secret: str


@dataclass
class KbTeam:
    team_id: str
    name: str
    code: str = ""
    is_secret: bool = False
    raw: dict = None

    def __post_init__(self):
        if self.raw is None:
            self.raw = {}


@dataclass
class KbSpace:
    space_id: str
    name: str
    team_id: str = ""
    root_entry_id: str = ""
    raw: dict = None

    def __post_init__(self):
        if self.raw is None:
            self.raw = {}


@dataclass
class KbEntry:
    """知识节点（kb_entry）。entry_type: folder/page/file/video/audio/smartsheet"""

    entry_id: str
    name: str
    entry_type: str
    has_children: bool = False
    updated_at: str = ""
    parse_status: str = ""
    download_url: str = ""  # 仅 file/video/audio 详情返回，60 分钟有效
    raw: dict = None

    def __post_init__(self):
        if self.raw is None:
            self.raw = {}


async def _throttle() -> None:
    """跨协程串行化乐享 API 调用间隔（内存节流，仅限单进程单副本语义）。"""
    global _last_call_ts
    async with _throttle_lock:
        wait = _last_call_ts + _MIN_CALL_INTERVAL - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call_ts = time.monotonic()


def _token_cache_key(tenant_id: str) -> str:
    return f"{CacheKeys.LXKB_TOKEN}:{tenant_id}"


class LexiangClient:
    """乐享 OpenAPI 客户端（async httpx）。

    tenant_id 用于 token 缓存键与凭据失效联动；redis 缺省懒加载
    src.core.redis_client（内存降级语义由其自带）。
    """

    def __init__(
        self,
        credentials: LexiangCredentials,
        tenant_id: str,
        redis: Any = None,
        base_url: str = API_BASE,
    ):
        self.credentials = credentials
        self.tenant_id = tenant_id
        self._redis = redis
        self._base_url = base_url.rstrip("/")

    # async 上下文协议（与 TencentDocsClient 用法一致；当前无共享连接池，进出为空操作）
    async def __aenter__(self) -> "LexiangClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    # ------------------------------- token -------------------------------

    def _get_redis(self):
        if self._redis is None:
            from src.core.redis_client import redis_client

            self._redis = redis_client
        return self._redis

    async def _fetch_token(self) -> str:
        """client_credentials 换 token（网络调用，带错误分类）。"""
        payload = {
            "grant_type": "client_credentials",
            "app_key": self.credentials.app_key,
            "app_secret": self.credentials.app_secret,
        }
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(f"{self._base_url}/token", json=payload)
        except httpx.HTTPError as e:
            raise LexiangError(-1, f"乐享认证服务网络异常：{e}") from e
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("access_token")
            if not token:
                raise LexiangError(-1, "乐享 token 响应缺少 access_token")
            await asyncio.to_thread(
                self._get_redis().set,
                _token_cache_key(self.tenant_id),
                json.dumps({"access_token": token}),
                TOKEN_TTL_SECONDS,
            )
            return token
        # 400：app_key 无效；401：app_secret 错误 —— 都引导重新绑定；
        # 429：token 获取频率限制（20 次/10 分钟）；其余按通用错误
        detail = self._error_detail(resp)
        if resp.status_code == 429:
            raise LexiangRateLimitError(429, "乐享 token 获取频率限制，请稍后重试")
        if resp.status_code in (400, 401):
            raise LexiangAuthError(resp.status_code, detail or "乐享凭证无效，请核对 AppKey/AppSecret")
        raise LexiangError(resp.status_code, detail or f"乐享认证失败 HTTP {resp.status_code}")

    async def get_access_token(self) -> str:
        """取 token（Redis 缓存优先，失效才重新获取）。"""
        try:
            cached = await asyncio.to_thread(self._get_redis().get, _token_cache_key(self.tenant_id))
            if cached:
                data = json.loads(cached)
                token = data.get("access_token")
                if token:
                    return token
        except Exception as e:  # noqa: BLE001 缓存异常降级为直接获取
            logger.warning(f"乐享 token 缓存读取异常（降级直接获取）: {e}")
        return await self._fetch_token()

    async def invalidate_token_cache(self) -> None:
        """凭据保存/解绑时主动失效（AK/SK 轮换后旧 token 不沿用）。"""
        try:
            await asyncio.to_thread(self._get_redis().delete, _token_cache_key(self.tenant_id))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"乐享 token 缓存删除异常: {e}")

    # ------------------------------- HTTP 通用 -------------------------------

    @staticmethod
    def _error_detail(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            # DRF list 形态错误体：[{"detail": "..."}]
            if isinstance(data, list) and data and isinstance(data[0], dict):
                if data[0].get("detail"):
                    return str(data[0]["detail"])
            errors = data.get("errors") or {}
            if isinstance(errors, dict):
                detail = errors.get("detail")
                if detail:
                    return str(detail)
                # {"errors":{"app_key":["app key 是无效的."]}} 形态
                for v in errors.values():
                    if isinstance(v, list) and v:
                        return str(v[0])
                    if v:
                        return str(v)
            return str(errors or data)[:300]
        except Exception:  # noqa: BLE001
            return (resp.text or "")[:300]

    async def _request(
        self, method: str, path: str,
        params: Optional[Dict[str, Any]] = None,
        retry_auth: bool = True,
    ) -> Dict[str, Any]:
        """带 Bearer 的 JSON API 请求，统一错误分类。401 清缓存重取一次。"""
        token = await self.get_access_token()
        await _throttle()
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.request(
                    method, f"{self._base_url}{path}",
                    headers={"Authorization": f"Bearer {token}"},
                    params=params,
                )
        except httpx.HTTPError as e:
            raise LexiangError(-1, f"乐享接口网络异常：{e}") from e

        if resp.status_code == 401 and retry_auth:
            # token 失效：清缓存强制重取，重试一次
            await self.invalidate_token_cache()
            return await self._request(method, path, params, retry_auth=False)
        if resp.status_code == 401:
            raise LexiangAuthError(401, self._error_detail(resp) or "乐享凭证无效或 token 失效")
        if resp.status_code == 403:
            raise LexiangPermissionError(403, self._error_detail(resp) or "乐享接口权限不足")
        if resp.status_code == 429:
            raise LexiangRateLimitError(429, "乐享接口频率限制")
        if resp.status_code >= 400:
            raise LexiangError(resp.status_code, self._error_detail(resp) or f"HTTP {resp.status_code}")
        return resp.json()

    @staticmethod
    def _page_token(meta: Dict[str, Any]) -> str:
        """游标分页：meta.page_token 空串 = 无下一页。"""
        return (meta or {}).get("page_token") or ""

    # ------------------------------- kb 接口 -------------------------------

    async def list_teams(self, limit: int = 100, page_token: str = "") -> Tuple[List[KbTeam], str]:
        """获取团队列表。AppKey 绑定团队授权时不可调用（403）。"""
        params: Dict[str, Any] = {"limit": min(max(1, limit), 500)}
        if page_token:
            params["page_token"] = page_token
        data = await self._request("GET", "/v1/kb/teams", params=params)
        teams = [
            KbTeam(
                team_id=item["id"],
                name=(item.get("attributes") or {}).get("name") or item["id"],
                code=(item.get("attributes") or {}).get("code") or "",
                is_secret=str((item.get("attributes") or {}).get("is_secret")) == "1",
                raw=item,
            )
            for item in data.get("data") or []
        ]
        return teams, self._page_token(data.get("meta"))

    async def list_spaces(self, team_id: str, limit: int = 100, page_token: str = "") -> Tuple[List[KbSpace], str]:
        params: Dict[str, Any] = {"team_id": team_id, "limit": min(max(1, limit), 500)}
        if page_token:
            params["page_token"] = page_token
        data = await self._request("GET", "/v1/kb/spaces", params=params)
        spaces = []
        for item in data.get("data") or []:
            attrs = item.get("attributes") or {}
            rels = item.get("relationships") or {}
            root_entry_id = ((rels.get("root_entry") or {}).get("data") or {}).get("id") or ""
            spaces.append(KbSpace(
                space_id=item["id"],
                name=attrs.get("name") or item["id"],
                team_id=((rels.get("team") or {}).get("data") or {}).get("id") or team_id,
                root_entry_id=root_entry_id,
                raw=item,
            ))
        return spaces, self._page_token(data.get("meta"))

    async def list_entries(
        self, space_id: str, parent_id: str = "", limit: int = 100, page_token: str = ""
    ) -> Tuple[List[KbEntry], str]:
        """获取知识节点列表（parent_id 缺省 = 知识库根目录）。"""
        params: Dict[str, Any] = {"space_id": space_id, "limit": min(max(1, limit), 100)}
        if parent_id:
            params["parent_id"] = parent_id
        if page_token:
            params["page_token"] = page_token
        data = await self._request("GET", "/v1/kb/entries", params=params)
        entries = []
        for item in data.get("data") or []:
            attrs = item.get("attributes") or {}
            entries.append(KbEntry(
                entry_id=item["id"],
                name=attrs.get("name") or item["id"],
                entry_type=attrs.get("entry_type") or "",
                has_children=bool(attrs.get("has_children")),
                updated_at=attrs.get("updated_at") or "",
                raw=item,
            ))
        return entries, self._page_token(data.get("meta"))

    async def get_entry(self, entry_id: str) -> KbEntry:
        """获取知识详情（含 parse_status / links.download）。"""
        data = await self._request("GET", f"/v1/kb/entries/{entry_id}")
        item = data.get("data") or {}
        attrs = item.get("attributes") or {}
        links = item.get("links") or {}
        return KbEntry(
            entry_id=item.get("id") or entry_id,
            name=attrs.get("name") or "",
            entry_type=attrs.get("entry_type") or "",
            has_children=bool(attrs.get("has_children")),
            updated_at=attrs.get("updated_at") or "",
            parse_status=attrs.get("parse_status") or "",
            download_url=links.get("download") or "",
            raw=item,
        )

    async def get_entry_content(self, entry_id: str) -> Dict[str, Any]:
        """获取线上文档正文（仅 page，content_type=html）。

        返回 {name, html_content, has_children}。
        响应形态兼容两种：JSON API 包裹（{"data": {...}}）与顶层平铺字段
        （快照 §4.5 直接列出 name/html_content，未明示包裹层）——真机联调确认后收敛。
        """
        data = await self._request(
            "GET", f"/v1/kb/entries/{entry_id}/content", params={"content_type": "html"}
        )
        attrs = data.get("data") if isinstance(data.get("data"), dict) else data
        attrs = attrs or {}
        return {
            "name": attrs.get("name") or "",
            "html_content": attrs.get("html_content") or "",
            "has_children": bool(attrs.get("has_children")),
        }

    async def download_file(self, entry_id: str, dest_path: str) -> Dict[str, Any]:
        """下载知识附件原件到 dest_path（详情取 links.download，60 分钟有效，取到即下载）。

        返回 {file_path, size_bytes, filename}。
        """
        import os

        entry = await self.get_entry(entry_id)
        if not entry.download_url:
            raise LexiangError(-1, f"知识节点无下载链接（entry_type={entry.entry_type}）")

        # 链接可能是绝对 URL 或相对路径；统一拼接绝对地址
        url = entry.download_url
        if url.startswith("/"):
            url = f"https://lxapi.lexiangla.com{url}"

        filename = os.path.basename(urlparse(url).path) or f"{entry.name}"
        await asyncio.to_thread(os.makedirs, os.path.dirname(dest_path), exist_ok=True)
        try:
            async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
                async with client.stream("GET", url) as resp:
                    if resp.status_code >= 400:
                        raise LexiangError(resp.status_code, f"乐享文件下载失败 HTTP {resp.status_code}")
                    size = 0
                    # 写盘走 to_thread（假异步规范）：同步 IO 不阻塞事件循环
                    f = await asyncio.to_thread(open, dest_path, "wb")
                    try:
                        async for chunk in resp.aiter_bytes(65536):
                            await asyncio.to_thread(f.write, chunk)
                            size += len(chunk)
                    finally:
                        await asyncio.to_thread(f.close)
        except httpx.HTTPError as e:
            raise LexiangError(-1, f"乐享文件下载网络异常：{e}") from e
        return {"file_path": dest_path, "size_bytes": size, "filename": filename}
