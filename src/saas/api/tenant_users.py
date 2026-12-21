"""
SaaS 企业用户管理 API

路由：/api/saas/users/*
- 用户列表、创建、更新、删除
- 批量导入（CSV）

注意：用户统一存储在 users 表中，通过 tenant_id 字段区分租户
"""

import csv
import io
import secrets
import string
from typing import Optional, List

from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from pydantic import BaseModel, Field
from loguru import logger

from src.saas.api.tenant_auth import require_admin
# TenantDB import 已随 max_users 校验停用注释（2026-11-16），恢复校验时一并恢复
# from src.saas.db.tenant_db import TenantDB
from src.saas.db.permission_db import UserAgentPermissionDB
from src.saas.db.subscription_db import SubscriptionDB
from src.saas.models.enums import BehaviorAction, BehaviorResourceType, UserStatus
from src.services.behavior_log import audit_action
from src.db.models import UserDB, hash_password
from src.db.database import get_db_connection

router = APIRouter(prefix="/api/saas/users", tags=["SaaS 企业用户"])


# ============== 请求模型 ==============

class UserCreateRequest(BaseModel):
    phone: str = Field(..., min_length=11, max_length=11, description="手机号")
    username: Optional[str] = Field(None, max_length=50, description="用户名")
    role: str = Field("user", description="角色，platform_admin/tenant_admin/user（租户管理员传 tenant_admin）")
    tenant_id: Optional[str] = Field(None, description="租户ID（平台管理员代租户创建用户时使用）")


class UserUpdateRequest(BaseModel):
    username: Optional[str] = Field(None, max_length=50, description="用户名")
    role: Optional[str] = Field(None, description="角色，user=普通用户，tenant_admin=管理员")


class UserListRequest(BaseModel):
    page: int = Field(1, ge=1, description="页码")
    page_size: int = Field(20, ge=1, le=100, description="每页数量")


# ============== API 端点 ==============

@router.get("")
async def list_users(request: Request, page: int = 1, page_size: int = 20,
                     status: Optional[str] = None, source: Optional[str] = None):
    """列出企业用户（分页）

    status：按状态过滤（如 suspended，防滥用中心禁用记录用）
    source：'all'=含渠道用户，'channel'=仅渠道用户，缺省=仅内部用户（默认口径）
    """
    admin = require_admin(request)
    # 平台管理员带 X-Tenant-Id header 访问租户前台时，进行租户隔离
    if admin.get("tenant_id"):
        result = UserDB.list_users(page=page, page_size=page_size,
                                   tenant_id=admin["tenant_id"], status=status, source=source)
    else:
        # 平台管理员在平台后台查看所有租户的用户
        result = UserDB.list_users(page=page, page_size=page_size, status=status, source=source)
    return {"success": True, **result}


@router.post("")
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.TENANT_USER, name_arg="username")
async def create_user(request: Request, body: UserCreateRequest):
    """手动创建单个用户"""
    admin = require_admin(request)

    # 平台管理员可以代替租户管理员创建用户，但需要指定 tenant_id
    if admin.get("role") == "platform_admin":
        if not body.tenant_id:
            return {"success": False, "message": "平台管理员代租户创建用户时必须指定 tenant_id"}
        tenant_id = body.tenant_id
    else:
        tenant_id = admin["tenant_id"]

    # 1. 检查用户上限
    # 2026-11-16 裁决：商业模式为租户充值消耗积分，用户数不设限（多一些用户消耗快一点没问题），
    # 停用 max_users 上限校验；字段保留仅作展示用途。
    # tenant = TenantDB.get_by_id(tenant_id)
    # current_result = UserDB.list_by_tenant(tenant_id, page_size=1)  # 只需 total
    # current_count = current_result["total"]
    # if tenant and current_count >= tenant["max_users"]:
    #     raise HTTPException(status_code=400, detail=f"已达到最大用户数限制（{tenant['max_users']}）")

    # 2. 检查租户内用户名是否重复
    if body.username:
        existing_user_by_username = UserDB.get_by_username_in_tenant(body.username, tenant_id)
        if existing_user_by_username:
            return {
                "success": False,
                "error": f"用户名 '{body.username}' 在本企业已存在",
                "debug": f"Duplicate username '{body.username}' in tenant {tenant_id}"
            }

    # 3. 检查租户内手机号是否重复
    existing_user_by_phone = UserDB.get_by_phone_in_tenant(body.phone, tenant_id)
    if existing_user_by_phone:
        return {
            "success": False,
            "error": f"手机号 '{body.phone}' 在本企业已存在",
            "debug": f"Duplicate phone '{body.phone}' in tenant {tenant_id}"
        }

    # 4. 创建用户（租户内手机号唯一，不同租户允许相同手机号）
    user = UserDB.create(
        phone=body.phone,
        username=body.username,
        role=body.role,
        tenant_id=tenant_id,
    )

    if not user:
        raise HTTPException(status_code=500, detail="创建用户失败")

    # 如果租户只授权了一个数字员工，自动给新用户添加该授权
    with get_db_connection() as conn:
        tenant_allowed = SubscriptionDB.get_allowed_subagent_types(conn, tenant_id)
        if len(tenant_allowed) == 1 and body.role == "user":
            # 自动授权唯一的那个数字员工
            agent_id = tenant_allowed[0]
            UserAgentPermissionDB.add_permission(conn, user["user_id"], tenant_id, agent_id)
            logger.info(f"Auto authorized new user {user['user_id']} for agent {agent_id} (tenant {tenant_id} has only one agent)")

    logger.info(f"User created for tenant {tenant_id}: {user['user_id']} ({body.phone})")
    return {"success": True, "user": user}


