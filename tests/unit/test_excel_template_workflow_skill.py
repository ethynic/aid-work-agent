from pathlib import Path

from src.core.skill_registry import SkillRegistry


def test_excel_workflow_is_discoverable_without_selecting_the_existing_skill():
    builtin = Path(__file__).resolve().parents[2] / "src" / "skills"
    light = SkillRegistry()
    light.load_from_directory(builtin, allowed=["excel-template-workflow"])
    assert light.list_skills() == ["excel-template-workflow"]
    workflow = light.get("excel-template-workflow")
    assert set(workflow.requires_tools) == {"excel_process", "cp"}
    assert not workflow.scripts
    content = light.get_content(workflow.name)
    assert "inspect_template=true" in content and "template_key" in content and "cp(source_file_path=" in content
    assert "skill_execute" not in content

    heavy = SkillRegistry()
    heavy.load_from_directory(builtin, allowed=["excel-layout-clone"])
    original = heavy.get("excel-layout-clone")
    assert original and original.scripts
    assert heavy.get("excel-template-workflow") is None
