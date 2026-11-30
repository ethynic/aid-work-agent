"""企微应用身份绑定（长任务企微应用通知 Phase 1，设计 §4.1）。

- OAuth 主路径：/wecom/bind/url 生成授权链接（state 入 Redis 防 CSRF，TTL 5 分钟，
  绑定发起用户、回调一次性消费）→ /wecom/bind/callback 用 code 换 userid → 可见范围校验 → 落库。
- 手机号兜底：/wecom/bind/suggest 只读预填；/wecom/bind/confirm 服务端按登录用户
  手机号重新核实后才落库，不信任前端传的 userid。
- 解绑：DELETE /wecom/bind 清空 wecom_userid 并撤销既有 wecom_app target。

通知应用凭据租户自备（五轮：租户级配置改造，2026-11-13）：绑定相关端点按
subject 租户解析连接中心渠道配置 wecom_app_notify（corp_id/agentid/secret），
未配置租户 503；redirect_uri 保留平台全局（站点域名，非租户凭据）。

出站走 pinned HTTPS（域名白名单 + 公网地址校验，复用 web_push 防护），固定
qyapi.weixin.qq.com；secret/access_token 不落日志。target 登记（Phase 3，
设计 §4.3）：绑定落库成功后由服务端登记 channel='wecom_app' target，幂等
upsert；登记失败不影响绑定落库本身，结果在响应与日志可见。
"""
import http.client
import json
import re
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from loguru import logger

from src.core.cache_utils import CacheKeys, get_cached, set_cached, delete_cached
from src.notifications.contracts import (NotificationError, PreferenceRequest, Subject,
                                         WecomAppTargetRegistration, WecomBindConfirm)
from src.notifications.service import notification_repository
from src.notifications.web_push import PinnedHTTPSConnection, public_addresses

WECOM_API_HOST = 'qyapi.weixin.qq.com'
# 企业微信成员 status：1=已激活；禁用(2)/未激活(4)等均视为不可通知
WECOM_MEMBER_STATUS_ACTIVE = 1
# OAuth 授权链接（设计已定）：企业内浏览器跳 oauth2/authorize；PC 走
# open.work.weixin.qq.com 扫码授权页（新窗口打开，手机扫码确认后本窗口
# 重定向回 redirect_uri 完成绑定），不再把链接编码成二维码
_OAUTH_AUTHORIZE_URL = 'https://open.weixin.qq.com/connect/oauth2/authorize'
_OAUTH_QR_URL = 'https://open.work.weixin.qq.com/wwopen/sso/qrConnect'
_STATE_PATTERN = re.compile(r'[0-9a-f]{32}')


class BindStateStore:
    """OAuth state 存取（CacheKeys.WECOM_BIND_STATE）：随机值 + TTL + 一次性消费。"""

    def __init__(self, ttl_seconds=300):
        self.ttl_seconds = ttl_seconds

    def issue(self, user_id, tenant_id):
        """签发 state 并绑定发起用户与发起租户：state 值存 {user_id, tenant_id}，
        回调时校验两者一致（复审 3：平台管理员的 subject 租户由 X-Tenant-Id
        决定，state 必须把发起时的租户上下文一并锁定，否则从租户设置页发起的
        绑定会被登记到 global scope）。"""
        state = uuid.uuid4().hex
        set_cached(CacheKeys.WECOM_BIND_STATE, state,
                   value={'user_id': user_id, 'tenant_id': tenant_id}, ttl=self.ttl_seconds)
        return state

    def consume(self, state, user_id, tenant_id):
        """校验并一次性消费；非法格式/不存在/已消费/过期/发起用户或租户不匹配均拒绝。

        用户或租户不匹配时视为无效但不删除键：state 仍归发起方，本人可继续完成绑定。
        """
        if not state or not _STATE_PATTERN.fullmatch(state):
            return False
        stored = get_cached(CacheKeys.WECOM_BIND_STATE, state)
        if (not isinstance(stored, dict) or stored.get('user_id') != user_id
                or stored.get('tenant_id') != tenant_id):
            return False
        delete_cached(CacheKeys.WECOM_BIND_STATE, state)
        return True


