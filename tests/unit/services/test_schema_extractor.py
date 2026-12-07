"""SchemaExtractor 表结构推断规则测试（数据源导入优化设计 4.4）

覆盖：表注释/字段注释进提示词、输出语言规则（locale）、LLM 结果按输入列
对齐整理（补漏列、丢多余列、来源推导、注释原文覆盖、枚举值规整）、
LLM 失败时带 source_meta 的整体回退。
"""

import json
from unittest.mock import patch

import pytest

from src.services.data_analysis.schema_extractor import SchemaExtractor

pytestmark = [pytest.mark.tools, pytest.mark.unit]


def _llm_json(columns, table_name="order_items", description="AI 写的表描述"):
    return json.dumps(
        {"table_name": table_name, "description": description, "columns": columns},
        ensure_ascii=False,
    )


def _column(name, **overrides):
    col = {
        "name": name,
        "semantic_name": name,
        "data_type": "text",
        "description": "",
        "enum_values": [],
        "sample_values": [],
    }
    col.update(overrides)
    return col


class _StubGateway:
    """记录 chat_no_thinking 入参、返回预设内容的 gateway stub"""

    def __init__(self, content="", error=None):
        self.calls = []
        self._content = content
        self._error = error

    def get_model_name(self):
        return "stub-model"

    async def chat_no_thinking(self, messages=None, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if self._error is not None:
            raise self._error
        return {"content": self._content, "usage": None}


def _sheet_info(**overrides):
    info = {
        "sheet_name": "order_items",
        "columns": ["item_status", "created_at", "ext1"],
        "sample_data": [
            ["0", "2026-01-01 10:00:00", ""],
            ["1", "2026-01-02 11:00:00", None],
            ["2", "2026-01-03 12:00:00", None],
            ["0", "2026-01-04 13:00:00", None],
        ],
        "data_types": {"item_status": "integer", "created_at": "text", "ext1": "text"},
    }
    info.update(overrides)
    return info


async def _extract(gateway, sheet_info, table_name_hint="order_items", locale=None):
    with patch(
        "src.services.data_analysis.schema_extractor.SchemaExtractor._get_gateway",
        return_value=gateway,
    ):
        return await SchemaExtractor().extract_schema(
            sheet_info, table_name_hint=table_name_hint, locale=locale
        )


class TestPromptRules:
    @pytest.mark.asyncio
    async def test_prompt_includes_table_comment_and_column_comments(self):
        """有表注释和字段注释时写进提示词（注释放在对应列旁）"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        sheet_info = _sheet_info(
            table_comment="订单明细表，一笔订单多行明细",
            column_comments={
                "item_status": "明细状态：0-正常，1-已取消，2-已退货",
                "created_at": "记录创建时间",
            },
        )
        await _extract(gateway, sheet_info)

        user_prompt = gateway.calls[0]["messages"][1]["content"]
        assert "表注释: 订单明细表，一笔订单多行明细" in user_prompt
        assert "明细状态：0-正常，1-已取消，2-已退货" in user_prompt
        assert "记录创建时间" in user_prompt

    @pytest.mark.asyncio
    async def test_prompt_without_comments_keeps_plain_column_list(self):
        """文件来源没有注释：提示词不带注释区块，列名保持原有逗号列表"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        await _extract(gateway, _sheet_info())

        user_prompt = gateway.calls[0]["messages"][1]["content"]
        assert "表注释: " not in user_prompt
        assert "列名与字段说明:" not in user_prompt
        assert "- item_status: " not in user_prompt
        assert "列名: item_status, created_at, ext1" in user_prompt

    @pytest.mark.asyncio
    async def test_locale_english_writes_english_language_rule(self):
        """locale=en 时语言规则要求 AI 文字用 English"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        await _extract(gateway, _sheet_info(), locale="en")

        user_prompt = gateway.calls[0]["messages"][1]["content"]
        assert "「English」" in user_prompt
        assert "「简体中文」" not in user_prompt

    @pytest.mark.asyncio
    async def test_locale_none_defaults_to_chinese_language_rule(self):
        """locale 缺省按 DEFAULT_LOCALE：语言规则要求简体中文（现有行为不变）"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        await _extract(gateway, _sheet_info())

        user_prompt = gateway.calls[0]["messages"][1]["content"]
        assert "「简体中文」" in user_prompt

    @pytest.mark.asyncio
    async def test_llm_call_params_unchanged(self):
        """调用参数保持 temperature=0.3 / max_tokens=4096，一次 LLM 调用"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        await _extract(gateway, _sheet_info())

        assert len(gateway.calls) == 1
        kwargs = gateway.calls[0]["kwargs"]
        assert kwargs["temperature"] == 0.3
        assert kwargs["max_tokens"] == 4096


class TestResultNormalization:
    @pytest.mark.asyncio
    async def test_columns_aligned_to_input_order_and_extra_dropped(self):
        """结果按输入列顺序对齐；LLM 多出来的列丢弃"""
        llm_columns = [
            _column("created_at", semantic_name="创建时间", semantic_name_source="sample"),
            _column("ghost_col", semantic_name="幽灵列", semantic_name_source="header"),
            _column("item_status", semantic_name="明细状态", semantic_name_source="comment"),
        ]
        gateway = _StubGateway(_llm_json(llm_columns))
        schema = await _extract(gateway, _sheet_info())

        assert [c["name"] for c in schema["columns"]] == ["item_status", "created_at", "ext1"]
        assert "ghost_col" not in [c["name"] for c in schema["columns"]]

    @pytest.mark.asyncio
    async def test_missing_llm_column_filled_with_fallback(self):
        """LLM 漏掉的列按回退规则补上：类型取映射、说明取注释、来源 none、样例取前 3 行非空值"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        sheet_info = _sheet_info(
            table_comment="订单明细表",
            column_comments={"created_at": "记录创建时间"},
        )
        schema = await _extract(gateway, sheet_info)

        by_name = {c["name"]: c for c in schema["columns"]}
        created = by_name["created_at"]
        assert created["semantic_name"] == "created_at"
        assert created["data_type"] == "text"
        assert created["description"] == "记录创建时间"
        assert created["enum_values"] == []
        assert created["sample_values"] == [
            "2026-01-01 10:00:00",
            "2026-01-02 11:00:00",
            "2026-01-03 12:00:00",
        ]
        ext1 = by_name["ext1"]
        assert ext1["data_type"] == "text"
        assert ext1["description"] == ""
        assert ext1["sample_values"] == [""]  # 前 3 行非空（None 除外）值
        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["created_at"] == "none"
        assert sources["ext1"] == "none"

    @pytest.mark.asyncio
    async def test_source_meta_shape_and_column_keys_exact(self):
        """semantic_name_source 只进 source_meta，columns[] 键集合保持原样"""
        gateway = _StubGateway(_llm_json([_column("item_status")]))
        schema = await _extract(gateway, _sheet_info())

        assert set(schema["columns"][0].keys()) == {
            "name",
            "semantic_name",
            "data_type",
            "description",
            "enum_values",
            "sample_values",
        }
        assert schema["source_meta"]["table_comment"] == ""
        assert [r["name"] for r in schema["source_meta"]["columns"]] == [
            "item_status",
            "created_at",
            "ext1",
        ]
        for row in schema["source_meta"]["columns"]:
            assert set(row.keys()) == {"name", "semantic_name_source"}


