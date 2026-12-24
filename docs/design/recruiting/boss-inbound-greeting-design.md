# BOSS 牛人主动打招呼处理（设计）

> 关联：[开发计划](../../plans/desktop-automation/plan-boss-inbound-greeting.md) · [真机探查](../../research/boss-inbound-greeting-probe-20261218.md)
> 复用的既有能力：筛选简历入库（`boss_resume_detail` 的识别、评分、入库链路）、招呼跟进（`bossFollowup.ts` 的会话身份核验与交换申请）。

## 1. 背景与目标

客户需求：牛人（候选人）在 BOSS 直聘上主动向我们打招呼后，目前要人工逐个点开看简历、回复、交换联系方式。希望智能体代劳。

目标：

1. 在沟通页按职位筛选「牛人发起」会话，逐个打开读取在线简历，走现有「识别 → 评分 → 入库」流程，入库来源标记为「牛人主动」。
2. 评分达标的牛人，自动发送该职位预先保存的一句话，随后申请交换微信与电话。
3. 后台有处理记录的会话不再处理；我方已回复过的会话不再处理。
4. 智能体入口：招聘智能体的提示按钮增加「筛选主动打招呼的牛人」。
5. 处理前必须先选好职位。沟通页左上角的职位下拉默认是「全部职位」。

## 2. 范围

- 只处理沟通页「牛人发起」标签下的会话。「我发起」沿用现有的筛选简历 → 打招呼 → 监控回复后交换流程，本设计不改。
- 一轮处理对应一个账号、一台设备、一个职位。
- 先做单份粒度（一次调用处理一个牛人）。批量合并留待真机耗时明确后再评估。

## 3. 用户流程

2026-12-24 起改为「开局一次问清、之后全自动」（见 §11）：处理开始前用一张 `ask_user` 提问卡把所有决定一次问完（职位、达标分数线、话术、达标后怎么处理、本次最多处理几人），作答后不再提问，跑到汇总为止；用户点「忽略」或某题未答时只筛选入库、不回复。下面的步骤按提问完成后的一次运行描述：

1. 用户点提示按钮，或直接说「帮我筛选主动打招呼的牛人」。
2. 智能体先 `boss_jobs_list` 查职位库（各职位 `match_threshold` 与 `inbound_reply_script`），再发提问卡；租户有多个职位时由用户选定，只有一个在招职位时直接使用并在卡片说明里写出职位名。
3. `boss_inbound_scan`：在沟通页选好职位和「牛人发起」，返回待处理名单，以及本轮确认的话术原文 `reply_script`（职位配置的为 `source: job`；职位未配置且用户在提问卡填写了话术时为用户话术，`source: user`）。后台已有处理记录的会话不出现在名单里。
4. 对名单逐人调用 `boss_inbound_read`：打开会话，核验确属牛人主动且我方未回复，再读在线简历，识别、评分、入库，来源记为「牛人主动」。我方已回复过的直接跳过，不读简历、不扣费。
5. `match_score` 达到本轮分数线的简历调用 `boss_inbound_reply`：原样发送开局确认的话术（`script_token`/`script_content` 原样取自提问卡里展示的那份话术，服务端按指纹核对），然后按提问卡选择的渠道申请交换微信、电话。每份简历至多回复一次。未达到分数线的只入库。
6. 智能体汇总：入库 N 份、达标 M 份、已回复 K 人、微信与电话各自的申请结果、需要人工核对的清单。

开局提问卡展示的话术取自 `boss_jobs_list` 返回的 `inbound_reply_script`，扫描返回同一份（用户在第 3 题填写的话术则由扫描签发指纹，即 `reply_script`，`source: user`）；回复带回的是提问卡里展示的那一份，处理途中同事修改职位话术不影响本轮（§6.4）。

## 4. 页面事实与操作约束

来自 [真机探查](../../research/boss-inbound-greeting-probe-20261218.md)：

