# 协会客户端（协会信息收集助手）部署手册

> 适用版本：`AssociationClient-1.3.2-win-x64.exe`（2026-12-22 打包）
> 关联设计文档：[association-client-design.md](../../tools/association-client-design.md)
> 目标读者：负责给客户上门部署的运营/实施人员。
> 生产服务端地址：`https://agent.aidingyi.cn`（注意：`agent2.aidingyi.cn` 是测试环境，**不要给客户用**）

---

## 版本与打包记录

| 版本 | 打包时间 | 更新内容 | 产物 |
|------|----------|----------|------|
| 1.3.2 | 2026-12-22 18:38 | 安装包瘦身，功能与 1.3.1 相同（服务端要求同 1.3.1）：CLI exe 里用不到的服务端模块在打包时按可达性自动排除，CLI 从 161 MB 降到 63.5 MB，安装包从 259 MB 降到 162 MB。打包改为一条命令 `python clients/association-client-cli/package_win.py`，带体积与依赖门禁（见下方「打包命令」）。详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.3.2-win-x64.exe`（162,199,342 字节，约 162 MB，SHA256 `c02d54e1cc220f74038bf850d3f8f5815d67278dbd8b9ffd4d836a2c9dcecd27`）；内含 `association-cli.exe`（63,544,905 字节，SHA256 `9290bbeaabaae0c3b617109e9899b317454d353752a2cae5c40ddd1936822f9f`，包内 6 个脚本与仓库源码逐字节一致） |
| 1.3.1 | 2026-12-22 15:59 | ① 每段计费在积分明细里改为一眼能懂的中文名称（如「协会信息收集·官网首页导航选页」「协会信息收集·微信搜一搜判断联系电话」），不再显示 `official_profile` 这类代码名；② 第 4 步判断联系电话的流水补上协会名。**服务端须同步升级**：联网搜索两行的名称与 2026-12-22 之前旧记录的可读对照由服务端完成（服务端同时须包含 1.3.0 要求的 `POST /api/client/v1/web-search`）。合并 master 后打包，其余同 1.3.0。详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.3.1-win-x64.exe`（约 259 MB，SHA256 `c01cdfe7b93dc60fca706a877c0988426de6fa6f6b9eac6531ea7291673edc13`）；内含 `association-cli.exe`（161,263,448 字节，SHA256 `6620ea891718d30e537498ede7def61fe6932f41cd0220c8059fddb89dc9c770`，包内 RPA 脚本与仓库源码逐字节一致） |
| 1.3.0 | 2026-12-22 13:44 | ① 第 1 步不再用文心一言网页（隔一会儿要登录、不稳定），改走服务端联网搜索接口（DeepSeek Search，每次固定 0.2 积分，常规每家 1 次、最多 3 次）；② 官网采集不再按关键词广度遍历，改为 LLM 从首页导航选页、必要时在官网域名内定向搜索一次，点击型站点和异步渲染的名单页也能拿到；③ 去掉用文心查秘书长电话的快速路径，秘书长电话与其余角色一样直接走微信搜一搜。真机（第 1、2 步真实链路）：16 家官网 16/16、秘书长 12/16。**服务端须先升级到包含 `POST /api/client/v1/web-search` 的版本**，否则第 1 步退回不联网直出、经常拿不到官网。详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.3.0-win-x64.exe`（约 259 MB，SHA256 `ba49e7c6d05bae45c1928aadb3e1a01936a048741d2bf333dbe82d37f98bf14f`）；内含 `association-cli.exe`（161,217,255 字节，SHA256 `c0cfc73817a5df935790bb5cb387fe33ae26ae7e657957a724af72c638191f82`，包内 RPA 脚本与仓库源码逐字节一致） |
| 1.2.2 | 2026-12-21 13:51 | 修复官网步骤打不开：① 新版 Chrome / Edge 的「HTTPS 优先」会把只有 http 的协会官网改写成 https 并拦截（`ERR_BLOCKED_BY_CLIENT`，50 家清单里 9 家受影响），启动浏览器时已关闭该自动升级；② 改用专用调试端口 9333，不再借用 BOSS 简历助手的浏览器；③ 浏览器探测加入系统自带的 Edge 与注册表登记的路径，找不到或起不来浏览器时批次直接报 `BROWSER_NOT_FOUND` / `WENXIN_BROWSER_NOT_READY` 停止，不再跳过官网照常扣积分；④ 首页加载后立即跳转的官网（钢铁工业协会）和整站换域名的官网（机械工业联合会）现在能正常采集。**1.2.1 及更早版本在新版 Chrome 上只有 http 的官网全部打不开，交付前请换用本版。** 详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.2.2-win-x64.exe`（约 259 MB，SHA256 `1294f17eb82216f8190846c60f8ee6a125b1c49897af857821ff2dc7b4cae464`）；内含 `association-cli.exe`（161,209,759 字节，SHA256 `1d0100447f0ea560333216b4cfd6a4fa640ac1d44bee4d469a4860bb6f61c9e7`，包内 RPA 脚本与仓库源码逐字节一致） |
| 1.2.1 | 2026-12-17 10:45 | 修复批量采集拿不到数据的问题：文心页面改版后第 1 步取到的是「追问建议」而非回答（拿不到官网）；停止后再跑每次搜索必败且被当成「未搜索到」；搜一搜详情页误把分区标题当结果卡，整条查询作废；列表页判出的座机在收尾时丢失。批次因微信会话错误或余额不足中止时，未处理的协会进结果表并回填输入框，提示按原因措辞。诊断日志里的联系电话打码。CLI 排除用不到的 `pymupdf`，体积回到约 161MB。**1.2.0 不含这些修复：当前文心页面下第 1 步取不到基础信息，交付前请换用本版。** 详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.2.1-win-x64.exe`（约 259MB）；内含 `association-cli.exe`（约 161MB，包内 RPA 脚本与仓库源码逐字节一致） |
| 1.2.0 | 2026-12-05 | 联系电话改为「手机优先、无手机用座机」（Excel 表头改为「联系电话」）；微信搜一搜输入操作按[桌面客户端输入操作实现规范](../development/desktop-client-operation-reliability.md)重做（原子组合键、复制证据链、打开前核实主窗口键盘焦点、识别停靠形态页面），真机连续搜索 50/50；修复 200% 缩放下采集不打开详情页；默认触发改为按键路径。**此前的安装包不含这些修复，交付前请换用本版。** 详见[开发计划](../../plans/plan-association-contact-reliability.md)。 | `AssociationClient-1.2.0-win-x64.exe`（约 258MB）；内含 `association-cli.exe`（约 160MB，包内 RPA 脚本与仓库源码逐字节一致） |

打包命令（Windows，一条命令产出 CLI 与安装包，脚本自带门禁，不要手工打包）：

```bash
python clients/association-client-cli/package_win.py                # CLI exe + 安装包
python clients/association-client-cli/package_win.py --cli-only     # 只打 CLI exe
```

构建环境要求：

- Python 3.11+，且能 import `PyInstaller==6.22.3` 与 `py7zr==1.1.4`（即项目 `requirements.txt` 加 `clients/association-client-cli/requirements.txt`；py7zr 用于读安装包内嵌 7z 归档核对产物一致）。
- 打安装包时 Node/npm 需在 PATH；安装包版本号取自 `clients/association-client/package.json`。

门禁内容：可达性分析（从 CLI 入口不可达的 `src/` 模块自动排除；出现无法解析的属性导入会失败并提示登记）；包内 6 个脚本与仓库逐字节一致；PYZ 项目模块与可达集合相等（多出说明排除没生效）；禁入第三方顶层包（onnxruntime、pandas、numpy 等）不得出现；体积上限 CLI exe ≤ 80 MiB、安装包 ≤ 185 MiB；`--help` 与 `self-check`（导入全部可达模块 + 启动一次 Playwright 驱动）冒烟；安装包内嵌 CLI 与 `app.asar` 同构建产物 CRC32/大小一致。

门禁失败时按 `[门禁失败]` 打印的原因处理，处理后重跑脚本，不要绕过门禁手工打包：

- 无法解析的属性导入 → 在 `build.spec` 的 `EXTRA_PROJECT_MODULES` 登记模块名（登记的模块连同祖先包一起进包）。
- 「PYZ 项目模块与可达集合不相等」→ 多出：`build.spec` 的排除清单被手改，恢复为按 `build_reach` 的结果自动生成；缺少：新模块没进包，按提示的模块名排查导入写法（动态导入要用字面量完整模块名）。
- 「禁入的第三方顶层包出现在包内」→ 可达模块新增了对重型依赖的 import，按输出的包名找到引入点，用不到就不 import；确属 CLI 必需再评估禁入清单与体积上限。
- 体积超上限 → 输出列出压缩后占用最大的前 20 个顶层包，对照上一版定位新增的大依赖。
- `self-check` 失败 → 输出里有导入失败的模块与错误信息，说明该模块依赖的包没进包，修正后重跑。

只改 Electron 壳、CLI 源码没动时，可以用已有的 `dist/association-cli.exe` 执行 `npm run package:win` 只重打安装包（见「坑 1.5」）。

## 0. ⚠️ 上线前必读（两个已知坑，必须先处理）

周一上门前，请务必确认下面两件事，否则客户当场会卡住：

### 坑 1：GUI 激活页的「服务端地址」默认值是测试环境（已修复，但旧 exe 仍带坑）

客户端激活界面有一个「服务端地址」输入框。**源码默认值原先是** `https://agent2.aidingyi.cn`（测试环境），生产应是 `https://agent.aidingyi.cn`（没有 `2`）。

