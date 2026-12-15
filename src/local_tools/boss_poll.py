"""One queued Runtime round per idle device. Only the scheduler creates a candidate list."""
from typing import Literal

from loguru import logger
from psycopg2.extras import Json
from pydantic import BaseModel, Field, StrictBool, model_validator

from src.config.settings import settings
from src.db.database import get_db_connection
from . import boss_followup, catalog, device_policy, repository
from .execution_receipts import has_receipt_effect_conflict
from .plugin_manifests import MANIFEST_DIGESTS, load_device_tools

TOOL = 'boss_followup_batch'
PROVIDER = 'boss-recruiting'
KIND = 'boss_greeting_poll'


class PollSettings(BaseModel):
    enabled: StrictBool = False
    scope: Literal['ranked20', 'window'] = 'ranked20'
    channel: Literal['wechat', 'phone', 'both'] = 'wechat'
    window_hours: int = Field(24, ge=1, le=24)
    interval_minutes: int = Field(15, ge=1)

    @model_validator(mode='after')
    def validate_scope(self):
        if self.scope == 'ranked20' and self.channel != 'wechat':
            raise ValueError('测试批次仅申请微信')
        if self.interval_minutes >= self.window_hours * 60:
            raise ValueError('轮询间隔必须短于窗口')
        return self


def _device(cursor, tenant, user):
    cursor.execute("""SELECT id,name,selected,status,last_seen_at,capabilities_json,
        clock_timestamp()::timestamp AS local_now FROM local_tool_devices
        WHERE tenant_id=%s AND user_id=%s AND selected AND status='active' FOR SHARE""", (tenant, user))
    return cursor.fetchone()


def _digest(device):
    if not device or device_policy.device_ready_error(device, TOOL, device['local_now'], declared_provider=PROVIDER):
        return None
    caps = device['capabilities_json'] or {}
    declared = catalog.declared_tools_for_device(caps) or {}
    signed = load_device_tools(settings.agent_runner.plugin_trust_roots, caps, {PROVIDER: declared.get(PROVIDER)})
    if any(provider == PROVIDER and tool['name'] == TOOL for provider, tool in signed):
        return caps[MANIFEST_DIGESTS][PROVIDER]


def _settings(cursor, tenant, user, job):
    cursor.execute("""SELECT p.*,d.name AS device_name FROM bs_recruiting_operator_boss_polls p
        LEFT JOIN local_tool_devices d ON d.id=p.device_id AND d.tenant_id=p.tenant_id AND d.user_id=p.user_id
        WHERE p.tenant_id=%s AND p.user_id=%s AND p.job_id=%s""", (tenant, user, job))
    return cursor.fetchone()


def get(tenant, user, job):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        row = _settings(cursor, tenant, user, job)
        device = _device(cursor, tenant, user)
        same = not row or not row['enabled'] or device and device['id'] == row['device_id']
        return dict(**PollSettings.model_validate(dict(row or {})).model_dump(),
            bound = bool(row and row['batch_id']), available=bool(same and _digest(device)),
            device_name = row['device_name'] if row and row['enabled'] else (device or {}).get('name'))


