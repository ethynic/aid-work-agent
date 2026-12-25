# 系统缓存使用情况

> 本文档介绍智能体系统中所有缓存的使用情况，包括 Redis 缓存、内存缓存和数据库缓存。
> 了解缓存分布有助于排查数据不一致、内存泄漏和性能问题。

---

## 1. 缓存基础设施

### 1.1 Redis 客户端（带内存降级）

系统使用统一的 `redis_client` 单例（`src/core/redis_client.py`），所有缓存操作都通过它进行。

**核心特性**：
- 自动降级：Redis 不可用时，透明降级到线程安全的内存字典（`_InMemoryFallback`）
- 统一序列化：所有值自动 JSON 序列化/反序列化
- 键前缀隔离：通过 `REDIS_KEY_PREFIX`（默认 `aid-local`）实现多实例共享 Redis 而不冲突

**键构造规则**：
```
{key_prefix}:{cache_prefix}:{identifier}
```

例如：`aid-local:token:abc123`、`aid-local:user:user_456`

**配置**（`configs/config.yaml` / `.env`）：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `redis.enabled` | `false` | 是否启用 Redis |
| `redis.host` | `localhost` | Redis 主机 |
| `redis.port` | `6379` | Redis 端口 |
| `redis.db` | `0` | Redis 数据库编号 |
| `REDIS_KEY_PREFIX` | `aid-local` | 键前缀，多实例隔离用 |

### 1.2 缓存工具函数

`src/core/cache_utils.py` 提供统一的缓存操作接口：

| 函数 | 用途 |
|------|------|
| `get_cached(prefix, identifier)` | 获取缓存 |
| `set_cached(prefix, identifier, value, ttl)` | 设置缓存（带 TTL） |
| `delete_cached(prefix, identifier)` | 删除缓存 |
| `delete_cached_pattern(prefix_pattern)` | 正则批量删除 |
| `invalidate_user_cache(user_id)` | 清除用户相关缓存 |
| `invalidate_tenant_cache(tenant_id)` | 清除租户相关缓存 |
| `invalidate_session_cache(session_id)` | 清除会话相关缓存 |
| `@cached(ttl=600)` | 异步函数自动缓存装饰器 |

`CacheKeys` 类定义了所有缓存的命名前缀：`TOKEN`、`USER`、`AGENT_QUOTA`、`USER_AGENTS`、`PROMPT_REGISTRY`、`PROMPT_LABEL`、`PROMPT_CONTENT`。

---

## 2. 缓存分类总览

系统缓存按用途分为以下类别：

| 类别 | 缓存数量 | 存储类型 | TTL 范围 | 说明 |
|------|---------|---------|---------|------|
| 认证与安全 | 3 | Redis + 内存降级 | 60s ~ 7天 | Token、用户信息、限流 |
| Prompt 版本管理 | 3 | Redis + 内存降级 | 300s ~ 600s | Prompt 注册、标签、内容 |
| 权限与配额 | 2 | Redis + 内存降级 | 300s（5分钟） | 配额、用户-智能体访问列表 |
| 技能与配置 | 3 | 纯内存 | 进程生命周期 ~ 300s | 技能定义、Prompt 模板、页面元数据 |
| 会话与队列 | 6 | Redis + 内存 | 5s ~ 3600s | 会话队列锁、短期记忆、实例状态 |
| 去重 | 1 | PostgreSQL | 300s | 渠道消息去重 |
| Excel 模板填充 | 1 | Redis（不可用则跳过缓存） | 3600s | 模板结构分析 LLM 结果复用 |
| 系统健康监控 | 3 | Redis（采集/读取端禁用降级内存） | 90s ~ 600s | 健康快照、采集心跳、AI 研判结论 |

---

## 3. 认证与安全缓存

### 3.1 Token 认证缓存

存储 JWT Token 的验证结果，避免每次请求都解析 Token。

**存储**：Redis + 内存降级
**键模式**：`token:{token}`
**TTL**：`min(Token 剩余有效时间, 604800s)`（最大 7 天）
**失效时机**：用户登出、Token 轮换时删除
**源文件**：`src/api/auth.py`

### 3.2 用户信息缓存

缓存用户档案数据，减少数据库查询。

**存储**：Redis + 内存降级
**键模式**：`user:{user_id}`
**TTL**：600s（10 分钟）
**失效时机**：权限变更、用户登出时删除
**源文件**：`src/api/auth.py`

### 3.3 限流器（滑动窗口）

基于 Redis Sorted Set 实现滑动窗口限流，用于登录等敏感操作的频率控制。

**存储**：Redis Sorted Set（不可用时仅告警，当前消息仍安全过滤）
**键模式**：`rate_limit:{category}:{key}`（如 `rate_limit:login:192.168.1.1`）
**TTL**：等于窗口大小（登录限流为 60s）
**清理策略**：通过 `zremrangebyscore` 自动清理过期分数
**源文件**：`src/api/rate_limit.py`

---

## 4. Prompt 版本管理缓存

Prompt 解析采用三层缓存架构，按优先级依次查找：

```
production 标签缓存 → 标签→版本映射缓存 → Prompt 内容缓存
      (300s)              (300s)              (600s)
```

### 4.1 Prompt 注册缓存

缓存每个 Prompt 的当前标签和版本号。

**存储**：Redis + 内存降级
**键模式**：`prompt_registry:{prompt_id}`
**TTL**：300s（5 分钟）
**失效时机**：草稿提交、标签变更时失效
**源文件**：`src/prompts/prompt_resolver.py`

