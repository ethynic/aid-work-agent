# 企业自建应用授权流程 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/wps365/server/certification-authorization/app-authorization/self-authorization-flow



# [](#企业自建应用授权流程)企业自建应用授权流程

企业自建应用通过如下流程获取应用授权凭证 access_token：

1、在开发者后台-权限申请申请所需权限。

2、在开发者后台-版本管理创建版本并申请发布。

3、企业管理员审核通过后，可调用 [自建应用获取租户的access_token](/3rd/open/documents/app-integration-dev/wps365/server/certification-authorization/get-token/selfapp-tenant-access-token) 获取或更新应用授权凭证 access_token。

access_token 的有效期为 2 小时，过期需重新获取：

- 若原 access_token 未过期，原 access_token 仍可使用，直到原有效期截止失效

- 重新获取的 access_token 的值与原 access_token不一致，请注意区分使用
