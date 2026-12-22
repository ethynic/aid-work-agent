# 协会官网优先资料补全设计

## 2026-12-04：联系电话手机优先、无手机用带区号座机

官网提取、文心秘书长检索、微信搜一搜 Judge 与批量编排此前每一层都用 `1[3-9]\d{9}` 把座机丢掉。本次改为手机优先、无手机用座机：

1. **统一号码工具**：`association_profile_extractor.py` 与 `wechat-souyisou-lib.ps1` 使用同一条座机正则，只接受带中国大陆区号的固话（`010`/`02x` 要求 8 位主机号，可带分机），标准化为 `区号-主机号[转分机]`；传真、400/800 热线、无区号号码不算。
2. **归属口径**：座机必须明确关联目标领导本人、其所在部门（秘书处/会员部/办公室）或包含该领导的联系人组，无归属的协会总机不填给领导。
3. **批量编排**：只有已有手机号才跳过第 4 步；采到座机时继续找手机，最终无手机按 官网 > 微信 > 文心 回填，回填不记 `not_found`。微信搜一搜不因座机早停，列表或详情命中座机只记备选。
4. **输出**：保持单列，内部 `*_mobile` 字段名不变，Excel 表头改为「联系电话」。
5. **脚本单源**：开发态改用 `clients/association-client-cli/scripts/`，`clients/wechat-souyisou-rpa/scripts/` 为字节一致副本，由静态测试校验。

验证结果、遗留项与微信搜一搜输入操作可靠性（Phase 2/3，已完成）见[计划文档](../plans/plan-association-contact-reliability.md)。

## 2026-08-24：官网领导页第一优先 + LLM 逐层导航搜索

秘书长的姓名以**官网为权威来源**（文心大部分正确但存在过期/换届/张冠李戴，
需要官网纠错——真机案例：中国艺术摄影学会秘书长王建琪（胡艳为代秘书长兼
办公室主任）、中国人口学会庄亚儿（文心给了查无此人的魏云鹏）、中国电力
发展促进会换届后张盛勇）。本轮三项改动：

1. **词表扩容**（准入门禁 + 权重两处同步）：补「学会」全套镜像（学会简介/
   关于学会/学会领导——人口学会/冶金教育学会等站点曾被「协会」前缀词表
   整体拦截）、领导泛化词（现任领导/理事长/负责人/理事会/秘书长…提到
   120 最高权重）、机构泛化词（办事机构/职能部门/内设机构/部门设置…）、
   裸词兜底（领导/秘书/理事/概况/简介/章程）。
2. **采集预算放宽**：`collect_official_profile` max_pages 4→8、导航尝试
   12→20（90s 总闸不变），深层领导页不再被预算挤掉。
3. **LLM 逐层导航搜索**（新模块 `official_site_leadership_search.py`）：
   1 万家协会对领导页有几百种叫法，词表列不完；当词表采集没拿到秘书长
   姓名时，把当前页导航栏列表交 LLM 挑「最可能通向领导/组织机构页」的
   链接，逐层点击（最多 4 层/8 次点击/60s），页面内容出现强领导标记
   （秘书长/秘书处/领导班子/驻会/理事长）即收录为领导页，再跑领导提取。
   会长/负责人/理事单独出现不算（会长单位误报），两个弱标记同时出现才算。
4. **领导提取提示词强化**：现任判定（换届/历任/名誉不取）、代秘书长规则
   （无正式秘书长时代秘书长算；同时存在时正式者填秘书长）、兼职秘书长
   正常提取、一人兼多职按实际职务填对应字段（胡艳场景：填办公室负责人）。

验收：`scripts/probe-leadership-search.py`——30 协会真机探针（文心要 URL →
跑生产同款 Step2 → 报告秘书长命中数/LLM 搜索触发数/找到的领导页），
报告增量写 `probe-output/leadership-report.json` 支持断点续跑。

## 2026-08-24 晚：30 协会真机验收（9 轮迭代）

29 家实测：秘书长命中 18/29（62%），从首轮 13 逐轮修复爬升。九轮迭代修掉的真机缺陷
（全部有单测锁定，126 全绿）：

1. 学会词表镜像/领导泛化词/裸词兜底 + 新闻噪声词零分（「相关负责人答记者问」新闻曾拿满权重）
2. 领导页误判链：理事长新闻标题 → 弱标记子串去重；页脚「秘书处」→ 降弱标记；
   首页新闻「秘书长」填满收录名额 → 停止条件与收录解耦 + 返回按强标记密度排序
3. 悬浮菜单站（Element UI/hash 路由/div 导航）：隐藏同域锚点纳入 + URL 直开 +
   导航选择器扩到 nav/menu 容器的叶子 div/span + 命中页继续下钻
4. 慢 SPA：加载占位文案检测轮询窗口 3s→9s
5. 提取层：LLM 输出 max_tokens 800→2000（截断致 STRICT_JSON_INVALID）；
   领导页按标题命中优先排序；主提取异常不再拖垮 Step2
6. 广告外链预过滤（焊接协会首页 40+「查看详情」曾挤爆 LLM 候选）

## 2026-08-24 深夜：人口学会最后一公里（5 个根因连环修复，19/29）

中国人口学会（cpaw.org.cn，秘书长庄亚儿在 现任领导 第 3 页）从 ❌ 到 ✅，连续 6 轮探针
逐根因修复。**这 5 个根因全部是通用缺陷，波及所有协会的 LLM 搜索链路**：

1. **思考链烧穿 max_tokens（最深根因）**：deepseek-v4-pro 带思考链，`_llm_pick_navigation`
   的 max_tokens=300 被思考烧光 → content 恒为空 → `via=deterministic` 兜底。回看历史
   报告发现**循环经济协会那次成功也是 deterministic 兜底命中的——LLM 逐层导航从未真正
   生效过**。修复：协会链路 5 处小 max_tokens 全部放大（nav-pick 300→4000 等，按生成量
   计费，上限只是保险丝）。
2. **换模型 + 关思考**：模型 deepseek-v4-pro → deepseek-v4-flash（.env，更便宜），且
   DeepSeekProvider 默认注入官方关思考参数 `thinking: {"type": "disabled"}`（v4-flash
   与 v4-pro 均实测生效）。注意 `chat_template_kwargs` 是 vLLM 本地部署用法，官方 API
   不识别（实测属软提示、不保证生效，曾在 v4-pro 上烧 2000 token 输出为空）。关思考后
   nav-pick 从 20~95s/3500 token → **0.6~1.6s/9 token**。搜索时限 120s→300s（思考
   关掉后裕量充足）。
3. **BFS 浏览器漂移失配**：`activate` 在「当前 DOM」按 text+href 匹配元素，但 BFS 出队
   的页与浏览器实际位置失配（同轮第 2 个候选/兄弟分支的点击已把浏览器带走），在错误的
   页上匹配不到侧栏目标 → 静默 None → 8 次点击预算全耗光。修复：跟踪 `browser_state`，
   activate 前失配则重开目标页 URL 回位（词表采集「重放官网入口」同款；direct_url 直开
   不需要回位）。
4. **flip_next 把「尚未变化」误判为「已稳定」**：点击下一页后只等 800ms 就进稳定轮询，
   慢 SPA 渲染延迟 2~3s，内容还没换就因指纹未变放弃翻页 → 第 3 页（庄亚儿）永远翻不到。
   修复：先等「内容开始变化」（4s 窗口）再等稳定，并补 el-loading-mask 遮罩等待；新增
   `leadership_flip_stop` 审计事件记录翻页终止原因。
5. **收录名额与排序挤掉真名单页**：强标记密度并列（都算 2）时按插入序取前 3，翻页尾部
   的名单页被挤掉。修复：排序改秘书长出现次数优先；`MAX_FOUND_PAGES` 3→5；搜索页
   全量交给提取器。

修复后全链路：文心给 URL → 词表采集 → LLM 选航（关于学会→现任领导）→ activate 回位
点击 → 翻页到第 3 页 → 秘书长=庄亚儿 ✅。221 测试全绿。剩余 10 家失败归因不变：4 家
URL/可达性源头问题；1 家官网无领导页（焊接）；5 家特殊结构待用户提供领导页位置后
针对性适配。

