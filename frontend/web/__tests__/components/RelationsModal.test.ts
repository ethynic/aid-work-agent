/**
 * RelationsModal 关联关系管理弹框测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 关联关系）
 *
 * 覆盖：已保存列表渲染（基数中文、来源 origin 兜底）、推断结果进入待确认区且默认不勾选
 * （不直接写入已保存列表）、全选与保存选中（请求体只含勾选项）、删除直接生效并 emit changed、
 * 手动添加下拉与字段随表切换、不足 2 张表禁用、请求体 relation_type 为所选基数、
 * scopeTableNames 只推断本批、已注册表分页拉全量。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

enableAutoUnmount(afterEach)

// ===== mocks =====

const api = vi.hoisted(() => ({
  listRelations: vi.fn(),
  listSchemas: vi.fn(),
  inferRelations: vi.fn(),
  batchSaveRelations: vi.fn(),
  addRelation: vi.fn(),
  deleteRelation: vi.fn(),
}))

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}))

vi.mock('vue-toastification', () => ({
  useToast: () => toastMock,
}))

vi.mock('@/api/dataSource', async () => {
  const actual = await vi.importActual<typeof import('@/api/dataSource')>('@/api/dataSource')
  return {
    ...actual,
    listRelations: api.listRelations,
    listSchemas: api.listSchemas,
    inferRelations: api.inferRelations,
    batchSaveRelations: api.batchSaveRelations,
    addRelation: api.addRelation,
    deleteRelation: api.deleteRelation,
  }
})

import RelationsModal from '@/components/dataSource/RelationsModal.vue'

// ===== 测试数据与工具 =====

let nextDocId = 1

function schemaDoc(table_name: string, columns: string[] = ['a', 'b'], summary = '') {
  return {
    id: nextDocId++,
    title: `[数据表] ${table_name}`,
    source_type: 'excel',
    metadata: {
      table_name,
      source_info: `file:/tmp/${table_name}.xlsx`,
      columns: columns.map(name => ({ name, semantic_name: name.toUpperCase(), data_type: 'text', description: '' })),
    },
    created_at: '2026-10-20T00:00:00',
    summary,
  }
}

// 3 张表；listSchemas 每页只返回 1 条，覆盖弹框按 total 翻页拉全量的取法
const TABLES = [
  schemaDoc('ta', ['a', 'x'], '客户表'),
  schemaDoc('tb', ['b', 'y']),
  schemaDoc('tc', ['c']),
]

function mockTablesPerPage() {
  api.listSchemas.mockImplementation(({ page }: any) => Promise.resolve({
    schemas: [TABLES[page - 1]].filter(Boolean),
    total: TABLES.length,
  }))
}

async function mountModal(props: Record<string, any> = {}) {
  const wrapper = mount(RelationsModal, {
    attachTo: document.body,
    props: { visible: true, ...props },
    global: { stubs: { teleport: true } },
  })
  await flushPromises()
  return wrapper
}

function findButtonByText(wrapper: ReturnType<typeof mount>, text: string) {
  return wrapper.findAll('button').find(b => b.text().trim() === text)
}

async function clickButton(wrapper: ReturnType<typeof mount>, text: string) {
  const btn = findButtonByText(wrapper, text)
  if (!btn) throw new Error(`button not found: ${text}`)
  await btn.trigger('click')
  await flushPromises()
}

const confirmSpy = vi.hoisted(() => vi.fn(() => false))

beforeEach(() => {
  vi.clearAllMocks()
  mockTablesPerPage()
  api.listRelations.mockResolvedValue([])
  api.inferRelations.mockResolvedValue([])
  api.batchSaveRelations.mockResolvedValue(undefined)
  api.addRelation.mockResolvedValue(undefined)
  api.deleteRelation.mockResolvedValue(undefined)
  vi.stubGlobal('confirm', confirmSpy)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

// ===== 已保存的关联 =====

describe('已保存的关联列表', () => {
  it('基数显示中文；来源按 origin 展示，缺失时按 relation_type 兜底（存量数据）', async () => {
    api.listRelations.mockResolvedValue([
      { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'many_to_one', origin: 'inferred', description: '' },
      { from_table: 'tc', from_column: 'c', to_table: 'ta', to_column: 'a', relation_type: 'manual' },
      { from_table: 'ta', from_column: 'a', to_table: 'tc', to_column: 'c', relation_type: 'one_to_many', origin: 'manual' },
    ])
    const wrapper = await mountModal()

    expect(wrapper.text()).toContain('已保存的关联（3）')
    const rows = wrapper.findAll('tbody tr')
    // 列顺序：关系、类型、来源、操作
    expect(rows[0].findAll('td')[0].text()).toContain('ta.x')
    expect(rows[0].findAll('td')[0].text()).toContain('→')
    expect(rows[0].findAll('td')[1].text().trim()).toBe('多对一')
    expect(rows[0].findAll('td')[2].text().trim()).toBe('自动推断')
    // 存量数据无 origin：relation_type='manual' → 类型「手动」、来源「手动添加」
    expect(rows[1].findAll('td')[1].text().trim()).toBe('手动')
    expect(rows[1].findAll('td')[2].text().trim()).toBe('手动添加')
    expect(rows[2].findAll('td')[1].text().trim()).toBe('一对多')
    expect(rows[2].findAll('td')[2].text().trim()).toBe('手动添加')

    // 空列表显示「暂无关联关系」
    api.listRelations.mockResolvedValue([])
    const emptyWrapper = await mountModal()
    expect(emptyWrapper.text()).toContain('暂无关联关系')
  })

  it('删除直接生效（无确认框）：调用 deleteRelation、刷新列表并 emit changed', async () => {
    api.listRelations.mockResolvedValue([
      { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'many_to_one', origin: 'inferred' },
    ])
    const wrapper = await mountModal()
    await wrapper.find('[data-test="rel-delete"]').trigger('click')
    await flushPromises()

    // 与设计稿一致不加确认框
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(api.deleteRelation).toHaveBeenCalledTimes(1)
    expect(api.deleteRelation).toHaveBeenCalledWith({
      from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y',
    })
    expect(wrapper.emitted('changed')).toBeTruthy()
  })
})

// ===== 待确认的推断结果 =====

describe('自动推断与保存选中', () => {
  const INFERRED = [
    { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'one_to_many', description: '订单编号，关联订单表' },
    { from_table: 'tb', from_column: 'y', to_table: 'tc', to_column: 'c', relation_type: 'many_to_one', description: '' },
  ]

  it('推断结果进入待确认区且默认不勾选；不调用 batchSaveRelations，不写入已保存列表', async () => {
    api.inferRelations.mockResolvedValue(INFERRED)
    const wrapper = await mountModal()
    await clickButton(wrapper, '自动推断关联')

    // 推断输入发送完整表结构（分页拉到的全部已注册表），description 取 summary
    expect(api.inferRelations).toHaveBeenCalledTimes(1)
    const payload = api.inferRelations.mock.calls[0][0]
    expect(payload.map((s: any) => s.table_name)).toEqual(['ta', 'tb', 'tc'])
    expect(payload[0]).toEqual({
      table_name: 'ta',
      description: '客户表',
      columns: [
        { name: 'a', semantic_name: 'A', data_type: 'text', description: '' },
        { name: 'x', semantic_name: 'X', data_type: 'text', description: '' },
      ],
    })

    const boxes = wrapper.findAll('[data-test="rel-candidate-checkbox"]')
    expect(boxes.length).toBe(2)
    expect((boxes[0].element as HTMLInputElement).checked).toBe(false)
    expect((boxes[1].element as HTMLInputElement).checked).toBe(false)
    // 依据列取返回的 description
    expect(wrapper.text()).toContain('订单编号，关联订单表')
    // 保存按钮无勾选时禁用
    expect(findButtonByText(wrapper, '保存选中的关联（0）')!.attributes('disabled')).toBeDefined()
    // 推断结果不直接写入已保存列表
    expect(api.batchSaveRelations).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('暂无关联关系')
  })

  it('已保存的关联不再进入待确认区：接口 3 条、其中 1 条已保存，待确认 2 条且 toast 为 2', async () => {
    api.listRelations.mockResolvedValue([
      { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'one_to_many', origin: 'inferred' },
    ])
    api.inferRelations.mockResolvedValue([
      INFERRED[0], // 与已保存的 ta.x→tb.y 重复
      INFERRED[1],
      { from_table: 'ta', from_column: 'a', to_table: 'tc', to_column: 'c', relation_type: 'many_to_one', description: '' },
    ])
    const wrapper = await mountModal()
    await clickButton(wrapper, '自动推断关联')

    expect(wrapper.findAll('[data-test="rel-candidate-checkbox"]').length).toBe(2)
    expect(toastMock.success).toHaveBeenCalledWith('AI 找到 2 条可能的关联，请确认')
  })

  it('全选后逐条取消：保存请求体只含勾选项，已保存候选清空、未勾选留在待确认区，emit changed', async () => {
    api.inferRelations.mockResolvedValue(INFERRED)
    const wrapper = await mountModal()
    await clickButton(wrapper, '自动推断关联')

    // 全选
    await wrapper.find('[data-test="rel-candidate-check-all"]').setValue(true)
    expect(findButtonByText(wrapper, '保存选中的关联（2）')).toBeTruthy()
    // 取消第一条
    await wrapper.findAll('[data-test="rel-candidate-checkbox"]')[0].setValue(false)
    expect(findButtonByText(wrapper, '保存选中的关联（1）')).toBeTruthy()

    await clickButton(wrapper, '保存选中的关联（1）')
    expect(api.batchSaveRelations).toHaveBeenCalledTimes(1)
    expect(api.batchSaveRelations.mock.calls[0][0]).toEqual([INFERRED[1]])
    expect(wrapper.emitted('changed')).toBeTruthy()
    // 已保存的候选离开待确认区，未勾选的留下
    const remain = wrapper.findAll('[data-test="rel-candidate-checkbox"]')
    expect(remain.length).toBe(1)
    expect(remain[0].text()).not.toContain('x')
    expect(wrapper.find('[data-test="rel-candidate-checkbox"]').exists()).toBe(true)
  })

  it('列表页进入（不传 scope）：候选说明为「来自已注册的表」', async () => {
    api.inferRelations.mockResolvedValue(INFERRED)
    const wrapper = await mountModal()
    await clickButton(wrapper, '自动推断关联')
    expect(wrapper.text()).toContain('来自已注册的表；勾选后保存')
  })

  it('传 scopeTableNames：只推断本批表（找不到的表名忽略），候选说明为「来自刚才导入的这一批表」', async () => {
    api.inferRelations.mockResolvedValue(INFERRED.slice(0, 1))
    const wrapper = await mountModal({ scopeTableNames: ['ta', 'tb', 'not-registered'] })
    await clickButton(wrapper, '自动推断关联')

    expect(api.inferRelations.mock.calls[0][0].map((s: any) => s.table_name)).toEqual(['ta', 'tb'])
    expect(wrapper.text()).toContain('来自刚才导入的这一批表；勾选后保存')
    // scope 只影响推断：手动添加下拉仍列出全部已注册的表
    const fromTableOptions = wrapper.find('[data-test="rel-from-table"]').findAll('option')
    expect(fromTableOptions.map(o => o.element.value)).toEqual(['ta', 'tb', 'tc'])
  })

  it('从完成页进入且还没有候选时，空提示说明只推断本批；不带范围仍是通用提示', async () => {
    const batch = await mountModal({ scopeTableNames: ['ta', 'tb'] })
    expect(batch.text()).toContain('只推断本批新入库的表')

    const all = await mountModal()
    expect(all.text()).toContain('AI 会分析已注册的表并给出候选')
  })

  it('本批可推断的表不足 2 张：「自动推断关联」禁用并提示', async () => {
    const wrapper = await mountModal({ scopeTableNames: ['ta', 'not-registered'] })
    expect(findButtonByText(wrapper, '自动推断关联')!.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="rel-infer-min"]').exists()).toBe(true)
  })
})

// ===== 手动添加 =====

describe('手动添加', () => {
  it('默认选中前两张表和各自第一个字段；切换表后字段选项随之变化', async () => {
    const wrapper = await mountModal()
    const selects = wrapper.findAll('select')
    expect((selects[0].element as HTMLSelectElement).value).toBe('ta')
    expect((selects[1].element as HTMLSelectElement).value).toBe('a')
    expect((selects[2].element as HTMLSelectElement).value).toBe('tb')
    expect((selects[3].element as HTMLSelectElement).value).toBe('b')
    expect((selects[4].element as HTMLSelectElement).value).toBe('many_to_one')

    await selects[2].setValue('tc')
    const toColumn = wrapper.find('[data-test="rel-to-column"]')
    expect((toColumn.element as HTMLSelectElement).value).toBe('c')
    expect(toColumn.findAll('option').map(o => o.element.value)).toEqual(['c'])
  })

  it('「添加」发送所选基数作为 relation_type，成功后清空说明、emit changed', async () => {
    const wrapper = await mountModal()
    await wrapper.find('[data-test="rel-to-table"]').setValue('tc')
    await wrapper.find('[data-test="rel-type"]').setValue('one_to_many')
    await wrapper.find('input[placeholder="关联描述（可选）"]').setValue('明细关联客户')

    await clickButton(wrapper, '添加')
    expect(api.addRelation).toHaveBeenCalledTimes(1)
    expect(api.addRelation.mock.calls[0][0]).toMatchObject({
      from_table: 'ta',
      from_column: 'a',
      to_table: 'tc',
      to_column: 'c',
      relation_type: 'one_to_many',
    })
    expect(wrapper.emitted('changed')).toBeTruthy()
    expect((wrapper.find('input[placeholder="关联描述（可选）"]').element as HTMLInputElement).value).toBe('')
  })

  it('已注册的表不足 2 张：「添加」与「自动推断关联」禁用并提示', async () => {
    api.listSchemas.mockImplementation(({ page }: any) => Promise.resolve({
      schemas: page === 1 ? [TABLES[0]] : [],
      total: 1,
    }))
    const wrapper = await mountModal()

    expect(findButtonByText(wrapper, '添加')!.attributes('disabled')).toBeDefined()
    expect(findButtonByText(wrapper, '自动推断关联')!.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="rel-infer-min"]').text()).toContain('至少需要两张已注册的表')
  })
})
