# 多语言支持（i18n）设计——中文/英文首期

> 版本: 1.1
> 日期: 2026-11-30
> 状态: 设计评审中（v1.1 合入评审意见：双作用域语言链 + 布局长度规范）

## 1. 背景与目标

### 1.1 现状

- 系统当前所有用户可见文本均为中文硬编码：前端 182 个 `.vue` + 277 个 `.ts` 文件中的模板与提示文案；后端约 2700+ 处中文提示语（错误消息、通知模板、渠道消息等）
- 前端无任何 i18n 依赖（package.json 无 vue-i18n）；后端无消息目录机制
- LLM 回复语言目前由各数字员工 system_prompt 隐式决定（中文语境提示词），未做显式的语言跟随约定

### 1.2 目标

1. 建立**可扩展的多语言基建**：首期交付中文（zh-CN，默认）与英文（en），后续新增语言只需补充 locale 资源文件，机制零改动
2. 前端 UI 文案、后端 API 固定文案、通知/渠道模板、帮助文字支持按**解析语言**渲染（用户显式偏好优先，未设置时跟随租户/子智能体默认，见 §3.2 双作用域链）
3. LLM 动态回复跟随用户输入语言（不建翻译体系）
4. 明确分层边界：业务数据、知识库内容、聊天记录**永不翻译**

### 1.3 非目标（首期不做）

- 子智能体 system_prompt / SKILL.md 的英文版维护（等出现外语租户需求再按需补）
- 管理后台（portal）页面的完整英文化（管理员当前为中文用户，机制就位后低优先级补齐）
- RTL（从右到左）语言支持；选型时保留扩展能力即可
- 存量业务数据、知识库文档的机器翻译
- `configs/page_metadata.yaml` 描述的多语言化（搜索/AI 推荐暂保持中文）

## 2. 文本分层与翻译策略（核心边界）

| 层 | 内容 | 策略 | 首期范围 |
|---|------|------|---------|
| L1 | 前端 UI 文案（按钮、label、菜单、占位符） | 进 vue-i18n 翻译文件 | ✅ 主体工作量 |
| L2 | 后端 API 固定文案（错误/成功提示） | **error_code 优先**，前端按 code 本地化；后端 t() 兜底无前端映射的场景 | ✅ 高频路径 |
| L3 | LLM 动态回复 | system_prompt 加语言跟随规则，模型天然多语言 | ✅ 一条规则 |
| L4 | UI 内嵌帮助文字（HelpExpand / text-xs 说明） | 跟随 L1 进翻译文件 | ✅ 随页面滚动 |
| L5 | 通知/邮件/渠道消息模板 | 模板按 locale 出多份，后端 t() 渲染 | ✅ 通知模板 |
| L6 | 子智能体 prompt / SKILL.md | 不翻译 | ❌ 远期 |
| L7 | 业务数据 / 知识库 / 聊天记录 | 永不翻译，原样存储展示 | — 恒定边界 |

关键判断：**给 LLM 回复建翻译体系是死路**。语言跟随写进提示词一句话解决；工具返回给 LLM 的中间内容不需要翻译（模型跨语言理解）。

## 3. 语言来源与解析

### 3.1 语言代码约定

统一 BCP 47：`zh-CN`（默认）、`en`（英文，不细分 en-US/en-GB）。locale 目录与存储值一律用这两个标识；前端 `navigator.language` 的其他变体（如 `en-US`）归一化为主代码。

### 3.2 解析优先级链（双作用域）

语言解析分两个作用域，链路不同、不可混用：

**作用域 A：UI 固定文案语言**（前端壳层、后端固定提示、通知模板的渲染语言）

```
用户显式偏好(users.locale) > 租户默认(tenants.default_locale) > navigator.language 归一化 > zh-CN
```

- **前端**：语言切换器提供三个态——中文 / English / **跟随租户默认**（即清空个人偏好）；`localStorage` 只存**显式**选择，未显式选择时按 租户默认 > navigator 归一化 解析。租户默认值随登录 `/me` 接口返回（`tenant.default_locale`）
- **HTTP 链路**：前端解析出显示语言后经 `getAuthHeader()` 统一携带 `X-Language`（与 `X-Tenant-Id` 同款约定，改一处函数全站生效）；**后端 HTTP 链路信任 X-Language 为事实源，不逐请求回查 DB**。未携带（未认证/第三方直调）回落 Accept-Language
- **后端**：新建 `LanguageMiddleware`（FastAPI），解析后写入 ContextVar `current_locale`（与 `current_tenant_id` 同模式），`src/core/i18n.py` 提供 `get_locale()` 读取
- **`users.locale` 的 DB 值服务于无 HTTP 链路**：渠道消息（企微/钉钉/飞书）、Runner 任务、定时/主动推送——这些场景无 header，直接按完整链查 DB 解析

**作用域 B：对话服务语言**（LLM 回复的兜底语言、greeting、external_push/recap 主动推送）

```
用户当前输入语言 > 子智能体默认(tenant_agent_instances.default_locale) > 租户默认 > zh-CN
```

- **子智能体默认语言不进作用域 A 的链**：租户前台壳层（菜单、按钮）若随「当前所在智能体页面」切换语言，会造成全局 UI 在不同智能体入口间来回变语言的割裂体验；agent 级语言只约束**该 agent 的对话与推送内容**
- **agent 默认语言是租户定义的服务属性，优先于操作者的 UI 偏好**：外贸智能体配置为服务英文客户时，不因操作者本人偏好中文而改变回复语言（用户显式偏好只决定 UI 壳层）
- **渠道内嵌页**（web_c / WebCChat）：`?lang=` 显式参数 > 接待 agent 默认语言 > 租户默认 > zh-CN，**不读 localStorage**（访客无登录态）
- **渠道消息**：绑定用户 `users.locale` > agent 默认 > 租户默认 > zh-CN

