/**
 * SaaS 领域枚举值定义
 *
 * 与后端 src/saas/models/enums.py 保持同步。
 * 修改枚举值时需要同时修改两处。
 *
 * 显示值本地化口径（B13，2026-12-02）：映射表只存 `labelKey`（locale key），
 * 渲染处经 `$t()` / `i18n.global.t` 取词（key 清单见 i18n/locales 下 misc.ts 的
 * `enums` 分区）；未知枚举值原样返回（业务数据不翻译）。
 */

/** i18n 全局实例（组合式函数外安全可用，参照 notifications/api.ts 先例） */
import i18n from '@/i18n'

/** 租户状态 */
export enum TenantStatus {
  ACTIVE = 'active',
  SUSPENDED = 'suspended',
  DEACTIVATED = 'deactivated',
}

/** 租户状态工具函数 */
export const TenantStatusMap = {
  [TenantStatus.ACTIVE]: { labelKey: 'enums.tenantStatus.active', color: 'green' },
  [TenantStatus.SUSPENDED]: { labelKey: 'enums.tenantStatus.suspended', color: 'red' },
  [TenantStatus.DEACTIVATED]: { labelKey: 'enums.tenantStatus.deactivated', color: 'gray' },
} as const;

/** 租户类型（real=真实租户，test=测试/演示租户） */
export enum TenantType {
  REAL = 'real',
  TEST = 'test',
}

export const TenantTypeMap = {
  [TenantType.REAL]: { labelKey: 'enums.tenantType.real', color: 'green' },
  [TenantType.TEST]: { labelKey: 'enums.tenantType.test', color: 'gray' },
} as const;

/** 用户来源 */
export enum UserSource {
  WECOM_KF = 'wecom_kf',
  WEB_C = 'web_c',
}

export const UserSourceMap = {
  [UserSource.WECOM_KF]: { labelKey: 'enums.userSource.wecomKf', color: 'blue' },
  [UserSource.WEB_C]: { labelKey: 'enums.userSource.webC', color: 'info' },
} as const;

/**
 * 获取用户来源显示信息（NULL 显示为"内部用户"；未知值原样返回）
 */
export function getUserSourceInfo(source: string | null | undefined): { label: string; color: string } {
  const t = i18n.global.t
  if (!source) return { label: t('enums.internalUser'), color: 'gray' };
  const info = (UserSourceMap as Record<string, { labelKey: string; color: string }>)[source];
  return info ? { label: t(info.labelKey), color: info.color } : { label: source, color: 'gray' };
}

/**
 * 根据状态值获取显示标签
 * @param status 状态值（数字或字符串）
 * @param statusMap 状态映射表（值含 labelKey）
 */
export function getStatusLabel<T extends string | number>(
  status: T,
  statusMap: Record<string | number, { labelKey: string }>
): string {
  const info = statusMap[status];
  return info ? i18n.global.t(info.labelKey) : i18n.global.t('enums.unknown');
}

/** chat_records.source_type 枚举（与后端 ChatRecordSourceType 同步） */
export enum ChatRecordSourceType {
  CHAT = 'chat',
  WEB_C = 'web_c',
  WECOM = 'wecom',
  WECOM_KF = 'wecom_kf',
  DINGTALK = 'dingtalk',
  FEISHU = 'feishu',
  WECHAT_RPA = 'wechat_rpa',
  WECHAT_RPA_TRIGGER = 'wechat_rpa_trigger',
  WECHAT_RPA_AUDIT = 'wechat_rpa_audit',
  REPORT_PERSONAL = 'report_personal',
  REPORT_TEAM = 'report_team',
  REPORT_PERSONAL_WEEKLY = 'report_personal_weekly',
  REPORT_TEAM_WEEKLY = 'report_team_weekly',
  REPORT_PERSONAL_MONTHLY = 'report_personal_monthly',
  REPORT_TEAM_MONTHLY = 'report_team_monthly',
}

