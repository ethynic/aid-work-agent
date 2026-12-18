/**
 * ChatInboundExecutor 纯函数测试：inboundConversations 列表解析、boss-inbound-v1 引用签发与解析、
 * inspectInbound 牛人主动会话核验（initiated/replied 判定）。全程离线夹具，不连 Chrome。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import {
  closeResumeOverlay,
  inboundConversations,
  inboundReference,
  resolveInboundReference,
  scrollInboundListToTop,
  INBOUND_REFERENCE_PATTERN,
} from '../src/main/boss/ChatInboundExecutor.js'
import { inspectInbound } from '../src/main/boss/ChatReadExecutor.js'
import { membershipAccountKey } from '../src/main/boss/MembershipInspector.js'
import { avatarDigest } from '../src/main/boss/LoadedCandidateNavigation.js'
import {
  inboundSnapshot,
  inboundConversationItem,
  inboundMessages,
  myselfMessage,
  friendMessage,
  accountRegion,
  INBOUND_NAME,
  INBOUND_JOB,
  INBOUND_AVATAR_SRC,
} from './inboundFixture.js'
import type { ClickPoint } from '../src/main/boss/domSnapshot.js'

const avatar = avatarDigest(INBOUND_AVATAR_SRC)!

test('inboundConversations：解析姓名/职位(title)/时间/未读/头像摘要/账号摘要与点击坐标', () => {
  const snap = inboundSnapshot({
    items: [
      inboundConversationItem({ y: 400, name: '张三', job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37', unread: 2 }),
      inboundConversationItem({ y: 530, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/other.jpg', time: '昨天' }),
    ],
  })
  const items = inboundConversations(snap)
  assert.equal(items.length, 2)
  const first = items[0]!
  assert.equal(first.name, '张三')
  assert.equal(first.job, INBOUND_JOB)
  assert.equal(first.time, '10:37')
  assert.equal(first.unread, 2)
  assert.equal(first.boss_target.account, membershipAccountKey(snap))
  assert.equal(first.boss_target.avatar, avatar)
  assert.deepEqual(first.boss_target, { name: '张三', job: INBOUND_JOB, account: first.boss_target.account, avatar })
  // 落点在条目内、滚动偏移 0 时即 bounds 中心
  assert.equal(first.point.x, 436 + 560 / 2)
  assert.equal(first.point.y, 400 + 110 / 2)
  // 无未读徽章的条目 unread=0
  assert.equal(items[1]!.unread, 0)
  assert.equal(items[1]!.time, '昨天')
})

test('inboundConversations：列表为空返回空数组；同名不同头像保留两条（同名靠引用区分）', () => {
  const empty = inboundSnapshot({ items: [] })
  assert.deepEqual(inboundConversations(empty), [])
  const snap = inboundSnapshot({
    items: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC }),
      inboundConversationItem({ y: 530, name: INBOUND_NAME, job: INBOUND_JOB, avatar: 'https://img.example.com/geek/twin.jpg' }),
    ],
  })
  const items = inboundConversations(snap)
  assert.equal(items.length, 2)
  assert.notEqual(items[0]!.boss_target.avatar, items[1]!.boss_target.avatar)
})

test('inboundConversations：账号摘要不可读或头像缺失时 fail-loud', () => {
  const noAccount = inboundSnapshot({ account: false, items: [inboundConversationItem({ y: 400, name: '张三', job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC })] })
  assert.throws(() => inboundConversations(noAccount), /账号/)
  const noAvatar = inboundSnapshot({ items: [inboundConversationItem({ y: 400, name: '张三', job: INBOUND_JOB })] })
  assert.throws(() => inboundConversations(noAvatar), /头像/)
})

test('inboundReference：boss-inbound-v1 格式，摘要是四元组+签发时间的 sha256', () => {
  const target = { name: INBOUND_NAME, job: INBOUND_JOB, avatar, account: 'a'.repeat(64) }
  const issuedAt = 1766000000000
  const ref = inboundReference(target, issuedAt)
  assert.match(ref, INBOUND_REFERENCE_PATTERN)
  assert.match(ref, /^boss-inbound-v1:1766000000000:[a-f0-9]{64}$/)
  // 同一签发时间同一四元组 → 同一引用；时间或任一字段变化 → 不同引用
  assert.equal(inboundReference(target, issuedAt), ref)
  assert.notEqual(inboundReference(target, issuedAt + 1), ref)
  assert.notEqual(inboundReference({ ...target, avatar: avatarDigest('https://img.example.com/x.jpg')! }, issuedAt), ref)
})

function scannedListSnap() {
  return inboundSnapshot({
    items: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37', unread: 1 }),
      inboundConversationItem({ y: 530, name: INBOUND_NAME, job: INBOUND_JOB, avatar: 'https://img.example.com/geek/twin.jpg' }),
      inboundConversationItem({ y: 660, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg' }),
    ],
  })
}

test('resolveInboundReference：有效引用按姓名+摘要唯一命中同名不同头像条目', () => {
  const snap = scannedListSnap()
  const items = inboundConversations(snap)
  const ref = inboundReference(items[0]!.boss_target)
  const resolved = resolveInboundReference(snap, INBOUND_NAME, ref)
  assert.ok(resolved)
  assert.equal(resolved.boss_target.avatar, avatar)
  // 另一条同名不同头像的引用也能区分
  const ref2 = inboundReference(items[1]!.boss_target)
  assert.equal(resolveInboundReference(snap, INBOUND_NAME, ref2)?.boss_target.avatar, items[1]!.boss_target.avatar)
})

test('resolveInboundReference：格式错、过期、未来时间、同名两条命中同名摘要都不命中', () => {
  const snap = scannedListSnap()
  const items = inboundConversations(snap)
  const now = 1766000000000
  assert.equal(resolveInboundReference(snap, INBOUND_NAME, 'boss-card-v1:1766000000000:' + 'a'.repeat(64), now), null)
  assert.equal(resolveInboundReference(snap, INBOUND_NAME, 'boss-inbound-v1:1766000000:abc', now), null)
  // 过期（>30 分钟）
  const stale = inboundReference(items[0]!.boss_target, now - 31 * 60 * 1000)
  assert.equal(resolveInboundReference(snap, INBOUND_NAME, stale, now), null)
  // 签发时间在未来 → 不命中
  const future = inboundReference(items[0]!.boss_target, now + 1000)
  assert.equal(resolveInboundReference(snap, INBOUND_NAME, future, now), null)
  // 姓名不符 → 不命中
  assert.equal(resolveInboundReference(snap, '李四', inboundReference(items[0]!.boss_target), now), null)
  // 快照里目标条目已不在 → 不命中
  const gone = inboundSnapshot({ items: [inboundConversationItem({ y: 400, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg' })] })
  assert.equal(resolveInboundReference(gone, INBOUND_NAME, inboundReference(items[0]!.boss_target), now), null)
})

const openedSnap = (messages = inboundMessages()) => inboundSnapshot({
  items: [
    inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, selected: true }),
    inboundConversationItem({ y: 530, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg' }),
  ],
  header: { name: INBOUND_NAME, job: INBOUND_JOB, resumeBtn: true },
  messages,
})

function inboundTarget() {
  return { name: INBOUND_NAME, job: INBOUND_JOB, avatar, account: membershipAccountKey(openedSnap())! }
}

test('inspectInbound：牛人主动系统行 → initiated=true；无我方消息 → replied=false', () => {
  const result = inspectInbound(openedSnap(), inboundTarget())
  assert.deepEqual(result, { initiated: true, replied: false })
})

test('inspectInbound：没有系统行但首条非系统消息是对方发的 → initiated=true', () => {
  const result = inspectInbound(openedSnap(inboundMessages({ initiated: false })), inboundTarget())
  assert.equal(result.initiated, true)
  assert.equal(result.replied, false)
})

test('inspectInbound：非牛人主动（首条非系统消息是我方）→ initiated=false；我方消息同时使 replied=true', () => {
  const result = inspectInbound(openedSnap([myselfMessage('你好，我们正在招人', 320), friendMessage('好的', 370)]), inboundTarget())
  assert.equal(result.initiated, false)
  assert.equal(result.replied, true)
})

test('inspectInbound：存在我方消息 → replied=true；身份四元组不符抛 ChatReadError', () => {
  const result = inspectInbound(openedSnap(inboundMessages({ replied: true })), inboundTarget())
  assert.equal(result.replied, true)
  assert.equal(result.initiated, true)
  const bad = inboundTarget()
  assert.throws(() => inspectInbound(openedSnap(), { ...bad, avatar: avatarDigest('https://img.example.com/other.jpg')! }), /不符|无法唯一核验/)
  assert.throws(() => inspectInbound(openedSnap(), { ...bad, job: '其他职位' }), /不符|无法唯一核验/)
  // 会话未打开（无消息区）→ 抛错
  const closed = inboundSnapshot({ items: [inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC })] })
  assert.throws(() => inspectInbound(closed, bad), /无法唯一核验/)
})

// ---------- P1-1：浮层 close-btn 豁免账号区位置防护（真机 [2521,24,60,60] @ 2826x2536） ----------

test('close-btn 位于账号区防护区域内（y<110 且 x>视口80%）仍被点击且浮层关闭；其余节点不点账号区', async () => {
  // 真机视口 2826x2536：close-btn 中心 (2551,54) 落在位置防护区内；浮层盖住整个视口、位于账号区之上
  const viewport: [number, number] = [2826, 2536]
  const account = accountRegion('https://img.example.com/user/login.jpg', [2680, 10, 140, 80])
  const open = inboundSnapshot({
    viewport,
    overlay: { closeBtn: true, canvas: [0, 0, 900, 900], closeBtnBounds: [2521, 24, 60, 60] },
  })
  // 账号区节点补进浮层打开态（inboundSnapshot 默认已含默认位置账号区，这里直接替换坐标验证不误触）
  const closed = inboundSnapshot({ viewport })
  const clicks: ClickPoint[] = []
  let escapes = 0
  await closeResumeOverlay({
    snapshot: async () => (clicks.length ? closed : open),
    click: async (point) => { clicks.push(point) },
    pressEscape: async () => { escapes++ },
    sleep: async () => {},
  })
  // close-btn 被原样点击（未被位置防护拒绝），一次点击即关闭、无需 Esc
  assert.deepEqual(clicks, [{ x: 2521 + 30, y: 24 + 30 }])
  assert.equal(escapes, 0)
  // 点击落点不在账号区节点（top-profile-logout [2680,10,140,80]）内
  const insideAccount = clicks.some((p) => p.x >= 2680 && p.x <= 2820 && p.y >= 10 && p.y <= 90)
  assert.equal(insideAccount, false)
})

// ---------- P2-6：列表回顶 ----------

test('scrollInboundListToTop：连续 20 步首条目仍在变化 → UI_CHANGED，恰好在第 20 步停止', async () => {
  let wheels = 0
  await assert.rejects(
    scrollInboundListToTop({
      snapshot: async () => inboundSnapshot({ items: [
        // 每步滚轮后首条目姓名都在变（模拟列表持续刷新/异常页），签名永不相等
        inboundConversationItem({ y: 400, name: `漂移${wheels}`, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC }),
        inboundConversationItem({ y: 530, name: '固定', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/x.jpg' }),
      ] }),
      physicalWheel: async () => { wheels++ },
      sleep: async () => {},
    }),
    (error: unknown) => {
      assert.ok(error instanceof Error)
      assert.match(error.message, /回顶 20 步仍未到顶/)
      return true
    },
  )
  assert.equal(wheels, 20)
})
