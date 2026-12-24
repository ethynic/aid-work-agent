# wechat_rpa 微信渠道（个人微信 RPA）Phase 1 开发计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| M0 | 连接器仓库骨架与解密链路移植 | ✅ 已开发（f1e496920）；lan-72 wx1 真机部署完成（2026-12-23，被动扫描 19/20 库 + doctor 通过，见 [部署文档](../deploy/wechat-rpa-connector-72.md)；密钥格式三断层修复在 fix/wechat-rpa-monitor-keys-format 待合并） | README/vendor 台账 |
| M1 | 读链路端到端（密钥提取 → 监控 → 水位 → 缓冲 → 攒批上报） | ✅ 真机已通（2026-12-23 lan-72 wx1 全链实测：密钥 19/20 → 监控 → 上报 200；根因修复 stdout 块缓冲补丁 E；24h 双实例长跑/分表漂移验收待做） | vendor/wx_monitor_v2 JSON 行补丁 + flush |
| M2 | 平台端入站收口与消息管线 | ✅ 已开发（三接口+同步收口落库+判定管线；隔离库用例 4 绿；p95 联调待环境） | src/saas/api/wechat_rpa.py |
| M3 | 回答与出站链路（置信度分级 → 出站队列 → RPA 发送 → ACK） | ✅ 真机已通（2026-12-23 lan-72 wx1 端到端：@ 直答 + LLM 判定两路径、回复入队、RPA 发送 sent+verified、ACK 闭环；sender 按真机 pelorus 口径重写；self_message 自环双层防护落地；批量/草稿分支与 wx2 真机验收待做） | connector/sender.py（look-based 重写） |
| M4 | 规模化调度与风控 | 🔧 部分完成（风控参数表 Redis 计数+熔断+suppressed 标注已交付；合并窗口即按群收敛；100 群压测脚本待 M6） | src/channels/wechat_rpa/rate_limit.py |
| M5 | 运维告警与管理后台 | ✅ 已开发（告警扫描+通知双闸门+健康页段、绑定配置页+状态机+草稿确认、守护/升级脚本、协议告知文本；真机掉线演练与绑定页走查待环境） | src/channels/wechat_rpa/alerts.py |
| M6 | 规模长跑验证与验收收口 | 📋 待开发 | — |

设计依据：[wechat_rpa 渠道接入设计 V1.1](../design/weixin/wechat-rpa-channel-design.md)（读路径=WCDB 解密直读，2026-12-22）。外部输入：my_wechat 项目交付物 `passive_scan_poc.py` / `wx_monitor_v2.py` / `keytrap.c` / 探针脚本（[生产化交接 v2](../../../../my_wechat/docs/wechat-selkies-解密直读生产化交接-20261222-v2.md)）。本计划覆盖设计 §12 验收清单的工程化拆解；Phase 1 只做触发式回复，主动消息不实现（出站队列留 `kind=proactive` 字段）。

并行策略：M1（连接器侧）与 M2（平台端侧）可并行——先用 §5 接口契约 + 连接器侧 stub/录制报文对齐，再联调。M3 依赖 M2，M4 依赖 M3 主链通，M5 可与 M4 并行。

## M0 连接器仓库骨架与解密链路移植

任务：

1. 仓库顶层建 `wechat_rpa_connector/`：独立入口、独立 Dockerfile/compose 服务（与 wechat-selkies 同 compose 项目）、`connector_data/` 目录规范（引导文件 0600、本地 SQLite）
2. **import 边界 CI 检查**：连接器代码禁止 import `src/` 下任何模块（静态检查入 CI，设计 §3.2）
3. 移植 my_wechat 交付物进连接器仓库（vendored，保持监控器=子进程、HTTP 边界）：`passive_scan_poc.py`（密钥提取首选）、`wx_monitor_v2.py`（现役监控）、`keytrap.c` + `trap_runner.sh`（兜底）、`wx_key_validate.py` 等探针
4. 密钥生产保管方案落地：加密存储 + 受控分发到连接器主机（禁用验证环境的 `/tmp/wxbin/` 做法），密钥 JSON 不入库/入代码/进日志
5. `connector doctor` CLI：desktop API 探活、密钥 HMAC 验证、监控器水位与 WAL 代际、磁盘水位

验收：骨架可构建启动；doctor 在 lan-72 对双实例输出正确诊断；密钥提取两路线在 lan-72 复跑通过（被动扫描 19+17 库、keytrap 兜底可用）。

## M1 读链路端到端（连接器侧）

任务：

