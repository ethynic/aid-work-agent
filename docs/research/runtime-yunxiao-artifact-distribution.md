# Runtime 与插件制品托管和升级调研

2026-11-29，依据供应商公开文档、仓库现状与隔离实验。2.0.0 选择沿用本地 Windows 打包，复用现有企业服务的 HTTPS 与 Nginx，首版无需新增付费服务。

| 能力 | 核对结果 | 用途 |
| --- | --- | --- |
| 云效 Codeup 发行版 | 支持基于 Git 标签创建发行版并上传附件。每个发行版最多 10 个附件，单个附件小于 50 MB，代码库及组织还有累计上限。从本机缓存的 Runtime 1.7.0 Windows x64 验收交付 ZIP 读取到安装器 127,954,665 字节，已超出单附件上限。 | 关联标签和发行说明，可放合规的小附件。 [Codeup 发行版](https://help.aliyun.com/zh/yunxiao/user-guide/managing-releases/) |
| 云效 Packages 通用制品仓库 | 可按路径及版本托管文件，支持手动、CI/CD 和 API 上传下载，仓库可设私有或组织可见。Flow 可上传组织私有 Packages 或 OSS，Packages 不允许重复推送同一制品版本。 | 归档通过验包的 Runtime `.exe` 与插件 `.aidplugin.zip`。 [通用制品管理](https://help.aliyun.com/zh/yunxiao/user-guide/artifact-management-1) · [新建制品仓库](https://help.aliyun.com/zh/yunxiao/user-guide/create-repositories) · [Flow 上传](https://help.aliyun.com/zh/yunxiao/user-guide/dependency-and-artifact-management/) |
| Flow 流水线制品下载链接 | 官方流水线下载 OpenAPI 需要云效授权，返回临时链接（有效期一小时）。Packages 产物也可包含下载 URL，实际权限与有效期须在组织环境验证。Packages 另有用于上传下载的账号体系。 | 流水线产出记录可用于内部交付，客户升级由产品分发入口提供。 [Flow 临时下载地址](https://help.aliyun.com/zh/yunxiao/developer-reference/getpipelineartifacturl) · [Flow 制品元数据](https://help.aliyun.com/zh/yunxiao/user-guide/step-product-artifacts) · [Packages 账号管理](https://help.aliyun.com/zh/yunxiao/user-guide/account-management) |
| 云效基础版免费额度 | Packages 每组织 10 GiB 存储，Flow 公共构建集群每月 3,000 核分、并发 3。Flow 私有构建集群为高级版能力。未启用按量付费时，超出相应额度会受使用限制。 | 团队现用本机脚本，暂无已配置的 Flow 或 Packages，首版无需开通。 [云效计费说明](https://help.aliyun.com/zh/yunxiao/product-overview/billing-description/) · [套餐与计费调整](https://help.aliyun.com/zh/yunxiao/product-overview/package-and-billing-adjustment-announcement) |
| GitHub Releases | 每个附件小于 2 GiB，官方说明没有发行版总大小或带宽配额。私有附件下载需要通过 GitHub 授权。 | 如未来批准公开安装包且验证客户网络可达，可用独立公开发布仓库托管附件。私有模式需服务端代理授权，仍需维护分发入口。 [GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases) · [附件 API](https://docs.github.com/en/rest/releases/assets) |

## 1. 当前项目与组织的证据

`git ls-remote origin 'refs/heads/master' 'refs/heads/runtime-optimization' 'refs/tags/runtime*'` 退出码 `0`。Codeup 已存在 Runtime 标签 `runtime-v0.0.42` 与 `runtime1.0`。2026-11-29 核查时 Codeup 的 `runtime-optimization` 停在 `fe677996a`，本轮 GitHub 版 2.0.0 设计和串流分支为 `97badf9a7`。正式发布从已批准 SHA 出包，建立 Codeup 标签和发行说明前先同步并核对 SHA。团队确认现用项目脚本本地打包，未使用 Flow 或 Packages。控制台要求登录，未验证组织配额使用量，也未创建云资源。

部署指南显示现有企业服务由宿主机 Nginx 提供 HTTPS。设备 API 已有设备身份与授权入口，可用于后续分发接口。业务文件通用上传默认上限 20 MiB，128 MB 安装器由发布人员写入专用的版本目录。现有服务器的磁盘、上行及流量仍按原合同计量。串流调研记录主服务器出口为 5 Mbps。按该带宽估算，单台完整下载 128 MB 至少约 3.4 分钟，100 台合计约 12.8 GB，独占出口也约需 5.7 小时。实际发布前核对当前带宽与业务余量，先小批放量。 [生产部署指南](../guides/deployment/生产环境部署指南.md#7-nginx--tls) · [串流调研](runtime-screen-stream-feasibility-research.md) · [设备 API](../../src/local_tools/api.py) · [业务存储配置](../../src/config/settings.py)

## 2. 本地实物与下载实验

三个已有验收交付包的外层 `.zip.sha256` 重算一致，`SHA256SUMS.txt` 覆盖的 21 个内层文件逐一通过。现有 `verify-signature.mjs` 核对了两个插件的 Ed25519 签名、payload 大小和摘要及签名清单摘要。Windows `Get-AuthenticodeSignature` 核对 Runtime EXE，结果与打包清单一致。

| 独立制品 | 字节数 | SHA-256 前 12 位 | 验证结果 |
| --- | ---: | --- | --- |
| Runtime 1.7.0 Windows x64 验收 EXE | 127,954,665 | `b54ea7f43b8c` | EXE 与打包清单一致，Windows 签名为 `NotSigned` |
| BOSS 1.2.0 `.aidplugin.zip` | 5,398,221 | `c1775347d0e6` | 发布 ID `boss-1.2.0-boss`，已有发布者验签通过 |
| WeCom 1.3.0 `.aidplugin.zip` | 18,884,738 | `f56c7a116134` | 发布 ID `wecom-1.3.0-wecom`，已有发布者验签通过 |

`release-batch.ps1 -Plan` 的 `All`、`Runtime`、`Boss`、`Wecom` 均返回预期步骤，`node --test clients/agent-desktop/scripts/tests/release-batch.test.mjs` 为 8/8。`All` 包含三件构建、插件签名、目标 Runtime 校验和离线组合 ZIP。`-Plan` 验证参数与步骤。历史样本已包含独立安装器、插件 ZIP、摘要和真实来源版本，打包入口继续沿用。 [现有打包手册](../guides/deployment/runtime-boss-release-guide.md)

实际用 `release-batch.ps1 -Component Runtime -Profile acceptance -SourceRef 97badf9a7 -RuntimeVersion 2.0.0 -OutputDirectory <隔离目录>` 试包。Host 0.2.28、Core 0.2.25、桌面和采集页构建通过，固定 Node 为 22.23.3／ABI 127；现有 BOSS 1.2.0 与 WeCom 1.3.0 均以这份 Runtime 资源运行 `verify-plugin-runtime.mjs`，分别返回 `BOSS_TARGET_RUNTIME_PASS` 和 `WECOM_TARGET_RUNTIME_PASS`。这是目标资源的兼容验包，未导入或执行业务工具。

原样分支在 `makensis` 返回退出码 `1`，没有产出可交付的 2.0.0 安装包。串流分支的防火墙脚本预先为独立编译定义了 `APP_EXECUTABLE_FILENAME`，随后 electron-builder 26.15.3 的 `common.nsh` 再定义同名宏，报 `APP_EXECUTABLE_FILENAME already defined`。隔离副本把防火墙路径改用专用宏后，NSIS 产出 EXE，现有 `verify-runtime-package.mjs` 又发现主进程依赖 `screenCaptureSession.js` 漏列在 `electron-builder.yml` 的入包清单中。两个问题正式修复后，以干净的已提交源码重跑整批。 [Runtime 安装脚本](../../clients/agent-desktop/scripts/runtime-installer.nsh) · [Electron 入包清单](../../clients/agent-desktop/electron-builder.yml)

隔离副本追加白名单条目后，以 `node scripts/package-runtime-win.mjs acceptance` 重跑，返回 `RUNTIME_VERIFY_PASS` 和 `RUNTIME_PACKAGE_PASS`。产物 `AID-Work-Runtime-2.0.0-win-x64-acceptance-unsigned.exe` 长 128,001,431 字节，SHA-256 为 `5f7ccf54e4aad01db2589b4ae902df37e04f20ade84e5284f50bae6641b10d0a`，Authenticode 为 `NotSigned`。两项配置修复仅应用在本机隔离副本，目标分支的正式整批构建和 Windows 实装仍待完成。

本机环回 HTTP 实验用临时 Ed25519 密钥签索引原始字节，三件历史制品下载后的摘要一致，128 MB EXE 按两段 `206` 重新拼接。拒绝案例覆盖索引篡改、过期、通道不符、旧序号、下载无效授权和插件文件改坏一个字节。当前安装器源码显示，检测到旧 Runtime 在运行时会取消静默安装。实验未上传外部文件，也未运行样本安装器。

在 WSL2 的现有本地 Web 镜像中运行 Nginx 1.31.6，只监听环回，三个安装制品以只读方式挂载。测试权限服务通过 `X-Accel-Redirect` 返回 Nginx `internal` 路径。2.0.0 EXE、BOSS 和 WeCom 三件实际下载后字节数与 SHA-256 一致。无授权和测试跨范围请求为 `403`，直接访问内部分发目录为 `404`。EXE 的两次 `206` 返回预期区间且重组摘要一致，越界返回 `416`。这是 Nginx 内部转发与文件传输验证，真实设备鉴权、部署拓扑、客户网络和 TLS 配置仍需在指定隔离环境验证。

首次用旧入口启动断网 Windows Sandbox，等待 91 秒后仍未执行登录脚本。后续改用 `wsb start` 和 `wsb connect`，从分支修复源码重新出包，1.7.0 原包到 2.0.0 的真实覆盖、配置和 DPAPI 配对保留均通过。正式出包 SHA、沙盒证据与验收边界详见[开发计划 Phase 0A](../plans/plan-runtime-console-updates.md#phase-0a-打包和覆盖验收)。

## 3. 2.0.0 选型与剩余验证

1. **构建与归档。** 复用本地 Windows `release-batch.ps1` 从干净的已批准 SHA 出包并校验，Codeup 标签和发行说明关联这次发布。保留组合 ZIP 供人工交付，将同一批独立 EXE 和插件 ZIP 连同构建记录、摘要归档。现有服务器按不可变版本存储，回读摘要一致后再原子发布签名索引。
2. **客户下载。** 复用设备配对服务的同源 HTTPS。设备 API 校验每次索引和制品下载请求的授权，通过 `X-Accel-Redirect` 交给 Nginx 的 `internal` 位置从磁盘发送，支持按原制品续传。待获授权后在隔离服务核对真实设备身份、跨租户拒绝、回读摘要、客户网络吞吐和磁盘容量。 [Nginx 内部位置](https://nginx.org/en/docs/http/ngx_http_core_module.html#internal)
3. **客户端安装。** 团队暂时没有 Windows 代码签名证书或服务，2.0.0 的 Runtime 采用自动检查和下载校验，由用户运行安装器。首批旧版客户端沿人工交付路径安装 2.0.0。隔离 Windows 验收真实旧版覆盖、配对与配置保留、失败后版本判定，以及企业策略下安装提示或阻止的表现。今后如有 Authenticode 签名能力，再单独验证先停稳再静默覆盖的路径。已安装插件可依靠现有插件签名和 Host 路径独立实施自动升级。 [Windows 安装器签名](https://www.electron.build/docs/features/code-signing/code-signing-win/)

产品交互、安装权限和剩余实施检查见 [Runtime 2.0.0 设计](../system/runtime-plugin-host-architecture-design.md#17-runtime-200-客户端与桌面实时画面2026-11-29)与[开发计划](../plans/plan-runtime-console-updates.md)。
