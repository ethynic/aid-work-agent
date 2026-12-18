"""
追踪数据收集器 — 在 SSE handler 的 async for 循环中旁路收集追踪数据。

不修改 agent.py，通过事件流的 type 字段识别并记录每个步骤。
所有 input/output 数据完整保存，不截断。
"""

import hashlib
import os
import socket
import time
import uuid
import json
from typing import Optional, Dict, List
from dataclasses import dataclass, field
from loguru import logger

# 前缀指纹链长上限：超过则只保留前 512 条（失配定位主要看前缀起始段）
_PREFIX_CHAIN_MAX = 512


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8', 'ignore')).hexdigest()[:8]


def _llm_prefix_fingerprint(system_prompt, messages) -> Dict:
    """LLM 输入前缀指纹（跨轮缓存失配排查，2026-12-17）。

    背景：DeepSeek 前缀缓存按请求前缀精确匹配，跨轮前缀任一消息内容/顺序
    变化都会导致整段历史按未缓存价计费（单轮 10+ 积分）。obs span 只存
    summary，无法定位失配消息，这里对每次 llm_call 记录：
    - system_prompt_hash：系统提示词哈希（失配在 system 段即可发现）
    - chain：逐消息链式哈希 h[i]=H(h[i-1]+message_i)，对比相邻两轮找到
      第一个分歧下标，即前缀失配的第一条消息
    - spec：逐消息 "role首字母:content长度" 串，辅助区分「内容变」与「消息增删」
    - hostname/pid：worker 进程标识（内存窗口 vs DB 重建切换排查）

    只存哈希与长度，不存内容，无敏感信息泄露；整字典序列化哈希涵盖
    tool_calls/tool_call_id/reasoning_content 等所有进入 prompt 的字段。
    """
    chain: List[str] = []
    spec: List[str] = []
    prev = ''
    for m in (messages or [])[:_PREFIX_CHAIN_MAX]:
        if isinstance(m, dict):
            role = str(m.get('role') or '?')
            content = m.get('content')
            content_len = len(content) if isinstance(content, str) else len(
                json.dumps(content, ensure_ascii=False, default=str)) if content is not None else 0
            item_hash = _short_hash(json.dumps(m, ensure_ascii=False, sort_keys=True, default=str))
        else:
            role, content_len, item_hash = '?', 0, _short_hash(str(m))
        prev = _short_hash(prev + item_hash)
        chain.append(prev)
        spec.append(f"{role[:1]}:{content_len}")
    return {
        'system_prompt_hash': _short_hash(system_prompt or ''),
        'chain': chain,
        'spec': ','.join(spec),
        'hostname': socket.gethostname(),
        'pid': os.getpid(),
    }


@dataclass
class SpanRecord:
    """一个工具调用的追踪记录"""
    span_id: str
    name: str
    start_time: float
    span_type: str = 'span'          # span / generation / context_compressed
    tool_args: Optional[str] = None
    end_time: Optional[float] = None
    result: Optional[str] = None
    success: bool = True
    # 失败时的单行错误摘要（提取自 result JSON 的 error/error_code 字段），
    # 落库到 obs_spans.error_message，免去排查时逐个翻 output JSON
    error_message: Optional[str] = None
    status: Optional[str] = None  # Incomplete/parked spans are not successful completions.
    duration_ms: int = 0
    # LLM 调用专用字段（仅 generation span 使用）
    model: Optional[str] = None
    provider: Optional[str] = None
    usage: Optional[Dict] = None
    request_id: Optional[str] = None
    # 上下文压缩专用字段（仅 context_compressed span 使用，Phase 7 §7.1）
    # 前端根据 span_type='context_compressed' 渲染为紫色独立 span
    compression_info: Optional[Dict] = None


def _extract_error_message(result) -> Optional[str]:
    """从失败结果中提取单行错误摘要（obs_spans.error_message 用），超长截断。"""
    if isinstance(result, dict):
        err = result.get('error') or result.get('error_code') or result.get('message')
        if err:
            text = str(err).strip().replace('\r', ' ').replace('\n', ' | ')
            return text[:500] or None
    return None


