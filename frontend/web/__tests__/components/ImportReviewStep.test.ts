/**
 * ImportReviewStep ③ 审核并入库 测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ③）
 *
 * 覆盖：左列表状态渲染与默认选中、可用智能体行、删除字段规则（主外键锁、删除/撤销/全部恢复保持原顺序、计数）、
 * 表名必填拦住、推断依据提示及改后消失、枚举值单元格摘要与小弹窗写回、
 * 确认入库（顺序、部分失败、跳过、重试、停止、已存在表跳过/更新、请求体六键且不含 source_meta、
 * 服务端判重命中不算入库、doc id 记录）、解析控制（停止/继续/重新解析/上一步）、已存在提示框补充信息、finished。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { defineComponent, h, ref, watch } from 'vue'

enableAutoUnmount(afterEach)

// ===== mocks =====

const api = vi.hoisted(() => ({
  saveSchema: vi.fn(),
  updateSchema: vi.fn(),
}))

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('vue-toastification', () => ({
  useToast: () => toastMock,
}))

vi.mock('@/api/dataSource', async () => {
  const actual = await vi.importActual<typeof import('@/api/dataSource')>('@/api/dataSource')
  return {
    ...actual,
    saveSchema: api.saveSchema,
    updateSchema: api.updateSchema,
  }
})

import ImportReviewStep from '@/components/dataSource/ImportReviewStep.vue'
import EnumValueModal from '@/components/dataSource/EnumValueModal.vue'
import i18n, { loadLocaleMessages } from '@/i18n'
import type { ColumnInfo, SchemaInfo } from '@/api/dataSource'
import type { ReviewItem } from '@/components/dataSource/reviewTypes'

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

function emptySchema(table_name: string, columns: ColumnInfo[]): SchemaInfo {
  return { table_name, description: '', source_info: '', columns }
}

function fileItem(key: string, overrides: Partial<ReviewItem> = {}): ReviewItem {
  return {
    key,
    sourceType: 'file',
    sourceLabel: `文件A.xlsx · ${key}`,
    schema: emptySchema(`t_${key}`, [col('a'), col('b')]),
    status: 'ready',
    removedColumns: [],
    existing: null,
    error: '',
    editedColumns: [],
    ...overrides,
  }
}

const PK_FK_META = {
  table_comment: '订单明细',
  columns: [
    { name: 'id', semantic_name_source: 'header' as const, is_primary_key: true },
    { name: 'order_id', semantic_name_source: 'header' as const, is_foreign_key: true },
    { name: 'memo', semantic_name_source: 'none' as const },
    { name: 'amount', semantic_name_source: 'sample' as const },
  ],
}

function dbItem(key: string, overrides: Partial<ReviewItem> = {}): ReviewItem {
  return {
    key,
    sourceType: 'database',
    sourceLabel: `订单库 · ${key}`,
    schema: {
      ...emptySchema(key, [
        col('id'),
        col('order_id'),
        col('memo'),
        col('amount', { enum_values: ['0=正常', '1=已取消', '2'] }),
      ]),
      source_meta: PK_FK_META,
      connector_id: 'c1',
    },
    status: 'ready',
    removedColumns: [],
    existing: null,
    error: '',
    editedColumns: [],
    ...overrides,
  }
}

// ===== 挂载（父组件替身：同步应用 update:items，模拟真实 v-model） =====

const Harness = defineComponent({
  props: {
    items: { type: Array, required: true },
    allowedAgentIds: { type: Array, default: () => [] },
    agentName: { type: Function, default: undefined },
    parseBusy: { type: Boolean, default: false },
    canEditAgents: { type: Boolean, default: true },
    onQueueIdle: { type: Function, default: undefined },
  },
  emits: ['update:items', 'finished', 'edit-agents', 'stop-parsing', 'resume-parsing', 'reparse', 'back'],
  setup(props, { emit }) {
    const inner = ref<ReviewItem[]>(props.items as ReviewItem[])
    watch(() => props.items, (v) => { inner.value = v as ReviewItem[] })
    return () => h(ImportReviewStep, {
      items: inner.value,
      allowedAgentIds: props.allowedAgentIds as string[],
      agentName: props.agentName as ((id: string) => string) | undefined,
      parseBusy: props.parseBusy,
      canEditAgents: props.canEditAgents,
      onQueueIdle: props.onQueueIdle as (() => void) | undefined,
      'onUpdate:items': (v: ReviewItem[]) => { inner.value = v; emit('update:items', v) },
      onFinished: (v: ReviewItem[]) => emit('finished', v),
      onEditAgents: () => emit('edit-agents'),
      onStopParsing: () => emit('stop-parsing'),
      onResumeParsing: () => emit('resume-parsing'),
      onReparse: (key: string) => emit('reparse', key),
      onBack: () => emit('back'),
    })
  },
})

async function mountStep(items: ReviewItem[], props: Record<string, any> = {}) {
  const wrapper = mount(Harness, {
    props: { items, ...props },
    attachTo: document.body,
    global: { stubs: { teleport: true } },
  })
  await flushPromises()
  return wrapper
}

function step(wrapper: ReturnType<typeof mount>) {
  return wrapper.findComponent(ImportReviewStep)
}

function items(wrapper: ReturnType<typeof mount>): ReviewItem[] {
  return step(wrapper).props('items') as ReviewItem[]
}

function listItems(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-test="review-item"]')
}

beforeEach(() => {
  vi.clearAllMocks()
  api.saveSchema.mockResolvedValue({ success: true, doc_id: 1 })
  api.updateSchema.mockResolvedValue({ success: true })
})

// ===== 左列表与可用智能体 =====

describe('左列表与可用智能体', () => {
  it('左列表渲染各状态徽章；默认选中第一张可操作的表', async () => {
    const wrapper = await mountStep([
      fileItem('p', { status: 'parsing' }),
      fileItem('n'),
      fileItem('e', { existing: { docId: 7, choice: 'skip' } }),
      fileItem('s', { status: 'saved' }),
      fileItem('u', { status: 'updated' }),
      fileItem('k', { status: 'skipped' }),
      fileItem('f', { status: 'failed', error: '保存数据表失败' }),
      fileItem('x', { status: 'stopped' }),
    ])

    const badges = listItems(wrapper).map(li => li.find('[data-test="review-item-badge"]').text())
    expect(badges).toEqual(['解析中', '新表', '已存在', '已入库', '已更新', '已跳过', '失败', '未解析'])
    // 已存在且选跳过：附加「将跳过」
    expect(listItems(wrapper)[2].text()).toContain('将跳过')

    // 默认选中第一张可操作的表（解析中的跳过，选中第一张待审核）
    expect(listItems(wrapper)[1].classes()).toContain('border-primary-500')
    expect(wrapper.find('[data-test="review-table-name"]').exists()).toBe(true)

    // 解析中的表右侧是骨架提示
    await listItems(wrapper)[0].trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="review-table-name"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('通常需要几秒')
  })

  it('左列表副标题：短来源名 · N 字段（删 M），无 listLabel 回落完整来源；进度行显示解析完成与已存在计数；字段表标题只计保留字段', async () => {
    const cols = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map(n => col(n))
    const wrapper = await mountStep([
      { ...fileItem('a'), schema: emptySchema('t_a', cols), removedColumns: [col('g')], listLabel: '明细' },
      fileItem('b', { existing: { docId: 7, choice: 'skip' } }),
    ])
    expect(listItems(wrapper)[0].find('[data-test="review-item-meta"]').text()).toContain('明细 · 6 字段（删 1）')
    expect(listItems(wrapper)[1].find('[data-test="review-item-meta"]').text()).toContain('文件A.xlsx · b · 2 字段')
    expect(wrapper.find('[data-test="review-progress"]').text()).toContain('本批 2 张表 · 解析完成')
    expect(wrapper.find('[data-test="review-progress"]').text()).toContain('，1 张已存在')
    expect(wrapper.find('[data-test="fields-title"]').text()).toBe('字段（6）')
  })

  it('顶部可用智能体：默认全部智能体，点「更改」emit edit-agents；指定时显示名称 +N', async () => {
    const wrapper = await mountStep([fileItem('a')])
    expect(wrapper.find('[data-test="review-scope-label"]').text()).toBe('全部智能体')
    await wrapper.find('[data-test="review-edit-agents"]').trigger('click')
    expect(wrapper.emitted('edit-agents')).toBeTruthy()

    const wrapper2 = await mountStep([fileItem('a')], {
      allowedAgentIds: ['sales', 'main'],
      agentName: (id: string) => (id === 'sales' ? '销售助手' : undefined),
    })
    expect(wrapper2.find('[data-test="review-scope-label"]').text()).toBe('销售助手 +1')
  })

  it('canEditAgents=false：不渲染「更改」，摘要仍展示（非管理员由页面传 false）', async () => {
    const wrapper = await mountStep([fileItem('a')], { canEditAgents: false })
    expect(wrapper.find('[data-test="review-edit-agents"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="review-scope-label"]').text()).toBe('全部智能体')
  })
})

// ===== 列宽（英文租户 1280 视口下说明列不被压扁） =====

describe('字段表列宽', () => {
  it('英文租户：说明列固定 240px、类型列 132px；中文租户类型列 104px、说明列保持自适应', async () => {
    await loadLocaleMessages('en')
    i18n.global.locale.value = 'en'
    try {
      const en = await mountStep([dbItem('orders')])
      const enWidths = en.findAll('thead th').map(th => th.attributes('style'))
      expect(enWidths.some(w => w?.includes('width: 240px'))).toBe(true)
      expect(enWidths.some(w => w?.includes('width: 132px'))).toBe(true)
    } finally {
      i18n.global.locale.value = 'zh-CN'
    }

    const zh = await mountStep([dbItem('orders')])
    const zhWidths = zh.findAll('thead th').map(th => th.attributes('style'))
    expect(zhWidths.some(w => w?.includes('width: 104px'))).toBe(true)
    expect(zhWidths.some(w => w?.includes('width: 132px'))).toBe(false)
    expect(zhWidths.some(w => w?.includes('width: 240px'))).toBe(false)
  })
})

// ===== 详情选中修正（items 晚到与更新） =====

describe('详情选中修正', () => {
  it('空 items 挂载后审核项到达时补选详情（上一步→下一步重新进入③）；已有选中的项不被后续更新改变', async () => {
    const wrapper = await mountStep([])
    expect(wrapper.text()).toContain('没有可审核的表')

    // 审核项稍后到达（两张解析中）：默认选中第一张，右侧不再是「没有可审核的表」
    await wrapper.setProps({ items: [fileItem('p', { status: 'parsing' }), fileItem('q', { status: 'parsing' })] })
    await flushPromises()
    expect(wrapper.text()).not.toContain('没有可审核的表')
    expect(listItems(wrapper)[0].classes()).toContain('border-primary-500')

    // 第一张变为 ready：右侧显示该表详情
    await wrapper.setProps({ items: [fileItem('p'), fileItem('q', { status: 'parsing' })] })
    await flushPromises()
    expect(wrapper.find('[data-test="review-table-name"]').exists()).toBe(true)
    expect((wrapper.find('[data-test="review-table-name"]').element as HTMLInputElement).value).toBe('t_p')

    // 追加新表：用户已选中的项不变
    await wrapper.setProps({ items: [fileItem('p'), fileItem('q', { status: 'parsing' }), fileItem('r')] })
    await flushPromises()
    expect(listItems(wrapper)[0].classes()).toContain('border-primary-500')
    expect(listItems(wrapper)[2].classes()).not.toContain('border-primary-500')
    expect(wrapper.find('[data-test="review-table-name"]').exists()).toBe(true)
  })
})

// ===== 删除字段（仅数据库来源） =====

describe('删除字段规则', () => {
  it('主键、外键显示锁并写明原因；普通字段可删除，删除后行消失并可撤销', async () => {
    const wrapper = await mountStep([dbItem('orders')])
    const table = wrapper.find('[data-test="review-columns"]')

    // 主键/外键：锁 + 悬浮原因；字段名旁带标记
    const locks = table.findAll('[data-test="col-lock"]')
    expect(locks.length).toBe(2)
    expect(locks[0].attributes('title')).toBe('主键字段不能删除')
    expect(locks[1].attributes('title')).toBe('外键字段不能删除')
    expect(table.text()).toContain('主键')
    expect(table.text()).toContain('外键')

    // 删除普通字段：行立即消失，进入已删除列表
    await table.find('[data-test="col-delete"][data-col="memo"]').trigger('click')
    await flushPromises()
    const table2 = wrapper.find('[data-test="review-columns"]')
    expect(table2.find('[data-test="col-delete"][data-col="memo"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="excluded-note"]').text()).toContain('已删除 1 个字段，不会写入元数据。')
    // 左列表显示「3 字段（删 1）」
    expect(listItems(wrapper)[0].find('[data-test="review-item-meta"]').text()).toContain('3 字段（删 1）')
    expect(wrapper.find('[data-test="fields-title"]').text()).toBe('字段（3）')

    // 撤销单个
    await wrapper.find('[data-test="col-restore"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="excluded-note"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="review-columns"]').find('[data-test="col-delete"][data-col="memo"]').exists()).toBe(true)
  })

  it('删除多个时可「全部恢复」；文件来源没有删除图标', async () => {
    const wrapper = await mountStep([dbItem('orders'), fileItem('sheet')])
    await wrapper.find('[data-test="review-columns"]').find('[data-test="col-delete"][data-col="memo"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-test="review-columns"]').find('[data-test="col-delete"][data-col="amount"]').trigger('click')
    await flushPromises()

    expect(wrapper.findAll('[data-test="col-restore"]').length).toBe(2)
    // 删除多个才出现全部恢复
    expect(wrapper.find('[data-test="col-restore-all"]').exists()).toBe(true)
    await wrapper.find('[data-test="col-restore-all"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="excluded-note"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="review-columns"]').findAll('[data-test="col-delete"]').length).toBe(2)

    // 文件来源：没有删除列，也没有锁
    await listItems(wrapper)[1].trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="review-columns"]').find('[data-test="col-delete"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="review-columns"]').find('[data-test="col-lock"]').exists()).toBe(false)
  })
})

// ===== 表名必填 =====

describe('表名必填校验', () => {
  it('表名为空时点确认入库停在当前表并标红，不发请求；填写后可正常入库', async () => {
    const unnamed = { ...fileItem('a'), schema: emptySchema('', [col('a')]) }
    const wrapper = await mountStep([unnamed, fileItem('b')])

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()

    expect(toastMock.error).toHaveBeenCalledWith('表名不能为空')
    expect(api.saveSchema).not.toHaveBeenCalled()
    // 停在当前表并标红
    const input = wrapper.find('[data-test="review-table-name"]')
    expect(input.classes().join(' ')).toContain('border-danger-500')
    expect(listItems(wrapper)[0].classes()).toContain('border-primary-500')

    // 填写表名后红框消失
    await input.setValue('新表名')
    await flushPromises()
    expect(wrapper.find('[data-test="review-table-name"]').classes().join(' ')).not.toContain('border-danger-500')
    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(api.saveSchema).toHaveBeenCalledTimes(2)
    expect(api.saveSchema.mock.calls[0][0].table_name).toBe('新表名')
  })
})

// ===== 推断依据提示 =====

describe('语义名称依据提示', () => {
  it('按样例值推断/保留原始列名有提示且注明原因；依据 comment/header 不标；改过后提示消失', async () => {
    const wrapper = await mountStep([dbItem('orders')])
    const table = wrapper.find('[data-test="review-columns"]')
    const hints = table.findAll('[data-test="sem-hint"]')
    expect(hints.length).toBe(2)
    expect(hints[0].text()).toBe('保留原始列名') // memo: none
    expect(hints[0].attributes('title')).toContain('字段说明和样例值都不足以判断含义')
    expect(hints[1].text()).toBe('按样例值推断') // amount: sample
    expect(hints[1].attributes('title')).toContain('没有字段说明')

    // amount 的语义名称被用户改过后提示消失
    const amountRow = table.findAll('tbody tr')[3]
    await amountRow.find('[data-test="semantic-input"]').setValue('金额')
    await flushPromises()
    expect(wrapper.find('[data-test="review-columns"]').findAll('[data-test="sem-hint"]').length).toBe(1)

    // 修改写回 items
    const current = items(wrapper)[0]
    expect(current.schema.columns[3].semantic_name).toBe('金额')
    expect(current.editedColumns).toEqual(['amount'])
  })
})

// ===== 枚举值单元格与小弹窗 =====

describe('枚举值单元格', () => {
  it('没有枚举值显示「+ 添加」；有值显示第一个和「等 N 个」，悬浮列出全部', async () => {
    const wrapper = await mountStep([dbItem('orders')])
    const table = wrapper.find('[data-test="review-columns"]')
    const withEnum = table.find('[data-test="enum-cell"][data-col="amount"]')
    expect(withEnum.text()).toContain('0')
    expect(withEnum.text()).toContain('正常')
    expect(withEnum.text()).toContain('等 3 个')
    expect(withEnum.attributes('title')!.split('\n')).toEqual(['0 正常', '1 已取消', '2'])

    const withoutEnum = table.find('[data-test="enum-cell"][data-col="memo"]')
    expect(withoutEnum.text()).toContain('+ 添加')
    expect(withoutEnum.attributes('aria-label')).toContain('给 memo 添加枚举值')
  })

  it('点开小弹窗按「值=含义」带出；保存写回字段（emit 新 items）；取消不写回', async () => {
    const wrapper = await mountStep([dbItem('orders')])
    await wrapper.find('[data-test="enum-cell"][data-col="amount"]').trigger('click')
    await flushPromises()

    const modal = wrapper.findComponent(EnumValueModal)
    expect(modal.props('values')).toEqual(['0=正常', '1=已取消', '2'])

    // 删掉第三行，改第一行含义
    await modal.findAll('[data-test="enum-row-delete"]')[2].trigger('click')
    await modal.findAll('[data-test="enum-label-input"]')[0].setValue('正常状态')
    await modal.find('[data-test="enum-save"]').trigger('click')
    await flushPromises()

    expect(modal.props('modelValue')).toBe(false)
    expect(items(wrapper)[0].schema.columns[3].enum_values).toEqual(['0=正常状态', '1=已取消'])
    expect(wrapper.find('[data-test="enum-cell"][data-col="amount"]').text()).toContain('等 2 个')

    // 取消不写回
    await wrapper.find('[data-test="enum-cell"][data-col="memo"]').trigger('click')
    await wrapper.findComponent(EnumValueModal).find('[data-test="enum-cancel"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].schema.columns[2].enum_values).toEqual([])
  })
})

// ===== 确认入库 =====

describe('确认入库流程', () => {
  it('按顺序逐表保存：新表 saveSchema、已存在选更新 updateSchema(docId)；跳过的已存在表不计入也不保存；请求体六键且不含 source_meta', async () => {
    const wrapper = await mountStep([
      fileItem('a'),
      { ...fileItem('b'), existing: { docId: 42, choice: 'update' }, schema: { ...emptySchema('t_b', [col('x'), col('y')]), source_meta: PK_FK_META } },
      { ...fileItem('c'), existing: { docId: 9, choice: 'skip' } },
      dbItem('orders'),
    ])

    // N = 3：跳过的已存在表不计入
    expect(wrapper.find('[data-test="review-save-all"]').text()).toBe('确认入库（3 张）')

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()

    expect(api.updateSchema).toHaveBeenCalledTimes(1)
    expect(api.updateSchema.mock.calls[0][0]).toBe(42)
    expect(api.saveSchema).toHaveBeenCalledTimes(2)
    expect(api.saveSchema.mock.calls.map(c => c[0].table_name)).toEqual(['t_a', 'orders'])

    // 请求体：columns 六键、无 source_meta、source 保留；本测试未设名单故不带 allowed_agent_ids
    const payload = api.saveSchema.mock.calls[1][0]
    expect(Object.keys(payload.columns[0]).sort()).toEqual(
      ['data_type', 'description', 'enum_values', 'name', 'sample_values', 'semantic_name'].sort()
    )
    expect('source_meta' in payload).toBe(false)
    expect(payload.connector_id).toBe('c1')
    expect(payload.allowed_agent_ids).toBeUndefined()

    // 全部到终态后 emit finished，payload 为最终 items
    const finished = wrapper.emitted('finished')
    expect(finished).toBeTruthy()
    const finalItems = finished![0][0] as ReviewItem[]
    expect(finalItems.map(it => it.status)).toEqual(['saved', 'updated', 'ready', 'saved'])
    const updateEvents = wrapper.emitted('update:items')!
    expect((updateEvents[updateEvents.length - 1][0] as ReviewItem[]).map(it => it.status)).toEqual(['saved', 'updated', 'ready', 'saved'])

    // 无待入库表后主按钮禁用
    expect(wrapper.find('[data-test="review-save-all"]').attributes('disabled')).toBeDefined()
  })

  it('可用智能体名单随每张新表提交；已存在选更新不带名单（保留原设置）', async () => {
    const wrapper = await mountStep(
      [fileItem('a'), { ...fileItem('b'), existing: { docId: 42, choice: 'update' } }],
      { allowedAgentIds: ['sales'] }
    )
    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(api.saveSchema.mock.calls[0][0].allowed_agent_ids).toEqual(['sales'])
    expect('allowed_agent_ids' in api.updateSchema.mock.calls[0][1]).toBe(false)
  })

  it('部分失败：失败项显示原因并可重试；重试成功后状态更新', async () => {
    api.saveSchema.mockRejectedValueOnce(new Error('保存数据表失败'))
    const wrapper = await mountStep([fileItem('a'), fileItem('b')])

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()

    // 第一张保存失败，第二张不受影响继续入库
    expect(items(wrapper).map(it => it.status)).toEqual(['failed', 'saved'])
    // 失败也是终态，finished 已发出
    expect(wrapper.emitted('finished')).toBeTruthy()

    await listItems(wrapper)[0].trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="review-error-text"]').text()).toBe('保存数据表失败')

    api.saveSchema.mockResolvedValueOnce({ success: true, doc_id: 2 })
    await wrapper.find('[data-test="review-retry"]').trigger('click')
    await flushPromises()
    expect(items(wrapper).map(it => it.status)).toEqual(['saved', 'saved'])
    expect(toastMock.success).toHaveBeenCalledWith('重试成功')
  })

  it('跳过此表 / 恢复此表', async () => {
    const wrapper = await mountStep([fileItem('a')])
    await wrapper.find('[data-test="review-skip"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].status).toBe('skipped')
    expect(wrapper.find('[data-test="review-skip"]').text()).toBe('恢复此表')
    expect(wrapper.find('[data-test="review-save-all"]').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-test="review-skip"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].status).toBe('ready')
  })

  it('已存在表的跳过/更新单选：选更新显示说明并计入确认入库', async () => {
    const wrapper = await mountStep([{ ...fileItem('a'), existing: { docId: 9, choice: 'skip' } }])
    expect(wrapper.find('[data-test="review-save-all"]').text()).toBe('确认入库（0 张）')

    await wrapper.find('[data-test="existing-choice-update"]').trigger('change')
    await flushPromises()
    expect(wrapper.find('[data-test="existing-update-hint"]').text()).toContain('用最新结构覆盖字段和说明；可用智能体设置保持不变。')
    expect(wrapper.find('[data-test="review-save-all"]').text()).toBe('确认入库（1 张）')

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(api.updateSchema).toHaveBeenCalledWith(9, expect.objectContaining({ table_name: 't_a' }))
    expect(items(wrapper)[0].status).toBe('updated')
  })

  it('停止：点下后不再开始下一张，正在保存的那张等它结束', async () => {
    let resolveFirst!: (v: unknown) => void
    api.saveSchema.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    const wrapper = await mountStep([fileItem('a'), fileItem('b')])

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(listItems(wrapper)[0].attributes('data-status')).toBe('saving')
    expect(wrapper.find('[data-test="review-stop"]').exists()).toBe(true)

    await wrapper.find('[data-test="review-stop"]').trigger('click')
    resolveFirst({ success: true })
    await flushPromises()

    // 第一张保存完成，第二张不再开始
    expect(api.saveSchema).toHaveBeenCalledTimes(1)
    expect(items(wrapper).map(it => it.status)).toEqual(['saved', 'ready'])
    // 仍有待入库表：不 emit finished
    expect(wrapper.emitted('finished')).toBeFalsy()
  })

  it('向导关闭（组件卸载）后停止保存队列：在途那张落库后不再保存下一张，经 onQueueIdle 回调通知', async () => {
    let resolveSave!: (v: unknown) => void
    api.saveSchema.mockImplementationOnce(() => new Promise(resolve => { resolveSave = resolve }))
    const onQueueIdle = vi.fn()
    const wrapper = await mountStep([fileItem('a'), fileItem('b')], { onQueueIdle })

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(listItems(wrapper)[0].attributes('data-status')).toBe('saving')

    // 第一张保存请求挂起期间向导关闭（③ 被卸载），随后请求返回
    wrapper.unmount()
    resolveSave({ success: true, doc_id: 1 })
    await flushPromises()

    expect(api.saveSchema).toHaveBeenCalledTimes(1)
    expect(onQueueIdle).toHaveBeenCalledTimes(1)
  })

  it('服务端判重命中（existing:true）不算入库：标为已存在、回到待审核并提示', async () => {
    api.saveSchema.mockResolvedValueOnce({ success: true, doc_id: 9, existing: true })
    const wrapper = await mountStep([fileItem('a')])
    expect(wrapper.find('[data-test="review-save-all"]').text()).toBe('确认入库（1 张）')

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()

    expect(items(wrapper)[0].status).toBe('ready')
    expect(items(wrapper)[0].existing).toEqual({ docId: 9, choice: 'skip' })
    expect(items(wrapper)[0].docId).toBeUndefined()
    expect(toastMock.warning).toHaveBeenCalledWith('这张表已经注册过，请选择跳过或更新字段')
    // 选跳过的已存在表不计入确认入库，且已落定 → emit finished
    expect(wrapper.find('[data-test="review-save-all"]').text()).toBe('确认入库（0 张）')
    expect(wrapper.emitted('finished')).toBeTruthy()
  })

  it('保存成功把 doc_id 记到 item 上；更新已有表记 existing.docId', async () => {
    api.saveSchema.mockResolvedValue({ success: true, doc_id: 33 })
    const wrapper = await mountStep([fileItem('a'), { ...fileItem('b'), existing: { docId: 42, choice: 'update' } }])

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].status).toBe('saved')
    expect(items(wrapper)[0].docId).toBe(33)
    expect(items(wrapper)[1].status).toBe('updated')
    expect(items(wrapper)[1].docId).toBe(42)
  })
})

// ===== 恢复字段保持原始顺序 =====

describe('恢复字段保持原始顺序', () => {
  it('撤销单个字段按 source_meta 原始顺序插回；全部恢复回到原顺序', async () => {
    const wrapper = await mountStep([dbItem('orders')])
    const table = () => wrapper.find('[data-test="review-columns"]')

    // 删除 memo、amount（原始顺序第 3、4 位）
    await table().find('[data-test="col-delete"][data-col="memo"]').trigger('click')
    await flushPromises()
    await table().find('[data-test="col-delete"][data-col="amount"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].schema.columns.map(c => c.name)).toEqual(['id', 'order_id'])

    // 撤销 amount：回到原始位置（末尾）
    await wrapper.find('[data-test="col-restore"][data-col="amount"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].schema.columns.map(c => c.name)).toEqual(['id', 'order_id', 'amount'])

    // 撤销 memo：插回 order_id 与 amount 之间（不是追加到末尾）
    await wrapper.find('[data-test="col-restore"][data-col="memo"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].schema.columns.map(c => c.name)).toEqual(['id', 'order_id', 'memo', 'amount'])

    // 全部恢复：再次删除 memo、amount 后全部恢复，回到原始顺序
    await table().find('[data-test="col-delete"][data-col="memo"]').trigger('click')
    await flushPromises()
    await table().find('[data-test="col-delete"][data-col="amount"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-test="col-restore-all"]').trigger('click')
    await flushPromises()
    expect(items(wrapper)[0].schema.columns.map(c => c.name)).toEqual(['id', 'order_id', 'memo', 'amount'])
    expect(wrapper.find('[data-test="excluded-note"]').exists()).toBe(false)
  })
})

// ===== 解析控制与上一步 =====

describe('解析控制与上一步', () => {
  it('解析中列表头显示「停止解析」；停止后显示「继续解析」', async () => {
    const wrapper = await mountStep([fileItem('p', { status: 'parsing' }), fileItem('x', { status: 'stopped' })])
    expect(wrapper.find('[data-test="review-stop-parsing"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="review-resume-parsing"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="review-progress"]').text()).toContain('正在解析')

    await wrapper.find('[data-test="review-stop-parsing"]').trigger('click')
    expect(wrapper.emitted('stop-parsing')).toBeTruthy()

    const stopped = await mountStep([fileItem('x', { status: 'stopped' })])
    expect(stopped.find('[data-test="review-progress"]').text()).toContain('已停止')
    await stopped.find('[data-test="review-resume-parsing"]').trigger('click')
    expect(stopped.emitted('resume-parsing')).toBeTruthy()
  })

  it('继续解析与重新解析在解析循环进行中（parseBusy）禁用', async () => {
    const wrapper = await mountStep([fileItem('x', { status: 'stopped' })], { parseBusy: true })
    expect(wrapper.find('[data-test="review-resume-parsing"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="review-reparse"]').attributes('disabled')).toBeDefined()
  })

  it('未解析项详情显示原因与「重新解析」；点击 emit reparse(key)', async () => {
    const wrapper = await mountStep([fileItem('x', { status: 'stopped', error: '请检查连接和所选表的读取权限' })])
    expect(wrapper.text()).toContain('这张表还没有解析。')
    expect(wrapper.find('[data-test="review-stopped-error"]').text()).toBe('请检查连接和所选表的读取权限')

    await wrapper.find('[data-test="review-reparse"]').trigger('click')
    expect(wrapper.emitted('reparse')![0]).toEqual(['x'])
  })

  it('动作条左侧「上一步」：入库进行中禁用；点击 emit back', async () => {
    let resolveSave!: (v: unknown) => void
    api.saveSchema.mockImplementationOnce(() => new Promise(resolve => { resolveSave = resolve }))
    const wrapper = await mountStep([fileItem('a')])

    await wrapper.find('[data-test="review-save-all"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="review-back"]').attributes('disabled')).toBeDefined()

    resolveSave({ success: true, doc_id: 1 })
    await flushPromises()
    expect(wrapper.find('[data-test="review-back"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-test="review-back"]').trigger('click')
    expect(wrapper.emitted('back')).toBeTruthy()
  })
})

// ===== 已存在提示框补充信息 =====

describe('已存在提示框补充信息', () => {
  it('标题带导入时间与现有字段数；来源失效时显示说明；默认跳过', async () => {
    const wrapper = await mountStep([
      { ...fileItem('a'), existing: { docId: 9, choice: 'skip', importedAt: '2026-11-05 14:18', registeredCols: 2 } },
      { ...fileItem('b'), existing: { docId: 8, choice: 'update', sourceMissing: true } },
    ])

    // 详情面板只显示选中表：先看第一张，再切到第二张
    const box = wrapper.find('[data-test="existing-box"]')
    expect(box.text()).toContain('这张表已经注册过（2026-11-05 14:18 导入，现有 2 个字段）。')
    expect(box.text()).toContain('跳过，保留现有表')
    expect(box.find('[data-test="existing-source-missing"]').exists()).toBe(false)

    await listItems(wrapper)[1].trigger('click')
    await flushPromises()
    const box2 = wrapper.find('[data-test="existing-box"]')
    expect(box2.text()).toContain('这张表已经注册过。')
    expect(box2.find('[data-test="existing-source-missing"]').text())
      .toContain('原来源文件已失效。选择「更新字段」后，来源会指向这次上传的文件。')
  })

  it('选「更新字段」时显示差异表：本次上传新增的字段标「+ 新增字段」', async () => {
    const wrapper = await mountStep([{
      ...fileItem('a'),
      existing: { docId: 9, choice: 'skip', registeredColumnNames: ['a', 'b'], newColumns: ['c'] },
      schema: emptySchema('t_a', [col('a'), col('b'), col('c')]),
    }])

    await wrapper.find('[data-test="existing-choice-update"]').trigger('change')
    await flushPromises()

    const diff = wrapper.find('[data-test="existing-diff-table"]')
    expect(diff.text()).toContain('a')
    expect(diff.text()).toContain('c')
    const newTags = diff.findAll('[data-test="diff-new-column"]')
    expect(newTags).toHaveLength(1)
    expect(newTags[0].text()).toBe('+ 新增字段')
    expect(wrapper.find('[data-test="existing-update-hint"]').text())
      .toContain('用最新结构覆盖字段和说明；可用智能体设置保持不变。')
  })
})
