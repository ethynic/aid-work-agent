"""BOSS 牛人主动打招呼处理（Phase 2）单元测试：工具入参、能力声明、结果后处理

覆盖（对应 docs/design/recruiting/boss-inbound-greeting-design.md §6.1/§6.2/§6.6）：
- 模型入参校验：job_id UUID、limit 1-50（默认 10）、name 1-30、candidate_ref 格式
- durable 阶段参数推导：恰为 CLI 参数（scan 只带 job_name；read 带 name/candidate_ref/job_name），
  且每次可由模型入参确定性重新导出；job_id 非本租户职位 → INVALID_ARGS 不派发
- 能力声明：设备已验签插件清单未声明牛人主动工具（旧插件/无清单）→ LOCAL_DEVICE_UNSUPPORTED
  不建 invocation；声明接管调度授权的设备缺本工具时同样给升级提示
- boss_inbound_scan 结果后处理：按既有入库（source='boss_inbound' 且 boss_target 四元组全等）
  过滤已处理 → 截取 limit 条；boss_target / 图片字节绝不进模型上下文
- boss_inbound_read skipped 三种原因 → INBOUND_SKIPPED，data 不含 boss_target 与图片
"""

import json
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from src.local_tools.proxy_tool import (
    LOCAL_PROXY_TOOL_CLASSES,
    BossInboundReadTool,
    BossInboundScanTool,
    LocalToolProxyTool,
)

pytestmark = pytest.mark.unit

TENANT = "tenant_inbound"
USER = "user_inbound"
JOB_ID = "3f9d2c1e-8a7b-4c6d-9e0f-1a2b3c4d5e6f"

# 虚构摘要（64 位十六进制，非真实账号/头像）
ACCOUNT_A = "a" * 64
AVATAR_A = "b" * 64
ACCOUNT_B = "c" * 64
AVATAR_B = "d" * 64


def _target(name, job="虚构职位", account=ACCOUNT_A, avatar=AVATAR_A):
    return {"name": name, "job": job, "account": account, "avatar": avatar}


def _online_device():
    return {
        "id": "dev-1",
        "selected": True,
        "status": "active",
        "last_seen_at": datetime.now(),
        # 无 tool_declarations_v1 能力串（旧插件/无清单）：declared_tools_for_device → None
        "capabilities_json": {"provider_id": "ai.aidwork.boss-recruiting"},
    }


def _kwargs(**extra):
    return {"_trusted_tenant_id": TENANT, "_trusted_user_id": USER, **extra}


def _cli_success(data, invocation_id="inv-inbound-1"):
    return {"success": True, "code": None, "message": "执行成功", "effect": "none",
            "data": data, "invocation_id": invocation_id}


def _scan_payload(items, job="虚构职位"):
    return {"selection": {"job": job, "label": "牛人发起"},
            "items": [{"name": it["name"], "job": it.get("job", job), "time": "14:30",
                       "unread": 1, "candidate_ref": f"boss-inbound-v1:1730000000000:{it['name']}",
                       "boss_target": it["target"]} for it in items]}


def _item(name, target=None):
    return {"name": name, "target": target or _target(name)}


# ============== 注册与入参校验 ==============


