"""
数据分析 - Schema 提取器

使用 LLM 从表格/数据库表信息中提取语义化的表结构描述。
"""

import json
import re
from typing import Any, Dict, List, Optional

from loguru import logger

from src.config.settings import settings
from src.llm.gateway import LLMGateway
from src.services.locale_resolver import locale_display_name
from src.tools.context import resolve_llm_gateway


# Schema 提取的系统提示词
_SCHEMA_SYSTEM_PROMPT = """你是一个数据库表结构分析专家。你的任务是分析表格数据，生成语义化的表结构描述。

你必须严格按照指定的 JSON 格式输出，不要输出任何其他内容。"""

# semantic_name_source 的合法取值（设计 4.4 / 4.5）
_VALID_SEMANTIC_NAME_SOURCES = ("comment", "header", "sample", "none")

_SCHEMA_USER_PROMPT_TEMPLATE = """请分析以下表格数据，生成表结构描述。

表名提示: {table_name_hint}
{table_comment_section}{columns_section}
推断类型: {data_types}

采样数据（前几行）:
{sample_data_str}

请严格按照以下 JSON 格式输出（不要包含 markdown 代码块标记）:
{{
    "table_name": "推荐的英文表名（蛇形命名法）",
    "description": "表的描述（一句话说明这张表的用途）",
    "columns": [
        {{
            "name": "原始列名",
            "semantic_name": "给人看的名称",
            "semantic_name_source": "semantic_name 的推断依据: comment/header/sample/none",
            "data_type": "推断的数据类型: text/integer/decimal/date/boolean",
            "description": "列的描述（说明这列存什么数据）",
            "enum_values": [],
            "sample_values": ["样例值1", "样例值2"]
        }}
    ]
}}

规则:
1. 语言要求：所有由你生成的文字（semantic_name、description、枚举值的含义、表的 description）必须使用「{language_name}」书写；列名、字段注释、表注释、样例值是原始数据，保持原样，不要翻译。
2. table_name 要能体现数据含义，使用英文蛇形命名法（如 customer_orders）。
3. semantic_name 是给人看的名称，不要求英文蛇形命名。按「字段说明 → 列名加样例值 → 原始列名」的顺序判断：有字段说明的，从说明里提炼名称；没有字段说明的，按列名和样例值推断；都判断不出的，填原始列名，不硬猜。表格文件来源：表头已经是「{language_name}」且能看懂的，semantic_name 沿用表头；表头是其他语言、缩写或代号的，按表头含义和样例值给出「{language_name}」的名称。
4. semantic_name_source 标注 semantic_name 的推断依据：comment（依据字段说明）/ header（依据表头或列名本身）/ sample（依据列名加样例值推断）/ none（判断不出，保留原始列名）。
5. description：有字段说明的照搬说明原文；没有字段说明的，按列名和样例值用「{language_name}」写一句，写不出留空。
6. 表的 description：有表注释的照搬表注释原文；没有表注释的用「{language_name}」写一句，写不出留空。
7. enum_values 是字符串数组：
   - 字段说明里写明了取值和含义的，全部提取，值和含义成对写成「值=含义」，值保持原样，含义用「{language_name}」；含义与值相同时只写值（如「仅退款」）。
   - 字段说明只列了取值、没写含义的，不要提取，留给用户在审核页补充。
   - 字段说明没写、样例值里明显只有少数几种取值的，列出样例里出现过的取值。
   - 其余情况留空，不要猜测。
8. sample_values 从采样数据中取 2-3 个代表性值。
9. data_type 取 text/integer/decimal/date/boolean 之一。
10. 如果某列看起来是主键或唯一标识，在 description 中说明。"""

# 关系推断的提示词
_RELATION_SYSTEM_PROMPT = """你是一个数据库关系分析专家。你的任务是分析多个表的结构，推断它们之间可能存在的关联关系。

你必须严格按照指定的 JSON 格式输出，不要输出任何其他内容。"""

