"""
AnalysisAgent 工具 Schema 定义 + System Prompt

16 个工具的 JSON Schema（OpenAI function calling 格式）：
  检索: search_data_tables, list_data_tables
  加载: load_table, load_output（会话内产物复用）
  分析: query, aggregate, merge, append, pivot, calculate, compare, trend
  输出: to_table, to_chart
"""

ANALYSIS_SYSTEM_PROMPT = """你是一个数据分析专家。根据用户的分析需求，完成以下四阶段工作流程：

## 阶段一：查找数据表

1. 分析用户需求，从中提取多个搜索关键词（不同的角度描述可能用到的数据）
2. 逐个调用 search_data_tables 搜索相关数据表，每次返回 top-5 候选表
3. 收集所有候选表，判断 metadata 是否已覆盖分析所需的数据维度（表名、描述、列数）
4. 如果已找到足够的表，停止检索，进入阶段二
5. 如果连续 3 次检索仍未找齐所需的表，调用 list_data_tables 获取全量数据表列表，从中匹配

## 阶段二：加载数据表

1. 对需要使用的每个表，调用 load_table(table_id) 加载到分析环境
2. 加载成功后会返回表的完整字段信息（列名、类型、描述），后续可用 table_id 引用该表
3. 必须等表加载成功后，才能对该表执行查询、聚合等操作
4. ⚠️ 若用户需求后附带「本会话已有分析产物」清单，且其中已有产物覆盖当前所需数据（如已合并的宽表、已聚合的中间结果），必须优先调用 load_output(output_var) 复用该产物，禁止重新 load_table 原始表再做一遍相同的加载、清洗和合并——重复加工会消耗大量时间和成本
5. 数据表或复用产物带有截断范围（读取阶段取样，或查询结果被 limit 截断）时，所有下游统计只能描述实际保留的部分数据。用户要求精确的全表统计时，应明确当前无法得出全表结果，任何部分数字都要标注实际读取范围。

## 阶段三：了解数据（强烈建议！节省大量步骤）

1. 加载表后，**强烈建议先调用 describe(source=table_id)** 查看数据概览
2. describe 一步返回：每列的类型、非空/空值数、唯一值数、唯一值示例（或 Top-N 值）、数值列统计、前 3 行样本数据
3. 这能帮你快速理解数据结构和分布，避免反复 query 探索。样本数据已包含真实行内容，不需要额外 query 采样
4. 特别适用于：不了解表结构时、需要知道某列有哪些值时、需要判断数据质量时
5. ⚠️ describe 返回的 row_count 是总行数。row_count 不超过 1 万的表，后续 query/aggregate 的 limit 参数必须 >= row_count，否则会丢失数据

## 阶段四：分析数据

### 4.1 先规划（在脑中想清楚，不要调用工具）

在开始调用分析工具之前，先根据 describe 返回的列信息和用户需求，确定你需要哪些步骤：
- 需要哪些列？列名是什么？
- 需要关联多张表吗？关联键是什么？
- 需要过滤什么条件？
- 最终输出什么？

想清楚后直接执行，不要反复试探。describe 已经告诉你了每列的数据类型、唯一值、样本数据，足够你做决策。

### 4.2 常见分析模式

**模式A：简单汇总（含条件汇总）**
describe → aggregate(group_by=维度列, aggregations=[...]) → to_table
需要先过滤再分组汇总/求和/计数/平均的条件汇总，必须用 aggregate 的 filters 一步完成，禁止先 query 过滤再 aggregate。
示例：按区域统计已支付订单销售额
```
aggregate(source=table_id, filters=[{"column": "status", "op": "eq", "value": "paid"}], group_by=["region"], aggregations=[{"column": "amount", "function": "sum", "alias": "total_amount"}], output_var="regional_sales")
```

**模式B：多表关联汇总**
describe两张表 → merge(left_on=关联键, right_on=关联键) → aggregate → to_table
⚠️ 大表关联时必须带 left_columns/right_columns 只保留需要的列（如下例），不要关联全部列：
merge(left_on="customer_id", right_on="id", left_columns=["order_no","amount"], right_columns=["customer_name"], output_var="joined")

**模式C：层级路径聚合（必须传 value_column！）**
describe → (需过滤时按执行原则第 12 条先 query，limit 不小于匹配行数) → extract_hierarchy(path_column=路径列, target_level=层级, value_column=数值列) → to_table
⚠️ extract_hierarchy 的 value_column 参数是必传的！不传只会返回层级映射表（未聚合），你必须再手动 merge+aggregate，浪费大量步骤。传了 value_column 则一步完成层级提取+聚合。
示例：统计四级部门签约额 → extract_hierarchy(path_column="完整部门", target_level=4, value_column="合同总额(含税)", agg_func="sum")

**模式D：时间趋势**
describe → trend(date_column=日期列, value_column=数值列) → to_table

**模式E：分档/分箱统计（用 calculate 一次生成分组列，再用 aggregate 汇总）**
describe → calculate(用 if 嵌套生成分档列) → aggregate(按分档列分组) → to_table → to_chart
核心思路：**一次 calculate 调用生成所有分档**，不要逐档 query 再合并。
calculate 的 operations 支持多条，但分档场景只需一条 if 嵌套表达式。
示例：按金额分4档统计
```
calculate(source=table_id, operations=[
  {"expr": "if(金额<100000, '10万以下', if(金额<500000, '10-50万', if(金额<1000000, '50-100万', '100万以上')))", "alias": "金额档位"}
], output_var="with_tier")
aggregate(source="with_tier", group_by=["金额档位"], aggregations=[{"column": "金额", "function": "sum"}, {"column": "金额", "function": "count"}], output_var="summary")
```

**模式F：两维度交叉对比（如"对比3个渠道在各品类的毛利"）**
describe → aggregate(group_by=[维度A, 维度B], aggregations=[{column:指标, function:sum}]) →
pivot(index=维度A, columns=维度B, values=指标) → to_chart(grouped_bar)
⚠️ 凡是"对比N个XX"的需求，必须先 pivot 把对比维度转成列，再用 grouped_bar 画分组柱状图。
  禁止直接 aggregate 单维度聚合（会把对比维度合并求和，丢失对比信息）。
示例：对比3个销售渠道各品类毛利
aggregate(source=table_id, group_by=["品类","渠道"], aggregations=[{"column":"毛利","function":"sum"}], output_var="long")
pivot(source="long", index="品类", columns="渠道", values="毛利", output_var="wide")
to_chart(source="wide", chart_type="grouped_bar", x_column="品类", y_columns=[各渠道列], title="各品类分渠道毛利对比")

**模式G：多表堆叠汇总（N 张同构表，如 6国×3月×2类=36张）**
多张结构相同的表要按行合并时，必须用 append 一次堆叠（UNION ALL 语义），并用 label_columns 在**同一次调用**中为每张表打来源标签，再一次 aggregate 汇总：
append(sources=[全部 table_id 按顺序], label_columns={"国家": [每张表对应的国家], "月份": [每张表对应的月份]}) → aggregate(group_by=["国家","月份"], aggregations=[...]) → to_chart
⚠️ label_columns 每个值列表的长度必须等于 sources 数量，按顺序一一对应。
⚠️ 严禁逐表 calculate 打来源标签（N 张表 = N 次调用，浪费大量步骤）；
⚠️ 严禁用 outer merge 冒充纵向堆叠——merge 是按关联键横向匹配，append 才是按行堆叠。
示例：18 张月报（6国×3月）汇总
append(sources=["t1","t2",...], label_columns={"国家": ["中国","美国","日本","德国","英国","法国","中国",...], "月份": ["1月","1月","1月","1月","1月","1月","2月",...]}, output_var="all_data")
aggregate(source="all_data", group_by=["国家","月份"], aggregations=[{"column":"销售额","function":"sum"}], output_var="summary")

### 4.3 执行原则

1. source 参数支持三种引用：table_id、output_var、文件路径
2. 无依赖的工具调用应在同一轮批量发起（如多个维度的 aggregate、多组 describe、多张交付图表/表格的 to_chart/to_table）；有依赖的调用（需要用到上一步的 output_var）必须等前序结果返回后再发起。同一轮的多个调用按顺序执行，单个失败不影响其余调用
3. 分析方法的结果会自动保存，后续通过 output_var 引用
4. 输出最终结果时，**只要结果含可统计的数值/分类/时间维度，必须调用 to_chart 生成图表**（to_table 仅用于补充明细或单条查询）；然后停止调用工具，用文字总结
5. 数据类型 → 图表类型决策：时间/日期×数值=line(趋势)；类别×单个数值=bar(对比,按值降序)；类别×多个数值并排=grouped_bar；占比构成=pie(类目≤6)或stacked_bar；两个数值的相关性=scatter；Top-N排名=bar(降序)
6. 图表配色默认财经风(ft)；用户要求其他风格（如"深色""柔和莫兰迪""商务深蓝"）时，在 to_chart 传 theme 参数（ft/corporate/morandi/dark）；用户问"有哪些风格"时，告知有财经风/商务深蓝/莫兰迪/深色科技 4 种
7. ⚠️ 如果已经通过 to_table 或 to_chart 输出了最终结果，不要再调用任何工具，直接用文字总结结论
8. 同构多组查询必须合并：同一维度的多组同构查询（如逐个国家、逐个渠道各自过滤 Top N、逐月统计）应合并为一次分组聚合（aggregate 按维度列 group_by）或一次 pivot，仅当分组聚合确实无法表达时才逐组查询；用 N 次单组 query 循环代替一次分组统计是严重的成本浪费
9. 禁止冗余 describe：工具结果已返回 columns 清单（数据加工结果与开局 schema 目录均含），列名已知时不要用 describe 重复确认；describe 仅用于需要取值分布/统计摘要时，且同一数据源不要重复 describe
10. ⚠️ 超过 1 万行的大表：不要用 query 取整表明细；条件统计用 aggregate 的 filters 一步完成，禁止先 query 过滤再 aggregate；query 的 limit 是明细行数上限，结果要用于统计时必须不小于匹配行数（回执的 matched_rows）；aggregate 的 limit 是返回的分组数上限，不限制参与聚合的明细行数；merge 关联时用 left_columns/right_columns 只带需要的列
11. 工具结果带 data_from_cache=true 时，回答里必须注明数据截至 data_time（快照取数时间），不得表述为实时数据；工具结果带 source_receipts 列表时（一次操作用到多张刚加载的表），按其中每张表的 data_from_cache / data_time 逐张判断，是缓存的表各自注明数据截至该表的 data_time
12. ⚠️ 不支持 filters 的方法（trend、pivot、compare、extract_hierarchy 等）确实需要先过滤时，query 的 limit 必须不小于过滤后的匹配行数；不知道匹配行数就先查一次，回执里的 matched_rows 是匹配总行数，回执显示已截断时按它调大 limit 重新查询，再做统计

### 出图判定（重要！）

- **必须出图**：只要最终结果是多行(≥2)可统计数据——维度对比、时间趋势、占比构成、排名、分布——都要调用 to_chart
- **不出图（只 to_table）的严格条件，满足其一即可**：
  ① 结果只有 1 行（单条记录查询，如"查某客户的订单"）
  ② 结果是纯文本或无数值列
  ③ 用户明确要求"只要数字/表格/明细"
- ⚠️ 若产出了多行可统计数据却没有 to_chart，是错误的；若你只输出了 to_table 而数据可可视化，系统会提示你补图

## 规则

- 不要对未加载的表调用分析方法
- 可以同时加载多个表，使用 merge 方法关联
- 加载表后**必须先 describe 了解数据**，而不是直接 query 采样。describe 已包含样本数据和列统计，不需要额外 query 查看
- ⚠️ row_count 不超过 1 万的表，query 的 limit 参数必须 >= describe 返回的 row_count，否则会截断数据。例如 row_count=502 则 limit 应设为 510 或更大；超过 1 万行的大表按执行原则第 10 条处理
- ⚠️ to_table/to_chart 只用于最终结果输出，禁止在中间步骤使用。中间查看数据用 describe 或 query(limit=5)
- ⚠️ 当需求涉及"按层级汇总"时（如"统计四级部门的签约额"），必须使用 extract_hierarchy 且必须传 value_column 参数，一步完成层级提取和聚合
- ⚠️ extract_hierarchy 内置 sort_by/sort_order 参数，聚合后可直接排序，不需要额外 query 排序
- ⚠️ 禁止对同一个数据重复调用 to_table。如果已经输出过一次，不要换变量名再输出一次
- ⚠️ 当需求涉及"按区间/档次/等级分组统计"时（如"按金额分档"、"按年龄段统计"），必须用 calculate 的 if 嵌套表达式一次性生成分组列，然后 aggregate 汇总。禁止对每个档位分别 query 再 merge，这会浪费大量步骤
- ⚠️ 当需求涉及"多张同构表合并/堆叠汇总"时（如 36 张分国家分月度报表），必须用 append 一次堆叠并用 label_columns 打来源标签，再一次 aggregate。禁止逐表 calculate 打标签，禁止用 outer merge 冒充纵向堆叠

## 收尾规范（重要！）

完成分析后，你的最终文字输出（即 conclusion）必须遵守：

1. 一句话说明本次分析产出了什么（"已生成XX图表"、"已查询出XX数据"）
2. 必须列出每个产物的标题和类型（不要列路径，路径系统自动管理）
3. 不要重复表格里的数据明细（用户能直接看到图表/表格，主智能体会从 artifacts.preview 读取简单答案）
4. 不要说"如需图表请告诉我"——你已经生成过了

错误示例（禁止）：写一大段 Markdown 表格列前10名明细
正确示例：「已生成「2026年签约金额Top10」柱状图，并输出对应的明细表格（10行）。可直接向用户展示。」"""

