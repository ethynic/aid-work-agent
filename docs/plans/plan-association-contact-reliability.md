# 协会信息采集客户端：联系电话座机降级与微信输入可靠性计划

> 关联设计：[协会信息收集客户端设计](../tools/association-client-design.md) · [协会官网优先资料补全设计](../tools/association-profile-enrichment-design.md) · [桌面客户端输入操作实现规范](../guides/development/desktop-client-operation-reliability.md)
> 工作分支：`dev/association-contact-reliability`（独立 worktree，基于 master `a8be4d6d6`；Phase 4 开始前已快进到 master `dadebcca1`；Phase 5 开始前已合入 master `8987666fc`，仅文档）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 7 | 官网步骤打不开：禁用浏览器「HTTPS 优先」、专用调试端口、浏览器探测与明确报错、首页二次跳转与换域名容错 | ✅ 完成（2026-12-21） | 独立测试 358 passed；CR 共 9 处已修（3 条 P1：采纳的域名未用于资料抽取；`wenxin_collect.py` 仓库根路径算错；Chrome 158 的 HTTPS 优先拦截 http 官网）。真机：前 5 家 4/5（石化网站故障），此前失败的 11 家 11/11 不再被拦，Edge 启动路径可用。安装包 `AssociationClient-1.2.2-win-x64.exe`（SHA256 `1294f17e…e464`）。遗留见文末；未合并 master |
| Phase 8a | 服务端 `POST /api/client/v1/web-search`：DeepSeek Search，每次固定 0.2 积分 | 🔧 进行中 | 开发中 |
| Phase 8b | 第 1 步改用联网搜索，移除文心网页采集与第 4 步文心电话路径（秘书长电话直接走微信） | 📋 待开发 | |
| Phase 8c | 第 2 步官网采集由广度遍历改为目标导向（LLM 选页 + 定向搜索一次） | 📋 待开发 | |
| Phase 8d | 打包 1.3.0、文档、提交推送 | 📋 待开发 | |
| Phase 4 | 全量真机运行暴露的阻断缺陷：文心取到追问块、停止后搜一搜残留窗口致搜索必败且被吞、详情分区标题误判、列表座机命中在收尾工件丢失 | ✅ 完成（2026-12-16） | 提交 38c45b61c（前三处）、24137b954（第四处）。独立测试：Python 263 passed、回归 85 passed 与 `test_llm_judge` 18 passed，PowerShell 离线三套通过（`test-static` 400→408 断言，新断言在改动前失败）；CR 无 P0/P1。真机全量 50 家（最终 exe，SHA256 `bbb734c0…`）：complete 3、partial 47；150 个角色中姓名找到 107，电话 61（手机 38、座机 23）；`RECOVERY_FAILED`、`SOUYISOU_WINDOW_UNTRUSTED`、`WECHAT_ARTIFACT_READ_FAILED` 均为 0；每家 58~416s。中途键鼠被碰一次致 `FOREGROUND_LOST` 中止，续跑完成。遗留见 Phase 4 节 |
| Phase 5 | 批次中止后未处理协会丢失、提示误报；诊断日志联系电话打码 | ✅ 完成（2026-12-17） | 提交 346918471。独立测试：相关 13 个测试文件 240 passed、受影响 5 个文件 120 passed，新断言在改动前失败；PowerShell 离线三套通过（`test-static` 411 断言）；CR 无 P0/P1（1 条 P2 已修：`association-enrichment-cli` 汇总改按状态计数）。真机（重建 exe，SHA256 `7c90a0bc…`，包内 6 个脚本与仓库逐字节一致）：3 家批次在「检索手机号」会话被点微信主窗口后退出码 3，提示列出剩余 2 家，`stopped` 事件带未处理名单，结果表 3 行（1 partial、2 aborted），无残留窗口；20 家回归退出码 0、微信 RPA 0 失败；诊断日志中电话已打码 |
| Phase 6 | 重打 `association-cli.exe` 所在安装包、合并 master | ✅ 完成（2026-12-21） | 随 `b49b6e5a5` 合并 master（`e5e294a74`）。`build.spec` 排除 `fitz`/`pymupdf`（扫描包内 4517 个模块：无顶层引用，仅网页搜索模块在函数内懒加载，协会采集走不到）；CLI 161,124,589 字节（SHA256 `4acd75eb798e2f1bc9c9b48e2fed6f93cbbd48ff917558977c10e34055f25c61`，包内 6 个脚本与仓库逐字节一致，`--help`、`llm-judge`、`collect` 冒烟通过；未用该 exe 重跑采集）。安装包 `AssociationClient-1.2.1-win-x64.exe` 258,948,767 字节（SHA256 `e199b5d07195efb9fba4cbd3928188907decb61aa698737dc392b8019825c438`，2026-12-17 10:45 打包），解包核对包内 CLI 与 `app.asar` 的 CRC、大小同构建产物一致，应用文件版本 1.2.1；未实际安装并启动 GUI。 |
| Phase 1 | 联系电话：手机优先、无手机用座机（Python 全链路 + 微信 Judge + 测试） | ✅ 完成（2026-12-04） | Python 关联 16 个测试文件 330 passed；PowerShell 5.1 离线 `test-static` 248 断言及 uia-result-targets、window-session 通过；独立测试与 CR 完成（1 条 P1、3 条 P2 已修）；真机微信验收与出包当时未做，后随 Phase 3 完成；遗留见下 |
| Phase 2 | 微信搜一搜输入操作可靠性（SendInput 原子组合键、复制证据链、焦点确认、去除裸 Alt+Tab） | ✅ 完成（2026-12-05） | 提交 1b48676c5、7a0ad6402、eada5cddf、be73aea53、0bf491403；PowerShell 离线三套通过（`test-static` 391 断言），每轮独立测试与 CR 未留 P0/P1（累计修 2 条挂死 P1 及若干 P2）；真机默认配置连续搜索 50/50（p50 5.7s、最长 6.7s，每轮核实关键词与复制），另按键路径 5/5；默认触发定为 keys。未覆盖：停靠形态在后续 60 轮内未出现（识别逻辑只有探测证据）、collect/详情路径未压测；UIA 焦点恢复分支在正式入口未被触发，后经脚本副本验证 3/3（见第 13 条） |
| Phase 3 | 真机微信只查验收、重打 `association-cli.exe` 与安装包 | ✅ 完成（2026-12-05） | 提交 734cc6733（结果卡尺寸阈值按窗口 DPI 换算）。最终代码真机复测：连续搜索 10/10，详情页采集 2 轮各打开 2 个详情并复制（failures=0），另 1 轮无匹配结果卡安全结束。合并前回归：Python 242 passed、Electron 3 passed、PowerShell 离线三套通过（`test-static` 393 断言；离线测试已改用独立临时目录，模拟失败行不再写进真机诊断日志）。出包：`association-cli.exe` 160,177,752 字节（SHA256 `5d50c7e3493707ef363f7dc4b3f42f742c00c7fe0820cc784a31afef615f868a`，包内 6 个脚本与仓库逐字节一致）、`AssociationClient-1.2.0-win-x64.exe` 258,016,359 字节（解包核对内含同一 CLI）；两处 CLI `--help` 冒烟通过。未实际安装并启动 GUI；其余未覆盖项见文末 |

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
| 交付范围 | 代码改造 + 自动化测试；真机验收与重新打包原定另行触发，2026-12-05 用户追加要求后已随 Phase 2/3 完成 |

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
9. **连续搜索失败的根因**（压测第 2 次后补测）：执行过搜索的搜一搜页关闭后约 150ms，主窗口线程的活动窗口与 Win32 键盘焦点句柄被清空（前台仍是主窗口，UIA 焦点落到桌面 `#32769`），此后 `Ctrl+F` 不被处理；只开过落地页就关闭不会出现。此时调用现有激活函数能否把焦点找回不确定（探测脚本里 3 次未恢复、2 次恢复），对主窗口做一次 UIA `SetFocus()` 则每次都恢复：主窗口根元素 6/6、会话列表 `mmui::XTableView` 15/15，14–44ms；恢复后 `Ctrl+F` 面板 32–59ms 出现，连续 6 轮搜索 6/6 成功。正式入口每轮开头的激活函数在 52 轮里都让焦点处于已持有状态（`focus_restored=0`），UIA 恢复分支在正式入口流程中尚未被触发，目前只有探测脚本的证据。
10. **页面托管形态**：按 Enter 后约 90–130ms 页面窗口出现，此时是主窗口的子窗口；约 60ms 后（150–185ms）重设为顶层窗口并自然成为前台。偶发保持子窗口形态（「停靠」，实测 2 次），`EnumWindows` 看不到，`EnumChildWindows(主窗口)` 能看到；压测第 2 次的失败即停靠页未被识别。停靠页 UIA 与顶层页相同，输入、搜索、复制全部正常。页面打开后前台可能短暂回落到主窗口（28ms–1s），最终自然回到页面。
11. **面板不接受强制激活**：对面板调用现有激活函数 4/4 不会使它成为前台，反而使面板失焦收起，之后发给面板阶段的按键落到主窗口。
12. **入口项 `Invoke` 不能打开搜一搜**：真机 3 次（压测第 3 次 1 次、定向探测 2 次）调用 `InvokePattern.Invoke()` 都在 19–29ms 返回并直接收起面板，3 秒内没有任何页面出现。`-OpenTrigger auto` 因此改为直接走按键路径，`invoke` 只保留作显式实验选项。
13. **焦点恢复分支的正式流程验证**（同日）：用只去掉入口激活的脚本副本，从「焦点=0」状态连续 3 轮都由 UIA `SetFocus` 恢复（41–47ms）后完成搜索；不带副本的正式入口累计 60 轮搜索全部通过，其中 50 轮连续。
14. **结果卡尺寸阈值不适配 200% 缩放**（既有缺陷，采集冒烟时发现）：`Select-WeixinUiaResultTargets` 的尺寸阈值按 150% 缩放标定（Button 高 80–300、ListItem 高 25–130），200% 下结果卡约 624×303、标题约 540×142，全部因高度上限被排除，采集从不打开详情页。已改为按搜一搜窗口 DPI ÷ 144 换算；修后真机一轮找到 3 张结果卡、连续打开 2 个详情页并复制、返回列表（failures=0），另一轮打开 1 个。

