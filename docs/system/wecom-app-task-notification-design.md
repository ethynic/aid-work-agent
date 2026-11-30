# 长任务企业微信应用通知 — 设计文档

> 设计日期：2026-11-13
> 状态：设计定稿（6 项决策已逐条与陆伟确认），待开发
> 开发计划：[plan-wecom-app-task-notification.md](../plans/plan-wecom-app-task-notification.md)
> 需求来源：飞书任务 #100（BOSS直聘爬虫结束后跳出对话页改通知）；上位设计：[统一通知基础设施](notification-infrastructure-design.md)、[Web 任务推送](web-task-push-notification-design.md)（本设计为其投递渠道扩展，web push 渠道保留代码、默认停用）

---

## 一、背景

BOSS 直聘爬虫等长任务在 web 控制台执行，完成后当前实现会跳出租户正在使用的对话页（干扰客服工作）。改为：任务完成/失败时经**企业微信应用消息**主动通知发起用户，点击回到原会话；用户不在线页面自然不跳。

## 二、生产事实（2026-11-13 调查）

- 通知基础设施成熟：`notification_messages` 表 + Adapter 协议（现有 web_push/im_webhook/email）+ targets 注册 API + 后台 dispatcher；新增渠道 = 新增 Adapter，核心不动。
- Runner 终态接线已存在：`event_repository.py:95` 事务尾调 `publish_runner_terminal_in_tx`，`task.completed/task.failed` 事件限定 web 渠道会话已发布。
- `web-task-push-notification-design.md`（2026-10-10）已完成 Web Push 生产者接线与点击回会话流程设计；仅投递渠道（Google/Mozilla 推送服务）国内不可达，真机到达未验收——本设计替换其投递通道，复用其生产者、核验与回跳语义。
- 生产 `users` 表无企微 userid 字段（仅 wx_openid/wx_unionid 公众号身份），绑定为本期新建。
- 企微发送能力已有：`src/channels/wecom/adapter.py` 的 `message/send`（touser、token 刷新、errcode 重试）可作实现参考；通知走独立应用配置，不复用渠道应用。

## 三、设计决策（2026-11-13 逐条确认）

