# weixin-cli（Windows 微信 CLI）删除计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 0 | 计划登记（本文档 + ideas.md 条目） | ✅ 完成（2026-12-24） | 本文档创建；`docs/ideas.md` 渠道集成分区登记「删除 Windows 微信 CLI」「微信业务功能接入 wechat_rpa_connector」两条，开发完成后前者移入 `docs/ideas_finished.md` |
| Phase 1 | 客户端：CLI 本体、Runtime 接线、打包与发布脚本、桌面端展示 | ✅ 完成（2026-12-24） | 删 `clients/weixin-cli/` 162 文件、`NameSessionBridge` 与测试桩；shared core 类型检查 + 366 测试、agent-tool-runtime 类型检查 + 全量、packaging 14/14、agent-desktop 类型检查 + 脚本测试 63 过 + 143/143、frontend desktop 类型检查/构建 + vitest 全过 |
| Phase 2 | 服务端：好友视觉定位端点与注释修整；第 ④ 层加接入说明 | ✅ 完成（2026-12-24） | 无库 5161 过、失败集与基线相同；库模式 2020 过、6 个失败均预存；`import src.main` 与全量收集 18047 项无 error；隔离库集成 25 过 |
| Phase 3 | 文档与索引 | ✅ 完成（2026-12-24） | 删 4 份文档，现行与历史文档按计划改写；指向已删文档和已删客户端源码的 markdown 链接为零 |
| Phase 4 | 独立测试与主控评审 | ✅ 完成（2026-12-24） | 独立验证三轮，均用基线 worktree（`e32f2dc65`）对照：无库与库模式失败集都不超出基线，应用导入与全量收集 18047 项无 error，隔离库集成 25 过；TS 各包类型检查与测试全过，agent-tool-runtime 全量连续三次绿。按结论修复 1 个漏删引用（悬空联测改跳过）、补信任根回归测试、修 R24 跨进程互斥测试的时序竞争；主控评审无 P0/P1 |
| Phase 5 | 按用户裁决收尾：归档解码准备代码、移除兼容性保留项、补删文档与测试 | ✅ 完成（2026-12-25） | 归档 21 个文件与 `e32f2dc65` 的 blob 全部一致；登记表加载校验通过（25 个根）；TS 各包类型检查与测试全过（shared core 283、agent-tool-runtime 394 过 1 跳过、packaging 14/14、agent-desktop 143/143）；Python 无库 2278 过、6 个失败与基线相同；连接器 126 过；独立验证与主控评审无 P0/P1 |
| 合并 | 合入 master 与分支清理 | ✅ 完成（2026-12-25） | 整合提交 `296f2f1b0` 上复验：应用导入通过、连接器 128 过、服务端无库 2278 过且 6 个失败与合并前相同；4 个已并入 master 的 CLI 分支（本地及 origin、github）与 4 个 worktree 删除，见「合并登记」 |

**遗留事项**：

1. 用户 2026-12-25 确认后合并 master 并推送，见「合并登记」；部署未授权，未执行。`codex/weixin-agent-promo` 有 4 个未合并提交（微信 Agent 业务功能，不是 CLI 本体），未删除，待用户裁决。
2. 无真实用户安装过旧微信插件；开发与测试机若留有旧微信插件或未上传的微信读取回执，升级前自行清理。
3. 第 ④ 层接入 `wechat_rpa_connector` 另行立项（`docs/ideas.md` 渠道集成分区）。
4. 与本次无关的预存失败：库模式下 `tests/unit/weixin_marketing/test_trusted_manifest_consistency.py::test_runtime_boss_tools_cover_catalog_device_tools`（服务端 catalog 的 boss 含 `boss_inbound_scan/read/reply`，而 Runtime `BOSS_TOOLS` 没有，该断言早于 2026-12-20 的声明驱动派发机制）；无库模式下另有数据分析和 provider 结构校验共 6 个环境或存量失败；agent-tool-runtime 的 `v2WritePath.test.ts` R20 用例偶发毫秒级时序 flake（本轮未改该文件）。

## 背景