现有脚本的失败来源由此确认：连续搜索时主窗口可能没有键盘焦点而 `Ctrl+F` 不生效（第 9 条）；搜一搜页以停靠形态打开时被判为「窗口不可信」（第 10 条）；默认的入口项 `Invoke` 打不开页面（第 12 条）；页面刚打开、尚未稳定时立即强制激活，前台竞态下被判「窗口不可信」；面板刚出现就发 Down 被丢弃。

### 实施

按规范「六类操作的代码要求」改造，参考企微已验证实现（`clients/wecom-cli/drivers/ps1/_send-points.ps1`、`message-send.ps1`）。

- **适配层**：组合键一次 `SendInput` 成组投递，部分投递只释放已按下的键；复制统一走「清空后记基线 → `Ctrl+A`/`Ctrl+C` → 等序号推进 → 校验所有者 → 同序号暂时空读继续读」，序号中途推进重选重复制一次，外部进程接管即退出，失焦时激活一次插件窗口；鼠标回退点击与滚轮先核对光标回读和落点窗口归属；详情点击后轮询截图变化，加载等待分段核对前台；剪贴板恢复有限重试；Python 侧删除裸 `Alt+Tab`。
- **打开搜一搜**：发 `Ctrl+F` 前先核实主窗口线程的键盘焦点在主窗口内（`GetGUIThreadInfo`），不在则对主窗口做一次 UIA `SetFocus()`（根元素，未恢复再试会话列表）并复查，800ms 内恢复不了以 `WX_MAIN_FOCUS_UNRESTORED` 失败，不在焦点未核实时发键；重发 `Ctrl+F` 前同样核实。`Ctrl+F` 后以主进程新顶层窗口出现为面板就绪信号（窗口枚举识别，不依赖前台；进程信息按 pid 缓存，热态一次识别 ≤10ms），1.5s 内未出现重发一次，仍无则本次失败；面板阶段（`Ctrl+F`、`Down`、`Enter`、`Esc`）的按键守卫按「前台属于微信主进程」判定，主窗口与面板自身都接受。等 UIA 出现「搜索网络结果」项后按 `-OpenTrigger`（`auto|invoke|keys|legacy`）触发，默认 `auto` 即按键路径——确认该项持有键盘焦点（未聚焦才发 `Down`，等满 600ms 仍未聚焦重发一次），聚焦后发原子 Enter，3s 内仍未出现新插件窗口则本次失败。面板阶段的 `Down`/`Enter` 发送前核实面板窗口仍可见，面板已收起则不再发键（`OVERLAY_CLOSED`）。新插件窗口按「顶层窗口 ∪ 主窗口的可见子窗口」枚举识别（覆盖停靠形态），先 ≤1s 等前台自然到达该窗口（间隔 ≥100ms 复查一次），未到再显式激活并确认，仍不成才关闭并失败。失败时面板仍在则 Esc 收起，再整体重试一次。UIA 读不到面板列表时保留原「Down、Enter」时序作为最后手段，同样以插件窗口出现为完成条件。
- **输入与提交**：轮询等搜索框渲染；`SetValue` 并逐字读回；提交前确认插件在前台（失焦时激活一次）且搜索框持有键盘焦点（否则 `SetFocus`，仍不行则带命中校验点击）；发原子 Enter 后核实提交（搜索框失去键盘焦点或落地页「搜索」按钮消失），1.5s 仍未提交且按钮仍在时用「搜索」按钮 `Invoke` 再试一次，仍不成立才失败；可整体重开的失败先关插件窗口、Esc 收面板再重开一次。
- **诊断**：成功输出与 failure artifact 携带打开、输入提交、复制三组诊断（只含计数、布尔、枚举、毫秒，不含查询文本），供真机压测定位根因。
- **稳定性压测**：新增开发工具 `clients/wechat-souyisou-rpa/tests/stability-search.ps1`（不打包），每轮以独立进程走正式入口 `-Command search -Execute`，默认连续搜 50 个全国性行业协会名（+「秘书长」），逐条核对退出码、`ok`/`session_closed`/`captured`、解密后的列表正文包含该关键词、50 条正文互不相同，汇总每轮触发路径、`Ctrl+F` 次数、提交方式与耗时。任一失败即取失败工件定位根因并修复，直至 50/50。

