"""兼容既有 PPTGenerator 默认写入会话目录的调用。"""

from pathlib import Path

from src.services.ppt.generator import PPTGenerator as _PPTGenerator
from src.tools.ppt._legacy_context import get_ppt_output_dir


class PPTGenerator(_PPTGenerator):
    def generate(self, plan: dict, *, output_dir: Path | None = None) -> str:
        return super().generate(plan, output_dir=output_dir or self._get_output_dir())

    def _get_output_dir(self) -> Path:
        return get_ppt_output_dir()
