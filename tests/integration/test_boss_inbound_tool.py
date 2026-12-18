"""BOSS 牛人主动处理（Phase 2）真实 PostgreSQL 集成测试

覆盖（对应 docs/design/recruiting/boss-inbound-greeting-design.md §6.2/§6.3/§6.5）：
- boss_inbound_read legacy 路径成功：简历行 source='boss_inbound'、boss_target 四元组完整、
  boss_followup 同事务写入 inbound_at/inbound_invocation、识别费只扣一份
- boss_inbound_scan 已处理过滤：库中已有同四元组 boss_inbound 简历 → 名单剔除，
  按原顺序截取 limit；boss_target 绝不出现在返回给模型的结果里
- skipped 三种原因：不入库、不扣费
- 身份四元组缺失 / 与姓名、职位不符 → RESUME_PAYLOAD_INVALID，不扣费不入库

测试数据全部为虚构姓名与摘要。
"""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.local_tools.proxy_tool import BossInboundReadTool, BossInboundScanTool, LocalToolProxyTool
from src.services import recruiting_job_service, recruiting_resume_service as resume_service

pytestmark = pytest.mark.integration

_TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
JOB_ID = "3f9d2c1e-8a7b-4c6d-9e0f-1a2b3c4d5e6f"
ACCOUNT = "aa" * 32
AVATAR = "bb" * 32
INVOCATION_ID = "inv-inbound-test-1"


def _target(name, job="虚构主动职位"):
    return {"name": name, "job": job, "account": ACCOUNT, "avatar": AVATAR}


def _ref(name):
    return f"boss-inbound-v1:1730000000000:{uuid.uuid4().hex[:8]}"


def _read_payload(name, *, target=None, job="虚构主动职位"):
    payload = {
        "candidate_name": name,
        "name_source": "param",
        "job_name": job,
        "images": [{"base64": _TINY_PNG_BASE64, "name": "简历.png", "mime_type": "image/png"}],
        "inbound": {"initiated": "candidate", "replied": False},
    }
    if target is not None:
        payload["boss_target"] = target
    return payload


def _cli_success(data):
    return {"success": True, "code": None, "message": "执行成功", "effect": "none",
            "data": data, "invocation_id": INVOCATION_ID}


def _scan_result(items, job="虚构主动职位"):
    return {"selection": {"job": job, "label": "牛人发起"},
            "items": [{"name": name, "job": job, "time": "14:30", "unread": 1,
                       "candidate_ref": f"boss-inbound-v1:1730000000000:{uuid.uuid4().hex[:8]}",
                       "boss_target": _target(name, job)} for name in items]}


# ============== Fixture（沿用 test_recruiting_resume_tool 的结构） ==============


@pytest.fixture(scope="module", autouse=True)
def _ensure_tables():
    from src.db.database import get_db_connection
    from src.services.recruiting_job_service import init_recruiting_job_tables
    from src.services.recruiting_resume_service import init_recruiting_operator_tables

    with get_db_connection() as conn:
        init_recruiting_job_tables(conn)
        init_recruiting_operator_tables(conn)
        conn.commit()


@pytest.fixture
def temp_tenant_with_user():
    from src.db.database import get_db_connection
    from src.saas.db.tenant_db import TenantDB

    tenant_code = f"T{uuid.uuid4().hex[:6].upper()}"
    tenant = TenantDB.create(
        company_name=f"牛人主动测试租户-{tenant_code}",
        tenant_code=tenant_code,
        contact_name="测试联系人",
        contact_phone="13800000000",
    )
    if not tenant:
        pytest.skip("无法创建测试租户（DB 不可用）")
    tenant_id = tenant["tenant_id"]
    user_id = f"test_user_{uuid.uuid4().hex[:8]}"
    yield {"tenant_id": tenant_id, "user_id": user_id}

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM bs_recruiting_operator_resumes WHERE tenant_id = %s", (tenant_id,))
            cursor.execute("DELETE FROM bs_recruiting_operator_jobs WHERE tenant_id = %s", (tenant_id,))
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
def temp_storage_dir(tmp_path, monkeypatch):
    target = tmp_path / "recruiting"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "src.services.recruiting_resume_service.ensure_tenant_storage_dir",
        lambda tenant_id, scene: str(target),
    )
    return target