## Phase 4：全量真机运行暴露的缺陷（2026-12-16）

用 1.2.0 交付版 exe 在命令行跑内置 50 家清单（`stability-search.ps1`，本地临时服务端），前 5 家即暴露三处让整批拿不到数据的问题；修复后重建 exe 再跑，前 7 家又暴露第四处（此前被第三处掩盖）。均先在真机复现并确认根因，再修复：

| 问题 | 现象与根因（真机事实） | 修复 |
|------|------|------|
| 文心采集取到「追问建议」 | 文心页面改版后每条回答有 2 个 `.cosd-markdown-content`：正文在 `.ai-entry-block.ai-markdown`，追问块在 `.ai-entry-block.ai-follow-up`，比正文晚 0.5~1s 出现。旧逻辑取最后一个块，正文刚稳定就翻到 30 余字的追问句并判完成，导致第 1 步提取为空、拿不到官网、第 2 步被跳过（3/3 家复现） | `runtime/wenxin_collector.py` 的计数与取文统一排除 `.ai-follow-up` 内的块（排除法，容器类名再变时退回旧行为） |
| 停止后每次搜索必败，且被当成「未搜索到」 | 停止/超时直接结束 RPA 子进程，`finally` 的窗口清理不执行；下一次会话只认不在基线里的新插件窗口，而微信复用残留窗口不新开，必报 `SOUYISOU_WINDOW_UNTRUSTED`（当日 15 次）。Python `search` 路径不检查 `ok`/`session_closed`，记成列表为空后继续跑完整批 | 入口脚本打开前关闭基线里的残留插件窗口并重算基线（lib 新增 `Close-WeixinStalePluginWindows`，诊断记 `stale_plugin_closed/remaining`）；`wechat_search_leader_name` 对非 ok 或会话未关闭的 payload 抛 `WechatRpaError(session_fatal=True)`，由批量层中止并保存部分结果 |
| 详情路径整条查询作废 | 结果页底部的分区标题「<查询词> - 账号」（ListItem，名字同时含协会名和人名）被当成结果卡；点击后在同一标签页跳到分类页、列表页被替换，随后的 `Ctrl+W` 关掉整个窗口，抛 `RECOVERY_FAILED`（当日 9 个进入详情路径的会话 6 次） | `Select-WeixinUiaResultTargets` 新增可选的 `$SearchQuery`，名字以去空白查询词开头的候选排除；失败工件补 `records`（脱敏摘要）与 `window_session`（句柄） |
| 列表命中的座机在收尾工件丢失 | 列表判定命中座机只记备选并继续进详情；详情循环结束后的最终汇总工件不带 `source`，`extract-mobile.ps1` 只在 `source -eq 'result_page_unbounded'` 时复核列表正文，否则只能遍历 `records[].text`。没进到详情（结果卡标题不同时含协会名和人名）时记录无正文，抛 `ARTIFACT_FOUND_RESULT_INVALID`，Python 报 `WECHAT_ARTIFACT_READ_FAILED`，座机被丢、角色显示「检索失败」（重建 exe 后前 7 家 3 家中招） | lib 新增 `Get-WeixinFoundResultSource`；入口记录座机备选是否来自列表判定，最终汇总工件仅在这种情况写 `source='result_page_unbounded'`，走既有列表正文复核，`extract-mobile.ps1` 不变 |

