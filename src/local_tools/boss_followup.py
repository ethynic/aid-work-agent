"""BOSS greeting and exchange receipts. No chat text or actual contact details."""

import re

from psycopg2.extras import Json

from src.db.database import get_db_connection
from .repository import DeviceOperationUnresolved

STOP = 'BOSS_FOLLOWUP_UNAVAILABLE'
MESSAGE = '简历跟进身份不符、无已确认招呼或该渠道已申请/待核对；未派发，请先核对原记录'
CHANNELS = ('phone', 'wechat')


def original_intent(tool, saved):
    """Project the immutable device request back to its model arguments without another lookup."""
    if tool not in ('boss_read_chat', 'boss_send_to') or not isinstance(saved, dict) or 'followup' not in saved:
        return saved
    args = dict(saved)
    bound = args.pop('followup')
    args.pop('reply_verified', None)
    if not isinstance(bound, dict) or type(bound.get('resume_id')) is not int:
        return None
    if tool == 'boss_send_to' and bound.get('name') != args.get('to'):
        return None
    return dict(args, followup_resume_id=bound['resume_id'])


def valid_target(target, *, recommendation=True):
    digests = ('account', 'avatar', 'card') if recommendation else ('account', 'avatar')
    return (isinstance(target, dict) and set(target) == {'name', 'job', *digests}
            and all(isinstance(v, str) and v.strip() for v in target.values())
            and all(re.fullmatch('[a-f0-9]{64}', target[k]) for k in digests))


def filter_processed_targets(tenant, user, targets):
    """牛人主动扫描的已处理判定（设计 §6.2）：一条 SQL 取出已有入库记录的身份四元组。

    本租户本用户下 source='boss_inbound' 且 boss_target 与任一扫描条目精确相等的行，
    即视为已处理。返回匹配的四元组列表（由调用方按条目比对），不逐条查库。
    """
    targets = [t for t in targets if valid_target(t, recommendation=False)]
    if not targets:
        return []
    placeholders = ','.join(['%s'] * len(targets))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""SELECT boss_target FROM bs_recruiting_operator_resumes
                WHERE tenant_id=%s AND user_id=%s AND source='boss_inbound'
                AND boss_target IN ({placeholders})""",
            (tenant, user, *[Json(t) for t in targets]))
        return [dict(row['boss_target']) for row in cursor.fetchall()]


# Never follow a renamed/reassigned résumé using its old identity.
_BOUND = """tenant_id=%s AND user_id=%s AND source='boss'
    AND boss_followup->>'greeted_at' IS NOT NULL
    AND candidate_name=boss_target->>'name' AND job_name=boss_target->>'job'
    AND NOT EXISTS (SELECT 1 FROM bs_recruiting_operator_resumes other
        WHERE other.tenant_id=bs_recruiting_operator_resumes.tenant_id
        AND other.user_id=bs_recruiting_operator_resumes.user_id
        AND other.candidate_name=bs_recruiting_operator_resumes.candidate_name
        AND other.job_name=bs_recruiting_operator_resumes.job_name
        AND other.boss_target-'card'=bs_recruiting_operator_resumes.boss_target-'card'
        AND other.boss_target->>'card'<>bs_recruiting_operator_resumes.boss_target->>'card')"""


def list_followups(tenant, user, after):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""SELECT id AS resume_id, candidate_name, job_name,
            boss_followup->>'greeted_at' AS greeted_at, boss_followup->>'replied_at' AS replied_at,
            boss_followup->>'phone' AS phone, boss_followup->>'wechat' AS wechat
            FROM bs_recruiting_operator_resumes WHERE {_BOUND} AND id>%s ORDER BY id LIMIT 51""",
            (tenant, user, after))
        rows = [dict(r) for r in cursor.fetchall()]
    return dict(followups=rows[:50], next_after_resume_id=rows[49]['resume_id'] if len(rows)>50 else None)


def resolve(tenant, user, rid):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT boss_target,boss_followup FROM bs_recruiting_operator_resumes WHERE {_BOUND} AND id=%s",
                       (tenant, user, rid))
        row = cursor.fetchone()
    if row and valid_target(row['boss_target']):
        return dict({k:v for k,v in row['boss_target'].items() if k != 'card'}, resume_id=rid,
                    **({'reply_verified': True} if row['boss_followup'].get('replied_at') else {}))