- 代码位置：`clients/association-client/src/index.html:32`
- **已于 2026-08-09 修正**：`index.html:32` 默认值已改为 `https://agent.aidingyi.cn`（生产）。用修正后的代码**重新打包**出的 exe，客户看到的就是正确地址，无需手改。

⚠️ **关键**：修正前打的旧 exe（例如 2026-08-09 08:14 那版）仍带测试地址。客户用生产激活码在这种旧 exe 上激活会直接失败（测试服务器找不到该激活码 → 404）。**交付前必须用修正后的代码重新打包**（见第 0.3 节），或在现场盯着客户把输入框里的 `agent2` 改成 `agent`。

> CLI 本身的默认值一直是对的（`clients/association-client-cli/runtime/config.py:78` 默认 `https://agent.aidingyi.cn`），问题只在 GUI 这一层。

### 坑 1.5：重新打包的正确命令（只改了 GUI，不用重打 CLI）

本次只改了 Electron 渲染层 `index.html`，CLI exe（`association-cli.exe`）没动，所以**不用跑 PyInstaller**，只重打 GUI 安装包即可（几分钟）：

```bash
cd clients/association-client
npm run build              # tsc + copy-renderer.mjs：把改过的 src/ 重新生成 dist/
node scripts/package-win.mjs   # electron-builder 重新出 release/AssociationClient-1.0.0-win-x64.exe
```