真机验证（修复后）：文心对 2 家提问返回正文（437、527 字）；人为留下残留窗口后 `search` 6.5s `captured`（`stale_plugin_closed=1`，结束无残留）；「中国钢铁工业协会 姜维」详情路径 `checked=2 failures=0`，不再抛 `RECOVERY_FAILED`；「中国钢铁工业协会 白苗」座机命中工件带 `source`，`extract-mobile.ps1` 复核通过。重建 exe 首次全量跑到第 7 家：文心 7/7、官网 7 家尝试 2 家打不开、`RECOVERY_FAILED` 与 `SOUYISOU_WINDOW_UNTRUSTED` 均为 0，每家 76~147s。

最终全量 50 家（含四处修复的 exe，14:43 起跑，14:43~15:56 跑 33 家后中止，16:03~16:41 续跑 17 家并重跑被中断的 1 家，CLI 退出码 3→0）：complete 3（家用电器协会、物流与采购联合会、酒业协会）、partial 47。角色 150 个：秘书长姓名 50/50，手机 11、座机 17、无电话 22；会员部主任姓名 31，手机 17、座机 3、无电话 11、姓名未找到 19；办公室主任姓名 26，手机 10、座机 3、无电话 13、姓名未找到 24。基础信息：主管单位、地址、官网 50/50，邮箱 43，公众号 38，个人会员数量 6。官网采集 37/50 家成功。文心：第 1 步 48 家采到、3 家降级为 DeepSeek 直出；第 4 步查到手机 7、座机 19、未确认 21、未找到 2、未出回答 4。微信 RPA 失败仅 2 次（`FOREGROUND_LOST`、`CLIPBOARD_CAPTURE_FAILED` 各 1，均为前台切到微信主窗口；前者有系统最后输入时间证明是键鼠被碰），续跑 18 家 0 失败。

