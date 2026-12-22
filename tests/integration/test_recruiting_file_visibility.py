"""简历图片投递可见范围集成测试（评审修复 2026-12-20）

覆盖 /api/files/{file_id}（内联预览）与 /api/files/{file_id}/download（下载）：
- 被简历引用的 file_id 按简历可见范围校验：普通账号访问他人简历图片 404
  （手工上传旧链接、boss / boss_inbound 采集截图各一），本人简历图片 200，
  管理员全租户 200，匿名访问被简历引用的文件 404（无法确认可见范围）
- 没有任何简历引用的普通文件不受影响：普通用户与匿名都仍 200

测试策略：mock src.main._get_file_info 返回临时目录里的真实 PNG 文件，
不依赖 Redis 元数据 / 磁盘扫描；简历引用关系落真实 PostgreSQL，直接调路由函数。
"""
import uuid as uuid_module
from unittest.mock import patch

import psycopg2.extras
import pytest

pytestmark = pytest.mark.integration

# 1x1 透明 PNG（与 test_recruiting_operator_apis.py 同款脱敏图片）
_TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c626001000000ffff03000006000557bfabd40000000049454e44ae426082"
)


@pytest.fixture(scope="module", autouse=True)
def _ensure_tables():
    from src.db.database import get_db_connection
    from src.api.recruiting_operator import init_recruiting_operator_tables

    with get_db_connection() as conn:
        init_recruiting_operator_tables(conn)
        conn.commit()
    yield


@pytest.fixture
def temp_tenant_with_user():
    from src.saas.db.tenant_db import TenantDB
    from src.db.database import get_db_connection

    tenant_code = f"T{uuid_module.uuid4().hex[:6].upper()}"
    tenant = TenantDB.create(
        company_name=f"简历图片投递测试租户-{tenant_code}",
        tenant_code=tenant_code,
        contact_name="测试联系人",
        contact_phone="13800000000",
    )
    if not tenant:
        pytest.skip("无法创建测试租户（DB 不可用）")
    tenant_id = tenant["tenant_id"]
    yield {"tenant_id": tenant_id, "user_id": f"u_{uuid_module.uuid4().hex[:8]}"}

    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "DELETE FROM bs_recruiting_operator_resumes WHERE tenant_id = %s", (tenant_id,)
            )
            conn.commit()
    except Exception:
        pass
    TenantDB.delete(tenant_id)
    # TenantDB.delete 仅是软删除（status=deactivated），需追加物理删除避免测试租户堆积
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))
            conn.commit()
    except Exception:
        pass


def _call(coro):
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _insert_resume(
    tenant_id: str,
    user_id,
    file_id: str,
    *,
    source: str = "manual",
    candidate_name: str = "测试候选人",
) -> int:
    """插入引用 file_id 的简历记录（source 直接落库，覆盖 boss_inbound 等采集来源）"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO bs_recruiting_operator_resumes
                (tenant_id, user_id, candidate_name, images, source, status)
            VALUES (%s, %s, %s, %s, %s, 'new')
            RETURNING id
            """,
            (
                tenant_id,
                user_id,
                candidate_name,
                psycopg2.extras.Json([{"file_id": file_id, "name": "简历截图.png"}]),
                source,
            ),
        )
        row = cursor.fetchone()
        conn.commit()
        return row["id"]


def _fake_file_info(tmp_path, file_id: str):
    """mock _get_file_info：返回临时目录里的真实 PNG（绕开 Redis/磁盘扫描，聚焦可见范围校验）"""
    path = tmp_path / f"{file_id}.png"
    path.write_bytes(_TINY_PNG)

    def _info(fid):
        if fid != file_id:
            return None
        return {
            "file_id": file_id,
            "name": f"{file_id}.png",
            "path": str(path),
            "size": len(_TINY_PNG),
            "mime_type": "image/png",
            "type": "image",
        }

    return _info


def _mock_auth(tenant_id, user_id):
    """普通账号上下文（库中无此 user_id 行，is_tenant_admin 判定非管理员）"""
    return (
        patch("src.saas.context.get_current_tenant_id", return_value=tenant_id),
        patch("src.api.auth.get_current_user", return_value={"user_id": user_id, "role": "user"}),
    )


def _mock_admin(tenant_id, user_id):
    return (
        patch("src.saas.context.get_current_tenant_id", return_value=tenant_id),
        patch("src.api.auth.get_current_user", return_value={"user_id": user_id, "role": "tenant_admin"}),
    )


