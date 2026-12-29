# 项目开发目录 — 已完成

> 已完成开发的功能归档在此文件。本文件同样是**纯索引**：`说明` 只写一句话，详情见链接的设计/计划文档；开发记录不写进表格。
> 编号与 [ideas.md](ideas.md) 一致，统一为 `YYYYMMDD-HHMM`（2026-09-18 由旧 `#N` 编号迁移，时间取 git 提交时间，个别无据可查的为近似值）。

## 基础设施

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20261215-1703 | BOSS 本城期望筛选 | ✅ 已完成开发，切换职位和开始筛选时确认本城期望，已选不反勾。 | [设计](design/recruiting/boss-resume-assistant-native-cdp-design.md#107-职位切换list-jobs--select-job) | [计划](plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md) |
| 20261215-1456 | BOSS 启动与登录后恢复 | ✅ 已完成开发，修复推荐页就绪、登录后内容区识别和视觉模型兼容问题。 | [设计](design/recruiting/boss-overlay-heal-design.md) | [计划](plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md) |
| 20261215-1152 | Windows 短路径兼容 | ✅ 已完成开发，修复 BOSS 本机缓存、浏览器上传和 Runtime 实例锁的短路径问题。 | [设计](design/recruiting/boss-overlay-heal-design.md) | [计划](plans/desktop-automation/plan-boss-operation-verification-visual-recovery.md) |
| 20261212-2053 | 知识库三类导入可靠执行 | ✅ 已完成开发，文件、腾讯文档与乐享导入支持失联接管，防止重复入库记账。 | [设计](system/knowledge-base/excel-large-upload-memory-audit.md) | [计划](plans/plan-knowledge-import-reliability.md) |
| 20261212-2051 | 受信技能子进程按需访问数据库 | ✅ 已完成开发，表单查号、绑定与委托登录在新进程中按需建池。 | [设计](subagent/auto-form-filler/auto-form-filling-agent-design.md) | [计划](plans/plan-skill-database-bootstrap.md) |
| 20261203-0858 | 全量测试套件对齐后续修复 | ✅ 已完成开发，修复桌面、知识库和招聘测试并更新两处指引。 | — | [计划](plans/plan-test-suite-alignment-followups.md) |
| 20261201-1400 | 聊易错误日志排查（11-24~12-01） | ✅ 已完成：窗口 49 条 log_error 全归因，6 项随 3336c9c5 部署闭环，遗留 3 项已修待部署确认。 | [排查文档](deploy/liaoyi/错误日志排查_20261201.md) | — |
| 20261130-1030 | 聊易私有云验收报告 | ✅ 已完成（2026-11-30 复测核验通过）：平台访问/健康/容器/短信/渠道/副本/数据同步/备份十项端到端验收报告。 | [验收报告](deploy/聊易私有云验收报告.md) | — |
| 20261124-1410 | 聊易错误日志排查（11-18~11-24） | ✅ 已完成：15 项清单，主要项随 12-01 部署闭环，P3 延续项并入下轮。 | [排查文档](deploy/liaoyi/错误日志排查_20261124.md) | — |
| 20261119-1500 | 租户前台菜单隐藏部署开关（TENANT_HIDDEN_MENUS） | ✅ 已完成：fd17ad37 落地 + 补键 a599929e + 登录首屏修复 b505d2d8，.env 单变量控制菜单显隐。 | — | — |
| 20261117-2040 | 聊易上线首日错误日志排查 | ✅ 已完成（真机复测通过）：log_error 4084 行三类全闭环，遗留 provider Key 校验防复发。 | [排查文档](deploy/liaoyi/错误日志排查_20261117.md) | — |
| 20261116-1230 | 聊易私有云部署（agent.0635easy.com） | ✅ 已完成部署（2026-11-30 验收报告已出）：阿里云裸机全栈部署，遗留项见验收报告。 | [部署文档](deploy/liaoyi/聊易私有云部署.md) | — |
| 20261028-1255 | 外发邮箱配置指南（域名 DNS 侧） | ✅ 已完成（2026-10-28）：沉淀 tulin.cn 体检实战的 SPF/DKIM/DMARC/MX 配置指南。 | [指南](guides/deployment/outbound-email-dns-setup-guide.md) | — |
| 20261021-2200 | 私有云生产环境部署指南 | ✅ 已完成（2026-10-21）：面向客户私有云全新部署的通用 playbook。 | [部署指南](guides/deployment/生产环境部署指南.md) | — |
| 20261012-1230 | file_assets 历史文件名补录 | ✅ 已完成：agent2 已补录（磁盘 1241 + 消息 769，共 1457 行），生产执行步骤见发布备忘。 | — | —（执行步骤见 [生产发布备忘](deploy/生产发布备忘.md)） |
| 20261124-2145 | 前端防重复提交与 Vitest 基线整改 | ✅ 已完成开发，13 例存量测试失败已修复（6cf868e1b）。 | [前端规范](../.claude/rules/frontend_dev.md) | — |
| 20261116-1240 | 创蓝253 短信通道（聊易） | ✅ 已完成开发，11 月 17 日部署并通过真机发送验收。 | [部署记录](deploy/liaoyi/聊易私有云部署.md#9-遗留事项) | — |
| 20261127-1116 | Runtime 上线后后台检查插件 | ✅ 已完成开发，签名包联调通过。 | [设计](system/runtime-plugin-host-architecture-design.md#首次在线后的后台插件检查) | [计划](plans/plan-runtime-plugin-host.md#181-首次在线后的后台插件检查) |
| 20261127-runtime-lazy-startup | Runtime 先连接与插件首用验证 | ✅ 已完成开发，1.6.1 已通过 agent2 上线和微信首用实测。 | [设计](system/runtime-plugin-host-architecture-design.md#启动连接与首次使用检查) | [计划](plans/plan-runtime-plugin-host.md#18-启动连接与首次使用检查2026-11-27) |
| 20261127-runtime-startup | 已配对 Runtime 启动性能 | ✅ 已完成开发，1.5.0 实装确认重复检查已减少。 | [设计](system/runtime-plugin-host-architecture-design.md#134-能力列表与错误恢复) | [计划](plans/plan-runtime-plugin-host.md#17-已配对-runtime-启动性能2026-11-27) |
| 20261112-1235 | BOSS 筛选容错与本机操作恢复 | ✅ 已完成开发，待 Windows 实机验收与发版。 | [筛选设计](design/recruiting/resume-job-matching-design.md#boss-筛选参数容错)、[恢复设计](system/agent-application-architecture-design.md#boss-本机操作恢复) | — |
| 20261109-1314 | 企业微信代理旧失败批不再阻断监控 | ✅ 已完成开发；独立测试通过，待部署真机验收。 | [设计](design/wecom/wecom-conversation-operations-design.md#95-接口兼容与验收边界) | [计划](plans/plan-wecom-proxy-event-driven.md#p11-旧失败批不再阻断合法后续监控2026-11-09) |
| 20261109-1230 | 企业微信代理不同 Runtime 独立调度 | ✅ 已完成开发；独立测试通过，待部署真机验收。 | [设计](design/wecom/wecom-conversation-operations-design.md#9-企业微信代理任务新消息触发回答2026-11-08设计待开发) | [计划](plans/plan-wecom-proxy-event-driven.md#p10-不同-runtime-的代理调度独立2026-11-09) |
| 20261109-1200 | 企业微信代理停住目标手动恢复 | ✅ 已完成开发；独测与 CR 通过，待部署验收。 | [设计](design/wecom/wecom-conversation-operations-design.md#95-接口兼容与验收边界) | [计划](plans/plan-wecom-proxy-event-driven.md#p9-停住目标手动恢复2026-11-09) |
| 20261109-1130 | 企微标定复用 Runtime 配对身份 | ✅ 已完成开发；独测和 CR 通过，待部署真机验收。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w32-标定复用-runtime-配对身份2026-11-09) |
| 20261109-1041 | 企微标题复制解除旧剪贴板纯文本门禁 | ✅ 已完成开发；0.2.13 本机 Runtime 验收通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w31-发送标题复制解除原剪贴板纯文本门禁2026-11-09) |
| 20261107-0103 | 企微删除添加客户与 OCR 发行依赖 | ✅ 已完成开发；独测、隔离签包及 CR 通过，未正式发行或部署。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w27-企微删除添加客户与-ocr-发行依赖2026-11-07) |
| 20261107-1045 | 企微无 OCR Agent→Runtime 真机验收 | ✅ 已完成开发；四工具真机读发、错名及歧义场景通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w30-无-ocr-agentruntime-真机验收2026-11-07) |
| 20261103-1306 | 任务计划时间窗、最短间隔与用户任务数约束 | ✅ 已完成开发；独立测试与 CR 通过（1 P0+2 P1 修复关闭），发布验收与部署待授权。 | [设计 §15](system/scheduled-task-runner-refactor-design.md#15-时间窗最短间隔与用户任务数2026-11-03-待开发扩展) | — |
| 20261102-1037 | BOSS沟通混排与搜索定位修复 | ✅ 已完成开发；混排与搜索真机回归通过，0.3.29签名出包并验包，未安装。 | [原设计§10.6.1](design/recruiting/boss-resume-assistant-native-cdp-design.md#1061-沟通页混排与搜索定位修正2026-11-02) | — |
| 20261023-1226 | wecom CLI 三工具与持续恢复 | ✅ 已完成开发；打包兼容复核完成，旧包验签/MCP、长路径及CR通过。 | [设计](design/wecom/wecom-cli-design.md#12-持续监控端到端收敛2026-10-27) | [开发计划](plans/plan-wecom-cli-group-chat-experiment.md) |
| 20261013-1434 | 结构化提问交互（ask_user 提问卡片） | ✅ 已完成开发；选项焦点白屏已修，独立48项/CR、构建及原卡片实测通过。 | [设计](system/design-ask-user-interactive-question.md) | — |
| 20261030-1710 | 追踪库保留清理调度化（obs_* 表保留 30 天） | ✅ 已完成并部署 243：每日 01:30 分批删 30 天前 obs_* 数据 + 周日 VACUUM（82ea04b2），生产实测连续 3 天正常执行，存量已收敛。 | [设计 §8](infrastructure/observability-design.md) | — |
| 20261030-1644 | 每周例行巡检（计费/存储/日志/tool_error/tlog） | ✅ 已完成：每周五项巡检，11-19 起改手动触发（cron 已取消）。 | [巡检规范](audit/weekly-inspection.md)（[11-12](audit/weekly-2026-11-12.md)、[11-19](audit/weekly-2026-11-19.md)、[11-26 报告](audit/weekly-2026-11-26.md)、[12-03 报告](audit/weekly-2026-12-03.md)、[12-10 报告](audit/weekly-2026-12-10.md)、[12-17 报告](audit/weekly-2026-12-17.md)、[12-24 报告](audit/weekly-2026-12-24.md)） | — |
| 20261029-1800 | agent3 在线开发环境拆库启用 | ✅ 已完成：agent3 独立库 aid_work_agent3/logs3（自 agent2 复制）+ runner 容器名参数化 + background3 + test2dev.sh 整库单向同步（d928fc4b），部署验证通过。 | [部署现状 §5.2](deploy/服务器部署现状.md) | — |
| 20261026-1744 | 测试入口隔离与 Runtime 断言 | ✅ 已完成开发，支持一键复用本地专用 PostgreSQL 运行 SQL 测试。 | [设计](design/devtools/test-database-isolation-design.md) | — |
| 20261026-1130 | 调度器幽灵锁自愈修复（发版强杀后后台调度器永久罢工） | ✅ 已完成并发布 243：三调度器与 manager 抢锁失败改循环重试自愈（f3410aa1），47 用例+1649 回归通过，CR 无 P0/P1。 | [事故复盘](incidents/scheduler-ghost-lock-stall-20261021.md) | — |
| 20261022-2109 | agent2 指定分支发布 | ✅ 已完成开发：支持特性分支固定SHA发布，独立测试及CR通过，待部署验收。 | [设计与计划](plans/plan-agent2-branch-deploy.md) | [计划](plans/plan-agent2-branch-deploy.md) |
| 20261023-1624 | 旧版快捷选项整体退役 | ✅ 已完成开发；停用所有旧编号按钮，统一使用ask_user，待部署验收。 | [设计](system/design-ask-user-interactive-question.md#12-旧版快捷选项整体退役2026-10-23) | — |
| 20261022-1930 | B2B skill Harness 能力验证 | ✅ 已完成开发；历史实验结果保留，完整Skill复跑按用户范围调整停止。 | 调研（已清理） | 计划（已清理） |
| 20261015-1544 | Runtime跨电脑打包升级兼容 | ✅ 已完成开发：历史五根已固化，0.3.9升级及最终包启动通过，组合包完成。 | [设计](system/runtime-plugin-host-architecture-design.md#7-runtime-ui-与产品壳) | — |
| 20261015-1521 | Runner单任务取消隔离 | ✅ 已完成开发；独立核心51通过，CR无阻断，待部署；存量失败记录见设计 §5.5。 | [设计](system/agent-application-architecture-design.md#55-执行任务取消与worker生命周期隔离2026-10-15) | — |
| 20261015-1052 | 对话失败提示与重试 | ✅ 已完成开发：成功重试清理、手动删除、灰色图标与紧凑气泡，待手动部署。 | [设计](system/agent-application-architecture-design.md#61-一份执行事实多种呈现) | — |
| 20261012-1120 | Runtime UI 与 BOSS 老用户试用组合包 | ✅ 已完成开发：r15长路径修复实装及插件导入通过，待客户筛选验收。 | [共同契约](system/runner-desktop-runtime-integration-contract.md)、[安装复盘](incidents/runtime-installer-missing-fixture-env-incident.md)、[迁移复盘](incidents/runtime-registration-migration-watermark-incident.md) | [恢复计划](plans/plan-runtime-upgrade-recovery.md) |
| 20261015-1023 | LLM HTTP 故障转移修复 | ✅ 已完成开发：保留 HTTP 状态码，修复 503 未切备用模型、错误正文读取中断及流式回复拼接。 | [设计](infrastructure/llm-failover-design.md#27-错误分类) | — |
| 20261013-1155 | agent_runners queue_order 序列自愈 | ✅ 已完成开发（待部署验收）：submit 入口捕获 queue_order 唯一约束冲突后 setval 对齐序列并重试一次，根治 SQL 直插污染 BIGSERIAL 序列导致的连续 500（2026-10-13 agent1 事故）；隔离库回归 145 passed、CR 无 P0/P1，commit 62a082b2。 | [复盘](incidents/analysis-agent1-runner-submit-500-uniqueviolation-incident.md) | [开发计划](plans/plan-runner-queue-order-sequence-selfheal.md) |
| 20261012-2130 | 失效文档清理 | ✅ 已完成，清退失效文档并修正索引和引用。 | — | — |
| 20261010-1448 | 测试有效性审计与清理 | ✅ 已完成开发：清理失效、自证及重复测试，保留关键行为契约并完成三轮独立验证。 | — | — |
| 20260828-1421 | zhipu 默认模型切 GLM-5.3-Flash + 价目表多模态标识 | ✅ 已完成开发：zhipu 缺省切 GLM-5.3-Flash，token_cost_prices 增 is_multimodal 并标记存量多模态模型（预留图片路由）；commit 7f7e3235，缓存价修正 c1cd3915。 | 设计（已并入 weixin-cli 设计 §5，该文档已删除） | — |
| 20261008-1633 | 过时架构文档与入口引用清理 | ✅ 已完成开发：删除失效执行/协作方案，修正架构规则并清理旧入口链接。 | — | — |
| 20260917-1201 | 生产 243 仿真环境（staging） | ✅ 已完成：SIMULATION_MODE 门控、同步脚本与 sim compose 上线 243，整库真镜像同步与办公 IP 白名单经实战联调验收，后续随 Runner 化持续运维。 | [设计](system/simulation-env-design.md) | — |
| 20260916-1534 | 阿里云 ASR AccessKey 更换指南 | ✅ 已完成：AK 到期重新申请流程（RAM 用户创建、Secret 一次性保存、AliyunNLSFullAccess 授权）。 | [运维文档](guides/deployment/aliyun-asr-accesskey-renewal.md) | — |
| 20260912-2313 | 端侧会话任务执行器（P5 后续） | ✅ 已完成开发：Runtime 常驻任务执行器 + Provider 观察器 + 云端决策服务（weixin.conversation.v1）；C0–C5 及发送性能/搜索清理/Demo 手册全过（微信 37/37、Runtime 31/31），NL 建任务向导 4 阶段完成（2026-09-28，回归 402 passed）；待部署真机验收，灰度仍禁止（见回滚手册）。 | [设计](design/desktop-automation/edge-session-task-design.md) / Demo 手册（已删除） / [回滚手册](guides/deployment/edge-session-rollout.md) | — |
| 20260819-1126 | 母体 Agent 收敛（并入 AgentRunner 重构） | ✅ 已完成开发：agent.py 保留兼容壳，执行内核与运行时职责已拆分，后续遵守治理原则。 | [原则](system/agent-kernel-convergence-principles.md) | [完成记录](plans/plan-agent-runner-service.md) |
| 20260906-1101 | ✅ 用户行为审计日志 | 登录/登出/改密/管理后台增删改/普通用户关键动作全量留痕（user_behavior_logs 系统表，IP/UA/设备快照/token 指纹），满足安全审计与追责定位。 | [设计](system/user-behavior-audit-log-design.md) | — |
| 20260528-1533 | LLM 故障转移 | 提供商故障自动切换，多 Key 轮换与降级策略 | [设计](infrastructure/llm-failover-design.md) | — |
| 20260526-1053 | MCP Server | Model Context Protocol 服务器，支持外部工具集成 | [设计](guides/development/mcp_server.md) | — |
| 20260618-1140 | ✅ 主智能体系统提示词优化 | 重写 master_agent.md / subagent_base.md 为原则化结构，新增「文件交付规则」段统一约束"工具生成文件后必须用 cp 注册"。（设计与计划文档已于 2026-10-09 清理，现行提示词装配见架构 §3.2） | [架构 §3.2](system/agent-application-architecture-design.md#32-入口绑定子智能体与提示词装配现行实现) | — |
| 20260618-1052 | 系统核心表文档 | 数据库核心表用途与关系文档，覆盖用户/对话/渠道/知识库/数字员工/SaaS/Prompt 管理等 30+ 张系统表。2026-06-18 | [文档](system/database_system_table.md) | — |
| 20260618-1705 | 缓存使用情况文档 | 系统缓存使用全景文档，覆盖 Redis 缓存、内存缓存、数据库去重共 17 类缓存，含键模式、TTL、失效策略。2026-06-18 | [文档](system/cache_usage.md) | — |
| 20260618-1518 | 文件存储使用情况文档 | 系统文件存储全景文档，覆盖新旧双轨路径、文件命名规范、目录结构、清理策略。2026-06-18 | [文档](system/file_usage.md) | — |
| 20260629-1329 | 服务器部署现状文档 | 记录腾讯云服务器（124.222.3.254）当前部署架构：Nginx 反代 + 生产/测试双 Docker 容器 + PostgreSQL 单实例双库 + 腾讯云 Redis，含端口/目录速查、… | [文档](deploy/服务器部署现状.md) | — |
| 20260701-2009 | 三智能体开发流程规范 | 非平凡开发任务（新功能/Phase/多文件改动）的标准流程：开发智能体→测试智能体（独立测试+回归+启动安全检查）→CodeReview智能体（独立审查+修复必要问题）… | 原规范文档已清理；现行约定见 [AGENTS.md 开发流程](../AGENTS.md#开发流程) | — |
| 20260624-2005 | 会话内上下文压缩（中期记忆） | 解决单 session 长会话上下文爆 token 问题（web/微信客服/钉钉/飞书 全渠道通用）。 | [设计](infrastructure/memory/context_compression_design.md) / 调研（已清理） | 开发计划（已清理） |
| 20261215-1500 | 压缩模块 metadata TEXT 格式事故修复 | ✅ 已完成开发：tool 消息 metadata 字符串调 .get() 致压缩持续跳过、DeepSeek 缓存失效积分暴涨；统一在仓库/加载边界归一化 metadata 为 dict（见设计附录 C）。 | [设计附录 C](infrastructure/memory/context_compression_design.md) | — |
| 20260608-1610 | 租户数据迁移 | 跨数据库租户数据迁移（知识库 + 业务表），UUID 稳定标识符 + replace/merge 模式 + Excel 导出导入。2026-06-08。**功能已于 2026-11-10 删除**（前提失效：生产已迁至 243，跨库直连+共享存储不再成立）；后续个别租户迁移按 [迁移手册](guides/deployment/tenant-data-migration-manual.md) 人工执行 | [迁移手册](guides/deployment/tenant-data-migration-manual.md) | — |
| 20261110-1449 | 删除租户数据迁移功能 | 测试/生产同机前提随生产迁至 243 失效且数月未用，删除平台功能（后端 API+前端 tab+迁移脚本+单测）；新增迁移手册供后续 AI 按文档执行个别租户迁移。 | [迁移手册](guides/deployment/tenant-data-migration-manual.md) | — |
| 20260629-1354 | Gunicorn 多 Worker 定时任务单 Worker 执行 | Gunicorn 多 worker 部署下，scheduled_tasks 表内的定时任务会被每个 worker 重复触发。 | — | — |
| 20260602-1415 | ✅ Prompt 全生命周期管理 | 子智能体 Prompt 的版本化管理（编辑→提交版本→对比→回滚）+ 独立智能体管理页面 + 租户定制 Prompt（extra_md）DB 化。 | [设计](infrastructure/prompt-lifecycle-design.md) | 计划（已清理） |
| 20260428-1639 | 租户附件存储路径规范改造 | 把全项目 `storage/uploads/{tenant}/{user}/` 旧路径统一改造为 `storage/tenants/{tenant_id}/{scene}/` 新规范（依据 `.cla… | [规范](../.claude/rules/backend_dev.md) | — |
| 20260829-0831 | ✅ Agent 运行时安全加固 | 已落地定时调度租户隔离、请求上下文并发隔离与恢复、敏感错误脱敏、知识库对象级租户保护、观测成本闭环、核心结构守卫及工具副作用审计。 | [设计](system/agent-runtime-safety-hardening-design.md) / [工具审计](system/enterprise-agent-platform/tool-effect-inventory.md) | — |
| 20260831-1515 | ✅ Agent 运行时安全债收尾 | 2026-08-31 复核确认 `X-Tenant-Id` 验权（`d517e859`/`ec177152`）… | [核对与修复设计](system/agent-runtime-security-debt-closure-design.md) | — |
| 20260813-1328 | skill_ws 临时工作目录清理机制 | ✅ 已完成开发。修复技能执行工作目录 `skill_ws_*` 创建后永不清理的临时文件泄漏（每月堆积，2026-08-13 迁移核对时发现）。 | — | — |
| 20260721-1521 | 后台定时/轮询任务外置 | ✅ 已完成开发（待线上验证）。 | [独立后台运行时设计](infrastructure/background-runner-design.md) | — |
| 20260908-0945 | 容器化开发与自测环境 | ✅ 已完成开发，支持切换工作区并复用本地容器依赖。 | [说明](guides/development/local-dev-environments.md) | — |
| 20260602-1416 | 可观测性与质量保障 | 🔧 部分完成 | 分布式追踪 + LLM 质量评估 + 实时监控 + 结构化告警。 | [设计](infrastructure/observability-design.md) / [延伸设计](infrastructure/observability-channel-sessions-design.md) | 计划（已清理） |
| 20260901-1430 | 数据库增量升级脚本 YAML 化 | 🔧 部分完成 | 将 deploy/db_update.sql 全量哈希重跑机制改为 deploy/db_update.yaml + datetime 增量执行（last_datetime），免手动清理、… | [设计](system/database-db-update-incremental-design.md) | — |
| 20260905-1907 | 租户附件存储规范整改（第二阶段） | 🔧 部分完成 | 主上传链路整改后仍有 7 处违规写入；存量迁移已完成（测试 09-05 / 生产 09-07），遗留归档保留 30 天。 | — | [迁移方案](plans/plan-storage-legacy-migration.md) |
| 20261013-1330 | 日志统一改造 | ✅ 已完成开发，标准库日志统一转发至 Loguru。 | [日志规范](../.claude/rules/backend_dev.md#日志规范) | — |


## 系统功能

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|------|------|------|---------|---------|
| 20261207-1200 | 数据分析时间列被清洗清空修复 | ✅ 已完成开发（已合并 master，未部署）：原生时间列在值清洗时原样保留并补 8 例回归；c69a29b30。 | [复盘](incidents/data-analysis-datetime-column-wiped-20261207.md) | — |
| 20261205-1824 | 数据分析数据源导入流程优化（统一导入向导） | ✅ 已完成开发（已合并 master）：四步向导、批量审核入库、按字段说明推断；已在 agent3 部署验证。 | [设计](system/design-data-source-import-optimization-design.md) / [交互设计稿](prototypes/data-source-import/index.html) | [开发进度](system/design-data-source-import-optimization-design.md#开发进度) |
| 20261130-word-markdown | Word Markdown 原生渲染器 | ✅ 已完成开发，内建样式、参考样式提取及编号重启通过 Word 验收。 | [设计](tools/word/word_tool_design.md#13-markdown-转-word-原生渲染) | [计划](plans/plan-word-markdown-renderer.md) |
| 20261027-2100 | 引擎 Loop 内同步压缩（长任务上下文膨胀根治） | ⛔ 已停止（改动太大）：属共享引擎核心高风险改动，暂不推进；trace 曾实证 50 迭代 prompt 25.7k→181k 无压缩，现状维持 ContextAssembler 入口压缩+自适应预算。 | — | — |
| 20261109-1441 | 知识库文档禁用/启用 | ✅ 已完成开发，验收通过：documents 加 disabled 列，检索全入口过滤（收口点+模式B/C+数据分析），页面状态列+禁用/启用按钮；11 单测绿+201 回归绿。 | — | — |
| 20261104-1639 | 知识库多轮检索新鲜度与结果去重 | ✅ 已完成开发，验收通过：工具说明对照无差异，Web 与正式微信 KF 复验通过。 | [设计](system/knowledge-base/knowledge-search-freshness-design.md) | [计划](plans/plan-knowledge-search-freshness.md) |
| 20261022-1606 | 本地工具失败与原会话恢复闭环 | ✅ 已完成开发，验收通过：0.3.27 单调用归位接续与跨轮续读真机通过（累计 27 份），遗留 Phase 5/6 与业务验收随本验收闭环。 | [设计增量](system/agent-application-architecture-design.md#本地工具阻断与原会话恢复2026-10-22增量待实现)、[最小修复方案](design/recruiting/boss-overlay-heal-design.md#w4-原始日志核验后的最小修复方案2026-10-23) | [修复计划](plans/plan-runner-local-tool-recovery-lockup-fix.md) |
| 20261127-1715 | web_c 多端排队同步与会话文件清单按需检出 | ✅ 已完成开发，验收通过：web_c 同会话改为排队+跨端同步，补齐取消观测一致性；会话历史文件改清单注入+按需检出。 | — | [计划](plans/plan-webc-queue-and-session-file-checkout.md) |
| 20261207-1500 | web_c recap 推送与顾问二维码补齐 | ✅ 已完成开发待部署：轮后 recap 触发新增入口 C（finalizer 提交后），external_push/lead_refresh 支持 web_c（归属员工走渠道配置）；渠道配置新增 advisor_qr_file_id（send_advisor_qr 经 kf_config 同名键下发）。 | [设计](system/web-c-channel-design.md) | — |
| 20261127-0900 | 多端并发提问边缘场景修补（被取消端取代提示 + 历史附件跨执行重物化） | ✅ 已完成开发，验收通过：superseded 终态透出 cancel_reason，历史附件按 file_id 重物化，详见设计 §6.6。 | [设计](system/runner-interrupt-observability-design.md) | — |
| 20261125-1600 | Runner 中断执行可观测性（中断/取代 trace 投影 + 失败轮落库 + web_c 刷新接管） | ✅ 已完成开发，验收通过：中断误标「用户取消」改投影 interrupted；新消息取代在途执行投影 superseded + web_c 刷新接管，详见设计 §2/§6。 | [设计](system/runner-interrupt-observability-design.md) | — |
| 20261124-1600 | 租户环境变量按智能体隔离（external_push 串推修复） | ✅ 已完成开发，验收通过：去除「租户任意智能体兜底」，env 仅按智能体精确读取，未配置即放弃推送。 | — | — |
| 20261124-1359 | 连接中心 · 连接邮箱（个人与企业邮箱品牌快速连接） | ✅ 已完成开发，验收通过：个人邮箱配置搬入连接中心，QQ/163/腾讯/网易企业邮箱快速连接，旧「企业设置→租户邮箱」入口已删除。 | [设计](system/design-connect-mailbox-design.md) / [交互设计稿](prototypes/connect-mailbox/index.html) | [计划](plans/plan-connect-mailbox.md) |
| 20261117-1600 | 就业咨询智能体数据源同步（聊易就业+水城创业网） | ✅ 已完成开发，验收通过（P3 为管理员配置与验收无代码）：宏陶模式两 module 纯知识库路线，六分类映射、双层 run、PII 零同步、portal 开通。 | [调研](research/employment-agent-db-sync-research.md) | [计划](plans/plan-employment-kb-sync.md) |
| 20261110-1524 | 管理后台系统健康监控页面 | ✅ 已完成开发，验收通过：/portal/system-health 四组指标+AI 研判，Runner 告警已并入（设计 §11）。 | [设计](system/system-health-monitor-design.md) | — |
| 20261111-1100 | Runner 容量与轻重负载分离 | ⛔ 已停止（被 20261113-1000 重工具服务化取代）：已交付部分（轻重分离/槽内并发/看门狗验收、to_md 守门 P0 整改）已发布 agent2 生效；入队判型信号重构随池路由退役，后续演进并入 20261113-1000。 | [设计](system/runner-capacity-and-load-separation-design.md) | [开发计划](plans/plan-runner-capacity-load-separation.md) |
| 20261105-1902 | Runner 执行槽隔离与运行告警 | ⛔ 已停止（被 20261111-1100 轻重负载分离及其后续 20261113-1000 重工具服务化取代）：已交付部分（隔离性与告警达成）经 agent3 初验生效；排查发现的 3 个 P0（取消挂死/心跳锁误判/假异步）由后续轮次覆盖处置（假异步 2f15048e、中断误标已修复验收）。 | [设计](system/agent-application-architecture-design.md#10-runner-执行槽隔离与运行告警2026-11-05) | [计划](plans/plan-runner-execution-slot-isolation-and-alerts.md) |
| 20261127-1304 | 微信好友流程使用系统鼠标输入 | ✅ 已完成开发，保留坐标缓存和逐条关窗，真机只查通过。 | 设计（已删除） | [计划](plans/plan-weixin-agent-friend-requests.md#phase-6-好友流程使用-windows-系统鼠标输入) |
| 20261127-wecom-desktop-readiness | 企业微信插件交互桌面判定 | ✅ 已完成开发，企微 1.3.0 真机自动检查已就绪。 | [设计](design/wecom/wecom-cli-design.md#windows-交互桌面检查2026-11-27) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w33-企微交互桌面误判修复2026-11-27) |
| 20261126-1039 | 微信 Agent 批量提交好友申请 | ✅ 已完成开发，真机批次暴露的配对与回执问题已修，待新版验收。 | [设计](system/connection-center-design.md#批量提交好友申请) | [计划](plans/plan-weixin-agent-friend-requests.md) |
| 20261124-1012 | 微信 Agent 多群跟踪与近七天总结 | ✅ 已完成开发（已验收每日和站内通知），支持保存群聊、跨日总结、Markdown 摘要与批次回看。 | [设计](system/connection-center-design.md#多群跟踪与近七天总结) | [计划](plans/plan-weixin-agent-group-tracking.md) |
| 20261123-0850 | 连接中心微信 Agent | ✅ 已完成开发，支持手动群聊今日总结，待真机验收。 | [设计](system/connection-center-design.md#211-微信-agent) | [计划](plans/plan-weixin-agent.md) |
| 20261113-1443 | Runner 检查点恢复 | ✅ 已完成开发（待发版验收），按原检查点续跑并支持会话内补传及核对。 | [设计](system/agent-application-architecture-design.md#58-runner-按检查点继续执行2026-11-13已实现) | [开发计划](plans/plan-runner-server-skill-interruption-recovery.md) |
| 20261109-1440 | 任务计划提示词展示与管理对话中断 | ✅ 已完成开发。隐藏计划提示词，修复列表和详情查询导致的对话中断。 | [设计](system/scheduled-task-runner-refactor-design.md) | — |
| 20261106-1010 | 定时任务结果免登录链接 | ✅ 已完成开发；免登录结果页与三渠道链接通过本地验证，agent2 验收待授权。 | [设计](system/design-task-result-share-link.md) | [计划](plans/plan-task-result-share-link.md) |
| 20261028-1600 | 通知规则引擎（留资业务通知 + 通知配置统一） | ✅ 已完成：规则层按租户规则展开事件通知，收编留资旧邮件与管理员通知，「通知规则」页面 + 客服账号级粒度 + 定时任务通知接入（scheduled.task）；10-30/11-02 修复与扩展均已落地。 | [设计](system/notification-rule-engine-design.md) | — |
| 20261027-1600 | 定时任务重构（Runner 化） | ✅ 已完成开发；6 Phase 完成、agent2 浏览器 E2E 10/10、附件下载修复验证通过，生产部署待授权；过程计划文档已清理。 | [设计](system/scheduled-task-runner-refactor-design.md) | — |
| 20261026-1520 | analyze_data 缺 table_id 按表名容错解析 | ✅ 已完成并部署：缺 ID 带表名线索时在调用方可见范围内精确解析，多/零命中显式失败（98ea4ca98），52 单测+137 回归绿。 | — | — |
| 20261026-1340 | 数字员工实例用户授权口径修复（PROFILE_FORBIDDEN 403） | ✅ 已完成并部署：权限查询改实例 ID 或 base ID 任一命中（1e7261c29），14 集成用例全绿。 | [复盘](incidents/tenant-instance-agent-403-incident-20261026.md) | — |
| 20261026-1530 | 定时任务一次性提醒修复与渠道尽力投递 | ⛔ 已取消（随 Runner 化删除）：once 校验与 wecom_kf 尽力投递随旧实现整体删除，功能未上线、无存量数据。 | — | [巡检报告 P1-1](audit/log-error-review-20261026.md) |
| 20261022-2130 | 系统内置回复风格导出/导入（跨环境迁移） | ✅ 已完成并部署：平台管理端系统风格全量导出/导入，冲突选新版本/跳过，导入后热更新（e6498e98）。 | — | — |
| 20261022-2100 | 自定义数字员工配置导出/导入（跨环境迁移） | ✅ 已完成并部署：管理后台导出/导入带版本头 JSON，冲突 409 选覆盖/另存，凭证与环境变量值不随文件导出（bb0962a26）。 | — | — |
| 20261022-1956 | Agent 通用持久化休眠与自动唤醒 | ✅ 已完成开发：DeepSeek空思考字段恢复修复，独测及CR通过，未部署。 | [设计](system/agent-runner-durable-sleep-design.md) | [开发计划](plans/plan-agent-runner-durable-sleep.md) |
| 20261107-1245 | Web 持续任务创建入口 | ✅ 已完成开发；双入口可创建持续任务，待部署验收。 | [原设计§13](system/agent-runner-durable-sleep-design.md#13-web-持续任务创建入口2026-11-07) | [原计划§19](plans/plan-agent-runner-durable-sleep.md#19-web-持续任务创建入口2026-11-07) |
| 20261031-1800 | BOSS普通物理输入解除widget依赖 | ✅ 已完成开发；本机导航/筛选/读简历通过，搜索修复另见对应条目，未部署。 | [原设计§10.11](design/recruiting/boss-resume-assistant-native-cdp-design.md#1011-解除物理输入对-legacy-widget-的依赖2026-10-31) / [复盘](incidents/boss-agent2-widget-stuck-hidden-20261030.md) | — |
| 20261016-1202 | 数字员工配置收敛：recap/工具技能带入锁定 | ✅ 已完成并部署：recap/工具按技能依赖实时推导锁定，取消勾选自动回删，保存时校验任务名与 when（631907030）。 | — | — |
| 20261014-1645 | 租户自助复制/定制数字员工 | ✅ 已完成并部署：副本实例 4 类字段覆盖 + 模板/知识栏目克隆，recap/文档按父定义解析，卡片含删除校验（2c12f1ff6 等）。 | [设计](system/tenant-agent-instance-design.md) | — |
| 20261012-1544 | trace 观测 span 计时精确化 | ✅ 已完成开发（提交与部署待授权）：span 改用引擎侧墙钟计时并立即闭合，失败 LLM 与恢复路径补 span；历史数据不回填。 | — | [开发计划](plans/traceobs-timing-precision.md) |
| 20261010-1930 | 租户管理员通知（计费提醒 / 反滥用告警） | ✅ 已完成：站内信恒开兜底 + 外发渠道四选一，三事件（credit_low/tenant_expiry/abuse.rule_triggered），管理员逐人展开 + 租户级外发目标；启用需 notifications.tenant_events_enabled=true。 | [设计](system/tenant-admin-notification-design.md) | — |
| 20261010-1642 | 系统级防滥用与限额 | ✅ Phase 1 已完成并通过测试：abuse 两表 + anti_abuse 引擎 + 定时扫描 + 站内信通知 + 渠道停用拦截 + 防滥用中心页；Phase 2 Runner 链路统一拦截点取消不做。 | [设计](system/saas/anti-abuse-policy-design.md) | — |
| 20261010-1638 | 统一通知基础设施与 Web 推送 | ✅ 已完成开发：统一通知底座与Web推送通过内外部终审，真实到达待环境验收。 | [统一设计](system/notification-infrastructure-design.md) / [Web设计](system/web-task-push-notification-design.md) | [开发计划](plans/plan-web-task-push-notification.md) |
| 20260918-2045 | Redis 夜间巡检任务（生产专用） | ✅ 已完成开发：background_runner 调度器每日 00:30 巡检 Redis——内存水位（600MB 警告/800MB 严重）、碎片率（仅 used>100MB 判）、AOF 写入/重写状态、键淘汰、连接数、无 TTL 键抽样（上限 1000，超 200 疑似泄漏），「[Redis巡检]」前缀进主日志（1 条 INFO 汇总 + 越界 WARNING/ERROR）；REDIS_INSPECTION_ENABLED 门控默认关。2026-10-10 agent2 容器内对腾讯云托管 Redis 实跑验证通过（INFO 汇总 + 告警格式正确，顺带发现测试 Redis evicted=4599 真实告警）；生产 .env 已开启待重启生效（属部署事项，不影响任务关闭）。 | — | — |
| 20260930-1520 | 上下文压缩可观测性与计费改造 | ✅ 已完成开发：span usage/cost 透传 + 自适应摘要预算 + 50:1 经济性闸门（commit f947812f，2026-09-30）；2026-10-10 agent2 容器内全链路真机验证（check_threshold→compress_now→事件→TraceCollector）：压缩 LLM 真实用量透传 pt=24072/ct=175/cached=256，obs_spans.cost=3.66（tr_425af2359ea247a7，修复前恒 0），chat_records 独立计费 rec_713be10fa46f（background_llm，租户归属正确）。生产 agent1 部署 ≥f947812f 后生产 span 自然有值。 | — | — |
| 20260831-1508 | Agent 用户可见中间消息（verbose） | ✅ 已完成开发（2026-10-09 收口）：长任务确定性等待提示（每轮一条、策略文案、渠道限流预留 final 额度）；2026-09-01 全局默认启用并随正式环境发布运行，旧 waiting_indicator 机制已移除；设计已并入 AgentRunner 架构 §6.4。 | [架构 §6.4](system/agent-application-architecture-design.md#64-用户可见中间消息verbose) | — |
| 20261009-2100 | verbose 收口与 agent 过时文档二轮清理 | ✅ 已完成：verbose 条目收口移档；删除 9 份已实现/被超越的 agent 相关设计（verbose 设计与 runbook、master-subagent、chat-interrupt、scheduled-task、prompt 目录、提示词优化计划），有用部分并入 AgentRunner 架构 §3.2/§6.4。 | — | — |
| 20260921-1100 | 宏陶商城产品知识库同步（hongtao_shop 专用模块） | ✅ 已完成开发：宏陶专用模块拉取产品/帖子 + VL 描述 + 结构化正文入知识库（raw_payload 存原始记录），2026-10-09 验收通过。 | [设计](system/hongtao-shop/hongtao-shop-kb-design.md) | — |
| 20261001-1849 | Agent/AgentRunner 重构及独立服务 | ✅ 已完成开发：内核与独立服务、Web 接入已完成；后续渠道接入另行跟踪。 | [设计](system/agent-application-architecture-design.md) | [计划](plans/plan-agent-runner-service.md) |
| 20260918-2010 | 用户取消请求的 trace 标记与历史可见性 | ✅ 已完成开发（待部署）。触发：线上 tr_30005ad7dd284b3e 排查发现用户取消后 trace 落库 completed 且 output 为空、取消轮次消息不落库（历史页整轮消失）。改动：①agent 两条取消路径（cancel_check 命中 yield cancelled 事件 / CancelledError 穿透包装层）均标记 trace status=cancelled + termination_reason=user_cancelled；②Web SSE 取消轮次落库 user+assistant 消息并打 metadata.cancelled=true（不落 tool 序列防悬空 tool_calls）；③前端停止按钮加 confirm；④历史消息渲染"用户已取消本轮回复"徽章；⑤追踪页（TraceBrowser/TraceDetail/SessionTraces）状态文案改"用户取消"+warning 色。开发+单测（5 用例）+独立验证完成，待部署。 | — | — |
| 20260901-1358 | 客户端计费统一接入（boss cli / 协会采集 / 未来客户端三模式） | ✅ 已完成开发。 | [设计](design/billing/client-billing-integration-design.md) | — |
| 20260922-0920 | 知识库文档元数据查看 | ✅ 已完成开发（开发+独立测试+审查，待部署）。文档操作列新增「详情」弹窗查看 documents.metadata：溯源/易变字段键值展示、raw_payload 折叠 JSON；新增 GET /documents/{id} 详情接口（按需拉取，租户隔离与 chunks 同口径）。 | [设计](system/knowledge-base/doc-metadata-view-design.md) | — |
| 20260918-2031 | 生产主日志 WARNING 审计（09-16~09-18） | ✅ 全部完成。3 天 119 条 WARNING 聚合 8 类全部收口：#1 deepseek-flash 部署时差噪音、#3 丢弃预览加长 500 字符（含完整 ASR 文本）、#4 sanitizer 降级 INFO + source 来源标签（8 入口）、#6 Redis DNS 降级三层防御（compose 健康依赖 + 启动重试 + 恢复清残留）、#7 ASR 400 根因为免费试用过期（渠道侧 WARNING 降级 INFO）、#2/#5/#8 人工核对/观察；另 agent_update.sh 发版不再连带重启 redis、Redis 夜间巡检任务（每日 00:30）上线。 | — | — |
| 20260922-1855 | 生产与测试环境 WARNING 审计（09-20~09-22） | ✅ 整体完成。生产 232 条 / 测试 79 条聚合收口：P2 Reply style not found 根因查明——生产 reply_styles 表被直连 SQL 两次清空（来源未归因），已从 09-15 备份恢复 4 个系统风格 + reply_styles_audit 审计触发器观察点上线（应用侧数量下降告警待部署）；其余类别经用户评估不重要 ⏸ 暂不处理（复发再查）；0918 一揽子开发项仍未部署，部署后剩余噪音将消失。 | — | [审计报告](audit/log-warning-audit-20260922.md) |
| 20260918-2106 | 测试环境主日志 WARNING 审计（09-16~09-18） | ✅ 全部完成。测试机 254 三天 4840 条 WARNING 聚合 15 类全部收口：#1 显示名重复告警删除（属正常设计，根除 95.6% 刷屏，63248ed6）、#9 deepseek-flash 未配单价复核为配置时差零复发、#12 max iterations 升级 ERROR；余类不重要不处理或属正常业务日志。 | — | — |
| 20260918-2200 | 租户类型（真实/测试）与平台统计口径改造 | ✅ 全部完成（开发+独立测试+CodeReview，待部署）。tenants 加 tenant_type（real/test，存量默认 test）+ 前后端 TenantType 枚举；/portal/token-usage 汇总只算真实租户（明细保留全部+类型徽章）；/portal/recharge 头部新增总充值金额汇总（真实租户、排除赠送）+「赠送金额」勾选（is_gift，积分照常入余额但不计入汇总，租户前台显示赠送徽章）；租户管理列表/表单支持类型字段。口径实时判断不影响审计数据；PLATFORM_USAGE 缓存 key 升 v2；租户类型变更主动失效月度缓存。上线后需管理员把生产真实租户标为 real（运营动作）。 | — | — |
| 20260916-2300 | 租户 API 接口文档通用模板（${APP_ID} 环境变量渲染） | ✅ 已完成并上生产：新租户开通免上传接口文档——通用模板 `configs/api_doc_templates/{skill}.md`（按技能基础名命名，具备对应技能的智能体适用），${APP_ID} 占位符加载期按租户环境变量（subagent 精确 → 租户级兜底）渲染，凭证类占位符由 http_api 运行时替换防泄漏；租户上传文档优先级最高；推送/对话 skill/SSO 三入口接入。设计点已并入总体架构文档核心组件节。 | [架构文档](../.claude/rules/architecture.md) | — |
| 20260810-2104 | 第一方 CLI / MCP Provider 架构规范 | ✅ 已完成：规范文档确定并被三个落地实例验证（BOSS CLI 首个参考实现、weixin-cli、wecom-cli），Runtime 插件宿主复用其 Provider 契约。 | [规范](system/first-party-cli-mcp-provider-standard.md) | — |
| 20260823-2057 | 租户间知识库共享 | ✅ 已完成开发。平台管理员两步配置实现知识库跨租户共享（A 租户知识库共享给 B 租户，B 数字员工检索时本租户+共享库合并检索）。 | [设计](system/knowledge-base/tenant-knowledge-sharing-design.md) | — |
| 20260710-2043 | 图片资产全链路承载能力（Phase 0+1+2） | **系统级横切能力**：定义图片资产（Image Asset）从来源/注册/寻址/嵌入/渲染的统一规范。 | [设计](system/image-asset-pipeline-design.md) · [主计划](plans/plan-image-asset-pipeline.md) · [Phase 3 计划](plans/plan-image-asset-pipeline-phase3.md) | — |
| 20260522-2147 | 记忆系统 | 短期记忆（滑动窗口）+ 长期记忆（摘要压缩），会话上下文管理 | [设计](infrastructure/memory/memory_design.md) | — |
| 20260526-1904 | 回复风格系统 | 可配置回复风格，不同场景的语气和格式控制 | [设计 v2](system/design-reply-style-management.md) | — |
| 20260526-1709 | 对话体验优化 | SSE 流式输出优化、消息渲染改进、交互体验提升 | —（文档已删除） | — |
| 20260709-1230 | Skill 版本化触发重载 | 会话中已加载过的 skill，当 SKILL.md frontmatter `version` 提升后，强制 LLM 重新 `use_skill` 获取最新指南。 | — | — |
| 20260706-1205 | Redis 缓存管理页 | 平台管理后台新增「Redis 缓存」页面，供平台管理员枚举、查看、搜索、删除 Redis 键值。 | [设计](system/design-redis-cache-admin.md) | — |
| 20260710-1632 | 短信验证码 skill | ✅ 已完成开发。新增 `src/skills/sms-verification-1.0.0/` 供智能体调用，复用 `src/sms/` 通道和 `send_sms_code`/`verify_sms_code` 底层逻辑。 | — | — |
| 20260717-0916 | 技能白名单简化（三层->两层） | ✅ 已完成开发。 | — | — |
| 20260729-1613 | 工作成果记录 | ✅ 已完成开发。沉淀子智能体产生的重要工作成果（生成文件、完成业务操作、给出决策建议）到 `work_outcomes` 表，租户前台新增"工作成果"菜单。 | [设计](system/work-outcome-record-design.md) | — |
| 20260911-2042 | chat_lite 计费模型错配 | ✅ 已完成开发。11 处小任务调用点 chat_lite 与计费模型错配（多收租户）：交互型改走 chat_no_thinking 对齐实际消耗模型；已完成待部署。 | [已知问题记录](plans/chat-lite-billing-model-mismatch.md) | — |
| 20260902-2228 | 彻底移除 demo 模式与 SAAS_ENABLED 开关 | ✅ 已完成开发。demo 模式（`DEMO_ENABLED`/`VITE_DEMO_ENABLED` 控制）已无人使用且与租户模式并存造成大量死分支；系统定位即 SaaS 平台。 | — | — |
| 20260602-1417 | 知识库能力增强 | 🔧 已完成开发 | 知识库能力增强分期：文档级权限/检索日志（P1）、Rerank/改写/质量评估（P2）；分类树形化、批量移动、搜索跟随分类已上线。 | [设计](system/knowledge-base/knowledge-base-enhancement-design.md) | [计划](system/knowledge-base/knowledge-base-dev-plan.md) |
| 20260908-2229 | 外部系统入口（SSO 打开第三方系统） | ✅ 已完成：连接中心「外部系统」入口 + SSO 通用契约（direct_url/ticket_redirect/token_param）打开第三方系统。 | [方案](system/external-system-entry-design.md) | — |
| 20260908-1606 | 知识库 Excel 行级分块（表头注入 + 格式前置判定） | 🔧 已完成开发 | 上传 Excel 时按「一行数据 = 一个 chunk」分块，表头字段名注入每个数据行 chunk（键值对形式），使单个商品/记录可独立命中检索。 | [设计](system/knowledge-base/excel-row-chunking-design.md) | — |
| 20260716-2107 | 租户积分充值与计费 | 🔧 已完成开发 | 预付费积分（credit）充值 + 对话消耗积分 + 余额报警 + 账单查询。 | [设计+计划](system/saas/tenant-credit-billing-design.md) / [LLM 计费接入设计](system/saas/llm-billing-integration-design.md) | — |
| 20260730-1649 | 连接中心 | 🔧 已完成开发 | 租户前台新增「连接中心」一级菜单（`/t/:tenant_id/connections`），单页面 4 Tab：API 配置 / 环境变量 / 内置连接器 / 自定义连接器。 | [设计](system/connection-center-design.md) | — |

## 数字员工 / 子智能体

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20261218-1018 | BOSS 简历库按账号可见 | ✅ 已完成开发，管理员全量可见，普通账号仅见本人简历；2026-12-21 合并 master，待部署验证。 | — | [计划](plans/plan-recruiting-resume-library-visibility.md) |
| 20261215-1401 | BOSS 开启后全量跟进 | ✅ 已完成开发，所有模式按开启后成功招呼时间跟进 24 小时，已有结果即退出。 | [设计](design/recruiting/resume-job-matching-design.md#54-boss-主动招呼批量轮询) | [计划](plans/desktop-automation/plan-boss-greeting-poll.md) |
| 20261215-1319 | BOSS 交换联系方式确认与回执 | ✅ 已完成开发，修正电话和微信的遮挡判断、二次确认和申请去重。 | [设计](design/recruiting/resume-job-matching-design.md#53-boss-招呼后回复与联系方式交换) | [计划](plans/desktop-automation/plan-boss-greeting-poll.md) |
| 20261215-1042 | BOSS 主动招呼批量轮询 | ✅ 已完成开发，按主动招呼时间和角标批量跟进，后台配置时限、频率与渠道。 | [设计](design/recruiting/resume-job-matching-design.md#54-boss-主动招呼批量轮询) | [计划](plans/desktop-automation/plan-boss-greeting-poll.md) |
| 20261215-1013 | BOSS 招呼后回复与联系方式交换 | ✅ 已完成开发，按简历记录招呼与回复，分别跟踪电话和微信交换请求。 | [设计](design/recruiting/resume-job-matching-design.md#53-boss-招呼后回复与联系方式交换) | [计划](plans/desktop-automation/plan-boss-greeting-followup.md) |
| 20261215-0934 | BOSS 年龄与活跃度普通筛选 | ✅ 已完成开发，年龄上下限移至普通筛选，按姓名旁活跃度多选匹配，支持在线。 | [设计](design/recruiting/resume-job-matching-design.md#22-boss-卡片普通筛选) | [计划](plans/desktop-automation/plan-boss-card-activity-filter.md) |
| 20261214-1450 | BOSS 岗位按评分打招呼 | ✅ 已完成开发，按段筛选后在推荐列表按合格分数降序打招呼，默认每段筛 20 份选 5 人。 | [设计](design/recruiting/resume-job-matching-design.md#52-boss-岗位打招呼方式与按分数排序) / [调研](research/boss-ranked-greeting-20261214.md) | [计划](plans/desktop-automation/plan-boss-ranked-greeting.md) |
| 20261201-2256 | 数据分析关系数据库接入 | ✅ 已完成开发，PostgreSQL 与 MySQL 真库交测通过。 | [设计](subagent/data-analysis/data-analysis-subagent-design.md) / [审计](audit/data-analysis-relational-readiness.md) | [计划](plans/plan-data-analysis-relational-readiness.md) |
| 20261123-1700 | 数据源 Excel 上传格式校验与规范化 | ✅ 已完成开发，验收通过：结构三档校验+值级确定性清洗（纯 openpyxl 无 LLM），规范化持久化 _n 派生文件，data_analyzer 结构链路零改动；49 新单测+304 回归绿。 | [设计](subagent/data-analysis/excel-upload-validation-design.md) | — |
| 20261119-1501 | b2b-lead-research 上游 v1.1.0 合并（国内社媒渠道 + 澄清范围 + 脱敏） | ✅ 已完成开发，验收通过：新增国内社媒 7 渠道+brief 渠道范围澄清+脱敏上游信息；不引入 pack_tools/outreach-pack 文件契约；78 单测绿+前端构建过。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261203-1400 | b2b-lead-research 上游 v1.2.0 合并（四层寻人漏斗 + 电话分类 phone_type） | ✅ 已完成开发：新增 decision-maker-playbook（官网定人→按姓名逐层外查）；lead_db.py sms/call 坐标 phone_type 推断入库（contact_channels 加列，db_update 登记）；email_deobfuscate BAD_DOMAINS 精确匹配修复；不引入 batch_delegate/pack_tools 文件契约；83 单测绿。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261117-1213 | travel-consultant 对接 qbweb3.1 推送 | ✅ 已完成开发，验收通过：挂 pre-sales-api 技能与 http_api 等工具，开启 external_push/lead_refresh 轮后推送。 | — | — |
| 20261116-2200 | Excel 模板复刻（excel-layout-clone 技能移植） | ✅ 已完成开发，验收通过：移植 v1.0.0 并合并上游 v1.1.0（aab1edce）；样式/宏/透视按字节保留+板式指纹验收+hash 缓存复用；补丁 3 处；8 单测绿，负载 light 不接入 heavy_tools。 | — | — |
| 20261116-1600 | 样版板式复刻（doc-layout-clone 技能移植） | ✅ 已完成开发，验收通过：移植并合并上游至 1.5.0（最高铁律「模板≠内容来源」+ask_user 选项问答+来源审计+残留扫描），我方补丁全保留；18 单测绿。 | — | — |
| 20261112-1620 | AI投标助手扩容（bid-opportunity-evaluator 技能移植 + 子智能体改造） | ✅ 已完成开发，验收通过：四步法投标可行性评估（规则化 0 模型调用，light）+ai-bid-assistant 两阶段分流；7 单测绿+容器冒烟。 | — | — |
| 20261112-1230 | b2b-lead-gen 上游拆分同步（挖掘/发送双技能） | ✅ 已完成开发，验收通过：拆分 b2b-lead-research+b2b-email-sender 双技能共享 DB 八表，删旧 ai-lead-gen；前端综述弹框+渠道列；136 单测绿。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261111-0945 | 项目进度管家（project-progress-tracker 技能移植 + 薄壳子智能体） | ✅ 已完成开发，验收通过：移植 v1.2.0（多源归集→三态研判→离线看板→增量闭环）+薄壳子智能体（1608eda6）；9 单测绿。 | — | — |
| 20261110-2030 | 采购比价助手（quote-price-comparison 技能移植 + 薄壳子智能体） | ✅ 已完成开发，验收通过：合并上游至 v1.2.2（金额守恒换算+run_pipeline+Word 摘要+Noto Sans SC 字体统一）；零补丁，13 单测绿。 | — | — |
| 20261110-1440 | AI标书助手（bid-doc-generator 技能移植 + 薄壳子智能体） | ✅ 已完成开发，验收通过：移植+薄壳，兰香园测试包对齐上游，v1.0.2 增轮次预算纪律；10 单测绿。 | [测试基准与实测记录](../tests/fixtures/bid_doc_lxy/README.md) | — |
| 20261110-1200 | AI获客联系人手机号放开（扩展提示词开关 + 掩码显码审计） | ✅ 已完成开发，验收通过：租户扩展提示词可放开手机号，服务端掩码+点击显码落 user_behavior_logs 审计；12 单测绿。 | — | — |
| 20261110-1100 | 供应商资质审查（技能移植 + 薄壳子智能体） | ✅ 已完成开发，验收通过：移植 supplier-qualification-review v1.1.0（四阶段：视觉抽取→真实性审查→外部核查→两份 Word 交付）+薄壳；REG_DEPT 错标修正；8 单测绿。 | — | — |
| 20261212-0847 | BOSS 简历读取与输入优化 | ✅ 已完成开发。第三阶段完成首开、分段与拼接修复，交付 1.2.7 本地验收包。 | [设计](system/boss-resume-read-speedup-design.md) / [输入](design/recruiting/boss-resume-assistant-native-cdp-design.md) | [计划](plans/plan-boss-resume-read-speedup.md) |
| 20261110-1003 | BOSS 简历读取链路提速（一期：等待参数与校验精简） | ✅ 已完成开发，验收通过：等待参数 jitter+轮询收紧+首段后快照校验精简（0.3.30 试用包）；快照算法升级与评分并行化留二期。 | [设计](system/boss-resume-read-speedup-design.md) | [计划](plans/plan-boss-resume-read-speedup.md) |
| 20261109-1603 | 租户数字员工 LLM 提供者定制（移植管理后台配置+租户级开关） | ✅ 已完成开发，验收通过：定制弹框支持指定 LLM 提供者与 Model 覆盖+平台后台「允许修改LLM提供者」租户开关（fail-closed）。 | — | — |
| 20261108-1110 | AI获客邮件打开追踪（D 项：/api/track 端点） | ✅ 已完成开发，验收通过：像素打点+/api/track/opens 游标回拉+定时合并回写 opens_at/open_count；6 新单测，84 回归绿。 | [方案](plans/plan-ai-lead-gen-open-tracking.md) | — |
| 20261108-1100 | AI获客上游 b2b-lead-gen v3.3.11 同步合并 | ✅ 已完成开发，验收通过：合并 11 版升级至技能 v1.1.0（SMTP 自愈/限流整批停发/邮箱反混淆/去预热分档）；98 单测绿。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261107-0930 | AI合同助手（contract-generator 技能移植） | ✅ 已完成开发，验收通过：移植四步合同生成工作流+ai-contract-assistant 子智能体，模板四渠道、取价走 knowledge_base_search；6 单测绿。 | [设计](subagent/ai-contract-assistant/ai-contract-assistant-design.md) | — |
| 20261020-1003 | 数据分析数据表按智能体配置 | ✅ 已完成开发，验收通过：六项复审修复通过，真实 PostgreSQL 验证完成。 | [设计](subagent/data-analysis/data-analysis-subagent-design.md) | [计划](plans/plan-data-analysis-agent-scope.md) |
| 20261013-2102 | 自动填表智能体 | ✅ 已完成开发，验收通过：form-filling-api 技能+auto-form-filler 子智能体（手机号三档验证+委托登录+回显确认）+短信计费（AID_* fail-closed）；customer-followup 智能体已下线。 | [设计](subagent/auto-form-filler/auto-form-filling-agent-design.md) | — |
| 20261112-1500 | 子智能体思考模式排查与批量关闭（enable_thinking） | ⛔ 已停止（关闭思考后 LLM 能力退化严重）：同日 trace 实测证伪省积分结论（轮次方差大于开关收益）且分册规划退化丢文件（12->5），4 个已关闭项当天全部回退为 provider 默认（思考开启），配置机制保留、候选清单冻结。 | [排查清单](audit/enable-thinking-review-20261112.md) | — |
| 20261110-0916 | 提示词直达生效与一键回退 | ✅ 已完成开发；独测/CR/独立评审修复通过，合并 master，待部署宏陶场景真机验收。 | [设计](system/prompt-direct-delivery-rollback-design.md) | [计划](plans/plan-prompt-direct-delivery-rollback.md) |
| 20260729-1434 | AI 批量视频内容生产系统 | ⛔ 已停止（我方系统生产视频成本太高，没有竞争力）：抽卡式短视频批量生成方案多轮迭代（v0.4 回归本质）后放弃；调研/PRD/MVP 设计等文档留档。 | [调研](research/ai-video-production-research.md) / [PRD](system/content-production/ai-video-production-prd.md) / [MVP设计](system/content-production/mvp-design.md) | — |
| 20260807-2214 | 视频创作智能体 Phase 1 | 会话化视频创作、素材库/视频库/提示词库、计费，已全量落地 | [计划](plans/plan-video-agent-phase1.md) | — |
| 20261014-boss-resume-recovery | BOSS 续筛评分与故障恢复 | ✅ 已完成开发；存量未知受管资源闭环通过独立验证，不要求Windows重启，未部署。 | [设计](system/agent-application-architecture-design.md#56-本地调用对账与同会话结束等待2026-10-20增量) / [复盘](incidents/recruiting-runtime-filter-timeout-and-resume-blocked-20261020.md) | — |
| 20261030-1213 | AI获客交互改造：问卷瘦身 + 去邮件预览直接发送 | ✅ 已完成并部署：问卷只必问地域+行业、去预览直接发送、统一大白话汇报口径（ce5a0ec3c），57 单测绿。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261028-2200 | AI获客业务数据页面（5 个只读列表页） | ✅ 已完成并部署：五表 5 个只读列表页，8 端点强制租户过滤、正文仅预览，集成测试 28 passed。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261027-1800 | 获客检索百度风控治理：151 办公网代理通道 + 检索链路四项加固 | ✅ 已完成并部署：151 tinyproxy 代理 + cookie 预热 + 路径加固 + 检索纪律（5a329a494）；Loop 内压缩另立 20261027-2100。 | [trace 分析会话记录](subagent/ai-lead-gen/) | — |
| 20261027-1641 | AI报价智能体（知识库报价） | ✅ 已完成并部署：移植 quotation-pricing 技能 + 新建 AI报价 子智能体（spec PDF→清单→知识库填价），11 单测绿。 | [设计](subagent/ai-quotation/ai-quotation-agent-design.md) | — |
| 20261026-1551 | AI获客智能体（B2B 邮件获客） | ✅ 已完成并部署：b2b-lead-gen 移植为 ai-lead-gen（五表+发送+租户邮箱+web-search-pro 检索+定时编排与回复监控，4672dd93）；trade-specialist 已下线。 | [设计](subagent/ai-lead-gen/ai-lead-gen-agent-design.md) | — |
| 20261013-1618 | 职位VIP筛选与BOSS权益识别 | ✅ 已完成开发；配置分组、权益门禁与18项VIP组合真机验收通过。 | — | [开发计划](plans/desktop-automation/plan-boss-job-vip-entitlements.md) |
| 20261013-1918 | BOSS筛选结果与推荐边界 | ✅ 已完成开发；排除补充推荐并返回无匹配，独立验证及真机只读验收通过。 | — | [计划](plans/desktop-automation/plan-boss-filter-result-boundary.md) |
| 20261013-2023 | BOSS头像下方VIP徽标识别 | ✅ 已完成开发；跨iframe徽标自动识别，独立验证及真机VIP只读验收通过。 | — | [计划](plans/desktop-automation/plan-boss-avatar-vip-marker.md) |
| 20261013-2113 | BOSS筛选打招呼模式选择 | ✅ 已完成开发；默认人工审核名单，详情即时打招呼需显式启用，独立验证通过。 | — | [计划](plans/desktop-automation/plan-boss-greet-mode-opt-in.md) |
| 20261013-2308 | BOSS已加载候选人直接定位 | ✅ 已完成开发；定位、发送与幂等真机通过，用户豁免重名真机验收，未部署。 | — | [计划](plans/desktop-automation/plan-boss-loaded-candidate-navigation.md) |
| 20260910-1259 | 留资线索动态刷新（lead_refresh） | ✅ 已完成并部署：Phase 1 意向度/需求分条/人工归属 + Phase 2 external_push_human 人工期推送 + 对接外部 CRM 租户守卫（f007b3580/e73f3ab2a）。 | [设计](subagent/pre-sales/lead-capture-refresh-design.md) | — |
| 20260908-1431 | 桌面 CLI 无人值守自动任务底座＋微信营销首场景 | ✅ 已完成开发并真机验收（P0–P5 交付；2026-10-11 确认真机验证通过）：中立底座（调度/账本/许可/journal/桌面锁/effect/phase）+ 微信固定内容场景（工作台/触发/素材/webhook）；P0–P5 过程记录已注销，协议与算法细节并入底座设计。与端侧会话任务（20260912-2313）共用底座。 | [底座设计](design/desktop-automation/desktop-cli-automation-design.md) / [场景设计](design/weixin/weixin-marketing-automation-design.md) | [灰度发布与回滚手册](guides/deployment/weixin-marketing-rollout.md) |
| 20261011-boss-screening | BOSS 简历数量选择与连续筛选 | ✅ 已完成开发（Windows真机验收通过） | — | [开发计划](plans/desktop-automation/plan-boss-screening-continuation.md) |
| 20261011-1456 | BOSS 筛选面板适配与详情页打分即打招呼 | ✅ 已完成开发 | VIP 弹窗滚动适配+操作性能埋点（2026-09-28 交付）与详情页三件套 boss_open_detail/boss_greet_detail/boss_close_detail 主路径切换（2026-09-28 真机闭环）；两份过程计划已注销，遗留 VIP 真机验证与详情页两项加固转入[续筛计划](plans/desktop-automation/plan-boss-screening-continuation.md) | — | — |
| 20260914-1300 | SubagentRegistry 按 agent_id 为 key + 前端展示 agent_id | ✅ 已完成开发：修复同名数字员工互相覆盖消失的生产事故（commit fbbbd057，2026-09-14）——registry/loader/agent/权限检查改按 dir_name（agent_id）为 key，显示名仅展示允许重名；前端 DigitalEmployeeManager / MyDigitalEmployees / TenantMgmt 同步展示 agent_id；新增 110 行 DB override 单测。事故当日修复上线，生产运行稳定；2026-10-10 agent2 容器内复核 14 个子智能体 key==dir_name 不变式全部成立。 | — | — |
| 20260929-1530 | spec-to-quotation-list 升级 2.0.0：分阶段交互确认门（合并 workbuddy v3.1.0） | ✅ 已完成开发。依第三方 workbuddy v3.1.0 技能包升级：新增两个确认门（生成前先与用户确认「空间」与「大类」清单，确认结果落盘 confirmed_structure.json，生成器 --structure 约束）、items.json 数据模型改为 items[] + space/theme/category 三维度数据驱动、global_themes 跨空间合并大类、非产品条目（供应商名录）不进主表；新增 discover_structure.py 扫描提案脚本。保留我方增强：--size-budget-mb（移植到数据驱动生成器）、merge_items.py（适配新格式 + code/维度/参数引用硬校验）、validate 跳过非报价工作簿。修复第三方 bug：global_themes 大类被 themes 白名单误过滤。新增通用控制工具 present_options（选项卡片：web 端点按钮、渠道端打字回数字，复用前端 quickOptions 机制零前端改动）。技能目录升为 spec-to-quotation-list-2.0.0，SUBAGENT.md v2.0.0。容器合成 PDF 全链路冒烟 4 文件 4/4 已算量全绿；单测 30 例通过。 | — | — |
| 20260917-1600 | spec-to-quotation-list WorkBuddy 对标改进 | ✅ 已完成开发。同输入下 WorkBuddy 18 分钟产出 8 文件 289 条，agent 20 轮中断。已修：process_message 硬编码 20 轮 -> 子智能体 get_max_iterations（agent.py）、probe 批量探查/禁读脚本源码（SKILL.md）、兜底图每文件去重（generate）、validate.py 数字表头崩溃、merge_items.py 参数引用自检、交付前强制产出任务台账 summary.md（跨会话续作手柄）。P2 后续：全文优先模式、Python 分片模式。WorkBuddy 289 条/43 组/92% 已算量为重测 benchmark。**2026-09-17 实测（scripts/e2e_spec2quote_test.py）**：39 轮完成（上限 60 余量 35%）、12 分钟、62 次工具调用、input 518 万 tokens 99% 缓存命中、9 文件+台账 182 条/75%；实测揪出真瓶颈并已修——模型改名后 config.yaml model_max_tokens 缺旧名 key 回退 16384 截断长输出（补 deepseek-v4-flash 别名）；遗留 P2：截断静默退出无提示。 | [对标文档](subagent/building-supply-chain/workbuddy-benchmark-improvement.md) | — |
| 20260917-1200 | spec-to-quotation-list 大项目扩容（轮数/分批/体积） | ✅ 已完成开发。解决真实规范书几百条目场景的三大瓶颈：智能体轮数硬编码 20 -> 子智能体可配置（context.max_iterations，缺省 20 上限 100）、items.json 一次性编写 -> 分批编条目 + merge_items.py 合并、xlsx 超 20MB -> --size-budget-mb 图片体积预算自动降质（floor 60）。单测 17 例 + 容器端到端回归通过。 | [设计](subagent/building-supply-chain/spec-to-quotation-scaling-design.md) | — |
| 20260917-1130 | 建筑行业方案清单生成器（spec book 转报价清单） | ✅ 已完成开发。引入第三方技能 spec-to-quotation-list（`src/skills/spec-to-quotation-list-1.0.0/`），把设计手册/FF&E 规范/spec book PDF 转成中英双语「室内材料报价清单」Excel（多文件拆分 + 图片嵌入 + 参数表驱动数量公式）。新建子智能体 `subagents/building-supply-chain/`（仅文件系统注册），已用样例 PDF 在容器内完成 analyze/probe/generate/validate 端到端验证。 | — | — |
| 20260917-1000 | 技能依赖自动补全机制（工具 + recap 任务） | ✅ 已完成开发。自定义数字员工勾选技能时自动补全其依赖的工具与 recap 任务，根治漏勾配置 bug。技能在 SKILL.md frontmatter 声明 `requires_tools` / `requires_recap`，后端保存兜底（`apply_skill_requirements`）+ 前端勾选联动；已登记 pre-sales-api（完整）、after-sales-api / order-api（http_api）。 | — | — |
| 20260518-2215 | 数字员工管理 | 实例管理、选择策略、并发控制 | 设计（旧文档已移除） | — |
| 20260512-2159 | 旅行顾问智能体 | 旅游报价、路线规划、酒店景点知识库集成 | [设计](subagent/travel-consultant/travel_subagent_design.md) | — |
| 20260518-2222 | 竞品调研智能体 | 竞品信息收集、HTML 预览、数据结构化输出 | [设计](subagent/competitor-research/competitor_research_subagent_design.md) | — |
| 20260518-2223 | 售后处理智能体 | 售后工单处理、退款退货流程自动化 | [设计](subagent/after-sales/after_sales_subagent_design.md) | — |
| 20260525-1709 | 投诉处理智能体 | 投诉分类、处理建议、升级流程 | [设计](subagent/complaint-handling/complaint-agent-design.md) | 计划（已清理） |
| 20260525-1713 | 客户跟进智能体 | ⏸️ 已下线（2026-10-14 由自动填表智能体取代）。内置文件级智能体，下线方式为 git rm `subagents/customer-followup/`（历史可恢复）；业务页面/数据表/技能保留不删。原功能：客户跟进任务管理、提醒、执行 | [设计](subagent/customer-followup/customer_followup_design.md) | — |
| 20260610-1314 | 业务页面元数据注册表 | ✅ 已完成开发。 | [设计](system/page-metadata-registry-design.md) | 开发计划（已清理） |
| 20260602-1418 | 数据分析智能体 | ✅ 已完成开发。 | [设计](subagent/data-analysis/data-analysis-subagent-design.md) / [工具设计](subagent/data-analysis/smart-data-analysis-tool-design.md) | — |
| 20260602-1419 | 数据源导入功能 | ✅ 已完成开发。通用知识库扩展：上传 Excel/CSV → 解析 Sheet → LLM 推理 Schema → 用户审核 → 入库；连接外部数据库导入；管理已导入表 Schema 与关联。 | [设计§三~§五](subagent/data-analysis/data-analysis-subagent-design.md) | 计划（已清理） |
| 20260610-1017 | 聊天附件数据分析 | ✅ 已完成开发。聊天中发送 Excel/CSV 附件自动注册到知识库并分析，共享 `schema_saver` 服务 + `upload_data_file` 工具（commit cfb0a78），`test_upload_shared.py` 覆盖。 | 设计（已清理） | — |
| 20260612-1648 | 数据分析工具返回结构优化 | ✅ 已完成开发。 | 设计（已清理） | — |
| 20260612-1649 | 工具消息持久化（事务性） | ✅ 已完成开发。修复工具结果跨 worker 丢失导致主智能体重跑分析的根因。 | [设计](system/tool-messages-persistence-design.md) | — |
| 20260526-1411 | 订单处理智能体 | 订单自动化处理流程 | [设计](subagent/order-processing/design.md) | 计划（已清理） |
| 20260518-2224 | 内容生成通用设计 | 通用内容生成子智能体框架 | [设计](subagent/content_generate_universal_design.md) | — |
| 20260623-0807 | 旅游报价价格解析性能优化 | ✅ 已完成开发。酒店、景点门票/项目、行程解析均已改为 DeepSeek V4 Pro 关闭推理；酒店用候选压缩短 prompt，景点保留 LLM 主路径并新增团队票优先后处理，行程解析补充无项目景点/活动名原样保留自检。 | [设计](system/design-travel-quote-price-parser-performance.md) | — |
| 20260518-1544 | 酒店价格表六列格式升级 + 房型合并解析 | ✅ 已完成开发。 | [设计](subagent/travel-consultant/hotel_excel_to_kb_design.md) | — |
| 20260827-1221 | 酒店报价房型自动解析 + 含早写入备注 | ✅ 已完成开发。 | — | — |
| 20260622-0926 | 旅游报价酒店局部替换 | 客户换酒店时只重算住宿费用，其他 items 不变；按城市定位、生成新报价单。 | [设计](system/design-travel-quote-hotel-swap.md) | — |
| 20260623-1323 | 报价单生成支持指定酒店 | ✅ 已完成开发 generate.py 新增可选参数 hotel_overrides，客户明确指定的酒店一开始就生效。 | [设计](subagent/travel-consultant/generate-quote-hotel-override-design.md) | — |
| 20260830-1400 | 旅游报价多人团动态车辆组合 | ✅ 已完成开发 车型推荐改为动态规划，按“最少车辆数 → 对应计价模式总单价最低 → 空座最少”选择组合；公里计价使用 per_km_rate 比较并按车型分别计价汇总，… | — | — |
| 20260715-1816 | Markdown 中文 PDF 渲染修复 | ✅ 已完成开发 md_to_pdf 改为 Markdown→HTML 后优先使用 Playwright/Chromium 打印，fpdf2 仅作带告警降级；… | — | — |
| 20260812-1500 | HTML 生成清洗与长文档预览修复 | ✅ 已完成开发 write 工具支持从“模型说明文字 + ```html 围栏 + 尾部说明”中准确提取完整 HTML，同时保留 Markdown 内普通代码块；… | — | — |
| 20260701-1513 | PDF.js 最小化前端预览 | ✅ 已完成开发 PDF 预览由浏览器原生 iframe 改为前端动态加载 PDF.js 5.4.624，以 Canvas 逐页渲染并纵向排列；无工具栏、分页、搜索或缩放控件，仅保留自然滚动查看，… | — | — |
| 20260727-1650 | 子智能体 LLM 配置扩展（按 Provider 覆盖 MODEL_CODE） | ✅ 已完成开发 子智能体 `SUBAGENT.md` 和 DB `subagent_definitions` 表支持指定主 provider + 各 provider 的 model_code 覆盖，… | [设计](subagent/subagent-llm-config-override-design.md) / [Failover 扩展](infrastructure/llm-failover-design.md#7-子智能体-model_codes-覆盖) | — |
| 20260901-1405 | 简历-职位匹配体系（招聘操作智能体） | ✅ 已完成开发（真机演示验收通过 2026-09-01）。 | [设计](design/recruiting/resume-job-matching-design.md) | — |
| 20260901-1218 | 招聘演示闭环（一键「筛选简历」快捷按钮 + 智能体链路） | ✅ 已完成开发（真机演示验收通过 2026-09-01）。 | 无独立设计（复用 boss_* 工具；utils/quickPrompts.ts + SUBAGENT.md） | — |
| 20260721-0847 | 旅游顾问行程 HTML 长图导出（图片独立行 + x-to-image 图片内联） | ✅ 基础能力已交付（按用户确认归档）：x-to-image 工具/服务的 HTML 图片 base64 内联（file_id/远程 URL→data URI + 双轨租户注入）完成并被企微客服渠道长图复用；行程子智能体 prompt 仍走 Word 备路径（HTML 导出未接线、img-row 布局未实现），后续需求另行立项。 | [x-to-image 设计 §13](tools/x-to-image/x-to-image-design.md) | — |
| 20260720-2103 | 旅游报价数据补全（消费 Excel 模板工具） | ✅ 已完成开发：交付物为通用 excel_process 工具的 fill_template 模板填充能力（excel_template_ai：按用户提供的样例模板智能填充、样式保留、行数不匹配处理），其他智能体已在用；travel-quote skill 保持自研引擎不变，如需消费仅配置级接入。row_total/人群拆分/大交通等领域扩展未实现（登记于设计 §4，非核心）。 | [设计](system/design-travel-quote-template-engine.md) | — |

## 工具

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20261210-weixin-decode-prep | 微信 CLI 内部命令：解码准备与本地库聊天记录导出 | ✅ 已完成开发，均不公开；Windows 与 Linux 容器真机比对通过。 | [设计（已随代码归档）](../clients/experiments/weixin-cli-decode-prep/docs/weixin-cli-decode-prep.md) | 计划（已删除） |
| 20261108-1200 | 企业微信代理任务按新消息激活智能体 | ✅ 已完成开发，响应优化和回复防重通过独测，待 Agent2 验收。 | [设计](design/wecom/wecom-conversation-operations-design.md#9-企业微信代理任务新消息触发回答2026-11-08设计待开发) | [计划](plans/plan-wecom-proxy-event-driven.md) |
| 20261222-1900 | 企微重复提问再次答复 | ✅ 已完成开发 | 客户再次问到已答复的问题照常再答，@ 名字对不上群昵称时按可能在 @ 本人处理。 | [设计](design/wecom/wecom-proxy-task-contract.md#p78-重复提问再答与未解析提及) | [计划](plans/plan-wecom-proxy-event-driven.md#p78-重复提问再答与未解析提及) |
| 20261228-1200 | 企微回复文本不再以 @昵称 开头 | ✅ 已完成开发 | 已填 mentions 时 text 只写正文，避免同一个人被 @ 两次；未部署。 | [设计](design/wecom/wecom-proxy-task-contract.md#p79-回复文本不再以-昵称-开头) | [计划](plans/plan-wecom-proxy-event-driven.md#p79-回复文本不再以-昵称-开头) |
| 20261218-1153 | 企微任务配置标定复用 | ✅ 已完成开发 | 创建代理任务优先复用已有标定，重新定位时优先核对本人会话 ID。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p63-任务配置标定复用) | [计划](plans/plan-wecom-proxy-event-driven.md#p63-任务配置标定复用) |
| 20261218-1000 | 企微原生语音转文字 | ✅ 已完成开发 | 复用桌面端转写结果，增量读取为迟到的文字保留原消息位置。 | [设计](design/wecom/wecom-cli-design.md#p62-企微原生语音转文字) | [计划](plans/plan-wecom-proxy-event-driven.md#p62-企微原生语音转文字) |
| 20261221-1636 | 企微标题复制重采样 | ✅ 已完成开发 | 同一企微所有者分批更新剪贴板时，丢弃失效读数并核对下一次稳定读数。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p75-标题复制重采样) | [计划](plans/plan-wecom-proxy-event-driven.md#p75-标题复制重采样) |
| 20261221-1555 | 企微停用进程会话读数 | ✅ 已完成开发 | 以当前窗口唯一标题确认会话，保留稳定 ID 定位和回执核对。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p74-窗口会话核对) | [计划](plans/plan-wecom-proxy-event-driven.md#p74-窗口会话核对) |
| 20261222-2308 | 企微聊天页锚点链备用驱动 | ✅ 已完成开发，按聊天页对象读取各窗口当前会话，未注册未启用。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#2026-12-22-聊天页锚点链备用驱动) | [计划](plans/plan-wecom-current-session-probe.md) |
| 20261221-1511 | 企微会话缓存复核与群名空格处理 | ✅ 已完成开发 | 缓存冲突重新核对，稳定群会话在标题唯一时容许首尾空格差异。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p73-会话缓存复核与群名首尾空格) | [计划](plans/plan-wecom-proxy-event-driven.md#p73-会话缓存复核与群名首尾空格) |
| 20261221-1424 | 企微独立聊天窗口识别 | ✅ 已完成开发 | 按聊天窗口类型判断会话 ID 是否可用，避免输入法和菜单导致误降级。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p72-区分独立聊天与辅助窗口) | [计划](plans/plan-wecom-proxy-event-driven.md#p72-区分独立聊天与辅助窗口) |
| 20261221-1339 | 企微跨版本优先核对会话 ID | ✅ 已完成开发 | 去掉仅对 8035 启用实时会话核对的限制，保留错目标保护和标题兜底。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md#p71-按实际读取结果核对会话-id) | [计划](plans/plan-wecom-proxy-event-driven.md#p71-按实际读取结果核对会话-id) |
| 20261221-1143 | 企微回复计划兼容成员 ID 字符串 | ✅ 已完成开发 | 仅接受对应入站发言人的十进制字符串 ID，保留原发送校验。 | [设计](design/wecom/wecom-proxy-task-contract.md#p70-回复计划成员-id-兼容) | [计划](plans/plan-wecom-proxy-event-driven.md#p70-回复计划成员-id-兼容) |
| 20261221-1142 | 企微稳定会话按 ID 发送 | ✅ 已完成开发 | 发送时优先确认窗口会话 ID，仅在无法取得时使用唯一名称。 | [设计](design/wecom/wecom-cli-design.md#p69-稳定会话按-id-发送) | [计划](plans/plan-wecom-proxy-event-driven.md#p69-稳定会话按-id-发送) |
| 20261218-1828 | 企微撤回续读与群聊判断修正 | ✅ 已完成开发 | 撤回后继续监控，同等处理企微提问，减少商品图误判。 | [设计](design/wecom/wecom-proxy-task-contract.md#p68-撤回续读与群聊判断修正) | [计划](plans/plan-wecom-proxy-event-driven.md#p68-撤回续读与群聊判断修正) |
| 20261218-1619 | 企微本人标定标题分批发布 | ✅ 已完成开发 | 针对同一所有者分批发布剪贴板内容，核验稳定的新读数。 | [设计](design/wecom/wecom-cli-design.md#剪贴板变化与输入恢复) | [计划](plans/plan-wecom-proxy-event-driven.md#p65-本人标定标题分批发布) |
| 20261218-1604 | 企微群提及按成员 ID 核验 | ✅ 已完成开发 | 允许企微改用群内别名，保留有序 ID 与正文核验。 | [设计](design/wecom/wecom-cli-design.md#群聊原生成员提及) | [计划](plans/plan-wecom-proxy-event-driven.md#p64-群提及按成员-id-核验) |
| 20261218-0912 | 企微目标会话清稿后发送 | ✅ 已完成开发 | 文本、群提及、图片和文件在核对目标后清空旧草稿再发送。 | [设计](design/wecom/wecom-cli-design.md#剪贴板变化与输入恢复) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w53-目标会话清稿后发送) |
| 20261218-0855 | 企微发送前正文复制核对 | ✅ 已完成开发 | 核对普通正文前确认企微剪贴板序号稳定。 | [设计](design/wecom/wecom-cli-design.md#剪贴板变化与输入恢复) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w52-普通正文复制后等待序号稳定) |
| 20261214-1525 | 企微单图回复计划投递 | ✅ 已完成开发 | [设计](design/wecom/wecom-proxy-task-contract.md#p61-企微单图回复计划投递) | [计划](plans/plan-wecom-proxy-event-driven.md#p61-企微单图回复计划投递) |
| 20261214-1445 | 企微单图提前识别 | ✅ 已完成开发 | [设计](design/wecom/wecom-proxy-task-contract.md#p60-企微单图提前识别) | [计划](plans/plan-wecom-proxy-event-driven.md#p60-企微单图提前识别) |
| 20261214-1425 | 企微附件按消息取图提速 | ✅ 已完成开发 | [设计](design/wecom/wecom-cli-design.md#p59-附件读取提速) | [计划](plans/plan-wecom-proxy-event-driven.md#p59-附件读取提速) |
| 20261214-1350 | 企微识图提示词与调度评估 | ✅ 已完成开发 | [设计](design/wecom/wecom-proxy-task-contract.md#p58-企微识图提示词与调度评估) | [计划](plans/plan-wecom-proxy-event-driven.md#p58-企微识图提示词与调度评估) |
| 20261214-1317 | 企微群聊图片识别 | ✅ 已完成开发 | [设计](design/wecom/wecom-proxy-task-contract.md#p57-企微图片识别) | [计划](plans/plan-wecom-proxy-event-driven.md#p57-企微图片识别) |
| 20261213-2047 | 企微 DPAPI 原生调用 | ✅ 已完成开发 | [设计](design/wecom/wecom-cli-design.md#p51-企微-dpapi-原生调用) | [计划](plans/plan-wecom-proxy-event-driven.md#p51-企微-dpapi-原生调用) |
| 20261213-2025 | 企微登录窗口原生探测 | ✅ 已完成开发 | [设计](design/wecom/wecom-cli-design.md#p50-本地库登录窗口原生探测) | [计划](plans/plan-wecom-proxy-event-driven.md#p50-本地库登录窗口原生探测) |
| 20261213-1956 | 企微空搜索框清理优化 | ✅ 已完成开发 | [设计](design/wecom/wecom-proxy-task-contract.md#p49-省略空搜索框清理) | [计划](plans/plan-wecom-proxy-event-driven.md#p49-省略空搜索框清理) |
| 20261212-2301 | 企微单账号发送开销与模型合答评测 | ✅ 已完成开发，单次发送复用只读进程并验证模型合答质量。 | [设计](design/wecom/wecom-proxy-task-contract.md#p48-单账号发送开销与模型合答评测) | [计划](plans/plan-wecom-proxy-event-driven.md#p48-单账号发送开销与模型合答评测) |
| 20261212-2224 | 企微同群连续消息合答 | ✅ 已完成开发，同文合答保留全部指定提及，复用批内校验器。 | [设计](design/wecom/wecom-proxy-task-contract.md#p47-同群连续消息合答) | [计划](plans/plan-wecom-proxy-event-driven.md#p47-同群连续消息合答) |
| 20261212-2202 | 企微自动回复分段计时与调度优化 | ✅ 已完成开发，按需查询准备名额，减少空定时队列的重复处理。 | [设计](design/wecom/wecom-proxy-task-contract.md#p46-自动回复分段计时与调度优化) | [计划](plans/plan-wecom-proxy-event-driven.md#p46-自动回复分段计时与调度优化) |
| 20261212-2136 | 企微监控回执增量刷新 | ✅ 已完成开发，批读回执后按同轮版本刷新变化的会话。 | [设计](design/wecom/wecom-proxy-task-contract.md#p45-监控回执增量刷新) | [计划](plans/plan-wecom-proxy-event-driven.md#p45-监控回执增量刷新) |
| 20261212-2058 | 企微忙群精准复查 | ✅ 已完成开发，设备读满时停止本轮重复申请，释放后按原流程补位。 | [设计](design/wecom/wecom-proxy-task-contract.md#p44-忙群精准复查) | [计划](plans/plan-wecom-proxy-event-driven.md#p44-忙群精准复查) |
| 20261212-2027 | 企微忙群结案后优先复查 | ✅ 已完成开发，结案后提前复查已有来信提示的会话。 | [设计](design/wecom/wecom-proxy-task-contract.md#p43-忙群结案后优先复查) | [计划](plans/plan-wecom-proxy-event-driven.md#p43-忙群结案后优先复查) |
| 20261212-1837 | 企微高频群后续入站提前发现 | ✅ 已完成开发，批读余位探测后续来信，结案后按实际游标重读。 | [设计](design/wecom/wecom-proxy-task-contract.md#p42-高频群后续入站提前发现) | [计划](plans/plan-wecom-proxy-event-driven.md#p42-高频群后续入站提前发现) |
| 20261212-1503 | 企微 300 群批量监控空回执处理 | ✅ 已完成开发，合并空回执落库与短时复查，验证 300 群持续负载。 | [设计](design/wecom/wecom-proxy-task-contract.md#p41-300-群批量监控空回执处理) | [计划](plans/plan-wecom-proxy-event-driven.md#p41-300-群批量监控空回执处理) |
| 20261212-1217 | 企微 300 群持续来信与回复积压 | ✅ 已完成开发，修复结案并发时的过期游标，完成持续负载对照。 | [设计](design/wecom/wecom-proxy-task-contract.md#p40-300-群持续来信与回复积压) | [计划](plans/plan-wecom-proxy-event-driven.md#p40-300-群持续来信与回复积压) |
| 20261212-1158 | 企微 300 群监控与自动回复调度 | ✅ 已完成开发，300 群全活跃首条回执缩短 43.1%，排空未提速。 | [设计](design/wecom/wecom-proxy-task-contract.md#p39-300-群监控与自动回复调度) | [计划](plans/plan-wecom-proxy-event-driven.md#p39-300-群监控与自动回复调度) |
| 20261212-1131 | 企微连续文本发送复用已核对的当前会话 | ✅ 已完成开发，首批实发 50/50，49 次复用，整批缩短 28.04%。 | [设计](design/wecom/wecom-cli-design.md#p38-连续文本发送复用已核对的当前会话) | [计划](plans/plan-wecom-proxy-event-driven.md#p38-连续文本发送复用已核对的当前会话) |
| 20261212-1059 | 企微文本搜索等待与前台输入初始化 | ✅ 已完成开发，首批实发 50/50，整批耗时缩短 9.79%。 | [设计](design/wecom/wecom-cli-design.md#p37-文本搜索等待与前台输入初始化) | [计划](plans/plan-wecom-proxy-event-driven.md#p37-文本搜索等待与前台输入初始化) |
| 20261212-1018 | 企微单次发送内复用登录探测进程 | ✅ 已完成开发，最终实发 50/50，整批耗时缩短 8.12%。 | [设计](design/wecom/wecom-cli-design.md#p36-单次发送内复用登录探测进程) | [计划](plans/plan-wecom-proxy-event-driven.md#p36-单次发送内复用登录探测进程) |
| 20261212-0940 | 企微发送准备复用身份查询与核验按需解密 | ✅ 已完成开发，单批实发 50/50，两段均值缩短 5.47%。 | [设计](design/wecom/wecom-cli-design.md#p35-发送准备复用身份查询与核验按需解密) | [计划](plans/plan-wecom-proxy-event-driven.md#p35-发送准备复用身份查询与核验按需解密) |
| 20261212-0854 | 企微发送分段计时与进程版本核验 | ✅ 已完成开发，减少版本查询启动，最终实发 50/50。 | [设计](design/wecom/wecom-cli-design.md#p34-发送分段计时与进程版本核验) | [计划](plans/plan-wecom-proxy-event-driven.md#p34-发送分段计时与进程版本核验) |
| 20261212-0832 | 企微活跃群优先与短文本输入 | ✅ 已完成开发，500 群模拟活跃目标提前一轮，短正文实发 50/50。 | [设计](design/wecom/wecom-cli-design.md#p32p33-活跃群与短文本输入) | [计划](plans/plan-wecom-proxy-event-driven.md#p32p33-活跃群与短文本输入) |
| 20261212-0758 | 企微变化监控与发送准备 | ✅ 已完成开发，500 群空闲读库批次减少 91.7%，本人会话实发 50/50。 | [设计](design/wecom/wecom-proxy-task-contract.md#p30-变化唤醒与空闲巡检) | [计划](plans/plan-wecom-proxy-event-driven.md#p30p31-变化监控与发送准备) |
| 20261212-0700 | 企微多群调度与桌面准备提效 | ✅ 已完成开发，修复锁冲突和监控补位，合并并发快照并精简发送准备。 | [设计](design/wecom/wecom-proxy-task-contract.md#p29-积压期间的监控与派发) | [计划](plans/plan-wecom-proxy-event-driven.md#p29-多群调度与桌面准备提效) |
| 20261211-1700 | 企微多群批量发现与回复准备 | ✅ 已完成开发，100 群持续双槽准备并串行发送，本地回归通过。 | [设计](design/wecom/wecom-conversation-operations-design.md#多群批量发现与回复准备) | [计划](plans/plan-wecom-proxy-event-driven.md#p28-回复准备与设备发送解耦) |
| 20261211-1141 | 企微自动聊天 Runner 终态唤醒核定 | ✅ 已完成开发，独测覆盖忙时补跑及满槽交接。 | [设计](design/wecom/wecom-conversation-operations-design.md#runner-终态唤醒自动聊天核定) | [计划](plans/plan-wecom-proxy-event-driven.md#p26-runner-终态唤醒企微批次核定) |
| 20261203-1224 | 企微当前会话只读核对 | ✅ 已完成开发，发送前优先核对实时会话 ID，读不到时回退标题。 | [设计](design/wecom/wecom-current-session-memory-probe-design.md) | [计划](plans/plan-wecom-current-session-probe.md) |
| 20261217-1631 | 企微标定与消息发送剪贴板恢复 | ✅ 已完成开发，标定和发送前重新复制核对，保留用户草稿，发送后只对账。 | [设计](design/wecom/wecom-cli-design.md#剪贴板变化与输入恢复) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w51-剪贴板变化与输入恢复) |
| 20261208-1020 | 企微原生提及替换旧草稿 | ✅ 已完成开发，按本次请求替换残留并核对全文与成员。 | [设计](design/wecom/wecom-cli-design.md#群聊原生成员提及) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w50-原生提及发送前草稿检查) |
| 20261208-1000 | 企微稳定会话发送准备提速 | ✅ 已完成开发，发送前共享定位和基线快照。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w49-稳定会话发送复用准备快照) |
| 20261207-1600 | 企微群聊原生成员提及 | ✅ 已完成开发，签名工具装配、本地实发及草稿回读恢复通过。 | [设计](design/wecom/wecom-cli-design.md#群聊原生成员提及) | [计划](plans/plan-wecom-native-mentions.md) |
| 20261202-wecom-daily-names | 企微每日总结名称与自动聊天配置导航 | ✅ 已完成开发，按稳定 ID 显示目录最新会话名。 | [设计](design/wecom/wecom-conversation-operations-design.md#每日总结会话名称与自动聊天配置导航2026-12-02) | [计划](plans/plan-wecom-daily-summary-workbench.md#d9-目录名称与自动聊天配置导航2026-12-02) |
| 20261202-wecom-title-crop | 企微标题复制失败截图 | ✅ 已完成开发，本机保存标注实际点击位置的标题裁剪。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w40-标题复制失败截图2026-12-02) |
| 20261203-wecom-title-chord | 企微群标题组合键修复 | ✅ 已完成开发，延迟夹具无裸键，四个群标题核对通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w41-群标题组合键2026-12-03) |
| 20261203-wecom-self-copy | 企微自会话标题复制 | ✅ 已完成开发，原生夹具与自会话标题复核通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w42-自会话标题复制2026-12-03) |
| 20261203-wecom-composer-focus | 企微正文点击前恢复前台 | ✅ 已完成开发，Runtime 置前与只点击焦点验证通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w43-正文点击前恢复前台2026-12-03) |
| 20261203-wecom-paste-ready | 企微正文粘贴前确认剪贴板 | ✅ 已完成开发，Runtime 正文只粘贴四轮均完整回读。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w44-粘贴前确认剪贴板2026-12-03) |
| 20261203-wecom-title-cold-search | 企微标题回读与重标定后搜索 | ✅ 已完成开发，Runtime 冷标定后恢复搜索并确认标题 5/5。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w45-标题回读与重标定后搜索2026-12-03) |
| 20261203-wecom-composer-unicode-readback | 企微正文复制后等待 Unicode | ✅ 已完成开发，Runtime 受控首读空的正文回读红绿通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w46-正文复制后等待-unicode2026-12-03) |
| 20261203-wecom-composer-paste-retry | 企微首次粘贴未落地后的恢复 | ✅ 已完成开发，Runtime 验证标题复核、替换粘贴和全文回读。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w47-首次粘贴未落地后的恢复2026-12-03) |
| 20261203-wecom-foreground-unicode-recovery | 企微单行正文恢复改用前台 Unicode 输入 | ✅ 已完成开发，四会话受控粘贴遗漏恢复验证通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w48-单行正文恢复改用前台-unicode-输入2026-12-03) |
| 20261118-1530 | Excel 模板填充耗时优化（结构缓存 + 残留提示 + 读取快路径） | ✅ 已完成开发，验收通过：结构分析缓存（模板 hash+data 键签名 1h）+未映射数值行提示+读取意图快路径；不做关思考（用户裁决）；三轮审查 17 条发现全修复，路由判定收敛白名单残差法。 | — | [计划](plans/plan-excel-template-fill-latency-optimization.md) |
| 20261111-1130 | lead-search-proxy 双出口扩展（46 新增出口 + web_search.py 多代理轮换） | ✅ 已完成开发，验收通过：sci-dialog-46 双隧道+151→243 隧道补建（双落点验证通过）；web_search.py 多代理 round-robin 轮换+失败出口 10 分钟熔断回直连（daa80168）；agent2 e2e 验证轮换生效。 | — | — |
| 20261110-1130 | 跨轮 workspace 旧路径改写（防 image_render 等工具首调失败） | ✅ 已完成开发，验收通过：context_assembler 加载历史后改写（ws_file_idx 反查转 file_id/失效标记）+图片附件注册 ImageRegistry+image_render 自纠提示；25 单测通过。 | — | — |
| 20261107-1120 | web-search-pro 技能合并上游 v3 效率与风控更新 | ✅ 已完成开发，验收通过：合并 efficiency 节流/冷却/LLM 缓存等（version 1.1.0）；百度代理+cookie 预热补丁重移植；11-19 上游示例脱敏同步。 | — | — |
| 20261106-1310 | 产品效果图助手（interior-render）：image_gen 服务 + 出图/读图工具 + 技能移植 + wecom_kf 图片链路 | ✅ 已完成开发，验收通过：image_gen 服务（DashScope qwen-image-3.0-pro）+image_render/image_read 按张计费+wecom_kf 入站图片放行；合并上游至 1.4.0（VL 只定位取色、风格适配、毛坯房分支）。 | — | [计划](plans/plan-image-gen-interior-render.md) |
| 20261105-1550 | Runner Worker 看门狗与队列堆积飞书告警 | ✅ 已完成：看门狗已随 Runner 容量与轻重负载分离方案实现并发布 agent2，队列堆积/阻塞防线落地；本独立设计稿的方案选项不再单独实施。 | [设计](system/runner-worker-watchdog-design.md) | — |
| 20261105-1540 | Excel 工具假异步与 used range 膨胀防御修复（TPG80509） | ✅ 已完成开发，已部署生产并核对（11-11 四容器含修复代码）：excel_process 8 个 handler 全量 to_thread+ExcelReader 归一+used range read_only 流式探测；270 相关测试通过。 | — | — |
| 20261119-1534 | Runtime 浏览器 MCP 第一方插件 | ✅ 已完成开发，隔离 Runtime 签名导入和浏览器操作通过。 | [设计](tools/browser/browser_tool_rebuild_design.md) | — |
| 20261201-1632 | 企微 MCP 读取并发与窗口短等待 | ✅ 已完成开发，并行读取、窗口互斥与取消验证通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w38-mcp-本地读并发与窗口短等待2026-12-01) |
| 20261118-1000 | 微信 CLI 单会话最新消息 | ✅ 已完成开发，UIA 增量写入本机加密时间线，Agent 可触发同步。 | 设计（已删除） | — |
| 20261118-1051 | 微信 CLI 环境诊断与窗口恢复 | ✅ 已完成开发，后台、最小化和托盘窗口恢复通过真机验证。 | 设计（已删除） | — |
| 20261201-1449 | 企微最小化和通知区恢复 | ✅ 已完成开发，独测通过，待真实企微通知区验收。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w35-恢复最小化与通知区隐藏的企业微信2026-12-01) |
| 20261201-1621 | 企微只读群标题复制 | ✅ 已完成开发，双击复制及标定缓存保留通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w37-只读群标题双击回退2026-12-01) |
| 20261201-wecom-title-feedback | 企微微信单聊标题回读 | ✅ 已完成开发，唯一个人微信会话可使用复制出的纯姓名。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w39-微信单聊标题回读2026-12-01) |
| 20261201-wecom-handle-feedback | 企微原始卷句柄兼容 | ✅ 已完成开发，已证实无关的磁盘句柄不会干扰唯一账号确认。 | [设计](design/wecom/wecom-cli-localdb-design.md) | [计划](plans/plan-wecom-cli-localdb.md#p18b-无-dos-路径的磁盘句柄与失效快照2026-12-01) |
| 20261201-1510 | 企微标定几何适配 | ✅ 已完成开发，宽窗口和拉高输入区回归通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w36-标定几何适配宽窗口与拉高的输入区2026-12-01) |
| 20261201-1528 | 企微发送后只读回查容错 | ✅ 已完成开发，瞬态续查与换行比对回归通过。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-scheduled-send.md#p54发送后只读回查容错) |
| 20261201-1545 | 企微本地消息 Unicode 文本兼容 | ✅ 已完成开发，Unicode 回查和旧游标续读通过。 | [设计](design/wecom/wecom-cli-localdb-design.md#p16-本地消息-unicode-文本兼容2026-12-01) | [计划](plans/plan-wecom-cli-localdb.md#p16-本地消息-unicode-文本兼容2026-12-01) |
| 20261117-1415 | 微信 CLI 移除本地 OCR | ✅ 已完成开发，原生名称定位复用发送搜索，签名包和便携包已清除 OCR 和内置 Python。 | 设计（已删除） | — |
| 20261117-0932 | 微信 CLI 添加好友 | ✅ 已完成开发，真实好友申请与扣费待验。 | 设计（已删除） | — |
| 20261201-1630 | 企微账号句柄快照有限重扫 | ✅ 已完成开发，真实句柄竞态与账号隔离回归通过。 | [设计](design/wecom/wecom-cli-localdb-design.md) | [计划](plans/plan-wecom-cli-localdb.md#p18-账号句柄快照有限重扫2026-12-01) |
| 20261107-0949 | 企微搜索门禁真机回炉 | ✅ 已完成开发；CLI 真机通过，Agent 工具调度待验。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w28-搜索门禁真机回炉2026-11-07) |
| 20261201-1601 | 企微本地库运行时轻量验收 | ✅ 已完成开发，WAL 回放、索引漏项和大库回查验证通过。 | [设计](design/wecom/wecom-cli-localdb-design.md) | [计划](plans/plan-wecom-cli-localdb.md#p17-本地库运行时轻量验收2026-12-01) |
| 20261107-1004 | 企微发送前复制诊断 | ✅ 已完成开发 | 记录标题、正文、双点和剪贴板变化，真机捕获正文回读失败。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w29-标题复制剪贴板诊断2026-11-07) |
| 20261021-1625 | pptx-vi-gen 技能：模板 VI 提取 + 原生可编辑 PPT 生成与修改 | ✅ 已完成并部署：python-pptx 原生可编辑渲染 14 role + edit_deck 修改 + 模板填充，四轮上游合并至 v2.3.0（母版/变体/实景配图/图标库），单测与上游 verify 全过（5719f10f4）。 | — | — |
| 20261015-1457 | Excel读取性能与正式库KB补迁 | ✅ 已完成开发；正式库240份已补迁，Excel修复独验96通过，代码未部署。 | [设计](tools/excel-read-performance-design.md) | — |
| 20261015-1516 | BOSS部分筛选项不可读时继续执行 | ✅ 已完成开发：跳过未匹配条件，独立测试与CR通过，待部署验收。 | [设计](design/recruiting/resume-job-matching-design.md) | — |
| 20261013-1410 | BOSS 会员筛选与聊天补充条件 | ✅ 已完成开发；会员滚动和聊天补充条件已通过真机验证。 | [设计](design/recruiting/resume-job-matching-design.md) | — |
| 20261011-0948 | 数据分析与智能体成本治理 | ✅ 已完成开发：310.77 积分仿真 trace 归因 analyze_data 内层循环，6 点优化计划全部完成并三场复验（run5/6/7 含外层全口径均值 80.92，2/3 场落入 ≤90 目标）；报告生成模板化、交付节制为后续候选项未纳入。 | [复盘](incidents/analysis-agent-cost-392-credits-incident.md) | — |
| 20261010-1053 | 统一知识库检索工具替代 attraction/hotel_search | ✅ 已完成开发；正式库240份metadata已补迁，旧chunks待观察期后清场。 | [设计](system/knowledge-base/unified-kb-resource-table-metadata-design.md) | [开发计划](plans/plan-unified-kb-resource-metadata.md) |
| 20261011-1236 | BOSS 坐标桥接与 Runtime MCP 大结果回传修复 | ✅ 已完成开发（真机验收通过） | [设计](design/recruiting/boss-resume-assistant-native-cdp-design.md) | — |
| 20260702-1250 | 工具总体优化梳理 | ✅ 已完成开发：跨工具 token 治理全收口（2026-07 起，2026-10-10 完成全部开发项）——规范修订（description 唯一通道、usage_guide 停用、落盘闭环契约）、read/edit offset 1-based + replace_all、word/excel/office 路由大内容落盘闭环、P2 echo/debug/文案/file_path 键位清理；三批次均走工作流三角色闭环（开发/独立测试/CR），tests/unit/tools 全量回归全绿。attraction/hotel 后续归统一知识库工具任务（20261010-1053）；待部署验证。 | 总体设计（已清理） / [落盘闭环+grep](tools/large-content-retrieval-design.md) / 文件工具对齐（已清理） | 开发计划（已清理） / 落盘闭环计划（已清理） |
| 20260920-1554 | 知识库文件搜索工具（knowledge_file_search） | ✅ 已完成开发：按 documents.title 模糊/精确定位知识库文档，返回 file_path 供 read 分页读取，解决提示词按文件名引用文档时 LLM 拿标题当路径连败；模式 A 共享范围 + 栏目授权收口，纯 DB 元数据查询无计费点。2026-10-10 agent2 全场景验证通过：模糊/精确/0 命中引导/跨租户隔离/栏目授权收窄（subagent 上下文收窄为授权栏目 list）/带物理文件命中返回 file_path + read_hint（无物理文件的 DB-only 文档不返回路径，行为正确）。 | — | [开发计划](plans/plan-knowledge-file-search.md) |
| 20260920-2100 | 子智能体知识库栏目授权硬隔离 + 数据表移动兜底 | ✅ 已完成开发（2026-09-21，待部署） | 2026-09-20 双案例驱动：①数据表 `[数据表]` 文档被知识库移动后 source_type 被覆盖，数据分析智能体 search/list/load 三处按 `data-analysis-metadata` 过滤搜到 0 张表（tenant_c148f4efb4dc 生产案例）；②数字员工授权栏目仅 system prompt 软引导，LLM 不传 source_type 即读本租户全部分类（tenant_e9b2fab93a2f 测试反馈）。方案：授权语义确认为「自有栏目为空=允许全部（默认），勾选≥1=仅允许勾选栏目」；tenant_range 新增 load_authorized_source_types，knowledge_base_search / knowledge_file_search 收口（未传收窄为授权集合、传未授权拒绝返回可用清单）；analysis_agent 表发现/加载按 `[数据表]` 前缀 + metadata 判定放宽（豁免栏目授权，共享侧维持精确对）；schema_saver 去重放宽；system prompt 与授权弹框文案同步。零 schema 变更。 | [设计](system/knowledge-base/subagent-kb-category-authorization-design.md) | — |
| 20260923-2340 | PPT 图片资产接入（分析图表嵌入） | ✅ 已完成开发：ppt_process 新增 images 结构化入参（path+title+caption，≤20 张）+ 租户根域校验 + planner 资源注入与确定性 reconcile + python-pptx 兜底图片页渲染；开发+测试+CR 完成（2026-09-23，ppt 套件 98 passed）。 | [设计（整合版）](tools/ppt/ppt_tool_design.md) | — |
| 20260923-1142 | 数据分析产物复用（analyze_data 跨调用） | ✅ 已完成开发：会话级产物注册表 + load_output 工具 + 子代理清单注入 + 主代理 reusable_outputs 引导；P0 session_id 路径穿越已修（PoC 闭合）、254 定向测试通过（2026-09-23）。 | [设计](tools/data_analysis/analysis-artifact-reuse-design.md) / [事故复盘](incidents/analysis-agent-cost-392-credits-incident.md) | — |
| 20260831-1509 | wecom-cli 第一方企业微信操作 CLI / MCP Provider | ✅ 已完成开发：M1–M12 + E5 全落地，13 命令真机验证通过（M12 网络查找直达路线）；read_session 双通道（服务端 /session-history ×100 积分 + 本地 OCR 兜底 + 直连静态 token）、target_name 智能分发、Runtime productTrust 注册；209 用例。遗留：常驻 OCR 迁移、side 判定启发式。（协议壳对接遗留项已随 wecom-personal-rpa 清退关闭） | [设计](design/wecom/wecom-cli-design.md) | — |
| 20260811-1013 | weixin-cli 第一方微信操作 CLI / MCP Provider | ✅ 已完成开发：8 个 MCP 工具（probe/chat_search/name_resolve/message_send(+v2 Runtime 签名许可)/history_read/unread_list/session_observer）+ 服务端代理计费（moonshot/kimi-k3 白名单 + DPAPI 激活）+ C5 便携打包与插件 Host 交付；205 用例。原路线图文章/公众号域未产品化（转向会话观察族）。遗留：kimi-k3 价目部署、泄漏 key 轮换。（2026-12-24 该 CLI 已删除） | 设计（已删除） | — |
| 20260806-1318 | 协会信息收集客户端（交付产品） | ✅ 已交付客户（2026-08-10）：Electron GUI（NSIS 安装包）+ 内嵌 PyInstaller CLI + 服务端代理计费/激活码（/api/client/v1/*），四步流水线（文心联网采集→官网 Playwright 采集→微信搜一搜搜姓名→手机号取证）产出 Excel；约 290 用例。交付后修复激活页地址与停止按钮；部署手册保留，前身内部工具（enrichment-cli/ui）过时文档已删。 | [设计](tools/association-client-design.md) / [部署手册](guides/clients/association-client-deployment.md) | — |
| 20260917-1422 | BOSS 简历识别去 OCR 化（GLM-5.3-Flash 多模态） | ✅ 已完成开发：客户端只交图，云端 VL 一次评估姓名/总结/评分/key_info（11s/份），姓名门防点错人、文本不可信防计费造假，识别费 1 积分/份成功即扣；commit 5d14e64d。 | [设计](design/desktop-automation/boss-resume-vl-recognition-design.md) | — |
| 20260819-1724 | 邮件工具整体审查与整改 | ✅ 已完成开发，邮件工具已合并为 `email_process`，2026-10-09 验收通过。 | [工具实现](../src/tools/email/email_tool.py) | — |
| 20260630-1555 | PDF 工具质量验证增强 | ✅ 已完成开发：inspect/render_pages/validate 操作、结构化检查、生成后自动校验、页码语义统一、依赖探测、Playwright HTML 转 PDF、图片 inline 双入口；2026-10-09 验收通过。 | [设计](tools/pdf/pdf_tool_design.md) | — |
| 20260819-1127 | 多源脏 Excel → 标准模板 LLM 抽取填充 | ✅ 已完成开发：excel-to-template skill 管线（render_llm_view 语义渲染+脱敏往返、LLM 抽取+确定性校验回喂修复、子进程 LLM 计量、文件/邮件双入口）；2026-10-09 验收通过。 | [调研+决议](tools/excel/excel-etl-gap-analysis.md) | — |
| 20260720-2104 | Excel 智能模板填充工具（样例 + 数据 → 按版式生成） | ✅ 已完成开发：无状态 fill_template（AI 数据感知结构分析+行数不匹配处理+样式位级保留），2026-09-23 补缺 data 首拍引导兜底；2026-10-09 验收通过。 | [设计](tools/excel/excel-template-ai-design.md) | — |
| 20260819-1724 | 工具注册与 Agent 解耦 | ✅ 已完成开发。 | [设计](tools/tool-auto-discovery-design.md) | — |
| 20260821-0835 | 普通工具统一执行链 | ✅ 已完成开发，普通工具统一投递结果事件。 | [Runner 事件与结果](system/agent-application-architecture-design.md) | — |
| 20260630-1713 | 文件生成类工具入参语义拆分与路由健壮性 | ✅ 已完成开发。Word/PDF/Excel/PPT 通用 `context` 同时承载"用户目的 + 待处理正文 + 隐含参数"导致内部 LLM 路由不稳定、转换正文被工具指令污染。 | [设计](tools/tool-input-contract-redesign.md) | — |
| 20260714-1911 | skill_complete 工具退役 | ✅ 已完成开发，技能段压缩已移除。 | [兼容说明](infrastructure/memory/context_compression_design.md#54-与既有-skill-压缩的兼容) | — |
| 20260612-0940 | 文件工具四件套（read/write/edit/cp）v2 | ✅ 已完成开发。拆分旧 text_file_writer/file_reader/file_list 为四个原子工具，支持 SKILL.md `<SKILL_ROOT>` 占位符。 | 设计 v2（已清理） | — |
| 20260602-1649 | 知识库检索租户隔离 | 知识库检索工具添加 tenant_id 过滤，修复跨租户数据泄露 + 分块 overlap 修复。2026-06-02 | — | — |
| 20260512-1711 | PPT 生成工具（基础版） | ✅ 已完成开发；初始架构决策已并入现行整合版设计文档（2026-10-09 文档整合）。 | [设计（整合版）](tools/ppt/ppt_tool_design.md) | — |
| 20260630-2158 | PPT 工具增强与 HTML 转 PPTX 导出 | ✅ 已完成开发（Phase 0-8，2026-07-01）；设计与开发计划已并入整合版设计文档（2026-10-09 文档整合）。 | [设计（整合版）](tools/ppt/ppt_tool_design.md) | — |
| 20260518-2226 | Word 工具 | Word 文档读取与生成 | [设计](tools/word/word_tool_design.md) | — |
| 20260511-1713 | PDF 工具 | PDF 文档解析与处理 | [设计](tools/pdf/pdf_tool_design.md) | — |
| 20260509-1748 | Excel 工具 | Excel 文件读取与数据提取 | [设计](tools/excel/excel_tool_design.md) | — |
| 20260609-1552 | Excel 工具重构 | ✅ 已完成开发 移除 analyze 和 chart 操作（由数据分析工具替代），增强 read 操作（复制 FileReaderTool 的文档级读取能力）。重构结果已并入总设计（重构专项文档 2026-10-09 清理）。 | [设计](tools/excel/excel_tool_design.md) | — |
| 20260518-2227 | HTTP API 适配器 | 通用 HTTP API 调用适配器 | [设计](tools/http_api_adapter_design.md) | [指南](guides/development/http_api_skill_developer_guide.md) |
| 20260519-1036 | 文本文件生成工具 | 文本/Markdown 文件生成与内容写入优化 | 设计 v2（已清理） | — |
| 20260622-1311 | Pandoc 安装与部署 | 旧版 Markdown 转 Word 的系统依赖及安装记录，已归档。 | [历史安装部署指南](guides/development/archive/pandoc-install-guide.md) | — |
| 20260622-1416 | 酒店知识库搜索工具（hotel_search） | 仿 attraction_search 新增酒店专项搜索工具，名称优先+向量兜底检索 source_type='hotel_resource'，返回酒店信息+价格明细表（chunk_index=1，… | 设计（已清理） | — |
| 20260514-1212 | 景点知识库搜索工具（attraction_search） | 旅游顾问子智能体的景点专项搜索工具，纯向量检索 source_type='attraction_resource'。补登记（此前漏登）。2026-05-14 | 设计（已清理） | — |
| 20260701-2001 | x-to-image 内容转图片服务 | 将文本/Markdown/HTML 渲染为一张尺寸可控的长图(PNG)，Playwright **headless** 全页截图 + Pillow 拼接/截断/体积控制；后续演进 HTML 图片 base64 内联（租户身份 + ImageRegistry）并被企微客服渠道长图复用（演进记录见设计 §13）。 | [设计](tools/x-to-image/x-to-image-design.md) | — |
| 20260614-2003 | 研学报价技能 Prompt 稳定性优化（方案 A） | ① 同一行程多次报价金额漂移，通过固化 itinerary_parser 的 prompt 规则收敛方差，实测 5 次连续调用 hash 完全一致；② 重构 generate.py 返回结构：… | [设计](system/design-travel-quote-prompt-stability.md) | — |
| 20260612-0941 | 文件操作工具集重新设计 v2 | ✅ 已完成开发。拆分为 read/write/edit/cp 四个工具（对齐 Claude Code 命名），删除 file_list 工具，edit 三种编辑模式（replace_string/replace_section/replace_lines）。 | 设计（已清理） | — |
| 20260518-2228 | Word 客户模板格式参考生成 | ✅ 已完成开发（三智能体流程）。 | [设计](tools/word/word_tool_design.md) | — |
| 20260518-2229 | Word 模板占位符填充增强（场景一） | ✅ 已完成开发（三智能体流程）。 | [设计](tools/word/word_tool_design.md) | — |
| 20261204-1020 | 协会客户端联系电话座机降级与微信输入可靠性 | ✅ 已完成开发（2026-12-05）：座机降级与搜一搜输入可靠性，真机搜索 50/50，已重打 1.2.0 安装包 | [设计](tools/association-profile-enrichment-design.md) · [输入规范](guides/development/desktop-client-operation-reliability.md) | [计划](plans/plan-association-contact-reliability.md) |
| 20261216-1418 | 协会客户端全量运行阻断缺陷修复 | ✅ 已完成开发（2026-12-22）：阻断缺陷与官网打不开已修复，联网搜索替代文心、官网采集改为目标导向、计费段改为中文名称，已合并 master，1.3.1 安装包待交付（服务端待部署） | [设计](tools/association-client-design.md) | [计划](plans/plan-association-contact-reliability.md) |
| 20261222-1630 | 协会客户端安装包瘦身与通用打包脚本 | ✅ 已完成开发（2026-12-22）：CLI 161 MB → 63.5 MB、安装包 259 MB → 162 MB，一条命令打包并带体积与依赖门禁；已合并 master，1.3.2 安装包待交付（服务端待部署） | [设计](tools/association-client-design.md) | [计划](plans/plan-association-contact-reliability.md) |

## 渠道集成

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20261229-1130 | 企微Agent 配置换绑到当前设备 | ✅ 已完成开发：重新配对后可把会话登记、日报计划、自动聊天任务、定时发送计划一次换绑到当前设备，自动聊天任务保持停止待手动启动；未合并 master、未部署，真机全链路待安排。 | [设计](design/wecom/wecom-conversation-operations-design.md#97-配置换绑到当前设备2026-12-29)（§9.7） | [计划](plans/plan-wecom-device-rebind.md) |
| 20261229-1105 | 企微未回复清单只列本批待处理入站 | ✅ 已完成开发：回复纪律限定 unanswered 只用本批入站消息，监控记录不再逐批累积旧消息；仅改提示词，未部署、未做真实模型回放。 | [设计](design/wecom/wecom-proxy-task-contract.md#p81-unanswered-只列本批待处理入站) | [计划](plans/plan-wecom-proxy-event-driven.md#p81-unanswered-只列本批待处理入站) |
| 20261229-0921 | 企微Agent 租户管理员全租户只读可见 | ✅ 已完成开发：四个页签对租户管理员只读开放全租户数据并标属主，操作仍限本人；未合并 master、未部署。 | [设计](design/wecom/wecom-conversation-operations-design.md#96-租户管理员全租户只读可见2026-12-29)（§9.6） | [计划](plans/plan-wecom-proxy-event-driven.md#p80-租户管理员全租户只读可见) |
| 20261224-2159 | 删除 Windows 微信 CLI（weixin-cli） | ✅ 已完成开发（2026-12-25 合并 master）：删除 Windows 微信 CLI 及其 Runtime 接线、好友视觉端点；微信业务功能保留待接入新连接器。 | [设计](design/weixin/wechat-rpa-channel-design.md) | [计划](plans/plan-weixin-cli-removal.md) |
| 20261123-1341 | 微信客服渠道回复流程精简 | ✅ 已完成开发，验收通过：含表格或超长回复只发 md；旅行社行程直发 Word、报价直发 Excel，减少重复内容与消息条数。 | [设计](channel/wecom_kf/wecom_kf_concise_reply_flow.md) | [计划](plans/plan-wecom-kf-concise-reply-flow.md) |
| 20261119-1700 | 渠道媒体识别开关（ASR/图片，四渠道租户可配） | ✅ 已完成开发，验收通过：渠道配置 asr_enabled（默认开）/image_recognition_enabled（默认关）两开关，关闭后不下载不识别；工厂注入 adapter.media_switches；12 单测绿+前端构建过；视频识别无链路不做（用户裁决）。 | — | — |
| 20261116-1130 | 官网客服渠道（web_c，C 端 Web 聊天，立项条目） | ✅ 已完成开发，验收通过：功能已随 20261116-1430 条目交付上线（租户官网按钮/iframe 嵌入、签名/匿名双身份、附件与留资）。 | [设计](system/web-c-channel-design.md) | — |
| 20261109-2159 | 多渠道图片收发支持（飞书/钉钉/企微应用，对齐 wecom_kf） | ✅ 已完成开发，验收通过：复刻 wecom_kf 图片链路到三渠道（入站 attachment 入 Runner；出站 ImageRef/files 解析+企微 images 直发 >2MB 降级 textcard）；各渠道租户配置真机验证完成。 | — | — |
| 20261029-1200 | 飞书/钉钉/企业微信渠道语音输入（阿里云 ASR） | ✅ 已完成开发，验收通过：复刻 wecom_kf 语音链路到三渠道（下载→规范化→ASR 转文字入对话），计费对齐 KF。 | — | — |
| 20261029-1140 | 留资口径调整（qr 不算留资 + 联系方式类型扩展） | ✅ 已完成开发，验收通过：qr 发码拆独立工具 send_advisor_qr；contact_method 扩展手机号/固话/邮箱，other_contact JSONB 逐条加密存储。 | [设计（§十六修订）](subagent/pre-sales/lead-capture-design.md) | — |
| 20261130-1312 | 企微任务通知会话回跳修复 | ✅ 已完成开发，登录后直达原会话，任务继续后待答通知仍可打开。 | [设计](system/wecom-app-task-notification-design.md#44-点击回跳决策-4) | [计划](plans/plan-wecom-app-task-notification.md#十一轮通知登录后直达原会话2026-11-30设计-44) |
| 20261116-1430 | 官网客服渠道（web_c） | ✅ 已完成开发，验收通过：C 端免登录聊天渠道，签名/匿名双身份、SSE 流式、附件与代理下载、留资/防滥用/计费接入；uid 模式会话 chat_id 改 NULL+metadata 标记（聊易生产撞线）；单测/SQL 集成回归通过。 | [设计](system/web-c-channel-design.md) | — |
| 20261113-1126 | 企业微信/飞书/钉钉个人任务通知 | ✅ 已完成开发，企微按开关绑定，澄清和失败提醒按智能体择一发送。 | [设计](system/wecom-app-task-notification-design.md) | [计划](plans/plan-wecom-app-task-notification.md) |
| 20261110-1313 | 企业微信首次启动发送与定时消息发送 | ✅ 已完成开发（定时群发已验证，待完整验收） | [首次启动](design/wecom/wecom-conversation-operations-design.md#921-监控配置首次启动发送p0) / [定时发送](design/wecom/wecom-scheduled-send-design.md) / [文本发送](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-scheduled-send.md) |
| 20261106-2052 | wecom-cli 登录探测移除 OCR | ✅ 已完成开发；登录态按窗口枚举判断，扫码截图保留，待真机复验。 | [设计](design/wecom/wecom-cli-design.md) | — |
| 20261106-1200 | 企微文本发送双点标定与去 OCR | ✅ 已完成开发；双点缓存复用单聊发送及本地库核验真机通过，未部署。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w24-文本发送双点标定与去-ocr2026-11-06) |
| 20261107-0001 | 企微会话搜索与进入去 OCR | ✅ 已完成开发；独测、真机及 CR 通过，未部署。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w25-会话搜索与进入去-ocr2026-11-07) |
| 20261107-0037 | 企微图片与文件发送去 OCR | ✅ 已完成开发；独测和 CR 通过，媒体真机与真实库样本待验。 | [设计](design/wecom/wecom-cli-design.md) | [计划](plans/plan-wecom-cli-group-chat-experiment.md#w26-图片与文件发送去-ocr2026-11-07) |
| 20261105-2300 | wecom-personal-rpa 全量删除（废弃功能清退） | ✅ 已完成开发（cleanup SQL 与 nginx 同步待择机执行） | 已被 runtime+wecom-cli 取代的企微个人号 RPA 整链路删除。 | — | [删除计划](plans/plan-wecom-personal-rpa-removal.md) |
| 20261105-1011 | 企微群聊目录平台标签 | ✅ 已完成开发；群聊不显示会话级平台，仅微信发言人显示标记，待真机视觉验收。 | [设计](design/wecom/wecom-conversation-operations-design.md#621-后续任务群聊平台标签与逐消息发言人) | — |
| 20261008-1603 | 飞书、钉钉对话服务接入 AgentRunner | ✅ 已完成开发，第三轮复审通过，待部署真机验收。 | [接入边界](system/agent-application-architecture-design.md#81-后续接入的固定边界) | [飞书](channel/feishu/implementation_plan.md#agentrunner-接入后续独立事项) / [钉钉](channel/dingtalk/implementation_plan.md#agentrunner-接入后续独立事项) |
| 20261010-wecom-runner | 企业微信应用渠道接入 AgentRunner | ✅ 已完成开发，保留原渠道流程；待部署及真机验收。 | [接入设计](plans/plan-wecom-agent-runner-integration.md#2-接入设计) / [共同契约](system/runner-desktop-runtime-integration-contract.md) | [开发计划](plans/plan-wecom-agent-runner-integration.md) |
| 20261012-1200 | wecom_kf 并发限频修复（sync_msg 45009 重试 + 拉取去重） | ✅ 已完成并部署：45009 指数退避重试 + 同 open_kfid 拉取任务去重合并（ad71afb97），修复演示限频事故。 | [事故复盘](incidents/wecom-kf-sync-msg-45009-incident.md) | — |
| 20261009-1452 | 微信客服完整 Markdown 交付 | ✅ 已完成开发：文件路径答复一律原文前缀呈现（2026-10-26 短表格前缀修订 §14.10），原生完整 MD；MD 渲染已真机部分验收。 | [设计](channel/wecom_kf/wecom_kf_design.md#十四2026-10-09-长答复交付调整) | — |
| 20261008-1340 | 微信客服原渠道恢复与 AgentRunner 接入 | ✅ 已完成开发：原渠道接入独立 Runner，误重构已移除，迁移历史保留；agent2 已发布并真机验收通过（文本/语音/合并/取代）。 | [设计](system/agent-application-architecture-design.md) | — |
| 20260916-1830 | 公众号自有号清单源（历史文章导入，主通道） | ✅ 已完成开发：租户扫码绑定自有号，定期拉「发表记录」清单走既有 URL 直采入库（首次回填上限+增量重叠即停，r3 修生产超量回填事故）；2026-10-09 验收通过。 | [设计](system/wechat-mp/wechat-mp-list-source-design.md) | — |
| 20260914-1901 | 微信公众号内容入知识库 | ✅ 已完成开发：回调/URL 直采/手动粘贴/freepublish 接口对账多通道入库，图片 VL 解析（门禁放开+r2 白描指令/200 张护栏）、content_md 组装、500 字总结、按 token 计费；WP0–WP13 全交付，2026-10-09 验收通过。 | [设计](system/wechat-mp/wechat-mp-knowledge-ingestion-design.md) | — |
| 20261013-1626 | 公众号同步错误重建计费修复 | ✅ 已完成开发（待提交部署）：生产审计发现复核风控拦截→自动重试→内容零变更老文章被全量重建计费（近 7 天 21 篇约 45 积分）；hash 未变豁免扩展到 retry 条目 + 复核遇 risk_blocked 记 skipped 不退避（last_checked_at 照常推进防循环重查）；隔离验证 501 passed，CR 修复 1 处 P1。 | [设计修订记录](system/wechat-mp/wechat-mp-knowledge-ingestion-design.md) | — |
| 20260820-2131 | 微信客服处理超时等待提示 | ✅ 已完成开发（2026-08-20 开发+单测完成，已部署真机验证）。 | — | — |
| 20260819-1322 | 微信客服回复长图化 + 废除渠道约束提示词 | ✅ 已完成开发（2026-08-19 开发+单测完成，已部署真机验证）。 | 配额方案（含 2026-08 变更，已清理） | — |
| 20260822-1022 | wecom_kf 多媒体消息支持 | ✅ 已完成开发。 | — | — |
| 20260619-2043 | 钉钉渠道接入 | ✅ 已完成开发。钉钉开放平台企业机器人接入，支持单聊/群聊消息收发、签名验证（HmacSHA256）、媒体文件处理、长消息拆分。 | 设计（旧文档已移除） / [接入手册](guides/channels/onboarding_guide.md) | [计划](channel/dingtalk/implementation_plan.md) |
| 20260903-1501 | 飞书渠道接入代码审核 | ✅ 已完成开发。 | — | [审核报告](plans/feishu-channel-code-review.md) |
| 20260518-2230 | 企业微信集成 | 应用消息收发、回调处理 | 设计（已清理） | — |
| 20260518-2216 | 飞书 / 钉钉集成 | 飞书和钉钉渠道适配器实现 | 设计（旧文档已移除） | — |
| 20260619-1950 | 飞书渠道对接（完整实施） | 修复 FeishuAdapter 错误实现（AES 密钥、签名验证），补齐 crypto/media 子模块、连接池复用、长消息拆分、速率限制、欢迎消息，… | [方案](channel/feishu/implementation_plan.md) / [实施](guides/channels/integration_guide.md) | — |
| 20260629-2159 | 微信客服转人工工具优化（schema + 渠道隔离） | ✅ 已完成开发 优化 transfer_to_human：①reason 改为必填；②渠道隔离完全由工具 execute 段的 get_kf_context 判断，… | 设计（已清理） | — |
| 20260820-1623 | 渠道上下文丢失修复（channel_messages 事务化 + 连续 user 兜底 + 合并写入时机 + send_response 统一封装） | 已通过用户手工测试。P0-1/P0-2/P0-3 全部落地，**一次改造全渠道复用**（wecom_kf/wecom/dingtalk/feishu 等调用点统一走 `ChannelSessionManager.process_and_persist`）。 | [调研](incidents/wecom-kf-context-loss-research.md) | — |
| 20260629-2200 | wecom_kf 用户撤回消息处理（同批次剔除 + 跨批次标记 + 后台可见） | 已完成：①撤回事件识别（origin=4，event_type=user_recall_msg，读 event.recall_msgid 而非 event.msgid）+ 事件去重；… | — | 开发计划（已清理） |
| 20260820-1624 | 渠道/web 上下文重建两大病根修复（来源分流 + 窗口裁剪方向） | #33 的 P0 修复未覆盖的两个真因，均为读取侧 bug。 | [调研](incidents/wecom-kf-context-loss-research.md) §9~§10 | — |
| 20260708-1135 | chat_records 表 web/channel 隔离 | ✅ 已完成开发。 | — | — |
| 20260708-1136 | 渠道语音 ASR 补齐（wecom / feishu / dingtalk） | ✅ 已完成开发。渠道场景下语音消息在渠道层完成阿里云 ASR 转文字后送入 agent，LLM 不再承担语音识别。 | — | — |
| 20260701-2142 | wecom_kf 单轮回复配额管控（提示词注入 + 渲染层兜底） | ✅ 已完成开发。**背景**：客户一句「发我英文版和日语版」触发智能体单轮产出 7 个发送单元（文字+表格图+Word ×2 语言+中文总结），微信客服 send_msg 5 条/48h 上限被击穿，最后 2 个 Word 文档丢失。 | — | 开发计划（已清理） |
| 20260828-1111 | 微信客服 95013 (conversation end) 错误修复 | ✅ 已完成开发 **2026-08-28 生产报错调查（2026-08-29 完成）**：13:24 前后 44 次 `errcode=95013` 刷屏 + 25 条客户消息被丢弃。 | — | — |
| 20260818-0924 | 企微客服账号引流归因（客服账号管理 + 二维码 + C端客户引流统计） | 🔧 已完成开发 | **Phase 1 后端 + Phase 2 前端已开发完成**（2026-08-18）：企微 API 5 方法（account_add/del/update/list + add_contact_w… | [方案](channel/wecom_kf/kf-account-referral-plan.md)（含开发计划） | — |
| 20260821-2010 | 微信客服售前咨询客户留资（手机号 / 顾问微信二维码） | 🔧 已完成开发 | **适用边界**：仅售前咨询场景需改造；售后客服支持场景无需改造，现有功能即满足。 | [设计](subagent/pre-sales/lead-capture-design.md) | [开发计划](subagent/pre-sales/lead-capture-dev-plan.md) |
| 20260829-1450 | 微信客服员工-客户对话可见性 | ✅ 已完成开发 **2026-08-29 开发完成**。 | — | — |
| 20260904-1308 | 售前推送代码级兜底（recap 任务 external_push） | 🔧 已完成开发 | 售前推送代码级兜底：recap 任务收尾时 external_push 直推第三方，替代实测不生效的提示词驱动方案。 | [方案](subagent/pre-sales/external-push-code-hook-design.md) | — |
| 20260904-1309 | 子智能体 Recap 机制（轮后异步沉淀任务） | 🔧 已完成开发 | **定位**：SUBAGENT.md 目前只有对话期配置（tools/skills/context），缺「每轮问答结束后沉淀类动作」的表达位。 | [机制设计](subagent/recap-mechanism-design.md) | — |
| 20260908-1729 | 售前推送链路修复（头像/性别注入 + http_api 审计 + 隐藏命令清留资） | 🔧 已完成开发 | 售前推送链路修复：头像/性别注入 + http_api 通道问题（2026-09-08 agent2 排查确认三问题）。 | — | — |

## SaaS 多租户

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20260518-2231 | 多租户 SaaS 架构 | 租户隔离、订阅计费、权限管理、管理后台 | 设计（已清理） | — |
| 20260518-2232 | 租户级 Skills | 每个租户维护自己的 Skills 文件夹，按需加载 | [设计](system/saas/tenant_skills_design.md) | — |
| 20260518-2233 | 订阅权限合并 | 订阅计划与功能权限的统一管理 | 设计（文档已清理） | — |
| 20260924-2047 | ✅ 网页端会话页面 | 管理员查看 web 端聊天记录：三栏布局（用户列表+用户名搜索 / 会话列表+智能体名称搜索 / 消息记录），菜单入口在「办公软件会话」下，仅管理员可见。后端 /api/saas/web-sessions/*（chat_sessions/chat_messages，租户隔离）。 | — | — |

## 前端

| 编号 | 功能 | 说明 | 设计文档 | 开发计划 |
|---|------|------|---------|---------|
| 20261105-1416 | UI 内嵌帮助文字（P0+P1 批次） | ✅ 已完成开发：新建 HelpExpand 组件，《智能体后台操作指引》P0（定制页/授权矩阵/客服账号/防滥用）+P1（复制副本/栏目移动/回复风格/通知规则）批次全部内嵌页面；同步规范与覆盖位置台账见 frontend_dev.md「UI 内嵌帮助文字同步规范」。 | [前端规范](../.claude/rules/frontend_dev.md) | — |
| 20261201-0957 | AskUser 多题交互优化 | ✅ 已完成开发，Web 卡片支持必答拦截、单选自动推进及末题提交。 | [设计](system/design-ask-user-interactive-question.md#web-multi-question-ui) | [计划](plans/plan-ask-user-multi-question-ui.md) |
| 20261109-1628 | 企业微信代理任务详情自动刷新 | ✅ 已完成开发。运行中定时更新会话统计和批次记录。 | [设计](design/wecom/wecom-conversation-operations-design.md#92-页面与任务配置) | [计划](plans/plan-wecom-proxy-event-driven.md#p15-运行中代理任务详情自动刷新) |
| 20261109-1607 | 企业微信代理批次长回复预览 | ✅ 已完成开发。精简发送提示，长回复支持预览与全文复制。 | [设计](design/wecom/wecom-conversation-operations-design.md#92-页面与任务配置) | [计划](plans/plan-wecom-proxy-event-driven.md#p14-批次长回复预览与全文复制) |
| 20261109-1555 | 企业微信代理任务详情精简 | ✅ 已完成开发。精简详情操作和批次展示，按原消息配对回复。 | [设计](design/wecom/wecom-conversation-operations-design.md#92-页面与任务配置) | [计划](plans/plan-wecom-proxy-event-driven.md#p13-代理任务详情与原消息配对展示) |
| 20261109-1545 | 企业微信代理任务列表精简 | ✅ 已完成开发。移除五列并显示执行智能体的名称。 | [设计](design/wecom/wecom-conversation-operations-design.md#92-页面与任务配置) | [计划](plans/plan-wecom-proxy-event-driven.md#p12-精简代理任务列表) |
| 20261109-1503 | 侧栏最近会话与定时任务标签 | ✅ 已完成开发。两个标签可直接切换，选中项显示主题色下划线。 | [设计](system/scheduled-task-runner-refactor-design.md) | — |
| 20261109-1442 | 企业微信会话记录布局调整 | ✅ 已完成开发。参考客服对话页调整会话列表和消息气泡。 | [设计](design/wecom/wecom-conversation-operations-design.md#61-会话记录页面) | — |
| 20261021-1126 | Web Agent 单条回复分享 | ✅ 已完成开发：所选回复独立分享，图标与时间同行，弹框支持可选密码及图片附件。 | [设计](system/web-agent-reply-sharing-design.md) | — |
| 20260602-0956 | 前端 Office 预览 | ✅ 已完成开发：Word/Excel/PPT 三格式预览（整页/整表缩放、10MB/20MB/1000 行硬门槛、FileTypeIcon 类型徽标、懒加载分包），511 项单测与手动验收全过。 | [设计](research/frontend-office-preview-design.md) | — |
| 20260922-1931 | 租户前台知识库「访问授权」矩阵 | ✅ 已完成开发：知识库页面「访问授权」矩阵弹框（行=一级栏目、列=数字员工）三态复选框自助配置栏目授权——半选=未配置默认全允许、首勾 confirm 收窄、取消全部勾选恢复默认、保存原样保留跨租户共享项（复用现有接口后端零改动）；三态语义同步管理后台 TenantMgmt「知识库关联」弹框（本租户栏目三态、共享栏目二态）。2026-10-10 agent2 全链路验证：矩阵渲染/首勾确认文案/半选→勾选流转/保存落库（own 项 owner_tenant_id=null）/共享项原样保留/取消勾选恢复未配置/后台三态一致；验证后租户配置已还原。 | — | — |
| 20260720-1459 | 执行中任务切走不打断（后台继续执行 + 侧栏完成角标；原名「多会话后台流式」） | ✅ 已完成开发：会话后台执行不阻塞切换。2026-10-10 agent2 E2E 五步验证：长任务发出→侧栏 spinner；点新会话无 confirm 弹窗、后台任务继续执行并完成落库（assistant 回复持久化）；点回原会话显示完整回复、角标清除；新建会话携带所选数字员工无弹窗。「spinner→完成小点」瞬时视觉因截图缓存未独立留证，功能由后端落库与返回展示证实。 | [设计](system/multi-session-background-streaming-design.md) | — |
| 20260526-1120 | 前端样式统一 | 统一 UI 组件库、语义化 Token、变体系统 | 设计（已清理） | 计划（已清理） |
| 20260602-1420 | 租户定制提示词前端入口（恢复 + 上线侧栏菜单） | ✅ 已完成开发。 | [设计](infrastructure/prompt-lifecycle-design.md) | — |
| 20260602-1421 | 定制提示词页模板文件上传 | ✅ 已完成开发。 | [设计](infrastructure/prompt-lifecycle-design.md) | — |
| 20260611-1625 | 前端 MyTextarea 通用组件 | ✅ 已完成开发。通用大文本框组件：全屏编辑、MD 预览、字数统计，预留 AI 优化/占位符识别 slot。 | 选型+设计（已清理） | — |