### 4.2 Prompt 标签→版本映射缓存

缓存标签指向的版本号映射。

**存储**：Redis + 内存降级
**键模式**：`prompt_label:{prompt_id}:{label}`
**TTL**：300s（5 分钟）
**失效时机**：调用 `invalidate_label(prompt_id, label)` 时
**源文件**：`src/prompts/prompt_resolver.py`

### 4.3 Prompt 内容缓存

缓存实际的 Prompt 模板文本。

**存储**：Redis + 内存降级
**键模式**：`prompt_content:{prompt_id}`
**TTL**：600s（10 分钟）
**失效时机**：调用 `invalidate_prompt(prompt_id)` 时（同时清除标签缓存）
**源文件**：`src/prompts/prompt_resolver.py`

---

## 5. 权限与配额缓存

### 5.1 智能体配额缓存

缓存租户对特定智能体的配额限制，避免每次调用都查询数据库。

**存储**：Redis + 内存降级
**键模式**：`agent_quota:{tenant_id}:{agent_id}`
**TTL**：300s（5 分钟）
**失效策略**：隐式 TTL 过期
**源文件**：`src/saas/permissions/checker.py`

### 5.2 用户-智能体访问列表缓存

缓存用户可访问的智能体 ID 列表。

**存储**：Redis + 内存降级
**键模式**：`user_agents:{user_id}:{tenant_id}`
**TTL**：300s（5 分钟）
**隔离设计**：复合键（`user_id + tenant_id`）防止跨租户数据污染
**源文件**：`src/saas/permissions/checker.py`

---

## 6. 技能与配置缓存（纯内存）

以下缓存在进程生命周期内有效，重启后重建。

### 6.1 租户技能缓存

缓存合并后的技能定义（基础技能 + 租户自定义技能）。

**存储**：纯内存字典
**键模式**：`Dict[tenant_id, Tuple[skills_dict, timestamp]]`
**TTL**：300s（5 分钟），可配置
**失效方法**：`invalidate(tenant_id)` / `invalidate_skill(tenant_id, skill_name)`
**源文件**：`src/saas/services/tenant_skill_cache.py`

### 6.2 Prompt 模板缓存（文件）

缓存从 `.md` 文件加载的 Prompt 模板。

**存储**：纯内存字典
**键模式**：`Dict[name, content]`
**TTL**：进程生命周期
**失效方法**：手动调用 `clear_cache()`
**源文件**：`src/prompts/manager.py`

### 6.3 页面元数据缓存

缓存页面配置元数据（部署时加载）。

**存储**：模块级全局字典
**键模式**：模块级 `_metadata_cache`
**TTL**：进程生命周期
**失效方法**：无运行时失效机制，仅在部署时重新加载
**源文件**：`src/api/page_metadata.py`

---

## 7. 会话与队列缓存

### 7.1 会话队列（分布式锁）

用于渠道会话消息的串行化处理，通过 Redis 键族实现分布式协调。

**存储**：Redis + 内存降级
**键族**：

| 键模式 | 用途 | TTL |
|--------|------|-----|
| `session_lock:{sid}` | 会话处理锁 | 120s |
| `session_finalizing:{sid}` | 当前 owner 持久化与交付交接标记 | 120s |
| `session_cancel:{sid}` | 会话取消标记 | 10s |
| `session_merge:{sid}` | 消息合并标记 | 5s |
| `session_pending:{sid}` | 待处理消息队列 | 30s |
| `session_responding:{sid}` | 正在响应标记 | 10s |
| `recall_pending:{sid}` | 竞态兜底：撤回事件到达时消息还在处理中，落库前查此 SET 命中则打 is_recalled=TRUE | 300s |

**释放策略**：处理完成后释放；TTL 自动过期兜底
微信客服交付准备启用后，沿既有 owner token 每 30 秒原子续期 `session_lock` 与 `session_finalizing`，覆盖准备、持久化和发送；失主中止旧交付，结束时原子释放，不清除后继 owner 的标记。过期锁不得续活（`session_renew_finalized`）。
**源文件**：`src/core/session_queue.py`；`recall_pending` 由 `src/channels/session.py::mark_recalled_message`（写入）和 `add_messages_batch_transactional`（读取+清理）协作。

### 7.2 短期记忆（Short-Term Memory）

对话上下文的滑动窗口缓存，按 session_id 分隔。

**存储**：内存 deque + 数据库降级
**键模式**：`Dict[session_id, deque]`
**限制**：每会话最多 100 条消息
**TTL**：3600s（1 小时），可配置
**失效时机**：TTL 过期、显式 `clear(session_id)`、Worker 重启时从 `chat_messages` 表重建
**源文件**：`src/memory/short_term.py`

### 7.3 实例状态同步缓存

缓存数字员工实例的运行时状态（运行标志、进程 ID、启动时间）。

**存储**：Redis + 内存降级
**键模式**：`instance_status:{instance_id}`
**TTL**：3600s（1 小时）
**失效时机**：实例停止时清除；TTL 自动过期兜底
**源文件**：`src/saas/services/instance_manager.py`

### 7.4 图片资产元信息与去重缓存

ImageRegistry 管理的图片资产元信息（复用 cp 的 `uploaded_file:{file_id}` 协议）+ Web 抓取 URL 去重缓存。

**存储**：Redis + 内存降级

