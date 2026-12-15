import assert from 'node:assert/strict'
import test from 'node:test'
import { DetailGreetExecutor, type DetailGreetDeps } from '../src/main/boss/DetailGreetExecutor.js'
import { loadedSnapshot, type Card } from './loadedCandidateFixture.js'
import { detailSnap } from './detailGreetFixture.js'
import { WinClickError } from '../src/main/input/WinMouseClicker.js'
import { indexedValues } from '../src/main/boss/domSnapshot.js'

const NAME = '合成目标'
function loadedNavigation(opts: {
  y: number; initialScroll?: number; sent?: boolean; freeze?: boolean;
  afterScroll?: 'replace' | 'disappear'; duplicate?: boolean; boundaryBelow?: boolean; guard?: boolean;
}) {
  let scroll = opts.initialScroll ?? 0, opened = false
  const wheels: Array<{ x: number; y: number; deltaY: number }> = []
  const clicks: Array<{ x: number; y: number }> = []
  const deps: DetailGreetDeps = {
    snapshot: async () => {
      if (opened) return detailSnap({ name: NAME, state: opts.sent ? 'continue' : 'greet', canvasNameOnly: true })
      const changed = wheels.length > 0
      const cards: Card[] = [{ name: changed && opts.afterScroll === 'disappear' ? '另一候选人' : NAME,
        y: opts.y, sent: opts.sent, advantage: changed && opts.afterScroll === 'replace' ? '另一人的资料' : '稳定的候选人资料' }]
      if (opts.duplicate) cards.push({ name: NAME, y: opts.y + 900, advantage: '另一同名人的资料' })
      if (opts.boundaryBelow) cards.push({ name: '边界外推荐', y: 2000, advantage: '推荐资料' })
      return loadedSnapshot(cards, scroll, opts.boundaryBelow ? 1 : undefined)
    },
    scroll: async (x, y, deltaY) => {
      wheels.push({ x, y, deltaY })
      // Fixture layout is device pixels and root clientRects are CSS pixels at DPR 2.
      if (!opts.freeze) scroll = Math.max(0, scroll + deltaY * 2)
    },
    click: async point => { clicks.push(point); if (opts.guard) throw new WinClickError('guard refused', 2); opened = true },
    pressEscape: async () => { throw new Error('No residual detail exists before navigation') },
    sleep: async () => {},
  }
  return { deps, wheels, clicks }
}

function clippedTarget(nameWidth: number, overflowX = 'hidden') {
  const h = loadedNavigation({ y: 400, initialScroll: 100, freeze: true })
  const snapshot = h.deps.snapshot
  h.deps.snapshot = async () => {
    const s = await snapshot()
    if (h.clicks.length) return s
    const d = s.documents[1]!
    for (const [node, attrs] of indexedValues(d.nodes.attributes, 'attributes')) {
      const cls = s.strings[attrs[1] ?? -1]
      if (cls !== 'name' && cls !== 'row name-wrap') continue
      const i = d.layout.nodeIndex.indexOf(node)
      // Text [80,160) × [420,450). The other axis overflows without clipping.
      d.layout.bounds[i] = cls === 'name' ? [80, 420, nameWidth, 4] : [80, 440, 4, 30]
      const axis = cls === 'name' ? 0 : 1
      d.layout.styles![i]![axis] = s.strings.push(axis === 0 ? overflowX : 'clip') - 1
    }
    return s
  }
  return h
}

test('open detail uses only the clipped name text, preserving owner offset and document scroll', async () => {
  const h = clippedTarget(20)
  await new DetailGreetExecutor(h.deps).openDetail({ name: NAME })
  assert.deepEqual(h.clicks, [{ x: 290, y: 385 }])
})

test('open detail keeps the original text center on an axis with visible overflow', async () => {
  const h = clippedTarget(20, 'visible')
  await new DetailGreetExecutor(h.deps).openDetail({ name: NAME })
  assert.deepEqual(h.clicks, [{ x: 320, y: 385 }])
})

for (const width of [0, 1]) {
  test(`open detail refuses a name with no safe rounded midpoint (width ${width})`, async () => {
    const h = clippedTarget(width)
    await assert.rejects(new DetailGreetExecutor(h.deps).openDetail({ name: NAME }), /未找到/)
    assert.equal(h.clicks.length, 0)
  })
}

