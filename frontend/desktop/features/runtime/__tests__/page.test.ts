import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import RuntimeManagementPage from '../RuntimeManagementPage.vue'
import type { ConnectionDiagnosis, ManagementRequest, RuntimeManagementPort, ScreenState } from '../contracts'

const wrappers: VueWrapper[] = []
afterEach(() => { wrappers.forEach((wrapper) => wrapper.unmount()); wrappers.length = 0; localStorage.clear(); document.body.innerHTML = '' })
function mountPage(options: { features?: string[]; state?: string; ready?: boolean; reason?: string | null; version?: string; pairReject?: boolean; recovery?: boolean; registration?: ConnectionDiagnosis | null; automatic?: boolean; connection?: string; unpaired?: boolean; server?: string | null; screen?: ScreenState | null; revision?: number } = {}) {
  const requests: ManagementRequest[] = []
  const port: RuntimeManagementPort = {
    request: vi.fn(async (request) => {
      requests.push(request)
      const base = { request_id: request.request_id, method: request.method, code: 0, error: '' }
      if (request.method === 'describe') return { ...base, result: { api_major: 1, host_version: '0.2.14', features: options.features ?? ['events', 'first_party_plugins'], instance_id: 'host-one', revision: options.revision ?? 1 } }
      if (request.method === 'getState') return { ...base, result: { instance_id: 'host-one', revision: options.revision ?? 1, state: options.state ?? 'stopped', supervisor: 'runtime_app', connection: options.connection ?? 'offline', ...(!options.unpaired ? { device: { device_id: 'device-one', name: '测试设备' } } : {}), ...(options.state === 'reconciling' ? { blocked_reason: '历史执行事实缺少结案证明' } : {}), ...(options.screen ? { screen: options.screen } : {}) } }
      if (request.method === 'plugins.list') return { ...base, result: { instance_id: 'host-one', revision: 1, plugins: [{ installation_id: 'installed-one', plugin_id: 'fixture', display_name: '示例插件', release_id: 'opaque-release', enabled: true, ready: options.ready ?? false, ...(options.reason === null ? {} : { reason: options.reason ?? '请登录目标应用' }), ...(options.version ? { version: options.version } : {}) }] } }
      if (request.method === 'pair' && options.pairReject) return { ...base, code: 11, error: '历史执行事实缺少结案证明', result: null }
      return { ...base, result: { operation_id: 'operation-one', operation: request.method.replace('plugins.', ''), status: 'succeeded', code: 0, error: '' } }
    }),
    observe: vi.fn(() => vi.fn()),
    choosePackage: vi.fn(async () => ({ selection_ref: 'selection-one', label: '示例插件离线包.zip' })),
  }
  if ('server' in options) port.connectionInfo = vi.fn(async () => ({ server: options.server ?? null }))
  if (options.automatic) Object.defineProperty(port, 'automaticConnection', { value: true })
  if (options.recovery) {
    port.diagnoseConnection = vi.fn(async () => ({ version: 1, category: 'CONFIG_INVALID', summary: '原连接配置格式损坏', steps: ['重新配置并使用新配对码。', '完成后在网页选定新设备。'], service_verified: false, can_preserve: false, can_reconfigure: true, requires_reboot: false }))
    port.reconfigureConnection = vi.fn(async () => ({ version: 1, status: 'action_required', new_device: false, diagnosis: { version: 1, category: 'NETWORK_FAILED', summary: '无法连接企业服务', steps: ['检查网络与服务地址，恢复后检查连接。'], service_verified: false, can_preserve: false, can_reconfigure: true, requires_reboot: false } }))
  }
  if ('registration' in options) port.registrationStatus = vi.fn(async () => options.registration ?? null)
  const wrapper = mount(RuntimeManagementPage, { props: { port }, attachTo: document.body })
  wrappers.push(wrapper)
  return { wrapper, port, requests, options }
}
function button(wrapper: VueWrapper, text: string) { const found = wrapper.findAll('button').find((element) => element.text() === text); if (!found) throw new Error(`Missing button ${text}`); return found }