| 缓存 | 键模式 | TTL | 失效时机 |
|------|--------|-----|---------|
| 图片资产元信息（通用） | `uploaded_file:file_{uuid12}`（Hash） | 86400s | `cleanup_temp` 定时清理 source∈(tool_generated/web_fetch)∧usage∈(inline/embedded) 的过期图 |
| 图片资产元信息（知识库） | `uploaded_file:file_{uuid12}`（Hash） | -1（永久） | 知识库文档删除时级联清理（Phase 3） |
| Web 图片抓取去重 | `image_fetch_url:{sha256(url)}` | 604800s（7 天） | 同 URL 复用 file_id，不重复下载 |
| workspace 产物反查索引 | `ws_file_idx:{sha256(绝对路径)}`（String，value JSON `{file_id,name,tenant_id,registered_at}`） | 86400s | TTL 自动过期（与 `uploaded_file` 的 24h 对齐：file_id 副本过期后索引同步失效，跨轮路径改写统一走失效标记）；读侧 tenant_id 不一致按未命中降级 |

**Hash 字段**：`file_id / name / path / size / mime_type / type="image" / source / usage / source_ref / linked_doc_id / linked_chunk_id / visible / width / height / registered_at`

**关键约束**：
- Redis key 与 `cp_tool._register_download` 完全同命名空间，因此现有 `/api/files/{file_id}/download` 路由可直接下载 ImageRegistry 注册的图片
- `PERMANENT_TTL(-1)` 不调用 `expire`（Redis hash 默认无 TTL）；正数 TTL 才调 `expire`
- URL 去重缓存：下载成功才写入，失败/超时不写入（下次同 URL 仍会重试）

**源文件**：`src/core/image_asset.py`
**关联模块**：[image-asset-pipeline-design.md](image-asset-pipeline-design.md) §3 + §7.2

`uploaded_file` 命名空间的主要写入方（file_id 全局唯一，多租户互不覆盖）：

| 写入方 | 键模式 | TTL | 失效时机 |
|--------|--------|-----|---------|
| `/api/upload` 通用上传 | `uploaded_file:file_{uuid12}` | 86400s | TTL 自动过期 |
| 子智能体模板文件 | `uploaded_file:file_{uuid12}` | -1（永久） | 删除模板时主动 delete（`src/api/subagent_template_file.py`） |
| ImageRegistry 图片资产 | `uploaded_file:file_{uuid12}` | 86400s / 永久（knowledge_base） | `cleanup_temp` / 文档删除级联 |
| cp 下载附件 / 微信客服完整 MD | `uploaded_file:file_{uuid12}` | 86400s | TTL 自动过期，复用对话附件文件清理；共享 `services/files/download_registry.py`，KF 额外登记 tenant/session/owner/purpose/content_sha256 并核验写入 |

### 7.4.1 企微客服默认缩略图 media_id

**存储**：Redis + 内存降级
**键模式**：`wecom_kf:default_thumb_media_id:{corp_id}`
**TTL**：3600s（1 小时）
**失效时机**：TTL 自动过期兜底，下次发送 link 消息时重新上传
**关键约束**：键**必须带企业维度**（`corp_id`）。media_id 是企业级临时素材，若不区分企业，多企业微信客服会互相读到对方企业的 media_id，发送时抛 40007 invalid media_id。
**源文件**：`src/channels/wecom_kf/adapter.py`

### 7.4.1.1 企微员工姓名反查缓存

**存储**：Redis + 内存降级
**键模式**：`wecom_kf_servicer_name:{tenant_id}:{userid}`
**TTL**：86400s（1 天）
**失效时机**：TTL 自动过期后重新调企微通讯录 `/cgi-bin/user/get` 反查（姓名极少变更，无主动失效入口）
**关键约束**：键带租户维度（不同租户对应不同企业微信通讯录）。仅缓存查询成功（errcode=0 且 name 非空）的结果，失败不缓存、下次消息重查
**源文件**：`src/saas/api/channel_routes.py`（`_resolve_kf_servicer_name`）

### 7.4.1.2 企微客服拉取任务互斥锁与 pending 标记（45009 限频修复，2026-10-12）

**存储**：Redis + 内存降级（锁经 `acquire_lock`/`release_lock`，pending 经 set/getdel）
**键模式**：`wecom_kf_pull_lock:{tenant_id}:{open_kfid}`、`wecom_kf_pull_pending:{tenant_id}:{open_kfid}`
**TTL**：锁 900s（单任务最长执行时间兜底，worker 崩溃时靠超时自动释放）；pending 900s（须 >= 锁 TTL：任务实际时长可能接近锁上限，过期会让补偿拉取静默丢失）
**失效时机**：拉取任务结束时主动 `release_lock` + `getdel` 消费 pending；TTL 自动过期兜底；API 启动自愈（见下）
**启动自愈**（2026-11-19 聊易事故修复）：部署重启/崩溃杀掉在跑拉取任务时 `finally` 未执行，锁残留至 TTL 且 pending 补偿永不触发（该客服号最长 15 分钟盲区）。API 启动时（`main.py` lifespan）调用 `recover_wecom_kf_pull_state` 清理持有超过 30s 的残留锁（年龄保护，避免误删并行启动 worker 刚持有的在跑锁）并对残留 pending 标记触发补偿拉取
**关键约束**：防止同一 `open_kfid` 并发起多个 `sync_msg` 拉取任务撞微信 45009 限频（2026-10-11 演示事故）。新回调在任务进行中只置 pending，任务结束后补偿拉取一次。Redis 不可用时降级为进程内锁（仅单 worker 去重）
**源文件**：`src/saas/api/channel_routes.py`（`_try_start_kf_pull_task` / `_kf_pull_task_wrapper`）

