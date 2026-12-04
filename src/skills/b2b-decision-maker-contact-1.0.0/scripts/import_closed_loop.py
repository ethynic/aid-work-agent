#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闭环导入：把「同页姓名一致闭环」验证过的法人/高管手机号批量写入 Contact Pack。

实战来源：CN-mfg-sme-20261203 campaign 的 import_verified.py（1000 条 ready / 0 issues）。

输入 JSON（每批一个文件，字段）:
  [{"company","city","industry","name","phone","title","source_url","evidence"}, ...]

闭环校验（evidence 必须证明手机属于法人/高管本人）:
  模式A 商铺页:   evidence 含「法定代表人/法人代表」且出现姓名
  模式B 黄页页:   evidence 匹配 法人[:：]<姓名>（在线联系同号）
  模式C 高管职位: evidence 含 总经理/董事长/厂长/执行董事 且出现姓名

用法:
  python scripts/import_closed_loop.py --campaign <campaign> --data ver_batchN.json
幂等: 脚本内部对 company/phone 双重去重，重复导入 0 新增，可安全重跑（中断恢复）。
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve_campaign(campaign):
    """campaign 目录解析（我方适配）：统一复用 contact_pack.resolve_campaign_root——
    纯名称解析进租户存储（AID_TENANT_ID 注入，缺身份 fail-fast），绝对路径仅调试/单测。"""
    from contact_pack import resolve_campaign_root
    return str(resolve_campaign_root(campaign))

LOOP_KEYWORDS = ["法定代表人", "法人代表", "总经理", "董事长", "厂长", "执行董事"]
SOURCE_OVERRIDE = "directory"  # 名录/黄页来源统一归一化，避免 validate 枚举 issue
DEFAULT_TITLE = "法定代表人"
DEFAULT_ROLE = "owner"


def e164(raw):
    if not raw:
        return ""
    num = re.sub(r"[^\d]", "", str(raw))
    if num.startswith("86") and len(num) >= 12:
        num = num[2:]
    if len(num) == 11 and num.startswith("1") and num[1] in "3456789":
        return "+86" + num
    return ""


