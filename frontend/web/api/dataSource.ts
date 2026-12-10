/**
 * 数据源导入 API
 */
import { getAuthHeader } from './auth'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/data-analysis`

// ===== Types =====

export interface Connector {
  id: string
  name: string
  db_type: string
  host: string
  port: number
  database_name: string
  username: string
  is_active: boolean
  imported_tables: string[]
  last_sync_at: string | null
  created_at: string
}

export interface ColumnInfo {
  name: string
  semantic_name: string
  data_type: string
  description: string
  enum_values?: string[]
  sample_values?: string[]
}

/** 列级来源元信息：只用于审核页展示与推断依据标记，保存时不提交 */
export interface ColumnSourceMeta {
  name: string
  /** 语义名称推断依据：comment=字段说明 / header=表头或列名 / sample=列名加样例值 / none=判断不出 */
  semantic_name_source: 'comment' | 'header' | 'sample' | 'none'
  comment?: string
  is_primary_key?: boolean
  is_foreign_key?: boolean
}

/** 表级来源元信息（接口增量 4.5）：只用于审核页展示，保存时不提交 */
export interface SchemaSourceMeta {
  table_comment: string
  columns: ColumnSourceMeta[]
}

export interface SchemaInfo {
  connector_id?: string | null
  source?: Record<string, any> | null
  table_name: string
  description: string
  source_info: string
  columns: ColumnInfo[]
  /** 来源元信息，仅审核展示；保存/更新时不得放进请求体 */
  source_meta?: SchemaSourceMeta
}

export interface RelationItem {
  from_table: string
  from_column: string
  to_table: string
  to_column: string
  relation_type: string
  description?: string
  /** 关联来源：manual=手动添加 / inferred=自动推断；缺失时按 relation_type==='manual' 兜底（存量数据） */
  origin?: 'manual' | 'inferred'
}

export interface SchemaDocument {
  id: number
  title: string
  source_type: string
  metadata: Record<string, any> | null
  created_at: string
  summary?: string
  /** 源数据是否仍可用：available=可用 / missing=源已失效（孤儿元数据）/ unknown=未知 */
  source_status?: 'available' | 'missing' | 'unknown'
  /**
   * 可用智能体名单（服务端标准化后的展示值）：
   * [] 或缺失=租户内全部智能体共享；非空=仅名单内智能体可用。
   * 异常配置（手工改库产生的非法形态）服务端也按 [] 展示，与共享不可区分。
   */
  allowed_agent_ids?: string[] | null
}

// ===== Connector APIs =====

export async function listConnectors(): Promise<Connector[]> {
  const response = await fetch(`${API_BASE}/connectors`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取连接器列表失败: ${response.status}`)
  }
  const result = await response.json()
  return result.connectors || result.data || result
}

export async function createConnector(data: {
  name: string
  db_type: string
  host: string
  port: number
  database_name: string
  username: string
  password: string
}): Promise<Connector> {
  const response = await fetch(`${API_BASE}/connectors`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(data)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `创建连接器失败: ${response.status}`)
  }
  return response.json()
}

export async function updateConnector(
  id: string,
  data: {
    name?: string
    host?: string
    port?: number
    database_name?: string
    username?: string
    password?: string
  }
): Promise<Connector> {
  const response = await fetch(`${API_BASE}/connectors/${id}`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(data)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `更新连接器失败: ${response.status}`)
  }
  return response.json()
}

