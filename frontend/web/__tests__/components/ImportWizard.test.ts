/**
 * ImportWizard 向导交互测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ①②③④）
 *
 * 覆盖：① 下一步可用条件、多选文件去重、格式示例与模板下载、全部可导入直接进③、含需确认自动进②、关闭中止上传；
 * ② 文件：ok 折叠 / fixable·error 展开、error 默认不勾选且不可选、表头行切换后预览更新、
 *   「解析并继续」的请求数量与 header_row 取用户所选行、确认流逐张填充审核项；
 * ② 数据库：快捷入口直达②、已导入的表禁用、搜索、全选未导入、表注释 tooltip、逐表解析
 *   （每张一次 importTables）、停止/继续/单张重新解析、失败原因、解析途中关闭不再继续；
 * ③ 判重预检（同表名同来源命中 / 不同来源不命中 / repair 默认更新）、existing:true 不算入库、
 *   allowedAgentIds 与 agentName 透传；④ 事件转发（edit-table-agents 带 doc id、infer-relations 表名数组）、
 *   完成后先关闭再 emit finished。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

enableAutoUnmount(afterEach)

// ===== mocks =====

const api = vi.hoisted(() => ({
  uploadExcelStream: vi.fn(),
  confirmUploadStream: vi.fn(),
  listRemoteTables: vi.fn(),
  importTables: vi.fn(),
  getSchemaNameIndex: vi.fn(),
  listSchemas: vi.fn(),
  saveSchema: vi.fn(),
  updateSchema: vi.fn(),
}))

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('vue-toastification', () => ({
  useToast: () => toastMock,
}))

vi.mock('@/api/dataSource', async () => {
  const actual = await vi.importActual<typeof import('@/api/dataSource')>('@/api/dataSource')
  return {
    ...actual,
    uploadExcelStream: api.uploadExcelStream,
    confirmUploadStream: api.confirmUploadStream,
    listRemoteTables: api.listRemoteTables,
    importTables: api.importTables,
    getSchemaNameIndex: api.getSchemaNameIndex,
    listSchemas: api.listSchemas,
    saveSchema: api.saveSchema,
    updateSchema: api.updateSchema,
  }
})

import ImportWizard from '@/components/dataSource/ImportWizard.vue'
import ImportSourceStep from '@/components/dataSource/ImportSourceStep.vue'
import ImportReviewStep from '@/components/dataSource/ImportReviewStep.vue'
import ImportDoneStep from '@/components/dataSource/ImportDoneStep.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import type { ReviewItem } from '@/components/dataSource/reviewTypes'

// ===== 测试数据与工具 =====

const CONNECTORS = [
  { id: 'c1', name: '订单库', db_type: 'postgresql', host: '10.0.8.21', port: 5432, database_name: 'order_center', username: 'u', is_active: true, imported_tables: [], last_sync_at: null, created_at: '' },
  { id: 'c2', name: '营销库', db_type: 'mysql', host: '10.0.8.35', port: 3306, database_name: 'marketing', username: 'u', is_active: true, imported_tables: [], last_sync_at: null, created_at: '' },
]

function makeFile(name: string, content = 'x'): File {
  return new File([content], name, { lastModified: 1700000000000 })
}

/** 让 uploadExcelStream 捕获回调，测试里手动推进 SSE 事件 */
function captureUploadCallbacks() {
  const cbs: any[] = []
  const cancels: ReturnType<typeof vi.fn>[] = []
  api.uploadExcelStream.mockImplementation((_file: File, cb: any) => {
    cbs.push(cb)
    const cancel = vi.fn()
    cancels.push(cancel)
    return { cancel }
  })
  return { cbs, cancels }
}

function sheetOk() {
  return {
    sheet_name: '明细',
    verdict: 'ok',
    header_row: 1,
    issues: [],
    column_warnings: ['「金额」列：3 个值已自动换算'],
    raw_rows: [['订单编号', '金额'], ['SO-1', '100'], ['SO-2', '200'], ['SO-3', '300']],
  }
}

function sheetOk2(name = '回款') {
  return {
    sheet_name: name,
    verdict: 'ok',
    header_row: 1,
    issues: [],
    column_warnings: [],
    raw_rows: [['编号', '金额'], ['R-1', '10']],
  }
}

function sheetFixable() {
  return {
    sheet_name: '结算',
    verdict: 'fixable',
    header_row: 3,
    issues: ['检测到表头在第 3 行：第 1~2 行将被视为说明行丢弃。', '数据区存在 4 处合并单元格，导入时自动填充。'],
    column_warnings: [],
    raw_rows: [
      ['华东区结算表', '', ''],
      ['统计口径', '', ''],
      ['结算单号', '承运商', '状态'],
      ['JS-1', '顺丰', '已对账'],
      ['JS-2', '德邦', '待确认'],
    ],
  }
}

function sheetError() {
  return {
    sheet_name: '汇总',
    verdict: 'error',
    header_row: null,
    issues: ['表头行（第 2 行）存在合并单元格。'],
    column_warnings: [],
  }
}

const schemaOf = (name: string, sourceInfo = `file:/tmp/${name}.xlsx`) => ({
  table_name: name,
  description: '',
  source_info: sourceInfo,
  columns: [{ name: 'a', semantic_name: 'A', data_type: 'text', description: '' }],
})

const dbSchemaOf = (name: string) => ({
  table_name: name,
  description: '',
  source_info: `postgresql://10.0.8.21:5432/order_center/${name}`,
  columns: [{ name: 'id', semantic_name: 'ID', data_type: 'integer', description: '' }],
  connector_id: 'c1',
})

async function mountWizard(props: Record<string, any> = {}) {
  const wrapper = mount(ImportWizard, {
    attachTo: document.body,
    props: {
      visible: true,
      connectors: CONNECTORS,
      ...props,
    },
    global: { stubs: { teleport: true } },
  })
  await flushPromises()
  return wrapper
}

/**
 * ③④ 流程的挂载：不 stub teleport（VTU 的 teleport stub 会在向导每次重渲染时
 * 重建弹框内容组件，审核步跨渲染持有的保存循环会因此拿到已卸载的旧实例）。
 * 内容挂在 document.body 下，交互与断言直接用 body 查询。
 */
async function mountWizardLive(props: Record<string, any> = {}) {
  const wrapper = mount(ImportWizard, {
    attachTo: document.body,
    props: {
      visible: true,
      connectors: CONNECTORS,
      ...props,
    },
  })
  await flushPromises()
  return wrapper
}

function bodyEl<T extends HTMLElement = HTMLElement>(selector: string): T {
  const el = document.body.querySelector(selector)
  if (!el) throw new Error(`element not found in body: ${selector}`)
  return el as T
}

function bodyHas(selector: string): boolean {
  return document.body.querySelector(selector) !== null
}

async function bodyClickButton(text: string) {
  const btn = Array.from(document.body.querySelectorAll('button')).find(b => (b.textContent || '').trim() === text)
  if (!btn) throw new Error(`button not found in body: ${text}`)
  btn.click()
  await flushPromises()
}

