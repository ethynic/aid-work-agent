# i18n 遗漏页面全量清扫计划

> **背景**：多语言支持主体（P0~P4，见 [design-i18n-multilanguage-support.md](../system/design-i18n-multilanguage-support.md)）已交付，但仍有大量页面/组件存在硬编码中文，未接 `$t()`。本文档是 2026-12-02 全量扫描的遗漏清单与分批处理计划。
>
> **规范依据**：[.claude/rules/i18n.md](../../.claude/rules/i18n.md)（key 规范、双 locale 同步、`check:i18n` 阻断）、术语表 [i18n-terminology.md](../system/i18n-terminology.md)。

## 1. 扫描方法与统计

- 扫描范围：`frontend/web/` 全部 `.vue` / `.ts`（排除 `node_modules`、`__tests__`、`vendor`、`i18n/` 资源文件本身）
- 口径：**非注释中文行**（template 区含 `<!-- 中文 -->` 注释行单独计、script 区剔除 `//` / `/* */` 注释后计数）
- 结果：**219 个文件含非注释中文**；其中完全未接 `$t()` 且 template 含中文的约 90 个（重灾户），另有约 30 个"半接"（已有 `$t` 调用但仍有残留）

## 2. 分类口径

| 类 | 定义 | 处理 |
|----|------|------|
| A | 租户前台/普通用户可见的固定文案 | 本计划分批处理 |
| B | 平台管理后台（portal，/portal 路由） | 按规范豁免暂缓，仅登记（新代码仍须 `$t()`） |
| C | 非用户可见：api 层 throw/console 错误信息（开发者向）、utils/composables 纯逻辑文案、路由配置、业务数据 | 不处理；其中**会冒泡到 UI 展示的错误文案**在对应页面批次时甄别（展示层优先按 `error_code` 本地化） |
| C | `clients/` 下的国内专用客户端（wecom-cli 企业微信、weixin-cli 微信、boss-resume-assistant Boss直聘等） | 用户裁决（2026-12-02）：仅面向国内场景，不做多语言，**永久豁免**，后续审计不纳入扫描范围 |

## 3. 批次划分（A 类，串行执行）

> 每批由一个子智能体独立完成：抽词 → `zh-CN` 事实源 → `en` 补译 → 模板替换 → `npm run check:i18n` + `npm run typecheck` → 提交推送。**串行执行**，避免并行修改 `i18n/index.ts`、`common.ts` 等共享文件冲突。每批完成后在下方状态列打勾。

