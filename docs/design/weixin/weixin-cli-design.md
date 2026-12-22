# weixin-cli：第一方微信操作 CLI / MCP Provider 设计

> 状态：✅ 已实现并持续维护（2026-10-09 按当前代码整合重写）
>
> 上位规范：[第一方 CLI / MCP Provider 架构与开发规范](../../system/first-party-cli-mcp-provider-standard.md)
>
> 第一参考实现：[BOSS CLI 接入设计](../recruiting/recruiting-cli-agent-integration-design.md)
>
> 本文档是 weixin-cli 的唯一现行架构设计文档，按 `clients/weixin-cli/` 实际实现撰写；
> 原始路线图设计（2026-08-11）、计费关联设计（2026-08-27）与 M0 冻结/P1-P3 probe 报告等
> 过程文档已删除，有效内容并入本文（过程明细见 git 历史）。

## 1. 定位

`weixin-cli` 是项目第二个第一方 CLI：独立、标准、可分发的 Windows MCP Provider
（provider_id `ai.aidwork.weixin`，`aid-weixin` 可执行，stdio transport，`local_required`，
平台 `win32-x64`），面向已登录且未锁屏的交互桌面会话，供人工终端、aid-work-agent
Local Tool Runtime / 桌面客户端、Codex 等标准 MCP Host 复用"操作微信 Windows 客户端"能力。

## 2. 工程形态与命令面

- Node.js ≥22 + TypeScript（ESM）；运行时依赖仅 `@modelcontextprotocol/sdk` 与 `zod`。
- 动词子命令：`probe / search / send / add / read / mcp / doctor / version`（对象一律作
  `--domain` 参数值）。聊天操作使用 `chat|chat-history|unread`，本机加好友使用
  `add --domain friend`。
- MCP 仅 stdio（`aid-weixin mcp --stdio`）；`doctor` 严格只读。
- 代码量级：src 40 文件约 3.9k 行、drivers（ps1+py）约 1.5k 行、tests 约 3.9k 行。
- C5 便携打包产出自包含 `aid-weixin.exe`（不要求用户安装 Node/Python）。

## 3. 架构分层

```text
human CLI adapter ─┐
                   ├─> operations（注册表，CLI 与 MCP 共用同一实现）
MCP stdio adapter ─┘        │
                            ▼
              platform（PowerShell 驱动执行器 / targetRef / nativeMessages / serverProxy）
                            │  spawn powershell -File <script>
                            ▼
              drivers/ps1（Win32 P/Invoke + UIA）
```

- **驱动协议**：TS spawn PowerShell 脚本，stdout 末行 `DRIVER_JSON: {...}` 单行 JSON；
  业务失败 `ok=false` 且退出码 0，非零退出映射 `INTERNAL_ERROR`；默认超时 300s，
  AbortSignal → `CANCELLED`。
- **操作契约**：operation 永不 reject，统一 `OperationResult`（success/code/message/
  effect ∈ none|applied|partial|unknown/data/retryable/run_id）；toolDefs↔registry
  启动期一致性校验 fail-loud。
- **微信交互机制**（drivers/ps1/win32-lib.ps1）：Win32 点击、输入和回车，UIA 枚举与标题校验。原生搜索使用剪贴板输入查询。PrintWindow 在本机采集图像用于气泡方向校对或视觉模型定位。发送入口的模型请求仅含空白输入框裁剪。
- **稳定性**：进程内单飞 + 跨进程命名管道互斥 `\\.\pipe\AidWorkAgent.AidWeixin.<scope>`
  （占用返回 `BUSY`）；写动作零重试；`ConversationAligner` 会话对齐/水位指纹；
  stderr 日志脱敏；DPAPI CurrentUser 加密 token。

## 4. MCP Tool 全集（7 个）

