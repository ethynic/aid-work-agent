"""AI寻客落库 lead_scout_db.py SQL 集成测试（真实 PostgreSQL，专用测试库）。

验证：建表幂等、contacts_ready.csv 批量导入、租户级跨轮去重（同号码/邮箱
再导入跳过）、runs 统计回写。执行入口：
docker compose -f docker-compose.test-db.yml run --rm sql tests/integration/test_lead_scout_db_sql.py
"""

import argparse
import csv
import io
import json
import uuid
from pathlib import Path

import pytest

from src.db.database import get_db_connection

SCRIPTS = Path(__file__).resolve().parents[2] / "src" / "skills" / "b2b-decision-maker-contact-1.0.0" / "scripts"

pytestmark = pytest.mark.integration

READY_COLUMNS = [
    "company", "country", "city", "industry", "contact_id", "name", "title",
    "role_level", "channel", "value", "phone_type", "source", "source_url",
    "confidence", "evidence", "status", "status_note", "notes",
]


def _write_pack(root: Path, rows: list, validation: str = "pass"):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / "contacts_ready.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=READY_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: (r.get(c) or "") for c in READY_COLUMNS})
    (root / "contact_pack.json").write_text(json.dumps({
        "schema_version": "1.0", "campaign": root.name, "market": "CN",
        "business": "测试行业",
        "counts": {"coordinates": len(rows)},
        "validation": {"status": validation, "issues": []},
    }, ensure_ascii=False), encoding="utf-8")


def _args(pack_dir: str, label: str = ""):
    return argparse.Namespace(campaign="", pack_dir=pack_dir, label=label)


@pytest.fixture()
def tenant_id(monkeypatch):
    tid = f"tenant_scouttest_{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("AID_TENANT_ID", tid)
    monkeypatch.setenv("CURRENT_TENANT_ID", tid)
    monkeypatch.setenv("AID_USER_ID", "user_scouttest")
    monkeypatch.setenv("AID_SESSION_ID", "sess_scouttest")
    yield tid
    # 清理本轮数据（按本轮租户 ID 精确清理）
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM bs_ai_lead_scout_contacts WHERE tenant_id = %s", (tid,))
        cur.execute("DELETE FROM bs_ai_lead_scout_runs WHERE tenant_id = %s", (tid,))
        conn.commit()


def _load_scout_db():
    import importlib.util
    import sys
    saved = sys.path[:]
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            f"lead_scout_db_{uuid.uuid4().hex[:8]}", SCRIPTS / "lead_scout_db.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = saved


