# 开发计划：企业微信会话每日总结工作台与专属定时配置

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|---|---|---|---|
| D0 | 逐项确认设计、更新原设计和建立本计划 | ✅ 完成（2026-11-04） | 独立评审问题已修，最终只读复核无阻断；仅文档 |
| D1 | 本地会话目录与独立添加、Agent 自动纳入 | ✅ 完成（2026-11-04） | 主控评审放行；独测与 CR 无阻断；真实 PG/真机及加密整链缺口留 D5 |
| D2 | 单一专属计划、通用任务排除与配额 | ✅ 完成（2026-11-04） | 主控评审放行；2.14 契约、独测 225＋22＋5 项通过、11 项跳过；真实 PG/真机留 D5 |
| D3 | 逐会话执行记录、API 与报告查询 | ✅ 完成（2026-11-04） | 主控评审放行；2.15 契约、旧工具清单断言已修、独测/CR 通过；真实 PG/真机留 D5 |
| D4 | 每日总结页面及配置抽屉 | ✅ 完成（2026-11-05） | 主控复评放行；独测前端 34 项、目录 API 5 项通过，CR 无阻断；真实链路留 D5 |
| D5 | 独立测试、CodeReview 与本地联调 | 🔧 进行中 | 手动日报路由已本地修复；待 agent2 复测、真实 PG 和旧客户机组合验收 |
| D6 | 日报内容精简与总结卡片排版 | ✅ 完成（2026-11-05） | 后端全量 40 项及最终定向 4 项、前端 26 项、构建和双视口实拍通过；独立审查无阻断，真机文风留 D5 |
| D7 | 概览与待跟进改为编号列表 | ✅ 完成（2026-11-05） | 前端 26 项、构建及双视口实拍通过；后端初跑 40/41，修正测试辅助函数后受影响 3 项通过；独立复核无阻断 |
| D8 | 手动日报内部会话退出 Web 聊天列表 | ✅ 完成（2026-11-05） | 独测 16 项通过、审查无阻断；待 agent2 发布后验证侧栏，未部署 |
| D9 | 目录名称与自动聊天配置导航 | ✅ 完成（2026-12-02） | 独测 Web 81 项、目录 6 项及 Web 构建通过；日期竞态与 HTTP 409 探针由红转绿，主控 CR 通过 |
| D10 | 日报模型输出表示差异归一（`WECOM_SUMMARY_INVALID` 修复） | ✅ 完成（2026-12-22） | 目标文件 47 passed、目录回归 596 passed；真实模型复跑 24 次运行 0 失败；独立测试与只读审查无 P0–P2，3 条建议已采纳。未合并 master，未部署 |

## D9 目录名称与自动聊天配置导航（2026-12-02）

按已有 `/directory` 返回的会话 ID 匹配可见日报，找到全部可见名称、目录翻页结束或游标重复时停止。目录请求与日报加载、生成及配置操作分离，执行轮询沿原日报查询。测试覆盖直接进入每日总结、同名不同会话、旧设备或目录失败、跨页来源变化及两个语言的导航文案。

切换日期或重新加载报表范围时立即使在途目录结果失效；报表成功返回后才查当前范围。回归用例让今日目录先于昨日报表返回，验证加载期间的标签与最终报表名称均正确。HTTP 接缝覆盖目录实际返回的 `code` 及兼容的 `error_code`，以便页面识别续页中的账号或源库变化。

设计依据：[企业微信会话旁路日志、查询与按日日报设计](../design/wecom/wecom-conversation-operations-design.md)。原旁路日志、日期读取及初版页面的实施记录仍见[原计划](plan-wecom-conversation-operations.md)；本计划只追踪 2026-11-04 逐项确认的新开发内容。开发时先核对[Runner / Desktop / Runtime 共同契约](../system/runner-desktop-runtime-integration-contract.md)与仓库相关后端、前端、测试、数据库规则。文档完成不代表功能已实现、提交、部署或真机验收。

## 1. 成功标准与范围

1. 用户不设置计划也能从今日页选择已登记会话，点击“更新对话总结”；每个会话独立生成并即时显示一份当日报告，失败的会话保留旧报告并给出原因。昨日和自选历史日期只读。
2. 智能体成功定位监控目标后，空会话也自动进入每日总结；用户可通过添加弹窗独立选择当前企微账号的单聊/群聊。登记不触发自动补录或总结，停止监控不自动移除。
3. 每用户仅一个企微日报计划，只在每日总结页配置、暂停/恢复。默认总结昨天、北京时间每天 02:00；总结今天可设 1–24 小时整数间隔。手动范围与定时范围独立，定时“全部”在每次到期时动态展开。
4. 专属标记 `[wecom-conversation:daily]` 位于后端通用排除列表，通用任务列表/统计/激活数/编辑入口统一排除；不影响 Scheduler 派发、Runner 计费与已交付 BOSS 能力。
5. 手动和定时每次触发均有执行 ID、目标范围快照和逐会话开始/完成/失败/未执行事实；可查看时间、阶段、原因、错误码并复制一行最小诊断信息。运行互不打断；较旧快照不能覆盖较新成功报告。

不做跨会话合并报告、Agent 对话内计划管理、首次纳入自动补录、多个企微计划、设备选择器、周/月频率、模型/提示词配置、新采集守护进程、新失败业务表或附件原件能力。

