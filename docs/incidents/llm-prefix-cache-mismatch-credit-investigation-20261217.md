# LLM 跨轮前缀缓存失配致单轮积分暴涨 — 排查与定位手册（2026-12-17）

> **状态**：排查进行中，待指纹插桩部署后继续定位失配链路。
> **关联**：压缩 metadata TEXT 事故修复（master 09f9f04c5，2026-12-16 11:10 +0800 生产生效，见 `docs/ideas_finished.md` 20261215-1500）；本文是该修复部署后复查的延续。

---

## 1. 问题

2026-12-16 部署 09f9f04（压缩 metadata 修复）后，仍出现单轮 10+ 积分消耗（正常 2~3 积分）。部署后至 12-17 13:00 共 10 笔 >8 积分、合计 151.8 积分。

**先澄清一个误导**：测试截图引用的会话 `wecom_proxy_ee560dedc7dd53d092a62d44`（企微代理：测试）最后一条 trace 是 **12-15 17:21**，早于部署时间；部署后 wecom_proxy 渠道全量 0 条 trace。该会话的 13~28 积分 trace 全是修复前行为，不能作为「修复无效」的证据。

## 2. 计费口径速查（先算清账再排查）

DeepSeek 系（deepseek / deepseek_qn，usage_factor=50）单价：input 2.0 元/M、cached_input 0.04 元/M，即：

| 项 | 每百万 token 积分 | 算式 |
|---|---|---|
| 未缓存输入 | **100 积分/M** | `tokens / 10000` |
| 缓存命中输入 | 2 积分/M | `tokens / 500000` |
| 输出 | 400 积分/M | `tokens × 8 × 50 / 1M` |

缓存命中价是未缓存价的 **1/50**——所以「每轮首调命中率」直接决定单轮成本：170k 上下文全命中首调 ≈ 0.4 积分，全未命中 ≈ 17 积分。核查 SQL：

```sql
SELECT input::jsonb->>'non_cached_input_tokens', input::jsonb->'detail'->>'credits'->>'non_cached_input'
FROM chat_records WHERE credit_cost > 8 AND created_at > '2026-12-16';
-- 或看 obs_spans：prompt_tokens / cached_tokens / cost
```

## 3. 已确认的事实与结论

### 3.1 09f9f04 修复已验证生效

- 生产容器代码含 `_metadata_dict` / `_decode_json_field`；`skipped_due_to_error` 日志部署后清零
- 全局 llm_call 平均缓存命中率：12-16 = 80.9%、12-17 = 83.5%（事故期 4.8%）
- 多数轮次（部署后 479 笔）<3 积分，异常集中在少数长上下文轮

### 3.2 剩余高消耗的机制：跨轮前缀失配 × 长上下文

部署后 10 笔高消耗中 7 笔为同一 tenant（29304e2196e8）的 wecom_kf sales-assistant 长会话，模式高度一致：

| 时间 | 单轮 prompt | 首调命中 | 首调成本 |
|---|---|---|---|
| 12-17 12:12 | 170,363 | 7,296（4.3%） | 16.39 |
| 12-16 16:01 | 159,552 | 7,296（4.6%） | 15.30 |
| 12-16 16:20 | 132,389 | 4,608（3.5%） | 12.83 |
| 12-17 10:04 | 104,287 | 7,296（7.0%） | 9.76 |

即：**每轮第一次 llm_call 只命中 system prompt（~7.3k tokens），其后 10~17 万 tokens 全按未缓存价计费**；同轮后续调用缓存恢复 91~97%。另有 1 笔 web chat 37.86 积分属超长 agentic 任务（27 轮、输出 19.3 积分），机制不同不并案。

### 3.3 wecom_proxy 会话四阶段对照（截图疑问的解释）

测试问「压缩后 1~10 行为何仍高于压缩前的 2 积分」。该会话逐轮首调命中率分四阶段：

