"""BOSS 牛人主动回复（Phase 3）单元测试：模型入参、派发前解析、能力声明、意图投影。

覆盖（对应 docs/design/recruiting/boss-inbound-greeting-design.md §6.1/§6.4/§6.6）：
- InputModel：resume_id 正整数、exchange 枚举与缺省 both（缺省进 fields_set，durable 恢复
  比对不误判意图变化）
- 能力声明：设备已验签插件清单未声明 boss_inbound_reply → LOCAL_DEVICE_UNSUPPORTED，
  不建 invocation
- 派发前解析（不建 invocation）：非牛人主动来源 / 缺 inbound_at / 四元组不合法 /
  已回复（reply_status=sent）/ 未达标 / 未关联职位 / 无话术 / 话术为空或含 {{ 占位符
- 解析通过：下发的 invocation 参数恰为 CLI 参数 { followup, message, exchange }
  （正文=话术原文，不下发 dry_run），并携带已验签插件清单摘要
- original_intent 投影：保存的 CLI 入参 → { resume_id, exchange }；话术正文不参与投影；
  不影响 boss_send_to / boss_read_chat 的既有投影

测试数据全部为虚构姓名与摘要。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from src.local_tools import boss_followup, proxy_tool
from src.local_tools.proxy_tool import (
    LOCAL_PROXY_TOOL_CLASSES,
    BossInboundReplyTool,
    LocalToolProxyTool,
)
from src.tools.executor import normalize_provided_parameters

pytestmark = pytest.mark.unit

TENANT = "tenant_reply"
USER = "user_reply"
JOB_ID = "3f9d2c1e-8a7b-4c6d-9e0f-1a2b3c4d5e6f"

# 虚构摘要（64 位十六进制，非真实账号/头像）
ACCOUNT = "aa" * 32
AVATAR = "bb" * 32
SCRIPT = "您好，看了您的经历很匹配，方便交换联系方式聊聊吗"


def _target(name="刘草威", job="虚构主动职位"):
    return {"name": name, "job": job, "account": ACCOUNT, "avatar": AVATAR}


def _device(declared=True):
    capabilities = {
        "provider_id": "ai.aidwork.boss-recruiting",
        "capabilities": ["tool_declarations_v1"],
        "plugin_manifest_digests": {"boss-recruiting": "sha256:" + "c" * 64},
    }
    if declared:
        capabilities["declared_tools"] = {"boss-recruiting": ["boss_inbound_reply"]}
    return {"id": "dev-1", "selected": True, "status": "active",
            "last_seen_at": __import__("datetime").datetime.now(), "capabilities_json": capabilities}


def _record(**overrides):
    record = {"boss_target": _target(), "boss_followup": {"inbound_at": "2026-12-18T10:00:00"},
              "match_status": "matched", "job_id": JOB_ID}
    record.update(overrides)
    return record


def _enqueue_spy():
    spy = MagicMock(return_value={"id": "inv-reply-1", "state": "queued"})
    patcher = patch("src.local_tools.service.LocalInvocationService.enqueue", side_effect=spy)
    return patcher, spy


class TestRegistrationAndInputs:
    def test_registered(self):
        assert BossInboundReplyTool in LOCAL_PROXY_TOOL_CLASSES
        assert BossInboundReplyTool.name == "boss_inbound_reply"
        assert BossInboundReplyTool.visual_recovery_policy == "observe_only"
        assert BossInboundReplyTool.display_name and BossInboundReplyTool.description
        assert "真实写动作" in BossInboundReplyTool.description or "真实" in BossInboundReplyTool.description

    def test_input_model_bounds_and_default(self):
        with pytest.raises(ValidationError):
            BossInboundReplyTool.InputModel(resume_id=0, script_token="a" * 64)
        with pytest.raises(ValidationError):
            BossInboundReplyTool.InputModel(resume_id="x", script_token="a" * 64)
        with pytest.raises(ValidationError):
            BossInboundReplyTool.InputModel(resume_id=1, script_token="a" * 64, exchange="email")
        # script_token 必填（评审修复问题 1）：缺失或格式不对在入参层即拒
        with pytest.raises(ValidationError):
            BossInboundReplyTool.InputModel(resume_id=1)
        with pytest.raises(ValidationError):
            BossInboundReplyTool.InputModel(resume_id=1, script_token="短")
        assert BossInboundReplyTool.InputModel(resume_id=1, script_token="a" * 64).exchange == "both"
        assert BossInboundReplyTool.InputModel(resume_id=1, script_token="a" * 64,
                                               exchange="phone").exchange == "phone"

    def test_default_exchange_enters_fields_set(self):
        """缺省 exchange 经 after-validator 写回 fields_set：恢复时模型入参（含缺省值）
        与 original_intent 投影逐键相等（设计 §6.4）；script_token 不参与投影"""
        tool = BossInboundReplyTool()
        assert normalize_provided_parameters(tool, {"resume_id": 7, "script_token": "a" * 64}) == \
            {"resume_id": 7, "script_token": "a" * 64, "exchange": "both"}
        assert normalize_provided_parameters(tool, {"resume_id": 7, "script_token": "a" * 64,
                                                    "exchange": "wechat"}) == \
            {"resume_id": 7, "script_token": "a" * 64, "exchange": "wechat"}

    def test_validate_args(self):
        tool = BossInboundReplyTool()
        assert tool._validate_args({"resume_id": 3, "script_token": "a" * 64}) is None
        assert tool._validate_args({"resume_id": 3, "script_token": "a" * 64, "exchange": "wechat"}) is None
        assert tool._validate_args({"resume_id": 0, "script_token": "a" * 64}) is not None
        assert tool._validate_args({"resume_id": "3", "script_token": "a" * 64}) is not None
        assert tool._validate_args({"resume_id": 3, "script_token": "a" * 64, "exchange": "email"}) is not None
        assert tool._validate_args({"resume_id": 3}) is not None
        assert tool._validate_args({"resume_id": 3, "script_token": "ZZ"}) is not None

    def test_price_matches_send_to(self):
        from src.local_tools.pricing import tool_credit_price
        assert BossInboundReplyTool()._tool_credit_price() == tool_credit_price("boss_send_to",
            provider_key="boss-recruiting")


# ============== 派发前解析（两条路径都经过 _dispatch_and_wait） ==============


class TestDispatchPrecheck:
    async def _dispatch(self, monkeypatch, *, declared=True, record=None, script=SCRIPT,
                        token=None, wrong_token=False):
        """构造通过/未通过各解析分支的最小调用；返回 (result, enqueue 调用 spy)。

        token 缺省按当前话术正文计算（正确 token）；wrong_token=True 时传入错误 token，
        覆盖派发前指纹比对（评审修复问题 1）。"""
        from src.services import recruiting_job_service
        if token is None:
            token = (recruiting_job_service.inbound_reply_script_token(JOB_ID, {"content": script})
                     if script is not None else "a" * 64)
        if wrong_token:
            token = "b" * 64
        tool = BossInboundReplyTool()
        device = _device(declared=declared)
        patcher, enqueue = _enqueue_spy()
        with patcher, \
             patch("src.local_tools.proxy_tool._declares_inbound_tool",
                   return_value=declared), \
             patch("src.local_tools.boss_followup.resolve_inbound",
                   MagicMock(return_value=record)), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value=None if script is None else
                             {"id": "s1", "category": "主动应答", "title": "开场", "content": script})), \
             patch.object(LocalToolProxyTool, "_dispatch_and_wait",
                          new=AsyncMock(return_value={"success": True, "data": {}})) as base:
            result = await tool._dispatch_and_wait(TENANT, USER, None, device,
                                                   {"resume_id": 7, "script_token": token}, None)
        return result, enqueue, base

    async def test_undeclared_tool_never_dispatches(self, monkeypatch):
        result, enqueue, base = await self._dispatch(monkeypatch, declared=False)
        assert result["success"] is False
        assert result["code"] == "LOCAL_DEVICE_UNSUPPORTED"
        assert result["effect"] == "none"
        assert "升级 BOSS 插件" in result["message"]
        assert enqueue.call_count == 0 and base.await_count == 0

    async def test_rejections_never_dispatch(self, monkeypatch):
        """非牛人主动 / 四元组不合法 / 已回复 / 未达标 / 未关联职位 / 无话术 / 正文含占位符 →
        全部拒绝且不建 invocation"""
        # 四元组不合法在 resolve_inbound 内即返回 None（真实路径同样落到「核对原记录」拒绝）
        cases = [
            (None, "原记录不是「牛人主动」"),
            # reply_status 位于 boss_followup 内（与派发前解析的读取路径一致）
            (_record(boss_followup={"inbound_at": "x", "reply_status": "sent"}), "至多回复一次"),
            (_record(match_status="pending"), "未达标"),
            (_record(match_status=None), "未达标"),
            (_record(job_id=None), "未关联职位"),
        ]
        for record, hint in cases:
            result, enqueue, base = await self._dispatch(monkeypatch, record=record)
            assert result["success"] is False, record
            assert result["code"] == "REPLY_NOT_ALLOWED"
            assert result["effect"] == "none"
            assert hint in result["message"]
            assert enqueue.call_count == 0 and base.await_count == 0

    async def test_script_rejections(self, monkeypatch):
        for script in (None, "", "  ", "你好{{name}}"):
            result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), script=script)
            assert result["success"] is False, script
            assert result["code"] == "REPLY_NOT_ALLOWED"
            assert "话术" in result["message"]
            assert enqueue.call_count == 0 and base.await_count == 0

    async def test_dispatch_builds_exact_cli_args(self, monkeypatch):
        """解析通过：下发的 invocation 参数恰为 { followup, message, exchange }，正文=话术原文，
        不下发 dry_run；携带已验签插件清单摘要"""
        result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), script=SCRIPT)
        assert result["success"] is True
        assert base.await_count == 1
        # LocalToolProxyTool._dispatch_and_wait(self, tenant, user, session, device, args, queue, *, digest)
        assert base.await_args.kwargs["plugin_manifest_digest"] == "sha256:" + "c" * 64
        cli_args = base.await_args.args[5]
        assert set(cli_args) == {"followup", "message", "exchange"}
        assert cli_args["followup"] == {**_target(), "resume_id": 7}
        assert cli_args["message"] == SCRIPT
        assert cli_args["exchange"] == "both"
        assert "dry_run" not in cli_args

    async def test_script_length_bound(self, monkeypatch):
        """话术 strip 后超过 2000 字（与 CLI MESSAGE_MAX_LENGTH 及协议 max(2000) 同口径）
        拒绝且不建 invocation；2000 字照常派发"""
        result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), script="长" * 2001)
        assert result["success"] is False
        assert result["code"] == "REPLY_NOT_ALLOWED"
        assert result["effect"] == "none"
        assert "超过 2000 字" in result["message"]
        assert enqueue.call_count == 0 and base.await_count == 0
        result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), script="长" * 2000)
        assert result["success"] is True
        assert base.await_args.args[5]["message"] == "长" * 2000
        # 码元口径（与 CLI 的 zod max(2000)/message.length 一致，均为 UTF-16 码元）：
        # 1900 汉字 + 60 emoji = 1960 码点（不超限）但 2020 码元（超限）——必须拒绝，
        # 否则服务端放行、CLI 入口按协议拒收，模型只看到 -32602
        mixed = "长" * 1900 + "😀" * 60
        assert len(mixed) == 1960
        result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), script=mixed)
        assert result["success"] is False
        assert result["code"] == "REPLY_NOT_ALLOWED"
        assert result["effect"] == "none"
        assert "超过 2000 字" in result["message"]
        assert enqueue.call_count == 0 and base.await_count == 0

    async def test_reserve_stop_uses_reply_specific_message(self, monkeypatch):
        """预留拒绝（STOP）时返回回复专用文案，不复用招呼跟进的通用文案"""
        from src.local_tools import repository
        from src.services import recruiting_job_service
        token = recruiting_job_service.inbound_reply_script_token(JOB_ID, {"content": SCRIPT})
        tool = BossInboundReplyTool()
        device = _device()
        patcher, enqueue = _enqueue_spy()
        enqueue.side_effect = repository.DeviceOperationUnresolved(boss_followup.STOP)
        with patcher, \
             patch("src.local_tools.proxy_tool._declares_inbound_tool", return_value=True), \
             patch("src.local_tools.boss_followup.resolve_inbound", MagicMock(return_value=_record())), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value={"id": "s1", "category": "主动应答", "title": "开场", "content": SCRIPT})):
            result = await tool._dispatch_and_wait(TENANT, USER, None, device,
                                                   {"resume_id": 7, "script_token": token}, None)
        assert result["success"] is False
        assert result["code"] == boss_followup.STOP
        assert result["message"] == boss_followup.REPLY_MESSAGE
        assert "自动回复" in result["message"]
        # 招呼跟进仍用通用文案（工具名区分，互不影响）
        assert boss_followup.stop_message("boss_send_to") == boss_followup.MESSAGE
        assert boss_followup.stop_message("boss_inbound_reply") == boss_followup.REPLY_MESSAGE

    async def test_wrong_script_token_rejected_before_dispatch(self, monkeypatch):
        """token 与当前话术不符（编辑/换序/别的职位）→ REPLY_SCRIPT_CHANGED，不建 invocation；
        文案提示重新扫描并重新取得同意"""
        result, enqueue, base = await self._dispatch(monkeypatch, record=_record(), wrong_token=True)
        assert result["success"] is False
        assert result["code"] == proxy_tool.REPLY_SCRIPT_CHANGED
        assert result["effect"] == "none" and result["invocation_id"] is None
        assert "重新取得同意" in result["message"]
        assert enqueue.call_count == 0 and base.await_count == 0

    async def test_exchange_passthrough(self, monkeypatch):
        from src.services import recruiting_job_service
        token = recruiting_job_service.inbound_reply_script_token(JOB_ID, {"content": SCRIPT})
        tool = BossInboundReplyTool()
        device = _device()
        with patch("src.local_tools.proxy_tool._declares_inbound_tool", return_value=True), \
             patch("src.local_tools.boss_followup.resolve_inbound", MagicMock(return_value=_record())), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value={"id": "s1", "category": "主动应答", "title": "开场", "content": SCRIPT})), \
             patch.object(LocalToolProxyTool, "_dispatch_and_wait",
                          new=AsyncMock(return_value={"success": True, "data": {}})) as base:
            await tool._dispatch_and_wait(TENANT, USER, None, device,
                                          {"resume_id": 7, "script_token": token,
                                           "exchange": "wechat"}, None)
        assert base.await_args.args[5]["exchange"] == "wechat"


# ============== original_intent 投影 ==============


class TestOriginalIntent:
    def test_projects_saved_cli_args_to_model_args(self):
        saved = {"followup": {**_target(), "resume_id": 7}, "message": SCRIPT, "exchange": "wechat"}
        assert boss_followup.original_intent("boss_inbound_reply", saved) == \
            {"resume_id": 7, "exchange": "wechat"}

    def test_saved_without_exchange_projects_resume_only(self):
        saved = {"followup": {**_target(), "resume_id": 7}, "message": SCRIPT}
        assert boss_followup.original_intent("boss_inbound_reply", saved) == {"resume_id": 7}

    def test_malformed_saved_projects_none(self):
        assert boss_followup.original_intent("boss_inbound_reply", {}) is None
        assert boss_followup.original_intent("boss_inbound_reply", {"followup": {"resume_id": "7"}}) is None
        assert boss_followup.original_intent("boss_inbound_reply", {"followup": _target()}) is None

    def test_message_content_never_enters_projection(self):
        """话术正文不参与投影：话术在下发时解析并固化进已绑定的调用，恢复时只轮询原调用"""
        saved = {"followup": {**_target(), "resume_id": 7}, "message": "旧话术", "exchange": "both"}
        projected = boss_followup.original_intent("boss_inbound_reply", saved)
        assert "message" not in projected

    def test_followup_projection_unchanged(self):
        """不影响 boss_send_to / boss_read_chat 的既有投影"""
        bound = {**_target(), "resume_id": 42}
        saved_read = {"followup": bound}
        assert boss_followup.original_intent("boss_read_chat", saved_read) == {"followup_resume_id": 42}
        saved_send = {"followup": bound, "to": "刘草威", "exchange": "wechat"}
        assert boss_followup.original_intent("boss_send_to", saved_send) == \
            {"to": "刘草威", "exchange": "wechat", "followup_resume_id": 42}


# ============== intent_matches（评审修复问题 1 的恢复语义） ==============


class TestIntentMatches:
    """恢复时的意图比对走 intent_matches：script_token 不参与比对（模型入参比保存的调用
    多这一个键不得误判 LOCAL_PHASE_INTENT_CHANGED），其余键变化仍视为意图变化。"""

    SAVED = {"followup": {**_target(), "resume_id": 7}, "message": SCRIPT, "exchange": "both"}

    def test_saved_without_token_matches_model_args_with_token(self):
        arguments = {"resume_id": 7, "exchange": "both", "script_token": "a" * 64}
        assert boss_followup.intent_matches("boss_inbound_reply", self.SAVED, arguments) is True

    def test_default_exchange_missing_in_model_args_still_matches(self):
        # 恢复入参缺 exchange 缺省（模型没传）时与投影逐键相等仍成立
        assert boss_followup.intent_matches("boss_inbound_reply", self.SAVED, {"resume_id": 7}) is False
        saved = {"followup": {**_target(), "resume_id": 7}, "message": SCRIPT}
        arguments = {"resume_id": 7, "exchange": "both", "script_token": "a" * 64}
        # 保存入参无 exchange → 投影只有 resume_id；模型入参带 exchange → 不同意图（与原口径一致）
        assert boss_followup.intent_matches("boss_inbound_reply", saved, arguments) is False
        assert boss_followup.intent_matches("boss_inbound_reply", saved,
                                            {"resume_id": 7, "script_token": "a" * 64}) is True

    def test_resume_id_or_exchange_change_is_different_intent(self):
        base = {"resume_id": 7, "exchange": "both", "script_token": "a" * 64}
        assert boss_followup.intent_matches("boss_inbound_reply", self.SAVED,
                                            {**base, "resume_id": 8}) is False
        assert boss_followup.intent_matches("boss_inbound_reply", self.SAVED,
                                            {**base, "exchange": "wechat"}) is False

    def test_non_reply_tools_unchanged(self):
        bound = {**_target(), "resume_id": 42}
        saved_read = {"followup": bound}
        assert boss_followup.intent_matches("boss_read_chat", saved_read,
                                            {"followup_resume_id": 42}) is True
        assert boss_followup.intent_matches("boss_read_chat", saved_read,
                                            {"followup_resume_id": 43}) is False
        saved_send = {"followup": bound, "to": "刘草威", "exchange": "wechat"}
        assert boss_followup.intent_matches("boss_send_to", saved_send,
                                            {"to": "刘草威", "exchange": "wechat",
                                             "followup_resume_id": 42}) is True
        # 非 boss_inbound_reply 工具的入参即便带 script_token 键也照旧逐键比较（不剔除）
        assert boss_followup.intent_matches("boss_read_chat", saved_read,
                                            {"followup_resume_id": 42, "script_token": "a" * 64}) is False