- 职位下拉（`chat-top-job`）与发起方标签下拉都要用 Win32 真实鼠标点击，CDP 合成点击无效。职位项文本形如 `职位名 _ 城市 薪资`，已关闭职位带「（关闭）」，当前项带 `LI.active`。选中职位后标签显示整项文字，会话区变为「未选中联系人」。
- 职位与「牛人发起」标签同时生效。页面提示列表只展示近 30 天的联系人，DOM 里保留一个 40 条的窗口。
- 会话列表项 `DIV.geek-item` 含姓名、职位、时间、未读数、头像。真实鼠标点击才打开会话。
- 列表滚动：CDP 合成滚轮无效，真实滚轮每格 333 像素。列表是窗口化的，向下滚约 6 格后整窗重排，条目下标会变。
- 会话头部 `name-box` 是姓名，`position-name` 是当前沟通职位，与列表项 `source-job`、系统行「沟通的职位-{职位名}」一致。
- 消息里 `牛人{姓名}向您发起了沟通` 的系统行标记牛人主动；我方消息 sender 为 `me`。
- 「在线简历」在头部 `resume-btn-online`。真实鼠标点击后打开 `boss-dialog` 弹层，简历在 iframe 的大画布里，URL 不变。滚动是外层容器的真实滚动，画布跟随滚动，中间位置时上沿有 1 像素裁剪差。滚动后 Esc 关不掉浮层，要用浮层内的关闭按钮。
- 右上角账号区（`top-profile-logout`）点了会跳到个人中心，任何操作都不得点击。
- `open-chat` 的搜索入口在当前页面不可用，本链路一律走列表点击。

各区域的类名与嵌套见探查报告附录。

## 5. CLI 能力

三个 operation 注册方式与现有 operation 一致：`operations/index.ts`、`cli/index.ts`、`cli/validate.ts`、`mcp/toolDefs.ts`，页面操作走 `runVerifiedPageOperation`。两个只读 operation 都登记 `LOCAL_RECOVERY_POLICIES`：`boss_inbound_scan` 是 `page_state`，`boss_inbound_read` 是 `readonly`，与各自的 `operationClass` 一致；服务端工具的 `visual_recovery_policy` 取同名值。失败时由 CLI 本地恢复接管，服务端不做第二轮恢复，契约由 `test_boss_recovery_producer_contract` 校验（该测试只在 CLI 已构建的工作区里运行）。

### 5.1 boss_inbound_scan（只读，借用真实鼠标）

入参：`job_name`（职位名）。`limit` 与 `reply_script_content`（职位未配置话术时用户在提问卡填写的话术，仅本次使用）是服务端工具的入参，CLI 不截断，也不进 durable 阶段参数；`reply_script_content` 在派发前校验（去首尾空白后非空、不含 `{{`、按 UTF-16 码元计不超过 2000，与 `boss_inbound_reply` 的话术长度上限同口径），不通过不派发。

步骤：

1. `ensureChatPage`。读职位下拉标签（`dropmenu-label.chat-select-job`），「 _ 」前的文字不等于 `job_name` 时真实鼠标点开下拉，找「 _ 」前文本等于 `job_name` 的项，必须唯一，再点击。读回标签确认。没有或有多项时报 `UI_CHANGED`，并列出可选职位的完整文字。下拉已经展开时不再点触发器，直接读选项。
2. 读发起方标签（`chat-label-more` 下拉框的 `ui-dropmenu-label`），不是「牛人发起」时点开，点 `more-label` 下的「牛人发起」，读回确认。已是「牛人发起」时不做任何点击。
3. 列表回顶：真实滚轮向上滚到首条目不再变化，保证每次扫描拿到的都是最近的一窗。
4. 选择发生过变化时，等列表连续两次快照的条目身份相同再读取。
5. 快照会话列表，每个条目产出姓名、职位、时间、未读数、头像摘要、账号摘要。

输出 `data.items[]`：`{ name, job, time?, unread?, candidate_ref, boss_target: { name, job, account, avatar } }`，取列表当前窗口的全部条目，由服务端过滤已处理后再截取 `limit` 条。另有 `data.selection = { job, label: '牛人发起' }`。`boss_target` 只含摘要，服务端入库用，不进模型上下文。

`effect` 恒为 `none`。处理后页面保持所选职位与「牛人发起」标签，不自动还原。

