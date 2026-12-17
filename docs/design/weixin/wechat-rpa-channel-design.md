# wechat_rpa 微信渠道接入设计（个人微信 RPA）

> 版本：V1.0 · 2026-12-16 · 状态：📋 待评审
> 来源实验：[微信 AI 客服群自动回复测试复盘（2026-12-15）](../../../../my_wechat/wechat-selkies-AI客服群测试复盘-20261215.md)（仓库外，my_wechat 项目）
> 关联设计：[微信营销自动化](weixin-marketing-automation-design.md)（出站定时任务先例）· [微信 CLI](weixin-cli-design.md)（替代传输层候选）· [企微客服 wecom_kf](../channel/wecom_kf/wecom_kf_design.md)（接口形态对齐对象）· [系统表说明](../../system/database_system_table.md)（渠道表分离规则）

---

## 1. 定位与边界

### 1.1 一句话定位

新增 `wechat_rpa` 渠道（显示名「微信」）：通过 RPA 驱动运行在我方服务器容器内的**个人微信**，替代真人监控指定微信群/单聊，对满足触发条件的消息由租户绑定的数字员工基于知识库自动回答。

### 1.2 与 wecom_kf 的关系：双渠道分工，不追求替代

| | wecom_kf（企微客服） | wechat_rpa（微信） |
|---|---|---|
| 账号性质 | 企业微信官方 API | 个人微信 RPA（账号归租户所有） |
| 合规风险 | 低（官方接口） | 高（违反个人微信使用条款，需风控投入，见 §9） |
| 触达位置 | 对方微信「客服消息」菜单 | 对话顶层，与好友聊天同级 |
| 获客入口 | 客服链接/活码可投公域（视频号/小程序/广告） | 仅服务存量好友/群成员，无拉新入口 |
| 主动触达 | 受 API 限制 | 可主动发消息（分档灰度，见 §8.2） |
| 并发吞吐 | API 无瓶颈 | 单账号 RPA 速度硬约束 |
| 适用客户 | 企业正式客服、合规敏感、公域投放承接 | 私域运营、个人 IP、群运营、主动营销 |

销售口径：客户要「官方合规客服」→ wecom_kf；客户要「我的微信变智能、帮我经营私域」→ wechat_rpa。

### 1.3 Phase 1 范围（明确收口）

**只做触发式回复**：群/单聊收到消息 → 触发判定 → 数字员工回答 → RPA 发送。以下明确不做：

- 主动发消息（含定时推送、批量群发）——架构预留出站队列，产品分档灰度（§8.2）
- 添加好友、朋友圈、拉群
- 图片/文件收发（Phase 1 纯文本；媒体消息收到时记录占位并回复「暂不支持」，不解析）

---

## 2. 术语与命名

| 概念 | code/标识 | 显示名 | 落位 |
|---|---|---|---|
| 渠道 | `wechat_rpa` | 微信 | `src/channels/wechat_rpa/`，适配器 `WechatRpaChannel` |
| 渠道适配器 | `WechatRpaChannel` | 微信RPA渠道适配器 | 平台端，复用渠道回调管线 |
| 连接器 | `wechat_rpa_connector` | 微信RPA连接器 | 仓库顶层独立目录 `wechat_rpa_connector/`，跑在 wechat-selkies 所在主机 |
| 绑定 | `bind_id`（沿用 `tenant_channel_configs.config_id` 生成规则） | 微信接入绑定 | 租户 × 微信账号 × 数字员工 × 监控对象列表 |

切分口径：**连接器管「微信消息怎么进出」，渠道适配器管「进来之后怎么处理、由谁回答、怎么计费」。**

渠道枚举登记（前后端四处同步，参照渠道枚举全量补齐先例）：`src/saas/models/enums.py`（`WECHAT_RPA = "wechat_rpa"`，显示名「微信」）+ `frontend/web/api/enums.ts` + 两 locale 的 errors/渠道文案。

---

## 3. 总体架构