或直接 `npm run package:win`（等价于 typecheck + build + package-win.mjs）。打完确认 `release/AssociationClient-1.0.0-win-x64.exe` 的修改时间已更新即可。

### 坑 2：后台没有「生成激活码」的网页界面

目前**激活码只能通过后台 API 生成，管理后台网页里没有这个入口**（设计文档里规划过 `ClientActivationManager.vue`，但还没开发）。所以运营必须在上门**之前**，用 `curl` / Postman 调接口把激活码先生成出来，带到现场。详见第 5 节。

---

## 1. 产品架构（先搞清楚客户装的是什么）

这是一个**两层结构**的桌面应用：

```
AssociationClient-win-x64.exe（NSIS 安装包，1.3.2 起约 162MB，之前约 259MB）
  ├─ Electron GUI「协会信息收集助手」（用户双击的入口）
  └─ resources/cli/association-cli.exe（PyInstaller 打的命令行，1.3.2 起约 63.5MB，业务逻辑全在这）
       └─ Python 解释器已打包进 exe 内，客户机器无需装 Python
```

- 客户**只双击「协会信息收集助手」快捷方式**，不碰命令行。
- GUI 启动后，内部 spawn `association-cli.exe` 跑采集，解析它的进度日志显示在界面上。
- 所有「重活」（联网搜索、官网抓取、手机号 RPA 取证、OCR、LLM 证据判断）都在 CLI 内完成，**搜索与算力走服务端**，客户机器只是个执行终端。

安装包是标准 NSIS 安装程序：非一键安装、按用户安装（不要管理员）、可自选安装目录、自动创建桌面 + 开始菜单快捷方式。

---

## 2. 客户端依赖环境

### 2.1 硬性依赖（系统层，安装包不含）

| 依赖 | 是否自带 | 说明 |
|------|---------|------|
| **Windows 10 / 11 x64** | — | 安装包只出 x64；不支持 32 位 / ARM |
| **Windows PowerShell 5.1** | Win10/11 自带 | 微信 RPA 和机器指纹采集都调 `powershell.exe`（不是 PowerShell 7 / `pwsh`），系统自带即可 |
| **.NET Framework 4.x** | Win10/11 自带 | 微信 RPA 用 UIAutomation + WPF 程序集，依赖 .NET Framework，系统自带 |
| **Visual C++ 运行库（VC++ Redistributable）** | 需确认 | Electron/Chromium DLL 的常规依赖，多数 Win 机器已具备；若启动报缺 DLL，补装 VC++ 2015-2022 x64 |
| **网络能访问 `https://agent.aidingyi.cn`** | — | 激活、LLM 代理、联网搜索、OCR 代理都要联网到生产服务端；客户内网若有白名单需放行 |

### 2.2 业务依赖（采集功能要用的外部软件，安装包不含）

| 依赖 | 用途 | 关键要求 |
|------|------|---------|
| **个人微信 PC 版 4.0+** | 搜一搜 RPA 取证手机号 | 必须是**个人微信**（`...\Tencent\Weixin\Weixin.exe`），**不是企业微信**；旧版 `Tencent\WeChat\WeChat.exe` 路径会被拒绝；**必须已登录**，停在聊天列表页 |
| **浏览器**：Google Chrome 或 Microsoft Edge | 协会官网抓取，复用协会客户端自己启动的常驻浏览器（调试端口 **9333**，与 BOSS 简历助手的 9222 互不影响）。1.3.0 起第 1 步的基础信息与官网网址改由服务端联网搜索获取，不再用浏览器 | 见 2.3。两者都没有时客户端报 `BROWSER_NOT_FOUND` 并停止，不会继续运行 |

### 2.3 浏览器（Chrome 或 Edge，有一个即可，不需要 Python）

CLI 启动采集时会启动一个开了调试端口的浏览器（端口 **9333**），官网抓取连这个浏览器。**查找顺序**（代码：`runtime/collector_browser.py:_chrome_candidates`）：

1. 系统 Google Chrome：默认安装路径，或注册表 `App Paths\chrome.exe` 登记的路径。
2. 系统 Microsoft Edge：Windows 10/11 自带，默认路径或注册表 `App Paths\msedge.exe`。
3. Playwright 自带 Chromium（`%LOCALAPPDATA%\ms-playwright\chromium-*`），一般只有开发机才有。

三者都找不到时，批次立即停止并提示「未找到可用的浏览器」，不会带着缺失的步骤继续运行。**客户机器只要有 Chrome 或 Edge 其中一个即可，不需要装 Python。**