### 5.2 boss_inbound_read（只读，借用真实鼠标）

入参：`name`、`candidate_ref`、`job_name`。

步骤：

1. `ensureChatPage`，核对并恢复职位与标签选择（被改动时按 5.1 重新选）。
2. 按引用在列表里定位唯一会话（见 5.4）。目标不在 DOM 窗口里时先把列表回顶再定位一次。仍找不到报 `NO_MATCHING_CANDIDATES`，提示会话已不在当前名单。
3. 条目不在列表可视区内时，用真实滚轮逐格滚动列表，每格之后重新快照并按引用重新定位，直到条目完整进入可视区。超过 24 格仍未见到报 `UI_CHANGED`。真实鼠标点击条目打开会话，之后轮询核验，每次间隔约半秒，最多约 5 秒；会话切换需要时间，点完立即取快照会误判。
4. 核验身份：选中项即目标，头部 `name-box` 等于 `name`，头部 `position-name` 等于 `job_name`，头像与账号摘要一致。轮询时限内一直不符才报 `UI_CHANGED`，不读简历。
5. 判定消息：没有「牛人{姓名}向您发起了沟通」系统行，且首条非系统消息不是对方发的，返回 `skipped: 'not_inbound'`。存在我方消息，返回 `skipped: 'already_replied'`。两种情况 `effect` 为 `none`，不读简历。
6. 真实鼠标点击「在线简历」，轮询等待浮层，最多约 3 秒。浮层出现了但没有大画布返回 `skipped: 'no_online_resume'`；浮层没出现报 `UI_CHANGED`。
7. `ResumeReader` 分段截图拼接。沟通页浮层里画布在中间滚动位置有 1 像素的裁剪高度差，`matchesCanvas` 放行这一种差异，其余条件不变。
8. 真实鼠标点击浮层内的关闭按钮 `close-btn`，验证大画布消失。关闭失败时再按 Esc。读取中途失败也要关闭浮层。
9. 返回 `buildResumePayload(name, job_name, result, 'param')`，附 `boss_target` 与 `inbound: { initiated: 'candidate', replied: false }`。读取后不还原列表滚动位置。

`effect` 恒为 `none`。

### 5.3 boss_inbound_reply（写，external_effect）

入参由服务端组装，模型不直接提供正文：`followup: { resume_id, name, job, account, avatar }`、`message`（话术原文）、`exchange`（`both`、`wechat`、`phone`，默认 `both`）。另有 `dry_run`（默认 `false`，服务端不下发，只在 CLI 联调时使用）。`message` 取开局确认的话术：2026-12-24 起优先用模型经 `script_content` 带回的正文（服务端按指纹核对，§6.1），带回时即使职位话术已被修改也按带回正文发送。

定位靠身份四元组，不用 `candidate_ref`：引用 30 分钟就过期，回复可能发生在读取之后很久。

步骤：

1. `ensureChatPage`，用 5.1 的同款选择器核对并恢复职位与「牛人发起」标签。按四元组在列表里唯一定位（找不到先回顶），滚入可视区后真实鼠标点开，轮询核验。
2. 用 5.2 第 4、5 步的同一核验确认身份、牛人主动、我方未回复。不通过返回 `replied: false` 与原因（`not_inbound` 或 `already_replied`），`message` 为 `not_sent`，渠道为 `skipped`，`effect` 为 `none`，不输入、不发送。
3. `ChatSendExecutor.sendMessage` 发送 `message`，按既有口径核实（编辑区清空且新增同文出站消息）。`dry_run` 时只输入：核实编辑区内容等于话术后清空并核实已清空，不点发送，`message` 记 `dry_run`。
4. 消息确认发出后，按微信、电话顺序逐个调用 `checkFollowup(…, channel, { replied: true, expires_at: Infinity, sent: [] })`：会话已打开所以零点击，身份再核验一次，点击「换微信」「换电话」，处理确认弹层，核实新增系统回执。
5. 任一步结果未知即停止后续步骤，不重复输入。没轮到的渠道报 `skipped`。