## 2026-08-25：剩余 10 家复验（新链路再转化 4 家，23/29）

用修复后的链路复验全部 10 家失败案例：**家纺（王易）、老年保健（王骋）、退役军人
（袁英敏）无需任何适配直接转命中**；焊接协会按用户指引（秘书长在 关于协会→发展历程）
连环修 4 个通用根因后转命中（李连胜）：

1. **发展历程类页面不在选航词表**：选航提示词与确定性词表都没有「历程/大事记/沿革」，
   LLM 在焊接协会「关于协会」子菜单永远挑 协会介绍/组织架构、跳过发展历程。修复：
   两处词表加词（确定性 80 分档），提示词说明此类页面常载换届记录。
2. **每节点只点前 2 候选**：发展历程排 LLM 候选第 3 位永远轮不到。修复：picks[:3] +
   点击预算 8→10（点回已访问页会被 fingerprint 快速跳过，浪费有限）。
3. **悬浮子菜单重载即收起**：焊接协会「关于协会」子菜单 hover 展开，BFS 回位重开
   首页后子菜单收起，activate 在可见元素里匹配不到目标静默失败。修复：activate 无
   可见匹配时逐个 hover 主导航项展开子菜单再找（`_hover_sweep_for`，模拟真人）。
4. **裸词排序被新闻刷词压过 + 换届页被提取规则误杀**：新闻标题「秘书长工作会议」×3
   把名单页（「秘书长为李连胜」×1）挤到榜尾；提取规则①「换届/历任不取」会把发展
   历程里最新一届的选举记录也拒掉。修复：排序改「秘书长-姓名绑定」计数优先
   （`秘书长[为：:]X`，新闻零绑定）；规则①澄清「发展历程最新一次选举记录=现任，
   更早年份才是前任」。

剩余 6 家：冶金教育学会（慢 SPA 菜单 8s+）、残疾人康复协会（全站同标题 SPA）待诊断
或用户提供位置；iamac/野生动物（站点超时）、针灸（死链等正确 URL）、青年科技（文心
无 URL）为可达性/源头问题。

### 2026-08-25（续）：冶金教育学会（用户指引：关于学会→学会领导，24/29）

用户指路后手动复现发现两个通用缺陷（修复后词表采集直接命中，LLM 搜索都没触发）：

1. **open() 在菜单渐进渲染时提前返回壳状态**：轮询条件是「内容非空 + 导航非空 +
   非占位文案」，csmedu 首轮就有 1378 字正文 + 1 个导航项即满足返回，而菜单
   1→8 个目标要 3s+ 才渲染完——nav_probe 拿到 targets=1 的壳，点击预算全浪费。
   修复：导航数量仍在增长时继续等，连续两轮一致才返回（快站仅多 250ms）；
   goto 超时恢复路径保持「可读即返回」原契约。
2. **绑定正则缺「职务行+姓名行」模式**：csmedu 学会领导页是
   `秘书长\n\n孙建林（兼）`（职务/姓名分行，兼秘书长），`秘书长[为：:]X`
   匹配不到 → 排序信号丢失。修复：绑定模式加换行变体
   （`秘书长\n姓名[（兼）]`），并有单测锁定（新闻裸词仍计 0）。

### 2026-08-25（续二）：残疾人康复协会（用户指引：协会概况→基本情况→理事会领导，25/25）

一行修复：**CSS 属性选择器大小写敏感**。该站侧栏容器 class 为「MenuList」
（Vue 驼峰命名），`[class*='menu']` 匹配不上 → 整个侧栏（含「理事会领导」）
从导航探测里消失，nav_probe 只见 1 个目标，点击预算无处可花。修复：
NAVIGATION_SELECTOR 的全部 class 匹配加 CSS `i` 标志（大小写不敏感，
`[class*='menu' i]`）。修复后词表采集直接命中（侧栏可见后词表路径
协会概况→基本情况→理事会领导 全在），秘书长=郭韶华。

**至此 25 家成功跑完采集的协会 25/25 全命中**；剩余 4 家均为环境/源头
问题（iamac、野生动物站点超时；针灸死链；青年科技文心无 URL），待拿到
正确 URL 后可复验。

### 2026-08-25（续三）：官网未拿到秘书长的服务端记录

`collect_official_profile` 跑完整链路（词表采集 + LLM 领导页搜索 + 提取）仍无
秘书长时，发审计事件 `official_secretary_miss`（stage=官网采集，detail 含
协会名 + 官网 URL）。客户端 `_audit_to_log` 透传 association/stage/kind/detail
给遥测，经既有 `POST /api/client/v1/logs` 落到服务端 `client_usage_logs` 表
（无需新端点/新表）；服务端批处理与 UI 的 audit 通道同样收到。按协会/域名
聚合的统计 SQL：

```sql
SELECT association_name,
       detail::jsonb->'audit_detail'->>'official_url' AS official_url,
       count(*) AS miss_count, max(created_at) AS last_miss
FROM client_usage_logs
WHERE stage = '官网采集'
  AND detail::jsonb->>'audit_kind' = 'official_secretary_miss'
GROUP BY 1, 2
ORDER BY miss_count DESC;
```

官网完全不可达（超时/死链抛异常）不在此事件内——走既有 ERROR 日志链路。

### 2026-08-25（续四）：客户端每协会余额守卫（防透支/防白跑）

**原缺口**：服务端只在每次 LLM 调用前查余额（≤0 拒绝 402），客户端把 402 的
NoCreditError 当单协会失败吞掉后继续跑下一个协会——后续协会白跑文心浏览器/
微信 RPA 等不计费步骤且无任何提醒；且最后一笔 LLM 可把余额扣成小额负数，
透支范围是整个批次。

**修复**：`AssociationBatchEnricher` 新增可选 `credit_guard`（每协会开始前
调用，抛异常即把当前协会标 `aborted`、批次熔断停止）。客户端注入余额查询
（`GET /api/client/v1/credits`）：余额 ≤0 抛 NoCreditError，进度/遥测明确提示
「充值后重新运行即可继续」，退出码 3；查询失败不阻断（fail-open，402 兜底），
透支上限压到一个协会的消耗内。批次熔断时未处理协会名单在错误提示中列明。

## 2026-08-12：文心秘书长手机号改为 LLM 判别归属

文心联网回答常含**多个**手机号（协会其他人/办公室条目），原「纯正则取第一个」
会张冠李戴。`wenxin_search_secretary_mobile` 改为两段式：正则只负责圈出候选
（1[3-9] 开头 11 位）→ LLM 结合原文上下文判别哪个号码**明确属于该秘书长本人**
（姓名与号码需同段/同条目/有职务绑定表述）→ 只在 LLM 明确绑定时返回，且返回值
必须属于候选集合（防模型幻觉编造号码）。LLM 判不出、判失败、判为非本人均返回
None，落回微信搜一搜兜底——宁缺毋错。

## 2026-08-12：采集联系人角色调整（会长 → 会员服务/办公室负责人）

采集目标联系人从「会长 + 秘书长」调整为「秘书长 + 会员服务相关部门负责人 +
办公室/综合办负责人」三个角色，会长彻底不采。聚焦能联系上的实操对接人。

- `PROFILE_FIELDS` 14 → 16：删除 `president_name`/`president_mobile`，新增
  `member_director_name`/`member_director_mobile`、`office_director_name`/
  `office_director_mobile`；办公室/综合办合并为一个角色字段。
- 文心问句（`QUERY_TMPL`）改查「现任秘书长、会员服务相关部门负责人、办公室或
  综合办负责人」姓名。
- 官网领导页兜底提取（`_extract_leadership`）与领导页筛选词同步换成三个新角色；
  主提取缺任一角色姓名即触发兜底。
- 编排器按 `CONTACT_ROLES` 循环：Step3 微信搜姓名、Step4 查手机号对三个角色走
  完整链路；仅秘书长保留文心手机号快速路径。
- Excel 人员列只保留三个新角色的姓名/手机，会长及其他职务（常务副秘书长、
  学术部主任等占位列）全部删除。
- `wechat_search_leader_name` 删除死参数 `known_president`（无人再传）。

## 2026-07-30：本地调查工作台

