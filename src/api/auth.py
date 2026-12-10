"""
认证相关API
包括登录、注册、短信验证码等
"""

import asyncio
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Optional, List, Dict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from loguru import logger

from src.db.database import get_db_connection
from src.db.models import UserDB, SessionDB, send_sms_code, verify_sms_code, hash_password, verify_password, generate_captcha, verify_captcha
from src.config.settings import settings
from src.api.rate_limit import check_login_rate_limit
from src.core.cache_utils import CacheKeys, get_cached, set_cached, delete_cached, invalidate_user_cache
from src.services.behavior_log import record_behavior
from src.saas.models.enums import BehaviorAction, BehaviorResourceType
# 中性认证原语已收口到认证服务；此处再导出保持 src.api.auth.verify_token /
# src.api.auth._verify_qb_token 的模块级绑定与既有调用、patch 点完全兼容。
from src.services.auth_service import verify_token, _verify_qb_token

router = APIRouter(prefix="/api/auth", tags=["认证"])


# ============== 请求/响应模型 ==============

class PhoneLoginRequest(BaseModel):
    phone: str
    password: str


class PhoneCodeLoginRequest(BaseModel):
    phone: str
    code: str


class SendCodeRequest(BaseModel):
    phone: str


class LoginRequest(BaseModel):
    """新的登录请求（手机号/用户名 + 密码 + 图形验证码）"""
    identifier: str  # 手机号或用户名
    password: str
    captcha_code: str
    captcha_id: str


class UnifiedLoginRequest(BaseModel):
    """统一登录请求（租户代码 + 手机号/用户名 + 密码 + 图形验证码）"""
    tenant_code: str  # 租户代码（4-8位字母数字）
    identifier: str   # 手机号或用户名
    password: str     # 密码
    captcha_code: str # 图形验证码
    captcha_id: str   # 图形验证码ID


class ResetPasswordRequest(BaseModel):
    """重置密码请求"""
    phone: str
    sms_code: str
    new_password: str
    tenant_id: Optional[str] = None


class SendResetCodeRequest(BaseModel):
    """发送重置密码验证码请求"""
    phone: str
    captcha_code: str
    captcha_id: str
    tenant_id: Optional[str] = None


class LoginResponse(BaseModel):
    success: bool
    token: Optional[str] = None
    user: Optional[dict] = None
    message: Optional[str] = None
    # 机器可读错误码（设计 §5.2，取值见 src/saas/models/enums.py ErrorCode）
    error_code: Optional[str] = None


class UnifiedLoginResponse(BaseModel):
    """统一登录响应"""
    success: bool
    token: Optional[str] = None
    user: Optional[dict] = None
    tenant_id: Optional[str] = None
    redirect_url: Optional[str] = None
    errors: Optional[List[Dict[str, str]]] = None  # [{"field": "...", "message": "..."}]
    # 机器可读错误码（取首个错误的 error_code，整体失败场景供前端本地化）
    error_code: Optional[str] = None


class UserInfo(BaseModel):
    user_id: str
    username: str
    phone: Optional[str] = None
    avatar_url: Optional[str] = None


def get_user_info_with_admin(user: dict) -> dict:
    """构建包含 is_admin 标记的完整用户信息"""
    if not user:
        return {}
    # 判断是否为管理员
    admin_phones = getattr(settings, "admin", None)
    is_admin = False
    if admin_phones:
        phone_list = getattr(admin_phones, "phones", [])
        is_admin = user.get("phone", "") in phone_list

    return {
        "user_id": user["user_id"],
        "username": user["username"],
        "phone": user["phone"],
        "avatar_url": user.get("avatar_url"),
        "is_admin": is_admin,
        "must_change_password": bool(user.get("must_change_password")),
    }


# ============== Token管理（数据库存储，支持多进程）==============


