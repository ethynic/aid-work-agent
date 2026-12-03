# 客户端构建与安装入口

## 构建入口

- Runtime 安装器和 BOSS、企微、微信、浏览器离线插件各自出包，见[统一打包手册](../docs/guides/deployment/runtime-boss-release-guide.md)。安装使用对应交付 ZIP 中的“先读我.md”。
- agent2 验收通道见[单组件打包与发布教程](../docs/guides/deployment/agent2-runtime-release-walkthrough.md)。
- 完整桌面对话客户端见[桌面客户端构建手册](../docs/guides/clients/desktop-agent-client-build-manual.md)。
- 插件容器格式和构建资产见[插件打包说明](runtime-plugin-packaging/README.md)。

### 外部 MCP Host 的 BOSS 独立 CLI

在 Windows x64 构建机先运行 `npm --prefix clients/shared ci --ignore-scripts` 和 `npm --prefix clients/boss-resume-assistant ci --ignore-scripts`，再从仓库根用 Git Bash 运行 `bash clients/boss-resume-assistant/scripts/pack-release.sh`。生成的 `boss-resume-assistant-<版本>.tgz` 携带已构建的 Win32 模块和 Koffi 原生依赖。交付前在空目录安装，并验证 `createKoffiApi()` 可加载。外部客户机需 Node 22 或以上且可访问 npm registry，运行 `npm install -g <tgz路径>` 安装。

### Runtime 多 Provider 配置（微信等新能力的启用入口）

Runtime 支持在**一台设备上承载多个受信 Provider**（BOSS 直聘之外如微信操作能力）。配置入口是 `config.json` 的 `providers` 字段（key → 各 Provider CLI 入口绝对路径，本地管理员手工配置，**禁止云端下发**）：

```json
{
  "server": "https://agent2.aidingyi.cn",
  "device_id": "...",
  "bossCliEntry": "C:\\...\\boss-resume-assistant\\dist\\src\\cli\\index.js",
  "providers": {
    "weixin": { "entry": "C:\\...\\weixin-cli\\dist\\src\\cli\\index.js" }
  }
}
```

规则与现状（与 `clients/agent-tool-runtime/src/providers.ts` 受信注册表及服务端 `src/local_tools/catalog.py` 的 `TRUSTED_PROVIDERS['weixin']` 一致）：
- `boss-recruiting` 恒可用：`bossCliEntry` > `providers['boss-recruiting'].entry` > 包内默认入口（只装 BOSS 的存量设备零配置不变）；
- 其余 Provider（当前为 `weixin`）**仅在 `providers` 显式配置 entry 时启用**——未配置=未安装，不上报 capability、不领取对应任务；
- capability 上报为 `providers` 数组 + `provider_manifests`（provider_id/manifest_digest/protocol_version），服务端按此路由任务。

**微信 Provider（`ai.aidwork.weixin`）启用前提**（三者缺一不可）：
1. **安装**：目标机器具备微信操作 CLI（weixin-cli 构建产物），并在 `config.json` 的 `providers.weixin.entry` 配置其入口路径；`aid-runtime doctor` 逐 Provider 自检通过、`status` 列出 weixin；
2. **受信**：CLI 的工具集必须落在服务端与 Runtime 双侧受信清单内——设备侧 `weixin_probe`（探活/自检）、`weixin_chat_search`（会话检索）、`weixin_name_resolve`（群/联系人名称定位，业务侧目标解析依赖）与统一写操作 `weixin_message_send_v2`（走许可/证据链；服务端经 v2 受控写协议派发，不经 v1 发送）；清单外工具一律 TOOL_NOT_ALLOWED；
3. **capability**：配对后设备上报的 capabilities 含 weixin 条目（manifest digest 匹配），服务端才会把微信任务派给该设备。

> 版本边界：v2 受控写协议未交付前 v2 任务在 Runtime 侧 PROTOCOL_NOT_SUPPORTED 拒绝、不降级旧发送。因此**仅安装+配置 entry 不会产生任何自动发送行为**；发送链路的服务端总开关见 `docs/guides/deployment/weixin-marketing-rollout.md`。

## 九、客户端计费接入规范（三模式，新客户端必读）