CLI 核心保持不变，新增独立本机 FastAPI UI 复用批处理与 provider，不通过 shell
调用 CLI。文字和 CSV/XLSX 均先由项目 LLM 做有原文证据约束的清单解析与语义去重，
经用户确认后串行执行。任务展示当前协会、步骤和总体进度，完成后下载 Excel。

官网 collector/provider 增加可选审计回调，记录打开 URL 及采集页面；微信既有 DPAPI
artifact 经当前用户解密后重新写入任务级 DPAPI 详细日志。普通元数据只含脱敏摘要，
页面正文、列表、详情与 OCR 仅通过环回接口按需解密。（原「本地调查工作台 UI」设计
与开发计划已随前身内部工具的过时文档一并删除，2026-10-09；该工作台由交付版
Electron 客户端取代，见 [协会信息收集客户端设计](association-client-design.md)。）

## 2026-08-03：微信会话故障熔断契约

批量补号把微信执行结果分成两类：普通业务终态 `not_found/inconclusive` 可继续；
`cleanup` 阶段失败、RPA 外层超时及前台状态丢失属于会话级致命错误，必须停止当前批次，
禁止复用可能已污染的微信窗口。PowerShell JSON 仅返回稳定错误码、阶段和结果状态；
stderr 不直接进入审计或 Excel，仅记录长度与 SHA-256。

### 2026-08-05：正式连续查询会话交接

> **已被 2026-12-05 Phase 2 取代（见下）**：Python provider 查询间的 Alt+Tab 交接已整体移除，
> 窗口激活与焦点确认收敛到 PowerShell 脚本自身；`WECHAT_HANDOFF_FAILED` 错误码已不存在。

正式批次中，同一 `ProjectAssociationProviders` 实例串行承载微信查询序号。仅当上一条 RPA 已实际
启动并返回 `ok=true/session_closed=true`，下一条启动前发送一次 Alt+Tab、等待 1000ms，再进入原有
PowerShell `collect` 启动逻辑；首条不发送。非零退出、超时、响应无效或清理不确定均不授予交接资格。
资格在发送前消费，交接失败按 `WECHAT_HANDOFF_FAILED:handoff` 会话级熔断，禁止补发或启动下一条。
单条内部逻辑不变。完整真机证据、风险边界和待执行验收见
[微信 RPA 连续查询会话交接记录](wechat-rpa-session-handoff.md)。

独立详情顶层窗口采用更窄的生产交接规则：仅在受原结果 HWND guard 保护的点击刚完成后，完整核验
当前前台插件身份并绑定详情 HWND；详情返回只允许本会话已见 HWND，且必须重新通过原结果页证据。
终态清理跟随最后一个已证明的会话 HWND。此前 9→10 成功是 `flow_probe` 证据，正式 `collect` 的
真机验收仍待执行。

若 LLM 已生成 `found` 的加密证据 artifact，清理失败不能撤销业务证据。Python provider
先通过受限 artifact 路径和 `extract-mobile.ps1` 重新验证手机号，再抛出携带
`recovered_mobile` 的致命异常。编排器先保存该手机号和来源，完成当前行，再熔断批次。
这不是忽略清理错误：当前行仍记录具体错误码和 `cleanup` 阶段，后续负责人及协会均不执行。

## 2026-08-03：字段级证据隔离与有限定位恢复

官网 16 字段仍分别执行原有来源、quote、格式和姓名—手机号绑定校验，但校验终态改为字段级：
无关计数、邮箱或地址字段不合格时仅清空该字段，已经验证的联系人及其他字段继续保留；
若所有候选字段均被拒绝，整体仍以 `FIELD_EVIDENCE_REJECTED` 失败。严格 JSON 无法解析和顶层
Schema 不合法分别使用 `STRICT_JSON_INVALID`、`PROFILE_SCHEMA_INVALID`，不会伪装成成功。

联系人姓名使用独立的官网领导页提取，即使主 16 字段提取失败也会运行；三个联系人角色之间同样按字段
隔离。网络搜索回退采用相同的逐字段拒绝方式，并继续禁止填写手机字段。

微信详情定位仅允许两种有限恢复：UIA 无候选时等待并重新枚举一次；点击前短暂失焦时只激活原受信
插件 HWND 一次并重新校验。点击后的未知页面状态、清理失败和外层超时不重试，继续执行批次熔断。

### 2026-08-03：搜一搜可见状态门禁

每次人员检索先从可信微信主窗口打开搜一搜，将首次打开视为可能复用旧标签的脏会话。清理前必须
同时验证插件 HWND 与微信主窗口 HWND 不同，并核对 `WeChatAppEx.exe` 进程路径、窗口类名和标题；
验证通过后只向该插件顶层 HWND 发送一次带超时的 `WM_CLOSE`。必须确认插件窗口已销毁或隐藏，
再恢复并复验可信微信主窗口（当前真机版本为 `Weixin.exe`、`Qt51514QWindowIcon`、标题“微信”）；
拒绝关闭或等待超时均按会话级致命错误熔断。下一次搜索必须重新枚举
并取得当前可信插件 HWND，不复用上一次句柄。打开失败只允许重新激活可信主窗口并重开一次。

正常终态与 `finally` 异常终态使用同一顶层关闭函数。`detailMayBeOpen` 只写入脱敏诊断，终态清理
不得发送详情层 `Ctrl+W`，也不得先复制复验结果页；同一 HWND 内部面板或后台标签不构成额外清理
步骤。failure artifact 额外记录无敏感信息的 `cleanup_error_code`，RPA JSON、批处理错误列和 CLI
摘要保留 `PLUGIN_CLOSE_REJECTED`、`PLUGIN_CLOSE_TIMEOUT`、`MAIN_*` 等具体稳定码。若业务结果已为
`found`，仍按上文 DPAPI 证据恢复契约保存已验证手机号，然后以具体清理码熔断批次。

### 2026-08-03：搜索输入焦点与提交门禁

真机确认可信微信主窗口执行 `Ctrl+F → Down → Enter` 后，焦点确定进入搜一搜输入框。新会话导航
完成并验证可信插件前台后，必须直接粘贴并回读；导航到回读完成之间禁止截图、鼠标点击、窗口激活
或其他可能抢焦点的操作。

粘贴本次 query 后从当前控件执行 `Ctrl+A/C` 回读；规范普通空白和全角空白后必须与
本次 query 精确相等，且提交前可信插件仍在前台，才允许按 Enter。空值、旧 query、部分 query、
聊天框文本或前台丢失返回稳定输入子码、阶段 `input_verify`，
不得进入 ready/list/card。结果就绪还必须同时证明 `input_verified=true`、页面含完整 query、协会名、
人员名及结果页固定栏目。普通审计只写 `input_verified` 布尔值和 locator 类型，不新增 query 明文字段。
首次回读不匹配且插件仍可信前台时，只允许再执行一次三键重聚焦并立即重复粘贴/回读；总计两次
仍不匹配则失败，前台不可信则立即 `INPUT_FOCUS_LOST`。

若输入失败后完整插件顶层关闭及主窗口恢复成功，该错误是当前人员的明确技术失败，可继续下一人员；
若关闭或恢复不确定，则由具体 cleanup 错误码覆盖并按会话致命错误熔断。此前 20 家真机结果没有
建立输入框回读证据，所有 `not_found`、旧定位结果和成功率统计均作废，必须在本门禁下重新验证。
`-VerifyInputOnly` 提供最小真机诊断：仅限已执行的 `search/collect`，复用同一键盘聚焦和回读
门禁但禁止 Enter，随后按统一顶层关闭契约恢复主窗口，不进入 ready/list/UIA 枚举。
输入失败保留 `SEARCH_INPUT_READBACK_MISMATCH`、`SEARCH_INPUT_FOCUS_FAILED` 或 `INPUT_FOCUS_LOST`；
failure artifact 只保存回读是否匹配，不保存输入内容。

详情遍历内部使用一次受前台可信 HWND guard 保护的 `Alt+Left` 返回结果列表，非终止路径禁止
`Ctrl+W`。若后退后失焦，只允许恢复原可信插件一次；随后在有界截止时间内复制并复验原结果页，
截止仍无法证明恢复则 `RECOVERY_FAILED`，最终清理只执行统一顶层 `WM_CLOSE`。

