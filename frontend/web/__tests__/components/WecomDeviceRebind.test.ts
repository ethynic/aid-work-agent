import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomDeviceRebind from '@/components/wecomConversation/WecomDeviceRebind.vue'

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

describe('WecomDeviceRebind（企微配置换绑到当前设备）', () => {
  it('没有旧设备绑定时提示条不渲染', async () => {
    wrapper = mountWith(summary([]))
    await flushPromises()
    expect(api.listDeviceBindings).toHaveBeenCalledExactlyOnceWith()
    expect(wrapper.find('[data-testid="wecom-rebind-banner"]').exists()).toBe(false)
  })

  it('有旧设备绑定时渲染提示条文案与换绑按钮，当前设备配置不出现', async () => {
    wrapper = mountWith(summary([
      group(),
      group({ device_id: 'device-old-2', name: '旧笔记本', online: true, daily_plan: false,
        proxy_tasks: [], scheduled_plans: [], conversation_count: 1 }),
    ]))
    await flushPromises()
    const banner = wrapper.get('[data-testid="wecom-rebind-banner"]')
    // 总项数：2+1+2+1 与 1+0+0+0 共 7；设备名与状态多组用「、」连接
    expect(banner.text()).toContain('有 7 项企微配置仍绑定在旧设备「旧电脑、旧笔记本」（离线、在线）')
    const button = wrapper.get('[data-testid="wecom-rebind-open"]')
    expect(button.text()).toBe('换绑到当前设备')
    expect(button.attributes('disabled')).toBeUndefined()
  })

  it('当前没有选定设备时按钮禁用并显示启动提示', async () => {
    wrapper = mountWith(summary([group()], null))
    await flushPromises()
    const button = wrapper.get('[data-testid="wecom-rebind-open"]')
    expect(button.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('当前没有可用的选定设备，请先启动本机 Runtime 并完成配对')
  })

  it('弹窗默认全选，取消勾选一个任务与一个计划后按选择提交', async () => {
    api.rebindDevice.mockResolvedValue({
      from_device_id: 'device-old', device_id: 'device-new', account: 'acc1', conversations: 2,
      daily_plan: true, proxy_tasks: [], scheduled_plans: [], skipped_tasks: [],
    })
    wrapper = mountWith(summary([group()]))
    await flushPromises()
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    const modal = wrapper.get('[data-testid="wecom-rebind-modal"]')
    expect(modal.attributes('aria-label')).toBe('换绑到当前设备')
    expect(modal.text()).toContain('旧设备：旧电脑')
    expect(modal.text()).toContain('当前设备：新设备')
    // 会话登记必选：勾选且禁用
    const conversations = wrapper.get('[data-testid="wecom-rebind-conversations"]')
    expect((conversations.element as HTMLInputElement).checked).toBe(true)
    expect(conversations.attributes('disabled')).toBeDefined()
    for (const id of ['wecom-rebind-daily-plan', 'wecom-rebind-task-7', 'wecom-rebind-task-8', 'wecom-rebind-plan-sched-1']) {
      expect((wrapper.get(`[data-testid="${id}"]`).element as HTMLInputElement).checked).toBe(true)
    }
    await wrapper.get('[data-testid="wecom-rebind-task-8"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-plan-sched-1"]').setValue(false)
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    expect(api.rebindDevice).toHaveBeenCalledExactlyOnceWith({
      from_device_id: 'device-old', expected_device_id: 'device-new',
      task_ids: [7], scheduled_task_ids: [], include_daily_plan: true,
    })
  })

  it('换绑成功后展示结果与跳过原因，点击完成通知页面重新加载且提示条按新数据刷新', async () => {
    api.rebindDevice.mockResolvedValue({
      from_device_id: 'device-old', device_id: 'device-new', account: 'acc1',
      conversations: 2, daily_plan: true,
      proxy_tasks: [{ id: 7, title: '售前群代理' }],
      scheduled_plans: [{ task_id: 'sched-1', name: '晨间通知' }],
      skipped_tasks: [
        { id: 9, title: '执行中任务', reason: 'stop_pending' },
        { id: 10, title: '他人任务', reason: 'account_mismatch' },
      ],
    })
    // 第二次汇总返回空绑定：成功后提示条刷新并消失
    api.listDeviceBindings.mockResolvedValueOnce(summary([group()]))
    api.listDeviceBindings.mockResolvedValueOnce(summary([]))
    wrapper = mount(WecomDeviceRebind, { global: { stubs: { BaseModal: Modal } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="wecom-rebind-banner"]').exists()).toBe(true)
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wecom-rebind-modal"]').attributes('aria-label')).toBe('换绑结果')
    const text = wrapper.text()
    expect(text).toContain('会话登记已换绑 2 个')
    expect(text).toContain('每日总结计划已换绑')
    expect(text).toContain('自动聊天任务已换绑 1 个')
    expect(text).toContain('定时发送计划已换绑 1 个')
    expect(text).toContain('以下任务未换绑')
    expect(text).toContain('#9 执行中任务 — 仍在停止中，请稍后重试')
    expect(text).toContain('#10 他人任务 — 登录的企微账号不一致')
    expect(wrapper.emitted('done')).toBeUndefined()
    expect(wrapper.find('[data-testid="wecom-rebind-banner"]').exists()).toBe(false)
    await wrapper.get('[data-testid="wecom-rebind-done"]').trigger('click')
    expect(wrapper.emitted('done')).toHaveLength(1)
    expect(api.listDeviceBindings).toHaveBeenCalledTimes(2)
  })

  it('换绑失败时在弹窗内显示错误并可重试', async () => {
    api.rebindDevice
      .mockRejectedValueOnce(new Error('当前选定设备已改变，请刷新后重试'))
      .mockResolvedValueOnce({
        from_device_id: 'device-old', device_id: 'device-new', account: 'acc1', conversations: 2,
        daily_plan: false, proxy_tasks: [], scheduled_plans: [], skipped_tasks: [],
      })
    wrapper = mountWith(summary([group()]))
    await flushPromises()
    await wrapper.get('[data-testid="wecom-rebind-open"]').trigger('click')
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="wecom-rebind-error"]').text()).toBe('当前选定设备已改变，请刷新后重试')
    expect(wrapper.find('[data-testid="wecom-rebind-done"]').exists()).toBe(false)
    await wrapper.get('[data-testid="wecom-rebind-confirm"]').trigger('click')
    await flushPromises()
    expect(api.rebindDevice).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="wecom-rebind-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="wecom-rebind-done"]').exists()).toBe(true)
  })
})
