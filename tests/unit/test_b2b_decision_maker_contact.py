"""b2b-decision-maker-contact 技能单测。

覆盖：contact_pack.py 全链路（init -> upsert -> add-channel -> build -> validate ->
export，绝对路径模式）、campaign 相对名称身份校验、email_deobfuscate 自检、
batch_delegate contacts 字段映射、aid_scrape_executor 分类/规范化函数。
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[2] / "src" / "skills" / "b2b-decision-maker-contact-1.0.0"
SCRIPTS = SKILL_DIR / "scripts"

pytestmark = pytest.mark.skills


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def contact_pack():
    mod = _load("contact_pack")
    # 隔离租户身份：测试用绝对路径模式，不依赖 skill_executor 注入
    saved = {k: os.environ.pop(k) for k in ("AID_TENANT_ID", "CURRENT_TENANT_ID") if k in os.environ}
    yield mod
    os.environ.update(saved)


@pytest.fixture()
def campaign_dir(tmp_path):
    d = tmp_path / "cmp-test"
    d.mkdir()
    return d


class TestContactPackLifecycle:
    def test_init_creates_skeleton(self, contact_pack, campaign_dir):
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        for f in ("leads.csv", "contacts.csv", "suppression.csv",
                  "channel_evidence.jsonl", "meta.json", "contact_pack.json"):
            assert (campaign_dir / f).exists()
        meta = json.loads((campaign_dir / "meta.json").read_text(encoding="utf-8"))
        assert meta["market"] == "CN"
        assert meta["channels"] == ["email", "call"]

    def _run(self, contact_pack, *argv):
        old = sys.argv
        sys.argv = ["contact_pack.py"] + list(argv)
        try:
            return contact_pack.main()
        finally:
            sys.argv = old

    def test_guessed_email_never_ready(self, contact_pack, campaign_dir):
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        data_dir = campaign_dir / "_data"
        data_dir.mkdir()
        leads = data_dir / "leads.json"
        leads.write_text(json.dumps([{"company": "ACME", "country": "CN"}]), encoding="utf-8")
        contacts = data_dir / "contacts.json"
        contacts.write_text(json.dumps([{
            "company": "ACME", "contact_id": "acme-1", "name": "张三", "title": "总经理",
            "role_level": "c_level", "source": "official_site",
            "source_url": "https://acme.cn/team", "notes": "",
        }]), encoding="utf-8")
        ch = data_dir / "ch.jsonl"
        ch.write_text(json.dumps({
            "contact_id": "acme-1", "channel": "email",
            "value": "guess@acme.cn", "source": "guessed", "confidence": "low",
            "source_url": "https://acme.cn", "evidence": "按名字拼的",
        }, ensure_ascii=False), encoding="utf-8")
        assert self._run(contact_pack, "upsert-lead", "--campaign", str(campaign_dir), "--data", str(leads)) == 0
        assert self._run(contact_pack, "upsert-contact", "--campaign", str(campaign_dir), "--data", str(contacts)) == 0
        assert self._run(contact_pack, "add-channel", "--campaign", str(campaign_dir), "--data", str(ch)) == 0
        assert self._run(contact_pack, "build", "--campaign", str(campaign_dir)) == 0
        import csv as _csv
        with (campaign_dir / "contacts_ready.csv").open(encoding="utf-8", newline="") as f:
            rows = list(_csv.DictReader(f))
        assert rows and rows[0]["status"] == "needs_verification"

    def test_company_cap_enforced(self, contact_pack, campaign_dir):
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        data_dir = campaign_dir / "_data"
        data_dir.mkdir()
        (data_dir / "leads.json").write_text(
            json.dumps([{"company": "ACME", "country": "CN"}]), encoding="utf-8")
        contacts = [{"company": "ACME", "contact_id": f"c{i}", "name": f"人{i}",
                     "title": "总经理", "role_level": "c_level", "source": "official_site",
                     "source_url": "https://acme.cn", "notes": ""} for i in range(3)]
        (data_dir / "contacts.json").write_text(json.dumps(contacts), encoding="utf-8")
        chl = [{"contact_id": f"c{i}", "channel": "email", "value": f"p{i}@acme.cn",
                "source": "official_site", "confidence": "high",
                "source_url": "https://acme.cn", "evidence": "官网团队页"} for i in range(3)]
        (data_dir / "ch.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in chl), encoding="utf-8")
        self._run(contact_pack, "upsert-lead", "--campaign", str(campaign_dir), "--data", str(data_dir / "leads.json"))
        self._run(contact_pack, "upsert-contact", "--campaign", str(campaign_dir), "--data", str(data_dir / "contacts.json"))
        self._run(contact_pack, "add-channel", "--campaign", str(campaign_dir), "--data", str(data_dir / "ch.jsonl"))
        self._run(contact_pack, "build", "--campaign", str(campaign_dir))
        import csv as _csv
        with (campaign_dir / "contacts_ready.csv").open(encoding="utf-8", newline="") as f:
            rows = list(_csv.DictReader(f))
        ready_companies = {r["contact_id"] for r in rows if r["status"] == "ready"}
        assert len(ready_companies) == 2

    def test_export_phone_type_filter(self, contact_pack, campaign_dir):
        """call 坐标按 phone_type=mobile 过滤导出（加微信/发短信场景）。"""
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        data_dir = campaign_dir / "_data"
        data_dir.mkdir()
        (data_dir / "leads.json").write_text(
            json.dumps([{"company": "ACME", "country": "CN"}]), encoding="utf-8")
        (data_dir / "contacts.json").write_text(json.dumps([{
            "company": "ACME", "contact_id": "c1", "name": "张三", "title": "总经理",
            "role_level": "c_level", "source": "official_site",
            "source_url": "https://acme.cn", "notes": ""}]), encoding="utf-8")
        chl = [{"contact_id": "c1", "channel": "call", "value": "+8613800138000",
                "phone_type": "mobile", "source": "official_site", "confidence": "high",
                "source_url": "https://acme.cn", "evidence": "官网标 Mobil"},
               {"contact_id": "c1", "channel": "call", "value": "+8651086685808",
                "phone_type": "landline", "source": "official_site", "confidence": "high",
                "source_url": "https://acme.cn", "evidence": "官网固话"}]
        (data_dir / "ch.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in chl), encoding="utf-8")
        self._run(contact_pack, "upsert-lead", "--campaign", str(campaign_dir), "--data", str(data_dir / "leads.json"))
        self._run(contact_pack, "upsert-contact", "--campaign", str(campaign_dir), "--data", str(data_dir / "contacts.json"))
        self._run(contact_pack, "add-channel", "--campaign", str(campaign_dir), "--data", str(data_dir / "ch.jsonl"))
        self._run(contact_pack, "build", "--campaign", str(campaign_dir))
        out = campaign_dir / "queue" / "mobile.csv"
        self._run(contact_pack, "export", "--campaign", str(campaign_dir), "--channel", "call",
                  "--phone-type", "mobile", "--out", str(out), "--format", "csv")
        import csv as _csv
        with out.open(encoding="utf-8", newline="") as f:
            rows = list(_csv.DictReader(f))
        assert len(rows) == 1 and rows[0]["value"] == "+8613800138000"


class TestCampaignPathResolution:
    def test_relative_name_without_identity_fails(self, contact_pack, tmp_path, monkeypatch):
        monkeypatch.delenv("AID_TENANT_ID", raising=False)
        monkeypatch.delenv("CURRENT_TENANT_ID", raising=False)
        with pytest.raises(SystemExit, match="AID_TENANT_ID"):
            contact_pack.resolve_campaign_root("cmp-x")

    def test_invalid_name_rejected(self, contact_pack):
        with pytest.raises(SystemExit, match="campaign 名称"):
            contact_pack.resolve_campaign_root("bad name!")
        # 相对路径形态（含分隔符）一律拒绝，防路径穿越
        with pytest.raises(SystemExit, match="路径穿越"):
            contact_pack.resolve_campaign_root("../evil")

    def test_absolute_path_passthrough(self, contact_pack, tmp_path):
        assert contact_pack.resolve_campaign_root(str(tmp_path)) == Path(tmp_path)


class TestEmailDeobfuscate:
    def test_selftest(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "email_deobfuscate.py"), "--selftest"],
            capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr


class TestBatchDelegateContacts:
    def test_probe_mapping(self, tmp_path):
        probe = tmp_path / "probe"
        probe.mkdir()
        report = {
            "ok": True,
            "task": {"url": "https://acme.cn", "company": "ACME", "country": "CN"},
            "result": {
                "base_url": "https://acme.cn",
                "emails": [
                    {"email": "zhangsan@acme.cn", "type": "personal", "function": "",
                     "relevance": "relevant", "sources": ["https://acme.cn#plain"]},
                    {"email": "info@acme.cn", "type": "generic", "function": "综合窗口",
                     "relevance": "generic", "sources": ["https://acme.cn/contact#plain"]},
                ],
                "phones": [{"value": "+8613800138000", "phone_type": "mobile"}],
            },
        }
        (probe / "001-acme.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        out = tmp_path / "entries.json"
        mod = _load("batch_delegate")

        class A:
            pass

        args = A()
        args.probe = str(probe)
        args.out = str(out)
        assert mod.cmd_contacts(args) == 0
        rows = json.loads(out.read_text(encoding="utf-8"))
        assert len(rows) == 2
        by_email = {r["email"]: r for r in rows}
        assert by_email["zhangsan@acme.cn"]["email_source"] == "official_site"
        # 上游口径：personal 需核验归属 -> medium；官网明示公开窗口 -> high/generic->medium
        assert by_email["zhangsan@acme.cn"]["confidence"] == "medium"
        assert by_email["info@acme.cn"]["confidence"] == "medium"
        assert by_email["zhangsan@acme.cn"]["phone"] == "+8613800138000"
        assert by_email["zhangsan@acme.cn"]["phone_type"] == "mobile"


class TestScrapeExecutorHelpers:
    @classmethod
    def setup_class(cls):
        cls.mod = _load("aid_scrape_executor")

    def test_classify_email_generic_prefixes(self):
        for addr, fn in (("info@acme.cn", "综合窗口"), ("hr@acme.cn", "HR"),
                         ("sales@acme.cn", "销售"), ("noreply@acme.cn", "系统")):
            etype, function, rel = self.mod.classify_email(addr)
            assert etype == "generic" and rel == "generic" and function == fn

    def test_classify_email_personal(self):
        etype, function, rel = self.mod.classify_email("zhangsan@acme.cn")
        assert (etype, function, rel) == ("personal", "", "relevant")

    def test_normalize_phone_cn(self):
        assert self.mod.normalize_phone("138-0013-8000", "CN") == "+8613800138000"
        assert self.mod.normalize_phone("0510-86685808", "CN") == "+8651086685808"
        assert self.mod.normalize_phone("400-800-8888", "CN").startswith("+86400")
        assert self.mod.normalize_phone("008613800138000", "CN") == "+8613800138000"

    def test_classify_phone(self):
        assert self.mod.classify_phone("+8613800138000", "CN") == "mobile"
        assert self.mod.classify_phone("+864008008888", "CN") == "toll_free"
        assert self.mod.classify_phone("+8651086685808", "CN") == "landline"
        assert self.mod.classify_phone("+442071234567", "GB") == ""  # 海外不判，留证据标注
        assert self.mod.classify_phone("+18005550199", "US") == "toll_free"

    def test_load_web_search_resolves_repo_copy(self):
        """容器/仓库环境下应能定位 web-search-pro 的 web_search.py。"""
        ws = self.mod._load_web_search()
        assert Path(ws).name == "web_search.py" and Path(ws).exists()


class TestCrawlConcurrencyHelpers:
    """2026-12-04 并发扩量改造：预排除归一化与排除文件加载（借鉴 workbuddy）。"""

    @classmethod
    def setup_class(cls):
        sys.path.insert(0, str(SCRIPTS))
        cls.msc = _load("multi_source_crawl")
        cls.mass = _load("qiyeku_mass_crawl")

    def test_norm_mobile_alignment_with_lead_scout_db(self):
        # 与 lead_scout_db.norm_value('call') 同口径（known-values 导出文件直接可比）
        assert self.msc.norm_mobile("+8613911382193") == "13911382193"
        assert self.msc.norm_mobile("139 1138 2193") == "13911382193"
        assert self.mass.norm_mobile("8613809668802") == "13809668802"
        assert self.mass.norm_mobile("") == ""

    def test_load_exclude_set(self, tmp_path):
        f = tmp_path / "known.txt"
        f.write_text("13911382193\n\n13809668802\n", encoding="utf-8")
        assert self.msc.load_exclude_set(str(f)) == {"13911382193", "13809668802"}
        assert self.msc.load_exclude_set("") == set()
        assert self.mass.load_exclude_set(str(tmp_path / "missing.txt")) == set()


class TestImportClosedLoop:
    """上游 v1.2.0 新增：CN 名录站「同页姓名一致闭环」导入。"""

    @classmethod
    def setup_class(cls):
        sys.path.insert(0, str(SCRIPTS))  # import_closed_loop 惰性 import contact_pack
        cls.mod = _load("import_closed_loop")

    def test_e164_normalization(self):
        assert self.mod.e164("13800138000") == "+8613800138000"
        assert self.mod.e164("8613800138000") == "+8613800138000"
        assert self.mod.e164("138-0013-8000") == "+8613800138000"
        assert self.mod.e164("0510-86685808") == ""  # 固话不收
        assert self.mod.e164("") == ""

    def test_closed_loop_mode_a(self):
        ev = "qiyeku b2b 商铺页显示联系人张三手机13800138000，同页法定代表人为张三，姓名一致闭环"
        assert self.mod.closed_loop_ok("张三", ev)

    def test_closed_loop_mode_c(self):
        ev = "顺企网页面显示经理王五（法定代表人，100%股东），页面手机18000180000，姓名一致闭环"
        assert self.mod.closed_loop_ok("王五", ev)

    def test_closed_loop_rejected_no_identity(self):
        # 只有「联系人+电话」无法人/高管身份字段 -> 不闭环（返回 (False, None)）
        ev = "名录页显示联系人张三手机13800138000"
        assert self.mod.closed_loop_ok("张三", ev) == (False, None)

    def test_closed_loop_name_mismatch_downgraded_not_rejected(self):
        # 2026-12-04 放宽：联系人与法人不同名 -> 不再拒绝，闭环成立但身份降级「联系人」
        # （手机归属页面明示的联系人本人；不冒认法人姓名）
        ev = "商铺页显示联系人张三手机13800138000，同页法定代表人为李四，姓名一致闭环"
        ok, override = self.mod.closed_loop_ok("张三", ev)
        assert ok is True
        assert override == "联系人"

    def test_closed_loop_same_name_no_override(self):
        # 同页同名：身份保持默认（无 override）
        ev = "qiyeku b2b 商铺页显示联系人张三手机13800138000，同页法定代表人为张三，姓名一致闭环"
        ok, override = self.mod.closed_loop_ok("张三", ev)
        assert ok is True and override is None

    def test_import_name_mismatch_downgrades_title(self, contact_pack, campaign_dir, tmp_path):
        # 2026-12-04 放宽语义：联系人A + 法人B 同页不同名 -> 入库，title 降级「联系人」
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        batch = tmp_path / "ver_batch_mismatch.json"
        batch.write_text(json.dumps([{
            "company": "示例差异五金厂", "city": "苏州", "industry": "五金",
            "name": "张三", "phone": "13800138001", "title": "法定代表人",
            "source_url": "https://www.qiyeku.cn/b2b/2.html",
            "evidence": "商铺页显示联系人张三手机13800138001，同页法定代表人为李四",
        }], ensure_ascii=False), encoding="utf-8")
        old = sys.argv
        sys.argv = ["import_closed_loop.py", "--campaign", str(campaign_dir),
                    "--data", str(batch), "--source", "directory"]
        try:
            self.mod.main()
        finally:
            sys.argv = old
        contacts = (campaign_dir / "contacts.csv").read_text(encoding="utf-8-sig")
        assert "张三" in contacts and "联系人" in contacts
        # evidence 行仍带 verified=True（手机归属联系人本人，页面直证）
        ev = json.loads((campaign_dir / "channel_evidence.jsonl").read_text(encoding="utf-8").strip())
        assert ev["value"] == "+8613800138001" and ev["verified"] is True

    def test_import_and_idempotent(self, contact_pack, campaign_dir, tmp_path):
        self._run(contact_pack, "init", "--campaign", str(campaign_dir), "--market", "CN")
        batch = tmp_path / "ver_batch1.json"
        batch.write_text(json.dumps([{
            "company": "无锡示例五金厂", "city": "无锡", "industry": "五金",
            "name": "张三", "phone": "13800138000", "title": "法定代表人",
            "source_url": "https://www.qiyeku.cn/b2b/1.html",
            "evidence": "qiyeku b2b 商铺页显示联系人张三手机13800138000，同页法定代表人为张三，姓名一致闭环",
        }], ensure_ascii=False), encoding="utf-8")

        class A:
            pass

        # 直接调用 main（走 sys.argv 注入参数）
        old = sys.argv
        sys.argv = ["import_closed_loop.py", "--campaign", str(campaign_dir),
                    "--data", str(batch), "--source", "directory"]
        try:
            self.mod.main()
        finally:
            sys.argv = old
        # 三张表都写入
        leads = (campaign_dir / "leads.csv").read_text(encoding="utf-8-sig")
        contacts = (campaign_dir / "contacts.csv").read_text(encoding="utf-8-sig")
        ev = (campaign_dir / "channel_evidence.jsonl").read_text(encoding="utf-8")
        assert "无锡示例五金厂" in leads
        assert "张三" in contacts
        assert json.loads(ev.strip())["value"] == "+8613800138000"
        assert json.loads(ev.strip())["verified"] is True
        # 幂等重跑：0 新增
        import io
        import contextlib
        old = sys.argv
        sys.argv = ["import_closed_loop.py", "--campaign", str(campaign_dir),
                    "--data", str(batch), "--source", "directory"]
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.mod.main()
        finally:
            sys.argv = old
        assert "leads=0" in buf.getvalue()

    def _run(self, contact_pack, *argv):
        old = sys.argv
        sys.argv = ["contact_pack.py"] + list(argv)
        try:
            return contact_pack.main()
        finally:
            sys.argv = old


class TestContactPackV101:
    """上游 contact_pack.py v1.0.1 修复集。"""

    @classmethod
    def setup_class(cls):
        cls.mod = _load("contact_pack")

    def _run(self, *argv):
        old = sys.argv
        sys.argv = ["contact_pack.py"] + list(argv)
        try:
            return self.mod.main()
        finally:
            sys.argv = old

    def test_add_channel_rejects_invalid_e164(self, campaign_dir, tmp_path, capsys):
        self._run("init", "--campaign", str(campaign_dir), "--market", "CN")
        ch = tmp_path / "ch_bad.jsonl"
        ch.write_text(json.dumps({
            "contact_id": "c1", "company": "ACME", "channel": "call",
            "value": "13800138000",  # 缺 +86 前缀，非 E.164
            "phone_type": "mobile", "source": "directory",
            "source_url": "https://x.test", "confidence": "high",
            "evidence": "明示手机", "verified": True,
        }, ensure_ascii=False), encoding="utf-8")
        self._run("add-channel", "--campaign", str(campaign_dir), "--data", str(ch))
        # 非法号码不落盘
        content = (campaign_dir / "channel_evidence.jsonl").read_text(encoding="utf-8").strip()
        assert content == ""
        assert "非法 E.164" in capsys.readouterr().err

    def test_export_columns_subset(self, campaign_dir, tmp_path):
        self._run("init", "--campaign", str(campaign_dir), "--market", "CN")
        leads = tmp_path / "leads.json"
        leads.write_text(json.dumps([{"company": "ACME", "country": "CN"}], ensure_ascii=False), encoding="utf-8")
        contacts = tmp_path / "contacts.json"
        contacts.write_text(json.dumps([{
            "company": "ACME", "contact_id": "c1", "name": "张三",
            "title": "法定代表人", "role_level": "owner", "source": "directory",
            "source_url": "https://x.test", "notes": "",
        }], ensure_ascii=False), encoding="utf-8")
        ch = tmp_path / "ch.jsonl"
        ch.write_text(json.dumps({
            "contact_id": "c1", "company": "ACME", "channel": "call",
            "value": "+8613800138000", "phone_type": "mobile",
            "source": "directory", "source_url": "https://x.test",
            "confidence": "high", "evidence": "明示手机", "verified": True,
        }, ensure_ascii=False), encoding="utf-8")
        self._run("upsert-lead", "--campaign", str(campaign_dir), "--data", str(leads))
        self._run("upsert-contact", "--campaign", str(campaign_dir), "--data", str(contacts))
        self._run("add-channel", "--campaign", str(campaign_dir), "--data", str(ch))
        self._run("build", "--campaign", str(campaign_dir))
        out = tmp_path / "mobile_slim.csv"
        self._run("export", "--campaign", str(campaign_dir), "--channel", "call",
                  "--phone-type", "mobile", "--columns", "company,name,title,value",
                  "--out", str(out), "--format", "csv")
        import csv as _csv
        with open(out, encoding="utf-8") as f:
            rows = list(_csv.DictReader(f))
        assert list(rows[0].keys()) == ["company", "name", "title", "value"]
        assert rows[0]["value"] == "+8613800138000"

    def test_build_flags_cross_company_contact_conflict(self, campaign_dir, tmp_path):
        import csv as _csv
        self._run("init", "--campaign", str(campaign_dir), "--market", "CN")
        # 手工写 contacts.csv：同 contact_id 跨公司 -> build 必须标 fail
        contacts = campaign_dir / "contacts.csv"
        with open(contacts, "w", encoding="utf-8", newline="") as f:
            w = _csv.DictWriter(f, fieldnames=self.mod.CONTACTS_COLUMNS)
            w.writeheader()
            w.writerow({"company": "ACME", "contact_id": "c1", "name": "张三",
                        "title": "法定代表人", "role_level": "owner",
                        "source": "directory", "source_url": "", "notes": ""})
            w.writerow({"company": "其他公司", "contact_id": "c1", "name": "李四",
                        "title": "总经理", "role_level": "c_level",
                        "source": "directory", "source_url": "", "notes": ""})
        self._run("build", "--campaign", str(campaign_dir))
        pack = json.loads((campaign_dir / "contact_pack.json").read_text(encoding="utf-8"))
        issues = pack["validation"]["issues"]
        assert any("跨公司冲突" in i for i in issues)
        assert pack["validation"]["status"] == "fail"


class TestMultiSourceParse:
    """multi_source_crawl 离线解析函数（不发网络请求）。"""

    @classmethod
    def setup_class(cls):
        cls.mod = _load("multi_source_crawl")

    def test_parse_detail_b2b168(self):
        html = (
            "<html><head><title>无锡示例五金厂 - 八方资源网</title></head><body>"
            "<table><tr><th>法人代表或负责人</th><td>张三</td></tr></table>"
            "<dl><dt>移动电话：</dt><dd>13800138000</dd></dl>"
            "</body></html>"
        )
        rec = self.mod.parse_detail(html, "https://www.b2b168.com/c168-123.html")
        assert rec is not None
        assert rec["company"] == "无锡示例五金厂"
        assert rec["name"] == "张三"
        assert rec["phone"] == "13800138000"
        assert "张三" in rec["evidence"]

    def test_parse_detail_landline_not_accepted(self):
        html = (
            "<html><head><title>某厂 - 八方资源网</title></head><body>"
            "<table><tr><th>法人代表或负责人</th><td>张三</td></tr></table>"
            "<dl><dt>移动电话：</dt><dd>051086685808</dd></dl>"
            "</body></html>"
        )
        assert self.mod.parse_detail(html, "https://www.b2b168.com/c168-124.html") is None


class TestBatchDelegateSearchPacing:
    """batch_delegate search 模式的出口分片 / 出口限速 / 运行预算（2026-12-08）。

    用假执行器脚本记录每次被调用时的 WEBSEARCH_BAIDU_PROXY 与时间戳，
    走真实 main() 子进程链路验证行为。
    """

    FAKE_EXECUTOR = (
        "import json, os, sys, time\n"
        "rec = {'proxy': os.environ.get('WEBSEARCH_BAIDU_PROXY', ''),\n"
        "       't': time.time(), 'query': sys.argv[2]}\n"
        "with open(os.environ['REC_FILE'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(rec) + '\\n')\n"
        "print(json.dumps({'results': [{'title': 'hit', 'url': 'https://x.cn'}]}))\n"
    )

    def _run_batch(self, tmp_path, queries, extra_args, proxies, monkeypatch):
        """跑一次 batch_delegate search，返回 (stdout, index, 记录列表)。"""
        rec_file = tmp_path / "rec.jsonl"
        executor = tmp_path / "fake_search.py"
        executor.write_text(self.FAKE_EXECUTOR, encoding="utf-8")
        qfile = tmp_path / "queries.txt"
        qfile.write_text("\n".join(queries) + "\n", encoding="utf-8")
        out_dir = tmp_path / "search"

        monkeypatch.setenv("B2B_WEB_SEARCH", str(executor))
        monkeypatch.setenv("REC_FILE", str(rec_file))
        monkeypatch.setenv("WEBSEARCH_BAIDU_PROXY", ",".join(proxies))
        argv = ["batch_delegate.py", "search",
                "--input", str(qfile), "--out-dir", str(out_dir),
                "--delay", "0"] + extra_args
        old_argv, old_rc = sys.argv, None
        sys.argv = argv
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            mod = _load("batch_delegate")
            try:
                old_rc = mod.main()
            finally:
                sys.argv = old_argv
        assert old_rc is not None
        index = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
        recs = [json.loads(l) for l in rec_file.read_text(encoding="utf-8").splitlines()] \
            if rec_file.exists() else []
        return stdout_buf.getvalue(), index, recs

    def test_exit_shard_rotates_proxies_per_task(self, tmp_path, monkeypatch):
        # 2 个出口、4 条 query、串行：env 里出口列表按任务序号轮转，本任务出口排首位
        proxies = ["http://p1:18080", "http://p2:18081"]
        _, index, recs = self._run_batch(
            tmp_path, ["q1", "q2", "q3", "q4"], ["--workers", "1"], proxies, monkeypatch)
        assert index["processed"] == 4
        firsts = [r["proxy"].split(",")[0] for r in recs]
        assert firsts == ["http://p1:18080", "http://p2:18081"] * 2
        # 每条 env 都保留全部出口（首位是本任务出口）
        assert all(set(r["proxy"].split(",")) == set(proxies) for r in recs)

    def test_exit_shard_disabled_by_flag(self, tmp_path, monkeypatch):
        proxies = ["http://p1:18080", "http://p2:18081"]
        _, _, recs = self._run_batch(
            tmp_path, ["q1", "q2"], ["--workers", "1", "--no-exit-shard"], proxies, monkeypatch)
        # 关闭分片时不注入覆盖，env 保持原始顺序
        assert all(r["proxy"] == ",".join(proxies) for r in recs)

    def test_exit_delay_paces_same_exit(self, tmp_path, monkeypatch):
        # 单出口 + exit-delay 1.2s：4 个瞬时任务的相邻执行间隔 ≈1.2s。
        # 时间戳记录在子进程内，含 python 启动耗时抖动（~20ms），留容差
        _, _, recs = self._run_batch(
            tmp_path, ["q1", "q2", "q3", "q4"],
            ["--workers", "1", "--exit-delay", "1.2"], ["http://p1:18080"], monkeypatch)
        ts = [r["t"] for r in recs]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        assert all(g >= 1.05 for g in gaps), gaps

    def test_max_runtime_budget_stops_and_reports_remaining(self, tmp_path, monkeypatch):
        # max-runtime 预算截断：remaining>0 写进 index 与摘要行；ok 的落盘
        executor = tmp_path / "slow_search.py"
        executor.write_text(
            "import json, sys, time\n"
            "time.sleep(1.0)\n"
            "print(json.dumps({'results': [{'title': 'hit', 'url': 'https://x.cn'}]}))\n",
            encoding="utf-8")
        rec_file = tmp_path / "rec2.jsonl"
        qfile = tmp_path / "queries.txt"
        qfile.write_text("\n".join(f"q{i}" for i in range(1, 11)) + "\n", encoding="utf-8")
        out_dir = tmp_path / "search2"
        monkeypatch.setenv("B2B_WEB_SEARCH", str(executor))
        monkeypatch.setenv("REC_FILE", str(rec_file))
        monkeypatch.delenv("WEBSEARCH_BAIDU_PROXY", raising=False)
        sys.argv = ["batch_delegate.py", "search",
                    "--input", str(qfile), "--out-dir", str(out_dir),
                    "--delay", "0", "--workers", "1",
                    "--max-runtime", "2", "--timeout", "10",
                    "--no-exit-shard"]
        stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            mod = _load("batch_delegate")
            rc = None
            old_argv = sys.argv
            try:
                rc = mod.main()
            finally:
                sys.argv = old_argv
        assert rc == 0
        stdout = stdout_buf.getvalue()
        index = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
        assert index["processed"] >= 1
        assert index["remaining"] > 0
        assert index["total"] == 10
        assert f"remaining={index['remaining']}" in stdout
        assert index["elapsed_sec"] < 12  # 预算生效，远小于 10 任务 x 1s + 余量

    def test_budget_resume_skips_ok_items(self, tmp_path, monkeypatch):
        # 续跑：重发同一命令，已 ok 的任务被跳过（skipped 标记），只跑剩余
        executor = tmp_path / "fast_search.py"
        executor.write_text(self.FAKE_EXECUTOR, encoding="utf-8")
        rec_file = tmp_path / "rec3.jsonl"
        qfile = tmp_path / "queries.txt"
        qfile.write_text("q1\nq2\n", encoding="utf-8")
        out_dir = tmp_path / "search3"
        common = ["--input", str(qfile), "--out-dir", str(out_dir),
                  "--delay", "0", "--workers", "1", "--no-exit-shard",
                  "--exit-delay", "0"]
        for max_rt in ("0", "0"):
            monkeypatch.setenv("B2B_WEB_SEARCH", str(executor))
            monkeypatch.setenv("REC_FILE", str(rec_file))
            monkeypatch.delenv("WEBSEARCH_BAIDU_PROXY", raising=False)
            sys.argv = ["batch_delegate.py", "search"] + common + ["--max-runtime", max_rt]
            with contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                mod = _load("batch_delegate")
                old_argv = sys.argv
                try:
                    mod.main()
                finally:
                    sys.argv = old_argv
        index = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
        assert index["remaining"] == 0
        assert index["skipped"] == 2  # 第二轮全部命中已 ok 落盘 -> skipped


class TestQyPipelineDiscovery:
    """2026-12-09 一条命令全链改造：站点发现解析、自适应降速、代理出口。

    背景 trace tr_runner_2197f04b844549668ec2fcbdca837f85：LLM 在主循环盲试
    列表页 URL 编码 + 串行 curl，28 分钟仅出 19 条。发现链结构取自
    2026-12-09 qiyeku 站点实测快照（/huangye/ -> province-N -> <pid>_<iid>）。
    """

    @classmethod
    def setup_class(cls):
        sys.path.insert(0, str(SCRIPTS))
        cls.pipe = _load("qy_pipeline")
        cls.crawl = _load("qiyeku_crawl")
        cls.fresh = _load("qy_import_fresh")

    # ---- 发现阶段解析（基于 2026-12-09 实测快照样本） ----

    def test_parse_provinces(self):
        html = ('<a href="/huangye/province-409.html">上海市黄页名录大全</a>'
                '<a href="/huangye/province-128.html">广东省黄页名录大全</a>')
        entries = self.pipe.parse_provinces(html)
        assert entries == [("/huangye/province-409.html", "上海市"),
                           ("/huangye/province-128.html", "广东省")]

    def test_pick_province_bidirectional(self):
        entries = [("/huangye/province-409.html", "上海市")]
        assert self.pipe.pick_province(entries, "上海")[0] == "/huangye/province-409.html"
        # 站点名是子串（用户给「上海市」）也命中
        assert self.pipe.pick_province(entries, "上海市")[0].endswith("409.html")
        # 未命中返回候选清单
        url, cands = self.pipe.pick_province([("/u", "广东省")], "上海")
        assert url is None and "广东省" in cands

    def test_parse_industries_strips_prefix_and_count(self):
        html = ('<a href="/huangye/409_384.html">上海市房地产业黄页名录大全[9091]</a>'
                '<a href="/huangye/409_291.html">上海市建筑装饰、装修和其他建筑业黄页名录大全[14894]</a>')
        entries = self.pipe.parse_industries(html)
        assert entries[0] == ("https://www.qiyeku.cn/huangye/409_384.html", "房地产业", 9091)
        assert entries[1][1] == "建筑装饰、装修和其他建筑业"

    def test_pick_industries_keyword_and_sort(self):
        entries = [("u1", "房地产业", 9091), ("u2", "房地产业", 12000),
                   ("u3", "土木工程建筑业", 3486)]
        hits, _ = self.pipe.pick_industries(entries, "房地产")
        # 同名按公司数大者优先
        assert [h[0] for h in hits] == ["u2", "u1"]

    def test_keyword_match(self):
        assert self.pipe.keyword_match("房地产", "房地产业")
        assert self.pipe.keyword_match("上海市", "上海市")
        assert not self.pipe.keyword_match("化工", "房地产业")
        assert not self.pipe.keyword_match("", "任意")

    def test_list_page_urls_pagination(self):
        urls = self.pipe.list_page_urls("https://www.qiyeku.cn/huangye/409_384.html", 3)
        assert urls == ["https://www.qiyeku.cn/huangye/409_384.html",
                        "https://www.qiyeku.cn/huangye/409_384_2.html",
                        "https://www.qiyeku.cn/huangye/409_384_3.html"]

    # ---- AdaptiveGate 降速自适应 ----

    def test_adaptive_gate_escalation_and_recovery(self, monkeypatch):
        sleeps = []
        monkeypatch.setattr(self.crawl.time, "sleep", lambda s: sleeps.append(s))
        gate = self.crawl.AdaptiveGate(threshold=3, base_sleep=10.0, max_sleep=60.0)
        assert gate.on_fail() == 0.0  # 未达 threshold 不休眠
        assert gate.on_fail() == 0.0
        assert gate.on_fail() == 10.0   # 第 3 次连续失败触发第 1 级 10s
        gate.on_fail(); gate.on_fail()
        assert gate.on_fail() == 20.0   # 再次累计 3 连败 -> 第 2 级 20s
        # 成功逐级恢复
        for _ in range(3):
            gate.on_ok()
        assert gate._level == 0
        assert sleeps == [10.0, 20.0]

    # ---- 代理出口（建议 4 机制层：环境变量注入，脚本零改动） ----

    def test_fetch_proxy_env(self, monkeypatch):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            class R:
                returncode = 0
                stdout = "x" * 2000
            return R()

        monkeypatch.setattr(self.crawl.subprocess, "run", fake_run)
        monkeypatch.setenv("AID_SCRAPE_PROXY", "http://user:pass@proxy:7890")
        assert len(self.crawl.fetch("https://www.qiyeku.cn/huangye/")) >= 1000
        assert "-x" in captured["cmd"]
        assert captured["cmd"][captured["cmd"].index("-x") + 1] == "http://user:pass@proxy:7890"

        monkeypatch.delenv("AID_SCRAPE_PROXY", raising=False)
        self.crawl.fetch("https://www.qiyeku.cn/huangye/")
        assert "-x" not in captured["cmd"]

    # ---- qy_import_fresh 升级函数 ----

    def test_mobile_candidate_conversion(self):
        assert (self.fresh.mobile_candidate("https://www.qiyeku.cn/huangye/6704519.html")
                == "https://m.qiyeku.cn/hy6704519")
        assert self.fresh.mobile_candidate("https://www.qiyeku.cn/b2b/123.html") is None
        assert self.fresh.mobile_candidate("https://m.qiyeku.cn/hy123") is None

    def test_norm_mobile_alignment(self):
        assert self.fresh.norm_mobile("+8613911382193") == "13911382193"
        assert self.fresh.norm_mobile("") == ""


class TestProxyTunnelLog:
    """2026-12-09 反向隧道验证日志：出口 IP 对比 + 经代理结果流（qiyeku-tunnel 主题）。

    背景：151/46 反向隧道常见故障是「SSH 会话活但通道 0 字节」——TCP 可达不代表
    流量真走了隧道，只有代理出口 IP != 直连出口 IP 才算生效。
    """

    @classmethod
    def setup_class(cls):
        sys.path.insert(0, str(SCRIPTS))
        cls.crawl = _load("qiyeku_crawl")

    @pytest.fixture()
    def tlog_dir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(self.crawl, "_tlog_dir", tmp_path)
        monkeypatch.setattr(self.crawl, "_fetch_stat", {"ok": 0, "fail": 0})
        return tmp_path

    def _read_log(self, tlog_dir):
        return (tlog_dir / "qiyeku-tunnel.log").read_text(encoding="utf-8")

    def test_mask_proxy_strips_credentials(self):
        assert (self.crawl.mask_proxy("http://leadproxy:secret@192.168.48.1:18080")
                == "http://192.168.48.1:18080")
        assert self.crawl.mask_proxy("http://192.168.48.1:18081") == "http://192.168.48.1:18081"
        assert self.crawl.mask_proxy("") == ""

    def test_verify_tunnel_not_configured(self, tlog_dir, monkeypatch):
        monkeypatch.delenv("AID_SCRAPE_PROXY", raising=False)
        ok, msg = self.crawl.verify_proxy_tunnel()
        assert ok is True and "未配置" in msg

    def test_verify_tunnel_effective(self, tlog_dir, monkeypatch):
        monkeypatch.setenv("AID_SCRAPE_PROXY", "http://leadproxy:secret@172.20.0.1:18080")
        monkeypatch.setattr(self.crawl, "exit_ip",
                            lambda proxy=None, timeout=8: "1.2.3.4" if proxy else "10.0.0.1")
        ok, msg = self.crawl.verify_proxy_tunnel()
        assert ok is True and "1.2.3.4" in msg and "secret" not in msg
        assert "tunnel check OK" in self._read_log(tlog_dir)

    def test_verify_tunnel_dead_half_open(self, tlog_dir, monkeypatch):
        """「会话活但通道 0 字节」形态：代理出口 IP 查询失败。"""
        monkeypatch.setenv("AID_SCRAPE_PROXY", "http://172.20.0.1:18080")
        monkeypatch.setattr(self.crawl, "exit_ip",
                            lambda proxy=None, timeout=8: "" if proxy else "10.0.0.1")
        ok, msg = self.crawl.verify_proxy_tunnel()
        assert ok is False and "隧道断" in msg
        assert "tunnel check FAIL" in self._read_log(tlog_dir)

    def test_verify_tunnel_same_exit_as_direct(self, tlog_dir, monkeypatch):
        """代理出口与直连出口相同 = 流量没走隧道（如 socat 转发失败回落直连判定）。"""
        monkeypatch.setenv("AID_SCRAPE_PROXY", "http://172.20.0.1:18080")
        monkeypatch.setattr(self.crawl, "exit_ip", lambda proxy=None, timeout=8: "10.0.0.1")
        ok, msg = self.crawl.verify_proxy_tunnel()
        assert ok is False and "未走隧道" in msg

    def test_exit_ip_parses_and_falls_back(self, monkeypatch):
        class R:
            def __init__(self, stdout):
                self.returncode = 0
                self.stdout = stdout

        monkeypatch.setattr(self.crawl.subprocess, "run",
                            lambda *a, **k: R("203.0.113.9\n"))
        assert self.crawl.exit_ip() == "203.0.113.9"
        # 第一个 echo 服务挂 -> 回退第二个
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return R("not-an-ip" if len(calls) == 1 else "198.51.100.7")

        monkeypatch.setattr(self.crawl.subprocess, "run", fake_run)
        assert self.crawl.exit_ip() == "198.51.100.7"
        assert len(calls) == 2

    def test_fetch_proxy_failures_logged(self, tlog_dir, monkeypatch):
        class R:
            def __init__(self, rc, stdout):
                self.returncode = rc
                self.stdout = stdout

        monkeypatch.setenv("AID_SCRAPE_PROXY", "http://172.20.0.1:18080")
        monkeypatch.setattr(self.crawl.subprocess, "run",
                            lambda *a, **k: R(28, ""))  # curl 28 = timeout
        assert self.crawl.fetch("https://www.qiyeku.cn/x") == ""
        log = self._read_log(tlog_dir)
        assert "proxy fetch FAIL" in log and "rc=28" in log
        assert "secret" not in log


class TestRoleFunnel:
    """role_funnel.py 三段漏斗台账（v1.4.0，源自上游 b2b-role-contact-finder）。"""

    @pytest.fixture()
    def role_funnel(self):
        saved = {k: os.environ.pop(k) for k in ("AID_TENANT_ID", "CURRENT_TENANT_ID") if k in os.environ}
        mod = _load("role_funnel")
        yield mod
        os.environ.update(saved)

    def _run(self, rf, *argv):
        """跑 main()，返回 (stdout, exit_code)；SystemExit 捕获不外抛。"""
        out, code = [], None
        old = sys.argv
        sys.argv = ["role_funnel.py"] + list(argv)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                try:
                    rf.main()
                except SystemExit as e:
                    code = e.code
                out.append(buf.getvalue())
        finally:
            sys.argv = old
        return "\n".join(out), code

    def test_classify_role(self, role_funnel):
        cases = {
            "设计管理部总经理": "dept_head",
            "设计总监": "dept_head",
            "总建筑师": "dept_head",
            "总经理": "gm",
            "总裁": "gm",
            "法定代表人": "legal_rep",
            "董事长": "chairman",
            "副总裁": "executive",
            "高级经理": "professional",
            "主任设计师": "professional",
            "经办人": "handler",
            "人力资源总监": "functional",
            "神秘人": "other",
        }
        for title, expect in cases.items():
            assert role_funnel.classify_role(title) == expect, title

    def test_normalize_phone_cn(self, role_funnel):
        assert role_funnel.normalize_phone("13800138000")[0] == "+8613800138000"
        assert role_funnel.normalize_phone("0512-55556666")[0] == "+8651255556666"
        assert role_funnel.normalize_phone("+86 138-0013-8000")[0] == "+8613800138000"
        # 上游语义：无法识别的串原样返回，由 add-phones 的 E164 校验拦截
        bad = role_funnel.normalize_phone("not-a-phone")[0]
        assert not role_funnel.E164.match(bad)

    def test_relative_campaign_without_identity_fails(self, role_funnel):
        # SystemExit 消息走 stderr（fail-fast 补丁：复用 contact_pack.resolve_campaign_root）
        err = io.StringIO()
        old = sys.argv
        sys.argv = ["role_funnel.py", "init", "--campaign", "rf_demo_x"]
        try:
            with contextlib.redirect_stderr(err):
                with pytest.raises(SystemExit) as ei:
                    role_funnel.main()
        finally:
            sys.argv = old
        msg = str(ei.value.code)
        assert "缺少可信租户身份" in msg and "AID_TENANT_ID" in msg

    def test_lifecycle_ready(self, role_funnel, tmp_path):
        campaign = tmp_path / "rf-life"
        data = tmp_path / "_data"
        data.mkdir()
        self._run(role_funnel, "init", "--campaign", str(campaign), "--market", "CN",
                  "--target", "5", "--role-family", "design_management",
                  "--phone-type", "mobile")
        for f in ("funnel.json", "roster.csv", "persons.csv", "phones.jsonl"):
            assert (campaign / f).exists()
        seed = SKILL_DIR / "assets" / "cn-realestate-developers-seed.csv"
        self._run(role_funnel, "seed", "--campaign", str(campaign), "--file", str(seed))
        (data / "c.json").write_text(json.dumps([{
            "company": "示例置业有限公司", "group": "示例集团", "ownership": "央企",
            "scale": "全国头部", "city": "北京",
            "source": "procurement_platform", "source_url": "https://e.example.cn/x",
        }]), encoding="utf-8")
        self._run(role_funnel, "add-companies", "--campaign", str(campaign),
                  "--data", str(data / "c.json"))
        (data / "p.json").write_text(json.dumps([{
            "company": "示例置业有限公司", "name": "王喆",
            "title": "设计管理部 对外经办联系人", "role_family": "design_management",
            "org_level": "区域公司", "dept": "设计管理部", "seniority": "经办人",
            "evidence_type": "procurement_notice", "source_url": "https://e.example.cn/x",
            "quote": "经办部门：设计管理部 联系人：王喆", "confidence": "high",
        }]), encoding="utf-8")
        self._run(role_funnel, "add-persons", "--campaign", str(campaign),
                  "--data", str(data / "p.json"))
        (data / "ph.jsonl").write_text(json.dumps({
            "company": "示例置业有限公司", "name": "王喆", "value": "138-1182-4999",
            "owner_basis": "role_contact", "source": "procurement_platform",
            "source_url": "https://e.example.cn/x", "confidence": "medium",
            "evidence": "公示联系人电话",
        }) + "\n", encoding="utf-8")
        self._run(role_funnel, "add-phones", "--campaign", str(campaign),
                  "--data", str(data / "ph.jsonl"))
        build_out, _ = self._run(role_funnel, "build", "--campaign", str(campaign))
        assert "ready=1" in build_out
        assert (campaign / "contacts_ready.csv").exists()
        assert (campaign / "funnel_report.json").exists()
        val_out, val_code = self._run(role_funnel, "validate", "--campaign", str(campaign))
        assert val_code == 0 and "PASS" in val_out

    def test_conflict_and_off_target(self, role_funnel, tmp_path):
        campaign = tmp_path / "rf-conflict"
        data = tmp_path / "_data2"
        data.mkdir()
        self._run(role_funnel, "init", "--campaign", str(campaign), "--market", "CN",
                  "--target", "5", "--phone-type", "mobile")
        (data / "c.json").write_text(json.dumps([
            {"company": "冲突置业", "group": "冲突集团", "ownership": "央企", "city": "上海"},
        ]), encoding="utf-8")
        self._run(role_funnel, "add-companies", "--campaign", str(campaign),
                  "--data", str(data / "c.json"))
        (data / "p.json").write_text(json.dumps([
            {"company": "冲突置业", "name": "张三", "title": "总经理",
             "source_url": "https://a.example.cn/1", "confidence": "high"},
            {"company": "冲突置业", "name": "李四", "title": "设计管理部总经理",
             "source_url": "https://a.example.cn/2", "confidence": "high"},
            {"company": "冲突置业", "name": "王五", "title": "人力资源总监",
             "source_url": "https://a.example.cn/3", "confidence": "high"},
        ]), encoding="utf-8")
        self._run(role_funnel, "add-persons", "--campaign", str(campaign),
                  "--data", str(data / "p.json"))
        # 一号两人 -> conflict；functional 默认口径 -> off_target
        (data / "ph.jsonl").write_text("\n".join(json.dumps({
            "company": "冲突置业", "name": n, "value": "13900001111",
            "owner_basis": "person_direct", "source": "official_site",
            "source_url": "https://a.example.cn/x", "confidence": "high",
            "evidence": "官网明示",
        }) for n in ("张三", "李四")) + "\n", encoding="utf-8")
        self._run(role_funnel, "add-phones", "--campaign", str(campaign),
                  "--data", str(data / "ph.jsonl"))
        build_out, _ = self._run(role_funnel, "build", "--campaign", str(campaign))
        # 一号两人两行均 conflict 不进 ready；functional 无人号不产生行
        assert "rows=2" in build_out and "ready=0" in build_out
        import csv as _csv
        with (campaign / "contacts_ready.csv").open(encoding="utf-8-sig") as f:
            row_status = {r["name"]: r["status"] for r in _csv.DictReader(f)}
        assert row_status == {"张三": "conflict", "李四": "conflict"}
        with (campaign / "persons.csv").open(encoding="utf-8-sig") as f:
            statuses = {r["name"]: r["status"] for r in _csv.DictReader(f)}
        assert statuses["王五"] == "off_target"
        assert statuses["张三"] == "active"
        val_out, val_code = self._run(role_funnel, "validate", "--campaign", str(campaign))
        assert val_code == 0 and "PASS" in val_out  # conflict 非 ready 不构成硬错，仅覆盖率 warn