### 3.3 DB 变更

按 database_dev.md 要求同步修改 `deploy/init-postgres.sql` 与 `deploy/db_update.yaml`（一个增量块）：

- `users` 表新增 `locale TEXT`（可空，NULL = 未显式设置，跟随租户默认）
- `tenants` 表新增 `default_locale TEXT`（可空，NULL = zh-CN）
- `tenant_agent_instances` 表新增 `default_locale TEXT`（可空，NULL = 跟随租户默认；**存实例行不存全局 `subagent_definitions`**，与该表「只存租户覆盖项」的既有语义一致；`OVERRIDABLE_FIELDS` 白名单同步登记）

## 4. 前端设计（vue-i18n）

### 4.1 目录结构

```
frontend/web/i18n/
├── index.ts              # createI18n 实例 + lazy load locale
├── locales/
│   ├── zh-CN/
│   │   ├── common.ts     # 通用：按钮、状态、确认框
│   │   ├── chat.ts       # 对话页
│   │   ├── knowledge.ts  # 知识库
│   │   ├── saas.ts       # 租户管理/设置/渠道
│   │   └── ...按页面域拆分
│   └── en/               # 与 zh-CN 同构，key 必须一一对应
└── check.ts              # key 差集校验脚本（进 CI）
```

### 4.2 接入要点

- Vue 3 `vue-i18n@9+`，`legacy: false`（Composition API 模式）
- **lazy load**：`createI18n` 初始只装 zh-CN；切到 en 时动态 `import('i18n/locales/en/*')` 合并 messages，避免首屏打包全部语言
- 语言切换入口：AppHeader 用户菜单加「语言」选项，切换后写 localStorage + 调后端保存 `users.locale` + `location.reload()`（首期简单可靠，避免响应式刷新遗漏；后续可优化为细粒度响应式）
- 缺 key 行为：`fallbackLocale: 'zh-CN'`，en 缺 key 时回落中文并 console.warn（不阻塞功能）

### 4.3 key 规范

- 命名：`模块.区域.语义名`，如 `chat.input.placeholder`、`knowledge.doc.deleteConfirm`
- **禁止把中文原文当 key**（反查模式会让代码可读性和翻译管理都退化）
- 插值统一 `{name}` 占位符；英文需要复数变化的条目用 vue-i18n pluralization 写法（`'x items | one item | {n} items'` 风格）
- 中文原文进入 `zh-CN` 资源文件后，模板中删除硬编码；`zh-CN` 是事实源，en 从它翻译

### 4.4 帮助文字（L4）

`HelpExpand` 组件内容与 `text-xs text-muted` 帮助说明随所在页面一起抽取进翻译文件；`frontend_dev.md` 的「UI 内嵌帮助文字同步规范」追加一条：帮助文字改版时**中英两个 locale 同步修改**。

### 4.5 布局与文案长度（英文膨胀应对）

英文 UI 文案实际宽度约为中文的 1.5~2 倍（「转人工」→ "Transfer to agent"、"积分余额」→ "Credit Balance"）。应对原则：**靠弹性布局 + 短译法消化，不按字数预留宽度**。

| 手段 | 说明 |
|------|------|
| 弹性布局 | 禁止按中文字数预留文本宽度；`BaseButton` 等 padding 驱动组件天然安全。需要专项排查的定宽点：`MenuSidebar` 展开态（放宽并配 `truncate` + `title`）、表格列定义（弹性行用 `minWidth` 不用固定 `width`，仅内容明确的列定宽）、`AppHeader` 标题与 Tab 页签（加 `min-w-0 truncate`） |
| 短译法 | 空间敏感位置（菜单、按钮、表头、徽章）在术语表（§8）登记短译法：如菜单层「数字员工」用 "Agents"、详情页用 "Digital Employee"。改译文比改布局便宜得多 |
| 截断兜底 | 长文本一律 `truncate` + `title` 悬停全文（BaseTable 已内置）；搜索框 `w-80`（300px）的 placeholder 截断可接受，不改 |
| 验证 | P0.5 试点页直接用英文 locale 做视觉走查（溢出/截断/换行）；pseudo-locale（+40% 长度填充串）CI 截图对比列为 P4 可选项 |

## 5. 后端设计

### 5.1 轻量消息目录（不引入 gettext/Babel）

项目设计原则是稳定可预测，gettext 的 `.po` 工具链对团队是负担。自建轻量方案：

```
src/core/i18n.py                # t(key, locale=None, **kwargs) + get_locale() + 归一化
locales/
├── zh-CN.json                  # 后端消息目录（错误提示、通知标题、渠道模板文本）
└── en.json
```

- `t()` fail-open：缺 key / 目录加载失败时回落 zh-CN 原文并 `logger.warning`，不抛异常
- 消息目录随代码入库，进程启动时加载一次；无热更新需求（改文案走发版）
- 通知/邮件模板（L5）：模板正文按 locale 存放（JSON 内多键或模板目录分语言），`notification_service` 渲染前取 `get_locale()`

### 5.2 error_code 约定（L2 的主路径）

存量 2700+ 处后端提示语**不逐条翻译**。分两步收口：

1. **新响应结构**：API 错误响应统一增加 `error_code` 字段（机器可读枚举，如 `insufficient_credit`、`auth_expired`、`tenant_suspended`），现有 `error`（中文原文）保留作 fallback 与日志，`debug` 语义不变：

```json
{
  "success": false,
  "error_code": "insufficient_credit",
  "error": "积分余额不足",
  "debug": "..."
}
```

