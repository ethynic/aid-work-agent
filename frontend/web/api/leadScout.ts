/**
 * AI寻客智能体 — 业务数据查询 API（只读）
 *
 * 数据由 b2b-decision-maker-contact 技能的 lead_scout_db.py 写入
 * bs_ai_lead_scout_* 表；本文件仅封装租户前台「寻客记录」页面的查询。
 */

import { getAuthHeader } from './auth'

const API_BASE = import.meta.env.VITE_API_BASE || ''

function getAuthHeaders(): Record<string, string> {
  return { ...getAuthHeader(), 'Content-Type': 'application/json' }
}

// --- 类型定义 ---

export interface ScoutRun {
  id: number
  campaign: string
  label?: string
  market?: string
  business?: string
  companies_total?: number
  contacts_new?: number
  contacts_skipped?: number
  validation_status?: string
  pack_dir?: string
  created_at?: string
}

export interface ScoutContact {
  id: number
  run_id: number
  company_name: string
  country?: string
  city?: string
  industry?: string
  contact_name?: string
  title?: string
  role_level?: string
  channel: string // email | call
  value: string // 列表/详情接口中电话为掩码值
  phone_type?: string
  source?: string
  source_url?: string
  confidence?: string
  status?: string
  status_note?: string
  notes?: string
  evidence?: string
  created_at?: string
}

export interface ListResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface ListParams {
  run_id?: number | string
  channel?: string
  status?: string
  keyword?: string
  page?: number
  page_size?: number
}

// --- 显示值映射走 i18n（leadScout.enums.*，组件内 enumLabel 解析，未知值回退原值） ---
// 存储值与 DB 一致：status ∈ ready|needs_verification|suppressed|company_cap，
// phone_type ∈ mobile|landline|toll_free|switchboard，channel ∈ email|call

export const scoutStatusColors: Record<string, string> = {
  ready: 'bg-success-100 text-success-700',
  needs_verification: 'bg-warning-100 text-warning-700',
  suppressed: 'bg-gray-100 text-gray-600',
  company_cap: 'bg-gray-100 text-gray-600',
}

// --- API 函数 ---

async function request<T>(path: string, params: Record<string, any> = {}): Promise<T> {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') query.set(k, String(v))
  })
  const qs = query.toString()
  const res = await fetch(`${API_BASE}${path}${qs ? `?${qs}` : ''}`, { headers: getAuthHeaders() })
  const json = await res.json()
  if (!json.success) throw new Error(json.error || '查询失败')
  return json.data
}

export const leadScoutAPI = {
  listRuns: (params: ListParams = {}) =>
    request<ListResponse<ScoutRun>>('/api/lead-scout/runs', params),

  listContacts: (params: ListParams = {}) =>
    request<ListResponse<ScoutContact>>('/api/lead-scout/contacts', params),

  getContactDetail: (contactId: number) =>
    request<ScoutContact>(`/api/lead-scout/contacts/${contactId}`),

  revealContactPhone: (contactId: number) =>
    request<{ contact_id: number; phone: string | null }>(`/api/lead-scout/contacts/${contactId}/reveal_phone`),
}