## 2. 开发前共同检查点

- 代码事实基线：现有 `wecom_business_flow.py` 逐会话处理、`bs_wecom_daily_summaries` 按日期/会话 UPSERT；现有结果 checkpoint 只在整轮尾部记录、手动 API 限 50 ID、报告日期查询限 500 行、Agent Skill 可建多个计划且首录会建补录任务。实施以当前代码为准，旧文档完成记录不等于本轮完成。
- 会话目录能力涉及 CLI、Runtime 工具注册和云端消费。实施前在共同契约登记请求/结果 schema、错误码、版本/能力识别、唯一写入者、调用身份、设备绑定、超时/取消与生产消费样例；确认不修改 Device wire 或已交付客户端基础语义。缺目录命令只使添加弹窗提示安装最新版 Runtime 和 CLI。
- 明确用户选定设备与企微账号绑定：页面不提供设备切换，任务受理时固化来源；无有效选定设备、目录账号改变、混入其他账号会话时明确报错，账号在执行中改变则停止整次执行。不得按名称重绑或借另一个设备继续。
- 开发前检查工作区与原计划状态，保留本任务外改动。非平凡代码开发按项目开发流程进行独立测试和 CodeReview；阶段完成后先更新本计划进度，再同步 `docs/ideas.md`。

## 3. D1：会话目录、登记与 Agent 纳入

1. 在 CLI 本地会话库查询中增加页面专用只读目录：当前账号、关键词、分页游标、有界页大小；返回稳定会话标识、名称、类型、可确认的平台及同名标记，覆盖有消息和无消息的单聊/群聊。真实头像 URL 可得才带；同名且无头像时按稳定 ID 按需取最近 3 条有界消息，空会话回空预览。目录/预览不能推进监控 cursor。
2. 沿原 Runner 本地调用、Runtime 工具通路与现有设备授权暴露页面专用结果，不放入 Agent 模型可见工具集合、不新增 Device API 或本地服务。后端提供目录/预览及批量添加接口；添加时校验租户/用户、来源账号、选定设备与稳定 locator，幂等写 `bs_wecom_conversations`，已加入项标记但不重复创建。
3. 在 Agent 原读取成功且目标稳定定位的受理接点自动登记范围，覆盖无消息、未回复的会话。单读沿现有稳定 session；显式多目标 `wecom_read_sessions` 需加性返回已成功定位目标的有界稳定 locator 元数据（含空会话），服务器不能只从有消息的 `sessions`、名称或 cursor 猜范围。未显式指定目标的全账号批读扫描不自动纳入所有会话。区分 Agent 监控读取与页面目录/预览、日报读取，避免浏览候选时误登记。保留成功读取/发送的旁路日志；删除 Agent Skill 的 `setup-daily-report` 引导及首次纳入自动补录提交。

**验证**：空单聊/群聊可添加；同名不会按名称合并；Agent 只定位未回复也自动出现；目录预览不误纳入；重复添加幂等；账号/设备/用户隔离；缺目录能力与本地库错误可读；原 BOSS 与既有企微读/发路径回归。

### D1 实施与验证记录（2026-11-04，主控评审放行）

- CLI 本地库新增页面专用目录、按需预览和批量稳定 ID 核验；显式批读加性返回包含空目标的 `resolved_targets`。Runtime 按实际 MCP schema 上报可选目录能力，服务端只在选定设备已上报该能力时派发。目录不进入 Agent 模型工具集，不推进监控 cursor。
- 企微专用 API 提供目录、预览及批量添加。超过 50 个目标分批核验，全部批次通过后单事务登记；同账号会话不按名称合并，来源设备冲突拒绝改绑。Agent 已接受的显式读取结果自动登记目标，未指定目标的全账号批读、日报日期读与页面目录不登记。移除 Agent Skill 建日报计划引导和首次纳入自动补录提交；保留原读发旁路日志，并按 invocation 来源设备过滤已有范围。
- 实施中独立 CR 发现并修复旧设备目录能力误派发、50 个空目标结果超限、预览正文传输未限界、大目录 SQLite 参数超限、合法 Unicode 批量核验输入超限及跨设备静默改绑/混日志。最终独立 CR 无阻断。
- 独立测试：后端目录 API、日志回调和代理工具 37 项及目录服务模拟事务回滚 1 项通过；CLI Python 目录 6 项、原批读 17 项、50 空目标结果/续页 1 项、CLI manifest 6 项、Runtime 能力/Provider 25 项通过；CLI 与 Runtime `npm run build:main` 通过。均为当前工作区代码，未提交或部署。模拟事务测试只证明回滚控制流；真实 PostgreSQL 事务/并发、配套 Runtime＋CLI 真机账号切换及已交付旧 BOSS 包的服务端单独升级组合未验。
- `business-sessions.test.js` 合成加密整链 10 项未通过：9 个原用例和 1 个新增用例都在业务查询前因本机 PyCryptodome `_cpuid_c` 原生模块初始化失败；未安装依赖，不能计为功能通过。真机未读、未发送、未修改监控。

## 4. D2：专属计划与调度

