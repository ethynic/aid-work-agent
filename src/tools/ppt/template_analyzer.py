"""兼容既有模板分析器默认写入会话目录的调用。"""

from pathlib import Path

from src.services.ppt.template_analyzer import TemplateAnalysisError as TemplateAnalysisError
from src.services.ppt.template_analyzer import TemplateAnalyzer as _TemplateAnalyzer
from src.tools.ppt._legacy_context import get_ppt_output_dir


class TemplateAnalyzer(_TemplateAnalyzer):
    def generate_from_template(
        self,
        template_path: str | Path,
        matches: list[dict],
        plan: dict,
        artifact_dir: str | Path | None = None,
        *,
        output_dir: Path | None = None,
    ) -> str:
        return super().generate_from_template(
            template_path, matches, plan, artifact_dir,
            output_dir=output_dir or self._get_output_dir(),
        )

    def _get_output_dir(self) -> Path:
        return get_ppt_output_dir()
