"""
通义 text-embedding-v3 Embedding 客户端
"""

import asyncio
import re
import time
from collections import deque
from typing import List

import numpy as np
import requests.exceptions
from dashscope import TextEmbedding
from loguru import logger

# 可重试的瞬时网络异常：DashScope SDK 用模块级 requests.Session 单例复用 keep-alive
# 连接，长期空闲后被服务端关闭，下次复用即抛 ConnectionError(RemoteDisconnected)。
# 这些异常重试时 SDK 会丢弃死连接、建新连接，第二次基本必中。
_RETRYABLE_EXC = (
    requests.exceptions.ConnectionError,    # 含 RemoteDisconnected / ConnectionReset
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

# 可重试的阿里云业务层错误码前缀：InternalError.* 为服务端内部算力/管线抖动
# （如 InternalError.Algo.Embedding_pipeline_Error），与请求内容无关，延迟重试即可恢复。
# 其余业务错误（InvalidApiKey / InvalidParameter 等鉴权参数类）重试无意义，直接失败。
_RETRYABLE_BUSINESS_ERROR_PREFIXES = ("InternalError",)

# 可重试的业务层限流关键词（匹配 code+message）：并发嵌入下 TPM 突发限流
# （Allocated quota exceeded / Throttling.* / rate limit）逐请求抖动出现，
# 退避后单条重试即可恢复；若为持续性额度耗尽，重试 1 次仍失败则任务失败。
_RETRYABLE_BUSINESS_ERROR_KEYWORDS = (
    "allocated quota exceeded",
    "throttling",
    "rate limit",
)

# 业务错误重试前的等待秒数（限流类走更长的退避）
_BUSINESS_RETRY_DELAY_SECONDS = 2
_RATE_LIMIT_RETRY_DELAY_SECONDS = 10

# 瞬时错误关键字（兜底匹配未被 isinstance 覆盖的子类或被包装异常）
_TRANSIENT_KEYWORDS = (
    "connection aborted",
    "remote disconnected",
    "connection reset",
    "connection refused",
    "timed out",
    "connection closed",
)


def _is_transient_error(error: Exception) -> bool:
    """判断是否为可重试的瞬时网络错误"""
    if isinstance(error, _RETRYABLE_EXC):
        return True
    msg = str(error).lower()
    return any(kw in msg for kw in _TRANSIENT_KEYWORDS)


# 会导致 Embedding API 报错或污染检索的异常字符清洗，统一在 src/core/text_sanitizer.py
from src.core.text_sanitizer import sanitize_texts as _sanitize_texts


class _SlidingWindowRateLimiter:
    """进程级滑动窗口限速器（按 token 预算节流，asyncio 安全）

    背景：DashScope text-embedding-v3 为静态限流（官方不可提额）：
    TPM 1,200,000 tokens/分钟，且可能按秒级 TPS=TPM/60 执行——并发嵌入把
    瞬时速率推到 ~19k tokens/s 时贴着 20k TPS 上限，偶发单批被拒
    （Allocated quota exceeded，诺度 2026-12-11）。客户端按配额 70% 预算
    主动限速，稳态远离合限线。
    """

    def __init__(self, max_tokens_per_sec: float):
        self._max = max_tokens_per_sec
        self._events: deque = deque()  # (monotonic_ts, tokens)
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float) -> None:
        """获取 tokens 配额；窗口内余量不足时等待最早事件滑出窗口

        单笔请求超过整秒预算时（如超大 chunk 批），等窗口清空后放行——
        不可能凑够配额，死等会死循环。
        """
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._events and now - self._events[0][0] > 1.0:
                    self._events.popleft()
                used = sum(t for _, t in self._events)
                if used + tokens <= self._max or not self._events:
                    self._events.append((now, tokens))
                    return
                wait = self._events[0][0] + 1.0 - now
            await asyncio.sleep(max(wait, 0.01))