export const ChatRecordSourceTypeMap: Record<string, { labelKey: string; color: string }> = {
  [ChatRecordSourceType.CHAT]: { labelKey: 'enums.sourceType.chat', color: 'blue' },
  [ChatRecordSourceType.WEB_C]: { labelKey: 'enums.sourceType.webC', color: 'info' },
  [ChatRecordSourceType.WECOM]: { labelKey: 'enums.sourceType.wecom', color: 'green' },
  [ChatRecordSourceType.WECOM_KF]: { labelKey: 'enums.sourceType.wecomKf', color: 'green' },
  [ChatRecordSourceType.DINGTALK]: { labelKey: 'enums.sourceType.dingtalk', color: 'blue' },
  [ChatRecordSourceType.FEISHU]: { labelKey: 'enums.sourceType.feishu', color: 'blue' },
  [ChatRecordSourceType.WECHAT_RPA]: { labelKey: 'enums.sourceType.wechatRpa', color: 'green' },
  [ChatRecordSourceType.WECHAT_RPA_TRIGGER]: { labelKey: 'enums.sourceType.wechatRpaTrigger', color: 'orange' },
  [ChatRecordSourceType.WECHAT_RPA_AUDIT]: { labelKey: 'enums.sourceType.wechatRpaAudit', color: 'grey' },
  [ChatRecordSourceType.REPORT_PERSONAL]: { labelKey: 'enums.sourceType.reportPersonal', color: 'orange' },
  [ChatRecordSourceType.REPORT_TEAM]: { labelKey: 'enums.sourceType.reportTeam', color: 'orange' },
  [ChatRecordSourceType.REPORT_PERSONAL_WEEKLY]: { labelKey: 'enums.sourceType.reportPersonalWeekly', color: 'orange' },
  [ChatRecordSourceType.REPORT_TEAM_WEEKLY]: { labelKey: 'enums.sourceType.reportTeamWeekly', color: 'orange' },
  [ChatRecordSourceType.REPORT_PERSONAL_MONTHLY]: { labelKey: 'enums.sourceType.reportPersonalMonthly', color: 'orange' },
  [ChatRecordSourceType.REPORT_TEAM_MONTHLY]: { labelKey: 'enums.sourceType.reportTeamMonthly', color: 'orange' },
};

/** 判断 source_type 是否为报告类 */
export function isReportSourceType(source: string | null | undefined): boolean {
  if (!source) return false;
  return source.startsWith('report_');
}

/** 获取 source_type 显示信息（未知值原样返回） */
export function getChatRecordSourceTypeInfo(source: string | null | undefined): { label: string; color: string } {
  const t = i18n.global.t;
  if (!source) return { label: t('enums.unknown'), color: 'gray' };
  const info = ChatRecordSourceTypeMap[source];
  return info ? { label: t(info.labelKey), color: info.color } : { label: source, color: 'gray' };
}

// ============================================================================
// 用户行为审计日志枚举（与后端 src/saas/models/enums.py 同步）
//
// Phase 1 仅定义（登录/登出/改密/渠道绑定等事件已在后端入库），
// 行为日志查询页面为 Phase 4，届时在页面中消费这些枚举。
// 详见 docs/system/user-behavior-audit-log-design.md §4
// ============================================================================

/** 行为类型（user_behavior_logs.action） */
export enum BehaviorAction {
  LOGIN = 'login',
  LOGIN_FAILED = 'login_failed',
  LOGOUT = 'logout',
  PASSWORD_CHANGE = 'password_change',
  VERIFY_CODE_SENT = 'verify_code_sent',
  PROFILE_UPDATE = 'profile_update',
  CHANNEL_BIND = 'channel_bind',
  CHANNEL_UNBIND = 'channel_unbind',
  CREATE = 'create',
  UPDATE = 'update',
  DELETE = 'delete',
  BATCH_DELETE = 'batch_delete',
  EXPORT = 'export',
  PHONE_VIEW = 'phone_view',
}