@pytest.fixture(autouse=True)
def _stub_vl(monkeypatch):
    """stub VL 评估层（切片单带、姓名门必过、82 分）；识别费默认 0，计费用例单独覆写"""
    from src.services import recruiting_match_service

    async def _fake_evaluate(bands, candidate_name, job_ctx=None, model_param=None):
        scored = job_ctx is not None
        return {
            "name_seen": candidate_name,
            "resume_summary": f"{candidate_name}：全栈工程师，5 年经验（VL stub）",
            "score": 82 if scored else None,
            "match_summary": "经验匹配" if scored else None,
            "key_info": {"education": "本科"},
            "model": "GLM-5.3-Flash",
            "usage": None,
        }

    monkeypatch.setattr("src.services.resume_vl_service.slice_stitched_image", lambda b64: ["BAND-STUB"])
    monkeypatch.setattr("src.services.resume_vl_service.evaluate_resume", _fake_evaluate)
    monkeypatch.setattr("src.local_tools.proxy_tool.resume_recognition_price", lambda: 0.0)

    class _StubMatchGateway:
        async def _chat(self, **kwargs):
            return {"content": json.dumps({"score": 82, "match_summary": "经验匹配",
                                           "key_info": {"education": "本科"}}, ensure_ascii=False),
                    "usage": None}

        chat = _chat
        chat_no_thinking = _chat

    monkeypatch.setattr(recruiting_match_service, "llm_gateway", _StubMatchGateway())


@pytest.fixture
def billed(monkeypatch):
    """识别费按份直记打桩：价格 1.0 + 调用计数（「只扣一份」断言用）"""
    counter = MagicMock()

    async def fake_bill(tenant_id, user_id, session_id, invocation_id, device_id=None):
        counter(tenant_id=tenant_id, invocation_id=invocation_id)

    monkeypatch.setattr("src.local_tools.proxy_tool.resume_recognition_price", lambda: 1.0)
    monkeypatch.setattr("src.local_tools.proxy_tool._bill_resume_recognition", fake_bill)
    return counter


def _call(coro):
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _count_resumes(tenant_id):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS total FROM bs_recruiting_operator_resumes WHERE tenant_id = %s",
                       (tenant_id,))
        return cursor.fetchone()["total"]


