"""BOSS 卡片年龄筛选的服务端契约（计划「年龄改在点击候选人卡片前匹配」Phase 3）：

- boss_filter 探查门禁拆分：supported_fields 含 age 的旧式回执照旧下发；不含 age 时
  返回 FILTER_CAPABILITY_REQUIRED 及「不在页面设置年龄」专项文案（不下发）；探查引用
  无效或查询失败仍走原文案。
- boss_resume_batch 能力门禁：按设备已验签插件清单核对 boss_resume_batch 的 age 入参
  声明，未声明不下发；声明时 age 随参数照常下发（含走真实 load_device_tools 的用例）。
- prepare_next 只从可信历史继承 age；模型 kwargs 的 age 不生效。
- BossResumeBatchTool 的 age 入参校验；BossResumeNextTool 不向模型开放 age。

不连接数据库、浏览器或真实设备。
"""
import base64
import hashlib
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import ValidationError

from src.config.settings import settings
from src.core.agent_engine.contracts import CheckpointFailure
from src.local_tools import repository, resume_continuation as continuation
from src.services.agent_runner.contracts import canonical_json
from src.services.agent_runner.local_invocations import LocalPhase
from src.services.agent_runner.resume_next_proof import continuation_arguments
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, sync_plugin_manifests
from src.local_tools.proxy_tool import (
    BossCardAgeRangeInput,
    BossFilterOptionsTool,
    BossFilterTool,
    BossJobsListTool,
    BossOpenDetailTool,
    BossResumeBatchTool,
    BossResumeNextTool,
    LocalToolProxyTool,
    _device_declares_card_age_filter,
    _job_filter_defaults,
    _job_option_description,
)

pytestmark = pytest.mark.unit
REF = "ac14fdfd-9498-4bc5-a00f-b849c2df2b88"
AGE_ARGS = {"age": {"min": 25, "max": None}, "options_ref": REF}


def probe(**changes):
    """boss_filter_options 旧式成功探查（supported_fields 含 age，页面滑块设备）。"""
    value = {"tenant_id": "t", "user_id": "u", "device_id": "d", "session_id": "s",
             "tool_name": "boss_filter_options", "state": "succeeded", "created_at": datetime.now(),
             "result_json": {"data": {"filter_schema_version": 3, "probe_complete": True,
                                      "supported_fields": ["filters", "age"]}}}
    value.update(changes)
    return value


async def filter_dispatch(args, probe_value):
    with patch("src.local_tools.proxy_tool.repository.get_invocation", return_value=probe_value), \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock(return_value={"success": True})) as dispatched:
        result = await BossFilterTool()._dispatch_and_wait("t", "u", "s", {"id": "d"}, args, None)
    return result, dispatched


@pytest.mark.asyncio
async def test_probe_with_age_capability_still_dispatches_age():
    """旧式探查（supported_fields 含 age）：age 照旧走页面滑块下发，参数原样保留。"""
    result, dispatched = await filter_dispatch(AGE_ARGS, probe())
    assert result["success"] is True
    assert dispatched.await_args.args[4] == AGE_ARGS


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [AGE_ARGS, {**AGE_ARGS, "experience": "1年以内"}])
async def test_probe_without_age_capability_rejects_with_resume_tool_guidance(args):
    """探查声明不含 age（插件已停用页面滑块）：专项可恢复文案，不下发；age 单独或与他条件同传同文案。"""
    new_probe = probe(result_json={"data": {"filter_schema_version": 3, "probe_complete": True,
                                            "supported_fields": ["filters"]}})
    result, dispatched = await filter_dispatch(args, new_probe)
    assert result["code"] == "FILTER_CAPABILITY_REQUIRED"
    assert result["effect"] == "none"
    assert "不在页面设置年龄" in result["message"]
    assert "boss_resume_batch" in result["message"]
    assert "没有其他筛选条件时无需再调用本工具" in result["message"]
    dispatched.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_probe_with_age_keeps_original_message():
    """探查引用无效（归属不符）：原文案不变，错误码不变。"""
    result, dispatched = await filter_dispatch(AGE_ARGS, probe(user_id="other"))
    assert result["code"] == "FILTER_CAPABILITY_REQUIRED"
    assert result["message"] == "当前探查尚未确认请求中的筛选条件；请只提交已识别行与精确选项，跳过未匹配条件，原筛选未改动"
    dispatched.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_query_failure_with_age_keeps_original_message():
    """探查引用查询失败：原文案不变，不下发。"""
    with patch("src.local_tools.proxy_tool.repository.get_invocation", side_effect=RuntimeError("db unavailable")), \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock()) as dispatched:
        result = await BossFilterTool()._dispatch_and_wait("t", "u", "s", {"id": "d"}, AGE_ARGS, None)
    assert result["code"] == "FILTER_CAPABILITY_REQUIRED"
    assert result["message"] == "无法核验设备扩展筛选能力，原筛选未改动，请重新查询后再试"
    dispatched.assert_not_awaited()