class TestRegistrationAndInputs:
    def test_registered(self):
        assert BossInboundScanTool in LOCAL_PROXY_TOOL_CLASSES
        assert BossInboundScanTool.name == "boss_inbound_scan"
        assert BossInboundReadTool in LOCAL_PROXY_TOOL_CLASSES
        assert BossInboundReadTool.name == "boss_inbound_read"

    def test_scan_limit_bounds_and_default(self):
        with pytest.raises(ValidationError):
            BossInboundScanTool.InputModel(job_id=JOB_ID, limit=0)
        with pytest.raises(ValidationError):
            BossInboundScanTool.InputModel(job_id=JOB_ID, limit=51)
        assert BossInboundScanTool.InputModel(job_id=JOB_ID).limit == 10
        assert BossInboundScanTool.InputModel(job_id=JOB_ID, limit=50).limit == 50

    def test_job_id_must_be_uuid(self):
        with pytest.raises(ValidationError):
            BossInboundScanTool.InputModel(job_id="not-a-uuid")
        with pytest.raises(ValidationError):
            BossInboundReadTool.InputModel(job_id="xyz", name="刘草威",
                                           candidate_ref="boss-inbound-v1:1730000000000:" + ACCOUNT_A)

    def test_read_name_and_candidate_ref_format(self):
        with pytest.raises(ValidationError):
            BossInboundReadTool.InputModel(job_id=JOB_ID, name="", candidate_ref="x")
        with pytest.raises(ValidationError):
            # 非 boss-inbound-v1 前缀 / 摘要位数不足 → 拒绝
            BossInboundReadTool.InputModel(
                job_id=JOB_ID, name="刘草威", candidate_ref="boss-card-v1:1730000000000:" + ACCOUNT_A)
        with pytest.raises(ValidationError):
            BossInboundReadTool.InputModel(
                job_id=JOB_ID, name="刘草威", candidate_ref="boss-inbound-v1:1730:" + ACCOUNT_A)
        assert BossInboundReadTool().validate_parameters(
            job_id=JOB_ID, name="刘草威", candidate_ref=f"boss-inbound-v1:1730000000000:{ACCOUNT_A}") is True

    def test_read_prices_recognition_scan_free(self):
        from src.local_tools.pricing import resume_recognition_price
        assert BossInboundReadTool()._tool_credit_price() == resume_recognition_price()
        assert BossInboundScanTool()._tool_credit_price() == 0

    def test_descriptions_mark_readonly_and_usage(self):
        # scan 改页面选择（与 CLI 恢复事实 page_state 同策略）；read 读取返回结果（readonly）
        assert BossInboundScanTool.visual_recovery_policy == "page_state"
        assert BossInboundReadTool.visual_recovery_policy == "readonly"
        for cls in (BossInboundScanTool, BossInboundReadTool):
            assert cls.display_name and cls.description
        assert "真实鼠标" in BossInboundScanTool.description or "真实鼠标" in BossInboundReadTool.description
        # Phase 4：scan 描述必须说明 reply_script 语义（含 null=未配置，只筛选入库）
        assert "reply_script" in BossInboundScanTool.description
        assert "只筛选入库" in BossInboundScanTool.description
        assert "boss_inbound_reply" not in BossInboundReadTool.description


# ============== durable 阶段参数推导（恰为 CLI 参数） ==============


class TestPhaseArguments:
    async def test_scan_phase_args_only_job_name(self):
        """scan 阶段参数只放 job_name（CLI 键）：job_id/limit 不进阶段，limit 在后处理时取"""
        with patch("src.services.recruiting_resume_service._lookup_job_id",
                   return_value=("uuid", "虚构职位")):
            phase, failure = await BossInboundScanTool().derive_phase_arguments(_kwargs(job_id=JOB_ID, limit=5))
        assert failure is None
        cli_args = {k: v for k, v in phase.items() if not k.startswith("_")}
        assert cli_args == {"job_name": "虚构职位"}

    async def test_read_phase_args_exact_cli_shape(self):
        """read 阶段参数 { name, candidate_ref, job_name }：与 CLI 入参完全一致"""
        ref = f"boss-inbound-v1:1730000000000:{ACCOUNT_A}"
        with patch("src.services.recruiting_resume_service._lookup_job_id",
                   return_value=("uuid", "虚构职位")):
            phase, failure = await BossInboundReadTool().derive_phase_arguments(
                _kwargs(job_id=JOB_ID, name="刘草威", candidate_ref=ref))
        assert failure is None
        cli_args = {k: v for k, v in phase.items() if not k.startswith("_")}
        assert cli_args == {"name": "刘草威", "candidate_ref": ref, "job_name": "虚构职位"}

    async def test_job_not_in_tenant_rejected_without_dispatch(self):
        """job_id 不存在或非本租户 → INVALID_ARGS，不派发"""
        with patch("src.services.recruiting_resume_service._lookup_job_id",
                   side_effect=ValueError("job_id 对应职位不存在或不属于本租户: x")):
            _, failure = await BossInboundScanTool().derive_phase_arguments(_kwargs(job_id=JOB_ID))
        assert failure["success"] is False and failure["code"] == "INVALID_ARGS"

    def test_validate_args_accepts_cli_shape(self):
        """_validate_args 兼容 CLI 形状（durable poll_operation 用）与模型形状"""
        tool = BossInboundReadTool()
        assert tool._validate_args({"name": "刘草威", "candidate_ref": "ref", "job_name": "虚构职位"}) is None
        assert tool._validate_args({"job_id": JOB_ID, "name": "刘草威", "candidate_ref": "ref"}) is None
        assert tool._validate_args({"name": "刘草威", "candidate_ref": "ref", "job_name": "  "}) is not None


