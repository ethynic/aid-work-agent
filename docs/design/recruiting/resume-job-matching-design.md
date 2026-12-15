# 简历-职位匹配体系设计（职位为中心 / 评分 / 关键信息 / 严谨关联）

> 状态：📋 设计完成，待开发（2026-08-17 与用户对齐需求后成稿；同日二次对齐：
> 职位管理为 BOSS CLI 的基础心智模型——要求即筛选项、职位选择交互、职位状态）
> 接力说明：本文档为新会话的实施依据。当前会话已交付的基线见 §0；
> 按 §6 的 Phase 计划开工，每阶段走 dev-workflow 三智能体 + 真机验收。
> 开发状态（2026-11-24 补记）：本文对应功能已开发完成（索引条目 20260901-1405，2026-09-01 真机演示验收通过）。后续增量——动态筛选（2026-10-13）、页面条件按可匹配子集执行（2026-10-15）、筛选参数容错（2026-11-13）——亦已完成，记录见对应小节；原开发计划已清理（Git 历史可查）。

## 0. 当前基线（2026-08-17 已交付，勿重复建设）

- BOSS CLI 14 个 MCP tool（含 boss_resume_detail / boss_resume_batch 批量读简历入库、
  boss_filter_options 查档位、boss_filter 保底映射）
- 云端：简历库（bs_recruiting_operator_resumes + 前端）、职位管理
  （bs_recruiting_operator_jobs + job_scripts + 前端 + 预置 PHP/Laravel 13 条话术）、
  boss_send_to / boss_send_current 已上云且带 script_title 话术模式
  （SCRIPT_NEEDS_FILL：话术原文 + 简历 OCR 摘录 600 字，占位符证据铁律）
- Runtime 受信清单 14 工具；AttachThreadInput 强制前台；菜单「职位管理」
- 一键链路（SUBAGENT）：筛选简历按钮 → 反问参数 → 切职位 → 查档位 → 筛选 →
  批量读简历入库 → 汇报 → 询问打招呼

## 1. 现状问题（用户 2026-08-17 指出，均已核实）

| # | 问题 | 现状代码位置 |
|---|---|---|
| P1 | 简历与职位无硬关联：resumes.job_name 是自由文本（取自职位框显示名），与 jobs 表无 FK；写法漂移即断联 | recruiting_resume_service.py（job_name TEXT） |
| P2 | 话术解析不严谨：_resolve_job_script 缺省「遍历全部职位」找话术，跨职位混用 | proxy_tool.py:514 |
| P3 | 无匹配度：OCR 入库即结束，≥70 才算匹配、才进入打招呼流程的判断不存在 | — |
| P4 | 无结构化关键信息：只存 OCR 全文，沟通时靠 600 字截断摘录现场找亮点 | SCRIPT_NEEDS_FILL 的 resume_excerpt |
| P5 | 打招呼/发消息与匹配度无联动（greet 独立执行，不问简历匹配与否） | SUBAGENT 链路 |

## 2. 目标模型（职位为中心，严谨关联）

参照 BOSS「职位管理」页面的模型（职位基本信息 + 职位要求；BOSS 官方提示
「将通过以下条件，为您精确推荐合适的牛人」），**职位是我们 BOSS CLI 工具的主数据**：
要求、阈值、话术、简历全挂在职位下；筛选参数默认取自职位要求，评分输入也来自职位要求。

```
jobs（职位管理，主数据）
  ├── status TEXT='active'      active（正常，可被选择/筛选）/ paused（暂停，仅存档）
  ├── job_requirements JSONB    结构化职位要求 = 筛选项（见 §2.1，评分输入）
  ├── match_threshold INT=70    匹配及格线（每职位可调）
  ├── 话术（job_scripts，已有 FK）——只在所属职位下解析，绝不跨职位
  └── resumes（简历库）
        ├── job_id FK → jobs        （P1 修复；job_name 保留为显示冗余）
        ├── match_score INT NULL    0-100（LLM 评分）
        ├── match_summary TEXT      评分理由（≤100 字，人可读）
        ├── match_status TEXT       unmatched / matched / rejected
        │                           （阈值判断；与既有 status 业务流转字段分离）
        └── key_info JSONB          结构化关键信息（评分时一并产出）
```

- **status 语义**：active 才出现在选择交互选项（§5）和一键链路里；paused 保留
  简历关联与统计数据（「简历 N · 匹配 M」仍可见），但不可发起筛选/打招呼。
  存量回填 active。与 BOSS 页面上职位的在线/暂停**不强同步**（我们库是主数据，
  页面切换由 boss_select_job 负责）。
- **job_name 是与 BOSS 页面职位的关联键**：boss_select_job 按精确名切换，
  因此职位库的 job_name 需与 BOSS 上发布的职位名一致（不一致时切换报错，
  提示改名对齐；不做别名映射表）。