@router.post("/batch_import_users")
@audit_action(BehaviorAction.CREATE, BehaviorResourceType.TENANT_USER, id_arg="tenant_id")
async def batch_import_users(request: Request, file: UploadFile = File(...), tenant_id: Optional[str] = None):
    """
    批量导入用户（CSV 上传）

    CSV 格式：phone,username
    """
    admin = require_admin(request)

    # 平台管理员可以代替租户管理员导入用户，但需要指定 tenant_id
    if admin.get("role") == "platform_admin":
        if not tenant_id:
            return {"success": False, "message": "平台管理员代租户导入用户时必须指定 tenant_id"}
    else:
        tenant_id = admin["tenant_id"]

    # 读取 CSV
    content = await file.read()
    try:
        text = content.decode("utf-8-sig")  # 支持 BOM
    except UnicodeDecodeError:
        text = content.decode("gbk")

    reader = csv.DictReader(io.StringIO(text))
    users_to_import = []
    errors = []
    seen_phones = set()  # 用于检测 CSV 内部重复手机号
    seen_usernames = set()  # 用于检测 CSV 内部重复用户名

    for i, row in enumerate(reader, start=2):  # 从第 2 行开始（第 1 行是表头）
        phone = row.get("phone", "").strip()
        username = row.get("username", "").strip() or None

        if not phone or len(phone) != 11:
            errors.append(f"第 {i} 行：手机号格式错误 ({phone})")
            continue

        # 检查 CSV 内部手机号重复
        if phone in seen_phones:
            errors.append(f"第 {i} 行：手机号 {phone} 在 CSV 中重复")
            continue
        seen_phones.add(phone)

        # 检查 CSV 内部用户名重复（仅当用户名非空时检查）
        if username and username in seen_usernames:
            errors.append(f"第 {i} 行：用户名 {username} 在 CSV 中重复")
            continue
        if username:
            seen_usernames.add(username)

        users_to_import.append({
            "phone": phone,
            "username": username,
        })

    if not users_to_import:
        return {"success": False, "message": "没有有效数据", "errors": errors}

    # 检查租户内手机号和用户名是否重复（仅内部用户口径，与单个添加一致；
    # 渠道自动建号用户 source 非空且列表不可见，不应挡 CSV 导入）
    existing_phones = set()
    existing_usernames = set()
    current_result = UserDB.list_users(page=1, page_size=10000, tenant_id=tenant_id)
    for u in current_result["users"]:
        if u.get("phone"):
            existing_phones.add(u["phone"])
        if u.get("username"):
            existing_usernames.add(u["username"])

    # 检查即将导入的用户是否与租户内现有用户重复
    for idx, user_data in enumerate(users_to_import):
        row_num = idx + 2  # 实际行号
        phone = user_data["phone"]
        username = user_data["username"]

        if phone in existing_phones:
            errors.append(f"第 {row_num} 行：手机号 {phone} 在本企业已存在")
            users_to_import[idx] = None  # 标记为跳过
            continue

        if username and username in existing_usernames:
            errors.append(f"第 {row_num} 行：用户名 {username} 在本企业已存在")
            users_to_import[idx] = None  # 标记为跳过
            continue

    # 过滤掉重复的用户
    users_to_import = [u for u in users_to_import if u is not None]

    if not users_to_import:
        return {"success": False, "message": "所有用户均已存在或重复", "errors": errors}

    # 检查上限
    # 2026-11-16 裁决：商业模式为租户充值消耗积分，用户数不设限，停用导入上限校验。
    # tenant = TenantDB.get_by_id(tenant_id)
    # current_count = UserDB.list_by_tenant(tenant_id, page_size=1)["total"]
    # if tenant and current_count + len(users_to_import) > tenant["max_users"]:
    #     raise HTTPException(
    #         status_code=400,
    #         detail=f"导入后用户数将超过上限（{tenant['max_users']}）"
    #     )

    # 创建用户
    imported = 0
    for user_data in users_to_import:
        user = UserDB.get_by_phone_in_tenant(user_data["phone"], tenant_id)
        if not user:
            user = UserDB.create(
                phone=user_data["phone"],
                username=user_data.get("username"),
                tenant_id=tenant_id,
            )

        if user:
            imported += 1

    logger.info(f"Batch import for tenant {tenant_id}: {imported} users imported")
    return {
        "success": True,
        "imported": imported,
        "total": len(users_to_import) + len(errors),
        "errors": errors,
    }