/** 审核③当前批的 ReviewItem（向导通过 v-model 持有，组件实例实时接收） */
function reviewItemsOf(wrapper: ReturnType<typeof mount>): ReviewItem[] {
  return wrapper.findComponent(ImportReviewStep).props('items') as ReviewItem[]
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

function nextButton(wrapper: ReturnType<typeof mount>) {
  return wrapper.find('[data-test="wizard-next"]')
}

function continueButton(wrapper: ReturnType<typeof mount>) {
  return wrapper.find('[data-test="wizard-continue"]')
}

/** 文件分支：选来源 → 添加一个文件 → 用回调推进到 needs_confirmation → 自动进入 ② */
async function openCheckStep(sheets: any[]) {
  const { cbs } = captureUploadCallbacks()
  const wrapper = await mountWizard()
  await wrapper.find('[data-test="source-card-file"]').trigger('click')
  wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
  await flushPromises()
  cbs[0].onValidation(sheets)
  cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
  await flushPromises()
  return wrapper
}

/** 数据库分支（live 挂载）：选来源 → 下一步进② → 勾选表 → 解析并继续进③（importTables 的 mock 由调用方设置） */
async function openReviewViaDb(tableNames: string[], props: Record<string, any> = {}) {
  api.listRemoteTables.mockResolvedValue(TABLES)
  const wrapper = await mountWizardLive(props)
  ;(bodyEl('[data-test="source-card-db"]')).click()
  await flushPromises()
  await bodyClickButton('下一步')
  const pickBoxes = () => Array.from(document.body.querySelectorAll<HTMLInputElement>('[data-test="pick-checkbox"]'))
  for (const name of tableNames) {
    const idx = TABLES.findIndex(t => t.table_name === name)
    pickBoxes()[idx].click()
    await flushPromises()
  }
  await bodyClickButton(`解析并继续（${tableNames.length} 张表）`)
  return wrapper
}

const TABLES = [
  { table_name: 'customers', row_count: 3208, columns: [{ name: 'id', type: 'int' }], comment: '客户主数据：付费客户与企业客户的档案', is_imported: false, imported_at: null },
  { table_name: 'order_items', row_count: 402110, columns: [{ name: 'id', type: 'bigint' }, { name: 'qty', type: 'int' }], comment: '', is_imported: false, imported_at: null },
  { table_name: 'orders', row_count: -1, columns: [{ name: 'id', type: 'int' }], comment: '', is_imported: true, imported_at: '2026-11-05T14:18:00' },
]

/** 全 ok 单文件一路推进到③（live 挂载；可选带判重索引与展示信息；schemas 非空时推 complete 让文件到 done） */
async function openReviewWithOkFile(fileName: string, sheets: any[], schemas: any[], props: Record<string, any> = {}) {
  const { cbs } = captureUploadCallbacks()
  const wrapper = await mountWizardLive(props)
  ;(bodyEl('[data-test="source-card-file"]')).click()
  await flushPromises()
  wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile(fileName)])
  await flushPromises()
  cbs[0].onValidation(sheets)
  await flushPromises()
  schemas.forEach((schema, i) => {
    cbs[0].onSheetDone(i + 1, sheets.length, sheets[i].sheet_name, schema.table_name, schema)
  })
  if (schemas.length > 0) cbs[0].onComplete(schemas)
  await flushPromises()
  return { wrapper, cbs }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getSchemaNameIndex.mockResolvedValue({ success: true, tables: [] })
  api.listSchemas.mockResolvedValue({ schemas: [], total: 0 })
  api.saveSchema.mockResolvedValue({ success: true, doc_id: 1 })
  api.updateSchema.mockResolvedValue({ success: true })
})

afterEach(() => {
  const URLAny = URL as any
  if (URLAny.mockRestore) URLAny.mockRestore()
  delete URLAny.createObjectURL
  delete URLAny.revokeObjectURL
})

// ===== ① 选择来源 =====

