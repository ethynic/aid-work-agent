import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, KeepAlive, nextTick, ref } from 'vue'
import WecomConversationCenter from '@/components/wecomConversation/WecomConversationCenter.vue'

// 日报证据链接跳转到已缓存的会话记录页时，页面须按新的 conversation/msg 重新定位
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
  id, source_message_id: id, sender_name: '同事', sender_platform: 'wecom', sender_side: 'peer', text, sent_at: null,
})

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

describe('日报证据链接定位（KeepAlive 缓存页重新激活）', () => {
  it('重新激活时按新的 conversation 与 msg 加载并高亮目标消息', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1), conversation(2)] })
    mocks.api.listMessages.mockImplementation(async (id: number) => ({ messages: id === 2
      ? [message(78, '第三条'), message(77, '证据这条'), message(76, '第一条')] : [message(10, '会话一的消息')], has_more: false }))
    mocks.api.messagePageKey.mockReturnValue(null)

    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(mocks.api.listMessages).toHaveBeenLastCalledWith(1, { limit: 100 })

    // 切到每日总结页签（会话记录页被缓存），再点证据链接回来
    const vm = wrapper.vm as unknown as { show: boolean }
    vm.show = false
    await nextTick()
    expect(wrapper.find('#other-tab').exists()).toBe(true)
    mocks.route.query = { conversation: '2', msg: '77' }
    vm.show = true
    await flushPromises()

    expect(mocks.api.listMessages).toHaveBeenCalledTimes(2)
    expect(mocks.api.listMessages).toHaveBeenLastCalledWith(2, { limit: 100 })
    const target = wrapper.find('[data-source-msg-id="77"]')
    expect(target.exists()).toBe(true)
    expect(target.classes()).toContain('ring-2')
    expect(wrapper.find('[data-source-msg-id="10"]').exists()).toBe(false)
  })

  it('同一会话只重新定位消息，不重载时间线；手动切换会话不沿用旧定位', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1), conversation(2)] })
    mocks.api.listMessages.mockResolvedValue({ messages: [message(78, '第三条'), message(77, '证据这条'), message(76, '第一条')], has_more: false })
    mocks.api.messagePageKey.mockReturnValue(null)
    mocks.route.query = { conversation: '1', msg: '77' }
    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(wrapper.find('[data-source-msg-id="77"]').classes()).toContain('ring-2')

    mocks.route.query = { conversation: '1', msg: '76' }
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-source-msg-id="76"]').classes()).toContain('ring-2')
    expect(wrapper.find('[data-source-msg-id="77"]').classes()).not.toContain('ring-2')

    // 手动切换会话不沿用路由里的旧定位
    await wrapper.findAll('[data-testid="conversation-list"] button')[1]!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-source-msg-id="76"]').classes()).not.toContain('ring-2')
  })

  it('经页签切回保留手动选择的会话；再点同一证据（新序号）重新定位', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    mocks.api.listConversations.mockResolvedValue({ conversations: [conversation(1), conversation(2)] })
    mocks.api.listMessages.mockImplementation(async (id: number) => ({ messages: [message(id * 100 + 7, '证据这条'), message(id * 100 + 6, '另一条')], has_more: false }))
    mocks.api.messagePageKey.mockReturnValue(null)
    mocks.route.query = { conversation: '2', msg: '207', at: '1' }
    wrapper = mount(Host, { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    expect(wrapper.find('[data-source-msg-id="207"]').classes()).toContain('ring-2')

    // 用户手动切到会话 1，再切到每日总结页签
    await wrapper.findAll('[data-testid="conversation-list"] button')[0]!.trigger('click')
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-source-msg-id="107"]').exists()).toBe(true)
    const vm = wrapper.vm as unknown as { show: boolean }
    vm.show = false
    await nextTick()

    // 经页签切回：hub 的 switchTab 不带 query，保留手动选择的会话 1
    mocks.route.query = {}
    vm.show = true
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-source-msg-id="107"]').exists()).toBe(true)

    // 再点同一条证据：序号变化，重新定位到会话 2 的 207
    vm.show = false
    await nextTick()
    mocks.route.query = { conversation: '2', msg: '207', at: '2' }
    vm.show = true
    await flushPromises()
    expect(mocks.api.listMessages).toHaveBeenCalledTimes(3)
    expect(mocks.api.listMessages).toHaveBeenLastCalledWith(2, { limit: 100 })
    expect(wrapper.find('[data-source-msg-id="207"]').classes()).toContain('ring-2')
    expect(wrapper.find('[data-source-msg-id="107"]').exists()).toBe(false)
  })
})
