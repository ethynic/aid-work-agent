/**
 * boss_inbound_read operation 测试：fake session 注入，覆盖参数校验（connect 前）、
 * 引用不在名单 NO_MATCHING_CANDIDATES、列表逐格滚动（下/上/超上限）、身份不符不读简历、
 * 三种跳过（not_inbound / already_replied / no_online_resume）、读取成功且浮层被关闭、
 * 读取失败也关闭浮层、physicalWheel 缺失 fail-loud。
 * 读取阶段用真实 imageOps（encodePng 造帧 + 真实 sameViewAt/stitchParts），全程离线不连 Chrome。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { createBossInboundReadOperation } from '../src/main/operations/bossInboundRead.js'
import type { OpContext, BossOperation } from '../src/main/operations/types.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import {
  inboundSnapshot,
  inboundConversationItem,
  inboundMessages,
  myselfMessage,
  friendMessage,
  scriptedInboundSession,
  INBOUND_NAME,
  INBOUND_JOB,
  INBOUND_AVATAR_SRC,
  INBOUND_TARGET_JOB_LABEL,
  type InboundPageOpts,
} from './inboundFixture.js'
import { inboundReference, inboundConversations } from '../src/main/boss/ChatInboundExecutor.js'
import { encodePng } from '../src/main/boss/imageOps.js'
import type { ClickPoint, DomSnapshot } from '../src/main/boss/domSnapshot.js'

function silentCtx(): OpContext {
  return { signal: new AbortController().signal, progress: () => {} }
}

const JOB = '嵌入式软件工程师'
/** 列表里的目标条目（唯一同名） */
const targetItem = (y: number, selected = false) =>
  inboundConversationItem({ y, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37', unread: 1, selected })
const otherItem = (y: number) => inboundConversationItem({ y, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg' })

/** 组装一个流程状态的页面快照（选职位/选标签阶段带下拉条，会话打开后带头部与消息） */
function flowPage(opts: {
  clickCount: number
  jobLabel?: string
  labelValue?: string
  jobDropdown?: boolean
  labelPanel?: boolean
  itemY?: number
  opened?: { replied?: boolean; notInbound?: boolean; headerName?: string }
  overlay?: InboundPageOpts['overlay']
}): DomSnapshot {
  const { clickCount } = opts
  const listBase: InboundPageOpts = { jobLabel: opts.jobLabel ?? '全部职位', labelValue: opts.labelValue ?? '牛人发起' }
  if (clickCount < 5) {
    return inboundSnapshot({
      ...listBase,
      jobDropdown: opts.jobDropdown,
      labelPanel: opts.labelPanel,
      items: [targetItem(opts.itemY ?? 400), otherItem(900)],
    })
  }
  const opened = opts.opened
  const messages = !opened
    ? inboundMessages()
    : opened.notInbound
      ? [myselfMessage('你好，我们正在招人', 320), friendMessage('好的', 370)]
      : inboundMessages({ replied: opened.replied })
  return inboundSnapshot({
    ...listBase,
    items: [targetItem(400, true), otherItem(900)],
    header: { name: opened?.headerName ?? INBOUND_NAME, job: INBOUND_JOB, resumeBtn: true },
    messages,
    overlay: opts.overlay,
  })
}

/** 成功场景的简历画布（iframe 文档内 320x340，owner 在 (90,0)，屏幕 rect {x:90,y:0,w:320,h:340}） */
const CANVAS_BOUNDS: [number, number, number, number] = [0, 0, 320, 340]
const overlayOpen = { closeBtn: true, canvas: CANVAS_BOUNDS }

/**
 * 标准读取流程脚本（snapshot 按点击次数推进；wheels 仅用于滚动场景与读取失败场景）：
 * 0 初始（全部职位+我发起）→1 职位下拉开→2 职位已选→3 标签面板开→4 牛人发起（列表）→
 * 5 会话已打开→6 简历浮层开→7 浮层已关。
 */
function readSession(opts: {
  itemYAt?: (wheels: number) => number
  opened?: { replied?: boolean; notInbound?: boolean; headerName?: string }
  overlayAt6?: InboundPageOpts['overlay'] | ((wheels: number) => InboundPageOpts['overlay'])
  pageJob?: string
  pageLabel?: string
  frame?: Buffer
  onWheel?: (deltaY: number) => void
}) {
  return scriptedInboundSession((clickCount, wheels) => {
    const overlay = typeof opts.overlayAt6 === 'function' ? opts.overlayAt6(wheels) : opts.overlayAt6
    switch (clickCount) {
      case 0: return flowPage({ clickCount: 0, jobLabel: opts.pageJob ?? '全部职位', labelValue: opts.pageLabel ?? '我发起', itemY: opts.itemYAt?.(0) })
      case 1: return flowPage({ clickCount: 1, labelValue: '我发起', jobDropdown: true, itemY: opts.itemYAt?.(0) })
      case 2: return flowPage({ clickCount: 2, jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', itemY: opts.itemYAt?.(0) })
      case 3: return flowPage({ clickCount: 3, jobLabel: INBOUND_TARGET_JOB_LABEL, labelPanel: true, itemY: opts.itemYAt?.(0) })
      case 4: return flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: opts.itemYAt?.(wheels) })
      case 5: return flowPage({ clickCount: 5, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: opts.opened })
      case 6: return flowPage({ clickCount: 6, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: opts.opened, overlay })
      default: return flowPage({ clickCount: 7, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: opts.opened })
    }
  }, { captureFullpage: opts.frame, onWheel: opts.onWheel })
}

/** 测试提速：注入 noop sleep（真实节奏由真机验证覆盖） */
const noSleep = { sleep: async () => {} }

const validTarget = () => {
  const snap = inboundSnapshot({ items: [targetItem(400)] })
  const item = inboundConversations(snap)[0]!
  return { ref: inboundReference(item.boss_target), boss_target: item.boss_target }
}

async function execute(op: BossOperation<{ name?: string; candidate_ref?: string; job_name?: string }>, args: { name?: string; candidate_ref?: string; job_name?: string }) {
  return op.execute(args, silentCtx())
}

test('参数校验在连接 Chrome 之前失败：姓名空/超 30 字、引用格式错、职位缺失 → INVALID_ARGUMENT 且工厂零调用', async () => {
  let connected = 0
  const factory = async () => { connected++; throw new Error('不应连接 Chrome') }
  const op = createBossInboundReadOperation(factory, noSleep)
  const good = validTarget()
  const cases: Array<{ name?: string; candidate_ref?: string; job_name?: string }> = [
    { candidate_ref: good.ref, job_name: JOB },
    { name: '   ', candidate_ref: good.ref, job_name: JOB },
    { name: 'x'.repeat(31), candidate_ref: good.ref, job_name: JOB },
    { name: INBOUND_NAME, candidate_ref: 'boss-inbound-v1:123:abc', job_name: JOB },
    { name: INBOUND_NAME, candidate_ref: 'boss-card-v1:1766000000000:' + 'a'.repeat(64), job_name: JOB },
    { name: INBOUND_NAME, candidate_ref: good.ref },
    { name: INBOUND_NAME, candidate_ref: good.ref, job_name: '' },
    { name: INBOUND_NAME, candidate_ref: good.ref, job_name: 'x'.repeat(101) },
  ]
  for (const args of cases) {
    const r = await execute(op, args)
    assert.equal(r.success, false, JSON.stringify(args))
    assert.equal(r.code, 'INVALID_ARGUMENT', JSON.stringify(args))
    assert.equal(r.effect, 'none')
  }
  assert.equal(connected, 0)
})

test('引用不在当前「牛人发起」名单 → NO_MATCHING_CANDIDATES，不点击任何条目', async () => {
  const missing = inboundSnapshot({ items: [otherItem(400)] })
  const item = inboundConversations(missing)[0]!
  const { factory, clicks, wheels } = scriptedInboundSession((clickCount) => {
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: [otherItem(400)] })
    if (clickCount === 1) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true, items: [otherItem(400)] })
    if (clickCount === 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: [otherItem(400)] })
    if (clickCount === 3) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true, items: [otherItem(400)] })
    return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, items: [otherItem(400)] })
  })
  const r = await execute(createBossInboundReadOperation(factory, noSleep), {
    name: INBOUND_NAME, candidate_ref: inboundReference(item.boss_target), job_name: JOB,
  })
  assert.equal(r.success, false)
  assert.equal(r.code, 'NO_MATCHING_CANDIDATES')
  assert.match(r.message, /已不在当前「牛人发起」名单/)
  // 只点了职位与标签恢复，绝不点条目；目标整窗缺失 → 先回顶（2 步）再确认不在名单
  assert.equal(clicks.length, 4)
  assert.deepEqual(wheels, [
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
  ])
})