def generate_token(user_id: str) -> str:
    """生成简单的访问令牌（存储到数据库），并清理超出上限的旧 token"""
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")

    with get_db_connection() as conn:
        cursor = conn.cursor()

        # 检查并发 token 数并清理超出上限的旧 token
        max_tokens = getattr(settings, "max_concurrent_tokens", 2)
        cursor.execute("""
            SELECT token FROM tokens WHERE user_id = %s ORDER BY expires_at ASC
        """, (user_id,))
        existing_tokens = cursor.fetchall()

        if len(existing_tokens) >= max_tokens:
            # 删除最早的 token，保留 max_tokens - 1 个
            to_delete = len(existing_tokens) - max_tokens + 1
            for i in range(to_delete):
                old_token = existing_tokens[i]["token"]
                cursor.execute("DELETE FROM tokens WHERE token = %s", (old_token,))
                delete_cached(CacheKeys.TOKEN, old_token)
                logger.info(f"Deleted old token for user {user_id} (concurrent limit: {max_tokens})")

        cursor.execute("""
            INSERT INTO tokens (token, user_id, expires_at)
            VALUES (%s, %s, %s)
        """, (token, user_id, expires_at))
        conn.commit()

    logger.info(f"Token generated for user: {user_id}")
    return token


def delete_token(token: str, *, notification_user_id=None, notification_headers=None) -> bool:
    """删除指定的 token（同时清除 Redis 缓存）"""
    delete_cached(CacheKeys.TOKEN, token)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if notification_headers is not None:
            from src.notifications.logout import revoke_browser_logout_in_tx
            revoke_browser_logout_in_tx(cursor, notification_user_id, notification_headers)
        cursor.execute("DELETE FROM tokens WHERE token = %s", (token,))
        conn.commit()
        return cursor.rowcount > 0


