import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { h, KeepAlive, nextTick, ref } from 'vue'
import WecomProxyTasks from '@/components/wecomConversation/WecomProxyTasks.vue'
import { WecomProxyApiError, type ProxyMonitorRetry, type ProxyRecoveryMode } from '@/api/wecomProxy'
import i18n, { loadLocaleMessages } from '@/i18n'

// 覆盖七个 API 封装函数，保留 proxyErrorText/WecomProxyApiError 真实实现
const proxyApi = vi.hoisted(() => ({
  listProxyTasks: vi.fn(), getProxyTask: vi.fn(), createProxyTask: vi.fn(),
  editProxyTask: vi.fn(), deleteProxyTask: vi.fn(), startProxyTask: vi.fn(), stopProxyTask: vi.fn(),
  recoverProxyTarget: vi.fn(), getProxyAccountAlert: vi.fn(), setProxyAccountAlert: vi.fn(),
}))
const conversationApi = vi.hoisted(() => ({ listDirectory: vi.fn() }))
const subagentApi = vi.hoisted(() => ({ listSubagents: vi.fn() }))
const notificationsApi = vi.hoisted(() => ({
  taskRules: vi.fn(), createRule: vi.fn(), registerTenantTarget: vi.fn(), tenantTest: vi.fn(),
}))
const routeState = vi.hoisted(() => ({ route: null as { query: Record<string, string> } | null }))
const authState = vi.hoisted(() => ({ admin: null as { user_id: string; role: string } | null }))
vi.mock('@/api/wecomProxy', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...proxyApi,
}))
vi.mock('@/api/notifications', () => ({ notificationsAPI: notificationsApi }))
vi.mock('@/api/wecomConversation', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...conversationApi,
}))
vi.mock('@/api/subagent', () => subagentApi)
vi.mock('@/composables/useTenantAuth', async () => {
  const { computed } = await import('vue')
  return { useTenantAuth: () => ({
    admin: computed(() => authState.admin), isLoggedIn: { value: true }, logout: vi.fn(),
  }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  routeState.route = reactive({ query: {} })
  return { useRoute: () => routeState.route, useRouter: () => ({ push: vi.fn() }) }
})

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

const taskBase = {
  id: 7, tenant_id: 't1', user_id: 'u1', profile_id: 'main', instance_id: null,
  device_id: 'device-a', wecom_account_id: 'account-a', self_user_id: 'account-a',
  title: '售前群代理', agent_id: 'agent-a', instruction: '有咨询就回答',
  stop_requested: false, revision: 1, created_at: '2026-11-07T09:00:00Z',
  updated_at: '2026-11-08T09:00:00Z', deleted_at: null,
}
const stoppedTask = { ...taskBase, status: 'stopped', active_target_count: 2 }
const runningTask = { ...taskBase, id: 8, title: '运行中的任务', status: 'running', active_target_count: 1 }
const deletedTask = { ...taskBase, id: 9, title: '已删除任务', status: 'deleted', active_target_count: 0,
  deleted_at: '2026-11-08T08:00:00Z' }

const creditRetry: ProxyMonitorRetry = {
  reason: 'submit_rejected:CREDIT_BLOCKED', category: 'permission', attempt: 1,
  scope: 'task', next_retry_at: '2026-12-03T09:00:00+00:00',
}
const cursorRetry: ProxyMonitorRetry = {
  reason: 'CURSOR_STALE', category: 'cursor_invalid', attempt: 2,
  scope: 'session', next_retry_at: null,
}

function haltedTarget(taskId: number, retry: ProxyMonitorRetry, actions: ProxyRecoveryMode[]) {
  return {
    id: 13, task_id: taskId, status: 'halted', session: 'ws1.acc.R%3Aone', conversation_name: '售前群',
    halted_reason: retry.reason, monitor_retry: retry, recovery_actions: actions,
  }
}


let wrapper: VueWrapper | null = null

async function mountPage() {
  wrapper = mount(WecomProxyTasks, {
    global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } },
  })
  await flushPromises()
  return wrapper
}

function dialogs() {
  return [...document.body.querySelectorAll('[role="dialog"]')]
}

beforeEach(() => {
  vi.clearAllMocks()
  authState.admin = null
  routeState.route!.query = {}
  proxyApi.listProxyTasks.mockResolvedValue({ tasks: [stoppedTask, runningTask] })
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [] } })
  proxyApi.createProxyTask.mockResolvedValue({ task: stoppedTask })
  proxyApi.editProxyTask.mockResolvedValue({ task: stoppedTask })
  proxyApi.startProxyTask.mockResolvedValue({ task: runningTask })
  proxyApi.recoverProxyTarget.mockResolvedValue({ target: {} })
  proxyApi.stopProxyTask.mockResolvedValue({ task: stoppedTask })
  proxyApi.deleteProxyTask.mockResolvedValue({ task: deletedTask })
  proxyApi.getProxyAccountAlert.mockResolvedValue({ account_alert: null })
  notificationsApi.taskRules.mockResolvedValue({
    rules: [{ rule_id: 'rule-1', name: '掉线群通知', conditions: {}, targets: [
      { target_id: 'tg1', installation_ref: 'i1', binding_version: 1, state: 'active' as const, enabled_since: null,
        channel: 'im_webhook', provider: 'feishu_bot' },
    ] }],
  })
  conversationApi.listDirectory.mockResolvedValue({
    device_id: 'device-a', self_user_id: 'account-a', source_generation: 'gen-a',
    conversations: [
      { session: 'ws1.acc.R%3Aone', name: '售前群', kind: 'group', peer_platform: 'wecom', added: true },
      { session: 'ws1.acc.S%3Atwo', name: '未登记单聊', kind: 'single', peer_platform: 'wechat', added: false },
    ],
    next_cursor: null,
  })
  subagentApi.listSubagents.mockResolvedValue({ success: true, data: [
    { agent_id: 'agent-a', name: '售前智能体', description: '', type: 'builtin' },
  ] })
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  i18n.global.locale.value = 'zh-CN'
})

