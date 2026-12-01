"""渠道只观察独立 Runner 的执行；合并、历史与投递仍由原渠道负责。"""

import asyncio
import inspect
import uuid
from dataclasses import asdict
from urllib.parse import quote

from src.channels import ask_delivery, ask_render
from src.core.agent import AgentResponse

def _ch_text(key: str) -> str:
    """渠道固定文案：语言作用域由 process_and_persist 入口按作用域 B 链写入（设计 §3.2）"""
    from src.core.i18n import t

    return t(f"channels.{key}")

from src.services.agent_runner.contracts import RunnerError
from src.services.agent_runner.web_client import RunnerServiceClient


class ChannelAskResponse(AgentResponse):
    """携带结构化提问分段载荷的渠道回复（WP5，设计 §7.2）。

    AgentResponse 的渠道层扩展：附加 ``ask_segments`` 字段传递分段结构，
    经既有会话发送封装（session.make_send_response）逐段发送——此处只声明
    分段，不预判送达；发送事实由实际发送确认处记录。str 语义与序列化行为
    与 AgentResponse 完全一致。
    """

    def __new__(cls, text, images=(), ask_segments=None):
        result = super().__new__(cls, text, images)
        result.ask_segments = ask_segments
        return result


def _clarification_wait(waiting):
    """主 Agent 委派的追问也由原渠道转交给用户。"""
    for _ in range(32):
        if not isinstance(waiting, dict):
            return None
        if waiting.get('kind') == 'clarification':
            return waiting
        if waiting.get('kind') not in {'child_wait', 'child_clarification'}:
            return None
        waiting = waiting.get('child_wait')
    return None


class SubmitOutcome:
    """submit() 的受理结果：轮询段所需的最小状态（process_message_sync 消费）。

    direct_response 非 None 时为「不提交、直接回显」的追问纠正/重发场景，
    调用方不进入轮询，直接把该响应交给用户。
    queued 为 True 表示受理时同会话已有在途/排队执行，本条已进入 FIFO 队列等待。
    """

    def __init__(self, row, waiting, reply_wait_id, reply_control_id, progress_seen, verbose_seen,
                 direct_response=None, queued=False):
        self.row = row
        self.waiting = waiting
        self.reply_wait_id = reply_wait_id
        self.reply_control_id = reply_control_id
        self.progress_seen = progress_seen
        self.verbose_seen = verbose_seen
        self.direct_response = direct_response
        self.queued = bool(queued)


