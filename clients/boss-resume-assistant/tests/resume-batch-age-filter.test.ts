/**
 * ResumeBatchReader 点击前年龄匹配（计划「BOSS 年龄筛选改为点击候选人卡片前匹配」Phase 2）：
 *
 * - 未设置 age：全部卡片照常点击，回执不产 skipped_by_age；
 * - 设置 age：命中的卡片点击读取，未命中（含卡片解析不到年龄）不点击、计入
 *   skipped_by_age 与 processed_names（后续批次据此排除）；
 * - 年龄不符的隐藏卡片不为它滚动；符合的隐藏卡片照常走滚动定位；
 * - checkpoint 恢复续跑沿用年龄跳过计数，不重复累计。
 *
 * 夹具：loadedSnapshot 提供带 base_info 年龄的卡片；click 切 canvas 态、Escape 切回列表态
 * （参照 resume-batch.test.ts 的状态机 fake 与 candidate-scroll-recovery.test.ts 的 loadedSnapshot 用法）。
 */
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import test from 'node:test'
import { loadedSnapshot, type Card } from './loadedCandidateFixture.js'
import { loadedCandidates } from '../src/main/boss/LoadedCandidateNavigation.js'
import { withLocalRecovery } from '../src/main/boss/localOperationRecovery.js'
import { CodedOperationError } from '../src/main/operations/types.js'
import { ResumeReader } from '../src/main/boss/ResumeReader.js'
import { detailSnap } from './detailGreetFixture.js'
import {
  ResumeBatchReader,
  type ResumeBatchCheckpoint,
  type ResumeBatchDeps,
} from '../src/main/boss/ResumeBatchReader.js'
import { createBossResumeBatchOperation } from '../src/main/operations/bossResumeBatch.js'
import type { BossSession } from '../src/main/operations/bossContext.js'

/** 状态机 fake：click → 详情态（detailSnap 提供画布+操作列，通过 detailReady 校验），
 *  Escape → 列表态（loadedSnapshot 提供带 base_info 年龄的卡片）；scroll 可改写卡片位置 */
function makeAgeReader(initial: Card[]) {
  let state: 'list' | 'canvas' = 'list'
  const f = { clicks: [] as Array<{ x: number; y: number }>, escapes: 0, scrolls: 0 }
  let mutate: ((cards: Card[]) => void) | undefined
  const decoyRows = initial.map((c) => ({ name: c.name, buttonY: Math.min(c.y + 20, 1000) }))
  const deps: ResumeBatchDeps = {
    snapshot: async () => {
      if (mutate) mutate(initial)
      return state === 'canvas'
        ? detailSnap({ name: '当前候选人', state: 'greet', canvasNameOnly: true, decoyRows })
        : loadedSnapshot(initial)
    },
    click: async (point) => { f.clicks.push(point); state = 'canvas' },
    pressEscape: async () => { f.escapes++; state = 'list' },
    captureFullpage: async () => Buffer.alloc(1000),
    wheel: async () => {},
    sameView: async () => true,
    stitch: async (_parts, _rect, outFile) => {
      await fs.writeFile(outFile, Buffer.from('fake-stitched-png-bytes'))
      return { width: 760, height: 2400, overlaps: [], seamMis: [] }
    },
    scroll: async () => { f.scrolls++ },
    sleep: async () => {},
  }
  return {
    deps, f,
    /** 让快照生成器按滚动进度改写卡片位置（模拟滚动出新视口） */
    onSnapshot(mut: (cards: Card[]) => void) { mutate = mut },
    reader: () => new ResumeBatchReader(deps),
  }
}

const AGE_CARDS: Card[] = [
  { name: '王小明', y: 160, baseInfo: '24岁 | 5年 | 本科' },
  { name: '刘草威', y: 350, baseInfo: '28岁 | 3年 | 本科' },
  { name: '张三丰', y: 540, baseInfo: '36岁 | 10年 | 硕士' },
]

test('未设置 age：视口卡片全部照常点击读取，不产 skipped_by_age', async () => {
  const batch = makeAgeReader(structuredClone(AGE_CARDS))
  const result = await batch.reader().readBatch({ limit: 5 })
  assert.deepEqual(result.resumes.map((r) => r.name), ['王小明', '刘草威', '张三丰'])
  assert.equal(batch.f.clicks.length, 3)
  assert.equal(result.skipped_by_age, undefined)
  assert.equal(result.attempted, 3)
  assert.equal(result.stop_reason, 'viewport_complete')
})

