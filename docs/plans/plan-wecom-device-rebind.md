# 企业微信Agent 配置换绑到当前设备开发计划

> 关联设计：[运营设计 §9.7 配置换绑到当前设备](../design/wecom/wecom-conversation-operations-design.md#97-配置换绑到当前设备2026-12-29)。来源：万联易达反馈「重新配对后，原先被监控过的群就无法被选到了」。

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 后端：`device_rebind` 模块、汇总与换绑接口、批次状态 `ended_by_rebind`、推送规则搬家 | ✅ 完成（2026-12-29） | 开发 16 例＋独立 14 例真实 PostgreSQL 通过；整目录 685 通过、7 跳过、2 既有失败 |
| Phase 2 | 前端：提示条、换绑弹窗、hub 刷新与 i18n | ✅ 完成（2026-12-29） | 组件 6 例＋独立 3 例、hub 重挂载用例通过；`npm run build`、`check:i18n` 通过 |
| Phase 3 | 独立测试、只读评审、提交推送 | ✅ 完成（2026-12-29） | 只读评审 7 项已修复；独立测试未发现阻断问题；真机全链路待安排 |

## 验证与评审（2026-12-29）

- **只读评审**发现并已修复：换绑事务原先先取设备账号组锁再锁任务行与计划行，与启动（任务行→账号组）、调度认领（计划行→账号组）顺序相反，并发时可能死锁，现改为先锁行再取组锁；停止运行中任务原先生在校验之前且不区分账号，会把另一企微账号的运行中任务停掉却不搬走，现改为只读预检通过后只停止本账号任务；另补 UUID 校验（非法 `from_device_id` 由 500 改 400）、空勾选语义（省略＝全部，`[]`＝一个都不选）、换绑成功后刷新提示条、`text-warning-700` token 与结果视图标题。
- **独立测试**新增 `tests/unit/wecom_conversation/test_device_rebind_independent.py`（14 例）与 `frontend/web/__tests__/components/WecomDeviceRebind.independent.test.ts`（3 例），覆盖换绑后日报范围冻结、定时发送到期入队、新建任务与目录添加接受旧会话、停止后换绑再启动、`ended_by_rebind` 批次按原发送结果视为已处理、已撤销旧设备、无选定设备、目录失败透传、二次换绑 404、事务中途失败整体回滚、多账号不动；未发现阻断问题。
- **既有失败**（与本任务无关）：`test_account_alerts_adversarial::test_db_update_block_applies_twice_and_serves_service`、`test_proxy_dispatch_wake.py` 的 `[completed]` 参数例（Redis 频道前缀）、无库 lane `test_proxy_image_preload`、session_tasks c3 ×3。
- **验证缺口**：真实「重新配对 → 换绑 → 启动」全链路需真机设备；提示条与弹窗布局未做浏览器目测（含窄屏）。

## 背景与根因

重新配对（换电脑、重装 Runtime）会生成新的设备编号，旧设备行保留为 `active`（普通配对码）或 `revoked`（更换设备流程），没有任何级联处理。四类配置都把设备编号写死，且现有设计要求换设备另建：

- 会话登记 `bs_wecom_conversations.device_id`：目录添加遇旧行 409 `DEVICE_MISMATCH`「会话已绑定其他设备，未更换来源」；每日总结页「添加会话」对旧行显示「已添加」并禁用勾选。
- 自动聊天任务固定 `device_id`：新建任务选旧群报「所选会话不属于当前设备」；编辑、启动旧任务要求旧设备在线。
- 日报计划把设备写进 `scheduled_tasks.task_prompt` 首行 JSON：保存、恢复都报 `PLAN_SOURCE_MISMATCH`，现有接口没有自助换绑路径。
- 定时发送计划的定义 JSON 同样写死 `device_id`。

## 方案

用户裁决：一次换绑覆盖四类配置；自动聊天任务换绑后保持停止，由配置的人手动启动。详见设计 §9.7。

**后端**

- 新模块 `src/wecom_conversation/device_rebind.py`：`summarize`（按设备汇总仍绑定在非当前设备上的四类配置）与 `rebind_in_tx`（单事务换绑）。
- `api.py` 新增 `GET /api/wecom-conversations/device-rebind` 与 `POST /api/wecom-conversations/device-rebind`，属主范围，不复用管理员的 `_read_scope`。提交流程：当前选定设备须等于 `expected_device_id`；复用 `_directory_call` 读一次目录取账号；运行中的任务先 `request_stop`，未收敛的跳过；事务内按排序顺序锁旧/新设备账号组，改写会话登记、日报计划、定时发送计划与任务。
- `proxy_tasks.py` 增加 `BATCH_ENDED_BY_REBIND`（`ended_by_rebind`）并补进终态、结束状态与迁移白名单；`proxy_monitor.py` 的准备模式已结束批次列表加入该状态。
- `plans.rebind_device_in_tx`、`scheduled_sends.rebind_device_in_tx`、`account_alerts.rebind_in_tx`。

**前端**

- `api/wecomConversation.ts`：`listDeviceBindings()`、`rebindDevice()` 与类型。
- 新组件 `components/wecomConversation/WecomDeviceRebind.vue`（提示条 + 弹窗 + 结果视图）；`WecomAgentHub.vue` 挂载，成功后递增页面 `key` 并重新拉汇总。
- i18n `zh-CN/en wecom.ts`：`wecom.rebind.*` 与批次状态「因换绑设备结束」。

## 验证

- 真实 PostgreSQL：新增 `tests/unit/wecom_conversation/test_device_rebind.py`（汇总分组、四类换绑、目标回未建基线态、未决批次 `ended_by_rebind`、推送规则复制、账号不一致不动、`IDENTITY_UNCONFIRMED`、`DEVICE_MISMATCH`、未收敛任务跳过、他人/他租户 404、子集选择），并回归 `tests/unit/wecom_conversation` 与 `tests/unit/session_tasks`。
- 前端：`WecomDeviceRebind` vitest、`Wecom*` 回归、`check:i18n`、`npm run build`；提示条与弹窗布局查看四页签及窄屏。
- 真实「重新配对 → 换绑 → 启动」全链路需真机设备，代码测试通过后由用户指定环境再安排。
