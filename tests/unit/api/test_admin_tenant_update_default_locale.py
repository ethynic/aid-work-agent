"""平台后台租户更新入口（PUT /api/saas/tenants/{tenant_id}）的 default_locale 处理。

覆盖：
- 合法值（en / en-US 归一化）透传到 TenantDB.update；
- 显式传 null 清空（恢复 zh-CN 默认），仍落入 UPDATE 而非被跳过；
- 不支持的语言返回失败且不落库。
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.saas.api import tenant_mgmt

_PLATFORM_ADMIN = {"user_id": "p1", "tenant_id": None, "role": "platform_admin"}
_AUTH = {"Authorization": "Bearer test_token"}


def _tenant_row(**overrides):
    row = {
        "tenant_id": "tenant_1",
        "company_name": "公司A",
        "contact_name": None,
        "contact_phone": None,
        "initial_admin_name": None,
        "initial_admin_phone": None,
        "status": "active",
        "plan": "basic",
        "tenant_type": "test",
        "max_instances": 5,
        "max_users": 50,
        "expire_at": None,
        "tenant_code": "ABCD",
        "settings": "{}",
        "logo_file_id": None,
        "default_locale": None,
    }
    row.update(overrides)
    return row


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(tenant_mgmt, "require_admin", lambda request: dict(_PLATFORM_ADMIN))
    app = FastAPI()
    app.include_router(tenant_mgmt.router)
    return TestClient(app, raise_server_exceptions=False)


class TestAdminUpdateTenantDefaultLocale:
    def test_valid_locale_written(self, client):
        existing = _tenant_row()
        updated = _tenant_row(default_locale="en")
        captured = {}

        def fake_update(tenant_id, **kwargs):
            captured.update(kwargs)
            return True

        with patch("src.saas.api.tenant_mgmt.TenantDB.get_by_id", side_effect=[existing, updated]), \
             patch("src.saas.api.tenant_mgmt.TenantDB.update", side_effect=fake_update):
            resp = client.put("/api/saas/tenants/tenant_1", headers=_AUTH,
                              json={"default_locale": "en-US"})
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        assert captured.get("default_locale") == "en"

    def test_null_clears_to_none(self, client):
        existing = _tenant_row(default_locale="en")
        updated = _tenant_row(default_locale=None)
        captured = {}

        def fake_update(tenant_id, **kwargs):
            captured.update(kwargs)
            return True

        with patch("src.saas.api.tenant_mgmt.TenantDB.get_by_id", side_effect=[existing, updated]), \
             patch("src.saas.api.tenant_mgmt.TenantDB.update", side_effect=fake_update):
            resp = client.put("/api/saas/tenants/tenant_1", headers=_AUTH,
                              json={"default_locale": None})
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        # None 必须传到底层（清空恢复 zh-CN），不能被普通字段的 None 跳过逻辑吞掉
        assert captured.get("default_locale") is None

    def test_unsupported_language_rejected(self, client):
        existing = _tenant_row()
        with patch("src.saas.api.tenant_mgmt.TenantDB.get_by_id", return_value=existing), \
             patch("src.saas.api.tenant_mgmt.TenantDB.update") as mock_update:
            # 与租户设置端点同口径：不支持的语言归一化失败 -> HTTP 400（校验在 try 块外直接冒泡）
            resp = client.put("/api/saas/tenants/tenant_1", headers=_AUTH,
                              json={"default_locale": "ja"})
        assert resp.status_code == 400
        mock_update.assert_not_called()

    def test_field_omitted_not_touched(self, client):
        existing = _tenant_row()
        captured = {}

        def fake_update(tenant_id, **kwargs):
            captured.update(kwargs)
            return True

        with patch("src.saas.api.tenant_mgmt.TenantDB.get_by_id", side_effect=[existing, existing]), \
             patch("src.saas.api.tenant_mgmt.TenantDB.update", side_effect=fake_update):
            resp = client.put("/api/saas/tenants/tenant_1", headers=_AUTH,
                              json={"company_name": "新名称"})
        assert resp.status_code == 200
        assert "default_locale" not in captured


class TestAdminCreateTenantDefaultLocale:
    """创建租户（POST /api/saas/tenants）支持指定默认语言"""

    def test_valid_locale_written_on_create(self, client):
        captured = {}
        with patch("src.saas.api.tenant_mgmt.TenantDB.create",
                   side_effect=lambda **kw: (captured.update(kw), _tenant_row(default_locale=kw.get("default_locale")))[1]):
            resp = client.post("/api/saas/tenants", headers=_AUTH,
                               json={"company_name": "公司B", "tenant_code": "WXYZ",
                                     "default_locale": "en"})
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        assert captured.get("default_locale") == "en"

    def test_empty_locale_defaults_to_none(self, client):
        captured = {}
        with patch("src.saas.api.tenant_mgmt.TenantDB.create",
                   side_effect=lambda **kw: (captured.update(kw), _tenant_row())[1]):
            resp = client.post("/api/saas/tenants", headers=_AUTH,
                               json={"company_name": "公司C", "tenant_code": "QRST",
                                     "default_locale": ""})
        assert resp.status_code == 200
        assert captured.get("default_locale") is None

    def test_unsupported_language_rejected_on_create(self, client):
        with patch("src.saas.api.tenant_mgmt.TenantDB.create") as mock_create:
            resp = client.post("/api/saas/tenants", headers=_AUTH,
                               json={"company_name": "公司D", "tenant_code": "JKLM",
                                     "default_locale": "fr"})
        assert resp.status_code == 400
        mock_create.assert_not_called()