> HTTPS 优先：1.2.2 起启动浏览器时会关闭 Chrome / Edge 的「HTTPS 优先」自动升级。不关闭时，只有 http 的协会官网会被浏览器自动改写成 https 并拦截，日志里是 `ERR_BLOCKED_BY_CLIENT`（1.2.1 及更早版本在新版 Chrome 上有此问题，50 家清单里 9 家受影响）。

> 端口说明：1.2.1 及更早版本用的是 9222，与 BOSS 简历助手的调试浏览器同端口；两个产品在同一台机器上运行时，协会客户端会借用对方的浏览器，采集时还会拦截该浏览器里其他标签页的部分请求。1.2.2 起改用 9333。升级后第一次运行会新开一个协会客户端专用的浏览器窗口，属正常现象，采集结束后它会保留，下次直接复用。

> 服务端版本要求：1.3.0 起第 1 步改走服务端联网搜索接口 `POST /api/client/v1/web-search`（DeepSeek Search，每次固定 0.2 积分），**服务端要先升级到包含该接口的版本**。服务端未升级时客户端第 1 步退回不联网直出（经常拿不到官网，第 2 步随之跳过），本机日志里有 `WEB_SEARCH_HTTP_404`。1.2.2 及更早的客户端连新服务端不受影响。

### 2.4 不需要的依赖（别给客户多装）

| 不需要 | 原因 |
|--------|------|
| Python 3.11+ | CLI exe 内已打包解释器；浏览器用系统的 Chrome 或 Edge，任何情况下都不需要系统 Python |
| Tesseract / traineddata | 协会客户端不用本地 OCR；OCR 走服务端 PaddleOCR 代理（`/api/client/v1/ocr/parse`）。`boss-resume-assistant` 里的 `chi_sim.traineddata` 是**另一个产品**的，与本客户端无关 |
| 本地大模型 API Key | 联网搜索与 LLM 调用都走服务端代理，用租户积分计费，客户机器无需任何 key |

---

## 3. 客户端安装与配置（客户机器上的操作步骤）

> 建议顺序：先装系统依赖 → 再装微信/Chrome 并登录 → 最后装客户端并激活。

### 步骤 1：安装主程序

1. 双击 `AssociationClient-1.0.0-win-x64.exe`。
2. 按提示选安装目录（默认即可）、下一步直到完成。
3. 桌面 / 开始菜单会出现「协会信息收集助手」快捷方式。

### 步骤 2：安装并登录外部软件

1. **确认机器上有 Google Chrome 或 Microsoft Edge**（Windows 10/11 自带 Edge，一般无需另装）。
2. **安装个人微信 PC 版 4.0+**，用客户的微信扫码登录，**停在聊天列表页**（不要停在某个聊天会话里，也不要停在搜一搜页）。

> 客户机器既没有 Chrome 也没有 Edge 时，安装 Google Chrome 或 Microsoft Edge 任一即可。旧手册里的 `install-playwright.cmd` 路线（需要 Python）已不再需要。

### 步骤 3：启动客户端并激活

1. 双击「协会信息收集助手」。
2. 首次启动进入激活页，填三项：
   - **激活码**：填运营预先生成的 `AC-XXXXXXXXXXXX`（见第 5 节）。
   - **服务端地址**：⚠️ **务必把默认的 `https://agent2.aidingyi.cn` 改成 `https://agent.aidingyi.cn`**（删掉 `2`）。这是第 0 节强调的坑 1。
   - **客户端名称（可选）**：建议填一个能区分的，如「中国黄金协会-前台电脑」，方便后台识别。
3. 点「激活」。成功后会显示积分余额，并进入采集页。

> 激活成功后，凭证会写在本机两个位置（见第 8 节）。换电脑需要重新激活（见 FAQ）。

### 步骤 4：开始采集（使用注意）

1. 在输入框填协会名称（每行一个，或上传 CSV/Excel）。
2. 点「开始收集」。采集会自动跑完「联网搜索基础信息与官网 → 官网按目标采集 → 微信搜一搜取证 → LLM 证据判断 → 导出 Excel」全流程。
3. **采集期间必须做到**（这是硬性要求，违反会中断）：
   - **全程不要动鼠标和键盘**，把机器当作「正在干活，勿扰」。微信搜一搜 RPA 要求严格的前台焦点，任何其他窗口抢焦点都会触发 `FOREGROUND_LOST`：发生在搜姓名时会自动重试，发生在检索手机号时会中止整批。中止后界面会把未处理的协会标为「已停止」并回填输入框（1.2.1 起），直接再点「开始收集」补跑。
   - **微信窗口保持前台、不要最小化**。
   - **不要锁屏、不要断开远程桌面**（RDP 断开会丢前台焦点）。
   - 显示缩放 150% / 双屏都支持；不要设低于 100% 或极端缩放。
4. 完成后下载生成的 `.xlsx`。

---

## 4. 后台为租户设置激活码（运营操作，上门前完成）

> 全程需要**平台管理员（platform_admin）**账号。激活码生成**没有网页界面**，必须调 API。

### 4.1 整体流程

