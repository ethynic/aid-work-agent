# Runtime 与插件统一打包手册

在 Windows 的仓库根目录运行 [release-batch.ps1](../../../clients/agent-desktop/scripts/release-batch.ps1)，每次显式选择一个组件。先加 `-Plan` 检查参数，去掉后构建。

## 1. 选组件与交付格式

| `-Component` | 批次中的安装制品 |
| --- | --- |
| `Runtime` | Windows x64 Runtime 安装器 `.exe` |
| `Boss` | `boss-<版本>.aidplugin.zip` |
| `Wecom` | `wecom-<版本>.aidplugin.zip` |
| `Weixin` | `weixin-<版本>.aidplugin.zip` |
| `Browser` | `browser-<版本>.aidplugin.zip` |
| `Zhaopin` | `zhaopin-<版本>.aidplugin.zip`，离线验收 |

## 2. 构建机条件

使用 Windows 10/11 x64、PowerShell 5.1、Git、Node/npm、Python 3 和系统 `tar.exe`。Runtime 监管程序使用 Windows .NET Framework 的 `csc.exe`。脚本准备并验证包内固定 Node 22.23.3 / win-x64 / ABI127，客户机直接安装成品。

企微便携 Python 取 `-LocaldbPythonDirectory` 指定目录、仓库中的 `clients/runtime-plugin-packaging/assets/localdb-python-final` 或 `%LOCALAPPDATA%\AidWorkBuild\assets\localdb-python-final`。新构建机从仓库根运行一次：

```powershell
python.exe clients/runtime-plugin-packaging/prepare-localdb.py --output "$env:LOCALAPPDATA\AidWorkBuild\assets\localdb-python-final" --cache "$env:LOCALAPPDATA\AidWorkBuild\assets\downloads"
```

准备脚本要求新输出目录，按锁文件验证资产及 SQLite、AES 和上海时区。其余组件无需此资产。

## 3. 出包前核对源码与版本

- 默认从当前检出的提交 `HEAD` 构建，使用 `-SourceRef` 可指定已核对的其他分支、标签或提交。脚本把 Git 源码归档到临时工作区，只叠加入口列出的打包文件，`build-info.json` 记录实际 `baseCommit`。
- Runtime 必须显式传入三段式稳定版本 `-RuntimeVersion`，例如 `2.0.4`。Runtime 2.0 修复线只递增补丁位。完整 Desktop、Runtime Host 和 Core 各自维护自己的版本。
- 插件默认读取归档源码中对应的 `package.json`。也可分别使用 `-BossVersion`、`-WecomVersion`、`-WeixinVersion`、`-BrowserVersion`、`-ZhaopinVersion` 覆盖所选插件版本。覆盖只写隔离副本，新内容发布时使用新版本。
- `-Plan` 不运行 Git 或 npm，不读取签名配置，不生成文件。未显式指定的插件版本及最终版本目录在实际构建时解析。

### 版本打包日志

Runtime 和各插件独立维护版本日志，按从新到旧排列。每次出新版本的验收或正式交付包，都在对应日志登记一条。

| 组件 | 打包日志 |
| --- | --- |
| Runtime | [Runtime 打包日志](release-logs/runtime.md) |
| BOSS 招聘 | [BOSS 招聘打包日志](release-logs/boss.md) |
| 企业微信 | [企业微信打包日志](release-logs/wecom.md) |
| 微信 | [微信打包日志](release-logs/weixin.md) |
| 浏览器 | [浏览器打包日志](release-logs/browser.md) |
| 智联招聘 | [智联招聘打包日志](release-logs/zhaopin.md) |

出包前写版本号和本版更新内容。验包通过后，按本批 `build-info.json` 的 `builtAt` 补记实际打包时间（含时区），并提交日志。内容写清用户能看到的变化、修复的问题或交付上的调整。同一版本只维护一条，补发沿用原批次记录。

## 4. 稳定签名者与公开信任

验收插件沿用已登记的稳定签名者。表中的项目路径以 Git 主工作区为准，从关联 worktree 打包也会查找主工作区。

