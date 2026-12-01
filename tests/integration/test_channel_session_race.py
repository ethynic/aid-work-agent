"""channel_sessions 并发 get_or_create_session 竞态回归测试。

真实事故（2026-12-01 agent.0635easy.com）：web_c bootstrap 与首条消息并发
走到 get_or_create_session，默认会话 session_id 由租户/渠道/用户/子智能体
确定性派生（相同），SELECT 全部 miss 后并发 INSERT 撞
channel_sessions_session_id_key 唯一约束，异常冒泡到全局异常处理器。

本测试用 Barrier 在每条连接的 lookup SELECT 之后同步放行所有线程，
确定性制造「SELECT 全 miss -> 并发 INSERT」竞态窗口，断言修复后
ON CONFLICT DO NOTHING + 回查兜底下全部线程成功且仅落一行。
"""
import threading
import uuid
from contextlib import contextmanager
from unittest.mock import patch

import pytest

import src.channels.session as session_mod
from src.channels.session import channel_session_manager

pytestmark = [pytest.mark.integration, pytest.mark.channels]


class _RacingCursor:
    """代理游标：每条连接的第一次 execute（lookup SELECT）后在屏障处等待，
    全员到齐后同时放行，保证所有线程的 SELECT 都在其他线程 INSERT 提交前执行。"""

    def __init__(self, real, barrier):
        self._real = real
        self._barrier = barrier
        self._waited = False

    def execute(self, *args, **kwargs):
        self._real.execute(*args, **kwargs)
        if not self._waited:
            self._waited = True
            try:
                self._barrier.wait(timeout=20)
            except threading.BrokenBarrierError:
                pass

    def __getattr__(self, name):
        return getattr(self._real, name)


class _RacingConnection:
    def __init__(self, real, barrier):
        self._real = real
        self._barrier = barrier

    def cursor(self):
        return _RacingCursor(self._real.cursor(), self._barrier)

    def __getattr__(self, name):
        return getattr(self._real, name)


def _race_get_or_create(n_threads: int):
    """n 个线程带屏障竞态调用 get_or_create_session，返回 (results, errors)。"""
    barrier = threading.Barrier(n_threads)
    real_cm = session_mod.get_db_connection

    @contextmanager
    def racing_db():
        with real_cm() as conn:
            yield _RacingConnection(conn, barrier)

    tenant = f"t_race_{uuid.uuid4().hex[:10]}"
    uid = f"u_{uuid.uuid4().hex[:10]}"
    subagent = "sales-assistant"
    user_info = {"user_id": f"user_{uid}", "name": "竞态访客"}
    errors: list = []
    results: list = [None] * n_threads

    def worker(i: int):
        try:
            results[i] = channel_session_manager.get_or_create_session(
                "web_c", uid, tenant, user_info, None,
                {"channel_config_id": "cfg_race"}, subagent,
            )
        except Exception as e:  # noqa: BLE001 - 竞态回归测试需收集全部线程异常
            errors.append(e)

    with patch.object(session_mod, "get_db_connection", racing_db):
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

    # 清理本轮竞态数据
    with real_cm() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM channel_sessions WHERE tenant_id = %s AND channel_user_id = %s",
                    (tenant, uid))
        conn.commit()

    return tenant, uid, results, errors


class TestChannelSessionRace:
    def test_concurrent_get_or_create_no_unique_violation(self):
        """并发 get_or_create_session 不触发唯一约束异常，且仅落一行。"""
        n = 8
        _, _, results, errors = _race_get_or_create(n)
        assert not errors, f"并发创建出现异常: {errors!r}"
        assert all(r is not None for r in results)
        sids = {r["session_id"] for r in results}
        assert len(sids) == 1, f"应返回同一会话，实际: {sids}"

    def test_sequential_get_or_create_idempotent(self):
        """串行两次调用返回同一会话且不重复建行。"""
        tenant = f"t_seq_{uuid.uuid4().hex[:10]}"
        uid = f"u_{uuid.uuid4().hex[:10]}"
        user_info = {"user_id": f"user_{uid}", "name": "串行访客"}
        try:
            first = channel_session_manager.get_or_create_session(
                "web_c", uid, tenant, user_info, None, None, "")
            second = channel_session_manager.get_or_create_session(
                "web_c", uid, tenant, user_info, None, None, "")
            assert first["session_id"] == second["session_id"]
        finally:
            from src.db.database import get_db_connection
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM channel_sessions WHERE tenant_id = %s", (tenant,))
                conn.commit()