it('历史发送故障从普通启动入口恢复，无需手动核对或补发', async () => {
  routeState.route!.query = { task: '7' }
  const halted = { id: 13, tenant_id: 't1', user_id: 'u1', task_id: 7,
    session: 'ws1.acc.R%3Aone', web_session_id: 'wecom_proxy_x',
    source_generation: 'g1', wb1_cursor: 'wb1.x', baseline_origin: 'initial',
    processed_position: 266, latest_seen_msg_id: 269, idle_read_count: 0,
    status: 'halted', startable: true, halted_reason: 'zero_send_retry_exhausted', halted_at: '',
    created_at: '', updated_at: '' }
  const failed = { id: 15, task_id: 7, session: halted.session, batch_end_msg_id: 269,
    agent_id: 'agent-a', web_session_id: 'wecom_proxy_x', runner_id: 'runner-x',
    status: 'failed', end_json: null, cli_error: 'zero_send_retry_exhausted',
    retry_count: 1, credit_cost: 0, created_at: '', updated_at: '', started_at: null, finished_at: null }
  proxyApi.getProxyTask.mockResolvedValueOnce({ task: { ...stoppedTask, targets: [halted], batches: [failed] } })
    .mockResolvedValue({ task: { ...stoppedTask, targets: [{ ...halted, status: 'active' }], batches: [failed] } })
  proxyApi.startProxyTask.mockRejectedValueOnce(new WecomProxyApiError('设备离线', 'DEVICE_OFFLINE', 409))
  await mountPage()
  expect(wrapper!.find('[data-testid="probe-target-13"]').exists()).toBe(false)
  expect(wrapper!.find('[data-testid="rebaseline-target-13"]').exists()).toBe(false)
  await wrapper!.find('button[aria-label="启动"]').trigger('click')
  await flushPromises()
  expect(proxyApi.recoverProxyTarget).not.toHaveBeenCalled()
  expect(proxyApi.startProxyTask).toHaveBeenCalledWith(7)
  expect(wrapper!.text()).toContain('设备离线')
})

it('其他停住原因不提供恢复操作', async () => {
  routeState.route!.query = { task: '7' }
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [{
    id: 13, tenant_id: 't1', user_id: 'u1', task_id: 7, session: 'ws1.acc.R%3Aone',
    status: 'halted', halted_reason: 'UI_CHANGED', processed_position: 266,
    latest_seen_msg_id: 269, wb1_cursor: 'wb1.x', web_session_id: 'wecom_proxy_x',
    source_generation: 'g1', baseline_origin: 'initial', idle_read_count: 0,
    halted_at: '', created_at: '', updated_at: '',
  }], batches: [] } })
  await mountPage()
  expect(wrapper!.find('[data-testid="probe-target-13"]').exists()).toBe(false)
  expect(wrapper!.find('[data-testid="rebaseline-target-13"]').exists()).toBe(false)
})

it('列表只为运行中的等待任务显示权限原因和恢复徽标', async () => {
  proxyApi.listProxyTasks.mockResolvedValue({ tasks: [
    { ...runningTask, monitor_retry: creditRetry },
    { ...stoppedTask, monitor_retry: creditRetry },
  ] })
  const page = await mountPage()
  const [running, stopped] = page.findAll('tbody tr')
  expect(running!.text()).toContain('异常等待自动恢复')
  expect(running!.get('[data-testid="task-recovery-reason"]').text()).toBe('租户积分余额不足')
  expect(stopped!.text()).toContain('已停止')
  expect(stopped!.find('[data-testid="task-recovery-reason"]').exists()).toBe(false)
})

it('权限暂停只提供立即检测，提交一次并刷新本地化的下次检测状态', async () => {
  routeState.route!.query = { task: '8' }
  const task = { ...runningTask, targets: [haltedTarget(8, creditRetry, ['probe'])], batches: [] }
  proxyApi.getProxyTask.mockResolvedValue({ task })
  const submitting = deferred<{ target: unknown }>()
  proxyApi.recoverProxyTarget.mockReturnValueOnce(submitting.promise)
  const page = await mountPage()
  expect(page.text()).toContain('请在后台充值或联系租户管理员')
  const initialTime = new Date(creditRetry.next_retry_at!).toLocaleString('zh-CN')
  expect(page.get('[data-testid="target-next-probe"]').text()).toBe('下次自动检测 ' + initialTime)
  expect(page.find('[data-testid="rebaseline-target-13"]').exists()).toBe(false)

  const button = page.get('[data-testid="probe-target-13"]')
  const first = button.trigger('click')
  void button.trigger('click')
  await first
  expect(proxyApi.recoverProxyTarget).toHaveBeenCalledExactlyOnceWith(8, 13, 'probe')
  expect(button.attributes('disabled')).toBeDefined()

  const ready = { ...creditRetry, next_retry_at: null }
  const target = haltedTarget(8, ready, ['probe'])
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...task, targets: [target] } })
  submitting.resolve({ target })
  await flushPromises()
  expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(2)
  expect(proxyApi.listProxyTasks).toHaveBeenCalledTimes(2)
  expect(page.get('[data-testid="target-next-probe"]').text()).toBe('等待下一轮自动检测。')
  expect(page.get('[data-testid="probe-target-13"]').attributes('disabled')).toBeUndefined()
})

it('立即检测错误显示本地化状态并允许重试', async () => {
  routeState.route!.query = { task: '8' }
  const task = { ...runningTask, targets: [haltedTarget(8, creditRetry, ['probe'])], batches: [] }
  proxyApi.getProxyTask.mockResolvedValue({ task })
  proxyApi.recoverProxyTarget.mockRejectedValueOnce(new WecomProxyApiError('raw server detail', 'PROXY_STATE_CONFLICT', 409))
  const page = await mountPage()
  const button = page.get('[data-testid="probe-target-13"]')
  await button.trigger('click')
  await flushPromises()
  expect(page.get('[role="alert"]').text()).toBe('任务当前状态不允许该操作')
  expect(button.attributes('disabled')).toBeUndefined()
  await button.trigger('click')
  await flushPromises()
  expect(proxyApi.recoverProxyTarget).toHaveBeenCalledTimes(2)
  expect(page.find('[role="alert"]').exists()).toBe(false)
})

it('已停止的任务只展示服务端给出的从最新恢复，确认提示跳过旧未读消息', async () => {
  routeState.route!.query = { task: '7' }
  const task = { ...stoppedTask, stop_requested: true,
    targets: [haltedTarget(7, cursorRetry, ['rebaseline'])], batches: [] }
  proxyApi.getProxyTask.mockResolvedValue({ task })
  const page = await mountPage()
  expect(page.text()).toContain('启动任务后继续自动检测。')
  expect(page.find('[data-testid="probe-target-13"]').exists()).toBe(false)
  const button = page.get('[data-testid="rebaseline-target-13"]')
  await button.trigger('click')
  expect(document.body.querySelector('[data-testid="confirm-message"]')!.textContent)
    .toContain('旧位置到最新位置之间的未读消息将被跳过')
  const cancel = [...dialogs()[0]!.querySelectorAll('button')].find(item => item.textContent === '取消')!
  cancel.click()
  await nextTick()
  expect(proxyApi.recoverProxyTarget).not.toHaveBeenCalled()

  await button.trigger('click')
  const confirm = [...dialogs()[0]!.querySelectorAll('button')].find(item => item.textContent === '确认')!
  confirm.click()
  confirm.click()
  await flushPromises()
  expect(proxyApi.recoverProxyTarget).toHaveBeenCalledExactlyOnceWith(7, 13, 'rebaseline')
})

