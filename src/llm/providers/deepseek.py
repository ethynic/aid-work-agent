"""
DeepSeek LLM提供者

通过 OpenAI 兼容接口实现 DeepSeek 模型调用
"""

import json
import time
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from loguru import logger

from .base import BaseLLMProvider, ensure_chat_completion_shape
from ..answer_stream import post_chat
from ..errors import ProviderHTTPError, ProviderResponseInvalid, read_error_body
from ..error_detail import describe_exception
from ..llm_call_logger import generate_request_id, log_llm_invoke, provider_response_text


class DeepSeekProvider(BaseLLMProvider):
    """
    DeepSeek LLM提供者（OpenAI 兼容模式）

    通过 DeepSeek OpenAI 兼容接口调用 DeepSeek 系列模型，
    请求/响应格式与 OpenAI Chat Completions API 一致。
    """

    DEFAULT_BASE_URL = "https://api.deepseek.com"

    def __init__(
        self,
        api_key: str,
        model: str = "deepseek-flash",
        base_url: Optional[str] = None,
        enable_thinking: bool = True,
        **kwargs
    ):
        super().__init__(api_key, model, base_url=base_url, **kwargs)
        # 默认开启思考：Agent 主链路依赖思考能力（网关单例所有 deepseek 调用
        # 共用同一实例，实例级默认即主链路默认）。例外是导航选航这类小任务：
        # 思考耗时 20~95s/次且会烧穿小 max_tokens 导致 content 为空（真机教训，
        # 2026-08 人口学会探针），由调用点显式传 enable_thinking=False 关闭
        # （调用级优先于实例默认）。关闭必须用官方参数 thinking.type=disabled
        # （v4-flash 与 v4-pro 均实测生效：95s/3500 token → 1.2s/9 token）。
        # chat_template_kwargs 是 vLLM 本地部署用法，官方 API 不识别。
        self.enable_thinking = enable_thinking
        self.api_url = f"{self.base_url or self.DEFAULT_BASE_URL}/chat/completions"
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _apply_thinking_control(
        self, request_body: Dict[str, Any], enable_thinking: Optional[bool] = None
    ) -> None:
        """按配置注入思考开关（官方 API 参数；chat_template_kwargs 是 vLLM
        本地部署用法，官方 API 不识别，属软提示不保证生效——真机实测）。
        调用级传 enable_thinking 时优先于实例默认。"""
        effective = self.enable_thinking if enable_thinking is None else enable_thinking
        if not effective:
            request_body["thinking"] = {"type": "disabled"}

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 16384,
        enable_thinking: Optional[bool] = None,
        **kwargs
    ) -> Dict[str, Any]:
        request_body = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if tools:
            request_body["tools"] = self._format_tools(tools)
            if tool_choice:
                request_body["tool_choice"] = tool_choice

        self._apply_thinking_control(request_body, enable_thinking=enable_thinking)
        request_body.update(kwargs)

        invoke_id = generate_request_id()
        start_time = time.perf_counter()
        parsed = None

        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                response = await post_chat(
                    client, self.api_url, headers=self.headers, json_body=request_body,
                )
                response.raise_for_status()
                try:
                    result = response.json()
                except ValueError:
                    # 200 但 body 不是合法 JSON：有响应的不可解析结果，保留正文摘要
                    raise ProviderResponseInvalid(
                        f"DeepSeek 响应 JSON 解析失败: {provider_response_text(response.text[:500])}"
                    ) from None
                if not isinstance(result, dict):
                    # 200 但 body 不是 JSON 对象（如字面量 null），带上响应体便于定位
                    raise ProviderResponseInvalid(
                        f"DeepSeek 响应非 JSON 对象: {provider_response_text(response.text[:500])}"
                    )
                # 结构校验失败（choices 缺失/null 元素/message 形态等）同属
                # 「有响应但不可解析」：先校验结构再做字段访问，杜绝
                # AttributeError 逃逸成无响应验证保护导致整批挂起
                ensure_chat_completion_shape(result, display_name="DeepSeek")

            parsed = self._parse_response(result)

            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=result.get("id", invoke_id),
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                response_data=result,
                usage=parsed.get("usage"),
                duration_ms=round(duration_ms, 2),
            )

            return parsed

        except httpx.HTTPStatusError as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                error=f"HTTP {e.response.status_code}: {e.response.text[:2000]}",
                duration_ms=round(duration_ms, 2),
            )
            logger.error("DeepSeek API请求失败: {}", describe_exception(e))
            raise ProviderHTTPError(
                f"DeepSeek API请求失败: {provider_response_text(e.response.text)}", status_code=e.response.status_code,
            ) from None
        except Exception as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                error=describe_exception(e),
                duration_ms=round(duration_ms, 2),
            )
            logger.error("DeepSeek 调用异常: {}", describe_exception(e))
            raise

    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 16384,
        enable_thinking: Optional[bool] = None,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        request_body = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        if tools:
            request_body["tools"] = self._format_tools(tools)
            if tool_choice:
                request_body["tool_choice"] = tool_choice

        self._apply_thinking_control(request_body, enable_thinking=enable_thinking)
        request_body.update(kwargs)

        invoke_id = generate_request_id()
        start_time = time.perf_counter()
        full_content = ""

        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                async with client.stream(
                    "POST",
                    self.api_url,
                    headers=self.headers,
                    json=request_body,
                ) as response:
                    await read_error_body(response)
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if line.startswith("data:"):
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            if data:
                                try:
                                    chunk = json.loads(data)
                                    content = self._extract_stream_content(chunk)
                                    if content:
                                        full_content += content
                                        yield content
                                except json.JSONDecodeError:
                                    continue

            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                response_data={"content": full_content, "stream": True},
                duration_ms=round(duration_ms, 2),
            )

        except httpx.HTTPStatusError as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                error=f"HTTP {e.response.status_code}: {e.response.text[:2000]}",
                duration_ms=round(duration_ms, 2),
            )
            logger.error("DeepSeek 流式API请求失败: {}", describe_exception(e))
            raise ProviderHTTPError(
                f"DeepSeek 流式API请求失败: {provider_response_text(e.response.text)}", status_code=e.response.status_code,
            ) from None
        except Exception as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="deepseek",
                model=self.model,
                request_params=request_body,
                error=describe_exception(e),
                duration_ms=round(duration_ms, 2),
            )
            logger.error("DeepSeek 流式调用异常: {}", describe_exception(e))
            raise

    def _parse_response(self, response: Dict[str, Any]) -> Dict[str, Any]:
        # API 可能返回 "usage": null / "message": null（key 存在但值为 None，
        # .get 的默认值不生效），统一兜底为空 dict，避免 AttributeError
        response = response if isinstance(response, dict) else {}
        choices = response.get("choices") or []
        usage = response.get("usage") or {}
        prompt_details = usage.get("prompt_tokens_details") or {}
        cached_tokens = (
            prompt_details.get("cached_tokens", 0)
            if isinstance(prompt_details, dict)
            else 0
        ) or usage.get("prompt_cache_hit_tokens", usage.get("cached_tokens", 0))

        if choices:
            message = choices[0].get("message") or {}
            content = message.get("content", "")
            reasoning_content = message.get("reasoning_content")
            tool_calls = message.get("tool_calls", [])
            finish_reason = choices[0].get("finish_reason", "stop")
        else:
            content = ""
            reasoning_content = None
            tool_calls = []
            finish_reason = "stop"

        result = {
            "content": content,
            "finish_reason": finish_reason,
            "usage": {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
                "cached_tokens": cached_tokens,
            },
            "request_id": response.get("id", ""),
            "_provider_usage_reported": isinstance(response.get("usage"), dict) and "prompt_tokens" in response["usage"] and "completion_tokens" in response["usage"],
        }

        # Empty thinking text is still a returned field required on the next tool round.
        if isinstance(reasoning_content, str):
            result["reasoning_content"] = reasoning_content

        if tool_calls:
            result["tool_calls"] = [
                {
                    "id": tc.get("id", ""),
                    "type": "function",
                    "function": {
                        "name": tc.get("function", {}).get("name", ""),
                        "arguments": tc.get("function", {}).get("arguments", ""),
                    }
                }
                for tc in tool_calls
            ]
            if finish_reason != "length":
                result["finish_reason"] = "tool_calls"

        return result

    def _extract_stream_content(self, chunk: Dict[str, Any]) -> Optional[str]:
        choices = chunk.get("choices", [])

        if choices:
            delta = choices[0].get("delta", {})
            return delta.get("content", "")

        return None

    def _format_messages(
        self,
        messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        格式化消息，保留 reasoning_content 以兼容 DeepSeek 思考模式。

        DeepSeek 思考模式要求：assistant 消息必须携带 reasoning_content 并在
        后续请求中原样传回，缺失会被 API 以 400 拒绝（The `reasoning_content`
        in the thinking mode must be passed back to the API）。跨提供商
        failover 历史（qwen/zhipu 完成的轮次）不含该字段，因此思考开启时对
        缺失的 assistant 消息补空串兜底——deepseek 自身也可能返回空思考串，
        空串是 API 接受形态（2026-11-03 生产 ai-quotation 事故）。思考关闭
        时不伪造，保持历史行为。
        """
        formatted = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")

            if role == "tool":
                formatted.append({
                    "role": "tool",
                    "tool_call_id": msg.get("tool_call_id", ""),
                    "content": json.dumps(content, ensure_ascii=False) if isinstance(content, dict) else (content if isinstance(content, str) else str(content)),
                })
            elif role == "assistant":
                assistant_msg: Dict[str, Any] = {"role": "assistant"}
                if "tool_calls" in msg:
                    assistant_msg["tool_calls"] = msg.get("tool_calls", [])
                if isinstance(content, (str, list)):
                    assistant_msg["content"] = content
                else:
                    assistant_msg["content"] = str(content)
                if isinstance(msg.get("reasoning_content"), str):
                    assistant_msg["reasoning_content"] = msg["reasoning_content"]
                elif self.enable_thinking:
                    assistant_msg["reasoning_content"] = ""
                formatted.append(assistant_msg)
            elif isinstance(content, list):
                formatted.append({"role": role, "content": content})
            else:
                formatted.append({"role": role, "content": str(content)})

        return formatted