def cleanup_expired_tokens() -> int:
    """清理所有过期的 token，返回清理数量"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM tokens WHERE expires_at < %s",
                      (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),))
        conn.commit()
        count = cursor.rowcount
        if count > 0:
            logger.info(f"Cleaned up {count} expired tokens")
        return count


def get_current_user(request: Request) -> Optional[dict]:
    """从请求中获取当前用户（优先从 Redis 缓存读取）"""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        user_id = verify_token(token)
        if user_id:
            # 优先从缓存获取用户信息
            user = get_cached(CacheKeys.USER, user_id)
            if user is not None:
                return user
            # 缓存未命中，从数据库获取并缓存
            user = UserDB.get_by_id(user_id)
            if user:
                # 缓存时过滤掉 password_hash
                safe_user = {k: v for k, v in user.items() if k != "password_hash"}
                set_cached(CacheKeys.USER, user_id, value=safe_user, ttl=600)
            return user
    return None


# ============== API 端点 ==============


@router.get("/captcha")
async def get_captcha():
    """获取图形验证码（返回 SVG 图片，不返回明文验证码）"""
    captcha = generate_captcha()
    logger.info(f'后端日志：生成验证码, captcha_id={captcha["captcha_id"]}')
    return {
        "success": True,
        "captcha_id": captcha["captcha_id"],
        "svg_base64": captcha["svg_base64"]
    }


@router.post("/phone/send-code")
async def send_code(request: SendCodeRequest):
    """发送短信验证码"""
    # 简单验证手机号格式
    if len(request.phone) != 11 or not request.phone.isdigit():
        return {"success": False, "message": "手机号格式不正确", "error_code": "invalid_params"}

    if send_sms_code(request.phone):
        return {"success": True, "message": "验证码已发送", "expires_in": 300}
    return {"success": False, "message": "发送失败，请稍后重试", "error_code": "internal_error"}


@router.post("/login")
async def login(request: Request, body: LoginRequest):
    """新的登录接口：手机号/用户名 + 密码 + 图形验证码

    需要 users 表中有注册用户，且密码正确

    平台管理员判断条件：
    - 手机号在 config.yaml 的 admin.phones 数组中
    - 密码等于 .env 中的 QBTOKEN

    平台管理员特殊逻辑：
    - 如果用户不存在但满足平台管理员条件，自动在 users 表创建该用户（role='platform_admin'）
    - 这样方便管理员的数据初始化
    """
    from src.config.settings import settings

    # 登录速率限制（IP 维度）
    client_ip = request.client.host if request.client else "unknown"
    allowed, msg = check_login_rate_limit(client_ip)
    if not allowed:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False, error_msg=msg,
                              login_method="password", detail={"identifier": body.identifier})
        return LoginResponse(success=False, message=msg, error_code="rate_limited")

    # 校验图形验证码
    if not verify_captcha(body.captcha_id, body.captcha_code):
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="图形验证码错误或已过期",
                              login_method="password", detail={"identifier": body.identifier})
        return LoginResponse(success=False, message="图形验证码错误或已过期，过期时间5分钟",
                             error_code="invalid_params")

    # 根据 identifier 判断是手机号还是用户名
    identifier = body.identifier.strip()

    # 尝试通过手机号或用户名查找用户
    user = None
    is_phone = identifier.isdigit() and len(identifier) == 11

    # 同时匹配 username 或 phone，避免用户名是 11 位数字时误识别
    # 同 phone/username 可能有多条记录（不同 tenant_id 的同号用户），
    # 必须显式排序否则 PostgreSQL 返回顺序不确定
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM users WHERE username = %s OR phone = %s ORDER BY created_at DESC LIMIT 1",
            (identifier, identifier)
        )
        row = cursor.fetchone()
        if row:
            user = dict(row)

    # 平台管理员检查：手机号在admin.phones中 且 密码等于QBTOKEN
    admin_phones = getattr(settings, "admin", None)
    is_platform_admin = (
        is_phone
        and admin_phones
        and identifier in getattr(admin_phones, "phones", [])
        and _verify_qb_token(body.password)
    )

    if is_platform_admin and not user:
        # 平台管理员但用户不存在，自动创建用户（role='platform_admin'）
        logger.info(f"后端日志：平台管理员用户不存在，自动创建，phone={identifier}")
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # 生成唯一user_id
            user_id = str(uuid.uuid4())
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("""
                INSERT INTO users (user_id, username, phone, role, tenant_id, source, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (user_id, identifier, identifier, "platform_admin", None, None, now, now))
            conn.commit()

            # 查询刚创建的用户
            cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
            user = dict(cursor.fetchone())

    if not user:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="用户不存在",
                              login_method="password", detail={"identifier": identifier})
        return LoginResponse(success=False, message="用户不存在", error_code="unauthorized")

    # 校验密码
    password_hash = user.get("password_hash")

    # 检查是否为平台管理员
    is_admin = False
    if is_phone:
        admin_phones = getattr(settings, "admin", None)
        if admin_phones:
            phone_list = getattr(admin_phones, "phones", [])
            # 平台管理员：手机号在admin.phones中 且 密码等于QBTOKEN
            if user.get("phone", "") in phone_list:
                if _verify_qb_token(body.password):
                    is_admin = True

    if is_admin:
        # 平台管理员直接登录
        # 优先复用已有的 platform_admin 记录（tenant_id 为空，符合不变量），
        # 避免把同 phone 的租户用户重复提升为 platform_admin
        phone_for_admin = user.get("phone")
        if phone_for_admin:
            pa = UserDB.get_platform_admin_by_phone(phone_for_admin)
            if pa and pa["user_id"] != user["user_id"]:
                user = pa
        # 确保 role 为 platform_admin 且 tenant_id 为空（platform_admin 不变量）
        if user.get("role") != "platform_admin" or user.get("tenant_id") is not None:
            UserDB.update(user["user_id"], role="platform_admin", tenant_id=None)
            user = UserDB.get_by_id(user["user_id"])
        token = generate_token(user["user_id"])
        await record_behavior(request, BehaviorAction.LOGIN, user_id=user["user_id"],
                              user_role="platform_admin", login_method="password",
                              detail={"identifier": identifier})
        return LoginResponse(
            success=True,
            token=token,
            user={
                "user_id": user["user_id"],
                "username": user["username"],
                "phone": user["phone"],
                "avatar_url": user.get("avatar_url"),
                "is_admin": True,
            }
        )

    # 普通用户密码校验
    if not password_hash:
        # 密码未设置，不允许登录（除非是平台管理员）
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="密码未设置，请使用忘记密码功能重置",
                              login_method="password", detail={"identifier": identifier})
        return LoginResponse(success=False, message="密码未设置，请使用忘记密码功能重置",
                             error_code="unauthorized")

    if not verify_password(body.password, password_hash):
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="手机号或密码有误",
                              login_method="password", detail={"identifier": identifier})
        return LoginResponse(success=False, message="手机号或密码有误", error_code="unauthorized")

    # 登录成功
    token = generate_token(user["user_id"])
    await record_behavior(request, BehaviorAction.LOGIN, user_id=user["user_id"],
                          user_role=user.get("role"), login_method="password",
                          detail={"identifier": identifier})
    return LoginResponse(
        success=True,
        token=token,
        user=get_user_info_with_admin(user)
    )


