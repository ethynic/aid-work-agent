/**
 * 数字员工 API（只读）
 */
import { getAuthHeader } from '@/api/auth'
import type { QuickPrompt } from '@/utils/quickPrompts'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/subagents`

async function handleResponse<T>(response: Response): Promise<T> {
  const data = await response.json()
  if (!response.ok) {
    throw new Error(data.error || `请求失败: ${response.status}`)
  }
  return data
}

// ============== 类型定义 ==============

export interface BusinessPage {
  id: string
  title: string
  icon: string
  route: string
  /** 业务菜单名称多语言映射（{"en": "..."}），展示时按 locale 取值，缺回落 title */
  title_i18n?: Record<string, string>
}

/** 名称/简介多语言映射（{"zh-CN": "...", "en": "..."}），后端已收口 fallback 链 */
export type I18nTextMap = Record<string, string>

export interface SubagentListItem {
  agent_id: string
  name: string
  description: string
  /** 名称/简介多语言映射（含租户覆盖合并与 fallback），展示用 localizedText() 取值 */
  name_i18n?: I18nTextMap
  description_i18n?: I18nTextMap
  type: 'builtin' | 'custom' | 'tenant_instance'
  business_pages?: BusinessPage[]
  // 实例相关字段（租户模式下返回实例时包含）
  instance_id?: string      // 实例ID，租户模式下必填
  display_name?: string     // 显示名称
  instance_name?: string    // 实例名称（如"外贸获客智能体 - 实例1"）
  subagent_type?: string    // 子智能体类型
  status?: string           // 实例状态：idle/busy
  avatar?: string           // 头像
  created_at?: string       // 副本实例创建时间（排序用）
  greeting_summary?: string           // 新会话空态摘要（租户实例覆盖）
  greeting_prompts?: QuickPrompt[]    // 新会话快捷按钮（租户实例覆盖）
  [key: string]: any        // 允许其他字段
}

export interface SubagentDetail {
  agent_id: string
  name: string
  description: string
  name_i18n?: I18nTextMap
  description_i18n?: I18nTextMap
  version: string
  author: string
  triggers: Record<string, any>
  tools: Record<string, any>
  skills: Record<string, any>
  context: Record<string, any>
  system_prompt: string
  enable_thinking?: boolean | null
  type: 'builtin' | 'custom'
  business_pages?: BusinessPage[]
}

// ============== API 方法（只读） ==============

/**
 * 获取所有数字员工列表
 */
export async function listSubagents(): Promise<{ success: boolean; data: SubagentListItem[]; error?: string }> {
  const response = await fetch(`${API_BASE}`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}

/**
 * 获取单个数字员工详情
 */
export async function getSubagentDetail(agentId: string): Promise<{ success: boolean; data: SubagentDetail; error?: string }> {
  const response = await fetch(`${API_BASE}/${encodeURIComponent(agentId)}`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}

/**
 * 获取 SUBAGENT.md 原始内容
 */
export async function getSubagentContent(agentId: string): Promise<{ success: boolean; data: string; error?: string }> {
  const response = await fetch(`${API_BASE}/${encodeURIComponent(agentId)}/content`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}

/**
 * 获取可选 skills 列表
 */
export async function listAvailableSkills(): Promise<{ success: boolean; data: string[]; error?: string }> {
  const response = await fetch(`${API_BASE}/skills`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}

/**
 * 获取可选 tools 列表
 */
export async function listAvailableTools(): Promise<{
  success: boolean
  data: Array<{ name: string; description: string; display_name: string }>
  error?: string
}> {
  const response = await fetch(`${API_BASE}/tools`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}

export interface SubagentGreetingData {
  summary: string
  prompts: Array<{ label: string; message: string }>
}

/**
 * 获取数字员工「新会话空态」摘要与快捷按钮（LLM 生成 + Redis 缓存，见 src/api/subagent.py）
 */
export async function getSubagentGreeting(agentId: string): Promise<{ success: boolean; data?: SubagentGreetingData; source?: string; error?: string }> {
  const response = await fetch(`${API_BASE}/${encodeURIComponent(agentId)}/greeting`, {
    headers: getAuthHeader(),
  })
  return handleResponse(response)
}
