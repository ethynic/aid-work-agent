#!/usr/bin/env python3
"""Contact Pack v1 · 决策链联系人数据包生产端工具。

只处理「企业 + 负责人 + 邮箱/电话坐标」，不含话术、不含企业综述、不含发送队列。
纯 Python 标准库。

命令：
  contact_pack.py init --campaign <dir> --market CN
  contact_pack.py upsert-lead --campaign <dir> --data leads.json
  contact_pack.py upsert-contact --campaign <dir> --data contacts.json
  contact_pack.py add-channel --campaign <dir> --data channel_evidence.jsonl
  contact_pack.py suppress --campaign <dir> --scope address --value x@y.com --reason "..."
  contact_pack.py build --campaign <dir>
  contact_pack.py validate --campaign <dir>
  contact_pack.py export --campaign <dir> --channel email --out <file> --format csv
  contact_pack.py status --campaign <dir>

契约见 references/contact-pack-contract.md。
"""

import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# campaign 名称允许形态（纯名称时解析进租户存储；防路径穿越）——我方适配补丁
CAMPAIGN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

SCHEMA_VERSION = "1.0"

LEADS_COLUMNS = [
    "company", "country", "city", "website", "industry", "employees",
    "founded", "source", "source_url", "score", "status", "reason", "notes",
]
CONTACTS_COLUMNS = [
    "company", "contact_id", "name", "title", "role_level", "source", "source_url", "notes",
]
SUPPRESSION_COLUMNS = ["scope", "value", "channel", "reason", "date"]
READY_COLUMNS = [
    "company", "country", "city", "industry", "contact_id", "name", "title",
    "role_level", "channel", "value", "phone_type", "source", "source_url",
    "confidence", "evidence", "status", "status_note", "notes",
]

VALID_CHANNELS = {"email", "call"}
# 电话子类型：加微信/发短信只能用 mobile；固话、400/800、总机都不可加微信
VALID_PHONE_TYPES = {"mobile", "landline", "toll_free", "switchboard"}
VALID_SOURCES = {
    "official_site", "directory", "social_profile", "public_document",
    "verified_pattern", "manual", "guessed",
}
VALID_CONFIDENCE = {"high", "medium", "low"}
VALID_STATUS = {"ready", "needs_verification", "suppressed", "company_cap"}
CONSENT_MARKETS = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR",
    "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK",
    "SI", "ES", "SE", "IS", "LI", "NO", "GB", "UK", "CH", "CA",
}
ROLE_RANK = {"owner": 6, "c_level": 5, "director": 4, "manager": 3, "staff": 2, "unknown": 1}
CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}
SOURCE_RANK = {
    "official_site": 7, "public_document": 6, "social_profile": 6,
    "directory": 5, "verified_pattern": 4, "manual": 3, "guessed": 1,
}
EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[A-Za-z]{2,}$")
E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")

DEFAULT_META = {
    "business": "", "market": "", "segment": "", "default_lang": "zh",
    "timezone": "Asia/Shanghai", "legal_basis": "legitimate_interest",
    "consent_status": "not_recorded", "channels": ["email", "call"],
    "phone_types": ["mobile", "landline", "toll_free", "switchboard"],
}