2. **前端映射**：`frontend/web/i18n/errorCodes.ts` 维护 `error_code → 本地化文案`；展示错误时优先按 code 取本地化文案，无映射时展示后端 `error` 原文。`error_code` 枚举值在前端 `api/enums.ts` 与后端各维护一份清单（同枚举值规范，前后端协调同步）

**存量收口范围**（首期）：只对租户前台高频路径补 error_code——登录/认证、积分不足、知识库操作、文件上传下载、渠道配置保存。portal 管理页暂缓。

### 5.3 中间件与请求链

- `LanguageMiddleware` 注册在 `TenantContextMiddleware` 之后（语言解析不依赖租户，顺序无强约束，但需在任何 `t()` 调用前）
- Runner 侧：Runner worker 无 HTTP 请求上下文，`current_locale` 随任务上下文（ToolExecutionContext / 执行快照）传递，与租户身份同路注入；**任务创建时按完整链解析并固化**（用户偏好 > agent 默认 > 租户默认 > zh-CN，见 §3.2），取不到回落 zh-CN
- 计费/审计记录不本地化（面向管理员的中文口径保持不变）

## 6. LLM 语言跟随（L3）

在 master agent 与数字员工 system_prompt 的公共尾部追加语言规则（一段话，不建多语言 prompt 文件）：

> 始终使用用户消息的主要语言回复；用户中英混用时跟随用户最后一条消息的主要语言；专有名词、代码、工具名保持原文。用户输入语言不明确时（空输入、主动推送），按该数字员工配置的默认语言回复。

- **兜底链**：用户输入语言 > 子智能体默认语言 > 租户默认 > zh-CN（§3.2 作用域 B）；租户扩展提示词（extra_prompt）**可以显式覆盖**语言要求（如外贸智能体强制英文回复），未覆盖时该兜底段始终生效
- 渠道场景同规则生效（用户输入什么语言就回什么语言），与 `users.locale` 无冲突——locale 控制**固定文案**（按钮、模板），模型规则控制**动态回复**
- **greeting 缓存键首期即须加语言维度**：greeting 是主动生成内容（无用户输入可跟随），语言按作用域 B 链解析（`subagent_greeting:{tenant}:{agent}:{locale}`）。这不是未来约束——`users.locale` 上线（P0）后，同一租户内中英文用户会共享 `subagent_greeting:{tenant}:{agent}` 单键缓存（TTL 7 天）而互相串语言，属现实 bug，随 P0 一起修

## 7. 实施计划

| 期 | 内容 | 预估 |
|---|------|------|
| P0 基建 | vue-i18n 接入 + locale 管理 + 切换入口（含「跟随租户默认」态）；后端 i18n.py + LanguageMiddleware + locales 目录；users/tenants/tenant_agent_instances 三表 locale 迁移；**greeting 缓存键加语言维度**；error_code 约定与枚举登记；key 差集校验脚本 | ~1 周 |
| P0.5 试点 | 选 1 个高频页面（建议对话页）端到端抽取，验证 key 规范、插值、fallback 链路；**英文 locale 视觉走查（§4.5）** | ~3 天 |
| P1 前端滚动抽取 | 按页抽取：租户前台高频页（对话/知识库）> 管理菜单 > 平台 portal（暂缓）。量大，可分多会话并行 | 主体工作量，数周 |
| P2 后端收口 | 高频路径 error_code 补齐 + 前端映射；通知/邮件模板多 locale | ~1 周 |
| P3 语言跟随与渠道 | system_prompt 语言规则上线；web_c `?lang=` 参数；渠道消息 locale 化（§3.2 作用域 B 全链） | ~3 天 |
| P4 远期 | 子智能体默认语言管理入口铺开（作用域 B 的配置 UI；无外语租户需求前 DB 机制已就位即可）、子智能体英文 prompt、page_metadata 多语言、新语言扩展、pseudo-locale CI 截图 | 按需 |

每期完成后在本文档状态节登记进度；条目在 `docs/ideas.md` 前端分区维护。

### 7.1 P1 剩余批次拆解（分会话并行开发用，2026-12-01 定盘）

**已完成的批次**（勿重复）：P0.5 对话页（chat/menu 语言包）、P1 首批知识库页（knowledge 语言包）、P0.5/P1 遗留测试债务清零（setup.ts 全局 i18n）、B1 知识库附属（knowledge.ts 追加 auth/tdoc 两节）。

**总量盘点**：`components/` 下含硬编码中文的 .vue 共 **163 个**（约 2500 行），集中在 saas（管理菜单，量最大）、travel、wecomConversation、weixinMarketing、aiLeadGen/followup、scheduled、knowledge 附属等域。

**语言包模块划分**（模块 = 冲突域，一个会话认领一个批次，文件互不重叠）：