输出 `data`：`{ replied, message: 'sent' | 'not_sent' | 'unknown' | 'dry_run', wechat: 状态, phone: 状态, issue? }`，渠道状态取 `requested`、`disabled`、`not_sent`、`unknown`、`skipped`。消息未发出时渠道为 `skipped`。`effect`：消息已发出或任一渠道已申请为 `applied`；都没发生为 `none`；消息或某个已点击的渠道结果未知为 `unknown`。

操作中途抛错时返回的是失败结果，`data` 里没有上述字段，但带 `confirmed_items`：只有消息已确认发出后才会出现 `{ contact, sent: true }`。服务端回执据此识别「已发出、后续步骤失败」（见 6.4）。

`mcp/toolDefs.ts` 里本工具的入参形状必须与服务端下发的一致，即 `followup`、`message`、`exchange`。Runtime 把调用参数原样交给 CLI 的 MCP 工具，SDK 按该形状校验；形状不符时调用在入口被拒，操作根本不会执行。直接调用 operation 的测试覆盖不到这一层，由恢复契约测试逐工具校验。

### 5.4 候选人引用 candidate_ref

与推荐页的 `boss-card-v1` 同构：`boss-inbound-v1:<13 位签发时间>:<64 位摘要>`，摘要为 sha256(JSON [签发时间, 姓名, 职位, 头像摘要, 账号摘要])，有效期 30 分钟。`boss_inbound_read` 在点击前按引用对当前列表重新求摘要，必须恰好匹配一条。同名牛人靠引用区分。

## 6. 服务端

### 6.1 工具与模型入参

| 工具 | 模型入参 | 说明 |
|---|---|---|
| `boss_inbound_scan` | `job_id`、`limit`（1–50，默认 10）、`reply_script_content`（可选，1–2000 字） | 校验职位属于本租户，取职位名下发 CLI。结果里去掉 `boss_target`，只给模型 `pending[]: { name, time?, unread?, candidate_ref }`、`processed` 数量，以及 `reply_script`：该职位「主动应答」分类按加载顺序第一条的标题、正文与 `token`（`sha256(规范 job_id + '\n' + strip 正文)`，用户确认的是「这个职位 + 这段正文」），并标 `source: job`；职位未配置且模型传了 `reply_script_content` 时为用户话术（`title` 为 `null`、`source: user`，token 按同一口径、仅本次有效），两者皆无时为 `null`。`reply_script_content` 只在派发前校验、结果后处理时使用，不进 CLI 参数与 durable 阶段参数（与 `limit` 同做法） |
| `boss_inbound_read` | `job_id`、`name`、`candidate_ref` | 下发 CLI。成功且带简历图时走 6.3；`skipped` 时返回 `INBOUND_SKIPPED` 与原因 |
| `boss_inbound_reply` | `resume_id`、`script_token`、`exchange`（默认 `both`）、`min_score`（可选，0–100）、`script_content`（可选，1–2000 字） | `script_token` 与 `script_content` 都原样取自开局提问卡里向用户展示的那份话术（职位配置的话术是 `boss_jobs_list` 返回的该职位 `inbound_reply_script`，用户填写的话术是本轮 `boss_inbound_scan` 返回的 `reply_script`；token 是指纹，content 是开局确认的正文），只在派发前消费，不进 CLI 入参；`script_content` 传入时服务端按「简历关联职位 + strip 正文」重算指纹核对，一致即按带回正文下发（不再读取职位当前话术），不一致返回 `REPLY_SCRIPT_CHANGED`；`min_score` 传入时按 `match_score ≥ min_score` 判达标（库里为 INT，空为未评分），省略时沿用 `match_status = matched` 口径。服务端按 6.4 解析身份与话术后下发，模型不能改写正文 |

`job_id` 对应的职位名必须与沟通页职位下拉里的职位名一致。这是现有筛选简历链路的同一约定：职位库的职位名与 BOSS 职位名相同。不一致时扫描会报找不到职位并列出可选项。

