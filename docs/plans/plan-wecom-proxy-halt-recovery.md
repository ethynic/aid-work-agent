# 开发计划：企业微信自动聊天停住（Halt）全量自动检测与恢复

对应设计：[wecom-proxy-halt-recovery-design.md](../design/wecom/wecom-proxy-halt-recovery-design.md)

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 服务端全量调度保活、统一退避探活、权限/余额自动检测续跑与原地恢复 API | ✅ 完成（2026-12-03） | 隔离 PostgreSQL 独测 1885 通过，启动/API 冒烟与主控 CR 通过 |
| Phase 2 | 前端异常告知指引、下次检测时间与【立即检测】/【从最新消息恢复】按钮 | ✅ 完成（2026-12-03） | 40 个独测通过，Web 构建及 1280px/390px 浏览器操作检查通过 |
| Phase 3 | 隔离 PostgreSQL 全链路回归、CR 与真机验收 | 🔧 进行中 | 后端回归、启动和主控 CR 已验证，WeCom 1.3.12 真机待验 |
| Phase 3 阻断修复 | 保护停启与读取用途切换后的原游标 | ✅ 完成（2026-12-03） | 独测 1891 项通过，定向 13 项、启动冒烟与主控 CR 通过 |

---

## 1. Phase 1：服务端核心改造

**风险分级**：高（涉及调度保活、监控退避状态机、派发余额/权限自动恢复、归属锁与基线重建），按完整三智能体流程执行（开发 → 独立测试 → 独立 CodeReview）。

### 1.1 改动范围

1. **[`src/wecom_conversation/proxy_tasks.py`](../../src/wecom_conversation/proxy_tasks.py)**
   - 将 `MONITOR_TARGET_CONDITION` 改为全量保活：`s.status IN ('active', 'halted')`（不再用白名单将故障目标踢出调度器）。
   - 定义 `REBASELINE_RECOVERY_REASONS = ('CURSOR_STALE', 'CURSOR_UNSUPPORTED', 'PROXY_BACKLOG_TOO_LARGE', 'CONTENT_UNAVAILABLE')`（仅用于决定前端是否额外展示【从最新消息恢复】按钮及自动探测失败提示，**不退出自动检测**）。
   - `_start_targets` 放开所有 `active`/`halted` 目标；`complete_start` 验证通过后清空同设备同账号残留的组级退避与本任务目标的 `retry_at`。
   - 扩展 `_public_target` 与列表聚合投影：输出 `monitor_retry`（`reason`、`category`、`next_retry_at`、`attempt`、`scope`）与 `recovery_actions`（`['probe']` 或 `['probe', 'rebaseline']`），列表页可直接展示故障原因摘要。
   - 扩展 `request_target_recovery`：支持 `mode='probe'`（清退避立即复检，保持自动检测运转）与 `mode='rebaseline'`（`_lock_start` 归属核对后原地刷新基线并翻回 `active`），兼容历史 `zero_send_retry_exhausted`。
2. **[`src/scheduler/manager.py`](../../src/scheduler/manager.py)**
   - `_load_wecom_proxy_groups()` 移除 `MONITOR_RECOVERY_REASONS` 参数，改为与 `MONITOR_TARGET_CONDITION` 一致的全量保活 SQL，确保任何 `running` 任务只要还有非 `removed` 目标就持续驻留调度。
