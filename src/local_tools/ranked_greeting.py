"""Server-owned segment scores and single-card dispatch for BOSS ranked greetings."""

import asyncio
import re

from psycopg2.extras import Json

from src.db.database import get_db_connection
from .repository import DeviceOperationUnresolved, observed_invocation

PREFIX = 'boss-ranked-v1:'
DIGEST = re.compile(r'[0-9a-f]{64}')
TERMINAL = ('recommendations_boundary', 'no_matching_candidates')
STOP = 'RANKED_ACTION_CHANGED'
MESSAGE = '原筛选范围、授权或下一步已变化；请核对最新分段回执，未派发，不按姓名替代'


def advance(previous, config, scope, items, reason, *, sent=0):
    """Start the next segment only after the previous one has settled."""
    segment = [] if previous.get('ready') else previous.get('items', [])
    segment = segment + items
    screened = previous.get('screened', 0) + len(items)
    size = config.get('segment_size', 20)
    total = config.get('screen_limit')
    ended = reason in TERMINAL or screened == total
    blocked = (previous.get('scope', scope) != scope or reason not in (*TERMINAL, 'limit_reached', 'viewport_complete')
               or len(segment) > size or total is not None and screened > total)
    return dict(config=config, scope=scope, items=segment, screened=screened,
                ready=ended or len(segment) == size, ended=ended, blocked=blocked,
                contacted=previous.get('contacted', 0) + sent)


def decision(batch_id, state, outcomes):
    """Expose only one executable step. Every dispatch rechecks it under lock."""
    config = state['config']
    sent = outcomes.count('sent')
    total = state['contacted'] + sent
    remaining = config['contact_limit'] - total
    result = dict(tool=None, arguments=None, screened=state['screened'], contacted=total,
                  segment_screened=len(state['items']), segment_contacted=sent)
    if state['blocked'] or 'unknown' in outcomes:
        return dict(result, reason='verification_required')
    if state['ready'] and remaining > 0 and sent < config.get('segment_limit', 5):
        eligible = sorted((x for x in state['items'] if x['status'] == 'matched'
                           and type(x['score']) is int and 0 <= x['score'] <= 100),
                          key=lambda x: -x['score'])
        if len(outcomes) < len(eligible):
            target = eligible[len(outcomes)]
            ref = f"{PREFIX}{batch_id}:{state['scope']}:{target['key']}"
            return dict(result, tool='boss_greet_selected', score=target['score'],
                        arguments=dict(name=target['name'], candidate_ref=ref))
    if state['ended'] or remaining <= 0 and not config.get('screen_limit'):
        return dict(result, reason='completed')
    count = 0 if state['ready'] else len(state['items'])
    limit = min(3, config.get('segment_size', 20) - count)
    if config.get('screen_limit'):
        limit = min(limit, config['screen_limit'] - state['screened'])
    return dict(result, tool='boss_resume_next', arguments=dict(continue_from=batch_id, limit=limit))


def inherited_ranked(arguments, data):
    if not arguments.get('ranked'):
        return {}
    keys = (data.get('processed_cards') or []) + [item['card_key'] for item in data.get('resumes', []) if isinstance(item, dict) and item.get('card_key')]
    keys = [key for key in keys if isinstance(key, str) and DIGEST.fullmatch(key)]
    return dict(ranked=arguments['ranked'], ranked_scope=data.get('ranked_scope'),
                exclude_cards=list(dict.fromkeys(arguments.get('exclude_cards', []) + keys)))


def _outcome(record):
    row = observed_invocation(record)
    result = row.get('result_json') or {}
    data = result.get('data') or {}
    if row['state'] == 'succeeded' and result.get('success') is True:
        name = row['arguments_json']['name']
        if row['effect'] == 'applied' and data.get('greeted') == 1 and data.get('greeted_names') == [name]:
            return 'sent'
        if row['effect'] == 'none' and data.get('greeted') == 0 and (
                data.get('already_greeted') is True or data.get('missing_names') == [name]):
            return 'skipped'
    return 'unknown'


def _step(cursor, batch_id, identity):
    cursor.execute("""SELECT boss_ranking FROM local_tool_invocations
        WHERE tenant_id=%s AND user_id=%s AND session_id=%s AND device_id=%s
        AND id=%s AND tool_name IN ('boss_resume_batch','boss_resume_next') FOR UPDATE""",
        (*identity, batch_id))
    row = cursor.fetchone()
    state = row and row['boss_ranking']
    if not state:
        raise DeviceOperationUnresolved(STOP)
    cursor.execute("""SELECT arguments_json,state,effect,result_json FROM local_tool_invocations
        WHERE tenant_id=%s AND user_id=%s AND session_id=%s AND device_id=%s
        AND tool_name='boss_greet_selected' AND arguments_json->>'candidate_ref' LIKE %s""",
        (*identity, PREFIX + batch_id + ':%'))
    outcomes = [_outcome(dict(record)) for record in cursor.fetchall()]
    return state, decision(batch_id, state, outcomes)


