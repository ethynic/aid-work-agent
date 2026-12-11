# web_c 渠道接入数字员工身份模式（identity_mode）参考指南

> **文档性质**：web_c 渠道改造开发参考，基于 2026-12-11 wecom_kf 身份模式拆分（提交 78327ef4）的落地经验整理。
> **机制出处**：`src/services/subagent_identity.py`（运行期解析）、`src/api/agent_definitions.py` `_validate_identity_mode`（保存定版）、SKILL.md frontmatter `identity_mode`（技能声明）。
> **关联事故**：243 生产 2026-12-11 AI系统助手身份串用（trace tr_runner_aec947c970004a4684cbf9f494543585）——LLM 把归属员工手机号当对话用户手机号委托登录，绕过短信验证写入外部系统。

---

## 1. 两种身份语义（改造必须先对齐的概念）

web_c 与 wecom_kf 一样面向 C 端访客，同一渠道承载两种语义，拆分维度是**"委托登录身份是谁 / 数据主人是谁"**，与渠道无关：

| 维度 | assignee_proxy（代理归属员工） | visitor_self（访客本人） |
|------|------------------------------|------------------------|
| 典型场景 | 售前咨询（pre-sales-api 技能） | AI系统助手 / 自动填表（form-filling-api 技能） |
| 数据主人 | 归属员工（线索归他） | 微信侧/web 侧访客本人（B 端员工借用 C 端渠道） |
| 委托登录身份 | `assignee_phone`（归属员工手机号） | 访客经 SMS 验证绑定到 `users.phone` 的本人手机号 |
| 留资/写库内容 | 访客的信息（线索，assigned_to=归属员工） | 访客口述的"他的客户信息"，以访客本人身份登记 |
| 「归属用户」字段 | 参与（留资归属 + 委托登录 + 通知接收人） | **全程不参与** |

**核心原则：身份语义属于数字员工（技能声明驱动），不属于渠道。** web_c 不需要新造一套身份机制，只需保证既有门禁在 web_c 链路的三个前提成立（见 §3）。

## 2. 既有机制速查（web_c 改造直接复用，不要重造）

### 2.1 声明与定版链

1. 技能声明：SKILL.md frontmatter 写 `identity_mode: visitor_self | assignee_proxy`（`src/core/skill_loader.py` 解析，非法值告警忽略）。
2. 保存定版：自定义数字员工保存时（`_validate_identity_mode`）按声明自动定版 / 校验显式值一致性 / 拒绝声明冲突；显式 null = 恢复自动；skills 变更后新组合无声明时清除残留值。
3. 存储位置：`subagent_definitions.identity_mode` TEXT 列（可为 NULL）。
4. 运行期解析优先级：**持久化值 > 技能声明推导 > 默认 assignee_proxy**。副本实例按 `tenant_agent_instances.base_agent_id` 回溯；文件版子智能体直读 `subagents/<agent_id>/SUBAGENT.md` 的技能声明兜底。推导链不依赖 master_agent 单例（Runner worker 链路没有它）。

### 2.2 三处工具门禁（web_c 自动继承，前提见 §3）

| 门禁 | 行为 | 生效条件 |
|------|------|---------|
| `get_channel_user_info` | visitor_self 不透出 `assignee_name/assignee_phone`，附 `assignee_note` 提示走短信验证 | `ToolExecutionContext.subagent_id` 非空 |
| `record_lead_capture` | visitor_self 直接拒绝（fail-closed），提示"访客本人模式下信息登记走短信验证 + 表单代填流程" | 同上 |
| `delegate_login.py`（form-filling-api 版） | 硬校验 stdin mobile 必须等于 `AID_USER_ID` 对应 `users.phone`（短信验证绑定值），未绑定/不一致 fail-closed，**先于缓存与登录接口** | `AID_USER_ID` 注入（技能子进程自动） |

注意：`delegate_login.py` 的身份门禁与 identity_mode **无关**（所有 visitor_self 场景硬兜底，模式解析异常也不重开主洞）；`pre-sales-api/scripts/delegate_login.py` 副本**没有**门禁——它就是要用 assignee_phone，不要"补齐"。

### 2.3 http_api 凭证脱敏（防直连登录绕过）

`http_api` 工具对响应数据递归脱敏 `client_token`（成功/业务错误/HTTP 错误三分支 + 大响应落盘文件），LLM 绕过 delegate_login 直连登录接口拿不到可用凭证，只能回到带身份门禁的脚本路径。已显式登记豁免：api-meta `user_token_name` 自定义凭证字段名暂不脱敏（见 `src/tools/network/http_api.py` 键集处注释）。

## 3. web_c 接入核对清单（改造时的关键前提）

### 3.1 ToolExecutionContext.subagent_id 必须传对（门禁解析的依据）

Runner 链路工具上下文由 `executor.py` 构造：`subagent_id=getattr(config, "dir_name", None)`（`src/services/agent_runner/runtime/executor.py:310`）。web_c 会话走 Runner 提交（`src/api/agent_runner_web.py` → `channel_context.py`），只要数字员工装配链不绕过该构造，模式解析自动生效。**改造时核对点**：web_c 新增任何工具执行路径时，确认 `ToolExecutionContext.subagent_id` 携带当前数字员工标识——漏传会导致 visitor_self 智能体静默降级为 assignee_proxy（旧行为，门禁失效但不报错）。

### 3.2 kf_context 的 web_c 降维口径（不要对齐 wecom_kf 的字段集）

web_c 的 kf_context 构造在 `src/services/agent_runner/channel_context.py` 的 `source == 'web_c'` 分支，按 web_c 语义降维：