个人微信今后以 `wechat_rpa` 为准：`wechat_rpa_connector/`（开源微信容器内的 Linux 微信，WCDB 解密直读）+ `src/channels/wechat_rpa/`，见 [wechat_rpa 渠道接入设计 V1.1](../design/weixin/wechat-rpa-channel-design.md)。旧路线 `clients/weixin-cli/`（`aid-weixin`，Win32/UIA 驱动 Windows 微信客户端的 MCP Provider）及其 Runtime 插件停止维护，本次删除。

旧路线的实现分四层：

| 层 | 位置 | 处理 |
|---|---|---|
| ① CLI 本体 | `clients/weixin-cli/`（162 文件） | 删除 |
| ② Runtime 接线 | `clients/agent-tool-runtime`、`clients/shared/local-tool-host-core`、`clients/runtime-plugin-packaging`、`clients/agent-desktop` 发布脚本、`frontend/desktop` 插件展示 | 删除微信条目 |
| ③ 服务端 CLI 专属 | 好友视觉定位端点 `weixin_visual`、提及 weixin-cli 的注释与环境变量登记 | 删除或改写 |
| ④ 基于 CLI 的业务功能 | 微信 Agent（群聊跟踪、好友申请、今日总结）、微信营销自动化及其服务端派发链路、前端页面 | **保留**，加说明，后续接入 `wechat_rpa_connector` |

## 决策（2026-12-24）

用户决定：

1. 以后微信以 wechat_rpa 为准，删除项目中 Windows 下 weixin CLI 的所有实现。
2. 第 ④ 层不删，加注释说明，后续让它接到新的 `wechat_rpa_connector`。
3. 2026-12-25 裁决：没有真实用户安装过微信 CLI 插件，不存在兼容问题；把 Linux 下微信密钥提取与聊天库解密的代码备份好；删除 weixin CLI 相关的文档、测试、设计与计划。

主控者按项目规范判断的事项（可调整）：

- **信任根登记表只追加约束**：三个共享验收根（`aid-isolated-dev-only`、`aid-isolated-runtime-trial-r3-final`、`aid-isolated-runtime-trial-r9-final-v035`）`providers` 里的 `ai.aidwork.weixin` 必须保留——插件安装、迁移白名单由信任根覆盖的 provider 并集推导，而 `clients/agent-desktop/scripts/prepare-runtime.mjs` 的 `assertHistoricalTrustCoverage` 要求现行登记表完整覆盖每个已交付版本快照里的根、公钥、Provider 范围和 test_only，改了会让 Runtime 打包报错；`clients/runtime-plugin-packaging/trust/**` 快照不动。微信专属、未进任何已交付快照的 `aidwork-acceptance-weixin-v1` 根已移除（2026-12-25）；上一轮为钉住该条目加的 `pluginStore.test.mjs` 回归用例随「存在已装旧插件的机器」这一前提作废，一并删除。
- **`pairingStore` 与 `runtime-startup-check.ps1` 只接受 `entry`**：provider 子结构校验去掉 `v2Send` 分支；`pairingStore` 对历史 pending 事务的兼容说明只保留 `skills`。
- **`resultOutbox` 的微信读取回执停止上传保护已删除**：它只对旧 Runtime 留存的回执有意义。当前 Runtime 没有产生这三种回执的路径（微信 Provider 与 `NameSessionBridge` 已删，会话引擎自 2026-11-17 起不再启动）。开发或测试机上若留有未上传的旧回执，升级后会补传一次，正文会发到服务端；服务端对本机读取工具的拦截仍在（`operation_result.py` 以 409 拒绝并回滚，不落库），Runtime 收到 4xx 后停止重试。
- **Runtime 侧的微信本机读取工具门禁随 CLI 删除**：`LOCAL_ONLY_WEIXIN_TOOLS` 的清单派生过滤与工具放行排除已移除。服务端三道拦截保留，且没有派发这些工具的入口——目录过滤（`catalog.py`）、领取前作废（`repository.py`，发凭据前就结束）、回执丢弃（`operation_result.py`、`repository.py`）。所以 `weixin_history_read` 等本机读取工具不会被云端调用。
- **`setManifestOverride` 作为死代码删除**：唯一生产调用方是已删除的微信 v2Send 遗留直配；`getProviderManifest` 直接读 `TRUSTED_MANIFESTS`。
- **解码准备代码归档**：从提交 `e32f2dc65` 逐字节归档到 `clients/experiments/weixin-cli-decode-prep/`（`linuxmem.ts` Linux 容器内微信密钥提取、`localdb.ts` SQLCipher 页解密与最小 SQLite 读取器、Windows 侧驱动与聊天导出、当时的测试与设计/计划原文，见归档 README）。未归档 `src/platform/serverProxy.ts`、`src/operations/errorMapping.ts`、`src/cli/args.ts`、`src/cli/render.ts`（CLI 通用基础设施，与密钥提取无关）；整目录可用 `git archive e32f2dc65 clients/weixin-cli` 取回。
- **数据表全部保留**：第 ④ 层保留，16 张微信业务表及其 `init-postgres.sql`、`db_update.yaml` 条目不动，不写任何 DROP。
- **`/api/client/v1` 通用客户端 API 保留**：激活、LLM 代理、用量上报由协会客户端和企微 CLI 共用，只摘掉微信专属部分并改写注释。
- **Moonshot provider 保留**：它是 LLM 网关的通用 provider（failover、公众号视觉的候选顺序都在用），只改写提到 weixin-cli 的注释。
- **`weixin-cli-decode-prep.md` 已删除，原文随代码归档**：设计与计划原文见 `clients/experiments/weixin-cli-decode-prep/docs/`；`wechat_rpa_connector/vendor/passive_scan_poc.py` 的判据出处改指归档路径（仅注释，逻辑未动）。
- **历史类文档不改内容**：`docs/research`、`docs/audit`、`docs/incidents`、`ideas_finished.md` 的已完成条目只把指向已删文档、已删客户端源码的链接改为纯文本并标注已删除。
- **wecom-cli 中「与 weixin-cli 同范式」「移植来源」类出处注释保留**：属于历史出处说明，wecom-cli 对 weixin-cli 没有构建或测试依赖。

