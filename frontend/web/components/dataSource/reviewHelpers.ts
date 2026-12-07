/**
 * ③ 审核并入库 / ④ 完成 的纯函数：请求体构造、校验、枚举值互转、汇总计数与展示映射。
 * 单表入库的 persistReviewItem 是 ③ 批量保存与 ④ 失败重试共用的唯一实现。
 */
import { saveSchema, updateSchema, type ColumnInfo, type SchemaInfo } from '@/api/dataSource'
import type { ReviewBadge, ReviewItem } from './reviewTypes'

// ===== 枚举值：「值=含义」字符串与「值/含义」互转（存储格式不变：字符串数组） =====

export interface EnumEntry {
  value: string
  label: string
}

/** 按第一个「=」拆分；没有「=」或「=」在开头的只有值 */
export function parseEnumEntry(raw: string): EnumEntry {
  const eq = raw.indexOf('=')
  return eq > 0 ? { value: raw.slice(0, eq), label: raw.slice(eq + 1) } : { value: raw, label: '' }
}

/** 有含义写成「值=含义」，无含义就是值本身 */
export function formatEnumEntry(entry: EnumEntry): string {
  return entry.label ? `${entry.value}=${entry.label}` : entry.value
}

/** 展示文字「值 含义」，用于悬浮摘要 */
export function enumDisplayText(raw: string): string {
  const p = parseEnumEntry(raw)
  return p.label ? `${p.value} ${p.label}` : p.value
}

// ===== 状态与集合 =====

const TERMINAL_STATUSES: readonly ReviewItem['status'][] = ['saved', 'updated', 'skipped', 'failed', 'stopped']

export function isTerminalStatus(status: ReviewItem['status']): boolean {
  return TERMINAL_STATUSES.includes(status)
}

/**
 * 已落定：终态，或选「跳过」的已存在表（待审核但不参与入库，也不会再变化）。
 * ③ 的 finished 以「全部落定」为准。
 */
export function isSettled(item: ReviewItem): boolean {
  return isTerminalStatus(item.status)
    || (item.status === 'ready' && !!item.existing && item.existing.choice === 'skip')
}

/** 待入库：待审核，且已存在的表仅在选「更新字段」时入库（选跳过不计入确认入库的张数） */
export function isSavable(item: ReviewItem): boolean {
  return item.status === 'ready' && (!item.existing || item.existing.choice === 'update')
}

export function savableItems(items: ReviewItem[]): ReviewItem[] {
  return items.filter(isSavable)
}

/** 表名必填：待入库的表中第一张表名（trim 后）为空的表 */
export function findEmptyTableName(items: ReviewItem[]): ReviewItem | null {
  return savableItems(items).find(it => !it.schema.table_name.trim()) || null
}

// ===== 展示映射 =====

/** 保存时只提交保留的字段 */
export function keptColumns(item: ReviewItem): ColumnInfo[] {
  const removed = new Set(item.removedColumns.map(c => c.name))
  return item.schema.columns.filter(c => !removed.has(c.name))
}

/**
 * 恢复被删除字段时按 source_meta.columns 的原始顺序插回（撤销与全部恢复都用它）。
 * 返回 columns + removedColumns 合并后的完整字段列表；不在 source_meta 里的列排在末尾（保持相对顺序）。
 */
export function mergeRestoredColumns(item: ReviewItem): ColumnInfo[] {
  const originalOrder = item.schema.source_meta?.columns.map(c => c.name) ?? []
  const indexOf = (name: string) => {
    const idx = originalOrder.indexOf(name)
    return idx >= 0 ? idx : originalOrder.length
  }
  return [...item.schema.columns, ...item.removedColumns]
    .map((col, i) => ({ col, order: indexOf(col.name), i }))
    .sort((a, b) => a.order - b.order || a.i - b.i)
    .map(e => e.col)
}

/** 选「更新字段」时的差异表：本次上传里已注册表没有的字段 */
export function diffNewColumns(item: ReviewItem): string[] {
  const registered = item.existing?.registeredColumnNames
  if (!registered) return []
  const known = new Set(registered)
  return item.schema.columns.filter(c => !known.has(c.name)).map(c => c.name)
}

/** 语义名称推断依据：取 source_meta 同名列；用户改过该列后返回 null（提示消失）。标记不入库 */
export function semanticNameSource(item: ReviewItem, colName: string): 'comment' | 'header' | 'sample' | 'none' | null {
  if (item.editedColumns.includes(colName)) return null
  return item.schema.source_meta?.columns.find(c => c.name === colName)?.semantic_name_source ?? null
}

export function columnKeyFlags(item: ReviewItem, colName: string): { isPrimaryKey: boolean; isForeignKey: boolean } {
  const meta = item.schema.source_meta?.columns.find(c => c.name === colName)
  return { isPrimaryKey: !!meta?.is_primary_key, isForeignKey: !!meta?.is_foreign_key }
}

