import assert from 'node:assert/strict'
import test from 'node:test'
import { createBossSelectJobOperation } from '../src/main/operations/bossSelectJob.js'
import { createBossFilterOperation } from '../src/main/operations/bossFilter.js'
import { createBossResumeBatchOperation } from '../src/main/operations/bossResumeBatch.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import { ensureExpectedCity } from '../src/main/boss/CityFilter.js'
import { loadedSnapshot } from './loadedCandidateFixture.js'
import { cityLabel, withCity } from './cityFixture.js'
import { buildChatSnapshot } from './chatReadFixture.js'
import { emptyRecommendations } from './recommendationBoundaryFixture.js'

const context = () => ({ signal: new AbortController().signal, progress() {} })
const stop = async (): Promise<never> => { throw new Error('意外触达候选人') }
function citySession(checked = false, open = false) {
  const clicks: number[] = []
  let selected = false
  const session: BossSession = {
    getUrl: async () => 'https://www.zhipin.com/web/chat/recommend',
    snapshot: async () => withCity(selected ? emptyRecommendations() : undefined, { checked, open }),
    click: async ({ x }) => {
      clicks.push(x)
      if (x === 640) open = !open
      else if (x === 400 && open) checked = !checked
      else if (x === 740 && open) { open = false; selected = true }
      else throw new Error('不应点击其他筛选、清除或区县')
    },
    clickBrowse: stop, clickAndType: stop, mouseWheel: stop, pressEscape: stop, captureFullpage: stop, close: async () => {},
  }
  return { session, clicks }
}

test('切换成功必须先等职位下拉收起，再开启期望城市并确认', async () => {
  const { session, clicks } = citySession()
  const list = buildChatSnapshot([
    { tag: '#text', text: '筛选', bounds: [800, 20, 60, 20] },
    { tag: '#text', text: '设计 _ 上海 12-15K', bounds: [300, 20, 200, 20] },
    { tag: '#text', text: '开发 _ 苏州  5-6K', bounds: [300, 80, 200, 20] },
  ])
  const read = session.snapshot, click = session.click
  session.snapshot = async () => clicks.length ? read() : list
  session.click = async (p, viewport) => p.y === 90 ? void clicks.push(p.y) : click(p, viewport)
  const result = await createBossSelectJobOperation(async () => session).execute({ job_name: '开发' }, context())
  assert.equal(result.success, true, result.message)
  assert.deepEqual(clicks, [90, 640, 400, 740])
})

test('已有职位直接筛选，先提交城市后才可点普通筛选入口', async () => {
  const { session, clicks } = citySession()
  const result = await createBossFilterOperation(async () => session).execute({ salary: '20-50K' }, context())
  assert.equal(result.success, false, 'fixture 在普通筛选入口停止')
  assert.deepEqual(clicks, [640, 400, 740, 830])
})

test('跳过职位切换和筛选直接读首批，按城市确认刷新后的空结果停止', async () => {
  const { session, clicks } = citySession()
  const result = await createBossResumeBatchOperation(async () => session).execute({}, context())
  assert.equal(result.data.stop_reason, 'no_matching_candidates', result.message)
  assert.deepEqual(clicks, [640, 400, 740])
})

test('续筛遇到手动取消的城市条件不能刷新旧列表或继续滚动', async () => {
  const { session, clicks } = citySession()
  const result = await createBossResumeBatchOperation(async () => session, true).execute({
    exclude_names: ['已读甲'], expected_job_name: '开发',
  }, context())
  assert.equal(result.success, false)
  assert.match(result.message, /城市/)
  assert.deepEqual(clicks, [])
})

const noWait = async () => {}
test('收起已选直接通过，已展开且已选只确认，不反选或清除区县', async () => {
  for (const open of [true, false]) {
    const { session, clicks } = citySession(true, open)
    await ensureExpectedCity({ ...session, sleep: noWait }, '开发')
    await ensureExpectedCity({ ...session, sleep: noWait }, '开发', { verifyOnly: true })
    assert.deepEqual(clicks, open ? [740] : [])
  }
})

