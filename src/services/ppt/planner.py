"""
PPT LLM 内容规划器

调用 LLM 将用户输入（主题/大纲/Markdown）转化为结构化的 PPT 大纲 JSON。
"""

import json
import re
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, List, Optional

from loguru import logger

from src.services.ppt.layout_registry import LAYOUT_IDS
from src.services.ppt.models import PptPlanningUnavailable
from src.services.ppt.themes import format_theme_catalog

if TYPE_CHECKING:
    from src.services.ppt.image_assets import ImageAsset

_LAYOUT_LIST = "/".join(LAYOUT_IDS)
_THEME_CATALOG = format_theme_catalog()

SYSTEM_PROMPT = f"""你是一个专业的PPT内容规划师。根据用户输入生成结构化PPT大纲。

硬性规则：
1. 每页只输出 layout id，必须从以下选择：{_LAYOUT_LIST}
2. 禁止输出 x/y/w/h/left/top/width/height 等绝对坐标或任何排版参数
3. 封面页必须有 title 和 subtitle
4. 目录页必须列出所有 section
5. 每 3-5 个内容页之间插入一个 section 分隔页
6. 最后必须是 summary 总结页
7. 标题不超过 20 字；单条文本不超过 30 字
8. bullets/timeline 不超过5项，stat/comparison/image/summary每组不超过4项
9. chart 不超过8个分类，table 每页不超过8行（含表头）
10. 内容放不下时主动拆成多页，不缩小字号、不添加坐标
11. image 页的 image_path 必须原样取自「可用图片资源」清单中的路径，不得编造或修改
12. 所选布局的必备槽位必须填真实内容：comparison 必须有 left/right（各含 title+items）、
    chart 必须有 labels+series、table 必须有 rows——缺槽位会被渲染层拒绝

数据和业务依据：
- 原始观测、时间范围、单位和明确来源优先。上游大纲的概括或次数与原值冲突时，用原值纠正各页标题、要点和总结。
- 每个环比、同比或前后变化都要能指明本期和真实的比较基期。仅有 N 个相邻观测且缺期初之前的数据时，只有 N−1 个相邻变化。首个观测只作为基线；表中把它的变化留空或标为“无基期”。逐项核对方向、增量和次数，再写结论。
- 趋势页标题和摘要优先说清起点、终点与方向。若写相邻变化次数，按具有真实基期的行数计算，再逐页核对标题、导语和总结与数据表一致。区间增减用写明的起止期计算；若跨出区间取基期，同时标明该基期。
- 逐条保留业务材料中的行动、责任人、汇报对象、时间与期限、触发条件和证据。拆成多页时仍保留这些字段，并使读者知道它们属于哪个事项。

布局与数据槽位：
- cover: 封面页（title, subtitle, presenter, date）
- toc: 目录页（sections 列表，每项有 number 和 title）
- section: 章节分隔页（number, title, intro）
- bullets: 要点列表（points 数组）
- stat: 数据亮点（stats 数组，每项 value/label/trend）
- chart: 图表（chart 对象，含 type/labels/series）
- comparison: 左右对比（left/right 对象，各含 title + items）
- timeline: 时间线（points 数组）
- table: 表格（rows 二维数组，首行为表头）
- image: 图片页（image_path + caption + points）
- summary: 总结页（takeaways + next_steps + contact）

主题选择（从以下 id 中选最贴合内容气质的一个，写入 theme 字段）：
{_THEME_CATALOG}

输出严格 JSON，不包含 markdown 代码块，不输出 type 和坐标：
{{"title":"PPT标题","theme":"theme_id","slides":[...]}}"""


AUTO_SYSTEM_PROMPT = SYSTEM_PROMPT.replace(
    "4. 目录页必须列出所有 section",
    "4. 短简报无需目录，较长汇报才列出章节",
).replace(
    "5. 每 3-5 个内容页之间插入一个 section 分隔页",
    "5. 只在叙事需要时插入 section；短稿封面后可直接进入结论",
).replace(
    "7. 标题不超过 20 字；单条文本不超过 30 字",
    "7. 页标题用不超过 20 字的可验证判断；要点过长时按句意分页，并保留事实、单位和来源",
) + """

无模板制作与材料约束：
- 根据目的和受众确定每页结论及依据。仅有题目时写方法、行动和决策要点，不编企业业绩、案例、客户或具体数值。
- 有真实时序用原生 line chart，有数值分类对比用 bar chart，需查精确值用 table。单位放 chart/table 页的 unit，输入给出的出处原文放 source；没有给出处时省略 source。
- 缺数字时选 bullets、comparison 或 timeline，不填零值、示例值、占位词。为同一份稿固定主题。
- 长大纲逐条保留业务要求、责任人与汇报对象、期限、证据及图注。必要时拆成多页，可以按事项引用原文。核对每条必需信息至少在一页完整表达。
- 图片页保留图注，并用用户材料说明图片支撑什么结论。尾页给出已提供的行动、责任或决策。"""