def _rows_for_run(pack_dir: Path):
    with open(pack_dir / "contacts_ready.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_import_pack_idempotent_dedup(tenant_id, tmp_path):
    scout_db = _load_scout_db()
    pack1 = tmp_path / "pack1"
    rows = [
        {"company": "北京京安建设工程有限公司", "country": "CN", "city": "北京",
         "contact_name": "张三", "name": "张三", "title": "总经理", "role_level": "decision_maker",
         "channel": "call", "value": "+8613911382193", "phone_type": "mobile",
         "source": "directory", "source_url": "https://example.com/a", "confidence": "high",
         "evidence": "页面同页：法定代表人 张三 电话 13911382193", "status": "ready"},
        {"company": "北京京安建设工程有限公司", "country": "CN", "city": "北京",
         "name": "李四", "title": "采购经理", "channel": "email", "value": "LiSi@Foo.COM",
         "source": "official_site", "source_url": "https://example.com/b", "confidence": "high",
         "evidence": "官网采购联系", "status": "ready"},
        {"company": "惠州中邦旅行社有限公司", "country": "CN", "city": "惠州",
         "name": "周某", "title": "法人", "channel": "call", "value": "138 0966 8802",
         "phone_type": "mobile", "source": "directory", "source_url": "https://example.com/c",
         "confidence": "high", "evidence": "黄页法人手机", "status": "ready"},
        {"company": "空坐标兜底行", "channel": "call", "value": "", "status": "ready"},
    ]
    _write_pack(pack1, rows)

    rc = scout_db.cmd_import_pack(_args(str(pack1), label="首轮导入"))
    assert rc == 0
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT contacts_new, contacts_skipped, companies_total, validation_status, "
                    "business, session_id FROM bs_ai_lead_scout_runs WHERE tenant_id = %s "
                    "ORDER BY id DESC LIMIT 1", (tenant_id,))
        run_row = cur.fetchone()  # 默认 RealDictCursor（字典行）
        cur.execute("SELECT count(*) AS total, count(*) FILTER (WHERE status = 'ready') AS ready_cnt, "
                    "count(DISTINCT dedup_key) AS distinct_keys FROM bs_ai_lead_scout_contacts "
                    "WHERE tenant_id = %s", (tenant_id,))
        cnt_row = cur.fetchone()
        cur.execute("SELECT value FROM bs_ai_lead_scout_contacts WHERE tenant_id = %s "
                    "AND channel = 'email'", (tenant_id,))
        email_val = cur.fetchone()["value"]
    # 空坐标兜底行被跳过；手机号两种写法归一后 3 行有效、3 个不同键
    assert run_row["contacts_new"] == 3 and run_row["contacts_skipped"] == 0
    assert run_row["companies_total"] == 2
    assert run_row["validation_status"] == "pass" and run_row["business"] == "测试行业"
    assert run_row["session_id"] == "sess_scouttest"
    assert cnt_row["total"] == 3 and cnt_row["ready_cnt"] == 3 and cnt_row["distinct_keys"] == 3
    assert email_val == "LiSi@Foo.COM"  # 入库保留原值（展示层才脱敏）

    # 跨轮去重：换个 pack 目录、号码换写法（+86 前缀 / 大小写邮箱）再导 → 全部跳过
    pack2 = tmp_path / "pack2"
    _write_pack(pack2, [
        {"company": "北京京安建设工程有限公司", "channel": "call", "value": "139-1138-2193",
         "name": "张三", "status": "ready", "phone_type": "mobile", "confidence": "high",
         "source": "directory", "source_url": "https://example.com/d", "evidence": "重挖"},
        {"company": "北京京安建设工程有限公司", "channel": "email", "value": "lisi@foo.com",
         "name": "李四", "status": "ready", "source": "official_site",
         "source_url": "https://example.com/e", "evidence": "重挖"},
        {"company": "惠州中邦旅行社有限公司", "channel": "call", "value": "+8613809668802",
         "name": "周某", "status": "ready", "phone_type": "mobile", "confidence": "high",
         "source": "directory", "source_url": "https://example.com/f", "evidence": "重挖"},
    ])
    rc2 = scout_db.cmd_import_pack(_args(str(pack2), label="次日重跑"))
    assert rc2 == 0
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT contacts_new, contacts_skipped FROM bs_ai_lead_scout_runs "
                    "WHERE tenant_id = %s ORDER BY id DESC LIMIT 1", (tenant_id,))
        second = cur.fetchone()
        cur.execute("SELECT count(*) AS total FROM bs_ai_lead_scout_contacts WHERE tenant_id = %s", (tenant_id,))
        total_after = cur.fetchone()["total"]
    assert second["contacts_new"] == 0 and second["contacts_skipped"] == 3
    assert total_after == 3  # 库里仍是首轮 3 条，无重复入库


def test_stats_and_list_companies(tenant_id, tmp_path):
    scout_db = _load_scout_db()
    pack = tmp_path / "pack3"
    _write_pack(pack, [
        {"company": "公司甲", "channel": "call", "value": "13900000001", "phone_type": "mobile",
         "name": "甲总", "status": "ready", "confidence": "high", "source": "directory",
         "source_url": "https://e.com/1", "evidence": "x"},
        {"company": "公司甲", "channel": "email", "value": "a@corp.com", "name": "甲总",
         "status": "needs_verification", "confidence": "low", "source": "guessed",
         "source_url": "https://e.com/2", "evidence": "y"},
    ])
    assert scout_db.cmd_import_pack(_args(str(pack), label="统计验证")) == 0

    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert scout_db.cmd_stats(argparse.Namespace(campaign="", run_id=None)) == 0
    stats = None
    for line in buf.getvalue().splitlines():
        try:
            payload = json.loads(line)
            if payload.get("success"):
                stats = payload
        except Exception:
            continue
    assert stats["contacts"]["mobile"] == 1 and stats["contacts"]["email"] == 1
    assert stats["contacts"]["companies"] == 1

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        assert scout_db.cmd_list_companies(argparse.Namespace(run_id=None, limit=10)) == 0
    listing = None
    for line in buf2.getvalue().splitlines():
        try:
            payload = json.loads(line)
            if payload.get("success") and payload.get("items") is not None:
                listing = payload
        except Exception:
            continue
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["company_name"] == "公司甲"
    assert item["coordinates"] == 2 and item["ready_coordinates"] == 1
    assert item["has_mobile"] is True and item["has_email"] is True