# ---------- boss_resume_batch 能力门禁（设备已验签清单） ----------

BOSS_PROVIDER = "boss-recruiting"


def age_tool(name="boss_resume_batch", *, with_age=True):
    schema = {"type": "object", "properties": {"limit": {"type": "integer"}}}
    if with_age:
        schema["properties"]["age"] = {"type": "object"}
    return {"name": name, "description": "BOSS 批量读取简历入库", "inputSchema": schema}


def signed_boss_registry(root):
    """按 tests/fixtures/runtime_plugin_registry.py 的同一签名结构，为 boss-recruiting 生成临时信任根。"""
    # rfc8785（JCS 规范化）在部分本地环境未安装（与 test_runtime_plugin_tools 同环境约束）：
    # 缺失时真实验签用例跳过，其余用例不受影响。
    rfc8785 = pytest.importorskip("rfc8785")
    key = Ed25519PrivateKey.generate()
    provider_id = f"ai.aidwork.{BOSS_PROVIDER}"
    (root / "trust-roots.json").write_text(json.dumps({"schemaVersion": 1, "profile": "production", "roots": [{
        "key_id": "publisher", "providers": [provider_id],
        "public_key": key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("ascii")}]}),
        encoding="utf8")

    def sign(tool):
        manifest = {"manifest_version": 1, "provider_id": provider_id, "provider_version": "1.2.2",
                    "protocol": "mcp", "transport": "stdio", "execution_target": "local_required",
                    "tools": [tool], "tool_declaration": {"version": 1, "tools": [{"name": tool["name"]}]}}
        envelope = {"envelope_version": 1, "package_format": "zip", "signature_algorithm": "Ed25519",
                    "publisher_key_id": "publisher", "provider_id": provider_id, "provider_version": "1.2.2",
                    "manifest_digest": f"sha256:{hashlib.sha256(rfc8785.dumps(manifest)).hexdigest()}"}
        envelope["signature"] = "base64:" + base64.b64encode(key.sign(rfc8785.dumps(envelope))).decode("ascii")
        return {"envelope": envelope, "manifest": manifest}

    return sign


def boss_device(tmp_path, monkeypatch, tool) -> dict:
    path = str(tmp_path / "trust-roots.json")
    monkeypatch.setattr(settings.agent_runner, "plugin_trust_roots", path)
    bundle = signed_boss_registry(tmp_path)(tool)
    device = {"id": "device", "capabilities_json": {"capabilities": ["tool_declarations_v1"],
                                                    "declared_tools": {BOSS_PROVIDER: [tool["name"]]}}}
    capabilities = {**device["capabilities_json"], MANIFEST_DIGESTS: {BOSS_PROVIDER: bundle["envelope"]["manifest_digest"]}}
    device["capabilities_json"], missing = sync_plugin_manifests(path, device["id"], capabilities, None, {BOSS_PROVIDER: bundle})
    assert not missing
    return device


def test_device_declaration_read_from_signed_manifest(tmp_path, monkeypatch):
    """真实 load_device_tools：已验签清单声明 age → True；清单不含 age 或未验签 → False。"""
    device = boss_device(tmp_path, monkeypatch, age_tool())
    assert _device_declares_card_age_filter(device) is True

    legacy = boss_device(tmp_path, monkeypatch, age_tool(with_age=False))
    assert _device_declares_card_age_filter(legacy) is False

    # 清单缺失（心跳未携带已验签投影）：一律视为未声明
    assert _device_declares_card_age_filter({"id": "device", "capabilities_json": {}}) is False


