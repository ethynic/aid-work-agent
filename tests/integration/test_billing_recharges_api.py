"""
租户充值管理 API 集成测试（#37）

覆盖：
- ORM 层：TenantRechargesDB.create / delete / list / stats
  - create 后 tenants.credit_balance += credits（同事务原子）
  - delete 后 tenants.credit_balance -= credits（同事务原子）
- API 层：billing_recharges 路由权限校验
  - 非 platform_admin 被拒
  - 缺失字段返回 400
"""

import pytest
from unittest.mock import patch
from tests.sync_runner import run_coro_sync  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture
def temp_tenant():
    """创建临时租户用于测试，测试后清理"""
    from src.saas.db.tenant_db import TenantDB
    import uuid

    tenant_code = f"T{uuid.uuid4().hex[:6].upper()}"
    tenant = TenantDB.create(
        company_name=f"测试租户-{tenant_code}",
        tenant_code=tenant_code,
        contact_name="测试联系人",
        contact_phone="13800000000",
    )
    if not tenant:
        pytest.skip("无法创建测试租户（DB 不可用）")
    tenant_id = tenant["tenant_id"]
    yield tenant
    # 清理：删除测试产生的充值记录，软删租户（失效缓存），最后物理删除租户
    from src.db.database import get_db_connection
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tenant_recharges WHERE tenant_id = %s", (tenant_id,))
            conn.commit()
    except Exception:
        pass
    # TenantDB.delete 仅是软删除（status=deactivated），需追加物理删除避免测试租户堆积
    TenantDB.delete(tenant_id)
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))
            conn.commit()
    except Exception:
        pass


