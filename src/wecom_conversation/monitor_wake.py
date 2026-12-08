"""Best-effort wake-up of the scheduled reader after an inbound device receipt."""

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


async def publish_inbound_receipt(row, data, arguments):
    """Hint only for an actionable page from the target's still-current parallel read."""
    if not settings.redis.enabled:
        return
    try:
        from .proxy_monitor import _page_messages

        ref = row.get('business_ref') or {}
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

    def __init__(self, wake):
        self._wake = wake
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._listen, name='wecom-monitor-wake', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)

    def _listen(self):
        channel = _channel()
        while not self._stop.is_set():
            try:
                pubsub = redis_client.subscribe(channel)
                if pubsub is None and redis_client.is_available() and not self._stop.is_set():
                    pubsub = redis_client.subscribe(channel)
                if pubsub is not None:
                    with pubsub:
                        if self._stop.is_set():
                            return
                        pubsub.subscribe(channel)
                        while not self._stop.is_set():
                            message = pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
                            if not self._stop.is_set() and message and message.get('type') == 'message':
                                self._receive(message.get('data'))
            except Exception as error:
                if not self._stop.is_set():
                    logger.warning('企微监控唤醒订阅中断，继续定期读取 error={}', type(error).__name__)
            self._stop.wait(5)

    def _receive(self, data):
        try:
            group = json.loads(data)
        except (TypeError, ValueError):
            return
        if (isinstance(group, list) and len(group) == 3 and all(isinstance(part, str) and part for part in group)
                and not self._stop.is_set()):
            self._wake(tuple(group))


def start_monitor_wake_listener(wake):
    if not settings.redis.enabled:
        return None
    try:
        return _MonitorWakeListener(wake)
    except Exception as error:
        logger.warning('企微监控唤醒订阅未启动，继续定期读取 error={}', type(error).__name__)
        return None