class ChannelRunnerAgent:
    def __init__(self, *, source, session_id, channel_user_id, channel_chat_id,
                 profile_id='main', config_id=None, client=None, tenant_id=None, client_id=None):
        from src.config.settings import settings
        self.source, self.session_id = source, session_id
        self.channel_user_id, self.channel_chat_id = channel_user_id, channel_chat_id
        self.profile_id, self.config_id = profile_id or 'main', config_id
        self.tenant_id = tenant_id
        self.client_id = str(client_id).strip() if client_id else None
        self.client = client or RunnerServiceClient(settings.agent_runner)

    @property
    def subagent_config(self):
        # 原 recap 只需配置，不在渠道进程装配模型或执行 Agent。
        # 必须带 tenant_id：副本实例不进全局 registry，无租户上下文会 PROFILE_NOT_FOUND
        # （recap 配置读取被 trigger_recap 静默吞掉，外部推送停摆）。
        from src.services.agent_runner.profiles import MainProfileCatalog
        return MainProfileCatalog().resolve(self.profile_id, tenant_id=self.tenant_id)[0]

    async def _request(self, method, path, **kwargs):
        for attempt in range(4):
            try:
                return await self.client.request(method, path, authorization=None,
                    channel_source=self.source, channel_user=self.channel_user_id,
                    channel_chat=self.channel_chat_id, **kwargs)
            except RunnerError as error:
                if error.code != 'RUNNER_SERVICE_UNAVAILABLE' or attempt == 3:
                    raise
                await asyncio.sleep(0.25 * (attempt + 1))

    async def _accept(self, path, body, runner_id=None):
        # HTTP 接受响应窗口内的取消不能留下已受理执行；幂等键始终不变。
        accepting = asyncio.create_task(self._request('POST', path, body=body))
        try:
            return await asyncio.shield(accepting)
        except asyncio.CancelledError:
            async def cleanup():
                try:
                    response = await accepting
                    accepted_id = response['runner']['runner_id']
                except Exception:
                    if not runner_id:
                        raise
                    accepted_id = runner_id
                await self._cancel_and_wait(accepted_id)
            await self._finish_cleanup(cleanup())
            raise

    async def _finish_cleanup(self, operation):
        cleanup = asyncio.create_task(operation)
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            cleanup.result()
        except Exception as error:
            from loguru import logger
            logger.error('Channel Runner cancellation unconfirmed: {}', type(error).__name__)

    def _superseded_reason(self, previous):
        prev_client = str((previous or {}).get('client_id') or '').strip()
        if self.client_id and prev_client and self.client_id != prev_client:
            return 'superseded_by_other_client'
        return 'superseded_by_new_message'

    async def submit(self, *, user_input, attachments=None, extra_system_prompt=None,
                     client_request_id=None, queue_on_busy=False, **kwargs):
        """受理新消息：活跃 runner 处理 + 追问 reply/controls + 新执行受理（设计 §4.3 拆分）。

        既有 process_message_sync 的提交段原样抽出；web_c 等流式渠道经此方法
        受理后自行透传 Runner events，不再走同步轮询段。
        - queue_on_busy=False（默认，企微/飞书/钉钉等）：waiting 追问经 reply control 接车，
          普通新消息取消旧 runner 后受理（跨端标记 superseded_by_other_client）。
        - queue_on_busy=True（web_c 排队模式）：若同会话有 running/finalizing/queued
          执行，不取消在途任务，直接提交新 runner 由 agent_runner 按 FIFO 顺序串行执行，
          仅清理卡在 paused/interrupted/非澄清 waiting 的阻塞任务。

        返回 SubmitOutcome；追问「纠正提示/重发分段」等直接回复场景以
        AgentResponse 形式在 outcome.direct_response 中返回（非 None 时调用方
        不应进入轮询，直接把该响应交给用户）。
        """
        session_id = self.session_id
        request_id = client_request_id or uuid.uuid4().hex
        params = {'source':self.source, 'profile_id':self.profile_id,
                  'channel_user_id':self.channel_user_id, 'channel_chat_id':self.channel_chat_id}
        page = await self._request('GET', '/v1/sessions/channel/' + quote(session_id, safe='') + '/runners', params=params)
        active = page.get('active_runners') or []
        queued_rows = [row for row in (page.get('runners') or []) if row.get('status') == 'queued']
        waiting = next((row for row in active if row['status']=='waiting'), None)
        refs = [{key:value for key,value in item.items() if key in
                 {'file_id','name','type','mime_type','content','size'}} for item in attachments or []]
        for ref in refs:
            ref['type'] = 'image' if ref.get('type') == 'image' else 'file'
            if ref.get('file_id'):
                ref.pop('content', None)
        reply_wait_id = None
        reply_control_id = None
        reply_form = None
        is_queued = False
        if waiting:
            wait = _clarification_wait((waiting.get('snapshot') or {}).get('waiting')) or {}
            # 回复已停车的追问；普通新消息不留着旧会话 claim 无期限排队。
            if wait.get('kind') == 'clarification' and wait.get('wait_id') and wait.get('target_execution_id'):
                form = wait.get('form')
                reply_form = form if isinstance(form, dict) and form.get('questions') else None
                body = None
                if reply_form:
                    # 结构化提问入站单管线（设计 §7.2，与投递状态无关）：
                    # 精确指令 / Q 编号解析 / 自然语言三分法。隐藏命令已在
                    # channel_routes 更早拦截，此处不重复。
                    outcome = await self._handle_ask_inbound(waiting, wait, reply_form,
                                                             user_input, refs)
                    if outcome is not None:
                        kind, value = outcome
                        if kind == 'response':
                            # 纠正提示 / 重发分段：不提交、wait 不消费（一次不计数）。
                            return SubmitOutcome(None, waiting, None, None, 0, set(), value)
                        body = value
                if body is None:
                    # 自然语言（含旧 clarify 无 form 的等待）：沿现有 reply 路径
                    # 原样提交为 answer，永不吞。
                    body = {'action':'reply', 'client_request_id':request_id, 'answer':user_input,
                        'attachments':refs, 'wait_id':wait['wait_id'],
                        'target_execution_id':wait['target_execution_id']}
                try:
                    accepted = await self._accept(f"/v1/runners/{waiting['runner_id']}/controls",
                        body, waiting['runner_id'])
                except RunnerError as error:
                    if error.errors:
                        # 受理事务内表单校验失败（同步 422 + errors）：wait 不消费、
                        # control 不创建，向用户原样转述逐题明细，修正后可直接重提。
                        return SubmitOutcome(None, waiting, None, None, 0, set(),
                                             AgentResponse(ask_render.submission_error_text(error.errors)))
                    raise
                row = accepted['runner']
                reply_wait_id, reply_control_id = wait['wait_id'], accepted['control']['control_id']
                if reply_form:
                    # 登记在途受理（仅事实，不承诺应用）：重发边界依赖该记录。
                    ask_delivery.record_submission(self.session_id, reply_wait_id, reply_control_id)
            else:
                await self._cancel_and_wait(waiting['runner_id'],
                                            reason=self._superseded_reason(waiting))
                waiting = None
        if not waiting:
            if queue_on_busy:
                for previous in active:
                    if previous['status'] in {'paused', 'interrupted', 'waiting'}:
                        await self._cancel_and_wait(previous['runner_id'],
                                                    reason=self._superseded_reason(previous))
                is_queued = (
                    any(row.get('status') in {'running', 'finalizing'} for row in active)
                    or bool(queued_rows)
                )
            else:
                for previous in active:
                    if previous['status'] not in {'completed','failed','cancelled'}:
                        await self._cancel_and_wait(previous['runner_id'],
                                                    reason=self._superseded_reason(previous))
            request_data = {'channel_config_id':self.config_id}
            if self.client_id:
                request_data['client_id'] = self.client_id
            body = {'source':self.source, 'session':{'kind':'channel','session_id':session_id},
                'channel_user_id':self.channel_user_id, 'channel_chat_id':self.channel_chat_id,
                'profile_id':self.profile_id, 'client_request_id':request_id, 'text':user_input,
                'attachments':refs, 'prompt_augmentations':[extra_system_prompt] if extra_system_prompt else [],
                'request_data':request_data}
            if self.source == 'wecom_kf':
                from src.channels.wecom_kf.context import get_kf_context
                ctx = get_kf_context() or {}
                body['request_data']['channel_user_info'] = ctx.get('channel_user_info') or {}
            if self.source in ('wecom_kf', 'feishu', 'dingtalk', 'wecom'):
                # 渠道侧冻结 verbose 配置；channel_user_info 仍为 KF 工具上下文专属。
                from src.core.verbose_feedback import VerboseFeedbackConfig
                if isinstance(kwargs.get('verbose_config'), VerboseFeedbackConfig):
                    body['request_data']['verbose_feedback'] = asdict(kwargs['verbose_config'])
            row = (await self._accept('/v1/runners', body))['runner']
        progress_seen = len((waiting.get('snapshot') or {}).get('progressMessages') or []) if waiting else 0
        verbose_seen = {item.get('eventId') for item in (waiting.get('snapshot') or {}).get('verboseMessages') or []} if waiting else set()
        return SubmitOutcome(row, waiting, reply_wait_id, reply_control_id, progress_seen, verbose_seen, None,
                             queued=is_queued)

    async def process_message_sync(self, *, user_input, session_id, attachments=None,
                                   extra_system_prompt=None, progress_callback=None,
                                   cancel_check=None, feedback_state=None, **kwargs):
        if session_id != self.session_id:
            raise RunnerError('CHANNEL_SESSION_MISMATCH', 403)
        if cancel_check and cancel_check():
            return AgentResponse('')
        outcome = await self.submit(user_input=user_input, attachments=attachments,
                                    extra_system_prompt=extra_system_prompt, **kwargs)
        if outcome.direct_response is not None:
            return outcome.direct_response
        row, waiting = outcome.row, outcome.waiting
        reply_wait_id, reply_control_id = outcome.reply_wait_id, outcome.reply_control_id
        progress_seen, verbose_seen = outcome.progress_seen, outcome.verbose_seen
        runner_id = row['runner_id']
        try:
            while True:
                if cancel_check and cancel_check():
                    await self._cancel_and_wait(runner_id)
                    return AgentResponse('')
                snapshot = row.get('snapshot') or {}
                if reply_wait_id and row['status'] != 'waiting':
                    # 答案应用成功（wait 消失）：清理该 form 剩余发送记录，
                    # 此后「重发」不再针对旧表单（设计 v6 受理/应用边界）。
                    ask_delivery.clear_facts(self.session_id, reply_wait_id)
                    reply_wait_id = None
                if progress_callback:
                    async def emit(event):
                        result = progress_callback(event)
                        if inspect.isawaitable(result):
                            await result
                    progress = snapshot.get('progressMessages') or []
                    for event in progress[progress_seen:]:
                        await emit(event)
                    progress_seen = len(progress)
                    for item in snapshot.get('verboseMessages') or []:
                        if item.get('eventId') not in verbose_seen:
                            verbose_seen.add(item.get('eventId'))
                            event = {'type':'verbose', **item}
                            if feedback_state is not None and not feedback_state.try_emit(event):
                                continue
                            await emit(event)
                if row['status'] in {'completed','failed','cancelled'}:
                    result = row.get('result') or {}
                    if row['status']=='failed':
                        raise RunnerError(result.get('error_code') or 'RUNNER_EXECUTION_FAILED', 502)
                    if progress_callback and row['status']=='completed':
                        history = await self._request('GET', f'/v1/runners/{runner_id}/channel-result')
                        await emit({'type':'tool_messages', 'messages':history.get('messages') or []})
                    # 可下载文件：Runner 路径不回传 tool_result 事件，渠道侧
                    # collect_files_callback 收集不到；从 public snapshot 投影
                    # （public_view._public_presentation 白名单 5 字段）读取。
                    files = [item for item in snapshot.get('downloadableFiles') or []
                             if isinstance(item, dict) and item.get('file_id')]
                    return AgentResponse(result.get('output') or '',
                                         result.get('images') or snapshot.get('images') or [],
                                         files,
                                         # 当轮 attempt trace 的确定性 id（worker 侧
                                         # trace_id = 'tr_'+runner_id，渠道会话无 attempt
                                         # 后缀），供 trigger_recap 追加 recap span
                                         trace_id='tr_' + runner_id)
                if row['status']=='waiting':
                    wait = _clarification_wait(snapshot.get('waiting')) or {}
                    if reply_wait_id and wait.get('wait_id') != reply_wait_id:
                        # 连续两轮提问（新问题未经可见 running 状态直接出现，
                        # 原 wait 已消失）：先清理旧表单发送记录再登记新表单
                        # （评审修正：不要求观察到中间 running 状态）。
                        ask_delivery.clear_facts(self.session_id, reply_wait_id)
                        reply_wait_id = None
                    # 新 reply 尚待应用时，不能把原问题再次当作本次回复。
                    if reply_wait_id and wait.get('wait_id') == reply_wait_id:
                        control = (await self._request('GET', f'/v1/runners/{runner_id}/controls/{reply_control_id}'))['control']
                        if control['status'] == 'rejected':
                            # 控制被拒且 wait 仍有效：清除在途标记，允许修正/重发。
                            ask_delivery.clear_submission(self.session_id, reply_wait_id)
                            raise RunnerError(control.get('error_code') or 'CHANNEL_REPLY_REJECTED', 409)
                    elif wait.get('kind') == 'clarification' and (wait.get('question') or wait.get('form')):
                        return self._ask_wait_response(wait)
                    else:
                        await self._cancel_and_wait(runner_id)
                        raise RunnerError('CHANNEL_EXECUTION_WAIT_UNSUPPORTED', 409)
                if row['status'] in {'paused','interrupted'}:
                    await self._cancel_and_wait(runner_id)
                    raise RunnerError('CHANNEL_EXECUTION_INTERRUPTED', 409)
                await asyncio.sleep(0.25)
                row = (await self._request('GET', f'/v1/runners/{runner_id}'))['runner']
        except RunnerError as error:
            # 受理后失败标记（2026-11-25，设计 runner-interrupt-observability-design.md §3）：
            # 能走到轮询段说明 runner 行已受理；受理前的拒绝（CHANNEL_SESSION_MISMATCH、
            # CHANNEL_ACTOR_FORBIDDEN 等）在 submit 内抛出、不会进入本 handler。
            # session.py error 路径据此区分「受理后失败轮补落库用户消息」与
            # 「受理前拒绝不落库」（拒绝消息不得写入会话历史污染上下文）。
            error.runner_accepted = True
            raise
        except asyncio.CancelledError:
            await self._finish_cleanup(self._cancel_and_wait(runner_id))
            raise

    # ==================== 结构化提问（WP5，设计 §7.2） ====================

    async def _handle_ask_inbound(self, waiting, wait, form, user_input, attachments=None):
        """结构化提问入站单管线（三分法 + 精确指令，与投递状态无关）。

        返回：
        - ``None``：自然语言 → 调用方沿既有 reply 路径原样提交（永不吞）；
        - ``('response', AgentResponse)``：直接回复（纠正提示 / 重发分段），
          不提交、wait 不消费；
        - ``('submit', body)``：结构化提交（skip=true / answers），answer 置空，
          canonical 由服务端生成。skip/answers 与自然语言路径一致携带附件 refs
          （沿用既有附件处理链路，评审修正：编号作答附件不静默丢失）。
        """
        text = (user_input or '').strip()
        wait_id, target = wait['wait_id'], wait['target_execution_id']
        if ask_render.is_skip_reply(text):
            # 跳过唯一入口 = 显式 skip；allow_skip=false 由服务端权威拒绝（422）。
            return ('submit', {'action':'reply', 'client_request_id':uuid.uuid4().hex,
                'answer':'', 'skip':True, 'attachments':attachments, 'wait_id':wait_id,
                'target_execution_id':target})
        if ask_render.is_resend_reply(text):
            return ('response', await self._build_resend_response(waiting, wait, form))
        parsed = ask_render.parse_reply(text, form)
        if parsed is None:
            return None
        if not parsed.get('ok'):
            # 协议错误：纠正一次、不计数，不提交也不消费 wait。
            return ('response', AgentResponse(parsed['correction']))
        return ('submit', {'action':'reply', 'client_request_id':uuid.uuid4().hex,
            'answer':'', 'answers':parsed['answers'], 'attachments':attachments,
            'wait_id':wait_id, 'target_execution_id':target})

    async def _build_resend_response(self, waiting, wait, form):
        """「重发/简化」：按发送事实续传缺段（分段渠道只发缺的；单条渠道整条重发），
        该条不作答案。

        受理/应用边界（设计 v6）：control 已受理未应用期间不执行重发（答案可能
        即将应用）；被拒且 wait 仍有效可再重发；应用成功后剩余记录已由轮询清理。
        全程读既有 control 状态与发送事实，不新增状态机。
        重投次数由 session 实际发送处记录（record_resend），此处不双记。
        """
        session_id, wait_id = self.session_id, wait['wait_id']
        facts = ask_delivery.load_facts(session_id, wait_id)
        submitted = (facts or {}).get('submitted') or {}
        if submitted.get('control_id'):
            try:
                control = (await self._request('GET', f"/v1/runners/{waiting['runner_id']}"
                    f"/controls/{submitted['control_id']}"))['control']
            except RunnerError:
                control = None
            state = (control or {}).get('status')
            if state in ('accepted', 'claimed'):
                return AgentResponse(_ch_text('answer_wait_effective'))
            if state == 'consumed':
                ask_delivery.clear_facts(session_id, wait_id)
                return AgentResponse(_ch_text('answer_already_effective'))
            # rejected / 状态不可读且 wait 仍有效：清除在途标记，允许重发。
            ask_delivery.clear_submission(session_id, wait_id)
        single_text = ask_delivery.single_message(facts)
        if single_text is not None:
            # 单条粒度（kf）：整条重发，无逐段 facts
            if facts.get('sent'):
                return AgentResponse(_ch_text('answer_resend_sent'))
            missing = [{'index': 0, 'text': single_text}]
        else:
            if not facts or not isinstance(facts.get('segments'), list) or not facts['segments']:
                return AgentResponse(_ch_text('answer_resend_none'))
            missing = ask_delivery.missing_segments(facts)
            if not missing:
                return AgentResponse(_ch_text('answer_resend_sent'))
        return ChannelAskResponse('\n\n'.join(item['text'] for item in missing), ask_segments={
            'session_id': session_id, 'wait_id': wait_id, 'resend': True,
            'single': single_text is not None,
            'segments': missing, 'limit_bytes': ask_render.source_segment_limit(self.source)})

    def _ask_wait_response(self, wait):
        """提问等待的出站响应：form → 发送结构（不预判送达）；无 form 退回 question。

        按条数计费渠道（kf）：一表单合并为一条消息（single 载荷）；分段渠道
        按字节分段。旧 runner 兼容：wait 无 form（旧 clarify）时行为与历史逐字节一致。
        """
        question = wait.get('question') or ''
        form = wait.get('form')
        wait_id = wait.get('wait_id') or ''
        if not (isinstance(form, dict) and form.get('questions') and wait_id):
            return AgentResponse(question)
        limit = ask_render.source_segment_limit(self.source)
        if self.source in ask_render.SINGLE_MESSAGE_SOURCES:
            text = ask_render.render_single_message(form, limit)
            return ChannelAskResponse(text, ask_segments={
                'session_id': self.session_id, 'wait_id': wait_id, 'resend': False,
                'single': True, 'form': form, 'limit_bytes': limit,
                'segments': [{'index': 0, 'text': text}]})
        segments = ask_render.render_segments(form, limit) or [question or '（收到提问）']
        return ChannelAskResponse('\n\n'.join(segments), ask_segments={
            'session_id': self.session_id, 'wait_id': wait_id, 'resend': False,
            'form': form, 'limit_bytes': limit,
            'segments': [{'index': index, 'text': text} for index, text in enumerate(segments)]})

    async def _cancel_and_wait(self, runner_id, reason=None):
        # reason（观测投影用）：supersede（新消息取代在途执行）传
        # 'superseded_by_new_message'，worker._persist_trace 据此把 obs_traces
        # 投影为 superseded；用户停止/中断收尾不传，保持既有投影语义。
        body = {'reason': reason} if reason else None
        row = (await self._request('POST', f'/v1/runners/{runner_id}/cancel', body=body))['runner']
        for _ in range(120):
            if row['status'] in {'completed','failed','cancelled'}:
                return
            await asyncio.sleep(0.25)
            row = (await self._request('GET', f'/v1/runners/{runner_id}'))['runner']
        raise RunnerError('CHANNEL_CANCELLATION_PENDING', 503)