1. 定时任务后端集中定义专属标记排除列表，当前含 `[wecom-conversation:daily]`；通用 API/Agent 工具列表、统计、激活数量的创建与恢复检查共用该规则。通用创建/任务定义更新拒绝写入任何保留标记，只有企微专用受信入口可写该标记；防止普通任务伪装成配额豁免计划或进入企微执行分支。通用 API 与 `manage_scheduled_task` 按已知 task_id 取得任务后统一守卫全部查看和变更动作（含通知规则、编辑、暂停/恢复、触发、删除），防止绕过列表过滤或改掉标记；专属计划仍正常派发。
2. 企微专用配置 API 在租户/用户范围内保证至多一条计划，包括已暂停计划；配置在原 `scheduled_tasks` 行及既有会话范围上维护，不新建业务表。创建/恢复不占普通任务激活名额。删除 Agent 自动创建、配置匹配/拆多计划逻辑；用户可在企微页创建、更新、暂停/恢复。
3. 计划目标日期为昨天时仅每日固定时刻，缺省 Asia/Shanghai 02:00；目标日期为今天时仅 1–24 整数小时间隔，首次到期为保存后完整 N 小时。动态全部在 Scheduler 接受本次 Runner 前展开当时已登记同账号/设备会话，把稳定 conversation_ids 与业务日期写入受信描述；执行只消费该快照，不在排队后重新按 `daily_plan_task_id` 查询。自选范围同样在受理时冻结；空范围不得派发成功假报告。

**验证**：普通激活名额已满仍可建唯一企微计划；企微计划不使普通任务创建/恢复触顶；通用创建/定义更新注入保留前缀被拒；侧栏和通用工具看不到企微计划，按 task_id 也无法通用查看或编辑；重复创建不产生第二条；日期/频率非法组合拒绝；新登记会话只进入动态全部范围，不改变自选范围；到期与暂停/恢复正确。

### D2 实施与验证记录（2026-11-04，主控评审放行）

- 企微专用 API 仅从当前选定设备的只读目录取得账号；同租户/用户 advisory 锁事务内保存唯一计划（含 paused）、调度字段与自选成员。昨天计划默认上海 02:00，今天只接受 1–24 整数小时间隔，创建、编辑、恢复后均满 N 小时首次到期。
- 通用任务 SQL 在列表 LIMIT 和激活配额计数前排除 daily；通用创建/定义更新拒 daily 与退役 backfill 保留前缀。通用 API/Agent 工具按 task_id 拒绝专属计划，DAL 写条件或行锁保护并发边界。Scheduler 认领行锁内冻结上海业务日期、来源及会话 ID 到 pending 快照；空范围同事务暂停并写通知账本，dispatch 原样重投快照，Runner v2 不回查可变范围。跨零点行锁等待的日期读取改为锁后 `clock_timestamp()`；旧 BOSS/普通任务原通路不变。
- 开发自测：受影响综合 276 passed、23 skipped，编译检查和 `git diff --check` 通过。独立测试第一轮 225 passed、11 skipped；补测后针对通用 7 路由/Agent 5 动作零写、受信来源、更新与恢复到期、SQL 谓词等 22 passed、0 skipped；CR 修复后针对锁后时钟、快照与空范围 5 passed、0 skipped。独立 Code Review 最终无剩余 P0/P1/P2。
- 本机无隔离 PostgreSQL：SQL 方言、真实 >100 行过滤/配额、同用户并发唯一、行锁跨午夜及通知事务均仅有 mock/构造验证，留 D5 在真实 DB 验证。未做真机 Runtime＋CLI、加密整链及“只升级服务端、旧 BOSS 客户端不升级”组合验收。企微功能尚未上线，旧多计划或旧 schema 行会明确报冲突并需人工清理；D4 前旧页面表单尚不能验收新专属配置。未提交或部署。

## 5. D3：逐会话执行事实与报告 API

1. 手动 API 不再要求 plan_id，按今日勾选稳定会话 ID 提交；去掉 50 ID 固定拒绝。删除现有 `submit_manual_report` 根据首个会话的 `daily_plan_task_id` 隐式继承计划 profile/instance/requirements 的路径；无论会话是否属于计划，手动都用默认主智能体模型配置和固定模板。一次点击一个 Runner，不按 50 拆多个任务。计划到期也冻结本次日期和目标 ID 清单。来源设备/账号在受理、进入逐会话循环前及每次本地回执后核验；账号/身份不符归类为整轮致命错误，不进入单会话“记录失败后继续”的 catch，其余目标标记未执行。
2. 受理时将触发方式、业务日期及目标快照放入可信 Runner 请求事实；运行后在现有 checkpoint 中增量记录逐会话开始时间、阶段、完成时间或脱敏错误码。执行记录查询合并原受理事实、Runner 状态/错误和已保存的逐会话 checkpoint，不能只按 `wecom_daily_result` 筛选；排队期取消、业务接点前失败或首个 checkpoint 前失败仍显示执行 ID、目标范围、全局错误，所有目标为未执行。逐会话成功保存报告后、进入下一会话前持久更新执行事实；失败也记录后继续。若报告已落库而后续 checkpoint 写入失败，查询可用当前报告来源 runner_id 对账；如报告随后被另一执行的新快照覆盖而已无法证明旧执行结果，则标“结果待核对／执行事实保存失败”，不能猜为未执行或已完成。中止时区分未开始和处理中断，权威 checkpoint/取消/计费异常不得被当作普通单会话失败吞掉。服务端详细日志带 runner_id、会话 ID、阶段与错误码。
3. 保持报告表一会话一日一份及 snapshot_at 新鲜度 UPSERT。空日存“当日无消息”且不调模型；删除 `_parse_summary_json` 将任意非 JSON 原文截成 overview 后当成功的回退，检查模型完成原因与必需结构字段，截断/结构不完整记失败；已存旧成功与本次失败分别投影。报告日期查询改为稳定分页，不再先取 500 行再内存过滤；执行记录按 Runner 归属和日期分页查询，提供最小诊断行。手动进度只在页内展示，定时终态复用原通知及日期深链。