test('设置 age：命中卡片点击读取，未命中不点击且计入 skipped_by_age 与 processed_names', async () => {
  const cap = { lines: [] as string[] }
  const orig = process.stderr.write.bind(process.stderr)
  process.stderr.write = ((chunk: string | Uint8Array): boolean => { cap.lines.push(String(chunk)); return true }) as typeof process.stderr.write
  const batch = makeAgeReader(structuredClone(AGE_CARDS))
  let result
  try {
    result = await batch.reader().readBatch({ limit: 5, age: { min: 25, max: 35 } })
  } finally {
    process.stderr.write = orig
  }
  // 只有 28 岁的刘草威被点击读取
  assert.deepEqual(result.resumes.map((r) => r.name), ['刘草威'])
  assert.equal(batch.f.clicks.length, 1)
  // 24/36 岁计入年龄跳过与已处理名单（后续批次据此排除），命中者也在 processed_names
  assert.equal(result.skipped_by_age, 2)
  assert.deepEqual([...result.processed_names].sort(), ['刘草威', '张三丰', '王小明'])
  assert.equal(result.attempted, 1)
  assert.match(cap.lines.join(''), /年龄不符（24岁）/)
  assert.match(cap.lines.join(''), /年龄不符（36岁）/)
})

test('设置 age：卡片解析不到年龄时不点击并跳过（不盲点无法核验年龄的卡片）', async () => {
  const batch = makeAgeReader([
    { name: '无年龄甲', y: 160, baseInfo: '5年 | 本科' },
    { name: '无年龄乙', y: 350 },
  ])
  const result = await batch.reader().readBatch({ limit: 5, age: { min: 25, max: 35 } })
  assert.deepEqual(result.resumes, [])
  assert.equal(batch.f.clicks.length, 0)
  assert.equal(result.skipped_by_age, 2)
  assert.deepEqual([...result.processed_names].sort(), ['无年龄乙', '无年龄甲'])
})

test('设置 age：可见卡片全被年龄跳过时不滚动，operation 回执给明确 message（不产空括号）', async () => {
  const batch = makeAgeReader(structuredClone(AGE_CARDS))
  const deps = batch.deps
  const session: BossSession = {
    snapshot: async () => {
      const snap = await deps.snapshot()
      // 操作层前置校验需要「筛选」工具栏文案（探查字符串表即可）
      if (!snap.strings.includes('筛选')) snap.strings.push('筛选')
      return snap
    },
    click: deps.click, clickBrowse: async () => {}, clickAndType: async () => {},
    pressEscape: deps.pressEscape,
    mouseWheel: async (x: number, y: number, deltaY: number) => { await deps.scroll?.(x, y, deltaY) },
    captureFullpage: deps.captureFullpage,
    getUrl: async () => 'https://www.zhipin.com/web/chat/recommend', close: async () => {},
  }
  const result = await createBossResumeBatchOperation(async () => session).execute(
    { limit: 5, age: { max: 20 } },
    { signal: new AbortController().signal, progress() {} },
  )
  assert.equal(result.success, true)
  assert.equal(result.message, '完成：可见候选人均不符合年龄条件（跳过 3 人），未读取简历')
  assert.equal(result.data.skipped_by_age, 3)
  assert.equal(result.data.stop_reason, 'viewport_complete')
  assert.equal(batch.f.scrolls, 0, '非续筛批次只读当前视口，不为年龄跳过的卡片滚动')
  assert.equal(batch.f.clicks.length, 0)
})

