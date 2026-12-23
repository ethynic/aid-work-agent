"""LocalState 单测：入站缓冲幂等/攒批取数/清理，出站缓存与 ACK 去重。"""

import pytest

from connector.state import LocalState


@pytest.fixture
def state(tmp_path):
    s = LocalState(tmp_path / "state.db")
    yield s
    s.close()


def _msg(client_msg_id, at_self=False, target="group:1@chatroom"):
    return {"client_msg_id": client_msg_id, "target_id": target, "chat_type": "group",
            "sender_wxid": "wxid_a", "sender_name": "陆伟", "text": "hello",
            "msg_ts": 1734312000, "at_self": at_self}


class TestInboundBuffer:
    def test_insert_and_dedup(self, state):
        assert state.insert_inbound("b1", _msg("1@chatroom_1")) is True
        assert state.insert_inbound("b1", _msg("1@chatroom_1")) is False
        assert state.pending_count("b1") == 1

    def test_bind_isolated(self, state):
        state.insert_inbound("b1", _msg("1@chatroom_1"))
        assert state.pending_count("b2") == 0

    def test_take_batch_order_and_limit(self, state):
        for i in range(5):
            state.insert_inbound("b1", _msg("1@chatroom_%d" % i))
        rows = state.pending_rows("b1", limit=3)
        assert [r[1] for r in rows] == ["1@chatroom_%d" % i for i in range(3)]
        assert len(state.pending_rows("b1")) == 5

    def test_mark_uploaded(self, state):
        for i in range(3):
            state.insert_inbound("b1", _msg("1@chatroom_%d" % i))
        rows = state.pending_rows("b1", limit=2)
        state.mark_uploaded([r[0] for r in rows])
        assert state.pending_count("b1") == 1

    def test_cleanup_uploaded(self, state):
        state.insert_inbound("b1", _msg("1@chatroom_1"))
        row = state.pending_rows("b1")[0]
        state.mark_uploaded([row[0]])
        assert state.cleanup_uploaded(max_age_sec=0) == 1
        assert state.cleanup_uploaded(max_age_sec=0) == 0


class TestOutbound:
    def test_put_and_pending(self, state):
        n = state.put_outbound([{"outbound_id": 42, "target_id": "group:1@chatroom",
                                 "chat_type": "group", "kind": "reply",
                                 "reply_to_client_msg_id": "1@chatroom_107",
                                 "text": "@陆伟 159.9 元", "expire_at": 1734315600}])
        assert n == 1
        rows = state.pending_outbound()
        assert rows[0][0] == 42 and rows[0][5] == "@陆伟 159.9 元"

    def test_put_dedup(self, state):
        item = {"outbound_id": 42, "target_id": "t", "text": "x"}
        state.put_outbound([item])
        assert state.put_outbound([item]) == 0

    def test_sent_record_and_dedup_check(self, state):
        assert state.sent_recorded(42) is False
        state.record_sent(42, client_msg_id="1@chatroom_107")
        assert state.sent_recorded(42) is True

    def test_ack_record(self, state):
        state.record_ack(42, "sent", True)
        assert state.ack_recorded(42) == ("sent", 1)
        state.record_ack(42, "failed", False)
        assert state.ack_recorded(42) == ("failed", 0)

    def test_pop(self, state):
        state.put_outbound([{"outbound_id": 7, "target_id": "t", "text": "x"}])
        state.pop_outbound(7)
        assert state.pending_outbound() == []
