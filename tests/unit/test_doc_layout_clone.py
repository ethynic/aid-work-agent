"""doc-layout-clone 技能测试（workbuddy 移植）：注册发现 + prep 编排 + fill_doc 回填
端到端冒烟（动态清单行增减 + 板式指纹验收）。

脚本链路依赖 python-docx（prep/fill），本地缺失时 importorskip 跳过；
pdf2docx（PDF 样版转换）容器安装后才会执行对应用例。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

pytestmark = pytest.mark.skills

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = PROJECT_ROOT / "src" / "skills" / "doc-layout-clone-1.0.0"
SCRIPTS = SKILL_DIR / "scripts"

docx = pytest.importorskip("docx")


def _run(args, stdin=None, cwd=None):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "PROJECT_ROOT": str(PROJECT_ROOT),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "HOME": "/tmp",
    }
    return subprocess.run(
        [sys.executable] + [str(a) for a in args],
        input=stdin, cwd=str(cwd or SCRIPTS), env=env,
        capture_output=True, text=True, timeout=120,
    )


def _make_template(path: Path) -> None:
    """构造最小样版：标题段 + 落款段 + 3 行样例清单表 + 合计行。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph("服务合同")
    doc.add_paragraph("甲方：样例科技有限公司")
    doc.add_paragraph("签订日期：2026 年 1 月 1 日")
    tbl = doc.add_table(rows=5, cols=3)
    header = tbl.rows[0]
    for i, name in enumerate(("项目名称", "金额", "备注")):
        header.cells[i].text = name
    samples = [
        ("软件开发服务", "110,000", "含一年维护"),
        ("硬件采购", "50,000", ""),
        ("培训服务", "10,000", "两场"),
    ]
    for ri, row in enumerate(tbl.rows[1:4], start=1):
        for ci, val in enumerate(samples[ri - 1]):
            row.cells[ci].text = val
    total = tbl.rows[4]
    total.cells[0].text = "合计"
    total.cells[2].text = "110,000+50,000+10,000"
    doc.save(str(path))


class TestDocLayoutCloneSkillRegistry(unittest.TestCase):
    def test_skill_discovered_by_registry(self):
        from src.core.skill_registry import SkillRegistry

        registry = SkillRegistry()
        registry.load_from_directory(str(PROJECT_ROOT / "src" / "skills"))
        self.assertIn("doc-layout-clone", registry.list_skills())
        skill = registry.get("doc-layout-clone")
        self.assertIsNotNone(skill)
        # 2026-11-20 合并上游 1.4.0 -> 1.5.0（最高铁律 + 选项问答 + 来源审计）
        self.assertEqual(skill.version, "1.5.0")
        for tool in ("cp", "ask_user", "knowledge_base_search",
                     "knowledge_file_search"):
            self.assertIn(tool, skill.requires_tools)

    def test_required_scripts_exist(self):
        for name in ("prep.py", "fill_doc.py", "dump_template.py",
                     "pdf_to_docx.py", "scan_templates.py",
                     "probe.py", "make_intake.py"):
            self.assertTrue((SCRIPTS / name).is_file(), name)


class TestDocLayoutClonePrep(unittest.TestCase):
    def test_prep_catalog_and_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "tpl.docx"
            _make_template(tpl)
            work = Path(tmp) / "work"
            r = _run(["prep.py", "--work", work, "--templates", tpl,
                      "--cache-dir", Path(tmp) / "cache"])
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["selected"]["format"], "docx")
            self.assertEqual(out["layout_fidelity"], "exact-docx")
            self.assertFalse(out["analysis_cache"]["hit"])
            self.assertTrue(out["compact_dump"])
            self.assertTrue(out["anchors"])
            self.assertTrue((work / "template_dump.txt").is_file())
            # 单份样版自动选定
            self.assertFalse(out.get("needs_template_choice"))

    def test_prep_multiple_templates_needs_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "tpls"
            tdir.mkdir()
            _make_template(tdir / "a.docx")
            _make_template(tdir / "b.docx")
            r = _run(["prep.py", "--work", Path(tmp) / "work",
                      "--templates", tdir, "--cache-dir", Path(tmp) / "cache"])
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertTrue(out["needs_template_choice"])
            self.assertIsNone(out["selected"])

    def test_prep_requires_templates_arg(self):
        # 我方补丁：--templates 必传（运行时 cwd 为临时目录，无相对默认值）
        r = _run(["prep.py", "--work", "/tmp/x"])
        self.assertNotEqual(r.returncode, 0)


