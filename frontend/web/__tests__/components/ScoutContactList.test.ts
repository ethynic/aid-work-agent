/**
 * ScoutContactList（AI寻客记录页）组件测试
 *
 * 验证：
 * - 渲染：mock listContacts 返回 2 条坐标（电话掩码 + 邮箱），列表展示公司/联系人/状态
 * - 电话显码：点击掩码号码调用 revealContactPhone 并显示明文
 * - 详情侧栏：点击「详情」加载 getContactDetail，展示来源链接与页面摘录
 */
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const listContactsMock = vi.fn()
const listRunsMock = vi.fn()
const getContactDetailMock = vi.fn()
const revealContactPhoneMock = vi.fn()

// mock vue-router：routeState.query 可变，验证 URL run_id 参数预置批次过滤
const routeState: { query: Record<string, any> } = { query: {} }
vi.mock('vue-router', () => ({
  useRoute: () => routeState,
}))

vi.mock('@/api/leadScout', () => ({
  leadScoutAPI: {
    listRuns: (...args: any[]) => listRunsMock(...args),
    listContacts: (...args: any[]) => listContactsMock(...args),
    getContactDetail: (...args: any[]) => getContactDetailMock(...args),
    revealContactPhone: (...args: any[]) => revealContactPhoneMock(...args),
  },
  scoutStatusColors: {
    ready: 'bg-success-100 text-success-700',
    needs_verification: 'bg-warning-100 text-warning-700',
  },
}))

vi.mock('@/utils/date', () => ({
  formatShortDateTime: (v?: string) => (v ? v.slice(0, 10) : '-'),
}))

const downloadViaTicketMock = vi.fn()
vi.mock('@/utils/download', () => ({
  downloadViaTicket: (...args: any[]) => downloadViaTicketMock(...args),
}))

import ScoutContactList from '@/components/aiLeadScout/ScoutContactList.vue'

const contactRows = [
  {
    id: 11, run_id: 1, company_name: '北京京安建设工程有限公司', contact_name: '张三',
    title: '总经理', channel: 'call', value: '139****2193', phone_type: 'mobile',
    status: 'ready', created_at: '2026-12-04T16:41:00',
  },
  {
    id: 12, run_id: 1, company_name: '惠州中邦旅行社有限公司', contact_name: '周某',
    title: '法人', channel: 'email', value: 'zhou@zhongbang.com', status: 'needs_verification',
    created_at: '2026-12-04T16:41:00',
  },
]

describe('ScoutContactList 寻客记录页', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = {}
    listRunsMock.mockResolvedValue({ items: [{ id: 1, campaign: 'cn-ai-build-tour-20261204', label: '建筑旅游决策人手机号', created_at: '2026-12-04T16:41:00' }], total: 1 })
    listContactsMock.mockResolvedValue({ items: contactRows, total: 2, page: 1, page_size: 20 })
    getContactDetailMock.mockResolvedValue({
      ...contactRows[0], value: '139****2193',
      source_url: 'https://www.b2b168.com/detail/1', evidence: '页面同页：法定代表人 张三 电话 13911382193',
      notes: '注册资本 1000 万',
    })
    revealContactPhoneMock.mockResolvedValue({ contact_id: 11, phone: '13911382193' })
  })

  function mountList() {
    return mount(ScoutContactList)
  }

  it('渲染联系人列表：电话掩码 + 邮箱 + 校验状态', async () => {
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('北京京安建设工程有限公司')
    expect(wrapper.text()).toContain('惠州中邦旅行社有限公司')
    expect(wrapper.text()).toContain('139****2193')
    expect(wrapper.text()).toContain('zhou@zhongbang.com')
    expect(wrapper.text()).toContain('校验通过')
    expect(wrapper.text()).toContain('待核验')
  })

  it('点击掩码号码显码，展示完整号码', async () => {
    const wrapper = mountList()
    await flushPromises()
    const phoneBtn = wrapper.findAll('button').find(b => b.text().includes('139****2193'))
    expect(phoneBtn).toBeTruthy()
    await phoneBtn!.trigger('click')
    await flushPromises()
    expect(revealContactPhoneMock).toHaveBeenCalledWith(11)
    expect(wrapper.text()).toContain('13911382193')
  })

  it('点击导出：携当前筛选条件走票据原生下载，导出中禁用按钮', async () => {
    downloadViaTicketMock.mockResolvedValue(undefined)
    const wrapper = mountList()
    await flushPromises()
    const exportBtn = wrapper.findAll('button').find(b => b.text() === '导出')
    expect(exportBtn).toBeTruthy()
    await exportBtn!.trigger('click')
    await flushPromises()
    expect(downloadViaTicketMock).toHaveBeenCalledTimes(1)
    const [path, filename, params] = downloadViaTicketMock.mock.calls[0]
    expect(path).toBe('/api/lead-scout/contacts/export')
    expect(filename).toContain('xlsx')
    expect(params).toEqual({})  // 默认筛选为空：全量导出
  })

  it('点击导出：筛选条件随下载参数传递', async () => {
    downloadViaTicketMock.mockResolvedValue(undefined)
    const wrapper = mountList()
    await flushPromises()
    // script setup 状态经 VTU 的 setup-state 代理直接改（原生 select 触发 v-model 较繁琐）
    const vm = wrapper.vm as any
    vm.filters.run_id = '3'
    vm.filters.channel = 'call'
    vm.filters.status = 'ready'
    vm.keyword = '真空'
    await flushPromises()
    const exportBtn = wrapper.findAll('button').find(b => b.text() === '导出')
    await exportBtn!.trigger('click')
    await flushPromises()
    expect(downloadViaTicketMock).toHaveBeenCalledWith(
      '/api/lead-scout/contacts/export',
      expect.any(String),
      { run_id: '3', channel: 'call', status: 'ready', keyword: '真空' },
    )
  })

  it('URL 带 run_id 参数时预置批次过滤并按 run_id 查询', async () => {
    routeState.query = { run_id: '3', expand_menu: 'ai-lead-scout' }
    mountList()
    await flushPromises()
    expect(listContactsMock).toHaveBeenCalledWith(expect.objectContaining({ run_id: '3' }))
    // 清理：routeState 是模块级对象，还原避免影响其他用例
    routeState.query = {}
  })

  it('点击详情加载证据：来源链接与页面摘录', async () => {
    const wrapper = mountList()
    await flushPromises()
    const detailBtn = wrapper.findAll('button').find(b => b.text().trim() === '详情')
    expect(detailBtn).toBeTruthy()
    await detailBtn!.trigger('click')
    await flushPromises()
    expect(getContactDetailMock).toHaveBeenCalledWith(11)
    // 详情侧栏 Teleport 到 body，wrapper.text() 不含其内容
    const bodyText = document.body.textContent || ''
    expect(bodyText).toContain('https://www.b2b168.com/detail/1')
    expect(bodyText).toContain('页面同页：法定代表人 张三 电话 13911382193')
    wrapper.unmount()
  })
})