test('条目在视口下方：逐格向下滚动（+1 格/次）直到完整进入列表可视区再点击', async () => {
  const { factory, clicks, wheels } = readSession({ itemYAt: (w) => (w === 0 ? 1500 : 500), overlayAt6: { closeBtn: true } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true, r.message)
  // 仅 1 格滚动，向下为 deltaY=-120，每格 1 notches，落点在列表可视区中部
  assert.equal(wheels.length, 1)
  assert.equal(wheels[0]!.deltaY, -120)
  assert.equal(wheels[0]!.notches, 1)
  assert.deepEqual(wheels[0]!.point, { x: 416 + 600 / 2, y: 392 + 760 / 2 })
  // 第 5 次点击是条目（前 4 次为职位/标签恢复），落点在滚动后的条目上；后续收尾由「读取成功」用例覆盖
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 500 + 110 / 2 })
  assert.ok(clicks.length >= 5)
})

test('条目在视口上方：向上滚动（deltaY=+120）后定位点击', async () => {
  const { factory, clicks, wheels } = readSession({ itemYAt: (w) => (w === 0 ? 100 : 500), overlayAt6: { closeBtn: true } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true, r.message)
  // 目标已在窗口内且在上方：不回顶，直接单步向上逐格滚（+120、1 格）
  assert.equal(wheels.length, 1)
  assert.equal(wheels[0]!.deltaY, 120)
  assert.equal(wheels[0]!.notches, 1)
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 500 + 110 / 2 })
})

