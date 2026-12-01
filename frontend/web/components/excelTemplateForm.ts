import type { ColumnAction, DraftBody, FormulaReview, FormulaTarget, Mapping, Snapshot, TableBinding, ValueKind, ValueSpec } from '@/api/excelTemplates'

interface ValueRow extends ValueSpec { key: string; label: string }
interface FieldRow extends ValueRow { sheet: string; cell: string }
interface ColumnRow extends ValueRow { column: string }
export interface TableRow {
  key: string
  label: string
  sheet: string
  area: string
  min: string
  max: string
  resize: TableBinding['resize']
  empty: TableBinding['empty_rows']
  columns: ColumnRow[]
  actions: Record<string, ColumnAction>
}
export interface FormulaReviewForm { mode: FormulaReview['mode'] | ''; targets: FormulaTarget[] }
export interface EditorForm { title: string; fileId: string; fields: FieldRow[]; tables: TableRow[]; formulaReview: FormulaReviewForm }

export function valueRow(key = '', label = '', spec?: ValueSpec): ValueRow {
  return { key, label, type: spec?.type || 'text', required: spec?.required || false }
}
export function tableRow(): TableRow {
  return { key: '', label: '', sheet: '', area: '', min: '0', max: '', resize: 'fixed', empty: null, columns: [], actions: {} }
}
export function toForm(title: string, fileId: string, snapshot?: Snapshot | null): EditorForm {
  if (!snapshot) return { title, fileId, fields: [], tables: [], formulaReview: { mode: '', targets: [] } }
  const { labels, field_contract: contract, mapping } = snapshot
  return {
    title, fileId: snapshot.file_id,
    formulaReview: { mode: snapshot.formula_review?.mode || '', targets: (snapshot.formula_review?.targets || []).map(target => ({ ...target })) },
    fields: Object.entries(contract.fields).map(([key, spec]) => ({
      ...valueRow(key, labels['field:' + key], spec),
      sheet: mapping.fields[key]?.sheet || '', cell: mapping.fields[key]?.cell || '',
    })),
    tables: Object.entries(contract.tables).map(([key, spec]) => {
      const target = mapping.tables[key]
      return {
        ...tableRow(), key, label: labels['table:' + key] || '', min: String(spec.min_rows), max: String(spec.max_rows ?? ''),
        sheet: target?.sheet || '', area: target?.area || '', resize: target?.resize || 'fixed',
        empty: target?.empty_rows ?? null, actions: { ...target?.column_actions },
        columns: Object.entries(spec.columns).map(([column, columnSpec]) => ({
          ...valueRow(column, labels['table:' + key + ':' + column], columnSpec), column: target?.columns[column] || '',
        })),
      }
    }),
  }
}
export function coordinate(raw: string) {
  const match = /^([A-Z]{1,3})([1-9][0-9]{0,6})$/.exec(raw.trim().replace(/\$/g, '').toUpperCase())
  if (!match) return null
  const column = [...match[1]].reduce((n, name) => n * 26 + name.charCodeAt(0) - 64, 0)
  const row = Number(match[2])
  return column <= 16384 && row <= 1048576 ? { column, row, address: match[0] } : null
}
export function range(raw: string) {
  const [first, last = first, extra] = raw.split(':')
  const start = coordinate(first)
  const end = coordinate(last)
  return extra === undefined && start && end && start.column <= end.column && start.row <= end.row ? { start, end } : null
}
export function columnLabel(index: number): string {
  let name = ''
  for (let num = index; num > 0; num = Math.floor((num - 1) / 26)) name = String.fromCharCode(65 + (num - 1) % 26) + name
  return name
}

export function makeDraft(form: EditorForm, revision: number): DraftBody {
  const mapping: Mapping = { fields: {}, tables: {} }
  const labels: Record<string, string> = {}
  const { mode, targets } = form.formulaReview
  const draft: DraftBody = { title: form.title.trim(), file_id: form.fileId, revision, field_contract: { fields: {}, tables: {} }, mapping, labels,
    formula_review: mode ? { mode, targets: mode === 'verify_results' ? targets.map(target => ({ sheet: target.sheet, cell: coordinate(target.cell)?.address || target.cell.trim() })) : [] } : null }
  const kinds = (row: { type: ValueKind; required: boolean }) => ({ type: row.type, required: row.required })
  for (const field of form.fields) {
    const key = field.key.trim()
    draft.field_contract.fields[key] = kinds(field)
    if (field.label.trim()) labels['field:' + key] = field.label.trim()
    if (field.sheet || field.cell) mapping.fields[key] = { sheet: field.sheet, cell: field.cell.trim().toUpperCase() }
  }
  for (const table of form.tables) {
    const key = table.key.trim()
    const columns = Object.fromEntries(table.columns.map(column => [column.key.trim(), kinds(column)]))
    draft.field_contract.tables[key] = { columns, min_rows: Number(table.min), max_rows: table.max ? Number(table.max) : null }
    if (table.label.trim()) labels['table:' + key] = table.label.trim()
    for (const column of table.columns) {
      if (column.label.trim()) labels['table:' + key + ':' + column.key.trim()] = column.label.trim()
    }
    if (!table.sheet && !table.area) continue
    const used = Object.fromEntries(table.columns.filter(column => column.column.trim())
      .map(column => [column.key.trim(), column.column.trim().toUpperCase()]))
    const bounds = range(table.area)
    const actions = Object.fromEntries(Object.entries(table.actions).filter(([column]) => {
      const number = coordinate(column + '1')?.column || 0
      return !Object.values(used).includes(column) && bounds && bounds.start.column <= number && number <= bounds.end.column
    }))
    const sampleRows = bounds && table.resize === 'whole_rows' && bounds.end.row - bounds.start.row < 10000
      ? Array.from({ length: bounds.end.row - bounds.start.row + 1 }, (_, index) => bounds.start.row + index)
      : null
    mapping.tables[key] = { sheet: table.sheet, area: table.area.trim().toUpperCase(), resize: table.resize,
      sample_rows: sampleRows, columns: used, column_actions: actions, empty_rows: table.empty }
  }
  return draft
}
export function invalidKeys(form: EditorForm) {
  return [[...form.fields, ...form.tables], ...form.tables.map(table => table.columns)].some(rows => {
    const keys = rows.map(row => row.key.trim())
    return new Set(keys).size !== keys.length || keys.some(key => ['__proto__', 'constructor', 'prototype'].includes(key) || !/^[A-Za-z_][A-Za-z0-9_]{0,59}$/.test(key))
  })
}

export function editableContract(snapshot: Snapshot) {
  const { field_contract: contract, mapping } = snapshot
  return {
    fields: Object.fromEntries(Object.entries(contract.fields).filter(([key]) => Object.prototype.hasOwnProperty.call(mapping.fields, key))),
    tables: Object.fromEntries(Object.entries(contract.tables).map(([key, table]) => [key, {
      ...table,
      columns: Object.fromEntries(Object.entries(table.columns).filter(([column]) => Object.prototype.hasOwnProperty.call(mapping.tables[key]?.columns || {}, column))),
    }])),
  }
}
