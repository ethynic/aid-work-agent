# agent2 Runtime 与插件发布教程

在 Windows 构建机独立打包 Runtime 和各插件，再把要上线的批次一次发布到 agent2 的 `acceptance` 验收通道。

## 1. 确认本次要发布的内容

- 切到本次要发布的分支，同步并确认它包含本次改动。脚本默认读取当前检出的提交（`HEAD`）。Runtime 2.0 修复只提高第三位，例如 `2.0.1` → `2.0.2`。
- 使用已配好构建依赖、插件签名和 SSH 的 Windows 发布机。脚本默认从 `%LOCALAPPDATA%\AidWorkBuild\release-channels\agent2-acceptance` 使用发行密钥配置。私钥留在发布机。如果公钥存放在其他位置，可用 `-ReleasePublicKeyFile` 指向同一 agent2 验收公钥。 [统一打包手册](runtime-boss-release-guide.md#2-构建机条件)
- 发布签名复用 Windows 上 Ubuntu-22.04 的 Docker Engine 和本地 `aid-agent-api:latest` 镜像。新机器按[本地镜像准备说明](../development/local-dev-environments.md#首次初始化)准备镜像。

## 2. 在 Windows 独立打包

在仓库根目录打开 PowerShell。每个组件单独运行一次 `release-batch.ps1`，按下面表格选择组件和版本参数。交付目录、独立 ZIP 和 `.zip.sha256` 会放到「下载 → AID-Work-Releases」下的 `<组件>/<版本>/`。

| 组件 | 打包选项 | 交付目录 |
| --- | --- | --- |
| Runtime | `-Component Runtime -RuntimeVersion 2.0.3` | `runtime/2.0.3/` |
| BOSS | `-Component Boss -BossVersion 1.0.4` | `boss/1.0.4/` |
| 企业微信 | `-Component Wecom -WecomVersion 1.3.4` | `wecom/1.3.4/` |
| 微信 | `-Component Weixin -WeixinVersion 0.1.10` | `weixin/0.1.10/` |
| 浏览器 | `-Component Browser -BrowserVersion 0.1.2` | `browser/0.1.2/` |

为 agent2 单独打 Runtime 时，传 `-ReleasePublicKeyFile "$env:LOCALAPPDATA\AidWorkBuild\release-channels\agent2-acceptance\runtime-release-public-key.json"`，以便客户端校验验收 Catalog。BOSS 和企微共用登记的签名者，构建机使用非默认位置时传 `-Signer`。企微便携 Python 使用非默认位置时加 `-LocaldbPythonDirectory`。各插件可传 `-TargetRuntimeResources` 验证目标 Runtime 的兼容性。 [统一打包手册](runtime-boss-release-guide.md)

可先加 `-Plan` 预览。打包成功后记录各次输出的「交付目录」。`build-info.json` 的 `baseCommit` 记录实际源码提交。只发一个组件时也可在它的打包命令上加 `-PublishTo agent2`，验包成功后立即上架。

## 3. 一次上架五个独立批次

将打包脚本输出的「交付目录」传给 `-Artifacts`，多个目录用逗号分隔。路径应指向版本目录内带时间的具体批次，例如 `wecom\1.3.4\AID-Work-WeCom-1.3.4-<时间>`。旧批次也可照原路径发布。SSH 需要单独身份文件时加 `-IdentityFile 'C:\路径\SSH 身份文件'`。以下命令可先带 `-Plan` 核对批次，去掉后执行发布。

```powershell
.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Artifacts 'C:\交付\runtime\版本\本次批次','C:\交付\boss\版本\本次批次','C:\交付\wecom\版本\本次批次','C:\交付\weixin\版本\本次批次','C:\交付\browser\版本\本次批次' -Plan
```

脚本沿用 agent2 原试点设备范围，校验五件制品并一次激活签名索引。看到 `activated` 时，核对输出中的 `sequence` 和 `versions`。发布保留原有组件版本，撤回走维护命令。

## 4. 在 Runtime 验收在线升级

1. 打开已配对到 agent2、且内置验收公钥的试点 Runtime。
2. 刷新「插件中心」，核对新插件或可升级版本。首次安装由使用者确认。「设置 → 自动升级」启用「自动升级已安装的插件」后，已安装的兼容插件可自动下载并安装新版本，保留原启用状态。
3. 在「设置 → 自动升级」点「检查更新」，或开启「自动检查并下载 Runtime 更新」。安装器下载校验完成后由使用者确认运行。

制品目录已只读挂载时，发布只更新宿主制品和签名索引，API 无需重启。服务端代码部署或制品挂载恢复，沿用常规 agent2 部署流程。 [agent2 部署脚本](../../../deploy/agent2_update.sh) · [全组件验收记录](../../plans/plan-runtime-console-updates.md#phase-5f-windows-交付目录整理与全组件发布)

## 5. 补发和维护

| 操作 | 怎么做 |
| --- | --- |
| 补发已有批次 | 先核对当前索引，再运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Artifacts 'C:\交付\本次批次目录'`。发布失败时本地交付物仍保留。需要指定租户、发行私钥或 SSH 身份时，分别加 `-TenantId`、`-SigningKey`、`-IdentityFile`。 |
| 续期 | 从仓库根目录运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Renew`。默认有效期七天。 |
| 调整试点设备 | 续期时加 `-DeviceIds '设备ID1','设备ID2'`，列出全部仍获准的设备。 |
| 撤回企微 `1.3.2` | 运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Withdraw 'ai.aidwork.wecom@1.3.2'`。客户端对该版本的在线下载随索引撤回，已安装版本保留。 |

发布沿用现有试点范围，其他组件及旧版本继续留在目录。补发、续期与撤回也可先加 `-Plan`。 [分发契约](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)
