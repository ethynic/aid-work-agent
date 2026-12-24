# BOSS 牛人主动打招呼处理（开发计划）

设计见 [设计文档](../../../design/recruiting/boss-inbound-greeting-design.md)，页面事实见 [真机探查](../../../research/boss-inbound-greeting-probe-20261218.md)。本文只登记阶段、任务与验证，不重复设计内容。

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 0 | 真机探查与设计 | ✅ 完成（2026-12-18） | 只读探查与 Phase 1 首批补验完成，页面已还原；剩「换电话」「换微信」点击后的文案与回执，需写动作授权后补验。结论与页面结构摘录见探查报告 |
| Phase 1 | CLI 只读：`boss_inbound_scan`、`boss_inbound_read` | ✅ 完成（2026-12-18） | `15bb32627`。相关 9 个测试文件与包内全量 100 个文件通过；真机只读验证通过（扫描回顶、已回复跳过、逐格滚动读取、浮层关闭）；CR 无 P0/P1 |
| Phase 2 | 服务端扫描与入库：工具、来源「牛人主动」、已处理过滤 | ✅ 完成（2026-12-18） | `12b46fa77`。单元、真实 PostgreSQL 集成与 durable 真实链路测试通过，恢复契约测试 49 通过，CLI 全量 100 个文件通过，前端构建通过；CR 的 P1（CLI 恢复策略缺失）已修，P2 记入「风险与待确认」 |
| Phase 3 | 自动应答：话术分类「主动应答」、`boss_inbound_reply`、预留与回执 | 🔧 进行中（换电话修复后待真机复验） | `e60e318e8`。开发、独立测试与只读 CR 完成：CLI 全量 101 个文件、服务端单元 1298、真实 PostgreSQL 集成 118（含恢复契约的逐工具入参形状校验）、durable 链路、前端构建通过。修复了 CLI 入参形状与服务端不匹配、核验不过扣费、失败后无法重试等问题。2026-12-21 用户真机实测：话术发送、换微信确认与回执正常，换电话的确认浮层没有点确定（已修复，见下方「真机验证与换电话确认修复」）；1.3.1 待真机复验 |
| Phase 4 | 接入与交付：智能体指引、提示按钮、能力协商验证、打包与发布日志 | 🔧 进行中（待部署与真机复验） | `0583049e6`。智能体指引与白名单开放、扫描结果附带话术原文、提示按钮、职位详情说明完成；独立测试与只读 CR 通过，服务端单元 1942、真实 PostgreSQL 集成 136、CLI 相关 9 个文件 198 个用例、前端构建通过。宿主静态清单经核对不需要同步。插件 1.3.0 已于 `a9431c6c6` 重新打包（批次 `AID-Work-BOSS-1.3.0-20261220-013540`，替换评审修复前的批次）：验签、原生输入模块加载、本机 Runtime 2.0.10 核验通过，打包日志已登记。插件 1.3.1（含换电话修复）基于 master `6bceb68ac` 打包，批次 `AID-Work-BOSS-1.3.1-20261222-181342`，已上架 agent2 验收通道第 31 版索引 |
| 评审修复 | 2026-12-19 评审的 4 项（话术替换、改绑职位、重复入库扣费、同名不同头像）与评审中新发现的扫描/读取恢复缺口 | ✅ 完成（2026-12-20） | `6867faed3`、`a9431c6c6`。开发两轮、独立测试与只读 CR 通过：真实 PostgreSQL 集成 156（9 个文件）、服务端单元 1308 与 621、CLI 全量 101 个文件与类型检查通过，`agent_runner_master_v1` 夹具与源码字节一致。明细见下方「评审修复」 |
| 合并 master | 同步 master、合并前验证、合并 | ✅ 完成（2026-12-21） | 先合入 origin/master `f476a9170`（无冲突）。master 候选提交（含 `3ed5c3769`）上启动检查、CLI 12 个测试文件、`tests/unit/local_tools` 1308 通过 8 跳过、`tests/unit/services/agent_runner` 625 通过、PostgreSQL 集成 18 个文件 343 通过。用户确认后合并进 master（`5f715d621`）；2026-12-22 换电话修复后经用户确认再次合并（`6bceb68ac`）；2026-12-24 无人值守调整后经用户确认第三次合并（`b4e613e0a`），合并结果上复验通过，明细见下方 Phase 5。部署、上架与真机验证待指示 |
| 真机验证与换电话确认修复 | 用户真机实测暴露换电话确认浮层不被识别，按真实结构修复 | 🔧 进行中（1.3.1 待真机复验） | 真实文案「确定与对方交换手机吗？」不在可识别列表。修复一行，用例按真实结构改写：修复前 3 个失败，修复后 31 个通过。独立验证：全量 101 个测试文件、类型检查通过，审查无 P0/P1。修复后的代码在真实打开的浮层上只读核对，能识别并算出「确定」落点。插件 1.3.1 基于 master `6bceb68ac` 打包（批次 `AID-Work-BOSS-1.3.1-20261222-181342`）：验签、原生输入模块加载、本机 Runtime 核验通过；按用户指示上架 agent2 验收通道，返回 `activated`（第 31 版索引），远端制品 SHA-256 核对通过。电话回执文案未核对，真机复验待做 |
| Phase 5 | 无人值守：开局一次问清后全自动、交换回执识别改稳健（插件 1.3.2） | 🔧 进行中（已合并 master，待部署、上架与真机） | 基于 origin/master `349090fa0` 新开分支 `feat/boss-inbound-auto-flow`（已推送，`0d9ac1f16`）。测试先行：服务端新用例修改前失败 20 个，插件失败 7 个。独立验证通过：服务端单元 2031、真实 PostgreSQL 集成 77、启动与子智能体加载、CLI 全量 101 个文件与类型检查，另补 26 个探针全过。主控者只读评审无 P0/P1。插件 1.3.2 已出包（批次 `AID-Work-BOSS-1.3.2-20261224-140239`）：验签、原生输入模块加载、本机 Runtime 核验通过，打包日志已登记，未上架。经用户确认合并进 master（`b4e613e0a`），合并结果上复验通过。部署、上架与真机验证待指示 |

