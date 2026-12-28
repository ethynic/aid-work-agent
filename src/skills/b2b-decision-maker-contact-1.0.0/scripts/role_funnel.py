#!/usr/bin/env python3
"""role_funnel.py — 「企业 → 岗位人 → 联系方式」三段漏斗台账工具（纯标准库）。

上游包：workbuddy b2b-role-contact-finder（b2b-lead-research 的后继版）。
我方适配（2026-12-28）：
  - --campaign 复用 contact_pack.resolve_campaign_root：纯名称解析到租户存储
    contact-packs/{name}/（AID_TENANT_ID fail-fast），绝对路径仅本地调试/单测；
  - 产物（funnel.json/roster.csv/persons.csv/phones.jsonl/contacts_ready.csv/
    funnel_report.json）全部留在租户存储备查，禁止作为附件交付用户；
    交付终点经 lead_scout_db.py import-funnel 落寻客专表 bs_ai_lead_scout_*。

用法：
  python role_funnel.py init          --campaign <纯名称> --market CN --target 30 \
                                      --role-family design_management --phone-type mobile
  python role_funnel.py seed          --campaign <纯名称> --file <seed.csv>
  python role_funnel.py add-companies --campaign <纯名称> --data <json|jsonl> [...]
  python role_funnel.py add-persons   --campaign <纯名称> --data <json|jsonl> [...]
  python role_funnel.py add-phones    --campaign <纯名称> --data <json|jsonl> [...]
  python role_funnel.py report        --campaign <纯名称>
  python role_funnel.py build         --campaign <纯名称>
  python role_funnel.py validate      --campaign <纯名称>
"""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------- 枚举与列定义

OWNERSHIP = ["央企", "地方国企", "民营", "外资港资", "混合所有制", "未知"]
SCALE = ["全国头部", "全国中坚", "区域龙头", "区域深耕", "未知"]
ORG_LEVEL = ["集团总部", "区域公司", "城市公司", "项目公司", "未知"]
ROLE_FAMILY = ["design_management", "product_rd", "interior", "engineering",
               "cost_procurement", "planning", "other"]
SENIORITY = ["分管高管", "部门负责人", "专业负责人", "经办人", "未知"]
EVIDENCE_TYPE = ["official_org_page", "procurement_notice", "news_release", "wechat_article",
                 "industry_event", "patent_or_registry", "social_profile", "public_document", "manual"]
SOURCE = ["official_site", "procurement_platform", "public_document", "directory",
          "social_profile", "media", "manual", "guessed"]
PHONE_SOURCE = ["procurement_platform", "official_site", "public_document", "directory",
                "media", "social_profile", "manual", "guessed"]
CONFIDENCE = ["high", "medium", "low"]
OWNER_BASIS = ["person_direct", "role_contact", "dept_window", "unknown"]
PERSON_STATUS = ["active", "candidate", "needs_evidence", "off_target", "rejected"]
ROLE_TYPE = ["legal_rep", "actual_controller", "chairman", "board_secretary", "gm", "executive",
             "dept_head", "professional", "handler", "functional", "other"]
# 默认口径：经营路径全要——法人、实控人、董事长/董事、董秘、总经理/总裁、分管高管、部门负责人、专业负责人、经办人
# 仅 functional（HR/行政/前台/客服）与 other（无法归类）默认不纳入，用户点名可用 --target-role all 纳入
DEFAULT_TARGET_ROLES = ["legal_rep", "actual_controller", "chairman", "board_secretary", "gm",
                        "executive", "dept_head", "professional", "handler"]
PHONE_TYPE = ["mobile", "landline", "toll_free", "switchboard"]
VALID_STATUS = ["ready", "needs_verification", "conflict", "company_cap", "suppressed"]

ROSTER_COLUMNS = ["company_id", "company", "group", "ownership", "scale", "org_level",
                  "city", "website", "source", "source_url", "status", "notes"]
PERSONS_COLUMNS = ["person_id", "company_id", "company", "name", "title", "role_type", "role_family",
                   "org_level", "dept", "seniority", "evidence_type", "source_url", "quote",
                   "confidence", "status", "notes"]
READY_COLUMNS = ["company", "company_id", "group", "ownership", "scale", "city", "person_id",
                 "name", "title", "role_type", "role_family", "seniority", "org_level", "channel",
                 "value", "phone_type", "owner_basis", "source", "source_url", "confidence",
                 "evidence", "status", "status_note", "notes"]

