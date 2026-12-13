"""Best-effort wake-up hints for the registered WeCom device group jobs."""

import asyncio
import json
import threading

from loguru import logger

from src.config.settings import settings
from src.core.redis_client import redis_client

from .proxy_tasks import MONITOR_TARGET_CONDITION


def _channel():
    # Pub/Sub itself is shared across Redis logical databases.
    return redis_client.make_key('wecom_proxy_monitor_wake', str(settings.redis.db))


def _dispatch_channel():
    return redis_client.make_key('wecom_proxy_dispatch_wake', str(settings.redis.db))


def _batch_channel():
    return redis_client.make_key('wecom_proxy_batch_read_wake', str(settings.redis.db))


def publish_runner_terminal(runner, connection_factory):
    """Resolve the original batch even if its submit response has yet to be written back."""
    from .proxy_dispatcher import PROXY_SERVICE_ID

    if not settings.redis.enabled or runner.get('service_id') != PROXY_SERVICE_ID:
        return
    batch_id, sep, _ = runner['client_request_id'].partition(':')
    if not sep or not batch_id.isdecimal():
        return
    with connection_factory() as conn:
        cursor = conn.cursor()
        cursor.execute("""SELECT t.device_id, t.wecom_account_id
            FROM bs_wecom_proxy_batches b JOIN bs_wecom_proxy_tasks t
              ON t.tenant_id=b.tenant_id AND t.id=b.task_id AND t.user_id=b.user_id
            WHERE b.id=%s AND b.tenant_id=%s AND b.user_id=%s AND b.web_session_id=%s
              AND b.status='running' AND (b.runner_id IS NULL OR b.runner_id=%s)
              AND b.id::text || ':' || b.retry_count::text = %s""",
            (int(batch_id), runner['tenant_id'], runner['user_id'], runner['session_id'],
             runner['runner_id'], runner['client_request_id']))
        group = cursor.fetchone()
    if group:
        redis_client.publish(_dispatch_channel(), json.dumps(
            (runner['tenant_id'], str(group['device_id']), group['wecom_account_id'])))


def publish_prepared_receipt(invocation):
    """Prompt durable settlement of an original or its scoped status read."""
    from src.db.database import get_db_connection
    from .operations import RECONCILIATION_KIND
    from .proxy_prepared import SEND_KIND

    if not settings.redis.enabled or invocation.get('business_kind') not in {SEND_KIND, RECONCILIATION_KIND}:
        return
    reference = invocation.get('business_ref') or {}
    original_id = reference.get('send_invocation_id') if invocation['business_kind'] == RECONCILIATION_KIND else invocation['id']
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT t.wecom_account_id FROM local_tool_invocations i
            JOIN bs_wecom_proxy_batches b ON b.id::text=i.business_ref->>'batch_id'
                AND b.tenant_id=i.tenant_id AND b.user_id=i.user_id
            JOIN bs_wecom_proxy_tasks t ON t.id=b.task_id AND t.tenant_id=b.tenant_id AND t.user_id=b.user_id
            WHERE i.id=%s AND i.tenant_id=%s AND i.user_id=%s AND i.device_id=%s AND i.business_kind=%s
              AND b.status IN ('running','reconcile_hold')''',
            (original_id, invocation['tenant_id'], invocation['user_id'], invocation['device_id'], SEND_KIND))
        task = cursor.fetchone()
    if task:
        redis_client.publish(_dispatch_channel(), json.dumps(
            (invocation['tenant_id'], str(invocation['device_id']), task['wecom_account_id'])))


def _publish_current_group(row, target_id, locator, data, latest_peer):
    from src.db.database import get_db_connection

    from .proxy_monitor import _read_page_error

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""SELECT t.wecom_account_id, s.source_generation, s.processed_position
            FROM bs_wecom_proxy_task_sessions s JOIN bs_wecom_proxy_tasks t
              ON t.id=s.task_id AND t.tenant_id=s.tenant_id AND t.user_id=s.user_id
            WHERE s.id=%s AND s.monitor_invocation_id=%s AND s.session=%s
              AND t.tenant_id=%s AND t.user_id=%s AND t.device_id=%s
              AND t.status='running' AND NOT t.stop_requested AND {MONITOR_TARGET_CONDITION}
              AND s.monitor_scan->>'purpose'='inbound'""",
            (target_id, row['id'], locator, row['tenant_id'], row['user_id'], row['device_id']))
        target = cursor.fetchone()
    if target is None:
        return
    account = target['wecom_account_id']
    floor = target['processed_position']
    generation = target['source_generation']
    if (_read_page_error(data, account) or (generation and data['source_generation'] != generation)
            or (floor is not None and latest_peer <= floor)):
        return
    redis_client.publish(_channel(), json.dumps((row['tenant_id'], str(row['device_id']), account)))


def _publish_batch_group(row, data):
    from src.db.database import get_db_connection

    account = data.get('self_user_id')
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''SELECT 1 FROM bs_wecom_proxy_task_sessions s JOIN bs_wecom_proxy_tasks t
                  ON t.tenant_id=s.tenant_id AND t.id=s.task_id AND t.user_id=s.user_id
                 WHERE s.monitor_invocation_id=%s AND s.monitor_scan?'batch_index'
                   AND t.tenant_id=%s AND t.user_id=%s AND t.device_id=%s AND t.wecom_account_id=%s
                   AND t.status='running' AND NOT t.stop_requested AND {MONITOR_TARGET_CONDITION} LIMIT 1''',
                       (row['id'], row['tenant_id'], row['user_id'], row['device_id'], account))
        present = cursor.fetchone()
    if present:
        # An empty completion also releases one of the shared transport slots.
        redis_client.publish(_batch_channel(), json.dumps((row['tenant_id'], str(row['device_id']), account)))