# 电话子类型自动推断兜底。显式标注（evidence.phone_type）优先，推断只用于补空。
# 注意 E.164 的大陆固话去掉了区号前导 0：0510-86685808 → +8651086685808。
def infer_phone_type(value, market=""):
    v = (value or "").strip()
    digits = re.sub(r"\D", "", v)
    if market.upper() == "CN" and digits.startswith("86") and len(digits) > 11:
        digits = digits[2:]
    if market.upper() == "CN":
        if re.match(r"^1[3-9]\d{9}$", digits):
            return "mobile"
        if digits.startswith("400") or digits.startswith("800"):
            return "toll_free"
        if re.match(r"^0\d{2,3}\d{7,8}$", digits):
            return "landline"
        if re.match(r"^\d{10,12}$", digits):
            return "landline"  # E.164 无前导 0 的固话
    return ""


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_campaign_root(campaign: str) -> Path:
    """campaign 路径解析（我方适配）。

    - 纯名称（如 ``de-bath-2026``）：解析到租户存储
      ``<storage_root>/tenants/{tid}/lead-gen/contact-packs/{name}/``。
      ``AID_TENANT_ID`` 由 skill_executor 注入（可信上下文），缺失时 fail-fast，
      防止把数据包写进 /tmp 临时目录或错误租户目录。
    - 绝对路径 / 含路径分隔符：按显式路径使用（仅本地调试 / 单测场景）。
    """
    raw = (campaign or "").strip()
    if not raw:
        raise SystemExit("ERROR: --campaign 不能为空")
    p = Path(raw)
    if p.is_absolute():
        return p
    if "/" in raw or "\\" in raw:
        raise SystemExit(
            f"ERROR: --campaign 相对路径不允许（防路径穿越）：传纯名称或绝对路径: {raw!r}")
    if not CAMPAIGN_NAME_RE.match(raw):
        raise SystemExit(
            f"ERROR: campaign 名称只允许字母/数字/下划线/连字符（≤64 字符）: {raw!r}")
    tenant_id = (os.environ.get("AID_TENANT_ID")
                 or os.environ.get("CURRENT_TENANT_ID") or "").strip()
    if not tenant_id:
        raise SystemExit(
            "ERROR: --campaign 传相对名称时缺少可信租户身份（AID_TENANT_ID）。"
            "请由 skill_execute 在智能体执行上下文中调用；本地调试请显式传绝对路径")
    from src.core.storage import configured_storage_root, normalize_tenant_id
    return (configured_storage_root() / "tenants" / normalize_tenant_id(tenant_id)
            / "lead-gen" / "contact-packs" / raw)


def root_path(args):
    return resolve_campaign_root(args.campaign)


def read_csv(path, columns):
    if not Path(path).exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        out = []
        for raw in reader:
            # v1.0.1：CSV 缺列时补空串，避免后续 .get() 意外且保证列齐全
            row = {c: (raw.get(c) or "") for c in columns}
            out.append(row)
        return out


def write_csv(path, columns, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: (r.get(c) or "") for c in columns})


def read_jsonl(path):
    out = []
    if not Path(path).exists():
        return out
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                # v1.0.1：单条损坏行不拖垮全表，跳过并告警（build 的 issues 会提示）
                print(f"[warn] 跳过损坏的 evidence 行（{path}: 前80字符 {line[:80]}）", file=sys.stderr)
    return out


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_data(paths):
    rows = []
    for raw in paths or []:
        if raw == "-":
            rows.extend(parse_blob(sys.stdin.read()))
            continue
        fp = Path(raw)
        if not fp.exists():
            raise SystemExit(f"ERROR: data file not found: {fp}")
        rows.extend(parse_blob(fp.read_text(encoding="utf-8-sig")))
    return rows


def parse_blob(text):
    text = text.strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            return [obj]
    except json.JSONDecodeError:
        pass
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(json.loads(line))
    return out


def _norm_list(v):
    """meta 里 channels/phone_types 可能是字符串或列表，统一成列表。"""
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return list(v)


def read_meta(root):
    meta = dict(DEFAULT_META)
    fp = Path(root) / "meta.json"
    if fp.exists():
        meta.update(json.loads(fp.read_text(encoding="utf-8")))
    meta["channels"] = _norm_list(meta.get("channels"))
    meta["phone_types"] = _norm_list(meta.get("phone_types"))
    return meta


def is_suppressed(rows, company, contact_id, channel, value):
    v = (value or "").strip().lower()
    for r in rows:
        scope = (r.get("scope") or "").strip().lower()
        target = (r.get("value") or "").strip().lower()
        ch = (r.get("channel") or "").strip().lower()
        if ch and ch != channel.lower():
            continue
        if scope == "global":
            return True
        if scope == "contact_id" and target == (contact_id or "").lower():
            return True
        if scope == "company" and target == (company or "").lower():
            return True
        if scope == "address" and target and target == v:
            return True
    return False


def valid_address(channel, value):
    v = (value or "").strip()
    if not v:
        return False, "empty address"
    if channel == "email":
        return (bool(EMAIL_RE.match(v)), "email format invalid") if not EMAIL_RE.match(v) else (True, "")
    if channel == "call":
        return (bool(E164_RE.match(v)), "E.164 required (+8613800138000)") if not E164_RE.match(v) else (True, "")
    return False, "unknown channel"