# 角色类型判定词表（按用户需求决定哪些角色类型进入交付，不做永久拉黑）
FUNCTIONAL_KW = ["人力资源", "HR", "hr", "HRD", "行政", "前台", "客服", "司机", "保安", "保洁", "党群", "工会"]
LEGAL_REP_KW = ["法定代表人", "法人代表", "法人"]
CONTROLLER_KW = ["实际控制人", "实控人", "控股股东", "创始人", "联合创始人", "大股东", "股东"]
SECRETARY_KW = ["董秘", "董事会秘书", "证券事务代表"]
CHAIRMAN_KW = ["董事长", "副董事长", "董事局主席", "董事会主席", "执行董事", "非执行董事", "独立董事"]
# 带部门限定的「总经理」属于部门负责人（如 设计管理部总经理 / 产品中心总经理）
DEPT_QUALIFIERS = ["部总经理", "中心总经理", "事业部总经理", "院总经理", "室总经理", "分公司总经理",
                   "项目总经理", "部经理", "部门经理", "中心经理", "室主任", "部负责人", "中心负责人"]
DEPT_HEAD_KW = ["总监", "总建筑师", "总工程师", "总规划师", "总设计师", "首席", "经理", "负责人", "主任"]
DEPT_HEAD_DEPT_RE = re.compile(r"(部|中心|室|院|办)\s*(总经理|经理|负责人|主任)")

E164 = re.compile(r"^\+[1-9]\d{7,14}$")


# ---------------------------------------------------------------- 基础工具

