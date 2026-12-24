"""AI获客技能（b2b-lead-research / b2b-email-sender 双技能）单元测试。

覆盖：lead_db 身份/去重/八表建表/联系人入库闸门/多渠道坐标/分渠道话术/
企业综述/钩子战绩聚合、P2 定时任务绑定与每日汇总、mailbox_resolver 三层解析、
send_emails 的 cfg 构建/结果回写/主题与限额纯函数、reply_monitor 归属/意图解析
纯函数、hook_library 租户级库闭环、双技能副本一致性。数据库一律 mock（FakeConn）。
"""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import unittest

import pytest

SKILL_DIR = Path(__file__).resolve().parents[2] / "src" / "skills" / "b2b-lead-research-1.0.0" / "scripts"
SENDER_SKILL_DIR = Path(__file__).resolve().parents[2] / "src" / "skills" / "b2b-email-sender-1.0.0" / "scripts"
# 发送脚本（mailbox_resolver/send_emails/reply_monitor）归 sender 目录；
# 重叠的 lead_db/email_rules 以 research 权威副本优先（sender 侧为薄壳/一致副本）
sys.path.insert(0, str(SENDER_SKILL_DIR))
sys.path.insert(0, str(SKILL_DIR))

import lead_db  # noqa: E402
import mailbox_resolver  # noqa: E402
import reply_monitor  # noqa: E402
import send_emails  # noqa: E402
from psycopg2.extras import NamedTupleCursor  # noqa: E402


# ---------- Fake DB harness ----------

class FakeCursor:
    def __init__(self):
        self.executed = []
        self.fetchall_queue = []
        self.fetchone_queue = []
        self.rowcount = 0
        # False 时模拟 RealDictCursor：行包装成字典（列名取 self.columns）
        self.tuple_mode = True
        self.columns = ["id"]

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    def _wrap(self, row):
        if self.tuple_mode or row is None:
            return row
        return dict(zip(self.columns, row))

    def fetchall(self):
        rows = self.fetchall_queue.pop(0) if self.fetchall_queue else []
        return [self._wrap(r) for r in rows]

    def fetchone(self):
        row = self.fetchone_queue.pop(0) if self.fetchone_queue else None
        return self._wrap(row)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeConn:
    def __init__(self):
        self.cur = FakeCursor()
        self.commits = 0

    def cursor(self, cursor_factory=None):
        # 模拟平台 get_db_connection 语义：不传 factory = RealDictCursor（字典行），
        # 显式传 NamedTupleCursor = 元组行。技能脚本必须显式传 factory，
        # 否则下标/解包取值全部错乱（2026-10-27 线上 KeyError: 0 回归防线）
        self.cur.tuple_mode = cursor_factory is not None
        return self.cur

    def commit(self):
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def campaign_row(campaign_id=7, scheduler_task_id=None):
    # get_campaign 列序：id, campaign_name, send_mode, status, daily_limit,
    # reply_mailbox, brief, user_id, scheduler_task_id
    return (campaign_id, "测试活动", "review", "draft", 25, None, "brief",
            "user_test", scheduler_task_id)


@pytest.fixture(autouse=True)
def _identity_env(monkeypatch):
    monkeypatch.setenv("AID_TENANT_ID", "tenant_test")
    monkeypatch.setenv("AID_USER_ID", "user_test")


# ---------- lead_db ----------

def test_get_identity_from_env():
    assert lead_db.get_identity() == ("tenant_test", "user_test")


def test_get_identity_missing_tenant_exits(monkeypatch):
    monkeypatch.delenv("AID_TENANT_ID", raising=False)
    monkeypatch.delenv("CURRENT_TENANT_ID", raising=False)
    with pytest.raises(SystemExit):
        lead_db.get_identity()


def test_norm_company_dedup_key():
    assert lead_db.norm_company("Acme Co., Ltd.") == lead_db.norm_company("acme")
    assert lead_db.norm_company("Acme, Inc.") == lead_db.norm_company("ACME")


def test_init_tables_creates_eight_tables(monkeypatch):
    conn = FakeConn()
    # 就绪性检查返回非零缺项，回落完整 DDL（零缺项走快路径见 fast_path 用例）
    conn.cur.fetchone_queue = [(1,), (1,)]
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    lead_db.init_tables()
    tables = {sql.split("CREATE TABLE IF NOT EXISTS ")[1].split(" (")[0]
              for sql, _ in conn.cur.executed
              if sql.startswith("CREATE TABLE IF NOT EXISTS bs_ai_lead_gen")}
    assert tables == {
        "bs_ai_lead_gen_campaigns", "bs_ai_lead_gen_leads",
        "bs_ai_lead_gen_contacts", "bs_ai_lead_gen_contact_channels",
        "bs_ai_lead_gen_emails", "bs_ai_lead_gen_messages",
        "bs_ai_lead_gen_replies", "bs_ai_lead_gen_opens",
    }
    # 拆分双技能新增列：leads 综述两列、emails.hook_id
    alters = [sql for sql, _ in conn.cur.executed if sql.startswith("ALTER TABLE")]
    assert any("bs_ai_lead_gen_leads" in s and "summary" in s for s in alters)
    assert any("bs_ai_lead_gen_leads" in s and "profile_md" in s for s in alters)
    assert any("bs_ai_lead_gen_emails" in s and "hook_id" in s for s in alters)
    # DDL 必须显式提交（get_db_connection 退出时无条件 rollback）
    assert conn.commits == 1


def test_init_tables_fast_path_skips_ddl(monkeypatch):
    """P3-4 deadlock 修复：表/索引/加列全部就绪时走只读快路径，不执行任何 DDL。

    IF NOT EXISTS 在对象已存在时仍对表加锁（ALTER/CREATE INDEX 取表锁），
    多容器并发启动的大事务锁序交叉撞 deadlock；就绪时必须零 DDL 返回。
    """
    conn = FakeConn()
    conn.cur.fetchone_queue = [(0,), (0,)]  # 缺表 0 + 缺列 0
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    lead_db.init_tables()
    ddl = [sql for sql, _ in conn.cur.executed
           if sql.startswith(("CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE", "ALTER TABLE"))]
    assert ddl == []
    assert conn.commits == 0  # 快路径无写操作，不提交
    # 就绪性检查是纯 catalog 只读查询（不含表锁语义的 DDL 关键字）
    checks = [sql for sql, _ in conn.cur.executed
              if "to_regclass" in sql or "information_schema.columns" in sql]
    assert len(checks) == 2


def test_init_tables_missing_item_triggers_full_ddl(monkeypatch):
    """任一表/索引/加列缺失（新环境首建或存量升级）必须回落完整幂等 DDL。"""
    for missing in ([(1,), (0,)], [(0,), (1,)]):  # 缺关系 / 缺列 两种缺口
        conn = FakeConn()
        conn.cur.fetchone_queue = list(missing)
        monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
        lead_db.init_tables()
        tables = {sql.split("CREATE TABLE IF NOT EXISTS ")[1].split(" (")[0]
                  for sql, _ in conn.cur.executed
                  if sql.startswith("CREATE TABLE IF NOT EXISTS bs_ai_lead_gen")}
        assert len(tables) == 8
        assert conn.commits == 1