1. 绑定实例管理器：引导文件加载（bind_id + token）、逐绑定拉取详情、监控器子进程生命周期管理（崩溃独立重启）
2. 监控器接入：主库基线 + WAL 当前代直读、sort_seq 水位去重、**水位只在成功输出后推进**、失败轮保留水位（`db_unavailable` 语义）；每轮重读 master 应对重登录分表漂移
3. 上报缓冲：本地 SQLite 持久化、攒批策略（普通消息 2-5s 或 50 条先发、`at_self=true` 即时单发、单批 ≤100 条、text 截断上限）、失败整批重试（幂等键去重）
4. `at_self` 解析（U+2005 特殊空格）、目标群过滤（对应 monitored_targets）
5. 心跳上报：账号昵称（漂移检测）、wechat_online、targets_status；心跳响应消费配置下发

单测（连接器独立，不 import src）：判据/解密固定样本回归（my_wechat 实测报文作 fixture）、水位推进/回退、分表漂移模拟、攒批与截断边界、引导文件解析。

验收：lan-72 双实例连续 24h 读链路无丢失（对照手工发消息）；崩溃重启后水位不回退、不重复上报；**分表漂移前后幂等键（`{chat_id}_{local_id}`）不重不漏**（模拟重登录 25 张→5 张场景）。

## M2 平台端入站收口与消息管线

任务：

1. 三接口实现：`inbound/{bind_id}` / `outbound/{bind_id}`(+ack) / `heartbeat/{bind_id}`，鉴权 Bearer token（哈希存储，绑定配置短缓存 TTL≤心跳间隔）；心跳携带 `recent_chats` 候选群清单供管理后台 chat_id 回填（设计 §5.3）
2. **入站同步收口（设计 §5.4 评审定版）**：请求路径 = 鉴权 → Redis SETNX 幂等预检（键前缀登记 CacheKeys）→ 同步批量落库 + session 组装 → `asyncio.create_task` 后台判定/回答（与既有渠道回调「立即 2xx + create_task」形态一致）；**无队列、无消费 worker**，遵守「不新增渠道专用投递管线」纪律
3. 同步落库路径：批量落库（`channel_sessions`/`channel_messages`/`channel_message_dedup`——client_msg_id 映射到主键列 `message_id`，multi-row `INSERT ... ON CONFLICT DO NOTHING`）、session 组装（`tenant_{tid}_wechat_rpa_{chat_id}_{user_id}_{subagent_id}`，走 `src/channels/session.py`；群聊 user_id=绑定账号 wxid）
4. 触发判定三模式（mention_only / mention_or_business / all）+ 同群 30s 合并窗口**合并判定**；判定结果（triggered+reason）落 channel_messages metadata
5. db 变更：`wechat_rpa_outbound` 表 + 索引，**`db_update.yaml` 条目 + `init-postgres.sql` 两文件同步**（database_dev.md 强制）；渠道枚举四处同步（`enums.py` / `enums.ts` / 双 locale errors）
6. 计费（已裁决 2026-12-22 单独计费）：回答链路复用渠道既有通路；触发判定 LLM `source_type='wechat_rpa_trigger'` 独立落账并计积分；不触发/低置信 0 计费记录也落库（billing_audit.md §3 自检附 PR）
7. 渠道消息读写分离核对：只写 `channel_sessions`/`channel_messages`，严禁 `chat_messages`

验收：隔离库 SQL 用例（outbound 表 + dedup ON CONFLICT）；单批 100 条入站同步路径 p95 < 1s（含批量落库、零 LLM）；重复批次 duplicates 计数正确；幂等重放不产生重复落库；后台任务异常进 log_error（丢任务窗口可审计）。

## M3 回答与出站链路

任务：

1. 委托数字员工：组装 UnifiedMessage 进既有渠道调用链（语言按 i18n 作用域 B，口径规则写入渠道 system prompt——「知识库」零出现等）
2. 置信度分级（设计 §6.3）：高置信自动出队；低置信/敏感域（退款/投诉/发票/合同/报价单内置词表）转人工草稿 + 通知；草稿确认页最简实现（列表 + 确认发送/丢弃）
3. 出站队列消费：`expire_at` 过期放弃；回复渲染（@提问者 U+2005、刷屏合并）平台端完成后下发
4. 连接器出站发送 driver：RPA 敲入 + 回读核实（`verified` 语义）；ACK 幂等（本地 sent 去重表，未 ACK 重投不重复敲入）；`sent_unverified` 从严计入熔断
5. 发送最小间隔 3-10s 随机、连续失败熔断（5 次 → 绑定降级 + 告警）

验收：wx2 实例真机收发验证（@ 消息 → 回答 → 上屏核实 → ACK 全链路）；出站过期消息不再发送且落库标注；低置信草稿人工确认后成功发送。

## M4 规模化调度与风控

任务（设计 §6.4 + §8）：

