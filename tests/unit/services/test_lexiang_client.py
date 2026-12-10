"""乐享 OpenAPI 客户端单测：token 缓存复用、错误分类、401 重试、列表解析、下载（全 mock）"""

import json
from unittest.mock import patch

import httpx
import pytest

import src.services.lexiang_kb.client as cli_mod
from src.services.lexiang_kb.client import (
    API_BASE,
    LexiangAuthError,
    LexiangClient,
    LexiangCredentials,
    LexiangError,
    LexiangPermissionError,
    LexiangRateLimitError,
)

CREDS = LexiangCredentials(app_key="ak-test", app_secret="sk-test")
TOKEN = "tok-12345"


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.deleted = []

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value

    def delete(self, key):
        self.deleted.append(key)
        return self.store.pop(key, None) is not None


# 当前测试的响应 handler（单点补丁机制：AsyncClient 只在 autouse fixture 替换一次，
# 每个测试通过 _current 指针切换 handler，避免多层 patch 叠加泄漏）
_current = {"handler": None}


@pytest.fixture(autouse=True)
def _patch_httpx_async_client(monkeypatch):
    original = httpx.AsyncClient

    def patched(**kwargs):
        handler = _current["handler"]
        kwargs.pop("transport", None)
        assert handler is not None, "测试未设置 _current['handler']"
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(cli_mod.httpx, "AsyncClient", patched)
    yield
    _current["handler"] = None


def _mk_client(redis=None, handler=None):
    """构造测试客户端；handler 经 _current 指针生效（fixture 已统一替换 AsyncClient）"""
    _current["handler"] = handler
    return LexiangClient(CREDS, tenant_id="t1", redis=redis or FakeRedis())


# ------------------------------- token -------------------------------

async def test_fetch_token_success_and_cache():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path == "/cgi-bin/token"
        body = json.loads(request.content)
        assert body["grant_type"] == "client_credentials"
        assert body["app_key"] == "ak-test"
        return httpx.Response(200, json={"token_type": "Bearer", "expires_in": 7200, "access_token": TOKEN})

    redis = FakeRedis()
    client = _mk_client(redis=redis, handler=handler)
    token = await client.get_access_token()
    assert token == TOKEN
    assert len(calls) == 1
    # 缓存已写入（键带租户维度）
    cached = json.loads(redis.store["lxkb_token:t1"])
    assert cached["access_token"] == TOKEN

    # 第二次取走缓存，不再发请求
    token2 = await client.get_access_token()
    assert token2 == TOKEN
    assert len(calls) == 1


async def test_fetch_token_invalid_app_key():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(400, json={"errors": {"app_key": ["app key 是无效的."]}})
        raise AssertionError("不应发出业务请求")

    client = _mk_client(handler=handler)
    with pytest.raises(LexiangAuthError):
        await client.get_access_token()


async def test_fetch_token_wrong_secret():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(401, json={"errors": {"detail": "app_secret错误,请核对"}})
        raise AssertionError("不应发出业务请求")

    client = _mk_client(handler=handler)
    with pytest.raises(LexiangAuthError):
        await client.get_access_token()


async def test_invalidate_token_cache():
    redis = FakeRedis()
    redis.store["lxkb_token:t1"] = json.dumps({"access_token": TOKEN})
    client = _mk_client(redis=redis)
    await client.invalidate_token_cache()
    assert redis.deleted == ["lxkb_token:t1"]
    assert "lxkb_token:t1" not in redis.store


# ------------------------------- 业务请求与错误分类 -------------------------------

