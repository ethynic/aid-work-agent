# Web 会话如何展示 Agent 执行过程

2026-12-12 · 基于工作区 `174204a9f` 的源码、相关设计、测试用例和产品官方资料。范围为企业登录后的主会话，包含数字员工会话。以下为调研建议，未变更产品行为，未连接线上会话或实测浏览器。

## 先看用户会看到什么

建议把当前的最近四条事件改为**一句当前状态，按需展开最近活动，完成后保留折叠入口**。简单问答没有工具活动时，直接显示回复。复杂任务让用户能回答三个问题：现在在做什么、是否需要我操作、结果在哪里。

以“比较两份报价，整理差异表”为例。假设两次读取都成功，尚未返回正文，且期间没有其他事件。按现有模板，读取两份文件就足以占满四行。以下为基于文案的示意，文件名为虚构。

```text
对方正在输入中...
🔧 需要调用工具【读取文件「甲方报价.xlsx」】
✅ 读取文件「甲方报价.xlsx」完成
🔧 需要调用工具【读取文件「乙方报价.xlsx」】
✅ 读取文件「乙方报价.xlsx」完成
```

同一任务建议在原消息内更新，以下各行代表不同时刻，页面只保留当前状态。

| 时刻 | 默认视图 | 展开或操作 |
|---|---|---|
| 正在读第二份文件 | 正在读取「乙方报价.xlsx」　⌄ 最近活动 | 已读取甲方报价，正在读取乙方报价 |
| 读取结束，尚无下一步事实 | 已读取 2 份文件，仍在处理　⌄ 最近活动 | 保留两条读取记录，不推测正在比价或制表 |
| 需要补充信息 | 两份报价的税率不同，按哪种口径比较？ | 由已有提问卡承接答案，过去的活动收起 |
| 任务完成且有文件 | ▸ 最近活动 · 已读取 2 份文件　随后显示差异摘要及下载卡 | 点击可回看记录，下载卡始终在正文区 |

