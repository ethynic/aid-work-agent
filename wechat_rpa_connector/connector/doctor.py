"""connector doctor 自检 CLI（设计 §3.4）。

检查项：引导文件、连接器主机拓扑（聊天库/密钥文件存在与权限）、密钥 HMAC 验证
（调 vendor/wx_key_validate.py）、监控器状态（水位表/last_error/新鲜度）、
desktop API 探活（经平台绑定详情的 selkies_endpoint）、磁盘水位。
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import bootstrap as bootstrap_mod
from .config import VENDOR_DIR

DISK_WARN_BYTES = 10 * 1024 ** 3
FRESH_SEC = 300


def dir_size_bytes(path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def check_bootstrap(settings):
    issues = []
    binds = []
    try:
        binds = bootstrap_mod.load(settings.data_dir)
        if not binds:
            issues.append(("WARN", "引导文件为空，无绑定"))
    except Exception as e:
        issues.append(("FAIL", "引导文件加载失败: %s" % e))
    return binds, issues


def check_topology(entry):
    issues, info = [], {}
    local = entry.get("local") or {}
    db = local.get("db_storage") or ""
    keys = local.get("keys_file") or ""
    if not db or not Path(db).is_dir():
        issues.append(("FAIL", "db_storage 不存在: %s" % (db or "<未配置>")))
    else:
        info["db_storage_size_gb"] = round(dir_size_bytes(db) / 1024 ** 3, 2)
        if dir_size_bytes(db) > DISK_WARN_BYTES:
            issues.append(("WARN", "聊天库目录超过磁盘水位 %.1fGB" % info["db_storage_size_gb"]))
    if not keys or not Path(keys).is_file():
        issues.append(("FAIL", "keys_file 不存在: %s" % (keys or "<未配置>")))
    else:
        mode = os.stat(keys).st_mode & 0o777
        if mode != 0o600:
            issues.append(("WARN", "密钥文件权限 %o 非 600" % mode))
    return issues, info


def check_keys_hmac(entry, db_root=None):
    """调 wx_key_validate.py 做密钥↔库配对（HMAC 判据），返回 (issues, summary)。"""
    keys = (entry.get("local") or {}).get("keys_file") or ""
    db = db_root or (entry.get("local") or {}).get("db_storage") or ""
    if not keys or not db:
        return [("FAIL", "密钥 HMAC 验证缺少 keys_file/db_storage")], {}
    cmd = [sys.executable, "-I", str(VENDOR_DIR / "wx_key_validate.py"),
           "--dbroot", db, "--keys", keys]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
    except Exception as e:
        return [("FAIL", "密钥验证执行失败: %s" % e)], {}
    if proc.returncode != 0:
        return [("FAIL", "密钥验证退出码 %s: %s" % (proc.returncode,
                proc.stderr.decode(errors="replace")[:200]))], {}
    try:
        data = json.loads(proc.stdout.decode())
    except ValueError:
        return [("FAIL", "密钥验证输出非 JSON")], {}
    dbs = data.get("databases") or {}
    unmatched = data.get("unmatched_dbs") or []
    summary = {"matched_dbs": len(dbs), "unmatched_dbs": len(unmatched)}
    issues = []
    if not dbs:
        issues.append(("FAIL", "无任何库与密钥配对成功（密钥文件或库路径错误）"))
    elif unmatched:
        issues.append(("WARN", "%d 个加密库未配对到密钥（库未打开时属正常）" % len(unmatched)))
    return issues, summary


def check_monitor_status(settings, bind_id):
    path = settings.status_dir / ("monitor_%s.json" % bind_id)
    if not path.exists():
        return [("WARN", "监控器状态文件不存在（监控器未运行或刚启动）")], {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [("FAIL", "监控器状态文件损坏: %s" % e)], {}
    issues, summary = [], {}
    summary["rounds"] = data.get("rounds", 0)
    summary["baseline_ready"] = bool(data.get("baseline_ready"))
    summary["tables"] = len(data.get("tables") or {})
    summary["status_age_sec"] = int(time.time() - (data.get("ts") or 0))
    if data.get("last_error"):
        issues.append(("WARN", "监控器最近错误: %s" % data["last_error"]))
    if summary["status_age_sec"] > FRESH_SEC:
        issues.append(("WARN", "监控器状态已 %ss 未刷新（进程可能卡死）" % summary["status_age_sec"]))
    return issues, summary


def probe_desktop_api(endpoint, timeout=5.0):
    """desktop API 探活：任意 HTTP 响应（含 4xx）即端口存活。"""
    import urllib.request
    try:
        req = urllib.request.Request(endpoint, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.status
    except Exception as e:
        code = getattr(e, "code", None)
        if code is not None:
            return True, code  # 有 HTTP 响应即存活
        return False, str(e)


def run_doctor(settings, bind_id=None, check_keys=False, as_json=False) -> int:
    """执行诊断，返回退出码（0=无 FAIL）。"""
    report = {"checks": [], "exit": "ok"}
    binds, issues = check_bootstrap(settings)
    for level, msg in issues:
        report["checks"].append({"check": "bootstrap", "level": level, "detail": msg})

    selected = [b for b in binds if (not bind_id or b["bind_id"] == bind_id)]
    if bind_id and not selected:
        report["checks"].append({"check": "bootstrap", "level": "FAIL",
                                 "detail": "bind_id 不存在: %s" % bind_id})

    has_fail = any(c["level"] == "FAIL" for c in report["checks"])
    for entry in selected:
        bid = entry["bind_id"]
        issues, info = check_topology(entry)
        for level, msg in issues:
            report["checks"].append({"check": "topology:%s" % bid, "level": level, "detail": msg})
        report.setdefault("binds", {})[bid] = info
        has_fail = has_fail or any(i[0] == "FAIL" for i in issues)

        if check_keys:
            issues, summary = check_keys_hmac(entry)
            for level, msg in issues:
                report["checks"].append({"check": "keys:%s" % bid, "level": level, "detail": msg})
            report["binds"][bid].update(summary)

        issues, summary = check_monitor_status(settings, bid)
        for level, msg in issues:
            report["checks"].append({"check": "monitor:%s" % bid, "level": level, "detail": msg})
        report["binds"][bid].update(summary)

    if as_json:
        report["exit"] = "fail" if has_fail else "ok"
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for c in report["checks"]:
            print("[%s] %s: %s" % (c["level"], c["check"], c["detail"]))
        for bid, info in report.get("binds", {}).items():
            print("bind %s: %s" % (bid, json.dumps(info, ensure_ascii=False)))
        print("doctor: %s" % ("FAIL" if has_fail else "OK"))
    return 1 if has_fail else 0