| 批次 | 域 | 文件（非注释中文行数） | 新 locale 模块 | 状态 |
|------|----|------------------------|----------------|------|
| B1 | 工作日报/成果 | reports/PersonalDailyReport.vue(52)、WorkOutcomes.vue(69)、ReportPushSettings.vue(23)；api/workReports.ts(9)、workOutcomes.ts(5) 仅甄别 UI 可见文案 | reports | ✅ 已完成（6d30e073） |
| B2 | 招聘/作智能体 | recruiting/JobDetail.vue(65)、JobFormModal.vue(55)、ResumeDetail.vue(51)、ResumeInviteTab.vue(44)、ResumeLibrary.vue(44)、JobLibrary.vue(21)、ResumeCommTab.vue(21)、jobRequirementsForm.ts(31)、recruitingDisplay.ts(7)；api/recruitingOperator.ts 甄别 | recruiting | ✅ 已完成（425587a3） |
| B3 | 微信营销 | weixinMarketing/AutomationEditor.vue(80)、AutomationList.vue(60)、RunDetail.vue(60)、GroupBindingPicker.vue(51)、EventSourceSettings.vue(50)、AssetLibrary.vue(37)、TriggerEditor.vue(34)、ContentBlockEditor.vue(18)、MessagePreview.vue(4)、weixinDisplay.ts(44)；api/weixinMarketing.ts 甄别 | weixinMarketing | ✅ 已完成（1a9a534d） |
| B4 | 微信会话 | weixinConversation/WeixinGroupTracking.vue(77)、WeixinFriendRequests.vue(49)、WeixinSchedules.vue(34)、WeixinDailySummary.vue(30)；api/weixinConversation.ts、weixinAgent.ts 甄别 | weixinConversation | ✅ 已完成（b0b0cee6） |
| B5 | 连接/邮箱 | connections/ConnectMailboxDialog.vue(28)、ApiConfigTab.vue(23)、ConnectMailbox.vue(23)、EnvVarsTab.vue(21)、ConnectionCenter.vue(9)、ExternalSystems.vue(12)、mailboxBrands.ts(88)；api/connections.ts、connectMailbox.ts 甄别 | connections | ✅ 已完成（9604c743） |
| B6 | 行程旅游 | travel/HotelManager.vue(54)；半接补漏：FeeManager.vue(9)、AttractionManager.vue(8)、GuideManager.vue(5)、MealManager.vue(5)、VehicleManager.vue(5)；api/travelQuote.ts 甄别 | travel（复用既有域，补 key） | ✅ 已完成（52aa56c9） |
| B7 | 视频创作 | video-agent/AssetLibrary.vue(45)、PromptLibrary.vue(37)、VideoLibrary.vue(32) | videoAgent | ✅ 已完成（f4ab2931） |
| B8 | 售后/投诉/社媒 | after-sales/TicketList.vue(46)、ReturnList.vue(23)；complaint/ComplaintList.vue(4)、ComplaintStats.vue(1)；social-media/AccountPublishWorkbench.vue(85)；api/afterSales.ts、complaint.ts 甄别 | afterSales / socialMedia（complaint 复用既有 misc.complaint，零改动） | ✅ 已完成（ff21521c） |
| B9 | 顶层通用页 | AllSessions.vue(38)、DigitalEmployeeManager.vue(35)、MyDigitalEmployees.vue(18)、UniversalLogin.vue(23)、SettingsDialog.vue(12)、PageMetaSelector.vue(11)、share/TaskResultSharePage.vue(11)、SharedReplyPage.vue(9)、BaseBusinessLayout.vue(4) | misc（既有域补 key，通用页可拆 common） | ✅ 已完成（4a1f4bcc） |
| B10 | 通知中心 | notifications/ 下 8 个卡片+入口（WecomTaskNotifyCard 33、DingTalkNotifyCard 27、FeishuTaskNotifyCard 27、GlobalNotificationSession 15、WecomBindCallback 19、NotificationSettings 13、NotificationEntry 9、api.ts 2）、client.ts(28)、components/notifications/NotificationBell.vue(8) | notifications | ✅ 已完成（8a586a29） |
| B11 | saas 租户前台页甄别 | 已甄别（2026-12-02）：A 类 16 组件（/t/ 路由或共享公开页），拆两轮处理——B11-1 大件 5 个（NotificationRules 142、WechatMpContent 97、OfficeSessions 45、TenantTokenUsage 47、ReplyStyleManager 47）；B11-2 其余 11 个（ResetPassword 36、TenantSettings 33、TenantLogin 28、WebSessions 28、ScreenViewerModal 15、TenantRechargeRecords 11、AbusePolicyEditor 9、ExternalCustomerService 3、TenantUserManager 3、BehaviorLogs 1 等）；portal 专属 21 组件豁免登记见 §4 | saasTenant | ✅ 已完成（B11-1 6785ec6e + B11-2 4b8bf5bc） |
| B12 | 半接组件补漏 | 已有 `$t` 但残留中文的组件：KnowledgeBase.vue(10)、AgentDefinitionManager.vue(9)、ChannelConfig.vue(18)、scheduled/TaskPlanView.vue(9)、webC/WebCChat.vue(13)、WebCService.vue(10)、aiLeadGen/ContactList(2)/LeadList(2)/useLeadGenList(2)、followup/SalesRepManager(6)/FollowupRecords(2)、chat/ChatContainer(7)/QuestionCard(6)/VideoGenParamsDialog(6)/ChatToolbar(3)/toolbar-buttons/registry(2)、MessageItem.vue(4)、AttachmentPreviewPanel.vue(12)、ChatInput.vue(1)、complaint、ui/ImageGallery(9)/DownloadFileCard(10)/LogoUpload(7)/FullscreenTextEditor(22)/FullscreenJsonViewer(13)/FullscreenPicker(5)/MyTextarea(6)/BaseModal(6)/BasePagination(2)/BaseTable(1)/HelpExpand(1)/JsonCopyButton(2)/MenuIcon(1)/AgentIcon(1)/PdfCanvasPreview(4)/FileTypeIcon(1) 等 | 复用各既有域 | ✅ 已完成（B12-1 500048dc + B12-2 ecddc773） |
| B13 | 枚举显示映射 | api/enums.ts(58)、api/saasTenant.ts(50)、api/wecomProxy.ts(28)、api/dataSource.ts(27) 等映射表中文 label——**改组件层本地化，动核心枚举结构，放最后单独评估** | — | ✅ 已完成（bfcc3b0b） |
| B14 | B13 验收缺口补漏（收尾批） | pages/DataSourceManager.vue(174，B13 验收发现的原扫描遗漏 A 类页)、composables/useCreditCheck.ts(4，余额 toast) | saasTenant（既有域补 dataSource/credit 分区，零新建模块） | ✅ 已完成（048c5122） |

## 4. C 类豁免登记（不处理）

- `api/*.ts` 的 `throw new Error('中文')` / console 文案（约 40 个文件，各 1~28 行）——开发者向错误信息；用户可见错误展示由调用方按 `error_code` 本地化（P2 已收口）。**注意**：批次处理对应页面时，若发现某条 api 文案直接冒泡到 UI 且无 error_code，在该批次顺手补 error_code，不改 api 原文。
- `utils/`（webCDiagnostics、sessionGreetings、runnerMessages、askForm、continuousIntent、envLabel、download、quickPrompts、webCStatusLine、webCProgress 等）——日志/内部逻辑文案。**例外甄别**：`sessionGreetings.ts`、`runnerMessages.ts`、`webCStatusLine.ts` 若拼接进用户可见消息需在 B12 核对。
- `composables/` 纯逻辑（useAgent 76 行多为 console 过程日志——按既有裁决长期保留且非 UI 文案；useScreenViewer、useImport、useTheme、useCreditCheck、useModalCloseGuard、useSession、useDesktopUpdater、useSubagentList 等）。
- `router/agentRoutes.ts`（页面标题配置——由 MenuSidebar/AppHeader 渲染处统一 `$t()`，B12 核对渲染层）。
- `platform/desktopRuntime.ts`、`app/bootstrap.ts`、`notifications/api.ts` 少量日志文案。
- **portal 管理后台专属**（B 类豁免，暂缓；2026-12-02 经路由甄别确认，共 21 个）：PortalLayout、SystemHealthMonitor、TenantMgmt、TenantRecharge、TenantActivationCodes、TenantDataSources、DbSyncSourceCard、PlatformTokenUsage、DailyCreditUsageModal、DailyCreditUsageDetailModal、WecomScheduledSendPrice、ClientUsageLogs、ErrorLogs、SystemReplyStyleManager、TraceBrowser、SessionTraces、TraceDetail、ContextCompressionManager、WechatMpPortal、RedisCacheManager、GuidesCenter。甄别依据：仅挂 `/portal` 路由（含经 TenantMgmt/PlatformTokenUsage 等父组件间接引用）；TenantLogin/ResetPassword 虽同时挂 portal 路由，但属公开登录页（租户用户也用），归 A 类