### 2.1 job_requirements schema（要求 = 筛选项）

以下为初版职位模板。多选和页面扩展见第 7 节，年龄与活跃度按第 2.2 节执行。

```json
{
  "experience": "3-5年",
  "educations": ["本科", "硕士"],
  "salary": "10-20K",
  "keywords": ["Linux", "MySQL", "PHP", "Laravel"],
  "notes": "接受 AI 工具深度使用者优先"
}
```

- `experience` / `educations` / `salary`：**取值必须是 boss_filter_options 档位文本**
  （写入时校验；前端用档位下拉，杜绝自由文本漂移）→ 可直接作为 boss_filter 入参。
- `keywords` / `notes`：面板无对应筛选行，不参与 CLI 筛选；作为 LLM 评分的
  加分项输入（key_info 命中 keywords 时体现）与汇报展示。
- 字段可缺省（null/[]）；存量为空时一键链路退回「反问用户要筛选要求」的现状行为。

### 2.2 BOSS 卡片普通筛选

2026-12-15 起，职位编辑将年龄下限、年龄上限和活跃度列入普通筛选，详情采用同一分组。年龄沿用原有边界与设备协商。活跃度支持在线、刚刚活跃、今日活跃、3日内活跃、本周活跃和本月活跃。与其他多选一样，“不限”清空选中项。旧岗位的 VIP 单值读作一项，保留已有年龄设定，无需批量修改历史数据。

岗位默认条件由 `filter_defaults.age` 与 `filter_defaults.activity` 独立投影，当轮明确指令优先。活跃度按标签精确匹配，命中任一所选项即可，同时满足年龄条件。仅在设置活跃度时跳过未标注、无法确认或不匹配的卡片。只读同一卡片姓名旁的可见状态，忽略经历、优势、相邻卡片的同名文字。状态变化不改变候选人引用。

筛选在点击简历前完成，未命中不占读取或分段评分名额。续筛继承原条件，会员状态不影响卡片筛选。普通筛选、按分段评分和合格立即联系均须遵守指定条件，保留人工点名操作原语义。见[开发计划](../../plans/desktop-automation/plan-boss-card-activity-filter.md)。

为兼容存量岗位，JSON 仍沿用 `job_requirements.vip_filters.age` 和 `job_requirements.vip_filters.activity` 存储路径。活跃度兼容单值和数组，展示、执行和会员权限判断均按普通条件处理。

### key_info 固定 schema（评分 LLM 必须按此输出）
```json
{
  "years_of_experience": 6,
  "education": "本科",
  "current_company": "xx科技",
  "core_skills": ["PHP", "Laravel", "MySQL", "Vue"],
  "highlights": ["日活十万级 SaaS 主导", "AI 工具深度使用者（Cursor/Claude Code）"],
  "ai_tool_usage": "熟练：Cursor + Claude Code 日常开发",
  "salary_expectation": "15-25K",
  "concerns": ["行业跨度大", "薪资超预算"]
}
```
字段可缺省（简历没写就 null），数组字段空给 []，**严禁编造**（同话术占位符铁律）。

## 3. 匹配度评分（OCR 入库后自动）

- **时机**：create_resume_record_from_tool_result 落库成功后，紧接着评分并 UPDATE 同一行。
  评分失败（LLM 异常/JSON 不合法重试 1 次仍败）→ score/status 留 NULL（unmatched），
  **绝不因评分失败丢简历或阻塞工具返回**；摘要里标「未评分」，前端提供「重新评分」按钮。
- **评分者**：云端 LLM 结构化评审一次。输入 = 职位要求（job_requirements；缺省用
  job_name + 该职位话术上下文拼一段隐含要求）+ 简历 OCR 正文（截断 3000 字）；
  输出 = 上节 JSON + score + match_summary。规则打分（关键词匹配）太脆，不做。
- **新服务** `src/services/recruiting_match_service.py`：
  `evaluate_and_update(tenant_id, resume_id) -> {score, match_status, key_info}`，
  内部走既有 LLM 调用设施；prompt 固定要求「仅依据简历文本，不可见的字段填 null」。
- **阈值**：match_score ≥ jobs.match_threshold（默认 70）→ matched；
  < 50 → rejected；50~69 → 归 unmatched（保留分数，前端黄色徽标提示「接近」，人工可翻牌）。
- **接入点**：云端 BossResumeDetailTool / BossResumeBatchTool 落库循环里，逐份
  `to_thread(evaluate_and_update)`；返回 LLM 的紧凑摘要增加 `match_score` /
  `match_status` 字段（图片与 OCR 全文仍绝不进上下文）。