@pytest.mark.asyncio
async def test_batch_age_dispatches_only_when_device_declares_capability(monkeypatch):
    dispatched = AsyncMock(return_value={"success": True})
    with patch("src.local_tools.proxy_tool._device_declares_card_age_filter", return_value=True), \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=dispatched):
        result = await BossResumeBatchTool()._dispatch_and_wait("t", "u", "s", {"id": "d"}, {"age": {"min": 25, "max": 35}}, None)
    assert result["success"] is True
    assert dispatched.await_args.args[4] == {"age": {"min": 25, "max": 35}}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_cls", [BossResumeBatchTool, BossResumeNextTool])
async def test_age_without_declaration_fails_without_dispatch(tool_cls, monkeypatch):
    """清单未声明：明确失败不下发（boss_resume_next 继承同一门禁，可信历史 age 同样拦下）。"""
    with patch("src.local_tools.proxy_tool._device_declares_card_age_filter", return_value=False), \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock()) as dispatched:
        result = await tool_cls()._dispatch_and_wait("t", "u", "s", {"id": "d"}, {"age": {"min": 25}}, None)
    assert result["code"] == "FILTER_CAPABILITY_REQUIRED"
    assert result["effect"] == "none"
    assert "未能确认 BOSS 插件支持在读取时按年龄筛选" in result["message"]
    assert "未读取候选人" in result["message"]
    # 不得引导「去掉 age 继续读取」（会读入范围外候选人并计费，续筛还会继承「无年龄」）；
    # 只有点明探查 supported_fields 含 age 的页面滑块设备才指向 boss_filter。
    assert "可去掉 age" not in result["message"]
    assert "不要去掉 age 继续读取" in result["message"]
    assert "supported_fields 含 age" in result["message"] and "boss_filter" in result["message"]
    dispatched.assert_not_awaited()


def test_tool_descriptions_do_not_tell_model_to_drop_age():
    """工具描述与 age 入参说明同样不引导去掉 age 继续。"""
    for text in (BossResumeBatchTool.description, BossResumeBatchTool.InputModel.model_fields["age"].description):
        assert "可去掉 age" not in text


# ---------- 年龄条件必须生效：不归在页面 VIP 筛选、不受会员状态影响 ----------

def test_job_age_default_is_projected_outside_vip_page_filters():
    """职位库把年龄归在 vip_filters；投影给模型时年龄单独成项，不随 VIP 页面筛选默认值取舍。"""
    defaults = _job_filter_defaults({"vip_filters": {"age": {"max": 38}, "gender": "女"}})
    assert defaults["age"] == {"max": 38}
    assert defaults["vip"] == {"filters": [{"label": "性别", "options": ["女"]}]}
    assert "age" not in _job_filter_defaults({"vip_filters": {"gender": "女"}})
    assert "age" not in _job_filter_defaults(None)


def test_tool_descriptions_make_age_mandatory_and_independent_of_membership():
    """2026-12-09 生产：探查把会员报成未知 → VIP 分组不可用 → 模型把职位年龄要求当 VIP 页面筛选丢弃，
    且对用户说“年龄滑块没法用”。工具描述须写明年龄条件必须生效、与会员状态无关，且不再提页面滑块。"""
    batch_age = BossResumeBatchTool.InputModel.model_fields["age"].description
    assert "含年龄时必须传" in BossResumeBatchTool.description and "含年龄时必须传" in batch_age
    assert "不受会员状态影响" in BossResumeBatchTool.description and "不受会员状态影响" in batch_age
    assert "与会员状态无关" in BossFilterTool.description
    assert "不受会员状态影响" in BossFilterOptionsTool.description
    assert "不受会员状态影响" in BossJobsListTool.description
    model_facing = (BossResumeBatchTool.description, batch_age, BossResumeNextTool.description,
                    BossFilterTool.description, BossFilterTool.InputModel.model_fields["age"].description,
                    BossFilterOptionsTool.description, BossJobsListTool.description)
    assert all("滑块" not in text for text in model_facing), "面向模型的描述不再出现“页面滑块”"


def test_operator_prompt_routes_age_regardless_of_membership():
    """提示词是模型执行筛选的首要依据：年龄不进 boss_filter 的页面筛选映射与忽略范围，
    按探查能力传给 boss_resume_batch（或旧插件的 boss_filter）。"""
    prompt = (Path(__file__).resolve().parents[3] / "subagents" / "recruiting-operator" / "SUBAGENT.md").read_text(encoding="utf-8")
    assert "年龄条件必须生效" in prompt
    assert "不受会员状态影响" in prompt
    assert "首批 boss_resume_batch 传 age" in prompt and "含 age 时才在 boss_filter 传 age" in prompt
    assert "年龄范围用 age" not in prompt, "年龄不再写成 boss_filter 的页面筛选参数"


