/**
 * 知识库 API
 */
import { getAuthHeader } from './auth'
import { triggerNativeDownload } from '@/utils/download'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/knowledge`

export interface DocumentResponse {
  id: number
  title: string
  source_type: string
  sub_category: string | null
  file_type: string
  file_path: string | null
  file_size: number | null
  total_chunks: number
  created_at: string
  summary: string | null
  disabled?: boolean
  has_original?: boolean
}

export interface UploadResponse {
  document_id: number
  title: string
  total_chunks: number
  status: string
  message: string
}

export interface BatchUploadError {
  filename: string
  error: string
}

export interface BatchUploadResponse {
  success: boolean
  results: UploadResponse[]
  errors: BatchUploadError[]
}

export interface SearchResultItem {
  doc_id: number
  chunk_id: number
  text: string
  title: string
  file_type: string
  file_path: string | null
  score: number
}

export interface SearchResponse {
  success: boolean
  results: SearchResultItem[]
  count: number
  error?: string
  debug?: string
}

export interface ApiResponse<T = any> {
  success: boolean
  data?: T
  error?: string
  debug?: string
}

export interface DocumentListResponse {
  items: DocumentResponse[]
  total: number
}

/**
 * 文档详情（含 metadata）
 *
 * metadata 为 JSON 对象：api-ingest 溯源字段（source_code/external_id/run_id/
 * pipeline_version 等）、metadata_only 易变字段、raw_payload 原始记录等
 */
export interface DocumentDetail extends DocumentResponse {
  origin: string | null
  status: string | null
  expires_at: string | null
  metadata: Record<string, any>
}

export interface DocumentDetailResponse {
  success: boolean
  document: DocumentDetail
}

/**
 * 获取文档详情（含 metadata，操作列「详情」入口按需拉取，列表接口不携带）
 */
export async function getDocumentDetail(docId: number): Promise<DocumentDetailResponse> {
  const response = await fetch(`${API_BASE}/documents/${docId}`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error('获取文档详情失败')
  }
  return response.json()
}

/**
 * 获取知识库文档列表（分页）
 */
export async function listDocuments(limit = 100, offset = 0, sourceType?: string, subCategory?: string, includeSubcategories = true): Promise<DocumentListResponse> {
  let url = `${API_BASE}/documents?limit=${limit}&offset=${offset}`
  if (sourceType) {
    url += `&source_type=${encodeURIComponent(sourceType)}`
  }
  if (subCategory) {
    url += `&sub_category=${encodeURIComponent(subCategory)}`
  }
  if (!includeSubcategories) {
    url += `&include_subcategories=false`
  }
  const response = await fetch(url, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取文档列表失败: ${response.status}`)
  }
  return response.json()
}

/**
 * 删除知识库文档
 */
