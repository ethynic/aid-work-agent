"""Tenant outbound group-robot webhook adapters (feishu/dingtalk/wecom).

共用基类：pinned HTTPS（域名白名单 + 公网地址解析校验，复用 web_push 出站防护）、
SendResult 规范化（限流 -> retryable，URL 失效 -> target_invalid）。
安全约定：机器人安全设置使用「自定义关键词」，外发文本统一带【AI通知】前缀命中。
"""
import hashlib
import http.client
import json

from .contracts import AdapterCapabilities, NotificationError, SendResult
from .web_push import PinnedHTTPSConnection, endpoint_parts, public_addresses


def _json_object(raw):
    try:
        data = json.loads(raw or b'{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


class ImWebhookAdapterBase:
    channel = 'im_webhook'
    capabilities = AdapterCapabilities(payload_limit=4096)
    text_limit_bytes = 4096
    provider_hosts: tuple = ()

    def __init__(self, timeout_seconds=10):
        self.timeout_seconds = timeout_seconds

    def available(self):
        return bool(self.provider_hosts)

    def validate_target(self, configuration):
        from .contracts import ImWebhookConfiguration
        dto = ImWebhookConfiguration.model_validate(configuration)
        self._parts(dto.webhook_url)
        public_addresses(self._parts(dto.webhook_url).hostname)
        return hashlib.sha256(dto.webhook_url.encode()).hexdigest()

    def _parts(self, url):
        return endpoint_parts(url, list(self.provider_hosts))

    def render(self, message, target):
        from src.core.i18n import t
        from .events import render_message_text, runner_alert_detail_link, scheduled_result_link
        # 渲染语言随消息注入的 _locale（expand 阶段按接收人语言链解析，
        # i18n 设计 §5.1 L5）；缺省回落 get_locale()（HTTP 链路）
        locale = message.get('_locale')
        title, body = render_message_text(message['event_type'], message['parameters'],
                                          locale=locale)
        text = t('notifications.webhook.prefix', locale=locale) + f'{title}\n{body}'
        # scheduled 终态附免登录结果链接；旧通知回填失败时仍用登录定位符。
        link = scheduled_result_link(message)
        if message['parameters'].get('weixin_batch_status') and not link:
            raise ValueError('WEIXIN_SUMMARY_PUBLIC_URL_REQUIRED')
        if link:
            text += '\n' + t('notifications.email.result_link', locale=locale, link=link)
        alert_link = runner_alert_detail_link(message)
        if message['event_type'] == 'runner.long_running' and not alert_link:
            raise ValueError('RUNNER_ALERT_PUBLIC_URL_REQUIRED')
        if alert_link:
            text += '\n' + t('notifications.webhook.alert_detail_link', locale=locale,
                             alert_link=alert_link)
        payload = {'schema_version': 1, 'notification_ref': message['notification_ref'], 'text': text}
        if summary := message.get('_weixin_batch_summary'):
            # Feishu text messages interpret literal <at> tags; summaries are plain text.
            summary = summary.replace('<', '＜')
            suffix = '\n' + t('notifications.webhook.weixin_summary_excerpt', locale=locale)
            payload['text'] = self._with_summary(payload, summary, suffix)
        return payload

    def _with_summary(self, payload, summary, suffix):
        prefix = payload['text'] + '\n\n'

        def fits(text):
            return (len(text.encode('utf-8')) <= self.text_limit_bytes
                    and len(json.dumps({**payload, 'text': text}, ensure_ascii=False).encode('utf-8'))
                    <= self.capabilities.payload_limit)

        if fits(prefix + summary):
            return prefix + summary
        low, high = 0, len(summary)
        while low < high:
            mid = (low + high + 1) // 2
            if fits(prefix + summary[:mid] + suffix):
                low = mid
            else:
                high = mid - 1
        excerpt = summary[:low].rstrip()
        return prefix + excerpt + suffix if excerpt else payload['text']

    def _request_body(self, text):
        raise NotImplementedError

    def _interpret(self, raw):
        raise NotImplementedError

    def send(self, configuration, payload, ttl):
        connection = None
        try:
            parts = self._parts(configuration['webhook_url'])
            address = public_addresses(parts.hostname)[0]
            body = json.dumps(self._request_body(payload['text']), ensure_ascii=False).encode()
            connection = PinnedHTTPSConnection(parts.hostname, address, self.timeout_seconds)
            path = parts.path + ('?' + parts.query if parts.query else '')
            connection.request('POST', path, body, {'Content-Type': 'application/json'})
            response = connection.getresponse()
            status = response.status
            raw = response.read(65536)
            if status in (200, 201, 202):
                return self._interpret(raw)
            if status in (404, 410):
                return SendResult('target_invalid', 'webhook_gone')
            if status == 429 or status >= 500:
                return SendResult('retryable', 'rate_limited' if status == 429 else 'provider_unavailable')
            return SendResult('permanent_failure', 'provider_rejected')
        except NotificationError:
            return SendResult('permanent_failure', 'endpoint_forbidden')
        except (OSError, TimeoutError, http.client.HTTPException):
            return SendResult('retryable', 'transport_unavailable')
        except Exception:
            return SendResult('permanent_failure', 'provider_configuration')
        finally:
            if connection is not None:
                connection.close()


class FeishuBotAdapter(ImWebhookAdapterBase):
    provider = 'feishu_bot'
    provider_hosts = ('open.feishu.cn',)

    def _request_body(self, text):
        return {'msg_type': 'text', 'content': {'text': text}}

    def _interpret(self, raw):
        data = _json_object(raw)
        code = data.get('code', data.get('StatusCode')) if data else None
        if code == 0:
            return SendResult('accepted')
        # 关键词不命中、机器人被移除等均为配置类失败，不重试。
        return SendResult('permanent_failure', 'provider_rejected')


class DingtalkBotAdapter(ImWebhookAdapterBase):
    provider = 'dingtalk_bot'
    provider_hosts = ('oapi.dingtalk.com',)

    def _request_body(self, text):
        return {'msgtype': 'text', 'text': {'content': text}}

    def _interpret(self, raw):
        data = _json_object(raw)
        errcode = data.get('errcode') if data else None
        if errcode == 0:
            return SendResult('accepted')
        if errcode in (130101, 130102):
            return SendResult('retryable', 'rate_limited')
        return SendResult('permanent_failure', 'provider_rejected')


class WecomBotAdapter(ImWebhookAdapterBase):
    provider = 'wecom_bot'
    text_limit_bytes = 2048
    provider_hosts = ('qyapi.weixin.qq.com',)

    def _request_body(self, text):
        return {'msgtype': 'text', 'text': {'content': text}}

    def _interpret(self, raw):
        data = _json_object(raw)
        errcode = data.get('errcode') if data else None
        if errcode == 0:
            return SendResult('accepted')
        if errcode == 93000:
            return SendResult('target_invalid', 'webhook_invalid')
        if errcode == 45009:
            return SendResult('retryable', 'rate_limited')
        return SendResult('permanent_failure', 'provider_rejected')
