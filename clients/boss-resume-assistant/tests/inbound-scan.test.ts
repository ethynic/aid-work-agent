/**
 * boss_inbound_scan operation 测试：fake session 注入，覆盖参数校验（connect 前）、
 * 已选职位零点击、选职位+选标签完整流程、名单 candidate_ref 附带、UI_CHANGED 透传。
 * 全程离线夹具，不连 Chrome。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { createBossInboundScanOperation } from '../src/main/operations/bossInboundScan.js'
import type { OpContext } from '../src/main/operations/types.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import {
  inboundSnapshot,
  inboundConversationItem,
  scriptedInboundSession,
  INBOUND_NAME,
  INBOUND_JOB,
  INBOUND_AVATAR_SRC,
  INBOUND_TARGET_JOB_LABEL,
} from './inboundFixture.js'
import { inboundReference } from '../src/main/boss/ChatInboundExecutor.js'
import { avatarDigest } from '../src/main/boss/LoadedCandidateNavigation.js'

function silentCtx(): OpContext {
  return { signal: new AbortController().signal, progress: () => {} }
}

/** 测试提速：注入 noop sleep（真实节奏由真机验证覆盖） */
const noSleep = { sleep: async () => {} }

/** 统计工厂被调用次数：INVALID_ARGUMENT 必须在连接 Chrome 之前返回（工厂计数为 0） */
function countingFactory(base: () => Promise<BossSession>) {
  let connected = 0
  const factory = async () => {
    connected++
    return base()
  }
  return { factory, calls: () => connected }
}

const listItems = [
  inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37', unread: 2 }),
  inboundConversationItem({ y: 530, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg', time: '昨天' }),
]

test('job_name 缺失或超过 100 字 → INVALID_ARGUMENT，且不连 Chrome（工厂零调用）', async () => {
  const f = countingFactory(async () => { throw new Error('不应连接') })
  const op = createBossInboundScanOperation(f.factory, noSleep)
  for (const job_name of [undefined, '', '   ', 'x'.repeat(101)]) {
    const r = await op.execute({ job_name }, silentCtx())
    assert.equal(r.success, false, String(job_name))
    assert.equal(r.code, 'INVALID_ARGUMENT')
    assert.equal(r.effect, 'none')
  }
  assert.equal(f.calls(), 0)
})

test('已选职位且标签为「牛人发起」→ 零点击直接返回名单（effect=none，含 selection）', async () => {
  const { factory, clicks } = scriptedInboundSession(() => inboundSnapshot({
    jobLabel: INBOUND_TARGET_JOB_LABEL,
    items: listItems,
  }))
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, true)
  assert.equal(r.code, 'OK')
  assert.equal(r.effect, 'none')
  assert.deepEqual(clicks, [])
  assert.deepEqual(r.data.selection, { job: '嵌入式软件工程师', label: '牛人发起' })
  const items = r.data.items as Array<Record<string, unknown>>
  assert.equal(items.length, 2)
  assert.equal(items[0]!.name, INBOUND_NAME)
  assert.equal(items[0]!.job, INBOUND_JOB)
  assert.equal(items[0]!.time, '10:37')
  assert.equal(items[0]!.unread, 2)
  const bossTarget = items[0]!.boss_target as Record<string, unknown>
  assert.equal(bossTarget.avatar, avatarDigest(INBOUND_AVATAR_SRC))
  // 引用格式合法，且用引用自身的签发时间可重算出同一摘要（同四元组同一引用）
  const ref = items[0]!.candidate_ref as string
  const issued = /^boss-inbound-v1:(\d{13}):[a-f0-9]{64}$/.exec(ref)!
  assert.equal(inboundReference(bossTarget as never, Number(issued[1])), ref)
  assert.match(r.message, /2 条/)
  assert.ok(r.data.operation_recovery)
})

test('「全部职位」+「我发起」初始状态：完整走选职位与选标签流程后返回名单', async () => {
  const { factory, clicks } = scriptedInboundSession((clickCount) => {
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: listItems })
    if (clickCount === 1) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true })
    if (clickCount === 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: listItems })
    if (clickCount === 3) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true })
    return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: listItems })
  })
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.deepEqual(r.data.selection, { job: '嵌入式软件工程师', label: '牛人发起' })
  assert.equal((r.data.items as unknown[]).length, 2)
  // 4 次真实点击：职位框、职位项、标签框、牛人发起
  assert.equal(clicks.length, 4)
})

test('选职位失败（下拉找不到目标）→ UI_CHANGED 透传，不带名单', async () => {
  const { factory, clicks } = scriptedInboundSession((clickCount) => {
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', items: listItems })
    return inboundSnapshot({ jobLabel: '全部职位', jobDropdown: true, jobOptions: ['全部职位', '测试岗 _ 北京 10-15K'] })
  })
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.match(r.message, /嵌入式软件工程师/)
  assert.equal(clicks.length, 1)
  assert.equal(r.data.items, undefined)
})

