/**
 * 乐享知识库导入 API
 *
 * 后端路由：src/api/knowledge_lxkb.py（/api/knowledge/lxkb）
 * AppSecret 仅上传不回显，状态接口返回脱敏视图
 */
import { getAuthHeader } from './auth'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/knowledge/lxkb`

export interface LxkbAuthStatus {
  success: boolean
  bound: boolean
  status: 'none' | 'active' | 'expired'
  app_key_masked?: string
  updated_at?: string | null
  error?: string
}

export interface LxkbAuthSaveResult extends LxkbAuthStatus {
  verified?: boolean
  verify_error?: string
  detail?: string
}

export interface LxkbTeam {
  team_id: string
  name: string
  code: string
}

export interface LxkbTeamListResponse {
  success: boolean
  items: LxkbTeam[]
  next_page_token: string
  error?: string
  detail?: string
}

export interface LxkbSpace {
  space_id: string
  name: string
  root_entry_id: string
}

export interface LxkbSpaceListResponse {
  success: boolean
  items: LxkbSpace[]
  next_page_token: string
  error?: string
  detail?: string
}

export interface LxkbEntryItem {
  entry_id: string
  title: string
  entry_type: string
  has_children: boolean
  updated_at: string | null
  imported: boolean
  unchanged: boolean
}

export interface LxkbEntryListResponse {
  success: boolean
  items: LxkbEntryItem[]
  next_page_token: string
  error?: string
  detail?: string
}

export interface LxkbImportEntryInput {
  entry_id: string
  title: string
  entry_type: string
  updated_at?: string | null
}

export interface LxkbImportCreateResult {
  success: boolean
  batch_id?: string
  queued?: number
  skipped?: number
  error?: string
  error_code?: string
  detail?: string
}

export interface LxkbImportBatch {
  batch_id: string
  tenant_id: string
  user_id: string
  status: 'queued' | 'running' | 'succeeded' | 'partial' | 'failed'
  total_count: number
  success_count: number
  fail_count: number
  skip_count: number
  error_message: string | null
  created_at: string
  updated_at: string
}

export interface LxkbImportItem {
  id: number
  batch_id: string
  lxkb_entry_id: string
  title: string | null
  entry_type: string | null
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'skipped'
  document_id: number | null
  error_message: string | null
  retry_count: number
  created_at: string
  updated_at: string
}

export interface LxkbImportListResponse {
  success: boolean
  items: LxkbImportBatch[]
  total: number
  page: number
  page_size: number
}

export interface LxkbImportDetailResponse {
  success: boolean
  batch: LxkbImportBatch
  items: LxkbImportItem[]
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...getAuthHeader(),
      ...(init.headers || {})
    }
  })
  return response.json()
}

// ========== 凭据绑定 ==========

export async function getLxkbAuthStatus(): Promise<LxkbAuthStatus> {
  return request<LxkbAuthStatus>('/auth')
}

export async function saveLxkbAuth(appKey: string, appSecret: string): Promise<LxkbAuthSaveResult> {
  return request<LxkbAuthSaveResult>('/auth', {
    method: 'POST',
    body: JSON.stringify({ app_key: appKey, app_secret: appSecret })
  })
}

export async function deleteLxkbAuth(): Promise<{ success: boolean; deleted: boolean }> {
  return request('/auth', { method: 'DELETE' })
}

// ========== 目录浏览（团队 → 知识库 → 知识节点） ==========

export async function listLxkbTeams(pageToken = ''): Promise<LxkbTeamListResponse> {
  const params = new URLSearchParams({ limit: '100' })
  if (pageToken) params.set('page_token', pageToken)
  return request<LxkbTeamListResponse>(`/teams?${params.toString()}`)
}

export async function listLxkbSpaces(teamId: string, pageToken = ''): Promise<LxkbSpaceListResponse> {
  const params = new URLSearchParams({ team_id: teamId, limit: '100' })
  if (pageToken) params.set('page_token', pageToken)
  return request<LxkbSpaceListResponse>(`/spaces?${params.toString()}`)
}

export async function listLxkbEntries(
  spaceId: string,
  parentId = '',
  pageToken = ''
): Promise<LxkbEntryListResponse> {
  const params = new URLSearchParams({ space_id: spaceId, limit: '100' })
  if (parentId) params.set('parent_id', parentId)
  if (pageToken) params.set('page_token', pageToken)
  return request<LxkbEntryListResponse>(`/entries?${params.toString()}`)
}

// ========== 导入批次 ==========

export async function createLxkbImport(entries: LxkbImportEntryInput[]): Promise<LxkbImportCreateResult> {
  return request<LxkbImportCreateResult>('/imports', {
    method: 'POST',
    body: JSON.stringify({ entries })
  })
}

export async function listLxkbImports(page = 1, pageSize = 20): Promise<LxkbImportListResponse> {
  return request<LxkbImportListResponse>(`/imports?page=${page}&page_size=${pageSize}`)
}

export async function getLxkbImport(batchId: string): Promise<LxkbImportDetailResponse> {
  return request<LxkbImportDetailResponse>(`/imports/${encodeURIComponent(batchId)}`)
}

export async function retryLxkbImport(batchId: string): Promise<{ success: boolean; reset_count?: number; error?: string }> {
  return request(`/imports/${encodeURIComponent(batchId)}/retry`, { method: 'POST' })
}
