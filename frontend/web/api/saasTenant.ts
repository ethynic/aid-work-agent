/**
 * SaaS 租户管理 API Client
 * 所有 /api/saas/* 调用的统一封装
 * 使用独立的 saas_token（与普通用户 token 分离）
 * 租户前台路由下，saas_token 按 tenant_id 隔离，避免平台管理员多 tab 串号
 */

import { getTenantScopedKey } from './tenantStorage'
import { prepareLogout } from '@/platform/logoutHooks'
import { credentialGet, credentialRemove } from '@/platform/credentialStore'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/saas`

// ==================== 租户公开信息（无需认证） ====================

export async function getTenantPublicInfo(tenantId: string): Promise<{
  success: boolean
  tenant?: {
    tenant_id: string
    company_name: string
    status: string  // 新增
    status_display?: string  // 新增
    logo_url?: string | null  // 租户 Logo 下载 URL，无 Logo 时为 null
  }
  expire_info?: {
    is_expired: boolean
    expire_date: string | null
    days_remaining: number | null
    show_warning: boolean
  }
  message?: string
}> {
  const res = await fetch(`${API_BASE}/auth/tenant/${encodeURIComponent(tenantId)}`)
  if (!res.ok) throw new Error('获取租户信息失败')
  return res.json()
}

// ==================== 认证 ====================

export interface AdminPasswordLoginRequest {
  identifier: string
  password: string
  captcha_code: string
  captcha_id: string
  tenant_id?: string
  required_role?: string
}

export async function adminPasswordLogin(request: AdminPasswordLoginRequest): Promise<{
  success: boolean
  token?: string
  user?: { user_id: string; phone: string; username: string; role: string; must_change_password?: boolean }
  tenant?: { tenant_id: string; company_name: string; plan: string; status: string; expire_at?: string }
  message?: string
  /** 机器可读错误码（设计 §5.2，见 src/saas/models/enums.py ErrorCode） */
  error_code?: string
  expire_warning?: string
}> {
  const res = await fetch(`${API_BASE}/auth/password_login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request)
  })
  if (!res.ok) throw new Error('登录失败')
  return res.json()
}

export async function adminLogout(): Promise<void> {
  // 直接按当前路由清理 localStorage 并通知后端登出
  // 注意：不能调用 useTenantAuth().logout()，因为后者会回调 adminLogout()，形成无限递归
  const path = window.location.pathname
  let tokenKey: string
  let adminKey: string
  let tenantKey: string
  if (import.meta.env.VITE_DESKTOP_TARGET !== 'true' && path.startsWith('/portal')) {
    tokenKey = 'portal_token'
    adminKey = 'portal_admin'
    tenantKey = 'portal_tenant'
  } else if (path.startsWith('/t/')) {
    tokenKey = getTenantScopedKey('saas_token')
    adminKey = getTenantScopedKey('saas_admin')
    tenantKey = getTenantScopedKey('saas_tenant')
  } else {
    tokenKey = 'saas_token'
    adminKey = 'saas_admin'
    tenantKey = 'saas_tenant'
  }

  const token = credentialGet(tokenKey)
  const adminSnapshot = credentialGet(adminKey)
  const tenantSnapshot = credentialGet(tenantKey)
  let cleanup: Awaited<ReturnType<typeof prepareLogout>> | undefined
  let serverSuccess = false
  try {
    cleanup = await prepareLogout()
    if (token) {
      const controller = new AbortController()
      const deadline = setTimeout(() => controller.abort(), 15_000)
      try {
        const response = await fetch(`${API_BASE}/auth/admin_logout`, {
          method: 'POST',
          signal: controller.signal,
          headers: { 'Authorization': `Bearer ${token}`, ...cleanup.headers, ...(window.location.pathname.match(/^\/t\/([^/]+)/)?.[1] ? { 'X-Tenant-Id': window.location.pathname.match(/^\/t\/([^/]+)/)![1] } : {}) }
        })
        serverSuccess = response.ok
      } catch (e) {
        console.warn('admin_logout 调用失败，继续清理本地状态:', e)
      } finally { clearTimeout(deadline) }
    }
  } finally {
    try {
      if (credentialGet(tokenKey) === token && credentialGet(adminKey) === adminSnapshot) await credentialRemove(adminKey)
      if (credentialGet(tokenKey) === token && credentialGet(tenantKey) === tenantSnapshot) await credentialRemove(tenantKey)
      if (credentialGet(tokenKey) === token) await credentialRemove(tokenKey)
    } finally { await cleanup?.complete(serverSuccess) }
  }
}

