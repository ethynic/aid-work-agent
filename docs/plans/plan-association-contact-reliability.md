# 协会信息采集客户端：联系电话座机降级与微信输入可靠性计划

> 关联设计：[协会信息收集客户端设计](../tools/association-client-design.md) · [协会官网优先资料补全设计](../tools/association-profile-enrichment-design.md) · [桌面客户端输入操作实现规范](../guides/development/desktop-client-operation-reliability.md)
> 工作分支：`dev/association-contact-reliability`（独立 worktree，基于 master `a8be4d6d6`）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 联系电话：手机优先、无手机用座机（Python 全链路 + 微信 Judge + 测试） | ✅ 完成（2026-12-04） | Python 关联 16 个测试文件 330 passed；PowerShell 5.1 离线 `test-static` 248 断言及 uia-result-targets、window-session 通过；独立测试与 CR 完成（1 条 P1、3 条 P2 已修）；真机微信验收与出包未做，遗留见下 |
| Phase 2 | 微信搜一搜输入操作可靠性（SendInput 原子组合键、复制证据链、焦点确认、去除裸 Alt+Tab） | 📋 待开发 | 等用户指令后开始；验收口径见本节 |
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

按规范「六类操作的代码要求」改造，参考企微已验证实现（`clients/wecom-cli/drivers/ps1/_send-points.ps1`、`message-send.ps1`）：

- 组合键改为一次 `SendInput` 成组投递，部分投递只释放已按下的键，不重投。
- 打开搜一搜：最小化恢复、按键后轮询等待状态就绪（替代固定等待），`Invoke-LimitedTrustedOpen` 允许 2 次。
- 搜索框：等待 UIA 渲染出搜索框，回车前确认焦点在搜索框（UIA `SetFocus` + `HasKeyboardFocus`）。
- 复制：记录剪贴板序号基线 → `Ctrl+A`/`Ctrl+C` → 等序号推进并校验归属；暂时空读继续读，外部进程接管则安全退出。
- 鼠标回退点击与滚轮：`SendInput` 成对事件 + 光标回读 + `WindowFromPoint` 归属校验。
- 详情打开与加载改为分段轮询；Python 侧去除裸 `Alt+Tab`，窗口激活与焦点确认收敛到 PowerShell 适配层。

**验收口径（2026-12-04 用户明确）**：稳定指连续 50 次搜索每次都核实关键词正确、连续 50 次不同内容复制每次都核实复制成功；达不到就必须复现导致失败的原因并解决。覆盖失焦以外的全部不可靠因素（延迟消费、部分投递、剪贴板被接管或首读为空、控件未就绪等），信号缺失时不得退回盲按键或固定等待。本节待用户指令后开始。

## 预存问题处理

改动前基线：Python 相关测试 210 通过；PowerShell 离线测试 `test-static.ps1` 与 `test-uia-result-targets.ps1` 在 master 上各有一条自 2026-08 起过时的断言（脚本为排查问题新增诊断输出后测试未同步），导致静态测试在第一条失败处中止、后续 204 条断言无法生效。本轮一并处理：脚本删除诊断日志里冗余的 `query='…'` 片段（同一行已有 person/assoc），过时断言改为「除用于定位活元素的 name 外不携带结果文本，且明文日志不出现 point name」。

## 验证

- Python：`tests/unit/services/test_association_*`、`tests/unit/clients/test_association_cli_*`、`clients/wechat-souyisou-rpa/tests/test_llm_judge.py`，容器内执行（[开发环境手册](../guides/development/local-dev-environments.md#3-在容器内自测)）。
- PowerShell：`clients/wechat-souyisou-rpa/tests/test-static.ps1`、`test-uia-result-targets.ps1`、`test-window-session.ps1`（Windows PowerShell 5.1 离线）。
- 流程：开发自测 → 独立测试 → 独立只读 Code Review，按 Phase 提交。
- 不在本轮：真机微信只查验收（正常 / 可恢复 / 错焦点三组）、重新打包。
