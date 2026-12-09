/**
 * boss_filter 年龄前置拒绝与能力声明（计划「BOSS 年龄筛选改为点击候选人卡片前匹配」Phase 2）：
 *
 * - boss_filter 携带合法 age（单独带、与其他条件同传）→ 连接 Chrome / 触达页面前返回
 *   结构化失败（INVALID_ARGUMENT / effect=none，形态同零输入回执），其余筛选条件一并不执行，
 *   文案说明年龄不在页面筛选里设置并引导到 boss_resume_batch；
 * - CLI filter 命令级同一拒绝（exit 2、拒绝文案、不连 Chrome、无鼠标警示）；
 * - boss_filter_options 能力声明：supported_fields 不含 age，hint 与年龄行可读文案说明
 *   年龄不在页面设置、必须传给续筛工具且不受会员状态影响；rows 中年龄行结构（control='range'）保持不变；
 * - 面向模型的文案（拒绝文案、探查 hint、工具清单描述）不再出现「年龄滑块」。
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import net from 'node:net'
import { createBossFilterOperation } from '../src/main/operations/bossFilter.js'
import { createBossFilterOptionsOperation } from '../src/main/operations/bossFilterOptions.js'
import { filterCommand, type FilterCommandOptions } from '../src/cli/commands/filter.js'
import { TOOL_DEFS } from '../src/mcp/toolDefs.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import type { OpContext } from '../src/main/operations/types.js'
import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import { withAccount } from './filterFixture.js'

function silentCtx(): OpContext {
  return { signal: new AbortController().signal, progress: () => {} }
}

/** 记录调用次数的 fake 工厂：age 拒绝时工厂不得被调用（连接 Chrome 之前即拒绝） */
function fakeFactory() {
  const calls: string[] = []
  const factory = async (): Promise<BossSession> => {
    calls.push('create')
    return {
      snapshot: async () => ({} as DomSnapshot),
      click: async () => {},
      clickBrowse: async () => {},
      mouseWheel: async () => {},
      pressEscape: async () => {},
      clickAndType: async () => {},
      captureFullpage: async () => Buffer.alloc(0),
      getUrl: async () => 'https://www.zhipin.com/web/chat/recommend',
      close: async () => {},
    }
  }
  return { factory, calls }
}

test('boss_filter：单独传合法 age → 触达页面前结构化拒绝，不连 Chrome', async () => {
  const f = fakeFactory()
  const op = createBossFilterOperation(f.factory)
  const r = await op.execute({ age: { min: 25, max: null } }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'INVALID_ARGUMENT')
  assert.equal(r.effect, 'none')
  assert.equal(r.retryable, false)
  assert.ok(r.message.includes('年龄不在页面筛选里设置'), '拒绝文案须说明年龄不在页面筛选里设置')
  assert.ok(!r.message.includes('滑块'), '拒绝文案不得再提年龄滑块')
  assert.ok(r.message.includes('boss_resume_batch'), '拒绝文案须引导到续筛工具传 age')
  assert.ok(r.run_id.length > 0)
  assert.equal(r.data.applied, false)
  assert.equal(f.calls.length, 0, 'age 拒绝必须发生在连接 Chrome 之前')
})

test('boss_filter：age 与其他条件同传 → 一并拒绝，其余筛选条件未执行', async () => {
  const f = fakeFactory()
  const op = createBossFilterOperation(f.factory)
  const r = await op.execute({ experience: '5-10年', salary: '10-20K', age: { min: 25, max: 35 } }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'INVALID_ARGUMENT')
  assert.equal(r.effect, 'none')
  assert.ok(r.message.includes('年龄不在页面筛选里设置'))
  assert.ok(r.message.includes('请去掉 age'), '须告知其余条件未执行并引导去掉 age 重试')
  assert.equal(f.calls.length, 0, '同传 age 时其余条件也不得触达页面')
})

async function freePort(): Promise<number> {
  const srv = net.createServer()
  await new Promise<void>((r) => srv.listen(0, '127.0.0.1', r))
  const port = (srv.address() as net.AddressInfo).port
  await new Promise<void>((r) => srv.close(() => r()))
  return port
}

test('CLI filter：合法 age → exit 2、拒绝文案、不连 Chrome、无鼠标警示', async () => {
  process.env.AID_BOSS_AUTO_CHROME = '0'
  const errors: string[] = []
  const logs: string[] = []
  const originalError = console.error
  const originalLog = console.log
  console.error = (...parts: unknown[]) => { errors.push(parts.join(' ')) }
  console.log = (...parts: unknown[]) => { logs.push(parts.join(' ')) }
  try {
    const port = await freePort()
    const opts = { age: { min: 25, max: null }, cdpPort: port } as unknown as FilterCommandOptions
    const exit = await filterCommand(opts)
    assert.equal(exit, 2, 'INVALID_ARGUMENT 参数拒绝 → exit 2（连接失败才会 exit 1）')
    assert.ok(errors.join('\n').includes('年龄不在页面筛选里设置'), '拒绝文案应经 renderer 输出')
    assert.ok(errors.join('\n').includes('boss_resume_batch'))
    assert.ok(!logs.join('\n').includes('请勿移动鼠标'), 'age 拒绝不触碰鼠标，不得打印鼠标警示')
    assert.ok(!logs.join('\n').includes('连接 Chrome'), 'age 拒绝不得尝试连接 Chrome')
  } finally {
    console.error = originalError
    console.log = originalLog
  }
})