test('independent: opening a loaded target above the viewport scrolls upward instead of scanning down', async () => {
  const h = loadedNavigation({ y: 300, initialScroll: 1200 })
  assert.deepEqual(await new DetailGreetExecutor(h.deps).openDetail({ name: NAME }), { name: NAME })
  assert.equal(h.wheels.length, 1)
  assert.ok(h.wheels[0]!.deltaY < 0)
  assert.equal(h.clicks.length, 1)
  assert.ok(h.clicks[0]!.y > 160 && h.clicks[0]!.y < 800)
})

test('independent: opening a loaded target below the viewport uses DPR 2 wheel conversion and fresh name position', async () => {
  const h = loadedNavigation({ y: 1600 })
  await new DetailGreetExecutor(h.deps).openDetail({ name: NAME })
  assert.deepEqual(h.wheels, [{ x: 275, y: 260, deltaY: 600 }])
  assert.deepEqual(h.clicks, [{ x: 320, y: 475 }])
})

test('independent: an offscreen continue-contact card remains an eligible detail target', async () => {
  const h = loadedNavigation({ y: 1600, sent: true })
  await new DetailGreetExecutor(h.deps).openDetail({ name: NAME })
  assert.equal(h.wheels.length, 1)
  assert.equal(h.clicks.length, 1)
})

test('independent: all loaded same-name cards participate in ambiguity, including an offscreen duplicate', async () => {
  const h = loadedNavigation({ y: 300, duplicate: true })
  await assert.rejects(new DetailGreetExecutor(h.deps).openDetail({ name: NAME }), /姓名不唯一/)
  assert.equal(h.wheels.length, 0)
  assert.equal(h.clicks.length, 0)
})

for (const afterScroll of ['replace', 'disappear'] as const) {
  test(`independent: a target that ${afterScroll}s during positioning cannot authorize a cached click`, async () => {
    const h = loadedNavigation({ y: 1600, afterScroll })
    await assert.rejects(new DetailGreetExecutor(h.deps).openDetail({ name: NAME }), /卡片已变化/)
    assert.equal(h.wheels.length, 1)
    assert.equal(h.clicks.length, 0)
  })
}

test('independent: a loaded target that never advances stops after three positioning inputs without clicking', async () => {
  const h = loadedNavigation({ y: 1600, freeze: true }), executor = new DetailGreetExecutor(h.deps)
  await assert.rejects(executor.openDetail({ name: NAME }), /无法进入可操作视窗/)
  assert.equal(h.wheels.length, 3)
  assert.equal(h.clicks.length, 0)
  assert.equal(executor.openDetailExecution.ordinaryRetriesUsed, 0)
})

test('independent: a visible recommendation boundary does not discard the original loaded target above it', async () => {
  const h = loadedNavigation({ y: 300, initialScroll: 1600, boundaryBelow: true })
  await new DetailGreetExecutor(h.deps).openDetail({ name: NAME })
  assert.equal(h.wheels.length, 1)
  assert.ok(h.wheels[0]!.deltaY < 0)
  assert.equal(h.clicks.length, 1)
})

test('independent: a guarded name click retains prior scroll input facts but cannot claim detail ownership', async () => {
  const h = loadedNavigation({ y: 1600, guard: true }), executor = new DetailGreetExecutor(h.deps)
  await assert.rejects(executor.openDetail({ name: NAME }), /guard refused/)
  assert.equal(h.wheels.length, 1)
  assert.equal(h.clicks.length, 1)
  assert.equal(executor.openDetailExecution.inputStatus, 'attempted')
  assert.equal((await executor.verifyOpenDetail()).status, 'inconclusive')
})

test('单人详情按同一张卡片的年龄和状态筛选，不符时保持列表，人工点名仍可打开', async () => {
  const h = loadedNavigation({ y: 180 })
  const snapshot = h.deps.snapshot
  h.deps.snapshot = async () => h.clicks.length ? snapshot()
    : loadedSnapshot([{ name: NAME, y: 180, activity: '在线', baseInfo: '28岁' }])
  const exec = new DetailGreetExecutor(h.deps)
  assert.equal((await exec.openDetail({ name: NAME, activity: ['本周活跃'] })).skippedBy, 'activity')
  assert.equal((await exec.openDetail({ name: NAME, activity: ['在线'], age: { max: 25 } })).skippedBy, 'age')
  assert.equal(h.clicks.length, 0)
  await exec.openDetail({ name: NAME })
  assert.equal(h.clicks.length, 1)
})
