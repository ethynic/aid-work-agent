import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import RuntimeApp from '../RuntimeApp.vue'
import type { RuntimeManagementPort, ScreenState } from '../features/runtime/contracts'
import type { RuntimeLogsPort } from '../features/runtime/logContracts'
import type { RuntimeReleasePort, RuntimeReleaseView } from '../features/runtime/releaseContracts'

const wrappers: VueWrapper[] = []
const originalBridge = Object.getOwnPropertyDescriptor(window, 'agentDesktop')

afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount())
  if (originalBridge) Object.defineProperty(window, 'agentDesktop', originalBridge)
  else Reflect.deleteProperty(window, 'agentDesktop')
})

function host(paired: boolean) {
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
        ...instance, plugins: [{ installation_id: 'installed-one', plugin_id: 'test-plugin',
          release_id: 'test-release', display_name: '已安装示例插件', version: '1.0.0', enabled: true, ready: true }],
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
    const notice = wrapper.get('#runtime-screen-notice')
    for (const tab of ['连接', '插件', '设置', '日志']) {
      await navigate(wrapper, tab)
      expect(notice.get('button').text()).toBe('拒绝')
      expect(notice.get('button').isVisible()).toBe(true)
    }
    await notice.get('button').trigger('click')
    await flushPromises()
    expect(port.request).toHaveBeenCalledWith(expect.objectContaining({
      method: 'screen.stop', params: expect.objectContaining({ session_id: 'viewer-1' }),
    }))
    expect(notice.text()).toContain('远程查看已结束。')
    expect(notice.findAll('button').map(button => button.text())).toEqual(['知道了'])
    await notice.get('button').trigger('click')
    await navigate(wrapper, '连接')
    expect(wrapper.get('[aria-labelledby="runtime-screen-title"]').text()).toContain('当前没有远程查看会话。')
    expect(port.observe).toHaveBeenCalledOnce()
  })

  it('retains one Host subscription and exposes the existing plugin controls only when the plugin page is shown', async () => {
    const port = host(true)
    const { wrapper, getState } = render(port)
    await flushPromises()
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('连接')
    expect(wrapper.get('.runtime-connection').isVisible()).toBe(true)
    expect(wrapper.get('[aria-labelledby="plugins-title"]').isVisible()).toBe(false)
    expect(wrapper.get('aside footer').text()).toContain('v2.0.0AID Remote Runtime')
    await navigate(wrapper, '插件')
    expect(wrapper.get('.runtime-connection').isVisible()).toBe(false)
    expect(wrapper.get('[aria-labelledby="plugins-title"]').isVisible()).toBe(true)
    const disable = wrapper.findAll('button').find(button => button.text() === '停用')!
    await disable.trigger('click')
    await flushPromises()
    expect(port.request).toHaveBeenCalledWith(expect.objectContaining({
      method: 'plugins.disable', params: expect.objectContaining({ installation_id: 'installed-one' }),
    }))
    await navigate(wrapper, '设置')
    expect(wrapper.get('[aria-labelledby="runtime-version-title"]').text()).toContain('2.0.0')
    expect(wrapper.get('[aria-labelledby="runtime-version-title"]').text()).toContain('验收通道 · Windows x64')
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
    expect(wrapper.findAll('button').find(button => button.text() === '安装 / 升级离线包')!.isVisible()).toBe(true)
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

  it('uses the configured address for first pairing and retains the draft data when changing tabs', async () => {
    const port = host(false)
    const { wrapper } = render(port)
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://agent.aidingyi.cn')
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.readOnly).toBe(true)
    await navigate(wrapper, '设置')
    await wrapper.get('#runtime-settings-server').setValue('https://local.example')
    await wrapper.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('连接')
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://local.example')
    expect(port.reconfigureConnection).not.toHaveBeenCalled()
    await wrapper.get('#runtime-device-name').setValue('测试设备')
    await navigate(wrapper, '日志')
    await navigate(wrapper, '连接')
    expect(wrapper.get<HTMLInputElement>('#runtime-device-name').element.value).toBe('测试设备')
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
    await first.get('#runtime-settings-server').setValue('https://saved.example/api')
    await first.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(save).toHaveBeenCalledExactlyOnceWith('https://saved.example/api')
    expect(first.get<HTMLInputElement>('#runtime-server').element.value).toBe(persisted)
    first.unmount()
    const { wrapper } = render(port)
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://saved.example/api')
    await navigate(wrapper, '设置')
    save.mockRejectedValueOnce(new Error('denied'))
    await wrapper.get('#runtime-settings-server').setValue('https://rejected.example')
    await wrapper.get('.runtime-settings-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.runtime-settings-form [role="alert"]').text()).toContain('地址未能保存')
    expect(wrapper.get('nav [aria-current="page"]').text()).toBe('设置')
    await navigate(wrapper, '连接')
    expect(wrapper.get<HTMLInputElement>('#runtime-server').element.value).toBe('https://saved.example/api')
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
    expect(wrapper.get(execution).text()).toContain('当前本机工具调用（2）')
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
    expect(wrapper.get('.runtime-connection .runtime-server-fact').text()).toContain('https://original.example')
    await wrapper.findAll('.runtime-pair-panel button').find(button => button.text() === '取消')!.trigger('click')
    await navigate(wrapper, '设置')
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
})