## 风险级别与流程

高风险：涉及对真实候选人的外部写动作、计费、核心工具装配。每个阶段走完整三智能体流程：开发子智能体实现并自测 → 独立测试子智能体回归 → 主控者只读 CodeReview → 提交分支。合并 master 由用户确认。

- Phase 1 至换电话修复在分支 `feat/boss-inbound-greeting`（已合并 master，2026-12-22 经用户指示删除）。Phase 5 起在分支 `feat/boss-inbound-auto-flow`，工作区 `C:\repos\aid-work-agent-boss-inbound-auto`，基于 origin/master `349090fa0`。
- 真机（用户已登录的 BOSS Chrome）只由主控者操作。子智能体不连接真实 Chrome，只用夹具测试。
- 真机上的发送、换电话、换微信，必须先取得用户对本次处理的明确授权：Phase 5 起在开局提问卡里一次确认职位、分数线、达标后动作和最多处理人数；此前要求对具体牛人逐一授权。

## 环境交接

- 后端在 WSL2 `Ubuntu-22.04` 的 Docker 内执行，Phase 5 的工作区路径 `/mnt/c/repos/aid-work-agent-boss-inbound-auto`：
  - 集成测试：`docker compose -f docker-compose.test-db.yml run --rm -T -e QWEN_API_KEYS=local-dev-placeholder sql <测试路径> -p no:cacheprovider -q`
  - 单元测试：`docker compose -f docker-compose.dev-tools.yml run --rm -T python <测试路径> -p no:cacheprovider -q`
  - 本机镜像缺 `rfc8785`，`tests/unit/local_tools/test_plugin_operations.py`、`test_runtime_plugin_tools.py` 收集失败属环境遗留，与本次无关。
- CLI 在 `clients/boss-resume-assistant`：首次先在 `clients/shared` 与该目录各跑一次 `npm ci --ignore-scripts`，再 `npm run typecheck`。测试一律用 `bash scripts/test-bounded.sh`，不直接跑 `npm test`。不启动、不关闭用户的 Chrome。
- 前端在容器的 `frontend/` 下 `npm run build` 与组件测试。

## Phase 1：CLI 只读

真机补验已完成（2026-12-18），三项结论都改写进了设计与探查报告：

1. 职位与「牛人发起」标签同时生效，列表 40 条且职位一致。
2. 头部 `position-name` 是当前沟通职位，与列表项 `source-job` 相同。
3. 列表 CDP 滚轮无效，真实滚轮每格 333 像素，列表窗口化重排；在线简历画布在中间滚动位置有 1 像素裁剪差，现有 `ResumeReader` 会因此中止；浮层滚动后要用自带关闭按钮关闭。

任务：

1. `ResumeReader.matchesCanvas` 放行裁剪造成的 1 像素高度差，其余判定不变；补对应单测。
2. `ChatReadExecutor.ts` 增加导出：列表条目读取（姓名、职位、时间、未读、头像摘要、账号摘要）与牛人主动会话核验（身份四元组、牛人主动系统行、我方是否回复）。复用现有 `conversationItemNodes`、`readItemName`、`membershipAccountKey`、`avatarDigest`，不复制解析逻辑。
3. 新增沟通页选择模块：职位下拉与发起方标签的当前选择读取、按职位名唯一匹配、真实鼠标点击、读回确认、失败时列出可选项。按类名排除右上角账号区，任何情况下不点击它。
4. 新增列表逐格滚动与回顶：真实滚轮每格后重新快照并按引用重新定位，直到目标条目完整进入可视区，设格数上限；扫描前与目标不在窗口时先把列表回顶。
5. 新增点开会话后的轮询核验与浮层打开轮询：会话切换与浮层渲染都需要时间，点完立即取快照会误判。
6. 新增浮层关闭：点击浮层内 `close-btn` 并验证画布消失，失败再按 Esc；读取失败路径同样关闭。
7. 新增 `boss_inbound_scan`、`boss_inbound_read` 两个 operation，注册到 `operations/index.ts`、`cli/index.ts`、`cli/validate.ts`、`mcp/toolDefs.ts`，并同步 manifest 工具数。
8. 候选人引用 `boss-inbound-v1` 的签发与解析，有效期 30 分钟。
9. 测试：按探查报告附录的页面结构搭脱敏夹具，覆盖选职位、选标签、回顶、引用定位、逐格滚动、身份不符、三种跳过、读取成功与浮层关闭。
10. 恢复契约：两个 operation 登记 `LOCAL_RECOVERY_POLICIES`（scan 为 `page_state`，read 为 `readonly`，与 `operationClass` 一致）。Phase 1 提交时漏了这一项，Phase 2 独立测试跑恢复契约测试时发现，随 Phase 2 补齐。