# ============== 能力声明检查（下发前，两条路径都经过 _dispatch_and_wait） ==============


class TestCapabilityGate:
    async def test_undeclared_tool_never_dispatches(self):
        """旧插件/无清单设备：清单未声明牛人主动工具 → LOCAL_DEVICE_UNSUPPORTED，不建 invocation"""
        create_invocation = MagicMock(return_value="inv-1")
        patches = patch.multiple(
            "src.local_tools.proxy_tool.repository",
            list_devices=MagicMock(return_value=[_online_device()]),
            create_invocation=create_invocation,
        )
        with patches, patch("src.services.recruiting_resume_service._lookup_job_id",
                            return_value=("uuid", "虚构职位")):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is False
        assert result["code"] == "LOCAL_DEVICE_UNSUPPORTED"
        assert result["effect"] == "none"
        assert "升级 BOSS 插件" in result["message"]
        create_invocation.assert_not_called()

    async def test_declaring_device_missing_tool_gets_upgrade_message(self):
        """声明接管调度授权的设备缺本工具：闸门 unsupported 转能力声明升级提示，不派发"""
        device = _online_device()
        device["capabilities_json"] = {
            "provider_id": "ai.aidwork.boss-recruiting",
            "capabilities": ["tool_declarations_v1"],
            "declared_tools": {"boss-recruiting": ["boss_read_chat"]},
        }
        create_invocation = MagicMock(return_value="inv-1")
        patches = patch.multiple(
            "src.local_tools.proxy_tool.repository",
            list_devices=MagicMock(return_value=[device]),
            create_invocation=create_invocation,
        )
        with patches, patch("src.local_tools.device_policy.device_ready_error",
                            side_effect=lambda d, tool, now, **kw: None if tool == "boss_read_chat" else "unsupported"), \
             patch("src.services.recruiting_resume_service._lookup_job_id",
                   return_value=("uuid", "虚构职位")):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is False
        assert result["code"] == "LOCAL_DEVICE_UNSUPPORTED"
        assert "升级 BOSS 插件" in result["message"]
        create_invocation.assert_not_called()

    async def test_declared_tool_dispatches_args_derived(self):
        """清单已声明：派发，且下发的 invocation 参数恰好是 CLI 参数 { job_name }"""
        invocation_row = {"id": "inv-inbound-9", "state": "succeeded", "effect": "none",
                          "result_json": {"success": True, "message": "完成",
                                          "data": {"selection": {"job": "虚构职位", "label": "牛人发起"},
                                                   "items": []}},
                          "deadline_at": None}
        device = _online_device()
        device["capabilities_json"] = {
            "provider_id": "ai.aidwork.boss-recruiting",
            "capabilities": ["tool_declarations_v1"],
            "declared_tools": {"boss-recruiting": ["boss_inbound_scan"]},
        }
        captured = {}

        def fake_enqueue(**kwargs):
            captured.update(kwargs)
            return invocation_row

        with patch.multiple(
                "src.local_tools.proxy_tool.repository",
                list_devices=MagicMock(return_value=[device]),
                get_invocation=MagicMock(return_value=invocation_row),
                list_events=MagicMock(return_value=[])), \
             patch("src.local_tools.device_policy.device_ready_error", return_value=None), \
             patch("src.local_tools.proxy_tool.load_device_tools",
                   return_value=[("boss-recruiting", {"name": "boss_inbound_scan", "inputSchema": {}})]), \
             patch("src.services.recruiting_resume_service._lookup_job_id",
                   return_value=("uuid", "虚构职位")), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value=None)),              patch("src.local_tools.service.LocalInvocationService.enqueue",
                   side_effect=fake_enqueue):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is True, result
        assert captured["tool_name"] == "boss_inbound_scan"
        assert captured["arguments"] == {"job_name": "虚构职位"}
        assert result["data"]["reply_script"] is None