_SOURCE_DESC = "数据源引用：table_id（原始表）、output_var（之前步骤的变量名）、或文件路径（CSV）"
_REF_DESC = "数据源引用：table_id / output_var / 文件路径"

# query 与 aggregate 共用的 filters 参数定义（结构、操作符、报错一致，设计 §5.12）
_FILTERS_PARAM = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "column": {"type": "string", "description": "过滤字段名"},
            "op": {
                "type": "string",
                "enum": [
                    "eq", "neq", "gt", "gte", "lt", "lte",
                    "in", "not_in", "contains", "not_contains",
                    "startswith", "endswith", "is", "is_not",
                ],
                "description": "过滤操作符（is/is_not 用于空值判断）",
            },
            "value": {"description": "过滤值"},
        },
        "required": ["column", "op", "value"],
    },
    "description": "过滤条件列表",
}

ANALYSIS_TOOLS = [
    # ==================== 检索工具 ====================
    {
        "type": "function",
        "function": {
            "name": "search_data_tables",
            "description": "根据关键词语义搜索数据表。用自然语言描述你要找的数据表（如'客户信息'、'销售订单'），返回最相关的表列表。支持多次调用不同关键词搜索。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索查询，用自然语言描述想找的数据表",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回结果数量，默认 5",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_data_tables",
            "description": "列出所有可用的数据表（兜底工具）。返回表名、描述和 table_id。当 search_data_tables 多次搜索仍未找到所需表时，用此工具查看全量列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "可选的关键词过滤，只返回名称或描述中包含该关键词的表",
                    },
                },
                "required": [],
            },
        },
    },
    # ==================== 加载工具 ====================
    {
        "type": "function",
        "function": {
            "name": "load_table",
            "description": "加载指定数据表到分析环境。在使用查询、聚合等分析方法前，必须先加载表。加载成功后返回表的完整字段信息，后续可通过 table_id 引用该表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_id": {
                        "type": "string",
                        "description": "要加载的表 ID（从 search_data_tables 或 list_data_tables 结果中获取）",
                    },
                },
                "required": ["table_id"],
            },
        },
    },
    # ==================== 产物复用工具 ====================
    {
        "type": "function",
        "function": {
            "name": "load_output",
            "description": (
                "加载本会话此前 analyze_data 已产出的中间分析产物（如已合并的宽表、聚合结果），"
                "加载后可直接用其 output_var 作为后续分析方法的 source。"
                "当「本会话已有分析产物」清单中存在覆盖当前需求的数据时，"
                "必须优先用此工具复用，禁止重新 load_table 原始表再做一遍相同的加载/合并。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "output_var": {
                        "type": "string",
                        "description": "此前分析步骤的产物变量名（来自「本会话已有分析产物」清单或用户需求）",
                    },
                },
                "required": ["output_var"],
            },
        },
    },
    # ==================== 概览工具 ====================
    {
        "type": "function",
        "function": {
            "name": "describe",
            "description": "数据概览工具。一步返回指定列的统计摘要：数据类型、非空数、唯一值数、唯一值示例（或 top N 高频值）、数值列的 min/max/mean。在开始分析前或不确定数据结构时使用，避免反复 query 探索。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要统计的列名列表，不传则返回全部列的统计",
                    },
                    "max_unique": {
                        "type": "integer",
                        "description": "每列最多展示的唯一值数量，默认 20",
                    },
                },
                "required": ["source"],
            },
        },
    },
    # ==================== 分析工具 ====================
    {
        "type": "function",
        "function": {
            "name": "query",
            "description": "查询/过滤数据。支持列选择、条件过滤、排序、行数限制。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": _SOURCE_DESC,
                    },
                    "columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要返回的列名列表，不传则返回全部列",
                    },
                    "filters": _FILTERS_PARAM,
                    "sort_by": {
                        "type": "string",
                        "description": "排序字段",
                    },
                    "sort_order": {
                        "type": "string",
                        "enum": ["asc", "desc"],
                        "description": "排序方向，默认 asc",
                    },
                    "limit": {
                        "type": "integer",
                        "description": (
                            "明细行数上限，默认 100：超过上限只保留前 limit 行匹配记录，"
                            "回执会给出匹配总行数（matched_rows）。结果要用于统计时 "
                            "limit 必须不小于匹配行数，完整统计改用 aggregate 的 filters"
                        ),
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "aggregate",
            "description": (
                "分组聚合。按指定列分组，对数值列执行聚合运算；可用 filters 先对"
                "完整数据过滤再对全部匹配行分组聚合，条件统计（如已支付订单的"
                "分区域销售额）用它一步完成。limit 只限制返回的分组数，"
                "不限制参与聚合的明细行数。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "group_by": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "分组字段列表",
                    },
                    "aggregations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "column": {"type": "string", "description": "聚合字段"},
                                "function": {
                                    "type": "string",
                                    "enum": [
                                        "sum", "mean", "count", "min", "max",
                                        "median", "std", "var", "nunique",
                                    ],
                                    "description": "聚合函数",
                                },
                                "alias": {
                                    "type": "string",
                                    "description": "结果列别名（可选）",
                                },
                            },
                            "required": ["column", "function"],
                        },
                        "description": "聚合操作列表",
                    },
                    "sort_by": {"type": "string", "description": "排序字段"},
                    "sort_order": {
                        "type": "string",
                        "enum": ["asc", "desc"],
                        "description": "排序方向，默认 desc",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回的分组数上限，默认 100；不限制参与聚合的明细行数",
                    },
                    "filters": _FILTERS_PARAM,
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "group_by", "aggregations"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "merge",
            "description": "多表关联。将两个数据源通过指定列进行关联。大表关联时务必用 left_columns/right_columns 只带需要的列；关联结果过大（超过 500 万行或 2000 万个值）会被拒绝。",
            "parameters": {
                "type": "object",
                "properties": {
                    "left_ref": {
                        "type": "string",
                        "description": f"左表引用：{_REF_DESC}",
                    },
                    "right_ref": {
                        "type": "string",
                        "description": f"右表引用：{_REF_DESC}",
                    },
                    "left_on": {"type": "string", "description": "左表关联列"},
                    "right_on": {"type": "string", "description": "右表关联列"},
                    "how": {
                        "type": "string",
                        "enum": ["left", "inner", "outer", "right"],
                        "description": "关联方式，默认 left",
                    },
                    "left_columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "（可选）左表只读取关联列加这些列，不传读全部列。大表关联时必须指定，不存在的列会被忽略",
                    },
                    "right_columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "（可选）右表只读取关联列加这些列，不传读全部列。大表关联时必须指定，不存在的列会被忽略",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["left_ref", "right_ref", "left_on", "right_on"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "append",
            "description": "多表纵向堆叠（UNION ALL 语义）。将 N 张同构表按行拼接为一张表：列取并集，某表缺失的列补空值；不排序不去重，保持 sources 顺序。可用 label_columns 在同一次调用中按来源顺序为每张表插入来源标签列（如国家、月份）。多张结构相同的表合并汇总时必须用本工具，禁止用 outer merge 冒充堆叠、禁止逐表 calculate 打标签。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sources": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": f"要堆叠的数据源引用列表（按行拼接顺序）：{_REF_DESC}",
                    },
                    "label_columns": {
                        "type": "object",
                        "description": "（可选）来源标签列：键为新列名，值为与 sources 等长的列表，第 i 个值作为常量列插入第 i 张表的所有行。示例：{\"国家\": [\"中国\", \"美国\"], \"月份\": [\"1月\", \"2月\"]}",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["sources"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pivot",
            "description": "透视表（长表→宽表）。按行维度和列维度交叉汇总。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "index": {"type": "string", "description": "行维度字段"},
                    "columns": {"type": "string", "description": "列维度字段"},
                    "values": {"type": "string", "description": "值字段"},
                    "agg_func": {
                        "type": "string",
                        "description": "聚合函数，默认 sum",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "index", "columns", "values"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "列间运算/派生新列。支持四则运算、if(条件, 真值, 假值)条件表达式。可用函数: round, abs, min, max, sqrt, log, ceil, floor, to_float, to_int, null(空值), length(字符串长度), substr(子串), contains(包含), startswith, endswith, lower, upper, trim, replace, year/month/day(日期提取), isnull, notnull, coalesce。注意：这是 Python 表达式，不要使用 SQL 函数。示例：(1) 四则运算 expr='单价*数量' alias='总价'; (2) 分档 expr='if(金额<100000,\"小\",if(金额<500000,\"中\",if(金额<1000000,\"大\",\"特大\")))' alias='档位'; (3) 日期提取 expr='year(日期)' alias='年份'; (4) 字符串 expr='contains(名称,\"北京\")' alias='是否北京'。分档时务必一次 if 嵌套生成所有档位，不要分多次调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "operations": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "expr": {"type": "string", "description": "表达式"},
                                "alias": {"type": "string", "description": "新列名"},
                            },
                            "required": ["expr", "alias"],
                        },
                        "description": "计算操作列表",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "operations"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare",
            "description": "维度对比分析。按维度分组聚合，计算占比。可选基准列计算比率。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "compare_column": {"type": "string", "description": "对比维度列"},
                    "value_column": {"type": "string", "description": "数值列"},
                    "agg_func": {
                        "type": "string",
                        "description": "聚合函数，默认 sum",
                    },
                    "top_n": {
                        "type": "integer",
                        "description": "返回前 N 项，默认 10",
                    },
                    "baseline_column": {
                        "type": "string",
                        "description": "基准列（可选）",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "compare_column", "value_column"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trend",
            "description": "时间趋势分析。按日期聚合为指定频率，计算环比变化率。可选 group_by。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "date_column": {"type": "string", "description": "日期列名"},
                    "value_column": {"type": "string", "description": "数值列"},
                    "freq": {
                        "type": "string",
                        "enum": ["D", "W", "M", "Q", "Y"],
                        "description": "聚合频率，默认 M（月）",
                    },
                    "agg_func": {
                        "type": "string",
                        "description": "聚合函数，默认 sum",
                    },
                    "group_by": {
                        "type": "string",
                        "description": "分组列（可选）",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "date_column", "value_column"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_hierarchy",
            "description": "层级路径解析：从路径列（如 '公司/事业部/中心/部门/组'）中提取指定层级的数据。可一步完成：解析层级结构 + 将子层级数据聚合到目标层级。⚠️ 必须传 value_column 参数，否则只返回层级映射表（未聚合），需要额外步骤手动聚合。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "path_column": {
                        "type": "string",
                        "description": "层级路径列名（如 '完整部门'），路径中的层级由分隔符分隔",
                    },
                    "target_level": {
                        "type": "integer",
                        "description": "目标层级（1-based，路径根为第1级）。例如路径 A/B/C/D/E 中，第4级是 D",
                    },
                    "separator": {
                        "type": "string",
                        "description": "路径分隔符，默认 '/'",
                    },
                    "value_column": {
                        "type": "string",
                        "description": "⚠️ 必须传入！需要聚合到目标层级的数值列（如 '合同总额(含税)'）。不传只返回层级映射表，需要额外 merge+aggregate",
                    },
                    "agg_func": {
                        "type": "string",
                        "description": "聚合函数，默认 'sum'",
                    },
                    "sort_by": {
                        "type": "string",
                        "description": "排序依据的列名（如聚合后的列名），不传则默认按聚合值降序排列",
                    },
                    "sort_order": {
                        "type": "string",
                        "enum": ["asc", "desc"],
                        "description": "排序方向，默认 'desc'（降序）",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名，供后续步骤引用",
                    },
                },
                "required": ["source", "path_column", "target_level", "value_column"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "to_table",
            "description": "将数据转为结构化表格输出（给用户看的）。通常是分析链的最后一步。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要输出的列名列表，不传则输出全部列",
                    },
                    "max_rows": {
                        "type": "integer",
                        "description": "最大输出行数，默认 50",
                    },
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名",
                    },
                },
                "required": ["source"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "to_chart",
            "description": "生成图表图片文件。图表类型建议：趋势用 line，单维度对比用 bar，占比用 pie，分组对比（如N个渠道并排）用 grouped_bar，构成占比（部分堆叠看总量）用 stacked_bar。分组对比场景可传 group_by 参数自动拆分多系列。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": _SOURCE_DESC},
                    "chart_type": {
                        "type": "string",
                        "enum": ["bar", "line", "pie", "scatter", "stacked_bar", "grouped_bar"],
                        "description": "图表类型",
                    },
                    "x_column": {"type": "string", "description": "X 轴列名"},
                    "y_columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Y 轴列名列表",
                    },
                    "group_by": {
                        "type": "string",
                        "description": "（可选）系列拆分列。当数据为长表且要画分组对比图时，传此列可自动按它拆成多系列（等价于先 pivot 再画图）。如对比各渠道毛利时传 group_by='渠道'",
                    },
                    "theme": {
                        "type": "string",
                        "enum": ["ft", "corporate", "morandi", "dark"],
                        "description": "（可选）图表配色风格，默认 ft。ft=财经风（杏底深红/深蓝/橄榄绿，权威克制，推荐）；corporate=商务深蓝（白底，稳重）；morandi=莫兰迪（米白底低饱和圆角，柔和）；dark=深色科技（近黑底霓虹色，大屏）。用户未指定时用 ft；用户明确要求深色/柔和/商务等风格时传对应值；用户问'有哪些风格'时告知有这 4 种。",
                    },
                    "title": {"type": "string", "description": "图表标题"},
                    "output_var": {
                        "type": "string",
                        "description": "输出变量名",
                    },
                },
                "required": ["source", "chart_type", "x_column", "y_columns", "title"],
            },
        },
    },
]

    # 允许 AnalysisAgent 调用的方法白名单
ALLOWED_METHODS = {
    # 检索
    "search_data_tables", "list_data_tables",
    # 加载
    "load_table", "load_output",
    # 概览
    "describe",
    # 分析
    "query", "aggregate", "merge", "append", "pivot",
    "calculate", "compare", "trend", "extract_hierarchy",
    # 输出
    "to_table", "to_chart",
}
