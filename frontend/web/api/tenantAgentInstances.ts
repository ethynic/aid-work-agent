/**
 * 租户数字员工实例 API
 *
 * 对应后端 /api/saas/tenant/agent-instances（require_admin 鉴权，
 * getSaasAuthHeader 自动带 X-Tenant-Id）。
 */
import { getSaasAuthHeader } from './saasTenant'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/saas/tenant/agent-instances`

export interface GreetingPrompt {
  label: string
  message: string
}

export interface TenantAgentInstance {
  agent_id: string
  base_agent_id: string
  base_source: string | null
  display_name: string | null
  description: string | null
  /** 名称/简介多语言覆盖映射（null = 未覆盖，回落平台译名） */
  display_name_i18n: Record<string, string> | null
  description_i18n: Record<string, string> | null
  extra_prompt: string | null
  greeting_summary: string | null
  greeting_prompts: GreetingPrompt[] | null
  llm_provider: string | null
  llm_model_codes: Record<string, string> | null
  /** 默认语言（zh-CN/en），null = 跟随租户默认 */
  default_locale: string | null
  is_copy: boolean
  status: string
  created_at?: string
  updated_at?: string
}

export interface UpdateInstancePayload {
  display_name?: string | null
  description?: string | null
  /** 名称/简介多语言覆盖：携带即更新（null/空对象=清除覆盖回落平台译名） */
  display_name_i18n?: Record<string, string> | null
  description_i18n?: Record<string, string> | null
  extra_prompt?: string | null
  greeting_summary?: string | null
  greeting_prompts?: GreetingPrompt[] | null
  // LLM 字段为「提交即整体更新」契约：携带即整体更新（null=清除恢复继承）；不携带=不改
  llm_provider?: string | null
  llm_model_codes?: Record<string, string> | null
  // 默认语言：携带即更新（空串/null=清除覆盖跟随租户默认）
  default_locale?: string | null
}

async function request(path: string, init: RequestInit = {}): Promise<any> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...getSaasAuthHeader(), ...(init.headers || {}) },
  })
  const body = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(body?.detail || body?.error || `请求失败（${res.status}）`)
  }
  return body
}

export async function listTenantAgentInstances(): Promise<TenantAgentInstance[]> {
  const res = await request('')
  return res.data || []
}

/** 按 agent_id 查单条实例行（基础员工未定制过时无行，返回 null）；失败静默返回 null */
export async function getTenantAgentInstanceOrDefault(
  _tenantId: string,
  agentId: string,
): Promise<TenantAgentInstance | null> {
  try {
    const list = await listTenantAgentInstances()
    return list.find(i => i.agent_id === agentId) || null
  } catch {
    return null
  }
}

export async function createTenantAgentInstance(
  baseAgentId: string,
  displayName: string,
): Promise<TenantAgentInstance> {
  const res = await request('', {
    method: 'POST',
    body: JSON.stringify({ base_agent_id: baseAgentId, display_name: displayName }),
  })
  return res.data
}

export async function updateTenantAgentInstance(
  agentId: string,
  payload: UpdateInstancePayload,
): Promise<TenantAgentInstance> {
  const res = await request(`/${encodeURIComponent(agentId)}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
  return res.data
}

export async function deleteTenantAgentInstance(agentId: string): Promise<void> {
  await request(`/${encodeURIComponent(agentId)}`, { method: 'DELETE' })
}
