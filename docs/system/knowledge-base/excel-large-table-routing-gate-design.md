# 知识库大表格上传分流闸门设计（结构化表 → 数据表注册）

> 状态：📋 讨论稿（2026-12-14 定稿方向，暂不实施，待排期）
> 来源讨论：2026-12-14 复盘 2026-12-11 诺度大 xlsx 上传事故后的检索质量与 token 成本审视
> 关联：[excel-large-upload-memory-audit.md](excel-large-upload-memory-audit.md)（内存与耗时治理，本设计的姊妹篇）、[excel-row-chunking-design.md](excel-row-chunking-design.md)（行级分块，其目标场景即本设计的边界外场景）

## 1. 背景与问题定性

诺度事故文件 `1.1高考生智能体.xlsx`（「高考志愿数据」sheet 约 4 万行）单次上传消耗 **850 万 embedding tokens**（text-embedding-v3）、40251 chunks。内存与耗时问题由姊妹篇治理；本设计回答两个更根本的问题：

1. **检索质量问题**：全结构化的大型表格，行级文本向量化检索效果天然差——向量检索按语义相似度召回"相似的几行"，回答不了结构化数据的典型问法（条件过滤 / 统计 / 排序 / 多行聚合，如"理科 600 分以上的广东考生有哪些"）。
2. **token 成本问题**：全量行级嵌入的成本与行数线性相关（本例 8.5M tokens/次），而同类诉求在系统里已有近零成本的正确路径。

### 行级分块的能力边界

行级分块（excel-row-chunking 设计）的目标场景很窄：**单条记录的模糊语义命中**（如"帮我找和这家酒店相似的酒店"、"有没有提到 XX 大学的行"）。这些场景全量行级嵌入确实有效，不应一刀切禁掉。

## 2. 已有的正确路径：数据分析数据表路线

系统已存在与结构化表格完全匹配的路线（`upload_data_file` 工具 → `schema_saver.save_schema_to_knowledge` → `analysis_agent`）：

| 维度 | 知识库路径（现状上传） | 数据分析数据表路径（已有） |
|------|----------------------|--------------------------|
| 入口 | `/api/knowledge/upload` | `upload_data_file` 工具（聊天附件触发） |
| 嵌入量 | 40251 chunks，850 万 token/次 | 仅 schema 文档 1 个 chunk，**几百 token**（另每 sheet 一次小型 LLM 描述生成） |
| 数据本体 | 全量行文本入 `chunks_vec` | 留在原文件（`source_info=file:path`），`analysis_agent` 按需 pandas/SQL 物理加载 |
| 检索方式 | 向量 + FTS 召回行 chunk | `search_data_tables` / `load_table` → 精确条件查询与聚合 |

两者 token 消耗差 **4 个数量级**。

## 3. Schema 文档的可见性澄清（讨论中确认的关键事实）

schema 文档**不是数据分析智能体专属**，检索可见性与数据查询能力是解耦的两回事：

- `save_schema_to_knowledge` 注册的文档落 `documents` 表，`source_type='data-analysis-metadata'`，归属「数据源」系统栏目（系统栏目禁删，见 `knowledge/service.py` delete_category 保护）
- 知识检索侧对栏目无硬编码歧视：`knowledge_base_search` 走 `resolve_category_scope` → `load_authorized_source_types`（`subagent_knowledge_sources` 表）；管理后台访问授权矩阵（`KnowledgeAuthMatrix.vue`）可把「数据源」栏目授权给**任意数字员工**（含未配数据分析工具的）
- 复用现有授权机制，**零新增机制**

能力差距的本质约束（不是机制缺失）：

| 能力 | schema 文档能给的 | 需要数据分析能力 |
|------|------------------|----------------|
| "知识库里有哪些表、什么结构、多少行、各列含义" | ✅ 语义检索命中即可答 | — |
| "理科 600 分以上的广东考生有哪些" | ❌ 只有 schema 没有数据本体 | ✅ `load_table` → pandas/SQL |

