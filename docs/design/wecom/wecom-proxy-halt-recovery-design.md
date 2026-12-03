# 企业微信自动聊天停住（Halt）自愈与原地恢复设计

- **日期**：2026-12-03
- **代码基线**：`master @ a3aea4e99` / `codex/wecom-text-input-init @ 13deea877`
- **关联文档**：[企业微信代理任务设计 §9.3](wecom-conversation-operations-design.md#93-监控与激活)、[跨模块契约](wecom-proxy-task-contract.md)、[实施计划](../../plans/plan-wecom-proxy-halt-recovery.md)

---

## 1. 背景与目标

### 1.1 问题现状

在当前服务端实现中（已含 P19 `13deea877` 对 `WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`SNAPSHOT_UNSTABLE` 及 `VERSION_PROBE_TIMEOUT` 的 30 秒退避恢复），仍存在大量真实运行场景会导致会话永久进入 `status='halted'` 且无法恢复，最终迫使用户删除会话或新建任务：

| 类别 | `halted_reason` | 写入入口 | 真实触发场景 | 当前卡死原因 |
|---|---|---|---|---|
| **A. 客户端/企微环境类** | `KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`（无 `VERSION_PROBE_TIMEOUT`）、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`、`TARGET_NOT_FOUND` | `proxy_monitor.py:_finish_read_failure` | 企微自动升级未适配、重启后内存扫键失败/10 分钟负缓存、企微启停瞬间库文件或子进程不可用、会话暂未同步进本地库 | 均不在 `MONITOR_RECOVERY_REASONS` 白名单 → 命中一次即 `halted` → 调度器注销该组 → 客户端修好后服务端不再探测，停止再启动亦被 `_start_targets` 排除 |
| **B. 余额/权限提交拒绝类** | `submit_rejected:CREDIT_BLOCKED`、`submit_rejected:AGENT_NOT_ALLOWED`、`submit_rejected:PROFILE_FORBIDDEN`、`submit_rejected:TENANT_*`、`submit_rejected:USER_UNAUTHORIZED` 等 | `proxy_dispatcher.py:_fail_deterministic` | 租户余额用尽、套餐到期或智能体权限被收回 | `_fail_deterministic` 同时将任务停机、批次落 `failed(submit_rejected:*)`、**会话标 `halted`**；充值/恢复权限后重启被 `_start_targets` 排除（单会话任务直接报 `PROXY_NO_TARGETS`），且该 `cli_error` 不在 `NON_BLOCKING_SEND_ERRORS`，永远阻断读取 |
| **C. 游标/源库物理失效类** | `CURSOR_STALE`、`CURSOR_UNSUPPORTED`、`PROXY_BACKLOG_TOO_LARGE`、`CONTENT_UNAVAILABLE` | `proxy_monitor.py:_resume_target_baseline` / `_process_target` / `_persist_read_result` | 重装企微或清理记录导致换库（`source_generation` 变更）、旧游标锚点丢失、积压超 20 页（1000 条）、单条消息超 15KB 预算 | 旧游标物理上不可再续读；当前 `POST /{task_id}/targets/{target_id}/recover` 写死仅认 `zero_send_retry_exhausted`，无原地重建基线入口，只能删会话或新建任务 |

**根因归纳**：
1. **正向白名单天然漏网**：调度器（`src/scheduler/manager.py`）和监控入口（`proxy_monitor.py`）按 `MONITOR_RECOVERY_REASONS` 白名单准入，任何未列举的错误码都会直接退组并永久停死。
2. **缺少低频退避探活层**：除 30 秒短退避外，缺乏面向“人工/外部数分钟至数小时修复”场景的有界低频探测机制。
3. **缺少原地恢复入口**：既无法手动“立即重检”，也无法对游标失效会话在原任务内“从当前最新消息重新接管”。

### 1.2 设计目标

1. **客户端环境故障排除后自动自愈**：凡是原游标仍有效、仅因端侧/环境异常导致的读取失败，服务端持续低频探活；端侧问题排除后自动恢复监控并从原 `wb1_cursor` 无损补读，不丢消息、不重发。
2. **余额/权限恢复后一键启动续跑**：因余额不足或权限收回触发停机时，保留会话可启动状态和待回复批次，充值/赋权后直接点“启动”即可继续处理原消息，无需重建任务。
3. **游标物理失效支持原地重建基线**：换库、积压超限等无法沿旧游标续读的场景，在原任务原会话内一键从最新消息重建基线，保留任务配置、指令、智能体绑定和历史记录。
4. **兼容已交付客户端**：纯服务端 + Web 后台改造，不要求升级现有 Runtime 与 `wecom-cli`（1.3.12 及已交付版本直接可用），不新增数据库表或列。

---

## 2. 故障三分法与恢复策略

按**外部条件恢复后能否沿原 `wb1_cursor` 安全续读**，将所有导致中断的原因收口为 3 类，取代逐码维护的恢复白名单：

### 2.1 A 类：环境/客户端可自愈类（默认兜底）

- **范围**：除 C 类之外的**全部监控读失败码**，含短波动与需端侧处理的环境故障：
  - **短波动（30s 固定退避）**：`WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`SNAPSHOT_UNSTABLE`、`VERSION_PROBE_TIMEOUT`（沿用 `13deea877` 既有策略）。
  - **密钥扫键失败（对齐本地 10 分钟负缓存，600s 退避）**：`KEY_SCAN_FAILED`。
  - **其余端侧/环境错（指数退避 60s → 120s → 300s 封顶）**：`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`、`TARGET_NOT_FOUND` 及未来新增的任何非 C 类读取错误码。
- **协调粒度**：
  - **设备+账号组级单探针**（同设备同账号任一会话失败即全组暂停，到期仅派 1 个符合占用约束的探针读，验明健康后全组放行）：`WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`。
  - **单会话级退避**（仅推迟本会话，不影响同设备其他会话）：`SNAPSHOT_UNSTABLE`、`VERSION_PROBE_TIMEOUT`、`TARGET_NOT_FOUND`、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`。
- **恢复语义**：
  - 探活成功且通过 `self_user_id == wecom_account_id` 与 `source_generation == target.source_generation` 双重校验后，自动清退避（若是历史 `halted` 目标则同事务 `restore_monitor_cursor_in_tx` 翻回 `active`），从原 `wb1_cursor` 无损补读。
  - 若期间用户重装企微导致换库，探活读会返回不同的 `source_generation`，自动精确转入 C 类 `CURSOR_STALE`，不会静默吞消息或串号。

### 2.2 B 类：服务端余额/权限类（`submit_rejected:*`）

- **范围**：`proxy_dispatcher._PERMISSION_REJECT_CODES`（`CREDIT_BLOCKED`、`PROFILE_FORBIDDEN`、`TENANT_FORBIDDEN`、`TENANT_UNAVAILABLE`、`TENANT_EXPIRED`、`USER_UNAUTHORIZED`）以及派发前 `_agent_allowed` 失败（`AGENT_NOT_ALLOWED`）。
- **核心改动**：
  - 在 `proxy_dispatcher.py:_fail_deterministic` 中，当 `stop_task=True`（余额/权限类拒单）时：
    1. **不再调用 `mark_target_halted_in_tx`**，保持 `session.status = 'active'`；
    2. **不再将批次打成阻塞读取的 `failed(submit_rejected:*)`**，而是将批次转回 **`waiting`**（记录 `cli_error = 'submit_rejected:<code>'` 供详情页展示原因）；
    3. 仅将任务置 `stop_requested = TRUE` 并收敛为 `stopped`（保留最后停机原因供任务卡片展示）。
  - **恢复流程**：用户充值或恢复智能体权限后，点击任务【启动】：
    - `start_proxy_task` 校验 `_agent_allowed`、账号身份与归属后启动任务；
    - 首个监控 tick 的 `_requeue_waiting` 自动将该 `waiting` 批次重新排入 `pending`，派发器立即续跑原批次，**待回复客户消息零丢失**。
  - **历史兼容**：历史库中已存的 `halted_reason LIKE 'submit_rejected:%'` 目标，在 `_start_targets` 和 `POST /targets/{id}/recover` 中允许随任务重启或手动恢复翻回 `active`（同时清理对应 `failed(submit_rejected:*)` 对 `_read_purpose_in_tx` 的死锁阻断）。

### 2.3 C 类：原游标物理不可续类（唯一需要人工确认重设水位）

- **固定黑名单 `MANUAL_REBASELINE_REASONS`**：
  ```python
  MANUAL_REBASELINE_REASONS = (
      'CURSOR_STALE',
      'CURSOR_UNSUPPORTED',
      'PROXY_BACKLOG_TOO_LARGE',
      'CONTENT_UNAVAILABLE',
  )
  ```
- **策略**：
  - 命中 C 类时落 `status='halted'`、`halted_reason=<code>`，退出自动游标重读（避免拿已物理失效的游标无限空转）。
  - 提供**原地重建基线恢复入口**（复用 `POST /api/wecom-proxy-tasks/{task_id}/targets/{target_id}/recover`），在原任务原会话上重新执行 `_baseline_read`，校验账号和归属无冲突后刷新 `wb1_cursor`、`source_generation`、`processed_position`、`latest_seen_msg_id` 并翻回 `active`（放弃旧积压，从当前最新消息接续），**无需删除会话或重建任务**。

---

## 3. 核心机制详细设计

### 3.1 调度器准入改为“黑名单排除”

- **`src/wecom_conversation/proxy_tasks.py`**：
  - 定义 `MANUAL_REBASELINE_REASONS`（4 项）。
  - 将 `MONITOR_TARGET_CONDITION` 从正向白名单改为反向排除：
    ```sql
    (s.status='active'
     OR (s.status='halted' AND COALESCE(s.halted_reason, '') <> ALL(%s)))
    ```
    其中参数传入 `list(MANUAL_REBASELINE_REASONS)`。
- **`src/scheduler/manager.py` & `src/wecom_conversation/proxy_monitor.py`**：
  - `_load_wecom_proxy_groups()` 与 `_load_work_items()` 统一复用新的 `MONITOR_TARGET_CONDITION`。
  - **效果**：
    - 任何 A 类故障（包括未来 CLI 新增的瞬态/环境错误码）都不会导致设备组被调度器静默注销；
    - 线上已存在历史 `halted` 目标（如旧版本留下的 `KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`）在服务端升级后会自动重新进入低频探活，端侧已修好的会话自动恢复。

### 3.2 统一持久化退避状态（复用 `monitor_scan` JSONB）

不新增表或字段，统一在 `bs_wecom_proxy_task_sessions.monitor_scan` 中记录退避元数据：

```json
{
  "purpose": "inbound",
  "retry_at": 1764733200.0,
  "retry_reason": "VERSION_UNSUPPORTED",
  "retry_attempt": 2,
  "group_pause": true
}
```

- **退避时长计算**：
  - `WECOM_NOT_FOUND` / `NOT_LOGGED_IN` / `SNAPSHOT_UNSTABLE` / `VERSION_PROBE_TIMEOUT` → `30s`
  - `KEY_SCAN_FAILED` → `600s`（对齐 `wecom-cli` 本地 10 分钟 `scan_failure` 负缓存）
  - 其余 A 类错误 → `min(300, 60 * (2 ** min(attempt, 3)))`（即 `60s → 120s → 240s → 300s` 封顶）
- **跨进程/重启保持**：
  - 调度进程启动或主备切换时，`_run_targets` 直接从同组目标的 `monitor_scan` 中读取 `group_pause=true` 的最大 `retry_at` 与 `retry_reason` 重建组暂停状态；
  - 探活成功时，同事务清除同组全部目标 `monitor_scan` 中的 `retry_at` / `retry_reason` / `retry_attempt` / `group_pause` 键，并释放内存中的 `_account_read_pauses[key]`。
- **及时清除陈旧退避（避免“修好后还要干等 5~10 分钟”）**：
  - `complete_start`：任务重新启动已通过 `_identity_probe` / `_baseline_read` 真实读库验证，事务内同步清除该 `(tenant_id, user_id, device_id, wecom_account_id)` 下的组级退避标记与本任务目标的 `retry_at`；
  - 用户触发【立即检测】：清空目标及同组 `retry_at` 与内存组暂停，下个 10s tick 立即执行一次探测。

### 3.3 扩展 `POST /{task_id}/targets/{target_id}/recover` 原地恢复契约

沿用已有路由 `POST /api/wecom-proxy-tasks/{task_id}/targets/{target_id}/recover`，新增可选请求体 `{ "mode": "probe" | "rebaseline" }`（省略时自动按目标状态推断，向后兼容旧版 `zero_send_retry_exhausted`）：

| 目标当前状态 | 要求任务状态 | 动作 | 数据库变更 |
|---|---|---|---|
| A 类退避探测中（`monitor_scan.retry_at` 存在，或非 C 类 `halted`） | `running` | `probe`（立即重检） | 清空该目标与同组 `retry_at` / 内存组暂停，下个 10s tick 立即探活 |
| C 类 `halted`（`CURSOR_STALE` / `CURSOR_UNSUPPORTED` / `PROXY_BACKLOG_TOO_LARGE` / `CONTENT_UNAVAILABLE`） | `running` 或 `stopped` | `rebaseline`（原地重建基线） | 校验设备在线 + 执行 `_baseline_read` + 核对 `self_user_id == wecom_account_id` + `_lock_start` 归属唯一性检查 → 刷新 `wb1_cursor`/`source_generation`/`processed_position`/`latest_seen_msg_id`，清 `halted_reason`/`monitor_scan`，置 `status='active'` |
| 历史 `zero_send_retry_exhausted`（兼容既有逻辑） | `stopped` | 沿用现有逻辑 | 保持不变 |

同时扩展 `_public_target` 输出加性字段：
```json
{
  "monitor_retry": {
    "reason": "VERSION_UNSUPPORTED",
    "next_retry_at": "2026-12-03T03:40:00+00:00",
    "attempt": 2,
    "scope": "group"
  },
  "recovery_mode": "probe" | "rebaseline" | null
}
```
- `recovery_mode='probe'`：前端展示【立即检测】；
- `recovery_mode='rebaseline'`：前端展示【从最新消息恢复】；
- `recovery_mode=null`：正常监控中或已移除，不展示恢复按钮。

### 3.4 前端详情页展示（`WecomProxyTasks.vue`）

- **A 类退避探测中**：徽标展示 `等待自动恢复`（warning），下方显示中文错误说明 + `下次自动检测 <本地时间>` + **【立即检测】**按钮；
- **C 类游标失效**：徽标展示 `原游标失效`（warning），下方显示中文原因说明 + **【从最新消息恢复】**按钮（带二次确认提示“将从当前最新消息继续监控，跳过失效前的旧积压”）；
- **B 类停机任务**：任务详情顶部展示停机原因（如余额不足/智能体无权），充值/赋权后直接点【启动】续跑。

---

## 4. 安全边界与不变量

1. **不改变发送核定与防重发契约**：本方案只改造“读取失败/权限拒单后的停住与恢复”，**不修改** `proxy_send_recovery.py` 与 `proxy_settlement.py` 的发送证据核定与 `reconcile_hold` 结案规则（避免耦合回归）。
2. **不放宽账号与源库校验**：A 类自动恢复必须通过 `self_user_id == wecom_account_id` 且 `source_generation == target.source_generation` 校验；换号继续按 `IDENTITY_UNCONFIRMED` 跳过，换库自动转入 C 类 `CURSOR_STALE`。
3. **不破坏同会话唯一归属**：历史 `halted` 目标自动恢复或 `rebaseline` 恢复均在 `_lock_start` advisory lock 事务内校验 `_running_session_owners`，绝不抢占其他运行中任务的会话。
4. **不压垮客户端**：组级环境故障严格单探针 + 有上限退避（5~10 分钟），并发上限仍受 `MONITOR_MAX_IN_FLIGHT = 4` 约束。
5. **向后兼容**：不改数据库表结构，不改 Runtime/CLI 工具 schema，旧版客户端直接生效。

---

## 5. 待确认的两项产品细节（开发前敲定）

1. **A 类暂停探测期间的 `status` 展示口径**：
   - **方案 A（推荐）**：新触发的 A 类环境错保持 `status='active'`，通过 `monitor_retry` 在详情页呈现 `等待自动恢复`；历史已落 `status='halted'` 的 A 类目标在首次探活成功后自动翻回 `active`。优点是与 `13deea877` 行为完全一致，不影响现有运行中目标统计。
   - **方案 B**：超过阈值（如连续退避 3 次后）写 `status='halted'`，但仍保留在低频探活队列中，恢复后翻回 `active`。
2. **余额不足（`CREDIT_BLOCKED`）恢复方式**：
   - **方案 A（推荐）**：停任务 + 批次保留在 `waiting` + 会话保持 `active`，用户充值后手动点【启动】立即续跑原批次（费用行为完全可控，不意外自动扣费）。
   - **方案 B**：不停任务，改为每 5 分钟纯 DB 检查租户余额 > 0 后自动恢复派发。