列表 `visual_verify` 截图临时文件必须使用 OCR adapter 白名单内的 `wechat-ocr-` 前缀；调用端统一为
`wechat-ocr-list-verify-*`。外部 OCR/判定进程非零退出只返回无内容的 `JUDGE_PROCESS_FAILED`，
不得把 stderr、临时路径或页面正文写入错误结果。

进入 UIA 详情枚举前必须始终运行整页证据 Judge：配置外部 Judge 时执行严格模型契约，未配置时仍
执行内置的同一行姓名—手机号精确绑定。整页已有有效绑定则直接返回 `found`；否则仅接纳可信 HWND
内同时包含协会名和人员名的 UIA 候选及其物理 `ClickablePoint`，不使用像素或比例坐标兜底。

### 2026-08-03：纯 RPA 连续焦点流程探针（历史，命令已删除）

本节记录窗口状态机形成前的实验过程。`flow_probe`、固定相对点和对应 fixture 已删除，不是现行 CLI
能力；其中验证出的可信 HWND、前台守卫和关闭约束已经并入正式窗口会话状态机。

`flow_probe` 是与业务采集隔离的真机诊断模式，读取 1～20 条严格 JSON（仅
`association_name/person_name`，负责人可为空）。同一 PowerShell 进程逐轮执行：主窗口三键打开搜一搜、
粘贴并精确回读、提交、复制完整列表到内存但不解析和落盘、在受限内容区相对点点击、以页面哈希变化
及同一可信插件 HWND 证明详情打开、连续两次 `Ctrl+W` 关闭详情和结果页，保留搜索主页作为下一轮
复用基准。

首结果点限制在 `x=0.28..0.68`、`y=0.18..0.70`，默认 `0.30/0.30`；页面哈希不变即
`FLOW_DETAIL_NOT_OPENED`，禁止继续。两次 `Ctrl+W` 关键区间只允许等待，不截图、不激活窗口、
不读剪贴板且不注入其他键鼠。输出只含轮次、可信插件 HWND、步骤布尔值、阶段和稳定错误码；不含
query、列表正文或手机号。失败时若插件仍存在，仍以可信 HWND `WM_CLOSE` 兜底并恢复主窗口。
搜索提交后的列表复制采用最多 12 次、间隔 500ms 的有界轮询（约 7 秒，含剪贴板读取等待）；每次只
校验同一可信插件 HWND、清空剪贴板、发送 `Ctrl+A/C`、读取长度并等待。非空且达到合理最小长度即
通过；预算耗尽返回 `FLOW_LIST_COPY_FAILED`，正文仍只存在内存且不解析、不落盘。

`flow_probe` 只诊断焦点流程，不做生产级页面归属判定。打开、输入、列表复制、点击、详情截图和关闭
各阶段都重新读取当前前台窗口：完整核验为微信主窗口时说明焦点仍在微信应用，但需要插件输入的阶段
返回 `FLOW_PLUGIN_NOT_FOREGROUND`；完整核验为可信路径下的 `WeChatAppEx.exe / Chrome_WidgetWin_0`
时，直接以当前前台插件 HWND 作为该阶段目标，并重新绑定 guard、窗口矩形和截图。外部、伪造或无法
识别的前台窗口才返回 `INPUT_FOCUS_LOST`。该模式不要求 HWND 新建，不做 query、协会、人员、栏目或
正文语义解析，也不保存复制正文。

每轮从完整可信微信主窗口或当前前台可信搜索插件执行 `Ctrl+F → Down → Enter`。三键只绑定动作前
的当前可信基准 HWND，不激活窗口。第一次等待后若前台完整身份仍是可信主窗口，只进行该只读判断和
短暂等待，再执行一次相同三键；最多两次，不点击、不激活。
任一次出现可信插件即继续；第二次仍为主窗口返回 `FLOW_PLUGIN_NOT_FOREGROUND`，外部或伪造窗口
立即返回 `INPUT_FOCUS_LOST`。输出以安全整数 `open_attempts` 记录实际尝试次数。

所有键盘、剪贴板和鼠标输入都只发送给动作当下的前台可信插件；不调用窗口激活，不操作后台或外部
窗口。两次 `Ctrl+W` 发送前只完整验证一次当前前台可信插件；进入关闭序列后不再使用旧详情 HWND
guard，也不在两次之间读取前台。在无人干扰的诊断前提下直接发送两次关闭键，中间只有计数、阶段
赋值和等待；第二次完成后才读取前台完整身份。严格可信搜索插件或微信主窗口均标记
`base_ready=true`，并以安全枚举 `base_kind=plugin/main` 输出；外部窗口返回 `INPUT_FOCUS_LOST`。
失败清理也只允许向
当前前台、且本轮已经见过的可信插件发送定向关闭消息，不激活主窗口或后台插件。
输出保留 `process_id`、安全整数 `close_count=2`，并以 `input/list/click/detail_hwnd_changed` 布尔值记录阶段间 HWND 是否变化；
不包含完整路径、标题、query、列表正文或手机号。

现行点击门禁要求当前前台仍是本会话可信搜索 HWND，且 UIA 候选同时包含协会名和人员名并提供物理
`ClickablePoint`。任何一项不能证明时禁止点击；点击之后失焦仍禁止重复点击。

列表不含目标人员或 UIA 枚举没有新候选时，形成 `inconclusive` 业务结果。CF_HTML 没有详情链接
不影响 UIA 枚举，避免微信版本差异造成假阴性。
详情 OCR 固定裁剪中央内容区，最多捕获两次（最多滚动一次），且 OCR 汇总必须同时含协会名与目标
人员名。UIA 枚举结束的加密 artifact 仅保存安全 reason、计数及截图 SHA-256，不保存节点正文、
截图或明文手机号。

批处理结果显式携带 `aborted` 和 `abort_error_code`，CLI 不再仅靠请求数与处理行数推断熔断。
因此单个协会熔断或最后一个协会熔断，即使没有“缺失行”，也必须导出包含当前行的 Excel，同时返回
`ok=false`、`business_status=failed`、退出码 2；`processed_count` 保留已导出行数，`aborted_count`
包含当前熔断行及其后未处理项，不能把当前行的 `partial` 误报为整批成功。

## 2026-07-29：批量无界面 CLI 补充设计

入口为 `clients/association-enrichment-cli/association_enrichment_cli.py`。文字输入可重复传
`--association`，也可传包含“协会名称/association_name/association/单位名称”列的 CSV 或
XLSX。程序先规范空白、按名称去重并保留首次顺序，再逐协会串行执行，单个协会失败不得阻断后续。

编排顺序：

1. 项目 `WebSearchTool` 搜索官网候选，项目 LLM 判断唯一官网；
2. 先访问 HTTPS，失败后将同一 URL 降级为 HTTP；浏览器始终显式 `headless=false`；
3. 站内 collector 自动发现协会简介、领导、机构和联系方式页面，再交给项目 LLM 提取；
4. 官网不存在或两种协议均不可达时，使用普通网络检索结果补基础字段，同时手机字段强制留空；
5. 已知秘书长/会员服务/办公室负责人姓名但官网没有手机时，逐人调用微信搜一搜 RPA；
6. 写一个 XLSX，包含协会名称、16 个业务字段、处理状态、来源摘要、错误摘要和处理时间。

外部能力均通过 `AssociationBatchEnricher` 的可注入异步端口接入，单测不访问真实网络和微信。
完整手机号只写入用户指定的本地 Excel；CLI stdout 只输出数量、状态和文件路径，微信原始证据继续
使用当前 Windows 用户 DPAPI 加密。错误摘要会脱敏手机号。

姓名字段的业务归属由 LLM 判断。程序允许姓名 value 与逐字 quote 仅存在网页排版空白差异，例如
“潘  华”与“潘华”；source URL 同域、quote 逐字存在、手机号/邮箱格式、计数 token 和号码就近绑定
仍属于确定性安全边界，不能放宽。

> 日期：2026-07-28
> 状态：🔧 部分完成（本机批量 CLI MVP 已完成，生产安全加固待开发）
> 关联：[微信搜一搜 RPA](wechat-souyisou-rpa-design.md)

## 1. 目标与结论