def save(tenant, user, job, body):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant)
        scope = tenant, user, job
        if body.enabled:
            device = _device(cursor, tenant, user)
            if not _digest(device):
                raise ValueError('请选中在线且支持批量跟进的 BOSS 设备')
            old = _settings(cursor, *scope)
            if old and old['enabled'] and old['device_id'] != device['id']:
                raise ValueError('请先停用原设备的轮询')
            cursor.execute("""SELECT 1 FROM bs_recruiting_operator_jobs
                WHERE tenant_id=%s AND id=%s AND status='active'""", (tenant, job))
            if not cursor.fetchone():
                raise ValueError('职位不存在或未启用')
            cursor.execute("""INSERT INTO bs_recruiting_operator_boss_polls AS p
                (tenant_id,user_id,job_id,device_id,enabled,scope,channel,window_hours,interval_minutes)
                VALUES (%s,%s,%s,%s,true,%s,%s,%s,%s)
                ON CONFLICT (tenant_id,user_id,job_id) DO UPDATE SET
                enabled=true,device_id=excluded.device_id,scope=excluded.scope,channel=excluded.channel,
                window_hours=excluded.window_hours,interval_minutes=excluded.interval_minutes,
                batch_id=CASE WHEN p.enabled AND p.scope=excluded.scope THEN p.batch_id END,
                enabled_at=CASE WHEN p.enabled AND p.scope=excluded.scope THEN p.enabled_at ELSE LOCALTIMESTAMP END""",
                (*scope, device['id'], body.scope, body.channel, body.window_hours, body.interval_minutes))
        else:
            cursor.execute("""UPDATE bs_recruiting_operator_boss_polls SET enabled=false,batch_id=NULL
                WHERE tenant_id=%s AND user_id=%s AND job_id=%s""", scope)
        cursor.execute("""SELECT id FROM local_tool_invocations WHERE tenant_id=%s AND user_id=%s
            AND business_ref->>'job_id'=%s AND business_kind=%s AND state IN ('queued','claimed','running')""",
            (*scope, KIND))
        for row in cursor.fetchall():
            repository.request_cancel_in_tx(cursor, row['id'], tenant)
        conn.commit()
    return get(*scope)


def _eligible(cursor, schedule):
    tenant, user, job, device = (schedule[k] for k in ('tenant_id', 'user_id', 'job_id', 'device_id'))
    if schedule['scope'] == 'ranked20' and not schedule['batch_id']:
        return []
    cursor.execute("""SELECT 1 FROM users u JOIN tenants t ON t.tenant_id=%s
        JOIN bs_recruiting_operator_jobs j ON j.tenant_id=t.tenant_id
        WHERE u.user_id=%s AND j.id=%s AND j.status='active' AND u.status='active'
        AND (u.tenant_id=t.tenant_id OR u.role='platform_admin') AND t.status='active'
        AND (t.expire_at IS NULL OR t.expire_at>clock_timestamp())""", (tenant, user, job))
    if not cursor.fetchone():
        return []
    # Oldest observation first prevents a busy first page starving later candidates.
    cursor.execute(f"""SELECT id,boss_target,boss_followup,
        floor(extract(epoch FROM ((boss_followup->>'greeted_at')::timestamp
            + %s*interval '1 hour')::timestamptz)*1000)::bigint AS expires_at
        FROM bs_recruiting_operator_resumes WHERE {boss_followup._BOUND} AND job_id=%s
        AND (boss_followup->>'greeted_at')::timestamp > LOCALTIMESTAMP-%s*interval '1 hour'
        AND coalesce(boss_followup->>'checked_at',boss_followup->>'greeted_at')::timestamp
             <= LOCALTIMESTAMP-%s*interval '1 minute'
        AND NOT (boss_followup ? 'existing')
        AND coalesce(boss_followup->>'phone','not_sent') IN ('disabled','not_sent')
        AND coalesce(boss_followup->>'wechat','not_sent') IN ('disabled','not_sent')
        AND EXISTS (SELECT 1 FROM local_tool_invocations i
            WHERE i.id=(boss_followup->>'greeting_invocation')::uuid AND i.tenant_id=%s
            AND i.user_id=%s AND i.device_id=%s AND i.tool_name IN ('boss_greet','boss_greet_detail','boss_greet_selected')
            AND (%s='window' OR i.arguments_json->>'candidate_ref' LIKE %s))
        ORDER BY (boss_followup->>'checked_at')::timestamp NULLS FIRST,id LIMIT 5 FOR UPDATE""",
        (schedule['window_hours'], tenant, user, job, schedule['window_hours'], schedule['interval_minutes'],
         tenant, user, device, schedule['scope'], f"boss-ranked-v1:{schedule['batch_id']}:%"))
    return [dict({k:v for k, v in row['boss_target'].items() if k != 'card'},
            resume_id = row['id'], expires_at=row['expires_at'], replied=bool(row['boss_followup'].get('replied_at')))
            for row in cursor.fetchall() if boss_followup.valid_target(row['boss_target'])]