验收：`bash scripts/test-bounded.sh` 通过；真机只读验证扫描与读取各成功一次，读取后浮层已关闭、页面无残留改动。

## Phase 2：服务端扫描与入库

1. `proxy_tool.py` 新增 `BossInboundScanTool`、`BossInboundReadTool`：入参校验、能力声明检查、已处理过滤、结果去 `boss_target`。legacy 与 durable 两条路径同口径（`domain_flow.execute_domain`）。
2. 入库标记：`resume_flow.process_item` 支持来源参数，`recruiting_writers.write_resume` 按入参写来源并写入 `inbound_at`，四元组无条件保存。
3. `RESUME_SOURCES` 增加 `boss_inbound`；API 文档字符串同步。
4. 前端来源「牛人主动」：类型、标签函数、列表徽章、中英文文案。
5. 测试：真实 PostgreSQL 集成测试覆盖已处理过滤、来源与 `boss_followup` 写入、识别费口径、未声明能力的提示；前端组件测试。

验收：相关集成与单元测试通过；`npm run build` 通过；只升级服务端、插件保持旧版本时，原有 BOSS 工具的测试不受影响。

开发入口（2026-12-18 核对源码）：

- 工具类沿 `BossReadChatTool` 的写法放在 `proxy_tool.py`，名字同步进 `manifest.py` 的 `LOCAL_PROXY_TOOL_NAMES` 与 `catalog.py` 的 `boss-recruiting` 工具清单。
- durable 路径：`execute` 里 `current_local_operation()` 非空时走 `domain_flow.execute_domain`。`boss_inbound_scan` 是 `run_base` 拿到结果后过滤已处理并截取 `limit`；`boss_inbound_read` 走 `domain_flow.inbound_read_result`（`run_base` 后调用 `process_item`，来源 `boss_inbound`）。阶段参数恰好是 CLI 参数：scan 只有 `job_name`，`limit` 与 `job_id` 不进阶段；read 是 `name`、`candidate_ref`、`job_name`，恢复时按同一推导重新导出。
- `prepare_resume_record_from_tool_result` 只在 `boss_target` 带 `card` 且职位一致时保留身份。牛人主动是四元组，在 `resume_flow.process_item` 扣识别费之前单独校验，入库时回填。
- `boss_inbound_read` 的 `_tool_credit_price` 与 `boss_resume_detail` 相同，按份识别费预检；`boss_inbound_scan` 免费。covered 识别费归属证明（`domain_usage.py`、`resume_model_proof.py`）把 `boss_inbound_read` 一并纳入。
- 能力声明检查照 `_declares_card_field` 的做法，按工具名查设备已验签的插件清单。
- 恢复契约：服务端工具的 `visual_recovery_policy` 与 CLI 的 `operationClass` 同名（scan `page_state`，read `readonly`）。`tests/integration/test_boss_recovery_producer_contract.py` 只在 CLI 已构建的工作区里运行，其中 `HOST_ONLY_DECLARED` 显式登记了既有的两个不进该契约的名字（`boss_followup_batch`、`boss_recovery_probe`）。

## Phase 3：自动应答

1. 话术分类「主动应答」：`SCRIPT_CATEGORIES` 末尾追加，前端 `JOB_SCRIPT_CATEGORIES`、分类标签与文案同步；确认 `list_jobs` 的分类排序和「初次开场」取值不受影响。
2. CLI `boss_inbound_reply`：复用 `ChatOpenExecutor`、`ChatSendExecutor` 与 `checkFollowup`，输出分步回执，任一步未知即停。
3. 服务端 `BossInboundReplyTool`：派发前解析（来源、达标、话术、回复状态），`boss_followup.py` 增加 `_INBOUND` 条件、预留与回执，`repository` 钩子与 `original_intent` 投影同步，消息发出后写出站沟通记录。
4. 核对 `pricing.py`，回复与交换不新增价目。
5. 测试：CLI 分步回执；服务端未达标、无话术、含占位符、重复回复、`unknown` 预留、渠道回执各分支。
6. 真机写动作验证：用户指定一名牛人并明确授权后执行，核对消息原文、两项交换申请与后台记录。

