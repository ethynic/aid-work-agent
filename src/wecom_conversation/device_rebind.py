"""配置换绑到当前设备（设计 §9.7）。

重新配对会生成新的设备编号，而会话登记、日报计划、自动聊天任务、定时发送计划都把
设备编号写死。本模块由属主显式发起一次换绑：只改配置的设备归属，执行事实（旧批次、
旧执行记录、聊天记录）不迁移、不重放；自动聊天任务换绑后保持停止，由属主手动启动。
"""

from __future__ import annotations

from datetime import datetime, timezone

from src.db.database import get_db_connection
from src.local_tools.device_policy import ONLINE_THRESHOLD_SECONDS
from src.local_tools.repository import list_devices, lock_selected_device
from src.scheduler.special_plans import first_line_sql

from . import account_alerts, plans, proxy_tasks, scheduled_sends
from .service import ConversationServiceError


def _device_state(device):
    last_seen = device.get('last_seen_at')
    online = False
    if device.get('status') == 'active' and last_seen:
        # last_seen_at 列兼容 naive 本地时间与 TIMESTAMPTZ（device_policy.py 同款处理）；
        # 在线口径与 local_tools/api.py 一致：距现在 ≤30 秒
        now = datetime.now(timezone.utc)
        if last_seen.tzinfo is None:
            now = now.astimezone().replace(tzinfo=None)
        online = (now - last_seen).total_seconds() <= ONLINE_THRESHOLD_SECONDS
    return {'device_id': str(device['id']), 'name': device.get('name'), 'status': device.get('status'), 'online': online}