@router.post("/unified-login")
async def unified_login(request: Request, body: UnifiedLoginRequest):
    """统一登录接口：租户代码 + 手机号/用户名 + 密码 + 图形验证码

    验证顺序：
    1. 图形验证码
    2. 租户代码格式
    3. 平台管理员识别（手机号在 admin.phones 且密码等于 QBTOKEN，跳过租户校验）
    4. 租户代码（存在性、状态）
    5. 用户凭证（手机号/用户名 + 密码）
    6. 用户-租户归属检查

    所有验证错误统一收集，一次性返回。

    平台管理员特殊逻辑：
    - 手机号在 config.yaml 的 admin.phones 数组中 且 密码等于 .env 中的 QBTOKEN
    - 用户不存在时自动创建（role='platform_admin'，tenant_id=NULL）
    - 跳过租户存在性、状态、归属校验，登录后跳转 /portal
    """
    from src.config.settings import settings
    from src.saas.db.tenant_db import TenantDB
    from src.saas.models.enums import TenantStatus

    errors = []

    # 1. 验证图形验证码
    if not verify_captcha(body.captcha_id, body.captcha_code):
        errors.append({"field": "captcha_code", "message": "图形验证码错误或已过期，过期时间5分钟",
                       "error_code": "invalid_params"})

    # 2. 验证租户代码格式
    tenant_code = body.tenant_code.strip().upper()
    import re
    if not re.match(r'^[A-Z0-9]{4,8}$', tenant_code):
        errors.append({"field": "tenant_code", "message": "租户代码格式无效（需4-8位字母数字）",
                       "error_code": "invalid_params"})

    # 如果格式错误，直接返回，不继续验证
    if errors:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="; ".join(e["message"] for e in errors),
                              login_method="password",
                              detail={"identifier": body.identifier, "tenant_code": tenant_code})
        return UnifiedLoginResponse(success=False, errors=errors)

    # 3. 平台管理员识别（手机号在 admin.phones 且密码等于 QBTOKEN）
    #    平台管理员 tenant_id 为 NULL，跳过租户归属校验，登录后跳转 tenant_code 对应租户前台
    identifier = body.identifier.strip()
    is_phone = identifier.isdigit() and len(identifier) == 11
    admin_cfg = getattr(settings, "admin", None)
    is_platform_admin = (
        is_phone
        and admin_cfg
        and identifier in getattr(admin_cfg, "phones", [])
        and _verify_qb_token(body.password)
    )

    if is_platform_admin:
        # 查询或自动创建平台管理员用户
        user = UserDB.get_by_phone(identifier, bypass_cache=True)
        if not user:
            logger.info(f"后端日志：平台管理员用户不存在，自动创建，phone={identifier}")
            with get_db_connection() as conn:
                cursor = conn.cursor()
                user_id = str(uuid.uuid4())
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute("""
                    INSERT INTO users (user_id, username, phone, role, tenant_id, source, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """, (user_id, identifier, identifier, "platform_admin", None, None, now, now))
                conn.commit()
                cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
                user = dict(cursor.fetchone())

        # 优先复用已有的 platform_admin 记录（tenant_id 为空，符合不变量），
        # 避免把同 phone 的租户用户重复提升为 platform_admin
        pa = UserDB.get_platform_admin_by_phone(identifier)
        if pa and pa["user_id"] != user["user_id"]:
            user = pa
        # 确保 role 为 platform_admin 且 tenant_id 为空（platform_admin 不变量）
        if user.get("role") != "platform_admin" or user.get("tenant_id") is not None:
            UserDB.update(user["user_id"], role="platform_admin", tenant_id=None)
            user = UserDB.get_by_id(user["user_id"])

        # 查询 tenant_code 对应租户（平台管理员代管理）
        tenant = None
        try:
            tenant = TenantDB.get_by_code(tenant_code)
        except Exception as e:
            logger.error(f"查询租户失败: {e}")

        token = generate_token(user["user_id"])

        # 跳转到 tenant_code 对应租户前台；租户不存在时回退 /portal
        if tenant:
            redirect_url = f"/t/{tenant['tenant_id']}"
            tenant_id = tenant["tenant_id"]
        else:
            redirect_url = "/portal"
            tenant_id = None

        await record_behavior(request, BehaviorAction.LOGIN, user_id=user["user_id"],
                              user_role="platform_admin", tenant_id=tenant_id,
                              login_method="password",
                              detail={"identifier": identifier, "tenant_code": tenant_code})

        return UnifiedLoginResponse(
            success=True,
            token=token,
            user={
                "user_id": user["user_id"],
                "username": user["username"],
                "phone": user["phone"],
                "avatar_url": user.get("avatar_url"),
                "is_admin": True,
                "role": "platform_admin",
            },
            tenant_id=tenant_id,
            redirect_url=redirect_url
        )

    # 4. 查询租户（仅普通用户需要）
    tenant = None
    try:
        tenant = TenantDB.get_by_code(tenant_code)
    except Exception as e:
        logger.error(f"查询租户失败: {e}")

    if not tenant:
        errors.append({"field": "tenant_code", "message": "租户代码不存在", "error_code": "not_found"})
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="租户代码不存在", login_method="password",
                              detail={"identifier": identifier, "tenant_code": tenant_code})
        return UnifiedLoginResponse(success=False, errors=errors, error_code="not_found")

    # 5. 检查租户状态
    status = tenant.get("status")
    if status != TenantStatus.ACTIVE.value:
        if status == TenantStatus.SUSPENDED.value:
            errors.append({"field": "tenant_code", "message": "租户已被暂停，请联系管理员",
                           "error_code": "tenant_suspended"})
        elif status == TenantStatus.EXPIRED.value:
            errors.append({"field": "tenant_code", "message": "租户已过期，请联系管理员续期",
                           "error_code": "tenant_suspended"})
        else:
            errors.append({"field": "tenant_code", "message": f"租户状态异常：{status}",
                           "error_code": "tenant_suspended"})

    # 6. 检查租户是否已过期（expire_at字段）
    expire_at = tenant.get("expire_at")
    if expire_at:
        try:
            expire_date = datetime.fromisoformat(expire_at.replace('Z', '+00:00'))
            if expire_date < datetime.now():
                errors.append({"field": "tenant_code", "message": "租户已过期，请联系管理员续期"})
        except Exception:
            # 日期解析失败，忽略过期检查
            pass

    # 7. 验证用户凭证（复用现有逻辑）
    user = None

    # 同时匹配 username 或 phone，避免用户名是 11 位数字时误识别
    # 同 phone/username 可能有多条记录（不同 tenant_id 的同号用户），
    # 必须显式排序否则 PostgreSQL 返回顺序不确定
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM users WHERE username = %s OR phone = %s ORDER BY created_at DESC LIMIT 1",
            (identifier, identifier)
        )
        row = cursor.fetchone()
        if row:
            user = dict(row)

    if not user:
        errors.append({"field": "identifier", "message": "用户不存在", "error_code": "unauthorized"})
    else:
        # 检查用户是否属于该租户
        user_tenant_id = user.get("tenant_id")
        if user_tenant_id != tenant["tenant_id"]:
            errors.append({"field": "identifier", "message": "该用户不属于此租户",
                           "error_code": "forbidden"})

        # 检查密码
        password_hash = user.get("password_hash")
        if not password_hash:
            errors.append({"field": "password", "message": "密码未设置，请使用忘记密码功能重置",
                           "error_code": "unauthorized"})
        elif not verify_password(body.password, password_hash):
            errors.append({"field": "password", "message": "手机号或密码有误",
                           "error_code": "unauthorized"})

    # 如果有错误，返回所有错误
    if errors:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="; ".join(e["message"] for e in errors),
                              login_method="password",
                              detail={"identifier": identifier, "tenant_code": tenant_code})
        # 响应级 error_code 取首个错误的机器可读码（前端按分支语义本地化）
        return UnifiedLoginResponse(success=False, errors=errors,
                                    error_code=errors[0].get("error_code"))

    # 8. 登录成功
    token = generate_token(user["user_id"])
    await record_behavior(request, BehaviorAction.LOGIN, user_id=user["user_id"],
                          user_role=user.get("role"), tenant_id=tenant["tenant_id"],
                          login_method="password",
                          detail={"identifier": identifier, "tenant_code": tenant_code})
    return UnifiedLoginResponse(
        success=True,
        token=token,
        user=get_user_info_with_admin(user),
        tenant_id=tenant["tenant_id"],
        redirect_url=f"/t/{tenant['tenant_id']}"
    )