### 7.4.2 独立会话状态

**存储**：Redis + 内存降级
**键模式**：`standalone_agent:{session_id}:{agent_id}`
**TTL**：3600s（1 小时）
**失效时机**：`agent_router.cleanup_expired()` 定期清理；TTL 自动过期兜底
**关键约束**：session_id 需含租户维度（如 `tenant_{tid}_{channel}_{user}`），避免跨租户串状态
**源文件**：`src/core/agent_router.py`

### 7.4.3 数字员工空态摘要

**存储**：Redis + 内存降级
**键模式**：`subagent_greeting:{agent_id}`；租户上下文为 `subagent_greeting:{tenant_id}:{agent_id}`
**TTL**：604800s（7 天）
**失效时机**：管理后台更新/删除数字员工时主动 `delete_cached`（`src/api/admin_subagent.py`）；TTL 自动过期兜底
**关键约束**：LLM（lite_model 小模型）按需生成、缓存复用，避免重复计费；租户上下文下键带租户维度——直用实例行 agent_id=基础名全局共享，无租户维度会跨租户污染。租户实例覆盖项（greeting_summary/prompts）不走缓存即时返回，清除覆盖后回落本缓存。前端静态配置（`frontend/web/utils/sessionGreetings.ts`）优先于本缓存，仅未配置的智能体走此接口
**源文件**：`src/api/subagent.py`

### 7.4.4 外部系统委托登录 client_token

**存储**：Redis + 内存降级
**键模式**：`external_login_token:{tenant_id}:{subagent}:{mobile}`
**TTL**：82800s（23h，外部系统 token 有效期 1 天，留 1h buffer）
**失效时机**：业务接口返回 `Code=-99`（鉴权失败）时由 Agent 调 `delegate_login.py` 带 `force_refresh=1` 强制重新登录覆盖；TTL 自动过期兜底
**关键约束**：委托人 token 按租户 + 子智能体 + 手机号隔离（子智能体维度隔离同一租户内不同智能体对接的不同外部系统）；缓存值带 `login_url`，读取时校验不一致按未命中处理（防跨系统串号）；缓存值不含 `success` 字段，命中返回时由脚本补加。旧键 `pre_sales_client_token:{tenant_id}:{mobile}` 已废弃，靠 TTL 自然过期
**源文件**：`src/skills/pre-sales-api-1.0.0/scripts/delegate_login.py`、`src/skills/form-filling-api-1.0.0/scripts/delegate_login.py`（同源副本） + `src/services/recap/tasks/external_push.py`（前缀注册：`src/core/cache_utils.py`）

### 7.4.4.1 会话级委托登录 client_token（凭证托管）

**存储**：Redis + 内存降级
**键模式**：`external_login_token_session:{tenant_id}:{subagent_id}:{session_id}`
**TTL**：82800s（23h，与 7.4.4 mobile 版对齐）
**写入方**：`delegate_login.py`（登录成功路径与 mobile 缓存命中路径均补写；无 `AID_SESSION_ID` 的非技能子进程场景跳过）
**读取方**：`http_api` 工具解析 header 中的 `${client_token}` 占位符、`load_form_schema.py` 读取 client_token
**失效时机**：业务接口返回 `Code=-99` 时由 Agent 带 `force_refresh` 重新执行 `delegate_login.py` 覆盖；TTL 自动过期兜底
**关键约束**：自动填表智能体（主对话写入场景）的凭证托管——`client_token` 只存本缓存，脚本输出 `hold_token: true` 时不回显明文，LLM 仅在 header 写 `${client_token}` 占位符由 http_api 每次请求时解析，防明文凭证进 LLM 上下文
**源文件**：`src/skills/pre-sales-api-1.0.0/scripts/delegate_login.py`、`src/skills/form-filling-api-1.0.0/scripts/delegate_login.py`（同源副本）、`src/tools/network/http_api.py`（前缀注册：`src/core/cache_utils.py`）

### 7.4.4.2 第三方表单 schema 元数据

**存储**：Redis + 内存降级
**键模式**：`form_schema:{tenant_id}:{subagent_id}:{module}`
**TTL**：读环境变量 `FORM_FILLING_CACHE_TTL`，默认 600s（10 分钟），与 7.4.4.3 共用
**失效时机**：无主动失效；TTL 自动过期兜底；怀疑元数据过期时脚本入参 `force_refresh: true` 跳过缓存强拉
**关键约束**：自动填表智能体按租户 + 子智能体 + module 隔离的第三方系统字段元数据（字段英文名/中文名/必填/枚举），供写入前字段补全与回显确认；输出精简 attrs 且声明 `_no_truncate` 豁免工具结果截断
**源文件**：`src/skills/form-filling-api-1.0.0/scripts/load_form_schema.py`（前缀注册：`src/core/cache_utils.py`）

### 7.4.4.3 第三方开放模块清单（open_modules）

**存储**：Redis + 内存降级
**键模式**：`open_modules:{tenant_id}:{subagent_id}:{scope}`（scope = `delegate` 带委托会话 / `agent` 仅 agent_token）
**TTL**：读环境变量 `FORM_FILLING_CACHE_TTL`，默认 600s（10 分钟），与 7.4.4.2 共用
**失效时机**：无主动失效；TTL 自动过期兜底；怀疑模块清单变更时脚本入参 `force_refresh: true` 跳过缓存强拉
**关键约束**：自动填表智能体「可填哪些模块」的清单（模块名/中文名/主表），由第三方 `open_modules` 接口返回；scope 区分「带 client_token 的委托人角色交集结果」与「仅 agent_token 的配置结果」，避免两种口径互相污染；TTL 短（默认 10 分钟）以便模块配置变更较快生效；输出精简 modules 且声明 `_no_truncate`
**源文件**：`src/skills/form-filling-api-1.0.0/scripts/load_open_modules.py`（前缀注册：`src/core/cache_utils.py`）

