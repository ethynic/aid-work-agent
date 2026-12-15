"""
智谱GLM LLM提供者

实现智谱AI GLM系列模型的API对接
"""

import json
import time
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from loguru import logger

from .base import BaseLLMProvider, ensure_chat_completion_shape
from ..errors import ProviderHTTPError, ProviderResponseInvalid, read_error_body
from ..error_detail import describe_exception
from ..llm_call_logger import generate_request_id, log_llm_invoke, provider_response_text


class ZhipuProvider(BaseLLMProvider):
    """
    智谱GLM LLM提供者（OpenAI 兼容模式）

    支持智谱GLM系列模型的 API 调用，请求/响应格式与 OpenAI Chat Completions API 一致。
    """

    # 默认 API 端点，可通过 base_url 覆盖
    DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"

    def __init__(
        self,
        api_key: str,
        model: str = "GLM-5.3-Flash",
        base_url: Optional[str] = None,
        **kwargs
    ):
        """
        初始化智谱GLM提供者

        Args:
            api_key: 智谱AI API Key
            model: 模型名称
            base_url: API 基础 URL
            **kwargs: 其他配置参数
        """
        super().__init__(api_key, model, base_url=base_url, **kwargs)
        self.api_url = f"{self.base_url or self.DEFAULT_BASE_URL}/chat/completions"
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    
    async def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 16384,
        logical_model: Optional[str] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """
        发送对话请求
        
        Args:
            messages: 消息列表
            tools: 工具定义列表
            tool_choice: 工具选择策略
            temperature: 温度参数
            max_tokens: 最大生成token数
            **kwargs: 其他参数
        
        Returns:
            标准化的响应字典
        """
        # 构建请求体（智谱GLM使用OpenAI兼容格式）
        request_body = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        
        # 添加工具定义
        if tools:
            request_body["tools"] = self._format_tools(tools)
            if tool_choice:
                request_body["tool_choice"] = tool_choice
        
        # 合并额外参数
        request_body.update(kwargs)
        
        invoke_id = generate_request_id()
        start_time = time.perf_counter()
        parsed = None
        
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.post(
                    self.api_url,
                    headers=self.headers,
                    json=request_body,
                )
                response.raise_for_status()
                try:
                    result = response.json()
                except ValueError:
                    # 200 但 body 不是合法 JSON：有响应的不可解析结果，保留正文摘要
                    raise ProviderResponseInvalid(
                        f"智谱GLM响应 JSON 解析失败: {provider_response_text(response.text[:500])}"
                    ) from None
                if not isinstance(result, dict):
                    # 200 但 body 不是 JSON 对象（如字面量 null），带上响应体便于定位
                    raise ProviderResponseInvalid(
                        f"智谱GLM响应非 JSON 对象: {provider_response_text(response.text[:500])}"
                    )
                # 结构校验失败（choices 缺失/null 元素/message 形态等）同属
                # 「有响应但不可解析」：先校验结构再做字段访问，杜绝
                # AttributeError 逃逸成无响应验证保护导致整批挂起
                ensure_chat_completion_shape(result, display_name="智谱GLM")

            parsed = self._parse_response(result)
            # Runner 会用授权模型写入回执，必须在覆盖前核对网关实际返回的身份。
            if logical_model is not None and "model" in result:
                reported = result["model"]
                if not isinstance(reported, str) or reported.casefold() not in {
                    logical_model.casefold(), self.model.casefold(),
                }:
                    raise ProviderResponseInvalid("智谱GLM返回的模型与请求不一致")

            # 后端日志：记录LLM调用
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=result.get("id", invoke_id),
                provider="zhipu",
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
                provider="zhipu",
                model=self.model,
                request_params=request_body,
                error=f"HTTP {e.response.status_code}: {e.response.text[:2000]}",
                duration_ms=round(duration_ms, 2),
            )
            logger.error("智谱GLM API请求失败: {}", describe_exception(e))
            raise ProviderHTTPError(
                f"智谱GLM API请求失败: {provider_response_text(e.response.text)}", status_code=e.response.status_code,
            ) from None
        except Exception as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="zhipu",
                model=self.model,
                request_params=request_body,
                error=describe_exception(e),
                duration_ms=round(duration_ms, 2),
            )
            logger.error("智谱GLM调用异常: {}", describe_exception(e))
            raise
    
    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 16384,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        流式对话
        
        Args:
            messages: 消息列表
            tools: 工具定义列表
            tool_choice: 工具选择策略
            temperature: 温度参数
            max_tokens: 最大生成token数
            **kwargs: 其他参数
        
        Yields:
            流式输出的文本片段
        """
        request_body = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        
        if tools:
            request_body["tools"] = self._format_tools(tools)
        
        request_body.update(kwargs)
        
        invoke_id = generate_request_id()
        start_time = time.perf_counter()
        full_content = ""
        
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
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
            
            # 后端日志：记录流式LLM调用成功
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="zhipu",
                model=self.model,
                request_params=request_body,
                response_data={"content": full_content, "stream": True},
                duration_ms=round(duration_ms, 2),
            )
        
        except httpx.HTTPStatusError as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="zhipu",
                model=self.model,
                request_params=request_body,
                error=f"HTTP {e.response.status_code}: {e.response.text[:2000]}",
                duration_ms=round(duration_ms, 2),
            )
            logger.error("智谱GLM流式API请求失败: {}", describe_exception(e))
            raise ProviderHTTPError(
                f"智谱GLM流式API请求失败: {provider_response_text(e.response.text)}", status_code=e.response.status_code,
            ) from None
        except Exception as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_llm_invoke(
                request_id=invoke_id,
                provider="zhipu",
                model=self.model,
                request_params=request_body,
                error=describe_exception(e),
                duration_ms=round(duration_ms, 2),
            )
            logger.error("智谱GLM流式调用异常: {}", describe_exception(e))
            raise

    def _parse_response(self, response: Dict[str, Any]) -> Dict[str, Any]:
        """
        解析智谱GLM响应为标准格式
        
        Args:
            response: 智谱GLM API响应
        
        Returns:
            标准化的响应字典
        """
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
            tool_calls = message.get("tool_calls", [])
            finish_reason = choices[0].get("finish_reason", "stop")
        else:
            content = ""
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
        
        # 处理工具调用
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
        """
        从流式响应块中提取内容
        
        Args:
            chunk: 流式响应块
        
        Returns:
            文本内容或None
        """
        choices = chunk.get("choices", [])
        
        if choices:
            delta = choices[0].get("delta", {})
            return delta.get("content", "")
        
        return None