1. 按群收敛出队：每群保留「当前待答问题」（新消息覆盖旧草稿），队列深度 O(群数)
2. 优先级出队（@ 直通 > 业务判定）+ `expire_at` 主动丢弃（`suppressed_stale` 落库）+ 多群轮转公平调度
3. 风控参数表全量生效：单账号日 200 / 单群日 30 / 突发熔断（10min>15 暂停 30min）/ 夜间静默占位 / 发送失败熔断；**计数器全部存 Redis**（键前缀登记 CacheKeys + 主动失效入口）
4. 过载观测：后台任务积压/回答延迟进健康页指标（无队列无 Redis 积压，§6.4 调度限界兜底）；`at_self` 永不丢（同步落库在请求路径，连接器即时单发）
5. 熔断期间入站照常落库、暂停回复（`suppressed_rate_limit`），恢复不补发

验收：模拟 100 群 × 高频入站的压测脚本，验证出队公平性/过期丢弃/熔断恢复全流程；Redis 计数器多 worker 一致性。

## M5 运维告警与管理后台

任务：

1. 告警链路：心跳超时（3 次）→「连接器离线」、`wechat_online:false` →「账号掉线」+ 通知触达（复用 Runner 告警租户级阈值 + 通知规则双闸门）、配置漂移、发送失败熔断——进健康页告警合并
2. 管理后台绑定配置页：创建/编辑绑定、监控对象列表维护（chat_id 回填展示）、token 一次性显示、绑定状态机展示（草稿→待连接→启用→停用→删除）、绑定详情页显示心跳状态与出站记录
3. 容器守护脚本：微信进程卡死恢复（杀进程 → launch → 手机确认提示，不自动重启 selkies）
4. 连接器升级机制：compose pull + 更新脚本（禁 export 环境变量，差异写 .env）
5. 服务协议风险告知文本（业务决策项 1：封号风险自担 + 使用边界为强制限制）

验收：一次真实掉线恢复演练（掉线 → 告警 → 扫码 → 恢复 → 出站 pending 过期放弃）；绑定全生命周期走查。

## M6 规模长跑验证与验收收口

任务：

1. **50 群规模 checkpoint 长跑 ≥7 天**（设计 §12 专项）：WAL 代际切换 + 重登录分表漂移 + 水位不回退；测试群源用测试号自建 + 真实流量注入
2. 高频入站压力演练：速率接近同步处理上限 → 后台任务积压观测（健康页指标）→ 按群收敛/过期丢弃限界生效 → 回落恢复
3. 合并判定 + 按群收敛 + 过期丢弃端到端验证（`suppressed_stale` 审计可查）
4. 设计 §12 验收清单逐项核对收口；遗留项如实登记

验收：长跑报告（丢消息率 0、延迟分布、checkpoint 行为记录）；§12 清单全勾或遗留项有登记。

## 测试与纪律（贯穿各阶段）

- 连接器：独立单测全 mock；import 边界检查入 CI；真机项只在 lan-72/agent2 指定环境
- 平台端：渠道管线集成测试 + `--isolated-db` 隔离库 SQL 用例（outbound/dedup）
- 计费：billing_audit.md §3 checklist 自检记录附 PR（触发判定 LLM、回答主循环、embedding 条件累加、不触发落库）
- 日志：高频上报/轮询 DEBUG、INFO 只留用户活动边界；批次报文 tlog 主题 `wechat_rpa入站`
- 枚举四处同步、i18n（绑定页文案 `$t()` 双 locale）、`npm run check:i18n` 过
- master 禁止直接提交：个人工作分支开发，合并须用户确认

## 风险与前置

| 风险 | 应对 |
|---|---|
| WCDB checkpoint 时机未摸清 | M6 长跑专项；监控器 overlay 内页传递已缓解；异常时升级 my_wechat 侧排查 |
| 微信升级致解密失效 | 版本钉 4.1.13.29；升级 SOP = 被动扫描页 1 判据先试 → keytrap 偏移重定位 |
| RPA 发送稳定性（UI 自动化固有脆弱） | 回读核实 + verified 语义 + 失败熔断，unknown 不自动重发 |
| 测试群流量不足（长跑失真） | 测试号自建群 + 脚本注入真实节奏流量 |
| 密钥泄漏面 | M0 保管方案 + 泄漏面核查入验收；密钥仅存连接器主机与平台外密库 |

## 后续接入（第 ④ 层，2026-12-24 登记）

旧 Windows 微信 CLI（`clients/weixin-cli`）已于 2026-12-24 删除（见 `docs/plans/plan-weixin-cli-removal.md`）。既有基于该 CLI 的微信 Agent（群聊跟踪、好友申请、今日总结）与微信营销自动化保留、暂无可用执行端，后续接入本渠道连接器（第 ④ 层）；其中好友申请依赖的主动加好友能力属设计 §1.3 Phase 2+ 范围，不在 Phase 1。