test('滚动 24 格仍见不到目标 → UI_CHANGED，不再点击', async () => {
  const { factory, clicks, wheels } = readSession({ itemYAt: () => 1500 })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /24/)
  assert.equal(wheels.length, 24)
  assert.equal(clicks.length, 4)
})

test('会话没有 physicalWheel → fail-loud（UI_CHANGED），零滚动零点击条目', async () => {
  const clicks: ClickPoint[] = []
  const factory = async () => ({
    snapshot: async () => flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: 1500 }),
    click: async (p: ClickPoint) => { clicks.push(p) },
    clickBrowse: async () => {},
    clickAndType: async () => {},
    mouseWheel: async () => {},
    pressEscape: async () => {},
    captureFullpage: async () => Buffer.alloc(10),
    getUrl: async () => 'https://www.zhipin.com/web/chat/index',
    close: async () => {},
  } as unknown as BossSession)
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /physicalWheel|滚轮/)
  // 职位与标签已恢复（零点击：夹具直接给已选状态），条目未点击
  assert.deepEqual(clicks, [])
})

test('身份不符（打开的头部姓名不是目标）→ UI_CHANGED，不点在线简历、不开浮层', async () => {
  const { factory, clicks } = readSession({ opened: { headerName: '别人' } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(r.data.skipped, undefined)
  // 5 次点击（含条目），没有在线简历按钮与关闭按钮点击
  assert.equal(clicks.length, 5)
})

test('非牛人主动（无系统行且首条消息是我方）→ skipped=not_inbound，不读简历不点浮层', async () => {
  const { factory, clicks } = readSession({ opened: { notInbound: true } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true)
  assert.equal(r.effect, 'none')
  assert.equal(r.data.skipped, 'not_inbound')
  assert.equal(clicks.length, 5)
})

test('我方已回复 → skipped=already_replied，不读简历', async () => {
  const { factory, clicks } = readSession({ opened: { replied: true } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true)
  assert.equal(r.data.skipped, 'already_replied')
  assert.equal(clicks.length, 5)
})

test('未开放在线简历（无大画布）→ skipped=no_online_resume，仍点关闭按钮收尾', async () => {
  const { factory, clicks } = readSession({ overlayAt6: { closeBtn: true } })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true)
  assert.equal(r.data.skipped, 'no_online_resume')
  // 第 6 次点击是在线简历按钮，第 7 次是浮层关闭按钮
  assert.equal(clicks.length, 7)
  assert.deepEqual(clicks[5], { x: 900 + 130 / 2, y: 196 + 40 / 2 })
  assert.deepEqual(clicks[6], { x: 940 + 50 / 2, y: 30 + 40 / 2 })
})

test('读取成功：返回简历契约 payload + boss_target + inbound 标记，浮层经 close-btn 关闭', async () => {
  const framePng = encodePng({ data: Buffer.alloc(410 * 340 * 4, 200), width: 410, height: 340 })
  const { factory, clicks } = readSession({ opened: {}, overlayAt6: overlayOpen, frame: framePng })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'none')
  assert.equal(r.data.skipped, undefined)
  assert.equal(r.data.candidate_name, INBOUND_NAME)
  assert.equal(r.data.name_source, 'param')
  assert.equal(r.data.job_name, JOB)
  assert.deepEqual(r.data.boss_target, good.boss_target)
  assert.deepEqual(r.data.inbound, { initiated: 'candidate', replied: false })
  const images = r.data.images as Array<{ name: string; mime_type: string; base64: string }>
  assert.equal(images.length, 1)
  assert.ok(images[0]!.base64.length > 100)
  assert.equal(r.data.bottom_reached, true)
  assert.ok(r.data.operation_recovery)
  // 点击序列：职位框、职位项、标签框、牛人发起、条目、在线简历、关闭按钮
  assert.equal(clicks.length, 7)
  assert.deepEqual(clicks[5], { x: 900 + 130 / 2, y: 196 + 40 / 2 })
  assert.deepEqual(clicks[6], { x: 940 + 50 / 2, y: 30 + 40 / 2 })
  assert.match(r.message, new RegExp(INBOUND_NAME))
})

test('读取失败（分段采图期间画布消失）→ 失败返回，但浮层仍被关闭', async () => {
  const { factory, clicks } = readSession({
    opened: {},
    // clicks===6 期间，发生向下滚轮（分段采集）后画布消失 → matchesCanvas 失败
    overlayAt6: (wheels) => (wheels > 0 ? { closeBtn: true } : overlayOpen),
    frame: Buffer.alloc(10),
  })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /画布消失或几何已变化/)
  // 失败路径仍执行了浮层关闭点击
  assert.equal(clicks.length, 7)
  assert.deepEqual(clicks[6], { x: 940 + 50 / 2, y: 30 + 40 / 2 })
})

test('点击在线简历后浮层未出现（无 dialog-wrap.active）→ UI_CHANGED（点击未生效），不当成未开放在线简历', async () => {
  const { factory, clicks } = readSession({ overlayAt6: undefined, frame: Buffer.alloc(10) })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /浮层未出现/)
  assert.equal(r.data.skipped, undefined)
  // 在线简历按钮已点击（第 6 次），没有关闭按钮点击（浮层不存在，无需收尾）
  assert.equal(clicks.length, 6)
  assert.deepEqual(clicks[5], { x: 900 + 130 / 2, y: 196 + 40 / 2 })
})

