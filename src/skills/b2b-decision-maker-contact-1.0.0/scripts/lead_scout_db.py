#!/usr/bin/env python3
"""AI寻客 —— Contact Pack 落库工具（PostgreSQL 版）。

把 contact_pack.py build 产出的 contacts_ready.csv / contact_pack.json 批量导入
寻客专表 bs_ai_lead_scout_runs / bs_ai_lead_scout_contacts（仍不写 AI获客 的
bs_ai_lead_gen_* 业务库）。文件包继续照常产出（可交付/可人工核对），数据库用于
长期维护、跨轮去重与前台预览。

跨轮去重口径：租户维度唯一键 dedup_key = 公司规范化 | 渠道 | 号码/邮箱规范化。
重复导入或隔天再跑同一批/已挖过的坐标自动跳过（ON CONFLICT DO NOTHING），
导入结果区分「新增 / 跳过已存在」，供回复中如实汇报。

身份来源：AID_TENANT_ID / AID_USER_ID 环境变量（skill_executor 注入的可信
上下文，不信任 LLM 传参）。缺少身份或无库连接时 fail-fast。

子命令:
  import-pack --campaign N [--pack-dir 绝对路径] [--label 摘要]   # 导入 Contact Pack
  import-funnel --campaign N [--pack-dir 绝对路径] [--label 摘要] # 导入角色漏斗交付物
                [--validation-status PASS]                       # （role_funnel.py build 产物）
  list-companies [--limit N] [--run-id ID]                       # 已库公司清单（下一轮排除重挖）
  known-values [--channel call|email] [--out 文件路径]           # 已库坐标集合（抓取前预排除）
  stats [--campaign N] [--run-id ID]                             # 导入汇总统计
"""

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

# 复用 contact_pack 的 campaign 路径解析（AID_TENANT_ID fail-fast、防路径穿越）
# 与 CSV 读取口径（缺列补空），不再自造第二套解析
sys.path.insert(0, str(Path(__file__).resolve().parent))
from contact_pack import (  # noqa: E402
    READY_COLUMNS,
    read_csv,
    resolve_campaign_root,
)
from role_funnel import READY_COLUMNS as FUNNEL_READY_COLUMNS  # noqa: E402

# 平台默认游标 RealDictCursor（字典行），本脚本按元组语义取值（RETURNING id 等），
# 游标必须显式指定 NamedTupleCursor（见 lead_db.py 同款注释）
from psycopg2.extras import NamedTupleCursor  # noqa: E402

VALID_CHANNELS = {"email", "call"}
VALID_STATUS = {"ready", "needs_verification", "suppressed", "company_cap"}

# 表/索引清单（init_tables 快路径就绪性检查用，与下方 DDL 一一对应）
_REQUIRED_RELATIONS = (
    "bs_ai_lead_scout_runs", "idx_bs_ailscr_tenant",
    "bs_ai_lead_scout_contacts",
    "ux_bs_ailsc_tenant_dedup", "idx_bs_ailsc_tenant_time", "idx_bs_ailsc_run",
)


# ---------- 身份与连接 ----------

def get_identity():
    tenant_id = (os.environ.get("AID_TENANT_ID")
                 or os.environ.get("CURRENT_TENANT_ID") or "").strip()
    user_id = (os.environ.get("AID_USER_ID")
               or os.environ.get("CURRENT_USER_ID") or "").strip()
    if not tenant_id or not user_id:
        print("ERROR: 缺少可信执行身份（AID_TENANT_ID / AID_USER_ID），"
              "本工具必须经 skill_execute 在智能体执行上下文中调用")
        sys.exit(2)
    return tenant_id, user_id


def get_web_base_url():
    """前端入口域名：AID_WEB_BASE_URL（skill_environment 注入）> PUBLIC_BASE_URL > 生产默认。

    record_page_url 是用户直接点击的跳转链接，必须给完整绝对 URL——LLM 引用
    相对路径时会自作主张补域名（2026-12-08 事故：拼成 www.aidingyi.cn 落到
    官网营销站 404），工具端直接给绝对 URL，不留让 LLM 拼接的空间。
    """
    for name in ("AID_WEB_BASE_URL", "PUBLIC_BASE_URL"):
        value = (os.environ.get(name) or "").strip().rstrip("/")
        if value:
            return value
    return "https://agent.aidingyi.cn"