## 硬性约束

- 在独立 worktree `C:/repos/aid-work-agent-remove-weixin-cli`（分支 `feat/remove-weixin-cli`，基于 `origin/master` `e32f2dc65`）上开发；用户 2026-12-25 确认合并 master 并推送，部署未授权。
- 不动新实现：`wechat_rpa_connector/`、`src/channels/wechat_rpa/`、`src/saas/api/wechat_rpa*.py`、`src/notifications/wechat_rpa_producer.py`、`frontend/web/components/saas/WechatRpaBindingDetail.vue`。
- 不动第 ④ 层：`src/weixin_conversation/`、`src/weixin_marketing/`、`src/tools/weixin/`、`src/local_tools/weixin_{friends,summary,tracking,tracking_schedule}.py`、`src/session_tasks/`、`src/desktop_automation/`、`frontend/web/components/weixinConversation|weixinMarketing/`、`frontend/web/api/weixin{Agent,Marketing}.ts` 及其测试，只加说明。
- 勿误删无关微信模块：`clients/wechat-souyisou-rpa/` 与协会客户端的搜一搜脚本、`src/wechat_mp/`（公众号）、`src/social_media/connectors/wechat_official|wechat_channels/`、`clients/wecom-cli/`。
- 已交付的企微、BOSS 与协会客户端不受影响：`/api/client/v1` 与 Runtime 通用链路只摘掉微信专属部分。`src/local_tools/catalog.py` 的 `weixin` 条目属于第 ④ 层的派发链路，保留。

## 删除范围

### Phase 1 客户端

整文件删除：

- `clients/weixin-cli/` 整目录
- `clients/agent-tool-runtime/src/sessionTasks/nameBridge.ts`（只驱动 `weixin_session_observe` 与 `weixin_message_send_v2`，无生产调用方）及其测试 `tests/name-bridge.test.ts`
- `clients/agent-tool-runtime/tests/helpers/liveWeixinStub.mjs`
- `.gitignore` 中 `clients/weixin-cli/experiments/.../targets.local.json` 一行

编辑：

