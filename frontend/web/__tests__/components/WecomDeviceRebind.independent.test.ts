import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomDeviceRebind from '@/components/wecomConversation/WecomDeviceRebind.vue'

// 独立补充用例：与开发者 WecomDeviceRebind.test.ts 互补，不复述默认全选、
// 结果视图文案、失败重试与完成通知等已覆盖路径；聚焦多台旧设备的状态文案、
// 全部取消勾选的请求体与成功后提示条切到下一台。
const api = vi.hoisted(() => ({
  listDeviceBindings: vi.fn(),
  rebindDevice: vi.fn(),
}))
vi.mock('@/api/wecomConversation', () => api)

// BaseModal 用 Teleport to body，统一 stub 成内联 section（既有 wecom 表单测试同款）
const Modal = {
  props: ['modelValue', 'title'],
  template: '<section v-if="modelValue" data-testid="wecom-rebind-modal" :aria-label="title"><slot /><slot name="footer" /></section>',
}

let wrapper: VueWrapper | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.clearAllMocks() })

const group = (overrides: Record<string, unknown> = {}) => ({
  device_id: 'device-old', name: '旧电脑', status: 'active', online: false,
  conversation_count: 2, daily_plan: true,
  proxy_tasks: [
    { id: 7, title: '售前群代理', status: 'stopped' },
    { id: 8, title: '值班群代理', status: 'running' },
  ],
  scheduled_plans: [{ task_id: 'sched-1', name: '晨间通知', status: 'paused' }],
  ...overrides,
})
const summary = (bindings: Record<string, unknown>[], currentDevice: Record<string, unknown> | null
  = { device_id: 'device-new', name: '新设备', status: 'active', online: true }) => ({
  current_device: currentDevice, bindings,
})

function mountWith(data: ReturnType<typeof summary>) {
  api.listDeviceBindings.mockResolvedValue(data)
  wrapper = mount(WecomDeviceRebind, { global: { stubs: { BaseModal: Modal } } })
  return wrapper!
}

describe('WecomDeviceRebind 独立补充用例（多台设备与请求体细节）', () => {
  it('多台旧设备含已撤销时提示条状态文案与弹窗内任务、计划状态徽标正确', async () => {
    wrapper = mountWith(summary([
      group(),
      group({ device_id: 'device-revoked', name: '已撤销电脑', status: 'revoked', online: false,
        conversation_count: 0, daily_plan: false, proxy_tasks: [], scheduled_plans: [] }),
    ]))
    await flushPromises()
    const banner = wrapper.get('[data-testid="wecom-rebind-banner"]').text()
    expect(banner).toContain('（离线、已撤销）')
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    const modal = wrapper.get('[data-testid="wecom-rebind-modal"]')
    // 第一组有可换项：任务状态徽标与定时计划状态徽标
    expect(modal.text()).toContain('售前群代理')
    expect(modal.text()).toContain('已停止')
    expect(modal.text()).toContain('值班群代理')
    expect(modal.text()).toContain('运行中')
    expect(modal.text()).toContain('晨间通知')
    expect(modal.text()).toContain('已暂停')
  })

  it('全部取消勾选时请求体 task_ids 与 scheduled_task_ids 为空数组且日报计划不带', async () => {
    api.rebindDevice.mockResolvedValue({
      from_device_id: 'device-old', device_id: 'device-new', account: 'acc1', conversations: 2,
      daily_plan: false, proxy_tasks: [], scheduled_plans: [], skipped_tasks: [],
    })
    wrapper = mountWith(summary([group()]))
    await flushPromises()
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    await wrapper.get('[data-testid="wecom-rebind-daily-plan"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-task-7"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-task-8"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-plan-sched-1"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    expect(api.rebindDevice).toHaveBeenCalledExactlyOnceWith({
      from_device_id: 'device-old', expected_device_id: 'device-new',
      task_ids: [], scheduled_task_ids: [], include_daily_plan: false,
    })
  })

  it('成功后提示条按新数据刷新：多台旧设备时切到下一台，弹窗重开时针对下一台', async () => {
    api.rebindDevice.mockResolvedValue({
      from_device_id: 'device-old', device_id: 'device-new', account: 'acc1', conversations: 2,
      daily_plan: true, proxy_tasks: [], scheduled_plans: [], skipped_tasks: [],
    })
    const first = group()
    const second = group({ device_id: 'device-old-2', name: '旧笔记本', conversation_count: 1, daily_plan: false,
      proxy_tasks: [], scheduled_plans: [] })
    api.listDeviceBindings
      .mockResolvedValueOnce(summary([first, second]))
      .mockResolvedValueOnce(summary([second]))
    wrapper = mount(WecomDeviceRebind, { global: { stubs: { BaseModal: Modal } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="wecom-rebind-banner"]').text()).toContain('旧电脑')
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    // 成功后 load() 刷新：提示条只剩第二台，且仍可见（与全部换完消失区分）
    const banner = wrapper.get('[data-testid="wecom-rebind-banner"]').text()
    expect(banner).toContain('旧笔记本')
    expect(banner).not.toContain('旧电脑')
    await wrapper.get('[data-testid="wecom-rebind-done"]').trigger('click')
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    expect(wrapper.get('[data-testid="wecom-rebind-modal"]').text()).toContain('旧设备：旧笔记本')
    // 下一台提交按第二台设备发起
    api.rebindDevice.mockClear()
    api.rebindDevice.mockResolvedValue({
      from_device_id: 'device-old-2', device_id: 'device-new', account: 'acc1', conversations: 1,
      daily_plan: false, proxy_tasks: [], scheduled_plans: [], skipped_tasks: [],
    })
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    // 第二台无日报计划（勾选项不渲染）：include_daily_plan 重置为 true 提交，后端无计划可改，无效果
    expect(api.rebindDevice).toHaveBeenCalledExactlyOnceWith({
      from_device_id: 'device-old-2', expected_device_id: 'device-new',
      task_ids: [], scheduled_task_ids: [], include_daily_plan: true,
    })
  })
})
