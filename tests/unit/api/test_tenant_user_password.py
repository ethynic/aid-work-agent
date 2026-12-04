"""管理员重置用户密码 + 登录态改密 单元测试。

覆盖：
- POST /api/saas/users/{user_id}/reset_password（租户隔离 / 外部用户拒绝 / 平台管理员拒绝 / 成功路径）
- POST /api/auth/change-password（旧密码错误 / 新密码规则 / 成功清除 must_change_password）
"""
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.saas.api import tenant_users as tenant_users_api
from src.api import auth as auth_api


def _make_db(fetchone_return=None, fetchall_return=None):
    """构造 get_db_connection 上下文管理器 mock"""
    cursor = MagicMock()
    cursor.fetchone.return_value = fetchone_return
    cursor.fetchall.return_value = fetchall_return or []
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def fake_db():
        yield conn

    return fake_db, cursor, conn


@pytest.fixture
def client(monkeypatch):
    """最小 app 挂 tenant_users 路由，鉴权与 DB 边界 mock"""
    app = FastAPI()
    app.include_router(tenant_users_api.router)

    admin = {"user_id": "admin1", "tenant_id": "t1", "role": "tenant_admin"}
    monkeypatch.setattr(tenant_users_api, "require_admin", lambda request: admin)

    fake_db, cursor, conn = _make_db()
    monkeypatch.setattr(tenant_users_api, "get_db_connection", fake_db)

    from src.services import behavior_log
    monkeypatch.setattr(behavior_log, "record_behavior", AsyncMock())

    yield TestClient(app, raise_server_exceptions=False), cursor, conn, monkeypatch


class TestResetUserPassword:
    def test_reset_password_success(self, client):
        """成功重置：返回一次性临时密码，UserDB.reset_password 被调用且哈希落库"""
        tc, cursor, conn, monkeypatch = client
        user_row = {"user_id": "u1", "tenant_id": "t1", "source": None, "role": "user"}
        with patch.object(tenant_users_api.UserDB, "get_by_id", return_value=user_row), \
             patch.object(tenant_users_api.UserDB, "reset_password", return_value=True) as mock_reset, \
             patch.object(tenant_users_api, "hash_password", return_value="hashed"):
            resp = tc.post("/api/saas/users/u1/reset_password", json={})

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        temp = data["temp_password"]
        # 临时密码满足强度规则（字母+数字，>=8 位）
        import re
        assert re.match(r"^(?=.*[A-Za-z])(?=.*\d).{8,50}$", temp)
        mock_reset.assert_called_once_with("u1", "hashed")

    def test_reset_password_external_user_rejected(self, client):
        """外部渠道用户不允许重置密码"""
        tc, cursor, conn, monkeypatch = client
        user_row = {"user_id": "u1", "tenant_id": "t1", "source": "wecom_kf", "role": "user"}
        with patch.object(tenant_users_api.UserDB, "get_by_id", return_value=user_row):
            resp = tc.post("/api/saas/users/u1/reset_password", json={})
        assert resp.status_code == 200
        assert resp.json()["success"] is False

    def test_reset_password_platform_admin_rejected(self, client):
        """平台管理员密码走 QBTOKEN 机制，不允许管理员重置"""
        tc, cursor, conn, monkeypatch = client
        user_row = {"user_id": "u1", "tenant_id": "t1", "source": None, "role": "platform_admin"}
        with patch.object(tenant_users_api.UserDB, "get_by_id", return_value=user_row):
            resp = tc.post("/api/saas/users/u1/reset_password", json={})
        assert resp.json()["success"] is False

    def test_reset_password_cross_tenant_404(self, client):
        """跨租户用户返回 404（租户隔离）"""
        tc, cursor, conn, monkeypatch = client
        user_row = {"user_id": "u2", "tenant_id": "t2", "source": None, "role": "user"}
        with patch.object(tenant_users_api.UserDB, "get_by_id", return_value=user_row):
            resp = tc.post("/api/saas/users/u2/reset_password", json={})
        assert resp.status_code == 404

    def test_reset_password_invalidates_tokens(self, client):
        """重置成功后作废该用户全部登录 token"""
        tc, cursor, conn, monkeypatch = client
        user_row = {"user_id": "u1", "tenant_id": "t1", "source": None, "role": "user"}
        # 第一次连接查 tokens，第二次连接 DELETE
        token_rows = [{"token": "tok-1"}, {"token": "tok-2"}]
        with patch.object(tenant_users_api.UserDB, "get_by_id", return_value=user_row), \
             patch.object(tenant_users_api.UserDB, "reset_password", return_value=True), \
             patch.object(tenant_users_api, "hash_password", return_value="hashed"):
            cursor.fetchall.return_value = token_rows
            resp = tc.post("/api/saas/users/u1/reset_password", json={})
            cursor.fetchall.return_value = []
        assert resp.json()["success"] is True
        # DELETE FROM tokens 被执行（最后一次 execute 调用）
        delete_calls = [c for c in cursor.execute.call_args_list if "DELETE FROM tokens" in str(c)]
        assert len(delete_calls) >= 1