| 阶段 | 时间 | 上下文 | 首调命中 | 单轮成本 |
|---|---|---|---|---|
| ① 健康期 | 12-14 上午 | 68k→135k | **91~96%** | 0.8~2 积分 |
| ② 失配期（metadata bug） | 12-14 13:19 起 | ~135k | **4.8%**（只中 6.5k system prompt） | 13~14 积分 |
| ③ 压缩恢复轮 | 12-15 17:06 | 149k 压缩输入 | — | 19.67（压缩调用 15.70 + 对话 ~4） |
| ④ 压缩后 | 12-15 17:09~17:21 | 36k→73k | **隔轮震荡**：命中轮 75~89% / 失配轮 0~14.5% | 命中轮 1.1~2.1 ✅ / 失配轮 3.7~9.71 |

结论：**不是压缩后整体变贵——命中轮已回到 1~2 积分级；贵的是隔轮出现的「前缀全失配」轮**（只命中 system prompt，几万 token 未缓存计费），且上下文每轮 +2k 持续增长，失配轮成本随之上涨。压缩改写前缀只影响压缩后第一轮（预期一次性成本），不是主因。健康期 92%+ 命中证明：只要前缀稳定，135k 上下文也能 2 积分/轮。

### 3.4 压缩阈值放大（用户裁决：不下调）

`configs/config.yaml:191` `token_threshold_absolute: 256000`：上下文可膨胀到 256K 才压缩，部署后 0 次压缩触发，wecom_kf 会话已涨到 185k。失配轮成本与上下文成正比，阈值越大失配越贵。2026-12-17 用户裁决**不下调**该值，靠定位失配根因解决。

## 4. 待定位问题（下周排查目标）

跨轮前缀在 system prompt（~13k chars）之后的**第一条消息**就分歧。已有线索：

1. **该 wecom_kf 会话各轮首调 message_count 剧烈波动**：95→2→32→46→22→131→112。其中 16:01→16:05 仅隔 4 分钟从 95 条变 2 条——疑似会话上下文被重置（渠道会话生命周期 / 人工接管 / 某种归档触发）。
2. 健康期（12-14 上午）连续轮 91~96% 命中 → 失配不是常态行为，与某个状态切换相关。
3. 候选根因假设（按优先级）：
   - **A. worker 进程切换 × ShortTermMemory 进程内隔离**：8 个 runner worker 各自持有内存窗口；轮 N+1 落到另一 worker → 从 DB 重建（`_load_channel_history` / `get_context` cache miss），若重建结果 ≠ 内存窗口内容（enhanced user 消息 vs DB 原文、tool 消息格式差异），则从第一条消息起分歧 → 全失配
   - **B. 渠道会话重置/重建路径切换**：wecom_kf 会话生命周期事件（转人工、超时接管、归档）触发上下文重置
   - **C. ShortTermMemory TTL**：`memory.short_term.ttl: 3600`，间隔 >1h 的轮必然清空重建（ overnight 冷启动无法避免，但成本随上下文大小可控）
   - **D. DeepSeek 服务端缓存驱逐**：服务端 LRU/TTL 也会丢缓存（与 A/B/C 叠加，需用指纹排除我方前缀变化后再归因到此）

## 5. 前缀指纹插桩（已完成待部署）

### 5.1 实现

`src/core/trace_collector.py` 新增 `_llm_prefix_fingerprint()`，每次 llm_call 在 obs_spans.input 记录 `prefix_fingerprint`：

| 字段 | 含义 |
|---|---|
| `system_prompt_hash` | 系统提示词 sha1 前 8 位 |
| `chain` | 逐消息链式哈希 `h[i]=H(h[i-1]+整dict序列化哈希)`，tool_calls/tool_call_id/reasoning_content 等所有进 prompt 字段全部参与；上限 512 条 |
| `spec` | 逐消息 `role首字母:content长度`（逗号连接），区分「内容变」vs「消息增删」 |
| `hostname` / `pid` | worker 容器 / 进程标识（验证假设 A） |

