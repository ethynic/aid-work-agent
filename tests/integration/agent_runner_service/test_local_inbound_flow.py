"""Actual registered inbound tools on the durable domain flow.

The real boss_inbound_read runs end to end: the phase bound on the invocation
carries exactly the CLI arguments re-derived from model inputs, the resume is
stored with the boss_inbound source and its inbound processing record, and the
recognition fee is charged once. The fixture device declares the tool through a
real signed plugin manifest (fixture Ed25519 publisher under the acceptance
trust-root profile); load_device_tools re-verifies the stored signature on every
dispatch. Only fictional desktop data is used.
"""
import base64
import hashlib
import json
import uuid
from decimal import Decimal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import pytest

from .domain_fixtures import fictional_resume_image, recruiting_domain
from .domain_io import ScriptedDesktop
from .provider import Reply, tool_reply
from .test_local_resume_flow import evaluation_reply
from .test_worker import workers, api_pair, prices, accept, terminal, decoded
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, VERIFIED_MANIFESTS
from src.services import recruiting_job_service

pytestmark = pytest.mark.integration

payload_base64 = fictional_resume_image()


def declared_inbound_device(workers, tool_name):
    """声明 boss_inbound_read 的真实验签设备（本地 acceptance 信任根 + 真实 Ed25519 签名）。

    签名覆盖按最小 JCS 规范化的 envelope 字符串；存储的已验签投影在每次派发时
    仍由 load_device_tools 用同一信任根重新验签（信任根经环境注入子进程）。
    """
    provider = 'boss-recruiting'
    provider_id = 'ai.aidwork.' + provider
    key = Ed25519PrivateKey.generate()
    roots_path = workers.root / f'plugin-trust-roots-{uuid.uuid4().hex}.json'
    roots_path.write_text(json.dumps({
        'schemaVersion': 1, 'profile': 'acceptance', 'roots': [{
            'key_id': 'fixture-publisher', 'providers': [provider_id],
            'public_key': key.public_key().public_bytes(
                Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode('ascii'),
        }]}, ensure_ascii=False), encoding='utf-8')
    workers.environment['AGENT_RUNNER_PLUGIN_TRUST_ROOTS'] = str(roots_path)
    tool = {'name': tool_name, 'description': 'Fictional inbound tool declaration',
            'inputSchema': {'type': 'object', 'properties': {}, 'required': [tool_name]}}
    manifest = {'manifest_version': 1, 'provider_id': provider_id, 'provider_version': '1.0.0',
                'protocol': 'mcp', 'transport': 'stdio', 'execution_target': 'local_required',
                'tools': [tool], 'tool_declaration': {'version': 1, 'tools': [{'name': tool_name}]}}
    manifest_jcs = jcs(manifest)
    digest = 'sha256:' + hashlib.sha256(manifest_jcs.encode('utf-8')).hexdigest()
    envelope_jcs = jcs({'envelope_version': 1, 'package_format': 'zip',
                        'signature_algorithm': 'Ed25519', 'publisher_key_id': 'fixture-publisher',
                        'provider_id': provider_id, 'provider_version': '1.0.0',
                        'manifest_digest': digest})
    signature = 'base64:' + base64.b64encode(key.sign(envelope_jcs.encode('utf-8'))).decode('ascii')
    return {'provider_id': provider_id,
            'capabilities': ['tool_declarations_v1'],
            'declared_tools': {provider: [tool_name]},
            MANIFEST_DIGESTS: {provider: digest},
            VERIFIED_MANIFESTS: {provider: {'envelope': envelope_jcs,
                                            'manifest': manifest_jcs, 'signature': signature}}}


def jcs(value):
    """测试夹具用的最小 RFC 8785（JCS）规范化：仅支持夹具用到的 ASCII JSON 值。"""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if value is None:
        return 'null'
    if isinstance(value, dict):
        # RFC 8785 按键的 UTF-16 码元排序（夹具键均为 ASCII，与码点排序一致）
        return '{' + ','.join(
            jcs(name) + ':' + jcs(item)
            for name, item in sorted(value.items(), key=lambda pair: pair[0].encode('utf-16-be'))) + '}'
    if isinstance(value, list):
        return '[' + ','.join(jcs(item) for item in value) + ']'
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        return str(value)
    raise ValueError(f'测试夹具的 JCS 实现不支持该值: {type(value).__name__}')


def inbound_payload(name, job_name, *, target=None):
    payload = {'candidate_name': name, 'name_source': 'param', 'job_name': job_name,
               'images': [{'name': 'fictional-resume.png', 'mime_type': 'image/png',
                           'base64': payload_base64}],
               'inbound': {'initiated': 'candidate', 'replied': False}}
    if target is not None:
        payload['boss_target'] = target
    return payload


def test_actual_inbound_read_binds_exact_cli_arguments_and_stores_inbound_record(
        workers, recruiting_domain, service_database):
    actor, _profile = recruiting_domain  # 仅用其表结构/环境；本用例走 master（main）档案
    candidate = '虚构主动' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    account = 'aa' * 32
    avatar = 'bb' * 32
    target = {'name': candidate, 'job': job_name, 'account': account, 'avatar': avatar}
    ref = 'boss-inbound-v1:1730000000000:' + uuid.uuid4().hex * 2
    arguments = {'job_id': str(job['id']), 'name': candidate, 'candidate_ref': ref}
    workers.provider.register(evaluation_reply(candidate), marker=candidate)
    marker = workers.provider.register(
        tool_reply('boss_inbound_read', arguments, call_id='original-inbound-call'),
        Reply(content='fictional-inbound-final-output'))
    steps = [{'tool_name': 'boss_inbound_read', 'result': {
        'success': True, 'effect': 'none', 'data': inbound_payload(candidate, job_name, target=target)}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_read')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        invocation_id = desktop.claimed(0)['invocation_id']
        desktop.allow_result(0)
        desktop.completed(0)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['settlement_status'] == 'settled'

    # 阶段参数恰为 CLI 参数：模型入参 job_id 已解析为职位名，limit/job_id 不落阶段
    bound = service_database.rows('SELECT tool_name,arguments_json FROM local_tool_invocations WHERE session_id=%s',
                                  (actor.session_id,))
    assert len(bound) == 1 and bound[0]['tool_name'] == 'boss_inbound_read'
    assert decoded(bound[0]['arguments_json']) == {'name': candidate, 'candidate_ref': ref, 'job_name': job_name}

    result = decoded(finished['checkpoint'])['execution']['tools']['original-inbound-call']['result']
    assert result['success'] and payload_base64 not in str(result)
    stored = service_database.rows(
        'SELECT candidate_name,source,boss_target,boss_followup,match_score,job_name,job_id '
        'FROM bs_recruiting_operator_resumes WHERE tenant_id=%s', (actor.tenant_id,))
    assert len(stored) == 1
    row = stored[0]
    assert row['candidate_name'] == candidate and row['source'] == 'boss_inbound'
    assert decoded(row['boss_target']) == target
    followup = decoded(row['boss_followup'])
    assert followup['inbound_invocation'] == invocation_id and followup['inbound_at']
    assert row['match_score'] == 82 and row['job_id'] is not None

    # 识别费按份实扣（计费唯一落账点不变），invocation 行本身不计费
    fees = service_database.rows('SELECT model,credit_cost FROM client_usage_logs WHERE tenant_id=%s',
                                 (actor.tenant_id,))
    assert fees == [{'model': 'boss_resume_recognition', 'credit_cost': Decimal('1.00')}]
    invocations = service_database.rows('SELECT credit_cost FROM local_tool_invocations WHERE session_id=%s',
                                        (actor.session_id,))
    assert not invocations[0]['credit_cost']
    assert not workers.provider.errors


def test_actual_inbound_read_skipped_stays_unstored_and_unbilled(
        workers, recruiting_domain, service_database):
    actor, _profile = recruiting_domain  # 仅用其表结构/环境；本用例走 master（main）档案
    candidate = '虚构已回复' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    ref = 'boss-inbound-v1:1730000000000:' + uuid.uuid4().hex * 2
    arguments = {'job_id': str(job['id']), 'name': candidate, 'candidate_ref': ref}
    marker = workers.provider.register(
        tool_reply('boss_inbound_read', arguments, call_id='skipped-inbound-call'),
        Reply(content='fictional-inbound-skipped-output'))
    steps = [{'tool_name': 'boss_inbound_read', 'result': {'success': True, 'effect': 'none',
              'data': {'skipped': 'already_replied', 'boss_target': {
                  'name': candidate, 'job': job_name, 'account': 'aa' * 32, 'avatar': 'bb' * 32}}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_read')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed'
    fact = decoded(finished['checkpoint'])['execution']['tools']['skipped-inbound-call']
    assert not fact['result']['success'] and fact['result']['code'] == 'INBOUND_SKIPPED'
    assert fact['result']['data'] == {'skipped': 'already_replied'}
    assert 'boss_target' not in str(fact['result'])
    assert service_database.rows('SELECT 1 FROM bs_recruiting_operator_resumes WHERE tenant_id=%s',
                                 (actor.tenant_id,)) == []
    assert service_database.rows('SELECT 1 FROM client_usage_logs WHERE tenant_id=%s',
                                 (actor.tenant_id,)) == []
    assert not workers.provider.errors


REPLY_SCRIPT = '您好，看了您的经历很匹配，方便交换联系方式聊聊吗'


def test_actual_inbound_scan_returns_reply_script(workers, recruiting_domain, service_database):
    """durable scan：回给模型的结果带 reply_script（该职位「主动应答」排序第一条原文），
    智能体据此把话术原文展示给用户并取得明确同意。"""
    actor, _profile = recruiting_domain
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    created = recruiting_job_service.create_script(actor.tenant_id, job['id'], category='主动应答',
                                                   title='主动开场', content=REPLY_SCRIPT)
    assert created is not None
    arguments = {'job_id': job['id'], 'limit': 5}
    marker = workers.provider.register(
        tool_reply('boss_inbound_scan', arguments, call_id='scan-call'),
        Reply(content='fictional-scan-final-output'))
    steps = [{'tool_name': 'boss_inbound_scan', 'result': {
        'success': True, 'effect': 'none',
        'data': {'selection': {'job': job_name, 'label': '牛人发起'}, 'items': []}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_scan')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['settlement_status'] == 'settled'
    result = decoded(finished['checkpoint'])['execution']['tools']['scan-call']['result']
    assert result['success'] is True
    assert result['data']['pending'] == []
    token = recruiting_job_service.inbound_reply_script_token(job['id'], {'content': REPLY_SCRIPT})
    assert result['data']['reply_script'] == {'title': '主动开场', 'content': REPLY_SCRIPT,
                                              'token': token, 'source': 'job'}
    assert 'boss_target' not in json.dumps(result, ensure_ascii=False)
    assert not workers.provider.errors


def test_actual_inbound_scan_with_user_reply_script_content_marks_source_user(
        workers, recruiting_domain, service_database):
    """durable scan 带用户话术（2026-12-24 无人值守调整）：职位未配置「主动应答」话术时，
    模型入参 reply_script_content（开局提问卡第 3 题的答案）随结果后处理成为
    reply_script（title=None、source=user、token=职位+正文指纹）；不进 durable 阶段参数。"""
    actor, _profile = recruiting_domain
    job_name = '虚构无话术职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    user_script = '您好，看了您的经历很匹配，方便联系吗'
    arguments = {'job_id': job['id'], 'limit': 5, 'reply_script_content': f'  {user_script} '}
    marker = workers.provider.register(
        tool_reply('boss_inbound_scan', arguments, call_id='user-script-scan-call'),
        Reply(content='fictional-user-script-scan-output'))
    steps = [{'tool_name': 'boss_inbound_scan', 'result': {
        'success': True, 'effect': 'none',
        'data': {'selection': {'job': job_name, 'label': '牛人发起'}, 'items': []}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_scan')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['settlement_status'] == 'settled'
    result = decoded(finished['checkpoint'])['execution']['tools']['user-script-scan-call']['result']
    assert result['success'] is True
    token = recruiting_job_service.inbound_reply_script_token(job['id'], {'content': user_script})
    assert result['data']['reply_script'] == {'title': None, 'content': user_script,
                                              'token': token, 'source': 'user'}
    # reply_script_content 不进 durable 阶段参数（与 limit 同口径，阶段=CLI 参数）
    bound = service_database.rows(
        'SELECT arguments_json FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,))
    assert decoded(bound[0]['arguments_json']) == {'job_name': job_name}
    assert not workers.provider.errors


def test_actual_inbound_reply_binds_cli_args_records_receipt_and_blocks_second(
        workers, recruiting_domain, service_database):
    """真实 boss_inbound_reply 端到端（写动作）：阶段参数恰为 CLI 入参（话术正文=该职位
    「主动应答」第一条原文，exchange 缺省 both 由 InputModel 缺省填充），模型入参带
    script_token（扫描返回的 reply_script.token）仍正常派发与恢复，且 token 不进 CLI 入参；
    预留写入 unknown，回执落库（reply_status/reply_at、渠道、出站沟通记录一条），
    按 boss_send_to 同价计费一次；同一简历第二次调用在派发前被拒，不再建 invocation。"""
    actor, _profile = recruiting_domain
    from src.services import recruiting_resume_service
    candidate = '虚构待回复' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    created = recruiting_job_service.create_script(actor.tenant_id, job['id'], category='主动应答',
                                                   title='主动开场', content=REPLY_SCRIPT)
    assert created is not None
    token = recruiting_job_service.inbound_reply_script_token(job['id'], {'content': REPLY_SCRIPT})
    account, avatar = 'aa' * 32, 'bb' * 32
    target = {'name': candidate, 'job': job_name, 'account': account, 'avatar': avatar}
    stored = recruiting_resume_service.create_resume_record(
        actor.tenant_id, actor.user_id, candidate_name=candidate, job_name=job_name,
        job_id=job['id'], source='boss_inbound', boss_target=target,
        boss_followup={'inbound_invocation': 'fixture-inbound'})
    service_database.rows("UPDATE bs_recruiting_operator_resumes SET match_status='matched', "
                          "match_score=82 WHERE id=%s AND tenant_id=%s",
                          (stored['id'], actor.tenant_id))
    arguments = {'resume_id': stored['id'], 'script_token': token}
    marker = workers.provider.register(
        tool_reply('boss_inbound_reply', arguments, call_id='reply-call-1'),
        tool_reply('boss_inbound_reply', arguments, call_id='reply-call-2'),
        Reply(content='fictional-reply-final-output'))
    steps = [{'tool_name': 'boss_inbound_reply', 'result': {
        'success': True, 'effect': 'applied',
        'data': {'replied': True, 'message': 'sent', 'wechat': 'requested', 'phone': 'requested'}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_reply')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['settlement_status'] == 'settled'

    # 阶段参数恰为 CLI 入参：模型入参 resume_id/exchange 经派发前解析（来源、达标、职位话术）
    bound = service_database.rows(
        'SELECT tool_name, arguments_json FROM local_tool_invocations WHERE session_id=%s',
        (actor.session_id,))
    assert len(bound) == 1 and bound[0]['tool_name'] == 'boss_inbound_reply'
    assert decoded(bound[0]['arguments_json']) == {
        'followup': {**target, 'resume_id': stored['id']},
        'message': REPLY_SCRIPT, 'exchange': 'both'}

    # 回执落库：reply_status/reply_at、两渠道 requested、出站沟通记录恰一条（内容=话术原文）
    rows = service_database.rows(
        'SELECT boss_followup FROM bs_recruiting_operator_resumes WHERE id=%s', (stored['id'],))
    followup = decoded(rows[0]['boss_followup'])
    assert followup['reply_status'] == 'sent' and followup['reply_at']
    assert followup['wechat'] == 'requested' and followup['phone'] == 'requested'
    invocation_row = service_database.rows(
        'SELECT id FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,))
    assert followup['reply_invocation'] == str(invocation_row[0]['id'])
    logs = service_database.rows(
        'SELECT direction, channel, content, user_id FROM bs_recruiting_operator_resume_comm_logs '
        'WHERE resume_id=%s AND tenant_id=%s ORDER BY id', (stored['id'], actor.tenant_id))
    assert logs == [{'direction': 'out', 'channel': 'boss', 'content': REPLY_SCRIPT,
                     'user_id': actor.user_id}]

    # 计费：与 boss_send_to 同价，恰好一次；invocation 行本身不计费
    fees = service_database.rows(
        'SELECT model, credit_cost FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,))
    assert fees == [{'model': 'boss_inbound_reply', 'credit_cost': Decimal('1.00')}]
    invocations = service_database.rows(
        'SELECT credit_cost FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,))
    # 写动作按 boss_send_to 同价 1.0 计费，实扣金额回写 invocation 行（对账双向一致）
    assert len(invocations) == 1 and invocations[0]['credit_cost'] == Decimal('1.00')

    # 第二次调用在派发前被拒（每份简历至多回复一次），结果回给模型，没有第二行 invocation
    tools_fact = decoded(finished['checkpoint'])['execution']['tools']
    first = tools_fact['reply-call-1']['result']
    second = tools_fact['reply-call-2']['result']
    assert first['success'] is True
    assert second['success'] is False and second['code'] == 'REPLY_NOT_ALLOWED'
    assert '至多回复一次' in second['message']
    assert len(bound) == 1
    assert not workers.provider.errors


def test_actual_inbound_reply_with_min_score_and_script_content_recovers_and_sends_old_script(
        workers, recruiting_domain, service_database):
    """开局一次问清后的全自动回复（2026-12-24 无人值守调整，跨 attempt 恢复）：min_score
    为本轮分数线（match_score 达标即派发，match_status 不再参与），script_content 为开局
    确认的话术——职位话术中途被同事改掉仍按带回旧话术下发；恢复预检按 intent_matches
    剔除 script_token/min_score/script_content 比对，不误判 LOCAL_PHASE_INTENT_CHANGED；
    出站沟通记录正文=旧话术。"""
    from .test_local_invocation_recovery import interrupted
    from .test_worker_recovery import control
    actor, _profile = recruiting_domain
    from src.services import recruiting_resume_service
    candidate = '虚构全自动' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    created = recruiting_job_service.create_script(actor.tenant_id, job['id'], category='主动应答',
                                                   title='主动开场', content=REPLY_SCRIPT)
    assert created is not None
    token = recruiting_job_service.inbound_reply_script_token(job['id'], {'content': REPLY_SCRIPT})
    target = {'name': candidate, 'job': job_name, 'account': 'aa' * 32, 'avatar': 'bb' * 32}
    stored = recruiting_resume_service.create_resume_record(
        actor.tenant_id, actor.user_id, candidate_name=candidate, job_name=job_name,
        job_id=job['id'], source='boss_inbound', boss_target=target,
        boss_followup={'inbound_invocation': 'fixture-inbound'})
    # 评分 82 达到 min_score=70，但 match_status 不是 matched：只有按本轮分数线判定才可回复
    service_database.rows("UPDATE bs_recruiting_operator_resumes SET match_status='pending', "
                          "match_score=82 WHERE id=%s AND tenant_id=%s",
                          (stored['id'], actor.tenant_id))
    # 同事中途改掉职位话术：本轮以开局确认的 script_content 为准
    recruiting_job_service.update_script(actor.tenant_id, created['id'], content='同事改后的话术')
    arguments = {'resume_id': stored['id'], 'script_token': token,
                 'min_score': 70, 'script_content': REPLY_SCRIPT}
    marker = workers.provider.register(
        tool_reply('boss_inbound_reply', arguments, call_id='auto-reply-call'),
        Reply(content='fictional-auto-reply-final-output'))
    steps = [{'tool_name': 'boss_inbound_reply', 'result': {
        'success': True, 'effect': 'applied',
        'data': {'replied': True, 'message': 'sent', 'wechat': 'requested', 'phone': 'requested'}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_reply')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)  # 原调用已绑定，桌面尚未回执 → 中断
        stopped = interrupted(workers, service_database, accepted, process, hard=True)
        desktop.allow_result(0)  # 桌面补回执，原调用落 succeeded
        desktop.completed(0)
        control(workers.api, actor, accepted['runner_id'], 'resume')
        second, _ = workers.start()
        workers.assert_clean_exit(second)
        finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['attempt'] == stopped['attempt'] + 1

    # 阶段参数恰为 CLI 入参：message=开局确认的旧话术（非职位当前话术），新入参不进 CLI 入参
    bound = service_database.rows(
        'SELECT tool_name, arguments_json FROM local_tool_invocations WHERE session_id=%s',
        (actor.session_id,))
    assert len(bound) == 1 and bound[0]['tool_name'] == 'boss_inbound_reply'
    assert decoded(bound[0]['arguments_json']) == {
        'followup': {**target, 'resume_id': stored['id']},
        'message': REPLY_SCRIPT, 'exchange': 'both'}

    # 回执落库：reply_status=sent、出站沟通记录一条且正文=旧话术
    rows = service_database.rows(
        'SELECT boss_followup FROM bs_recruiting_operator_resumes WHERE id=%s', (stored['id'],))
    followup = decoded(rows[0]['boss_followup'])
    assert followup['reply_status'] == 'sent' and followup['reply_at']
    logs = service_database.rows(
        'SELECT direction, channel, content FROM bs_recruiting_operator_resume_comm_logs '
        'WHERE resume_id=%s AND tenant_id=%s ORDER BY id', (stored['id'], actor.tenant_id))
    assert logs == [{'direction': 'out', 'channel': 'boss', 'content': REPLY_SCRIPT}]
    fees = service_database.rows(
        'SELECT model, credit_cost FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,))
    assert fees == [{'model': 'boss_inbound_reply', 'credit_cost': Decimal('1.00')}]
    assert not workers.provider.errors


def test_actual_inbound_reply_rejected_after_resume_rebound_to_other_job(
        workers, recruiting_domain, service_database):
    """评审修复问题 2（durable）：简历改绑到另一职位后回复被拒——派发前解析发现
    boss_target 会话职位与当前 job_name 不一致 → REPLY_NOT_ALLOWED，不建 invocation、
    不预留、不计费，拒绝结果回给模型。"""
    actor, _profile = recruiting_domain
    from src.services import recruiting_resume_service
    candidate = '虚构改绑' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    rebound_name = '虚构改绑职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    rebound = recruiting_job_service.create_job(actor.tenant_id, job_name=rebound_name)
    created = recruiting_job_service.create_script(actor.tenant_id, rebound['id'], category='主动应答',
                                                   title='B 岗话术', content=REPLY_SCRIPT)
    assert created is not None
    token = recruiting_job_service.inbound_reply_script_token(rebound['id'], {'content': REPLY_SCRIPT})
    target = {'name': candidate, 'job': job_name, 'account': 'aa' * 32, 'avatar': 'bb' * 32}
    stored = recruiting_resume_service.create_resume_record(
        actor.tenant_id, actor.user_id, candidate_name=candidate, job_name=job_name,
        job_id=job['id'], source='boss_inbound', boss_target=target,
        boss_followup={'inbound_invocation': 'fixture-inbound'})
    service_database.rows("UPDATE bs_recruiting_operator_resumes SET match_status='matched', "
                          "match_score=82 WHERE id=%s AND tenant_id=%s",
                          (stored['id'], actor.tenant_id))
    assert recruiting_resume_service.update_resume(actor.tenant_id, stored['id'],
                                                   job_id=rebound['id']) is not None
    arguments = {'resume_id': stored['id'], 'script_token': token}
    marker = workers.provider.register(
        tool_reply('boss_inbound_reply', arguments, call_id='rebound-reply-call'),
        Reply(content='fictional-rebound-reply-output'))
    # 派发前拒绝：不建 invocation，桌面上没有任何 claim——desktop 只随会话启停
    steps = [{'tool_name': 'boss_inbound_reply', 'result': {
        'success': True, 'effect': 'applied',
        'data': {'replied': True, 'message': 'sent', 'wechat': 'requested', 'phone': 'requested'}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_reply')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed'
    result = decoded(finished['checkpoint'])['execution']['tools']['rebound-reply-call']['result']
    assert result['success'] is False and result['code'] == 'REPLY_NOT_ALLOWED'
    assert '不一致' in result['message']
    # 不建 invocation、不预留、不计费
    assert service_database.rows(
        'SELECT 1 FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,)) == []
    followup = decoded(service_database.rows(
        'SELECT boss_followup FROM bs_recruiting_operator_resumes WHERE id=%s',
        (stored['id'],))[0]['boss_followup'])
    assert 'reply_status' not in followup
    assert service_database.rows(
        'SELECT 1 FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,)) == []
    assert not workers.provider.errors


def test_actual_inbound_read_dedup_stores_and_bills_once_across_invocations(
        workers, recruiting_domain, service_database):
    """评审修复问题 3（durable）：同一牛人被两次独立 invocation 读取（另一份名单再发一次
    boss_inbound_read）→ 第二次查重命中：不再调 VL、不再扣识别费、不再入库，返回既有
    resume_id 与 already_stored=True。"""
    actor, _profile = recruiting_domain
    candidate = '虚构重复' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    target = {'name': candidate, 'job': job_name, 'account': 'aa' * 32, 'avatar': 'bb' * 32}
    ref = 'boss-inbound-v1:1730000000000:' + uuid.uuid4().hex * 2
    arguments = {'job_id': str(job['id']), 'name': candidate, 'candidate_ref': ref}
    workers.provider.register(evaluation_reply(candidate), marker=candidate)
    marker = workers.provider.register(
        tool_reply('boss_inbound_read', arguments, call_id='dedup-read-call-1'),
        tool_reply('boss_inbound_read', arguments, call_id='dedup-read-call-2'),
        Reply(content='fictional-dedup-final-output'))
    payload = inbound_payload(candidate, job_name, target=target)
    steps = [{'tool_name': 'boss_inbound_read', 'result': {
        'success': True, 'effect': 'none', 'data': payload}},
        {'tool_name': 'boss_inbound_read', 'result': {
        'success': True, 'effect': 'none', 'data': payload}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_read')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        desktop.allow_claim(1)
        desktop.claimed(1)
        desktop.allow_result(1)
        desktop.completed(1)
        workers.assert_clean_exit(process)
    finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['settlement_status'] == 'settled'
    facts = decoded(finished['checkpoint'])['execution']['tools']
    first = facts['dedup-read-call-1']['result']
    second = facts['dedup-read-call-2']['result']
    assert first['success'] is True and 'already_stored' not in first['data']
    assert second['success'] is True and second['data']['already_stored'] is True
    assert second['data']['resume_id'] == first['data']['resume_id']
    assert '已在简历库' in second['message']
    # 库里只有一行；识别费只扣一次；VL 模型只调用一次
    stored = service_database.rows(
        'SELECT candidate_name,source FROM bs_recruiting_operator_resumes WHERE tenant_id=%s',
        (actor.tenant_id,))
    assert len(stored) == 1 and stored[0]['source'] == 'boss_inbound'
    fees = service_database.rows(
        'SELECT model,credit_cost FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,))
    assert fees == [{'model': 'boss_resume_recognition', 'credit_cost': Decimal('1.00')}]
    assert len(workers.provider.requests(candidate)) == 1
    assert not workers.provider.errors


def test_actual_inbound_scan_recovers_after_interrupt(
        workers, recruiting_domain, service_database):
    """跨 attempt 恢复（scan）：原调用已绑定、桌面未回执时中断 → 恢复预检按
    BossInboundToolBase.resolve_phase_arguments 把模型入参重导成阶段参数比对通过，
    接续轮询原调用（复用原 invocation，不新派发），scan 结果照常后处理回给模型。"""
    actor, _profile = recruiting_domain
    from .test_local_invocation_recovery import interrupted
    from .test_worker_recovery import control
    job_name = '虚构恢复职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    created = recruiting_job_service.create_script(actor.tenant_id, job['id'], category='主动应答',
                                                   title='恢复开场', content=REPLY_SCRIPT)
    assert created is not None
    arguments = {'job_id': job['id'], 'limit': 5}
    marker = workers.provider.register(
        tool_reply('boss_inbound_scan', arguments, call_id='recover-scan-call'),
        Reply(content='fictional-scan-recovered-output'))
    steps = [{'tool_name': 'boss_inbound_scan', 'result': {
        'success': True, 'effect': 'none',
        'data': {'selection': {'job': job_name, 'label': '牛人发起'}, 'items': []}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_scan')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)  # 原调用已绑定，桌面尚未回执 → 中断
        stopped = interrupted(workers, service_database, accepted, process, hard=True)
        desktop.allow_result(0)  # 桌面补回执，原调用落 succeeded
        desktop.completed(0)
        control(workers.api, actor, accepted['runner_id'], 'resume')
        second, _ = workers.start()
        workers.assert_clean_exit(second)
        finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['attempt'] == stopped['attempt'] + 1
    result = decoded(finished['checkpoint'])['execution']['tools']['recover-scan-call']['result']
    assert result['success'] is True
    token = recruiting_job_service.inbound_reply_script_token(job['id'], {'content': REPLY_SCRIPT})
    assert result['data']['job_name'] == job_name and result['data']['pending'] == []
    assert result['data']['reply_script'] == {'title': '恢复开场', 'content': REPLY_SCRIPT,
                                              'token': token, 'source': 'job'}
    # 接续原调用：scan 的 durable 调用不计费，也不新建 invocation
    invocations = service_database.rows(
        'SELECT tool_name,state FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,))
    assert len(invocations) == 1 and invocations[0]['tool_name'] == 'boss_inbound_scan'
    assert service_database.rows(
        'SELECT 1 FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,)) == []
    assert not workers.provider.errors


def test_actual_inbound_read_resumes_match_after_insert_committed(
        workers, recruiting_domain, service_database):
    """跨 attempt 恢复（read）：insert 已提交、match 未提交时（真实 commit 后挂起、进程
    被杀）恢复重入 process_item——查重排除本次 invocation，不得把自己刚入库的行当成重复
    提前返回，已保存的 fee/insert 复用、match 补齐完成；恢复预检按阶段参数重导比对通过。"""
    from pathlib import Path as _Path
    from .conftest import wait_for
    from .test_local_invocation_recovery import interrupted
    from .test_worker_recovery import control
    actor, _profile = recruiting_domain
    candidate = '虚构续跑' + uuid.uuid4().hex[:12]
    job_name = '虚构主动职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    target = {'name': candidate, 'job': job_name, 'account': 'aa' * 32, 'avatar': 'bb' * 32}
    ref = 'boss-inbound-v1:1730000000000:' + uuid.uuid4().hex * 2
    arguments = {'job_id': str(job['id']), 'name': candidate, 'candidate_ref': ref}
    workers.provider.register(evaluation_reply(candidate), marker=candidate)
    marker = workers.provider.register(
        tool_reply('boss_inbound_read', arguments, call_id='resume-inbound-call'),
        Reply(content='fictional-resume-inbound-output'))
    steps = [{'tool_name': 'boss_inbound_read', 'result': {
        'success': True, 'effect': 'none', 'data': inbound_payload(candidate, job_name, target=target)}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_read')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        gate = workers.root / ('inbound-commit-' + uuid.uuid4().hex)
        gate.mkdir()
        worker_id = 'fixture-inbound-commit-' + uuid.uuid4().hex
        first = workers.processes.start([str(_Path(__file__).with_name('domain_commit_probe.py')),
            worker_id, 'resume.insert', '0', str(gate)], environment=workers.environment,
            private_working_directory=True)
        workers.children.append((first, worker_id))
        desktop.claimed(0)
        desktop.allow_result(0)
        desktop.completed(0)
        wait_for((gate / 'committed.json').exists, timeout=20)
        committed = json.loads((gate / 'committed.json').read_text())
        assert committed['branch'] == 'resume.insert'
        stopped = interrupted(workers, service_database, accepted, first, hard=True)
        # insert 已落库、match 尚未执行（分数未回写）
        stored = service_database.rows(
            'SELECT candidate_name,match_score FROM bs_recruiting_operator_resumes WHERE tenant_id=%s',
            (actor.tenant_id,))
        assert len(stored) == 1 and stored[0]['match_score'] is None
        control(workers.api, actor, accepted['runner_id'], 'resume')
        second, _ = workers.start()
        workers.assert_clean_exit(second)
        finished = terminal(service_database, accepted['runner_id'])
    assert finished['status'] == 'completed' and finished['attempt'] == stopped['attempt'] + 1
    result = decoded(finished['checkpoint'])['execution']['tools']['resume-inbound-call']['result']
    assert result['success'] is True and not result['data'].get('already_stored')
    stored = service_database.rows(
        'SELECT candidate_name,match_score,source FROM bs_recruiting_operator_resumes WHERE tenant_id=%s',
        (actor.tenant_id,))
    # 恢复补齐 match：仍只有一行（同一 invocation 的行不被当成重复），评分已回写
    assert len(stored) == 1 and stored[0]['match_score'] == 82
    fees = service_database.rows(
        'SELECT model,credit_cost FROM client_usage_logs WHERE tenant_id=%s', (actor.tenant_id,))
    assert fees == [{'model': 'boss_resume_recognition', 'credit_cost': Decimal('1.00')}]
    assert len(workers.provider.requests(candidate)) == 1, '恢复不得重新调 VL'
    assert not workers.provider.errors


def test_actual_inbound_scan_resume_rejected_when_job_resolves_to_another_name(
        workers, recruiting_domain, service_database):
    """反例：中断后该 job_id 对应职位被改名（恢复时模型入参重导出另一职位名，与保存的
    阶段参数不一致）→ 恢复预检以 LOCAL_PHASE_INTENT_CHANGED 拒绝 resume 控制，
    runner 停在 interrupted，不新派发任何调用。"""
    actor, _profile = recruiting_domain
    from .test_local_invocation_recovery import interrupted
    from .test_worker_recovery import control
    job_name = '虚构反例职位-' + uuid.uuid4().hex[:8]
    job = recruiting_job_service.create_job(actor.tenant_id, job_name=job_name)
    arguments = {'job_id': job['id'], 'limit': 5}
    marker = workers.provider.register(
        tool_reply('boss_inbound_scan', arguments, call_id='rebind-scan-call'),
        Reply(content='fictional-rebind-scan-output'))
    steps = [{'tool_name': 'boss_inbound_scan', 'result': {
        'success': True, 'effect': 'none',
        'data': {'selection': {'job': job_name, 'label': '牛人发起'}, 'items': []}}}]
    capabilities = declared_inbound_device(workers, 'boss_inbound_scan')
    with ScriptedDesktop(workers, actor, steps, capabilities=capabilities) as desktop:
        desktop.allow_claim(0)
        accepted = accept(workers.api, actor, marker)
        process, _ = workers.start()
        desktop.claimed(0)
        stopped = interrupted(workers, service_database, accepted, process, hard=True)
        renamed = '虚构改名职位-' + uuid.uuid4().hex[:8]
        service_database.rows('UPDATE bs_recruiting_operator_jobs SET job_name=%s WHERE id=%s',
                              (renamed, job['id']))
        control(workers.api, actor, accepted['runner_id'], 'resume')
        second, _ = workers.start()
        workers.assert_clean_exit(second)
    row = service_database.rows(
        'SELECT status FROM agent_runners WHERE runner_id=%s', (accepted['runner_id'],))[0]
    assert row['status'] == 'interrupted', '预检拒绝后 runner 不得进入终态'
    controls = service_database.rows(
        'SELECT status,error_code,consumed_at IS NOT NULL AS stamped FROM agent_runner_controls '
        'WHERE runner_id=%s', (accepted['runner_id'],))
    assert controls == [{'status': 'rejected', 'error_code': 'LOCAL_PHASE_INTENT_CHANGED',
                         'stamped': True}]
    # 不新派发：仍只有原调用一条
    invocations = service_database.rows(
        'SELECT tool_name FROM local_tool_invocations WHERE session_id=%s', (actor.session_id,))
    assert len(invocations) == 1 and invocations[0]['tool_name'] == 'boss_inbound_scan'
    assert not workers.provider.errors
