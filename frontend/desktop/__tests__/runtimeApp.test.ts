import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import RuntimeApp from '../RuntimeApp.vue'
import type { PluginSummary, RuntimeManagementPort, ScreenState } from '../features/runtime/contracts'
import type { RuntimeLogsPort } from '../features/runtime/logContracts'
import type { RuntimeReleasePort, RuntimeReleaseView } from '../features/runtime/releaseContracts'

const wrappers: VueWrapper[] = []
const originalBridge = Object.getOwnPropertyDescriptor(window, 'agentDesktop')

afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount())
  if (originalBridge) Object.defineProperty(window, 'agentDesktop', originalBridge)
  else Reflect.deleteProperty(window, 'agentDesktop')
})

function host(paired: boolean, plugins: PluginSummary[] = [{
  installation_id: 'installed-one', plugin_id: 'test-plugin', release_id: 'test-release',
  display_name: '已安装示例插件', version: '1.0.0', enabled: true, ready: true,
}]) {
  const server = paired ? 'https://original.example' : null
  const port = {
    automaticConnection: true,
    observe: vi.fn(() => vi.fn()),
    choosePackage: vi.fn(async () => ({ selection_ref: 'offline-package', label: '示例插件.zip' })),
    connectionInfo: vi.fn(async () => ({ server })),
    diagnoseConnection: vi.fn(async () => ({
      version: 1, category: 'VERIFIED', summary: '原连接正常', steps: [], service_verified: true,
      can_preserve: true, can_reconfigure: true, requires_reboot: false,
    } as const)),
    registrationStatus: vi.fn(async () => null),
    reconfigureConnection: vi.fn(async () => ({
      version: 1, status: 'action_required', new_device: false,
      diagnosis: { version: 1, category: 'NETWORK_FAILED', summary: '目标服务器未连接', steps: [],
        service_verified: false, can_preserve: false, can_reconfigure: true, requires_reboot: false },
    } as const)),
    request: vi.fn<RuntimeManagementPort['request']>(async request => {
      const base = { request_id: request.request_id, method: request.method, code: 0, error: '' }
      const instance = { instance_id: 'same-runtime', revision: 1 }
      if (request.method === 'describe') return { ...base, result: { ...instance, api_major: 1, host_version: '0.2.28', features: ['events', 'first_party_plugins'] } }
      if (request.method === 'getState') return { ...base, result: {
        ...instance, state: paired ? 'running' : 'stopped', connection: paired ? 'online' : 'unpaired', supervisor: 'runtime_app',
        ...(paired ? { device: { device_id: 'preserved-device', name: '原设备' } } : {}),
      } }
      if (request.method === 'plugins.list') return { ...base, result: {
        ...instance, plugins,
      } }
      return { ...base, result: { operation_id: 'operation-one', operation: 'disable', status: 'succeeded', code: 0, error: '' } }
    }),
  }
  return port
}

function render(runtimeHost?: RuntimeManagementPort, logs?: RuntimeLogsPort, runtimeReleases?: RuntimeReleasePort) {
  const getState = vi.fn(async () => ({ status: 'disabled', currentVersion: '2.0.0' }))
  Object.defineProperty(window, 'agentDesktop', {
    configurable: true, value: { runtime: { productKind: 'runtime', productProfile: 'acceptance' }, runtimeHost, logs, runtimeReleases, updates: { getState } },
  })
  const wrapper = mount(RuntimeApp, { attachTo: document.body })
  wrappers.push(wrapper)
  return { wrapper, getState }
}

async function navigate(wrapper: VueWrapper, page: string) {
  await wrapper.findAll('nav button').find(button => button.text() === page)!.trigger('click')
  await flushPromises()
  expect(wrapper.get('nav [aria-current="page"]').text()).toBe(page)
}
async function press(wrapper: VueWrapper, label: string) {
  await wrapper.findAll('button').find(button => button.text() === label && button.isVisible())!.trigger('click')
  await flushPromises()
}