输入协会名称，优先从协会当前官网补全以下字段：

- 主管单位、单位等级；
- 秘书长姓名/手机、会员服务负责人姓名/手机、办公室/综合办负责人姓名/手机；
- 单位地址、单位邮箱；
- 分支机构数量、单位会员数量、个人会员数量；
- 品牌会议连续次数；
- 单位官网、单位公众号。

**搜索结果只用于发现候选官网，不作为字段事实来源。** 字段值必须来自已验证官网页面、
官网附件或官网指向的公众号；官网未提供手机时，才使用微信搜一搜 RPA 补充，并标记为
`wechat_souyisou` 来源，不能覆盖更新的官网事实。

现有项目已具备搜索、浏览器、PDF、OCR、LLM Gateway 和文件落盘能力，但缺少官网身份
验证、站内遍历、字段级证据、冲突/时效规则和批处理状态机。因此应新增一个项目内
`association_profile_enrichment` 业务工具，而不是让通用 Agent 临时拼接多个工具。

## 2. 现有基础设施盘点

| 能力 | 现有实现 | 结论 |
|---|---|---|
| 候选官网发现 | `WebSearchTool` / Tavily | 可复用；只取 URL、标题和候选分数 |
| 普通 HTTP | `HttpApiTool` | 仅作轻量页面/API兜底；CAAPA 官网实测 403 |
| PDF文本 | `PdfProcessTool`、`pdf_to_md` | 可复用，文本不足自动降级 OCR |
| 图片/扫描PDF | `PaddleOCRDocParsingTool` | 已在微信图片型 PDF 真机验证 |
| 结构化判断 | `src.llm.gateway.llm_gateway` | 可复用；外层必须做严格 Schema 与证据原文校验 |
| 大内容落盘 | `_spill.py`、read/grep | 可复用 |
| 微信联系人补充 | `clients/wechat-souyisou-rpa` | 已通；仅在官网缺失手机时调用 |
| 协会档案/证据库 | 无 | 需要新增 |

2026-07-28 项目内探针：

- `WebSearchTool("中国游艺设备游乐园协会 官网")` 成功发现 `https://www.caapa.org`；
- `HttpApiTool(GET https://www.caapa.org)` 返回 403；
- venv 中 Playwright 1.60.0 最初缺少匹配 Chromium revision 1223；安装匹配的 Chromium 后最小 Playwright 探针可启动；
- CAAPA 官网对无头 Chromium 返回“异常访问/403”；
- 可信本地 `headless=false` 可见模式已真机通过：AI访问CAAPA首页、读取页面、
  点击“关于协会”，进入 `/About/1.html` 并获取协会简介正文，共4个编排步骤；
  任务结束后 Chromium 与worker进程均已回收。该模式未触发无头访问风控；
- 本地 Redis/数据库审计不可用时会降级并告警，但不再阻塞浏览器执行；
- Windows PowerShell 通过管道传中文源码会损坏查询，正式调用必须使用 UTF-8 JSON。

## 3. 数据来源与优先级

优先级从高到低：

1. 官网当前页面；
2. 官网同域 PDF/Word/图片附件；
3. 官网明确链接的官方公众号；
4. 民政部/全国社会组织等权威政府页面，仅用于官网身份和登记信息交叉验证；
5. 微信搜一搜详情，仅补官网缺失的手机或公众号文章线索；
6. 其他搜索结果只作为候选线索，不写入最终字段。

同字段冲突时不“平均”：

- 官网发布日期较新者优先；
- 现任/本届/最新组织架构页优先于历史新闻；
- 无法确认时字段置空并记录 `conflict`，进入人工复核；
- 搜索摘要、百科、自媒体不得覆盖官网值。

## 4. 字段证据契约

每个字段不是单纯字符串，而是：

```json
{
  "field": "secretary_general_name",
  "value": "某某",
  "status": "verified",
  "source_type": "official_site",
  "source_url": "https://example.org/about/leadership",
  "page_title": "协会领导",
  "evidence_quote": "秘书长：某某",
  "published_at": "2026-01-01",
  "retrieved_at": "2026-07-28T09:00:00+08:00",
  "confidence": 1.0,
  "content_hash": "sha256:..."
}
```

手机、邮箱属于敏感数据：API按权限返回；普通日志不记录明文；数据库使用项目统一加密
组件加密保存，证据正文按租户隔离。

## 5. 官网身份验证

`OfficialSiteResolver` 使用搜索发现 3～5 个候选，但必须满足至少两项：

- 首页/关于页出现协会完整名称或已知合法简称；
- ICP/页脚/版权主体或联系方式与协会一致；
- 政府登记页、官方公众号或权威页面反向链接该域名；
- 同域存在协会介绍、组织机构、会员服务等稳定栏目。

域名相似、搜索排名第一或页面标题包含协会名均不足以单独确认为官网。

输出 `verified / ambiguous / not_found`。`ambiguous` 必须人工确认，不能继续自动填表。

## 6. 站内采集流程

```text
association_name
  → WebSearchTool 发现候选域名
  → OfficialSiteResolver 验证官网
  → SiteMapCollector 读取首页、导航、sitemap
  → PagePrioritizer 排序重点页面
  → Browser/HTTP 采集 HTML
  → 官网附件下载
  → PdfProcess/PaddleOCR
  → FieldExtractor 严格 JSON
  → EvidenceValidator 原文与字段格式校验
  → ConflictResolver
  → 官网缺失手机时调用微信 RPA
  → 加密落库与人工复核队列
```

重点栏目关键词：协会介绍、组织机构、领导、负责人、秘书处、联系我们、会员名录、分支
机构、章程、年度报告、品牌活动、公众号。

站内采集必须限制：

- 仅已验证域名及其子域；
- 默认最多 50 页、10 个附件、单任务 5 分钟；
- robots/频率限制、URL 去重、内容哈希缓存；
- 登录、验证码、下载异常返回 `inconclusive`。

第一版高价值内页发现采用确定性语义筛选，不硬编码具体协会 URL。输入为一个或多个
已验证官网页面快照（URL、标题、正文、页面链接），根据链接文字和 URL 中的协会简介、
组织领导、组织架构、分支机构、联系我们、会员等中英文语义排序；只采集已验证域名及
其子域，去除 fragment 后做 URL 去重。抓取器以异步回调注入，因此桌面 Browser、CLI
和后续业务编排可以共用发现策略，不与某一种浏览器实现绑定。

默认最多纳入 12 个高价值页面，交给提取器的正文总量不超过 20,000 字符。页面只有在
完整正文可放入剩余预算时才纳入，不对短页面逐页截断，避免组织领导和联系方式页面
因固定长度裁剪丢失尾部字段。超预算 seed 正文不纳入结果，但其已取得的导航链接仍可
用于发现预算内的短内页。默认抓取尝试次数最多为页面预算的 3 倍，跨域、重复跳转
或超预算页面不能造成无界抓取。未显式声明端口的 verified domain 只允许 HTTP/HTTPS
默认端口；自定义端口必须由 verified domain 明确声明。抓取后发生跨域跳转的页面不得
进入可信页面集合。

collector 只负责抓取前目标 URL 和抓取后最终 URL 校验；Browser/HTTP `page_fetcher`
适配器必须在网络请求发生前独立执行每个 redirect hop、DNS 重绑定和私网/保留地址
SSRF 门禁。仅检查最终 URL 不能证明中间跳转未访问不可信地址，该门禁属于后续适配器
验收的阻塞条件。

## 7. 字段提取规则

| 字段 | 首选页面 | 校验 |
|---|---|---|
| 主管单位、单位等级 | 协会简介、章程、登记/年报 | 原文明确，不从常识推断 |
| 秘书长/会员服务/办公室负责人 | 组织机构、领导、联系我们、最新通知 | 姓名与职务必须同一证据块 |
| 联系人手机 | 联系我们、通知、附件 | 姓名和号码需同段/同表格/明确字段绑定 |
| 地址、邮箱 | 联系我们、页脚 | 地址/邮箱格式校验 |
| 分支机构数量 | 分支机构列表 | 优先结构化计数，同时保存列表证据 |
| 单位/个人会员数量 | 协会简介、年报、会员页 | 保存“截至日期”；无日期降低置信度 |
| 品牌会议连续次数 | 官网活动专题/历届页面 | 以明确“第N届”为主，不用新闻条数代替 |
| 官网 | 官网验证器 | 域名级证据 |
| 公众号 | 官网二维码/链接/明确文字 | OCR二维码旁文字；后续可增加二维码解析 |