打包观察：用 master 代码重建的 `association-cli.exe`（含四处修复，SHA256 `bbb734c0d5e15fa173edf22d122cac4352a2f9c5ee3d4445e646882187ac528f`，包内 6 个脚本与仓库逐字节一致）为 223,506,743 字节（1.2.0 为 160,177,752），多出的 61MB 全部是 `pymupdf`——`src.*` 的导入链在 12/05 之后新引入，协会采集用不到；Phase 6 已在 `build.spec` 的 `excludes` 排除，CLI 回到 161,124,589 字节。

未修复、另行处理（全量运行中同时观察到）：官网打开即二次跳转无容错（`Execution context was destroyed`，实测 `www.chinaisa.org.cn`）；官网领导页搜索空转；`collect --server-url` 不传给 `llm-judge` 子进程；Excel 无失败原因列、处理时间为 UTC、官网列格式不一（采集失败的 13 家保留无协议头的 `www.` 形式）；9222 共享浏览器里任一挂死标签都会让 `connect_over_cdp` 超时 30s；开发态（非 exe）`-UseProjectLlm` 的 judge 回退本地大模型配置。

全量运行新暴露（① 已于 Phase 5 修复，其余未修复）：① 批层因会话级错误中止时只保存当前协会，未开始的协会不进结果文件，提示却写「未处理协会：无；充值后重新运行即可继续」（本次实际剩余 17 家，且与余额无关），CLI 退出码 3；② 一次 `FOREGROUND_LOST` 即中止整批（collect 路径既有设计，会话清理成功后下一家本可继续）；③ 打开阶段的非致命失败（如 `CLIPBOARD_CAPTURE_FAILED`）该角色不重试，直接记「检索失败」；④ 文心偶发跳到百度安全验证页，查询记为 `answer_not_started`（第 1 步 3 次、第 4 步 4 次），发送后的验证码检测没拦到，且验证码页 URL 不含 `wenxin`、不会被下一次查询关闭而遗留在浏览器；⑤ 官网采集 13/50 家失败：`net::ERR_BLOCKED_BY_CLIENT` 14 次（原因已于 Phase 7 查明：借用 BOSS 助手的调试浏览器）、证书错误 5 次、超时 4 次、二次跳转 2 次、解析异常 2 次。

遗留（P2，不阻断）：`collect_query` 新开标签页后的首次计数仍用未过滤表达式（空标签页两种口径均为 0）；非 ok payload 的首次重试审计文案仍是「搜索列表为空」；残留窗口较多时会话开始耗时线性增加，`close_rejected` 未进入口诊断。

## Phase 5：批次中止后的未处理名单（2026-12-17）

| 问题 | 现象与根因（真机事实） | 修复 |
|------|------|------|
| 中止后未处理协会消失、提示误报 | 批层两个中止分支（credit guard、`AssociationBatchAborted`）只保存当前协会，未开始的协会不进 partial jsonl 和 Excel；CLI 提示写死「充值后重新运行即可继续」，且中止后仍发 `complete` 事件——GUI 的 `handleCompleteEvent` 会显示「收集完成」并清空输入框 | 批层把未开始的协会记为 `aborted` 占位行（errors `aborted:<错误码>`），`AssociationBatchResult` 增加 `abort_reason`；CLI 提示按原因措辞并列出未处理名单，中止后改发 `stopped` 事件（GUI 既有的 `handleStoppedEvent` 标记未处理并回填输入框），退出码 3 不变，`complete` 的 summary 去掉恒为 0 的 `aborted` 键；`association-enrichment-cli` 的汇总改按状态计数 |
| 明文诊断日志带联系电话 | `list_judge OUT` 行把大模型判定理由原样写入 `%TEMP%\wechat_diag.log`，理由里引用网页上的电话（12/16 全量运行写入 82 行）；证据工件本身是 DPAPI 加密的 | 写入前把连续 5 位及以上数字替换为 `#####`（两份脚本同步） |

