# Chat Completions / Messages 接口 OpenAPI 参考

> 来源：https://docs.modelink.ai/api/chat-openai （版本 1.0.0，Last updated: Dec 2, 2026）

## 一、Chat Completions（对话补全）

`POST https://api.qnaigc.com/v1/chat/completions`

- 请求体 `model` 填模型 ID，`messages` 按对话顺序排列。
- 普通文本回答位于 `choices[0].message.content`；设置 `stream: true` 后从 SSE 事件的 `choices[0].delta.content` 逐段读取。
- 推理内容位于 `choices[0].message.reasoning_content`。
- 多模态输入、函数调用和结构化输出的支持情况取决于所选模型。

### 认证

```
Authorization: Bearer {api_key}
```

### 请求体参数

| 参数 | 类型 | 说明 |
|---|---|---|
| `model` | string, 必填 | 模型名称（模型 ID） |
| `messages` | object[], 必填 | 对话消息列表 |
| `messages[].role` | enum | `system` / `user` / `assistant` / `function` / `tool` |
| `messages[].content` | string \| object[] | 字符串或内容对象数组 |
| `stream` | boolean, 默认 false | 是否流式响应（SSE） |
| `max_tokens` | integer \| null | 生成的最大 token 数 |
| `temperature` | number, 0–2 | 采样温度 |
| `top_p` | number, 0–1 | 核采样 |
| `top_k` | integer | Top-K 采样 |
| `presence_penalty` | number, -2–2 | 存在惩罚 |
| `frequency_penalty` | number, -2–2 | 频率惩罚 |
| `repetition_penalty` | number | 重复惩罚 |
| `tools` | object[] | 函数工具列表（`type: function` + `function: {name, description, parameters}`） |
| `tool_choice` | object | 工具选择策略 |
| `response_format` | object | `text` / `json_object` / `json_schema`（结构化输出，`strict` 启用严格 Schema） |
| `thinking` | object | `{type: disabled/enabled/auto/adaptive, budget_tokens?}` 思考配置 |
| `reasoning` | object | `{effort, max_tokens?, exclude?, enabled?}` 推理配置 |
| `reasoning_effort` | enum | `low / medium / high / minimal / none / xhigh / max / no_think`（档位随模型变化） |
| `thinking_budget` | integer | Qwen 系列思考 token 预算 |
| `enable_thinking` | boolean | Qwen 思考开关 |
| `output_config` | object | `{effort: low/medium/high/xhigh/max}` 兼容 Messages 的输出强度配置 |
| `modalities` | string[] | 支持的模态类型列表 |
| `image_config` | object | 图像配置（宽高比、分辨率、输出格式），仅生图模型 |

多模态 `messages[].content` 对象类型：`text`、`image_url`（`url` + `detail: auto/low/high`）、`video_url`、`file`（`file_data` base64 或 `file_id`，支持 pdf/docx/xlsx/pptx、视频元数据 `fps≤24`）、`input_audio`（wav/mp3/ogg/pcm）。

### curl 示例（纯文本对话）

```bash
curl https://api.qnaigc.com/v1/chat/completions \
  --request POST \
  --header 'Authorization: Bearer YOUR_BEARER_AUTH' \
  --header 'Content-Type: application/json' \
  --data '{
  "model": "deepseek/deepseek-v4.1-flash",
  "messages": [{"role": "user", "content": "什么是太阳"}]
}'
```

### 响应体（200）

| 字段 | 说明 |
|---|---|
| `id` | 对话完成 ID |
| `object` | `chat.completion` |
| `created` | Unix 时间戳（秒） |
| `model` | 使用的模型名称 |
| `choices[0].index` | 结果索引 |
| `choices[0].message.role` | `assistant` |
| `choices[0].message.content` | 文本内容 |
| `choices[0].message.reasoning_content` | 思考过程/推理内容 |
| `choices[0].message.images` | 生成图像数组（生图模型，Base64 data URI） |
| `choices[0].finish_reason` | 通常为 `stop` |
| `usage.prompt_tokens` | 输入 token 数 |
| `usage.completion_tokens` | 输出 token 数 |
| `usage.total_tokens` | 总 token 数 |
| `usage.prompt_tokens_details.text_tokens` | 文本 token 明细 |
| `usage.completion_tokens_details.reasoning_tokens` | 推理 token 明细 |
| `usage.completion_tokens_details.image_tokens` | 图像 token 明细 |

> Usage 明细字段已包含在对应顶层总量中，不应重复相加（详见官方"Usage 字段与计费对账"）。

### 响应示例

```json
{
  "id": "chatcmpl-2f8236e9f2b34bd391289576d0e23e72",
  "object": "chat.completion",
  "created": 1764574464,
  "model": "gemini-3.1-flash-image-preview",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "",
        "reasoning_content": "**Analyzing...**",
        "images": []
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 19,
    "completion_tokens": 1322,
    "total_tokens": 1341,
    "prompt_tokens_details": {"text_tokens": 19},
    "completion_tokens_details": {"reasoning_tokens": 202, "image_tokens": 1120}
  }
}
```

### 错误码

| 状态码 | 含义 |
|---|---|
| 400 | 请求参数错误 |
| 401 | 认证失败 |
| 403 | 访问被拒绝：relay 关闭、配额受限或用户被封禁 |
| 422 | 内容安全审查未通过 |
| 429 | 请求频率或配额超限 |
| 500 | 服务端错误 |

错误响应体统一为 `{"error": {"message", "type", "code"}}`。

## 二、Messages（Anthropic 消息协议）

`POST https://api.qnaigc.com/v1/messages`

兼容 Anthropic Messages 协议，主要用于 Claude 系列模型，也支持 deepseek 等（见 05-reasoning-controls.md）。

### 认证（任选其一）

```
X-Api-Key: {api_key}          （推荐，Anthropic 官方格式）
Authorization: Bearer {api_key}
```

### 请求体参数

| 参数 | 类型 | 说明 |
|---|---|---|
| `model` | string, 必填 | 模型名称 |
| `messages` | object[], 必填 | 消息数组，user/assistant 交替；连续同角色消息会合并 |
| `max_tokens` | integer, 必填 | 最大生成 token 数 |
| `stream` | boolean | SSE 流式返回 |
| `system` | string | 系统提示词 |
| `thinking` | object | `{type: enabled/disabled/adaptive, budget_tokens?}`，budget_tokens 应小于 max_tokens |
| `output_config` | object | `{effort: low/medium/high/xhigh/max}` 思考强度 |
| `tools` / `tool_choice` | object | 工具定义与选择策略 |
| `temperature` | number, 0–1 | 采样温度（与 top_p 通常只调一个） |
| `top_p` / `top_k` | number/integer | 核采样 / Top-K |
| `stop_sequences` | string[] | 自定义停止序列 |

### curl 示例

```bash
curl https://api.qnaigc.com/v1/messages \
  --request POST \
  --header 'X-Api-Key: YOUR_API_KEY' \
  --header 'anthropic-version: 2023-06-01' \
  --header 'Content-Type: application/json' \
  --data '{
  "model": "claude-4.5-sonnet",
  "messages": [{"role": "user", "content": [{"type": "text", "text": "你好"}]}],
  "max_tokens": 1024
}'
```

### 响应体（200）关键字段

- `id`、`type`（message）、`role`、`model`
- `content[]`：内容块数组，`type` 可为 `text / thinking / redacted_thinking / tool_use` 等；thinking 块带 `signature`
- `stop_reason`：`end_turn / max_tokens / stop_sequence / tool_use / pause_turn / refusal`
- `usage`：`input_tokens`、`output_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`
