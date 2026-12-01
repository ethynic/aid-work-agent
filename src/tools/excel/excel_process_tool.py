"""
Excel 电子表格处理工具 — Agent 唯一入口

Agent 优先传 instruction（用户目的）+ content（待导出数据）+ file_paths（附件），
旧版 context（用户需求 + 相关内容）继续兼容。工具内部自动判断操作类型和参数，
执行 pipeline 后返回结果。
"""

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from pydantic import BaseModel, Field

from src.tools._spill import PREVIEW_LIMIT, spill_large_content
from src.tools.base import BaseTool


# fill_template「data 缺可填充行」引导文案（本地/远程两条路径共用）：
# 修订时只改这一处，保持给 LLM 的自纠提示一致，避免双改遗漏
FILL_TEMPLATE_SHAPE_HINT = (
    "当前传入的 data 不含可填充的数据行（rows 为空或不是列表）。两种改法："
    "1) 若要把表格数据填入模板，构造 data={'rows': [{'列名': '值', ...}, ...]} 后重调；"
    "用户要处理的区块（多档位模板可能只是其中一档）首次即给出完整行"
    "（包含用户已提供的全部明细行，含附加费/小计类行）与 totals（合计、人均），"
    "不得虚构用户未提供的行或数值；用户未要求改动的区块保持原样、无需补 data；"
    "2) 若只需填写个别单元格并保留模板其余内容与样式，重新调本工具并改用修改类指令，"
    "instruction 中写明『修改模板』及目标坐标与值，"
    '如 "修改模板：将 B4 单元格填写为2026年11月10日，B5 单元格填写为XX"，'
    "本工具会路由为 modify（内部生成 write_cell 操作），不要用 fill_template。"
)


class TaskType:
    """有效操作类型常量"""
    READ = "read"
    TO_MD = "to_md"
    EXPORT = "export"
    MODIFY = "modify"
    FORMAT = "format"
    FILL_TEMPLATE = "fill_template"
    LIST_TEMPLATES = "list_templates"
    MERGE = "merge"
    CONVERT = "convert"

    ALL = {READ, TO_MD, EXPORT, MODIFY, FORMAT,
           FILL_TEMPLATE, LIST_TEMPLATES, MERGE, CONVERT}


class ExcelProcessInput(BaseModel):
    instruction: Optional[str] = Field(
        None,
        description="用户目的描述，如导出Excel、读取、修改、格式化、合并、转换。"
                    "导出Excel时建议只放目的，不要混入表格数据。"
    )
    content: Optional[str] = Field(
        None,
        description="待导出的表格数据。导出Excel时优先使用此字段传 Markdown表格、CSV 或 JSON。"
    )
    content_type: Optional[str] = Field(
        None,
        description="content 的格式类型，可选：markdown、csv、json、auto。默认自动识别。"
    )
    output_name: Optional[str] = Field(
        None,
        description="输出文件名，可选。导出Excel时可传入业务文件名，如 报价单.xlsx"
    )
    context: Optional[str] = Field(
        None,
        description="兼容旧调用：用户的原始需求描述，包含所有相关内容。"
                    "如果要把对话中的表格数据转为Excel，context 中必须包含表格数据（Markdown表格或JSON数组）；"
                    "新调用建议改用 instruction + content。"
    )
    file_paths: Optional[List[str]] = Field(
        None,
        description="用户上传的附件文件路径列表（.xlsx/.csv/.json 等）。显式检查或映射只接受一个授权附件。"
                    "传本轮附件工作区的 Full path，或用 template_file_id 传会话授权的文件 ID"
    )
    template_file_id: Optional[str] = Field(
        None, description="临时 .xlsx 模板的授权 file_id，与 file_paths 二选一"
    )
    inspect_template: bool = Field(
        False, description="读取临时模板的指纹、可用 Sheet、锚点、明细候选和公式，为 mapping 提供原始坐标"
    )
    template_key: Optional[str] = Field(
        None, description="已发布模板用途，与附件和临时 mapping 互斥"
    )
    mapping: Optional[Dict[str, Any]] = Field(
        None, description="临时模板显式映射，含 template_sha256、fields 和/或 tables。"
                          "fields 例 {customer:{sheet:'报价',cell:'B3',type:'text',required:true}}。"
                          "tables 需声明 sheet、area、resize、columns 和未绑定列的 column_actions。"
                          "columns 是数据字段到 Excel 列字母的字典，如 {'item':'A','count':'B','price':'C'}；"
                          "column_actions 如 {'D':'keep_formula'}。数据列表放在 data.tables 的同一个明细键下。"
                          "resize=whole_rows 时传连续 sample_rows，允许零行时指定 empty_rows"
    )
    field_contract: Optional[Dict[str, Any]] = Field(
        None, description="临时模板可选的字段类型、必填及明细行数约束，fields={字段键:{type,required}}，"
                          "tables={明细键:{columns:{列键:{type,required}},min_rows,max_rows}}。"
                          "简单映射可省略。已发布模板从服务端读取"
    )
    data: Optional[Dict[str, Any]] = Field(
        None,
        description="显式映射或 template_key 用 {fields:{...},tables:{明细键:[{...}]}}，"
                    "纯表单可只传 fields，允许的空明细显式传 []。旧版按样例填充形状如下。"
                    "形如 {title:\"大标题\", meta:{...}, rows:[{...}], group_subtotals:{...}, totals:{...}}。"
                    "title（可选）为整表大标题，会替换样例的标题格（如 A1）；不传则保留样例原标题。"
                    "**所有值必须是标量（str/int/float/bool），一格一值，不得嵌套 dict/list**："
                    "totals 形如 {\"grand_total\": 9520, \"per_capita\": {\"人均\": 238}}；"
                    "按列/档位分列的合计须拆成独立标量键（如 合计_档位A: 9520），"
                    "多值明细转为多行放入 rows。"
                    "提供 data + 样例附件(file_paths) 时走智能模板填充：AI 分析样例结构并按版式填入，"
                    "自动处理行数多/少/相等、保留样例样式。"
                    "**模板含多个档位/多个区块时**：用户要求处理的区块要在首次调用就给出完整数据"
                    "（把用户已提供的明细行一次性给全，含附加费/小计这类易漏行；合计/人均放 totals），"
                    "不要只给部分行再分多轮补全，也不得虚构用户未提供的行或数值；"
                    "用户未要求改动的其他区块保持原样、无需为它们补 data"
                    "（返回的 unmapped_numeric_rows 列出未覆盖的含数值行，便于确认）。"
                    "**模板填充时数据必须放本字段（不要写进 instruction 文本）；普通数据导出不用本字段。**"
    )


