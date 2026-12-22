# wecom-cli 当前会话只读核对

## 2026-12-22 聊天页锚点链备用驱动

[P74](#p74-窗口会话核对)停用了按会话查询参数判断当前窗口，原因是查询参数没有与聊天窗口绑定。[2026-12-22 实验](../../research/wecom-current-session-detection-research.md#18-2026-12-22-聊天页锚点链稳定性实验)改从聊天页对象本身取数，505 次随机切换无错读。据此在[实验目录](../../../clients/experiments/wecom-current-session-probe/README.md)新增备用驱动 `drivers/py/wecom_chat_views.py`。**未注册、未启用**：正式 CLI、插件包、Runtime 和服务端均不引用，发送链路仍按 P75 复制标题核对。本节取代下文「原实验记录」中把草稿语句绑定值当作当前会话的原理，其余章节不变。

### 原理

每个聊天窗口（主窗口 `WeWorkWindow`、独立聊天窗 `WwStandaloneConversationWnd`）各有一个 `wework::ui::InstantMessaging` 对象，代表该窗口的聊天页。切换会话时企微销毁并重建聊天管理器，`InstantMessaging` 对象本身不变，读数因此跟随窗口，而不是「最近打开过的会话」。

`InstantMessaging` → 宿主窗口句柄、`IMChatManager` → `Conversation`（会话 ID、名称）

各步成员都按对象结构在运行时定位，每一步必须恰好一个候选，否则返回未知：

| 步骤 | 判据 |
|---|---|
| `InstantMessaging` 对象 | 首个 DWORD 等于该类的主虚表（按 RTTI 类名解析，this 偏移 0） |
| 宿主窗口 | 对象内唯一等于本进程顶层聊天窗口句柄的 DWORD |
| 聊天管理器 | 对象内唯一指向 `IMChatManager` 实例的指针 |
| 会话 | 管理器前 0x100 字节内唯一指向 `Conversation` 控制块的指针 |
| ID 与名称 | 控制块前 0x60 字节内唯一形如会话 ID 的 `std::string`，名称取其后 0x20 字节内的第一个字符串 |

群及 `O:`、`Y:` 等条目的名称取会话对象自带的名称。单聊的会话对象名称为空，按对端 vid 查 `User` 对象。本人 vid 优先取 `--self-vid`，否则取全部单聊模型 ID 中出现最多的操作数，并列则不解析名称。

### 驱动行为

- 只读：`OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ)`、`ReadProcessMemory`、`EnumWindows`（只读窗口类和属主进程）。不写目标进程、不注入、不操作界面与剪贴板。只扫描 4 GB 以下的已提交私有内存。
- 失败封闭：任一步候选不唯一返回 `VERSION_UNSUPPORTED`（`stage=layout`）；找不到类返回 `VERSION_UNSUPPORTED`（`rtti`）；找不到聊天页对象返回 `CONTENT_UNAVAILABLE`（`anchor`）。沿用原错误码，不新增。
- 瞬态重试：切换后 137–306 ms 内聊天页暂时没有管理器。驱动每 20 ms 重读，最多 500 ms，仍未就绪才报 `no_chat`。
- 虚表缓存：`--cache <路径>` 保存四类主虚表地址，每次使用前按 RTTI 类名逐个校验，企微升级后自动作废并重新解析。本机冷启动约 1.5 秒，命中缓存约 0.4 秒。缓存文件只有虚表地址，不含会话数据。
- 输出协议不变：stdout 末行 `LOCALDB_JSON: {…}`，退出码 0。`views` 按窗口句柄升序，每个窗口一条，含 `hwnd`、`hwnd_class`、`page_visible`（1 表示该聊天页是窗口当前显示的页面）和会话字段。会话字段沿用 §6 的 `status`、`conversation_id`、`kind`、`name`、`name_source`、`name_reason`、`name_candidates`、`peer_vid`、`self_vid`，窗口没有会话时 `status` 为 `no_chat`。顶层 `status` 取各窗口最差者：有 `no_chat` 为 `no_chat`，否则有 `id_only` 为 `id_only`。

### 限制与启用前待办

- 只在本机企微 5.0.13.8035（32 位）验证。类名和结构判据跨版本是否成立未知。写死的偏移有三处：聊天页对象的页面标志 `+0xe1`，以及沿用 §10 的会话 ID、联系人 vid 与名称偏移，换版本须重新核对。
- 未覆盖：企微重启、锁屏与睡眠、切换账号、过夜运行、其他机器和企微版本、并发来信、窗口最小化。
- 单聊名称来自 `User.name`，备注名场景未验证。
- 启用前须在正式 CLI 增加命令包装（参照原 `currentSession.ts`），并另行评审与标题核对的接线、缓存文件的存放位置，以及重试和回退顺序。

## P75 标题复制重采样

[实验依据](../../research/wecom-current-session-detection-research.md#16-p75-标题复制可靠性研究)。已知预期目标的发送链路（文本、群提及、图片、文件）在读取本次企微复制的新内容时，如果剪贴板序号再次变化但所有者仍是同一个企微窗口，丢弃旧值。在本次复制原有 1500 ms 期限内最多额外采样一代，空读和暂忙仍沿用原有限等待。恢复不重新发按键，不复用旧文本，普通成功路径不增加固定等待。

恢复前后确认前台、主窗口、几何、DPI 及已识别的群标题编辑框未变，读取前后核对序号和所有者。恢复值仍须经过对应入口原有完整目标核对，包括稳定群的空格规则、联系人后缀、复用和重试时的限制。变化持续、来源不可信或目标不符时不接受该读数，遵循原有重新定位或安全退出。本人标定保留已有限次恢复。正文、独立选择命令、无预期目标的调用及外部契约不扩展。P76 只调查窗口控件能否直接读到完整标题，不纳入 P75 发版。

## P74 窗口会话核对

本节取代下文以进程读数判断当前会话的决策。P73 跨群第 38 条从⑥到⑤时，界面显示⑤，独立复核仍匹配⑥。查询参数没有与当前聊天窗口绑定。只读实验通过界面标题与选中行独立核对，正确率低于 99% 或出现一次错判即停用。记录见[实验](../../research/wecom-current-session-detection-research.md#15-p74-六群只读切换)。

- 保留稳定会话标识解析、账号和进程检查、按 ID 查找最新名称及发送后按目标核定。仅停用进程会话探针对文本、提及、图片、文件和标定的决策，不能因为读数相符跳过标题或因为冲突拒绝正确窗口。
- 复用原有 ID 不可用时的窗口核对。目标名称必须可消歧，按 P73 约定处理唯一群标题的首尾空格。歧义、标题不符或无法确认时不写入，不发送。保持标定缓存命中路径，重新标定核对本人标题。保留输入、草稿与回执校验。对外工具契约不变。

## P73 会话缓存复核与群名首尾空格

客户 8023 的⑥群首次扫描不符，随后连续八次命中同一定位并读到不符。手动固定在目标群时，正式缓存副本返回不符，全新检测无结果。多候选能模拟这一组合，客户机是否有多个候选尚未证实。⑤群两次读数未知后标题不符，目标名称含末尾空格，未收集实际剪贴板文本。

- 缓存只记成功匹配过的位置。命中且匹配仍直接使用。缓存不符或失效则废弃，独立重查一次。新读数匹配才更新缓存，明确冲突仍拒发。无法获得可靠读数时按原有 ID 不可用路径处理。保留 PID、账号、窗口唯一性和输入前后检查。
- 已绑定的群文本和群内提及按目标 ID 定位。只有 ID 不可用且本地群与联系人跨类型消歧通过，才允许在比较实际与预期群名时忽略两端的普通空格（U+0020）及全角空格（U+3000）。唯一性与窗口核对使用一致的空格规则，不折叠内部空格，不扩大旧名称入口、联系人或正文的匹配范围。重试仍需确认目标、焦点、正文与回执。
- 本次仅调整插件内部实现。遵循 [P69](wecom-cli-design.md#p69-稳定会话按-id-发送) 的错目标与同名保护，Runtime、服务端和外部工具契约不变。

## P72 区分独立聊天与辅助窗口

[真机对照](../../research/wecom-current-session-detection-research.md#14-2026-12-21-会话-id-与聊天窗口的对应关系)表明只激活独立窗口无法切换进程探针读数。读取前及匹配后在同进程中确认主窗口句柄唯一，按 `WeWorkWindow` 和 `WwStandaloneConversationWnd` 识别实际聊天窗口。最小化的独立聊天仍有歧义。忽略隐藏窗口及其他辅助窗口，不按输入法品牌、尺寸或标题维护排除清单。

搜索导航和输入焦点仍由各自检查负责。存在独立聊天时沿用原有无法确认 ID 的处理，ID 明确冲突仍停止。无需更改 Runtime 或服务端协议。

## P71 按实际读取结果核对会话 ID

客户设备最近两次检测为 5.0.13.8023。原先只为 5.0.13.8035 准备窗口会话 ID 核对参数，其他版本即使具备相同能力也会直接走标题复制。去掉这一固定版本条件，文本、群提及、图片、文件和重新标定共享同一规则。保留现有本地库准入、进程与窗口身份、账号和实际数据结构核对。没有扩充已实测版本列表。

当前窗口 ID 匹配时沿用原有发送及回读流程，ID 不符立即停止。没有可用的读取环境、窗口不唯一或结构不兼容时，继续使用各入口原有的安全兜底。稳定会话文本和群提及遵循 P69，同名歧义时不得凭标题发送。缓存命中的配置检查不增加探测。不改变对外工具、Runtime 或服务端契约。见[P71 计划](../../plans/plan-wecom-proxy-event-driven.md#p71-按实际读取结果核对会话-id)。

## P63 任务配置标定复用

后台创建代理任务仍执行 doctor 和 wecom_config_calibrate。后者沿用当前进程和登录账号核定，在桌面互斥内先按既有布局、窗口尺寸、DPI 和坐标规则检查双点缓存。命中时直接返回双点和当前几何信息，无需切换本人会话、截图、调用模型或复制标题。缓存只表示布局，与用户身份分开。手动 CLI calibrate 仍可主动重新定位。

配置入口需要重新标定时，按原流程打开本人会话，在截图前优先核对当前会话 ID，窗口和进程必须对应。本人目标由当前账号唯一确定。ID 明确不符则停止，无法确认时沿用原标题核对。新坐标通过几何校验后，ID 确认路径还要核实输入区能取得焦点及当前会话未变，再保存，不清稿也不输入。实时 ID 不证明标题的点击位置，后续退回标题核对时仍须校验实际复制内容。既有发送核对、出站对账和服务端契约不变。见[计划](../../plans/plan-wecom-proxy-event-driven.md#p63-任务配置标定复用)。

## 2026-12-17 发送前优先核对实时 ID

本节取代原实验中有关发送核对的限制。只启用插件内部 ID 核对，名称探测和独立实验命令继续归档。无新增工具、Runtime 协议、计费或服务端变更。

发送准备已有当前账号、主进程和唯一目标。普通文本、群提及、图片与文件在已有核对位置先比对完整会话 ID。快速复用、重新聚焦和正文重试均要重新取证。读取失败保留原有标题核对，明确不符直接拒绝写入，不能以相同标题放行。保留本人标定、只持名称的独立选会话入口、目标会话清稿、提及和正文核验、单次发送和回执对账。

复用归档驱动的只读语句校验和绑定读取，省去名称解析。缓存仅存定位提示，绑定进程生命周期和账号范围，每次核对语句仍有效并读取最新绑定值。失效时清除旧提示并在本次重新定位一次。定位失败或版本不适配可回退。独立窗口等使最近打开会话无法代表当前窗口时不能仅凭 ID 放行。日志只记路径、耗时及结果。实测依据见[调研 §11](../../research/wecom-current-session-detection-research.md#11-2026-12-17-会话-id-定位缓存实测)。

图片和文件核对通过后同样复用文本路径的[目标会话清稿](wecom-cli-design.md#剪贴板变化与输入恢复)。首次发送前清除已有草稿并复核空白。无法核对目标、焦点或清稿结果时停止，不粘贴。首次 ID 核对后如需重新确认，若只能复制标题，按原联系人、群聊和微信标识规则判断。前后均通过复制核对时保持标题一致。

## 原实验记录

> 定位：以只读进程内存识别企业微信当前打开会话的 ID 与名称，作为"双击标题 + 剪贴板"的备选通道。
> 状态：**原独立实验已归档**。驱动、命令包装、测试和入口补丁保存在[独立实验目录](../../../clients/experiments/wecom-current-session-probe/README.md)，正式企微 CLI 和插件包没有实验入口及文件。下文的命令、内部结构和测试是原实验记录。发送内部核对见[开发计划](../../plans/plan-wecom-current-session-probe.md)。
> 调研依据：[企微当前会话识别可行性调研](../../research/wecom-current-session-detection-research.md)（结论、排除路线与验证记录）。
> 修订记录：2026-12-03 首版真机实测失败（按 SQL 文本指针的 ±0x80 窗口找绑定值，会取到无关语句的绑定值，且把绑定值误当成消息级 ID）。当日改为按 SQLite `Vdbe` 结构签名定位，`conversation_id` 更正为模型层 ID，名称改为精确匹配。差异原因见 §3.4；开发回炉时由开发方指出"只走到链表头不能证明语句存活"，存活校验据此补上逐级回指核对。

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| P1 | 独立 Python 驱动 `drivers/py/wecom_current_session.py`（只读内存定位当前会话 ID 与名称）+ 合成内存单测 | ✅ 完成（2026-12-03，隔离实验） | 21 项单测通过；首版按 ±0x80 窗口定位真机失败，改为 `Vdbe` 签名后通过 |
| P2 | 插件内部 CLI 命令 `current-session`（不注册）+ 单测 | ✅ 完成（2026-12-03，隔离实验） | 7 项单测通过；`help` / `version --json` 不暴露，tools=17、`schema_digest` 不变 |
| 验证 | 独立测试 + CodeReview + 真机只读实测 | ✅ 完成（2026-12-03） | 独立测试：TS 523/523、Python 283（1 skip 为既有用例）、注册面 diff 为空、无缺陷；主控者 CR 无缺陷。真机 9 轮与取证脚本一致（群聊 8 轮、本人会话 1 轮，约 2.2 秒），捕捉到 2 次会话切换。遗留：与他人的单聊、企微重启后、备注名一致性见 §11 |

## 1. 目标与非目标

**目标**

- 给定企微主进程 PID，被动得出当前打开会话的 **ID**（模型层形态，与本地库 `conversation_table.id` 同形）与**名称**，全程只读：不点击、不切换焦点、不占用剪贴板、不注入、不写目标进程。
- 定位不到时明确返回"未知"及失败阶段，不猜测、不静默兜底。
- 归档保留原手动命令实现。未来恢复入口须另行评审及验证，现有功能沿用当前调用链。

**非目标**

- 本阶段不替换、不接入 `chat-select` / `send` / `calibrate` 等流程的标题核对。
- 不自动解析 PID（由调用方提供，例如取自 `probe --json` 的主窗口 PID）。
- 不适配 64 位企微客户端；不做版本矩阵与自动分派。

## 2. 注册边界

下表记录原实验副本的接线方式。归档版本保留第一行的补丁，五处正式入口均以主分支现有实现为准。

| 注册面 | 本次处理 |
|---|---|
| `src/cli/index.ts` 的 `switch` | 原实验副本增加的 `current-session` 分支，现仅作为 `cli-index.patch` 保存 |
| `src/cli/index.ts` 的 `USAGE` 帮助文本 | 不写入 |
| `src/operations/registry.ts`（`OPERATIONS`） | 不动 |
| `src/mcp/toolDefs.ts`（`TOOL_DEFS`）、`src/mcp/manifest.ts`（`DECLARED_TOOLS`、`schema_digest`） | 不动，`version --json` 输出零变化 |
| `provider-manifest.json`、`scripts/copy-matrix.mjs`、`README.md`、`tests/manifest.test.ts` | 不动 |

当前正式 CLI、MCP 和 Runtime 均没有该实验的调用入口。原实验包装方式的先例是`src/cli/commands/calibrate.ts` 的内联命令（构造局部 operation 交给 `runCliOperation`，不进任何注册表）。

## 3. 原理

以下事实均来自调研与只读取证（证据见调研报告 §4），针对企业微信 5.0.13.8035（32 位）。

### 3.1 会话 ID 的形态

内存里 `wework::model::Conversation` 对象的 ID 只有两类真实形态（180 个对象、87 个不同 ID 的实测）：`R:<群会话ID>` 这类"前缀:数字"，以及单聊的 `S:<vid>_<vid>`。它与本地库 `conversation_table.id` 同形（同形为调研时的比对结论，按 ID 查本地库的端到端验证列入 §11 待办）。

消息表里另有带后缀的形态（如 `R:<群会话ID>_<vid>`），本命令不涉及，也不做任何前缀换算。

### 3.2 当前会话指示器

企微打开会话时执行草稿查询 `select content from draft_table_1 where conversation_id = ?;`。这条预处理语句被 SQLite 缓存，`sqlite3_reset()` 不清除绑定值，所以它一直保持着**最近一次打开的会话**的 ID。切换会话时该值同步改写（调研与开发期间十余次切换均一致）。

全进程实测（65 个数据库连接、1057 条语句）：魔数匹配的 `Vdbe` 里 `zSql` 等于这条草稿 SQL 的**恰好一条**。

绑定值必须**按 `Mem.n` 精确读取**：记录的类型位只有 `MEM_Str`（没有 `MEM_Term`），字符串不以 0 结尾，所在缓冲区会复用。按 C 字符串读到下一个 0 会越过真实长度，读出先前复用同一缓冲区的更长的消息级 ID——这是首版误判的直接原因。

绑定值跟随的是"最近打开"，因此独立聊天窗口、多开、企微刚启动尚未打开会话时，"当前会话"不唯一或不存在，需要调用方知晓。

### 3.3 名称来源

| 会话类型 | 来源 | 取法 |
|---|---|---|
| 群（`R:`）及其他前缀 | `Conversation` 对象 | ID 与当前会话 ID **精确相等**的对象，读其名称成员 |
| 单聊（`S:`） | `User` 对象 | `Conversation` 的名称成员为空；取 ID 中不等于本人 vid 的一侧，按 vid 查 `User` 对象的名称成员 |

本人 vid：优先取 `--self-vid`；未给定时取全部单聊模型 ID 中出现次数最多的操作数（并列则视为无法推断）。

名称取全部匹配对象中**非空名称的去重集合**：恰有一个才输出；多于一个不投票、不猜，返回 `id_only` + `name_conflict`，并把候选名称带出。依据是一次真机实测：同一群的 5 个对象里，打开着的会话所持有的那个对象名称是 `a`，其余 4 个是正常群名（成因未定，离开该会话后该对象即释放）；哪个名称与页眉标题一致没有验证过。

### 3.4 与首版的差异

| 项 | 首版（失败） | 本版 |
|---|---|---|
| 找语句 | 搜 SQL 文本 → 搜指向文本的指针（两遍扫描） | 搜 `Vdbe` 魔数（一遍扫描），再读 `zSql` 核对是否草稿语句 |
| 取绑定值 | 指针前后 ±0x80 窗口里逐个 DWORD 试探，按 C 字符串读 | 固定偏移 `aVar` → `Mem`，按 `n` 精确读 |
| 排除无关项 | 靠 ID 形状正则 | `Vdbe` 结构签名：魔数、`db` 指针、语句链表头 `db+4`、`Mem.db == Vdbe.db` |
| `conversation_id` | 消息级 ID（读越界产物） | 模型层 ID |
| 群名称匹配 | 模型 ID 是消息级 ID 的前缀 | 精确相等 |

## 4. 组成

| 文件 | 职责 |
|---|---|
| `drivers/py/wecom_current_session.py`（新增） | 独立驱动：打开进程、流式扫描、结构解析、输出 `LOCALDB_JSON:` 协议。自成一体，不改动 `wecom_localdb.py` |
| `src/cli/commands/currentSession.ts`（新增） | 内联命令：参数校验、平台检查、经 `runLocaldbPy` 调驱动、把结果映射为 `OperationResult` |
| `src/cli/index.ts`（修改一处） | `switch` 增加隐藏 case |

沿用既有机制，不新增调用方式：

- 解释器解析与子进程拉起复用 `runLocaldbPy(args, opts, { driverPath })`（`src/platform/localdb/driver.ts` 已支持驱动路径覆盖）。
- 驱动输出协议对齐 `wecom_localdb.py`：stdout 末行 `LOCALDB_JSON: {…}`，`ensure_ascii=True` 单行 JSON，任何失败也输出协议行且退出码为 0。
- 原实验如放在企微 CLI 的 `drivers/`，会因正式打包递归复制而随包交付。归档将所有实验资产放在独立目录，正式编译与打包不消费归档。

## 5. 原实验调用与参数

本节记录原隔离实验接口。正式插件没有这个入口。

```
aid-wecom current-session --pid <企微主进程PID> [--self-vid <本人vid>] [--json]
```

- `--pid`：必填，正整数。企微有多个 `WXWork.exe` 进程，必须是主窗口所属进程（`probe --json` 的主窗口 PID）。
- `--self-vid`：可选。单聊名称解析需要本人 vid；省略时按 §3.3 推断。
- 权限效果：`readonly`，不持互斥锁。

## 6. 输出契约

成功（`success: true`，`code: "OK"`，`effect: "none"`）时 `data` 字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | `"found"` \| `"id_only"` | `id_only` 表示 ID 已定位但名称未解析 |
| `conversation_id` | string | 当前会话 ID（模型层形态） |
| `kind` | `"group"` \| `"single"` \| `"other"` | 由前缀判定 |
| `name` | string \| null | 会话名称；仅唯一时非空 |
| `name_source` | `"conversation"` \| `"user"` \| null | 名称来自哪类模型对象 |
| `name_reason` | null \| string | 仅 `id_only` 时非空：`model_not_loaded` / `name_conflict` / `self_vid_unknown` / `no_user_name` |
| `name_candidates` | string[] \| null | 仅 `name_conflict` 时非空：匹配对象上出现过的不同名称（升序） |
| `peer_vid` | string \| null | 单聊对端 vid |
| `self_vid` | string \| null | 实际采用的本人 vid |
| `evidence` | object | 计数与开销：`vdbe_candidates`、`vdbes`、`draft_statements`、`conversation_objects`、`user_objects`、`bytes_scanned`、`elapsed_ms` |

失败（`success: false`，`effect: "none"`）时 `data` 带 `stage` 与 `evidence`：

| 触发条件 | `code` | `stage` |
|---|---|---|
| 非 Windows | `WINDOWS_REQUIRED` | — |
| `--pid` 缺失或非法 | `INVALID_ARGUMENT` | — |
| 进程不存在，或目标主模块不是 `WXWork.exe` | `WECOM_NOT_FOUND` | `open` |
| 无权读取进程 | `CONTENT_UNAVAILABLE` | `open` |
| 目标不是 32 位进程 | `VERSION_UNSUPPORTED` | `bitness` |
| 进程镜像内找不到模型类名或虚表 | `VERSION_UNSUPPORTED` | `rtti` |
| 找不到任何结构有效的 `Vdbe`（魔数或偏移已变） | `VERSION_UNSUPPORTED` | `vdbe` |
| 没有草稿语句（尚未打开会话）、绑定值不是会话 ID、或多条草稿语句绑定不同 ID | `CONTENT_UNAVAILABLE` | `draft_binding` |
| 驱动桥失败（无解释器、超时、无协议行） | `LOCALDB_UNAVAILABLE` | — |

`VERSION_UNSUPPORTED` 表示"结构不符，需按新版企微重新核对常量"；`CONTENT_UNAVAILABLE` 表示"结构在但当前取不到"，消息中写明可能原因（刚启动未打开会话、独立聊天窗口、多开）。两者都用现有错误码，不新增。

## 7. 安全边界

- 只申请 `PROCESS_QUERY_INFORMATION | PROCESS_VM_READ`；不申请写、创建线程、改内存保护等任何权限，不调整调试特权。
- 只读取主模块为 `WXWork.exe` 的进程，拒绝其他目标。
- 不写目标进程、不注入、不附加调试器；不操作窗口、焦点、剪贴板。
- 内存数据只在驱动进程内流式处理，不落盘、不写日志；输出只含会话 ID 与名称这一业务载荷。
- 单测里的 ID、vid、名称一律用虚构值，不写入真实账号数据。

## 8. 定位步骤

不硬编码任何地址；`WXWork.exe` 之外的模块不参与解析。

1. **打开与校验**：打开进程 → `QueryFullProcessImageNameW` 校验主模块 → `IsWow64Process` 校验位数 → `EnumProcessModulesEx(LIST_MODULES_32BIT)` 取 `WXWork.exe` 的基址与大小。
2. **RTTI 求虚表**（只读镜像区）：按类名找 TypeDescriptor（类名地址 − 8）→ 找指向它的指针 → 回溯 CompleteObjectLocator → 校验 `vftable−4` 指回 COL 且 `COL+12` 指回 TD → 得到两类模型的主虚表。
3. **单遍流式扫描**（已提交且可读的区域，地址 < 4 GB，逐区域读取、不驻留；镜像区内的命中不计）：
   - 值等于两个虚表地址的 DWORD 位置 → 模型对象控制块；
   - 值等于 `Vdbe` 魔数且 4 字节对齐的 DWORD 位置 → `Vdbe` 候选，`V = 位置 − 20`。
4. **校验 `Vdbe` 候选**（随机读，每个候选先一次读入 `V` 起 192 字节）：
   - `db = u32(V)`、`aVar = u32(V+96)`、`zSql = u32(V+188)` 都是用户态指针，`zSql` 所指字符串可读 → 记为结构有效的 `Vdbe`；
   - `zSql` 字符串逐字节等于草稿 SQL（含结尾分号，后随 0）；
   - **存活**：从 `V` 沿 `pPrev = u32(V+4)` 向链表头走，每一步都要求上一条语句的 `pNext` 指回当前这条，走到头（`pPrev == 0`，步数有上限）后要求 `u32(db+4) == 头`。只走到头不够：语句销毁时先被摘链，它自己的 `pPrev` 仍指向旧邻居，沿旧指针照样能走到真头；摘链后旧邻居的 `pNext` 已改指别处，不再指回它。这一步用来排除已释放但内容未覆写的旧草稿语句，否则旧语句里残留的上一个会话 ID 会被当成本次结果；
   - 同时满足以上三点的记为草稿语句。
5. **读绑定值**：`aVar` 处是一条 40 字节的 `Mem`：类型位（`flags` 低 5 位）恰为 `MEM_Str`、`enc == 1`（UTF-8）、`0 < n <= 128`、`z` 为用户态指针、`u32(Mem+32) == db`；绑定值 = `z[:n]` 按 UTF-8 解码，并符合 `^[A-Z]:[0-9A-Za-z_]{4,96}$`。全部草稿语句的绑定值去重后必须恰有一个。
6. **解析名称**（随机读）：按 §3.3。

与 PoC 的差异：调研 PoC 把全部内存快照到本进程再多次扫描（约 1 GB、25–30 秒）；本实现逐区域流式、只扫一遍。

## 9. 测试设计

不依赖真实企微。

- **Python 单测**（`tests/py/test_wecom_current_session.py`，`unittest`）：驱动以"内存源"对象为注入点（`regions()` 与 `read(addr, size)`），真实实现封装 ctypes，测试提供合成内存。合成内存包含：一个进程镜像区（两类模型的 RTTI 名、COL、虚表）、一个连接对象（`+4` 存语句链表头）、`Vdbe`（魔数、`db`、`pPrev`/`pNext`、`aVar`、`zSql`）、`Mem` 与绑定字符串、`Conversation` 与 `User` 控制块。覆盖：群命中；绑定字符串无结尾 0 且后随更长垃圾串时仍按 `n` 精确读；单聊命中（显式与推断本人 vid）；本人会话；其他前缀；`id_only` 的四种原因；名称冲突带出候选（复现实测形态：多个副本同名、实时对象异名）；已从链表摘除的旧草稿语句被忽略；魔数不符 → `vdbe`；无草稿语句、绑定值不是会话 ID、两条草稿语句绑定不同 ID → `draft_binding`；RTTI 缺失；损坏的 `std::string` 被忽略；RTTI 名、虚表值、魔数各自跨分块边界（`chunk_size=96`）；参数错误。另以子进程方式验证协议行与退出码。
- **TS 单测**（`tests/current-session-command.test.ts`，`node:test`）：注入驱动的替身，覆盖成功、`id_only`（含 `name_candidates` 透传）、各类失败的错误码映射、驱动桥失败 → `LOCALDB_UNAVAILABLE`、缺 `--pid` → `INVALID_ARGUMENT`。端到端断言两点"不注册"约束：`help` 输出不含 `current-session`；不带参数调用返回退出码 2。
- **真机只读实测**（手动，记录在上表）：对在线企微运行命令，与调研 PoC v2（`Vdbe` 定位器）的输出比对。

## 10. 版本常量（5.0.13.8035）

| 常量 | 值 | 取证范围 |
|---|---|---|
| 草稿查询 SQL（含结尾分号） | `select content from draft_table_1 where conversation_id = ?;` | 进程内 `zSql` 与之相同的语句恰 1 条 |
| 会话模型 RTTI 类名 | `.?AV?$_Ref_count_obj2@VConversation@model@wework@@@std@@` | 实测 180 个对象 |
| 联系人模型 RTTI 类名 | `.?AV?$_Ref_count_obj2@VUser@model@wework@@@std@@` | — |
| `std::_Ref_count_obj2<T>` 控制块 | +0 vftable、+4 引用计数、+8 弱引用计数，对象自 +0xC 起 | — |
| `Conversation` | +0x10 `std::string` ID；+0x28 `std::string` 名称 | — |
| `User` | +0x10 int64 vid；+0x18 `std::string` 名称 | — |
| `std::string`（MSVC x86） | 24 字节：`union { char[16] \| char* }` @0、size @16、cap @20；cap == 15 时内容内联在对象起始处 | — |
| MSVC RTTI（x86） | `vftable−4` → COL；COL+0 签名为 0；COL+12 → TypeDescriptor；TD+8 为类名 | — |
| SQLite 版本 | 3.21.0（WCDB 封装，源码 ID `2017-10-24 18:55:49`） | — |
| `Vdbe` 运行态魔数 | `0x2df20da3`（上游四个魔数在本进程 0 命中） | 全进程 995 处 |
| `Vdbe` | `db`@0、`pPrev`@4、`pNext`@8、`magic`@20、`aVar`@96、`zSql`@188 | 1057 条语句 |
| `sqlite3` | `pVdbe`（语句链表头）@+4 | 65 个连接全部成立 |
| `Mem`（40 字节） | `flags`(u16)@8、`enc`(u8)@10、`n`@12、`z`@16、`zMalloc`@20、`szMalloc`@24、`db`@32 | 与上游 32 位布局逐字段一致 |
| `MEM_Str` | `flags` = `0x0002`，无 `MEM_Term`；`enc` = 1 为 UTF-8 | 实测绑定值 |
| 会话 ID 形状 | `^[A-Z]:[0-9A-Za-z_]{4,96}$`（实测只有数字与下划线，字符集留余量） | 87 个不同 ID |

企微升级后上述任一项变化，命令在对应阶段返回 `VERSION_UNSUPPORTED` 或 `CONTENT_UNAVAILABLE`，需要重新核对。

## 11. 已知限制与启用前待办

限制：

- 只适配 32 位 5.0.13.8035；结构强耦合，升级即可能失效（失效可显式识别）。
- 单聊标题可能显示**备注名**而非 `User.name`，未验证。
- 真机只覆盖了群聊与本人会话（`S:` 两个操作数相同）；与他人的单聊只有合成内存单测。
- 打开中的会话所持对象的名称可能与其他副本不一致（实测一次），此时只返回 ID 与候选名称。
- 独立聊天窗口、多开时"当前会话"不唯一。
- 本地库按名称反查 ID 时的同名歧义，本命令不受影响（ID 直接来自内存）。

启用前待办：

1. 与他人的单聊真机验证；备注名与标题一致性验证；名称冲突时与页眉标题对照。
2. 用本命令输出的 ID 直接查本地库 `conversation_table`，确认可直接按 ID 取名称。
3. 企微重启后复测（验证不依赖堆地址）；不同账号、多开与独立聊天窗口场景。
4. 与 `chat-select` / `send` 标题核对的接线方案（届时另立设计，含与标题复制法的交叉校验和回退顺序）。

## 12. 原开发态记录

下列命令仅记录原实验副本的调用方式，给将来恢复入口后的隔离验证参考。

```
cd clients/wecom-cli && npm run build:main
node dist/src/cli/index.js current-session --pid <PID> --json
# worktree 等无仓库根 venv 的环境需指定解释器：
#   AID_WECOM_LOCALDB_PYTHON=<venv>\Scripts\python.exe
```

调研 PoC：`clients/wecom-cli/experiments/current-session-memory/`（不写入仓库）。