def test_stream_rows_to_xlsx_named_cursor(tenant_id, tmp_path):
    """导出链路真实 PG 验证：命名游标（server-side）分批拉行 + write_only 流式写。

    命名游标依赖非 autocommit 连接与池归还语义，必须真实 PG 验证（客户端游标
    execute 即整装，测不出内存口径差异）。
    """
    scout_db = _load_scout_db()
    pack = tmp_path / "pack5"
    _write_pack(pack, [
        {"company": "公司丙", "channel": "call", "value": "+8613900000002",
         "phone_type": "mobile", "name": "丙总", "status": "ready",
         "confidence": "high", "source": "directory", "source_url": "https://e.com/5",
         "evidence": "页面证据"},
        {"company": "公司丙", "channel": "email", "value": "c@corp.com", "name": "丙总",
         "status": "needs_verification", "confidence": "low", "source": "official_site",
         "source_url": "https://e.com/6", "evidence": ""},
    ])
    assert scout_db.cmd_import_pack(_args(str(pack), label="导出验证")) == 0

    from src.api.lead_scout import _stream_rows_to_xlsx
    buf, total = _stream_rows_to_xlsx("tenant_id = %s", [tenant_id])
    assert total == 2

    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(buf.getvalue()))
    ws = wb["寻客记录"]
    assert [c.value for c in ws[1]][:2] == ["公司", "联系人"]
    # 明文导出（号码按入库原值导出，不掩码）与状态标签翻译
    rows = [[c.value for c in r] for r in ws.iter_rows(min_row=2)]
    by_row = [dict(zip([c.value for c in ws[1]], r)) for r in rows]
    assert {r["号码/邮箱"] for r in by_row} == {"+8613900000002", "c@corp.com"}
    assert {r["校验状态"] for r in by_row} == {"校验通过", "待核验"}


def test_known_values_export(tenant_id, tmp_path):
    scout_db = _load_scout_db()
    pack = tmp_path / "pack4"
    _write_pack(pack, [
        {"company": "公司乙", "channel": "call", "value": "+8613900000001",
         "phone_type": "mobile", "name": "乙总", "status": "ready",
         "confidence": "high", "source": "directory", "source_url": "https://e.com/3",
         "evidence": "x"},
        {"company": "公司乙", "channel": "email", "value": "B@Corp.com", "name": "乙总",
         "status": "ready", "confidence": "high", "source": "official_site",
         "source_url": "https://e.com/4", "evidence": "y"},
    ])
    assert scout_db.cmd_import_pack(_args(str(pack), label="known-values 验证")) == 0

    import io as _io
    import contextlib as _cl
    out_file = tmp_path / "known_values.txt"
    buf = _io.StringIO()
    with _cl.redirect_stdout(buf):
        assert scout_db.cmd_known_values(
            argparse.Namespace(channel="call", out=str(out_file))) == 0
    payload = None
    for line in buf.getvalue().splitlines():
        try:
            pl = json.loads(line)
            if pl.get("success") and "count" in pl:
                payload = pl
        except Exception:
            continue
    assert payload is not None and payload["count"] == 1
    # 导出为规范化号码（+86 前缀归一），与爬虫 norm_mobile 同口径
    assert out_file.read_text(encoding="utf-8").splitlines() == ["13900000001"]

    # 全量导出含 email（规范化小写）
    buf2 = _io.StringIO()
    with _cl.redirect_stdout(buf2):
        assert scout_db.cmd_known_values(
            argparse.Namespace(channel="", out="")) == 0
    payload2 = None
    for line in buf2.getvalue().splitlines():
        try:
            pl = json.loads(line)
            if pl.get("success") and "values" in pl:
                payload2 = pl
        except Exception:
            continue
    assert payload2["count"] == 2
    assert "b@corp.com" in payload2["values"] and "13900000001" in payload2["values"]


def _load_role_funnel():
    import importlib.util
    import sys
    saved = sys.path[:]
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            f"role_funnel_{uuid.uuid4().hex[:8]}", SCRIPTS / "role_funnel.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = saved