class PipelineContext:
    """Pipeline 执行过程中的上下文，在步骤间传递"""

    def __init__(self, file_paths: Optional[List[str]] = None,
                 context: Optional[str] = None,
                 instruction: Optional[str] = None,
                 content: Optional[str] = None,
                 content_type: Optional[str] = None,
                 output_name: Optional[str] = None,
                 data: Optional[Dict[str, Any]] = None):
        self.file_paths: List[str] = list(file_paths) if file_paths else []
        self.original_file_paths: List[str] = list(file_paths) if file_paths else []
        self.context: Optional[str] = context
        self.instruction: Optional[str] = instruction
        self.content: Optional[str] = content
        self.content_type: Optional[str] = content_type
        self.output_name: Optional[str] = output_name
        self.data: Optional[Dict[str, Any]] = data
        self.read_data: Optional[Dict] = None
        self.markdown_content: Optional[str] = None
        self.results: List[Dict] = []


TOOL_DESCRIPTION = """Excel电子表格处理工具。处理Excel(.xlsx/.csv)文件的读取、创建、修改、格式化、模板填充、格式转换等操作。

⚠️ 触发规则 — 遇到以下场景必须调用本工具：
- 用户要求导出、生成、创建Excel文件
- 用户要求读取、修改、格式化Excel文件
- 用户要求将数据(表格、CSV、JSON)转为Excel
- 用户要求将Excel转为其他格式(Markdown、CSV)
- 用户要求基于模板填充数据生成Excel报告
- 用户上传了.xlsx/.csv文件并要求处理

🚫 以下场景不要调用本工具，请使用对应专用工具：
- 用户要求**按现成 Excel 模板复刻生成、模板样式（公式/合并单元格/条件格式/图表/宏）必须原样保留、只换内容和行数** → 本工具的模板填充会重写文件，复杂模板可能丢样式；若系统提示「技能清单」中有 Excel 模板复刻类技能，应优先 use_skill 加载该技能处理
- 用户要求**把多个格式各异的来源报表合并填入一个标准模板** → 若系统提示「技能清单」中有报表合并入模板类技能，应优先 use_skill 加载该技能处理
- 用户要求对数据进行**统计分析、趋势分析、对比分析、异常检测**等 → 调用 analyze_data 工具
- 用户要求**生成图表**（柱状图、折线图、饼图等） → 调用 analyze_data 工具
- 用户要求从多个数据源关联分析 → 调用 analyze_data 工具

调用要点（参数说明见各字段）：
- 如果当前对话中已有表格数据（由其他工具生成或用户提供），必须将其完整放入 content 中；还没有数据时应先通过其他方式准备好再调用
- 基于 .xlsx 原件保留版式、工作表和公式时，先用 inspect_template=true 取指纹和原坐标，再明确传 mapping + data。已有旧版 data.rows 的样例填充继续使用相同参数。
- file_paths 支持直接传 file_id（如 file_xxx，推荐，工具自动解析为真实路径）或文件相对路径，禁止自行拼接 storage/uploads 等目录路径
工具会自动判断并执行合适的操作。

📦 生成文件后必须用 cp 注册下载（重要）：
当本工具产生新的 Excel 文件时（导出/修改/格式化/填充模板/合并/转换，返回结果中含 file_path），
必须紧接着调用 cp 工具完成交付，用户才能在前端看到并下载：
    cp(source_file_path="<本工具返回的 file_path>", display_name="<面向用户的业务文件名>")
cp 会把文件复制到下载目录、在前端对话中展示下载卡片。
display_name 必须使用用户能理解的业务文件名，不要使用工具临时文件名。
已发布用途若已返回 download_url，直接提供该私有下载，无需再次调用 cp。
仅读取/转Markdown（read/to_md）或检查模板不产生新文件，无需调用 cp。

显式映射填充：陌生 .xlsx 模板可先用 inspect_template=true 检查，依据原始 Sheet 和坐标构造 mapping。
临时模板的检查和填写使用本轮工作区附件的 Full path 或会话授权的 template_file_id。已发布模板用途传 template_key + data。
临时成品的 file_path 用 cp 注册下载。使用 template_key 成功时附件已登记，由系统随回复交付。download_url 是受保护的下载地址。
data.fields 放固定字段，data.tables 按明细键传列表；缺项按 missing_fields 一次补齐，再用同一映射调用。"""