def load_csv(root, name):
    path = os.path.join(root, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def closed_loop_ok(name, ev_text):
    """evidence 文本是否构成闭环。返回 (ok, role_override) 二元组。

    2026-12-04 用户裁决放宽（对齐 workbuddy 实测产出口径并修正其缺陷）：
    页面同时给出「联系人+手机」与法人/高管身份字段即闭环成立——手机归属页面
    明示的联系人本人（页面直证，归属可靠）；联系人姓名 != 法人姓名时不再拒绝，
    改为身份如实降级 role_override=「联系人」（不冒认法人姓名；workbuddy 原实现
    此场景误标「法定代表人」，属已知缺陷）。同页同名保持原身份（法定代表人等）。

    Returns:
        (True, None)      同页同名或仅高管职位，身份按页面/默认
        (True, "联系人")  页面有法人字段但联系人不同名，身份降级
        (False, None)     不闭环（缺身份字段 / 缺姓名）
    """
    if not name or not ev_text:
        return False, None
    # 交叉校验：两处姓名都能提取且不一致 -> 身份降级为「联系人」（不再拒绝）
    tail = r"(?:手机|电话|的|[，,。、；;\s]|$)"
    m_contact = re.search(r"联系人([\u4e00-\u9fa5]{2,4}?)" + tail, ev_text)
    m_fr = re.search(r"(?:法定代表人|法人代表)(?:为|：|:|\s)?([\u4e00-\u9fa5]{2,4}?)" + tail, ev_text)
    mismatch = bool(m_contact and m_fr and m_contact.group(1) != m_fr.group(1))
    # 身份字段必须存在（法人/高管职位），且出现该姓名
    has_identity = (
        "法定代表人" in ev_text or "法人代表" in ev_text
        or re.search(r"法人[:：]\s*" + re.escape(name), ev_text)
        or any(k in ev_text for k in LOOP_KEYWORDS)
    )
    if not has_identity:
        return False, None
    if name not in ev_text:
        return False, None
    return True, ("联系人" if mismatch else None)


def main():
    ap = argparse.ArgumentParser(description="闭环导入法人/高管手机号")
    ap.add_argument("--campaign", required=True, help="campaign 目录名（纯名称解析进租户存储）")
    ap.add_argument("--data", required=True, help="ver_batchN.json 路径")
    ap.add_argument("--source", default=SOURCE_OVERRIDE,
                    help="source 归一化值（名录站默认 directory）")
    args = ap.parse_args()

    root = _resolve_campaign(args.campaign)
    if not os.path.isdir(root):
        sys.exit(f"ERROR: campaign dir not found: {root}")
    with open(args.data, encoding="utf-8") as f:
        items = json.load(f)

    leads = load_csv(root, "leads.csv")
    contacts = load_csv(root, "contacts.csv")
    existing_companies = {r["company"].strip() for r in leads}
    existing_phones = set()
    ev_path = os.path.join(root, "channel_evidence.jsonl")
    existing_ev = []
    if os.path.exists(ev_path):
        with open(ev_path, encoding="utf-8") as f:
            for l in f:
                if l.strip():
                    try:
                        e = json.loads(l)
                        existing_ev.append(e)
                        existing_phones.add(e["value"])
                    except json.JSONDecodeError:
                        pass

    new_leads, new_contacts, new_ev = [], [], []
    skipped = {"dup_company": 0, "dup_phone": 0, "bad_phone": 0, "no_closed_loop": 0}
    for it in items:
        company = (it.get("company") or "").strip()
        name = (it.get("name") or "").strip()
        phone = e164(it.get("phone") or "")
        if not company or not name or not phone:
            skipped["bad_phone"] += 1
            continue
        ev_text = it.get("evidence") or ""
        ok, role_override = closed_loop_ok(name, ev_text)
        if not ok:
            skipped["no_closed_loop"] += 1
            continue
        if company in existing_companies:
            skipped["dup_company"] += 1
            continue
        if phone in existing_phones:
            skipped["dup_phone"] += 1
            continue

        cid = "v" + str(len(existing_ev) + len(new_ev) + 1)
        title = it.get("title") or DEFAULT_TITLE
        role = it.get("role") or DEFAULT_ROLE
        if role_override:
            # 联系人 != 法人：身份如实降级（覆盖页面/上游给的法人头衔），避免冒认
            title, role = role_override, "unknown"
        src = args.source
        src_url = it.get("source_url") or ""
        city = it.get("city") or ""
        industry = it.get("industry") or ""

        new_leads.append({
            "company": company, "country": "CN", "city": city, "website": "",
            "industry": industry, "employees": "", "founded": "",
            "source": src, "source_url": src_url, "score": 90,
            "status": "new", "reason": "", "notes": ev_text,
        })
        new_contacts.append({
            "company": company, "contact_id": cid, "name": name, "title": title,
            "role_level": role, "source": src, "source_url": src_url, "notes": ev_text,
        })
        new_ev.append({
            "contact_id": cid, "company": company, "channel": "call", "value": phone,
            "phone_type": "mobile", "source": src, "source_url": src_url,
            "confidence": "high", "verified": True, "evidence": ev_text,
            "consent_ref": "", "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

    if new_leads:
        lead_cols = ["company", "country", "city", "website", "industry", "employees",
                     "founded", "source", "source_url", "score", "status", "reason", "notes"]
        with open(os.path.join(root, "leads.csv"), "a", encoding="utf-8-sig", newline="") as f:
            if not leads:
                w = csv.DictWriter(f, fieldnames=lead_cols)
                w.writeheader()
            w = csv.DictWriter(f, fieldnames=lead_cols, extrasaction="ignore")
            w.writerows(new_leads)
    if new_contacts:
        contact_cols = ["company", "contact_id", "name", "title", "role_level",
                        "source", "source_url", "notes"]
        with open(os.path.join(root, "contacts.csv"), "a", encoding="utf-8-sig", newline="") as f:
            if not contacts:
                w = csv.DictWriter(f, fieldnames=contact_cols)
                w.writeheader()
            w = csv.DictWriter(f, fieldnames=contact_cols, extrasaction="ignore")
            w.writerows(new_contacts)
    with open(ev_path, "a", encoding="utf-8") as f:
        for e in new_ev:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    print(f"新增 leads={len(new_leads)} contacts={len(new_contacts)} evidence={len(new_ev)}")
    print(f"跳过: {skipped}")


if __name__ == "__main__":
    main()