async def publish_inbound_receipt(row, data, arguments):
    """Hint only for an actionable page from the target's still-current parallel read."""
    if not settings.redis.enabled:
        return
    try:
        from .proxy_monitor import _page_messages
        from .proxy_batch_read import result_entries

        ref = row.get('business_ref') or {}
        if ref.get('parallel') is True and ref.get('monitor_purpose') == 'inbound' and 'batch_targets' in ref:
            if result_entries(arguments, data) is not None:
                await asyncio.to_thread(_publish_batch_group, row, data)
            return
        target_id = ref.get('target_id')
        sessions = arguments.get('sessions')
        if (ref.get('parallel') is not True or ref.get('monitor_purpose') != 'inbound'
                or type(target_id) is not int or not isinstance(sessions, list) or len(sessions) != 1):
            return
        locator, = sessions
        if not isinstance(locator, str) or not locator.startswith('ws1.'):
            return
        latest_peer = max((message['msg_id'] for message in _page_messages(data, locator)
                           if type(message.get('msg_id')) is int and message.get('side') == 'peer'
                           and message.get('system') is not True), default=None)
        if latest_peer is not None:
            await asyncio.to_thread(_publish_current_group, row, target_id, locator, data, latest_peer)
    except Exception as error:
        logger.warning('企微监控回执唤醒失败，继续定期读取 error={}', type(error).__name__)


class _MonitorWakeListener:
    """Own the Redis subscription in one stoppable background thread."""

    def __init__(self, wake, dispatch_wake, batch_wake):
        self._wake = wake
        self._dispatch_wake = dispatch_wake
        self._batch_wake = batch_wake
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._listen, name='wecom-monitor-wake', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)

    def _listen(self):
        channel = _channel()
        callbacks = {channel: '_wake'}
        if self._dispatch_wake is not None:
            callbacks[_dispatch_channel()] = '_dispatch_wake'
        if self._batch_wake is not None:
            callbacks[_batch_channel()] = '_batch_wake'
        while not self._stop.is_set():
            try:
                pubsub = redis_client.subscribe(channel)
                if pubsub is None and redis_client.is_available() and not self._stop.is_set():
                    pubsub = redis_client.subscribe(channel)
                if pubsub is not None:
                    with pubsub:
                        if self._stop.is_set():
                            return
                        for subscribed in callbacks:
                            pubsub.subscribe(subscribed)
                        while not self._stop.is_set():
                            message = pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
                            if not self._stop.is_set() and message and message.get('type') == 'message':
                                wake = getattr(self, callbacks.get(message.get('channel'), '_wake'))
                                self._receive(message.get('data'), wake)
            except Exception as error:
                if not self._stop.is_set():
                    logger.warning('企微监控唤醒订阅中断，继续定期读取 error={}', type(error).__name__)
            self._stop.wait(5)

    def _receive(self, data, wake):
        try:
            group = json.loads(data)
        except (TypeError, ValueError):
            return
        if (isinstance(group, list) and len(group) == 3 and all(isinstance(part, str) and part for part in group)
                and not self._stop.is_set()):
            wake(tuple(group))


def start_monitor_wake_listener(wake, *, dispatch_wake=None, batch_wake=None):
    if not settings.redis.enabled:
        return None
    try:
        return _MonitorWakeListener(wake, dispatch_wake, batch_wake)
    except Exception as error:
        logger.warning('企微监控唤醒订阅未启动，继续定期读取 error={}', type(error).__name__)
        return None
