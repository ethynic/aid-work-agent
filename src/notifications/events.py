"""Trusted event registration and cursor-only channel-neutral message writer."""
from dataclasses import dataclass
import json
import uuid
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from src.core.i18n import t
from .contracts import (PLATFORM_RUNNER_POLICY_KEY, RULE_EVENT_POLICY_KEY,
                        SCHEMA_VERSION, StrictDTO)
from .repository import protected


class TerminalParameters(StrictDTO):
    session_title: str = Field(min_length=1,max_length=80)
    event_kind: Literal['completed','failed']
    # 执行时长（秒，可选，wecom-app-task-notification-design §4.3）：runner
    # 终态触发判定已算得（producer._runner_duration_seconds），生产者随事件
    # 带入供企微 textcard 渲染耗时；0 表示时长未知（未开始执行即终态），渲染
    # 侧兜底不显示。存量事件缺省该字段，其他渠道渲染不读取（可选不破坏）。
    duration_seconds: int | None = Field(default=None, ge=0, le=1_000_000_000)
    recovery_summary: str | None = Field(default=None, min_length=1, max_length=420)
    # scheduled 终态扩展（Phase 3 复核，设计 §8.2）：任务标识/名称与目标
    # 快照；chat 来源缺省（可选字段，白名单不放宽 extra 校验）。
    # notify_rule_id 为任务选用通知规则的快照（规则优先，notify_target_id
    # 仅存量任务兜底，两者互斥由生产者保证）
    task_id: str | None = Field(default=None, min_length=1, max_length=64)
    task_name: str | None = Field(default=None, min_length=1, max_length=80)
    notify_rule_id: str | None = Field(default=None, min_length=1, max_length=128)
    notify_target_id: str | None = Field(default=None, min_length=1, max_length=128)
    # 企微日报计划终态扩展（wecom-conversation 设计 §5.4）：服务端构造的
    # 日报日期链接与结果摘要；普通任务缺省，不将模型输出当跳转地址。
    daily_report_date: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    daily_report_link: str | None = Field(default=None, min_length=1, max_length=512)
    daily_report_summary: str | None = Field(default=None, min_length=1, max_length=200)
    daily_report_missing: str | None = Field(default=None, min_length=1, max_length=200)
    weixin_batch_status: Literal['succeeded', 'partial', 'failed'] | None = None

    def model_dump(self, **kwargs):
        parameters = super().model_dump(**kwargs)
        if self.recovery_summary is None:
            parameters.pop('recovery_summary', None)
        if self.weixin_batch_status is None:
            parameters.pop('weixin_batch_status', None)
        return parameters


class WaitingInputParameters(StrictDTO):
    """Runner 进入 waiting(form) 的提问通知参数（Phase 2，设计 §5.6/§7.1）。

    session_title/event_kind 与 TerminalParameters 同形（Web Push 渲染复用
    同一模板字段），question_title 供站内信正文与徽标提示；session_id 供
    站内信跳转链接构造（resource_ref 仍以 runner 为准）。
    """
    session_title: str = Field(min_length=1,max_length=80)
    event_kind: Literal['waiting_input']
    question_title: str = Field(min_length=1,max_length=120)
    session_id: str = Field(min_length=1,max_length=64)


class PausedParameters(StrictDTO):
    """定时任务自动暂停通知参数（Phase 3，设计 §3.3/§8.1）。

    notify_rule_id / notify_target_id 为事件生成时的快照（规则优先，目标
    仅存量任务兜底，取自任务行当前值），后续任务改绑定不影响已生成事件；
    均无时缺省，走用户个人偏好路由。
    """
    task_name: str = Field(min_length=1,max_length=80)
    reason_label: str = Field(min_length=1,max_length=120)
    task_id: str = Field(min_length=1,max_length=64)
    notify_rule_id: str | None = Field(default=None,min_length=1,max_length=128)
    notify_target_id: str | None = Field(default=None,min_length=1,max_length=128)


class NeedsActionParameters(StrictDTO):
    """scheduled 非提问类等待停车通知参数（Phase 3，设计 §8.1）。

    与 PausedParameters 同构（session_title/event_kind 供 Web Push 模板），
    action_label 说明要做什么（设备确认/人工处理），绑定快照同规则。"""
    session_title: str = Field(min_length=1,max_length=80)
    event_kind: Literal['needs_action']
    task_name: str = Field(min_length=1,max_length=80)
    task_id: str = Field(min_length=1,max_length=64)
    action_label: str = Field(min_length=1,max_length=120)
    notify_rule_id: str | None = Field(default=None,min_length=1,max_length=128)
    notify_target_id: str | None = Field(default=None,min_length=1,max_length=128)


