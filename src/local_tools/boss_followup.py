"""BOSS greeting and exchange receipts. No chat text or actual contact details."""

import re

from psycopg2.extras import Json

from src.db.database import get_db_connection
from .repository import DeviceOperationUnresolved

STOP = 'BOSS_FOLLOWUP_UNAVAILABLE'
MESSAGE = '简历跟进身份不符、无已确认招呼或该渠道已申请/待核对；未派发，请先核对原记录'
REPLY_MESSAGE = '该简历的自动回复已发出或已有未决调用；未派发，请先核对原记录'


def stop_message(tool):
    """预留拒绝（STOP）的模型可读文案：按工具区分招呼跟进与牛人主动回复。"""
    return REPLY_MESSAGE if tool == 'boss_inbound_reply' else MESSAGE
CHANNELS = ('phone', 'wechat')


def original_intent(tool, saved):
    """Project the immutable device request back to its model arguments without another lookup."""
    if tool == 'boss_inbound_reply':
        # 保存的 CLI 入参 { followup, message, exchange } → 模型入参 { resume_id, exchange }。
        # 话术正文不参与投影：话术在下发时解析并固化进已绑定的调用，恢复时只轮询原调用，
        # 不会重新解析（现状口径）。
        if not isinstance(saved, dict) or not isinstance(saved.get('followup'), dict):
            return None
        resume_id = saved['followup'].get('resume_id')
        if type(resume_id) is not int:
            return None
        intent = {'resume_id': resume_id}
        if 'exchange' in saved:
            intent['exchange'] = saved['exchange']
        return intent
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


# boss_inbound_reply 的派发前专用模型入参：只在派发时消费（校验/指纹/分数线），不进 CLI
# 入参与 original_intent 投影，恢复意图比对前剔除（含显式 None——normalize_provided_parameters
# 会把显式传入的可选字段连 None 一起带上，剔除兜底避免恢复误判 LOCAL_PHASE_INTENT_CHANGED）
_REPLY_PRECHECK_ONLY_KEYS = ('script_token', 'min_score', 'script_content')


def intent_matches(tool, saved, arguments):
    """恢复时的意图比对（original_intent 的恢复入口）：boss_inbound_reply 的模型入参含
    script_token/min_score/script_content（派发前消费，不进 CLI 入参与 original_intent 投影），
    比对前剔除；其余工具照旧逐键比较。"""
    if tool == 'boss_inbound_reply' and isinstance(arguments, dict):
        arguments = {key: value for key, value in arguments.items()
                     if key not in _REPLY_PRECHECK_ONLY_KEYS}
    return original_intent(tool, saved) == arguments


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


