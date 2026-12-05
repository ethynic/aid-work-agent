/**
 * ImportWizard 向导交互测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ①/②）
 *
 * 覆盖：① 下一步可用条件、多选文件去重、格式示例与模板下载、全部可导入自动交接、关闭中止上传；
 * ② 文件：ok 折叠 / fixable·error 展开、error 默认不勾选且不可选、表头行切换后预览更新、
 *   「解析并继续」的请求数量与 header_row 取用户所选行；
 * ② 数据库：已导入的表禁用、表名/注释搜索、全选未导入、表注释 tooltip、row_count=-1 显示、导入交接。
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
}))

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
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
  }
})

import ImportWizard from '@/components/dataSource/ImportWizard.vue'
import ImportSourceStep from '@/components/dataSource/ImportSourceStep.vue'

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

const schemaOf = (name: string) => ({
  table_name: name,
  description: '',
  source_info: `file:/tmp/${name}.xlsx`,
  columns: [{ name: 'a', semantic_name: 'A', data_type: 'text', description: '' }],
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

/** 文件分支：选来源 → 添加一个文件 → 用回调推进到 needs_confirmation → 下一步进 ② */
async function openCheckStep(sheets: any[]) {
  const { cbs } = captureUploadCallbacks()
  const wrapper = await mountWizard()
  await wrapper.find('[data-test="source-card-file"]').trigger('click')
  wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('a.xlsx')])
  await flushPromises()
  cbs[0].onValidation(sheets)
  cbs[0].onNeedsConfirmation('f1', 'a.xlsx')
  await flushPromises()
  await clickButton(wrapper, '下一步')
  return wrapper
}

const TABLES = [
  { table_name: 'customers', row_count: 3208, columns: [{ name: 'id', type: 'int' }], comment: '客户主数据：付费客户与企业客户的档案', is_imported: false, imported_at: null },
  { table_name: 'order_items', row_count: 402110, columns: [{ name: 'id', type: 'bigint' }, { name: 'qty', type: 'int' }], comment: '', is_imported: false, imported_at: null },
  { table_name: 'orders', row_count: -1, columns: [{ name: 'id', type: 'int' }], comment: '', is_imported: true, imported_at: '2026-11-05T14:18:00' },
]

beforeEach(() => {
  vi.clearAllMocks()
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

  it('全部可导入的文件不在 ② 停留：解析完成自动交接 complete', async () => {
    const { cbs } = captureUploadCallbacks()
    const wrapper = await mountWizard()
    await wrapper.find('[data-test="source-card-file"]').trigger('click')
    wrapper.findComponent(ImportSourceStep).vm.$emit('add-files', [makeFile('ok.xlsx')])
    await flushPromises()

    cbs[0].onValidation([sheetOk()])
    cbs[0].onComplete([schemaOf('明细')])
    await flushPromises()

    expect(wrapper.emitted('complete')).toBeTruthy()
    expect((wrapper.emitted('complete')![0] as SchemaInfoLike[])[0]).toEqual([schemaOf('明细')])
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

  it('解析途中关闭向导：不再开始下一张的上传，也不交接 complete', async () => {
    const { cbs } = captureUploadCallbacks()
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
    expect(wrapper.emitted('complete')).toBeFalsy()
  })
})

type SchemaInfoLike = { table_name: string }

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

  it('「解析并继续」按文件逐个确认：header_row 取用户所选行，勾选状态随请求提交', async () => {
    api.confirmUploadStream.mockImplementation((_payload: any, cb: any) => {
      cb.onComplete([schemaOf('结算')])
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
    // 确认完成后交接 complete
    expect((wrapper.emitted('complete')![0] as SchemaInfoLike[])[0]).toEqual([schemaOf('结算')])
  })

  it('取消勾选后计数随之变化，全不选时解析并继续禁用', async () => {
    const wrapper = await openCheckStep([sheetFixable()])
    expect(continueButton(wrapper).attributes('disabled')).toBeUndefined()

    await wrapper.find('[data-test="sheet-checkbox"]').setValue(false)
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
    await clickButton(wrapper, '下一步')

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

  it('「解析并继续」调用 importTables 并交接 complete', async () => {
    api.importTables.mockResolvedValue({ schemas: [schemaOf('customers')] })
    const wrapper = await openPickStep()

    await wrapper.findAll('[data-test="pick-checkbox"]')[0].setValue(true)
    await clickButton(wrapper, '解析并继续（1 张表）')

    expect(api.importTables).toHaveBeenCalledWith('c1', ['customers'])
    expect((wrapper.emitted('complete')![0] as SchemaInfoLike[])[0]).toEqual([schemaOf('customers')])
  })

  it('「解析并继续」进行中关闭向导：importTables 返回后不交接 complete', async () => {
    let resolveImport!: (v: { schemas: SchemaInfoLike[] }) => void
    api.importTables.mockImplementation(() => new Promise(res => { resolveImport = res }))
    api.listRemoteTables.mockResolvedValue([TABLES[0]])
    const wrapper = await mountWizard({ source: 'db', connectorId: 'c1' })
    await clickButton(wrapper, '下一步')
    await flushPromises()
    await wrapper.findAll('[data-test="pick-checkbox"]')[0].setValue(true)
    await clickButton(wrapper, '解析并继续（1 张表）')
    expect(api.importTables).toHaveBeenCalledTimes(1)

    // 等待期间关闭向导，之后请求才返回
    await wrapper.setProps({ visible: false })
    resolveImport({ schemas: [schemaOf('customers')] })
    await flushPromises()
    expect(wrapper.emitted('complete')).toBeFalsy()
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