export const BehaviorActionMap: Record<string, { labelKey: string; color: string }> = {
  [BehaviorAction.LOGIN]: { labelKey: 'enums.action.login', color: 'green' },
  [BehaviorAction.LOGIN_FAILED]: { labelKey: 'enums.action.loginFailed', color: 'red' },
  [BehaviorAction.LOGOUT]: { labelKey: 'enums.action.logout', color: 'gray' },
  [BehaviorAction.PASSWORD_CHANGE]: { labelKey: 'enums.action.passwordChange', color: 'orange' },
  [BehaviorAction.VERIFY_CODE_SENT]: { labelKey: 'enums.action.verifyCodeSent', color: 'blue' },
  [BehaviorAction.PROFILE_UPDATE]: { labelKey: 'enums.action.profileUpdate', color: 'blue' },
  [BehaviorAction.CHANNEL_BIND]: { labelKey: 'enums.action.channelBind', color: 'green' },
  [BehaviorAction.CHANNEL_UNBIND]: { labelKey: 'enums.action.channelUnbind', color: 'red' },
  [BehaviorAction.CREATE]: { labelKey: 'enums.action.create', color: 'green' },
  [BehaviorAction.UPDATE]: { labelKey: 'enums.action.update', color: 'orange' },
  [BehaviorAction.DELETE]: { labelKey: 'enums.action.delete', color: 'red' },
  [BehaviorAction.BATCH_DELETE]: { labelKey: 'enums.action.batchDelete', color: 'red' },
  [BehaviorAction.EXPORT]: { labelKey: 'enums.action.export', color: 'blue' },
  [BehaviorAction.PHONE_VIEW]: { labelKey: 'enums.action.phoneView', color: 'blue' },
};

/** 请求入口（user_behavior_logs.entry） */
export enum BehaviorEntry {
  WEB = 'web',           // web 前端发起
  API = 'api',           // 脚本/第三方直接调 API
  CHANNEL = 'channel',   // 渠道回调（无用户侧 IP/UA）
}

export const BehaviorEntryMap: Record<string, { labelKey: string; color: string }> = {
  [BehaviorEntry.WEB]: { labelKey: 'enums.entry.web', color: 'blue' },
  [BehaviorEntry.API]: { labelKey: 'enums.entry.api', color: 'gray' },
  [BehaviorEntry.CHANNEL]: { labelKey: 'enums.entry.channel', color: 'orange' },
};

/** 资源类型（user_behavior_logs.resource_type） */
export enum BehaviorResourceType {
  TENANT = 'tenant',
  TENANT_USER = 'tenant_user',
  SUBAGENT = 'subagent',
  PROMPT = 'prompt',
  SESSION = 'session',
  KNOWLEDGE_DOC = 'knowledge_doc',
  CONFIG = 'config',
  BILLING = 'billing',
  ACCOUNT = 'account',
  ACTIVATION_CODE = 'activation_code',
  CLIENT_BINDING = 'client_binding',
  CHANNEL_ACCOUNT = 'channel_account',
  EXTERNAL_CUSTOMER = 'external_customer',
  REPLY_STYLE = 'reply_style',
  SKILL = 'skill',
  ERROR_LOG = 'error_log',
  KNOWLEDGE_SHARE = 'knowledge_share',
  KNOWLEDGE_CATEGORY = 'knowledge_category',
}

