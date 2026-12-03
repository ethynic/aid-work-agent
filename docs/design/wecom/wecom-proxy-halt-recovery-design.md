# 企业微信自动聊天停住（Halt）全量自动检测与恢复设计

- **日期**：2026-12-03
- **代码基线**：`master @ a3aea4e99` / `codex/wecom-text-input-init @ 13deea877`
- **关联文档**：[企业微信代理任务设计 §9.3](wecom-conversation-operations-design.md#93-监控与激活)、[跨模块契约](wecom-proxy-task-contract.md)、[实施计划](../../plans/plan-wecom-proxy-halt-recovery.md)

---

## 1. 背景与核心原则

### 1.1 问题现状

当前 `master`（已含 P19 `13deea877` 对 `WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`SNAPSHOT_UNSTABLE`、`VERSION_PROBE_TIMEOUT` 的 30 秒退避恢复）仍存在多类单次故障即永久 `halted` 且退出调度的路径：

| 类别 | `halted_reason` | 写入入口 | 现实触发场景 | 当前卡死原因 |
|---|---|---|---|---|
| **客户端/企微环境类** | `KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`（无 `VERSION_PROBE_TIMEOUT`）、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`、`TARGET_NOT_FOUND` | `proxy_monitor.py:_finish_read_failure` | 企微自动升级未适配、重启后扫键失败/10 分钟负缓存、企微启停瞬间库文件或子进程异常、会话尚未同步进本地库 | 不在 `MONITOR_RECOVERY_REASONS` 白名单 → 单次命中即 `halted` → 调度器注销该组 → 本地修好后服务端不再探测，停启也被 `_start_targets` 排除 |
| **余额/权限提交拒绝类** | `submit_rejected:CREDIT_BLOCKED`、`submit_rejected:AGENT_NOT_ALLOWED`、`submit_rejected:PROFILE_FORBIDDEN`、`submit_rejected:TENANT_*`、`submit_rejected:USER_UNAUTHORIZED`、其他 4xx | `proxy_dispatcher.py:_fail_deterministic` | 租户积分不足、套餐到期或智能体权限被收回 | `_fail_deterministic` 同时停任务、落阻塞读取的 `failed(submit_rejected:*)` 并把会话标 `halted`；充值或赋权后重启也报 `PROXY_NO_TARGETS`，只能重建任务 |
| **源库/游标变更类** | `CURSOR_STALE`、`CURSOR_UNSUPPORTED`、`PROXY_BACKLOG_TOO_LARGE`、`CONTENT_UNAVAILABLE` | `proxy_monitor.py:_resume_target_baseline` / `_process_target` / `_persist_read_result` | 重装企微或清理记录换库（`source_generation` 变更）、游标锚点丢失、积压超 20 页、单条消息超 15KB | 永久 `halted` 且退出调度；`POST /targets/{id}/recover` 写死仅认 `zero_send_retry_exhausted`，无原地恢复途径 |

### 1.2 核心设计原则（已确认）

1. **全量持续自动检测，永不退出调度**：只要任务处于运行态（非用户主动停止/删除），**无论发生何种异常，都保持定时低频自动检测**——问题排除能恢复就自动恢复；仍未排除就继续保持暂停等待下一次检测，绝不因故障把任务或会话永久踢出调度。
2. **前端清晰告知用户去处理**：发生暂停/故障时，在任务列表与详情页用明确的人话告知**“具体出了什么问题 + 应该去哪里怎么处理 + 处理完成后会自动恢复（附下次自动检测时间）”**。
3. **处理完自动恢复，可选提供“立即恢复/立即检测”按钮**：用户修好端侧问题或完成充值/赋权后，不点按钮也会在下一轮自动检测时自愈；同时保留**【立即检测】**（以及换库场景下的**【从最新消息恢复】**）按钮供希望立刻生效的用户使用，自动检测机制始终持续运转。
4. **原地续跑、无需重建任务、不要求升级客户端**：完整保留原任务、指令、智能体、已处理水位与历史批次；纯服务端 + Web 后台改造，直接兼容已交付的 Runtime 与 `wecom-cli`（1.3.12 及旧版）。

---

## 2. 全量故障分类与自动检测恢复策略

不再使用脆弱的正向白名单（`MONITOR_RECOVERY_REASONS`）筛选可恢复目标，所有非 `removed` 目标均纳入自动检测，按**故障根因与探测方式**分 3 类执行对应探测和前端指引：

### 2.1 客户端/企微环境类（原游标自动探测并无损恢复）

- **覆盖范围**：全部监控读取错误（除 2.3 中游标物理失效外），包含短抖动与需端侧人工处理的故障：
  - **短波动（固定 30s 退避）**：`WECOM_NOT_FOUND`（企微未启动）、`NOT_LOGGED_IN`（企微未登录）、`SNAPSHOT_UNSTABLE`（本地库快照写入冲突）、`VERSION_PROBE_TIMEOUT`（进程版本探测超时）。
  - **密钥扫键失败（对齐本地 10 分钟负缓存，600s 退避）**：`KEY_SCAN_FAILED`。
  - **其余端侧/环境故障（指数退避 60s → 120s → 240s → 300s 封顶）**：`VERSION_UNSUPPORTED`（企微版本暂不支持）、`LOCALDB_UNAVAILABLE`（本地库/Python 环境不可用）、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`、`TARGET_NOT_FOUND`（本地库暂未同步到该会话），以及未来新增的任何未知监控读取错误码。
- **协调粒度（避免打爆客户端）**：
  - **设备+账号组级单探针**：`WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`——同设备同账号到期仅派 1 个探针读，探测成功且验明原账号与源代次后，全组立刻恢复正常调度；失败则按退避顺延，继续等待下轮探测。
  - **单会话级独立退避**：`SNAPSHOT_UNSTABLE`、`VERSION_PROBE_TIMEOUT`、`TARGET_NOT_FOUND`、`PROXY_READ_INVALID`、`PROXY_CURSOR_MISSING`——仅推迟当前会话，同设备其他会话照常监控。
- **恢复动作**：探测读取成功且校验 `self_user_id == wecom_account_id`、`source_generation == target.source_generation` 一致 → 清除退避与 `halted_reason`，翻回 `active`，从最后成功的 `wb1_cursor` 无损补读。

### 2.2 服务端余额/权限类（纯 DB 低频自动探测，恢复后自动续跑）

- **覆盖范围**：派发 Runner 阶段的余额与权限拒单：`CREDIT_BLOCKED`、`AGENT_NOT_ALLOWED`、`PROFILE_FORBIDDEN`、`TENANT_FORBIDDEN`、`TENANT_UNAVAILABLE`、`TENANT_EXPIRED`、`USER_UNAUTHORIZED`。
- **停机与保活机制**：
  - **不再把任务永久停为 `stopped`，也不再让会话退出调度！**
  - 发生上述拒绝时：
    1. 批次退回 `waiting`（不落成阻断读取的 `failed`），保留冻结的 `input_snapshot` 与 `cli_error = 'submit_rejected:<code>'`；
    2. 任务保持 `status = 'running'`（不置 `stop_requested`），会话走统一暂停态：`status = 'halted'`、`halted_reason = 'submit_rejected:<code>'`、`monitor_scan` 写入退避时刻；
    3. 派发器与监控按**任务级纯 DB 退避（60s → 120s → 240s → 300s 封顶）**低频自动检查恢复条件（**纯 DB 查询，不调用客户端 CLI、不调用 LLM、零费用开销**）：
       - `CREDIT_BLOCKED`：检查 `tenants.credit_balance > 0`；
       - `AGENT_NOT_ALLOWED` / `PROFILE_FORBIDDEN`：复核 `_agent_allowed(user, task['agent_id'])`；
       - `TENANT_*` / `USER_UNAUTHORIZED`：复核租户与用户状态有效。
    4. 一旦检测到余额恢复或权限恢复，**同事务将 `halted → active`、清 `halted_reason` 与退避标记，并将原 `waiting` 批次复排为 `pending` 继续发送**，全程无需人工点启动、不丢任何一条待回复消息。
  - **历史兼容（2026-12-03 确认）**：任务仍为 `running` 时，历史 `halted` 会话升级后自动进入检测。历史 `stopped` 任务继续保持停止。两类停止在旧库使用相同的状态字段，用户需点击一次【启动】恢复运行意图。原任务重新进入调度后，从已有游标和冻结输入续跑原批次。已受理的历史批次核对已绑定的同一 Runner 后接续原执行或原核定。已受理 Runner 在企微工具调用前遭遇撤权时，仍拒绝权限外调用并沿原流程停止和核定发送，恢复权限后可由用户重新启动。

### 2.3 原游标物理失效类（持续低频探测 + 原地重建基线入口）

- **覆盖范围**：`CURSOR_STALE`、`CURSOR_UNSUPPORTED`（换库/重装企微导致 `source_generation` 或锚点变更）、`PROXY_BACKLOG_TOO_LARGE`（基线积压超 20 页）、`CONTENT_UNAVAILABLE`（单条消息超 15KB 预算）。
- **持续自动检测 + 明确兜底**：
  - **同样保留在调度器内低频自动探测（300s 封顶）**：
    - 若是临时切库/切目录后又切回原库（`source_generation` 恢复一致），或积压恢复到 20 页内，或插件升级突破单条消息预算，**自动探测成功后立即无损恢复**；
    - 若原游标确实因永久重装企微/清理聊天记录而物理不可恢复，自动检测持续保持暂停（绝不静默跳过未读历史消息），同时前端给出明确提示并开放 **【从最新消息恢复】** 按钮——用户确认后在**原任务原会话原地重跑 `_baseline_read`** 刷新游标与水位，无需删除会话或重建任务。

---

## 3. 核心实现机制

### 3.1 调度器全量保活与统一 `halted` 状态机

- **单一状态流转（新故障与历史 `halted` 走同一路径）**：
  - 不维护“表面 `active` 实际在退避”与“历史 `halted` 等待恢复”两套平行逻辑：
    - 30s 短波动（`WECOM_NOT_FOUND`、`NOT_LOGGED_IN`、`SNAPSHOT_UNSTABLE`、`VERSION_PROBE_TIMEOUT`）首次触发可容忍 1 次保持 `active`（避免瞬抖闪红）；若下一轮复检仍失败，或直接命中非短波动故障（`KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE`、余额/权限拒单、游标失效等），统一落 **`status = 'halted'` + `halted_reason = <最新错误码>` + `monitor_scan.retry_at = <下次检测时间>`**。
    - `halted` 语义从“永久死刑”收敛为**“暂停中，后台按退避持续自动检测，排障后自动恢复”**。
    - 每次嗅探若**仍失败但错误码变化**（例如用户启动企微但尚未扫码，从 `WECOM_NOT_FOUND` 变为 `NOT_LOGGED_IN`），实时覆写 `halted_reason`、`halted_at` 与 `monitor_scan.retry_reason`，让前端立即展示下一步处理指引。
    - 嗅探成功（真实业务读取验明账号/源代次/归属，或纯 DB 余额/权限复核通过）后，**同事务将 `halted → active`、清 `halted_reason` 与退避标记，并当场消费本轮新消息或复排原 `waiting` 批次**（零多余探测 RPC，消除探活与干活之间的竞态窗口）。
    - 已保存 `wb1_cursor` 的目标在停启、读取用途切换或清除退避后，从原游标继续读取。`TIMEOUT`、`EXECUTION_UNKNOWN` 和历史 `purpose=baseline` 记录沿用此规则。自动建基线只用于没有已保存游标的目标，用户确认【从最新消息恢复】后才可替换已失效的游标。
- **调度器全量保活（取消“白名单退组”）**：
  - **`src/wecom_conversation/proxy_tasks.py`**：
    - `MONITOR_TARGET_CONDITION` 简化为：
      ```sql
      s.status IN ('active', 'halted')
      ```
      只要任务为 `running` 且会话未被用户移除（`status <> 'removed'`），**永久保留在调度组中**，彻底消除任何错误码漏写进白名单就静默失联的根因。
    - `_start_targets` 同步包含所有 `status IN ('active', 'halted')` 的目标，用户停止再启动任务时绝不会再因某会话曾暂停而报 `PROXY_NO_TARGETS`。
  - **`src/scheduler/manager.py`**：
    - `_load_wecom_proxy_groups()` 移除 `MONITOR_RECOVERY_REASONS` 参数过滤，与 `proxy_monitor._load_work_items()` 保持同一口径。

### 3.2 统一持久化退避状态与事件提前唤醒（复用 `monitor_scan` JSONB，无 DDL 变更）

所有等待自动检测的会话（包括历史 `halted` 目标）统一在 `bs_wecom_proxy_task_sessions.monitor_scan` 保存退避状态：

```json
{
  "purpose": "inbound",
  "retry_at": 1764733200.0,
  "retry_reason": "VERSION_UNSUPPORTED",
  "retry_attempt": 2,
  "group_pause": true,
  "device_fingerprint": "<runtime_version>:<wecom_manifest_digest>"
}
```

- **退避时长规则**：
  - `WECOM_NOT_FOUND` / `NOT_LOGGED_IN` / `SNAPSHOT_UNSTABLE` / `VERSION_PROBE_TIMEOUT` → `30s`
  - `KEY_SCAN_FAILED` → `600s`（对齐 `wecom-cli` 本地 10 分钟 `scan_failure` 负缓存）
  - 其他客户端/权限/游标类错误 → `min(300, 60 * (2 ** min(attempt, 3)))`（`60s → 120s → 240s → 300s` 封顶）
- **跨进程重启保持**：
  - 调度进程重启或 Redis 锁切换时，`_run_targets` 从同组目标的 `monitor_scan` 读取 `group_pause=true` 的最大 `retry_at` 重建组级协调状态，避免重启瞬间并发打爆客户端；
  - 探活成功时同事务清理同组所有目标的 `retry_at` / `retry_reason` / `retry_attempt` / `group_pause` / `device_fingerprint` 并释放内存组暂停。
- **权限/余额类纯 DB 探测**：
  - 在 `proxy_dispatcher.py` 中维护任务级/目标级退避检查：当任务存在 `waiting` 批且 `cli_error LIKE 'submit_rejected:%'`，到期后先做纯 DB 余额/权限核对；未恢复则递增 `retry_attempt` 顺延下一次检测时间；一旦恢复则清空退避、翻回 `active` 并放行 `_requeue_waiting` 将原批次重新派发。
- **事件提前唤醒（修好后几秒内恢复，不等 5–10 分钟）**：
  满足以下任一信号即自动清零对应退避（跳过剩余 `retry_at` 等待，下个 10s tick 立刻复检）：
  1. **设备心跳版本/能力变化或离线重连**：`proxy_monitor._run_group` 每轮核对 `local_tool_devices` 的 `(runtime_version, wecom manifest_digest)` 与 `monitor_scan.device_fingerprint`；若用户刚升级完 `wecom-cli` / Runtime（指纹变化）或设备刚从 `DEVICE_OFFLINE` 恢复在线，立即跳过剩余退避触发一次探活（不侵入 `local_tools/repository.py`）。
  2. **同设备同账号其他入口成功回执**：同 `(tenant_id, user_id, device_id, wecom_account_id)` 在任务重启（`complete_start` 通过 `_identity_probe` / `_baseline_read`）、其他会话读取成功或 `wecom_config_doctor` 成功返回时，自动清零同组退避标记与内存 `_account_read_pauses[key]`。
  3. **用户点击前端【立即检测】**：调用 `recover(mode='probe')` 立刻清零目标与同组退避（不影响后续继续自动检测）。

### 3.3 统一原地恢复接口与详情投影

1. **目标详情投影（`_public_target` 加性字段）**：
   ```json
   {
     "monitor_retry": {
       "reason": "VERSION_UNSUPPORTED",
       "category": "client_env | permission | cursor_invalid",
       "next_retry_at": "2026-12-03T03:40:00+00:00",
       "attempt": 2,
       "scope": "group | session | task"
     },
     "recovery_actions": ["probe"]
   }
   ```
   - `recovery_actions`：
     - 处于自动检测等待中（任意故障类）均含 `"probe"`（立即检测一次）；
     - 属于原游标物理失效类（`CURSOR_STALE`、`CURSOR_UNSUPPORTED`、`PROXY_BACKLOG_TOO_LARGE`、`CONTENT_UNAVAILABLE`）额外含 `"rebaseline"`（从当前最新消息重建基线）。
2. **原地恢复 API（复用 `POST /api/wecom-proxy-tasks/{task_id}/targets/{target_id}/recover`）**：
   - 请求体可选 `{ "mode": "probe" | "rebaseline" }`（缺省按目标状态推断，向后兼容旧 `zero_send_retry_exhausted`）：
     - `mode = "probe"`（运行中可用）：清空目标与同组退避时刻和内存暂停，**下个 10s tick 立即执行一次探测**（不影响后续继续自动检测）；
     - `mode = "rebaseline"`（运行中或已停止均可用）：校验设备在线 → 执行 `_baseline_read` → 核对 `self_user_id == wecom_account_id` → `_lock_start` 校验同账号归属唯一 → 原地更新 `wb1_cursor`/`source_generation`/`processed_position`/`latest_seen_msg_id` 并置 `status='active'`、清空 `halted_reason` 与 `monitor_scan`。

---

## 4. 前端用户告知与操作设计（`WecomProxyTasks.vue`）

核心要求：**让用户一眼看懂问题在哪、该去哪里处理、修好后会自动恢复**。

### 4.1 问题告知文案与处理指引（中英文 i18n）

| 错误码 | 前端展示原因 | 处理指引（告知用户） | 恢复说明 |
|---|---|---|---|
| `WECOM_NOT_FOUND` | 客户端未运行企业微信 | 请在绑定电脑上启动企业微信 | 启动并登录后将自动恢复 |
| `NOT_LOGGED_IN` | 企业微信未登录 | 请在绑定电脑上登录原企业微信账号 | 登录后将自动恢复 |
| `VERSION_UNSUPPORTED` | 当前企业微信版本暂不支持 | 请升级企微插件或调整客户端版本后运行 `doctor` | 处理完成后将自动恢复 |
| `KEY_SCAN_FAILED` | 无法解锁本地聊天库 | 请重启企业微信或在客户端运行 `doctor --localdb` | 处理完成后将自动恢复 |
| `LOCALDB_UNAVAILABLE` | 本地聊天库暂不可用 | 请检查客户端企业微信与本地运行环境 | 恢复正常后将自动继续 |
| `SNAPSHOT_UNSTABLE` / `VERSION_PROBE_TIMEOUT` | 本地库读取临时波动 | 无需操作，系统正在自动重试 | 波动结束后自动恢复 |
| `TARGET_NOT_FOUND` | 本地库暂未同步到该会话 | 请在客户端打开该会话触发消息同步 | 同步完成后自动恢复 |
| `submit_rejected:CREDIT_BLOCKED` | 租户积分余额不足 | 请充值积分 | 充值后将自动恢复并续发待处理消息 |
| `submit_rejected:AGENT_NOT_ALLOWED` / `PROFILE_FORBIDDEN` | 所选智能体暂无权限 | 请恢复当前用户对该智能体的使用权限 | 恢复权限后将自动继续 |
| `CURSOR_STALE` / `CURSOR_UNSUPPORTED` | 本地聊天库已变更，原游标失效 | 若已重装企微或清理记录，可点击【从最新消息恢复】原地接管 | 切回原库将自动恢复，或手动从最新位置恢复 |
| `PROXY_BACKLOG_TOO_LARGE` / `CONTENT_UNAVAILABLE` | 积压消息过多或单条消息超大 | 可点击【从最新消息恢复】跳过异常旧消息继续监控 | 后台持续检测，也可手动从最新位置恢复 |

### 4.2 页面展示位置

- **任务列表页**：当运行中任务存在任意暂停自动检测中的会话（含余额/权限等待），在状态列显示 warning 徽标（`异常等待自动恢复`）及主原因摘要，不用点进详情也能第一时间发现问题；
- **任务详情页**：
  - 会话状态列清晰展示：`等待自动恢复` 徽标 + 中文原因 + 处理指引 + `下次自动检测 <本地时间>`；
  - 右侧提供可选按钮：**【立即检测】**（所有暂停态均可用）；游标物理失效时额外展示 **【从最新消息恢复】**（带二次确认）。

---

## 5. 安全边界与不变量

1. **不触碰发送核定与防重发契约**：本次改造不修改 `proxy_send_recovery.py` 与 `proxy_settlement.py` 的发送核定和 `reconcile_hold` 规则，避免引入发送侧回归。
2. **严格身份与源代次防线**：自动检测恢复必须校验 `self_user_id == wecom_account_id` 和 `source_generation == target.source_generation`，绝不串号、绝不因换库静默吞消息。
3. **归属互斥与零资源风暴**：恢复翻回 `active` 或 `rebaseline` 均在 `_lock_start` advisory lock 事务内校验 `_running_session_owners`；客户端级错误严格单探针 + 封顶退避（5~10 分钟），余额/权限错误走纯 DB 核对（零客户端和 LLM 开销）。
4. **向后兼容**：数据库 schema 与 Runtime/CLI 协议沿用既有版本。运行中的历史 `halted` 目标升级后直接进入自动检测，历史 `stopped` 任务等用户启动后再纳入调度。
