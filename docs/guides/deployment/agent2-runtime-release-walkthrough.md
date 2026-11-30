# agent2 Runtime 与插件发布教程

在 Windows 构建机的仓库根目录切到已核对的发行提交。agent2 使用 `acceptance` 通道，构建机需配置插件签名、发行密钥和 SSH。发布签名复用本机 Ubuntu-22.04 下的 Docker Engine 与 `aid-agent-api:latest`。 [构建机条件](runtime-boss-release-guide.md#2-构建机条件) · [本地镜像准备](../development/local-dev-environments.md#首次初始化)

首次发布插件前在仓库根运行一次 `npm.cmd --prefix clients/runtime-plugin-packaging ci --ignore-scripts`，为本机发布器准备验签依赖。

## 1. 打包并上架一个组件

按[版本打包日志](runtime-boss-release-guide.md#版本打包日志)准备本次版本和更新内容，复制本次要发的一条命令。Runtime 显式填写本次版本，插件默认读取所选 Git 源码中的版本。

```powershell
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Runtime -RuntimeVersion 2.0.4 -PublishTo agent2
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Boss -PublishTo agent2
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Wecom -PublishTo agent2
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Weixin -PublishTo agent2
powershell.exe -NoProfile -File clients/agent-desktop/scripts/release-batch.ps1 -Component Browser -PublishTo agent2
```

命令可加 `-Plan` 预览。只需本地打包时，去掉 `-PublishTo agent2`。给 agent2 预先构建 Runtime 时，用 `-ReleasePublicKeyFile "$env:LOCALAPPDATA\AidWorkBuild\release-channels\agent2-acceptance\runtime-release-public-key.json"` 内置该通道的公钥。配置位于其他目录时按实际路径传入。 [统一打包手册](runtime-boss-release-guide.md)

发布只读取本轮已验证的交付目录。输出 `activated` 后核对 `sequence` 和 `versions`，按交付批次的 `builtAt` 补记打包时间。已有版本变动时遵循不可复用约束，重发同一版本沿用已验的原批次。

## 2. 批量上架或补发

先各自出包，再将脚本打印的具体「交付目录」交给发布器。多个独立批次以逗号分隔，一次激活索引。发布失败后也可使用本地保留的那个批次补发。

```powershell
.\clients\agent-desktop\scripts\publish-agent2-runtime-release.ps1 -Artifacts 'C:\交付\runtime\版本\本次批次','C:\交付\boss\版本\本次批次'
```

可加 `-Plan` 预览。SSH 需要单独身份文件时，打包并发布用 `-PublishIdentityFile`，直接发布用 `-IdentityFile`。单独发布还支持 `-TenantId` 和 `-SigningKey`。已挂载制品目录的 agent2 发布只更新制品和索引，API 无需重启。

## 3. 在 Runtime 验收

1. 打开已配对到 agent2 且内置验收公钥的试点 Runtime。刷新「插件中心」核对目录和版本，或在「设置 → 自动升级」开启已安装插件的自动升级。
2. 在「设置 → 自动升级」检查 Runtime 更新，下载、校验完成后由使用者确认运行安装器。

## 4. 维护现有发布

- 用 `publish-agent2-runtime-release.ps1 -Renew` 续期，默认七天。
- 续期时加 `-DeviceIds '设备ID1','设备ID2'` 可替换试点设备名单。
- 用 `-Withdraw 'ai.aidwork.wecom@1.3.2'` 撤回指定制品的在线发布。现有安装可继续运行。 [分发契约](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)