精简 span（非最后一次调用）与全量 span（最后一次）都携带；只存哈希与长度，无内容、无敏感信息。单测：`tests/unit/test_trace_llm_spans.py`（+6 例，22 例全过）。

### 5.2 部署后定位步骤

**第一步：取相邻两轮的首调 chain 对比**

```sql
SELECT t.created_at, t.total_cost,
       s.input::jsonb->'prefix_fingerprint'->>'hostname' AS worker,
       s.input::jsonb->'prefix_fingerprint'->>'pid'      AS pid,
       s.input::jsonb->'prefix_fingerprint'->>'chain'    AS chain,
       s.input::jsonb->'prefix_fingerprint'->>'spec'     AS spec
FROM obs_spans s JOIN obs_traces t ON t.trace_id = s.trace_id
WHERE s.name = 'llm_call'
  AND t.session_id = '<目标会话ID>'
  AND s.input LIKE '%summary_only%'
ORDER BY t.created_at, s.start_time;
-- 每轮取 rn=1 的首调（summary_only 的第一条）
```

**第二步：判读**

- 两个 chain 数组**第一个不同的下标 i** = 前缀失配的第一条消息：
  - `i=0`（chain[0] 就不同）→ 第一条历史消息内容/形态变了 → 重点查假设 A（内存 vs DB 重建差异，对照 `spec` 看长度是否一致）
  - `i>0` 且其后全不同 → 消息在 i 处被**插入/删除**（窗口滑动/重置）→ 查假设 B/C
- `spec` 长度相同但 chain 不同 → 同长度内容变了（如 enhanced 与原文差异、metadata 形态差异）
- `worker`/`pid` 与上一轮不同且本轮失配 → 假设 A 实锤；worker 相同仍失配 → 转向假设 B/C/D
- `system_prompt_hash` 变了 → system 段失配（动态内容注入）

**第三步：归因验证**

- 失配定位到消息后，比对该消息在两轮的实际来源路径（内存窗口 append 的内容 vs `read_channel`/`_load_channel_history` 重建的内容），差异点即修复点
- 若指纹完全一致但缓存仍未命中 → 服务端驱逐（假设 D），归因为外部因素，考虑从上下文规模侧缓解

**辅助口径**：某轮成本是否为失配轮，直接看首调 `cached_tokens/prompt_tokens`；`cached_tokens ≈ 6144~7296`（system prompt 段）即全失配轮。

### 5.3 部署注意

- 插桩随下次发版生效（api + 全部 runner worker 容器均需更新，worker 是独立容器 8 个）
- 生效后无需配置，自动落 obs_spans.input；对存量 trace 无回填

## 6. 相关文件

| 文件 | 说明 |
|---|---|
| `src/core/trace_collector.py` | 指纹插桩（`_llm_prefix_fingerprint` / `_handle_llm_call` / `_lean_llm_span`） |
| `tests/unit/test_trace_llm_spans.py` | 指纹单测 6 例 |
| `src/memory/short_term.py` | ShortTermMemory（maxlen 200 / ttl 3600，`get_context` cache miss → DB 恢复） |
| `src/services/agent_runner/runtime/history.py` | `_build_messages` / `_load_channel_history`（active summary 注入、渠道历史重建） |
| `src/services/agent_runner/runtime/history_repository.py` | `read_channel`（limit = max_messages+1） |
| `src/services/agent_runner/runtime/compression.py` | Runner 同步压缩接入 |
| `configs/config.yaml:184-191` | `max_messages: 200` / `ttl: 3600` / `token_threshold_absolute: 256000` |

---

## 7. 2026-12-21 定位结果与修复（实发形态重放）

> 指纹插桩（0e36d4f）部署 agent2 后首次实战，一次比对定位成功。状态：修复已完成开发待部署验证。

### 7.1 消耗分布

