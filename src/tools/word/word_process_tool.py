"""
Word 文档处理工具 — Agent 唯一入口

Agent 优先传 instruction（用户目的）+ content（待处理正文）+ file_paths（附件），
旧版 context（用户需求 + 相关内容）继续兼容。工具内部自动判断操作类型和参数，
执行 pipeline 后返回结果。
"""

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel, Field

from src.tools._spill import PREVIEW_LIMIT, spill_large_content
from src.tools.base import BaseTool


class TaskType:
    """有效操作类型常量"""
    READ = "read"
    ANALYZE = "analyze"
    WORD_TO_MD = "word_to_md"
    MD_TO_WORD = "md_to_word"
    MODIFY = "modify"
    FORMAT = "format"
    FILL_TEMPLATE = "fill_template"
    SCAN_PLACEHOLDERS = "scan_placeholders"
    LIST_TEMPLATES = "list_templates"
    DIFF = "diff"
    LAYOUT_INSPECT = "layout_inspect"

    ALL = {READ, ANALYZE, WORD_TO_MD, MD_TO_WORD, MODIFY, FORMAT,
           FILL_TEMPLATE, SCAN_PLACEHOLDERS, LIST_TEMPLATES, DIFF}


_MARKDOWN_SOURCE_SUFFIXES = {".md", ".markdown", ".txt"}


class WordProcessInput(BaseModel):
    instruction: Optional[str] = Field(
        None,
        description="用户目的描述，如生成Word、读取、修改、格式化、对比文档。"
                    "生成Word时建议只放目的，不要混入正文。"
    )
    content: Optional[str] = Field(
        None,
        description="待处理正文内容。生成Word时优先使用此字段传完整 Markdown 文本，"
                    "不要把'生成一份Word'等工具指令写入正文。"
    )
    content_type: Optional[str] = Field(
        None,
        description="content 的格式类型，可选：markdown、text、auto。默认自动识别。"
    )
    output_name: Optional[str] = Field(
        None,
        description="输出文件名，可选。生成Word时可传入业务文件名，如 安顺坝陵河3天2晚行程.docx"
    )
    context: Optional[str] = Field(
        None,
        description="兼容旧调用：用户的原始需求描述和相关内容。"
                    "如果要把对话中的内容转为Word，这里必须包含完整的 Markdown 文本；"
                    "新调用建议改用 instruction + content。"
    )
    file_paths: Optional[List[str]] = Field(
        None,
        description="附件路径或 file_id 列表。"
    )
    template_file: Optional[str] = Field(
        None, description="指定一份用于原版式复刻的 DOCX 模板路径或 file_id。"
    )
    layout_action: Optional[Literal["inspect", "fill"]] = Field(
        None, description="显式样版复刻操作，优先于自然语言分派。inspect 检查样版，fill 按定位计划回填。"
    )
    layout_plan: Optional[Dict[str, Any]] = Field(
        None, description="原样版回填计划。含 template_sha256、fields、tables、cell_updates、sample_values。"
        "仅在用户明确同意时用 preserve_placeholders 列出要保留的准确变量名。"
    )


class PipelineContext:
    """Pipeline 执行过程中的上下文，在步骤间传递"""

    def __init__(self, file_paths: Optional[List[str]] = None,
                 context: Optional[str] = None,
                 instruction: Optional[str] = None,
                 content: Optional[str] = None,
                 content_type: Optional[str] = None,
                 output_name: Optional[str] = None):
        self.file_paths: List[str] = list(file_paths) if file_paths else []
        self.original_file_paths: List[str] = list(file_paths) if file_paths else []
        self.context: Optional[str] = context
        self.instruction: Optional[str] = instruction
        self.content: Optional[str] = content
        self.content_type: Optional[str] = content_type
        self.output_name: Optional[str] = output_name
        self.read_content: Optional[str] = None
        self.results: List[Dict] = []


TOOL_DESCRIPTION = """Word 文档处理工具。已启用 doc-layout-clone 技能处理版式复刻时，遵循该技能的业务流程。

⚠️ 触发规则
以下其余 Word 处理场景必须调用本工具。
- 用户要求生成、导出、创建Word文档
- 用户要求读取、分析、修改、格式化、对比Word文件
- 用户上传了.docx文件并要求处理
由本工具创建所需的 .docx 文件。工具会自动判断并执行合适的操作。

调用要点（参数说明见各字段）：
- 生成新 Word 使用内建样式。用户指定 Word 文件作为模板或要求保持原版式并替换内容时，走样版复刻，包括占位符模板和有样例的文档。有多个附件时用 template_file 指定模板，其余附件用于补充资料。
- output_name 不传时从 Markdown 标题推断文件名
- 模板填充支持多占位符语法（{{变量}}、{变量}、【变量】、[变量]、%变量%）；variables 值可为字符串（普通替换）或数组（表格行循环填充，数组元素为对象、键为字段名）
- 填充模板前可先用扫描查看模板里有哪些占位符（scan_placeholders，只读操作）
- 直接使用本工具复刻 DOCX 时，先 inspect，再 fill，最后用 cp 交付。
  1. word_process(layout_action="inspect", template_file=样版引用)，读取锚点、表结构与 template_sha256。
     回填时优先原样复用 placeholders 中的 locator。若返回 layout_content_file，使用 read 分页回读完整检查结果。
  2. word_process(layout_action="fill", template_file=同一样版引用, layout_plan={
       "template_sha256": 检查返回值, "fields":[{"key":"project","required":true,"value":实际项目名,
         "locators":[{"kind":"literal","where":"body","paragraph_index":2,"text":锚点中的准确原文,"expected_count":1}]}]})
     回填后核对 unfilled_placeholders、possible_unfilled_placeholders、sample_residue_locations 和
     suspected_sample_locations。有 diagnostic_content_file 时用 read 分页回读。需要更正时修订计划并重填，再交付。
     整段或整格替换时可直接使用 anchors[].locator，其中包含 expected_text。
     可用 anchors[].coord 限定目标区域，其他位置参数须与该坐标一致。
     也可使用 cell（table/row/col）、paragraph（index）、after_label（label/stop）定位。
     动态表用 tables:[{table_index,sample_rows,footer_rows,rows:[[{col,value,sample}]],
     total_cells:[{footer_index,col,value,sample}]}]。行列坐标从 0 开始，sample 用于局部替换。
     值取自当前任务资料或用户确认，资料不足时继续询问。fill 成功后用 cp 交付 file_path。

📦 生成文件后必须用 cp 注册下载（重要）：
当本工具产生新的 .docx 文件时（生成/修改/格式化/填充模板，返回结果中含 file_path），
必须紧接着调用 cp 工具完成交付，用户才能在前端看到并下载：
    cp(source_file_path="<本工具返回的 file_path>", display_name="<面向用户的业务文件名>")
cp 会把文件复制到下载目录、在前端对话中展示下载卡片。
display_name 使用工具返回的 file_name 或用户指定的业务文件名。
仅读取/分析/转Markdown/对比/扫描占位符（read/analyze/word_to_md/diff/scan_placeholders）和 layout_action=inspect 无需调用 cp。"""


