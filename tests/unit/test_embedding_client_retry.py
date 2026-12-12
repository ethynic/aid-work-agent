"""
TextEmbeddingV3Client 重试机制单元测试

覆盖 keep-alive 死连接（RemoteDisconnected）等瞬时网络错误的重试行为。
"""
from unittest.mock import patch

import asyncio

import pytest
import requests.exceptions

import numpy as np

from src.knowledge.embedding.embedding_client import (
    TextEmbeddingV3Client,
    _is_transient_error,
    _extract_usage_tokens,
    _sanitize_texts,
)


# ---------------------------------------------------------------------------
# _is_transient_error 纯函数测试
# ---------------------------------------------------------------------------


def test_is_transient_error_connection_error():
    """requests.exceptions.ConnectionError（含 RemoteDisconnected）应识别为可重试"""
    e = requests.exceptions.ConnectionError(
        "Connection aborted.",
        Exception("Remote end closed connection without response"),
    )
    assert _is_transient_error(e) is True


def test_is_transient_error_timeout():
    """requests.exceptions.Timeout 应识别为可重试"""
    assert _is_transient_error(requests.exceptions.Timeout("timed out")) is True


def test_is_transient_error_string_match():
    """仅靠字符串匹配也应识别 RemoteDisconnected 风格异常"""
    assert _is_transient_error(RuntimeError("Connection aborted.")) is True
    assert _is_transient_error(Exception("Connection reset by peer")) is True
    assert _is_transient_error(Exception("Connection timed out")) is True


def test_is_transient_error_non_transient():
    """非瞬时错误（业务异常）不应识别为可重试"""
    assert _is_transient_error(ValueError("bad input")) is False
    assert _is_transient_error(Exception("Embedding API 失败: quota exceeded")) is False


# ---------------------------------------------------------------------------
# _call_dashscope_with_retry 重试行为测试
# ---------------------------------------------------------------------------


def _make_client():
    """构造一个 TextEmbeddingV3Client 实例"""
    return TextEmbeddingV3Client(api_key="sk-test-fake-key-for-unit-test")


def _make_fake_resp(status_code=200, embeddings=None, code="", message="ok"):
    """构造一个最小可用的 fake DashScope 响应对象"""
    return type(
        "R",
        (),
        {
            "status_code": status_code,
            "output": {"embeddings": [{"embedding": e} for e in (embeddings or [[0.1, 0.2]])]},
            "usage": None,
            "message": message,
            "code": code,
        },
    )()


def test_retry_success_on_first_call():
    """成功调用不重试"""
    client = _make_client()
    fake_resp = _make_fake_resp()
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=fake_resp,
    ) as mock_call:
        resp = client._call_dashscope_with_retry(["hello"])

    assert resp is fake_resp
    assert mock_call.call_count == 1


def test_retry_succeeds_after_transient_failure(monkeypatch):
    """第一次 ConnectionError(RemoteDisconnected)，第二次成功 -> 重试 1 次后成功"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    fake_resp = _make_fake_resp()
    transient = requests.exceptions.ConnectionError(
        "Connection aborted.",
        Exception("Remote end closed connection without response"),
    )
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[transient, fake_resp],
    ) as mock_call:
        resp = client._call_dashscope_with_retry(["hello"])

    assert resp is fake_resp
    assert mock_call.call_count == 2


def test_retry_exhausted_after_three_failures(monkeypatch):
    """连续 3 次瞬时失败 -> 抛最后一次异常"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    transient = requests.exceptions.ConnectionError(
        "Connection aborted.",
        Exception("Remote end closed connection without response"),
    )
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=transient,
    ) as mock_call:
        with pytest.raises(requests.exceptions.ConnectionError):
            client._call_dashscope_with_retry(["hello"])

    assert mock_call.call_count == 3


def test_no_retry_on_non_transient_error():
    """非瞬时错误（如 KeyError）应直接抛出，不重试"""
    client = _make_client()
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=KeyError("not a transient network error"),
    ) as mock_call:
        with pytest.raises(KeyError):
            client._call_dashscope_with_retry(["hello"])

    assert mock_call.call_count == 1


# ---------------------------------------------------------------------------
# _call_and_check_with_business_retry 业务层错误重试测试
# （2026-10-26：InternalError.Algo.Embedding_pipeline_Error 阿里云侧偶发）
# ---------------------------------------------------------------------------


