/**
 * 企微代理任务 API（/api/wecom-proxy-tasks 前缀，代理任务契约 §2/§3/§4）。
 *
 * 字段以后端投影实际返回为准（proxy_api.py / proxy_tasks.py）：
 * - 列表 = 任务行 + active_target_count + 运行信息聚合（last_checked_at/
 *   latest_seen_msg_id/idle_read_count/credit_cost/last_error，P7 评审补充）；
 * - 详情 = 配置 + targets + batches（批次分页 batch_offset/batch_limit，
 *   batches_has_more 按取到条数==limit 判定）；
 * - stop 响应额外带 stop_settled（本次是否立即落 stopped）。
 * 失败抛 WecomProxyApiError（含 code/status/field_errors），页面按码映射可读文案。
 */

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/wecom-proxy-tasks`

import { getTenantScopedKey } from './tenantStorage'
import { credentialGet } from '@/platform/credentialStore'
import i18n from '@/i18n'

function getAuthHeaders(): Record<string, string> {
  const path = window.location.pathname
  let tokenKey: string
  if (path.startsWith('/t/')) {
    tokenKey = getTenantScopedKey('saas_token')
  } else {
    tokenKey = 'saas_token'
  }
  const token = credentialGet(tokenKey)
  const headers: Record<string, string> = {}
  if (token) headers['Authorization'] = `Bearer ${token}`
  const match = path.match(/^\/t\/([^/]+)/)
  if (match) headers['X-Tenant-Id'] = match[1]
  headers['Content-Type'] = 'application/json'
  return headers
}

/** 失败错误（沿 WeixinApiError 模式：页面需要按 code 区分提示文案）。 */
export class WecomProxyApiError extends Error {
  code: string
  status: number
  fieldErrors: string[]

  constructor(message: string, code: string, status: number, fieldErrors: string[] = []) {
    super(message)
    this.name = 'WecomProxyApiError'
    this.code = code
    this.status = status
    this.fieldErrors = fieldErrors
  }
}

/** 后端统一返回 {success:true, data:{...}}；此处解包 data，失败抛带码错误。 */
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method,
    headers: getAuthHeaders(),
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const value = await response.json().catch(() => ({}))
  if (!response.ok || value.success === false) {
    throw new WecomProxyApiError(
      value.error || i18n.global.t('wecom.proxy.errors.requestFailed', { status: response.status }),
      value.code || '',
      response.status,
      Array.isArray(value.field_errors) ? value.field_errors : [],
    )
  }
  return (value.data ?? {}) as T
}

// --- 类型定义（与 proxy_tasks.py 投影一致） ---

export type ProxyTaskStatus = 'stopped' | 'running' | 'deleted'
export type ProxyTargetStatus = 'active' | 'halted' | 'removed'
export type ProxyRecoveryMode = 'probe' | 'rebaseline'

export interface ProxyMonitorRetry {
  reason: string
  category: 'client_env' | 'permission' | 'cursor_invalid'
  next_retry_at: string | null
  attempt: number
  scope: 'group' | 'session' | 'task'
}

export interface WecomProxyTask {
  id: number
  tenant_id: string
  user_id: string
  profile_id: string
  instance_id: string | null
  device_id: string
  wecom_account_id: string
  self_user_id: string
  title: string
  agent_id: string
  instruction: string
  opening_message?: string | null
  has_started?: boolean
  status: ProxyTaskStatus
  stop_requested: boolean
  revision: number
  /** 属主显示名（管理员全租户只读视图标注；普通用户即本人） */
  owner_name?: string | null
  created_at: string
  updated_at: string
  deleted_at: string | null
  /** 仅列表投影返回：active 状态目标数 */
  active_target_count?: number
  /** 仅列表投影返回：active 目标最近一次监控读落库时间 */
  last_checked_at?: string | null
  /** 仅列表投影返回：active 目标观测的最新消息位置 */
  latest_seen_msg_id?: number | null
  /** 仅列表投影返回：空闲读取轮次合计（监控无候选推游标累加） */
  idle_read_count?: number
  /** 仅列表投影返回：批次回答积分合计 */
  credit_cost?: number
  /** 仅列表投影返回：最近错误（目标 halted_reason 或最近批次 cli_error，取时间最新） */
  last_error?: string | null
  monitor_retry?: ProxyMonitorRetry | null
  /** 仅详情投影返回 */
  device_name?: string | null
  /** 已归档的本账号本人显示名称，仅详情投影返回 */
  wecom_account_name?: string | null
  /** 仅详情投影返回 */
  targets?: WecomProxyTarget[]
  /** 仅详情投影返回（按 batch_offset/batch_limit 分页） */
  batches?: WecomProxyBatch[]
  /** 仅详情投影返回：是否还有更多批次 */
  batches_has_more?: boolean
  /** 仅停止响应返回：本次是否立即落 stopped */
  stop_settled?: boolean
}

export interface WecomProxyTarget {
  id: number
  tenant_id: string
  user_id: string
  task_id: number
  session: string
  conversation_name?: string | null
  web_session_id: string | null
  source_generation: string | null
  /** wb1 游标；null = 尚未建基线（首次启动时建立） */
  wb1_cursor: string | null
  /** initial = 创建初选；edit_join_read = 停止后编辑加入（已记水位） */
  baseline_origin: string | null
  processed_position: number | null
  latest_seen_msg_id: number | null
  /** 空闲读取轮次（监控无候选推游标时累加；P7 评审补充） */
  idle_read_count: number
  status: ProxyTargetStatus
  startable?: boolean
  opening_send_status?: 'pending' | 'sending' | 'succeeded' | 'failed' | 'unknown' | 'unconfirmed' | 'cancelled' | null
  opening_send_error?: string | null
  opening_send_invocation_id?: string | null
  halted_reason: string | null
  monitor_retry?: ProxyMonitorRetry | null
  recovery_actions?: ProxyRecoveryMode[]
  halted_at: string | null
  created_at: string
  updated_at: string
}

export interface WecomProxyBatch {
  id: number
  task_id: number
  session: string
  conversation_name?: string | null
  batch_end_msg_id: number | null
  agent_id: string | null
  web_session_id: string | null
  runner_id: string | null
  status: string
  end_json: ProxyBatchEndJson | null
  send_results?: Array<{ invocation_id: string; receipt_id?: string; status: 'sent' | 'not_sent'; evidence?: string; text?: string | null }>
  /** 仅投影该批回复已引用的原消息，不包含其他运行快照内容 */
  inbound_messages?: Array<{ msg_id: number; sender_name: string | null; text: string | null }>
  cli_error: string | null
  retry_count: number
  /** 本批回答积分累计（核定落库跨重试累加；P7 评审补充） */
  credit_cost: number
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
}

/** 批次结束 JSON v1（契约 §5；页面据此展示，不虚构字段）。 */
export interface ProxyBatchEndJson {
  schema_version?: number
  batch_id?: string
  task_id?: string
  session?: string
  runner_id?: string
  batch_end_msg_id?: number
  needs_reply?: boolean
  replies?: ProxyBatchReply[]
  unanswered?: ProxyBatchUnanswered[]
  [key: string]: unknown
}

export interface ProxyBatchReply {
  inbound_msg_ids?: number[]
  text?: string
  invocation_id?: string
  receipt_id?: string
  verification?: string
  verification_detail?: { method?: string; message_id?: number; source_generation?: string }
  [key: string]: unknown
}

export interface ProxyBatchUnanswered {
  msg_id?: number
  reason?: string
  cli_error?: { code?: string; invocation_id?: string }
  [key: string]: unknown
}

/** 企微账号掉线推送配置（GET/PUT /{task_id}/account_alert 的 data.account_alert）。 */
export interface ProxyAccountAlertRuleTarget {
  target_id: string
  channel: string
  provider: string
  binding_version: number
  configuration_display?: string
}

export interface ProxyAccountAlert {
  device_id: string
  wecom_account_id: string
  /** null 表示不推送 */
  notification_rule_id: string | null
  /** 规则已删除/停用/类型不符/无生效目标时为 null */
  rule: {
    rule_id: string
    name: string
    targets: ProxyAccountAlertRuleTarget[]
  } | null
  /** ISO 时间，最近一次掉线推送；null = 本轮掉线尚未推送 */
  alerted_at: string | null
  /** 原始错误码，如 NOT_LOGGED_IN */
  alerted_reason: string | null
}

// --- 错误码 → locale key（沿后端错误码清单；服务端 message 缺省时按码取词） ---
// 文案在渲染/取词时经 i18n.global.t 翻译，key 清单见 i18n/locales/*/wecom.ts 的 proxy.errors 分区

export const PROXY_ERROR_KEYS: Record<string, string> = {
  PROXY_CLIENT_UPGRADE: 'wecom.proxy.errors.clientUpgrade',
  PROXY_CAPABILITY_MISSING: 'wecom.proxy.errors.capabilityMissing',
  DEVICE_UNAVAILABLE: 'wecom.proxy.errors.deviceUnavailable',
  DEVICE_OFFLINE: 'wecom.proxy.errors.deviceOffline',
  PROXY_DEVICE_MISMATCH: 'wecom.proxy.errors.deviceMismatch',
  AGENT_NOT_ALLOWED: 'wecom.proxy.errors.agentNotAllowed',
  PROXY_NOT_READY: 'wecom.proxy.errors.notReady',
  CONFIG_CHECK_FAILED: 'wecom.proxy.errors.configCheckFailed',
  PROXY_SESSION_OWNED: 'wecom.proxy.errors.sessionOwned',
  PROXY_ACCOUNT_MISMATCH: 'wecom.proxy.errors.accountMismatch',
  PROXY_STATE_CONFLICT: 'wecom.proxy.errors.stateConflict',
  PROXY_TASK_DELETED: 'wecom.proxy.errors.taskDeleted',
  PROXY_ALREADY_DELETED: 'wecom.proxy.errors.taskDeleted',
  PROXY_NOT_FOUND: 'wecom.proxy.errors.notFound',
  PROXY_SESSION_INVALID: 'wecom.proxy.errors.sessionInvalid',
  PROXY_NO_TARGETS: 'wecom.proxy.errors.noTargets',
  PROXY_BASELINE_MISSING: 'wecom.proxy.errors.baselineMissing',
  PROXY_BATCH_OCCUPIED: 'wecom.proxy.errors.batchOccupied',
  PROXY_RECOVERY_UNAVAILABLE: 'wecom.proxy.errors.recoveryUnavailable',
  PROXY_BATCH_STATE_INVALID: 'wecom.proxy.errors.batchStateInvalid',
  PROXY_BACKLOG_TOO_LARGE: 'wecom.proxy.errors.backlogTooLarge',
  PROXY_CURSOR_MISSING: 'wecom.proxy.errors.cursorMissing',
  PROXY_READ_INVALID: 'wecom.proxy.errors.readInvalid',
  PROXY_READ_FAILED: 'wecom.proxy.errors.readFailed',
  PROXY_ALERT_RULE_UNAVAILABLE: 'wecom.proxy.errors.alertRuleUnavailable',
  VALIDATION_FAILED: 'wecom.proxy.errors.validationFailed',
  UNAUTHORIZED: 'wecom.proxy.errors.unauthorized',
}

/** 旧入口保留服务端具体提示，恢复入口优先展示已映射的本地化文案。 */
export function proxyErrorText(error: unknown, preferLocalized = false): string {
  const t = i18n.global.t
  if (error instanceof WecomProxyApiError) {
    const key = Object.prototype.hasOwnProperty.call(PROXY_ERROR_KEYS, error.code) ? PROXY_ERROR_KEYS[error.code] : undefined
    if (preferLocalized && key) return t(key)
    if (error.message) return error.message
    if (key) return t(key)
    return t('wecom.proxy.errors.operationFailed', { detail: error.code || error.status || t('wecom.proxy.errors.unknownError') })
  }
  return error instanceof Error ? error.message : String(error)
}

// --- API 封装（七路由） ---

export interface ProxyTaskCreateInput {
  title: string
  instruction: string
  agent_id: string
  sessions: string[]
  profile_id?: string
  instance_id?: string
  opening_message?: string
}

export interface ProxyTaskEditInput {
  title?: string
  instruction?: string
  add_sessions?: string[]
  remove_sessions?: string[]
  opening_message?: string | null
}

export interface ProxyTaskListOptions {
  includeDeleted?: boolean
  limit?: number
  offset?: number
}

export function listProxyTasks(options: ProxyTaskListOptions = {}): Promise<{ tasks: WecomProxyTask[] }> {
  const query = new URLSearchParams()
  if (options.includeDeleted) query.set('include_deleted', 'true')
  if (options.limit) query.set('limit', String(options.limit))
  if (options.offset) query.set('offset', String(options.offset))
  return request('GET', query.size ? `?${query}` : '')
}

export function getProxyTask(taskId: number, options: { batchOffset?: number; batchLimit?: number } = {}): Promise<{ task: WecomProxyTask }> {
  const query = new URLSearchParams()
  if (options.batchLimit) query.set('batch_limit', String(options.batchLimit))
  if (options.batchOffset) query.set('batch_offset', String(options.batchOffset))
  return request('GET', `/${taskId}${query.size ? `?${query}` : ''}`)
}

export function createProxyTask(input: ProxyTaskCreateInput): Promise<{ task: WecomProxyTask }> {
  return request('POST', '', input)
}

export function editProxyTask(taskId: number, input: ProxyTaskEditInput): Promise<{ task: WecomProxyTask }> {
  return request('PUT', `/${taskId}`, input)
}

export function deleteProxyTask(taskId: number): Promise<{ task: WecomProxyTask }> {
  return request('DELETE', `/${taskId}`)
}

export function startProxyTask(taskId: number): Promise<{ task: WecomProxyTask }> {
  return request('POST', `/${taskId}/start`)
}

export function recoverProxyTarget(taskId: number, targetId: number, mode?: ProxyRecoveryMode): Promise<{ target: WecomProxyTarget }> {
  return request('POST', `/${taskId}/targets/${targetId}/recover`, mode ? { mode } : undefined)
}

export function stopProxyTask(taskId: number): Promise<{ task: WecomProxyTask }> {
  return request('POST', `/${taskId}/stop`)
}

/** 读取任务固定企微账号的掉线推送配置（账号维度配置，不属于任务编辑，运行中可改）。 */
export function getProxyAccountAlert(taskId: number): Promise<{ account_alert: ProxyAccountAlert }> {
  return request('GET', `/${taskId}/account_alert`)
}

/** 设置或清除掉线推送配置；notificationRuleId 传 null 即清除。 */
export function setProxyAccountAlert(taskId: number, notificationRuleId: string | null): Promise<{ account_alert: ProxyAccountAlert }> {
  return request('PUT', `/${taskId}/account_alert`, { notification_rule_id: notificationRuleId })
}