| tool | 作用 | 要点 |
|------|------|------|
| `weixin_probe` | 只读运行诊断 | 桌面、PowerShell、进程、窗口与登录就绪 |
| `weixin_chat_search` | 主窗口搜索好友/群 | 返回 5 分钟有效 `target_ref`（HMAC 签名，TTL 300s） |
| `weixin_chat_latest` | 同步当前已打开会话的最新消息 | 本机加密副本，MCP 仅返回同步元数据 |
| `weixin_message_send` | 向 target_ref 对应会话发送一条文本 | 多模态定位，目标和正文在本机核对，未知结果不重发 |
| `weixin_history_read` | 本机 UIA 读聊天历史 | 翻页 ≤10、内联 ≤200 条、超出落本机文件 |
| `weixin_unread_list` | 本机未读会话列表 | 只读不清角标 |
| `weixin_session_observe` | 本机 UIA 消息与气泡方向对齐 | 返回 `session_observer_v1` 结果；断层保留原水位 |

发送要求当前有效的本机 `target_ref`。插件核对会话标题、目标和输入框状态，并用本机消息证据确认发送结果。

## 5. 计费与密钥治理（服务端代理模式）

落地"方案 A：走服务端 LLM 网关代理"（原计费关联设计，已并入本节）：

- **服务端**：`/api/client/v1/llm/chat` 按 `CLIENT_MODEL_PROVIDER_MAP` 白名单将
  `GLM-5.3-Flash` 路由到智谱专用网关。沿用模型定价校验与原客户端用量计费。
  历史 `kimi-k3` 路由已于 2026-11-05 停用。
- **客户端**：`AID_WEIXIN_SERVER_URL` + `AID_WEIXIN_ACTIVATION_CODE` 惰性激活
  `POST /api/client/v1/activate` 换 access_token，DPAPI 加密存
  `%APPDATA%\aid-weixin\binding.json`；token 经 env 注入驱动子进程（不进命令行）；
  402 → `INSUFFICIENT_CREDIT`、401 → `CONFIG_MISSING`，不降级不重试。
- **降级**：显式 `AID_WEIXIN_KIMI_API_KEY` / `AID_WEIXIN_ZHIPU_API_KEY` 走本机直调，
  仅开发调试、不计费不入账；生产分发版以代理模式为默认。
- **安全事项（人工跟进）**：git 历史（commit 970b3961 及 experiments/probes 脚本）曾
  泄漏真实 Kimi key，**必须到 Moonshot 控制台轮换/吊销**——轮换是唯一收敛手段。

## 6. 安全不变量

- 只操作普通微信 `Weixin.exe` 与联合验证过的插件窗口；不 Hook、不注入、不碰私有协议；
- 短期不透明 ref（HMAC 签名，绑定账号/目标指纹/进程/TTL），写动作不接受模糊裸名；
- artifact/凭据本地 DPAPI（CurrentUser）加密；ref 限制在受控根目录；
- 消息正文只记长度与 hash；搜索词、联系人名按敏感字段脱敏；MCP stdout 仅 JSON-RPC；
- 进程单飞 + 跨进程命名互斥，用户操作与 Provider 调用不并行控制微信；
- Provider 不启动、退出或登录微信。

## 7. Probe 门禁与能力晋级

新增能力先经 `experiments/probes/<id>/probe.json`（假设/风险/允许动作/目标白名单）
走"假设—最小实验—证据—结论—产品化"；P0 观察 / P1 导航 / P2 沙箱写（测试账号白名单）/
P3 稳定性矩阵。晋级条件（终态可机器验证、清理路径、unknown 不重放、schema 无任意执行
参数、conformance + 跨 Host smoke）见上位规范。未过门禁的能力只存在于实验区，
不进 manifest。

## 8. 与协会客户端的隔离边界

协会客户端（clients/association-client*）是冻结的历史实现：一次性单向复制已验证的
窗口识别/前台守卫/DPAPI/cleanup 代码后双方独立演进；不修改协会侧任何文件、不抽共享包、
不反向调用、不以其回归为发布阻塞。未来新项目的微信需求统一使用 weixin-cli。

## 9. 测试与交付