## 4. 方案：按租户数据分析能力三档分流

分流判定点：Excel 解析器 `_detect_layout` 已对每个 sheet 产出 verdict（table 型 / 非 table 型）与行数；闸门加在 `upload_document` 的 `precomputed_chunks` 旁路点之前，不新建机制。

```
table 型 sheet 且行数 > 阈值（1000）
  ├─ 第一档：租户存在已启用数据分析能力的智能体实例
  │     → schema 注册 + 原始文件登记为数据表来源（理想路径，token ≈ 0）
  │
  ├─ 第二档：租户无数据分析能力，但管理员未明确拒绝
  │     → 上传返回引导而非直接执行：
  │       "检测到大型数据表（N 行）。全量文本向量化将消耗约 X 积分，
  │        且对结构化数据检索效果有限；建议启用数据分析能力的数字员工，
  │        或确认继续全量嵌入。"
  │       error_code = large_table_needs_confirmation（四处 i18n 登记）
  │       前端带"继续嵌入"确认按钮 → 用户确认后走现状全量嵌入
  │
  └─ 第三档：用户确认继续嵌入
        → 走现有链路（受 STORAGE_MAX_KNOWLEDGE_CHUNKS 闸门 + 预算准入约束）
```

### 设计取舍

- **不替租户做决定**：无数据分析能力的租户上，商品目录 / 人员名录的模糊语义查找（"找和这家类似的酒店"）反而只能靠向量检索，第三档保留现状链路，只是把"继续嵌入"变成显式成本决策
- **引导文案给预估积分**：解析完成时字符数已知，可按事故口径折算预估 token → 积分（561 万字符 ≈ 850 万 token 量级），让确认环节成为知情决策，符合计费准入原则
- **启用数据分析的引导**：第二档文案提示管理员去数字员工配置勾选数据分析能力 / 工具（`requires_tools` 自动补全机制已支持，勾技能自动带上依赖工具）
- **小表不受影响**：行数 ≤ 阈值的 table 型 sheet 保留行级嵌入——那是行级分块设计的本来场景；非 table 型 sheet 不进闸门

### 待决策点

| 决策点 | 备选 | 倾向 |
|--------|------|------|
| 行数阈值 | 1000 / 5000 | 1000（本例 4 万行；1000 行以下全量嵌入成本可控） |
| 第一档判定依据 | 租户任意已启用实例配置了数据分析工具 vs 仅看技能白名单 | 以实例工具配置为准（与 `requires_tools` 补全口径一致） |
| 同内容改名的重复嵌入 | sheet 内容 hash 租户级判重提示 | 列入本设计顺带项（md5 文件级判重已有，内容级缺失） |
| Batch API 接入 | DashScope 批量接口不限流，价格需按官方核实 | 异步上传链路（KnowledgeIngestScheduler）已就位，可作后续独立项 |

## 5. 实施位置草图（仅记录，未实施）

- `src/knowledge/parsers/excel_parser.py`：verdict / 行数已产出，透传给 service
- `src/knowledge/service.py` `upload_document`：`precomputed_chunks` 旁路点前加闸门判定与三档分流
- `src/services/data_analysis/schema_saver.py`：复用 `save_schema_to_knowledge`，补充"原始文件登记为数据表来源"与知识库上传入口的来源标记（`source` 当前为 `chat-attachment`，需新增 `knowledge-upload` 之类区分）
- 前端：上传确认弹框（第二档文案 + 预估积分 + 继续按钮），`error_code` 四处登记（后端枚举 / 前端枚举 / zh-CN / en）
- 计费：无新增 LLM 调用点（schema_extractor 已有计费口径），预估积分仅做展示不入账

## 6. 明确不做

- 不改检索侧（`HybridRetriever` / `vector_db` / 跨租户共享）
- 不改动异步上传调度器（KnowledgeIngestScheduler）已定版的行为
- 不做"表头注入去重省 token"——表头字段名是行级 chunk 语义命中的关键，去掉省约 15% token 但检索质量劣化，不值得
