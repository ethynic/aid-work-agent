# BOSS 牛人主动打招呼处理（开发计划）

设计见 [设计文档](../../../design/recruiting/boss-inbound-greeting-design.md)，页面事实见 [真机探查](../../../research/boss-inbound-greeting-probe-20261218.md)。本文只登记阶段、任务与验证，不重复设计内容。

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 0 | 真机探查与设计 | ✅ 完成（2026-12-18） | 只读探查完成，页面已还原；5 项页面细节留待 Phase 1 首批真机补验 |
| Phase 1 | CLI 只读：`boss_inbound_scan`、`boss_inbound_read` | 📋 待开发 | — |
| Phase 2 | 服务端扫描与入库：工具、来源「牛人主动」、已处理过滤 | 📋 待开发 | — |
| Phase 3 | 自动应答：话术分类「主动应答」、`boss_inbound_reply`、预留与回执 | 📋 待开发 | — |
| Phase 4 | 接入与交付：智能体指引、提示按钮、能力协商验证、打包与发布日志 | 📋 待开发 | — |

## 风险级别与流程

高风险：涉及对真实候选人的外部写动作、计费、核心工具装配。每个阶段走完整三智能体流程：开发子智能体实现并自测 → 独立测试子智能体回归 → 主控者只读 CodeReview → 提交分支。合并 master 由用户确认。

- 分支 `feat/boss-inbound-greeting`，工作区 `C:\repos\aid-work-agent-boss-inbound`，基于 origin/master `5ba94b9e9`。
- 真机（用户已登录的 BOSS Chrome）只由主控者操作。子智能体不连接真实 Chrome，只用夹具测试。
- 真机上的发送、换电话、换微信，必须先取得用户对具体牛人的明确授权。

## 环境交接

- 后端在 WSL2 `Ubuntu-22.04` 的 Docker 内执行，工作区路径 `/mnt/c/repos/aid-work-agent-boss-inbound`：
  - 集成测试：`docker compose -f docker-compose.test-db.yml run --rm -T -e QWEN_API_KEYS=local-dev-placeholder sql <测试路径> -p no:cacheprovider -q`
  - 单元测试：`docker compose -f docker-compose.dev-tools.yml run --rm -T python <测试路径> -p no:cacheprovider -q`
  - 本机镜像缺 `rfc8785`，`tests/unit/local_tools/test_plugin_operations.py`、`test_runtime_plugin_tools.py` 收集失败属环境遗留，与本次无关。
- CLI 在 `clients/boss-resume-assistant`：首次先 `npm --prefix ../shared/win32-native-input install`、`npm install`、`npm run build`。测试一律用 `bash scripts/test-bounded.sh`，不直接跑 `npm test`。不启动、不关闭用户的 Chrome。
- 前端在容器的 `frontend/` 下 `npm run build` 与组件测试。

## Phase 1：CLI 只读

先补验探查未确认的三项，结论与设计不符时先改设计再编码：

1. 职位筛选与「牛人发起」标签同时生效时的列表。
2. 会话头部 `position-name`、列表项 `source-job` 是否等于职位下拉里的职位名。
3. 列表靠下条目的滚动方式；沟通页在线简历画布的读取与拼接。

任务：

1. `ChatReadExecutor.ts` 增加导出：列表条目读取（姓名、职位、时间、未读、头像摘要、账号摘要）与牛人主动会话核验（身份四元组、牛人主动系统行、我方是否回复）。复用现有 `conversationItemNodes`、`readItemName`、`membershipAccountKey`、`avatarDigest`，不复制解析逻辑。
2. 新增沟通页职位下拉与发起方标签的选择模块：真实鼠标点击、按职位名唯一匹配、读回确认、失败时列出可选项。
3. 新增 `boss_inbound_scan`、`boss_inbound_read` 两个 operation，注册到 `operations/index.ts`、`cli/index.ts`、`cli/validate.ts`、`mcp/toolDefs.ts`。
4. 候选人引用 `boss-inbound-v1` 的签发与解析，有效期 30 分钟。
5. 测试：脱敏快照夹具，覆盖选职位、选标签、引用定位、身份不符、三种跳过、读取成功与 Esc 收尾。

验收：`bash scripts/test-bounded.sh` 通过；真机只读验证扫描与读取各成功一次，读取后浮层已关闭、页面无残留改动。

## Phase 2：服务端扫描与入库

1. `proxy_tool.py` 新增 `BossInboundScanTool`、`BossInboundReadTool`：入参校验、能力声明检查、已处理过滤、结果去 `boss_target`。legacy 与 durable 两条路径同口径（`domain_flow.execute_domain`）。
2. 入库标记：`resume_flow.process_item` 支持来源参数，`recruiting_writers.write_resume` 按入参写来源并写入 `inbound_at`，四元组无条件保存。
3. `RESUME_SOURCES` 增加 `boss_inbound`；API 文档字符串同步。
4. 前端来源「牛人主动」：类型、标签函数、列表徽章、中英文文案。
5. 测试：真实 PostgreSQL 集成测试覆盖已处理过滤、来源与 `boss_followup` 写入、识别费口径、未声明能力的提示；前端组件测试。

验收：相关集成与单元测试通过；`npm run build` 通过；只升级服务端、插件保持旧版本时，原有 BOSS 工具的测试不受影响。

## Phase 3：自动应答

1. 话术分类「主动应答」：`SCRIPT_CATEGORIES` 末尾追加，前端 `JOB_SCRIPT_CATEGORIES`、分类标签与文案同步；确认 `list_jobs` 的分类排序和「初次开场」取值不受影响。
2. CLI `boss_inbound_reply`：复用 `ChatOpenExecutor`、`ChatSendExecutor` 与 `checkFollowup`，输出分步回执，任一步未知即停。
3. 服务端 `BossInboundReplyTool`：派发前解析（来源、达标、话术、回复状态），`boss_followup.py` 增加 `_INBOUND` 条件、预留与回执，`repository` 钩子与 `original_intent` 投影同步，消息发出后写出站沟通记录。
4. 核对 `pricing.py`，回复与交换不新增价目。
5. 测试：CLI 分步回执；服务端未达标、无话术、含占位符、重复回复、`unknown` 预留、渠道回执各分支。
6. 真机写动作验证：用户指定一名牛人并明确授权后执行，核对消息原文、两项交换申请与后台记录。

## Phase 4：接入与交付

1. `subagents/recruiting-operator/SUBAGENT.md` 增加「牛人主动处理」：工具链、职位与话术一次确认、未配置话术时只筛选入库、不对未达标或已回复者发送。
2. 提示按钮「筛选主动打招呼的牛人」：`quickPrompts.ts`、`sessionGreetings.ts`、`chat` 文案与测试。
3. CLI 的 `AGENTS.md` 工具清单、插件版本号、打包日志登记。
4. 兼容验证：未声明新工具的旧插件下，原有 BOSS 功能正常，新工具给出升级提示。

## 风险与待确认

- 探查未确认的页面细节若与设计不符（尤其是组合筛选与 `position-name`），Phase 1 先更新设计文档。
- 话术分类追加后，职位详情里话术的默认分类仍是「初次开场」，自动发送只取「主动应答」的第一条，界面需让用户看得懂。
- Phase 3 的真机写动作验证依赖用户授权。未授权前该阶段只能完成单测与只读核验，进度表如实登记。

## 提交约定

每个阶段至少一次提交，提交正文末行写 `文档: docs/plans/desktop-automation/plan-boss-inbound-greeting.md`。阶段完成后先更新本文进度表，再同步 `docs/ideas.md` 的状态与一句话说明。