@dataclass
class TraceRecord:
    """一次完整请求的追踪记录"""
    trace_id: str
    session_id: str
    tenant_id: str
    user_id: str
    subagent_id: Optional[str]
    input: str
    source_type: str = 'chat'
    start_time: float = 0.0
    status: str = 'running'
    output: Optional[str] = None
    error_message: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    spans: List[SpanRecord] = field(default_factory=list)
    total_tokens: int = 0
    # 真实积分成本：初始 0，由 session_record.save() 算出 credit_cost 后回填
    # （内存 + DB 双写，覆盖 trace_persist worker 先后写入两种时序）。
    # 仅作观测统计口径，不是计费权威（最终金额以 billing / chat_records 链路为准）。
    total_cost: float = 0
    model: Optional[str] = None
    provider: Optional[str] = None
    agent_iterations: int = 0
    duration_ms: int = 0
    # 关联 channel_messages.message_id，用于 monitor.py 精确匹配撤回状态。
    # process_and_persist 在写入 channel_messages 后回填（覆盖 worker 未处理 + 已处理两种时序）。
    # 历史该字段为 NULL，monitor.py 不显示撤回标记（用户已确认接受降级）。
    user_message_id: Optional[str] = None
    metadata: Dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.start_time:
            self.start_time = time.time()