- `clients/agent-tool-runtime/src/runtimeHost.ts`：微信 providerEnv（`AID_WEIXIN_SERVER_URL`、好友视觉配对环境）、`v2Send` 遗留覆盖与相关 import；`src/cli.ts` 帮助文本里的微信 provider 提示
- `clients/shared/local-tool-host-core/src/legacy/providers.ts`：`WEIXIN_*` 常量、`weixin` manifest、`weixinV2Manifest`、`LOCAL_ONLY_WEIXIN_TOOLS`
- `clients/shared/local-tool-host-core/src/legacy/config.ts`：`weixin_message_send_v2` 能力上报与 `providers[].v2Send` 字段；`src/plugins/package.ts`：`FIRST_PARTY_PROVIDERS` 去掉 `ai.aidwork.weixin`；`src/legacy/desktopLock.ts`、`README.md` 的提及
- `clients/runtime-plugin-packaging/package.mjs`、`README.md`、`tests/`：`weixin` provider 与默认 provider 列表
- `clients/agent-desktop/scripts/release-batch.ps1`（`-Component Weixin`、`-WeixinSigner`、`-WeixinVersion`）、`publish-runtime-release.py`、`publish-agent2-runtime-release.ps1`、`verify-plugin-runtime.mjs` 及其测试
- 测试夹具：`clients/agent-desktop/tests/*.ts`、`clients/agent-tool-runtime/tests/*`、`clients/shared/local-tool-host-core/tests/*`、`clients/agent-tool-runtime/scripts/smoke-first-party.mjs` 里，仅把 `ai.aidwork.weixin` 当任意 provider id 用的夹具换成中性 id；主题是微信插件的用例删除。`frontend/desktop/features/runtime/pluginPresentation.ts` 及其测试删除微信插件条目
- `clients/agent-tool-runtime/tests/desktopArbitration.test.ts` 的 `holdLockExternally`：外部持锁子进程监听命名管道遇到 `EADDRINUSE` 时短隔重试，父进程保留 stderr。这是测试辅助函数里既有的时序竞争——相邻两个 R24 用例共用机器作用域管道名，上一用例的栈 `stop()` 后管道句柄还在回收；本分支删除 name-bridge 测试后套件变轻而稳定暴露（基线全量不复现，本分支并发全量 4 次全红），断言与锁名未改

### Phase 2 服务端

整文件删除：

- `src/local_tools/weixin_visual.py`、`tests/integration/test_runtime_weixin_visual_api.py`

编辑：

- `src/local_tools/api.py`：删 `runtime_weixin_visual_locate` 端点与 import
- `src/api/client_routes.py`：模块说明里「weixin-cli 仍在用」；`/session-history` 请求的 `client` 字面量去掉 `weixin`（旧微信 CLI 不调用该端点，已交付的企微 CLI 发送 `wecom`，不受影响）；用量上报的命令名示例去掉微信命令
- `tests/unit/weixin_marketing/test_trusted_manifest_consistency.py`：删除对 Runtime `providers.ts` 与安装手册的微信交叉断言（对端已删），保留 boss 侧断言
- 注释改写：`src/config/settings.py`、`configs/config.yaml`、`src/llm/providers/moonshot.py`、`.env.example`；相关测试 `tests/unit/api/test_client_routes.py`、`test_client_session_history.py`、`tests/unit/llm/test_moonshot_provider.py` 同步
- 第 ④ 层接入说明：`src/weixin_conversation/__init__.py`、`src/weixin_marketing/__init__.py`、`src/tools/weixin/__init__.py`、`src/local_tools/catalog.py` 的 `weixin` 条目
- `tests/unit/session_tasks/test_ocr_independent.py`：原有两个用例调用 `clients/weixin-cli/dist` 的 TS 实现做 Python/TS 对照，参照实现已删；改为纯 Python 的边界回归（沿用原 12 组输入，期望值取自未改动的 `src/session_tasks/ocr_matching.py`）并保留性能上界断言
- `tests/integration/test_session_live_runtime.py`：真实进程联测依赖已删的测试桩 `liveWeixinStub.mjs`，其驱动的微信会话自动回复链路自 2026-11-17 Runtime 停止启动会话引擎后已停用。按第 ④ 层「保留加说明」处理：模块级跳过并写明原因，文件保留（2026-12-25 已删除，见 Phase 5）
- 注释：`deploy/init-postgres.sql`、`deploy/nuodu/init-postgres.sql` 里 kimi-k3 价格行的说明（纯注释，DDL 与数据不动）