class TestParameters(StrictDTO):
    session_title: Literal['浏览器通知测试']
    event_kind: Literal['test']


class ManualRejectedParameters(StrictDTO):
    """窗口收尾（completed）任务「立即执行一次」提交被确定性拒绝的通知参数
    （评审 P1：保持 completed 状态，但创建者必须能看到失败）。

    与 PausedParameters 同构（task_id/reason_label），另带 session_title/
    event_kind 供 Web Push 模板（与 NeedsActionParameters 同模式）。"""
    session_title: str = Field(min_length=1, max_length=80)
    event_kind: Literal['manual_rejected']
    task_name: str = Field(min_length=1, max_length=80)
    task_id: str = Field(min_length=1, max_length=64)
    reason_label: str = Field(min_length=1, max_length=120)
    notify_rule_id: str | None = Field(default=None, min_length=1, max_length=128)
    notify_target_id: str | None = Field(default=None, min_length=1, max_length=128)


class CreditLowParameters(StrictDTO):
    tenant_name: str = Field(min_length=1, max_length=128)
    daily_avg_credits: float = Field(ge=0, le=1e12)
    estimated_days: int = Field(ge=0, le=3650)
    remaining_credits: float = Field(ge=0, le=1e12)


class TenantExpiryParameters(StrictDTO):
    tenant_name: str = Field(min_length=1, max_length=128)
    expire_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    days_left: int = Field(ge=0, le=3660)