**验证**：60 个会话一次执行有一个 Runner ID、逐个保存且无 50 上限；长单会话分组只混合同会话消息；第 501 个会话能通过分页显示；首个成功即可在页面读取；逐会话失败继续、全失败如实终态；整轮身份失败停止；中断后已完成/失败/未执行清楚；并发两轮互不取消、旧快照晚完成不覆盖新报告；错误码可用执行 ID 找到后台日志，无敏感内容外泄。

### D3 实施与验证记录（2026-11-04，主控评审放行）

- 手动 API 只收会话 ID 清单和可选幂等 ID，业务日由服务器取上海今日；拒绝客户端自报计划、历史日期、账号、设备、时区、模型等字段。从已选设备目录核账号，单次数据库查询核所有会话同租户/用户/来源，60 个目标仍以 main 配置和完整受信快照提交一个 Runner。定时继续消费 D2 冻结快照。Runner 原 `input`/`accepted_at` 作为排队及业务前失败的受理事实；业务流逐会话持久保存开始、阶段、完成/失败/未覆盖等脱敏 checkpoint，尾部 `wecom_daily_result` 保持通知兼容。
- 报告日期页按会话 ID 稳定分页且在 SQL `LIMIT` 前过滤范围，执行列表按接受时间/Runner ID 分页；执行详情合并受理事实、Runner 终态、逐项 checkpoint 与当前报告 `source_runner_id`，区分旧成功、最新失败、中断、未执行及无法证明的保存结果。模型非 JSON、截断或缺必需字段不再保存假成功；空日存“当日无消息”且不调模型。UPSERT 未应用的旧快照明确记“已有更新报告，本次未覆盖”，不提示本次已保存；通知沿原定时通路说明未覆盖。
- 独立 CR 发现并修复：旧快照未写入却记完成；受理设备 A 后选定改为 B 时首次误选 B；来源失效错误被当单会话失败后继续；取消/暂停时成功空页仍可能落报告。最终独立 CR 无剩余确认 P0/P1/P2。独测第一轮 97 passed/14 skipped；旧快照修复 9 passed/0 skipped；设备、来源、取消与空日修复 13 passed/0 skipped；最后取消时序修复 9 passed/0 skipped。开发者受影响合并自测 304 passed/23 skipped，最终 CR 修复定向 57 passed；编译与 `git diff --check` 通过。上述轮次有重叠，不合并成独立用例总数。
- 扩展回归曾为 1040 passed/23 skipped/1 failed，唯一失败是 D1 新增目录工具后 `test_all_tools_local_required` 仍断言静态总数 35（实际 36）。调度会话要求在 D3 收尾修复：测试现改为核注册类唯一、proxy/manifest/catalog 名称双向一致、逐类 `LOCAL_REQUIRED` 与 category，并确认目录工具不进入 Agent 可见集；仅修改测试文件。开发自测相关 68 passed，独立 TEST 对旧失败节点及相关 WeCom 清单 11 passed/0 skipped，简短独立 CR 无新增阻断。未在测试文件修订后机械重跑整个 1040 项扩展集，不能将历史扩展结果改写成全套通过。本机无隔离 PostgreSQL，真实 501 行分页、UPSERT/并发、固定设备原子绑定和通知事务仅由模拟/构造验证；未做真机 Runtime＋CLI、真实企微账号切换或“只升级服务端、旧 BOSS 客户端不升级”组合验收，留 D5。未提交、推送、安装或部署。

## 6. D4：前端每日总结工作台

1. 复用现有后台 Base* 组件与语义 token。顶部“今日｜昨日｜选择日期”横条，默认今日；移除计划下拉、旧两个生成按钮。今日显示“定时执行配置”“更新对话总结”，历史日期只读。首次加载/切换日期按纯日期和请求代次处理，避免异步串页。
2. “本次总结的会话”标题旁放“＋ 添加会话”，默认全选、可逐项取消；全部取消或无会话时禁用更新。添加弹窗显示当前设备/账号、搜索分页、多选、已加入状态、真实头像或同名预览/类型短 ID；确认后刷新会话卡。无会话文案沿设计第 6.2 节。
3. “定时执行配置”抽屉提供启用/暂停、昨天/今天、对应时刻或 1–24 小时间隔、动态全部/自选会话和下次执行时间，不露出通用任务的额外选项。执行区按会话卡即时显示总结、空日、失败原因、旧成功来源、未执行；“查看执行记录”展示每次执行与复制诊断信息。

