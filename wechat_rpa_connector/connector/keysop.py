"""密钥操作：被动扫描包装、HMAC 验证、静态加密保管（AES-256-GCM）。

密钥纪律（设计 §9.3）：密钥 JSON 不入库/入代码/进日志；静态落盘默认加密
（WRCKEY1 容器格式），口令经 WRC_KEYS_PASSPHRASE 注入，不落命令行参数。
分发 SOP 见 README「密钥保管与分发」。
"""

import hashlib
import os
import secrets
import subprocess
import sys
from pathlib import Path

from .config import VENDOR_DIR

MAGIC = b"WRCKEY1"


class KeysOpError(Exception):
    pass


def scan_keys(db_storage, out_path, truth_path=None, timeout=600):
    """跑 vendor/passive_scan_poc.py，密钥映射 JSON 落盘 out_path（0600）。

    返回 (returncode, stderr_tail)。需要在具备 SYS_PTRACE + --pid=container: 的
    sidecar 容器中运行（部署 SOP），连接器容器自身不带该权限。
    """
    cmd = [sys.executable, "-I", str(VENDOR_DIR / "passive_scan_poc.py"), db_storage,
           "--json-out", out_path]
    if truth_path:
        cmd.insert(3, truth_path)  # 位置参数：db_storage truth --json-out out
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode == 0:
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
    return proc.returncode, proc.stderr.decode(errors="replace")[-500:]


def validate_keys(db_root, keys_path, timeout=120):
    """调 vendor/wx_key_validate.py，返回解析后的 JSON（databases/keys/unmatched_dbs）。"""
    cmd = [sys.executable, "-I", str(VENDOR_DIR / "wx_key_validate.py"),
           "--dbroot", db_root, "--keys", keys_path]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise KeysOpError("密钥验证失败 exit=%s: %s" % (
            proc.returncode, proc.stderr.decode(errors="replace")[-300:]))
    import json
    try:
        return json.loads(proc.stdout.decode())
    except ValueError as e:
        raise KeysOpError("密钥验证输出非 JSON: %s" % e) from e


# ---- 静态加密保管 ----

def _derive(passphrase: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase, salt, 200_000, dklen=32)


def encrypt_file(src, dst, passphrase) -> None:
    """明文密钥 JSON → WRCKEY1 加密容器（AES-256-GCM，PBKDF2 派生）。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:  # pragma: no cover
        raise KeysOpError("需要 cryptography 库") from e
    if not passphrase:
        raise KeysOpError("缺少口令（WRC_KEYS_PASSPHRASE）")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = _derive(passphrase.encode(), salt)
    ct = AESGCM(key).encrypt(nonce, Path(src).read_bytes(), None)
    out = Path(dst)
    out.write_bytes(MAGIC + salt + nonce + ct)
    os.chmod(out, 0o600)


def decrypt_file(src, dst, passphrase) -> None:
    """WRCKEY1 容器 → 明文 JSON（dst 建议 tmpfs，0600）。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:  # pragma: no cover
        raise KeysOpError("需要 cryptography 库") from e
    if not passphrase:
        raise KeysOpError("缺少口令（WRC_KEYS_PASSPHRASE）")
    raw = Path(src).read_bytes()
    if not raw.startswith(MAGIC):
        raise KeysOpError("不是 WRCKEY1 加密容器")
    salt, nonce, ct = raw[7:23], raw[23:35], raw[35:]
    key = _derive(passphrase.encode(), salt)
    plain = AESGCM(key).decrypt(nonce, ct, None)
    out = Path(dst)
    out.write_bytes(plain)
    os.chmod(out, 0o600)