- `node:test` 零第三方框架；40 个测试文件约 205 用例（MCP conformance、CLI 参数、
  driver 协议、OCR 匹配与取消、对齐器/气泡分段、名称会话族、server-proxy 激活、
  DPAPI、doctor、进度取消）。均为单元/契约级，真机验收随插件 Host 交付执行。
- 交付形态：Runtime 插件 Host 分发（C5 便携包 `aid-weixin.exe`），manifest/schema
  digest 随包。

## 10. 演进记录

| 阶段 | 内容 |
|------|------|
| M0 冻结 + M1 骨架（2026-08-11） | 协议样本冻结、TypeScript Provider 骨架（53 用例 + conformance 全绿） |
| M2 四能力（aee75f8e） | probe / chat_search / message_send / history_read 产品化 |
| 服务端计费（3f28e227，2026-08-27） | Moonshot provider + 模型白名单 + 激活/DPAPI + 402 语义 |
| C0 session_observer 契约（e4f9b899） | 冻结 `session_observer_v1` 观察契约 |
| C2 常驻 OCR / 对齐器（54020c08） | ocr_server 常驻进程 + ConversationAligner |
| C5 便携打包（78f56627） | 自包含 exe 分发 |
| 插件 Host 交付（f1087289） | 随 Runtime 插件宿主 Windows 验收包交付 |

方向变化说明：原路线图的搜一搜/文章/公众号域（souyisou_search/collect、article_read/
get_url、official_account_follow）未产品化——实际方向转向会话观察/名称定位/许可写动作族；
原"不读聊天历史"的边界已由 history_read/session_observe 的实际能力取代。

## 11. 遗留与已知问题

- 服务端代理视觉链路要求部署环境配置非零的 GLM-5.3-Flash 价目；
- GLM 服务端真实计费及微信搜索、发送、添加好友的真机联调待验证；
- git 历史泄漏 Kimi key 待人工轮换（§5）；
- `provider-manifest.json` 静态快照列 6 个 tools，落后于实际 8 个（name_resolve/send_v2
  未入快照），与 `src/mcp/manifest.ts` "digest 不入文件避免漂移"的注释不一致，待对齐；
- `package.json` description 仍写 "M1 骨架"，未随里程碑更新（ cosmetic）。

## 12. 本机添加好友

