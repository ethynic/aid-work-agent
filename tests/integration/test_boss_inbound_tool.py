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

import hashlib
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


@pytest.fixture
def vl_counter(monkeypatch):
    """给 _stub_vl 的 VL 评估再包一层计数（「第二次不再识别」断言用）"""
    from src.services import resume_vl_service

    counter = MagicMock()
    current = resume_vl_service.evaluate_resume

    async def counting(*args, **kwargs):
        counter()
        return await current(*args, **kwargs)

    monkeypatch.setattr(resume_vl_service, "evaluate_resume", counting)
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
        expected_token = hashlib.sha256(
            f"{str(uuid.UUID(job['id']))}\n第一条内容".encode("utf-8")).hexdigest()
        assert result["success"] is True
        assert result["data"]["reply_script"] == {"title": "第一条", "content": "第一条内容",
                                                  "token": expected_token, "source": "job"}
        assert "boss_target" not in json.dumps(result, ensure_ascii=False)

    def test_reply_script_token_tracks_content_change(self, temp_tenant_with_user, temp_storage_dir):
        """reply_script.token = sha256(规范 job_id + '\n' + strip 正文)：正文编辑后 token 变化；
        换序后第一条换人 token 同步变化；正文两端空白按 strip 后口径参与指纹"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构主动职位")
        created = recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                                       title="第一条", content="  第一条内容  ", sort_order=0)
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        def scan_reply_script():
            with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
                return _call(BossInboundScanTool().execute(
                    _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                    job_id=job["id"],
                ))["data"]["reply_script"]

        script = scan_reply_script()
        expected = hashlib.sha256(f"{str(uuid.UUID(job['id']))}\n第一条内容".encode("utf-8")).hexdigest()
        assert script["content"] == "第一条内容" and script["token"] == expected
        # 同事在职位管理编辑正文 → token 变化
        recruiting_job_service.update_script(ctx["tenant_id"], created["id"], content="改后的正文")
        changed = scan_reply_script()
        assert changed["content"] == "改后的正文" and changed["token"] != expected
        # 换序：另一条升为排序第一条 → token 是新第一条的指纹
        other = recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                                     title="新第一条", content="新正文", sort_order=0)
        recruiting_job_service.update_script(ctx["tenant_id"], created["id"], sort_order=1)
        swapped = scan_reply_script()
        swapped_expected = hashlib.sha256(
            f"{str(uuid.UUID(job['id']))}\n新正文".encode("utf-8")).hexdigest()
        assert swapped["title"] == "新第一条" and swapped["token"] == swapped_expected != expected
        assert swapped["token"] != changed["token"]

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

    def test_reply_script_content_used_when_job_unconfigured(
        self, temp_tenant_with_user, temp_storage_dir
    ):
        """2026-12-24 无人值守调整：职位未配置话术且传 reply_script_content →
        reply_script 为用户话术（title=None、正文去首尾空白、token、source=user）"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构无话术职位")
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=job["id"], reply_script_content=" 您好，方便聊聊吗 ",
            ))
        assert result["success"] is True
        expected_token = hashlib.sha256(
            f"{str(uuid.UUID(job['id']))}\n您好，方便聊聊吗".encode("utf-8")).hexdigest()
        assert result["data"]["reply_script"] == {
            "title": None, "content": "您好，方便聊聊吗",
            "token": expected_token, "source": "user"}

    def test_reply_script_content_ignored_when_job_configured(
        self, temp_tenant_with_user, temp_storage_dir
    ):
        """职位已配置话术：忽略 reply_script_content，reply_script 照旧并标 source=job"""
        ctx = temp_tenant_with_user
        job = recruiting_job_service.create_job(ctx["tenant_id"], job_name="虚构主动职位")
        recruiting_job_service.create_script(ctx["tenant_id"], job["id"], category="主动应答",
                                             title="第一条", content="第一条内容", sort_order=0)
        fake = _cli_success(_scan_result(["刘草威"]))

        async def fake_execute(self, **kwargs):
            return fake

        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            result = _call(BossInboundScanTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=job["id"], reply_script_content="用户自己写的话术",
            ))
        assert result["success"] is True
        expected_token = hashlib.sha256(
            f"{str(uuid.UUID(job['id']))}\n第一条内容".encode("utf-8")).hexdigest()
        assert result["data"]["reply_script"] == {"title": "第一条", "content": "第一条内容",
                                                  "token": expected_token, "source": "job"}

    def test_reply_script_content_blank_rejected_before_dispatch(
        self, temp_tenant_with_user, temp_storage_dir
    ):
        """reply_script_content 纯空白 → 派发前拒绝（INVALID_ARGS）：基类 execute 在设备闸门
        与 CLI 派发之前做入参校验（不打任何桩，校验失败先于一切设备/数据库访问）"""
        ctx = temp_tenant_with_user
        result = _call(BossInboundScanTool().execute(
            _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
            job_id=JOB_ID, reply_script_content="  ",
        ))
        assert result["success"] is False
        assert result["code"] == "INVALID_ARGS"
        assert "reply_script_content" in result["message"]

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