def get_conn():
    from src.db.database import (
        get_db_connection as _get_conn,
        get_postgres_pool,
        init_postgres_pool,
    )
    if get_postgres_pool() is None:
        init_postgres_pool()
    return _get_conn()


# ---------- 规范化（去重键） ----------

def norm_company(raw: str) -> str:
    """公司名规范化：NFKC 归一 + 去括号后缀形态差异不展开（保守规范化，
    仅消空白/全半角/大小写差异；同名不同实体极罕见，宁误跳过不重复入库）。"""
    v = unicodedata.normalize("NFKC", (raw or "")).strip().lower()
    return re.sub(r"\s+", "", v)


def norm_value(channel: str, raw: str) -> str:
    """坐标规范化：email 转小写去空白；电话仅保留数字（兼容 +86/连字符/空格
    写法差异），大陆手机号去 86 前缀（与 contact_pack.infer_phone_type 同口径）。"""
    v = unicodedata.normalize("NFKC", (raw or "")).strip()
    if channel == "email":
        return v.lower()
    digits = re.sub(r"\D", "", v)
    if len(digits) == 13 and digits.startswith("86") and digits[2:].startswith("1"):
        digits = digits[2:]
    return digits


def build_dedup_key(row: dict) -> str:
    channel = (row.get("channel") or "").strip().lower()
    value = norm_value(channel, row.get("value") or "")
    company = norm_company(row.get("company") or "")
    # 号码/邮箱级去重（不含联系人名）：同公司同坐标换名重挖也排除（用户口径
    # 「第二天再跑要排除之前已抓获的数据」）；同名不同人共用坐标极罕见，宁误跳过
    return f"{company}|{channel}|{value}"


# ---------- 建表 ----------

