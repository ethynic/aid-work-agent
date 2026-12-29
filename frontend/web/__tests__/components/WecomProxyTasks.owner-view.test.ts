import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { canSeeAllTenant, isOwnRow, ownerText } from '@/components/wecomConversation/ownerLabel'
import WecomProxyTasks from '@/components/wecomConversation/WecomProxyTasks.vue'

// 独立测试智能体补充：普通用户视图无属主列且操作齐全；ownerLabel 文案回落。
// （管理员视图的属主列与非本人隐藏写按钮由 WecomProxyTasks.workbench.test.ts 覆盖。）

const proxyApi = vi.hoisted(() => ({
  listProxyTasks: vi.fn(), getProxyTask: vi.fn(), createProxyTask: vi.fn(),
  editProxyTask: vi.fn(), deleteProxyTask: vi.fn(), startProxyTask: vi.fn(), stopProxyTask: vi.fn(),
  recoverProxyTarget: vi.fn(), getProxyAccountAlert: vi.fn(), setProxyAccountAlert: vi.fn(),
}))
const conversationApi = vi.hoisted(() => ({ listDirectory: vi.fn() }))
const subagentApi = vi.hoisted(() => ({ listSubagents: vi.fn() }))
const notificationsApi = vi.hoisted(() => ({
  taskRules: vi.fn(), createRule: vi.fn(), registerTenantTarget: vi.fn(), tenantTest: vi.fn(),
}))
const authState = vi.hoisted(() => ({ admin: null as { user_id: string; role: string } | null }))
vi.mock('@/api/wecomProxy', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...proxyApi,
}))
vi.mock('@/api/notifications', () => ({ notificationsAPI: notificationsApi }))
vi.mock('@/api/wecomConversation', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...conversationApi,
}))
vi.mock('@/api/subagent', () => subagentApi)
vi.mock('@/composables/useTenantAuth', async () => {
  const { computed } = await import('vue')
  return { useTenantAuth: () => ({
    admin: computed(() => authState.admin), isLoggedIn: { value: true }, logout: vi.fn(),
  }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ query: {} as Record<string, string> })
  return { useRoute: () => route, useRouter: () => ({ push: vi.fn() }) }
})

let wrapper: VueWrapper | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks() })

const taskBase = {
  id: 7, tenant_id: 't1', user_id: 'u1', profile_id: 'main', instance_id: null,
  device_id: 'device-a', wecom_account_id: 'account-a', self_user_id: 'account-a',
  title: '售前群代理', agent_id: 'agent-a', instruction: '有咨询就回答',
  stop_requested: false, revision: 1, created_at: '2026-11-07T09:00:00Z',
  updated_at: '2026-11-08T09:00:00Z', deleted_at: null,
}
const stoppedTask = { ...taskBase, status: 'stopped', active_target_count: 2 }
const runningTask = { ...taskBase, id: 8, title: '运行中的任务', status: 'running', active_target_count: 1 }

describe('企微代理任务普通用户视图（属主列不应出现）', () => {
  it('普通用户列表无属主列，本人行操作按钮齐全', async () => {
    authState.admin = { user_id: 'u1', role: 'user' }
    proxyApi.listProxyTasks.mockResolvedValue({ tasks: [stoppedTask, runningTask] })
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [] } })
    notificationsApi.taskRules.mockResolvedValue({ rules: [] })
    subagentApi.listSubagents.mockResolvedValue({ success: true, data: [] })
    conversationApi.listDirectory.mockResolvedValue({
      device_id: 'device-a', self_user_id: 'account-a', source_generation: 'gen-a',
      conversations: [], next_cursor: null,
    })
    wrapper = mount(WecomProxyTasks, {
      global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } },
    })
    await flushPromises()
    const headers = wrapper!.findAll('thead th').map(cell => cell.text())
    expect(headers).not.toContain('属主')
    expect(headers).toEqual(['状态', '标题', '智能体', '最近检查', '回答积分', '操作'])
    const [stoppedRow, runningRow] = wrapper!.findAll('tbody tr')
    expect(stoppedRow!.findAll('button').map(button => button.text()))
      .toEqual(expect.arrayContaining(['详情', '启动', '编辑', '删除']))
    expect(runningRow!.findAll('button').map(button => button.text()))
      .toEqual(expect.arrayContaining(['详情', '停止', '编辑']))
  })
})

describe('ownerLabel 文案与判定', () => {
  const t = (key: string) => (key === 'wecom.common.ownerSelf' ? '我' : key)

  it('本人行显示「我」，他人行回落 owner_name 再回落 user_id，全空为破折号', () => {
    const admin = { user_id: 'u1', phone: '', username: '', role: 'tenant_admin' }
    expect(isOwnRow({ user_id: 'u1' }, admin)).toBe(true)
    expect(ownerText({ user_id: 'u1', owner_name: '同事乙' }, admin, t)).toBe('我')
    expect(ownerText({ user_id: 'u2', owner_name: '同事乙' }, admin, t)).toBe('同事乙')
    expect(ownerText({ user_id: 'u2', owner_name: null }, admin, t)).toBe('u2')
    expect(ownerText({ user_id: null, owner_name: null }, admin, t)).toBe('—')
    expect(canSeeAllTenant(admin)).toBe(true)
    expect(canSeeAllTenant({ user_id: 'u1', phone: '', username: '', role: 'user' })).toBe(false)
    expect(canSeeAllTenant(null)).toBe(false)
  })
})