scan/read 的 durable 阶段参数恰为 CLI 参数（`job_id` 解析为本租户职位名，read 另带 `name`/`candidate_ref`），由 `BossInboundToolBase.resolve_phase_arguments` 同步推导，派发侧 `derive_phase_arguments` 与恢复预检（`LocalRecoveryProof.can_restore`）共用同一推导：恢复时把模型入参按当前职位库重导成阶段参数再比对，重导不一致（含职位已改名/已删除）按意图已变化拒绝恢复（评审修复 2026-12-19）。

### 6.2 已处理判定

扫描结果逐条查询本账号（`tenant_id`、`user_id` 相同）的简历：`source = 'boss_inbound'`，且 `boss_target` 的姓名、职位、头像摘要、账号摘要四项全等。查到即视为已处理，不进名单，不再次打开会话。

### 6.3 入库与标记

同一身份四元组的入库查重（评审修复 2026-12-19）：扫描过滤只覆盖扫描口径，30 分钟内引用仍有效、我方也没发过消息时，同一牛人可能从另一份名单再发一次 `boss_inbound_read`。因此在识别前与扣识别费前各查一次库（`source='boss_inbound'` 且 `boss_target` 四元组全等，排除本次 invocation），命中即直接返回既有简历摘要（`already_stored`），不识别、不扣费、不入库；排除本次 invocation 保证同一调用恢复重入（如 insert 已提交、match 未提交）不会把自己刚入库的行当成重复，已保存的 fee/insert/match 阶段照常续跑。首次失败未入库时查不到行，照常识别计费入库（可重试）。并发靠「处理前查重 + 计费前复查」把窗口压到最小，残余窗口（两调用同时通过计费前复查）为遗留风险。

复用 `process_item`（姓名门 → 扣简历识别费 → 入库 → 回写评分），新增两处：

- 来源为 `boss_inbound`。`recruiting_writers.write_resume` 的 `source` 改为取 `intent` 里的值，缺省仍是 `boss`。
- 入库同一事务写入 `boss_followup = { inbound_at, inbound_invocation }`，并保存 CLI 核验过的四元组 `boss_target`。牛人主动的简历不依赖职位关联结果来保存身份，未关联职位时也要能判定已处理。

legacy 路径（`_execute_legacy`）与 durable 路径（`execute_domain` → `resume_result`）同口径。返回给模型的摘要与 `boss_resume_detail` 相同，另带 `source: 'boss_inbound'`。

### 6.4 自动应答与防重复

派发前（`_dispatch_and_wait`，与招呼跟进的解析块并列）：

1. 取简历行，要求 `source = 'boss_inbound'`、`boss_followup` 含 `inbound_at`、`boss_target` 四元组完整。否则拒绝。同时要求原会话职位与简历当前职位一致（`boss_target->>'job' = job_name`；评审修复 2026-12-19：改绑过职位的简历旧达标结果、新职位话术、旧会话三者错位，拒绝自动回复并提示核对简历），预留的加锁查询按同一条件收紧，解析通过后、入队前被改绑同样拦下。
2. 要求达标。2026-12-24 起模型传 `min_score`（本轮分数线，由开局提问卡确认）时按 `match_score ≥ min_score` 判定，分数为空或低于分数线拒绝，拒绝文案带实际分数与本轮分数线；未传 `min_score` 时沿用评分状态 `matched` 口径（兼容旧指引与进行中的任务）。
3. 要求简历已关联职位，且话术可用。2026-12-24 起模型传 `script_content`（开局确认的话术正文）时，服务端按「简历关联职位 + strip 正文」重算 `token` 与 `script_token` 比对，一致即按带回正文原样下发，不再读取职位当前话术——处理途中同事编辑或换序职位话术不影响本轮；失配返回 `REPLY_SCRIPT_CHANGED`（含义随之变化：带回的话术与开局确认的不一致，该简历本轮不回复、不建 invocation，智能体继续处理其余人并在结束时说明，不再要求重新扫描）。未传 `script_content` 时走既有路径：要求职位话术库「主动应答」分类下按既有加载顺序（`sort_order`、`created_at`）的第一条存在，没有则拒绝提示先去职位管理配置；正文为空或含 `{{` 拒绝（主动应答不支持占位符）；派发前把当前首条话术按 §6.1 口径重算 `token` 与 `script_token` 比对（评审修复 2026-12-19），失配返回 `REPLY_SCRIPT_CHANGED`，由智能体重新扫描、重新展示当前话术并重新取得同意，只暂停这一份简历的回复。带回正文同样拒绝空正文、`{{` 与超过 2000 UTF-16 码元。
4. 回复状态检查见下。通过后组装 CLI 入参，清单未声明 `boss_inbound_reply` 的设备不派发，提示升级 BOSS 插件。调用绑定设备已验签插件的清单摘要，做法与招呼跟进的交换申请相同。

