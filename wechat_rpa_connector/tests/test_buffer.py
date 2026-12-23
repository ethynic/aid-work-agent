"""InboundBuffer 攒批策略单测：窗口/条数/at_self 即时单发/失败整批保留重试。"""

import pytest

from connector.buffer import InboundBuffer, ReportBackoff
from connector.config import Settings
from connector.state import LocalState


class FakeClient:
    def __init__(self, fail_times=0):
        self.fail_times = fail_times
        self.batches = []

    def report_inbound(self, bind_id, token, batch_id, messages):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("platform down")
        self.batches.append((bind_id, batch_id, messages))
        return {"accepted": len(messages), "duplicates": 0}


@pytest.fixture
def state(tmp_path):
    s = LocalState(tmp_path / "state.db")
    yield s
    s.close()


def _mkbuf(state, client, window=0.0, batch_max=50):
    settings = Settings()
    settings.batch_window_sec = window
    settings.batch_max_msgs = batch_max
    settings.report_retry_backoff_base = 0.01
    settings.report_retry_backoff_max = 0.02
    buf = InboundBuffer(state, client, settings, "b1", "tok")
    return buf


def _add(buf, n, at_self_last=False):
    for i in range(n):
        buf.add({"client_msg_id": "1@chatroom_%d" % i, "target_id": "group:1@chatroom",
                 "chat_type": "group", "sender_name": "u", "text": "m%d" % i,
                 "msg_ts": 1, "at_self": at_self_last and i == n - 1})


class TestFlush:
    def test_empty_noop(self, state):
        buf = _mkbuf(state, FakeClient())
        assert buf.flush_once() is False

    def test_window_flush(self, state):
        client = FakeClient()
        buf = _mkbuf(state, client, window=0.0)
        _add(buf, 3)
        assert buf.flush_once() is True
        bind_id, batch_id, messages = client.batches[0]
        assert bind_id == "b1"
        assert batch_id.startswith("conn-")
        assert len(messages) == 3
        assert messages[0]["client_msg_id"] == "1@chatroom_0"
        assert state.pending_count("b1") == 0

    def test_window_not_reached(self, state):
        buf = _mkbuf(state, FakeClient(), window=3600.0)
        _add(buf, 3)
        assert buf.flush_once() is False
        assert state.pending_count("b1") == 3

    def test_batch_max_flush(self, state):
        client = FakeClient()
        buf = _mkbuf(state, client, window=3600.0, batch_max=5)
        _add(buf, 6)
        assert buf.flush_once() is True
        assert len(client.batches[0][2]) == 5
        assert state.pending_count("b1") == 1

    def test_at_self_immediate_single(self, state):
        client = FakeClient()
        buf = _mkbuf(state, client, window=3600.0, batch_max=100)
        _add(buf, 4, at_self_last=True)
        assert buf.flush_once() is True
        # 单发：只有 at_self 那条
        messages = client.batches[0][2]
        assert len(messages) == 1
        assert messages[0]["at_self"] is True
        assert messages[0]["client_msg_id"] == "1@chatroom_3"

    def test_failure_keeps_rows(self, state):
        client = FakeClient(fail_times=1)
        buf = _mkbuf(state, client, window=0.0)
        _add(buf, 3)
        assert buf.flush_once() is False
        assert state.pending_count("b1") == 3
        assert buf.stats["failed_batches"] == 1
        # 恢复后整批重发成功
        assert buf.flush_once() is True
        assert state.pending_count("b1") == 0
        assert buf.stats["flushed_msgs"] == 3

    def test_backoff_resets_on_success(self, state):
        client = FakeClient(fail_times=1)
        buf = _mkbuf(state, client, window=0.0)
        _add(buf, 1)
        buf.flush_once()
        assert buf.backoff.value > 0
        buf.flush_once()
        assert buf.backoff.value == 0.0


class TestReportBackoff:
    def test_growth_and_cap(self):
        b = ReportBackoff(base=2.0, max_sec=10.0)
        b.on_failure()
        v1 = b.value
        b.on_failure()
        assert b.value >= v1
        for _ in range(10):
            b.on_failure()
        assert b.value <= 10.0

    def test_reset(self):
        b = ReportBackoff()
        b.on_failure()
        b.on_success()
        assert b.value == 0.0