### 7.4.5 recap 任务幂等键

**存储**：Redis + 内存降级
**键模式**：`recap_task:{tenant_id}:{task_name}:{round_message_id}`
**TTL**：86400s（24h，覆盖回调重放窗口）
**失效时机**：无主动失效；TTL 自动过期兜底。同一轮问答重复触发（同轮重入 / 渠道回调重放）时 SET NX 命中即静默跳过
**关键约束**：`round_message_id` 为本轮落库的 `channel_messages.message_id`（渠道无关、单调递增，天然防重放）；Redis 不可用时降级内存，重启可能极小概率重做一次任务，业务可接受（推送类为追加型写入、查重类天然幂等）
**源文件**：`src/services/recap/runner.py`（前缀注册：`src/core/cache_utils.py`；机制设计：`docs/subagent/recap-mechanism-design.md` §4.5）

### 7.4.6 recap 任务队列

**存储**：仅 Redis（**无内存降级**——跨进程队列降级到进程内 list 等于静默丢任务，Redis 不可用时 API worker 直接降级为进程内执行）
**键模式**：`recap_task_queue`（FIFO list，无 identifier）
**TTL**：无（消费即 LPOP 出队；滞留消息随 background runner 恢复被消费）
**写入方**：API worker `trigger_recap`（回复送达后把 RecapPayload 序列化 JSON 入队）
**消费方**：`src/background_runner.py` `_recap_consumer`（2s 轮询 LPOP -> 重建 payload -> `runner._run_tasks` 执行；多副本下 LPOP 天然单消费者）
**失效时机**：无主动失效。Redis 不可用时 rpush 返回 False，触发侧降级为 API worker 进程内 asyncio 执行（旧行为）
**源文件**：`src/services/recap/runner.py`、`src/background_runner.py`（前缀注册：`src/core/cache_utils.py`；机制设计：`docs/subagent/recap-mechanism-design.md` §4.4）

### 7.4.7 lead_refresh 冷却防抖

**存储**：Redis + 内存降级（`redis_client.acquire_lock` 降级进程内 MemoryBackend——单进程 background_runner 内冷却仍收敛；多副本部署下可能各分析一次，后果是多一次 LLM 分析，方向安全）
**键模式**：`lead_refresh_cooldown:{tenant_id}:{lead_id}`
**TTL**：300s（5 分钟冷却，成本控制核心：同一线索 5 分钟内至多 LLM 分析一次）
**写入方**：`src/services/recap/tasks/lead_refresh.py` 适配器（执行前 SET NX 占坑）
**失效时机**：LLM 调用 / 解析 / 回写失败时主动 `delete` 删键（允许下一条消息重试）；正常完成靠 TTL 过期
**关键约束**：冷却跳过不丢数据——分析读执行时刻的消息快照，被跳过期间的消息由下一次触发（冷却到期后客户任一消息再触发）一并覆盖
**源文件**：`src/services/recap/tasks/lead_refresh.py`（前缀注册：`src/core/cache_utils.py`；设计：`docs/subagent/pre-sales/lead-capture-refresh-design.md` §5.3.1）

### 7.4.8 external_push_human 冷却防抖

**存储**：Redis + 内存降级（同 7.4.7，`redis_client.acquire_lock` 降级进程内 MemoryBackend——注意：内存降级版 acquire_lock 不支持 ex 参数、键不设 TTL，Redis 降级期间冷却键要到进程重启才清空，成功路径的「靠 TTL 过期」语义在降级模式下不成立；7.4.7 同根因）
**键模式**：`external_push_human_cooldown:{tenant_id}:{session_id}`
**TTL**：60s（1 分钟冷却：同一会话 1 分钟内至多推送一次第三方系统；仅 Redis 模式生效）
**写入方**：`src/services/recap/tasks/external_push_human.py` 适配器（推送前 SET NX 占坑）
**失效时机**：推送循环 / 委托登录失败时主动 `delete` 删键（允许下一条人工期消息重试）；正常完成靠 TTL 过期
**关键约束**：不要求留资，故按 session 维度冷却（区别于 7.4.7 的 lead_id 维度）；冷却跳过不丢数据——推送读执行时刻的消息快照，被跳过期间的对话由下一次触发一并覆盖
**源文件**：`src/services/recap/tasks/external_push_human.py`（前缀注册：`src/core/cache_utils.py`；设计：`docs/subagent/pre-sales/lead-capture-refresh-design.md` §9.5）

### 7.4.9 recap 冷却跳过延迟补推

**存储**：仅 Redis、禁内存降级（zset 队列 + string payload 两键配合；跨进程队列——API worker 写、background_runner 消费，降级写入对消费者进程永远不可见，对齐 7.4.6 rpush 语义）
**键模式**：
- `recap_deferred_queue`（zset，member=`{tenant_id}:{session_id}:{task_name}`，score=补推到期 epoch 秒）
- `recap_deferred_payload:{tenant_id}:{session_id}:{task_name}`（RecapPayload 序列化 JSON，round_message_id 加 `-defer` 后缀生成新幂等键）

