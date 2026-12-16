# Embedding 模型迁移设计：text-embedding-v3 → qwen3.7-text-embedding

> 状态：设计完成，待评审排期（2026-12-16）。本文档只做方案，不含实现。
> 阿里云 API 快照：`ext/qwen3.7-text-embedding.md`（模型卡 + 调用文档，2026-12-16 抓取）。

## 1. 背景与决策

### 1.1 背景

阿里云通知：`text-embedding-v3` 模型较老，后续将择时下线（未给具体日期），建议过渡到 `qwen3.7-text-embedding`，**价格相同**（0.5 元/百万 token）。

### 1.2 存量规模统计（2026-12-16 实测）

| 环境 | 库 | 文档 | chunks | embed tokens | 向量表行数（孤儿） |
|------|---|------|--------|--------------|-------------------|
| 生产 243（agent + agent1 staging 同库） | `aid_work_agent` | 2,323 | 15,566 | **5.25M** | 15,182（0） |
| 测试/开发 254（agent2/agent3） | `aid_work_agent2` | 473 | 6,505 | **1.42M** | — |
| **合计** | | 2,796 | 22,071 | **6.7M** | |

- 生产库 `documents.embedding_model` 全部为 `text-embedding-v3`（1 条 0 chunk 的 NULL 记录可忽略），无历史混杂模型。
- 私有云（聊易/诺度）为独立库 + 客户自付 key，部署切换时各自统计重嵌入，不影响本决策。

### 1.3 决策：方案 B——一次性切新模型 + 全量重嵌入

备选方案对比：

| 方案 | 做法 | 结论 |
|------|------|------|
| A：双模型分桶检索 | 存量 v3 向量保留，query 出两个向量分桶比对，`documents.embedding_model` 做 gate | 可行但检索层全入口永久性双模型复杂度 |
| **B：全量重嵌入（定案）** | 一次性用新模型重嵌入全部存量，检索层只认一个模型 | 重嵌入费用 ≈ 3.3 元、耗时分钟级（按诺度实测 40k chunks 并发 4 路约 6 分钟折算），可忽略 |
| C：直接混存不 gate | 新文档新模型、旧向量原地不动 | 旧文档向量检索静默失效（检索侧本无模型 gate），违反诚实原则，否决 |

窗口期说明：切换配置到重嵌入完成之间，query 向量（新）对存量向量（旧）相似度失配，向量检索质量降级（FTS 全文召回不受影响）。低峰期一次性执行，窗口分钟级。

## 2. 新模型关键参数（对照 API 快照）

| 项 | qwen3.7-text-embedding | text-embedding-v3（现状） | 影响 |
|---|---|---|---|
| 单价 | 0.5 元/M（另送 100 万 token 免费额度，90 天） | 0.5 元/M | 计费公式不变，仅补单价行 |
| TPM | 1,000,000 | 1,200,000 | 客户端限速预算下调 |
| 批次大小 | 20 | 10 | `batch_size` 可放宽（可选） |
| 单批 token 上限 | 128,000 | 8,192（chunker 侧限制） | 不放宽 chunker（见 §6） |
| 向量维度 | 256~2560，**1024 为默认** | 1024 默认 | 传 `dimension=1024`，`chunks_vec.embedding vector(1024)` schema 不动 |
| text_type | 仍支持 query/document（DashScope 通道），document 为默认 | 同 | 现有恒传 document 兼容 |
| 调用入口 | 文档示范新形态 `dashscope.Client().embeddings.create(...)`；老模块级 `TextEmbedding.call` 对新模型的兼容性**未承诺** | 老 `TextEmbedding.call(parameters={...})` | 硬前置：真机实测确认入口（见 §4 阶段 0） |
| 新能力 | instruct（需 text_type=query）、dense&sparse 稀疏向量 | — | 本轮不启用，留作后续优化 |

## 3. 现状盘点（改动点清单）

### 3.1 核心客户端

`src/knowledge/embedding/embedding_client.py`：

| 位置 | 现状 | 改造 |
|---|---|---|
| L175-176 | `self.model = "text-embedding-v3"`、`self.dimension = 1024` 硬编码 | 模型名/维度改配置驱动（`settings` 读取），类更名为通用名（保留旧名别名兼容） |
| L102 | `_EMBED_TPS_BUDGET = 20000 * 0.7`（v3 TPM 1.2M 折算） | 新预算 `1000000 / 60 * 0.7 ≈ 11666` tokens/s；限速器随模型配置取值 |
| L250-253 | 老入口 `TextEmbedding.call(parameters={'text_type':'document','dimension':1024})` | 按阶段 0 实测结果定：老入口可用则只换模型名；不可用则换 `client.embeddings.create()` 形态，重试/限速/观测（`observed_call_sync`）逻辑保持等价 |
| L183 `batch_size=10` | v3 批次限制 | 可放宽到 20（可选，不改也正确） |