# ============== 旧名单查重（评审修复问题 3：同一牛人不得重复入库、重复扣识别费） ==============


class TestInboundReadDedup:
    def _read(self, ctx, name):
        # 每次读取用独立 invocation id（真实链路每次调用各一个 invocation）：
        # 查重排除的是「本次 invocation」自己的行，两次读取互不排除
        self._seq = getattr(self, "_seq", 0) + 1
        fake = {**_cli_success(_read_payload(name, target=_target(name))),
                "invocation_id": f"inv-dedup-{self._seq}"}
        with patch.object(LocalToolProxyTool, "execute", new=AsyncMock(return_value=fake)):
            return _call(BossInboundReadTool().execute(
                _trusted_tenant_id=ctx["tenant_id"], _trusted_user_id=ctx["user_id"],
                job_id=JOB_ID, name=name, candidate_ref=_ref(name), _session_id=None,
            ))

    def test_second_read_of_same_target_skips_vl_fee_and_store(
        self, temp_tenant_with_user, temp_storage_dir, billed, vl_counter
    ):
        """同一四元组第二次 read（另一 invocation）：VL 不再调用、识别费只记一次、库里只有一行、
        返回同一 resume_id 且 already_stored=True"""
        ctx = temp_tenant_with_user
        name = "周重复"
        first = self._read(ctx, name)
        assert first["success"] is True
        assert billed.call_count == 1 and vl_counter.call_count == 1
        second = self._read(ctx, name)
        assert second["success"] is True, second.get("message")
        assert second["data"]["already_stored"] is True
        assert second["data"]["resume_id"] == first["data"]["resume_id"]
        assert second["data"]["candidate_name"] == name
        assert vl_counter.call_count == 1, "第二次读取不得再进 VL 识别"
        assert billed.call_count == 1, "识别费只记一次"
        assert _count_resumes(ctx["tenant_id"]) == 1

    def test_retry_after_first_vl_failure_stores_normally(
        self, temp_tenant_with_user, temp_storage_dir, billed, monkeypatch
    ):
        """首次识别失败未入库 → 查不到行，重试照常识别、计费、入库（可重试）"""
        from src.services import resume_vl_service

        ctx = temp_tenant_with_user
        name = "吴失败"
        calls = {"n": 0}

        async def flaky(bands, candidate_name, job_ctx=None, model_param=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise resume_vl_service.ResumeVLError("首次识别失败（测试注入）")
            return {
                "name_seen": candidate_name,
                "resume_summary": f"{candidate_name}：后端工程师（VL stub）",
                "score": 82, "match_summary": "经验匹配",
                "key_info": {"education": "本科"}, "model": "GLM-5.3-Flash", "usage": None,
            }

        monkeypatch.setattr(resume_vl_service, "evaluate_resume", flaky)
        first = self._read(ctx, name)
        assert first["success"] is False and first["code"] == "RESUME_VL_FAILED"
        assert calls["n"] == 1 and billed.call_count == 0
        assert _count_resumes(ctx["tenant_id"]) == 0
        second = self._read(ctx, name)
        assert second["success"] is True
        assert calls["n"] == 2 and billed.call_count == 1
        assert _count_resumes(ctx["tenant_id"]) == 1
        assert "already_stored" not in second["data"]

    def test_concurrent_store_during_vl_not_rebilled_or_restored(
        self, temp_tenant_with_user, temp_storage_dir, billed, monkeypatch
    ):
        """VL 期间另一调用已入库同一四元组 → 计费前复查命中：不再扣费、不再入库、返回既有简历"""
        from src.services import resume_vl_service

        ctx = temp_tenant_with_user
        name = "郑并发"
        other_target = _target(name)

        async def racer(bands, candidate_name, job_ctx=None, model_param=None):
            resume_service.create_resume_record(
                ctx["tenant_id"], ctx["user_id"], candidate_name=name, job_name="虚构主动职位",
                source="boss_inbound", boss_target=other_target,
                boss_followup={"inbound_invocation": "other-invocation"},
                images_base64=[{"data": _TINY_PNG_BASE64, "name": "r.png", "mime_type": "image/png"}],
            )
            return {
                "name_seen": candidate_name, "resume_summary": f"{candidate_name}：测试（VL stub）",
                "score": 82, "match_summary": "经验匹配",
                "key_info": {"education": "本科"}, "model": "GLM-5.3-Flash", "usage": None,
            }

        monkeypatch.setattr(resume_vl_service, "evaluate_resume", racer)
        result = self._read(ctx, name)
        assert result["success"] is True, result.get("message")
        assert result["data"]["already_stored"] is True
        stored = _get_raw_resume(ctx["tenant_id"], result["data"]["resume_id"])
        assert stored is not None and stored["boss_followup"]["inbound_invocation"] == "other-invocation"
        assert billed.call_count == 0, "既有行已入库：本次不得再扣识别费"
        assert _count_resumes(ctx["tenant_id"]) == 1


# ============== durable 同一 invocation 重入（评审修复问题 3：恢复语义） ==============


class _PhaseMemoryOwner:
    """最小 durable 阶段语义：阶段事实存内存，commit 的 writer 打真实库。

    与 Runner 的 LocalPhaseRepository 同一口径——已保存的阶段直接复用其结果，
    不再执行 writer（fee 不重复扣、insert 不重复插），请求按 intent 逐键核验。
    """

    def __init__(self, tenant_id, user_id, session_id):
        self.phases = {}
        self.row = {"tenant_id": tenant_id, "user_id": user_id, "session_id": session_id}

    async def saved_domain(self, branch, ordinal):
        return self.phases.get((branch, ordinal))

    async def complete_phase(self, branch, ordinal, intent, result):
        self.phases[(branch, ordinal)] = {"request": intent, "phase": "completed", "result": result}
        return result

    async def model_phase(self, branch, ordinal, intent, invoke, purpose=None):
        return await invoke()

    async def commit_domain(self, branch, ordinal, intent, writer):
        saved = self.phases.get((branch, ordinal))
        if saved is not None:
            return saved["result"]
        from src.db.database import get_db_connection

        with get_db_connection() as conn:
            result = writer(conn.cursor(), self.row, intent)
            conn.commit()
        self.phases[(branch, ordinal)] = {"request": intent, "phase": "completed", "result": result}
        return result


def _fees_of(tenant_id):
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT model, credit_cost FROM client_usage_logs WHERE tenant_id=%s "
                       "AND model='boss_resume_recognition'", (tenant_id,))
        return [{"model": r["model"], "credit_cost": float(r["credit_cost"])} for r in cursor.fetchall()]


