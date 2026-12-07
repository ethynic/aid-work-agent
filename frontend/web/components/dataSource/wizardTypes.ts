/**
 * 导入向导内部共享类型与展示工具。
 * 仅向导相关组件使用；不引入运行时依赖。
 */
import type { SchemaInfo, SheetValidation } from '@/api/dataSource'

/** 向导里一个待解析文件的完整状态（校验结果与勾选/表头行草稿都挂在文件上） */
export interface WizardFile {
  /** 去重键：文件名 + 大小 + 修改时间 */
  key: string
  file: File
  name: string
  sizeText: string
  /** idle=未解析 parsing=解析中 needs-confirm=等待确认/展示校验 done=全部可导入已解析 failed=解析失败 */
  stage: 'idle' | 'parsing' | 'needs-confirm' | 'done' | 'failed'
  /** needs_confirmation 事件回传的 file_id，确认导入时回传后端 */
  fileId: string
  errorMsg: string
  sheets: SheetValidation[]
  /** 每张工作表是否勾选导入（error 表恒为 false） */
  selected: Record<string, boolean>
  /** 每张工作表卡片是否展开 */
  open: Record<string, boolean>
  /** 每张工作表用户选择的表头行（默认取系统检测值） */
  headerRow: Record<string, number>
  /** 工作表名 → 已解析出的 schema 缓存：上一步回退后重建审核项复用，不重新触发解析 */
  parsedSchemas: Record<string, SchemaInfo>
}

/** 文件大小展示：1MB 以上保留一位小数，否则取 KB 整数 */
export function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

/** 千分位（不依赖运行环境的 Intl 实现，保证测试与展示一致）；-1 表示未知，显示 — */
export function formatRowCount(n: number): string {
  if (n === -1) return '—'
  return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/** 连接器数据库类型展示名 */
export function dbTypeLabel(dbType: string): string {
  return dbType === 'postgresql' ? 'PostgreSQL' : 'MySQL'
}
