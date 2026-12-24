"""BOSS 牛人主动回复（Phase 3）真实 PostgreSQL 集成测试

覆盖（对应 docs/design/recruiting/boss-inbound-greeting-design.md §6.4/§6.5）：
- 派发前解析（真实简历行）：非牛人主动来源 / 未关联职位 / 无话术 / 话术含 {{ 占位符 /
  已回复（reply_status=sent）各自被拒且不建 invocation；达标且有话术 → CLI 入参
  { followup, message, exchange } 恰好下发
- 预留（入队事务内）：写入 reply_status='unknown' 与 reply/渠道 invocation；exchange 单渠道
  只预留该渠道；形状不合法 / 四元组不符 / 已 sent → 拒绝且回滚（无 invocation 行）
- unknown 放行：原调用从未到达设备（已取消、effect=none、claimed_at IS NULL）才允许；
  已被领取（到达设备）的 unknown 拒绝
- 回执（write_result 事务内）：消息 sent → reply_status/reply_at + 出站沟通记录（重复回执
  只写一条）；not_sent 且 effect=none → not_sent（允许再次预留重试）；unknown 保持；
  渠道 requested / disabled / not_sent / skipped 落库；旧调用的渠道回执改不动新预留
- 租户与用户隔离：他租户/他用户的 resume_id 无法解析、无法预留

测试数据全部为虚构姓名与摘要；不连接 Chrome。
"""

import hashlib
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.local_tools import boss_followup, repository
from src.local_tools.proxy_tool import BossInboundReplyTool, LocalToolProxyTool
from src.services import recruiting_job_service
from src.services import recruiting_resume_service as resume_service

pytestmark = pytest.mark.integration

ACCOUNT = "aa" * 32
AVATAR = "bb" * 32
OTHER_ACCOUNT = "cc" * 32
SCRIPT = "您好，看了您的经历很匹配，方便交换联系方式聊聊吗"
CANDIDATE = "测试牛人甲"


def _target(name=CANDIDATE, job=None):
    return {"name": name, "job": job or "虚构主动职位", "account": ACCOUNT, "avatar": AVATAR}


@pytest.fixture(scope="module", autouse=True)
def _ensure_tables():
    from src.db.database import get_db_connection
    from src.services.recruiting_job_service import init_recruiting_job_tables
    from src.services.recruiting_resume_service import init_recruiting_operator_tables
    from src.services.recruiting_resume_timeline_service import init_recruiting_timeline_tables

    with get_db_connection() as conn:
        init_recruiting_job_tables(conn)
        init_recruiting_operator_tables(conn)
        init_recruiting_timeline_tables(conn)
        conn.commit()


def _make_tenant_user():
    from src.db.database import get_db_connection
    from src.saas.db.tenant_db import TenantDB

    tenant_code = f"T{uuid.uuid4().hex[:6].upper()}"
    tenant = TenantDB.create(
        company_name=f"牛人回复测试租户-{tenant_code}",
        tenant_code=tenant_code,
        contact_name="测试联系人",
        contact_phone="13800000000",
    )
    if not tenant:
        pytest.skip("无法创建测试租户（DB 不可用）")
    return tenant["tenant_id"], f"test_user_{uuid.uuid4().hex[:8]}"


def _cleanup(tenant_id):
    from src.db.database import get_db_connection
    from src.saas.db.tenant_db import TenantDB
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            for table in ("bs_recruiting_operator_resume_comm_logs", "bs_recruiting_operator_resumes",
                          "bs_recruiting_operator_job_scripts", "bs_recruiting_operator_jobs"):
                cursor.execute(f"DELETE FROM {table} WHERE tenant_id = %s", (tenant_id,))
            cursor.execute("DELETE FROM local_tool_invocations WHERE tenant_id = %s", (tenant_id,))
            conn.commit()
    except Exception:
        pass
    TenantDB.delete(tenant_id)
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))
            conn.commit()
    except Exception:
        pass


@pytest.fixture
def tenant_user():
    tenant_id, user_id = _make_tenant_user()
    yield tenant_id, user_id
    _cleanup(tenant_id)


def _create_job_with_script(tenant_id, job_name=None, *, script=SCRIPT):
    job = recruiting_job_service.create_job(tenant_id, job_name=job_name or "虚构主动职位")
    if script is not None:
        created = recruiting_job_service.create_script(
            tenant_id, job["id"], category="主动应答", title="主动开场", content=script)
        assert created is not None
    return job


