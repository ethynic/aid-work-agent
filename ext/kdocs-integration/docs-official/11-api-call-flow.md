# 调用流程 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/wps365/server/api-description/flow



# [](#调用流程)调用流程

1、创建应用：开发者需先在开发者后台创建应用，根据需求选择合适的应用类型。[了解应用类型](/3rd/open/documents/app-integration-dev/guide/app-type)

2、申请 API 权限：API 所需权限在接口文档有所标注，开发者可在【开发者后台-权限申请】处申请。

3、获取访问凭证：WPS 开放平台设置了多种访问凭证（也称为 access_token），不同的访问凭证代表了不同的资源访问权限。调用 API 时，需要在请求中携带访问凭证，以便获取权限范围内的资源信息。[了解访问凭证](/3rd/open/documents/app-integration-dev/wps365/server/certification-authorization/summary)

4、配置应用数据权限：当应用申请了部分 API 的权限（例如：通讯录）后，还需要配置相应的数据权限并提交审核。待审核通过后权限生效，才可以成功调用 API 获取数据，否则调用 API 时会返回权限错误。（第三方企业应用无需开发者申请，由租户企业在安装应用时设置）

5、设置 IP 白名单（可选）：为了提升应用的安全性，可以为应用设置 IP 白名单。仅当源 IP 在白名单内时，WPS 开放平台才会响应，否则请求将被拒绝。

6、接口签名（可选）：仅当在「开发者后台 - 安全设置 - 接口签名」中开启签名后，请求才需要携带 X-Kso-Date 与 X-Kso-Authorization。未开启时不要携带这两个头。算法见 [签名说明](/3rd/open/documents/app-integration-dev/wps365/server/api-description/signature-description)

7、了解常用术语概念定义将有助于你正确调用接口。[了解通用参数](/3rd/open/documents/app-integration-dev/wps365/server/api-description/noun-description)

8、了解平台通用错误码将有助于定位调用问题。[了解通用错误码](/3rd/open/documents/app-integration-dev/wps365/server/api-description/errorcode)

9、接入多维表格、传统表格或智能表格时，先确认产品选型（见 [产品简介 · 何时选哪类表](/3rd/open/documents/app-integration-dev/wps365/server/introduce)），再按对应快速开始完成首次读写：[多维表格快速开始](/3rd/open/documents/app-integration-dev/wps365/server/dbsheet/quickly_start)、[传统表格快速开始](/3rd/open/documents/app-integration-dev/wps365/server/sheets/quickly_start)、[智能表格快速开始](/3rd/open/documents/app-integration-dev/wps365/server/airsheet/quickly_start)

