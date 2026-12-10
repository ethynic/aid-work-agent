"""Real SQL for DB payload cleanup, only in a nonce DB created by dev_test.sh --isolated-db.

覆盖两类治理 SQL 的门条件：
- agent_runners.checkpoint：仅已结算终态行清执行树，保留 cancel_reason；
  补结算候选（settlement pending / 未应用 observed 回执）与新行不动
- local_tool_invocations.result_json：终态过保留期且 payload 超阈值才置空
"""
import json
import uuid
from urllib.parse import urlsplit
import os

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def disposable_only():
    name = urlsplit(os.environ.get("DATABASE_URL", "")).path.lstrip("/")
    if not name.startswith("aid_test_") or not name[9:].isalnum():
        pytest.skip("Requires dev_test.sh --isolated-db nonce database")


# 大于 db_payload_cleanup.PAYLOAD_MIN_BYTES(4096) 的 payload
BIG = {"blob": "x" * 8192}


def insert_runner(cursor, runner_id, *, status, settlement, checkpoint, age_days, receipt=None):
    cursor.execute(
        """INSERT INTO agent_runners
            (runner_id, tenant_id, scope_key, session_kind, session_id, actor_kind, actor_id,
             service_id, source, client_request_id, input_digest, input, profile_id,
             profile_fingerprint, checkpoint, status, settlement_status, record_id,
             accepted_at, updated_at)
           VALUES (%s,%s,'tenant:'||%s,'web',%s,'user',%s,'test','chat',%s,'digest',%s,'p','fp',
                   %s,%s,%s,%s, clock_timestamp() - make_interval(days => %s),
                   clock_timestamp() - make_interval(days => %s))
           ON CONFLICT (runner_id) DO NOTHING""",
        (runner_id, "t1", "t1", "sess-" + runner_id, "u1",
         "req-" + runner_id, json.dumps({"k": 1}), json.dumps(checkpoint) if checkpoint else None,
         status, settlement, "rec-" + runner_id, age_days, age_days),
    )
    if receipt:
        # receipt: 'observed_unapplied' = 补结算候选；'observed_applied' = 已应用
        cursor.execute(
            """INSERT INTO agent_runner_usage_receipts
                (receipt_id, runner_id, tenant_id, scope_key, call_id, execution_id,
                 authorized_attempt, owner, purpose, billing_boundary, provider, model,
                 usage, applied, phase)
               VALUES (%s,%s,'t1','tenant:t1',%s,%s,1,'llm','llm','main','prov','model',
                       '{"total_tokens":1}', %s, 'observed')
               ON CONFLICT (receipt_id) DO NOTHING""",
            ("rcpt-" + uuid.uuid4().hex, runner_id, "call-" + uuid.uuid4().hex,
             "exec-" + uuid.uuid4().hex,
             receipt != "observed_unapplied"),
        )


def runner_row(runner_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT checkpoint, status FROM agent_runners WHERE runner_id = %s", (runner_id,))
        return dict(cursor.fetchone())


def insert_invocation(cursor, *, state, result, age_days, finished=True):
    cursor.execute(
        """INSERT INTO local_tool_invocations
            (tenant_id, user_id, device_id, tool_name, arguments_json, state, result_json,
             finished_at, created_at, credit_cost)
           VALUES ('t1','u1',gen_random_uuid(),'boss_resume_batch',%s,%s,%s,
                   CASE WHEN %s THEN clock_timestamp() - make_interval(days => %s) END,
                   clock_timestamp() - make_interval(days => %s), 1.0)
           RETURNING id""",
        (json.dumps({}), state, json.dumps(result) if result else None, finished, age_days, age_days),
    )
    return str(cursor.fetchone()["id"])


def invocation_result(invocation_id):
    from src.db.database import get_db_connection
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT state, result_json FROM local_tool_invocations WHERE id = %s",
                       (invocation_id,))
        return dict(cursor.fetchone())