## 8. 需要新增的项目内基础设施

### 8.1 `official_site_resolver`

确定性服务，编排 `web_search + browser`，输出候选、验证信号和最终域名。

### 8.2 `website_content_collector`

站内采集接口：

- 获取最终 URL、标题、正文 Markdown、链接和附件；
- 支持 sitemap、同域队列、内容哈希；
- 不依赖自然语言 Agent 自由发挥；
- 保留浏览器审计和租户上下文。

已新增 `official_site_page_collector` 基础服务及
`collect_high_value_official_pages(...)`。调用方负责通过 Browser/HTTP 生成
`OfficialPageSnapshot`，服务负责同域校验、语义发现、排序、去重和预算控制，最终只
输出现有提取器可接受的 `VerifiedOfficialPage[]`。

对于没有普通 `href`、依赖 JavaScript click 切换路由或正文的官网，新增
`official_site_browser_collector`。它从入口页自动扫描可见的 `a`、`button`、
`[role=button]`、`[onclick]` 和导航/菜单项，只对协会简介、协会领导、机构设置、
联系我们等高价值栏目执行点击。每条导航保存为从入口可重放的点击路径；采集其他栏目
前重新打开入口并重放路径，避免依赖人工留下的浏览器状态。点击后只有 URL、正文或
可见子导航发生变化才继续，跨域、无变化、重复状态和超出页数/正文/点击预算的结果均
拒绝。普通 `href` 与 JS click 共用同一发现和安全边界，最终同样输出
`VerifiedOfficialPage[]`。路径队列按末级目标的业务价值做全局排序，因此从“协会介绍”
二级菜单中新发现的领导或组织路径，可以抢占首页尚未处理的会员等低价值路径；同等
价值时优先较短路径。collector 完成同域验证后，普通 HTTP(S) href 直接在当前采集页
导航，避免 `target=_blank` 把内容打开到未被 driver 跟踪的 popup；JavaScript、锚点
和无普通 href 的目标仍走点击路径。单个页面最多保留前 200 个可见导航候选，
Playwright 在页面内先全量映射并过滤可见项，再截取前200项，同时保留原 locator
下标供点击使用，避免隐藏菜单占满预算或过滤后 `nth` 漂移。批量读取可见性、文本和
href，避免逐元素多次跨进程调用；再结合总点击
预算、90 秒总采集截止时间和20秒单路径截止时间限制异常 DOM、失效页面及路径重放的
成本。Playwright wrapper 在 browser context 层
于请求发出前拦截当前页及 popup 的跨域顶层 frame 导航；第三方图片、脚本和 iframe
等子资源不按顶层导航处理。即使文本同时含
“会员”等高价值词，登录、注册、退出、删除、提交、报名、支付和下载类动作也禁止点击。

Playwright 入口 `collect_official_pages_with_playwright(...)` 的 `headless` 必须由
调用方显式传入严格布尔值，`None`、数字和字符串均拒绝；CAAPA/CRRA 等真机风控验收
使用 `headless=false`。Codex 或人工手动
点击栏目后再把正文交给提取器，只能用于调查，不能计为自动采集验收通过。
`navigation_timeout_ms` 在 wrapper 和 driver 两层均要求非布尔正整数。入口页在
`domcontentloaded` 后按不超过 250ms 的固定间隔等待 SPA 正文和导航出现；不足 250ms
的预算不额外 sleep。老站若等待 `domcontentloaded` 超时，但当前 URL 仍是请求页且
正文已经可读，则保留该状态并继续现有轮询；正文为空、状态不可读或 DNS、证书、
连接拒绝等非超时错误仍按原异常失败。点击后仍先即时读取一次状态。BrowserContext route 使用 Playwright
Python 的单参数 handler，并从 `route.request` 取得请求。任何异常路径最终关闭 browser。

### 8.3 `association_profile_enrichment`

Agent 可见的唯一业务工具：

```json
{
  "association_name": "中国游艺设备游乐园协会",
  "refresh": true,
  "use_wechat_fallback": true
}
```

返回档案 ID、字段状态汇总和人工复核项；敏感字段按权限返回，不在工具日志中明文展示。

### 8.4 数据模型

- `association_profiles`：协会当前档案、官网、采集状态、版本；
- `association_profile_fields`：字段值、状态、来源、置信度、有效期；
- `association_evidence`：URL、标题、引用、时间、哈希、加密正文引用；
- `association_collection_runs`：状态机、重试、错误码、费用、耗时；
- `association_review_tasks`：官网歧义、字段冲突、低置信度人工复核。

所有表必须含 `tenant_id` 并遵守项目租户隔离规范。

## 9. 状态与完成语义

- `complete`：官网已验证，所有可找到字段已处理，缺失项有明确 `not_published`；
- `partial`：官网已验证，但附件/OCR/微信等部分来源失败；
- `inconclusive`：官网身份或关键证据冲突；
- `not_found`：完成限定范围采集后官网确实未发布该字段；
- `blocked`：验证码、登录或人工确认。

字段空值必须区分 `not_published / source_failed / conflict / not_applicable`，不能统一写空字符串。

## 10. 当前判断

官网优先路径在架构上可行，约 70% 能力可直接复用；尚未形成可上线的业务闭环。
最大阻塞不是 LLM，而是：

1. CAAPA 等官网存在无头浏览器风控，需要合规的桌面浏览器/人工接管回退；
2. 缺少官网身份验证；
3. 缺少字段级证据与冲突模型；
4. 缺少确定性站内采集与批处理状态机。

先完成这些能力，再接微信 RPA，会比让 Agent 直接依赖搜索摘要稳定得多。

## 11. 官网 16 字段结构化提取器（2026-07-28，2026-08-12 角色调整）

新增 `src/services/association_profile_extractor.py`，输入仅接受
`VerifiedOfficialPage[]`（`verified_official=true`）和已验证域名，不接受搜索摘要、
任意网页或未验证 URL。

16 个字段统一使用 `FieldEvidence(value, evidence_quote, source_url)`，Pydantic
`extra=forbid`。未匹配时三个值均为空。非空证据必须逐字存在于对应官网正文，value
必须存在于引用；联系人电话引用必须同时包含对应姓名和电话。单位官网由
verified domain 确定性生成。

单次提取最多 50 页、正文合计 20,000 字符，避免中文正文超过 Provider 上下文并限制
成本。官网标题和正文按不可信 JSON 数据传给模型，system/user 指令均明确禁止执行正文
内的提示。官网表述没有统一词表，字段业务语义和人员身份由 LLM 结合完整原文判断；
程序不再用固定中文关键词二次否决。程序只负责可确定验证的安全边界：严格字段结构、
同域 source URL、quote 逐字存在、value 位于 quote、计数为独立 ASCII 数字 token，
以及邮箱和手机号格式。同一 quote 含多个号码时，号码必须是距离对应姓名最近且唯一
的候选；联系人手机仍必须与对应姓名位于同一 quote。
四个数量字段允许 Provider 返回非布尔、非负 JSON integer，并在严格 schema 校验前
归一化为十进制 ASCII 字符串；布尔值、负数、浮点数、科学计数法和非数量字段数值均
拒绝。归一化不跳过原文 quote、精确数字 token 或 source URL 校验。

Provider 异常、坏 JSON、额外字段、非法 schema、虚构证据或姓名电话错绑均使整个结果
成为 `inconclusive`，不静默保留部分字段。本阶段只提供服务接口，不建数据库。

模型只有在原文整体语义能明确支持字段归属时才填写；无法确定单位会员/个人会员、
人员身份或其他字段含义时必须返回 null。该语义判断不再固化为关键词列表，以兼容
不同官网的自然语言、表格标题和栏目上下文。

## 12. 2026-08-05 微信窗口编排重构

本阶段只重构微信搜一搜 RPA；官网采集和模型解析代码保持不动，解析契约调整留待用户确认本阶段结果后再实施。