def init_tables():
    """寻客专表幂等建表（SKILL.md init_script: lead_scout_db.py，SkillLoader 启动时调用）。

    外键完整性由应用层保证（database_dev.md 禁止数据库外键）。
    快路径（就绪即返回）避免多容器并发启动 DDL 锁交叉（参照 lead_db.py P3-4 修复）。
    """
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        cur.execute(
            "SELECT count(*) FROM unnest(%s::text[]) AS t(name) "
            "WHERE to_regclass('public.' || name) IS NULL",
            (list(_REQUIRED_RELATIONS),))
        if cur.fetchone()[0] == 0:
            return
        cur.execute("""
            CREATE TABLE IF NOT EXISTS bs_ai_lead_scout_runs (
                id SERIAL PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                user_id TEXT,
                session_id TEXT,
                campaign TEXT NOT NULL,
                label TEXT,
                market TEXT,
                business TEXT,
                companies_total INT DEFAULT 0,
                contacts_new INT DEFAULT 0,
                contacts_skipped INT DEFAULT 0,
                validation_status TEXT,
                pack_dir TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_bs_ailscr_tenant "
                    "ON bs_ai_lead_scout_runs(tenant_id, created_at)")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS bs_ai_lead_scout_contacts (
                id SERIAL PRIMARY KEY,
                run_id INT,
                tenant_id TEXT NOT NULL,
                user_id TEXT,
                company_name TEXT,
                country TEXT,
                city TEXT,
                industry TEXT,
                contact_name TEXT,
                title TEXT,
                role_level TEXT,
                channel TEXT,
                value TEXT,
                phone_type TEXT,
                source TEXT,
                source_url TEXT,
                confidence TEXT,
                evidence TEXT,
                status TEXT,
                status_note TEXT,
                notes TEXT,
                dedup_key TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # 租户维度跨轮去重唯一键；公司规范名|渠道|坐标规范化|联系人规范名
        cur.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS ux_bs_ailsc_tenant_dedup
            ON bs_ai_lead_scout_contacts(tenant_id, dedup_key)
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_bs_ailsc_tenant_time "
                    "ON bs_ai_lead_scout_contacts(tenant_id, created_at DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_bs_ailsc_run "
                    "ON bs_ai_lead_scout_contacts(run_id)")
        conn.commit()


# ---------- 角色漏斗（role_funnel.py）行映射 ----------

# funnel 独有状态 → 库内合法状态。库表与前端筛选白名单不含 conflict；
# 「一号多人」降级为待核验，status_note 保留原因与原状态（与合法业务态可区分）
FUNNEL_STATUS_MAP = {"conflict": "needs_verification"}


def map_funnel_status(status: str) -> str:
    s = (status or "").strip().lower()
    if s in VALID_STATUS:
        return s
    return FUNNEL_STATUS_MAP.get(s, "needs_verification")


# funnel READY_COLUMNS 中库表没有专列的字段 → 拼进 notes 保留（管理员直读口径）
_FUNNEL_NOTES_FIELDS = [
    ("role_type", "角色类型"), ("role_family", "岗位族"), ("org_level", "组织层级"),
    ("owner_basis", "号码归属"), ("group", "集团"), ("ownership", "所有制"), ("scale", "规模档"),
]


def funnel_context_notes(r: dict) -> str:
    extras = "；".join(
        f"{label}:{(r.get(key) or '').strip()}"
        for key, label in _FUNNEL_NOTES_FIELDS
        if (r.get(key) or "").strip() and (r.get(key) or "").strip() != "未知"
    )
    base = (r.get("notes") or "").strip()
    if extras and base:
        return f"{base}；{extras}"
    return extras or base


def funnel_row_to_contact_row(r: dict, market: str) -> dict:
    """funnel contacts_ready.csv 一行 → 寻客专表列字典（与 import-pack 同键位）。"""
    status = map_funnel_status(r.get("status"))
    status_note = (r.get("status_note") or "").strip()
    if (r.get("status") or "").strip().lower() == "conflict":
        status_note = (status_note + "；原状态:conflict").strip("；")
    return {
        "company": (r.get("company") or "").strip(),
        "country": market,
        "city": (r.get("city") or "").strip(),
        "industry": (r.get("role_family") or "").strip(),
        "name": (r.get("name") or "").strip(),
        "title": (r.get("title") or "").strip(),
        "role_level": (r.get("seniority") or "").strip(),
        "channel": (r.get("channel") or "").strip().lower(),
        "value": (r.get("value") or "").strip(),
        "phone_type": (r.get("phone_type") or "").strip(),
        "source": (r.get("source") or "").strip(),
        "source_url": (r.get("source_url") or "").strip(),
        "confidence": (r.get("confidence") or "").strip(),
        "evidence": (r.get("evidence") or "").strip(),
        "status": status,
        "status_note": status_note,
        "notes": funnel_context_notes(r),
    }


# ---------- 子命令 ----------

def cmd_import_pack(args):
    tenant_id, user_id = get_identity()
    session_id = (os.environ.get("AID_SESSION_ID")
                  or os.environ.get("CURRENT_SESSION_ID") or "").strip()

    if args.pack_dir:
        root = Path(args.pack_dir)
        if not root.is_absolute():
            print(json.dumps({"success": False,
                              "error": "--pack-dir 必须传绝对路径（或改用 --campaign 纯名称）"},
                             ensure_ascii=False))
            return 1
    else:
        if not (args.campaign or "").strip():
            print(json.dumps({"success": False,
                              "error": "--campaign 不能为空（传 pack 纯名称）"},
                             ensure_ascii=False))
            return 1
        root = resolve_campaign_root(args.campaign)

    ready_path = root / "contacts_ready.csv"
    if not ready_path.exists():
        print(json.dumps({"success": False,
                          "error": f"contacts_ready.csv 不存在: {root}",
                          "hint": "先执行 contact_pack.py build 生成数据包再导入"},
                         ensure_ascii=False))
        return 1
    rows = read_csv(ready_path, READY_COLUMNS)
    if not rows:
        print(json.dumps({"success": False,
                          "error": "contacts_ready.csv 为空，无坐标可导入",
                          "pack_dir": str(root)},
                         ensure_ascii=False))
        return 1

    pack_meta = {}
    pack_json = root / "contact_pack.json"
    if pack_json.exists():
        try:
            pack_meta = json.loads(pack_json.read_text(encoding="utf-8"))
        except Exception:
            pack_meta = {}  # 元信息读不进不阻塞导入，validation 留空
    validation = (pack_meta.get("validation") or {}).get("status", "")
    market = (pack_meta.get("market") or "")
    business = (pack_meta.get("business") or "")

    # 行级清洗：非法渠道/空坐标/空公司跳过并计数（build 已闸门，这里兜底防脏行）
    skipped_invalid = 0
    clean_rows = []
    for r in rows:
        channel = (r.get("channel") or "").strip().lower()
        value = (r.get("value") or "").strip()
        if channel not in VALID_CHANNELS or not value or not (r.get("company") or "").strip():
            skipped_invalid += 1
            continue
        clean_rows.append(r)
    companies_total = len({norm_company(r.get("company")) for r in clean_rows})

    init_tables()
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        # get_db_connection 上下文退出无条件 rollback：写操作必须块内显式 commit
        cur.execute("""
            INSERT INTO bs_ai_lead_scout_runs
                (tenant_id, user_id, session_id, campaign, label, market, business,
                 companies_total, validation_status, pack_dir)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (tenant_id, user_id, session_id,
              (args.campaign or root.name).strip(), (args.label or "").strip(),
              market, business, companies_total, validation, str(root)))
        run_id = cur.fetchone()[0]

        new_count, dup_count = 0, 0
        new_by_status = {}
        for r in clean_rows:
            channel = r["channel"].strip().lower()
            status = (r.get("status") or "").strip().lower()
            cur.execute("""
                INSERT INTO bs_ai_lead_scout_contacts
                    (run_id, tenant_id, user_id, company_name, country, city, industry,
                     contact_name, title, role_level, channel, value, phone_type,
                     source, source_url, confidence, evidence, status, status_note,
                     notes, dedup_key)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (tenant_id, dedup_key) DO NOTHING
                RETURNING id
            """, (run_id, tenant_id, user_id,
                  (r.get("company") or "").strip(),
                  (r.get("country") or "").strip(),
                  (r.get("city") or "").strip(),
                  (r.get("industry") or "").strip(),
                  (r.get("name") or "").strip(),
                  (r.get("title") or "").strip(),
                  (r.get("role_level") or "").strip(),
                  channel,
                  (r.get("value") or "").strip(),
                  (r.get("phone_type") or "").strip(),
                  (r.get("source") or "").strip(),
                  (r.get("source_url") or "").strip(),
                  (r.get("confidence") or "").strip(),
                  (r.get("evidence") or "").strip(),
                  status if status in VALID_STATUS else "needs_verification",
                  (r.get("status_note") or "").strip(),
                  (r.get("notes") or "").strip(),
                  build_dedup_key(r)))
            if cur.fetchone() is None:
                dup_count += 1
            else:
                new_count += 1
                new_by_status[status or "unknown"] = new_by_status.get(status or "unknown", 0) + 1

        cur.execute("""
            UPDATE bs_ai_lead_scout_runs
            SET contacts_new = %s, contacts_skipped = %s
            WHERE id = %s
        """, (new_count, dup_count, run_id))
        conn.commit()

    result = {
        "success": True,
        "run_id": run_id,
        "campaign": (args.campaign or root.name).strip(),
        "pack_dir": str(root),
        "companies_total": companies_total,
        "new": new_count,
        "skipped_existing": dup_count,
        "skipped_invalid": skipped_invalid,
        "new_by_status": new_by_status,
        "validation_status": validation,
        # 租户前台「寻客记录」页跳转链接（完整绝对 URL，含前端入口域名；
        # markdown 链接新 Tab 打开，run_id 预置批次过滤 + expand_menu 展开侧边栏菜单），
        # 供回复话术原样引用——禁止 LLM 再自行拼接域名（2026-12-08 www.aidingyi.cn 事故）
        "record_page_url": (f"{get_web_base_url()}/t/{tenant_id}/ai-lead-scout/contacts"
                            f"?run_id={run_id}&expand_menu=ai-lead-scout"),
    }
    print(json.dumps(result, ensure_ascii=False))
    print(f"[lead-scout-db] imported run_id={run_id} companies={companies_total} "
          f"new={new_count} skipped_existing={dup_count} skipped_invalid={skipped_invalid}")
    return 0