**D4 范围与实现记录（2026-11-05，主控评审放行）**：工作台的会话 chip、默认全选及定时自选范围从已按会话 ID keyset 完整分页的日期报告构建；不使用会因中途更新而重排的会话 OFFSET 列表。目录添加携带弹窗读取时的设备和源代次预期值，服务端在选定设备后及首批核验后拒绝来源变化；旧调用省略预期值仍走原接口。今日未终态执行可在返回今日或刷新时恢复单轮询，终态后显示最新执行；暂停计划不展示旧到期时间，暂停/恢复成功但配置重查失败时提示待核对。页面仅今日有写入口，历史日期只读。

**验证记录**：开发自测前端工作台/API/路由 34 passed、目录 API 5 passed，前端 `npm run build`（类型、依赖边界、Vite、产物）通过。独立 TEST 最终复核前端 34 passed/0 failed/0 skipped，后端目录 API 5 passed/0 skipped；独立 CR 关闭原两项 P1、四项 P2 和后续失败原因映射问题，无剩余确认 P0/P1/P2。501 项会话与报告三页可见并一次提交完整 ID，同名空会话预览与添加、日期导航、执行轮询、计划重查失败及抽屉焦点行为均有定向测试。主控用本地 Vite、系统 Chrome 和符合实际 API 形状的受控响应检查桌面、添加弹窗、配置抽屉、历史页及 375px 页面/弹层；无页面异常或根节点横向溢出，初始焦点、反向/正向 Tab、Esc 与关闭后返回配置按钮均通过。主控评审发现普通失败仅展示技术错误码，已补受控脱敏可读原因并与安全码分别显示，卡片/执行详情共用；后续 CR 修复取消误报失败、快照失稳误说来源变化及单目标 fatal 来源码漏报。最终受控浏览器截图检查了 READ_FAILED、取消中断、单目标来源失效和 SNAPSHOT_UNSTABLE 的展示。该浏览器走查使用受控数据，并非真实后端联调；本机无运行中的后端与登录快照。真实 PostgreSQL 并发、Runtime＋CLI、旧 BOSS 客户端组合及完整前后端链路留 D5。可恢复暂停/中断执行每 5 秒刷新全量报告可能增加数据库读取，留 D5 压测评估。未提交或部署。

**验证**：使用假数据和真实 API 状态检查今日/昨日/历史、无会话/无计划/空日、同名/空会话、部分失败/中断/旧成功、定时配置校验及窄屏布局；通用任务侧栏不显示企微计划。手动点击不发定时通知。

## 7. D5：独立验证与交付边界

**手动日报路由修复（2026-11-09）**：agent2 的手动日报请求填写 `main`，但普通聊天的 `default_single` 将执行配置重选为 `after-sales`，导致 Runner 未装配 `wecom_read_session`，读取尚未派到设备。手动入口改用 `explicit` 固定到 `main`，沿用原内部总结模板。回归断言在旧代码上因路由不符失败，修复后手动入口和业务流共 55 项通过。发布后用相同账号发起一次新的手动更新，确认实际配置为 `main`、日期读取已派发并生成报告。

独立定向回归 1 项通过，审查无阻断。网页每次点击更新会生成新的请求 ID。跨发布重用已受理的旧请求 ID 会沿 Runner 原有摘要校验返回 `IDEMPOTENCY_INPUT_MISMATCH`，旧执行仍可查阅。

- 按开发流程完成开发自测、独立测试与独立 CodeReview；覆盖受影响的 Python/TS 单测、数据库隔离测试、前端 build 和关键 Runner→Runtime→CLI 调用。测试必须证明为什么状态、配额与来源隔离正确，不只断言文本相等。
- 在配套企微 Runtime＋CLI 组合中核验空会话目录、账号切换、同名预览、定时到期、逐会话结果和通知；按受影响范围验证“仅升级服务端、旧客户机保留 BOSS Runtime”的原工具/恢复/上报/计费能力。若仅完成本地模拟，明确标为未真机验收。
- 阶段完成实时更新本文件顶部「开发进度」，再更新 `docs/ideas.md` 的索引状态。用户未明确要求“提交代码”不提交；未当场明确指定环境部署，不执行安装、更新脚本、重启或部署。

**本机独立测试记录（2026-11-05）**：以下命令均针对当前工作区，`根目录` 指仓库根目录；未连接共享或生产数据库。两组后端用例有重叠，不合并计数。

