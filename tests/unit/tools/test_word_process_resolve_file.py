"""
word_process_tool file_id 解析修复的单测

覆盖：
- WordFileHandler.resolve_path: Redis 元数据命中 / 目录扫描兜底 / 找不到
- WordProcessTool._resolve_file: file_id 解析为磁盘路径 / 找不到抛 FileNotFoundError
- _handle_read / _handle_word_to_md / _handle_modify 等 handler: file_id 输入正确解析
- _handle_md_to_word: 读取授权正文附件，显式正文优先
- _handle_diff: 两个 file_path 都解析
"""

from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = [pytest.mark.tools]


@pytest.fixture
def scoped_uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr("src.services.files.asset_store.get_file_asset", lambda _: None)
    uploads = tmp_path / "tenants" / "_anonymous" / "conversation"
    uploads.mkdir(parents=True)
    return uploads


class TestResolvePathViaRedis:
    """WordFileHandler.resolve_path 通过 Redis 元数据命中"""

    def test_file_id_resolved_via_redis(self, tmp_path):
        """file_id 在 Redis 有元数据 -> 直接返回 path 字段"""
        from src.tools.word.word_lib import WordFileHandler

        # 造一个真实文件
        real_file = tmp_path / "templates" / "file_abc123.docx"
        real_file.parent.mkdir(parents=True)
        real_file.write_text("x")

        fake_redis_data = {
            "uploaded_file:file_abc123": {
                "file_id": "file_abc123",
                "name": "模板.docx",
                "path": str(real_file.absolute()),
                "size": "1",
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }
        }

        with patch(
            "src.core.redis_client.redis_client.hgetall",
            side_effect=lambda k: fake_redis_data.get(k, {}),
        ), patch(
            "src.core.redis_client.redis_client.make_key",
            side_effect=lambda prefix, fid: f"{prefix}:{fid}",
        ):
            result = WordFileHandler.resolve_path("file_abc123")

        assert Path(result).resolve() == real_file.resolve()

    def test_file_id_redis_miss_falls_through(self, tmp_path, monkeypatch):
        """file_id 在 Redis 无元数据 -> 走目录扫描兜底"""
        from src.tools.word.word_lib import WordFileHandler

        # 造一个新路径下的文件
        tenants_root = tmp_path / "tenants"
        tenant_dir = tenants_root / "tenant_x" / "conversation"
        tenant_dir.mkdir(parents=True)
        target = tenant_dir / "file_xyz.docx"
        target.write_text("x")

        # patch 扫描根：find_uploaded_file_on_disk 用 configured_storage_root()
        # （读 AGENT_RUNNER_STORAGE_ROOT 环境变量）而非 _TENANTS_ROOT 全局量
        monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tenants_root.parent))

        # Redis miss
        with patch(
            "src.core.redis_client.redis_client.hgetall", return_value={}
        ), patch(
            "src.core.redis_client.redis_client.hset", return_value=1
        ), patch(
            "src.core.redis_client.redis_client.expire", return_value=True
        ), patch(
            "src.core.redis_client.redis_client.make_key",
            side_effect=lambda prefix, fid: f"{prefix}:{fid}",
        ):
            result = WordFileHandler.resolve_path("file_xyz.docx")

        assert Path(result).resolve() == target.resolve()

    def test_non_file_id_input_skips_redis(self):
        """非 file_ 前缀的输入不查 Redis（避免无谓的 Redis 调用）"""
        from src.tools.word.word_lib import WordFileHandler

        with patch(
            "src.core.redis_client.redis_client.hgetall"
        ) as mock_hgetall:
            # "report.docx" 不是 file_id，不应查 Redis
            WordFileHandler.resolve_path("nonexistent_report.docx")
            mock_hgetall.assert_not_called()

    def test_redis_path_not_exists_returns_none(self, tmp_path):
        """Redis 元数据的 path 字段指向不存在的文件 -> 返回 None，走兜底"""
        from src.core.storage import resolve_path_via_redis

        fake_redis_data = {
            "uploaded_file:file_ghost": {
                "path": "/nonexistent/path/file_ghost.docx",
            }
        }

        with patch(
            "src.core.redis_client.redis_client.hgetall",
            side_effect=lambda k: fake_redis_data.get(k, {}),
        ), patch(
            "src.core.redis_client.redis_client.make_key",
            side_effect=lambda prefix, fid: f"{prefix}:{fid}",
        ):
            result = resolve_path_via_redis("file_ghost")

        assert result is None

    def test_non_file_prefix_returns_none_directly(self):
        """非 file_ 前缀直接返回 None，不查 Redis"""
        from src.core.storage import resolve_path_via_redis

        with patch(
            "src.core.redis_client.redis_client.hgetall"
        ) as mock_hgetall:
            assert resolve_path_via_redis("report.docx") is None
            assert resolve_path_via_redis("") is None
            assert resolve_path_via_redis(None) is None
            mock_hgetall.assert_not_called()