// ---------- 点击条目后会话切换异步完成：轮询核验（真机 2026-12-18 P1 修复） ----------

test('点击条目后前两次快照仍是未选中态，第 3 次核验通过：继续读取流程且条目只点一次', async () => {
  const framePng = encodePng({ data: Buffer.alloc(410 * 340 * 4, 200), width: 410, height: 340 })
  const wrongReads = 2
  let postClickReads = 0
  const { factory, clicks } = scriptedInboundSession((clickCount) => {
    if (clickCount < 5) {
      switch (clickCount) {
        case 0: return flowPage({ clickCount: 0, labelValue: '我发起', itemY: 400 })
        case 1: return flowPage({ clickCount: 1, labelValue: '我发起', jobDropdown: true, itemY: 400 })
        case 2: return flowPage({ clickCount: 2, jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', itemY: 400 })
        case 3: return flowPage({ clickCount: 3, jobLabel: INBOUND_TARGET_JOB_LABEL, labelPanel: true, itemY: 400 })
        default: return flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: 400 })
      }
    }
    if (clickCount === 5) {
      // 点击条目后会话切换异步进行：前 wrongReads 次核验读到「未选中联系人」，之后正确
      postClickReads++
      return postClickReads <= wrongReads
        ? flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: 400 })
        : flowPage({ clickCount: 5, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {} })
    }
    if (clickCount === 6) return flowPage({ clickCount: 6, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {}, overlay: overlayOpen })
    return flowPage({ clickCount: 7, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {} })
  }, { captureFullpage: framePng })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true, r.message)
  assert.equal(r.data.skipped, undefined)
  assert.equal(r.data.candidate_name, INBOUND_NAME)
  // 核验轮询：2 次未选中 + 第 3 次通过，未多读
  assert.equal(postClickReads, wrongReads + 1)
  // 点击序列：职位框、职位项、标签框、牛人发起、条目、在线简历、关闭按钮——条目只点一次
  assert.equal(clicks.length, 7)
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 400 + 110 / 2 })
  assert.deepEqual(clicks[5], { x: 900 + 130 / 2, y: 196 + 40 / 2 })
  assert.deepEqual(clicks[6], { x: 940 + 50 / 2, y: 30 + 40 / 2 })
})