```
登录平台管理员（拿 token）
   → 确认/创建租户（拿到 tenant_id）
   → 给租户充值积分（credit_balance 必须 > 0，否则采集会报 NO_CREDIT）
   → 生成激活码（拿到 AC-XXXX，仅此一次重点保存）
   → 把激活码带给客户上门
```

### 4.2 取得管理员 token

所有后台管理接口都用 `Authorization: Bearer <token>` 鉴权（代码：`src/saas/api/tenant_auth.py:get_current_admin`）。最稳的拿 token 方式：用平台管理员账号登录管理后台网页，F12 打开 DevTools → Network → 随便点一个管理请求 → 复制请求头里的 `Authorization: Bearer xxx`。下面 curl 里统一用 `$TOKEN` 表示。

> 也可以调 `POST /api/saas/auth/password_login` 登录拿 token，但响应字段以实际返回为准，建议直接从网页 DevTools 复制，避免字段名歧义。

### 4.3 一步到位的 curl 序列

把下面变量改成你的值，依次执行（Windows PowerShell 里 `$TOKEN` 等变量先 `$TOKEN = "xxx"` 赋值；或用 Postman）。

```bash
# ---- 变量 ----
TOKEN="<平台管理员的 Bearer token>"
SERVER="https://agent.aidingyi.cn"
TENANT_ID="<目标租户的 tenant_id>"   # 若还没有，先走 4.4 创建

# ① 确认租户存在 + 看 tenant_id
curl -s "$SERVER/api/saas/tenants/list_tenants" \
  -H "Authorization: Bearer $TOKEN" | python -m json.tool

# ② 给租户充值积分（platform_admin only；amount_yuan 元，credits 积分）
#    客户端 LLM 调用按倍率消耗租户积分（倍率见 src/db/client_binding_db.py，默认 5x，
#    上线前请以代码实际值为准）。建议先充一笔够用的。
curl -s -X POST "$SERVER/api/saas/billing/recharges/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"tenant_id\":\"$TENANT_ID\",\"amount_yuan\":500,\"credits\":5000,\"remark\":\"协会客户端上线预充值\"}"

# ③ 生成激活码（明文 code 仅在本次返回，务必保存）
curl -s -X POST "$SERVER/api/saas/client-activations" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"tenant_id\":\"$TENANT_ID\",\"client_name\":\"客户-前台电脑\",\"max_uses\":1}"
#    返回示例：{"id":12,"code":"AC-AB3K9X7QMN2P","tenant_id":"...","status":"unused","max_uses":1,...}
```

> 接口定义：创建租户 `POST /api/saas/tenants/`、充值 `POST /api/saas/billing/recharges/`（`src/saas/api/billing_recharges.py`）、生成激活码 `POST /api/saas/client-activations`（`src/saas/api/client_activation_mgmt.py:47`）。

### 4.4 如果还没有租户

租户可以在管理后台「租户管理」网页里建（有界面），也可以调 API：

```bash
curl -s -X POST "$SERVER/api/saas/tenants/" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"company_name\":\"中国黄金协会\"}"
```

返回里的 `tenant_id` 就是后续充值、生成激活码要用的值。

### 4.5 激活码字段说明

| 字段 | 说明 |
|------|------|
| `code` | 形如 `AC-XXXXXXXXXXXX`（去混淆字母表，无 0/O/1/I/l）。**创建时明文返回，请立刻记下来** |
| `tenant_id` | 绑定的租户，**创建后不可改**；一个租户可生成多个激活码 |
| `max_uses` | 可激活次数，默认 `1`。默认值下激活一次就失效 |
| `expires_at` | 失效时间（ISO 8601），不传 = 永不过期 |
| `status` | `unused`（未用）→ `used`（已用）→ 可被 `disabled` |

**激活码丢了能找回吗？** 能。当前 MVP 明文存储，调 `GET /api/saas/client-activations/list?tenant_id=xxx` 会返回 `code` 字段（`client_activation_mgmt.py:103`）。所以万一忘了，登录后台查列表即可——但也因此，激活码要当敏感信息保管。

---

## 5. 服务端地址绑定（`https://agent.aidingyi.cn`）—— 解答疑问

**问：绑定到 `https://agent.aidingyi.cn` 是不是首次安装时配置？**

**答：不是「安装时」，而是「首次激活时」在 GUI 里填一次，之后自动记住。** 具体机制：

1. 客户首次启动客户端 → 激活页有三个输入框，其中「服务端地址」就是在这里填 `https://agent.aidingyi.cn`。
2. 点激活后，地址会**保存到本机配置文件**（`%APPDATA%\association-client\cli-config.json` 的 `server_url` 字段，以及 Electron 的 `client-config.json`），之后每次启动自动读取，客户不用再填。
3. **安装包本身不固化服务端地址，也没有安装期的配置步骤**——地址完全是运行时在激活页填入的。

⚠️ **最大的坑**：激活页输入框的默认值是测试地址 `https://agent2.aidingyi.cn`（见第 0 节坑 1）。**客户必须手动把 `2` 删掉**，或我们在打包前改掉这个默认值。上门时务必当面确认这一步。

**已激活后想改服务端地址怎么办？** 客户端目前没有「切换服务器」的界面按钮。两个办法：
- 简单：删掉配置文件后重新走激活流程（见第 7 节路径，删 `%APPDATA%\association-client\cli-config.json` 和 Electron 的 `client-config.json`，重启客户端会回到激活页）。
- 注意：改了服务器就要用**对应服务器生成的激活码**重新激活（生产码不能在测试服务器激活，反之亦然）。

