"""BOSS follow-ups are bound to confirmed greetings, never a name alone."""
import uuid

import pytest

from .test_local_tools_api import users, tenants

pytestmark = pytest.mark.integration


def test_confirmed_greeting_and_independent_requests(users):
    from src.local_tools import repository, boss_followup
    from src.services import recruiting_resume_service as resumes
    from src.db.database import get_db_connection

    tenant, user = users[0]['tenant_id'], users[0]['user_id']
    device = str(repository.create_device(tenant, user, uuid.uuid4().hex)['id'])
    target = dict(name='测试', job='离线职位', account='a'*64, avatar='b'*64)
    with get_db_connection() as conn:
        resumes.init_recruiting_operator_tables(conn)
        conn.commit()

    def insert(avatar, card='d'*64):
        return resumes.create_resume_record(tenant, user, source='boss', candidate_name='测试',
            job_name='离线职位', boss_target=dict(target, avatar=avatar, card=card))['id']

    rid = insert(target['avatar'])
    other = insert('c'*64)

    def create(tool, args):
        return repository.create_invocation(tenant, user, device, tool, args, 'offline')

    def receipt(identifier, data, effect='none', success=True):
        claim = repository.claim_next(device, tenant, 'test', 60)
        assert str(claim['id']) == identifier
        return repository.write_result(identifier, tenant, 'test', success, data=data, effect=effect)

    def status():
        record = resumes.get_resume(tenant, rid)
        assert record['status'] == 'new' and 'boss_target' not in record
        return record['boss_followup']

    greet = dict(greeted=1, greeted_names=['测试'], confirmed_items=[dict(name='测试', greeted=True, boss_target=dict(target, card='d'*64))])
    receipt(create('boss_greet', dict(names=['测试'])), greet)
    assert not status()
    receipt(create('boss_greet', dict(names=['测试'])), greet, 'applied')
    assert status()['greeted_at'] and not resumes.get_resume(tenant, other)['boss_followup']
    assert not boss_followup.list_followups(tenant, 'other', 0)['followups']
    assert not boss_followup.list_followups('other', user, 0)['followups']
    assert boss_followup.list_followups(tenant, user, 0)['followups'][0]['resume_id'] == rid
    bound = dict(followup=dict(target, resume_id=rid))
    with pytest.raises(repository.DeviceOperationUnresolved):
        create('boss_read_chat', dict(followup=dict(target, resume_id=other)))
    receipt(create('boss_read_chat', bound), dict(replied=True))
    assert status()['replied_at']
    phone = dict(bound, to='测试', exchange='phone')
    wechat = dict(phone, exchange='wechat')
    for args in [dict(phone, message='正文'), dict(phone, to='同名'), dict(phone, exchange='other')]:
        with pytest.raises(repository.DeviceOperationUnresolved):
            create('boss_send_to', args)
    cancelled = create('boss_send_to', phone)
    assert repository.request_cancel(cancelled, tenant)
    first = create('boss_send_to', phone)
    with pytest.raises(repository.DeviceOperationUnresolved):
        create('boss_send_to', phone)
    skipped = receipt(first, dict(replied=True, status='disabled'))
    assert not skipped['credit_cost']
    assert status()['phone'] == 'disabled'
    receipt(create('boss_send_to', phone), dict(replied=True, status='requested'), 'applied')
    receipt(create('boss_send_to', wechat), None, 'unknown', False)
    assert status()['phone'] == 'requested' and status()['wechat'] == 'unknown'
    for args in (phone, wechat):
        with pytest.raises(repository.DeviceOperationUnresolved):
            create('boss_send_to', args)

    # A later stopped list greeting must still preserve earlier confirmed work.
    confirmed = dict(greet['confirmed_items'][0],boss_target=dict(target,avatar='c'*64,card='d'*64))
    receipt(create('boss_greet', dict(names=['测试','另一人'])),
            dict(confirmed_items=[confirmed]),'partial',False)
    assert resumes.get_resume(tenant,other)['boss_followup']['greeted_at']
    # Shared default avatars cannot distinguish two different recommendation cards.
    insert(target['avatar'], card='e'*64)
    assert boss_followup.resolve(tenant, user, rid) is None
    with pytest.raises(repository.DeviceOperationUnresolved):
        create('boss_read_chat', bound)