// ---------- boss_filter_options：能力声明与年龄行文案 ----------

// 2026-10-13 会员面板 fixture（与 filter-vip-panel / filter-page-gate 同源），补账号头像身份。
const fixture: DomSnapshot = JSON.parse(fs.readFileSync(new URL('../../tests/fixtures/boss-vip-panel-top.json', import.meta.url), 'utf8'))
fixture.strings.push('筛选·7')
function sessionAt(url: string, snaps: DomSnapshot[]) {
  const calls = { snapshot: 0, click: 0, close: 0 }
  const session: BossSession = {
    snapshot: async () => snaps[Math.min(calls.snapshot++, snaps.length - 1)]!,
    getUrl: async () => url,
    click: async () => { calls.click++ },
    drag: async () => {},
    mouseWheel: async () => {},
    clickBrowse: async () => {}, clickAndType: async () => {}, pressEscape: async () => {},
    captureFullpage: async () => Buffer.alloc(0), close: async () => { calls.close++ },
  }
  return { calls, factory: async () => session }
}

test('boss_filter_options：supported_fields 不含 age，hint 与年龄行可读文案引导到续筛工具', async () => {
  // 复用 filter-page-gate 的面板会话装配：面板 fixture + 清理核验所需的可见筛选工具栏文本节点。
  const panel = withAccount(structuredClone(fixture))
  const doc = panel.documents[0]!, node = (doc.nodes.nodeValue as number[]).length
  panel.strings.push('筛选', '#text')
  ;(doc.nodes.nodeValue as number[]).push(panel.strings.length - 2)
  ;(doc.nodes.nodeName as number[]).push(panel.strings.length - 1)
  ;(doc.nodes.parentIndex as number[]).push(0)
  ;(doc.nodes.attributes as number[][]).push([])
  doc.layout.nodeIndex.push(node); doc.layout.bounds.push([2200, 24, 60, 31])
  const closed = withAccount({ strings: ['', '筛选'], documents: [{ nodes: { nodeValue: [0, 1], contentDocumentIndex: [] }, layout: { nodeIndex: [0, 1], bounds: [[0, 0, 2506, 1476], [2200, 24, 60, 31]] } }] })
  const f = sessionAt('https://www.zhipin.com/web/chat/recommend', [panel, panel, panel, closed])
  const result = await createBossFilterOptionsOperation(f.factory).execute({}, silentCtx())
  assert.equal(result.success, true)
  assert.equal(result.effect, 'none')
  const data = result.data
  const supported = data.supported_fields as string[]
  assert.ok(Array.isArray(supported) && supported.includes('experience'), 'supported_fields 探查正常返回')
  assert.equal(supported.includes('age'), false, '新插件能力声明不含 age：boss_filter 的 age 探查门禁据此拒绝')
  const hint = (data.hint as string) ?? ''
  assert.ok(hint.includes('年龄') && hint.includes('boss_resume_batch'), 'hint 须说明年龄改在续筛工具传 age')
  assert.ok(hint.includes('不受会员状态影响') && hint.includes('必须在首批boss_resume_batch传age'), 'hint 须写明年龄条件必须传且不受会员状态影响')
  const ageLine = ((data.readable_lines as string[]) ?? []).find((line) => line.startsWith('年龄'))
  assert.ok(ageLine, '年龄行仍有可读条目')
  assert.ok(ageLine!.includes('boss_resume_batch'), '年龄行可读文案引导到续筛工具传 age')
  assert.equal(/整数范围/.test(ageLine!), false, '年龄行不再声称可在页面设置整数范围')
  assert.equal(`${hint}${ageLine}`.includes('滑块'), false, '面向模型的探查文案不再出现年龄滑块')
  const rows = data.rows as Array<{ label: string; control?: string }>
  assert.equal(rows.find((row) => row.label === '年龄')?.control, 'range', 'rows 中年龄行结构保持 range 控件不变')
})

test('工具清单描述：年龄条件指向续筛工具且必须传，不再出现年龄滑块', () => {
  const defs = TOOL_DEFS.filter((def) => ['boss_filter', 'boss_filter_options', 'boss_resume_batch', 'boss_resume_next'].includes(def.name))
  assert.equal(defs.length, 4)
  for (const def of defs) {
    assert.equal(def.description.includes('滑块'), false, `${def.name} 描述不得再提年龄滑块`)
    for (const field of Object.values(def.zodShape)) assert.equal(field.description?.includes('滑块') ?? false, false, `${def.name} 参数描述不得再提年龄滑块`)
  }
  const description = (name: string) => defs.find((def) => def.name === name)!.description
  assert.ok(description('boss_filter_options').includes('boss_resume_batch 传 age'))
  const batchAge = defs.find((def) => def.name === 'boss_resume_batch')!.zodShape.age!
  assert.ok(batchAge.description!.includes('含年龄时必须传') && batchAge.description!.includes('不受会员状态影响'))
})