@router.post("/phone/login")
async def phone_login(request: Request, body: PhoneLoginRequest):
    """手机号密码登录：仅验证真实密码"""
    from src.config.settings import settings

    # 登录速率限制（手机号 + IP 双维度）
    client_ip = request.client.host if request.client else "unknown"
    allowed, msg = check_login_rate_limit(body.phone)
    if not allowed:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False, error_msg=msg,
                              login_method="password", detail={"identifier": body.phone})
        return LoginResponse(success=False, message=msg, error_code="rate_limited")
    allowed, msg = check_login_rate_limit(client_ip)
    if not allowed:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False, error_msg=msg,
                              login_method="password", detail={"identifier": body.phone})
        return LoginResponse(success=False, message=msg, error_code="rate_limited")

    user = UserDB.get_by_phone(body.phone, bypass_cache=True)

    if not user:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="用户不存在",
                              login_method="password", detail={"identifier": body.phone})
        return LoginResponse(success=False, message="用户不存在", error_code="unauthorized")

    # 用户已存在
    password_hash = user.get("password_hash")

    if not password_hash:
        await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                              error_msg="密码未设置，请使用忘记密码功能重置",
                              login_method="password", detail={"identifier": body.phone})
        return LoginResponse(success=False, message="密码未设置，请使用忘记密码功能重置",
                             error_code="unauthorized")

    if verify_password(body.password, password_hash):
        token = generate_token(user["user_id"])
        await record_behavior(request, BehaviorAction.LOGIN, user_id=user["user_id"],
                              user_role=user.get("role"), login_method="password",
                              detail={"identifier": body.phone})
        return LoginResponse(
            success=True,
            token=token,
            user=get_user_info_with_admin(user)
        )
    await record_behavior(request, BehaviorAction.LOGIN_FAILED, success=False,
                          error_msg="手机号或密码有误",
                          login_method="password", detail={"identifier": body.phone})
    return LoginResponse(success=False, message="手机号或密码有误", error_code="unauthorized")