3. **[`src/wecom_conversation/proxy_monitor.py`](../../src/wecom_conversation/proxy_monitor.py)**
   - **统一 `halted` 状态机**：30s 短波动首次容忍 1 次不闪红，复检仍失败或命中其余故障时统一落 `status='halted'` + `halted_reason=<code>` + 持久化 `monitor_scan`（`purpose`、`retry_at`、`retry_reason`、`retry_attempt`、`group_pause`、`device_fingerprint`）；每次嗅探若错误码变化则实时刷新 `halted_reason`。
   - 退避策略：短波动（`WECOM_NOT_FOUND`/`NOT_LOGGED_IN`/`SNAPSHOT_UNSTABLE`/`VERSION_PROBE_TIMEOUT`）30s；`KEY_SCAN_FAILED` 600s；其余端侧/游标错按 `60s → 120s → 240s → 300s` 封顶低频探活。
   - **事件提前唤醒**：`_run_group` 比对设备 `(runtime_version, wecom manifest_digest)` 与 `monitor_scan.device_fingerprint`（升级插件/重启客户端后立即跳过剩余退避）及设备离线恢复在线状态；同组其他读取、`doctor` 或 `complete_start` 成功后清零同组退避。
   - 进程启动/切换时从 DB 恢复同组 `group_pause` 状态；客户端级故障严格组内单探针，会话级故障按会话独立退避。
   - 嗅探成功并校验账号与 `source_generation` 一致后，同事务将 `halted → active`、清 `halted_reason` 与退避，并当场消费本轮新消息或推进游标。
   - `_read_purpose_in_tx` 兼容历史 `failed(submit_rejected:*)` 恢复后不再死锁读取。
   - 提供 `clear_retry_backoff(key, target_id=None)` 供【立即检测】、`doctor` 成功回执与 `complete_start` 同步清理退避。
4. **[`src/wecom_conversation/proxy_dispatcher.py`](../../src/wecom_conversation/proxy_dispatcher.py)**
   - 改造 `_fail_deterministic` 对权限/余额类拒单（`_PERMISSION_REJECT_CODES` 及 `_agent_allowed` 失败）：
     - **不再永久停任务、不退出调度**；
     - 将批次退回 `waiting` 并保留 `cli_error = 'submit_rejected:<code>'`，会话落统一 `status='halted'` + `halted_reason='submit_rejected:<code>'` + 任务/目标级纯 DB 退避（`60s → 120s → 240s → 300s` 封顶）；
     - 派发循环到期后执行纯 DB 预检（余额 `tenants.credit_balance > 0`、`_agent_allowed`、租户/用户状态）：未满足继续顺延下次检测；满足后同事务将 `halted → active`、清退避并将该 `waiting` 批复排为 `pending` 自动续发。
   - 其他确定性 4xx 拒绝不再导致永久退出调度，保留诊断与低频复检入口。
5. **[`src/wecom_conversation/proxy_api.py`](../../src/wecom_conversation/proxy_api.py)**
   - 扩展 `POST /{task_id}/targets/{target_id}/recover` 支持可选 `{ "mode": "probe" | "rebaseline" }`：`probe` 清退避立即触发下轮探测；`rebaseline` 执行 `_baseline_read` 后原地更新游标与水位。

### 1.2 Phase 1 验收用例（隔离 PostgreSQL）

- **全量保活、统一状态机与端侧自动自愈**：
  - `KEY_SCAN_FAILED`（600s）、`VERSION_UNSUPPORTED`（60→120→240→300s）、`LOCALDB_UNAVAILABLE`、`TARGET_NOT_FOUND` 及任意未知读错误码均落统一 `halted` 并保持在调度器内持续低频探测；
  - 嗅探仍失败但错误码变化（如 `WECOM_NOT_FOUND` → `NOT_LOGGED_IN`）时，实时刷新 `halted_reason`；
  - 客户端级故障全组只派 1 个探针；会话级故障不影响同设备其他会话；
  - 端侧问题排除后下轮自动 `halted → active` 并在同一次读取中无损补读积压消息；
  - **事件提前唤醒**：模拟设备心跳中 `runtime_version` / `wecom` 插件摘要变更、设备从离线恢复在线、或同组 `doctor`/重启成功，验证无需等待剩余 5–10 分钟即在下一 tick 立刻复检；
  - 清空内存模拟调度进程重启，DB 持久化退避仍生效。
- **余额/权限纯 DB 自动探测与续跑**：
  - 模拟 `CREDIT_BLOCKED` / `AGENT_NOT_ALLOWED`：任务保持 `running`、会话不永久停死、原批次落 `waiting` 并展示暂停原因与下次检测时间；
  - 余额仍为 0 时仅走纯 DB 检查、不产生客户端调用和 LLM 调用；
  - 恢复余额/权限后，无需手动重启，下一探测周期自动将原批次复排为 `pending` 并成功派发。
