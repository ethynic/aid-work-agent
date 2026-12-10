/**
 * 会话管理 API
 */

import { getAuthHeader as getNormalAuthHeader } from './auth'
import { getTenantScopedKey } from './tenantStorage'
import { credentialGet } from '@/platform/credentialStore'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/sessions`

// 从 URL 路径提取 tenant_id
function getCurrentTenantId(): string | null {
  const path = window.location.pathname
  const match = path.match(/^\/t\/([^/]+)/)
  return match ? match[1] : null
}

// 根据路由获取正确的认证头（包含 X-Tenant-Id）
function getAuthHeader(): Record<string, string> {
  const path = window.location.pathname
  let headers: Record<string, string> = {}

  // 租户/平台路由使用 saas_token 或 portal_token（租户前台按 tenant_id 隔离）
  if (path.startsWith('/t/')) {
    const saasToken = credentialGet(getTenantScopedKey('saas_token'))
    if (saasToken) headers['Authorization'] = `Bearer ${saasToken}`
  } else if (import.meta.env.VITE_DESKTOP_TARGET !== 'true' && path.startsWith('/portal')) {
    const portalToken = credentialGet('portal_token')
    if (portalToken) headers['Authorization'] = `Bearer ${portalToken}`
  } else {
    // 普通路由/桌面端走统一 getAuthHeader（读 saas_token）
    headers = getNormalAuthHeader()
  }

  // 租户路由下传递 X-Tenant-Id，用于租户隔离
  const tenantId = getCurrentTenantId()
  if (tenantId) {
    headers['X-Tenant-Id'] = tenantId
  }

  return headers
}

export interface ChatSession {
  session_id: string
  user_id: string
  tenant_id?: string
  subagent_id?: string
  instance_id?: string
  title: string
  context_data?: Record<string, any>
  created_at: string
  updated_at: string
  /** 会话中存在等待用户回答的结构化提问（Phase 2 待答徽标） */
  waiting_input?: boolean
  /** 列表行（SELECT *）携带的会话元数据；任务专属会话标记 metadata.scheduled_task（设计 §6） */
  metadata?: Record<string, any>
  /** 详情端点（GET /api/sessions/{id}）透出的任务专属会话标记：task_id | null。
   * 任务会话经旧聊天链接/通知进入时的权威路由依据（Phase 5 二轮评审第 8 项）；
   * 列表行不携带该字段（仍读 metadata）。 */
  scheduled_task?: string | null
  /** 会话原属数字员工显示名（注册表全量定义解析，不依赖租户授权列表；
   * 取消授权的历史会话据此显示原名） */
  subagent_name?: string
  /** subagent_name 的多语言映射（按 locale 取值） */
  subagent_name_i18n?: Record<string, string>
}

export interface ChatMessageRecord {
  message_id: string
  session_id: string
  role: 'user' | 'assistant' | 'system' | 'tool'
  content: string
  metadata?: Record<string, any>
  created_at: string
}

export interface FailedMessageUI {
  hidden_failed?: Record<string, boolean>
  /** New retry request key -> original failed Runner; presentation only. */
  retry_sources?: Record<string, string>
}

export async function updateFailedMessageUI(sessionId: string, runnerId: string,
  action: { action: 'hide' } | { action: 'retry'; client_request_id: string }, headers: Record<string, string>): Promise<void> {
  const response = await fetch(`${API_BASE}/${encodeURIComponent(sessionId)}/failed-messages/${encodeURIComponent(runnerId)}`, {
    method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(action),
  })
  if (!response.ok) throw new Error('消息操作未成功，请稍后重试。')
}

export interface CreateSessionRequest {
  title?: string
  context_data?: Record<string, any>
  subagent_id?: string
}

/** Read one existing session with the same owner/tenant checks as history. */
export async function getSession(sessionId: string): Promise<ChatSession> {
  const response = await fetch(`${API_BASE}/${encodeURIComponent(sessionId)}`, { headers: getAuthHeader() })
  if (!response.ok) throw new Error(response.status === 404 ? '原会话已不存在。' : response.status === 401 || response.status === 403 ? '当前账号无权访问原会话。' : '加载原会话失败，请稍后重试。')
  const result = await response.json()
  return result.session
}

/**
 * 获取当前用户的所有会话（分页）
 */
export async function listSessions(page: number = 1, pageSize: number = 20): Promise<{
  sessions: ChatSession[],
  total: number,
  page: number,
  page_size: number
}> {
  const res = await fetch(`${API_BASE}?page=${page}&page_size=${pageSize}`, {
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to fetch sessions: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

/**
 * 创建新会话
 */
export async function createSession(data?: CreateSessionRequest): Promise<ChatSession> {
  const res = await fetch(API_BASE, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(data || {})
  })
  if (!res.ok) {
    const error = new Error(`Failed to create session: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

