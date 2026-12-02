"""
SaaS 数字员工授权 API

路由：/api/saas/permissions/*
- 平台管理员：设置/获取租户级数字员工授权（通过订阅管理）
- 租户管理员：设置/获取用户级数字员工授权
- 普通用户：获取自身可使用的数字员工列表
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import List, Dict, Any
from loguru import logger

from src.saas.api.tenant_auth import get_current_admin, require_admin
from src.saas.db.permission_db import UserAgentPermissionDB
from src.saas.db.subscription_db import SubscriptionDB
from src.saas.models.enums import BehaviorAction, BehaviorResourceType
from src.saas.permissions.checker import (
    get_allowed_agent_ids_for_user,
    expand_with_tenant_instances,
)
from src.services.behavior_log import audit_action
from src.db.database import get_db_connection
from src.core.agent import master_agent
from src.saas.services.tenant_agent_instance_service import (
    apply_direct_customization_overrides,
    build_tenant_instance_items,
)


router = APIRouter(prefix="/api/saas/permissions", tags=["SaaS 数字员工授权"])


# ============== 请求模型 ==============

class SetTenantAgentPermissionsRequest(BaseModel):
    agent_ids: List[str]
    agent_quotas: Dict[str, int] = Field(default_factory=dict, description="每个数字员工的实例配额，未指定的默认为1")


class SetUserAgentPermissionsRequest(BaseModel):
    agent_ids: List[str]


# ============== 平台管理员接口 ==============

@router.get("/tenant/{tenant_id}/agents")
def get_tenant_agent_permissions(request: Request, tenant_id: str):
    """获取租户当前授权的数字员工列表（仅平台管理员）"""
    admin = require_admin(request)
    if not admin or admin.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="无权限")

    # 获取 registry 中实际存在的数字员工 ID 列表
    registry = master_agent.subagent_registry
    available_agent_ids = set()
    if registry:
        registry.load_from_db()
        items = registry.get_all_subagents_with_type()
        available_agent_ids = {item["agent_id"] for item in items}
    # 主智能体始终可用
    available_agent_ids.add("main")

    with get_db_connection() as conn:
        cursor = conn.cursor()
        # 获取所有有效订阅的 agent_id 和 instance_quota
        cursor.execute("""
            SELECT DISTINCT subagent_type, instance_quota
            FROM subscriptions
            WHERE tenant_id = %s
              AND status = 'active'
              AND starts_at <= CURRENT_TIMESTAMP
              AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
            ORDER BY subagent_type
        """, (tenant_id,))
        rows = cursor.fetchall()
        # 只保留在 registry 中实际存在的数字员工，避免已删除/禁用的影响计数
        allowed = [row["subagent_type"] for row in rows if row["subagent_type"] in available_agent_ids]
        count = len(allowed)
        agent_quotas = {row["subagent_type"]: row["instance_quota"] for row in rows if row["subagent_type"] in available_agent_ids}
        return {
            "success": True,
            "data": {
                "agent_ids": allowed,
                "count": count,
                "agent_quotas": agent_quotas
            }
        }


@router.post("/tenant/{tenant_id}/agents")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.TENANT, id_arg="tenant_id")
def set_tenant_agent_permissions(request: Request, tenant_id: str, body: SetTenantAgentPermissionsRequest):
    """设置租户授权的数字员工列表（仅平台管理员）"""
    admin = require_admin(request)
    if not admin or admin.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="无权限")

    with get_db_connection() as conn:
        SubscriptionDB.set_tenant_subscriptions(conn, tenant_id, body.agent_ids, body.agent_quotas)

    return {
        "success": True,
        "message": f"已设置租户 {tenant_id} 数字员工授权，共 {len(body.agent_ids)} 个"
    }


@router.get("/available-agents")
def get_all_available_agents(request: Request):
    """获取所有可用数字员工供选择（仅平台管理员）"""
    admin = require_admin(request)
    if not admin or admin.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="无权限")

    registry = master_agent.subagent_registry
    if not registry:
        return {
            "success": True,
            "data": []
        }

    # 多 worker 部署时从 DB 刷新定制 subagent
    registry.load_from_db()

    items = registry.get_all_subagents_with_type()
    # 整理为下拉选择需要的格式
    result = [
        {
            "agent_id": item["agent_id"],
            "name": item["name"],
            "description": item.get("description", ""),
            "type": item["type"]
        }
        for item in items
    ]

    # 添加主智能体（CEO智能体）作为可授权选项
    result.append({
        "agent_id": "main",
        "name": "CEO智能体",
        "description": "系统主智能体，具备通用能力和工具",
        "type": "builtin"
    })

    return {
        "success": True,
        "data": sorted(result, key=lambda x: x["name"])
    }


# ============== 租户管理员接口 ==============

@router.get("/user/{user_id}/agents")
def get_user_agent_permissions(request: Request, user_id: str):
    """获取用户当前授权的数字员工列表（仅租户管理员）"""
    admin = require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="无权限")

    with get_db_connection() as conn:
        allowed = UserAgentPermissionDB.get_allowed_agents(conn, user_id)
        count = len(allowed)
        return {
            "success": True,
            "data": {
                "agent_ids": allowed,
                "count": count
            }
        }


@router.post("/user/{user_id}/agents")
@audit_action(BehaviorAction.UPDATE, BehaviorResourceType.TENANT_USER, id_arg="user_id")
def set_user_agent_permissions(request: Request, user_id: str, body: SetUserAgentPermissionsRequest):
    """设置用户授权的数字员工列表（仅租户管理员）"""
    admin = require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="无权限")

    tenant_id = admin.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=400, detail="租户ID不存在")

    # 确保所有授权的agent_id都在租户授权范围内
    with get_db_connection() as conn:
        tenant_allowed = set(SubscriptionDB.get_allowed_subagent_types(conn, tenant_id))
        # 展开本租户副本实例（副本实例是运行时实例，不在订阅基础列表内，
        # 不展开会把用户勾选的副本实例当越权过滤掉）
        tenant_allowed = set(expand_with_tenant_instances(tenant_id, list(tenant_allowed)))
        # 过滤掉超出租户范围的
        valid_agent_ids = [aid for aid in body.agent_ids if aid in tenant_allowed]

        if len(valid_agent_ids) != len(body.agent_ids):
            logger.warning(f"Filtered out agents not in tenant allowance: user={user_id}, tenant={tenant_id}")

        UserAgentPermissionDB.set_permissions(conn, user_id, tenant_id, valid_agent_ids)

    return {
        "success": True,
        "message": f"已设置用户 {user_id} 数字员工授权，共 {len(valid_agent_ids)} 个"
    }


@router.get("/tenant/available-user-agents")
def get_tenant_available_user_agents(request: Request):
    """获取租户授权范围内的所有数字员工供用户授权选择（仅租户管理员）"""
    admin = require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="无权限")

    tenant_id = admin.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=400, detail="租户ID不存在")

    registry = master_agent.subagent_registry
    if not registry:
        return {
            "success": True,
            "data": []
        }

    # 多 worker 部署时从 DB 刷新定制 subagent
    registry.load_from_db()

    with get_db_connection() as conn:
        tenant_allowed = set(SubscriptionDB.get_allowed_subagent_types(conn, tenant_id))

    all_items = registry.get_all_subagents_with_type()
    result = [
        {
            "agent_id": item["agent_id"],
            "name": item["name"],
            "description": item.get("description", ""),
            "type": item["type"]
        }
        for item in all_items
        if item["agent_id"] in tenant_allowed
    ]

    # 追加本租户副本实例列表项（副本实例是运行时实例，不在 registry，须显式补入才可选授权）
    result.extend(build_tenant_instance_items(tenant_id, tenant_allowed))
    # 直用实例行不产生新条目，但显示名/简介覆盖需反映到对应基础员工
    result = apply_direct_customization_overrides(tenant_id, result)

    # 如果租户有主智能体授权，添加到列表中
    if "main" in tenant_allowed:
        result.append({
            "agent_id": "main",
            "name": "CEO智能体",
            "description": "系统主智能体，具备通用能力和工具",
            "type": "builtin"
        })

    return {
        "success": True,
        "data": sorted(result, key=lambda x: x["name"])
    }


# ============== 所有用户接口 ==============

@router.get("/my/allowed-agents")
def get_my_allowed_agents(request: Request):
    """获取当前登录用户可使用的数字员工列表"""
    # 使用 require_admin 而不是 get_current_admin，这样才能正确处理 X-Tenant-Id Header
    # 平台管理员通过 X-Tenant-Id 代管理租户时，tenant_id 会被正确设置
    user = require_admin(request)

    allowed_ids = get_allowed_agent_ids_for_user(user)

    # 返回智能体列表（原租户模式分支，现无模式区分）
    # TODO: 临时修改 - 屏蔽实例并发控制
    # 租户模式下本应返回实例列表，暂时改为返回智能体列表（不包含instance_id等实例字段）
    # 未来需要恢复为返回实例列表，以支持实例并发控制

    # 租户模式：改为返回智能体列表（模仿演示模式逻辑）
    registry = master_agent.subagent_registry
    if not registry:
        return {
            "success": True,
            "data": []
        }

    # 多 worker 部署时从 DB 刷新定制 subagent
    registry.load_from_db()

    all_items = registry.get_all_subagents_with_type()
    result = []
    for item in all_items:
        if item["agent_id"] in allowed_ids:
            # 返回智能体基本信息，不包含实例相关字段
            agent_info = {
                "agent_id": item["agent_id"],
                "name": item["name"],
                "description": item.get("description", ""),
                "name_i18n": item.get("name_i18n"),
                "description_i18n": item.get("description_i18n"),
                "type": item.get("type", "custom"),
                "business_pages": item.get("business_pages", []),
                # 不包含 instance_id, instance_name, display_name 等实例字段
            }
            # 透传 Phase 1.5 声明式 UI 字段
            if item.get("chat_toolbar"):
                agent_info["chat_toolbar"] = item["chat_toolbar"]
            if item.get("upload_accept"):
                agent_info["upload_accept"] = item["upload_accept"]
            result.append(agent_info)

    # 追加本租户副本实例列表项（副本实例是运行时实例，不在 registry，须显式补入，
    # 否则新会话页看不到已复制/已授权的副本实例）
    result.extend(build_tenant_instance_items(user.get("tenant_id"), allowed_ids))
    # 直用实例行不产生新条目，但显示名/简介覆盖需反映到对应基础员工，
    # 否则新会话页仍显示父定义名称/简介
    result = apply_direct_customization_overrides(user.get("tenant_id"), result)

    # 如果主智能体在允许列表中，添加到结果中
    if "main" in allowed_ids:
        result.append({
            "agent_id": "main",
            "name": "CEO智能体",
            "description": "系统主智能体，具备通用能力和工具",
            "name_i18n": {"zh-CN": "CEO智能体", "en": "CEO Agent"},
            "description_i18n": {
                "zh-CN": "系统主智能体，具备通用能力和工具",
                "en": "System main agent with general-purpose capabilities and tools",
            },
            "type": "builtin",
            "business_pages": []
        })

    return {
        "success": True,
        "data": sorted(result, key=lambda x: x["name"]),
        "count": len(result)
    }
