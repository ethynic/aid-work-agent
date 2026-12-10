"""企微应用消息通知 Adapter（长任务企微应用通知 Phase 3，设计 §4.3；五轮：
租户级配置改造，2026-11-13）。

channel=provider='wecom_app'：target 由绑定成功后服务端登记（不走用户提交的
RegisterTarget API），发送走独立通知应用的 textcard 应用消息，touser 为单个
wecom_userid。

**凭据租户自备**：corp_id/agentid/secret 不再来自平台全局配置（原
notifications.wecom_app 节已删除），改为按 target 所属租户读租户渠道配置，
两级回退链（渠道合并 2026-11-15）：① 连接中心「企业微信应用通知」
（channel_type=wecom_app_notify，secret 加密落库）最新一条，存量专用配置
兼容优先；② 企微应用配置（channel_type=wecom）优先「仅通知」，同用途取最新
一条（agent_id→agentid 映射）。实际任务按智能体路由。adapter 仍按 channel
全局单例注册，可用性与发送凭据按租户解析。

- available_for_tenant(tenant_id) / credentials_for_tenant(tenant_id)：
  repository/expand/binding 的租户感知点调用；无 available_for_tenant 语义的
  全局 available() 恒 False（平台无全局通知应用，不带租户上下文的 gate 一律
  fail-closed）。凭据每次实时读库（租户保存配置立即生效；expand/send 的读取
  频度与实际投递量同阶，非每轮轮询热点）；
- access_token 按租户和应用缓存（expires_in 提前 300 秒作废），message/send 返回
  40014/42001 时强制刷新该租户 token 并重试一次。

- 出站复用 web_push 的 PinnedHTTPSConnection/public_addresses：域名白名单固定
  qyapi.weixin.qq.com + 公网地址解析校验，无重定向、无环境代理；
- errcode 分类（设计 §4.3）：0→accepted；40031/43004/81013（userid 不存在/
  无权限/不在可见范围）→target_invalid（由 repository.finish 撤销目标并标记
  绑定失效，引导重新绑定）；42009/45009→retryable 限流；网络/HTTP 5xx→
  retryable 有限重试；其余 errcode→permanent_failure（沿 im_webhook 兜底语义）。
- 文案：title={会话名}相关任务已完成/执行失败；description=任务已执行 {时长}，
  点击查看结果（失败用「已执行 X 后失败」口径；时长取事件参数
  duration_seconds，由触发判定随终态事件带入，缺省/0=未知时旧文案兜底）；
  url={public_base_url}/notification?ref={notification_ref}（ref 解析端点
  Phase 4 接，url 语义与 web push 设计 §5 的 notification_ref 一致；租户消息
  追加 &tenant= 供落地页选租户凭证）。
安全：secret/access_token 仅出现在请求路径，日志只含接口名与 errcode。
"""
import hashlib
import http.client
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

from loguru import logger

from .contracts import AdapterCapabilities, NotificationError, SendResult
from .web_push import PinnedHTTPSConnection, public_addresses

# 企微 textcard 字段字节上限（企业微信 message/send 协议限制）
_TEXTCARD_TITLE_BYTES = 128
_TEXTCARD_DESCRIPTION_BYTES = 512

# userid 服务端来源（OAuth/手机号核实）可信，仅做形态边界校验：非空、
# 无空白与控制字符、长度 ≤64（企微 userid 上限）
_USERID_PATTERN = re.compile(r'[^\s\x00-\x1f]{1,64}', re.ASCII)

# 租户渠道配置类型（连接中心「企业微信应用通知」）；与消息渠道适配器
# channel='wecom_app' 是两个命名空间：target/delivery/偏好全链保持 'wecom_app'
WECOM_APP_NOTIFY_CHANNEL_TYPE = 'wecom_app_notify'


@dataclass(frozen=True)
class WecomAppCredentials:
    """单个租户的通知应用凭据（租户渠道配置解密后；仅服务端内存持有）"""
    tenant_id: str
    corp_id: str
    agentid: int
    secret: str

    @property
    def app_identity(self):
        return f'{self.corp_id}/{self.agentid}'

    @property
    def token_key(self):
        return self.tenant_id, self.app_identity, hashlib.sha256(self.secret.encode()).digest()


def _credentials_from_channel_config(tenant_id, config, agentid_key):
    """从渠道 config 提取通知凭据（corp_id/agentid/secret 全齐才有效；
    agentid_key 区分 wecom_app_notify 的 agentid 与 wecom 的 agent_id）。"""
    config = config or {}
    corp_id = str(config.get('corp_id') or '').strip()
    secret = str(config.get('secret') or '')
    try:
        agentid = int(config.get(agentid_key) or 0)
    except (TypeError, ValueError):
        agentid = 0
    if not (corp_id and agentid and secret):
        return None
    return WecomAppCredentials(tenant_id=str(tenant_id), corp_id=corp_id,
                               agentid=agentid, secret=secret)