预留与回执写在 `boss_followup.py`，与 `_BOUND` 并列一个 `_INBOUND` 条件（`source = 'boss_inbound'` 且含 `inbound_at`）：

- 预留（入队事务内）：`reply_status` 为 `sent` 时拒绝。为 `unknown` 时，仅当原调用从未到达设备（已取消、失败或过期且 `effect = none`）才允许，否则拒绝。放行后写入 `reply_status = 'unknown'`、`reply_invocation`，并把本次要申请的渠道写成 `unknown` 与对应的 `*_invocation`。被拒绝时不建调用，提示「该简历的自动回复已发出或已有未决调用；未派发，请先核对原记录」。
- 回执（`write_result` 事务内）：消息 `sent` 时写 `reply_status = 'sent'`、`reply_at`，并写一条出站沟通记录，内容为话术原文。调用失败但 `confirmed_items` 含已确认的发送事实（消息发出后、后续步骤失败）时同样按 `sent` 记录，做法与招呼跟进读 `confirmed_items` 一致。终态回执 `effect = none` 时写 `not_sent`，允许之后重试：这包括 CLI 核验不过，也包括设备领取后在输入前失败。其余保持 `unknown`。
- 渠道：回执明确给出的状态直接落库，`requested`、`disabled`、`not_sent` 各写各的；`skipped`（本次没轮到）写 `not_sent`；`unknown` 或未给出时保持预留时的 `unknown`。渠道状态是单次回执里的事实，不看整体 `effect`：消息发出后某渠道禁用时整体是 `applied`，该渠道仍是 `disabled`。

`original_intent` 把保存的 CLI 入参投影回模型入参 `{ resume_id, exchange }`，恢复时据此比对意图（经 `intent_matches`：`script_token`、`min_score`、`script_content` 只是服务端派发前消费的入参，不进 CLI 入参与已绑定调用的保存参数，也不参与投影，恢复比对前剔除——含显式 `None`，`normalize_provided_parameters` 会把显式传入的可选字段连 `None` 一起带上；评审修复 2026-12-19，2026-12-24 扩到新入参）。话术在下发时解析并固化进已绑定的调用，之后修改话术不影响进行中的这次调用，恢复时也不会重新解析。

`boss_inbound` 的简历不进入招呼跟进与轮询：`_BOUND`、`boss_poll` 都限定 `source = 'boss'` 且有已确认的招呼记录。

### 6.5 计费

- 读简历按份收简历识别费，口径与 `boss_resume_detail` 相同：姓名门通过后扣，未读到简历或未通过不扣。
- 回复按 `boss_send_to` 同价：价目表增加 `boss_inbound_reply`，取值与 `boss_send_to` 相同，一条消息加两个交换申请算一次调用。`pricing.py` 是唯一取价口，不需要改；`settings.py` 与 `configs/config.yaml` 同步。
- 消息没有发出的调用不收费：CLI 核验不过，或设备领取后在输入前失败，回执都是 `effect = none`，不扣费。失败结果不计费沿用既有口径，包括消息已发出但后续步骤失败的情况。

### 6.6 能力协商与兼容

三个新工具由插件清单声明。设备清单未声明对应工具时不派发，返回明确提示「需要升级 BOSS 插件」，判定方式同 `_declares_card_field`。旧插件的原有工具、任务恢复、结果上报不受影响；缺少新能力只影响牛人主动这一项功能。

## 7. 数据与配置变更

