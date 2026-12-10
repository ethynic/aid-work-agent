"""乐享知识库租户级凭据存取（tenant_id 维度，AppSecret Fernet 加密落库）

安全约束：
- AppSecret 加密存储（src/core/secret_crypto），任何 API 响应不得返回明文或密文，
  仅返回脱敏视图（mask_value）
- 绑定入口限租户管理员（API 层校验）；凭据保存/解绑时主动失效 token 缓存
  （AK/SK 轮换后旧 token 不沿用）
"""

from typing import Any, Dict, Optional

from loguru import logger

from src.core.secret_crypto import decrypt_secret, encrypt_secret, mask_value
from src.db.lxkb_import import LxkbCredentialDB

from .client import LexiangCredentials


class CredentialsNotBoundError(Exception):
    """当前租户未绑定乐享知识库凭据。"""


def save_credentials(tenant_id: str, app_key: str, app_secret: str) -> None:
    """保存/更新租户凭据（UPSERT，恢复 status=active），并失效 token 缓存。"""
    record = {
        "app_key": app_key.strip(),
        "app_secret_enc": encrypt_secret(app_secret.strip()),
    }
    LxkbCredentialDB.upsert(tenant_id, record)
    logger.info(f"乐享知识库凭据已保存 tenant_id={tenant_id} app_key={mask_value(record['app_key'])}")
    # AK/SK 可能已轮换：旧 token 不沿用（同步 DEL 很快，直接执行）
    _invalidate_token_cache_sync(tenant_id)


def _invalidate_token_cache_sync(tenant_id: str) -> None:
    try:
        from src.core.redis_client import redis_client
        from src.core.cache_utils import CacheKeys

        redis_client.delete(f"{CacheKeys.LXKB_TOKEN}:{tenant_id}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"乐享 token 缓存同步删除失败（等待 TTL 过期兜底）: {e}")


def get_credentials(tenant_id: str) -> LexiangCredentials:
    """读取凭据（解密）。未绑定/失效抛 CredentialsNotBoundError，调用方引导绑定。"""
    row = LxkbCredentialDB.get(tenant_id)
    if not row:
        raise CredentialsNotBoundError("尚未绑定乐享知识库凭据")
    if row.get("status") != "active":
        raise CredentialsNotBoundError("乐享知识库凭据已失效，请重新绑定")
    try:
        app_secret = decrypt_secret(row["app_secret_enc"]).decode("utf-8")
    except ValueError as e:
        logger.error(f"乐享知识库凭据解密失败 tenant_id={tenant_id}: {e}")
        raise CredentialsNotBoundError("凭据解密失败，请重新绑定")
    return LexiangCredentials(app_key=row["app_key"], app_secret=app_secret)


def try_get_credentials(tenant_id: str) -> Optional[LexiangCredentials]:
    """不抛版读取：未绑定/失效返回 None。"""
    try:
        return get_credentials(tenant_id)
    except CredentialsNotBoundError:
        return None


def get_status(tenant_id: str) -> Dict[str, Any]:
    """脱敏状态视图（前端绑定卡片）。"""
    row = LxkbCredentialDB.get(tenant_id)
    if not row:
        return {"bound": False, "status": "none"}
    return {
        "bound": True,
        "status": row.get("status") or "active",
        "app_key_masked": mask_value(row["app_key"]),
        "updated_at": row.get("updated_at").isoformat() if row.get("updated_at") else None,
    }


def delete_credentials(tenant_id: str) -> bool:
    deleted = LxkbCredentialDB.delete(tenant_id)
    if deleted:
        logger.info(f"乐享知识库凭据已解绑 tenant_id={tenant_id}")
        _invalidate_token_cache_sync(tenant_id)
    return deleted