it('切换详情后不会把前一会话恢复失败显示到当前任务', async () => {
  routeState.route!.query = { task: '8' }
  const task = { ...runningTask, targets: [haltedTarget(8, cursorRetry, ['probe', 'rebaseline'])], batches: [] }
  proxyApi.getProxyTask.mockResolvedValueOnce({ task })
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [] } })
  const submitting = deferred<{ target: unknown }>()
  proxyApi.recoverProxyTarget.mockReturnValueOnce(submitting.promise)
  const page = await mountPage()
  await page.get('[data-testid="probe-target-13"]').trigger('click')
  routeState.route!.query = { task: '7' }
  await flushPromises()
  submitting.reject(new Error('上一个任务恢复失败'))
  await flushPromises()
  expect(page.get('[data-testid="detail-title"]').text()).toBe(stoppedTask.title)
  expect(page.find('[role="alert"]').exists()).toBe(false)
})

it('未知原因仍提供英文状态、排障路径和错误码', async () => {
  await loadLocaleMessages('en')
  i18n.global.locale.value = 'en'
  routeState.route!.query = { task: '8' }
  const retry: ProxyMonitorRetry = { ...cursorRetry, reason: 'NEW_READ_ERROR_DETAIL', category: 'client_env' }
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...runningTask, targets: [haltedTarget(8, retry, [])], batches: [] } })
  const page = await mountPage()
  expect(page.text()).toContain('Waiting for Auto-Recovery')
  expect(page.text()).toContain("This conversation can't be read right now")
  expect(page.text()).toContain('share error code NEW_READ_ERROR_DETAIL with your admin')
  expect(page.find('[data-testid="probe-target-13"]').exists()).toBe(false)
  expect(page.find('[data-testid="rebaseline-target-13"]').exists()).toBe(false)
})

it('详情显示服务端核定的发送结果，并保留无需回复的业务原因', async () => {
  routeState.route!.query = { task: '8' }
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...runningTask, targets: [], batches: [{
    id: 14, task_id: 8, session: 'ws1.acc.R%3Aone', status: 'succeeded', retry_count: 0,
    send_results: [{ invocation_id: 'i1', status: 'sent', text: '已核对邮件' },
      { invocation_id: 'i2', status: 'not_sent', text: '第二条候选回复' }],
    end_json: { replies: [], unanswered: [{ msg_id: 42, reason: '重复问题' },
      { msg_id: 43, reason: 'send_unknown', cli_error: { invocation_id: 'i1' } }],
      send_results: [{ invocation_id: 'untrusted', status: 'sent', text: '模型自报正文' }] },
  }] } })
  await mountPage()
  const text = wrapper!.text()
  for (const part of ['已发送', '已核对邮件', '未发送', '第二条候选回复', '消息 #42：重复问题']) {
    expect(text).toContain(part)
  }
  for (const part of ['模型自报正文', '#43', '结果未知', '待对账']) expect(text).not.toContain(part)
})

it('旧成功批保留多条历史正文，逐条缺少核定记录时不标已发送', async () => {
  routeState.route!.query = { task: '7' }
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [{
    id: 16, task_id: 7, session: 'ws1.acc.R%3Aone', status: 'succeeded', retry_count: 0,
    send_results: [], end_json: { replies: [{ text: '历史正文甲' }, { text: '历史正文乙' }] },
  }] } })
  await mountPage()
  expect(wrapper!.text()).toContain('历史正文甲')
  expect(wrapper!.text()).toContain('历史正文乙')
  expect(wrapper!.text()).not.toContain('已发送')
})

it.each([
  { explicit: false, secondSend: false, paired: 0, sent: 1 },
  { explicit: true, secondSend: false, paired: 1, sent: 1 },
  { explicit: true, secondSend: true, paired: 1, sent: 2 },
])('相同正文按原回执一对一展示（$explicit/$secondSend）', async ({ explicit, secondSend, paired, sent }) => {
  routeState.route!.query = { task: '7' }
  const send_results = [{ invocation_id: 'send-1', receipt_id: 'r1', status: 'sent', text: '好的' }]
  if (secondSend) send_results.push({ invocation_id: 'send-2', receipt_id: 'r2', status: 'sent', text: '好的' })
  proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [{
    id: 17, task_id: 7, session: 'ws1.acc.R%3Aone', status: 'succeeded', retry_count: 0,
    send_results, end_json: { replies: [
      { text: '好的', inbound_msg_ids: [41], ...(explicit ? { receipt_id: 'r1' } : {}) },
      { text: '好的', inbound_msg_ids: [42], ...(explicit ? { receipt_id: 'unrelated' } : {}) },
    ] },
  }] } })
  await mountPage()
  expect(wrapper!.findAll('[data-testid="batch-reply"]')).toHaveLength(paired)
  expect(wrapper!.text().match(/已发送/g)).toHaveLength(sent)
  expect(wrapper!.text()).not.toContain('消息 #42')
})

