import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomConversationCenter from '@/components/wecomConversation/WecomConversationCenter.vue'

// 独立测试智能体补充：会话记录页管理员全租户列表分页拉取直到取完（mock 三页）。
// （开发者 WecomConversationCenter.platform.test.ts 用两页验证同一循环。）

const api = vi.hoisted(() => ({ listConversations: vi.fn(), listMessages: vi.fn(), messagePageKey: vi.fn() }))
const authState = vi.hoisted(() => ({ admin: null as { user_id: string; role: string } | null }))
vi.mock('@/api/wecomConversation', () => api)
vi.mock('@/composables/useTenantAuth', async () => {
  const { computed } = await import('vue')
  return { useTenantAuth: () => ({
    admin: computed(() => authState.admin), isLoggedIn: { value: true }, logout: vi.fn(),
  }) }
})
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({ push: vi.fn() }) }))

let wrapper: VueWrapper | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks(); authState.admin = null })

const row = (id: number) => ({
  id, user_id: id % 2 ? 'admin-1' : 'u2', owner_name: id % 2 ? null : '同事乙',
  name: `会话 ${id}`, kind: 'group', timezone: 'Asia/Shanghai', source_account_id: 'account-a',
})

describe('企微会话中心管理员列表分页取完（三页以上）', () => {
  it('按 200 一页连续拉取 0/200/400 三个 offset，450 条全部进入列表', async () => {
    authState.admin = { user_id: 'admin-1', role: 'tenant_admin' }
    api.listConversations
      .mockResolvedValueOnce({ conversations: Array.from({ length: 200 }, (_, i) => row(i + 1)) })
      .mockResolvedValueOnce({ conversations: Array.from({ length: 200 }, (_, i) => row(i + 201)) })
      .mockResolvedValueOnce({ conversations: Array.from({ length: 50 }, (_, i) => row(i + 401)) })
    api.listMessages.mockResolvedValue({ messages: [], has_more: false })
    api.messagePageKey.mockReturnValue(null)

    wrapper = mount(WecomConversationCenter, {
      global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } },
    })
    await flushPromises()
    expect(api.listConversations).toHaveBeenCalledTimes(3)
    expect(api.listConversations).toHaveBeenNthCalledWith(1, { limit: 200, offset: 0 })
    expect(api.listConversations).toHaveBeenNthCalledWith(2, { limit: 200, offset: 200 })
    expect(api.listConversations).toHaveBeenNthCalledWith(3, { limit: 200, offset: 400 })
    const list = wrapper.get('[data-testid="conversation-list"]')
    expect(list.findAll('button')).toHaveLength(450)
    expect(list.text()).toContain('会话 450')
  })
})