test('轮询 10 次仍核验失败（会话始终未选中目标）：抛最后一次 UI_CHANGED，不重复点击条目、不点在线简历', async () => {
  let postClickReads = 0
  const { factory, clicks } = scriptedInboundSession((clickCount) => {
    if (clickCount < 5) {
      switch (clickCount) {
        case 0: return flowPage({ clickCount: 0, labelValue: '我发起', itemY: 400 })
        case 1: return flowPage({ clickCount: 1, labelValue: '我发起', jobDropdown: true, itemY: 400 })
        case 2: return flowPage({ clickCount: 2, jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', itemY: 400 })
        case 3: return flowPage({ clickCount: 3, jobLabel: INBOUND_TARGET_JOB_LABEL, labelPanel: true, itemY: 400 })
        default: return flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: 400 })
      }
    }
    // 点击后每次核验都停在「未选中联系人」
    postClickReads++
    return flowPage({ clickCount: 4, jobLabel: INBOUND_TARGET_JOB_LABEL, itemY: 400 })
  })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /无法唯一核验/)
  // 轮询恰好 10 次后放弃
  assert.equal(postClickReads, 10)
  // 只有 4 次选择点击 + 1 次条目点击；条目未被重复点击，在线简历按钮未点击
  assert.equal(clicks.length, 5)
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 400 + 110 / 2 })
})