class TestDocLayoutCloneFill(unittest.TestCase):
    def _prep(self, tmp: Path):
        tpl = tmp / "tpl.docx"
        _make_template(tpl)
        work = tmp / "work"
        r = _run(["prep.py", "--work", work, "--templates", tpl,
                  "--cache-dir", tmp / "cache"])
        return json.loads(r.stdout)

    def test_fill_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "template": "tpl.docx",
                "analysis_note": "测试：改甲方、日期，清单行动态增减",
                "fields": [
                    {"key": "party_a", "label": "甲方", "required": True,
                     "locators": [{"kind": "literal",
                                   "text": "甲方：样例科技有限公司"}]},
                    {"key": "sign_date", "label": "签订日期", "required": True,
                     "locators": [{"kind": "regex",
                                   "pattern": r"签订日期：\d{4} 年 \d{1,2} 月 \d{1,2} 日",
                                   "value_template": "签订日期：{value}"}]},
                    {"key": "total", "label": "合计金额", "formula": "sum:amount",
                     "locators": [{"kind": "cell", "table": 0, "row": 4, "col": 2}]},
                ],
                "list_tables": [{
                    "table_index": 0, "rows_source": "items",
                    "header_rows": 1, "sample_rows": [1, 2, 3], "footer_rows": [4],
                    "columns": [
                        {"key": "name", "col": 0},
                        {"key": "amount", "col": 1, "value_template": "{value_fmt}"},
                        {"key": "note", "col": 2},
                    ],
                    "total_cells": [{"footer_index": 0, "col": 2,
                                     "formula": "sum:amount",
                                     "value_template": "{value_fmt}"}],
                }],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            answers = {
                "party_a": "甲方：测试股份有限公司",
                "sign_date": "2026 年 11 月 16 日",
                "items": [
                    {"name": "咨询实施", "amount": "30000", "note": "首期"},
                    {"name": "系统运维", "amount": "12000.5", "note": ""},
                ],
            }
            cache_dir = tmp / "cache"
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx",
                 "--report", work / "fill_report.json",
                 "--cache-dir", cache_dir,
                 "--cache-key", prep["selected"]["hash"]],
                stdin=json.dumps(answers, ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep["summary"])
            self.assertEqual(rep["missing_required"], [])
            self.assertEqual(rep["unmatched_locators"], [])
            self.assertTrue(rep["layout"]["identical"], rep["layout"])
            self.assertEqual(rep["tables"][0]["items"], 2)
            self.assertEqual(rep["tables"][0]["rows_after"], 4)  # 表头+2条+合计
            # 清单从 3 条样例减为 2 条，金额按新条目合计 42,000.5
            self.assertEqual(rep["total_cells"][0]["value"], "42,000.50")
            saved = docx.Document(work / "output.docx")
            self.assertEqual(saved.tables[0].rows[-1].cells[2].text, "42,000.50")
            # 板式指纹一致、stdin 落盘 answers.json
            self.assertTrue((work / "answers.json").is_file())
            # ok=true 自动按源样版 hash 入缓存
            cached = cache_dir / ("%s.analysis.json" % prep["selected"]["hash"])
            self.assertTrue(cached.is_file())

    def test_fill_missing_required_fails_and_not_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "fields": [{"key": "party_a", "label": "甲方", "required": True,
                            "locators": [{"kind": "literal",
                                          "text": "甲方：样例科技有限公司"}]}],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            cache_dir = tmp / "cache"
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--cache-dir", cache_dir],
                stdin="{}")
            self.assertEqual(r.returncode, 2)
            rep = json.loads(r.stdout)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["missing_required"], ["party_a"])
            self.assertIn("skipped", rep["analysis_cached"])
            self.assertFalse(list(cache_dir.glob("*.analysis.json")))

    def test_fill_default_fallback_avoids_missing(self):
        # 上游 1.2.1：required + default 字段无显式答案时用默认值兜底，不误报缺失
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "fields": [
                    {"key": "party_a", "label": "甲方", "required": True,
                     "default": "甲方：默认主体有限公司",
                     "locators": [{"kind": "literal",
                                   "text": "甲方：样例科技有限公司"}]},
                ],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--report", work / "fill_report.json"],
                stdin="{}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep["summary"])
            self.assertEqual(rep["missing_required"], [])
            self.assertEqual(rep["defaults"][0]["field"], "party_a")
            self.assertEqual(rep["verification"]["fields"]["party_a"],
                             "甲方：默认主体有限公司")

    def test_fill_deferred_by_dependency_not_missing(self):
        # 上游 1.2.0：被 depends_on 挡住的必填字段记 deferred，不算 missing_required
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "fields": [
                    {"key": "party_a", "label": "甲方", "required": True,
                     "locators": [{"kind": "literal",
                                   "text": "甲方：样例科技有限公司"}]},
                    {"key": "installment_count", "label": "分期期数",
                     "required": True,
                     "depends_on": {"key": "settle_mode", "equals": "分期付款"},
                     "locators": [{"kind": "literal",
                                   "text": "签订日期：2026 年 1 月 1 日"}]},
                ],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--report", work / "fill_report.json"],
                stdin=json.dumps({"party_a": "甲方：测试股份有限公司",
                                  "settle_mode": "一次性付款"},
                                 ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep["summary"])
            self.assertEqual(rep["missing_required"], [])
            self.assertEqual(len(rep["deferred"]), 1)
            self.assertEqual(rep["deferred"][0]["field"], "installment_count")
            self.assertEqual(
                rep["verification"]["checks"]["deferred_by_dependency"], 1)

    def test_fill_sample_residue_and_source_audit(self):
        # 上游 1.4.0/1.4.3：样例残留扫描（只提示不阻断）+ 来源审计（按 _meta.sources）
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            tpl = tmp / "tpl.docx"
            from docx import Document
            doc = Document()
            doc.add_paragraph("服务合同")
            doc.add_paragraph("甲方：样例科技有限公司")
            doc.add_paragraph("本合同总价款 100,000 元，工期 6 个月")
            doc.save(str(tpl))
            work = tmp / "work"
            r = _run(["prep.py", "--work", work, "--templates", tpl,
                      "--cache-dir", tmp / "cache"])
            prep = json.loads(r.stdout)
            analysis = {
                "fields": [{"key": "party_a", "label": "甲方", "required": True,
                            "locators": [{"kind": "literal",
                                          "text": "甲方：样例科技有限公司"}]}],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            # party_a 已声明来源；"100,000 元"/"6 个月" 未纳入 locators -> 应被残留扫描捕获
            answers = {"party_a": "甲方：测试股份有限公司",
                       "_meta": {"sources": {"party_a": "用户指令"},
                                 "gaps": []}}
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--report", work / "fill_report.json"],
                stdin=json.dumps(answers, ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            # 只提示不阻断：ok 仍为 true
            self.assertTrue(rep["ok"], rep["summary"])
            frags = {item["fragment"] for item in rep["sample_residue"]}
            self.assertIn("100,000 元", frags)
            self.assertIn("6 个月", frags)
            self.assertEqual(rep["verification"]["checks"]["sample_residue"], 2)
            self.assertTrue(any("样版业务数值" in w for w in rep["warnings"]))
            # 来源审计：party_a 已声明 -> 无 ungrounded；gaps 空 -> 无 unfilled
            audit = rep["source_audit"]
            self.assertEqual(audit["source_declaration"], "provided")
            self.assertEqual(audit["ungrounded_fields"], [])
            self.assertEqual(audit["unfilled_gaps"], [])

    def test_fill_ungrounded_and_zero_not_empty(self):
        # 上游 1.4.1：未声明来源的字段进 ungrounded_fields（仅声明了 sources 才审计）
        # 上游 1.4.2：合法的 0/False 不再被当空值（不被 default 覆盖、不误报缺失）
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "fields": [
                    {"key": "party_a", "label": "甲方", "required": True,
                     "locators": [{"kind": "literal",
                                   "text": "甲方：样例科技有限公司"}]},
                    {"key": "discount", "label": "折扣率", "default": "95%",
                     "locators": [{"kind": "literal",
                                   "text": "签订日期：2026 年 1 月 1 日"}]},
                ],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            # discount=0 有真实含义，必须保留用户值；sources 未声明 discount
            answers = {"party_a": "甲方：测试股份有限公司", "discount": 0,
                       "_meta": {"sources": {"party_a": "用户指令"}}}
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--report", work / "fill_report.json"],
                stdin=json.dumps(answers, ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep["summary"])
            # 0 不被 default 覆盖（报告里值统一为字符串形态）
            self.assertEqual(rep["verification"]["fields"]["discount"], "0")
            self.assertEqual(rep["defaults"], [])
            # 声明了 sources 才做差集审计：discount 无来源声明 -> ungrounded
            audit = rep["source_audit"]
            self.assertEqual(audit["source_declaration"], "provided")
            self.assertEqual(audit["ungrounded_fields"], ["discount"])

    def test_fill_source_declaration_absent_warns_only(self):
        # 上游 1.4.1：未提供 _meta.sources 时只给单条提示，不把所有字段误标无来源
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prep = self._prep(tmp)
            work = Path(prep["work"])
            analysis = {
                "fields": [{"key": "party_a", "label": "甲方", "required": True,
                            "locators": [{"kind": "literal",
                                          "text": "甲方：样例科技有限公司"}]}],
            }
            (work / "analysis.json").write_text(
                json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
            r = _run(
                ["fill_doc.py", prep["working_template"], work / "analysis.json",
                 "-", work / "output.docx", "--report", work / "fill_report.json"],
                stdin=json.dumps({"party_a": "甲方：测试股份有限公司"},
                                 ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep["summary"])
            self.assertEqual(rep["source_audit"]["source_declaration"], "absent")
            self.assertEqual(rep["source_audit"]["ungrounded_fields"], [])
            self.assertTrue(any("_meta.sources" in w for w in rep["warnings"]))


class TestDocLayoutCloneProbe(unittest.TestCase):
    """probe.py 分轮编排：依赖判定 / 自动解决字段 / ready_to_fill / 答案合并。"""

    ANALYSIS = {
        "fields": [
            {"key": "settle_mode", "label": "结算方式", "required": True},
            {"key": "installment_count", "label": "分期期数", "required": True,
             "phase": 2, "depends_on": {"key": "settle_mode", "equals": "分期付款"}},
            {"key": "sign_date", "label": "签订日期", "required": True,
             "default": "2026 年 12 月 31 日"},
            {"key": "total", "label": "合计", "formula": "sum:amount"},
        ],
        "list_tables": [],
    }

    def test_round1_only_unlocked_and_auto_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            apath = Path(tmp) / "analysis.json"
            apath.write_text(json.dumps(self.ANALYSIS, ensure_ascii=False),
                             encoding="utf-8")
            r = _run(["probe.py", apath, "--json-only"])
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            self.assertFalse(plan["ready_to_fill"])
            # 第 1 轮只问 settle_mode；分期期数被挡、日期/合计自动解决
            self.assertEqual([f["key"] for f in plan["open_fields"]],
                             ["settle_mode"])
            self.assertEqual([f["key"] for f in plan["blocked_fields"]],
                             ["installment_count"])
            self.assertEqual({f["key"] for f in plan["auto_resolved"]},
                             {"sign_date", "total"})

    def test_round2_unlocks_after_answer_and_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            apath = tmp / "analysis.json"
            apath.write_text(json.dumps(self.ANALYSIS, ensure_ascii=False),
                             encoding="utf-8")
            new = tmp / "new.json"
            new.write_text(json.dumps({"settle_mode": "分期付款"},
                                      ensure_ascii=False), encoding="utf-8")
            answers = tmp / "answers.json"
            r = _run(["probe.py", apath, "--round", "2", "--merge", new,
                      "--merge-out", answers, "--json-only"])
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            # 依赖解锁后分期期数进入待问（尚未 ready），需再答一轮
            self.assertFalse(plan["ready_to_fill"])
            self.assertEqual([f["key"] for f in plan["open_fields"]],
                             ["installment_count"])
            # 合并留痕：_meta.rounds 记录本轮答案键
            merged = json.loads(answers.read_text(encoding="utf-8"))
            self.assertEqual(merged["settle_mode"], "分期付款")
            self.assertEqual(merged["_meta"]["rounds"][0]["answered_keys"],
                             ["settle_mode"])

            # 第 3 轮补上期数答案 -> ready_to_fill
            new3 = tmp / "new3.json"
            new3.write_text(json.dumps({"installment_count": "6"},
                                       ensure_ascii=False), encoding="utf-8")
            r = _run(["probe.py", apath, answers, "--round", "3",
                      "--merge", new3, "--merge-out", answers, "--json-only"])
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            self.assertTrue(plan["ready_to_fill"], plan["counts"])
            self.assertEqual(plan["counts"]["open"], 0)

    def test_dependency_unsatisfied_blocked_but_ready(self):
        # settle_mode 答了"一次性付款"：分期期数被挡（blocked）本轮不问，
        # 也不阻塞 ready_to_fill（与 fill_doc 的 deferred 语义一致）
        with tempfile.TemporaryDirectory() as tmp:
            apath = Path(tmp) / "analysis.json"
            apath.write_text(json.dumps(self.ANALYSIS, ensure_ascii=False),
                             encoding="utf-8")
            r = _run(["probe.py", apath, "-", "--round", "2", "--json-only"],
                     stdin=json.dumps({"settle_mode": "一次性付款"},
                                      ensure_ascii=False))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            self.assertTrue(plan["ready_to_fill"], plan["counts"])
            self.assertEqual(plan["counts"]["blocked"], 1)
            self.assertEqual(plan["counts"]["open"], 0)


class TestDocLayoutCloneIntake(unittest.TestCase):
    """make_intake.py 信息采集表：生成（示例值黄色高亮）+ 回收（不依赖高亮）。"""

    FIELDS = {
        "title": "测试信息采集表",
        "note": "黄色高亮=示例数据，请替换为真实值。",
        "groups": [
            {"name": "一、主体信息", "fields": [
                {"key": "company_name", "label": "公司全称", "sample": "样例科技",
                 "hint": "营业执照全称", "required": True},
                {"key": "revenue", "label": "营业收入（万元）", "sample": ""},
            ]},
        ],
    }

    def test_build_and_extract_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fpath = tmp / "fields.json"
            fpath.write_text(json.dumps(self.FIELDS, ensure_ascii=False),
                             encoding="utf-8")
            out = tmp / "信息采集表.docx"
            r = _run(["make_intake.py", fpath, out])
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertEqual(res["groups"], 1)
            self.assertEqual(res["fields"], 2)
            self.assertEqual(res["highlight"], "yellow=示例数据")
            self.assertTrue(out.is_file())

            # 回收：填写第 3 列（不保留高亮），读回 key -> value
            from docx import Document
            doc = Document(str(out))
            tbl = doc.tables[0]
            tbl.rows[1].cells[2].text = "测试股份有限公司"
            tbl.rows[2].cells[2].text = "4500"
            filled = tmp / "filled.docx"
            doc.save(str(filled))
            values_out = tmp / "intake_values.json"
            r = _run(["make_intake.py", "--extract", filled, fpath,
                      "--out", values_out])
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertEqual(res["count"], 2)
            self.assertEqual(res["values"]["company_name"], "测试股份有限公司")
            self.assertEqual(res["values"]["revenue"], "4500")
            self.assertTrue(values_out.is_file())


class TestDocLayoutCloneIntakeV15(unittest.TestCase):
    """上游 1.4.0/1.4.3：value 预填（来源已填不高亮）、source 标注、
    --extract 缺口标记（unfilled/empty/gap_count）与 --out 结构化落盘（values + _gaps）。"""

    FIELDS = {
        "title": "测试信息采集表",
        "note": "黄色高亮=模板示例值，仅示意结构，必须替换。",
        "groups": [
            {"name": "一、主体信息", "fields": [
                # 来源已填：写入 value、不高亮、说明列拼来源
                {"key": "revenue", "label": "营业收入（万元）", "value": "4500",
                 "source": "用户上传的财报.pdf", "sample": "4,500"},
                # 模板示例值：高亮，需用户替换
                {"key": "company_name", "label": "公司全称", "sample": "样例科技",
                 "required": True},
                # 无 sample 无 value：留白待填
                {"key": "remark", "label": "备注", "sample": ""},
            ]},
        ],
    }

    def test_value_prefill_no_highlight_and_gap_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fpath = tmp / "fields.json"
            fpath.write_text(json.dumps(self.FIELDS, ensure_ascii=False),
                             encoding="utf-8")
            out = tmp / "信息采集表.docx"
            r = _run(["make_intake.py", fpath, out])
            self.assertEqual(r.returncode, 0, r.stderr)

            from docx import Document
            doc = Document(str(out))
            tbl = doc.tables[0]
            # 行序与 fields 一致：revenue / company_name / remark
            rev_cell = tbl.rows[1].cells[2]
            self.assertEqual(rev_cell.text, "4500")
            # value 预填不高亮
            self.assertFalse(rev_cell._tc.xpath('.//w:highlight'))
            # 说明列带来源标注
            self.assertIn("内容来源：用户上传的财报.pdf", tbl.rows[1].cells[3].text)
            # sample 仍黄色高亮
            self.assertTrue(
                tbl.rows[2].cells[2]._tc.xpath('.//w:highlight'))
            doc.save(str(out))

            # 回收：只替换 company_name；revenue 保持预填值；remark 留空
            doc = Document(str(out))
            tbl = doc.tables[0]
            tbl.rows[2].cells[2].text = "测试股份有限公司"
            filled = tmp / "filled.docx"
            doc.save(str(filled))

            values_out = tmp / "intake_values.json"
            r = _run(["make_intake.py", "--extract", filled, fpath,
                      "--out", values_out])
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertEqual(res["values"]["revenue"], "4500")
            self.assertEqual(res["values"]["company_name"], "测试股份有限公司")
            # 缺口标记：remark 留空 -> empty；无未替换示例 -> unfilled 空
            self.assertEqual(res["empty"], ["remark"])
            self.assertEqual(res["unfilled"], [])
            self.assertEqual(res["gap_count"], 1)
            # --out 落盘为结构化对象（values + _gaps），不再裸 values
            payload = json.loads(values_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["values"]["company_name"],
                             "测试股份有限公司")
            self.assertEqual(payload["_gaps"]["empty"], ["remark"])
            self.assertEqual(payload["_gaps"]["unfilled"], [])
            self.assertEqual(payload["_gaps"]["gap_count"], 1)

    def test_unfilled_sample_marked_as_gap(self):
        # 用户没替换高亮示例 -> 该 key 进 unfilled，防止示例值被当真实内容回填
        fields = json.loads(json.dumps(self.FIELDS, ensure_ascii=False))
        fields["groups"][0]["fields"][1]["required"] = False
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fpath = tmp / "fields.json"
            fpath.write_text(json.dumps(fields, ensure_ascii=False),
                             encoding="utf-8")
            out = tmp / "信息采集表.docx"
            r = _run(["make_intake.py", fpath, out])
            self.assertEqual(r.returncode, 0, r.stderr)
            values_out = tmp / "intake_values.json"
            # 不做任何填写，直接回收
            r = _run(["make_intake.py", "--extract", out, fpath,
                      "--out", values_out])
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertIn("company_name", res["unfilled"])
            self.assertEqual(res["gap_count"], 2)  # company_name + remark


def test_docx_scripts_use_service_from_an_isolated_work_directory(tmp_path):
    doc = docx.Document()
    doc.add_paragraph("Project:").add_run("\tOLD CLIENT")
    source = tmp_path / "source.docx"
    doc.save(source)
    # 真实执行器的 cwd 是技能临时目录，代码根由 PROJECT_ROOT 注入。
    prep = _run([SCRIPTS / "prep.py", "--work", tmp_path / "work", "--templates", source], cwd=tmp_path)
    assert prep.returncode == 0, prep.stderr
    prepared = json.loads(prep.stdout)
    assert len(prepared["template_sha256"]) == 64
    assert prepared["compact_dump"] == ["P000|Project:\tOLD CLIENT"]
    analysis = tmp_path / "analysis.json"
    analysis.write_text(json.dumps({
        "template_sha256": prepared["template_sha256"],
        "fields": [{"key": "project", "required": True,
                    "locators": [{"kind": "after_label", "label": "Project:"}]}],
    }), encoding="utf-8")
    output, report = tmp_path / "filled.docx", tmp_path / "report.json"
    result = _run(
        [SCRIPTS / "fill_doc.py", source, analysis, "-", output, "--report", report,
         "--cache-dir", tmp_path / "cache", "--cache-key", prepared["selected"]["hash"]],
        stdin=json.dumps({"project": "NEW CLIENT"}), cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(report.read_text(encoding="utf-8"))["layout"]["identical"]
    assert docx.Document(output).paragraphs[0].text == "Project:\tNEW CLIENT"

    # 同一 CLI 上的真实定位失败保持 JSON 诊断，成品缺席，且不切旧写入器。
    analysis.write_text(json.dumps({
        "fields": [{"key": "project", "locators": [{"kind": "literal", "text": "UNKNOWN OLD VALUE"}]}],
    }), encoding="utf-8")
    bad_output = tmp_path / "invalid.docx"
    failed = _run([SCRIPTS / "fill_doc.py", source, analysis, "-", bad_output,
                   "--cache-dir", tmp_path / "cache"], stdin=json.dumps({"project": "NEW"}), cwd=tmp_path)
    assert failed.returncode == 2
    assert json.loads(failed.stdout)["errors"][0]["code"] == "unmatched_locators"
    assert not bad_output.exists()


def test_pdf_origin_marker_keeps_the_legacy_docx_fill_adapter(tmp_path):
    converted = tmp_path / "_converted"
    converted.mkdir()
    source = converted / "sample.docx"
    doc = docx.Document()
    doc.add_paragraph("Project:").add_run("\tOLD CLIENT")
    doc.save(source)
    source.with_suffix(".docx.hash").write_text("pdf-source-hash", encoding="utf-8")
    analysis, output = tmp_path / "analysis.json", tmp_path / "filled.docx"
    analysis.write_text(json.dumps({
        "fields": [{"key": "project", "locators": [{"kind": "after_label", "label": "Project:"}]}],
    }), encoding="utf-8")
    result = _run([SCRIPTS / "fill_doc.py", source, analysis, "-", output, "--cache-dir", tmp_path / "cache"],
                  stdin=json.dumps({"project": "NEW CLIENT"}), cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["sentinels_resolved"] == 1
    assert docx.Document(output).paragraphs[0].text == "Project:NEW CLIENT"


def test_docx_legacy_table_alias_keeps_row_formulas_and_footer_without_explicit_sample_rows(tmp_path):
    source, analysis, output = (tmp_path / name for name in ("sample.docx", "analysis.json", "filled.docx"))
    _make_template(source)
    analysis.write_text(json.dumps({
        "service_tables": [{
            "table_index": 0, "footer_rows": [4], "columns": [
                {"col": 0, "key": "name"},
                {"col": 1, "key": "amount", "formula": "qty * price"},
            ], "total_cells": [{"footer_index": 0, "col": 2, "formula": "sum:amount"}],
        }],
    }), encoding="utf-8")
    result = _run([SCRIPTS / "fill_doc.py", source, analysis, "-", output, "--cache-dir", tmp_path / "cache"],
                  stdin=json.dumps({"items": [{"name": "Product", "qty": 2, "price": 10}]}), cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    table = docx.Document(output).tables[0]
    assert [row.cells[0].text for row in table.rows] == ["项目名称", "Product", "合计"]
    assert table.rows[1].cells[1].text == "20"
    assert table.rows[2].cells[2].text == "20"
    assert json.loads(result.stdout)["item_computed"][0]["value"] == 20


@pytest.mark.parametrize("sample,expected_ok", [("100", True), ("999", False)])
def test_docx_footer_formula_overrides_an_earlier_cell_after_validating_its_sample(tmp_path, sample, expected_ok):
    source, analysis, output = (tmp_path / name for name in ("source.docx", "analysis.json", "filled.docx"))
    doc = docx.Document()
    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Items"
    table.cell(1, 0).text = "Sample"
    table.cell(1, 1).text = "100"
    table.cell(2, 0).text = "Total"
    table.cell(2, 1).text = "USD 100"
    doc.save(source)
    analysis.write_text(json.dumps({
        "fields": [{"key": "initial_total", "required": True, "locators": [
            {"kind": "cell", "table": 0, "row": 2, "col": 1, "sample": sample},
        ]}],
        "list_tables": [{
            "table_index": 0, "sample_rows": [1], "footer_rows": [2],
            "columns": [{"col": 0, "key": "name"}, {"col": 1, "key": "amount"}],
            "total_cells": [{"footer_index": 0, "col": 1, "formula": "sum:amount"}],
        }],
    }), encoding="utf-8")
    result = _run([SCRIPTS / "fill_doc.py", source, analysis, "-", output, "--cache-dir", tmp_path / "cache"],
                  stdin=json.dumps({"initial_total": 110, "items": [{"name": "Product", "amount": 145}]}),
                  cwd=tmp_path)
    report = json.loads(result.stdout)
    assert report["ok"] is expected_ok, report
    assert result.returncode == (0 if expected_ok else 2)
    if expected_ok:
        assert report["fields_filled"] == 1 and not report["unmatched_locators"]
        assert docx.Document(output).tables[0].cell(2, 1).text == "145"
    else:
        assert not output.exists()
        assert report["unmatched_locators"][0]["field"] == "initial_total"
        assert report["unmatched_locators"][0]["locator"]["sample"] == sample


class TestDocLayoutClonePdf(unittest.TestCase):
    def test_pdf_template_conversion(self):
        pytest.importorskip("pdf2docx")
        fitz = pytest.importorskip("fitz")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pdf = fitz.open()
            page = pdf.new_page()
            page.insert_text((72, 100), "项目结项报告", fontsize=16)
            page.insert_text((72, 140), "项目名称：样例项目", fontsize=11)
            pdf.save(str(tmp / "tpl.pdf"))
            pdf.close()
            r = _run(["prep.py", "--work", tmp / "work", "--templates",
                      tmp / "tpl.pdf", "--cache-dir", tmp / "cache"])
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["layout_fidelity"], "converted-from-pdf")
            self.assertIn("conversion", out)
            self.assertTrue(out["conversion"].get("coverage", 0) >= 0.7)


if __name__ == "__main__":
    unittest.main()