/**
 * 更新会话
 */
export async function updateSession(sessionId: string, data: { title?: string, context_data?: Record<string, any>, subagent_id?: string }): Promise<ChatSession> {
  const res = await fetch(`${API_BASE}/${sessionId}`, {
    method: 'PATCH',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(data)
  })
  if (!res.ok) {
    const error = new Error(`Failed to update session: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

/**
 * 删除会话
 */
export async function deleteSession(sessionId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/${sessionId}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to delete session: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
}

/**
 * 获取会话消息
 * 默认读取最近100条；指定Runner历史页时携带before_id继续向前读取。
 */
export interface RunnerHistoryPageOptions { runner_id: string; before_id: string }
export interface SessionMessagePage { messages: ChatMessageRecord[]; failed_message_ui?: FailedMessageUI;
  has_more?: boolean; next_cursor?: string }

export async function getSessionMessages(sessionId: string, limitOrPage: number | RunnerHistoryPageOptions = 100, runnerId?: string): Promise<SessionMessagePage> {
  const page = typeof limitOrPage === 'number' ? undefined : limitOrPage
  const params = new URLSearchParams(page ? { ...page, limit: '100' } : { limit: String(limitOrPage) })
  if (runnerId) params.set('runner_id', runnerId)
  const res = await fetch(`${API_BASE}/${sessionId}/messages?${params}`, {
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to fetch messages: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  const result: SessionMessagePage = await res.json()
  if (page && (typeof result.has_more !== 'boolean' || !/^(0|[1-9][0-9]*)$/.test(result.next_cursor || ''))) throw new Error('历史分页响应无效')
  return result
}

/**
 * 添加消息到会话
 */
export async function addSessionMessage(sessionId: string, role: string, content: string, metadata?: Record<string, any>): Promise<ChatMessageRecord> {
  const res = await fetch(`${API_BASE}/${sessionId}/messages`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ role, content, metadata })
  })
  if (!res.ok) {
    const error = new Error(`Failed to add message: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

// ============== 会话记录相关 ==============

export interface ChatRecord {
  record_id: string
  session_id: string
  tenant_id: string
  user_id: string
  user_message: string
  assistant_message: string
  total_token_count: number
  prompt_tokens: number
  completion_tokens: number
  cached_input_tokens: number
  model: string
  provider: string
  execution_details: {
    tool_executions: Array<{
      tool_name: string
      tool_args: Record<string, any>
      result: string
      success: boolean
      error: string
      duration_ms: number
    }>
    total_iterations: number
    subagent_calls: Array<any>
    plan_id: string
    plan_steps: Array<any>
  }
  agent_iterations: number
  status: 'completed' | 'failed'
  error_message: string
  duration_ms: number
  created_at: string
}

export interface TokenUsage {
  session_id: string
  total_tokens: number
  prompt_tokens: number
  completion_tokens: number
}

/**
 * 获取当前用户的最近会话
 */
export async function getLatestSession(): Promise<{ session: ChatSession | null }> {
  const res = await fetch(`${API_BASE}/latest`, {
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to fetch latest session: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

/**
 * 获取会话的所有记录
 */
export async function getSessionRecords(sessionId: string, limit: number = 100): Promise<{ records: ChatRecord[] }> {
  const res = await fetch(`${API_BASE}/${sessionId}/records?limit=${limit}`, {
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to fetch records: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}

/**
 * 获取会话的Token消耗统计
 */
export async function getSessionTokenUsage(sessionId: string): Promise<TokenUsage> {
  const res = await fetch(`${API_BASE}/${sessionId}/token-usage`, {
    headers: { ...getAuthHeader() }
  })
  if (!res.ok) {
    const error = new Error(`Failed to fetch token usage: ${res.status} ${res.statusText}`)
    ;(error as any).response = res
    ;(error as any).status = res.status
    throw error
  }
  return res.json()
}