describe('① 选择来源', () => {
  it('未选来源或未选连接器时下一步不可点；数据库分支选中连接器后可点', async () => {
    const wrapper = await mountWizard()
    expect(nextButton(wrapper).attributes('disabled')).toBeDefined()

    await wrapper.find('[data-test="source-card-db"]').trigger('click')
    await flushPromises()
    // 无预选时自动选中第一个连接器
    expect(nextButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('数据库分支未指定连接器且列表为空时，下一步不可点', async () => {
    const wrapper = await mountWizard({ connectors: [] })
    await wrapper.find('[data-test="source-card-db"]').trigger('click')
    await flushPromises()
    expect(nextButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('快捷入口：以 source+connectorId 打开时直达第②步并加载表列表，不停在①', async () => {
    api.listRemoteTables.mockResolvedValue(TABLES)
    const wrapper = await mountWizard({ source: 'db', connectorId: 'c1' })
    await flushPromises()

    expect(api.listRemoteTables).toHaveBeenCalledWith('c1')
    expect(wrapper.find('[data-test="pick-table"]').exists()).toBe(true)
    expect(nextButton(wrapper).exists()).toBe(false)
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)
  })

  it('可多选文件且按名称+大小+修改时间去重；解析中下一步禁用', async () => {
    captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    await flushPromises()

    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()
    expect(wrapper.findAll('[data-test="file-chip"]').length).toBe(2)
    // 解析进行中：下一步禁用并显示解析中
    expect(nextButton(wrapper).attributes('disabled')).toBeDefined()

    // 重复添加同名同大小文件不产生重复 chip
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    expect(wrapper.findAll('[data-test="file-chip"]').length).toBe(2)
  })

  it('拖拽上传不经卡片点击也会选中「上传文件」来源：需确认时自动进入②', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    // 拖拽只 emit add-files，不 emit update:source
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    cbs[0].onValidation([sheetFixable()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()

    // ②的文件检查分支（source='file' 才渲染）已出现，且没有停在①
    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-sheet="结算"]').exists()).toBe(true)
  })

  it('全部文件校验完成且含需确认文件时自动进入②（无需点下一步）', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    // 单文件 fixable：needs_confirmation 把文件置为 needs-confirm 后即自动进②
    cbs[0].onValidation([sheetFixable()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()

    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(false)
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)
    expect(wrapper.find('[data-sheet="结算"]').exists()).toBe(true)
    expect(continueButton(wrapper).text()).toContain('解析并继续（1 张表）')
  })

  it('仍有文件未出校验结果时不跳步', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()

    // A 全 ok 出校验并建审核项，但 B 还没轮到上传（idle）：不进③也不跳②，停在第①步
    cbs[0].onValidation([sheetOk()])
    await flushPromises()
    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(true)
    expect(wrapper.find('[data-sheet]').exists()).toBe(false)
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)

    // A 以 needs-confirm 结束后队列启动 B；B 出校验且需要确认（置 needs-confirm 后）才自动进入②
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()
    cbs[1].onValidation([sheetFixable()])
    cbs[1].onNeedsConfirmation('f2', 'b.csv')
    await flushPromises()
    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-sheet="结算"]').exists()).toBe(true)
  })

  it('展开格式示例并下载模板（UTF-8 BOM 的 CSV，与示例内容一致）', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { writable: true, configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { writable: true, configurable: true, value: revokeObjectURL })

    const wrapper = await mountWizard()
    expect(wrapper.find('[data-test="fmt-example"]').exists()).toBe(false)
    await wrapper.find('[data-test="toggle-example"]').trigger('click')
    expect(wrapper.find('[data-test="fmt-example"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('可以直接导入')

    createObjectURL.mockClear()
    await wrapper.find('[data-test="download-template"]').trigger('click')
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    const blob = (createObjectURL.mock.calls[0] as unknown as [Blob])[0]
    // jsdom 的 Blob 不带 text()、readAsText 会剥掉 BOM，改用 ArrayBuffer 校验首字节 EF BB BF
    const bytes = await new Promise<Uint8Array>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
      reader.onerror = () => reject(reader.error)
      reader.readAsArrayBuffer(blob)
    })
    expect([bytes[0], bytes[1], bytes[2]]).toEqual([0xef, 0xbb, 0xbf])
    const text = new TextDecoder('utf-8').decode(bytes.slice(3))
    expect(text).toContain('产品名称,数量,单价')
    expect(text).toContain('高精度无缝钢管 DN50,120,"5,860.00"')
    expect(revokeObjectURL).toHaveBeenCalled()
  })

  it('全部可导入的文件不在 ② 停留：校验结果一出即进入③并建「解析中」项，sheet_done 逐张填充', async () => {
    const { wrapper, cbs } = await openReviewWithOkFile('ok.xlsx', [sheetOk()], [])

    expect(bodyHas('[data-test="review-step"]')).toBe(true)
    const items = reviewItemsOf(wrapper)
    expect(items).toHaveLength(1)
    expect(items[0].status).toBe('parsing')
    expect(items[0].key).toContain('file:')
    expect(items[0].key.endsWith(':明细')).toBe(true)
    expect(items[0].sourceLabel).toBe('ok.xlsx · 明细')
    // 左列表用短来源名（工作表名），详情仍用完整来源
    expect(items[0].listLabel).toBe('明细')
    // 解析中的项是占位结构
    expect(items[0].schema.table_name).toBe('明细')
    expect(items[0].schema.columns).toEqual([])

    // sheet_done 带该表 schema：解析完一张就能审核一张
    cbs[0].onSheetDone(1, 1, '明细', '明细', schemaOf('明细', 'ok.xlsx'))
    await flushPromises()
    expect(reviewItemsOf(wrapper)[0].status).toBe('ready')
    expect(reviewItemsOf(wrapper)[0].schema.columns).toHaveLength(1)

    // complete 重复到达：已 ready 的项忽略
    cbs[0].onComplete([schemaOf('明细', 'ok.xlsx')])
    await flushPromises()
    expect(reviewItemsOf(wrapper)[0].status).toBe('ready')
    expect(reviewItemsOf(wrapper)[0].schema.description).toBe('')
  })

  it('关闭向导时中止进行中的上传', async () => {
    const { cancels } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()

    expect(cancels[0]).not.toHaveBeenCalled()
    await wrapper.setProps({ visible: false })
    expect(cancels[0]).toHaveBeenCalled()
  })

  it('页面在向导打开期间更新连接器（就地新建保存后自动选中）时同步选中', async () => {
    const wrapper = await mountWizard({ connectors: [CONNECTORS[0]] })
    await wrapper.find('[data-test="source-card-db"]').trigger('click')
    await flushPromises()

    await wrapper.setProps({ connectors: CONNECTORS, connectorId: 'c2' })
    await flushPromises()
    const radio = wrapper.find('input[aria-label="营销库"]')
    expect((radio.element as HTMLInputElement).checked).toBe(true)
  })

  it('解析中的文件 chip 显示「解析中」且移除按钮禁用', async () => {
    captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()

    const chip = wrapper.find('[data-test="file-chip"]')
    expect(chip.text()).toContain('解析中')
    const remove = chip.find('[data-test="remove-file"]')
    expect(remove.attributes('disabled')).toBeDefined()
  })

  it('解析途中关闭向导：不再开始下一张的上传，也不再交接审核', async () => {
    const { cbs, cancels } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()
    // 只有第一张开始上传
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(1)

    // 第一张解析中关闭向导，随后第一张结束
    await wrapper.setProps({ visible: false })
    cbs[0].onValidation([sheetFixable()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()

    expect(api.uploadExcelStream).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('finished')).toBeFalsy()
    expect(wrapper.emitted('edit-agents')).toBeFalsy()
    expect(cancels[0]).toHaveBeenCalled()
  })
})

// ===== ② 检查工作表（文件） =====

describe('② 检查工作表（文件）', () => {
  it('ok 折叠成一行，fixable / error 自动展开；无法导入的表默认不勾选且复选框禁用', async () => {
    const wrapper = await openCheckStep([sheetOk(), sheetFixable(), sheetError()])

    const okCard = wrapper.find('[data-sheet="明细"]')
    expect(okCard.text()).toContain('可导入')
    expect(okCard.find('[data-test="sheet-body"]').exists()).toBe(false)

    const fixableCard = wrapper.find('[data-sheet="结算"]')
    expect(fixableCard.text()).toContain('需确认')
    expect(fixableCard.find('[data-test="sheet-body"]').exists()).toBe(true)

    const errorCard = wrapper.find('[data-sheet="汇总"]')
    expect(errorCard.text()).toContain('无法导入')
    expect(errorCard.find('[data-test="sheet-body"]').exists()).toBe(true)
    const errorCheckbox = errorCard.find('[data-test="sheet-checkbox"]')
    expect((errorCheckbox.element as HTMLInputElement).checked).toBe(false)
    expect((errorCheckbox.element as HTMLInputElement).disabled).toBe(true)

    // ok 展开后显示自动换算提示；无警告时显示「结构符合要求」
    await okCard.find('[data-test="sheet-toggle"]').trigger('click')
    expect(okCard.text()).toContain('已自动换算')
  })

  it('点击其他行号切换表头行：预览随之更新，说明文案改为「将以第 N 行为表头」', async () => {
    const wrapper = await openCheckStep([sheetFixable()])
    const card = wrapper.find('[data-sheet="结算"]')

    // 默认表头第 3 行：预览表头是「结算单号」，第 1/2 行按钮带删除线
    expect(card.find('[data-test="sheet-preview"] thead').text()).toContain('结算单号')
    const row1 = card.find('[data-test="header-row-option"][data-row="1"]')
    expect(row1.classes()).toContain('line-through')

    // 切到第 2 行：预览表头变为该行内容，首行数据为原第 3 行
    await card.find('[data-test="header-row-option"][data-row="2"]').trigger('click')
    expect(card.find('[data-test="sheet-preview"] thead').text()).toContain('统计口径')
    expect(card.find('[data-test="sheet-preview"] tbody').text()).toContain('JS-1')
    expect(card.text()).toContain('将以第 2 行为表头')

    // 表头行不可选为数据行之外的越界值：只有 raw_rows.length 个按钮
    expect(card.findAll('[data-test="header-row-option"]').length).toBe(5)
    void row1
  })

  it('「解析并继续」按文件逐个确认：header_row 取用户所选行；进入③后确认流逐张填充', async () => {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const wrapper = await openCheckStep([sheetFixable(), sheetError()])
    const card = wrapper.find('[data-sheet="结算"]')
    // 用户把表头行改为第 2 行
    await card.find('[data-test="header-row-option"][data-row="2"]').trigger('click')

    await clickButton(wrapper, '解析并继续（1 张表）')
    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
    const payload = api.confirmUploadStream.mock.calls[0][0]
    expect(payload.file_id).toBe('f1')
    expect(payload.filename).toBe('a.xlsx')
    // error 表不进请求体；fixable 表头行为用户所选第 2 行且选中
    expect(payload.sheets).toEqual([
      { sheet_name: '结算', header_row: 2, selected: true },
    ])

    // 已进入③，所选工作表建了「解析中」项
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(true)
    const items = reviewItemsOf(wrapper)
    expect(items).toHaveLength(1)
    expect(items[0].status).toBe('parsing')
    expect(items[0].sourceLabel).toBe('a.xlsx · 结算')

    // 确认流 sheet_done 带该表 schema：解析完一张就能审核一张
    confirmCbs[0].onSheetDone(1, 1, '结算', '结算', schemaOf('结算', 'a.xlsx'))
    await flushPromises()
    const filled = reviewItemsOf(wrapper)
    expect(filled[0].status).toBe('ready')
    expect(filled[0].schema.table_name).toBe('结算')

    // complete 兜底：已 ready 的项忽略重复到达
    confirmCbs[0].onComplete([schemaOf('结算', 'a.xlsx')])
    await flushPromises()
    expect(reviewItemsOf(wrapper)[0].status).toBe('ready')
  })

  it('③ 确认流进行中点「上一步」：剩余文件不再提交确认', async () => {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizardLive()
    ;(bodyEl('[data-test="source-card-file"]')).click()
    await flushPromises()
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()
    cbs[0].onValidation([sheetFixable()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()
    cbs[1].onValidation([sheetFixable()])
    cbs[1].onNeedsConfirmation('f2', 'b.csv')
    await flushPromises()

    // 进入③，第一个文件的确认请求挂起
    await bodyClickButton('解析并继续（2 张表）')
    expect(bodyHas('[data-test="review-step"]')).toBe(true)
    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)

    // 挂起期间点「上一步」，再放行第一个请求
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(bodyHas('[data-test="review-step"]')).toBe(false)
    confirmCbs[0].onComplete([schemaOf('结算', 'a.xlsx')])
    await flushPromises()

    // 只提交过第一个文件，剩余文件的确认被阻断
    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
  })

  it('确认请求里每张非 error 工作表只出现一次：勾选的 selected:true，未勾选的 selected:false 不重复', async () => {
    api.confirmUploadStream.mockImplementation(() => ({ cancel: vi.fn() }))
    const fixable2 = { ...sheetFixable(), sheet_name: '回款' }
    const wrapper = await openCheckStep([sheetFixable(), fixable2])
    // 勾掉「回款」
    await wrapper.findAll('[data-test="sheet-checkbox"]')[1].setValue(false)
    await clickButton(wrapper, '解析并继续（1 张表）')

    const payload = api.confirmUploadStream.mock.calls[0][0]
    expect(payload.sheets).toEqual([
      { sheet_name: '结算', header_row: 3, selected: true },
      { sheet_name: '回款', header_row: 3, selected: false },
    ])
  })

  it('ok+error 工作簿：校验结果不建审核项，needs_confirmation 后留在②，错误工作表展开且不可勾选', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('mixed.xlsx')])
    await flushPromises()

    // (b) 存在非 ok 工作表：onFileValidated 不再建审核项（旧实现 ok+error 会直接进③丢掉 error 表）
    cbs[0].onValidation([sheetOk(), sheetError()])
    await flushPromises()
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)

    // 后端 confirm_on_error 协商返回 needs_confirmation：置 needs-confirm 后自动进入②（无需点下一步）
    cbs[0].onNeedsConfirmation('f1', 'mixed.xlsx')
    await flushPromises()
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)

    // ②：错误工作表自动展开、默认不勾选且复选框禁用；继续计数只含 ok 表
    const errorCard = wrapper.find('[data-sheet="汇总"]')
    expect(errorCard.find('[data-test="sheet-body"]').exists()).toBe(true)
    const errorCheckbox = errorCard.find('[data-test="sheet-checkbox"]')
    expect((errorCheckbox.element as HTMLInputElement).checked).toBe(false)
    expect((errorCheckbox.element as HTMLInputElement).disabled).toBe(true)
    expect(continueButton(wrapper).text()).toContain('解析并继续（1 张表）')

    // 确认后进③，只有那张可导入表
    api.confirmUploadStream.mockImplementation(() => ({ cancel: vi.fn() }))
    await clickButton(wrapper, '解析并继续（1 张表）')
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(true)
    expect(reviewItemsOf(wrapper)).toHaveLength(1)
    expect(reviewItemsOf(wrapper)[0].sourceLabel).toBe('mixed.xlsx · 明细')
  })

  it('上传请求 FormData 带 confirm_on_error=1（ok+error 混合簿停到确认的能力协商；旧后端忽略）', async () => {
    const actual = await vi.importActual<typeof import('@/api/dataSource')>('@/api/dataSource')
    const fetchMock = vi.fn().mockResolvedValue(new Response('data: {"type":"connected"}\n\n', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    try {
      actual.uploadExcelStream(makeFile('a.xlsx'), { onComplete: () => {}, onError: () => {} })
      await flushPromises()
      const call = fetchMock.mock.calls[0]
      expect(String(call[0])).toContain('/upload')
      const formData = call[1].body as FormData
      expect(formData.get('confirm_on_error')).toBe('1')
      expect(formData.get('file')).toBeTruthy()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  /** 已确认文件（有 fileId）的批次：结算已出结果、明细停止。R30 继续解析/重新解析请求体断言共用 */
  async function openConfirmedBatchWithStoppedItem() {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const wrapper = await openCheckStep([sheetFixable(), sheetOk()])
    await bodyClickButton('解析并继续（2 张表）')
    // 结算先出结果，明细仍在解析时停止
    confirmCbs[0].onSheetDone(1, 2, '结算', '结算', schemaOf('结算', 'a.xlsx'))
    await flushPromises()
    ;(bodyEl('[data-test="review-stop-parsing"]')).click()
    await flushPromises()
    api.confirmUploadStream.mockClear()
    return { wrapper, confirmCbs }
  }

  it('已确认文件停止后点「继续解析」：confirm 请求 sheets 与首次选择一致、parse_sheets 只含停止的工作表', async () => {
    const { wrapper, confirmCbs } = await openConfirmedBatchWithStoppedItem()
    ;(bodyEl('[data-test="review-resume-parsing"]')).click()
    await flushPromises()

    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
    const payload = api.confirmUploadStream.mock.calls[0][0]
    expect(payload.file_id).toBe('f1')
    expect(payload.parse_sheets).toEqual(['明细'])
    // sheets 与首次确认一致（都保持选中）：规范化派生文件保持完整，已入库的表取数不受影响
    expect(payload.sheets).toEqual([
      { sheet_name: '结算', header_row: 3, selected: true },
      { sheet_name: '明细', header_row: 1, selected: true },
    ])
    // 放行确认流：只有明细回到解析并被填充，已就绪的结算忽略重复结果
    confirmCbs[1].onSheetDone(1, 1, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
  })

  it('已确认文件停止后单张「重新解析」：parse_sheets 只含该工作表、其余 sheet 保持选中', async () => {
    await openConfirmedBatchWithStoppedItem()
    ;(Array.from(document.body.querySelectorAll('[data-test="review-item"]'))[1] as HTMLElement).click()
    await flushPromises()
    ;(bodyEl('[data-test="review-reparse"]')).click()
    await flushPromises()

    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
    const payload = api.confirmUploadStream.mock.calls[0][0]
    expect(payload.parse_sheets).toEqual(['明细'])
    expect(payload.sheets.map((s: any) => [s.sheet_name, s.selected])).toEqual([['结算', true], ['明细', true]])
  })

  it('取消勾选后计数随之变化，全不选时解析并继续禁用', async () => {
    const wrapper = await openCheckStep([sheetFixable()])
    expect(continueButton(wrapper).attributes('disabled')).toBeUndefined()

    await wrapper.find('[data-test="sheet-checkbox"]').setValue(false)
    await flushPromises()
    expect(continueButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('单个待确认文件点「重新选择文件」：移除该文件并回到第①步', async () => {
    const wrapper = await openCheckStep([sheetFixable()])
    await clickButton(wrapper, '重新选择文件')
    expect(wrapper.text()).toContain('选择要导入的数据来源')
    expect(wrapper.findAll('[data-test="file-chip"]').length).toBe(0)
  })

  it('多个待确认文件点「重新选择文件」：移除该文件并留在第②步', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()
    cbs[0].onValidation([sheetFixable()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()
    // 第一张结束后队列才启动第二张
    cbs[1].onValidation([sheetError()])
    cbs[1].onNeedsConfirmation('f2', 'b.csv')
    await flushPromises()

    // 第一组（a.xlsx）的按钮在 DOM 顺序在前
    await clickButton(wrapper, '重新选择文件')
    expect(wrapper.text()).toContain('解析并继续')
    expect(wrapper.text()).not.toContain('a.xlsx')
    expect(wrapper.find('[data-sheet="结算"]').exists()).toBe(false)
    expect(wrapper.find('[data-sheet="汇总"]').exists()).toBe(true)
  })

  it('表头行可选行号限制在前 10 行（与后端 header_row 上限一致），预览不受影响', async () => {
    const wide = {
      sheet_name: '宽表',
      verdict: 'fixable',
      header_row: 1,
      issues: ['检测到表头在第 1 行。'],
      column_warnings: [],
      raw_rows: Array.from({ length: 15 }, (_, i) => [`列${i + 1}`, '']),
    }
    const wrapper = await openCheckStep([wide])
    expect(wrapper.findAll('[data-test="header-row-option"]').length).toBe(10)

    // 切到第 10 行：预览取第 11 行起的数据（预览不受可选范围限制）
    await wrapper.find('[data-test="header-row-option"][data-row="10"]').trigger('click')
    expect(wrapper.find('[data-test="sheet-preview"] tbody').text()).toContain('列11')
  })

  it('sheet_done 不带 schema 时 complete 兜底补齐（老后端）；仍缺的置未解析', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    cbs[0].onValidation([sheetOk(), sheetOk2()])
    await flushPromises()
    expect(reviewItemsOf(wrapper)).toHaveLength(2)

    // 老后端 sheet_done 不带 schema：记录返回表名，项保持解析中
    cbs[0].onSheetDone(1, 2, '明细', '明细', undefined)
    await flushPromises()
    let items = reviewItemsOf(wrapper)
    expect(items.map(it => it.status)).toEqual(['parsing', 'parsing'])
    expect(items[0].schema.table_name).toBe('明细')

    // complete 只带第一张：第二张仍缺 → stopped
    cbs[0].onComplete([schemaOf('明细', 'a.xlsx')])
    await flushPromises()
    items = reviewItemsOf(wrapper)
    expect(items.map(it => it.status)).toEqual(['ready', 'stopped'])
    expect(items[1].schema.table_name).toBe('回款')
  })

  it('文件来源停止解析：中止上传流并停止未出结果的项；继续解析重新上传，只填充 stopped 项', async () => {
    const { cbs, cancels } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    cbs[0].onValidation([sheetOk(), sheetOk2()])
    await flushPromises()
    cbs[0].onSheetDone(1, 2, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    await flushPromises()

    ;(bodyEl('[data-test="review-stop-parsing"]')).click()
    await flushPromises()
    expect(cancels[0]).toHaveBeenCalled()
    let items = reviewItemsOf(wrapper)
    expect(items.map(it => it.status)).toEqual(['ready', 'stopped'])
    // 进度行显示已停止
    expect(bodyEl('[data-test="review-progress"]').textContent).toContain('已停止')

    // 继续解析 = 重新上传该文件
    ;(bodyEl('[data-test="review-resume-parsing"]')).click()
    await flushPromises()
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(2)

    // 重新校验不产生重复项；已 ready 的项忽略重复到达的结果
    cbs[1].onValidation([sheetOk(), sheetOk2()])
    await flushPromises()
    expect(reviewItemsOf(wrapper)).toHaveLength(2)
    const duplicate = { ...schemaOf('明细', 'a.xlsx'), description: '重复到达' }
    cbs[1].onSheetDone(1, 2, '明细', '明细', duplicate)
    cbs[1].onSheetDone(2, 2, '回款', '回款', schemaOf('回款', 'a.xlsx'))
    cbs[1].onComplete([schemaOf('明细', 'a.xlsx'), schemaOf('回款', 'a.xlsx')])
    await flushPromises()

    items = reviewItemsOf(wrapper)
    expect(items.map(it => it.status)).toEqual(['ready', 'ready'])
    expect(items[0].schema.description).toBe('')
  })

  it('重复表预检：同表名同来源命中标「已存在」，不同来源不命中', async () => {
    api.getSchemaNameIndex.mockResolvedValue({ success: true, tables: [
      { doc_id: 5, table_name: '明细', source_info: 'a.xlsx' },
      { doc_id: 6, table_name: '回款', source_info: 'b.xlsx' },
    ] })
    const { wrapper } = await openReviewWithOkFile(
      'a.xlsx',
      [sheetOk(), sheetOk2()],
      [schemaOf('明细', 'a.xlsx'), schemaOf('回款', 'a.xlsx')],
    )

    const items = reviewItemsOf(wrapper)
    expect(items[0].existing).toEqual({ docId: 5, choice: 'skip' })
    // 回款：表名命中但来源不同（a.xlsx ≠ b.xlsx）→ 不算已存在
    expect(items[1].existing).toBeNull()
    // 左列表进度行显示已存在计数
    expect(bodyEl('[data-test="review-progress"]').textContent).toContain('，1 张已存在')
  })

  it('已存在项拉取展示信息：导入时间、现有字段数与来源失效状态', async () => {
    api.getSchemaNameIndex.mockResolvedValue({ success: true, tables: [
      { doc_id: 5, table_name: '明细', source_info: 'a.xlsx' },
    ] })
    api.listSchemas.mockResolvedValue({
      schemas: [{
        id: 5,
        title: '[数据表] 明细',
        source_type: 'data_analysis_schema',
        metadata: { columns: [{ name: '订单编号' }, { name: '金额' }] },
        created_at: '2026-11-05T14:18:00',
        source_status: 'missing',
      }],
      total: 1,
    })
    const { wrapper } = await openReviewWithOkFile('a.xlsx', [sheetOk()], [schemaOf('明细', 'a.xlsx')])

    expect(api.listSchemas).toHaveBeenCalledWith({ page: 1, pageSize: 100, keyword: '明细' })
    const existing = reviewItemsOf(wrapper)[0].existing
    expect(existing).toMatchObject({
      docId: 5,
      choice: 'skip',
      importedAt: '2026-11-05 14:18',
      registeredCols: 2,
      registeredColumnNames: ['订单编号', '金额'],
      sourceMissing: true,
    })
    // 本次上传的列 a 不在已注册表里 → 标为新增字段
    expect(existing!.newColumns).toEqual(['a'])
  })

  it('晚到的已存在项补取展示信息：每个 docId 查到后才记录，会再次发起查询', async () => {
    api.getSchemaNameIndex.mockResolvedValue({ success: true, tables: [
      { doc_id: 5, table_name: '明细', source_info: 'file:/tmp/明细.xlsx' },
      { doc_id: 6, table_name: '回款', source_info: 'file:/tmp/回款.xlsx' },
    ] })
    api.listSchemas.mockImplementation(async (opts: { keyword: string }) => ({
      schemas: opts.keyword === '明细'
        ? [{ id: 5, title: '[数据表] 明细', source_type: 'data_analysis_schema', metadata: { columns: [{ name: '订单编号' }] }, created_at: '2026-11-05T14:18:00', source_status: 'ok' }]
        : opts.keyword === '回款'
          ? [{ id: 6, title: '[数据表] 回款', source_type: 'data_analysis_schema', metadata: { columns: [{ name: '编号' }] }, created_at: '2026-11-06T09:00:00', source_status: 'ok' }]
          : [],
      total: 1,
    }))
    // 只推进到校验结果，解析结果由测试手动逐张下发
    const { wrapper, cbs } = await openReviewWithOkFile('a.xlsx', [sheetOk(), sheetOk2()], [])
    await flushPromises()
    expect(api.listSchemas).not.toHaveBeenCalled()

    // 第一张的已存在信息取到
    cbs[0].onSheetDone(1, 2, '明细', '明细', schemaOf('明细'))
    await flushPromises()
    expect(api.listSchemas).toHaveBeenCalledTimes(1)
    expect(api.listSchemas.mock.calls[0][0].keyword).toBe('明细')

    // 晚到的第二张也是已存在项：docId 不在已取集合，再次发起展示信息查询
    cbs[0].onSheetDone(2, 2, '回款', '回款', schemaOf('回款'))
    await flushPromises()
    expect(api.listSchemas).toHaveBeenCalledTimes(2)
    expect(api.listSchemas).toHaveBeenLastCalledWith({ page: 1, pageSize: 100, keyword: '回款' })
    expect(reviewItemsOf(wrapper)[1].existing).toMatchObject({
      docId: 6,
      choice: 'skip',
      importedAt: '2026-11-06 09:00',
      registeredCols: 1,
    })
  })

  it('repair 入口：table_name 相同的解析结果默认选「更新字段」并标来源失效', async () => {
    const { wrapper } = await openReviewWithOkFile(
      'a.xlsx',
      [sheetOk(), sheetOk2()],
      [schemaOf('明细', 'a.xlsx'), schemaOf('回款', 'a.xlsx')],
      { repair: { docId: 77, tableName: '明细' } },
    )

    const items = reviewItemsOf(wrapper)
    expect(items[0].existing).toEqual({ docId: 77, choice: 'update', sourceMissing: true })
    expect(items[1].existing).toBeNull()
  })
})

// ===== ② 选择数据表（数据库） =====

describe('② 选择数据表（数据库）', () => {
  async function openPickStep() {
    api.listRemoteTables.mockResolvedValue(TABLES)
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-db"]').trigger('click')
    await flushPromises()
    await clickButton(wrapper, '下一步')
    await flushPromises()
    return wrapper
  }

  it('展示行数千分位、字段数；已导入的表灰显、复选框禁用并显示时间', async () => {
    const wrapper = await openPickStep()
    const rows = wrapper.findAll('[data-test="pick-table"] tbody tr')
    expect(rows.length).toBe(3)
    expect(rows[0].text()).toContain('3,208')
    expect(rows[1].text()).toContain('402,110')
    expect(rows[1].text()).toContain('2')
    // row_count=-1 显示「—」
    expect(rows[2].text()).toContain('—')

    const importedCheckbox = rows[2].find('[data-test="pick-checkbox"]')
    expect((importedCheckbox.element as HTMLInputElement).disabled).toBe(true)
    expect(importedCheckbox.attributes('aria-label')).toContain('已导入')
    expect(rows[2].text()).toContain('已导入')
    expect(rows[2].text()).toContain('2026-11-05 14:18')
  })

  it('表注释跟在表名后，悬浮显示全文（BaseTable 列 tooltip）', async () => {
    const wrapper = await openPickStep()
    const commentCell = wrapper.find('td[title="客户主数据：付费客户与企业客户的档案"]')
    expect(commentCell.exists()).toBe(true)
    expect(commentCell.text()).toContain('客户主数据：付费客户与企业客户的档案')
    // 无注释的表不显示
    expect(wrapper.find('[data-test="pick-table"] tbody tr').text()).not.toContain('undefined')
  })

  it('支持按表名或表注释搜索', async () => {
    const wrapper = await openPickStep()
    const search = wrapper.find('[data-test="pick-search"]')

    // 按表名搜
    await search.setValue('order')
    await flushPromises()
    expect(wrapper.findAll('[data-test="pick-table"] tbody tr').length).toBe(2)

    // 按表注释搜
    await search.setValue('客户')
    await flushPromises()
    const rows = wrapper.findAll('[data-test="pick-table"] tbody tr')
    expect(rows.length).toBe(1)
    expect(rows[0].text()).toContain('customers')

    await search.setValue('不存在')
    await flushPromises()
    expect(wrapper.find('[data-test="pick-table"]').text()).toContain('没有匹配的表')
  })

  it('「全选未导入」只选中未导入的表；再点一次取消', async () => {
    const wrapper = await openPickStep()
    await wrapper.find('[data-test="select-all-unimported"]').trigger('change')
    await flushPromises()

    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 2 张')
    const checkboxes = wrapper.findAll('[data-test="pick-checkbox"]')
    expect((checkboxes[0].element as HTMLInputElement).checked).toBe(true)
    expect((checkboxes[1].element as HTMLInputElement).checked).toBe(true)
    // 已导入的表不会被选中
    expect((checkboxes[2].element as HTMLInputElement).checked).toBe(false)

    await wrapper.find('[data-test="select-all-unimported"]').trigger('change')
    await flushPromises()
    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 0 张')
  })

  it('切换单张表；已导入的表勾选入口兜底不可选', async () => {
    const wrapper = await openPickStep()
    await wrapper.findAll('[data-test="pick-checkbox"]')[0].setValue(true)
    await flushPromises()
    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 1 张')
    expect(continueButton(wrapper).attributes('disabled')).toBeUndefined()

    // 已导入表：disabled 复选框无法触发 change；直接改值也应被拒绝
    const imported = wrapper.findAll('[data-test="pick-checkbox"]')[2]
    ;(imported.element as HTMLInputElement).checked = true
    await imported.trigger('change')
    await flushPromises()
    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 1 张')
  })

  it('「解析并继续」建「解析中」项进入③，逐表解析：每张表单独调用一次 importTables', async () => {
    const resolvers: Array<() => void> = []
    api.importTables.mockImplementation((_id: string, tables: string[]) =>
      new Promise(resolve => { resolvers.push(() => resolve({ schemas: [dbSchemaOf(tables[0])] })) }))

    const wrapper = await openReviewViaDb(['customers', 'order_items'])
    const itemsNow = () => reviewItemsOf(wrapper).map(it => ({ status: it.status, key: it.key, label: it.sourceLabel }))

    // 两项都是解析中，一次只调用一张
    expect(itemsNow()).toEqual([
      { status: 'parsing', key: 'db:c1:customers', label: '订单库 · customers' },
      { status: 'parsing', key: 'db:c1:order_items', label: '订单库 · order_items' },
    ])
    expect(api.importTables).toHaveBeenCalledTimes(1)
    expect(api.importTables.mock.calls[0]).toEqual(['c1', ['customers']])
    // 左列表用短来源名（连接器名）
    expect(reviewItemsOf(wrapper)[0].listLabel).toBe('订单库')

    resolvers[0]()
    await flushPromises()
    // 第一张就绪后才开始第二张
    expect(api.importTables).toHaveBeenCalledTimes(2)
    expect(api.importTables.mock.calls[1]).toEqual(['c1', ['order_items']])
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'parsing'])
    expect(reviewItemsOf(wrapper)[0].schema.columns).toHaveLength(1)

    resolvers[1]()
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
  })

  it('停止解析：未开始的项立即停止，正在解析的那张返回后照常填好；继续解析只补未解析项', async () => {
    let resolveFirst!: (v: unknown) => void
    api.importTables.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    api.importTables.mockResolvedValueOnce({ schemas: [dbSchemaOf('order_items')] })
    const wrapper = await openReviewViaDb(['customers', 'order_items'])
    await flushPromises()
    expect(api.importTables).toHaveBeenCalledTimes(1)

    ;(bodyEl('[data-test="review-stop-parsing"]')).click()
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['parsing', 'stopped'])
    // 第一张仍在解析中，进度行还显示「正在解析」
    expect(bodyEl('[data-test="review-progress"]').textContent).toContain('正在解析')

    // 正在解析的那张返回后照常填好，随后进度行转为「已停止」
    resolveFirst({ schemas: [dbSchemaOf('customers')] })
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'stopped'])
    expect(bodyEl('[data-test="review-progress"]').textContent).toContain('已停止')

    // 继续解析：只对 stopped 项按顺序重新解析
    ;(bodyEl('[data-test="review-resume-parsing"]')).click()
    await flushPromises()
    expect(api.importTables).toHaveBeenCalledTimes(2)
    expect(api.importTables.mock.calls[1]).toEqual(['c1', ['order_items']])
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
  })

  it('单张失败显示原因，可单独重新解析', async () => {
    api.importTables.mockRejectedValueOnce(new Error('请检查连接和所选表的读取权限'))
    api.importTables.mockResolvedValueOnce({ schemas: [dbSchemaOf('order_items')] })
    const wrapper = await openReviewViaDb(['customers', 'order_items'])
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['stopped', 'ready'])

    // 失败原因显示在该表详情里
    ;(Array.from(document.body.querySelectorAll('[data-test="review-item"]'))[0] as HTMLElement).click()
    await flushPromises()
    expect(bodyEl('[data-test="review-stopped-error"]').textContent).toBe('请检查连接和所选表的读取权限')

    // 只重解析这一张
    api.importTables.mockResolvedValueOnce({ schemas: [dbSchemaOf('customers')] })
    ;(bodyEl('[data-test="review-reparse"]')).click()
    await flushPromises()
    expect(api.importTables).toHaveBeenCalledTimes(3)
    expect(api.importTables.mock.calls[2]).toEqual(['c1', ['customers']])
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
  })

  it('解析途中关闭向导：当前请求返回后不再继续，也不再改动任何状态', async () => {
    let resolveFirst!: (v: unknown) => void
    api.importTables.mockImplementation(() => new Promise(resolve => { resolveFirst = resolve }))
    const wrapper = await openReviewViaDb(['customers', 'order_items'])
    await flushPromises()
    expect(api.importTables).toHaveBeenCalledTimes(1)
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['parsing', 'parsing'])

    await wrapper.setProps({ visible: false })
    resolveFirst({ schemas: [dbSchemaOf('customers')] })
    await flushPromises()

    expect(api.importTables).toHaveBeenCalledTimes(1)
    // 弹框已关闭，请求返回后也不再改动任何界面状态
    expect(bodyHas('[data-test="review-step"]')).toBe(false)
    expect(wrapper.emitted('finished')).toBeFalsy()
  })

  it('saveSchema 返回 existing:true 不算入库：标为已存在回到待审核并提示，全部落定后切④', async () => {
    api.importTables.mockResolvedValue({ schemas: [dbSchemaOf('customers')] })
    api.saveSchema.mockResolvedValue({ success: true, doc_id: 9, existing: true })
    const wrapper = await openReviewViaDb(['customers'])

    ;(bodyEl('[data-test="review-save-all"]')).click()
    await flushPromises()

    expect(toastMock.warning).toHaveBeenCalledWith('这张表已经注册过，请选择跳过或更新字段')
    expect(api.saveSchema).toHaveBeenCalledTimes(1)
    // 全部落定（选跳过的已存在表）→ 已切到④，汇总计为跳过
    const done = wrapper.findComponent(ImportDoneStep)
    expect(done.exists()).toBe(true)
    const finalItems = done.props('items') as ReviewItem[]
    expect(finalItems[0].status).toBe('ready')
    expect(finalItems[0].existing).toEqual({ docId: 9, choice: 'skip' })
    expect(finalItems[0].docId).toBeUndefined()
    expect(done.find('[data-test="done-stats"]').text()).toContain('跳过')
  })

  it('allowedAgentIds 与 agentName 原样透传给③④', async () => {
    api.importTables.mockResolvedValue({ schemas: [dbSchemaOf('customers')] })
    const agentName = (id: string) => (id === 'sales' ? '销售助手' : undefined)
    const wrapper = await openReviewViaDb(['customers'], { allowedAgentIds: ['sales'], agentName })

    const stepComp = wrapper.findComponent(ImportReviewStep)
    expect(stepComp.props('allowedAgentIds')).toEqual(['sales'])
    expect(stepComp.props('agentName')).toBe(agentName)
    expect(bodyEl('[data-test="review-scope-label"]').textContent).toBe('销售助手')

    ;(bodyEl('[data-test="review-save-all"]')).click()
    await flushPromises()
    const done = wrapper.findComponent(ImportDoneStep)
    expect(done.exists()).toBe(true)
    expect(done.props('allowedAgentIds')).toEqual(['sales'])
    expect(done.props('agentName')).toBe(agentName)
  })

  it('④ 事件转发：③ 更改转 edit-agents；④ 设置带 doc id、推断带本批表名数组、完成后先关闭再 emit finished', async () => {
    api.importTables.mockImplementation((_id: string, tables: string[]) =>
      Promise.resolve({ schemas: [dbSchemaOf(tables[0])] }))
    const wrapper = await openReviewViaDb(['customers', 'order_items'])

    ;(bodyEl('[data-test="review-edit-agents"]')).click()
    await flushPromises()
    expect(wrapper.emitted('edit-agents')).toBeTruthy()

    ;(bodyEl('[data-test="review-save-all"]')).click()
    await flushPromises()

    const done = wrapper.findComponent(ImportDoneStep)
    expect(done.exists()).toBe(true)

    // edit-table-agents：payload 为本批新入库的代表性表，带已入库的 doc id
    const item = (done.props('items') as ReviewItem[])[0]
    expect(item.status).toBe('saved')
    expect(item.docId).toBe(1)
    done.vm.$emit('edit-agents', item)
    await flushPromises()
    expect(wrapper.emitted('edit-table-agents')![0][0]).toBe(item)

    // infer-relations：本批已入库（saved/updated）的表名数组
    done.vm.$emit('infer-relations')
    await flushPromises()
    expect(wrapper.emitted('infer-relations')![0][0]).toEqual(['customers', 'order_items'])

    // 完成：先关闭向导（update:visible=false）再 emit finished
    done.vm.$emit('close')
    await flushPromises()
    expect(wrapper.emitted('update:visible')![0]).toEqual([false])
    expect(wrapper.emitted('finished')).toBeTruthy()
  })

  it('获取表列表失败时 toast 提示，向导不关闭', async () => {
    api.listRemoteTables.mockRejectedValue(new Error('连接失败'))
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-db"]').trigger('click')
    await flushPromises()
    await clickButton(wrapper, '下一步')
    await flushPromises()

    expect(toastMock.error).toHaveBeenCalledWith('连接失败')
    expect(wrapper.text()).toContain('选择数据表')
  })

  it('切换连接器后清空已选并重新加载表列表', async () => {
    api.listRemoteTables.mockResolvedValueOnce(TABLES)
    const wrapper = await openPickStep()
    await wrapper.findAll('[data-test="pick-checkbox"]')[0].setValue(true)
    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 1 张')

    api.listRemoteTables.mockResolvedValueOnce([])
    await wrapper.find('[data-test="pick-connector-select"]').setValue('c2')
    await flushPromises()

    expect(api.listRemoteTables).toHaveBeenLastCalledWith('c2')
    expect(wrapper.find('[data-test="picked-count"]').text()).toContain('已选 0 张')
  })
})

// ===== 上一步回退与重建（不重新解析） =====

describe('上一步回退与重建', () => {
  it('all-ok 文件进③ → 上一步回① → 「下一步」可用 → 点击回到③同一张表待审核，期间无新上传', async () => {
    const { wrapper } = await openReviewWithOkFile('ok.xlsx', [sheetOk()], [schemaOf('明细', 'ok.xlsx')])
    await flushPromises()
    expect(reviewItemsOf(wrapper)[0].status).toBe('ready')

    // 上一步：清空审核项回到①
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(false)
    expect((bodyEl('[data-test="wizard-next"]') as HTMLButtonElement).disabled).toBe(false)

    // 下一步：用解析缓存重建，直接回到③，同一张表待审核
    await bodyClickButton('下一步')
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(true)
    const items = reviewItemsOf(wrapper)
    expect(items).toHaveLength(1)
    expect(items[0].status).toBe('ready')
    expect(items[0].schema.table_name).toBe('明细')
    expect(items[0].schema.columns).toHaveLength(1)
    // 未重新触发上传（不重新解析）
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(1)
  })

  it('A(all-ok)+B(需确认)：③ → 上一步 → 解析并继续 → ③ 同时含 A、B 的表', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizardLive()
    ;(bodyEl('[data-test="source-card-file"]')).click()
    await flushPromises()
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.xlsx', 'yy')])
    await flushPromises()
    // A 全 ok：建项并解析完成（写入缓存）
    cbs[0].onValidation([sheetOk()])
    cbs[0].onSheetDone(1, 1, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    cbs[0].onComplete([schemaOf('明细', 'a.xlsx')])
    await flushPromises()
    // B 需确认：校验与 needs_confirmation 到达后自动进入②
    cbs[1].onValidation([sheetFixable()])
    cbs[1].onNeedsConfirmation('f2', 'b.xlsx')
    await flushPromises()
    expect(bodyHas('[data-sheet="结算"]')).toBe(true)

    // 确认流开始（B 项 parsing）进入③
    api.confirmUploadStream.mockImplementation(() => ({ cancel: vi.fn() }))
    await bodyClickButton('解析并继续（1 张表）')
    expect(reviewItemsOf(wrapper).map(it => it.schema.table_name)).toEqual(['明细', '结算'])

    // 上一步回②，再解析并继续：A 从缓存重建
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(bodyHas('[data-sheet="结算"]')).toBe(true)
    await bodyClickButton('解析并继续（1 张表）')
    const items = reviewItemsOf(wrapper)
    expect(items).toHaveLength(2)
    const byTable = Object.fromEntries(items.map(it => [it.schema.table_name, it]))
    expect(byTable['明细'].status).toBe('ready')
    expect(byTable['明细'].schema.columns).toHaveLength(1)
    expect(byTable['结算'].status).toBe('parsing')
    // A、B 各上传一次，重建没有重新解析
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(2)
  })

  it('上一步后在①新增 all-ok 文件 C：自动进③时含 A 与 C', async () => {
    const { wrapper, cbs } = await openReviewWithOkFile('ok.xlsx', [sheetOk()], [schemaOf('明细', 'ok.xlsx')])
    await flushPromises()
    // 上一步回到①
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()

    // 新增 all-ok 文件 C
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('c.xlsx', 'zz')])
    await flushPromises()
    cbs[1].onValidation([sheetOk2('回款')])
    await flushPromises()

    // 自动进③：A 从缓存重建为待审核，C 在解析
    const items = reviewItemsOf(wrapper)
    expect(items).toHaveLength(2)
    const statusByTable = Object.fromEntries(items.map(it => [it.schema.table_name, it.status]))
    expect(statusByTable['明细']).toBe('ready')
    expect(statusByTable['回款']).toBe('parsing')
    cbs[1].onSheetDone(1, 1, '回款', '回款', schemaOf('回款', 'c.xlsx'))
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
    // A、C 各上传一次
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(2)
  })

  it('快速上一步再前进：在途的展示信息请求匹配不到审核项时不记已取到，重新进入后补取', async () => {
    api.getSchemaNameIndex.mockResolvedValue({ success: true, tables: [
      { doc_id: 5, table_name: '明细', source_info: 'ok.xlsx' },
    ] })
    const resolvers: Array<(v: unknown) => void> = []
    api.listSchemas.mockImplementation(() => new Promise(resolve => { resolvers.push(resolve) }))
    const { wrapper } = await openReviewWithOkFile('ok.xlsx', [sheetOk()], [schemaOf('明细', 'ok.xlsx')])
    await flushPromises()
    // 首次进入③：展示信息请求已发出但还在途
    expect(api.listSchemas).toHaveBeenCalledTimes(1)

    // 请求未返回时点上一步再前进（审核项被清空，在途返回将匹配不到任何项）
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    await bodyClickButton('下一步')
    await flushPromises()
    // 新的进入重新发起展示信息查询（docId 没有被记成已取到）
    expect(api.listSchemas).toHaveBeenCalledTimes(2)
    // 此时信息尚未补齐
    expect(reviewItemsOf(wrapper)[0].existing).toMatchObject({ docId: 5, choice: 'skip' })
    expect(reviewItemsOf(wrapper)[0].existing!.importedAt).toBeUndefined()

    // 放行旧的在途请求：重建后的审核项匹配得到，完整信息落地
    resolvers[0]({
      schemas: [{ id: 5, title: '[数据表] 明细', source_type: 'data_analysis_schema', metadata: { columns: [{ name: '订单编号' }, { name: '金额' }] }, created_at: '2026-11-05T14:18:00', source_status: 'ok' }],
      total: 1,
    })
    await flushPromises()
    const existing = reviewItemsOf(wrapper)[0].existing
    expect(existing).toMatchObject({ docId: 5, choice: 'skip', importedAt: '2026-11-05 14:18', registeredCols: 2 })
  })

  it('已确认文件进③ → 上一步落到②：改表头行后再解析并继续，只有改过的表在 parse_sheets 里', async () => {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const wrapper = await openCheckStep([sheetFixable(), sheetOk()])
    await bodyClickButton('解析并继续（2 张表）')
    // 两张都出结果（写入缓存），确认流结束（onComplete 把文件置 done）；结算仍待审核 → 停在③
    confirmCbs[0].onSheetDone(1, 2, '结算', '结算', schemaOf('结算', 'a.xlsx'))
    confirmCbs[0].onSheetDone(2, 2, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    confirmCbs[0].onComplete([schemaOf('结算', 'a.xlsx'), schemaOf('明细', 'a.xlsx')])
    await flushPromises()
    expect(wrapper.findComponent(ImportReviewStep).exists()).toBe(true)

    // 上一步：确认过的文件（有 fileId）恢复为 needs-confirm → 落到②而不是①
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-sheet="结算"]').exists()).toBe(true)

    // ②里改结算的表头行（缓存失效）
    await wrapper.find('[data-sheet="结算"] [data-test="header-row-option"][data-row="2"]').trigger('click')
    await flushPromises()

    // 再解析并继续：回款命中缓存直接置待审核，只有改过表头行的结算在 parse_sheets 里
    await bodyClickButton('解析并继续（2 张表）')
    expect(api.confirmUploadStream).toHaveBeenCalledTimes(2)
    const payload = api.confirmUploadStream.mock.calls[1][0]
    expect(payload.parse_sheets).toEqual(['结算'])
    expect(payload.sheets.map((s: any) => [s.sheet_name, s.header_row, s.selected])).toEqual([
      ['结算', 2, true],
      ['明细', 1, true],
    ])

    // 放行确认流：两张都到待审核
    confirmCbs[1].onSheetDone(1, 1, '结算', '结算', schemaOf('结算', 'a.xlsx'))
    await flushPromises()
    const byTable = Object.fromEntries(reviewItemsOf(wrapper).map(it => [it.schema.table_name, it.status]))
    expect(byTable['结算']).toBe('ready')
    expect(byTable['明细']).toBe('ready')
  })

  it('混合批次（A 可选 1 张 + B 全部无法导入）：解析并继续后 B 保持待确认，上一步仍显示在②', async () => {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx'), makeFile('b.csv', 'yy')])
    await flushPromises()
    cbs[0].onValidation([sheetOk()])
    cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
    await flushPromises()
    cbs[1].onValidation([sheetError()])
    cbs[1].onNeedsConfirmation('f2', 'b.csv')
    await flushPromises()

    // 自动进入②：只有 A 勾选 1 张，B 全部无法导入
    await bodyClickButton('解析并继续（1 张表）')
    // B 不发确认请求（全部无法导入，没有所选工作表）
    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
    // A 出结果，确认流结束
    confirmCbs[0].onSheetDone(1, 1, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    confirmCbs[0].onComplete([schemaOf('明细', 'a.xlsx')])
    await flushPromises()

    // 上一步：B 保持待确认，②仍显示 A 与 B
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(wrapper.find('[data-test="wizard-next"]').exists()).toBe(false)
    expect(bodyHas('[data-sheet="明细"]')).toBe(true)
    expect(bodyHas('[data-sheet="汇总"]')).toBe(true)
    // B 的错误工作表仍不可勾选
    const errorCheckbox = wrapper.find('[data-sheet="汇总"] [data-test="sheet-checkbox"]')
    expect((errorCheckbox.element as HTMLInputElement).disabled).toBe(true)
  })

  it('②取消勾选的工作表确认进③ → 上一步 → 解析并继续：不出现该表，也没有永远的解析中', async () => {
    const confirmCbs: any[] = []
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      confirmCbs.push(cb)
      return { cancel: vi.fn() }
    })
    const wrapper = await openCheckStep([sheetFixable(), sheetOk()])
    // 取消勾选「明细」
    await wrapper.findAll('[data-test="sheet-checkbox"]')[1].setValue(false)
    await bodyClickButton('解析并继续（1 张表）')
    // 结算出结果，确认流结束（文件置 done）；结算待审核 → 停在③
    confirmCbs[0].onSheetDone(1, 1, '结算', '结算', schemaOf('结算', 'a.xlsx'))
    confirmCbs[0].onComplete([schemaOf('结算', 'a.xlsx')])
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.schema.table_name)).toEqual(['结算'])

    // 上一步回②，再解析并继续：结算命中缓存，不发确认请求
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    await bodyClickButton('解析并继续（1 张表）')

    expect(api.confirmUploadStream).toHaveBeenCalledTimes(1)
    const items = reviewItemsOf(wrapper)
    expect(items.map(it => it.schema.table_name)).toEqual(['结算'])
    expect(items[0].status).toBe('ready')
  })

  it('all-ok 文件解析途中上一步 → 回①文件可删除、可重新解析，下一步回到③整份重传并解析完成', async () => {
    const { cbs, cancels } = captureUploadCallbacks()
    const wrapper = await mountWizardLive()
    ;(bodyEl('[data-test="source-card-file"]')).click()
    await flushPromises()
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    cbs[0].onValidation([sheetOk(), sheetOk2()])
    await flushPromises()
    // 自动进③，两张解析中
    expect(bodyHas('[data-test="review-step"]')).toBe(true)
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['parsing', 'parsing'])

    // 解析途中上一步：上传流被中止
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()
    expect(cancels[0]).toHaveBeenCalled()

    // 回①：文件不再显示解析中，×可点、下一步可点（不再卡死）
    const chip = bodyEl('[data-test="file-chip"]')
    expect(chip.textContent).not.toContain('解析中')
    expect(chip.querySelector('[data-test="remove-file"]')!.hasAttribute('disabled')).toBe(false)
    expect((bodyEl('[data-test="wizard-next"]') as HTMLButtonElement).disabled).toBe(false)

    // 下一步回到③：重新发起上传并解析完成
    await bodyClickButton('下一步')
    expect(api.uploadExcelStream).toHaveBeenCalledTimes(2)
    // 校验结果先到（重建「解析中」项），sheet_done 逐张填充
    cbs[1].onValidation([sheetOk(), sheetOk2()])
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['parsing', 'parsing'])
    cbs[1].onSheetDone(1, 2, '明细', '明细', schemaOf('明细', 'a.xlsx'))
    cbs[1].onSheetDone(2, 2, '回款', '回款', schemaOf('回款', 'a.xlsx'))
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'ready'])
  })

  it('删除被上一步中断的文件后下一步禁用', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizardLive()
    ;(bodyEl('[data-test="source-card-file"]')).click()
    await flushPromises()
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
    await flushPromises()
    cbs[0].onValidation([sheetOk()])
    await flushPromises()
    ;(bodyEl('[data-test="review-back"]')).click()
    await flushPromises()

    ;(bodyEl('[data-test="remove-file"]')).click()
    await flushPromises()
    expect((bodyEl('[data-test="wizard-next"]') as HTMLButtonElement).disabled).toBe(true)
  })
})