```
个人微信用户（群/单聊）
  ↕（微信协议，人不可感知）
wechat-selkies 容器（微信客户端 + pelorus desktop API :3101 + /config SQLite 聊天库）
  ↕（本机 HTTP / SQLite 直读）
wechat_rpa_connector（微信RPA连接器，同主机轻量守护进程）
  ↕ HTTPS（bind token 鉴权，见 §5）
平台端 aid-work-agent
  → WechatRpaChannel（src/channels/wechat_rpa/adapter.py）
  → 触发判定 → 会话/消息落库 → 委托数字员工（既有渠道调用链）
  → 回复出站队列 → 连接器轮询取回 → RPA 敲入 → 回读核实 → ACK
```

### 3.1 组件职责

| 组件 | 职责 | 明确不做 |
|---|---|---|
| 连接器 | 读聊天库增量、上报入站消息、取出站回复、RPA 敲入、发送核实、登录态/健康心跳 | 业务判定、租户概念、LLM、计费、会话管理 |
| 渠道适配器 | 触发判定、租户/绑定校验、会话绑定、委托数字员工、计费落库、置信度分级、出站队列 | RPA 操作 |
| selkies 容器 | 微信客户端运行环境与 desktop API | 业务逻辑（保持原样，不改其代码） |

### 3.2 连接器独立性约束（硬边界）

- 仓库顶层目录 `wechat_rpa_connector/`，与 `src/` 平级；**禁止 import `src/` 下任何模块**（import 边界硬保证独立性）
- 独立入口 + 独立 Dockerfile/compose 服务；与 wechat-selkies 同主机部署，同 docker 网络访问 desktop API 与聊天库
- 依赖面：stdlib + HTTP 客户端（httpx/requests），无 DB 连接、无 Redis、无 LLM
- 状态自持：last_seen 游标、发送去重、出站暂存落本地 SQLite（`connector_data/` 目录），崩溃重启不丢消息、不重复发送

### 3.3 传输层抽象

连接器内部定义 transport 接口（读消息/发送文本/读窗口状态/截图核实），Phase 1 实现 `selkies` driver（已实验验证）。预留 `weixin-cli`（Windows 桌面 CLI）driver 可能性，但 Phase 1 不实现——传输层更换是连接器内部事务，不影响平台端任何接口。

---

## 4. 绑定模型

### 4.1 存储与鉴权

复用 `tenant_channel_configs` 表，`channel_type = 'wechat_rpa'`：

| 字段 | 取值 |
|---|---|
| `config_id` | bind_id，`bind_` 前缀 + 随机串 |
| `tenant_id` | 租户 |
| `subagent_type` | 绑定的数字员工（回答者） |
| `config` (JSONB) | 见下 |

`config` JSONB 字段：

```json
{
  "connector_token_hash": "sha256:...",      // 连接器鉴权 token 哈希，创建绑定时生成，明文只显示一次
  "selkies_endpoint": "http://192.168.200.72:3101",
  "monitored_targets": [                      // 监控对象列表（群或单聊）
    {"target_type": "group", "chat_name": "客户交流群1", "chat_id": null}
  ],
  "trigger_mode": "mention_or_business",      // mention_only | mention_or_business | all
  "reply_style": "default",                   // 预留，回复风格
  "rate_profile": "default"                   // 风控档位（§8.1）
}
```

要点：

- `chat_id` 初期为空（RPA 侧按会话名定位，聊天库增量后回填稳定 id），回填后以 id 为准、名字仅作展示
- 监控对象列表在**平台端维护**（管理后台配置页），连接器启动时拉取、变更经心跳响应下发——连接器不持久业务配置，重建即恢复
- token 鉴权口径对齐 wecom_kf callback（`_TICKET_DOWNLOAD_PATHS` 白名单思路不适用，这里是常驻 token 不是短期票据）；token 轮换走绑定编辑流程

### 4.2 绑定生命周期