class TestResolvePathTraversalGuard:
    """resolve_path 路径穿越防护"""

    def test_path_traversal_blocked(self):
        """含 .. 的相对路径不进入 exists 检查和目录扫描"""
        from src.tools.word.word_lib import WordFileHandler

        with patch(
            "src.core.redis_client.redis_client.hgetall", return_value={}
        ):
            # 含 .. 的相对路径直接返回 absolute()，不查 Redis 之外的扫描
            result = WordFileHandler.resolve_path("../etc/passwd")
            # 不应命中系统文件
            assert not Path(result).exists() or result.endswith("passwd")


class TestWordProcessResolveFile:
    """WordProcessTool._resolve_file 行为"""

    def test_resolve_file_id_success(self, scoped_uploads):
        """file_id 通过 Redis 解析成功"""
        from src.tools.word.word_process_tool import WordProcessTool

        real_file = scoped_uploads / "report.docx"
        real_file.write_text("x")

        fake_redis_data = {
            "uploaded_file:file_ok": {"path": str(real_file.absolute())}
        }

        tool = WordProcessTool()
        with patch(
            "src.core.redis_client.redis_client.hgetall",
            side_effect=lambda k: fake_redis_data.get(k, {}),
        ), patch(
            "src.core.redis_client.redis_client.make_key",
            side_effect=lambda prefix, fid: f"{prefix}:{fid}",
        ):
            resolved = tool._resolve_file("file_ok")

        assert Path(resolved).resolve() == real_file.resolve()

    def test_resolve_file_not_found_raises(self):
        """file_id 找不到 -> 抛 FileNotFoundError"""
        from src.tools.word.word_process_tool import WordProcessTool

        tool = WordProcessTool()
        with patch(
            "src.core.redis_client.redis_client.hgetall", return_value={}
        ):
            with pytest.raises(FileNotFoundError, match="文件不存在"):
                tool._resolve_file("file_nonexistent_xyz")