class TestProcessItemSameInvocationReentry:
    @pytest.fixture(autouse=True)
    def _stub_durable_vl(self, monkeypatch):
        """durable 链路的 evaluate_resume 带 model_call 形参（经 owner.model_phase 计费路由）；
        本用例只钉阶段语义，VL 桩直接给 82 分。"""
        from src.services import resume_vl_service

        async def fake_evaluate(bands, candidate_name, job_ctx=None, model_param=None, model_call=None):
            return {
                "name_seen": candidate_name,
                "resume_summary": f"{candidate_name}：全栈工程师（VL stub）",
                "score": 82, "match_summary": "经验匹配",
                "key_info": {"education": "本科"}, "model": "GLM-5.3-Flash", "usage": None,
            }

        monkeypatch.setattr(resume_vl_service, "evaluate_resume", fake_evaluate)

    def _run(self, owner, ctx, name, invocation_id="inv-reentry"):
        from src.local_tools.resume_flow import process_item
        return _call(process_item(
            owner, tenant_id=ctx["tenant_id"], execution_id="exec-reentry", tool_call_id="call-reentry",
            invocation_id=invocation_id, device_id="dev-reentry", item_ordinal=0,
            payload=_read_payload(name, target=_target(name)), source="boss_inbound",
            user_id=ctx["user_id"]))

    def test_same_invocation_reentry_replays_saved_phases_and_completes_match(
        self, temp_tenant_with_user, temp_storage_dir, monkeypatch
    ):
        """同一 invocation 跑完 process_item 后重入：查重排除本次 invocation，不得把自己
        刚入库的行当成重复提前返回；已保存的 policy/evaluation/fee/insert 复用（识别费
        只记一次、库中一行），match 补齐完成。覆盖「insert 已提交、match 未提交」状态
        （去掉 match 阶段事实后重入）。"""
        monkeypatch.setattr("src.local_tools.pricing.resume_recognition_price", lambda: 1.0)
        ctx = temp_tenant_with_user
        name = "孙重入"
        owner = _PhaseMemoryOwner(ctx["tenant_id"], ctx["user_id"], "session-reentry")
        first = self._run(owner, ctx, name)
        assert first["success"] is True, first.get("message")
        assert "already_stored" not in first["data"]
        resume_id = first["data"]["resume_id"]
        assert len(_fees_of(ctx["tenant_id"])) == 1
        # 完整跑完后用同一 invocation 再跑一次：阶段全部复用，结果一致
        second = self._run(owner, ctx, name)
        assert second["success"] is True and second["data"]["resume_id"] == resume_id
        assert second["data"]["match_score"] == first["data"]["match_score"]
        assert len(_fees_of(ctx["tenant_id"])) == 1, "同一 invocation 重入不得重复扣识别费"
        assert _count_resumes(ctx["tenant_id"]) == 1
        # insert 已提交、match 未提交：去掉 match 阶段事实后重入 → match 补齐
        del owner.phases[("resume.match", 0)]
        third = self._run(owner, ctx, name)
        assert third["success"] is True and third["data"]["resume_id"] == resume_id
        assert third["data"]["match_score"] == 82
        assert _count_resumes(ctx["tenant_id"]) == 1
        assert len(_fees_of(ctx["tenant_id"])) == 1

    def test_reentry_with_other_invocation_returns_already_stored(
        self, temp_tenant_with_user, temp_storage_dir, monkeypatch
    ):
        """另一 invocation 重入同一四元组（跨调用重复）→ 查重命中 already_stored，
        不再走 fee/insert/match 阶段"""
        monkeypatch.setattr("src.local_tools.pricing.resume_recognition_price", lambda: 1.0)
        ctx = temp_tenant_with_user
        name = "周跨调用"
        owner = _PhaseMemoryOwner(ctx["tenant_id"], ctx["user_id"], "session-reentry")
        first = self._run(owner, ctx, name, invocation_id="inv-cross-1")
        assert first["success"] is True
        second = self._run(owner, ctx, name, invocation_id="inv-cross-2")
        assert second["success"] is True and second["data"]["already_stored"] is True
        assert second["data"]["resume_id"] == first["data"]["resume_id"]
        assert len(_fees_of(ctx["tenant_id"])) == 1
        assert _count_resumes(ctx["tenant_id"]) == 1
