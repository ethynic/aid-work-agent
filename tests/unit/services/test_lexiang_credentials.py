"""乐享知识库租户级凭据单测：加密落库、脱敏视图、未绑定异常、解绑失效 token 缓存（全 mock）"""

import pytest

import src.services.lexiang_kb.credentials as cred_mod
from src.services.lexiang_kb.client import LexiangCredentials
from src.services.lexiang_kb.credentials import (
    CredentialsNotBoundError,
    delete_credentials,
    get_credentials,
    get_status,
    save_credentials,
    try_get_credentials,
)
from src.core.secret_crypto import decrypt_secret


class FakeCredentialDB:
    def __init__(self):
        self.store = {}

    def upsert(self, tenant_id, record):
        self.store[tenant_id] = dict(record, status="active")

    def get(self, tenant_id):
        return self.store.get(tenant_id)

    def delete(self, tenant_id):
        return self.store.pop(tenant_id, None) is not None

    def mark_expired(self, tenant_id):
        if tenant_id in self.store:
            self.store[tenant_id]["status"] = "expired"


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.deleted = []

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value

    def delete(self, key):
        self.deleted.append(key)
        return self.store.pop(key, None) is not None


@pytest.fixture
def env(monkeypatch):
    db = FakeCredentialDB()
    redis = FakeRedis()
    monkeypatch.setattr(cred_mod, "LxkbCredentialDB", db)
    # 同步缓存删除走 src.core.redis_client 单例
    import src.core.redis_client as rc_mod

    monkeypatch.setattr(rc_mod, "redis_client", redis, raising=False)

    class Env:
        pass

    e = Env()
    e.db = db
    e.redis = redis
    return e


def test_save_and_get_roundtrip(env):
    save_credentials("t1", "ak-1", "sk-secret-value")
    row = env.db.store["t1"]
    # 加密落库：密文不含明文
    assert "sk-secret-value" not in row["app_secret_enc"]
    assert decrypt_secret(row["app_secret_enc"]).decode() == "sk-secret-value"

    creds = get_credentials("t1")
    assert isinstance(creds, LexiangCredentials)
    assert creds.app_key == "ak-1"
    assert creds.app_secret == "sk-secret-value"


def test_save_invalidates_token_cache(env):
    env.redis.store["lxkb_token:t1"] = '{"access_token":"old"}'
    save_credentials("t1", "ak-1", "sk-1")
    assert "lxkb_token:t1" in env.redis.deleted
    assert "lxkb_token:t1" not in env.redis.store


def test_get_not_bound(env):
    with pytest.raises(CredentialsNotBoundError):
        get_credentials("t-none")
    assert try_get_credentials("t-none") is None


def test_get_expired_raises(env):
    save_credentials("t1", "ak-1", "sk-1")
    env.db.store["t1"]["status"] = "expired"
    with pytest.raises(CredentialsNotBoundError):
        get_credentials("t1")


def test_status_masks_secret(env):
    assert get_status("t1") == {"bound": False, "status": "none"}
    save_credentials("t1", "ak-abcdef1234", "sk-1")
    status = get_status("t1")
    assert status["bound"] is True
    # 脱敏视图：不出现完整 AppKey
    assert "sk-1" not in str(status)
    assert "ak-abcdef1234" not in status["app_key_masked"]


def test_delete_removes_token_cache(env):
    save_credentials("t1", "ak-1", "sk-1")
    env.redis.store["lxkb_token:t1"] = '{"access_token":"old"}'
    assert delete_credentials("t1") is True
    assert "t1" not in env.db.store
    assert "lxkb_token:t1" not in env.redis.store
    assert delete_credentials("t1") is False