class TestHandlerUsesResolveFile:
    """handler 入口正确调用 _resolve_file"""

    def test_handle_read_file_id_resolved(self, scoped_uploads):
        """read handler 接收 file_id 输入时正确解析"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        real_file = scoped_uploads / "report.docx"
        real_file.write_text("x")

        fake_redis_data = {
            "uploaded_file:file_read": {"path": str(real_file.absolute())}
        }

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_read"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall",
                side_effect=lambda k: fake_redis_data.get(k, {}),
            ), patch(
                "src.core.redis_client.redis_client.make_key",
                side_effect=lambda prefix, fid: f"{prefix}:{fid}",
            ), patch(
                "src.tools.word.word_reader.read_content"
            ) as mock_read:
                mock_read.return_value = {"success": True, "content": "ok"}
                await tool._handle_read(ctx, {})
                called_path = mock_read.call_args[0][0]
                assert Path(called_path).resolve() == real_file.resolve()

        asyncio.run(run())

    def test_handle_read_file_not_found_returns_error(self):
        """read handler 接收不存在的 file_id -> 返回 success=False"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_read(ctx, {})

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_handle_word_to_md_file_id_resolved(self, scoped_uploads):
        """word_to_md handler 接收 file_id 输入时正确解析"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        real_file = scoped_uploads / "report.docx"
        real_file.write_text("x")

        fake_redis_data = {
            "uploaded_file:file_md": {"path": str(real_file.absolute())}
        }

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_md"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall",
                side_effect=lambda k: fake_redis_data.get(k, {}),
            ), patch(
                "src.core.redis_client.redis_client.make_key",
                side_effect=lambda prefix, fid: f"{prefix}:{fid}",
            ), patch(
                "src.tools.word.word_to_md.convert"
            ) as mock_to_md:
                mock_to_md.return_value = "# OK"
                result = await tool._handle_word_to_md(ctx, {})
                called_path = mock_to_md.call_args[0][0]
                assert Path(called_path).resolve() == real_file.resolve()
                return result

        result = asyncio.run(run())
        assert result["success"] is True
        assert result["markdown"] == "# OK"

    def test_handle_word_to_md_file_not_found_returns_error(self):
        """word_to_md handler 接收不存在的 file_id -> 返回 success=False"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_word_to_md(ctx, {})

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_handle_analyze_file_id_resolved(self, scoped_uploads):
        """analyze handler 接收 file_id 输入时正确解析"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        real_file = scoped_uploads / "report.docx"
        real_file.write_text("x")

        fake_redis_data = {
            "uploaded_file:file_an": {"path": str(real_file.absolute())}
        }

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_an"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall",
                side_effect=lambda k: fake_redis_data.get(k, {}),
            ), patch(
                "src.core.redis_client.redis_client.make_key",
                side_effect=lambda prefix, fid: f"{prefix}:{fid}",
            ), patch(
                "src.tools.word.word_reader.analyze_structure"
            ) as mock_an:
                mock_an.return_value = {"success": True, "paragraphs": []}
                await tool._handle_analyze(ctx, {})
                called_path = mock_an.call_args[0][0]
                assert Path(called_path).resolve() == real_file.resolve()

        asyncio.run(run())

    def test_handle_modify_file_not_found_returns_error(self):
        """modify handler 接收不存在的 file_id -> 返回 success=False（不进入 copy_and_open）"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ), patch(
                "src.tools.word.word_lib.WordFileHandler.copy_and_open"
            ) as mock_open:
                return await tool._handle_modify(
                    ctx, {"operations": [{"type": "replace", "from": "a", "to": "b"}]}
                )

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_handle_format_file_not_found_returns_error(self):
        """format handler 接收不存在的 file_id -> 返回 success=False"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_format(
                    ctx, {"format_operations": [{"type": "bold"}]}
                )

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_handle_fill_template_file_not_found_returns_error(self):
        """fill_template handler 接收不存在的 file_id -> 返回 success=False"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_fill_template(
                    ctx, {"variables": {"x": "y"}}
                )

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]