- `RESUME_SOURCES` 增加 `boss_inbound`。前端来源标签显示「牛人主动」，列表徽章与详情元信息同步。
- `SCRIPT_CATEGORIES` 末尾追加「主动应答」，前端 `JOB_SCRIPT_CATEGORIES` 同步。该分类在职位管理里照常增删改，只有排序第一条会被自动发送。
- 不新增表和列。处理记录、回复状态都放在简历行已有的 `boss_followup` JSONB 里。

## 8. 失败语义与安全

- 身份核验不过（重名、头像、账号、职位不符）时不点击、不发送，报 `UI_CHANGED`。
- 消息或交换申请点击后未核实，报 `EXECUTION_UNKNOWN`，不自动重试，提示人工核对。预留状态保证同一份简历不会被回复两次。
- 没有任何副作用的失败（回执 `effect = none`）记为未发送，可以直接重新调用，不扣费。结果未知的调用不会被再次派发。
- 简历读取失败或姓名门不过：不入库、不扣费。因为没有产生记录，下次扫描仍在名单内。
- 牛人未开放在线简历：返回 `no_online_resume`，不入库。
- 模型不能改写话术，也不能向未达标的简历发送。
- 「用户已对话术明确同意」只存在于对话里，服务端拿不到这个事实，靠智能体指引约束（2026-12-24 起由开局提问卡一次确认）。服务端兜底的是范围：即使智能体没等同意就调用，发出去的也只是扫描返回并经指纹核对的原文（职位配置话术，或用户自己在提问卡填写的话术），不是模型现编的内容；对象只限于达标的牛人主动简历，每份至多一次。
- 「我方已回复」只认带文字的我方消息。只发过图片或卡片的会话会被当作未回复，回复前会再核验一次，核验不过不发送。
- 所有点击都是真实鼠标，执行期间用户不能动鼠标，沿用既有规则。用户也不能按住 Ctrl：真实滚轮遇到 Ctrl 会改变页面缩放，输入守卫随即拒绝后续输入并报 `UI_CHANGED`（无副作用，浮层照常关闭），重新调用即可。缩放变化后拼接图宽度跟着变（100% 时 1460，90% 时 1314），不需要特殊处理。
- 不点击右上角账号区，定位时按类名排除 `top-profile-logout`。
- 真机上的发送、换电话、换微信属于真实写动作，验证前必须取得用户对具体牛人的明确授权。

## 9. 不在本次范围

- 批量合并：一次调用读取多个牛人。
- 「我发起」监控回复后交换的流程优化。
- 我方在 BOSS 上人工回复过、后台没有简历记录的会话：每次扫描仍会打开一次会话确认（不读简历、不扣费），靠 `limit` 取最近若干条来控制范围。积累明显后再考虑独立的会话处理记录表。
- 处理完成后自动还原沟通页的职位、标签与列表滚动位置。
- 近 30 天以外的会话，页面本身不展示。
- 旧插件增加新功能，必须升级插件。

## 10. 验证

- CLI：三个 operation 的 node:test，用脱敏后的快照夹具覆盖选职位、选标签、列表引用、身份核验、三种跳过、读取与 Esc 收尾、回复的分步回执。
- 服务端：真实 PostgreSQL 集成测试覆盖已处理过滤、来源标记、`boss_followup` 写入、未达标与无话术拒绝、重复回复拒绝、`unknown` 预留、渠道回执、旧设备未声明能力；回执用例用 CLI 真实返回的形状（核验不是成功结果加 `effect = none`，不是失败结果），覆盖不扣费与失败后可重试。
- 恢复契约测试逐工具校验：CLI 工具定义的入参形状能接受各自的调用参数，且不丢键、不改值。
- 前端：来源标签、话术分类、提示按钮的组件测试与构建。
- 真机：只读部分（扫描、读取）在用户已登录的 BOSS 页面验证；写动作部分单独取得授权后验证。

## 11. 2026-12-24 无人值守调整

客户使用时常不在电脑旁，原流程「扫描 → 展示话术 → 等同意 → 逐人读取 → 逐人回复」中的中途提问会让任务长时间卡住。本次把交互收敛为「开局一次问清、之后全自动」，服务端只加可选入参，缺省行为不变（兼容旧指引与进行中的任务）：

