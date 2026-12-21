/**
 * ChatFilterSelectors 测试：沟通页职位下拉与发起方标签下拉的读取、选择、读回确认。
 * 全部点击走注入的 fake click（记录落点），断言永不点击右上角账号区（top-profile-logout）。
 * 全程离线夹具，不连 Chrome。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ChatFilterSelectors,
  jobLabelOf,
  assertSafeClickPoint,
} from '../src/main/boss/ChatFilterSelectors.js'
import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import {
  inboundSnapshot,
  scriptedInboundSession,
  INBOUND_TARGET_JOB_LABEL,
} from './inboundFixture.js'
import { CodedOperationError } from '../src/main/operations/types.js'

const JOB_NAME = '嵌入式软件工程师'

/** 注入 deps：页面状态按真实鼠标点击次数推进（states[i] = 第 i 次点击后的页面；同段内多次快照一致） */
function sequentialDeps(states: DomSnapshot[]) {
  const clicks: Array<{ x: number; y: number }> = []
  const selectors = new ChatFilterSelectors({
    snapshot: async () => states[Math.min(clicks.length, states.length - 1)]!,
    click: async (point: { x: number; y: number }) => { clicks.push(point) },
    sleep: async () => {},
  })
  return { selectors, clicks }
}

test('jobLabelOf：取「 _ 」前文本；无分隔符原样返回', () => {
  assert.equal(jobLabelOf('嵌入式软件工程师 _ 苏州 5-6K'), JOB_NAME)
  assert.equal(jobLabelOf('全部职位'), '全部职位')
  assert.equal(jobLabelOf(' 嵌入式软件工程师 _ 苏州 5-6K '), JOB_NAME)
})

test('readJobSelection：收起状态读 chat-select-job 文本', () => {
  const { selectors } = sequentialDeps([inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL })])
  assert.equal(selectors.readJobSelection(inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL })), INBOUND_TARGET_JOB_LABEL)
  assert.equal(selectors.readJobSelection(inboundSnapshot({ jobLabel: '全部职位' })), '全部职位')
})

test('readLabelSelection：读 chat-label-more 内 ui-dropmenu-label 文本', () => {
  const { selectors } = sequentialDeps([])
  assert.equal(selectors.readLabelSelection(inboundSnapshot({ labelValue: '牛人发起' })), '牛人发起')
  assert.equal(selectors.readLabelSelection(inboundSnapshot({ labelValue: '我发起' })), '我发起')
})

test('selectJob：已是目标职位时不做任何点击', async () => {
  const { selectors, clicks } = sequentialDeps([inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL })])
  await selectors.selectJob(JOB_NAME)
  assert.deepEqual(clicks, [])
})

test('selectJob：目标=「全部职位」当前即「全部职位」→ 零点击', async () => {
  const { selectors, clicks } = sequentialDeps([inboundSnapshot({ jobLabel: '全部职位' })])
  await selectors.selectJob('全部职位')
  assert.deepEqual(clicks, [])
})

test('selectJob：点开下拉 → 唯一匹配职位项点击 → 读回确认', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位' }),
    inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL }),
  ])
  await selectors.selectJob(JOB_NAME)
  // 两次点击：先职位框展开，再职位项
  assert.equal(clicks.length, 2)
  // 第一次点击落在职位框上（下拉触发区域）
  assert.deepEqual(clicks[0], { x: 100 + 420 / 2, y: 120 + 60 / 2 })
  // 第二次点击落在「嵌入式软件工程师 _ 苏州 5-6K」项上（第二项 LI 中心）
  assert.deepEqual(clicks[1], { x: 110 + 400 / 2, y: 260 + 70 / 2 })
})

test('selectJob：下拉里找不到目标职位 → UI_CHANGED，文案列出全部可选项完整文字', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位' }),
    inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true, jobOptions: ['全部职位', '测试岗 _ 北京 10-15K'] }),
  ])
  await assert.rejects(
    selectors.selectJob('不存在的职位'),
    (error: unknown) => {
      assert.ok(error instanceof CodedOperationError)
      assert.equal(error.code, 'UI_CHANGED')
      assert.match(error.message, /不存在的职位/)
      assert.match(error.message, /测试岗 _ 北京 10-15K/)
      return true
    },
  )
  // 只点了展开，没有点到任何职位项
  assert.equal(clicks.length, 1)
})

test('selectJob：目标职位项不唯一 → UI_CHANGED 并列出重复项', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位' }),
    inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true, jobOptions: ['全部职位', `${JOB_NAME} _ 苏州 5-6K`, `${JOB_NAME} _ 南京 8-9K`] }),
  ])
  await assert.rejects(
    selectors.selectJob(JOB_NAME),
    (error: unknown) => {
      assert.ok(error instanceof CodedOperationError)
      assert.equal(error.code, 'UI_CHANGED')
      assert.match(error.message, /2 个/)
      return true
    },
  )
  assert.equal(clicks.length, 1)
})