```
创建（草稿）→ 待连接（连接器首次心跳上报账号/实例信息并核对）→ 启用
  → 停用（出站队列清空、连接器停止监控）→ 删除（保留审计记录）
```

- 一个绑定 = 一个微信账号（selkies 实例）× 一个数字员工 × N 个监控对象；同租户可建多个绑定（不同账号/不同员工）
- 同一微信群不可同时出现在两个启用态绑定中（唯一性在创建/启用时校验）
- 账号/实例核对：连接器心跳上报当前登录账号昵称，与绑定配置不符则绑定进入「配置漂移」告警态，不自动回复

---

## 5. 接口定义（连接器 ↔ 平台端）

接口形态刻意对齐 wecom_kf callback：入站是带鉴权的批量 POST，出站是轮询 + ACK。全部挂在平台端 `/api/channels/wechat_rpa/` 下，鉴权头 `Authorization: Bearer {connector_token}`。

### 5.1 入站上报

```
POST /api/channels/wechat_rpa/inbound/{bind_id}
Body:
{
  "batch_id": "conn-{uuid}",                  // 连接器生成，平台按此幂等
  "messages": [
    {
      "client_msg_id": "{chat_id}_{msg_rowid}",  // 幂等键：聊天库 rowid，连接器保证稳定
      "target_id": "group:客户交流群1",           // target_type:id，对应 monitored_targets
      "chat_type": "group",                      // group | direct
      "sender_name": "陆伟",                     // 聊天库 sender；群聊取发言人，单聊取对端
      "text": "@小团长 这个多少钱",
      "msg_ts": 1734312000,                      // 聊天库时间戳（秒）
      "at_self": true                            // 连接器解析 @本人（U+2005 特殊空格）结果
    }
  ]
}
Resp: 202 {"accepted": 3, "duplicates": 0}     // 只 ack，不阻塞等待回答
```

- 平台侧复用 `channel_message_dedup` + `idempotency.py`：`client_msg_id` 唯一约束，重复批次返回 duplicates
- 连接器失败重试整批重发，靠幂等键去重；batch 原始报文落 `log/temp/`（tlog 主题 `wechat_rpa入站`）供排查

### 5.2 出站轮询与 ACK

```
GET /api/channels/wechat_rpa/outbound/{bind_id}?cursor={last_outbound_id}&limit=5
Resp:
{
  "cursor": 42,
  "items": [
    {
      "outbound_id": 42,
      "target_id": "group:客户交流群1",
      "chat_type": "group",
      "kind": "reply",                           // reply（Phase 1 只有此档）
      "reply_to_client_msg_id": "..._107",       // 关联入站消息；主动消息时为 null
      "text": "@陆伟 篮球鞋 159.9 元…",           // 平台端已按口径渲染（@称呼、合并）
      "reference_msg": null,                     // 预留：引用回复目标（Phase 2）
      "expire_at": 1734315600                    // 过期放弃发送（超时的回复不再发）
    }
  ]
}

POST /api/channels/wechat_rpa/outbound/{bind_id}/ack
Body: {"results": [{"outbound_id": 42, "status": "sent"|"failed"|"expired", "error": null, "verified": true}]}
```

- `verified: true` 表示连接器已回读树/截图核实上屏（实验链路保留），未核实只允许 `sent_unverified`（风控熔断计数并入 failed 口径从严处理）
- ACK 前消息保持 pending，连接器崩溃重启后未 ACK 的消息重新投递（幂等由连接器本地 sent 去重表保证不重复敲入）

### 5.3 心跳与状态

```
POST /api/channels/wechat_rpa/heartbeat/{bind_id}
Body:
{
  "connector_version": "1.0.0",
  "account_name": "小团长",                    // 当前登录账号昵称（漂移检测）
  "wechat_online": true,                       // 微信进程在线
  "targets_status": [{"target_id": "group:客户交流群1", "visible": true}]
}
Resp: {"ok": true, "targets_updated": [...], "poll_interval_sec": 60}   // 监控列表变更 + 轮询间隔下发
```

