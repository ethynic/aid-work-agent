# wechat_rpa 微信渠道接入设计（个人微信 RPA）

> 版本：V1.1 · 2026-12-22 · 状态：📋 待评审
> 来源实验：[微信 AI 客服群自动回复测试复盘（2026-12-15）](../../../../my_wechat/wechat-selkies-AI客服群测试复盘-20261215.md)（仓库外，my_wechat 项目）
> 关键输入（V1.1）：[微信 Linux 聊天库解密直读生产化交接 v2（2026-12-22）](../../../../my_wechat/docs/wechat-selkies-解密直读生产化交接-20261222-v2.md)（仓库外，my_wechat 项目）——读路径落定为 WCDB 解密直读，本版同步修订读路径、规模化调度与入站收口
> 关联设计：[微信营销自动化](weixin-marketing-automation-design.md)（出站定时任务先例）· 微信 CLI（已删除，见 `docs/plans/plan-weixin-cli-removal.md`）· [企微客服 wecom_kf](../channel/wecom_kf/wecom_kf_design.md)（接口形态对齐对象）· [系统表说明](../../system/database_system_table.md)（渠道表分离规则）
> 后续接入（2026-12-24）：旧 Windows 微信 CLI（`clients/weixin-cli`）已删除；既有微信 Agent（群聊跟踪、好友申请、今日总结）与微信营销自动化保留，后续接入本连接器（第 ④ 层）。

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
- 图片/文件收发（Phase 1 纯文本；媒体消息收到时记录占位并回复「暂不支持」，不解析。解密直读后库内 XML 的 per-message aeskey 已可读，下载解密链路留 Phase 2；媒体未就绪期间按占位落库，不阻塞群内后续文本消息的读取与判定）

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
wechat-selkies 容器（微信 Linux 4.1.13.29 + WCDB 加密聊天库 + desktop API :3101——仅出站发送与登录态探测用）
  ├─ 密钥提取 sidecar（--pid=container: --cap-add=SYS_PTRACE）
  │     被动扫描（首选：零写入、不触发反调试、微信运行中随时可跑）· keytrap（兜底）
  │     ↓ 库↔密钥映射 JSON（密钥与库文件绑定，跨重启/重登录稳定）
  ├─ 解密监控器 wx_monitor_v2（无 ptrace，纯文件读取，常驻）
  │     主库整库解密建基线 → WAL 当前代叶子页直读 → sort_seq 水位去重
  │     ↓ 结构化消息（群/发送者/时间/正文，全链路延迟 3-4s 实测）
  ↕（本机 HTTP：监控器与连接器互不 import，只走 HTTP 边界）
wechat_rpa_connector（微信RPA连接器，同主机轻量守护进程）
  ↕ HTTPS（bind token 鉴权，见 §5）
平台端 aid-work-agent
  → 入站收口（鉴权 + 幂等去重 + 同步落库，§5.4）→ 后台任务判定/回答（与既有渠道回调形态一致）
  → WechatRpaChannel（src/channels/wechat_rpa/adapter.py）
  → 委托数字员工（既有渠道调用链）
  → 回复出站队列 → 连接器轮询取回 → RPA 敲入 → 回读核实 → ACK