def summarize(tenant_id, user_id):
    """按旧设备汇总仍绑定在非当前选定设备上的四类配置（只读）。"""
    devices = list_devices(tenant_id, user_id)
    current = next((row for row in devices if row.get('status') == 'active' and row.get('selected')), None)
    current_id = str(current['id']) if current else None
    by_id = {str(row['id']): row for row in devices}
    groups = {}

    def group(device_id):
        if str(device_id) not in groups:
            groups[str(device_id)] = {**_device_state(by_id.get(str(device_id), {'id': device_id})),
                                      'conversation_count': 0, 'daily_plan': False,
                                      'proxy_tasks': [], 'scheduled_plans': []}
        return groups[str(device_id)]

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT device_id, count(*) AS n FROM bs_wecom_conversations
                           WHERE tenant_id=%s AND user_id=%s AND device_id IS NOT NULL
                             AND (%s::uuid IS NULL OR device_id<>%s::uuid)
                           GROUP BY device_id''', (tenant_id, user_id, current_id, current_id))
        for row in cursor.fetchall():
            group(row['device_id'])['conversation_count'] = row['n']
        cursor.execute(f'''SELECT task_prompt FROM scheduled_tasks WHERE tenant_id=%s AND user_id=%s
                            AND {first_line_sql()} LIKE %s ORDER BY created_at LIMIT 2''',
                       (tenant_id, user_id, plans.DAILY_MARKER + '%'))
        for row in cursor.fetchall():
            config = plans.parse_plan_prompt(row['task_prompt']) or {}
            if config.get('device') and config['device'] != current_id:
                group(config['device'])['daily_plan'] = True
        cursor.execute('''SELECT id, title, status, device_id FROM bs_wecom_proxy_tasks
                           WHERE tenant_id=%s AND user_id=%s AND status<>'deleted'
                             AND (%s::uuid IS NULL OR device_id<>%s::uuid) ORDER BY id''',
                       (tenant_id, user_id, current_id, current_id))
        for row in cursor.fetchall():
            group(row['device_id'])['proxy_tasks'].append({'id': row['id'], 'title': row['title'], 'status': row['status']})
        cursor.execute(f'''SELECT task_id, name, status, task_prompt FROM scheduled_tasks WHERE tenant_id=%s AND user_id=%s
                            AND status<>'deleted' AND {first_line_sql()} LIKE %s ORDER BY created_at''',
                       (tenant_id, user_id, scheduled_sends.MARKER + '%'))
        for row in cursor.fetchall():
            definition = scheduled_sends._read_definition(dict(row))
            if definition['device_id'] != current_id:
                group(definition['device_id'])['scheduled_plans'].append(
                    {'task_id': row['task_id'], 'name': row['name'], 'status': row['status']})
    return {'current_device': _device_state(current) if current else None,
            'bindings': sorted(groups.values(), key=lambda item: item['device_id'])}


def _selected_task_ids(cursor, tenant_id, user_id, old, task_ids):
    """该用户在旧设备上的未删除任务；task_ids 为 None 表示全部，空清单表示一个都不选。"""
    cursor.execute('''SELECT id, title, status, wecom_account_id FROM bs_wecom_proxy_tasks
                       WHERE tenant_id=%s AND user_id=%s AND device_id=%s AND status<>'deleted' ORDER BY id''',
                   (tenant_id, user_id, old))
    rows = [dict(row) for row in cursor.fetchall()]
    return [row for row in rows if task_ids is None or row['id'] in task_ids]


def _source_state(cursor, tenant_id, user_id, old, account):
    """旧设备上该用户的四类配置现状（预检与主事务复用同一 SQL）。"""
    cursor.execute('''SELECT count(*) FILTER (WHERE source_account_id=%s)::int AS mine, count(*)::int AS all
                       FROM bs_wecom_conversations WHERE tenant_id=%s AND user_id=%s AND device_id=%s''',
                   (account, tenant_id, user_id, old))
    counts = cursor.fetchone()
    tasks = _selected_task_ids(cursor, tenant_id, user_id, old, None)
    plans_on_device = [dict(row) for row in _plans_on_device(cursor, tenant_id, user_id, old, 'daily')]
    sends_on_device = [dict(row) for row in _plans_on_device(cursor, tenant_id, user_id, old, 'send')]
    return counts, tasks, plans_on_device, sends_on_device


def _account_bound(counts, tasks, plans_on_device, sends_on_device, account):
    """目录读取到的账号在旧设备上是否有任何配置。"""
    return (counts['mine']
            or any(row['wecom_account_id'] == account for row in tasks)
            or any((plans.parse_plan_prompt(row['task_prompt']) or {}).get('account') == account
                   for row in plans_on_device)
            or any(scheduled_sends._read_definition(row)['account'] == account for row in sends_on_device))


def _precheck(tenant_id, user_id, old, account):
    """主事务前的只读预检：没有可换绑配置或账号不符时先拒绝，不触发任何停止流程；
    主事务内加锁后仍有权威复核。"""
    with get_db_connection() as conn:
        counts, tasks, plans_on_device, sends_on_device = _source_state(
            conn.cursor(), tenant_id, user_id, old, account)
        if not (counts['all'] or tasks or plans_on_device or sends_on_device):
            raise ConversationServiceError('REBIND_SOURCE_NOT_FOUND', '旧设备上没有可换绑的配置', 404)
        if not _account_bound(counts, tasks, plans_on_device, sends_on_device, account):
            raise ConversationServiceError('IDENTITY_UNCONFIRMED',
                                           '当前设备登录的企微账号在旧设备上没有配置，请先登录原企微账号', 409)


def _stop_running_tasks(tenant_id, user_id, old, account, task_ids):
    """运行中的任务先走现有停止流程；仍未收敛（有执行中批次等）的跳过并说明原因。

    只处理换绑账号自己的运行中任务，其他账号的任务原样保留（主事务里以
    account_mismatch 列入 skipped），避免「被停了却没搬走」。"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        running = [row for row in _selected_task_ids(cursor, tenant_id, user_id, old, task_ids)
                   if row['status'] == proxy_tasks.TASK_RUNNING and row['wecom_account_id'] == account]
    skipped = []
    for row in running:
        try:
            task = proxy_tasks.request_stop(tenant_id, user_id, row['id'])
        except ConversationServiceError as error:
            if error.code == 'PROXY_STATE_CONFLICT':
                continue  # 已在停止请求前收敛
            raise
        if not task.get('stop_settled'):
            skipped.append({'id': row['id'], 'title': row['title'], 'reason': 'stop_pending'})
    return skipped


def rebind(tenant_id, user_id, *, from_device_id, device_id, account,
           task_ids=None, scheduled_task_ids=None, include_daily_plan=True):
    """单事务换绑：只改同账号在该旧设备上的四类配置，返回已换绑与跳过项。"""
    old, new = str(from_device_id), str(device_id)
    _precheck(tenant_id, user_id, old, account)
    skipped = _stop_running_tasks(tenant_id, user_id, old, account, task_ids)
    moved_tasks, moved_plans = [], []
    with get_db_connection() as conn:
        cursor = conn.cursor()
        # 先锁任务行与计划行（按 id 排序），再取设备账号组锁：与启动（任务行→账号组）、
        # 调度认领（计划行→账号组）的加锁顺序一致，避免互相等待
        cursor.execute('''SELECT id FROM bs_wecom_proxy_tasks WHERE tenant_id=%s AND user_id=%s AND device_id=%s
                           AND status<>'deleted' ORDER BY id FOR UPDATE''', (tenant_id, user_id, old))
        cursor.execute(f'''SELECT task_id FROM scheduled_tasks WHERE tenant_id=%s AND user_id=%s AND status<>'deleted'
                            AND ({first_line_sql()} LIKE %s OR {first_line_sql()} LIKE %s) ORDER BY task_id FOR UPDATE''',
                       (tenant_id, user_id, plans.DAILY_MARKER + '%', scheduled_sends.MARKER + '%'))
        # 旧/新设备账号组按排序加锁，避免与启动、监控、定时发送的准入检查互相死锁
        for group_device in sorted({old, new}):
            proxy_tasks.lock_device_group_in_tx(
                cursor, {'tenant_id': tenant_id, 'device_id': group_device, 'wecom_account_id': account})
        if not lock_selected_device(cursor, tenant_id, user_id, new):
            raise ConversationServiceError('DEVICE_MISMATCH', '当前选定设备已改变，请刷新后重试', 409)

        counts, tasks, plans_on_device, sends_on_device = _source_state(cursor, tenant_id, user_id, old, account)
        if not (counts['all'] or tasks or plans_on_device or sends_on_device):
            raise ConversationServiceError('REBIND_SOURCE_NOT_FOUND', '旧设备上没有可换绑的配置', 404)
        if not _account_bound(counts, tasks, plans_on_device, sends_on_device, account):
            raise ConversationServiceError('IDENTITY_UNCONFIRMED',
                                           '当前设备登录的企微账号在旧设备上没有配置，请先登录原企微账号', 409)

        # 会话登记：同账号在该旧设备上的全部会话改到新设备
        cursor.execute('''UPDATE bs_wecom_conversations SET device_id=%s, updated_at=now()
                           WHERE tenant_id=%s AND user_id=%s AND source_account_id=%s AND device_id=%s''',
                       (new, tenant_id, user_id, account, old))
        conversations = cursor.rowcount
        daily_plan = include_daily_plan and plans.rebind_device_in_tx(cursor, tenant_id, user_id, old, account, new)
        moved_plans = scheduled_sends.rebind_device_in_tx(cursor, tenant_id, user_id, old, account, new,
                                                          task_ids=scheduled_task_ids)

        for row in tasks:
            if task_ids is not None and row['id'] not in task_ids:
                continue
            if row['wecom_account_id'] != account:
                skipped.append({'id': row['id'], 'title': row['title'], 'reason': 'account_mismatch'})
                continue
            if any(item['id'] == row['id'] and item['reason'] == 'stop_pending' for item in skipped):
                continue
            task = proxy_tasks._task_for_update(cursor, tenant_id, user_id, row['id'])
            cursor.execute('''SELECT 1 FROM bs_wecom_proxy_batches WHERE tenant_id=%s AND task_id=%s
                               AND status='running' LIMIT 1''', (tenant_id, task['id']))
            if task['status'] != proxy_tasks.TASK_STOPPED or cursor.fetchone():
                skipped.append({'id': task['id'], 'title': task['title'], 'reason': 'batch_running'})
                continue
            # 摘除旧监控读并取消无人认领的排队读；未决批次（含准备模式 reconcile_hold）按现有结果结案
            proxy_tasks.reset_monitor_read_in_tx(cursor, tenant_id, task['id'])
            proxy_tasks.end_batches_for_rebind_in_tx(cursor, tenant_id, task['id'])
            # 目标回到未建基线态：启动时由 complete_start 在新设备按最新消息重建水位，换绑期间的消息不补答
            cursor.execute('''UPDATE bs_wecom_proxy_task_sessions
                               SET status='active', halted_reason=NULL, halted_at=NULL, wb1_cursor=NULL,
                                   source_generation=NULL, latest_seen_msg_id=NULL, processed_position=NULL,
                                   pending_inbound='[]'::jsonb, monitor_scan=NULL, monitor_invocation_id=NULL,
                                   baseline_origin=NULL, updated_at=CURRENT_TIMESTAMP
                             WHERE tenant_id=%s AND task_id=%s AND status IN ('active','halted')''',
                           (tenant_id, task['id']))
            cursor.execute('''UPDATE bs_wecom_proxy_tasks SET device_id=%s, revision=revision+1,
                                   updated_at=CURRENT_TIMESTAMP WHERE id=%s''', (new, task['id']))
            moved_tasks.append({'id': task['id'], 'title': task['title']})
        if moved_tasks:
            account_alerts.rebind_in_tx(cursor, tenant_id, user_id, old, account, new)
        conn.commit()
    return {'from_device_id': old, 'device_id': new, 'account': account, 'conversations': conversations,
            'daily_plan': bool(daily_plan), 'proxy_tasks': moved_tasks, 'scheduled_plans': moved_plans,
            'skipped_tasks': skipped}


def _plans_on_device(cursor, tenant_id, user_id, device_id, kind):
    marker = plans.DAILY_MARKER if kind == 'daily' else scheduled_sends.MARKER
    cursor.execute(f'''SELECT task_id, task_prompt FROM scheduled_tasks WHERE tenant_id=%s AND user_id=%s
                        AND status<>'deleted' AND {first_line_sql()} LIKE %s''',
                   (tenant_id, user_id, marker + '%'))
    return [dict(row) for row in cursor.fetchall() if _prompt_device(row['task_prompt'], kind) == device_id]


def _prompt_device(text, kind):
    if kind == 'daily':
        return str((plans.parse_plan_prompt(text) or {}).get('device') or '')
    return str(scheduled_sends._read_definition({'task_prompt': text})['device_id'])