开发结论（2026-12-18 核对）：

- CLI 的 MCP 工具定义（`mcp/toolDefs.ts`）里 `boss_inbound_reply` 的入参形状必须是服务端下发的形状，即 `followup`、`message`、`exchange`。Runtime 把调用参数原样交给 MCP 工具，形状不符时在入口被拒，直接调 operation 的测试覆盖不到这一层。恢复契约测试新增逐工具的入参形状校验，已对全部生产者生效。
- 消息没有发出的调用不收费、记为未发送、可以直接重试：包括 CLI 核验不过（我方已回复或非牛人主动），也包括设备领取后在输入前失败。两种回执都是 `effect = none`。
- 消息已确认发出、后续步骤失败时，按回执里的 `confirmed_items` 记为已回复并写出站沟通记录，做法与招呼跟进一致。
- 话术在下发时解析并固化进已绑定的调用，之后修改话术不影响进行中的这次调用。话术超过 2000 字或含占位符时在派发前拒绝。

## Phase 4：接入与交付

1. `subagents/recruiting-operator/SUBAGENT.md` 增加「牛人主动处理」：工具链、职位与话术一次确认、未配置话术时只筛选入库、不对未达标或已回复者发送。
2. 提示按钮「筛选主动打招呼的牛人」：`quickPrompts.ts`、`sessionGreetings.ts`、`chat` 文案与测试。
3. CLI 的 `AGENTS.md` 工具清单、插件版本号、打包日志登记。
4. 核对 Runtime 宿主侧工具清单：`clients/shared/local-tool-host-core/src/legacy/providers.ts` 的 `BOSS_TOOLS` 与 `tests/pluginDeclaration.test.mjs`、`clients/agent-tool-runtime/tests/providers.test.ts` 是否需要同步新工具（商店插件以自己的签名声明为准，开发时先核对再决定是否改动）。
5. 白名单开放后移除 `tests/unit/tools/test_local_tool_auto_assembly.py` 对 `boss_inbound_scan`、`boss_inbound_read` 的豁免，并同步 `tests/unit/test_agent_local_tool_registration.py` 的 `BOSS_TOOLS` 集合。
6. 兼容验证：未声明新工具的旧插件下，原有 BOSS 功能正常，新工具给出升级提示。
7. 职位详情的「主动应答」分组补一句说明：牛人主动打招呼且评分达标时，自动原样发送本分类排序第一条，不支持占位符；中英文文案，检查窄屏。

开发结论（2026-12-18 核对）：

- Runtime 宿主的静态清单（`clients/shared/local-tool-host-core/src/legacy/providers.ts` 的 `BOSS_TOOLS`）不需要同步。三个牛人主动工具的派发只认设备已验签的商店插件声明（`_declares_inbound_tool` → `load_device_tools`），遗留直配 entry 按契约不参与声明；带商店插件的 Runtime 按签名清单派生，不读这份静态清单。新功能需要安装 1.3.0 的 BOSS 插件包，Runtime 不需要为此改动。
- 提示按钮：工具栏快捷按钮来自前端静态映射，新建与已有会话都显示；空态问候按「租户实例覆盖 > 静态配置 > 服务端生成」取值，定制过问候的租户实例按定制显示，服务端没有需要同步的固定文案。
- recruiting-operator 的工具清单与指引变化会改变档案指纹。部署前已创建、仍在进行中的招聘任务，恢复时会被既有机制以 `RECOVERY_PROFILE_CHANGED` 拒绝，与此前两次 SUBAGENT 变更同一先例。发布时避开进行中的招聘任务。
- 提示按钮与职位详情说明的窄屏观感没有实际查看（容器内无法登录查看）。按钮容器是 `flex-wrap`，说明是一行次要文字。
- CLI 的 `AGENTS.md` 没有逐个工具的清单（只有分层说明和一条历史基线备注），不需要随新工具同步。
- 插件 1.3.0 没有上架 agent2，由含换电话修复的 1.3.1 替代（2026-12-22 上架）。两版的验包都只核验了本机 Runtime，`build-info.json` 里 `bossBusiness` 为 `not_run`。真实业务调用与真机写动作留待授权后验证。
- 合并前把关（2026-12-19）：与 `feat/resume-library-visibility` 试合并无冲突，双方都改过 `proxy_tool.py`、`domain_flow.py`、`recruiting_operator.py`、`recruiting_job_service.py`、`recruiting_resume_service.py`。组合状态上 PostgreSQL 集成 279 通过、CLI 相关 7 个测试文件通过，在临时工作区验证后已删除。
- 合并前把关（2026-12-20，评审修复后）：与 `feat/resume-library-visibility` 试合并仍无冲突。组合状态（本分支 `a9431c6c6` + 可见性分支代码）上 CLI 12 个测试文件通过、`tests/unit/local_tools` 1308 通过 8 跳过、`tests/unit/services/agent_runner` 621 通过、PostgreSQL 集成 17 个文件 340 通过。首轮 1 个失败不是本分支的问题：可见性分支的图片权限修复让 master 既有用例（匿名下载简历图片）失效，已在可见性分支调整为带身份下载（`22b471a50`），同步后复跑 4 个相关文件 25 通过。临时工作区验证后已删除。
- 合并前把关（2026-12-21，合并 master）：两个分支各合入 origin/master `f476a9170`（无冲突）。master 候选提交（含 `3ed5c3769`）上启动检查通过，CLI 12 个测试文件、`tests/unit/local_tools` 1308 通过 8 跳过、`tests/unit/services/agent_runner` 625 通过、`tests/unit/test_message_wire_replay.py` 12 通过、PostgreSQL 集成 18 个文件 343 通过。master 当日新增的 `tests/unit/wecom_conversation/test_proxy_prepared.py` 在本机两个镜像里都因缺 `rfc8785` 无法收集（环境遗留，与本分支无关），未计入通过范围。用户确认后合并进 master；部署与真机写动作验证仍待指示。
- 合并前把关（2026-12-22，换电话修复）：分支尖端 `80639be5a` 合并进 master `ac83c318f` 无冲突，合并结果的 `clients/boss-resume-assistant` 与打包目录和已验证的分支尖端逐字节一致，服务端代码没有变化，未重跑服务端测试。合并提交 `6bceb68ac`，已推送。

