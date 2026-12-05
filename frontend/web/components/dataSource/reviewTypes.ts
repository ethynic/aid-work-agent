/**
 * 导入向导 ③ 审核并入库 / ④ 完成 的共享数据模型。
 * 字段编辑状态都在 ReviewItem 上；请求体构造与校验等纯函数见 reviewHelpers.ts。
 */
import type { ColumnInfo, SchemaInfo } from '@/api/dataSource'

/**
 * 审核表状态：
 * parsing=解析中 / ready=待审核 / saving=入库中 / saved=已入库 / updated=已更新 /
 * skipped=已跳过 / failed=失败 / stopped=未解析（解析被停止）
 */
export type ReviewStatus = 'parsing' | 'ready' | 'saving' | 'saved' | 'updated' | 'skipped' | 'failed' | 'stopped'

export interface ReviewItem {
  /** 批内唯一：文件用 文件key+工作表名；数据库用 连接器id+表名 */
  key: string
  sourceType: 'file' | 'database'
  /** 左列表副标题：文件名 · 工作表 / 连接器名 · 表名 */
  sourceLabel: string
  /** 左列表用的短来源名：文件=工作表名 / 数据库=连接器名（详情「来源: …」仍用完整的 sourceLabel） */
  listLabel?: string
  /** 用户可编辑 table_name/description/columns；source_meta 只用于展示（主外键、推断依据），不入库 */
  schema: SchemaInfo
  status: ReviewStatus
  /** 用户删除的字段（仅数据库表），可撤销；保存时只提交保留的字段 */
  removedColumns: ColumnInfo[]
  /** 文件重复表：命中已注册表，choice 为入库前的处理方式（默认跳过） */
  existing: ExistingTableInfo | null
  /** failed 时的原因 */
  error: string
  /** 用户改过语义名称的列名：推断依据提示随之消失；仅用于审核展示，不入库 */
  editedColumns: string[]
  /** 本批入库成功后记录的文档 id（④ 的「设置」要带上）；更新已有表时用 existing.docId，不重复记 */
  docId?: number
}

/**
 * 已注册表命中信息（文件判重预检 / 服务端判重命中 / 源失效重新上传）。
 * importedAt / registeredCols / registeredColumnNames / sourceMissing / newColumns
 * 由展示信息查询（listSchemas）补齐，有数据才显示。
 */
export interface ExistingTableInfo {
  docId: number
  choice: 'skip' | 'update'
  /** 已注册表的导入时间（展示格式化后的字符串） */
  importedAt?: string
  /** 已注册表现有字段数 */
  registeredCols?: number
  /** 已注册表的字段名列表（选「更新字段」时的差异表用它算新增字段） */
  registeredColumnNames?: string[]
  /** 原来源文件已失效（source_status === 'missing'） */
  sourceMissing?: boolean
  /** 本次上传新增的字段（已注册表没有的），差异表标「+ 新增字段」 */
  newColumns?: string[]
}

export type ReviewBadgeIntent = 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral'

/** 左列表/完成页状态徽章：intent 对应 BaseBadge，labelKey 是 dataSource.review 下的文案键名 */
export interface ReviewBadge {
  intent: ReviewBadgeIntent
  labelKey: string
  /** 附加说明键名（已存在且选跳过时的「将跳过」） */
  extraKey?: string
}
