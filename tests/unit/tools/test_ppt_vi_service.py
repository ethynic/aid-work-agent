"""Phase 2 tests through ppt_process and the renderer's observable artifacts."""

from pathlib import Path
from struct import unpack_from
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.util import Inches
import pytest


pytestmark = pytest.mark.tools


@pytest.fixture
def tool(tmp_path, monkeypatch):
    from src.tools.ppt import PptProcessTool

    monkeypatch.setattr(PptProcessTool, "_get_output_dir", lambda self: tmp_path)
    monkeypatch.setenv("PPT_QA_STRICT", "true")
    return PptProcessTool()


def _image(path):
    Image.new("RGB", (180, 140), "#16406b").save(path)
    return path


def _template(root):
    path = root / "template.pptx"
    template = Presentation()
    slide = template.slides.add_slide(template.slide_layouts[1])
    slide.shapes.title.text = "模板原始标题"
    slide.placeholders[1].text = "模板原始正文"
    logo = _image(root / "logo.png")
    slide.shapes.add_picture(str(logo), Inches(0.2), Inches(0.2), width=Inches(0.5))
    template.save(path)
    return path



def _assert_embedded_fonts(path):
    with ZipFile(path) as artifact:
        parts = [name for name in artifact.namelist() if name.endswith(".fntdata")]
        assert len(parts) == 4
        for name in parts:
            data = artifact.read(name)
            size, font_size, version = unpack_from("<III", data)
            assert size == len(data)
            assert version == 0x00020001
            assert unpack_from("<H", data, 34)[0] == 0x504C
            assert data[-font_size:][:4] in (b"OTTO", b"\x00\x01\x00\x00")
        relationships = ElementTree.fromstring(artifact.read("ppt/_rels/presentation.xml.rels"))
        font_relationships = [rel for rel in relationships if rel.attrib["Type"].endswith("/font")]
        assert len(font_relationships) == 4
        assert all(rel.tag == "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
                   for rel in font_relationships)
        assert {f"ppt/{rel.attrib['Target']}" for rel in font_relationships} == set(parts)


def _assert_valid_opacity(path):
    with ZipFile(path) as artifact:
        for name in artifact.namelist():
            if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                root = ElementTree.fromstring(artifact.read(name))
                opacity = root.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}alpha")
                assert all(0 <= int(item.attrib["val"]) <= 100000 for item in opacity)


def _texts(path):
    return [
        "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame and shape.text)
        for slide in Presentation(path).slides
    ]


@pytest.mark.asyncio
async def test_caller_can_generate_brand_deck_with_editable_content_and_previews(tmp_path, tool):
    path = _template(tmp_path)
    result = await tool.execute(
        operation="generate_vi",
        output_name="季度回款",
        template=str(path),
        brand="#14395F",
        accent="#FFB545",
        slides=[
            {"role": "cover", "title": "季度回款"},
            {"role": "stats", "title": "一季度达成预算", "stats": [
                {"num": "102%", "label": "回款达成率", "desc": "财务确认"},
            ]},
        ],
        preview=True,
        embed_fonts=True,
    )

    assert result["success"], result
    assert result["renderer"] == "pptx_vi"
    assert result["qa_summary"]["deliverable"]
    assert result["vi_summary"]["brand"] == "#14395F"
    assert result["vi_summary"]["has_logo"]
    assert result["preview_source"] == "vi_layout"
    assert len(result["preview_file_paths"]) == 2
    for path in result["preview_file_paths"]:
        with Image.open(path) as png:
            assert png.width > png.height
    assert "102%" in _texts(result["file_path"])[1]
    _assert_embedded_fonts(result["file_path"])
    _assert_valid_opacity(result["file_path"])
    assert tool._planner is None


@pytest.mark.asyncio
async def test_analysis_drives_placeholder_and_copy_fill_without_mutating_template(tmp_path, tool):
    template = _template(tmp_path)
    original = template.read_bytes()
    analysis = await tool.execute(operation="analyze_template", template=str(template))
    assert analysis["success"], analysis
    assert "file_path" not in analysis
    source = analysis["analysis"]["slides"][0]
    assert source["has_picture"]
    assert source["texts"][0]["text"] == "模板原始标题"
    layout = analysis["analysis"]["layouts"][1]
    placeholder = next(item["idx"] for item in layout["placeholders"] if item["has_text"])

    result = await tool.execute(
        operation="fill_template",
        template=str(template),
        output_name="保留原稿",
        keep_template_slides=True,
        deck_spec={"slides": [
            {"mode": "copy", "template_slide_index": source["index"],
             "replacements": {"模板原始标题": "复制页新标题"}},
            {"mode": "placeholder", "layout_index": layout["index"],
             "fields": {str(placeholder): "直接填入占位符"}},
        ]},
    )

    assert result["success"], result
    assert result["slide_count"] == 3
    assert template.read_bytes() == original
    assert _texts(result["file_path"])[:3] == [
        "模板原始标题\n模板原始正文", "复制页新标题\n模板原始正文", "直接填入占位符",
    ]
    deck = Presentation(result["file_path"])
    assert any(shape.shape_type == 13 for shape in deck.slides[1].shapes)
    assert tool._planner is None