@router.post("/phone/code-login")
async def phone_code_login(http_request: Request, request: PhoneCodeLoginRequest):
    """手机号验证码登录：正常的短信验证码登录"""
    from src.config.settings import settings

    # 正常验证码校验流程
    if verify_sms_code(request.phone, request.code):
        user = UserDB.get_by_phone(request.phone)
        if user:
            token = generate_token(user["user_id"])
            await record_behavior(http_request, BehaviorAction.LOGIN,
                                  user_id=user["user_id"], user_role=user.get("role"),
                                  login_method="sms", detail={"identifier": request.phone})
            return LoginResponse(
                success=True,
                token=token,
                user=get_user_info_with_admin(user)
            )
        else:
            # 手机号不存在，自动注册
            user = UserDB.create(phone=request.phone)
            if user:
                token = generate_token(user["user_id"])
                await record_behavior(http_request, BehaviorAction.LOGIN,
                                      user_id=user["user_id"], user_role=user.get("role"),
                                      login_method="sms", detail={"identifier": request.phone})
                return LoginResponse(
                    success=True,
                    token=token,
                    user=get_user_info_with_admin(user)
            )
    await record_behavior(http_request, BehaviorAction.LOGIN_FAILED, success=False,
                          error_msg="验证码错误或已过期",
                          login_method="sms", detail={"identifier": request.phone})
    return LoginResponse(success=False, message="验证码错误或已过期，过期时间5分钟",
                         error_code="invalid_params")


@router.get("/me")
async def get_current_user_info(request: Request):
    """获取当前用户信息"""
    user = get_current_user(request)
    if user:
        # 判断是否为管理员
        admin_phones = getattr(settings, "admin", None)
        is_admin = False
        if admin_phones:
            phone_list = getattr(admin_phones, "phones", [])
            is_admin = user.get("phone", "") in phone_list

        return {
            "user_id": user["user_id"],
            "username": user["username"],
            "phone": user["phone"],
            "avatar_url": user.get("avatar_url"),
            "is_admin": is_admin,
            "must_change_password": bool(user.get("must_change_password")),
            "locale": user.get("locale"),
        }
    raise HTTPException(status_code=401, detail="未登录")


class UpdateProfileRequest(BaseModel):
    """更新用户资料请求"""
    username: Optional[str] = Field(None, description="显示名称")
    avatar_url: Optional[str] = Field(None, description="头像 URL")
    locale: Optional[str] = Field(None, description="用户显式语言偏好（zh-CN/en；NULL=清除偏好，跟随租户默认）")


