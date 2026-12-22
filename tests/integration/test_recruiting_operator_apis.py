"""
招聘操作智能体简历库 API 集成测试

覆盖 /api/recruiting-operator 简历 CRUD：
- 创建：file_id 引用路 / base64 直传路（落盘到临时目录）/ 参数校验（mime/source/fetched_at）
- 列表：分页 / keyword/job_name/status/fetched_at 区间筛选 / 轻量不含 ocr_text / 职位下拉
- 详情：含 ocr_text、images、candidate_info
- 更新：状态流转 + 非法状态 400 / remark 等字段
- job_id 硬关联：create 带合法/他租户 job_id / list job_id 筛选 / update job_id 三态
- 删除
- 租户隔离：另一租户不可见 / 不可改删

测试策略（同 test_video_agent_apis.py）：
- 使用真实 PostgreSQL，创建临时租户隔离测试数据
- mock get_current_tenant_id / get_current_user
- base64 落盘目录 monkeypatch 到 tmp_path，避免污染仓库 storage/
- 测试正常路径 + 异常路径（404 / 400）
"""

import base64
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import psycopg2.extras
import pytest

pytestmark = pytest.mark.integration


# 1x1 透明 PNG，用于 base64 直传路测试
_TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# ============== Fixture ==============

@pytest.fixture(scope="module", autouse=True)
def _ensure_tables():
    """模块级幂等建表（测试库可能未跑过服务启动初始化；jobs 先建——resumes.job_id 外键引用 jobs 表；
    时间线两表按账号可见用例直接插沟通/邀约记录，须在 resumes 之后建）"""
    from src.db.database import get_db_connection
    from src.services.recruiting_job_service import init_recruiting_job_tables
    from src.api.recruiting_operator import init_recruiting_operator_tables
    from src.services.recruiting_resume_timeline_service import init_recruiting_timeline_tables

    with get_db_connection() as conn:
        init_recruiting_job_tables(conn)
        init_recruiting_operator_tables(conn)
        init_recruiting_timeline_tables(conn)
        conn.commit()


@pytest.fixture
def temp_tenant_with_user():
    """创建临时租户 + 测试用户，测试后清理"""
    from src.saas.db.tenant_db import TenantDB
    from src.db.database import get_db_connection

    tenant_code = f"T{uuid.uuid4().hex[:6].upper()}"
    tenant = TenantDB.create(
        company_name=f"招聘智能体测试租户-{tenant_code}",
        tenant_code=tenant_code,
        contact_name="测试联系人",
        contact_phone="13800000000",
    )
    if not tenant:
        pytest.skip("无法创建测试租户（DB 不可用）")
    tenant_id = tenant["tenant_id"]
    user_id = f"test_user_{uuid.uuid4().hex[:8]}"
    yield {"tenant_id": tenant_id, "user_id": user_id}

    # 清理：删测试业务数据（含职位/话术——re-evaluate 测试会建职位）+ 删租户
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM bs_recruiting_operator_resumes WHERE tenant_id = %s",
                (tenant_id,),
            )
            cursor.execute(
                "DELETE FROM bs_recruiting_operator_job_scripts WHERE tenant_id = %s",
                (tenant_id,),
            )
            cursor.execute(
                "DELETE FROM bs_recruiting_operator_jobs WHERE tenant_id = %s",
                (tenant_id,),
            )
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
    """把 base64 落盘目录指向临时目录，避免污染仓库 storage/"""
    target = tmp_path / "recruiting"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "src.services.recruiting_resume_service.ensure_tenant_storage_dir",
        lambda tenant_id, scene: str(target),
    )
    return target


def _mock_tenant_ctx(tenant_id: str):
    """mock get_current_tenant_id 返回指定租户"""
    return patch("src.api.recruiting_operator.get_current_tenant_id", return_value=tenant_id)


def _mock_user(user_id: str):
    """mock get_current_user（端点直接函数调用时 request=None，必须 mock）"""
    return patch(
        "src.api.recruiting_operator.get_current_user",
        return_value={"user_id": user_id, "role": "tenant_admin"},
    )


def _unpack(response):
    """把 JSONResponse 解包为 dict；普通 dict 直接返回"""
    import json
    from fastapi.responses import JSONResponse

    if isinstance(response, JSONResponse):
        return json.loads(response.body)
    return response