心跳间隔 60s，连续 3 次超时 → 绑定进入「连接器离线」告警态（进健康页告警合并，复用 Runner 告警租户级阈值设施）。`wechat_online: false` 持续 → 「账号掉线」告警 + 短信/通知触达租户管理员（复用通知规则双闸门）。

---

## 6. 平台端消息处理管线

```
inbound POST
  → 鉴权 + 绑定校验（启用态、token、租户一致）
  → 幂等去重（client_msg_id）
  → 落库：channel_sessions / channel_messages（渠道分离规则，禁写 chat_messages）
  → 触发判定（§6.1）
  → 不触发：终态（audit-only）；触发：组装 UnifiedMessage 进既有渠道调用链
  → 数字员工回答（复用渠道调用与积分检查既有链路，回答语言按 i18n 作用域 B）
  → 置信度分级（§6.3）→ 高置信：写出站队列；低置信/敏感：转人工草稿 + 通知
  → 计费落库：chat_records，source_type = "wechat_rpa"（独立口径，见 §7）
```

session_id 格式：`tenant_{tid}_wechat_rpa_{chat_id}_{user_id}_{subagent_id}`（经 `src/channels/session.py` 既有生成器，`channel_type="wechat_rpa"`）。群聊以群为会话维度，单聊以对端用户为维度。

### 6.1 触发判定（在后段，可计费、可审计、可调优）

按绑定 `trigger_mode`：

| mode | 规则 |
|---|---|
| `mention_only` | `at_self == true` 才回复 |
| `mention_or_business` | `at_self`，或 LLM 判定「业务咨询/产品问题」（flash 模型，max_tokens 限制仅约束生成长度，判定 prompt 独立计费 source_type=wechat_rpa_trigger） |
| `all` | 全部回复（不推荐生产使用，仅测试） |

- LLM 判定仅对**通过粗筛**的群消息调用（自己发的消息、纯表情、与上一条重复的刷屏文本先过滤），控制成本
- 判定结果（triggered + reason）落 channel_messages metadata，审计可回溯「为什么回了/为什么没回」
- 1:1 单聊默认全部回复（`mention_or_business` 下单聊不要求 @）

### 6.2 回复口径与渲染

承接实验验证的口径规则，渲染在平台端完成后交给连接器（连接器不做任何文本加工）：

- @提问者：Phase 1 文字 @（U+2005），真 @（成员选择器 RPA）列 Phase 2（复盘 P1 #3）
- 引用回复：Phase 2（需要右键菜单坐标点击 RPA，复盘 §3.2）
- 刷屏合并：平台端把连续多条触发消息合并为一次回答（合并窗口 30s，实验已验证）
- 「知识库」三字零出现、不承诺 KB 外内容、拿不准说「帮您确认下」——写入渠道 system prompt 组装（复用租户扩展提示词 + 语言规则拼接顺序，见 i18n 设计）

### 6.3 置信度分级与人工确认

| 级别 | 判定 | 处理 |
|---|---|---|
| 高置信 | 检索命中且分数达标 + 不涉价格承诺/隐私 | 自动进出站队列 |
| 低置信 | 未命中/低分、涉及报价/退款/投诉等敏感域 | 生成草稿，通知租户管理员在后台确认后发送（人工确认机制产品化，复盘 P1 #6） |
| 不回答 | 未触发 | 仅落库 |

- 草稿确认页面进租户后台（渠道绑定详情页内，Phase 1 可用最简实现：列表 + 确认发送/丢弃）
- 敏感域关键词表可配置，初版内置：退款、投诉、发票、合同、报价单

---

## 7. 会话、消息与计费落库