@router.patch("/profile")
async def update_profile(
    request: Request,
    body: UpdateProfileRequest,
):
    """更新当前用户资料（显示名称、头像）"""
    current_user = get_current_user(request)
    if not current_user:
        raise HTTPException(status_code=401, detail="未登录")

    user_id = current_user["user_id"]
    updates = body.dict(exclude_unset=True)

    # locale 校验：仅接受支持的语言代码；显式传 null 清除偏好（跟随租户默认）
    if "locale" in updates:
        from src.core.i18n import normalize_locale
        requested = updates["locale"]
        if requested is not None:
            normalized = normalize_locale(requested)
            if not normalized:
                return {"success": False, "error_code": "invalid_params",
                        "error": "不支持的语言，仅支持 zh-CN / en"}
            updates["locale"] = normalized

    if not updates:
        return {"success": False, "error": "没有需要更新的字段"}

    success = UserDB.update_info(user_id, **updates)
    if success:
        # 清除缓存后重新获取用户信息
        invalidate_user_cache(user_id)
        updated_user = UserDB.get_by_id(user_id)
        await record_behavior(request, BehaviorAction.PROFILE_UPDATE, user_id=user_id,
                              resource_type=BehaviorResourceType.ACCOUNT, resource_id=user_id,
                              detail={"changed_fields": list(updates.keys())})
        return {
            "success": True,
            "message": "资料更新成功",
            "user": get_user_info_with_admin(updated_user),
        }
    await record_behavior(request, BehaviorAction.PROFILE_UPDATE, user_id=user_id,
                          resource_type=BehaviorResourceType.ACCOUNT, resource_id=user_id,
                          success=False, error_msg="更新失败",
                          detail={"changed_fields": list(updates.keys())})
    return {"success": False, "error": "更新失败"}


# ============== 忘记密码 ==============

import re


@router.post("/reset-password/send-code")
async def send_reset_password_code(http_request: Request, request: SendResetCodeRequest):
    """发送重置密码短信验证码（需先通过图形验证码）"""
    # 校验图形验证码
    if not verify_captcha(request.captcha_id, request.captcha_code):
        return {"success": False, "message": "图形验证码错误或已过期，过期时间5分钟"}

    # 校验手机号格式
    if len(request.phone) != 11 or not request.phone.isdigit():
        return {"success": False, "message": "手机号格式不正确"}

    # 检查用户是否存在（租户前台登录时优先按手机号+租户查找）
    if request.tenant_id:
        user = UserDB.get_by_phone_in_tenant(request.phone, request.tenant_id)
    else:
        user = None
    if not user:
        user = UserDB.get_by_phone(request.phone)
    if not user:
        return {"success": False, "message": "该手机号未注册"}

    # 发送短信验证码
    if send_sms_code(request.phone):
        # 防爆破观测：记录验证码发送事件（IP/UA 随事件入库）
        await record_behavior(http_request, BehaviorAction.VERIFY_CODE_SENT,
                              detail={"phone": request.phone})
        return {"success": True, "message": "验证码已发送", "expires_in": 300}
    return {"success": False, "message": "发送失败，请稍后重试"}


@router.post("/reset-password")
async def reset_password(http_request: Request, request: ResetPasswordRequest):
    """重置密码"""

    # 校验手机号格式
    if len(request.phone) != 11 or not request.phone.isdigit():
        return {"success": False, "message": "手机号格式不正确"}

    # 校验短信验证码
    if not verify_sms_code(request.phone, request.sms_code):
        await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, success=False,
                              error_msg="短信验证码错误或已过期",
                              resource_type=BehaviorResourceType.ACCOUNT,
                              detail={"phone": request.phone})
        return {"success": False, "message": "短信验证码错误或已过期，过期时间5分钟"}

    # 校验新密码是否符合规则
    password_rule = getattr(settings, "password_rule", r"^(?=.*[A-Za-z])(?=.*\d).{8,50}$")
    password_msg = getattr(settings, "password_msg", "长度8-50位，必须有字母+数字")

    if not re.match(password_rule, request.new_password):
        await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, success=False,
                              error_msg=f"密码不符合规则：{password_msg}",
                              resource_type=BehaviorResourceType.ACCOUNT,
                              detail={"phone": request.phone})
        return {"success": False, "message": f"密码不符合规则：{password_msg}"}

    # 更新用户密码（租户前台登录时优先按手机号+租户查找）
    if request.tenant_id:
        user = UserDB.get_by_phone_in_tenant(request.phone, request.tenant_id)
    else:
        user = None
    if not user:
        user = UserDB.get_by_phone(request.phone)
    if not user:
        await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, success=False,
                              error_msg="用户不存在",
                              resource_type=BehaviorResourceType.ACCOUNT,
                              detail={"phone": request.phone})
        return {"success": False, "message": "用户不存在"}

    # 更新密码
    new_password_hash = hash_password(request.new_password)
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET password_hash = %s, updated_at = CURRENT_TIMESTAMP WHERE user_id = %s",
                      (new_password_hash, user["user_id"]))
        conn.commit()

    # 清除用户缓存（密码变更）
    invalidate_user_cache(user["user_id"])
    await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, user_id=user["user_id"],
                          user_role=user.get("role"), tenant_id=request.tenant_id or user.get("tenant_id"),
                          resource_type=BehaviorResourceType.ACCOUNT, resource_id=user["user_id"],
                          detail={"phone": request.phone})
    return {"success": True, "message": "密码重置成功"}


