# 企微当前会话识别（不依赖截图 OCR / 视觉大模型）可行性调研

> 调研日期：2026-12-03。｜状态：结论已在本机验证（单一版本：企业微信 5.0.13.8035，32 位客户端）。
> 关联：`clients/wecom-cli`（当前以"双击标题 + 剪贴板"回读当前会话标题）。
> **集成设计：[wecom-cli 当前会话只读内存探测设计](../design/wecom/wecom-current-session-memory-probe-design.md)**（实验源码归档，暂不启用）。
> 目标：评估能否不靠截图 OCR 或视觉大模型，识别出企业微信当前打开会话的名称与 ID。

## 1. 结论摘要

- **可行，且不需要 OCR / 视觉大模型**：只读读取 `WXWork.exe` 进程内存（仅 `PROCESS_QUERY_INFORMATION | PROCESS_VM_READ`），即可被动得到当前会话的 **ID**（模型层形态，与本地库 `conversation_table.id` 同形）与**名称**，不操作界面、不占用剪贴板。
- **只有只读内存这一条路可行**：操作系统层（无障碍树、窗口标题）、配置与本地库、企微自带的命令通道，都拿不到"当前打开的会话"。
- **版本强耦合**：定位依赖 5.0.13.8035 的类名、成员偏移、一条 SQL 文本和 SQLite `Vdbe` / `Mem` 结构布局，任何一项随版本变化即失效。定位不到时返回"未知"，不会给出错误答案。
- **更正（同日晚间）**：初次调研写的"消息级 ID"是读越界的产物，绑定值实际是模型层 ID；定位方式相应改为按 `Vdbe` 结构签名，详见 §4 末三行与设计文档 §3.4。
- **验证缺口**：单聊没有做过端到端运行（ID 与名称是分环节验证的）；单聊"备注名"是否等于标题未验证。

## 2. 现有做法与问题

现有链路：`drivers/ps1/_send-points.ps1` 的 `Get-WeComCopiedTitle` 点击页眉标题 → 等待临时 `EditWnd` → 发送 Ctrl+C → 轮询剪贴板序号并核对剪贴板归属进程 → 读取文本；会话 ID 再由本地库按标题反查。已知问题（见 `wecom-cli-design.md` 更新记录）：会覆盖用户剪贴板且不恢复、依赖焦点与几何标定、剪贴板争用与 `UI_CHANGED` 失败。

## 3. 排除的路线

| 路线 | 观察（事实） | 结论 |
|---|---|---|
| UIA / MSAA 无障碍树 | 主窗口 `WeWorkWindow` 是没有子窗口的自绘 HWND，对 `WM_GETOBJECT`（OBJID_CLIENT 与 UiaRootObjectId）均返回 0。DuiLib.dll 内有完整的 `IAccessible` 实现，但受 `AccessibilityFeatureGate` 与 `AtWhitelistMonitor` 门控（白名单读屏软件 nvda / jaws / narrator / zdsr / zoomtext；注入 DLL 与注册表 `Software\Microsoft\Narrator\NoRoam\RunningState` 均参与判定） | 关闭。伪造白名单可以绕过，但那是绕过厂商有意设置的门槛，本调研**未做**，需产品决策 |
| 页眉标题是否 DuiLib 控件 | 反汇编 DuiLib 导出访问器得到成员偏移后遍历控件树：主窗口 `WeWorkWindow` 内嵌的 `CPaintManagerUI`，其根控件只是输入框 `ChatRichEdit(send_rich_edit)`。会话列表、消息区、页眉标题都不在 DuiLib 树中；页眉标题以 FunView 富文本标记渲染（UTF-8，形如 `<c #2B8DFF>群名</c>`） | 即使无障碍门打开，标题也不在无障碍树里 |
| 窗口标题 / 子窗口 | 主窗口标题恒为"企业微信"，运行时无子窗口；仅双击标题时出现临时 `EditWnd`（即现有做法） | 无可用信息 |
| 配置文件 | 账号 `Config.cfg`、`Global\Config.cfg`、`Global\config.db`、`Index\data_index.db` 均无当前会话状态 | 无 |
| 加密 kv.db | 用项目既有 localdb 能力解密：存在键 `LastSelectConversaitonIdKey`，但运行约 1.7 小时并经历 3 次会话切换后值始终为空；两次切换前后仅 3 个上报类键变化 | 只在退出时保存，非实时 |
| 本地会话库 session.db | `conversation_table` 仅 86 行，不是全量会话 | 不能保证由 ID 反查到名称 |
| `WXWorkCommand.exe` | 导入表与字符串显示为单向命令 IPC（注册窗口消息 `Tencent.WeWork.ActivateApplication`、共享映射 `WeWorkMap`、`wxwork://` 深链） | 只有下发，没有查询 |
| weclaw-mcp（企微内置 agent 通道） | `127.0.0.1:9882/mcp`（JSON-RPC，protocolVersion 2025-03-26），未鉴权的连接被对端重置。静态证据显示企微自家 agent 经 `ClawSceneDetector::DetectCurrentScene` → `weclaw.ClawContextInfo / ConvContext` 获取当前场景 | 需内部鉴权，未尝试获取令牌 |