def _create_inbound_resume(tenant_id, user_id, job_id=None, *, target=None, match_status="matched",
                           source="boss_inbound", boss_followup=None):
    """创建一份牛人主动入库简历（真实入库路径自动写 inbound_at）。"""
    record = resume_service.create_resume_record(
        tenant_id, user_id,
        candidate_name=(target or _target())["name"],
        job_name=(target or _target())["job"],
        job_id=job_id,
        source=source,
        boss_target=target or _target(),
        boss_followup=boss_followup if boss_followup is not None else {"inbound_invocation": "inv-inbound"},
    )
    if match_status is not None:
        from src.db.database import get_db_connection
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE bs_recruiting_operator_resumes SET match_status=%s, match_score=82 "
                           "WHERE id=%s AND tenant_id=%s",
                           (match_status, record["id"], tenant_id))
            conn.commit()
    return record["id"]


def _create_device(tenant_id, user_id):
    return str(repository.create_device(tenant_id, user_id, uuid.uuid4().hex)["id"])


def _create_invocation(tenant_id, user_id, device_id, args, tool="boss_inbound_reply"):
    return repository.create_invocation(tenant_id, user_id, device_id, tool, args, "offline")


def _receipt(invocation_id, tenant_id, device_id, success, data=None, effect="none", code=None, message=None):
    claim = repository.claim_next(device_id, tenant_id, "test", 60)
    assert claim is not None and str(claim["id"]) == invocation_id
    return repository.write_result(invocation_id, tenant_id, "test", success,
                                   code=code, message=message, data=data, effect=effect)


def _followup_of(tenant_id, resume_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT boss_followup FROM bs_recruiting_operator_resumes WHERE id=%s AND tenant_id=%s",
                       (resume_id, tenant_id))
        return dict(cursor.fetchone()["boss_followup"])


def _fees(tenant_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT model, credit_cost FROM client_usage_logs WHERE tenant_id=%s ORDER BY id",
                       (tenant_id,))
        return [{"model": r["model"], "credit_cost": float(r["credit_cost"])}
                for r in cursor.fetchall()]