export async function deleteConnector(id: string): Promise<void> {
  const response = await fetch(`${API_BASE}/connectors/${id}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `删除连接器失败: ${response.status}`)
  }
}

export async function testConnection(data: {
  db_type: string
  host: string
  port: number
  database_name: string
  username: string
  password: string
}): Promise<{ success: boolean; version?: string; error?: string }> {
  const response = await fetch(`${API_BASE}/connectors/test`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(data)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `测试连接失败: ${response.status}`)
  }
  return response.json()
}

export async function testSavedConnector(id: string): Promise<{ success: boolean; version?: string; error?: string }> {
  const response = await fetch(`${API_BASE}/connectors/${id}/test`, {
    method: 'POST',
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `测试连接失败: ${response.status}`)
  }
  return response.json()
}

/** 远程数据库表。row_count 为估算值，可能为 -1（未知）；comment/is_imported/imported_at 为 4.5 增量字段 */
export interface RemoteTable {
  table_name: string
  row_count: number
  columns: { name: string; type: string }[]
  /** 表注释，可能为空串 */
  comment: string
  /** 是否已注册为数据表（已导入的表不可再选） */
  is_imported: boolean
  /** 导入时间 ISO 字符串或 null */
  imported_at: string | null
}

export async function listRemoteTables(connectorId: string): Promise<RemoteTable[]> {
  const response = await fetch(`${API_BASE}/connectors/${connectorId}/tables`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `获取远程表列表失败: ${response.status}`)
  }
  const result = await response.json()
  return result.tables || result.data || result
}

export async function importTables(
  connectorId: string,
  tables: string[]
): Promise<{ schemas: SchemaInfo[] }> {
  const response = await fetch(`${API_BASE}/connectors/${connectorId}/import`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ table_names: tables })
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `导入表失败: ${response.status}`)
  }
  return response.json()
}

// ===== Upload =====

export interface SheetValidation {
  sheet_name: string
  verdict: 'ok' | 'fixable' | 'error'
  header_row?: number | null
  issues: string[]
  column_warnings: string[]
  preview?: { columns: string[]; rows: (string | null)[][] }
  /** 4.5 增量：verdict 为 ok/fixable 时有；前 N 行原始数据（第 1 行为原始第 1 行），用于改表头行预览 */
  raw_rows?: string[][]
}

export async function uploadExcel(file: File): Promise<{ schemas: SchemaInfo[] }> {
  const formData = new FormData()
  formData.append('file', file)

  const response = await fetch(`${API_BASE}/upload`, {
    method: 'POST',
    headers: { ...getAuthHeader() },
    body: formData
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '上传文件失败')
  }
  return response.json()
}

export interface UploadStreamCallbacks {
  onConnected?: (filename: string) => void
  onProgress?: (stage: string, message: string) => void
  onValidation?: (sheets: SheetValidation[]) => void
  onSheetProgress?: (current: number, total: number, sheetName: string) => void
  /** 4.5 增量：schema 为该表推断出的 SchemaInfo（含 source_meta），文件来源可边解析边审核 */
  onSheetDone?: (
    current: number,
    total: number,
    sheetName: string,
    tableName: string,
    schema?: SchemaInfo
  ) => void
  /** 存在可自动修复的 sheet，等待用户确认（流已结束；校验明细已在 onValidation 推送） */
  onNeedsConfirmation?: (fileId: string, filename: string) => void
  onComplete: (schemas: SchemaInfo[]) => void
  onError: (message: string, validation?: { sheets: SheetValidation[] }) => void
}

/**
 * 读取上传/确认 SSE 流并分发事件（uploadExcelStream 与 confirmUploadStream 共用）。
 */
async function consumeUploadSSE(
  response: Response,
  callbacks: UploadStreamCallbacks
): Promise<void> {
  if (!response.body) {
    callbacks.onError('浏览器不支持流式读取')
    return
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const frames = buffer.split('\n\n')
      buffer = frames.pop() || ''

      for (const frame of frames) {
        const line = frame.split('\n').find(l => l.startsWith('data: '))
        if (!line) continue
        const payload = line.slice('data: '.length).trim()
        if (!payload) continue

        let event: any
        try {
          event = JSON.parse(payload)
        } catch {
          continue
        }

        switch (event.type) {
          case 'connected':
            callbacks.onConnected?.(event.filename)
            break
          case 'progress':
            callbacks.onProgress?.(event.stage, event.message)
            break
          case 'validation':
            callbacks.onValidation?.(event.sheets || [])
            break
          case 'needs_confirmation':
            callbacks.onNeedsConfirmation?.(event.file_id, event.filename || '')
            return
          case 'sheet_progress':
            callbacks.onSheetProgress?.(event.current, event.total, event.sheet_name)
            break
          case 'sheet_done':
            callbacks.onSheetDone?.(event.current, event.total, event.sheet_name, event.table_name, event.schema)
            break
          case 'complete':
            callbacks.onComplete(event.schemas || [])
            return
          case 'error':
            callbacks.onError(event.message || '文件解析失败', event.validation)
            return
        }
      }
    }
    // 流提前关闭且未收到 complete
    callbacks.onError('连接中断，未收到完整结果')
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    callbacks.onError(e?.message || '读取流失败')
  }
}

/**
 * 流式上传 Excel/CSV，通过 SSE 接收校验、解析与推断进度。
 * 返回 cancel 句柄，调用方可在中途取消。
 */
export function uploadExcelStream(
  file: File,
  callbacks: UploadStreamCallbacks
): { cancel: () => void } {
  const formData = new FormData()
  formData.append('file', file)
  // ok+error 混合工作簿也停到确认（能力协商；旧后端忽略该字段，行为不变）
  formData.append('confirm_on_error', '1')

  const abortController = new AbortController()

  ;(async () => {
    let response: Response
    try {
      response = await fetch(`${API_BASE}/upload`, {
        method: 'POST',
        headers: { ...getAuthHeader() },
        body: formData,
        signal: abortController.signal,
      })
    } catch (e: any) {
      if (e?.name === 'AbortError') return
      callbacks.onError(e?.message || '上传失败')
      return
    }

    if (!response.ok) {
      let msg = `上传失败 (${response.status})`
      try {
        const err = await response.json()
        if (err?.error) msg = err.error
      } catch {}
      callbacks.onError(msg)
      return
    }

    await consumeUploadSSE(response, callbacks)
  })()

  return {
    cancel: () => {
      try { abortController.abort() } catch {}
    },
  }
}

/**
 * 用户确认修复决策后继续上传管线（规范化 -> 解析 -> schema 推断）。
 * SSE 事件与 uploadExcelStream 一致（无 validation 阶段）。
 */
export function confirmUploadStream(
  payload: {
    file_id: string
    sheets: { sheet_name: string; header_row: number; selected: boolean }[]
    filename?: string  // 用户原始文件名（needs_confirmation 事件回传），用于来源列展示
    /** 本次要解析的工作表名（继续解析/重新解析的能力协商）：派生文件保持完整，只解析列出的表；缺省=全部选中 */
    parse_sheets?: string[]
  },
  callbacks: UploadStreamCallbacks
): { cancel: () => void } {
  const abortController = new AbortController()

  ;(async () => {
    let response: Response
    try {
      response = await fetch(`${API_BASE}/upload/confirm`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...getAuthHeader(),
        },
        body: JSON.stringify(payload),
        signal: abortController.signal,
      })
    } catch (e: any) {
      if (e?.name === 'AbortError') return
      callbacks.onError(e?.message || '确认失败')
      return
    }

    if (!response.ok) {
      let msg = `确认失败 (${response.status})`
      try {
        const err = await response.json()
        if (err?.error) msg = err.error
      } catch {}
      callbacks.onError(msg)
      return
    }

    await consumeUploadSSE(response, callbacks)
  })()

  return {
    cancel: () => {
      try { abortController.abort() } catch {}
    },
  }
}

// ===== Schema Management =====

export async function listSchemas(params?: {
  page?: number
  pageSize?: number
  keyword?: string
}): Promise<{ schemas: SchemaDocument[]; total: number; has_outbound_knowledge_share?: boolean }> {
  const query = new URLSearchParams()
  if (params?.page) query.set('page', String(params.page))
  if (params?.pageSize) query.set('page_size', String(params.pageSize))
  if (params?.keyword) query.set('keyword', params.keyword)
  const qs = query.toString()
  const response = await fetch(`${API_BASE}/schemas${qs ? '?' + qs : ''}`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取数据表列表失败: ${response.status}`)
  }
  const result = await response.json()
  return {
    schemas: result.schemas || result.data || [],
    total: result.total ?? 0,
    // 租户级出向知识共享布尔值，仅用于指定模式的条件文案
    has_outbound_knowledge_share: result.has_outbound_knowledge_share === true,
  }
}

