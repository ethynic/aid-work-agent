"""台账读取侧的计费段名称对照单测（Phase 8e）。

旧代码名（2026-12-22 之前写入）在读取时对照成可读名称，不改库里的值：
- `GET /credits/detail`（src/api/client_routes.py）的返回项 stage；
- 管理后台客户端运行日志列表 `client_usage_mgmt._serialize` 的 item["stage"]。
新名称原样返回；按旧代码名筛选（服务端 SQL WHERE）不受影响。
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.services.association_billing_stage import (
    BASIC_INFO_EXTRACT,
    LEGACY_STAGE_NAMES,
    display_stage,
)


pytestmark = [pytest.mark.unit, pytest.mark.api]


def _row(stage: str) -> dict:
    return {
        "created_at": datetime(2026, 12, 22, 10, 0, 0),
        "credit_cost": 2.0,
        "raw_credit_cost": 0.2,
        "association_name": "测试协会",
        "stage": stage,
        "status": "success",
        "model": "deepseek-flash",
        "total_tokens": 1200,
        "session_id": None,
    }


# ============== GET /credits/detail ==============

class TestCreditsDetailStageNames:

    def _call(self, monkeypatch, rows):
        from src.api import client_routes

        binding = SimpleNamespace(binding_id="cb_read", tenant_id="tenant_read")
        cursor = MagicMock()
        cursor.fetchall.return_value = rows
        mock_conn = MagicMock()
        mock_conn.return_value.__enter__.return_value.cursor.return_value = cursor
        monkeypatch.setattr("src.db.database.get_db_connection", mock_conn)
        import asyncio

        return asyncio.run(client_routes.get_credits_detail(binding=binding, limit=100))

    def test_legacy_codes_are_mapped_to_readable_names(self, monkeypatch):
        body = self._call(
            monkeypatch, [_row("official_profile"), _row("wechat_mobile")],
        )
        stages = [item["stage"] for item in body["items"]]
        assert stages == [
            LEGACY_STAGE_NAMES["official_profile"],
            display_stage("wechat_mobile"),
        ]

    def test_new_names_pass_through_unchanged(self, monkeypatch):
        body = self._call(monkeypatch, [_row(BASIC_INFO_EXTRACT)])
        assert body["items"][0]["stage"] == BASIC_INFO_EXTRACT


# ============== 管理后台列表 _serialize ==============

class TestClientUsageMgmtSerializeStageNames:

    def test_serialize_maps_legacy_code(self):
        from src.saas.api.client_usage_mgmt import _serialize

        item = _serialize(_row("search_profile"))
        assert item["stage"] == LEGACY_STAGE_NAMES["search_profile"]

    def test_serialize_keeps_new_name_and_other_stages(self):
        from src.saas.api.client_usage_mgmt import _serialize

        assert _serialize(_row(BASIC_INFO_EXTRACT))["stage"] == BASIC_INFO_EXTRACT
        # 非协会客户端的遥测/LLM stage 原样（如 run_start、llm、ocr）
        assert _serialize(_row("run_start"))["stage"] == "run_start"
        assert _serialize(_row("llm"))["stage"] == "llm"

    def test_serialize_empty_stage_stays_empty(self):
        from src.saas.api.client_usage_mgmt import _serialize

        assert _serialize(_row(""))["stage"] == ""