好友流程的鼠标操作先用 SetCursorPos 移动 Windows 光标，再用 SendInput 投递一对左键按下与松开事件。驱动在移动前后核对窗口身份、前台和截图坐标范围，确认实际光标仍在目标位置、命中本轮目标窗口或其子控件后才点击。窗口被覆盖、前台改变或光标偏离时停止。好友操作在当前可交互的 Windows 桌面执行，坐标缓存、关窗归属及申请结果确认沿用原有行为。参见[开发计划](../../plans/plan-weixin-agent-friend-requests.md#phase-6-好友流程使用-windows-系统鼠标输入)。

`aid-weixin add --domain friend --identifier <手机号或微信号> [--verify-message <验证语>] [--json]` 每次处理一个明确的标识。省略验证语时保留微信预填内容。操作复用 CLI renderer、统一 `OperationResult`、桌面互斥及 PowerShell Win32 驱动，要求当前微信已登录且窗口可交互。

操作顺序为主窗口「+」→「添加朋友」→输入修剪后的标识并回车→核定当前搜索结果。弹窗按微信进程与准确标题识别。坐标从当前窗口的截图获取，点击前检查坐标范围及窗口身份。在模型等待期间，用户可能在同一窗口换搜目标，因此模型返回后还需本地重拍并核对搜索窗口内容。初始结果已是好友或明确显示已发送申请时返回 `effect=none`，查无结果返回 `TARGET_NOT_FOUND`。

点击「添加到通讯录」后，如果出现申请窗口则填写验证语并点击一次「确定」。当前标识的搜索状态明确显示申请已发送时返回 `request_sent`，微信确认直接添加为好友时返回 `friend_added`，两者均为 `effect=applied`。写入步骤后未能确认时返回 `effect=unknown`，调用方不得自动重试。

视觉定位强制使用当前微信 CLI 激活绑定及 `POST /api/client/v1/llm/chat` 的现有模型和用量计费路径。新入口不写 Workbuddy 的坐标缓存或联系人日志。微信 CLI 负责产生本机回执。0.1.4 起，同一操作通过签名工具 weixin_friend_add 接入连接中心。0.1.5 起，已配对 Runtime 使用设备凭证调用[好友视觉定位](../../system/runner-desktop-runtime-integration-contract.md#微信视觉使用设备配对)，复用既有模型和租户计费。终端 add 的 --search-only 在查找结果处停住，保留微信搜索窗口。服务端为用户提交的批次创建逐目标调用，Runtime 在选定设备串行执行。签名与回执见[微信好友申请共同检查点](../../system/runner-desktop-runtime-integration-contract.md#微信好友申请共同检查点)。

微信 CLI 0.1.6 的批量执行在本机缓存加号、菜单项和搜索输入框的窗口内相对坐标。按版本、布局及控件证据核对缓存，以安全确认后的重新定位替换失效缓存。每个目标的搜索结果和执行回执单独核对。每项收尾只关闭本轮拥有的弹窗，确认窗口消失，必要时重试。中断后由后续 CLI 在操作前识别可证明归属的旧窗口，复用 Runtime 原有回执补传和队列推进。终端只查仍保留搜索结果。详见[开发计划](../../plans/plan-weixin-agent-friend-requests.md#phase-4-固定坐标缓存逐条收尾与恢复)。

已配对 Runtime 的好友视觉定位只使用配对服务地址及设备凭证。运行环境同时含有 `AID_WEIXIN_SERVER_URL` 时，旧代理激活状态不影响好友视觉定位。分别缺少任一配对字段时返回 `CONFIG_MISSING`，由批次按回执的写入状态区分「未提交」与「待核对」。

开发完成记录（2026-11-24 补记；原开发计划已清理，Git 历史可查）：✅ 开发完成（2026-11-17）。本机 CLI、微信驱动和服务端视觉计费已落地，Windows 新增独测 7/7，真实微信已验到搜索。遗留：真实好友申请与积分扣减待验。

## 13. 移除本地 OCR

迁移前有五个工具直接依赖 RapidOCR。名称定位用它识别搜索结果和会话标题，许可发送用它核对当前标题，历史读取和未读列表各有一个 Python 驱动，持续观察用它提取消息正文、时间、输入框状态并参与水位对齐。旧发送走多模态读取标题和回执文本，再使用按 OCR 误差设计的本地匹配。环境探测、旧聊天搜索和本机添加好友均不调用 RapidOCR。

未读列表现已读取同进程 UIA 会话行的原生名称、预览和数字角标，候选项在本机用对应位置的红色像素复核。读取不会打开会话。同版真机验证覆盖三个带数字的角标，只有红点而无原生计数的行不推测数字。

许可发送的目标核对可以独立迁移。该步骤读取当前微信窗口同一进程的唯一 UIA 标题和输入框边界。预检与提交前精确核对已确认观察记录的原生标题，保留已有别名绑定。联系人搜索和观察的原有定位、水位与消息来源继续由各自入口负责。

发送入口收敛为 `weixin_message_send`。多模态通过计费代理定位不含聊天正文的界面控件，UIA 在本机核对会话和消息原文。签名插件声明由 CLI 生产，Runtime 优先消费实际安装包的声明。服务端继续接纳旧版本已经提交的 V2 回执。

名称定位复用发送的 UIA 搜索。以完整名称、「联系人」分区和当前选中项确认目标。同名的「最常使用」项在点击前返回歧义，微信 UIA 未公开这类候选的类型。本机加密保存定位证据，工具返回原有证据引用。名称定位和观察交接使用原生会话身份。多模态仍只在发送入口定位空白输入框的点击位置。

计费定位复用现有客户端 binding 与 `/api/client/v1/llm/chat`，模型使用现有白名单中的 GLM-5.3-Flash。固定控件的坐标在能验证控件与布局时可以缓存；区分客户端版本、DPI、窗口尺寸、布局和控件角色，缓存相对坐标。搜索结果行、当前联系人、发送结果和消息内容随交互变化，每次读取当前证据。

原生读取优先使用 Windows UI Automation。2026-11-17 在本机微信 4.1.15.13 只读核对到会话列表、消息列表、具名文本消息项和可读取的输入框。历史分页、消息发送方、重名联系人匹配和未读数仍需分别核定，不以控件枚举证明这些业务语义。端侧持续观察沿既有约定在本机读取，保留既有消息水位、发送许可与回执外层。无原生证据时报告对应失败或缺口。

本机探查中有唯一的 `current_chat_name_label`、`session_list`、`chat_message_list` 和 `chat_input_field`。消息行的原生边界横跨聊天列，不能从整行边界判断方向。可把原生文本行和现有本地气泡边界配对验证，文字始终来自原生节点。会话行名称中发现 `[n条]` 原生提示，须区分未读元数据行与相同格式的消息预览。其他 UIA 实现的原生读取和方向识别代码可作对照。 [会话列表参考](https://github.com/AngeCoo/wxauto-4.0/blob/main/wxauto4/ui/sessionbox.py) · [消息方向参考](https://github.com/FreeWisdom/wxauto-4.0/blob/main/wxauto4/msgs/msg.py)

### 历史读取和持续观察的本机原生消息

原生 UIA 提供正文、时间标签和文件等媒体描述。本机同帧画面提供气泡方向证据，并限定群聊昵称的匹配区域。群成员没有独立可核验节点时以未确认表示。正文、时间与昵称读取全链路无 OCR。

历史读和持续观察保留原结果协议，限本机 CLI/MCP 读取。先手动打开目标会话，由驱动核对精确标题并绑定该窗口进程的 UIA 选中会话行。旧 `target_ref` 只有显示名，历史读取要求改用当前会话的 `target_name`。观察水位只随有连续证据且方向已确认的消息前移。MCP 截图证据只保存本机，独立 `watch` 在内存中处理画面。

微信后台轮询沿用企微 CLI watch 的单轮串行模式。运行 `aid-weixin watch --target-name "<已打开会话全名>"` 启动一个本机轮询进程，默认间隔 10 秒。第一轮建立进程内水位，后续只输出新增条数。会话切换或视口无法连续对齐时保留水位。云端自动回复和 Runtime 消息批次上报已停用。

连接中心的群聊读取复用历史翻页。使用 `aid-weixin read --domain group-history --target-name "<已打开的微信群聊全名>" --json`，驱动核对选中会话的原生身份、完整标题和唯一的 UIA 群成员数标签，成功后才读取消息列表。翻页采样时继续核对群聊标记。原 `chat-history` 行为沿用。新读取域是本机命令，旧版本遇到它会直接报参数错误，签名派发范围沿用既有清单。见[连接中心设计](../../system/connection-center-design.md#211-微信-agent)。

**开发完成记录（2026-11-24 补记；原开发计划已清理，Git 历史可查）**：✅ 开发完成（2026-11-17），各阶段经 Windows 独立测试。计费视觉接口模型对齐 13/13；未读列表改读原生会话列表 38/38，真机三条未读且零代理请求；发送前原生标题核对与输入框定位 21/21，真机只读预检通过；名称定位复用原生搜索在微信 4.1.15.13 真机通过唯一联系人、未找到与同名歧义拒绝；发送入口收敛的单聊、群聊真机预检通过；历史读取与本地轮询的单聊、群聊真机核对通过，Runtime 与服务端阻断正文上报的独测通过；OCR 发行资产清理后 CLI 独测 175/175、打包 15/15，隔离签名包与便携包均无 OCR 或内置 Python。遗留：实际发送与计费扣费未在真机验证；运行包及服务器未部署，升级前旧 Runtime 可能仍尝试发出在途请求。

## 14. 单会话最新消息与本机副本

`aid-weixin read --domain chat-latest --target-name "<当前会话全名>" --json` 通过 UIA 读取已打开的单聊或群聊。从会话末尾向上读，首次建立最多十页的副本。后续最多扫描一百页，核对副本末尾的连续消息后立即停止翻页，只加入锚点之后的消息。锚点未找到或重叠有歧义时保留原副本并返回断层。确实没有新增时返回零条。

副本在当前 Windows 用户的本机应用数据目录以 DPAPI 加密并原子替换。时间线按从旧到新保存，复用企微的 `side`、`kind`、`text`、`time` 和可选 `sender_name` 结构。展示时间保留 UIA 标签精度。锚点同时核对连续正文、最近可验证的本地时间标签以及该标签后的消息顺序。同文消息按上下文区分，缺少可信时间和完整前缀时报告断层。副本绑定到微信进程启动时间及 UIA 选中会话身份。微信重启或确认不同会话身份后建立新副本，保留旧文件。聊天截图在本机用于判定气泡方向。

签名声明中的 `weixin_chat_latest` 返回同步状态、扫描页数和新增条数。本机 CLI 可读取新增正文。旧云端自动回复已停用，新版插件移除 `weixin_name_resolve`。已交付设备沿用原有服务端契约。发送继续复用 UIA 搜索和目标核对。开发完成记录（2026-11-24 补记；原开发计划已清理，Git 历史可查）：✅ 开发完成（2026-11-18），真机群聊与签名测试包通过，CLI 181 项、打包 15 项、声明 9 项、Python 113 项及复审通过。

## 15. 环境诊断与窗口恢复

`doctor` 与 `weixin_probe` 共用环境和窗口检查。保留 `weixin_probe` 调度名称、原参数与环境字段，补充主窗口状态、可核验的登录状态、运行就绪度和处理提示。窗口检查按当前交互会话枚举微信顶层窗口，可区分前台、后台、最小化、隐藏、进程存在但无已核对主窗口和窗口歧义。仅在 UIA 核实微信会话列表时报告在线。普通诊断不激活窗口，不取登录二维码、聊天内容或截图。

本机 `doctor --restore-window` 显式恢复窗口。已显示或最小化的唯一主窗口走现有 Win32 激活路径。点击 × 后留在托盘的会话通过 Windows Explorer 通知区 UIA 图标恢复，包括图标在隐藏面板的情况。恢复成功以可见前台和原生会话列表复核。进程存在但未识别到可恢复图标或主窗口、候选有歧义、桌面不可交互时报告具体状态。只操作已核对微信窗口或唯一通知图标，禁止启动新的微信实例来恢复。开发完成记录（2026-11-24 补记；原开发计划已清理，Git 历史可查）：✅ 开发完成（2026-11-18），真机三态、CLI 189 项、打包 15 项及独立复审通过。

2026-11-23 补充。新版微信的「更新说明」窗口可能与主窗口拥有相同的 Win32 类名和标题。主窗口枚举只排除 UIA 明确标为同进程 `mmui::WhatsNewWindow` 的候选。UIA 不可读时保留原有候选规则，两个真实主窗口仍报告歧义。可见微信窗口缺少可核对的会话列表时报告 UIA 不可读，登录状态保持未知。历史读取分别提示会话列表不可读、未出现当前会话标题及目标不匹配，沿用原错误码和目标身份校验。2026-11-23 在微信 4.2.0.13 真机读群聊通过，Windows 独立回归 198 项通过。

## 16. 输入与操作可靠性

2026-12-03 源码核查。`weixin_message_send` 使用原生搜索与标题核对，正文走 `WM_CHAR`，发送前从 UIA 校验原编辑器、焦点和完整正文。`weixin_chat_search` 仍有独立的候选搜索脚本。它从弹层获得候选，实际发送再独立确认对象。发送后以原视口和编辑器为基线匹配同文新增行，无法确认时保留未知。实现和待复现点见[开发计划](../../plans/plan-weixin-cli-input-reliability.md#phase-0-实现事实和待复现风险)。

后续先确认两个搜索入口的焦点、查询内容与提交前正文，再验证同文入站并发时能否确认本人出站。继续保留本机正文读取、已有草稿保护、单次提交和原许可。方案取证与验收遵循[桌面客户端操作可靠性指南](../../guides/development/desktop-client-operation-reliability.md)。

2026-12-04 真机基线补充（微信 4.2.1.10）。原生搜索对联系人、群目标仍能打开。「搜索网络结果」分组及其建议行是新增结构，非联系人目标（如文件传输助手）的行类型和 AutomationId 也变了，`Open-WeixinNativeSearchTarget` 会在候选选择处返回 `TARGET_NOT_FOUND`，目标实际在列表里。两条搜索入口、正文填写和 Runtime 正式入口的正常路径都已跑通（只输入，停在提交点之前）。同日的故障注入确认了几个缺口：候选搜索不核对查询全文，不完整查询和被追加的旧查询都不会被发现；候选搜索点击搜索框后失焦时，查询字符会分投两处，其中一个进入当前聊天的输入框成为草稿；原生搜索的面板探测只认窗口类名，残留的搜索面板和右键菜单都会被当成“已有面板”并报 `FOREGROUND_LOST`；前台守卫失败会上报成 `INTERNAL_ERROR`；原生搜索在点击候选之后不再检查前台。发送前的各项保护在 15 项注入里全部拦住，没有到达提交点，也没有按键落到第三方窗口。回执判定器不看消息方向，同文入站和本方发送无法区分，仍是没有真机记录的码路假设。接收夹具的独立核对推翻了“延迟消费时粘贴为空”，那是夹具自身的测量竞争；它同时证实 `Send-WeixinUnicodeChar` 从未发出过字符，其嵌套结构体赋值在 PowerShell 里只改副本。用构造正确的事件在真实搜索框实测，微信接收系统 Unicode 按键，原“微信丢弃 Unicode 按键”的记录不成立。本机剪贴板被远程桌面客户端、UU 远程、微信输入法和剪贴板历史监听，每次内容变化后的几十毫秒内被反复打开：写入后 5 到 50 毫秒内打开剪贴板，多数尝试失败。原生搜索“写入后立即粘贴”只靠最初几毫秒的余量，搜索词输入宜改为不依赖剪贴板的路径。结果与证据见[开发计划](../../plans/plan-weixin-cli-input-reliability.md#phase-1-真机基线记录2026-12-04)。
2026-12-04 修复与复验（Phase 2，提交 `dc5a87d0e`、`a2e568a02`）。两条搜索入口共用一个搜索词写入函数：首选 UIA `ValuePattern.SetValue`（真机 27/27 逐字一致，不经键盘），系统 Unicode 按键只作后备（本机输入法环境下 14 个合成字符串里 5 个被改写，全文回读拦下），两条路径都以搜索框全文回读为完成条件。原生搜索等结果列表出现完成分组后再采样；候选搜索点击后先确认搜索框焦点，查询全文核对不过时不截图，失败时关掉面板；两条入口都先处置残留面板，面板探测同时核对 UIA 类。前台守卫失败统一报 `FOREGROUND_LOST`，原生搜索在点击候选之后继续核对前台，`CTRL+C` 的键表已补。正文在提交前核对失败时，输入框里是本轮写入的开头片段才清除，否则提示人工核对。最终代码在真机上的故障注入全部在提交点之前停住，第三方窗口收到的按键数为 0；接收夹具 11 项里 9 项通过，两个剪贴板压力用例因 UU 远程占用剪贴板未通过，微信已不使用粘贴。回执方向没有改动，仍是没有真机记录的码路假设。结果与证据见[开发计划](../../plans/plan-weixin-cli-input-reliability.md#真机验证记录2026-12-04微信-42110用户授权时段全程未发送)。
2026-12-04 原生搜索的「功能」分组目标与实发验收（提交 `b100409d6`）。微信 4.2.1.10 的搜索结果里，「搜索网络结果」会排在「功能」之前，并带一条与查询同名的建议行。原生搜索改为遍历完整列表，「聊天记录」「搜索网络结果」下的行一律不是候选；「功能」分组下的行要同时满足行类型、AutomationId 前缀和名称整行等于目标，才作为候选，且只对 `other` 类型生效，其余同名情况报 `TARGET_AMBIGUOUS`。列表加载完成以「出现完成分组且子项数不再变化」为准。真机上文件传输助手和私聊都能打开并核对标题。同日经用户授权完成实发验收：经 Runtime 入口给文件传输助手 20 条、给约定私聊 20 条，40 条全部由驱动确认界面新增同文行，并由读取工具逐条核对为本人发送、恰好一次，没有重复、未知或发错会话；远端送达无法在发送端观察。三类会话的只输入验收 6/6 停在提交点之前。搜索不存在的目标时报 `TARGET_AMBIGUOUS` 而非 `TARGET_NOT_FOUND`，尚未修正。结果与证据见[开发计划](../../plans/plan-weixin-cli-input-reliability.md#phase-3-实施记录2026-12-04)。

2026-12-07 正文输入与发送回执修复。正文先核对本次剪贴板内容并整段粘贴，使用微信输入框的 UIA 值确认全文。正常粘贴未落地时，仅在原会话、输入框焦点及本轮草稿归属可确认时进行一次字符输入恢复。提交前失败时，只清理仍可辨认的本轮草稿。发送后沿用发送前的会话底部连续性证据，在新增区间用同帧 UIA 消息与本机气泡位置确认唯一一条完整同文本人消息，允许其他群友消息穿插。短暂视口波动或消息列表不可用时在原预算内只读重采样，依然无法确认时返回未知。[开发与验证记录](../../plans/plan-weixin-cli-input-reliability.md#phase-31-正文输入与发送回执修复)

2026-12-07 实发排练复现候选搜索的固定点击点在当前布局中落在搜索框之外。候选搜索按微信原生搜索编辑器的 UIA 矩形取点击点，核对该点仍命中同一控件及前台窗口，等待编辑器确实取得焦点后再写入查询。 [排练证据与验收](../../plans/plan-weixin-cli-input-reliability.md#phase-32-runtime-三私聊实发验收)

2026-12-07 发送异常恢复增量。正文临时剪贴板写入同时标记排除 Windows 历史和同步。发送结束或发送前失败时，仅清理仍属本轮的剪贴板内容。剪贴板清理独立于已确认正文的提交以及原回执。部分粘贴组合键投递后，在原会话和原编辑器观察有归属的草稿并清理，停止本次提交。发送后截图暂时失败沿用剩余只读轮询，目标身份不符仍立即停止。 [异常场景与测试](../../plans/plan-weixin-cli-input-reliability.md#phase-33-发送三类异常修复)

## 17. 内部命令：解码准备与本地库聊天记录导出

`aid-weixin lab` 下有两个不对外公开的内部命令，输出固定为 `OperationResult` JSON，均不进帮助、README 与 MCP 工具表。`lab --domain decode-prep` 判断当前能否解密微信本机数据库，能则返回 DPAPI 加密的各库密钥，否则返回“不能解码”；它不读取聊天内容，只读访问微信进程内存，是 §6 之外唯一接触进程内存的步骤。`lab --domain chat-export --name <会话名> [--limit N]` 基于解码准备的结果在内存里解密本机库，读出指定会话最近的聊天记录，不经过微信界面。方法、输出契约与限制见[内部设计](weixin-cli-decode-prep.md)，进度见[开发计划](../../plans/plan-weixin-cli-decode-prep.md)。微信 Linux 版（容器内，按 4.1.13.29 核对）走同一入口的 Linux 分支：两个命令在 Linux 上必填 `--data-root`，密钥只留在进程内，成功输出不含 `encrypted_key`，见内部设计 §7。