def test_business_retry_succeeds_after_internal_error(monkeypatch):
    """第一次 InternalError 业务错误，第二次成功 -> 延迟重试 1 次后成功"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    algo_err = _make_fake_resp(
        status_code=500, code="InternalError.Algo.Embedding_pipeline_Error"
    )
    fake_resp = _make_fake_resp()
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[algo_err, fake_resp],
    ) as mock_call:
        resp = client._call_and_check_with_business_retry(["hello"])

    assert resp is fake_resp
    assert mock_call.call_count == 2


def test_business_retry_exhausted_raises(monkeypatch):
    """连续 2 次 InternalError 业务错误 -> 抛出 Embedding API 失败"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    algo_err = _make_fake_resp(
        status_code=500, code="InternalError.Algo.Embedding_pipeline_Error"
    )
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=algo_err,
    ) as mock_call:
        with pytest.raises(Exception, match="Embedding API 失败"):
            client._call_and_check_with_business_retry(["hello"])

    assert mock_call.call_count == 2


def test_business_error_non_retryable_no_retry():
    """非 InternalError 业务错误（如鉴权失败）不重试，直接抛出"""
    client = _make_client()
    auth_err = _make_fake_resp(status_code=401, code="InvalidApiKey")
    auth_err.message = "Invalid API key"
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=auth_err,
    ) as mock_call:
        with pytest.raises(Exception, match="Embedding API 失败"):
            client._call_and_check_with_business_retry(["hello"])

    assert mock_call.call_count == 1


@pytest.mark.asyncio
async def test_embed_batch_business_retry(monkeypatch):
    """embed_batch（异步路径）InternalError 业务错误重试后成功"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    algo_err = _make_fake_resp(
        status_code=500, code="InternalError.Algo.Embedding_pipeline_Error"
    )
    fake_resp = _make_fake_resp(embeddings=[[0.1, 0.2, 0.3]])
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[algo_err, fake_resp],
    ) as mock_call:
        embeddings = await client.embed_batch(["hello"])

    # embed_batch 返回 float32 numpy 矩阵（内存形态改造，见
    # docs/system/knowledge-base/excel-large-upload-memory-audit.md）
    assert isinstance(embeddings, np.ndarray)
    assert embeddings.dtype == np.float32
    assert embeddings.shape == (1, 3)
    # float32 精度：0.1 -> 0.10000000149011612，用 approx 比较
    assert embeddings[0].tolist() == pytest.approx([0.1, 0.2, 0.3])
    assert mock_call.call_count == 2


@pytest.mark.asyncio
async def test_embed_batch_rate_limit_business_retry(monkeypatch):
    """限流类业务错误（Allocated quota exceeded）走 10s 退避重试 1 次"""
    sleeps = []
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", sleeps.append
    )
    client = _make_client()
    quota_err = _make_fake_resp(
        status_code=429, code="Throttling",
        message="Allocated quota exceeded, please increase your quota limit")
    fake_resp = _make_fake_resp(embeddings=[[0.1, 0.2, 0.3]])
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[quota_err, fake_resp],
    ) as mock_call:
        embeddings = await client.embed_batch(["hello"])

    assert embeddings.shape == (1, 3)
    assert sleeps == [10]  # 限流类走 10s 退避
    assert mock_call.call_count == 2


@pytest.mark.asyncio
async def test_embed_batch_fail_fast_cancels_orphan_batches():
    """首个批次失败时取消其余批次——不留孤儿请求继续烧配额

    2026-12-11 诺度事故：任务 20:35:52 已失败，其余 ~4000 批协程无人取消
    仍以 543 批/分钟轰 API 白烧配额。
    """
    client = _make_client()
    started_batches = []
    cancelled_batches = []

    async def fake_single_batch(texts):
        started_batches.append(len(texts))
        try:
            if len(texts) == 5:  # 第 3 批（25 个文本 -> 10/10/5）立即失败
                raise Exception("Embedding API 失败: Allocated quota exceeded")
            await asyncio.sleep(5)  # 不被取消就会挂满 5s（孤儿特征）
            return [[0.0] * 4] * len(texts)
        except asyncio.CancelledError:
            cancelled_batches.append(len(texts))
            raise

    with patch.object(client, "_embed_single_batch", side_effect=fake_single_batch):
        with pytest.raises(Exception, match="Allocated quota exceeded"):
            await client.embed_batch(["x"] * 25, concurrency=4)

    assert started_batches == [10, 10, 5]  # 三批都已启动
    assert 10 in cancelled_batches  # 其余批次被取消，未等满 5s


def test_embed_sync_business_retry(monkeypatch):
    """embed_sync（同步路径）InternalError 业务错误重试后成功"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    algo_err = _make_fake_resp(
        status_code=500, code="InternalError.Algo.Embedding_pipeline_Error"
    )
    fake_resp = _make_fake_resp(embeddings=[[0.1, 0.2, 0.3]])
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[algo_err, fake_resp],
    ) as mock_call:
        emb = client.embed_sync("hello")

    assert emb == [0.1, 0.2, 0.3]
    assert mock_call.call_count == 2


