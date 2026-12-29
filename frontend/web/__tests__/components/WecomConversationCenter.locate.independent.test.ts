import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, KeepAlive, nextTick, ref } from 'vue'
import WecomConversationCenter from '@/components/wecomConversation/WecomConversationCenter.vue'

// 独立验证智能体补充用例：覆盖主控者 locate 测试之外的三个边界——
// ① 证据消息不在首页：KeepAlive 重新激活后经 listMessages(before) 向上翻页定位；
// ② 目标会话已不在列表（如已删除）：不报错、不改变当前会话，且不误消耗定位键；
// ③ 同一参数重复激活不重复请求。

const mocks = vi.hoisted(() => ({
  api: { listConversations: vi.fn(), listMessages: vi.fn(), messagePageKey: vi.fn() },
  route: null as unknown as { query: Record<string, string> },
}))
vi.mock('@/api/wecomConversation', () => mocks.api)
vi.mock('@/composables/useTenantAuth', async () => {
  const { computed } = await import('vue')
  return { useTenantAuth: () => ({
    admin: computed(() => null), isLoggedIn: { value: true }, logout: vi.fn(),
  }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  mocks.route = reactive({ query: {} })
  return { useRoute: () => mocks.route, useRouter: () => ({ push: vi.fn() }) }
})

const conversation = (id: number) => ({ id, name: `会话 ${id}`, kind: 'group', timezone: 'Asia/Shanghai', source_account_id: 'account-a' })
const message = (id: number, text: string) => ({
  id, source_message_id: id, sender_name: '同事', sender_platform: 'wecom', sender_side: 'peer', text,
  sent_at: `t-${id}`,
})

// messagePageKey 与真实实现同口径（sent_at ?? 'infinity'），让 before 翻页键可断言
mocks.api.messagePageKey.mockImplementation((m: { sent_at?: string; id: number } | null) =>
  m ? { sent: m.sent_at ?? 'infinity', id: m.id } : null)

/** 宿主：模拟 WecomAgentHub 的 KeepAlive，在会话记录页与其他页签之间切换。 */
const Host = defineComponent({
  setup() { return { show: ref(true) } },
  render() {
    return h(KeepAlive, null, {
      default: () => this.show ? h(WecomConversationCenter, { embedded: true }) : h('div', { id: 'other-tab' }, '其他页签'),
    })
  },
})

let wrapper: VueWrapper | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks(); mocks.route.query = {} })

describe('日报证据链接定位补充边界（独立验证）', () => {
  it('证据消息不在首页时重新激活，向上翻页后定位并高亮', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1), conversation(5)] })
    // 会话 1：初始默认页；会话 5：首页（最近 100 条 200..101）不含证据消息 55
    // （会话 1 消息 id 用 300，避开会话 5 的 1..200，断言互不混淆）
    mocks.api.listMessages.mockImplementation(async (id: number, params?: { before?: { sent: string; id: number } | null }) => {
      if (id === 1) return { messages: [message(300, '会话一的消息')], has_more: false }
      if (params?.before) return { messages: Array.from({ length: 100 }, (_, i) => message(100 - i, `旧消息 ${100 - i}`)), has_more: false }
      return { messages: Array.from({ length: 100 }, (_, i) => message(200 - i, `新消息 ${200 - i}`)), has_more: true }
    })

    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(mocks.api.listMessages).toHaveBeenLastCalledWith(1, { limit: 100 })

    // 切走再切回，路由指向会话 5 的第 55 条（不在最近 100 条首页内）
    const vm = wrapper.vm as unknown as { show: boolean }
    vm.show = false
    await nextTick()
    mocks.route.query = { conversation: '5', msg: '55' }
    vm.show = true
    await flushPromises()

    // 首页一次 + 向上翻页一次（before 键取首页最早项 101），定位成功
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(3)
    expect(mocks.api.listMessages).toHaveBeenNthCalledWith(2, 5, { limit: 100 })
    expect(mocks.api.listMessages).toHaveBeenNthCalledWith(3, 5, { before: { sent: 't-101', id: 101 }, limit: 100 })
    const target = wrapper.find('[data-source-msg-id="55"]')
    expect(target.exists()).toBe(true)
    expect(target.classes()).toContain('ring-2')
    expect(wrapper.find('[data-source-msg-id="300"]').exists()).toBe(false)
  })

  it('目标会话不在列表时不报错、不改变当前会话，也不误消耗定位键', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1)] })
    mocks.api.listMessages.mockResolvedValue({ messages: [message(10, '会话一的消息')], has_more: false })

    mocks.route.query = { conversation: '1' }
    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(wrapper.find('h2').text()).toContain('会话 1')

    // 证据链接指向已删除的会话 999：静默忽略，停留在会话 1
    const vm = wrapper.vm as unknown as { show: boolean }
    vm.show = false
    await nextTick()
    mocks.route.query = { conversation: '999', msg: '88' }
    vm.show = true
    await flushPromises()

    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(mocks.api.listMessages).toHaveBeenLastCalledWith(1, { limit: 100 })
    expect(wrapper.find('h2').text()).toContain('会话 1')
    expect(wrapper.find('[data-source-msg-id="10"]').exists()).toBe(true)
    expect(wrapper.find('[data-source-msg-id="88"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="conversation-list"] button')[0]!.attributes('aria-current')).toBe('true')

    // 缺失目标未消耗定位键：随后指向当前会话内消息的定位仍然生效（同会话不重载）
    mocks.route.query = { conversation: '1', msg: '10' }
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-source-msg-id="10"]').classes()).toContain('ring-2')
  })

  it('同一参数重复激活不重复请求', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1)] })
    mocks.api.listMessages.mockResolvedValue({ messages: [message(77, '证据这条'), message(76, '第一条')], has_more: false })

    mocks.route.query = { conversation: '1', msg: '77' }
    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-source-msg-id="77"]').classes()).toContain('ring-2')

    // 同一路由参数来回切页签：不触发新的消息请求，高亮保持
    const vm = wrapper.vm as unknown as { show: boolean }
    vm.show = false
    await nextTick()
    vm.show = true
    await flushPromises()
    vm.show = false
    await nextTick()
    vm.show = true
    await flushPromises()

    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-source-msg-id="77"]').classes()).toContain('ring-2')
  })
})
