# 七牛云 Modelink LLM 接入文档（本地存档）

> 来源：https://docs.modelink.ai/quickstart/overview （入口）
> 抓取时间：2026-12-02
> 目标模型：`deepseek/deepseek-v4.1-flash`、`z-ai/glm-5.3-flash`

## 文件索引

| 文件 | 内容 | 原始链接 |
|---|---|---|
| 01-quickstart-overview.md | 快速开始：账号、密钥、接入点、首次验证 | https://docs.modelink.ai/quickstart/overview |
| 02-api-endpoints-overview.md | 接入点（Base URL）、区域、协议兼容策略 | https://docs.modelink.ai/api-endpoints/overview |
| 03-authentication.md | 认证方式（Bearer / X-Api-Key 等）、环境变量、用量追踪 | https://docs.modelink.ai/api-endpoints/authentication |
| 04-model-selection.md | 模型选型指南 + 能力矩阵 | https://docs.modelink.ai/models-capabilities/model-selection |
| 05-reasoning-controls.md | 思考强度与预算（deepseek / GLM 参数写法） | https://docs.modelink.ai/models-capabilities/reasoning-controls |
| 06-chat-completions-api.md | Chat Completions / Messages 接口完整 OpenAPI 参考 | https://docs.modelink.ai/api/chat-openai |
| 07-troubleshooting-faq.md | 故障排查、常见状态码 | https://docs.modelink.ai/troubleshooting-faq/overview |
| models-api-raw.json | 实时模型列表（GET /v1/models 原始响应，共 94 个模型） | https://api.qnaigc.com/v1/models |

## 最关键结论（30 秒版）

**两个目标模型的准确模型 ID（已通过 `/v1/models` 接口验证，均为 available）：**

| 模型 ID | 上下文窗口 | 最大输出 | 备注 |
|---|---|---|---|
| `deepseek/deepseek-v4.1-flash` | 1,000,000 | 384,000 | 另有固定版本 `deepseek/deepseek-v4.1-flash-1017` |
| `z-ai/glm-5.3-flash` | 1,000,000 | 128,000 | 另有 `z-ai/glm-5.3-flashx`（同规格） |

**接入方式（OpenAI 兼容，中国大陆）：**

```bash
export MODELINK_API_KEY="你的 Modelink API Key"
export MODELINK_BASE_URL="https://api.qnaigc.com/v1"
```

```python
from openai import OpenAI

client = OpenAI(api_key=os.environ["MODELINK_API_KEY"],
                base_url=os.environ["MODELINK_BASE_URL"])

resp = client.chat.completions.create(
    model="deepseek/deepseek-v4.1-flash",   # 或 "z-ai/glm-5.3-flash"
    messages=[{"role": "user", "content": "你好"}],
)
print(resp.choices[0].message.content)
```

**注意事项：**
- 海外/跨境接入点为 `https://api.modelink.ai/v1`；混合多协议接入点为 `https://xapi.qnaigc.com`。
- 认证统一用 `Authorization: Bearer <api_key>`。
- 两个模型思考均默认开启：DeepSeek 可用 `thinking: {"type": "disabled"}` 关闭；**GLM-5.3-flash 不支持关闭思考**，只能用 `reasoning_effort`（`low/high/max`）调档。
- 详见 `05-reasoning-controls.md`。
