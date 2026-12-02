# 思考强度与预算控制（DeepSeek / GLM 重点）

> 来源：https://docs.modelink.ai/models-capabilities/reasoning-controls

本页按模型系列列出默认思考模式、开关方式、强度档位与预算参数，覆盖三类接口：原厂 Bypass 接口、Chat Completions 接口、兼容 Messages 接口。

## 核心参数总览（跨厂商通用）

| 参数 | 用途 | 常见取值 |
|---|---|---|
| `thinking.type` | 思考模式开关/模式 | `enabled` / `disabled` / `adaptive` / `between_tools` |
| `output_config.effort` | 强度（Messages 接口常用） | `low / medium / high / xhigh / max` |
| `reasoning_effort` | 强度（Chat Completions 常用） | 同上 + `none`（部分模型可关闭） |
| `thinking.budget_tokens` | 思考 token 预算（Claude 旧式，已弃用） | 最少 1024，须小于 `max_tokens` |
| `thinking_budget` | 思考 token 预算（Qwen） | 数值，单位 token |
| `enable_thinking` | Qwen Chat 开关 | `true` / `false` |

## DeepSeek 系列具体设置

| 模型 ID | 默认 | 开启 | 关闭 | 强度档位 |
|---|---|---|---|---|
| `deepseek/deepseek-v4.1-flash` | 开启，默认 `high` | `thinking.type: enabled` | `thinking.type: disabled` | `low / high / max` |
| `deepseek/deepseek-v4.1-flash-1017` | 同上 | 同上 | 同上 | `low / high / max` |
| `deepseek/deepseek-v4-flash-20260731` | 同上 | 同上 | 同上 | `high / max` |
| `deepseek/deepseek-v4-pro-0813` | 同上 | 同上 | 同上 | `low / high / max` |

- Chat Completions 用 `reasoning_effort`，Messages 用 `output_config.effort`；关闭思考时不需要思考预算。
- 固定版本需传完整版本 ID（如 `-1017`）；V4 Pro 0813 仅提供 Chat Completions 接口。

### 示例：开启 + 低强度思考

```bash
curl "https://api.qnaigc.com/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $MODELINK_API_KEY" \
  -d '{
  "model": "deepseek/deepseek-v4.1-flash-1017",
  "messages": [{"role": "user", "content": "27×14 等于多少？只回答数字。"}],
  "thinking": {"type": "enabled"},
  "reasoning_effort": "low"
}'
```

### Messages 接口（Anthropic 兼容）：开启 + 低强度

```bash
curl "https://api.qnaigc.com/v1/messages" \
  -H "Content-Type: application/json" \
  -H "x-api-key: $MODELINK_API_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -d '{
  "model": "deepseek/deepseek-v4.1-flash-1017",
  "messages": [{"role": "user", "content": "27×14 等于多少？只回答数字。"}],
  "max_tokens": 2048,
  "thinking": {"type": "enabled"},
  "output_config": {"effort": "low"}
}'
```

### 关闭思考

```json
"thinking": {"type": "disabled"}
```

## GLM 系列具体设置

| 模型 ID | 默认 | 开启 | 关闭 | 强度 |
|---|---|---|---|---|
| `z-ai/glm-5.3-flash` / `z-ai/glm-5.3` | 始终开启，`max` | 默认开启 | **不支持** | `low / high / max` |
| `z-ai/glm-5.4` | 开启，默认 `max` | `thinking.type: enabled` | 不支持可靠关闭 | Chat 用 `reasoning_effort`，Messages 用 `output_config.effort` |
| `z-ai/glm-5.2` | 自适应，默认 `max` | `thinking.type: enabled` | `thinking.type: disabled`（仅 Chat） | 原厂提供 `high / max`，`low / medium` 映射为 `high` |
| `z-ai/glm-5.1` | 自适应 | `thinking.type: enabled` | `thinking.type: disabled` | 不支持 |

### 示例：GLM 低强度思考

```bash
curl "https://api.qnaigc.com/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $MODELINK_API_KEY" \
  -d '{
  "model": "z-ai/glm-5.3-flash",
  "messages": [{"role": "user", "content": "27×14 等于多少？只回答数字。"}],
  "reasoning_effort": "low"
}'
```

> ⚠️ **GLM-5.3-flash 的思考无法关闭**，只能通过 `reasoning_effort` 调低档位。推理内容在响应的 `choices[0].message.reasoning_content` 字段中返回。

## 关键注意事项

1. **接口差异**：同一模型在不同接口（原厂 Bypass / Chat Completions / 兼容 Messages）参数名不同，需按表选择。
2. **不可关闭的模型**：GLM-5.3、Claude 5.x、Gemini 全系、Kimi K3、MiniMax M2.7/M2.5、Grok 4.5+ 等不支持关闭思考，只能调档位。
3. **档位映射**：GLM-5.2 将 `low/medium` 映射为 `high`；Gemini Vertex 需使用大写档位（`LOW/MEDIUM/HIGH/XHIGH`）。