def find_stored_inbound(tenant, user, target, *, exclude_invocation=None):
    """牛人主动读取入库前的查重（评审修复问题 3）：与 filter_processed_targets 同一口径
    （source='boss_inbound' 且 boss_target 四元组全等）取最新一条已入库行，排除指定
    invocation（同一调用恢复时不得把自己刚入库的行当成重复）。首次失败未入库时查不到行，
    返回 None（允许重试识别）。返回摘要字段，绝不含图片与简历全文。
    """
    if not valid_target(target, recommendation=False):
        return None
    excluded = "AND boss_followup->>'inbound_invocation' <> %s" if exclude_invocation else ""
    params = [tenant, user, Json(target)]
    if exclude_invocation:
        params.append(str(exclude_invocation))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""SELECT id AS resume_id, candidate_name, job_name, job_id,
                COALESCE(jsonb_array_length(images), 0) AS image_count,
                resume_summary, match_score, match_status, match_summary
            FROM bs_recruiting_operator_resumes
            WHERE tenant_id=%s AND user_id=%s AND source='boss_inbound' AND boss_target=%s
            {excluded}
            ORDER BY id DESC LIMIT 1""", params)
        row = cursor.fetchone()
    if not row:
        return None
    stored = dict(row)
    stored['resume_id'] = int(stored['resume_id'])
    stored['job_id'] = str(stored['job_id']) if stored.get('job_id') is not None else None
    stored['image_count'] = int(stored.get('image_count') or 0)
    stored['summary_preview'] = (stored.pop('resume_summary') or '')[:80]
    return stored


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

# 牛人主动回复只作用于「牛人主动」入库且有处理记录的简历（boss-inbound-greeting 设计 §6.4）
_INBOUND = """tenant_id=%s AND user_id=%s AND source='boss_inbound'
    AND boss_followup ? 'inbound_at'"""


def resolve_inbound(tenant, user, rid):
    """牛人主动回复的派发前解析（设计 §6.4）：返回简历行的回复判定字段；
    非牛人主动来源、缺 inbound_at 处理记录或身份四元组不完整时返回 None；
    四元组有效但简历已关联职位且其当前职位名（改绑时回填 canonical job_name）与原会话
    职位不一致时返回 {'job_mismatch': True}，由调用方拒绝；job_name 为空（未关联/清除
    关联）不判失配，由调用方走既有的「未关联职位」拒绝。match_score 供 min_score
    分数线判定（2026-12-24 无人值守调整；库里为 INT，空表示未评分）。"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""SELECT boss_target, boss_followup, match_status, match_score, job_id, job_name
            FROM bs_recruiting_operator_resumes WHERE {_INBOUND} AND id=%s""", (tenant, user, rid))
        row = cursor.fetchone()
    if not row or not valid_target(row['boss_target'], recommendation=False):
        return None
    if row.get('job_name') and row['job_name'] != row['boss_target'].get('job'):
        return {'job_mismatch': True}
    return dict(row)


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
    if tool == 'boss_inbound_reply':
        return _reserve_inbound_reply(cursor, tenant, user, args, invocation_id)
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


def _reserve_inbound_reply(cursor, tenant, user, args, invocation_id):
    """牛人主动回复的预留（设计 §6.4）：行锁下按回复状态放行，并预留回复与各渠道。

    - reply_status 为 sent → 拒绝（每份简历至多回复一次）；
    - 为 unknown → 仅当原调用从未到达设备（已取消、失败或过期且 effect=none）才放行；
    - 放行后写 reply_status/reply_invocation，并把本次要申请的各渠道写 unknown 与对应 invocation。
    """
    bound = args.get('followup')
    if (not isinstance(bound, dict) or type(bound.get('resume_id')) is not int
            or not isinstance(args.get('message'), str) or not args['message'].strip()
            or set(args) - {'exchange'} != {'followup', 'message'}
            or (args.get('exchange') or 'both') not in ('both', *CHANNELS)):
        raise DeviceOperationUnresolved(STOP)
    target = {k: v for k, v in bound.items() if k != 'resume_id'}
    rid = bound['resume_id']
    if not valid_target(target, recommendation=False):
        raise DeviceOperationUnresolved(STOP)
    # job_name=boss_target->>'job'（评审修复问题 2，与 _BOUND 同一做法）：解析通过后、
    # 入队前被改绑职位的行在此被拦下（锁内复核，失配抛 STOP 回滚）。
    cursor.execute(f"""SELECT boss_followup FROM bs_recruiting_operator_resumes
        WHERE {_INBOUND} AND id=%s AND boss_target-'card'=%s
        AND job_name=boss_target->>'job' FOR UPDATE""", (tenant, user, rid, Json(target)))
    row = cursor.fetchone()
    if not row:
        raise DeviceOperationUnresolved(STOP)
    status = row['boss_followup']
    if status.get('reply_status') == 'sent':
        raise DeviceOperationUnresolved(STOP)
    if status.get('reply_status') == 'unknown':
        # A queued cancellation / stale manifest rejection never reached a device.
        cursor.execute("""SELECT 1 FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s
            AND id=%s AND claimed_at IS NULL AND state IN ('cancelled','failed','expired') AND effect='none'""",
            (tenant, user, status.get('reply_invocation')))
        if not cursor.fetchone():
            raise DeviceOperationUnresolved(STOP)
    exchange = args.get('exchange') or 'both'
    channels = list(CHANNELS) if exchange == 'both' else [exchange]
    reservation = {'reply_status': 'unknown', 'reply_invocation': invocation_id}
    for channel in channels:
        reservation[channel] = 'unknown'
        reservation[channel + '_invocation'] = invocation_id
    cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=boss_followup||%s
        WHERE tenant_id=%s AND user_id=%s AND id=%s""", (Json(reservation), tenant, user, rid))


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
    if row['tool_name'] == 'boss_inbound_reply':
        # 牛人主动回复（boss-inbound-greeting 设计 §6.4）：replied_at 语义（对方回复时间）不适用，
        # 走独立的回复与渠道回执，不落入下方招呼跟进分支。
        _record_inbound_reply(cursor, row, success, effect, args, data)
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