def _mock_anonymous():
    return (
        patch("src.saas.context.get_current_tenant_id", return_value=None),
        patch("src.api.auth.get_current_user", return_value=None),
    )


def _assert_denied(tmp_path, file_id, auth_patches):
    """预览与下载都按文件不存在 404（不泄露存在性）"""
    from fastapi import HTTPException

    import src.main as main_module

    for endpoint in (main_module.serve_file, main_module.download_file):
        p1, p2 = auth_patches
        with p1, p2, patch.object(main_module, "_get_file_info", _fake_file_info(tmp_path, file_id)):
            with pytest.raises(HTTPException) as exc_info:
                _call(endpoint(file_id, request=None))
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "文件不存在或已过期"


def _assert_allowed(tmp_path, file_id, auth_patches):
    import src.main as main_module

    for endpoint in (main_module.serve_file, main_module.download_file):
        p1, p2 = auth_patches
        with p1, p2, patch.object(main_module, "_get_file_info", _fake_file_info(tmp_path, file_id)):
            response = _call(endpoint(file_id, request=None))
        assert response.status_code == 200


class TestResumeImageVisibility:
    def test_own_resume_image_allowed(self, temp_tenant_with_user, tmp_path):
        """本人简历引用的图片：预览与下载均 200"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], ctx["user_id"], file_id, source="manual")
        _assert_allowed(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))

    def test_other_manual_resume_image_denied(self, temp_tenant_with_user, tmp_path):
        """他人手工上传简历的旧图片链接（升级前列表接口已返回过 file_id）：普通账号 404"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], "u_owner_b", file_id, source="manual")
        _assert_denied(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))

    def test_other_boss_collected_image_denied(self, temp_tenant_with_user, tmp_path):
        """他人 boss 采集简历截图：普通账号 404"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], "u_owner_b", file_id, source="boss")
        _assert_denied(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))

    def test_other_boss_inbound_collected_image_denied(self, temp_tenant_with_user, tmp_path):
        """他人 boss_inbound 采集简历截图：普通账号 404"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], "u_owner_b", file_id, source="boss_inbound")
        _assert_denied(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))

    def test_unowned_resume_image_admin_only(self, temp_tenant_with_user, tmp_path):
        """user_id 为空的无归属简历图片：普通账号 404，管理员 200（与列表口径一致）"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], None, file_id, source="boss")
        _assert_denied(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))
        _assert_allowed(tmp_path, file_id, _mock_admin(ctx["tenant_id"], "u_admin"))

    def test_admin_can_view_others_resume_image(self, temp_tenant_with_user, tmp_path):
        """管理员访问他人简历图片：200"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], "u_owner_b", file_id, source="boss")
        _assert_allowed(tmp_path, file_id, _mock_admin(ctx["tenant_id"], "u_admin"))

    def test_anonymous_resume_image_denied(self, temp_tenant_with_user, tmp_path):
        """匿名（无用户上下文）访问被简历引用的图片：无法确认可见范围 → 404"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], ctx["user_id"], file_id, source="boss")
        _assert_denied(tmp_path, file_id, _mock_anonymous())

    def test_admin_without_tenant_context_allowed(self, temp_tenant_with_user, tmp_path):
        """已登录管理员不带租户上下文（平台管理员全局视图）：被简历引用的图片 200（全局语义）"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], ctx["user_id"], file_id, source="boss")
        _assert_allowed(
            tmp_path, file_id,
            (
                patch("src.saas.context.get_current_tenant_id", return_value=None),
                patch("src.api.auth.get_current_user",
                      return_value={"user_id": "u_admin", "role": "tenant_admin"}),
            ),
        )

    def test_shared_file_visible_to_any_referencing_owner(self, temp_tenant_with_user, tmp_path):
        """同一图片同时被本人与他人简历引用：本人有一条可见引用即 200"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _insert_resume(ctx["tenant_id"], "u_owner_b", file_id, source="boss")
        _insert_resume(ctx["tenant_id"], ctx["user_id"], file_id, source="boss")
        _assert_allowed(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))


class TestNonResumeFileUnaffected:
    def test_non_resume_file_stays_public(self, temp_tenant_with_user, tmp_path):
        """没有任何简历引用的普通文件（聊天图片/视频/素材等）：普通用户与匿名均保持 200"""
        ctx = temp_tenant_with_user
        file_id = f"file_{uuid_module.uuid4().hex[:12]}"
        _assert_allowed(tmp_path, file_id, _mock_auth(ctx["tenant_id"], ctx["user_id"]))
        _assert_allowed(tmp_path, file_id, _mock_anonymous())