```

### 3.1 组件职责

| 组件 | 职责 | 明确不做 |
|---|---|---|
| 密钥提取 sidecar | 被动扫描提取库↔密钥映射（首选，失败安全：页 1 判据不过即返回失败，绝不给出错误密钥）；keytrap 兜底（登录时捕获，覆盖库未打开场景） | 读消息、业务逻辑 |
| 解密监控器 | 主库基线 + WAL 当前代直读、sort_seq 水位去重、输出结构化消息；水位只在成功输出后推进 | 编排、上报、业务判定 |
| 连接器 | 加载密钥映射并调度监控器（HTTP）、读消息增量、上报入站消息、取出站回复、RPA 敲入、发送核实、登录态/健康心跳 | 业务判定、租户概念、LLM、计费、会话管理 |
| 渠道适配器 | 入站处理（鉴权/幂等后同步落库 + create_task 后台判定）：触发判定、租户/绑定校验、会话绑定、委托数字员工、计费落库、置信度分级、出站队列 | RPA 操作 |
| selkies 容器 | 微信客户端运行环境与 desktop API（出站发送/登录探测） | 业务逻辑（保持原样，不改其代码） |

### 3.2 连接器独立性约束（硬边界）

- 仓库顶层目录 `wechat_rpa_connector/`，与 `src/` 平级；**禁止 import `src/` 下任何模块**（import 边界硬保证独立性）
- 独立入口 + 独立 Dockerfile/compose 服务；与 wechat-selkies 同主机部署，同 docker 网络访问 desktop API 与聊天库
- 依赖面：stdlib + HTTP 客户端（httpx/requests），无 DB 连接、无 Redis、无 LLM
- 状态自持：last_seen 游标、发送去重、出站暂存落本地 SQLite（`connector_data/` 目录），崩溃重启不丢消息、不重复发送
- 密钥与监控器组件同边界：监控器与连接器互不 import，只走 HTTP/消息接口（my_wechat 交接文档既定纪律）；密钥 JSON 属敏感凭据，生产环境加密存储、受控分发到连接器主机，禁止入库/入代码/进日志
- 密钥提取实现复用 `passive_scan_poc.py`（`wechat_rpa_connector/vendor/`）；历史出处 aid-work-agent `e2dafbf` linuxmem.ts 随微信 CLI 删除已不在仓库（可从 git 历史查证，掩码候选 151 组与 my_wechat PoC 双实例实测一致），两者互验

### 3.3 传输层抽象

连接器内部定义 transport 接口（读消息/发送文本/读窗口状态/截图核实）。Phase 1 读路径实现 `decrypt_monitor` driver（wx_monitor_v2 解密直读，已双实例实测：连续 8 条 8/8 捕获、延迟 3-4s、8K 溢出链通过），写路径实现 `selkies` driver（RPA 敲入，已实验验证）——读写分离后发送卡顿不影响收消息。传输层更换是连接器内部事务，不影响平台端任何接口。（原预留的 `weixin-cli` Windows 桌面 CLI driver 可能性随 2026-12-24 微信 CLI 删除作废。）

### 3.4 连接器进程形态（headless 常驻守护，无 UI）

连接器是**无 UI 的常驻守护进程**，以容器形态与 wechat-selkies 同 compose 项目部署：

```
wechat_rpa_connector 容器（主机级单例，常驻）
  ├─ 绑定实例管理器（N 个绑定 × 各自资源）
  │     ├─ 监控器子进程 ×1（wx_monitor_v2，崩溃隔离，独立重启）
  │     ├─ 出站发送消费者 ×1（RPA 敲入 + 回读核实，串行拟人节奏）
  │     └─ 本地 SQLite（水位缓冲/发送去重/出站暂存，connector_data/）
  ├─ 心跳/上报 HTTP 客户端（出站 HTTPS，连接池复用）
  └─ doctor CLI 子命令（诊断用，非 UI）
```

- **不做 UI 客户端**：扫码登录发生在 selkies 浏览器页面（用户手机扫码），配置在平台绑定页维护，运行状态在平台绑定详情/健康页可见——连接器自身没有需要 UI 承载的交互；部署目标为无头 Linux 服务器，UI 反而增加打包与升级成本
- **监控器保持子进程形态**：解密/解析 bug 崩溃不拖垮连接器主进程，水位状态留在监控器、上报缓冲留在连接器，与 my_wechat 交付物（wx_monitor_v2.py 现役）形态一致
- **`connector doctor` 自检命令**：desktop API 探活、密钥 HMAC 验证、监控器水位与 WAL 代际、磁盘水位（参照 wecom-cli doctor/probe 传统），无 UI 也可远程排查
- 一个连接器进程管理多绑定（一台主机多个 selkies 实例，lan-72 已有实例1/实例2 先例），不搞一绑定一进程

### 3.5 绑定与连接器实例映射及自举

映射关系：**`tenant_channel_configs` 一行（bind_id）≠ 一个连接器实例；一个连接器进程 = 一台主机 = N 个绑定实例**。每个绑定实例对应一个 selkies 容器（一个微信号）+ 一份密钥 JSON + 一个监控器子进程 + 一个出站消费者。

自举流程（连接器零业务配置持久化，重建即恢复）：

```
平台创建绑定（草稿）→ token 明文仅显示一次 → 运营录入连接器本地引导文件
  引导文件只存最小凭据：[{bind_id, connector_token}]（connector_data/，权限 0600）