### 3.2 构造点（11 处，收口到工厂函数）

新增 `get_embedding_client()`（`src/config/settings.py` 或客户端模块内），内部按配置实例化；以下各点改为调用工厂：

| 文件 | 行 | 场景 |
|---|---|---|
| `src/knowledge/service.py` | 664、1405 | 知识库入库向量化 / 检索 query |
| `src/api/data_analysis.py` | 1147 | schema 文本向量化（管理后台 API） |
| `src/services/data_analysis/schema_saver.py` | 133 | 数据表 schema 入库向量化 |
| `src/tools/data_analysis/analysis_agent.py` | 260 | 数据分析工具 |
| `src/tools/knowledge/knowledge_base_tool.py` | 111 | 知识库检索工具 |
| `src/tools/knowledge/attraction_search_tool.py` | 63 | 景点检索（模式 B） |
| `src/tools/knowledge/hotel_search_tool.py` | 68 | 酒店检索（模式 B） |
| `src/skills/travel-quote/scripts/attraction_retriever.py` | 48 | 行程方案技能 |
| `src/skills/travel-quote/scripts/hotel_retriever.py` | 47 | 行程方案技能 |
| `src/tenant_custom/hongtao_shop/service.py` | 132 | 宏陶商城产品同步 |
| `src/tenant_custom/lyjy_employment/base.py` | 92 | 聊易招聘内容同步 |
| `src/wechat_mp/service.py` | 3856 | 公众号内容同步 |

### 3.3 硬编码 `'text-embedding-v3'` 字符串点（改为读 `client.model` / 常量收口）

| 文件 | 行 | 性质 |
|---|---|---|
| `src/knowledge/service.py` | 197、793 | documents 落库 `embedding_model` 字段 |
| `src/services/data_analysis/schema_saver.py` | 229 | 同上 |
| `src/skills/travel-quote/scripts/attraction_retriever.py` | 340 | 同上（SQL VALUES 字面量） |
| `src/skills/travel-quote/scripts/hotel_retriever.py` | 325 | 同上 |
| `src/tenant_custom/hongtao_shop/service.py` | 53（`EMBEDDING_MODEL` 常量） | 常量改从工厂/配置取 |
| `src/tenant_custom/lyjy_employment/base.py` | 833、868 | documents 落库 / 更新 |
| `src/wechat_mp/service.py` | 135（`EMBEDDING_MODEL` 常量） | 同上 |
| `src/knowledge/retriever/hybrid_retriever.py` | 138 | 计费 fallback 默认值 |
| `src/services/session_record.py` | 229、1111 | 计费 fallback 默认值 |
| `src/services/billing.py` | 142、523 | 计费函数默认参数（兜底，实际调用方传 `client.model`） |

计费 fallback 默认值同步改为新模型名（仅为防漏兜底，主链路必须透传 `client.model`）。

### 3.4 计费单价行

- `deploy/init-postgres.sql:374`：新增 `INSERT INTO token_cost_prices (model_name, embedding_price_per_m) VALUES ('qwen3.7-text-embedding', 0.5)`。
- `deploy/db_update.yaml`：同一变更按增量块登记（`datetime` 取当前时刻、幂等 SQL、严格递增）。
- **风险**：`billing.py:544` 按模型名查单价，查不到则 `credit_cost=0` 静默漏计——单价行是切换的硬前置，与代码同批部署。

### 3.5 配置

- `configs/config.yaml` 新增 `embedding.model`（默认 `qwen3.7-text-embedding`）；`.env` 支持覆盖（部署脚本不 export，差异值写服务器 `.env`，遵守既有纪律）。
- 维度恒 1024 写入客户端（与 pgvector schema 绑定，不做配置项——避免误配导致 pgvector 写入报错）。

## 4. 分阶段计划

### 阶段 0：真机验证（硬前置）

在 agent2（254）用新模型名实测：

