"""Resolve an automatic WeCom send from its original receipt or trusted reads."""

import json
from math import floor

from src.local_tools import repository


SEND_COLUMNS = '''i.*,
    EXTRACT(EPOCH FROM i.started_at::timestamptz) AS started_epoch,
    EXTRACT(EPOCH FROM i.finished_at::timestamptz) AS finished_epoch'''
MAX_OBSERVATION_PAGES = 64


def _data(row):
    value = (row.get('result_json') or {}).get('data')
    return value if isinstance(value, dict) else {}


def _newlines(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _text_variants(text):
    return {text, text[:-1]} if text.endswith('\n') else {text}


def _page_outbound(pages, session, account, generation, start, end, texts):
    found, unreadable = {}, False
    for page in pages:
        if page.get('self_user_id') != account or page.get('source_generation') != generation:
            continue
        sessions = page.get('sessions') or [page]
        for view in sessions:
            if not isinstance(view, dict) or view.get('session') != session:
                continue
            for msg in view.get('messages') or []:
                if (not isinstance(msg, dict) or msg.get('side') != 'self' or msg.get('system') is True
                        or msg.get('kind') not in (None, 'text')):
                    continue
                sent_at = msg.get('send_time')
                if type(sent_at) is int and not start <= sent_at <= end:
                    continue
                if (msg.get('sender_id') != account or msg.get('parse_trusted') is not True
                        or type(msg.get('msg_id')) is not int or type(sent_at) is not int
                        or not isinstance(msg.get('text'), str)):
                    unreadable = True
                    continue
                body = _newlines(msg['text'])
                if body in texts:
                    found[msg['msg_id']] = msg
    return found, unreadable


def _archive_outbound(cursor, send, session, account, generation, start, end, text, texts):
    cursor.execute('''SELECT m.source_message_id AS msg_id,m.text,m.send_invocation_id,m.sender_name,
                             m.sender_side AS side,m.sender_id,m.sender_platform,
                             EXTRACT(EPOCH FROM m.sent_at)::bigint AS send_time
                        FROM bs_wecom_messages m JOIN bs_wecom_conversations c
                          ON c.id=m.conversation_id AND c.tenant_id=m.tenant_id AND c.user_id=m.user_id
                       WHERE c.tenant_id=%s AND c.user_id=%s
                         AND c.source_account_id=%s AND c.session_locator=%s AND m.source_generation=%s
                         AND m.sender_id=%s AND m.sender_side='self' AND NOT m.system AND m.parse_trusted
                         AND (m.send_invocation_id=%s OR (c.device_id=%s AND m.send_invocation_id IS NULL AND m.kind='text'
                           AND m.sent_at BETWEEN to_timestamp(%s) AND to_timestamp(%s)
                           AND replace(replace(m.text, E'\\r\\n', E'\\n'), E'\\r', E'\\n')=ANY(%s)))
                       ORDER BY (m.send_invocation_id IS NOT NULL) DESC,
                                (replace(replace(m.text, E'\\r\\n', E'\\n'), E'\\r', E'\\n')=%s) DESC NULLS LAST,
                                m.source_message_id LIMIT 4''',
                   (send['tenant_id'], send['user_id'], account, session, generation, account,
                    send['id'], send['device_id'], start, end, list(texts), text))
    return cursor.fetchall()


def _status_receipt(cursor, send):
    # Only the dedicated server-created status invocation is in this scope.
    # Its origin, device and receipt were revalidated at enqueue, claim and start.
    cursor.execute('''SELECT state,effect,error_code,result_json FROM local_tool_invocations
                        WHERE tenant_id=%s AND user_id=%s AND device_id=%s AND session_id=%s
                          AND provider_key='wecom' AND tool_name='wecom_send_status'
                          AND business_kind='wecom_send_status' AND business_ref->>'send_invocation_id'=%s
                          AND state IN ('succeeded','unknown')''',
                   (send['tenant_id'], send['user_id'], send['device_id'], send['session_id'], str(send['id'])))
    reasons = set()
    for row in cursor.fetchall():
        observed = repository.observed_invocation(dict(row))
        if observed['state'] != 'succeeded':
            continue
        payload = _data(observed)
        detail = payload.get('reconciliation') or {}
        if payload.get('send_status') == 'confirmed':
            return 'confirmed', detail
        if isinstance(detail, dict) and detail.get('reason') in ('ambiguous', 'scan_limit'):
            reasons.add(detail['reason'])
    return ('ambiguous' if 'ambiguous' in reasons else 'scan_limit' if reasons else None), None


def monitor_read_start(cursor, item):
    """Current parallel read start from the service, never from client payload."""
    invocation = item.get('monitor_invocation_id')
    if invocation:
        cursor.execute('''SELECT EXTRACT(EPOCH FROM COALESCE(started_at,claimed_at,created_at)::timestamptz) AS started
                            FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s AND device_id=%s
                              AND id=%s AND business_kind='wecom_proxy_monitor_read' ''',
                       (item['tenant_id'], item['user_id'], item['device_id'], invocation))
        row = cursor.fetchone()
        return row['started'] if row else None
    return None


def _previous_monitor_pages(cursor, send, session, start):
    """Reuse accepted pages, including pages already consumed by the read cursor."""
    cursor.execute('''SELECT result_json->'data' AS page FROM local_tool_invocations
                       WHERE tenant_id=%s AND user_id=%s AND device_id=%s AND provider_key='wecom'
                         AND tool_name='wecom_read_sessions' AND business_kind='wecom_proxy_monitor_read'
                         AND arguments_json->'sessions'=%s::jsonb AND state='succeeded'
                         AND business_ref->>'monitor_purpose' IS DISTINCT FROM 'baseline'
                         AND finished_at::timestamptz>=to_timestamp(%s)
                         AND jsonb_typeof(result_json->'data')='object'
                       ORDER BY finished_at DESC,id DESC LIMIT %s''',
                   (send['tenant_id'], send['user_id'], send['device_id'], json.dumps([session]),
                    start, MAX_OBSERVATION_PAGES + 1))
    return [row['page'] for row in cursor.fetchall()]


def safe_to_retry(send, evidence):
    current = repository.observed_invocation(send)
    return evidence == 'SEND_NOT_OBSERVED' or (current.get('effect') == 'none'
        and current['state'] in {'failed', 'cancelled', 'expired'})


def confirmed_message(send, session, account, generation, detail):
    """Project an outbound whose original receipt established its source message ID."""
    if not isinstance(detail, dict) or detail.get('source_generation') != generation:
        return None
    msg_id = detail.get('message_id')
    if type(msg_id) is not int:
        return None
    fragment = _data(send).get('observed_chat')
    if isinstance(fragment, dict) and fragment.get('session') == session and fragment.get('source_generation') == generation:
        for message in fragment.get('messages') or ():
            if (isinstance(message, dict) and message.get('msg_id') == msg_id
                    and message.get('side') == 'self' and message.get('sender_id') == account):
                return message
    text = (send.get('arguments_json') or {}).get('text')
    if isinstance(text, str):
        return {'msg_id': msg_id, 'text': text, 'side': 'self', 'sender_id': account, 'sender_platform': 'wecom'}
    return None


def observed_result(cursor, send, *, session, account, generation, pages=(), read_start=None):
    """Return status, evidence, and any identified original outbound message."""
    if send['state'] not in repository.TERMINAL_STATES:
        return None, None, None
    current = repository.observed_invocation(send)
    if current['state'] == 'succeeded' and _data(current).get('verification') == 'local-record' \
            and _data(current).get('session') == session:
        return 'sent', 'local_record', confirmed_message(
            current, session, account, generation, _data(current).get('verification_detail'))
    if current['state'] in {'failed', 'cancelled', 'expired'} and current.get('effect') == 'none':
        return 'not_sent', current.get('error_code') or 'SEND_NOT_EXECUTED', None

    arguments = send.get('arguments_json') or {}
    if send['tool_name'] != 'wecom_message_send' or arguments.get('session') != session:
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None
    status_receipt, detail = _status_receipt(cursor, send)
    if status_receipt == 'confirmed':
        return 'sent', 'original_receipt', confirmed_message(current, session, account, generation, detail)
    requested = arguments.get('text')
    if not generation or not isinstance(requested, str):
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None
    text = _newlines(requested)
    texts = _text_variants(text)
    started, finished = send.get('started_epoch'), send.get('finished_epoch')
    start = floor(started) if started is not None else None
    end = floor(finished) if finished is not None else None
    archived = _archive_outbound(cursor, send, session, account, generation, start, end, text, texts)
    for row in archived:
        if row['send_invocation_id'] == send['id']:
            return 'sent', 'bound_outbound', dict(row)
    if start is None or end is None:
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None
    payload = _data(current)
    diagnostics = {check.get('reason') for check in (payload.get('localdb_verification') or [])
                   if isinstance(check, dict) and check.get('reason') in ('ambiguous', 'scan_limit')}
    if status_receipt == 'ambiguous' or 'ambiguous' in diagnostics:
        return 'not_sent', 'SEND_OUTBOUND_AMBIGUOUS', None
    previous = _previous_monitor_pages(cursor, send, session, start)
    if len(previous) > MAX_OBSERVATION_PAGES:
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None
    if pages and (pages[-1].get('has_more') is True or read_start is not None and read_start < finished):
        return None, None, None  # Later pages can still supply, or disambiguate, the outbound.
    matches = {row['msg_id']: dict(row) for row in archived}
    fragment = payload.get('observed_chat')
    original = ({**fragment, 'self_user_id': account},) if isinstance(fragment, dict) else ()
    observed, unreadable = _page_outbound((*original, *previous, *pages), session, account, generation, start, end, texts)
    matches.update(observed)
    if unreadable:
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None  # An incomplete history cannot justify a repeat.
    exact = [msg_id for msg_id, message in matches.items() if _newlines(message['text']) == text]
    candidates = exact or list(matches)
    if len(candidates) == 1:
        return 'sent', 'matching_outbound', matches[candidates[0]]
    if candidates:
        return 'not_sent', 'SEND_OUTBOUND_AMBIGUOUS', None
    if (not pages or pages[-1].get('has_more') is not False or pages[-1].get('source_generation') != generation
            or pages[-1].get('history_truncated') is True or current.get('effect') in {'applied', 'partial'}
            or 'scan_limit' in diagnostics or status_receipt == 'scan_limit'):
        return 'not_sent', 'SEND_EVIDENCE_UNAVAILABLE', None
    return 'not_sent', 'SEND_NOT_OBSERVED', None