# DashScope 静态配额（ext/qwen-llm-rate-limit.md 文本向量段）：
# text-embedding-v3 TPM 1.2M（秒级 TPS 20k），按 70% 预算限速
_EMBED_TPS_BUDGET = 20000 * 0.7  # 14000 tokens/s

# 进程级单例：限流按主账号+模型维度计算，同一进程内所有调用方（知识库上传、
# wechat_mp、租户内容同步、检索查询向量）共享同一 API Key 配额
_EMBED_RATE_LIMITER = _SlidingWindowRateLimiter(_EMBED_TPS_BUDGET)


def _extract_usage_tokens(resp) -> int:
    """从 DashScope TextEmbedding 响应中提取 usage token 数

    DashScope 返回的 usage 是 dict 形式（如 {"total_tokens": 9}），而非带
    .tokens 属性的对象。兼容两种形态：
    - dict：读 total_tokens（优先）或 tokens
    - 对象：读 .total_tokens（优先）或 .tokens

    提取失败返回 0（调用方按 0 处理，即不计费）。
    """
    usage = getattr(resp, "usage", None)
    if usage is None:
        return 0
    if isinstance(usage, dict):
        tokens = usage.get("total_tokens") or usage.get("tokens")
    else:
        tokens = getattr(usage, "total_tokens", None) or getattr(usage, "tokens", None)
    if isinstance(tokens, (int, float)) and tokens > 0:
        return int(tokens)
    return 0


def _observed_embedding_usage(resp):
    """Preserve raw counts for the authoritative receipt validator."""
    usage = getattr(resp,'usage',None)
    if isinstance(usage,dict):
        tokens = usage.get('total_tokens',usage.get('tokens'))
    else:
        tokens = getattr(usage,'total_tokens',getattr(usage,'tokens',None))
    return {'tokens':tokens} if tokens is not None else None


def sanitize_error_info(error_msg: str) -> str:
    """过滤错误信息中的敏感信息"""
    if not error_msg:
        return error_msg
    sensitive_patterns = [
        r'password["\s:=]+\S+',
        r'passwd["\s:=]+\S+',
        r'secret["\s:=]+\S+',
        r'token["\s:=]+\S+',
        r'api[_-]?key["\s:=]+\S+',
        r'access[_-]?key["\s:=]+\S+',
        r'private[_-]?key["\s:=]+\S+',
        r'auth[_-]?token["\s:=]+\S+',
    ]
    sanitized = error_msg
    for pattern in sensitive_patterns:
        sanitized = re.sub(
            pattern,
            lambda m: m.group(0).split('=')[0] + '=***',
            sanitized,
            flags=re.IGNORECASE
        )
    return sanitized