# ---------------------------------------------------------------------------
# embed_sync 路径测试（与 _call_dashscope_with_retry 共享重试逻辑）
# ---------------------------------------------------------------------------


def test_embed_sync_retries_on_transient(monkeypatch):
    """embed_sync 同样应用重试逻辑"""
    monkeypatch.setattr(
        "src.knowledge.embedding.embedding_client.time.sleep", lambda s: None
    )
    client = _make_client()
    fake_resp = _make_fake_resp(embeddings=[[0.1, 0.2, 0.3]])
    transient = requests.exceptions.ConnectionError(
        "Connection aborted.",
        Exception("Remote end closed connection without response"),
    )
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        side_effect=[transient, fake_resp],
    ) as mock_call:
        emb = client.embed_sync("hello")

    assert emb == [0.1, 0.2, 0.3]
    assert mock_call.call_count == 2


def test_embed_sync_empty_input_short_circuits():
    """空文本直接返回 []，不触发 SDK 调用"""
    client = _make_client()
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call"
    ) as mock_call:
        emb = client.embed_sync("")

    assert emb == []
    assert mock_call.call_count == 0


# ---------------------------------------------------------------------------
# _strip_lone_surrogates 清洗测试（生产事故：surrogates not allowed）
# ---------------------------------------------------------------------------


def test_sanitize_removes_high_surrogate():
    """孤立高代理 \\ud83c 应被剔除，其余字符保留"""
    text = "前缀" + "\ud83c" + "后缀"
    out = _sanitize_texts([text])
    assert out == ["前缀后缀"]
    out[0].encode("utf-8")  # 不再抛 UnicodeEncodeError


def test_sanitize_keeps_valid_emoji():
    """完整 emoji（合法代理对）不受影响"""
    text = "你好 😀 完成"
    assert _sanitize_texts([text]) == [text]


def test_sanitize_removes_nul_and_control_chars():
    """NUL 与 C0/C1 控制符应被剔除，保留 \\t \\n \\r"""
    text = "a\x00b\x01c\x7fd\x85e\tf\ng\rh"
    assert _sanitize_texts([text]) == ["abcde\tf\ng\rh"]


def test_sanitize_removes_noncharacter_and_bom():
    """U+FFFE/U+FFFF noncharacter 与 U+FEFF BOM 残留应被剔除"""
    text = "a￾b￿c﻿d"
    assert _sanitize_texts([text]) == ["abcd"]


def test_sanitize_normal_text_no_copy_change():
    """正常文本原样返回（不清洗）"""
    assert _sanitize_texts(["普通文本", ""]) == ["普通文本", ""]


def test_call_dashscope_sanitizes_input_before_sdk():
    """_call_dashscope_with_retry 应在调用 SDK 前剔除孤立代理字符"""
    client = _make_client()
    fake_resp = _make_fake_resp()
    dirty = "含有\ud83c孤立代理的文档内容"
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=fake_resp,
    ) as mock_call:
        client._call_dashscope_with_retry([dirty])

    sent_texts = mock_call.call_args.kwargs["input"]
    assert sent_texts == ["含有孤立代理的文档内容"]


def test_call_dashscope_str_input_not_split_into_chars():
    """回归：embed_sync 传 str 时不得被拆成单字符列表（否则 batch size 超限 400）

    a249e681 引入 sanitize 后，_sanitize_texts 对 str 按字符迭代，
    导致 TextEmbedding.call(input=[...几百个单字符...]) 报
    batch size is invalid, it should not be larger than 10。
    """
    client = _make_client()
    fake_resp = _make_fake_resp()
    text = "这是一段超过十个字符的普通查询文本"
    assert len(text) > 10
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=fake_resp,
    ) as mock_call:
        client._call_dashscope_with_retry(text)

    sent_texts = mock_call.call_args.kwargs["input"]
    assert sent_texts == [text]


def test_embed_sync_str_input_returns_single_embedding():
    """embed_sync(str) 端到端：返回单个向量且 SDK 收到长度 1 的列表"""
    client = _make_client()
    fake_resp = _make_fake_resp(embeddings=[[0.1, 0.2, 0.3]])
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=fake_resp,
    ) as mock_call:
        embedding = client.embed_sync("hotel near the beach with sea view")

    assert embedding == [0.1, 0.2, 0.3]
    sent_texts = mock_call.call_args.kwargs["input"]
    assert sent_texts == ["hotel near the beach with sea view"]