| 组件 | 默认配置 | 替换路径参数 |
| --- | --- | --- |
| BOSS、企微 | `configs/runtime-plugin-signers/acceptance-cli-v1/signer.json` | `-Signer` |
| 微信 | `%LOCALAPPDATA%\AidWorkBuild\signers\acceptance-weixin-v1\signer.json` | `-WeixinSigner` |
| 浏览器 | `%LOCALAPPDATA%\AidWorkBuild\signers\acceptance-browser-v1\signer.json` | `-BrowserSigner` |
| 智联招聘 | `%LOCALAPPDATA%\AidWorkBuild\signers\acceptance-zhaopin-v1\signer.json` | `-ZhaopinSigner` |

将 BOSS、企微原有的 `acceptance-cli-v1` 签名配置及对应私钥一起放入项目约定目录，保留配置中私钥文件的相对路径。整个 `configs/runtime-plugin-signers/` 已由 Git 忽略，只留在构建机并继续使用构建账号的文件权限保护。项目路径缺少配置时，脚本兼容原 `%LOCALAPPDATA%\AidWorkBuild\signers\acceptance-cli-v1\signer.json`。显式指定的签名配置优先。

交付包保存公开根及报告。插件的默认发行 ID 根据组件与版本生成。 [验收根登记表](../../../configs/runtime-plugin-trust/acceptance-roots.json) · [公开根登记工具](../../../clients/runtime-plugin-packaging/register-publisher-trust.mjs)

验收 Runtime 默认不做 Windows 代码签名。正式本地打包使用 `-Profile production` 和 `-TrustRoots` 指定正式公开根，正式插件同时指定表中的签名参数。正式 Runtime 配置 Windows 代码签名，明确发行未签名版时可传 `-Unsigned`。

## 5. 常用出包命令

```powershell
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Runtime -RuntimeVersion 2.0.4
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Boss
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Wecom
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Weixin
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Browser
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Zhaopin
```

可在所选命令末尾加 `-Plan` 预览，或用 `-TargetRuntimeResources 'C:\Runtime\resources'` 为插件核验指定 Runtime。

## 6. 交付目录

默认输出在「下载 → AID-Work-Releases → 组件 → 版本」。每批的交付目录、`AID-Work-<组件>-<版本>-<时间>.zip` 和同名 `.zip.sha256` 并列。脚本输出本批完整路径，`-OutputDirectory` 可指定其他根目录。

## 7. 验包与证据

- 每个插件独立签名并验证清单和搬迁后的 version/doctor。BOSS 和智联另验证原生输入模块加载，企微核对便携 Python。
- 智联只走离线打包，验收签名限定 `ai.aidwork.zhaopin-recruiting`。验包时将 `-TargetRuntimeResources` 指向含该公钥的配套验收 Runtime 的 `resources`。旧版缺少公钥会拒绝智联插件，勿修改已安装的信任文件。验收使用 0.1.1，当前仅提供只读状态。未启动调试 Chrome 时允许已安装但诊断未就绪，须验证 Host 调用能保留 `CHROME_UNAVAILABLE` 和 `effect=none`。
- 插件可用 `-TargetRuntimeResources` 对目标 Runtime 验包。企微省略该参数时会尝试本机标准安装目录中的 Runtime。没有目标时记录 `not_run_no_target`。
- `build-info.json` 记录源码、版本和验证范围，组件报告保存详细结果。脚本验证独立 ZIP 内容和 SHA-256 后才交付。
- 安装、配对、真实业务调用和后台部署使用各自的验收记录。

## 8. 安装和升级说明

解开外层交付 ZIP，按其中的「先读我.md」操作。Runtime 批次中运行 `runtime/` 下的安装器。插件批次中在兼容 Runtime 的「插件」页导入原样的 `.aidplugin.zip`。覆盖安装沿用兼容配置和配对，已安装插件也会保留。

## 9. 在线制品发布

`-PublishTo agent2` 在单组件验包和交付校验通过后发布到验收通道。也可以用 `publish-agent2-runtime-release.ps1 -Artifacts` 将多个已验证的独立批次一次激活，需要重试时可传回原批次。 [agent2 发布教程](agent2-runtime-release-walkthrough.md)

手动为 agent2 构建 Runtime 时，`-ReleasePublicKeyFile` 指向该通道的公开发行密钥。签名索引、可信起点、产物摘要及服务端发布约定见[分发契约 v1](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)。完整 Desktop 与外部 MCP Host 的 BOSS 独立 npm CLI 各有自己的[构建入口](../../../clients/README.md#构建入口)。