微信 RPA 不再让 `flow_probe` 与正式 `collect` 各自维护 HWND 规则。窗口会话统一表达为：启动前插件集合、主窗口、当前列表 HWND、本会话已接纳 HWND。只有完整通过微信插件身份校验、且不属于启动前集合的前台窗口，才能在“打开搜索”或“受保护点击详情”这两个预期转换点被接纳。同 HWND 详情通过后退返回；独立详情 HWND 使用已经由探针验证的关闭详情动作，随后只允许返回本会话列表 HWND。外部窗口、启动前旧插件和非预期转换均立即失败。终态清理只处理本会话接纳的窗口，逐个记录关闭结果；任一窗口关闭失败时 `session_closed` 不得为 true。

### 12.1 正式 collect 超时与清理预算

Python Provider 对单次正式微信 RPA 提供 600 秒外层预算。PowerShell `search/collect` 从执行开始建立 9 分钟业务截止时间，最后 1 分钟只作为统一 `finally`、窗口清理和结果回传余量。每次列表/详情循环都检查截止时间；启动最长 60 秒的 OCR 或 LLM Judge 子进程前必须确认至少还剩完整 60 秒，避免单次阻塞越过业务截止。业务预算耗尽使用稳定错误码 `WECHAT_WORK_TIMEOUT`，仍进入既有统一清理；非零退出不得授予下一条 handoff。`flow_probe` 不使用该正式业务预算。

### 12.2 独立详情返回证据的终态降级

独立详情关闭后，窗口状态机若已精确回到本会话登记的列表 HWND，则“详情窗口关闭和 HWND 恢复”已经成立。列表正文复制仍在有界时间内复验；若正文因页面瞬态、焦点随后切换到主窗口等原因暂不可验证，不得继续点击或滚动，但也不得把已完成的独立详情关闭误报为 `RECOVERY_FAILED`。此时以 `inconclusive` 安全结束当前采集并进入统一搜一搜窗口清理。只有未回到登记列表 HWND、落到外部/其他插件，或同 HWND 详情后退却无法重新证明列表正文时，继续返回真正的 `RECOVERY_FAILED`。

若独立详情 `Ctrl+W` 后前台直接落到身份完整匹配的 Qt 微信主窗口，不把主窗口当作列表，也不接纳任何新 HWND。程序只允许检查本会话已经登记的 ListHwnd 是否仍存在且身份仍严格匹配；通过后主动激活该精确 ListHwnd，并再次复验前台句柄相等。ListHwnd 消失、身份变化、激活失败、落到外部或其他插件时仍为 `RECOVERY_FAILED`。该恢复仅适用于独立详情；同 HWND 后退路径不得使用主窗口激活兜底。

### 12.3 Phase 1E3：详情内容稳定等待

正式 `collect` 仅在点击后截图哈希已经变化、且详情插件窗口身份确认完成后，固定等待 5000ms，再开始剪贴板复制、OCR 与模型判断。每个成功打开的详情只等待一次；点击前不增加等待。等待前后都复验当前详情前台守卫，焦点丢失继续失败并停止输入。

### 12.4 Phase 1E4：内容结果与窗口安全解耦

详情复制为空、过短、仍是结果列表或其他不可用内容时，该候选记为不可读，不调用 OCR 或模型内容判断；先按窗口状态机关闭/返回，再继续下一个候选。点击后页面截图未变化表示该候选未打开，同样只计入候选级失败并继续，不得中止当前查询或阻断后续批次。全部候选都不可读时返回 `ok=true,status=inconclusive,session_closed=true`。

详情恢复只使用窗口安全证据，不再复制结果页正文作为恢复门禁。独立详情 `Ctrl+W` 后若原 `ListHwnd` 仍存在，只重新校验并激活该 owned 列表；若直接落到可信微信主窗口且原列表已消失，则逐一确认本会话所有 owned 插件 HWND 都已不存在，确认后视为窗口栈自然关闭，以 `inconclusive` 结束当前查询且不再点击。外部前台、owned 窗口残留、身份不可信、无法关闭或 cleanup 失败仍是会话级失败。正文内容的正确与否不参与窗口安全判断，也不增加额外真实性门禁。

### 12.5 Phase 1E5：搜索结果只走文本模型

正式 `search/collect` 的搜索结果相关性判断以剪贴板复制的列表文字为唯一模型输入，payload 只包含 `association_name/person_name/text`，不得包含截图、base64、图片路径或图片对象。删除原 `visual_verify` 路径：不再截取列表区域、不再生成 `wechat-ocr-list-verify-*` 临时图片、不再调用 OCR adapter 判断当前搜索结果，因此也不会出现 `stage=visual_verify` 的 `JUDGE_TIMEOUT`。

截图仅保留两种纯本地用途，均不发送模型：点击前后 bitmap 哈希用于确定页面是否发生变化，详情中央裁剪用于图片/PDF OCR。两者都不参与元素定位；OCR 继续受 Phase 1E4 的可读复制门禁约束。

列表文字持续复制不到时，或外部文本 Judge 超时、进程异常、返回协议异常时，当前 query 返回 `ok=true,status=inconclusive`，完成严格 cleanup 后携带 `session_closed=true`，允许批处理继续交接下一 query。只有前台身份、owned HWND、关闭或 cleanup 无法证明安全时才保持会话级失败。

### 12.6 Phase 1E8：原生快捷键进入“文章”分类（历史，已撤回）

后续真机已确认当前微信版本的 `Ctrl+Tab` 不再切换“文章”。正式 `search/collect` 已删除该快捷键和切换后二次复制，直接使用稳定的“全部”结果列表。

列表文字通过 ready 门禁后直接写入 artifact、交给 Phase 1E5 纯文本 Judge，并作为详情判断基准。文本不可用或 Judge 异常时仍返回 `inconclusive + cleanup`；窗口身份或清理失败仍为会话级错误。

## 2026-12-05：微信搜一搜输入操作可靠性 Phase 2（SendInput 适配层 + 打开/提交状态机）

依据 2026-12-05 只读真机探测结论（微信 4.2.1.10，双屏 200% 缩放，详见
`docs/plans/plan-association-contact-reliability.md` Phase 2 节），分两轮落地：

**Phase 2a（输入适配层）**：
- 组合键删除 `keybd_event`/`mouse_event`，改为 `SendInput` 一次成组投递（`BuildChordPlan`/`BuildReleasePlan`
  纯函数计划按下与逆序抬起）；部分投递只补发已按下键的抬起，不重投快捷键，稳定错误码 `KEY_DELIVERY_INCOMPLETE`。
- 复制统一走「清空 → 记剪贴板序号基线 → `Ctrl+A`/`Ctrl+C` → 轮询序号推进 → 校验所有者
  （WeChatAppEx.exe/Weixin.exe）→ 同序号暂时空读继续读」；读取期间序号再推进作废重试一次，
  外部进程接管即退出（`clipboard_owner_foreign`）；search_wait 与 detail_copy 各持一份诊断。
- 鼠标回退点击与滚轮前回读光标位置并核对落点最上层窗口归属（`WindowFromPoint`+`GetAncestor`），
  目标不可信不产生点击；详情点击后改为轮询截图哈希变化/前台切换（≤max(Wait,4000)ms）；
  详情加载稳定等待分段（≤500ms）核对前台并允许一次受限恢复；剪贴板恢复有限重试。
- Python provider 删除查询间裸 Alt+Tab（`_send_alt_tab_once`/`_prepare_wechat_query_handoff`/
  `WECHAT_HANDOFF_FAILED` 全部移除），窗口激活与焦点确认收敛到 PowerShell 脚本自身。