@pytest.mark.asyncio
async def test_explicit_null_min_dropped_before_dispatch(monkeypatch):
    """{"min": null, "max": 40} 合法且下发为 {"max": 40}：插件侧 age.min 不接受 null。"""
    args = BossResumeBatchTool.InputModel(**{"limit": 3, "age": {"min": None, "max": 40}}).model_dump()
    dispatched = AsyncMock(return_value={"success": True})
    with patch("src.local_tools.proxy_tool._device_declares_card_age_filter", return_value=True), \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=dispatched):
        result = await BossResumeBatchTool()._dispatch_and_wait("t", "u", "s", {"id": "d"}, args, None)
    assert result["success"] is True
    assert dispatched.await_args.args[4] == {"limit": 3, "age": {"max": 40}}


@pytest.mark.asyncio
async def test_batch_without_age_skips_capability_check(monkeypatch):
    """不传 age 不触发清单核验（旧插件零改动路径零额外开销）。"""
    with patch("src.local_tools.proxy_tool._device_declares_card_age_filter") as declares, \
            patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock(return_value={"success": True})):
        result = await BossResumeBatchTool()._dispatch_and_wait("t", "u", "s", {"id": "d"}, {"limit": 2}, None)
    assert result["success"] is True
    declares.assert_not_called()


# ---------- prepare_next：年龄只沿可信历史继承 ----------

PARENT = str(uuid4())


def parent(**extra):
    return {"id": PARENT, "tenant_id": "tenant", "user_id": "user", "session_id": "session",
            "device_id": "device", "tool_name": "boss_resume_batch", "state": "succeeded", "effect": "none",
            "arguments_json": {"exclude_names": ["甲先生"], "expected_job_name": "PHP开发"},
            "result_json": {"success": True, "data": {"job_name": "PHP开发", "stop_reason": "limit_reached",
                "processed_names": ["乙先生"], "resumes": [{"candidate_name": "乙先生"}], "failures": []}}, **extra}


def next_kwargs(**extra):
    return {"_trusted_tenant_id": "tenant", "_trusted_user_id": "user", "_session_id": "session",
            "continue_from": PARENT, "limit": 3, **extra}


@pytest.mark.asyncio
async def test_prepare_next_inherits_age_from_trusted_history(monkeypatch):
    monkeypatch.setattr(repository, "list_resume_next_attempts", lambda *a, **k: [])
    monkeypatch.setattr(repository, "get_invocation", lambda *a: parent(
        arguments_json={"exclude_names": ["甲先生"], "expected_job_name": "PHP开发", "age": {"min": 25, "max": None}}))
    result, failure = await continuation.prepare_next(next_kwargs(age={"max": 40}))
    assert failure is None
    assert result["age"] == {"min": 25, "max": None}, "age 只取父调用可信历史，模型 kwargs 传入的不同 age 不生效"
    assert result["exclude_names"] == ["甲先生", "乙先生"]


@pytest.mark.asyncio
async def test_prepare_next_without_parent_age_has_no_age(monkeypatch):
    monkeypatch.setattr(repository, "list_resume_next_attempts", lambda *a, **k: [])
    monkeypatch.setattr(repository, "get_invocation", lambda *a: parent())
    result, failure = await continuation.prepare_next(next_kwargs(age={"max": 40}))
    assert failure is None
    assert "age" not in result


# ---------- 恢复/识别前证明：与派发同一口径继承 age ----------

PROOF_ROW = {"runner_id": "runner", "tenant_id": "tenant", "user_id": "user", "session_id": "session",
             "source": "chat", "session_kind": "web"}
NEXT_REQUEST_PHASE = LocalPhase("exec", "call", "resume.next.request", 0)
MAIN_PHASE = LocalPhase("exec", "call", "main", 0)