2026-12-21 agent2 全天 56 笔 llm_call 共 136.4 积分，其中 6 笔冷调用（>30k prompt、<10% 命中）占 83.3 积分（61%），全部来自同一会话 `wecom_proxy_62515183caf311bfe6166fc2`（企微代理·普通账号监控后，上下文已涨到 165k）；其余轮次 0.4~5 积分正常。全局命中率 82% 无退化。

### 7.2 根因（指纹实锤）

每轮批任务都是新 Runner 执行，历史从 `chat_messages` 重建；轮首调与上一轮实发前缀在**上一轮用户消息处分歧**，两处「实发 ≠ 入库」：

1. **时间戳前缀不落库**：`context_assembler.py` 给当前轮用户消息加 `[当前时间: ..., Monday, 今年是2026年]\n\n` 前缀（恰好 48 字符，`%A` 输出英文 Monday），`chat_messages` 存的是无前缀原文。指纹 spec 逐消息 `role:长度` 直接读出（实发 3452 / 入库 3404，多轮恒差 48）。
2. **prompt_augmentations 不落库**：`instruction_snapshot`（≈150 字符）+ 回复纪律（≈1420 字符）作为独立 user 消息拼进实发请求（在 reorder 之后追加，不经 P0-3 清洗），重建时消失。

后果分两层：

- **我方分歧**：轮首调从上一轮用户消息起全算新前缀 → 即使服务端缓存正常，上一轮整轮按未缓存价重付，轮首命中被压在 71~91%（2.7~5 积分）。
- **服务端 0% 命中叠加**：七牛 deepseek 网关对部分轮首 0% 命中——10:42:29 那笔为纯追加（chain 与上一条完全同前缀）仍 0% 命中，可证与我方前缀无关；agent2 仅 1 个 deepseek_qn key，已排除密钥轮换，疑网关后端节点切换/缓存驱逐。150k+ 上下文把每笔冷调单价放大到 13~16 积分。

### 7.3 修复设计（实发形态重放）

| 环节 | 文件 | 改动 |
|---|---|---|
| 记录 | `src/services/agent_runner/runtime/context_assembler.py` | 装配完成后把实发形态存 `state.resources['wire_user']`（content 为多模态 parts 时存 None 跳过） |
| 落库 | `src/services/agent_runner/transaction_repository.py` | `write_history` 把 wire_content / wire_augmentations / wire_injection 合并进主 user 消息 metadata；**content 保持原文**（展示/审计口径不变） |
| 重放 | `src/core/message_wire_replay.py`（新） | `replay_wire_group()`：wire_content 替换主消息 content + augmentations/injection 逐条重放，整组打 `wire_group` 标记 |
| P0-3 豁免 | `src/core/agent_engine/context.py` | `reorder_history` 连续 user 清洗对标记组豁免（实发本就允许连续 user——augmentations 在 reorder 之后追加），出口统一剥标记 |
| 读出口 | `history.py` web/channel 两分支 + `short_term.py` `_load_from_db` | 重建时重放；旧数据无 wire 字段零变化（graceful） |

关键约束：

- wire 字段只写主 user 行（write_history 幂等键 runner_id:user），旧行/compat 路径（CompatibilityControl.save 为 no-op，持久化在旧调用方）不受影响，为已知残余。
- 重建重放组必须与实发逐字节一致（dict 级等价，含 P0-3 豁免与窗口裁剪确定性），否则前缀缓存仍失配；单测 `tests/unit/test_message_wire_replay.py` 用 `_llm_prefix_fingerprint` 同款哈希口径锁 parity。
- 重放不改变计费调用点（无新增 LLM/embedding 调用），无计费审计影响。

### 7.4 预期收益与残余

- 我方分歧修复后，轮首命中恢复 ~99%（省 2~3 积分/轮首）。
- 服务端 0% 命中笔数 × 13~16 积分仍存在，部署后观察频率再决定是否向七牛反馈缓存粘性；256K 阈值维持 2026-12-17 裁决不下调。

## 8. 2026-12-21 生产复查：滑动窗口 + 压缩落库失败（第二层根因）

