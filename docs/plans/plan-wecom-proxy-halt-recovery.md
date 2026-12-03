# 开发计划：企业微信自动聊天停住（Halt）自愈与原地恢复

对应设计：[wecom-proxy-halt-recovery-design.md](../design/wecom/wecom-proxy-halt-recovery-design.md)

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 服务端黑名单调度、统一退避探活、权限停机修正与原地恢复 API | 📋 待开发 | 方案设计已完成，待确认 2 项产品细节后开工 |
| Phase 2 | 前端退避倒计时、【立即检测】与【从最新消息恢复】交互 | 📋 待开发 | 依赖 Phase 1 API 投影字段 |
| Phase 3 | 隔离 PostgreSQL 全链路回归、CR 与真机验收 | 📋 待开发 | 覆盖 A/B/C 三类故障及历史 halted 升级兼容 |

---

## 1. Phase 1：服务端核心改造（纯服务端，高收益）

**风险分级**：高（涉及调度注册、监控状态流转、任务启动与权限停机），按完整三智能体流程执行（开发 → 独立测试 → 独立 CodeReview）。

### 1.1 改动范围

1. **[`src/wecom_conversation/proxy_tasks.py`](../../src/wecom_conversation/proxy_tasks.py)**
   - 定义 `MANUAL_REBASELINE_REASONS = ('CURSOR_STALE', 'CURSOR_UNSUPPORTED', 'PROXY_BACKLOG_TOO_LARGE', 'CONTENT_UNAVAILABLE')`。
   - 将 `MONITOR_TARGET_CONDITION` 改为排除 `MANUAL_REBASELINE_REASONS` 的黑名单条件；同步更新 `_start_targets`、`monitor_target_resumes_cursor` 与 `_public_target`（加性输出 `monitor_retry` 与 `recovery_mode`）。
   - `complete_start` 在验证设备与账号通过后，清理同 `(tenant_id, user_id, device_id, wecom_account_id)` 下残留的组级退避标记及本任务目标的 `retry_at`。
   - 扩展 `request_target_recovery`（或拆分为 `clear_target_backoff` + `rebaseline_target_in_tx`）：支持 A 类立即清退避复检、C 类在 `_lock_start` 归属校验下原地刷新基线并恢复 `active`，保留旧 `zero_send_retry_exhausted` 兼容。
2. **[`src/scheduler/manager.py`](../../src/scheduler/manager.py)**
   - `_load_wecom_proxy_groups()` 同步使用新的 `MONITOR_TARGET_CONDITION` 参数（`MANUAL_REBASELINE_REASONS`），确保 A 类故障与历史非 C 类 `halted` 目标不会被注销。
3. **[`src/wecom_conversation/proxy_monitor.py`](../../src/wecom_conversation/proxy_monitor.py)**
   - 统一退避函数：短波动（`WECOM_NOT_FOUND` / `NOT_LOGGED_IN` / `SNAPSHOT_UNSTABLE` / `VERSION_PROBE_TIMEOUT`）30s；`KEY_SCAN_FAILED` 600s；其余非 C 类错误按 `60s → 120s → 240s → 300s` 指数退避封顶。
   - 退避元数据统一持久化到 `monitor_scan`（`retry_at` / `retry_reason` / `retry_attempt` / `group_pause`），进程重启时自动从 DB 还原组级暂停。
   - 组级错误（`WECOM_NOT_FOUND` / `NOT_LOGGED_IN` / `KEY_SCAN_FAILED` / `VERSION_UNSUPPORTED` / `LOCALDB_UNAVAILABLE`）严格单探针协调；会话级错误独立退避。
   - `_read_purpose_in_tx` 兼容历史 `failed(submit_rejected:*)` 在目标被重新激活后不再永久阻断读取。
   - 提供 `clear_group_pause(key)` 供【立即检测】和 `complete_start` 同步清除内存组暂停。
4. **[`src/wecom_conversation/proxy_dispatcher.py`](../../src/wecom_conversation/proxy_dispatcher.py)**
   - 修改 `_fail_deterministic`：权限/余额类拒绝（`stop_task=True`）时，将批次退回 `waiting`（保留 `cli_error` 诊断）、**保持 `session.status = 'active'`**、仅停任务（`stop_requested=TRUE` 并收敛 `stopped`），确保充值/赋权后点启动自动续跑原批次。
