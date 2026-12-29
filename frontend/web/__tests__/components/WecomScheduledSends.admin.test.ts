import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomScheduledSends from '@/components/wecomConversation/WecomScheduledSends.vue'

const api = vi.hoisted(() => ({
  listScheduledSends: vi.fn(), listScheduledSendExecutions: vi.fn(),
  setScheduledSendState: vi.fn(), deleteScheduledSend: vi.fn(),
}))
const authState = vi.hoisted(() => ({ admin: null as { user_id: string; role: string } | null }))
vi.mock('@/api/wecomConversation', () => api)
vi.mock('@/composables/useTenantAuth', async () => {
  const { computed } = await import('vue')
  return { useTenantAuth: () => ({
    admin: computed(() => authState.admin), isLoggedIn: { value: true }, logout: vi.fn(),
  }) }
})
vi.mock('vue-router', () => ({ useRoute: () => ({ params: {} }), useRouter: () => ({ push: vi.fn() }) }))
vi.mock('vue-toastification', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }))

let wrapper: VueWrapper | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks() })

const plan = (taskId: string, userId: string, ownerName: string | null, status = 'paused') => ({
  task_id: taskId, user_id: userId, owner_name: ownerName, name: `计划 ${taskId}`,
  text: '正文', sessions: ['ws1.a.R1'], schedule_type: 'once', time_config: { run_at: '2099-01-01 09:00:00' },
  status, next_due_at: null, device_id: 'device-a', account: 'acc',
  device_name: '固定设备', session_names: { 'ws1.a.R1': '售前群' },
})
const execution = (id: number, userId: string, ownerName: string | null) => ({
  id, task_id: 'plan-1', user_id: userId, owner_name: ownerName, plan_name: '计划 plan-1',
  session_name: '售前群', due_at: '2099-01-01 09:00', started_at: null, status: 'failed' as const,
  reason: '本次发送失败', diagnostic_id: String(id),
})

describe('企微定时发送管理员全租户只读视图', () => {
  it('计划表增加属主列，非本人行只保留记录按钮，本人行操作齐全', async () => {
    authState.admin = { user_id: 'u1', role: 'tenant_admin' }
    api.listScheduledSends.mockResolvedValue({ plans: [plan('own-1', 'u1', null), plan('other-1', 'u2', '同事乙')], has_more: false })
    wrapper = mount(WecomScheduledSends, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(wrapper!.findAll('thead th').map(cell => cell.text())).toEqual([
      '配置名称', '发送设备 / 企微账号', '发送规则', '属主', '下次计划时间', '状态', '操作',
    ])
    const [ownRow, foreignRow] = wrapper!.findAll('tbody tr')
    expect(ownRow!.text()).toContain('我')
    expect(ownRow!.findAll('button').map(button => button.text())).toEqual(['启用', '编辑', '记录', '删除'])
    expect(foreignRow!.text()).toContain('同事乙')
    expect(foreignRow!.findAll('button').map(button => button.text())).toEqual(['记录'])
  })

  it('执行记录表增加属主列并显示属主名', async () => {
    authState.admin = { user_id: 'u1', role: 'tenant_admin' }
    api.listScheduledSendExecutions.mockResolvedValue({
      executions: [execution(1, 'u2', '同事乙'), execution(2, 'u1', null)], has_more: false })
    wrapper = mount(WecomScheduledSends, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    await wrapper!.findAll('button').find(button => button.text() === '执行记录')!.trigger('click')
    await flushPromises()
    expect(api.listScheduledSendExecutions).toHaveBeenCalled()
    expect(wrapper!.findAll('thead th').map(cell => cell.text())).toEqual([
      '配置名称', '会话', '属主', '计划发送时间', '实际开始时间', '结果', '诊断编号',
    ])
    const rows = wrapper!.findAll('tbody tr')
    expect(rows[0]!.text()).toContain('同事乙')
    expect(rows[1]!.text()).toContain('我')
  })

  it('普通用户视图没有属主列，写操作不受影响', async () => {
    authState.admin = { user_id: 'u1', role: 'user' }
    api.listScheduledSends.mockResolvedValue({ plans: [plan('own-1', 'u1', null, 'active')], has_more: false })
    api.setScheduledSendState.mockResolvedValue({ plan: plan('own-1', 'u1', null, 'paused') })
    wrapper = mount(WecomScheduledSends, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(wrapper!.findAll('thead th').map(cell => cell.text())).toEqual([
      '配置名称', '发送设备 / 企微账号', '发送规则', '下次计划时间', '状态', '操作',
    ])
    expect(wrapper!.text()).not.toContain('属主')
    await wrapper!.findAll('tbody tr')[0]!.findAll('button').find(button => button.text() === '暂停')!.trigger('click')
    await flushPromises()
    expect(api.setScheduledSendState).toHaveBeenCalledWith('own-1', 'pause')
  })
})
