# 认证与请求

> 来源：https://docs.modelink.ai/api-endpoints/authentication

## 获取 API Key

在 Modelink 控制台创建或复制 API Key。创建前请确认账号已完成必要认证，并具备目标服务和模型的调用权限。

创建密钥时建议填写清晰名称或备注，例如 `prod-customer-service`、`staging-agent-test`、`batch-doc-summary`。

## 认证方式总览

| 认证方式 | 请求头格式 | 适用接口 |
|---|---|---|
| Modelink Bearer（**通用**） | `Authorization: Bearer <api_key>` | OpenAI 兼容、文件、素材、图像/视频、批量任务等 |
| Anthropic 原生请求头 | `X-Api-Key: <api_key>` | `POST /v1/messages`、`POST /bypass/anthropic/v1/messages` |
| Google 原生请求头 | `X-Goog-Api-Key: <api_key>` | Vertex/Gemini 原生 Bypass 接口 |
| FAL 兼容 Key | `Authorization: Key <api_key>` | `/queue/...` 图像和视频异步接口 |
| 管理接口 AK/SK 签名 | `Authorization: Qiniu <AccessKey>:<EncodedSign>` | `POST /v1/apikeys`、请求日志导出（HMAC-SHA1） |
| 火山 V4 HMAC-SHA256 签名 | `Authorization: HMAC-SHA256 Credential=...` | `POST /volcengine/assets/?Action=...` |

同一个请求只需使用其中一种认证方式，不需要同时发送多个认证头。

**调用 deepseek / GLM 对话接口只需第一种（Bearer）：**

```http
Authorization: Bearer <api_key>
Content-Type: application/json
```

模型列表 `GET /v1/models` 可不带认证；如果携带 API Key，则使用 Bearer 格式。

## 环境变量配置

```bash
export MODELINK_API_KEY="替换为你的 Modelink API Key"
export MODELINK_BASE_URL="https://api.qnaigc.com/v1"
export MODELINK_MODEL="控制台中的模型 ID"
```

Node.js 服务端初始化示例：

```ts
import OpenAI from "openai";

export const modelink = new OpenAI({
  apiKey: process.env.MODELINK_API_KEY,
  baseURL: process.env.MODELINK_BASE_URL ?? "https://api.qnaigc.com/v1",
});
```

## 用量追踪

建议按 API Key、环境、业务线和租户维度记录用量，重点关注：

- 输入与输出 token
- 模型名称
- 请求成功率和错误率
- 平均耗时和超时次数
- 异常增长或疑似泄露调用

排查问题时优先记录请求 ID、请求时间、模型、状态码和错误信息；控制台请求日志可按时间、API Key、模型、响应状态筛选。

## 安全要求

⚠️ 不要在日志、错误上报、前端页面、移动端包、公开仓库或截图中暴露完整密钥。

- 使用环境变量或密钥管理服务保存 API Key。
- 不同环境使用不同密钥，定期轮换生产密钥。
- 一旦泄露，立即禁用旧密钥并检查调用记录。