| 数据 | 表 | 说明 |
|---|---|---|
| 会话 | `channel_sessions` | `channel_type='wechat_rpa'`；metadata 记 bind_id、target_id |
| 消息 | `channel_messages` | 双向（收/发）全量落库；**严禁写 `chat_messages`**（web/渠道分离规则） |
| 去重 | `channel_message_dedup` | `client_msg_id` |
| 出站队列 | `wechat_rpa_outbound`（新增，见 §11 db 变更） | pending/sent/failed/expired + ACK 结果 + verified |
| 计费 | `chat_records` | `source_type='wechat_rpa'`；触发判定 LLM 调用 `source_type='wechat_rpa_trigger'` |

计费按 billing_audit.md §3 自检：回答链路复用渠道既有计费通路（主循环 + 工具内统一计费），触发判定 LLM 独立落账；入站不触发、低置信转人工草稿也必须有对应记录（0 计费记录也要落，保证「没回」可审计）。RAG embedding 计费由 retriever 条件累加既有机制覆盖。

---

## 8. 风控与限频

### 8.1 风控参数表（Phase 1 默认值，可按 rate_profile 调整）

| 参数 | 默认值 | 说明 |
|---|---|---|
| 发送最小间隔 | 3–10s 随机 | 连接器执行，拟人节奏 |
| 单账号日发送上限 | 200 条 | 超限熔断：暂停出站 + 告警，次日恢复 |
| 单群单日回复上限 | 30 条 | 防单群刷屏 |
| 突发熔断 | 10 分钟内 >15 条 | 暂停 30 分钟 + 告警 |
| 夜间静默 | 23:00–07:00 触发式回复仍可用，主动消息禁发 | Phase 1 无主动消息，仅占位 |
| 刷屏合并窗口 | 30s | 平台端，实验验证值 |
| 发送失败熔断 | 连续 5 次失败/核实不上屏 | 绑定降级 + 告警，人工介入 |

熔断状态进心跳上报与绑定详情页；熔断期间入站消息**照常落库**、只暂停回复（恢复后不对积压消息补发，标注 `suppressed_rate_limit`，复用 StatusDeliveryResult 语义）。

### 8.2 主动发消息分档（Phase 2/3，架构已预留）

| 档 | 场景 | 风险 | 开放条件 |
|---|---|---|---|
| ① 触发式回复 | 已验证场景 | 低 | Phase 1 |
| ② 定向单发 | 对单个好友的跟进/提醒/订单通知 | 中 | Phase 2：单条频控 + 后台人工确认入口；调度复用[微信营销自动化](weixin-marketing-automation-design.md)任务模型（revision 快照、预检、暂停语义直接继承） |
| ③ 批量群发 | 「明早 9:00 推送给所有好友」 | 高 | Phase 3：错峰分散、单日量上限独立核算、失败熔断、租户二次确认。技术 Phase 1 即可跑（出站队列 kind=proactive），但必须在①②稳定性数据积累后开放 |

主动消息与「渠道回调」不冲突：回调只是入站入口，出站队列不关心消息由什么触发；定时任务只是新的出站消息来源。

---

## 9. 稳定性

### 9.1 已知硬约束（如实告知，不假装不会发生）

1. **登录态失效需本人手机确认**：微信掉线/异地登录检测触发后，必须租户账号所有者拿手机扫码/确认。应对 = 掉线即时告警（§5.3）+ 快速恢复指引，不承诺无人值守自愈。
2. **掉线期间消息不可达**：RPA 渠道掉线期间聊天库停止更新，消息**无法补拉**（与 API 渠道的本质差异）。服务协议与租户告知中必须写明此限制。
3. **高频刷屏漏消息**：Phase 1 改读本地聊天库增量（复盘 P0 #1）后根除；聊天库只读、游标自持。

### 9.2 守护与恢复

| 项 | 措施 |
|---|---|
| 微信进程卡死 | 容器级守护脚本（杀进程 → launch → 手机确认流程提示），复盘 P2 #8，Phase 1 交付 |
| 连接器自身 | systemd/compose 自动重启；本地状态 SQLite 保证游标/去重不丢 |
| selkies 容器异常 | 连接器探测 desktop API 失败 → 心跳上报异常 → 告警；不自动重启 selkies（避免误伤登录态），人工处置 |
| 恢复后续传 | 掉线期间出站队列 pending 消息过期放弃（expire_at）；入站无从补拉，如实标注离线时段 |

