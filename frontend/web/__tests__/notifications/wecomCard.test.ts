import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
const status = vi.hoisted(() => vi.fn())
const preferences = vi.hoisted(() => vi.fn())
const suggest = vi.hoisted(() => vi.fn())
const bindUrl = vi.hoisted(() => vi.fn())
const bindConfirm = vi.hoisted(() => vi.fn())
const setPreference = vi.hoisted(() => vi.fn())
const unbind = vi.hoisted(() => vi.fn())
// 企微卡片只用 notificationsAPI（Phase 4 封装），mock 掉出站即可
vi.mock('@/api/notifications', () => ({
  notificationsAPI: {
    wecomBindStatus: status,
    preferences,
    wecomBindSuggest: suggest,
    wecomBindUrl: bindUrl,
    wecomBindConfirm: bindConfirm,
    wecomSetPreference: setPreference,
    wecomBindUnbind: unbind,
  },
}))
import WecomTaskNotifyCard from '@/notifications/WecomTaskNotifyCard.vue'

const availableUnbound = { app_available: true, bound: false, name: null, target_state: null }
const availableBound = { app_available: true, bound: true, name: '张三', target_state: 'active' }

function makeCard() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })
  return mount(WecomTaskNotifyCard, { global: { plugins: [router], stubs: { teleport: true } } })
}

beforeEach(() => {
  status.mockReset(); preferences.mockReset(); suggest.mockReset(); bindUrl.mockReset()
  bindConfirm.mockReset(); setPreference.mockReset(); unbind.mockReset()
  preferences.mockResolvedValue({ preferences: [] })
  localStorage.clear(); sessionStorage.clear()
})

afterEach(() => vi.useRealTimers())