| 批次 | 语言包模块 | 组件清单（含中文行数） | 规模 |
|---|---|---|---|
| B1 知识库附属 | `knowledge.ts`（追加） | KnowledgeAuthMatrix.vue、knowledge/TencentDocsImport.vue（28） | 小（✅ 已完成：2026-12-01） |
| B2 saas 渠道配置 | `saasChannel.ts` | ChannelConfig.vue（142）、ExternalCustomerService.vue（50）、TenantUserManager.vue（37） | 大（✅ 已完成：2026-12-01） |
| B3 saas 租户与监控 | `saasMonitor.ts` | TenantMgmt.vue（60）、SystemHealthMonitor.vue（30）、SystemHealthRunnerAlerts.vue（31）、BehaviorLogs.vue（35）、TraceDetail.vue（25）、ClientUsageLogs.vue（30）、PlatformTokenUsage.vue（24）、LocalToolDevices.vue（25） | 大（✅ 已完成：2026-12-01） |
| B4 saas 其余 | `saasMisc.ts` | AbuseCenter.vue（25）、HongtaoShopSync.vue（27）、EmploymentPolicySync.vue（25）、TenantAgentCustomizeDialog.vue（28）、AgentDefinitionManager.vue（56） | 中（✅ 已完成：2026-12-01） |
| B5 travel 业务页 | `travel.ts` | FeeManager.vue（52）、GuideManager.vue（45）、MealManager.vue（43）、AttractionManager.vue（30）、VehicleManager.vue（27） | 中（✅ 已完成：2026-12-01） |
| B6 企微会话中心 | `wecom.ts` | wecomConversation/ 全部：WecomProxyTasks.vue（59）、WecomConversationDaily.vue（53）、WecomAgentHub.vue、WecomConversationCenter.vue、WecomScheduledSendForm.vue、WecomScheduledSends.vue | 中（✅ 已完成：2026-12-01） |
| B7 微信公众号 | `weixin.ts` | weixinMarketing/ 全部（AutomationEditor 32、TriggerEditor 27、AutomationList 25 等）+ weixinConversation/（WeixinGroupTracking 28、WeixinSchedules 24 等） | 中 |
| B8 获客与跟进 | `leadGen.ts` | aiLeadGen/ 全部（LeadList 26、ContactList 25、CampaignList 25 等）+ followup/（LeadManager 37、SalesRepManager 34 等） | 中（✅ 已完成：2026-12-01） |
| B9 任务与调度 | `tasks.ts` | scheduled/ 全部（TaskPlanView 64 等）+ sessionTasks/（TaskDetail 25 等） | 中（✅ 已完成：2026-12-01） |
| B10 散页归并 | `misc.ts` | webC/WebCService.vue（39）、complaint/ComplaintList.vue（28）、social-media/VideoGeneration.vue（24）等（上表未覆盖的 <20 行组件按域归并进此批滚动处理） | 滚动（首轮 ✅ 已完成：2026-12-01，另含同域 ComplaintStats.vue/VideoCreationWorkbench.vue；余量如 AccountPublishWorkbench.vue 等滚动处理） |

优先级：B1（收尾知识库）→ B2/B3（管理菜单高频）→ B5~B9 → B10 归并。平台 portal 页面暂缓（§7 既定）。

**每批标准作业流程（SOP）**：

1. **认领**：修改本节批次表，在对应行标注进行中（含会话/日期），避免两会话同认领。
2. **建包**：新建 `i18n/locales/{zh-CN,en}/<模块>.ts`（zh-CN 为事实源，key 结构按 `模块.区域.语义名`；zh/en 同构，插值统一 `{n}` 占位符）。
3. **抽取**：模板用 `$t()`，script 用 `useI18n()` 取 `t`；模块级常量表（如列定义、META_LABELS 类映射）改 computed 或改存 i18n key 映射；可复用 `common.*`（button/state/table）不新建 key；空间敏感位置（菜单/按钮/表头）按术语表（`docs/system/i18n-terminology.md`）用短译法；console 日志与注释不抽取。
4. **注册**：`i18n/index.ts` 两处（zh-CN import + en lazy load import/赋值）同步登记。
5. **验证**：`npm run check:i18n`（两 locale 差集/占位符）→ `npm run build`（vue-tsc + vite）→ 相关组件测试（mount 已由 setup.ts 全局装 i18n，无需自己装；API headers 断言用 `objectContaining`）。抽查英文 locale 无溢出/截断。
6. **登记**：本文档 §11 追加一行（批次/语言包/验证结论）；`docs/ideas.md` i18n 条目的状态列同步。
7. **提交**：只点名本批文件，master 提交（沿用已确认口径）后立即 push，缩小并行冲突窗口。

**并行冲突注意**：不同批次组件文件互不重叠；`i18n/index.ts` 是共享注册点——rebase 冲突时保留双方 import 行即可（机械合并）；同一语言包模块被同批多人追加时先拉最新再改。B1 若新增独立 key 建议直接追加进既有 `knowledge.ts`（仅 B1 使用，无共享冲突）。

## 8. 配套制度

1. **术语表**（`docs/system/i18n-terminology.md`，随 P0 建立）：项目专有词统一译法并持续维护，如——数字员工（Digital Employee）、积分（Credit）、知识库（Knowledge Base）、回访（Recap）、留资（Lead Capture）。避免多人翻译漂移（如「积分」译 credit/point 二选一先定版）。**空间敏感位置（菜单、按钮、表头）的短译法随术语表一起定版**（如菜单层「数字员工」= "Agents"，见 §4.5）
2. **CI 校验**：脚本对比 zh-CN 与 en 的 key 差集 + `{placeholder}` 一致性；缺 key 回退中文但报 warning，阻断性检查仅针对结构性错误（占位符不匹配）
3. **新代码规范**：`.claude/rules/frontend_dev.md` 追加「i18n 规范」节——新增前端文案必须走 `$t()`，禁止硬编码中文；后端新增 API 错误响应必须带 `error_code`。登记进规则文档后对后续所有开发生效

## 9. 本项目特有陷阱清单