## 5. 执行纪律

1. **key 命名**：`<域>.<区域>.<语义名>`，禁止中文当 key；复用 `common.*` 已有 key（保存/取消/删除/查询/重置等）。
2. **中英同步**：zh-CN 为事实源先加，en 立即补译；术语表短译法优先（菜单层「数字员工」= Agents 等）；跑 `npm run check:i18n` 必须绿。
3. **不改语义**：只抽词不重构；插值统一 `{name}`；英文复数用 vue-i18n pluralization。
4. **业务数据不翻译**：后端返回的动态内容原样展示；甄别「后端固定文案冒泡到 UI」时优先补 `error_code` 映射而非前端写死译文。
5. **构建验证**：每批 `npm run check:i18n` + `npm run typecheck`；B9/B12 这类大范围批次追加 `npm run build`；涉及布局的空间敏感位置（菜单/按钮/表头）用 en locale 目测走查。
6. **提交纪律**：分支 `feat/i18n-coverage-sweep`；`git add` 逐个点名；提交前 `git fetch` + 重核 HEAD；每批一次提交并推送。合并 master 须用户确认。
7. **测试**：`__tests__/` 下既有组件测试若断言中文文案需同步改 `$t()` 期望（mock i18n 全局安装模式，参考 i18n P1 知识库批次先例）。

## 6. 验收口径

- 全部批次完成后：`npm run check:i18n` 绿、`npm run build` 绿、扫描脚本复跑 A 类文件非注释中文行数归零（C 类豁免除外）
- en locale 下对高频页面（对话、工作日报/成果、知识库、AllSessions）做一轮目测走查（布局溢出/截断），缺口登记回本文档 §7

### 6.1 验收记录（2026-12-02，B13 收口轮）

**扫描复跑**（口径：非注释中文行，剔除行首 `<!--` / `//` / `/*` 注释与 console；排除 node_modules/__tests__/vendor/i18n 资源）：

- 全仓 `frontend/web`：164 文件 / 1765 行残留（含 C 类豁免全集）；对照计划初扫 219 文件，A 类批次覆盖面已收敛完毕
- **B13 改造文件残留归零**：`api/enums.ts`、`api/wecomProxy.ts`、`components/saas/AttachmentCard.vue`（顺带收口）均 0 行
- **§3 各批次 A 类组件残留逐行甄别**：全部为豁免类——`console.error/warn` 开发者日志、HTML 块注释延续行、后端哨兵值比较字面量（`'新会话'`、`'[语音消息]'`、`'不限'`）、code->key 映射表的中文存储值键（JobDetail 分类映射 8 行、ComplaintList slug 映射 6 行）、seedDemoFlow 业务数据（AccountPublishWorkbench）、语言自称不翻译（LanguageSwitcher「简体中文」、TenantAgentCustomizeDialog `<option>中文`）。无真实 UI 硬编码残留
- **api 层残留**：全部为 `throw` 兜底文案 / console（§2 C 类）；其中 B13 已甄别登记见 §7
- **验收发现新缺口**（原扫描遗漏的 A 类文件）：`pages/DataSourceManager.vue` 挂 `/t/:tenant_id/data-sources` 路由（租户前台 A 类），非注释中文 174 行、0 处 `$t()`——不属 §3 任何批次清单，登记为后续专项批次缺口（见 §7）

**构建与测试验证**：

- `npm run check:i18n`：9 用例全绿（zh/en 同构 + 占位符校验通过）
- `npm run typecheck`：零错误
- `npm run build`：1m14s artifact 通过（1244 bundled modules）
- 全量 `vitest run`（144 测试文件 / 1306 用例）：1303 通过 + 3 失败，失败甄别——`useAgentRunner.test.ts` 2 处为**存量陈旧断言**（断言 errors.ts P2 期改词前旧文案「积分不足，请充值后重试。」，B13 未触碰 errors.ts/useAgentRunner，属 185b516d 遗留，本批已顺手修正断言对齐现词）；`WeixinGroupTracking.test.ts` 1 处为双 vitest 实例并跑资源竞争 flake（单独/小批量重跑两轮均过）。修正后相关文件 98 用例全绿，**B13 改动零回归**
- en locale 目测走查（§6 高频页面）：本轮未执行可视化走查，登记为遗留（无浏览器验证环境；各批 en 译文均为短译法 + 弹性布局，风险面有限）

## 7. 已知缺口与遗留