> 下列激活/ClientBinding 说明面向相应独立客户端接入，不是 Runtime/BOSS 的安装步骤。Runtime/BOSS 使用已有 Device 配对身份，不要求用户再取得独立 API token；其当前流程见本文顶部链接。

> 设计总纲：[docs/design/billing/client-billing-integration-design.md](../docs/design/billing/client-billing-integration-design.md)
> 铁律：**客户端永远不上报金额**。金额由服务端按价目表/用量计算，客户端只产生"事实"。

### 1. 选模式

| 模式 | 适用场景 | 计费方式 | 需要开发的工作 |
|------|---------|---------|--------------|
| A 代理模式 | 客户端需要 LLM 能力 | 调用经服务端代理，按 token 计费 | 走 `POST /api/client/v1/llm/chat`（协会信息收集客户端同款） |
| B 动作模式 | 客户端执行**服务端下发**的命令 | 按价目表对成功命令计费 | 实现 MCP Provider 接入 agent-tool-runtime（boss cli 同款），价目配 `boss_tool_billing` 同款配置 |
| C 上报模式 | 客户端**本地自主执行**，不经云端下发、不经服务端代理 | 客户端报事实，服务端按 `client_usage_report` 价目表计费 | 见下方接口契约 |

接入流程（三种模式通用前置）：找管理员拿激活码 → `POST /api/client/v1/activate` 换 `access_token`（绑定机器）→ 之后所有请求带 `Authorization: Bearer <token>` → 计费数据自动出现在租户计费页面与管理后台，无需前端改动。

### 2. C 模式接口契约（`POST /api/client/v1/usage/report`）

请求（单条对象与 `{"reports": [...]}` 批量（≤100 条）二选一）：

```json
{
  "client_ref_id": "uuid-v4（幂等键，8-100 字符，网络重试复用同一个）",
  "command": "weixin_add_friend",
  "kind": "action",
  "quantity": 1,
  "arguments_summary": {"target": "张三"},
  "session_id": "客户端本地会话标识（可选）",
  "occurred_at": "2026-09-01T12:00:00+08:00（可选，仅存档）",
  "detail": {"任意事实字段（可选）"}
}
```

- **payload 不含金额字段**，传了也会被忽略；金额 = 服务端价目单价 × quantity（十进制 ceil 到分）
- 价目配置在服务端 `configs/config.yaml` 的 `client_usage_report` 节（匹配优先级 `client名:命令` > `命令` > default），**大小写敏感精确匹配**，未列名命令按 default 计费（default 默认 0=免费——管理员配价时建议给地板价，防客户端换名命令绕费），改价重启生效
- `kind` 枚举：`action`（默认）/ `llm` / `custom`
- 响应 envelope：`{success, accepted, failed, results}`；`success` 仅在全部条目成功时为 true，部分失败看逐条 `results`
- `results` 每条两种形状：成功 `{client_ref_id, success: true, duplicate, credit_cost, balance_after}`；
  失败 `{client_ref_id, success: false, error: "RECORD_FAILED"}`（可原样重试，复用同一 client_ref_id）
- `duplicate=true`（此前已上报过）与 0 元条目的 `balance_after` 为 `null`，表示"本次调用未动余额"，对账以 `credit_cost` 为准
- 截断规则：`arguments_summary` 序列化 >1000 字符截断；`detail` 整体 >1500 字符整块丢弃替换为 `{"_truncated": ...}`；`command/quantity/user_id` 等计费事实键以服务端为准，客户端传同名键无效
- **端点默认关闭**（`client_usage_report.enabled: false`）：未开启时请求返回 HTTP 404 `{"detail": "USAGE_REPORT_DISABLED"}`（鉴权仍先行：无 token 是 401）。接入前联系管理员开启并配价
- 网络失败本地重试必须复用同一 `client_ref_id`；服务端不可达时本地排队补报即可，不会丢账（只要最终报上来）
- 余额不足不阻断上报（动作已发生），余额走负后由充值/提醒机制兜底

### 3. 已接入客户端

| 客户端 | 模式 | 台账 stage |
|--------|------|-----------|
| association-client（协会信息收集） | A 代理 | `official_profile` / `search_profile` / `wechat_*` 等 |
| boss cli（招聘） | B 动作 | `boss_tool` |
| （预留）本地自主执行客户端 | C 上报 | `<client_name>_<kind>` |