class ExcelProcessTool(BaseTool):
    name = "excel_process"
    description = TOOL_DESCRIPTION
    display_name = "Excel电子表格处理"
    category = "file"
    InputModel = ExcelProcessInput

    def __init__(self):
        super().__init__()
        self._router = None
        # tenant_id / user_id 注入（由 Agent 主循环 hasattr 钩子自动调用，或 ContextVar 兜底）
        self._tenant_id: Optional[str] = None
        self._user_id: Optional[str] = None

    def set_tenant_id(self, tenant_id: str):
        """由 Agent 注入 tenant_id（与 Word/Pdf 工具一致）。"""
        self._tenant_id = tenant_id

    def set_user_id(self, user_id: str):
        """由 Agent 注入 user_id。"""
        self._user_id = user_id

    def get_user_feedback(self, tool_args: dict) -> Optional["LongRunningFeedback"]:
        """verbose 长任务等待提示（设计 §5 首批策略，服务端专用钩子）。

        模板填充/生成路径视为长任务；其余 read / to_md / list_templates /
        简单 export 等短操作返回 None（继承 BaseTool 默认，不产生业务提示）。
        长任务判定与 _fast_path_route 对齐两条入口：
        - 旧版显式 ``task=fill_template``（支持逗号分隔多任务）；
        - 新调用约定（工具 schema 无 task 字段）：``data`` + 样例附件
          （file_paths）即智能模板填充（tr_030d9e9e708f4ad5 实证 131s 无提示）。
        文案为用户已认可的默认值；最终是否发送仍由编排层
        validate_feedback_text 统一校验。
        """
        task = str((tool_args or {}).get("task") or "")
        tasks = {t.strip() for t in task.split(",") if t.strip()}
        if "fill_template" not in tasks:
            args = tool_args if isinstance(tool_args, dict) else {}
            data = args.get("data")
            if not (isinstance(data, dict) and data and args.get("file_paths")):
                return None
        from src.core.verbose_feedback import LongRunningFeedback
        return LongRunningFeedback(start_message="正在读取 Excel 模板并生成实际文件，可能需要一些时间，请稍候。")

    def _resolve_tenant_user(self):
        """可信工具上下文优先；旧调用保留 setter 和 SaaS 上下文。"""
        from src.tools.context import current_tool_execution_context
        context = current_tool_execution_context()
        if context is not None:
            return context.tenant_id, context.user_id
        tenant_id = self._tenant_id
        if not tenant_id:
            try:
                from src.saas.context import get_current_tenant_id
                tenant_id = get_current_tenant_id()
            except Exception:
                tenant_id = None
        user_id = self._user_id
        if not user_id:
            try:
                from src.saas.context import get_current_user_id
                user_id = get_current_user_id()
            except Exception:
                user_id = None
        return tenant_id, user_id

    def _resolve_output_dir(self) -> Optional[str]:
        """可信工具上下文使用共享目录；旧调用保留注入的输出目录。

        路径: storage/tenants/{tenant_id}/conversation/
        无 tenant_id: storage/tenants/_anonymous/conversation/
        """
        from src.tools.context import current_tool_execution_context
        if current_tool_execution_context() is not None:
            from src.core.storage import get_current_conversation_dir
            return str(get_current_conversation_dir())
        if not self._tenant_id and not self._user_id:
            return None
        try:
            from src.core.storage import ensure_tenant_storage_dir
            tid = self._tenant_id or "_anonymous"
            # user_id 不进路径，仅作元数据
            return str(ensure_tenant_storage_dir(tid, "conversation"))
        except Exception as e:
            logger.warning(f"[ExcelProcess] 解析输出目录失败，回退默认: {e}")
            return None

    def _resolve_file(self, file_path: str) -> str:
        """解析 file_id 或相对路径为磁盘绝对路径

        Agent 传的 file_paths 可能是 file_id（如 file_e300d0d5befc）或相对路径，
        不能直接当磁盘路径用。通过 ExcelFileHandler.resolve_path 走 Redis 元数据
        + 新旧目录兜底扫描，找不到抛 FileNotFoundError。
        """
        from src.tools.excel.excel_lib import ExcelFileHandler
        resolved = ExcelFileHandler.resolve_path(file_path)
        if not Path(resolved).exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")
        return resolved

    def _get_router(self):
        if self._router is None:
            from src.tools.excel.excel_router import ExcelRouter
            self._router = ExcelRouter()
        return self._router

    async def execute(self, **kwargs) -> Dict[str, Any]:
        if kwargs.get("inspect_template") or any(
            kwargs.get(name) is not None for name in ("mapping", "template_file_id", "template_key", "field_contract")
        ):
            return await self._execute_template_contract(kwargs)

        context = kwargs.get("context")
        instruction = kwargs.get("instruction")
        content = kwargs.get("content")
        content_type = kwargs.get("content_type")
        output_name = kwargs.get("output_name")
        file_paths = kwargs.get("file_paths")
        data = kwargs.get("data")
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
            data=data,
        )
        task_str = route_result.get("task", "")
        params = route_result.get("params", {})

        if not task_str:
            error = route_result.get("error", "无法确定操作类型")
            return {"success": False, "error": f"Excel工具无法理解需求：{error}。请在 context 中详细描述需求"}

        # 解析操作列表
        operations = [op.strip() for op in task_str.split(",") if op.strip()]
        if not operations:
            return {"success": False, "error": "任务解析异常"}

        # 校验操作类型
        for op in operations:
            if op not in TaskType.ALL:
                return {"success": False, "error": f"内部路由返回了无效操作: {op}"}

        # 初始化 pipeline 上下文
        ctx = PipelineContext(
            file_paths=file_paths,
            context=normalized["route_context"],
            instruction=normalized["instruction"],
            content=normalized["content"],
            content_type=normalized["content_type"],
            output_name=normalized["output_name"],
            data=data,
        )

        # 重工具服务远程派发（2026-11-13 设计 §3）：Router 留本地，openpyxl
        # handler 远程执行；模式开关 HEAVY_TOOLS_MODE=local 时全部本地执行。
        remote_mode = self._remote_dispatch_enabled()
        if remote_mode:
            try:
                ctx.file_paths = [self._resolve_file(fp) for fp in ctx.file_paths]
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}

        # 按序执行
        for op in operations:
            try:
                if remote_mode:
                    step_result = await self._dispatch_remote(op, ctx, params)
                else:
                    handler = self._get_handler(op)
                    if not handler:
                        return {"success": False, "error": f"操作 {op} 处理器未实现"}
                    step_result = await handler(ctx, params)
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}
            except Exception as e:
                logger.opt(exception=True).error(f"[ExcelProcess] pipeline error at {op}: {e}")
                return {"success": False, "error": f"操作 {op} 执行失败: {e}"}

            if not step_result.get("success", True):
                step_result["failed_at"] = op
                return step_result

            step_result["operation"] = op
            ctx.results.append(step_result)
            self._update_context(ctx, op, step_result)

        return self._merge_results(ctx)

    async def _execute_template_contract(self, args: Dict[str, Any]) -> Dict[str, Any]:
        from src.tools.context import current_tool_execution_context
        from src.tools.excel.template_source import resolve_template_attachment

        inspecting = args.get("inspect_template", False)
        file_id, file_paths = args.get("template_file_id"), args.get("file_paths") or []
        template_key, mapping = args.get("template_key"), args.get("mapping")
        contract = args.get("field_contract")
        if inspecting and (mapping is not None or contract is not None or args.get("data") is not None):
            return {"success": False, "error_code": "invalid_template_source", "error": "检查模板时只需指定模板"}
        if template_key is not None and (file_id is not None or file_paths or mapping is not None or contract is not None):
            return {"success": False, "error_code": "invalid_template_source",
                    "error": "template_key 与附件、mapping 和 field_contract 互斥"}
        context = current_tool_execution_context()
        if template_key is not None:
            if inspecting:
                return {"success": False, "error_code": "invalid_template_source", "error": "检查模板时请指定授权附件"}
            return await self._generate_published_template(template_key, args, context)
        else:
            if (file_id is not None and file_paths) or len(file_paths) > 1 or not (file_id or file_paths):
                return {"success": False, "error_code": "invalid_template_source", "error": "请选择一个授权模板附件"}
            if not inspecting and mapping is None:
                return {"success": False, "error_code": "invalid_mapping", "error": "临时模板填充需要 mapping"}
            template_path = await asyncio.to_thread(
                resolve_template_attachment, file_id if file_id is not None else file_paths[0], context,
                allow_workspace=file_id is None,
            )
            if template_path is None:
                return {"success": False, "error_code": "template_not_accessible", "error": "模板不存在或当前会话无权访问"}

        if inspecting:
            from src.services.excel.template_dispatch import inspect_template_async

            return await inspect_template_async(template_path, context=context)

        params = {
            "mapping": mapping, "data": args.get("data"),
            "field_contract": contract, "output_name": self._safe_output_name(args.get("output_name")),
            "output_dir": self._resolve_output_dir(),
        }
        if self._remote_dispatch_enabled():
            from src.services.heavy_tool_service import client
            from src.services.heavy_tool_service.client import HeavyToolBusy, HeavyToolUnavailable

            try:
                result = await client.execute(
                    tool="excel_process", handler="fill_template_render",
                    params={"template_file": template_path, **params}, timeout_seconds=600,
                    context=context.derive(skill_workdir=None) if context else None,
                )
            except HeavyToolBusy as exc:
                return {"success": False, "error": str(exc)}
            except HeavyToolUnavailable:
                return {"success": False, "error": "处理未完成，请稍后重试"}
        else:
            from src.services.excel import fill_template

            result = await asyncio.to_thread(fill_template, template_path, **params)
        if result.get("success"):
            result.update(steps=1, final_file_path=result["file_path"])
        return result

    async def _generate_published_template(self, template_key, args, context):
        from src.db.excel_template_db import ExcelBindingError
        from src.services.excel.employee_templates import generate
        from src.services.excel.template_mapping import TemplateError

        agent_id = (context.subagent_id or context.instance_id) if context else None
        if not agent_id or not context.tenant_id or not context.user_id:
            return {"success": False, "error_code": "template_not_configured", "error": "该用途没有可用的已发布模板"}
        try:
            delivered = await generate(
                context.tenant_id, agent_id, context.user_id, template_key, args.get("data"),
                output_name=self._safe_output_name(args.get("output_name")), context=context,
            )
        except (ExcelBindingError, TemplateError) as exc:
            return exc.as_result()
        return {"success": True, "steps": 1, "file_id": delivered["id"], "file_name": delivered["file_name"],
                "file_size": delivered["size_bytes"], "download_url": delivered["download_url"],
                "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "template_key": template_key, "template_version": delivered["version"], **delivered["report"]}

    def _remote_dispatch_enabled(self) -> bool:
        """远程派发开关（设计 §4.1/§9）：HEAVY_TOOLS_MODE=remote 且本工具在
        agent_runner.heavy_tools 白名单。开关三重角色之一：故障回退切 local 零代码。"""
        from src.services.excel.template_dispatch import excel_remote_enabled

        return excel_remote_enabled()

    async def _dispatch_remote(self, op: str, ctx: PipelineContext, params: Dict) -> Dict:
        """单 handler 远程执行（§4.1 协议）：文件已解析为共享卷绝对路径，
        结果透传（业务级失败与本地执行错误路径同构）。"""
        from src.services.heavy_tool_service import client
        from src.services.heavy_tool_service.client import HeavyToolBusy, HeavyToolUnavailable

        # fill_template data（智能填充）模式拆两段（§3）：结构分析段（LLM 直连
        # 链路 excel_template_ai._default_llm）必须留在轻容器（计费前提 §7），
        # 仅 openpyxl 渲染段远程
        if op == "fill_template" and (params.get("data") or ctx.data):
            return await self._fill_template_remote(ctx, params)

        route_params = dict(params)
        template_file = route_params.get("template_file")
        if op == "fill_template" and template_file:
            route_params["template_file"] = self._resolve_file(template_file)

        payload = {
            "file_paths": list(ctx.file_paths),
            "content": ctx.content,
            "content_type": ctx.content_type,
            "instruction": ctx.instruction,
            "output_name": ctx.output_name,
            "data": ctx.data,
            "route_params": route_params,
        }
        try:
            return await client.execute(
                tool="excel_process", handler=op, params=payload,
                timeout_seconds=600)
        except HeavyToolBusy as e:
            # busy 透传（§8）：message 已带「稍后重试」引导，代理不做自动立即重试
            logger.warning(f"[ExcelProcess] 重工具服务繁忙 op={op}: {e}")
            return {"success": False, "error": str(e)}
        except HeavyToolUnavailable as e:
            # 中性失败（§8）：不红叉口径，错误细节进日志
            logger.error(f"[ExcelProcess] 重工具服务不可用 op={op}: {e}")
            return {"success": False, "error": "处理未完成，请稍后重试"}

    async def _fill_template_remote(self, ctx: PipelineContext, params: Dict) -> Dict:
        """fill_template 拆分远程路径：本地结构分析（LLM）→ 远程渲染（纯 openpyxl）。"""
        from src.services.heavy_tool_service import client
        from src.services.heavy_tool_service.client import HeavyToolBusy, HeavyToolUnavailable

        template_file = params.get("template_file")
        if template_file:
            try:
                template_path = self._resolve_file(template_file)
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}
        elif ctx.file_paths:
            template_path = ctx.file_paths[0]
        else:
            return {"success": False, "error": "fill_template 需要指定模板（template_file / file_paths）"}

        output_name = params.get("output_name") or ctx.output_name
        data = params.get("data") or ctx.data
        if not (isinstance(data, dict) and isinstance(data.get("rows"), list) and data["rows"]):
            return await self._fill_template_needs_data(
                template_path,
                shape_hint=FILL_TEMPLATE_SHAPE_HINT,
            )

        from src.tools.excel.excel_template_ai import analyze_structure_safe

        analysis = await asyncio.to_thread(analyze_structure_safe, template_path, data)
        if not analysis.get("success"):
            return {"success": False, "error": analysis.get("error")}

        try:
            result = await client.execute(
                tool="excel_process", handler="fill_template_render",
                params={
                    "template_file": template_path,
                    "data": data,
                    "structure": analysis["structure"],
                    "output_name": output_name,
                },
                timeout_seconds=600)
        except HeavyToolBusy as e:
            logger.warning(f"[ExcelProcess] 重工具服务繁忙 fill_template 渲染: {e}")
            return {"success": False, "error": str(e)}
        except HeavyToolUnavailable as e:
            logger.error(f"[ExcelProcess] 重工具服务不可用 fill_template 渲染: {e}")
            return {"success": False, "error": "处理未完成，请稍后重试"}
        if isinstance(result, dict) and not result.get("success"):
            # 渲染业务失败（结构绑定错误等）：失效结构缓存，避免 1h TTL 内
            # 其它调用继续复用同一坏结构（重试自愈能力不能被缓存吃掉）
            from src.tools.excel.excel_template_ai import invalidate_structure_cache
            invalidate_structure_cache(template_path, data)
        return result

    def _normalize_input(
        self,
        *,
        context: Optional[str],
        instruction: Optional[str],
        content: Optional[str],
        content_type: Optional[str],
        output_name: Optional[str],
    ) -> Dict[str, Optional[str]]:
        """统一新旧入参，导出时让执行层只消费表格正文。"""
        normalized_instruction = (instruction or "").strip() or None
        normalized_content = (content or "").strip() or None
        normalized_context = (context or "").strip() or None
        normalized_content_type = (content_type or "auto").strip().lower()
        normalized_output_name = self._safe_output_name(output_name)

        if normalized_context and not normalized_content:
            body = self._extract_data_body(normalized_context, normalized_content_type)
            if body and body != normalized_context:
                normalized_content = body
                if not normalized_instruction:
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

        return {
            "instruction": normalized_instruction,
            "content": normalized_content,
            "content_type": normalized_content_type,
            "output_name": normalized_output_name,
            "route_context": "\n\n".join(route_parts).strip() or None,
        }

    def _get_handler(self, op: str):
        handlers = {
            "read": self._handle_read,
            "to_md": self._handle_to_md,
            "export": self._handle_export,
            "modify": self._handle_modify,
            "format": self._handle_format,
            "fill_template": self._handle_fill_template,
            "list_templates": self._handle_list_templates,
            "merge": self._handle_merge,
            "convert": self._handle_convert,
        }
        return handlers.get(op)

    async def _resolve_task(
        self,
        context: Optional[str],
        file_paths: Optional[List[str]],
        instruction: Optional[str] = None,
        content_type: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict:
        if not context and not file_paths and not data:
            return {"task": "", "error": "缺少 context、file_paths 和 data"}

        deterministic = self._resolve_task_deterministic(
            context,
            file_paths,
            instruction=instruction,
            content_type=content_type,
            data=data,
        )
        if deterministic:
            return deterministic

        # data 无样例附件且无任何指令说明：意图无法确定，不能把空上下文交给
        # LLM 路由随机猜测（曾随机返回 list_templates 导致静默"成功"）
        if data and not context:
            return {
                "task": "",
                "error": "data 填充需要样例附件（file_paths）；如需从数据直接生成 Excel，请通过 instruction/content 描述需求",
            }

        try:
            router = self._get_router()
            return await router.route(context, file_paths)
        except Exception as e:
            logger.opt(exception=True).error(f"[ExcelProcess] LLM 路由异常: {e}")
            return {"task": "", "error": f"路由服务异常: {e}"}

    def _resolve_task_deterministic(
        self,
        context: Optional[str],
        file_paths: Optional[List[str]],
        instruction: Optional[str] = None,
        content_type: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict]:
        """低风险确定性路由，覆盖明确的数据导出 Excel 场景。"""
        # 优先：结构化 data + 样例附件 → 智能模板填充（无需 LLM 路由）
        # 仅当 data 携带非空 rows（fill_with_sample 实际消费的形状）才确定性劫持。
        # 平铺标量 dict（如 {"日期": "...", "意向场景": "..."} 这类键值对）FillData
        # 消费不了，必须交给 LLM 路由识别为 modify/set_cell 等单元格级操作——
        # 2026-09-23 报价单事故：平铺 dict 被劫持后 fill_with_sample 报
        # "data.rows 为空，无需填充"，agent 退回发原模板副本
        if (
            data
            and file_paths
            and isinstance(data, dict)
            and isinstance(data.get("rows"), list)
            and data["rows"]
        ):
            return {
                "task": "fill_template",
                "params": {
                    "data": data,
                    "template_file": file_paths[0],
                    "output_name": self._safe_output_name(self._extract_output_name(context)),
                },
                "reason": "检测到 data + 样例附件，走智能模板填充",
            }

        if not context:
            return None
        intent = instruction or context or ""
        if not self._is_excel_export_instruction(intent):
            return None

        paths = file_paths or []
        if paths:
            first_path = Path(paths[0])
            first_ext = first_path.suffix.lower()
            if first_ext in (".csv", ".json"):
                return {
                    "task": "convert",
                    "params": {
                        "source_format": first_ext.lstrip("."),
                        "target_format": "excel",
                        "output_name": self._safe_output_name(self._extract_output_name(context))
                                       or first_path.with_suffix(".xlsx").name,
                    },
                    "reason": f"检测到 {first_ext} 附件并要求转换为 Excel",
                }

        body = self._extract_data_body(context, content_type)
        data_type = self._detect_data_type_for_export(body, content_type)
        if not data_type:
            return {"task": "export", "params": {"needs_data": True}, "reason": "仅检测到导出意图，缺少表格数据"}

        return {
            "task": "export",
            "params": {
                "data_type": data_type,
                "file_name": self._safe_output_name(self._extract_output_name(context)),
                "sheet_name": "Sheet1",
                "auto_format": True,
            },
            "reason": f"检测到 {data_type} 表格数据并要求导出 Excel",
        }

    def _update_context(self, ctx: PipelineContext, op: str, result: Dict) -> None:
        """根据操作结果更新 pipeline 上下文"""
        if op == "read":
            ctx.read_data = result
        elif op == "to_md":
            ctx.markdown_content = result.get("markdown", "")
            ctx.read_data = {"headers": [], "rows": [], "markdown": result.get("markdown", "")}

        if op in ("export", "modify", "format", "fill_template", "merge", "convert"):
            if result.get("file_path"):
                ctx.file_paths = [result["file_path"]]

    def _merge_results(self, ctx: PipelineContext) -> Dict[str, Any]:
        """合并所有步骤的结果"""
        merged = {"success": True, "steps": len(ctx.results)}

        for r in ctx.results:
            op = r["operation"]
            if op in ("read", "to_md"):
                if r.get("headers"):
                    merged["headers"] = r["headers"]
                    merged["rows"] = r["rows"]
                    merged["row_count"] = r.get("row_count", 0)
                    merged["column_count"] = r.get("column_count", 0)
                    merged["sheets"] = r.get("sheets", [])
                    merged["active_sheet"] = r.get("active_sheet", "")
                if r.get("markdown"):
                    md_text = r["markdown"]
                    if len(md_text) > PREVIEW_LIMIT:
                        # 全文类超限 → 落盘闭环（spec §1.3）：preview + 专属键，
                        # 完整 markdown 可 read/grep 回读；≤5000 字原样返回零变化。
                        # 落盘路径用专属键 markdown_file_path（对齐 pdf 样板），
                        # file_path 只留给产物类操作——多操作串联（如 export,to_md）
                        # 时落盘路径不覆盖交付物路径
                        spill = spill_large_content(md_text, prefix="excel_to_md_", suffix=".md")
                        merged["preview"] = spill["preview"]
                        merged["truncated"] = spill["truncated"]
                        merged["markdown_file_path"] = spill["file_path"]
                        merged["full_size"] = spill["full_size"]
                    else:
                        merged["markdown"] = md_text
                if r.get("content"):
                    merged["content"] = r["content"]
                    merged["total_lines"] = r.get("total_lines", 0)
                    merged["document_info"] = r.get("document_info", {})
                    merged["sheet_count"] = r.get("sheet_count", 0)
                    merged["sheet_names"] = r.get("sheet_names", [])
            elif op in ("export", "modify", "format", "fill_template", "merge", "convert"):
                merged["file_path"] = r.get("file_path", "")
                merged["file_name"] = r.get("file_name", "")
                merged["file_size"] = r.get("file_size", 0)
                if r.get("file_id"):
                    merged["file_id"] = r["file_id"]
                if r.get("download_url"):
                    merged["download_url"] = r["download_url"]
                if op == "fill_template":
                    merged["variables_replaced"] = r.get("variables_replaced", 0)
                    if r.get("rows_rendered") is not None:
                        merged["rows_rendered"] = r["rows_rendered"]
                    if r.get("inferred_structure"):
                        merged["inferred_structure"] = r["inferred_structure"]
                    # 未映射数值行（模板其他档位/区块旧示例）与填充说明必须回给 Agent：
                    # 否则调用方只能再 read 一次才发现残留，触发整表重填（2026-11-18 聊易事故）
                    if r.get("unmapped_numeric_rows"):
                        merged["unmapped_numeric_rows"] = r["unmapped_numeric_rows"]
                    if r.get("message"):
                        merged["message"] = r["message"]
                if op in ("modify", "format"):
                    merged["operations_applied"] = r.get("operations_applied", 0)
                if op == "export":
                    merged["row_count"] = r.get("row_count", 0)
                    merged["sheet_name"] = r.get("sheet_name", "Sheet1")
            elif op == "list_templates":
                merged["templates"] = r.get("templates", [])

        if ctx.file_paths:
            merged["final_file_path"] = ctx.file_paths[0]

        return merged

    # ── 各操作处理器 ──

    async def _handle_read(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.services.excel.legacy import read_tool_data

        if not ctx.file_paths:
            return {"success": False, "error": "read 操作需要 file_paths 参数"}

        try:
            file_path = self._resolve_file(ctx.file_paths[0])
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}

        # openpyxl 读取是重 CPU 同步操作，必须 to_thread，否则 used range 膨胀的
        # 文件（百万空行）会冻结 worker 事件循环（2026-11-05 TPG80509 事故根因）
        return await asyncio.to_thread(read_tool_data, file_path, params)

    async def _handle_to_md(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_to_md import excel_to_markdown

        if not ctx.file_paths:
            return {"success": False, "error": "to_md 操作需要 file_paths 参数"}

        try:
            file_path = self._resolve_file(ctx.file_paths[0])
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}

        return await asyncio.to_thread(
            excel_to_markdown,
            file_path,
            sheet_name=params.get("sheet_name"),
            max_rows=params.get("max_rows", 100),
        )

    async def _handle_export(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_writer import create_excel

        if params.get("needs_data"):
            return {
                "success": False,
                "error": "未提供可导出的表格数据。Agent 需要先将完整的 Markdown表格、CSV 或 JSON数组 放入 content 参数中，再调用本工具导出。不能只传用户意图描述。",
                "needs_data": True,
            }

        # 数据来源优先级：params.data > ctx.content > ctx.context
        data = params.get("data") or ctx.content or ctx.context

        # 检查 context 是否包含实际表格数据（而非纯意图描述）
        if data:
            if isinstance(data, str):
                data = self._extract_data_body(data, params.get("data_type") or ctx.content_type)
                data_type = params.get("data_type") or self._detect_data_type_for_export(data, ctx.content_type)
            else:
                data_type = params.get("data_type") or "dict_list"
            if not data_type or data_type == "markdown":
                data_type = _detect_data_type(data)

            # 当检测结果为 markdown 时，验证是否真的是表格
            if data_type == "markdown" and "|" not in data:
                data = None  # 不是有效表格数据
        else:
            data_type = None

        if not data:
            return {
                "success": False,
                "error": "content/context 中未包含有效的表格数据。Agent 需要先将完整的表格内容（Markdown表格、JSON数组或CSV文本）放入 content 参数中，再调用本工具导出。不能只传用户意图描述。",
                "needs_data": True,
            }

        # JSON 字符串需要先解析为 Python 对象
        if data_type in ("json", "dict_list") and isinstance(data, str):
            import json
            try:
                data = json.loads(data)
                data_type = "dict_list"
            except json.JSONDecodeError:
                return {"success": False, "error": "JSON 数据格式不正确，请检查数据内容"}

        result = await asyncio.to_thread(
            create_excel,
            data=data,
            data_type=data_type,
            file_name=ctx.output_name or self._safe_output_name(params.get("file_name") or params.get("output_name")),
            sheet_name=params.get("sheet_name", "Sheet1"),
            auto_format=params.get("auto_format", True),
        )

        if not result.get("success"):
            return result

        return result

    async def _handle_modify(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_modifier import batch_modify
        from src.tools.excel.excel_lib import ExcelFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "modify 操作需要 file_paths 参数"}

        try:
            file_path = self._resolve_file(ctx.file_paths[0])
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}
        operations = params.get("operations", [])
        if not operations:
            return {"success": False, "error": "modify 操作需要 params.operations 参数"}

        def _run_modify():
            wb, info = ExcelFileHandler.copy_and_open(file_path)
            try:
                result = batch_modify(wb, operations)
                if not result["success"]:
                    return result
                output_name = params.get("output_name") or (Path(file_path).stem + "_modified.xlsx")
                save_result = ExcelFileHandler.save_temp(wb, file_name=output_name)
                save_result["success"] = True
                save_result["operations_applied"] = result["operations_applied"]
                save_result["message"] = f"已完成{result['operations_applied']}项修改操作"
                return save_result
            finally:
                wb.close()

        return await asyncio.to_thread(_run_modify)

    async def _handle_format(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_formatter import batch_format
        from src.tools.excel.excel_lib import ExcelFileHandler

        if not ctx.file_paths:
            return {"success": False, "error": "format 操作需要 file_paths 参数"}

        try:
            file_path = self._resolve_file(ctx.file_paths[0])
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}
        operations = params.get("format_operations") or params.get("operations", [])
        if not operations:
            return {"success": False, "error": "format 操作需要 params.format_operations 参数"}

        def _run_format():
            wb, info = ExcelFileHandler.copy_and_open(file_path)
            try:
                result = batch_format(wb, operations)
                if not result["success"]:
                    return result
                output_name = params.get("output_name") or (Path(file_path).stem + "_formatted.xlsx")
                save_result = ExcelFileHandler.save_temp(wb, file_name=output_name)
                save_result["success"] = True
                save_result["operations_applied"] = result["operations_applied"]
                save_result["message"] = f"已完成{result['operations_applied']}项格式化操作"
                return save_result
            finally:
                wb.close()

        return await asyncio.to_thread(_run_format)

    async def _handle_fill_template(self, ctx: PipelineContext, params: Dict) -> Dict:
        # 确定模板来源：template_file > template_name > 附件
        template_name = params.get("template_name")
        template_file = params.get("template_file")
        if template_file:
            try:
                template_path = self._resolve_file(template_file)
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}
        elif template_name:
            template_path = str(Path("storage/excel_templates") / f"{template_name}.xlsx")
        elif ctx.file_paths:
            try:
                template_path = self._resolve_file(ctx.file_paths[0])
            except FileNotFoundError as e:
                return {"success": False, "error": str(e)}
        else:
            return {"success": False, "error": "fill_template 需要指定模板（template_file / template_name / file_paths）"}

        output_name = params.get("output_name") or ctx.output_name

        # 新路径：结构化 data → 智能模板填充（AI 分析样例结构 + 行数不匹配 + 样式保留）
        data = params.get("data") or ctx.data
        # data 传了但没有可消费的 rows（平铺标量 dict / 仅 meta / rows 空列表）：
        # fill_with_sample 只会硬报 "data.rows 为空"，这里提前拦截并附模板预览引导，
        # agent 一次往返即可改走 modify/set_cell 或补构造 rows 自愈
        if data and not (isinstance(data, dict) and isinstance(data.get("rows"), list) and data["rows"]):
            return await self._fill_template_needs_data(
                template_path,
                shape_hint=FILL_TEMPLATE_SHAPE_HINT,
            )
        if data:
            from src.tools.excel.excel_template_ai import fill_with_sample
            # fill_with_sample 是纯同步重活（含阻塞式 LLM 结构分析与 openpyxl 渲染），
            # 必须丢线程池执行：直接在协程里调用会阻塞事件循环心跳，
            # Gunicorn WORKER_TIMEOUT 到点直接 SIGABRT worker，客户请求无声夭折
            # （2026-08-27 "济南"无回复事故根因）
            return await asyncio.to_thread(
                fill_with_sample,
                template_path, data,
                output_name=output_name,
                output_dir=self._resolve_output_dir(),
            )

        # 旧路径：variables 占位符替换（向后兼容）
        from src.tools.excel.excel_template import fill_template
        variables = params.get("variables", {})
        if not variables:
            return await self._fill_template_needs_data(template_path)

        return await asyncio.to_thread(
            fill_template, template_path,
            variables=variables, output_name=output_name,
        )

    @staticmethod
    async def _fill_template_needs_data(template_path: str, shape_hint: str = "") -> Dict:
        """fill_template 缺 data/variables 的引导兜底：附模板内容预览返回 needs_data。

        生产实证（tenant_aa3c4ef6c4f3 tr_4a28eb2429a84dbd）：调用方首拍常只传
        instruction + 模板附件，干报错后 Agent 需额外一次"读模板"往返才能构造
        data 自愈（报错→to_md→带 data 重试，共 3 次工具调用）。这里把模板预览
        直接附在引导错误里，Agent 一次往返即可拿到"模板长什么样 + data 怎么传"。

        shape_hint：data 形状不符（有 data 但无有效 rows）时的针对性引导，
        区别于"完全没传 data"的首次引导。
        """
        preview = ""
        try:
            from src.tools.excel.excel_to_md import excel_to_markdown
            md = await asyncio.to_thread(excel_to_markdown, template_path, max_rows=40)
            raw = md.get("markdown") or ""
            if len(raw) > 4000:
                preview = raw[:4000] + "\n...(预览过长已截断，完整内容可先调用 to_md 读取)"
            else:
                preview = raw
        except Exception as e:
            logger.warning(f"[ExcelProcess] fill_template 引导兜底：模板预览生成失败: {e}")
        if preview:
            hint = "模板当前内容见 template_preview，按其字段构造 data。"
        else:
            hint = '模板预览不可用，可先调用本工具读取模板内容（instruction="读取该模板内容"）后再构造 data。'
        if shape_hint:
            hint = f"{shape_hint}{hint}"
        return {
            "success": False,
            "needs_data": True,
            "error": (
                "fill_template 需要 data（智能填充）或 variables（占位符替换）。"
                "请把要填入模板的数据以 data 参数传入后再调用："
                '形如 {"title":"大标题", "meta":{"日期":"...", ...}, '
                '"rows":[{"列名":"值", ...}, ...], "totals":{"grand_total": 123}}，'
                "所有值必须是标量（str/int/float/bool），不要把数据写进 instruction。"
                + hint
            ),
            "template_preview": preview,
        }

    async def _handle_list_templates(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_template import list_templates
        templates = await asyncio.to_thread(list_templates)
        return {"success": True, "templates": templates}

    async def _handle_merge(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_writer import merge_files

        if not ctx.file_paths or len(ctx.file_paths) < 2:
            return {"success": False, "error": "merge 操作需要 file_paths 中包含至少 2 个文件"}

        try:
            resolved_paths = [self._resolve_file(fp) for fp in ctx.file_paths]
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}

        result = await asyncio.to_thread(
            merge_files,
            resolved_paths,
            output_name=params.get("output_name"),
            merge_mode=params.get("merge_mode", "sheets"),
        )

        if not result.get("success"):
            return result

        return result

    async def _handle_convert(self, ctx: PipelineContext, params: Dict) -> Dict:
        from src.tools.excel.excel_writer import convert_format

        if not ctx.file_paths:
            return {"success": False, "error": "convert 操作需要 file_paths 参数"}

        try:
            file_path = self._resolve_file(ctx.file_paths[0])
        except FileNotFoundError as e:
            return {"success": False, "error": str(e)}
        target_format = params.get("target_format", "xlsx")

        result = await asyncio.to_thread(
            convert_format,
            file_path,
            target_format=target_format,
            output_name=ctx.output_name or self._safe_output_name(params.get("output_name")),
        )

        if not result.get("success"):
            return result

        return result

    @staticmethod
    def _is_excel_export_instruction(text: str) -> bool:
        if not text:
            return False
        return bool(re.search(
            r"(导出|生成|创建|制作|转成|转换|保存).{0,30}(Excel|excel|xlsx|电子表格|表格文件)|"
            r"(Markdown|markdown|CSV|csv|JSON|json|表格).{0,30}(转|转换|导出|生成).{0,20}(Excel|excel|xlsx)",
            text,
            re.IGNORECASE,
        ))

    @staticmethod
    def _has_markdown_table(text: str) -> bool:
        table_lines = [
            line.strip()
            for line in (text or "").splitlines()
            if line.strip().startswith("|") and line.strip().endswith("|")
        ]
        if len(table_lines) < 2:
            return False
        return any(re.match(r"^\|[\s\-:|]+\|$", line) for line in table_lines)

    def _detect_data_type_for_export(self, text: str, content_type: Optional[str] = None) -> str:
        normalized_type = (content_type or "").lower()
        if normalized_type in ("markdown", "md", "csv", "json"):
            return "markdown" if normalized_type == "md" else normalized_type
        return _detect_data_type(text)

    def _extract_data_body(self, text: str, content_type: Optional[str] = None) -> str:
        if not text:
            return ""

        stripped = text.strip()
        normalized_type = (content_type or "").lower()
        if normalized_type in ("json",) or stripped.startswith("[") or stripped.startswith("{"):
            return self._extract_json_body(stripped)
        if normalized_type == "csv":
            return self._extract_csv_body(stripped)
        if self._has_markdown_table(stripped):
            return self._extract_markdown_table_body(stripped)
        if "," in stripped and "\n" in stripped:
            return self._extract_csv_body(stripped)
        return stripped

    @staticmethod
    def _extract_markdown_table_body(text: str) -> str:
        lines = text.strip().splitlines()
        first_table_idx = None
        for idx, line in enumerate(lines):
            s = line.strip()
            if s.startswith("|") and s.endswith("|"):
                first_table_idx = idx
                break
        if first_table_idx is None or first_table_idx == 0:
            return text.strip()

        prefix = "\n".join(lines[:first_table_idx]).strip()
        instruction_re = re.compile(
            r"(导出|生成|创建|制作|转成|转换|保存).{0,30}(Excel|excel|xlsx|电子表格|表格文件)|"
            r"(以下|下面).{0,20}(表格|数据|内容|Markdown|markdown)",
            re.IGNORECASE,
        )
        if instruction_re.search(prefix):
            return "\n".join(lines[first_table_idx:]).strip()
        return text.strip()

    @staticmethod
    def _extract_csv_body(text: str) -> str:
        lines = text.strip().splitlines()
        first_csv_idx = None
        for idx, line in enumerate(lines):
            if "," in line and not re.search(r"(导出|生成|创建|转换|保存).{0,30}(Excel|excel|xlsx)", line, re.IGNORECASE):
                first_csv_idx = idx
                break
        if first_csv_idx is None or first_csv_idx == 0:
            return text.strip()
        return "\n".join(lines[first_csv_idx:]).strip()

    @staticmethod
    def _extract_json_body(text: str) -> str:
        start_candidates = [idx for idx in (text.find("["), text.find("{")) if idx >= 0]
        if not start_candidates:
            return text.strip()
        start = min(start_candidates)
        return text[start:].strip()

    @staticmethod
    def _extract_output_name(text: Optional[str]) -> Optional[str]:
        match = re.search(r"([\w\u4e00-\u9fff（）()《》+_\- ]+\.xlsx)", text or "")
        if match:
            return match.group(1).strip()
        return None

    @staticmethod
    def _safe_file_stem(title: str) -> str:
        stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "", title).strip(" .")
        return stem[:80] or "excel_export"

    @classmethod
    def _safe_output_name(cls, output_name: Optional[str]) -> Optional[str]:
        if not output_name:
            return None
        name = output_name.replace("\\", "/").split("/")[-1].strip()
        if name.lower().endswith(".xlsx"):
            name = name[:-5]
        return f"{cls._safe_file_stem(name)}.xlsx"


def _detect_data_type(text: str) -> str:
    """自动检测文本数据的格式类型"""
    stripped = text.strip()
    if stripped.startswith("[") or stripped.startswith("{"):
        return "json"
    if "|" in stripped and stripped.count("|") >= 2:
        return "markdown"
    if "," in stripped and "\n" in stripped:
        return "csv"
    return "markdown"