class PPTPlanner:
    """调用入口提供的模型，并用同一入口的回调记录用量。"""

    def __init__(
        self, get_gateway: Callable[[], Any], record_usage: Callable[..., None], *,
        before_planning: Callable[[], Awaitable[None]] | None = None,
    ):
        self._get_gateway = get_gateway
        self._record_usage = record_usage
        self._before_planning = before_planning

    async def plan_from_topic(self, topic: str, slide_count: Optional[int] = None,
                              theme_id: Optional[str] = None,
                              images: Optional[List["ImageAsset"]] = None,
                              *, instruction: str | None = None) -> Dict[str, Any]:
        """从主题生成大纲。"""
        prompt = f"请为以下主题生成一份PPT大纲：{topic}"
        if instruction:
            prompt += f"\n制作目的与受众：{instruction}"
        if slide_count:
            prompt += f"\n期望页数：约{slide_count}页"
        if theme_id:
            prompt += f"\n指定主题 id：{theme_id}"
        if images:
            from src.services.ppt.image_assets import format_image_resources
            prompt += f"\n\n{format_image_resources(images)}"

        return await self._call_llm(prompt, AUTO_SYSTEM_PROMPT)

    async def plan_from_content(self, content: str,
                                theme_id: Optional[str] = None,
                                images: Optional[List["ImageAsset"]] = None,
                                *, instruction: str | None = None, auto: bool = False) -> Dict[str, Any]:
        """从 Markdown 内容生成大纲。"""
        prompt = f"请将以下内容转换为PPT大纲：\n\n{content}"
        if instruction:
            prompt += f"\n\n制作目的与受众：{instruction}"
        if theme_id:
            prompt += f"\n指定主题 id：{theme_id}"
        if images:
            from src.services.ppt.image_assets import format_image_resources
            prompt += f"\n\n{format_image_resources(images)}"

        return await self._call_llm(prompt, AUTO_SYSTEM_PROMPT if auto else SYSTEM_PROMPT)

    async def _call_llm(self, prompt: str, system_prompt: str) -> Dict[str, Any]:
        """调用 LLM 并解析 JSON 结果。"""
        if self._before_planning is not None:
            await self._before_planning()
        gateway = self._get_gateway()

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]

        try:
            response = await gateway.chat(
                messages=messages,
                temperature=0.3,
                # 大纲规划走主链路思考提升质量；不显式传 max_tokens——硬上限会被
                # 思考烧穿致 content 空（2026-09 生产事故模式），由网关按模型配置
                # 取官方上限（qwen3.8-flash=131072）
            )

            self._record_usage(
                response.get("usage") if isinstance(response, dict) else None,
                source="ppt_planner",
                model=gateway.get_model_name(),
            )

            content = response.get("content", "")
            return self._parse_json(content)

        except PptPlanningUnavailable:
            raise
        except Exception as first_err:
            # 失败重试：关思考 + 仍不设 max_tokens 硬上限（推理已完成，
            # 重试只为直接产出结论；原样重试会复现思考烧穿）
            logger.warning(f"[PPTPlanner] LLM 首次调用失败，关思考重试: {type(first_err).__name__}")
            try:
                from src.llm.gateway import _lite_thinking_off_params
                response = await gateway.chat(
                    messages=messages,
                    temperature=0.3,
                    **_lite_thinking_off_params(gateway.get_provider_name()),
                )

                self._record_usage(
                    response.get("usage") if isinstance(response, dict) else None,
                    source="ppt_planner_retry",
                    model=gateway.get_model_name(),
                )

                content = response.get("content", "")
                return self._parse_json(content)
            except PptPlanningUnavailable:
                raise
            except Exception as e:
                logger.error(f"[PPTPlanner] LLM 调用失败（含关思考重试）: {type(e).__name__}")
                return {"error": "LLM 规划失败，请稍后重试"}

    def _parse_json(self, text: str) -> Dict[str, Any]:
        """从 LLM 输出中提取 JSON。"""
        # 去除可能的 markdown 代码块标记
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```\w*\n?", "", text)
            text = re.sub(r"\n?```$", "", text)
        text = text.strip()

        try:
            plan = json.loads(text)
        except json.JSONDecodeError:
            # 尝试提取 JSON 对象
            match = re.search(r"\{[\s\S]*\}", text)
            if match:
                try:
                    plan = json.loads(match.group())
                except json.JSONDecodeError as e:
                    return {"error": f"JSON 解析失败: {e}"}
            else:
                return {"error": "LLM 输出中未找到有效 JSON"}

        # 基础校验
        if "slides" not in plan:
            return {"error": "大纲缺少 slides 字段"}
        if not isinstance(plan["slides"], list):
            return {"error": "slides 字段必须为数组"}

        return self._sanitize_plan(plan)

    @staticmethod
    def _sanitize_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
        """Remove layout freedom and normalize legacy planner output deterministically."""
        warnings = [
            str(item) for item in plan.get("warnings", [])
            if isinstance(item, str) and item.strip()
        ]
        sanitized_slides = []
        legacy_layouts = {"content": "bullets"}
        coordinate_keys = {"x", "y", "w", "h", "left", "top", "width", "height", "position"}
        for index, raw_slide in enumerate(plan["slides"], start=1):
            slide = dict(raw_slide) if isinstance(raw_slide, dict) else {}
            legacy_type = str(slide.pop("type", "")).lower()
            layout = str(slide.get("layout") or legacy_layouts.get(legacy_type) or legacy_type).lower()
            if layout not in LAYOUT_IDS:
                warnings.append(
                    f"slide[{index}] layout '{layout or 'missing'}' replaced with 'bullets'"
                )
                layout = "bullets"
            removed = coordinate_keys.intersection(slide)
            if layout == "comparison" and isinstance(slide.get("left"), dict):
                removed.discard("left")
            for key in removed:
                slide.pop(key, None)
            if removed:
                warnings.append(
                    f"slide[{index}] removed forbidden positioning fields: {','.join(sorted(removed))}"
                )
            slide["layout"] = layout
            sanitized_slides.append(slide)
        result = dict(plan)
        result["slides"] = sanitized_slides
        if warnings:
            result["warnings"] = warnings
        else:
            result.pop("warnings", None)
        return result