def cmd_import_funnel(args):
    """导入 role_funnel.py build 交付物（contacts_ready.csv + funnel_report.json）。

    与 import-pack 同一套表/去重键/返回结构；差异只在列映射——funnel 的
    role_type/seniority/owner_basis/group 等字段库表无专列，映射进
    role_level/industry/notes（见 funnel_row_to_contact_row）。
    """
    tenant_id, user_id = get_identity()
    session_id = (os.environ.get("AID_SESSION_ID")
                  or os.environ.get("CURRENT_SESSION_ID") or "").strip()

    if args.pack_dir:
        root = Path(args.pack_dir)
        if not root.is_absolute():
            print(json.dumps({"success": False,
                              "error": "--pack-dir 必须传绝对路径（或改用 --campaign 纯名称）"},
                             ensure_ascii=False))
            return 1
    else:
        if not (args.campaign or "").strip():
            print(json.dumps({"success": False,
                              "error": "--campaign 不能为空（传漏斗台账纯名称）"},
                             ensure_ascii=False))
            return 1
        root = resolve_campaign_root(args.campaign)

    ready_path = root / "contacts_ready.csv"
    if not ready_path.exists():
        print(json.dumps({"success": False,
                          "error": f"contacts_ready.csv 不存在: {root}",
                          "hint": "先执行 role_funnel.py build 生成漏斗交付物再导入"},
                         ensure_ascii=False))
        return 1
    rows = read_csv(ready_path, FUNNEL_READY_COLUMNS)
    if not rows:
        print(json.dumps({"success": False,
                          "error": "contacts_ready.csv 为空，无坐标可导入",
                          "pack_dir": str(root)},
                         ensure_ascii=False))
        return 1

    # funnel_report.json 提供口径元信息；读不进不阻塞导入
    report = {}
    report_path = root / "funnel_report.json"
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            report = {}
    target = report.get("target") or {}
    market = (target.get("market") or "CN")
    business = "、".join(target.get("role_families") or []) if isinstance(
        target.get("role_families"), list) else (target.get("role_families") or "")

    # 行级清洗：非法渠道/空坐标/空公司跳过并计数（build 已闸门，这里兜底防脏行）
    skipped_invalid = 0
    clean_rows = []
    for r in rows:
        mapped = funnel_row_to_contact_row(r, market)
        if mapped["channel"] not in VALID_CHANNELS or not mapped["value"] \
                or not mapped["company"]:
            skipped_invalid += 1
            continue
        clean_rows.append(mapped)
    companies_total = len({norm_company(r["company"]) for r in clean_rows})

    init_tables()
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        # get_db_connection 上下文退出无条件 rollback：写操作必须块内显式 commit
        cur.execute("""
            INSERT INTO bs_ai_lead_scout_runs
                (tenant_id, user_id, session_id, campaign, label, market, business,
                 companies_total, validation_status, pack_dir)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (tenant_id, user_id, session_id,
              (args.campaign or root.name).strip(), (args.label or "").strip(),
              market, business, companies_total,
              (args.validation_status or "").strip(), str(root)))
        run_id = cur.fetchone()[0]

        new_count, dup_count = 0, 0
        new_by_status = {}
        for r in clean_rows:
            cur.execute("""
                INSERT INTO bs_ai_lead_scout_contacts
                    (run_id, tenant_id, user_id, company_name, country, city, industry,
                     contact_name, title, role_level, channel, value, phone_type,
                     source, source_url, confidence, evidence, status, status_note,
                     notes, dedup_key)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (tenant_id, dedup_key) DO NOTHING
                RETURNING id
            """, (run_id, tenant_id, user_id,
                  r["company"], r["country"], r["city"], r["industry"],
                  r["name"], r["title"], r["role_level"], r["channel"], r["value"],
                  r["phone_type"], r["source"], r["source_url"], r["confidence"],
                  r["evidence"], r["status"], r["status_note"], r["notes"],
                  build_dedup_key(r)))
            if cur.fetchone() is None:
                dup_count += 1
            else:
                new_count += 1
                new_by_status[r["status"]] = new_by_status.get(r["status"], 0) + 1

        cur.execute("""
            UPDATE bs_ai_lead_scout_runs
            SET contacts_new = %s, contacts_skipped = %s
            WHERE id = %s
        """, (new_count, dup_count, run_id))
        conn.commit()

    result = {
        "success": True,
        "run_id": run_id,
        "campaign": (args.campaign or root.name).strip(),
        "pack_dir": str(root),
        "companies_total": companies_total,
        "new": new_count,
        "skipped_existing": dup_count,
        "skipped_invalid": skipped_invalid,
        "new_by_status": new_by_status,
        "validation_status": (args.validation_status or "").strip(),
        # 租户前台「寻客记录」页跳转链接（完整绝对 URL，含前端入口域名；
        # 与 import-pack 同口径，LLM 原样引用，禁止自行拼接域名）
        "record_page_url": (f"{get_web_base_url()}/t/{tenant_id}/ai-lead-scout/contacts"
                            f"?run_id={run_id}&expand_menu=ai-lead-scout"),
    }
    print(json.dumps(result, ensure_ascii=False))
    print(f"[lead-scout-db] imported funnel run_id={run_id} companies={companies_total} "
          f"new={new_count} skipped_existing={dup_count} skipped_invalid={skipped_invalid}")
    return 0


def cmd_list_companies(args):
    tenant_id, _ = get_identity()
    limit = max(1, min(int(args.limit or 200), 1000))
    conds = ["tenant_id = %s"]
    params: list = [tenant_id]
    if args.run_id:
        conds.append("run_id = %s")
        params.append(args.run_id)
    where = " AND ".join(conds)
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        cur.execute(f"""
            SELECT company_name,
                   count(*) AS coordinates,
                   count(*) FILTER (WHERE status = 'ready') AS ready_coordinates,
                   max(created_at) AS last_imported_at,
                   min(channel) AS any_channel,
                   bool_or(channel = 'call' AND phone_type = 'mobile') AS has_mobile,
                   bool_or(channel = 'email') AS has_email
            FROM bs_ai_lead_scout_contacts
            WHERE {where}
            GROUP BY company_name
            ORDER BY last_imported_at DESC
            LIMIT %s
        """, params + [limit])
        rows = cur.fetchall()
        cur.execute(f"SELECT count(DISTINCT company_name) FROM bs_ai_lead_scout_contacts WHERE {where}",
                    params)
        total = cur.fetchone()[0]
    items = []
    for r in rows:
        items.append({
            "company_name": r.company_name,
            "coordinates": r.coordinates,
            "ready_coordinates": r.ready_coordinates,
            "has_mobile": bool(r.has_mobile),
            "has_email": bool(r.has_email),
            "last_imported_at": r.last_imported_at.isoformat() if r.last_imported_at else None,
        })
    print(json.dumps({"success": True, "total": total, "items": items}, ensure_ascii=False))
    return 0


def cmd_known_values(args):
    """导出已库坐标（规范化后）供抓取前预排除（2026-12-04 借鉴 workbuddy
    load_existing：命中号码直接跳过不抓不导，重跑不浪费详情页抓取）。

    输出与 build_dedup_key 同一规范化口径（norm_value），爬虫侧对抓到的号码
    做同样归一化后比对即可。默认打印 JSON；--out 指定时写纯文本每行一个值。
    """
    tenant_id, _ = get_identity()
    if args.channel and args.channel not in VALID_CHANNELS:
        print(json.dumps({"success": False,
                          "error": f"非法 channel: {args.channel}（可选 email/call）"},
                         ensure_ascii=False))
        return 1
    conds = ["tenant_id = %s"]
    params: list = [tenant_id]
    if args.channel:
        conds.append("channel = %s")
        params.append(args.channel)
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        cur.execute(f"""
            SELECT DISTINCT channel, value
            FROM bs_ai_lead_scout_contacts
            WHERE {" AND ".join(conds)}
        """, params)
        rows = cur.fetchall()
    values = sorted({norm_value(r.channel, r.value) for r in rows if r.value})
    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            print(json.dumps({"success": False,
                              "error": "--out 必须传绝对路径（skill_execute CWD 是临时目录）"},
                             ensure_ascii=False))
            return 1
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(values), encoding="utf-8")
        print(json.dumps({"success": True, "count": len(values), "out": str(out_path)},
                         ensure_ascii=False))
    else:
        print(json.dumps({"success": True, "count": len(values), "values": values},
                         ensure_ascii=False))
    return 0


def cmd_stats(args):
    tenant_id, _ = get_identity()
    conds = ["tenant_id = %s"]
    params: list = [tenant_id]
    if args.run_id:
        conds_c = list(conds) + ["run_id = %s"]
        params_c = params + [args.run_id]
    else:
        conds_c = list(conds)
        params_c = list(params)
    if args.campaign:
        conds.append("campaign = %s")
        params.append(args.campaign.strip())
    with get_conn() as conn, conn.cursor(cursor_factory=NamedTupleCursor) as cur:
        cur.execute(f"""
            SELECT count(*) AS runs,
                   COALESCE(sum(contacts_new), 0) AS contacts_new,
                   COALESCE(sum(contacts_skipped), 0) AS contacts_skipped
            FROM bs_ai_lead_scout_runs WHERE {" AND ".join(conds)}
        """, params)
        r = cur.fetchone()
        cur.execute(f"""
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE status = 'ready') AS ready,
                   count(*) FILTER (WHERE channel = 'call' AND phone_type = 'mobile') AS mobiles,
                   count(*) FILTER (WHERE channel = 'email') AS emails,
                   count(DISTINCT company_name) AS companies
            FROM bs_ai_lead_scout_contacts WHERE {" AND ".join(conds_c)}
        """, params_c)
        c = cur.fetchone()
    print(json.dumps({
        "success": True,
        "runs": r.runs, "contacts_new_total": r.contacts_new,
        "contacts_skipped_total": r.contacts_skipped,
        "contacts": {"total": c.total, "ready": c.ready, "mobile": c.mobiles,
                     "email": c.emails, "companies": c.companies},
    }, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description="AI寻客 Contact Pack 落库工具")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("import-pack", help="导入 contacts_ready.csv 到寻客专表（幂等去重）")
    p.add_argument("--campaign", default="", help="Contact Pack 纯名称（与 contact_pack.py 同口径）")
    p.add_argument("--pack-dir", default="", help="显式 pack 绝对路径（本地调试用，优先于 --campaign）")
    p.add_argument("--label", default="", help="本次寻客目标的一句话摘要（进 runs.label）")
    p.set_defaults(func=cmd_import_pack)

    p = sub.add_parser("import-funnel", help="导入 role_funnel.py 漏斗交付物到寻客专表（幂等去重）")
    p.add_argument("--campaign", default="", help="漏斗台账纯名称（与 contact_pack.py 同口径）")
    p.add_argument("--pack-dir", default="", help="显式台账绝对路径（本地调试用，优先于 --campaign）")
    p.add_argument("--label", default="", help="本次寻客目标的一句话摘要（进 runs.label）")
    p.add_argument("--validation-status", default="",
                   help="validate 结论（如 PASS），validate 通过后导入时显式传入")
    p.set_defaults(func=cmd_import_funnel)

    p = sub.add_parser("list-companies", help="已库公司清单（下一轮排除重挖用）")
    p.add_argument("--run-id", type=int, default=None)
    p.add_argument("--limit", type=int, default=200)
    p.set_defaults(func=cmd_list_companies)

    p = sub.add_parser("known-values", help="导出已库坐标集合（抓取前预排除用）")
    p.add_argument("--channel", default="", help="限定渠道（call/email），缺省全量")
    p.add_argument("--out", default="", help="写纯文本文件（每行一个规范化值，绝对路径）")
    p.set_defaults(func=cmd_known_values)

    p = sub.add_parser("stats", help="导入汇总统计")
    p.add_argument("--campaign", default="")
    p.add_argument("--run-id", type=int, default=None)
    p.set_defaults(func=cmd_stats)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
