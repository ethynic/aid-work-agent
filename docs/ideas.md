# 项目开发目录

> 本文件是进行中和待开发内容的**纯索引**：每个任务一行，`编号` 为条目首次登记的时间戳（YYYYMMDD-HHMM，历史条目取 git 提交时间），唯一且随时间递增，新增条目取当前时刻。2026-09-16 之前的历史文档中 `#NN` 旧编号已废弃，检索以功能名或时间戳编号为准。每个任务一行，`说明` 只写一句话（≤60 字），`状态` 只写状态短语。开发进度按实际情况更新到任务链接的**开发计划文档**顶部「开发进度」登记区（规范见 AGENTS.md），索引行只同步状态与链接，不要把长文本写进表格。
> 已完成的功能归档在 [ideas_finished.md](ideas_finished.md)。

---

## 状态说明

| 状态 | 含义 |
|------|------|
| ⛔ 已停止 | 方案或前提已作废，不继续开发 |
| 🔧 部分完成 | 已开始开发，部分阶段完成 |
| 📋 待开发 | 设计完成或进行中，尚未开始编码 |
| 💡 灵感 | 早期想法，尚未正式设计 |

---

## 基础设施

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261216-2212 | Embedding 模型迁移（v3 → qwen3.7-text-embedding） | 📋 待开发（设计完成待评审） | 存量 6.7M token 重嵌入约 3.3 元定案全量重嵌入；阶段 0 需真机验证老 SDK 入口兼容性，硬前置还有 token_cost_prices 单价行。 | [设计](system/knowledge-base/embedding-model-qwen37-migration-design.md) | — |
| 20261113-1600 | 测试套件提速（Runtime/CLI/BOSS TS 三包） | 🔧 部分完成（整改完成待 CR） | 挂死 2 文件修复、5 项确定性红+2 项摇摆闭环、boss 全量 14s 全绿、去强制重建；余项留档。 | — | [计划](plans/plan-test-suite-speedup.md) |
| 20261202-1925 | 发布日志 deploy_history.log 推广全环境 | ✅ 已完成开发（agent2 实测验证；agent1/agent3 当日发布验证） | 各发布脚本成败各记一行（版本区间/分支/耗时），排查先看此日志。 | [说明](guides/deployment/deploy-history-log.md) | — |
| 20261210-2000 | 主日志 INFO 降噪（有人用才响） | 🔧 已完成开发（待部署验证） | 监控轮询/管线内部 INFO 降 DEBUG、全日志注入租户/用户归属（ctx_tag），发布观察恢复用 docker logs 判断；纪律见 backend_dev.md。 | — | — |
| 20261221-1130 | 实发形态重放修复跨轮前缀缓存失配 | 🔧 已完成开发（待部署验证） | 2026-12-21 指纹插桩定位实锤：时间戳前缀（48 字符）+ prompt_augmentations 不落库致每轮重建前缀失配（企微代理会话轮首 71~91%，叠加服务端 0% 命中单笔 13~16 积分）；wire 形态存主 user 消息 metadata + 重建重放 + P0-3 标记豁免，27 单测绿。 | [排查手册 §7](incidents/llm-prefix-cache-mismatch-credit-investigation-20261217.md) | — |
| 20261221-1830 | 压缩落库顺序修复（second 压缩 100% 失败）+ Runner worker 接 error sink | 🔧 已完成开发（待部署验证） | 2026-12-21 生产实锤第二层根因：_persist_atomically 先 INSERT 后降级旧 active，违反 idx_ccs_session_active 部分唯一索引 → 会话第二次及以后压缩必失败 → compacted 写不进 → 活跃消息超 200 后滑动窗口每轮前移，跨轮缓存永久失效（13~16 积分/轮）+ 每轮白烧摘要 LLM；order 修复 + 隔离库 3 用例 + worker 入口补 setup_logging（此前 runner ERROR 不进 log_error，周巡检全盲）。 | [排查手册 §8](incidents/llm-prefix-cache-mismatch-credit-investigation-20261217.md) | — |
| 20261223-1130 | 压缩阈值按渠道来源覆盖（监控会话盲区） | 🔧 已完成开发（待部署验证） | agent2 监控会话 8 轮烧 129 积分实锤「少条数大消息」盲区：200 条 + 256K 双阈值均够不着，轮首滑动窗口位移致前缀缓存全冷；source_threshold_overrides 按 identity.source 覆盖双阈值（wecom_proxy 100K/100 条），全局 256K 裁决不动，10 新单测。 | [排查手册 §9](incidents/llm-prefix-cache-mismatch-credit-investigation-20261217.md) | —— |