export async function deleteDocument(docId: number): Promise<ApiResponse> {
  const response = await fetch(`${API_BASE}/documents/${docId}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  return response.json()
}

/**
 * 设置知识库文档禁用/启用（禁用后智能体检索不可见，可逆）
 */
export async function setDocumentDisabled(docId: number, disabled: boolean): Promise<ApiResponse> {
  const response = await fetch(`${API_BASE}/documents/${docId}/set_disabled`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ disabled })
  })
  return response.json()
}

export interface MoveDocumentsResponse {
  success: boolean
  moved: number
  skipped: number
  error?: string
  debug?: string
}

/**
 * 批量移动知识库文档到目标分类
 * @param docIds 文档 ID 列表
 * @param sourceType 目标顶级分类代号
 * @param subCategory 目标直接所属子分类代号（顶级分类下传 null）
 */
export async function moveDocuments(
  docIds: number[],
  sourceType: string,
  subCategory?: string | null
): Promise<MoveDocumentsResponse> {
  const response = await fetch(`${API_BASE}/documents/move`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({
      doc_ids: docIds,
      source_type: sourceType,
      sub_category: subCategory ?? null
    })
  })
  const result = await response.json()
  if (!response.ok || result.success === false) {
    throw new Error(result.error || '移动文档失败')
  }
  return result
}

/**
 * 上传知识库文档（单文件，异步处理）
 * 后端保存文件 + 判重 + 入队后秒回：{ success, async, task_id, status: 'pending' }
 * 解析/嵌入由后台调度器执行，任务状态经 listIngestTasks 轮询
 */
export async function uploadDocument(file: File, sourceType?: string, subCategory?: string): Promise<any> {
  const formData = new FormData()
  formData.append('file', file)
  if (sourceType) {
    formData.append('source_type', sourceType)
  }
  if (subCategory) {
    formData.append('sub_category', subCategory)
  }

  const response = await fetch(`${API_BASE}/upload`, {
    method: 'POST',
    headers: { ...getAuthHeader() },
    body: formData
  })
  let result: any
  try {
    result = await response.json()
  } catch (e) {
    throw new Error('服务器响应异常')
  }
  // HTTP 非 2xx 或显式 success=false 均为失败（重复文件 409 亦在此抛出）
  if (!response.ok || result.success === false) {
    throw new Error(result.error || result.detail || result.message || '上传失败')
  }
  return result
}

/**
 * 异步上传任务状态
 */
export interface IngestTask {
  task_uuid: string
  file_filename: string
  status: 'pending' | 'processing' | 'succeeded' | 'failed'
  error?: string | null
  error_code?: string | null
  doc_id?: number | null
  created_at?: string
  finished_at?: string | null
}

/**
 * 查询最近上传任务状态（前端轮询排队/处理进度）
 */
export async function listIngestTasks(limit = 20): Promise<IngestTask[]> {
  const response = await fetch(`${API_BASE}/ingest/tasks?limit=${limit}`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error('查询上传任务失败')
  }
  const result = await response.json()
  return result.tasks || []
}

/**
 * 批量上传知识库文档（多文件）
 */
export async function uploadDocumentsBatch(files: File[], sourceType?: string, subCategory?: string): Promise<BatchUploadResponse> {
  const formData = new FormData()
  files.forEach(file => {
    formData.append('files', file)
  })
  if (sourceType) {
    formData.append('source_type', sourceType)
  }
  if (subCategory) {
    formData.append('sub_category', subCategory)
  }

  const response = await fetch(`${API_BASE}/upload/batch`, {
    method: 'POST',
    headers: { ...getAuthHeader() },
    body: formData
  })
  if (!response.ok) {
    throw new Error('批量上传失败')
  }
  return response.json()
}

/**
 * 分块详情
 */
export interface ChunkResponse {
  chunk_id: number
  index: number
  text: string
  tokens: number
  metadata: Record<string, any>
  has_vector: boolean
  vector_text: string | null
}

export interface ChunkListResponse {
  success: boolean
  doc_id: number
  chunks: ChunkResponse[]
  count: number
}

/**
 * 获取文档分块（含向量数据）
 */
export async function getDocumentChunks(docId: number): Promise<ChunkListResponse> {
  const response = await fetch(`${API_BASE}/documents/${docId}/chunks`, {
    headers: { ...getAuthHeader() }
  })
  return response.json()
}

/**
 * 下载文档原文（浏览器原生下载，带进度条）
 *
 * 走「下载票据 + 原生下载」：先经认证换取短期票据，再用票据直链触发下载，
 * 浏览器下载管理器从第一秒起即可见下载进度。
 *
 * 外部来源文档（公众号文章等）没有本地文件，票据端点返回 200 + external +
 * original_url：直接新开页面打开原文链接；API 同步类外部文档（如宏陶商品）
 * 既无本地文件也无原文链接，提示改走操作列「详情」查看。
 */
export async function downloadDocument(docId: number, fallbackName: string, variant?: 'original'): Promise<void> {
  const resp = await fetch(`${API_BASE}/documents/${docId}/download_ticket`, {
    method: 'POST',
    headers: { ...getAuthHeader() }
  })
  if (!resp.ok) {
    const body = await resp.json().catch(() => null)
    throw new Error(body?.detail || body?.error || `下载失败: ${resp.status}`)
  }
  const { ticket, external, original_url: originalUrl } = await resp.json()
  if (external) {
    if (!originalUrl) {
      throw new Error('该文档来源于 API 同步，无原文文件可下载，请点击操作列「详情」查看')
    }
    window.open(originalUrl as string, '_blank', 'noopener')
    return
  }
  if (!ticket) throw new Error('获取下载票据失败')
  triggerNativeDownload(
    `${API_BASE}/documents/${docId}/download?ticket=${encodeURIComponent(ticket)}${variant ? `&variant=${variant}` : ''}`,
    fallbackName
  )
}

/**
 * 搜索知识库文档（混合检索：向量 + FTS5 + RRF）
 * @param source_type 顶级分类代号，限定搜索范围（含其下所有子级）
 * @param sub_category 直接选中分类代号，后端展开为含其所有子级；不传时全分类搜索
 */
export async function searchDocuments(
  query: string,
  top_k = 10,
  source_type?: string,
  sub_category?: string
): Promise<SearchResponse> {
  const response = await fetch(`${API_BASE}/search_documents`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ query, top_k, source_type, sub_category })
  })
  if (!response.ok) {
    const error = await response.json()
    throw new Error(error.error || '搜索失败')
  }
  return response.json()
}

// ========== 分类管理 ==========

export interface CategoryResponse {
  id: number
  source_type: string
  display_name: string | null
  parent_id: number | null
  document_count: number
  created_at: string | null
}

export interface CategoryListResponse {
  items: CategoryResponse[]
}

export interface MoveCategoryResponse {
  success: boolean
  moved_documents?: number
  error?: string
}

/**
 * 获取知识库分类列表
 */
export async function listCategories(): Promise<CategoryListResponse> {
  const response = await fetch(`${API_BASE}/categories`, {
    headers: { ...getAuthHeader() }
  })
  if (!response.ok) {
    throw new Error(`获取分类列表失败: ${response.status}`)
  }
  return response.json()
}

/**
 * 创建知识库分类（英文代号由后端自动生成）
 */
export async function createCategory(displayName: string, parentId?: number | null): Promise<any> {
  const response = await fetch(`${API_BASE}/categories`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ display_name: displayName, parent_id: parentId ?? null })
  })
  const result = await response.json()
  if (!response.ok) {
    throw new Error(result.error || '创建分类失败')
  }
  return result
}

/**
 * 更新分类名称
 */
export async function updateCategory(categoryId: number, displayName: string): Promise<any> {
  const response = await fetch(`${API_BASE}/categories/${categoryId}`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ display_name: displayName })
  })
  const result = await response.json()
  if (!response.ok) {
    throw new Error(result.error || '更新分类失败')
  }
  return result
}

/**
 * 移动分类到目标父分类下（顶级分类不可移动；跨顶级移动时后端同步回填子树文档 source_type）
 */
export async function moveCategory(categoryId: number, targetParentId: number): Promise<MoveCategoryResponse> {
  const response = await fetch(`${API_BASE}/categories/${categoryId}/move`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeader()
    },
    body: JSON.stringify({ target_parent_id: targetParentId })
  })
  const result = await response.json()
  if (!response.ok || result.success === false) {
    throw new Error(result.error || '移动分类失败')
  }
  return result
}

/**
 * 删除分类（不删除文档）
 */
export async function deleteCategory(categoryId: number): Promise<ApiResponse> {
  const response = await fetch(`${API_BASE}/categories/${categoryId}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  return response.json()
}