### Phase 3 文档

删除：

- `docs/design/weixin/weixin-cli-design.md`
- `docs/plans/plan-weixin-cli-input-reliability.md`、`docs/plans/plan-weixin-cli-decode-prep.md`
- `docs/guides/deployment/weixin-auto-chat-demo-agent2.md`（2026-09 微信自动聊天 Demo，命令全部指向已删路径）

编辑（现行文档里的链接与组件清单）：`AGENTS.md`、`clients/README.md`、`.claude/rules/powershell.md`、[wechat_rpa 渠道接入设计](../design/weixin/wechat-rpa-channel-design.md)、[渠道开发计划](plan-wechat-rpa-channel.md)、[第一方 CLI / MCP Provider 规范](../system/first-party-cli-mcp-provider-standard.md)、[Runner / Desktop / Runtime 共同契约](../system/runner-desktop-runtime-integration-contract.md)、[连接中心设计](../system/connection-center-design.md)、[Runtime 插件宿主架构设计](../system/runtime-plugin-host-architecture-design.md)、[边缘会话任务设计](../design/desktop-automation/edge-session-task-design.md)、[企微 CLI 设计](../design/wecom/wecom-cli-design.md)、[打包手册](../guides/deployment/runtime-boss-release-guide.md)、[agent2 发布教程](../guides/deployment/agent2-runtime-release-walkthrough.md)、[边缘会话灰度记录](../guides/deployment/edge-session-rollout.md)、[桌面客户端输入操作规范](../guides/development/desktop-client-operation-reliability.md)、[客户端计费接入设计](../design/billing/client-billing-integration-design.md)、[微信营销自动化设计](../design/weixin/weixin-marketing-automation-design.md)、微信打包日志（`release-logs/weixin.md`，2026-12-25 已删除）、`docs/ideas.md`；[微信 Agent 计划](plan-weixin-agent.md)、`docs/research`、`docs/incidents`、`docs/ideas_finished.md` 的历史条目按上述「历史类文档」处理。

### Phase 4 验证

- Python（容器内）：`tests/unit/weixin_marketing tests/unit/local_tools tests/unit/api tests/unit/session_tasks tests/unit/tools tests/unit/llm tests/unit/test_config.py`；`import src.main` 启动检查；全量 `pytest --collect-only` 无 import 错误
- TS：`clients/shared`、`clients/agent-tool-runtime`、`clients/runtime-plugin-packaging`、`clients/agent-desktop` 脚本测试与类型检查，`frontend/desktop` 相关测试
- 残留检索：`weixin-cli`、`aid-weixin`、`ai.aidwork.weixin`、`AID_WEIXIN_`、`weixin_visual`，命中只允许出现在保留项与本计划

### Phase 5 收尾（2026-12-25，按用户裁决）

归档新增：

- `clients/experiments/weixin-cli-decode-prep/`：21 个文件取自提交 `e32f2dc65`（逐字节一致，blob id 核对通过）+ 新写 README；Linux 密钥提取、聊天库解密与聊天导出及其设计/计划原文

删除：

- `docs/design/weixin/weixin-cli-decode-prep.md`（原文已归档）
- `docs/guides/deployment/release-logs/weixin.md`（微信插件打包日志）
- `tests/integration/test_session_live_runtime.py`（上一轮改为跳过的联测）
- `configs/runtime-plugin-trust/acceptance-roots.json` 的 `aidwork-acceptance-weixin-v1` 根（微信专属、未进任何已交付快照）

编辑：