test('设置 age：年龄不符的隐藏卡片不为它滚动，符合的隐藏卡片照常滚动定位后点击', async () => {
  const batch = makeAgeReader([
    { name: '视口内乙', y: 160, baseInfo: '30岁 | 本科' },
    { name: '屏下甲', y: 1800, baseInfo: '28岁 | 本科' },
    { name: '屏下超龄', y: 2100, baseInfo: '45岁 | 本科' },
  ])
  batch.onSnapshot((cards) => {
    // 滚动发生后才把屏下甲带回视口；超龄卡保持在视口外（它已被年龄跳过，不再为它滚动定位）
    if (batch.f.scrolls === 0) return
    const target = cards.find((c) => c.name === '屏下甲')!
    if (target.y > 1000) target.y = 350
  })
  const result = await batch.reader().readBatch({ limit: 5, age: { min: 25, max: 35 } })
  // 视口内乙先读，随后滚动一次把屏下甲带回视口并点击；超龄卡不触发滚动也不点击
  assert.deepEqual(result.resumes.map((r) => r.name), ['视口内乙', '屏下甲'])
  assert.equal(batch.f.scrolls, 1)
  assert.equal(result.skipped_by_age, 1)
  assert.deepEqual([...result.processed_names].sort(), ['屏下甲', '屏下超龄', '视口内乙'])
})

test('checkpoint 续跑沿用年龄跳过计数，不重复累计', async () => {
  const batch = makeAgeReader(structuredClone(AGE_CARDS))
  const checkpoint: ResumeBatchCheckpoint = {}
  batch.deps.checkpoint = checkpoint
  const first = await batch.reader().readBatch({ limit: 1, age: { min: 25, max: 35 } })
  assert.deepEqual(first.resumes.map((r) => r.name), ['刘草威'])
  assert.equal(first.stop_reason, 'limit_reached')
  assert.equal(first.skipped_by_age, 2)
  const second = await batch.reader().readBatch({ limit: 2, age: { min: 25, max: 35 } })
  // 保留已读成果回传，且不再重读刘草威；乙/丙仍在 checkpoint 年龄跳过名单内，无新可读
  assert.deepEqual(second.resumes.map((r) => r.name), ['刘草威'])
  assert.equal(second.skipped_by_age, 2, '恢复续跑沿用 checkpoint 计数，不重复累计已跳过者')
  assert.equal(batch.f.clicks.length, 1, '同一候选人绝不重复点击读取')
})

test('分段筛选按原卡片排重，同名新卡可读；范围变化不得点击', async () => {
  const cards = [ { name:'同名', y:230, geekId:'first', baseInfo:'28岁' }, {name:'同名', y:510, geekId:'second', baseInfo:'28岁'} ]
  const loaded = loadedCandidates(loadedSnapshot(cards))
  const fake = makeAgeReader(cards)
  const rankedScope = loaded[0]!.rankedScope!
  const result = await fake.reader().readBatch({limit:1, excludeNames:['同名'], rankedScope, excludeCards:[loaded[0]!.cardKey!]})
  assert.equal(result.resumes[0]?.cardKey,loaded[1]!.cardKey)
  assert.equal(fake.f.clicks.length,1)
  assert.ok(fake.f.clicks[0]!.y > 510)
  const blocked = await fake.reader().readBatch({limit:1, rankedScope:'b'.repeat(64)})
  assert.equal(blocked.stop_reason,'page_operation_failed')
  assert.match(blocked.failures[0]!.error,/范围/)
  assert.equal(fake.f.clicks.length,1)
})

test('分段回执在重连失败时保留已读原卡和范围，不能把中断当作正常段尾', async () => {
  const cards = [{name:'同名', y:230, geekId:'original', baseInfo:'28岁'}]
  const source = loadedCandidates(loadedSnapshot(cards))[0]!
  const { deps } = makeAgeReader(cards)
  const original = ResumeReader.prototype.readResume
  let connections = 0
  const session: BossSession = {
    snapshot: async () => { const snap = await deps.snapshot(); snap.strings.push('筛选'); return snap },
    click: deps.click, clickBrowse: async () => {}, clickAndType: async () => {},
    pressEscape: async () => { throw new Error('CDP request timed out: Input.dispatchMouseEvent') },
    mouseWheel: async () => {}, captureFullpage: deps.captureFullpage,
    getUrl: async () => 'https://www.zhipin.com/web/chat/recommend', close: async () => {},
  }
  try {
    ResumeReader.prototype.readResume = async () => ({ segments:1, bottomReached:true, width:760, height:2400,
      imageBuffer:Buffer.from('fake-stitched-png'), seamMis:[], suspectSeams:[] })
    const operation = createBossResumeBatchOperation(async () => {
      if (++connections === 1) return session
      throw new CodedOperationError('NOT_LOGGED_IN', 'offline fixture')
    })
    const result = await withLocalRecovery(operation, {env:{}, sleep:async () => {}}).execute(
      { limit: 2, ranked: {job_id:'11111111-1111-4111-8111-111111111111', contact_limit:1} },
      { signal:new AbortController().signal, progress() {} })
    assert.equal(connections,2)
    assert.equal(result.data.stop_reason,'page_operation_failed')
    assert.equal((result.data.resumes as {card_key:string}[])[0]!.card_key,source.cardKey)
    assert.equal(result.data.ranked_scope,source.rankedScope)
    assert.deepEqual(result.data.processed_cards,[source.cardKey])
  } finally { ResumeReader.prototype.readResume = original }
})