## Phase 5：无人值守处理与交换回执识别（2026-12-24）

用户测试（2026-12-24，agent2）暴露三件事：达标后智能体再问「要不要回复并交换」，人不在时流程卡住；电话申请成功后页面提示「请求交换联系方式已发送」，插件认不出，渠道报结果未知并中断后续处理；开局没有让用户选分数线。处理改为开局一次问清、之后全自动，详见[设计文档](../../../design/recruiting/boss-inbound-greeting-design.md)的「2026-12-24 无人值守调整」。

任务：

1. 指引：`SUBAGENT.md`「牛人主动处理」改为开局一张提问卡（职位、达标分数线、未配置时的话术、达标后怎么处理、本次最多处理几人），之后不提问；渠道结果未知时先只读复核再继续，复核后仍未发出或仍不确定的连续 2 人即停止回复。同步 `agent_runner_master_v1` 夹具。
2. `boss_jobs_list` 每个在招职位附带 `inbound_reply_script`（话术原文与指纹），提问前就能展示话术。
3. `boss_inbound_scan` 可带 `reply_script_content`（职位未配置话术时使用用户填写的，仅本次有效）。
4. `boss_inbound_reply` 增加可选 `min_score`（本轮分数线）与 `script_content`（带回开局确认的话术，服务端按指纹核对，职位话术中途修改不影响本轮）；两个入参缺省时行为不变。
5. 插件 1.3.2：交换回执改为「点击前记系统提示基线，点确定后看新增提示，再按关键词分类」，确认浮层题干改关键词匹配；认不出的提示写本机日志。
6. 打包 1.3.2 并登记打包日志；服务端部署与插件上架等用户指示。

验收：服务端单元、真实 PostgreSQL 集成（含两个新入参的恢复契约）与 CLI 全量通过；独立测试与只读 CR 无 P0/P1。真机上跑一次牛人主动处理：只在开局提问一次，电话渠道报已申请。

开发与评审（2026-12-24）：

- 开发：服务端子智能体与插件子智能体并行，文件互不重叠。测试先行：服务端新用例修改前 20 个失败、修改后通过；插件新用例修改前 7 个失败（6 加 1），修改后定向、全量与类型检查通过。
- 评审修复：指引原先让回复带回扫描返回的话术，而提问卡展示的是职位库查询里的那一份，用户作答前同事改了职位话术时发出去的就不是用户看过的版本，改为带回提问卡里展示的那一份；插件未发出词补「未成功」，分类改为未发出词优先。
- 独立验证：`tests/unit/local_tools` 1363、工具装配与注册 18、`tests/unit/services/agent_runner` 625（容器退出码 87 为既有遗留）、子智能体身份与注册 25；真实 PostgreSQL 集成 4 个相关文件 77，加 6 个相邻引用文件；应用导入与 23 个子智能体加载；CLI 定向、全量 101 个文件、类型检查。探针 26 个全过：分数线边界、未评分、首尾空白指纹、改绑职位拒绝、派发前拒绝不建调用、跨租户话术隔离、回执分类与系统行识别。
- 既有失败，不计入本轮：`test_automatic_local_recovery.py` 的 `later-model-failure` 参数组（仓库已在别的计划文档记录，与本轮改动零交集，隔离重跑仍复现）；`page-click-experiment.test.js` 全量时偶发失败、隔离重跑通过（CLI `AGENTS.md` 第 5 节基线预存）。
- 评审遗留（P2，不阻断）：插件的未发出词表偏泛（「无法」「限制」「上限」「频繁」），点确定后若出现含这些词但与交换无关的系统提示，会记为未发出，不会误报成功也不重试，待真机观察后收紧；新增提示按条数基线切分，长会话若因懒加载减少历史行会认不出而报未知；回复工具在带回话术路径上先核对指纹再查正文规则，实际链路走不到；只在只读复核里确认成功的渠道，简历库里的状态仍为未知。
- 合并前把关（2026-12-24）：master 自分支基点前进 22 个提交，均为微信 RPA、通知与巡检文档，与本分支只在 `docs/ideas.md` 同文件不同行，合并无冲突。合并结果上复验：服务端单元 1410、真实 PostgreSQL 集成 77、应用导入与 23 个子智能体加载通过；`clients/` 与已验证的分支尖端逐字节一致，插件测试结果沿用。
- 未验证：真机页面（回执与浮层识别只验证了夹具和纯函数）、开局提问卡的实际交互。