describe('wecom task notify card', () => {
  it('hides actions when the wecom app is unavailable', async () => {
    status.mockResolvedValue({ ...availableBound, app_available: false })
    const wrapper = makeCard()
    await flushPromises()
    expect(wrapper.text()).toContain('当前租户未配置企业微信通知渠道')
    expect(wrapper.text()).not.toContain('开启企微通知')
    expect(status).toHaveBeenCalled()
  })

  it('only binds by phone and enables after the user turns on the switch', async () => {
    status.mockResolvedValueOnce(availableUnbound).mockResolvedValueOnce(availableBound)
    suggest.mockResolvedValue({ matched: true, userid: 'zhangsan', name: '张三' })
    bindConfirm.mockResolvedValue({ success: true, userid: 'zhangsan', name: '张三', target_registered: true })
    const wrapper = makeCard()
    await flushPromises()
    expect(wrapper.findAll('button').some(button => button.text() === '绑定企微')).toBe(false)
    expect(suggest).not.toHaveBeenCalled()
    expect(bindConfirm).not.toHaveBeenCalled()
    expect(bindUrl).not.toHaveBeenCalled()
    expect(setPreference).not.toHaveBeenCalled()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(bindConfirm).toHaveBeenCalledWith('zhangsan')
    expect(setPreference).toHaveBeenCalledWith(true)
    expect(setPreference.mock.invocationCallOrder[0]).toBeGreaterThan(bindConfirm.mock.invocationCallOrder[0])
    expect(wrapper.get('[role="switch"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.text()).toContain('企微任务通知已开启')
  })

  it('maps bind error codes to safe copy', async () => {
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: true, userid: 'zhangsan', name: '张三' })
    bindConfirm.mockRejectedValue(Object.assign(new Error('NOTIFICATION_BIND_TAKEN'), { code: 'NOTIFICATION_BIND_TAKEN' }))
    const wrapper = makeCard()
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('该企微账号已被其他账号绑定')
    expect(setPreference).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('NOTIFICATION_BIND_TAKEN')
  })

  it('warns instead of optimistic success when target registration fails', async () => {
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: true, userid: 'zhangsan', name: '张三' })
    bindConfirm.mockResolvedValue({ success: true, userid: 'zhangsan', name: '张三', target_registered: false })
    const wrapper = makeCard()
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('绑定成功，但通知目标登记失败')
    expect(setPreference).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('企微任务通知已开启')
  })

  it('opens the wecom authorize page in a new window on PC instead of rendering a QR code', async () => {
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: false })
    bindUrl.mockResolvedValue({ success: true, state: 's', oauth_url: 'https://open.weixin.qq.com/connect/oauth2/authorize',
      qr_url: 'https://open.work.weixin.qq.com/wwopen/sso/qrConnect' })
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = makeCard()
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('在企微中扫码确认后本页将自动完成绑定')
    expect(wrapper.text()).not.toContain('企微绑定二维码')
    await wrapper.findAll('button').find(b => b.text() === '打开企微授权页')!.trigger('click')
    expect(open).toHaveBeenCalledWith('https://open.work.weixin.qq.com/wwopen/sso/qrConnect', '_blank', 'noopener')
    open.mockRestore()
  })

  it('opens OAuth after an explicit enable and clears the pending enable when cancelled', async () => {
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: false })
    bindUrl.mockResolvedValue({ success: true, state: 's', oauth_url: 'https://oauth', qr_url: 'https://qr' })
    const wrapper = makeCard()
    await flushPromises()
    expect(bindUrl).not.toHaveBeenCalled()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(JSON.parse(localStorage.getItem('wecom-bind-context:s')!).enable_after_bind).toBe(true)
    expect(setPreference).not.toHaveBeenCalled()
    await wrapper.findAll('button').find(b => b.text() === '关闭')!.trigger('click')
    expect(JSON.parse(localStorage.getItem('wecom-bind-context:s')!).enable_after_bind).toBe(false)
    expect(setPreference).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('stores bind context per state so concurrent tabs do not overwrite each other', async () => {
    // 复审 2：两个标签页各拿不同 state，上下文按 state 分键互不覆盖
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: false })
    const bindInfo = (state: string) => ({ success: true, state, oauth_url: 'https://oauth', qr_url: 'https://qr' })
    bindUrl.mockResolvedValueOnce(bindInfo('s1'))
    bindUrl.mockResolvedValueOnce(bindInfo('s2'))
    const first = makeCard()
    await flushPromises()
    await first.get('[role="switch"]').trigger('click')
    await flushPromises()
    const second = makeCard()
    await flushPromises()
    await second.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(JSON.parse(localStorage.getItem('wecom-bind-context:s1')!).token_key).toBe('saas_token')
    expect(JSON.parse(localStorage.getItem('wecom-bind-context:s2')!).token_key).toBe('saas_token')
    expect(localStorage.getItem('wecom-bind-context')).toBeNull()
  })

  it('stores the initiating tenant from the tenant-scoped route', async () => {
    // 复审 3：租户设置页发起时存租户段，回调页据此带 X-Tenant-Id
    status.mockResolvedValue(availableUnbound)
    suggest.mockResolvedValue({ matched: false })
    bindUrl.mockResolvedValue({ success: true, state: 's', oauth_url: 'https://oauth', qr_url: 'https://qr' })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/t/:tenant_id/notifications', component: { template: '<div />' }, children: [{ path: '', component: { template: '<div />' } }] },
      { path: '/:pathMatch(.*)*', component: { template: '<div />' } },
    ] })
    await router.push('/t/tenant-9/notifications'); await router.isReady()
    const wrapper = mount(WecomTaskNotifyCard, { global: { plugins: [router], stubs: { teleport: true } } })
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    const context = JSON.parse(localStorage.getItem('wecom-bind-context:s')!)
    expect(context.tenant).toBe('tenant-9')
    expect(context.return_path).toBe('/t/tenant-9/notifications')
  })

  it('enables and disables the wecom preference via the switch when bound (方案 A)', async () => {
    status.mockResolvedValue(availableBound)
    setPreference.mockResolvedValue({ category: 'task', channel: 'wecom_app', provider: 'wecom_app', enabled: true, enabled_since: null })
    const wrapper = makeCard()
    await flushPromises()
    const sw = () => wrapper.find('[role="switch"]')
    expect(sw().attributes('aria-checked')).toBe('false')
    await sw().trigger('click')
    await flushPromises()
    expect(setPreference).toHaveBeenCalledWith(true)
    expect(sw().attributes('aria-checked')).toBe('true')
    expect(wrapper.text()).toContain('已绑定 张三')
    setPreference.mockResolvedValue({ category: 'task', channel: 'wecom_app', provider: 'wecom_app', enabled: false, enabled_since: null })
    await sw().trigger('click')
    await flushPromises()
    expect(setPreference).toHaveBeenLastCalledWith(false)
  })

  it('prompts rebind when the bound target is no longer active', async () => {
    status.mockResolvedValue({ ...availableBound, target_state: 'invalid' })
    const wrapper = makeCard()
    await flushPromises()
    expect(wrapper.text()).toContain('请解绑后重新绑定')
    expect(wrapper.find('[role="switch"]').attributes('disabled')).toBeDefined()
  })

  it('unbinds and refreshes status', async () => {
    status.mockResolvedValueOnce(availableBound)
    status.mockResolvedValueOnce(availableUnbound)
    unbind.mockResolvedValue({ success: true })
    suggest.mockResolvedValue({ matched: true, userid: 'zhangsan' })
    const wrapper = makeCard()
    await flushPromises()
    await wrapper.findAll('button').find(b => b.text() === '解绑')!.trigger('click')
    await flushPromises()
    expect(unbind).toHaveBeenCalled()
    expect(wrapper.text()).toContain('已解绑企微账号')
    expect(wrapper.findAll('button').map(button => button.text())).not.toContain('解绑')
    expect(wrapper.findAll('button').map(button => button.text())).not.toContain('绑定企微')
    expect(wrapper.get('[role="switch"]').attributes('disabled')).toBeUndefined()
    expect(suggest).not.toHaveBeenCalled()
    expect(bindConfirm).not.toHaveBeenCalled()
    expect(bindUrl).not.toHaveBeenCalled()
    wrapper.unmount()
    status.mockResolvedValue(availableUnbound)
    const reopened = makeCard()
    await flushPromises()
    expect(reopened.get('[role="switch"]').attributes('aria-checked')).toBe('false')
    expect(suggest).not.toHaveBeenCalled()
    expect(bindConfirm).not.toHaveBeenCalled()
    reopened.unmount()
  })
})
