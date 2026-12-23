"""引导文件：连接器本地最小凭据 [{bind_id, connector_token, local{...}}]。

设计 §3.5：连接器零业务配置持久化，业务配置（监控对象/触发模式等）由平台下发；
`local` 仅承载连接器主机拓扑（聊天库路径、密钥文件、账号标识），平台不可知。
文件权限强制 0600；token 明文仅存此文件，禁止入库/入代码/进日志。
"""

import json
import os
import tempfile
from pathlib import Path

BOOTSTRAP_FILENAME = "bootstrap.json"
REQUIRED_FIELDS = ("bind_id", "connector_token")
LOCAL_FIELDS = ("db_storage", "keys_file")


class BootstrapError(Exception):
    pass


def _validate_entry(entry):
    if not isinstance(entry, dict):
        raise BootstrapError("引导条目必须是对象: %r" % (type(entry).__name__,))
    for f in REQUIRED_FIELDS:
        if not entry.get(f):
            raise BootstrapError("引导条目缺少必填字段: %s" % f)
    local = entry.get("local") or {}
    if not isinstance(local, dict):
        raise BootstrapError("local 必须是对象")
    for f in LOCAL_FIELDS:
        if local.get(f) and not isinstance(local[f], str):
            raise BootstrapError("local.%s 必须是字符串" % f)
    return entry


def load(data_dir) -> list:
    """加载引导文件（不存在返回空列表）；权限不足 0600 时自动收紧。"""
    path = Path(data_dir) / BOOTSTRAP_FILENAME
    if not path.exists():
        return []
    _enforce_mode(path, 0o600)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise BootstrapError("引导文件 JSON 解析失败: %s" % e) from e
    if not isinstance(data, list):
        raise BootstrapError("引导文件必须是条目数组")
    seen = set()
    for entry in data:
        _validate_entry(entry)
        if entry["bind_id"] in seen:
            raise BootstrapError("引导文件存在重复 bind_id: %s" % entry["bind_id"])
        seen.add(entry["bind_id"])
    return data


def save(data_dir, entries) -> None:
    """原子写引导文件，权限 0600。"""
    for entry in entries:
        _validate_entry(entry)
    path = Path(data_dir) / BOOTSTRAP_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".bootstrap.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def add(data_dir, bind_id, connector_token, db_storage=None, keys_file=None,
        account_wxid=None, account_name=None, desktop_api_base=None,
        selkies_user=None, selkies_password=None) -> dict:
    entries = load(data_dir)
    entry = {
        "bind_id": bind_id,
        "connector_token": connector_token,
        "local": {
            "db_storage": db_storage or "",
            "keys_file": keys_file or "",
            "account_wxid": account_wxid or "",
            "account_name": account_name or "",
            "desktop_api_base": desktop_api_base or "",
            "selkies_user": selkies_user or "",
            "selkies_password": selkies_password or "",
        },
    }
    for i, e in enumerate(entries):
        if e["bind_id"] == bind_id:
            entries[i] = entry
            break
    else:
        entries.append(entry)
    save(data_dir, entries)
    return entry


def remove(data_dir, bind_id) -> bool:
    """删除引导条目。返回是否删除了条目（不存在返回 False）。"""
    entries = load(data_dir)
    kept = [e for e in entries if e["bind_id"] != bind_id]
    if len(kept) == len(entries):
        return False
    save(data_dir, kept)
    return True


def get(data_dir, bind_id):
    for e in load(data_dir):
        if e["bind_id"] == bind_id:
            return e
    return None


def _enforce_mode(path: Path, mode: int) -> None:
    try:
        cur = path.stat().st_mode & 0o777
        if cur != mode:
            os.chmod(path, mode)
    except OSError:
        pass