def best_evidence(rows):
    def key(r):
        return (
            CONFIDENCE_RANK.get((r.get("confidence") or "").lower(), 0),
            SOURCE_RANK.get((r.get("source") or "").lower(), 0),
            bool(r.get("verified")),
            bool(r.get("source_url")),
            bool(r.get("evidence")),
        )
    return sorted(rows, key=key, reverse=True)[0]


def cmd_init(args):
    root = root_path(args)
    root.mkdir(parents=True, exist_ok=True)
    for sub in ("evidence/search", "evidence/probe", "evidence/intel", "queue"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    if not (root / "leads.csv").exists():
        write_csv(root / "leads.csv", LEADS_COLUMNS, [])
    if not (root / "contacts.csv").exists():
        write_csv(root / "contacts.csv", CONTACTS_COLUMNS, [])
    if not (root / "suppression.csv").exists():
        write_csv(root / "suppression.csv", SUPPRESSION_COLUMNS, [])
    for name in ("channel_evidence.jsonl",):
        if not (root / name).exists():
            (root / name).write_text("", encoding="utf-8")
    meta = read_meta(root)
    meta["market"] = (args.market or meta.get("market") or "").upper()
    write_json(root / "meta.json", meta)
    write_json(root / "contact_pack.json", {
        "schema_version": SCHEMA_VERSION,
        "campaign": root.name,
        "generated_at": now_iso(),
        "market": meta["market"],
        "counts": {},
        "files": {"contacts_ready": "contacts_ready.csv", "channel_evidence": "channel_evidence.jsonl"},
        "validation": {"status": "not_built", "issues": []},
    })
    print(f"[contact-pack] init ok campaign={root.name} market={meta['market']}")
    return 0


def cmd_upsert(kind):
    def _run(args):
        root = root_path(args)
        columns = LEADS_COLUMNS if kind == "lead" else CONTACTS_COLUMNS
        key = "company" if kind == "lead" else "contact_id"
        path = root / ("leads.csv" if kind == "lead" else "contacts.csv")
        rows = read_csv(path, columns)
        index = {(r.get(key) or "").strip().lower(): i for i, r in enumerate(rows)}
        added = updated = 0
        bad = 0
        conflict = 0
        for item in load_data(args.data):
            k = (item.get(key) or "").strip()
            if not k:
                bad += 1
                print(f"[warn] skip row without {key}: {json.dumps(item, ensure_ascii=False)[:80]}", file=sys.stderr)
                continue
            lk = k.lower()
            if lk in index:
                # v1.0.1：contact_id 是全包唯一主键，跨公司同 id 属数据错误，
                # 覆盖会把联系人串到错误公司（手机号挂错人）。发现即警告并跳过。
                if kind == "contact":
                    prev_company = (rows[index[lk]].get("company") or "").strip()
                    cur_company = (item.get("company") or "").strip()
                    if prev_company and cur_company and prev_company != cur_company:
                        conflict += 1
                        print(f"[warn] contact_id={k} 跨公司冲突: {prev_company} vs {cur_company}，跳过更新（请修正 contact_id）", file=sys.stderr)
                        continue
                rows[index[lk]].update(item)
                updated += 1
            else:
                index[lk] = len(rows)
                rows.append(item)
                added += 1
        write_csv(path, columns, rows)
        print(f"[contact-pack] {kind}s total={len(rows)} added={added} updated={updated} skipped_no_key={bad} conflict={conflict}")
        # 输入全部缺主键（如误喂空表/错文件）时明确报错，避免"看起来成功"
        if added == 0 and updated == 0 and bad > 0:
            print(f"[error] {kind}s 全部行缺 {key}，未写入任何数据，请检查输入文件", file=sys.stderr)
            return 2
        return 0
    return _run


def cmd_add_channel(args):
    root = root_path(args)
    meta = read_meta(root)
    market = (meta.get("market") or "").upper()
    path = root / "channel_evidence.jsonl"
    rows = read_jsonl(path)
    seen = {(r.get("contact_id"), r.get("channel"), (r.get("value") or "").strip()) for r in rows}
    added = 0
    new_rows = []
    for item in load_data(args.data):
        ch = (item.get("channel") or "").strip().lower()
        if ch not in VALID_CHANNELS:
            print(f"[warn] skip unknown channel={ch!r}", file=sys.stderr)
            continue
        if not item.get("contact_id"):
            print("[warn] skip evidence without contact_id", file=sys.stderr)
            continue
        item["channel"] = ch
        item.setdefault("collected_at", now_iso())
        item.setdefault("verified", False)
        item.setdefault("consent_ref", "")
        if ch == "call":
            pt = (item.get("phone_type") or "").strip().lower()
            if pt not in VALID_PHONE_TYPES:
                inferred = infer_phone_type(item.get("value"), market)
                if pt and pt not in VALID_PHONE_TYPES:
                    print(f"[warn] unknown phone_type={pt!r}, inferred={inferred!r}", file=sys.stderr)
                item["phone_type"] = inferred
            else:
                item["phone_type"] = pt
            # v1.0.1：call 坐标写入时即校验 E.164，非法号码不落盘（等 build 才拦会污染数据）
            ok_addr, addr_note = valid_address(ch, item.get("value"))
            if not ok_addr:
                print(f"[warn] skip 非法 E.164 电话 {item.get('value')!r}: {addr_note}", file=sys.stderr)
                continue
        sig = (item.get("contact_id"), ch, (item.get("value") or "").strip())
        if sig in seen:
            continue
        seen.add(sig)
        rows.append(item)
        new_rows.append(item)
        added += 1
    # v1.0.1：增量追加而非全量重写——大数据量下只写新增行，避免 O(n) 重写
    if new_rows:
        with open(path, "a", encoding="utf-8") as f:
            for it in new_rows:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"[contact-pack] channel_evidence total={len(rows)} added={added}")
    return 0