5. **[`src/wecom_conversation/proxy_api.py`](../../src/wecom_conversation/proxy_api.py)**
   - 扩展 `POST /{task_id}/targets/{target_id}/recover`：支持 `mode='probe'`（清退避立即复检）与 `mode='rebaseline'`（执行 `_baseline_read` 后原地刷新基线）。

### 1.2 Phase 1 验收用例（隔离 PostgreSQL）

- **A 类自动自愈**：
  - `KEY_SCAN_FAILED`（600s）、`VERSION_UNSUPPORTED`（60→120→240→300s）、`LOCALDB_UNAVAILABLE`、`TARGET_NOT_FOUND` 均不退出调度器；
  - 模拟端侧修复后，下一次探活验明身份与 `source_generation` 一致，自动恢复并从原 `wb1_cursor` 无损补读积压消息；
  - 模拟调度进程重启（清空内存 `_account_read_pauses`），仍受 DB 中 `retry_at` 与退避步数约束；
  - 模拟修复期间重装企微换库（`source_generation` 变化），自动转入 C 类 `CURSOR_STALE`，不吞消息。
- **B 类权限/余额恢复**：
  - 模拟 `CREDIT_BLOCKED` / `AGENT_NOT_ALLOWED`：任务自动停机、会话保持 `active`、原批次转 `waiting`；
  - 模拟恢复余额/权限后调用 `start_proxy_task`：启动成功，下一 tick `_requeue_waiting` 复排原批次并正常执行，不再报 `PROXY_NO_TARGETS`。
- **C 类原地恢复与立即检测**：
  - A 类退避中调用 `POST /targets/{id}/recover`（`mode='probe'`）或停止后重启（`complete_start`），立即清除退避并在下一 tick 探活；
  - C 类 `CURSOR_STALE` / `PROXY_BACKLOG_TOO_LARGE` 调用 `POST /targets/{id}/recover`（`mode='rebaseline'`），原地重读基线并恢复 `active`，保留任务 ID、指令与历史批次；若会话已被其他运行中任务占用则拒绝并返回 `PROXY_SESSION_OWNED`。
- **历史数据兼容**：旧库中已落 `halted` 且原因为 `KEY_SCAN_FAILED` / `VERSION_UNSUPPORTED` / `LOCALDB_UNAVAILABLE` / `submit_rejected:CREDIT_BLOCKED` 的目标升级后均可恢复。

---

## 2. Phase 2：前端展示与交互

### 2.1 改动范围

1. **[`frontend/web/api/wecomProxy.ts`](../../frontend/web/api/wecomProxy.ts)**：为 `WecomProxyTarget` 增加可选 `monitor_retry` 与 `recovery_mode` 类型定义，`recoverProxyTarget` 支持可选 `mode` 参数。
2. **[`frontend/web/components/wecomConversation/WecomProxyTasks.vue`](../../frontend/web/components/wecomConversation/WecomProxyTasks.vue)**：
   - 详情页目标状态列展示 `等待自动恢复 · <中文原因> · 下次检测 <时间>`；
   - 按 `recovery_mode` 渲染【立即检测】或【从最新消息恢复】（带二次确认）；
   - 复用既有 `BaseBadge` / `BaseButton` / 语义 token，不引入额外布局或样式系统。
3. **[`frontend/web/i18n/locales/zh-CN/wecom.ts`](../../frontend/web/i18n/locales/zh-CN/wecom.ts)** & **[`en/wecom.ts`](../../frontend/web/i18n/locales/en/wecom.ts)**：补充状态文案、按钮文案与错误码中文说明。

### 2.2 Phase 2 验收

- 容器内执行 `npm run build` 与 `WecomProxyTasks.workbench.test.ts`、i18n 测试；
- 校验桌面端（1280px）与窄屏（390px）渲染，确认无文本截断与按钮溢出。

---

## 3. Phase 3：回归、评审与发布准备

- 使用 `docker compose -f docker-compose.test-db.yml run --rm sql` 跑通 `tests/unit/wecom_conversation/`、`tests/unit/scheduler/`、`tests/unit/local_tools/` 关联回归；
- 核验语法、模块导入与应用 `/health`；
- 独立 CodeReview 沿“退避状态机 → 调度准入 → 归属锁 → 余额停机续跑 → 历史兼容”逐链审查；
- **客户端兼容性**：不修改 `clients/wecom-cli/` 与 `clients/agent-tool-runtime/`，无需新打 CLI/Runtime 包，配合已发布的 WeCom `1.3.12` 即可真机验收。
