# 错误码说明 | 金山文档开放平台

来源: C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-raw/k_06-error-code.html



主题
目录回到顶部

# 错误码说明 #

开放平台返回的接口通用格式为

```
{
    "code": 0,
    "data": {}
}
```

code 为 0 表示请求成功

如有错误，code 对应为以下错误码枚举：

[TABLE]
| 错误码 | 错误信息 | 含义说明 |  |
| 10001 | InvalidArgument | 参数无效 |  |
| 10002 | Timeout | 超时 |  |
| 10003 | PermissionDenied | 接口无权限 |  |
| 20001 | InvalidAuthorizeCode | 授权码无效 |  |
| 20002 | AppNotExist | 应用不存在 |  |
| 20003 | InvalidScope | 授权范围无效 |  |
| 20004 | InvalidRedirectUri | 重定向链接无效 |  |
| 20005 | InvalidResponseType | response_type 无效 |  |
| 20006 | AuditNotPass | 开发者/应用 审核未通过 |  |
| 20007 | AccessTokenInvalid | access_token 无效 |  |
| 20008 | AccessTokenExpired | access_token 过期 |  |
| 20009 | AccessTokenScopeNotMatch | access_token 无权访问该 API |  |
| 20010 | RefreshTokenInvalid | refresh_token 无效 |  |
| 20011 | EntityTokenNotExists | 临时凭证无效，例如：用户的临时编辑凭证 |  |
| 20012 | EntityTokenExpired | 临时凭证过期，例如：用户的临时编辑凭证 |  |
| 30001 | UserUnauthorized | 用户未登录 |  |
| 30002 | RateLimiter | API 限频 |  |
| 30003 | InvalidSignature | 签名无效 |  |
| 30004 | InternalError | 内部错误 |  |
| 30005 | NoImpl | 未实现 |  |
| 30006 | OnlineFileType | 在线文件类型，无法下载 |  |
| 30007 | UserAccountRestrictedAccess | 账号不允许访问 |  |
| 30008 | FileSizeLimited | 文件太大限制 |  |
| 30009 | DownloadFail | 异步URL下载失败 |  |
| 30010 | TooManyTask | 异步下载失败，系统保护 |  |
| 30011 | ExecuteFailed | 执行编辑指令失败，例如：向表格中插入数据 |  |
| 30012 | FileNotExists | 文件（夹）不存在 |  |
| 30014 | LinkNotExists | 分享地址不存在 |  |
| 30015 | FileNameConflict | 文件（夹）同名冲突 |  |
| 30016 | TooManyWebhooks | 文档内 webhook 超过10个 |  |
| 40001 | InvalidPermissionResponse | 第三方权限回调接口错误 |  |
| 40008 | AccountUpgrading | 帐号正在升级中，暂时无法使用（临时状态，很快会恢复） |  |