def test_add_lead_dedup_and_tenant_scope(monkeypatch, tmp_path):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())   # get_campaign
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    f = tmp_path / "leads.json"
    f.write_text(json.dumps([
        {"company": "Acme Ltd", "website": "https://acme.com", "score": 80},
        {"company": "Acme Co., Ltd.", "website": "https://acme.com/"},  # 归一化后重复
        {"company": "Beta GmbH"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_lead(args) == 0
    inserts = [(s, p) for s, p in conn.cur.executed if s.startswith("INSERT INTO bs_ai_lead_gen_leads")]
    assert len(inserts) == 2
    # 租户/用户身份随 INSERT 落库
    assert inserts[0][1][1] == "tenant_test" and inserts[0][1][2] == "user_test"
    # 写命令必须显式 commit，否则 get_db_connection 退出时回滚
    assert conn.commits == 1


def test_add_contact_gate_blocks_irrelevant_and_generic(monkeypatch, tmp_path):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())   # get_campaign
    conn.cur.fetchall_queue.append([(1, "Acme Ltd")])  # leads 查询
    conn.cur.fetchall_queue.append([])               # 已有联系人 email
    conn.cur.fetchall_queue.append([])               # 每公司计数
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    monkeypatch.setattr(lead_db, "campaign_dir", lambda t, c: tmp_path)
    monkeypatch.setattr(lead_db, "load_target_config", lambda p: {})
    f = tmp_path / "contacts.json"
    f.write_text(json.dumps([
        {"name": "John", "email": "john@acme.com", "company": "Acme Ltd",
         "email_source": "official_site", "confidence": "high"},
        {"name": "Hr", "email": "hr@acme.com", "company": "Acme Ltd",
         "email_source": "official_site", "confidence": "high"},
        {"name": "Info", "email": "info@acme.com", "company": "Acme Ltd",
         "email_source": "official_site", "confidence": "high"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_contact(args) == 0
    inserts = [s for s, _ in conn.cur.executed if s.startswith("INSERT INTO bs_ai_lead_gen_contacts")]
    assert len(inserts) == 1
    assert conn.commits == 1
    # 入库行的职能判定结果（列序：campaign_id, lead_id, tenant_id, user_id, name, title, email...）
    params = [p for s, p in conn.cur.executed if s.startswith("INSERT INTO bs_ai_lead_gen_contacts")][0]
    assert params[6] == "john@acme.com"


def test_add_contact_guessed_forced_low_confidence(monkeypatch, tmp_path):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([(1, "Acme Ltd")])
    conn.cur.fetchall_queue.append([])
    conn.cur.fetchall_queue.append([])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    monkeypatch.setattr(lead_db, "campaign_dir", lambda t, c: tmp_path)
    monkeypatch.setattr(lead_db, "load_target_config", lambda p: {})
    f = tmp_path / "contacts.json"
    f.write_text(json.dumps([
        {"name": "Guess", "email": "guess@acme.com", "company": "Acme Ltd",
         "email_source": "made_up", "confidence": "high"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_contact(args) == 0
    insert_params = [p for s, p in conn.cur.executed
                     if s.startswith("INSERT INTO bs_ai_lead_gen_contacts")][0]
    # email_source 被纠正为 guessed，confidence 强制 low（列序见上一测试）
    assert insert_params[7] == "guessed"
    assert insert_params[11] == "low"


def test_infer_phone_type_cn_forms_and_foreign_safety():
    # 上游 v1.2.0 电话分类口径：显式标注优先，推断只对可确认的大陆形态补空
    assert lead_db.infer_phone_type("+8613800138000") == "mobile"
    # E.164 大陆固话去区号前导 0：0510-86685808 -> +8651086685808
    assert lead_db.infer_phone_type("+8651086685808") == "landline"
    assert lead_db.infer_phone_type("0510-86685808") == "landline"
    assert lead_db.infer_phone_type("400-123-4567") == "toll_free"
    assert lead_db.infer_phone_type("800-123-4567") == "toll_free"
    # 海外号码形态多样不硬猜：美国手机形态不得被误判为大陆 mobile
    assert lead_db.infer_phone_type("+13015550123") == ""
    assert lead_db.infer_phone_type("+493012345678") == ""
    assert lead_db.infer_phone_type("+447123456789") == ""
    assert lead_db.infer_phone_type("") == ""
    assert lead_db.infer_phone_type(None) == ""


def test_add_channel_phone_type_explicit_inferred_and_reject_invalid(monkeypatch, tmp_path):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())   # get_campaign
    conn.cur.fetchall_queue.append([(1,)])           # campaign 内 contact ids
    conn.cur.fetchall_queue.append([])               # 已有坐标（去重）
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([
        {"contact_id": 1, "channel": "call", "value": "+8613800138000",
         "source": "official_site", "source_url": "https://a.com/contact",
         "confidence": "high", "evidence": "页脚 Mobil 标注", "phone_type": "mobile"},
        {"contact_id": 1, "channel": "call", "value": "+8651086685808",
         "source": "official_site", "source_url": "https://a.com/contact",
         "confidence": "high", "evidence": "页脚座机"},  # 缺 phone_type -> 推断 landline
        {"contact_id": 1, "channel": "sms", "value": "+13015550123",
         "source": "directory", "source_url": "https://d.com/c1",
         "confidence": "medium", "evidence": "名录电话", "phone_type": "bogus"},
        {"contact_id": 1, "channel": "weibo", "value": "https://weibo.com/acme",
         "source": "social_profile", "source_url": "https://weibo.com/acme",
         "confidence": "high", "evidence": "官方蓝V"},  # 非 phone 族 -> phone_type 空
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 0
    rows = [p for s, p in conn.cur.executed
            if s.startswith("INSERT INTO bs_ai_lead_gen_contact_channels")]
    assert len(rows) == 4
    # 列序：campaign_id, contact_id, lead_id, tenant_id, user_id, channel, value, phone_type...
    assert rows[0][7] == "mobile"    # 显式合法标注优先
    assert rows[1][7] == "landline"  # 缺失 -> 推断补空（大陆固话 E.164）
    assert rows[2][7] == ""          # 非法标注 -> 改推断，海外号码判不出留空不硬猜
    assert rows[3][7] == ""          # 非 phone 族不写 phone_type
    assert conn.commits == 1


def test_init_tables_requires_contact_channels_phone_type_column(monkeypatch):
    """phone_type 加列必须登记进快路径就绪清单，否则存量环境跳过 ALTER 永不加列。"""
    conn = FakeConn()
    conn.cur.fetchone_queue = [(0,), (0,)]  # 全部就绪走快路径
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    lead_db.init_tables()
    # 列就绪检查的参数对（table_names, column_names）里必须含 contact_channels.phone_type
    params = [p for s, p in conn.cur.executed if "information_schema.columns" in s][0]
    assert "bs_ai_lead_gen_contact_channels" in params[0]
    assert "phone_type" in params[1]


def test_set_send_mode_invalid_rejected(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"send_mode": "auto_send", "campaign_id": 7})()
    assert lead_db.cmd_set_send_mode(args) == 1
    assert not any(s.startswith("UPDATE") for s, _ in conn.cur.executed)
    assert conn.commits == 0  # 非法值不落库


def test_set_send_mode_valid_commits(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())  # get_campaign
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"send_mode": "auto", "campaign_id": 7})()
    assert lead_db.cmd_set_send_mode(args) == 0
    updates = [p for s, p in conn.cur.executed if s.startswith("UPDATE")]
    assert updates and updates[0][0] == "auto"
    assert conn.commits == 1


def test_cmd_list_dispatch_leads_and_contacts(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([("Acme Ltd", "US", "https://acme.com", "new", "80")])
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([("Acme Ltd", "John", "CEO", "john@acme.com",
                                     "high", "relevant", "official_site")])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "status": None})()
    assert lead_db.cmd_list(args, "leads") == 0
    assert lead_db.cmd_list(args, "contacts") == 0
    assert lead_db.cmd_list(args, "bogus") == 1


def test_get_campaign_cursor_semantics():
    # 回归 2026-10-27：平台默认 RealDictCursor 的行是字典（迭代产出列名），
    # get_campaign 的 dict(zip(cols,row)) 会把列名当值。所有调用方
    # （lead_db 各子命令、send_emails.main 的 campaign 读取）都必须传 NamedTupleCursor
    conn = FakeConn()
    conn.cur.columns = ["id", "campaign_name", "send_mode", "status",
                        "daily_limit", "reply_mailbox", "brief", "user_id",
                        "scheduler_task_id"]
    conn.cur.fetchone_queue.append(campaign_row())

    campaign = lead_db.get_campaign(
        conn.cursor(NamedTupleCursor), "tenant_test", 7)
    assert campaign["daily_limit"] == 25 and campaign["reply_mailbox"] is None

    # 错误路径对照：默认字典游标下列名被当值（这是必须传 factory 的原因）
    conn.cur.fetchone_queue.append(campaign_row())
    bad = lead_db.get_campaign(conn.cursor(), "tenant_test", 7)
    assert bad["daily_limit"] == "daily_limit"


def test_cmd_init_reads_returning_id_as_tuple(monkeypatch, tmp_path, capsys):
    # 回归 2026-10-27：平台默认 RealDictCursor 返回字典行，脚本未指定
    # NamedTupleCursor 时 fetchone()[0] 抛 KeyError: 0，campaign 建不出来
    conn = FakeConn()
    conn.cur.fetchone_queue.append((1,))   # 发件邮箱前置检查：租户层命中
    conn.cur.fetchone_queue.append((42,))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    monkeypatch.setattr(lead_db, "campaign_dir", lambda t, c: tmp_path / "ws")
    args = type("A", (), {"name": "c", "brief_file": None, "target_region": "",
                          "send_mode": "review", "daily_limit": 20,
                          "reply_mailbox": None})()
    assert lead_db.cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "campaign created: id=42" in out
    # INSERT 后必须显式 commit（get_db_connection 退出时无条件 rollback）
    assert conn.commits == 1


def test_cmd_init_fail_fast_without_mailbox(monkeypatch, capsys):
    # 2026-10-27 trace 实证：未配置发件邮箱时整个流程走完才在发送阶段暴露。
    # init 必须前置校验并拒绝创建（不 INSERT、不建目录）
    conn = FakeConn()
    conn.cur.fetchone_queue.append(None)   # 用户层无
    conn.cur.fetchone_queue.append(None)   # 租户层无
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"name": "c", "brief_file": None, "target_region": "",
                          "send_mode": "review", "daily_limit": 20,
                          "reply_mailbox": None})()
    assert lead_db.cmd_init(args) == 1
    out = capsys.readouterr().out
    assert "尚未配置发件邮箱" in out
    assert conn.commits == 0
    # INSERT 未执行（前两条是邮箱检查 SELECT）
    assert not any("INSERT INTO bs_ai_lead_gen_campaigns" in sql
                   for sql, _ in conn.cur.executed)


def test_add_email_draft_invalid_contact_lists_valid_ids(monkeypatch, tmp_path, capsys):
    # 2026-10-27 trace 实证：LLM 盲猜 contact_id 连续 not found 空转。
    # 报错必须回带本 campaign 有效 contact ID 清单
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(3))  # get_campaign 命中
    conn.cur.fetchone_queue.append(None)   # contact 未命中
    conn.cur.fetchall_queue.append([(5, "张三", "z@x.com"), (7, "李四", "l@y.com")])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    body = tmp_path / "body.txt"
    body.write_text("hello", encoding="utf-8")
    args = type("A", (), {"campaign_id": 3, "contact_id": 99, "subject_a": "a",
                          "subject_b": "b", "body_file": str(body),
                          "ab_group": None})()
    assert lead_db.cmd_add_email_draft(args) == 1
    out = capsys.readouterr().out
    assert "not found" in out
    assert '"id": 5' in out and "z@x.com" in out
    assert conn.commits == 0


def test_show_campaign_group_counts_with_tuple_rows(monkeypatch, capsys):
    # GROUP BY 计数用 dict(fetchall())，要求行可按 (key, value) 对迭代（元组语义）
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([("new", 3), ("qualified", 1)])
    conn.cur.fetchall_queue.append([("draft", 2)])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7})()
    assert lead_db.cmd_show_campaign(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["leads_by_status"] == {"new": 3, "qualified": 1}
    assert out["emails_by_status"] == {"draft": 2}
    assert out["campaign"]["id"] == 7


def test_set_status_matches_company_by_tuple_unpack(monkeypatch):
    # matched = [(i, n) for i, n in cur.fetchall()]：字典行会解包出列名而非值
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([(11, "Acme Ltd")])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "company": "acme",
                          "status": "qualified", "reason": None})()
    assert lead_db.cmd_set_status(args) == 0
    updates = [p for s, p in conn.cur.executed if s.startswith("UPDATE")]
    assert updates and updates[0][-1] == 11
    assert conn.commits == 1


# ---------- mailbox_resolver ----------

MAILBOX_COLUMNS = 9  # email_address..imap_encryption


def _mailbox_row(addr="boss@corp.com", level_hint="user"):
    return (addr, "smtp.corp.com", 465, addr, "enc-password",
            "ssl", "imap.corp.com", 993, "ssl")


def test_resolve_mailbox_user_first(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(_mailbox_row())   # user 层命中
    monkeypatch.setattr(mailbox_resolver, "_conn", lambda: conn)
    monkeypatch.setattr(mailbox_resolver, "_decrypted_row",
                        lambda row: {"email_address": row[0], "smtp_server": row[1],
                                     "smtp_port": row[2], "smtp_user": row[3],
                                     "smtp_password": "decrypted",
                                     "smtp_encryption": row[5], "imap_server": row[6],
                                     "imap_port": row[7], "imap_encryption": row[8]})
    cfg = mailbox_resolver.resolve_mailbox("tenant_test", "user_test")
    assert cfg["level"] == "user"
    assert cfg["smtp_password"] == "decrypted"
    assert conn.cur.executed[0][0].startswith("SELECT")
    assert "user_email_settings" in conn.cur.executed[0][0]


def test_resolve_mailbox_tenant_fallback(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(None)             # user 层无配置
    conn.cur.fetchone_queue.append(_mailbox_row())   # 租户层命中
    monkeypatch.setattr(mailbox_resolver, "_conn", lambda: conn)
    monkeypatch.setattr(mailbox_resolver, "_decrypted_row",
                        lambda row: {"email_address": row[0], "smtp_server": row[1],
                                     "smtp_port": row[2], "smtp_user": row[3],
                                     "smtp_password": "decrypted",
                                     "smtp_encryption": row[5], "imap_server": row[6],
                                     "imap_port": row[7], "imap_encryption": row[8]})
    cfg = mailbox_resolver.resolve_mailbox("tenant_test", "user_test")
    assert cfg["level"] == "tenant"
    assert "tenant_email_settings" in conn.cur.executed[1][0]


def test_resolve_mailbox_none_when_unconfigured(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(None)
    conn.cur.fetchone_queue.append(None)
    monkeypatch.setattr(mailbox_resolver, "_conn", lambda: conn)
    monkeypatch.setattr(mailbox_resolver, "_decrypted_row", lambda row: {})
    assert mailbox_resolver.resolve_mailbox("tenant_test", "user_test") is None


def test_resolve_mailbox_requires_tenant(monkeypatch):
    monkeypatch.delenv("AID_TENANT_ID", raising=False)
    monkeypatch.delenv("CURRENT_TENANT_ID", raising=False)
    with pytest.raises(RuntimeError):
        mailbox_resolver.resolve_mailbox("", "user_test")


# ---------- send_emails ----------

def test_pick_subject_explicit_group_and_hash_fallback():
    item = {"subject_a": "A subject", "subject_b": "B subject", "ab_group": "B", "to": "x@y.com"}
    assert send_emails.pick_subject(item) == ("B subject", "B")
    item2 = {"subject_a": "A subject", "subject_b": "B subject", "to": "x@y.com"}
    s1, g1 = send_emails.pick_subject(item2)
    s2, g2 = send_emails.pick_subject(dict(item2))
    assert (s1, g1) == (s2, g2) and g1 in ("A", "B")
    legacy = send_emails.pick_subject({"subject": "only", "to": "x@y.com"})
    assert legacy == ("only", "none")


def test_daily_limit_of_unlimited_semantics():
    # v3.3.11 起去预热分档：不填/0/负 = 不限量；正数才生效
    assert send_emails.daily_limit_of({}) is None
    assert send_emails.daily_limit_of({"daily_limit": 0}) is None
    assert send_emails.daily_limit_of({"daily_limit": -5}) is None
    assert send_emails.daily_limit_of({"daily_limit": "30"}) == 30
    assert send_emails.daily_limit_of({"daily_limit": 50}) == 50


def test_is_throttle_and_session_error():
    assert send_emails.is_throttle("554 5.7.1 mi:stc") is True
    assert send_emails.is_throttle("450 4.7.1 too many connections, rate limit") is True
    assert send_emails.is_throttle("550 user not found") is False
    assert send_emails.is_session_error("Connection reset by peer") is True
    assert send_emails.is_session_error("SMTP connection is not connected") is True
    assert send_emails.is_session_error("550 5.1.1 user unknown") is False


def test_clean_addr_variants():
    assert send_emails.clean_addr("u003einfo@example.de") == "info@example.de"
    assert send_emails.clean_addr("&gt;info@example.de") == "info@example.de"
    assert send_emails.clean_addr("mailto:info@example.de") == "info@example.de"
    assert send_emails.clean_addr("<info@example.de>") == "info@example.de"
    assert send_emails.clean_addr("info@example.de") == "info@example.de"


def test_plan_capacity_unlimited_when_no_daily_limit():
    # 不同域 5 封、daily_limit=None（不限量）：全部可发
    queue = [{"to": f"a{i}@d{i}.com"} for i in range(5)]
    out = send_emails.plan_capacity(queue, [], None, 3)
    assert out["room"] == 5 and out["shortfall"] == 0
    # 用户 daily_limit=3 时收窄到 3
    out2 = send_emails.plan_capacity(queue, [], 3, 3)
    assert out2["room"] == 3 and out2["shortfall"] == 2
    # 每域 24h<=3 封红线独立生效：同域 4 封即使不限量也只发 3
    out3 = send_emails.plan_capacity([{"to": f"{c}@x.com"} for c in "abcd"], [], None, 3)
    assert out3["room"] == 3 and out3["capped"] == {"x.com": 1}


def test_build_cfg_from_mailbox_and_campaign(monkeypatch, tmp_path):
    cdir = tmp_path / "campaign"
    cdir.mkdir()
    (tmp_path / "sender_profile.json").write_text(
        json.dumps({"sender": {"from_name": "Acme Sales"}}), encoding="utf-8")
    campaign = {"daily_limit": 25, "reply_mailbox": None}
    mailbox = {"email_address": "boss@corp.com", "smtp_server": "smtp.corp.com",
               "smtp_port": 465, "smtp_user": "boss@corp.com",
               "smtp_password": "decrypted", "smtp_encryption": "ssl"}
    cfg = send_emails.build_cfg(campaign, mailbox, cdir)
    assert cfg["smtp_host"] == "smtp.corp.com"
    assert cfg["smtp_secure"] is True
    assert cfg["from_email"] == "boss@corp.com"
    assert cfg["from_name"] == "Acme Sales"
    assert cfg["daily_limit"] == 25
    assert cfg["reply_to"] == "boss@corp.com"  # campaign 未指定时回退发件邮箱
    assert cfg["smtp_password"] == "decrypted"


def test_build_cfg_reply_to_prefers_campaign(tmp_path):
    campaign = {"daily_limit": 20, "reply_mailbox": "reply@corp.com"}
    mailbox = {"email_address": "boss@corp.com", "smtp_server": "smtp.corp.com",
               "smtp_port": 465, "smtp_user": "boss@corp.com",
               "smtp_password": "decrypted", "smtp_encryption": "ssl"}
    cfg = send_emails.build_cfg(campaign, mailbox, tmp_path)
    assert cfg["reply_to"] == "reply@corp.com"


def test_record_result_writes_db(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(send_emails, "get_conn", lambda: conn)
    send_emails.record_result("tenant_test", 42, "sent", message_id="<abc@corp.com>")
    sql, params = conn.cur.executed[0]
    assert "UPDATE bs_ai_lead_gen_emails" in sql
    # 租户过滤：UPDATE 必须限定 tenant_id，防止越租户回写
    assert "tenant_id = %s" in sql
    assert params[0] == "sent" and params[1] == "<abc@corp.com>"
    assert params[-2] == 42 and params[-1] == "tenant_test"
    assert conn.commits == 1


def test_record_result_swallows_db_errors(monkeypatch):
    def broken():
        raise RuntimeError("db down")
    monkeypatch.setattr(send_emails, "get_conn", broken)
    send_emails.record_result("tenant_test", 42, "failed", error="x")  # 不应抛异常


def test_connect_requires_password(monkeypatch):
    # 系统 .env 的 SMTP_PASSWORD 不得兜底（平台通知邮箱与本技能隔离）
    monkeypatch.setenv("SMTP_PASSWORD", "leaked-env-password")
    with pytest.raises(SystemExit):
        send_emails.connect({"smtp_host": "h", "smtp_port": 465,
                             "smtp_password": "", "from_email": "a@b.com"})


def test_build_cfg_encryption_none_plain(tmp_path):
    campaign = {"daily_limit": 20, "reply_mailbox": None}
    mailbox = {"email_address": "boss@corp.com", "smtp_server": "smtp.corp.com",
               "smtp_port": 25, "smtp_user": "boss@corp.com",
               "smtp_password": "decrypted", "smtp_encryption": "none"}
    cfg = send_emails.build_cfg(campaign, mailbox, tmp_path)
    assert cfg["smtp_secure"] is False
    assert cfg["smtp_starttls"] is False


def test_skill_md_declares_init_script():
    skill_md = (SKILL_DIR.parent / "SKILL.md").read_text(encoding="utf-8")
    assert "init_script: lead_db.py" in skill_md
    assert "name: b2b-lead-research" in skill_md
    assert "requires_tools: [web_search, web_fetch]" in skill_md


def test_sender_skill_md_has_no_init_script():
    """发送侧无 init_script：表由 research 技能 init_tables 建（SkillLoader 全技能执行）。"""
    skill_md = (SENDER_SKILL_DIR.parent / "SKILL.md").read_text(encoding="utf-8")
    assert "name: b2b-email-sender" in skill_md
    frontmatter = skill_md.split("---", 2)[1]
    assert "init_script:" not in frontmatter


def test_subagent_md_loadable():
    sub = Path(__file__).resolve().parents[2] / "subagents" / "ai-lead-gen" / "SUBAGENT.md"
    text = sub.read_text(encoding="utf-8")
    assert text.startswith("---")
    # system_prompt 必须在 body（frontmatter 之外），不在 YAML 里
    parts = text.split("---", 2)
    assert len(parts) == 3
    assert "skills:" in parts[1]
    assert "b2b-lead-research" in parts[1] and "b2b-email-sender" in parts[1]
    assert "AI获客" in parts[2]
    assert "system_prompt:" not in parts[1]


# ---------- P2：bind/unbind scheduler（auto 模式） ----------

def test_cmd_bind_scheduler_switches_to_auto(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(scheduler_task_id=None))
    conn.cur.fetchone_queue.append(("task-1", "tenant_test", "user_test", "active"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
    assert lead_db.cmd_bind_scheduler(args) == 0
    updates = [(s, p) for s, p in conn.cur.executed
               if s.startswith("UPDATE bs_ai_lead_gen_campaigns")]
    assert updates and updates[0][1][0] == "task-1"
    assert "send_mode = 'auto'" in updates[0][0]
    assert conn.commits == 1


def test_cmd_bind_scheduler_rejects_cancelled_task(monkeypatch, capsys):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.append(("task-1", "tenant_test", "user_test", "cancelled"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
    assert lead_db.cmd_bind_scheduler(args) == 1
    assert not any(s.startswith("UPDATE") for s, _ in conn.cur.executed)
    assert conn.commits == 0


def test_cmd_bind_scheduler_rejects_foreign_user(monkeypatch):
    # 任务属主与执行用户不匹配时拒绝绑定（防同租户内绑错他人任务）
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.append(("task-1", "tenant_test", "user_other", "active"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
    with pytest.raises(SystemExit):
        lead_db.cmd_bind_scheduler(args)
    assert not any(s.startswith("UPDATE") for s, _ in conn.cur.executed)
    assert conn.commits == 0


def test_cmd_unbind_scheduler_pauses_task(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(scheduler_task_id="task-1"))
    conn.cur.fetchone_queue.append(("tenant_test", "user_test"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "cancel": False})()
    assert lead_db.cmd_unbind_scheduler(args) == 0
    updates = [(s, p) for s, p in conn.cur.executed if s.startswith("UPDATE")]
    assert updates[0][1][0] == "paused"                     # scheduled_tasks 置 paused
    assert updates[1][1][0] is False                        # 不清除关联
    assert "send_mode = 'review'" in updates[1][0]
    assert conn.commits == 1


def test_cmd_unbind_scheduler_cancel_clears_binding(monkeypatch):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(scheduler_task_id="task-1"))
    conn.cur.fetchone_queue.append(("tenant_test", "user_test"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "cancel": True})()
    assert lead_db.cmd_unbind_scheduler(args) == 0
    updates = [(s, p) for s, p in conn.cur.executed if s.startswith("UPDATE")]
    assert updates[0][1][0] == "cancelled"
    assert updates[1][1][0] is True                         # scheduler_task_id 置 NULL


def test_cmd_unbind_scheduler_without_binding_fails(monkeypatch, capsys):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(scheduler_task_id=None))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "cancel": False})()
    assert lead_db.cmd_unbind_scheduler(args) == 1
    assert not any(s.startswith("UPDATE") for s, _ in conn.cur.executed)
    assert conn.commits == 0


def test_cmd_unbind_scheduler_rejects_foreign_user(monkeypatch):
    # 与 bind 同口径：同租户内不能暂停/取消他人名下的定时任务
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row(scheduler_task_id="task-1"))
    conn.cur.fetchone_queue.append(("tenant_test", "user_other"))
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7, "cancel": False})()
    assert lead_db.cmd_unbind_scheduler(args) == 1
    assert not any(s.startswith("UPDATE") for s, _ in conn.cur.executed)
    assert conn.commits == 0


# ---------- P2：每日汇总与通知 ----------

SUMMARY_COUNTS = [(3,), (2,), (5,), (1,), (1,), (4,), (2,), (6,)]
# 顺序：new_leads, new_contacts, emails_sent, emails_failed, emails_bounced,
#       new_replies, interested_replies, awaiting_review


def test_aggregate_daily_summary_counts():
    conn = FakeConn()
    conn.cur.fetchone_queue.extend(SUMMARY_COUNTS)
    summary = lead_db.aggregate_daily_summary(
        conn.cursor(NamedTupleCursor), 7, "2026-10-28")
    assert summary == {
        "summary_date": "2026-10-28", "new_leads": 3, "new_contacts": 2,
        "emails_sent": 5, "emails_failed": 1, "emails_bounced": 1,
        "new_replies": 4, "interested_replies": 2, "awaiting_review": 6,
    }


def test_cmd_daily_summary_builds_notification_params(monkeypatch, capsys):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.extend(SUMMARY_COUNTS)
    captured = {}

    def fake_publish(tenant_id, user_id, event_type, parameters,
                     campaign_id, event_key, ttl_seconds=7 * 86400):
        captured.update(t=tenant_id, u=user_id, et=event_type, p=parameters,
                        cid=campaign_id, k=event_key, ttl=ttl_seconds)
        return "ref-1"

    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    monkeypatch.setattr(lead_db, "publish_leadgen_notification", fake_publish)
    args = type("A", (), {"campaign_id": 7, "date": "2026-10-28", "notify": True})()
    assert lead_db.cmd_daily_summary(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["new_leads"] == 3 and out["awaiting_review"] == 6
    assert captured["et"] == "leadgen.daily_summary"
    assert captured["p"]["campaign_name"] == "测试活动"
    assert captured["p"]["summary_date"] == "2026-10-28"
    assert captured["k"].startswith("leadgen:daily:7:2026-10-28")
    assert captured["ttl"] == 30 * 86400


def test_publish_leadgen_notification_fails_soft(monkeypatch, capsys):
    # 通知是增强不是闸门：notifications 模块不可用时只告警不抛出
    import builtins
    real_import = builtins.__import__

    def broken_import(name, *a, **k):
        if name.startswith("src.notifications"):
            raise RuntimeError("notifications unavailable")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", broken_import)
    params = {"campaign_name": "c", "summary_date": "2026-10-28",
              "new_leads": 0, "new_contacts": 0, "emails_sent": 0,
              "emails_failed": 0, "emails_bounced": 0, "new_replies": 0,
              "interested_replies": 0, "awaiting_review": 0}
    ref = lead_db.publish_leadgen_notification(
        "tenant_test", "user_test", "leadgen.daily_summary", params, 7, "k")
    assert ref is None
    assert "WARN" in capsys.readouterr().out


# ---------- P2：reply_monitor 纯函数 ----------

def test_norm_message_id():
    assert reply_monitor.norm_message_id("<abc@x.com>") == "abc@x.com"
    assert reply_monitor.norm_message_id("  <a@b.c>  ") == "a@b.c"
    assert reply_monitor.norm_message_id(None) == ""
    assert reply_monitor.norm_message_id("") == ""


def test_extract_reply_chain():
    ids = reply_monitor.extract_reply_chain(
        "<a@x.com>", "<root@x.com> <a@x.com>")
    assert ids == ["a@x.com", "root@x.com"]          # 去重且保序
    assert reply_monitor.extract_reply_chain(None, None) == []
    # 少数客户端的裸 Message-ID（无尖括号）
    bare = reply_monitor.extract_reply_chain("abc@x.com", None)
    assert bare == ["abc@x.com"]


def test_parse_intent_response_json():
    content = '{"intent": "interested", "summary": "客户想了解报价"}'
    assert reply_monitor.parse_intent_response(content) == ("interested", "客户想了解报价")
    # 带前后噪音也能抽出 JSON
    noisy = '好的，判定如下：{"intent": "refused", "summary": "要求停止联系"} 请知悉'
    assert reply_monitor.parse_intent_response(noisy) == ("refused", "要求停止联系")


def test_parse_intent_response_fallbacks():
    # 非法 JSON 降级为 token 匹配
    assert reply_monitor.parse_intent_response("intent: info_request")[0] == "info_request"
    # 空 / 全无法识别 -> unclear
    assert reply_monitor.parse_intent_response("")[0] == "unclear"
    assert reply_monitor.parse_intent_response(None) == ("unclear", "自动判定无输出")
    intent, summary = reply_monitor.parse_intent_response("看不懂说什么")
    assert intent == "unclear" and summary == "看不懂说什么"


def test_decide_actions():
    assert reply_monitor.decide_actions("interested") == (True, False)
    assert reply_monitor.decide_actions("info_request") == (True, False)
    assert reply_monitor.decide_actions("refused") == (False, True)
    assert reply_monitor.decide_actions("irrelevant") == (False, True)
    assert reply_monitor.decide_actions("unclear") == (False, False)


def _reply_msg(plain=None, html=None):
    # 真实邮件按 bytes 解析；str 构造下非 ASCII payload 会被 raw-unicode-escape 损坏
    parts = []
    if plain is not None:
        parts.append(('Content-Type: text/plain; charset="utf-8"\n\n' + plain).encode("utf-8"))
    if html is not None:
        parts.append(('Content-Type: text/html; charset="utf-8"\n\n' + html).encode("utf-8"))
    boundary = "BOUND"
    head = (f"Content-Type: multipart/alternative; boundary=\"{boundary}\"\n\n").encode("utf-8")
    sep = f"\n--{boundary}\n".encode("utf-8")
    tail = f"\n--{boundary}--\n".encode("utf-8")
    import email as email_mod
    return email_mod.message_from_bytes(head + b"".join(sep + p for p in parts) + tail)


def test_pick_text_body_prefers_plain_and_strips_html():
    msg = _reply_msg(plain="纯文本正文", html="<p>HTML</p>")
    assert reply_monitor.pick_text_body(msg) == "纯文本正文"
    html_only = _reply_msg(html="<p>你好</p><style>x{}</style><script>y()</script>")
    assert "你好" in reply_monitor.pick_text_body(html_only)
    assert "<p>" not in reply_monitor.pick_text_body(html_only)
    assert "y()" not in reply_monitor.pick_text_body(html_only)


def test_decode_mime_header_chinese():
    raw = "=?utf-8?b?" + __import__("base64").b64encode("报价咨询".encode()).decode() + "?="
    assert reply_monitor.decode_mime_header(raw) == "报价咨询"
    assert reply_monitor.decode_mime_header(None) == ""


def test_append_unsubscribed_dedup(tmp_path):
    reply_monitor.append_unsubscribed(tmp_path, "A@x.com", "reply_refused")
    reply_monitor.append_unsubscribed(tmp_path, "a@x.com", "reply_refused")  # 大小写去重
    import csv
    with open(tmp_path / "unsubscribed.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["email"] == "a@x.com" and rows[0]["reason"] == "reply_refused"


def test_attribute_header_message_id_priority_and_fallback():
    email_by_mid = {"abc@x.com": 11}
    contact_by_email = {"john@acme.com": {"contact_id": 5, "name": "John",
                                          "lead_id": 9, "company": "Acme"}}
    # In-Reply-To 命中已发 message_id 优先（即使发件人也是联系人）
    h = {"in_reply_to": "<abc@x.com>", "references": "", "from_addr": "john@acme.com"}
    assert reply_monitor.attribute_header(h, email_by_mid, contact_by_email) == \
        {"matched_by": "message_id", "email_id": 11}
    # 链上无命中 -> 退化为发件人邮箱匹配联系人
    h2 = {"in_reply_to": "<unknown@x.com>", "references": "", "from_addr": "john@acme.com"}
    attr2 = reply_monitor.attribute_header(h2, email_by_mid, contact_by_email)
    assert attr2["matched_by"] == "from_email" and attr2["contact_id"] == 5
    # 两者皆未命中 -> 非本 campaign 回复
    h3 = {"in_reply_to": "", "references": "", "from_addr": "nobody@z.com"}
    assert reply_monitor.attribute_header(h3, email_by_mid, contact_by_email) is None


def test_judge_intent_failure_degrades_to_none(monkeypatch):
    # P1 复审修复：LLM 异常降级 (None, 原因)——intent 保持 NULL 供下轮补判，
    # 不抛异常回滚整批事务
    monkeypatch.setitem(sys.modules, "src.llm.gateway", None)
    monkeypatch.setitem(sys.modules, "src.services.session_record", None)
    intent, summary = reply_monitor.judge_intent(
        "tenant_test", "user_test", "a@b.c", "subject", "body")
    assert intent is None
    assert "自动判定失败" in summary


def test_parse_received_converts_timezone_and_falls_back():
    from datetime import datetime as dt_mod
    # 带时区的 RFC Date：转本地时区后仍是合法时间字符串（避免按日聚合跨日偏移）
    out = reply_monitor._parse_received("Tue, 28 Oct 2026 10:00:00 +0800")
    dt_mod.strptime(out, "%Y-%m-%d %H:%M:%S")
    # 无时区 naive 日期原样落库
    out2 = reply_monitor._parse_received("Tue, 28 Oct 2026 10:00:00")
    assert out2 == "2026-10-28 10:00:00"
    # 解析失败兜底当前时间
    assert reply_monitor._parse_received("garbage")


# ---------- P2：通知事件注册与渲染 ----------

class TestLeadgenNotificationEvents:
    def _intent_params(self, **overrides):
        base = dict(campaign_name="美国卫浴开发", company_name="Acme Ltd",
                    contact_name="John", contact_email="john@acme.com",
                    intent="interested", intent_summary="想了解报价与样品")
        base.update(overrides)
        return base

    def _summary_params(self, **overrides):
        base = dict(campaign_name="美国卫浴开发", summary_date="2026-10-28",
                    new_leads=3, new_contacts=2, emails_sent=5, emails_failed=1,
                    emails_bounced=1, new_replies=4, interested_replies=2,
                    awaiting_review=6)
        base.update(overrides)
        return base

    def test_events_registered_with_campaign_resource(self):
        from src.notifications.events import EVENTS
        for et in ("leadgen.reply_intent", "leadgen.daily_summary"):
            d = EVENTS.definitions[et]
            assert d.resource_type == "leadgen_campaign"
            assert d.template_key in ("leadgen_reply_intent", "leadgen_daily_summary")

    def test_reply_intent_intent_literal_validated(self):
        import pydantic
        from src.notifications.events import LeadGenReplyIntentParameters
        with pytest.raises(pydantic.ValidationError):
            LeadGenReplyIntentParameters(**self._intent_params(intent="maybe"))
        p = LeadGenReplyIntentParameters(**self._intent_params(intent="info_request"))
        assert p.intent == "info_request"

    def test_reply_intent_render(self):
        from src.notifications.events import render_inbox_text
        title, body = render_inbox_text(
            "leadgen.reply_intent", self._intent_params())
        assert title == "客户回复意向提醒"
        assert "美国卫浴开发" in body and "有意向" in body
        assert "john@acme.com" in body and "想了解报价与样品" in body

    def test_daily_summary_render_with_awaiting_review(self):
        from src.notifications.events import render_inbox_text
        title, body = render_inbox_text("leadgen.daily_summary", self._summary_params())
        assert title == "AI获客每日汇总"
        assert "待审阅确认" in body

    def test_daily_summary_render_no_awaiting_review(self):
        from src.notifications.events import render_inbox_text
        _, body = render_inbox_text(
            "leadgen.daily_summary", self._summary_params(awaiting_review=0))
        assert "待审阅" not in body


# ---------- §15 评审 P1：绑定激活不得绕过配额/时间窗（走 resume_recompute） ----------

def _paused_task_row():
    # _get_scheduler_task 列序：task_id, tenant_id, user_id, status
    return ("task-1", "tenant_test", "user_test", "paused")


def test_cmd_bind_scheduler_paused_uses_resume_recompute(monkeypatch):
    """paused 绑定：经 resume_recompute 激活（带租户有效上限与归属），不再
    直接 UPDATE status。"""
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.append(_paused_task_row())
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    resumed = {"task_id": "task-1", "status": "active",
               "next_due_at": "2026-11-05 09:00:00"}
    resume_mock = unittest.mock.MagicMock(return_value=resumed)
    max_mock = unittest.mock.MagicMock(return_value=5)
    with unittest.mock.patch("src.scheduler.db.ScheduledTaskDB.resume_recompute", resume_mock), \
         unittest.mock.patch("src.scheduler.schedule.max_tasks_per_user", max_mock):
        args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
        assert lead_db.cmd_bind_scheduler(args) == 0
    resume_mock.assert_called_once_with(
        "task-1", max_active=5, tenant_id="tenant_test", user_id="user_test")
    # 直接改 status 的 SQL 不再出现
    assert not any("SET status" in s for s, _ in conn.cur.executed)
    assert conn.commits == 1  # campaign 绑定仍单事务提交


def test_cmd_bind_scheduler_quota_exceeded_fails_without_binding(monkeypatch, capsys):
    """恢复达上限：绑定失败、不写 campaign（不绕过每人活跃任务上限）。"""
    from src.scheduler.db import ScheduledTaskQuotaError
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.append(_paused_task_row())
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    with unittest.mock.patch(
            "src.scheduler.db.ScheduledTaskDB.resume_recompute",
            side_effect=ScheduledTaskQuotaError("定时任务已达上限（5个）")), \
         unittest.mock.patch("src.scheduler.schedule.max_tasks_per_user", return_value=5):
        args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
        assert lead_db.cmd_bind_scheduler(args) == 1
    assert not any(s.startswith("UPDATE bs_ai_lead_gen_campaigns")
                   for s, _ in conn.cur.executed)
    assert conn.commits == 0
    assert "上限" in capsys.readouterr().out


def test_cmd_bind_scheduler_window_completed_rejected(monkeypatch, capsys):
    """任务时间窗已结束（resume 转 completed）：拒绝绑定，不写 campaign。"""
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchone_queue.append(_paused_task_row())
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    with unittest.mock.patch(
            "src.scheduler.db.ScheduledTaskDB.resume_recompute",
            return_value={"task_id": "task-1", "status": "completed",
                          "next_due_at": None}), \
         unittest.mock.patch("src.scheduler.schedule.max_tasks_per_user", return_value=5):
        args = type("A", (), {"campaign_id": 7, "task_id": "task-1"})()
        assert lead_db.cmd_bind_scheduler(args) == 1
    assert not any(s.startswith("UPDATE bs_ai_lead_gen_campaigns")
                   for s, _ in conn.cur.executed)
    assert "时间窗已结束" in capsys.readouterr().out


# ---------- 拆分双技能：多渠道坐标 / 分渠道话术 / 企业综述 / 钩子战绩 ----------

def _channel_env(conn, monkeypatch, campaign_id=7):
    conn.cur.fetchone_queue.append(campaign_row(campaign_id))  # get_campaign
    conn.cur.fetchall_queue.append([(1,), (2,)])               # contacts ids
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)


def test_add_channel_ok_and_dedup(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    conn.cur.fetchall_queue.insert(1, [])  # 已有 channels（contacts 后第二个 fetchall）
    _channel_env(conn, monkeypatch)
    # 注意 fetchall_queue 顺序：contacts -> existing channels
    conn.cur.fetchall_queue = [[(1,), (2,)], [(1, "linkedin", "https://x.co/acme")]]
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([
        {"contact_id": 1, "channel": "linkedin", "value": "https://x.co/acme"},  # 已存在 -> skip
        {"contact_id": 2, "channel": "whatsapp", "value": "+493012345678"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"channels_added": 1, "skipped_duplicate": 1}
    assert conn.commits == 1


def test_add_channel_rejects_enum_outside(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], []]
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([{"contact_id": 1, "channel": "tiktok", "value": "https://t.co/a"}]),
                 encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 1
    assert "channel 必须是" in capsys.readouterr().out
    assert conn.commits == 0


def test_add_channel_rejects_email_channel(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], []]
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([{"contact_id": 1, "channel": "email", "value": "a@b.com"}]),
                 encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 1
    assert "contacts.email" in capsys.readouterr().out


def test_add_channel_rejects_non_e164_phone(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], []]
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([{"contact_id": 1, "channel": "sms", "value": "00493012345678"}]),
                 encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 1
    assert "E.164" in capsys.readouterr().out


def test_add_channel_rejects_short_social_url(monkeypatch, tmp_path, capsys):
    # 社媒坐标必须是最终落地主页 URL 或 @handle，短链/裸域名拒绝
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], []]
    f = tmp_path / "channels.json"
    f.write_text(json.dumps([{"contact_id": 1, "channel": "linkedin", "value": "bit.ly/abc"}]),
                 encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_channel(args) == 1
    assert "落地主页 URL" in capsys.readouterr().out


def test_add_message_rejects_email_channel(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], []]
    f = tmp_path / "messages.json"
    f.write_text(json.dumps([{"contact_id": 1, "channel": "email", "content": "hi"}]),
                 encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_message(args) == 1
    out = capsys.readouterr().out
    assert "emails 表" in out and "add-email-draft" in out
    assert conn.commits == 0


def test_add_message_ok_and_dedup_by_contact_channel(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    _channel_env(conn, monkeypatch)
    conn.cur.fetchall_queue = [[(1,), (2,)], [(1, "sms")]]
    f = tmp_path / "messages.json"
    f.write_text(json.dumps([
        {"contact_id": 1, "channel": "sms", "content": "旧短信"},       # 已存在 -> skip
        {"contact_id": 2, "channel": "linkedin", "content": "连接请求"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_message(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"messages_added": 1, "skipped_duplicate": 1}
    inserts = [p for s, p in conn.cur.executed
               if s.startswith("INSERT INTO bs_ai_lead_gen_messages")]
    assert inserts and inserts[0][4] == "linkedin"
    assert conn.commits == 1


def test_set_lead_profile_writes_summary_and_profile_md(monkeypatch, tmp_path, capsys):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())           # get_campaign
    conn.cur.fetchall_queue.append([(5, "Acme Ltd")])        # leads 匹配
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    pf = tmp_path / "profile.md"
    pf.write_text("## 痛点\n1. 交期波动", encoding="utf-8")
    args = type("A", (), {"campaign_id": 7, "company": "Acme Ltd",
                          "summary": "德国密封件制造商", "profile_file": str(pf)})()
    assert lead_db.cmd_set_lead_profile(args) == 0
    updates = [(s, p) for s, p in conn.cur.executed
               if s.startswith("UPDATE bs_ai_lead_gen_leads")]
    assert updates and updates[0][1][0] == "德国密封件制造商"
    assert updates[0][1][1].startswith("## 痛点")
    assert conn.commits == 1


def test_set_lead_profile_requires_input(capsys):
    args = type("A", (), {"campaign_id": 7, "company": "Acme",
                          "summary": "", "profile_file": None})()
    assert lead_db.cmd_set_lead_profile(args) == 1
    assert "至少提供一项" in capsys.readouterr().out


def test_hook_stats_aggregates_by_hook_id(monkeypatch, capsys):
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([
        ("cost", 10, 8, 25),   # hook_id, drafted, sent, opens
        ("peer", 5, 5, 0),
    ])
    conn.cur.fetchall_queue.append([("cost", 2)])            # replies 聚合
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    args = type("A", (), {"campaign_id": 7})()
    assert lead_db.cmd_hook_stats(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["campaign_id"] == 7
    by_hook = {h["hook_id"]: h for h in out["hooks"]}
    assert by_hook["cost"] == {"hook_id": "cost", "drafted": 10, "sent": 8,
                               "opens": 25, "replies": 2}
    assert by_hook["peer"]["replies"] == 0


# ---------- 副本一致性（双技能同仓库） ----------

def test_email_rules_copies_identical():
    a = (SKILL_DIR / "email_rules.py").read_bytes()
    b = (SENDER_SKILL_DIR / "email_rules.py").read_bytes()
    assert hashlib.sha256(a).hexdigest() == hashlib.sha256(b).hexdigest()


def test_email_compliance_copies_identical():
    a = (SKILL_DIR.parent / "references" / "email-compliance.md").read_bytes()
    b = (SENDER_SKILL_DIR.parent / "references" / "email-compliance.md").read_bytes()
    assert hashlib.sha256(a).hexdigest() == hashlib.sha256(b).hexdigest()


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_sender_lead_db_shell_forwards_cli_and_symbols():
    """sender 侧 lead_db.py 薄壳：注入权威副本符号 + CLI main() 双语义可用。"""
    shell = _load_module("sender_lead_db_shell", SENDER_SKILL_DIR / "lead_db.py")
    for fn in ("cmd_init", "cmd_add_contact", "cmd_hook_stats", "get_identity", "init_tables"):
        assert callable(getattr(shell, fn, None))
    assert hasattr(shell, "main")


def test_sender_hook_library_shell_forwards_cli():
    shell = _load_module("sender_hook_library_shell", SENDER_SKILL_DIR / "hook_library.py")
    assert callable(getattr(shell, "main", None))
    assert callable(getattr(shell, "cmd_record", None))


# ---------- hook_library 租户级库闭环（B2B_HOOK_LIBRARY 隔离） ----------

@pytest.fixture()
def hook_lib_env(tmp_path, monkeypatch):
    monkeypatch.setenv("B2B_HOOK_LIBRARY", str(tmp_path / "hook_library"))
    return tmp_path / "hook_library"


def _hl_args(**kw):
    base = {"key": None, "name": None, "product": None, "icp": None, "lang": None,
            "segment": [], "business": None, "market": None, "lang2": None}
    base.update(kw)
    return type("A", (), base)()


def test_hook_library_register_recommend_record_loop(hook_lib_env, capsys):
    import hook_library

    assert hook_library.cmd_register(_hl_args(
        key="ai-marketing-agent", name="AI 营销智能体", product="AI 营销智能体",
        icp="海外营销代理", lang="zh", segment=["agency"])) == 0
    assert hook_library.cmd_add_market(_hl_args(
        business="ai-marketing-agent", market="de")) == 0

    # 战绩回写（hook-stats JSON 形态）
    stats_file = hook_lib_env.parent / "hook_stats.json"
    stats_file.write_text(json.dumps({
        "campaign_id": 12,
        "hooks": [{"hook_id": "cost", "drafted": 30, "sent": 30, "opens": 10, "replies": 3}],
    }), encoding="utf-8")
    args = _hl_args(business="ai-marketing-agent", market="DE", segment="agency")
    args.stats_file = str(stats_file)
    assert hook_library.cmd_record(args) == 0

    # 同 campaign 重跑幂等覆盖，不叠加
    assert hook_library.cmd_record(args) == 0

    data = json.loads((hook_lib_env / "businesses" / "ai-marketing-agent.json")
                      .read_text(encoding="utf-8"))
    camp = data["campaigns"]["campaign_12"]
    st = camp["stats"]["DE|agency|cost"]
    assert st["sent"] == 30 and st["replies"] == 3
    assert st["market"] == "DE" and st["segment"] == "agency"
    assert "agency" in data["segments"] and "DE" in data["markets"]


# ---------- recipient_check 收件域名 MX 硬闸（2026-12-24） ----------

def test_recipient_check_copies_identical():
    """双技能一致副本（同 email_rules.py 惯例）：两侧 byte 级相同。"""
    a = (SKILL_DIR / "recipient_check.py").read_bytes()
    b = (SENDER_SKILL_DIR / "recipient_check.py").read_bytes()
    assert hashlib.sha256(a).hexdigest() == hashlib.sha256(b).hexdigest()


def _fake_dns_responses(table):
    """按 (name, qtype) 查表返回 _dns_query_udp 约定结果；未命中 = 有 MX（默认放行）。"""
    def fake(name, qtype, resolver, timeout=8):
        if (name, qtype) in table:
            return table[(name, qtype)]
        if qtype == "MX":
            return ([f"10 mx.{name}"], "")
        return ([], "")
    return fake


def test_recipient_check_statuses(monkeypatch):
    import recipient_check as rc
    table = {
        ("good.com", "MX"): (["10 mx.good.com"], ""),
        ("afall.com", "A"): (["1.2.3.4"], ""),
        ("dead.com", "MX"): ([], ""),          # NODATA
        ("dead.com", "A"): ([], ""),           # NODATA
        ("dead.com", "AAAA"): ([], ""),        # NODATA
        ("nxd.com", "MX"): ([], "NXDOMAIN"),
        ("slow.com", "MX"): ([], "DNS 超时"),
    }
    monkeypatch.setattr(rc, "_dns_query_udp", _fake_dns_responses(table))
    assert rc.probe_domain("good.com")["status"] == "ok"
    assert rc.probe_domain("afall.com")["status"] == "ok"        # A fallback
    assert rc.probe_domain("dead.com")["status"] == "invalid"    # 全 NODATA
    assert rc.probe_domain("nxd.com")["status"] == "invalid"     # NXDOMAIN
    assert rc.probe_domain("slow.com")["status"] == "unknown"    # 故障 fail-open
    assert rc.recipient_invalid("a@dead.com") is True
    assert rc.recipient_invalid("a@slow.com") is False           # 宁退信不误杀
    assert rc.recipient_invalid("no-domain") is True             # 域名格式无效
    assert rc.recipient_invalid("a@sub.slow.com") is False       # fake 默认放行（未命中 = 有 MX）


def test_recipient_check_cache_hit(monkeypatch, tmp_path):
    import recipient_check as rc
    calls = {"n": 0}

    def counting(name, qtype, resolver, timeout=8):
        calls["n"] += 1
        return ([], "")
    monkeypatch.setattr(rc, "_dns_query_udp", counting)
    cache = str(tmp_path / "mx_cache.json")
    assert rc.probe_domain("dead.com", cache_path=cache)["status"] == "invalid"
    before = calls["n"]
    assert rc.probe_domain("dead.com", cache_path=cache)["status"] == "invalid"
    assert calls["n"] == before, "缓存命中不再打 DNS"


def test_recipient_check_domain_block_flow(tmp_path):
    import recipient_check as rc
    unsub = tmp_path / "unsubscribed.csv"
    assert rc.domain_blocked("x@blocked.io", unsub) is False
    assert rc.record_bounce_and_maybe_block(tmp_path, "blocked.io", unsub_path=unsub) is False
    assert rc.record_bounce_and_maybe_block(tmp_path, "blocked.io", unsub_path=unsub) is True
    assert rc.domain_blocked("x@blocked.io", unsub) is True
    assert rc.record_bounce_and_maybe_block(tmp_path, "blocked.io", unsub_path=unsub) is False  # 已拉黑不重复写行


def test_add_contact_mx_gate_blocks_invalid_domain(monkeypatch, tmp_path):
    """MX 硬闸：域名无效的联系人拒收入库，公司 lead 保留。"""
    import recipient_check as rc
    monkeypatch.setattr(rc, "_dns_query_udp",
                        _fake_dns_responses({("dead.io", "MX"): ([], "NXDOMAIN")}))
    conn = FakeConn()
    conn.cur.fetchone_queue.append(campaign_row())
    conn.cur.fetchall_queue.append([(1, "Acme Ltd")])
    conn.cur.fetchall_queue.append([])
    conn.cur.fetchall_queue.append([])
    monkeypatch.setattr(lead_db, "get_conn", lambda: conn)
    monkeypatch.setattr(lead_db, "campaign_dir", lambda t, c: tmp_path)
    monkeypatch.setattr(lead_db, "load_target_config", lambda p: {})
    f = tmp_path / "contacts.json"
    f.write_text(json.dumps([
        {"name": "Dead", "email": "dead@dead.io", "company": "Acme Ltd",
         "email_source": "official_site", "confidence": "high"},
        {"name": "Alive", "email": "alive@acme.com", "company": "Acme Ltd",
         "email_source": "official_site", "confidence": "high"},
    ]), encoding="utf-8")
    args = type("A", (), {"json_file": str(f), "campaign_id": 7})()
    assert lead_db.cmd_add_contact(args) == 0
    params_list = [p for s, p in conn.cur.executed
                   if s.startswith("INSERT INTO bs_ai_lead_gen_contacts")]
    assert len(params_list) == 1 and params_list[0][6] == "alive@acme.com"


def test_is_bounce_mail_features():
    assert reply_monitor.is_bounce_mail(
        {"from_addr": "postmaster@qq.com", "subject": "随便"}) is True
    assert reply_monitor.is_bounce_mail(
        {"from_addr": "someone@x.com",
         "subject": "来自qq.com的退信 很抱歉您发送的邮件被退回"}) is True
    assert reply_monitor.is_bounce_mail(
        {"from_addr": "someone@x.com",
         "subject": "Undeliverable: [EXT]:5 weeks saved"}) is True
    assert reply_monitor.is_bounce_mail(
        {"from_addr": "client@lendlease.com",
         "subject": "RE: 5 weeks saved on wet-area fit-out"}) is False


def test_resolve_bounce_target_via_email_id_and_body_fallback(tmp_path):
    conn = FakeConn()
    # email_id 归因：JOIN 查询返回 (email, contact_id)
    conn.cur.fetchone_queue.append(("k@dead.io", 33))
    addr, cid = reply_monitor._resolve_bounce_target(
        conn.cur, {"email_id": 9}, "", {}, "sender@me.com")
    assert addr == "k@dead.io" and cid == 33
    # 正文提取兜底：命中联系人、排除发件邮箱自身
    addr2, cid2 = reply_monitor._resolve_bounce_target(
        conn.cur, None, "无法发送到 dead@x.io；From: sender@me.com",
        {"dead@x.io": {"contact_id": 44}}, "sender@me.com")
    assert addr2 == "dead@x.io" and cid2 == 44


def test_cmd_dry_run_mx_gate_flags(monkeypatch, capsys, tmp_path):
    """dry-run 对无效域名输出 BLOCK flag（不发送），正常域名不受影响。"""
    import recipient_check as rc
    monkeypatch.setattr(rc, "_dns_query_udp",
                        _fake_dns_responses({("dead.io", "MX"): ([], "NXDOMAIN")}))
    cfg = {"_mx_cache_path": str(tmp_path / "c.json"),
           "_unsub_path": str(tmp_path / "unsub.csv")}
    items = [
        {"to": "a@dead.io", "subject_a": "Subject A line", "subject_b": "Subject B line",
         "body": "hello", "confidence": "high", "email_source": "official_site",
         "email_relevance": "relevant"},
        {"to": "a@ok.io", "subject_a": "Subject A line", "subject_b": "Subject B line",
         "body": "hello", "confidence": "high", "email_source": "official_site",
         "email_relevance": "relevant"},
    ]
    send_emails.cmd_dry_run(items, cfg, {}, [], {})
    out = capsys.readouterr().out
    assert "a@dead.io" in out and "invalid domain" in out
    assert "a@ok.io" in out


def test_save_unsubscribed_merges_disk_rows(tmp_path, capsys):
    """P1 回归：内存 dict 快照重写不得抹掉运行中途 append 的 domain:xxx 行。"""
    import csv
    unsub_dir = tmp_path
    path = unsub_dir / "unsubscribed.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["email", "date", "reason"])
        w.writeheader()
        w.writerow({"email": "domain:blocked.io", "date": "2026-12-24",
                    "reason": "domain_hard_bounces"})
    # 内存快照只含 email 行（load 时的旧状态，无 domain 行）
    send_emails.save_unsubscribed(unsub_dir, {
        "bounce@x.com": {"email": "bounce@x.com", "date": "2026-12-24",
                         "reason": "bounce_hard"}})
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig", newline="")))
    keys = {r["email"] for r in rows}
    assert "domain:blocked.io" in keys, "运行中途 append 的整域拉黑行不得被重写抹除"
    assert "bounce@x.com" in keys


def test_finalize_bounce_files_unsub_and_block(tmp_path):
    """commit 后文件侧动作：地址进退订 + 达阈值整域拉黑。"""
    unsub_dir = tmp_path
    actions = [("b1@blocked.io", "blocked.io"), ("b2@blocked.io", "blocked.io"),
               (None, None)]
    blocked = reply_monitor.finalize_bounce_files(actions, unsub_dir)
    assert blocked == ["blocked.io"]
    unsub = (unsub_dir / "unsubscribed.csv").read_text(encoding="utf-8")
    assert "b1@blocked.io" in unsub and "domain:blocked.io" in unsub
    assert reply_monitor.finalize_bounce_files(
        [("b1@blocked.io", "blocked.io")], unsub_dir) == []