---

## 10. 业务决策项（评审时确认）

1. **账号归属与责任**：已定——账号归租户所有，我方仅提供自动化能力。服务协议需包含：风险告知（个人微信自动化违反微信使用条款、存在封号可能，封号损失与账号数据归租户自担）、使用边界（禁止营销轰炸类高频群发，平台侧风控参数为强制限制而非建议）。协议条款由法务/商务出文本，本设计只提出要求。
2. **登录态维护责任人**：掉线后扫码确认由租户自助（通知触达其管理员）还是我方运维代维？影响服务等级定价。建议租户自助起步。
3. **计费口径**：回复按渠道消息既有积分口径；触发判定 LLM 调用是否单独计费或并入回复会话（建议并入，避免「没触发也扣费」客诉——但源账单仍独立落 source_type 便于审计）。

---

## 11. 数据库变更（db_update.yaml 条目草案）

```sql
CREATE TABLE IF NOT EXISTS wechat_rpa_outbound (
    id SERIAL PRIMARY KEY,
    outbound_id BIGINT,                          -- 供连接器 cursor 使用（= id，显式列出便于语义）
    bind_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    chat_type TEXT NOT NULL,                     -- group | direct
    kind TEXT NOT NULL DEFAULT 'reply',          -- reply | proactive（Phase 2/3）
    reply_to_client_msg_id TEXT,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',      -- pending | sent | failed | expired | suppressed
    verified INTEGER DEFAULT 0,
    error TEXT,
    expire_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    acked_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_wechat_rpa_outbound_poll
    ON wechat_rpa_outbound(bind_id, status, id);
```

- `tenant_channel_configs` 复用，不加列（配置进 JSONB）
- 渠道枚举值四处同步（enums.py / enums.ts / errors 双 locale）随本条目一起交付

---

## 12. Phase 1 验收清单

- [ ] 连接器：聊天库增量读取（含 U+2005 原始名）、崩溃重启游标不丢、发送核实、ACK 幂等
- [ ] 平台端：inbound/outbound/heartbeat 三接口 + 鉴权 + 幂等去重
- [ ] 触发判定三模式 + 判定结果审计落库
- [ ] 会话/消息落库（channel_sessions/channel_messages，渠道分离规则）+ 计费（含触发判定落账）
- [ ] 风控参数表全部生效 + 熔断恢复流程演练
- [ ] 掉线告警链路（心跳超时 → 健康页告警 → 通知触达）
- [ ] 低置信草稿人工确认闭环（后台确认 → 发送）
- [ ] wx2 实例收发验证（复盘遗留项）
- [ ] 容器守护脚本 + 一次真实掉线恢复演练
- [ ] 测试：连接器独立单测（不 import src 的 import 边界检查入 CI）+ 平台端渠道管线集成测试 + 隔离库 SQL 用例（wechat_rpa_outbound）
- [ ] 渠道枚举四处同步 + 管理后台绑定配置页（含群列表维护、token 显示一次）
- [ ] 服务协议风险告知文本落地（业务决策项 1）
- [ ] billing_audit.md §3 自检记录附 PR

## 13. 开放问题

1. 群聊发言人识别依赖聊天库 sender 字段质量——selkies 聊天库 schema 需在开发首日实测确认（实验阶段截图对照仅做兜底）
2. `chat_id` 稳定化：聊天库中群会话的稳定主键形态待实测；定位降级链「id → 名字」的粒度
3. 连接器多实例部署形态：单机单容器跑多绑定（多 selkies 实例）还是一绑定一容器——倾向单容器多绑定（配置驱动），开发时定
4. 桌面 CLI（weixin-cli/Windows）作为传输层 driver 的可能性与 selkies 路线并行评估时机