# ============== boss_inbound_scan 结果后处理 ==============


class TestScanPostprocessing:
    async def test_filters_processed_and_slices_limit(self):
        """已处理（本租户本用户 boss_inbound 且四元组全等）被过滤，按原顺序截取 limit；
        返回给模型的 data 不含 boss_target；reply_script 带 token（评审修复问题 1）"""
        from src.services.recruiting_job_service import inbound_reply_script_token
        items = [_item("刘草威"), _item("张三丰"), _item("王五")]
        fake = _cli_success(_scan_payload(items))
        processed = [_target("张三丰")]
        script = {"title": "主动开场", "content": "您好，方便聊聊吗"}
        lookup = MagicMock(return_value=script)

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)), \
             patch("src.local_tools.boss_followup.filter_processed_targets",
                   return_value=processed),              patch("src.services.recruiting_job_service.first_inbound_reply_script", lookup):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID, limit=2))
        assert result["success"] is True
        assert result["data"] == {
            "job_name": "虚构职位",
            "pending": [{"name": "刘草威", "time": "14:30", "unread": 1,
                         "candidate_ref": "boss-inbound-v1:1730000000000:刘草威"},
                        {"name": "王五", "time": "14:30", "unread": 1,
                         "candidate_ref": "boss-inbound-v1:1730000000000:王五"}],
            "total": 3,
            "processed": 1,
            "reply_script": {**script, "source": "job",
                             "token": inbound_reply_script_token(JOB_ID, script)},
        }
        lookup.assert_called_once_with("tenant_inbound", JOB_ID)
        serialized = json.dumps(result, ensure_ascii=False)
        assert "boss_target" not in serialized
        assert ACCOUNT_A not in serialized and AVATAR_A not in serialized

    async def test_no_pending_message(self):
        """全部已处理 → pending 为空，message 说明当前没有待处理会话"""
        items = [_item("刘草威")]
        fake = _cli_success(_scan_payload(items))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)), \
             patch("src.local_tools.boss_followup.filter_processed_targets",
                   return_value=[_target("刘草威")]),              patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value=None)):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is True
        assert result["data"]["pending"] == []
        assert result["data"]["processed"] == 1
        assert result["data"]["reply_script"] is None
        assert "没有待处理" in result["message"]

    async def test_cli_failure_passthrough_without_items(self):
        """CLI 失败：code/message 原样透传，data 只保留恢复元信息（图片字节不进上下文）"""
        fake = {"success": False, "code": "UI_CHANGED", "message": "职位下拉未找到",
                "effect": "none",
                "data": {"visual_recovery": {"schema_version": 1, "owner": "cli"},
                         "images": [{"base64": "x"}]},
                "invocation_id": "inv-f"}

        lookup = MagicMock()

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)),              patch("src.services.recruiting_job_service.first_inbound_reply_script", lookup):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is False and result["code"] == "UI_CHANGED"
        assert result["data"] == {"visual_recovery": {"schema_version": 1, "owner": "cli"}}
        assert "reply_script" not in (result.get("data") or {})
        lookup.assert_not_called()

    async def test_items_missing_payload_has_no_reply_script(self):
        """CLI 成功但缺少 items 数组 → RESUME_PAYLOAD_INVALID，不附带 reply_script"""
        fake = _cli_success({"selection": {"job": "虚构职位", "label": "牛人发起"}})
        lookup = MagicMock()

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)),              patch("src.services.recruiting_job_service.first_inbound_reply_script", lookup):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["success"] is False and result["code"] == "RESUME_PAYLOAD_INVALID"
        assert "reply_script" not in (result.get("data") or {})
        lookup.assert_not_called()


