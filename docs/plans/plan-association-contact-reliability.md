# 协会信息采集客户端：联系电话座机降级与微信输入可靠性计划

> 关联设计：[协会信息收集客户端设计](../tools/association-client-design.md) · [协会官网优先资料补全设计](../tools/association-profile-enrichment-design.md) · [桌面客户端输入操作实现规范](../guides/development/desktop-client-operation-reliability.md)
> 工作分支：`dev/association-contact-reliability`（独立 worktree，基于 master `a8be4d6d6`）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 联系电话：手机优先、无手机用座机（Python 全链路 + 微信 Judge + 测试） | ✅ 完成（2026-12-04） | Python 关联 16 个测试文件 330 passed；PowerShell 5.1 离线 `test-static` 248 断言及 uia-result-targets、window-session 通过；独立测试与 CR 完成（1 条 P1、3 条 P2 已修）；真机微信验收与出包未做，遗留见下 |
| Phase 2 | 微信搜一搜输入操作可靠性（SendInput 原子组合键、复制证据链、焦点确认、去除裸 Alt+Tab） | 🔧 进行中 | 2026-12-05 两轮真机只读探测定稿设计；2a 适配层（1b48676c5）与 2b 打开/提交状态机、诊断、压测脚本（7a0ad6402）已提交，独立测试：PowerShell 三套、Python 222 例，CR 共修 2 条 P1 挂死、6 条 P2；真机压测第 1 轮在第 1 次搜索即失败（面板自成前台、枚举 1.3s/次），已修复待复测；50/50 与默认触发方式定稿未做 |
| Phase 3 | 真机微信只查验收、重打 `association-cli.exe` 与安装包 | 📋 待开发 | 需用户另行授权，不在本轮 |

## 背景与目标

协会信息采集客户端（`clients/association-client` + `clients/association-client-cli`，复用 `src/services/association_*`）有两个问题：

1. **微信搜一搜 RPA 经常因失去焦点失败**。对照[输入操作实现规范](../guides/development/desktop-client-operation-reliability.md)，现有脚本仍是 `keybd_event` + 固定延时发非原子快捷键，打开搜一搜是盲 `Ctrl+F → Down → Enter` + 固定等待，复制只靠 `Clear + Sleep 200ms`，没有剪贴板序号与归属证据，鼠标回退点击没有落点命中校验，Python 侧还向未知前台发裸 `Alt+Tab`。
2. **联系方式全链路只认 11 位手机号**。官网提取、文心秘书长检索、微信搜一搜的预筛 / LLM Judge / 证据终验、批量编排，每一层都用 `1[3-9]\d{9}` 把座机丢掉。

## 已确认口径

| 事项 | 结论 |
|------|------|
| 座机范围 | 仅带中国大陆区号的固话（如 `010-12345678`，可带分机）；排除传真、400/800 热线、无区号 7~8 位号码 |
| 输出 | 单列：有手机填手机，无手机填座机；内部字段名不变，Excel 表头改为「联系电话」 |
| 座机归属 | 必须明确关联目标领导本人、其所在部门（秘书处/会员部/办公室）或包含该领导的联系人组；不把无归属的协会总机填给领导 |
| 交付范围 | 代码改造 + 自动化测试；真机验收与重新打包另行触发 |

## Phase 1：联系电话（手机优先，无手机用座机）

- **统一号码工具**（Python 放在 `association_profile_extractor.py`，PowerShell 对等实现放在 `wechat-souyisou-lib.ps1`）：手机、座机识别与标准化（座机统一为 `区号-主机号[转分机]`）、候选提取、脱敏（座机保留区号与后 4 位）。两端的座机正则保持同一写法。
- **官网提取**：提示词改为优先手机号、无手机号取归属明确的带区号座机；格式校验放行座机并标准化。
- **文心秘书长电话**：候选同时圈手机与座机，LLM 判别有手机返回手机、无手机返回座机。
- **微信搜一搜**：Judge 提示词升级（JSON 协议不变）；`Test-JudgeResult` 与确定性 Judge 同时支持座机；**不因座机早停**——列表命中手机立即结束，命中座机只记为备选并继续进详情找手机，全部搜完仍无手机才以座机作为结果。
- **批量编排**：只有已有手机号才跳过第 4 步；采到座机时继续找手机，最终无手机按 官网 > 微信 > 文心 回填座机，回填时不记 `not_found` 错误。
- **脚本单源**：开发态与打包态都使用 `clients/association-client-cli/scripts/`，`clients/wechat-souyisou-rpa/scripts/` 保持字节一致的副本并由静态测试校验，消除两份 `wechat-souyisou.ps1` 的漂移（打包版此前缺失 `not_found` 区分，导致空结果被重复搜索）。