// ==================== 租户信息 ====================

export async function getTenantInfo(): Promise<any> {
  const res = await fetch(`${API_BASE}/tenants/me`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取租户信息失败')
  return res.json()
}

export async function updateTenantInfo(data: { company_name?: string; contact_name?: string; contact_phone?: string; logo_file_id?: string | null; default_locale?: string | null }): Promise<any> {
  const res = await fetch(`${API_BASE}/tenants/me`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('更新租户信息失败')
  return res.json()
}

// ==================== 计划任务设置（§15：本租户每人活跃任务上限） ====================

export interface TenantSchedulerSettings {
  min_interval_hours: number
  /** 本租户覆盖值（null=未设置，使用全局默认） */
  max_tasks_per_user: number | null
  /** 当前生效值（覆盖值优先，否则配置默认） */
  effective_max_tasks_per_user: number
}

export async function getTenantScheduler(): Promise<TenantSchedulerSettings> {
  const res = await fetch(`${API_BASE}/tenants/me/scheduler`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取计划任务设置失败')
  const data = await res.json()
  return data?.data || { min_interval_hours: 1, max_tasks_per_user: null, effective_max_tasks_per_user: 5 }
}

export async function updateTenantScheduler(maxTasksPerUser: number | null): Promise<{ max_tasks_per_user: number | null }> {
  const res = await fetch(`${API_BASE}/tenants/me/scheduler`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify({ max_tasks_per_user: maxTasksPerUser })
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : '保存失败'
    throw new Error(detail)
  }
  return data?.data || { max_tasks_per_user: null }
}

export async function updateTenantPreferences(showAiBadge: boolean): Promise<{ show_ai_badge: boolean }> {
  const res = await fetch(`${API_BASE}/tenants/me/preferences`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify({ show_ai_badge: showAiBadge })
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : '保存失败'
    throw new Error(detail)
  }
  return data?.data || { show_ai_badge: showAiBadge }
}

/** 平台管理员设置租户「允许修改LLM提供者」开关（tenants.settings.allow_llm_provider_edit） */
export async function setTenantLlmProviderEdit(tenantId: string, allowed: boolean): Promise<{ allow_llm_provider_edit: boolean }> {
  const res = await fetch(`${API_BASE}/tenants/${encodeURIComponent(tenantId)}/llm-provider-edit`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify({ allow_llm_provider_edit: allowed })
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : '保存失败'
    throw new Error(detail)
  }
  return data?.data || { allow_llm_provider_edit: allowed }
}

export async function listTenants(params?: {
  page?: number
  page_size?: number
}): Promise<{ success: boolean; tenants: any[]; total?: number; page?: number; page_size?: number }> {
  const sp = new URLSearchParams()
  if (params?.page) sp.append('page', String(params.page))
  if (params?.page_size) sp.append('page_size', String(params.page_size))
  const qs = sp.toString()
  const url = `${API_BASE}/tenants/list_tenants${qs ? '?' + qs : ''}`
  const res = await fetch(url, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取租户列表失败')
  return res.json()
}

// ==================== 租户管理（平台管理员） ====================

export interface TenantFormData {
  company_name: string
  tenant_code: string
  contact_name?: string
  contact_phone?: string
  initial_admin_name?: string
  initial_admin_phone?: string
  plan?: string
  tenant_type?: string  // real=真实租户（真实金额充值）/ test=测试/演示租户（虚拟充值）
  max_instances?: number
  max_users?: number
  expire_at?: string
  logo_file_id?: string | null
  default_locale?: string | null  // 租户默认 UI 语言（zh-CN/en），null=恢复中文默认；仅编辑模式支持
}

export async function createTenant(data: TenantFormData): Promise<{
  success: boolean
  tenant?: any
  message?: string
  admin_account?: { phone: string; username: string }
  error?: string
  debug?: string
}> {
  const res = await fetch(`${API_BASE}/tenants/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '创建租户失败')
  }
  return result
}

export async function updateTenant(tenantId: string, data: Partial<TenantFormData & { status?: string }>): Promise<{
  success: boolean
  tenant?: any
  message?: string
  admin_account?: { phone: string; username: string }
  error?: string
  debug?: string
}> {
  const res = await fetch(`${API_BASE}/tenants/${encodeURIComponent(tenantId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '更新租户失败')
  }
  return result
}

export async function deleteTenant(tenantId: string): Promise<{ success: boolean; message?: string; error?: string; debug?: string }> {
  const res = await fetch(`${API_BASE}/tenants/${encodeURIComponent(tenantId)}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '删除租户失败')
  }
  return result
}

/**
 * 上传租户 Logo 图片
 * 仅注册图片资产返回 file_id，不立即改租户表；点保存才把 file_id 写入 tenants 表。
 *
 * @param file 图片文件（JPG/PNG/WebP/SVG，≤2MB）
 * @param tenantId 目标租户 ID。管理后台（/portal/*，无 X-Tenant-Id）编辑租户时必传；
 *                 租户前台（/t/:tenant_id/*）由 getSaasAuthHeader 自动带 X-Tenant-Id，可省略
 * @returns { success, file_id, download_url }
 */
export async function uploadTenantLogo(file: File, tenantId?: string): Promise<{
  success: boolean
  file_id?: string
  download_url?: string
  error?: string
  debug?: string
}> {
  const headers = getSaasAuthHeader()
  // 目标租户：显式传入 > getSaasAuthHeader 已带的 X-Tenant-Id（租户前台）
  const targetTenantId = tenantId || headers['X-Tenant-Id']
  if (!targetTenantId) {
    throw new Error('无法确定目标租户，请先保存租户后再上传 Logo')
  }

  const formData = new FormData()
  formData.append('file', file)
  formData.append('tenant_id', targetTenantId)  // 后端兜底通道
  if (!headers['X-Tenant-Id']) {
    headers['X-Tenant-Id'] = targetTenantId
  }
  const res = await fetch(`${API_BASE}/tenants/logo`, {
    method: 'POST',
    headers,
    body: formData
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '上传 Logo 失败')
  }
  return result
}

// ==================== 智能体实例 ====================

export async function listInstances(): Promise<{ success: boolean; instances: any[] }> {
  const res = await fetch(`${API_BASE}/instances`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取实例列表失败')
  return res.json()
}

export async function createInstance(data: {
  subagent_type: string; display_name: string; plan: string; billing_cycle: string
  config?: any; bound_channel_type?: string; allowed_skills?: string[]
}): Promise<any> {
  const res = await fetch(`${API_BASE}/instances`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('创建实例失败')
  return res.json()
}

export async function updateInstance(instanceId: string, data: Record<string, any>): Promise<{ success: boolean; instance?: any }> {
  const res = await fetch(`${API_BASE}/instances/${instanceId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('更新实例失败')
  return res.json()
}

export async function startInstance(instanceId: string): Promise<{ success: boolean; message?: string }> {
  const res = await fetch(`${API_BASE}/instances/${instanceId}/start`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('启动实例失败')
  return res.json()
}

export async function stopInstance(instanceId: string): Promise<{ success: boolean; message?: string }> {
  const res = await fetch(`${API_BASE}/instances/${instanceId}/stop`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('停止实例失败')
  return res.json()
}

export async function deleteInstance(instanceId: string): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/instances/${instanceId}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('删除实例失败')
  return res.json()
}

// ==================== 渠道管理 ====================

export async function listChannels(): Promise<{ success: boolean; channels: any[] }> {
  const res = await fetch(`${API_BASE}/channels`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取渠道列表失败')
  return res.json()
}

export async function createChannel(data: { channel_type: string; name?: string; config: Record<string, string>; subagent_type?: string }): Promise<any> {
  const res = await fetch(`${API_BASE}/channels`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  // 错误范式同 createKfAccount：透出后端 detail（如缺少必填字段的具体提示），.catch 兜底空响应体
  const result = await res.json().catch(() => ({}))
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '创建渠道失败')
  }
  return result
}

export async function updateChannel(configId: string, data: { name?: string; config: Record<string, string>; subagent_type?: string }): Promise<any> {
  const res = await fetch(`${API_BASE}/channels/${configId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json().catch(() => ({}))
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '更新渠道失败')
  }
  return result
}

export async function deleteChannel(configId: string): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/channels/${configId}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('删除渠道失败')
  return res.json()
}

export interface SubagentOption {
  agent_id: string
  name: string
}

export async function getAvailableSubagents(opts?: {
  /**
   * 平台管理员代管理时手动指定目标租户（平台后台路径 /portal/* 不会自动注入 X-Tenant-Id）。
   * 不传则走 getSaasAuthHeader 的默认逻辑（/t/* 路径自动从 URL 提取）。
   */
  tenantId?: string
}): Promise<{ success: boolean; subagents: SubagentOption[] }> {
  const headers: Record<string, string> = { ...getSaasAuthHeader() }
  if (opts?.tenantId) {
    headers['X-Tenant-Id'] = opts.tenantId
  }
  const res = await fetch(`${API_BASE}/channels/available-subagents`, {
    headers
  })
  if (!res.ok) throw new Error('获取数字员工列表失败')
  return res.json()
}

export async function verifyChannel(configId: string): Promise<{
  success: boolean
  message?: string
  verified?: boolean
  config_verified_at?: string | null
  last_event_at?: string | null
  last_error?: string | null
  callback_url?: string
}> {
  const res = await fetch(`${API_BASE}/channels/${configId}/verify`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('验证渠道失败')
  return res.json()
}

/**
 * 重置 web_c（官网客服）签名密钥（密钥轮换）。
 * 旧签名链接全部失效，轮换后需同步更新官网的签名服务配置。
 */
export async function rotateWebCSecret(configId: string): Promise<{
  success: boolean
  channel_secret?: string
  message?: string
}> {
  const res = await fetch(`${API_BASE}/channels/${configId}/rotate-web-c-secret`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error((data as { detail?: string }).detail || '重置签名密钥失败')
  return data
}

/**
 * 重置 wechat_mp 渠道回调 Token（密钥轮换）。
 * 新 token 明文仅此一次返回；轮换后需在公众平台后台同步更新 Token 并重新保存。
 */
export async function rotateWechatMpToken(configId: string): Promise<{
  success: boolean
  callback_token_plaintext?: string
  callback_url?: string
  message?: string
}> {
  const res = await fetch(`${API_BASE}/channels/${configId}/rotate-wechat-mp-token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
  })
  if (!res.ok) throw new Error('Token 轮换失败')
  return res.json()
}

// ==================== 微信 RPA 绑定管理（M5） ====================

export interface WechatRpaBindingDetail {
  success: boolean
  binding: {
    config_id: string
    name: string
    status: string
    subagent_type: string
    account_name: string
    account_wxid: string
    selkies_endpoint: string
    trigger_mode: string
    rate_profile: string
    monitored_targets: Array<{ target_type: string; chat_name: string; chat_id: string }>
    sensitive_words?: string[]
  }
  heartbeat: {
    online: boolean
    last_seen: number | null
    connector_version: string | null
    reported_account_name: string | null
    monitor: Record<string, unknown>
    pending_buffer: number | null
  }
  alerts: Record<string, { since: number; reason: string }>
  rate: { circuit_open: boolean; circuit: Record<string, unknown>; account_today: number }
}

export async function getWechatRpaBindingDetail(configId: string): Promise<WechatRpaBindingDetail> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/detail`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取绑定详情失败')
  return res.json()
}

export async function getWechatRpaRecentChats(configId: string): Promise<{ success: boolean; chats: Array<{ chat_id: string; chat_name?: string; chat_type?: string }>; stale: boolean }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/recent-chats`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取近期会话失败')
  return res.json()
}

export async function getWechatRpaOutbound(configId: string, limit = 50): Promise<{ success: boolean; items: WechatRpaOutboundRecord[] }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/outbound?limit=${limit}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取出站记录失败')
  return res.json()
}

export interface WechatRpaOutboundRecord {
  outbound_id: number
  target_id: string
  chat_type: string
  kind: string
  status: string
  verified: boolean
  error: string | null
  text: string
  draft_reason: string
  expire_at: string | null
  created_at: string | null
  sent_at: string | null
  acked_at: string | null
}

export async function getWechatRpaDrafts(configId: string): Promise<{ success: boolean; items: WechatRpaOutboundRecord[] }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/drafts`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取草稿列表失败')
  return res.json()
}

export async function confirmWechatRpaDraft(configId: string, outboundId: number): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/drafts/${outboundId}/confirm`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('确认草稿失败')
  return res.json()
}

export async function discardWechatRpaDraft(configId: string, outboundId: number): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/drafts/${outboundId}/discard`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('丢弃草稿失败')
  return res.json()
}

/** 轮换连接器 token：新明文仅此一次返回 */
export async function rotateWechatRpaToken(configId: string): Promise<{ success: boolean; connector_token_plaintext?: string }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/rotate-token`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('Token 轮换失败')
  return res.json()
}

/** 绑定状态机流转：submit（草稿→待连接）/ disable（停用）/ enable（重新启用） */
export async function transitionWechatRpaStatus(configId: string, action: 'submit' | 'disable' | 'enable'): Promise<{ success: boolean; status: string }> {
  const res = await fetch(`${API_BASE}/channels/wechat-rpa/${configId}/status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify({ action })
  })
  const result = await res.json().catch(() => ({}))
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '状态流转失败')
  }
  return result
}

// ==================== 用户管理 ====================

export async function listTenantUsers(pageSize: number = 20): Promise<{ success: boolean; users: any[] }> {
  const res = await fetch(`${API_BASE}/users?page_size=${pageSize}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取用户列表失败')
  return res.json()
}

// ==================== 微信客服账号管理（引流） ====================

export async function listKfAccounts(): Promise<{ success: boolean; accounts: any[] }> {
  const res = await fetch(`${API_BASE}/wecom-kf/accounts`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取客服账号失败')
  return res.json()
}

export async function createKfAccount(data: Record<string, any>): Promise<any> {
  const res = await fetch(`${API_BASE}/wecom-kf/accounts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '创建客服账号失败')
  }
  return result
}

export async function updateKfAccount(openKfid: string, data: Record<string, any>): Promise<any> {
  const res = await fetch(`${API_BASE}/wecom-kf/accounts/${encodeURIComponent(openKfid)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '编辑客服账号失败')
  }
  return result
}

export async function deleteKfAccount(openKfid: string): Promise<any> {
  const res = await fetch(`${API_BASE}/wecom-kf/accounts/${encodeURIComponent(openKfid)}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '删除客服账号失败')
  }
  return result
}

export async function ensureKfContactWay(openKfid: string): Promise<any> {
  const res = await fetch(`${API_BASE}/wecom-kf/accounts/${encodeURIComponent(openKfid)}/contact-way`, {
    method: 'POST',
    headers: getSaasAuthHeader()
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.detail || result.error || '生成客服链接失败')
  }
  return result
}

export async function createTenantUser(data: { phone: string; username: string; department?: string; role?: string; tenant_id?: string }): Promise<any> {
  const res = await fetch(`${API_BASE}/users`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '创建用户失败')
  }
  return result
}

export async function batchImportUsers(file: File): Promise<{
  success: boolean; imported: number; total: number; errors?: string[]
}> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await fetch(`${API_BASE}/users/batch_import_users`, {
    method: 'POST',
    headers: getSaasAuthHeader(),
    body: formData
  })
  const result = await res.json()
  if (!res.ok || !result.success) {
    throw new Error(result.error || result.debug || '批量导入失败')
  }
  return result
}

export async function removeTenantUser(userId: string): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/users/${userId}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('删除用户失败')
  return res.json()
}

export async function updateTenantUser(userId: string, data: { username?: string; role?: string }): Promise<{ success: boolean }> {
  const res = await fetch(`${API_BASE}/users/${userId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('更新用户信息失败')
  return res.json()
}

// 管理员重置用户密码：服务端生成临时密码，仅本次响应返回一次
export async function resetTenantUserPassword(userId: string): Promise<{ success: boolean; temp_password?: string; message?: string; error_code?: string }> {
  const res = await fetch(`${API_BASE}/users/${userId}/reset_password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify({})
  })
  if (!res.ok) throw new Error('重置密码请求失败')
  return res.json()
}

// ==================== Skill 管理 ====================

export async function listSkills(): Promise<{ success: boolean; skills: any[] }> {
  const res = await fetch(`${API_BASE}/skills`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取 Skill 列表失败')
  return res.json()
}

export async function uploadSkill(data: { name: string; content: string }): Promise<{ success: boolean; message?: string }> {
  const res = await fetch(`${API_BASE}/skills`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('上传 Skill 失败')
  return res.json()
}

export async function updateSkill(skillName: string, data: { content: string }): Promise<{ success: boolean; message?: string }> {
  const res = await fetch(`${API_BASE}/skills/${encodeURIComponent(skillName)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader() },
    body: JSON.stringify(data)
  })
  if (!res.ok) throw new Error('更新 Skill 失败')
  return res.json()
}

export async function deleteSkill(skillName: string): Promise<{ success: boolean; message?: string }> {
  const res = await fetch(`${API_BASE}/skills/${encodeURIComponent(skillName)}`, {
    method: 'DELETE',
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('删除 Skill 失败')
  return res.json()
}

// ==================== 用量报告 ====================

export async function getUsageSummary(period: string = 'month'): Promise<any> {
  const res = await fetch(`${API_BASE}/reports/get_usage_summary?period=${period}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取用量摘要失败')
  return res.json()
}

export async function getTokenDetail(days: number = 30): Promise<{
  success: boolean; start_date: string; end_date: string;
  trend: { date: string; tokens: number; input_tokens: number; output_tokens: number; cached_tokens: number; sessions: number; conversations: number }[]
}> {
  const res = await fetch(`${API_BASE}/reports/tokens/detail?days=${days}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取 Token 明细失败')
  return res.json()
}

export async function getModelUsage(days: number = 30): Promise<{
  success: boolean; start_date: string; end_date: string;
  models: { model: string; provider: string; conversation_count: number; total_tokens: number; input_tokens: number; output_tokens: number; cached_tokens: number; total_duration_ms: number; avg_iterations: number }[]
}> {
  const res = await fetch(`${API_BASE}/reports/models?days=${days}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取模型用量失败')
  return res.json()
}

export async function getUserUsage(days: number = 30): Promise<{
  success: boolean; users: { user_id: string; username: string; total_tokens: number; input_tokens: number; output_tokens: number; cached_tokens: number; total_sessions: number; total_conversations: number; avg_tokens_per_session: number; last_active: string }[]
}> {
  const res = await fetch(`${API_BASE}/reports/users?days=${days}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取用户用量失败')
  return res.json()
}

export async function exportReport(days: number = 30): Promise<any> {
  const res = await fetch(`${API_BASE}/reports/export_usage_report?days=${days}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('导出报告失败')
  return res.json()
}

/**
 * 获取租户Token消耗明细报表
 * @param month 月份，格式 YYYY-MM
 * @param page 页码，从1开始
 * @param pageSize 每页记录数，默认100
 * @returns 租户Token消耗明细数据
 */
export async function getTenantTokenDetails(month: string, page: number = 1, pageSize: number = 100): Promise<any> {
  const params = new URLSearchParams({
    month,
    page: page.toString(),
    page_size: pageSize.toString()
  })
  const res = await fetch(`${API_BASE}/reports/token-details?${params}`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取Token消耗明细失败')
  return res.json()
}

// ==================== 工具函数 ====================

// 根据当前路由获取对应的 token key（租户前台按 tenant_id 隔离，portal 共用）
function getTokenKey(): string {
  return getTenantScopedKey('saas_token')
}

// 获取当前 tenant_id（从 URL 路径 /t/:tenant_id 中提取）
function getCurrentTenantId(): string | null {
  const path = window.location.pathname
  const match = path.match(/^\/t\/([^/]+)/)
  return match ? match[1] : null
}

export function getSaasAuthHeader(): Record<string, string> {
  const headers: Record<string, string> = {}

  // 根据路由获取对应的 token
  const tokenKey = getTokenKey()
  const token = credentialGet(tokenKey)
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }

  // 从 URL 路径获取 tenant_id，添加到 Header
  const tenantId = getCurrentTenantId()
  if (tenantId) {
    headers['X-Tenant-Id'] = tenantId
  }

  return headers
}

// ==================== 数据源（内容同步授权记录，连接中心菜单门控） ====================

export interface ConnectionSource {
  module: string
  enabled: boolean
}

export async function listConnectionSources(): Promise<{ success: boolean; sources: ConnectionSource[] }> {
  const res = await fetch(`${API_BASE}/connection-sources`, {
    headers: getSaasAuthHeader()
  })
  if (!res.ok) throw new Error('获取数据源列表失败')
  return res.json()
}