def cmd_suppress(args):
    root = root_path(args)
    path = root / "suppression.csv"
    rows = read_csv(path, SUPPRESSION_COLUMNS)
    row = {
        "scope": args.scope, "value": args.value, "channel": args.channel or "",
        "reason": args.reason or "", "date": now_iso()[:10],
    }
    if row not in rows:
        rows.append(row)
        write_csv(path, SUPPRESSION_COLUMNS, rows)
    print(f"[contact-pack] suppression total={len(rows)} scope={args.scope} value={args.value}")
    return 0


def build_rows(root):
    meta = read_meta(root)
    market = (meta.get("market") or "").upper()
    leads = {r["company"].strip().lower(): r for r in read_csv(root / "leads.csv", LEADS_COLUMNS)}
    # contact_id 是全包唯一主键；跨公司同 id 会导致联系人串号（数据串到错误公司）。
    # 冲突时保留先写入者，并把冲突记进 issues 供 build 标 fail（v1.0.1 修复）。
    contacts = {}
    contacts_conflict = []
    for r in read_csv(root / "contacts.csv", CONTACTS_COLUMNS):
        cid = (r.get("contact_id") or "").strip()
        if not cid:
            continue
        if cid in contacts and (contacts[cid].get("company") or "") != (r.get("company") or ""):
            contacts_conflict.append(f"contact_id={cid} 跨公司冲突: {contacts[cid].get('company')} vs {r.get('company')}")
            continue
        if cid not in contacts:
            contacts[cid] = r
    evidence = read_jsonl(root / "channel_evidence.jsonl")
    suppression = read_csv(root / "suppression.csv", SUPPRESSION_COLUMNS)
    issues = []

    # 渠道与电话子类型范围由 brief/meta 决定，不强制 email+call 都采。
    # 缺省仍为全量，向后兼容现有 campaign。
    wanted_channels = {c.strip().lower() for c in (meta.get("channels") or VALID_CHANNELS)}
    wanted_phone_types = {p.strip().lower() for p in (meta.get("phone_types") or VALID_PHONE_TYPES)}

    grouped = {}
    for ev in evidence:
        cid = (ev.get("contact_id") or "").strip()
        ch = (ev.get("channel") or "").strip().lower()
        if not cid or ch not in VALID_CHANNELS:
            issues.append("invalid evidence row (missing contact_id/channel)")
            continue
        if cid not in contacts:
            issues.append(f"evidence for unknown contact_id={cid}")
            continue
        if (ev.get("source") or "").lower() not in VALID_SOURCES:
            issues.append(f"invalid source for {cid}/{ch}")
        if (ev.get("confidence") or "").lower() not in VALID_CONFIDENCE:
            issues.append(f"invalid confidence for {cid}/{ch}")
        grouped.setdefault((cid, ch), []).append(ev)

    rows = []
    for (cid, ch), evs in sorted(grouped.items()):
        if ch not in wanted_channels:
            continue  # meta.channels 未启用的渠道不产出坐标
        addr = best_evidence(evs)
        contact = contacts[cid]
        company = (contact.get("company") or "").strip()
        lead = leads.get(company.lower(), {})
        value = (addr.get("value") or "").strip()
        ok_addr, addr_note = valid_address(ch, value)

        phone_type = ""
        if ch == "call":
            phone_type = (addr.get("phone_type") or "").strip().lower()
            if phone_type not in VALID_PHONE_TYPES:
                phone_type = infer_phone_type(value, market)
            # 显式标注的合法类型不在 wanted_phone_types → 按 meta 过滤
            if phone_type in VALID_PHONE_TYPES and phone_type not in wanted_phone_types:
                continue
            # 空/无法判型：保留数据（宁可 needs_verification 也不静默丢）

        status, note = "ready", ""
        if is_suppressed(suppression, company, cid, ch, value):
            status, note = "suppressed", "命中免打扰名单"
        elif (addr.get("source") or "").lower() == "guessed" or \
                (addr.get("confidence") or "").lower() == "low":
            status, note = "needs_verification", "推断/低置信度坐标，需先核验"
        elif not ok_addr:
            status, note = "needs_verification", addr_note
        elif ch == "call" and market in CONSENT_MARKETS and (
                meta.get("consent_status") != "recorded" or not addr.get("consent_ref")):
            status, note = "needs_verification", "该市场电话渠道需同意记录（meta.consent_status 可单点调整）"

        rows.append({
            "company": company,
            "country": lead.get("country", "") or market,
            "city": lead.get("city", ""),
            "industry": lead.get("industry", ""),
            "contact_id": cid,
            "name": contact.get("name", ""),
            "title": contact.get("title", ""),
            "role_level": contact.get("role_level", "") or "unknown",
            "channel": ch,
            "value": value,
            "phone_type": phone_type,
            "source": addr.get("source", ""),
            "source_url": addr.get("source_url", ""),
            "confidence": addr.get("confidence", ""),
            "evidence": addr.get("evidence", ""),
            "status": status,
            "status_note": note,
            "notes": contact.get("notes", ""),
        })

    # 同公司同渠道同地址只保留优先级最高的联系人
    dedup = {}
    for r in rows:
        k = (r["company"].lower(), r["channel"], r["value"].lower())
        prev = dedup.get(k)
        if prev is None:
            dedup[k] = r
            continue
        cur_rank = (ROLE_RANK.get(r["role_level"], 1), CONFIDENCE_RANK.get(r["confidence"], 0))
        prev_rank = (ROLE_RANK.get(prev["role_level"], 1), CONFIDENCE_RANK.get(prev["confidence"], 0))
        if cur_rank > prev_rank:
            dedup[k] = r
    rows = list(dedup.values())

    # 每公司最多 2 名联系人（联系方式不限渠道，但联系人上限生效）
    by_company = {}
    for r in rows:
        if r["status"] == "ready":
            by_company.setdefault(r["company"].lower(), {}).setdefault(r["contact_id"], []).append(r)
    for company, cmap in by_company.items():
        if len(cmap) <= 2:
            continue
        keep = sorted(cmap.keys(), key=lambda cid: (
            max(ROLE_RANK.get(x["role_level"], 1) for x in cmap[cid]), cid), reverse=True)[:2]
        for cid, group in cmap.items():
            if cid not in keep:
                for r in group:
                    r["status"] = "company_cap"
                    r["status_note"] = "同公司负责人超过 2 人上限"

    rows.sort(key=lambda r: (
        r["company"].lower(), -ROLE_RANK.get(r["role_level"], 1), r["channel"], r["contact_id"]))
    issues.extend(contacts_conflict)
    return meta, rows, issues