**遗留（不阻断，随 Phase 2 处理）**：

- 微信会话级致命错误中止整批时，本轮暂存的文心/微信座机备选不回填（官网座机已在行内，不受影响）。
- 无 LLM 时的确定性 Judge 兜底不识别全角括号排版的座机；生产走 `-UseProjectLlm`，不受影响。
- 座机脱敏展示两端不同：Python 为 `010-****5678`，PowerShell 为 `010-********`，均已脱敏。

## Phase 2：微信搜一搜输入操作可靠性

**验收口径（2026-12-04 用户明确）**：稳定指连续 50 次搜索每次都核实关键词正确、连续 50 次不同内容复制每次都核实复制成功；达不到就必须复现导致失败的原因并解决。覆盖失焦以外的全部不可靠因素（延迟消费、部分投递、剪贴板被接管或首读为空、控件未就绪等），信号缺失时不得退回盲按键或固定等待。

### 真机探测结论（2026-12-05，微信 4.2.1.10，双屏 200% 缩放，只读探测）

探测脚本不在仓库内（本机临时目录），只做打开、搜索、复制，结束即关闭窗口并还原剪贴板。

1. **搜索面板**：`Ctrl+F` 后弹出独立顶层窗口，类 `Qt51514QWindowToolSaveBits`，属微信主进程，出现耗时 37–181ms。16 次首按里 15 次弹出，1 次未弹出（搜一搜窗口刚关闭后的那一次）。Esc 收起面板 10/10，耗时 25–41ms。
2. **面板可由 UIA 操作**：列表 `search_list` 首项「搜索网络结果」(`ListItem` / `mmui::XTableCell`) 支持 `Invoke` + `SelectionItem`；按 Down 后该项 `HasKeyboardFocus=true`。面板出现后约 40ms 内发的 Down 会被丢弃，随后的 Enter 落在空搜索框上，搜一搜不打开。
3. **前台竞态**：触发后搜一搜窗口 55–200ms 出现（`WeChatAppEx.exe`，`Chrome_WidgetWin_0`，720×1554）。前台先到插件，约 75ms 后可能漂走：4 次里 1 次停在微信主窗，其余经前一个应用或主窗后回到插件。用现有激活函数激活插件窗口后前台稳定。
4. **搜索框**：autoId `weixin-search-input`，支持 `ValuePattern`，打开后即有键盘焦点；TAB 移走后 UIA `SetFocus()` 能拉回（Win32 焦点进入 `Chrome_RenderWidgetHostHWND`）。`SetValue` 后约 130ms 读回一致。落地页有带 `Invoke` 的「搜索」按钮；提交后约 1.1–1.4s 结果就绪，搜索框仍显示关键词但失去焦点。
5. **复制**：`Ctrl+C` 后 17–53ms 剪贴板序号推进，所有者 `WeChatAppEx.exe`，正文立即可读；12 次里 1 次在读取期间序号再次推进。CF_HTML 约 27 万字符。
6. 向焦点子窗口 PostMessage 回车也能触发搜索（插件在前台时验证）。
7. WM_CLOSE 后约 580ms 插件窗口隐藏，前台回到主窗。
8. **真机压测第 1 轮补充分布**（同日）：面板弹出后，前台会从主窗口切到面板自身（失败现场前台为 `Weixin.exe` 的 `Qt51514QWindowToolSaveBits`；只读探测时按 `Ctrl+F` 后立即查看，前台仍在主窗口，所以没观察到）。另外窗口枚举若逐窗口取进程路径约 11ms/窗口（本机 58 个可见窗口 640ms），一次面板识别要跑两遍约 1.3s，面板 40–180ms 出现却到 1764ms 才识别到。

现有脚本的三个失败来源由此确认：插件窗口开着但前台停在主窗时被判为「窗口不可信」；`Ctrl+F` 偶发不生效时 Down/Enter 落到聊天列表；面板刚出现就发 Down 被丢弃。

### 实施