| 工作目录 | 命令 | 结果 |
|---|---|---|
| 根目录 | `venv\Scripts\python.exe -m pytest tests/unit/wecom_conversation tests/unit/scheduler tests/unit/api/test_scheduled_task_api.py tests/unit/local_tools/test_proxy_tool.py -p no:cacheprovider -q` | 375 passed、23 skipped、0 failed；跳过项依赖缺失的隔离 PostgreSQL |
| 根目录 | `venv\Scripts\python.exe -m pytest tests/unit/local_tools/test_wecom_business.py tests/unit/local_tools/test_wecom_proxy_tool.py tests/unit/local_tools/test_boss_tool_billing.py tests/unit/local_tools/test_write_result_billing.py tests/unit/local_tools/test_boss_common_recovery_independent.py tests/unit/local_tools/test_proxy_tool.py tests/unit/test_credit_billing.py -p no:cacheprovider -q` | 198 passed、0 skipped/failed；含旧 BOSS 工具、恢复和模拟计费 |
| 根目录 | `venv\Scripts\python.exe -m pytest clients/wecom-cli/tests/py/test_session_directory.py clients/wecom-cli/tests/py/test_day_messages.py clients/wecom-cli/tests/py/test_business_sessions.py clients/wecom-cli/tests/py/test_wecom_localdb.py clients/wecom-cli/tests/py/test_group_poll.py -p no:cacheprovider -q` | 59 passed、0 skipped/failed |
| `clients/agent-tool-runtime` | `npm run build:main`；`node --test dist/tests/capabilities.test.js dist/tests/wecomProviderCompatibility.test.js dist/tests/providers.test.js dist/tests/manifest.test.js` | 构建成功；27 passed、0 skipped/failed |
| `frontend` | `npm run build`；`npm exec vitest run web/__tests__/components/WecomConversationDaily.workbench.test.ts web/__tests__/api/wecomConversation.test.ts web/__tests__/router/routes.test.ts` | 构建成功；34 passed、0 skipped/failed |
| `clients/wecom-cli` | `npm run build:main`；`node --test dist/tests/business-sessions.test.js dist/tests/directory-resolved-targets.test.js dist/tests/manifest.test.js dist/tests/localdb-driver.test.js` | 修复后构建成功；37 passed、0 skipped/failed |
| 根目录 | `venv\Scripts\python.exe -m pytest clients/wecom-cli/tests/py/test_python_bootstrap.py -p no:cacheprovider -q` | 1 passed、0 skipped/failed |