test('按姓名旁在线图与灰字精确多选，年龄取交集，跳过不占名额', async () => {
  const batch = makeAgeReader([
    { name: '甲先生', y: 140, baseInfo: '22岁', activity: '在线' },
    { name: '乙先生', y: 310, baseInfo: '28岁', activity: '本周活跃' },
    { name: '丙先生', y: 480, baseInfo: '28岁', activity: '在线' },
    { name: '丁先生', y: 650, baseInfo: '30岁', activity: '刚刚活跃' },
  ])
  const result = await batch.reader().readBatch({ limit: 2, age: { min: 25 }, activity: ['在线', '刚刚活跃'] })
  assert.deepEqual(result.resumes.map(r => r.name), ['丙先生', '丁先生'])
  assert.equal(batch.f.clicks.length, 2)
  assert.equal(result.attempted, 2)
  assert.equal(result.skipped_by_activity, 1)
  assert.equal(result.skipped_by_age, 1)
  assert.equal(result.processed_names.length, 4)
})

test('活跃度缺失、隐藏或只在优势中出现时不点击，状态变化保留引用', async () => {
  const card = { name: '甲先生', y: 160, baseInfo: '28岁', advantage: '在线' }
  const batch = makeAgeReader([card, { ...card, name: '乙先生', y: 350, activity: '在线', hiddenActivity: true },
    { ...card, name: '丙先生', y: 540, activity: '' }])
  const result = await batch.reader().readBatch({ limit: 1, activity: ['在线'] })
  assert.equal(batch.f.clicks.length, 0)
  assert.equal(result.skipped_by_activity, 3)
  const digest = (activity: string) => loadedCandidates(loadedSnapshot([{ ...card, activity }]))[0]!.identityDigest
  assert.ok(digest('在线'))
  assert.equal(digest('在线'), digest('刚刚活跃'))
})

test('重试时状态已变化，不能再点原卡片，继续读取下一张', async () => {
  const batch = makeAgeReader([
    { name: '甲先生', y: 160, baseInfo: '28岁', activity: '在线' },
    { name: '乙先生', y: 350, baseInfo: '28岁', activity: '在线' },
  ])
  const click = batch.deps.click
  let missed = false
  batch.deps.click = async (pt, vp) => {
    if (!missed) { missed = true; return }
    await click(pt, vp)
  }
  batch.onSnapshot(cards => { if (missed) cards[0]!.activity = '刚刚活跃' })
  const result = await batch.reader().readBatch({ limit: 1, activity: ['在线'] })
  assert.deepEqual(result.resumes.map(r => r.name), ['乙先生'])
  assert.equal(result.skipped_by_activity, 1)
  assert.equal(result.failures.length, 0)
})

test('分段筛选同名卡片按独立标识跳过，仅为匹配者使用名额', async () => {
  const cards = [
    { name: '同名', y: 160, geekId: 'first', activity: '本周活跃' },
    { name: '同名', y: 350, geekId: 'second', activity: '在线' },
  ]
  const sources = loadedCandidates(loadedSnapshot(cards))
  const batch = makeAgeReader(cards)
  const checkpoint: ResumeBatchCheckpoint = {}
  batch.deps.checkpoint = checkpoint
  const result = await batch.reader().readBatch({ limit: 1, rankedScope: sources[0]!.rankedScope!, activity: ['在线'] })
  assert.equal(result.resumes[0]?.cardKey, sources[1]!.cardKey)
  assert.deepEqual([...checkpoint.processedCards!], sources.map(c => c.cardKey))
  assert.equal(result.attempted, 1)
  assert.equal(result.skipped_by_activity, 1)
  assert.equal(batch.f.clicks.length, 1)
})