按规范「六类操作的代码要求」改造，参考企微已验证实现（`clients/wecom-cli/drivers/ps1/_send-points.ps1`、`message-send.ps1`）。

- **适配层**：组合键一次 `SendInput` 成组投递，部分投递只释放已按下的键；复制统一走「清空后记基线 → `Ctrl+A`/`Ctrl+C` → 等序号推进 → 校验所有者 → 同序号暂时空读继续读」，序号中途推进重选重复制一次，外部进程接管即退出，失焦时激活一次插件窗口；鼠标回退点击与滚轮先核对光标回读和落点窗口归属；详情点击后轮询截图变化，加载等待分段核对前台；剪贴板恢复有限重试；Python 侧删除裸 `Alt+Tab`。
- **打开搜一搜**：`Ctrl+F` 后以主进程新顶层窗口出现为面板就绪信号（窗口枚举识别，不依赖前台；进程信息按 pid 缓存，热态一次识别 ≤10ms），1.5s 内未出现重发一次，仍无则本次失败；面板阶段（`Ctrl+F`、`Down`、`Enter`、`Esc`）的按键守卫按「前台属于微信主进程」判定，主窗口与面板自身都接受。等 UIA 出现「搜索网络结果」项后按 `-OpenTrigger`（`auto|invoke|keys|legacy`，真机对比两种触发方式用）触发：默认先用 `Invoke`，1.2s 内未出现新的可信插件窗口转入按键路径——确认该项持有键盘焦点（未聚焦才发 `Down`，等满 600ms 仍未聚焦重发一次），聚焦后发原子 Enter，3s 内仍未出现新插件窗口则本次失败。新插件窗口按窗口枚举识别，随后显式激活并确认前台。失败时 Esc 收起面板再整体重试一次。UIA 读不到面板列表时保留原「Down、Enter」时序作为最后手段，同样以插件窗口出现为完成条件。
- **输入与提交**：轮询等搜索框渲染；`SetValue` 并逐字读回；提交前确认插件在前台（失焦时激活一次）且搜索框持有键盘焦点（否则 `SetFocus`，仍不行则带命中校验点击）；发原子 Enter 后核实提交（搜索框失去键盘焦点或落地页「搜索」按钮消失），1.5s 仍未提交且按钮仍在时用「搜索」按钮 `Invoke` 再试一次，仍不成立才失败；可整体重开的失败先关插件窗口、Esc 收面板再重开一次。
- **诊断**：成功输出与 failure artifact 携带打开、输入提交、复制三组诊断（只含计数、布尔、枚举、毫秒，不含查询文本），供真机压测定位根因。
- **稳定性压测**：新增开发工具 `clients/wechat-souyisou-rpa/tests/stability-search.ps1`（不打包），每轮以独立进程走正式入口 `-Command search -Execute`，默认连续搜 50 个全国性行业协会名（+「秘书长」），逐条核对退出码、`ok`/`session_closed`/`captured`、解密后的列表正文包含该关键词、50 条正文互不相同，汇总每轮触发路径、`Ctrl+F` 次数、提交方式与耗时。任一失败即取失败工件定位根因并修复，直至 50/50。

## 预存问题处理

改动前基线：Python 相关测试 210 通过；PowerShell 离线测试 `test-static.ps1` 与 `test-uia-result-targets.ps1` 在 master 上各有一条自 2026-08 起过时的断言（脚本为排查问题新增诊断输出后测试未同步），导致静态测试在第一条失败处中止、后续 204 条断言无法生效。本轮一并处理：脚本删除诊断日志里冗余的 `query='…'` 片段（同一行已有 person/assoc），过时断言改为「除用于定位活元素的 name 外不携带结果文本，且明文日志不出现 point name」。

## 验证

- Python：`tests/unit/services/test_association_*`、`tests/unit/clients/test_association_cli_*`、`clients/wechat-souyisou-rpa/tests/test_llm_judge.py`，容器内执行（[开发环境手册](../guides/development/local-dev-environments.md#3-在容器内自测)）。
- PowerShell：`clients/wechat-souyisou-rpa/tests/test-static.ps1`、`test-uia-result-targets.ps1`、`test-window-session.ps1`（Windows PowerShell 5.1 离线）。
- 流程：开发自测 → 独立测试 → 独立只读 Code Review，按 Phase 提交。
- 不在本轮：真机微信只查验收（正常 / 可恢复 / 错焦点三组）、重新打包。