def _credit_cost_of(invocation_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT credit_cost FROM local_tool_invocations WHERE id=%s", (invocation_id,))
        row = cursor.fetchone()
        return None if row is None or row["credit_cost"] is None else float(row["credit_cost"])


def _comm_logs(tenant_id, resume_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT direction, channel, content, user_id FROM bs_recruiting_operator_resume_comm_logs "
                       "WHERE resume_id=%s AND tenant_id=%s ORDER BY id", (resume_id, tenant_id))
        return [dict(r) for r in cursor.fetchall()]


def _call(coro):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _reply_dispatch(tenant_id, user_id, args):
    """派发打桩（与 TestDispatchPrecheck 同款）：只截获最终 CLI 入参，不建 invocation。"""
    device = {"id": "dev-x", "selected": True, "status": "active",
              "capabilities_json": {"provider_id": "ai.aidwork.boss-recruiting",
                                    "declared_tools": {"boss-recruiting": ["boss_inbound_reply"]},
                                    "plugin_manifest_digests": {"boss-recruiting": "sha256:" + "c" * 64}}}
    tool = BossInboundReplyTool()
    with patch("src.local_tools.proxy_tool._declares_inbound_tool", return_value=True), \
         patch.object(LocalToolProxyTool, "_dispatch_and_wait",
                      new=AsyncMock(return_value={"success": True, "data": {}})) as base:
        result = _call(tool._dispatch_and_wait(tenant_id, user_id, None, device, args, None))
    return result, base


def _script_token(job_id, content=SCRIPT):
    return hashlib.sha256(f"{str(uuid.UUID(str(job_id)))}\n{content}".encode("utf-8")).hexdigest()


def _invocation_count(tenant_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS n FROM local_tool_invocations WHERE tenant_id=%s", (tenant_id,))
        return cursor.fetchone()["n"]


# ============== 派发前解析（真实简历行） ==============


class TestDispatchPrecheck:
    def _device(self):
        return {"id": "dev-x", "selected": True, "status": "active",
                "capabilities_json": {"provider_id": "ai.aidwork.boss-recruiting",
                                      "declared_tools": {"boss-recruiting": ["boss_inbound_reply"]},
                                      "plugin_manifest_digests": {"boss-recruiting": "sha256:" + "c" * 64}}}

    def _dispatch(self, tenant_id, user_id, args, *, token_job=None, token_content=SCRIPT):
        # script_token 缺省按 token_job 职位与标准正文计算（评审修复问题 1 后的合法模型入参）；
        # 个别用例显式不传以覆盖派发层兜底拒绝。
        if token_job is not None and "script_token" not in args:
            args = {**args, "script_token": _script_token(token_job, token_content)}
        tool = BossInboundReplyTool()
        with patch("src.local_tools.proxy_tool._declares_inbound_tool", return_value=True), \
             patch.object(LocalToolProxyTool, "_dispatch_and_wait",
                          new=AsyncMock(return_value={"success": True, "data": {}})) as base:
            result = _call(tool._dispatch_and_wait(tenant_id, user_id, None, self._device(), args, None))
        return result, base

    def test_success_builds_cli_args_with_script_content(self, tenant_user):
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid, "exchange": "wechat"},
                                      token_job=job["id"])
        assert result["success"] is True
        cli_args = base.await_args.args[5]
        assert cli_args == {"followup": {**_target(), "resume_id": rid},
                            "message": SCRIPT, "exchange": "wechat"}
        assert base.await_args.kwargs["plugin_manifest_digest"] == "sha256:" + "c" * 64

    def test_rejections(self, tenant_user):
        tenant_id, user_id = tenant_user
        # 非牛人主动来源（source='boss' 无 inbound_at）
        rid_boss = _create_inbound_resume(tenant_id, user_id, source="boss",
                                          boss_followup={"greeted_at": "x"})
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid_boss})
        assert result == dict(result, success=False, code="REPLY_NOT_ALLOWED", effect="none")
        assert base.await_count == 0
        # 未关联职位
        rid_no_job = _create_inbound_resume(tenant_id, user_id, None)
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid_no_job})
        assert result["success"] is False and "未关联职位" in result["message"]
        # 无话术 / 话术含占位符
        job_plain = _create_job_with_script(tenant_id, "虚构无话术职位", script=None)
        rid_plain = _create_inbound_resume(tenant_id, user_id, job_plain["id"])
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid_plain})
        assert result["success"] is False and "未配置「主动应答」话术" in result["message"]
        job_tpl = _create_job_with_script(tenant_id, "虚构占位话术职位", script="你好{{name}}")
        rid_tpl = _create_inbound_resume(tenant_id, user_id, job_tpl["id"])
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid_tpl},
                                      token_job=job_tpl["id"], token_content="你好{{name}}")
        assert result["success"] is False and "{{" in result["message"]
        assert base.await_count == 0

    def test_sent_rejected_and_tenant_isolation(self, tenant_user):
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        # 预留并写 sent 回执 → 再派发被拒
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                            "wechat": "requested", "phone": "requested"},
                 effect="applied")
        result, base = self._dispatch(tenant_id, user_id, {"resume_id": rid})
        assert result["success"] is False and "至多回复一次" in result["message"]
        assert base.await_count == 0
        # 租户隔离：全新租户的 user 查询本租户简历 → 解析不到
        other_tenant, other_user = _make_tenant_user()
        try:
            result, base = self._dispatch(other_tenant, other_user, {"resume_id": rid})
            assert result["success"] is False and "核对原记录" in result["message"]
        finally:
            _cleanup(other_tenant)


# ============== 预留（入队事务内） ==============