def cmd_build(args):
    root = root_path(args)
    if not root.exists():
        raise SystemExit(f"ERROR: campaign dir not found: {root}")
    meta, rows, issues = build_rows(root)
    write_csv(root / "contacts_ready.csv", READY_COLUMNS, rows)

    by_channel, by_status, ready_by_channel, ready_by_phone_type = {}, {}, {}, {}
    for r in rows:
        by_channel[r["channel"]] = by_channel.get(r["channel"], 0) + 1
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        if r["status"] == "ready":
            ready_by_channel[r["channel"]] = ready_by_channel.get(r["channel"], 0) + 1
            if r["channel"] == "call":
                pt = r.get("phone_type") or "unknown"
                ready_by_phone_type[pt] = ready_by_phone_type.get(pt, 0) + 1
    level = "fail" if any("invalid " in i or "unknown contact" in i or "跨公司冲突" in i for i in issues) else (
        "warn" if issues else "pass")
    write_json(root / "contact_pack.json", {
        "schema_version": SCHEMA_VERSION,
        "campaign": root.name,
        "generated_at": now_iso(),
        "market": meta.get("market", ""),
        "business": meta.get("business", ""),
        "counts": {
            "leads": len(read_csv(root / "leads.csv", LEADS_COLUMNS)),
            "contacts": len(read_csv(root / "contacts.csv", CONTACTS_COLUMNS)),
            "coordinates": len(rows),
            "ready": sum(ready_by_channel.values()),
            "by_channel": by_channel,
            "ready_by_channel": ready_by_channel,
            "ready_by_phone_type": ready_by_phone_type,
            "by_status": by_status,
        },
        "files": {
            "contacts_ready": "contacts_ready.csv",
            "channel_evidence": "channel_evidence.jsonl",
            "leads": "leads.csv",
            "contacts": "contacts.csv",
        },
        "validation": {"status": level, "issues": issues[:50]},
    })
    print(f"[contact-pack] build ok coordinates={len(rows)} ready={sum(ready_by_channel.values())} "
          f"by_channel={json.dumps(ready_by_channel, ensure_ascii=False, sort_keys=True)} "
          f"phone_type={json.dumps(ready_by_phone_type, ensure_ascii=False, sort_keys=True)} "
          f"issues={len(issues)} validation={level}")
    return 0 if level != "fail" else 2