class TextEmbeddingV3Client:
    """通义 text-embedding-v3 客户端"""

    def __init__(self, api_key: str):
        if not api_key:
            raise ValueError("Embedding API key 未配置，请检查 EMBEDDING_API_KEY 环境变量")
        import dashscope
        dashscope.api_key = api_key
        self._api_key = api_key  # 保存 key 用于日志
        self.model = "text-embedding-v3"
        self.dimension = 1024
        # 最近一次调用累加的 usage tokens（供调用方读取以接入计费）
        self.last_usage_tokens: int = 0

    async def embed_batch(
        self, texts: List[str], batch_size: int = 10, concurrency: int = 4
    ) -> "np.ndarray":
        """
        批量向量化（自动分批 + 批间并发，避免超限）

        返回 float32 numpy 矩阵（N, dimension）：万级 chunk 场景下若以
        List[List[float]] 整批积累 Python float 对象，40251 chunk x 1024 维
        约 1.3GB（诺度 2026-12-11 OOM 事故爆点），float32 矩阵仅约 165MB。
        单向量消费方用 embed()/embed_sync()（返回 Python list，契约不变）。

        批间并发（默认 4 路，信号量控制）：串行嵌入 40251 chunk 实测约 22 分钟
        （~30 chunk/s），并发 4 路压到 ~6 分钟；瞬时网络错误重试逻辑不变。

        Args:
            texts: 文本列表
            batch_size: 每批大小，默认 10（API 限制）
            concurrency: 批间并发数，默认 4

        Returns:
            float32 numpy 矩阵，shape=(len(texts), dimension)，顺序与输入一致
        """
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)

        semaphore = asyncio.Semaphore(max(1, concurrency))

        async def _run_batch(batch: List[str]) -> "np.ndarray":
            # 客户端限速：按字符数保守估算输入 token（CJK 约 1 字 1 token，
            # 英文高估只会更慢不会超限），静态配额 1.2M TPM 下按 70% 预算节流
            await _EMBED_RATE_LIMITER.acquire(sum(len(t) for t in batch))
            async with semaphore:
                embeddings = await self._embed_single_batch(batch)
                # 逐批转 float32，Python float 只在单批内短暂驻留，不整批积累
                return np.asarray(embeddings, dtype=np.float32)

        batch_tasks = [
            asyncio.ensure_future(_run_batch(texts[i:i + batch_size]))
            for i in range(0, len(texts), batch_size)
        ]
        try:
            batch_arrays = await asyncio.gather(*batch_tasks)
        except Exception:
            # 快速失败：取消其余批次（含在等信号量的），终止孤儿请求继续烧配额
            # （2026-12-11 诺度：首个批次配额超限失败后，其余 ~4000 批无人取消
            # 仍并发轰 API，孤儿嵌入白烧百万级 token）
            for t in batch_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*batch_tasks, return_exceptions=True)
            raise

        if not batch_arrays:
            return np.empty((0, self.dimension), dtype=np.float32)
        return np.vstack(batch_arrays)

    def _call_dashscope_with_retry(self, texts):
        """调用 DashScope TextEmbedding.call，含 2 次重试覆盖 keep-alive 死连接

        仅 wrap HTTP 传输层调用；resp.status_code 业务错误由外层处理（业务错误不可重试）。
        """
        last_exc = None
        # embed_sync 传入 str；必须先归一化为列表再做 sanitize，
        # 否则 _sanitize_texts 会把字符串拆成单字符列表导致 batch 超限 400
        if isinstance(texts, str):
            texts = [texts]
        texts = _sanitize_texts(texts, source="embedding_input")
        for attempt in range(1, 4):  # 1 + 2 = 3 次尝试
            try:
                from src.llm.call_observer import observed_call_sync
                return observed_call_sync(TextEmbedding.call, provider='dashscope', model=self.model,
                    owner='embedding', purpose='embedding',
                    kwargs=dict(model=self.model, input=texts, parameters={
                        'text_type':'document', 'dimension':self.dimension}),
                    normalize=lambda response: {'usage': _observed_embedding_usage(response),
                        'request_id':getattr(response,'request_id','')})
            except Exception as e:
                last_exc = e
                if not _is_transient_error(e):
                    raise
                if attempt < 3:
                    logger.warning(
                        f"后端日志：Embedding 调用瞬时网络错误 (attempt={attempt}/3): "
                        f"{type(e).__name__}: {sanitize_error_info(str(e))}，1s 后重试"
                    )
                    time.sleep(1)
                else:
                    logger.error(
                        f"后端日志：Embedding 调用 3 次均失败: "
                        f"{type(e).__name__}: {sanitize_error_info(str(e))}"
                    )
        raise last_exc  # type: ignore[misc]

    def _call_and_check_with_business_retry(self, texts):
        """调用 SDK 并校验业务状态码；InternalError/限流类业务错误延迟重试 1 次

        _call_dashscope_with_retry 只覆盖 HTTP 传输层瞬时异常；此处补充业务层：
        - InternalError.*（如 InternalError.Algo.Embedding_pipeline_Error）是
          服务端内部抖动，延迟 2s 重试 1 次可消除大部分偶发失败
        - 限流类（Allocated quota exceeded / Throttling / rate limit）在并发嵌入
          下逐请求抖动出现，延迟 10s 重试 1 次恢复；持续性额度耗尽重试仍失败
          则任务失败（不无限重试烧配额）
        其余业务错误（鉴权/参数类）直接抛出。同步方法，供 to_thread 调用。
        """
        resp = self._call_dashscope_with_retry(texts)
        if resp.status_code == 200:
            return resp

        code = str(getattr(resp, "code", "") or "")
        sanitized_msg = sanitize_error_info(resp.message)
        combined = f"{code} {sanitized_msg}".lower()

        is_rate_limit = any(kw in combined for kw in _RETRYABLE_BUSINESS_ERROR_KEYWORDS)
        is_internal = code.startswith(_RETRYABLE_BUSINESS_ERROR_PREFIXES)
        if not (is_rate_limit or is_internal):
            raise Exception(f"Embedding API 失败: {sanitized_msg}")

        retry_delay = _RATE_LIMIT_RETRY_DELAY_SECONDS if is_rate_limit \
            else _BUSINESS_RETRY_DELAY_SECONDS
        logger.warning(
            f"后端日志：Embedding 业务错误 {code}（阿里云侧瞬时错误），"
            f"{retry_delay}s 后重试 1 次: {sanitized_msg}"
        )
        time.sleep(retry_delay)
        resp = self._call_dashscope_with_retry(texts)
        if resp.status_code != 200:
            raise Exception(f"Embedding API 失败: {sanitize_error_info(resp.message)}")
        return resp

    async def _embed_single_batch(self, texts: List[str]) -> List[List[float]]:
        """
        单批次向量化（不拆分）

        Args:
            texts: 文本列表（最多 10 个）

        Returns:
            向量列表
        """
        try:
            # TextEmbedding.call 是同步 SDK，使用 to_thread 包装；
            # _call_and_check_with_business_retry 内部对传输层瞬时网络错误重试 2 次、
            # 对 InternalError 类业务错误延迟重试 1 次
            resp = await asyncio.to_thread(self._call_and_check_with_business_retry, texts)

            # 累加 usage tokens，供调用方接入计费
            self.last_usage_tokens += _extract_usage_tokens(resp)

            embeddings = [item["embedding"] for item in resp.output["embeddings"]]
            logger.info(f"后端日志：Embedding 批量调用成功，数量={len(texts)}")
            return embeddings

        except Exception as e:
            # 打印 API key 的前几位和后几位，便于排查问题
            key = getattr(self, '_api_key', None)
            if key:
                key_preview = f"{key[:6]}...{key[-4:]}" if len(key) > 10 else "***"
                logger.opt(exception=True).error(f"后端日志：Embedding 批量调用失败，使用的 key: {key_preview}")
            error_str = str(e)
            # 避免重复过滤
            if "=***" not in error_str:
                error_str = sanitize_error_info(error_str)
            logger.opt(exception=True).error(f"后端日志：Embedding 批量调用失败: {error_str}")
            raise

    def reset_usage(self) -> None:
        """重置累加的 usage tokens 计数器，方便调用方按段计费"""
        self.last_usage_tokens = 0

    def embed_sync(self, text: str) -> List[float]:
        """单文本向量化（同步版本）

        供同步代码路径（如 retriever、search tool 的 _embed 方法）使用，
        避免在 event loop 中嵌套 asyncio.run。同时累加 usage_tokens
        供调用方接入计费。
        """
        if not text:
            return []
        resp = self._call_and_check_with_business_retry(text)
        # 累加 usage tokens
        self.last_usage_tokens += _extract_usage_tokens(resp)
        return resp.output["embeddings"][0]["embedding"]

    async def embed(self, text: str) -> List[float]:
        """单文本向量化（返回 Python list，与 embed_sync 契约一致）"""
        embeddings = await self.embed_batch([text])
        return embeddings[0].tolist()
