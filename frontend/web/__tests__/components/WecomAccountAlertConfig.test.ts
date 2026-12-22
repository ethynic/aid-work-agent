/**
 * WecomAccountAlertConfig 组件测试（企微账号掉线推送配置弹框，设计 §9.3 2026-12-22）
 *
 * 覆盖：按当前配置回显、保存提交 null/规则 ID、管理员新建入口与非管理员提示、
 * 新建流程「建规则 → 登记目标 → 重新拉取 → 自动选中」、第二步失败不提交配置、
 * 发送测试消息与限流提示。
 *
 * Mock 范式参考 WecomProxyTasks.workbench.test.ts（hoisted 模块替换）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import WecomAccountAlertConfig from '@/components/wecomConversation/WecomAccountAlertConfig.vue'
import type { ProxyAccountAlert } from '@/api/wecomProxy'

const proxyApi = vi.hoisted(() => ({ setProxyAccountAlert: vi.fn() }))
const notificationsApi = vi.hoisted(() => ({
  taskRules: vi.fn(), createRule: vi.fn(), registerTenantTarget: vi.fn(), tenantTest: vi.fn(), deleteRule: vi.fn(),
}))
const adminState = vi.hoisted(() => ({ admin: null as { role: string } | null }))

vi.mock('@/api/wecomProxy', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...proxyApi,
}))
vi.mock('@/api/notifications', () => ({ notificationsAPI: notificationsApi }))
vi.mock('@/composables/useTenantAuth', () => ({
  useTenantAuth: () => ({ admin: { value: adminState.admin }, isLoggedIn: { value: true }, logout: vi.fn() }),
}))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  // 组件渲染 RouterLink（非管理员规则页链接）；用 stub 锚元素便于断言跳转目标
  return {
    RouterLink: { name: 'RouterLinkStub', props: ['to'], template: '<a class="router-link-stub" :data-to="JSON.stringify(to)"><slot /></a>' },
    useRoute: () => reactive({ params: { tenant_id: 't1' } }),
    useRouter: () => ({ push: vi.fn() }),
  }
})

function alertFixture(overrides: Partial<ProxyAccountAlert> = {}): ProxyAccountAlert {
  return {
    device_id: 'device-a', wecom_account_id: 'account-a',
    notification_rule_id: null, rule: null, alerted_at: null, alerted_reason: null,
    ...overrides,
  }
}

function ruleFixture(ruleId: string, providers: string[] = ['feishu_bot']) {
  return {
    rule_id: ruleId, name: `配置 ${ruleId}`, conditions: {},
    targets: providers.map((provider, index) => ({
      target_id: `tg-${ruleId}-${index}`, installation_ref: `inst-${index}`, binding_version: 1,
      state: 'active' as const, enabled_since: null, channel: provider === 'smtp' ? 'email' : 'im_webhook', provider,
    })),
  }
}

let wrapper: VueWrapper | null = null

async function mountConfig(currentAlert: ProxyAccountAlert | null = null, taskId = 7) {
  wrapper = mount(WecomAccountAlertConfig, {
    props: {
      modelValue: true, taskId, deviceName: '办公室 Runtime', accountText: '工作企微', currentAlert,
    },
    global: { stubs: { Teleport: true } },
  })
  await flushPromises()
  return wrapper
}

function selectElement(w: VueWrapper) {
  return w.get('select[data-testid="alert-rule-select"]').element as HTMLSelectElement
}

async function submitCreateForm(page: VueWrapper, provider = 'feishu_bot', value = 'https://example.com/hook') {
  await page.get('[data-testid="alert-open-create"]').trigger('click')
  const name = page.get('#wecom-alert-rule-name')
  await name.setValue('运营群掉线通知')
  await page.get('select#wecom-alert-provider').setValue(provider)
  await page.get('#wecom-alert-config-value').setValue(value)
  await page.get('[data-testid="alert-create-submit"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  adminState.admin = { role: 'tenant_admin' }
  notificationsApi.taskRules.mockResolvedValue({ rules: [] })
  notificationsApi.deleteRule.mockResolvedValue({ rule_id: 'x', revoked_targets: 0 })
  proxyApi.setProxyAccountAlert.mockResolvedValue({ account_alert: alertFixture() })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('WecomAccountAlertConfig 弹框', () => {
  it('打开时按当前配置回显所选规则与渠道', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1', ['feishu_bot', 'smtp'])] })
    const page = await mountConfig(alertFixture({
      notification_rule_id: 'rule-1',
      rule: { rule_id: 'rule-1', name: '配置 rule-1', targets: [] },
    }))
    expect(notificationsApi.taskRules).toHaveBeenCalledWith('wecom.account_alert')
    expect((page.get('input[data-testid="alert-mode-rule"]').element as HTMLInputElement).checked).toBe(true)
    expect(selectElement(page).value).toBe('rule-1')
    expect(page.text()).toContain('配置 rule-1 · 飞书群机器人、邮件')
  })

  it('已存规则不在可用清单时按未配置回显', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1')] })
    const page = await mountConfig(alertFixture({
      notification_rule_id: 'rule-stale',
      rule: null,
    }))
    expect((page.get('input[data-testid="alert-mode-none"]').element as HTMLInputElement).checked).toBe(true)
    // 回落为「不推送」后不展示配置下拉
    expect(page.find('select[data-testid="alert-rule-select"]').exists()).toBe(false)
  })

  it('选择「不推送」保存时提交 null 并回传更新后的配置', async () => {
    const savedAlert = alertFixture()
    proxyApi.setProxyAccountAlert.mockResolvedValue({ account_alert: savedAlert })
    const page = await mountConfig(alertFixture({ notification_rule_id: 'rule-1', rule: { rule_id: 'rule-1', name: '旧配置', targets: [] } }))
    await page.get('input[data-testid="alert-mode-none"]').setValue()
    await page.get('[data-testid="alert-save"]').trigger('click')
    await flushPromises()
    expect(proxyApi.setProxyAccountAlert).toHaveBeenCalledExactlyOnceWith(7, null)
    expect(page.emitted('saved')?.[0]).toEqual([savedAlert])
    const closeEvents = page.emitted('update:modelValue')
    expect(closeEvents?.[closeEvents.length - 1]).toEqual([false])
  })

  it('选择某配置保存时提交其规则 ID', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1'), ruleFixture('rule-2', ['wecom_bot'])] })
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await page.get('select[data-testid="alert-rule-select"]').setValue('rule-2')
    await page.get('[data-testid="alert-save"]').trigger('click')
    await flushPromises()
    expect(proxyApi.setProxyAccountAlert).toHaveBeenCalledExactlyOnceWith(7, 'rule-2')
  })

  it('管理员没有可选配置时看到新建入口', async () => {
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    expect(page.get('[data-testid="alert-no-rules"]').text()).toContain('还没有可用的群消息配置')
    expect(page.find('[data-testid="alert-open-create"]').exists()).toBe(true)
    expect(page.find('.router-link-stub').exists()).toBe(false)
  })

  it('管理员清单非空时同样提供新建群消息配置入口', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1')] })
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    expect(page.find('[data-testid="alert-no-rules"]').exists()).toBe(false)
    expect(page.find('[data-testid="alert-open-create"]').exists()).toBe(true)
  })

  it('非管理员没有任何可选配置时看到联系管理员提示与规则页链接，没有新建入口', async () => {
    adminState.admin = { role: 'user' }
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    expect(page.get('[data-testid="alert-no-rules"]').text()).toContain('请联系租户管理员')
    expect(page.find('[data-testid="alert-open-create"]').exists()).toBe(false)
    const link = page.get('.router-link-stub')
    expect(JSON.parse(link.attributes('data-to')!)).toEqual({ name: 'tenant-notification-rules', params: { tenant_id: 't1' } })
    expect(link.text()).toContain('通知规则')
  })

  it('非管理员有可选配置时也没有发送测试按钮', async () => {
    adminState.admin = { role: 'user' }
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1')] })
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await page.get('select[data-testid="alert-rule-select"]').setValue('rule-1')
    expect(page.find('[data-testid="alert-no-rules"]').exists()).toBe(false)
    expect(page.find('[data-testid="alert-open-create"]').exists()).toBe(false)
    expect(page.find('[data-testid="alert-send-test"]').exists()).toBe(false)
  })

  it('新建流程按「建规则 → 登记目标 → 重新拉取 → 自动选中」执行', async () => {
    notificationsApi.taskRules
      .mockResolvedValueOnce({ rules: [] })
      .mockResolvedValueOnce({ rules: [ruleFixture('rule-new')] })
    notificationsApi.createRule.mockResolvedValue({ rule: { rule_id: 'rule-new' } })
    notificationsApi.registerTenantTarget.mockResolvedValue({ target_id: 'tg-new', binding_version: 1 })
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await submitCreateForm(page)
    expect(notificationsApi.createRule).toHaveBeenCalledWith({
      event_type: 'wecom.account_alert', name: '运营群掉线通知',
      conditions: {}, recipient_mode: 'task_owner', enabled: true,
    })
    expect(notificationsApi.registerTenantTarget).toHaveBeenCalledWith({
      channel: 'im_webhook', provider: 'feishu_bot',
      configuration: { webhook_url: 'https://example.com/hook' }, rule_id: 'rule-new',
    })
    expect(notificationsApi.createRule.mock.invocationCallOrder[0])
      .toBeLessThan(notificationsApi.registerTenantTarget.mock.invocationCallOrder[0]!)
    expect(notificationsApi.registerTenantTarget.mock.invocationCallOrder[0])
      .toBeLessThan(notificationsApi.taskRules.mock.invocationCallOrder[1]!)
    expect((page.get('input[data-testid="alert-mode-rule"]').element as HTMLInputElement).checked).toBe(true)
    expect(selectElement(page).value).toBe('rule-new')
    expect(page.find('[data-testid="alert-create-form"]').exists()).toBe(false)
  })

  it('登记目标失败时在表单内显示错误且不提交配置', async () => {
    notificationsApi.createRule.mockResolvedValue({ rule: { rule_id: 'rule-new' } })
    notificationsApi.registerTenantTarget.mockRejectedValue(new Error('目标登记失败'))
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await submitCreateForm(page)
    expect(page.get('[data-testid="alert-create-error"]').text()).toBe('目标登记失败')
    expect(proxyApi.setProxyAccountAlert).not.toHaveBeenCalled()
    // 建好的规则不自动选中（重新拉取清单里没有它）
    expect(selectElement(page).value).toBe('')
  })

  it('登记目标失败时删除刚建的规则，重试不累积孤儿规则', async () => {
    notificationsApi.createRule.mockResolvedValue({ rule: { rule_id: 'rule-new' } })
    notificationsApi.registerTenantTarget.mockRejectedValue(new Error('地址不合法：需为 https 的官方渠道域名'))
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await submitCreateForm(page)
    expect(notificationsApi.deleteRule).toHaveBeenCalledWith('rule-new')
    // 表单内显示的是登记失败的原始错误，删除失败不覆盖
    expect(page.get('[data-testid="alert-create-error"]').text()).toBe('地址不合法：需为 https 的官方渠道域名')
    expect(notificationsApi.createRule.mock.invocationCallOrder[0])
      .toBeLessThan(notificationsApi.deleteRule.mock.invocationCallOrder[0]!)
  })

  it('发送测试消息调用测试接口并提示已发送', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1')] })
    notificationsApi.tenantTest.mockResolvedValue({ notification_ref: 'ref-1' })
    const page = await mountConfig(alertFixture({
      notification_rule_id: 'rule-1', rule: { rule_id: 'rule-1', name: '配置 rule-1', targets: [] },
    }))
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await page.get('select[data-testid="alert-rule-select"]').setValue('rule-1')
    await page.get('[data-testid="alert-send-test"]').trigger('click')
    await flushPromises()
    expect(notificationsApi.tenantTest).toHaveBeenCalledExactlyOnceWith({ target_id: 'tg-rule-1-0', binding_version: 1 })
    expect(page.get('[data-testid="alert-test-result"]').text()).toContain('测试消息已发送')
  })

  it('发送测试被限流时按返回信息提示', async () => {
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1', ['smtp'])] })
    notificationsApi.tenantTest.mockRejectedValue(new Error('发送过于频繁，请 1 分钟后再试'))
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await page.get('select[data-testid="alert-rule-select"]').setValue('rule-1')
    await page.get('[data-testid="alert-send-test"]').trigger('click')
    await flushPromises()
    expect(page.get('[data-testid="alert-test-result"]').text()).toContain('发送过于频繁')
  })

  it('保存失败时保留弹框并显示错误', async () => {
    proxyApi.setProxyAccountAlert.mockRejectedValue(new Error('所选群消息配置不可用，请重新选择'))
    notificationsApi.taskRules.mockResolvedValue({ rules: [ruleFixture('rule-1')] })
    const page = await mountConfig()
    await page.get('input[data-testid="alert-mode-rule"]').setValue()
    await page.get('select[data-testid="alert-rule-select"]').setValue('rule-1')
    await page.get('[data-testid="alert-save"]').trigger('click')
    await flushPromises()
    expect(page.get('[data-testid="alert-save-error"]').text()).toBe('所选群消息配置不可用，请重新选择')
    expect(page.emitted('update:modelValue')).toBeUndefined()
  })
})