def cmd_validate(args):
    root = root_path(args)
    pack_fp = root / "contact_pack.json"
    if not pack_fp.exists():
        print("[contact-pack] validate FAIL: 缺少 contact_pack.json（先跑 build）")
        return 2
    pack = json.loads(pack_fp.read_text(encoding="utf-8"))
    problems = []
    if pack.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version={pack.get('schema_version')} != {SCHEMA_VERSION}")
    rows = read_csv(root / "contacts_ready.csv", READY_COLUMNS)
    seen = set()
    company_ready_contacts = {}
    for i, r in enumerate(rows, 1):
        sig = (r.get("contact_id"), r.get("channel"), r.get("value"))
        if sig in seen:
            problems.append(f"line {i}: 坐标重复 {sig}")
        seen.add(sig)
        if r.get("status") not in VALID_STATUS:
            problems.append(f"line {i}: 未知 status {r.get('status')}")
        if r.get("status") == "ready":
            ok, note = valid_address(r.get("channel", ""), r.get("value", ""))
            if not ok:
                problems.append(f"line {i}: ready 但地址非法 {note}")
            if (r.get("source") or "").lower() == "guessed":
                problems.append(f"line {i}: guessed 坐标不得为 ready")
            if not (r.get("source_url") or "").strip() or not (r.get("evidence") or "").strip():
                problems.append(f"line {i}: ready 坐标缺 source_url / evidence")
            if r.get("channel") == "call":
                pt = (r.get("phone_type") or "").strip().lower()
                if pt and pt not in VALID_PHONE_TYPES:
                    problems.append(f"line {i}: ready 电话非法 phone_type={pt!r}")
            company_ready_contacts.setdefault(r["company"].lower(), set()).add(r["contact_id"])
    for company, cids in company_ready_contacts.items():
        if len(cids) > 2:
            problems.append(f"公司 {company} 的 ready 联系人 {len(cids)} > 2")
    for issue in (pack.get("validation") or {}).get("issues", []):
        if issue.startswith("invalid ") or "unknown contact" in issue:
            problems.append(f"build issue: {issue}")

    if problems:
        print(f"[contact-pack] validate FAIL problems={len(problems)}")
        for x in problems[:20]:
            print(f"  - {x}")
        return 2
    ready = sum(1 for r in rows if r.get("status") == "ready")
    print(f"[contact-pack] validate PASS coordinates={len(rows)} ready={ready} schema={SCHEMA_VERSION}")
    return 0