真机验证（重建 exe，223,509,056 字节，SHA256 `7c90a0bcb10eaa9fe790b89383a1f788051f3991cbe9c6e1eb76274fcdd2a91d`）：用脚本在 RPA 会话期间向微信主窗口发一次真实鼠标单击。单击落在「搜姓名」会话时，该会话 32s 后报 `FOREGROUND_LOST`，批层按「列表为空」自动重试成功，批次继续；落在「检索手机号」会话时批次中止：退出码 3，提示「批次已停止（FOREGROUND_LOST），未处理协会：中华全国律师协会、中国医药企业管理协会；重新运行即可继续」，`stopped` 事件 `completed=[中国注册会计师协会]`、`remaining=[其余 2 家]`，无 `complete` 事件，结果表 3 行（partial、aborted、aborted），无残留搜一搜窗口。20 家回归（09:39~10:28）：退出码 0，complete 1、partial 19，微信 RPA 0 失败，文心第 1 步 20/20；60 个角色中手机 11、座机 11、无电话 24、姓名未找到 14。

观察（未处理）：同一批 20 家与 12/16 的结果逐角色对比，60 个角色中 47 个一致、7 个姓名找到与否不同、6 个姓名相同但电话不同——两次运行的姓名与电话结果本身会变。GUI 未实际启动验证，界面表现依据 `app.js` 代码核对（`error` → `stopped` → 退出码 3：标记未处理并回填输入框，最终状态标签为既有的「异常退出」）。

## Phase 7：官网步骤打不开（2026-12-21）

用户把 1.2.1 交给同事安装测试，反馈前 5 家「都没有打开官网」。同事机器的日志尚未拿到，本机先按同一份清单（钢铁、煤炭、机械工业联合会、石化、轻工）复现并逐层定位。下表是 12/17 本机 20 家运行里前 5 家第 2 步的结果与查明的原因：

| 协会 | 12/17 第 2 步 | 原因 | 归属 |
|------|------|------|------|
| 中国钢铁工业协会 | 2 秒内失败，`Execution context was destroyed` | 首页 `goto` 返回后 0.5 秒内脚本跳转到 `/gxportal/xfgl/portal/index.html`，采集器在 try 外立即读页面状态 | 采集器 |
| 中国煤炭工业协会 | 成功（62s） | — | — |
| 中国机械工业联合会 | 5 秒内失败，`browser entry page is not trusted or empty` | `www.cmif.org.cn` 用 302 整站跳到新域名 `www.mei.net.cn`（标题「中国机械工业联合会机经网」），采集器只认原域名 | 采集器 |
| 中国石油和化学工业联合会 | 2 秒内失败，`ERR_CONNECTION_CLOSED` | `https` 直接连不上（`http` 返回 500「Server error」），新开的浏览器里同样打不开 | 对方网站 |
| 中国轻工业联合会 | 成功（15s） | — | — |

查明的原因（按影响范围从大到小）：

- **Chrome 的「HTTPS 优先」拦截只有 http 的官网。** 12/16、12/17 两轮 50 家里第 2 步最终失败的 14 家中，9 家（船舶、医疗器械、化学制药、房地产、连锁经营、渔业、家具、造纸、汽车）报 `net::ERR_BLOCKED_BY_CLIENT`，入口全是 `http://`，50 家里没有一个 http 入口成功过。对照实验（Chrome 158.0.8127.108，2026-12-21）：客户端自己启动的浏览器会把 http 导航自动升级成 https，站点没有 https 时拦截回退（CDP `Network.loadingFailed` 的 `blockedReason=other`）；换成全新临时 profile、去掉各个启动参数都不变。Playwright 自己 `launch` 浏览器时默认带 `--disable-features=…,HttpsUpgrades,HttpsFirstBalancedModeAutoEnable`（`chromiumSwitches.ts`，注释 “Keep HTTP navigations and routes on HTTP, including with HTTPS-First balanced mode”），所以用 Playwright 直接启动的「干净 Chrome」里 http 正常。此前据此把拦截归因于借用的浏览器，是错的。只禁用 `HttpsUpgrades` 无效，两项都要禁。
- **借用了别的产品的浏览器。** 客户端固定连 `localhost:9222`，端口上有浏览器就复用。本机自 12/14 起运行着 BOSS 简历助手的调试 Chrome（`C:\chrome-debug`，`clients/boss-resume-assistant` 用同一端口），12/16、12/17 的全量运行实际都在它里面打开官网。采集器还在共享的 browser context 上注册导航拦截，会影响该浏览器里的其他标签页。
- **找不到浏览器时静默继续。** 安装包不带浏览器，只探测 3 个固定路径的 Chrome 和 Playwright 自带 Chromium；找不到时只打一条警告，整批照常运行并扣积分，第 2 步因没拿到官网被跳过（界面显示「【2/4】跳过官网采集（未获取到官网URL）」）或连接失败。不探测 Windows 自带的 Edge。同事机器只有 Edge 时在 1.2.1 上就是这个表现。
- 采集器两处缺陷：首页脚本二次跳转（钢铁）、旧域名整站 302（机械），见上表。
- 其余 3 家是对方网站问题：石化 `https` 连不上；旅游 `https` 证书无效（`ERR_CERT_AUTHORITY_INVALID`）；快递 `https` 超时 10s。