def _default_credentials_source(tenant_id):
    """默认绑定凭据优先选择租户通用应用：

    ① 连接中心「企业微信应用通知」channel_type=wecom_app_notify 最新一条
       （存量专用配置兼容优先，字段 agentid）；该条存在但凭据不全时继续回退；
    ② 企业微信通用「仅通知」应用，缺省时取最新的「智能体接入 + 通知」应用
       （字段映射 agent_id→agentid；wecom 类型敏感字段明文存储）；
    ③ 均无有效凭据返回 None。"""
    from src.saas.db.channel_config_db import ChannelConfigDB
    row = ChannelConfigDB.get_by_tenant_and_type_decrypted(
        tenant_id, WECOM_APP_NOTIFY_CHANNEL_TYPE)
    if row:
        credentials = _credentials_from_channel_config(
            tenant_id, row.get('config') or {}, 'agentid')
        if credentials:
            return credentials
    row = ChannelConfigDB.get_latest_wecom_notify_usage_decrypted(tenant_id)
    if not row:
        return None
    return _credentials_from_channel_config(tenant_id, row.get('config') or {}, 'agent_id')


def _json_object(raw):
    try:
        data = json.loads(raw or b'{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _clip(text, limit):
    """utf-8 字节上限内按字符边界截断（避免企微服务端按字节截断撕裂字符）。"""
    raw = text.encode('utf-8')
    if len(raw) <= limit:
        return text
    return raw[:limit].decode('utf-8', errors='ignore')


def _duration_label(seconds, locale=None):
    """秒 → 人类可读时长（5分32秒 / 1小时 / 1小时1分1秒）；非正整数（缺省/
    0=时长未知/类型异常）返回空串由调用方走旧文案兜底。时长单位经 i18n
    目录渲染（i18n 设计 §5.1 L5）。"""
    from src.core.i18n import t
    if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
        return ''
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f'{hours}{t("notifications.duration.hour_unit", locale=locale)}')
    if minutes:
        parts.append(f'{minutes}{t("notifications.duration.minute_unit", locale=locale)}')
    if secs or not parts:
        parts.append(f'{secs}{t("notifications.duration.second_unit", locale=locale)}')
    return ''.join(parts)


