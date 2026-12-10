"""ppt-content-planner 技能测试：注册发现 + 校验脚本容量拦截 + handoff 定位逻辑。

不做端到端渲染（出片由 pptx-vi-gen 的测试覆盖）；本技能核心资产是
validate_content.py 的静默截断拦截与 handoff.py 的同级技能定位。
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = PROJECT_ROOT / "src" / "skills" / "ppt-content-planner-1.0.0"
VALIDATOR = SKILL_DIR / "scripts" / "validate_content.py"
HANDOFF = SKILL_DIR / "scripts" / "handoff.py"


def _run_validator(content: dict, tmp: Path, extra=None):
    content_path = tmp / "content.json"
    content_path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    cmd = [sys.executable, str(VALIDATOR), str(content_path)] + (extra or [])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


class TestPptContentPlannerSkill(unittest.TestCase):
    def setUp(self):
        self.tmp = PROJECT_ROOT / "storage" / "tmp" / "test_ppt_content_planner"
        self.tmp.mkdir(parents=True, exist_ok=True)

    # ---------- 注册发现 ----------

    def test_skill_discovered_by_registry(self):
        from src.core.skill_registry import SkillRegistry
        registry = SkillRegistry()
        registry.load_from_directory(str(PROJECT_ROOT / "src" / "skills"))
        self.assertIn("ppt-content-planner", registry.list_skills())
        skill = registry.get("ppt-content-planner")
        self.assertIsNotNone(skill)

    def test_subagent_definition_loads(self):
        """ppt-planner 子智能体定义可加载且白名单含两个 PPT 技能。"""
        text = (PROJECT_ROOT / "subagents" / "ppt-planner" / "SUBAGENT.md").read_text(
            encoding="utf-8"
        )
        # frontmatter 顶格闭合（loader 静默失败陷阱）
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("ppt-content-planner", text)
        self.assertIn("pptx-vi-gen", text)

    # ---------- 校验：通过路径 ----------

    VALID_CONTENT = {
        "theme": "tech_dark",
        "master": "blueprint_grid",
        "colors": {"bg": "#0B1220", "accent": "#22D3EE", "ink": "#E2E8F0"},
        "slides": [
            {"role": "cover", "title": "测试演示"},
            {"role": "bullets", "title": "要点页",
             "items": [{"h": "要点一", "d": "描述"}, {"h": "要点二", "d": "描述"}]},
            {"role": "end", "title": "谢谢观看"},
        ],
    }

    def test_valid_content_passes(self):
        proc = _run_validator(self.VALID_CONTENT, self.tmp)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_no_template_flag_enforces_visual_trio(self):
        content = {"slides": [{"role": "cover", "title": "X"}]}
        # 默认只 WARN
        proc = _run_validator(content, self.tmp)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("WARN", proc.stdout)
        # --no-template 变 ERROR
        proc = _run_validator(content, self.tmp, extra=["--no-template"])
        self.assertEqual(proc.returncode, 1)

    # ---------- 校验：静默截断拦截（核心资产） ----------

    def test_hard_capacity_overrun_is_error(self):
        content = {"slides": [
            {"role": "bullets", "variant": "cards", "title": "超限",
             "items": [{"h": f"条{i}", "d": "x"} for i in range(5)]},
        ]}
        proc = _run_validator(content, self.tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("ERROR", proc.stdout)
        self.assertIn("截断", proc.stdout)

    def test_soft_capacity_overrun_is_warning_only(self):
        content = {"slides": [
            {"role": "bullets", "variant": "stack", "title": "建议超限",
             "items": [{"h": f"条{i}", "d": "x"} for i in range(7)]},
        ]}
        proc = _run_validator(content, self.tmp)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("WARN", proc.stdout)
        self.assertNotIn("ERROR", proc.stdout)

    def test_image_grid_count_constraint(self):
        base = {"role": "image_grid", "title": "图集", "images": []}
        for variant, count, expect_fail in [
            ("grid", 5, True), ("grid", 2, False),
            ("mosaic", 2, True), ("mosaic", 3, False),
            ("film_strip", 4, True),
        ]:
            with self.subTest(variant=variant, count=count):
                page = dict(base)
                page["variant"] = variant
                page["images"] = [{"src": "a.png", "caption": "c"}] * count
                proc = _run_validator({"slides": [page]}, self.tmp)
                self.assertEqual(proc.returncode, 1 if expect_fail else 0,
                                 msg=proc.stdout)

    def test_quote_body_field_required(self):
        content = {"slides": [{"role": "quote", "title": "误用 title 作正文"}]}
        proc = _run_validator(content, self.tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("quote", proc.stdout)

    def test_invalid_role_and_variant_rejected(self):
        content = {"slides": [
            {"role": "nonexistent", "title": "X"},
            {"role": "bullets", "variant": "no_such_variant", "title": "Y",
             "items": [{"h": "a", "d": "b"}]},
        ]}
        proc = _run_validator(content, self.tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.count("ERROR"), 2)

    # ---------- handoff 定位逻辑 ----------

    def test_handoff_locates_sibling_pptx_vi_gen(self):
        sys.path.insert(0, str(HANDOFF.parent))
        try:
            import handoff  # noqa: PLC0415
            found = handoff.find_pptx_vi_gen()
        finally:
            sys.path.pop(0)
        self.assertTrue((found / "scripts" / "generate.py").is_file())
        self.assertIn("pptx-vi-gen", found.name)

    def test_handoff_rejects_missing_content(self):
        proc = subprocess.run(
            [sys.executable, str(HANDOFF), str(self.tmp / "no_such.json"),
             str(self.tmp / "out.pptx")],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not found", proc.stderr)

    def test_handoff_blocks_on_validation_failure(self):
        bad = self.tmp / "bad_content.json"
        bad.write_text(json.dumps({"slides": [{"role": "bullets", "title": "缺 items"}]}),
                       encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(HANDOFF), str(bad), str(self.tmp / "out.pptx")],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("校验未通过", proc.stderr)


if __name__ == "__main__":
    unittest.main()
