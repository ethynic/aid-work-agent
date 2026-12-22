"""Fresh recipient/resource read guards; never retain an end-user bearer."""
from src.notifications.contracts import NotificationError, Subject


def assert_subject_in_tx(cursor, subject):
    cursor.execute('SELECT user_id,tenant_id,role,status FROM users WHERE user_id=%s', (subject.user_id,))
    user = cursor.fetchone()
    if not user or user['status'] != 'active':
        raise NotificationError('NOTIFICATION_UNAUTHORIZED', 401)
    platform = user['role'] == 'platform_admin'
    if (not platform and user['tenant_id'] != subject.tenant_id) or (subject.tenant_id is None and not platform):
        raise NotificationError('NOTIFICATION_FORBIDDEN', 403)
    if subject.tenant_id is not None:
        cursor.execute('''SELECT 1 FROM tenants WHERE tenant_id=%s AND status='active'
            AND (expire_at IS NULL OR expire_at>CURRENT_TIMESTAMP)''', (subject.tenant_id,))
        if not cursor.fetchone():
            raise NotificationError('NOTIFICATION_TENANT_UNAVAILABLE', 403)
    return user


def resource_in_tx(cursor, message, *, require_current_wait=False):
    subject = Subject(message['recipient_user_id'], message['tenant_id'])
    if subject.scope_key != message['scope_key']:
        raise NotificationError('NOTIFICATION_FORBIDDEN', 403)
    assert_subject_in_tx(cursor, subject)
    ref = message['resource_ref']
    if ref['type'] == 'notification_test':
        return None
    if ref['type'] in ('tenant_credit', 'tenant_profile', 'abuse_event'):
        # 租户级事件：resource 即租户本身，可见性由接收人管理员身份与租户隔离校验保证。
        return {'type': ref['type'], 'id': ref['id'], 'tenant_id': subject.tenant_id}
    if ref['type'] == 'lead_capture_lead':
        # 留资通知（规则引擎，设计 §5.1）：仅线索归属员工可见
        cursor.execute('''SELECT lead_id,tenant_id,contact_method,contact_name,demand_summary,
            kf_account_name,assigned_to,assignee_name,created_at FROM bs_lead_capture_leads
            WHERE lead_id=%s AND tenant_id=%s AND assigned_to=%s''',
            (ref['id'], subject.tenant_id, subject.user_id))
        row = cursor.fetchone()
        if not row:
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
        return {**dict(row), 'type': ref['type']}
    if ref['type'] == 'weixin_summary_batch':
        cursor.execute('''SELECT id FROM bs_weixin_agent_batches
                          WHERE id=%s AND tenant_id=%s AND user_id=%s''',
                       (ref['id'], subject.tenant_id, subject.user_id))
        if not cursor.fetchone():
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
        return {'type': ref['type'], 'batch_id': ref['id'], 'tenant_id': subject.tenant_id}
    if ref['type'] == 'wecom_account_alert':
        # 企微账号掉线推送（设计 §9.3，P77）：资源 id 为「device_id:wecom_account_id」
        # （第一个冒号拆分，device_id 本身不含冒号）；归属按配置行核对——行属于
        # 接收人所在租户且接收人即配置人，设备与账号一致。
        identifier = str(ref.get('id') or '')
        device_id, _, account_id = identifier.partition(':')
        if not device_id or not account_id:
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
        cursor.execute('''SELECT tenant_id,user_id FROM bs_wecom_account_alerts
            WHERE tenant_id=%s AND device_id=%s AND wecom_account_id=%s''',
            (subject.tenant_id, device_id, account_id))
        row = cursor.fetchone()
        if not row or row['user_id'] != subject.user_id:
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
        return {'type': ref['type'], 'id': identifier,
                'device_id': device_id, 'wecom_account_id': account_id,
                'tenant_id': subject.tenant_id}
    if ref['type'] == 'scheduled_task':
        # 定时任务暂停通知（Phase 3，设计 §8.2）：任务行存在且归属接收人即可
        # 解析（通知到达时任务必然 paused，用户恢复后点击历史通知不应 404，
        # 故不限定任务状态）。
        cursor.execute('''SELECT task_id,session_id,name,status FROM scheduled_tasks
            WHERE task_id=%s AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s''',
            (ref['id'], subject.user_id, subject.tenant_id))
        row = cursor.fetchone()
        if not row:
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
        return {**dict(row), 'type': ref['type'], 'tenant_id': subject.tenant_id}
    if ref['type'] == 'runner_waiting':
        # 历史聊天追问仍指向原会话，只有外发投递与定时任务等待需要当前等待态。
        historical_question = not require_current_wait and message.get('event_type') == 'task.waiting_input'
        status_clause = "(r.status = 'waiting' OR r.source = 'chat')" if historical_question else "r.status = 'waiting'"
        actor_clause = "(r.actor_kind='user' AND r.actor_id=%(user)s AND r.source='chat' " \
                       "OR (r.source='scheduled' AND r.user_id=%(user)s))"
    elif ref['type'] == 'runner_result':
        status_clause = "r.status IN ('completed','failed')"
        actor_clause = "(r.actor_kind='user' AND r.actor_id=%(user)s AND r.source='chat' " \
                       "OR (r.source='scheduled' AND r.user_id=%(user)s))"
    else:
        raise NotificationError('NOTIFICATION_RESOURCE_UNSUPPORTED', 403)
    params = {'user': subject.user_id, 'runner': ref['id'], 'scope': subject.scope_key,
              'tenant': subject.tenant_id}
    # scheduled_task_id（Phase 5 二轮评审第 8 项）：scheduled 来源的 runner 资源
    # 透出所属任务行 id（scheduled_tasks.session_id UNIQUE，子查询至多一行），
    # 通知入口据此直接路由任务视图，不再经任务列表匹配。任务已删除时为 NULL。
    check_wait = (require_current_wait and ref['type'] == 'runner_waiting'
                  and message.get('event_type') == 'task.waiting_input')
    wait_snapshot = 'r.public_snapshot,' if check_wait else ''
    # A reply already accepted by the API can be queued while the runner still
    # reports waiting. Its notification is no longer actionable.
    wait_unanswered = 'AND r.resume_control_id IS NULL' if check_wait else ''
    cursor.execute(f'''SELECT r.runner_id,r.session_id,r.profile_id,s.subagent_id,s.instance_id,s.title,{wait_snapshot}
        (SELECT t.task_id FROM scheduled_tasks t WHERE t.session_id=r.session_id) AS scheduled_task_id
        FROM agent_runners r JOIN chat_sessions s ON s.session_id=r.session_id
        WHERE r.runner_id=%(runner)s AND r.scope_key=%(scope)s
        AND r.tenant_id IS NOT DISTINCT FROM %(tenant)s
        AND r.user_id=%(user)s AND r.session_kind='web' AND {status_clause}
        AND {actor_clause} {wait_unanswered}
        AND s.user_id=%(user)s AND s.tenant_id IS NOT DISTINCT FROM %(tenant)s''',
        params)
    resource = cursor.fetchone()
    if not resource:
        raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
    resource = dict(resource)
    if check_wait:
        from .producer import _clarification_leaf

        leaf = _clarification_leaf((resource.pop('public_snapshot') or {}).get('waiting'))
        wait_id = (leaf['form'].get('wait_id') or leaf.get('wait_id')) if leaf else None
        if not wait_id or message['event_key'] != f'waiting:{resource["runner_id"]}:{wait_id}':
            raise NotificationError('NOTIFICATION_RESOURCE_UNAVAILABLE', 404)
    return {**resource, 'tenant_id':subject.tenant_id}
