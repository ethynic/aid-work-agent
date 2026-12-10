/**
 * MyDigitalEmployees 页面组件单元测试
 *
 * 验证：
 * - 渲染：mock listSubagents 返回 3 个数字员工（含 1 个 main），过滤 main 后只渲染 2 张卡片
 * - 描述截断：超过 30 字的描述被截断为 30 字 + "..."
 * - 点击卡片触发路由跳转
 * - 空状态：返回空数组时渲染「暂无可用的数字员工」提示
 * - 加载态：加载中显示 spinner
 * - 工作台入口：企业微信Agent / 微信Agent 两张卡片排在数字员工之后，点击跳各自的落地页
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'
import type { TenantAdmin } from '@/composables/useTenantAuth'

// ============== Mock 依赖 ==============

// mock listSubagents 返回值
const listSubagentsMock = vi.fn()
vi.mock('@/api/subagent', () => ({
  listSubagents: (...args: any[]) => listSubagentsMock(...args),
}))

// mock useTenantAuth（默认未登录状态）
const tenantIsLoggedIn = ref(false)
const tenantAdmin = ref<TenantAdmin | null>(null)
const tenantLogout = vi.fn()
const hiddenMenus = ref<Set<string>>(new Set())
vi.mock('@/composables/useTenantAuth', () => ({
  useTenantAuth: () => ({
    admin: tenantAdmin,
    isLoggedIn: tenantIsLoggedIn,
    logout: tenantLogout,
    hiddenMenus,
  }),
}))

// mock vue-router
const routerPush = vi.fn()
const routePath = ref('/')
const routeParams = ref<Record<string, string>>({})
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
  useRoute: () => ({ path: routePath.value, params: routeParams.value }),
}))

// 用一个极简的 AppHeader stub 代替真实组件，避免渲染复杂度
// 注意：vi.mock 是 hoisted 的，所以 stub 定义必须放在 factory 内部或使用 vi.hoisted
vi.mock('@/components/AppHeader.vue', () => ({
  default: defineComponent({
    name: 'AppHeader',
    props: ['title', 'isLoggedIn', 'user'],
    emits: ['toggle-sidebar', 'logout'],
    setup() {
      return () => h('div', { class: 'app-header-stub' }, 'AppHeader Stub')
    },
  }),
}))

// 定制弹框 stub：暴露 open 状态便于断言（真实组件较重）
vi.mock('@/components/TenantAgentCustomizeDialog.vue', () => ({
  default: defineComponent({
    name: 'TenantAgentCustomizeDialog',
    props: ['modelValue', 'tenantId', 'agentId', 'agentName', 'isCopyInstance'],
    emits: ['update:modelValue', 'changed'],
    setup(props) {
      return () => h('div', { class: 'customize-dialog-stub' }, props.modelValue ? 'customize-open' : 'customize-closed')
    },
  }),
}))

// ============== 测试 ==============

import MyDigitalEmployees from '@/components/MyDigitalEmployees.vue'

describe('MyDigitalEmployees', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listSubagentsMock.mockReset()
    tenantIsLoggedIn.value = false
    tenantAdmin.value = null
    hiddenMenus.value = new Set()
    routePath.value = '/'
    routeParams.value = {}
  })

  it('过滤 main CEO 智能体，只渲染 2 张卡片（返回 3 个含 1 个 main）', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'main', name: 'CEO 智能体', description: '不应显示' },
        { agent_id: 'ai-lead-gen', name: 'AI获客', description: '帮助外贸业务员找客户' },
        { agent_id: 'travel-consultant', name: '旅游顾问', description: '帮助规划旅游行程' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: {
          toggleSidebar: () => {},
        },
      },
    })

    await flushPromises()

    // 应只渲染 2 张卡片（main 被过滤）
    const cards = wrapper.findAll('[data-testid="agent-card"]')
    expect(cards.length).toBe(2)
    // 不应出现 main 的内容
    expect(wrapper.text()).not.toContain('CEO 智能体')
    expect(wrapper.text()).toContain('AI获客')
    expect(wrapper.text()).toContain('旅游顾问')
  })

  it('描述超过 30 字被截断为 30 字 + "..."', async () => {
    const longDesc = '这是一段非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常长的描述文字' // 50 字
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'agent-1', name: '智能体A', description: longDesc },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    const descEl = wrapper.find('[data-testid="agent-card"] p.text-sm')
    expect(descEl.exists()).toBe(true)
    const text = descEl.text()
    // 截断后应为前 30 字 + "..."
    expect(text.endsWith('...')).toBe(true)
    expect(text.length).toBe(33) // 30 字 + 3 个字符的 "..."
    // 不应包含完整的 50 字描述
    expect(text).not.toContain(longDesc)
  })

  it('点击卡片触发路由跳转（非租户模式：/chat/{agent_id}）', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'ai-lead-gen', name: 'AI获客', description: '外贸助手' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    const card = wrapper.find('[data-testid="agent-card"]')
    expect(card.exists()).toBe(true)
    await card.trigger('click')

    expect(routerPush).toHaveBeenCalledTimes(1)
    expect(routerPush).toHaveBeenCalledWith('/chat/ai-lead-gen')
  })

  it('点击「立即使用」按钮也触发路由跳转（@click.stop 不应阻止按钮自身 click）', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'travel-consultant', name: '旅游顾问', description: '旅游助手' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    const btn = wrapper.find('[data-testid="agent-card"] button')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')

    expect(routerPush).toHaveBeenCalledTimes(1)
    expect(routerPush).toHaveBeenCalledWith('/chat/travel-consultant')
  })

  it('空状态：返回空数组时渲染空状态提示', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('暂无可用的数字员工')
    expect(wrapper.text()).toContain('请联系管理员开通权限')
    // 不应有卡片；无可用数字员工时保持原空状态，工作台入口也不渲染
    expect(wrapper.findAll('[data-testid="agent-card"]').length).toBe(0)
    expect(wrapper.findAll('[data-testid="workspace-card"]').length).toBe(0)
  })

  it('加载态：listSubagents 未 resolve 时显示加载动画', async () => {
    // 不 resolve 的 promise，保持 loading 状态
    listSubagentsMock.mockReturnValue(new Promise(() => {}))

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    // 加载动画存在
    expect(wrapper.find('.animate-spin').exists()).toBe(true)
    // 卡片网格不应渲染
    expect(wrapper.findAll('[data-testid="agent-card"]').length).toBe(0)
  })

  it('列表加载失败时降级为空状态（不抛异常）', async () => {
    listSubagentsMock.mockRejectedValue(new Error('网络错误'))

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    // 失败后不抛异常：agents 为 []、loading=false，但展示错误文案而非静默空列表
    // （组件设计：接口拒绝/异常时 loadError 有值，空状态标题切换为错误信息）
    expect(wrapper.text()).toContain('网络错误')
    expect(wrapper.text()).toContain('请刷新重试或重新登录')
    expect(wrapper.text()).not.toContain('暂无可用的数字员工')
    expect(wrapper.findAll('[data-testid="agent-card"]').length).toBe(0)
  })

  it('普通用户：不渲染「定制提示词」和「API配置」按钮', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'ai-lead-gen', name: 'AI获客', description: '外贸助手' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: { provide: { toggleSidebar: () => {} } },
    })

    await flushPromises()

    expect(wrapper.text()).not.toContain('定制提示词')
    expect(wrapper.text()).not.toContain('API配置')
  })

  it('租户管理员：渲染「立即使用 + 定制」双按钮和 API配置 入口，点击定制打开弹框', async () => {
    tenantAdmin.value = { user_id: 'u1', phone: '', username: 'admin', role: 'tenant_admin' }
    routePath.value = '/t/t1/my-agents'
    routeParams.value = { tenant_id: 't1' }
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'ai-lead-gen', name: 'AI获客', description: '外贸助手' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: { provide: { toggleSidebar: () => {} } },
    })

    await flushPromises()

    // 双按钮 + 页面级 API配置 入口
    const buttons = wrapper.findAll('[data-testid="agent-card"] button')
    expect(buttons.length).toBe(2)
    expect(wrapper.text()).toContain('API配置')

    // 点击「定制」打开定制弹框（旧版「定制提示词」跳转 /agent/:name/prompt 已退役）
    const customizeBtn = buttons.find(b => b.text() === '定制')
    expect(customizeBtn).toBeTruthy()
    expect(wrapper.text()).not.toContain('customize-open')
    await customizeBtn!.trigger('click')
    expect(wrapper.text()).toContain('customize-open')
  })

  it('平台管理员：点击「API配置」跳转连接中心', async () => {
    tenantAdmin.value = { user_id: 'p1', phone: '', username: 'platform', role: 'platform_admin' }
    routePath.value = '/t/t1/my-agents'
    routeParams.value = { tenant_id: 't1' }
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'ai-lead-gen', name: 'AI获客', description: '外贸助手' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: { provide: { toggleSidebar: () => {} } },
    })

    await flushPromises()

    const connBtn = wrapper.findAll('button').find(b => b.text() === 'API配置')
    expect(connBtn).toBeTruthy()
    await connBtn!.trigger('click')
    expect(routerPush).toHaveBeenCalledWith('/t/t1/connections')
  })

  it('管理员在空状态下仍可见「API配置」入口', async () => {
    tenantAdmin.value = { user_id: 'u1', phone: '', username: 'admin', role: 'tenant_admin' }
    routeParams.value = { tenant_id: 't1' }
    listSubagentsMock.mockResolvedValue({ success: true, data: [] })

    const wrapper = mount(MyDigitalEmployees, {
      global: { provide: { toggleSidebar: () => {} } },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('暂无可用的数字员工')
    const connBtn = wrapper.findAll('button').find(b => b.text() === 'API配置')
    expect(connBtn).toBeTruthy()
  })

  it('显示名优先使用 display_name，回退到 instance_name，再回退到 name', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'a1', name: 'name-a', display_name: '显示名A', description: 'desc', instance_name: '实例名A' },
        { agent_id: 'a2', name: 'name-b', instance_name: '实例名B', description: 'desc' },
        { agent_id: 'a3', name: 'name-c', description: 'desc' },
      ],
    })

    const wrapper = mount(MyDigitalEmployees, {
      global: {
        provide: { toggleSidebar: () => {} },
      },
    })

    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('显示名A')    // a1 用 display_name
    expect(text).toContain('实例名B')    // a2 用 instance_name（无 display_name）
    expect(text).toContain('name-c')     // a3 用 name
    // 不应出现 a1/a2 的 name 字段
    expect(text).not.toContain('name-a')
    expect(text).not.toContain('name-b')
  })
})

describe('MyDigitalEmployees 工作台入口（企业微信Agent / 微信Agent）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    listSubagentsMock.mockReset()
    tenantIsLoggedIn.value = false
    tenantAdmin.value = null
    hiddenMenus.value = new Set()
    routePath.value = '/'
    routeParams.value = {}
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [{ agent_id: 'agent-1', name: '智能体A', description: 'desc' }],
    })
  })

  function mountPage() {
    return mount(MyDigitalEmployees, {
      global: { provide: { toggleSidebar: () => {} } },
    })
  }

  it('两张工作台卡片渲染在数字员工之后，名称沿用侧边栏文案', async () => {
    listSubagentsMock.mockResolvedValue({
      success: true,
      data: [
        { agent_id: 'agent-1', name: '智能体A', description: 'desc' },
        { agent_id: 'agent-2', name: '智能体B', description: 'desc' },
        { agent_id: 'weixin-marketing', name: '微信营销智能体', description: '旧入口' },
        { agent_id: 'weixin-copy', subagent_type: 'weixin-marketing', name: '旧微信运营副本', type: 'tenant_instance' },
      ],
    })

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.findAll('[data-testid]').map(el => el.attributes('data-testid'))).toEqual([
      'agent-card',
      'agent-card',
      'workspace-card',
      'workspace-card',
    ])
    const cards = wrapper.findAll('[data-testid="workspace-card"]')
    expect(cards[0].text()).toContain('企业微信Agent')
    expect(cards[1].text()).toContain('微信 Agent')
    expect(wrapper.text()).not.toContain('微信营销智能体')
    expect(wrapper.text()).not.toContain('旧微信运营副本')
  })

  it('点击卡片或「进入」跳转到各自的命名路由，不进聊天框', async () => {
    routePath.value = '/t/t1/my-agents'
    routeParams.value = { tenant_id: 't1' }

    const wrapper = mountPage()
    await flushPromises()

    const cards = wrapper.findAll('[data-testid="workspace-card"]')
    await cards[0].trigger('click')
    await cards[1].trigger('click')
    // 按钮自身 @click.stop：只触发一次跳转，不与卡片点击重复
    await cards[1].find('button').trigger('click')

    expect(routerPush.mock.calls).toEqual([
      [{ name: 'tenant-wecom-agent', params: { tenant_id: 't1' } }],
      [{ name: 'tenant-weixin-agent', params: { tenant_id: 't1' } }],
      [{ name: 'tenant-weixin-agent', params: { tenant_id: 't1' } }],
    ])
  })

  it('管理员视角下卡片也只有「进入」一个按钮，没有「定制」「删除」', async () => {
    tenantAdmin.value = { user_id: 'u1', phone: '', username: 'admin', role: 'tenant_admin' }
    routePath.value = '/t/t1/my-agents'
    routeParams.value = { tenant_id: 't1' }

    const wrapper = mountPage()
    await flushPromises()

    // 同页的数字员工卡片对管理员是「立即使用 + 定制」双按钮，工作台卡片不受影响
    expect(wrapper.findAll('[data-testid="agent-card"] button').length).toBe(2)

    const card = wrapper.find('[data-testid="workspace-card"]')
    const buttons = card.findAll('button')
    expect(buttons.length).toBe(1)
    expect(buttons[0].text()).toBe('进入')
    expect(card.text()).not.toContain('定制')
    expect(card.text()).not.toContain('删除')
  })

  it('侧边栏隐藏了对应菜单时，不显示该工作台入口', async () => {
    hiddenMenus.value = new Set(['wecom_agent'])

    const wrapper = mountPage()
    await flushPromises()

    const cards = wrapper.findAll('[data-testid="workspace-card"]')
    expect(cards.length).toBe(1)
    expect(cards[0].text()).toContain('微信 Agent')
  })
})