连接器启动 → 逐绑定首拉绑定详情（selkies_endpoint/监控对象/trigger_mode/rate_profile/poll 间隔）
  → 首次心跳上报 account_name 核对 → 待连接 → 启用
运行期变更 → 心跳响应下发（targets_updated/停用标记/poll_interval_sec）
```

- selkies_endpoint 虽属主机拓扑信息，仍放平台配置——平台是唯一事实源，换主机迁移只改平台不改连接器
- 鉴权沿用逐绑定 token（接口路径已含 bind_id，连接器对每个绑定各带各的 token）；Phase 1 不引入主机级设备凭据，未来单主机挂几十个绑定时再评估对齐 Runtime 设备 token 模式
- 绑定停用：心跳响应下发停用标记，连接器停对应监控器子进程、保留本地凭据待运营清理（避免自动删除凭据掩盖误操作）；绑定删除（心跳 404）同上
- 配置漂移核对见 §4.2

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
    {"target_type": "group", "chat_name": "客户交流群1", "chat_id": "12345678@chatroom"}
  ],
  "trigger_mode": "mention_or_business",      // mention_only | mention_or_business | all
  "reply_style": "default",                   // 预留，回复风格
  "rate_profile": "default"                   // 风控档位（§8.1）
}
```

要点：

- `chat_id` = 微信会话 username（`xxx@chatroom` / 单聊 wxid），跨重登录稳定；群名仅作展示。回填执行链路：运营**无法手工拿到 chat_id**——由连接器心跳上报 `recent_chats` 候选清单（§5.3），管理后台从平台缓存中选择回填；不连接器的候选数据不存在
- 监控对象列表在**平台端维护**（管理后台配置页），连接器启动时拉取、变更经心跳响应下发——连接器不持久业务配置，重建即恢复
- token 鉴权口径对齐 wecom_kf callback（`_TICKET_DOWNLOAD_PATHS` 白名单思路不适用，这里是常驻 token 不是短期票据）；绑定配置进程内短缓存 TTL 上界 = 心跳间隔（60s），token 轮换后旧 token 失效窗口有界；token 轮换走绑定编辑流程

### 4.2 绑定生命周期

```
创建（草稿）→ 待连接（连接器首次心跳上报账号/实例信息并核对）→ 启用
  → 停用（出站队列清空、连接器停止监控）→ 删除（保留审计记录）
```