async def _dispatched_next(monkeypatch, parent_arguments):
    """按派发口径（prepare_next）得到续筛参数，还原设备读完后证明读取的执行节点。"""
    monkeypatch.setattr(repository, "list_resume_next_attempts", lambda *a, **k: [])
    monkeypatch.setattr(repository, "get_invocation", lambda *a: parent(arguments_json=parent_arguments))
    dispatched, failure = await continuation.prepare_next(next_kwargs())
    assert failure is None
    intent = {"continue_from": PARENT, "limit": 3}
    public = {key: value for key, value in dispatched.items() if not key.startswith("_")}
    node = {"identity": {key: PROOF_ROW[key] for key in ("tenant_id", "user_id", "session_id", "source", "session_kind")},
            "execution_id": "exec", "resources": {
                "local_domain_phases": {NEXT_REQUEST_PHASE.key("runner"): {
                    "runner_id": "runner", "execution_id": "exec", "tool_call_id": "call",
                    "branch": NEXT_REQUEST_PHASE.branch, "ordinal": 0, "phase": "completed", "request": intent,
                    "intent_digest": hashlib.sha256(canonical_json(intent).encode()).hexdigest(),
                    "result": {key: value for key, value in dispatched.items()
                               if not key.startswith("_") or key.startswith("_resume_")}}},
                "local_invocations": {MAIN_PHASE.key("runner"): {
                    "request": {"device_id": "device", "arguments": public},
                    "invocation_id": "next-current"}}}}
    return node, public


def _prove(node):
    return continuation_arguments(PROOF_ROW, node, "call", {"continue_from": PARENT, "limit": 3},
                                  lambda parent_id: repository.get_invocation(parent_id),
                                  load_attempts=lambda parent: [], current_invocation_id="next-current")


@pytest.mark.asyncio
@pytest.mark.parametrize("parent_arguments,has_age", [
    ({"limit": 3, "age": {"max": 35}}, True), ({"limit": 3}, False)])
async def test_recovery_proof_matches_dispatched_continuation(monkeypatch, parent_arguments, has_age):
    """设备读完后、识别计费前的证明（恢复/停稳接续/旧执行收敛共用同一函数）按派发口径
    复算续筛参数：父批带 age 时派发参数继承 age，证明必须同样带 age 才与派发一致——
    否则设备已读完却被 LOCAL_RESUME_CONTINUATION_PROOF_INVALID 中断（2026-12-09 生产复测）。"""
    node, public = await _dispatched_next(monkeypatch, parent_arguments)
    proven = _prove(node)
    assert proven == public
    assert ("age" in proven) is has_age


@pytest.mark.asyncio
async def test_recovery_proof_rejects_changed_inherited_age(monkeypatch):
    """证明保持严格：保存的续筛参数与父批可信历史的 age 不一致即拒绝。"""
    node, _ = await _dispatched_next(monkeypatch, {"limit": 3, "age": {"max": 35}})
    node["resources"]["local_domain_phases"][NEXT_REQUEST_PHASE.key("runner")]["result"]["age"] = {"max": 40}
    with pytest.raises(CheckpointFailure, match="^LOCAL_RESUME_CONTINUATION_PROOF_INVALID$"):
        _prove(node)


# ---------- 入参校验与模型 schema ----------

def test_batch_input_model_validates_and_normalizes_age():
    valid = BossResumeBatchTool.InputModel(**{"age": {"min": 25, "max": 35}})
    assert valid.model_dump()["age"] == {"min": 25, "max": 35}
    unlimited = BossResumeBatchTool.InputModel(**{"age": {"min": 25, "max": None}})
    assert unlimited.model_dump()["age"] == {"min": 25, "max": None}
    upper_only = BossResumeBatchTool.InputModel(**{"age": {"max": None}})
    assert upper_only.model_dump()["age"] == {"max": None}, "exclude_unset 只保留显式提供的一端"
    # 显式 min=null 等同于不传：校验放行，下发前去掉 min（插件侧 age.min 不接受 null）
    explicit_null_min = BossResumeBatchTool.InputModel(**{"age": {"min": None, "max": 40}})
    assert explicit_null_min.model_dump()["age"] == {"max": 40}
    assert BossCardAgeRangeInput(**{"min": 16, "max": 80}).model_dump() == {"min": 16, "max": 80}
    for bad in [{"age": {}}, {"age": {"min": 15}}, {"age": {"min": 81}}, {"age": {"max": 90}},
                {"age": {"min": 40, "max": 30}}, {"age": {"min": None}}, {"age": {"min": None, "max": None}},
                {"age": {"min": "25"}}, {"age": {"min": 25.5}}, {"age": {"extra": 1}}]:
        with pytest.raises(ValidationError):
            BossResumeBatchTool.InputModel(**bad)


