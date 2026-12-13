"""Word 客户模板格式参考生成单元测试

覆盖「场景二：用户上传 Word 模板 docx，按模板整体格式生成新文档」链路：
- 格式参考生成：客户模板的东亚字体传入实际 Word 正文，内建样式仍提供默认字体
- _handle_md_to_word 的 template_file：解析成功传 convert / 失败 fail loud / 不传行为不变
- md 来源守卫：file_paths 只有 .docx 时不把二进制当 md 读
- 路由 prompt 与工具描述更新
"""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

pytestmark = [pytest.mark.tools]


# =============================================================================
# 测试辅助
# =============================================================================

def _set_style_east_asia(style, font):
    """给样式设置 rPr/rFonts/eastAsia（XML 层操作）。"""
    rPr = style.element.get_or_add_rPr()
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = OxmlElement('w:rFonts')
        rPr.insert(0, rFonts)
    rFonts.set(qn('w:eastAsia'), font)


def _make_reference_docx(path, east_asia=None):
    """构造参考 docx，可选在 Normal 样式上设置 eastAsia 中文字体。"""
    doc = Document()
    if east_asia:
        _set_style_east_asia(doc.styles["Normal"], east_asia)
    doc.save(str(path))
    return path


def _run_east_asia(run):
    """读 run 级 eastAsia（未设置为 None）。"""
    rPr = run._element.rPr
    if rPr is None:
        return None
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        return None
    return rFonts.get(qn('w:eastAsia'))


def _effective_east_asia(paragraph):
    """段落首个 run 生效的 eastAsia：run 级优先，否则沿样式链（至多 3 层）追溯。"""
    if paragraph.runs:
        run_ea = _run_east_asia(paragraph.runs[0])
        if run_ea:
            return run_ea
    style = paragraph.style
    for _ in range(3):
        if style is None:
            return None
        element = getattr(style, "element", None)
        if element is not None:
            rPr = element.find(qn('w:rPr'))
            if rPr is not None:
                rFonts = rPr.find(qn('w:rFonts'))
                if rFonts is not None:
                    ea = rFonts.get(qn('w:eastAsia'))
                    if ea:
                        return ea
        style = style.base_style
    return None


def _find_paragraph(doc, text):
    """按精确文本找段落。"""
    for para in doc.paragraphs:
        if para.text.strip() == text:
            return para
    return None


# =============================================================================
# 格式参考生成
# =============================================================================

class TestConvertWithReferenceTemplate:
    """客户模板 Normal eastAsia 传导到生成文档。"""

    def test_body_run_uses_reference_cjk_font(self, tmp_path):
        """reference.docx Normal eastAsia=KaiTi → 输出正文生效字体为 KaiTi 而非 SimSun"""
        from src.tools.word.md_to_word import convert

        ref = _make_reference_docx(tmp_path / "reference.docx", east_asia="KaiTi")
        doc = convert("# 标题\n\n正文段落", template=str(ref))

        body = _find_paragraph(doc, "正文段落")
        assert body is not None
        # run 级未被写 SimSun，生效 eastAsia 来自样式继承（或 run 级 KaiTi）
        assert _run_east_asia(body.runs[0]) != "SimSun"
        assert _effective_east_asia(body) == "KaiTi"

    @pytest.mark.parametrize("name", [None, "default", "default.docx", "formal"])
    def test_default_template_keeps_sim_sun(self, name):
        """省略模板和旧命名模板都应使用内建字体。"""
        from src.tools.word.md_to_word import convert

        doc = convert("# 标题\n\n正文段落", template=name)

        body = _find_paragraph(doc, "正文段落")
        assert body is not None
        assert _effective_east_asia(body) == "SimSun"


# =============================================================================
# _handle_md_to_word 的 template_file 测试
# =============================================================================