test('账号摘要不可读（无账号区）→ UI_CHANGED，不点击任何控件', async () => {
  const { factory, clicks } = scriptedInboundSession(() => inboundSnapshot({
    jobLabel: INBOUND_TARGET_JOB_LABEL,
    account: false,
    items: listItems,
  }))
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.deepEqual(clicks, [])
})

test('选职位/标签发生点击后：轮询等列表稳定（连续两次条目身份一致）再产出名单，不产出重载前的旧名单', async () => {
  const listV1 = [inboundConversationItem({ y: 400, name: '旧名单牛人', job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC })]
  const listV2 = [inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37' })]
  const snaps = [
    inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: listV1 }),
    inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: listV1 }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true }),
    // 选择刚完成：标签已切但列表还在旧数据（真机列表重载中）
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: listV1 }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: listV1 }),
    // 列表重载完成，之后稳定
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: listV2 }),
    inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: listV2 }),
  ]
  let i = 0
  const factory = async () => ({
    snapshot: async () => snaps[Math.min(i++, snaps.length - 1)]!,
    click: async () => {},
    clickBrowse: async () => {},
    clickAndType: async () => {},
    mouseWheel: async () => {},
    physicalWheel: async () => {},
    pressEscape: async () => {},
    captureFullpage: async () => Buffer.alloc(10),
    getUrl: async () => 'https://www.zhipin.com/web/chat/index',
    close: async () => {},
  } as unknown as BossSession)
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, true, r.message)
  const items = r.data.items as Array<{ name: string }>
  assert.equal(items.length, 1)
  assert.equal(items[0]!.name, INBOUND_NAME)
  // 快照序列：4 次选择读回/展开 + 选择后首帧(旧名单) + 2 帧稳定（连续一致判停）+ 回顶 3 帧（首帧 + 2 步）
  assert.equal(i, 11)
})

test('选择本来就正确（零点击）→ 不做列表稳定等待，但仍回顶取「最近的一窗」', async () => {
  const { factory, clicks, wheels } = scriptedInboundSession(() => inboundSnapshot({
    jobLabel: INBOUND_TARGET_JOB_LABEL,
    items: listItems,
  }))
  let snapshots = 0
  const counting = async () => {
    const session = await factory()
    const original = session.snapshot.bind(session)
    return { ...session, snapshot: (async (...a: unknown[]) => { snapshots++; return (original as (...b: unknown[]) => Promise<never>)(...a) }) } as BossSession
  }
  const r = await createBossInboundScanOperation(counting, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.deepEqual(clicks, [])
  // 快照 6 次：selectJob 读、selectInboundLabel 读、名单读、回顶首帧 + 2 步（已在顶部时滚轮无效仍要滚满 2 步确认）
  assert.equal(snapshots, 6)
  // 回顶滚轮：每步 +120、3 格，落点列表可视区中部
  assert.deepEqual(wheels, [
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
  ])
})

test('列表停在滚下状态：扫描先回顶再产出「最近的一窗」名单', async () => {
  const topList = [
    inboundConversationItem({ y: 400, name: '首窗甲', job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37' }),
    inboundConversationItem({ y: 530, name: '首窗乙', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/b.jpg' }),
  ]
  const scrolledList = [
    inboundConversationItem({ y: 400, name: '尾窗甲', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/t1.jpg' }),
    inboundConversationItem({ y: 530, name: '尾窗乙', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/t2.jpg' }),
  ]
  // wheels=0：上次读取留下的靠后窗口；wheels≥1：回顶后的首窗
  const { factory, clicks, wheels } = scriptedInboundSession((clickCount, wheelCount) => {
    const list = wheelCount === 0 ? scrolledList : topList
    if (clickCount === 0) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', items: list })
    if (clickCount === 1) return inboundSnapshot({ jobLabel: '全部职位', labelValue: '我发起', jobDropdown: true, items: list })
    if (clickCount === 2) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', items: list })
    if (clickCount === 3) return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '我发起', labelPanel: true, items: list })
    return inboundSnapshot({ jobLabel: INBOUND_TARGET_JOB_LABEL, labelValue: '牛人发起', items: list })
  })
  const r = await createBossInboundScanOperation(factory, noSleep).execute({ job_name: '嵌入式软件工程师' }, silentCtx())
  assert.equal(r.success, true, r.message)
  // 名单来自回顶后的首窗，不是选择完成时停留的靠后窗口
  const items = r.data.items as Array<{ name: string }>
  assert.deepEqual(items.map((item) => item.name), ['首窗甲', '首窗乙'])
  // 回顶：每步 +120、3 格，落点列表可视区中部；首窗签名两步一致判停
  assert.deepEqual(wheels, [
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
    { point: { x: 416 + 600 / 2, y: 392 + 760 / 2 }, deltaY: 120, notches: 3 },
  ])
  assert.equal(clicks.length, 4)
})