**TTL**：zset 无 TTL（成员取出即删）；payload 键 = 补推延迟 + 5s 缓冲 + 300s 冗余
**写入方**：`src/services/recap/tasks/external_push_human.py` 冷却跳过分支（按冷却键剩余 TTL + 缓冲登记补推）
**消费方**：`src/background_runner.py` `_recap_consumer`（每轮轮询 `runner.poll_due_deferred_tasks`，到期成员整段移除后派发执行）
**失效时机**：同会话同任务重复跳过时 payload latest-wins 覆盖；payload 过期后 zset 残留成员在取出时跳过并清理
**关键约束**：解决「冷却期跳过后客户再无新消息，最后一批人工期消息永不推送」的缺口；多副本竞争由 RECAP_TASK_DEDUP 幂等键兜底（defer 后缀轮次的幂等键是新鲜的，先占坑者执行）；写入侧 `is_available()` 门控（Redis 不可用登记失败返回 False，退化为旧行为等下一次触发一并覆盖，禁止内存降级）；zadd 失败经 zscore 回读确认，未入队即清理 payload 键并返回 False；消费侧 payload 用 getdel 原子取出，避免并发 re-defer 覆盖的新 payload 被误删
**源文件**：`src/services/recap/runner.py`（defer_recap_task / poll_due_deferred_tasks）、`src/services/recap/tasks/external_push_human.py`、`src/background_runner.py`（前缀注册：`src/core/cache_utils.py`）

### 7.4.10 Excel 模板结构分析缓存

**存储**：Redis；`is_available()` 为 False 时跳过缓存直接调 LLM（不做内存降级——结构分析结果跨进程复用才有价值，且缺少缓存只是回退到旧行为）
**键模式**：`excel_structure:v1:{模板内容 sha256[:32]}:{data 键签名[:16]}`（键签名 = data 的 row/meta/totals 键集合排序后的 sha256）
**TTL**：3600s
**失效时机**：模板文件内容变化（hash 变）或 data 键集合变化（如新增列）自然不命中；TTL 到期自动失效；无主动清除入口（模板按内容寻址，旧键滞留仅占用 TTL 内的少量内存）
**关键约束**：结构 = 模板版式绑定 + 数据键到列的映射，两者都相同才可复用；模板字节相同但来自不同路径/租户也安全（结构不含业务数据）；`llm_callable` 注入（测试）时读写缓存均关闭；Redis 读失败/反序列化失败静默降级为重新分析
**收益**：单次结构分析是思考型 LLM 调用（2026-11-18 聊易实测 79~92s），同模板重复填充可跳过
**源文件**：`src/tools/excel/excel_template_ai.py`（analyze_structure_safe，前缀注册：`src/core/cache_utils.py`）

### 7.5 定时任务调度器启动锁

多 worker 环境下，确保只有单个 worker 启动 APScheduler 调度器，避免重复注册定时任务。

**存储**：Redis + 内存降级
**键模式**：`sched_task_lock:manager`（全局唯一，无 identifier 维度）
**TTL**：300s（5 分钟）
**失效时机**：调度器 `shutdown()` 时主动释放；TTL 自动过期兜底（worker 异常退出时）
**源文件**：`src/scheduler/manager.py`

### 7.6 单副本调度器驱动锁

多副本/多 worker 部署时，确保任务循环（领取、tick 生成、stale 回收）只由单个副本驱动，其余副本抢锁失败后空转等待。

**存储**：Redis + 内存降级
**键模式**：
- `wechat_mp_scheduler_lock`（公众号内容调度器，`src/wechat_mp/scheduler.py`）
- `hongtao_shop_scheduler_lock`（宏陶商城调度器，`src/tenant_custom/hongtao_shop/scheduler.py`）

两键均全局唯一、无 identifier 维度；hongtao_shop 为租户定制模块，仅启用 `tenant_custom_modules` 含该模块的部署（如 agent2）出现。

**TTL**：300s（5 分钟租约），驱动循环内周期续期（远短于租约）
**失效时机**：驱动协程退出时释放；TTL 自动过期兜底（副本异常退出时），失锁后按 `LOCK_RETRY_SECONDS`（30s）空转重抢
**源文件**：`src/wechat_mp/scheduler.py`、`src/tenant_custom/hongtao_shop/scheduler.py`（前缀注册：`src/core/cache_utils.py`）

### 7.7 AI 获客打开记录合并水位

AI 获客邮件打开追踪的定时合并任务（每 10 分钟）记录已扫描的 `bs_ai_lead_gen_opens.id` 水位，下轮只扫描增量打开事件。

**存储**：Redis + 内存降级
**键模式**：`ailg_opens_sync:watermark`（全局唯一，无 identifier 维度）
**TTL**：无（持久键）
**失效时机**：不失效（水位单调递增）；Redis 不可用时降级内存（仅当前进程有效，调度器单实例运行不影响正确性，退化行为是从 0 重扫，聚合幂等）
**源文件**：`src/services/lead_opens_sync.py`（前缀注册：`src/core/cache_utils.py`）

### 7.8 系统健康监控快照/心跳/研判

平台管理后台「系统健康监控」（`/portal/system-health`）的三组数据，由 background 容器 APScheduler 采集器每 15s 写入、HTTP API 只读。设计文档：`docs/system/system-health-monitor-design.md`。

**存储**：Redis（**显式禁用降级内存充当数据**：采集器 tick 与 API 读取端都以 `redis_client.is_available()` 为前置守卫，Redis 不可用时采集跳过、API 返回 `storage_unavailable`，绝不读降级内存快照充当监控数据）
**键模式与 TTL**：