def authorize(cursor, identity, tool, arguments):
    """Called while holding the original invocation admission and device locks."""
    if tool == 'boss_greet_selected':
        batch_id = arguments['candidate_ref'].split(':')[1]
        state, step = _step(cursor, batch_id, identity)
        if step['tool'] != tool or step['arguments'] != arguments:
            raise DeviceOperationUnresolved(STOP)
        config = state['config']
    else:
        config = arguments['ranked']
        limit = arguments.get('limit') or 1
        if tool == 'boss_resume_next':
            state, step = _step(cursor, arguments['continue_from'], identity)
            if (state['config'] != config or state['scope'] != arguments.get('ranked_scope')
                    or step['tool'] != tool or limit > step['arguments']['limit']):
                raise DeviceOperationUnresolved(STOP)
        elif limit > min(config.get('segment_size', 20), config.get('screen_limit', 3)):
            raise DeviceOperationUnresolved(STOP)
    cursor.execute("""SELECT 1 FROM bs_recruiting_operator_jobs
        WHERE tenant_id=%s AND id=%s AND status='active' AND greeting_mode='ranked'""",
        (identity[0], config['job_id']))
    if not cursor.fetchone():
        raise DeviceOperationUnresolved(STOP)


def _record(batch_id, items, reason, scope, args):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        # Avoid loading the original base64 images a second time.
        cursor.execute("""SELECT tenant_id,user_id,session_id,device_id FROM local_tool_invocations
            WHERE id=%s AND tenant_id=%s AND user_id=%s AND session_id=%s""",
            (batch_id, args['_trusted_tenant_id'], args['_trusted_user_id'], args['_session_id']))
        identity = _identity(cursor.fetchone())
        previous, sent = {}, 0
        if args.get('continue_from'):
            previous, step = _step(cursor, args['continue_from'], identity)
            sent = step['segment_contacted']
        state = advance(previous, args['ranked'], scope, items, reason, sent=sent)
        cursor.execute("""UPDATE local_tool_invocations SET boss_ranking=%s
            WHERE tenant_id=%s AND user_id=%s AND session_id=%s AND device_id=%s
              AND id=%s AND boss_ranking IS NULL""", (Json(state), *identity, batch_id))
        _, step = _step(cursor, batch_id, identity)
        conn.commit()
        return step


def _identity(invocation):
    return tuple(invocation[k] for k in ('tenant_id', 'user_id', 'session_id', 'device_id'))


def after_greeting(invocation):
    batch_id = invocation['arguments_json']['candidate_ref'].split(':')[1]
    with get_db_connection() as conn:
        return _step(conn.cursor(), batch_id, _identity(invocation))[1]


async def check_ranked_page(kwargs, data):
    """A changed page must not incur recognition charges for another job."""
    if not kwargs.get('ranked'):
        return None
    from src.services.recruiting_job_service import get_job
    job_id = kwargs['ranked']['job_id']
    job = await asyncio.to_thread(get_job, kwargs['_trusted_tenant_id'], job_id)
    scope = data.get('ranked_scope')
    if (not job or job['job_name'] != data.get('job_name')
            or not isinstance(scope, str) or not DIGEST.fullmatch(scope)
            or kwargs.get('ranked_scope', scope) != scope
            or any(isinstance(item, dict) and (item.get('job_name') != job['job_name']
                    or item.get('job_id') and str(item['job_id']) != job_id)
                   for item in data.get('resumes') or [])):
        return dict(success=False, code=STOP, effect='none', data=None,
                    message='原职位或筛选范围无法核对，未识别、未计费或发送，请检查推荐列表')
    return None


async def finish_batch(kwargs, original, result, *, ordinals=None):
    """Pair successful scores with original cards by ordinal, never by candidate name."""
    if not kwargs.get('ranked') or not result.get('success'):
        return result
    data = result['data']
    raw = original['data']
    config = kwargs['ranked']
    scope = raw.get('ranked_scope')
    summaries = data.get('resumes') or []
    if ordinals is None:
        ordinals = range(len(raw['resumes']))
    valid = (original.get('effect') == 'none' and DIGEST.fullmatch(scope or '')
             and len(summaries) == len(ordinals))
    items = []
    for ordinal, summary in zip(ordinals, summaries):
        payload = raw['resumes'][ordinal]
        if (str(summary.get('job_id')) != config['job_id']
                or summary.get('candidate_name') != payload.get('candidate_name')):
            valid = False
            continue
        items.append(dict(key=payload['card_key'], name=summary['candidate_name'],
                          score=summary.get('match_score'), status=summary.get('match_status'),
                          resume_id=summary['resume_id']))
    batch_id = original['invocation_id']
    step = await asyncio.to_thread(_record, batch_id, items,
        raw.get('stop_reason') if valid else 'invalid', scope, kwargs)
    data['ranking'] = step
    data['continuation'] = dict(available=step['tool'] == 'boss_resume_next',
        reason=step.get('reason') or step['tool'], tool=step['tool'] if step['tool'] == 'boss_resume_next' else None,
        arguments=step['arguments'] if step['tool'] == 'boss_resume_next' else None)
    if step.get('reason') == 'verification_required':
        result['message'] += '；本段读取或评分不完整，已停止打招呼，请核对'
    return result