def test_import_funnel_mapping_and_cross_dedup(tenant_id, tmp_path):
    """import-funnel 真实 PG 验证：列映射、conflict 降级、与 import-pack 跨格式去重。"""
    rf = _load_role_funnel()
    scout_db = _load_scout_db()
    root = tmp_path / "funnel1"
    root.mkdir()
    funnel_rows = [
        {"company": "中国金茂", "group": "中国中化", "ownership": "央企", "scale": "全国头部",
         "city": "北京", "person_id": "p1", "name": "王喆",
         "title": "设计管理部 对外经办联系人", "role_type": "handler",
         "role_family": "design_management", "seniority": "经办人", "org_level": "区域公司",
         "channel": "call", "value": "+8613811824999", "phone_type": "mobile",
         "owner_basis": "role_contact", "source": "procurement_platform",
         "source_url": "https://ebs.chinajinmao.cn/x", "confidence": "medium",
         "evidence": "经办部门：设计管理部 联系人：王喆 电话：13811824999",
         "status": "ready", "status_note": "", "notes": "招采公示"},
        # 一号两人：同一号码另一人 -> build 侧标 conflict；与 ready 行同 dedup_key 应跳过
        {"company": "中国金茂", "group": "中国中化", "ownership": "央企", "scale": "全国头部",
         "city": "北京", "person_id": "p2", "name": "李四",
         "title": "设计管理部总经理", "role_type": "dept_head",
         "role_family": "design_management", "seniority": "部门负责人", "org_level": "集团总部",
         "channel": "call", "value": "+8613811824999", "phone_type": "mobile",
         "owner_basis": "person_direct", "source": "official_site",
         "source_url": "https://ebs.chinajinmao.cn/y", "confidence": "high",
         "evidence": "官网团队页", "status": "conflict",
         "status_note": "同一号码对应多位联系人，无法确认归属", "notes": ""},
        # 独立号码的 conflict 行 -> 降级 needs_verification 落库，status_note 保留原状态
        {"company": "中国金茂", "group": "中国中化", "ownership": "央企", "scale": "全国头部",
         "city": "北京", "person_id": "p3", "name": "赵六",
         "title": "成本招采部总经理", "role_type": "dept_head",
         "role_family": "cost_procurement", "seniority": "部门负责人", "org_level": "集团总部",
         "channel": "call", "value": "+8613811825000", "phone_type": "mobile",
         "owner_basis": "person_direct", "source": "official_site",
         "source_url": "https://ebs.chinajinmao.cn/z", "confidence": "high",
         "evidence": "官网招采团队页", "status": "conflict",
         "status_note": "同一号码对应多位联系人，无法确认归属", "notes": ""},
        # 空坐标兜底行 -> skipped_invalid
        {"company": "中国金茂", "channel": "call", "value": "", "status": "ready"},
    ]
    with open(root / "contacts_ready.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rf.READY_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in funnel_rows:
            w.writerow({c: (r.get(c) or "") for c in rf.READY_COLUMNS})
    (root / "funnel_report.json").write_text(json.dumps({
        "target": {"companies": 5, "role_families": ["design_management"],
                   "phone_types": ["mobile"], "per_company_max": 2},
        "stage1_roster": {"companies": 98, "distinct_groups": 91},
    }, ensure_ascii=False), encoding="utf-8")

    rc = scout_db.cmd_import_funnel(argparse.Namespace(
        campaign="", pack_dir=str(root), label="漏斗导入", validation_status="PASS"))
    assert rc == 0
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT market, business, companies_total, validation_status, label, "
                    "contacts_new, contacts_skipped "
                    "FROM bs_ai_lead_scout_runs WHERE tenant_id = %s ORDER BY id DESC LIMIT 1",
                    (tenant_id,))
        run_row = cur.fetchone()
        cur.execute("SELECT contact_name, role_level, industry, status, status_note, notes, dedup_key "
                    "FROM bs_ai_lead_scout_contacts WHERE tenant_id = %s ORDER BY id",
                    (tenant_id,))
        contact_rows = cur.fetchall()
    assert run_row["market"] == "CN" and run_row["business"] == "design_management"
    assert run_row["validation_status"] == "PASS" and run_row["label"] == "漏斗导入"
    assert run_row["companies_total"] == 1  # 空坐标行不计企业
    # 同号 conflict 行与 ready 行同 dedup_key 被跳过；独立号 conflict 行落库
    assert run_row["contacts_new"] == 2 and run_row["contacts_skipped"] == 1
    assert len(contact_rows) == 2
    ready_row = next(r for r in contact_rows if r["status"] == "ready")
    assert ready_row["contact_name"] == "王喆" and ready_row["role_level"] == "经办人"
    assert ready_row["industry"] == "design_management"
    assert ready_row["dedup_key"] == "中国金茂|call|13811824999"
    assert "集团:中国中化" in ready_row["notes"] and "号码归属:role_contact" in ready_row["notes"]
    conflict_row = next(r for r in contact_rows if r["contact_name"] == "赵六")
    # conflict 降级待核验，原状态与原因保留在 status_note（与合法业务态可区分）
    assert conflict_row["status"] == "needs_verification"
    assert "原状态:conflict" in conflict_row["status_note"]
    assert "同一号码对应多位联系人" in conflict_row["status_note"]

    # 跨格式去重：同号码换写法经 import-pack（contact_pack 契约）再导 -> 跳过
    pack = tmp_path / "pack_after_funnel"
    _write_pack(pack, [
        {"company": "中国金茂", "channel": "call", "value": "138-1182-4999",
         "name": "王五", "status": "ready", "phone_type": "mobile", "confidence": "high",
         "source": "directory", "source_url": "https://example.com/z", "evidence": "重挖"},
    ])
    rc2 = scout_db.cmd_import_pack(_args(str(pack), label="漏斗后重挖"))
    assert rc2 == 0
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT contacts_new, contacts_skipped FROM bs_ai_lead_scout_runs "
                    "WHERE tenant_id = %s ORDER BY id DESC LIMIT 1", (tenant_id,))
        second = cur.fetchone()
    assert second["contacts_new"] == 0 and second["contacts_skipped"] == 1