async def test_request_401_clears_cache_and_retries_once():
    """401：清 token 缓存重取一次；重取后仍 401 则 LexiangAuthError"""
    state = {"token_requests": 0, "api_calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            state["token_requests"] += 1
            return httpx.Response(200, json={"access_token": f"tok-{state['token_requests']}"})
        state["api_calls"] += 1
        return httpx.Response(401, json={"errors": {"detail": "unauthorized"}})

    redis = FakeRedis()
    client = _mk_client(redis=redis, handler=handler)
    with pytest.raises(LexiangAuthError):
        await client.list_teams()
    # token 获取 2 次（首次 + 401 清缓存后重取），业务请求 2 次（首次 + 重试一次）
    assert state["token_requests"] == 2
    assert state["api_calls"] == 2


async def test_request_403_permission_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        return httpx.Response(403, json={"errors": {"detail": "permission denied"}})

    client = _mk_client(handler=handler)
    with pytest.raises(LexiangPermissionError):
        await client.list_teams()


async def test_request_429_rate_limit():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        return httpx.Response(429, json={"errors": {"detail": "too many requests"}})

    client = _mk_client(handler=handler)
    with pytest.raises(LexiangRateLimitError):
        await client.list_teams()


async def test_request_500_generic_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        return httpx.Response(500, text="oops")

    client = _mk_client(handler=handler)
    with pytest.raises(LexiangError) as exc_info:
        await client.list_teams()
    assert exc_info.value.status_code == 500


# ------------------------------- 列表接口解析 -------------------------------

async def test_list_teams_parsing():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        assert request.url.params.get("limit") == "100"
        return httpx.Response(200, json={
            "data": [
                {"id": "tm-1", "attributes": {"name": "销售团队", "code": "k10001", "is_secret": "0"}},
                {"id": "tm-2", "attributes": {"name": "研发团队", "code": "k10002", "is_secret": 1}},
            ],
            "meta": {"page_token": "cursor-next"},
        })

    client = _mk_client(handler=handler)
    teams, next_token = await client.list_teams()
    assert [t.team_id for t in teams] == ["tm-1", "tm-2"]
    assert teams[0].name == "销售团队"
    assert teams[1].is_secret is True  # is_secret 数字 1 也识别
    assert next_token == "cursor-next"


async def test_list_spaces_parsing_root_entry():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        assert request.url.params.get("team_id") == "tm-1"
        return httpx.Response(200, json={
            "data": [{
                "id": "sp-1",
                "attributes": {"name": "产品手册"},
                "relationships": {"root_entry": {"data": {"id": "root-1"}}},
            }],
            "meta": {"page_token": ""},
        })

    client = _mk_client(handler=handler)
    spaces, next_token = await client.list_spaces("tm-1")
    assert spaces[0].space_id == "sp-1"
    assert spaces[0].root_entry_id == "root-1"
    assert next_token == ""  # 空串 = 无下一页


async def test_list_entries_parsing():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        assert request.url.params.get("space_id") == "sp-1"
        assert request.url.params.get("parent_id") == "root-1"
        return httpx.Response(200, json={
            "data": [
                {"id": "e1", "attributes": {"name": "目录A", "entry_type": "folder", "has_children": True, "updated_at": "2026-12-01T10:00:00+08:00"}},
                {"id": "e2", "attributes": {"name": "文档B", "entry_type": "page", "has_children": False}},
            ],
            "meta": {},
        })

    client = _mk_client(handler=handler)
    entries, next_token = await client.list_entries("sp-1", parent_id="root-1")
    assert entries[0].entry_type == "folder" and entries[0].has_children
    assert entries[1].entry_type == "page"
    assert next_token == ""


# ------------------------------- 详情 / 内容 / 下载 -------------------------------

async def test_get_entry_content():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/token":
            return httpx.Response(200, json={"access_token": TOKEN})
        assert request.url.path == "/cgi-bin/v1/kb/entries/e1/content"
        assert request.url.params.get("content_type") == "html"
        return httpx.Response(200, json={"name": "文档", "html_content": "<p>hi</p>", "has_children": False})

    client = _mk_client(handler=handler)
    content = await client.get_entry_content("e1")
    assert content["html_content"] == "<p>hi</p>"


async def test_download_file_no_link_raises(tmp_path):
    async def fake_get_entry(entry_id):
        from src.services.lexiang_kb.client import KbEntry

        return KbEntry(entry_id=entry_id, name="f", entry_type="file", download_url="")

    client = _mk_client(handler=lambda req: None)  # 不会发请求（get_entry 已打桩）
    with patch.object(client, "get_entry", side_effect=fake_get_entry):
        with pytest.raises(LexiangError):
            await client.download_file("e1", str(tmp_path / "out.bin"))


async def test_download_file_stream(tmp_path):
    """下载链接取到即写盘（60 分钟时效，不落 URL）"""
    async def fake_get_entry(entry_id):
        from src.services.lexiang_kb.client import KbEntry

        return KbEntry(entry_id=entry_id, name="f", entry_type="file",
                       download_url="/kb_files/abc123/report.pdf")

    client = _mk_client(handler=lambda req: None)  # 不会发请求（get_entry 已打桩）
    with patch.object(client, "get_entry", side_effect=fake_get_entry):
        with patch.object(cli_mod.httpx, "AsyncClient") as mock_async:
            mock_resp = httpx.Response(200, content=b"PDFDATA", request=httpx.Request("GET", "https://x"))

            class FakeStreamCtx:
                async def __aenter__(self):
                    return mock_resp

                async def __aexit__(self, *exc):
                    return False

            class FakeAsyncClient:
                def __init__(self, *a, **kw):
                    pass

                def stream(self, method, url):
                    assert url.endswith("/kb_files/abc123/report.pdf")
                    return FakeStreamCtx()

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *exc):
                    return False

            mock_async.side_effect = FakeAsyncClient
            result = await client.download_file("e1", str(tmp_path / "out"))

    assert result["size_bytes"] == 7
    assert result["filename"].endswith(".pdf")
    with open(result["file_path"], "rb") as f:
        assert f.read() == b"PDFDATA"