433fcfe 部署 agent2 后测试环境正常，但生产（agent.aidingyi.cn，万联易达
`wecom_proxy_204eb09179b69713ab988a4d`）单笔仍 16~20 积分。指纹插桩二次实战
定位，与 §7 的 wire 失配是**叠加关系**，生产还有两层独立问题。

### 8.1 指纹证据（16:57 轮 vs 16:58 轮首调对比）

- 16:58 重建历史 = 16:57 历史砍掉头部 17 条 + 追加本轮：spec 的 (role, 长度)
  模式从 A[19:] 起 186/186 完全对齐，链式哈希从下标 2 断裂（B[2] 是另一条
  摘要消息，链式哈希因前缀分歧无法逐位比对，以 spec 对齐为准）。
- 每轮首轮 cached 仅 2048/8192（≈头部摘要+ack 段），轮内第 2/3 步调用命中
  98~99%（Qiniu 刚写完的缓存轮内可用）——**跨轮必失配、轮内正常**。
- 计费明细：单笔 17.55 积分 = 主循环 non-cached 127,837 tokens（12.78 积分）
  + deepseek-flash 3.95 积分（每轮白烧的失败压缩摘要 LLM 调用）。

### 8.2 根因链（三层叠加）

1. **200 条滑动窗口**：`history.py` read_web/read_channel 的
   `limit=memory.short_term.max_messages`（200）在活跃消息超限后每轮前移
   一次，历史整体错位，前缀从第 3 条消息断掉。适用于**全部智能体/全部渠道**
   的长会话（web/chat_messages 与 channel/channel_messages 同构），不是企微
   代理独有。按设计 200 条兜底压缩触发后活跃数回落 ~30 条，滑动只应是瞬态。
2. **压缩落库 100% 失败**：`mid_term.py` `_persist_atomically` 原顺序
   ① 查旧 active → ② INSERT 新 active → ③ 降级旧 active，违反
   `idx_ccs_session_active`（(session_id, source_type) WHERE status='active'
   部分唯一索引）——旧 active 未降级就插入第二条 active 必撞 duplicate key。
   该会话第二次及以后的压缩全部失败（log：`skipped_due_to_error ... duplicate
   key value violates unique constraint "idx_ccs_session_active"`）→
   compacted 永远写不进去 → 活跃消息卡 295 条 → 滑动永久化 + 每轮白烧摘要
   LLM（deepseek-flash ~4 积分/轮）+ 摘要停在 2026-12-18 version 1。
3. **Runner worker 巡检盲区**：`setup_logging`（含 error_log_sink → log_error
   表）只在 main.py / background_runner.py 挂载，`agent_runner/worker.py` 入口
   从未调用——runner 侧所有 ERROR 只进 docker logs，log_error 表零记录，
   周巡检（读 log_error）对该故障无感。生产 worker 已配 WRITE_LOG_ERROR=true
   但 sink 从未注册。

### 8.3 修复（2026-12-21，同日提交）

| 环节 | 文件 | 改动 |
|---|---|---|
| 落库顺序 | `src/memory/mid_term.py` `_persist_atomically` | 旧 active 降级挪到 INSERT 之前；docstring 同步；唯一索引并发防线保留（并发双压缩仍由约束拒绝后者，失败方回滚下轮重试） |
| 回归锁序 | `tests/unit/test_mid_term/test_persist_atomically.py` | 2 新用例：降级必须先于 INSERT（按 SQL 序断言）+ 降级 UPDATE 带 status='active' 条件 |
| 真库验证 | `tests/integration/test_persist_atomically_unique_index.py`（新） | 隔离库 3 用例：首次压缩 v1、第二次压缩成功且旧 active 变 superseded、连续三次 version 1→2→3 链 |
| worker 接 sink | `src/services/agent_runner/worker.py` `run_worker` | 入口补 `setup_logging()`，runner ERROR 从此进 log_error 表 |