class TestCommentOverridesAndDerivation:
    @pytest.mark.asyncio
    async def test_commented_column_description_overrides_llm_text(self):
        """有字段注释的列，description 一律用注释原文（覆盖 LLM 改写）"""
        llm_columns = [
            _column(
                "item_status",
                semantic_name="明细状态",
                semantic_name_source="comment",
                description="LLM 自己写的状态说明",
            ),
        ]
        gateway = _StubGateway(_llm_json(llm_columns))
        sheet_info = _sheet_info(
            column_comments={"item_status": "明细状态：0-正常，1-已取消，2-已退货"},
        )
        schema = await _extract(gateway, sheet_info)

        assert schema["columns"][0]["description"] == "明细状态：0-正常，1-已取消，2-已退货"

    @pytest.mark.asyncio
    async def test_table_comment_overrides_llm_table_description(self):
        """有表注释时 schema 的 description 用表注释原文"""
        gateway = _StubGateway(_llm_json([_column("item_status")], description="AI 写的表描述"))
        sheet_info = _sheet_info(table_comment="订单明细表，一笔订单多行明细")
        schema = await _extract(gateway, sheet_info)

        assert schema["description"] == "订单明细表，一笔订单多行明细"
        assert schema["source_meta"]["table_comment"] == "订单明细表，一笔订单多行明细"

    @pytest.mark.asyncio
    async def test_enum_value_with_meaning_kept_as_pair_string(self):
        """「值=含义」形式的枚举值字符串原样保留"""
        llm_columns = [
            _column("item_status", enum_values=["0=待审核", "1=已通过"]),
        ]
        gateway = _StubGateway(_llm_json(llm_columns))
        schema = await _extract(gateway, _sheet_info())

        assert schema["columns"][0]["enum_values"] == ["0=待审核", "1=已通过"]

    @pytest.mark.asyncio
    async def test_enum_values_normalized_to_nonempty_strings(self):
        """枚举值统一成非空字符串数组：非字符串转字符串、去空白、丢空项"""
        llm_columns = [
            _column("item_status", enum_values=[0, " 1=已通过 ", "", None]),
        ]
        gateway = _StubGateway(_llm_json(llm_columns))
        schema = await _extract(gateway, _sheet_info())

        assert schema["columns"][0]["enum_values"] == ["0", "1=已通过"]

    @pytest.mark.asyncio
    async def test_invalid_source_derived_for_commented_column(self):
        """非法来源值按规则推导：有注释且语义名≠列名 → comment"""
        llm_columns = [
            _column("item_status", semantic_name="明细状态", semantic_name_source="bogus"),
        ]
        gateway = _StubGateway(_llm_json(llm_columns))
        sheet_info = _sheet_info(column_comments={"item_status": "明细状态：0-正常"})
        schema = await _extract(gateway, sheet_info)

        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["item_status"] == "comment"

    @pytest.mark.asyncio
    async def test_invalid_source_derived_for_semantic_equal_to_name(self):
        """非法来源值按规则推导：语义名等于列名 → none；其余 → header"""
        gateway = _StubGateway(
            _llm_json([
                _column("item_status", semantic_name="item_status", semantic_name_source=""),
                _column("created_at", semantic_name="创建时间", semantic_name_source=123),
            ])
        )
        schema = await _extract(gateway, _sheet_info())

        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["item_status"] == "none"
        assert sources["created_at"] == "header"

    @pytest.mark.asyncio
    async def test_valid_source_kept_as_is(self):
        """合法来源值原样保留"""
        gateway = _StubGateway(
            _llm_json([_column("item_status", semantic_name="明细状态", semantic_name_source="sample")])
        )
        schema = await _extract(gateway, _sheet_info())

        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["item_status"] == "sample"

    @pytest.mark.asyncio
    async def test_blank_semantic_name_falls_back_to_column_name(self):
        """semantic_name 为空（含纯空白）时取原始列名，来源 none"""
        gateway = _StubGateway(
            _llm_json([_column("item_status", semantic_name="   ", semantic_name_source="comment")])
        )
        schema = await _extract(gateway, _sheet_info())

        assert schema["columns"][0]["semantic_name"] == "item_status"
        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["item_status"] == "none"

    @pytest.mark.asyncio
    async def test_none_source_forces_original_column_name(self):
        """来源标 none（保留原始列名）时，编造的 semantic_name 强制回列名"""
        gateway = _StubGateway(
            _llm_json([_column("ext1", semantic_name="扩展字段1", semantic_name_source="none")])
        )
        schema = await _extract(gateway, _sheet_info())

        assert schema["columns"][2]["name"] == "ext1"
        assert schema["columns"][2]["semantic_name"] == "ext1"
        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["ext1"] == "none"

    @pytest.mark.asyncio
    async def test_comment_source_keeps_llm_semantic_name(self):
        """回归：来源 comment 时模型提炼的名称保持不变（不因等于列名以外的理由被改写）"""
        gateway = _StubGateway(
            _llm_json([_column("customer_id", semantic_name="客户编号", semantic_name_source="comment")])
        )
        sheet_info = _sheet_info(
            columns=["customer_id", "created_at", "ext1"],
            sample_data=[
                ["C001", "2026-01-01 10:00:00", ""],
                ["C002", "2026-01-02 11:00:00", None],
                ["C003", "2026-01-03 12:00:00", None],
            ],
            data_types={"customer_id": "text", "created_at": "text", "ext1": "text"},
            column_comments={"customer_id": "客户编号"},
        )
        schema = await _extract(gateway, sheet_info)

        assert schema["columns"][0]["semantic_name"] == "客户编号"
        sources = {r["name"]: r["semantic_name_source"] for r in schema["source_meta"]["columns"]}
        assert sources["customer_id"] == "comment"


