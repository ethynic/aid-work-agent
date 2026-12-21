# 故障复盘索引

> 线上故障与生产事故的复盘文档独立索引（2026-10-09 由 `docs/ideas.md`「故障复盘索引」分区迁出）。本文件是纯索引：`摘要` 只写一句话要点，过程与结论见各复盘文档。
> 新增故障复盘 → 先在本索引登记一行，再写复盘文档；复盘不进入 `ideas.md`/`ideas_finished.md` 开发条目（由修复任务条目另行关联）。

## 事故复盘

| 故障主题 | 文档 | 摘要 |
|---------|------|------|
| LLM 跨轮前缀缓存失配致单轮积分暴涨（部署后复查 + 指纹定位手册） | [12 月 17 日排查](llm-prefix-cache-mismatch-credit-investigation-20261217.md) | 09f9f04 部署后压缩修复已生效（命中率恢复 80%+）；12-21 指纹插桩定位实锤：时间戳前缀（48 字符）+ prompt_augmentations 不落库致每轮重建前缀失配，叠加七牛服务端 0% 命中；已开发实发形态重放修复（wire 存 metadata + 重建重放 + P0-3 标记豁免），待部署验证（手册 §7）。 |
| 数据分析时间列加载时被清洗清空 | [12 月 7 日复盘](data-analysis-datetime-column-wiped-20261207.md) | 数据库 DATETIME 与 Excel 日期单元格读出的原生时间列被值清洗判成数值列后整列置空，模型回答「没有时间」；修复为原生时间列原样保留。 |
| 企业微信桌面发送失稳与群名误改 | [12 月 3 日本机复盘](wecom-desktop-input-reliability-20261203.md) | 复现修饰键丢失、冷标定后搜索及正文落地异常，修复后 Runtime 实发 50/50。 |
| 企业微信定时发送未形成出站记录 | [agent2 调查](wecom-scheduled-send-unobserved-20261130.md) | 10:10 任务派发与回执正常，企微本地库四次核验无新记录，发送阶段缺少正文确认。 |
| Windows Runtime 已配对设备重开缓慢 | [本机调查](runtime-paired-startup-delay-20261127.md) | 1.4.0 本次在首次插件检查阶段停留约 90 秒，随后恢复在线。 |
| 国腾 Runtime 断联与重复配对 | [事故调查报告](guoteng-runtime-disconnect-20261110.md) | 11-10：隔离失败配对事务并核验旧执行已停稳后，原设备恢复连续心跳，未重新配对。 |
| Excel全文读取阻塞正式服共享Runner事件循环 | [excel-process-shared-runner-blocking-20261105.md](excel-process-shared-runner-blocking-20261105.md) | 11-05：百万样式尾行触发同步全表读取，13执行跨12用户5租户积压约50分钟（触发方：宏陶陶瓷企微客服TPG80509查询，宏盟荟产品VR图表格.xlsx），人工重启恢复；P0已修待部署、看门狗待裁决。 |
| 企微客服 95003 新客户回复全失败（未验证企业累计接待 100 客户上限） | [wecom-kf-send-95003-unverified-quota-20261105.md](wecom-kf-send-95003-unverified-quota-20261105.md) | 2026-11-05 宏陶租户 13 次 95003：未验证企业微信客服累计只能接待 100 个客户咨询，15:26:30 接待满后新客户回复全失败、老客户不受影响；与租户核实未验证（未缴 300 元认证费）；根解=企业验证，需人工跟进撞线后约 10 个新客户 |
| Runner 终态事务永久失败致 30 秒重试风暴（243 生产） | [runner-finalize-orphan-retry-storm-20261030.md](runner-finalize-orphan-retry-storm-20261030.md) | 2026-10-30 周巡检发现：会话与 chat_records 被删致 `write_history` 抛 `FINALIZE_SESSION_OWNER_CHANGED`，finalizing 行的异常分支只调 no-op 的 `interrupt_attempt`，租约过期后被反复领取、每 30 秒重试一次累计 1809 次；当日 14:00 事务终结止血，修复 = finalizer 有限重试（5 次）+ 孤儿放弃（释放 claim/回执/租约），待发版 |
| 数字员工实例入口普通用户消息 403 与数据分析「没有数据」误报 | [tenant-instance-agent-403-incident-20261026.md](tenant-instance-agent-403-incident-20261026.md) | 2026-10-26 agent2：授权按实例 ID 写 user_agent_permissions、runner `_profile` 归并 base 后查询致 PROFILE_FORBIDDEN 403（修复=权限查询兼容实例/base 双 ID，已开发待提交）；10-23「没有数据」为主智能体会话按名单看不到受限数据表（设计内），403 修复后经实例入口即正常 |
| 诺度wecom_kf客户发消息红色感叹号（腾讯侧未收消息） | [wecom-kf-customer-send-failure-20261025.md](wecom-kf-customer-send-failure-20261025.md) | 2026-10-25 15:00起：我方回调/sync/出站全正常，客户消息未进腾讯系统（10-25 14:38后仅enter_session无text/voice）；servicer/list对全部kfid报95000，疑企微后台「通过API管理」被关；排查中待诺度管理员反馈 |
| 发版强杀残留 Redis 锁致后台调度器全部永久罢工（宏陶商城同步停摆 44h） | [scheduler-ghost-lock-stall-20261021.md](scheduler-ghost-lock-stall-20261021.md) | 2026-10-21 生产发版：旧容器 7s 内被强杀未释放调度锁，新容器启动一次性抢锁失败即永久放弃，hongtao_shop/wechat_mp/腾讯文档/主定时任务 4 个调度器全灭且不自愈；修复 = 抢锁失败仍启动驱动循环自愈接管 |
| agent2 BOSS 新会话续筛全拒绝：渲染辅助窗口持续隐藏拒绝 | [boss-agent2-widget-stuck-hidden-20261030.md](boss-agent2-widget-stuck-hidden-20261030.md) | 11-02本机导航/筛选/输入/读简历及标准会话搜索通过；原首次隐藏触发仍未知。 |
| 2026-10-23 BOSS问题统一开发交接 | [boss-agent2-issues-and-minimal-repair-handoff-20261023.md](boss-agent2-issues-and-minimal-repair-handoff-20261023.md) | 0.3.27原会话单调用归位续做、随后续读入库均已真验。 |
| agent2页面正常但续筛被隐藏渲染窗口守卫拒绝 | （已并入上方交接文档 §6） | 2026-10-23：Win32零输入拒绝未进入确定性恢复，网页诊断正常仍转窗口诊断失败，非CDP读取超时。 |
| 招聘筛选235秒慢操作与登录后恢复封锁 | [recruiting-runtime-filter-timeout-and-resume-blocked-20261020.md](recruiting-runtime-filter-timeout-and-resume-blocked-20261020.md) | 2026-10-20：慢输入待后续；存量未知执行已支持受管资源停稳解锁，独立验证通过。 |
| 数字员工定制弹框扩展提示词不回显：迁移块原地改写致错键数据残留 | [tenant-agent-instance-migration-drift-incident.md](tenant-agent-instance-migration-drift-incident.md) | 2026-10-16 测试环境：10-14 迁移块草稿版落库后原地改写但 datetime 未变，水位已过的库永久漏跑，直用实例行 agent_id 错用 tenant_id 致弹框/列表覆盖项命不中（运行时靠 registry 回退掩盖）；补偿块纠偏结构与数据 + 运行时收敛为实例行权威（空即清空） |
| Web 会话 subagent_id 为空显示「主智能体」 | [web-session-subagent-display-mislabel-incident.md](web-session-subagent-display-mislabel-incident.md) | 2026-09-07 生产：隐式建会话不写 subagent_id 致显示错标，实际执行/计费均正确（after-sales）；2026-10-16 复核问题已不存在，残余风险=隐式建会话路径仍不回写，新增聊天入口需检查 |
| 微信客服读取异常宽表导致 Runner 中断 | [wecom-kf-excel-read-runner-interrupted-20261015.md](wecom-kf-excel-read-runner-interrupted-20261015.md) | 2026-10-15生产：Excel重复维度扫描阻塞222秒，旧KB数据未迁metadata；补迁与修复见关联计划。 |
| Runtime协议3配对持续500：存量迁移水位跳过注册字段 | [runtime-registration-migration-watermark-incident.md](runtime-registration-migration-watermark-incident.md) | 2026-10-14：agent2水位18:00高于新增17:00迁移，字段未建；追加22:45幂等补偿。 |
| Runtime安装向导点击安装后直接退出 | [runtime-installer-missing-fixture-env-incident.md](runtime-installer-missing-fixture-env-incident.md) | 2026-10-14：可选测试变量缺失留下NSIS错误标志，正常安装误判失败；隔离测试环境掩盖问题。 |
| qwen3.7-flash 工具结果缓存数组化回显故障复盘 | [qwen-tool-message-cache-echo-incident.md](qwen-tool-message-cache-echo-incident.md) | 2026-08-19 线上故障：显式缓存"末尾标记"把 tool 消息 content 数组化（违反 OpenAI 兼容规范），qwen3.7-flash 概率性(~7%)… |
| 数据分析智能体 max_tokens 截断致空结论误判"无数据" | [analysis-agent-empty-conclusion-incident.md](analysis-agent-empty-conclusion-incident.md) | 2026-08-26 生产故障：AnalysisAgent 硬编码 max_tokens=4000，deepseek-v4-pro 推理模型烧穿预算返回空结论（completion 恰达上限 + co… |
| BOSS 批量读简历 0 份入库且日志无线索 | [boss-resume-batch-empty-incident.md](boss-resume-batch-empty-incident.md) | 2026-09-10 客户现场：boss_resume_batch 大部分卡片点击无反应打不开详情、打开的详情与卡片姓名不符（0.2.9 曾把王亦菲简历存到任玮鹤名下）、… |
| 数据分析智能体单次 392 积分消耗复盘 | [analysis-agent-cost-392-credits-incident.md](analysis-agent-cost-392-credits-incident.md) | 2026-09-20 生产：重分析任务 6 次 analyze_data 内层 200+ 调用致 1319 万 prompt token（95% 在内层循环）；压缩只摘 preview 压不住、tool_calls 参数不压缩；含 create_plan TypeError 崩溃（已修 fc24dfa9 待部署）与内层成本优化细化方案 |
| 用户取消会话计费缺失复盘 | [user-cancel-billing-gap-incident.md](user-cancel-billing-gap-incident.md) | 2026-09-22：web 手动取消的轮次 chat_records 无落账（392 积分事故第 1 次尝试同因未落账）；根因 = 前端先断连后 POST /cancel + main.py CancelledError except 内先 yield 后落账（anyio cancel scope 内 send 再抛 CancelledError 致落账不可达）；修复 = 后端先落账再 yield + 前端先 cancel 后 disconnect；含「菜单切换取消」历史行为澄清（2026-07-20 多会话后台流式后已不存在） |
| 企微客服 20 用户并发演示 sync_msg 限频（45009） | [wecom-kf-sync-msg-45009-incident.md](wecom-kf-sync-msg-45009-incident.md) | 2026-10-11 生产：约 20 用户同时进入致微信 sync_msg 限频 47 秒全失败，积压 31 条串行排空，首批用户端到端等 1-3 分钟；根因 = 回调并发拉取无去重 + 45009 无重试，非 DeepSeek/服务器；修复 = 指数退避重试 + per-open_kfid 拉取去重 |
| agent1 提交连续 500：queue_order 序列被 SQL 直插污染 | [analysis-agent1-runner-submit-500-uniqueviolation-incident.md](analysis-agent1-runner-submit-500-uniqueviolation-incident.md) | 2026-10-13 仿真：10-12 测试脚本直插 agent_runners 17 行显式写 queue_order=34~50 但 BIGSERIAL 序列停在 33，正常提交持续撞 agent_runners_queue_order_key 致 /api/chat/runners 连续 17 次 500 约 4.5 分钟，前端重试烧号到 51 偶然自愈；修复 = 提交入口捕获该约束冲突后 setval 对齐 GREATEST(max,last_value) 重试一次 |

## 经验速查与关联调研

| 主题 | 文档 | 摘要 |
|------|------|------|
| 对话上下文重建避坑速查 | [context-reconstruction-pitfalls.md](context-reconstruction-pitfalls.md) | 消息历史加载/窗口裁剪 5 大陷阱(来源分流、最近N条、对齐user、表分离、默认值漂移) |
| 企业微信客服上下文丢失调研报告 | [wecom-kf-context-loss-research.md](wecom-kf-context-loss-research.md) | wecom_kf 连续提问间上次 assistant 回复未进上下文的问题调研；§9~§10 提炼出读取侧两大病根，修复见 ideas_finished 20260820-1623/1624 |
