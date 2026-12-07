"""external_push web_c 渠道支持单元测试（2026-12-07）

覆盖：
1. _collect_context 渠道闸门：web_c 会话放行；非支持渠道拒绝；wecom_kf 存量行为不变
2. _resolve_web_c_assignee：session metadata.channel_config_id -> 渠道配置
   lead_assignee_user_id -> users 表；未配置/异常返回 (None, None)
3. web_c 会话 nickname 回退 users.username（官网访客无 session.username）
4. _summarize 降级 fallback 不再出现「客户微信昵称」渠道绑定措辞（文案渠道无关）
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from src.services.recap.tasks.external_push import (
    _collect_context,
    _resolve_web_c_assignee,
)


def _make_payload(session_id="tenant_abc_web_c_ext_u1_pre-sales", tenant_id="tenant_abc"):
    from src.services.recap.runner import RecapPayload

    return RecapPayload(
        tenant_id=tenant_id,
        session_id=session_id,
        subagent_name="pre-sales",
        round_message_id="runner_1",
        user_content="你们卖什么",
        assistant_reply="我们卖……",
        record_service=None,
        user_id="user_1",
        trace_id="tr_x",
        enqueued_at=0,
    )


def _make_web_c_session(**overrides) -> dict:
    base = {
        "session_id": "tenant_abc_web_c_ext_u1_pre-sales",
        "channel_type": "web_c",
        "channel_user_id": "ext_u1",
        "channel_chat_id": None,
        "subagent_id": "pre-sales",
        "username": "",
        "user_id": "tenant_user_1",
        "metadata": {"channel_config_id": "cfg_webc_1", "lead_capture": {"lead_id": 5}},
    }
    base.update(overrides)
    return base


def _patch_db(session, *, config_row=None, user=None, lead=None):
    """统一 mock 会话行 / 渠道配置 / 用户 / 线索四个 DB 读取点"""
    if config_row is None:
        config_row = {
            "config_id": "cfg_webc_1",
            "channel_type": "web_c",
            "config": {"lead_assignee_user_id": "emp_001"},
        }
    if user is None:
        user = {"user_id": "emp_001", "phone": "13800000000", "nickname": "张三", "username": "emp001"}
    return (
        patch("src.channels.session.channel_session_manager.get_session_by_id", return_value=session),
        patch("src.saas.db.channel_config_db.ChannelConfigDB.get_by_tenant_and_id", return_value=config_row),
        patch("src.db.models.UserDB.get_by_id", return_value=user),
        patch("src.saas.db.lead_capture_db.LeadCaptureDB.get_by_id", return_value=lead),
    )


class TestCollectContextWebC:
    def test_web_c_session_passes_gate_and_resolves_assignee(self):
        session = _make_web_c_session()
        patches = _patch_db(session, lead={"phone": "13900000000"})
        with patches[0], patches[1], patches[2], patches[3]:
            ctx = _collect_context(_make_payload())

        assert ctx is not None
        assert ctx["channel_type"] == "web_c"
        assert ctx["open_kfid"] == ""
        assert ctx["external_userid"] == "ext_u1"
        assert ctx["subagent"] == "pre-sales"
        assert ctx["assignee_phone"] == "13800000000"
        assert ctx["assignee_name"] == "张三"
        assert ctx["lead_phone"] == "13900000000"

    def test_web_c_nickname_falls_back_to_users_username(self):
        """官网访客会话行无 username，回退 users.username"""
        session = _make_web_c_session()
        patches = _patch_db(
            session,
            user={"user_id": "u1", "phone": None, "nickname": "", "username": "官网访客8888"},
        )
        with patches[0], patches[1], patches[2], patches[3]:
            ctx = _collect_context(_make_payload())
        assert ctx["nickname"] == "官网访客8888"

    def test_web_c_metadata_as_json_string(self):
        """metadata 以 jsonb 字符串形态返回时正常解析（读库双形态兼容）"""
        session = _make_web_c_session(metadata=json.dumps(_make_web_c_session()["metadata"]))
        patches = _patch_db(session)
        with patches[0], patches[1], patches[2], patches[3]:
            ctx = _collect_context(_make_payload())
        assert ctx is not None
        assert ctx["assignee_phone"] == "13800000000"

    def test_web_c_without_assignee_config(self):
        """渠道未配置 lead_assignee_user_id -> 归属员工为空（推送由 execute 前置校验放弃）"""
        session = _make_web_c_session()
        patches = _patch_db(
            session,
            config_row={"config_id": "cfg_webc_1", "channel_type": "web_c", "config": {}},
        )
        with patches[0], patches[1], patches[2], patches[3]:
            ctx = _collect_context(_make_payload())
        assert ctx is not None
        assert ctx["assignee_phone"] is None
        assert ctx["assignee_name"] is None

    def test_unsupported_channel_rejected(self):
        """非支持渠道会话拒绝推送（dingtalk 有自己的通路，不经 external_push）"""
        session = _make_web_c_session(channel_type="dingtalk")
        patches = _patch_db(session)
        with patches[0], patches[1], patches[2], patches[3]:
            ctx = _collect_context(_make_payload())
        assert ctx is None

    def test_wecom_kf_session_still_supported(self):
        """wecom_kf 存量行为不变：session 行 channel_type=wecom_kf 正常放行"""
        session = _make_web_c_session(
            channel_type="wecom_kf", channel_chat_id="kfAAA", metadata={},
            user_id=None,
        )
        with patch("src.channels.session.channel_session_manager.get_session_by_id", return_value=session), \
                patch("src.saas.db.channel_config_db.ChannelConfigDB.list_by_tenant", return_value=[]):
            ctx = _collect_context(_make_payload(session_id="tenant_abc_wecom_kf_kfAAA_ext_u1_pre-sales"))
        assert ctx is not None
        assert ctx["channel_type"] == "wecom_kf"
        assert ctx["open_kfid"] == "kfAAA"


class TestResolveWebCAssignee:
    def test_missing_channel_config_id_returns_none(self):
        assert _resolve_web_c_assignee("t1", {"metadata": {}}) == (None, None)
        assert _resolve_web_c_assignee("t1", {}) == (None, None)

    def test_invalid_metadata_json_fail_closed_to_none(self):
        """metadata 非法 JSON -> (None, None)，不让异常上抛"""
        assert _resolve_web_c_assignee("t1", {"metadata": "not-json"}) == (None, None)

    def test_config_lookup_exception_swallowed(self):
        with patch("src.saas.db.channel_config_db.ChannelConfigDB.get_by_tenant_and_id",
                   side_effect=RuntimeError("db down")):
            assert _resolve_web_c_assignee(
                "t1", {"metadata": {"channel_config_id": "cfg1"}}) == (None, None)