class TestTenantRechargesORM:
    """ORM 层：TenantRechargesDB 增删改查 + 余额原子变更"""

    def test_create_increases_balance(self, temp_tenant):
        """创建充值后，租户余额 += credits"""
        from src.db.models import TenantRechargesDB
        from src.saas.db.tenant_db import TenantDB

        tenant_id = temp_tenant["tenant_id"]
        # 初始余额可能是 0 或已有值（credit_balance 是 NUMERIC(12,2)，psycopg2 返回字符串需经 float 转换）
        before = TenantDB.get_by_id(tenant_id)
        balance_before = int(float(before.get("credit_balance") or 0))

        record = TenantRechargesDB.create(
            tenant_id=tenant_id,
            amount_yuan=100.0,
            credits=1000,
            rate=10,
            source="manual",
            operator_id="test_operator",
            operator_name="测试操作员",
            remark="测试充值",
        )
        assert record is not None
        assert record["credits"] == 1000
        assert record["tenant_id"] == tenant_id

        # 失效缓存后查余额
        from src.core.cache_utils import invalidate_tenant_cache
        invalidate_tenant_cache(tenant_id)
        after = TenantDB.get_by_id(tenant_id)
        balance_after = int(float(after.get("credit_balance") or 0))
        assert balance_after == balance_before + 1000

    def test_delete_decreases_balance(self, temp_tenant):
        """删除充值后，租户余额 -= credits（回扣）"""
        from src.db.models import TenantRechargesDB
        from src.saas.db.tenant_db import TenantDB
        from src.core.cache_utils import invalidate_tenant_cache

        tenant_id = temp_tenant["tenant_id"]

        # 先创建一条充值
        record = TenantRechargesDB.create(
            tenant_id=tenant_id,
            amount_yuan=200.0,
            credits=2000,
            rate=10,
            source="manual",
            operator_id="test_operator",
        )
        assert record is not None
        recharge_id = record["id"]

        invalidate_tenant_cache(tenant_id)
        before = TenantDB.get_by_id(tenant_id)
        balance_before = int(float(before.get("credit_balance") or 0))

        # 删除
        deleted = TenantRechargesDB.delete(recharge_id)
        assert deleted is not None
        assert deleted["id"] == recharge_id

        invalidate_tenant_cache(tenant_id)
        after = TenantDB.get_by_id(tenant_id)
        balance_after = int(float(after.get("credit_balance") or 0))
        assert balance_after == balance_before - 2000

    def test_list_with_tenant_filter(self, temp_tenant):
        """list 按 tenant_id 筛选"""
        from src.db.models import TenantRechargesDB

        tenant_id = temp_tenant["tenant_id"]
        TenantRechargesDB.create(
            tenant_id=tenant_id, amount_yuan=50.0, credits=500, rate=10, source="manual"
        )
        result = TenantRechargesDB.list(tenant_id=tenant_id, page=1, page_size=10)
        assert "items" in result
        assert "total" in result
        assert all(item["tenant_id"] == tenant_id for item in result["items"])
        assert len(result["items"]) >= 1

    def test_stats_returns_summary(self, temp_tenant):
        """stats 返回汇总信息"""
        from src.db.models import TenantRechargesDB

        tenant_id = temp_tenant["tenant_id"]
        TenantRechargesDB.create(
            tenant_id=tenant_id, amount_yuan=80.0, credits=800, rate=10, source="manual"
        )
        stats = TenantRechargesDB.stats(tenant_id=tenant_id)
        assert "total_amount_yuan" in stats
        assert "total_gift_amount_yuan" in stats
        assert "total_credits" in stats
        assert "total_count" in stats
        assert "recent_7d_trend" in stats
        assert stats["total_count"] >= 1
        assert stats["total_credits"] >= 800

    def test_gift_recharge_excluded_from_total_amount(self, temp_tenant):
        """赠送充值：积分照常入余额，但不计入 total_amount_yuan，计入 total_gift_amount_yuan"""
        from src.db.models import TenantRechargesDB
        from src.saas.db.tenant_db import TenantDB

        tenant_id = temp_tenant["tenant_id"]
        before = TenantDB.get_by_id(tenant_id)
        balance_before = int(float(before.get("credit_balance") or 0))

        normal = TenantRechargesDB.create(
            tenant_id=tenant_id, amount_yuan=100.0, credits=1000, rate=10, source="manual"
        )
        gift = TenantRechargesDB.create(
            tenant_id=tenant_id, amount_yuan=50.0, credits=500, rate=10, source="manual", is_gift=True
        )
        assert normal is not None and gift is not None
        assert gift["is_gift"] is True

        # 赠送充值余额照常累加（1000 + 500）；create 不失效缓存，需手动失效后查最新余额
        from src.core.cache_utils import invalidate_tenant_cache
        invalidate_tenant_cache(tenant_id)
        after = TenantDB.get_by_id(tenant_id)
        balance_after = int(float(after.get("credit_balance") or 0))
        assert balance_after == balance_before + 1500

        stats = TenantRechargesDB.stats(tenant_id=tenant_id)
        assert stats["total_amount_yuan"] == pytest.approx(100.0)
        assert stats["total_gift_amount_yuan"] == pytest.approx(50.0)
        assert stats["total_count"] >= 2

    def test_stats_real_only_filters_test_tenant(self, temp_tenant):
        """real_only=True 时排除测试租户（默认 tenant_type=test）的充值"""
        from src.db.models import TenantRechargesDB

        tenant_id = temp_tenant["tenant_id"]
        TenantRechargesDB.create(
            tenant_id=tenant_id, amount_yuan=60.0, credits=600, rate=10, source="manual"
        )
        stats_all = TenantRechargesDB.stats(tenant_id=tenant_id, real_only=False)
        assert stats_all["total_amount_yuan"] >= 60.0

        stats_real = TenantRechargesDB.stats(tenant_id=tenant_id, real_only=True)
        assert stats_real["total_amount_yuan"] == 0
        assert stats_real["total_count"] == 0

    def test_create_with_tenant_type_real(self):
        """TenantDB.create 支持 tenant_type=real，get_by_id 返回该字段"""
        from src.saas.db.tenant_db import TenantDB
        from src.db.database import get_db_connection
        import uuid

        tenant_code = f"T{uuid.uuid4().hex[:6].upper()}"
        tenant = TenantDB.create(
            company_name=f"真实租户-{tenant_code}",
            tenant_code=tenant_code,
            tenant_type="real",
        )
        if not tenant:
            pytest.skip("无法创建测试租户（DB 不可用）")
        tenant_id = tenant["tenant_id"]
        try:
            assert tenant["tenant_type"] == "real"
            fetched = TenantDB.get_by_id(tenant_id)
            assert fetched["tenant_type"] == "real"
        finally:
            TenantDB.delete(tenant_id)
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))
                conn.commit()


class TestBillingRechargesAPI:
    """billing_recharges API 权限与请求校验"""

    def test_non_platform_admin_rejected(self):
        """非 platform_admin 角色访问充值列表被拒"""
        from src.saas.api import billing_recharges
        from fastapi import HTTPException

        # mock require_admin 返回 tenant_admin
        def fake_require_admin(request):
            return {"user_id": "u1", "role": "tenant_admin", "tenant_id": "t1"}

        with patch("src.saas.api.billing_recharges.require_admin", fake_require_admin):

            class FakeRequest:
                pass

            with pytest.raises(HTTPException) as exc_info:
                import asyncio
                run_coro_sync(
                    billing_recharges.list_recharges(FakeRequest())
                )
            assert exc_info.value.status_code == 403

    def test_create_missing_tenant_id_returns_400(self):
        """缺失 tenant_id 时 Pydantic 校验返回 422"""
        from src.saas.api.billing_recharges import RechargeCreateRequest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            RechargeCreateRequest(amount_yuan=100.0)

    def test_create_invalid_amount_returns_422(self):
        """amount_yuan <= 0 时校验失败"""
        from src.saas.api.billing_recharges import RechargeCreateRequest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            RechargeCreateRequest(tenant_id="t1", amount_yuan=0)
        with pytest.raises(ValidationError):
            RechargeCreateRequest(tenant_id="t1", amount_yuan=-10)
