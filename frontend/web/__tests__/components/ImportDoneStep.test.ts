/**
 * ImportDoneStep ④ 完成 测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ④）
 *
 * 覆盖：汇总新入库/更新/跳过/失败与标题、逐表结果徽章、失败项只重试该项且汇总随之更新、
 * 下一步（可用智能体、关联关系入口仅在两张以上新入库表时出现）、完成关闭、edit-agents payload。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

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

import ImportDoneStep from '@/components/dataSource/ImportDoneStep.vue'
import i18n, { loadLocaleMessages } from '@/i18n'
import type { ColumnInfo } from '@/api/dataSource'
import type { ReviewItem } from '@/components/dataSource/reviewTypes'

// ===== 测试数据 =====

function col(name: string): ColumnInfo {
  return { name, semantic_name: name, data_type: 'text', description: '', enum_values: [], sample_values: [] }
}

function item(key: string, overrides: Partial<ReviewItem> = {}): ReviewItem {
  return {
    key,
    sourceType: 'file',
    sourceLabel: `文件A.xlsx · ${key}`,
    schema: { table_name: `t_${key}`, description: '', source_info: '', columns: [col('a')] },
    status: 'ready',
    removedColumns: [],
    existing: null,
    error: '',
    editedColumns: [],
    ...overrides,
  }
}

async function mountDone(items: ReviewItem[], props: Record<string, any> = {}) {
  const wrapper = mount(ImportDoneStep, {
    props: { items, ...props },
  })
  await flushPromises()
  return wrapper
}

function lastItems(wrapper: ReturnType<typeof mount>): ReviewItem[] {
  const events = wrapper.emitted('update:items')
  return events![events!.length - 1][0] as ReviewItem[]
}

beforeEach(() => {
  vi.clearAllMocks()
  api.saveSchema.mockResolvedValue({ success: true, doc_id: 1 })
  api.updateSchema.mockResolvedValue({ success: true })
})

// ===== 汇总与结果列表 =====

describe('结果汇总', () => {
  it('汇总新入库、更新、跳过、失败；有失败项时标题不同', async () => {
    const wrapper = await mountDone([
      item('a', { status: 'saved' }),
      item('b', { status: 'updated' }),
      item('c', { status: 'skipped' }),
      item('d', { existing: { docId: 1, choice: 'skip' } }),
      item('e', { status: 'failed', error: '保存数据表失败' }),
    ])
    expect(wrapper.find('[data-test="done-title"]').text()).toBe('导入完成，有失败项')
    const stats = wrapper.find('[data-test="done-stats"]').text()
    expect(stats).toContain('2')
    expect(stats).toContain('新入库')
    expect(stats).toContain('1')
    expect(stats).toContain('更新')
    // 跳过 = 已跳过 1 + 选跳过的已存在表 1
    expect(wrapper.find('[data-test="done-stats"]').text()).toMatch(/跳过/)
    expect(wrapper.find('[data-test="done-failed-count"]').text()).toBe('1')

    // 无失败项的批次
    const ok = await mountDone([item('a', { status: 'saved' }), item('b', { status: 'updated' })])
    expect(ok.find('[data-test="done-title"]').text()).toBe('导入完成')
    expect(ok.find('[data-test="done-failed-count"]').text()).toBe('0')
  })

  it('逐表列出结果徽章；失败项显示原因和重试入口', async () => {
    const wrapper = await mountDone([
      item('a', { status: 'saved' }),
      item('b', { status: 'updated' }),
      item('c', { status: 'skipped' }),
      item('e', { status: 'failed', error: '保存数据表失败' }),
    ])
    const rows = wrapper.findAll('[data-test="done-table"] tbody tr')
    expect(rows.length).toBe(4)
    expect(rows[0].find('[data-test="done-result-badge"]').text()).toBe('已入库')
    expect(rows[1].find('[data-test="done-result-badge"]').text()).toBe('已更新')
    expect(rows[2].find('[data-test="done-result-badge"]').text()).toBe('已跳过')
    expect(rows[3].find('[data-test="done-result-badge"]').text()).toBe('失败')
    expect(rows[3].text()).toContain('保存数据表失败')
    expect(rows[3].find('[data-test="done-retry"]').exists()).toBe(true)
    // 成功的行没有重试入口，不会重复提交
    expect(rows[0].find('[data-test="done-retry"]').exists()).toBe(false)
  })

  it('失败项可只重试该项：重试成功后状态与汇总随之更新', async () => {
    api.saveSchema.mockRejectedValueOnce(new Error('保存数据表失败'))
    const wrapper = await mountDone([item('a', { status: 'saved' }), item('e', { status: 'failed', error: '保存数据表失败' })])

    // 模拟第一次重试失败（复用同一入口），再成功
    await wrapper.findAll('[data-test="done-retry"]')[0].trigger('click')
    await flushPromises()
    expect(lastItems(wrapper).find(it => it.key === 'e')!.status).toBe('failed')

    await wrapper.setProps({ items: lastItems(wrapper) })
    api.saveSchema.mockResolvedValueOnce({ success: true, doc_id: 9 })
    await wrapper.findAll('[data-test="done-retry"]')[0].trigger('click')
    await flushPromises()

    const finalItems = lastItems(wrapper)
    expect(finalItems.find(it => it.key === 'e')!.status).toBe('saved')
    expect(finalItems.find(it => it.key === 'a')!.status).toBe('saved') // 成功的表不会被重复提交
    expect(api.saveSchema).toHaveBeenCalledTimes(2)

    // 汇总随之更新
    await wrapper.setProps({ items: finalItems })
    expect(wrapper.find('[data-test="done-failed-count"]').text()).toBe('0')
    expect(wrapper.find('[data-test="done-title"]').text()).toBe('导入完成')
    expect(toastMock.success).toHaveBeenCalledWith('重试成功')
  })

  it('重试遇到服务端判重命中（existing:true）：按跳过落定并记录已存在信息，不计入新入库', async () => {
    api.saveSchema.mockResolvedValueOnce({ success: true, doc_id: 7, existing: true })
    const wrapper = await mountDone([item('e', { status: 'failed', error: '保存数据表失败' })])

    await wrapper.findAll('[data-test="done-retry"]')[0].trigger('click')
    await flushPromises()

    const retried = lastItems(wrapper).find(it => it.key === 'e')!
    expect(retried.status).toBe('skipped')
    expect(retried.existing).toEqual({ docId: 7, choice: 'skip' })
    expect(retried.docId).toBeUndefined()
    expect(toastMock.warning).toHaveBeenCalledWith('这张表已经注册过，请选择跳过或更新字段')
  })
})

// ===== 下一步与关闭 =====

describe('下一步引导', () => {
  it('设置可用智能体行只在本批有新入库表时显示；点「设置」emit edit-agents 且 payload 为带 docId 的新入库表', async () => {
    const wrapper = await mountDone([
      item('a', { status: 'saved', docId: 11 }),
      item('b', { status: 'updated' }),
    ])
    expect(wrapper.find('[data-test="done-next-agents"]').text()).toContain('本批 1 张新表当前对全部智能体可用')

    await wrapper.find('[data-test="done-edit-agents"]').trigger('click')
    const payload = wrapper.emitted('edit-agents')![0][0] as ReviewItem
    expect(payload.key).toBe('a')
    expect(payload.docId).toBe(11)

    // 本批只有已更新/已跳过表：整行不显示（已登记名单不被本批草稿覆盖，也不会发出无文档 id 的请求）
    const noSaved = await mountDone([item('b', { status: 'updated' }), item('c', { status: 'skipped' })])
    expect(noSaved.find('[data-test="done-next-agents"]').exists()).toBe(false)
  })

  it('指定名单时描述为「指定的智能体」', async () => {
    const wrapper = await mountDone([item('a', { status: 'saved' })], { allowedAgentIds: ['sales'] })
    expect(wrapper.find('[data-test="done-next-agents"]').text()).toContain('本批 1 张新表当前对指定的智能体可用')
  })

  it('本批只有已更新/已跳过表：「接下来」标题与下一步引导都不显示', async () => {
    const wrapper = await mountDone([item('b', { status: 'updated' }), item('c', { status: 'skipped' })])
    expect(wrapper.text()).not.toContain('接下来')
    expect(wrapper.find('[data-test="done-next-agents"]').exists()).toBe(false)
  })

  it('英文租户计数单复数：1 张新表用单数文案', async () => {
    await loadLocaleMessages('en')
    i18n.global.locale.value = 'en'
    try {
      const wrapper = await mountDone([item('a', { status: 'saved', docId: 11 })])
      expect(wrapper.find('[data-test="done-next-agents"]').text()).toContain('This 1 new table')
    } finally {
      i18n.global.locale.value = 'zh-CN'
    }
  })

  it('canEditAgents=false：不渲染「设置」，行与说明保留（非管理员由页面传 false）', async () => {
    const wrapper = await mountDone([item('a', { status: 'saved' })], { canEditAgents: false })
    expect(wrapper.find('[data-test="done-edit-agents"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="done-next-agents"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="done-next-agents"]').text()).toContain('本批 1 张新表当前对全部智能体可用')
  })

  it('推断入口只在两张以上新入库（含更新）的表时出现；点击 emit infer-relations', async () => {
    const single = await mountDone([item('a', { status: 'saved' }), item('b', { status: 'skipped' })])
    expect(single.find('[data-test="done-next-relations"]').exists()).toBe(false)

    const multi = await mountDone([item('a', { status: 'saved' }), item('b', { status: 'saved' })])
    expect(multi.find('[data-test="done-next-relations"]').exists()).toBe(true)
    await multi.find('[data-test="done-infer-relations"]').trigger('click')
    expect(multi.emitted('infer-relations')).toBeTruthy()

    const mixed = await mountDone([item('a', { status: 'saved' }), item('b', { status: 'updated' })])
    expect(mixed.find('[data-test="done-next-relations"]').exists()).toBe(true)
  })

  it('底部「完成」emit close', async () => {
    const wrapper = await mountDone([item('a', { status: 'saved' })])
    await wrapper.find('[data-test="done-close"]').trigger('click')
    expect(wrapper.emitted('close')).toBeTruthy()
  })
})