test('目标不在当前 DOM 窗口（读靠下后再读靠上）：先回顶再解析，找到后向下滚入可视区', async () => {
  const wang = () => inboundConversationItem({ y: 400, name: '王五', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/w.jpg' })
  // wheels=0：上次读取留下的靠后窗口（无目标）；1..2：回顶窗（目标 y=1500，视口下方）；≥3：向下滚 1 格进入可视区
  const listState = (wheelCount: number) => {
    if (wheelCount === 0) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, items: [otherItem(400), wang()] })
    if (wheelCount <= 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, items: [targetItem(1500), wang()] })
    return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, items: [targetItem(500), wang()] })
  }
  // 选择阶段的列表内容无关紧要（固定窗口），用夹具条目数组
  const fillerItems = () => [otherItem(400), wang()]
  const { factory, clicks, wheels } = scriptedInboundSession((clickCount, wheelCount) => {
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: fillerItems() })
    if (clickCount === 1) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true, items: fillerItems() })
    if (clickCount === 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: fillerItems() })
    if (clickCount === 3) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true, items: fillerItems() })
    if (clickCount === 4) return listState(wheelCount)
    if (clickCount === 5) return flowPage({ clickCount: 5, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {} })
    if (clickCount === 6) return flowPage({ clickCount: 6, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {}, overlay: { closeBtn: true } })
    return flowPage({ clickCount: 7, jobLabel: INBOUND_TARGET_JOB_LABEL, opened: {} })
  })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, true, r.message)
  // 滚轮序列：回顶 2 步（+120×3 格）→ 向下 1 格滚入可视区
  assert.deepEqual(wheels, [
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: -120, notches: 1 },
  ])
  // 条目点击在向下滚入后的位置，只点一次（第 5 次点击）
  assert.equal(clicks.length, 7)
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 500 + 110 / 2 })
  assert.equal(r.data.skipped, 'no_online_resume')
})

// ---------- 逐格滚动中途目标被窗口化重排挤出 DOM 窗口（CodeReview 测试缺口钉住） ----------

test('逐格滚动 1 格后目标被窗口化重排挤出 DOM 窗口 → UI_CHANGED（丢失），不继续滚动不点击条目', async () => {
  // wheels=0：目标在窗口内（视口下方 y=1500，首查解析成功，不回顶）；
  // wheels≥1：窗口化重排把目标挤出 DOM 窗口 → resolveStrict 报「逐格滚动中丢失」
  const { factory, clicks, wheels } = scriptedInboundSession((clickCount, wheelCount) => {
    const items = wheelCount === 0
      ? [targetItem(1500), otherItem(400)]
      : [otherItem(400), otherItem(530)]
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items })
    if (clickCount === 1) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true, items })
    if (clickCount === 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items })
    if (clickCount === 3) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true, items })
    return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, items })
  })
  const good = validTarget()
  const r = await execute(createBossInboundReadOperation(factory, noSleep), { name: INBOUND_NAME, candidate_ref: good.ref, job_name: JOB })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(r.effect, 'none')
  assert.match(r.message, /逐格滚动中从列表窗口丢失/)
  // 只滚了第 1 格（-120、1 格，落点列表可视区中部）就发现丢失：不继续滚动、不点条目、不点在线简历
  assert.equal(wheels.length, 1)
  assert.deepEqual(wheels[0], { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: -120, notches: 1 })
  // 只有 4 次选择点击（职位框/职位项/标签框/牛人发起），条目与在线简历按钮均未点击
  assert.equal(clicks.length, 4)
})

// ---------- 同名不同头像（评审修复问题 4：身份核验按四元组收窄，不再按「同名必须唯一」） ----------

const TWIN_NAME = '同名牛人'
const TWIN_AVATAR_A = 'https://img.example.com/geek/twin-a.jpg'
const TWIN_AVATAR_B = 'https://img.example.com/geek/twin-b.jpg'
const twinItem = (y: number, avatarSrc: string, selected = false) =>
  inboundConversationItem({ y, name: TWIN_NAME, job: JOB, avatar: avatarSrc, time: '10:37', unread: 1, selected })