def _generate_temp_password(length: int = 10) -> str:
    """生成随机临时密码：含字母+数字，剔除易混淆字符（0/O/1/l/I），满足 password_rule 强度要求"""
    alphabet = string.ascii_letters + string.digits
    ambiguous = set("0O1lI")
    pool = "".join(c for c in alphabet if c not in ambiguous)
    # 保证至少含一个字母和一个数字，满足 /^(?=.*[A-Za-z])(?=.*\d).{8,50}$/
    return (
        secrets.choice(string.ascii_letters)
        + secrets.choice(string.digits)
        + "".join(secrets.choice(pool) for _ in range(length - 2))
    )


class ResetPasswordRequest(BaseModel):
    """管理员重置用户密码（无参数，临时密码由服务端生成）"""
    pass


@router.post("/{user_id}/reset_password")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.TENANT_USER, id_arg="user_id")
async def reset_user_password(user_id: str, request: Request, body: ResetPasswordRequest):
    """管理员重置用户密码

    服务端生成随机临时密码并置 must_change_password=TRUE（用户首登强制改密），
    临时密码仅在本次响应中返回一次，管理员线下告知用户；日志不落明文。
    同时清除该用户全部登录 token，重置立即生效。
    """
    admin = require_admin(request)

    user = UserDB.get_by_id(user_id)
    if not user or user.get("tenant_id") != admin["tenant_id"]:
        raise HTTPException(status_code=404, detail="用户不在此企业中")

    if user.get("source"):
        return {"success": False, "message": "外部用户不允许重置密码"}

    if user.get("role") == "platform_admin":
        return {"success": False, "message": "无法重置平台管理员密码"}

    temp_password = _generate_temp_password()
    success = UserDB.reset_password(user_id, hash_password(temp_password))
    if not success:
        return {"success": False, "message": "重置密码失败，请稍后重试",
                "debug": f"UserDB.reset_password returned False for user_id={user_id}"}

    # 清该用户全部 token 缓存并作废登录态（与停用用户同口径）
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT token FROM tokens WHERE user_id = %s", (user_id,))
            tokens = [row["token"] for row in cursor.fetchall()]
        from src.core.cache_utils import CacheKeys, delete_cached
        for token in tokens:
            delete_cached(CacheKeys.TOKEN, token)
        if tokens:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM tokens WHERE user_id = %s", (user_id,))
                conn.commit()
    except Exception as e:
        # 缓存/作废失败不阻断重置（token TTL 内自然过期），仅记日志
        logger.warning(f"后端日志：重置密码后清理用户 token 失败 user_id={user_id}: {e}")

    logger.info(
        f"后端日志：管理员重置用户密码 tenant={admin['tenant_id']} "
        f"user={user_id} by={admin.get('user_id')}"
    )
    return {"success": True, "temp_password": temp_password}