def _call(coro):
    """同步驱动 async 端点函数。

    用独立的新 event loop 跑完即关闭，不用 asyncio.run()：
    asyncio.run 会在退出时 set_event_loop(None) 并置 _set_called，导致同进程内
    后续模块（如 test_video_agent_apis.py 的 asyncio.get_event_loop() 旧模式）
    抛 "There is no current event loop"，造成跨文件测试状态污染。
    """
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _insert_resume(
    tenant_id: str,
    user_id: str,
    candidate_name: str = "张三",
    job_name: str = "Python 后端工程师",
    status: str = "new",
    fetched_at=None,
    ocr_text: str = "OCR 全文测试内容",
    images=None,
) -> int:
    """插入测试简历记录，返回 id"""
    from src.db.database import get_db_connection

    if images is None:
        images = []
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO bs_recruiting_operator_resumes
                (tenant_id, user_id, candidate_name, job_name, candidate_info, images,
                 ocr_text, source, status, fetched_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'boss', %s, %s)
            RETURNING id
            """,
            (
                tenant_id, user_id, candidate_name, job_name,
                psycopg2.extras.Json({"学历": "本科", "工作年限": "5 年"}),
                psycopg2.extras.Json(images),
                ocr_text, status,
                fetched_at or datetime.now(),
            ),
        )
        row = cursor.fetchone()
        conn.commit()
        return row["id"]


# ============== 1. 创建 API ==============

class TestCreateResumeAPI:
    """POST /resumes 测试"""

    def test_create_resume_with_file_id_images(self, temp_tenant_with_user):
        """创建简历：file_id 引用路（前端先调 /api/upload）"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        file_id = f"file_{uuid.uuid4().hex[:12]}"
        req = recruiting_operator.CreateResumeRequest(
            candidate_name="李四",
            job_name="前端工程师",
            candidate_info={"学历": "硕士", "城市": "杭州"},
            ocr_text="工作经历：...",
            images=[recruiting_operator.ResumeImageRef(file_id=file_id, name="简历截图1.png")],
            source="boss",
            fetched_at="2026-08-16T10:00:00",
            remark="CLI 采集",
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is True
        data = response["data"]
        assert data["candidate_name"] == "李四"
        assert data["job_name"] == "前端工程师"
        assert data["status"] == "new"
        assert data["source"] == "boss"
        assert data["user_id"] == ctx["user_id"]
        assert data["candidate_info"]["学历"] == "硕士"
        assert data["images"] == [{"file_id": file_id, "name": "简历截图1.png"}]
        # fetched_at 按 ISO 解析入库
        assert str(data["fetched_at"]).startswith("2026-08-16")

    def test_create_resume_with_base64_images(self, temp_tenant_with_user, temp_storage_dir):
        """创建简历：base64 直传路，落盘到（mock 的）租户 recruiting 目录并转 file_id"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(
            candidate_name="王五",
            job_name="测试工程师",
            images_base64=[
                recruiting_operator.ResumeImageBase64(
                    data=_TINY_PNG_BASE64, name="简历.png", mime_type="image/png"
                ),
            ],
            source="manual",
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is True
        images = response["data"]["images"]
        assert len(images) == 1
        file_id = images[0]["file_id"]
        assert file_id.startswith("file_")
        # 文件已按 file_{uuid12}.png 落盘，stem 与 file_id 对齐（/api/files 兜底扫描契约）
        saved = list(temp_storage_dir.glob(f"{file_id}.*"))
        assert len(saved) == 1
        assert saved[0].suffix == ".png"
        assert base64.b64decode(_TINY_PNG_BASE64) == saved[0].read_bytes()

    def test_create_resume_base64_with_data_url_prefix(self, temp_tenant_with_user, temp_storage_dir):
        """base64 兼容 data:image/png;base64, 前缀写法"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(
            candidate_name="赵六",
            images_base64=[
                recruiting_operator.ResumeImageBase64(
                    data=f"data:image/png;base64,{_TINY_PNG_BASE64}",
                    mime_type="image/png",
                ),
            ],
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is True
        assert len(response["data"]["images"]) == 1

    def test_create_resume_rejects_non_image_mime(self, temp_tenant_with_user, temp_storage_dir):
        """base64 直传 mime_type 非 image/* 返回 400"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(
            candidate_name="钱七",
            images_base64=[
                recruiting_operator.ResumeImageBase64(
                    data=base64.b64encode(b"hello").decode(), mime_type="text/plain"
                ),
            ],
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is False
        # 未落盘任何文件
        assert not list(temp_storage_dir.iterdir())

    def test_create_resume_rejects_unsupported_image_mime(self, temp_tenant_with_user, temp_storage_dir):
        """base64 直传白名单外的图片类型（webp/bmp/svg）返回 400，不落盘"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(
            candidate_name="赵八",
            images_base64=[
                recruiting_operator.ResumeImageBase64(
                    data=base64.b64encode(b"fake-webp").decode(), mime_type="image/webp"
                ),
            ],
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is False
        assert not list(temp_storage_dir.iterdir())

    def test_create_resume_invalid_source_returns_400(self, temp_tenant_with_user):
        """source 非法返回 400"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(candidate_name="孙八", source="unknown")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is False

    def test_create_resume_invalid_fetched_at_returns_400(self, temp_tenant_with_user):
        """fetched_at 非 ISO 格式返回 400"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.CreateResumeRequest(candidate_name="周九", fetched_at="not-a-date")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is False

    def test_create_resume_missing_tenant_returns_400(self):
        """无租户 ID 返回 400"""
        from src.api import recruiting_operator

        req = recruiting_operator.CreateResumeRequest(candidate_name="吴十")
        with patch("src.api.recruiting_operator.get_current_tenant_id", return_value=None):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is False
        assert response["error"] == "租户 ID 缺失"


# ============== 2. 列表 API ==============

class TestListResumesAPI:
    """GET /resumes 测试"""

    def test_list_returns_paginated_items_without_ocr_text(self, temp_tenant_with_user):
        """列表分页返回，轻量不含 ocr_text"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        for i in range(3):
            _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name=f"候选人{i}")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=2, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))

        assert response["success"] is True
        assert response["data"]["total"] == 3
        assert response["data"]["page"] == 1
        assert response["data"]["page_size"] == 2
        items = response["data"]["items"]
        assert len(items) == 2
        # 轻量列表不含 ocr_text 全文
        assert all("ocr_text" not in it for it in items)
        assert all(it["tenant_id"] == ctx["tenant_id"] for it in items)

    def test_list_filter_by_keyword(self, temp_tenant_with_user):
        """keyword 按候选人姓名模糊搜索（ILIKE）"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="张小明")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="李大明")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword="小明", job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))

        assert response["success"] is True
        items = response["data"]["items"]
        assert len(items) == 1
        assert items[0]["candidate_name"] == "张小明"

    def test_list_keyword_special_chars_are_literal(self, temp_tenant_with_user):
        """keyword 里的 %/_/\\ 按字面匹配（转义），尾随反斜杠不再触发 ILIKE 报错"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="王%五")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="张小明")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            # % 是字面字符：只命中名字里真的含 % 的记录
            response_pct = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword="%", job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))
            # 尾随反斜杠：正常返回空结果而不是 500（ILIKE 报错）
            response_bs = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword="小\\", job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))

        assert response_pct["success"] is True
        assert [i["candidate_name"] for i in response_pct["data"]["items"]] == ["王%五"]
        assert response_bs["success"] is True
        assert response_bs["data"]["items"] == []

    def test_list_filter_by_job_and_status(self, temp_tenant_with_user):
        """job_name + status 组合筛选"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="A", job_name="后端", status="new")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="B", job_name="后端", status="shortlisted")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="C", job_name="前端", status="new")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name="后端", job_id=None,
                status="shortlisted", fetched_at_from=None, fetched_at_to=None,
            )))

        assert response["success"] is True
        items = response["data"]["items"]
        assert len(items) == 1
        assert items[0]["candidate_name"] == "B"

    def test_list_filter_by_fetched_at_range(self, temp_tenant_with_user):
        """fetched_at_from/to 日期区间筛选（YYYY-MM-DD）"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        base = datetime(2026, 8, 10, 12, 0, 0)
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="早", fetched_at=base - timedelta(days=5))
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="中", fetched_at=base)
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="晚", fetched_at=base + timedelta(days=5))

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from="2026-08-09", fetched_at_to="2026-08-11",
            )))

        assert response["success"] is True
        items = response["data"]["items"]
        assert [it["candidate_name"] for it in items] == ["中"]

    def test_list_invalid_date_returns_400(self, temp_tenant_with_user):
        """日期格式非法返回 400"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from="bad-date", fetched_at_to=None,
            )))

        assert response["success"] is False

    def test_list_jobs_distinct(self, temp_tenant_with_user):
        """GET /resumes/jobs 返回 distinct 职位列表"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="A", job_name="后端")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="B", job_name="后端")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="C", job_name="前端")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resume_jobs(request=None)))

        assert response["success"] is True
        assert response["data"]["jobs"] == ["前端", "后端"]


# ============== 3. 详情 / 更新 / 删除 API ==============

class TestResumeDetailPatchDeleteAPI:
    """GET/PATCH/DELETE /resumes/{id} 测试"""

    def test_get_resume_detail_includes_ocr_and_images(self, temp_tenant_with_user):
        """详情含 ocr_text、images、candidate_info"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        file_id = f"file_{uuid.uuid4().hex[:12]}"
        resume_id = _insert_resume(
            ctx["tenant_id"], ctx["user_id"],
            images=[{"file_id": file_id, "name": "简历截图.png"}],
        )

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.get_resume(resume_id, request=None)))

        assert response["success"] is True
        data = response["data"]
        assert data["id"] == resume_id
        assert data["ocr_text"] == "OCR 全文测试内容"
        assert data["images"] == [{"file_id": file_id, "name": "简历截图.png"}]
        assert data["candidate_info"]["学历"] == "本科"

    def test_get_resume_not_found_returns_404(self, temp_tenant_with_user):
        """详情查不存在 id 返回 404"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.get_resume(99999999, request=None)))

        assert response["success"] is False
        assert response["error"] == "简历不存在"

    def test_patch_status_flow(self, temp_tenant_with_user):
        """PATCH 状态流转 new -> viewed -> shortlisted，updated_at 刷新"""
        from src.api import recruiting_operator
        from src.db.database import get_db_connection

        ctx = temp_tenant_with_user
        resume_id = _insert_resume(ctx["tenant_id"], ctx["user_id"], status="new")

        for next_status in ("viewed", "shortlisted"):
            req = recruiting_operator.UpdateResumeRequest(status=next_status)
            with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
                response = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))
            assert response["success"] is True
            assert response["data"]["status"] == next_status

        # DB 校验 + updated_at 已刷新
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status, updated_at FROM bs_recruiting_operator_resumes WHERE id = %s",
                (resume_id,),
            )
            row = cursor.fetchone()
            assert row["status"] == "shortlisted"
            assert row["updated_at"] is not None

    def test_patch_invalid_status_returns_400(self, temp_tenant_with_user):
        """PATCH 非法状态返回 400"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        resume_id = _insert_resume(ctx["tenant_id"], ctx["user_id"])

        req = recruiting_operator.UpdateResumeRequest(status="hired")
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))

        assert response["success"] is False

    def test_patch_remark_and_fields(self, temp_tenant_with_user):
        """PATCH remark / job_name / candidate_name / candidate_info（仅传的字段）"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        resume_id = _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="旧名")

        req = recruiting_operator.UpdateResumeRequest(
            remark="技术面表现不错",
            job_name="资深后端",
            candidate_name="新名",
            candidate_info={"期望薪资": "30k"},
        )
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))

        assert response["success"] is True
        data = response["data"]
        assert data["remark"] == "技术面表现不错"
        assert data["job_name"] == "资深后端"
        assert data["candidate_name"] == "新名"
        assert data["candidate_info"] == {"期望薪资": "30k"}

    def test_patch_not_found_returns_404(self, temp_tenant_with_user):
        """PATCH 不存在 id 返回 404"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        req = recruiting_operator.UpdateResumeRequest(status="viewed")
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.update_resume(99999999, req, request=None)))

        assert response["success"] is False
        assert response["error"] == "简历不存在"

    def test_delete_resume_success(self, temp_tenant_with_user):
        """DELETE 删除简历成功"""
        from src.api import recruiting_operator
        from src.db.database import get_db_connection

        ctx = temp_tenant_with_user
        resume_id = _insert_resume(ctx["tenant_id"], ctx["user_id"])

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.delete_resume(resume_id, request=None)))

        assert response["success"] is True
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM bs_recruiting_operator_resumes WHERE id = %s",
                (resume_id,),
            )
            assert cursor.fetchone() is None

    def test_delete_resume_not_found_returns_404(self, temp_tenant_with_user):
        """DELETE 不存在 id 返回 404"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.delete_resume(99999999, request=None)))

        assert response["success"] is False
        assert response["error"] == "简历不存在"


# ============== job_id 硬关联测试 ==============

class TestJobIdLinkageAPI:
    """简历 job_id 硬关联：create 带合法/他租户 job_id / list job_id 筛选 / update job_id 三态"""

    def test_create_resume_with_job_id_links_and_backfills_name(self, temp_tenant_with_user):
        """create 带 job_id：校验属本租户后硬关联，并回填 canonical job_name"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        job = recruiting_operator.job_service.create_job(ctx["tenant_id"], job_name="关联测试职位")
        req = recruiting_operator.CreateResumeRequest(candidate_name="关联甲", job_id=job["id"])

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

        assert response["success"] is True
        data = response["data"]
        assert data["job_id"] == job["id"]
        assert data["job_name"] == "关联测试职位"

    def test_create_resume_with_cross_tenant_job_id_returns_400(self, temp_tenant_with_user):
        """create 带他租户 job_id → 400（绝不静默降级为未关联）"""
        from src.api import recruiting_operator
        from src.saas.db.tenant_db import TenantDB
        from src.db.database import get_db_connection

        ctx_a = temp_tenant_with_user
        tenant_code_b = f"T{uuid.uuid4().hex[:6].upper()}"
        tenant_b = TenantDB.create(
            company_name=f"关联测试租户B-{tenant_code_b}",
            tenant_code=tenant_code_b,
            contact_name="测试B",
            contact_phone="13800000001",
        )
        if not tenant_b:
            pytest.skip("无法创建测试租户B")
        tenant_id_b = tenant_b["tenant_id"]
        try:
            job_b = recruiting_operator.job_service.create_job(tenant_id_b, job_name="B租户职位")
            req = recruiting_operator.CreateResumeRequest(candidate_name="越权甲", job_id=job_b["id"])
            with _mock_tenant_ctx(ctx_a["tenant_id"]), _mock_user(ctx_a["user_id"]):
                response = _unpack(_call(recruiting_operator.create_resume(req, request=None)))

            assert response["success"] is False
            assert "不属于本租户" in response["error"]
        finally:
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "DELETE FROM bs_recruiting_operator_jobs WHERE tenant_id = %s", (tenant_id_b,))
                    conn.commit()
            except Exception:
                pass
            TenantDB.delete(tenant_id_b)
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id_b,))
                    conn.commit()
            except Exception:
                pass

    def test_list_filter_by_job_id_hit_and_miss(self, temp_tenant_with_user):
        """list job_id 筛选：命中该职位关联简历；其他职位 id / 无关联简历不命中"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        job_hit = recruiting_operator.job_service.create_job(ctx["tenant_id"], job_name="命中职位")
        job_miss = recruiting_operator.job_service.create_job(ctx["tenant_id"], job_name="落空职位")
        recruiting_operator.resume_service.create_resume_record(
            ctx["tenant_id"], ctx["user_id"], candidate_name="命中甲", job_id=job_hit["id"])
        recruiting_operator.resume_service.create_resume_record(
            ctx["tenant_id"], ctx["user_id"], candidate_name="命中乙", job_id=job_hit["id"])
        recruiting_operator.resume_service.create_resume_record(
            ctx["tenant_id"], ctx["user_id"], candidate_name="未关联丙")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            hit = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None,
                job_id=job_hit["id"], status=None, fetched_at_from=None, fetched_at_to=None)))
            miss = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None,
                job_id=job_miss["id"], status=None, fetched_at_from=None, fetched_at_to=None)))

        assert hit["success"] is True
        assert hit["data"]["total"] == 2
        assert {it["candidate_name"] for it in hit["data"]["items"]} == {"命中甲", "命中乙"}
        assert miss["success"] is True
        assert miss["data"]["total"] == 0

    def test_list_filter_by_invalid_job_id_returns_400(self, temp_tenant_with_user):
        """list job_id 格式非法 → 400（而非 DB 层 500）"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None,
                job_id="not-a-uuid", status=None, fetched_at_from=None, fetched_at_to=None)))

        assert response["success"] is False
        assert "job_id 格式非法" in response["error"]

    def test_patch_job_id_three_states(self, temp_tenant_with_user):
        """update job_id 三态：非空=关联+回填规范名 / 不传=不修改 / 空串=清除关联"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        job = recruiting_operator.job_service.create_job(ctx["tenant_id"], job_name="三态测试职位")
        resume_id = _insert_resume(ctx["tenant_id"], ctx["user_id"], candidate_name="三态甲")

        # 1. 非空 → 硬关联并回填 job_name（同时带 job_name 也合法：canonical 名覆盖，不产生同列二次赋值 500）
        req = recruiting_operator.UpdateResumeRequest(job_id=job["id"], job_name="自定义别名")
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            linked = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))
        assert linked["success"] is True
        assert linked["data"]["job_id"] == job["id"]
        assert linked["data"]["job_name"] == "三态测试职位"

        # 2. 不传 job_id → 不修改（关联保持）
        req = recruiting_operator.UpdateResumeRequest(remark="不改关联")
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            untouched = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))
        assert untouched["success"] is True
        assert untouched["data"]["job_id"] == job["id"]
        assert untouched["data"]["job_name"] == "三态测试职位"

        # 3. 空串 → 清除关联（job_id / job_name 均置 NULL）
        req = recruiting_operator.UpdateResumeRequest(job_id="")
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            cleared = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))
        assert cleared["success"] is True
        assert cleared["data"]["job_id"] is None
        assert cleared["data"]["job_name"] is None

    def test_patch_job_id_cross_tenant_returns_400(self, temp_tenant_with_user):
        """update 带他租户 job_id → 400，原关联保持不变"""
        from src.api import recruiting_operator
        from src.saas.db.tenant_db import TenantDB
        from src.db.database import get_db_connection

        ctx_a = temp_tenant_with_user
        job_a = recruiting_operator.job_service.create_job(ctx_a["tenant_id"], job_name="A自有职位")
        resume_id = _insert_resume(ctx_a["tenant_id"], ctx_a["user_id"], candidate_name="越权乙")
        with _mock_tenant_ctx(ctx_a["tenant_id"]), _mock_user(ctx_a["user_id"]):
            linked = _unpack(_call(recruiting_operator.update_resume(
                resume_id, recruiting_operator.UpdateResumeRequest(job_id=job_a["id"]), request=None)))
        assert linked["success"] is True

        tenant_code_b = f"T{uuid.uuid4().hex[:6].upper()}"
        tenant_b = TenantDB.create(
            company_name=f"关联更新测试租户B-{tenant_code_b}",
            tenant_code=tenant_code_b,
            contact_name="测试B",
            contact_phone="13800000001",
        )
        if not tenant_b:
            pytest.skip("无法创建测试租户B")
        tenant_id_b = tenant_b["tenant_id"]
        try:
            job_b = recruiting_operator.job_service.create_job(tenant_id_b, job_name="B租户职位")
            req = recruiting_operator.UpdateResumeRequest(job_id=job_b["id"])
            with _mock_tenant_ctx(ctx_a["tenant_id"]), _mock_user(ctx_a["user_id"]):
                response = _unpack(_call(recruiting_operator.update_resume(resume_id, req, request=None)))

            assert response["success"] is False
            assert "不属于本租户" in response["error"]
            # 原关联未被破坏
            record = recruiting_operator.resume_service.get_resume(ctx_a["tenant_id"], resume_id)
            assert record["job_id"] == job_a["id"]
        finally:
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "DELETE FROM bs_recruiting_operator_jobs WHERE tenant_id = %s", (tenant_id_b,))
                    conn.commit()
            except Exception:
                pass
            TenantDB.delete(tenant_id_b)
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id_b,))
                    conn.commit()
            except Exception:
                pass


# ============== 租户隔离测试 ==============

class TestTenantIsolation:
    """租户隔离测试：A 租户不能访问 B 租户的数据"""

    def test_cross_tenant_invisible(self, temp_tenant_with_user):
        """B 租户列表看不到 A 的数据；详情/更新/删除 A 的记录返回 404"""
        from src.api import recruiting_operator
        from src.saas.db.tenant_db import TenantDB
        from src.db.database import get_db_connection

        ctx_a = temp_tenant_with_user
        resume_id_a = _insert_resume(ctx_a["tenant_id"], ctx_a["user_id"], candidate_name="A租户候选人")

        # 创建 B 租户
        tenant_code_b = f"T{uuid.uuid4().hex[:6].upper()}"
        tenant_b = TenantDB.create(
            company_name=f"招聘智能体测试租户B-{tenant_code_b}",
            tenant_code=tenant_code_b,
            contact_name="测试B",
            contact_phone="13800000001",
        )
        if not tenant_b:
            pytest.skip("无法创建测试租户B")
        tenant_id_b = tenant_b["tenant_id"]

        try:
            # 列表不可见
            with _mock_tenant_ctx(tenant_id_b), _mock_user(f"user_b_{uuid.uuid4().hex[:8]}"):
                list_resp = _unpack(_call(recruiting_operator.list_resumes(
                    request=None, page=1, page_size=20, keyword="A租户候选人", job_name=None, job_id=None,
                    status=None, fetched_at_from=None, fetched_at_to=None,
                )))
                assert list_resp["success"] is True
                assert list_resp["data"]["total"] == 0

                # 详情 / 更新 / 删除均 404
                get_resp = _unpack(_call(recruiting_operator.get_resume(resume_id_a, request=None)))
                assert get_resp["success"] is False
                assert get_resp["error"] == "简历不存在"

                patch_req = recruiting_operator.UpdateResumeRequest(status="viewed")
                patch_resp = _unpack(_call(recruiting_operator.update_resume(resume_id_a, patch_req, request=None)))
                assert patch_resp["success"] is False

                del_resp = _unpack(_call(recruiting_operator.delete_resume(resume_id_a, request=None)))
                assert del_resp["success"] is False
        finally:
            TenantDB.delete(tenant_id_b)
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id_b,))
                    conn.commit()
            except Exception:
                pass


# ============== 5. 重新评分 API（简历-职位匹配 Phase 2） ==============


class TestReEvaluateResumeAPI:
    """POST /resumes/{id}/re-evaluate 测试（LLM 全程 stub；评分服务直测见 test_recruiting_match_service.py）"""

    def test_re_evaluate_success_updates_score(self, temp_tenant_with_user, monkeypatch):
        """重评成功：按职位阈值回写 match_* / key_info 并返回评分结果 dict"""
        import json as json_mod

        from src.api import recruiting_operator
        from src.services import recruiting_match_service, recruiting_resume_service

        ctx = temp_tenant_with_user
        job = recruiting_operator.job_service.create_job(
            ctx["tenant_id"], job_name="Laravel 工程师", match_threshold=60,
            job_requirements={"experience": "3-5年", "educations": ["本科"]},
        )
        resume_id = _insert_resume(
            ctx["tenant_id"], ctx["user_id"],
            job_name=job["job_name"],
            ocr_text="张三 本科 5年 PHP/Laravel 开发经验，现任 xx科技",
        )

        async def _stub_chat(self, **kwargs):
            return {"content": json_mod.dumps({
                "score": 75, "match_summary": "技术栈匹配",
                "key_info": {"education": "本科", "core_skills": ["PHP"]},
            }, ensure_ascii=False), "usage": None}

        class _StubGateway:
            # 评分走 chat_no_thinking（关思考收口），stub 两个方法名都对齐
            chat = _stub_chat
            chat_no_thinking = _stub_chat

        monkeypatch.setattr(recruiting_match_service, "llm_gateway", _StubGateway())

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.re_evaluate_resume(resume_id, request=None)))

        assert response["success"] is True
        data = response["data"]
        assert data["resume_id"] == resume_id
        assert data["match_score"] == 75
        assert data["match_status"] == "matched"  # 75 ≥ 职位阈值 60
        assert data["match_summary"] == "技术栈匹配"
        # DB 已回写
        record = recruiting_resume_service.get_resume(ctx["tenant_id"], resume_id)
        assert record["match_score"] == 75
        assert record["match_status"] == "matched"
        assert record["key_info"]["education"] == "本科"

    def test_re_evaluate_not_found_returns_404(self, temp_tenant_with_user):
        """重评不存在的简历返回 404"""
        from src.api import recruiting_operator

        ctx = temp_tenant_with_user
        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.re_evaluate_resume(99999999, request=None)))

        assert response["success"] is False
        assert response["error"] == "简历不存在"

    def test_re_evaluate_failure_returns_note_not_error(self, temp_tenant_with_user, monkeypatch):
        """重评失败（LLM 异常重试仍败）：HTTP success=True + data.score=None 带 note（前端据此提示），不抛 500"""
        from src.api import recruiting_operator
        from src.services import recruiting_match_service, recruiting_resume_service

        ctx = temp_tenant_with_user
        resume_id = _insert_resume(
            ctx["tenant_id"], ctx["user_id"],
            job_name="后端开发", ocr_text="OCR 正文",
        )

        class _BoomGateway:
            async def chat(self, **kwargs):
                raise RuntimeError("gateway down")

        monkeypatch.setattr(recruiting_match_service, "llm_gateway", _BoomGateway())

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_user(ctx["user_id"]):
            response = _unpack(_call(recruiting_operator.re_evaluate_resume(resume_id, request=None)))

        assert response["success"] is True  # 评分失败不是 HTTP 错误
        assert response["data"]["score"] is None
        assert "评分失败" in response["data"]["note"]
        # 评分列留 NULL（评分失败不丢简历）
        record = recruiting_resume_service.get_resume(ctx["tenant_id"], resume_id)
        assert record["match_score"] is None


# ============== 6. 按账号可见（管理员全租户 / 普通账号仅本人） ==============

def _mock_regular_user(user_id: str):
    """mock get_current_user 为普通账号（role='user'，与库中存量普通用户值一致）"""
    return patch(
        "src.api.recruiting_operator.get_current_user",
        return_value={"user_id": user_id, "role": "user"},
    )


def _mock_role_user(user_id: str, role: str):
    """mock get_current_user 并显式指定角色（管理员口径核对用）"""
    return patch(
        "src.api.recruiting_operator.get_current_user",
        return_value={"user_id": user_id, "role": role},
    )


class TestResumeOwnerVisibility:
    """按账号可见：管理员可见本租户全部，普通账号仅本人简历，user_id 为空仅管理员可见"""

    @pytest.fixture
    def two_user_tenant(self, temp_tenant_with_user):
        """同一租户下两个普通账号 user_a / user_b（各自简历库）"""
        ctx = temp_tenant_with_user
        ctx["user_a"] = f"user_a_{uuid.uuid4().hex[:8]}"
        ctx["user_b"] = f"user_b_{uuid.uuid4().hex[:8]}"
        return ctx

    def test_admin_sees_all_and_platform_admin_too(self, two_user_tenant):
        """tenant_admin / platform_admin 列表为全租户（含他人与无归属简历），详情可取"""
        from src.api import recruiting_operator

        ctx = two_user_tenant
        resume_a = _insert_resume(ctx["tenant_id"], ctx["user_a"], candidate_name="甲的候选人")
        resume_b = _insert_resume(ctx["tenant_id"], ctx["user_b"], candidate_name="乙的候选人")
        resume_anon = _insert_resume(ctx["tenant_id"], None, candidate_name="无归属候选人")

        for role in ("tenant_admin", "platform_admin"):
            with _mock_tenant_ctx(ctx["tenant_id"]), _mock_role_user(ctx["user_id"], role):
                listing = _unpack(_call(recruiting_operator.list_resumes(
                    request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                    status=None, fetched_at_from=None, fetched_at_to=None,
                )))
                assert listing["success"] is True
                assert listing["data"]["total"] == 3
                assert {it["candidate_name"] for it in listing["data"]["items"]} == {
                    "甲的候选人", "乙的候选人", "无归属候选人",
                }
                detail = _unpack(_call(recruiting_operator.get_resume(resume_b, request=None)))
                assert detail["success"] is True
                assert detail["data"]["id"] == resume_b

    def test_regular_user_list_and_jobs_scoped_to_own(self, two_user_tenant):
        """普通账号列表只返回自己的、total 只算自己的；keyword 不带出他人；职位下拉只含自己简历的职位"""
        from src.api import recruiting_operator

        ctx = two_user_tenant
        _insert_resume(ctx["tenant_id"], ctx["user_a"], candidate_name="王小明", job_name="后端")
        _insert_resume(ctx["tenant_id"], ctx["user_b"], candidate_name="李小明", job_name="前端")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_regular_user(ctx["user_a"]):
            listing = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))
            assert listing["success"] is True
            assert listing["data"]["total"] == 1
            assert [it["candidate_name"] for it in listing["data"]["items"]] == ["王小明"]

            # keyword 按他人姓名搜索不带出
            miss = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword="李小明", job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))
            assert miss["data"]["total"] == 0

            # 职位下拉只返回自己简历里出现的职位名
            jobs = _unpack(_call(recruiting_operator.list_resume_jobs(request=None)))
            assert jobs["success"] is True
            assert jobs["data"]["jobs"] == ["后端"]

    def test_regular_user_others_resume_404_and_untouched(self, two_user_tenant):
        """普通账号按 ID 访问他人简历：详情/PATCH/DELETE/重新评分均 404，记录未被改动"""
        from src.api import recruiting_operator
        from src.db.database import get_db_connection

        ctx = two_user_tenant
        resume_b = _insert_resume(ctx["tenant_id"], ctx["user_b"], candidate_name="乙的候选人", status="new")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_regular_user(ctx["user_a"]):
            detail = _unpack(_call(recruiting_operator.get_resume(resume_b, request=None)))
            assert detail["success"] is False
            assert detail["error"] == "简历不存在"

            patch_req = recruiting_operator.UpdateResumeRequest(status="viewed")
            patched = _unpack(_call(recruiting_operator.update_resume(resume_b, patch_req, request=None)))
            assert patched["success"] is False
            assert patched["error"] == "简历不存在"

            deleted = _unpack(_call(recruiting_operator.delete_resume(resume_b, request=None)))
            assert deleted["success"] is False
            assert deleted["error"] == "简历不存在"

            re_eval = _unpack(_call(recruiting_operator.re_evaluate_resume(resume_b, request=None)))
            assert re_eval["success"] is False
            assert re_eval["error"] == "简历不存在"

        # 该简历仍然存在且状态未被改
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status FROM bs_recruiting_operator_resumes WHERE id = %s", (resume_b,)
            )
            row = cursor.fetchone()
            assert row is not None
            assert row["status"] == "new"

    def test_regular_user_others_subresources_404(self, two_user_tenant):
        """普通账号访问他人简历的沟通记录/邀约/通知留痕列表与补录均 404"""
        from src.api import recruiting_operator
        from src.services import recruiting_resume_timeline_service as timeline_service

        ctx = two_user_tenant
        resume_b = _insert_resume(ctx["tenant_id"], ctx["user_b"], candidate_name="乙的候选人")
        timeline_service.create_comm_log(ctx["tenant_id"], resume_b, "out", "boss", "历史沟通")
        timeline_service.create_invitation(ctx["tenant_id"], resume_b, interviewer="张面试官")

        comm_req = recruiting_operator.CreateCommLogRequest(direction="out", content="新沟通")
        inv_req = recruiting_operator.CreateInvitationRequest(interviewer="李面试官")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_regular_user(ctx["user_a"]):
            assert _unpack(_call(recruiting_operator.list_comm_logs(resume_b, request=None)))["error"] == "简历不存在"
            assert _unpack(_call(recruiting_operator.create_comm_log(resume_b, comm_req, request=None)))["error"] == "简历不存在"
            assert _unpack(_call(recruiting_operator.list_invitations(resume_b, request=None)))["error"] == "简历不存在"
            assert _unpack(_call(recruiting_operator.create_invitation(resume_b, inv_req, request=None)))["error"] == "简历不存在"
            assert _unpack(_call(recruiting_operator.list_resume_notify_logs(resume_b, request=None)))["error"] == "简历不存在"

        # 他人简历的既有记录未被改动（沟通/邀约各 1 条）
        assert len(timeline_service.list_comm_logs(ctx["tenant_id"], resume_b)) == 1
        assert len(timeline_service.list_invitations(ctx["tenant_id"], resume_b)) == 1

    def test_regular_user_subresource_by_id_scoped(self, two_user_tenant):
        """普通账号按 ID 删他人沟通记录 / 改删他人邀约均 404 且记录仍在；对自己的记录操作正常"""
        from src.api import recruiting_operator
        from src.db.database import get_db_connection
        from src.services import recruiting_resume_timeline_service as timeline_service

        ctx = two_user_tenant
        resume_a = _insert_resume(ctx["tenant_id"], ctx["user_a"], candidate_name="甲的候选人")
        resume_b = _insert_resume(ctx["tenant_id"], ctx["user_b"], candidate_name="乙的候选人")
        log_a = timeline_service.create_comm_log(
            ctx["tenant_id"], resume_a, "out", "boss", "甲自己的沟通")["id"]
        log_b = timeline_service.create_comm_log(
            ctx["tenant_id"], resume_b, "out", "boss", "乙的沟通")["id"]
        inv_a = timeline_service.create_invitation(
            ctx["tenant_id"], resume_a, interviewer="甲的面试官")["id"]
        inv_b = timeline_service.create_invitation(
            ctx["tenant_id"], resume_b, interviewer="乙的面试官")["id"]

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_regular_user(ctx["user_a"]):
            # 他人子资源一律 404
            assert _unpack(_call(recruiting_operator.delete_comm_log(log_b, request=None)))["error"] == "沟通记录不存在"
            patch_req = recruiting_operator.UpdateInvitationRequest(status="confirmed")
            assert _unpack(_call(recruiting_operator.update_invitation(inv_b, patch_req, request=None)))["error"] == "邀约记录不存在"
            assert _unpack(_call(recruiting_operator.delete_invitation(inv_b, request=None)))["error"] == "邀约记录不存在"

            # 自己的子资源正常操作
            own_inv = _unpack(_call(recruiting_operator.update_invitation(
                inv_a, recruiting_operator.UpdateInvitationRequest(status="confirmed"), request=None)))
            assert own_inv["success"] is True
            assert own_inv["data"]["status"] == "confirmed"
            assert _unpack(_call(recruiting_operator.delete_comm_log(log_a, request=None)))["success"] is True
            assert _unpack(_call(recruiting_operator.delete_invitation(inv_a, request=None)))["success"] is True

        # 他人的记录仍在且未被改动
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM bs_recruiting_operator_resume_comm_logs WHERE id = %s", (log_b,))
            assert cursor.fetchone() is not None
            cursor.execute(
                "SELECT status FROM bs_recruiting_operator_resume_invitations WHERE id = %s", (inv_b,)
            )
            row = cursor.fetchone()
            assert row is not None
            assert row["status"] == "pending"

    def test_anonymous_resume_admin_only(self, two_user_tenant):
        """user_id 为空的简历：普通账号列表看不到、按 ID 取 404；管理员能看到"""
        from src.api import recruiting_operator

        ctx = two_user_tenant
        resume_anon = _insert_resume(ctx["tenant_id"], None, candidate_name="无归属候选人")

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_regular_user(ctx["user_a"]):
            listing = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))
            assert listing["data"]["total"] == 0
            detail = _unpack(_call(recruiting_operator.get_resume(resume_anon, request=None)))
            assert detail["success"] is False
            assert detail["error"] == "简历不存在"

        with _mock_tenant_ctx(ctx["tenant_id"]), _mock_role_user(ctx["user_id"], "tenant_admin"):
            listing = _unpack(_call(recruiting_operator.list_resumes(
                request=None, page=1, page_size=20, keyword=None, job_name=None, job_id=None,
                status=None, fetched_at_from=None, fetched_at_to=None,
            )))
            assert listing["data"]["total"] == 1
            assert listing["data"]["items"][0]["id"] == resume_anon