// ===== 关闭向导的收尾（finished） =====

describe('关闭向导的收尾（finished）', () => {
  it('本批已有表入库后经右上角 X 关闭：先 update:visible=false 再 emit finished；在途解析返回后不重复发', async () => {
    api.importTables.mockImplementationOnce(() => Promise.resolve({ schemas: [dbSchemaOf('customers')] }))
    let resolveSecond!: (v: unknown) => void
    api.importTables.mockImplementationOnce(() => new Promise(resolve => { resolveSecond = resolve }))
    const wrapper = await openReviewViaDb(['customers', 'order_items'])
    await flushPromises()
    // customers 已可入库，order_items 仍在解析
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['ready', 'parsing'])
    ;(bodyEl('[data-test="review-save-all"]')).click()
    await flushPromises()
    expect(reviewItemsOf(wrapper).map(it => it.status)).toEqual(['saved', 'parsing'])
    expect(wrapper.findComponent(ImportDoneStep).exists()).toBe(false)

    // 右上角 X：BaseModal emit update:modelValue=false
    wrapper.findComponent(BaseModal).vm.$emit('update:modelValue', false)
    await flushPromises()
    expect(wrapper.emitted('update:visible')![0]).toEqual([false])
    expect(wrapper.emitted('finished')).toBeTruthy()

    // 在途解析返回后不再改动状态，也不重复发 finished
    resolveSecond({ schemas: [dbSchemaOf('order_items')] })
    await flushPromises()
    expect(wrapper.emitted('finished')!.length).toBe(1)
  })

  it('① 无写入直接取消：不发 finished', async () => {
    const wrapper = await mountWizard()
    await clickButton(wrapper, '取消')
    expect(wrapper.emitted('update:visible')![0]).toEqual([false])
    expect(wrapper.emitted('finished')).toBeFalsy()
  })
})
