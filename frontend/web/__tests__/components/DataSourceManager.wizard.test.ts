/**
 * DataSourceManager 导入向导页面接线测试（设计 docs/system/design-data-source-import-optimization-design.md 4.1/4.2/4.5）
 *
 * ImportWizard 以 stub 挂载（③④ 组件内部行为由 ImportReviewStep / ImportDoneStep /
 * reviewHelpers / RelationsModal 各自的测试覆盖），只验证页面侧接线：
 * 向导 props（allowedAgentIds / agentName / repair）、③④ 事件回到页面
 * （edit-agents → import 范围弹框、edit-table-agents → 单表范围弹框、infer-relations → 关联弹框、
 * finished → 刷新三个列表）、工具栏与空状态入口、连接器行内「导入」预选、
 * 「源已失效」行内「重新上传」、编辑弹框收敛为编辑专用（请求体不带 source_meta / allowed_agent_ids）、
 * 连接器状态列、端口随数据库类型联动、「关联数」按已保存关系统计。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { ref } from 'vue'

enableAutoUnmount(afterEach)

// ===== mocks（vi.mock 工厂会被提升，可变状态经 vi.hoisted 中转） =====

const ds = vi.hoisted(() => ({
  listSchemas: vi.fn(),
  listConnectors: vi.fn(),
  listRelations: vi.fn(),
  deleteRelation: vi.fn(),
  inferRelations: vi.fn(),
  batchSaveRelations: vi.fn(),
  addRelation: vi.fn(),
  testSavedConnector: vi.fn(),
  createConnector: vi.fn(),
  updateSchema: vi.fn(),
  updateAgentScope: vi.fn(),
  deleteSchema: vi.fn(),
}))

const subagents = vi.hoisted(() => ({
  listSubagents: vi.fn(),
}))

const auth = vi.hoisted(() => ({
  adminRef: null as { value: { role: string } | null } | null,
}))

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}))

const alertMock = vi.hoisted(() => vi.fn())

vi.mock('vue-toastification', () => ({
  useToast: () => toastMock,
}))

vi.mock('@/api/dataSource', () => ({
  listConnectors: ds.listConnectors,
  createConnector: ds.createConnector,
  updateConnector: vi.fn(),
  deleteConnector: vi.fn(),
  testConnection: vi.fn(),
  testSavedConnector: ds.testSavedConnector,
  listSchemas: ds.listSchemas,
  updateSchema: ds.updateSchema,
  updateAgentScope: ds.updateAgentScope,
  deleteSchema: ds.deleteSchema,
  inferRelations: ds.inferRelations,
  listRelations: ds.listRelations,
  batchSaveRelations: ds.batchSaveRelations,
  addRelation: ds.addRelation,
  deleteRelation: ds.deleteRelation,
}))

vi.mock('@/api/subagent', () => ({
  listSubagents: subagents.listSubagents,
}))

vi.mock('@/api/knowledge', () => ({
  downloadDocument: vi.fn(),
}))

vi.mock('@/composables/useTenantAuth', async () => {
  const admin = ref<{ role: string } | null>(null)
  auth.adminRef = admin
  return {
    useTenantAuth: () => ({
      admin,
      tenant: ref(null),
      saasToken: ref('token'),
      isLoggedIn: ref(true),
      isLoading: ref(false),
      isInitialized: ref(true),
      init: vi.fn(),
      setLogin: vi.fn(),
      logout: vi.fn(),
      getCurrentTenantId: vi.fn(() => null),
      getAuthHeader: vi.fn(() => ({})),
    }),
  }
})

// ImportWizard 用stub 替身：页面接线只依赖最终接口（props/emits），不依赖 ③④ 组件实现进度
vi.mock('@/components/dataSource/ImportWizard.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'ImportWizard',
      props: {
        visible: { type: Boolean, default: false },
        connectors: { type: Array, default: () => [] },
        source: { type: String, default: null },
        connectorId: { type: String, default: null },
        allowedAgentIds: { type: Array, default: () => [] },
        agentName: { type: Function, default: null },
        repair: { type: Object, default: null },
        canEditAgents: { type: Boolean, default: true },
      },
      emits: [
        'update:visible',
        'update:source',
        'update:connectorId',
        'create-connector',
        'edit-agents',
        'edit-table-agents',
        'infer-relations',
        'finished',
      ],
      render() {
        return h('div', { 'data-test': 'import-wizard-stub', tabindex: -1 })
      },
    }),
  }
})

import DataSourceManager from '@/pages/DataSourceManager.vue'
import ImportWizard from '@/components/dataSource/ImportWizard.vue'
import RelationsModal from '@/components/dataSource/RelationsModal.vue'

// ===== 测试数据与工具 =====

const AGENT_CATALOG = [
  { agent_id: 'main', name: 'CEO智能体' },
  { agent_id: 'sales-assistant', name: '销售助手' },
]

function schemaRow(id: number, overrides: Record<string, any> = {}) {
  return {
    id,
    title: `表${id}`,
    source_type: 'excel',
    metadata: { source_info: 'file:/tmp/a.xlsx', columns: [{ name: 'a', semantic_name: 'A', data_type: 'text', description: '' }] },
    created_at: '2026-10-20T00:00:00',
    allowed_agent_ids: null,
    ...overrides,
  }
}

const CONNECTOR_ROW = {
  id: 'c1',
  name: '测试库',
  db_type: 'mysql',
  host: 'h',
  port: 3306,
  database_name: 'db',
  username: 'u',
  is_active: true,
  imported_tables: [],
  last_sync_at: null,
  created_at: '',
}

async function mountPage() {
  const wrapper = mount(DataSourceManager, {
    attachTo: document.body,
    global: { stubs: { teleport: true } },
  })
  await flushPromises()
  return wrapper
}

function wizardOf(wrapper: ReturnType<typeof mount>) {
  return wrapper.findComponent(ImportWizard)
}

function findButtonByText(wrapper: ReturnType<typeof mount>, text: string) {
  return wrapper.findAll('button').find(b => b.text().trim() === text)
}

async function clickButton(wrapper: ReturnType<typeof mount>, text: string) {
  const btn = findButtonByText(wrapper, text)
  if (!btn) throw new Error(`button not found: ${text}`)
  await btn.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  if (!auth.adminRef) throw new Error('auth mock not initialized')
  auth.adminRef.value = { role: 'tenant_admin' }
  ds.listSchemas.mockResolvedValue({
    schemas: [schemaRow(1), schemaRow(2)],
    total: 2,
    has_outbound_knowledge_share: false,
  })
  ds.listConnectors.mockResolvedValue([])
  ds.listRelations.mockResolvedValue([])
  subagents.listSubagents.mockResolvedValue({ success: true, data: AGENT_CATALOG })
  vi.stubGlobal('alert', alertMock)
  vi.stubGlobal('confirm', vi.fn(() => false))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

// ===== 工具栏与空状态入口 =====

describe('导入入口与向导 props', () => {
  it('工具栏主按钮打开向导：初始名单为空数组（全部智能体）、repair 为 null、agentName 可解析目录名称', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    const wizard = wizardOf(wrapper)
    expect(wizard.props('visible')).toBe(true)
    expect(wizard.props('allowedAgentIds')).toEqual([])
    expect(wizard.props('repair')).toBeNull()
    expect((wizard.props('agentName') as (id: string) => string)('main')).toBe('CEO智能体')
    expect(wizard.props('canEditAgents')).toBe(true)
  })

  it('非租户管理员：向导拿到 canEditAgents=false（③④ 隐藏「更改」/「设置」）', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    // 数据源管理页面对非管理员整页拒绝、向导不可达；这里验证绑定随角色响应：
    // 角色变为非管理员（如代管收回/租户切换）时，已打开的向导立即隐藏名单编辑入口
    auth.adminRef!.value = { role: 'user' }
    await flushPromises()
    expect(wizardOf(wrapper).props('canEditAgents')).toBe(false)
  })

  it('空状态直接给出两张入口卡片，分别进入向导对应分支', async () => {
    ds.listSchemas.mockResolvedValue({ schemas: [], total: 0, has_outbound_knowledge_share: false })
    const wrapper = await mountPage()

    expect(wrapper.find('[data-test="empty-hero"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('还没有已注册的数据表')

    await wrapper.find('[data-test="empty-entry-file"]').trigger('click')
    await flushPromises()
    expect(wizardOf(wrapper).props('visible')).toBe(true)
    expect(wizardOf(wrapper).props('source')).toBe('file')

    await wrapper.find('[data-test="empty-entry-db"]').trigger('click')
    await flushPromises()
    expect(wizardOf(wrapper).props('source')).toBe('db')
  })

  it('有数据表时不显示空状态卡片，向导默认关闭', async () => {
    const wrapper = await mountPage()
    expect(wrapper.find('[data-test="empty-hero"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="empty-entry-file"]').exists()).toBe(false)
    expect(wizardOf(wrapper).props('visible')).toBe(false)
  })

  it('连接器行内「导入」打开向导并预选该连接器', async () => {
    ds.listConnectors.mockResolvedValue([CONNECTOR_ROW])
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '导入')
    const wizard = wizardOf(wrapper)
    expect(wizard.props('visible')).toBe(true)
    expect(wizard.props('source')).toBe('db')
    expect(wizard.props('connectorId')).toBe('c1')
  })

  it('关闭向导后再打开：本批名单与修复目标重置（不记忆上次）', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    wizardOf(wrapper).vm.$emit('edit-agents')
    await flushPromises()
    await wrapper.find('input[aria-label="销售助手"]').setValue(true)
    await clickButton(wrapper, '保存')
    expect(wizardOf(wrapper).props('allowedAgentIds')).toEqual(['sales-assistant'])

    wizardOf(wrapper).vm.$emit('update:visible', false)
    await flushPromises()
    await clickButton(wrapper, '导入数据')
    expect(wizardOf(wrapper).props('allowedAgentIds')).toEqual([])
    expect(wizardOf(wrapper).props('repair')).toBeNull()
  })
})

// ===== ③④ 事件接线 =====

describe('③④ 事件接线', () => {
  it('edit-agents 打开 import 范围弹框；保存只更新草稿并回传向导，不写库', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    wizardOf(wrapper).vm.$emit('edit-agents')
    await flushPromises()
    expect(wrapper.text()).toContain('设置本批新表可用智能体')

    await wrapper.find('input[aria-label="销售助手"]').setValue(true)
    await clickButton(wrapper, '保存')

    expect(ds.updateAgentScope).not.toHaveBeenCalled()
    expect(wizardOf(wrapper).props('allowedAgentIds')).toEqual(['sales-assistant'])
  })

  it('范围弹框取消丢弃未保存勾选，向导名单不变', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    wizardOf(wrapper).vm.$emit('edit-agents')
    await flushPromises()
    await wrapper.find('input[aria-label="销售助手"]').setValue(true)
    await clickButton(wrapper, '取消')

    expect(ds.updateAgentScope).not.toHaveBeenCalled()
    expect(wizardOf(wrapper).props('allowedAgentIds')).toEqual([])
  })

  it('edit-table-agents 打开单表范围弹框：目标文档取 docId、标题带表名、名单回显本批草稿', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    // 先把本批草稿设为指定名单
    wizardOf(wrapper).vm.$emit('edit-agents')
    await flushPromises()
    await wrapper.find('input[aria-label="销售助手"]').setValue(true)
    await clickButton(wrapper, '保存')

    wizardOf(wrapper).vm.$emit('edit-table-agents', { docId: 42, schema: { table_name: 't1' } })
    await flushPromises()
    expect(wrapper.text()).toContain('设置可用智能体 — [数据表] t1')
    // 回显本批草稿：指定模式且销售助手已勾选
    const radios = wrapper.findAll('input[name="agent-scope-choice"]')
    expect((radios[1].element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('input[aria-label="销售助手"]').element as HTMLInputElement).checked).toBe(true)

    await clickButton(wrapper, '保存')
    expect(ds.updateAgentScope).toHaveBeenCalledTimes(1)
    expect(ds.updateAgentScope).toHaveBeenCalledWith(42, ['sales-assistant'])
  })

  it('infer-relations 打开关联弹框并只推断本批表名', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    wizardOf(wrapper).vm.$emit('infer-relations', ['ta', 'tb'])
    await flushPromises()
    const relations = wrapper.findComponent(RelationsModal)
    expect(relations.props('visible')).toBe(true)
    expect(relations.props('scopeTableNames')).toEqual(['ta', 'tb'])
  })

  it('finished 刷新数据表、连接器与关联数三个列表', async () => {
    const wrapper = await mountPage()
    expect(ds.listSchemas).toHaveBeenCalledTimes(1)
    expect(ds.listConnectors).toHaveBeenCalledTimes(1)
    expect(ds.listRelations).toHaveBeenCalledTimes(1)

    wizardOf(wrapper).vm.$emit('finished')
    await flushPromises()
    expect(ds.listSchemas).toHaveBeenCalledTimes(2)
    expect(ds.listConnectors).toHaveBeenCalledTimes(2)
    expect(ds.listRelations).toHaveBeenCalledTimes(2)
  })
})

// ===== 「源已失效」行内重新上传 =====

describe('「源已失效」行内重新上传', () => {
  it('missing 行显示「重新上传」，其他行不显示；点击后 repair 带目标文档与表名进入向导', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [
        schemaRow(5, { source_status: 'missing', metadata: { table_name: 'sales_old', source_info: 'file:/tmp/old.xlsx', columns: [] } }),
        schemaRow(6),
      ],
      total: 2,
      has_outbound_knowledge_share: false,
    })
    const wrapper = await mountPage()
    const rows = wrapper.findAll('tbody tr')
    expect(rows[0].text()).toContain('源已失效')
    const reupload = rows[0].findAll('button').find(b => b.text().trim() === '重新上传')
    expect(reupload).toBeDefined()
    expect(rows[1].findAll('button').find(b => b.text().trim() === '重新上传')).toBeUndefined()

    // missing 行操作列含三个按钮（编辑/删除/重新上传），「重新上传」占满整行（w-full，独占第二行）；
    // 普通行操作列只有编辑/删除两个按钮
    const missingActions = rows[0].findAll('td')[9]
    expect(missingActions.findAll('button').length).toBe(3)
    expect(reupload!.classes()).toContain('w-full')
    expect(missingActions.find('div').classes()).toContain('flex-wrap')
    expect(rows[1].findAll('td')[9].findAll('button').length).toBe(2)

    await reupload!.trigger('click')
    await flushPromises()
    const wizard = wizardOf(wrapper)
    expect(wizard.props('visible')).toBe(true)
    expect(wizard.props('source')).toBe('file')
    expect(wizard.props('repair')).toEqual({ docId: 5, tableName: 'sales_old' })
  })

  it('重新上传后改走其他入口：修复目标清空', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [schemaRow(5, { source_status: 'missing', metadata: { table_name: 'sales_old', source_info: 'file:/tmp/old.xlsx', columns: [] } })],
      total: 1,
      has_outbound_knowledge_share: false,
    })
    const wrapper = await mountPage()
    await clickButton(wrapper, '重新上传')
    expect(wizardOf(wrapper).props('repair')).toEqual({ docId: 5, tableName: 'sales_old' })

    wizardOf(wrapper).vm.$emit('update:visible', false)
    await flushPromises()
    await clickButton(wrapper, '导入数据')
    expect(wizardOf(wrapper).props('repair')).toBeNull()
    expect(wizardOf(wrapper).props('source')).toBeNull()
  })
})

// ===== 编辑弹框（收敛为编辑专用） =====

describe('编辑弹框收敛为编辑专用', () => {
  it('编辑弹框无批次界面；保存走 updateSchema，请求体不带 source_meta 与 allowed_agent_ids', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [
        schemaRow(1, {
          title: '[数据表] sales',
          metadata: {
            table_name: 'sales',
            source_info: 'file:/tmp/a.xlsx',
            source_meta: { table_comment: '备注' },
            columns: [{ name: 'a', semantic_name: 'A', data_type: 'text', description: '' }],
          },
        }),
      ],
      total: 1,
      has_outbound_knowledge_share: false,
    })
    ds.updateSchema.mockResolvedValue({ success: true })
    const wrapper = await mountPage()
    await clickButton(wrapper, '编辑')

    expect(wrapper.text()).toContain('Schema 审核')
    // 批次相关界面在编辑态不再出现
    expect(wrapper.text()).not.toContain('本批新表可用智能体')
    expect(findButtonByText(wrapper, '更改')).toBeUndefined()
    expect(findButtonByText(wrapper, '跳过')).toBeUndefined()

    await clickButton(wrapper, '确认入库')
    expect(ds.updateSchema).toHaveBeenCalledTimes(1)
    const payload = ds.updateSchema.mock.calls[0][1]
    expect(payload.table_name).toBe('sales')
    expect(payload.source_meta).toBeUndefined()
    expect(payload.allowed_agent_ids).toBeUndefined()
    // 弹框关闭并刷新列表
    expect(wrapper.text()).not.toContain('Schema 审核')
    expect(ds.listSchemas).toHaveBeenCalledTimes(2)
  })

  it('保存失败保留弹框并提示，不刷新列表', async () => {
    ds.updateSchema.mockRejectedValue(new Error('保存失败'))
    const wrapper = await mountPage()
    await clickButton(wrapper, '编辑')
    await clickButton(wrapper, '确认入库')

    expect(alertMock).toHaveBeenCalledWith('保存失败')
    expect(wrapper.text()).toContain('Schema 审核')
    expect(ds.listSchemas).toHaveBeenCalledTimes(1)
  })
})

// ===== 连接器页签 =====

describe('连接器状态与端口联动', () => {
  async function clickRowTestButton(wrapper: ReturnType<typeof mount>, rowIndex: number) {
    const rows = wrapper.findAll('tbody tr')
    const btn = rows[rowIndex].findAll('button').find(b => b.text().trim() === '测试')
    if (!btn) throw new Error('test button not found')
    await btn.trigger('click')
    await flushPromises()
  }

  it('未测试显示「未检测」，测试成功后显示「正常」，失败显示「异常」', async () => {
    ds.listConnectors.mockResolvedValue([
      CONNECTOR_ROW,
      { ...CONNECTOR_ROW, id: 'c2', name: '坏库' },
    ])
    ds.testSavedConnector.mockImplementation(async (_id: string) => {
      throw new Error('连接超时')
    })
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    expect(wrapper.findAll('tbody tr')[0].text()).toContain('未检测')

    // 测试失败 → 异常（toast 提示原因，不再用 alert）
    await clickRowTestButton(wrapper, 1)
    expect(toastMock.error).toHaveBeenCalled()
    expect(wrapper.findAll('tbody tr')[1].text()).toContain('异常')

    // 测试成功 → 正常
    ds.testSavedConnector.mockResolvedValue({ success: true, version: '8.0.36' })
    await clickRowTestButton(wrapper, 0)
    expect(wrapper.findAll('tbody tr')[0].text()).toContain('正常')
    expect(wrapper.findAll('tbody tr')[0].text()).not.toContain('未检测')
  })

  it('已导入表数读 imported_tables，字段缺失时显示 0', async () => {
    ds.listConnectors.mockResolvedValue([
      { ...CONNECTOR_ROW, imported_tables: ['a', 'b'] },
      { ...CONNECTOR_ROW, id: 'c2', name: '空库', imported_tables: undefined },
    ])
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    const rows = wrapper.findAll('tbody tr')
    expect(rows[0].findAll('td')[5].text().trim()).toBe('2')
    expect(rows[1].findAll('td')[5].text().trim()).toBe('0')
  })

  it('新建连接器：切换数据库类型自动带出默认端口', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '新建连接器')

    await wrapper.find('select').setValue('postgresql')
    expect((wrapper.find('input[type="number"]').element as HTMLInputElement).value).toBe('5432')

    await wrapper.find('select').setValue('mysql')
    expect((wrapper.find('input[type="number"]').element as HTMLInputElement).value).toBe('3306')
  })

  it('保存连接器防重复提交：进行中重复点击只发一次请求', async () => {
    let resolveCreate!: (v: { id: string }) => void
    ds.createConnector.mockImplementation(() => new Promise(res => { resolveCreate = res }))
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '新建连接器')

    // 表单输入顺序：名称、数据库名、主机、端口、用户名、密码；每次重新查询避免拿到替换后的旧节点
    const setInput = async (index: number, value: string) => {
      const inputs = wrapper.findAll('input')
      await inputs[index].setValue(value)
    }
    await setInput(0, '新库')
    await setInput(1, 'db')
    await setInput(2, 'h')
    await setInput(4, 'u')
    await setInput(5, 'p')

    await clickButton(wrapper, '保存')
    expect(ds.createConnector).toHaveBeenCalledTimes(1)
    // 保存中按钮禁用；绕过 disabled 重复触发也会被入口检查拦截
    await clickButton(wrapper, '保存中...')
    expect(ds.createConnector).toHaveBeenCalledTimes(1)

    resolveCreate({ id: 'c9' })
    await flushPromises()
    expect(wrapper.find('select').exists()).toBe(false)
    expect(ds.listConnectors).toHaveBeenCalledTimes(2)
  })
})

// ===== 关联数与关联关系弹框 =====

describe('关联数与关联关系弹框', () => {
  it('「关联数」按已保存关系统计（from/to 任一端命中该表名）', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [
        schemaRow(1, { metadata: { table_name: 'ta', columns: [{ name: 'a' }] } }),
        schemaRow(2, { metadata: { table_name: 'tz', columns: [{ name: 'z' }] } }),
      ],
      total: 2,
      has_outbound_knowledge_share: false,
    })
    ds.listRelations.mockResolvedValue([
      { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'manual' },
      { from_table: 'tc', from_column: 'm', to_table: 'ta', to_column: 'x', relation_type: 'manual' },
    ])
    const wrapper = await mountPage()
    const rows = wrapper.findAll('tbody tr')
    // 列顺序（管理员）：序号、选择、表名、来源、状态、可用智能体、字段数、关联数
    expect(rows[0].findAll('td')[7].text().trim()).toBe('2')
    expect(rows[1].findAll('td')[7].text().trim()).toBe('0')
  })

  // 推断请求体（{ schemas: [...] } 完整表结构）改由 RelationsModal.test.ts 覆盖（原内联弹框已抽成组件）
  it('「管理关联关系」打开独立弹框；弹框内删除后经 changed 刷新列表「关联数」', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [schemaRow(1, { metadata: { table_name: 'ta', columns: [{ name: 'a' }] } })],
      total: 1,
      has_outbound_knowledge_share: false,
    })
    const REL = { from_table: 'ta', from_column: 'x', to_table: 'tb', to_column: 'y', relation_type: 'many_to_one', origin: 'inferred' }
    // 页面挂载 → 弹框打开 → 弹框删除后自身刷新与页面 changed 刷新
    ds.listRelations
      .mockResolvedValueOnce([REL])
      .mockResolvedValueOnce([REL])
      .mockResolvedValue([])
    ds.deleteRelation.mockResolvedValue(undefined)
    const wrapper = await mountPage()
    expect(wrapper.findAll('tbody tr')[0].findAll('td')[7].text().trim()).toBe('1')

    await clickButton(wrapper, '管理关联关系')
    // 独立组件的三个区块：待确认区（空）、已保存列表、手动添加
    expect(wrapper.text()).toContain('待确认的推断结果（0）')
    expect(wrapper.text()).toContain('已保存的关联（1）')
    expect(wrapper.text()).toContain('手动添加')

    await wrapper.find('[data-test="rel-delete"]').trigger('click')
    await flushPromises()
    expect(ds.deleteRelation).toHaveBeenCalledTimes(1)
    // changed → 页面重新拉取已保存关联，「关联数」归零
    expect(wrapper.findAll('tbody tr')[0].findAll('td')[7].text().trim()).toBe('0')
  })
})

// ===== 列表表格列展示（1440 视口下「操作」列不越出可视区） =====

describe('列表表格列展示', () => {
  it('来源单元格超长截断且 title 显示全文，文件来源仍是下载链接；序号/字段数/关联数表头单行', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [
        schemaRow(1),
        schemaRow(2, { metadata: { source_info: 'postgresql://postgres@10.0.8.21:5432/dsi_sales/warehouses', columns: [{ name: 'a' }] } }),
      ],
      total: 2,
      has_outbound_knowledge_share: false,
    })
    const wrapper = await mountPage()
    // 列顺序（管理员）：序号、选择、表名、来源、状态、可用智能体、字段数、关联数、创建时间、操作
    const sourceCells = wrapper.findAll('tbody tr').map(r => r.findAll('td')[3])

    // 文件来源：可点击下载的链接，块级截断，title 显示全文
    const fileLink = sourceCells[0].find('a')
    expect(fileLink.exists()).toBe(true)
    expect(fileLink.text()).toBe('a.xlsx')
    expect(fileLink.classes()).toContain('block')
    expect(fileLink.classes()).toContain('max-w-[200px]')
    expect(fileLink.classes()).toContain('truncate')
    expect(fileLink.attributes('title')).toBe('file:/tmp/a.xlsx')

    // 非文件来源：块级截断 + title 全文，不把「操作」列挤出可视区
    const plain = sourceCells[1].find('span')
    expect(plain.classes()).toContain('block')
    expect(plain.classes()).toContain('max-w-[200px]')
    expect(plain.classes()).toContain('truncate')
    expect(plain.attributes('title')).toBe('postgresql://postgres@10.0.8.21:5432/dsi_sales/warehouses')

    // 窄定宽列表头单行不换行（序号 0、字段数 6、关联数 7）；表名表头无此约束
    const headers = wrapper.findAll('thead th')
    expect(headers[0].find('span').classes()).toContain('whitespace-nowrap')
    expect(headers[6].find('span').classes()).toContain('whitespace-nowrap')
    expect(headers[7].find('span').classes()).toContain('whitespace-nowrap')
    expect(headers[2].find('span').exists()).toBe(false)
  })

  it('表格为固定布局（table-fixed），列宽不随内容膨胀：来源 160px、状态 96、创建时间 140、操作 140，表名列不定宽', async () => {
    const wrapper = await mountPage()
    const table = wrapper.find('table')
    expect(table.classes()).toContain('table-fixed')
    // 长表名/长来源串不再把「操作」列挤出可视区（1440 实测自动布局溢出）
    const headers = wrapper.findAll('thead th')
    expect(headers[3].attributes('style')).toContain('width: 160px')
    expect(headers[4].attributes('style')).toContain('width: 96px')
    expect(headers[8].attributes('style')).toContain('width: 140px')
    expect(headers[9].attributes('style')).toContain('width: 140px')
    // 表名列不定宽（BaseTable 只兜底 min-width，table-fixed 下其不约束分配）：
    // 吃剩余空间（约 206px），内容可换行
    const titleStyle = headers[2].attributes('style') || ''
    expect(titleStyle).toContain('min-width')
    expect(titleStyle).not.toMatch(/(?<!min-)width:\s*\d/)
  })
})