def test_completed_settled_old_checkpoint_cleared_cancel_reason_kept():
    from src.db.database import get_db_connection
    from src.services.db_payload_cleanup import cleanup_runner_checkpoints
    rid = "chk-clean-" + uuid.uuid4().hex
    with get_db_connection() as conn:
        cursor = conn.cursor()
        insert_runner(cursor, rid, status="completed", settlement="settled",
                      checkpoint={"execution": BIG, "cancel_reason": "superseded_by_new_message"},
                      age_days=10)
        conn.commit()

    assert cleanup_runner_checkpoints() >= 1
    row = runner_row(rid)
    assert row["checkpoint"] == {"cancel_reason": "superseded_by_new_message"}
    # 幂等：第二轮不再重复选中改写
    assert cleanup_runner_checkpoints() >= 0
    assert runner_row(rid)["checkpoint"] == {"cancel_reason": "superseded_by_new_message"}


def test_pending_settlement_and_unapplied_receipt_rows_untouched():
    from src.db.database import get_db_connection
    from src.services.db_payload_cleanup import cleanup_runner_checkpoints
    before = cleanup_runner_checkpoints()
    rid_pending = "chk-pend-" + uuid.uuid4().hex
    rid_receipt = "chk-rcpt-" + uuid.uuid4().hex
    with get_db_connection() as conn:
        cursor = conn.cursor()
        insert_runner(cursor, rid_pending, status="completed", settlement="pending",
                      checkpoint={"execution": BIG}, age_days=10)
        insert_runner(cursor, rid_receipt, status="failed", settlement="settled",
                      checkpoint={"execution": BIG}, age_days=10, receipt="observed_unapplied")
        conn.commit()

    cleanup_runner_checkpoints()
    assert runner_row(rid_pending)["checkpoint"] == {"execution": BIG}
    assert runner_row(rid_receipt)["checkpoint"] == {"execution": BIG}
    assert before >= 0


def test_recent_and_small_checkpoints_untouched():
    from src.db.database import get_db_connection
    from src.services.db_payload_cleanup import cleanup_runner_checkpoints
    rid_recent = "chk-new-" + uuid.uuid4().hex
    rid_small = "chk-old-" + uuid.uuid4().hex
    with get_db_connection() as conn:
        cursor = conn.cursor()
        insert_runner(cursor, rid_recent, status="completed", settlement="settled",
                      checkpoint={"execution": BIG}, age_days=1)
        insert_runner(cursor, rid_small, status="completed", settlement="settled",
                      checkpoint={"cancel_reason": "manual"}, age_days=30)
        conn.commit()

    cleanup_runner_checkpoints()
    assert runner_row(rid_recent)["checkpoint"] == {"execution": BIG}
    assert runner_row(rid_small)["checkpoint"] == {"cancel_reason": "manual"}


def test_terminal_old_result_json_cleared_state_kept():
    from src.db.database import get_db_connection
    from src.services.db_payload_cleanup import cleanup_tool_result_json
    with get_db_connection() as conn:
        cursor = conn.cursor()
        old_id = insert_invocation(cursor, state="succeeded", result={"data": BIG}, age_days=10)
        recent_id = insert_invocation(cursor, state="succeeded", result={"data": BIG}, age_days=1)
        small_id = insert_invocation(cursor, state="failed",
                                     result={"success": False, "code": "TIMEOUT"}, age_days=10)
        conn.commit()

    assert cleanup_tool_result_json() >= 1
    cleared = invocation_result(old_id)
    assert cleared["result_json"] is None and cleared["state"] == "succeeded"
    assert invocation_result(recent_id)["result_json"] == {"data": BIG}
    assert invocation_result(small_id)["result_json"] == {"success": False, "code": "TIMEOUT"}


def test_terminal_null_finished_at_uses_created_at_age():
    from src.db.database import get_db_connection
    from src.services.db_payload_cleanup import cleanup_tool_result_json
    with get_db_connection() as conn:
        cursor = conn.cursor()
        old_id = insert_invocation(cursor, state="unknown", result={"data": BIG},
                                   age_days=10, finished=False)
        conn.commit()

    cleanup_tool_result_json()
    row = invocation_result(old_id)
    assert row["result_json"] is None and row["state"] == "unknown"