验证：mid_term 全目录 395 passed + persist 单测 11 passed + worker/logging 相关
99 passed + 隔离库集成 18 passed（含 history_repository）。

### 8.4 部署后动作与预期

- 部署后该会话下一轮压缩应成功落库：活跃 295 → ~30 条，滑动停止，轮首命中
  恢复 ~98%+；单轮成本从 16~20 积分降至 ~1-2 积分（+压缩后首轮一次性代价）。
- 若部署后仍见 duplicate key 日志 → 检查多 worker 并发压缩同会话的调度重叠
  （约束拒绝属预期，失败方下轮重试；持续失败则需查压缩准入）。
- 全部部署环境的 worker 容器（agent-runner-worker-N、agent1/agent3 同名容器）
  需重启生效；重启后抽查 log_error 表应开始出现 runner 模块来源的记录。


## 9. 2026-12-23 agent2 复发调查：压缩双阈值盲区（方案 A 定版）

### 9.1 现象

agent2 测试服 10:35~10:52 企微代理监控会话 `wecom_proxy_62515183caf311bfe6166fc2`
连续 8 轮（用户 2 问 + 6 个监控自动轮）每轮 14.7~17.0 积分，合计约 129 积分；
正常轮内调用 99.9% 命中仅 0.4~0.6 积分，烧钱全部集中在轮首。

### 9.2 根因（指纹实锤）

1. —— 轮首前缀分歧：上一轮末 chain(209) vs 本轮首 chain(205) 公共前缀仅 2→
   滑动窗口位移/消息集合变化使重建历史在第 2 条消息后分歧，Qiniu 前缀缓存对轮首
   必然全冷。wire 回放（§7 修复）已验证逐字节正确（轮末 span m2 == wire_content
   3450 字符），非回放缺陷。
2. —— 压缩双阈值盲区（主因）：
   - token 阈值 256K（12-17 裁决不下调）→152k 够不着；
   - 消息数阈值 200 按活跃条数计→该会话单条 batch 消息 3.4k 字符
     （约 790 token/条），烧钱期间活跃条数一直约 199，10:52 才过 201。
3. —— 10:54 压缩触发（158857→22018 token，message_threshold(201/200)）
   后轮次降到 0.3~0.5 积分→上下文规模是唯一变量。

排查提示：obs_spans 非末次 llm_call span 是 summary_only（无全量 messages），
要取轮内最后一次调用 span 才有完整输入可 diff。

### 9.3 修复（方案 A，用户裁决：按来源覆盖阈值，全局 256K 不动）

| 环节 | 文件 | 改动 |
|---|---|---|
| 覆盖配置 | `src/config/settings.py` | `SourceThresholdOverride` 模型 + `memory.mid_term.source_threshold_overrides`（key=runner identity.source；web 型渠道会话压缩链路 source_type 恒为 'chat'，禁止用 source_type 作 key） |
| 阈值解析 | `src/memory/mid_term.py` | `_resolve_source_override` / `_message_count_threshold` 新增；`_effective_token_threshold` / `_eval_threshold` / `check_threshold` / `compress_now`（经济性闸门）/ `compress_session` 透传 `source_override` |
| 协调器 | `src/services/agent_runner/runtime/compression.py` + `executor.py` | `CompressionCoordinator` 接收并透传 `source_override=identity.source` |
| 配置 | `configs/config.yaml` | `wecom_proxy: token_threshold_absolute=100000, message_count_threshold=100` |
| 测试 | `tests/unit/test_mid_term/test_check_threshold.py` 等 | 覆盖命中/未命中/缺省键继承/触发判定/协调器透传 10 新用例；修 2 个受影响的既有桩 |

### 9.4 预期

wecom_proxy 会话压缩后活跃约 32 条（约 2.2 万 token），按覆盖阈值 100K / 100 条，
约 60~70 轮后触发压缩；触发轮一次性付全价约 8~10 积分，其余轮次轮首恢复前缀命中。
后台扫描（background_scan）保持全局阈值，不适用覆盖（已停用）。