class WecomClient:
    """企微通知应用 API 封装（gettoken / OAuth 换 userid / 通讯录读成员 / 手机号查 userid）。

    通知应用凭据租户自备（连接中心渠道配置 wecom_app_notify，五轮租户级配置
    改造），不复用渠道应用凭据。网络/HTTP/解析失败与 errcode 非零统一返回
    None，由路由映射为业务错误码；日志只含接口名与 errcode，不含 secret/
    access_token。
    """

    def __init__(self, credentials, timeout_seconds=10):
        self.corp_id = credentials.corp_id
        self.agentid = credentials.agentid
        self._secret = credentials.secret
        self.timeout_seconds = timeout_seconds

    def _call(self, name, method, path, body=None):
        connection = None
        try:
            address = public_addresses(WECOM_API_HOST)[0]
            connection = PinnedHTTPSConnection(WECOM_API_HOST, address, self.timeout_seconds)
            payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
            headers = {'Content-Type': 'application/json'} if payload else {}
            connection.request(method, path, payload, headers)
            response = connection.getresponse()
            raw = response.read(65536)
            if response.status != 200:
                logger.warning(f'企微通知应用接口 HTTP {response.status}: {name}')
                return None
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except (OSError, TimeoutError, http.client.HTTPException, ValueError):
            logger.opt(exception=True).error(f'企微通知应用接口调用失败: {name}')
            return None
        finally:
            if connection is not None:
                connection.close()

    def _token(self):
        path = f'/cgi-bin/gettoken?corpid={quote(self.corp_id)}&corpsecret={quote(self._secret)}'
        data = self._call('gettoken', 'GET', path)
        if not data or data.get('errcode') != 0:
            errcode = data.get('errcode') if data else 'N/A'
            logger.warning(f'企微通知应用 gettoken 失败: errcode={errcode}')
            return None
        return data.get('access_token')

    def oauth_userid(self, code):
        """OAuth code 换成员 userid；仅返回 UnionId（成员不在通知应用可见范围）视为失败。"""
        token = self._token()
        if not token:
            return None
        data = self._call('auth/getuserinfo', 'GET',
                          f'/cgi-bin/auth/getuserinfo?access_token={quote(token)}&code={quote(code)}')
        if not data or data.get('errcode') != 0:
            errcode = data.get('errcode') if data else 'N/A'
            logger.warning(f'企微通知应用 getuserinfo 失败: errcode={errcode}')
            return None
        return data.get('userid') or None

    def member(self, userid):
        """读成员（可见范围/在职校验用）；errcode 非零返回 None。"""
        token = self._token()
        if not token:
            return None
        data = self._call('user/get', 'GET',
                          f'/cgi-bin/user/get?access_token={quote(token)}&userid={quote(userid)}')
        if not data or data.get('errcode') != 0:
            errcode = data.get('errcode') if data else 'N/A'
            logger.warning(f'企微通知应用 user/get 失败: errcode={errcode}')
            return None
        return data

    def userid_by_phone(self, mobile):
        """按手机号查成员 userid（官方文档 path/95402：POST /cgi-bin/user/getuserid，
        body {"mobile": ...}，仅查不写）。2026-11-13 E2E 实测修正：旧值
        user/get_userid_by_phone 为杜撰路径，企微返回 HTTP 404。"""
        token = self._token()
        if not token:
            return None
        data = self._call('user/getuserid', 'POST',
                          f'/cgi-bin/user/getuserid?access_token={quote(token)}',
                          body={'mobile': mobile})
        if not data or data.get('errcode') != 0:
            errcode = data.get('errcode') if data else 'N/A'
            logger.warning(f'企微通知应用 user/getuserid 失败: errcode={errcode}')
            return None
        return data.get('userid') or None