- `adapter=None`（无发送适配器）、`open_kfid=None`（该列是 wecom_kf open_kfid 语义，web_c 线索靠 `session_id` 关联）
- `kf_config.tenant_user_id` 来自**渠道配置 `lead_assignee_user_id`**（留资归属员工，方案 2）——这就是 web_c 版的「归属用户」，assignee_proxy 场景的留资归属、assignee 快照、通知接收人全链路已复用
- `channel_user_info` 当前传空 dict

**核对点**：visitor_self 场景下该分支照常工作，但注意 `record_lead_capture` 门禁在模式解析之后、kf_config 消费之前，visitor_self 不会走到 tenant_user_id 消费，无需在 kf_context 层做模式特判。

### 3.3 get_channel_user_info 的 web_c 回退路径

web_c 无 adapter，`get_channel_user_info` 走 `_from_users_db` 回退（读 `ToolExecutionContext` + users 表），**当前不返回 assignee 字段**——visitor_self 门禁在该路径是空操作（无字段可藏）。改造提示：

- 若未来 web_c 需要透出归属员工字段（如对齐 wecom_kf 给外部推送做字段映射），**必须同步把 visitor_self 门禁加进 `_from_users_db` 路径**，这是历史上踩过的洞（工具描述说 assignee_phone"可用于委托登录"导致 LLM 拿去当用户手机号）。
- `_from_users_db` 读到的 `nickname/avatar` 是 users 表已落库信息；web_c 用户的 `users.phone` 若由短信验证绑定写入，语义与 wecom_kf 完全一致（同一张表、同一个绑定函数）。

### 3.4 短信验证流（visitor_self 的身份建立过程，渠道无关）

`get_user_phone.py`（form-filling-api 技能）+ `sms-verification` 技能均通过 `AID_*` 环境变量取身份（`skill_executor.py:381-385` 从 ToolExecutionContext 注入），渠道无关。web_c 的 visitor_self 流程：

```
get_user_phone（无参）返回 bound:false
  → 请访客提供 11 位手机号
  → sms-verification 技能发码（计费走 billing_audit.md §4.5 短信标准模式）
  → get_user_phone.py verify 校验并写 users.phone
  → delegate_login.py（门禁自动放行：mobile == users.phone）
  → http_api 业务写入（${client_token} 会话托管）
```

**计费提醒**：web_c 场景新增短信发送不新增调用点（复用 sms_cli），无需额外计费审计；若 web_c 改造新增 LLM/Embedding 调用点，按 `.claude/rules/billing_audit.md` §3 自检。

### 3.5 短信验证绑定的"一次验证、长期有效"语义

`users.phone` 绑定后后续对话不再验证（get_user_phone bound:true 直接过）。两个含义：

- web_c 签名/匿名双身份模式下，**匿名访客**（无 user_id）无法完成验证绑定——visitor_self 场景要求会话有真实 `user_id`（`AID_USER_ID` 缺失时 delegate_login 门禁 fail-closed 拒绝，这是预期行为，不是 bug）。改造时若要放开匿名访客的 visitor_self，必须先解决身份归属（新注册渠道用户），不要绕过门禁。
- 手机号是"渠道用户身份"的强断言：同一访客换渠道（web_c ↔ wecom_kf）绑定关系跟随 `user_id`，`channel_user_id` 不同但 users 行相同则共享绑定态。

## 4. 渠道配置页口径

- web_c 渠道配置的「留资归属员工」（`lead_assignee_user_id`）语义与 wecom_kf 的「归属用户」一致：**仅 assignee_proxy 场景参与**。字段名保持不变，hint 统一口径：「该员工的手机号用于代理归属员工类数字员工（售前留资）委托登录登记线索；访客本人（visitor_self）模式的数字员工不使用本字段」（参考 `saasChannel.ts` 的 `ownerUserHint`）。
- `advisor_qr_file_id`（顾问二维码）与身份模式无关，两场景均可使用，不要挂在身份门禁里。

## 5. 改造验证点（完成后逐项核对）

- [ ] assignee_proxy 不回归：web_c 售前数字员工留资 → `bs_lead_capture_leads` assigned_to/assignee 快照正确 → recap external_push 委托登录仍用 assignee_phone（服务端 `_delegate_login`，零改动）
- [ ] visitor_self 生效：AI系统助手类数字员工经 web_c 对话 → `get_channel_user_info` 不含 assignee 字段（或 web_c 路径本就不透出，确认无新增）→ `record_lead_capture` 被拒并给出短信验证 hint → 短信验证绑定后 `delegate_login` 放行且 mobile 与绑定值一致
- [ ] 门禁前置校验：未验证直接要求写外部系统 → delegate_login 返回"尚未完成手机号短信验证"
- [ ] 直连登录绕过封堵：http_api 直接 POST login_url → 响应 client_token 为 `[REDACTED]` 且带 credential_note
- [ ] 副本实例：数字员工副本（agent_id != base_agent_id）经 web_c 使用时模式解析走 base_agent_id 回溯正确
- [ ] 主智能体兜底：web_c 若有无数字员工上下文的会话（subagent_id 为空），行为退化为 assignee_proxy（旧行为，不回归）

## 6. 已知边界与登记（引用，勿重查）

- 保存侧 `resolve_declared_identity_mode` 走 master_agent 技能注册表（管理 API 进程本就有 master_agent）；与运行期推导链存在理论不对称（注册表缺技能时保存侧视为无声明），量级极低，已记录。
- http_api 脱敏键集仅 `client_token`；`user_token_name` 自定义声明豁免与字符串内嵌 token 不脱敏的边界见 `http_api.py` 注释登记。
- 存量定义（identity_mode NULL）行为不回归：默认 assignee_proxy，部署后建议把 visitor_self 类数字员工定义重新保存一次让模式定版落库（避免运行期每次直读 SKILL.md 推导）。
