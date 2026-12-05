/**
 * DataSourceManager 导入入口重构测试（设计 docs/system/design-data-source-import-optimization-design.md 4.1/4.2/4.5）
 *
 * 覆盖：工具栏单一主按钮与空状态两张入口卡片进入向导对应分支、行内「导入」预选连接器、
 * 向导解析完成后交接 Schema 审核（source_meta 不入库）、连接器状态列（未检测→测试后正常/异常）、
 * 端口随数据库类型联动、「关联数」按已保存关系统计、inferRelations 发送 { schemas } 请求体。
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
  inferRelations: vi.fn(),
  testSavedConnector: vi.fn(),
  listRemoteTables: vi.fn(),
  importTables: vi.fn(),
  createConnector: vi.fn(),
  saveSchema: vi.fn(),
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
  listRemoteTables: ds.listRemoteTables,
  importTables: ds.importTables,
  uploadExcelStream: vi.fn(),
  confirmUploadStream: vi.fn(),
  getSchemaNameIndex: vi.fn(),
  listSchemas: ds.listSchemas,
  saveSchema: ds.saveSchema,
  updateSchema: vi.fn(),
  updateAgentScope: vi.fn(),
  deleteSchema: vi.fn(),
  inferRelations: ds.inferRelations,
  listRelations: ds.listRelations,
  addRelation: vi.fn(),
  deleteRelation: vi.fn(),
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

import DataSourceManager from '@/pages/DataSourceManager.vue'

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

describe('导入入口', () => {
  it('工具栏主按钮「导入数据」打开向导，默认进入选择来源步', async () => {
    const wrapper = await mountPage()
    await clickButton(wrapper, '导入数据')
    expect(wrapper.text()).toContain('选择要导入的数据来源')
    // 两张来源卡片都在
    expect(wrapper.find('[data-test="source-card-file"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="source-card-db"]').exists()).toBe(true)
    // 未选来源时下一步不可点
    const next = findButtonByText(wrapper, '下一步')!
    expect(next.attributes('disabled')).toBeDefined()
  })

  it('空状态直接给出两张入口卡片，分别进入向导对应分支', async () => {
    ds.listSchemas.mockResolvedValue({ schemas: [], total: 0, has_outbound_knowledge_share: false })
    const wrapper = await mountPage()

    expect(wrapper.find('[data-test="empty-hero"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('还没有已注册的数据表')

    // 文件分支：上传卡片高亮
    await wrapper.find('[data-test="empty-entry-file"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="source-card-file"]').classes()).toContain('border-primary-500')
    // 取消后走数据库分支
    await clickButton(wrapper, '取消')
    await wrapper.find('[data-test="empty-entry-db"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="source-card-db"]').classes()).toContain('border-primary-500')
  })

  it('有数据表时不显示空状态卡片，向导默认关闭', async () => {
    const wrapper = await mountPage()
    expect(wrapper.find('[data-test="empty-hero"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="empty-entry-file"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('选择要导入的数据来源')
  })

  it('连接器行内「导入」打开向导并预选该连接器', async () => {
    ds.listConnectors.mockResolvedValue([CONNECTOR_ROW])
    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '导入')

    const radio = wrapper.find('input[aria-label="测试库"]')
    expect((radio.element as HTMLInputElement).checked).toBe(true)
    // 已选连接器：下一步可点
    expect(findButtonByText(wrapper, '下一步')!.attributes('disabled')).toBeUndefined()
  })
})

// ===== 向导交接 Schema 审核 =====

describe('向导解析完成后的交接', () => {
  const remoteTable = {
    table_name: 't1',
    row_count: 10,
    columns: [{ name: 'id', type: 'int' }],
    comment: '测试表',
    is_imported: false,
    imported_at: null,
  }

  it('数据库导入解析完成 → 打开现有 Schema 审核弹框；保存请求体不含 source_meta', async () => {
    ds.listConnectors.mockResolvedValue([CONNECTOR_ROW])
    ds.listRemoteTables.mockResolvedValue([remoteTable])
    ds.importTables.mockResolvedValue({
      schemas: [{
        table_name: 't1',
        description: '',
        source_info: 'mysql://c1/t1',
        columns: [{ name: 'id', semantic_name: 'ID', data_type: 'text', description: '' }],
        source_meta: { table_comment: '测试表', columns: [{ name: 'id', semantic_name_source: 'comment' }] },
      }],
    })
    ds.saveSchema.mockResolvedValue({ success: true, allowed_agent_ids: [] })

    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '导入')
    await clickButton(wrapper, '下一步')
    await flushPromises()
    await wrapper.find('[data-test="pick-checkbox"]').setValue(true)
    await clickButton(wrapper, '解析并继续（1 张表）')

    // 向导关闭，交接现有审核弹框
    expect(wrapper.text()).toContain('Schema 审核')
    expect(wrapper.find('[data-test="pick-checkbox"]').exists()).toBe(false)

    await clickButton(wrapper, '确认入库')
    expect(ds.saveSchema).toHaveBeenCalledTimes(1)
    const payload = ds.saveSchema.mock.calls[0][0]
    expect(payload.table_name).toBe('t1')
    expect(payload.source_meta).toBeUndefined()
  })

  it('导入未返回任何 schema 时提示完成并刷新列表，不打开审核', async () => {
    ds.listConnectors.mockResolvedValue([CONNECTOR_ROW])
    ds.listRemoteTables.mockResolvedValue([remoteTable])
    ds.importTables.mockResolvedValue({ schemas: [] })

    const wrapper = await mountPage()
    await clickButton(wrapper, '数据连接器')
    await clickButton(wrapper, '导入')
    await clickButton(wrapper, '下一步')
    await flushPromises()
    await wrapper.find('[data-test="pick-checkbox"]').setValue(true)
    await clickButton(wrapper, '解析并继续（1 张表）')

    expect(toastMock.success).toHaveBeenCalledWith('导入完成')
    expect(wrapper.text()).not.toContain('Schema 审核')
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

// ===== 关联数与关联推断 =====

describe('关联数与自动推断', () => {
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

  it('「自动推断关联」发送 { schemas: [...] } 完整表结构，不再发送表 ID 数组', async () => {
    ds.listSchemas.mockResolvedValue({
      schemas: [
        schemaRow(1, {
          summary: '客户表',
          metadata: {
            table_name: 'ta',
            columns: [{ name: 'a', semantic_name: '客户编号', data_type: 'text', description: '主键' }],
          },
        }),
        schemaRow(2, { metadata: { table_name: 'tb', columns: [] } }),
      ],
      total: 2,
      has_outbound_knowledge_share: false,
    })
    ds.inferRelations.mockResolvedValue([])
    const wrapper = await mountPage()
    await clickButton(wrapper, '管理关联关系')
    await clickButton(wrapper, '自动推断关联')

    expect(ds.inferRelations).toHaveBeenCalledTimes(1)
    expect(ds.inferRelations).toHaveBeenCalledWith([
      {
        table_name: 'ta',
        description: '客户表',
        columns: [{ name: 'a', semantic_name: '客户编号', data_type: 'text', description: '主键' }],
      },
      { table_name: 'tb', description: '', columns: [] },
    ])
  })
})
