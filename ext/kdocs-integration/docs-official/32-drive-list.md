# 获取盘列表 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/wps365/server/yundoc/drive/list_drives



# [](#获取盘列表)获取盘列表

标签：驱动盘

## [](#请求说明)请求说明

| 字段 | 值 |
| --- | --- |
| 请求地址 | https://openapi.wps.cn/v7/drives |
| HTTP 方法 | GET |
| 接口描述 | 获取盘列表 |
| 签名方式 | KSO-1 |
| 限频策略 | 无 |
| 权限要求 | 管理驱动盘(应用授权) kso.drive.readwrite 管理驱动盘(用户授权) kso.drive.readwrite MCP开放能力(用户授权) kso.mcp.readwrite |

## [](#请求头-headers)请求头 (Headers)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| X-Kso-Id-Type | string | 否 | 类型 * internal - 内部 * external - 外部 | internal, external |

## [](#查询参数-query)查询参数 (Query)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| allotee_type | string | 是 | 盘归属身份类型，盘归属身份类型：user-获取操作者自己的私有盘列表，group-获取用户组下的盘列表, app-获取应用下的应用盘列表 | user, group, app |
| allotee_id | string | 否 | 盘归属身份id,当allotee_type为user时，该参数仅可传操作者id(公网可不传，默认为当前操作者id)，或者可以不传默认为操作者id；当allotee_type为group时，传入group_id;当allotee_type为app时,仅传入操作应用的spid(公网可不传，默认为当前操作应用spid) | - |
| with_ext_attrs | boolean | 否 | 是否获取盘扩展属性 | - |
| page_size | integer | 是 | 分页大小,公网限制最大为500 | - |
| page_token | string | 否 | 分页token | - |
| sources | array | 否 | 盘来源，当allotee_type为user时该参数目前可多选 公网：special（我的云文档）、tmp（我的漫游箱）、secret（私密文件夹）、feature（签名团队） 私网：private（我的云文档）、roaming（我的漫游箱） | - |

## [](#响应体response)响应体(Response)

HTTP状态码: 200
响应体格式: application/json

| 属性名 展开子列表 | 类型 | 描述 |
| --- | --- | --- |
| data | object | 文件存储的介质 |
| code | integer | - |
| msg | string | 人可阅读的文本信息，可能会按不同的语言或地区返回不同的文本信息。 |

## [](#响应体示例)响应体示例

```
{
  "data": {
    "items": [
      {
        "allotee_id": "string",
        "allotee_type": "user",
        "company_id": "string",
        "created_by": {
          "avatar": "string",
          "company_id": "string",
          "id": "string",
          "name": "string",
          "type": "user"
        },
        "ctime": 0,
        "description": "string",
        "ext_attrs": [
          {
            "name": "string",
            "value": "string"
          }
        ],
        "id": "string",
        "mtime": 0,
        "name": "string",
        "quota": {
          "deleted": 0,
          "remaining": 0,
          "total": 0,
          "used": 0
        },
        "source": "string",
        "status": "inuse"
      }
    ],
    "next_page_token": "string"
  },
  "code": 0,
  "msg": "string"
}
```