@pytest.fixture
def auth_client(monkeypatch):
    """最小 app 挂 /api/auth/change-password，token 解析与 DB 边界 mock"""
    app = FastAPI()
    app.include_router(auth_api.router)

    monkeypatch.setattr(auth_api, "get_current_user", lambda request: {"user_id": "u1"})

    from src.services import behavior_log
    monkeypatch.setattr(behavior_log, "record_behavior", AsyncMock())

    yield TestClient(app, raise_server_exceptions=False), monkeypatch


class TestChangePassword:
    def test_change_password_old_wrong(self, auth_client):
        """旧密码错误返回失败"""
        tc, monkeypatch = auth_client
        user_row = {"user_id": "u1", "password_hash": "old_hash", "role": "user", "tenant_id": "t1"}
        fake_db, cursor, conn = _make_db(fetchone_return=user_row)
        monkeypatch.setattr(auth_api, "get_db_connection", fake_db)
        with patch.object(auth_api, "verify_password", side_effect=[False, False]):
            resp = tc.post("/api/auth/change-password",
                           json={"old_password": "wrong", "new_password": "abc12345"})
        assert resp.json()["success"] is False
        assert resp.json()["error_code"] == "unauthorized"

    def test_change_password_user_without_password(self, auth_client):
        """未设置密码的用户引导联系管理员"""
        tc, monkeypatch = auth_client
        fake_db, cursor, conn = _make_db(fetchone_return={"user_id": "u1", "password_hash": None})
        monkeypatch.setattr(auth_api, "get_db_connection", fake_db)
        resp = tc.post("/api/auth/change-password",
                       json={"old_password": "x", "new_password": "abc12345"})
        assert resp.json()["success"] is False

    def test_change_password_rule_violated(self, auth_client):
        """新密码不符合强度规则被拒绝"""
        tc, monkeypatch = auth_client
        user_row = {"user_id": "u1", "password_hash": "old_hash", "role": "user", "tenant_id": "t1"}
        fake_db, cursor, conn = _make_db(fetchone_return=user_row)
        monkeypatch.setattr(auth_api, "get_db_connection", fake_db)
        with patch.object(auth_api, "verify_password", side_effect=[True, False]):
            resp = tc.post("/api/auth/change-password",
                           json={"old_password": "oldpass1", "new_password": "short"})
        assert resp.json()["success"] is False
        assert resp.json()["error_code"] == "invalid_params"

    def test_change_password_success(self, auth_client):
        """成功改密：UserDB.change_password 落库（清除 must_change_password）"""
        tc, monkeypatch = auth_client
        user_row = {"user_id": "u1", "password_hash": "old_hash", "role": "user", "tenant_id": "t1"}
        fake_db, cursor, conn = _make_db(fetchone_return=user_row)
        monkeypatch.setattr(auth_api, "get_db_connection", fake_db)
        with patch.object(auth_api, "verify_password", side_effect=[True, False]), \
             patch.object(auth_api.UserDB, "change_password", return_value=True) as mock_change, \
             patch.object(auth_api, "hash_password", return_value="new_hash"):
            resp = tc.post("/api/auth/change-password",
                           json={"old_password": "oldpass1", "new_password": "newpass1"})
        assert resp.json()["success"] is True
        mock_change.assert_called_once_with("u1", "new_hash")

    def test_change_password_same_as_old_rejected(self, auth_client):
        """新密码与旧密码相同被拒绝"""
        tc, monkeypatch = auth_client
        user_row = {"user_id": "u1", "password_hash": "old_hash", "role": "user", "tenant_id": "t1"}
        fake_db, cursor, conn = _make_db(fetchone_return=user_row)
        monkeypatch.setattr(auth_api, "get_db_connection", fake_db)
        # 第二次 verify_password（新旧相同比对）返回 True
        with patch.object(auth_api, "verify_password", side_effect=[True, True]):
            resp = tc.post("/api/auth/change-password",
                           json={"old_password": "samepass1", "new_password": "samepass1"})
        assert resp.json()["success"] is False


class TestUserDBPasswordSqlShape:
    """回归锁：get_current_timestamp() 返回 SQL 关键字 CURRENT_TIMESTAMP，
    只能内插进 SQL，不能作为 %s 参数值（会被引号包成字面量导致
    invalid input syntax for type timestamp，2026-12-04 agent2 改密 500 事故）"""

    def test_change_password_sql_interpolates_timestamp(self):
        from src.db import models as db_models
        fake_db, cursor, conn = _make_db()
        cursor.rowcount = 1
        with patch.object(db_models, "get_db_connection", fake_db):
            db_models.UserDB.change_password("u1", "new_hash")
        sql, params = cursor.execute.call_args[0]
        assert "updated_at = CURRENT_TIMESTAMP" in sql
        assert params == ("new_hash", "u1")

    def test_reset_password_sql_interpolates_timestamp(self):
        from src.db import models as db_models
        fake_db, cursor, conn = _make_db()
        cursor.rowcount = 1
        with patch.object(db_models, "get_db_connection", fake_db):
            db_models.UserDB.reset_password("u1", "new_hash")
        sql, params = cursor.execute.call_args[0]
        assert "updated_at = CURRENT_TIMESTAMP" in sql
        assert params == ("new_hash", "u1")