class WecomAppAdapter:
    channel = provider = 'wecom_app'
    capabilities = AdapterCapabilities(payload_limit=2048)
    host = 'qyapi.weixin.qq.com'
    # errcode 分类（设计 §4.3 严格映射）
    TOKEN_EXPIRED_ERRCODES = (40014, 42001)
    TARGET_INVALID_ERRCODES = (40031, 43004, 81013)
    RATE_LIMIT_ERRCODES = (42009, 45009)

    def __init__(self, timeout_seconds=10, credentials_source=None):
        self.timeout_seconds = timeout_seconds
        self._credentials_source = credentials_source or _default_credentials_source
        # 应用与凭据版本 -> (access_token, expires_at)
        self._tokens = {}

    def available(self):
        """无平台全局凭据（租户自备配置后的全局判定恒 False）：不带租户
        上下文的 gate 一律不可用；租户感知点必须走 available_for_tenant。"""
        return False

    def available_for_tenant(self, tenant_id):
        """租户在连接中心保存了完整通知凭据（专用通知配置或通知用途的企微应用
        配置，两级回退链）才可用。"""
        return self.credentials_for_tenant(tenant_id) is not None

    def credentials_for_tenant(self, tenant_id):
        """按租户实时解析通知应用凭据（租户保存配置立即生效）；
        未配置/凭据不全/读取失败返回 None（读取失败留痕，按未配置处理）。"""
        tenant_id = str(tenant_id or '').strip()
        if not tenant_id:
            return None
        try:
            return self._credentials_source(tenant_id)
        except Exception:
            # 配置读取失败按未配置处理（不阻断通知主流程）
            logger.opt(exception=True).warning('企微通知应用租户凭据读取失败')
            return None

    def validate_target(self, configuration):
        from .contracts import WecomAppConfiguration
        dto = WecomAppConfiguration.model_validate(configuration)
        if not _USERID_PATTERN.fullmatch(dto.wecom_userid):
            raise NotificationError('NOTIFICATION_INVALID_WECOM_USERID')
        # endpoint 即 wecom_userid（通知应用全局唯一），sha256 摘要与
        # im_webhook/web_push 保持同一唯一性口径
        return hashlib.sha256(dto.wecom_userid.encode()).hexdigest()

    def render(self, message, target):
        from src.core.i18n import t
        # 渲染语言随消息注入的 _locale（expand 阶段按接收人语言链解析，
        # i18n 设计 §5.1 L5）
        locale = message.get('_locale')
        parameters = message.get('parameters') if isinstance(message.get('parameters'), dict) else {}
        title, description = self._textcard_text(message.get('event_type'), parameters, locale)
        return {'schema_version': 1, 'notification_ref': message['notification_ref'],
                'title': _clip(title, _TEXTCARD_TITLE_BYTES),
                'description': _clip(description, _TEXTCARD_DESCRIPTION_BYTES),
                'url': self._notification_url(message),
                'btntxt': t('notifications.wecom_app.view_button', locale=locale)}

    @staticmethod
    def _textcard_text(event_type, parameters, locale=None):
        """渲染任务终态或待答提醒，仅包含会话标题与简要状态。"""
        from src.core.i18n import t
        from .events import weixin_batch_text

        if batch := weixin_batch_text(parameters, locale):
            return batch
        session = (parameters.get('session_title')
                   or t('notifications.app.default_session', locale=locale))
        if event_type == 'task.waiting_input':
            return (t('notifications.app.waiting.title', locale=locale, session=session),
                    t('notifications.app.waiting.body', locale=locale))
        duration = _duration_label(parameters.get('duration_seconds'), locale=locale)
        if event_type == 'task.completed':
            description = (t('notifications.app.completed.body', locale=locale, duration=duration)
                           if duration
                           else t('notifications.app.completed.body_no_duration', locale=locale))
            return (t('notifications.app.completed.title', locale=locale, session=session),
                    description)
        if event_type == 'task.failed':
            if summary := parameters.get('recovery_summary'):
                return (t('notifications.app.failed.title', locale=locale, session=session),
                        summary)
            description = (t('notifications.app.failed.body', locale=locale, duration=duration)
                           if duration
                           else t('notifications.app.failed.body_no_duration', locale=locale))
            return (t('notifications.app.failed.title', locale=locale, session=session),
                    description)
        raise ValueError('NOTIFICATION_EVENT_UNSUPPORTED')

    @staticmethod
    def _notification_url(message):
        """点击回跳（设计 §4.4）：{public_base_url}/notification?ref={ref}；租户
        消息追加 &tenant={tenant_id}（落地页按 tenant 选租户凭证，缺省读平台
        凭证会把租户用户送登录页）。未配置公网域名时无可用落地页，渲染失败留痕。"""
        from src.config.settings import settings
        base = (getattr(settings.app, 'public_base_url', '') or '').strip().rstrip('/')
        ref = str(message.get('notification_ref') or '')
        if not base or not ref:
            raise ValueError('NOTIFICATION_PUBLIC_URL_REQUIRED')
        url = base + '/notification?ref=' + quote(ref, safe='')
        tenant_id = str(message.get('tenant_id') or '').strip()
        if tenant_id:
            url += '&tenant=' + quote(tenant_id, safe='')
        return url

    def _request_body(self, configuration, payload, credentials):
        """message/send textcard 组装：touser 单 userid（设计决策 1，一对一）；
        agentid 取目标租户的通知应用凭据。"""
        return {'touser': configuration['wecom_userid'], 'msgtype': 'textcard',
                'agentid': credentials.agentid,
                'textcard': {'title': payload['title'], 'description': payload['description'],
                             'url': payload['url'], 'btntxt': payload.get('btntxt') or '点击查看'}}

    def _call(self, address, method, path, body=None):
        """body 接受已编码 bytes（message/send 路径）或可序列化对象。"""
        connection = None
        try:
            connection = PinnedHTTPSConnection(self.host, address, self.timeout_seconds)
            if isinstance(body, bytes):
                payload_bytes = body
            elif body is not None:
                payload_bytes = json.dumps(body, ensure_ascii=False).encode()
            else:
                payload_bytes = None
            headers = {'Content-Type': 'application/json'} if payload_bytes else {}
            connection.request(method, path, payload_bytes, headers)
            response = connection.getresponse()
            return response.status, response.read(65536)
        finally:
            if connection is not None:
                connection.close()

    def _access_token(self, address, credentials):
        """按租户和应用缓存 access_token（expires_in 提前 300 秒作废）；获取失败返回
        None。日志只含接口名与 errcode，不含 corpsecret/access_token。"""
        cached = self._tokens.get(credentials.token_key)
        if cached and cached[1] > time.time():
            return cached[0]
        path = (f'/cgi-bin/gettoken?corpid={quote(credentials.corp_id, safe="")}'
                f'&corpsecret={quote(credentials.secret, safe="")}')
        status, raw = self._call(address, 'GET', path)
        data = _json_object(raw) if status == 200 else None
        token = data.get('access_token') if data else None
        if not token:
            logger.warning(f'企微通知应用 gettoken 失败: errcode={data.get("errcode", "N/A") if data else "N/A"}')
            return None
        expires_in = data.get('expires_in')
        self._tokens[credentials.token_key] = (
            token,
            time.time() + (expires_in if isinstance(expires_in, int) and expires_in > 300 else 7200) - 300)
        return token

    def _invalidate_token(self, credentials):
        self._tokens.pop(credentials.token_key, None)

    def _exchange(self, address, credentials, body):
        """取 token 并发一次 message/send；token 过期返回 retryable token_expired
        由 send 刷新后重试一次。"""
        token = self._access_token(address, credentials)
        if not token:
            return SendResult('retryable', 'provider_authentication')
        status, raw = self._call(address, 'POST',
                                 '/cgi-bin/message/send?access_token=' + quote(token, safe=''),
                                 body=body)
        data = _json_object(raw)
        if status in (200, 201, 202):
            errcode = data.get('errcode') if data else None
            if errcode in self.TOKEN_EXPIRED_ERRCODES:
                return SendResult('retryable', 'token_expired')
            return self._interpret(errcode, data)
        if status == 429 or status >= 500:
            return SendResult('retryable', 'rate_limited' if status == 429 else 'provider_unavailable')
        return SendResult('permanent_failure', 'provider_rejected')

    def _interpret(self, errcode, data):
        """message/send errcode → SendResult（设计 §4.3）；非零未知 errcode 按
        im_webhook 兜底语义归配置类失败不重试。"""
        if errcode == 0:
            msgid = data.get('msgid') if data else None
            return SendResult('accepted', provider_id=str(msgid) if msgid is not None else None)
        if errcode in self.TARGET_INVALID_ERRCODES:
            return SendResult('target_invalid', 'wecom_userid_invalid')
        if errcode in self.RATE_LIMIT_ERRCODES:
            return SendResult('retryable', 'rate_limited')
        return SendResult('permanent_failure', 'provider_rejected')

    def send(self, configuration, payload, ttl):
        """发送凭据按 target 配置里的 tenant_id 延迟解析（租户自备）；租户
        无可用凭据（配置已删/不全）按配置类失败不重试。"""
        tenant_id = str((configuration or {}).get('tenant_id') or '').strip()
        credentials = configuration.get('_app_credentials') if configuration else None
        if credentials is None and tenant_id:
            credentials = self.credentials_for_tenant(tenant_id)
        if credentials is None:
            return SendResult('permanent_failure', 'provider_configuration')
        try:
            if phone := configuration.get('_app_lookup_phone'):
                from .wecom_bind import WecomClient

                origin = configuration['_app_origin_credentials']
                userid = configuration['wecom_userid']
                original_userid = WecomClient(origin, self.timeout_seconds).userid_by_phone(phone)
                if original_userid != userid:
                    return SendResult('permanent_failure', 'provider_recipient_unverified')
                if origin.app_identity != credentials.app_identity:
                    selected_userid = WecomClient(credentials, self.timeout_seconds).userid_by_phone(phone)
                    if selected_userid != userid:
                        return SendResult('permanent_failure', 'provider_recipient_unverified')
            address = public_addresses(self.host)[0]
            body = json.dumps(self._request_body(configuration, payload, credentials),
                              ensure_ascii=False).encode()
        except NotificationError:
            return SendResult('permanent_failure', 'endpoint_forbidden')
        except (KeyError, TypeError, ValueError):
            return SendResult('permanent_failure', 'provider_configuration')
        try:
            result = self._exchange(address, credentials, body)
            if result.outcome == 'retryable' and result.error_class == 'token_expired':
                # 40014/42001：token 失效，强制刷新后重试一次（设计 §4.3）
                self._invalidate_token(credentials)
                result = self._exchange(address, credentials, body)
            if configuration.get('_app_not_binding_source') and result.outcome == 'target_invalid':
                return SendResult('permanent_failure', result.error_class)
            return result
        except NotificationError:
            return SendResult('permanent_failure', 'endpoint_forbidden')
        except (OSError, TimeoutError, http.client.HTTPException):
            return SendResult('retryable', 'transport_unavailable')
        except Exception:
            return SendResult('permanent_failure', 'provider_configuration')
