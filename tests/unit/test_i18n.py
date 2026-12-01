"""src/core/i18n 轻量消息目录单元测试（设计 docs/system/design-i18n-multilanguage-support.md §5.1）"""

import pytest

from src.core.i18n import (
    DEFAULT_LOCALE,
    clear_locale,
    get_locale,
    normalize_locale,
    set_locale,
    t,
)


@pytest.fixture(autouse=True)
def _isolate_locale():
    """每个用例前后清空 ContextVar，防测试间串扰"""
    clear_locale()
    yield
    clear_locale()


class TestNormalizeLocale:
    def test_zh_variants(self):
        assert normalize_locale("zh-CN") == "zh-CN"
        assert normalize_locale("zh-cn") == "zh-CN"
        assert normalize_locale("zh_Hans_CN") == "zh-CN"
        assert normalize_locale("zh") == "zh-CN"

    def test_en_variants(self):
        assert normalize_locale("en") == "en"
        assert normalize_locale("en-US") == "en"
        assert normalize_locale("en-GB") == "en"

    def test_unsupported_and_invalid(self):
        assert normalize_locale("ja") is None
        assert normalize_locale("") is None
        assert normalize_locale(None) is None
        assert normalize_locale(123) is None  # type: ignore[arg-type]


class TestContextVar:
    def test_default(self):
        assert get_locale() == DEFAULT_LOCALE

    def test_set_and_clear(self):
        set_locale("en-US")
        assert get_locale() == "en"
        clear_locale()
        assert get_locale() == DEFAULT_LOCALE

    def test_set_unsupported_ignored(self):
        set_locale("ja")
        assert get_locale() == DEFAULT_LOCALE


class TestT:
    def test_known_key_zh(self):
        assert t("errors.insufficient_credit", locale="zh-CN") == "积分余额不足，请充值后重试"

    def test_known_key_en(self):
        assert "credit" in t("errors.insufficient_credit", locale="en").lower()

    def test_missing_key_falls_back_to_key(self):
        assert t("no.such.key", locale="en") == "no.such.key"

    def test_en_missing_key_falls_back_zh(self):
        # en 目录缺 key 时回落 zh-CN 原文（fail-open，不抛异常）
        assert t("common.confirm", locale="en") == "Confirm"

    def test_interpolation(self):
        text = t("common.table.page_info", locale="zh-CN", **{"from": 1, "to": 20, "total": 100})
        assert "100" in text and "1-20" in text

    def test_interpolation_failure_fails_open(self):
        # 插值参数缺失不抛异常，返回原文
        text = t("common.table.page_info", locale="zh-CN")
        assert "{from}-{to}" in text

    def test_uses_context_locale_by_default(self):
        set_locale("en")
        assert "credit" in t("errors.insufficient_credit").lower()
