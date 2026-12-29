import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomConversationCenter from '@/components/wecomConversation/WecomConversationCenter.vue'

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
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks() })

describe('企微群聊消息的平台标记', () => {
  it('只标出已确认的微信发言人，企微及未知发言人没有平台标签', async () => {
    api.listConversations.mockResolvedValue({ conversations: [
      { id: 1, name: '项目群', kind: 'group', timezone: 'Asia/Shanghai', source_account_id: 'account-a' },
    ] })
    api.listMessages.mockResolvedValue({ messages: [
      { id: 3, source_message_id: 3, sender_name: '未核实', sender_platform: 'unknown', sender_side: 'peer', text: '第三条' },
      { id: 2, source_message_id: 2, sender_name: '企微同事', sender_platform: 'wecom', sender_side: 'peer', text: '第二条' },
      { id: 1, source_message_id: 1, sender_name: '微信客户', sender_platform: 'wechat', sender_side: 'peer', text: '第一条' },
    ], has_more: false })
    api.messagePageKey.mockReturnValue({ sent: 'infinity', id: 1 })

    wrapper = mount(WecomConversationCenter, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    const bubbles = wrapper.findAll('[data-source-msg-id]')
    expect(bubbles).toHaveLength(3)
    expect(bubbles[0]!.element.parentElement?.textContent).toContain('微信客户（微信用户）')
    expect(bubbles[1]!.element.parentElement?.textContent).toContain('企微同事')
    expect(bubbles[1]!.element.parentElement?.textContent).not.toContain('（企微）')
    expect(bubbles[2]!.element.parentElement?.textContent).toContain('未核实')
    expect(bubbles[2]!.element.parentElement?.textContent).not.toContain('（微信用户）')
  })
})

describe('企微会话中心管理员全租户只读视图', () => {
  it('会话项标注属主，列表按 200 一页拉取直到取完', async () => {
    authState.admin = { user_id: 'admin-1', role: 'tenant_admin' }
    const row = (id: number, userId: string, ownerName: string | null) => ({
      id, user_id: userId, owner_name: ownerName, name: `会话 ${id}`, kind: 'group',
      timezone: 'Asia/Shanghai', source_account_id: 'account-a',
    })
    api.listConversations
      .mockResolvedValueOnce({ conversations: Array.from({ length: 200 }, (_, i) => row(i + 1, i % 2 ? 'u2' : 'admin-1', i % 2 ? '同事乙' : null)) })
      .mockResolvedValueOnce({ conversations: [row(201, 'u2', '同事乙')] })
    api.listMessages.mockResolvedValue({ messages: [], has_more: false })
    api.messagePageKey.mockReturnValue(null)

    wrapper = mount(WecomConversationCenter, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(api.listConversations).toHaveBeenCalledTimes(2)
    expect(api.listConversations).toHaveBeenNthCalledWith(1, { limit: 200, offset: 0 })
    expect(api.listConversations).toHaveBeenNthCalledWith(2, { limit: 200, offset: 200 })
    const list = wrapper.get('[data-testid="conversation-list"]')
    expect(list.findAll('button')).toHaveLength(201)
    expect(list.text()).toContain('属主 我')
    expect(list.text()).toContain('属主 同事乙')
  })
})