- **游标物理失效持续探测 + 原地恢复**：
  - `CURSOR_STALE` / `CURSOR_UNSUPPORTED` / `PROXY_BACKLOG_TOO_LARGE` / `CONTENT_UNAVAILABLE` 仍保留低频探测（旧库切回或积压缓解时可自动恢复）；
  - 调用 `POST /targets/{id}/recover`（`mode='rebaseline'`）原地重读基线恢复 `active`，保留任务与历史记录；会话被其他任务占用时拒绝并返回 `PROXY_SESSION_OWNED`。
- **立即检测与历史兼容**：
  - 任意退避态调用 `mode='probe'` 或停止再启动（`complete_start`），立即清除退避并在下一 tick 探活；
  - 运行中任务的历史 `halted` 目标升级后自动进入检测，覆盖 `KEY_SCAN_FAILED`、`VERSION_UNSUPPORTED`、`LOCALDB_UNAVAILABLE` 和 `submit_rejected:CREDIT_BLOCKED`。
  - 历史 `stopped` 任务在调度轮中保持停止。用户点击一次【启动】后进入检测，恢复条件满足时同一批次 ID 自动续跑并使用原冻结输入。

---

## 2. Phase 2：前端异常告知与操作交互

### 2.1 改动范围

1. **[`frontend/web/api/wecomProxy.ts`](../../frontend/web/api/wecomProxy.ts)**：补充 `monitor_retry`、`recovery_actions` 类型及 `recoverProxyTarget(taskId, targetId, mode?)`。
2. **[`frontend/web/components/wecomConversation/WecomProxyTasks.vue`](../../frontend/web/components/wecomConversation/WecomProxyTasks.vue)**：
   - 任务列表状态列增加“异常等待自动恢复”徽标与主原因摘要；
   - 任务详情会话列展示中文原因、明确用户处理指引（告知用户去客户端或后台怎么修）、`下次自动检测 <本地时间>`；
   - 展示可选【立即检测】按钮；对游标物理失效目标额外展示【从最新消息恢复】按钮（带二次确认）；
   - 复用既有 `BaseBadge` / `BaseButton` 与语义 token。
3. **[`frontend/web/i18n/locales/zh-CN/wecom.ts`](../../frontend/web/i18n/locales/zh-CN/wecom.ts)** & **[`en/wecom.ts`](../../frontend/web/i18n/locales/en/wecom.ts)**：补齐全部错误码的用户可读原因与处理指引文案。

### 2.2 Phase 2 验收

- 容器内执行 `npm run build`、`WecomProxyTasks.workbench.test.ts` 与 i18n 单测；
- 检查桌面端（1280px）与窄屏（390px）展示，确保长指引文案自然换行、按钮不挤压溢出。

---

## 3. Phase 3：全量回归、独立 CR 与联测

- 隔离 PostgreSQL 跑通 `tests/unit/wecom_conversation/`、`tests/unit/scheduler/`、`tests/unit/local_tools/` 关联回归；
- 核验语法、模块导入与应用 `/health`；
- 独立 CodeReview 核对全量保活调度、退避状态机、余额/权限纯 DB 探测、归属互斥锁与历史数据兼容；
- **零客户端升级依赖**：不改 `clients/wecom-cli/` 与 `clients/agent-tool-runtime/`，直接配合已发布的 WeCom `1.3.12` 验收。

### 3.1 停启后跳过未读消息的合并阻断修复

自动建基线以是否已保存 `wb1_cursor` 为边界。已有游标的目标从原位置补读，包括 `TIMEOUT`、`EXECUTION_UNKNOWN` 和旧版停住的目标。保持现有退避和手动恢复入口。

- 两种缺回执错误分别验证用户停启后原游标与已处理水位保持，下一轮从原游标形成未读消息批次。
- 验证读取用途变更清空 `monitor_scan` 后，下一次监控仍读原游标。
- 验证原游标物理失效时持续保留原位置，用户确认【从最新消息恢复】后才换到新基线，未决发送与归属保护继续生效。