**Phase 2b（打开/提交状态机 + 压测）**：
- 打开搜一搜状态机：主窗口确认前台 → 原子 `Ctrl+F`（面板阶段的 Ctrl+F/Down/Enter/Esc 以
  「前台属于主进程」为守卫而非前台==主窗口——真机压测第 1 轮面板自身成为前台曾被误判
  `FOREGROUND_LOST`；`open_diagnostics.panel_foreground` 记录触发时前台是否为面板）→ 以
  「主进程新顶层窗口」为面板就绪信号（≤1500ms 轮询，未出现重发一次，仍无 `OVERLAY_NOT_OPEN`；
  窗口快照进程信息按 pid 缓存并只保留 Weixin/WeChatAppEx，优先 `QWindowToolSaveBits` 类名
  后缀）→ 入口项触发默认走 keys 路径（确认入口项键盘焦点，未聚焦才发 `Down`，600ms 未聚焦重发一次）；
  真机实测对入口项「搜索网络结果」调 `Invoke` 只收起面板、不开页面，`invoke` 仅保留为显式实验选项；
  legacy（`Down→250ms→Enter`）为 UIA 读不到入口项时的最后手段 → 新可信插件窗口按窗口
  枚举识别（不依赖前台）→ 先 ≤1s 等前台自然到达，未到再显式激活并确认。`-OpenTrigger auto|invoke|keys|legacy`
  供真机 A/B（`auto` 即 keys）；`Invoke-LimitedTrustedOpen` 允许两次完整尝试，可重试打开错误记录后重开。
- 输入与提交：轮询等搜索框渲染（autoId `weixin-search-input` 优先）→ `SetValue` 后轮询逐字读回
  → 提交前焦点确认链（前台恢复 → 搜索框 `HasKeyboardFocus` → UIA `SetFocus` → 带命中核对的
  中心点击，均失败 `SEARCH_INPUT_FOCUS_FAILED`）→ 原子 `Enter` → 提交核实（搜索框失焦或
  「搜索」按钮消失为判据；未确认且按钮仍在时 `Invoke` 按钮兜底一次，仍不成立
  `SEARCH_SUBMIT_UNCONFIRMED`）。可整体重开的错误在重试前关闭已登记插件窗口并 `Esc` 收面板。
- 诊断：成功 JSON 与 failure artifact 携带 `open_diagnostics`/`input_diagnostics`/`copy_summary`，
  只含计数、布尔、枚举和毫秒，不含查询文本。
- 压测：新增开发工具 `clients/wechat-souyisou-rpa/tests/stability-search.ps1`，走正式入口
  `-Command search -Execute` 连续跑 50 个不同关键词，单轮判定复用 lib 纯函数
  `Get-WeixinStabilityRoundVerdict`（退出码/`ok`/`session_closed`/解密正文经
  `Test-SearchResultReady`/与既往轮正文互不相同），汇总每轮 open path/`ctrlf_sends`/
  `submit_method`、耗时 p50/max 与失败根因；验收口径为 50/50 通过。

**Phase 2c（压测后修正）与 Phase 3（验收、出包，2026-12-05）**：
- 连续搜索失败的根因是搜一搜页关闭后主窗口线程的键盘焦点句柄被清空，`Ctrl+F` 不被处理。现在发 `Ctrl+F` 前
  用 `GetGUIThreadInfo` 核实键盘焦点在主窗口内，不在则对主窗口做一次 UIA `SetFocus()`（根元素，未恢复再试
  会话列表），800ms 内未恢复以 `WX_MAIN_FOCUS_UNRESTORED` 失败，不在焦点未核实时发键。
- 搜一搜页偶尔以主窗口子窗口形态（停靠）打开，`EnumWindows` 看不到；新插件窗口改按「顶层窗口 ∪ 主窗口的
  可见子窗口」枚举。页面刚打开时前台会短暂回落到主窗口，所以先等前台自然到达（≤1s）再显式激活，避免误判
  `SOUYISOU_WINDOW_UNTRUSTED`。面板阶段的 `Down`/`Enter` 发送前核实面板仍可见（`OVERLAY_CLOSED`）。
- 结果卡尺寸阈值原按 150% 缩放标定，200% 缩放下结果卡全部被高度上限排除、采集从不打开详情页；改为按
  搜一搜窗口 DPI ÷ 144 换算（`Select-WeixinUiaResultTargets -SizeScale`）。
- 真机结果：连续搜索 50/50（每轮核实关键词与复制），最终代码复测 10/10；焦点恢复分支经脚本副本 3/3；
  详情页采集冒烟通过。已重打 `AssociationClient-1.2.0-win-x64.exe`。未覆盖项见计划文档文末。

**Phase 7（官网步骤打不开，2026-12-21）**：
- 根因一：新版 Chrome / Edge 的「HTTPS 优先」把只有 http 的协会官网改写成 https 并拦截
  （`net::ERR_BLOCKED_BY_CLIENT`），12/16、12/17 两轮 50 家里 9 家因此打不开官网。采集器自己启动
  浏览器后用 `connect_over_cdp` 接管，拿不到 Playwright `launch` 时自带的禁用项；现在启动参数显式禁用
  `HttpsUpgrades`、`HttpsFirstBalancedModeAutoEnable`。
- 根因二：调试浏览器固定连 9222，与 BOSS 简历助手共用；浏览器探测只有 3 个 Chrome 固定路径，找不到时
  只打警告，整批照常运行并扣积分。现在改用专用端口 9333，探测加入系统 Edge 与注册表 `App Paths`，
  找不到或起不来浏览器时批次直接失败（`BROWSER_NOT_FOUND` / `WENXIN_BROWSER_NOT_READY`）。
- 根因三：采集器在首页脚本二次跳转（钢铁工业协会）时立即读页面状态而失败；入口 302 到新域名
  （机械工业联合会 → 机经网）时只认原域名。现在 `open()` 在共用的等待预算内重读，入口跳转到别的域名
  且落地页含协会名时采纳新域名继续采集（审计 `web_redirect`），主采集与领导页搜索共用判断，
  资料抽取按采纳后的域名校验页面。
- 真机（Chrome 158、Edge 156）：前 5 家官网 4/5 打开（石化网站故障），此前失败的 11 家 11/11 不再被拦；
  Edge 启动路径可用。已重打 `AssociationClient-1.2.2-win-x64.exe`。未覆盖项见计划文档文末。

**Phase 8（联网搜索替代文心，官网采集改为目标导向，2026-12-22）**：
- 第 1 步不再用文心网页：调用客户端接口 `POST /api/client/v1/web-search`（DeepSeek Search，每次固定 0.2 积分），
  LLM 只从搜索结果里选出官网网址（逐字取自结果链接）并从摘要抽取基础字段；确定不了官网时换关键词再搜一次。
  搜索不可用时退回不联网直出。联系人姓名仍只在有搜索结果时返回，规则与原文心路径相同。
- 第 4 步去掉文心查秘书长电话的快速路径，秘书长电话与其余角色一样直接走微信搜一搜，不用联网搜索查电话。
- 第 2 步由广度遍历改为目标导向（`collect_official_pages_goal_directed_with_browser_driver`）：
  1. 打开入口，沿用 `resolve_entry_target` 的换域名采纳规则，收录首页。
  2. 候选 = 首页安全、去重、域内的导航目标（上限 60）。LLM 决策 1：选出最可能含「协会概况 / 领导与组织机构 /
     秘书处与联系方式」的链接，最多 4 个；LLM 失败或空选时按 `_target_business_priority` 取前 4 个（确定性兜底）。
  3. 打开所选页面，域内且正文非空的收录。
  4. 已收录页面没有领导页特征（`looks_like_leadership_page`，或标题含领导词）时：定向搜索一次
     「{协会名} 秘书长 组织机构 领导」（限定当前可信域名），取域内未访问的命中；再由 LLM 决策 2 从
     「搜索命中 + 已打开页面的未访问导航」里选最多 3 个。搜索不可用时只有导航候选。
  5. 返回页面（最多 8 页），每页仍是 `VerifiedOfficialPage(verified_official=True)`，提取与校验链路不变。
- 预算：决策最多 2 轮，总时长 75s 封顶；每家协会搜索次数上限 4（常规 1 次）。提取仍找不到秘书长时，
  原有的 `search_leadership_pages_with_playwright` 逐层搜索保留为最后手段，预算不变。
- 审计（stage「官网采集」）：`web_nav_decision`（轮次、候选数、选中数、来源 llm/fallback）、
  `web_targeted_search`（限定域名、命中数）、`web_search_unavailable`（原因码）。第 1 步
  `web_search_collected` / `web_search_fallback`。
- 状态：开发中，进度见[开发计划](../plans/plan-association-contact-reliability.md#phase-8联网搜索替代文心官网采集改为目标导向2026-12-22)。