---

## 6. 日常运维（补充）

| 场景 | 操作 |
|------|------|
| 查某租户的积分余额 | 后台「充值/计费」页，或 `GET /api/saas/billing/balance`（带 `X-Tenant-Id`） |
| 看激活码列表 / 找回 code | `GET /api/saas/client-activations/list?tenant_id=xxx` |
| 看哪些客户端已激活（绑定） | `GET /api/saas/client-bindings/list` |
| 把某台客户端踢下线 | `POST /api/saas/client-bindings/{binding_id}/disable` |
| 轮换（泄露的）access token | `POST /api/saas/client-bindings/{binding_id}/rotate-token`（新 token 仅返回一次） |
| 吊销某激活码关联的所有绑定 | `POST /api/saas/client-activations/{code_id}/revoke` |
| 禁用一个还没用的激活码 | `DELETE /api/saas/client-activations/{code_id}` |
| 客户要换电脑 | 见 FAQ「换电脑」 |

> 计费提醒：客户端每次 LLM 调用都消耗**绑定的那个租户**的积分（按倍率，默认 10 倍，以 `settings.client.credit_multiplier` 为准）。租户积分耗尽后采集会报 `NO_CREDIT` 中断。1.3.0 起每家协会另有联网搜索费用：每次固定 0.2 积分，常规 1 次，最多 3 次（共 0.6 积分），不乘倍率。所以**上门前务必确认租户已充值且余额充足**，并在长期使用中关注余额。

**积分明细里各段费用的名称**（客户端「积分明细」弹窗、管理后台「客户端运行日志」显示的 stage）：

| 名称 | 花在哪 | 计费方式 |
|------|--------|---------|
| 协会信息收集·联网搜索协会官网 | 第 1 步联网搜索协会官网 | 每次固定 0.2 积分 |
| 协会信息收集·官网内搜索领导页 | 限定官网域名内的定向搜索（找领导页） | 每次固定 0.2 积分 |
| 协会信息收集·提取协会基础信息 | 第 1 步从搜索结果解析地址、官网等基础字段 | 按用量 ×10 |
| 协会信息收集·官网首页导航选页 | 第 2 步 AI 从官网首页导航里选页面打开 | 按用量 ×10 |
| 协会信息收集·官网定向搜索后选页 | 第 2 步官网内定向搜索后 AI 再选页面 | 按用量 ×10 |
| 协会信息收集·提取官网页面信息 | 第 2 步从打开的官网页面抽取 16 字段 | 按用量 ×10 |
| 协会信息收集·提取官网领导名单 | 第 2 步从官网页面提取秘书长等负责人姓名 | 按用量 ×10 |
| 协会信息收集·官网逐层搜索领导页 | 第 2 步官网里逐层点击找领导页的 AI 选页 | 按用量 ×10 |
| 协会信息收集·微信搜一搜提取负责人姓名 | 第 3 步从微信搜一搜结果解析姓名 | 按用量 ×10 |
| 协会信息收集·微信搜一搜判断联系电话 | 第 4 步判断搜到的号码属于目标人 | 按用量 ×10 |

说明：模型调用的名称由**客户端**写入，升级客户端后才出现新名称（旧客户端仍记旧代码名）；联网搜索行的新名称与历史记录的可读对照由**服务端**在读取时完成，需要服务端先升级。第 4 步 judge 由 PowerShell 另起 `association-cli.exe llm-judge` 进程调用，1.3.1 起该进程把协会名随请求带上（此前这类流水没有协会名）。2026-12-22 之前的记录是 `search_profile`/`official_profile`/`wechat_search_leader`/`wechat_mobile` 四个代码名，服务端升级后显示为带「旧版」字样的可读名称（`search_profile` 是当时文心网页采集结果的解析），明细里旧数据的金额不变。

---

## 7. 客户机器上的数据与文件位置（排障用）

