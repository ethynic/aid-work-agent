/**
 * MenuSidebar 组件单测
 *
 * 验证 flyout 二级菜单的核心交互：
 * - 桌面 hover 打开 / click 切换
 * - hover 切换互斥
 * - mouseleave 延迟关闭（150ms 阈值）
 * - 子项点击跳转 + 关闭
 * - 路由变化关闭
 * - isCollapsed 屏蔽
 * - 移动端精简（经验中心/知识中心/业务数据/我的定时任务/设置 隐藏）
 * - 业务数据跳转分支（chat 模式 window.open）
 *
 * 测试范式参考 ImageGallery.test.ts（attachTo: document.body + document.querySelector 检索 Teleport 内容）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, h, ref, reactive, nextTick } from 'vue'

// ============== Mock 依赖 ==============

// mock useSession（避免触发真实 API）
const sessionsRef = ref<any[]>([])
const loadSessionsMock = vi.fn().mockResolvedValue(undefined)
vi.mock('@/composables/useSession', () => ({
  useSession: () => ({
    sessions: sessionsRef,
    currentSessionId: ref<string | null>(null),
    isLoading: ref(false),
    loadSessions: loadSessionsMock,
    removeSession: vi.fn(),
    renameSession: vi.fn(),
    selectSession: vi.fn(),
  }),
}))

// mock useTenantAuth
const tenantIsLoggedIn = ref(false)
const tenantAdmin = ref<any>(null)
const tenant = ref<any>(null)
const privateCloud = ref(false)
const hiddenMenus = ref<Set<string>>(new Set())
vi.mock('@/composables/useTenantAuth', () => ({
  useTenantAuth: () => ({
    admin: tenantAdmin,
    tenant,
    isLoggedIn: tenantIsLoggedIn,
    logout: vi.fn(),
    privateCloud,
    hiddenMenus,
  }),
}))

// mock useAgent
vi.mock('@/composables/useAgent', () => ({
  useAgent: () => ({
    isSessionRunning: () => false,
    hasSessionUnreadCompletion: () => false,
    removeStreamState: vi.fn(),
  }),
}))

// mock useTheme
vi.mock('@/composables/useTheme', () => ({
  useTheme: () => ({
    currentTheme: ref('blue'),
    setTheme: vi.fn(),
    getAvailableThemes: () => [{ name: 'blue', label: '商务蓝' }],
  }),
}))

// mock useDesktopUpdater
vi.mock('@/composables/useDesktopUpdater', () => ({
  useDesktopUpdater: () => ({
    state: ref({ status: 'disabled', currentVersion: '', availableVersion: null, percent: 0 }),
    isVisible: ref(false),
    label: ref(''),
    activate: vi.fn(),
  }),
}))

// mock vue-router（reactive 让 route.path 变化能触发 watch）
const routerPush = vi.fn()
const routeState = reactive({ path: '/', name: undefined as string | undefined, params: {} as Record<string, any>, query: {} as Record<string, any> })
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
  useRoute: () => routeState,
}))

// stub SettingsDialog（避免渲染复杂子组件）
vi.mock('@/components/SettingsDialog.vue', () => ({
  default: defineComponent({
    name: 'SettingsDialog',
    props: ['visible'],
    emits: ['close'],
    setup() {
      return () => h('div', { class: 'settings-dialog-stub' })
    },
  }),
}))

import MenuSidebar from '@/components/MenuSidebar.vue'
import type { SubagentListItem } from '@/api/subagent'
import type { ScheduledTask } from '@/api/scheduledTask'
import { notifyScheduledTasksChanged } from '@/api/scheduledTask'
import { server } from '../mocks/server'
import { http, HttpResponse } from 'msw'

// ============== 测试数据 ==============

function makeSubagent(overrides: Partial<SubagentListItem> = {}): SubagentListItem {
  return {
    agent_id: 'ai-lead-gen',
    name: 'AI获客',
    display_name: 'AI获客',
    description: '外贸助手',
    type: 'builtin',
    business_pages: [
      { id: 'p1', title: '客户管理', icon: '', route: '/customers' },
      { id: 'p2', title: '订单管理', icon: '', route: '/orders' },
    ],
    ...overrides,
  }
}

// ============== Helper ==============

function mountSidebar(props: Record<string, any> = {}) {
  const div = document.createElement('div')
  div.id = 'test-mount'
  document.body.appendChild(div)
  return mount(MenuSidebar, {
    attachTo: div,
    props: {
      isCollapsed: false,
      isMobile: false,
      showHistory: true,
      showNewSession: true,
      availableSubagents: [],
      ...props,
    },
  })
}

/** 找到包含指定文本的 button */
function findButtonByText(wrapper: any, text: string): any {
  return wrapper.findAll('button').find((b: any) => b.text().includes(text))
}