export const BehaviorResourceTypeMap: Record<string, { labelKey: string }> = {
  [BehaviorResourceType.TENANT]: { labelKey: 'enums.resourceType.tenant' },
  [BehaviorResourceType.TENANT_USER]: { labelKey: 'enums.resourceType.tenantUser' },
  [BehaviorResourceType.SUBAGENT]: { labelKey: 'enums.resourceType.subagent' },
  [BehaviorResourceType.PROMPT]: { labelKey: 'enums.resourceType.prompt' },
  [BehaviorResourceType.SESSION]: { labelKey: 'enums.resourceType.session' },
  [BehaviorResourceType.KNOWLEDGE_DOC]: { labelKey: 'enums.resourceType.knowledgeDoc' },
  [BehaviorResourceType.CONFIG]: { labelKey: 'enums.resourceType.config' },
  [BehaviorResourceType.BILLING]: { labelKey: 'enums.resourceType.billing' },
  [BehaviorResourceType.ACCOUNT]: { labelKey: 'enums.resourceType.account' },
  [BehaviorResourceType.ACTIVATION_CODE]: { labelKey: 'enums.resourceType.activationCode' },
  [BehaviorResourceType.CLIENT_BINDING]: { labelKey: 'enums.resourceType.clientBinding' },
  [BehaviorResourceType.CHANNEL_ACCOUNT]: { labelKey: 'enums.resourceType.channelAccount' },
  [BehaviorResourceType.EXTERNAL_CUSTOMER]: { labelKey: 'enums.resourceType.externalCustomer' },
  [BehaviorResourceType.REPLY_STYLE]: { labelKey: 'enums.resourceType.replyStyle' },
  [BehaviorResourceType.SKILL]: { labelKey: 'enums.resourceType.skill' },
  [BehaviorResourceType.ERROR_LOG]: { labelKey: 'enums.resourceType.errorLog' },
  [BehaviorResourceType.KNOWLEDGE_SHARE]: { labelKey: 'enums.resourceType.knowledgeShare' },
  [BehaviorResourceType.KNOWLEDGE_CATEGORY]: { labelKey: 'enums.resourceType.knowledgeCategory' },
};

/** 粗分设备类型（user_behavior_logs.device_type） */
export enum BehaviorDeviceType {
  PC = 'pc',
  MOBILE = 'mobile',
  TABLET = 'tablet',
  UNKNOWN = 'unknown',
}

export const BehaviorDeviceTypeMap: Record<string, { labelKey: string }> = {
  [BehaviorDeviceType.PC]: { labelKey: 'enums.deviceType.pc' },
  [BehaviorDeviceType.MOBILE]: { labelKey: 'enums.deviceType.mobile' },
  [BehaviorDeviceType.TABLET]: { labelKey: 'enums.deviceType.tablet' },
  [BehaviorDeviceType.UNKNOWN]: { labelKey: 'enums.deviceType.unknown' },
};

/**
 * BaseBadge intent 与 statusMap color 的映射。
 * BaseBadge intent: primary | success | warning | danger | info | neutral
 */
export function colorToBadgeIntent(color: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  switch (color) {
    case 'green': return 'success'
    case 'red': return 'danger'
    case 'orange':
    case 'yellow': return 'warning'
    case 'blue': return 'info'
    case 'gray': return 'neutral'
    default: return 'neutral'
  }
}

/**
 * API 错误响应 error_code 枚举（与后端 src/saas/models/enums.py ErrorCode 同步维护；
 * 本地化文案映射见 i18n/errorCodes.ts，展示优先按 code 取文案、无映射用后端 error 原文）
 */
export const API_ERROR_CODES = [
  // 认证/权限
  'auth_expired',
  'unauthorized',
  'forbidden',
  // 租户/计费
  'tenant_suspended',
  'insufficient_credit',
  // 通用
  'not_found',
  'invalid_params',
  'rate_limited',
  'internal_error',
  // 文件
  'file_too_large',
  'document_too_large',
  'document_ingest_in_progress',
  'document_duplicate_exists',
  'upload_failed',
  'download_failed',
] as const

export type ApiErrorCode = (typeof API_ERROR_CODES)[number]

// 数字员工身份模式（与后端 src/saas/models/enums.py AgentIdentityMode 同步；
// SKILL.md frontmatter identity_mode 声明，工具层门禁按此分流）
export enum AgentIdentityMode {
  /** 代理归属员工：售前咨询，以归属员工手机号委托登录登记访客留资 */
  ASSIGNEE_PROXY = 'assignee_proxy',
  /** 访客本人：AI系统助手，访客短信验证后以本人身份操作 */
  VISITOR_SELF = 'visitor_self',
}