- 一个绑定 = 一个微信账号（selkies 实例）× 一个数字员工 × N 个监控对象；同租户可建多个绑定（不同账号/不同员工）
- 同一微信群不可同时出现在两个启用态绑定中（唯一性在创建/启用时校验）
- 账号/实例核对：连接器心跳上报当前登录账号昵称，与绑定配置不符则绑定进入「配置漂移」告警态，不自动回复
- 绑定与连接器实例为多对一映射（一台主机一个连接器进程管 N 个绑定），自举与凭据录入见 §3.5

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
      "client_msg_id": "{chat_id}_{local_id}",   // 幂等键：分表 rowid（local_id），连接器保证稳定；水位去重用 sort_seq
      "target_id": "group:12345678@chatroom",    // target_type:chat_id，对应 monitored_targets
      "chat_type": "group",                      // group | direct
      "sender_name": "陆伟",                     // 确定性解析：real_sender_id → Name2Id → contact 昵称
      "text": "@小团长 这个多少钱",
      "msg_ts": 1734312000,                      // 聊天库时间戳（秒）
      "at_self": true                            // 连接器解析 @本人（U+2005 特殊空格）结果
    }
  ]
}
Resp: 202 {"accepted": 3, "duplicates": 0}     // 只 ack，不阻塞等待回答
```

- 平台侧复用 `channel_message_dedup` + `idempotency.py`：`client_msg_id` 写入该表主键列 `message_id`（列名与语义键名不同，落库映射时对齐），重复批次返回 duplicates
- 连接器失败重试整批重发，靠幂等键去重；batch 原始报文落 `log/temp/`（tlog 主题 `wechat_rpa入站`）供排查
- 攒批策略（100+ 群规模）：普通消息攒批 2-5s 或 50 条先到先发；`at_self=true` 消息即时单发不攒批（时延优先）；单批硬上限 100 条、单条 text 截断上限（策略明确写入连接器配置）
- 水位纪律（借鉴 wecom-cli watch 语义）：监控/上报失败轮保留水位不推进、下轮重试，明确区分「无新消息」与「读不了」（`db_unavailable`）；游标推进与待处理内容保存同事务，禁止「取到 cursor 就视为已处理」

### 5.2 出站轮询与 ACK

```
GET /api/channels/wechat_rpa/outbound/{bind_id}?cursor={last_outbound_id}&limit=5
Resp:
{
  "cursor": 42,
  "items": [
    {
      "outbound_id": 42,
      "target_id": "group:12345678@chatroom",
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

- `verified: true` 表示连接器已回读树/截图核实上屏（实验链路保留）；未核实 = status `sent` + `verified=0`（由表内 `verified` 列承载，不引入独立状态值），风控熔断计数并入 failed 口径从严处理
- ACK 前消息保持 pending，连接器崩溃重启后未 ACK 的消息重新投递（幂等由连接器本地 sent 去重表保证不重复敲入）

### 5.3 心跳与状态

```
POST /api/channels/wechat_rpa/heartbeat/{bind_id}
Body:
{
  "connector_version": "1.0.0",
  "account_name": "小团长",                    // 当前登录账号昵称（漂移检测）
  "wechat_online": true,                       // 微信进程在线
  "targets_status": [{"target_id": "group:12345678@chatroom", "visible": true}],
  "recent_chats": [                            // 近期活跃会话清单（聊天库去重，≤100 条），供 §4.1 chat_id 回填
    {"chat_id": "12345678@chatroom", "chat_name": "客户交流群1", "chat_type": "group"}
  ]
}
Resp: {"ok": true, "targets_updated": [...], "poll_interval_sec": 60}   // 监控列表变更 + 轮询间隔下发
```

- `recent_chats` = 候选群/单聊清单的**回填执行链路**：连接器从聊天库 + contact 库生成（chat_id 确定性查询，同 §4.1 口径），平台缓存进绑定候选列表（Redis，随心跳刷新）；管理后台创建/编辑监控对象时从该清单选择回填 chat_id——平台无法主动连连接器（单向出站），候选数据只能由连接器经心跳携带上来
心跳间隔 60s，连续 3 次超时 → 绑定进入「连接器离线」告警态（进健康页告警合并，复用 Runner 告警租户级阈值设施）。`wechat_online: false` 持续 → 「账号掉线」告警 + 短信/通知触达租户管理员（复用通知规则双闸门）。

### 5.4 入站处理与幂等（同步收口，评审定版 2026-12-22）

评审裁决：**不引入 Redis 队列/消费 worker 管线**，入站与既有渠道回调同形态（立即 ack + 后台任务处理，`channel_routes.py` 既有先例），遵守「不得以接入为由新增渠道专用接单/投递闸门、管线」纪律：

```
POST /api/channels/wechat_rpa/inbound/{bind_id}
  → token 鉴权（哈希比对，绑定配置进程内短缓存，TTL ≤ 心跳间隔）
  → 幂等预检（Redis SETNX client_msg_id，TTL 兜底；DB 主键作最终防线）
  → 同步落库（channel_sessions / channel_messages / channel_message_dedup，按批 multi-row INSERT ... ON CONFLICT DO NOTHING）+ session 组装
  → 触发判定与回答：asyncio.create_task 后台任务（复用 §6 既有渠道调用链）
  → 202 {"accepted": n, "duplicates": m}
```

- 请求路径含批量落库、不含 LLM（判定/回答均后台），延迟目标 p95 < 1s；连接器攒批（2-5s/50 条）已把入站速率压到可同步处理的量级，50 群规模的延迟验证由 M6 长跑覆盖
- 丢任务窗口如实知晓：worker 崩溃时「已落库未回复」的消息丢失回答（与既有渠道同口径，消息在库、审计可查）；演进闸门 = 入站速率接近同步处理上限或可靠性要求提升时再评审引入持久化队列，届时按架构纪律单独立项，不在本设计内默认
- Redis 幂等预检键前缀登记进 `CacheKeys`（cache_usage.md 规范），主动失效入口 = 绑定删除时清理
- 背压简化：无队列即无 Redis 积压，过载表现为后台任务排队与回答延迟上升——§6.4 调度（按群收敛 + 过期丢弃）天然限界，健康页观测量改为「后台任务积压/回答延迟」
- 高频上报日志按 INFO 纪律落 DEBUG（主日志 INFO 保持用户活动信号），批次原始报文走 tlog（主题 `wechat_rpa入站`）

---

## 6. 平台端消息处理管线

请求路径同步完成至「落库」，触发判定及之后全部在后台任务（§5.4；与既有渠道「立即 2xx + create_task 异步处理」形态一致）：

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

session_id 格式：`tenant_{tid}_wechat_rpa_{chat_id}_{user_id}_{subagent_id}`（经 `src/channels/session.py` 既有生成器，`channel_type="wechat_rpa"`）。群聊以群为会话维度，单聊以对端用户为维度。`user_id` 取值：群聊固定填**绑定微信账号 wxid**（会话归属=绑定账号视角，发送者信息在消息行 metadata，不进 session_id）；单聊填对端用户 wxid。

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
- 媒体占位「暂不支持」回复同样按 locale 渲染（`t()`；无 HTTP 链路，按绑定的租户/数字员工默认 locale 显式解析后传入）

### 6.3 置信度分级与人工确认

| 级别 | 判定 | 处理 |
|---|---|---|
| 高置信 | 检索命中且分数达标 + 不涉价格承诺/隐私 | 自动进出站队列 |
| 低置信 | 未命中/低分、涉及报价/退款/投诉等敏感域 | 生成草稿，通知租户管理员在后台确认后发送（人工确认机制产品化，复盘 P1 #6） |
| 不回答 | 未触发 | 仅落库 |

- 草稿确认页面进租户后台（渠道绑定详情页内，Phase 1 可用最简实现：列表 + 确认发送/丢弃）
- 敏感域关键词表可配置，初版内置：退款、投诉、发票、合同、报价单

### 6.4 规模化调度（100+ 群，每分钟几十条入站）

入站量与出站能力严重不对称（单账号 RPA 串行 3-10s/条，上限约 10-20 条/分钟），调度核心是「少答、准答、不积压」：

| 问题 | 对策 |
|---|---|
| 判定调用量（成本中心） | 三级过滤：连接器零成本粗筛（自己发的/纯表情/目标外群）→ 平台 worker 规则粗筛 → LLM 合并判定。同群 30s 合并窗口内多条消息**合并为一次判定调用**（更省且语境更准），预期进 LLM 的量压到 10-20% |
| 出站串行瓶颈 | 按群收敛：每群只保留「当前待答问题」（新消息覆盖旧草稿），队列深度 = O(群数) 而非 O(消息数)；答的是群的最新状态，不逐条排队 |
| 过期回答 | 优先级队列（@ 直通 > 业务判定）+ `expire_at` 主动丢弃，过期落库标注 `suppressed_stale`（审计「为什么没回」） |
| 公平性 | 多群同时待答轮转出队，防热群刷屏挤占发送预算 |
| 频控计数跨请求 | 单群/账号/突发计数器全部存 Redis（Gunicorn 多 worker 内存隔离规范） |
| 单热群批量挤压 | 借鉴 wecom-cli P29：多群合并上报/判定时按群上界分配批量预算，防单群吃光批次 |
| 媒体占位阻塞 | Phase 1 媒体按占位落库，不阻塞该群后续文本消息；Phase 2 实现下载解密后改为「该群从此条起暂缓、保留读点限时重读」模式（借鉴 wecom-cli P62 语音暂缓语义） |

采集侧无 per-group 调度问题：监控器读整库 WAL，一次读出全部群的新页，群数量不改变轮询成本，只影响单轮解析行数；积压时自适应连续读，追平后回到 3s 低频轮询。

---

## 7. 会话、消息与计费落库

| 数据 | 表 | 说明 |
|---|---|---|
| 会话 | `channel_sessions` | `channel_type='wechat_rpa'`；metadata 记 bind_id、target_id |
| 消息 | `channel_messages` | 双向（收/发）全量落库；**严禁写 `chat_messages`**（web/渠道分离规则） |
| 去重 | `channel_message_dedup` | `client_msg_id` |
| 出站队列 | `wechat_rpa_outbound`（新增，见 §11 db 变更） | pending/sent/failed/expired + ACK 结果 + verified；暂不清理（审计「为什么没回」口径，磁盘随回复量线性增长，未来按审计保留期统一治理） |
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

频控计数器（单群/账号/突发）跨请求共享存 Redis，键前缀按 cache_usage.md 规范登记并定义主动失效入口；多 worker 部署下禁止进程内计数。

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

### 9.3 解密链路运维（V1.1 新增）

| 项 | 措施 |
|---|---|
| 密钥提取 | 被动扫描首选（零写入、不触发反调试、微信运行中随时可跑、失败安全）；keytrap 兜底（覆盖库未打开场景、微信升级致被动扫描失效时应急）。实现复用 `passive_scan_poc.py`（历史出处 `e2dafbf` linuxmem.ts 已随微信 CLI 删除并归档到 `clients/experiments/weixin-cli-decode-prep/`，判据见归档内 `docs/weixin-cli-decode-prep.md` §7） |
| 密钥保管 | 生产环境加密存储 + 受控分发到连接器主机（交接文档 `/tmp/wxbin/` 为验证环境做法，生产禁用）；严禁入库/入代码/进日志；密钥与库文件绑定，跨重启/重登录稳定，仅新库文件需新密钥 |
| 微信版本 | 判据与偏移钉在 4.1.13.29（此前文档写「4.1.29」为缩写口径）；升级流程 = 被动扫描页 1 判据先试、失败再重定位 keytrap 偏移（`find_tracerpid.py`），纳入升级 SOP |
| WCDB checkpoint | 时机未摸清；长运行下主库基线可能追不上新分配页，监控器已用 overlay 内页传递归属缓解——50 群规模长跑验证为启用前置（§12 专项） |
| 重登录分表漂移 | 分表集合会变（实测 25 张 → 5 张），监控器每轮重读 master，群→表映射按轮刷新 |
| codec_ctx 空闲清除 | Linux 长期行为未观察（Windows 实测分钟级清除）；「解不出」时重试或触发一次 DB 活动，监控器按 `db_unavailable` 语义上报且不推进水位 |
| 消息渲染 | `local_type` 低 32 位为消息类型、高 32 位为应用消息子类型；引用/链接/文件/卡片/红包/转账取 `title`；系统消息 `<template>` 的 `$名字$` 占位符用 link_list 成员昵称替换；CDATA 剥离；跨消息库按 `sort_seq` 合并、同值按 `local_id` 升序 |

---

## 10. 业务决策项（评审时确认）

1. **账号归属与责任**：已定——账号归租户所有，我方仅提供自动化能力。服务协议需包含：风险告知（个人微信自动化违反微信使用条款、存在封号可能，封号损失与账号数据归租户自担）、使用边界（禁止营销轰炸类高频群发，平台侧风控参数为强制限制而非建议）。协议条款由法务/商务出文本，本设计只提出要求。
2. **登录态维护责任人**：掉线后扫码确认由租户自助（通知触达其管理员）还是我方运维代维？影响服务等级定价。建议租户自助起步。
3. **计费口径**（已裁决 2026-12-22）：回复按渠道消息既有积分口径；触发判定 LLM **单独计费**，`source_type='wechat_rpa_trigger'` 独立落账并计积分——「触发判定本身消耗积分」与回复内容计费分列账单、对客户可解释，与 §7 口径一致。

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

- **两文件同步**（database_dev.md 强制）：`deploy/db_update.yaml` 增量条目（datetime 唯一严格递增、幂等 SQL）+ `deploy/init-postgres.sql` 同步添加 `wechat_rpa_outbound` 建表与索引——只写 db_update.yaml 会让全新环境建不出该表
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
- [ ] 密钥链路生产化：被动扫描首选 + keytrap 兜底、密钥加密保管与受控分发、泄漏面核查（不入库/入代码/进日志）
- [ ] 50 群规模 checkpoint 长跑验证（≥7 天：WAL 代际切换 + 重登录分表漂移 + 水位不回退）
- [ ] 入站同步处理 + 幂等（Redis 预检 + DB 主键防线、at_self 即时不丢）+ 高频入站压力演练（后台任务积压观测 + 过期丢弃限界）
- [ ] 合并判定 + 按群收敛出队 + 过期丢弃（`suppressed_stale` 落库）验证
- [ ] 低置信草稿人工确认闭环（后台确认 → 发送）
- [ ] wx2 实例收发验证（复盘遗留项）
- [ ] 容器守护脚本 + 一次真实掉线恢复演练
- [ ] 测试：连接器独立单测（不 import src 的 import 边界检查入 CI）+ 平台端渠道管线集成测试 + 隔离库 SQL 用例（wechat_rpa_outbound）
- [ ] 渠道枚举四处同步 + 管理后台绑定配置页（含群列表维护、token 显示一次）
- [ ] 服务协议风险告知文本落地（业务决策项 1）
- [ ] billing_audit.md §3 自检记录附 PR

## 13. 开放问题

V1.1 已关闭（解密直读落地）：

1. ~~群聊发言人识别~~ → `real_sender_id` → `Name2Id` → contact 昵称全链路确定性查询，无需截图对照兜底
2. ~~`chat_id` 稳定化~~ → chatroom username 即稳定主键（分表名 = md5(username)，contact 库可反查），创建绑定时即可回填

现行开放问题：

1. WAL 回放判据互验：my_wechat 实测头部 salt 是下一代预留、跨代帧 HMAC 全过；aid-work-agent chat-export 用「salt 与头部一致 + 最后提交帧前」口径——两边统一后再定监控器与 chat-export 是否共享实现
2. Linux codec_ctx 长期空闲存活行为未观察（双方都未测），影响被动扫描重跑时机与监控器 `db_unavailable` 告警阈值
3. 连接器多实例部署形态：单机单容器跑多绑定（多 selkies 实例）还是一绑定一容器——倾向单容器多绑定（配置驱动），开发时定
4. ~~桌面 CLI（weixin-cli/Windows）作为传输层 driver 的可能性与 selkies 路线并行评估时机~~（已关闭：微信 CLI 于 2026-12-24 删除，该候选不复存在）

## 14. 部署形态

| 形态 | 组件位置 | 适用 | 边界 |
|---|---|---|---|
| A. 我方主机边缘（默认） | selkies + 连接器在我方服务器，平台 SaaS | 起步/验证 | 现有部署纪律（更新脚本、备份、监控）全适用 |
| B. 客户主机边缘 | selkies + 连接器在客户自购 Linux 服务器，平台 SaaS | 客户要求微信与解密在自有机器上 | 见下方交付前提 |
| C. 全私有云 | 平台也下沉客户机房 | 数据完全不出内网需求 | 走既有私有云交付路径（诺度/聊易先例），不在本设计范围 |

B 形态交付前提：

- 宿主机 Linux（微信 Linux 客户端容器）；Windows 宿主需 Linux VM，Phase 1 不支持
- 网络：单向出站 HTTPS 可达平台域名（代理/白名单），无入站端口——与已交付 Runtime/CLI 设备同一连接模型
- 密钥与明文解密不出客户主机：密钥提取、消息解密全在客户机器完成，平台只收结构化消息，数据主权口径清晰
- 资源：每 selkies 实例 ≥2C4G + 磁盘余量（聊天库持续增长）；连接器自身轻量
- 运维责任写入服务协议（与 §10 决策项 1 合并）：微信升级致解密失效的修复窗口、掉线本人扫码（账号所有者）、密钥文件保护责任、日志留存位置
- 升级机制：compose pull + 更新脚本，按既有交付脚本纪律（禁 export 环境变量、差异写客户机 .env）

**要说破的点**：部署位置解决的是「谁的主机跑微信和解密」，不改变「消息内容进 SaaS 平台被 LLM 处理」的事实。客户若要求群消息完全不出内网，那是 C 形态（私有云/本地化推理）需求，与连接器部署位置是两个问题——销售口径分清，避免误承诺。