| Key | TTL | 用途 | Redis 不可用时 |
|-----|-----|------|---------------|
| `monitor_snapshot` | 90s | 整体健康快照 JSON（runner/system/business/middleware 四组指标 + 活性指纹状态） | API 报 storage_unavailable，不读降级内存 |
| `monitor_heartbeat` | 90s | 采集器心跳（value=ISO 时间戳，每轮刷新） | 同上 |
| `monitor_assessment` | 600s | AI 健康研判结论（LLM，失败回落规则层判定；含离散态 hash 去重） | overview 不返回 assessment |

**失效时机**：TTL 过期即视为采集中断（页面 60s 未更新显示「采集中断」）；采集器恢复后下一轮自动重写
**源文件**：`src/services/system_health/collector.py`、`src/services/system_health/assessment.py`（前缀注册：`src/core/cache_utils.py`）

### 7.9 腾讯文档 OAuth 回调 state

腾讯文档知识库导入 OAuth 授权流（任务 #2）的回调防 CSRF 一次性 state，绑定发起授权的 (tenant_id, user_id)。

**存储**：Redis + 内存降级
**键模式**：`tdoc_oauth_state:{state}`（state 为 uuid4 hex，一次性）
**TTL**：600s（不小于授权 code 的 10 分钟有效期）
**失效时机**：回调消费时 GETDEL 原子取删（防重放）；TTL 过期自动失效。消费侧 `getdel` 禁降级（Redis 不可用返回 None，回调 fail-closed 引导重试）
**源文件**：`src/services/tencent_docs/oauth.py`（前缀注册：`src/core/cache_utils.py`）

### 7.10 乐享知识库 access_token

乐享知识库导入（`src/services/lexiang_kb/`）的 OpenAPI access_token 缓存。token 2h 有效，获取接口限 20 次/10 分钟，必须全局缓存复用。

**存储**：Redis + 内存降级
**键模式**：`lxkb_token:{tenant_id}`（凭据租户级，每租户一个乐享企业）
**TTL**：7000s（略短于官方 7200s，留刷新余量）
**失效时机**：TTL 过期自动失效；凭据保存/解绑时主动删除（AK/SK 轮换后旧 token 不沿用）
**源文件**：`src/services/lexiang_kb/client.py`（前缀注册：`src/core/cache_utils.py`）

另登记：`lxkb_scheduler_lock`（乐享导入调度器单副本驱动锁，复用 tdoc 调度器，TTL 300s 周期续期，语义同 tdoc 调度锁；tdoc 的 `tdoc_import_scheduler_lock` 历史上未注册进 CacheKeys，口径一致性可后续补齐）。

---

## 8. 去重缓存（PostgreSQL）

### 8.1 渠道消息去重

跨 Worker 的消息去重记录，防止多 Worker 重复处理同一渠道消息。

**存储**：PostgreSQL（`channel_message_dedup` 表）
**键模式**：基于渠道消息唯一标识
**TTL**：300s（5 分钟），通过 `cleanup_expired()` 定期清理
**清理策略**：定时任务调用 `cleanup_expired()` 删除过期记录
**源文件**：`src/channels/idempotency.py`

> **注意**：这是唯一不使用 Redis/内存的去重机制，因为 PostgreSQL 在多 Worker 环境下提供最强的原子性保证。

---

## 9. 缓存架构要点

### 9.1 无条件的 Redis 使用

由于所有操作都通过 `redis_client`（自动选择 Redis 或内存降级），各组件代码中**从不检查 `if redis_enabled:`**。这意味着无论 Redis 是否运行，应用行为完全一致。

### 9.2 TTL 标准

| 场景 | 标准 TTL | 原因 |
|------|---------|------|
| 业务数据（权限、配额、Prompt） | 300s（5 分钟） | 平衡一致性与性能 |
| Token 验证 | 匹配 JWT 过期时间（最大 7 天） | 与认证周期对齐 |
| 会话队列协调 | 5s ~ 120s | 实时协调，短 TTL 快速恢复 |
| 短期记忆 | 3600s（1 小时） | 对话上下文需长期保持 |
| 实例状态 | 3600s（1 小时） | 状态心跳，长 TTL 减少写入 |

### 9.3 失效策略总结

| 缓存类型 | 失效方式 |
|---------|---------|
| Token/用户缓存 | 主动删除（登出、权限变更） |
| Prompt 缓存 | 级联失效（内容失效 → 同时清除标签缓存） |
| 权限/配额缓存 | TTL 过期（隐式） |
| 技能/配置缓存 | 进程重启 / 手动 `reload` |
| 会话队列 | TTL 自动过期 + 完成时释放 |
| 消息去重 | 定时任务清理 |

### 9.4 缓存与数据库的关系

```
Redis / 内存缓存（热数据，快速读取）
    ↕ TTL 过期 / 主动失效
PostgreSQL（持久化，权威数据源）
```

- **缓存不是权威数据源**：所有缓存数据都可以从数据库重建
- **缓存不一致的排查方向**：检查对应缓存的 TTL 和失效时机是否正确
- **多 Worker 一致性**：依赖 Redis（非内存降级）时保证一致；内存降级模式下各 Worker 独立缓存

---

## 10. 缓存键命名总览

