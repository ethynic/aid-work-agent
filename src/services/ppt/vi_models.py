"""Schemas for deterministic PPT operations."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints


PptOperation = Literal["generate", "generate_vi", "analyze_template", "fill_template", "edit"]
PathReference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
HexColor = Annotated[str, StringConstraints(pattern=r"^#?[0-9a-fA-F]{6}$")]


class GenerateViRequest(BaseModel):
    operation: Literal["generate_vi"] = "generate_vi"
    slides: list[dict[str, Any]] = Field(min_length=1)
    output_name: str | None = None
    template: PathReference | None = None
    brand: HexColor | None = None
    accent: HexColor | None = None
    preview: bool = False
    embed_fonts: bool = False


class AnalyzeTemplateRequest(BaseModel):
    operation: Literal["analyze_template"] = "analyze_template"
    template: PathReference


class FillTemplatePage(BaseModel):
    mode: Literal["copy", "placeholder"] = "copy"
    template_slide_index: int | None = Field(default=None, ge=0)
    layout_index: int | None = Field(default=None, ge=0)
    replacements: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, str | list[str]] = Field(default_factory=dict)


class FillDeckSpec(BaseModel):
    slides: list[FillTemplatePage] = Field(min_length=1)
    keep_template_slides: bool = False


class FillTemplateRequest(BaseModel):
    operation: Literal["fill_template"] = "fill_template"
    template: PathReference
    deck_spec: FillDeckSpec
    output_name: str | None = None
    keep_template_slides: bool | None = None
    embed_fonts: bool = False


class EditPptRequest(BaseModel):
    operation: Literal["edit"] = "edit"
    source: PathReference
    ops: list[dict[str, Any]] = Field(min_length=1)
    output_name: str | None = None
    palette: dict[Literal["gold", "top", "bottom"], HexColor] | None = None


PptViRequest = GenerateViRequest | AnalyzeTemplateRequest | FillTemplateRequest | EditPptRequest

VI_REQUEST_MODELS = {
    "generate_vi": GenerateViRequest,
    "analyze_template": AnalyzeTemplateRequest,
    "fill_template": FillTemplateRequest,
    "edit": EditPptRequest,
}