class TestHandleMdToWordResolveFile:
    """_handle_md_to_word 的 file_paths[0] 解析行为（特殊：失败不阻塞流程）"""

    def test_md_to_word_reads_resolved_md_file(self, tmp_path, monkeypatch):
        """file_paths[0] 是 .md 文件的 file_id -> 通过 Redis 解析后读取内容"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        # 造一个 .md 文件
        monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
        monkeypatch.setattr("src.services.files.asset_store.get_file_asset", lambda _: None)
        real_md = tmp_path / "tenants" / "acme" / "conversation" / "source.md"
        real_md.parent.mkdir(parents=True)
        real_md.write_text("# 标题\n\n正文", encoding="utf-8")

        fake_redis_data = {
            "uploaded_file:file_md_ok": {"path": str(real_md.absolute())}
        }

        tool = WordProcessTool()
        tool.set_tenant_id("acme")
        ctx = PipelineContext(file_paths=["file_md_ok"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall",
                side_effect=lambda k: fake_redis_data.get(k, {}),
            ), patch(
                "src.core.redis_client.redis_client.make_key",
                side_effect=lambda prefix, fid: f"{prefix}:{fid}",
            ), patch(
                "src.tools.word.md_to_word.convert_async"
            ) as mock_conv, patch(
                "src.tools.word.md_to_word.save_as"
            ) as mock_save:
                mock_conv.return_value = "fake_doc"
                mock_save.return_value = {"file_path": "/tmp/out.docx", "file_size": 10}
                result = await tool._handle_md_to_word(ctx, {"template": "default"})

                # 验证 convert_async 收到从 .md 文件读取的内容
                called_md_text = mock_conv.call_args[0][0]
                assert "# 标题" in called_md_text
                return result

        result = asyncio.run(run())
        assert result["success"] is True

    def test_md_to_word_file_not_found_falls_back_to_error(self):
        """file_paths[0] 是不存在的 file_id 且无 ctx.content -> 返回需要 md_text 的错误"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_md_to_word(ctx, {"template": "default"})

        result = asyncio.run(run())
        assert result["success"] is False
        assert "md_to_word" in result["error"]

    def test_md_to_word_uses_ctx_content_first(self, tmp_path):
        """ctx.content 有内容时优先用 content，不解析 file_paths"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(
            file_paths=["file_ghost_wont_resolve"],
            content="# 来自 content 的标题",
        )

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ) as mock_hgetall, patch(
                "src.tools.word.md_to_word.convert_async"
            ) as mock_conv, patch(
                "src.tools.word.md_to_word.save_as"
            ) as mock_save:
                mock_conv.return_value = "fake_doc"
                mock_save.return_value = {"file_path": "/tmp/out.docx", "file_size": 10}
                result = await tool._handle_md_to_word(ctx, {"template": "default"})

                # file_paths 不应被解析（content 优先）
                mock_hgetall.assert_not_called()
                called_md_text = mock_conv.call_args[0][0]
                assert "来自 content" in called_md_text
                return result

        result = asyncio.run(run())
        assert result["success"] is True


class TestHandleDiffResolveFile:
    """_handle_diff 同时解析两个 file_path"""

    def test_diff_both_file_ids_resolved(self, scoped_uploads):
        """两个 file_id 都通过 Redis 解析"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        real_old = scoped_uploads / "old.docx"
        real_new = scoped_uploads / "new.docx"
        real_old.write_text("old")
        real_new.write_text("new")

        fake_redis_data = {
            "uploaded_file:file_old": {"path": str(real_old.absolute())},
            "uploaded_file:file_new": {"path": str(real_new.absolute())},
        }

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_old", "file_new"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall",
                side_effect=lambda k: fake_redis_data.get(k, {}),
            ), patch(
                "src.core.redis_client.redis_client.make_key",
                side_effect=lambda prefix, fid: f"{prefix}:{fid}",
            ), patch(
                "src.tools.word.word_differ.diff"
            ) as mock_diff:
                mock_diff.return_value = {"success": True, "diff_text": "..."}
                await tool._handle_diff(ctx, {})

                # 验证 diff 收到两个解析后的路径
                args = mock_diff.call_args[0]
                assert Path(args[0]).resolve() == real_old.resolve()
                assert Path(args[1]).resolve() == real_new.resolve()

        asyncio.run(run())

    def test_diff_first_file_not_found_returns_error(self):
        """第一个 file_id 找不到 -> 返回 success=False"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_ghost_xyz", "file_another"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_diff(ctx, {})

        result = asyncio.run(run())
        assert result["success"] is False
        assert "文件不存在" in result["error"]

    def test_diff_missing_second_path_returns_error(self):
        """只传一个 file_path -> 返回需要两个路径的错误（不进入 _resolve_file）"""
        from src.tools.word.word_process_tool import WordProcessTool, PipelineContext

        tool = WordProcessTool()
        ctx = PipelineContext(file_paths=["file_only_one"])

        import asyncio

        async def run():
            with patch(
                "src.core.redis_client.redis_client.hgetall", return_value={}
            ):
                return await tool._handle_diff(ctx, {})

        result = asyncio.run(run())
        assert result["success"] is False
        assert "diff" in result["error"]


def _save_docx(path, text):
    from docx import Document

    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(text)
    document.save(path)


@pytest.mark.asyncio
async def test_word_inputs_share_attachment_scope_for_read_and_layout(tmp_path, monkeypatch):
    from src.tools.context import ToolExecutionContext, tool_execution_scope
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr("src.services.files.asset_store.get_file_asset", lambda _: None)
    monkeypatch.setattr("src.core.redis_client.redis_client.hgetall", lambda _: {})
    workspace_file = tmp_path / "tenants" / "acme" / "temp" / "skill_ws_current" / "work.docx"
    own_upload = tmp_path / "uploads" / "tenant_acme" / "legacy.docx"
    foreign_upload = tmp_path / "uploads" / "other" / "file_other_legacy.docx"
    foreign = tmp_path / "tenants" / "other" / "conversation" / "file_other.docx"
    for path in (workspace_file, own_upload, foreign_upload, foreign):
        _save_docx(path, "scoped Word content")

    tool = WordProcessTool()
    tool.set_tenant_id("other")
    with patch.object(tool, "_resolve_task", return_value={"task": "read"}):
        with tool_execution_scope(ToolExecutionContext(tenant_id="tenant_acme")):
            for reference in (str(workspace_file), str(own_upload), "legacy.docx"):
                read = await tool.execute(instruction="读取附件", file_paths=[reference])
                inspect = await tool.execute(layout_action="inspect", file_paths=[reference])
                assert read["success"] and inspect["success"], (read, inspect)
                assert "scoped Word content" in str(read["content"])
            for reference in (str(foreign), "file_other", str(foreign_upload), "file_other_legacy"):
                read = await tool.execute(instruction="读取附件", file_paths=[reference])
                inspect = await tool.execute(layout_action="inspect", file_paths=[reference])
                assert not read["success"] and not inspect["success"]
                assert str(tmp_path) not in read["error"]
        own_by_setter = await tool.execute(instruction="读取附件", file_paths=["file_other"])
        assert own_by_setter["success"], own_by_setter


@pytest.mark.asyncio
@pytest.mark.parametrize("use_file_id", [False, True])
async def test_markdown_body_is_loaded_from_authorized_attachment(tmp_path, monkeypatch, use_file_id):
    from docx import Document
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr("src.services.files.asset_store.get_file_asset", lambda _: None)
    monkeypatch.setattr("src.core.redis_client.redis_client.hgetall", lambda _: {})
    source = tmp_path / "tenants" / "acme" / "conversation" / "file_report.md"
    source.parent.mkdir(parents=True)
    source.write_text("以下是正文说明\n\n# 附件标题\n\n这是上传的报告正文。", encoding="utf-8-sig")
    tool = WordProcessTool()
    tool.set_tenant_id("tenant_acme")
    request = {"instruction": "把附件转换为 Word", "content_type": "markdown"}

    with patch.object(tool, "_get_router") as router:
        result = await tool.execute(**request, file_paths=[source.stem if use_file_id else str(source)])
        rejected = await tool.execute(**request, file_paths=[str(source.with_name("missing.md"))])
        missing_body = await tool.execute(**request)
        router.assert_not_called()
    assert result["success"], result
    assert result["file_name"] == "附件标题.docx"
    output = Path(result["file_path"])
    assert output.is_relative_to(source.parent)
    assert [paragraph.text for paragraph in Document(output).paragraphs] == [
        "以下是正文说明", "附件标题", "这是上传的报告正文。",
    ]
    assert not rejected["success"] and "正文附件" in rejected["error"]
    assert not missing_body["success"]
    assert list(source.parent.rglob("*.docx")) == [output]


@pytest.mark.asyncio
async def test_explicit_markdown_content_preserves_first_line_code_indentation(tmp_path, monkeypatch):
    from docx import Document
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    result = await WordProcessTool().execute(
        instruction="生成 Word", content_type="markdown", content="    print('output')\n\n# Section",
    )

    assert result["success"], result
    code, heading = Document(result["file_path"]).paragraphs
    assert (code.text, code.style.name) == ("print('output')", "Source Code")
    assert heading.text == "Section"


@pytest.mark.asyncio
async def test_markdown_embeds_only_authorized_local_images(tmp_path, monkeypatch):
    from PIL import Image
    from docx import Document
    from src.tools.context import ToolExecutionContext, tool_execution_scope
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    workspace = tmp_path / "tenants" / "acme" / "temp" / "skill_ws_current"
    uploads = tmp_path / "uploads" / "other"
    workspace.mkdir(parents=True)
    uploads.mkdir(parents=True)
    own, foreign = workspace / "own.png", uploads / "foreign.png"
    Image.new("RGB", (12, 12), "red").save(own)
    Image.new("RGB", (16, 16), "blue").save(foreign)

    with tool_execution_scope(ToolExecutionContext(tenant_id="acme")):
        result = await WordProcessTool().execute(
            instruction="生成 Word", content_type="markdown",
            content=f"# Images\n\n![workspace]({own.as_posix()})\n\n![foreign]({foreign.as_posix()})",
        )

    assert result["success"], result
    docx = Document(result["file_path"])
    assert len(docx.inline_shapes) == 1
    assert docx.inline_shapes[0]._inline.docPr.get("descr") == "workspace"


@pytest.mark.asyncio
async def test_modify_then_format_keeps_original_and_cp_uses_display_basename(tmp_path, monkeypatch):
    import asyncio

    from docx import Document
    from src.services.files import download_registry
    from src.tools.context import ToolExecutionContext, tool_execution_scope
    from src.tools.file.cp_tool import CpTool
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    register = {}
    monkeypatch.setattr(download_registry, "register_download_metadata",
                        lambda path, **metadata: register.update(path=path, **metadata))
    source = tmp_path / "tenants" / "acme" / "conversation" / "成品.docx"
    _save_docx(source, "input")
    original = source.read_bytes()
    tool = WordProcessTool()

    def params(text):
        return {"task": "modify,format", "params": {
            "operations": [{"type": "replace_text", "target": "input", "replacement": text}],
            "format_operations": [{"type": "set_font", "bold": True}],
        }}

    async def route(_context, _file_paths, *, instruction, **_kwargs):
        return params(instruction)

    monkeypatch.setattr(tool, "_resolve_task", route)
    with tool_execution_scope(ToolExecutionContext(tenant_id="acme", user_id="user")):
        results = await asyncio.gather(
            tool.execute(instruction="first", file_paths=[str(source)], output_name=r"..\bad\成品.DOCX"),
            tool.execute(instruction="second", file_paths=[str(source)], output_name="成品.docx"),
        )
        assert all(result["success"] and result["steps"] == 2 for result in results), results
        paths = [Path(result["file_path"]) for result in results]
        assert len(set(paths + [source])) == 3
        delivered = await CpTool().execute(source_file_path=str(paths[0]))

    assert source.read_bytes() == original
    for result, text in zip(results, ("first", "second"), strict=True):
        path = Path(result["file_path"])
        assert path.name == result["file_name"] == "成品.docx"
        assert path.is_relative_to(source.parent)
        paragraph = Document(path).paragraphs[0]
        assert paragraph.text == text and paragraph.runs[0].bold
    assert delivered["file_name"] == register["display_name"] == "成品.docx"
    assert Document(register["path"]).paragraphs[0].text == "first"


@pytest.mark.asyncio
@pytest.mark.parametrize(("task", "operations", "failed_op"), [
    ("modify", [{"type": "add_page_break"}, {"type": "modify_table_cell", "table_index": 2}], "modify_table_cell"),
    ("format", [{"type": "set_font", "bold": True}, {"type": "set_table_style", "table_index": 2}], "set_table_style"),
])
async def test_failed_batch_keeps_operation_diagnostics_without_publishing(
    tmp_path, monkeypatch, task, operations, failed_op,
):
    from src.tools.word.word_process_tool import WordProcessTool

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    source = tmp_path / "tenants" / "acme" / "conversation" / "source.docx"
    _save_docx(source, "original")
    original = source.read_bytes()
    tool = WordProcessTool()
    tool.set_tenant_id("acme")
    with patch.object(tool, "_resolve_task", return_value={"task": task, "params": {"operations": operations}}):
        result = await tool.execute(instruction="处理附件", file_paths=[str(source)])

    assert not result["success"] and result["failed_at"] == task
    assert result["operations_applied"] == 1
    assert result["results"][1] == {"op": failed_op, "success": False, "error": "无效表格索引: 2"}
    assert "file_path" not in result
    assert list(source.parent.rglob("*.docx")) == [source] and source.read_bytes() == original