| # | 决策点 | 结论 |
|---|--------|------|
| 1 | 主渠道 | 企微应用消息，一对一（touser 单 userid）；webpush 保留代码默认停用 |
| 2 | 身份绑定 | 企微 OAuth 授权为主 + 手机号匹配预填确认兜底；设置页可见可解绑 |
| 3 | 触发条件 | 仅 web 渠道会话 且 执行时长 ≥ 5 分钟（可配）；不做页面在线判断 |
| 4 | 消息形态 | textcard：标题=会话名+任务完成/失败，描述=执行耗时；点击跳控制台会话页 |
| 5 | 发送通道 | 企微后台独立通知应用（独立 agentid+secret），与渠道对话应用分开 |
| 6 | 开启方式 | 用户主动开启+绑定后才推；不补发历史任务；全租户通用 |
| 7 | 应用配置归属 | **租户自备**（2026-11-13 变更，用户否决平台全局配置）：每个租户的企微通知应用凭据互不相同，且后续钉钉/飞书同模式。租户管理员在「连接中心 → 渠道配置」新增「企业微信应用通知」渠道类型（channel_type=`wecom_app_notify`，选择即启用），输入 corp_id/agentid/secret 三项保存（secret 加密落库、回显脱敏，保存即可用不做主动验证）；运行时按 target 所属租户读取配置发送，未配置租户不可绑定/不投递。通知目标 channel 保持 `wecom_app` 不变，redirect_uri 仍为平台全局站点域名。**2026-11-15 渠道合并追加（用户拍板）**：连接中心「企业微信」应用配置（channel_type=`wecom`）增加「通知用途」单选（config 新键 `notify_usage`：`agent_only` 仅智能体接入（缺省，存量行为不变）/ `both` 智能体接入+通知（通知借用此应用凭据发送）/ `notify_only` 仅通知——不接 agent、表单只填 corp_id/agent_id/secret 三项（纯服务端 API 无回调，token/encoding_aes_key 免填））；「企业微信应用通知」类型从新增入口隐藏（存量行保留展示与编辑）；通知凭据解析改为两级回退链：① `wecom_app_notify` 最新一条（存量兼容优先）② `wecom` 且 `notify_usage ∈ {both, notify_only}` 最新一条（字段映射 agent_id→agentid；wecom 类型 secret 明文存储，无需解密）③ 均无 → None；`notify_only` 的 wecom 配置不实例化对话渠道、不注册回调（ChannelFactory `_load_config` 跳过，`notify_usage` 作为配置元键在 adapter 构造前剔除）。前提：通知仅发生在 web 渠道聊天（producer 已判定），企微渠道聊天无通知，合并无体验负担。**2026-11-15 飞书通知接入追加（同模式复刻企微租户级三件套：用途三模式+手机号绑定+通知适配器）**：飞书应用配置（channel_type=`feishu`）同样增加「通知用途」单选（notify_usage 语义同企微，notify_only 只填 app_id/app_secret 两项，verification_token/encrypt_key 免填）；通知凭据按租户读 `feishu` 且 `notify_usage ∈ {both, notify_only}` 的最新一条（notify_usage 缺省 agent_only 的存量配置不参与，存量行为不变；feishu 类型 secret 明文存储），`notify_only` 的 feishu 配置同样不实例化对话渠道；绑定本期**无 OAuth**——仅手机号识别（`contact/v3/users/batch_get_id?user_id_type=open_id` 按登录用户手机号查 open_id，batch_get_id 不返回姓名、姓名快照恒空）+ confirm 服务端二次核实后落库 `users.feishu_open_id`（无绑定弹窗，未命中行下方提示刷新重试）；发送走 `im/v1/messages` msg_type=`interactive` 卡片（content 为卡片 JSON 序列化字符串，button url 回跳语义同企微 textcard）。接口出处（2026-11-15 官方文档查证）：租户访问令牌 `POST /open-apis/auth/v3/tenant_access_token/internal`（token 在 body 参数，[文档](https://open.feishu.cn/document/server-docs/authentication-management/access-token/tenant_access_token_internal)）；手机号查用户 ID `POST /open-apis/contact/v3/users/batch_get_id?user_id_type=open_id`（未命中项无 user_id 字段，[文档](https://open.feishu.cn/document/server-docs/contact-v3/user/batch_get_id)）；发送消息 `POST /open-apis/im/v1/messages?receive_id_type=open_id`（[文档](https://open.feishu.cn/document/server-docs/im-v1/message/create)）；错误码语义（响应 code 字段）：0→accepted；230013（不在可用范围）/230034（receive_id 无效）→target_invalid；230020→retryable 限流；HTTP 429/5xx/网络→retryable；其他 code→permanent。前提：应用需开启机器人能力并发布，成员在应用可用范围。**2026-11-16 钉钉通知接入追加（同模式复刻企微/飞书租户级三件套：用途三模式+手机号绑定+通知适配器）**：钉钉应用配置（channel_type=`dingtalk`）同样增加「通知用途」单选（notify_usage 语义同企微/飞书，notify_only 只填 app_key/app_secret/agent_id 三项——工作通知发送需应用 AgentId，token/encoding_aes_key 免填）；通知凭据按租户读 `dingtalk` 且 `notify_usage ∈ {both, notify_only}` 的最新一条（notify_usage 缺省 agent_only 的存量配置不参与，存量行为不变；borrow 路径 config 缺 agent_id 按未配置；dingtalk 类型 secret 明文存储），`notify_only` 的 dingtalk 配置同样不实例化对话渠道；绑定本期**无 OAuth**——仅手机号识别（`topapi/v2/user/getbymobile` 按登录用户手机号查 userid，getbymobile 不返回姓名、姓名快照恒空；errcode 非 0如 60104 视为未命中）+ confirm 服务端二次核实后落库 `users.dingtalk_userid`（无绑定弹窗，未命中行下方提示刷新重试）；发送走 `topapi/message/corpconversation/asyncsend_v2` 工作通知 msgtype=`action_card`（title 标题 + markdown 说明含时长 + btn_orientation=1 + btn_list「查看结果」action_url 回跳语义同企微 textcard/飞书卡片；agent_id 数字、userid_list 字符串）。接口出处（2026-11-16 官方文档查证）：access_token `GET https://oapi.dingtalk.com/gettoken?appkey=&appsecret=`（expires_in 7200；后续 oapi 接口 token 放 query 参数非 Bearer 头）；手机号查 userid `POST /topapi/v2/user/getbymobile?access_token=`（[文档](https://open.dingtalk.com/document/orgapp/query-the-userid-by-phone-number)）；发送工作通知 `POST /topapi/message/corpconversation/asyncsend_v2?access_token=`（[文档](https://open.dingtalk.com/document/orgapp/asynchronous-send-work-notifications)，**异步受理**：errcode=0 即 accepted（返回 task_id，送达结果 getsendresult 本期不查，诚实语义）；token 失效码 40014→刷新重试一次）；错误码语义（响应 errcode 字段）：0→accepted；60104（找不到该用户）/81013（不在可见范围）→target_invalid；-1/799913（系统繁忙/限频）→retryable；HTTP 429/5xx/网络→retryable；查不到确切码的统一 permanent（钉钉 userid 失效场景少，靠手机号重绑兜底）。token 在 URL query——日志只打接口名与 errcode，不打完整 URL（含 token）。前提：应用需开通工作通知接口权限，出站域名固定 oapi.dingtalk.com。**2026-11-23 仅通知修复追加**：应用配置改选 `notify_only` 保存时，未提交的回调字段保留库内旧值（wecom `token`/`encoding_aes_key`、飞书 `verification_token`/`encrypt_key`、钉钉 `token`/`encoding_aes_key`；显式提交以提交值为准，库内无旧值不补键），改回 `agent_only`/`both` 时无需重填回调凭据；仅通知下前端接入指引不再出现回调配置步骤。 |

## 四、详细设计

### 4.0 个人应用通知与多应用路由（2026-11-30）

- 通知设置打开、刷新或企微解绑后只读取设置与绑定状态。用户主动打开企微通知时，已有有效绑定可直接启用，未绑定则先按登录用户手机号匹配并在服务端复核，必要时由用户扫码授权。绑定及目标登记成功后启用。通知开关是绑定入口，已绑定时显示「解绑」，解绑停用通知并撤销投递目标。绑定凭据先取企微旧专用应用（如有），再取「仅通知」，最后取最新的「智能体接入 + 通知」。
- 用户自有的 Web Runner 保留原会话归属校验。普通任务成功仍使用现有时长阈值，任务执行失败和 `ask_user` 等待无需达到阈值。澄清通知复用 `task.waiting_input` 及等待去重，点击返回原会话回答，外发卡片使用简短提示。定时任务的显式规则、站内通知及其它通知类型延续原有规则。
- 在同一租户内，企业微信、飞书、钉钉各允许保存一个「仅通知」配置。新增或切换产生冲突时返回明确提示，同租户同类型的配置写入串行检查。保留企微旧专用配置作为兜底，存量重复配置按确定的优先序选取，管理员可切出「仅通知」。
- 普通个人应用通知只选一个已启用、具备有效绑定的应用渠道。按 Runner 的持久化 `profile_id` 精确匹配「智能体接入 + 通知」配置对应的智能体，匹配时优先于「仅通知」。同优先级按企业微信、飞书、钉钉排序，同渠道内同类候选取最新配置。发前复核所选配置和关联智能体，重试沿用所选应用。升级前已展开的投递按原入队目标处理。
- 应用配置和接收人均按租户校验。企微成员身份限于同企业，旧绑定缺少企业信息时，通过手机号核实所选应用的成员 ID 与已绑定 ID 一致。无法核实时需重新绑定。飞书、钉钉跨应用时，以绑定原应用核实手机号对应的已绑定身份，再在当前应用查询收件人。应用分别缓存访问令牌。[飞书用户身份说明](https://open.feishu.cn/document/platform-overveiw/basic-concepts/user-identity-introduction/introduction)

本节更新原文涉及页面自动绑定、通知事件范围与租户应用回退顺序的描述。

### 4.1 身份绑定（决策 2）

`users` 表新增 `wecom_userid TEXT`（可空，唯一性按 tenant+userid 应用层校验）。绑定入口在通知设置页：

- **主路径 OAuth**：生成企微 OAuth 授权链接（`open.weixin.qq.com/connect/oauth2/authorize`，应用内打开；PC 端展示二维码链接 `qr/connect`）。回调 `/api/notifications/wecom/bind/callback`：code → `gettoken` + `getuserinfo` 换 userid → 校验成员在通知应用可见范围 → 落库当前登录用户的 `wecom_userid`。state 参数防 CSRF，5 分钟有效期。
- **主动开启时手机号识别**：服务端按当前登录用户的手机号查询企微通讯录。命中时页面请求确认，服务端重新核实并绑定 userid。未命中时可走扫码授权。
- **解绑**：设置页解绑按钮清空 `wecom_userid`、撤销对应通知 target 并停用企微通知偏好。
- 绑定状态展示：已绑定显示企微姓名（缓存于 target 配置）和解绑按钮，未绑定时通过通知开关开始绑定。

### 4.2 触发判定（决策 3）

在既有 `publish_runner_terminal_in_tx`（`src/notifications/producer.py:161`）扩展判定，不改变通知核心：

- 发布范围为 `session_kind=web` 的用户自有 runner（沿用 web push 设计的接入范围口径，来源含 chat 与 scheduled）；
- 时长门禁仅用于 `source=chat` 的 `task.completed` 事件，要求 `duration_seconds ≥ wecom_task_min_seconds`（默认 300）。`task.failed` 和 scheduled 来源通过归属校验后按现有终态事件发布。
- Web 会话中的结构化 `ask_user` 进入等待时发布 `task.waiting_input`，按 Runner 和等待标识去重。
- 砍掉页面在线/心跳判定（决策 3 修正）：不做 presence，不引入前端心跳。

### 4.3 企微应用 Adapter（决策 1/4/5）

新增 `src/notifications/wecom_app.py`，实现既有 `Adapter` 协议，channel=`wecom_app`：

- **目标配置**：`{wecom_userid, bound_user_name, tenant_id}`；`validate_target` 校验 userid 格式。目标注册 = 绑定落库成功后另起事务登记（失败不回滚绑定，响应 `target_registered` 可见），非用户手填。
- **发送**：独立通知应用的 `corp_id + agentid + secret`——~~新配置节 `notifications.wecom_app`~~（2026-11-13 决策 7 变更：全局配置节已删除）改为**按 target 所属租户**读租户渠道配置（`tenant_channel_configs`，channel_type=`wecom_app_notify`，连接中心「企业微信应用通知」，secret 加密落库）；adapter 仍按 channel 全局单例注册，但可用性与发送凭据按租户延迟解析（`available_for_tenant`/`credentials_for_tenant`，凭据每次实时读库——租户保存配置立即生效；token 按租户缓存），token 过期按 40014/42001 刷新重试一次参考渠道实现；`message/send` msgtype=`textcard`，`touser=单 userid`，`url=控制台通知回跳地址`。
- **文案**：title=`{会话名称}相关任务已完成/执行失败`（会话名快照与清洗口径沿用 web push 设计 §5）；description=`任务已执行 {时长}，点击查看结果`；不含简历内容、回复正文等业务数据（脱敏口径同既有设计）。
- **结果规范化**：errcode 映射 SendResult——0 成功；40031/43004/81013（userid 不存在/无权限/不在可见范围）→ target_invalid（撤销目标并标记绑定失效，引导重新绑定）；42009/45009 限流 → retryable；网络/5xx → 有限重试。每个目标独立 delivery 记录（通知核心既有机制），保证一对一可追溯。
- **出入站安全**：复用 `web_push.py` 的 PinnedHTTPSConnection/域名白名单模式，固定 qyapi.weixin.qq.com。

### 4.4 点击回跳（决策 4）

复用 web push 设计已定流程：textcard url 指向 `/notification?ref=...` → 登录核验 `GET /api/notifications/messages/{ref}` → 定位原租户/会话 → 跳转原会话页。前端 `ChatContainer.vue` 的已有会话定位逻辑按 web push 设计 §5 的要求实现（不裸拼 `_sid`）。

#### 登录后直达原会话（2026-11-30）

- 通知入口根据消息所属租户读取对应登录凭证。需要登录时保留经校验的站内通知入口，登录成功后继续解析并打开原会话。已有有效凭证时直接打开原会话。
- 进入原会话时使用现有 `_load_session` 路径，沿用通知已核验的会话、数字员工和执行标识。冷启动及登录后的导航在正确租户上下文初始化。
- `ask_user` 的待答资格控制发送。已经发出的通知按原会话及其权限解析，用户答复、任务恢复执行或结束后仍可查看。通知或原会话已删除、账号或租户不匹配时，继续按原授权规则处理。定时任务通知沿用任务视图和当前资源规则。

### 4.5 开启与偏好（决策 6）

- 通知设置页的企微开关可在未绑定时打开，绑定并登记 target 后启用偏好。已绑定的用户可直接开关或解绑。
- 开启后新接单任务才纳入；不补发历史（沿用 web push 设计口径）。
- 企微应用可见范围即天然开关：不在范围内的成员 OAuth/匹配绑定直接失败并提示。

### 4.6 配置与运维

- ~~`configs/config.yaml` + `src/config/settings.py` 新增：`notifications.wecom_app.{corp_id, agentid, secret, enabled}`~~（2026-11-13 决策 7 变更：该全局节已删除——通知应用凭据为租户自备，租户管理员在「连接中心 → 渠道配置」保存，见决策 7 与 §4.3）。保留平台全局配置：`notifications.wecom_task_min_seconds=300`（时长阈值，平台行为参数非租户凭据）、通知回跳域名（复用站点域名 `app.public_base_url`，含绑定 OAuth redirect_uri）。
- 企微管理端配置改由各租户自助（原「一次性平台配置」口径作废）：每个租户在企业微信后台创建自己的独立通知应用（corp_id/agentid/secret）、配置可信域名与可见范围，凭据填入连接中心渠道配置；成员绑定入口与 OAuth 回跳域名仍由平台站点域名承载。
- 观测：投递走通知核心 delivery 台账；失败原因分类可见（未绑定/不在范围/发送失败/租户未配置）。

## 五、明确不做

- 不做页面在线心跳/presence（决策 3 修正砍掉）。
- ~~不做钉钉/飞书工作通知渠道~~（2026-11-15 飞书、2026-11-16 钉钉均已按同模式接入，见决策 7 追加）。
- 不做过程进度推送、任务取消/结算提醒（沿用 web push 设计首期口径）。
- 不动 Desktop/Runtime 与渠道对话链路；web push 渠道代码保留、默认停用。

## 六、风险与验证

| 风险 | 缓解 |
|---|---|
| 企微后台配置（可信域名/回调）遗漏致 OAuth 失败 | 部署文档列运维清单；绑定失败页展示具体 errcode 提示 |
| 用户换号/离职后 touser 失效 | errcode 40031/81013 自动撤销目标并标记绑定失效 |
| 5 分钟阈值误伤/误放 | 配置化；上线后按投递台账与用户反馈调整 |
| 通知与渠道对话混淆 | 独立通知应用（独立 agentid），用户可单独设置 |

验证：
- 单测（`./scripts/dev_test.sh <相关测试> -p no:cacheprovider -q`）：触发判定（时长阈值边界/非 web 会话不推）、OAuth 回调换 userid 与 state 校验、手机号预填只读不写、Adapter errcode 分类映射、解绑撤销 target。
- 真机验收由用户安排真实企微账号：开启后完成 OAuth 绑定，验证长任务完成、短任务失败、澄清问询及点击回原会话。短任务成功不推，解绑后刷新不重绑，验证只升级服务端的兼容组合。