## 4. 内存路线的已验证事实

| 事实 | 证据 |
|---|---|
| 内置 SQLite 为 3.21.0（WCDB 封装） | 进程内源码 ID 字符串 `2017-10-24 18:55:49` |
| 缓存的预处理语句保持着最近一次绑定的会话 ID | 语句 `select content from draft_table_1 where conversation_id = ?;`（打开会话时加载草稿）是 SQLite `Vdbe`（`db`@0、`pPrev`@4、`pNext`@8、`magic`@20、`aVar`@96、`zSql`@188）；`zSql` 等于它的语句全进程恰 1 条（65 个连接、1057 条语句实测）；绑定值在十余次会话切换中同步改写。依据是 SQLite 语义：`sqlite3_reset()` 不清除绑定值 |
| 会话模型对象带 ID 与名称 | `std::_Ref_count_obj2<wework::model::Conversation>`：控制块 +0x10 为 ID（`std::string`）、+0x28 为名称。本机约 150 个实例、86 个不同 ID |
| 单聊会话模型的名称为空 | 全部 `S:` 模型对象的 +0x28 均为空，单聊标题在渲染时由联系人解析 |
| 联系人模型对象带 vid 与名称 | `std::_Ref_count_obj2<wework::model::User>`：控制块 +0x10 为 vid（int64）、+0x18 为名称。本机 36 个实例、22 个不同 vid、14 个有名称 |
| 绑定值是模型层 ID | 按 `Mem.n` 精确读取，值为 `R:<群会话ID>`、`S:<vid>_<vid>` 这类模型层形态，与 `Conversation` 对象的 ID 精确相等。早先按 C 字符串读到的 `R:<群会话ID>_<vid>` 是读越界：`Mem` 类型位只有 `MEM_Str`、没有 `MEM_Term`，字符串不以 0 结尾，其 1200 字节缓冲区被复用 |
| `Mem` 记录为 40 字节 | `flags`(u16)@8、`enc`@10、`n`@12、`z`@16、`zMalloc`@20、`szMalloc`@24、`db`@32，与上游 32 位布局逐字段一致；`db` 与所属 `Vdbe.db` 相等 |
| `sqlite3` 的语句链表头在 `+4` | 1057 条语句沿 `pPrev` 回溯到的链表头均等于 `u32(db+4)`，65 个连接无例外；`Vdbe` 运行态魔数为 `0x2df20da3`（上游四个魔数在本进程 0 命中） |
| 模型里的会话 ID 只有两类真实形态 | 180 个 `Conversation` 对象、87 个不同 ID：`前缀:数字` 与 `S:<vid>_<vid>` |
| 单聊 ID 的两个操作数按数值升序排列，其中一个是本人 vid | 形如 `S:<较小 vid>_<较大 vid>`，本人 vid 既可能在前也可能在后 |
| 同一会话的多个对象名称可能不一致 | 实测一次：同一群 5 个对象里，打开中的会话所持对象（引用计数 37）名称为 `a`，其余 4 个为正常群名；离开该会话后该对象释放。成因与页眉标题显示的是哪一个均未证实 |

推断（未逐条证实）：SQLite 内部其余字段的含义；"打开会话时加载草稿"这一触发时机（由语句语义与切换时的一致性推断，未动态跟踪）；模型层 ID 与本地库 `conversation_table.id` 除同形外是否逐值相等（未做按 ID 查库的端到端验证）。

## 5. 定位链概述

