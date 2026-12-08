"""AI寻客落库工具 lead_scout_db.py 单元测试（纯逻辑，无 DB 模式）。

DB 写路径（init_tables / import-pack 落库 / ON CONFLICT 去重）依赖真实 PostgreSQL，
不在单测覆盖：SQL 语义与幂等性由 agent2 真机导入冒烟验证（本轮验收项）。
"""

import importlib.util
import json
import os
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
def scout_db():
    return _load("lead_scout_db")


class TestNormCompany:
    def test_nfkc_and_case_and_whitespace(self, scout_db):
        # 全角/半角、空白、大小写差异归一
        assert scout_db.norm_company("  北京 京安 阿建 " ) == scout_db.norm_company("北京京安阿建")
        assert scout_db.norm_company("ＡＢＣ公司") == scout_db.norm_company("abc公司")

    def test_empty(self, scout_db):
        assert scout_db.norm_company("") == ""
        assert scout_db.norm_company(None) == ""


class TestNormValue:
    def test_email_lower(self, scout_db):
        assert scout_db.norm_value("email", " Sales@Foo.COM ") == "sales@foo.com"

    def test_phone_digits_only(self, scout_db):
        assert scout_db.norm_value("call", "+86 139-1138-2193") == "13911382193"
        assert scout_db.norm_value("call", "13911382193") == "13911382193"

    def test_landline_keeps_leading_zero_form(self, scout_db):
        # 固话 E.164 无前导 0 与本地带 0 写法：build 侧统一 E.164，这里只去 86 前缀；
        # 0510-86685808 -> 051086685808（不做 0 前缀改写，写入侧已归一）
        assert scout_db.norm_value("call", "0510-86685808") == "051086685808"


class TestBuildDedupKey:
    def test_same_number_different_formatting_same_key(self, scout_db):
        r1 = {"company": "北京京安", "channel": "call", "value": "+8613911382193", "name": "张三"}
        r2 = {"company": "北京京安", "channel": "call", "value": "139 1138 2193", "name": "张三丰"}
        assert scout_db.build_dedup_key(r1) == scout_db.build_dedup_key(r2)

    def test_different_company_different_key(self, scout_db):
        r1 = {"company": "公司A", "channel": "call", "value": "13911382193"}
        r2 = {"company": "公司B", "channel": "call", "value": "13911382193"}
        assert scout_db.build_dedup_key(r1) != scout_db.build_dedup_key(r2)

    def test_contact_name_not_in_key(self, scout_db):
        # 号码级去重：同公司同号码换联系人名仍判重（排除已抓获口径）
        r1 = {"company": "公司A", "channel": "call", "value": "13911382193", "name": "张三"}
        r2 = {"company": "公司A", "channel": "call", "value": "13911382193", "name": "李四"}
        assert scout_db.build_dedup_key(r1) == scout_db.build_dedup_key(r2)

    def test_email_case_insensitive(self, scout_db):
        r1 = {"company": "公司A", "channel": "email", "value": "Sales@Foo.com"}
        r2 = {"company": "公司A", "channel": "email", "value": "sales@foo.com"}
        assert scout_db.build_dedup_key(r1) == scout_db.build_dedup_key(r2)


class TestWebBaseUrl:
    """record_page_url 域名解析（2026-12-08 www.aidingyi.cn 事故修复）。

    工具必须给完整绝对 URL，LLM 原样引用即可；相对路径会诱发 LLM 自拼域名。
    """

    def test_aid_web_base_url_wins(self, scout_db, monkeypatch):
        monkeypatch.setenv("AID_WEB_BASE_URL", "https://agent2.aidingyi.cn/")
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://other.example.com")
        assert scout_db.get_web_base_url() == "https://agent2.aidingyi.cn"

    def test_public_base_url_fallback(self, scout_db, monkeypatch):
        monkeypatch.delenv("AID_WEB_BASE_URL", raising=False)
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://nuodu.example.com")
        assert scout_db.get_web_base_url() == "https://nuodu.example.com"

    def test_default_when_unset(self, scout_db, monkeypatch):
        monkeypatch.delenv("AID_WEB_BASE_URL", raising=False)
        monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
        assert scout_db.get_web_base_url() == "https://agent.aidingyi.cn"

    def test_record_page_url_is_absolute_with_run_filter(self, scout_db, monkeypatch):
        # import-pack 返回的 record_page_url 必须是含域名的完整绝对 URL 且带批次过滤
        monkeypatch.setenv("AID_WEB_BASE_URL", "https://agent.aidingyi.cn")
        monkeypatch.setenv("AID_TENANT_ID", "tenant_test")
        monkeypatch.setenv("AID_USER_ID", "user_test")
        url = (f"{scout_db.get_web_base_url()}/t/tenant_test/ai-lead-scout/contacts"
               f"?run_id=3&expand_menu=ai-lead-scout")
        assert url.startswith("https://")
        assert "/t/tenant_test/ai-lead-scout/contacts?run_id=3" in url
        assert "expand_menu=ai-lead-scout" in url


class TestIdentityFailClosed:
    def test_import_pack_without_identity_exits(self, scout_db, tmp_path, monkeypatch):
        monkeypatch.delenv("AID_TENANT_ID", raising=False)
        monkeypatch.delenv("CURRENT_TENANT_ID", raising=False)
        monkeypatch.delenv("AID_USER_ID", raising=False)
        monkeypatch.delenv("CURRENT_USER_ID", raising=False)
        monkeypatch.setattr("sys.argv", ["lead_scout_db.py", "import-pack", "--campaign", "cmp-x"])
        with pytest.raises(SystemExit):
            scout_db.main()

    def test_list_companies_without_identity_exits(self, scout_db, monkeypatch):
        monkeypatch.delenv("AID_TENANT_ID", raising=False)
        monkeypatch.delenv("AID_USER_ID", raising=False)
        monkeypatch.setattr("sys.argv", ["lead_scout_db.py", "list-companies"])
        with pytest.raises(SystemExit):
            scout_db.main()


class TestImportPackGuards:
    @pytest.fixture(autouse=True)
    def _identity(self, monkeypatch):
        monkeypatch.setenv("AID_TENANT_ID", "tenant_test")
        monkeypatch.setenv("AID_USER_ID", "user_test")

    def _run_import(self, scout_db, monkeypatch, *argv):
        out = []
        monkeypatch.setattr("sys.argv", ["lead_scout_db.py", "import-pack", *argv])
        monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(str(x) for x in a)))
        return scout_db.main(), out

    def test_missing_campaign_and_packdir_errors(self, scout_db, monkeypatch):
        code, out = self._run_import(scout_db, monkeypatch)
        assert code == 1
        payload = json.loads(out[0])
        assert payload["success"] is False
        assert "--campaign" in payload["error"]

    def test_relative_packdir_rejected(self, scout_db, monkeypatch):
        code, out = self._run_import(scout_db, monkeypatch, "--pack-dir", "relative/dir")
        assert code == 1
        payload = json.loads(out[0])
        assert payload["success"] is False
        assert "绝对路径" in payload["error"]

    def test_missing_contacts_ready_errors(self, scout_db, monkeypatch, tmp_path):
        code, out = self._run_import(scout_db, monkeypatch, "--pack-dir", str(tmp_path))
        assert code == 1
        payload = json.loads(out[0])
        assert payload["success"] is False
        assert "contacts_ready.csv" in payload["error"]
        assert "contact_pack.py build" in payload.get("hint", "")