class TraceCollector:
    """
    追踪数据收集器 — 在 SSE handler 的 async for 循环中旁路调用。

    不修改 agent.py，通过事件流的 type 字段识别并记录每个步骤。
    所有 input/output 数据完整保存，不截断。
    """

    def __init__(self, session_id: str, tenant_id: str, user_id: str,
                 input_msg: str, source_type: str = 'chat',
                 subagent_id: str = None):
        self.trace = TraceRecord(
            trace_id=f"tr_{uuid.uuid4().hex[:16]}",
            session_id=session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            subagent_id=subagent_id,
            input=input_msg,
            source_type=source_type,
        )
        self._active_spans: Dict[str, SpanRecord] = {}
        self._tool_name_counter: Dict[str, int] = {}
        self._last_llm_span: Optional[SpanRecord] = None  # 记录上一个 generation span，供新事件到达时精简

    @property
    def trace_id(self) -> str:
        """当前 trace 的唯一 ID，用于回填 user_message_id 时定位记录"""
        return self.trace.trace_id

    def set_user_message_id(self, mid: Optional[str]):
        """
        回填 user_message_id（关联 channel_messages.message_id）。

        process_and_persist 在 add_messages_batch_transactional 拿到 created_ids[0]
        后调用，覆盖 trace_persist worker 尚未处理的场景。worker 已处理的情况
        由 trace_persist.update_user_message_id UPDATE 数据库补救。

        失败不抛异常（trace_collector 的所有操作都不应影响业务）。
        """
        try:
            self.trace.user_message_id = mid
        except Exception as e:
            logger.debug(f"set_user_message_id failed (trace_id={self.trace.trace_id}): {e}")

    def set_merge_semantics(self, *, termination_reason=None, merge_role=None):
        """记录可选消息合并语义；失败不得影响业务。"""
        try:
            if termination_reason:
                self.trace.metadata["termination_reason"] = termination_reason
            if merge_role:
                self.trace.metadata["merge_role"] = merge_role
        except Exception as e:
            logger.debug(f"set_merge_semantics failed (trace_id={self.trace.trace_id}): {e}")

    def on_event(self, event: dict):
        """处理从 agent.process_message() yield 出来的每个事件"""
        event_type = event.get("type")

        if event_type == "tool_start":
            self._handle_tool_start(event)
        elif event_type == "tool_result":
            self._handle_tool_result(event)
        elif event_type == "llm_call":
            self._handle_llm_call(event)
        elif event_type == "context_compressed":
            # Phase 7 §7.1：压缩完成事件 → 紫色独立 span
            self._handle_context_compressed(event)
        elif event_type == "response":
            data = event.get("data", "")
            if self.trace.output:
                self.trace.output += data
            else:
                self.trace.output = data
        elif event_type == "clarification":
            self.trace.tags.append("clarification")
        elif event_type == "cancelled":
            self.trace.status = "cancelled"
            self.trace.tags.append("cancelled")
            try:
                self.trace.metadata["termination_reason"] = "user_cancelled"
            except Exception:
                pass

    def on_error(self, error: str):
        """Agent 执行出错时调用"""
        self.trace.status = "failed"
        self.trace.error_message = error
        self.trace.tags.append("error")

    def on_execution_error(self, error: Exception):
        """Record a stopped execution without exposing raw provider/DB exceptions.

        Runner persistence remains authoritative for failed vs interrupted status.
        Only known internal codes are copied; all other errors retain their class.
        """
        known = {
            'COVERED_USAGE_OWNER_REQUIRED', 'DOMAIN_USAGE_OWNER_MISMATCH',
            'DOMAIN_MODEL_PHASE_NOT_STARTED', 'DOMAIN_MODEL_PURPOSE_INVALID',
            'LOCAL_PHASE_INTENT_CHANGED', 'LOCAL_RESUME_ITEM_OWNER_MISMATCH',
            'LOCAL_MODEL_RECEIPT_VERIFICATION_REQUIRED', 'LOCAL_MODEL_RECEIPT_OWNER_MISMATCH',
            'LOCAL_INVOCATION_OWNER_VERIFICATION_REQUIRED',
            'LOCAL_RESUME_CONTINUATION_PROOF_INVALID',
        }
        raw_code = error.args[0] if error.args else None
        code = raw_code if isinstance(raw_code, str) and raw_code in known else 'EXECUTION_INTERRUPTED'
        self.trace.error_message = code
        self.trace.metadata['execution_error_kind'] = type(error).__name__
        if 'error' not in self.trace.tags:
            self.trace.tags.append('error')
        now = time.time()
        for span in self._active_spans.values():
            span.end_time = now
            span.duration_ms = max(0, int((now - span.start_time) * 1000))
            span.success = False
            span.status = 'failed'
            span.result = json.dumps({'error_code': code, 'execution_stopped': True})
            span.error_message = str(code).strip().replace('\n', ' | ')[:500] or None
        self._active_spans.clear()

    def on_llm_failure(self, fact: dict):
        """失败的 LLM 调用补记失败 generation span（异常路径不发 llm_call 事件）。

        fact 为 engine 挂在异常对象上的 model_call_fact；start_ts/end_ts 缺省时
        按 now-duration 反推窗口。整体 best-effort，任何异常吞掉不影响业务流。
        """
        try:
            if not fact:
                return
            duration_ms = int(fact.get("duration_ms") or 0)
            start_ts = fact.get("start_ts")
            end_ts = fact.get("end_ts")
            if start_ts is None or end_ts is None:
                now = time.time()
                start_ts = now - duration_ms / 1000.0
                end_ts = now
            summary = {
                "error_code": fact.get("error_code") or "LLM_CALL_FAILED",
                "call_id": fact.get("call_id"),
                "execution_id": fact.get("execution_id"),
                "iteration": fact.get("iteration"),
            }
            self.trace.spans.append(SpanRecord(
                span_id=f"sp_{uuid.uuid4().hex[:16]}",
                name="llm_call",
                start_time=start_ts,
                end_time=end_ts,
                span_type='generation',
                result=json.dumps(summary, ensure_ascii=False),
                duration_ms=duration_ms,
                success=False,
                error_message=str(summary.get("error_code") or "LLM_CALL_FAILED"),
            ))
            self.trace.tags.append("llm_error")
        except Exception as e:
            logger.debug(f"on_llm_failure failed (trace_id={self.trace.trace_id}): {e}")

    def on_complete(self, record_service=None, *, persist_sync=False):
        """
        请求完成时调用。从 SessionRecordService 获取 LLM 调用数据，
        然后将完整 trace + spans 异步持久化。
        """
        self.trace.duration_ms = int((time.time() - self.trace.start_time) * 1000)
        if self.trace.status == "running":
            self.trace.status = "completed"

        if record_service:
            self.trace.total_tokens = record_service.total_token_count
            # 模型展示口径并入图片生成模型（runner 投影的 model 已含，legacy 从 usage_breakdown 取）
            image_model = None
            breakdown = getattr(record_service, "usage_breakdown", None)
            if isinstance(breakdown, dict):
                image_model = (breakdown.get("image") or {}).get("model")
            display_models = sorted({m for m in (record_service.model, image_model) if m})
            self.trace.model = ",".join(display_models) if display_models else None
            self.trace.provider = record_service.provider
            self.trace.agent_iterations = record_service.agent_iterations

        # 兜底关闭未闭合 span：generation/context_compressed 创建时已带完整窗口，
        # 正常路径这里只会关掉异常中断遗留的工具 span（tool_start 后无 tool_result）
        now = time.time()
        for span in self.trace.spans:
            if span.end_time is None:
                span.end_time = now
                span.duration_ms = int((now - span.start_time) * 1000)
                span.success = False
                span.status = self.trace.status if self.trace.status in {
                    'waiting', 'paused', 'interrupted', 'cancelled'} else 'failed'
                if span.result is None:
                    span.result = json.dumps({'execution_stopped': True, 'status': span.status})
                    span.error_message = f"execution_stopped: {span.status}"
        self._active_spans.clear()

        # 异步持久化
        try:
            if persist_sync:
                from src.core.trace_persist import persist_now
                persist_now(self.trace)
            else:
                from src.core.trace_persist import schedule_persist
                schedule_persist(self.trace)
        except Exception as e:
            logger.warning(f"Trace persist scheduling failed: {e}")

    def _handle_tool_start(self, event: dict):
        tool_name = event.get("toolName", "unknown")
        tool_args = event.get("toolArgs", {})
        started_ts = event.get("started_ts")

        count = self._tool_name_counter.get(tool_name, 0) + 1
        self._tool_name_counter[tool_name] = count

        span_id = f"sp_{uuid.uuid4().hex[:16]}"
        span = SpanRecord(
            span_id=span_id,
            name=f"tool:{tool_name}",
            # 优先用引擎侧开始时刻，把 checkpoint 落库等消费端时延排除在 span 外；
            # 字段缺省（旧事件/其他生产者）回退消费端时钟
            start_time=started_ts if started_ts is not None else time.time(),
            tool_args=json.dumps(tool_args, ensure_ascii=False),
        )
        self._active_spans[f"{tool_name}_{count}"] = span
        self.trace.spans.append(span)

    def _handle_tool_result(self, event: dict):
        tool_name = event.get("toolName", "unknown")
        result = event.get("result", {})
        success = event.get("success", True)

        count = self._tool_name_counter.get(tool_name, 1)
        key = f"{tool_name}_{count}"
        span = self._active_spans.get(key)

        if not span:
            # 断点恢复场景：恢复路径直接从 fact 构造结果，无配对 tool_start。
            # 用事件数据补一个已完成 span，避免恢复执行丢 span；计时字段缺省
            # 时 ended=now、duration=0（零宽兜底）。
            ended_ts = event.get("ended_ts")
            if ended_ts is None:
                ended_ts = time.time()
            duration_ms = event.get("duration_ms")
            span = SpanRecord(
                span_id=f"sp_{uuid.uuid4().hex[:16]}",
                name=f"tool:{tool_name}",
                start_time=ended_ts - (duration_ms or 0) / 1000.0,
                end_time=ended_ts,
                result=json.dumps(result, ensure_ascii=False),
                success=success,
                duration_ms=int(duration_ms or 0),
            )
            self.trace.spans.append(span)
            if not success:
                self.trace.tags.append("tool_error")
                span.error_message = _extract_error_message(result)
            return

        ended_ts = event.get("ended_ts")
        span.end_time = ended_ts if ended_ts is not None else time.time()
        duration_ms = event.get("duration_ms")
        span.duration_ms = (int(duration_ms) if duration_ms is not None
                            else int((span.end_time - span.start_time) * 1000))
        span.result = json.dumps(result, ensure_ascii=False)
        span.success = success
        if not success:
            self.trace.tags.append("tool_error")
            span.error_message = _extract_error_message(result)
        del self._active_spans[key]

    def _handle_llm_call(self, event: dict):
        """处理 LLM 调用事件。

        每次调用都保留一个 span（时间线完整可诊断）：非最后一次以精简摘要落列
        （不含全量 messages，避免长会话下 span 体积成倍膨胀）；最后一次保留
        完整输入，供 Trace 详情页查看最后一次 LLM 上下文。
        """
        messages = event.get("messages", [])
        tools = event.get("tools", [])
        system_prompt = event.get("system_prompt", "")
        response_content = event.get("response_content", "")
        usage = event.get("usage", {})
        # or 0 兜底键存在但值为 None 的情况：下游 now - duration/1000 不允许 None
        duration_ms = int(event.get("duration_ms") or 0)

        # 事件到达时调用已结束，到达时刻不是真实起点：优先用引擎侧墙钟起止
        # （start_ts/end_ts），缺省（旧事件/其他生产者）按 now-duration/now 反推；
        # duration_ms 恒取事件值，on_complete 不得覆盖。
        start_ts = event.get("start_ts")
        end_ts = event.get("end_ts")
        if start_ts is None or end_ts is None:
            now = time.time()
            start_ts = now - duration_ms / 1000.0
            end_ts = now

        # 构造完整的 LLM 输入（system_prompt + messages + tools）
        llm_input = {
            "system_prompt": system_prompt,
            "messages": messages,
        }
        if tools:
            llm_input["tools"] = tools
        # 前缀指纹：完整输入 span 也带上，与精简 span 字段口径一致（只加键不改原结构）
        try:
            llm_input["prefix_fingerprint"] = _llm_prefix_fingerprint(system_prompt, messages)
        except Exception as fe:
            logger.debug(f"prefix fingerprint build failed: {fe}")

        span = SpanRecord(
            span_id=f"sp_{uuid.uuid4().hex[:16]}",
            name="llm_call",
            start_time=start_ts,
            end_time=end_ts,
            span_type='generation',
            tool_args=json.dumps(llm_input, ensure_ascii=False),
            result=response_content,
            duration_ms=duration_ms,
            success=True,
            model=event.get("model"),
            provider=event.get("provider"),
            usage=usage,
            request_id=event.get("request_id"),
        )

        # 上一次调用已确定不是最后一次：原地精简（保留列表中的时间顺序）
        if self._last_llm_span is not None:
            self._lean_llm_span(self._last_llm_span)
        span_record = span
        # 按事件到达顺序立即落列；最后一次保持全量输入
        self.trace.spans.append(span_record)
        self._last_llm_span = span

    @staticmethod
    def _lean_llm_span(span: "SpanRecord"):
        """把历史 generation span 的输入压缩为摘要（保留计时/用量诊断价值）。"""
        try:
            payload = json.loads(span.tool_args or '{}')
        except Exception:
            payload = {}
        messages = payload.get('messages') or []
        summary = {
            'summary_only': True,
            'message_count': len(messages),
            'has_tools': bool(payload.get('tools')),
            'system_prompt_chars': len(payload.get('system_prompt') or ''),
            'messages_chars': sum(len(str(item.get('content') or '')) for item in messages
                                  if isinstance(item, dict)),
        }
        # 前缀指纹：完整输入被精简掉后，链式哈希保留跨轮失配定位能力
        try:
            summary['prefix_fingerprint'] = (
                payload.get('prefix_fingerprint')
                or _llm_prefix_fingerprint(payload.get('system_prompt'), messages)
            )
        except Exception:
            pass
        span.tool_args = json.dumps(summary, ensure_ascii=False)

    def _handle_context_compressed(self, event: dict):
        """处理上下文压缩完成事件（Phase 7 §7.1）。

        创建一个独立的 span，span_type='context_compressed'，前端识别此 type
        并渲染为紫色（区别于 LLM 蓝色 / Tool 绿色）。所有压缩元数据保存在
        compression_info 字段，trace 详情页展开后可看到。
        """
        now = time.time()
        duration_ms = int(event.get("duration_ms") or 0)
        # 起止时间反推：end=now，start=end-duration
        start_time = now - (duration_ms / 1000.0 if duration_ms else 0)
        info = {
            "summary_id": event.get("summary_id", ""),
            "compressed_message_count": event.get("compressed_message_count", 0),
            "original_token_count": event.get("original_token_count", 0),
            "compressed_token_count": event.get("compressed_token_count", 0),
            "compression_ratio": event.get("compression_ratio", 0.0),
            "fallback_used": bool(event.get("fallback_used", False)),
            "trigger_reason": event.get("trigger_reason", ""),
            "summary_truncated": bool(event.get("summary_truncated", False)),
        }
        span_usage = None
        prompt_tokens = int(event.get("llm_prompt_tokens") or 0)
        completion_tokens = int(event.get("llm_completion_tokens") or 0)
        if prompt_tokens or completion_tokens:
            span_usage = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_tokens": int(event.get("llm_cached_tokens") or 0),
            }
        span = SpanRecord(
            span_id=f"sp_{uuid.uuid4().hex[:16]}",
            name="context_compressed",
            start_time=start_time,
            # 创建时即闭合，避免被兜底循环拖延到 trace 结束
            end_time=now,
            span_type='context_compressed',
            tool_args=json.dumps(
                {"trigger_reason": info["trigger_reason"]},
                ensure_ascii=False,
            ),
            result=json.dumps(info, ensure_ascii=False),
            duration_ms=duration_ms,
            success=True,
            model=event.get("llm_model"),
            provider=event.get("llm_provider"),
            usage=span_usage,
            compression_info=info,
        )
        self.trace.spans.append(span)
        self.trace.tags.append("context_compressed")
        if info["fallback_used"]:
            self.trace.tags.append("compression_fallback")