def _dispatch(scope):
    tenant, user, job = scope
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant)
        schedule = _settings(cursor, *scope)
        if not schedule or not schedule['enabled']:
            return
        device = _device(cursor, tenant, user)
        if not device or device['id'] != schedule['device_id']:
            return
        cursor.execute("""SELECT 1 FROM local_tool_invocations WHERE tenant_id=%s AND device_id=%s
            AND state IN ('queued','claimed','running','cancel_requested') LIMIT 1""", (tenant, device['id']))
        if cursor.fetchone():
            return
        items = _eligible(cursor, schedule)
        if not items or not (digest := _digest(device)):
            return
        repository.create_invocation_in_tx(cursor, tenant, user, str(device['id']), TOOL,
            dict(items=items, channel=schedule['channel']), provider_key=PROVIDER, business_kind=KIND,
            business_ref = dict(job_id=str(job), plugin_manifest_digest=digest))
        conn.commit()


def run_tick():
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""SELECT tenant_id,user_id,job_id FROM bs_recruiting_operator_boss_polls
            WHERE enabled AND (scope='window' OR batch_id IS NOT NULL)""")
        scopes = [(r['tenant_id'], r['user_id'], r['job_id']) for r in cursor.fetchall()]
    for scope in scopes:
        try:
            _dispatch(scope)
        except repository.DeviceOperationUnresolved:
            continue
        except Exception as error:
            logger.warning('BOSS 跟进调度未完成，error={}', type(error).__name__)


def channels(args):
    return boss_followup.CHANNELS if args['channel'] == 'both' else (args['channel'],)


def reserve(cursor, row):
    """At claim re-check permission and due rows, before making any request available to Runtime."""
    tenant, user = row['tenant_id'], row['user_id']
    ref = row.get('business_ref') or {}
    if row['business_kind'] != KIND or not ref.get('plugin_manifest_digest'):
        return False
    schedule = _settings(cursor, tenant, user, ref['job_id'])
    device = _device(cursor, tenant, user)
    args = row['arguments_json']
    if (not schedule or not schedule['enabled'] or not device or device['id'] != row['device_id']
            or schedule['device_id'] != device['id'] or _digest(device) != ref['plugin_manifest_digest']
            or args['channel'] != schedule['channel'] or args['items'] != _eligible(cursor, schedule)):
        return False
    updates = {}
    for channel in channels(args):
        updates.update({channel:'unknown', channel+'_invocation':str(row['id'])})
    cursor.execute("""UPDATE bs_recruiting_operator_resumes
        SET boss_followup=boss_followup||%s||jsonb_build_object('checked_at',LOCALTIMESTAMP)
        WHERE tenant_id=%s AND user_id=%s AND id=ANY(%s)""",
        (Json(updates), tenant, user, [item['resume_id'] for item in args['items']]))
    return True


def record(cursor, row):
    result = row.get('result_json') or {}
    data = result.get('data')
    if has_receipt_effect_conflict(dict(effect=row['effect'], data=data)):
        return
    items = data.get('items') if isinstance(data, dict) else None
    for target in row['arguments_json']['items']:
        rid = target['resume_id']
        matches = [item for item in items if isinstance(item, dict) and item.get('resume_id') == rid] if isinstance(items, list) else []
        item = matches[0] if len(matches) == 1 else {}
        for channel in channels(row['arguments_json']):
            status = item.get(channel)
            if status == 'requested' and (item.get('replied') is not True or row['effect'] not in ('applied', 'partial')):
                status = 'unknown'
            if status not in ('requested', 'disabled', 'not_sent'):
                status = 'not_sent' if not matches and row['effect'] == 'none' and not result.get('success') else 'unknown'
            update = {channel:status}
            if item.get('existing') in boss_followup.CHANNELS:
                update['existing'] = item['existing']
            cursor.execute("""UPDATE bs_recruiting_operator_resumes SET boss_followup=
                boss_followup||%s||CASE WHEN %s AND NOT (boss_followup ? 'replied_at')
                THEN jsonb_build_object('replied_at',LOCALTIMESTAMP) ELSE '{}'::jsonb END
                WHERE tenant_id=%s AND user_id=%s AND id=%s AND boss_followup->>%s=%s""",
                (Json(update), item.get('replied') is True, row['tenant_id'], row['user_id'],
                 rid, channel+'_invocation', str(row['id'])))