```
{REDIS_KEY_PREFIX}:
├── token:{token}                    # Token 认证
├── user:{user_id}                   # 用户信息
├── rate_limit:{category}:{key}      # 限流器
├── prompt_registry:{prompt_id}      # Prompt 注册
├── prompt_label:{prompt_id}:{label} # Prompt 标签
├── prompt_content:{prompt_id}       # Prompt 内容
├── agent_quota:{tenant_id}:{agent_id}  # 智能体配额
├── user_agents:{user_id}:{tenant_id}   # 用户-智能体访问
├── session_lock:{sid}               # 会话锁
├── session_cancel:{sid}             # 会话取消
├── session_merge:{sid}              # 会话合并
├── session_pending:{sid}            # 会话待处理
├── session_responding:{sid}         # 会话响应中
├── instance_status:{instance_id}    # 实例状态
├── uploaded_file:file_{uuid12}      # 图片/文件资产元信息（Hash，与 cp 共用）
├── image_fetch_url:{sha256(url)}    # Web 图片抓取去重
├── subagent_greeting:{agent_id}     # 数字员工空态摘要（LLM 生成缓存）；租户上下文 subagent_greeting:{tenant_id}:{agent_id}
├── external_login_token:{tenant_id}:{subagent}:{mobile}  # 外部系统委托登录 token（23h）
├── external_login_token_session:{tenant_id}:{subagent}:{session_id}  # 会话级委托登录 token 凭证托管（23h）
├── form_schema:{tenant_id}:{subagent}:{module}           # 第三方表单 schema 元数据（TTL=FORM_FILLING_CACHE_TTL，默认 10min）
├── open_modules:{tenant_id}:{subagent}:{scope}           # 第三方开放模块清单（TTL=FORM_FILLING_CACHE_TTL，默认 10min）
├── recap_task:{tenant_id}:{task_name}:{round_message_id}  # recap 任务幂等（24h）
├── recap_task_queue                                       # recap 任务队列（FIFO，无 TTL，消费即出队）
├── excel_structure:v1:{模板sha256}:{data键签名}          # Excel 模板结构分析结果（1h，Redis 不可用则跳过）
└── sched_task_lock:manager          # 定时任务调度器启动锁

系统健康监控（src/services/system_health/）：
├── monitor_snapshot                 # 整体健康快照（90s）
├── monitor_heartbeat                # 采集器心跳（90s）
└── monitor_assessment               # AI 研判结论（600s）

内存缓存（无 Redis 键前缀）：
├── Dict[tenant_id → skills]         # 租户技能
├── Dict[name → template]            # Prompt 模板文件
├── Dict[session_id → deque]         # 短期记忆
└── _metadata_cache                  # 页面元数据

PostgreSQL（去重表）：
└── channel_message_dedup            # 渠道消息去重
```

## 微信 RPA 渠道（wechat_rpa，2026-12-23）

源文件：`src/saas/api/wechat_rpa.py`、`src/channels/wechat_rpa/pipeline.py`、`src/channels/wechat_rpa/alerts.py`、`src/channels/wechat_rpa/rate_limit.py`（设计 docs/design/weixin/wechat-rpa-channel-design.md §5.4/§8/§9）

| 键前缀 | 模式 | TTL | 说明 | 主动失效 |
|---|---|---|---|---|
| `wrc_idem` | `wrc_idem:{bind_id}:{client_msg_id}` | 300s | 入站幂等预检 SETNX 占坑；DB 主键 channel_message_dedup 为最终防线 | 绑定删除时 `delete_cached_pattern` |
| `wrc_bind` | `wrc_bind:{bind_id}` | 60s | 绑定配置短缓存（TTL 上界=心跳间隔，token 轮换旧 token 失效窗口有界）；只缓存鉴权最小字段 | 绑定编辑/停用（轮换入口，M5 接） |
| `wrc_hb` | `wrc_hb:{bind_id}` | 300s | 连接器心跳快照 JSON（账号/在线/monitor 健康）；M5 掉线告警消费 | 心跳覆盖刷新 |
| `wrc_chats` | `wrc_chats:{bind_id}` | 600s | 心跳 recent_chats 候选群清单，管理后台 chat_id 回填数据源 | 心跳覆盖刷新 |
| `wrc_merge` | `wrc_merge:{bind_id}:{session_id}` | 35s | 同群 30s 合并判定窗口 SETNX 占坑；到期统一判定 | 自然过期 |
| `wrc_rate` | `wrc_rate:{bind_id}:{acct\|grp\|burst\|circuit}:{key或桶}` | 10min~2天 | M4 风控计数器（日限计数 TTL 2 天、突发桶 TTL 10min、熔断 TTL 30min） | 绑定删除时 `delete_cached_pattern` |
| `wrc_alert` | `wrc_alert:{bind_id}:state`、`wrc_alert:summary` | 2天 / 150s | M5 告警态（hb_miss/offline_cnt 计数 + 各告警项在途标记）；summary 为全体绑定汇总供健康页采集器读取 | 绑定删除/停用时 `delete_cached_pattern`；每轮扫描覆盖 |
| `wrc_qr` | `wrc_qr:{bind_id}` | 180s | 掉线期登录二维码 JSON（png_b64/source/ts，连接器心跳仅在 wechat_online=false 时携带并刷新）；account_offline 断联通知扫码直链与绑定详情页消费 | 恢复在线时心跳主动删除；绑定删除 `delete_cached_pattern`；自然过期 |
| `wrc_daily` | `wrc_daily:{business_date}` | 4h | wechat_rpa 每日总结整轮互斥锁（SETNX 防定时/手动并发重跑）；业务结果落 bs_wechat_rpa_daily_summaries 不走缓存 | 自然过期（无主动失效需求）；未占到锁的轮次直接跳过 |