def _campaign_dir(raw_name: str) -> Path:
    """campaign 路径解析（我方适配）：惰性复用 contact_pack.resolve_campaign_root，
    与本技能其余脚本同一口径——纯名称落租户存储，缺租户身份 fail-fast。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from contact_pack import resolve_campaign_root  # noqa: E402  惰性 import
    return resolve_campaign_root(raw_name)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm(s):
    s = (s or "").strip()
    s = s.replace("（", "(").replace("）", ")").replace("　", " ")
    return re.sub(r"\s+", " ", s)


def key_of(s):
    return norm(s).lower()


def cid_of(company):
    return "c" + hashlib.md5(key_of(company).encode("utf-8")).hexdigest()[:8]


def pid_of(company_id, name):
    return "p" + hashlib.md5(f"{company_id}|{key_of(name)}".encode("utf-8")).hexdigest()[:8]


def read_csv(path, columns):
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = []
        for r in csv.DictReader(f):
            rows.append({c: (r.get(c) or "").strip() for c in columns})
        return rows


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})


def load_data(paths):
    items = []
    for p in paths or []:
        fp = Path(p)
        if not fp.exists():
            print(f"[warn] data file not found: {p}", file=sys.stderr)
            continue
        txt = fp.read_text(encoding="utf-8-sig").strip()
        if not txt:
            continue
        if txt.startswith("["):
            items.extend(json.loads(txt))
        else:
            for ln in txt.splitlines():
                ln = ln.strip()
                if ln:
                    items.append(json.loads(ln))
    return items


def read_meta(campaign):
    fp = campaign / "funnel.json"
    if not fp.exists():
        raise SystemExit("ERROR: funnel.json 不存在，先跑 init")
    return json.loads(fp.read_text(encoding="utf-8"))


def read_jsonl(path):
    out = []
    if not path.exists():
        return out
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            out.append(json.loads(ln))
    return out


def write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 电话规范化

def normalize_phone(raw, market="CN"):
    v = re.sub(r"[\s\-\(\)（）\.]", "", (raw or "").strip())
    if not v:
        return "", ""
    if v.startswith("00"):
        v = "+" + v[2:]
    if market.upper() == "CN":
        if re.fullmatch(r"1[3-9]\d{9}", v):
            v = "+86" + v
        elif re.fullmatch(r"861[3-9]\d{9}", v):
            v = "+" + v
        elif re.fullmatch(r"0\d{9,11}", v):
            v = "+86" + v[1:]          # 0512-55556666 → +8651255556666
        elif re.fullmatch(r"86[2-9]\d{9,11}", v):
            v = "+" + v
    return v, ""


def infer_phone_type(value, market="CN"):
    d = re.sub(r"\D", "", value or "")
    if market.upper() == "CN":
        if re.fullmatch(r"861[3-9]\d{9}", d):
            return "mobile"
        if re.fullmatch(r"86(400|800)\d{7}", d):
            return "toll_free"
        if d.startswith("86") and 11 <= len(d) <= 14:
            return "landline"
    if (value or "").startswith("+"):
        return "landline"
    return "switchboard"


# ---------------------------------------------------------------- 子命令

def cmd_init(a):
    c = _campaign_dir(a.campaign)
    c.mkdir(parents=True, exist_ok=True)
    meta = {
        "market": (a.market or "CN").upper(),
        "target_companies": int(a.target or 30),
        "per_company_max": int(a.per_company or 2),
        "role_families": [x.strip() for x in (a.role_family or "design_management").split(",") if x.strip()],
        "phone_types": [x.strip() for x in (a.phone_type or "mobile").split(",") if x.strip()],
        "channels": [x.strip() for x in (a.channel or "call").split(",") if x.strip()],
        "target_roles": _roles_arg(a.target_role),
        "require_ownership": [x.strip() for x in (a.require_ownership or "").split(",") if x.strip()],
        "created_at": now_iso(),
    }
    (c / "funnel.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, cols in (("roster.csv", ROSTER_COLUMNS), ("persons.csv", PERSONS_COLUMNS)):
        if not (c / name).exists():
            write_csv(c / name, cols, [])
    if not (c / "phones.jsonl").exists():
        (c / "phones.jsonl").write_text("", encoding="utf-8")
    print(f"[init] campaign={c} target={meta['target_companies']} role_families={meta['role_families']} "
          f"phone_types={meta['phone_types']} target_roles={meta['target_roles']}")


def upsert_companies(campaign, items, default_source="manual", source_url=""):
    path = campaign / "roster.csv"
    rows = read_csv(path, ROSTER_COLUMNS)
    index = {r["company_id"]: i for i, r in enumerate(rows)}
    added = updated = skipped = 0
    for it in items:
        company = norm(it.get("company") or "")
        if not company:
            print(f"[warn] skip company without name: {json.dumps(it, ensure_ascii=False)[:60]}", file=sys.stderr)
            skipped += 1
            continue
        cid = cid_of(company)
        own = (it.get("ownership") or "未知").strip()
        if own not in OWNERSHIP:
            print(f"[warn] unknown ownership={own!r} for {company} → 记为 未知", file=sys.stderr)
            own = "未知"
        sc = (it.get("scale") or "未知").strip()
        if sc not in SCALE:
            sc = "未知"
        lvl = (it.get("org_level") or "集团总部").strip()
        if lvl not in ORG_LEVEL:
            lvl = "未知"
        rec = {
            "company_id": cid,
            "company": company,
            "group": norm(it.get("group") or company),
            "ownership": own,
            "scale": sc,
            "org_level": lvl,
            "city": norm(it.get("city") or ""),
            "website": (it.get("website") or "").strip(),
            "source": (it.get("source") or default_source).strip(),
            "source_url": (it.get("source_url") or source_url).strip(),
            "status": (it.get("status") or "in_pool").strip(),
            "notes": (it.get("notes") or "").strip(),
        }
        if cid in index:
            old = rows[index[cid]]
            for k, v in rec.items():
                if v and (not old.get(k) or k not in ("company_id",)):
                    old[k] = v
            updated += 1
        else:
            rows.append(rec)
            index[cid] = len(rows) - 1
            added += 1
    write_csv(path, ROSTER_COLUMNS, rows)
    return added, updated, skipped


def cmd_seed(a):
    campaign = _campaign_dir(a.campaign)
    fp = Path(a.file)
    if not fp.exists():
        raise SystemExit(f"ERROR: seed file not found: {fp}")
    with fp.open("r", encoding="utf-8-sig", newline="") as f:
        items = list(csv.DictReader(f))
    for it in items:
        it.setdefault("source", "directory")
        it["source"] = it.get("source") or "directory"
        it["source_url"] = it.get("source_url") or "skill://b2b-role-contact-finder/assets/cn-realestate-developers-seed.csv"
    added, updated, skipped = upsert_companies(campaign, items, default_source="directory")
    print(f"[seed] seeded={len(items)} added={added} updated={updated} skipped={skipped}")


def cmd_add_companies(a):
    campaign = _campaign_dir(a.campaign)
    items = load_data(a.data)
    added, updated, skipped = upsert_companies(campaign, items)
    print(f"[add-companies] in={len(items)} added={added} updated={updated} skipped={skipped}")


def _roles_arg(v):
    vals = [x.strip() for x in (v or "").split(",") if x.strip()]
    if not vals:
        return list(DEFAULT_TARGET_ROLES)
    if "all" in vals:
        return ["all"]
    bad = [x for x in vals if x not in ROLE_TYPE]
    if bad:
        print(f"[warn] unknown target_role={bad}，可选：{ROLE_TYPE} 或 all", file=sys.stderr)
    return [x for x in vals if x in ROLE_TYPE] or list(DEFAULT_TARGET_ROLES)


def classify_role(title):
    """从抬头判定角色类型（role_type）。只做归类，不做好坏判断。"""
    t = title or ""
    if any(k in t for k in FUNCTIONAL_KW):
        return "functional"
    if any(k in t for k in LEGAL_REP_KW):
        return "legal_rep"
    if any(k in t for k in CONTROLLER_KW):
        return "actual_controller"
    if any(k in t for k in SECRETARY_KW):
        return "board_secretary"
    if any(k in t for k in CHAIRMAN_KW):
        return "chairman"
    if any(k in t for k in ("副总裁", "副总经理", "分管", "副总裁")) or t.startswith("副总"):
        return "executive"
    if any(k in t for k in ("总裁", "CEO", "ceo", "首席执行官")):
        return "gm"
    if "总经理" in t:
        if any(h in t for h in DEPT_QUALIFIERS):
            return "dept_head"
        return "gm"
    if DEPT_HEAD_DEPT_RE.search(t) or any(k in t for k in ("总监", "总建筑师", "总工程师", "总规划师", "总设计师", "首席")):
        return "dept_head"
    if any(k in t for k in ("专业负责人", "主任设计师", "副总建筑师", "高级经理", "项目经理", "设计经理", "主管")):
        return "professional"
    if any(k in t for k in ("经办人", "联系人", "专员", "工程师", "设计师", "助理", "经理", "负责人", "主任")):
        return "handler"
    return "other"


def role_requested(role_type, target_roles):
    return "all" in target_roles or role_type in target_roles


def cmd_add_persons(a):
    campaign = _campaign_dir(a.campaign)
    meta = read_meta(campaign)
    target_roles = meta.get("target_roles") or list(DEFAULT_TARGET_ROLES)
    path = campaign / "persons.csv"
    rows = read_csv(path, PERSONS_COLUMNS)
    index = {r["person_id"]: i for i, r in enumerate(rows)}
    roster = {r["company_id"]: r for r in read_csv(campaign / "roster.csv", ROSTER_COLUMNS)}
    by_name = {key_of(r["company"]): r["company_id"] for r in roster.values()}
    added = updated = skipped = rejected = 0
    for it in load_data(a.data):
        name = norm(it.get("name") or "")
        company = norm(it.get("company") or "")
        cid = (it.get("company_id") or "").strip() or by_name.get(key_of(company), "")
        if not name or not cid or cid not in roster:
            print(f"[warn] skip person（缺姓名或企业不在 roster）: {json.dumps(it, ensure_ascii=False)[:90]}", file=sys.stderr)
            skipped += 1
            continue
        company = roster[cid]["company"]
        title = norm(it.get("title") or "")
        rt = (it.get("role_type") or "").strip()
        if rt not in ROLE_TYPE:
            rt = classify_role(title)
        status = (it.get("status") or "active").strip()
        if status not in PERSON_STATUS:
            status = "active"
        reason = ""
        if not role_requested(rt, target_roles):
            status = "off_target"
            reason = (f"角色类型={rt} 不在本次目标角色 {target_roles} 内，按需求过滤保留在台账；"
                      f"如需纳入交付，在 funnel.json target_roles 追加「{rt}」或「all」后重新 build")
            rejected += 1
        elif status == "active" and not (it.get("source_url") or "").strip():
            status = "needs_evidence"
        rf = (it.get("role_family") or "").strip()
        if rf not in ROLE_FAMILY:
            rf = (meta.get("role_families") or ["other"])[0] if rf == "" else "other"
        sen = (it.get("seniority") or "未知").strip()
        if sen not in SENIORITY:
            sen = "未知"
        et = (it.get("evidence_type") or "manual").strip()
        if et not in EVIDENCE_TYPE:
            et = "manual"
        conf = (it.get("confidence") or "medium").strip().lower()
        if conf not in CONFIDENCE:
            conf = "low"
        lvl = (it.get("org_level") or "集团总部").strip()
        if lvl not in ORG_LEVEL:
            lvl = "未知"
        pid = pid_of(cid, name)
        rec = {
            "person_id": pid, "company_id": cid, "company": company, "name": name,
            "title": title, "role_type": rt, "role_family": rf, "org_level": lvl,
            "dept": norm(it.get("dept") or ""), "seniority": sen, "evidence_type": et,
            "source_url": (it.get("source_url") or "").strip(), "quote": (it.get("quote") or "").strip(),
            "confidence": conf, "status": status,
            "notes": (it.get("notes") or reason or "").strip(),
        }
        if pid in index:
            old = rows[index[pid]]
            for k, v in rec.items():
                if v or k == "status":
                    old[k] = v
            if reason and not old.get("notes"):
                old["notes"] = reason
            updated += 1
        else:
            if reason:
                rec["notes"] = (rec["notes"] + "；" + reason).strip("；")
            rows.append(rec)
            index[pid] = len(rows) - 1
            added += 1
    write_csv(path, PERSONS_COLUMNS, rows)
    print(f"[add-persons] total={len(rows)} added={added} updated={updated} "
          f"skipped={skipped} off_target={rejected}")


def cmd_add_phones(a):
    campaign = _campaign_dir(a.campaign)
    meta = read_meta(campaign)
    market = meta.get("market", "CN")
    persons = {r["person_id"]: r for r in read_csv(campaign / "persons.csv", PERSONS_COLUMNS)}
    by_key = {(key_of(r["company"]), key_of(r["name"])): r["person_id"] for r in persons.values()}
    path = campaign / "phones.jsonl"
    if any(Path(x).resolve() == path.resolve() for x in a.data):
        raise SystemExit("ERROR: --data 不能指向 campaign 的 phones.jsonl（它是本命令的输出文件，会被覆盖）；"
                         "请把输入批次放在 evidence/ 等目录")
    rows = read_jsonl(path)
    index = {(r.get("person_id"), r.get("value")): i for i, r in enumerate(rows)}
    added = updated = skipped = 0
    for it in load_data(a.data):
        pid = (it.get("person_id") or "").strip()
        if not pid:
            pid = by_key.get((key_of(it.get("company") or ""), key_of(it.get("name") or "")), "")
        if pid not in persons:
            print(f"[warn] skip phone（person 未入库）: {json.dumps(it, ensure_ascii=False)[:90]}", file=sys.stderr)
            skipped += 1
            continue
        value, _ = normalize_phone(it.get("value") or it.get("phone") or "", market)
        if not value or not E164.match(value):
            print(f"[warn] skip phone（无法规范为 E.164）: {it.get('value')!r}", file=sys.stderr)
            skipped += 1
            continue
        pt = (it.get("phone_type") or "").strip().lower()
        if pt not in PHONE_TYPE:
            pt = infer_phone_type(value, market)
        src = (it.get("source") or "manual").strip()
        if src not in PHONE_SOURCE:
            src = "manual"
        ob = (it.get("owner_basis") or "unknown").strip()
        if ob not in OWNER_BASIS:
            ob = "unknown"
        rec = {
            "person_id": pid, "company": persons[pid]["company"], "name": persons[pid]["name"],
            "channel": "call", "value": value, "phone_type": pt, "owner_basis": ob,
            "source": src, "source_url": (it.get("source_url") or "").strip(),
            "confidence": ((it.get("confidence") or "medium").strip().lower()
                           if (it.get("confidence") or "").strip().lower() in CONFIDENCE else "low"),
            "evidence": (it.get("evidence") or "").strip(),
            "consent_ref": (it.get("consent_ref") or "").strip(),
        }
        k = (pid, value)
        if k in index:
            rows[index[k]] = rec
            updated += 1
        else:
            rows.append(rec)
            index[k] = len(rows) - 1
            added += 1
    write_jsonl(path, rows)
    print(f"[add-phones] added={added} updated={updated} skipped={skipped} total={len(rows)}")


# ---------------------------------------------------------------- 构建与校验

def sync_person_roles(campaign, meta, persons):
    """按当前 funnel.json.target_roles 重算 role_type 口径：
    口径内被标 off_target 的自动恢复，口径外仍 active 的改标 off_target（不拉黑、不删行）。"""
    targets = set(meta.get("target_roles") or DEFAULT_TARGET_ROLES)
    changed = 0
    for p in persons:
        allowed = "all" in targets or not (p.get("role_type") or "") or p["role_type"] in targets
        st = p.get("status") or "active"
        if not allowed:
            if st in ("active", "candidate", "needs_evidence"):
                p["status"] = "off_target"
                changed += 1
        elif st == "off_target":
            p["status"] = "active" if (p.get("source_url") or "").strip() else "needs_evidence"
            changed += 1
    if changed:
        write_csv(campaign / "persons.csv", PERSONS_COLUMNS, persons)
    return persons


def build_rows(campaign):
    meta = read_meta(campaign)
    market = meta.get("market", "CN")
    wanted_types = set(meta.get("phone_types") or ["mobile"])
    channels = set(meta.get("channels") or ["call"])
    per_max = int(meta.get("per_company_max") or 2)
    roster = read_csv(campaign / "roster.csv", ROSTER_COLUMNS)
    persons = read_csv(campaign / "persons.csv", PERSONS_COLUMNS)
    persons = sync_person_roles(campaign, meta, persons)
    phones = read_jsonl(campaign / "phones.jsonl")

    # 一号一人：同一号码被 ≥2 个不同目标人使用 → 全部 conflict（口径外的人不参与冲突判定）
    eligible_ids = {p["person_id"] for p in persons if p["status"] not in ("rejected", "off_target")}
    by_value = defaultdict(set)
    for ph in phones:
        if ph["person_id"] in eligible_ids:
            by_value[ph["value"]].add(ph["person_id"])
    conflict_values = {v for v, s in by_value.items() if len(s) > 1}

    pmap = {p["person_id"]: p for p in persons}
    rows = []
    for ph in phones:
        p = pmap.get(ph["person_id"])
        if not p:
            continue
        lead = next((r for r in roster if r["company_id"] == p["company_id"]), {})
        ob = ph.get("owner_basis") or "unknown"
        status, note = "ready", ""
        if p["status"] in ("rejected", "off_target"):
            continue  # 非本次目标角色（如未要求法人/HR），不进入交付
        if p["status"] != "active":
            status, note = "needs_verification", f"岗位人状态={p['status']}（缺证据或待确认）"
        elif ph["value"] in conflict_values:
            status, note = "conflict", "同一号码对应多位联系人，无法确认归属"
        elif ph["channel"] not in channels:
            continue
        elif ob not in ("person_direct", "role_contact"):
            status, note = "needs_verification", f"owner_basis={ob}（部门窗口/归属未知，不绑定到个人）"
        elif ph.get("source") == "guessed" or ph.get("confidence") == "low":
            status, note = "needs_verification", "推断或低置信度坐标"
        elif ph["phone_type"] not in wanted_types:
            status, note = "needs_verification", f"phone_type={ph['phone_type']} 不在目标类型内"
        elif p.get("confidence") == "low":
            status, note = "needs_verification", "人岗证据置信度低"
        elif not ph.get("source_url") or not ph.get("evidence"):
            status, note = "needs_verification", "缺 source_url / evidence 原文"

        rows.append({
            "company": lead.get("company") or p["company"],
            "company_id": p["company_id"],
            "group": lead.get("group", ""),
            "ownership": lead.get("ownership", ""),
            "scale": lead.get("scale", ""),
            "city": lead.get("city", ""),
            "person_id": p["person_id"],
            "name": p["name"],
            "title": p["title"],
            "role_type": p["role_type"],
            "role_family": p["role_family"],
            "seniority": p["seniority"],
            "org_level": p["org_level"],
            "channel": ph["channel"],
            "value": ph["value"],
            "phone_type": ph["phone_type"],
            "owner_basis": ob,
            "source": ph.get("source", ""),
            "source_url": ph.get("source_url", "") or p.get("source_url", ""),
            "confidence": ph.get("confidence", ""),
            "evidence": ph.get("evidence", ""),
            "status": status,
            "status_note": note,
            "notes": p.get("notes", ""),
        })

    # 每公司 ≤ per_max 名 ready 联系人（按职级/置信度排序保留）
    sen_rank = {"分管高管": 5, "部门负责人": 4, "专业负责人": 3, "经办人": 2, "未知": 1}
    conf_rank = {"high": 3, "medium": 2, "low": 1}
    by_company = defaultdict(list)
    for r in rows:
        if r["status"] == "ready":
            by_company[r["company_id"]].append(r)
    for cid, grp in by_company.items():
        def _rep(pid):
            rs = [r for r in grp if r["person_id"] == pid]
            return sorted(rs, key=lambda r: (-sen_rank.get(r["seniority"], 1),
                                             -conf_rank.get(r["confidence"], 1), r["value"]))[0]
        order = sorted({r["person_id"] for r in grp},
                       key=lambda pid: (-sen_rank.get(_rep(pid)["seniority"], 1),
                                        -conf_rank.get(_rep(pid)["confidence"], 1), pid))
        keep, drop_note = [], {}
        for pid in order:
            rep = _rep(pid)
            if len(keep) >= per_max:
                drop_note[pid] = f"同公司超过 {per_max} 人上限"
                continue
            if any(_rep(k)["title"] == rep["title"] and _rep(k)["seniority"] == rep["seniority"]
                   for k in keep):
                drop_note[pid] = (f"同公司已有同岗位同职级联系人（{rep['title']} / {rep['seniority']}），"
                                  f"备选需岗位或职级不同")
                continue
            keep.append(pid)
        for pid, note in drop_note.items():
            for r in grp:
                if r["person_id"] == pid:
                    r["status"], r["status_note"] = "company_cap", note

    rows.sort(key=lambda r: (r["company"], -sen_rank.get(r["seniority"], 1), r["value"]))
    return meta, roster, persons, rows


def compute_report(meta, roster, persons, rows):
    target = int(meta.get("target_companies") or 0)
    ready = [r for r in rows if r["status"] == "ready"]
    comp_any = {p["company_id"] for p in persons}
    comp_ready = {r["company_id"] for r in ready}
    by_ownership = Counter(r["ownership"] or "未知" for r in roster)
    by_scale = Counter(r["scale"] or "未知" for r in roster)
    by_city = Counter(r["city"] or "未知" for r in roster)
    groups = {key_of(r["group"] or r["company"]) for r in roster}
    ready_groups = {key_of(r["group"] or r["company"]) for r in ready}
    require_own = meta.get("require_ownership") or []
    own_ok = None
    if require_own:
        hit = sum(by_ownership.get(o, 0) for o in require_own)
        own_ok = {"required": require_own, "count": hit, "ratio": round(hit / max(len(roster), 1), 3),
                  "pass": hit >= max(1, len(roster) // 3) if roster else False}

    report = {
        "generated_at": now_iso(),
        "market": meta.get("market"),
        "target": {"companies": target, "role_families": meta.get("role_families"),
                   "phone_types": meta.get("phone_types"), "per_company_max": meta.get("per_company_max")},
        "stage1_roster": {
            "companies": len(roster),
            "distinct_groups": len(groups),
            "pool_ratio_vs_target": round(len(roster) / target, 2) if target else None,
            "by_ownership": dict(by_ownership),
            "by_scale": dict(by_scale),
            "top_cities": dict(by_city.most_common(15)),
            "ownership_check": own_ok,
        },
        "stage2_persons": {
            "total": len(persons),
            "by_status": dict(Counter(p["status"] for p in persons)),
            "by_role_family": dict(Counter(p["role_family"] for p in persons)),
            "by_seniority": dict(Counter(p["seniority"] for p in persons)),
            "by_role_type": dict(Counter(p["role_type"] for p in persons)),
            "companies_with_person": len(comp_any),
        },
        "stage3_coordinates": {
            "rows": len(rows),
            "ready": len(ready),
            "by_status": dict(Counter(r["status"] for r in rows)),
            "ready_companies": len(comp_ready),
            "ready_distinct_groups": len(ready_groups),
            "ready_distinct_phones": len({r["value"] for r in ready}),
            "ready_by_phone_type": dict(Counter(r["phone_type"] for r in ready)),
            "ready_by_confidence": dict(Counter(r["confidence"] for r in ready)),
            "ready_by_owner_basis": dict(Counter(r["owner_basis"] for r in ready)),
            "conversion": {
                "roster_to_person": round(len(comp_any) / max(len(roster), 1), 3),
                "person_to_ready_company": round(len(comp_ready) / max(len(comp_any), 1), 3),
            },
        },
        "gaps": {
            "companies_without_person": [r["company"] for r in roster if r["company_id"] not in comp_any][:80],
            "companies_without_ready": [r["company"] for r in roster if r["company_id"] not in comp_ready][:80],
            "persons_without_ready_phone": [
                f"{p['company']} / {p['name']}" for p in persons
                if p["status"] == "active" and p["person_id"] not in {r["person_id"] for r in ready}][:80],
        },
    }
    return report


def cmd_build(a):
    campaign = _campaign_dir(a.campaign)
    meta, roster, persons, rows = build_rows(campaign)
    write_csv(campaign / "contacts_ready.csv", READY_COLUMNS, rows)
    report = compute_report(meta, roster, persons, rows)
    (campaign / "funnel_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    s1, s2, s3 = report["stage1_roster"], report["stage2_persons"], report["stage3_coordinates"]
    print(f"[build] roster={s1['companies']} groups={s1['distinct_groups']} persons={s2['total']} "
          f"rows={s3['rows']} ready={s3['ready']} ready_companies={s3['ready_companies']} "
          f"ready_groups={s3['ready_distinct_groups']} phones={s3['ready_distinct_phones']}")
    return 0


def cmd_validate(a):
    campaign = _campaign_dir(a.campaign)
    meta = read_meta(campaign)
    rows = read_csv(campaign / "contacts_ready.csv", READY_COLUMNS)
    problems = []
    seen = set()
    val_owner = defaultdict(set)
    comp_people = defaultdict(set)
    for i, r in enumerate(rows, 1):
        sig = (r["person_id"], r["channel"], r["value"])
        if sig in seen:
            problems.append(f"line {i}: 坐标重复 {sig}")
        seen.add(sig)
        if r["status"] not in VALID_STATUS:
            problems.append(f"line {i}: 未知 status={r['status']!r}")
        if r["status"] != "ready":
            continue
        if not E164.match(r["value"]):
            problems.append(f"line {i}: 非 E.164 号码 {r['value']!r}")
        if r["phone_type"] not in PHONE_TYPE:
            problems.append(f"line {i}: 非法 phone_type={r['phone_type']!r}")
        if r["phone_type"] not in (meta.get("phone_types") or []):
            problems.append(f"line {i}: phone_type={r['phone_type']} 不在目标类型内")
        if r["owner_basis"] not in ("person_direct", "role_contact"):
            problems.append(f"line {i}: owner_basis={r['owner_basis']} 不得进入 ready")
        if r["source"] == "guessed" or r["confidence"] == "low":
            problems.append(f"line {i}: guessed/low 置信度不得为 ready")
        if not r["source_url"] or not r["evidence"]:
            problems.append(f"line {i}: ready 缺 source_url/evidence")
        if not r["title"] or not r["name"]:
            problems.append(f"line {i}: 缺岗位人姓名或岗位")
        targets = meta.get("target_roles") or list(DEFAULT_TARGET_ROLES)
        if "all" not in targets and r.get("role_type") and r["role_type"] not in targets:
            problems.append(f"line {i}: role_type={r['role_type']} 不在目标角色 {targets} 内")
        val_owner[r["value"]].add(r["person_id"])
        comp_people[r["company_id"]].add(r["person_id"])
    for v, s in val_owner.items():
        if len(s) > 1:
            problems.append(f"号码 {v} 在 ready 中对应多位联系人: {sorted(s)}")
    per_max = int(meta.get("per_company_max") or 2)
    for cid, s in comp_people.items():
        if len(s) > per_max:
            problems.append(f"公司 {cid} ready 联系人数 {len(s)} 超过上限 {per_max}")

    # 覆盖率提示（非硬错，仅 warn）
    report = json.loads((campaign / "funnel_report.json").read_text(encoding="utf-8")) if (campaign / "funnel_report.json").exists() else {}
    warns = []
    if report:
        t = report["target"]["companies"]
        if report["stage1_roster"]["companies"] < t * 1.5:
            warns.append(f"企业池 {report['stage1_roster']['companies']} < 目标×1.5（{t * 1.5:.0f}），Stage1 未达标")
        if t and report["stage3_coordinates"]["ready_distinct_groups"] < t * 0.8:
            warns.append(f"ready 覆盖集团数 {report['stage3_coordinates']['ready_distinct_groups']} < 目标×0.8（{t * 0.8:.0f}），存在单集团刷量风险")
        oc = report["stage1_roster"].get("ownership_check")
        if oc and not oc.get("pass"):
            warns.append(f"要求的国央企占比未达标：{oc}")

    for w in warns:
        print(f"[warn] {w}")
    if problems:
        print(f"[validate] FAIL issues={len(problems)}")
        for p in problems[:30]:
            print("  -", p)
        return 2
    print(f"[validate] PASS rows={len(rows)} ready={sum(1 for r in rows if r['status'] == 'ready')} warns={len(warns)}")
    return 0


def cmd_report(a):
    campaign = _campaign_dir(a.campaign)
    meta, roster, persons, rows = build_rows(campaign)
    rep = compute_report(meta, roster, persons, rows)
    s1, s2, s3 = rep["stage1_roster"], rep["stage2_persons"], rep["stage3_coordinates"]
    print(f"== 目标：{rep['target']['companies']} 家企业 / 岗位族 {rep['target']['role_families']} / 电话 {rep['target']['phone_types']}")
    print(f"Stage1 企业池：{s1['companies']} 家（{s1['distinct_groups']} 个集团，池/目标={s1['pool_ratio_vs_target']}）")
    print("  所有制：", json.dumps(s1["by_ownership"], ensure_ascii=False))
    print("  规模档：", json.dumps(s1["by_scale"], ensure_ascii=False))
    print("  城市Top：", json.dumps(s1["top_cities"], ensure_ascii=False))
    if s1["ownership_check"]:
        print("  国央企校验：", json.dumps(s1["ownership_check"], ensure_ascii=False))
    print(f"Stage2 岗位人：{s2['total']} 人，覆盖 {s2['companies_with_person']} 家企业；状态 {s2['by_status']}")
    print(f"Stage3 坐标：ready {s3['ready']} 条，覆盖 {s3['ready_companies']} 家 / {s3['ready_distinct_groups']} 集团 / "
          f"{s3['ready_distinct_phones']} 个不同号码；状态 {s3['by_status']}")
    print("  置信度：", json.dumps(s3["ready_by_confidence"], ensure_ascii=False))
    print("  缺口：无岗位人企业 %d 家，无 ready 企业 %d 家，有岗无人号的 active 人 %d 位" % (
        len(rep["gaps"]["companies_without_person"]), len(rep["gaps"]["companies_without_ready"]),
        len(rep["gaps"]["persons_without_ready_phone"])))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="role_funnel.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.add_argument("--campaign", required=True)
    p.add_argument("--market", default="CN"); p.add_argument("--target", default="30")
    p.add_argument("--role-family", default="design_management"); p.add_argument("--phone-type", default="mobile")
    p.add_argument("--channel", default="call"); p.add_argument("--target-role", default="")
    p.add_argument("--require-ownership", default=""); p.add_argument("--per-company", default="2")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("seed"); p.add_argument("--campaign", required=True); p.add_argument("--file", required=True)
    p.set_defaults(fn=cmd_seed)

    p = sub.add_parser("add-companies"); p.add_argument("--campaign", required=True)
    p.add_argument("--data", nargs="+", required=True); p.set_defaults(fn=cmd_add_companies)

    p = sub.add_parser("add-persons"); p.add_argument("--campaign", required=True)
    p.add_argument("--data", nargs="+", required=True); p.set_defaults(fn=cmd_add_persons)

    p = sub.add_parser("add-phones"); p.add_argument("--campaign", required=True)
    p.add_argument("--data", nargs="+", required=True); p.set_defaults(fn=cmd_add_phones)

    p = sub.add_parser("build"); p.add_argument("--campaign", required=True); p.set_defaults(fn=cmd_build)
    p = sub.add_parser("validate"); p.add_argument("--campaign", required=True); p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("report"); p.add_argument("--campaign", required=True); p.set_defaults(fn=cmd_report)

    a = ap.parse_args()
    rc = a.fn(a)
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
