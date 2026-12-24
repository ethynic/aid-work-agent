# BOSS 简历筛选助手原生 CDP 设计

> 状态：✅ Phase 0 已通过（按产品确认的最小原生 CDP 门禁）  
> 日期：2026-07-22  
> 类型：Windows CLI 工具（Electron GUI 已随路线收敛删除，见 §16 决策 6）  
> 关联调研：[BOSS 直聘智能招聘 Agent 可行性调研](../../research/boss-recruiting-agent-research.md)  
> 开发状态（2026-11-24 补记）：原开发计划的 W1～W4（解除 widget 依赖与原生输入，2026-10-31～11-02）、C1～C3（沟通混排与搜索定位修正，2026-11-02）、R1（BOSS 0.3.29 提交与签名出包，`148f7945` 已推送）均已开发完成并通过独立测试与 CR。本机真实 BOSS 导航、筛选、读简历与原生键入通过，广告保留下的搜索读取通过；W4 当时标准会话搜索仍定位失败，随后由 C1～C3 修正（§10.6.1）。遗留：仅插件出包，未安装部署。原开发计划已清理（Git 历史可查），分项记录见 §10.6.1、§10.7.1、§10.7.2、§10.11。

## 当前恢复控制边界（2026-10-18纠正）

22个页面业务命令在CLI/MCP共用注册入口完成本地恢复闭环：领域执行与成功核验、必要的一次普通重试后，CLI调用既有后台视觉API获取处理建议，在本地执行/核验并在允许时继续原操作。提示词、GLM调用和20倍计费仅在后台API，CLI不直连厂商；服务器工具调度不接手新CLI故障。新回执明确owner=cli、公开领域事实v2，防止二次恢复；旧客户端服务端兼容保留。此流程是原受权设备动作内部恢复，不新增本地任务Agent或权限入口。两分流真机及独立验证已通过，详见[恢复设计U](boss-overlay-heal-design.md)及[计划17](../../plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md#17-cli本地闭环纠正2026-10-18)。

故障恢复现仅允许网页/绑定窗口的鼠标关闭，Escape建议、输入和window-escape实验入口删除；此前已验证的普通关闭详情/附件等业务Escape保留。旧恢复按键声明/回执只可读、不可执行，详见[恢复设计V](boss-overlay-heal-design.md)。

## 1. 结论

新建 CLI 工具 `clients/boss-resume-assistant/`，与现有 Agent、租户、渠道、服务端 Browser Runtime 和服务端数据库完全解耦。用户自己用日常 Chrome 带 `--remote-debugging-port=9222` 启动并扫码登录、关闭弹窗、进入推荐牛人页面；CLI attach 调试端点并在终端回车确认后，才通过 Chrome DevTools Protocol 的 browser WebSocket 建立连接（attach-only，程序绝不 spawn/kill 用户 Chrome，见 §16 决策 7）。

浏览器控制必须使用自行实现的原生 CDP 客户端，不得引入 Playwright、Puppeteer、Selenium 或其他会自动初始化页面执行上下文的浏览器自动化框架。详情阶段禁止发送任何 `Runtime.*` 方法，也禁止通过其他域间接创建 isolated world、RemoteObject 或注入页面脚本。详情正文和结构化摘要统一来自截图与本地 OCR；DOMSnapshot 仅用于列表定位和结构辅助。

首版采用以下已经验证可行的详情读取通道：

```text
推荐列表 DOMSnapshot
  → 原生 CDP Input 点击候选人（Phase 0 必须补齐稳定性验证）
  → Page.captureScreenshot 获取详情视口
  → Input.dispatchMouseEvent(mouseWheel) 分段滚动
  → 相邻截图重叠匹配并拼成长图
  → 本地 OCR 生成 ViewedResumeSummary 和正文
  → OCR 正文整理为筛选用 Markdown
  → 硬规则 + LLM 三态筛选
  → 原生 CDP Input 执行打招呼或不合适
  → 本地审计日志
```

## 2. 实验事实与架构约束

### 2.0 Phase 0 工程化进度（2026-07-22）

已在 `spikes/boss-native-cdp/` 建立可重复的原生 WebSocket 工具骨架（该探针工程已完成使命，2026-08-05 随路线收敛删除，结论固化于本文）：请求 ID 与 session 路由、超时/断开处理、CDP method 强制白名单、`Runtime.*` 与脚本注入硬拒绝及脱敏 JSONL 审计。当前命令只允许用户确认页面就绪后采集推荐页 DOMSnapshot、当前视口截图和实际 method 审计，不自动导航、刷新或执行写动作。离线自动化测试覆盖协议安全与清理、Chrome 150 dense array 与标准 sparse `{index,value}` 两种 DOMSnapshot 序列化、嵌套 iframe owner 偏移、各层滚动偏移、`nodeValue`/`contentDocumentIndex` 未知形态 fail-loud、重复文本、零面积点击区和招聘写动作文案拒绝。

2026-07-22 现场真机部分门禁结果：原生 Input 打开详情 2/2 成功；详情滚动 3 次并逐次截图成功；完整 Escape `rawKeyDown`/`keyUp` 2/2 成功；两份详情 DOMSnapshot 正文可读。根据产品决策，不再捕获 WASM `abstractData`，固定摘要探针及相关协议权限已删除。后续摘要门禁只验证分段截图、本地 OCR 与字段归一化链路。

2026-07-22 产品现场最终验收：基于 fresh 页面截图选择当前完整可见卡片，在卡片左侧正文区域使用原生 Input 打开详情成功，详情截图成功，单次完整 Escape 成功返回列表，未触发任何招聘写动作。产品明确以上述“打开详情 → 截图 → Esc 退出 + 无 Runtime/WASM”作为 Phase 0 通过标准；批量稳定性、长图拼接、OCR 和写动作分别留给后续 Phase，不再阻塞 Phase 1。

这只是 Phase 0 工程化与两个真机只读样本基线，不代表真机门禁通过。原生 Input 点击/滚动/Escape 的 20 次稳定性、截图重叠连续性、本地 OCR 摘要完整性及用户确认下的最小写动作仍需逐项验证。现场 DOMSnapshot 和截图含明文候选人 PII，只允许在用户显式确认后写入受保护临时目录，禁止入库/提交并在取证后立即删除；正式客户端必须使用加密附件目录。

### 2.1 已确认的最小刷新触发条件

在同一 Chrome、同一 profile、同一已登录页面上完成的单变量实验结果：

| 操作 | 是否刷新详情 |
|---|---|
| 仅连接 browser WebSocket | 否 |
| `Target.getTargets` | 否 |
| `Target.attachToTarget(flatten=true)` | 否 |
| `Page.enable` | 否 |
| `Network.enable` | 否 |
| `DOMSnapshot.captureSnapshot` | 否 |
| `Page.captureScreenshot` | 否 |
| `Input.dispatchMouseEvent(mouseWheel)` | 否，且能滚动详情正文 |
| `Runtime.enable`，不 evaluate | **是** |
| Playwright/Puppeteer 创建 Page、枚举 pages/frame 或读取详情 | **是或高度相关** |

因此问题不是 `locator.click()` 的选择器写错，也不是普通 CDP 连接本身被检测。最小可复现触发条件是 `Runtime.enable`。Playwright/Puppeteer 在创建 Page 抽象、发现 frame 和建立 execution context 时通常会隐式启用 Runtime；业务代码即使没有显式调用 `evaluate()`，也可能在框架初始化阶段触发详情刷新。

### 2.2 Canvas 与结构化数据事实

- 推荐列表 `/web/frame/recommend` 是普通 DOM，DOMSnapshot 能读取大量文本和布局节点。
- 详情 `/web/frame/c-resume` 的核心是 `DIV → CANVAS`，DOMSnapshot 只有外围节点，无法通过 Turndown、Readability 或 markdownify 得到正文。
- 详情接口 `/wapi/zpjob/view/geek/info/v2` 返回 JSON 外壳，但 `geekDetailInfo=null`；完整载荷位于 `encryptGeekDetailInfo`，由约 2.9 MB 的 WASM 解密并绘制。
- WASM 解密链路仅作为已知页面实现事实记录，不接入产品。为避免脚本注入和 frame 时序不确定性，结构化查看摘要统一由详情截图的本地 OCR 生成；列表 DOMSnapshot 仅提供定位和字段校验辅助。
- 原生 CDP 滚轮已经验证能稳定滚动详情，分段截图可覆盖 Canvas 正文。

## 3. 产品范围

### 3.1 首版目标

1. 用户每次启动后在可见 Chrome 中手动完成登录和页面准备。
2. 读取当前岗位的推荐候选人列表，建立稳定候选人指纹和处理队列。
3. 逐个打开详情；每次成功打开后先完成分段截图、长图拼接、本地 OCR 和字段归一化，再生成并落库 `ViewedResumeSummary` 与筛选用 Markdown。
4. 按岗位知识执行“硬规则 → LLM 证据化判断”。
5. 合格候选人点击“打招呼”；不合格候选人点击“不合适/不感兴趣”并选择原因；不确定候选人不执行页面动作。
6. 每个候选人的查看时间、结构化摘要、输入、结论、原因、证据、页面动作和动作结果写入本地日志。
7. 支持暂停、恢复、去重、人工复核和导出。

### 3.2 不在首版范围

- 自动填写账号、密码、短信验证码、扫码或验证码。
- 无界面后台运行或隐藏浏览器。
- 绕过安全校验、修改浏览器指纹或注入 stealth 脚本。
- 调用未公开接口直接执行打招呼、不合适等写操作。
- 依赖 WASM hook、`abstractData` 或任何页面脚本注入获取正文或摘要。
- 接入现有 Agent 服务端、多租户、聊天渠道或云端任务调度。
- 多招聘平台适配。

## 4. 总体架构

```mermaid
flowchart LR
    U["用户"] --> UI["CLI 终端（岗位 YAML / 回车门禁 / stdin 控制）"]
    UI --> O["任务状态机"]
    O --> C["Raw CDP Gateway"]
    C --> CH["用户日常 Chrome（attach 调试端口）"]
    CH --> B["BOSS 招聘页面"]

    C --> L["列表 DOMSnapshot 解析器"]
    C --> S["详情滚动截图器"]
    S --> ST["截图裁剪与重叠拼接"]
    ST --> OCR["本地 OCR Adapter"]
    L --> N["Resume Normalizer"]
    OCR --> N
    N --> R["硬规则 + LLM 筛选器"]
    R --> A["动作规划器"]
    A --> C
    A --> W["WinMouseClicker（Win32 真实鼠标通道）"]
    W --> CH

    O --> DB["本地 SQLite"]
    ST --> FS["本地加密附件目录"]
    R --> DB
    A --> DB
```

### 4.1 进程职责

| 组件 | 职责 | 禁止事项 |
|---|---|---|
| CLI 入口 | 岗位配置、进度输出、人工复核（HTML 报告）、日志导出 | 不直接访问 CDP 或密钥 |
| 主进程（node） | 状态机、Chrome attach、SQLite、任务编排 | 不解析具体页面选择器 |
| Raw CDP Worker | WebSocket、协议白名单、请求关联、截图和 Input | 禁止 Runtime；禁止任意 method 透传 |
| BOSS Adapter | 列表快照解析、坐标定位、详情状态识别、动作语义 | 不执行 LLM 判断 |
| Capture/OCR Worker | 裁剪、滚动、拼接、OCR、Markdown | 不控制招聘动作 |
| Screening Engine | 硬规则、LLM、证据和三态结论 | 不直接点击页面 |
| Audit Store | 候选人、评估、动作、错误和附件索引 | 不保存账号密码和验证码 |

## 5. Chrome 生命周期

### 5.1 启动（attach-only）

程序**不启动 Chrome**。用户自己用日常 Chrome 带调试端口启动（正常 profile、已有登录态）：

```text
chrome.exe --remote-debugging-port=9222 --user-data-dir="C:\chrome-boss-profile"
```

`--user-data-dir` 用目录联接到真实 User Data（绕过 Chrome 150+ 默认 profile 禁用调试端口的限制）。程序仅通过 `http://127.0.0.1:9222/json/version` 探测端点、解析 `webSocketDebuggerUrl` 后 attach；任何路径不得 spawn/kill 用户 Chrome、不得删除任何 profile（背景见 §16 决策 7：spawn 全新 profile 扫码登录触发 BOSS 风控封号）。

### 5.2 手动登录门禁

1. CLI 探测调试端点但保持 CDP WebSocket 完全断开。
2. 用户扫码登录、进入“推荐牛人”、选择岗位并关闭所有遮挡弹窗。
3. 用户在终端回车确认“登录和页面准备完成”。
4. 应用只调用 `/json/version` 和 `/json/list` 做只读检查。
5. URL、页面目标和截图预检通过后才建立 Raw CDP session。

应用不得通过轮询 DOM 判断扫码是否成功，因为这会过早初始化页面控制链路。

## 6. Raw CDP Gateway

### 6.1 强制白名单

所有协议调用必须经过单一网关；业务模块不能直接发送 CDP method。首版允许的方法：

```text
Target.getTargets
Target.attachToTarget
Target.detachFromTarget
Page.enable
Page.disable
Page.getFrameTree
Page.captureScreenshot
Page.navigate
Network.enable
Network.disable
Network.getResponseBody
DOMSnapshot.captureSnapshot
Input.dispatchMouseEvent
Input.dispatchKeyEvent
```

如需新增方法，必须先写单变量真机实验、更新本设计并添加协议审计测试。

### 6.2 硬拒绝列表

```text
Runtime.*
Debugger.*
Page.createIsolatedWorld
DOM.resolveNode
任何返回或操作 RemoteObject 的方法
任何 evaluate/callFunction/binding 方法
任何 script injection
```

`Page.addScriptToEvaluateOnNewDocument` 和 `Page.removeScriptToEvaluateOnNewDocument` 均不在白名单内。网关拒绝业务层传入任何脚本；摘要只走截图、本地 OCR 与归一化链路。

网关遇到拒绝方法必须抛出不可恢复错误、暂停任务并写审计日志，不能静默忽略。

### 6.3 协议审计

每个 session 记录：

- method、时间、sessionId 哈希、参数摘要、耗时、结果状态；
- 禁止记录响应正文、Cookie、securityId 和完整候选人隐私；
- 真机验收导出唯一 method 集合，自动断言不存在 `Runtime.*`；
- CI 扫描依赖树，禁止出现 Playwright、Puppeteer、Selenium。

## 7. 推荐列表读取与候选人定位

### 7.1 数据来源

使用 `DOMSnapshot.captureSnapshot` 读取推荐 frame 的：

- 姓名、年龄、学历、工作年限、活跃状态；
- 期望城市、期望职位、期望薪资；
- 最近公司、职位、经历时间；
- 标签和列表可见摘要；
- 布局节点和候选人卡片边界。

解析器按 frame URL、DOM层级、文本模式和几何邻接共同识别卡片，不依赖单一 CSS 类名。任何卡片无法唯一定位时标记为 `UNLOCATABLE`，不得猜坐标点击。

推荐列表会动态重排并使用虚拟滚动。现场单次验证必须先获取 fresh DOMSnapshot，再选择当前可见且唯一的候选文本；页面变化后重新采集，不复用旧姓名或坐标。自动动态选卡与批量循环不属于当前最小工具范围。

真机发现顶部部分可见卡会被固定 header 遮挡：其 DOMSnapshot 坐标有效，但点击落在 header 上。定位器因此要求候选容器、正文点击点和动作锚点均完整落入 iframe 可见边界及根视口安全内容区，默认顶部 inset 150px、底部 inset 20px；跳过顶部/底部裁切卡并选择下一张完整卡，无完整卡时不发送点击。

Chrome 150 真机快照确认 `DOMSnapshot.layout.bounds` 已是各文档视口相对坐标，即使子文档 `scrollOffsetY` 非零，可见候选人的 bounds 仍直接对应当前截图。坐标换算只累加嵌套 iframe owner 的可见 bounds，不再减 document/owner `scrollOffset`；后者仅作诊断。旧的重复扣减会把滚动后仍可见的候选人算成负坐标并错误拒绝。

### 7.2 候选人指纹

优先使用页面提供的稳定加密候选人 ID；不可用时使用以下字段生成本地 HMAC 指纹：

```text
岗位ID + 姓名 + 最近公司 + 最近职位 + 工作年限 + 教育摘要
```

指纹只用于本地去重，不能作为跨账号全局身份。

### 7.3 打开详情

2026-10-18真机校准：详情打招呼同样不能把canvas姓名当DOM前置。无法读取可信详情姓名时，复用本调用“清残留→唯一原目标卡片点击→完整三锚点”重建归属；背景列表姓名不充当身份，准备与打开共用一次普通重试，最终外发unknown不重开或重发。PDF附件预览按可见附件frame及所属文档画布/可见内容核验，loading只轮询；表单TEXTAREA读取textValue，日期读取实际点击点所属INPUT。仅显式screenshot --snapshot-output导出本机取证，不新增浏览器控制通道。打开详情优先复用已加载卡片双向定位及fresh身份核对，避免只向下漏找上方目标；标记不合适后允许其他原条目保持的列表尾部补位，原unknown不重放。验收与内部滚动可证范围见操作验证计划16及恢复设计T.1。详见[操作验证计划第15节](../../plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md#15-剩余命令真机验收与发现修正2026-10-18进行中)。

2026-10-16局部修正：`boss_open_detail`的打开成功后态采用简历画布、详情操作列内“打招呼/继续沟通”和画布右侧“经历概览”共同确认；姓名位于canvas，DOM找不到姓名不等于未打开或姓名不符。复用操作列结构排除列表同名按钮，画布已出现但侧栏未完成时继续轮询。此处只判断详情打开状态，不替代发送前身份验证；当前默认点击通道沿用§16决策9的Win32。实施/真机记录见[操作验证计划](../../plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md)。以下保留原始阶段方案。

1. 从 DOMSnapshot 布局得到卡片内部安全点击点。
2. 使用 `Input.dispatchMouseEvent(mousePressed/mouseReleased)` 发送真实坐标点击。
3. 通过 `Page.getFrameTree`、Network 中的 `/web/frame/c-resume/` 或截图视觉状态确认详情出现。
4. 超时后只允许一次重新快照和重新定位；禁止盲目重复点击。
5. Phase 0 必须完成原生 Input 点击稳定性门禁，未通过前不得进入批量开发。

## 8. 详情读取

### 8.1 ViewedResumeSummary 查看日志

每次视觉和frame信号确认详情成功打开后，必须在同一数据库事务中写入一条查看记录。只有摘要已落库，候选人才可以进入筛选和页面动作阶段。

```ts
interface ViewedResumeSummary {
  candidateFingerprint: string;
  jobFingerprint: string;
  viewedAt: string;
  source: 'OCR_NORMALIZED' | 'LIST_DOM_FALLBACK';
  completeness: 'COMPLETE_SUMMARY' | 'PARTIAL_SUMMARY';
  baseInfo: {
    name?: string;
    gender?: string;
    activeTime?: string;
  };
  workExperiences: Array<{
    company?: string;
    position?: string;
    start?: string;
    end?: string;
    duration?: string;
  }>;
  projectExperiences: Array<{
    name?: string;
    role?: string;
    start?: string;
    end?: string;
    duration?: string;
  }>;
  educationExperiences: Array<{
    school?: string;
    degree?: string;
    major?: string;
    start?: string;
    end?: string;
  }>;
}
```

来源优先级：

1. `OCR_NORMALIZED`：从详情截图的本地 OCR 中恢复结构化摘要。
2. `LIST_DOM_FALLBACK`：OCR失败时，至少保存列表可见摘要并标记 `PARTIAL_SUMMARY`，任务暂停等待人工处理，不能继续执行写动作。

查看日志不保存头像URL、userId、securityId、encryptGeekId、encryptJobId、lid 或 `encryptGeekDetailInfo`。Network 捕获到的加密正文只用于诊断，不写业务日志。

### 8.2 滚动截图

详情截图只使用 `Page.captureScreenshot(captureBeyondViewport=false)`。`captureBeyondViewport=true` 不能展开内部 Canvas 滚动容器，不能作为长图方案。

流程：

1. 对详情正文区域连续发送向上滚轮，直到连续两次正文截图相似度超过阈值，确定顶部。
2. 截取顶部视口并裁掉左侧导航、顶部菜单、右侧固定操作栏和悬浮广告。
3. 每次向下滚动正文可视高度的 65%～75%，保留至少 25% 重叠。
4. 等待 Canvas 稳定：连续两次小图差异低于阈值，最长等待 2 秒。
5. 保存分片，使用相邻分片的正文重叠区域计算位移。
6. 裁掉重复部分后纵向拼接为单张 PNG。
7. 连续两次滚动后正文主体不变则判定到底；同时设置最大 20 片硬上限。
8. 拼接完成后做断层检测；失败则保留分片并进入人工复核，不生成伪完整长图。

截图算法不得依赖 `scrollTop`、DOM evaluate 或页面注入。

### 8.3 OCR 与 Markdown

OCR Adapter 输入长图或分片，输出：

```ts
interface OcrBlock {
  text: string;
  confidence: number;
  box: [number, number, number, number];
  pageIndex: number;
}
```

Phase 0 先固定 provider 边界：provider 必须是本机进程内或本机可执行程序，不允许在线 OCR API；未配置、程序不可用、输出字段或坐标非法时必须 fail-loud 并暂停。离线 fixture 只验证 `OcrBlock` 契约，不能作为识别成功或摘要完整性的证据。仓库现有 PaddleOCR 工具调用在线服务，因此不复用于独立桌面应用。

Normalizer 按坐标、字号视觉特征和关键词恢复章节：个人优势、期望职位、工作经历、项目经历、教育经历、技能。列表 DOMSnapshot 中已有的公司、职位、日期优先级高于 OCR；发生冲突时保留两个值并进入人工复核，不静默覆盖。

## 9. 筛选模型

### 9.1 三态结论

```text
QUALIFIED    合格，可计划打招呼
REJECTED     不合格，可计划不合适
UNCERTAIN    信息不足或冲突，不执行动作
```

### 9.2 两阶段判断

1. 硬规则：城市、薪资、学历、工作年限、必须技能、排除行业等确定性条件。
2. LLM：仅分析硬规则未决项，输出结论、逐条证据、缺失信息和置信度。

LLM 输入使用 Markdown，必须包含岗位知识版本和候选人字段来源。LLM 输出通过 JSON Schema 校验；无法引用简历证据的结论降级为 `UNCERTAIN`。

## 10. 页面动作

### 10.1 动作前置条件

- 当前详情候选人指纹与评估记录一致；
- 页面截图显示详情仍打开；
- 按钮只匹配到一个目标区域；
- 结论不是 `UNCERTAIN`；
- 当前 session 未达到用户设置的动作上限；
- 动作未在本地成功记录过。

### 10.2 原生 Input 执行

- `QUALIFIED`：定位“打招呼”按钮，发送 mousePressed/mouseReleased，随后通过截图、Network或列表状态验证结果。
- `REJECTED`：定位“不合适/不感兴趣”，选择映射后的原因，确认结果。
- `UNCERTAIN`：不点击，加入人工复核。
- 关闭详情：使用 `Input.dispatchKeyEvent` 发送 Escape；失败时暂停，不点击不确定的关闭位置。

任何写操作都必须具有 `PLANNED → SENT → CONFIRMED/UNKNOWN/FAILED` 状态。`UNKNOWN` 不自动重试，防止重复打招呼。

### 10.3 双通道点击执行

**2026-10-31 输入定位修正（取代旧 legacy widget 换算/命中要求）**：普通 Win32 点击、滚轮、点击后键入及拖动统一采用 §10.11 的顶层网页内容区物理矩形。历史 `Chrome_RenderWidgetHostHWND` 可见性与精确 HWND 命中不再作为输入条件；输入通道仍为 Windows 真实事件，领域定位及结果核验不变。

真机实证（2026-08-05，见 §16 决策 8）：BOSS 反作弊 SDK 对 CDP 合成鼠标事件**选择性拦截**，浏览类操作放行、筛选类控件拦截。因此点击执行分双通道：

- **定位统一走 CDP DOMSnapshot**：元素文本 → 结构化坐标（含 iframe owner 偏移累加），禁止大模型估算坐标。
- **通道 1 CDP** 用于列表滚动、Escape 和部分弹层操作。批量打开详情仅在多次原生窗口拒绝后、重新确认同一候选人时才允许使用浏览点击。
- **通道 2 Win32（`WinMouseClicker`）** 用于常规打开卡片详情、简历画布滚动、筛选和职位切换。打招呼、标记不合适等写动作也直接走 Win32，结果未知时不重复提交。

Win32 通道实现要点：

- **坐标换算**：page点和viewport使用同一口径，按UIA顶层Document的物理内容矩形比例映射；不读取legacy widget矩形，不固定乘除DPI。每次输入重新观察，见§10.11。
- **落点守卫**：点击前落点须在当前内容区域，`WindowFromPoint`的根窗为原主窗并核对PID；保留前台/光标/几何检查及原有一次抬窗，不要求命中指定辅助HWND。（防截图影像及其他窗口/owned popup吃点击。）
- **点击**采用 `SetCursorPos + mouse_event`。常规移动 10 步，每步等待 25ms，悬停 500ms 后核对落点，按下 70ms 后释放。绑定窗口与光标已就位时的处理见 §10.11。
- **用户提示**：Win32 点击借用真实光标（约 1s），执行期间 CLI 必须提示用户手离鼠标。

### 10.4 沟通页「不合适」标记（ChatRejectExecutor）

沟通页（`/web/chat/index`）当前会话右侧面板底部有「不合适」按钮，点击将当前沟通的候选人标记为不合适。与 §10.2 的推荐详情 REJECT（绑定评估结论 + ActionStore 状态机 + 原因映射）不同，这是**手动触发的单发写动作**，面向 CLI `reject` 子命令与 chat 对话模式（「这个不合适」）。

- **定位**：DOMSnapshot 全页精确匹配「不合适」，限定右侧面板区域（cx > 850，同 ResumeConsentExecutor 的 LIST_MAX_X 分界，排除左列会话列表），必须恰好 1 个可见命中；0 个（未打开会话/已标记）或多个 → fail-loud，绝不猜坐标。
- **点击**：走 §10.3 通道 2 Win32 真实鼠标（写动作按钮被风控 SDK 拦截，实证见 §17）。
- **确认层处理**（点击后 fresh snapshot 分支）：
  - 「不合适」直接消失 → 成功。
  - 出现唯一「确定」按钮（确认弹层）→ 再点一次「确定」，然后校验「不合适」消失。
  - 出现不合适原因选项（`REJECT_REASON_OPTIONS` 文案）→ **fail-loud 停止请人工选择**：手动触发场景没有评估理由可映射，绝不乱选原因。
- **结果确认**（满足其一即成功）：右侧区域「不合适」按钮消失；或右侧面板头部候选人姓名变化——真机 2026-08-06 实证：标记成功后 BOSS 自动切换到下一个会话（新会话也有「不合适」按钮），只查按钮会误报失败。姓名取面板头部识别带（cx>850, 130≤y≤400）内最上最左可见文本。两者都不满足 = 点击被拦截/弹层未处理，fail-loud 请人工查看。
- **踩坑（2026-08-06 真机）**：①同一文案在 strings 表可能有多个条目（「不合适」有 2 个下标，可见布局节点挂在第 2 个），`findIndex` 只取第一个会漏，必须遍历全部下标；②遍历全部 document 时，后台标签页/隐藏 iframe 的 owner 无可见 bounds，`accumulateOwnerOffset` 会抛，需 try/catch 跳过。
- **不做的事**：不写 ActionStore（无幂等键来源，手动场景由人保证不重复）、不自动滚动、不批量（一次只标当前会话）。

### 10.5 约面试表单填充演示（InterviewDemoExecutor）

沟通页当前会话 → 点「约面试」→ 表单浮窗填备注 + 选日期 → 点「取消」。**演示用途：只填充不发送，执行器没有任何点击「发送」的代码路径**（CLI `interview` 子命令）。

真机校准（2026-08-06，全部实证）：

- **表单控件多为无布局文本节点**：备注 placeholder（「请输入备注事项，最多140字」）、「选择日期」placeholder、选中后的日期值（「2026-08-07」）都在 strings 表但**无 layout bounds**（input/textarea 的 value/placeholder 机制）——不能按文本定位点击，日期校验只能查 strings 存在性不能查坐标。
- **锚定定位**：备注 textarea 用右下角「/140」字数计数器（有 bounds）锚定，点其左上 300/40 处聚焦；日期下拉用「面试时间」标签锚定，点其右侧 230px 处。
- **逐字输入**：CDP `Input.dispatchKeyEvent(type='char', text=字)` 逐字输入中文畅通（风控拦鼠标不拦键盘），150ms/字拟人节奏；输入校验用「/140」计数器左侧同行的数字节点（textarea 内容不在 DOM 文本里）。
- **日期选择**：点日期下拉开出日历面板，日期数字在日历区域（相对标签 x +60~+540 / y +40~+520）内唯一；跨月（明天是 1 号）先点面板右上角下月箭头（标签右 455 / 下 85）。选中日历自动关闭。
- **每步结果校验**（fail-loud）：表单打开校验（「线下面试邀请」标题可见）→ 字数校验 → 日期 strings 校验 → 取消后表单关闭校验；任何一步不符立即停止请人工查看，绝不盲点下一步。

### 10.6 沟通页发消息与搜索找人（ChatSearchExecutor / ChatSendExecutor）

> 2026-09-10 审核：当前发送后全页 strings 校验存在误判风险，后续替换方案见 [BOSS 写后验证设计](boss-send-verification-design.md) 与 [开发计划](../../plans/recruiting/boss-send-verification-dev-plan.md)。本节实现描述保留为现状；新方案未实施，不能以现有成功状态视为 P0′ 真机门禁已通过。

沟通页「搜索找人 + 输入 + 发送」链路，封装为两个 CLI 子命令（`send-to` / `send-current`）与同名 MCP tool（`boss_send_to` / `boss_send_current`）。默认**真发送**；`--dry-run`（`dry_run=true`）只输入不点发送，用于测试链路。

2026-11-19 agent2 验收确认，新版 BOSS 侧栏进入沟通页的入口为「消息」。`boss_goto chat` 优先定位「消息」，仍支持旧页面的「沟通」，并以绑定标签的 `/web/chat/index` 路由确认到达。菜单缺失或未到目标页属于页面状态异常。实际观测到 BOSS 登录页时才返回 `NOT_LOGGED_IN`。

真机校准（2026-08-13，窗口 1249x1277）：

- **搜索框定位范式（2026-08-27 真机诊断重写，v0.2.3 的 diff 范式已废弃）**：搜索框现为**原生 <input>**——点搜索入口后左栏收缩条**原位变形**为 INPUT（真机 @(198,124,339,34)，与点击前 DIV 几乎重合），没有「新增节点」可 diff。现行定位：单快照直接识别（①INPUT+形态（cx<68%/cy<45%/w>max(150,8%)/h≤60）唯一；②多 INPUT 取与入口 |Δy|≤80 邻近唯一；③0 INPUT 回退 contenteditable DIV 唯一且 cx<44% 防聊天气泡容器误命中）。输入落地校验失败（聚焦竞态）→ clearInput（CDP ctrl+a modifiers=2 + Delete 清空）→ 300ms → fresh 重定位 → 再输入 → 再校验，仍败 fail-loud。
- **搜索找人（ChatSearchExecutor.openContact）流程**：
  1. 点搜索图标：坐标 `(519,135)`，**GetCursorPos 校准的固定常量**——该图标是 CSS 背景图，DOMSnapshot 抓不到节点，无法几何定位，只能用真机标定值（窗口尺寸/布局变化需重新校准）。
  2. 等 ~1400ms 弹层后定位搜索框：点图标后弹出的 doc0 INPUT，靠几何定位（DOMSnapshot 不暴露 tagName）——doc0 layout bounds 中 cx<850、y∈[100,200]、w>200 的**唯一**节点；0 或多个 fail-loud。真机搜索框 center `(368,141)`。
  3. Win32 `clickAndType` 原子「点击搜索框聚焦 + 真实键盘逐字输入姓名」（200ms/字）→ 等结果异步渲染。
  4. 等搜索结果异步渲染（`SEARCH_RESULT_DELAY=2500ms`）后，按目标姓名定位结果项：DOMSnapshot 找 `trim===姓名` 的可见节点（cx<850 左侧结果区、视口内）唯一命中点击。
  5. 真机修正（2026-08-13）：曾因 `sleep` 太早（1100ms）误判"结果卡片人名 DOMSnapshot 抓不到（视口内 0 命中）"，实为延时不够（结果项异步渲染，等够后项有 layout bounds）；且不再点固定第一项（旧实现 cx=287、y=联系人+24 的偏移）——目标未必在第一项会点错人，改为直接按目标姓名定位。
  6. 等 ~2000ms 后校验进入对话：发送按钮出现（locateSendButton 命中 1 个）；0 个（结果不存在/点击未生效）或多个 fail-loud。
- **发消息（ChatSendExecutor.sendMessage）流程**：
  - 定位发送按钮：DOMSnapshot 文本「发送」，cx>850（LIST_MAX_X）视口内**唯一**命中；0/多个 fail-loud。真机 center `(1146,1233)`。
  - 激活输入框+输入：发送按钮 center + 固定偏移 `(-130,-38)`（真机 `(1016,1195)`，输入框无独立可定位节点，靠发送按钮反推）→ Win32 `clickAndType` 原子「点击聚焦 + SendInput 逐字真实键入」。
  - 聊天输入框 value 进了 DOMSnapshot strings（dry-run 可校验输入内容）。
- **dry-run**：输入后校验 `strings` 含 message 即返回（sent=false，effect=none），不点发送。
- **真发送校验（TODO 真机验证）**：点发送按钮（Win32 写动作）后，期望输入框清空（strings 不再含 message）；若仍含 message → `EXECUTION_UNKNOWN`（消息「无法确认是否发出」），系统**不自动重试**，请人工查看。注意：发送成功后消息会作为聊天气泡出现在历史里（也在 strings），本 naive 校验的真机可区分性待验证，必要时改为查消息气泡出现等更稳信号。
- **坐标鲁棒性策略**：动态元素（搜索框、发送按钮、搜索结果项）一律 fresh DOMSnapshot 几何/文本定位，不写死坐标；仅搜索图标（CSS 背景，DOMSnapshot 抓不到节点）写死真机标定常量（GetCursorPos 校准）。写死的常量均带校准来源注释。
- **fail-loud 校验点**：搜索框 0/多个、目标姓名结果项 0/多个（视口内）、点结果后无发送按钮、发送按钮 0/多个、发送后输入框未清空（UNKNOWN）——任一歧义抛错，绝不盲发。
- **通道（2026-08-26 用户定调：点击/输入第一优先 Win32，防爬是关键）**：所有点击（搜索图标/结果卡片/发送按钮等）走 Win32（deps.click）；键盘输入走 Win32 `clickAndType`（一次 ps1 调用原子完成：拟人点击聚焦 500ms → SendInput KEYEVENTF_UNICODE 逐字真实键入 200ms/字，中文走 wScan 全 16 位——keybd_event 的 bScan 单字节装不下中文；§17 坑10 的「禁 SendInput」仅指鼠标绝对坐标）。CDP `typeChar` 通道已移除。**回退记录**：2026-08-24 曾因误判「Win32 DPI 换算偏差」把搜索入口/搜索框聚焦/结果卡片/激活点全改 CDP 点击——后经用户澄清实为**窗口被移动、输入框不在可见范围**所致（§17 坑22），换算本身无偏差，2026-08-26 全部回退 Win32 并真机复验（搜索找人 + dry-run 输入链路通过，245/245 测试绿）。永不 Runtime.*/Playwright（methodPolicy 白名单）。
- **为什么用搜索找人定位会话**：会话列表**可滚动**（`CHAT_LIST_SCROLL_POINT={x:550,y:900}` + CDP `mouseWheel` + `ResumeConsentExecutor.listSignatureOf` 判到底，接受简历场景已真机验证有效），并非不能滚。但已知姓名精确找人时，搜索（`ChatSearchExecutor`）比"滚动逐屏翻找 + 文本匹配"更直接可靠——滚动翻找必须正确用 `listSignatureOf`（cx<850 全文本 y 签名）判到底，若误用局部人名序列会混入导航/推荐卡片标签误判"到底"提前退出（本次实验曾因此误判，实为诊断方法错而非滚动失效）。搜索与滚动互补，非"滚动失效才搜索"。

### 10.6.1 沟通页混排与搜索定位修正（2026-11-02）

用户反馈沟通列表首位/中部可插广告，也可含置顶会话。11-02只读现场确认`user-list`中首块为`batch-chat-intention`推广组件，后续才是`geek-item-wrap → geek-item → geek-name`；不能假设首项或最上方短文本是联系人。参照推荐页按真实卡片结构识别业务对象的原则，不维护广告文案黑名单，不把广告/分隔组件当列表结束。

- **页面与选中状态分开**：页面身份继续按原target URL的`/web/chat/index`判定，广告/置顶不改变页面身份；未选会话或指定联系人未打开按已有UI_CHANGED说明状态，不再用WRONG_PAGE诱导重复切页。真正URL不符仍WRONG_PAGE；不新增wire错误码或恢复层。
- **真实会话条目**：在已有ChatReadExecutor内统一提取主文档真实`user-list`子树下的完整class token `geek-item`及其`geek-name`姓名字段。推广块、外部同名文本、wrapper及置顶提示不当姓名；置顶会话仍为真实条目，排序不作为身份。同名真实会话保持歧义拒绝，点击绑定对应条目可见范围；读联系人、未读列表与打开会话共用条目定义。
- **当前搜索组件**：入口、输入框、联系人分类/结果定位均限定沟通页主文档，复用已实测组件与文本/几何定位；不能把后台推荐iframe的图标/文本算入候选。输入落地优先检查定位到的INPUT的inputValue（含空值-1），不以全页同字出现冒充成功；已验证的contenteditable兼容也须限制到输入区域。
- **结果身份**：搜索结果定位后仍须fresh会话头部等于目标，错误目标不能到发送步骤。11-02现场姓名高亮拆为普通文本＋`hightrare`子节点，原最左文本法截断末字；现在合并头部唯一可见`name-box`内的文本（DOM顺序），多个姓名框返回不可读，旧无该字段的布局保留原解析。只修有现场和测试支撑的定位点，不扩大失败重试范围。

前期回归已区分：原快照全document搜索入口61–64候选、仅主文档唯一；这证明跨文档污染，但尚未证明广告就是该歧义的唯一原因。现场无选中会话时URL仍是chat，现有错误映射将其报告WRONG_PAGE，属于状态语义错误。具体实施与独立验证记录见下段。不改原生输入宿主、服务端或已交付旧客户端。

**开发与验收**：主控相关67项、独立相邻254项及9个额外探针通过，独立CR无未解决P0/P1/P2。本机广告保留，标准`boss_open_chat`两次均`via=search`且完整姓名后验通过，`boss_read_chat`成功，URL及target未变。真实置顶变体尚未采样，只做结构fixture；未真发消息，未提交或部署。[脱敏证据](../../incidents/evidence/boss-widget-stuck-hidden-20261030/chat-mixed-validation-20261102.json)。

### 10.7 职位切换（list-jobs / select-job）

推荐牛人页与沟通页顶部都有职位选择器（招聘者多职位切换，看不同职位的牛人/沟通）。真机实验 2026-08-13（推荐牛人页，窗口 1249x1277）：

- **职位框定位**：参考「筛选」按钮（`/筛选(·\d+)?/` 文本，真机 `(1156,70) 筛选·3`）**同行左侧**的「职位 _ 城市 薪资」文本（真机 `(916,70) PHP开发工程师 _ 上海 8-12K`，doc2）。点击它展开职位下拉。沟通页为「全部职位」下拉（`(240,141)`），结构类似（其下拉职位项 DOMSnapshot 采样同此节方法）。
- **解析所有职位（关键方法 + DOM 模型）**：遍历 `documents[].nodes.nodeValue`（**所有节点，含无 layout bounds 的文本节点**，不只 `layout.nodeIndex`）找「职位 _ 城市 薪资」格式字符串，**职位名 = "_" 前部分**（`PHP开发工程师 _ 上海 8-12K` → `PHP开发工程师`）。真机解析出 4 个职位。**DOM 模型（实证修正）**：下拉关闭时视口仅 1 个职位格式节点（= 职位框，显示当前职位）；**打开时职位框 trigger 仍带 bounds 显示当前职位**，另有 N 个下拉项在下方（当前职位在下拉项里也高亮出现，与框同名）→ 共 N+1 节点（真机 5=1框+4项）。故 `selectJob` 按节点 `nodeIndex` 排除职位框、只在下拉项里精确匹配，否则切到当前职位会「框+项」命中 2 个（曾因此 fail-loud）。
- **关键时机（踩坑，曾误判为"DOMSnapshot 盲区"）**：点击职位框后下拉**异步渲染**，必须等待（推荐牛人 ~2500ms）再 `captureDomSnapshot`，职位项才有 layout bounds（点击坐标）。snapshot 太早（1500ms）→ 项 bounds 未渲染 → 误判为"DOMSnapshot 抓不到"。对照：筛选面板（`FilterSetter.ensurePanelOpen`）点击后 sleep 1200ms 足够；职位下拉需 2500ms——**不同控件渲染速度不同，展开类控件点击后必须等渲染完再 snapshot**。
- **待开放徽章（pending）**：未发布职位项右侧有「待」文本节点（同 y、x+≈120-136px；真机 `待@(1024,206)` 在 `Web前端工程师@(888,206)` 右侧，DOMSnapshot 可抓，非 CSS 图标）。`list-jobs` 据此给每个职位标 `pending`（真机 4 职位仅当前 PHP 开放，其余 3 个待开放）。`select-job` 点击**前**拒绝 pending 职位——切到未发布职位会致页面异常（筛选/职位框消失），前置拒绝比「切过去再校验失败」更友好。
- **切换校验（iframe 重载轮询）**：点击职位项后推荐列表 iframe（doc2）重新加载新职位的牛人，职位框/筛选按钮会**暂时从 snapshot 消失**（重载中）。固定延时校验会误判「职位框未知」；`selectJob` 改用**轮询**校验（最多 `ceil(8000/800)=10` 次 snapshot，首次立即查、之后每 800ms 一次，等职位框重现且文本=目标再判定成功，超时 fail-loud）。切自身（iframe 不重载）首次立即通过。
- **list-jobs / select-job 设计**：用户传的 job_name 可能不精确（如「PHP」想切「PHP开发工程师」），匹配判断放调用方 AI：① `list-jobs`（只读）打开下拉→等待→解析返回职位列表（职位名/城市/薪资/点击坐标/`pending` 待开放标记），AI 据此选精确职位名并避开待开放职位；② `select-job`（写动作）精确名匹配（按 nodeIndex 排除职位框）→ pending 前置拒绝 → Win32 点击 → 轮询校验。AI 匹配不到时自然回复用户「职位在 BOSS 中不存在」+ 列出可用职位。
- **坐标缓存可行性（记录，当前未实现）**：动态坐标并非都禁缓存——**可缓存的判断标准**：① 控件为固定布局（sticky/fixed，不随列表滚动而移动）；② 运行环境窗口几何不变（真实场景由系统自动操作，无人为缩放/拖动窗口）。两者都满足则坐标稳定、可缓存。**职位框/筛选栏属可缓存**：固定在推荐牛人页顶部，下方牛人列表滚动不影响其位置；系统自动操作窗口不变，坐标恒定。**不可缓存的反例**：随滚动/列表渲染变化的坐标（牛人卡片、滚动后才露出的元素）。**失效保护策略**（引入缓存时必备）：给缓存设 TTL；或点击缓存坐标后校验未达预期（如点职位框后下拉未展开/落点错位）则丢弃缓存、回退动态识别。CLI 内部不做模糊匹配（精确相等，判断交给 AI）。当前实现仍用动态定位 + iframe 重载轮询校验（无需维护缓存失效即稳健）；此条作为后续优化可行性记录，每次 list-jobs 仍重新打开下拉解析。

#### 本城期望筛选（2026-12-15）

在推荐牛人页成功切换职位后，以及沿用当前职位开始筛选或批量读简历前，确保「仅推荐期望城市为本城市的牛人」已勾选。以当前职位所在的城市为准，保留已有区县、商圈和其他条件。只读查询职位或筛选选项不改变城市。

- 从当前可见职位栏定位城市入口，限定该入口所属面板及底部完整文案对应的复选框。区县或商圈中的「不限」也可能已选，不能拿第一个选中的复选框作依据。
- 已选且收起时直接继续。未选时打开面板重新读取，确认未选才点击一次，读回选中后仅提交该面板的「确认」。已展开时直接读取，已选不再点复选框。提交后复核职位、收起状态和选择结果。控件不唯一、状态冲突或目标变化时停止本次筛选，不猜测点击。
- 续筛和已建立候选人范围的恢复只能核对原状态，不能重新提交城市条件刷新列表。操作沿用当前绑定标签、DOMSnapshot 和 Win32 输入，不增加对外参数或额外调度。

### 10.7.1 推荐列表续筛的 CSS 输入桥接（2026-10-11）

`boss_resume_next` 的列表滚动继续使用既有 CDP 通道。当前设备上的 Snapshot bounds/PNG 为2504×1474，而同快照根 HTML clientRect 为1252×737；Input.dispatchMouseEvent 的坐标与滚轮步长为主 frame viewport CSS px。直接把 bounds 中心(1252,737)传给 Input 落在 CSS 视口右下边界，列表不推进；按同节点实测比例换算到(626,368.5)、deltaY=368.5 后，单次滚轮使推荐文档偏移0→737。比例来自 fresh 几何，不来自 Windows DPI。[CDP Input 协议](https://raw.githubusercontent.com/ChromeDevTools/devtools-protocol/master/pdl/domains/Input.pdl)

局部方案：只让续筛 Reader 的快照开启既有 `DOMSnapshot.captureSnapshot(includeDOMRects=true)`；测量主文档唯一根 HTML 同节点 bounds/clientRects，要求有效正尺寸、与当前视口一致、原点与主文档偏移为0且两轴比例一致。缺失或冲突立即拒绝滚动；每次确认重试重新采集、重算。其余快照默认不采 DOMRects，Win32 点击/详情滚轮及其他 CDP 输入不改；不新增方法、权限或共享 wire。两次延迟签名无变化仍为 `no_progress`，不宣称列表到底；30屏、取消与1000历史保护保留。实批滚动验收必须读到首屏以外的新候选人，不能仅统计 wheel 次数。开发完成记录（2026-10-11；原开发计划已清理，Git 历史可查）：✅ 开发完成。原始几何口径修复与边界回归 3 项在旧代码全部失败、修复后相关 55 项通过；独立测试 436 项与 85 组额外边界通过，CR 无阻断；Runtime 调度真机续筛首批 3 人加两次续读各 3 人、共 9 人无重复。同批完成 Win32 DPI 坐标桥接修复（439 项全量通过，CR 两项 P1 闭环）与共用 MCP stdio 有限接收预算（core 33、Runtime/Host 79 项通过，CR 无阻断）。

### 10.7.2 嵌套详情 iframe 的祖先滚动偏移（2026-10-11）

续筛滚动修复后发现共享 `accumulateOwnerOffset` 仅累加父owner的文档绝对bounds，漏扣owner所在文档的滚动。真机推荐doc2 scrollY=2948、owner=(336,80)，嵌套详情doc3自身scrollY=0、CANVAS=(0,0,1468,1394)，旧累计offset=(336,3028)，导致可见画布误判为不在视口；父滚动737时旧裁剪起点817，还会产出裁短的有效PNG。当前批次图片不能作为完整简历验收，`bottomReached` 也不证明裁剪区域正确。

修正公式：祖先offset逐层累加 `owner.bounds[0,1] − ownerDocument.scrollOffsetX/Y`；调用方再加leaf节点bounds并减leaf自己的滚动一次。祖先与leaf分别扣减、不重复；无祖先的主文档offset仍(0,0)。owner唯一性、祖先循环、缺可见layout检查保留，通道与阈值不变。回归覆盖多层双轴/小数/dense/sparse以及父偏移0/737/2948下同一完整画布区域，再独立测试及CR。开发完成记录（2026-10-11）：独立全量 452/452、额外 25 组及 CR 通过；37 个完整画布样本与长图抽查通过。

### 10.9 沟通会话消息读取与未读清单（真机实验，2026-08-27，开发待做）

> 历史 §10.8（简历读取章节）已随早期重构移除，源码注释中「§10.8」旧引用一律失效。

实验背景：已有 send-to/send-current 发消息能力，缺「读对方回了什么」。真机实验（沟通页
/web/chat/index，杨鸿杰会话，只读探针 .tmp/chat-read-*.mjs）结论：

- **消息全部在主文档 doc[0]**（非 iframe；doc1=隐藏 srcdoc、doc2=推荐 iframe（坑17 来源）、
  doc3~5=搜索 iframe 系）。一次 captureSnapshot 即可读全，**无需任何输入/滚动**。
- **DOM 模型**（class 为实测稳定语义名，非混淆 hash）：`.chat-conversation > .conversation-main >
  .conversation-message > .chat-message-list > .message-item`（消息组：时间行+气泡行）；
  气泡行 `.item-myself`（我方）/`.item-friend`（对方）/`.item-system`（职位卡片）；
  正文 `SPAN.text-content > #text` **整串连续**（非输入框那种逐字碎片）；时间戳是
  `.message-item` 直接子行（全宽高~20 文本，格式 `" 10:56"` 带前导空格）；「已读」是
  `.item-myself` 行内 `I.status.status-read` 结构子节点。
- **发送方区分首选结构信号**：#text 向上爬 ≤4 层祖先 class 含 item-myself/item-friend。
  几何交叉校验：面板 bounds 中线（真机 888）我方 cx≥846 右侧、对方 cx≤722 左侧；
  **LIST_MAX_X=850 在聊天面板失效**（面板起点 x=548），勿沿用。
- **多副本坑**：同一消息文本同时存在于左列表预览（x≈264，含「[送达]」前缀）与聊天气泡；
  同名候选人还可能出现在 doc2 推荐 iframe。必须限定 doc[0] + `.conversation-message` 子树。
- **未读清单**：左列表 `SPAN.badge-count > #text` 纯数字（x≈243 固定列），**含视口外全量可读**
  （实测 37 徽章，26 个在视口外；列表容器高 8580 未虚拟化）；当前按§10.6.1，徽章必须属于
  `user-list`下真实`geek-item`，姓名来自`geek-name`，避免广告徽章及置顶标签污染。左导航「沟通」
  总徽章（如 214）须 exact 匹配（includes 会命中几十个 SVG path 数据）。
- **头部识别带** `.base-info-single-container`：姓名/年龄经验/在线简历/附件简历 tab/经历/
  沟通职位/期望全可读。
- Chrome 151 的 DOMSnapshot attributes 为 dense 嵌套数组（attributes[nodeIdx]=[nameIdx,valIdx,...]），
  indexedValues 兼容。

**推荐实现**（boss_read_chat operation + CLI read-chat + MCP tool）：
- 输入 `{ contact?: string }`：缺省读当前会话；给姓名只在 `.user-list` 子树匹配会话项，
  未命中 fail-loud 返回可用姓名列表，**不自动点击切换**（切换属写操作走既有点击链路）。
- 返回 `{ contact, messages: [{sender:'me'|'them'|'system', text, ts?, read?}], unread:
  [{name, count, time?, lastPreview?}], totalUnreadBadge? }`。
- fail-loud：错误URL返回WRONG_PAGE；未选会话或姓名未命中返回UI_CHANGED。文本节点不在 .text-content
  内（结构漂移）。**每会话切换后 nodeIndex 全变，必须 fresh snapshot，禁缓存**。

**待后续真机验证**：长会话历史是否虚拟化裁剪（需滚动加载）；「对方未读」status-unread
变体；图片/附件消息气泡形态（列表预览已见 `_简历.pdf` 文件名节点）；dpr≠1 坐标折算。

### 10.9.1 招呼回复核验与联系方式申请（2026-12-15）

见[招呼跟进设计](resume-job-matching-design.md#53-boss-招呼后回复与联系方式交换)。在现有 ChatOpenExecutor 搜索和头部校验基础上，核对同一会话消息方向、顺序和交换区按钮。按本次快照重新定位，已点击但没有发送证明时报告不确定。按钮禁用不能推断对方未回复。只读结构见[开发计划](../../plans/desktop-automation/plan-boss-greeting-followup.md)。

微信真机观察（2026-12-15）：交换区上方存在绘制顺序较高但 `pointer-events: none` 的全屏层，不能仅按绘制顺序判定遮挡。点击“换微信”后，同一 `.operate-icon-item` 内的 `.exchange-tooltip` 显示“确定与对方交换微信吗？”，主按钮为 `.btn-box .boss-btn-primary` 的“确定”。浮层可出现在所属项的矩形之外，需按 DOM 归属核验。确认后，当前对话出现系统消息“请求交换微信已发送”。

电话真机观察（2026-12-22）：点击“换电话”后，同一 `.operate-icon-item` 内的 `.exchange-tooltip` 显示“确定与对方交换手机吗？”，文案嵌在 `.text` 下的 `span.phone-tip`（识别取子树文本，层级不影响），主按钮同为 `.btn-box .boss-btn-primary` 的“确定”，次按钮为 `.boss-btn-outline` 的“取消”。电话文案与微信只差渠道名，2026-12-15 版本按“电话/手机号/手机号码”匹配，真机上不认这个浮层、不点确定；已改为同时接受“手机”。同组还常驻一个 `display:none` 的“求简历”确认浮层（“确定向牛人索取简历吗？”，按钮同样是取消和确定），按无布局不可见排除。

回执与题干识别（2026-12-24 真机更新）：电话申请成功的系统提示是“请求交换联系方式已发送”，微信是“请求交换微信已发送”，两条都在会话消息区的 `item-system` 行；电话文案不在原逐字白名单里，曾被误报为“结果未知”并打断后续流程。逐字全等随页面文案变化易失效，识别改为以结构为准、关键词为辅：点击“换微信/换电话”前先记录当前会话系统提示条数作为基线 → 点“确定”后以基线之后新增的系统提示为页面已给出结果的依据 → 按关键词分类。已发出词为“已发送、已提交、已申请、已发起、已交换、成功”（另含“已向对方发起、已向对方发送”两个 2026-12-15 白名单既有句式），未发出词为“失败、频繁、稍后再试、稍后重试、上限、限制、无法、不支持、未成功”；未发出词优先判定，“未成功”这类含“成功”子串的否定说法不会落到已发出词上。新增提示含已发出词且不含未发出词，并提到本渠道（电话看“手机/电话/联系方式”，微信看“微信”，且提示与交换相关即含“交换”或“申请”）→ 成功；新增提示都含未发出词 → 本次未发出（报告 not_sent，不重试）；其余继续轮询，仍认不出按结果未知处理，认不出的提示文字只写进插件本机日志、不回传服务端。会话已有该渠道回执时不再重复申请。确认浮层题干同步改为关键词匹配：电话题干含“手机/电话/联系方式”之一、微信含“微信”，且都含“交换”；浮层归属本渠道按钮所在项、唯一、“确定”主按钮等结构校验全部保留，隐藏的“求简历”浮层仍不能被认成交换浮层。

### 10.9.2 主动招呼轮询

[批量轮询](resume-job-matching-design.md#54-boss-主动招呼批量轮询)按服务端主动招呼名单确认候选人，读取真实会话行的未读徽章后再打开会话。角标依据不扩展到无主动招呼记录的联系人。批量工具使用同一账号、会话身份和按钮可用性检查，逐人逐渠道报告，不能回放已执行的外部写入。

### 10.10 沟通会话切换（open-chat，2026-08-27）

CLI `open-chat <姓名>` / MCP `boss_open_chat`（contact 必填）：切换到指定联系人的会话，**搜索优先、会话列表点击兜底**（用户定调：搜索必须稳定）。readonly（无业务写效应，借鼠标）。

- **already**：头部（`.base-info-single-container`，与 read-chat 共享 `headerContactOf`）已是目标 → 零点击返回。
- **search**：ChatSearchExecutor.openContact（§10.6 链路）；成功后**身份校验**（fresh snapshot 头部 === 目标，CR 修复：openContact 只证明"进入了某个对话"，错卡会开别人会话）——不符则带原因进兜底。
- **list 兜底**：先 Escape+400ms 清残留搜索浮层（否则列表被遮挡，Win32 点击会点浮层）；doc[0] `.user-list`内匹配唯一真实`geek-item`的`geek-name` → 页面视口或列表裁剪范围外先滚动（容器 bounds 中心，方向按目标 y，≤15 轮每轮重定位）→ Win32 点击该行中心→ 轮询 500ms×8 头部校验。
- fail-loud：不存在（附可用联系人名单）/同名多命中列坐标/两路都失败汇总/头部 4s 未切换。
- **已知注意**：clearInput 作用于"当前聚焦元素"，聚焦竞态且焦点恰在聊天输入框时 ctrl+a+Delete 会清未发送草稿（readonly 工具的 UI 副作用，真机未观察到，标注待验）。

### 10.11 解除物理输入对 legacy widget 的依赖（2026-10-31）

**2026-12-14 详情操作列尺寸校验**。实机根 HTML 的设备尺寸为 2826×2536，CSS 尺寸为 1413×1268。正常的 285×108 CSS 像素操作列在快照中为 570×216，原先直接与 500×600 比较时，打开详情会被误判为未就绪。沿用推荐列表根 HTML 同节点设备尺寸与 CSS 尺寸的比例校验，仅在比例可靠时将操作列尺寸换算后比较。缺失或不一致时保留原守卫。祖先结构、唯一操作列、按钮归属和经历概览检查不变，点击、截图仍用原设备坐标。详见[计划](../../plans/plan-boss-resume-read-speedup.md)。

**2026-12-12 输入准备增量**（[计划](../../plans/plan-boss-resume-read-speedup.md)）。推荐卡片只使用原姓名文本的可见区域。姓名容器明确裁切文字时，按裁切轴取交集，完全不可见不点击，保留候选人身份、按钮、视口及固定栏校验。无裁切时维持原坐标。

在绑定模式下，仅当目标主窗本身已经位于前台且未最小化时，跳过重复抬窗和对应的 400ms 等待。仍核对前台、视口和目标命中。点击准备时光标已在目标物理像素则不重复移动，保留悬停稳定时间与按下前核验。移动途中收到取消信号即停止后续移位，按下前失焦或光标离开时拒绝输入。保留常规移动方式、按下和释放时序，以及已开始输入后的未知结果语义。

关联[10-30事故复盘第16节](../../incidents/boss-agent2-widget-stuck-hidden-20261030.md#16-客户回收元数据同一目标整窗原生点击可用2026-10-31)。开发完成记录（原开发计划已清理，Git 历史可查）：✅ 开发完成（2026-10-31～11-02）。独立 native 54 项、BOSS 相关 153 项及 10 个反例通过，隔离冷启动/缩放/拖动真验，CR 三项 P2 关闭；全量旧失败与挂起为基线既有。11-02 本机真实 BOSS 导航、筛选、读简历与原生键入通过，标准会话搜索当时仍定位失败（后由 §10.6.1 修正），持续隐藏触发未复现。

**前提核验**：原日志 goto 的 L7933–7965、filter_options 的 L8321–8358/L8568–8605 均在 DOMSnapshot 读取、按钮定位及页面坐标参数校验成功后进入 native click，才因 widget hidden 在 discover 阶段拒绝；wheel 同样在取得详情区域后被拒。历史未保存 x/y 与快照响应，不能追认旧屏幕换算正确。首次 send-to 搜索入口42候选歧义不属于本修复。

**唯一输入路径**：DOMSnapshot 定位对象与页面坐标 → Windows UI Automation 获取已绑定 Chrome 主窗的唯一顶层 Document 内容区物理 RECT → 页面坐标按传入视口比例映射到内容 RECT → 校验实际落点 → 现有 SetCursorPos/mouse_event/SendInput。UIA 只读内容区几何，不读取候选文本、不执行网页脚本、不引入新恢复器或 CDP 输入兜底。禁止用主窗底边或固定工具栏高度猜内容原点，禁止继续读取隐藏 widget 矩形。

**内容区定位**：共享 native 包通过现有 koffi 调用 Windows UIA COM；从指定主窗的 ControlView 遍历，遇 Document 后停止深入，排除内嵌 iframe；可见顶层 Document 必须唯一、正尺寸且位于主窗内，多候选不选最大者碰运气。UIA 的 RECT 为物理屏幕坐标，不再额外乘显示 DPI。每次输入重新获取，返回的 COM 引用与初始化计数在 finally 释放，不缓存跨调用 HWND 或内容矩形。

**保留的有效检查**：原绑定 target 激活、唯一调试浏览器/主窗、物理 DPI 上下文、页面点/视口合法且在内容边界内、前台为原主窗、WindowFromPoint 的根窗为原主窗（不接受同 PID 的另一窗或 owned popup）、光标回读、输入前及拖动/滚轮过程中的内容和窗口几何稳定。生产session用Page.getLayoutMetrics在快照前后确认同一CSS视口，输入开始前及鼠标移动/悬停后再次核验，拒绝旧布局坐标；拖动按下后只做原生几何/光标/前台/取消检查，不持左键等待CDP。键入保留原子聚焦、GetGUIThreadInfo焦点及逐字前台检查；取消、LEFTUP finally 和输入已开始后的 UNKNOWN 语义保持。不根据辅助类名是否存在/可见拒绝，也不等待它重建。已存在的落点遮挡抬窗一次保留，本轮不叠加恢复层。

**验收条件**：独立测试 Chrome 中包含长页和 iframe，主动隐藏测试 legacy HWND 后，实际点击、中文/emoji键入、滚轮及拖动仍能完成并核验结果；不同页面坐标/显示比例正确换算；另窗/同浏览器弹窗遮挡、移动或缩放导致观察失效、光标被改动时拒绝，投递后的异常准确 UNKNOWN。不得用 mock 的成功返回替代真实输入证明。BOSS 真机业务与事故底层触发尚未复现，不将隔离验证写成客户现场已修复。

**已有预验证**：独立 Chrome app 长页含 iframe 的顶层 Document 为 `[18,41,1267,1374]`；手动API隐藏该测试 Chrome legacy HWND 后，UIA 仍返回相同矩形，探查约34ms。只操作测试profile，已清理；原始摘要 `.tmp/boss-widget-incident-review-20261031/uia-hidden-probe.json`。该实验仅证明几何读取不依赖其可见性，不是完整输入验收。

**完成验证**：最终正式回归在首次UIA之前即隐藏辅助HWND，fresh枚举确认输入前后所有当前legacy HWND仍隐藏，而菜单/筛选点击、中文emoji键入与真实滚轮完成；独立deviceScale1.5及实际浏览器zoom后同样成功，另核验真实拖动收到按键态pointermove。新增代码未回退CDP输入，未等待/恢复widget。源代码清理异常、负坐标及拖动持键边界经独立审查修正并回归，详见计划W3。

**11-02真实业务补证**：标准操作完成往返切页、筛选面板探查、3条件提交以及1份简历的4段滚动拼接并确认到底；键入组件单项在真实搜索框中通过。标准open-chat仍因跨document入口候选歧义失败，未到键入；临时主文档限定探针不作为产品修复，也不把输入组件通过外推为完整发消息链可用。原职位/筛选已恢复，详见计划W4和[真机摘要](../../incidents/evidence/boss-widget-stuck-hidden-20261030/real-boss-regression-20261102.json)。

## 11. 状态机与恢复

```text
IDLE
  → WAITING_MANUAL_LOGIN
  → CONNECTING_CDP
  → READING_LIST
  → OPENING_DETAIL
  → CAPTURING_DETAIL
  → OCR_AND_NORMALIZE
  → SCREENING
  → WAITING_REVIEW | EXECUTING_ACTION
  → CLOSING_DETAIL
  → CHECKPOINT
  → READING_LIST
```

任意阶段出现以下情况立即进入 `PAUSED`：URL异常、详情刷新、DOMSnapshot无法唯一解析、截图拼接失败、CDP方法被拒绝、动作结果未知、Chrome断开。

恢复时重新读取列表并用候选人指纹对齐，不复用旧坐标，不重发 `UNKNOWN` 动作。

## 12. 本地数据与审计

### 12.1 核心表

| 表 | 主要字段 |
|---|---|
| `jobs` | 岗位配置、知识版本、规则版本 |
| `sessions` | Chrome profile、CDP端口哈希、开始/结束、状态 |
| `candidates` | 本地指纹、列表摘要、首次/最近发现时间 |
| `resume_views` | 岗位、候选人、查看时间、摘要来源、完整度、ViewedResumeSummary JSON |
| `captures` | 分片、长图、OCR、Markdown、完整性状态 |
| `evaluations` | 三态结论、原因、证据、模型、Prompt版本 |
| `actions` | 动作、原因、状态、前后截图、错误 |
| `cdp_audit` | method、耗时、状态、脱敏参数摘要 |

### 12.2 隐私处理

- SQLite 使用应用级字段加密，主密钥由 Windows DPAPI 保护。
- 截图和 Markdown 放在本地加密附件目录，默认保留 30 天，可配置立即清理。
- 不保存 Cookie、账号密码、验证码、securityId、完整 CDP 响应正文。
- 日志显示姓名时支持遮罩；导出需用户主动操作。

## 13. 项目结构

```text
clients/boss-resume-assistant/
  src/cli/                     # CLI 入口（唯一产品形态）
    index.ts                   # 子命令分发：run / review / export / audit
    commands/                  # 各子命令实现
    cliRuntime.ts              # 运行时装配（数据目录、attach、状态机接线）
    jobConfig.ts               # 岗位 YAML 配置
  src/main/
    chrome/ChromeAttacher.ts   # 调试端点探测（attach-only，绝不 spawn/kill Chrome）
    cdp/CdpSocket.ts
    cdp/CdpGateway.ts
    cdp/methodPolicy.ts
    input/WinMouseClicker.ts   # Win32 真实鼠标通道（Phase 10 待实现）
    workflow/ScreeningSession.ts
    workflow/candidateEnumerator.ts
    boss/                      # ListSnapshotParser / DetailCapture / ButtonLocator 等
    image/LongScreenshotStitcher.ts
    ocr/                       # OcrProvider / TesseractJsProvider
    normalize/ResumeNormalizer.ts
    screening/                 # ScreeningEngine / DeepSeekLlmProvider
    actions/                   # ActionPlanner / PageActionExecutor / ActionStore
    storage/
  db/                          # SQLite client / schema / migrations
  scripts/                     # 诊断与 Win32 点击落地脚本（win-click.ps1 等）
  tests/                       # node:test 单测 + manual-e2e 真机步骤
```

## 14. 测试策略

### 14.1 自动化测试

- CDP mock server：请求关联、超时、断线、session 路由。
- 方法策略：允许列表逐项通过；所有 `Runtime.*` 和未知方法必须失败。
- 依赖扫描：禁止 Playwright、Puppeteer、Selenium。
- DOMSnapshot fixtures：列表改版、缺字段、重复姓名、懒加载、卡片重排。
- 图像 fixtures：滚动重叠、固定栏、不同缩放、断层、到底检测。
- OCR/Normalizer：字段来源优先级和冲突复核。
- 状态机：崩溃恢复、UNKNOWN不重试、指纹去重。

### 14.2 真机门禁

真机测试必须人工登录并使用测试岗位：

1. 只读连接保持 10 分钟无刷新。
2. 原生 Input 打开详情 20 次，成功率达到 95%，无列表误刷新。
3. 10 份不同长度简历均能从顶部滚动到底部并生成无断层长图。
4. Escape 关闭详情 20 次无误操作。
5. 方法审计中 `Runtime.*` 为 0。
6. 真实写操作只做经用户确认的最小样本，验证幂等和结果确认。

## 15. 验收标准

- 用户可以手动登录并明确控制开始、暂停和停止。
- 详情阶段连续处理 10 份简历不出现因 CDP 初始化导致的刷新。
- 每次成功打开详情都有一条已提交的 `resume_views` 记录；至少包含候选人指纹、岗位、查看时间和结构化摘要。
- 每份进入自动筛选的简历都有长图、OCR/Markdown、三态结论、原因和证据。
- 合格/不合格动作具有可确认结果；未知结果不重试。
- 本地日志可以按岗位、查看日期、候选人、摘要来源、结论和动作查询并导出。
- 代码依赖和 CDP 审计均证明不存在 Playwright/Puppeteer/Selenium 和 `Runtime.*`。

## 16. 关键决策

1. 稳定性优先：宁可使用截图/OCR，也不进入 Runtime 获取更方便的 DOM。
2. 原生 CDP 不是反检测伪装，而是避免已实验确认的 Runtime 刷新触发条件。
3. 结构化摘要统一来自本地 OCR；DOMSnapshot 只做定位、结构辅助和字段交叉校验。
4. 真机 Phase 0 是开发门禁；原生点击和写动作未通过前，不建设大规模业务功能。
5. 任何无法确认页面对象、截图完整性或动作结果的情况都 fail-loud 并暂停。
6. **CLI 优先于桌面 GUI（2026-08-04 产品决策）**：BOSS 操作场景有限、用户输入极简（扫码登录确认、UNCERTAIN 复核、启停），Electron + Vue + IPC 三层壳性价比低。产品形态改为 CLI 入口复用全部主进程模块（CDP/OCR/筛选/动作/状态机均 UI 无关）：
   - 登录门禁：CLI 启动可见 Chrome → 用户扫码 → 终端回车确认 → 才连 CDP（与原设计 §5.1/§11 一致，仅交互载体从按钮换成回车）
   - 岗位配置：YAML/JSON 配置文件，不再依赖 GUI 表单
   - 运行进度：终端实时输出（状态机事件 → 控制台行）
   - 复核队列：生成静态 HTML 复核报告（长图 + 摘要 + 证据 + 结论），改判在 CLI 按编号操作
   - 审计/导出：复用现有 CSV/JSON 导出
   - Electron GUI 工程已随路线收敛**整体删除**（2026-08-05，renderer/main 壳/IPC/preload/打包链路及对应测试），CLI 为唯一产品形态
   - better-sqlite3 升级 v13（N-API 预编译），开发与测试统一使用 node 22
7. **浏览器接入方式：attach 用户日常 Chrome，禁止 spawn 全新 profile（2026-08-04 封号事故后的修正决策）**：原设计 §5.1 ChromeLauncher「独立临时 profile + 程序启动 Chrome」在高风控的招聘者账号场景下致命——全新设备环境（无 Cookie/历史/指纹）+ 调试端口扫码登录，BOSS 风控在登录环节即封号（CDP 连接尚未建立，与自动化操作无关）。修正为：**用户自己用日常 Chrome（正常 profile、已有登录态）加 `--remote-debugging-port=9222` 手动启动，程序仅 attach**（Phase 0/2 已验证此路径安全）；程序任何路径不得 spawn/kill 用户 Chrome、不得删除任何 profile。spawn 模式的 ChromeLauncher 已随路线收敛删除（2026-08-05）。
8. **双通道点击：CDP 合成事件 + Win32 真实鼠标（2026-08-05 真机实证）**：BOSS 页面隐藏 iframe 运行 `parent.__xbc` 反作弊 SDK，对 CDP `Input.dispatchMouseEvent` 合成事件做**选择性拦截**——浏览类操作放行、筛选类交互拦截；OS 级真实输入无法区分，全通。

   | 操作 | CDP 合成点击 | Win32 真实鼠标 |
   |------|------------|---------------|
   | 候选人卡片（开详情）、Escape、滚动 | ✅ | ✅ |
   | 筛选按钮、最新 tab、上海/职位下拉、面板选项 | ❌ 被风控选择性拦截 | ✅ |

   2026-08-05 demo 实证：筛选面板「5-10年 / 本科 / 硕士 / 博士 / 10-20K → 确定」全流程经 DOMSnapshot 定位 + Win32 点击一次通过，列表正确刷新（筛选·5 生效）。写动作通道归属待 Phase 7 真机验证。执行规范见 §10.3。

9. **点击/输入第一优先 Win32（2026-08-26 用户定调，防爬优先）**：在决策 8 双通道基础上收紧——**所有点击与键盘输入默认走 Win32 真实事件**（`WinMouseClicker.click` / `clickAndType`），CDP `Input.*` 仅限纯浏览类（卡片/Escape/滚动，真机实证放行）。键盘输入用 ps1 内 SendInput `KEYEVENTF_UNICODE` 逐字真实键入（keybd_event 装不下中文），与点击聚焦**同进程原子执行**（防间隙抢焦点）。2026-08-24 曾把聊天链路点击改 CDP 优先（误判 Win32 DPI 偏差，实为窗口被移动致输入框不可见，§17 坑22），已回退并真机复验。

## 17. 附录：真机踩坑清单

2026-08-05 前后真机联调沉淀，全部已闭环。排查新问题时先对照此表。

| # | 坑 | 结论/解法 |
|---|----|----------|
| 1 | spawn 全新 profile 登录 → 封号 | attach 用户日常 Chrome（§16 决策 7） |
| 2 | Chrome 150 默认 profile 调试端口无效 | 目录联接 `C:\chrome-boss-profile` → 真实 User Data |
| 3 | 候选人误枚举（职位管理/上海等 UI 文本） | 结构信号：左列 x∈[80,700] + 姓名下方同列 `\d+岁` 年龄行 |
| 4 | 付费检测全员误判 | `直豆/首充` 命中左导航常驻文本；修复方向：区域限定 x≥400 + 弹层文案（解锁/购买/商品价格）子串匹配（Phase 10 实施） |
| 5 | mouseWheel -32602 | Chrome 150 要求 deltaX/deltaY 成对 |
| 6 | CDP 合成点击点不动筛选 | 风控 SDK 选择性拦截（§16 决策 8），筛选类控件走 Win32 |
| 7 | 150% DPI 缩放坐标系 | DOMSnapshot bounds = device px（与截图 PNG 同尺寸）；屏幕虚拟 px = device px ÷ 1.5；视口原点用 `GetWindowRect(Chrome_RenderWidgetHostHWND)` 实时取，窗口会变必须每次校准 |
| 8 | 幽灵按钮 | Claude 会话终端会把截图渲染出来，截图里的按钮影像会被误当真按钮（坐标/WindowFromPoint/截图全被带偏）。排查时先 WindowFromPoint 确认归属，别信肉眼截图位置 |
| 9 | 遮挡吃点击 | 会话终端/QQ 等窗口压住目标点时点击被吃掉。点击前 `WindowFromPoint` 必须是 `Chrome_RenderWidgetHostHWND`，否则先 SetWindowPos 抬 BOSS 窗口 |
| 10 | SendInput 多显示器映射错 | 绝对坐标需 `MOUSEEVENTF_VIRTUALDESK` 标志；统一用 `SetCursorPos + mouse_event`（虚拟坐标，无此坑） |
| 11 | PowerShell 中文乱码 | .ps1 必须 UTF-8 with BOM；中文参数勿经 bash 内联传递 |
| 12 | PS 脚本块→C# 委托静默失败 | 窗口枚举等逻辑全部写在 C# Add-Type 里，PowerShell 只做调用 |
| 13 | 用户鼠标干扰 | Win32 点击借用真实光标，点击期间（约 1s）用户手不能碰鼠标；CLI 流程中需明确提示 |
| 14 | Chrome 多 render widget | 一个窗口有多个 `Chrome_RenderWidgetHostHWND`（当前标签可见 + 后台标签隐藏实例），`FindRenderWidget` 必须优先取可见的，否则误判「标签页在后台」或取错窗口矩形 |
| 15 | 筛选面板行锚定两个变体 | ①标签与选项可能分行（选项换行，真机垂直差 57.5px）——行带按「最近其他行标签垂直距离的一半」推导，不用固定行高倍数；②弹层背后候选人卡片的重名文本（如「本科」cx=631）会落进行带——x 条件必须严格在行标签右缘右侧，放松到标签左缘会引入诱饵 |
| 16 | iframe 文档 bounds 是文档绝对坐标 | 推荐列表 iframe（doc2）滚动后按钮 bounds **不变**、`document.scrollOffsetY` 变（实测 0→1200→2400）。可见性/点击坐标必须 `owner偏移 + bounds - scrollOffset`，否则滚动后新露出的按钮永远被当视口外（表现为「不停往下滚但一个都不点」）。另：mouseWheel 实际滚动距离 ≈ deltaY 的 1.5 倍，滚动步长取 min(800, 视口半高) 防小窗口漏人 |
| 17 | 「沟通」页内嵌推荐 iframe 干扰页面判定 | 沟通页的 DOM 里仍挂着推荐 iframe 的全量节点（「筛选」「打招呼」文本都在 strings 里），按文本存在性做的页面前置校验会误通过。greet 前置校验需增强（待做，见开发计划 Phase 10） |
| 18 | 筛选选项是切换式控件，残留状态下 apply 变反选 | 上次运行留下的已选状态（如 筛选·5）下，再点同名选项是**取消**而非选中——同 spec 重复 apply 会把 5 项全点掉（2026-08-06 chat 演示实测翻车）。`FilterSetter.apply` 进面板后先点「清除」再选选项，替换语义保证幂等 |
| 19 | REPL 管道输入冲垮操作 | Node readline 在管道/快速输入下会把已缓冲的行**全部立即派发**（`rl.pause()` 挡不住），且 stdin EOF 立刻触发 `close`——若 close 直接退出，进行中的操作会被 `gw.close()` 半途中断（报「CDP socket is not connected」）。chat REPL 用「输入队列 + 串行处理 + close 置标志等队列排空」 |
| 20 | 筛选面板右列卡片诱饵恰好落进行带 | 弹层背后的卡片文本仍带布局 bounds，右列卡片（cx≈1444+）在行标签右缘之右，y 也可能恰好落进行带（2026-08-07：卡片「本科」cy=622.5 落进学历要求行带 ±34.75，报 2 命中）。纯几何无法排除，`locateRowOption` 与 `describePanel` 一样上「行标签 LCA = 面板容器」结构级消歧，容器外命中一律排除 |
| 21 | 筛选行选项过多折行，第二行落出行带 | 经验要求行 8+ 个选项折成两行时，第二行选项（5-10年 cy=770）超出按行距推导的行带（±34.75）报 0 命中（2026-08-07 真机）。紧行带 0 命中时放宽下界到「下一行标签上沿」（上沿仍收紧、容器/x 规则不变），仍要求唯一命中 |
| 22 | 误判 Win32 DPI 换算偏差，聊天链路点击被改 CDP | 2026-08-24 在另一台机器「点击执行但页面无响应」被归因为 Win32 DPI/缩放换算偏差，搜索入口/搜索框/结果卡片/激活点全改 CDP 点击——**实为用户移动了窗口、目标输入框不在可见范围**，换算本身无偏差（GetWindowRect 每次实时校准，比例换算覆盖任意 DPI）。教训：①排查「点了没反应」先确认目标在可见视口内且 WindowFromPoint 归属正确；②点击/输入第一优先 Win32（2026-08-26 用户定调），CDP 仅纯浏览类。已回退并真机复验 |
| 23 | 「为你推荐」区块插入致打招呼计数校验误报 | 2026-08-27 真机：定向点击高长磊实际成功（按钮翻转），但页面同时插入「为你推荐」区块新增 2 个打招呼按钮，总数 6→7 不降反升，旧「总数必须减少」校验误报 EXECUTION_UNKNOWN 中止（滚动懒加载同理）。修复（GreetExecutor）：定向模式彻底放弃计数，按目标验证——after 快照任一可见按钮仍配对出目标姓名才算失败；非定向放宽为「计数减少 \| 点击位置附近(|Δy|≤40,\|Δx|≤100)出现继续沟通」任一。附带坑修复：findButtonsByExactText 遍历同文案全部 strings 下标（原 findIndex 只取第一个会漏按钮）。真机复验：杨鸿杰+李嘉翔（含滚动找人+推荐区块共存）一次通过 |