class TestReserve:
    def test_reserves_reply_and_channels(self, tenant_user):
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "unknown"
        assert followup["reply_invocation"] == invocation
        for channel in ("wechat", "phone"):
            assert followup[channel] == "unknown"
            assert followup[f"{channel}_invocation"] == invocation

    def test_single_channel_reservation_only(self, tenant_user):
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "wechat"}
        _create_invocation(tenant_id, user_id, device, args)
        followup = _followup_of(tenant_id, rid)
        assert followup["wechat"] == "unknown" and followup["wechat_invocation"]
        assert "phone" not in followup and "phone_invocation" not in followup

    def test_shape_violations_rollback_insert(self, tenant_user):
        """形状不合法 / 四元组不符：预留抛 STOP，invocation 插入一并回滚（无残留行）"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        bad_args = [
            {"followup": {**_target(), "resume_id": "x"}, "message": SCRIPT, "exchange": "both"},
            {"followup": {**_target(), "resume_id": rid}, "exchange": "both"},  # 缺 message
            {"followup": {**_target(), "resume_id": rid}, "message": "  ", "exchange": "both"},
            {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "email"},
            # 四元组与简历行不符（另一账号摘要）
            {"followup": {**_target(), "account": OTHER_ACCOUNT, "resume_id": rid},
             "message": SCRIPT, "exchange": "both"},
        ]
        from src.db.database import get_db_connection
        for args in bad_args:
            with pytest.raises(repository.DeviceOperationUnresolved):
                _create_invocation(tenant_id, user_id, device, args)
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS n FROM local_tool_invocations WHERE tenant_id=%s", (tenant_id,))
            assert cursor.fetchone()["n"] == 0

    def test_sent_blocks_second_reservation(self, tenant_user):
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        _receipt(first, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                       "wechat": "requested", "phone": "requested"},
                 effect="applied")
        assert _followup_of(tenant_id, rid)["reply_status"] == "sent"
        with pytest.raises(repository.DeviceOperationUnresolved):
            _create_invocation(tenant_id, user_id, device, args)

    def test_unknown_without_device_reach_allows_retry(self, tenant_user):
        """unknown 且原调用从未到达设备（取消、effect=none）→ 允许再次预留"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        assert repository.request_cancel(first, tenant_id)  # queued → cancelled，从未被领取
        second = _create_invocation(tenant_id, user_id, device, args)
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_invocation"] == second
        assert followup["reply_status"] == "unknown"

    def test_unknown_after_claim_blocks_retry(self, tenant_user):
        """unknown 且原调用已被领取（到达设备）→ 拒绝，防止重复回复"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        claim = repository.claim_next(device, tenant_id, "test", 60)
        assert str(claim["id"]) == first
        repository.write_result(first, tenant_id, "test", False, code="EXECUTION_UNKNOWN",
                                message="结果未知", effect="unknown")
        assert _followup_of(tenant_id, rid)["reply_status"] == "unknown"
        with pytest.raises(repository.DeviceOperationUnresolved):
            _create_invocation(tenant_id, user_id, device, args)

    def test_not_sent_allows_retry(self, tenant_user):
        """核验不过的零输入成功回执（CLI 真实 envelope）→ not_sent，允许再次预留重试"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        _receipt(first, tenant_id, device, True,
                 data={"replied": False, "reason": "already_replied", "message": "not_sent",
                       "wechat": "skipped", "phone": "skipped"},
                 effect="none")
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "not_sent"
        second = _create_invocation(tenant_id, user_id, device, args)
        assert _followup_of(tenant_id, rid)["reply_invocation"] == second

    def test_zero_effect_failure_receipt_allows_retry(self, tenant_user):
        """设备已领取后输入前失败（UI_CHANGED 等，effect=none，无 message 键）→ not_sent，
        允许再次预留重试（无副作用的失败不得永久 STOP）"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        _receipt(first, tenant_id, device, False, code="UI_CHANGED", message="页面异常",
                 data={}, effect="none")
        assert _followup_of(tenant_id, rid)["reply_status"] == "not_sent"
        second = _create_invocation(tenant_id, user_id, device, args)
        assert _followup_of(tenant_id, rid)["reply_invocation"] == second

    def test_applied_failure_without_confirmation_keeps_unknown(self, tenant_user):
        """已领取后的失败且无已确认消息（effect=applied 但 confirmed_items 无 sent）→
        保持 unknown，再次预留仍被拒（绝不重复回复）"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        _receipt(first, tenant_id, device, False, code="UI_CHANGED", message="渠道点击失败",
                 data={"confirmed_items": [{"exchange": "wechat"}]}, effect="applied")
        assert _followup_of(tenant_id, rid)["reply_status"] == "unknown"
        with pytest.raises(repository.DeviceOperationUnresolved):
            _create_invocation(tenant_id, user_id, device, args)

    def test_user_isolation(self, tenant_user):
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        # 他用户：简历行查不到 → STOP
        with pytest.raises(repository.DeviceOperationUnresolved):
            _create_invocation(tenant_id, "other-user", device, args)


# ============== 回执（write_result 事务内） ==============