## 评审修复（2026-12-19 评审，2026-12-20 修复）

CodeReview 在牛人主动链路上报 4 个问题，本轮逐条修复（测试先行，服务端 + durable + CLI）：

1. **用户确认的话术可能被替换（P1）**：扫描只返回话术原文，回复时只凭 `resume_id` 重新取首条话术，同事编辑正文或调整排序后会把改动后的话术当作用户确认的发出。修复：`reply_script` 增加 `token = sha256(规范 job_id + '\n' + strip 正文)`；`boss_inbound_reply` 模型入参增加必填 `script_token`，派发前与当前首条话术重算的指纹比对，失配返回 `REPLY_SCRIPT_CHANGED`（effect none、不建 invocation、不预留、不扣费，只暂停这份简历），提示重新扫描、重新展示话术并重新取得同意。token 不进 CLI 入参（`{followup, message, exchange}` 形状不变，恢复契约测试仍过）；恢复语义新增 `boss_followup.intent_matches`，比对前剔除 `script_token`，`overlay_flow.poll_operation` 与 `local_recovery` 两处改走它，避免误判 `LOCAL_PHASE_INTENT_CHANGED`。智能体指引与夹具副本同步，夹具 `provenance.json` 的 `commit` 补记为 `6867faed3`（提交 `a9431c6c6`）。
2. **简历改绑职位后会把 B 岗话术发给 A 岗候选人（P1）**：PATCH 改绑只更新 `job_id/job_name`，`match_status` 与 `boss_target`（A 岗会话）原样保留，回复时用旧达标结果 + B 岗话术 + A 岗会话派发。修复：`resolve_inbound` 依据「职位名租户内唯一、改绑回填 canonical job_name」判定 `boss_target->>'job' ≠ job_name` 时返回 `job_mismatch`，派发前以 `REPLY_NOT_ALLOWED` 拒绝（文案提示核对简历）；`_reserve_inbound_reply` 的加锁 SELECT 增加 `AND job_name=boss_target->>'job'`（与 `_BOUND` 同一做法），解析通过后、入队前被改绑也抛 `STOP`。扫描过滤（`filter_processed_targets`）不改。
3. **旧名单可重复入库并重复扣识别费（P1）**：扫描只在结果里过滤已处理，30 分钟内从另一份名单再发一次 `boss_inbound_read` 会再识别、再扣费、再插一行。修复：`boss_followup.find_stored_inbound`（四元组全等、排除本次 invocation、取最新一条），legacy 与 durable 在识别前、扣费前各查一次，命中直接返回既有摘要 `already_stored=True`；排除本次 invocation 保证同一调用恢复重入（insert 已提交、match 未提交）不会把自己刚入库的行当成重复提前返回，match 照常补齐。首次失败未入库时查不到行，照常识别计费入库。不加迁移、不加唯一索引；并发靠「处理前查重 + 计费前复查」把窗口压到最小，残余窗口登记为遗留风险。
4. **同名不同头像能唯一定位却在点击后被拒（P2，CLI）**：定位按引用/四元组唯一命中，但 `inspectInbound` 复用的 `greetingIdentity` 按「同名必须唯一」抛错，read/reply 都在点击一次后报 `UI_CHANGED`，发送后的交换核验同因失败。修复：`greetingIdentity` 增加可选 inbound 模式——同名条目按 `source-job` + 头像摘要收窄，恰好一条才通过；四元组完全重复、收窄后 0 条、点开选中的不是目标、头部姓名/职位不符、账号不符仍安全退出（不点击不输入不发送，`opener.open` 之后仍核验选中项与头部）；旧跟进（我发起）保持「同名必须唯一」不变。`inspectInbound` 与 `boss_inbound_reply` 的 `checkFollowup` 传 inbound 模式，`boss_inbound_scan`/`boss_inbound_read`/旧跟进调用点不变。

测试（先写后改，服务端修复前 11 个用例失败已核实；CLI 同名 read 用例在实现回退版下以「目标姓名重名或原职位、头像不符」失败已核实）：`tests/integration/test_boss_inbound_tool.py`（含同一 invocation 两次 `process_item` 的真实库重入用例：阶段复用、识别费只记一次、match 可补齐）、`test_boss_inbound_reply_tool.py`、`tests/integration/agent_runner_service/test_local_inbound_flow.py`（回复带 token、改绑拒绝、两次独立 invocation 只入库计费一次）、`tests/unit/local_tools/test_boss_inbound_reply_tool.py`（intent_matches 与新入参契约）、CLI `tests/inbound-read.test.ts`、`tests/boss-inbound-reply.test.ts`（同名命中、选错对象与头部职位不符安全退出）。

