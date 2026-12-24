#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""收件域名有效性探测（MX 硬闸）—— 纯标准库，自包含，无第三方依赖。

⚠ 双技能一致副本（同 email_rules.py 惯例）：b2b-email-sender 与
b2b-lead-research 的 scripts/ 下各有一份 byte 级相同的 recipient_check.py，
修改任一侧必须同步另一侧；一致性由 tests/unit/test_ai_lead_gen_skill.py
的 test_recipient_check_copies_identical 守护。

判定口径（fail-open —— 宁可漏放一封退信，不可误杀一个有效域名）：
  ok      —— 有 MX 记录；或无 MX（NODATA 可信）但有 A/AAAA（RFC 5321 fallback）
  invalid —— MX 无记录（NODATA / NXDOMAIN 可信）且 A/AAAA 也无记录或 NXDOMAIN
  unknown —— DNS 查询故障（超时 / SERVFAIL / 响应畸形），不判死

与 domain_check.py 的区别：domain_check 查「发件域名」的健康度（SPF/DKIM/DMARC），
本模块只回答一个问题——收件域名能不能收到信。复用其 UDP DNS 查询思路，
但为可镜像性自包含一份精简实现。

缓存：JSON 文件（建议 {campaign}/logs/mx_cache.json，入库与发送两侧共用）
  ok      —— TTL 7 天（DNS 记录不会频繁变化）
  invalid —— TTL 24 小时（防 DNS 污染误判长期固化，次日自动重探）
  unknown —— TTL 1 小时（故障短缓存，避免批量导入反复打超时 DNS）
