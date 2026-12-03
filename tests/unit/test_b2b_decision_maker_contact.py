"""b2b-decision-maker-contact 技能单测。

覆盖：contact_pack.py 全链路（init -> upsert -> add-channel -> build -> validate ->
export，绝对路径模式）、campaign 相对名称身份校验、email_deobfuscate 自检、
batch_delegate contacts 字段映射、aid_scrape_executor 分类/规范化函数。
"""

import importlib.util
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
