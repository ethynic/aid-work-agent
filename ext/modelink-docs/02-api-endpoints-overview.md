# 服务接入点（Base URL）

> 来源：https://docs.modelink.ai/api-endpoints/overview

## 接入点概览

| 类型 | Base URL | 推荐场景 |
|---|---|---|
| 海外 | `https://api.modelink.ai` | 海外部署、跨境访问或需要访问境外模型 |
| 中国大陆 | `https://api.qnaigc.com` | 中国大陆用户和部署，通常延迟更低 |
| 混合兼容接入 | `https://xapi.qnaigc.com` | 同一入口适配多种主流协议的客户端、SDK 和 Agent 工具 |

混合兼容接入点会根据请求路径、请求格式和模型配置，在 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages、Gemini 等协议形态之间进行识别、路由或转换。

> ⚠️ 混合兼容接入点不等同于直接调用模型厂商原生服务，跨协议转换可能无法完整保留原厂协议的全部字段、流式事件、错误格式和专有能力。如需保持厂商原生语义，使用原厂协议 Bypass 接口（见 https://docs.modelink.ai/api-endpoints/native-protocol-bypass ）。

## 各协议的 Base URL 拼接规则

- **OpenAI 兼容 SDK / 工具**：填带 `/v1` 的地址
  - 中国大陆：`https://api.qnaigc.com/v1`
  - 海外：`https://api.modelink.ai/v1`
  - 混合接入：`https://xapi.qnaigc.com/v1`
- **Anthropic 兼容 SDK / 工具**：填不带 `/v1` 的域名
  - 中国大陆：`https://api.qnaigc.com`
  - 海外：`https://api.modelink.ai`

## 常用接口路径

| 接口类型 | 路径 | 协议格式 |
|---|---|---|
| 聊天补全 | `POST /v1/chat/completions` | OpenAI Chat Completions 兼容 |
| Anthropic 兼容消息 | `POST /v1/messages` | Anthropic Messages 兼容 |
| 模型列表 | `GET /v1/models` | OpenAI 兼容（可匿名访问） |
| Anthropic 原厂直通 | `POST /bypass/anthropic/v1/messages` | Anthropic Messages API |
| Vertex / Gemini 原厂直通 | `POST /bypass/vertex/v1/models/{model}:{func}` | Vertex AI / Gemini API |
| OpenAI Responses 原厂直通 | `POST /bypass/openai/v1/responses` | OpenAI Responses API |

## 接入建议

- 将 Base URL 配置为环境变量，避免写死在代码中。
- 客户端迁移时优先验证认证方式、模型名称、流式输出、非流式输出和错误处理。
- 对生产链路设置超时、重试、限流和可观测日志。
