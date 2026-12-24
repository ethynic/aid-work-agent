# weixin-cli（Windows 微信 CLI）删除计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 0 | 计划登记（本文档 + ideas.md 条目） | ✅ 完成（2026-12-24） | 本文档创建；`docs/ideas.md` 渠道集成分区登记「删除 Windows 微信 CLI」「微信业务功能接入 wechat_rpa_connector」两条，开发完成后前者移入 `docs/ideas_finished.md` |
| Phase 1 | 客户端：CLI 本体、Runtime 接线、打包与发布脚本、桌面端展示 | ✅ 完成（2026-12-24） | 删 `clients/weixin-cli/` 162 文件、`NameSessionBridge` 与测试桩；shared core 类型检查 + 366 测试、agent-tool-runtime 类型检查 + 全量、packaging 14/14、agent-desktop 类型检查 + 脚本测试 63 过 + 143/143、frontend desktop 类型检查/构建 + vitest 全过 |
| Phase 2 | 服务端：好友视觉定位端点与注释修整；第 ④ 层加接入说明 | ✅ 完成（2026-12-24） | 无库 5161 过、失败集与基线相同；库模式 2020 过、6 个失败均预存；`import src.main` 与全量收集 18047 项无 error；隔离库集成 25 过 |
| Phase 3 | 文档与索引 | ✅ 完成（2026-12-24） | 删 4 份文档，现行与历史文档按计划改写；指向已删文档和已删客户端源码的 markdown 链接为零 |
| Phase 4 | 独立测试与主控评审 | ✅ 完成（2026-12-24） | 独立验证三轮，均用基线 worktree（`e32f2dc65`）对照：无库与库模式失败集都不超出基线，应用导入与全量收集 18047 项无 error，隔离库集成 25 过；TS 各包类型检查与测试全过，agent-tool-runtime 全量连续三次绿。按结论修复 1 个漏删引用（悬空联测改跳过）、补信任根回归测试、修 R24 跨进程互斥测试的时序竞争；主控评审无 P0/P1 |

**遗留事项**：

1. 待用户确认：合并 master、推送与部署均未执行，改动在分支 `feat/remove-weixin-cli`（worktree `C:/repos/aid-work-agent-remove-weixin-cli`）。
2. 装过旧微信插件的机器建议卸载旧插件；卸载前好友申请的视觉定位会返回 `CONFIG_MISSING`，其余工具照常。
3. 第 ④ 层接入 `wechat_rpa_connector` 另行立项（`docs/ideas.md` 渠道集成分区）；`tests/integration/test_session_live_runtime.py` 届时按连接器的入站/出站链路重写。
4. 与本次无关的预存失败：库模式下 `tests/unit/weixin_marketing/test_trusted_manifest_consistency.py::test_runtime_boss_tools_cover_catalog_device_tools`（服务端 catalog 的 boss 含 `boss_inbound_scan/read/reply`，而 Runtime `BOSS_TOOLS` 没有，该断言早于 2026-12-20 的声明驱动派发机制）；无库模式下另有数据分析和 provider 结构校验共 6 个环境或存量失败。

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

主控者按项目规范判断的事项（可调整）：

- **信任根登记表不动**：`configs/runtime-plugin-trust/acceptance-roots.json` 与 `clients/runtime-plugin-packaging/trust/**` 是只追加的公钥台账，保留其中的 `ai.aidwork.weixin` 条目。这不只是为了整洁：Runtime 与桌面端的插件安装、迁移白名单都由信任根覆盖的 provider 并集推导（`providerIdsOfTrust`），而 `PluginStore.initialize()` 遇到不在白名单里的已安装插件会直接抛 `ManagementError(11)`，Runtime 起不来。保留该条目，装过微信插件的机器升级后才能正常启动。
- **已装旧微信插件的机器升级后的行为**：插件仍被信任和加载（商店插件按自身签名声明经 `assembleStoreManifests` 通用推导后进入 `ProviderSet`），发送、搜索、读取等工具照常可执行；Runtime 不再向微信插件注入配对环境变量，「好友申请」的视觉定位会返回 `CONFIG_MISSING`。卸载旧插件即可停用，等第 ④ 层接入连接器。
- **`pairingStore` 校验继续接受存量 `v2Send` 键**：该配置字段已从产品移除，但已交付旧客户端在升级窗口内可能留下带它的 `pairing.pending.json`，校验若拒绝会卡住 `recoverPairing`。字段被运行时忽略，只加注释说明。
- **Runtime 侧的微信本机读取工具门禁随 CLI 删除**：`LOCAL_ONLY_WEIXIN_TOOLS` 的清单派生过滤与工具放行排除已移除。服务端三道拦截保留，且没有派发这些工具的入口——目录过滤（`catalog.py`）、领取前作废（`repository.py`，发凭据前就结束）、回执丢弃（`operation_result.py`、`repository.py`）；`resultOutbox.ts` 的补传保护也保留。所以已装旧插件的机器上，`weixin_history_read` 等本机读取工具不会被云端调用。
- **用回归测试钉住信任根条目**：`clients/shared/local-tool-host-core/tests/pluginStore.test.mjs` 新增用例，用随包信任根推导的白名单初始化含 `ai.aidwork.weixin` 记录的插件清单。微信 CLI 源码已删，该条目看起来像死数据，这条测试让「顺手清掉它」在 CI 里直接失败。
- **数据表全部保留**：第 ④ 层保留，16 张微信业务表及其 `init-postgres.sql`、`db_update.yaml` 条目不动，不写任何 DROP。
- **`/api/client/v1` 通用客户端 API 保留**：激活、LLM 代理、用量上报由协会客户端和企微 CLI 共用，只摘掉微信专属部分并改写注释。
- **Moonshot provider 保留**：它是 LLM 网关的通用 provider（failover、公众号视觉的候选顺序都在用），只改写提到 weixin-cli 的注释。
- **`resultOutbox.ts` 的微信本机读取回执停止上传保护保留**：已升级的 Runtime 本机可能留有旧 outbox 条目，去掉后会把本机聊天正文回传服务端。
- **`weixin-cli-decode-prep.md` 保留**：其 §7 是容器内 Linux 微信密钥提取判据的出处，`wechat_rpa_connector/vendor/passive_scan_poc.py` 引用它；顶部加停止维护说明，§1–§6 描述的命令已不存在。
- **历史类文档不改内容**：`docs/research`、`docs/audit`、`docs/incidents`、`ideas_finished.md` 的已完成条目只把指向已删文档、已删客户端源码的链接改为纯文本并标注已删除。
- **wecom-cli 中「与 weixin-cli 同范式」「移植来源」类出处注释保留**：属于历史出处说明，wecom-cli 对 weixin-cli 没有构建或测试依赖。

