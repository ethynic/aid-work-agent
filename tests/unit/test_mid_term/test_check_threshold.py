"""check_threshold 快路径双阈值判断测试（v3.2 新增）

覆盖：
- token 缓存优先（cached_tokens > 0 触发 token 阈值）
- 缓存 = 0 时不回退 count_tokens（让消息数阈值兜底）
- 消息数阈值兜底
- 双阈值都未达返回 (False, "")
- check_threshold 内部不加载 messages（只做 O(1) + COUNT）
- 异常容错（COUNT 查询失败时降级到 0）
- 有效阈值 = min(比例阈值, 绝对上限)（2026-10-04：绝对上限默认 60000，
  0/负数禁用；512K 档封顶触发，与 run_background_compression_scan 同公式）
"""

import pytest

from unittest.mock import MagicMock

from src.config.settings import MidTermMemoryConfig
from src.memory.mid_term import ContextCompressionService, SessionMeta


@pytest.fixture
def service(mid_term_settings):
    return ContextCompressionService(settings_cfg=mid_term_settings)


def _make_service(**overrides) -> ContextCompressionService:
    """按需覆盖配置构造 service（默认 header_keep=3 与 conftest fixture 对齐）"""
    return ContextCompressionService(
        settings_cfg=MidTermMemoryConfig(header_keep=3, **overrides)
    )


def _patch_meta(service, *, context_token_count=0):
    async def _fake(session_id, source_type):
        return SessionMeta(
            session_id=session_id,
            source_type=source_type,
            tenant_id="t1",
            user_id="u1",
            subagent_id=None,
            context_token_count=context_token_count,
        )
    service._resolve_session_meta = _fake


def _patch_msg_count(service, count):
    """Isolate the per-service storage boundary, never mutate shared managers."""
    service._session_repository.count_messages = lambda session_id, source_type: count


def test_eval_threshold_cached_tokens_triggers(service):
    """_eval_threshold: cached_tokens > token_threshold → True"""
    # model_limit=10000, threshold=0.7*10000=7000
    should, reason = service._eval_threshold(
        cached_tokens=8000, msg_count=10, model_limit=10_000
    )
    assert should is True
    assert "token_threshold" in reason
    assert "cached=True" in reason


def test_eval_threshold_zero_cache_no_token_check(service):
    """缓存=0 时不做 token 判断（即使 messages 多到理论上 token 高也不触发 token 路径）"""
    # cached=0, msg_count=10（< 200 消息阈值），不触发
    should, reason = service._eval_threshold(
        cached_tokens=0, msg_count=10, model_limit=10_000
    )
    assert should is False
    assert reason == ""


def test_eval_threshold_zero_cache_msg_count_falls_back(service):
    """缓存=0 时消息数兜底：msg_count >= 200 → True（消息数阈值）"""
    should, reason = service._eval_threshold(
        cached_tokens=0, msg_count=200, model_limit=10_000
    )
    assert should is True
    assert "message_threshold" in reason


def test_eval_threshold_both_below(service):
    """两个都未达 → (False, "")"""
    should, reason = service._eval_threshold(
        cached_tokens=100, msg_count=50, model_limit=10_000
    )
    assert should is False
    assert reason == ""


def test_eval_threshold_both_triggered_token_wins(service):
    """两个都达 → token 优先（reason 含 token_threshold）"""
    should, reason = service._eval_threshold(
        cached_tokens=9999, msg_count=200, model_limit=10_000
    )
    assert should is True
    assert "token_threshold" in reason


# ========== 有效阈值 = min(比例阈值, 绝对上限)（2026-10-04 绝对上限）==========


def test_settings_default_absolute_is_60000():
    """配置默认值：绝对上限 60000（settings.py 与 config.yaml 同默认）"""
    assert MidTermMemoryConfig().token_threshold_absolute == 60_000


def test_effective_threshold_default_caps_large_model(service):
    """512K 档（_MODEL_CONTEXT_LIMITS 现役登记）比例阈值 358.4K → 被默认绝对上限 60000 封顶"""
    assert service._effective_token_threshold(512_000) == 60_000


def test_effective_threshold_absolute_zero_falls_back_to_ratio():
    """absolute=0 禁用 → 纯比例阈值（向后兼容旧部署）"""
    svc = _make_service(token_threshold_absolute=0)
    assert svc._effective_token_threshold(512_000) == 358_400


def test_effective_threshold_negative_disabled():
    """负数同样视为禁用（防手滑配 -1 导致 min 恒为负）"""
    svc = _make_service(token_threshold_absolute=-1)
    assert svc._effective_token_threshold(512_000) == 358_400


def test_effective_threshold_absolute_larger_keeps_ratio(service):
    """绝对上限 > 比例阈值 → 比例阈值生效（小模型档行为不变）"""
    assert service._effective_token_threshold(10_000) == 7_000