/**
 * 仅更新一张表的可调用智能体名单（不触发向量化）。
 * null/[]=恢复本租户全部智能体共享；非空=替换为该名单。
 */
export async function updateAgentScope(
  docId: number,
  allowedAgentIds: string[] | null
): Promise<{ success: boolean; doc_id: number; allowed_agent_ids: string[] }> {
  const response = await fetch(`${API_BASE}/schemas/${docId}/agent-scope`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ allowed_agent_ids: allowedAgentIds })
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || `更新可用智能体失败: ${response.status}`)
  }
  return response.json()
}

export async function saveSchema(
  schema: SchemaInfo & { allowed_agent_ids?: string[] | null }
): Promise<{
  success: boolean
  doc_id?: number
  message?: string
  /** true=重复命中已有表，服务端保留原名单不覆盖 */
  existing?: boolean
  /** 实际生效名单：新表为本次提交值（共享为 []），重复表为原有名单 */
  allowed_agent_ids?: string[]
}> {
  const response = await fetch(`${API_BASE}/schemas`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(schema)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '保存数据表失败')
  }
  return response.json()
}

export async function updateSchema(
  docId: number,
  schema: SchemaInfo
): Promise<{ success: boolean }> {
  const response = await fetch(`${API_BASE}/schemas/${docId}`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(schema)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '更新数据表失败')
  }
  return response.json()
}