| 陷阱 | 处理 |
|------|------|
| 时间格式 | 后端 TIMESTAMP 无时区的既有规范不变；前端用 `Intl.DateTimeFormat(locale)` 本地化展示，不动后端 |
| 复数 | 中文无数形，英文复数条目必须用 pluralization 写法；zh-CN 文件无需复数键 |
| 老旧内核 | 360 极速等 Chromium < 92 的兼容要求继续适用；vue-i18n 9 的构建产物需通过现有 Vite targets 验证（`crypto.randomUUID` 事故先例：任何新依赖不得裸调现代 API） |
| 桌面端 | frontend/desktop 与 web 共用组件层，i18n 实例在两端入口各自安装，locale 资源共享 |
| 渠道 MD 渲染 | 渠道消息模板本地化后仍受各渠道 MD 渲染能力约束（老旧 iOS 不渲染表格属已知限制），模板本地化不改变渲染路径 |
| web_c 访客态 | 无 localStorage 登录态，语言链为 `?lang=` > 接待 agent 默认 > 租户默认（§3.2 作用域 B）；不与 §3.5 uid 会话 sessionStorage 设计冲突 |
| 帮助文字同步 | 帮助文字改版（操作指引驱动）时中英 locale 同步改，见 §4.4 |
| 文案长度 | 英文为中文 1.5~2 倍宽；弹性布局 + 短译法消化，禁止按字数预留宽度（§4.5） |
| greeting 缓存 | **首期**在缓存键加语言维度（`users.locale` 上线后单键缓存会串语言，§6） |

## 10. 明确不做的事

- ❌ 全量机器翻译存量文案（质量不可控、术语漂移；翻译只对人工审核过的 key 做）
- ❌ 引入 gettext / Babel / i18next 等重工具链
- ❌ 后端 2700 条存量提示语一次性翻译文件化（走 error_code 路线收口）
- ❌ 把 LLM 回复语言硬绑 UI locale（渠道用户跟随其输入语言）

## 11. 状态记录