_RELATION_USER_PROMPT_TEMPLATE = """请分析以下表结构，推断它们之间的关联关系。

表结构:
{schemas_str}

请严格按照以下 JSON 数组格式输出（不要包含 markdown 代码块标记）:
[
    {{
        "from_table": "源表名",
        "from_column": "源表列名",
        "to_table": "目标表名",
        "to_column": "目标表列名",
        "relation_type": "关系类型: one_to_one / one_to_many / many_to_one / many_to_many",
        "description": "关系描述"
    }}
]

推断依据:
1. 列名相同或相似（如 user_id / user_id）
2. 列名是另一张表名+_id 的模式
3. 语义上存在引用关系
4. 如果没有明显关系，返回空数组 []

注意: 只输出有较高可信度的关系，不要猜测不确定的关系。"""


def _normalize_text(value: Any) -> str:
    """LLM 返回的文本字段规整：None 按缺失处理，非字符串转字符串"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _normalize_enum_values(value: Any) -> List[str]:
    """enum_values 统一成非空字符串数组：非字符串项转字符串，去首尾空白，丢弃空项"""
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        text = _normalize_text(item).strip()
        if text:
            result.append(text)
    return result


def _fallback_sample_values(col_index: int, sample_data: List[List]) -> List[str]:
    """回退样例值：取该列前 3 行非 None 值的字符串形式"""
    sample_values = []
    for row in sample_data[:3]:
        if col_index < len(row) and row[col_index] is not None:
            sample_values.append(str(row[col_index]))
    return sample_values[:3]


def _build_fallback_column(
    col_name: str,
    col_index: int,
    data_types: Dict[str, Any],
    sample_data: List[List],
    comment: str = "",
) -> Dict[str, Any]:
    """单列回退定义（LLM 整体失败与逐列补漏共用）"""
    return {
        "name": col_name,
        "semantic_name": col_name,
        "data_type": data_types.get(col_name, "text"),
        "description": comment,
        "enum_values": [],
        "sample_values": _fallback_sample_values(col_index, sample_data),
    }


class SchemaExtractor:
    """Schema 提取器"""

    def __init__(self):
        self._gateway = None

    def _get_gateway(self) -> LLMGateway:
        """延迟初始化 LLM Gateway；优先用执行上下文中的 agent gateway（含子智能体 model_code 覆盖）"""
        if self._gateway is None:
            self._gateway = LLMGateway()
        return resolve_llm_gateway(self._gateway)

    async def extract_schema(
        self,
        sheet_info: Dict[str, Any],
        table_name_hint: str = "",
        locale: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        从 sheet/表信息中提取语义化 schema。

        Args:
            sheet_info: 包含 sheet_name, columns, sample_data, data_types 的字典；
                可选 table_comment（表注释原文）、column_comments（列名 → 字段注释原文）
            table_name_hint: 表名提示
            locale: AI 生成文字的目标语言（租户默认语言），由调用方传入；
                None 按 DEFAULT_LOCALE（zh-CN）处理

        Returns:
            {
                "table_name": str,
                "description": str,
                "columns": [
                    {
                        "name": str,
                        "semantic_name": str,
                        "data_type": str,
                        "description": str,
                        "enum_values": list,
                        "sample_values": list,
                    }
                ],
                "source_meta": {
                    "table_comment": str,
                    "columns": [{"name": str, "semantic_name_source": str}],
                },
            }
        """
        columns = sheet_info.get("columns", [])
        data_types = sheet_info.get("data_types", {})
        sample_data = sheet_info.get("sample_data", [])
        table_comment = _normalize_text(sheet_info.get("table_comment"))

        # 字段注释只保留输入列的（键为列名）
        column_comments: Dict[str, str] = {}
        raw_comments = sheet_info.get("column_comments")
        if isinstance(raw_comments, dict):
            for col in columns:
                if raw_comments.get(col) is not None:
                    column_comments[col] = _normalize_text(raw_comments[col])

        # 格式化采样数据
        sample_data_str = self._format_sample_data(sample_data, columns)

        # 有注释的列逐行带上注释，没有则维持原有逗号列表
        if column_comments:
            col_lines = []
            for col in columns:
                comment = column_comments.get(col)
                col_lines.append(f"- {col}: {comment}" if comment else f"- {col}")
            columns_section = "列名与字段说明:\n" + "\n".join(col_lines)
        else:
            columns_section = "列名: " + ", ".join(str(c) for c in columns)
        table_comment_section = f"表注释: {table_comment}\n" if table_comment else ""

        user_prompt = _SCHEMA_USER_PROMPT_TEMPLATE.format(
            table_name_hint=table_name_hint or sheet_info.get("sheet_name", ""),
            table_comment_section=table_comment_section,
            columns_section=columns_section,
            data_types=json.dumps(data_types, ensure_ascii=False),
            sample_data_str=sample_data_str,
            language_name=locale_display_name(locale),
        )

        try:
            gateway = self._get_gateway()
            response = await gateway.chat_no_thinking(
                messages=[
                    {"role": "system", "content": _SCHEMA_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.3,
                max_tokens=4096,
            )

            from src.services.session_record import record_background_llm_usage
            record_background_llm_usage(
                response.get("usage") if isinstance(response, dict) else None,
                source="schema_extract",
                model=gateway.get_model_name(),  # chat_no_thinking 沿用主链路模型，按主模型单价计费
            )

            content = response.get("content", "")
            schema = self._parse_json_response(content)

            if isinstance(schema, dict):
                return self._normalize_llm_schema(
                    schema, columns, data_types, sample_data,
                    table_name_hint or sheet_info.get("sheet_name", ""),
                    table_comment, column_comments,
                )

        except Exception as e:
            logger.opt(exception=True).error(f"LLM schema 提取失败: {e}")

        # LLM 失败时返回基础 schema（best-effort）
        return self._build_fallback_schema(
            sheet_info, table_name_hint,
            table_comment=table_comment, column_comments=column_comments,
        )

    async def infer_relations(self, schemas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        推断多个表之间的关联关系。

        Args:
            schemas: 多个表的 schema 列表

        Returns:
            关联关系列表
        """
        if len(schemas) < 2:
            return []

        # 构建 schema 描述文本
        schemas_str = self._format_schemas_for_relation(schemas)

        user_prompt = _RELATION_USER_PROMPT_TEMPLATE.format(
            schemas_str=schemas_str,
        )

        try:
            gateway = self._get_gateway()
            response = await gateway.chat_no_thinking(
                messages=[
                    {"role": "system", "content": _RELATION_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.3,
                max_tokens=4096,
            )

            from src.services.session_record import record_background_llm_usage
            record_background_llm_usage(
                response.get("usage") if isinstance(response, dict) else None,
                source="schema_infer_relations",
                model=gateway.get_model_name(),  # chat_no_thinking 沿用主链路模型，按主模型单价计费
            )

            content = response.get("content", "")
            relations = self._parse_json_response(content)

            if isinstance(relations, list):
                return relations
            if isinstance(relations, dict) and "relations" in relations:
                return relations["relations"]

        except Exception as e:
            logger.opt(exception=True).error(f"LLM 关系推断失败: {e}")

        return []

    def _parse_json_response(self, content: str) -> Any:
        """
        从 LLM 响应中解析 JSON。

        处理可能的格式问题：markdown 代码块、多余文本等。
        """
        if not content:
            return None

        # 去除 markdown 代码块标记
        content = re.sub(r"```(?:json)?\s*", "", content)
        content = re.sub(r"```\s*", "", content)
        content = content.strip()

        # 尝试直接解析
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass

        # 尝试提取 JSON 对象
        match = re.search(r"\{[\s\S]*\}", content)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        # 尝试提取 JSON 数组
        match = re.search(r"\[[\s\S]*\]", content)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        logger.warning(f"无法解析 LLM 返回的 JSON: {content[:200]}")
        return None

    def _format_sample_data(
        self, sample_data: List[List], columns: List[str]
    ) -> str:
        """格式化采样数据为文本"""
        if not sample_data:
            return "（无数据）"

        lines = []
        for i, row in enumerate(sample_data[:10]):
            row_parts = []
            for j, val in enumerate(row):
                col_name = columns[j] if j < len(columns) else f"col_{j}"
                row_parts.append(f"{col_name}={val}")
            lines.append(f"行{i + 1}: {', '.join(row_parts)}")

        return "\n".join(lines)

    def _format_schemas_for_relation(self, schemas: List[Dict]) -> str:
        """格式化多个 schema 用于关系推断"""
        parts = []
        for schema in schemas:
            table_name = schema.get("table_name", "unknown")
            description = schema.get("description", "")
            columns = schema.get("columns", [])

            col_lines = []
            for col in columns:
                col_line = f"    - {col.get('name', '')}"
                semantic = col.get("semantic_name", "")
                if semantic:
                    col_line += f" ({semantic})"
                col_line += f": {col.get('data_type', 'text')}"
                col_desc = col.get("description", "")
                if col_desc:
                    col_line += f" — {col_desc}"
                col_lines.append(col_line)

            part = f"表: {table_name}\n描述: {description}\n列:\n" + "\n".join(col_lines)
            parts.append(part)

        return "\n\n".join(parts)

    def _normalize_llm_schema(
        self,
        schema: Dict[str, Any],
        columns: List[str],
        data_types: Dict[str, Any],
        sample_data: List[List],
        table_name_hint: str,
        table_comment: str,
        column_comments: Dict[str, str],
    ) -> Dict[str, Any]:
        """按输入列对齐整理 LLM 结果：漏列补回退、多列丢弃、来源推导、注释原文覆盖"""
        default_table_name = table_name_hint or "unknown"

        # 按列名索引 LLM 结果（首个同名条目生效），不在输入里的列丢弃
        llm_columns: Dict[str, Dict[str, Any]] = {}
        raw_columns = schema.get("columns")
        if isinstance(raw_columns, list):
            for item in raw_columns:
                if not isinstance(item, dict):
                    continue
                name = _normalize_text(item.get("name")).strip()
                if name in columns and name not in llm_columns:
                    llm_columns[name] = item

        col_defs = []
        source_rows = []
        for idx, col_name in enumerate(columns):
            comment = column_comments.get(col_name, "")
            item = llm_columns.get(col_name)
            if item is None:
                # LLM 漏掉的列按回退规则补上
                col_defs.append(
                    _build_fallback_column(col_name, idx, data_types, sample_data, comment)
                )
                source_rows.append({"name": col_name, "semantic_name_source": "none"})
                continue

            semantic_name = _normalize_text(item.get("semantic_name")).strip()
            if not semantic_name:
                semantic_name = col_name
                source = "none"
            else:
                source = item.get("semantic_name_source")
                if source not in _VALID_SEMANTIC_NAME_SOURCES:
                    # LLM 没给或给了别的值时按注释/列名推导
                    if comment and semantic_name != col_name:
                        source = "comment"
                    elif semantic_name == col_name:
                        source = "none"
                    else:
                        source = "header"
            # none 的含义是「保留原始列名」：LLM 可能标 none 却给了编造名称，强制回列名
            if source == "none":
                semantic_name = col_name

            data_type = _normalize_text(item.get("data_type")).strip() or data_types.get(col_name, "text")
            # 有字段注释的列，说明一律用注释原文（覆盖 LLM 改写或翻译的版本）
            description = comment if comment else _normalize_text(item.get("description")).strip()
            sample_values = item.get("sample_values")
            if not isinstance(sample_values, list):
                sample_values = _fallback_sample_values(idx, sample_data)

            col_defs.append({
                "name": col_name,
                "semantic_name": semantic_name,
                "data_type": data_type,
                "description": description,
                "enum_values": _normalize_enum_values(item.get("enum_values")),
                "sample_values": sample_values,
            })
            source_rows.append({"name": col_name, "semantic_name_source": source})

        table_name = _normalize_text(schema.get("table_name")).strip() or default_table_name
        # 有表注释时 description 用表注释原文
        description = table_comment if table_comment else _normalize_text(schema.get("description")).strip()

        return {
            "table_name": table_name,
            "description": description,
            "columns": col_defs,
            "source_meta": {
                "table_comment": table_comment,
                "columns": source_rows,
            },
        }

    def _build_fallback_schema(
        self,
        sheet_info: Dict,
        table_name_hint: str,
        table_comment: str = "",
        column_comments: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """LLM 失败时构建基础 schema：注释原文直接带上，来源全部记 none"""
        columns = sheet_info.get("columns", [])
        data_types = sheet_info.get("data_types", {})
        sample_data = sheet_info.get("sample_data", [])
        column_comments = column_comments or {}

        col_defs = []
        for idx, col_name in enumerate(columns):
            col_defs.append(_build_fallback_column(
                col_name, idx, data_types, sample_data,
                column_comments.get(col_name, ""),
            ))

        return {
            "table_name": table_name_hint or sheet_info.get("sheet_name", "unknown"),
            "description": table_comment,
            "columns": col_defs,
            "source_meta": {
                "table_comment": table_comment,
                "columns": [
                    {"name": col_name, "semantic_name_source": "none"}
                    for col_name in columns
                ],
            },
        }
