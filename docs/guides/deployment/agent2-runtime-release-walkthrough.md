# agent2 Runtime 与插件发布教程

在 Windows 构建机用一条命令打包、验包，并把本次交付发布到 agent2 的 `acceptance` 验收通道。

## 1. 确认本次要发布的内容

- 切到本次要发布的分支，同步并确认它包含本次改动。脚本默认读取当前检出的提交（`HEAD`）。Runtime 2.0 修复只提高第三位，例如 `2.0.1` → `2.0.2`。
- 使用已配好构建依赖、插件签名和 SSH 的 Windows 发布机。脚本默认从 `%LOCALAPPDATA%\AidWorkBuild\release-channels\agent2-acceptance` 使用发行密钥配置。私钥留在发布机。如果公钥存放在其他位置，可用 `-ReleasePublicKeyFile` 指向同一 agent2 验收公钥。 [统一打包手册](runtime-boss-release-guide.md#2-构建机条件)
- 发布签名复用 Windows 上 Ubuntu-22.04 的 Docker Engine 和本地 `aid-agent-api:latest` 镜像。新机器按[本地镜像准备说明](../development/local-dev-environments.md#首次初始化)准备镜像。

## 2. 在 Windows 打包并发布

在仓库根目录打开 PowerShell。以下示例打包 Runtime 和四个插件。执行时按本次发布调整版本号。

```powershell
.\clients\agent-desktop\scripts\release-batch.ps1 -Component All -RuntimeVersion 2.0.2 -BossVersion 1.0.3 -WecomVersion 1.3.2 -WeixinVersion 0.1.9 -BrowserVersion 0.1.1 -PublishTo agent2
```

可先加 `-Plan` 预览。省略 `-PublishTo` 时只生成本地交付物。单独出包时改用 `Runtime`、`Boss`、`Wecom`、`Weixin` 或 `Browser`，只传对应版本参数。SSH 使用单独的身份文件时，加 `-PublishIdentityFile 'C:\路径\SSH 身份文件'`。

组件、交付 ZIP 和摘要全部校验成功后，脚本自动发布本次批次。看到 `activated` 时，核对输出中的索引序号和版本。组合批次保存在「下载 → AID-Work-Releases → combined」，批次内按组件分目录。单件批次归入对应组件目录。`build-info.json` 的 `baseCommit` 记录实际源码提交。

## 3. 验收发布

1. 打开已配对到 agent2、且内置验收公钥的试点 Runtime。
2. 在「插件中心」刷新，核对新插件或新版本。首次安装由使用者确认；已有插件开启自动升级后，确认安装成功并保留原启用状态。
3. 如发布了 Runtime，在「设置」核对更新提示。验收通道可下载并校验安装器，安装由使用者确认。

制品目录已只读挂载时，发布只更新宿主制品和签名索引，API 无需重启。服务端代码部署或制品挂载恢复，沿用常规 agent2 部署流程。 [agent2 部署脚本](../../../deploy/agent2_update.sh) · [全组件验收记录](../../plans/plan-runtime-console-updates.md#phase-5f-windows-交付目录整理与全组件发布)

## 4. 补发和维护

| 操作 | 怎么做 |
| --- | --- |
| 补发已有批次 | 先核对当前索引，再运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Artifacts 'C:\交付\本次批次目录'`。发布失败时本地交付物仍保留。需要指定租户、发行私钥或 SSH 身份时，分别加 `-TenantId`、`-SigningKey`、`-IdentityFile`。 |
| 续期 | 从仓库根目录运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Renew`。默认有效期七天。 |
| 调整试点设备 | 续期时加 `-DeviceIds '设备ID1','设备ID2'`，列出全部仍获准的设备。 |
| 撤回企微 `1.3.2` | 运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Withdraw 'ai.aidwork.wecom@1.3.2'`。客户端对该版本的在线下载随索引撤回，已安装版本保留。 |

发布沿用现有试点范围，其他组件及旧版本继续留在目录。补发、续期与撤回也可先加 `-Plan`。 [分发契约](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)