@router.patch("/{user_id}")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.TENANT_USER, id_arg="user_id", name_arg="username")
async def update_user(user_id: str, request: Request, body: UserUpdateRequest):
    """更新企业用户信息"""
    admin = require_admin(request)

    # 检查用户是否属于该租户
    user = UserDB.get_by_id(user_id)
    if not user or user.get("tenant_id") != admin["tenant_id"]:
        raise HTTPException(status_code=404, detail="用户不在此企业中")

    # 外部用户（如企业微信客服）由渠道自动管理，禁止管理员编辑
    if user.get("source"):
        return {"success": False, "message": "外部用户不允许编辑"}

    updates = body.model_dump(exclude_unset=True)
    if not updates:
        return {"success": False, "message": "没有需要更新的字段"}

    # 验证角色值
    if "role" in updates and updates["role"] not in ("user", "tenant_admin"):
        return {"success": False, "message": "角色值无效，仅支持 user 或 tenant_admin"}

    success = UserDB.update(user_id, **updates)
    return {"success": success}


class UserStatusUpdateRequest(BaseModel):
    status: str = Field(..., description="目标状态：active=启用，suspended=停用")


@router.put("/{user_id}/status")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.TENANT_USER, id_arg="user_id")
async def update_user_status(user_id: str, request: Request, body: UserStatusUpdateRequest):
    """停用/启用用户（防滥用处置：内部用户 + 渠道用户均可）

    停用即时生效：web 侧清该用户 token 缓存（verify_token 缓存不含 status），
    渠道侧由 process_and_persist 入口 status 检查拦截。
    """
    admin = require_admin(request)

    user = UserDB.get_by_id(user_id)
    if not user or user.get("tenant_id") != admin["tenant_id"]:
        raise HTTPException(status_code=404, detail="用户不在此企业中")

    if user.get("role") == "platform_admin":
        return {"success": False, "message": "无法停用平台管理员"}

    if body.status not in (UserStatus.ACTIVE.value, UserStatus.SUSPENDED.value):
        return {"success": False, "message": "状态值无效，仅支持 active 或 suspended"}

    success = UserDB.update_info(user_id, status=body.status)
    if success:
        # 清该用户全部 token 缓存：缓存命中路径不查 status，需清缓存使请求走 DB 兜底
        # （兜底路径已联查 users.status，停用用户立即拒绝）
        try:
            with get_db_connection() as cursor:
                cursor.execute("SELECT token FROM tokens WHERE user_id = %s", (user_id,))
                tokens = [row["token"] for row in cursor.fetchall()]
            from src.core.cache_utils import CacheKeys, delete_cached
            for token in tokens:
                delete_cached(CacheKeys.TOKEN, token)
        except Exception as e:
            # 缓存清理失败不阻断状态变更（token 缓存 TTL 内自然过期，渠道侧不依赖 token）
            logger.warning(f"清理用户 token 缓存失败 user_id={user_id}: {e}")

    logger.info(
        f"后端日志：用户状态变更 tenant={admin['tenant_id']} user={user_id} "
        f"status={body.status} by={admin.get('user_id')}"
    )
    return {"success": success}


@router.delete("/{user_id}")
@audit_action(BehaviorAction.DELETE, BehaviorResourceType.TENANT_USER, id_arg="user_id")
async def remove_user(user_id: str, request: Request):
    """移除企业用户（仅从租户中移除，不删除用户）"""
    admin = require_admin(request)

    # 检查用户是否属于该租户
    user = UserDB.get_by_id(user_id)
    if not user or user.get("tenant_id") != admin["tenant_id"]:
        raise HTTPException(status_code=404, detail="用户不在此企业中")

    # 平台管理员不能被移除
    if user.get("role") == "platform_admin":
        return {"success": False, "message": "无法移除平台管理员"}

    # 外部用户（如企业微信客服）由渠道自动管理，禁止管理员移除
    if user.get("source"):
        return {"success": False, "message": "外部用户不允许删除"}

    # 将 tenant_id 设为 None，而不是删除用户
    # 同时清除该用户的所有数字员工授权
    with get_db_connection() as conn:
        UserAgentPermissionDB.clear_user_permissions(conn, user_id)

    success = UserDB.update(user_id, tenant_id=None)
    return {"success": success}