describe('Runtime application tabs', () => {
  it('keeps the same session actionable on every tab and reports the Host-confirmed end', async () => {
    const port = host(true)
    let screen: ScreenState | undefined = { session_id: 'viewer-1', state: 'connecting',
      degraded: false, started_at: null, seconds_since_renewal: null }
    const normalRequest = port.request.getMockImplementation()!
    port.request.mockImplementation(async message => {
      const reply = await normalRequest(message) as { result: object }
      if (message.method === 'getState') return { ...reply, result: { ...reply.result, ...(screen ? { screen } : {}) } }
      if (message.method === 'screen.stop') {
        screen = undefined
        return { ...reply, result: { operation_id: 'stopped-view', operation: 'screen.stop', status: 'succeeded', code: 0, error: '' } }
      }
      return reply
    })
    const { wrapper } = render(port)
    await flushPromises()
    for (const tab of ['连接', '插件', '设置', '日志']) {
      await navigate(wrapper, tab)
      const notice = wrapper.get(tab === '连接' ? '#runtime-screen-in-page' : '#runtime-screen-notice')
      expect(notice.get('button').text()).toBe('拒绝')
      expect(notice.get('button').isVisible()).toBe(true)
    }
    const notice = wrapper.get('#runtime-screen-notice')
    await notice.get('button').trigger('click')
    await flushPromises()
    expect(port.request).toHaveBeenCalledWith(expect.objectContaining({
      method: 'screen.stop', params: expect.objectContaining({ session_id: 'viewer-1' }),
    }))
    expect(notice.text()).toContain('远程查看已结束。')
    expect(notice.findAll('button').map(button => button.text())).toEqual(['知道了'])
    await notice.get('button').trigger('click')
    await navigate(wrapper, '连接')
    expect(wrapper.get('[aria-labelledby="runtime-screen-title"]').text()).toContain('当前没有远程查看会话。在企业网页的「连接中心 → 连接电脑」找到这台电脑，点击「实时画面」。')
    expect(port.observe).toHaveBeenCalledOnce()
  })

  it('retains one Host subscription and exposes the existing plugin controls only when the plugin page is shown', async () => {
    const port = host(true)
    const { wrapper, getState } = render(port)
    await flushPromises()
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('连接')
    expect(wrapper.get('.runtime-connection').isVisible()).toBe(true)
    expect(wrapper.get('#runtime-installed-panel').isVisible()).toBe(false)
    expect(wrapper.get('aside footer').text()).toContain('v2.0.0AID Remote Runtime')
    await navigate(wrapper, '插件')
    expect(wrapper.get('.runtime-connection').isVisible()).toBe(false)
    expect(wrapper.get('#runtime-installed-panel').isVisible()).toBe(true)
    await press(wrapper, '管理')
    const disable = wrapper.findAll('button').find(button => button.text() === '停用')!
    await disable.trigger('click')
    await flushPromises()
    expect(port.request).toHaveBeenCalledWith(expect.objectContaining({
      method: 'plugins.disable', params: expect.objectContaining({ installation_id: 'installed-one' }),
    }))
    await navigate(wrapper, '设置')
    expect(wrapper.get('[aria-labelledby="runtime-version-title"]').text()).toContain('2.0.0')
    expect(wrapper.get('[aria-labelledby="runtime-version-title"]').text()).toContain('更新通道验收通道')
    expect(wrapper.get('[aria-labelledby="runtime-version-title"]').text()).toContain('平台Windows x64')
    await navigate(wrapper, '日志')
    await navigate(wrapper, '连接')
    expect(wrapper.get('.runtime-connection').text()).toContain('原设备')
    expect(port.observe).toHaveBeenCalledOnce()
    expect(getState).toHaveBeenCalledOnce()
  })

  it('confirms the exact catalog release, keeps offline import available and opens a Runtime update only explicitly', async () => {
    const port = host(true)
    const initial: RuntimeReleaseView = {
      channel: 'acceptance', currentVersion: '2.0.0', preferences: { runtime: false, plugins: false },
      available: false, busy: false, catalog: [],
    }
    let listener: (state: RuntimeReleaseView) => void = () => {}
    const releasePort = {
      getState: vi.fn(async () => initial),
      onState: vi.fn((callback: typeof listener) => { listener = callback; return vi.fn() }),
      check: vi.fn(async () => {
        listener({ ...initial, available: true, catalog: [{ id: 'ai.aidwork.wecom', version: '1.2.0', action: 'install' }], runtime: { version: '2.1.0', status: 'available' } })
      }),
      savePreferences: vi.fn(async () => {}),
      installPlugin: vi.fn(async () => {}),
      downloadRuntime: vi.fn(async () => {
        listener({ ...initial, available: true, runtime: { version: '2.1.0', status: 'downloaded' } })
      }),
      openInstaller: vi.fn(async () => {}),
    }
    const { wrapper } = render(port, undefined, releasePort)
    await flushPromises()
    await navigate(wrapper, '插件')
    await wrapper.findAll('button').find(button => button.text() === '插件中心')!.trigger('click')
    await flushPromises()
    expect(releasePort.check).toHaveBeenCalledOnce()
    const center = wrapper.get('[aria-labelledby="plugin-center-title"]')
    expect(center.text()).toContain('企业微信')
    expect(wrapper.findAll('button').find(button => button.text() === '导入离线 ZIP')!.isVisible()).toBe(true)
    await center.findAll('button').find(button => button.text() === '安装')!.trigger('click')
    expect(releasePort.installPlugin).not.toHaveBeenCalled()
    await center.findAll('button').find(button => button.text() === '确认安装')!.trigger('click')
    expect(releasePort.installPlugin).toHaveBeenCalledWith({ id: 'ai.aidwork.wecom', version: '1.2.0' })
    await navigate(wrapper, '设置')
    const settings = wrapper.get('[aria-labelledby="runtime-release-title"]')
    const toggles = settings.findAll('input')
    expect(toggles.every(input => !input.element.checked)).toBe(true)
    await toggles[1]!.setValue(true)
    expect(releasePort.savePreferences).toHaveBeenLastCalledWith({ runtime: false, plugins: true })
    expect(releasePort.openInstaller).not.toHaveBeenCalled()
    await settings.findAll('button').find(button => button.text() === '下载更新')!.trigger('click')
    await flushPromises()
    expect(releasePort.openInstaller).not.toHaveBeenCalled()
    await settings.findAll('button').find(button => button.text() === '打开安装包')!.trigger('click')
    expect(releasePort.openInstaller).toHaveBeenCalledWith('2.1.0')
  })

  it('uses the same product names in the connection summary, plugin lists and action dialogs', async () => {
    const products = [
      ['ai.aidwork.boss-recruiting', 'BOSS 直聘', 'BOSS 招聘', 'B'],
      ['ai.aidwork.wecom', '企业微信 CLI', '企业微信', '企'],
      ['ai.aidwork.weixin', '微信客户端', '微信', '微'],
      ['ai.aidwork.browser', '原生浏览器 MCP', '浏览器', '浏'],
      ['custom.local', '自定义插件', '自定义插件', '自'],
    ] as const
    const port = host(true, products.map(([id, displayName]) => ({
      installation_id: id, plugin_id: id, display_name: displayName, release_id: 'release',
      enabled: true, ready: true, version: '1.2.0',
    })))
    const state: RuntimeReleaseView = {
      channel: 'acceptance', currentVersion: '2.0.0', preferences: { runtime: false, plugins: false },
      available: true, busy: false, catalog: [
        ...products.map(([id], index) => ({
          id, version: index === 0 ? '1.2.1' : '1.2.0', installedVersion: '1.2.0',
          action: index === 0 ? 'upgrade' as const : 'installed' as const,
        })),
        { id: 'custom.online', version: '1.0.0', action: 'install' },
      ],
    }
    const releasePort = {
      getState: vi.fn(async () => state), onState: vi.fn(() => vi.fn()), check: vi.fn(async () => {}),
      savePreferences: vi.fn(async () => {}), installPlugin: vi.fn(async () => {}),
      downloadRuntime: vi.fn(async () => {}), openInstaller: vi.fn(async () => {}),
    }
    const { wrapper } = render(port, undefined, releasePort)
    await flushPromises()
    const summary = wrapper.get('[aria-labelledby="runtime-plugin-summary-title"]')
    expect(summary.findAll('li strong').map(item => item.text())).toEqual(products.map(([, , name]) => name))
    await navigate(wrapper, '插件')
    const installed = wrapper.get('#runtime-installed-panel')
    const expected = products.map(([, , name, icon]) => [name, icon])
    const presentation = (panel: typeof installed) => panel.findAll('.console-plugin-row').map(row => [
      row.get('h3').text(), row.get('.console-plugin-icon').text(),
    ])
    expect(presentation(installed)).toEqual(expected)
    await installed.get('[aria-label="管理 BOSS 招聘"]').trigger('click')
    expect(wrapper.get('#runtime-manage-plugin-title').text()).toBe('管理 BOSS 招聘')
    await press(wrapper, '卸载')
    expect(wrapper.get('dialog').text()).toContain('确认卸载 BOSS 招聘')
    await press(wrapper, '取消')
    await press(wrapper, '关闭')
    await press(wrapper, '升级')
    expect(wrapper.get('#runtime-upgrade-plugin-title').text()).toBe('升级 BOSS 招聘')
    await press(wrapper, '取消')

    await press(wrapper, '插件中心')
    const center = wrapper.get('#runtime-center-panel')
    expect(presentation(center)).toEqual([...expected, ['custom.online', 'c']])
    await center.findAll('.console-plugin-row')[0]!.get('button').trigger('click')
    expect(center.get('#runtime-catalog-confirm-title').text()).toBe('升级 BOSS 招聘')
    await press(wrapper, '确认升级')
    expect(releasePort.installPlugin).toHaveBeenCalledWith({ id: 'ai.aidwork.boss-recruiting', version: '1.2.1' })
    await center.findAll('.console-plugin-row')[products.length]!.get('button').trigger('click')
    expect(center.get('#runtime-catalog-confirm-title').text()).toBe('安装 custom.online')
  })

  it('opens first pairing on demand, uses the saved address and clears the code on cancellation', async () => {
    const port = host(false)
    const { wrapper } = render(port)
    await flushPromises()
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://agent.aidingyi.cn')
    expect(wrapper.find('dialog').exists()).toBe(false)
    await navigate(wrapper, '设置')
    await press(wrapper, '修改服务器')
    await wrapper.get('#runtime-settings-server').setValue('https://local.example')
    await wrapper.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('设置')
    await navigate(wrapper, '连接')
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://local.example')
    await press(wrapper, '连接这台电脑')
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://local.example')
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.readOnly).toBe(true)
    expect(document.activeElement).toBe(wrapper.get('#runtime-device-name').element)
    expect(port.reconfigureConnection).not.toHaveBeenCalled()
    await wrapper.get('#runtime-device-name').setValue('测试设备')
    await wrapper.get('#runtime-pairing-code').setValue('cancelled-code')
    await press(wrapper, '取消')
    expect(wrapper.find('dialog').exists()).toBe(false)
    await navigate(wrapper, '日志')
    await navigate(wrapper, '连接')
    await press(wrapper, '连接这台电脑')
    expect(wrapper.get<HTMLInputElement>('#runtime-device-name').element.value).toBe('测试设备')
    expect(wrapper.get<HTMLInputElement>('#runtime-pairing-code').element.value).toBe('')
    await wrapper.get('#runtime-pairing-code').setValue('test-code')
    await wrapper.get('.runtime-pair-panel').trigger('submit')
    await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledExactlyOnceWith({
      mode: 'register_new', confirmed: true, server: 'https://local.example', device_name: '测试设备', pairing_code: 'test-code',
    })
  })

  it('reads a saved first-pair address on restart and keeps it when a later save fails', async () => {
    const port: RuntimeManagementPort = host(false)
    let persisted = 'https://agent.aidingyi.cn'
    const save = vi.fn(async (server: string) => { persisted = server; return persisted })
    port.getServerPreference = async () => persisted
    port.saveServerPreference = save
    const first = render(port).wrapper
    await flushPromises()
    await navigate(first, '设置')
    await press(first, '修改服务器')
    await first.get('#runtime-settings-server').setValue('https://saved.example/api')
    await first.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(save).toHaveBeenCalledExactlyOnceWith('https://saved.example/api')
    expect(first.get('[aria-labelledby="server-settings-title"]').text()).toContain(persisted)
    first.unmount()
    const { wrapper } = render(port)
    await flushPromises()
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://saved.example/api')
    await navigate(wrapper, '设置')
    await press(wrapper, '修改服务器')
    save.mockRejectedValueOnce(new Error('denied'))
    await wrapper.get('#runtime-settings-server').setValue('https://rejected.example')
    await wrapper.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.runtime-settings-form [role="alert"]').text()).toContain('地址未能保存')
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('设置')
    await press(wrapper, '取消')
    await navigate(wrapper, '连接')
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://saved.example/api')
  })

  it('shows in-flight tools during a dropped connection and omits details when an older Host has no capability', async () => {
    const port = host(true)
    const older = render(port).wrapper
    await flushPromises()
    const execution = '[aria-labelledby="runtime-execution-title"]'
    expect(older.get(execution).text()).toContain('执行详情暂不可用')
    expect(port.request.mock.calls.some(([request]) => request.method === 'execution.summary')).toBe(false)
    older.unmount()
    const orig = port.request.getMockImplementation()!
    port.request.mockImplementation(async request => {
      const base = { request_id: request.request_id, method: request.method, code: 0, error: '' }
      const identity = { instance_id: 'same-runtime', revision: 2 }
      if (request.method === 'describe') return { ...base, result: { ...identity, api_major: 1, host_version: '0.2.28', features: ['events', 'execution_summary_v1'] } }
      if (request.method === 'getState') return { ...base, result: { ...identity, state: 'draining', connection: 'offline', supervisor: 'runtime_app', device: { device_id: 'preserved-device' } } }
      if (request.method === 'execution.summary') return { ...base, result: { ...identity, active: [
        { invocation_id: 'one', tool_name: 'boss_list_jobs', started_at: 1795950010000, parallel: false, desktop_phase: 'waiting' },
        { invocation_id: 'two', tool_name: 'wecom_send_status', started_at: 1795950011000, parallel: true },
      ], recent: { invocation_id: 'older', tool_name: 'wecom_probe', started_at: 1795950001000, finished_at: 1795950002000, parallel: false, status: 'unconfirmed' } } }
      return orig(request)
    })
    const { wrapper } = render(port)
    await flushPromises()
    expect(wrapper.get(execution).text()).toContain('正在收尾')
    expect(wrapper.get(execution).text()).toContain('当前任务')
    expect(wrapper.get(execution).text()).toContain('最近一次执行')
    expect(wrapper.get(execution).text()).toContain('boss_list_jobs')
    expect(wrapper.get(execution).text()).toContain('等待桌面')
    expect(wrapper.get(execution).text()).toContain('wecom_send_status')
    expect(wrapper.get(execution).text()).toContain('结果待确认')
  })

  it('keeps the original paired server fact through a failed switch and clears the target when cancelled', async () => {
    const port = host(true)
    const { wrapper } = render(port)
    await flushPromises()
    await navigate(wrapper, '设置')
    await press(wrapper, '修改服务器')
    await wrapper.get('#runtime-settings-server').setValue('https://target.example')
    await wrapper.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://original.example')
    expect(port.observe).toHaveBeenCalledOnce()
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://target.example')
    expect(port.reconfigureConnection).not.toHaveBeenCalled()
    await wrapper.get('#runtime-pairing-code').setValue('target-code')
    await wrapper.get('.runtime-pair-panel').trigger('submit')
    await flushPromises()
    expect(port.reconfigureConnection).toHaveBeenCalledExactlyOnceWith({
      mode: 'register_new', confirmed: true, server: 'https://target.example', device_name: '原设备', pairing_code: 'target-code',
    })
    expect(wrapper.get('.runtime-connection').text()).toContain('目标服务器未连接')
    expect(wrapper.get('.runtime-connection [role="status"]').text()).toBe('已连接')
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://original.example')
    await wrapper.findAll('.runtime-pair-panel button').find(button => button.text() === '取消')!.trigger('click')
    await navigate(wrapper, '设置')
    await press(wrapper, '修改服务器')
    expect(wrapper.get<HTMLInputElement>('#runtime-settings-server').element.value).toBe('https://original.example')
    expect(port.reconfigureConnection).toHaveBeenCalledOnce()
  })

  it('opens and exports logs through the logs capability even when the Host bridge is absent', async () => {
    const logs: RuntimeLogsPort = {
      read: vi.fn(async () => { throw new Error('missing recent logs') }),
      export: vi.fn(async () => ({ canceled: false, fileName: 'test-log.zip' })),
    }
    const { wrapper } = render(undefined, logs)
    expect(wrapper.get('[role="alert"]').text()).toContain('本机 Runtime 管理入口不可用')
    await navigate(wrapper, '日志')
    expect(logs.read).toHaveBeenCalledExactlyOnceWith({ hours: 24 })
    await wrapper.findAll('button').find(button => button.text() === '导出日志')!.trigger('click')
    await flushPromises()
    expect(logs.export).toHaveBeenCalledExactlyOnceWith({ hours: 24 })
    expect(wrapper.text()).toContain('test-log.zip')
  })

  it('shows the latest redacted activity and filters displayed events without narrowing the ZIP export', async () => {
    const port = host(true)
    const when = '2026-11-29T05:02:00.000Z'
    const logs: RuntimeLogsPort = {
      read: vi.fn<RuntimeLogsPort['read']>(async ({ hours = 24 } = {}) => ({
        version: 1, generatedAt: when, hours, range: { from: when, to: when, observedFrom: when, observedTo: when },
        versions: { app: '2.0.0', host: null, core: null },
        entries: [
          { at: when, source: 'desktop', level: 'info', event: 'api-configuration-loaded', summary: '客户端配置已加载' },
          { at: when, source: 'runtime', level: 'info', event: 'runtime-status', summary: '云端连接已恢复' },
          { at: when, source: 'runtime', level: 'info', event: 'plugin-startup-timing', summary: '企业微信就绪检查' },
        ],
        sources: [], health: null, truncated: false,
      })),
      export: vi.fn(async () => ({ canceled: false, fileName: 'test-log.zip' })),
    }
    const { wrapper } = render(port, logs)
    await flushPromises()
    expect(wrapper.get('[aria-labelledby="runtime-activity-title"]').text()).toContain('企业微信就绪检查')
    expect(wrapper.get('[aria-labelledby="runtime-activity-title"]').text()).not.toContain('客户端配置已加载')
    await navigate(wrapper, '日志')
    await wrapper.get('#runtime-log-range').setValue('1')
    await flushPromises()
    await wrapper.get('#runtime-log-kind').setValue('connection')
    expect(wrapper.get('[aria-label="运行记录"]').text()).toContain('云端连接已恢复')
    expect(wrapper.get('[aria-label="运行记录"]').text()).not.toContain('企业微信就绪检查')
    await press(wrapper, '导出日志')
    expect(logs.export).toHaveBeenCalledExactlyOnceWith({ hours: 1 })
  })
})