## 系统功能

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261214-1654 | 知识库大表格上传分流闸门（结构化表走数据表注册） | 📋 待开发（讨论稿待决策） | table 型大 sheet 不做全量行级嵌入，按租户数据分析能力三档分流（schema 注册/知情确认/现状链路），token 消耗 850 万→几百。 | [设计](system/knowledge-base/excel-large-table-routing-gate-design.md) | — |
| 20261209-1600 | 智能体职责边界规则（平台层统一注入） | ✅ 已完成开发（待部署） | 正向白名单收口替代不可穷尽的负面清单：`_build_scope_rule` 与语言规则同位注入，全智能体（master/文件版/DB 自定义）零配置生效，scope 取各智能体 description；含批量遍历知识库禁令与数据分析等固有业务流程豁免；14+123 单测绿。 | [设计](system/agent-scope-rule-design.md) | — |
| 20261203-1520 | 密码管理去短信依赖（管理员重置） | 🔧 部分完成 | 第一层管理员重置已实现（临时密码+首登强制改密+登录态改密页），渠道重置链接/扫码免密登录为后续阶段。 | — | — |
| 20261201-2326 | Runner 技能子进程文档归属 | 📋 待开发 | 纯文件命令需继承可信调用身份，并保持免连数据库。 | [问题与约束](plans/plan-runner-skill-child-document-identity.md#问题与约束) | [计划](plans/plan-runner-skill-child-document-identity.md) |
| 20261130-word-docx-service | Word DOCX 样版复刻服务 | 🔧 部分完成 | 工具与现用复刻技能并存复审通过，候选技能待业务样版和渠道验收。 | [设计](tools/word/word_tool_design.md#12-docx-样版复刻服务) | [计划](plans/plan-word-docx-service.md) |
| 20261123-2314 | Runtime 桌面实时画面（网页远程查看） | 🔧 部分完成 | agent2 STUN 已独立配置，发布预检查通过。 | [设计](system/runtime-screen-stream-design.md) / [调研](research/runtime-screen-stream-feasibility-research.md) / [原型](design/prototypes/runtime-screen-stream-prototype.html) | [计划](plans/plan-runtime-screen-stream.md) |
| 20261213-2120 | 企微桌面驱动复用与 Node 迁移 | 🔧 部分完成 | 已复用发送进程并补齐共享短文本能力，待分步切换 Node。 | [设计](design/wecom/wecom-cli-design.md#p53-桌面驱动复用与-node-迁移) | [计划](plans/plan-wecom-proxy-event-driven.md#p53-桌面驱动复用与-node-迁移) |
| 20261129-1843 | AID Remote Runtime 2.0.0 | 🔧 部分完成 | Runtime 2.0.10 已验包，企微固定签名目录已验证。 | [设计](system/runtime-plugin-host-architecture-design.md#17-runtime-200-客户端与桌面实时画面2026-11-29) / [原型](prototypes/runtime-console/index.html) | [计划](plans/plan-runtime-console-updates.md) |
| 20261118-1130 | 教程文档中心 | 🔧 部分完成（待页面冒烟验收） | 开发阶段已完成，Portal 登录后的页面冒烟待验。 | [设计](design/guides-center/guides-center-design.md) | — |
| 20261110-2032 | 技能目录重复注入去重 | ✅ 已完成开发（已合并 master，模型选型待真机观察） | use_skill 工具 schema 去名单只留使用规则，名单唯一保留系统提示；独立测试回归+CR 通过。模型选型行为待真机观察。master 专属子智能体目录重复不在本轮。 | — | [计划](plans/plan-skill-catalog-injection-dedup.md) |
| 20261110-2201 | 系统健康真实模型错误率 | 📋 待规划 | 模型网关侧 LLM 调用失败率统计（KeyPool/CircuitBreaker 补失败计数），发现「限流被重试兜住、对话未失败」隐患；替代已删除的同源重复行（2026-11-10） | — | — |
| 20261113-1000 | Runner 重工具服务化 | 🔧 部分完成（B1 压测达标，验收修复已部署 agent2） | 2026-11-14 真机压测：23 并发混合负载全过（排队 p95 12.9s、DB 34、看门狗零误杀、busy/allowlist/认证/计费扫描达标）；F1 重放接管/F3 取消传播/F4 guard 脚本已修并部署 agent2（f45016ca）、F2 heavy 内存已调 2g、F5 口径登记；B2（analyze_data 远程派发）、验收 7 四工具本地全链路回归、验收 11 真实模板端到端待办。 | [设计](system/runner-heavy-tool-service-design.md) | — |
| 20261020-recruiting-error-perf | 招聘链路单点错误治理与 Win32 输入性能修复 | 🔧 部分完成 | 单份跳过+多轮CR+读取链路PS全迁Node完成（双通道对照验证），Phase 6 真机观察待做 | [复盘](incidents/recruiting-runtime-filter-timeout-and-resume-blocked-20261020.md) | [计划](plans/plan-recruiting-error-containment-and-input-performance.md) |
| 20261211-1730 | 知识库大 Excel 上传内存放大审计与优化 | 🔧 部分完成（P0 已部署诺度；A 并发嵌入 + B 异步上传已实现待部署） | 诺度 4.78MB xlsx（561 万字符/40251 chunks）两次 memcg OOM + 重复入库重复计费；P0（numpy 向量 165MB + 准入闸门）已部署诺度复测通过（峰值 990MB 零 OOM，但总耗时 31.5min 仍超 nginx 1800s）；第二轮 A（embed_batch 并发 4 路嵌入 22min→~6min）+ B（上传秒回入队 knowledge_ingest_tasks + 后台调度器并发闸门 1 + md5 判重 + 前端轮询状态）已实现，单测+隔离库集成+i18n+构建全绿。剩余：落库 9.3min 优化（pgvector HNSW 批量）、解析驻留削减。 | [审计与方案](system/knowledge-base/excel-large-upload-memory-audit.md) | — |
| 20261020-1223 | 腾讯文档知识库导入 | ✅ 已完成开发（待生产部署） | 2026-12-03 真机验收全通（双路径入库）；12-04 扩展支持表格（sheet）与 PDF 类型：原格式导出 XLSX/PDF 复用既有解析入库，sheet 导出实际格式待真机确认。 12-04 增加批次级「保留 Word 原件」开关（tdoc_import_batches.keep_original）：tree 路径在线文档额外导出 DOCX 登记 metadata.original_file，文档列表「下载原件」；12-04 二次导入沿用旧文档现有栏目，不再重置回默认分类。 | — | [计划](plans/plan-tencent-docs-knowledge-import.md) |
| 20261204-1400 | 乐享知识库导入 | 🔧 部分完成（待部署联调） | Phase 1 已合并 master 7b1870cb：租户级 AK/SK + page/file 导入 + 树浏览，97 单测绿、CR P0/P1/P2 已修；遗留 content 响应形态待真机确认。 | — | [计划](plans/plan-lexiang-kb-import.md) |
| 20261130-1031 | 金山文档知识库导入（Phase 2A kdocs / 2B WPS365） | 📋 方案已定 | 两体系调研核对完毕（ext/kdocs-integration/ 快照可溯源）；先 kdocs 个人版（复用腾讯沉淀，刷新即失效需 single-flight）后 WPS365；服务商/应用审核为最长前置待发起。 | — | [计划](plans/plan-kdocs-knowledge-import.md) |
| 20261013-1055 | Agent 网络搜索增强 | 🔧 部分完成 | Read/PDF工具已提交；实验研究流程已撤回，Skills串联另行负责。 | [设计](system/agent-web-search-enhancement-design.md) | [计划](plans/plan-agent-web-search-enhancement.md) / 接续指南（已清理） |
| 20261008-runtime-plugin-host | Runtime 执行环境、插件宿主与可视化客户端 | 🔧 部分完成 | Runtime0.0.37实包独测通过，已替换Downloads，未安装。 | [唯一架构](system/runtime-plugin-host-architecture-design.md) / [共同契约](system/runner-desktop-runtime-integration-contract.md) / [接口](../contracts/runtime-host/v1/README.md) | [统一计划](plans/plan-runtime-plugin-host.md) |
| 20261110-runtime-recovery | Runtime 异常退出后的启动恢复 | 🔧 部分完成（Phase 2 容错已过 CR 待真机验收） | 恢复依据只用进程退出证据，用户停止/退出取消自动启动，读不出的旧记录归档放行。 | [设计](system/runtime-abnormal-exit-recovery-design.md) / [复盘](incidents/guoteng-runtime-disconnect-20261110.md) | [计划](plans/plan-runtime-abnormal-exit-recovery.md) |
| 20261111-1910 | Runtime 插件解耦与并行接单 | 🔧 部分完成 | 数字员工插件开关已通过本地验证，待 agent2 网页验收。 | [设计](system/runtime-plugin-decoupling-dispatch-design.md) | [计划](plans/plan-runtime-plugin-decoupling-dispatch.md) |
| 20261031-1501 | Runtime内置诊断留存与一键导出 | 🔧 部分完成 | 查看导出随Runtime0.0.34出包，专用跨层取证待开发。 | [设计第14节](system/runtime-plugin-host-architecture-design.md#14-客户端内置诊断留存与一键导出2026-10-31待开发) | [计划第14节](plans/plan-runtime-plugin-host.md#14-内置诊断留存与一键导出开发计划2026-10-31) |
| 20261028-1430 | 连接器运行时（统一工具入口与三种转接器） | 📋 设计完成，待开发 | 四决策全部与用户定稿（2026-10-28）：统一工具入口+三种转接器（飞书 SDK 直连先行/文档驱动基于 http_api 增强/MCP 最后）；x-aid- 扩展命名；外部 MCP 反向能力默认关（单向供给定位）。与连接中心（管理平面）配套，飞书为第一连接器。 | [设计](system/connector-runtime-design.md) / [连接中心设计](system/connection-center-design.md) / [调研](research/connector-architecture-feishu-research.md) | — |

## 数字员工 / 子智能体

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261218-1202 | BOSS 牛人主动打招呼处理 | 🔧 部分完成（已合并，待部署验证） | 按职位筛选「牛人发起」，读简历评分入库，达标自动发预存话术并交换微信电话；开局一次问清后全自动、电话回执识别已合并，待部署验证。 | [设计](design/recruiting/boss-inbound-greeting-design.md) / [探查](research/boss-inbound-greeting-probe-20261218.md) | [计划](plans/desktop-automation/plan-boss-inbound-greeting.md) |
| 20261203-1104 | b2b-decision-maker-contact 决策链联系人快挖技能整合 | 🔧 部分完成（v1.3.0 待部署，抓取出循环+达标即停） | 2026-12-09 v1.3.0（trace tr_runner_2197f04b844549668ec2fcbdca837f85 复盘）：新增 qy_pipeline.py 一条命令全链（关键词发现省/行业列表页→并发抓详情→闭环→导入，AdaptiveGate 降速+AID_SCRAPE_PROXY 出口支持）；qy_import_fresh.py 升级并发+断点+预排除+target；SKILL.md 铁律 14/15（名录直抓优先于搜索引擎、达标即停不自行扩量）；44 单测绿+容器真抓冒烟过。2026-12-08 v1.2.3：record_page_url 改完整绝对 URL，修 LLM 自拼 www.aidingyi.cn 落官网 404；2026-12-04 合并上游 v1.2.0：CN 名录站「同页姓名一致闭环」挖法人手机 + 批量多来源脚本 + contact_pack v1.0.1 修复；改挂 ai-lead-scout。 | [技能](../src/skills/b2b-decision-maker-contact-1.0.0/SKILL.md) | — |
| 20261207-1340 | ppt-content-planner PPT 内容策划技能移植 | 🔧 部分完成（本地验证过，待真机验收） | 移植 workbuddy 前置策划技能：ask_user 多轮访谈 → 叙事架构/逐页策划 → content.json 校验（容量表按我方 pptx-vi-gen 渲染器实测对齐，拦截静默截断）→ handoff 交接出片；新建 ppt-planner 子智能体挂载；12 单测绿+容器端到端冒烟过。 | [技能](../src/skills/ppt-content-planner-1.0.0/SKILL.md) / [SUBAGENT](../subagents/ppt-planner/SUBAGENT.md) | — |
| 20261208-1130 | AI寻客长任务可观测性与批搜索风控优化 | 🔧 部分完成（批脚本改造已实现待部署验证；追踪页/进度推送待开发） | 2026-12-08「假卡死」复盘衍生三项：① 追踪页突出最新 attempt；② 长技能命令推送进度事件；③ batch_delegate 出口分片+出口限速+540s 运行预算已实现（34 单测绿，v1.2.2，根因=web_search 轮换 cursor 进程级归零致 35 连击同一出口）。 | [SUBAGENT](../subagents/ai-lead-scout/SUBAGENT.md) | — |
| 20261204-1130 | AI寻客助手子智能体 | 🔧 部分完成（v1.1.0 待部署验收） | 新建薄壳数字员工挂 b2b-decision-maker-contact，轻量快挖联系人交付 Contact Pack 文件包；v1.1.0（2026-12-09）移除 web-search-pro 技能加载（百度风控实测差，CN 手机场景名录直抓优先，web_search.py 保留为文件注入执行器）；AI获客移除该技能并引导分流。 | [SUBAGENT](../subagents/ai-lead-scout/SUBAGENT.md) | — |
| 20261224-1900 | AI获客收件域名 MX 硬闸与退信闭环 | 🔧 部分完成（本地验证过，待部署） | 退信复盘落地：新增 recipient_check 收件域名 MX/A 探测（双技能一致副本，fail-open，域名级缓存），add-contact 入库闸 + 发送前闸无效域名不入库不发送；reply_monitor 识别 postmaster 退信跳过 LLM 判定、原地址进退订、同域 24h ≥2 次硬退整域拉黑；连接邮箱弹窗个人邮箱外发风险提示（建议公司域名邮箱 + SPF/DKIM/DMARC，i18n 两 locale）。91 单测绿。 | [SKILL](../src/skills/b2b-email-sender-1.0.0/SKILL.md) | — |
| 20261204-1730 | AI寻客结果落库+预览页+话术提速整改 | 🔧 部分完成（待部署真机验收） | trace 复盘后落地：bs_ai_lead_scout_* 两表+跨轮去重、寻客记录列表页、回复去术语；借鉴 workbuddy 实测：批量脚本 24 并发+target+预排除+增量落盘、闭环放宽（联系人≠法人标「联系人」）；43 单测+3 SQL+3 组件测试过。agent2 首测发现 API 计数字典行 KeyError 致页面空白（已修）+ 交付改跳转链接不附 CSV（SKILL.md/import-pack/前端 run_id 预置过滤）；新增寻客记录导出：xlsx 全量导出不设上限（服务端命名游标+openpyxl write_only 双流式控内存）、票据原生下载、导出落 EXPORT 审计、三份 nginx conf 限速登记。 | [SUBAGENT](../subagents/ai-lead-scout/SUBAGENT.md) | — |
| 20261013-1700 | BOSS操作验证与GLM视觉异常恢复 | 🔧 部分完成（原任务续做独立验证通过，待真机） | 页面CLI排障后按原目标续做已独立验证，待新版Runtime真机验收。 | [设计](design/recruiting/boss-overlay-heal-design.md) / [原需求](plans/desktop-automation/plan-boss-job-vip-entitlements.md#glm-obstacle-recovery) | [计划](plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md) |
| 20261015-1726 | 招聘智能体、Runtime与BOSS待优化项 | 📋 待评估 | 保留原审查编号，登记当前视觉恢复计划之外的候选优化与用户反馈。 | — | [待优化清单](plans/desktop-automation/boss-recruiting-optimization-backlog.md) |
| 20261205-1635 | BOSS 年龄筛选改为点击候选人前按卡片年龄匹配 | 🔧 部分完成（待服务端发布与真机验收） | 点击卡片前按年龄匹配已生效；服务端修复已合并 master 待发布，插件 1.2.4 已发布 agent2，待真机验收。 | — | [计划](plans/desktop-automation/plan-boss-card-age-filter.md) |
| 20260908-1432 | BOSS 直聘聊天自动化 | 🔧 部分完成 | B1/B2 完成入库（场景包默认关闭）；B3 起待开发，B0 测试账号授权阻塞中；旁支已交付（见 finished）。 | [BOSS 端侧接入设计](design/desktop-automation/boss-edge-session-design.md) / [底座设计](design/desktop-automation/desktop-cli-automation-design.md) | [BOSS 端侧接入计划](plans/desktop-automation/plan-boss-edge-session.md) |
| 20260905-1753 | 营销 App 智能外呼代理 | 🔧 部分完成 | 2026-09-05 完成调研、详细设计与实施规划。 | [设计](design/marketing-call-agent-design.md) | [验证与计划](plans/marketing-call-agent-plan.md) / [GLM 实验执行手册](plans/marketing-call-agent-experiment-runbook.md) |
| 20260817-1154 | 工程审计智能体（客户方案阶段） | ⏸️ 已搁置 | 面向工程管理咨询公司的「四库一平台三智能体」工程审计智能体商务方案（客户需求《工程审计智能体开发建设方案V1.0》）。 | 见 `docs/backups/engineering-audit-agent/`（git 忽略，仅本地） | — |
| 20260721-1145 | 社媒营销智能体 | 🔧 部分完成 | 企业社媒营销全链路单一子智能体，三大模块共享账号/凭证/调度/审核/数据归一化/文件存储核心与统一社媒平台连接器：①内容管理（公众号/视频号自有阵地发布）；… | [调研](research/social-media-operations-agent-platform-research.md) / [设计](subagent/social-media-marketing/social-media-marketing-agent-design.md) / [S1发布调度设计](system/publish-dispatcher-design.md) / [后台运行时设计](infrastructure/background-runner-design.md) | [开发计划](subagent/social-media-marketing/social-media-marketing-agent-dev-plan.md) |

## 工具

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261209-1158 | 数据分析支持百万行数据库表 | 🔧 部分完成 | 清洗快速路径、执行框架、大表取数、缓存与关联已完成，集成验收中。 | [设计](system/design-data-analysis-large-table-design.md) | — |
| 20261203-weixin-input-reliability | 微信 CLI 输入与操作可靠性 | ⛔ 已停止（随微信 CLI 删除） | Windows 微信 CLI 于 2026-12-24 删除，不再继续。 | [开发指南](guides/development/desktop-client-operation-reliability.md)（设计与计划已删除，见 git 历史） | — |
| 20261104-2038 | 企微会话每日总结工作台与专属定时配置 | 🔧 部分完成 | 手动日报已显式路由到 main，待 agent2 发布验收。 | [设计](design/wecom/wecom-conversation-operations-design.md) | [计划](plans/plan-wecom-daily-summary-workbench.md) |
| 20261203-1130 | 企微自动聊天停住（Halt）全量自动检测与恢复 | 🔧 部分完成（待真机验收） | 运行中会话自动复检恢复，历史停止任务启动后续跑，页面提供恢复指引。 | [设计](design/wecom/wecom-proxy-halt-recovery-design.md) | [计划](plans/plan-wecom-proxy-halt-recovery.md) |
| 20261103-1508 | 企微附件原件与持续任务后续优化 | 📋 待开发（用户暂缓） | 附件原件、预览及Runner恢复交互另行实施，不阻塞日志日报。 | [设计边界](design/wecom/wecom-conversation-operations-design.md#8-后置范围与验收原则) | [后续计划](plans/plan-wecom-conversation-followups.md) |
| 20261105-1100 | 企微群聊长文本粘贴与监控等待修复 | 🔧 部分完成 | agent2 的 GLM 标定与标题复制已真机验证，完整发送待验收。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w23-文本发送标题复制与-glm-标定2026-11-06) |
| 20261201-1415 | 企微搜索框焦点适配 | 🔧 部分完成 | 移除固定坐标依赖，验证两台电脑都能创建监控。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w34-搜索框焦点适配不同窗口布局2026-12-01) |
| 20261102-1430 | 企微旁路聊天日志、前端与按日日报 | 🔧 部分完成（工作台由新计划接续） | 旁路日志与日期读取已有初版实现；日报页面及计划按新方案重做。 | [设计](design/wecom/wecom-conversation-operations-design.md) | [历史计划](plans/plan-wecom-conversation-operations.md) / [新计划](plans/plan-wecom-daily-summary-workbench.md) |
| 20261018-1736 | wecom-cli 登录引导增强（自动拉起 + 二维码直返） | 💡 灵感 | 三态验收发现：need_login 态 probe 已返回登录二维码 base64，缺口是 WECOM_NOT_FOUND（进程未启动）时不自动拉起企微——增加自动启动后把二维码转交 agent 引导用户扫码。 | [验收记录](plans/wecom-cli-localdb-three-state-acceptance.md) | — |
| 20261014-2043 | wecom-cli 本地库数据通道（local-db） | 🔧 部分完成 | 前两段版本兼容与首次建缓存已合入 1.3.5，含 1.3.4 超时修复。 | [设计](design/wecom/wecom-cli-localdb-design.md) | [开发计划](plans/plan-wecom-cli-localdb.md) |
| 20261026-1110 | 本地生图推理容器（Qwen-Image-2.1 · stable-diffusion.cpp GPU） | 🔧 部分完成 | deploy/image-gen/ 独立 compose（手动启停，不随 agent）：sd-cli CUDA 镜像 + FastAPI t2i/edits 串行队列；agent 侧工具接入待做。 | [部署文档](deploy/image-gen/README.md) | — |
| 20260630-1733 | PDF reportlab 固定版式生成器 | 📋 待开发 | 暂不开发，未来如出现强固定版式需求再评估。 | [设计](tools/pdf/pdf_tool_design.md) | — |
| 20260630-1734 | PDF 视觉回归样本集 | 💡 灵感 | 低优先级未来项。用于沉淀小型样例 PDF、渲染 PNG 或预期检查结果，后续在改动 PDF 生成器、渲染器、验证器时做回归校验，防止中文乱码、空白页、黑页、页数错误、表格溢出等质量退化。 | [设计](tools/pdf/pdf_tool_design.md) | — |

## 渠道集成

> 本区覆盖企业微信（客服 wecom_kf / 应用）、钉钉、飞书、个人微信 RPA（wechat_rpa）渠道接入。

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261228-1200 | wechat_rpa 媒体支持（语音输入/图片输入/图片输出） | ✅ 已完成开发+部署+真机验收（遗留 4 项见计划附录 C） | 三链路真机全通：语音 voice 落库+判定前 ASR 转写进 judge；回图 docker cp+xclip 粘贴落群（截图确认）；验收期修复 pysilk/apt 源/message_type 列三坑。遗留：模型不调 image_render 待单独排查。 | [设计](design/weixin/wechat-rpa-media-support-design.md) | [计划](plans/plan-wechat-rpa-media-support.md) |
| 20261224-2200 | 微信业务功能接入 wechat_rpa_connector | 📋 待开发 | 微信 Agent（群聊跟踪、好友申请、今日总结）与微信营销自动化改由新连接器执行。 | [设计](design/weixin/wechat-rpa-channel-design.md) | [后续接入](plans/plan-wechat-rpa-channel.md) |
| 20261225-1800 | wechat_rpa 三真机缺陷修复 | ✅ 已完成开发（b0f0a4fac 已发布 agent2+72） | 判定输出截断 parse_failed 吞题（解析加固+重试）；改群名后发送定位旧名失败（实时会话名优先）；监控器 rev_map 只建一次+新表基线吞建群首聊（新群候选裸 Msg_xxx 表名，追平输出+反查周期重建）；sysmsg 系统通知不再进判定链路。 | [设计](weixin/wechat-rpa-channel-design.md) | — |
| 20261225-1130 | wechat_rpa 每日总结/对话记录（简版） | ✅ 已完成开发（待部署） | 渠道级每日 03:10 总结昨日各监控群消息（数据已在 channel_messages，无需 CLI 读取与旁路归档）：长短两路径 LLM 日报落 bs_wechat_rpa_daily_summaries（UPSERT 幂等）+ wechat_rpa.daily_summary 租户管理员通知（预置规则「微信渠道每日总结」）；逐笔 record_background_llm_usage 计费（source=wechat_rpa_daily_summary）。对话记录复用 channel_messages 无需开发。 | [实现说明](../src/channels/wechat_rpa/daily_summary.py)（模块 docstring 承载设计决策） | — |
| 20261222-1847 | 企微账号掉线群推送 | 🔧 部分完成（待真机验收） | 自动聊天配置的企微账号未登录、未运行或设备离线时，推送群机器人或邮箱并发站内信 | [设计](design/wecom/wecom-conversation-operations-design.md)（§9.3） | [计划](plans/plan-wecom-proxy-event-driven.md#p77-企微账号掉线群推送2026-12-22) |
| 20261224-1900 | wechat_rpa 断联通知附登录二维码 + 漂移恢复退出重登 | ✅ 已完成开发（12-25 真机全链路验收通过，待部署生产） | 掉线心跳抓码上报（wrc_qr）+ 通知附 1h 票据扫码直链；三告警合并单规则「微信渠道异常」；绑定详情「退出并重新登录」= docker.sock 白名单重启 wechat-selkies-* 容器（RPA 退出实勘不可行），静默恢复有界重试。 | [设计](weixin/wechat-rpa-channel-design.md)（§5.3） | — |
| 20261216-1130 | wechat_rpa 微信渠道（个人微信 RPA） | 🔧 部分完成（M0~M5 真机验收 11 用例全过 2026-12-24：@前缀/轮询/弹窗/DictCursor/时区五修复；M6 长跑待开发） | 连接器+渠道适配器接入个人微信：群/单聊监控、触发判定、知识库回答、计费审计与风控限频、运维告警与绑定管理后台；Phase 1 仅触发式回复，主动消息分档灰度。 | [设计](weixin/wechat-rpa-channel-design.md) | [计划](plans/plan-wechat-rpa-channel.md)；[真机验收用例](plans/plan-wechat-rpa-realdevice-acceptance.md) |
| 20261211-1405 | wecom_kf 身份模式拆分（assignee_proxy/visitor_self） | ✅ 已完成开发（78327ef4 + web_c hint 口径对齐，待部署） | SKILL.md 声明 identity_mode + 定义列/管理页编辑 + delegate_login 等三处工具门禁，修复 AI系统助手绕过短信验证事故；web_c 按指南核对前提并统一留资归属 hint。 | [参考](channel/web_c/web-c-identity-mode-guide.md)（含 web_c 接入指南） | — |
| 20261106-1145 | wecom_kf 人工超时智能体接管 | 📋 待开发（设计待评审） | 转人工后人工超时限无发言且客户来新消息时，自动结束人工会话切回智能体接待（企业微信状态图 3 只能转 4，无热切换）；含 reason 白名单豁免、接管标记与审计字段、配置字段及前端表单。 | [设计](channel/wecom_kf/wecom_kf_design.md)（§十五） | — |
| 20261109-2203 | 三渠道入站文件消息支持（飞书/钉钉/企微应用） | 💡 灵感 | 非图片文件输出侧三渠道已具备（textcard/文件消息直发），输入侧缺文件消息分支；机制与图片分支同构（媒体模块已有下载接口），有实际需求时按图片模式补齐。 | — | — |
| 20261018-0930 | 微信侧大文件交付 OSS 化（>=20MB iOS 下载卡死） | 📋 待开发（讨论稿待决策） | ≤20MB 已走 file 消息直发（d8c18929）；>=20MB 仍卡死，方案为交付文件迁腾讯云 COS + 标准->归档分层 + 按次转积分，含 cp 复制改引用、知识库原始文件是否同迁等待决策点。 | [讨论稿](plans/plan-wecom-large-file-oss-delivery.md) | — |

## 前端

| 编号 | 功能 | 状态 | 说明 | 设计文档 | 开发计划 |
|---|------|------|------|---------|---------|
| 20261204-1030 | 门户页集成企业微信Agent / 微信Agent 工作台入口 | ✅ 已完成开发（已合并 master，待 agent2 验收） | 「我的数字员工」追加两张工作台卡片，点击打开各自落地页，不进聊天框。 | [连接中心设计](system/connection-center-design.md#21-用户入口) | [计划](plans/plan-my-agents-workspace-entries.md) |
| 20260714-1912 | Agent 跨平台桌面客户端 | 🔧 部分完成（H3待人工验收） | 共用 Runner 与 Runtime，UI竞态修复后的首期验收包已重建验证。 | [桌面设计 v3](system/desktop-agent-client-design.md) / [Runner 架构](system/agent-application-architecture-design.md) / [共同契约](system/runner-desktop-runtime-integration-contract.md) | [开发计划](plans/plan-desktop-agent-client.md) |
| 20261130-1000 | 多语言支持（中文/英文首期） | 🔧 清扫 14 批完成（B1~B14，2026-12-02）；P1 仅剩 B7、英文走查 | P0/P0.5/P1 批次见设计文档 §11；本轮 P2（error_code 收口+通知模板多 locale）、P3（语言规则+web_c ?lang=+渠道文案 locale 化）、P4 全部完成（12-02 补租户级 tenants.default_locale 配置入口）；12-02 遗留页面全量清扫 14 批完成（A 类组件 $t 归零，验收记录见清扫计划 §6） | [设计](system/design-i18n-multilanguage-support.md) / [清扫计划](plans/plan-i18n-coverage-sweep.md) | — |
| 20261202-2100 | 数字员工名称/简介与业务菜单多语言 | ✅ 已完成开发（待部署） | fallback 链收口 compose_effective_i18n；双层 i18n JSONB + SUBAGENT.md 20 智能体/27 业务页英文；图标匹配迁 route；渠道侧豁免 | [设计](system/design-i18n-multilanguage-support.md) §11 | — |
| 20261112-1000 | Runner 中断后前端自动停止与播放按钮恢复 | 🔧 部分完成 | 发版中断（interrupted+verification）后停止按钮自动消失并变为播放按钮，点击或直接发送文本均以 resume control 接续原任务；任务卡扩展到非持续任务的暂停/中断行。 | — | [计划](plans/plan-runner-interrupt-frontend-auto-resume.md) |

---

## 故障复盘索引

已迁移至独立文件：[incidents/index.md](incidents/index.md)。

---

## 调研报告索引

已迁移至独立文件：[research_index.md](research_index.md)。