/** 同名两条（A 在 y=400 / B 在 y=640）的页面，opened 时 A 或 B 选中并带头部与消息 */
function twinPage(opts: { selected?: 'A' | 'B'; headerJob?: string; overlay?: InboundPageOpts['overlay'] } = {}): DomSnapshot {
  const opened = opts.selected !== undefined
  const items = opened
    ? [twinItem(400, TWIN_AVATAR_A, opts.selected === 'A'), twinItem(640, TWIN_AVATAR_B, opts.selected === 'B')]
    : [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)]
  return inboundSnapshot({
    jobLabel: INBOUND_TARGET_JOB_LABEL,
    items,
    ...(opened ? {
      header: { name: TWIN_NAME, job: opts.headerJob ?? JOB, resumeBtn: true },
      messages: inboundMessages({ name: TWIN_NAME }),
      ...(opts.overlay ? { overlay: opts.overlay } : {}),
    } : {}),
  })
}

function twinReadSession(opts: { selected?: 'A' | 'B'; headerJob?: string; overlay?: InboundPageOpts['overlay']; frame?: Buffer } = {}) {
  return scriptedInboundSession((clickCount) => {
    switch (clickCount) {
      case 0: return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
      case 1: return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true, items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
      case 2: return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
      case 3: return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true, items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
      case 4: return twinPage({})
      case 5: return twinPage({ selected: opts.selected ?? 'A', headerJob: opts.headerJob })
      case 6: return twinPage({ selected: opts.selected ?? 'A', headerJob: opts.headerJob, overlay: opts.overlay })
      default: return twinPage({ selected: opts.selected ?? 'A', headerJob: opts.headerJob })
    }
  }, { captureFullpage: opts.frame })
}

test('列表里两条同名不同头像：read 按引用唯一定位目标并成功读取（核验按四元组收窄同名条目）', async () => {
  const framePng = encodePng({ data: Buffer.alloc(410 * 340 * 4, 200), width: 410, height: 340 })
  const { factory, clicks } = twinReadSession({ selected: 'A', overlay: { closeBtn: true, canvas: CANVAS_BOUNDS }, frame: framePng })
  const refSnap = inboundSnapshot({ items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
  const target = inboundConversations(refSnap)[0]!
  const r = await execute(createBossInboundReadOperation(factory, noSleep), {
    name: TWIN_NAME, candidate_ref: inboundReference(target.boss_target), job_name: JOB,
  })
  assert.equal(r.success, true, r.message)
  assert.equal(r.data.skipped, undefined)
  assert.deepEqual(r.data.boss_target, target.boss_target)
  // 条目点击落在 A（y=400），随后在线简历与浮层关闭各一次
  assert.deepEqual(clicks[4], { x: 436 + 560 / 2, y: 400 + 110 / 2 })
  assert.equal(clicks.length, 7)
})

test('同名不同头像且点开后选中的是另一同名条目 → UI_CHANGED 安全退出：不读简历、不点在线简历', async () => {
  const { factory, clicks } = twinReadSession({ selected: 'B' })
  const refSnap = inboundSnapshot({ items: [twinItem(400, TWIN_AVATAR_A), twinItem(640, TWIN_AVATAR_B)] })
  const target = inboundConversations(refSnap)[0]!
  const r = await execute(createBossInboundReadOperation(factory, noSleep), {
    name: TWIN_NAME, candidate_ref: inboundReference(target.boss_target), job_name: JOB,
  })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(r.data.skipped, undefined)
  // 条目已点击（第 5 次），但身份核验不过：在线简历按钮从未点击
  assert.equal(clicks.length, 5)
})

test('头部职位不符（姓名一致）→ UI_CHANGED 安全退出，不读简历', async () => {
  const { factory, clicks } = twinReadSession({ selected: 'A', headerJob: '别的职位' })
  const refSnap = inboundSnapshot({ items: [twinItem(400, TWIN_AVATAR_A)] })
  const target = inboundConversations(refSnap)[0]!
  const r = await execute(createBossInboundReadOperation(factory, noSleep), {
    name: TWIN_NAME, candidate_ref: inboundReference(target.boss_target), job_name: JOB,
  })
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(clicks.length, 5)
})