@patch("src.tools.word.md_to_word.save_as", return_value={"file_path": "/tmp/x.docx"})
@patch("src.tools.word.md_to_word.convert_async", new_callable=AsyncMock)
class TestHandleMdToWordTemplateFile:
    """_handle_md_to_word 的 template_file 解析与传递"""

    @pytest.mark.asyncio
    async def test_template_file_resolved_and_passed(self, mock_convert, mock_save, tmp_path):
        """template_file 指向存在的 docx → 解析后作为 template 传给 convert_async"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        ref = _make_reference_docx(tmp_path / "客户模板.docx", east_asia="KaiTi")
        tool = WordProcessTool()
        mock_convert.return_value = MagicMock(name="Document")

        result = await tool._handle_md_to_word(
            PipelineContext(content="# 标题\n\n正文"),
            {"template_file": str(ref)},
        )

        assert result["success"] is True
        template_arg = mock_convert.call_args.kwargs["template"]
        assert Path(template_arg).resolve() == ref.resolve()

    @pytest.mark.asyncio
    async def test_template_file_takes_precedence_over_named_template(
        self, mock_convert, mock_save, tmp_path
    ):
        """template_file 与 template 同时出现 → template_file 优先"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        ref = _make_reference_docx(tmp_path / "客户模板.docx", east_asia="KaiTi")
        tool = WordProcessTool()
        mock_convert.return_value = MagicMock(name="Document")

        await tool._handle_md_to_word(
            PipelineContext(content="# 标题\n\n正文"),
            {"template": "formal", "template_file": str(ref)},
        )

        template_arg = mock_convert.call_args.kwargs["template"]
        assert Path(template_arg).resolve() == ref.resolve()

    @pytest.mark.asyncio
    async def test_template_file_missing_returns_error(self, mock_convert, mock_save, tmp_path):
        """template_file 指向不存在文件 → fail loud 返回格式参考模板错误"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        tool = WordProcessTool()
        ghost = tmp_path / "ghost.docx"

        result = await tool._handle_md_to_word(
            PipelineContext(content="# 标题\n\n正文"),
            {"template_file": str(ghost)},
        )

        assert result["success"] is False
        assert "格式参考模板" in result["error"]
        mock_convert.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_template_params_behavior_unchanged(self, mock_convert, mock_save):
        """不传 template_file/template → template=None（行为不变）"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        tool = WordProcessTool()
        mock_convert.return_value = MagicMock(name="Document")

        result = await tool._handle_md_to_word(
            PipelineContext(content="# 标题\n\n正文"), {}
        )

        assert result["success"] is True
        assert mock_convert.call_args.kwargs["template"] is None

    @pytest.mark.asyncio
    async def test_named_template_still_passed_through(self, mock_convert, mock_save):
        """仅传命名模板名 → 原样传给 convert（静默回退逻辑保留在 _convert_sync）"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        tool = WordProcessTool()
        mock_convert.return_value = MagicMock(name="Document")

        await tool._handle_md_to_word(
            PipelineContext(content="# 标题\n\n正文"), {"template": "nonexistent"}
        )

        assert mock_convert.call_args.kwargs["template"] == "nonexistent"


# =============================================================================
# md 来源守卫测试
# =============================================================================

class TestMdSourceGuard:
    """file_paths 中的 .docx 是格式参考，不作为 Markdown 源读取"""

    @pytest.mark.asyncio
    async def test_docx_only_file_paths_requires_context(self, tmp_path):
        """ctx 无 content、file_paths=[一个 .docx] → 返回需要提供 context 的错误"""
        from src.tools.word.word_process_tool import PipelineContext, WordProcessTool

        ref = _make_reference_docx(tmp_path / "格式参考.docx")
        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=[str(ref)])

        with patch("src.tools.word.md_to_word.convert_async", new_callable=AsyncMock) as mock_conv:
            result = await tool._handle_md_to_word(ctx, {"template_file": str(ref)})

        assert result["success"] is False
        assert "context" in result["error"]
        mock_conv.assert_not_called()


# =============================================================================
# 路由 prompt 与工具描述测试
# =============================================================================

class TestRoutingPromptAndDescription:
    """路由 prompt 新规则与工具描述更新"""

    def test_template_intent_is_routed_to_layout_inspection(self):
        from src.tools.word.word_router import ROUTING_PROMPT_PREFIX

        assert "template_file" in ROUTING_PROMPT_PREFIX
        assert '"task": "layout_inspect"' in ROUTING_PROMPT_PREFIX
        assert '"template_file":' not in ROUTING_PROMPT_PREFIX

    def test_router_accepts_inspection_as_a_standalone_operation(self):
        from src.tools.word.word_router import WordRouter

        router = WordRouter()
        assert router._parse_response('{"task": "layout_inspect"}')["task"] == "layout_inspect"
        assert router._parse_response('{"task": "layout_inspect,md_to_word"}')["task"] == ""

    def test_tool_schema_exposes_template_role_and_builtin_generation(self):
        from src.tools.word.word_process_tool import WordProcessTool

        tool = WordProcessTool().to_tool_definition()
        assert "template_file" in tool["input_schema"]["properties"]
        assert "内建样式" in tool["description"]
        assert 'layout_action="inspect", template_file=' in tool["description"]