# ---------------------------------------------------------------------------
# _extract_usage_tokens 提取测试（计费根因：dict 形态 total_tokens）
# ---------------------------------------------------------------------------


def _make_resp_with_usage(usage):
    return type(
        "R",
        (),
        {
            "status_code": 200,
            "output": {"embeddings": [{"embedding": [0.1, 0.2]}]},
            "usage": usage,
            "message": "ok",
        },
    )()


def test_extract_usage_tokens_dict_total_tokens():
    """DashScope 实际返回 dict 形态 {"total_tokens": 9}，应提取为 9"""
    assert _extract_usage_tokens(_make_resp_with_usage({"total_tokens": 9})) == 9


def test_extract_usage_tokens_dict_tokens_fallback():
    """dict 形态无 total_tokens 时回退读 tokens"""
    assert _extract_usage_tokens(_make_resp_with_usage({"tokens": 42})) == 42


def test_extract_usage_tokens_object_total_tokens():
    """对象形态 .total_tokens 优先"""
    obj = type("U", (), {"total_tokens": 7, "tokens": 3})()
    assert _extract_usage_tokens(_make_resp_with_usage(obj)) == 7


def test_extract_usage_tokens_object_tokens_fallback():
    """对象形态无 total_tokens 时回退读 tokens"""
    obj = type("U", (), {"tokens": 15})()
    assert _extract_usage_tokens(_make_resp_with_usage(obj)) == 15


def test_extract_usage_tokens_zero_on_missing():
    """无 usage / 无 token 字段 / token 为 0 -> 返回 0（不计费）"""
    assert _extract_usage_tokens(_make_resp_with_usage(None)) == 0
    assert _extract_usage_tokens(_make_resp_with_usage({})) == 0
    assert _extract_usage_tokens(_make_resp_with_usage({"total_tokens": 0})) == 0


def test_embed_sync_accumulates_last_usage_tokens_from_dict():
    """embed_sync 调用后应从 dict 形态 usage 累加 last_usage_tokens（计费根因修复验证）"""
    client = _make_client()
    fake_resp = _make_resp_with_usage({"total_tokens": 9})
    fake_resp.output = {"embeddings": [{"embedding": [0.1, 0.2, 0.3]}]}
    with patch(
        "src.knowledge.embedding.embedding_client.TextEmbedding.call",
        return_value=fake_resp,
    ):
        emb = client.embed_sync("测试向量检索计费排查")

    assert emb == [0.1, 0.2, 0.3]
    assert client.last_usage_tokens == 9


@pytest.mark.asyncio
async def test_rate_limiter_throttles_over_budget():
    """滑动窗口限速器：窗口内超预算时等待最早事件滑出（诺度 429 限速回归）"""
    import time as _time

    from src.knowledge.embedding.embedding_client import _SlidingWindowRateLimiter

    limiter = _SlidingWindowRateLimiter(1000)  # 1000 tokens/s 预算
    await limiter.acquire(800)  # 立即通过
    t0 = _time.monotonic()
    await limiter.acquire(800)  # 窗口内已占 800，需等首批滑出
    elapsed = _time.monotonic() - t0
    assert 0.3 <= elapsed <= 3.0

    # 窗口滑出后恢复放行
    await asyncio.sleep(1.1)
    t0 = _time.monotonic()
    await limiter.acquire(900)
    assert _time.monotonic() - t0 < 0.3


@pytest.mark.asyncio
async def test_embed_batch_applies_rate_limit():
    """embed_batch 经限速器节流：单批超预算时实际耗时被拉长"""
    client = _make_client()
    call_times = []

    async def fake_single_batch(texts):
        call_times.append(_time.monotonic() if (_time := __import__("time")) else 0)
        return [[0.0] * 4] * len(texts)

    with patch.object(client, "_embed_single_batch", side_effect=fake_single_batch):
        # 每批文本 800 字符（估 800 token），默认预算 14000/s——8 批应一次全放行
        await client.embed_batch(["a" * 800] * 80, concurrency=4)
    assert len(call_times) == 8

    # 超预算批：单个 20000 字符批 > 14000 预算，等待窗口清空后放行
    with patch.object(client, "_embed_single_batch", side_effect=fake_single_batch):
        t0 = __import__("time").monotonic()
        await client.embed_batch(["b" * 20000], concurrency=4)
    assert __import__("time").monotonic() - t0 >= 0.9