/** 状态徽章：终态按状态；待审核时区分新表 / 已存在 */
export function badgeFor(item: ReviewItem): ReviewBadge {
  switch (item.status) {
    case 'parsing': return { intent: 'neutral', labelKey: 'statusParsing' }
    case 'stopped': return { intent: 'neutral', labelKey: 'statusStopped' }
    case 'skipped': return { intent: 'neutral', labelKey: 'statusSkipped' }
    case 'saving': return { intent: 'info', labelKey: 'statusSaving' }
    case 'failed': return { intent: 'danger', labelKey: 'statusFailed' }
    case 'saved': return { intent: 'success', labelKey: 'statusSaved' }
    case 'updated': return { intent: 'success', labelKey: 'statusUpdated' }
  }
  if (item.existing) {
    return {
      intent: 'warning',
      labelKey: 'statusExisting',
      extraKey: item.existing.choice === 'skip' ? 'statusWillSkip' : undefined,
    }
  }
  return { intent: 'primary', labelKey: 'statusNew' }
}

/** 可用智能体摘要（与列表页口径一致）：全部智能体 / 第一个名称 +N；名称解析不到回落 ID */
export function agentScopeSummary(
  ids: string[] | null | undefined,
  nameOf: ((id: string) => string | undefined) | undefined,
  allLabel: string
): string {
  if (!ids || ids.length === 0) return allLabel
  const first = (nameOf && nameOf(ids[0])) || ids[0]
  return ids.length === 1 ? first : `${first} +${ids.length - 1}`
}

// ===== 请求体构造（与现有 Schema 审核弹框的保存逻辑一致） =====

/**
 * 保存/更新共用的表结构载荷：columns 只含 name/semantic_name/data_type/description/
 * enum_values/sample_values 六个键，绝不带 source_meta（4.5 约定，只用于审核展示）；
 * source/source_info/connector_id 原样保留。allowedAgentIds 非空时随新表提交，
 * 空数组（全部智能体）与 undefined（更新已有表）都不提交该字段。
 */
export function buildSchemaPayload(item: ReviewItem, allowedAgentIds?: string[]): SchemaInfo & { allowed_agent_ids?: string[] } {
  // source_meta 只用于审核页展示（主外键保护、推断依据标记），不入库
  const { source_meta: _sourceMeta, ...schema } = item.schema
  return {
    ...schema,
    columns: keptColumns(item).map(c => ({
      name: c.name,
      semantic_name: c.semantic_name,
      data_type: c.data_type,
      description: c.description,
      enum_values: c.enum_values ?? [],
      sample_values: c.sample_values ?? [],
    })),
    ...(allowedAgentIds && allowedAgentIds.length > 0 ? { allowed_agent_ids: allowedAgentIds } : {}),
  }
}

export type PersistResult = 'saved' | 'updated' | 'existing'

export interface PersistOutcome {
  result: PersistResult
  /** saved=新写入的 doc_id / updated、existing=已注册文档的 id */
  docId?: number
}

/**
 * 单张表入库：新表走 saveSchema（可用智能体随表提交），已存在的表选「更新字段」走
 * updateSchema(docId)（不提交可用智能体名单，保留原设置）。失败抛出原始错误，
 * 由调用方决定状态与提示。③ 的批量保存与 ④ 的失败重试共用。
 * 服务端判重命中（existing === true）没有写入：result='existing'，由调用方把该项标为
 * 已存在并回到待审核，让用户选择跳过或更新字段。
 */
export async function persistReviewItem(item: ReviewItem, allowedAgentIds?: string[]): Promise<PersistOutcome> {
  if (item.existing && item.existing.choice === 'update') {
    await updateSchema(item.existing.docId, buildSchemaPayload(item))
    return { result: 'updated', docId: item.existing.docId }
  }
  const saved = await saveSchema(buildSchemaPayload(item, allowedAgentIds))
  if (saved.existing === true) {
    return { result: 'existing', docId: saved.doc_id }
  }
  return { result: 'saved', docId: saved.doc_id }
}

// ===== ④ 汇总 =====

export interface ReviewSummary {
  saved: number
  updated: number
  skipped: number
  failed: number
}

/** 完成页汇总：跳过含已跳过、未解析与选「跳过」的已存在表；解析中的表不计入 */
export function summarizeReview(items: ReviewItem[]): ReviewSummary {
  const summary: ReviewSummary = { saved: 0, updated: 0, skipped: 0, failed: 0 }
  for (const it of items) {
    if (it.status === 'saved') summary.saved += 1
    else if (it.status === 'updated') summary.updated += 1
    else if (it.status === 'failed') summary.failed += 1
    else if (it.status === 'skipped' || it.status === 'stopped') summary.skipped += 1
    else if (it.status === 'ready' && it.existing && it.existing.choice === 'skip') summary.skipped += 1
  }
  return summary
}

/** 完成页的关联推断入口：本批两张以上（含已更新）的表已入库时显示 */
export function hasEnoughForRelations(items: ReviewItem[]): boolean {
  return items.filter(it => it.status === 'saved' || it.status === 'updated').length >= 2
}