def test_next_input_model_has_no_age_field():
    assert "age" not in BossResumeNextTool.InputModel.model_fields, "boss_resume_next 不向模型开放 age"
    assert "age" in BossResumeBatchTool.InputModel.model_fields


@pytest.mark.parametrize("activity", ["今日活跃", ["在线", "本周活跃"]])
def test_card_activity_is_never_a_vip_page_filter(activity):
    defaults = _job_filter_defaults({"vip_filters": {"activity": activity, "age": {"max": 40}}})
    assert defaults == {"ordinary": {}, "vip": {}, "age": {"max": 40},
                        "activity": [activity] if isinstance(activity, str) else activity}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool, arguments", [(BossResumeBatchTool, {"limit": 1}), (BossOpenDetailTool, {"name": "甲先生"})])
async def test_card_activity_requires_declared_support_only_when_set(tool, arguments):
    activity = ["在线", "本周活跃"]
    assert tool.InputModel(**arguments, activity=activity).model_dump()["activity"] == activity
    with pytest.raises(ValidationError):
        tool.InputModel(**arguments, activity=["昨天"])
    with patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock(return_value={"success": True})) as dispatch:
        result = await tool()._dispatch_and_wait("t", "u", "s", {}, {**arguments, "activity": activity}, None)
        assert result["code"] == "FILTER_CAPABILITY_REQUIRED"
        dispatch.assert_not_awaited()
        await tool()._dispatch_and_wait("t", "u", "s", {}, arguments, None)
        assert dispatch.await_args.args[4] == arguments


@pytest.mark.asyncio
async def test_continuation_cannot_drop_or_replace_activity(monkeypatch):
    activity = ["在线", "刚刚活跃"]
    node, public = await _dispatched_next(monkeypatch, {"limit": 3, "activity": activity, "age": {"max": 35}})
    assert public["activity"] == activity
    assert _prove(node) == public
    node["resources"]["local_domain_phases"][NEXT_REQUEST_PHASE.key("runner")]["result"]["activity"] = ["本周活跃"]
    with pytest.raises(CheckpointFailure, match="LOCAL_RESUME_CONTINUATION_PROOF_INVALID"):
        _prove(node)


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", [BossResumeBatchTool, BossResumeNextTool, BossOpenDetailTool])
async def test_declared_activity_is_forwarded_only_to_the_signed_tool(tmp_path, monkeypatch, tool):
    declared = age_tool(name=tool.name)
    declared["inputSchema"]["properties"]["activity"] = {"type": "array", "items": {"type": "string"}}
    device = boss_device(tmp_path, monkeypatch, declared)
    args = {"activity": ["本周活跃", "在线"]}
    with patch.object(LocalToolProxyTool, "_dispatch_and_wait", new=AsyncMock(return_value={"success": True})) as dispatch:
        assert (await tool()._dispatch_and_wait("t", "u", "s", device, args, None))["success"]
        assert dispatch.await_args.args[4] == args
        other = BossResumeBatchTool if tool is BossOpenDetailTool else BossOpenDetailTool
        assert (await other()._dispatch_and_wait("t", "u", "s", device, args, None))["code"] == "FILTER_CAPABILITY_REQUIRED"
        dispatch.assert_awaited_once()


def test_job_card_filter_summary_does_not_prompt_for_vip():
    summary = _job_option_description({"job_requirements": {"vip_filters": {
        "age": {"min": 25}, "activity": ["在线", "本周活跃"]}}}, 2, 1)
    assert "VIP" not in summary and "在线、本周活跃" in summary and "25" in summary


@pytest.mark.parametrize("age_max, skipped_by", [(20, "skipped_by_age"), (35, "skipped_by_activity")])
def test_empty_viewport_can_continue_regardless_of_which_card_filter_skipped_first(age_max, skipped_by):
    # 30 岁、本周活跃的卡片在上限 20 时先被年龄排除，上限 35 时才计入活跃度跳过。
    result = {"success": True, "effect": "none", "invocation_id": PARENT, "data": {
        "job_name": "PHP开发", "resumes": [], "processed_names": ["甲先生"],
        "stop_reason": "viewport_complete", skipped_by: 1, "attempted": 0}}
    metadata = continuation.batch_metadata(result, {"activity": ["在线"], "age": {"max": age_max}})
    receipt = continuation.filter_terminal_result(result, metadata)
    assert receipt["data"]["continuation"]["available"]
    assert receipt["data"][skipped_by] == 1
    assert "boss_resume_next" in receipt["message"]