- 2026-11-30：设计 v1.0 完成，待评审
- 2026-11-30：v1.1 合入评审意见——§3.2 重构为双作用域语言链（新增租户默认语言、子智能体默认语言，明确 agent 级语言不进 UI 壳层链）；新增 §4.5 布局与文案长度规范；greeting 缓存键语言维度从未来约束提前为首期必改项；修正 §6 病句与 §5.2 ASCII 箭头
- 2026-11-30：P0 基建实现完成（分支 feat/i18n-p0）——vue-i18n@9 接入（lazy load en + 三态切换入口 LanguageSwitcher 挂 AppHeader）、`getAuthHeader()` 统一携带 X-Language、`src/core/i18n.py` + `LanguageMiddleware`（X-Language > Accept-Language > zh-CN）、`locales/{zh-CN,en}.json` 后端消息目录、三表 locale 增量（users/tenants/tenant_agent_instances，db_update + init-postgres 同步，default_locale 入 OVERRIDABLE_FIELDS）、greeting 缓存键加语言维度（含生成提示词按 locale 指定语言）、error_code 枚举登记（后端 ErrorCode + 前端 API_ERROR_CODES + errors.* 文案）、key 差集校验（`npm run check:i18n`）；规范落地 `.claude/rules/i18n.md`、术语表 `docs/system/i18n-terminology.md`。待办：P0.5 对话页试点抽取 + 英文视觉走查、/profile 语言保存的真机验证
- 2026-12-01：P0.5 对话页试点抽取完成（chat/menu 语言包 + 15 组件接入 $t()，e99ab829；空态配置/主题名第二轮 74417094），英文 locale 视觉走查通过（用户确认，符合预期）。/profile 语言保存真机验证仍待办。P1 前端滚动抽取启动，第一批：知识库页
- 2026-12-01：P1 第一批知识库页抽取完成——新增 knowledge 语言包（zh-CN/en 同构，约 180 键），KnowledgeBase.vue + knowledge/CategoryTreeItem.vue 全量接入 $t()（表格列、上传/删除/移动/分类弹框、文档详情、分块详情、toast/confirm 全覆盖）；META_LABELS 改为 i18n key 映射（knowledge.meta.*）。注册进 i18n/index.ts lazy load。验证：check:i18n 9 用例通过、vue-tsc + vite build 通过。待办：英文 locale 视觉走查；附属弹框（KnowledgeAuthMatrix / TencentDocsImport）留待下一批
- 2026-12-01：i18n 抽取遗留的组件测试债务清零——P0.5/P1 抽取后 mount 类测试因缺 i18n 插件渲染抛错（约 19 文件/150 用例失败），改为 vitest setup.ts 经 `config.global.plugins` 全局安装真实 i18n 实例（默认 zh-CN），断言中文原文无需逐文件改动；另修 P0 基建遗留 2 处 headers 断言（补 X-Language，改 objectContaining）与 quickPrompts labelKey 断言。全量前端测试 130 文件/1170 用例通过（9eb06f19）
- 2026-12-01：B1 知识库附属抽取完成——knowledge.ts 追加 `auth`（访问授权弹框）与 `tdoc`（腾讯文档导入页，含 docType/batchStatus/itemStatus 状态映射与列定义 i18n 化）两节（zh/en 同构）；KnowledgeAuthMatrix.vue、knowledge/TencentDocsImport.vue 全量接入 $t()/useI18n()，formatTime 改按当前 locale 本地化展示。knowledge.ts 仅 B1 追加，i18n/index.ts 无需改动。验证：check:i18n 9 用例通过；vite build 通过（vue-tsc 因并行批次 B2 半成品文件报 TS6133，与本批无关，本批文件类型检查干净）。无既有组件测试，无新增。
- 2026-12-01：B5 travel 业务页抽取完成——新增 travel 语言包（zh/en 同构，约 200 键：action/common/confirm/import 共享节 + fee/season/guide/meal/attraction/vehicle 实体节），FeeManager（双 Tab 费用+淡旺季）、GuideManager、MealManager、AttractionManager（含图片管理/详情/lightbox）、VehicleManager 五组件全量接入 $t()/useI18n()；列定义改 computed、枚举映射（计费方式/季节/车型等）改 i18n key 映射；与 B1/B2~B4 共享的按钮/加载/表格文案复用 common.*。注册进 i18n/index.ts 三处（与并行批次 saasChannel 机械合并无冲突）。验证：check:i18n 9 用例通过；vite build 通过（vue-tsc 因并行批次 B4 半成品文件 TenantAgentCustomizeDialog.vue:603 报 TS2349 中断，与本批无关，本批文件无类型错误）；无既有组件测试，无新增。待办：英文 locale 视觉走查。
- 2026-12-01：B4 saas 其余抽取完成——新增 saasMisc 语言包（zh/en 同构，约 260 键，abuse/sync 共享节 + hongtao/employment/customize/agentDef 四节），AbuseCenter.vue、HongtaoShopSync.vue、EmploymentPolicySync.vue、TenantAgentCustomizeDialog.vue、AgentDefinitionManager.vue 全量接入 $t()/useI18n()；常量表（tabs/列定义/状态映射/INTERVAL_OPTIONS/promptGuide）改 computed i18n 化；formatTime 改按当前 locale 本地化展示（abuse/hongtao/employment）；模块级常量表改 computed 或 i18n key 映射；注册进 i18n/index.ts lazy load。验证：check:i18n 9 用例通过；vue-tsc 本批文件零错误（全量报错仅剩并行批次 B3 半成品 ClientUsageLogs.vue TS6133，与本批无关）；AgentDefinitionManager/TenantAgentCustomizeDialog/MyDigitalEmployees 相关测试 24 用例通过。陷阱记录：文本插值内嵌 {{占位符}} 字面量会被 mustache 提前闭合（原 v-pre 用法的根因），改 script 常量传参；handleDownloadTemplate 参数 t 遮蔽 i18n t 已改名。
- 2026-12-01：B2 saas 渠道配置抽取完成——新增 saasChannel 语言包（zh/en 同构，约 560 键：channelConfig 402 + externalCustomerService 95 + tenantUserManager 63），ChannelConfig.vue、ExternalCustomerService.vue、TenantUserManager.vue 全量接入 $t()/useI18n()；常量表（channelFieldMap/channelTypes/NOTIFY_USAGES/quickGuideMap/MP_LIST_STATUS_LABELS、列定义/tabs/rangePresets/stage/intent 映射等）改 computed 或 i18n key 映射；DEFAULT_WAITING_MESSAGE 删除改 t() 兜底；copyText 改收 i18n key；复用 common.* 共 28 处。注册进 i18n/index.ts 三处（与并行批次机械合并）。验证：check:i18n 9 用例通过；vue-tsc 全量零错误 + vite build 通过；ChannelConfig.notifyUsage 相关测试 5 用例通过。待办：英文 locale 视觉走查（xl/lgx 大弹框渠道接入指引表为溢出风险点）。
- 2026-12-01：B3 saas 租户与监控抽取完成——新增 saasMonitor 语言包（zh/en 同构，约 320 键，按组件域拆 8 个顶层节：tenantMgmt/health/runnerAlerts/behaviorLogs/trace/clientLogs/tokenUsage/localTools），TenantMgmt、SystemHealthMonitor、SystemHealthRunnerAlerts、BehaviorLogs、TraceDetail、ClientUsageLogs、PlatformTokenUsage、LocalToolDevices 八组件全量接入 $t()/useI18n()；列定义/状态映射/阈值指标 META（METRIC_META 改 i18n key）、复制异常信息模板等改 computed 或 i18n key 映射；复用 common.* 按钮与加载文案。注册进 i18n/index.ts：因本包顶层为多组件域命名空间，采用展开注册（zh 展开进 zhCNMessages、en 经 Object.assign 合并），组件 key 无需 saasMonitor 前缀——与「模块名=顶层命名空间」默认模式不同，后续按域拆节的新包可参照。陷阱记录：消息正文字面 ${VAR_NAME} 需用 vue-i18n 字面插值转义（${'{'}VAR_NAME{'}'}）。验证：check:i18n 9 用例通过；B3 相关组件测试（LocalToolDevices Replacement/Screen、TraceDetail interruptedSpan）+ i18n 测试共 24 用例通过；组件改动完整时点全量 build 通过（其后仅 index.ts 两行注册改动，经探针+i18n 测试验证）；全量 vue-tsc 当前报错仅剩并行批次 B8/B9 半成品文件，与本批无关，本批文件零类型错误。无既有组件测试的组件（TenantMgmt/SystemHealthMonitor/RunnerAlerts/BehaviorLogs/ClientUsageLogs/PlatformTokenUsage）无新增测试。待办：英文 locale 视觉走查。
- 2026-12-01：B9 任务与调度抽取完成——新增 tasks 语言包（zh/en 同构约 230 键，taskPlan/session 两节 + weekday 共用节），scheduled/TaskPlanView.vue 与 sessionTasks/ 全部组件（TaskList、TaskDetail、TaskSpecForm、SpecSummary）接入 $t()/useI18n()；presentation.ts 状态/阶段/完成原因标签 i18n 函数化（statusLabels 改返回函数、phaseLabel 内部经 i18n.global.t，避免模块加载期固化 locale）；列定义/timelineSections/limitFields/actionLabels 等常量表改 computed。验证：check:i18n 9 用例通过；vue-tsc + vite build 全量通过；TaskPlanView/TaskDetail/TaskSpecForm 相关测试 33 用例通过。遗留边界：api 层共享标签常量（SCHEDULED_STATUS_LABELS/SCHEDULED_PAUSE_REASON_LABELS/describeSchedule，多组件共用）与 TaskSpecForm 数据种子（默认 style/确认字段值，属随请求入库的业务数据）本批不动，en 下仍显示中文，后续按需收口。
- 2026-12-01：B8 获客与跟进抽取完成——新增 leadGen 语言包（zh/en 同构 327 键：shared 共享节 86（枚举/标签/筛选）+ aiLeadGen 六节 108 + followup 三节 133），aiLeadGen/ 六组件（LeadList/ContactList/CampaignList/EmailList/ReplyList/MessageBodyModal）与 followup/ 三组件（LeadManager/SalesRepManager/FollowupRecords）全量接入 $t()/useI18n()；5 个列表组件 columns 改 computed，LeadManager 的 stage/followupType/outcome 映射与 statsCards i18n 化；api/aiLeadGen.ts 的枚举映射不动，组件经 enumLabel(prefix, value)（t+te 未知值回退原值）取 label，badge 颜色仍用 api 层 class；useLeadGenList.ts 零改动（中文仅注释/console）。注册进 i18n/index.ts 三处。验证：check:i18n 9 用例通过；vue-tsc 本批文件零错误（全量报错仅剩并行批次 B10 半成品 WebCService/ComplaintList，与本批无关）；routes/agentIcons/sessionGreetings 相关测试 21 用例通过（vite build 被同批 B10 半成品阻断，本批文件类型检查干净）。待办：英文 locale 视觉走查。
- 2026-12-01：B6 企微会话中心抽取完成——新增 wecom 语言包（zh/en 同构约 380 键：common/hub 共享节 + center/daily/proxy/scheduled/form 五组件节，daily 含 19 个错误码文案与阶段文案映射），wecomConversation/ 全部六组件（AgentHub 四 Tab、ConversationCenter 时间线/消息详情、ConversationDaily 日报+定时配置、ProxyTasks 列表/详情/表单/目录、ScheduledSends 列表、ScheduledSendForm 表单+选择器）全量接入 $t()/useI18n()；列定义/状态徽章/DAYS 星期/summarySections 等常量表改 computed 或 i18n key 映射；formatTime/formatClock 硬编码 zh-CN 改按当前 locale 本地化展示；注册进 i18n/index.ts 三处（与并行批次机械合并）。验证：check:i18n 9 用例通过；vue-tsc 全量零错误；vite build 通过；本批 5 个既有组件测试（WecomProxyTasks.workbench 17 用例 + Center.platform/Daily.workbench/AgentHub/ScheduledSendForm 共 58 用例）全部通过。陷阱记录：aria-label 原用短文案（任务指令/选择智能体/会话目标/批次记录），与可见 label 长文案不同，抽取时需为 aria-label 保留独立短 key，否则组件测试按 aria-label 选择器定位失败。待办：英文 locale 视觉走查。
- 2026-12-01：B10 散页归并首轮完成——新增 misc 语言包（zh/en 同构约 240 键：webc/complaint/videoGen 三节），webC/WebCService.vue、complaint/ComplaintList.vue、complaint/ComplaintStats.vue、social-media/VideoGeneration.vue、social-media/VideoCreationWorkbench.vue 五组件全量接入 $t()/useI18n()；列定义/rangePresets/tabs/leadStageOptions/methodLabels 等常量表改 computed 或 i18n key 映射；ComplaintList 分类数据库存值为中文原文，经 categorySlug 映射到 i18n key。注册进 i18n/index.ts 三处（语言包与注册行被并行批次 B9 提交一并入库，见 db25a4b1 说明）。验证：check:i18n 9 用例通过；vue-tsc + vite build 全量通过（修复 ComplaintStats 局部变量 t 遮蔽 i18n t、WebCService v-for 未用变量两处类型错误）；无既有组件测试，无新增。遗留：AccountPublishWorkbench.vue（87 行）等 social-media 大组件留下一轮滚动；待办：英文 locale 视觉走查。
- 2026-12-01：P2/P3/P4（最小项）实现启动。P3-①：system_prompt 语言跟随规则上线——`prompt_sources._build_language_rule()` 按 agent 默认链（`resolve_agent_default_locale`：实例 default_locale > 租户默认 > zh-CN）生成「## 语言要求」段，子智能体拼在「租户定制需求」之前（extra_prompt 可显式覆盖回复语言）、master 拼在渠道级额外提示词之前；greeting 语言改走作用域 B 链（`resolve_agent_locale`）。新建共享基建 `src/services/locale_resolver.py`（resolve_user_locale/resolve_agent_locale/resolve_agent_default_locale/resolve_tenant_locale，fail-open 回落 zh-CN）与 `i18n.set_locale_scoped/reset_locale` 作用域助手。
- 2026-12-01：P3-③ 渠道固定文案 locale 化——`ChannelSessionManager.process_and_persist` 入口按作用域 B 链 set 请求级语言作用域（finally reset），链内固定文案（session 错误兜底、runner_agent 重发 4 条、ask_render 校验文案、wecom_kf adapter/reply_delivery 降级文案）全部 t() 化；channel_routes 拦截路径（kf 到期/积分拦截、KF 提示、外层兜底 3 处）显式解析 locale 渲染。后端消息目录新增 channels.* 21 键。遗留：wecom_kf/message.py 常量转死代码、参数级中文（PAUSE_REASON_LABELS/recovery_summary 等）仍为中文。
- 2026-12-01：P3-② web_c `?lang=` 上线——后端 `_guard` 统一解析语言链（?lang= > 接待 agent 默认 > 租户默认 > zh-CN，访客不读 users.locale/localStorage）并 set 请求作用域，web_c 全部固定文案 t() 化（webc.* 18 键）；bootstrap 回显 `locale` 字段；前端 WebCChat.vue 抽取进 webcChat 语言包（zh/en 同构）、`?lang=` 经 IdentityQuery 随全部 API 透传、bootstrap 后按服务端回显 applyLocale 同步 UI 语言。
- 2026-12-01：P2 后端收口（通知/邮件模板多 locale）——`notifications.*` 85 键入目录；events.py 渲染函数 locale 参数化、repository.expand() 按 `resolve_user_locale` 注入 `_locale`（三条渲染路径覆盖、不入库）；smtp/im_webhook/三 App Adapter/web_push/旧 notification_service 全部 t() 化；web_push payload 增本地化 title/body、前端 service worker 优先使用（旧 payload 兼容）。遗留：参数级中文（producer 生产时落库）无法渲染期翻译，登记为已知限制。
- 2026-12-01：P2 后端收口（高频路径 error_code）——新建 `src/api/api_errors.py`（ApiError(HTTPException) + 统一 handler，响应体 success/error_code/error/detail/debug 脱敏，detail 兼容前端读取）；main.py 注册 handler + 全局兜底补 internal_error；登录/认证（auth.py、tenant_auth.py 响应模型加 error_code 字段，速率限制/验证码/凭证/租户停用分类映射）、积分三处（credit_gate/agent_runner_web/legacy_stream_bridge，error_code 统一 insufficient_credit，`code: NO_CREDIT` 保留向后兼容）、知识库 11 处、渠道配置 38 处改 ApiError。前端：auth/saasTenant 类型补 error_code，TenantLogin/UniversalLogin 接 localizeApiError，useAgent NO_CREDIT 文案走 errors.insufficient_credit。新增 tests/unit/test_api_errors.py 4 用例。遗留：portal 管理页与其余低频路径未收口（按设计暂缓），前端组件逐步接入 localizeApiError。
- 2026-12-01：P4 最小项（数字员工默认语言配置入口）——tenant_agent_instances.default_locale 全链打通：API 请求模型/overrides 分支（normalize 校验、空=清除）/列表下发；复制时继承；保存时失效 greeting 缓存；TenantAgentCustomizeDialog「基础信息」节新增默认语言三态下拉（zh-CN/en/跟随租户默认，仿 LLM 覆盖模式），saasMisc.customize 新增 3 键。
- 2026-12-02：P4 收尾（租户级默认语言配置入口）——PATCH `/api/saas/tenants/me` 放行 default_locale（`_clean_default_locale` 归一化校验，空值=null 清除恢复 zh-CN，与实例级口径一致）；`TenantDB.update` 白名单加 default_locale 并允许 None 清空；TenantSettings.vue 企业信息卡片新增「默认语言」两态下拉（中文（默认）/English，新增文案走 $t() 进 saasMisc.tenantSettings，存量硬编码留待散页批次）；invalidate_tenant_cache 已由 TenantDB.update 内置，/me 下发即时生效。新增 tests/unit/test_tenant_default_locale.py 11 用例（归一化 8 + DB 放行 3）。已登录成员界面语言在下次进入页面（/me 拉取）后生效。
- 2026-12-02：P1 数字员工名称/简介与业务菜单多语言实现完成——平台层译名落 `subagents/*/SUBAGENT.md` frontmatter（name_i18n/description_i18n + business_pages[].title_i18n，20 个内置智能体 + 27 个业务菜单页已注入英文，`SubagentLoader` 解析进 `SubagentConfig`）；DB 层 `subagent_definitions` 加 name_i18n/description_i18n、`tenant_agent_instances` 加 display_name_i18n/description_i18n（JSONB，管理后台/租户定制弹框可编辑，译名清洗防脏数据）；fallback 链统一收口 `src/saas/services/agent_name_resolver.py` `compose_effective_i18n`（zh-CN：租户译名 > 租户原文 > 平台译名 > 平台原文；其他 locale：租户译名 > 平台译名 > 平台 zh-CN 译名 > 平台原文——**用户裁决：租户只写中文覆盖名时英文界面回落平台译名，跳过租户中文原文**），API 返回完整 per-locale 映射、前端只做 `i18n[locale] || 原字段` 查表（`frontend/web/utils/agentName.ts`，消费点：MyAgents 卡片/侧栏/AppHeader/ChatContainer/工作成果/任务计划）；业务菜单图标匹配键由 title 关键字迁至 route 前缀（`BusinessPageIcon.vue` ROUTE_RULES 主匹配 + TITLE_RULES 兜底，**用户裁决**：译文不破坏图标匹配；简历库/职位管理顺带补齐专用图标）；出口覆盖 /api/subagents 列表与详情、/api/saas/my/allowed-agents、web_sessions 两接口（name_i18n/subagent_name_i18n 字段）、租户实例列表与 PUT（译名随 OVERRIDABLE_FIELDS，model_fields_set 语义支持 null/空 dict 显式清除）。**渠道侧豁免**（用户裁决：老外不用企微/钉钉/飞书；WhatsApp 等按需开发时再按作用域 A 接入）；greeting LLM 输入仍用中文名（作用域 B 不受影响）。验证：后端相关单测 85+17 通过（新增 tests/unit/test_agent_name_i18n.py 12 用例）、check:i18n 9 用例、vue-tsc + vite build 通过。遗留：DB 侧行（data-analysis/sales-assistant 等非 SUBAGENT.md 管理的定义）需经管理后台补英文译名；page_metadata.yaml 描述仍豁免。
- 2026-12-02：DB 直补随行——代码部署前，agent2 测试库（7 行）与生产库（6 行）已直接 SQL 补填译名，生产库并提前 ALTER 四个 *_i18n 列（与 db_update 2026-12-02 同语句幂等，部署时增量脚本重复执行无害）。两环境行集不同：aidefine-sales-assistant/pre-sales/travel-test 仅测试库有，sales-assistant-v2/travel-pro 仅生产有，各自按实际行补填。部署核对时生产列已存在属预期，非脚本异常。
