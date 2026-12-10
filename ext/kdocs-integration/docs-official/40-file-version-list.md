# 获取文件版本列表 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/wps365/server/yundoc/file-version/list_versions



# [](#获取文件版本列表)获取文件版本列表

获取文件版本列表

标签：文档版本

## [](#请求说明)请求说明

| 字段 | 值 |
| --- | --- |
| 请求地址 | https://openapi.wps.cn/v7/drives/{drive_id}/files/{file_id}/versions |
| HTTP 方法 | GET |
| 接口描述 | 获取文件版本列表 |
| 签名方式 | KSO-1 |
| 限频策略 | 无 |
| 权限要求 | 查询和管理文档版本(应用授权) kso.file_version.readwrite 查询文档版本(应用授权) kso.file_version.read 查询和管理文档版本(用户授权) kso.file_version.readwrite 查询文档版本(用户授权) kso.file_version.read |

## [](#请求头-headers)请求头 (Headers)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| X-Kso-Id-Type | string | 否 | 类型 * internal - 内部 * external - 外部 | internal, external |

## [](#路径参数-path)路径参数 (Path)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| drive_id | string | 是 | 驱动盘id | - |
| file_id | string | 是 | 文件id | - |

## [](#查询参数-query)查询参数 (Query)

| 属性名 | 类型 | 是否必填 | 描述 | 可选值 |
| --- | --- | --- | --- | --- |
| page_size | integer | 是 | 分页大小 | - |
| page_token | string | 否 | 分页token | - |
| with_comment | boolean | 否 | 是否查询版本备注 | - |
| with_ext_attrs | boolean | 否 | 是否查询版本扩展属性 | - |

## [](#响应体response)响应体(Response)

HTTP状态码: 200
响应体格式: application/json

| 属性名 展开子列表 | 类型 | 描述 |
| --- | --- | --- |
| data | object | 历史版本列表 |
| code | integer | - |
| msg | string | 人可阅读的文本信息，可能会按不同的语言或地区返回不同的文本信息。 |

## [](#响应体示例)响应体示例

```
{
  "data": {
    "items": [
      {
        "comment": "string",
        "created_by": {
          "avatar": "string",
          "company_id": "string",
          "id": "string",
          "name": "string",
          "type": "user"
        },
        "ctime": 0,
        "ext_attrs": [
          {
            "name": "string",
            "value": "string"
          }
        ],
        "file_id": "string",
        "hash": {
          "sum": "string",
          "type": "sha256"
        },
        "id": "string",
        "modified_by": {
          "avatar": "string",
          "company_id": "string",
          "id": "string",
          "name": "string",
          "type": "user"
        },
        "mtime": 0,
        "size": 0,
        "version": 0
      }
    ],
    "next_page_token": "string"
  },
  "code": 0,
  "msg": "string"
}
```

