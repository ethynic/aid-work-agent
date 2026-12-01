"""PPT 共享服务。"""

from .models import PptArtifact, PptContext, PptRequest, PptResult
from .service import PptService

from .vi_models import AnalyzeTemplateRequest, EditPptRequest, FillTemplateRequest, GenerateViRequest

__all__ = [
    "AnalyzeTemplateRequest", "EditPptRequest", "FillTemplateRequest", "GenerateViRequest",
    "PptArtifact", "PptContext", "PptRequest", "PptResult", "PptService",
]
