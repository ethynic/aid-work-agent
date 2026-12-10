import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { expect, it, vi } from 'vitest'
import { listDevices } from '@/api/localTools'
import { getBatch, listBatches, listFriendBatches, listGroups } from '@/api/weixinAgent'
import { agentRoutes } from '@/router/agentRoutes'

vi.mock('@/api/localTools', () => ({ listDevices: vi.fn(), createWeixinSummary: vi.fn(), getWeixinSummary: vi.fn() }))
vi.mock('@/api/weixinAgent', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/weixinAgent')>(),
  getBatch: vi.fn(), listBatches: vi.fn(), listGroups: vi.fn(), listFriendBatches: vi.fn(),
}))
vi.mock('@/composables/useTenantAuth', () => ({
  useTenantAuth: () => ({ admin: null, isLoggedIn: true, logout: vi.fn() }),
}))
// Keep the actual tenant route records and outer views. Only stub the push leaf
// content, whose data and controls are covered by the marketing component tests.
vi.mock('@/components/weixinMarketing/AutomationList.vue', () => ({ default: { template: '<div>推送列表</div>' } }))
vi.mock('@/components/weixinMarketing/RunDetail.vue', () => ({ default: { template: '<div>推送运行详情</div>' } }))

it('keeps all three workspaces reachable from push pages and follows URL selection, including back navigation', async () => {
  vi.mocked(listDevices).mockResolvedValue([])
  vi.mocked(listGroups).mockResolvedValue([])
  vi.mocked(listBatches).mockResolvedValue({ batches: [], has_more: false })
  vi.mocked(listFriendBatches).mockResolvedValue({ batches: [], has_more: false })
  vi.mocked(getBatch).mockResolvedValue({
    id: 'batch-fixture', source: 'manual', title: null, retry_batch_id: null, state: 'succeeded',
    groups: [], device_id: 'test-device', start_at: '2026-11-22T03:00:00Z',
    end_at: '2026-11-23T03:00:00Z', created_at: '2026-11-23T03:00:00Z',
  })
  const tenant = agentRoutes.find(route => route.path === '/t/:tenant_id')!
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: tenant.path,
      component: RouterView,
      children: [
        ...(tenant.children ?? []).filter(route => route.path.startsWith('weixin-')),
        { path: 'local-tools', name: 'tenant-local-tools', component: { template: '<div />' } },
      ],
    }],
  })

  await router.push('/t/test/weixin-agent/push')
  const wrapper = mount(RouterView, { global: { plugins: [router], stubs: { AppHeader: true }, provide: { toggleSidebar: vi.fn() } } })
  await flushPromises()
  const nav = () => wrapper.get('nav[aria-label="微信 Agent 功能"]')
  const verifyNav = (active: string) => {
    const links = nav().findAll('a')
    expect(links.map(link => link.text())).toEqual(['群聊总结', '批量加好友', '定时推送'])
    expect(links.filter(link => link.attributes('aria-current')).map(link => link.text())).toEqual([active])
  }
  const verifyFriendUpload = () => {
    const friends = wrapper.get('#weixin-workspace-friends')
    expect(friends.isVisible()).toBe(true)
    expect(friends.find('input[type=file]').exists()).toBe(true)
  }
  const nextNavigation = () => new Promise<void>(resolve => {
    const unhook = router.afterEach(() => {
      unhook()
      resolve()
    })
  })
  const navigate = async (text: string) => {
    const finished = nextNavigation()
    await nav().findAll('a').find(link => link.text() === text)!.trigger('click')
    await finished
    await flushPromises()
  }
  try {
    expect(wrapper.text()).toContain('推送列表')
    verifyNav('定时推送')
    await navigate('批量加好友')
    expect(router.currentRoute.value.query).toEqual({ workspace: 'friends' })
    verifyFriendUpload()
    verifyNav('批量加好友')
    await navigate('群聊总结')
    expect(wrapper.get('#weixin-workspace-groups').isVisible()).toBe(true)
    verifyNav('群聊总结')
    const previous = nextNavigation()
    router.back()
    await previous
    await flushPromises()
    verifyFriendUpload()
    verifyNav('批量加好友')

    await router.push('/t/test/weixin-marketing/runs/run-1?view=details')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/t/test/weixin-agent/push/runs/run-1?view=details')
    expect(wrapper.text()).toContain('推送运行详情')
    verifyNav('定时推送')
    await navigate('批量加好友')
    expect(router.currentRoute.value.query).toEqual({ workspace: 'friends' })
    verifyFriendUpload()

    await router.push('/t/test/weixin-agent?tab=history&batch=batch-fixture')
    await flushPromises()
    await navigate('批量加好友')
    expect(router.currentRoute.value.query).toEqual({ tab: 'history', batch: 'batch-fixture', workspace: 'friends' })
    await navigate('群聊总结')
    expect(router.currentRoute.value.query).toEqual({ tab: 'history', batch: 'batch-fixture' })

    await router.push('/t/test/weixin-agent?mode=daily')
    await flushPromises()
    expect(wrapper.find('#weixin-summary-title').exists()).toBe(true)
    verifyNav('群聊总结')
    await navigate('批量加好友')
    expect(router.currentRoute.value.query).toEqual({ workspace: 'friends' })
    verifyFriendUpload()
  } finally {
    wrapper.unmount()
  }
})