## 硬性约束

- 在独立 worktree `C:/repos/aid-work-agent-remove-weixin-cli`（分支 `feat/remove-weixin-cli`，基于 `origin/master` `e32f2dc65`）上开发；不合并 master，不部署。
- 不动新实现：`wechat_rpa_connector/`、`src/channels/wechat_rpa/`、`src/saas/api/wechat_rpa*.py`、`src/notifications/wechat_rpa_producer.py`、`frontend/web/components/saas/WechatRpaBindingDetail.vue`。
- 不动第 ④ 层：`src/weixin_conversation/`、`src/weixin_marketing/`、`src/tools/weixin/`、`src/local_tools/weixin_{friends,summary,tracking,tracking_schedule}.py`、`src/session_tasks/`、`src/desktop_automation/`、`frontend/web/components/weixinConversation|weixinMarketing/`、`frontend/web/api/weixin{Agent,Marketing}.ts` 及其测试，只加说明。
- 勿误删无关微信模块：`clients/wechat-souyisou-rpa/` 与协会客户端的搜一搜脚本、`src/wechat_mp/`（公众号）、`src/social_media/connectors/wechat_official|wechat_channels/`、`clients/wecom-cli/`。
- 已交付客户端兼容：服务端继续接纳旧 Runtime 上报的 `weixin` provider 能力与回执，`src/local_tools/catalog.py` 的 `weixin` 条目保留。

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
- `tests/integration/test_session_live_runtime.py`：真实进程联测依赖已删的测试桩 `liveWeixinStub.mjs`，其驱动的微信会话自动回复链路自 2026-11-17 Runtime 停止启动会话引擎后已停用。按第 ④ 层「保留加说明」处理：模块级跳过并写明原因，文件保留
- 注释：`deploy/init-postgres.sql`、`deploy/nuodu/init-postgres.sql` 里 kimi-k3 价格行的说明（纯注释，DDL 与数据不动）

### Phase 3 文档

删除：

- `docs/design/weixin/weixin-cli-design.md`
- `docs/plans/plan-weixin-cli-input-reliability.md`、`docs/plans/plan-weixin-cli-decode-prep.md`
- `docs/guides/deployment/weixin-auto-chat-demo-agent2.md`（2026-09 微信自动聊天 Demo，命令全部指向已删路径）

编辑（现行文档里的链接与组件清单）：`AGENTS.md`、`clients/README.md`、`.claude/rules/powershell.md`、[wechat_rpa 渠道接入设计](../design/weixin/wechat-rpa-channel-design.md)、[渠道开发计划](plan-wechat-rpa-channel.md)、[第一方 CLI / MCP Provider 规范](../system/first-party-cli-mcp-provider-standard.md)、[Runner / Desktop / Runtime 共同契约](../system/runner-desktop-runtime-integration-contract.md)、[连接中心设计](../system/connection-center-design.md)、[Runtime 插件宿主架构设计](../system/runtime-plugin-host-architecture-design.md)、[边缘会话任务设计](../design/desktop-automation/edge-session-task-design.md)、[企微 CLI 设计](../design/wecom/wecom-cli-design.md)、[打包手册](../guides/deployment/runtime-boss-release-guide.md)、[agent2 发布教程](../guides/deployment/agent2-runtime-release-walkthrough.md)、[边缘会话灰度记录](../guides/deployment/edge-session-rollout.md)、[桌面客户端输入操作规范](../guides/development/desktop-client-operation-reliability.md)、[客户端计费接入设计](../design/billing/client-billing-integration-design.md)、[微信营销自动化设计](../design/weixin/weixin-marketing-automation-design.md)、[微信打包日志](../guides/deployment/release-logs/weixin.md)、`docs/ideas.md`；[微信 Agent 计划](plan-weixin-agent.md)、`docs/research`、`docs/incidents`、`docs/ideas_finished.md` 的历史条目按上述「历史类文档」处理。

### Phase 4 验证

- Python（容器内）：`tests/unit/weixin_marketing tests/unit/local_tools tests/unit/api tests/unit/session_tasks tests/unit/tools tests/unit/llm tests/unit/test_config.py`；`import src.main` 启动检查；全量 `pytest --collect-only` 无 import 错误
- TS：`clients/shared`、`clients/agent-tool-runtime`、`clients/runtime-plugin-packaging`、`clients/agent-desktop` 脚本测试与类型检查，`frontend/desktop` 相关测试
- 残留检索：`weixin-cli`、`aid-weixin`、`ai.aidwork.weixin`、`AID_WEIXIN_`、`weixin_visual`，命中只允许出现在保留项与本计划
