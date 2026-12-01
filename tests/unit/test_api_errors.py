"""ApiError 与 install_api_error_handler 单元测试（设计 §5.2 error_code 补齐）

覆盖：
- ApiError 继承 HTTPException（既有 except HTTPException 兼容、status_code/detail 属性）
- handler 返回结构：success/error_code/error/detail/debug
- ApiError 无 error_code 时响应体省略该字段
- debug 字段经 sanitize_error_info 脱敏（含 password 的 debug 被过滤）
- detail 与 error 同值（兼容前端 body.detail || body.error 读取习惯）
"""

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api.api_errors import ApiError, install_api_error_handler


def _build_app() -> FastAPI:
    app = FastAPI()
    install_api_error_handler(app)

    @app.get("/boom")
    async def boom():
        raise ApiError(status_code=403, error="无权访问该文档",
                       error_code="forbidden", debug="tenant=A user_id=u1")

    @app.get("/no-code")
    async def no_code():
        raise ApiError(status_code=404, error="文档不存在")

    @app.get("/leaky")
    async def leaky():
        raise ApiError(status_code=500, error="操作失败",
                       error_code="internal_error",
                       debug="password=secret123 api-key=sk-abc token=tok-xyz")

    return app


@pytest.fixture
def client():
    return TestClient(_build_app(), raise_server_exceptions=False)


def _body(resp) -> dict:
    return resp.json()


def test_api_error_inherits_http_exception():
    """ApiError 继承 HTTPException，保持既有 except/属性兼容"""
    exc = ApiError(status_code=403, error="无权访问", error_code="forbidden")
    assert isinstance(exc, HTTPException)
    assert exc.status_code == 403
    assert exc.detail == "无权访问"
    assert exc.error_code == "forbidden"


def test_handler_response_structure(client):
    """handler 返回 success/error_code/error/detail/debug 完整结构"""
    resp = client.get("/boom")
    assert resp.status_code == 403
    body = _body(resp)
    assert body["success"] is False
    assert body["error_code"] == "forbidden"
    assert body["error"] == "无权访问该文档"
    # detail 与 error 同值：兼容前端 body.detail || body.error 读取
    assert body["detail"] == "无权访问该文档"
    assert body["debug"] == "tenant=A user_id=u1"


def test_handler_omits_error_code_when_absent(client):
    """无 error_code 时响应体省略该字段，error/detail 兜底不变"""
    resp = client.get("/no-code")
    assert resp.status_code == 404
    body = _body(resp)
    assert body["success"] is False
    assert "error_code" not in body
    assert body["error"] == "文档不存在"
    assert body["detail"] == "文档不存在"


def test_handler_sanitizes_debug(client):
    """debug 中的 password/api-key/token 模式经 sanitize_error_info 脱敏"""
    resp = client.get("/leaky")
    body = _body(resp)
    debug = body["debug"]
    assert "secret123" not in debug
    assert "sk-abc" not in debug
    assert "tok-xyz" not in debug