- **开局一张提问卡**（智能体行为约定，改在招聘智能体指引 `SUBAGENT.md`）：处理开始前用内置 `ask_user`（最多 5 题）一次问清职位（选项带各职位话术原文，来自 `boss_jobs_list` 新增的 `inbound_reply_script` 字段）、达标分数线（职位默认 `match_threshold` / 60 / 70 / 80，可自填）、话术（仅候选职位里有未配置话术时问，自由文本，留空则只筛选入库）、达标后怎么处理（回复并申请微信+电话 / 只申请微信 / 只申请电话 / 只筛选入库）、本次最多处理几人（10/20/50）。作答后不再提问，跑到汇总；点「忽略」或某题未答时只筛选入库、不回复。
- **用户填写话术随扫描传入**：`boss_inbound_scan` 新增可选 `reply_script_content`（1–2000 字，派发前校验：去首尾空白非空、不含 `{{`、按 UTF-16 码元计 ≤2000，与回复侧话术上限同口径）。职位未配置「主动应答」话术且传了该入参时，扫描结果的 `reply_script` 返回用户话术（`title` 为 `null`、`source: user`、token 按同一指纹口径，仅本次有效）；职位已配置时忽略该入参（`source: job`），两者皆无时仍为 `null`。`reply_script_content` 不进 CLI 参数与 durable 阶段参数（与 `limit` 同做法）。
- **话术经 `script_content` 带回并按指纹核对**：`boss_inbound_reply` 新增可选 `script_content`，与 `script_token` 一样原样取自开局提问卡里向用户展示的那份话术（职位配置的话术是 `boss_jobs_list` 返回的该职位 `inbound_reply_script`；用户填写的话术是 `boss_inbound_scan` 返回的 `reply_script`）。服务端按「简历关联职位 + strip 正文」重算指纹比对，一致即按带回正文下发，不再读取职位当前话术——处理途中同事编辑/换序职位话术不影响本轮。失配返回 `REPLY_SCRIPT_CHANGED`，含义从「须重新扫描并重新取得同意」变为「带回的话术与开局确认的不一致，该简历本轮不回复，继续处理其余人，结束时如实说明」。缺省（不传 `script_content`）时完全走既有路径（读取职位当前首条话术并核对指纹）。
- **本轮分数线 `min_score`**：`boss_inbound_reply` 新增可选 `min_score`（0–100）。传入后按 `match_score ≥ min_score` 判达标（`resolve_inbound` 随行取 `match_score`，库里为 INT，空为未评分），不再看 `match_status`；未达标的拒绝文案带实际分数与本轮分数线。省略时沿用 `match_status = matched` 口径。
- **恢复契约**：`script_token`、`min_score`、`script_content` 都是派发前消费的入参，不进 CLI 入参与 `original_intent` 投影，恢复意图比对（`intent_matches`）前统一剔除（含显式 `None`），durable 恢复不会因带这些入参误判 `LOCAL_PHASE_INTENT_CHANGED`。
- **渠道结果未知的只读复核与熔断**（智能体行为约定）：回复的某渠道返回 unknown 或 `EXECUTION_UNKNOWN` 时不重试、不点击，先 `boss_open_chat` 切到该会话再 `boss_read_chat` 只读读取，按我方最后一条消息之后的系统提示判断该渠道是否已申请；复核后仍未发出的连续 2 人即停止回复（其余只读取入库），结束时说明原因。
- `boss_jobs_list` 每个 `data.jobs[]` 附 `inbound_reply_script`（`title`/`content`/`token`，取该职位「主动应答」排序第一条，未配置为 `null`），服务层一次查询取全租户各职位首条（`first_inbound_reply_scripts`），不逐职位开连接。
- 指引变更同步冻结夹具：`tests/fixtures/agent_runner_master_v1/recruiting-operator/SUBAGENT.md` 与 `provenance.json` 的 `sha256` 同步刷新（升级恢复用例保持同指纹），`commit`/`purpose` 字段待提交后补记。
