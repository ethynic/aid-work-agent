"""Safety checks for the opt-in live Excel replay. No model or PostgreSQL listener needed."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.dev_excel_template_dialogue import REPO_ROOT, prepare_dialogue_storage


@pytest.mark.parametrize("logs_url,error", [
    ("postgresql://127.0.0.1:1/aid_test_other_logs", "TEST_DATABASE_TRACE_TARGET_MISMATCH"),
    ("postgresql://127.0.0.1:1/application_logs", "TEST_DATABASE_CONFIGURATION_INVALID"),
])
def test_direct_pytest_rejects_a_non_isolated_logs_database_before_startup(logs_url, error):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "scripts/dev_excel_template_dialogue.py",
         "-p", "no:cacheprovider", "-q", "--tb=short"],
        cwd=REPO_ROOT,
        env=dict(os.environ, DATABASE_URL="postgresql://127.0.0.1:1/aid_test_dialogue",
                 LOGS_DATABASE_URL=logs_url),
        capture_output=True,
        text=True,
        timeout=25,
    )
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert error in combined
    assert "PostgreSQL 连接池初始化" not in combined


@pytest.mark.asyncio
async def test_replay_storage_contains_template_and_legacy_skill_writes(tmp_path, monkeypatch):
    from src.core.skill_executor import SkillExecutor
    from src.core.skill_registry import SkillRegistry
    from src.core.storage import configured_storage_root
    from src.saas.services.skill_resolver import SkillResolver
    from src.services.subagent_assets import templates_dir

    run = tmp_path / "isolated-replay"
    prepare_dialogue_storage(run, monkeypatch)
    assert Path.cwd() == run
    storage = run / "storage"
    assert configured_storage_root() == storage
    assert templates_dir("tenant_excel_probe") == storage / "tenants" / "excel_probe" / "templates"
    assert SkillResolver.get_tenant_skills_dir("tenant_excel_probe") == storage / "tenants" / "excel_probe" / "skills"

    executor = SkillExecutor(SkillRegistry())
    result = await executor._execute_command(
        'python -c "import os; from pathlib import Path; p=Path(os.environ.get(\'SKILL_TMP_DIR\')) / \'excel_layout\'; p.mkdir(parents=True); (p / \'probe.txt\').write_text(\'isolated\')"',
        workdir=run,
    )
    assert result.success, result.stderr
    assert (storage / "tmp/excel_layout/probe.txt").read_text() == "isolated"