def reserve(cursor, tenant, user, tool, args, invocation_id):
    """Called only for a new row. Rollback covers both queue insertion and reservation."""
    bound = args.get('followup')
    channel = args.get('exchange')
    if not isinstance(bound, dict) or type(bound.get('resume_id')) is not int:
        raise DeviceOperationUnresolved(STOP)
    target = dict(bound)
    rid = target.pop('resume_id')
    if (not valid_target(target, recommendation=False) or
            (tool == 'boss_read_chat' and set(args) != {'followup'}) or
            (tool == 'boss_send_to' and (channel not in CHANNELS or args.get('to') != target['name']
                or set(args)-{'reply_verified'} != {'followup', 'exchange', 'to'}))):
        raise DeviceOperationUnresolved(STOP)
    cursor.execute(f"""SELECT boss_followup FROM bs_recruiting_operator_resumes
        WHERE {_BOUND} AND id=%s AND boss_target-'card'=%s FOR UPDATE""", (tenant, user, rid, Json(target)))
    row = cursor.fetchone()
    if not row or args.get('reply_verified') and not row['boss_followup'].get('replied_at'):
        raise DeviceOperationUnresolved(STOP)
    if not channel:
        return
    status = row['boss_followup']
    key = channel + '_invocation'
    if status.get(channel) == 'requested':
        raise DeviceOperationUnresolved(STOP)
    if status.get(channel) == 'unknown':
        # A queued cancellation / stale manifest rejection never reached a device.
        cursor.execute("""SELECT 1 FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s
            AND id=%s AND claimed_at IS NULL AND state IN ('cancelled','failed','expired') AND effect='none'""",
            (tenant, user, status.get(key)))
        if not cursor.fetchone():
            raise DeviceOperationUnresolved(STOP)
    cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=boss_followup||%s
        WHERE tenant_id=%s AND user_id=%s AND id=%s""",
        (Json({channel:'unknown', key:invocation_id}), tenant, user, rid))


def _greeted(cursor, row, data):
    args = row['arguments_json']
    confirmed = data.get('confirmed_items')
    if not isinstance(confirmed, list) or args.get('dry_run'):
        return
    tenant, user = row['tenant_id'], row['user_id']
    ref = args.get('candidate_ref') or ''
    ranked_id = None
    if isinstance(ref, str) and ref.startswith('boss-ranked-v1:'):
        _, batch, _, card = ref.split(':')
        cursor.execute("""SELECT boss_ranking FROM local_tool_invocations
            WHERE tenant_id=%s AND user_id=%s AND session_id=%s AND device_id=%s AND id=%s""",
            (tenant, user, row['session_id'], row['device_id'], batch))
        state = cursor.fetchone()
        items = (state and state['boss_ranking'] or {}).get('items', [])
        ranked_id = next((i['resume_id'] for i in items if i['key']==card and i['name']==args['name']), None)
        if not ranked_id:
            return
    for item in confirmed:
        if not isinstance(item, dict) or item.get('greeted') is not True:
            continue
        target = item.get('boss_target')
        if not valid_target(target) or item.get('name') != target['name']:
            continue
        if ((args.get('names') and target['name'] not in args['names'])
                or (args.get('name') and target['name'] != args['name'])):
            continue
        if row['state']=='succeeded':
            if row['tool_name']=='boss_greet_detail':
                if data.get('greeted') is not True or data.get('name') != target['name']:
                    continue
            elif not data.get('greeted') or args.get('names') and target['name'] not in (data.get('greeted_names') or []):
                continue
        # Repeated reads of the exact same candidate use the latest capture.
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=
            jsonb_build_object('greeted_at', LOCALTIMESTAMP, 'greeting_invocation', %s::text)
            WHERE tenant_id=%s AND user_id=%s AND boss_followup IS NULL AND id=(
                SELECT id FROM bs_recruiting_operator_resumes WHERE tenant_id=%s AND user_id=%s
                AND source='boss' AND candidate_name=%s AND job_name=%s AND boss_target=%s
                AND id=COALESCE(%s,id) ORDER BY id DESC LIMIT 1)""",
            (str(row['id']), tenant, user, tenant, user, target['name'], target['job'], Json(target), ranked_id))


def record(cursor, row):
    from .execution_receipts import has_receipt_effect_conflict
    result = row.get('result_json') or {}
    data = result.get('data')
    data = data if isinstance(data, dict) else {}
    effect = row['effect']
    if has_receipt_effect_conflict(dict(effect=effect, data=data)):
        return
    success = result.get('success') is True and row['state'] == 'succeeded'
    args = row['arguments_json']
    if row['tool_name'] in ('boss_greet', 'boss_greet_detail', 'boss_greet_selected'):
        if (success and effect == 'applied') or (not success and effect in ('partial', 'unknown')):
            _greeted(cursor, row, data)
        return
    if not args.get('followup'):
        return
    identity = row['tenant_id'], row['user_id'], args['followup']['resume_id']
    if success and data.get('replied') is True and effect in ('none', 'applied'):
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=
            boss_followup||jsonb_build_object('replied_at', LOCALTIMESTAMP)
            WHERE tenant_id=%s AND user_id=%s AND id=%s AND NOT (boss_followup ? 'replied_at')""", identity)
    channel = args.get('exchange')
    if channel in CHANNELS:
        if success and effect == 'applied' and data.get('replied') is True and data.get('status') == 'requested':
            status = 'requested'
        elif effect == 'none' and row['state'] in ('failed', 'succeeded'):
            status = 'disabled' if data.get('status') == 'disabled' else 'not_sent'
        else:
            return  # Keep the per-channel unknown reservation.
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=boss_followup||%s
            WHERE tenant_id=%s AND user_id=%s AND id=%s AND boss_followup->>%s=%s""",
            (Json({channel: status}), *identity, channel+'_invocation', str(row['id'])))