class AbuseParameters(StrictDTO):
    tenant_id: str = Field(min_length=1, max_length=64)
    tenant_name: str = Field(min_length=1, max_length=128)
    rule_name: str = Field(min_length=1, max_length=128)
    subject_label: str = Field(min_length=1, max_length=128)
    user_id: str = Field(min_length=1, max_length=128)
    period: Literal['hour', 'day']
    window_start: str = Field(pattern=r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$')
    window_end: str = Field(pattern=r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$')
    window_credits: float = Field(ge=0, le=1e12)
    threshold_credits: float = Field(ge=0, le=1e12)
    observe_mode: bool
    show_tenant: bool = False  # 仅平台管理员投递时置 True（租户管理员即当前租户，无需显示）


class LeadGenReplyIntentParameters(StrictDTO):
    """AI获客：客户回复意向通知（producer=ai_lead_gen，recipient=campaign 属主用户）"""
    campaign_name: str = Field(min_length=1, max_length=128)
    company_name: str = Field(min_length=1, max_length=256)
    contact_name: str = Field(min_length=1, max_length=128)
    contact_email: str = Field(min_length=3, max_length=254)
    intent: Literal['interested', 'info_request', 'refused', 'irrelevant', 'unclear']
    intent_summary: str = Field(min_length=1, max_length=1000)


class LeadGenDailySummaryParameters(StrictDTO):
    """AI获客：每日循环执行汇总通知（design §8）"""
    campaign_name: str = Field(min_length=1, max_length=128)
    summary_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    new_leads: int = Field(ge=0, le=1e6)
    new_contacts: int = Field(ge=0, le=1e6)
    emails_sent: int = Field(ge=0, le=1e6)
    emails_failed: int = Field(ge=0, le=1e6)
    emails_bounced: int = Field(ge=0, le=1e6)
    new_replies: int = Field(ge=0, le=1e6)
    interested_replies: int = Field(ge=0, le=1e6)
    awaiting_review: int = Field(ge=0, le=1e6)


class LeadCapturedParameters(StrictDTO):
    """留资通知事件参数（规则引擎，设计 §5.1）。

    contact_summary 为发布方拼接的完整联系方式串（客户可同时留多种联系方式，
    全量拼接不截断，明文豁免口径见设计 §7）；assignee_user_id 为线索归属员工
    （kf_assignee 接收人展开依据，可空——无归属时仅外发不站内信）。
    """
    lead_id: str = Field(min_length=1, max_length=64)
    contact_method: Literal['phone', 'landline', 'email']
    contact_summary: str = Field(min_length=1, max_length=500)
    contact_name: str = Field(default='', max_length=128)
    # 微信昵称（渠道侧固定标识，便于员工在微信内定位客户）；contact_name 为
    # 对话中提取的姓名，客户口述（如「孙先生」）在外部系统不可检索
    customer_nickname: str = Field(default='', max_length=128)
    demand_summary: str = Field(default='', max_length=1000)
    kf_config_id: str = Field(min_length=1, max_length=64)
    open_kfid: str = Field(default='', max_length=64)
    kf_account_name: str = Field(min_length=1, max_length=128)
    assignee_user_id: str = Field(default='', max_length=64)
    assignee_name: str = Field(default='', max_length=128)
    previous_captured_at: str = Field(default='', max_length=32)


class RunnerLongRunningParameters(StrictDTO):
    runner_id: str = Field(min_length=1, max_length=256)
    tenant_id: str | None = Field(default=None, max_length=128)
    profile_id: str = Field(min_length=1, max_length=128)
    duration_seconds: int = Field(ge=0, le=1_000_000_000)
    load_class: str | None = Field(default=None, max_length=8)


class WechatRpaBindingAlertParameters(StrictDTO):
    """wechat_rpa 绑定告警事件参数（M5，设计 §5.3；2026-12-24 合并单事件）。

    三类告警合并为单事件 wechat_rpa.binding_alert（用户裁决 2026-12-24：租户
    管理员只配一条「微信渠道异常」规则，文案区分三态）。alert_type 为发布侧
    告警类型（connector_offline/account_offline/config_drift）；qr_url 为掉线
    通知附的登录二维码扫码直链（仅 account_offline 且二维码在途时非空，票据
    1h 有效）；expected_account_name 仅漂移态有意义（绑定配置的接管账号昵称）。"""
    bind_id: str = Field(min_length=1, max_length=128)
    alert_type: str = Field(default='', max_length=32)
    account_name: str = Field(default='', max_length=128)
    account_wxid: str = Field(default='', max_length=128)
    detail: str = Field(default='', max_length=200)
    qr_url: str = Field(default='', max_length=500)
    expected_account_name: str = Field(default='', max_length=128)


class WechatRpaDailySummaryParameters(StrictDTO):
    """wechat_rpa 每日总结完成通知参数（简版每日总结，2026-12-25）。

    每租户每日一条（渠道级定时任务聚合）；digest 为发布方拼接的各群首条
    概览摘要（总量截断），failed>0 时正文附失败提示。"""
    summary_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    generated: int = Field(ge=0, le=10000)
    failed: int = Field(ge=0, le=10000)
    digest: str = Field(default='', max_length=1600)


class WecomAccountOfflineParameters(StrictDTO):
    """企微账号掉线推送事件参数（wecom-conversation 设计 §9.3，P77）。
    notify_rule_id 为账号配置选用的规则快照（wecom.account_alert 类型），
    展开阶段按 _expand_task_rule_snapshot 路由到规则下各外发目标；task_title
    为触发检测的目标所属任务标题；affected_task_titles 列同账号下运行中任务
    标题（发布方采集，最多 20 项）。
    """
    task_id: str = Field(min_length=1, max_length=64)
    task_title: str = Field(min_length=1, max_length=100)
    device_name: str = Field(default='', max_length=128)
    wecom_account_id: str = Field(min_length=1, max_length=64)
    wecom_account_name: str = Field(default='', max_length=128)
    reason_code: str = Field(min_length=1, max_length=64)
    affected_task_titles: list[Annotated[str, StringConstraints(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=20)
    notify_rule_id: str = Field(min_length=1, max_length=128)


# 企微监控读取失败码 → 掉线推送原因文案 key（单一事实源，wecom_conversation
# account_alerts 复用）；不在映射内的原因（本地库/版本/提交拒绝等）不属于
# 本期掉线类，渲染回落通用 key，是否推送由 account_alerts.alert_category 决定。
WECOM_ACCOUNT_OFFLINE_REASONS = {
    'WECOM_NOT_FOUND': 'wecom_not_running',
    'NOT_LOGGED_IN': 'not_logged_in',
    'IDENTITY_UNCONFIRMED': 'account_changed',
    'DEVICE_OFFLINE': 'device_offline',
    'LOCAL_DEVICE_OFFLINE': 'device_offline',
    'DEVICE_UNAVAILABLE': 'device_unavailable',
    'LOCAL_DEVICE_NOT_READY': 'device_unavailable',
}


def wecom_account_reason_key(reason_code):
    return WECOM_ACCOUNT_OFFLINE_REASONS.get(reason_code, 'generic')


def wecom_account_alert_link(message):
    """wecom.account_offline 的任务详情绝对链接（外发渠道用，设计 §9.3）。

    仅配置了 app.public_base_url 时生成；未配置返回 None 不附链接，不影响
    投递（与 scheduled_result_link 同口径，不抛错）。"""
    if message.get('event_type') != 'wecom.account_offline':
        return None
    from src.config.settings import settings
    base = (getattr(settings.app, 'public_base_url', '') or '').strip().rstrip('/')
    task_id = (message.get('parameters') or {}).get('task_id')
    tenant_id = message.get('tenant_id')
    if not base or not task_id or not tenant_id:
        return None
    from urllib.parse import quote
    return (base + '/t/' + quote(str(tenant_id), safe='')
            + '/wecom-agent/proxy?task=' + quote(str(task_id), safe=''))


@dataclass(frozen=True)
class EventDefinition:
    template_key: str
    parameter_model: type[StrictDTO]
    resource_type: str


class EventRegistry:
    def __init__(self):
        self.definitions={}

    def register(self, event_type, definition):
        if event_type in self.definitions:
            raise ValueError('NOTIFICATION_EVENT_ALREADY_REGISTERED')
        self.definitions[event_type]=definition

    def validate(self, event_type, parameters, resource_ref):
        definition=self.definitions.get(event_type)
        batch = resource_ref.get('type') == 'weixin_summary_batch'
        if definition is None or (resource_ref.get('type') != definition.resource_type and not (
                batch and event_type in ('task.completed', 'task.failed'))):
            raise ValueError('NOTIFICATION_EVENT_UNSUPPORTED')
        if bool(parameters.get('weixin_batch_status')) != batch:
            raise ValueError('NOTIFICATION_EVENT_UNSUPPORTED')
        if not isinstance(resource_ref.get('id'), str) or not 1<=len(resource_ref['id'])<=256:
            raise ValueError('NOTIFICATION_RESOURCE_INVALID')
        return definition,definition.parameter_model.model_validate(parameters).model_dump()


EVENTS=EventRegistry()

LEADGEN_INTENT_LABELS = {
    'interested': '有意向',
    'info_request': '索取资料',
    'refused': '婉拒',
    'irrelevant': '无关',
    'unclear': '待确认',
}

EVENTS.register('task.completed',EventDefinition('runner_terminal',TerminalParameters,'runner_result'))
EVENTS.register('task.failed',EventDefinition('runner_terminal',TerminalParameters,'runner_result'))
EVENTS.register('task.waiting_input',EventDefinition('runner_waiting_input',WaitingInputParameters,'runner_waiting'))
EVENTS.register('task.paused',EventDefinition('task_paused',PausedParameters,'scheduled_task'))
EVENTS.register('task.needs_action',EventDefinition('task_needs_action',NeedsActionParameters,'runner_waiting'))
EVENTS.register('task.manual_rejected',EventDefinition('task_manual_rejected',ManualRejectedParameters,'scheduled_task'))
EVENTS.register('notification.test',EventDefinition('notification_test',TestParameters,'notification_test'))
EVENTS.register('billing.credit_low',EventDefinition('billing_credit_low',CreditLowParameters,'tenant_credit'))
EVENTS.register('billing.tenant_expiry',EventDefinition('billing_tenant_expiry',TenantExpiryParameters,'tenant_profile'))
EVENTS.register('abuse.rule_triggered',EventDefinition('abuse_rule_triggered',AbuseParameters,'abuse_event'))
EVENTS.register('leadgen.reply_intent',EventDefinition('leadgen_reply_intent',LeadGenReplyIntentParameters,'leadgen_campaign'))
EVENTS.register('leadgen.daily_summary',EventDefinition('leadgen_daily_summary',LeadGenDailySummaryParameters,'leadgen_campaign'))
EVENTS.register('lead.captured',EventDefinition('lead_captured',LeadCapturedParameters,'lead_capture_lead'))
EVENTS.register('runner.long_running',EventDefinition('runner_long_running',RunnerLongRunningParameters,'runner_alert'))
# wechat_rpa 绑定告警（M5，设计 §5.3）：单事件承载三类告警（2026-12-24 用户裁决
# 合并——连接器离线/账号掉线/登录账号不符，租户只配一条「微信渠道异常」规则，
# 文案按 alert_type 区分；漂移期间监控与自动回复已暂停）
EVENTS.register('wechat_rpa.binding_alert',EventDefinition('wechat_rpa_binding_alert',WechatRpaBindingAlertParameters,'wechat_rpa_binding'))
# wechat_rpa 每日总结完成通知（简版每日总结，2026-12-25）：每租户每日一条，
# 结果本体落 bs_wechat_rpa_daily_summaries，通知携各群首条概览摘要
EVENTS.register('wechat_rpa.daily_summary',EventDefinition('wechat_rpa_daily_summary',WechatRpaDailySummaryParameters,'wechat_rpa_daily_summary'))
# 企微账号掉线推送（wecom-conversation 设计 §9.3，P77）：wecom.account_alert
# 规则专用类型的唯一事件；规则类型本身不进 EVENTS、不参与事件级自动匹配，
# 由账号配置经参数快照 notify_rule_id 走 _expand_task_rule_snapshot 路由。
EVENTS.register('wecom.account_offline',EventDefinition('wecom_account_offline',WecomAccountOfflineParameters,'wecom_account_alert'))


def _non_work_time_note(now=None, locale=None):
    """非工作时间提示（设计 §5.1：沿用旧通知侧按服务器时间判断的口径，
    迁入模板渲染；渲染时刻即站内信读取/投递执行时刻）。"""
    from datetime import datetime
    now = now or datetime.now()
    if now.weekday() < 5 and 9 <= now.hour < 18:
        return ''
    return t('notifications.non_work_time_note', locale=locale)


def weixin_batch_text(parameters, locale=None):
    state = parameters.get('weixin_batch_status')
    if state:
        # 渲染期翻译（i18n 设计 §5.1）：状态码映射 outcome key 后经 t() 取文案
        outcome = {'succeeded': 'completed', 'partial': 'partial', 'failed': 'failed'}[state]
        return parameters['task_name'], t(f'notifications.outcome.{outcome}', locale=locale)
    return None


def render_inbox_text(event_type, parameters, locale=None):
    """站内信标题与正文按事件模板渲染；仅做纯文本插值，参数已过严格模型。

    locale 缺省回落 get_locale()（HTTP 链路）；无 HTTP 上下文（后台展开
    渲染）由调用方经 message['_locale'] 显式传入（i18n 设计 §5.1 L5）。"""
    if batch := weixin_batch_text(parameters, locale):
        return batch
    if event_type in ('task.completed', 'task.failed'):
        # 终态文案按来源区分（评审 P2）：scheduled 生产者必带 task_id，
        # 普通聊天终态不带——不把聊天完成显示成"定时任务"（取代远程 d30901b4
        # 的简化分支：chat 终态退回会话标题，scheduled 终态用任务名）。
        outcome_key = ('notifications.outcome.completed'
                       if parameters['event_kind'] == 'completed'
                       else 'notifications.outcome.failed')
        outcome = t(outcome_key, locale=locale)
        if parameters.get('task_id'):
            body = t('notifications.task_terminal.scheduled_body', locale=locale,
                     task_name=parameters.get('task_name') or parameters['session_title'],
                     outcome=outcome)
            if parameters.get('daily_report_date'):
                body += t('notifications.task_terminal.daily_report_line', locale=locale,
                          date=parameters['daily_report_date'],
                          summary=parameters.get('daily_report_summary')
                          or t('notifications.task_terminal.see_daily_report', locale=locale))
                if parameters.get('daily_report_missing'):
                    body += t('notifications.task_terminal.daily_report_missing_suffix',
                              locale=locale, missing=parameters['daily_report_missing'])
                if parameters.get('daily_report_link'):
                    body += t('notifications.task_terminal.daily_report_link_line',
                              locale=locale, link=parameters['daily_report_link'])
            return t('notifications.task_terminal.scheduled_title', locale=locale), body
        name = parameters.get('task_name') or parameters['session_title']
        summary = parameters.get('recovery_summary') or ''
        return (t('notifications.task_terminal.chat_title', locale=locale),
                t('notifications.task_terminal.chat_body', locale=locale,
                  name=name, outcome=outcome, summary=summary))
    if event_type == 'task.manual_rejected':
        return (t('notifications.manual_rejected.title', locale=locale),
                t('notifications.manual_rejected.body', locale=locale,
                  task_name=parameters['task_name'], reason=parameters['reason_label']))
    if event_type == 'task.waiting_input':
        return (t('notifications.waiting_input.title', locale=locale),
                t('notifications.waiting_input.body', locale=locale,
                  session_title=parameters['session_title'],
                  question_title=parameters['question_title']))
    if event_type == 'task.paused':
        return (t('notifications.paused.title', locale=locale),
                t('notifications.paused.body', locale=locale,
                  task_name=parameters['task_name'], reason=parameters['reason_label']))
    if event_type == 'task.needs_action':
        return (t('notifications.needs_action.title', locale=locale),
                t('notifications.needs_action.body', locale=locale,
                  task_name=parameters['task_name'],
                  action_label=parameters['action_label']))
    if event_type == 'billing.credit_low':
        return (t('notifications.billing_credit_low.title', locale=locale),
                t('notifications.billing_credit_low.body', locale=locale,
                  tenant_name=parameters['tenant_name'],
                  daily_avg=f'{parameters["daily_avg_credits"]:.1f}',
                  remaining=f'{parameters["remaining_credits"]:.1f}',
                  days=parameters['estimated_days']))
    if event_type == 'billing.tenant_expiry':
        return (t('notifications.billing_tenant_expiry.title', locale=locale),
                t('notifications.billing_tenant_expiry.body', locale=locale,
                  tenant_name=parameters['tenant_name'],
                  expire_date=parameters['expire_date'],
                  days_left=parameters['days_left']))
    if event_type == 'abuse.rule_triggered':
        mode = (t('notifications.abuse.observe_mode_suffix', locale=locale)
                if parameters.get('observe_mode') else '')
        # .get 兜底：存量通知的 parameters 缺少新增字段时不让渲染整体失败
        tenant_prefix = (t('notifications.abuse.tenant_prefix', locale=locale,
                           tenant_name=parameters['tenant_name'])
                         if parameters.get('show_tenant') else '')
        window_start, window_end = parameters.get('window_start') or '', parameters.get('window_end') or ''
        window_txt = (t('notifications.abuse.window_suffix', locale=locale,
                        start=window_start, end=window_end)
                      if window_start and window_end else '')
        return (t('notifications.abuse.title', locale=locale),
                t('notifications.abuse.body', locale=locale,
                  tenant_prefix=tenant_prefix, rule_name=parameters['rule_name'],
                  mode=mode, subject_label=parameters['subject_label'],
                  window=window_txt,
                  window_credits=f'{parameters["window_credits"]:.1f}',
                  threshold_credits=f'{parameters["threshold_credits"]:.1f}'))
    if event_type == 'leadgen.reply_intent':
        # 渲染期翻译（i18n 设计 §5.1）：已知 code 走目录，未知 code 回落原值
        # （LEADGEN_INTENT_LABELS 保留作已知 code 白名单）
        intent = parameters['intent']
        intent_label = (t(f'notifications.leadgen_intent.{intent}', locale=locale)
                        if intent in LEADGEN_INTENT_LABELS else intent)
        return (t('notifications.leadgen_reply_intent.title', locale=locale),
                t('notifications.leadgen_reply_intent.body', locale=locale,
                  campaign_name=parameters['campaign_name'],
                  company_name=parameters['company_name'],
                  contact_name=parameters['contact_name'],
                  contact_email=parameters['contact_email'],
                  intent_label=intent_label,
                  intent_summary=parameters['intent_summary']))
    if event_type == 'leadgen.daily_summary':
        p = parameters
        lines = [
            t('notifications.leadgen_daily_summary.line1', locale=locale,
              campaign_name=p['campaign_name'], summary_date=p['summary_date']),
            t('notifications.leadgen_daily_summary.line2', locale=locale,
              new_leads=p['new_leads'], new_contacts=p['new_contacts']),
            t('notifications.leadgen_daily_summary.line3', locale=locale,
              emails_sent=p['emails_sent'], emails_failed=p['emails_failed'],
              emails_bounced=p['emails_bounced']),
            t('notifications.leadgen_daily_summary.line4', locale=locale,
              new_replies=p['new_replies'], interested_replies=p['interested_replies']),
        ]
        if p['awaiting_review'] > 0:
            lines.append(t('notifications.leadgen_daily_summary.awaiting', locale=locale,
                           awaiting_review=p['awaiting_review']))
        return (t('notifications.leadgen_daily_summary.title', locale=locale), ''.join(lines))
    if event_type == 'lead.captured':
        # 优先显示微信昵称（外部可检索的固定标识），对话中提取的姓名作兜底
        name = (parameters.get('customer_nickname') or parameters.get('contact_name')
                or t('notifications.lead_captured.unnamed', locale=locale))
        demand = (parameters.get('demand_summary')
                  or t('notifications.lead_captured.no_demand', locale=locale))
        body = t('notifications.lead_captured.body', locale=locale, name=name,
                 contact_summary=parameters['contact_summary'],
                 kf_account_name=parameters['kf_account_name'], demand=demand)
        if parameters.get('previous_captured_at'):
            body += t('notifications.lead_captured.previous_suffix', locale=locale,
                      previous_captured_at=parameters['previous_captured_at'])
        body += _non_work_time_note(locale=locale)
        return (t('notifications.lead_captured.title', locale=locale), body)
    if event_type == 'wechat_rpa.binding_alert':
        # wechat_rpa 绑定告警（M5 + 2026-12-24 合并单事件）：文案按 alert_type
        # 选既有模板（连接器离线/账号掉线/登录账号不符），站内信与外发共用。
        # account_name 缺失回落 bind_id（与 wecom.account_offline 同口径）；漂移
        # 态 expected_account_name = 绑定配置的接管账号昵称，文案双名对比。
        prefix = {
            'connector_offline': 'wechat_rpa_connector_offline',
            'account_offline': 'wechat_rpa_account_offline',
            'config_drift': 'wechat_rpa_config_drift',
        }.get(parameters.get('alert_type') or '', 'wechat_rpa_connector_offline')
        account = (parameters.get('account_name')
                   or parameters.get('account_wxid')
                   or parameters['bind_id'])
        body = t(f'notifications.{prefix}.body', locale=locale,
                 account=account,
                 expected=parameters.get('expected_account_name') or account,
                 detail=parameters.get('detail')
                 or t(f'notifications.{prefix}.no_detail', locale=locale))
        if parameters.get('qr_url'):
            # 账号掉线附登录二维码直链（连接器掉线期持续上报，1h 票据有效）
            body += '\n' + t('notifications.wechat_rpa_account_offline.qr_line',
                             locale=locale, url=parameters['qr_url'])
        return (t(f'notifications.{prefix}.title', locale=locale), body)
    if event_type == 'wechat_rpa.daily_summary':
        # wechat_rpa 每日总结完成（简版，2026-12-25）：站内信与外发共用；
        # digest 为发布方拼接的各群首条概览摘要（原文附后，不进翻译模板）
        body = t('notifications.wechat_rpa_daily_summary.body', locale=locale,
                 date=parameters['summary_date'], generated=parameters['generated'])
        if parameters.get('failed'):
            body += '\n' + t('notifications.wechat_rpa_daily_summary.failed_suffix',
                             locale=locale, failed=parameters['failed'])
        if parameters.get('digest'):
            body += '\n' + parameters['digest']
        return (t('notifications.wechat_rpa_daily_summary.title', locale=locale), body)
    if event_type == 'wecom.account_offline':
        # 掉线推送（设计 §9.3）：站内信与外发共用同一文本；原因与恢复指引
        # 与页面 wecom.proxy.recovery.causes 同一套说辞，未知原因码回落通用
        # key。账号显示名缺失由发布方留空，这里回落账号 ID（设备名发布方
        # 已兜底设备 ID，不再二次处理）。
        reason_key = wecom_account_reason_key(parameters['reason_code'])
        account = (parameters.get('wecom_account_name') or parameters['wecom_account_id'])
        tasks = parameters.get('affected_task_titles') or [parameters['task_title']]
        body = t('notifications.wecom_account_offline.body', locale=locale,
                 device=parameters.get('device_name') or '',
                 account=account,
                 reason=t(f'notifications.wecom_account_offline.reason.{reason_key}',
                          locale=locale),
                 count=len(tasks),
                 tasks='、'.join(tasks),
                 guide=t(f'notifications.wecom_account_offline.guide.{reason_key}',
                         locale=locale))
        return (t('notifications.wecom_account_offline.title', locale=locale), body)
    raise ValueError('NOTIFICATION_EVENT_UNSUPPORTED')


def render_message_text(event_type, parameters, locale=None):
    """外发渠道统一文本（标题, 正文）；测试事件也走此渲染。"""
    if event_type == 'notification.test':
        return (t('notifications.test.title', locale=locale),
                t('notifications.test.body', locale=locale))
    if event_type == 'runner.long_running':
        minutes = parameters['duration_seconds'] // 60
        # 2026-11-13 重工具服务化 §9：池路由退役，不再区分负载池归属。
        tenant_label = (parameters.get('tenant_id')
                        or t('notifications.runner_long_running.tenant_none', locale=locale))
        return (t('notifications.runner_long_running.title', locale=locale),
                t('notifications.runner_long_running.body', locale=locale,
                  runner_id=parameters['runner_id'], tenant_label=tenant_label,
                  profile_id=parameters['profile_id'], minutes=minutes))
    return render_inbox_text(event_type, parameters, locale)


def runner_alert_detail_link(message):
    if message.get('event_type') != 'runner.long_running':
        return None
    from urllib.parse import quote
    from src.config.settings import settings
    base = (getattr(settings.app, 'public_base_url', '') or '').strip().rstrip('/')
    runner_id = (message.get('parameters') or {}).get('runner_id')
    if not base or not runner_id:
        return None
    return base + '/portal/runner-alerts?runner_id=' + quote(str(runner_id), safe='')


def scheduled_result_link(message):
    """scheduled 终态通知的「查看本次执行结果」绝对链接（设计 §15.5）。

    - 仅 scheduled 终态（task.completed/failed 且 parameters 带 task_id——
      scheduled 生产者必带，普通聊天终态不带）生成链接；聊天终态返回 None
      不误导到任务页；
    - 分享映射由通知展开事务预备并随 message 传入；补建失败时回落旧
      /notification 定位符，不阻塞投递。未配置 app.public_base_url 时不拼假地址。
    """
    if message.get('event_type') not in ('task.completed', 'task.failed'):
        return None
    parameters = message.get('parameters')
    if not isinstance(parameters, dict) or not parameters.get('task_id'):
        return None
    from urllib.parse import quote
    from src.config.settings import settings
    base = (getattr(settings.app, 'public_base_url', '') or '').strip().rstrip('/')
    if not base:
        _log_public_base_url_gap()
        return None
    share_key = message.get('_task_result_share_key')
    if share_key:
        return base + '/share/task-result/' + quote(str(share_key), safe='')
    ref = str(message.get('notification_ref') or '')
    if not ref:
        return None
    path = f'/notification?ref={quote(ref, safe="")}'
    tenant_id = message.get('tenant_id')
    if tenant_id:
        path += f'&tenant={quote(str(tenant_id), safe="")}'
    return base + path


# public_base_url 配置缺口只告警一次（每次外发渲染都打日志会刷屏；nit 修正）
_public_base_url_gap_logged = False


def _log_public_base_url_gap():
    global _public_base_url_gap_logged
    if _public_base_url_gap_logged:
        return
    _public_base_url_gap_logged = True
    from loguru import logger
    logger.warning('后端日志：app.public_base_url 未配置，完成/失败通知外发不带'
                   '「查看本次执行结果」链接（通知本身仍投递；配置后新事件生效）')


def publish_in_tx(cursor, *, subject, producer, event_type, event_key, resource_ref, parameters,
                  occurred_at, accepted_at, expires_at, category='task',priority=0,
                  policy_key='accepted_before_enabled',registry=EVENTS):
    """Only trusted producers invoke this; the caller owns the authoritative transaction."""
    definition,parameters=registry.validate(event_type,parameters,resource_ref)
    if (not producer or len(producer)>128 or not event_key or len(event_key)>512
            or not subject.user_id or expires_at<=occurred_at
            or (policy_key=='accepted_before_enabled' and accepted_at is None)):
        raise ValueError('NOTIFICATION_INTENT_INVALID')
    identifier,ref='notification_'+uuid.uuid4().hex,uuid.uuid4().hex
    cursor.execute('''INSERT INTO notification_messages
        (notification_id,notification_ref,schema_version,producer,event_type,event_key,
         scope_key,tenant_id,recipient_user_id,resource_ref,template_key,template_version,
         parameters_encrypted,occurred_at,accepted_at,expires_at,category,priority,policy_key)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,1,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(scope_key,recipient_user_id,producer,event_key) DO NOTHING
        RETURNING notification_ref''',
        (identifier,ref,SCHEMA_VERSION,producer,event_type,event_key,subject.scope_key,
         subject.tenant_id,subject.user_id,json.dumps(resource_ref),definition.template_key,
         protected(parameters),occurred_at,accepted_at,expires_at,category,priority,policy_key))
    created=cursor.fetchone()
    if created:
        return created['notification_ref']
    cursor.execute('''SELECT notification_ref FROM notification_messages
        WHERE scope_key=%s AND recipient_user_id=%s AND producer=%s AND event_key=%s''',
        (subject.scope_key,subject.user_id,producer,event_key))
    return cursor.fetchone()['notification_ref']


def publish_event_in_tx(cursor, *, producer, event_type, event_key, tenant_id, resource_ref,
                        parameters, occurred_at, accepted_at, expires_at, category='task',
                        priority=0, policy_key=RULE_EVENT_POLICY_KEY, registry=EVENTS):
    """事件级消息发布（规则引擎，设计 §2/§5）：只提交"发生了什么"，接收人与
    外发由展开阶段按租户通知规则决定（recipient_user_id 为 NULL）。

    幂等：完整唯一约束含 recipient 列，NULL 互不相等，改命中部分唯一索引
    notification_event_identity(scope_key,producer,event_key) WHERE recipient_user_id IS NULL。
    仅租户 scope（事件必然归属具体租户）。"""
    definition,parameters=registry.validate(event_type,parameters,resource_ref)
    if (not producer or len(producer)>128 or not event_key or len(event_key)>512
            or not tenant_id or expires_at<=occurred_at):
        raise ValueError('NOTIFICATION_INTENT_INVALID')
    identifier,ref='notification_'+uuid.uuid4().hex,uuid.uuid4().hex
    scope_key='tenant:'+tenant_id
    cursor.execute('''INSERT INTO notification_messages
        (notification_id,notification_ref,schema_version,producer,event_type,event_key,
         scope_key,tenant_id,recipient_user_id,resource_ref,template_key,template_version,
         parameters_encrypted,occurred_at,accepted_at,expires_at,category,priority,policy_key)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s::jsonb,%s,1,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(scope_key,producer,event_key) WHERE recipient_user_id IS NULL DO NOTHING
        RETURNING notification_ref''',
        (identifier,ref,SCHEMA_VERSION,producer,event_type,event_key,scope_key,tenant_id,
         json.dumps(resource_ref),definition.template_key,
         protected(parameters),occurred_at,accepted_at,expires_at,category,priority,policy_key))
    created=cursor.fetchone()
    if created:
        return created['notification_ref']
    cursor.execute('''SELECT notification_ref FROM notification_messages
        WHERE scope_key=%s AND recipient_user_id IS NULL AND producer=%s AND event_key=%s''',
        (scope_key,producer,event_key))
    return cursor.fetchone()['notification_ref']
