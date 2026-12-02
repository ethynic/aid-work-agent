"""租户级默认语言（tenants.default_locale）配置入口单测

覆盖 PATCH /api/saas/tenants/me 的 default_locale 归一化校验（_clean_default_locale）
与 TenantDB.update 对该字段的放行（含 None 清空语义）。
"""

import pytest
from unittest.mock import patch, MagicMock

from fastapi import HTTPException

from src.saas.api.tenant_mgmt import _clean_default_locale
from src.saas.db.tenant_db import TenantDB


class TestCleanDefaultLocale:
    """_clean_default_locale 归一化校验"""

    def test_valid_en(self):
        assert _clean_default_locale("en") == "en"

    def test_valid_en_us_normalized(self):
        # en-US / en 归一化到主代码 en
        assert _clean_default_locale("en-US") == "en"

    def test_valid_zh_cn(self):
        assert _clean_default_locale("zh-CN") == "zh-CN"

    def test_valid_zh_hans_cn_normalized(self):
        assert _clean_default_locale("zh-Hans-CN") == "zh-CN"

    def test_empty_string_clears_to_none(self):
        # 空串 = 清除（恢复 zh-CN 默认）
        assert _clean_default_locale("") is None

    def test_none_clears_to_none(self):
        assert _clean_default_locale(None) is None

    def test_unsupported_language_rejected(self):
        # 不支持的语言 fail-fast 400（与实例级 default_locale 口径一致）
        with pytest.raises(HTTPException) as exc:
            _clean_default_locale("ja")
        assert exc.value.status_code == 400

    def test_whitespace_only_rejected(self):
        # 纯空白为非空非法语言，与实例级 default_locale 口径一致判 400
        with pytest.raises(HTTPException) as exc:
            _clean_default_locale("  ")
        assert exc.value.status_code == 400


class TestTenantDbUpdateAllowsDefaultLocale:
    """TenantDB.update 放行 default_locale，None 表示清空而非跳过"""

    @staticmethod
    def _make_conn():
        conn = MagicMock()
        cursor = MagicMock()
        cursor.rowcount = 1
        cursor.fetchone.return_value = {"cnt": 0}
        conn.cursor.return_value = cursor
        conn.__enter__ = MagicMock(return_value=conn)
        conn.__exit__ = MagicMock(return_value=False)
        return conn, cursor

    def test_update_writes_value(self):
        conn, cursor = self._make_conn()
        with patch("src.saas.db.tenant_db.get_db_connection", return_value=conn), \
             patch("src.saas.db.tenant_db.invalidate_tenant_cache"):
            ok = TenantDB.update("t1", default_locale="en")
        assert ok is True
        sql = cursor.execute.call_args_list[-1][0][0]
        assert "default_locale = %s" in sql

    def test_update_none_clears(self):
        # None 必须落库清空（恢复 zh-CN），不能像普通字段一样被跳过
        conn, cursor = self._make_conn()
        with patch("src.saas.db.tenant_db.get_db_connection", return_value=conn), \
             patch("src.saas.db.tenant_db.invalidate_tenant_cache"):
            ok = TenantDB.update("t1", default_locale=None)
        assert ok is True
        sql = cursor.execute.call_args_list[-1][0][0]
        assert "default_locale = %s" in sql

    def test_update_invalid_field_skipped(self):
        # 非白名单字段仍被拒绝
        conn, cursor = self._make_conn()
        with patch("src.saas.db.tenant_db.get_db_connection", return_value=conn), \
             patch("src.saas.db.tenant_db.invalidate_tenant_cache"):
            ok = TenantDB.update("t1", evil_field="x")
        assert ok is False
        cursor.execute.assert_not_called()