class WordProcessTool(BaseTool):
    name = "word_process"
    description = TOOL_DESCRIPTION
    display_name = "Word文档处理"
    category = "file"
    InputModel = WordProcessInput

    def __init__(self):
        super().__init__()
        self._router = None
        # tenant_id / user_id 注入（由 Agent 钩子调用，或通过 ContextVar 兜底）
        self._tenant_id: Optional[str] = None
        self._user_id: Optional[str] = None

    def set_tenant_id(self, tenant_id: str):
        """兼容没有工具执行上下文的旧调用。"""
        self._tenant_id = tenant_id

    def set_user_id(self, user_id: str):
        """由 Agent 注入 user_id。"""
        self._user_id = user_id

    def _get_router(self):
        if self._router is None:
            from src.tools.word.word_router import WordRouter
            self._router = WordRouter()
        return self._router

    def _file_context(self):
        from src.tools.context import ToolExecutionContext, current_tool_execution_context

        context = current_tool_execution_context()
        if context is not None:
            return context
        from src.saas.context import get_current_tenant_id, get_current_user_id

        return ToolExecutionContext(
            tenant_id=self._tenant_id or get_current_tenant_id(),
            user_id=self._user_id or get_current_user_id(),
        )

    def _resolve_file(self, file_path: str) -> str:
        """复用样版和 read 的读取范围，上传附件始终在当前租户内查找。"""
        from src.tools.context import tool_execution_scope

        try:
            with tool_execution_scope(self._file_context()):
                return str(self._resolve_source(file_path))
        except FileNotFoundError as error:
            raise FileNotFoundError("文件不存在，请检查附件路径或 file_id。") from error
        except (OSError, ValueError, RuntimeError) as error:
            raise PermissionError("文件不可访问，请使用已授权的附件或工作区文件。") from error

    @staticmethod
    def _resolve_source(reference: str) -> Path:
        from src.core.storage import configured_storage_root, resolve_scoped_uploaded_file
        from src.core.tenant_path_guard import find_foreign_tenant_owner
        from src.services.files.session_file_checkout import resolve_tenant_file_record
        from src.services.web_search.evidence import guard_research_read
        from src.tools.context import current_tool_execution_context
        from src.tools.file.read_tool import ReadTool

        context = current_tool_execution_context()
        owner = context.tenant_id or "_anonymous"
        project_root = Path(__file__).resolve().parents[3]
        project_storage = project_root / "storage"
        storage = project_storage.resolve()
        roots = tuple(dict.fromkeys((configured_storage_root(), storage)))
        source = Path(reference)
        bare_name = source.name == reference
        if bare_name and reference.startswith("file_"):
            for root in roots:
                record = resolve_tenant_file_record(reference, context.tenant_id, storage_root=root)
                if record:
                    source = Path(record["path"])
                    guard_research_read(source)
                    return source
            raise FileNotFoundError

        if not source.is_absolute() and ".." in source.parts:
            raise PermissionError
        source = project_root / source
        if source.is_relative_to(project_storage):
            source = storage / source.relative_to(project_storage)
        resolved = source.resolve()
        reader = ReadTool()
        if guard_research_read(source):
            return reader._resolve_path(str(source))

        foreign = False
        for path in (source, resolved):
            if find_foreign_tenant_owner(path, owner):
                if not reader._is_authorized_shared_knowledge(path, context):
                    raise PermissionError
                foreign = True

        for root in roots:
            if any(path.is_relative_to(root / "uploads") for path in (source, resolved)) or (
                not foreign and any(path.is_relative_to(root / "tenants") for path in (source, resolved))
            ):
                record = resolve_scoped_uploaded_file(
                    source.name, context.tenant_id, storage_root=root, metadata={"path": str(source)},
                )
                if record and Path(record["path"]) == resolved:
                    return resolved
                if not resolved.is_file():
                    raise FileNotFoundError
                raise PermissionError

        try:
            return reader._resolve_path(str(source))
        except FileNotFoundError:
            if bare_name:
                for root in roots:
                    record = resolve_scoped_uploaded_file(reference, context.tenant_id, storage_root=root)
                    if record:
                        source = Path(record["path"])
                        guard_research_read(source)
                        return source
            raise

    def _save_document(self, doc, file_name):
        from src.tools.context import tool_execution_scope
        from src.tools.word.md_to_word import save_as
        from src.tools.word.word_lib import WordFileHandler

        with tool_execution_scope(self._file_context()):
            return save_as(doc, file_name=WordFileHandler.safe_output_name(file_name) if file_name else None)

    def get_user_feedback(self, tool_args: dict):
        if tool_args.get("layout_action") == "fill":
            from src.core.verbose_feedback import LongRunningFeedback

            return LongRunningFeedback(start_message="正在按模板生成 Word 文档，可能需要一些时间，请耐心等待。")
        return None

    async def execute(self, **kwargs) -> Dict[str, Any]:
        context = kwargs.get("context")
        instruction = kwargs.get("instruction")
        content = kwargs.get("content")
        content_type = kwargs.get("content_type")
        output_name = kwargs.get("output_name")
        file_paths = kwargs.get("file_paths")
        template_file = kwargs.get("template_file")
        layout_action = kwargs.get("layout_action")
        layout_plan = kwargs.get("layout_plan")
        intent = (instruction or "").strip() or self._legacy_intent(context)
        if layout_action is not None or layout_plan is not None or template_file is not None or self._wants_layout_clone(intent):
            if layout_action is None and layout_plan is None:
                layout_action = "inspect"
            return await asyncio.to_thread(
                self._execute_docx_layout, layout_action, file_paths, template_file, layout_plan, output_name,
            )

        normalized = self._normalize_input(
            context=context,
            instruction=instruction,
            content=content,
            content_type=content_type,
            output_name=output_name,
        )

        # 内部 LLM 路由决定操作类型和参数
        route_result = await self._resolve_task(
            normalized["route_context"],
            file_paths,
            instruction=normalized["instruction"],
            content_type=normalized["content_type"],
            attachment_intent=intent,
        )
        task_str = route_result.get("task", "")
        params = route_result.get("params") or {}

        if not task_str:
            error = route_result.get("error", "无法确定操作类型")
            return {"success": False, "error": f"Word工具无法理解需求：{error}。请在 context 中详细描述需求"}

        # 解析操作列表
        operations = [op.strip() for op in task_str.split(",") if op.strip()]
        if not operations:
            return {"success": False, "error": "任务解析异常"}

        if operations == [TaskType.LAYOUT_INSPECT]:
            return await asyncio.to_thread(self._execute_docx_layout, "inspect", file_paths, None, None, output_name)

        if TaskType.MD_TO_WORD in operations:
            # Formatting references are available to explicit internal callers only.
            params = {key: value for key, value in params.items() if key not in {"template", "template_file"}}

        # 校验操作类型
        for op in operations:
            if op not in TaskType.ALL:
                return {"success": False, "error": f"内部路由返回了无效操作: {op}"}

        # 初始化 pipeline 上下文
        ctx = PipelineContext(
            file_paths=file_paths,
            context=normalized["legacy_context"],
            instruction=normalized["instruction"],
            content=normalized["content"],
            content_type=normalized["content_type"],
            output_name=normalized["output_name"],
        )

        # 按序执行
        for op in operations:
            handler = self._get_handler(op)
            if not handler:
                return {"success": False, "error": f"操作 {op} 处理器未实现"}

            try:
                step_result = await handler(ctx, params)
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}
            except Exception as e:
                logger.opt(exception=True).error(f"Word pipeline error at {op}: {e}")
                return {"success": False, "error": f"操作 {op} 执行失败: {str(e)}"}

            if not step_result.get("success", True):
                step_result["failed_at"] = op
                return step_result

            step_result["operation"] = op
            ctx.results.append(step_result)
            self._update_context(ctx, op, step_result)

        return self._merge_results(ctx)

    @staticmethod
    def _legacy_intent(context):
        if not context:
            return ""
        return re.split(r"(?m)^\s*(?:#{1,6}\s|\||```)", context, maxsplit=1)[0].strip()

    @staticmethod
    def _without_negated_intent(intent):
        return re.sub(
            r"(?:不要|无需|不必|不需要|不用|不(?=以|把|将|按|作为|当作|当做|保留|保持|复刻|克隆))"
            r"[^\n，,。；;！？!?]*", "", intent,
        )

    @classmethod
    def _wants_layout_clone(cls, intent):
        read_only = r"(?:只|仅)(?:是)?(?:想|需(?:要)?|要)?(?:参考|读取|查看)"
        intent = re.sub(rf"(^|[\n。；;！？!?])\s*(?:请|我)?\s*{read_only}[^\n。；;！？!?]*", r"\1", intent)
        intent = cls._without_negated_intent(intent)
        intent = re.sub(rf"{read_only}[^\n，,。；;！？!?]*", "", intent)
        source = r"(?:Word|\.docx?\b|上传|附件|(?:这|该|原)(?:份|个)?(?:文档|文件|样[版板]))"
        designation = (rf"(?:用|将|把|以|拿)[^\n。；！？]{{0,22}}?{source}[^\n。；！？]{{0,26}}?"
                       r"(?:作为|当作|当做|用作|为)(?:原)?(?:模板|样[版板本])")
        attached_word_source = r"(?:用|按|照着|基于)[^\n，,。；！？]{0,12}(?:上传|附件)[^\n，,。；！？]{0,16}(?:Word|\.docx?\b)"
        preserve_layout = (r"(?:保持|保留|沿用)原(?:有|来)?(?:格式|版式|排版|布局|结构)"
                           r"|(?:格式|版式|排版|布局|结构)[^\n，,。；！？]{0,12}(?:保持一致|保持不变)")
        return bool(
            re.search(designation, intent, re.IGNORECASE)
            or re.search(r"(?:用|按|照着|基于)[^\n。；！？]{0,20}?(?:上传|附件|这份|这套|该|原有?)"
                         r"[^\n。；！？]{0,15}?(?:模板|样[版板])[^\n。；！？]{0,14}?(?:生成|做|制作|填|替换|回填)", intent)
            or re.search(rf"{attached_word_source}\s*(?:的\s*)?(?:格式|版式|排版)\s*(?:来)?(?:生成|制作|创建)",
                         intent, re.IGNORECASE)
            or re.search(rf"{attached_word_source}[^\n，,。；！？]{{0,12}}(?:生成|制作|创建)"
                         rf"[^\n。；！？]{{0,32}}(?:{preserve_layout})", intent, re.IGNORECASE)
            or re.search(r"(?:复刻|克隆)[^\n。；！？]{0,12}(?:Word|\.docx?\b|版式|布局|排版|模板|样[版板])"
                         r"|(?:保持|保留|沿用)原(?:有|来)?(?:版式|排版|布局)[^\n。；！？]{0,18}(?:换|替换|回填|填充)"
                         r"|(?:只|仅)(?:换|替换|更新|填充)[^\n。；！？]{0,15}(?:保持|保留|沿用)原(?:有|来)?(?:版式|排版|布局)",
                         intent, re.IGNORECASE)
        )

    def _execute_docx_layout(self, action, file_paths, template_file, plan, output_name):
        from src.core.storage import get_conversation_dir
        from src.services.word import fill_layout, inspect_layout
        from src.tools.word.word_lib import WordFileHandler

        if action not in {"inspect", "fill"}:
            return {"success": False, "error": "请指定 DOCX 样版操作 inspect 或 fill。"}
        if template_file is None and isinstance(file_paths, list) and len(file_paths) == 1:
            template_file = file_paths[0]
        if not isinstance(template_file, str) or not template_file.strip():
            return {"success": False, "error": "请用 template_file 指定一份 DOCX 模板（附件路径或 file_id）。"}
        if action == "fill" and (
            not isinstance(plan, dict) or not any(plan.get(key) for key in ("fields", "tables", "cell_updates"))
        ):
            return {"success": False, "error": "请提供包含实际写入项的 layout_plan。"}

        try:
            source = Path(self._resolve_file(template_file.strip()))
        except (FileNotFoundError, PermissionError):
            return {"success": False, "error": "样版不可访问，请使用当前会话中已授权的文件。"}
        if source.suffix.lower() != ".docx":
            return {"success": False, "error": "样版复刻操作仅接受 DOCX 文件。"}

        try:
            if action == "inspect":
                inspected = inspect_layout(source)
                contents = {key: inspected[key] for key in ("anchors", "tables_schema", "placeholders")}
                response = {
                    "success": True, "operation": "layout_inspect",
                    "template_sha256": inspected["template_sha256"],
                }
                serialized = json.dumps(contents, ensure_ascii=False, indent=2)
                if len(serialized) <= PREVIEW_LIMIT:
                    return {**response, **contents}
                full = spill_large_content(serialized, prefix="word_layout_", suffix=".json")
                return {
                    **response, "preview": full["preview"], "truncated": full["truncated"],
                    "layout_content_file": full["file_path"], "full_size": full["full_size"],
                }

            name = WordFileHandler.safe_output_name(output_name or f"{source.stem}_filled")
            destination = get_conversation_dir(self._file_context().tenant_id) / f"{uuid4().hex}.docx"
            report = fill_layout(source, destination, plan, require_writes=True)
            layout = report["layout"]
            summary = {
                "fields_filled": report["fields_filled"],
                "tables": report["tables"][:20],
                "content_verified": report["content_verified"],
                "layout": {"identical": layout["identical"], "difference_count": len(layout["differences"])}
                if layout is not None else None,
                **self._layout_review_diagnostics(report),
            }
            if not report["ok"]:
                error_codes = list(dict.fromkeys(error["code"] for error in report["errors"]))
                message = "样版回填未通过校验，请核对字段和定位计划。"
                if "no_effective_writes" in error_codes:
                    message = "样版回填计划没有命中可写位置，也没有动态表格操作。请核对字段值和定位。"
                return {
                    "success": False, "operation": "layout_fill",
                    "error": message,
                    **summary,
                    "error_codes": error_codes,
                    "missing_required": [self._layout_field_name(key) for key in report["missing_required"][:20]],
                    "unmatched_locators": [
                        {"field": self._layout_field_name(item["field"]), "index": item["index"]}
                        for item in report["unmatched_locators"][:20]
                    ],
                    "diagnostics": [self._layout_diagnostic(item) for item in report["errors"][:20]],
                }
            return {
                "success": True, "operation": "layout_fill", "file_path": report["output"],
                "file_name": name, "file_size": destination.stat().st_size,
                **summary,
                "matches": [self._layout_diagnostic(item) for item in report["matches"][:20]],
            }
        except Exception:
            logger.exception("DOCX 样版操作失败")
            return {"success": False, "error": "处理 DOCX 样版失败，请检查文档后重试。"}

    @staticmethod
    def _layout_field_name(key):
        return key if isinstance(key, str) and re.fullmatch(r"[\w.-]{1,64}|T\d+ 合计", key) else None

    @staticmethod
    def _layout_location(location):
        if isinstance(location, str) and re.fullmatch(r"P\d+|[HF]\d+-\d+|T\d+ R\d+ C\d+", location):
            return location
        if isinstance(location, dict) and re.fullmatch(r"/word/(?:document|(?:header|footer)\d+)\.xml",
                                                      location.get("part", "")):
            return {"part": location["part"], "paragraph_index": location["paragraph_index"]}
        return None

    def _layout_diagnostic(self, item):
        result = {key: item[key] for key in ("code", "index", "table", "expected_count", "actual_count", "affected_count")
                  if key in item}
        if "field" in item:
            result["field"] = self._layout_field_name(item["field"])
        if "locations" in item:
            result["locations"] = [location for entry in item["locations"][:10]
                                   if (location := self._layout_location(entry)) is not None]
        return result

    def _layout_residue_locations(self, entries):
        locations = []
        for entry in entries:
            location = self._layout_location(entry.get("coord", entry))
            if isinstance(location, str):
                position = {"coord": location}
            elif location is not None:
                position = location
            else:
                position = {"part": "other", "paragraph_index": entry["paragraph_index"]}
            locations.append({"sample_index": entry["sample_index"], **position, "count": entry["count"]})
        return locations

    def _layout_review_diagnostics(self, report):
        fields = {
            "sample_residue_locations": "sample_residue_count",
            "unfilled_placeholders": "unfilled_placeholder_count",
            "possible_unfilled_placeholders": "possible_unfilled_placeholder_count",
            "suspected_sample_locations": "suspected_sample_count",
        }
        locations = {
            key: self._layout_residue_locations(report[key]) if key == "sample_residue_locations" else report[key]
            for key in fields if report[key]
        }
        if not locations:
            return {}
        totals = {fields[key]: sum(item["count"] for item in entries) for key, entries in locations.items()}
        serialized = json.dumps(locations, ensure_ascii=False, indent=2)
        if len(serialized) <= PREVIEW_LIMIT:
            return {**totals, **locations}
        full = spill_large_content(serialized, prefix="word_layout_diagnostics_", suffix=".json")
        preview = {key: entries[:10] for key, entries in locations.items()}
        if len(json.dumps(preview, ensure_ascii=False)) > PREVIEW_LIMIT:
            preview = {}
        return {
            **totals, **preview,
            "diagnostic_content_file": full["file_path"], "diagnostics_truncated": full["truncated"],
            "diagnostic_full_size": full["full_size"],
        }

    def _normalize_input(
        self,
        *,
        context: Optional[str],
        instruction: Optional[str],
        content: Optional[str],
        content_type: Optional[str],
        output_name: Optional[str],
    ) -> Dict[str, Optional[str]]:
        """统一新旧入参，确保路由看目的，执行拿正文。"""
        normalized_instruction = (instruction or "").strip() or None
        normalized_content = content if content and content.strip() else None
        normalized_context = (context or "").strip() or None
        normalized_content_type = (content_type or "auto").strip().lower()
        normalized_output_name = (output_name or "").strip() or None

        if normalized_context and not normalized_content:
            body = self._extract_markdown_body(normalized_context)
            if body and self._looks_like_markdown_document(body):
                normalized_content = body
                if not normalized_instruction and body != normalized_context:
                    prefix_end = normalized_context.find(body)
                    if prefix_end > 0:
                        normalized_instruction = normalized_context[:prefix_end].strip() or None

        route_parts = []
        if normalized_instruction:
            route_parts.append(normalized_instruction)
        if normalized_content:
            route_parts.append(normalized_content)
        elif normalized_context:
            route_parts.append(normalized_context)

        route_context = "\n\n".join(route_parts).strip() or None

        return {
            "instruction": normalized_instruction,
            "content": normalized_content,
            "content_type": normalized_content_type,
            "output_name": normalized_output_name,
            "route_context": route_context,
            "legacy_context": normalized_context,
        }

    def _get_handler(self, op: str):
        handlers = {
            "read": self._handle_read,
            "analyze": self._handle_analyze,
            "word_to_md": self._handle_word_to_md,
            "md_to_word": self._handle_md_to_word,
            "modify": self._handle_modify,
            "format": self._handle_format,
            "fill_template": self._handle_fill_template,
            "scan_placeholders": self._handle_scan_placeholders,
            "list_templates": self._handle_list_templates,
            "diff": self._handle_diff,
        }
        return handlers.get(op)

    async def _resolve_task(
        self,
        context: Optional[str],
        file_paths: Optional[List[str]],
        instruction: Optional[str] = None,
        content_type: Optional[str] = None,
        attachment_intent: Optional[str] = None,
    ) -> Dict:
        """通过内部 LLM 路由决定操作类型和参数。

        Returns:
            {"task": "md_to_word", "params": {...}} 或 {"task": "", "error": "..."}
        """
        if not context and not file_paths:
            return {"task": "", "error": "缺少 context 和 file_paths"}

        deterministic_paths = file_paths
        if (
            file_paths and len(file_paths) == 1 and file_paths[0].startswith("file_")
            and not Path(file_paths[0]).suffix and content_type in {"markdown", "md"}
            and self._is_word_generation_instruction(instruction or self._legacy_intent(context))
        ):
            try:
                source = Path(await asyncio.to_thread(self._resolve_file, file_paths[0]))
            except (FileNotFoundError, PermissionError):
                pass
            else:
                if source.suffix.lower() in _MARKDOWN_SOURCE_SUFFIXES:
                    deterministic_paths = [str(source)]

        deterministic = self._resolve_task_deterministic(
            context,
            deterministic_paths,
            instruction=instruction,
            content_type=content_type,
        )
        if deterministic:
            return deterministic

        try:
            router = self._get_router()
            # Attachment operations are inferred from purpose, not from the supplied body.
            routing_text = attachment_intent if file_paths and attachment_intent is not None else context
            return await router.route(routing_text, file_paths)
        except Exception as e:
            logger.opt(exception=True).error(f"[WordProcess] LLM 路由异常: {e}")
            return {"task": "", "error": f"路由服务异常: {e}"}

    def _resolve_task_deterministic(
        self,
        context: Optional[str],
        file_paths: Optional[List[str]],
        instruction: Optional[str] = None,
        content_type: Optional[str] = None,
    ) -> Optional[Dict]:
        """低风险确定性路由，减少纯 Markdown 生成 Word 时对内部 LLM 的依赖。"""
        if not context:
            return None

        paths = file_paths or []
        intent = instruction or self._legacy_intent(context)
        explicit_generation = self._is_word_generation_instruction(intent)
        builtin_style = bool(re.search(r"(?:内建|内置|默认)(?:的)?(?:样式|模板)", self._without_negated_intent(intent)))
        has_word_file = any(str(p).lower().endswith((".doc", ".docx")) for p in paths)
        has_file_id = any(str(p).startswith("file_") and not Path(p).suffix for p in paths)
        if (has_word_file or has_file_id) and not (explicit_generation and builtin_style):
            return None

        markdown_body = self._extract_markdown_body(context)
        explicit_markdown_to_word = (
            (content_type or "").lower() in ("markdown", "md")
            and explicit_generation
        )
        if not explicit_markdown_to_word and not self._looks_like_markdown_document(markdown_body):
            return None

        title = self._extract_title(markdown_body)
        params: Dict[str, Any] = {"template": "default"}
        if title:
            params["title"] = title

        return {
            "task": "md_to_word",
            "params": params,
            "reason": "检测到 context 已包含完整 Markdown 文档内容，直接转 Word",
        }

    @staticmethod
    def _is_word_generation_instruction(text: str) -> bool:
        if not text:
            return False
        return bool(re.search(
            r"(生成|创建|导出|制作|转成|转换|保存).{0,30}(Word|word|文档|docx)",
            text,
            re.IGNORECASE,
        ))

    @staticmethod
    def _looks_like_markdown_document(text: str) -> bool:
        lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
        if not lines:
            return False

        has_heading = any(re.match(r"^#{1,6}\s+\S+", line) for line in lines)
        has_table = any(line.startswith("|") and line.endswith("|") for line in lines)
        has_table_separator = any(re.match(r"^\|[\s\-:—–―|]+\|$", line) for line in lines)
        has_structured_label = any(re.match(r"^\*\*[^*]+?\*\*[：:]", line) for line in lines)
        has_list = any(re.match(r"^([-*+]|\d+\.)\s+\S+", line) for line in lines)

        score = sum([has_heading, has_table and has_table_separator, has_structured_label, has_list])
        return score >= 2 or (has_heading and has_table)

    @staticmethod
    def _extract_markdown_body(text: str) -> str:
        """从 Agent 传入的混合 context 中提取正文，剥离给工具的指令前缀。"""
        if not text:
            return ""

        stripped = text.strip()
        fence = re.fullmatch(r"```(?:markdown|md)?\s*\n(.*?)\n```", stripped, flags=re.DOTALL | re.IGNORECASE)
        if fence:
            stripped = fence.group(1).strip()

        lines = stripped.splitlines()
        first_markdown_idx = None
        for idx, line in enumerate(lines):
            s = line.strip()
            if re.match(r"^#{1,6}\s+\S+", s) or (s.startswith("|") and s.endswith("|")):
                first_markdown_idx = idx
                break

        if not first_markdown_idx:
            return stripped

        prefix = "\n".join(lines[:first_markdown_idx]).strip()
        if not prefix:
            return stripped

        instruction_re = re.compile(
            r"(生成|创建|导出|制作|转成|转换|保存).{0,30}(Word|word|文档|docx)|"
            r"(格式|形式).{0,20}(Markdown|markdown|表格)|"
            r"(以下|下面).{0,20}(内容|正文|行程|Markdown|markdown)",
            re.IGNORECASE,
        )
        if instruction_re.search(prefix):
            return "\n".join(lines[first_markdown_idx:]).strip()

        return stripped

    @staticmethod
    def _extract_title(text: str) -> str:
        for line in (text or "").splitlines():
            match = re.match(r"^#{1,6}\s+(.+?)\s*$", line.strip())
            if match:
                return match.group(1).strip()
        return ""

    def _update_context(self, ctx: PipelineContext, op: str, result: Dict) -> None:
        """根据操作结果更新 pipeline 上下文"""
        # scan_placeholders 归入读类操作：只读不产生新文件，结果无 content 类字段，不强求设置
        if op in ("read", "analyze", "word_to_md", "diff", "scan_placeholders"):
            ctx.read_content = (
                result.get("content")
                or result.get("markdown")
                or result.get("structure")
                or result.get("diff_text")
            )

        if op in ("md_to_word", "modify", "format", "fill_template"):
            if result.get("file_path"):
                ctx.file_paths = [result["file_path"]]

    @staticmethod
    def _format_full_changes(changes: List[Dict]) -> str:
        """diff 落盘附录：完整变更明细（不截断原文）。

        word_differ 生成的 diff 报告对每处变更的 old/new 文本只保留前 100 字，
        本附录按报告同款位置表述输出全文，保证 diff_text 超限落盘后
        每处变更超长部分仍可 read/grep 回读。changes 为空时返回空串。
        """
        if not changes:
            return ""
        lines = ["", "━━━ 完整变更明细（报告中每处文本截断至 100 字，以下为全文）━━━"]
        for idx, c in enumerate(changes, 1):
            location = c.get("location", "paragraph")
            if location == "table_cell":
                pos = f"表{c.get('table_index', 0) + 1} 第{c.get('row', 0) + 1}行第{c.get('col', 0) + 1}列"
            elif location == "table":
                pos = f"表{c.get('index', 0) + 1}"
            else:
                pos = f"第{c.get('index', 0) + 1}段"
            lines.append(f"[{idx}] {c.get('type', '')} | {location} | {pos}")
            if c.get("old_text"):
                lines.append(f"  - {c['old_text']}")
            if c.get("new_text"):
                lines.append(f"  + {c['new_text']}")
        return "\n" + "\n".join(lines)

    def _merge_results(self, ctx: PipelineContext) -> Dict[str, Any]:
        """合并所有步骤的结果"""
        merged = {"success": True, "steps": len(ctx.results)}

        for r in ctx.results:
            op = r["operation"]
            if op == "read":
                merged["content"] = r.get("content", "")
                merged["paragraphs"] = r.get("paragraphs", [])
                merged["tables"] = r.get("tables", [])
                merged["document_info"] = r.get("document_info", {})
            elif op == "analyze":
                merged["structure"] = r.get("structure", {})
            elif op == "word_to_md":
                md_text = r.get("markdown", "")
                if len(md_text) > PREVIEW_LIMIT:
                    # 全文类超限 → 落盘闭环（spec §1.3）：preview + 专属键，
                    # 完整 markdown 可 read/grep 回读；≤5000 字原样返回零变化。
                    # 落盘路径用专属键 markdown_file_path（对齐 pdf 样板），
                    # file_path 只留给产物类操作——多操作串联（如 modify,word_to_md）
                    # 时落盘路径不覆盖交付物路径
                    spill = spill_large_content(md_text, prefix="word_to_md_", suffix=".md")
                    merged["preview"] = spill["preview"]
                    merged["truncated"] = spill["truncated"]
                    merged["markdown_file_path"] = spill["file_path"]
                    merged["full_size"] = spill["full_size"]
                else:
                    merged["markdown"] = md_text
            elif op == "diff":
                diff_text = r.get("diff_text", "")
                changes = r.get("changes", [])
                merged["change_count"] = r.get("change_count", 0)
                merged["summary"] = r.get("summary", "")
                if len(diff_text) > PREVIEW_LIMIT:
                    # diff 报告对每处变更文本截断至 100 字（word_differ._format_text），
                    # 落盘内容 = 完整报告 + 完整变更明细附录（changes 原文不截断），
                    # 超限路径无信息损失；changes 数组本身不再回塞，避免报告+数组
                    # 双份灌入上下文（明细已随落盘文件可 read/grep 回读）。
                    # 落盘路径用专属键 diff_file_path，不占用产物键 file_path
                    spill = spill_large_content(
                        diff_text + self._format_full_changes(changes),
                        prefix="word_diff_",
                        suffix=".txt",
                    )
                    merged["preview"] = spill["preview"]
                    merged["truncated"] = spill["truncated"]
                    merged["diff_file_path"] = spill["file_path"]
                    merged["full_size"] = spill["full_size"]
                else:
                    merged["diff_text"] = diff_text
                    merged["changes"] = changes
            elif op in ("md_to_word", "modify", "format", "fill_template"):
                merged["file_path"] = r.get("file_path", "")
                merged["file_size"] = r.get("file_size", 0)
                if r.get("file_name"):
                    merged["file_name"] = r["file_name"]
                if r.get("file_id"):
                    merged["file_id"] = r["file_id"]
                if r.get("download_url"):
                    merged["download_url"] = r["download_url"]
                if op == "fill_template":
                    merged["variables_replaced"] = r.get("variables_replaced", 0)
                    merged["total"] = r.get("total", 0)
                    merged["per_variable"] = r.get("per_variable", {})
                    merged["unmatched_variables"] = r.get("unmatched_variables", [])
                    merged["remaining_placeholders"] = r.get("remaining_placeholders", [])
                if op == "modify":
                    merged["operations_applied"] = r.get("operations_applied", 0)
                if op == "format":
                    merged["operations_applied"] = r.get("operations_applied", 0)
            elif op == "scan_placeholders":
                merged["placeholders"] = r.get("placeholders", [])
                merged["variable_names"] = r.get("variable_names", [])
            elif op == "list_templates":
                merged["templates"] = r.get("templates", [])

        if ctx.file_paths:
            merged["final_file_path"] = ctx.file_paths[0]

        return merged

    # ── 各操作处理器 ──

    async def _handle_read(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_reader import read_content

        if not ctx.file_paths:
            return {"success": False, "error": "read 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        return await asyncio.to_thread(read_content, file_path)

    async def _handle_analyze(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_reader import analyze_structure

        if not ctx.file_paths:
            return {"success": False, "error": "analyze 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        result = await asyncio.to_thread(analyze_structure, file_path, detailed=params.get("detailed", False))
        if result.get("success"):
            return {"success": True, "structure": result}
        return result

    async def _handle_word_to_md(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_to_md import convert

        if not ctx.file_paths:
            return {"success": False, "error": "word_to_md 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        md_text = await asyncio.to_thread(convert, file_path)
        return {
            "success": True,
            "markdown": md_text,
            "file_path": file_path,
        }

    async def _handle_md_to_word(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.md_to_word import convert_async
        from src.tools.word.word_lib import WordFileHandler

        tool_context = self._file_context()
        md_text = ctx.content
        if not md_text and ctx.file_paths:
            try:
                md_path = Path(await asyncio.to_thread(self._resolve_file, ctx.file_paths[0]))
                if md_path.suffix.lower() not in _MARKDOWN_SOURCE_SUFFIXES:
                    return {
                        "success": False,
                        "error": "md_to_word 的正文附件仅支持 Markdown 或文本文件，请通过 content 或 context 提供正文。",
                    }
                md_text = await asyncio.to_thread(md_path.read_text, encoding="utf-8-sig")
            except (OSError, UnicodeError):
                return {"success": False, "error": "md_to_word 无法读取正文附件，请检查文件权限和 UTF-8 编码。"}
        elif not md_text:
            md_text = self._extract_markdown_body(ctx.context)

        if not md_text or not md_text.strip():
            return {"success": False, "error": "md_to_word 需要提供 context（Markdown文本）或 file_paths（.md文件路径）"}

        template = params.get("template")
        # template_file：用户上传的 docx 格式参考文件（file_id 或路径），优先于命名模板 template。
        # 按可信租户解析引用，显式模板无效时不回退内建样式。
        template_file = params.get("template_file")
        if template_file:
            try:
                resolved_template = Path(await asyncio.to_thread(self._resolve_file, str(template_file)))
            except (FileNotFoundError, PermissionError):
                return {"success": False, "error": "格式参考模板解析失败：请检查文件是否可访问"}
            if resolved_template.suffix.lower() != ".docx":
                return {
                    "success": False,
                    "error": f"格式参考模板解析失败: 仅支持 .docx 格式参考模板，实际为 {resolved_template.name}",
                }
            template = str(resolved_template)
        title = params.get("title") or self._extract_title(md_text)
        author = params.get("author", "")
        output_name = (
            ctx.output_name
            or params.get("output_name")
            or (WordFileHandler.safe_file_stem(title) if title else None)
        )

        # 直接 await convert_async，避免 nested event loop
        doc = await convert_async(
            md_text,
            template=template,
            title=title,
            author=author,
            tenant_id=tool_context.tenant_id,
            user_id=tool_context.user_id,
            local_resolver=lambda reference: Path(self._resolve_file(reference)),
        )
        result = await asyncio.to_thread(self._save_document, doc, output_name)
        result["success"] = True
        result["message"] = "已生成Word文档"

        return result

    async def _handle_modify(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_modifier import batch_modify
        from src.tools.word.word_lib import WordFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "modify 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        operations = params.get("operations", [])
        if not isinstance(operations, list) or not operations:
            return {"success": False, "error": "modify 操作需要 params.operations 参数"}

        doc, _ = await asyncio.to_thread(WordFileHandler.copy_and_open, file_path)

        result = await asyncio.to_thread(batch_modify, doc, operations)
        if not result["success"]:
            return result

        output_name = ctx.output_name or params.get("output_name") or f"{Path(file_path).stem}_modified.docx"
        save_result = await asyncio.to_thread(self._save_document, doc, output_name)
        save_result["success"] = True
        save_result["operations_applied"] = result["operations_applied"]
        save_result["message"] = f"已完成{result['operations_applied']}项修改操作"

        return save_result

    async def _handle_format(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_formatter import batch_format
        from src.tools.word.word_lib import WordFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "format 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        operations = params.get("format_operations") or params.get("operations", [])
        if not isinstance(operations, list) or not operations:
            return {"success": False, "error": "format 操作需要 params.format_operations 参数"}

        doc, _ = await asyncio.to_thread(WordFileHandler.copy_and_open, file_path)

        result = await asyncio.to_thread(batch_format, doc, operations)
        if not result["success"]:
            return result

        output_name = ctx.output_name or params.get("output_name") or f"{Path(file_path).stem}_formatted.docx"
        save_result = await asyncio.to_thread(self._save_document, doc, output_name)
        save_result["success"] = True
        save_result["operations_applied"] = result["operations_applied"]
        save_result["message"] = f"已完成{result['operations_applied']}项格式化操作"

        return save_result

    async def _handle_fill_template(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.template_manager import fill_template
        from src.tools.word.word_lib import WordFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "fill_template 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        variables = params.get("variables", {})
        if not isinstance(variables, dict) or not variables:
            return {"success": False, "error": "fill_template 操作需要 params.variables 参数"}

        doc, _ = await asyncio.to_thread(WordFileHandler.copy_and_open, file_path)

        fill_result = await asyncio.to_thread(fill_template, doc, variables)
        total = fill_result.get("total", 0)

        output_name = ctx.output_name or params.get("output_name") or f"{Path(file_path).stem}_filled.docx"
        save_result = await asyncio.to_thread(self._save_document, doc, output_name)
        save_result["success"] = True
        save_result["variables_replaced"] = total
        save_result["total"] = total
        save_result["per_variable"] = fill_result.get("per_variable", {})
        save_result["unmatched_variables"] = fill_result.get("unmatched_variables", [])
        save_result["remaining_placeholders"] = fill_result.get("remaining_placeholders", [])
        save_result["message"] = (
            f"已替换{total}个占位符（{len(fill_result.get('per_variable', {}))}个变量）"
        )

        return save_result

    async def _handle_scan_placeholders(self, ctx: PipelineContext, params: Dict) -> Dict:
        """扫描模板中的占位符变量（只读操作，不产生新文件）"""
        from src.tools.word.template_manager import scan_placeholders, unique_variable_names
        from src.tools.word.word_lib import WordFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "scan_placeholders 操作需要 file_paths 参数"}

        try:
            file_path = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        doc, _ = await asyncio.to_thread(WordFileHandler.copy_and_open, file_path)
        placeholders = await asyncio.to_thread(scan_placeholders, doc)

        return {
            "success": True,
            "placeholders": placeholders,
            "variable_names": unique_variable_names(placeholders),
        }

    async def _handle_list_templates(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.template_manager import list_templates

        templates = await asyncio.to_thread(list_templates)
        return {"success": True, "templates": templates}

    async def _handle_diff(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.word.word_differ import diff

        if not ctx.file_paths or len(ctx.file_paths) < 2:
            return {"success": False, "error": "diff 操作需要 file_paths 参数（两个文件路径：[旧版本, 新版本]）"}

        try:
            file_path_old = await asyncio.to_thread(self._resolve_file, ctx.file_paths[0])
            file_path_new = await asyncio.to_thread(self._resolve_file, ctx.file_paths[1])
        except (FileNotFoundError, PermissionError) as e:
            return {"success": False, "error": str(e)}

        output_format = params.get("output_format", "text")
        return await asyncio.to_thread(diff, file_path_old, file_path_new, output_format=output_format)
