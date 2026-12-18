"""租户内手机号/用户名查重排除渠道用户 SQL 集成测试（真实 PostgreSQL，专用测试库）。

背景（2026-12-18 租户反馈）：渠道自动建号用户（企微/钉钉/飞书，source 非空）被
agent_user_builder 回写手机号后，挡住管理员添加同手机号内部用户，且用户管理
列表不显示渠道用户、删除接口拒绝渠道用户，租户无法自助解决。

验证：get_by_phone_in_tenant / get_by_username_in_tenant 仅查内部用户
（source IS NULL），渠道用户不再挡添加；批量导入查重口径（list_users 默认）
同步对齐。执行入口：
docker compose -f docker-compose.test-db.yml run --rm sql tests/integration/test_user_dedup_sql.py
"""

import uuid

import pytest

from src.db.database import get_db_connection
from src.db.models import UserDB

pytestmark = pytest.mark.integration

TENANT = "tenant_deduptest_main"


@pytest.fixture()
def phone():
    return f"19{uuid.uuid4().int % 10**9:09d}"


def _cleanup(**kw):
    with get_db_connection() as conn:
        cur = conn.cursor()
        if kw.get("user_ids"):
            cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (kw["user_ids"],))
        else:
            cur.execute("DELETE FROM users WHERE tenant_id = %s AND phone = %s", (kw["tenant_id"], kw["phone"]))
        conn.commit()


def test_channel_user_same_phone_does_not_block(phone):
    """同租户渠道用户占用手机号时，查重应返回 None（不挡添加）"""
    channel_user = UserDB.create(phone=phone, tenant_id=TENANT, source="wecom",
                                 username=f"企业微信用户{uuid.uuid4().hex[:6]}")
    assert channel_user is not None
    try:
        assert UserDB.get_by_phone_in_tenant(phone, TENANT) is None
    finally:
        _cleanup(user_ids=[channel_user["user_id"]])


def test_internal_user_same_phone_hit(phone):
    """同租户内部用户同手机号，查重正常命中"""
    user = UserDB.create(phone=phone, tenant_id=TENANT, username="内部用户甲")
    try:
        hit = UserDB.get_by_phone_in_tenant(phone, TENANT)
        assert hit is not None
        assert hit["user_id"] == user["user_id"]
    finally:
        _cleanup(user_ids=[user["user_id"]])


def test_internal_preferred_when_both_exist(phone):
    """渠道 + 内部并存时，查重返回内部用户（渠道被排除）"""
    channel_user = UserDB.create(phone=phone, tenant_id=TENANT, source="wecom",
                                 username=f"企业微信用户{uuid.uuid4().hex[:6]}")
    internal = UserDB.create(phone=phone, tenant_id=TENANT, username="内部用户乙")
    try:
        hit = UserDB.get_by_phone_in_tenant(phone, TENANT)
        assert hit is not None
        assert hit["user_id"] == internal["user_id"]
        assert hit["source"] is None
    finally:
        _cleanup(user_ids=[channel_user["user_id"], internal["user_id"]])


def test_other_tenant_not_hit(phone):
    """其他租户的同手机号内部用户不命中本租户查重"""
    other_tenant = f"tenant_deduptest_other_{uuid.uuid4().hex[:6]}"
    user = UserDB.create(phone=phone, tenant_id=other_tenant, username="别租户用户")
    try:
        assert UserDB.get_by_phone_in_tenant(phone, TENANT) is None
    finally:
        _cleanup(user_ids=[user["user_id"]])


def test_username_dedup_excludes_channel(phone):
    """用户名查重同样排除渠道用户：同用户名渠道用户不挡内部用户"""
    channel_user = UserDB.create(phone=phone, tenant_id=TENANT, source="dingtalk",
                                 username="同名渠道用户")
    try:
        assert UserDB.get_by_username_in_tenant("同名渠道用户", TENANT) is None
        internal = UserDB.create(phone=f"19{uuid.uuid4().int % 10**9:09d}",
                                 tenant_id=TENANT, username="同名渠道用户")
        try:
            assert UserDB.get_by_username_in_tenant("同名渠道用户", TENANT) is not None
            assert UserDB.get_by_username_in_tenant("同名渠道用户", TENANT)["user_id"] == internal["user_id"]
        finally:
            _cleanup(user_ids=[internal["user_id"]])
    finally:
        _cleanup(user_ids=[channel_user["user_id"]])


def test_list_users_default_excludes_channel(phone):
    """list_users 默认口径仅内部用户（CSV 导入查重依赖此口径）"""
    channel_user = UserDB.create(phone=phone, tenant_id=TENANT, source="feishu",
                                 username=f"飞书用户{uuid.uuid4().hex[:6]}")
    internal = UserDB.create(phone=f"19{uuid.uuid4().int % 10**9:09d}",
                             tenant_id=TENANT, username="列表口径内部用户")
    try:
        result = UserDB.list_users(page=1, page_size=10000, tenant_id=TENANT)
        ids = [u["user_id"] for u in result["users"]]
        assert internal["user_id"] in ids
        assert channel_user["user_id"] not in ids
    finally:
        _cleanup(user_ids=[channel_user["user_id"], internal["user_id"]])