@pytest.mark.asyncio
async def test_edit_applies_seven_operations_reports_zero_hits_and_protects_source(tmp_path, tool):
    from src.services.ppt.vi_engine.fonts import embed_fonts

    source = tmp_path / "旧回款.pptx"
    deck = Presentation()
    deck.slide_width = 12192000
    deck.slide_height = 6858000
    for title in ("原始标题", "需移动", "需替换", "需删除"):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
    deck.save(source)
    assert embed_fonts(str(source))["embedded"]
    original = source.read_bytes()
    photo = _image(tmp_path / "图.png")

    result = await tool.execute(
        operation="edit",
        source=str(source),
        output_name="旧回款",
        ops=[
            {"op": "replace_text", "find": "不存在", "replace": "误替换"},
            {"op": "replace_text", "find": "原始标题", "replace": "一季度回款"},
            {"op": "set_text", "slide": 1, "match": "一季度", "text": "核对后一季度回款"},
            {"op": "add_slide", "role": "image_grid", "after": 1, "page": {
                "title": "图表与原稿并存", "images": [str(photo), {"src": str(photo), "caption": "口径图"}],
            }},
            {"op": "replace_slide", "slide": 4, "role": "cover", "page": {"title": "替换页"}},
            {"op": "delete_slide", "slide": 5},
            {"op": "move_slide", "slide": 3, "to": 2},
            {"op": "recolor", "accent": "#E4572E"},
            {"op": "replace_slide", "slide": 100, "role": "cover", "page": {"title": "越界不能产生页"}},
        ],
    )

    assert result["success"], result
    assert result["partial"]
    assert len(result["applied"]) == 7
    assert result["operations"][0]["hits"] == 0
    assert result["operations"][0]["status"] == "no_match"
    assert result["operations"][-1]["status"] == "failed"
    assert source.read_bytes() == original
    assert Path(result["file_path"]).resolve() != source.resolve()
    _assert_embedded_fonts(result["file_path"])
    _assert_valid_opacity(result["file_path"])
    texts = _texts(result["file_path"])
    assert len(texts) == 4
    for text, key in zip(texts, ("核对后一季度回款", "需移动", "图表与原稿并存", "替换页")):
        assert key in text
    new = Presentation(result["file_path"])
    assert sum(shape.shape_type == 13 for shape in new.slides[2].shapes) == 2


@pytest.mark.asyncio
async def test_vi_checks_nested_images_and_does_not_disclose_unavailable_file(tmp_path, tool):
    foreign = _image(tmp_path.parent / f"{tmp_path.name}-outside.png")
    allowed = _image(tmp_path / "allowed.png")
    result = await tool.execute(
        operation="generate_vi",
        slides=[{"role": "image_grid", "title": "测试附件", "images": [
            str(allowed), {"src": str(foreign), "caption": "外部图片"},
        ]}],
    )
    assert not result["success"]
    assert "图片" in result["error"]
    assert str(foreign) not in str(result)
    assert not list(tmp_path.rglob("*.pptx"))


def test_auto_render_avoids_unsubstantiated_chart_and_keeps_long_source_and_units():
    from src.services.ppt.spec_builder import SlideDeckSpecBuilder

    long_point = "在结账前进行多部门交叉复核，逐笔记录合同号、汇总依据、异常成因、责任人、承诺到账日及来源凭证。"
    plan = {"title": "渠道复盘", "slides": [
        {"layout": "chart", "title": "没有数据先查口径", "points": ["明确回款口径"]},
        {"layout": "bullets", "title": "制度原文", "points": [long_point]},
        {"layout": "chart", "title": "六月回款更高", "unit": "万元", "source": "模拟台账 A",
         "chart": {"type": "line", "labels": ["五月", "六月"], "series": [
             {"name": "实收", "values": [172, 185]},
         ]}},
    ]}

    spec = SlideDeckSpecBuilder().from_planner(plan)
    assert not any(node.type == "chart" for node in spec.slides[0].nodes)
    text = "".join(node.text for slide in spec.slides for node in slide.nodes if node.type == "text")
    assert "明确回款口径" in text
    assert long_point[-10:] in text
    assert "万元" in text and "模拟台账 A" in text
    chart = next(node for node in spec.slides[-1].nodes if node.type == "chart")
    assert chart.series[0].values == [172, 185]