- （B1 甄别，2026-12-02）`src/api/work_reports.py` / `work_outcomes.py` 的 `HTTPException(detail=中文)` 无 `error_code`，且前端 `alert(e.message)` / errorMessage 会把中文 detail 原样展示（PersonalDailyReport / WorkOutcomes / ReportPushSettings 三个入口）。后续批次按 i18n.md §2.4 补 error_code 四处登记，或用户裁决豁免
- （B1 遗留）工作日报/成果页渠道分布徽章 label 依赖 `api/enums.ts` 中文映射（`getChatRecordSourceTypeInfo`），随 B13 枚举批次处理；en locale 下报告页布局目测走查留待验收阶段（§6）。**已闭环（B13）**：`getChatRecordSourceTypeInfo` 改内部经 `i18n.global.t` 按当前 locale 取词（`enums.sourceType.*` key），返回形状 `{label, color}` 不变，PersonalDailyReport 渠道分布徽章零改动接入
- （B2 甄别，2026-12-02）`api/recruitingOperator.ts` 无 throw/console 中文；中文为注释 + 4 个展示标签映射（`MATCH_STATUS_LABELS` / `COMM_DIRECTIONS` / `COMM_CHANNELS` / `INVITATION_STATUSES`）——标签已由组件层 `recruiting.resume.match.*` / `recruiting.comm.*` / `recruiting.invite.status.*` locale key 取代，api 内映射不再被组件引用（仅测试 mock 残留），可在后续清理批次删除；不涉 error_code 缺口。**已闭环（B13）**：4 个映射已删除（grep 确认零业务引用），3 个测试 mock 同步修剪（JobDetail/JobLibrary/ResumeDetail.test），相关 49 用例全绿
- （B2 业务数据豁免）BOSS 筛选档位值（`jobRequirementsForm.ts` 的 `DEFAULT_REQUIREMENT_OPTIONS`：经验/学历/薪资/活跃度/院校等）、话术分类存储值（`JOB_SCRIPT_CATEGORIES`：初次开场/了解摸底/追问细节/邀约推进）与「不限」哨兵值为后端存储/匹配语义，按「业务数据不翻译」原样保留；随 B13 评估是否做展示层映射。**B13 评估结论**：①BOSS 筛选档位维持豁免——存储值与显示值同源（表单选项 value 即发送给 BOSS 的匹配值），且与 `'不限'` 哨兵比较、薪资正则解析深度耦合，做展示层映射需把表单 value 改码并双向映射，违反「只抽词不重构」；②话术分类已完成展示层映射——JobDetail 新增 `SCRIPT_CATEGORY_KEYS`（存储值 -> `recruiting.job.script.category.*` key），分类下拉与分组徽章展示走 `$t()`、未知值原样返回，存储值不动
- （B3 甄别，2026-12-02）`api/weixinMarketing.ts` 客户端兜底文案 4 处直接冒泡 UI——`网络异常，请求未送达（可重试）` / `请求失败（HTTP {status}）` / `网络异常，上传未送达（可重试）` / `上传失败（HTTP {status}）`，经各组件 `toast.error(e.message)` 与页面错误槽直出（zh-only）；`素材预览加载失败` 被调用方静默吞掉不展示。后端 `src/weixin_marketing` 错误 detail 为中文且无 i18n error_code，但 envelope 带稳定业务码 `WX_ERROR_CODES`——后续批次可按 i18n.md §2.4 前端按 code 本地化，或补 error_code 四处登记
- （B3 遗留）`useModalCloseGuard.confirmMessage`（`当前页面有未保存的修改，是否保存？`）经 AutomationEditor 脏检测确认框冒泡 UI（zh-only）——composable 层文案随 B12 处理；本批组件内确认框标题/按钮已接 `$t()`
- （B4 甄别，2026-12-02）本域无 `api/weixinConversation.ts`，实际 API 文件为 `api/weixinAgent.ts`（含 presets 中文 label）+ `api/localTools.ts`（DailySummary 设备/提交/查询共用）。`api/weixinAgent.ts` 的 `WeixinAgentError` 兜底文案 `微信 Agent 请求未完成，请重试。` 与后端 `detail.error`（中文，如 `总结记录不存在`）经各组件 `(error as Error).message` 直出 UI（submitError / batchError / retryError / uploadError / deviceError / pollError 等十余处），无 error_code 展示映射；envelope 带 `detail.code`（`WeixinAgentError.code`）——后续批次可按 i18n.md §2.4 前端按 code 本地化，或补 error_code 四处登记。`api/localTools.ts` 的 `ensureSuccess` 中文兜底（查询设备列表失败…等 8 处）同样经 message 直出 UI 且无 error_code，该文件与本地工具页共用，随 B5/后续批次甄别
- （B4 遗留）`api/weixinAgent.ts` `presets` 中文 label 属 UI 展示词，已由组件层 `weixinConversation.preset.*` locale 映射取代，组件不再读 api label（api 原文未动），可随后续清理批次删除；无 error_code 缺口以外的新增注册项。**已闭环（B13）**：`presets` 改纯 id 数组（`readonly Preset[]`），WeixinSchedules / WeixinGroupTracking 两消费组件同步改为按 id 取词
- （B5 甄别，2026-12-02）`api/connectMailbox.ts` 三个 throw（`获取/保存/删除邮箱配置失败`）均不冒泡 UI：`ConnectMailbox.load()` catch 只切本地化 error 视图、保存 throw 在弹窗内转 `errorCodes` 走本地化失败提示、删除 throw catch 走本地化 toast——无 error_code 缺口
- （B5 甄别，2026-12-02）`api/connections.ts` 的 `message: '尚未实现'`（3 处）为 Phase 2 占位 stub 返回值，当前无任何 UI 调用路径；Phase 2 填充实现时按本文档 §2 C 类口径甄别
- （B5 甄别，2026-12-02）`api/localTools.ts` 的 `ensureSuccess`/`throwApiError` 中文兜底（查询设备列表失败…等 8 处 fallback + 后端 `detail.error` 中文直出）经 `Error.message` 冒泡 UI（本地工具设备页 alert、微信总结页 submitError/pollError，与 B4 登记一致），无 error_code 展示映射。该文件与本地工具页/微信总结页共用，随对应组件批次处理或按 i18n.md §2.4 补 error_code；本批不改 api 原文。另 `ExternalSystems.handleOpen` toast 直出的 `result.message` 为后端动态文案，按「业务数据不翻译」原样展示，非固定文案缺口
- （B5 遗留）`mailboxBrands.ts` 中文原文保留为兜底与测试基准（品牌名专名不翻译）；`ApiConfigTab` / `EnvVarsTab` 共 4 处 `console.error` 中文为开发者日志，C 类豁免保留
- （B6 甄别，2026-12-02）`api/travelQuote.ts` 中文全部为 `throw new Error` 开发者/兜底文案（约 38 处）+ 导出文件名参数（`酒店知识库数据.xlsx` 等属业务产物文件名）。逐链路核对：列表/搜索/详情/删除/更新/导出的 throw 均被组件 catch 后走本地化 `alert(t(...))` 或 console，message 不冒泡 UI；**唯一冒泡通道是导入链路**——`useImport.ts` 各 composable `alert(e.message || '导入失败')` 会把 api throw（如 `导入酒店知识库失败`、`获取下载票据失败`）与后端 `err.detail`（中文）直出 UI，无 error_code；后端 travel 导入接口错误 detail 同为中文。后续按 i18n.md §2.4 补 error_code 四处登记，或随 composables 层文案批次（B12）处理；本批不改 api/composable 原文
- （B6 甄别，2026-12-02）5 个半接组件（FeeManager/AttractionManager/GuideManager/MealManager/VehicleManager）的残留中文经逐行核对**全部为 `console.error/warn` 开发者日志**（9/8/5/5/5 行与计划口径完全吻合），C 类豁免保留，模板与 UI 文案已全量 `$t()`，本批零改动
- （B7 甄别，2026-12-02）`api/videoAgent.ts` 中文**全部为文件头/区块注释**，无 throw/console/UI 冒泡文案，无 error_code 缺口。三组件残留中文仅 HTML 注释（C 类豁免）。`formatTime` 的 `toLocaleString('zh-CN')` 已随本批改为按当前 locale（`locale.value`）渲染；scene/source/category 映射未知值由组件层 `te()` 判断后原样返回（业务数据不翻译）。`__tests__` 无 video-agent 组件测试，无测试改动
- （B8 甄别，2026-12-02）complaint 两组件（ComplaintList/ComplaintStats）经逐行核对**早已全量接入 `$t()`**（P 期已建 `misc.complaint.*` key 含状态/紧急度/情绪/分类 slug 映射），计划口径的 4+1 行残留中文实为**注释与 `console.error`**（C 类豁免），本批零改动
- （B8 甄别，2026-12-02）`api/afterSales.ts` / `api/complaint.ts` 中文 = 文件头注释 + throw 兜底文案（`查询工单列表/详情失败`、`查询退换货记录失败`、`查询投诉列表/详情/统计/交互记录失败` 等）。冒泡链路核对：唯一冒泡点是 TicketList `openDetail` 的 `alert(e.message || t('afterSales.msg.loadDetailFailed'))`——后端 `json.error` 为空时兜底 `查询工单详情失败`（zh-only）直出 UI；列表/退换货/投诉各加载入口 catch 仅 `console.error` 不冒泡。后端错误 `json.error` 为中文动态文本且无 `error_code`，按「业务数据不翻译」原样展示；后续按 i18n.md §2.4 补 error_code 四处登记
- （B8 遗留）AccountPublishWorkbench 的 `seedDemoFlow` 示例草稿种子内容（母版标题/brief/事实、平台版本正文、审核备注）为写入 DB 的帖子文案类业务数据，按「业务数据不翻译」保留中文；`toLocaleString()` 已随本批改为按当前 locale 渲染
- （B9 甄别，2026-12-02）分享页 locale 链路确认存在：`shareRoutes` 挂在主应用 `bootstrapApplication` 内，`initLocale()` 在应用启动时无条件按「localStorage 显式偏好 > 服务端已生效标记 > navigator.language > zh-CN」解析并加载语言包（无登录态故无租户默认/用户服务端偏好来源，属预期），分享页可直接接 `$t()`，无需新增机制。公开登录页 UniversalLogin 同链路
- （B9 甄别，2026-12-02）九组件残留中文经终检**全部为 `console.error` 开发者日志**（AllSessions 1 / DigitalEmployeeManager 2 / MyDigitalEmployees 2 / UniversalLogin 1），C 类豁免保留。`toLocaleString('zh-CN')`（TaskResultSharePage.finishedAt）已改为按 `getDisplayLocale()` 渲染；AllSessions.formatTime 相对时间（刚刚/X分钟前/M月D日）接 `misc.allSessions.*` 插值 key
- （B9 复用）大量词条复用既有 key 零新增：`menu.sessions.{allSessions,empty,renameTitle,renamePlaceholder}`、`menu.context.{rename,delete}`、`menu.toggleSidebar`、`menu.mainAgent`（CEO智能体）、`menu.myAgents`、`chat.session.{defaultTitle,confirmDelete}`、`common.state.{loading,loadingMore,noMore,saving}`、`common.button.{cancel,confirm,delete,save}`；新增 `common.button.retry`（重试，通用按钮词）。新增 key 全部落在 misc 既有域的 8 个新分区（allSessions/builtinAgents/myAgents/login/settings/pageSelector/share/businessLayout），未新建 locale 模块
- （B9 测试）`MyDigitalEmployees` / `SharedReplyPage` / `TaskResultSharePage` 三个测试文件断言的中文文案在 zh-CN locale 下原文不变（setup.ts 全局安装真实 i18n），72 个相关用例全绿，零测试改动；PageMetaSelector/SettingsDialog 在既有测试中为 stub，不受影响
- （B10 甄别，2026-12-02）`notifications/api.ts` 中文为 `NotificationApiError` 构造器按 HTTP status 映射的用户可见错误文案（409/401/403/404/兜底，经 NotificationEntry/NotificationSettings catch 的 `e.message` 直出 UI）+ `notificationRequest` 超时 throw——均会冒泡 UI，已在构造点经 `i18n.global.t('notifications.api.*')` 取词（参照 useAgent.ts `i18n.global` 在组合式函数外安全可用的先例），zh-CN 原文不变，api.test.ts 的安全文案断言不受影响
- （B10 甄别，2026-12-02）`notifications/client.ts` 28 行中文**全部为 `throw new Error` 用户可见错误文案**（enable/disable/cleanupPending 等流程经 NotificationSettings `action()` catch 直出 UI），非 console/状态标记——已按 17 个语义在构造点接 `i18n.global.t('notifications.client.*')`（28 处 throw）。client.test.ts / client.independent.test.ts 断言的「通知绑定已变化」「账号已变化」等 zh-CN 原文不变，41 用例全绿
- （B10 豁免）`GlobalNotificationSession.vue` `load()` 内 6 处 `throw new Error('中文')` 被 catch **丢弃**（统一替换为本地化 `notifications.session.viewFailed`），不冒泡 UI，按 C 类保留原文；`NotificationBell.vue` 3 处 console（未读数获取/加载/标记已读失败）为开发者日志 C 类豁免；三渠道卡片与回调页 ERROR_TEXT 映射表已改 `ERROR_KEYS`（code -> locale key）+ `t()` 取词
- （B10 复用）`common.button.{close,refresh,retry}`、`common.state.loading` 复用既有 key；业务数据不翻译：通知正文/标题（NotificationBell item.title/body）、会话标题、任务名、后端已本地化模板内容原样展示
- （B10 测试）7 个组件/流程测试文件断言的中文文案在 zh-CN locale 下原文不变（setup.ts 全局安装真实 i18n），100 个相关用例全绿（59 + 41），零测试改动
- （B11-1 完成，2026-12-02，6785ec6e）saas 租户前台 5 个大件组件接入 `$t()`，新建 locale 模块 `saasTenant`（index.ts 三处登记，zh/en 同构约 280 key，check:i18n + typecheck + NotificationRules.recipientMode 2 用例全绿，测试断言 zh-CN 原文不变零改动）。**B11-2 待续**（其余 11 个 A 类组件）
- （B11-1 甄别，2026-12-02）帮助文字处理口径：NotificationRules 的 HelpExpand（操作指引 8.8）与正文引导、ReplyStyleManager 的 8.5 帮助段均只抽词不改语义，两条「帮助文字与操作指引同步」注释保留并注明 i18n 抽词口径；webhook 帮助弹框内嵌 `<b>` 的步骤文案拆为 pre/bold/mid/post 多 key 在模板拼装（无 v-html，避免 locale 消息携带 HTML）
- （B11-1 甄别，2026-12-02）错误码映射收口：NotificationRules `showError` 的 17 个稳定业务码（NOTIFICATION_*）改 `code -> locale key` 表，fallback 统一走 `error.withDetail`（`{msg}（{detail}）`）插值；后端 envelope 的 code 是机器可读值，前端按语言渲染文案（与 B10 ERROR_KEYS 同模式），无 error_code 四处登记缺口
- （B11-1 业务数据豁免）映射表全部改 `code -> locale key` 函数、未知值原样返回：公众号来源/运行状态/触发方式/条目状态/动作、文章 status/processing_status 原始枚举值（active/pending 等）展示原样保留；导入结果 `res.message`、后端 `json.error` 动态文案原样展示；`'[语音消息]'` 为与后端存储哨兵值的比较字面量（非展示文案）保留
- （B11-1 遗留）OfficeSessions 的 `formatDate`/`formatTime` 已改按 `getDisplayLocale()` 渲染（B7/B9 同口径）；租户 LLM token 数量的千分位 `toLocaleString('en-US')`（TenantTokenUsage.fmtNum）为数值格式化非语言文案，保留不动
- （B11-2 完成，2026-12-02，4b8bf5bc）B11 其余 7 个含残留的 A 类组件接入 `$t()`（ResetPassword/TenantLogin/TenantSettings/WebSessions/ScreenViewerModal/TenantRechargeRecords/AbusePolicyEditor），saasTenant 模块补 8 个分区（auth/tenantLogin/resetPassword/settings/webSessions/screenViewer/recharge/abusePolicyEditor）zh/en 同构约 120 key；check:i18n + typecheck + 57 个相关用例全绿（TenantLogin/ScreenViewerModal/useScreenViewer/ChannelConfig.notifyUsage），测试断言 zh-CN 原文不变零改动
- （B11-2 甄别，2026-12-02）计划口径的 ExternalCustomerService(3)/TenantUserManager(3)/BehaviorLogs(1) 残留经逐行核对**全部为注释或 console 日志**：ExternalCustomerService 的 2 行文案位于整段被注释掉的引流信息 HTML（死代码）+ 1 处后端哨兵值比较字面量 `[语音消息]`（与 B11-1 口径一致）；TenantUserManager/BehaviorLogs 仅 console.error 与 JSDoc 注释；AbuseCenter.vue（不在扫描清单）复核确认干净。四文件本批零改动
- （B11-2 复用与豁免）`common.button.{close,search,save,refresh,cancel}`、`common.state.{loading,empty,saving}`、`common.table.seq` 复用既有 key；业务数据不翻译：租户名称/`status_display` 后端动态文案、登录页 expire_warning toast、防滥用规则名/描述/参数 label（后端 presets）、会话标题/用户昵称原样展示；TenantLogin 租户状态映射改 `code -> locale key`（未知值回退 `status_display`）
- （B11-2 locale 渲染口径）WebSessions.formatTime、TenantRechargeRecords.formatDateTime 的 `toLocaleString('zh-CN')` 改按 `getDisplayLocale()` 渲染（B7/B9/B11-1 同口径）
- （B11-2 遗留）ScreenViewerModal 的连接三步 label/hint 与 13 类结束态文案定义在 `composables/useScreenViewer.ts`（SCREEN_VIEWER_STEPS / SCREEN_VIEWER_ENDS，约 35 行），属 C 类豁免的 composables 纯逻辑清单但**直接渲染进弹框 UI**——本批按范围只处理组件文件，en locale 下三步进度与结束态仍显示中文，后续批次（B12 或专项）把文案表改为 `code -> locale key` 后即可消除
- （B12-1 完成，2026-12-02，500048dc）半接业务组件补漏第一轮：4 处真实 UI 文案接入——AttachmentPreviewPanel 4 处预览错误提示接 `chat.preview.{excelLoadFailed,pptLoadFailed,imageLoadFailed,pdfLoadFailed}`；VideoGenParamsDialog 提示词模型兜底 label 改 `code -> locale key`（`chat.params.fallbackModel*` 4 key，后端 options 动态 label 原样展示）；toolbar-buttons/registry 的 label 改 `labelKey`（`chat.toolbar.videoGen`），AgentDefinitionManager 渲染处 `$t(btn.labelKey)` 取词；AgentDefinitionManager 的 phToken 示例名接 `saasMisc.agentDef.phTokenName`（花括号在代码侧拼接，避免整串 `{{...}}` 进 vue-i18n 消息被当插值编译）。zh/en 同构 +9 key，零新建 locale 模块；check:i18n + typecheck + build + 34 相关用例全绿（AttachmentPreviewPanel.office/office-gaps 断言 zh-CN 原文不变零改动，AgentDefinitionManager.test 的 registry mock 不受接口改名影响）。**B12-2（ui 基础组件 + composables 渲染层 + ChatInput/registry 余项）待续**
- （B12-1 甄别，2026-12-02）其余范围文件残留经逐行核对**全部为 console 日志、注释或哨兵值字面量**，C 类豁免零改动：KnowledgeBase(10)/AgentDefinitionManager(8)/ChannelConfig(18)/TaskPlanView(9)/WebCChat(13)/WebCService(10)/aiLeadGen 3 件(6)/followup 2 件(8)/ChatToolbar(3)/QuestionCard(6)/ChatContainer 的 console 行——均为 `console.error/warn` 或模板注释；豁免字面量：ChatContainer `'新会话'`（DB 默认标题数据值，写入与比较均需与后端哨兵一致，显示侧已走 `chat.session.defaultTitle`）、MessageItem 的 `[附件:...]` / `【已上传文件路径】…请使用上述路径读取文件内容。`（解析并剥离后端注入消息内容的哨兵 pattern）、AgentDefinitionManager 的 `exToken='{{role_description}}'`（token 语法示例，英文标识符非文案）
- （B12-2 完成，2026-12-02，ecddc773）ui 基础组件与 composables 渲染层收尾：ui/ 组件 16 个接入 `$t()`（key 并入 common 新分区 ui/imageSource/fileType/logo，zh/en 同构 +121 key）；`useScreenViewer` 的 SCREEN_VIEWER_STEPS/ENDS 改存 locale key（模块顶层不能调 t()）渲染时经 `i18n.global.t` 取词，ScreenViewerModal 改 `$t(step.labelKey)`（B11-2 遗留闭环）；`useModalCloseGuard.confirmMessage` 改 computed（B3 遗留闭环）；`useImport` 兜底 alert 接 `travel.import.*`（B6 遗留闭环）；runnerMessages 渲染进对话流的固定文案接 `chat.runner.*`；webCStatusLine 两常量改 key 渲染时取词；agentRoutes 两个页面标题改 titleKey、EmploymentPolicySync 支持渲染。验证：check:i18n / typecheck / build 全绿，相关 13 测试文件 159 用例全绿（部分断言改按 key 取词）。登记补注：B12-2 因用量配额中断于文档登记步，代码提交与验证由主会话独立复验（check:i18n 9 用例、typecheck 零错误、build 1m18s artifact 通过均复跑确认）
- （B12-2 甄别补查，2026-12-02）`ChatInput.vue` 残留 1 行实为模板注释，C 类豁免；`sessionGreetings.ts` 的 24 行非注释中文为预设消息 `message` 字段（点击后作为用户消息发送的内容，等同用户输入，按「业务数据不翻译」保留），显示文案已走 `labelKey`（locale key）接入；`PortalLayout.vue` 残留 `'管理后台'` 兜底显示 1 处——portal 布局壳属 B 类豁免，随 portal 英文化时一并处理
- （B13 完成，2026-12-02，bfcc3b0b）枚举显示映射收口：`api/enums.ts` 全部映射表改 `label -> labelKey`（code -> locale key，参照 B12-1 registry labelKey 先例），58 个 key 落 `misc.enums` 新分区（zh/en 同构：tenantStatus/tenantType/userSource/sourceType/action/entry/resourceType/deviceType + internalUser/unknown）；`getUserSourceInfo` / `getChatRecordSourceTypeInfo` / `getStatusLabel` 三个访问函数改为内部经 `i18n.global.t` 取词、返回形状 `{label, color}` 不变（B10 notifications/api.ts 先例），其模板消费方（PersonalDailyReport/AbuseCenter/TenantUserManager）零改动；直接读 Map 的消费方改造 3 处——BehaviorLogs（下拉选项 ×2 + actionInfo/resourceTypeInfo/entryInfo 助手）、TenantMgmt（getStatusLabel/getTenantTypeLabel）、PlatformTokenUsage（tenantTypeLabel）。`api/wecomProxy.ts` 的 `PROXY_ERROR_LABELS` 改 `PROXY_ERROR_KEYS`（26 错误码 -> `wecom.proxy.errors.*` key），`proxyErrorText` 与 request 兜底（`请求失败（{status}）`）改按 locale 取词，WecomProxyTasks 页面错误链路全量本地化。新增 key 合计 58（misc.enums）+ 29（wecom.proxy.errors）+ 4（recruiting.job.script.category）= 91。**portal 消费方取舍**：TenantMgmt / PlatformTokenUsage 属 B 类豁免，但改造代价小（各 2 处 `.label` 读改 `t(info.labelKey)`），统一走 key 消除两套口径，zh-CN 下文案不变、portal 亦受益。验证：check:i18n / typecheck / build 全绿，相关 49 用例全绿，全量 vitest 复跑确认（见 §6.1）
- （B13 甄别，2026-12-02）`api/saasTenant.ts`(50 行) / `api/dataSource.ts`(27 行) 的非注释中文**全部为 `throw` 兜底文案与 console**（获取租户信息失败、上传文件失败等），非 label 映射——C 类豁免保留原文；展示层本地化由组件按 `errorCodes`/`localizeApiError` 收口（B11 已甄别）。`api/wecomProxy.ts` 是本批唯一「真映射表」——`PROXY_ERROR_LABELS` 经 `proxyErrorText` 被 WecomProxyTasks 十余处错误槽直出 UI，故随本批改 key 取词
- （B13 顺带收口）`components/saas/AttachmentCard.vue` 的 `fileTypeLabel` 8 处硬编码中文（PDF 文档/Word 文档等）——验收复跑发现的 B11/B12 清单外 A 类残留，消费方为 OfficeSessions/ExternalCustomerService/WebCService（均为已接 `$t()` 的租户前台页）；复用 B12-2 已建 `common.fileType.*` key 零新增
- （B13 遗留缺口，新发现）`pages/DataSourceManager.vue`（挂 `/t/:tenant_id/data-sources` 路由，租户前台 A 类）非注释中文 174 行、0 处 `$t()`——**原扫描遗漏文件**，不属 §3 任何批次清单，且规模（约 200+ key）超出本批收尾范围；建议单独开批次处理（连接器/数据表/关联关系三段表单 + 模板，含 `alert()` 直出的错误文案），登记为清扫计划遗留。**已闭环（B14，048c5122）**：全量接入 `$t()`，key 落 saasTenant 既有域新增 `dataSource` 分区（zh/en 同构约 130 key），列定义/dataTypes/状态映射改 computed 或 code->key 取词；残留经甄别仅剩注释与 `'[数据表] '` 存储哨兵字面量（B12-1 同口径豁免）；check:i18n/typecheck/build 全绿，DataSourceManager.agentScope + useCreditCheck 41 用例全绿（zh 断言原文不变零改动）
- （B13 遗留缺口）`composables/useCreditCheck.ts` 余额 toast（`积分余额已耗尽…` / `积分余额预计可用 {days} 天…`）与 blockMsg 直出 UI——§4 曾按 composables 纯逻辑豁免登记，但 toast 属用户可见文案，en locale 下仍显示中文；规模小（4 行），留待后续 composables 文案专项或随租户页批次补 `credit.*` key。**已闭环（B14，048c5122）**：4 行接 `saasTenant.credit.*`（blocked/renewalPending/days/noData），经 `i18n.global.t` 取词（B10 notifications/api.ts 先例），天数插值拆 `credit.days` key 使 en 走 "N days"，zh-CN 输出逐字不变，useCreditCheck.test 11 用例零改动全绿
- （B13 遗留）§6 en locale 高频页面目测走查未执行（无浏览器验证环境），缺口如实登记