1. **ID**：在进程内存中查找 `Vdbe` 魔数 → 候选 `V = 命中地址 − 20` → 核对 `db`、`aVar`、`zSql` 指针 → `zSql` 等于草稿 SQL 且仍在语句链表中（沿 `pPrev` 走到链表头、逐级核对邻居回指、链表头等于 `u32(db+4)`）的语句 → `aVar` 处的 `Mem` 按 `n` 精确读绑定值。
2. **名称（群及其他前缀）**：由 MSVC RTTI（类型名 → TypeDescriptor → CompleteObjectLocator → vftable）定位全部 `Conversation` 实例，取 ID 与绑定值精确相等者，读 +0x28。
3. **名称（单聊）**：取 ID 中不等于本人 vid 的一侧，在 `User` 实例中按 vid 查 +0x18。

早先的做法是"查找 SQL 文本 → 查找指向它的指针 → 在指针前后 0x80 字节内试探绑定值"，产品化实测时会取到无关语句的绑定值，已废弃。全程不硬编码任何地址；与版本相关的只有类名、成员偏移、SQL 文本和 SQLite 结构偏移。细节见设计文档 §3、§8、§10。

## 6. 验证记录

| 环节 | 结果 |
|---|---|
| 当前 ID 跟随切换 | 绑定值在十余次切换中同步改写（群 → 本人会话 → 另一个群 → 第三个群等，多数切换由用户自行操作） |
| 无基线定位 | 不使用任何差分基线：全进程 995 处魔数命中里，`zSql` 为草稿 SQL 且通过结构校验的语句恰 1 条，多次运行一致 |
| 群名称 | 多个群的 ID 精确匹配正确；一次出现名称冲突（见 §4），此时只给 ID |
| 单聊名称 | 3 个 vid 经 `User` 模型解析正确；其中本人会话的解析结果与当时观察到的页眉标题一致 |

## 7. 限制与未验证项

- 只验证了 5.0.13.8035 的 32 位客户端；64 位或其他版本的结构不同。
- 单聊的端到端运行未做（当时主窗口被最小化，调研不再弹窗操作）。
- 单聊标题可能显示**备注名**而非 `User.name`，未验证。
- 独立聊天窗口、多开：草稿语句只反映"最近打开"的会话，多窗口时不唯一。
- 企微刚启动、尚未打开任何会话时没有绑定值。
- 性能：调研 PoC 全量快照约 1 GB，Python 约 25–30 秒；产品化需改为流式扫描。
- 读取其他进程内存是敏感操作：仅适用于本人机器上的企微进程、只读权限，不得用于他人设备。
- 企微升级后需复核版本常量（类名、成员偏移、SQL 文本、`Vdbe` / `Mem` 结构偏移与魔数，见设计文档 §10）。

## 8. 方法与工具

使用 `reverse-engineer-anything` skill：`inspect_desktop_application`（安装目录与进程清单）、`inspect_pe_imports` / `inspect_native_exports`（DuiLib、WXWorkCommand、wecom-agent 等）、`inspect_sqlite_database`（配置库）。本机未配置反编译器，成员偏移由 capstone 反汇编 DuiLib 导出访问器结合只读内存分析得出；数据结构由 RTTI 解析与多次会话切换的差分分析交叉确认。

调研 PoC 保存在 `clients/wecom-cli/experiments/current-session-memory/`（`memlib.py` 只读内存访问、`current_conv.py` 首版定位器（已废弃，按 C 字符串读绑定值）、`vdbe_locator.py` 现行定位器）。

未覆盖：`WXWork.exe` 本体的导入表（286 MB，超出 REA 默认读取上限，未放宽重试）。

## 9. 证据

REA 证据 ID（仅为前缀；完整 ID 见当次 REA 会话的 `get_evidence_bundle`，会话结束后不可复现，只作溯源线索）：

| 对象 | Evidence ID |
|---|---|
| 安装目录清单 | `ev_c885af63…`（摘要 `ev_70b88b2e…`） |
| DuiLib.dll 导入 / 导出（4368 项） | `ev_263976df…` / `ev_3bd8560a…` |
| client_extension.dll（唯一导出 `CreateBuglyAgent`） | `ev_c9161dd7…` |
| WXWorkCommand.exe 导入 | `ev_79131b6d…` |
| wecom-agent.exe 导入 | `ev_2a7d14ec…` |
| UxEnhance.dll 导出 / native.dll 导出 | `ev_3a59b002…` / `ev_a76eac9c…` |