def _get_raw_resume(tenant_id, resume_id):
    """取原始行（不过 _row_to_resume 的 boss_followup 字段过滤）"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM bs_recruiting_operator_resumes WHERE id = %s AND tenant_id = %s",
                       (resume_id, tenant_id))
        row = cursor.fetchone()
        return dict(row) if row else None


# ============== boss_inbound_read legacy 路径 ==============


class TestInboundReadLegacy:
    def test_success_stores_inbound_source_target_and_followup(
        self, temp_tenant_with_user, temp_storage_dir, billed
    ):
        """成功入库：source='boss_inbound'、boss_target 四元组完整、boss_followup 同事务
        写入 inbound_at/inbound_invocation；识别费只扣一份；摘要带 source"""
        ctx = temp_tenant_with_user
        name = "刘草威"
        payload = _read_payload(name, target=_target(name))
        fake = _cli_success(payload)
        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundReadTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID, name=name, candidate_ref=_ref(name),
                _session_id=None,
            ))
        assert result["success"] is True
        assert result["data"]["source"] == "boss_inbound"
        assert result["data"]["candidate_name"] == name
        serialized = json.dumps(result, ensure_ascii=False)
        assert _TINY_PNG_BASE64 not in serialized and "boss_target" not in serialized

        record = _get_raw_resume(ctx["tenant_id"], result["data"]["resume_id"])
        assert record["source"] == "boss_inbound"
        assert record["boss_target"] == _target(name)
        followup = record["boss_followup"]
        assert followup["inbound_invocation"] == INVOCATION_ID
        assert followup["inbound_at"]  # 库时间已写入
        # 图片与摘要照常入库
        assert len(record["images"]) == 1
        assert record["resume_summary"].startswith(name)
        # 识别费只扣一份
        assert billed.call_count == 1
        assert billed.call_args.kwargs["invocation_id"] == INVOCATION_ID

    def test_skipped_never_stores_or_bills(self, temp_tenant_with_user, temp_storage_dir, billed):
        """三种 skipped：INBOUND_SKIPPED，不入库不扣费，data 不含 boss_target 与图片"""
        ctx = temp_tenant_with_user
        name = "张三丰"
        for skipped in ("not_inbound", "already_replied", "no_online_resume"):
            fake = _cli_success({"skipped": skipped, "boss_target": _target(name),
                                 "images": [{"base64": _TINY_PNG_BASE64}]})
            with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
                result = _call(BossInboundReadTool().execute(
                    _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                    job_id=JOB_ID, name=name, candidate_ref=_ref(name),
                ))
            assert result["success"] is False
            assert result["code"] == "INBOUND_SKIPPED"
            assert result["effect"] == "none"
            assert result["data"] == {"skipped": skipped}
            serialized = json.dumps(result, ensure_ascii=False)
            assert "boss_target" not in serialized and _TINY_PNG_BASE64 not in serialized
        assert _count_resumes(ctx["tenant_id"]) == 0
        assert billed.call_count == 0

    @pytest.mark.parametrize("target", [
        None,                                  # 缺四元组
        {"name": "别人", "job": "虚构主动职位", "account": ACCOUNT, "avatar": AVATAR},  # 姓名不符
        {"name": "王五", "job": "另一个职位", "account": ACCOUNT, "avatar": AVATAR},    # 职位不符
        {"name": "王五", "job": "虚构主动职位"},  # 缺摘要（非四元组）
    ])
    def test_bad_target_fails_before_fee_and_store(
        self, temp_tenant_with_user, temp_storage_dir, billed, target
    ):
        """boss_target 缺失或与姓名/职位不符 → RESUME_PAYLOAD_INVALID，扣费前拦截：不扣费不入库"""
        ctx = temp_tenant_with_user
        name = "王五"
        fake = _cli_success(_read_payload(name, target=target))
        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundReadTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID, name=name, candidate_ref=_ref(name),
            ))
        assert result["success"] is False
        assert result["code"] == "RESUME_PAYLOAD_INVALID"
        assert "boss_target" in result["message"]
        assert _count_resumes(ctx["tenant_id"]) == 0
        assert billed.call_count == 0
        assert not list(temp_storage_dir.iterdir())


# ============== boss_inbound_scan 已处理过滤（真实库查询） ==============


class TestInboundScanFilter:
    def _store_inbound_resume(self, ctx, name, job="虚构主动职位"):
        record = resume_service.create_resume_record(
            ctx["tenant_id"], ctx["user_id"],
            candidate_name=name, job_name=job, source="boss_inbound",
            boss_target=_target(name, job),
            images_base64=[{"data": _TINY_PNG_BASE64, "name": "简历.png", "mime_type": "image/png"}],
        )
        assert record["id"]
        return record

    def test_processed_target_filtered_and_limit_sliced(self, temp_tenant_with_user, temp_storage_dir):
        """库中已有同四元组 boss_inbound 简历 → 该牛人被过滤；按原顺序截取 limit；
        boss_target 不进模型上下文"""
        ctx = temp_tenant_with_user
        self._store_inbound_resume(ctx, "张三丰")
        fake = _cli_success(_scan_result(["张三丰", "刘草威", "王五"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID, limit=1,
            ))
        assert result["success"] is True
        assert result["data"]["total"] == 3
        assert result["data"]["processed"] == 1
        assert [p["name"] for p in result["data"]["pending"]] == ["刘草威"]
        assert result["data"]["pending"][0]["candidate_ref"].startswith("boss-inbound-v1:")
        serialized = json.dumps(result, ensure_ascii=False)
        assert "boss_target" not in serialized and ACCOUNT not in serialized

    def test_same_name_other_identity_not_filtered(self, temp_tenant_with_user, temp_storage_dir):
        """同名但头像/账号摘要不同 → 视为未处理（四元组必须全等）"""
        ctx = temp_tenant_with_user
        self._store_inbound_resume(ctx, "张三丰")
        other = {"name": "张三丰", "job": "虚构主动职位",
                 "account": "cc" * 32, "avatar": "dd" * 32}
        fake = _cli_success({"selection": {"job": "虚构主动职位", "label": "牛人发起"},
                             "items": [{"name": "张三丰", "job": "虚构主动职位", "unread": 1,
                                        "candidate_ref": "boss-inbound-v1:1730000000000:zz",
                                        "boss_target": other}]})

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID,
            ))
        assert result["data"]["processed"] == 0
        assert [p["name"] for p in result["data"]["pending"]] == ["张三丰"]

    def test_other_user_or_source_rows_not_filtering(self, temp_tenant_with_user, temp_storage_dir):
        """其他用户或 source='boss' 的同四元组行不参与已处理判定"""
        ctx = temp_tenant_with_user
        resume_service.create_resume_record(
            ctx["tenant_id"], "other_user",
            candidate_name="刘草威", job_name="虚构主动职位", source="boss_inbound",
            boss_target=_target("刘草威"),
            images_base64=[{"data": _TINY_PNG_BASE64, "name": "a.png", "mime_type": "image/png"}],
        )
        resume_service.create_resume_record(
            ctx["tenant_id"], ctx["user_id"],
            candidate_name="刘草威", job_name="虚构主动职位", source="boss",
            boss_target=_target("刘草威"),
            images_base64=[{"data": _TINY_PNG_BASE64, "name": "b.png", "mime_type": "image/png"}],
        )
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID,
            ))
        assert result["data"]["processed"] == 0
        assert [p["name"] for p in result["data"]["pending"]] == ["刘草威"]

    def test_reply_script_first_by_sort_order(self, temp_tenant_with_user, temp_storage_dir):
        """「主动应答」分类下按既有加载顺序（sort_order, created_at）取第一条话术原文随扫描返回"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构主动职位")
        recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                             title="第二条", content="第二条内容", sort_order=1)
        recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                             title="第一条", content="第一条内容", sort_order=0)
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=job["id"], limit=5,
            ))
        assert result["success"] is True
        assert result["data"]["reply_script"] == {"title": "第一条", "content": "第一条内容"}
        assert "boss_target" not in json.dumps(result, ensure_ascii=False)

    def test_reply_script_null_without_script(self, temp_tenant_with_user, temp_storage_dir):
        """职位没有配置「主动应答」话术 → reply_script 为 null"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构无话术职位")
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=job["id"],
            ))
        assert result["success"] is True
        assert result["data"]["reply_script"] is None

    def test_reply_script_tenant_isolated(self, temp_tenant_with_user, temp_storage_dir):
        """另一个租户用同一 job_id 查不到话术 → reply_script 为 null（租户隔离）"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构主动职位")
        recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                             title="第一条", content="第一条内容", sort_order=0)
        from src.db.database import get_db_connection
        from src.saas.db.tenant_db import TenantDB
        other_code = f"T{uuid.uuid4().hex[:6].upper()}"
        other = TenantDB.create(company_name=f"扫描话术隔离-{other_code}", tenant_code=other_code,
                                contact_name="测试", contact_phone="13800000000")
        assert other, "无法创建第二测试租户"
        other_tenant = other["tenant_id"]
        try:
            fake = _cli_success(_scan_result(["刘草威"]))

            async def fake_execute(self, **kwargs):
                return fake

            with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
                result = _call(BossInboundScanTool().execute(
                    _trusted_tenant_id=other_tenant, _trusted_user_id=ctx["user_id"],
                    job_id=job["id"],
                ))
            assert result["success"] is True
            assert result["data"]["reply_script"] is None
        finally:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM bs_recruiting_operator_resumes WHERE tenant_id = %s", (other_tenant,))
                conn.commit()
            TenantDB.delete(other_tenant)
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (other_tenant,))
                conn.commit()

    def test_cli_failure_passthrough(self, temp_tenant_with_user):
        """CLI 失败：code/message 透传，data 不含 items 原文"""
        ctx = temp_tenant_with_user
        fake = {"success": False, "code": "UI_CHANGED", "message": "职位下拉未找到",
                "effect": "none", "data": {"items": [{"boss_target": _target("刘草威")}]},
                "invocation_id": "inv-f"}

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID,
            ))
        assert result["success"] is False and result["code"] == "UI_CHANGED"
        assert result["data"] is None