1. 老 SDK 入口 `TextEmbedding.call(model='qwen3.7-text-embedding', ...)` 是否可用；不可用则验证 `client.embeddings.create()` 形态及 base_url/workspace 参数需求。
2. `dimension=1024` 正常返回 1024 维向量；`text_type='document'` 参数被接受。
3. 用 v3 与新模型对同一批真实 query + chunk 做检索质量对比（top-k 重合率抽查）。
4. dashscope SDK 版本兼容性确认（必要时升级并在 PR 说明影响面）。

### 阶段 1：代码改造

- §3.1~3.5 全部改动点；新增单测覆盖工厂函数、限速预算取值、计费单价行存在性（隔离库集成用例，SQL 变更按 testing.md 纪律）。
- 按 `billing_audit.md` §3 自检（本改动不新增 LLM 调用点，仅核对 embedding 计费链路不回归）。

### 阶段 2：切换 + 全量重嵌入

- 低峰期执行，顺序：
  1. 部署新代码（单价行随 db_update.yaml 自动生效）→ 配置默认已是新模型；
  2. 运行重嵌入 backfill 脚本（新工具或运维脚本）：
     - 按 `documents.embedding_model='text-embedding-v3'` 找 doc → 取 chunks 文本 → 新模型 `embed_batch` → 替换 `chunks_vec` 对应行 → 回写 `documents.embedding_model='qwen3.7-text-embedding'`；
     - 顺带补齐 `chunks_vec` 缺失行（生产差值约 384 行）；
     - 分租户/分 doc 批处理，失败可重跑（幂等：以 `documents.embedding_model` 为游标）；
     - 重嵌入 token 照常计费落账（source_type 区分 backfill），费用归属按租户（客户侧存量维护成本）；平台侧存量费用低（合计 ≈ 3.3 元）可由平台承担，实施时按租户拆分统计；
  3. 冒烟：各租户知识库检索抽测、数据分析 schema 复用、travel-quote 检索。
- 私有云（聊易/诺度）：随各自环境更新脚本部署，重嵌入前先单独统计规模并确认客户 API key 配额。

### 阶段 3：验收与收尾

- 观察一周 `log_error` 无新模型相关报错（限流、维度、鉴权）。
- 计费核对：`chat_records` embedding 分项 token 与阿里云账单对账。
- 清理：确认稳定后从 `token_cost_prices` 保留 v3 单价行不删（历史账单可读），客户端代码中 v3 分支随旧类别名一并清理。

## 5. 风险与边界

| 风险 | 应对 |
|---|---|
| 老入口不兼容新模型，切换当日才发现 | 阶段 0 硬前置；代码改造预留新调用形态开关 |
| 窗口期向量检索降级 | 低峰执行 + 分钟级窗口 + FTS 兜底召回；提前群内公告 |
| 重嵌入中途失败导致部分租户新旧混杂 | backfill 以 `documents.embedding_model` 为游标幂等重跑；混杂期间检索质量降级但不报错，重跑收敛 |
| 限流预算算错（TPM 1M 比 v3 低） | 客户端限速随模型配置取值，单测锁定 11666 tokens/s |
| 漏补单价行 → 计费静默归零 | 单价行与代码同批部署；集成用例断言新模型单价存在 |
| 误配维度导致 pgvector 写入失败 | 维度恒 1024 不进配置 |

## 6. 明确不做（本轮边界）

- **不放宽 chunker 8192 上限**：qwen3.7 支持 131072，但改分块策略 = 全部 chunk 重建 + 上下文重建口径变化，成本与风险远大于收益；存量 chunk 结构保持不变。
- **不启用 instruct / 稀疏向量 / batch_size 放宽**：新能力留作后续独立优化（instruct 需 text_type=query 配套改造检索 query 通道，单独评估）。
- **不做双模型分桶检索**（方案 A 已否决）。
- **不迁移私有云存量**纳入本仓库计划——聊易/诺度按各自部署节奏执行，仅复用本文档脚本。

## 7. 关联文档

- API 快照：`ext/qwen3.7-text-embedding.md`
- 限流参考：`ext/qwen-llm-rate-limit.md`（v3 静态配额历史口径）
- 计费规范：[.claude/rules/billing_audit.md](../../.claude/rules/billing_audit.md)（§3.2 embedding 扫描、§4.2 计费模式）
- 知识库检索规范：[.claude/rules/knowledge_retrieval.md](../../.claude/rules/knowledge_retrieval.md)
- 向量库实现：`src/knowledge/vector_db/vector_db.py`、表结构 `deploy/init-postgres.sql:588`（`chunks_vec.embedding vector(1024)`）