test('selectJob：点击职位项后读回不符 → PagePostconditionError（unmet 可重试）', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位' }),
    inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true }),
    // 读回仍是「全部职位」→ 判切换未生效
    inboundSnapshot({ jobLabel: '全部职位' }),
  ])
  await assert.rejects(
    selectors.selectJob(JOB_NAME),
    (error: unknown) => {
      assert.ok(error instanceof Error)
      assert.match(error.message, /切换未生效|未生效/)
      return true
    },
  )
  assert.equal(clicks.length, 2)
})

test('selectInboundLabel：已是「牛人发起」时不做任何点击', async () => {
  const { selectors, clicks } = sequentialDeps([inboundSnapshot({ labelValue: '牛人发起' })])
  await selectors.selectInboundLabel()
  assert.deepEqual(clicks, [])
})

test('selectInboundLabel：点开面板 → 点「牛人发起」→ 读回确认', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ labelValue: '我发起' }),
    inboundSnapshot({ labelValue: '我发起', labelPanel: true }),
    inboundSnapshot({ labelValue: '牛人发起' }),
  ])
  await selectors.selectInboundLabel()
  assert.equal(clicks.length, 2)
  // 第一次点击落在标签下拉框上
  assert.deepEqual(clicks[0], { x: 860 + 180 / 2, y: 122 + 56 / 2 })
  // 第二次点击落在「牛人发起」LI 上（第二项）
  assert.deepEqual(clicks[1], { x: 710 + 110 + 100 / 2, y: 200 + 60 / 2 })
})

test('selectInboundLabel：点开后未出现 more-label 面板 → UI_CHANGED', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ labelValue: '我发起' }),
    // 点击后面板未渲染（无 UL.more-label）→ fail-loud
    inboundSnapshot({ labelValue: '我发起' }),
  ])
  await assert.rejects(
    selectors.selectInboundLabel(),
    (error: unknown) => {
      assert.ok(error instanceof CodedOperationError)
      assert.equal(error.code, 'UI_CHANGED')
      assert.match(error.message, /牛人发起|面板/)
      return true
    },
  )
  assert.equal(clicks.length, 1)
})

test('所有点击落点都不落在右上角账号区（y<110 且 x>视口 80%），也不点 top-profile-logout 子树', async () => {
  const viewport = { width: 1249, height: 1277 }
  // 走完「选职位 + 选标签」完整流程
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起' }),
    inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起' }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起' }),
  ])
  await selectors.selectJob(JOB_NAME)
  await selectors.selectInboundLabel()
  assert.ok(clicks.length >= 4)
  for (const point of clicks) {
    assert.ok(!(point.y < 110 && point.x > viewport.width * 0.8), `落点 ${JSON.stringify(point)} 落在账号区`)
    assert.ok(point.x >= 0 && point.x <= viewport.width && point.y >= 0 && point.y <= viewport.height)
  }
})

test('assertSafeClickPoint：账号区落点（y<110 且 x>80% 视口宽）拒绝，其余放行', () => {
  const viewport = { width: 1249, height: 1277 }
  assert.throws(() => assertSafeClickPoint({ x: 1100, y: 50 }, viewport), /账号区/)
  assert.doesNotThrow(() => assertSafeClickPoint({ x: 1100, y: 120 }, viewport))
  assert.doesNotThrow(() => assertSafeClickPoint({ x: 900, y: 50 }, viewport))
  assert.doesNotThrow(() => assertSafeClickPoint({ x: 1000, y: 130 }, viewport))
})

// ---------- P2-4：上次运行中断把下拉/面板留在展开态时，不点触发器直接读选项 ----------

test('selectJob：开始时下拉已展开（ui-dropmenu-visible）→ 不点触发器，直接点目标职位项', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL }),
  ])
  const changed = await selectors.selectJob(JOB_NAME)
  assert.equal(changed, true)
  // 只有职位项点击，没有下拉框触发器点击
  assert.equal(clicks.length, 1)
  assert.deepEqual(clicks[0], { x: 110 + 400 / 2, y: 260 + 70 / 2 })
})

test('selectJob：已展开且目标已是当前选择 → 仍只点一次选项（展开态读不到收起标签）', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, jobDropdown: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL }),
  ])
  const changed = await selectors.selectJob(JOB_NAME)
  assert.equal(changed, true)
  assert.equal(clicks.length, 1)
})

test('selectInboundLabel：开始时面板已展开（more-label 可见）→ 不点触发器，直接点「牛人发起」', async () => {
  const { selectors, clicks } = sequentialDeps([
    inboundSnapshot({ labelValue: '我发起', labelPanel: true }),
    inboundSnapshot({ labelValue: '牛人发起' }),
  ])
  const changed = await selectors.selectInboundLabel()
  assert.equal(changed, true)
  assert.equal(clicks.length, 1)
  assert.deepEqual(clicks[0], { x: 710 + 110 + 100 / 2, y: 200 + 60 / 2 })
})