# ============== reply_script_content（2026-12-24 无人值守调整） ==============


class TestReplyScriptContent:
    """用户在开局提问卡填写的话术随 scan 传入（reply_script_content）：仅派发前校验、
    结果后处理时使用；职位已配置话术时忽略，未配置且未传时仍为 null。"""

    def test_input_model_optional_with_bounds(self):
        assert BossInboundScanTool.InputModel(job_id=JOB_ID).reply_script_content is None
        assert BossInboundScanTool.InputModel(
            job_id=JOB_ID, reply_script_content=" 您好 ").reply_script_content == " 您好 "
        with pytest.raises(ValidationError):
            BossInboundScanTool.InputModel(job_id=JOB_ID, reply_script_content="")
        with pytest.raises(ValidationError):
            BossInboundScanTool.InputModel(job_id=JOB_ID, reply_script_content="长" * 2001)

    def test_validate_args_rejects_blank_placeholder_and_overlong_utf16(self):
        """派发前校验：空白 / {{ 占位符 / 超 2000 UTF-16 码元拒绝；2000 字与缺省通过"""
        tool = BossInboundScanTool()
        assert tool._validate_args({"job_id": JOB_ID}) is None
        assert tool._validate_args({"job_id": JOB_ID, "reply_script_content": None}) is None
        assert tool._validate_args({"job_id": JOB_ID, "reply_script_content": "  "}) is not None
        assert tool._validate_args(
            {"job_id": JOB_ID, "reply_script_content": "你好{{name}}"}) is not None
        # 码元口径（与 _REPLY_SCRIPT_MAX_LENGTH 一致）：1900 汉字 + 60 emoji =
        # 1960 码点（码点计数不超限）但 2020 码元（超限）——必须拒绝
        mixed = "长" * 1900 + "😀" * 60
        assert tool._validate_args({"job_id": JOB_ID, "reply_script_content": mixed}) is not None
        assert tool._validate_args(
            {"job_id": JOB_ID, "reply_script_content": "长" * 2000}) is None

    def test_description_mentions_reply_script_content(self):
        assert "reply_script_content" in BossInboundScanTool.description

    async def test_phase_args_exclude_reply_script_content(self):
        """reply_script_content 与 limit 同口径：不进 durable 阶段参数（resolve_phase_arguments 不变）"""
        with patch("src.services.recruiting_resume_service._lookup_job_id",
                   return_value=("uuid", "虚构职位")):
            phase, failure = await BossInboundScanTool().derive_phase_arguments(
                _kwargs(job_id=JOB_ID, reply_script_content="您好，方便聊聊吗"))
        assert failure is None
        assert {k: v for k, v in phase.items() if not k.startswith("_")} == {"job_name": "虚构职位"}

    async def test_unconfigured_job_with_user_script_returns_source_user(self):
        """职位未配置话术且传了 reply_script_content：reply_script 为用户话术
        （title=None、正文去首尾空白、token=职位+正文的指纹、source=user）"""
        from src.services.recruiting_job_service import inbound_reply_script_token
        fake = _cli_success(_scan_payload([_item("刘草威")]))
        lookup = MagicMock(return_value=None)

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)), \
             patch("src.local_tools.boss_followup.filter_processed_targets", return_value=[]), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script", lookup):
            result = await BossInboundScanTool().execute(
                **_kwargs(job_id=JOB_ID, reply_script_content=" 您好，方便聊聊吗 "))
        assert result["success"] is True
        assert result["data"]["reply_script"] == {
            "title": None, "content": "您好，方便聊聊吗",
            "token": inbound_reply_script_token(JOB_ID, {"content": "您好，方便聊聊吗"}),
            "source": "user"}

    async def test_configured_job_ignores_user_script_and_marks_source_job(self):
        """职位已配置话术：忽略 reply_script_content，reply_script 照旧并标 source=job"""
        from src.services.recruiting_job_service import inbound_reply_script_token
        script = {"title": "主动开场", "content": "您好"}
        fake = _cli_success(_scan_payload([_item("刘草威")]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)), \
             patch("src.local_tools.boss_followup.filter_processed_targets", return_value=[]), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value=script)):
            result = await BossInboundScanTool().execute(
                **_kwargs(job_id=JOB_ID, reply_script_content="用户自己写的话术"))
        assert result["data"]["reply_script"] == {
            "title": "主动开场", "content": "您好", "source": "job",
            "token": inbound_reply_script_token(JOB_ID, script)}

    async def test_unconfigured_without_user_script_keeps_null(self):
        """未配置且未传 → reply_script 仍为 null"""
        fake = _cli_success(_scan_payload([_item("刘草威")]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)), \
             patch("src.local_tools.boss_followup.filter_processed_targets", return_value=[]), \
             patch("src.services.recruiting_job_service.first_inbound_reply_script",
                   MagicMock(return_value=None)):
            result = await BossInboundScanTool().execute(**_kwargs(job_id=JOB_ID))
        assert result["data"]["reply_script"] is None

    async def test_durable_branch_rejects_invalid_script_content_before_dispatch(self):
        """durable：reply_script_content 校验不通过不派发（execute_domain 不进入）"""
        from src.local_tools import domain_flow
        operation = object()
        with patch("src.local_tools.lifecycle.current_local_operation",
                   return_value=operation), \
             patch.object(domain_flow, "execute_domain", new=AsyncMock()) as execute_domain:
            for bad in ("  ", "你好{{name}}", "长" * 1900 + "😀" * 60):
                result = await BossInboundScanTool().execute(
                    **_kwargs(job_id=JOB_ID, reply_script_content=bad))
                assert result["success"] is False and result["code"] == "INVALID_ARGS", bad
                assert "未派发" in result["message"]
        execute_domain.assert_not_awaited()

    async def test_durable_branch_passes_valid_script_content_to_domain(self):
        """durable：校验通过后照常进入 execute_domain（阶段推导与后处理不变）"""
        from src.local_tools import domain_flow
        operation = object()
        kwargs = _kwargs(job_id=JOB_ID, reply_script_content="您好，方便聊聊吗")
        with patch("src.local_tools.lifecycle.current_local_operation",
                   return_value=operation), \
             patch.object(domain_flow, "execute_domain",
                          new=AsyncMock(return_value={"success": True})) as execute_domain:
            result = await BossInboundScanTool().execute(**kwargs)
        assert result == {"success": True}
        execute_domain.assert_awaited_once()


# ============== boss_inbound_read skipped 处理 ==============


class TestReadSkipped:
    async def test_skipped_returns_inbound_skipped_without_target_or_images(self):
        """CLI 成功但 skipped：INBOUND_SKIPPED，data 不含 boss_target 与图片，message 说明原因"""
        reasons = {
            "not_inbound": "不是牛人主动发起",
            "already_replied": "我方已回复",
            "no_online_resume": "未开放在线简历",
        }
        for skipped, hint in reasons.items():
            fake = _cli_success({"skipped": skipped, "boss_target": _target("刘草威"),
                                 "images": [{"base64": "x"}]})

            async def fake_execute(self, **kwargs):
                return fake

            with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
                result = await BossInboundReadTool().execute(
                    **_kwargs(job_id=JOB_ID, name="刘草威", candidate_ref="ref"))
            assert result["success"] is False
            assert result["code"] == "INBOUND_SKIPPED"
            assert result["effect"] == "none"
            assert result["data"] == {"skipped": skipped}
            assert hint in result["message"]
            serialized = json.dumps(result, ensure_ascii=False)
            assert "boss_target" not in serialized and "images" not in serialized
