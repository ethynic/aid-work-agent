import { getAuthHeader } from '@/api/auth'
import { resolveApiUrl } from '@/platform/urlResolver'

const ROOT = import.meta.env.VITE_API_BASE_URL || '/api'

export type ValueKind = 'auto' | 'text' | 'number' | 'integer' | 'boolean' | 'date' | 'datetime'
export type CellValue = string | number | boolean | null
export type ColumnAction = 'keep_formula' | 'keep_fixed' | 'clear'
export interface ValueSpec { type: ValueKind; required: boolean }
export interface FieldContract {
  fields: Record<string, ValueSpec>
  tables: Record<string, { columns: Record<string, ValueSpec>; min_rows: number; max_rows: number | null }>
}
export interface FieldBinding { sheet: string; cell: string }
export interface TableBinding {
  sheet: string
  area: string
  resize: 'fixed' | 'whole_rows'
  sample_rows?: number[] | null
  columns: Record<string, string>
  column_actions: Record<string, ColumnAction>
  empty_rows: 'remove' | 'keep_blank' | null
}
export interface Mapping { fields: Record<string, FieldBinding>; tables: Record<string, TableBinding> }
export interface InspectionSheet {
  name: string
  merged_ranges: string[]
  formulas: { address: string; formula: string | null; cache_status: string }[]
  formula_count?: number
  detail_candidates: { area: string; kind: string }[]
  field_anchors: { label: string; label_cell: string; anchor: string }[]
}
export interface Snapshot {
  file_id: string
  template_sha256: string
  field_contract: FieldContract
  mapping: Mapping
  labels: Record<string, string>
  inspection: { sheets: InspectionSheet[]; features: string[] }
  diagnostics?: { part: 'fields' | 'tables'; key: string; sheet?: string; target?: string; message: string }[]
  formula_review?: FormulaReview | null
  version?: number
  published_at?: string
}
export interface Binding {
  template_key: string
  title: string
  revision: number
  draft: Snapshot | null
  active: Snapshot | null
  previous: Snapshot | null
}
export interface DraftBody { title: string; revision: number; file_id: string; field_contract: FieldContract; mapping: Mapping; labels: Record<string, string>; formula_review?: FormulaReview | null }
export interface TemplateData { fields: Record<string, CellValue>; tables: Record<string, Record<string, CellValue>[]> }
export interface FormulaTarget { sheet: string; cell: string }
export interface FormulaReview { mode: 'preserve' | 'verify_results'; targets: FormulaTarget[] }
export interface FormulaCheck extends FormulaTarget { expected: number }
export interface FormulaProof extends FormulaTarget {
  formula: string | null
  cache_status: string
  reference_check: string
}
export interface Artifact {
  id: string
  file_name: string
  size_bytes: number
  download_url: string
  revision: number | null
  version: number | null
  confirmed_at: string | null
  expires_at: string
  report: {
    table_row_counts: Record<string, number>
    formula_status: string
    coverage?: string[]
    table_output_slots?: Record<string, number>
    readback?: Record<string, Record<string, { value: CellValue; type: string }>>
    fields?: { key: string; sheet: string; cell: string; input: CellValue; value: CellValue; type: string }[]
    formulas?: FormulaProof[]
    formula_review_status?: 'none' | 'choice_required' | 'targets_required' | FormulaReview['mode']
    formula_checks?: (FormulaCheck & FormulaProof & { actual_cell: string })[]
    confirmation?: { measured: number[]; desktop_confirmed: boolean }
    requires_desktop?: boolean
  }
}
export interface Suggestion extends Mapping {
  revision: number
  evidence: Record<string, string>
  warnings: string[]
  alternatives?: {
    fields: Record<string, { binding: FieldBinding; evidence: string }[]>
    tables: Record<string, { binding: TableBinding; evidence: string }[]>
  }
}
export interface Scenarios {
  revision: number
  scenarios: Record<string, Record<string, number>>
  data: Record<string, TemplateData>
  invalid: Record<string, string>
}

function base(agentId: string) {
  return `${ROOT}/saas/tenant/subagent-excel-templates/${encodeURIComponent(agentId)}`
}

function addressed(agentId: string, key: string) {
  return `${base(agentId)}/${encodeURIComponent(key)}`
}

export class ExcelTemplateApiError extends Error {
  constructor(message: string, readonly code?: string, readonly fieldPath?: string, readonly missing?: string[]) {
    super(message)
  }
}

async function request<T>(url: string, method = 'GET', body?: object): Promise<T> {
  const response = await fetch(resolveApiUrl(url), {
    method,
    headers: { ...getAuthHeader(), ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const result = await response.json().catch(() => ({}))
  if (!response.ok || !result.success) {
    const error = result.detail || result
    throw new ExcelTemplateApiError(error.error || (typeof error === 'string' ? error : `${response.status}`),
      error.error_code, error.field_path, error.missing)
  }
  return result.data
}

export const excelTemplateApi = {
  list: (agent: string) => request<Binding[]>(base(agent)),
  save: (agent: string, key: string | null, body: DraftBody) =>
    request<Binding>(key ? addressed(agent, key) : base(agent), key ? 'PUT' : 'POST', body),
  source: (agent: string, fileId: string) => `${base(agent)}/source/${encodeURIComponent(fileId)}`,
  suggest: (agent: string, key: string, revision: number, hint: string) =>
    request<Suggestion>(`${addressed(agent, key)}/suggest`, 'POST', { revision, hint }),
  scenarioCounts: (agent: string, key: string, revision: number) =>
    request<Record<string, Record<string, number>>>(`${addressed(agent, key)}/scenarios?revision=${revision}`),
  trialData: (agent: string, key: string, revision: number) =>
    request<Scenarios>(`${addressed(agent, key)}/trial-data`, 'POST', { revision }),
  listTrials: (agent: string, key: string, revision: number) =>
    request<Artifact[]>(`${addressed(agent, key)}/trials?revision=${revision}`),
  trial: (agent: string, key: string, revision: number, data: TemplateData, formula_checks: FormulaCheck[]) =>
    request<Artifact>(`${addressed(agent, key)}/trials`, 'POST', { revision, data, formula_checks }),
  confirm: (agent: string, key: string, id: string, revision: number, measured: number[], desktop_confirmed: boolean) =>
    request<Artifact>(`${addressed(agent, key)}/trials/${encodeURIComponent(id)}/confirm`,
      'POST', { revision, measured, desktop_confirmed }),
  publish: (agent: string, key: string, revision: number) =>
    request<Binding>(`${addressed(agent, key)}/publish`, 'POST', { revision }),
  rollback: (agent: string, key: string, revision: number, current_version: number, previous_version: number) =>
    request<Binding>(`${addressed(agent, key)}/rollback`, 'POST', { revision, current_version, previous_version }),
  generate: (agent: string, key: string, data: TemplateData, output_name: string) =>
    request<Artifact>(`${addressed(agent, key)}/generate`, 'POST', { data, output_name: output_name || null }),
}
