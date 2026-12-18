import { withCity } from './cityFixture.js'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import { createBossFilterOperation, createBossClearFilterOperation } from '../src/main/operations/bossFilter.js'
import { createBossFilterOptionsOperation } from '../src/main/operations/bossFilterOptions.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import { withAccount, withoutRowOptions } from './filterFixture.js'

// 隐藏推荐iframe仍有全量会员布局及筛选徽章；真实页面URL才是动作前置条件。
const fixture: DomSnapshot = JSON.parse(fs.readFileSync(new URL('../../tests/fixtures/boss-vip-panel-top.json', import.meta.url), 'utf8'))
fixture.strings.push('筛选·7')
function sessionAt(url: string, snaps: DomSnapshot[] = [fixture]) {
  const calls = { snapshot: 0, click: 0, drag: 0, wheel: 0, close: 0 }
  const session: BossSession = {
    snapshot: async () => snaps[Math.min(calls.snapshot++, snaps.length - 1)]!,
    getUrl: async () => url,
    click: async () => { calls.click++ },
    drag: async () => { calls.drag++ },
    mouseWheel: async () => { calls.wheel++ },
    clickBrowse: async () => {}, clickAndType: async () => {}, pressEscape: async () => {},
    captureFullpage: async () => Buffer.alloc(0), close: async () => { calls.close++ },
  }
  return { calls, factory: async () => session }
}
const context = () => ({ signal: new AbortController().signal, progress: () => {} })

test('筛选探查遇到明确登录跳转或可见扫码登录页时不点击、不要求自动重试', async () => {
  const login: DomSnapshot = { strings: ['', 'BOSS直聘APP扫码登录', '筛选'],
    documents: [{ nodes: { nodeValue: [0, 1], contentDocumentIndex: [] },
      layout: { nodeIndex: [0, 1], bounds: [[0, 0, 1600, 900], [750, 230, 260, 40]] } }] }
  for (const url of ['https://www.zhipin.com/web/chat/recommend', 'https://www.zhipin.com/web/user/login',
    'https://www.zhipin.com/web/user/']) {
    const f = sessionAt(url, [login])
    const result = await createBossFilterOptionsOperation(f.factory).execute({}, context())
    assert.equal(result.code, 'NOT_LOGGED_IN')
    assert.equal(result.effect, 'none')
    assert.equal(result.retryable, false)
    assert.equal(f.calls.click, 0)
    assert.equal(f.calls.close, 1)
  }
})

test('筛选及探查在错误页看到完整后台会员面板也必须零输入并释放session', async () => {
  for (const url of ['https://www.zhipin.com/web/chat/user-center', 'https://www.zhipin.com/web/chat/index',
    'https://www.zhipin.com/web/chat/recommend/other', 'https://www.zhipin.com.evil.example/web/chat/recommend', 'invalid-url']) {
    for (const kind of ['filter', 'options', 'clear']) {
      const f = sessionAt(url)
      const result = kind === 'filter'
        // 2026-12-05 起合法 age 在触达页面前被前置拒绝（boss-filter-age-refusal.test 覆盖），
        // 页面门禁用例改用不含 age 的条件继续核验 WRONG_PAGE。
        ? await createBossFilterOperation(f.factory).execute({ filters: [{ label: '性别', options: ['男'] }] }, context())
        : kind === 'options' ? await createBossFilterOptionsOperation(f.factory).execute({}, context())
        : await createBossClearFilterOperation(f.factory).execute({}, context())
      assert.equal(result.code, 'WRONG_PAGE', `${kind} ${url}`)
      assert.equal(result.effect, 'none')
      assert.deepEqual(f.calls, { snapshot: 0, click: 0, drag: 0, wheel: 0, close: 1 })
    }
  }
})

test('推荐页允许query，参数错误仍发生于动作前而不是误报WRONG_PAGE', async () => {
  const f = sessionAt('https://www.zhipin.com/web/chat/recommend?source=test', [withCity(fixture)])
  const result = await createBossFilterOperation(f.factory).execute({ filters: [{ label: '求职状态', options: ['页面没有的档位'] }] }, context())
  assert.equal(result.code, 'UI_CHANGED')
  assert.match(result.message, /求职状态/)
  assert.equal(result.effect, 'none')
  assert.equal(f.calls.snapshot, 1)
  assert.equal(f.calls.click, 0)
  assert.equal(f.calls.close, 1)
})

test('局部探查成功明确报告不可读行，完整探查不遗留不可读标记', async () => {
  const complete = withAccount(fixture)
  // The saved panel fixture has a filter string but no visible toolbar text node.
  // Cleanup now verifies that actual toolbar and must never click a strings-table-only match.
  const doc = complete.documents[0]!, node = (doc.nodes.nodeValue as number[]).length
  complete.strings.push('筛选', '#text')
  ;(doc.nodes.nodeValue as number[]).push(complete.strings.length - 2)
  ;(doc.nodes.nodeName as number[]).push(complete.strings.length - 1)
  ;(doc.nodes.parentIndex as number[]).push(0)
  ;(doc.nodes.attributes as number[][]).push([])
  doc.layout.nodeIndex.push(node); doc.layout.bounds.push([2200, 24, 60, 31])
  const closed = withAccount({ strings: ['', '筛选'], documents: [{ nodes: { nodeValue: [0, 1], contentDocumentIndex: [] }, layout: { nodeIndex: [0, 1], bounds: [[0, 0, 2506, 1476], [2200, 24, 60, 31]] } }] })
  for (const partial of [true, false]) {
    const panel = partial ? withoutRowOptions(complete, ['性别']) : complete
    const f = sessionAt('https://www.zhipin.com/web/chat/recommend', [panel, panel, panel, closed])
    const result = await createBossFilterOptionsOperation(f.factory).execute({}, context())
    assert.equal(result.success, true)
    assert.equal(result.effect, 'none')
    assert.equal(result.data?.filter_schema_version, 3)
    assert.equal(result.data?.probe_complete, !partial)
    const unreadable = result.data?.unreadable_rows as Array<{ label: string; reason: string }>
    assert.deepEqual(unreadable.map((row) => row.label), partial ? ['性别'] : [])
    const rows = result.data?.rows as Array<{ label: string }>
    assert.equal(rows.length, partial ? 12 : 13)
    assert.equal(rows.some((row) => row.label === '性别'), !partial)
    assert.ok(rows.some((row) => row.label === '薪资待遇[单选]'))
    assert.equal(f.calls.click, 1)
    assert.equal(f.calls.close, 1)
  }
})