def test_eval_threshold_triggers_at_absolute_cap(service):
    """核心修复：512K 档会话 60k token（远未达比例阈值 358.4k）也触发压缩；
    旧公式下 117k 会话同样不触发——大会话膨胀到 10 万+ token 才压缩的问题口径"""
    should, reason = service._eval_threshold(
        cached_tokens=60_000, msg_count=50, model_limit=512_000
    )
    assert should is True
    assert "token_threshold(60000/60000" in reason
    assert "cached=True" in reason


def test_eval_threshold_below_absolute_cap_not_triggered(service):
    """59_999 < 60000 绝对上限且消息数未达 → 不触发（边界精确）"""
    should, reason = service._eval_threshold(
        cached_tokens=59_999, msg_count=50, model_limit=512_000
    )
    assert should is False
    assert reason == ""


def test_eval_threshold_absolute_disabled_restores_old_behavior():
    """absolute=0 时恢复纯比例行为：117k 会话在 512K 档不触发（旧行为复现口径）"""
    svc = _make_service(token_threshold_absolute=0)
    should, reason = svc._eval_threshold(
        cached_tokens=117_000, msg_count=50, model_limit=512_000
    )
    assert should is False
    assert reason == ""


@pytest.mark.asyncio
async def test_check_threshold_below_returns_false_and_meta(service):
    """check_threshold: 未达阈值 → (False, "", meta)"""
    _patch_meta(service, context_token_count=100)
    _patch_msg_count(service, 50)
    service._model_limit_cache = 10_000

    should, reason, meta = await service.check_threshold("sess", "chat")
    assert should is False
    assert reason == ""
    assert meta.session_id == "sess"
    assert meta.context_token_count == 100


@pytest.mark.asyncio
async def test_check_threshold_token_triggered(service):
    """check_threshold: 缓存 token 达阈值 → True"""
    _patch_meta(service, context_token_count=9999)
    _patch_msg_count(service, 50)
    service._model_limit_cache = 10_000

    should, reason, meta = await service.check_threshold("sess", "chat")
    assert should is True
    assert "token_threshold" in reason


@pytest.mark.asyncio
async def test_check_threshold_msg_count_triggered_when_cache_zero(service):
    """check_threshold: 缓存=0 时消息数兜底"""
    _patch_meta(service, context_token_count=0)
    _patch_msg_count(service, 200)
    service._model_limit_cache = 10_000

    should, reason, meta = await service.check_threshold("sess", "chat")
    assert should is True
    assert "message_threshold" in reason


@pytest.mark.asyncio
async def test_check_threshold_channel_source(service):
    """check_threshold: channel 源同样工作"""
    _patch_meta(service, context_token_count=0)
    _patch_msg_count(service, 200)

    service._model_limit_cache = 10_000

    should, reason, meta = await service.check_threshold("sess_kf", "wecom_kf")
    assert should is True
    assert "message_threshold" in reason


@pytest.mark.asyncio
async def test_check_threshold_count_failure_degrades_to_zero(service, monkeypatch):
    """COUNT 查询抛异常 → 降级到 0，让 token 缓存兜底判断"""
    _patch_meta(service, context_token_count=9999)

    # 让 MessageDB.count_messages_by_session 抛异常
    def _boom(session_id, include_compacted=False):
        raise RuntimeError("db down")
    import src.db.models as models_mod
    monkeypatch.setattr(
        models_mod.MessageDB, "count_messages_by_session", staticmethod(_boom)
    )

    service._model_limit_cache = 10_000

    # 缓存 9999 >= 7000 仍能触发，不被 COUNT 异常影响
    should, reason, meta = await service.check_threshold("sess", "chat")
    assert should is True
    assert "token_threshold" in reason


@pytest.mark.asyncio
async def test_check_threshold_does_not_load_messages(service, monkeypatch):
    """check_threshold 不应触发 _load_messages（快路径要求）"""
    _patch_meta(service, context_token_count=100)
    _patch_msg_count(service, 50)
    service._model_limit_cache = 10_000

    # 让 _load_messages 抛异常验证未被调用
    async def _explode(*args, **kwargs):
        raise AssertionError("_load_messages 不应在 check_threshold 中被调用")
    monkeypatch.setattr(service, "_load_messages", _explode)

    should, reason, meta = await service.check_threshold("sess", "chat")
    assert should is False


# ========== 按渠道来源覆盖阈值（source_threshold_overrides，2026-12-23）==========

_OVERRIDES = {
    "wecom_proxy": {
        "token_threshold_absolute": 100_000,
        "message_count_threshold": 100,
    }
}


def _make_override_service() -> ContextCompressionService:
    return ContextCompressionService(
        settings_cfg=MidTermMemoryConfig(header_keep=3, token_threshold_absolute=256_000,
                                         source_threshold_overrides=_OVERRIDES)
    )


def test_override_effective_threshold_for_matching_source():
    """命中来源：绝对上限用覆盖值 100K（512K 档比例 358.4K 仍封顶）"""
    svc = _make_override_service()
    assert svc._effective_token_threshold(512_000, source_override="wecom_proxy") == 100_000