describe('Runtime management page', () => {
  it('automatic connection offers one pair action even when legacy state was blocked', async () => {
    const { wrapper, port } = mountPage({ state: 'blocked', recovery: true, registration: null })
    // Re-mount with the trusted new-preload capability; old-preload tests retain their legacy flow.
    wrapper.unmount()
    Object.defineProperty(port, 'automaticConnection', { value: true })
    port.reconfigureConnection = vi.fn(async () => ({ version: 1, status: 'complete', new_device: true,
      diagnosis: { version: 1, category: 'VERIFIED', summary: '新设备已连接', steps: [], service_verified: true,
        can_preserve: false, can_reconfigure: true, requires_reboot: false } }))
    const automatic = mount(RuntimeManagementPage, { props: { port }, attachTo: document.body }); wrappers.push(automatic)
    await flushPromises()
    expect(automatic.text()).not.toContain('完成连接配置')
    expect(automatic.text()).not.toContain('登记重启恢复')
    await button(automatic, '重新配对').trigger('click')
    await automatic.get('#runtime-server').setValue('https://service.example')
    await automatic.get('#runtime-device-name').setValue('新设备')
    await automatic.get('#runtime-pairing-code').setValue('new-pair-code')
    await automatic.get('.runtime-pair-form').trigger('submit'); await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledOnce()
    expect(port.reconfigureConnection).toHaveBeenCalledWith({ mode: 'register_new', confirmed: true,
      server: 'https://service.example', device_name: '新设备', pairing_code: 'new-pair-code' })
    expect(automatic.find('#runtime-pairing-code').exists()).toBe(false)
    await button(automatic, '重新配对').trigger('click')
    expect(automatic.get('#runtime-pairing-code').element).toHaveProperty('value', '')
    expect(automatic.text()).toContain('新设备已连接')
  })
  it('reuses an upgraded paired device without showing pairing or reconnect controls while healthy', async () => {
    const { wrapper, requests } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null })
    await flushPromises()
    expect(wrapper.text()).toContain('已连接企业服务')
    expect(wrapper.find('#runtime-pairing-code').exists()).toBe(false)
    expect(wrapper.findAll('button').some(b => ['重试连接', '重新配对', '重新连接管理服务'].includes(b.text()))).toBe(false)
    expect(requests.some(r => r.method === 'pair' || r.method === 'stop')).toBe(false)
  })
  it('lets a healthy connection open and cancel server settings without changing its identity', async () => {
    const { wrapper, port, requests } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, recovery: true })
    await flushPromises()
    const settings = button(wrapper, '更换服务器 / 重新配对')
    expect(settings.element.closest('details')).not.toBeNull()
    expect(wrapper.find('#runtime-server').exists()).toBe(false)
    await settings.trigger('click'); await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('#runtime-server').element)
    expect(wrapper.get('#runtime-device-name').element).toHaveProperty('value', '测试设备')
    await wrapper.get('#runtime-pairing-code').setValue('fixture-cancel-code')
    await button(wrapper, '取消').trigger('click'); await flushPromises()
    expect(wrapper.find('#runtime-server').exists()).toBe(false)
    expect(port.reconfigureConnection).not.toHaveBeenCalled()
    expect(requests.some(r => r.method === 'stop' || r.method === 'pair')).toBe(false)
    await button(wrapper, '更换服务器 / 重新配对').trigger('click'); await flushPromises()
    expect(wrapper.get('#runtime-pairing-code').element).toHaveProperty('value', '')
  })
  it('switches servers only on explicit submit, using the target server pairing code once', async () => {
    const { wrapper, port } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, recovery: true })
    await flushPromises()
    port.reconfigureConnection = vi.fn(async () => ({ version: 1, status: 'complete', new_device: true, diagnosis: { version: 1, category: 'VERIFIED', summary: '新服务器已连接', steps: [], service_verified: true, can_preserve: false, can_reconfigure: true, requires_reboot: false } }))
    await button(wrapper, '更换服务器 / 重新配对').trigger('click'); await flushPromises()
    await wrapper.get('#runtime-server').setValue('https://test-server.example')
    await wrapper.get('#runtime-pairing-code').setValue('fixture-target-code')
    expect(port.reconfigureConnection).not.toHaveBeenCalled()
    await wrapper.get('.runtime-pair-form').trigger('submit'); await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledExactlyOnceWith({ mode: 'register_new', confirmed: true, server: 'https://test-server.example', device_name: '测试设备', pairing_code: 'fixture-target-code' })
    expect(wrapper.find('#runtime-pairing-code').exists()).toBe(false)
    expect(wrapper.text()).toContain('新服务器已连接')
    expect(localStorage.length).toBe(0)
  })
  it('identifies the configured server in details instead of displaying an unsubmitted address draft', async () => {
    const { wrapper } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, server: 'https://current.example:8443' })
    await flushPromises()
    expect(wrapper.get('.runtime-server-fact').text()).toContain('https://current.example:8443')
    await button(wrapper, '更换服务器 / 重新配对').trigger('click'); await flushPromises()
    await wrapper.get('#runtime-server').setValue('https://draft.example')
    expect(wrapper.get('.runtime-server-fact').text()).toContain('https://current.example:8443')
    expect(wrapper.get('.runtime-server-fact').text()).not.toContain('draft.example')
  })
  it('shows a single first-connection form for an unpaired device', async () => {
    const { wrapper } = mountPage({ automatic: true, connection: 'unpaired', unpaired: true, registration: null })
    await flushPromises()
    expect(wrapper.findAll('.runtime-pair-form')).toHaveLength(1)
    expect(wrapper.find('#runtime-server').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('管理连接')
    expect(wrapper.text()).not.toContain('登记重启恢复')
  })
  it('shows an uncertain first-pairing failure and recovery action instead of silently clearing the code', async () => {
    const { wrapper, port } = mountPage({ automatic: true, connection: 'unpaired', unpaired: true, registration: null, recovery: true })
    await flushPromises()
    port.reconfigureConnection = vi.fn(async () => { throw Error('fixture-unconfirmed') })
    await wrapper.get('#runtime-server').setValue('https://service.example')
    await wrapper.get('#runtime-device-name').setValue('首次设备')
    await wrapper.get('#runtime-pairing-code').setValue('fixture-once')
    await wrapper.get('.runtime-pair-form').trigger('submit'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('恢复请求的结果尚未确认')
    expect(button(wrapper, '重试连接').exists()).toBe(true)
    expect(port.reconfigureConnection).toHaveBeenCalledOnce()
    expect(wrapper.get('#runtime-pairing-code').element).toHaveProperty('value', '')
  })
  it('keeps content, focus and input stable during a background status refresh', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, port } = mountPage({ automatic: true, connection: 'unpaired', unpaired: true, registration: null })
      await flushPromises()
      const input = wrapper.get('#runtime-device-name')
      await input.setValue('我的电脑'); (input.element as HTMLInputElement).focus()
      const oldRequest = port.request
      let finish!: () => void
      const gate = new Promise<void>(resolve => { finish = resolve })
      port.request = vi.fn(async request => { await gate; return oldRequest(request) })
      vi.mocked(port.observe).mock.calls[0]![0]({ event: 'state_changed', instance_id: 'host-one', revision: 1 })
      await vi.advanceTimersByTimeAsync(101); await flushPromises()
      expect(wrapper.text()).not.toContain('正在读取设备状态')
      expect(wrapper.get('#runtime-device-name').element).toBe(input.element)
      expect(document.activeElement).toBe(input.element)
      expect(input.element).toHaveProperty('value', '我的电脑')
      expect(wrapper.get('#runtime-pairing-code').attributes()).not.toHaveProperty('disabled')
      finish(); await flushPromises()
    } finally { vi.useRealTimers() }
  })
  it('uses explicit register_new only when the staged registration capability is present', async () => {
    const { wrapper, port } = mountPage({ state: 'blocked', recovery: true, registration: null }); await flushPromises()
    await button(wrapper, '检查连接并给出处理方式').trigger('click'); await flushPromises()
    await button(wrapper, '重新配置连接').trigger('click')
    await wrapper.find('#recovery-server').setValue('https://service.example')
    await wrapper.find('#recovery-name').setValue('新设备')
    await wrapper.find('#recovery-code').setValue('fixture-new-code')
    await wrapper.find('.runtime-recovery-form input[type="checkbox"]').setValue(true)
    await wrapper.find('.runtime-recovery-form').trigger('submit'); await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledWith({ mode: 'register_new', confirmed: true, server: 'https://service.example', device_name: '新设备', pairing_code: 'fixture-new-code' })
  })
  it('shows persisted pending registration and continues without asking for another code, including network errors', async () => {
    const pending: ConnectionDiagnosis = { version: 1, category: 'REGISTRATION_PENDING', summary: '新设备凭据已保存', steps: ['正常重启Windows后继续。'], service_verified: false, can_preserve: false, can_reconfigure: false, requires_reboot: true }
    const { wrapper, port } = mountPage({ state: 'blocked', recovery: true, registration: pending }); await flushPromises()
    expect(wrapper.text()).toContain('新设备凭据已保存')
    expect(wrapper.text()).not.toContain('已收到服务器心跳响应')
    expect(button(wrapper, '完成连接配置').attributes()).not.toHaveProperty('disabled')
    port.diagnoseConnection = vi.fn(async () => ({ ...pending, category: 'NETWORK_FAILED', summary: '网络暂不可用' }))
    await button(wrapper, '检查连接并给出处理方式').trigger('click'); await flushPromises()
    expect(button(wrapper, '完成连接配置').exists()).toBe(true)
    expect(button(wrapper, '登记重启恢复').exists()).toBe(true)
    await button(wrapper, '完成连接配置').trigger('click'); await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledWith({ mode: 'continue_registration', confirmed: true })
    expect(wrapper.find('#recovery-code').exists()).toBe(false)
  })
  it('offers explicit recovery independently of blocked normal pairing and shows concrete instructions', async () => {
    const { wrapper, port } = mountPage({ state: 'blocked', recovery: true }); await flushPromises()
    expect(port.diagnoseConnection).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('先点击上方')
    await button(wrapper, '检查连接并给出处理方式').trigger('click'); await flushPromises()
    expect(port.diagnoseConnection).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('原连接配置格式损坏')
    expect(wrapper.text()).toContain('完成后在网页选定新设备')
    expect(wrapper.find('#runtime-pairing-code').exists()).toBe(false)
    expect(button(wrapper, '重新配置连接').attributes()).not.toHaveProperty('disabled')
    expect(wrapper.text()).not.toContain('已收到服务器心跳响应')
  })
  it('requires confirmation, clears recovery code immediately, and does not replay a failed request', async () => {
    const { wrapper, port } = mountPage({ state: 'blocked', recovery: true }); await flushPromises()
    await button(wrapper, '检查连接并给出处理方式').trigger('click'); await flushPromises()
    let finish!: (value: unknown) => void
    port.reconfigureConnection = vi.fn(() => new Promise(resolve => { finish = resolve }))
    await button(wrapper, '重新配置连接').trigger('click')
    await wrapper.get('#recovery-server').setValue('https://service.example')
    await wrapper.get('#recovery-name').setValue('原设备名称')
    await wrapper.get('#recovery-code').setValue('recovery-otp-test')
    expect(button(wrapper, '确认处理').attributes()).toHaveProperty('disabled')
    await wrapper.get('.runtime-confirm input').setValue(true)
    await wrapper.get('.runtime-recovery-form').trigger('submit')
    await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledWith({ mode: 'new_device', confirmed: true, server: 'https://service.example', device_name: '原设备名称', pairing_code: 'recovery-otp-test' })
    expect(wrapper.find('#recovery-code').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('recovery-otp-test'); expect(localStorage.length).toBe(0)
    finish({ version: 1, status: 'action_required', new_device: true, diagnosis: { version: 1, category: 'PAIRING_CODE_INVALID', summary: '配对码已过期', steps: ['生成新配对码再提交。'], service_verified: false, can_preserve: false, can_reconfigure: true, requires_reboot: false } })
    await flushPromises(); expect(wrapper.text()).toContain('生成新配对码再提交'); expect(port.reconfigureConnection).toHaveBeenCalledTimes(1)
  })
  it('keeps fault steps visible and keyboard reachable while an explicit diagnosis is pending', async () => {
    const { wrapper, port } = mountPage({ state: 'blocked', features: ['events'], recovery: true }); await flushPromises()
    let finish!: (value: unknown) => void
    port.diagnoseConnection = vi.fn(() => new Promise(resolve => { finish = resolve }))
    expect(port.diagnoseConnection).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('状态正在刷新')
    expect(wrapper.text()).not.toContain('正在读取插件列表')
    const panel = wrapper.get('[aria-labelledby="recovery-title"]')
    const device = wrapper.get('[aria-labelledby="connection-title"]')
    expect(panel.element.compareDocumentPosition(device.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(wrapper.text()).toContain('原设备身份和历史记录会保留')
    await button(wrapper, '检查连接并给出处理方式').trigger('click'); await flushPromises()
    const links = wrapper.findAll('button').filter(element => element.text() === '查看连接处理步骤')
    expect(links.length).toBeGreaterThan(0)
    links.forEach(element => expect(element.attributes()).not.toHaveProperty('disabled'))
    await links[0]!.trigger('click'); await flushPromises()
    expect(document.activeElement).toBe(panel.element)
    expect(wrapper.text()).toContain('正在检查本机配置')
    expect(port.diagnoseConnection).toHaveBeenCalledTimes(1)
    finish({ version: 1, category: 'CONFIG_MISSING', summary: '原配置缺失', steps: ['重新配置并使用新配对码。'], service_verified: false, can_preserve: false, can_reconfigure: true, requires_reboot: false })
    await flushPromises()
    expect(button(wrapper, '重新配置连接').attributes()).not.toHaveProperty('disabled')
  })
  it('distinguishes enabled from ready and never derives version from release identifier', async () => {
    const { wrapper } = mountPage(); await flushPromises()
    expect(wrapper.text()).toContain('已启用')
    expect(wrapper.text()).toContain('请登录目标应用')
    expect(wrapper.text()).toContain('版本未知')
    expect(wrapper.text()).not.toContain('opaque-release')
    expect(wrapper.findAll('input').every((input) => wrapper.find(`label[for="${input.attributes('id')}"]`).exists())).toBe(true)
  })
  it('shows the pending first check without labelling it a failed check', async () => {
    const { wrapper } = mountPage({ reason: '等待首次使用时检查插件' }); await flushPromises()
    const plugin = wrapper.get('.runtime-plugin-list li')
    expect(plugin.text()).toContain('等待首次使用时检查插件')
    expect(plugin.text()).not.toContain('最近检查：未就绪')
  })
  it('shows the successful check and keeps a fallback when an older host sends no failure reason', async () => {
    const ready = mountPage({ ready: true, reason: null }); await flushPromises()
    expect(ready.wrapper.get('.runtime-plugin-state').text()).toContain('最近检查：已就绪')
    const withoutReason = mountPage({ reason: null }); await flushPromises()
    expect(withoutReason.wrapper.get('.runtime-plugin-state').text()).toContain('最近检查：未就绪')
  })
  it('requires explicit confirmation before uninstall and preserves opaque installation identity', async () => {
    const { wrapper, requests } = mountPage(); await flushPromises()
    await button(wrapper, '卸载').trigger('click')
    expect(requests.some((request) => request.method === 'plugins.uninstall')).toBe(false)
    await button(wrapper, '确认卸载').trigger('click'); await flushPromises()
    expect(requests.find((request) => request.method === 'plugins.uninstall')?.params).toMatchObject({ installation_id: 'installed-one', request_key: expect.any(String) })
  })
  it('clears submitted pairing code, displays precise rejection and does not persist it', async () => {
    const { wrapper, requests } = mountPage({ pairReject: true }); await flushPromises()
    await wrapper.get('#runtime-server').setValue('https://service.example')
    await wrapper.get('#runtime-device-name').setValue('设备名称')
    await wrapper.get('#runtime-pairing-code').setValue('one-time-sensitive')
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(requests.find((request) => request.method === 'pair')?.params.pairing_code).toBe('one-time-sensitive')
    expect((wrapper.get('#runtime-pairing-code').element as HTMLInputElement).value).toBe('')
    expect(wrapper.get('[role="alert"]').text()).toContain('代码 11')
    expect(localStorage.length).toBe(0)
    expect(wrapper.text()).not.toContain('one-time-sensitive')
  })
  it('shows draining as a wait condition and prevents starting or pairing', async () => {
    const { wrapper } = mountPage({ state: 'draining' }); await flushPromises()
    expect(wrapper.text()).toContain('等待已接受的任务收尾')
    expect(button(wrapper, '启动执行').attributes()).toHaveProperty('disabled')
    expect(button(wrapper, '停止执行').attributes()).toHaveProperty('disabled')
    expect(wrapper.get('#runtime-pairing-code').attributes()).toHaveProperty('disabled')
  })
  it('offers the existing stop check while reconciling without allowing start or identity replacement', async () => {
    const { wrapper, requests } = mountPage({ state: 'reconciling' }); await flushPromises()
    expect(button(wrapper, '启动执行').attributes()).toHaveProperty('disabled')
    expect(wrapper.get('#runtime-pairing-code').attributes()).toHaveProperty('disabled')
    expect(button(wrapper, '停止执行').attributes()).not.toHaveProperty('disabled')
    await button(wrapper, '停止执行').trigger('click'); await flushPromises()
    expect(requests.some(request => request.method === 'stop')).toBe(true)
    expect(requests.some(request => request.method === 'start' || request.method === 'pair')).toBe(false)
    expect(button(wrapper, '重新连接管理服务').exists()).toBe(true)
  })
  it('removes installation controls when the producer has not negotiated the capability', async () => {
    const { wrapper } = mountPage({ features: ['events'] }); await flushPromises()
    expect(wrapper.text()).toContain('尚未提供第一方插件管理能力')
    expect(wrapper.findAll('button').some((element) => element.text() === '安装 / 升级离线包')).toBe(false)
    expect(wrapper.findAll('button').some((element) => element.text() === '卸载')).toBe(false)
  })
  it('page unmount only unsubscribes observation and never requests Host stop', async () => {
    const { wrapper, requests, port } = mountPage({ state: 'running' }); await flushPromises(); wrapper.unmount()
    expect(vi.mocked(port.observe)).toHaveBeenCalledOnce()
    expect(requests.some((request) => request.method === 'stop')).toBe(false)
  })
})

// ---- 契约 2.25：本机画面横幅 ----

const screenState = (state: ScreenState['state'], extra: Partial<ScreenState> = {}): ScreenState =>
  ({ session_id: 'sess-1', state, degraded: false, started_at: state === 'connecting' ? null : Date.parse('2026-11-28T10:00:00+08:00'), seconds_since_renewal: state === 'renewing' ? 12 : null, ...extra })

describe('Runtime screen banner', () => {
  it('offers reject while connecting and states that nothing is captured yet', async () => {
    const { wrapper, requests } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('connecting') })
    await flushPromises()
    expect(wrapper.text()).toContain('收到远程查看请求')
    expect(wrapper.text()).toContain('尚未采集画面')
    expect(wrapper.find('.inline-notice.error').exists()).toBe(true)
    await button(wrapper, '拒绝').trigger('click'); await flushPromises()
    const sent = requests.find(request => request.method === 'screen.stop')
    expect(sent?.params.session_id).toBe('sess-1')
    expect(sent?.params.request_key).toBeTruthy()
    expect(requests.some(request => request.method !== 'screen.stop' && request.params.session_id === 'sess-1')).toBe(false)
  })

  it('shows the viewing banner in red with start time, duration and a stop button while streaming', async () => {
    const { wrapper, requests } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('streaming') })
    await flushPromises()
    expect(wrapper.text()).toContain('正在远程查看本机画面')
    expect(wrapper.text()).toContain('已观看')
    expect(wrapper.get('.inline-notice.error').text()).toContain('停止查看')
    await button(wrapper, '停止查看').trigger('click'); await flushPromises()
    expect(requests.some(request => request.method === 'screen.stop')).toBe(true)
    expect(wrapper.text()).not.toContain('拒绝')
  })

  it('adds the locked screen note without changing the stop action', async () => {
    const { wrapper } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('locked') })
    await flushPromises()
    expect(wrapper.text()).toContain('正在远程查看本机画面')
    expect(wrapper.text()).toContain('本机已锁屏，解锁后自动恢复')
    expect(button(wrapper, '停止查看').exists()).toBe(true)
  })

  it('turns the banner yellow while waiting for server confirmation and explains the auto stop', async () => {
    const { wrapper, requests } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('renewing') })
    await flushPromises()
    const banner = wrapper.get('.inline-notice.warning')
    expect(banner.text()).toContain('已 12 秒没有收到服务器确认')
    expect(banner.text()).toContain('超过 30 秒会自动停止')
    expect(banner.text()).toContain('不会影响这台电脑上的任务')
    await button(wrapper, '停止查看').trigger('click'); await flushPromises()
    expect(requests.some(request => request.method === 'screen.stop')).toBe(true)
  })

  it('marks the degraded quality title and keeps the task unaffected note', async () => {
    const { wrapper } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('streaming', { degraded: true }) })
    await flushPromises()
    expect(wrapper.text()).toContain('正在远程查看本机画面（已降低画质）')
    expect(wrapper.text()).toContain('任务不受影响')
  })

  it('removes the banner once the screen session ends', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, port, options } = mountPage({ automatic: true, connection: 'online', state: 'running', registration: null, screen: screenState('streaming') })
      await flushPromises()
      expect(wrapper.text()).toContain('正在远程查看本机画面')
      options.screen = null
      options.revision = 2
      vi.mocked(port.observe).mock.calls[0]![0]({ event: 'state_changed', instance_id: 'host-one', revision: 2 })
      await vi.advanceTimersByTimeAsync(101); await flushPromises()
      expect(wrapper.text()).not.toContain('正在远程查看本机画面')
      expect(wrapper.text()).not.toContain('停止查看')
    } finally { vi.useRealTimers() }
  })
})