修复：

- 启动浏览器时禁用 `HttpsUpgrades`、`HttpsFirstBalancedModeAutoEnable`，保持 http 官网可直接导航（`runtime/wenxin_browser.py`；Playwright 的默认参数在 `connect_over_cdp` 接管自己启动的浏览器时不会带上）。
- 协会客户端改用专用调试端口 9333（`src/services/association_browser_endpoint.py`），不再复用其他产品的浏览器。
- 浏览器探测加 Edge 和注册表 `App Paths`；找不到或起不来浏览器时批次立即报错退出（`BROWSER_NOT_FOUND` / `WENXIN_BROWSER_NOT_READY`），不再静默降级。
- `PlaywrightNavigationDriver.open()` 对「刚加载完就跳转」重读：慢页轮询与重读共用最多 `poll_count` 次 250ms 等待，最坏耗时与改动前一致（第一版用墙钟截止，读取页面的耗时会挤占慢页等待窗口，评审时改回）。
- 入口跳转到别的域名且落地页含协会名时，采纳新域名继续采集（审计 `web_redirect`）；主采集与领导页搜索共用同一判断，导航拦截同步放行新域名。

真机验证（2026-12-21，本机 Chrome 158.0.8127.108、Edge 156.0.4314.58）：

- 官网步骤单独运行（源码，协会客户端专用 9333 浏览器，每家最多 8 页）：前 5 家 4/5 打开——钢铁 91s / 2 页（此前 2 秒内失败）、煤炭 17s / 3 页、机械 50s / 5 页（采纳 `www.mei.net.cn`）、轻工 32s / 8 页；石化 `http` 返回 500、`https` 连接被关闭，对方网站故障。
- 此前失败的 11 家（每家最多 4 页）：11/11 不再被拦截。渔业 4 页（含组织机构）、造纸 4 页、快递 3 页（含组织架构）、旅游 4 页、房地产 1 页（中房网，91s）、家具经采纳 `cnfa.com.cn` 后 2 页；船舶「网站升级中」、化学制药「系统维护中」、医疗器械根路径 404、连锁经营 502、汽车「即将上线」占位页，都是对方网站当前的状态。
- Edge 启动路径：`ensure_wenxin_browser()` 用系统 Edge 启动（临时 profile、9444 端口），Playwright 接管正常，https 与 http 官网都能打开。
- 打包后的 1.2.2 CLI（本地桩服务器，不扣积分）：启动、浏览器守卫、第 1 步文心、第 2 步官网（钢铁，91s，解析出秘书长与办公室主任）通过。其余 4 家没有在打包 exe 上跑完：`--no-wechat` 实际不生效（见文末遗留），第 3 步打开微信搜一搜时窗口校验未通过（`SOUYISOU_WINDOW_UNTRUSTED:open`），批次按设计停止。
- `BROWSER_NOT_FOUND` / `WENXIN_BROWSER_NOT_READY` 在打包 exe 上的实际触发没有验证，只有单元测试覆盖。

遗留：同事机器的实际原因需要他的 `%LOCALAPPDATA%\AidWorkAgent\association-client\logs\app.log` 才能确认（看开头是否有「文心浏览器未就绪」，每家是「【2/4】跳过官网采集」还是「【2/4】官网采集失败（…）：原因」）。

## Phase 8：联网搜索替代文心，官网采集改为目标导向（2026-12-22）

用户要求（原话要点）：文心一言隔一会儿就要登录、不稳定，第 1 步改成我们自己的 web search 工具，用 DeepSeek 做搜索 provider，搜索一次扣 0.2 积分（固定）；官网获取信息不要穷举，要利用 AI 的能力有目的地找到信息。

设计：

- [客户端设计 §2.2.5、§3.5](../tools/association-client-design.md)：联网搜索端点契约、兼容口径、每家协会搜索次数上限。
- [官网优先资料补全设计 Phase 8](../tools/association-profile-enrichment-design.md)：第 1、2、4 步的新流程、预算与审计事件。

范围与边界：