class ChangePasswordRequest(BaseModel):
    """登录态修改本人密码"""
    old_password: str = Field(..., description="旧密码")
    new_password: str = Field(..., description="新密码")


@router.post("/change-password")
async def change_password(http_request: Request, request: ChangePasswordRequest):
    """登录态修改本人密码（不依赖短信，用于管理员重置后的强制改密与日常改密）

    成功后清除 must_change_password 标志；旧密码错误时拒绝并记审计。
    """
    user = get_current_user(http_request)
    if not user:
        return {"success": False, "message": "未登录或登录已过期", "error_code": "unauthorized"}

    # 重新查库取 password_hash（get_by_id 缓存不含该字段）
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE user_id = %s", (user["user_id"],))
        row = cursor.fetchone()
        full_user = dict(row) if row else None
    if not full_user or not full_user.get("password_hash"):
        return {"success": False, "message": "当前账号未设置密码，请联系企业管理员", "error_code": "unauthorized"}

    # 校验旧密码
    if not verify_password(request.old_password, full_user["password_hash"]):
        await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, success=False,
                              error_msg="旧密码错误",
                              resource_type=BehaviorResourceType.ACCOUNT,
                              detail={"user_id": user["user_id"]})
        return {"success": False, "message": "旧密码错误", "error_code": "unauthorized"}

    # 校验新密码规则（与 reset-password 同口径）
    password_rule = getattr(settings, "password_rule", r"^(?=.*[A-Za-z])(?=.*\d).{8,50}$")
    password_msg = getattr(settings, "password_msg", "长度8-50位，必须有字母+数字")
    if not re.match(password_rule, request.new_password):
        await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, success=False,
                              error_msg=f"密码不符合规则：{password_msg}",
                              resource_type=BehaviorResourceType.ACCOUNT,
                              detail={"user_id": user["user_id"]})
        return {"success": False, "message": f"密码不符合规则：{password_msg}", "error_code": "invalid_params"}

    # 新旧密码不能相同
    if verify_password(request.new_password, full_user["password_hash"]):
        return {"success": False, "message": "新密码不能与旧密码相同", "error_code": "invalid_params"}

    # 写入新密码并清除强制改密标志（内部同时清用户缓存）
    UserDB.change_password(user["user_id"], hash_password(request.new_password))

    await record_behavior(http_request, BehaviorAction.PASSWORD_CHANGE, user_id=user["user_id"],
                          user_role=full_user.get("role"), tenant_id=full_user.get("tenant_id"),
                          resource_type=BehaviorResourceType.ACCOUNT, resource_id=user["user_id"],
                          detail={"user_id": user["user_id"]})
    return {"success": True, "message": "密码修改成功"}


@router.post("/logout")
async def logout(request: Request):
    """登出"""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        # token 删除前验证一次拿 user_id（登出审计需要操作人身份）
        user_id = await asyncio.to_thread(verify_token, token, auto_refresh=False)
        await asyncio.to_thread(delete_token, token, notification_user_id=user_id,
                                notification_headers=request.headers)
        await record_behavior(request, BehaviorAction.LOGOUT, user_id=user_id)
    else:
        await record_behavior(request, BehaviorAction.LOGOUT, success=False,
                              error_msg="缺少 Authorization token")
    return {"success": True}