- `clients/agent-tool-runtime/src/pairingStore.ts`、`clients/release/runtime-ui/runtime-startup-check.ps1`：provider 校验只接受 `entry`；`clients/agent-tool-runtime/tests/pairingStore.test.ts` 夹具改中性 provider
- `clients/shared/local-tool-host-core/src/legacy/resultOutbox.ts`、`clients/agent-tool-runtime/tests/writePathUnits.test.ts`：删除微信读取回执停止上传保护及对应用例
- `clients/shared/local-tool-host-core/src/legacy/providers.ts`、`clients/agent-tool-runtime/tests/providers.test.ts`：删除 `setManifestOverride` 死代码及用例
- `clients/shared/local-tool-host-core/tests/pluginStore.test.mjs`：删除微信信任根回归用例（前提作废）及随之闲置的 import
- 引用修正：`wechat_rpa_connector/vendor/passive_scan_poc.py`（判据出处改指归档，仅注释）、`wechat_rpa_connector/vendor/README.md`、`docs/design/weixin/wechat-rpa-channel-design.md`、`docs/ideas_finished.md`、`docs/guides/deployment/runtime-boss-release-guide.md`、`docs/plans/plan-weixin-agent.md`
- [共同契约](../system/runner-desktop-runtime-integration-contract.md)「微信正文仅限本机共同检查点」的状态说明更新为 2026-12-25 现状

Phase 5 验证（独立测试子智能体对未提交改动执行，主控者评审）：

- 归档目录 21 个文件的 `git hash-object` 与 `git ls-tree e32f2dc65` 逐一相等，无多余文件。
- 信任根登记表：实际调用 `prepare-runtime.mjs` 的 `loadAcceptanceTrustRegistry()` 返回 25 个根并通过全部已交付快照的覆盖校验，`assertRegisteredPublisherTrust` 不抛错；`trust/history/` 无改动。
- `recoverPairing` 对带 `v2Send` 的 pending 事务拒绝、只含 `entry` 的接受；`runtime-startup-check.ps1` 的 `Valid-DeviceConfig` 对同两份配置返回同样结果。
- 当前 Runtime 没有产生旧微信读取回执的路径：`runtimeHost.ts` 对 `sessionTasks` 只打日志不启动引擎，会话引擎无生产 import；服务端三道拦截（`catalog.py`、`repository.py`、`operation_result.py`）完好。
- 失败归类：Python 6 个失败在 `f281f4e90` 基线 worktree 上逐一复现（5 个 provider 结构校验缺 `ZHIPU_API_KEYS`/`DEEPSEEK_API_KEYS`，1 个数据分析）；agent-tool-runtime 全量首跑出现 1 次 `v2WritePath.test.ts` 的毫秒级时序 flake，该文件本轮未改，随后全量与单文件复跑均通过。

合并登记（2026-12-25）：用户确认合并 master 并推送，部署未授权。master 自分支基点前进 1 个提交（`9f41d1e7f`，连接器退出执行器），与本分支改动无文件重叠；先把它合入分支得到整合提交 `296f2f1b0`，并在其上复验：`import src.main` 通过；连接器 128 个测试全过（含 master 新增的 2 个）；服务端无库批次 2278 过、6 个失败与合并前相同。整合只改了 master 那 2 个连接器文件，其余部分相对已验证的分支尖端 `53637b2c1` 逐字节一致，TS 与前端测试结果沿用；其后分支只增加文档提交。合入 master 使用 `--no-ff` 合并，合并提交的树与本分支尖端一致。

分支与 worktree 清理：删除本地分支 `feat/weixin-cli-decode-prep`（`8ed27e256`）、`codex/weixin-input-reliability`（`5b274c278`）、`codex/weixin-send-confirmation`（`20606e649`）、`codex/weixin-send-confirmation-release`（`b506318ef`），均已并入 master；前两个在 origin 与 github 上的远程分支一并删除。删除 worktree `aid-work-agent-weixin-decode-prep`、`aid-work-agent-weixin-input-reliability`、`aid-work-agent-weixin-master-merge`、`.codex/worktrees/weixin-send-confirmation-release`，删除前核对均为无未提交改动的工作区，目录里只有构建产物。本任务的分支 `feat/remove-weixin-cli` 与 worktree 在合并推送后删除。未删除 `codex/weixin-agent-promo`：4 个未合并提交、106 个文件，属微信 Agent 业务功能而非 CLI 本体。