describe('企微代理任务页', () => {
  it('列表显示任务标识；运行中禁编辑并说明原因', async () => {
    await mountPage()
    const rows = wrapper!.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('已停止')
    expect(rows[0]!.text()).toContain('售前群代理')
    expect(rows[0]!.text()).toContain('售前智能体')
    expect(rows[1]!.text()).toContain('运行中')
    const runningEdit = rows[1]!.findAll('button').find(button => button.text() === '编辑')!
    expect(runningEdit.attributes('disabled')).toBeDefined()
    expect(runningEdit.attributes('title')).toBe('运行中不可编辑，请先停止')
    expect(rows[1]!.findAll('button').map(button => button.text())).toContain('停止')
    const stoppedDelete = rows[0]!.findAll('button').find(button => button.text() === '删除')
    expect(stoppedDelete).toBeDefined()
  })

  it('勾选显示已删除任务后按 includeDeleted 只读查看，已删除行只有详情', async () => {
    await mountPage()
    proxyApi.listProxyTasks.mockResolvedValue({ tasks: [stoppedTask, runningTask, deletedTask] })
    await wrapper!.find('[data-testid="include-deleted"]').setValue()
    await flushPromises()
    expect(proxyApi.listProxyTasks).toHaveBeenLastCalledWith({ includeDeleted: true, limit: 50, offset: 0 })
    const rows = wrapper!.findAll('tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[2]!.text()).toContain('已删除')
    expect(rows[2]!.findAll('button').map(button => button.text())).toEqual(['详情'])
  })

  it.each([false, true])('创建向导校验必填和登记会话，首次发送选项启用=%s', async (opening) => {
    const pending = deferred<{ task: typeof stoppedTask }>()
    proxyApi.createProxyTask.mockReturnValueOnce(pending.promise)
    await mountPage()
    await wrapper!.find('[data-testid="create-proxy"]').trigger('click')
    await flushPromises()
    expect(subagentApi.listSubagents).toHaveBeenCalled()
    let dialog = dialogs().find(item => item.textContent!.includes('任务标题'))!

    // 缺会话与智能体时先本地校验，不发起请求
    ;(dialog.querySelector('input[aria-label="任务标题"]') as HTMLInputElement).value = '售前群代理'
    ;(dialog.querySelector('input[aria-label="任务标题"]') as HTMLInputElement).dispatchEvent(new Event('input', { bubbles: true }))
    ;(dialog.querySelector('textarea[aria-label="任务指令"]') as HTMLTextAreaElement).value = '有客户咨询就用一句话回答'
    ;(dialog.querySelector('textarea[aria-label="任务指令"]') as HTMLTextAreaElement).dispatchEvent(new Event('input', { bubbles: true }))
    ;[...dialog.querySelectorAll('button')].find(button => button.textContent === '创建任务')!.click()
    await flushPromises()
    expect(proxyApi.createProxyTask).not.toHaveBeenCalled()
    expect(dialog.textContent).toContain('请至少选择 1 个监控会话')

    // 会话目录：未登记会话禁选
    ;[...dialog.querySelectorAll('button')].find(button => button.textContent === '从本地目录选择会话')!.click()
    await flushPromises()
    const picker = dialogs().find(item => item.textContent!.includes('仅已登记会话'))!
    expect((picker.querySelector('input[aria-label="选择未登记单聊"]') as HTMLInputElement).disabled).toBe(true)
    ;(picker.querySelector('input[aria-label="选择售前群"]') as HTMLInputElement).click()
    await flushPromises()
    ;[...picker.querySelectorAll('button')].find(button => button.textContent === '完成选择')!.click()
    await flushPromises()

    const select = dialog.querySelector('select[aria-label="选择智能体"]') as HTMLSelectElement
    select.value = 'agent-a'
    select.dispatchEvent(new Event('change', { bubbles: true }))
    const openingToggle = [...dialog.querySelectorAll('label')].find(label =>
      label.textContent!.includes('首次执行时立即发送以下消息'))!.querySelector('input')!
    expect(openingToggle.checked).toBe(false)
    expect(dialog.querySelector('#proxy-task-opening-message')).toBeNull()
    const openingText = '  欢迎\n咨询  '
    if (opening) {
      openingToggle.click()
      await flushPromises()
      ;[...dialog.querySelectorAll('button')].find(button => button.textContent === '创建任务')!.click()
      await flushPromises()
      expect(proxyApi.createProxyTask).not.toHaveBeenCalled()
      expect(dialog.textContent).toContain('首次发送正文')
      const textarea = dialog.querySelector('#proxy-task-opening-message') as HTMLTextAreaElement
      textarea.value = openingText
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    }
    ;[...dialog.querySelectorAll('button')].find(button => button.textContent === '创建任务')!.click()
    await flushPromises()
    expect(proxyApi.createProxyTask).toHaveBeenCalledWith({
      title: '售前群代理', instruction: '有客户咨询就用一句话回答',
      agent_id: 'agent-a', sessions: ['ws1.acc.R%3Aone'],
      ...(opening ? { opening_message: openingText } : {}),
    })
    // 提交进行中如实说明后端正在执行 doctor＋标定真实检查
    expect(dialogs()[0]!.textContent).toContain('正在创建并执行设备与账号真实检查')

    pending.reject(new WecomProxyApiError('', 'PROXY_CLIENT_UPGRADE', 409))
    await flushPromises()
    expect(document.body.querySelector('[data-testid="form-error"]')!.textContent).toContain('客户端需升级')
  })

  it('停止确认说明当前批次结束才落已停止；确认后调用停止并刷新', async () => {
    await mountPage()
    await wrapper!.findAll('tbody tr')[1]!.findAll('button').find(button => button.text() === '停止')!.trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-testid="confirm-message"]')!.textContent).toContain('当前正在执行的批次将结束或进入等待')
    ;[...document.body.querySelectorAll('button')].find(button => button.textContent === '确认')!.click()
    await flushPromises()
    await flushPromises()
    expect(proxyApi.stopProxyTask).toHaveBeenCalledWith(8)
    expect(proxyApi.listProxyTasks).toHaveBeenCalledTimes(2)
  })

  it('软删除确认文案说明历史仍可只读查看，且仅已停止任务可删', async () => {
    await mountPage()
    await wrapper!.findAll('tbody tr')[0]!.findAll('button').find(button => button.text() === '删除')!.trigger('click')
    await flushPromises()
    const message = document.body.querySelector('[data-testid="confirm-message"]')!.textContent!
    expect(message).toContain('退出监控')
    expect(message).toContain('只读查看')
    expect(message).toContain('企微原聊天不受影响')
    ;[...document.body.querySelectorAll('button')].find(button => button.textContent === '确认')!.click()
    await flushPromises()
    expect(proxyApi.deleteProxyTask).toHaveBeenCalledWith(7)
  })

  it('详情按各条回复配对原文，诊断信息可复制且保留失败原因', async () => {
    routeState.route!.query = { task: '7' }
    const longReply = ['您好，两款都有货。', '', '颜色：蓝色、黑色', '尺码：39 至 44', '预计明天发货。',
      '支持七天无理由退货。', '有问题欢迎继续留言。'].join('\n')
    const endJson = { schema_version: 1, needs_reply: true, replies: [
      { inbound_msg_ids: [97, 99, '100', 100.5], text: longReply, receipt_id: 'rcpt-1',
        verification: 'local-record', verification_detail: { method: 'local-record', message_id: 110, source_generation: 'gen-a' } },
      null,
      { inbound_msg_ids: [100], text: '明天发货。' },
      { inbound_msg_ids: { length: 1 }, text: '请稍等。' },
    ], unanswered: [null, { msg_id: 98, reason: 'send_failed', cli_error: { code: 'SEND_TIMEOUT', invocation_id: 'inv-1' } }] }
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask,
      device_name: '办公室 Runtime', wecom_account_name: '工作企微', targets: [
      { id: 1, tenant_id: 't1', user_id: 'u1', task_id: 7, session: 'ws1.acc.R%3Aone', web_session_id: 'wecom_proxy_x',
        conversation_name: '售前群',
        source_generation: 'gen-a', wb1_cursor: 'wb1.cursor-value', baseline_origin: 'initial',
        processed_position: 100, latest_seen_msg_id: 110, idle_read_count: 3, status: 'active', halted_reason: null,
        halted_at: null, created_at: '', updated_at: '' },
      { id: 2, tenant_id: 't1', user_id: 'u1', task_id: 7, session: 'ws1.acc.R%3Ahalt', web_session_id: null,
        source_generation: 'gen-a', wb1_cursor: 'wb1.y', baseline_origin: 'edit_join_read',
        processed_position: 5, latest_seen_msg_id: 6, status: 'halted', halted_reason: '零发送重试再失败',
        halted_at: '', created_at: '', updated_at: '' },
    ], batches: [
      { id: 31, task_id: 7, session: 'ws1.acc.R%3Aone', batch_end_msg_id: 100, agent_id: 'agent-a',
        web_session_id: 'wecom_proxy_x', runner_id: 'runner-one', status: 'succeeded', retry_count: 0,
        conversation_name: '售前群', credit_cost: 0.42, end_json: endJson,
        inbound_messages: [
          { msg_id: 97, sender_name: '访客甲', text: '请问还有货吗？' },
          { msg_id: 100, sender_name: '访客乙', text: '什么时候发货？' },
        ],
        cli_error: null, created_at: '2026-11-08T09:00:00Z', updated_at: '', started_at: null, finished_at: '2026-11-08T09:05:00Z' },
      { id: 30, task_id: 7, session: 'ws1.acc.R%3Ahalt', batch_end_msg_id: 6, agent_id: 'agent-a',
        web_session_id: null, runner_id: 'runner-two', status: 'failed', retry_count: 1, end_json: null,
        credit_cost: 0.55,
        cli_error: 'CLI 发送超时', created_at: '2026-11-08T08:00:00Z', updated_at: '', started_at: null, finished_at: null },
    ] } })
    await mountPage()
    expect(proxyApi.getProxyTask).toHaveBeenCalledWith(7, { batchLimit: 50 })
    expect(wrapper!.find('[data-testid="detail-title"]').text()).toBe('售前群代理')
    // 普通用户视图不显示属主行
    expect(wrapper!.find('[data-testid="detail-owner"]').exists()).toBe(false)
    expect(wrapper!.text()).toContain('办公室 Runtime')
    expect(wrapper!.text()).toContain('工作企微')
    expect(wrapper!.text()).not.toContain('工作台 / 代理任务')
    expect(wrapper!.text()).not.toContain('修订号')
    expect(wrapper!.text()).not.toContain('ws1.')
    expect(wrapper!.text()).not.toContain('wb1.')
    expect(wrapper!.text()).toContain('未命名会话')
    expect(wrapper!.text()).toContain('零发送重试再失败')
    expect(wrapper!.text()).toContain('空闲检查次数')

    const okBatch = wrapper!.find('[data-testid="batch-31"]')
    const replies = okBatch.findAll('[data-testid="batch-reply"]')
    expect(replies).toHaveLength(3)
    const [first, second, third] = replies
    expect(first!.text()).toContain('访客甲')
    expect(first!.text()).toContain('请问还有货吗？')
    expect(first!.text()).toContain('消息 #99')
    expect(first!.text()).toContain('原消息内容未保存')
    expect(first!.text()).toContain('您好，两款都有货。')
    expect(okBatch.text()).not.toContain('本机客户端已记录发送')
    expect(first!.text()).not.toContain('消息 #100')
    expect(first!.text()).not.toContain('什么时候发货？')
    expect(second!.text()).toContain('访客乙')
    expect(second!.text()).toContain('什么时候发货？')
    expect(second!.text()).toContain('明天发货。')
    expect(third!.text()).toContain('未记录对应原消息。')
    expect(third!.text()).toContain('请稍等。')
    expect(okBatch.text()).not.toContain('rcpt-1')
    expect(okBatch.text()).not.toContain('runner-one')
    expect(okBatch.text()).not.toContain('冻结上界消息')
    expect(okBatch.find('details').exists()).toBe(false)
    await first!.findAll('button').find(button => button.text() === '复制完整文本')!.trigger('click')
    await okBatch.findAll('button').find(button => button.text() === '复制 Runner ID')!.trigger('click')
    await okBatch.findAll('button').find(button => button.text() === '复制完整结束 JSON')!.trigger('click')
    expect(writeText.mock.calls).toEqual([[longReply], ['runner-one'], [JSON.stringify(endJson, null, 2)]])
    expect(okBatch.text()).toContain('回答积分 0.42')
    expect(okBatch.text()).toContain('未回复消息（1）')
    expect(okBatch.text()).toContain('消息 #98：未发送')
    expect(okBatch.text()).toContain('SEND_TIMEOUT')
    expect(okBatch.text()).not.toContain('对方已收到')

    // 批次 30：失败与重试计数如实展示
    const failBatch = wrapper!.find('[data-testid="batch-30"]')
    expect(failBatch.text()).toContain('已重试 1 次')
    expect(failBatch.text()).toContain('CLI 发送超时')
    // 空闲读取与回答积分按任务累计展示（后端聚合投影）
    expect(wrapper!.text()).toContain('按任务累计展示')
  })

  it('详情中无需回复批次展示判定，运行中任务禁编辑', async () => {
    routeState.route!.query = { task: '8' }
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...runningTask, targets: [], batches: [
      { id: 32, task_id: 8, session: 'ws1.acc.R%3Aone', batch_end_msg_id: 120, agent_id: 'agent-a',
        web_session_id: null, runner_id: 'runner-three', status: 'succeeded', retry_count: 0,
        end_json: { schema_version: 1, needs_reply: false, replies: [], unanswered: [] },
        cli_error: null, created_at: '', updated_at: '', started_at: null, finished_at: null },
    ] } })
    await mountPage()
    expect(wrapper!.text()).toContain('本批判定无需回复')
    expect(wrapper!.text()).toContain('未取得名称')
    const editButton = wrapper!.get('button[aria-label="编辑"]')
    expect(editButton.find('svg').exists()).toBe(true)
    expect(wrapper!.get('button[aria-label="停止"]').find('svg').exists()).toBe(true)
    expect(editButton.attributes('disabled')).toBeDefined()
    expect(editButton.element.parentElement?.title).toBe('运行中不可编辑，请先停止')
  })

  it('详情展示异常推送已配置行与最近推送，点击配置打开弹框并回显', async () => {
    routeState.route!.query = { task: '7' }
    proxyApi.getProxyTask.mockResolvedValue({ task: {
      ...stoppedTask, device_name: '办公室 Runtime', wecom_account_name: '工作企微', targets: [], batches: [],
    } })
    proxyApi.getProxyAccountAlert.mockResolvedValue({ account_alert: {
      device_id: 'device-a', wecom_account_id: 'account-a', notification_rule_id: 'rule-1',
      rule: { rule_id: 'rule-1', name: '掉线群通知', targets: [
        { target_id: 'tg1', channel: 'im_webhook', provider: 'feishu_bot', binding_version: 1 },
        { target_id: 'tg2', channel: 'email', provider: 'smtp', binding_version: 1 },
      ] },
      alerted_at: '2026-12-22T10:00:00', alerted_reason: 'NOT_LOGGED_IN',
    } })
    const page = await mountPage()
    expect(proxyApi.getProxyAccountAlert).toHaveBeenCalledWith(7)
    const info = page.get('[data-testid="account-alert-info"]')
    expect(info.text()).toContain('掉线群通知')
    expect(info.text()).toContain('飞书群机器人、邮件')
    const last = page.get('[data-testid="account-alert-last"]')
    expect(last.text()).toContain('最近推送 ' + new Date('2026-12-22T10:00:00').toLocaleString('zh-CN'))
    expect(last.text()).toContain('企业微信未登录')

    await page.get('[data-testid="configure-account-alert"]').trigger('click')
    await flushPromises()
    const dialog = dialogs().find(item => item.textContent!.includes('异常推送配置'))!
    expect(dialog).toBeTruthy()
    expect((dialog.querySelector('select[data-testid="alert-rule-select"]') as HTMLSelectElement).value).toBe('rule-1')
  })

  it('弹框保存后作废在途读取；工具栏刷新重新拉取异常推送', async () => {
    routeState.route!.query = { task: '7' }
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [] } })
    const staleRead = deferred<{ account_alert: unknown }>()
    const savedAlert = {
      device_id: 'device-a', wecom_account_id: 'account-a', notification_rule_id: 'rule-1',
      rule: { rule_id: 'rule-1', name: '掉线群通知', targets: [
        { target_id: 'tg1', channel: 'im_webhook', provider: 'feishu_bot', binding_version: 1 },
      ] },
      alerted_at: '2026-12-22T10:00:00', alerted_reason: 'NOT_LOGGED_IN',
    }
    proxyApi.getProxyAccountAlert
      .mockReturnValueOnce(staleRead.promise)
      .mockResolvedValue({ account_alert: savedAlert })
    proxyApi.setProxyAccountAlert.mockResolvedValue({ account_alert: savedAlert })

    const page = await mountPage()
    // 首读在途，行内先显示未配置
    expect(page.get('[data-testid="account-alert-info"]').text()).toBe('未配置')

    await page.get('[data-testid="configure-account-alert"]').trigger('click')
    await flushPromises()
    const dialog = dialogs().find(item => item.textContent!.includes('异常推送配置'))!
    ;[...dialog.querySelectorAll('button')].find(item => item.textContent === '保存')!.click()
    await flushPromises()
    expect(page.get('[data-testid="account-alert-info"]').text()).toContain('掉线群通知')
    expect(page.get('[data-testid="account-alert-last"]').text()).toContain('企业微信未登录')

    // 在途旧读取此时才返回（未配置），不得覆盖刚保存的配置
    staleRead.resolve({ account_alert: null })
    await flushPromises()
    expect(page.get('[data-testid="account-alert-info"]').text()).toContain('掉线群通知')

    // 工具栏「刷新」经 loadDetail 重新拉取异常推送
    await page.get('button[aria-label="刷新"]').trigger('click')
    await flushPromises()
    expect(proxyApi.getProxyAccountAlert.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(page.find('[data-testid="account-alert-last"]').exists()).toBe(true)
  })

  it('未配置显示未配置，读取失败只行内提示不阻塞详情', async () => {
    routeState.route!.query = { task: '7' }
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [], batches: [] } })
    proxyApi.getProxyAccountAlert.mockRejectedValue(new WecomProxyApiError('', 'PROXY_NOT_FOUND', 404))
    const page = await mountPage()
    expect(page.get('[data-testid="account-alert-info"]').text()).toBe('未配置')
    expect(page.get('[data-testid="account-alert-error"]').text()).toContain('读取异常推送配置失败')
    expect(page.find('[data-testid="account-alert-last"]').exists()).toBe(false)
    expect(page.get('[data-testid="detail-title"]').text()).toBe(stoppedTask.title)
  })

  it('已删除任务不提供异常推送配置入口', async () => {
    routeState.route!.query = { task: '9' }
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...deletedTask, targets: [], batches: [] } })
    const page = await mountPage()
    expect(page.get('[data-testid="account-alert-info"]').text()).toBe('未配置')
    expect(page.find('[data-testid="configure-account-alert"]').exists()).toBe(false)
  })

  it('停止后编辑预填配置，保存只携带变更差异', async () => {
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [
      { id: 1, task_id: 7, session: 'ws1.acc.R%3Aone', status: 'active', wb1_cursor: 'wb1.x',
        baseline_origin: 'initial', processed_position: 1, latest_seen_msg_id: 1, halted_reason: null },
    ], batches: [] } })
    await mountPage()
    await wrapper!.findAll('tbody tr')[0]!.findAll('button').find(button => button.text() === '编辑')!.trigger('click')
    await flushPromises()
    const dialog = dialogs()[0]!
    expect((dialog.querySelector('input[aria-label="任务标题"]') as HTMLInputElement).value).toBe('售前群代理')
    // 未保存名称的会话仍以稳定标识展示
    expect(dialog.textContent).toContain('ws1.acc.')
    expect(dialog.textContent).toContain('读取当前最新消息水位')

    ;(dialog.querySelector('textarea[aria-label="任务指令"]') as HTMLTextAreaElement).value = '新指令'
    ;(dialog.querySelector('textarea[aria-label="任务指令"]') as HTMLTextAreaElement).dispatchEvent(new Event('input', { bubbles: true }))
    ;[...dialog.querySelectorAll('button')].find(button => button.textContent === '保存修改')!.click()
    await flushPromises()
    expect(proxyApi.editProxyTask).toHaveBeenCalledWith(7, { title: '售前群代理', instruction: '新指令' })
    // 会话未变化时不携带 add/remove；智能体选择在编辑中被禁用
    const call = proxyApi.editProxyTask.mock.calls[0]![1] as Record<string, unknown>
    expect('add_sessions' in call).toBe(false)
    expect('remove_sessions' in call).toBe(false)
    expect((dialog.querySelector('select[aria-label="选择智能体"]') as HTMLSelectElement).disabled).toBe(true)
  })

  it('停止后编辑的已选会话显示任务保存的会话名，未保存名称时才退回稳定标识', async () => {
    proxyApi.getProxyTask.mockResolvedValue({ task: { ...stoppedTask, targets: [
      { id: 1, task_id: 7, session: 'ws1.eyJhIjp7ImNvbnZlcnNhdGlvbl9pZCI6IlI6YSJ9fQ', conversation_name: '售后一群',
        status: 'active', wb1_cursor: 'wb1.x', baseline_origin: 'initial', processed_position: 1,
        latest_seen_msg_id: 1, halted_reason: null },
      { id: 2, task_id: 7, session: 'ws1.eyJhIjp7ImNvbnZlcnNhdGlvbl9pZCI6IlI6YiJ9fQ', conversation_name: null,
        status: 'halted', wb1_cursor: 'wb1.x', baseline_origin: 'initial', processed_position: 1,
        latest_seen_msg_id: 1, halted_reason: null },
    ], batches: [] } })
    await mountPage()
    await wrapper!.findAll('tbody tr')[0]!.findAll('button').find(button => button.text() === '编辑')!.trigger('click')
    await flushPromises()
    const tags = [...dialogs()[0]!.querySelectorAll('span.rounded-lg.border')].map(tag => tag.textContent!.trim())
    expect(tags).toEqual(['售后一群', 'ws1.eyJh…YiJ9fQ'])
    expect(conversationApi.listDirectory).not.toHaveBeenCalled()
  })

  it('列表保留最近检查和回答积分，智能体只显示所选实例的名称', async () => {
    const checkedAt = '2026-11-08T10:00:00+08:00'
    proxyApi.listProxyTasks.mockResolvedValue({ tasks: [
      { ...stoppedTask, last_checked_at: checkedAt, latest_seen_msg_id: 120,
        idle_read_count: 5, credit_cost: 0.6, last_error: 'PROXY_READ_FAILED' },
      { ...deletedTask, agent_id: 'archived-agent' },
    ] })
    subagentApi.listSubagents.mockResolvedValue({ success: true, data: [
      { agent_id: 'agent-a', name: '售前智能体', display_name: '在线电商客服', type: 'tenant_instance' },
    ] })
    await mountPage()
    expect(wrapper!.findAll('thead th').map(cell => cell.text())).toEqual([
      '状态', '标题', '智能体', '最近检查', '回答积分', '操作',
    ])
    const [active, archived] = wrapper!.findAll('tbody tr')
    const cells = active!.findAll('td')
    expect(cells[2]!.text()).toBe('在线电商客服')
    expect(cells[2]!.attributes('title')).toBe('在线电商客服')
    expect(cells[3]!.text()).toBe(new Date(checkedAt).toLocaleString('zh-CN'))
    expect(cells[4]!.text()).toBe('0.60')
    expect(archived!.findAll('td')[2]!.text()).toBe('—')
  })

  it('任务列表加载更多：按返回条数判 has_more，追加渲染且不再显示按钮', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => ({
      ...stoppedTask, id: index + 1, title: `任务 ${index + 1}` }))
    proxyApi.listProxyTasks.mockResolvedValueOnce({ tasks: firstPage })
      .mockResolvedValueOnce({ tasks: [{ ...stoppedTask, id: 51, title: '任务 51' }] })
    await mountPage()
    expect(wrapper!.find('[data-testid="load-more-tasks"]').exists()).toBe(true)
    expect(wrapper!.text()).toContain('任务 50')
    await wrapper!.find('[data-testid="load-more-tasks"]').trigger('click')
    await flushPromises()
    expect(proxyApi.listProxyTasks).toHaveBeenLastCalledWith({ includeDeleted: false, limit: 50, offset: 50 })
    expect(wrapper!.text()).toContain('任务 51')
    expect(wrapper!.find('[data-testid="load-more-tasks"]').exists()).toBe(false)
  })

  it('详情批次加载更多：按 offset 追加渲染新页批次', async () => {
    routeState.route!.query = { task: '7' }
    const batch = (id: number) => ({ id, task_id: 7, session: 'ws1.acc.R%3Aone',
      batch_end_msg_id: 100 + id, agent_id: 'agent-a', web_session_id: null,
      runner_id: `runner-${id}`, status: 'succeeded', retry_count: 0, credit_cost: 0,
      end_json: null, cli_error: null, created_at: '', updated_at: '', started_at: null, finished_at: null })
    proxyApi.getProxyTask.mockResolvedValueOnce({ task: { ...stoppedTask, targets: [],
      batches: [batch(52), batch(51)], batches_has_more: true } })
      .mockResolvedValueOnce({ task: { ...stoppedTask, targets: [],
        batches: [batch(53), batch(52), batch(51), batch(50)], batches_has_more: false } })
    await mountPage()
    expect(wrapper!.find('[data-testid="load-more-batches"]').exists()).toBe(true)
    await wrapper!.find('[data-testid="load-more-batches"]').trigger('click')
    await flushPromises()
    expect(proxyApi.getProxyTask).toHaveBeenLastCalledWith(7, { batchLimit: 50, batchOffset: 2 })
    expect(wrapper!.findAll('article').map(card => card.attributes('data-testid'))).toEqual(
      ['batch-52', 'batch-51', 'batch-50'],
    )
    expect(wrapper!.find('[data-testid="load-more-batches"]').exists()).toBe(false)
  })

  it('运行中刷新会话统计和最新批次，保留已加载历史，停止后结束轮询', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    routeState.route!.query = { task: '8' }
    const response = (status: string, idle: number, ids: number[], more: boolean) => ({ task: {
      ...runningTask, status, targets: [{ id: 1, conversation_name: '售前群', status: 'active', idle_read_count: idle }],
      batches: ids.map(id => ({ id, conversation_name: '售前群', status: 'succeeded' })),
      batches_has_more: more,
    } })
    proxyApi.getProxyTask
      .mockResolvedValueOnce(response('running', 7, [52, 51], true))
      .mockResolvedValueOnce(response('running', 7, [50], false))
      .mockResolvedValueOnce(response('running', 8, [53, 52], true))
      .mockResolvedValueOnce(response('stopped', 9, [53, 52], true))

    const page = await mountPage()
    await page.get('[data-testid="load-more-batches"]').trigger('click')
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(page.get('[aria-label="会话目标"] tbody td:last-child').text()).toBe('8')
    expect(page.findAll('article').map(card => card.attributes('data-testid'))).toEqual(
      ['batch-53', 'batch-52', 'batch-51', 'batch-50'],
    )
    expect(page.find('[data-testid="load-more-batches"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(page.text()).toContain('已停止')
    expect(page.get('[aria-label="会话目标"] tbody td:last-child').text()).toBe('9')
    await vi.advanceTimersByTimeAsync(30_000)
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(4)
  })

  it('详情轮询恢复后返回列表会同步该任务并保留已加载分页', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const firstPage = Array.from({ length: 50 }, (_, index) => ({ ...stoppedTask, id: 101 + index }))
    const waiting = { ...runningTask, monitor_retry: creditRetry }
    proxyApi.listProxyTasks.mockResolvedValueOnce({ tasks: firstPage })
      .mockResolvedValueOnce({ tasks: [waiting] })
    proxyApi.getProxyTask.mockResolvedValueOnce({
      task: { ...waiting, targets: [haltedTarget(8, creditRetry, ['probe'])], batches: [] },
    }).mockResolvedValueOnce({
      task: { ...runningTask, monitor_retry: null, targets: [{ id: 13, status: 'active' }], batches: [] },
    })

    const page = await mountPage()
    await page.get('[data-testid="load-more-tasks"]').trigger('click')
    await flushPromises()
    expect(page.findAll('tbody tr')).toHaveLength(51)
    expect(page.get('[data-testid="task-recovery-reason"]').text()).toBe('租户积分余额不足')
    routeState.route!.query = { task: '8' }
    await flushPromises()
    expect(page.find('[data-testid="target-next-probe"]').exists()).toBe(true)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(page.find('[data-testid="target-next-probe"]').exists()).toBe(false)

    routeState.route!.query = {}
    await flushPromises()
    expect(page.find('[data-testid="task-recovery-reason"]').exists()).toBe(false)
    expect(page.findAll('tbody tr')).toHaveLength(51)
    expect(page.get('[data-testid="detail-8"]').element.closest('tr')!.textContent).toContain('运行中')
    expect(proxyApi.listProxyTasks).toHaveBeenCalledTimes(2)
  })

  it.each(['failed', 'stale'])('返回列表时优先保留较新的完整列表结果（详情 %s）', async (outcome) => {
    const waiting = { ...runningTask, monitor_retry: creditRetry }
    const oldDetail = { task: { ...waiting, targets: [haltedTarget(8, creditRetry, ['probe'])], batches: [] } }
    const recoveryDetail = deferred<typeof oldDetail>()
    proxyApi.listProxyTasks.mockResolvedValueOnce({ tasks: [waiting] })
      .mockResolvedValueOnce({ tasks: [{ ...runningTask, monitor_retry: null }] })
    proxyApi.getProxyTask.mockResolvedValueOnce(oldDetail).mockReturnValueOnce(recoveryDetail.promise)
    const page = await mountPage()
    expect(page.find('[data-testid="task-recovery-reason"]').exists()).toBe(true)

    routeState.route!.query = { task: '8' }
    await flushPromises()
    await page.get('[data-testid="probe-target-13"]').trigger('click')
    await flushPromises()
    expect(proxyApi.listProxyTasks).toHaveBeenCalledTimes(2)
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(2)
    if (outcome === 'failed') {
      recoveryDetail.reject(new Error('详情请求超时'))
    } else {
      recoveryDetail.resolve(oldDetail)
    }
    await flushPromises()
    expect(page.find('[data-testid="target-next-probe"]').exists()).toBe(true)

    routeState.route!.query = {}
    await flushPromises()
    expect(page.find('[data-testid="task-recovery-reason"]').exists()).toBe(false)
    expect(page.get('[data-testid="detail-8"]').element.closest('tr')!.textContent).toContain('运行中')
    expect(proxyApi.listProxyTasks).toHaveBeenCalledTimes(2)
  })

  it('慢请求不会重叠，自动刷新失败保留当前详情并重试', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    routeState.route!.query = { task: '8' }
    const pending = deferred<{ task: typeof runningTask }>()
    proxyApi.getProxyTask.mockResolvedValueOnce({ task: runningTask })
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce({ task: runningTask })

    const page = await mountPage()
    await vi.advanceTimersByTimeAsync(30_000)
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(2)
    pending.reject(new Error('网络暂时不可用'))
    await flushPromises()
    expect(page.get('[data-testid="detail-title"]').text()).toBe(runningTask.title)
    expect(page.text()).toContain('网络暂时不可用')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(3)
    expect(page.text()).not.toContain('网络暂时不可用')
  })

  it('KeepAlive 切走时停轮询，返回后重新读取并忽略切走前的响应', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    routeState.route!.query = { task: '8' }
    const active = ref(true)
    const pending = deferred<{ task: typeof runningTask }>()
    proxyApi.getProxyTask.mockResolvedValueOnce({ task: runningTask })
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce({ task: { ...runningTask, title: '返回后更新的任务' } })
    wrapper = mount({ render: () => h(KeepAlive, null, () => active.value ? h(WecomProxyTasks) : h('div')) },
      { global: { provide: { toggleSidebar: () => {} }, stubs: { AppHeader: true } } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10_000)
    active.value = false
    await nextTick()
    await vi.advanceTimersByTimeAsync(20_000)
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(2)
    active.value = true
    await flushPromises()
    pending.resolve({ task: { ...runningTask, title: '切走前的任务' } })
    await flushPromises()
    expect(wrapper.get('[data-testid="detail-title"]').text()).toBe('返回后更新的任务')
    expect(proxyApi.getProxyTask).toHaveBeenCalledTimes(3)
  })

  it('管理员视图：列表增加属主列，非本人行只保留详情按钮', async () => {
    authState.admin = { user_id: 'u1', role: 'tenant_admin' }
    const foreign = { ...runningTask, id: 10, user_id: 'u2', owner_name: '同事乙', title: '同事的任务' }
    proxyApi.listProxyTasks.mockResolvedValue({ tasks: [stoppedTask, foreign] })
    await mountPage()
    expect(wrapper!.findAll('thead th').map(cell => cell.text())).toEqual([
      '状态', '标题', '智能体', '属主', '最近检查', '回答积分', '操作',
    ])
    const [ownRow, foreignRow] = wrapper!.findAll('tbody tr')
    // 本人行属主显示「我」且保留操作；他人行只保留详情
    expect(ownRow!.text()).toContain('我')
    expect(ownRow!.findAll('button').map(button => button.text())).toContain('启动')
    expect(foreignRow!.text()).toContain('同事乙')
    expect(foreignRow!.findAll('button').map(button => button.text())).toEqual(['详情'])
  })

  it('管理员打开他人任务详情：工具栏、目标恢复与推送配置无操作入口，推送状态仍展示', async () => {
    authState.admin = { user_id: 'u1', role: 'tenant_admin' }
    routeState.route!.query = { task: '10' }
    proxyApi.getProxyTask
      .mockResolvedValueOnce({ task: { ...runningTask, id: 10, user_id: 'u2', owner_name: '同事乙',
        targets: [haltedTarget(10, creditRetry, ['probe'])], batches: [] } })
      .mockResolvedValue({ task: { ...runningTask, targets: [haltedTarget(8, creditRetry, ['probe'])], batches: [] } })
    proxyApi.getProxyAccountAlert.mockResolvedValue({ account_alert: {
      device_id: 'device-a', wecom_account_id: 'account-a', notification_rule_id: 'rule-1',
      rule: { rule_id: 'rule-1', name: '掉线群通知', targets: [] },
      alerted_at: null, alerted_reason: null,
    } })
    const page = await mountPage()
    expect(page.text()).toContain('掉线群通知')
    // 详情任务信息标注属主（管理员视图）
    expect(page.get('[data-testid="detail-owner"]').text()).toBe('同事乙')
    expect(page.find('[data-testid="configure-account-alert"]').exists()).toBe(false)
    expect(page.find('button[aria-label="停止"]').exists()).toBe(false)
    expect(page.find('button[aria-label="编辑"]').exists()).toBe(false)
    expect(page.find('[data-testid="probe-target-13"]').exists()).toBe(false)

    // 本人任务写操作入口不受影响，属主显示「我」
    routeState.route!.query = { task: '8' }
    await flushPromises()
    expect(page.find('button[aria-label="停止"]').exists()).toBe(true)
    expect(page.find('[data-testid="probe-target-13"]').exists()).toBe(true)
    expect(page.get('[data-testid="detail-owner"]').text()).toBe('我')
  })
})