def _record_inbound_reply(cursor, row, success, effect, args, data):
    """牛人主动回复的回执（boss-inbound-greeting 设计 §6.4）。

    - 消息 sent（成功回执 message=sent，或失败/未知回执的 confirmed_items 已含 sent=True 的
      条目——消息已确认发出、后续步骤失败）→ reply_status='sent'、reply_at（以尚不存在为条件，
      只写一次），并在同一事务写一条出站沟通记录（内容=下发的话术原文）；
    - 终态回执且 effect=none（核验不过的零输入成功回执，或设备已领取后输入前失败的回执）→
      not_sent（允许之后重试）；其余（结果未知等）保持预留时的 unknown，预留规则负责拦截；
    - 渠道：终态回执里明确给出的状态直接落库——requested → requested；skipped（本次没轮到）
      → not_sent；disabled → disabled；not_sent → not_sent；unknown 或缺省保持预留时的 unknown。
    渠道更新以本调用的 *_invocation 绑定为条件，旧调用的回执改不动新预留。
    """
    bound = args.get('followup')
    if not isinstance(bound, dict) or type(bound.get('resume_id')) is not int:
        return
    tenant, user, rid = row['tenant_id'], row['user_id'], bound['resume_id']
    identity = tenant, user, rid
    invocation = str(row['id'])
    sent = success and data.get('message') == 'sent'
    if not sent and not success and effect in ('applied', 'partial', 'unknown'):
        # 消息已确认发出、后续步骤失败（与打招呼链路 _greeted 读 confirmed_items 同一依据）
        confirmed = data.get('confirmed_items')
        sent = isinstance(confirmed, list) and any(
            isinstance(item, dict) and item.get('sent') is True for item in confirmed)
    if sent:
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=
            boss_followup||jsonb_build_object('reply_status','sent','reply_at',LOCALTIMESTAMP)
            WHERE tenant_id=%s AND user_id=%s AND id=%s AND boss_followup->>'reply_invocation'=%s
              AND NOT (boss_followup ? 'reply_at')""", (*identity, invocation))
        if cursor.rowcount:
            # 发送成功同事务写出站沟通记录（内容=话术原文；无简历行时由外键校验抛错回滚）
            from src.services.recruiting_resume_timeline_service import create_comm_log_in_tx
            create_comm_log_in_tx(cursor, tenant, rid, 'out', 'boss', args.get('message') or '', user)
    elif effect == 'none' and row['state'] in ('failed', 'succeeded'):
        # 零效果终态：无论失败 envelope（data 无 message 键）还是核验不过的成功回执，都允许重试
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=
            boss_followup||jsonb_build_object('reply_status','not_sent')
            WHERE tenant_id=%s AND user_id=%s AND id=%s AND boss_followup->>'reply_invocation'=%s""",
            (*identity, invocation))
    for channel in CHANNELS:
        status = data.get(channel)
        if status in ('requested', 'disabled', 'not_sent'):
            final = status
        elif status == 'skipped':
            final = 'not_sent'
        else:
            continue  # unknown 或缺省：保持预留时的 unknown。
        cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=boss_followup||%s
            WHERE tenant_id=%s AND user_id=%s AND id=%s AND boss_followup->>%s=%s""",
            (Json({channel: final}), tenant, user, rid, channel+'_invocation', invocation))