- **手动触发**：API `POST /api/recruiting-operator/resumes/{id}/re-evaluate`（前端按钮）。

## 4. 关联解析严密化（P1/P2）

1. **简历关联职位**：工具层落库前解析 job → jobs：
   - payload 带 job_id → 直接用（校验属于本租户）
   - 只带 job_name → 精确匹配 jobs.job_name：唯一命中 → 关联；0 或多个命中 →
     job_id=NULL + job_name 原文保留，摘要带 warning「未关联职位（请在职位管理核对）」
   - **绝不自动创建职位**
2. **存量回填**：一次性迁移（deploy/db_update.sql + 启动幂等执行）：
   按 resumes.job_name 精确匹配回填 job_id；匹配不上的保持 NULL 由前端提示。
3. **话术只在本职位下**：_resolve_job_script 改为**必须先定位唯一职位**
   （job_name 必传；或租户恰好只有一个职位时可省略）；定位不到职位直接报错列出
   现有职位；定位到职位后只在该职位的 scripts 里找（标题精确→包含兜底不变）。
4. jobs 表加 status / match_threshold / job_requirements 三列（幂等 ALTER）；
   job_requirements 写入校验 Phase 1 为结构校验（键白名单 + 类型，见 §2.1）——
   云端无 BOSS 档位枚举数据源不硬编码，档位值精确性由 Phase 3 使用时
   boss_filter_options 校准 + 既有保底映射兜底。

## 5. 匹配驱动的闭环（SUBAGENT 链路改写）

入口从「反问用户要参数」改为「选职位 → 职位要求自动带出筛选」：

```
用户：「帮我筛选简历」
  ↓ ① 选择交互：boss_jobs_list 列出 status=active 的职位，用户选择（§5.1）
  ↓ ② 筛选参数 = 该职位 job_requirements（experience/educations/salary）
       用户可在此时口头覆盖任意维度（「薪资放到 15-25K」），只改本次不改职位
  ↓ ③ boss_select_job(job_name) 切 BOSS 页面职位 → boss_filter_options 校准档位
       → boss_filter 设筛选（档位不一致时走既有保底映射）
  ↓ ④ 批量读简历入库（payload 带 job_id，硬关联）
  ↓ ⑤ 自动评分（score / summary / key_info）→ ≥阈值 标记 matched
  ↓ ⑥ 仅对 matched 候选人推进沟通：
       打招呼（boss_greet）→ 选【该职位】初次开场话术 →
       填占位符（优先 key_info.highlights，其次 OCR 摘录；证据铁律不变）→
       用户过目 → boss_send_to 真发送 → 收简历 / 继续沟通 / 邀约面试
未达阈值：rejected/borderline 留简历库供人工翻牌，不自动打招呼
```

- SUBAGENT 反问规则改写：**筛选要求不再是必备反问参数**——职位要求齐全时直接执行；
  仅当 job_requirements 三维度全空或用户明确要改时才反问。职位本身也通过选择交互
  确定（取代「口述职位名 + boss_list_jobs 自由文本挑选」的现状）。
- SUBAGENT 硬规则：批量打招呼只面向 match_status=matched（用户点名某人的除外）；
  汇报格式带每人分数（「刘草威 82 ✓ / 何先生 61 ✗」）。
- SCRIPT_NEEDS_FILL 返回升级：`key_info`（结构化，优先）+ `resume_excerpt`（补充）+
  `match_score`；占位符填写优先用 key_info.highlights（评分时已提炼，比现场截断稳）。

### 5.1 选择交互（通用机制，首场景：职位选择）