**CLI 启动路径修复与本机只读核验**：修复前 CLI 合成加密相关三文件 17 项中 7 passed、10 failed。独立测试用同一合成库、密钥和驱动定位到 Windows 开发态 venv 的解释器被默认转成 `\\?\` 路径：普通 Python＋bootstrap 可解密并通过完整性检查，命名空间路径＋bootstrap 在 PyCryptodome 原生库查找处返回 `INTERNAL_ERROR`，生产桥再折成 `LOCALDB_UNAVAILABLE`。这不是密文算法失败或原生模块安装损坏。`clients/wecom-cli/src/platform/localdb/driver.ts` 现仅在解释器同目录存在发行标记 `asset-provenance.json` 时使用命名空间路径；开发 venv 用普通路径，打包态长路径策略保留。修复后上述 CLI 37 项通过；真实打包长路径尚未运行。先前脱敏 `wecom_probe` 因本机 `SESSIONNAME` 缺失返回 `INTERACTIVE_SESSION_REQUIRED`；确认命令与企微进程同属 Windows 会话后，经目录 operation 自身的主窗口/账号身份检查直接调用只读 `list limit=1`，修复后返回成功、1 项、有下一页。未输出账号、会话名称、locator、路径或聊天正文，也未调用预览、发送和监控写入；空会话不能从目录 list 字段判定，仍未验收。

**独立 CodeReview 结论**：最终 diff 未确认新增 P0/P1/P2。发行构建生成并核验 `asset-provenance.json`，Python bootstrap 以同一标记调整打包路径，CLI driver 的条件与其一致；普通开发 venv 和无发行标记的覆盖解释器改走普通路径。合成链修复已独测通过；真实发行长路径及无标记的超长覆盖解释器均未实测，不列为已通过。D1–D4 的核心契约与前阶段 CR 闭环一致。

**尚未验收**：本机无任务隔离 PostgreSQL/Redis、后端服务与登录快照，23 项真实 PG 用例跳过，SQL 事务/并发/501 行实际查询、完整前后端和 Runner→Runtime→CLI 定时到期/逐会话结果/通知链路未实测。缺少可核的配套企微 Runtime＋CLI 和已交付旧 BOSS 客户机组合，账号切换、同名预览、真实空会话以及“仅升级服务端”后的旧工具/恢复/上报/计费仍需按受影响范围验收。前端工作台仅做受控浏览器与模拟接口走查。D5 保持进行中。未安装或部署。

**agent2 真机验收发行准备（2026-11-05）**：功能源码已提交，发行元数据把 Runtime UI／Host／Core／WeCom 分别升为 `0.0.38`／`0.2.27`／`0.2.24`／`0.2.5`，同步各消费方 package lock。WeCom 配套验包要求目标 Runtime 和插件同时包含 `wecom_session_directory`，交付说明列出四项必需工具。用已提交功能源码 `34a34f4fb283b383e55dc6b29fc3eb00009ce09c` 和当前打包脚本覆盖，在本机 `release-batch.ps1 -Component RuntimeWecom -ReleaseProfile acceptance` 完成隔离出包；`build-info.json` 明示 packaging-only working tree overlay，不将产物称为原始提交的纯净构建。修复了 Windows PowerShell 5.1 日期预检引号丢失与 Runtime 资源重命名短暂 `EPERM`；独立测试、独立 CR 无剩余 P0/P1/P2，发行脚本定向 5/5、插件打包 13/13、Runtime 打包 20/20 通过。

交付目录为 `%LOCALAPPDATA%/AidWorkBuild/deliveries/AID-Work-Runtime-0.0.38-WeCom-0.2.5-20261105-095139/`，含 `AID-Work-Runtime-0.0.38-win-x64-acceptance-unsigned.exe`、`wecom-0.2.5.aidplugin.zip`、验包报告及 `SHA256SUMS.txt`；同名组合 ZIP 的 SHA-256 为 `713eb25c8414ab58b36c5896a1b0667d8074d14bd6867858f9330f432c08ef3a`。本批 Runtime 打包/验包、WeCom 离线验包和目标 Runtime 的发布者信任及四工具静态兼容检查均通过。离线 `doctor_exit=1`、`runtime_readiness=false` 是本构建会话没有满足桌面运行条件，不能当作已验证真实企微登录。未安装客户端、未部署 agent2；真实 Runner→Runtime→CLI、账号切换、旧 BOSS 客户机组合与隔离 PostgreSQL 仍待 D5 真机验收。

**agent2 手动日报试测与本地修复（2026-11-05）**：用户已自行部署 agent2 并安装本机 Runtime＋WeCom CLI；会话目录可读。手动更新执行 `runner_b59d6d9b0b2645729feefe707fa9ba7c` 失败，码 `WECOM_BUSINESS_TARGET_EMPTY`，两项目标均在 `queued` 未执行。只读查询 agent2 的 `agent_runners` 确认受理 `input` 与 `checkpoint.execution_context` 各有 2 个 `conversation_ids`，但没有逐会话 progress；未读取会话正文或凭据。Worker 的 `AgentRequestContext` 将列表深冻结为 tuple，业务流原先只接受 list，导致读取前误判为空；该故障在服务端，非 Runtime/CLI 提取失败。本地目标解析现接受 list/tuple，仍按租户、用户、账号和设备逐项核验，空 tuple 继续拒绝。主控定向回归 77 passed；独立测试 86 passed、1 skipped（无隔离 PostgreSQL），旧代码对新测试确实失败；独立 CR 无 P0/P1/P2。修复尚未部署，agent2 仍运行原提交，未声称本次日报已成功；待用户明确部署后重试手动总结并继续验收 D5。

## 8. D6：日报内容精简与总结卡片排版

用户确认每个会话的日报采用“当日概览、待跟进、异常”三块。概览按实际聊天内容将同一件事合并，每件相对独立的实质事情一句，不预设句数或按会话名称套模板；不再生成咨询分类次数和已处理流水。待跟进仅列本账号或团队需要继续处理的具体下一步，为纯文本列表，不做状态跟踪。异常只列已发生且需关注的问题，无则隐藏。保留消息证据 ID；只依据本会话可见事实，不推断私聊、订单或外部系统状态。只有寒暄或普通系统通知时，显示“当日无实质内容”。概览说进展，待跟进说下一步，避免复述。

前端总结卡片按已确认的静态预览调整：会话名为清楚的卡片标题，消息数与生成/读取时间收进次要信息行，三个正文区域分隔，失败原因保留在卡片中，阶段、时间和执行 ID 可展开查看。原 `summary` JSONB 中的旧版报告不迁移、不丢字段；已保存旧报告按原字段可读，新生成报告使用新三块结构。此阶段不修改 Runtime、CLI、Scheduler、数据库表或已保存的原消息。

**验证**：新结构 JSON 可解析并保存，旧结构不能冒充新版模型结果；空日不调用模型，低内容日按规则输出；新报告页面只有三个区域、证据可定位，旧报告的已存内容仍能阅读；失败诊断入口不丢；前端定向测试与生产构建通过，桌面和窄屏布局完成视觉检查。独立验证与 CodeReview 结论登记在本节和顶部进度表，真机生成质量留 D5 验收。

**完成记录（2026-11-05）**：后端 `test_business_flow.py` 在初版改动后 40 passed；补上空日读取缺口后，受影响的 `-k "empty or summary"` 最终 4 passed、37 deselected。前端最终工作台 26 passed，`npm run build` 通过。使用本地 Vite、系统 Chrome 和受控 API 响应查看 1280px 桌面与 375px 窄屏，均无页面横向溢出；修复窄屏状态徽标换行。独立验证者复跑前端原状态 24 passed、后端筛选 3 passed，审查最终差异与空区块过滤后未发现 P0/P1/P2；最终新增用例及微调由主控复测。`git diff --check` 通过。真实模型是否稳定遵循精简规则尚需发布后在 agent2 用实际会话重算检验；本阶段未部署。

## 9. D7：概览与待跟进编号列表

用户用实际日报反馈：概览中“本人宣布测试功能”和“孙晨咨询购买”是两件独立事情，合成一段不利于阅读。新生成报告将 `overview` 改为按消息时间顺序排列的字符串数组，每个独立事项一项；同一人的连续购买过程仍合成一项。模型只返回内容，页面用有序列表显示序号；`pending_human` 沿用原数组并改为有序列表，异常仍按原提示方式显示。只有一件事时也显示 `1.`。旧版已保存报告的字符串 `overview` 继续按原文本展示，历史只读日期不丢内容；无需数据库迁移或额外报告版本表。

**验证**：两件独立事情输出两项，单件与空日仍是一项；新报告概览与待跟进均用语义化有序列表，历史字符串概览继续展示；无异常时不出现空标题；桌面与窄屏不溢出。后端、前端定向回归及构建通过后，安排独立验证和审查；真实模型分项质量待用户在 agent2 重新生成确认。

**完成记录（2026-11-05）**：前端工作台 26 passed，`npm run build` 通过；本地 Vite 与 Chrome 假数据实拍 1280px、375px，概览和跟进均显示序号且无横向溢出。后端 `test_business_flow.py` 初跑 40 passed、1 failed，失败仅因新测试辅助函数的参数名与覆盖字段重名；修正后 `-k "summary_contract or empty"` 为 3 passed、38 deselected，产品解析逻辑未因该失败修改。独立只读复核、两条定向前端测试与 `git diff --check` 通过，未发现 P0/P1/P2。真实模型的分项质量及已保存日报重算效果留待 agent2 验收；本阶段未部署。

## 10. D8：手动日报内部会话退出 Web 聊天列表

手动日报每次执行使用独立的 Web Runner 会话保存执行事实，创建时已有 `metadata.wecom_conversation_ops=true`；但普通聊天列表只过滤 `metadata.scheduled_task`，导致执行会话混入聊天侧栏。agent2 只读核对显示，已创建的日报会话均带该标记。

在 `SessionDB.list_by_user` 的计数和分页查询中同时排除这两类内部会话；只按权威 metadata 过滤，不按标题或 session_id 前缀猜测。保留内部会话及执行记录，日报页面原执行详情接口继续可读；缓存沿现有 30 秒 TTL。租户与非租户查询分支均需覆盖，定时任务原过滤不得退化。无需数据库迁移或前端改动。

**完成记录（2026-11-05）**：主控定向单测 5 passed；独立验证运行会话列表与日报 API 用例 16 passed，并核对侧栏及最近会话接口共用 `SessionDB.list_by_user`、用户与租户条件、内部标记写入和按 ID 详情访问，审查无阻断。agent2 只读执行相同 PostgreSQL 过滤谓词，7 条现有日报会话中 0 条符合侧栏显示条件；未运行隔离数据库端到端测试。本阶段未部署，发布后需刷新侧栏验收。

## 11. D10：日报模型输出表示差异归一（2026-12-22）

飞书《项目需求及修改清单》「智能客服」表第 5 行（2026-12-21）：部分群生成总结失败，错误码 `WECOM_SUMMARY_INVALID`，阶段 analyzing。

**根因（本地复现）**：用 deepseek-flash 按线上同一段 `_analyze_conversation` 和客户端分页规则（每页不超过 100 条且 12KB，首页带 100 条背景）构造促销群、刷屏群、普通日、低内容日四种数据，修复前 28 次运行失败 17 次：促销群 8 次失败 7 次、刷屏群 4 次失败 4 次（分组路径合计 12 次失败 11 次），普通日 8 次失败 2 次、低内容日 8 次失败 4 次（直接路径合计 16 次失败 6 次）。17 次里 16 次是模型把证据 `evidence` 的消息 ID 写成字符串（如 `["1500","1530"]`），1 次是完整 JSON 被包进 Markdown 代码块。解析器要求证据 ID 必须是整数，内容完整的日报因此整份被判无效；分组阶段不校验证据类型，字符串 ID 随中间结论进入最终合成，模型照此输出，所以长群几乎必败。

**改动**（仅 `src/wecom_conversation/wecom_business_flow.py`）：

1. 解析器只归一完整输出的表示差异：数字字符串形式的证据 ID 归一为整数（日报和分组都做，进入合成的中间结论统一带整数 ID）；整个输出被代码块围栏包住时去掉围栏；分组 `digest` 写成句子数组时拼成一段。证据 ID 只接受整数和不超过 18 位的数字字符串。最终日报输出里非 JSON、JSON 前后有其它文字、缺字段、缺证据、非数字证据仍判失败，D3 第 3 条约定不变；分组中间结论里的证据只在可归一时改写、不因此失败（与修复前一致），落库报告由最终合成输出把关。
2. 日报与分组模板写明 `evidence` 必须是 JSON 整数、不要写成带引号的字符串。
3. 单会话失败日志带上固定文案的原因类别（如“pending_human 条目的 evidence 缺失或不是消息 ID”），不含模型输出和聊天内容；页面错误码与 `failed` 事实结构不变。

未加重试和 JSON 模式：全部录制输出中没有这两者才能解决的失败。

**验证**：新增 6 项单测，其中 5 项在修改前按目标原因失败；修改后 `test_business_flow.py` 47 passed，`tests/unit/wecom_conversation` 在专用 PostgreSQL 入口下 596 passed、7 skipped。真实模型复跑其中 24 次运行（促销群、刷屏群各 4 次，普通日、低内容日各 8 次）0 失败，共 130 次调用，字符串 ID 输出为 0，全部输出里证据 ID 都来自当次输入；另有 2 次冒烟运行 0 失败。本地 `aid-agent-api:latest` 镜像构建于 2026-10-13，缺 2026-11-20 新增的 `rfc8785`，回归使用只补该依赖的临时镜像标签。

**独立验证（2026-12-22）**：复跑目标文件 47 passed、目录回归 596 passed、7 skipped；用修改前的代码运行新用例，恰好 5 项按目标原因失败；只读审查未发现 P0/P1/P2，日志新增的原因字段经逐个来源核对不含聊天内容和模型输出。采纳 3 条非阻断建议：证据 ID 限定 18 位以内数字（避免超长数字串触发 `int()` 异常、错误码变成 `ValueError`）、修正本节的运行数和分组阶段的措辞。

未合并 master，未部署；发布后在日报页对失败会话重新生成即可，旧报告未被覆盖。
