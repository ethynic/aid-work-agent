# 系统核心表用途与关系

2026-10-30 W15存量升级登记：`agent_runners.wake_at`、八项`chat_records`累计BIGINT字段及历史/WeCom待处理索引的结构不变；针对已完成master 2026-10-29 15:50迁移的环境，在2026-10-30 10:00追加幂等补齐块，避免旧水位跳过。须验证真实master存量库升级及重复执行保留计量/积分；不修改迁移框架。见[W15计划](../plans/plan-wecom-cli-group-chat-experiment.md#w15-最小修复实施计划2026-10-30)。

> 本文档介绍智能体系统核心数据表的用途和相互关系，仅覆盖非 `bs_` 前缀的系统表。
> `bs_` 开头的业务表由各子智能体自行管理，不在此文档范围内。

`wecom_scheduled_send_settings` 保存 Portal 管理的企微定时消息平台单价覆盖值。表最多一行，`unit_price` 为非负两位小数，缺行或空值使用 `0.50`。授权时将适用单价冻结到 `bs_wecom_scheduled_sends` 执行记录，后续改价只影响新授权。

> 2026-07-21 社媒营销智能体 outbound 模块 B0.5 例外登记：新增托管登录态表
> `bs_outbound_account_sessions`。存知乎/小红书等 web 操作型连接器的 Playwright
> `storage_state`（cookies + localStorage）**加密 blob**，跨 run 维持登录态（设计
> §7.3 / §10）。`storage_state_encrypted` 由应用层 `encryption_manager` 加密，
> **绝不存储明文 cookie**；读写按 `(tenant_id, account_id)` 强制过滤，状态机
> `active → expired / revoked`。源码：`src/social_media/outbound/account_session_store.py`。
> 表 DDL 已同步 `deploy/init-postgres.sql` 与 `deploy/db_update.sql`。商机池 3 表
> (`bs_outbound_leads` / `_lead_interactions` / `_outreach_actions`) 由并行智能体开发。

> 2026-09-12 端侧会话任务 C1 系统表族登记：新增 `session_task_*` 11 张系统表
> （`session_tasks`/`session_task_specs`/`session_task_assignments`/
> `session_task_events`/`session_task_messages`/`session_task_batches`/
> `session_task_decisions`/`session_task_execution_links`/`session_task_texts`/
> `session_task_confirmations`/`session_task_cost_reservations`，通用编排协议，
> 不存业务话术）。DDL 三处同步：`deploy/init-postgres.sql`、
> `deploy/db_update.yaml`（2026-09-12 22:30:00 块）、
> `src/session_tasks/init_tables.py`。关键约束：占用唯一部分索引
> `idx_session_tasks_occupancy`（未终结已发布状态一会话一任务）；assignments
> 当前行部分唯一；events 双唯一（assignment+local_seq / event_id）；decisions
> 五元唯一 + opening 跨 spec_revision 部分唯一；texts 为 secret_crypto Fernet
> 受控文本（goal/policy/正文等，无明文副本）；confirmations 一次性发布确认
> （10 分钟有效）；cost_reservations 为预算预留幂等账（C3 接 client_usage_logs
> 结算）。业务配套：`session_tasks_idempotency_keys`（API 幂等，模块自建不进
> db_update.yaml，同 weixin_marketing_idempotency_keys 先例）；业务表
> `bs_weixin_conversation_bindings`（src/weixin_conversation 自建，pending 骨架，
> verified 仅接受受信 Provider 真机证据）。

> 2026-09-09 微信营销自动化 P2 例外登记：新增基础设施表
> `weixin_marketing_idempotency_keys`（非 bs_ 前缀，API 请求幂等去重，同
> `desktop_agent_turn_requests` 先例）。scope=(tenant_id, user_id, route,
> idempotency_key) 唯一，`request_digest` 为「请求路径+请求体规范化 JSON」摘要
> （同 key 异 payload → 409）；仅存响应 JSON 与状态码，不存业务正文；pending
> 占位超 10 分钟 TTL 可被接管（崩溃兜底）。DDL 双轨：`deploy/init-postgres.sql`
> 与 `src/weixin_marketing/api.py` `_IDEMPOTENCY_DDL`（模块幂等自建）；不进
> db_update.yaml；按 tenant_id 物理清理。

> 2026-09-10 微信营销自动化 P4-B 例外登记：新增事件闭环 4 表（合并一条；非 bs_
> 前缀基础设施/示例表，同幂等键表先例：模块幂等自建，DDL 双轨
> `deploy/init-postgres.sql` 与 `src/weixin_marketing/event_sources.py`
> `_TABLES_DDL` / `internal_event_example.py` `_EXAMPLE_DDL`，不进 db_update.yaml）：
> `weixin_marketing_event_source_keys`（webhook 源 HMAC 签名密钥版本行，Fernet
> 密文存储；rotate 时旧 active→retiring+retire_at 并行窗，UNIQUE(source_id,key_id)
> /UNIQUE(source_id,key_version) 仲裁并发；按 tenant_id 物理清理，孤儿行
> source 不存在即无引用可清）、`weixin_marketing_webhook_nonces`（nonce 防重放，
> 消耗与事件接纳同事务，TTL 900s 由 event_match_tick 清理；无 tenant 列，按
> source_id 子查询清理且须先于 event_sources 删除）、
> `weixin_marketing_event_payloads`（受控事件 payload 持久化，tenant+hash 去重
> 复用；底座 events 行只存 payload_ref/hash；保留期清理属 P5/运维，登记未做）、
> `weixin_marketing_example_orders`（内部事件示例业务对象，P5 后真实业务事件源
> 参照；源侧 outbox 复用 desktop_automation_outbox 不另建表；按 tenant_id
> 物理清理）。

---

## 1. 表分类总览

系统表按功能分为以下类别：

| 类别 | 表数量 | 说明 |
|------|--------|------|
| 用户与认证 | 3 | 用户、Token、验证码 |
| 对话核心 | 4 | 会话、消息、记录、错误日志 |
| 渠道适配 | 2 | 渠道会话、渠道消息 |
| 知识库 | 5 | 分类、文档、文本块、向量、全文搜索 |
| 数字员工实例 | 3 | 实例、队列、回复风格 |
| SaaS 多租户 | 7 | 租户、订阅、支付、渠道配置、用户授权、防滥用绑定、防滥用事件 |
| 定时任务 | 2 | 任务定义、执行日志 |
| Prompt 版本管理 | 5 | 注册表、版本、标签、草稿、分段 |
| 子智能体配置 | 4 | 环境变量、知识库关联、定义、Prompt 分段 |
| 其他 | 4 | Token 成本、远程凭据、邮箱配置、数据连接器 |

---

## 2. 用户与认证

### 2.1 `users` — 用户表

系统所有用户的基础信息，支持多种登录方式（密码、手机验证码、企业微信 OAuth）。

**关键字段**：
- `user_id` — 全局唯一用户标识
- `role` — 角色（`user` / `tenant_admin` / `platform_admin`）
- `tenant_id` — 所属租户（平台管理员为空）
- `source` — 注册来源
- `gender` — 性别（SMALLINT，0未知/1男/2女，企微 `kf/customer/batchget` 返回值，渠道用户注册/更新时落库）

**约束**：同一租户内手机号唯一（`idx_users_tenant_phone`）。

### 2.2 `tokens` — 会话 Token 表

用于多进程共享登录状态。存储一次性认证 Token，替代传统的 JWT 或 Session。

**关系**：`users.user_id` ← `tokens.user_id`

### 2.3 `sms_codes` — 验证码表

手机登录时的一次性验证码，通过 `expires_at` 和 `used` 字段控制有效期和使用状态。

---

## 3. 对话核心

### 3.1 `chat_sessions` — 会话表

用户与智能体的一次对话会话。一个会话包含多条消息和一条或多条记录。

**关键字段**：
- `session_id` — 会话唯一标识
- `subagent_id` — 关联的子智能体 ID
- `instance_id` — 关联的数字员工实例 ID
- `context_data` — 会话上下文（JSON），用于跨轮次保持状态

**关系**：
- `chat_messages.session_id` → `chat_sessions.session_id`（一对多）
- `chat_records.session_id` → `chat_sessions.session_id`（一对多）
- `agent_instances.instance_id` ← `chat_sessions.instance_id`

### 3.2 `chat_messages` — 消息表

**仅存储 web 端**用户与 AI 之间的每一条消息，用于前端展示聊天历史和构建对话上下文。第三方渠道（wecom_kf/wecom/dingtalk/feishu 等）的消息走 [`channel_messages`](#42-channel_messages--渠道消息表)，**不写本表**（详见 [3.5 节](#35-网页会话-vs-渠道会话) 的分离规则）。

**关键字段**：
- `role` — 消息角色（`user` / `assistant` / `system` / `tool`）
- `content` — 消息文本内容
- `metadata` — 附加信息（JSON），如工具调用详情

**与 `chat_records` 的区别**：

| 维度 | `chat_messages` | `chat_records` |
|------|----------------|----------------|
| 粒度 | 单条消息（最小单元） | 完整对话交互（用户输入+助手回复） |
| 用途 | 消息展示、上下文构建 | 用量统计、计费、审计、性能监控 |
| 数据 | 简单的 role/content/metadata | 含 token 统计、执行详情、状态等 |

两个表存在内容冗余但设计合理，服务于不同业务目的。

2026-10-22长期归档消费增量（本地独测及CR通过，未部署）：`chat_messages`新增复合索引`idx_chat_messages_session_id(session_id,id)`，用于同会话受权runner归档的有界ID历史分页，标准/Nuodu初始化与`db_update.yaml`幂等升级同步。新分页直接读取PG，原最近消息/Redis缓存入口保持；在SQL中先过滤不可展示工具声明，再取有限窗口。读取协议及独测状态见[休眠计划第17节](../plans/plan-agent-runner-durable-sleep.md#17-复审修复与验证2026-10-22)。

### 3.3 `chat_records` — 会话记录表

每次完整对话（用户输入 → AI 回复）的处理记录，是计费和审计的核心数据源。

**关键字段**：
- `total_token_count` / `prompt_tokens` / `completion_tokens` / `cached_input_tokens` — Token 消耗明细
- `model` / `provider` — 使用的大模型和提供商
- `agent_iterations` — 智能体循环迭代次数
- `subagent_calls` — 子智能体调用记录（JSON）
- `duration_ms` — 对话耗时；持久Runner记录累计活跃attempt毫秒，不含park后的休眠
- `status` — 执行状态（`completed` / `failed` / `cancelled`；持久Runner增量结算期间可为`running`）
- `source_type` — 来源类型（`chat` 网页端 / `wecom` / `dingtalk` / `feishu` / `wecom_kf` 等渠道端）

2026-10-22长期任务复审修复（本地独测及CR通过，未部署）：`total_token_count`、`prompt_tokens`、`completion_tokens`、`cached_input_tokens`、`agent_iterations`、`duration_ms`、`embedding_tokens`、`asr_calls`由INTEGER扩大为BIGINT，避免同一record跨长期attempt累计溢出。两套初始化DDL及`db_update.yaml`的原位幂等迁移已在隔离PG验证，原数据、价格和record归属不变；实际独测/CR状态见[休眠计划第17节](../plans/plan-agent-runner-durable-sleep.md#17-复审修复与验证2026-10-22)。

**关系**：
- `chat_records.user_id` → `users.user_id`
- `chat_records.tenant_id` → `tenants.tenant_id`
- `chat_records.session_id` → `chat_sessions.session_id`（网页端）或 `channel_sessions.session_id`（渠道端），无外键约束

### 3.4 `log_error` — 错误日志表

平台级错误日志，仅平台管理员可见。记录系统运行时的异常，支持状态跟踪和处理流程。

**关键字段**：
- `module` — 错误来源模块（如 `agent.py:process_message:1234`）
- `status` — 处理状态（`unprocessed` / `processed` / `ignored`）
- `processed_by` / `processed_at` — 处理人和时间

**清理**：APScheduler 每日 00:30 分批删除超 15 天记录（`src/scheduler/manager.py` `_run_log_error_cleanup`，走 `idx_log_error_timestamp` 索引）；平台管理员手动清理端点（`src/api/admin_error_logs.py`）保留 30 天口径不变。

### 3.5 网页会话 vs 渠道会话

系统存在两套会话存储体系，服务不同的接入场景。

> **⚠️ 严格分离规则**：`chat_sessions`/`chat_messages` **只给 web 端**用；`channel_sessions`/`channel_messages` 等 `channel_` 前缀表**只给第三方渠道**用。**读写都按来源走对应表，严禁混用**（渠道消息绝不写/读 `chat_messages`，反之亦然）。上下文重建必须按会话来源分流（`is_channel_session` 判定），不能靠 fallback，否则迁移期残留数据会劫持真实对话。`chat_records` 是唯一两端共用的表（靠 `source_type` 区分），但不参与上下文重建。详见 [context-reconstruction-pitfalls.md](../incidents/context-reconstruction-pitfalls.md)。

| 维度 | 网页端 | 渠道端 |
|------|--------|--------|
| 存储表 | `chat_sessions` + `chat_messages` | `channel_sessions` + `channel_messages` |
| 会话管理 | 用户可点击"新会话"按钮创建多个会话 | 无可操作按钮，按 `(tenant_id, channel_type, channel_user_id, subagent_id, channel_chat_id)` 唯一确定。`channel_chat_id` 为空时退化为前四元组（wecom/dingtalk/feishu 等单会话场景）；非空时同一渠道用户可在不同客服账号/群下各自独立会话（如 wecom_kf 不同客服账号 open_kfid） |
| 生命周期 | 用户主动创建/切换/删除 | 首次发消息时自动创建，无用户主动删除入口（代码层面支持删除） |
| 用途 | 前端展示聊天历史 + 构建对话上下文 | 同上，但需额外记录渠道特有字段（渠道类型、渠道用户ID等） |

**两种会话的生命周期差异**：

```
网页端：用户 ──→ 会话A（多轮对话）
             ──→ 点击"新会话" ──→ 会话B（新的多轮对话）
             ──→ 删除会话A ──→ chat_sessions/chat_messages 记录删除

渠道端：渠道用户 ──→ 首次发消息 ──→ 自动创建会话（按五元组确定，channel_chat_id 非空时纳入唯一性）
                  ──→ 持续对话 ──→ 消息追加到该渠道会话
                  ──→ 换客服账号/群（channel_chat_id 变化）──→ 新建独立会话（独立上下文与计费归属）
                  ──→ 无可操作按钮，无用户主动删除入口
```

> **多会话场景说明**：同一租户、同一渠道、同一子智能体下的同一渠道用户，可因 `channel_chat_id`（wecom_kf 为客服账号 `open_kfid`，其它渠道将来为会话/群 id）不同而建立多个会话。会话按 `channel_chat_id` 拆分后，各账号/群拥有独立上下文和独立积分计费归属，避免不同客服账号间的消费互相串扰。

**`chat_records` 与两套会话的关系**：

无论是网页端还是渠道端，每次完整对话（用户输入 → AI 回复）都会在 `chat_records` 表创建一条记录，用于**计费和审计**。`chat_records` 独立于会话的生命周期：

- **删除网页会话时**：仅删除 `chat_sessions` 和 `chat_messages` 中的记录，`chat_records` **不删除**
- **删除渠道会话时**：仅删除 `channel_sessions` 和 `channel_messages` 中的记录，`chat_records` **不删除**
- **原因**：`chat_records` 是计费和审计依据，必须保留完整历史
- **`chat_records` 的 `session_id` 字段**：可以指向 `chat_sessions.session_id`（网页端）或 `channel_sessions.session_id`（渠道端），靠 `source_type` 字段区分来源（`chat` / `wecom` / `dingtalk` / `feishu` / `wecom_kf` 等）

```
chat_sessions / channel_sessions（会话）
    ↓ 1:N（创建记录时，session_id 关联到来源会话）
chat_records（计费记录，独立存储，不随会话删除）
```

---

## 4. 渠道适配

### 4.1 `channel_sessions` — 渠道会话表

企业微信、钉钉、飞书等第三方渠道的会话管理。与网页端会话（`chat_sessions`）的核心差异见 [3.5 节](#35-网页会话-vs-渠道会话)。

**关键字段**：
- `channel_type` — 渠道类型（`wecom` / `wecom_kf` / `dingtalk` / `feishu`）
- `channel_user_id` — 渠道侧的用户标识
- `channel_chat_id` — 渠道侧的聊天标识，**通用字段**：wecom_kf 渠道为客服账号 `open_kfid`，其它渠道为会话/群 id（dingtalk/feishu/wecom 群等）。为空时（单会话场景）不参与会话唯一性；非空时纳入 session_id 生成与会话查找，使同一渠道用户在不同账号/群下各自独立会话

### 4.2 `channel_messages` — 渠道消息表

渠道会话中的消息，支持多种消息类型和附件。

官网客服使用两个专用部分唯一索引。`uq_web_c_messages_runner_final` 对无 `kind` 的非空 Runner 终态回复按会话和 `runner_id` 防重。`uq_web_c_messages_client_request` 按会话、角色和 `client_request_id` 防重，允许同次请求分别写入用户消息与助手直接回复。两者均要求 `session_id` 以该消息的租户 ID 加 `_web_c_` 开头。2026-11-17 迁移批次原子替换此前的全渠道索引，保留原有消息。

**关键字段**：
- `message_type` — 消息类型（`text` / `image` / `file` 等）
- `attachments` — 附件信息（JSON）

**关系**：
- `channel_messages.session_id` → `channel_sessions.session_id`

---

## 5. 知识库

知识库采用 RAG（检索增强生成）架构，包含解析 → 分块 → 嵌入 → 向量检索 + 全文检索的完整链路。

```
documents（文档元数据）
    ↓ 1:N
chunks（文本块）
    ↓ 1:1                  ↓ 1:1
chunks_vec（向量）      chunks_fts（全文搜索）
```

### 5.1 `knowledge_categories` — 知识库分类表

租户级知识库分类，按 `source_type` 区分不同来源（如 `upload`、`url`、`attraction_resource` 等）。

**关键字段**：
- `parent_id` — 父分类 ID（自引用，NULL=顶级分类，支持任意级树形分类；`UNIQUE(tenant_id, source_type)` 保留，子分类 source_type 租户内仍全局唯一）

**关系**：`documents.source_type` → `knowledge_categories.source_type`（逻辑关联，恒为**顶级**分类代号）；`documents.sub_category` → 子分类 `knowledge_categories.source_type`

### 5.2 `documents` — 文档表

上传文档或知识条目的元数据，包含文件信息、处理状态和摘要。

**关键字段**：
- `source_type` — 来源类型（**恒为顶级分类代号**，使 LLM 提示词注入/跨租户共享/检索过滤按 source_type 精确匹配的逻辑零改动）
- `sub_category` — 文档直接所属子分类代号（顶级分类下的文档为 NULL；检索/共享/LLM 均按 source_type=顶级，不受影响）
- `file_type` / `file_path` / `file_size` — 文件信息
- `total_chunks` — 分块数量
- `embedding_model` — 使用的嵌入模型
- `raw_text` — 提取的原始文本
- `upload_content_hash` — 文件上传的同租户内容判重依据，随有效文档保留。历史任务过期不影响它，未经过该上传入口的文档留空。
- `summary` — AI 生成的文档摘要
- `uuid` — 带前缀的业务唯一 ID（如 `doc_abc123def456`）
- `origin` — 内容来源（默认 `manual_upload`；外部源如 `wechat_mp`，2026-09-14 公众号入知识库 WP1 新增）
- `external_id` — 外部源规范身份（如公众号 `appid:article_id:item_key`）；`UNIQUE(tenant_id, origin, external_id) WHERE external_id IS NOT NULL` 部分唯一索引防重
- `status` — 生命周期（默认 `active`；外部源软删除置 `deleted`）
- `expires_at` — 时效截止时间（NULL=永不过期；仅限制检索，过期仍可管理查看）

#### 导入执行归属

`knowledge_ingest_tasks`、`tdoc_import_items` 和 `lxkb_import_items` 中的 `claim_version` 每次领取递增，`lease_until` 用数据库时间记录到期时刻。续租和写回要求租户、任务、轮次、执行中状态及未过期租约都匹配。成功写回与文档、分块、向量、来源映射、批次汇总及本次用量落账共用事务。详见[开发计划](../plans/plan-knowledge-import-reliability.md)。

旧版腾讯文档和乐享的无租约 `running` 项可能已落账。升级时同租户、同来源、同非空版本的映射指向有效文档才恢复成功。其余旧执行显示失败并提醒核实后手动重试。新版本有领取轮次的任务仍按租约接管。

### 5.3 `chunks` — 文本块表

文档经过分块处理后的文本片段，是检索的基本单元。

**关键字段**：
- `doc_id` — 所属文档 ID
- `chunk_index` — 块在文档中的位置序号
- `text` — 分块后的文本内容
- `tokens` — Token 数量
- `uuid` — 带前缀的业务唯一 ID（如 `chunk_abc123def456`）

### 5.4 `chunks_vec` — 向量表

使用 pgvector 扩展存储文本块的向量嵌入，支持 HNSW 索引和余弦相似度搜索。

**关系**：`chunks_vec.chunk_id` → `chunks.id`（1:1）

### 5.5 `chunks_fts` — 全文搜索表

使用 PostgreSQL tsvector 实现全文检索，与向量搜索配合实现混合检索。

**关系**：`chunks_fts.chunk_id` → `chunks.id`（1:1）

---

## 6. 数字员工实例

### 6.1 `agent_instances` — 智能体实例表

租户创建的数字员工实例（如"外贸小明"），是用户实际交互的对象。

**关键字段**：
- `subagent_type` — 子智能体类型
- `instance_name` — 实例名称（用户可见）
- `status` — 运行状态（`idle` / `busy`）
- `current_session_id` / `current_user_id` — 当前锁定会话和用户
- `locked_at` / `lock_expires_at` — 锁定时间，用于并发控制
- `reply_style_id` — 绑定的回复风格 ID
- `bound_channel_type` — 绑定的渠道类型
- `allowed_skills` — 允许使用的技能列表

**关系**：
- `agent_instances.tenant_id` → `tenants.tenant_id`
- `agent_instances.subscription_id` → `subscriptions.subscription_id`
- `agent_instances.reply_style_id` → `reply_styles.style_id`
- `chat_sessions.instance_id` → `agent_instances.instance_id`

### 6.2 `agent_instance_queue` — 实例等待队列表

当数字员工实例正在服务其他用户时，新请求进入此队列等待。

**关键字段**：
- `position` — 队列中的位置
- `status` — 状态（`waiting` / `ready` / `expired` / `cancelled`）
- `wait_timeout_at` — 等待超时时间

**关系**：`agent_instance_queue.instance_id` → `agent_instances.instance_id`

### 6.3 `reply_styles` — 回复风格表

租户级回复风格配置，可绑定到数字员工实例上，控制 AI 的回复语气和风格。

**关键字段**：
- `style_id` — 风格标识
- `content` — 回复风格的提示词内容
- `version` — 版本号
- `is_active` — 是否启用

---

## 7. SaaS 多租户

### 7.1 `tenants` — 租户表

企业租户的基础信息，是整个 SaaS 体系的核心实体。

**关键字段**：
- `plan` — 套餐类型（`basic` / `standard` / `enterprise`）
- `max_instances` — 允许的最大数字员工实例数
- `max_users` — 允许的最大用户数
- `expire_at` — 到期时间（时分秒为 23:59:59，当天仍可登录，空表示永久有效）
- `tenant_code` — 租户短代码，用于 URL 路径

### 7.2 `subscriptions` — 订阅表

租户订阅数字员工服务的记录，包含配额和计费信息。

**关键字段**：
- `subagent_type` — 订阅的子智能体类型
- `instance_quota` — 实例并发配额
- `token_quota` — Token 配额（-1 表示不限制）
- `tokens_used` — 已使用 Token 数
- `status` — 订阅状态
- `payment_status` — 支付状态
- `starts_at` / `expires_at` — 订阅生效和到期时间

**关系**：
- `subscriptions.tenant_id` → `tenants.tenant_id`
- `agent_instances.subscription_id` → `subscriptions.subscription_id`

### 7.3 `payment_orders` — 支付订单表

租户购买订阅时产生的支付记录。

**关系**：
- `payment_orders.tenant_id` → `tenants.tenant_id`
- `payment_orders.subscription_id` → `subscriptions.subscription_id`

### 7.4 `tenant_channel_configs` — 租户渠道配置表

租户在各渠道（企业微信、钉钉、飞书、微信公众号内容等）上的配置信息。

**关键约束**：
- `uq_tenant_channel_configs_wechat_mp_appid`：wechat_mp 同租户同 appid 部分唯一索引
  （`(tenant_id, config->>'appid') WHERE channel_type='wechat_mp'`，公众号内容入知识库 WP4，设计 §4）

**敏感字段**：wechat_mp 类型的 config JSON 中敏感字段 Fernet 加密存储
（公共原语 `src/core/secret_crypto.py`，主密钥 settings.app.secret_key → APP_SECRET_KEY → RPA_SECRET_KEY）。

**关系**：`tenant_channel_configs.tenant_id` → `tenants.tenant_id`

### 7.5 `user_agent_permissions` — 用户级数字员工授权表

控制哪些用户可以使用哪些数字员工。

**关系**：
- `user_agent_permissions.user_id` → `users.user_id`
- `user_agent_permissions.tenant_id` → `tenants.tenant_id`

---

### 7.6 `abuse_policies` — 防滥用规则绑定表

租户管理员按作用域勾选防滥用规则（一个作用域一行，`policies` 空数组即等效停用）。设计见 [anti-abuse-policy-design.md](saas/anti-abuse-policy-design.md)。

**关键字段**：
- `scope_type` — 作用域（`tenant` 兜底 / `user` 内部用户 / `channel` 渠道配置）
- `scope_id` — tenant_id（兜底行）/ users.user_id / tenant_channel_configs.config_id
- `mode` — 行级模式（`observe` 只记事件 / `enforce` 真拦截），整绑定统一
- `policies` — JSONB 数组 `[{rule_id, params}]`

**约束**：`uq_abuse_policies_scope` — `(tenant_id, scope_type, scope_id)` 唯一。

---

### 7.7 `abuse_events` — 防滥用触发事件表

观察与拦截都记录的触发事件，审计 + 阈值校准数据源。同键 `(tenant_id, user_id, rule_id, action)` 1 小时内去重写入（应用层保证），表只追加不更新，初期不清理。

**关键字段**：
- `user_id` — 触发用户（渠道绑定下为实际消耗的渠道用户；外部用户未映射为 NULL）
- `rule_id` — 触发规则（Phase 1 仅 `credit_budget`）
- `action` — `logged` | `warned` | `blocked` | `terminated`
- `detail` — JSONB 触发时快照（阈值、实际值等）

**索引**：`idx_abuse_events_tenant_time` / `idx_abuse_events_scope` / `idx_abuse_events_user`。

**关系**：`abuse_policies.tenant_id` / `abuse_events.tenant_id` → `tenants.tenant_id`

---

## 8. 定时任务（v2 Runner 化重建）

> 2026-10-28 随 Runner 化重构整体重建（[设计](scheduled-task-runner-refactor-design.md) §9）：旧 `scheduled_tasks`/`scheduled_task_logs`/`scheduled_task_deliveries` 三表已删除（功能零存量用户，无数据迁移）。**执行历史不再有独立日志表**——由 `agent_runners`（执行事实）+ 任务会话消息（`chat_sessions.metadata.scheduled_task` 标记）构成。

### 8.1 `scheduled_tasks` — 定时任务表

用户定时任务的唯一真源：任务定义、调度规则、到期认领 pending 槽与执行统计。到期由 dispatch 循环原子认领（`claim_due` 单条 UPDATE），每次触发向 AgentRunner 提交持久任务执行。

**关键字段**：
- `task_id` — `sched_` 前缀全局唯一标识；幂等键 = `{task_id}:{pending_occurrence_key}`
- `tenant_id` / `user_id` — 任务属主（读写均带归属条件，fail-closed）
- `name` / `task_prompt` — 任务名与自包含任务定义（不得依赖创建会话的隐含上下文）
- `attachments` — JSONB 受权资源引用（file_id 等），创建时固化，随每次执行提交
- `profile_id` / `instance_id` — 创建时从工具执行上下文继承的智能体身份
- `schedule_type` — `daily` / `weekly` / `monthly` / `interval` / `once`
- `cron_expression` / `interval_seconds` / `run_at` — 调度规则（`run_at` 为 once 专用）
- `start_at` / `ends_at` — 循环任务可选时间窗（2026-11-03，设计 §15）：窗口判定 `start_at <= 计划触发点 < ends_at`（结束边界不含）；旧行均为 NULL 表示无限期，无数据回填。窗口只限制自动计划触发点，已受理执行不受截断；窗口耗尽后由终态钩子/调度扫描置 `completed`，manual 触发不受窗口限制。租户级每人活跃任务上限存于 `tenants.settings.scheduler.max_tasks_per_user`（JSON 覆盖值，无覆盖时取配置默认）
- `session_id` — UNIQUE，任务专属会话（chat_sessions 行，metadata 带 `scheduled_task` 标记），执行结果的存储容器
- `notification_target_id` — 旧列，`notification_targets` 引用（存量任务直选渠道目标；发布侧继续快照 `notify_target_id` 兜底，写入口已下线）
- `notification_rule_id` — 可选，`notification_rules` 引用（`scheduled.task` 聚合规则，任务级选用；事件生成时快照 `notify_rule_id` 进参数，展开侧按规则级 targets 投递）
- `status` — `active` / `paused` / `completed` / `expired`
- `pause_reason` — `credit_blocked` / `profile_forbidden` / `tenant_unavailable` / `definition_invalid` / `submit_conflict` / `submit_rejected` / `interrupted`
- `next_due_at` — 周期依据（认领时推进；once 认领后置 NULL）
- `pending_occurrence_key` / `pending_trigger` / `pending_retry_at` / `pending_snapshot` — 待提交触发槽：稳定标识（scheduled=认领的 due 值，manual=uuid）、触发原因（`scheduled`/`manual`）、提交重试时间、本次执行不可变提交快照（text/attachments/profile_id/instance_id/prompt_augmentations）。所有 pending 变更（clear/backoff）必须带 `pending_occurrence_key` 条件
- `last_run_at` / `last_status` / `total_runs` / `success_count` / `fail_count` — 执行统计（manual 与 scheduled 终态都计入；仅 `trigger='scheduled'` 终态消费 once 置 `completed`）

**索引**：`idx_scheduled_tasks_due(status, next_due_at)`（到期扫描）、`idx_scheduled_tasks_pending(pending_retry_at) WHERE pending_occurrence_key IS NOT NULL`（重试扫描，部分索引）、`idx_scheduled_tasks_owner(tenant_id, user_id, status)`（归属视图）。

**关系**：`scheduled_tasks.user_id` → `users.user_id`；`scheduled_tasks.session_id` → `chat_sessions.session_id`；执行事实经会话关联 `agent_runners.session_id`。

---

## 9. Prompt 版本管理

Prompt 版本管理提供系统提示词的版本控制、标签管理和草稿功能。

```
prompt_registry（Prompt 注册表，每个 Prompt 一条）
    ↓ 1:N
prompt_versions（版本记录，不可变，每次提交创建新版本）
    ↓ 1:N
prompt_labels（标签，如 "production" / "staging"，指向特定版本）

prompt_registry（同上）
    ↓ 1:1
prompt_drafts（草稿，每 Prompt 最多一条，未发布的修改）
```

### 9.1 `prompt_registry` — Prompt 注册表

每个被管理的 Prompt 在此注册一条记录，维护基础信息和最新版本号。

**关键字段**：
- `scope` / `scope_id` — Prompt 所属的作用域和具体实体（如 `agent` + `agent_id`）
- `prompt_type` — Prompt 类型
- `latest_version` — 当前最新版本号

### 9.2 `prompt_versions` — Prompt 版本表

存储每个版本的 Prompt 内容，不可变。

**关键字段**：
- `version` — 版本号（递增整数）
- `content` — Prompt 内容
- `variables` — 模板变量（JSONB）
- `model_config` — 模型配置（JSONB）
- `content_hash` — 内容哈希，用于去重和完整性校验
- `parent_version` — 父版本号，用于追踪变更来源

### 9.3 `prompt_labels` — Prompt 标签表

给特定版本打标签，如 `production`、`staging`、`beta` 等。标签是命名指针，可以快速切换。

**关系**：`prompt_labels.prompt_id` → `prompt_registry.id`

### 9.4 `prompt_drafts` — Prompt 草稿表

每 Prompt 最多一条草稿记录，用于保存未发布的修改。

**关键字段**：
- `base_version` — 基于的版本号

### 9.5 `subagent_prompt_sections` — 子智能体 Prompt 分段表

将子智能体的 System Prompt 拆分为多个可独立管理的段落（Phase 3.7）。

**关键字段**：
- `agent_id` — 子智能体 ID
- `section_key` — 段落标识（如 `role_definition`、`rules`、`examples`）
- `content` — 段落内容

**关系**：`subagent_prompt_sections.agent_id` → `subagent_definitions.agent_id`

---

## 10. 子智能体配置

### 10.1 `subagent_definitions` — 子智能体定义表

存储子智能体的元数据定义（Phase 2），包括能力描述、工具列表、技能列表等。

**关键字段**：
- `agent_id` — 子智能体唯一标识
- `triggers` — 触发条件（文件模式、关键词等，JSONB）
- `tools` — 可用工具列表（JSONB）
- `skills` — 可用技能列表（JSONB）
- `delegatable_to` — 可委托的其他子智能体（JSONB）
- `reply_style` — 回复风格
- `business_pages` — 关联的业务页面（JSONB）
- `knowledge_sources` — 关联的知识库来源（JSONB）

### 10.2 `subagent_env_vars` — 子智能体环境变量表

按租户和子智能体隔离的环境变量配置。

**约束**：`tenant_id + subagent_name + var_name` 联合唯一。

### 10.3 `subagent_knowledge_sources` — 子智能体知识库关联表

租户级子智能体与知识库的关联关系（Phase 3.2）。

**关键字段**：
- `sources` — 知识库来源列表（JSONB）

**约束**：`tenant_id + subagent_name` 联合唯一。

---

## 11. 其他系统表

### 11.1 `token_cost_prices` — Token 成本价表

存储各模型的 Token 单价，用于成本核算。

**关键字段**：
- `model_name` — 模型名称
- `input_price_per_m` — 输入 Token 单价（每百万 Token 价格，元）
- `output_price_per_m` — 输出 Token 单价（每百万 Token 价格，元）
- `is_multimodal` — 是否原生多模态（支持图片输入），2026-08-28 新增；TRUE 的模型（当前 kimi-k3、GLM-5.3-Flash、qwen-vl-max、qwen-vl-plus、qwen3-vl-flash）收到用户上传图片可直接进 content 数组原生理解，FALSE 维持先 OCR

### 11.2 `remote_credentials` — 远程连接凭据表

存储 SMB/FTP 等远程连接的凭据配置，供智能体访问外部文件系统。

**关键字段**：
- `connection_type` — 连接类型（`smb` / `ftp` / `sftp` 等）
- `password` — 加密后的密码
- `status` — 凭据状态

**关系**：`remote_credentials.user_id` → `users.user_id`

### 11.3 `user_email_settings` — 用户邮箱配置表

用户个人邮箱的 SMTP/IMAP 配置，用于邮件收发功能。

**关系**：`user_email_settings.user_id` → `users.user_id`（1:1）

### 11.3a `tenant_email_settings` — 租户邮箱配置表

租户级共用的企业邮箱 SMTP/IMAP 配置（密码加密存储），作为邮箱三层解析的
第 2 层兜底：用户个人邮箱（`user_email_settings`）-> 租户邮箱 -> 报错提示。
消费方：`src/skills/b2b-email-sender-1.0.0/scripts/mailbox_resolver.py`（AI获客发件与
回复监控 IMAP 同源）。系统 .env 邮箱（SMTP_*/IMAP_*）仅用于平台级通知，不进入本表。

**关键字段**：
- `tenant_id` — 租户隔离（active 记录每租户一条）
- `smtp_password` — 加密存储（encryption_manager），仅在脚本/工具层内存解密
- `status` — active / inactive（软删除）

**关系**：`tenant_email_settings.tenant_id` → `tenants.tenant_id`（1:1，active 态）

### 11.4 `data_connectors` — 数据连接器表

数据分析智能体使用的外部数据库连接配置。

**关键字段**：
- `db_type` — 数据库类型
- `password_encrypted` — 加密后的密码
- `imported_tables` — 已导入的表列表（JSONB）
- `last_sync_at` — 上次同步时间

**关系**：`data_connectors.tenant_id` → `tenants.tenant_id`

### 11.5 社媒运营表

社媒内容运营智能体与聚合平台使用以下租户业务表，均包含 `tenant_id` 并由 API/服务层强制过滤：

- `social_accounts`：平台账号、授权方式、密文凭证和能力声明。
- `social_content_plans`：周发布计划。
- `social_content_items`：计划下的日历条目。
- `social_content_masters`：平台无关内容母版、事实来源和内容 hash。
- `social_media_assets`：素材来源、授权和统一文件存储引用。
- `social_content_asset_links`：母版与素材关系。
- `social_content_variants`：面向具体平台账号的内容版本。
- `social_review_records`：审核记录，绑定 revision 和 content hash。
- `social_publish_jobs`：不可变发布快照、幂等键和发布状态。
- `social_publish_attempts`：每次平台调用或人工交接的脱敏摘要。
- `social_published_contents`：外部内容标识、链接和确认来源。
- `social_metric_snapshots`：原始指标与标准化指标快照。
- `social_data_import_batches`：视频号等人工数据导入批次。

### 11.6 巡检商机表（bs_outbound_*）

巡检商机模块（社媒营销智能体 §7）使用以下租户业务表，遵循 database_dev.md bs_ 规范。
**原文 PII 加密存储**（`encryption_manager`）、**同 tenant 去重指纹 UNIQUE**、**状态机**（new → contacted → qualified|invalid → converted）由应用层 `src/social_media/outbound/` 强制。

> `bs_outbound_account_sessions`（托管登录态加密存储）由登录态子系统负责，本段不覆盖。

### 11.7 桌面 CLI 无人值守自动任务底座（desktop_automation_*，P1-A 2026-09-08；P1 复审 2026-09-09 增补）

桌面 CLI 自动任务底座（docs/design/desktop-automation/desktop-cli-automation-design.md）使用的
12 张系统表 + 1 张本地通道许可表，统一规范：TIMESTAMPTZ / UUID 主键 / 无外键无触发器
（引用完整性在 Python 校验）/ `tenant_id` 一律 NOT NULL；任务族表 `user_id` NOT NULL，
events/outbox/audit/quota 等系统生成行 `user_id` 可 NULL。DDL 三处同步：
`deploy/init-postgres.sql`、`deploy/db_update.yaml`、`src/desktop_automation/init_tables.py`。

- `desktop_automation_subjects`：中立 subject registry（task/revision 复合引用；
  task 行持 `active_revision_ref` 与 `authorization_epoch` 授权快照，UNIQUE(tenant_id, scenario_key, kind, ref)）。
- `desktop_automation_schedules`：时间/事件订阅（interval 锚点、cron(mon..sun)、迟到宽限、
  一次性 `consumed` 留行对账；UNIQUE(tenant_id, scenario_key, revision_ref, trigger_key)）。
- `desktop_automation_event_sources` / `desktop_automation_events`：事件源 schema 与事件接纳
  （payload 只存 ref/hash；UNIQUE(tenant_id, source_id, external_event_id) 去重；
  eligible_revision_refs 快照固化匹配集合）。
- `desktop_automation_occurrences`：触发接纳账本（R11 规范触发键
  time/event/manual，外部 ID 先哈希；UNIQUE(tenant_id, scenario_key, task_ref, trigger_key)，
  INSERT ON CONFLICT DO NOTHING 幂等）。
- `desktop_automation_runs`：执行账本（短事务 lease/fence；§5.4 聚合终态
  succeeded/failed/cancelled/partial/unknown/expired；UNIQUE(tenant_id, occurrence_id)）。
- `desktop_automation_deliveries`：本轮第几条内容（effect=none/applied/unknown +
  phase=prepared/may_have_started/verified/unknown；UNIQUE(tenant_id, run_id, position)；
  不存场景正文/群名，只有 payload_ref/hash）。
- `desktop_automation_attempts`：一次操作尝试（invocation 唯一绑定、request_id 防重、
  predecessor_attempt_id 人工重试链；UNIQUE(invocation_id)）。
- `desktop_automation_evidence`：写后验证证据登记（P1 复审 R27/R28，2026-09-09）——
  applied+verified 落账前经适配器 `validate_evidence`（存在性与归属）+ 绑定交叉核对
  （invocation.device_id/attempt.request_id/delivery.target_ref/delivery.payload_hash）+
  `INSERT ... ON CONFLICT` 仲裁登记；UNIQUE(tenant_id, evidence_ref) 事务级防复用，
  冲突败者比对绑定（同操作幂等放行/他操作拒绝收敛 unknown）；迟到回执（R28）携带
  applied/verified 证据同样持久追加（原始判定不变）。
- `desktop_automation_audit_events`：底座审计（发布/暂停/许可/效果/接纳；只存受控引用/摘要）。
- `desktop_automation_outbox`：可靠投递（确定性 dedupe_key；UNIQUE(tenant_id, kind, dedupe_key)）。
- `desktop_automation_quota_buckets`：额度（scope_type tenant/task/target/account/resource
  固定顺序逐层 FOR UPDATE + 条件 UPDATE 预留；bucket_start 窗口对齐）。
- `local_tool_operation_permits`：写动作短期一次性许可（绑定 invocation/device/claim/
  request_id/target_version/payload_hash/epoch/resource；token 只存 hash；
  quota_reservation 持 R9 预留凭据）。
- 2026-10-27 WeCom未知入站恢复：原读取结果的私有`_wecom_inbound`只保存本批待处理位置，`_wecom_recovered`保存可重投影的恢复候选；客户端原文/迟到事实不改。`idx_lt_inv_wecom_inbound_pending`仅索引当前有待处理项的WeCom读取，按租户、用户、会话、原Runner/执行、设备及创建顺序有界扫描；消费后记录退出部分索引，不新增队列表。对应[W10计划](../plans/plan-wecom-cli-group-chat-experiment.md#w10-真机前综合收敛2026-10-27)。
- `local_tool_invocations.boss_ranking` JSONB 可空。仅 BOSS 按分数任务使用，云端在本批评分入库后写一次，保存当前段评分、原范围摘要及已用额度。发送结果沿原单人调用回执核对。
- `local_tool_invocations` v2 扩列：`provider_key`（NULL=旧聊天链路任何设备可领；非 NULL
  需设备能力含该 provider）、`business_kind`（'desktop_automation'）、`business_ref`、
  `dedupe_key`（部分唯一索引 (tenant_id, business_kind, dedupe_key) 幂等）、`deadline_at`
  TIMESTAMPTZ、`authorization_epoch`、`write_phase`（许可发放后置 may_have_started）。

- `bs_outbound_leads`：商机主表。来源平台/类型、外部内容 ID/URL、原文加密（`raw_text_encrypted`）、意向分、状态、分配销售、去重指纹（同 tenant 部分唯一索引）、接触要点、风险标记。
- `bs_outbound_lead_interactions`：商机互动/跟进记录。互动类型（note/call/email/dm/comment/visit/wechat/other）、内容、跟进人 `actor_user_id`。
- `bs_outbound_outreach_actions`：我方接触动作审计。动作类型（comment/dm/post）、渠道、内容快照、执行状态（默认 `draft`，需人审后推进）、审核人。

### 11.8 微信公众号内容入知识库表（bs_wechat_mp_*，WP1 2026-09-14）

公众号内容入知识库（docs/system/wechat-mp/wechat-mp-knowledge-ingestion-design.md §8 二审定稿）
使用的 4 张租户业务表，遵循 database_dev.md bs_ 规范（无外键无触发器，引用完整性在
Python 校验）。**队列语义**：`sync_runs` + `sync_items` 即执行队列——受理同事务建 queued
run + pending items，worker 按租户串行领取（事务内 queued→running）；`articles` 只维护文章
当前状态；`events` 是回调收件箱（先落库再返回 success）。DDL 三处同步：
`deploy/init-postgres.sql`、`deploy/db_update.yaml`、`src/wechat_mp/db.py`。

- `bs_wechat_mp_articles`：文章唯一当前态（`UNIQUE(tenant_id, external_id)`；
  original_url/fetch_url/external_id 分离；status 含 active/missing/deleted/alias/unconfirmed，
  alias 行经 `master_article_row_id` 指向主记录；`processing_status` + `next_retry_at` 失败退避；
  `doc_id` 关联 documents.id）。
- `bs_wechat_mp_events`：回调事件收件箱（`UNIQUE(tenant_id, config_id, event_key)` 幂等去重；
  pending/done/failed；`run_id` 关联受理批次）。
- `bs_wechat_mp_sync_runs`：同步运行账本兼执行队列（queued/running/success/partial_failed/
  skipped_no_credit/failed/interrupted；trigger_type=callback/scheduled/manual/agent/retry/recheck；
  **租户级 running 部分唯一索引** `uq_wechat_mp_runs_active WHERE status='running'`，与 Redis 锁
  同粒度；queued 不限条数可排队；owner_token/heartbeat_at 支撑 stale 回收）。
- `bs_wechat_mp_sync_items`：批次内逐篇任务（`UNIQUE(tenant_id, run_id, article_row_id)`；
  action=new/update/delete/restore/check；同批次别名重复项 status='skipped' 且
  `duplicate_of_item_id` 关联主 item；billing_status=pending/charged/failed/unknown/not_required）。

---

### 11.9 本地工具指定设备替换（2026-10-13）

- `local_tool_pairing_tickets.replacement_device_id UUID NULL`：登录用户明确选定的旧设备；普通配对码为 NULL。签发时校验 tenant/user 归属，重生成同目标使用单个事务作废旧码并创建新码。仅 `pairing_protocol: 2` 能消费替换票据。
- `local_tool_devices.replacement_device_id UUID NULL`：仅由服务端从已锁定票据写入的新设备→旧设备关系；设备名、指纹及客户端请求不能授予替换权限。
- `local_tool_devices.replacement_completed_at TIMESTAMP NULL`：新设备完成替换的幂等记录。普通配对、新设备刚注册时均为 NULL。
- `local_tool_devices.replaced_by_device_id UUID NULL`：旧设备的明确替换胜者。与撤销旧设备、清除旧 selected、写入新设备完成时间同一事务；旧设备已被手工撤销且无胜者仍可完成替换。两个新设备竞争同一旧设备时仅一个完成，另一个返回固定冲突，不能把手工撤销误当另一替换成功。
- 票据消费、新设备 INSERT 和关系登记一次 commit；异常全部 rollback。完成接口由新设备 token 鉴权，锁定并重验同 tenant/user 的新旧设备；不接收目标 id，不更新任务、执行事实或同账号其他设备，不自动选定新设备。
- 配对重生成、完成替换、手工撤销及选定操作共用按 tenant/user 的事务级 advisory lock，避免与全用户单选 UPDATE 的锁顺序冲突；配对消费另以票据行锁保证一次性。
- 新部署字段在 `deploy/init-postgres.sql`；现有环境由初始化的 `deploy/db_update.yaml` 增量块幂等添加。

### 11.10 Runtime 干净安装注册协议3（2026-10-14，待部署）

2026-10-14补偿登记：agent2代码发布后，存量`_db_update_applied.last_datetime=2026-10-14 18:00:00`使原17:00块被跳过，注册三列及索引未创建。追加`2026-10-14 22:45:00`同结构幂等迁移，不回拨已有水位，不修改设备/任务数据；用户授权后的复查已确认agent2结构齐全及22:45水位，助手没有重复写库，正式库只读确认水位为13日17:00、尚待发布。详情见 [Runtime 架构设计 §7](runtime-plugin-host-architecture-design.md#7-runtime-ui-与产品壳)的开发完成记录（原干净安装计划已清理）和[复盘](../incidents/runtime-registration-migration-watermark-incident.md)。

- `local_tool_devices.registration_id UUID NULL`：客户端以现有256-bit随机token与DPAPI保存的注册UUID；部分唯一索引 `uq_lt_devices_registration` 保证一次注册只建一设备。旧协议记录为空。
- `registration_request_hash TEXT NULL`：规范JSON不可变意图摘要（name/platform/runtime_version/capabilities/machine_fingerprint/previous token hash/protocol=3）；凭据、OTP均不明文落库。`registration_code_hash TEXT NULL` 保存首次票据hash，以核对仍带码的重试。
- 协议3首先锁注册ID并验证设备token hash、意图摘要及可选票据hash；恢复请求可无code，无需重新消费票据。已撤销设备明确拒绝，不重新选定、撤销或复活。新的注册事务按注册→tenant/user→票据/设备的顺序锁定，完成票据消费、创建、已验证原身份撤销与新设备自动单选。
- 替换码以票据目标为准；普通码仅对同tenant/user且active的原token设备进行替换。原凭据未知/损坏或同账号已revoked不阻断干净注册；有记录但跨tenant/user明确拒绝、不消费码。替换目标的 `replaced_by_device_id` 仍仲裁唯一胜者；同账号其他设备仅清selected，不撤销。旧任务和执行事实保持原归属、原状态，不迁移、不标成功。企微会话登记、日报计划、定时发送计划与已停止自动聊天任务可由属主在页面显式换绑到当前设备（[运营设计 §9.7](../design/wecom/wecom-conversation-operations-design.md#97-配置换绑到当前设备2026-12-29)），属配置变更；执行事实仍不迁移。
- 协议1/2保留11.9行为。`POST /runtime/activate {}` 是旧协议暂存凭据迁移完成后的显式自动收尾，仅能选定鉴权token自身；拒绝请求指定任何目标，不用于每次启动的自动抢选。
- 新库及现有库增量定义分别维护于 `init-postgres.sql` 与 `db_update.yaml`；该段是待部署实现语义，不代表agent2已更新。
- 旧设备撤销后不能通过在途HTTP鉴权继续领取/续租或新签写许可：local claim、progress续租、write-authorize以及session task claim/renew在事务中先取设备active行 `FOR SHARE`，再锁任务/subject。撤销只锁设备不取任务锁，提交后的等待调用会重验并拒绝；不改旧任务结果事实。

### 11.11 Runtime 桌面实时画面会话表（2026-11-25，待部署）

`local_tool_screen_sessions` 记录一次「网页查看某台 Runtime 电脑实时桌面画面」的会话，同时是审计记录：谁在何时查看了哪台电脑、同机判定结果、走了哪条线路、何时因何结束。画面走 WebRTC 点对点直连，不经过服务器；服务器只做鉴权、记录会话、在两端之间转交建连信令。设计见 [runtime-screen-stream-design.md](runtime-screen-stream-design.md) 第 3、5 节，契约登记在共同契约 2.25。

- `id UUID`：会话编号，主键。
- `tenant_id TEXT`、`user_id TEXT`：发起查看的租户和账号（登录态取自服务端，不接受请求自报）。
- `device_id UUID`：被查看的 Runtime 设备，对应 `local_tool_devices.id`；不建外键。同一设备同一时间只允许一个未结束的会话，创建时在同一事务内锁设备行判断。
- `state TEXT`：`pending`（等待 Runtime 应答）→ `prepared`（Runtime 已应答）→ `connecting`（建立不含画面的连接）→ `verifying`（Runtime 确认观看设备）→ `streaming`（画面传输中）→ `ended`。状态由信令触发、服务器判定。
- `end_reason TEXT`：`viewer_closed`（网页关闭或点结束）、`runtime_stopped`（Runtime 端停止）、`runtime_rejected`（Runtime 端拒绝）、`same_machine`（确认是本机，未采集）、`machine_check_unknown`（无法确认，未采集）、`connect_failed`（当前网络无法直连，未采集）、`renewal_timeout`（Runtime 连续 30 秒没拿到续期）、`resource_busy`（这台电脑正在执行任务，降低画质后资源仍然不足）、`device_offline`（30 秒内未应答）、`runtime_offline`（传画面期间设备心跳超时）。中间七个由 Runtime 报告，服务器只接受这七个；`viewer_closed`、`device_offline`、`runtime_offline` 只由服务器判定，超时收敛时服务器也会写入 `viewer_closed`、`connect_failed`、`machine_check_unknown`。
- `verdict TEXT`：同机判定结果，由服务器按 Runtime 的信令得出。报告 `streaming` 记 `other`（确认不是本机）；以 `same_machine` 结束记 `same`；以 `machine_check_unknown` 结束记 `unknown`；其余为空。
- `path TEXT`：实际线路，`lan`（局域网直连）或 `p2p`（点对点直连），由 Runtime 报告，可以没有。
- `signals JSONB`：建连期间转交的信令数组，每项 `{"seq": 序号, "dir": "web"|"rt", "type": 信令类型, "payload": 原样转交的内容}`。序号在会话内单调递增，两个方向共用一个计数；每个会话最多 128 条，单条序列化后不超过 16 KB。**会话结束时清空为 `[]`**，所以握手描述（含本次连接的密钥指纹、可能的内网地址候选）只在建连期间短暂存在。
- `created_at TIMESTAMP`：网页创建会话的时间；`pending` 的 30 秒从这里起算。
- `connected_at TIMESTAMP`：Runtime 报告连接已建立（仍无画面）的时间。
- `started_at TIMESTAMP`：Runtime 报告开始出画面的时间。这之后结束的会话，在结束后 30 秒内每次心跳都继续通知 Runtime（让它收到结束）。
- `ended_at TIMESTAMP`：会话结束的时间。
- `viewer_seen_at TIMESTAMP`、`runtime_seen_at TIMESTAMP`：网页、Runtime 最后一次访问会话的时间，创建时 `viewer_seen_at` 为创建时刻、`runtime_seen_at` 为空。超时从被等待的一方最后一次访问起算：`prepared` 等网页发 `start`（60 秒）、`connecting` 和 `verifying` 等 Runtime 的结果（30 秒、15 秒）、`streaming` 等网页轮询（30 秒）和设备心跳（30 秒）。时间戳一律写数据库的 `NOW()`，比较也用数据库时钟。
- 索引：`idx_lt_screen_sessions_device_created (device_id, created_at)`，心跳按设备取最新一条有关会话；`idx_lt_screen_sessions_active (device_id) WHERE state <> 'ended'`，创建会话时查该设备是否已有未结束会话。

超时收敛不设后台任务：创建会话、读取会话（两端轮询、追加信令）和设备心跳时顺带判定，超时的会话改为 `ended` 并写结束原因。心跳只在三种情况下带会话通知：有待应答的 `pending` 会话；传画面期间每次心跳都带当前会话（作为续期）；开始传画面之后结束的 30 秒内带 `ended`。其余阶段 Runtime 自己在轮询信令，不经心跳通知；未出画面就超时的会话只在被心跳收敛的那一次带回 `ended`。

**这张表不保留的信息**：不保存任何画面内容、截图；不保存两端的来源地址（内网地址候选、公网映射地址只在 `signals` 里随信令转交，会话结束即清空，不写入单独的列，也不写日志）；不保存设备令牌或任何凭据；不计费、不创建工具调用。`screen_stream.enabled` 设为 `false` 时六个接口返回 503，表保留，不影响其他功能。

新部署在 `deploy/init-postgres.sql`，现有环境由 `deploy/db_update.yaml` 增量块幂等添加（除主键外无 `NOT NULL`，无外键）。

## 12. 核心表关系图

```
tenants（租户）
├── users（用户） ────┬── tokens（认证Token）
│                     ├── sms_codes（验证码）
│                     ├── remote_credentials（远程凭据）
│                     ├── user_email_settings（邮箱配置）
│                     └── tenant_email_settings（租户邮箱配置）
│
├── subscriptions（订阅） ────┬── payment_orders（支付订单）
│                              └── agent_instances（数字员工实例）
│                                   └── chat_sessions（网页会话，用户可创建多个）
│                                        └── chat_messages（网页消息）
│                                   └── chat_records（计费记录，不随会话删除）  ← 独立存储
│
├── agent_instance_queue（实例队列） ──→ agent_instances
├── reply_styles（回复风格） ──────────→ agent_instances
├── tenant_channel_configs（渠道配置）
├── user_agent_permissions（用户授权）
│
├── channel_sessions（渠道会话，按 channel_chat_id 可多会话） ──→ channel_messages（渠道消息）
│                                                 └── chat_records（计费记录，同上）  ← 独立存储
│
├── knowledge_categories（知识分类） ──→ documents（文档）
│                                            └── chunks（文本块）
│                                                 ├── chunks_vec（向量）
│                                                 └── chunks_fts（全文搜索）
│
├── scheduled_tasks（定时任务） ───────→ chat_sessions（任务专属会话，执行历史经 agent_runners）
├── data_connectors（数据连接器）
├── social_accounts（社媒平台账号） ──────┬── social_content_variants（平台内容版本）
│                                        ├── social_publish_jobs（发布任务）
│                                        └── social_metric_snapshots（指标快照）
├── social_content_plans（社媒内容计划） ─→ social_content_items（日历条目）
├── social_content_masters（内容母版） ───┬→ social_content_variants（平台内容版本）
│                                        └→ social_content_asset_links → social_media_assets（素材）
├── social_review_records（社媒审核记录）
├── social_publish_attempts（发布尝试）
├── social_published_contents（已发布内容）
├── social_data_import_batches（数据导入批次）
├── subagent_env_vars（环境变量）
├── subagent_knowledge_sources（知识库关联）
│
├── prompt_registry（Prompt注册表）
│    ├── prompt_versions（版本）
│    ├── prompt_labels（标签）
│    └── prompt_drafts（草稿）
│
└── subagent_definitions（子智能体定义）
     └── subagent_prompt_sections（Prompt分段）

全局表（不归属租户）：
├── token_cost_prices（Token单价）
├── log_error（错误日志）
```

### C3 决策调用恢复（2026-09-15）

`session_task_decision_attempts` 以 `(tenant_id, attempt_ref)` 唯一关联调用。`result_text_id` 引用既有 `session_task_texts` 中 purpose=decision 的加密模型结果，与 usage/model/user 和槽位释放同事务写入；崩溃重领不重新调用模型。`credit_cost` 通过 CAS 冻结，账务唯一键及预留结算复用同一金额。`billing_retry_at`、`billing_retry_count` 提供逐 attempt 退避和公平扫描。`reservation_missing` 表示账务已确认但缺少预留，保留重试与人工核对；仅账务及预留均确认才进入 `settled`。

### C4 会话任务站内通知

`session_task_notifications`：任务状态变化的站内通知；`tenant_id/task_id/user_id` 限定归属，`(tenant_id,task_id,control_epoch)` 唯一去重，状态迁移事务中写入。仅 completed/stopped/human_required/blocked 写入，等待状态不刷屏，不外发。只存状态与原因码，不存消息正文；租户+任务外键级联清理。

### B1.2 会话任务通用控制请求表（2026-09-18）

`session_task_control_requests`：human_required **异步控制迁移**队列（BOSS 端侧接入 B1.2，设计 §5.5.5 冻结 schema；DDL 四处同步 `deploy/init-postgres.sql`、`deploy/db_update.yaml` 2026-09-17 20:30:00 块、`src/session_tasks/init_tables.py`、`tests/unit/session_tasks/test_migrations.py`）。`(tenant_id, task_id, expected_control_epoch, expected_block_epoch, reason)` 唯一幂等（CR 三审 P1-1：block epoch 纳入幂等键——同代同原因、不同阻断代的请求各自成行，旧代请求按 epoch 复核自然 stale；唯一索引同时服务 pending 检查的廉价查询）；`expected_control_epoch/expected_block_epoch` 校验不符置 stale，不得覆盖较新阻断；`processing_owner/processing_lease_expires_at` 支撑 `FOR UPDATE SKIP LOCKED` 认领与崩溃重领（5s tick，`src/session_tasks/control_requests.py`）；`retry_count` 限次退避，10 次后 `failed` + 脱敏审计告警。**只负责异步迁移，不是同步发送门禁**；processing/failed 均保持场景 binding 的 `automation_blocked=true`，本表无任何自动解阻路径（人工 owner-only unblock 属 B4）。`source_type` ∈ {permit_denied, rate_settlement}；`source_ref` 仅存受控 delivery/invocation 引用，不落敏感正文。

### B2 BOSS 端侧会话场景表（2026-09-18，bs_ 业务表例外登记）

BOSS 直聘端侧会话（`boss.chat_reply.v1`，设计 §5；DDL 四处同步 `deploy/init-postgres.sql`、`deploy/db_update.yaml` 2026-09-18 23:00:00 块、`src/boss_conversation/init_tables.py`、`tests/unit/session_tasks/test_migrations.py`；均含 tenant_id/user_id/created_at 规范列、无外键/触发器，引用完整性在 Python 层）：

- `bs_boss_conversation_bindings`：候选人绑定。`verification_status` ∈ {pending, verified, invalid, expired}（verified 仅接纳 Provider 真机双锚唯一命中证据）；`login_fingerprint_hash` 只存 HMAC-SHA256 摘要；频控触发计数列（`rate_trigger_date`/`rate_trigger_count`/`last_rate_decision_id`，跨日按 Asia/Shanghai 原子重置并清 last_rate_decision_id）；同步阻断列（`automation_blocked`/`automation_block_reason`/`automation_block_epoch`/`automation_blocked_at`，prepare-send 与 write-authorize 在 `binding FOR UPDATE` 后的硬门禁，仅人工 owner-only unblock（CAS expected_block_epoch）可清除且 epoch 再递增）。部分唯一索引 `uq_boss_conv_bindings_verified` 保证同租户同设备同 candidate_name+job_id 仅一条 verified 有效绑定。
- `bs_boss_reply_script_versions`：不可变话术版本（append-only，仅场景 API 写入）；`(tenant_id, lineage_id, version_no)` 唯一；`content_hash` = 模板规范化字节 sha256；`source_script_id/source_job_id` 为历史来源引用无 FK；spec 冻结副本（script_version_id+content_hash+frozen_template）纵深防御在授权复判与渲染不变量校验。
- `bs_boss_conversation_rate_slots`：频控账本（设计 §5.5.4 冻结 DDL）。正常路径仅在预留成功时创建 reserved 行（write-authorize 复判通过、许可事务内 `reserved_at=NOW()`）；结算 reserved→settled（submitted/verified/unknown）/released（not_started）；全部窗口以 `reserved_at` 为发送发生时刻；`(tenant_id, delivery_id)`、`(tenant_id, decision_id)` 双唯一；CHECK 冻结状态机；部分窗口索引 `idx_boss_rate_windows` 服务 60s/10min/日三窗口查询。
- `bs_boss_rate_settlement_anomalies`：结算异常队列（只存受控错误码 `rate_slot_missing|rate_slot_state_conflict|settlement_failed` 等，不落敏感详情）；`(tenant_id, delivery_id)` 唯一幂等；slot 缺失补建成功仍登记。
- `bs_boss_comm_log_projection_queue`：沟通日志投影队列（发送 verified 或 unknown 人工判定后入队；后台 job 幂等 upsert 到 `bs_recruiting_operator_resume_comm_logs`，按 `binding.resume_id` 关联不按姓名匹配；失败退避重试仅补投影）；`(tenant_id, delivery_id)` 唯一防双写。
- `bs_recruiting_operator_resume_comm_logs` ALTER 补列 `source_delivery_id UUID NULL`、`source_message_id TEXT NULL` + 唯一索引 `uq_boss_comm_logs_source_delivery (tenant_id, source_delivery_id)`（NULL 不判重；目标表由 recruiting 模块自建，ALTER 幂等且表不存在时条件跳过）。


## AgentRunner 独立运行服务（2026-10-01）

M2 系统表：`agent_runners`、`agent_runner_session_claims`、`agent_runner_usage_receipts`。
DDL 同步维护于 `deploy/init-postgres.sql` 与 `deploy/db_update.yaml`
（`2026-10-01 20:45:58`）；服务启动只检查 schema，不自动迁移或启动渠道/调度。
开发计划：[AgentRunner](../plans/plan-agent-runner-service.md)。公开订阅 events 属 M5，
不与计费 receipts 共表。本节记录实际 schema，worker/计费状态能力以计划阶段验收为准。

2026-10-22持久化休眠增量（本地开发，未部署）：`agent_runners.wake_at TIMESTAMPTZ NULL`是数据库时钟调度投影，部分索引`idx_agent_runners_wake(wake_at,runner_id) WHERE status='waiting' AND wake_at IS NOT NULL`；DDL同步`deploy/init-postgres.sql`与`deploy/nuodu/init-postgres.sql`，增量落`deploy/db_update.yaml`。原行锁下与checkpoint的`durable_sleep.version=1`等待事实原子提交，消费/取消清空，阻断清调度投影但保留原deadline，pause不靠TTL释放会话claim；不新增timer表。continuous当前策略保存在原checkpoint，原input/digest不回写，累计积分来自唯一record及原收据；非终态结算分组累计复用`chat_records.usage_breakdown`内版本化扩展，不另建费用表。详情与验收唯一见[休眠计划](../plans/plan-agent-runner-durable-sleep.md)。

| 表 | 字段与职责 |
|---|---|
| `agent_runners` | `runner_id` 主键；`queue_order` 持久队列顺序；真实 nullable `tenant_id`、内部 `scope_key`、`session_kind/session_id`、`actor_kind/actor_id/user_id/service_id/source`；`client_request_id/input_digest/input` 保存不可变意图；`profile_id/profile_fingerprint` 分开保存解析配置；`checkpoint/checkpoint_version` 为私有恢复事实；`status` 执行状态与 `settlement_status` 费用状态分开；`attempt/worker_id/lease_until` 执行权；`revision` 恢复点 CAS、`view_revision` 公开变化、`control_revision/cancel_requested` 控制请求；`public_snapshot/result` 可见投影；`event_seq` 永不回退的通知 head、`event_floor_seq` 已清理连续前缀末序（历史默认均为 0）；唯一稳定 `record_id`；`accepted_at/updated_at/finished_at`。`queue_order` 由 `agent_runners_queue_order_seq`（BIGSERIAL）发号，提交入口已内置序列自愈：撞 `agent_runners_queue_order_key` 时 `setval` 对齐 `GREATEST(max(queue_order), last_value)` 后重试一次（2026-10-13 agent1 直插污染事故，详见 [复盘](../incidents/analysis-agent1-runner-submit-500-uniqueviolation-incident.md)） |
| `agent_runner_events` | M5 公开通知系统表，主键 `(runner_id,seq)`；`tenant_id/scope_key` 与原 root 精确归属；`kind=created/revision_changed/terminal/settlement_changed`、`payload` 仅安全 invalidate 与版本/attempt/公开状态水位、`created_at TIMESTAMPTZ`；不复制累计回复、私有模型/收据/画面；created/terminal 保留期唯一索引，长期一次事实仍由原接单 winner/Finalizer 状态控制 |
| `agent_runner_session_claims` | 主键 `(scope_key,session_kind,session_id)`，`tenant_id` 与 scope 对应；唯一 `owner_runner_id`、`revision`、创建/更新时间（gate 已由追加迁移退役）；表达通用会话执行占有，不是 worker lease，不按 TTL 释放 paused/waiting/interrupted；KF 共用执行 claim，finalizer 在终态释放，不使用 KF 专用投递 gate |
| `agent_runner_usage_receipts` | `receipt_id` 主键，唯一 `(runner_id,call_id)`；`tenant_id/scope_key/execution_id/tool_call_id/authorized_attempt` 归属；`owner/purpose/billing_boundary` 费用责任；真实 `provider/model/provider_request_id`、`phase=started/observed/unknown/no_usage`、原始 `usage/price_snapshot/fact_digest`；`applied/external_owner_id/record_id` 结算水位及外部台账引用；创建/观测/应用时间 |

M5 事件基础块同步于双 DDL `2026-10-02 17:38:36`，单原子 DO 核字段、关键索引、
已验证 CHECK 与零默认值；不回填旧事件。通知只在原 root 锁下最终 commit 尾点与公开
变化同事务提交，私有 checkpoint、heartbeat 或单独 view_revision 变化不产生事件。
仅输出变化按 head 的 DB 时间窗 250ms 合并，重要状态/控制/财务/卡片变化和 terminal
即时通知；查询 snapshot 始终权威。短一致 RR 页面携 head/floor 与实际 paged last_seq，
低于 floor、未来 cursor 或序列缺口返回 reset，不从剩余 events 的 MAX 重建水位。
有界维护入口 `python -m src.services.agent_runner.event_maintenance --keep-last 1000 --roots 16
--delete-limit 1000 --after 0` 每次只删连续前缀并返回 next_cursor（0 表示可环回），不自动
启动 cron；删除全部后 head 仍保留。事件不授派发/人控权，也不是渠道送达证明；SSE
及客户端接线另属后续片。

真实 `tenant_id` 允许 NULL，仅已验证 platform_admin 自己的全局 Web 会话可使用；
渠道必须 tenant-bound。`scope_key` 由服务内部导出：NULL 对应 `global`，有 tenant 对应
`tenant:<tenant_id>`，CHECK 防止二者漂移。它不含 session，不是假 tenant，不接受客户端提交。
接单幂等 UNIQUE `(scope_key,actor_kind,actor_id,source,client_request_id)`，同键换会话仍是
输入冲突；会话另在意图摘要与 claim 中表达。所有 NULL tenant 查询使用
`IS NOT DISTINCT FROM`，不代表跨租户全局查询。

Web 输入接单时只写 runner；结束事务才写 `chat_messages`，稳定 `runner_id:user` 投影
用于刷新去重，当前 runner 不会读到未来 queued 输入。渠道始终读写 `channel_*`；KF 历史仍由原渠道唯一写入，Runner 不重复写历史。
费用审计共用 `chat_records`，KF 模型/工具用量归 Runner，入口 ASR 归原渠道记录。M2a queued cancel 不创造聊天、收费记录或余额变动。
运行中 cancel 仅增加控制/公开版本，不增加 checkpoint revision；worker 仍须实际派发前
核对控制与 attempt/lease。M2 三表无外键、触发器或自动清理业务资源；M4 controls 曾以
SQL 外键关联原 Runner，2026-10-04 起撤除外键级联，引用完整性由应用层同事务检查。

### M4 控制命令（2026-10-02）

`agent_runner_controls` 是私有系统表，记录控制意图，不承担公开事件订阅或计费。

| 表/字段 | 用途和约束 |
|---------|------------|
| `agent_runners.pause_requested` | 用户暂停请求，与已安全停稳的 `status=paused`、内部停机/失租标记分别表示；默认 false |
| `agent_runners.resume_control_id` | 原 Runner 上等待专用领取的控制 ID；Web 与 KF 均核验原通用执行 claim，不额外建立 KF 接单/投递 gate；不是新的 queued Runner，不改变原 queue_order |
| `agent_runner_controls` | `control_id` 主键；`runner_id` 关联原 Runner（无 SQL 外键，存在性与归属由应用层同事务检查）；`tenant_id/scope_key` 同原归属，合法 global 保持 NULL；`action` 为 pause/resume/reply/browser_complete；唯一 `(runner_id,client_request_id)`，`intent_digest` 包含动作、目标 execution/wait、回答/附件/完成引用；`payload` 私有，不在 GET/list 公开；`status=accepted/claimed/consumed/rejected`、稳定 `error_code`、`consumed_attempt`、接受/消费时间 |

先验证当前主体及原 Runner 归属，再查命令幂等事实，然后判断当前状态是否可操作。
同键换动作或参数返回冲突；同键重试可读取原消费结果。通用暂停/等待保留执行 claim；
Web 与 KF 恢复均须核验原 claim，并将新 attempt/lease 和消费后的完整 checkpoint 在同一事务提交；不额外建立 KF 专用占有，
已提交的 finalizing 结果不被后续暂停、恢复或取消命令覆盖。公开只投影命令 ID、动作和状态，
回答、附件内容、子执行私有状态和完成事实引用不作为公开命令 payload。


## 微信客服通用 Runner 接入与历史废弃表（2026-10-08）

微信客服使用现有 `channel_sessions`、`channel_messages`、`tenant_channel_configs` 及通用 `agent_runners`、`agent_runner_session_claims`、`agent_runner_usage_receipts`、`agent_runner_controls`、`agent_runner_events`。请求的 `source=wecom_kf`，channel session 校验平台用户、客服账号、profile 与租户归属。渠道历史由原 `ChannelSessionManager` 写入；Runner 读取历史、保存执行状态并结算模型/工具用量，原渠道记录负责入口 ASR。KF 共用 `agent_runner_session_claims` 的通用执行 claim，finalizer 终态释放。原队列确认取消终态及 claim 释放后交接，发送按原渠道流程收尾；不再有 KF 专用接单或投递 gate。

以下表来自已删除的 KF 专用接收、接单、上下文消费与投递方案，运行代码不再使用。历史增量迁移和累积初始化 DDL 保留，因此新库仍按历史创建这些退役表；所有旧表及审计数据明确保留，不 DROP，也不迁移或重放为新渠道输入：

- `wecom_kf_account_sync`、`channel_session_routes`、`wecom_kf_inbox`。
- `agent_runner_inputs`、`agent_runner_input_batch_members`。
- `wecom_kf_input_preparations`、`wecom_kf_receipt_classifications`。
- `wecom_kf_context_consumptions`、`wecom_kf_context_task_intents`、`wecom_kf_context_voice_preparations`。
- `wecom_kf_input_batches`、`wecom_kf_input_batch_members`。
- `wecom_kf_deliveries`、`wecom_kf_wire_operations`、`wecom_kf_business_facts`。

原渠道恢复不引入新的渠道表族。通用 Runner 和 Web schema 继续维护；任何存量废弃表的物理清理需单独确认范围和数据保留需求。

`agent_runner_session_claims.gate` 的历史建表定义保留，通过 `db_update.yaml` 末尾 `2026-10-08 15:21:10` 幂等删列块退役，初始化 SQL 末尾同步该操作。新库/升级库最终均无 gate；会话执行所有权仍由原 claim/attempt/lease 字段维护。执行该块前必须停止旧 KF 消费者及仍读写 gate 的旧共用 Runner API/worker；本次未运行迁移或操作数据库。

## 统一通知基础设施（2026-10-10）

四张通用系统表的 DDL 同步于 `deploy/init-postgres.sql` 与 `deploy/db_update.yaml` 的 `2026-10-10 17:10:00` 块；表注释版本标识为 `AID_NOTIFICATION_SCHEMA_V1`。通知核心是唯一写入者，启动及 API 检查版本、列类型和关键唯一约束，不自动迁移。设计：[统一通知基础设施](notification-infrastructure-design.md)；计划：[Web 推送](../plans/plan-web-task-push-notification.md)。

| 表 | 字段与职责 |
|---|---|
| `notification_messages` | `notification_id` 主键，`notification_ref` 唯一不透明定位引用；schema/template 版本、producer/event_type/event_key；真实 nullable `tenant_id`、`scope_key`、`recipient_user_id`；类型化 `resource_ref`、加密模板参数；`occurred_at/accepted_at/expires_at`、category/priority/policy；`expansion_state/route_snapshot` 固定首次展开路由。唯一 `(scope_key,recipient_user_id,producer,event_key)` 防业务重复发布；pending 部分索引及 expiry 索引服务有界展开与清理 |
| `notification_targets` | `target_id` 主键；scope/tenant/recipient、channel/provider；`installation_ref` 和 provider 内 `identity_digest`；目标 schema、加密配置；`binding_version/state/enabled_since/verified_at` 与创建更新时间。唯一 `(provider,identity_digest)` 防 endpoint 被其他账号接管；active installation 部分唯一索引和 recipient 索引服务绑定与路由；浏览器 endpoint/密钥仅在 Web 配置密文中，不成为通用表列 |
| `notification_preferences` | 主键 `(scope_key,recipient_user_id,category,channel,provider)`；真实 tenant、`enabled/event_types/enabled_since/updated_at`。首次启用与关后重开记录新边界；任务仅在偏好及目标均已于接单时启用的情况下展开，不回填历史 |
| `notification_deliveries` | `delivery_id` 主键，唯一 `(notification_id,target_id)`；固定 `binding_version`、加密渲染快照；state/attempts/next_attempt_at；owner/lease_until/claim_version 提供认领 fencing；受限 error_class/provider_acceptance_id 与 accepted/delivered/displayed/read 时间。pending due、sending lease、message 索引服务重试与清理；Web accepted 仅表示供应商接纳，不写虚构展示或已读回执 |

message、target、preference 的 scope CHECK 保证 NULL tenant 对应 `global`，有 tenant 对应 `tenant:<id>`，用户始终独立隔离。delivery 不重复存租户，所有读写通过原 message/target 核验精确归属。四表无外键、触发器；引用完整性和原资源权限由通知核心在短事务内检查。网络发送不持数据库锁；清理仅删除过保留期的通知消息及其投递账本，不删除 Runner、会话、目标或偏好。参数、配置及渲染内容沿用既有 EncryptionManager，目标配置不存登录 bearer。

## Runner 运行告警（2026-11-06）

`agent_runners.execution_started_at` 在每次普通领取、控制恢复、定时唤醒和持续任务领取事务中记录数据库时钟起点；后续 attempt 覆盖旧起点，`updated_at` 不承担本次执行计时。`agent_runner_alert_thresholds` 以 `(tenant_id,profile_id)` 保存分钟阈值覆盖，未配置时应用默认 30 分钟。

`agent_runner_alerts` 以 `(runner_id,attempt)` 唯一记录平台运行告警，保存该次起点、触发时阈值、告警时间、业务结束时间及通知引用；告警表负责 Portal 当前/历史视图，通知表负责外发。`agent_runner_monitor_status` 是固定 `runner-long-running` 单行状态，记录最近完整扫描成功时间；超过 3 分钟表示扫描停滞。三表无外键和触发器，新库初始化同时维护主部署与诺度独立 SQL，升级通过 `deploy/db_update.yaml`。

### `chat_message_shares` — Web 单条回复分享

2026-10-22 新增，属于系统表；`share_key` 随机主键标识一个独立分享页面。
保存 `tenant_id/user_id/session_id/message_id` 来源归属、`reply_data JSONB` 展示副本、可空的 `password_hash` 和带数据库默认值的 `created_at TIMESTAMPTZ`。
展示副本只含所选回复的正文、图片、附件及下载卡片信息，不包含完整会话、工具参数或登录凭证；文件仍使用现有存储，服务端保存引用，公开文件标识使用分享内别名。
创建按 fresh 登录主体核对源会话归属，匿名阅读在可选密码验证后返回整条回复；图片预览与下载使用绑定分享路径的现有短期资源签名，并限制到该条回复内的文件。
不使用外键、触发器或新增访客会话表。DDL 同步在 `deploy/init-postgres.sql` 与 `deploy/db_update.yaml`，服务与数据访问分别为 `src/services/message_sharing/`、`src/db/message_share_db.py`。

### `task_result_shares` — 定时任务终态结果免登录映射

2026-11-06 新增系统表；`share_key` 为随机主键，`(task_id,runner_id)` 唯一保证同次执行通知幂等。仅保存 `tenant_id/user_id/task_id/runner_id/session_id` 归属和创建时间，不复制回复或文件。公开读取同时核对任务、任务会话、终态 scheduled Web Runner 和最终回复；任务删除后映射行即使残留也不可访问。文件以分享内 alias 加下载票据读取。DDL 同步于 `deploy/init-postgres.sql`、`deploy/nuodu/init-postgres.sql` 与 `deploy/db_update.yaml`，服务为 `src/services/task_result_sharing/`。
