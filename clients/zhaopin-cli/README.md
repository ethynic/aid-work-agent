# 智联招聘 CLI

当前是无账号开发版。仅提供版本、环境诊断和只读页面状态。官方 API、真实工作台字段和输入动作未接入。见[设计](../../docs/design/recruiting/zhaopin-cli-design.md)和[计划](../../docs/plans/plan-zhaopin-cli.md)。

## 本地运行

在 Windows x64 使用 Node.js 22 或更高版本，从仓库根目录执行。

```powershell
npm.cmd --prefix clients/shared ci
npm.cmd --prefix clients/zhaopin-cli ci
npm.cmd --prefix clients/zhaopin-cli run build
node clients/zhaopin-cli/dist/cli/index.js version --json
node clients/zhaopin-cli/dist/cli/index.js doctor --json
node clients/zhaopin-cli/dist/cli/index.js status --json
node clients/zhaopin-cli/dist/cli/index.js mcp --stdio
```

- `version --json` 返回含摘要和工具声明的清单。MCP 只声明 `zhaopin_status`，调用时传空对象。无账号开发版不支持其他业务命令。
- `doctor` 检查共享原生输入模块、可交互桌面、调试连接和标签唯一性。`status` 只读页面分类。两者仅连接本机 127.0.0.1 上已启动的调试 Chrome，端口默认 9222，确有需要时在启动进程的环境中设置 `ZHAOPIN_CDP_PORT`。不会启动浏览器、激活页面、读取 Cookie、操作键鼠或关闭日常窗口。
- 尚未核对登录后的域名和页面。仅识别 HTTPS 的 rd5.zhaopin.com、rd6.zhaopin.com 和 passport.zhaopin.com/org/login。前两者也包含公开页面，`logged_in: null` 表示未知。多个匹配项时请仅保留目标标签。连接到登录页时由本人完成登录。
- 输出中的 `success` 表示本次检查结果，退出码 0 代表完成，1 代表未完成，2 代表参数有误。输出不包含页面标题、URL 或招聘资料。

## 离线验证

```powershell
npm.cmd --prefix clients/zhaopin-cli test
```

测试需要已安装的 Chrome，默认路径为 `C:/Program Files/Google/Chrome/Application/chrome.exe`，非默认安装可设置 `CHROME_PATH`。测试用独立临时配置、随机调试端口和本机合成页，结束时关闭测试实例并清理其目录。共享 MCP 契约覆盖标准输入输出、并发和取消。

### 用独立进程复查业务流程

以下命令仅适用于仓库内测试。先完成构建，在包目录下用新的临时目录存放合成记录，第二次调用仍指向同一目录。测试入口通过代码注入合成页面，正式入口无法通过参数或配置切换到测试场景。这里的“提交”只写一条测试调用标记，无真实外发。

```powershell
Set-Location clients/zhaopin-cli
$state = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))).FullName
node tests/fixture.mjs $state version --json
node tests/fixture.mjs $state list-jobs --keyword 开发 --json
node tests/fixture.mjs $state list-inbox --job-ref J --kind greeting --unread-only --json
$first = node tests/fixture.mjs $state resume-batch --candidate-refs A,B,A,C,D --limit 2 --json | ConvertFrom-Json
node tests/fixture.mjs $state resume-batch --cursor $first.data.next_cursor --json
node tests/fixture.mjs $state resume-detail --candidate-ref A --json
node tests/fixture.mjs $state read-chat --chat-ref H --json
$sent = node tests/fixture.mjs $state send-to --chat-ref H --expected-last M --message private-message --commit --json | ConvertFrom-Json
node tests/fixture.mjs $state verify-send --receipt-ref $sent.data.receipt_ref --json
Get-Content -LiteralPath (Join-Path $state calls)
```

合成清单中的 B 关闭，首批会返回 `PARTIAL_RESULT` 和退出码 1，其余项按序继续。`tests/restart.test.mjs` 还覆盖独立进程异常退出、竞争、回执丢失、筛选、招呼以及 CLI 与 MCP 交叉续读。可用 `node tests/fixture.mjs $state <命令> --help` 查看业务参数。MCP 测试入口使用同一目录并传 `mcp --stdio`。使用测试数据即可，测试目录用完可删除。

### 恢复边界与接线

- `src/page.ts` 定义受信页面适配。页面负责核实身份、职位、来源、稳定目标与已读或扣量语义，确保列表锚点可观察、核对操作效果。真实接入还需按账号走查结果提供适配、受控目录和授权，逐项启用。点击与编辑器验证仍走共享输入和控件回读，测试没有向真实桌面发送输入。
- `src/records.ts` 复用共享 Windows 当前用户 DPAPI、按资源区分的命名管道与同目录原子替换。普通列表游标、批读进度和招呼预览有效期 24 小时，过期后不能续用。有效期判定不等于文件已被删除。有效期内重交相同的有序去重清单可找回断点，已保存项仅返回历史状态。正文未保存，必要时显式单份补读。可能置已读的未决项不会自动重开。
- 外发按会话串行。在提交前保存本次基线和正文摘要哈希，确认后复用，未决只查证。回执独立于普通游标的有效期。存储故障或记录损坏会阻止相关提交，不能靠清空记录重试。最终保留与清理策略须在真实接入前核对。