**评审中新发现并修复的缺口（第二轮回炉，2026-12-19）**：`boss_inbound_scan` / `boss_inbound_read` 跨 attempt 的 durable 恢复预检（`LocalRecoveryProof.can_restore` → `original_intent`）会把模型入参（`job_id/limit/name/candidate_ref`）与已绑定调用的阶段参数（`job_name/...`，经 `derive_phase_arguments` 从模型入参转换而来）直接比较，恒不等 → resume 控制被 `LOCAL_PHASE_INTENT_CHANGED` 拒绝。触发条件：这两个工具的 durable 调用所在 attempt 中断（进程被杀或租约过期）后发起恢复；影响：牛人主动扫描/读取的 durable 调用一旦中断即无法恢复，runner 停在 interrupted。属本分支 Phase 1/2 遗留（两个工具只在本分支，此前没有跨 attempt 恢复测试，第一轮评审修复新写用例时暴露）。修复：`BossInboundToolBase` 抽出同步类方法 `resolve_phase_arguments(cls, tenant_id, args)`（模型入参 → 阶段参数的同步核心推导，`derive_phase_arguments` 改为经 `asyncio.to_thread` 调它，行为不变）；`can_restore` 仅对这两个类先用同一推导把模型入参换算成阶段参数再走 `intent_matches`，`ValueError`（职位不存在/非本租户）按既有写法转 `LOCAL_PHASE_INTENT_CHANGED`，其余工具路径不变。第二段：意图比对放行后，read 的恢复仍被 `RECOVERY_TOOL_VERIFICATION_REQUIRED` 拒绝，原因是 `domain_recovery.validate_domain_phases` 的 domain 工具元组只有 5 个老工具，read 的 `resume.*` 阶段被当成非领域分支；修复为把 `BossInboundReadTool` 并入该元组（与 `boss_resume_detail` 走同一套阶段校验），scan 没有领域阶段，走既有的空集分支。测试（先写后改，修复前 scan/read 两个恢复用例以恢复被拒失败已核实）：`test_local_inbound_flow.py` 的 `test_actual_inbound_scan_recovers_after_interrupt`（scan 中断后恢复接续原调用）、`test_actual_inbound_read_resumes_match_after_insert_committed`（read 的 insert 提交后恢复补齐 match，第一轮撤下后加回）、
`test_actual_inbound_scan_resume_rejected_when_job_resolves_to_another_name`（反例：中断后职位改名，恢复时重导出另一职位名 → resume 控制被 `LOCAL_PHASE_INTENT_CHANGED` 拒绝，runner 停在 interrupted、不新派发）。

**第二轮回炉其他结论（2026-12-19）**：`resolve_inbound` 只在简历已关联职位（`job_name` 非空）且与原会话职位不一致时判 `job_mismatch`；`job_name` 为空（未关联/清除关联）继续走派发前既有的「未关联职位」拒绝（避免把清除关联误报成「可能改绑过职位」），用例 `test_unbound_resume_still_rejected_without_job` 改为构造 `PATCH job_id=''` 清除关联的行并断言「未关联职位」文案。设计文档 §6.1/§6.4 已写明「`script_token` 只是服务端派发前校验、不进 CLI 入参与已绑定调用；恢复比对经 `intent_matches` 剔除 `script_token`」。

## 真机验证与换电话确认修复（2026-12-21 至 2026-12-22）

用户真机实测（2026-12-21）牛人主动回复：话术发送正常；换微信的确认浮层被识别并点了确定，对话出现系统回执「请求交换微信已发送」；换电话的确认浮层弹出后没有点确定，电话渠道失败。

**根因**：`inspectGreeting` 对确认浮层的文案按渠道精确匹配，电话只接受「确定与对方交换电话／手机号／手机号码吗？」，这三种写法是 2026-12-15 未核对的推测。只读抓取真实页面（2026-12-22，用户手动点开浮层、未点确定）：文案是「确定与对方交换手机吗？」，嵌在 `.exchange-tooltip > .text > span.phone-tip`，主按钮仍是 `.btn-box .boss-btn-primary` 的「确定」，其余结构与换微信一致。文案不匹配时函数不返回确认落点，`checkFollowup` 轮询 6 次后抛 `EXECUTION_UNKNOWN`，浮层留在页面上。

**修复**：`ChatReadExecutor.ts` 的电话文案列表加入「手机」（原三种写法保留）；`tests/greeting-followup.test.ts` 与 `tests/boss-inbound-reply.test.ts` 的电话浮层改为真实结构（文案「手机」、嵌套 `span.phone-tip`），并补上同组常驻的隐藏「求简历」确认浮层（按钮同样是取消和确定），断言只点电话浮层的确定、且必须出现本渠道回执才算成功；插件源码版本升到 1.3.1。

