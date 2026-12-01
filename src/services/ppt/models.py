"""PPT 服务的请求、执行上下文与产物。"""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

if TYPE_CHECKING:
    from src.services.ppt.planner import PPTPlanner


class ImageAssetInput(BaseModel):
    """随内容嵌入的图片资产（如 analyze_data 图表 artifacts）。"""

    path: str = Field(
        ...,
        description="图片文件路径（如 analyze_data 图表 artifacts 的 download_path），须为当前租户存储内可读的 .png/.jpg/.jpeg 文件",
    )
    title: str = Field(..., description="图片标题，如「月度销售额趋势」")
    caption: str = Field(..., description="图片说明：该图展示什么数据、支撑什么结论")

    @field_validator("path", "title", "caption", mode="before")
    @classmethod
    def strip_fields(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("path", "title", "caption")
    @classmethod
    def must_not_be_blank(cls, value):
        if not value or not value.strip():
            raise ValueError("不能为空")
        return value.strip()


class PptRequest(BaseModel):
    instruction: Optional[str] = Field(
        None, description="用户目的或操作指令，如“生成PPT”或“基于模板生成”"
    )
    content: Optional[str] = Field(
        None, description="PPT 主题、Markdown 大纲、HTML 或 SlideDeckSpec JSON 正文"
    )
    content_type: Optional[
        Literal["auto", "text", "markdown", "html", "slide_deck_spec", "md", "json", "spec"]
    ] = Field(
        None, description="内容类型：auto/text/markdown/html/slide_deck_spec"
    )
    output_name: Optional[str] = Field(
        None, description="输出业务文件名，可含或不含 .pptx 扩展名"
    )
    export_mode: Optional[Literal["editable", "high_fidelity", "both"]] = Field(
        None, description="HTML 导出模式：editable/high_fidelity/both"
    )
    context: Optional[str] = Field(
        None,
        description="兼容旧调用的混合输入；新调用请优先使用 instruction + content"
    )
    file_paths: Optional[List[str]] = Field(
        None,
        description="workspace 内的附件路径列表（.pptx 模板或 .html/.htm 文件）；外部文件须先用 cp 复制到 workspace"
    )
    images: Optional[List[ImageAssetInput]] = Field(
        None,
        description="随内容嵌入的图片资产列表（如 analyze_data 图表），每项含 path/title/caption；仅主题/大纲模式支持，将以 image 页嵌入",
    )

    @field_validator(
        "instruction", "content", "content_type", "output_name", "export_mode", "context",
        mode="before",
    )
    @classmethod
    def strip_optional_strings(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("file_paths", mode="before")
    @classmethod
    def clean_file_paths(cls, value):
        if value is None:
            return None
        if not isinstance(value, list):
            return value
        paths = [
            path.strip()
            for path in value
            if isinstance(path, str) and path.strip()
        ]
        return paths or None

    @model_validator(mode="after")
    def require_content_or_file(self):
        if not self.content and not self.context and not self.file_paths:
            raise ValueError("请提供 content、context 或 file_paths")
        return self


@dataclass(frozen=True)
class PptContext:
    """调用方提供输出目录、授权图片根目录与按需创建的规划器。"""

    output_dir: Path
    image_root: Path
    planner: Callable[[], "PPTPlanner"] | None = None
    asset_roots: tuple[Path, ...] = ()
    strict_text_attachments: bool = False


@dataclass(frozen=True)
class PptArtifact:
    path: str
    role: Literal["primary", "editable", "high_fidelity", "preview"]


class PptPlanningUnavailable(RuntimeError):
    """Model planning could not complete with attributable usage."""


@dataclass(frozen=True)
class PptResult:
    success: bool
    mode: str | None = None
    error: str | None = None
    artifacts: tuple[PptArtifact, ...] = ()
    slide_count: int | None = None
    renderer: str | None = None
    qa_summary: dict[str, Any] | None = None
    alternate_qa_summary: dict[str, Any] | None = None
    warnings: list[str] | None = None
    export_mode: str | None = None
    screenshots: list[dict[str, Any]] | None = None
    image_slide_count: int | None = None
    details: dict[str, Any] | None = None
    partial: bool = False
    error_code: Literal[
        "invalid_input", "invalid_template", "invalid_text_attachment", "unavailable", "qa_failed"
    ] | None = None