/** 找到 flyout 面板（Teleport to body） */
function findFlyout(): HTMLElement | null {
  return document.body.querySelector('.z-\\[45\\]') as HTMLElement | null
}


describe('MenuSidebar - 最近与定时任务标签', () => {
  let wrapper: ReturnType<typeof mount> | null = null

  beforeEach(() => {
    document.body.innerHTML = ''
    vi.clearAllMocks()
    loadSessionsMock.mockResolvedValue(undefined)
    sessionsRef.value = []
    tenantIsLoggedIn.value = false
    tenantAdmin.value = null
    tenant.value = null
    routeState.path = '/'
    routeState.name = undefined
    routeState.params = {}
    routeState.query = {}
    routerPush.mockClear()
    localStorage.setItem('saas_token', 'test_token_123')
  })

  afterEach(() => {
    if (wrapper) {
      wrapper.unmount()
      wrapper = null
    }
    document.body.innerHTML = ''
    localStorage.clear()
  })

  it('默认展示最近会话，键盘切换定时任务后可打开任务详情', async () => {
    sessionsRef.value = [
      { session_id: 'n1', title: '普通会话', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
      { session_id: 's_sched_1', title: '任务会话标题', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', metadata: { scheduled_task: 'sched_mock1' } },
    ]
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '测试租户' }
    wrapper = mountSidebar()
    await flushPromises()

    const [recentTab, scheduledTab] = wrapper.findAll('[role="tab"]')
    const [recentPanel, scheduledPanel] = wrapper.findAll('[role="tabpanel"]')
    expect(recentTab.text()).toBe('最近')
    expect(scheduledTab.text()).toBe('定时任务')
    expect(recentTab.attributes('aria-selected')).toBe('true')
    expect(recentPanel.isVisible()).toBe(true)
    expect(scheduledPanel.isVisible()).toBe(false)
    expect(recentPanel.text()).toContain('普通会话')
    expect(recentPanel.text()).not.toContain('任务会话标题')

    await recentTab.trigger('keydown', { key: 'ArrowRight' })
    expect(scheduledTab.attributes('aria-selected')).toBe('true')
    expect(document.activeElement).toBe(scheduledTab.element)
    expect(recentPanel.isVisible()).toBe(false)
    expect(scheduledPanel.isVisible()).toBe(true)
    expect(routerPush).not.toHaveBeenCalled()

    // 点击任务计划项 → 打开任务视图（非聊天页；按钮化后 Tab/Enter 键盘可达，评审 P2-10）
    const planRow = wrapper.findAll('button').find((b: any) => b.text().includes('Mock 定时任务'))
    expect(planRow).toBeTruthy()
    await planRow!.trigger('click')
    expect(routerPush).toHaveBeenCalledWith('/t/test-tenant/tasks/sched_mock1')
  })

  it('任务列表加载失败时不影响普通会话展示', async () => {
    server.use(http.get('/api/scheduled-tasks', () => HttpResponse.json({ error: 'boom' }, { status: 500 })))
    sessionsRef.value = [
      { session_id: 'n1', title: '普通会话', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
    ]
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '测试租户' }
    wrapper = mountSidebar()
    await flushPromises()
    expect(wrapper.text()).toContain('普通会话')
    expect(wrapper.findAll('[role="tabpanel"]')[1].isVisible()).toBe(false)
    await wrapper.findAll('[role="tab"]')[1].trigger('click')
    const scheduledPanel = wrapper.findAll('[role="tabpanel"]')[1]
    expect(scheduledPanel.isVisible()).toBe(true)
    expect(scheduledPanel.text()).toContain('定时任务加载失败')
    server.use(http.get('/api/scheduled-tasks', () => HttpResponse.json({ success: true, data: { tasks: [], total: 0 } })))
    await scheduledPanel.get('button').trigger('click')
    await flushPromises()
    expect(scheduledPanel.text()).toContain('暂无定时任务')
  })

  it('任务详情深链接自动显示定时任务，返回聊天时显示最近', async () => {
    routeState.path = '/t/test-tenant/TASKS/sched_mock1'
    routeState.name = 'tenant-scheduled-task-view'
    wrapper = mountSidebar({ isMobile: true })
    const [recentTab, scheduledTab] = wrapper.findAll('[role="tab"]')
    expect(scheduledTab.attributes('aria-selected')).toBe('true')

    routeState.path = '/t/test-tenant/chat'
    routeState.name = undefined
    await nextTick()
    expect(recentTab.attributes('aria-selected')).toBe('true')
  })

  it('租户切换：立即清空任务分组并丢弃旧租户的慢响应（二轮评审第 2 项）', async () => {
    function taskOf(taskId: string, name: string): ScheduledTask {
      return {
        task_id: taskId, user_id: 'u1', name, task_prompt: 'p', attachments: [],
        profile_id: 'main', schedule_type: 'daily', cron_expression: '0 9 * * *',
        session_id: 's_' + taskId, status: 'active', total_runs: 0, success_count: 0,
        fail_count: 0, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
      } as ScheduledTask
    }
    // 租户 A 的响应悬挂；切换到 B 后 A 才返回——必须被代际丢弃，不污染 B 的分组
    let resolveTenantA!: (value: unknown) => void
    const tenantADeferred = new Promise(resolve => { resolveTenantA = resolve })
    let currentTenant = 'a'
    server.use(http.get('/api/scheduled-tasks', () => {
      if (currentTenant === 'a') return tenantADeferred.then(() =>
        HttpResponse.json({ success: true, data: { tasks: [taskOf('sched_a', '租户A任务ZZZ')], total: 1 } }))
      return HttpResponse.json({ success: true, data: { tasks: [taskOf('sched_b', '租户B任务YYY')], total: 1 } })
    }))
    routeState.path = '/t/tenant-a/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { user_id: 'u1', username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '租户A' }
    wrapper = mountSidebar()
    await flushPromises()
    // A 未返回：分组为空（无残留）
    expect(wrapper.text()).not.toContain('租户A任务ZZZ')

    // 切换租户（登录态保持 true，仅 tenantId 变化）：立即重载
    currentTenant = 'b'
    routeState.path = '/t/tenant-b/chat'
    await nextTick()
    await flushPromises()
    expect(wrapper.text()).toContain('租户B任务YYY')

    // A 的慢响应到达：旧代际，必须丢弃
    resolveTenantA(null)
    await flushPromises()
    expect(wrapper.text()).not.toContain('租户A任务ZZZ')
    expect(wrapper.text()).toContain('租户B任务YYY')
  })

  it('scheduledTasksVersion bump（聊天 runner 终态信号）→ 任务分组刷新', async () => {
    let taskName = '旧任务名'
    server.use(http.get('/api/scheduled-tasks', () => HttpResponse.json({
      success: true,
      data: { tasks: [{ task_id: 'sched_v1', name: taskName } as any], total: 1 },
    })))
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { user_id: 'u1', username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '测试租户' }
    wrapper = mountSidebar()
    await flushPromises()
    expect(wrapper.text()).toContain('旧任务名')

    // useAgent 在聊天 runner 终态落定后（合并 5s）bump 该信号 → 侧栏刷新
    taskName = '新任务名'
    notifyScheduledTasksChanged()
    await nextTick()
    await flushPromises()
    expect(wrapper.text()).toContain('新任务名')
    expect(wrapper.text()).not.toContain('旧任务名')
  })
})

describe('MenuSidebar - flyout 二级菜单', () => {
  let wrapper: ReturnType<typeof mount> | null = null

  beforeEach(() => {
    document.body.innerHTML = ''
    vi.clearAllMocks()
    loadSessionsMock.mockResolvedValue(undefined)
    sessionsRef.value = []
    tenantIsLoggedIn.value = false
    tenantAdmin.value = null
    tenant.value = null
    hiddenMenus.value = new Set()
    routeState.path = '/'
    routeState.params = {}
    routeState.query = {}
    routerPush.mockClear()
  })

  afterEach(() => {
    // 主动卸载组件，避免 Teleport 残留导致下一个用例 patch 出错
    if (wrapper) {
      wrapper.unmount()
      wrapper = null
    }
    document.body.innerHTML = ''
  })

  /** 包裹 mountSidebar，记录 wrapper 供 afterEach 卸载 */
  function mountAndTrack(props: Record<string, any> = {}) {
    wrapper = mountSidebar(props)
    return wrapper
  }

  /** 在租户模式下挂载（route.path 以 /t/ 开头，tenantAdmin 已登录） */
  function mountTenantSidebar(props: Record<string, any> = {}) {
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '测试租户' }
    return mountAndTrack(props)
  }

  it('桌面 hover 经验中心：flyout 浮出含 3 个子项', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const flyoutText = flyout!.textContent || ''
    expect(flyoutText).toContain('工作日报')
    expect(flyoutText).toContain('工作成果')
    expect(flyoutText).toContain('微信接待客户')
  })

  it('办公软件会话：租户管理员且配置了办公渠道时可见', async () => {
    server.use(
      http.get('/api/saas/channels', () =>
        HttpResponse.json({
          success: true,
          channels: [{ config_id: 'c1', channel_type: 'dingtalk', name: '钉钉' }],
        })
      )
    )
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout?.textContent || '').toContain('办公软件会话')
  })

  it('办公软件会话：未配置办公渠道时不显示（管理员也不显示）', async () => {
    server.use(
      http.get('/api/saas/channels', () =>
        HttpResponse.json({ success: true, channels: [] })
      )
    )
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout?.textContent || '').toContain('微信接待客户')
    expect(flyout?.textContent || '').not.toContain('办公软件会话')
  })

  it('办公软件会话：普通用户不可见', async () => {
    server.use(
      http.get('/api/saas/channels', () =>
        HttpResponse.json({
          success: true,
          channels: [{ config_id: 'c1', channel_type: 'dingtalk', name: '钉钉' }],
        })
      )
    )
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'staff', role: 'user' }
    tenant.value = { company_name: '测试租户' }
    wrapper = mountAndTrack()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout?.textContent || '').toContain('微信接待客户')
    expect(flyout?.textContent || '').not.toContain('办公软件会话')
  })

  it('桌面 click 经验中心：toggle 开/关', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    expect(findFlyout()).toBeNull()

    await trigger.trigger('click')
    await flushPromises()
    expect(findFlyout()).not.toBeNull()

    await trigger.trigger('click')
    await flushPromises()
    expect(findFlyout()).toBeNull()
  })

  it('hover 切换：从经验中心切到管理菜单，仅管理菜单内容在 DOM 中', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const expTrigger = findButtonByText(wrapper, '经验中心')
    await expTrigger.trigger('mouseenter')
    await flushPromises()
    expect(findFlyout()?.textContent || '').toContain('工作日报')

    const adminTrigger = findButtonByText(wrapper, '管理菜单')
    await adminTrigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const text = flyout!.textContent || ''
    expect(text).not.toContain('工作日报')
    expect(text).toContain('用户管理')
  })

  it('mouseleave 延迟关闭：150ms 内仍在，200ms 后消失', async () => {
    vi.useFakeTimers()
    try {
      const wrapper = mountTenantSidebar()
      await flushPromises()

      const trigger = findButtonByText(wrapper, '经验中心')
      await trigger.trigger('mouseenter')
      await flushPromises()
      expect(findFlyout()).not.toBeNull()

      await trigger.trigger('mouseleave')
      await flushPromises()
      // 100ms（< 150ms 阈值）仍在
      vi.advanceTimersByTime(100)
      await flushPromises()
      expect(findFlyout()).not.toBeNull()

      // 再过 100ms（累计 200ms > 150ms）应消失
      vi.advanceTimersByTime(100)
      await flushPromises()
      expect(findFlyout()).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('子项点击：跳转 + 关闭 flyout', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    await trigger.trigger('mouseenter')
    await flushPromises()

    // 在 flyout 内找「工作日报」按钮（document 范围，因为 flyout 是 Teleport to body）
    const dailyBtn = Array.from(document.querySelectorAll('button'))
      .find(b => b.textContent?.includes('工作日报')) as HTMLButtonElement | undefined
    expect(dailyBtn).toBeTruthy()
    dailyBtn!.click()
    await nextTick()
    await flushPromises()

    expect(routerPush).toHaveBeenCalledTimes(1)
    expect(routerPush.mock.calls[0][0]).toContain('/daily-report')
    expect(findFlyout()).toBeNull()
  })

  it('路由变化：flyout 自动关闭', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    await trigger.trigger('mouseenter')
    await flushPromises()
    expect(findFlyout()).not.toBeNull()

    // 模拟路由变化
    routeState.path = '/t/test-tenant/daily-report'
    await nextTick()
    await flushPromises()

    expect(findFlyout()).toBeNull()
  })

  it('isCollapsed 屏蔽：hover/click 都不触发 flyout', async () => {
    const wrapper = mountTenantSidebar({ isCollapsed: true })
    await flushPromises()

    const trigger = findButtonByText(wrapper, '经验中心')
    if (trigger) {
      await trigger.trigger('mouseenter')
      await flushPromises()
      expect(findFlyout()).toBeNull()

      await trigger.trigger('click')
      await flushPromises()
      expect(findFlyout()).toBeNull()
    }
    // 收起态下无论如何都不应出现 flyout
    expect(findFlyout()).toBeNull()
  })

  it('移动端精简：经验中心/知识中心/管理菜单/业务数据 trigger 不渲染；用户菜单内 我的定时任务/设置 不渲染', async () => {
    const wrapper = mountTenantSidebar({
      isMobile: true,
      availableSubagents: [makeSubagent()],
    })
    await flushPromises()

    const allButtons = wrapper.findAll('button')
    const texts = allButtons.map((b: any) => b.text())
    // 一级菜单 trigger 不应渲染
    expect(texts.some(t => t.includes('经验中心'))).toBe(false)
    expect(texts.some(t => t.includes('知识中心'))).toBe(false)
    expect(texts.some(t => t.includes('管理菜单'))).toBe(false)
    expect(texts.some(t => t.includes('AI获客'))).toBe(false) // 业务数据 trigger

    // 新会话按钮与侧栏双标签在移动端仍可用
    expect(texts.some(t => t.includes('新会话'))).toBe(true)
    expect(wrapper.findAll('[role="tab"]').map(tab => tab.text())).toEqual(['最近', '定时任务'])

    // 打开用户菜单
    const userMenuBtn = allButtons.find((b: any) => b.text().includes('admin'))
    expect(userMenuBtn).toBeTruthy()
    await userMenuBtn!.trigger('click')
    await flushPromises()

    // 用户菜单展开后，「我的定时任务」「设置」不应渲染；修改密码/退出登录仍在
    const userMenuBtns = Array.from(document.querySelectorAll('button'))
      .map(b => b.textContent?.trim() || '')
    expect(userMenuBtns).not.toContain('我的定时任务')
    expect(userMenuBtns).not.toContain('设置')
    expect(userMenuBtns).toContain('修改密码')
    expect(userMenuBtns).toContain('退出登录')
  })

  it('业务数据跳转分支：对话界面 click 业务页应调用 window.open 而非 router.push', async () => {
    // 路由包含 /chat/，isChatPage=true -> 应走 window.open 分支
    routeState.path = '/t/test-tenant/chat/ai-lead-gen'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'admin', role: 'tenant_admin' }
    tenant.value = { company_name: '测试租户' }

    const windowOpenSpy = vi.spyOn(window, 'open').mockImplementation(() => null)

    const wrapper = mountAndTrack({
      availableSubagents: [makeSubagent()],
    })
    await flushPromises()

    // hover 业务数据 trigger（AI获客）
    const trigger = findButtonByText(wrapper, 'AI获客')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()
    expect(findFlyout()).not.toBeNull()

    // 在 flyout 内点击业务页（客户管理）
    const pageEl = Array.from(document.querySelectorAll('div'))
      .find(d => d.textContent?.includes('客户管理')
        && d.className.includes('cursor-pointer')) as HTMLElement | undefined
    expect(pageEl).toBeTruthy()
    pageEl!.click()
    await nextTick()
    await flushPromises()

    expect(windowOpenSpy).toHaveBeenCalledTimes(1)
    const url = windowOpenSpy.mock.calls[0][0] as string
    expect(url).toContain('/customers')
    expect(url).toContain('expand_menu=ai-lead-gen')
    expect(routerPush).not.toHaveBeenCalled()

    windowOpenSpy.mockRestore()
  })

  it('连接中心：普通租户用户可进入企微Agent合并入口和连接电脑，管理项隐藏', async () => {
    // 普通用户（非管理员）
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'user1', role: 'user' }
    tenant.value = { company_name: '测试租户' }

    const wrapper = mountAndTrack()
    await flushPromises()

    // 连接中心 trigger 普通用户可见
    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()

    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const flyoutText = flyout!.textContent || ''
    expect(flyoutText).toContain('连接电脑')
    expect(flyoutText).toContain('企业微信Agent')
    expect(flyoutText).toContain('微信 Agent')
    // 管理项对普通用户隐藏
    expect(flyoutText).not.toContain('API配置')
    expect(flyoutText).not.toContain('渠道配置')
  })

  it('连接中心：普通租户用户可见「连接邮箱」，点击跳转 /connections/email', async () => {
    // 普通用户（非管理员）
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'user1', role: 'user' }
    tenant.value = { company_name: '测试租户' }

    const wrapper = mountAndTrack()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const item = Array.from(flyout!.querySelectorAll('button'))
      .find(b => b.textContent?.trim() === '连接邮箱')
    expect(item).toBeTruthy()

    item!.click()
    await nextTick()
    await flushPromises()

    expect(routerPush).toHaveBeenLastCalledWith('/t/test-tenant/connections/email')
    expect(findFlyout()).toBeNull()
  })

  it('连接中心：管理员子菜单包含配置入口和企业微信工作台', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const flyoutText = flyout!.textContent || ''
    expect(flyoutText).toContain('API配置')
    expect(flyoutText).toContain('渠道配置')
    expect(flyoutText).toContain('连接电脑')
    expect(flyoutText).toContain('企业微信Agent')
    expect(flyoutText).toContain('微信 Agent')
  })

  it('部署开关：hiddenMenus 下发后对应连接中心与管理菜单项隐藏', async () => {
    hiddenMenus.value = new Set([
      'api_config', 'wechat_mp', 'local_tools', 'wecom_agent', 'weixin_agent', 'external_systems',
      'connect_email', 'token_usage', 'reply_styles', 'behavior_logs',
    ])
    const wrapper = mountTenantSidebar()
    await flushPromises()

    // 连接中心：隐藏项不出现，未列入开关的渠道配置不受影响
    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()
    const flyout = findFlyout()
    const flyoutText = flyout!.textContent || ''
    expect(flyoutText).toContain('渠道配置')
    expect(flyoutText).not.toContain('API配置')
    expect(flyoutText).not.toContain('公众号内容')
    expect(flyoutText).not.toContain('连接电脑')
    expect(flyoutText).not.toContain('企业微信Agent')
    expect(flyoutText).not.toContain('微信 Agent')
    expect(flyoutText).not.toContain('外部系统')
    expect(flyoutText).not.toContain('连接邮箱')

    // 管理菜单：隐藏项不出现
    const adminTrigger = findButtonByText(wrapper, '管理菜单')
    expect(adminTrigger).toBeTruthy()
    await adminTrigger.trigger('mouseenter')
    await flushPromises()
    const adminFlyout = findFlyout()
    const adminText = adminFlyout!.textContent || ''
    expect(adminText).toContain('用户管理')
    expect(adminText).not.toContain('Token 用量')
    expect(adminText).not.toContain('积分用量')
    expect(adminText).not.toContain('回复风格')
    expect(adminText).not.toContain('行为日志')
  })

  it('连接中心：企微Agent合并入口点击跳转 /wecom-agent', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()
    const trigger = findButtonByText(wrapper, '连接中心')
    await trigger.trigger('mouseenter')
    await flushPromises()
    const item = Array.from(findFlyout()!.querySelectorAll('button'))
      .find(button => button.textContent?.trim() === '企业微信Agent')
    expect(item).toBeTruthy()
    item!.click()
    await nextTick()
    expect(routerPush).toHaveBeenLastCalledWith('/t/test-tenant/wecom-agent')
  })

  it('数据源门控：默认（未开通任何数据源）管理员子菜单不含「商城产品同步」', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()
    await trigger!.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    expect(flyout!.textContent || '').not.toContain('商城产品同步')
  })

  it('数据源门控：已开通 hongtao_shop 时管理员子菜单显示「商城产品同步」', async () => {
    server.use(
      http.get('/api/saas/connection-sources', () =>
        HttpResponse.json({
          success: true,
          sources: [{ module: 'hongtao_shop', enabled: true }],
        })
      )
    )
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '连接中心')
    expect(trigger).toBeTruthy()
    await trigger!.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    expect(flyout!.textContent || '').toContain('商城产品同步')
  })

  it('连接中心：连接电脑只在连接中心显示，点击可跳转', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    // 用户下拉菜单不含「连接电脑」
    const userMenuBtn = findButtonByText(wrapper, 'admin')
    expect(userMenuBtn).toBeTruthy()
    await userMenuBtn!.trigger('click')
    await flushPromises()
    const userMenuBtns = Array.from(document.querySelectorAll('button'))
      .map(b => b.textContent?.trim() || '')
    expect(userMenuBtns).not.toContain('连接电脑')

    // 连接中心 flyout 内点击「连接电脑」跳转
    const trigger = findButtonByText(wrapper, '连接中心')
    await trigger.trigger('mouseenter')
    await flushPromises()
    const localToolsBtn = Array.from(document.querySelectorAll('button'))
      .find(b => b.textContent?.trim() === '连接电脑') as HTMLButtonElement | undefined
    expect(localToolsBtn).toBeTruthy()
    localToolsBtn!.click()
    await nextTick()
    await flushPromises()

    expect(routerPush).toHaveBeenCalledTimes(1)
    expect(routerPush.mock.calls[0][0]).toContain('/local-tools')
  })

  it('知识中心：管理员 hover 后 flyout 含知识库子项，点击跳转 /knowledge 并关闭', async () => {
    const wrapper = mountTenantSidebar()
    await flushPromises()

    const trigger = findButtonByText(wrapper, '知识中心')
    expect(trigger).toBeTruthy()
    await trigger.trigger('mouseenter')
    await flushPromises()

    const flyout = findFlyout()
    expect(flyout).not.toBeNull()
    const flyoutText = flyout!.textContent || ''
    expect(flyoutText).toContain('知识库')

    // 点击「知识库」子项跳转并关闭 flyout
    const kbBtn = Array.from(document.querySelectorAll('button'))
      .find(b => b.textContent?.includes('知识库')) as HTMLButtonElement | undefined
    expect(kbBtn).toBeTruthy()
    kbBtn!.click()
    await nextTick()
    await flushPromises()

    expect(routerPush).toHaveBeenCalledTimes(1)
    expect(routerPush.mock.calls[0][0]).toContain('/knowledge')
    expect(findFlyout()).toBeNull()
  })

  it('知识中心：普通用户（非管理员）不渲染 trigger', async () => {
    routeState.path = '/t/test-tenant/chat'
    tenantIsLoggedIn.value = true
    tenantAdmin.value = { username: 'user1', role: 'user' }
    tenant.value = { company_name: '测试租户' }

    const wrapper = mountAndTrack()
    await flushPromises()

    expect(findButtonByText(wrapper, '知识中心')).toBeFalsy()
  })
})