export async function deleteSchema(docId: number): Promise<void> {
  const response = await fetch(`${API_BASE}/schemas/${docId}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '删除数据表失败')
  }
}

// ===== Schema Name Index =====

export interface SchemaNameIndexItem {
  doc_id: number
  table_name: string
  source_info: string
}

/**
 * 当前租户全部已注册表的名称索引（4.5 新增，不分页）。
 * 用于文件重复表在审核前标出：按现有判重键（表名 + 来源信息）比对。
 */
export async function getSchemaNameIndex(): Promise<{ success: boolean; tables: SchemaNameIndexItem[] }> {
  const response = await fetch(`${API_BASE}/schemas/name-index`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取表名索引失败: ${response.status}`)
  }
  const result = await response.json()
  return { success: result.success !== false, tables: result.tables || [] }
}

// ===== Relations =====

/** 关联推断请求里的单表结构（后端读取 body.schemas，不足 2 个返回 400） */
export interface InferRelationSchema {
  table_name: string
  description: string
  columns: { name: string; semantic_name: string; data_type: string; description: string }[]
}

export async function inferRelations(schemas: InferRelationSchema[]): Promise<RelationItem[]> {
  const response = await fetch(`${API_BASE}/relations/infer`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ schemas })
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '推断关联关系失败')
  }
  const result = await response.json()
  return result.relations || result.data || result
}

export async function batchSaveRelations(relations: RelationItem[]): Promise<void> {
  const response = await fetch(`${API_BASE}/relations/batch`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ relations })
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '保存关联关系失败')
  }
}

export async function listRelations(): Promise<RelationItem[]> {
  const response = await fetch(`${API_BASE}/relations`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取关联关系失败: ${response.status}`)
  }
  const result = await response.json()
  return result.relations || result.data || result
}

export async function addRelation(relation: RelationItem): Promise<void> {
  const response = await fetch(`${API_BASE}/relations`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(relation)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '添加关联关系失败')
  }
}

export async function deleteRelation(relation: {
  from_table: string
  from_column: string
  to_table: string
  to_column: string
}): Promise<void> {
  const response = await fetch(`${API_BASE}/relations`, {
    method: 'DELETE',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify(relation)
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.error || '删除关联关系失败')
  }
}
