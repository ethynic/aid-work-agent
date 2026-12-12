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

职位与收件过滤、批次续读和回复核对仅提供内部逻辑。批读针对已授权的无副作用快照，一个 BatchReader 维护一轮清单，新清单会替代旧清单，游标不跨进程。点击、编辑器和发送的效果通过合成用例验证，未向真实桌面发送输入。真实接入还需验证原标签与控件归属、已读和计费影响、稳定引用、写前记录和写后对账。
