/**
 * reviewHelpers 纯函数测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ③④ / 4.5）
 *
 * 覆盖：枚举值「值=含义」互转、保存请求体（columns 六键、绝不带 source_meta、
 * source/source_info/connector_id 保留、可用智能体传法与现有审核弹框一致）、
 * 单表入库的三种结果（saved / updated / 服务端判重命中 existing）、表名必填校验、
 * 状态集合与汇总计数、推断入口条件、恢复字段按原始顺序合并、更新差异的新增字段。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'

const api = vi.hoisted(() => ({
  saveSchema: vi.fn(),
  updateSchema: vi.fn(),
}))

vi.mock('@/api/dataSource', () => ({
  saveSchema: api.saveSchema,
  updateSchema: api.updateSchema,
}))

import type { ColumnInfo, SchemaInfo } from '@/api/dataSource'
import type { ReviewItem } from '@/components/dataSource/reviewTypes'
import {
  agentScopeSummary,
  badgeFor,
  buildSchemaPayload,
  diffNewColumns,
  enumDisplayText,
  findEmptyTableName,
  formatEnumEntry,
  hasEnoughForRelations,
  isSavable,
  isTerminalStatus,
  keptColumns,
  mergeRestoredColumns,
  parseEnumEntry,
  persistReviewItem,
  savableItems,
  semanticNameSource,
  summarizeReview,
} from '@/components/dataSource/reviewHelpers'

// ===== 测试数据 =====

function col(name: string, overrides: Partial<ColumnInfo> = {}): ColumnInfo {
  return {
    name,
    semantic_name: name,
    data_type: 'text',
    description: '',
    enum_values: [],
    sample_values: [],
    ...overrides,
  }
}

function item(key: string, overrides: Partial<ReviewItem> = {}): ReviewItem {
  return {
    key,
    sourceType: 'file',
    sourceLabel: `文件.xlsx · ${key}`,
    schema: {
      table_name: `t_${key}`,
      description: '',
      source_info: 'file:/tmp/a.xlsx',
      columns: [col('a'), col('b')],
    },
    status: 'ready',
    removedColumns: [],
    existing: null,
    error: '',
    editedColumns: [],
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

// ===== 枚举值互转 =====

describe('枚举值「值=含义」互转', () => {
  it('按第一个「=」拆分值和含义', () => {
    expect(parseEnumEntry('0=正常')).toEqual({ value: '0', label: '正常' })
    expect(parseEnumEntry('仅退款=Refund only')).toEqual({ value: '仅退款', label: 'Refund only' })
    expect(parseEnumEntry('a=b=c')).toEqual({ value: 'a', label: 'b=c' })
  })

  it('没有「=」的只有值；「=」在开头的整串当值（与原型 eq>0 判断一致）', () => {
    expect(parseEnumEntry('华东')).toEqual({ value: '华东', label: '' })
    expect(parseEnumEntry('=x')).toEqual({ value: '=x', label: '' })
  })

  it('有含义写成「值=含义」，无含义就是值本身；展示文字为「值 含义」', () => {
    expect(formatEnumEntry({ value: '0', label: '正常' })).toBe('0=正常')
    expect(formatEnumEntry({ value: '仅退款', label: '' })).toBe('仅退款')
    expect(enumDisplayText('0=正常')).toBe('0 正常')
    expect(enumDisplayText('华东')).toBe('华东')
  })
})

// ===== 状态与集合 =====

describe('状态集合与校验', () => {
  it('isSavable：待审核才入库；已存在的表选跳过不计入，选更新计入', () => {
    expect(isSavable(item('a'))).toBe(true)
    expect(isSavable(item('b', { status: 'parsing' }))).toBe(false)
    expect(isSavable(item('c', { status: 'saved' }))).toBe(false)
    expect(isSavable(item('d', { existing: { docId: 1, choice: 'skip' } }))).toBe(false)
    expect(isSavable(item('e', { existing: { docId: 1, choice: 'update' } }))).toBe(true)
    expect(savableItems([item('a'), item('b', { status: 'stopped' }), item('d', { existing: { docId: 9, choice: 'skip' } })]).map(i => i.key)).toEqual(['a'])
  })

  it('findEmptyTableName：待入库表中第一张表名为空（trim）的表；跳过的已存在表不参与校验', () => {
    const items = [
      item('a', { schema: { table_name: '', description: '', source_info: '', columns: [] } }),
      item('b'),
    ]
    expect(findEmptyTableName(items)?.key).toBe('a')
    expect(findEmptyTableName([item('a', { schema: { table_name: '  ', description: '', source_info: '', columns: [] } })])?.key).toBe('a')
    expect(findEmptyTableName([item('a', { schema: { table_name: '表名', description: '', source_info: '', columns: [] } })])).toBeNull()
    // 已存在选跳过：表名为空也不拦
    expect(findEmptyTableName([item('x', { existing: { docId: 1, choice: 'skip' }, schema: { table_name: '', description: '', source_info: '', columns: [] } })])).toBeNull()
  })

  it('isTerminalStatus：终态为已入库/已更新/已跳过/失败/未解析', () => {
    for (const s of ['saved', 'updated', 'skipped', 'failed', 'stopped'] as const) {
      expect(isTerminalStatus(s)).toBe(true)
    }
    for (const s of ['parsing', 'ready', 'saving'] as const) {
      expect(isTerminalStatus(s)).toBe(false)
    }
  })
})

// ===== 保存请求体 =====

describe('buildSchemaPayload 请求体', () => {
  const schemaWithMeta: SchemaInfo = {
    connector_id: 'c1',
    source: { filename: 'a.xlsx' },
    table_name: 'nov_sales',
    description: '销售明细',
    source_info: 'file:/tmp/a.xlsx',
    columns: [
      col('a', { enum_values: ['0=正常', '1'], sample_values: ['0', '1'] }),
      col('b'),
      col('c'),
    ],
    source_meta: { table_comment: '', columns: [{ name: 'a', semantic_name_source: 'sample' }] },
  }

  it('columns 只含六个键，绝不带 source_meta', () => {
    const payload = buildSchemaPayload(item('a', { schema: schemaWithMeta }))
    expect(Object.keys(payload.columns[0]).sort()).toEqual(
      ['data_type', 'description', 'enum_values', 'name', 'sample_values', 'semantic_name'].sort()
    )
    expect('source_meta' in payload).toBe(false)
    // enum/sample 缺省时补空数组
    expect(payload.columns[1].enum_values).toEqual([])
    expect(payload.columns[1].sample_values).toEqual([])
  })

  it('source/source_info/connector_id 原样保留；表名描述取当前编辑值', () => {
    const it0 = item('a', { schema: { ...schemaWithMeta, table_name: 'renamed', description: '新的说明' } })
    const payload = buildSchemaPayload(it0)
    expect(payload.source).toEqual({ filename: 'a.xlsx' })
    expect(payload.source_info).toBe('file:/tmp/a.xlsx')
    expect(payload.connector_id).toBe('c1')
    expect(payload.table_name).toBe('renamed')
    expect(payload.description).toBe('新的说明')
  })

  it('只提交保留的字段（已删除的不进请求体）', () => {
    const it0 = item('a', { schema: schemaWithMeta, removedColumns: [col('b')] })
    expect(keptColumns(it0).map(c => c.name)).toEqual(['a', 'c'])
    expect(buildSchemaPayload(it0).columns.map(c => c.name)).toEqual(['a', 'c'])
  })

  it('可用智能体：非空随新表提交，空数组不提交（与现有审核弹框一致）', () => {
    const withIds = buildSchemaPayload(item('a'), ['sales', 'main'])
    expect(withIds.allowed_agent_ids).toEqual(['sales', 'main'])
    const shared = buildSchemaPayload(item('a'), [])
    expect('allowed_agent_ids' in shared).toBe(false)
    const noArg = buildSchemaPayload(item('a'))
    expect('allowed_agent_ids' in noArg).toBe(false)
  })
})

// ===== 恢复字段原始顺序与更新差异 =====

describe('mergeRestoredColumns 与 diffNewColumns', () => {
  it('恢复字段按 source_meta.columns 原始顺序插回；不在 source_meta 的列排在末尾', () => {
    const withMeta = item('a', {
      schema: {
        table_name: 't_a',
        description: '',
        source_info: '',
        columns: [col('a'), col('c')],
        source_meta: {
          table_comment: '',
          columns: [
            { name: 'a', semantic_name_source: 'header' },
            { name: 'b', semantic_name_source: 'header' },
            { name: 'c', semantic_name_source: 'header' },
          ],
        },
      },
      removedColumns: [col('b')],
    })
    expect(mergeRestoredColumns(withMeta).map(c => c.name)).toEqual(['a', 'b', 'c'])

    // 没有 source_meta（如老数据）：保持当前顺序，恢复的追加到末尾
    const noMeta = item('b', {
      schema: { table_name: 't_b', description: '', source_info: '', columns: [col('x'), col('z')] },
      removedColumns: [col('y')],
    })
    expect(mergeRestoredColumns(noMeta).map(c => c.name)).toEqual(['x', 'z', 'y'])
  })

  it('diffNewColumns：本次上传里已注册表没有的字段；没有已注册字段列表时为空', () => {
    // item 默认 columns = [a, b]
    expect(diffNewColumns(item('a', { existing: { docId: 1, choice: 'update', registeredColumnNames: ['a', 'b'] } }))).toEqual([])
    expect(diffNewColumns(item('a', { existing: { docId: 1, choice: 'update', registeredColumnNames: ['a'] } }))).toEqual(['b'])
    expect(diffNewColumns(item('a', { existing: { docId: 1, choice: 'update' } }))).toEqual([])
    expect(diffNewColumns(item('a'))).toEqual([])
  })
})

// ===== 单表入库 =====

describe('persistReviewItem 单表入库', () => {
  it('新表走 saveSchema，可用智能体随表提交，返回 saved 与新 doc_id', async () => {
    api.saveSchema.mockResolvedValue({ success: true, doc_id: 11 })
    const it0 = item('a')
    const outcome = await persistReviewItem(it0, ['sales'])
    expect(outcome).toEqual({ result: 'saved', docId: 11 })
    expect(api.updateSchema).not.toHaveBeenCalled()
    expect(api.saveSchema).toHaveBeenCalledTimes(1)
    const payload = api.saveSchema.mock.calls[0][0]
    expect(payload.table_name).toBe('t_a')
    expect(payload.allowed_agent_ids).toEqual(['sales'])
  })

  it('服务端判重命中（existing:true）返回 existing 与已注册 doc_id，不算保存', async () => {
    api.saveSchema.mockResolvedValue({ success: true, doc_id: 9, existing: true })
    const outcome = await persistReviewItem(item('a'))
    expect(outcome).toEqual({ result: 'existing', docId: 9 })
    expect(api.updateSchema).not.toHaveBeenCalled()
  })

  it('已存在的表选更新走 updateSchema(docId)，不带可用智能体名单（保留原设置），返回 updated', async () => {
    api.updateSchema.mockResolvedValue({ success: true })
    const it0 = item('a', { existing: { docId: 42, choice: 'update' } })
    const outcome = await persistReviewItem(it0, ['sales'])
    expect(outcome).toEqual({ result: 'updated', docId: 42 })
    expect(api.saveSchema).not.toHaveBeenCalled()
    expect(api.updateSchema).toHaveBeenCalledWith(42, expect.objectContaining({ table_name: 't_a' }))
    expect('allowed_agent_ids' in api.updateSchema.mock.calls[0][1]).toBe(false)
    expect('source_meta' in api.updateSchema.mock.calls[0][1]).toBe(false)
  })

  it('保存失败抛出原始错误，由调用方决定状态与提示', async () => {
    api.saveSchema.mockRejectedValue(new Error('保存数据表失败'))
    await expect(persistReviewItem(item('a'))).rejects.toThrow('保存数据表失败')
  })
})

// ===== 展示映射 =====

describe('展示映射', () => {
  it('badgeFor：各状态映射徽章；待审核区分新表/已存在（选跳过带将跳过）', () => {
    expect(badgeFor(item('a', { status: 'parsing' }))).toMatchObject({ intent: 'neutral', labelKey: 'statusParsing' })
    expect(badgeFor(item('a', { status: 'stopped' }))).toMatchObject({ intent: 'neutral', labelKey: 'statusStopped' })
    expect(badgeFor(item('a', { status: 'skipped' }))).toMatchObject({ intent: 'neutral', labelKey: 'statusSkipped' })
    expect(badgeFor(item('a', { status: 'saving' }))).toMatchObject({ intent: 'info', labelKey: 'statusSaving' })
    expect(badgeFor(item('a', { status: 'failed' }))).toMatchObject({ intent: 'danger', labelKey: 'statusFailed' })
    expect(badgeFor(item('a', { status: 'saved' }))).toMatchObject({ intent: 'success', labelKey: 'statusSaved' })
    expect(badgeFor(item('a', { status: 'updated' }))).toMatchObject({ intent: 'success', labelKey: 'statusUpdated' })
    expect(badgeFor(item('a'))).toMatchObject({ intent: 'primary', labelKey: 'statusNew' })
    expect(badgeFor(item('a', { existing: { docId: 1, choice: 'skip' } }))).toMatchObject({ intent: 'warning', labelKey: 'statusExisting', extraKey: 'statusWillSkip' })
    expect(badgeFor(item('a', { existing: { docId: 1, choice: 'update' } }))).toMatchObject({ intent: 'warning', labelKey: 'statusExisting', extraKey: undefined })
  })

  it('semanticNameSource：取 source_meta 同名列；用户改过该列后返回 null（提示消失）', () => {
    const it0 = item('a', {
      schema: {
        table_name: 't', description: '', source_info: '',
        columns: [col('a'), col('b')],
        source_meta: {
          table_comment: '',
          columns: [
            { name: 'a', semantic_name_source: 'sample' },
            { name: 'b', semantic_name_source: 'comment' },
          ],
        },
      },
    })
    expect(semanticNameSource(it0, 'a')).toBe('sample')
    expect(semanticNameSource(it0, 'b')).toBe('comment')
    expect(semanticNameSource(it0, 'missing')).toBeNull()
    it0.editedColumns.push('a')
    expect(semanticNameSource(it0, 'a')).toBeNull()
  })

  it('agentScopeSummary：全部智能体 / 第一个名称 +N；名称解析不到回落 ID', () => {
    const nameOf = (id: string) => ({ s: '销售助手' })[id]
    expect(agentScopeSummary([], nameOf, '全部智能体')).toBe('全部智能体')
    expect(agentScopeSummary(undefined, nameOf, '全部智能体')).toBe('全部智能体')
    expect(agentScopeSummary(['s'], nameOf, '全部智能体')).toBe('销售助手')
    expect(agentScopeSummary(['s', 'x', 'y'], nameOf, '全部智能体')).toBe('销售助手 +2')
    expect(agentScopeSummary(['x'], undefined, '全部智能体')).toBe('x')
  })
})

// ===== ④ 汇总 =====

describe('summarizeReview 与推断入口', () => {
  it('汇总新入库、更新、跳过、失败；跳过含已跳过/未解析/选跳过的已存在表', () => {
    const items = [
      item('a', { status: 'saved' }),
      item('b', { status: 'updated' }),
      item('c', { status: 'skipped' }),
      item('d', { status: 'stopped' }),
      item('e', { existing: { docId: 1, choice: 'skip' } }),
      item('f', { status: 'failed' }),
      item('g', { status: 'parsing' }),
    ]
    expect(summarizeReview(items)).toEqual({ saved: 1, updated: 1, skipped: 3, failed: 1 })
  })

  it('推断入口：本批两张以上（含更新）的表已入库时显示', () => {
    expect(hasEnoughForRelations([item('a', { status: 'saved' })])).toBe(false)
    expect(hasEnoughForRelations([item('a', { status: 'saved' }), item('b', { status: 'skipped' })])).toBe(false)
    expect(hasEnoughForRelations([item('a', { status: 'saved' }), item('b', { status: 'saved' })])).toBe(true)
    expect(hasEnoughForRelations([item('a', { status: 'saved' }), item('b', { status: 'updated' })])).toBe(true)
  })
})