| 路径 | 内容 | 用途 |
|------|------|------|
| `%APPDATA%\association-client\cli-config.json` | 激活凭证（binding_id / access_token / tenant_id / server_url / machine_id） | CLI 凭证，明文 JSON。删掉=注销 |
| `%APPDATA%\协会信息收集助手\client-config.json` | GUI 侧凭证副本，access_token 经 Windows DPAPI 加密 | Electron 凭证 |
| `%APPDATA%\association-client\collector-chrome-profile\`（1.2.2 及更早为 `wenxin-chrome-profile`） | 官网采集用的独立 Chrome 用户目录 | 与客户日常 Chrome 隔离 |
| `%LOCALAPPDATA%\AidWorkAgent\wechat-souyisou-rpa\artifacts\` | 微信 RPA 取证结果（DPAPI 加密的 `.dpapi`） | 手机号证据留存 |
| `%TEMP%\wechat_diag.log` | 微信 RPA 诊断日志（已脱敏） | 排查搜一搜问题先看这里 |
| `%LOCALAPPDATA%\AidWorkAgent\association-client\logs\app.log` | CLI 运行日志：每家协会每一步的进度和失败原因 | 排查「某一步没执行」「官网没打开」先看这里 |
| 安装目录 `resources\cli\association-cli.exe` | 打包好的 CLI | 可单独命令行调用排障 |

机器指纹 `machine_id` = `sha256(主板序列号|CPU ID|磁盘序列号)[:32]`（Windows 用 PowerShell WMI 采集）。**当前 MVP 只采集不强制校验**，换硬件不会导致不可用；token 理论上可跨机器（如需硬件强绑定是 Phase 2 工作）。

---

## 8. 客户端出问题：排查与日志收集

> 现状：客户端**已自动上报遥测**（`start`/`log`/`error`/`complete` → 服务端 `/api/client/v1/logs`），并在本机写完整日志、GUI 一键导出诊断包。排查顺序：**先看后台遥测（不打扰客户）→ 不够再让客户导诊断包**。

### 8.1 排查顺序

1. **后台遥测（首选，不打扰客户）**：平台管理后台「客户端运行日志」(`/portal/client-logs`)，按租户/状态/阶段/时间筛，或点「🔍 近24h错误」。能看到每个 run 的 `run_start`/`run_complete`（含成功/失败计数、消耗积分）+ ERROR/WARNING 事件。
2. **客户本机完整日志**：`%LOCALAPPDATA%\AidWorkAgent\association-client\logs\app.log`（每次 run 的全事件，含联网搜索/官网/微信每一步，跨次保留、5MB 滚动）。
3. **微信 RPA 诊断**：`%TEMP%\wechat_diag.log`（搜一搜 INCONCLUSIVE/重试/judge 异常；跨所有 run 追加，按协会名+时间筛）。
4. **导出诊断包**：客户端顶栏「📦 诊断包」一键打包（见 8.3）。

### 8.2 各日志覆盖范围

| 来源 | 位置 | 覆盖范围 | 持久 |
|------|------|---------|------|
| **本地完整日志** | `%LOCALAPPDATA%\AidWorkAgent\association-client\logs\app.log` | 全部事件：联网搜索/官网/微信每步 progress + start/complete + log/error | ✅ 持久，5MB 滚动 |
| **服务端遥测** | 后台 `/portal/client-logs`（表 `client_usage_logs`） | start / log / error / complete（**不上报 progress**） | ✅ 服务端持久 |
| **微信诊断日志** | `%TEMP%\wechat_diag.log` | 搜一搜 INCONCLUSIVE/重试/list_judge/judge 异常 | ✅ 追加，跨 run 共用 |
| GUI 日志弹窗 | 「📋 查看日志」按钮 | 同 app.log 的事件流（内存） | ❌ 内存，关软件丢 |
| 微信取证产物 | `%LOCALAPPDATA%\AidWorkAgent\wechat-souyisou-rpa\artifacts\*.dpapi` | 每条取证结构化结果 | DPAPI 加密，远程无法解密 |

> ⚠️ **可观测性边界**：服务端遥测是 **run 级**（哪批、几个成功/失败、消耗多少）+ 错误事件；**per-协会 per-步骤的细节**（如「中国XX协会会长手机号未找到」、微信 INCONCLUSIVE 重试）只在**本地 app.log / wechat_diag.log** 里，不上报服务端（progress 不上报，控量）。所以运营在后台能发现「某客户这批 5/6 partial」，但要查「为什么 partial」仍需客户的诊断包。

### 8.3 导出诊断包（一键，发给客服）

客户端顶栏「📦 诊断包」按钮 → 选保存位置 → 生成 zip，内含：
- `app.log`（完整运行日志）、`wechat_diag.log`（微信诊断）、`gui-log.txt`（GUI 内存日志）
- `cli-config.json` / `client-config.json`（**access_token 已脱敏成 `***`**）
- `artifacts/`（微信取证产物，单文件≤2MB、总≤10MB 裁剪）、`system_info.txt`（系统/版本信息）

打完自动打开所在文件夹，客户把 zip 发给客服即可，无需手动找文件。

### 8.4 运营侧自检（不依赖客户）

- **客户端运行日志**：后台 `/portal/client-logs`（API `GET /api/saas/client-usage-logs/list`、`/recent-errors`，platform_admin 鉴权）。
- **激活/绑定状态**：`GET /api/saas/client-bindings/list`。
- **积分消耗**：`GET /api/saas/billing/balance`（带 `X-Tenant-Id`）。
- **服务端 LLM 代理 trace**：客户端 LLM 请求走 `/api/client/v1/llm/chat`，凭 binding_id + 时间在日志库 `obs_spans` 查。

---

## 9. 常见问题 FAQ

**Q：采集跑到一半停了，日志里有 `FOREGROUND_LOST`？**
A：微信搜一搜 RPA 要求严格前台焦点。采集期间不要动鼠标键盘、不要切窗口、不要锁屏、不要断 RDP。微信窗口要保持前台、不能最小化。重新开始这批即可。

**Q：一点「开始收集」就提示「未找到可用的浏览器」（`BROWSER_NOT_FOUND`）？**
A：机器上既没有 Google Chrome 也没有 Microsoft Edge。安装其中任意一个后重新运行。

**Q：提示「浏览器已启动但调试端口未就绪」（`BROWSER_NOT_READY`；1.2.2 及更早版本为 `WENXIN_BROWSER_NOT_READY`）？**
A：9333 端口被其他程序占用，或系统策略禁用了浏览器调试。关闭本工具后重试，仍不行就重启电脑。

**Q：某一家协会没有打开官网？**
A：打开 `%LOCALAPPDATA%\AidWorkAgent\association-client\logs\app.log`，找这家协会的第 2 步：
- 「【2/4】跳过官网采集（未获取到官网URL）」：第 1 步没从搜索结果里确定官网网址（搜索不可用见下一条），第 2 步没有执行；
- 「【2/4】官网采集失败（网址）：原因」：执行了但没采到。原因里的 `ERR_CONNECTION_*`、`Timeout`、`Server error` 多为对方网站或网络问题；`ERR_BLOCKED_BY_CLIENT` 且网址是 `http://` 开头，说明用的是 1.2.1 或更早版本，升级到 1.2.2；
- 两种都没有：批次在更早的位置就结束了，看日志末尾的 `error` 事件。