class TestFallback:
    @pytest.mark.asyncio
    async def test_llm_exception_falls_back_with_source_meta_and_comments(self):
        """LLM 抛异常走回退：source_meta 全 none、注释进 description、样例值取法不变"""
        gateway = _StubGateway(error=RuntimeError("llm down"))
        sheet_info = _sheet_info(
            table_comment="订单明细表",
            column_comments={"item_status": "明细状态：0-正常"},
        )
        schema = await _extract(gateway, sheet_info)

        assert [c["name"] for c in schema["columns"]] == ["item_status", "created_at", "ext1"]
        item = schema["columns"][0]
        assert item["semantic_name"] == "item_status"
        assert item["data_type"] == "integer"
        assert item["description"] == "明细状态：0-正常"
        assert item["enum_values"] == []
        assert schema["description"] == "订单明细表"
        assert schema["source_meta"]["table_comment"] == "订单明细表"
        assert all(
            r["semantic_name_source"] == "none" for r in schema["source_meta"]["columns"]
        )
        created = schema["columns"][1]
        assert created["sample_values"] == [
            "2026-01-01 10:00:00",
            "2026-01-02 11:00:00",
            "2026-01-03 12:00:00",
        ]

    @pytest.mark.asyncio
    async def test_unparseable_content_falls_back(self):
        """LLM 返回无法解析的内容时走回退"""
        gateway = _StubGateway(content="抱歉，我无法完成这个任务")
        schema = await _extract(gateway, _sheet_info())

        assert [c["name"] for c in schema["columns"]] == ["item_status", "created_at", "ext1"]
        assert schema["columns"][0]["semantic_name"] == "item_status"
        assert schema["source_meta"]["columns"][0]["semantic_name_source"] == "none"
        assert schema["description"] == ""

    @pytest.mark.asyncio
    async def test_fallback_without_comments_keeps_empty_description(self):
        """无注释回退：description 为空、source_meta.table_comment 为空字符串"""
        gateway = _StubGateway(error=RuntimeError("llm down"))
        schema = await _extract(gateway, _sheet_info())

        assert schema["description"] == ""
        assert schema["source_meta"]["table_comment"] == ""
        assert schema["columns"][0]["description"] == ""