class TestRecord:
    def test_sent_writes_status_and_single_comm_log(self, tenant_user):
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                            "wechat": "requested", "phone": "requested"},
                 effect="applied")
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "sent" and followup["reply_at"]
        logs = _comm_logs(tenant_id, rid)
        assert len(logs) == 1
        assert logs[0]["direction"] == "out" and logs[0]["channel"] == "boss"
        assert logs[0]["content"] == SCRIPT
        # 重复回执（同 invocation 二次 record）不重复写沟通记录
        from src.db.database import get_db_connection
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM local_tool_invocations WHERE id=%s", (invocation,))
            row = dict(cursor.fetchone())
            boss_followup.record(cursor, repository.observed_invocation(row))
            conn.commit()
        assert len(_comm_logs(tenant_id, rid)) == 1

    def test_zero_effect_receipt_never_bills(self, tenant_user):
        """核验不过的零输入成功回执（CLI 真实 envelope）→ 不计费、credit_cost 为 NULL、
        reply_status 为 not_sent；同一简历再发一次同样不计费；消息 sent 恰扣 1.0 一次"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        for round_index in range(2):
            invocation = _create_invocation(tenant_id, user_id, device, args)
            _receipt(invocation, tenant_id, device, True,
                     data={"replied": False, "reason": "already_replied", "message": "not_sent",
                           "wechat": "skipped", "phone": "skipped"},
                     effect="none")
            assert _followup_of(tenant_id, rid)["reply_status"] == "not_sent"
            assert not _fees(tenant_id)
            assert _credit_cost_of(invocation) is None
        # 消息真发出：恰扣一次 1.0
        sent = _create_invocation(tenant_id, user_id, device, args)
        _receipt(sent, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                      "wechat": "requested", "phone": "requested"},
                 effect="applied")
        fees = _fees(tenant_id)
        assert fees == [{"model": "boss_inbound_reply", "credit_cost": 1.0}]
        assert _credit_cost_of(sent) == 1.0

    @pytest.mark.parametrize("effect", ["partial", "applied", "unknown"])
    def test_sent_confirmed_by_failure_receipt(self, tenant_user, effect):
        """消息已确认发出、后续步骤失败（失败 envelope、confirmed_items 含 sent=True；
        真实 CLI 的 effect 为 partial——businessEffect confirmed 且有完成项，另有 applied/
        unknown 形态）→ 三种都按「消息 sent」处理：reply_status/reply_at 与一条出站沟通记录；
        失败 envelope 不计费（既有口径）"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, False, code="UI_CHANGED", message="后续核验失败",
                 data={"confirmed_items": [{"contact": CANDIDATE, "sent": True}]},
                 effect=effect)
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "sent" and followup["reply_at"]
        logs = _comm_logs(tenant_id, rid)
        assert len(logs) == 1 and logs[0]["content"] == SCRIPT
        assert not _fees(tenant_id)

    def test_channel_statuses(self, tenant_user):
        """渠道回执：requested / disabled / not_sent / unknown 保持 / skipped → not_sent"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                            "wechat": "requested", "phone": "unknown",
                                                            "issue": "unknown"},
                 effect="unknown")
        followup = _followup_of(tenant_id, rid)
        assert followup["wechat"] == "requested"
        assert followup["phone"] == "unknown"  # 保持预留

    def test_disabled_channel_lands_on_applied_receipt(self, tenant_user):
        """真实回执（消息 sent + 某渠道 disabled，整体 effect=applied）：明确给出的渠道状态直接落库"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, True, data={"replied": True, "message": "sent",
                                                            "wechat": "disabled", "phone": "not_sent"},
                 effect="applied")
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "sent"
        assert followup["wechat"] == "disabled"
        assert followup["phone"] == "not_sent"

    def test_old_receipt_cannot_touch_new_reservation(self, tenant_user):
        """旧调用的渠道回执改不动新预留（*_invocation 绑定校验）"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        first = _create_invocation(tenant_id, user_id, device, args)
        repository.request_cancel(first, tenant_id)
        second = _create_invocation(tenant_id, user_id, device, args)
        # 用旧 invocation 的身份伪造一条 requested 回执 → 渠道不被改写
        from src.db.database import get_db_connection
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM local_tool_invocations WHERE id=%s", (first,))
            row = dict(cursor.fetchone())
            row["state"], row["effect"] = "succeeded", "applied"
            row["result_json"] = {"success": True, "data": {"replied": True, "message": "sent",
                                                            "wechat": "requested", "phone": "requested"}}
            boss_followup.record(cursor, repository.observed_invocation(row))
            conn.commit()
        followup = _followup_of(tenant_id, rid)
        assert followup["wechat"] == "unknown" and followup["phone"] == "unknown"
        assert followup["reply_invocation"] == second

    def test_failed_receipt_keeps_unknown(self, tenant_user):
        """失败且回执含未知步骤（message!=sent/not_sent）→ 保持预留 unknown，不误写"""
        tenant_id, user_id = tenant_user
        rid = _create_inbound_resume(tenant_id, user_id)
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, False, code="EXECUTION_UNKNOWN",
                 data={"replied": True, "message": "sent", "wechat": "unknown", "phone": "skipped"},
                 effect="unknown")
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "unknown"  # 消息结果未知：保持 unknown
        assert followup["phone"] == "not_sent"  # skipped 明确 → not_sent


# ============== 话术 token（评审修复问题 1：用户确认的话术不可被替换） ==============


class TestScriptToken:
    """派发前核对 reply_script.token：扫描展示 → 回复派发之间话术被编辑/换序、或 token
    属于别的职位时，以 REPLY_SCRIPT_CHANGED 拒绝（effect none、不建 invocation、不预留）。"""

    def test_matching_token_dispatches_and_cli_args_stay_unchanged(self, tenant_user):
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "exchange": "wechat",
                                        "script_token": _script_token(job["id"])})
        assert result["success"] is True, result.get("message")
        cli_args = base.await_args.args[5]
        # CLI 入参形状不变：token 只做服务端派发前校验，不进 { followup, message, exchange }
        assert cli_args == {"followup": {**_target(), "resume_id": rid},
                            "message": SCRIPT, "exchange": "wechat"}
        assert "script_token" not in json.dumps(cli_args)

    def test_edited_content_rejected_without_invocation(self, tenant_user):
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        script = recruiting_job_service.first_inbound_reply_script(tenant_id, job["id"])
        recruiting_job_service.update_script(tenant_id, script["id"], content="同事改过的话术")
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "script_token": _script_token(job["id"])})
        assert result["success"] is False and result["code"] == "REPLY_SCRIPT_CHANGED"
        assert result["effect"] == "none" and "重新" in result["message"]
        assert base.await_count == 0
        assert _invocation_count(tenant_id) == 0
        assert "reply_status" not in _followup_of(tenant_id, rid)

    def test_reordered_script_rejected(self, tenant_user):
        """另一条话术升为排序第一条 → 与用户确认的不一致，拒绝"""
        tenant_id, user_id = tenant_user
        job = recruiting_job_service.create_job(tenant_id, job_name="虚构换序职位")
        created = recruiting_job_service.create_script(tenant_id, job["id"], category="主动应答",
                                                       title="第一条", content=SCRIPT, sort_order=1)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        recruiting_job_service.create_script(tenant_id, job["id"], category="主动应答",
                                             title="新第一条", content="新正文", sort_order=0)
        recruiting_job_service.update_script(tenant_id, created["id"], sort_order=2)
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "script_token": _script_token(job["id"])})
        assert result["success"] is False and result["code"] == "REPLY_SCRIPT_CHANGED"
        assert base.await_count == 0 and _invocation_count(tenant_id) == 0

    def test_token_of_other_job_rejected(self, tenant_user):
        tenant_id, user_id = tenant_user
        job_a = _create_job_with_script(tenant_id)
        job_b = _create_job_with_script(tenant_id, "虚构另一职位")
        rid = _create_inbound_resume(tenant_id, user_id, job_a["id"])
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "script_token": _script_token(job_b["id"])})
        assert result["success"] is False and result["code"] == "REPLY_SCRIPT_CHANGED"
        assert base.await_count == 0

    def test_missing_token_rejected_at_dispatch(self, tenant_user):
        """派发层兜底：入参缺 token（未经 InputModel 的调用）同样拒绝，不派发"""
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        result, base = _reply_dispatch(tenant_id, user_id, {"resume_id": rid})
        assert result["success"] is False and result["code"] == "REPLY_SCRIPT_CHANGED"
        assert base.await_count == 0 and _invocation_count(tenant_id) == 0

    def test_missing_or_malformed_token_fails_args_validation(self, tenant_user):
        """入参校验：script_token 必填且为 64 位十六进制（模型入参层与 _validate_args 同步）"""
        from pydantic import ValidationError
        tool = BossInboundReplyTool()
        assert tool._validate_args({"resume_id": 1, "script_token": "a" * 64}) is None
        assert tool._validate_args({"resume_id": 1}) is not None
        assert tool._validate_args({"resume_id": 1, "script_token": "ZZZZ"}) is not None
        assert tool._validate_args({"resume_id": 1, "script_token": "a" * 63}) is not None
        with pytest.raises(ValidationError):
            tool.InputModel.model_validate({"resume_id": 1})
        with pytest.raises(ValidationError):
            tool.InputModel.model_validate({"resume_id": 1, "script_token": "短"})
        parsed = tool.InputModel.model_validate({"resume_id": 1, "script_token": "b" * 64})
        assert parsed.script_token == "b" * 64


# ============== min_score 与 script_content（2026-12-24 无人值守调整） ==============


class TestMinScoreAndScriptContent:
    """开局一次问清（真实简历行与话术行）：min_score 为本轮分数线（分数达标即可派发，
    不看 match_status）；script_content 为开局确认话术（服务端按指纹核对后原样下发，
    职位话术中途被改不影响本轮）。缺省时行为与现在完全一致。"""

    def _dispatch(self, tenant_id, user_id, args):
        tool = BossInboundReplyTool()
        device = {"id": "dev-x", "selected": True, "status": "active",
                  "capabilities_json": {"provider_id": "ai.aidwork.boss-recruiting",
                                        "declared_tools": {"boss-recruiting": ["boss_inbound_reply"]},
                                        "plugin_manifest_digests": {"boss-recruiting": "sha256:" + "c" * 64}}}
        with patch("src.local_tools.proxy_tool._declares_inbound_tool", return_value=True), \
             patch.object(LocalToolProxyTool, "_dispatch_and_wait",
                          new=AsyncMock(return_value={"success": True, "data": {}})) as base:
            result = _call(tool._dispatch_and_wait(tenant_id, user_id, None, device, args, None))
        return result, base

    def test_min_score_reached_dispatches_despite_pending_status(self, tenant_user):
        """match_score=82 ≥ min_score=70 即派发，即使 match_status 不是 matched"""
        from src.db.database import get_db_connection
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"], match_status="pending")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT match_score, match_status FROM bs_recruiting_operator_resumes "
                           "WHERE id=%s AND tenant_id=%s", (rid, tenant_id))
            row = dict(cursor.fetchone())
        assert row["match_score"] == 82 and row["match_status"] == "pending"
        result, base = self._dispatch(tenant_id, user_id,
                                      {"resume_id": rid, "min_score": 70,
                                       "script_token": _script_token(job["id"])})
        assert result["success"] is True, result.get("message")
        assert base.await_args.args[5]["message"] == SCRIPT

    def test_min_score_not_reached_rejected_with_scores(self, tenant_user):
        """低于分数线拒绝，文案带实际分数与本轮分数线；不传 min_score 仍按 match_status"""
        from src.db.database import get_db_connection
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE bs_recruiting_operator_resumes SET match_score=60 "
                           "WHERE id=%s AND tenant_id=%s", (rid, tenant_id))
            conn.commit()
        result, base = self._dispatch(tenant_id, user_id,
                                      {"resume_id": rid, "min_score": 70,
                                       "script_token": _script_token(job["id"])})
        assert result["success"] is False and result["code"] == "REPLY_NOT_ALLOWED"
        assert "60" in result["message"] and "70" in result["message"]
        assert base.await_count == 0
        # 对照：不传 min_score 且 match_status=matched → 照常派发（分数 60 不参与判定，行为不变）
        result, base = self._dispatch(tenant_id, user_id,
                                      {"resume_id": rid, "script_token": _script_token(job["id"])})
        assert result["success"] is True, result.get("message")

    def test_script_content_sends_brought_back_script_ignoring_current_job_script(
        self, tenant_user
    ):
        """带回旧话术：职位话术事后被同事改掉，指纹一致仍按旧话术下发，不读职位当前话术"""
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        old_token = _script_token(job["id"], SCRIPT)
        script = recruiting_job_service.first_inbound_reply_script(tenant_id, job["id"])
        recruiting_job_service.update_script(tenant_id, script["id"], content="同事改后的新话术")
        result, base = self._dispatch(tenant_id, user_id,
                                      {"resume_id": rid, "script_token": old_token,
                                       "script_content": SCRIPT})
        assert result["success"] is True, result.get("message")
        cli_args = base.await_args.args[5]
        assert cli_args["message"] == SCRIPT
        assert "script_content" not in json.dumps(cli_args)

    def test_script_content_works_for_unconfigured_job(self, tenant_user):
        """职位未配置话术：script_content 是唯一话术来源，指纹一致即派发"""
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id, "虚构无话术职位", script=None)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        result, base = self._dispatch(
            tenant_id, user_id,
            {"resume_id": rid, "script_token": _script_token(job["id"], "您好，方便聊聊吗"),
             "script_content": "您好，方便聊聊吗"})
        assert result["success"] is True, result.get("message")
        assert base.await_args.args[5]["message"] == "您好，方便聊聊吗"

    def test_script_content_mismatch_rejected_without_invocation(self, tenant_user):
        """带回话术与开局确认指纹不一致（话术被改）→ REPLY_SCRIPT_CHANGED，
        文案说明带回的话术与开局确认的不一致、未发送；不建 invocation、不预留"""
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        script = recruiting_job_service.first_inbound_reply_script(tenant_id, job["id"])
        recruiting_job_service.update_script(tenant_id, script["id"], content="同事改后的新话术")
        result, base = self._dispatch(
            tenant_id, user_id,
            {"resume_id": rid, "script_token": _script_token(job["id"], "同事改后的新话术"),
             "script_content": SCRIPT})
        assert result["success"] is False and result["code"] == "REPLY_SCRIPT_CHANGED"
        assert "不一致" in result["message"] and "未发送" in result["message"]
        assert base.await_count == 0 and _invocation_count(tenant_id) == 0
        assert "reply_status" not in _followup_of(tenant_id, rid)

    def test_sent_receipt_records_script_content_body(self, tenant_user):
        """script_content 派发后的回执：出站沟通记录正文=带回话术（预留→回执全链路）"""
        tenant_id, user_id = tenant_user
        job = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job["id"])
        user_script = "用户开局填写、本次使用的话术"
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": user_script,
                "exchange": "both"}
        invocation = _create_invocation(tenant_id, user_id, device, args)
        _receipt(invocation, tenant_id, device, True,
                 data={"replied": True, "message": "sent", "wechat": "requested",
                       "phone": "requested"}, effect="applied")
        followup = _followup_of(tenant_id, rid)
        assert followup["reply_status"] == "sent"
        logs = _comm_logs(tenant_id, rid)
        assert len(logs) == 1 and logs[0]["content"] == user_script


# ============== 改绑职位（评审修复问题 2：B 岗话术不得发给 A 岗会话） ==============


class TestJobMismatch:
    """原会话职位（boss_target->>'job'）必须与简历当前职位（job_name）一致：改绑过职位的
    简历拒绝自动回复（REPLY_NOT_ALLOWED，effect none），不影响其他简历。"""

    def test_rebound_resume_rejected_and_unbound_control_dispatches(self, tenant_user):
        tenant_id, user_id = tenant_user
        job_a = _create_job_with_script(tenant_id)
        job_b = _create_job_with_script(tenant_id, "虚构改绑职位")
        rid = _create_inbound_resume(tenant_id, user_id, job_a["id"])
        assert resume_service.update_resume(tenant_id, rid, job_id=job_b["id"]) is not None
        rebound = resume_service.get_resume(tenant_id, rid)
        assert rebound["job_name"] == "虚构改绑职位"
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "script_token": _script_token(job_b["id"])})
        assert result["success"] is False and result["code"] == "REPLY_NOT_ALLOWED"
        assert "不一致" in result["message"]
        assert base.await_count == 0 and _invocation_count(tenant_id) == 0
        assert "reply_status" not in _followup_of(tenant_id, rid)
        # 对照：未改绑的简历照常派发
        rid_ok = _create_inbound_resume(tenant_id, user_id, job_a["id"])
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid_ok, "script_token": _script_token(job_a["id"])})
        assert result["success"] is True, result.get("message")

    def test_reserve_after_resolve_rejects_rebound_row(self, tenant_user):
        """解析通过后、入队前被改绑：预留加锁 SELECT 按 job_name=boss_target->>'job' 收紧 →
        失配抛 STOP，invocation 插入一并回滚（无残留行）"""
        tenant_id, user_id = tenant_user
        job_a = _create_job_with_script(tenant_id)
        job_b = _create_job_with_script(tenant_id, "虚构改绑职位")
        rid = _create_inbound_resume(tenant_id, user_id, job_a["id"])
        assert boss_followup.resolve_inbound(tenant_id, user_id, rid) is not None
        resume_service.update_resume(tenant_id, rid, job_id=job_b["id"])
        mismatch = boss_followup.resolve_inbound(tenant_id, user_id, rid)
        assert mismatch == {"job_mismatch": True}
        device = _create_device(tenant_id, user_id)
        args = {"followup": {**_target(), "resume_id": rid}, "message": SCRIPT, "exchange": "both"}
        with pytest.raises(repository.DeviceOperationUnresolved):
            _create_invocation(tenant_id, user_id, device, args)
        assert _invocation_count(tenant_id) == 0

    def test_unbound_resume_still_rejected_without_job(self, tenant_user):
        """job_name 为空（未关联/清除关联职位）仍走既有「未关联职位」拒绝，不落 job_mismatch：
        「可能改绑过职位」的提示只适用于 job_name 非空且与原会话职位不一致的行"""
        tenant_id, user_id = tenant_user
        job_a = _create_job_with_script(tenant_id)
        rid = _create_inbound_resume(tenant_id, user_id, job_a["id"])
        # PATCH 空串语义：清除关联，job_id 与 job_name 一并置 NULL
        assert resume_service.update_resume(tenant_id, rid, job_id="") is not None
        record = boss_followup.resolve_inbound(tenant_id, user_id, rid)
        assert record is not None and "job_mismatch" not in record
        result, base = _reply_dispatch(tenant_id, user_id,
                                       {"resume_id": rid, "script_token": _script_token(uuid.uuid4())})
        assert result["success"] is False and "未关联职位" in result["message"]
        assert base.await_count == 0