def test_override_ignores_non_matching_source():
    """未命中来源：走全局 256K（web 型渠道会话 source_type 恒 'chat'，
    覆盖 key 必须用 identity.source 匹配，这是本机制的核心陷阱口径）"""
    svc = _make_override_service()
    assert svc._effective_token_threshold(512_000, source_override="chat") == 256_000
    assert svc._effective_token_threshold(512_000, source_override=None) == 256_000


def test_override_message_count_threshold_for_matching_source():
    """命中来源：消息数阈值用覆盖值 100"""
    svc = _make_override_service()
    assert svc._message_count_threshold("wecom_proxy") == 100
    assert svc._message_count_threshold("chat") == 200
    assert svc._message_count_threshold(None) == 200


def test_override_partial_keys_inherit_global():
    """覆盖配置缺省键继承全局值（只配 message_count_threshold 时 token 阈值仍走全局）"""
    svc = ContextCompressionService(
        settings_cfg=MidTermMemoryConfig(header_keep=3, token_threshold_absolute=256_000,
                                         source_threshold_overrides={
                                             "wecom_proxy": {"message_count_threshold": 100}
                                         })
    )
    assert svc._effective_token_threshold(512_000, source_override="wecom_proxy") == 256_000
    assert svc._message_count_threshold("wecom_proxy") == 100


def test_eval_threshold_override_token_triggered():
    """覆盖后 token 阈值判定：152k（全局 256K 不触发）在 wecom_proxy 100K 下触发"""
    svc = _make_override_service()
    should, reason = svc._eval_threshold(
        cached_tokens=152_000, msg_count=50, model_limit=512_000,
        source_override="wecom_proxy",
    )
    assert should is True
    assert "token_threshold(152000/100000" in reason


def test_eval_threshold_override_msg_count_triggered():
    """覆盖后消息数兜底：190 条（全局 200 不触发）在 wecom_proxy 100 条下触发"""
    svc = _make_override_service()
    should, reason = svc._eval_threshold(
        cached_tokens=0, msg_count=190, model_limit=512_000,
        source_override="wecom_proxy",
    )
    assert should is True
    assert "message_threshold(190/100)" in reason


def test_eval_threshold_override_not_triggered_below():
    """覆盖阈值下仍未达 → 不触发"""
    svc = _make_override_service()
    should, reason = svc._eval_threshold(
        cached_tokens=50_000, msg_count=50, model_limit=512_000,
        source_override="wecom_proxy",
    )
    assert should is False
    assert reason == ""


@pytest.mark.asyncio
async def test_check_threshold_passes_source_override():
    """check_threshold 把 source_override 透传给 _eval_threshold"""
    svc = _make_override_service()
    _patch_meta(svc, context_token_count=152_000)
    _patch_msg_count(svc, 50)
    svc._model_limit_cache = 512_000

    should, reason, _ = await svc.check_threshold("sess", "chat", source_override="wecom_proxy")
    assert should is True
    assert "token_threshold" in reason

    # 同一状态，不传来源（'chat' 未命中覆盖）→ 不触发
    should2, reason2, _ = await svc.check_threshold("sess", "chat")
    assert should2 is False
    assert reason2 == ""


def test_compression_coordinator_passes_override_to_service():
    """runner 协调器把 source_override 透传给 check_threshold / compress_now"""
    from src.services.agent_runner.runtime.compression import CompressionCoordinator

    coord = CompressionCoordinator("chat", source_override="wecom_proxy")
    assert coord.source_override == "wecom_proxy"

    captured = {}

    class _FakeService:
        async def check_threshold(self, session_id, source_type, *, source_override=None):
            captured["check_override"] = source_override
            return (True, "token_threshold(1/1, 100%, cached=True)", object())

        async def compress_now(self, session_id, source_type, meta, *, force=False,
                               trigger_reason="", source_override=None):
            captured["compress_override"] = source_override
            result = MagicMock()
            result.summary_id = "csum_x"
            result.trigger_reason = trigger_reason
            result.compressed_message_count = 1
            result.original_token_count = 2
            result.compressed_token_count = 1
            result.compression_ratio = 0.5
            result.fallback_used = False
            result.llm_provider = "deepseek"
            result.llm_model = "deepseek-flash"
            result.duration_ms = 1
            result.llm_prompt_tokens = 1
            result.llm_completion_tokens = 1
            result.llm_cached_tokens = 0
            result.summary_truncated = False
            return result

    import sys
    mod = sys.modules["src.memory.mid_term"]
    orig = mod.get_compression_service
    mod.get_compression_service = lambda: _FakeService()
    try:
        import asyncio
        result = asyncio.run(coord._run_compression_phase("sess_x"))
    finally:
        mod.get_compression_service = orig

    assert captured["check_override"] == "wecom_proxy"
    assert captured["compress_override"] == "wecom_proxy"
    assert result is not None