test('面板异步展开后重新读取，若已勾选不点旧复选框', async () => {
  const { session, clicks } = citySession()
  const closed = withCity(undefined, { checked: false })
  const frames = [closed, closed, withCity(undefined, { open: true }), withCity()]
  session.snapshot = async () => frames.shift()!
  session.click = async p => { clicks.push(p.x) }
  await ensureExpectedCity({ ...session, sleep: noWait })
  assert.deepEqual(clicks, [640, 740])
})

test('状态不明、标签重复、入口离屏或不可见时零输入', async () => {
  for (const bad of ['conflict', 'missing', 'duplicate', 'offscreen', 'hidden', 'missing-label', 'hidden-job']) {
    const { session, clicks } = citySession()
    const snap = withCity(undefined, { open: true, duplicate: bad === 'duplicate', x: bad === 'offscreen' ? 2000 : 600 })
    const doc = snap.documents[0]!
    if (bad === 'conflict') doc.nodes.inputChecked!.index.pop()
    if (bad === 'missing') delete doc.nodes.inputChecked
    if (bad === 'missing-label') snap.strings[snap.strings.indexOf(cityLabel)] = '仅推荐相近城市的牛人'
    if (bad === 'hidden' || bad === 'hidden-job') {
      const hidden = snap.strings.push('hidden') - 1
      doc.layout.styles = doc.layout.bounds.map(b => b[1] === (bad === 'hidden' ? 300 : 20) ? [-1, -1, -1, -1, -1, hidden] : [])
    }
    await assert.rejects(ensureExpectedCity({ ...session, sleep: noWait }, '开发', { initial: snap }), /城市/, bad)
    assert.deepEqual(clicks, [])
  }
})

test('勾选未生效或选中后职位、城市、页面改变，不能继续确认或重试反选', async () => {
  for (const bad of ['unchanged', 'job', 'city', 'page', 'cancel']) {
    const { session, clicks } = citySession(false, true)
    const controller = new AbortController()
    const initial = withCity(undefined, { open: true, checked: false })
    session.snapshot = async () => withCity(undefined, {
      open: true, checked: bad !== 'unchanged', job: bad === 'job' ? '设计 _ 苏州 5-6K' : bad === 'city' ? '开发 _ 上海 5-6K' : undefined,
    })
    if (bad === 'page') session.getUrl = async () => 'https://www.zhipin.com/web/chat/' + (clicks.length ? 'index' : 'recommend')
    const sleep = async () => { if (bad === 'cancel') controller.abort() }
    await assert.rejects(ensureExpectedCity({ ...session, sleep, signal: controller.signal }, '开发', { initial }), /城市|取消/, bad)
    assert.deepEqual(clicks, [400])
  }
})

test('确认后复选框恢复未选，不能误报已应用或重试提交', async () => {
  const { session, clicks } = citySession(true, true)
  session.snapshot = async () => withCity(undefined, { checked: false })
  await assert.rejects(ensureExpectedCity({ ...session, sleep: noWait }, '开发', {
    initial: withCity(undefined, { open: true }),
  }), /未确认城市条件生效/)
  assert.deepEqual(clicks, [740])
})

test('复用当前职位所在 iframe 的真实坐标与滚动偏移，忽略其他文档同名选项', async () => {
  const { session, clicks } = citySession()
  const build = (open: boolean, checked: boolean) => {
    const snap = withCity(loadedSnapshot([], 50), { documentIndex: 1, job: '', open, checked, y: 70 })
    const root = snap.documents[0]!
    const node = (root.nodes.nodeValue as number[]).push(snap.strings.indexOf(cityLabel)) - 1
    root.layout.nodeIndex.push(node)
    root.layout.bounds.push([10, 40, 180, 24])
    return snap
  }
  const frames = [build(false, false), build(true, false), build(true, true), build(false, true)]
  session.snapshot = async () => frames.shift()!
  session.click = async p => { clicks.push(p.x, p.y) }
  await ensureExpectedCity({ ...session, sleep: noWait })
  assert.deepEqual(clicks, [840, 70, 600, 300, 940, 300])
})