- 服务端只新增一个端点，不改既有端点；旧客户端不受影响，新客户端连旧服务端时退回不联网直出。
- 服务端内部工具（`association_enrichment_ui` 等不经过客户端接口的入口）保持原来的不联网直出，不接入搜索，避免绕过计费。
- 微信搜一搜两步（第 3、4 步的 RPA 部分）不改。
- 计费：搜索固定 0.2 积分/次，经 `ClientUsageLogDB.record_llm_usage(credit_cost_override=…)` 同事务落账扣减；provider 报错不扣费；搜索成功但零结果照常扣费。

验证计划：

- 单元测试：端点（鉴权、402、参数校验、固定积分与取整、provider 失败不扣费、include_domains 透传）；客户端网关 `web_search`（402/401/404/5xx 映射）；第 1 步选官网（必须逐字取自结果、二次搜索、退回直出）；第 4 步搜索版电话路径；第 2 步目标导向（LLM 选页、确定性兜底、定向搜索触发条件、预算、审计事件、页面校验不变量）。
- 独立测试与只读评审按高风险流程（计费、跨模块契约）。
- 真机：需要部署含新端点的服务端（或本地具备 DeepSeek Search 密钥）才能跑真实搜索；微信步骤不在本阶段重跑。

真机验证：待填。

## 预存问题处理

改动前基线：Python 相关测试 210 通过；PowerShell 离线测试 `test-static.ps1` 与 `test-uia-result-targets.ps1` 在 master 上各有一条自 2026-08 起过时的断言（脚本为排查问题新增诊断输出后测试未同步），导致静态测试在第一条失败处中止、后续 204 条断言无法生效。本轮一并处理：脚本删除诊断日志里冗余的 `query='…'` 片段（同一行已有 person/assoc），过时断言改为「除用于定位活元素的 name 外不携带结果文本，且明文日志不出现 point name」。

## 验证

- Python：`tests/unit/services/test_association_*`、`tests/unit/clients/test_association_cli_*`、`clients/wechat-souyisou-rpa/tests/test_llm_judge.py`，容器内执行（[开发环境手册](../guides/development/local-dev-environments.md#3-在容器内自测)）。
- PowerShell：`clients/wechat-souyisou-rpa/tests/test-static.ps1`、`test-uia-result-targets.ps1`、`test-window-session.ps1`（Windows PowerShell 5.1 离线）。
- 流程：开发自测 → 独立测试 → 独立只读 Code Review，按 Phase 提交。
- 真机微信只查验收（2026-12-05 补做）：正常路径连续搜索 50/50，最终代码复测 10/10；可恢复路径（主窗口键盘焦点丢失）经脚本副本 3/3 验证；错焦点安全退出只有离线测试覆盖。
- 出包：见[部署手册](../guides/clients/association-client-deployment.md#版本与打包记录)。

## 已知限制与未覆盖项

- 连续 50 轮搜索在 `0bf491403` 上完成；最终代码 `734cc6733` 只改了采集阶段的结果卡阈值，搜索路径复测 10 轮。
- 停靠形态页面（搜一搜页保持为主窗口子窗口）只在探测阶段出现过 2 次，识别与处理逻辑没有连续压测。
- 结果卡尺寸阈值只在 200% 缩放（192 DPI）的真机上验证过，其他缩放比例只有离线断言。
- 详情页路径只做了冒烟（每轮 1–2 个详情），没有 50 轮压测；一次搜索可能在打开 1 个详情后因会话自然关闭而结束，属正常结束而不是失败。
- 只打开标题同时包含协会名和人名的结果卡；没有匹配卡片时安全结束，结果为 `not_found` 或 `inconclusive`。
- 错焦点安全退出、「搜索」按钮 `Invoke` 兜底、剪贴板被外部进程接管等分支只有离线测试覆盖。
- 安装包只做了内容核对与 CLI `--help` 冒烟，没有实际安装并启动 GUI。
- `--no-wechat`（`clients/association-client-cli/main.py`）只定义了参数，没有代码读取，实际不生效：带上它第 3、4 步照常执行。
- 微信主窗口收进托盘或前台被占用时，第 3 步在打开搜一搜时以 `SOUYISOU_WINDOW_UNTRUSTED:open` 停止整批，提示仍是「重新运行即可继续」，没有指出需要先打开微信主窗口。2026-12-21 本机 10:25–10:28 另有成功的 RPA 记录，之后 3 次运行共 6 个尝试都停在 open 阶段安全退出（没有输入搜索词），原因未进一步定位。
- 禁用「HTTPS 优先」的两个特性名只在 Chrome 158、Edge 156 上验证；本机 Chrome 159 已下载待更新，未验证。
- Phase 7 没有重跑微信搜一搜，微信步骤仍是 12/17 的验证结果（RPA 脚本本轮未改，包内 6 个脚本与仓库逐字节一致）。

