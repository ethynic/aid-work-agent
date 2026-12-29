import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import WecomAgentHub from '@/components/wecomConversation/WecomAgentHub.vue'

// 内嵌页面打桩，此处只验壳的 Tab 编排；created 计数用于验证换绑后重新挂载。
const pageState = vi.hoisted(() => ({ conversations: 0, daily: 0, proxy: 0, scheduled: 0 }))
vi.mock('@/components/wecomConversation/WecomConversationCenter.vue', () => ({
  default: {
    name: 'WecomConversationCenter', created() { pageState.conversations += 1 },
    template: '<div data-testid="page-conversations" />',
  },
}))
vi.mock('@/components/wecomConversation/WecomConversationDaily.vue', () => ({
  default: {
    name: 'WecomConversationDaily', created() { pageState.daily += 1 },
    template: '<div data-testid="page-daily" />',
  },
}))
vi.mock('@/components/wecomConversation/WecomProxyTasks.vue', () => ({
  default: {
    name: 'WecomProxyTasks', created() { pageState.proxy += 1 },
    template: '<div data-testid="page-proxy" />',
  },
}))
vi.mock('@/components/wecomConversation/WecomScheduledSends.vue', () => ({
  default: {
    name: 'WecomScheduledSends', created() { pageState.scheduled += 1 },
    template: '<div data-testid="page-scheduled" />',
  },
}))
// 换绑提示条打桩：按钮点击即发出 done，模拟「换绑完成后」
vi.mock('@/components/wecomConversation/WecomDeviceRebind.vue', () => ({
  default: {
    name: 'WecomDeviceRebind', emits: ['done'],
    template: '<button data-testid="rebind-done" @click="$emit(\'done\')" />',
  },
}))

const routeState = vi.hoisted(() => ({
  route: { params: { tenant_id: 't1' } as Record<string, string> },
}))
const pushed = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => routeState.route,
  useRouter: () => ({ push: pushed }),
}))

function mountHub() {
  return mount(WecomAgentHub)
}

beforeEach(() => {
  pushed.mockClear()
  routeState.route = { params: { tenant_id: 't1' } }
})

describe('WecomAgentHub（企业微信Agent 三入口合并壳）', () => {
  it('默认 Tab 为会话记录并渲染对应页面', () => {
    routeState.route = { params: { tenant_id: 't1' } }
    const wrapper = mountHub()
    expect(wrapper.find('[data-testid="wecom-agent-tab-conversations"]').classes())
      .toContain('bg-primary-50')
    expect(wrapper.find('[data-testid="page-conversations"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('企业微信Agent')
    wrapper.unmount()
  })

  it('自动聊天配置使用原代理入口，已有书签仍可打开', () => {
    routeState.route = { params: { tenant_id: 't1', tab: 'proxy' } }
    const wrapper = mountHub()
    const tab = wrapper.find('[data-testid="wecom-agent-tab-proxy"]')
    expect(tab.text()).toBe('自动聊天配置')
    expect(tab.classes()).toContain('bg-primary-50')
    expect(wrapper.find('[data-testid="page-proxy"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="page-conversations"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('定时消息发送与监控同级，并可由链接直达', () => {
    routeState.route = { params: { tenant_id: 't1', tab: 'scheduled' } }
    const wrapper = mountHub()
    expect(wrapper.get('[data-testid="wecom-agent-tab-scheduled"]').text()).toBe('定时消息发送')
    expect(wrapper.get('[data-testid="wecom-agent-tab-scheduled"]').attributes('aria-current')).toBe('page')
    expect(wrapper.find('[data-testid="page-scheduled"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('非法 tab 值回落会话记录', () => {
    routeState.route = { params: { tenant_id: 't1', tab: 'hacked' } }
    const wrapper = mountHub()
    expect(wrapper.find('[data-testid="page-conversations"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('点击 Tab 按名跳转（携带租户与目标 tab）', async () => {
    routeState.route = { params: { tenant_id: 't1' } }
    const wrapper = mountHub()
    await wrapper.find('[data-testid="wecom-agent-tab-daily"]').trigger('click')
    expect(pushed).toHaveBeenCalledWith({
      name: 'tenant-wecom-agent',
      params: { tenant_id: 't1', tab: 'daily' },
    })
    wrapper.unmount()
  })

  it('点击当前 Tab 不产生跳转', async () => {
    routeState.route = { params: { tenant_id: 't1' } }
    const wrapper = mountHub()
    await wrapper.find('[data-testid="wecom-agent-tab-conversations"]').trigger('click')
    expect(pushed).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('换绑完成后页面重新挂载（KeepAlive 下 key 变化即重建实例）', async () => {
    routeState.route = { params: { tenant_id: 't1' } }
    const before = pageState.conversations
    const wrapper = mountHub()
    expect(pageState.conversations).toBe(before + 1)
    await wrapper.find('[data-testid="rebind-done"]').trigger('click')
    expect(pageState.conversations).toBe(before + 2)
    wrapper.unmount()
  })
})
