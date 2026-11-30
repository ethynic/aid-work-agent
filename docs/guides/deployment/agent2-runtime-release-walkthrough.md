# agent2 Runtime 与插件发布教程

在 Windows 构建机把已确认的源码打包，再把交付目录发布到 agent2 的 `acceptance` 验收通道。日常操作用两个脚本。构建完成后只需把交付目录交给发布脚本。

## 1. 确认本次要发布的内容

- 确认可发的 Git 提交 SHA 和本次组件版本。Runtime 2.0 修复只提高第三位，例如 `2.0.1` → `2.0.2`。内容变更时使用新版本。
- 使用已配好构建依赖、插件签名和 SSH 的 Windows 发布机。给 Runtime 出包时使用同一 agent2 验收发行公钥；发行私钥保留在发布机上。换机按[打包手册](runtime-boss-release-guide.md#2-构建机条件)恢复环境。
- 发布签名复用 Windows 上 Ubuntu-22.04 的 Docker Engine 和本地 `aid-agent-api:latest` 镜像。新机器按[本地镜像准备说明](../development/local-dev-environments.md#首次初始化)准备镜像。

## 2. 在 Windows 打包

在仓库根目录打开 PowerShell。以下示例同时打包 Runtime `2.0.2` 和企业微信 `1.3.2`，先替换 `-SourceRef` 后的值，再执行。

```powershell
.\clients\agent-desktop\scripts\release-batch.ps1 -Component RuntimeWecom -Profile acceptance -SourceRef '填入已核对的提交SHA' -RuntimeVersion 2.0.2 -WecomVersion 1.3.2 -ReleasePublicKeyFile "$env:LOCALAPPDATA\AidWorkBuild\release-channels\agent2-acceptance\runtime-release-public-key.json" -Plan
```

核对组件、版本和输出位置后，去掉 `-Plan` 执行同一行。需要单独出包时改用 `Runtime`、`Wecom` 或 `Boss`，只传对应版本参数。只有包含 Runtime 的批次才传 `-ReleasePublicKeyFile`。非默认构建机路径可通过 `-Signer` 和 `-LocaldbPythonDirectory` 指定。 [统一打包手册](runtime-boss-release-guide.md)

出现 `ALL DONE` 后，复制脚本显示的「交付目录」。默认位于「下载 → AID-Work-Releases」。归档这个目录及其中的验包记录，发布直接使用该目录内的安装器、清单与插件包。

## 3. 发布到 agent2

如果本批还包含服务端代码，先确认 `origin/master` 已包含获准上线的改动，再在 agent2 上以 `ubuntu` 执行 `bash /var/www/agent2/deploy/agent2_update.sh`。只更新安装器或插件时，直接执行以下步骤。

替换下方路径为上一步的实际交付目录。如果分别打了两个批次，可向 `-Artifacts` 传入以逗号分隔的目录。

```powershell
.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Artifacts 'C:\交付\本次批次目录' -Plan
```

`-Plan` 在本机预览操作。核对后去掉 `-Plan`，执行同一行发布。脚本沿用 agent2 的现有试点范围，自动签名、上传和校验，最后切换生效的索引。以脚本报告的激活结果为准。仅发布一个组件时，原有其他组件仍可用。

现有单租户通道会自动选中该租户。有多个租户时加 `-TenantId '已核对租户ID'`。使用独立 SSH 密钥或非默认发行签名文件时，可分别传 `-IdentityFile` 和 `-SigningKey`。

## 4. 验收发布

1. 打开已配对到 agent2、且内置验收公钥的试点 Runtime。
2. 在「插件中心」刷新，核对新插件或新版本。首次安装由使用者确认；已有插件开启自动升级后，确认安装成功并保留原启用状态。
3. 如发布了 Runtime，在「设置」核对更新提示。验收通道可下载并校验安装器，安装由使用者确认。

发布脚本提示服务端少了制品挂载时，在获准部署后用含挂载修复的常规 agent2 发布脚本恢复，再执行第 3 步。 [agent2 部署脚本](../../../deploy/agent2_update.sh) · [挂载验证记录](../../plans/plan-runtime-console-updates.md#phase-5c-agent2-发布重建保留制品挂载)

## 5. 维护插件中心和 Runtime 更新

| 操作 | 怎么做 |
| --- | --- |
| 上架插件或发布补丁 | 打包所需组件，把本次交付目录传给第 3 步。旧版本继续留在目录，需下架时显式撤回。 |
| 续期 | 从仓库根目录运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Renew`。默认有效期七天。 |
| 调整试点设备 | 续期时加 `-DeviceIds '设备ID1','设备ID2'`，列出全部仍获准的设备。 |
| 撤回企微 `1.3.2` | 运行 `.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Withdraw 'ai.aidwork.wecom@1.3.2'`。客户端对该版本的在线下载随索引撤回，已安装版本保留。 |

续期与撤回也可先加 `-Plan`。新环境启用分发、发行密钥轮换和下载路由配置由管理员处理。日常发布沿用现有验收环境。 [分发契约](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)