**Q：日志里有 `WEB_SEARCH_HTTP_404` 或 `web_search_unavailable`？**
A：1.3.0 起第 1 步走服务端联网搜索接口 `POST /api/client/v1/web-search`。404 表示服务端还是旧版，需要先升级服务端；其他原因码（`timeout`、`http_5xx` 等）表示搜索服务暂时不可用。两种情况客户端都退回不联网直出，后续步骤照常，但官网网址经常拿不到、第 2 步会跳过。搜索失败不扣积分。

**Q：客户要换电脑怎么办？**
A：激活码默认 `max_uses=1`，激活一次就失效。换电脑需要**后台为同一租户重新生成一个激活码**（第 4.3 步 ③），在新电脑上重新激活。旧机器若要停用，可调 `POST /api/saas/client-bindings/{binding_id}/disable` 踢下线。

**Q：客户激活时报「积分不足 / NO_CREDIT」？**
A：租户没充值或已耗尽。后台给该租户充值（第 4.3 步 ②）后重试。客户端的 LLM 调用是按倍率扣租户积分的。

**Q：搜索某些协会的详情页结果为 `inconclusive`？**
A：当前版本 OCR（用于微信结果里图片/PDF 详情页）**已临时屏蔽**（`wechat-souyisou.ps1` 中 `$ocrEnabled = $false`，因服务端 PaddleOCR 云 API 未配置）。这类图片类详情页暂时给不出手机号，属于已知限制。

**Q：激活页连不上服务器？**
A：① 确认服务端地址填的是 `https://agent.aidingyi.cn`（不是 agent2）；② 客户内网是否需要放行该域名；③ 服务端是否正常运行（`/api/client/v1/*` 端点是否可达）。

---

## 10. 上门交付清单（给客户带的东西）

- [ ] `AssociationClient-1.0.0-win-x64.exe` 安装包（U 盘 / 网盘）
- [ ] **已为该客户租户生成好的激活码** `AC-XXXXXXXXXXXX`（上门前在后台生成，记下来）
- [ ] 确认该租户**已充值且积分充足**
- [ ] Google Chrome 或 Edge 安装包（备用，客户机器两者都没有时用）
- [ ] 微信 PC 版安装包（备用）
- [ ] 本手册（重点看第 0 节两个坑 + 第 3.4 节使用注意）

---

## 附：相关代码索引

| 模块 | 文件 |
|------|------|
| 打包脚本 | `clients/association-client/scripts/package-win.mjs`、`clients/association-client/electron-builder.yml` |
| CLI 入口 | `clients/association-client-cli/main.py` |
| 服务端地址解析 | `clients/association-client-cli/runtime/config.py:71` |
| GUI 激活页默认地址（坑 1） | `clients/association-client/src/index.html:32` |
| 浏览器探测与启动（系统 Chrome → Edge → Playwright Chromium） | `clients/association-client-cli/runtime/collector_browser.py` |
| 联网搜索代理端点（固定 0.2 积分/次） | `src/api/client_routes.py`（`POST /api/client/v1/web-search`） |
| 官网目标导向采集（LLM 选页 + 定向搜索） | `src/services/official_site_browser_collector.py`（`collect_official_pages_goal_directed_with_browser_driver`） |
| 调试端口常量（9333） | `src/services/association_browser_endpoint.py` |
| 客户端激活接口 | `src/api/client_routes.py:87` |
| 激活码生成 / 管理 API | `src/saas/api/client_activation_mgmt.py` |
| 充值 API | `src/saas/api/billing_recharges.py` |
| 积分计费倍率 | `src/db/client_binding_db.py`（`_client_credit_multiplier`） |
| 客户端 token 校验 | `src/api/client_auth.py:31` |
| 微信诊断日志写入 | `clients/association-client-cli/scripts/wechat-souyisou.ps1`（多处 `Add-Content`）+ `main.py:339` |
| GUI 日志弹窗（内存） | `clients/association-client/src/index.html:88`（查看日志按钮）、`src/app.js:348`（appendLog） |
| 日志上报接口（客户端未接通） | `src/api/client_routes.py:301` |
| 设计文档 | `docs/tools/association-client-design.md` |