def cmd_export(args):
    root = root_path(args)
    rows = read_csv(root / "contacts_ready.csv", READY_COLUMNS)
    channels = {c.strip().lower() for c in (args.channel or "").split(",") if c.strip()}
    unknown = channels - VALID_CHANNELS
    if unknown:
        raise SystemExit(f"ERROR: unknown channel(s): {sorted(unknown)}")
    phone_types = {p.strip().lower() for p in (args.phone_type or "").split(",") if p.strip()}
    unknown_pt = phone_types - VALID_PHONE_TYPES
    if unknown_pt:
        raise SystemExit(f"ERROR: unknown phone_type(s): {sorted(unknown_pt)}")
    out = [r for r in rows
           if (not channels or r["channel"] in channels)
           and (not phone_types or (r.get("phone_type") or "") in phone_types)
           and (args.include_blocked or r["status"] == "ready")]
    # v1.0.1：--columns 精简导出列（加微信/短信场景常用 company,name,title,value）；
    # 未指定时用 READY_COLUMNS 全列，向后兼容。
    cols = [c.strip() for c in (args.columns or "").split(",") if c.strip()]
    if cols:
        unknown_cols = [c for c in cols if c not in READY_COLUMNS]
        if unknown_cols:
            raise SystemExit(f"ERROR: unknown column(s): {sorted(unknown_cols)}")
        out = [{c: (r.get(c) or "") for c in cols} for r in out]
    if args.format == "json":
        write_json(args.out, out)
    else:
        write_csv(args.out, cols or READY_COLUMNS, out)
    print(f"[contact-pack] export ok channel={','.join(sorted(channels)) or 'all'} "
          f"phone_type={','.join(sorted(phone_types)) or 'all'} tasks={len(out)} out={args.out}")
    return 0


def cmd_status(args):
    root = root_path(args)
    pack_fp = root / "contact_pack.json"
    if not pack_fp.exists():
        raise SystemExit("ERROR: 未找到 contact_pack.json（先跑 init/build）")
    pack = json.loads(pack_fp.read_text(encoding="utf-8"))
    print(json.dumps({
        "campaign": pack.get("campaign"), "schema_version": pack.get("schema_version"),
        "market": pack.get("market"), "counts": pack.get("counts"),
        "validation": pack.get("validation"),
    }, ensure_ascii=False, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(description="Contact Pack v1 · 决策链联系人数据包工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="创建 campaign 骨架")
    s.add_argument("--campaign", required=True)
    s.add_argument("--market", default="")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("upsert-lead", help="批量写入企业清单")
    s.add_argument("--campaign", required=True)
    s.add_argument("--data", nargs="+", required=True)
    s.set_defaults(func=cmd_upsert("lead"))

    s = sub.add_parser("upsert-contact", help="批量写入联系人")
    s.add_argument("--campaign", required=True)
    s.add_argument("--data", nargs="+", required=True)
    s.set_defaults(func=cmd_upsert("contact"))

    s = sub.add_parser("add-channel", help="追加邮箱/电话坐标")
    s.add_argument("--campaign", required=True)
    s.add_argument("--data", nargs="+", required=True)
    s.set_defaults(func=cmd_add_channel)

    s = sub.add_parser("suppress", help="登记免打扰")
    s.add_argument("--campaign", required=True)
    s.add_argument("--scope", required=True, choices=["contact_id", "address", "company", "global"])
    s.add_argument("--value", required=True)
    s.add_argument("--channel", default="")
    s.add_argument("--reason", default="")
    s.set_defaults(func=cmd_suppress)

    s = sub.add_parser("build", help="生成 contacts_ready.csv + contact_pack.json")
    s.add_argument("--campaign", required=True)
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("validate", help="校验契约完整性")
    s.add_argument("--campaign", required=True)
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("export", help="导出 ready 坐标")
    s.add_argument("--campaign", required=True)
    s.add_argument("--channel", default="")
    s.add_argument("--phone-type", default="",
                   help="电话子类型过滤：mobile/landline/toll_free/switchboard，逗号分隔；用于加微信/短信只导 mobile")
    s.add_argument("--columns", default="",
                   help="精简导出列（逗号分隔，如 company,name,title,value）；缺省全列")
    s.add_argument("--out", required=True)
    s.add_argument("--format", choices=["csv", "json"], default="csv")
    s.add_argument("--include-blocked", action="store_true")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("status", help="打印数据包摘要")
    s.add_argument("--campaign", required=True)
    s.set_defaults(func=cmd_status)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
