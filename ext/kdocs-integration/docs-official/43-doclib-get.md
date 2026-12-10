# 获取文档库信息 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/wps365/server/yundoc/teams-doclib/get_doclib



# [](#获取团队文档库信息)获取团队文档库信息

获取团队文档库信息

标签：文档库

## [](#请求说明)请求说明

| 字段 | 值 |
| --- | --- |
| 请求地址 | https://openapi.wps.cn/v7/doclib/meta |
| HTTP 方法 | GET |
| 接口描述 | 获取文档库(团队文档)信息 |
| 签名方式 | KSO-1 |
| 限频策略 | 无 |
| 权限要求 | 查询和管理文档库(应用授权) kso.doclib.readwrite 查询和管理文档库(用户授权) kso.doclib.readwrite 查询文档库(用户授权) kso.doclib.read |

## [](#请求头-headers)请求头 (Headers)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| X-Kso-Id-Type | string | 否 | 类型 * internal - 内部 * external - 外部 | internal, external |

## [](#查询参数-query)查询参数 (Query)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| drive_id | string | 是 | 文档库驱动盘id | - |

## [](#响应体response)响应体(Response)

HTTP状态码: 200
响应体格式: application/json

| 属性名 展开子列表 | 类型 | 描述 |
| --- | --- | --- |
| data | object | 文档库模型 |
| code | integer | - |
| msg | string | 人可阅读的文本信息，可能会按不同的语言或地区返回不同的文本信息。 |

## [](#响应体示例)响应体示例

```
{
  "data": {
    "drive": {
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
    },
    "group": {
      "avatar": "string",
      "company_id": "string",
      "creator_id": "string",
      "ctime": 0,
      "dept_id": "string",
      "description": "string",
      "id": "string",
      "mail": "string",
      "member_total": 0,
      "mtime": 0,
      "name": "string",
      "owner_id": "string",
      "source": "string",
      "status": "enable",
      "type": "normal"
    },
    "pinned": true,
    "user_role": "readonly"
  },
  "code": 0,
  "msg": "string"
}
```

