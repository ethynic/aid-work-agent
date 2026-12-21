"""
SkillLoader 解析测试

测试 SKILL.md frontmatter + body 解析、AgentSkills 兼容字段、触发器解析
"""

import pytest

pytestmark = pytest.mark.skills

import importlib.util
import tempfile
import unittest
from pathlib import Path

# 直接加载 skill_loader 模块，避免触发 src.core.__init__ 中的 master_agent 单例
_spec = importlib.util.spec_from_file_location(
    "skill_loader",
    str(Path(__file__).parent.parent.parent / "src" / "core" / "skill_loader.py"),
)
_loader_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_loader_mod)
SkillLoader = _loader_mod.SkillLoader


class TestSkillLoaderStandard(unittest.TestCase):
    """标准字段解析"""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_skill_md(self, content: str, filename: str = "SKILL.md") -> Path:
        skill_dir = Path(self.temp_dir) / "test-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / filename
        skill_md.write_text(content, encoding="utf-8")
        return skill_md

    def test_parse_standard_fields(self):
        content = """---
name: test-skill
description: 测试技能
version: 2.0.0
author: tester
---
# 测试技能
这是正文。
"""
        path = self._create_skill_md(content)
        loader = SkillLoader(Path(self.temp_dir))
        skill = loader.parse_skill_md(path)

        assert skill is not None
        assert skill.name == "test-skill"
        assert skill.description == "测试技能"
        assert skill.version == "2.0.0"
        assert skill.author == "tester"
        assert skill.body.strip() == "# 测试技能\n这是正文。"

    def test_parse_agent_skills_fields(self):
        content = """---
name: pdf-processing
description: 处理PDF文件。
license: Apache-2.0
compatibility: 需要 Python 3.10+
metadata:
  author: example-org
  version: "1.0"
  custom_field: custom_value
allowed-tools: Read Bash Grep
user-invocable: false
disable-model-invocation: true
---
# PDF处理
正文内容。
"""
        path = self._create_skill_md(content)
        loader = SkillLoader(Path(self.temp_dir))
        skill = loader.parse_skill_md(path)

        assert skill is not None
        assert skill.license == "Apache-2.0"
        assert skill.compatibility == "需要 Python 3.10+"
        assert skill.metadata["author"] == "example-org"
        assert skill.metadata["version"] == "1.0"
        assert skill.metadata["custom_field"] == "custom_value"
        assert skill.allowed_tools == ["Read", "Bash", "Grep"]
        assert skill.user_invocable is False
        assert skill.disable_model_invocation is True

    def test_parse_minimal_skill(self):
        content = """---
name: minimal
description: 最小技能
---
正文。
"""
        path = self._create_skill_md(content)
        loader = SkillLoader(Path(self.temp_dir))
        skill = loader.parse_skill_md(path)

        assert skill is not None
        assert skill.license is None
        assert skill.compatibility is None
        assert skill.metadata is None
        assert skill.allowed_tools is None
        assert skill.user_invocable is True
        assert skill.disable_model_invocation is False


class TestSkillIdentityMode(unittest.TestCase):
    """SKILL.md frontmatter identity_mode 声明解析"""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_skill_md(self, content: str) -> Path:
        skill_dir = Path(self.temp_dir) / "test-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(content, encoding="utf-8")
        return skill_md

    def test_parse_visitor_self(self):
        skill_md = self._create_skill_md("""---
name: test-skill
description: 测试技能
identity_mode: visitor_self
---
# body
""")
        skill = SkillLoader(Path(self.temp_dir)).parse_skill_md(skill_md)
        self.assertEqual(skill.identity_mode, "visitor_self")

    def test_parse_assignee_proxy(self):
        skill_md = self._create_skill_md("""---
name: test-skill
description: 测试技能
identity_mode: assignee_proxy
---
# body
""")
        skill = SkillLoader(Path(self.temp_dir)).parse_skill_md(skill_md)
        self.assertEqual(skill.identity_mode, "assignee_proxy")

    def test_missing_identity_mode_is_none(self):
        skill_md = self._create_skill_md("""---
name: test-skill
description: 测试技能
---
# body
""")
        skill = SkillLoader(Path(self.temp_dir)).parse_skill_md(skill_md)
        self.assertIsNone(skill.identity_mode)

    def test_invalid_identity_mode_ignored(self):
        skill_md = self._create_skill_md("""---
name: test-skill
description: 测试技能
identity_mode: something_else
---
# body
""")
        skill = SkillLoader(Path(self.temp_dir)).parse_skill_md(skill_md)
        self.assertIsNone(skill.identity_mode)