"""

import json
import os
import socket
import struct
import time
from datetime import datetime, timedelta
from pathlib import Path

# 与 domain_check.py 同一组公共 resolver：办公内网的自建 DNS 对公网域名
# 常返回陈旧 NODATA，直连公共权威可把「查不到」误判压到最低。
PUBLIC_RESOLVERS = ["223.5.5.5", "8.8.8.8", "1.1.1.1"]
DNS_TIMEOUT = 8.0

TTL_OK = 7 * 24 * 3600
TTL_INVALID = 24 * 3600   # invalid 短于 ok：DNS 污染误判不固化过久，24h 后自动重探
TTL_UNKNOWN = 3600

# 域名级退信拉黑：同一域名 24h 内硬退达到阈值 -> 整域进 unsubscribed.csv
BOUNCE_BLOCK_THRESHOLD = 2
BOUNCE_WINDOW_HOURS = 24
BOUNCE_DOMAINS_FILE = "bounce_domains.json"

_DNS_TYPES = {"A": 1, "AAAA": 28, "MX": 15}
_DNS_CLASS_IN = 1


def _skip_name(data, off):
    while True:
        ln = data[off]
        if ln == 0:
            return off + 1
        if ln & 0xC0 == 0xC0:
            return off + 2
        off += 1 + ln


def _read_name(data, off):
    labels, jumped, final = [], False, off
    for _ in range(64):
        ln = data[off]
        if ln == 0:
            if not jumped:
                final = off + 1
            return ".".join(labels) or ".", final
        if ln & 0xC0 == 0xC0:
            ptr = ((ln & 0x3F) << 8) | data[off + 1]
            if not jumped:
                final = off + 2
            jumped = True
            off = ptr
            continue
        labels.append(data[off + 1:off + 1 + ln].decode("ascii", "replace"))
        off += 1 + ln
    return ".".join(labels), final


def _dns_query_udp(name, qtype, resolver, timeout=DNS_TIMEOUT):
    """UDP DNS 查询，返回 (记录列表, 错误)。

    错误约定：'' = 干净无记录（NODATA，可采信为不存在）；
    含 'NXDOMAIN' = 名字不存在；其他 = 查询故障（不可判缺失）。
    """
    try:
        qt = _DNS_TYPES[qtype.upper()]
    except KeyError:
        return [], f"不支持的类型 {qtype}"
    txid = 0x3412
    pkt = struct.pack(">HHHHHH", txid, 0x0100, 1, 0, 0, 0)
    for label in [l for l in name.split(".") if l]:
        try:
            pkt += bytes([len(label)]) + label.encode("ascii")
        except UnicodeEncodeError:
            return [], "域名含非 ASCII 字符"
    pkt += b"\x00" + struct.pack(">HH", qt, _DNS_CLASS_IN)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        s.sendto(pkt, (resolver, 53))
        data, _ = s.recvfrom(4096)
        s.close()
    except socket.timeout:
        return [], "DNS 超时"
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}: {str(e)[:50]}"
    if len(data) < 12:
        return [], "响应过短"
    rid, flags, qd, an, _ns, _ar = struct.unpack(">HHHHHH", data[:12])
    rcode = flags & 0x000F
    if rid != txid:
        return [], "事务ID不匹配"
    if rcode == 3:
        return [], "NXDOMAIN"
    if rcode == 2:
        return [], "SERVFAIL"
    off = 12
    for _ in range(qd):
        off = _skip_name(data, off) + 4
    recs = []
    for _ in range(an):
        if off + 10 > len(data):
            return recs, "DNS 响应截断"
        _name, off = _read_name(data, off)   # 答案名常是压缩指针，只需推进偏移
        rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
        rs = off + 10
        if rs + rdlen > len(data):
            return recs, "DNS 响应截断"
        rdata = data[rs:rs + rdlen]
        off = rs + rdlen
        if rtype == _DNS_TYPES["MX"] and rdlen >= 3:
            pref = struct.unpack(">H", rdata[:2])[0]
            host, _ = _read_name(data, rs + 2)
            recs.append(f"{pref} {host}" if host else ".")
        elif rtype == _DNS_TYPES["A"] and rdlen == 4:
            recs.append(".".join(str(b) for b in rdata[:4]))
        elif rtype == _DNS_TYPES["AAAA"] and rdlen == 16:
            recs.append(":")
    return recs, ""


def _nslookup(qtype, name):
    """多 resolver 查询。返回 (records, err)：
    err=None 且 records 非空 -> 确定存在；err 含 NXDOMAIN/NODATA -> 确定不存在；
    其余 -> 查询故障（无法判定）。NXDOMAIN 仅在全部源一致且无其他结论时采信
    ——DNS 污染会对个别域名返回假 NXDOMAIN，单源不可信。
    """
    records, faults, no_record, nxdomain = [], [], False, False
    for srv in PUBLIC_RESOLVERS:
        recs, err = _dns_query_udp(name, qtype, srv)
        if err == "NXDOMAIN":
            # 不单源即判：DNS 污染会对个别域名返回假 NXDOMAIN，先问完其余源。
            # 有记录以记录为准；与其他「不存在」结论混出时按更保守的 NODATA 处理。
            nxdomain = True
            continue
        if err == "NODATA":
            no_record = True
            continue
        if err:
            faults.append(f"{srv}: {err}")
            continue
        if recs:
            records.extend(recs)
        else:
            no_record = True
    if records:
        return sorted(set(records)), None
    if nxdomain and not no_record and not faults:
        return [], "NXDOMAIN"   # 全源一致确认不存在
    if no_record:
        return [], "NODATA"
    return [], "查询故障: " + "; ".join(faults) if faults else "查询故障"


def _load_cache(cache_path):
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_cache(cache_path, cache):
    Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
    # tmp 带 pid：add_contact 与 send_emails 可并发共享同一缓存文件，
    # 固定 tmp 名会让后写方 replace 时因 tmp 被对方移走而 FileNotFoundError
    tmp = f"{cache_path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    Path(tmp).replace(cache_path)


def probe_domain(domain, cache_path=None, force=False):
    """探测收件域名能否收信。返回 {"status","detail","records","checked_at"}。

    status ∈ ok | invalid | unknown；unknown 不判死（fail-open）。
    """
    domain = (domain or "").strip().lower().rstrip(".")
    if not domain or "." not in domain:
        return {"status": "invalid", "detail": "域名格式无效",
                "records": [], "checked_at": _now()}
    now = time.time()
    if cache_path and not force:
        cache = _load_cache(cache_path)
        entry = cache.get(domain)
        ttl = {"unknown": TTL_UNKNOWN, "invalid": TTL_INVALID}.get(
            entry.get("status") if entry else None, TTL_OK)
        if entry and (now - entry.get("ts", 0)) < ttl:
            return entry

    result = _probe_uncached(domain)
    if cache_path:
        try:
            cache = _load_cache(cache_path)
            cache[domain] = {**result, "ts": now}  # ts 供 TTL 判定；条目本身含 checked_at
            # 缓存只增不减，体量可控（每域名一条）；异常体量时整体截断重建
            if len(cache) > 20000:
                cutoff = now - TTL_OK
                cache = {k: v for k, v in cache.items() if v.get("ts", 0) >= cutoff}
            _save_cache(cache_path, cache)
        except Exception:  # noqa: BLE001  # 缓存写失败不影响探测结果与主流程
            pass
    return result


def _probe_uncached(domain):
    mx_recs, mx_err = _nslookup("MX", domain)
    if mx_err is None and mx_recs:
        return {"status": "ok", "detail": "MX", "records": mx_recs,
                "checked_at": _now()}
    if mx_err == "NXDOMAIN":
        return {"status": "invalid", "detail": "域名不存在（NXDOMAIN）",
                "records": [], "checked_at": _now()}
    if mx_err == "NODATA":
        # RFC 5321 fallback：无 MX 时按 A（再 AAAA）收信
        arecs, a_err = _nslookup("A", domain)
        if a_err is None and arecs:
            return {"status": "ok", "detail": "A fallback", "records": arecs,
                    "checked_at": _now()}
        if a_err == "NXDOMAIN":
            return {"status": "invalid", "detail": "域名不存在（NXDOMAIN）",
                    "records": [], "checked_at": _now()}
        if a_err == "NODATA":
            a6, a6_err = _nslookup("AAAA", domain)
            if a6_err is None and a6:
                return {"status": "ok", "detail": "AAAA fallback",
                        "records": a6, "checked_at": _now()}
            if a6_err == "NODATA" or a6_err == "NXDOMAIN":
                return {"status": "invalid", "detail": "无 MX 且无 A/AAAA 记录",
                        "records": [], "checked_at": _now()}
        return {"status": "unknown", "detail": f"A/AAAA 查询故障: {a_err}",
                "records": [], "checked_at": _now()}
    # MX 通道全部故障，不能用「没查到」冒充「不存在」
    return {"status": "unknown", "detail": f"MX 查询故障: {mx_err}",
            "records": [], "checked_at": _now()}


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def domain_invalid(domain, cache_path=None):
    """仅当域名明确判定 invalid 时返回 True；unknown / 查询失败一律 False。"""
    return probe_domain(domain, cache_path=cache_path)["status"] == "invalid"


def recipient_invalid(addr, cache_path=None):
    """收件地址的域名是否明确无效（无 MX/A 记录或域名不存在）。"""
    return domain_invalid((addr or "").rpartition("@")[2], cache_path)


def _domain_key(domain):
    return f"domain:{(domain or '').strip().lower()}"


def append_domain_block(unsub_path, domain):
    """向 unsubscribed.csv 追加整域拉黑行（email 列写 domain:xxx）。"""
    path = Path(unsub_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = set()
    if path.exists():
        import csv
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("email"):
                    existing.add(row["email"].strip().lower())
    key = _domain_key(domain)
    if key in existing:
        return False
    with open(path, "a", encoding="utf-8", newline="") as f:
        import csv
        w = csv.DictWriter(f, fieldnames=["email", "date", "reason"])
        if path.stat().st_size == 0:
            w.writeheader()
        w.writerow({"email": key, "date": datetime.now().strftime("%Y-%m-%d"),
                    "reason": "domain_hard_bounces"})
    return True


def record_bounce_and_maybe_block(bounce_dir, domain, unsub_path=None,
                                  threshold=BOUNCE_BLOCK_THRESHOLD):
    """登记一次域名硬退；24h 窗口内达到阈值时整域拉黑。返回是否已拉黑。"""
    domain = (domain or "").strip().lower()
    if not domain or "." not in domain:
        return False
    d = Path(bounce_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / BOUNCE_DOMAINS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    entry = data.get(domain) or {"stamps": []}
    cutoff = (datetime.now() - timedelta(hours=BOUNCE_WINDOW_HOURS)).timestamp()
    stamps = [s for s in entry.get("stamps", []) if _stamp_ts(s) > cutoff]
    stamps.append(_now())
    entry["stamps"] = stamps[-50:]
    data[domain] = entry
    # 截断防膨胀：只留最近 14 天有活动的域名
    hard_cutoff = time.time() - 14 * 24 * 3600
    data = {k: v for k, v in data.items()
            if any(_stamp_ts(s) > hard_cutoff for s in v.get("stamps", []))}
    # 原子写：半截 JSON 会让并发读者把全部计数重置（2026-12-24 独立验证）
    tmp = f"{path}.{os.getpid()}.tmp"
    tmp_path = Path(tmp)
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    tmp_path.replace(path)
    if len(stamps) >= threshold and unsub_path:
        return append_domain_block(unsub_path, domain)
    return False


def _stamp_ts(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def domain_blocked(addr, unsub_path):
    """收件地址所属域名是否已在 unsubscribed.csv 中被整域拉黑。"""
    path = Path(unsub_path)
    if not path.exists():
        return False
    if not hasattr(domain_blocked, "_cache_sig"):
        domain_blocked._cache_sig = None
        domain_blocked._cache = set()
    sig = path.stat().st_mtime_ns, path.stat().st_size
    if domain_blocked._cache_sig != sig:
        import csv
        rows = set()
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                e = (row.get("email") or "").strip().lower()
                if e.startswith("domain:"):
                    rows.add(e)
        domain_blocked._cache_sig = sig
        domain_blocked._cache = rows
    return _domain_key((addr or "").rpartition("@")[2]) in domain_blocked._cache


if __name__ == "__main__":
    # 手工探测：python recipient_check.py example.com [more.com ...]
    import sys
    for dom in sys.argv[1:]:
        r = probe_domain(dom)
        print(f"{dom}: {r['status']}  ({r['detail']})  {r['records'][:3]}")