def create_bind_router(config=None, repository=None, user_loader=None,
                       state_store=None, wecom_client=None, credentials_source=None):
    """企微绑定路由（无前缀，由 notifications.api.create_router 挂到 /api/notifications 下）。

    credentials_source：tenant_id → 通知应用凭据（WecomAppCredentials）或 None。
    缺省经 repository.registry 的 WecomAppAdapter.credentials_for_tenant 解析
    （租户渠道配置 wecom_app_notify）；wecom_client 注入（测试）时仍以凭据解析
    结果作为可用性 gate。
    """
    from .api import NotificationRoute, resolve_subject
    from src.db.models import UserDB

    if config is None:
        from src.config.settings import settings
        config = settings.notifications
    repository = repository or notification_repository(config)
    if user_loader is None:
        from src.services.auth_service import fresh_web_subject
        user_loader = fresh_web_subject
    state_store = state_store or BindStateStore()

    router = APIRouter(route_class=NotificationRoute)

    def subject(request: Request):
        return resolve_subject(user_loader, request)

    def _credentials_for(tenant_id):
        """按 subject 租户解析通知应用凭据；未配置/凭据不全返回 None。"""
        if credentials_source is not None:
            return credentials_source(tenant_id)
        adapter = repository.registry.get('wecom_app', 'wecom_app')
        resolver = getattr(adapter, 'credentials_for_tenant', None)
        return resolver(tenant_id) if resolver else None

    def _require_app(current):
        """当前租户未配置通知应用（或凭据不全）时拒绝绑定相关操作。"""
        credentials = _credentials_for(current.tenant_id)
        if not credentials:
            raise NotificationError('NOTIFICATION_WECOM_APP_UNAVAILABLE', 503)
        return credentials

    def _wecom_client(credentials):
        """按租户凭据构造企微 API 客户端；测试可注入固定 wecom_client。"""
        return wecom_client if wecom_client is not None else WecomClient(
            credentials, config.timeout_seconds)

    def _redirect_uri():
        # redirect_uri 保留平台全局（站点域名，非租户凭据）：回退 app.public_base_url
        from src.config.settings import settings
        base = settings.app.public_base_url
        return base.rstrip('/') + '/notification/wecom-bind' if base else ''

    def _current_phone(current):
        row = UserDB.get_by_id(current.user_id)
        phone = (row or {}).get('phone')
        if not phone:
            raise NotificationError('NOTIFICATION_BIND_PHONE_REQUIRED')
        return phone

    def _bind(current, userid, client):
        """可见范围校验 + 租户内唯一性校验 + 落库，返回成员姓名。"""
        member = client.member(userid)
        if not member or member.get('status') != WECOM_MEMBER_STATUS_ACTIVE:
            raise NotificationError('NOTIFICATION_BIND_NOT_IN_SCOPE')
        existing = UserDB.get_by_wecom_userid_in_tenant(userid, current.tenant_id)
        if existing and existing['user_id'] != current.user_id:
            raise NotificationError('NOTIFICATION_BIND_TAKEN', 409)
        UserDB.set_wecom_userid(current.user_id, userid)
        return member.get('name') or ''

    def _register_target(current, userid, name, credentials):
        """绑定落库成功后登记 wecom_app 投递目标（Phase 3，设计 §4.1/§4.3）。

        幂等 upsert：复用 repository.register_target 的归属/幂等语义——同用户
        已有 target 时回传当前 binding_version 命中更新分支（重复绑定不变更
        版本），解绑后重绑复活 revoked target；installation_ref 按用户确定
        生成，endpoint 摘要 sha256(wecom_userid) 由 adapter.validate_target
        产出保持唯一性口径。"""
        rows = [item for item in repository.targets(current)
                if item.get('channel') == 'wecom_app']
        # 复审 1：existing 优先 active 行回传版本，避免 B 有 stale revoked 行时
        # expected_binding_version 取错触发 BINDING_CHANGED
        existing = next((item for item in rows if item.get('state') == 'active'),
                        rows[0] if rows else None)
        body = WecomAppTargetRegistration(
            installation_ref='wecom_bind_' + str(current.user_id),
            expected_binding_version=existing['binding_version'] if existing else None,
            configuration={'wecom_userid': userid, 'bound_user_name': name,
                           'tenant_id': current.tenant_id or '', 'binding_app': credentials.app_identity})
        # 四轮回炉（Web Push 回归）：identity_preverified=True 标记本登记由
        # 服务端已核验企微身份（member() 可见范围+active 状态+租户内唯一）的
        # 绑定流程发起，repository 据此对接手/复活非 active 行豁免版本钉扎；
        # Web Push 用户 API 不带此标记，保持版本校验（用户关闭必须被尊重）。
        return repository.register_target(current, body, identity_preverified=True)

    def _bind_and_register(current, userid, credentials, client):
        """落库 + target 登记：登记失败不影响绑定落库本身，结果在响应
        （target_registered 字段）与日志可见。"""
        name = _bind(current, userid, client)
        registered = True
        try:
            _register_target(current, userid, name, credentials)
        except Exception:
            registered = False
            logger.opt(exception=True).warning(
                '企微绑定成功但通知 target 登记失败 user_id={}', current.user_id)
        return {'success': True, 'userid': userid, 'name': name,
                'target_registered': registered}

    @router.get('/wecom/bind/url')
    def wecom_bind_url(current: Subject = Depends(subject)):
        credentials = _require_app(current)
        redirect = _redirect_uri()
        if not redirect:
            raise NotificationError('NOTIFICATION_WECOM_APP_UNAVAILABLE', 503)
        state = state_store.issue(current.user_id, current.tenant_id)
        encoded_redirect = quote(redirect, safe='')
        oauth_url = (f'{_OAUTH_AUTHORIZE_URL}?appid={quote(credentials.corp_id)}'
                     f'&redirect_uri={encoded_redirect}&response_type=code'
                     f'&scope=snsapi_base&state={state}#wechat_redirect')
        qr_url = (f'{_OAUTH_QR_URL}?appid={quote(credentials.corp_id)}'
                  f'&agentid={credentials.agentid}&redirect_uri={encoded_redirect}&state={state}')
        return {'success': True, 'state': state, 'oauth_url': oauth_url, 'qr_url': qr_url}

    @router.get('/wecom/bind/status')
    def wecom_bind_status(current: Subject = Depends(subject)):
        """绑定状态（Phase 4，设计 §4.5 设置页）：应用可用性（按当前 subject
        租户的渠道配置）+ 绑定态 + 姓名快照 + target 状态。不发企微出站请求，
        直接读本地事实。"""
        repository.assert_schema()
        row = UserDB.get_by_id(current.user_id) or {}
        bound = bool(row.get('wecom_userid'))
        profile = (repository.wecom_bind_profile(current) if bound
                   else {'target_state': None, 'name': None})
        target_state = profile.get('target_state')
        if profile.get('needs_phone_verification') and not row.get('phone'):
            target_state = 'invalid'
        return {'app_available': _credentials_for(current.tenant_id) is not None,
                'bound': bound, 'name': profile.get('name'), 'target_state': target_state}

    @router.get('/wecom/bind/callback')
    def wecom_bind_callback(request: Request, current: Subject = Depends(subject)):
        credentials = _require_app(current)
        # state 绑定发起用户与发起租户：与当前登录 subject 不一致按无效 state 拒绝
        # （复审 3：平台管理员的租户由 X-Tenant-Id 决定，带发起租户头才能命中）
        if not state_store.consume(request.query_params.get('state', ''),
                                   current.user_id, current.tenant_id):
            raise NotificationError('NOTIFICATION_BIND_STATE_INVALID')
        client = _wecom_client(credentials)
        userid = client.oauth_userid(request.query_params.get('code', ''))
        if not userid:
            raise NotificationError('NOTIFICATION_BIND_FAILED')
        return _bind_and_register(current, userid, credentials, client)

    @router.get('/wecom/bind/suggest')
    def wecom_bind_suggest(current: Subject = Depends(subject)):
        wecom_client_for_tenant = _wecom_client(_require_app(current))
        userid = wecom_client_for_tenant.userid_by_phone(_current_phone(current))
        if not userid:
            return {'matched': False}
        member = wecom_client_for_tenant.member(userid)
        return {'matched': True, 'userid': userid, 'name': (member or {}).get('name') or ''}

    @router.post('/wecom/bind/confirm')
    def wecom_bind_confirm(body: WecomBindConfirm, current: Subject = Depends(subject)):
        credentials = _require_app(current)
        wecom_client_for_tenant = _wecom_client(credentials)
        # 服务端以登录用户手机号重查核实，不信任前端传的 userid
        server_userid = wecom_client_for_tenant.userid_by_phone(_current_phone(current))
        if not server_userid or server_userid != body.userid:
            raise NotificationError('NOTIFICATION_BIND_MISMATCH')
        return _bind_and_register(current, server_userid, credentials, wecom_client_for_tenant)

    @router.delete('/wecom/bind')
    def wecom_bind_unbind(current: Subject = Depends(subject)):
        repository.assert_schema()
        # 撤销既有 wecom_app target（Phase 3 登记的投递目标；无 target 时跳过）
        for target in repository.targets(current):
            if target.get('channel') == 'wecom_app' and target.get('state') == 'active':
                repository.revoke_target(current, target['target_id'], target['binding_version'])
        UserDB.set_wecom_userid(current.user_id, None)
        repository.set_preference(current, PreferenceRequest(
            category='task', channel='wecom_app', provider='wecom_app', enabled=False))
        return {'success': True}

    return router
