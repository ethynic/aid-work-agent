# Runtime 与插件制品的云效托管调研

2026-11-29，基于阿里云公开文档和仓库现状。

| 能力 | 核对结果 | 用途 |
| --- | --- | --- |
| 云效 Codeup 发行版 | 支持基于 Git 标签创建发行版并上传附件。每个发行版最多 10 个附件，单个附件小于 50 MB，代码库及组织还有累计上限。从本机缓存的 Runtime 1.7.0 Windows x64 验收交付 ZIP 读取到安装器 127,954,665 字节，已超出单附件上限。 | 关联标签和发行说明，可放合规的小附件。 [Codeup 发行版](https://help.aliyun.com/zh/yunxiao/user-guide/managing-releases/) |
| 云效 Packages 通用制品仓库 | 可按路径及版本托管文件，支持手动、CI/CD 和 API 上传下载，仓库可设私有或组织可见。Flow 可上传组织私有 Packages 或 OSS，Packages 不允许重复推送同一制品版本。 | 归档通过验包的 Runtime `.exe` 与插件 `.aidplugin.zip`。 [通用制品管理](https://help.aliyun.com/zh/yunxiao/user-guide/artifact-management-1) · [新建制品仓库](https://help.aliyun.com/zh/yunxiao/user-guide/create-repositories) · [Flow 上传](https://help.aliyun.com/zh/yunxiao/user-guide/dependency-and-artifact-management/) |
| Flow 流水线制品下载链接 | 官方流水线下载 OpenAPI 需要云效授权，返回临时链接（有效期一小时）。Packages 产物元数据也可包含下载 URL，实际权限、时效及客户端网络可达性须从组织环境验证。 | 流水线产出记录可用于内部交付，客户升级由产品分发入口提供。 [Flow 临时下载地址](https://help.aliyun.com/zh/yunxiao/developer-reference/getpipelineartifacturl) · [Flow 制品元数据](https://help.aliyun.com/zh/yunxiao/user-guide/step-product-artifacts) |

建议主链路为 Codeup 标签 → 现有构建与验包 → Flow 上传 Packages → 授权分发。用一个产品维护的签名索引提供发布范围、当前版本和可信摘要，Packages 负责版本化归档，正式客户通过已配对的分发入口下载。下载路径经实测后决定客户取 Packages 的短效链接，或由服务端预同步到私有 OSS/CDN。索引生效前必须核对下载内容与签名索引对应的 SHA-256，运行时行为按 [Runtime 2.0.0 设计](../system/runtime-plugin-host-architecture-design.md#17-runtime-200-客户端与桌面实时画面2026-11-29)执行。

组织级验证仍待完成，包括指定仓库的大文件限制、留存与费用、仓库鉴权、IP 白名单、客户网络和短效链接权限。当前调研未连接组织仓库或上传产物。