**验证**：按真实结构改写用例后、修复前，两个文件 31 个用例里 3 个失败（电话渠道结果 unknown）；修复后 31 个通过。独立验证（测试加只读审查）：两个文件 31 通过、全量 101 个测试文件通过、类型检查 0 错误，未发现 P0/P1。真机只读核对：用修复后的代码对真实打开的电话浮层取快照，`inspectGreeting` 返回了确认落点（遮挡与视口检查通过），没有点击。

**遗留**：点确定之后的电话回执文案当时没有在真机核对。2026-12-24 用户测试确认真实文案是「请求交换联系方式已发送」，不在代码接受的 9 种写法里，申请已发出但渠道报结果未知；识别规则在 Phase 5 改为以新增系统提示为准（插件 1.3.2）。1.3.1 已于 2026-12-22 上架 agent2 验收通道。页面结构记录见[原生 CDP 设计](../../../design/recruiting/boss-resume-assistant-native-cdp-design.md) 10.9.1 节。

## 风险与待确认

- 列表窗口化重排与画布 1 像素裁剪差已在开发后真机复验：列表滚下后扫描会回顶，读完靠下条目后读靠上的已回复会话会回顶并跳过，读取后浮层已关闭。执行途中页面缩放被改成 90% 时输入守卫拒绝一次，重新调用成功，详见探查报告。
- `BossInboundReadTool._execute_legacy` 与 `BossResumeDetailTool._execute_legacy` 重复了「评估 → 扣费 → 入库 → 摘要」约百行，两处都要改时容易漏改，待后续抽成公共函数。
- `_row_to_resume` 对外不返回 `boss_followup` 里的 `inbound_at`、`inbound_invocation`（库内完整）。Phase 3 的回复判定直接读库，不受影响；后台需要展示处理记录时再放开。
- CLI 判断「我方已回复」只认带文字的我方消息。只发过图片或卡片的会话会被当作未回复；Phase 3 的自动回复在发送前会再核验一次，核验不过不发送、不扣费。
- 失败结果不计费是既有口径，牛人主动回复沿用：消息已发出但后续步骤失败的那一次不收费。
- durable 路径的扫描、读取、回复各有真实链路测试（`tests/integration/agent_runner_service/test_local_inbound_flow.py`）；已处理过滤与截取的分支由 legacy 集成测试覆盖。
- 职位详情里话术的默认分类仍是「初次开场」，自动发送只取「主动应答」排序第一条，分组标题下已有一行说明。
- 真机写动作：2026-12-21 用户实测了话术发送、换微信、换电话三步，前两步正常；换电话的确认浮层在插件 1.3.1 修复。2026-12-24 用户实测确认浮层已能点确定、电话申请已发出，但成功提示「请求交换联系方式已发送」没被识别，渠道报结果未知（Phase 5 修复）。
- 开局一次授权后本轮全自动发送：授权范围由提问卡界定（职位、分数线、达标后动作、最多处理人数），不跨对话；用户跳过或没有作答时只筛选入库。只在只读复核里确认成功的渠道，简历库里的渠道状态仍显示未知。
- `tests/integration/agent_runner_service` 全目录在本机有 46 个失败和 6 个错误，分布在 23 个文件。已在 `origin/master`（`ab755e2e9`）的独立工作区跑同样这 23 个文件核对：失败数与逐文件分布完全一致，属既有问题（runner 表迁移一致性、微信注册夹具、心跳类用例等），与本分支无关。这些文件不计入本任务的通过范围。
- `tests/unit/services/agent_runner` 全目录在本机 pytest 全部通过，但进程退出码是 87：`usage_context.py` 的既有退出守卫在解释器退出时调用 `os._exit(87)`，`origin/master` 上同样如此。判断结果看 pytest 汇总行，不要把这个退出码当成失败去追。
- 读取入库查重的并发残余窗口：两个独立的 `boss_inbound_read` 对同一身份四元组并发执行，且都通过了各自的「计费前复查」时，仍可能入库两行、扣两次识别费。本次按「处理前查重 + 计费前复查」把窗口压到「查重 → 计费 → 入库提交」之间，没有加数据库迁移或唯一索引；要彻底消除需要唯一约束加冲突转 `already_stored` 的失败语义设计，留待后续决定。
- `tests/unit/tools` 全目录在本机容器内有 56 个失败，分布在 8 个文件（表快照缓存、景点搜索封面图、Excel 模板 AI 等，均与招聘无关）。已在 `origin/master`（`93b9cb203`）同环境核对，失败清单逐条一致，属既有问题。本任务相关的 `test_local_tool_auto_assembly.py` 通过；此前登记的单元通过数只覆盖 `local_tools` 与该文件。

## 提交约定

每个阶段至少一次提交，提交正文末行写 `文档: docs/plans/desktop-automation/plan-boss-inbound-greeting.md`。阶段完成后先更新本文进度表，再同步 `docs/ideas.md` 的状态与一句话说明。