这里的“2 份”仅在能确认两个不同文件时使用。只有两次调用证据时用“读取文件 2 次”。文件名来自已有工具显示名，见 [读取工具](../../src/tools/file/read_tool.py#L108) 和 [显示名解析](../../src/services/agent_runner/runtime/tool_catalog.py#L141)。不根据工具名称猜测业务结果。

## 当前链路和显示规则

1. **入口与传输**。[企业会话路由](../../frontend/web/router/agentRoutes.ts#L10) → [ChatContainer](../../frontend/web/components/ChatContainer.vue#L38) → [useAgent.sendMessage](../../frontend/web/composables/useAgent.ts#L1357)。仓库配置启用 Runner，实际以 [capabilities](../../src/api/agent_runner_web.py#L125) 返回的 `web_enabled` 为准。启用时提交 Runner，按能力订阅 SSE 变更通知，[RunnerClient.observe](../../frontend/web/api/runner.ts#L239) 再 GET 权威视图并用轮询校正。通知只含版本等信息，没有逐字正文。禁用时走旧流式回调，普通模式没有 Runner 专属四条反馈。
2. **进度来源**。[执行引擎](../../src/core/agent_engine/engine.py#L396) 发出带 `toolCallId` 的开始和结果。工具进入等待时可先返回，恢复时也可能只发结果。[DurableControl.project](../../src/services/agent_runner/durable_control.py#L177) 分别记录 `progressMessages`、`verboseMessages`、正文及文件。[公开投影](../../src/services/agent_runner/presentation.py#L70) 筛选字段。模型调用、原始工具返回、内部推理均不适合作为用户时间线。
3. **合并与恢复**。[useAgent.applyRunner](../../frontend/web/composables/useAgent.ts#L483) 按会话保存视图，跳过旧版本。[runnerMessages](../../frontend/web/utils/runnerMessages.ts#L13) 合并结果元数据和快照，过滤冗余进度与失败预览，保留可下载文件。按 Runner 身份替换乐观消息与历史副本，按队列顺序排列。重复快照不能追加成新活动。后台终态可触发[侧栏完成标记](../../frontend/web/components/MenuSidebar.vue#L337)。
4. **显示**。[MessageList](../../frontend/web/components/MessageList.vue#L35) 只向最后一条助手消息传递会话处理提示。[MessageItem](../../frontend/web/components/MessageItem.vue#L76) 分别判断占位提示、正文、问题卡和过程列表。输入框上方另有[任务控制面板](../../frontend/web/components/chat/DurableTaskStatus.vue)及本地恢复操作。

| 场景 | 现有行为 | 对体验的影响 |
|---|---|---|
| 尚无正文 | 正在处理且符合占位条件时，取最近一条 verbose，否则显示“对方正在输入中...” | [策略提示](../system/agent-application-architecture-design.md#64-用户可见中间消息verbose)默认每轮最多一条，不能持续说明阶段变化 |
| 普通模式，有进度且 Runner 未结束 | 取过滤后最后 4 条，开始和结果各占一行。已出现正文时，占位消失，活动仍可显示在正文下方 | 4 条事件常只代表 2 次调用。先后两条可能同时说“需要调用”和“完成” |
| 询问、暂停、定时等待、中断 | [runnerActive](../../frontend/web/utils/runnerMessages.ts#L148) 仅排除 completed、failed、cancelled。等待时仍可展示旧活动，问题卡、等待说明和控制面板分别承接操作 | 未结束不等于仍在执行。若工具发出 start 后进入等待，先前的调用提示可能与待办同时出现 |
| 终态 | 四条活动消失。正文、文件和取消标记由 [ReplyContent](../../frontend/web/components/chat/ReplyContent.vue) 呈现。普通执行失败提示及重试挂在最近的用户输入旁，有部分产物会保留，无产物可省略空助手消息 | 用户难回看依据。单次工具“未完成”不等于整轮失败 |
| Debug | [URL 开关](../../frontend/web/composables/useDebugMode.ts) 开启时，实时块要求非 Debug，详情块要求非活动，Runner 执行中两块均不显示。结束后有记录才显示详情，收起取前 5 条并限高 96px | 计划 M7 写有执行中去重，当前模板两个条件实际互斥。调试应增加信息，保留普通用户的当前状态 |

文档差异：[架构 §6.4](../system/agent-application-architecture-design.md#64-用户可见中间消息verbose) 记载技术事件默认隐藏，[Runner 计划 M7](../plans/plan-agent-runner-service.md#L649) 后续增加 Web 四条活动。本文以当前模板和[现有组件用例](../../frontend/web/__tests__/components/MessageItem.progressFailure.test.ts)为准。官网访客 [WebC](../../frontend/web/utils/webCStatusLine.ts) 已采用排队单列、无进度兜底、正文或提问出现后让位的单行规则。企业端可沿用这套优先级，增加回看入口。

## 主流产品中值得采用的做法

| 官方资料 | 已公开的交互 | 在本项目的取舍 |
|---|---|---|
| [VS Code Copilot Chat](https://code.visualstudio.com/docs/chat/chat-overview) | 实验性进度设置中，Compact 默认预览执行中的工具，已完成组自动收起，可改成展开模式 | 最适合先借鉴。保留当前动作，过去的步骤交给用户展开，不急于增加显示偏好设置 |
| [Claude Cowork](https://support.claude.com/en/articles/13345190-get-started-with-claude-cowork) | 分步反馈，执行中可补充方向，交付物可预览和下载 | 让提问和文件在消息里直接可用。补充指令遵守现有 Runner 可接受的控制类型 |
| [ChatGPT Deep Research](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt) | 开始前可调整研究计划，执行时跟踪进度和调整方向，完成后可查活动历史与来源 | 重型调研适合保留过程与来源。仅在有真实计划或来源时展示，普通问答无需确认计划 |

## 优化顺序与边界

**优先做前端展示。** 从现有 RunnerView 给消息保留状态和等待类型，复用现有控制状态判定。普通模式和 Debug 共用同一状态行。以任务状态决定用户该做什么，以工具记录补充发生过什么。

- 排队显示“排队中”。运行时使用当前可确认的动作，缺少动作时用仍适用的策略提示或“正在处理”。有结果后旧的开始文案退出当前行。收尾显示“正在完成任务”。
- 等待用户时优先提问卡或核对说明。定时等待保留已有唤醒时间。暂停、恢复中、中断、停止中沿用现有控制面板，不重复按钮或产生新的执行入口。无新通知时不根据静默时长推断卡死。
- 有正文后，收起默认活动并让正文占主位。用户主动展开时保留其选择，避免每次快照刷新都折叠。终态保留有实际内容的摘要，纯问答不加空壳。失败无助手消息时沿用用户消息旁的失败入口。取消、失败保留已产出文件，避免显示全局成功。
- 在 [runnerMessages.ts](../../frontend/web/utils/runnerMessages.ts) 既有映射之后生成展示列表，保留原事件供文件提取和调试。在同一任务内仅配对身份明确的开始与结果，遇到缺 ID、歧义或孤立结果就按已知事实显示。连续同类成功活动可以按次数折叠，失败、待确认和不同对象的明细应能查到。只呈现面向用户的动作和结果状态，不展示任意参数、异常、原始返回或模型思考。
- [持续任务压缩](../../src/services/agent_runner/continuous_history.py#L66)会把进度窗口缩至最近 48 条事件。入口用“最近活动”，不承诺完整审计。旧流式与历史消息缺少状态时保留原行为，不能从最后一条 start 推断仍在工作。

**有证据再加业务阶段。** 现有公开快照没有通用计划总步数，[子执行事件](../../src/services/agent_runner/runtime/child.py#L94)的归属字段也未进入公开进度投影。暂不按事件数算百分比、推算剩余时间或绘制父子任务树。若需要“已核对 12/30 条”，由对应业务提供稳定计数与范围，再决定是否扩展公开契约。首轮无需新建 SSE、数据库表或额外模型调用。

## 建议验证的真实场景

| 场景 | 用户可验证的结果 |
|---|---|
| 普通问答与两份文件对比 | 前者无多余历史入口，后者每次调用只占一条，完成后能展开且文件可下载 |
| 工具发起澄清后收到答案，或定时等待后唤醒 | 当前动作不会遮住问题或重复控制，恢复后更新原消息 |
| 单次工具失败后继续、整轮失败、用户停止 | 三种结果清晰区分，部分文件保留，活动不泄露错误详情 |
| 切换会话、刷新、重复快照、压缩历史 | 不串会话、不重复累计，孤立结果不虚构开始或耗时 |
| 窄屏、用户上滚阅读、Debug | 长文件名不挤掉操作，手动展开时不强制跳到底，Debug 执行中仍有反馈 |

建议用相同任务做现状与候选交互对照，让使用者指出当前动作、是否要介入、已交付文件在哪里，记录答对率和找到答案的时间。以上为验收建议，尚无用户实测数据。