> 2026-10-23 展示约定修订：以下为原有编号选择方案；以较新的[提问设计 §12](../../system/design-ask-user-interactive-question.md#12-旧版快捷选项整体退役2026-10-23)为准。旧快捷选项整体退役，所有工具均不再自动生成按钮；需要用户选择统一使用 `ask_user`。`boss_jobs_list` 保留职位和 `data.options` 供模型使用，不修改或清理历史业务数据。

现状缺口：智能体交互没有「列出选项让用户选」的逻辑（全靠自由文本）。
从职位库选择开始建立，机制做成通用约定，后续场景复用。

**数据层**：新云端只读工具 `boss_jobs_list`（查自家职位库，非 BOSS 页面）：
入参无；返回 `active` 职位数组 `[{job_id, job_name, requirements 摘要, threshold,
话术数, 简历数, 匹配数}]` + 结构化 `options: [{key, label, description}]`
（key=job_id；话术数不在返回内，由前端职位卡展示）。CLI 页面侧的 boss_list_jobs / boss_select_job 照旧负责
「列 BOSS 页面职位 / 切换」（待上云，见 §6 Phase 3），两者职责区分明确。

**交互约定（SUBAGENT prompt）**：
1. 需要用户从清单里选时，调 boss_jobs_list，在回复中渲染**编号列表**：
   `1. PHP开发工程师（Laravel）· 要求 3-5年/本科/10-20K · 简历 12 · 匹配 3`
2. 结尾固定话术：「请回复序号选择职位，或直接说要求我来帮你挑」；
3. 用户回复序号/职位名/自然语言描述均可——序号映射 key，描述则由 agent
   结合 options 的 label/description 判断并复述确认；只有 1 个 active 职位时
   复述确认后直接用，不列单。

**前端（Phase 5）**：assistant 消息携带 options 元数据时，在消息下方渲染
可点击选项按钮（复用 quickPrompts chips 的样式与发送逻辑，点击即发送序号）；
用户手动回复数字同样有效（前端纯增强，不改对话协议）。

**无状态原则**：不在后端存「待选状态」，选择完全靠对话上下文解析——
agent 下一轮收到「2」时从上文 options 取 key。避免引入会话状态机。

### 5.2 BOSS 岗位打招呼方式与按分数排序

2026-12-14 用户确定采用分段筛选，放弃收藏和浏览历史重定位。[开发计划](../../plans/desktop-automation/plan-boss-ranked-greeting.md)

岗位的「打招呼方式」提供「合格立即打招呼」和「按评分从高到低打招呼」。前者沿用评分合格后在详情页打招呼。后者每段先完成筛选、评分和入库，回到原推荐列表后按段内降序联系。后段的高分不会追回之前已经使用的名额。

岗位保存自动发送方式，仅筛选的任务仍只入库，人工指定名单仍走原有入口，不自动递补名单外的人。旧岗位未配置时沿用现有行为。当前任务需有自动打招呼意图和人数上限。此处的招呼仅指平台打招呼按钮，不含另发聊天话术。

#### 分段执行规则

默认每段筛选 20 份，最多新增 5 位，允许当次任务指定其他正整数。任务总打招呼上限独立计算，每段不超过本段上限和剩余总额中的较小者。未用名额留在任务余额中，不提高下一段的单段上限。兼顾用户明确的总筛选数，尾段达到约定数量或触及真实结果末尾时按实得合格者排名。分数相同时按读取先后。明确未发送、已沟通者不占新增名额，可在本段内按序递补。遇到结果未知则暂停发送，等待核对。读取故障、搜索上限、取消不视为正常完成。不得仅因筛够 5 位合格者就提前发送。

例如任务要求「筛 45 份，最多打 7 个招呼」。第一段 20 份中有 3 人合格且已成功联系，第二段 20 份有 8 人合格，也只取分数最高的 4 人。总上限已到，不再发送。若前两段合计只联系 6 人，则最后 5 份筛完再取 1 人。后段出现更高分的人不会改变先前的发送结果。

岗位偏好与当轮参数分开保存。职位管理和 `boss_jobs_list` 传递 `greeting_mode`，可选 `immediate`、`ranked`，未配置的旧岗位不自动选择发送。首批 `boss_resume_batch` 接收本轮岗位、总名额、可选筛选上限与每段数量。每次读取仍按 1 至 3 份，`boss_resume_next` 继承上次可信进度。当每段为 20 份时，完整一段可由 6 次 3 份和最后 2 份组成。读取和写入独立，按返回的下一步执行，不能把单次工具容量当作业务分段。

#### 列表变化后如何利用已有评分

**[2026-12-14 真机对照](../../research/boss-ranked-greeting-20261214.md)**。同页滚动加载到 75 张时保留首批 15 张，重新进入后两次首批只重合 1 张。对照页 75 张中有 30 张与原 46 张的 `data-geekid` 和姓名相同，其中只有 27 张原卡片指纹也相同。该属性可作为回找线索，尚不能当作永久身份或操作授权。并开推荐页在本次账号触发重复登录提示、原列表丢失。复用单个原标签，禁止以并开推荐页备份列表。每次实际发送前仍需核验当前目标。

旧版[续筛](../../plans/desktop-automation/plan-boss-screening-continuation.md)按姓名累计排除，续筛结果标记 `filters_verified=false`。[定向定位](../../plans/desktop-automation/plan-boss-loaded-candidate-navigation.md)能查找已经加载、但位于屏幕外的卡片。[卡片引用](../../../clients/boss-resume-assistant/src/main/boss/LoadedCandidateNavigation.ts)来自账号、岗位、姓名、卡片信息和头像来源等，有效期 30 分钟。相同外观不保证同一人，卡片信息变化也可能让同一个人匹配失败。旧版[批量读取](../../../clients/boss-resume-assistant/src/main/operations/bossResumeBatch.ts)的执行回执可以带单项引用，入库评分结果缺少可长期回找的卡片绑定。

| 页面情况 | 建议动作 |
|---|---|
| 卡片仅滚出屏幕或顺序变化 | 保留原标签页和已加载列表，按最新页面重新定位，滚动后再核对，避免重新进入推荐页或重复提交筛选。 |
| 页面刷新，原卡片可能尚未加载 | 只按当前可核验的原卡片操作，不刷新页面或重新提交筛选条件。不能证明身份时跳过，不用同名替代。 |
| 引用过期、同名换人、资料变化 | 用筛选时留存的证据重新核实，唯一确认同一人才可取得新的短期操作引用。仅姓名相同或保留旧序号都不够。 |
| 当前结果已不再提供原人选 | 保留分数和未联系原因，列出未找回的高分者。系统无法凭本地快照让第三方重新展示卡片。 |
| 页面整体失效、账号或岗位改变 | 暂停对应操作并恢复原任务，不能把整批人判成缺失再换一批低分者。 |

新模式仅在当前推荐列表定位。原操作引用 30 分钟限制由项目代码引入（`a867d738d7`）。正常筛选期间以当前列表中的同一账号、岗位和唯一原卡片为依据，不因经过 30 分钟而失去发送机会，也不凭旧位置或单独姓名操作。

#### 段内执行与恢复

按[插件契约](../../system/runner-desktop-runtime-integration-contract.md)协商新能力。岗位的 `greeting_mode` 与评分要求分开存放，`local_tool_invocations.boss_ranking` 记录已评分批次。`boss_greet_selected` 复用原有单人写入链路，服务端核对本段下一人，插件仅接受与当前范围和卡片匹配的引用。新任务创建时增加分段说明，保留原招聘智能体配置指纹，已受理的任务仍可恢复。

1. **记录本次任务范围。** 岗位表单、详情、服务端读写和 `boss_jobs_list` 同步传递偏好。任务记录租户、设备、招聘账号、岗位、本轮授权、实际筛选条件、评分要求与阈值、两项数量及进度。中途调整要求时避免混排不同标准的分数。
2. **逐人保留进度。** 复用[评分、计费和入库记录](../../../src/local_tools/resume_flow.py)，关联本轮简历 ID、可核验的原卡片证据、分数、匹配状态及处理顺序。只保留必要信息，遵循原权限和留存策略。恢复同一记录不重复识别、扣费或发送。新遇到的同名者不能继承旧分数。
3. **按分数实际发送。** 仅本轮成功入库、达到阈值且为 matched 的人参与，同分按首次筛选顺序。服务端生成有序名单，插件逐人核对当前列表来源、身份及按钮，确认后再推进。[现有批量打招呼](../../../clients/boss-resume-assistant/src/main/boss/GreetExecutor.ts)会优先就近选卡，不能只把排好序的姓名传入。复用已有单人定位能力时须区分人工选定和任务自动授权。
4. **控制名额与停发。** 已沟通不算新增，明确未发与结果未知分开。点击后结果未知按原流程停止后续发送并对账，保留可能已用的名额，不重放。取消、平台权益不足时停止新发送，保留已确认成果。不能越过补充推荐边界、降低分数线或换详情页凑数。
5. **段内递补。** 第 1 名明确未发送且已无法定位，按顺序尝试该段下一人。只从本段已评分合格者中选择。回执分别说明已发送、已沟通、缺失和未决情况，不从下一段预支名额。

岗位文案需明确「分批筛选，每批按评分从高到低打招呼」，不随任务人数切换为整轮模式。

### 5.3 BOSS 招呼后回复与联系方式交换

按[开发计划](../../plans/desktop-automation/plan-boss-greeting-followup.md)在招聘任务中按需跟进。对明确成功的打招呼回执关联对应简历。分段使用原批次卡片与简历映射，立即与人工模式须能唯一核对对应简历。无法确认的历史姓名不批量推断。招呼、对方已回复、电话申请、微信申请分别记账，独立于简历处理状态。无需存储联系方式或聊天正文。

在沟通页搜索目标并复核当前账号、候选人和职位。只将我方招呼后出现的真实对方消息作为回复依据。系统通知、我方已读标识、未读数及按钮可用均不能单独证明已回复。缺证据时保留原状态。

只读检查不发申请。明确要求交换时，每个渠道独立执行，点击前再次核对身份、回复和可用状态。禁用、已申请、已交换、错人、无法核验均不得盲点。只在能验证发送效果后记为已申请，结果不明须单独记录并避免重复申请。电话和微信互不覆盖，已申请不意味着已获得联系方式。

#### 跟进数据与入口

在 `bs_recruiting_operator_resumes` 增加两个可空 JSONB 字段。读取时将姓名、职位、账号摘要和头像路径摘要放入内部 `boss_target`，用于对照推荐卡片和沟通会话。只有确认招呼后才登记 `boss_followup`，按简历保留招呼事实、首次观察到回复的时间及两项申请的状态。租户和操作者来自服务端身份。简历展示只公开时间和渠道状态。原平台标识、消息正文及联系信息不写入这两个字段。

1. 招聘任务按需使用 `boss_jobs_list(include_followups=true)` 取出可跟进简历，用 `after_resume_id` 继续查询。清单按操作者跨职位检索。只查回复时调用 `boss_read_chat(followup_resume_id=简历编号)`。
2. 当用户要求申请交换时，按同一份简历分别调用 `boss_send_to`，指定 `followup_resume_id`、姓名和 `exchange`，取值为 `phone` 或 `wechat`。不发送附加消息。
3. 发起前校验简历归属和已打招呼记录，核对搜索结果、选中会话与当前账号。服务端按渠道防重复，插件对每次申请重新验证会话和可用状态。对方后续是否同意不在本轮采集范围。

4. 复用发送工具的计费规则，每个确认成功的渠道独立结算。只读检查、未回复、按钮禁用和未确认发送均不按成功申请计费。简历详情可见已打招呼、确认回复日期和每个渠道的申请状态。

## 6. 实施拆分（新会话按此开工，每阶段独立可验收）

| Phase | 内容 | 验收 |
|---|---|---|
| 1 关联严密化 | jobs 加列（status/threshold/requirements，requirements 按 §2.1 结构校验）；resumes 加列（job_id/score/summary/status/key_info）；存量回填迁移（status→active + job_name→job_id 精确匹配）；话术不跨职位（含测试改写：send_script 测试补「多职位时不传 job_name 报错」） | 单测绿 + 回填脚本对库执行成功 | ✅ 2026-08-17 完成（三智能体流程全过，88 测试绿） |
| 2 评分服务 | recruiting_match_service + LLM prompt/JSON 校验/失败不阻塞；detail/batch 工具接入（摘要带分）；re-evaluate API | 集成测试（stub LLM 返回合法/非法 JSON 两路）+ 真机读 1 份简历看到分数 | ✅ 2026-08-17 代码完成（三智能体全过，123 测试绿；真机验收待做） |
| 3 要求驱动闭环 | SCRIPT_NEEDS_FILL 返回 key_info+score；SUBAGENT matched-only 打招呼规则与汇报格式；话术解析必须唯一职位；**筛选参数默认取 job_requirements（用户可口头覆盖，仅改本次）**；boss_list_jobs/boss_select_job 上云（受信白名单 + proxy_tool 注册，补齐一键链路第 1、2 步） | 集成测试 + Web 演示：批量读 → 报分数 → 仅对 matched 走话术确认；演示「改薪资档位只影响本次」 | ✅ 2026-08-17 代码完成（三智能体全过 219 绿；Web 真机演示待做；boss_jobs_list 轻量版由 Phase 4 提前至本阶段实现） |
| 4 选择交互 | 云端工具 boss_jobs_list（active 职位 + options 元数据 + 简历/匹配统计）；SUBAGENT 编号选择约定（§5.1：列表格式/序号解析/单职位直用）；一键链路入口改为选择交互 | Web 演示：说「筛选简历」→ 回复编号列表 → 回复序号 → 无需再口述职位名/要求直接进入筛选 | ✅ 2026-08-17 代码完成（三智能体全过 182 绿；Web 真机演示待做） |
| 5 前端 | 简历库：分数徽标（绿≥阈值/黄50-69/灰未评）+ 关联职位链接 + 关键信息卡 + 重新评分；职位管理：职位卡显示「简历 N · 匹配 M」+ 状态切换（active/paused）+ 阈值/要求编辑（**档位下拉，取自 boss_filter_options**）；对话：options 选项按钮渲染（§5.1 前端增强） | typecheck + 手动验收 | ✅ 2026-08-17 代码完成（三智能体全过；typecheck/build/vitest 绿；UI 手动验收待做；对话按钮为纯增强不做历史持久化） |

## 7. 明确不做

- 不做规则/关键词打分；不在本机 CLI 做 LLM 评分（评分在云端，CLI 保持零 LLM 依赖）
- 不自动创建职位；不因评分失败拒收简历；不自动给 rejected 候选人发婉拒消息（后续可选）
- key_info 不追求全字段必填（简历没写就是 null，宁缺勿编）
- 不做职位别名映射表（job_name 与 BOSS 发布名不一致就让切换报错提示改名）
- 不与 BOSS 页面职位状态做双向同步（paused 仅是我们库的展示/可选性控制）
- 选择交互不引入后端会话状态机（靠对话上下文解析，前端按钮纯增强）
- 2026-08-17 的原范围未纳入年龄/活跃度/性别等页面筛选。2026-10-13 用户明确要求扩展：职位库仍保存默认要求，聊天可新增当前页面真实存在的筛选维度，仅作用于当轮、不回写库。开发完成记录（原修复计划已清理，Git 历史可查）：✅ 开发完成（2026-10-13）。动态筛选发现、精确设置及端云参数兼容落地；466 项全套、Python 97 项及矩阵用例通过，CR 无遗留问题；编译后 CLI/MCP 真机完整通过 7 项，年龄筛选与徽章保留。未部署。

### 页面条件按可匹配子集执行（2026-10-15）

用户明确要求：页面匹配不到的行、选项或不可读控件直接跳过，只把已识别且能匹配的条件传给`boss_filter`，继续简历读取、入库与原有职位要求评分。未用于页面筛选的要求不从职位库或评分输入删除。简要告知未执行项，不再因个别条件无法匹配要求用户刷新、手动设置或确认忽略；全部条件均未匹配时不清除现有条件、不调用空筛选，按当前页面结果继续并说明。仍遵守无匹配候选人/补充推荐边界、会员权益及实际效果未知不得重试。

探查允许返回可靠识别的部分行；`probe_complete=false`及`unreadable_rows`如实标明未完整读取，而非推断页面不存在该条件。云端使用同设备成功引用逐项核验所请求条件已被识别，不放行不可读项；具体操作仍验证实际选中状态。本调整替代旧会员筛选计划中“所有条件必须完整可表达才执行”的要求。开发完成记录（原开发计划已清理，Git 历史可查）：✅ 开发完成（2026-10-15，`50a0ba35`/`3b2001f4` 已推送）。云端 111/111、CLI 筛选 70/70、入口 10 例及端云消费 6 例通过，CR 无阻断；旧 0.3.9 升级与最终 EXE 独验通过，UI 0.0.12 / BOSS 0.3.10 组合包完成。

### 筛选面板几何与编辑恢复（2026-10-23）

实现状态：本次Phase 10已完成开发及独立TEST/CR，详细结果见[原恢复计划§16](../../plans/plan-runner-local-tool-recovery-lockup-fix.md#16-本次最小修复实施与独立验证2026-10-23)；客户真实业务未验收。

放宽性别后续筛的现场已出现“面板可见而clip被判空”，且先清除后的面板草稿未完成设置；详见[故障复盘](../../incidents/boss-agent2-issues-and-minimal-repair-handoff-20261023.md#65-筛选面板空clip)。修复继续使用真实scrollport、同一控件定位及选中状态核验；内部内容离屏不代表面板消失，自动滚入或重开原面板后接续，不把正常编辑面板当障碍。原工具栏徽章不能代替草稿及提交后状态；成功应用后继续原剩余目标，不回写职位要求、不扩大评分放宽范围。实施与进度统一登记[恢复计划14节](../../plans/plan-runner-local-tool-recovery-lockup-fix.md#14-2026-10-23现场增量筛选面板空clip与编辑阶段恢复)，不改写旧会员修复的历史验收结论。

### BOSS 筛选参数容错

2026-11-12 · 故障记录。agent2 当天的失败调用包含 `experience: null`。云端允许该空值，插件 MCP 要求省略或传非空字符串。使用现有 MCP schema 与 Runtime 回执解码器在本地复现时，参数在进入筛选逻辑前被拒，Runtime 上报 `INTERNAL_ERROR / effect=unknown`，触发网页恢复卡片。同一设备随后省略该字段筛选成功，10 月 27 日也有同形态的失败记录。现场原始 MCP 错误明细未留存。交互见 [BOSS 本机操作恢复](../../system/agent-application-architecture-design.md#boss-本机操作恢复)，实施与完成记录见该节（原开发计划已清理，Git 历史可查）。

**有效条件按原规则执行，无效的可选条件按未填写处理。** 模型生成的参数由代码清洗，提示词只用于帮助模型生成规范值。

| 字段 | 统一规则 |
|---|---|
| `experience`、`salary` | `null`、空字符串、纯空白、非字符串都表示该维度不筛选。非空文本去首尾空白，再按现有页面档位规则匹配。 |
| `educations` | 非数组视为无条件。数组中仅保留去首尾空白后的非空字符串。清洗后为空即省略学历。 |
| `filters[].label`、`filters[].options[]` | 非数组、空数组视为无动态条件。跳过无有效标签或无有效选项的行，保留其他行。选项保留非空字符串，按原精确匹配、同一行冲突规则和会员权限处理。 |
| `age` | 空对象、非对象、无有效边界都不筛选年龄。空白或空值可表示边界未填，`{min:25,max:null}` 继续表示 25 岁以上。实际传入的非法年龄（如超范围、倒序、非空错误类型）跳过整个年龄条件并告知，避免把错误范围解释成另一个范围。 |
| `first_degree_only` | 只接受布尔值，空值或其他类型省略。保留 `false`，`true` 仍依赖有效院校条件和会员权益。 |
| `options_ref`、`membership_hint`、`membership_account_ref` | 空值按未提供处理；引用、账号绑定和枚举分别按现有规则核验。缺少可信证据时，跳过依赖该证据的条件，按现有规则处理独立普通条件并提示。既有非空但错误的引用仍按原规则拒绝使用；不得给高级筛选或会员资格补默认值。 |

- **全部条件被省略**时，在连接或点击页面前返回结构化「没有可应用的筛选条件」，保留页面现有条件。原流程可按现有条件继续并简要说明。还有有效条件时继续现有替换式筛选，省略维度不加入新条件；简历评分仍按原业务要求。显式清空仍走 `boss_clear_filter`。
- **2026-11-13 已确认**。BOSS CLI 在自身入口统一清洗可选条件，服务端按原契约传递参数并消费 CLI 的结构化业务回执。已持久化调用沿原入参、绑定、摘要和授权读取原回执，保留历史和计费事实。旧 CLI 继续使用既有协议和回执，升级由用户安排。
- **插件独立容错**。仅对 `boss_filter` 在 MCP 严格校验之前处理可选筛选值，在 CLI `filter` 与 MCP 共用的 operation 入口复用同一筛选规则。可复用现有 Zod 输入预处理，协议测试须走实际 MCP 注册入口，覆盖解析后的实际参数。非法值清洗后无法形成动作时，返回既有 `OperationResult` 的明确零输入结果（`effect=none`），使用经服务端认可的前置失败码。普通 MCP `isError` 不作为零输入证明。
- **回执携带结构化跳过证据（R5，2026-11-13 已实施）**。Phase 2 遗留问题：MCP z.preprocess 在校验层删除无效值，operation 看不到原始形态，云端用清洗前原始请求逐项核对实际应用状态时，被跳过项未出现在应用回执里会被误判 `EXECUTION_UNKNOWN/effect=unknown` 弹核验卡（复现：`educations:["本科"," "]`）。修复按「逻辑在 CLI、云端消费证据」：boss_filter 公开 inputSchema 放宽四处（`experience`/`salary`/`educations`/`first_degree_only` 接受 `null`、`educations` 项接受任意字符串，与云端 BossFilterInput 可放行形态精确对齐；非字符串薪资、数组内 `null` 项、age `min≥50` 等云端本就拒绝、Agent 可凭明确校验错误自纠，不放宽；`educations:null` 属「未填写」语义，与 `experience:null` 同为静默省略、不出具证据），原始形态经 zod 到达 operation，由同一份清洗规则跳过并出具版本化证据：成功/零输入回执 `data.filter_evidence = {version:1, skipped:[{field, path, reason:"invalid_value"}...]}`，`path` 按原数组下标定位（如 `educations[1]`），无跳过省略。云端 `_map_terminal` 逐行核对按 field/path 对齐后豁免声明跳过的请求项，其余有效条件照旧逐项核验（核验强度不降）；证据缺失/版本未知/形状异常按旧回执处理，已交付旧 CLI 行为逐字不变。原始请求保留不动（追溯用）；证据不改 state/effect 语义、不影响计费。schema 放宽属公开契约变化：provider_version 1.0.1→1.0.2，manifest digest 随真实 schema 更新，tool_declaration 不变（boss 全串行）。仍在 z.preprocess 删除的字段（filters/age/引用类）无法出具请求项证据——其非法形态云端即拒绝，不在核对范围；age 维持 R3 行为（含倒序 {min:30,max:20} 的预处理删除），filters 行级跳过仅对 CLI 直调路径有意义、保持现状。
- `boss_filter_options`、`boss_clear_filter`、`boss_list_jobs` 没有用户筛选参数。切职位的 `job_name`、续筛的 `expected_job_name` / `exclude_names` / `continue_from`、内部页面/联系人绑定仍按原职责校验。读简历的保存路径、批次上限及发送类的联系人、名单、正文、`dry_run` 有各自业务语义，不能套用「不筛选」规则。

- **无人值守恢复（待实施）**。CLI 用结构化回执说明失败步骤、原因、是否已发生页面动作和已完成成果。请求中可选经验为空则按现有规则不筛该字段。若职位配置或用户意图明确要求经验筛选，而生成请求遗漏该值，应在实际参数生产链修正。已跳过或未确认的条件不得作为已应用事实供后续候选人选择或发送使用。后台按[本机操作恢复设计](../../system/agent-application-architecture-design.md#boss-本机操作恢复)决定安全重试、继续独立步骤或结束任务并通知。
