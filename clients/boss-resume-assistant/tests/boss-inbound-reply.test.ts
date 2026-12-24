/**
 * boss_inbound_reply operation 测试（Phase 3，设计 §5.3）：全程离线 fixture，不连 Chrome。
 * 覆盖：参数校验（connect Chrome 前失败、工厂零调用）；身份四元组找不到/不止一条 → UI_CHANGED
 * 零点击；not_inbound / already_replied 不输入不发送；成功路径（消息 sent → 微信 requested →
 * 电话 requested，data 与 effect 自洽）；exchange 只选一个渠道；渠道 disabled；某渠道 unknown
 * 后停止、后续渠道 skipped；dry_run 输入后清空、不点发送不点交换；消息发送歧义 →
 * EXECUTION_UNKNOWN 且不重试（发送按钮只点一次）；恢复绑定不符零输入。
 *
 * 页面状态机与真实页面语义一致：点列表条目开会话；点发送后编辑区清空并新增同文我方消息；
 * 点「换微信/换电话」弹确认浮层；点浮层「确定」后新增本渠道系统回执。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { createBossInboundReplyOperation } from '../src/main/operations/bossInboundReply.js'
import type { OpContext, BossOperation } from '../src/main/operations/types.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import type { ClickPoint, DomSnapshot } from '../src/main/boss/domSnapshot.js'
import type { FixtureNode } from './chatReadFixture.js'
import { buildChatSnapshot } from './chatReadFixture.js'
import {
  accountRegion,
  chatHeader,
  conversationArea,
  inboundConversationItem,
  jobDropdown,
  labelDropdown,
  systemMessage,
  myselfMessage,
  INBOUND_NAME,
  INBOUND_JOB,
  INBOUND_AVATAR_SRC,
  INBOUND_TARGET_JOB_LABEL,
} from './inboundFixture.js'
import { z } from 'zod'
import { TOOL_DEFS } from '../src/mcp/toolDefs.js'
import { avatarDigest } from '../src/main/boss/LoadedCandidateNavigation.js'
import { membershipAccountKey } from '../src/main/boss/MembershipInspector.js'
import { inboundConversations } from '../src/main/boss/ChatInboundExecutor.js'
import { chatContactRef } from '../src/main/boss/BusinessOperationState.js'

function silentCtx(): OpContext {
  return { signal: new AbortController().signal, progress: () => {} }
}

const MSG = '您好，看了您的经历很匹配，方便交换联系方式聊聊吗'
const CHAT_URL = 'https://www.zhipin.com/web/chat/index'
const AVATAR = avatarDigest(INBOUND_AVATAR_SRC)
const STALE_AVATAR_SRC = 'https://img.example.com/geek/stale.jpg'

const text = (value: string, x: number, y: number, w = 100, h = 20): FixtureNode =>
  ({ tag: '#text', text: value, bounds: [x, y, w, h] })
const node = (cls: string, y: number, children: FixtureNode[] = [], x = 700): FixtureNode =>
  ({ tag: 'DIV', cls, bounds: [x, y, 90, 20], children })
const label = (cls: string, value: string, y: number, x = 700) =>
  node(cls, y, [text(value, x, y, 80, 20)], x)

/** 对方消息（含头像图：inspectGreeting 核验对方消息头像必须与原候选人一致） */
const friendNode = (value: string, y: number, avatarSrc: string): FixtureNode => ({
  tag: 'DIV', cls: 'message-item', bounds: [660, y, 560, 40], children: [
    { tag: 'DIV', cls: 'item-friend clearfix', bounds: [660, y, 560, 40], children: [
      { tag: 'DIV', cls: 'text', bounds: [680, y, 320, 40], children: [
        { tag: 'SPAN', cls: 'text-content', bounds: [690, y + 6, 300, 28], children: [text(value, 690, y + 8, 300, 24)] },
      ] },
      { tag: 'DIV', cls: 'figure', bounds: [636, y, 36, 36], children: [
        { tag: 'IMG', cls: 'avatar', attrs: { src: avatarSrc }, bounds: [636, y, 36, 36] },
      ] },
    ] },
  ],
})

/** 交换按钮（换电话 y=640 / 换微信 y=680，中心 y+10）；tip 为真时带确认浮层（确定中心 (895, y-70)） */
function exchangeButton(opts: { text: string; y: number; tip?: boolean; disabled?: boolean }): FixtureNode {
  const item = node('operate-icon-item', opts.y, [label(opts.disabled ? 'operate-btn disabled' : 'operate-btn', opts.text, opts.y)])
  if (opts.tip && !opts.disabled) {
    const top = opts.y - 100
    const phone = opts.text === '换电话'
    // 真机（2026-12-22）：电话浮层文案是「确定与对方交换手机吗？」，嵌在 span.text > span.phone-tip
    const question = `确定与对方交换${phone ? '手机' : '微信'}吗？`
    const tooltip = node('exchange-tooltip', top, [
      phone ? node('text', top, [label('phone-tip', question, top, 850)], 850) : label('text', question, top, 850),
      node('btn-box', top + 30, [
        label('boss-btn-primary boss-btn', '确定', top + 30, 850),
        label('boss-btn-outline boss-btn', '取消', top + 30, 960),
      ], 850),
    ], 850)
    tooltip.bounds = [840, top - 5, 220, 60]
    item.children!.push(tooltip)
  }
  return item
}

interface ReplyState {
  opened: boolean
  typed: boolean
  sent: boolean
  wechatClicked: boolean
  wechatConfirmed: boolean
  phoneClicked: boolean
  phoneConfirmed: boolean
  /** 会话方向异常（无牛人主动系统行、首条为我方消息） */
  notInbound: boolean
  /** 我方已回复（牛人主动系统行 + 我方消息） */
  alreadyReplied: boolean
  /** 点换微信后对方消息头像不符（该渠道结果未知） */
  staleAfterWechatClick: boolean
  /** 换微信按钮禁用（该渠道 disabled） */
  wechatDisabled: boolean
  /** 覆盖回执文案（缺省用「已发送换微信/电话申请」；真机 2026-12-24 文案走关键词识别） */
  receipts?: { wechat: string; phone: string }
}

const freshState = (): ReplyState => ({
  opened: false, typed: false, sent: false, wechatClicked: false, wechatConfirmed: false,
  phoneClicked: false, phoneConfirmed: false, notInbound: false, alreadyReplied: false,
  staleAfterWechatClick: false, wechatDisabled: false,
})

const listNode = (selected: boolean, height = 760): FixtureNode => ({
  tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, height], children: [
    inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC, time: '10:37', unread: 1, selected }),
    inboundConversationItem({ y: 900, name: '李四', job: INBOUND_JOB, avatar: 'https://img.example.com/geek/li.jpg' }),
  ],
})

/** 会话页：列表（选中目标）+ 头部 + 消息区（含交换回执）+ 编辑区 + 发送按钮 + 交换按钮组。
 *
 * 几何约定（exchangePoint 的遮挡核验要求点击落点不与任何「非祖先」节点重叠，且夹具不设
 * paintOrders）：列表与消息区外框压到 y<620，交换按钮组移到 y≥700 的独立区域——
 * 换微信中心 (745,750)/确认 (895,680)，换电话中心 (745,810)/确认 (895,740)。
 */
const conversationPage = (st: ReplyState): DomSnapshot => {
  const messages: FixtureNode[] = st.notInbound
    ? [myselfMessage('你好，我们正在招人', 320), friendNode('好的', 370, INBOUND_AVATAR_SRC)]
    : [
        systemMessage(`牛人${INBOUND_NAME}向您发起了沟通`, 320),
        systemMessage(`12月18日 沟通的职位-${INBOUND_JOB}`, 370),
        friendNode('您好，我对这个职位很感兴趣，方便聊聊吗', 420,
          st.wechatClicked && st.staleAfterWechatClick ? STALE_AVATAR_SRC : INBOUND_AVATAR_SRC),
        ...(st.alreadyReplied ? [myselfMessage('好的，我们聊聊', 470)] : []),
        ...(st.sent ? [myselfMessage(MSG, 520)] : []),
        ...(st.wechatConfirmed ? [systemMessage(st.receipts?.wechat ?? '已发送换微信申请', 560)] : []),
        ...(st.phoneConfirmed ? [systemMessage(st.receipts?.phone ?? '已发送换电话申请', 610)] : []),
      ]
  const area = conversationArea(messages)
  area.bounds = [640, 180, 600, 440]
  const wrapper = area.children![0]!
  wrapper.bounds = [640, 180, 600, 440]
  return buildChatSnapshot([
    accountRegion(),
    jobDropdown(INBOUND_TARGET_JOB_LABEL),
    labelDropdown('牛人发起'),
    listNode(true, 200),
    chatHeader({ name: INBOUND_NAME, job: INBOUND_JOB }),
    area,
    // 编辑区（右下象限唯一 contenteditable）；发送后清空
    { tag: 'DIV', attrs: { contenteditable: 'true' }, bounds: [548, 1120, 650, 80],
      children: st.typed && !st.sent ? [text(MSG, 600, 1140, 500, 20)] : [] },
    text('发送', 1086, 1215, 120, 36),
    node('operate-exchange-left', 700, [
      exchangeButton({ text: '换微信', y: 740, tip: st.wechatClicked && !st.wechatConfirmed, disabled: st.wechatDisabled }),
      exchangeButton({ text: '换电话', y: 800, tip: st.phoneClicked && !st.phoneConfirmed }),
    ]),
  ])
}

/** 组装脚本化 BossSession：页面由 st 推导，click 按落点推进状态（与真实页面语义一致） */
function replySession(st: ReplyState, opts: { page?: (s: ReplyState) => DomSnapshot; listPage?: Page; onSendClick?: () => void } = {}) {
  const page = opts.page ?? conversationPage
  const listPage = opts.listPage ?? ((s: ReplyState) => buildChatSnapshot([
    accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'), listNode(false),
  ]))
  const clicks: ClickPoint[] = []
  const factory = async () => ({
    snapshot: async () => (st.opened ? page(st) : listPage(st)),
    click: async (p: ClickPoint) => {
      clicks.push(p)
      if (!st.opened) { st.opened = true; return } // 列表条目 → 打开会话
      if (p.y > 1200) { opts.onSendClick?.(); st.sent = true; return } // 发送按钮
      if (Math.round(p.y) === 750) st.wechatClicked = true // 换微信
      else if (Math.round(p.y) === 810) st.phoneClicked = true // 换电话
      else if (Math.round(p.y) === 680) st.wechatConfirmed = true // 微信确认
      else if (Math.round(p.y) === 740) st.phoneConfirmed = true // 电话确认
    },
    clickAndType: async () => { st.typed = true },
    clearInput: async () => { st.typed = false },
    physicalWheel: async () => {},
    pressEscape: async () => {},
    getUrl: async () => CHAT_URL,
    close: async () => {},
  } as unknown as BossSession)
  return { factory, clicks }
}

type Page = (st: ReplyState) => DomSnapshot

const noSleep = { sleep: async () => {} }

/** 由会话页列表导出身份四元组（与 CLI 入参同源，账号摘要取自账号区） */
function followupOf(page: Page, st: ReplyState, resumeId = 42) {
  const snap = page({ ...st, opened: false })
  const item = inboundConversations(snap)[0]!
  return { ...item.boss_target, resume_id: resumeId }
}

function createOp(factory: () => Promise<BossSession>): BossOperation<Record<string, unknown>> {
  return createBossInboundReplyOperation(factory, noSleep) as BossOperation<Record<string, unknown>>
}

const clickYs = (clicks: ClickPoint[]) => clicks.map((p) => Math.round(p.y))

// 服务端下发参数（{ followup, message, exchange }）必须能通过 MCP toolDef 的 zodShape——
// Runtime 把 invocation 参数原样交给 MCP tools/call，SDK 按该 shape 校验，不匹配即 REJECT
const REPLY_DEF = TOOL_DEFS.find((t) => t.name === 'boss_inbound_reply')!
const REPLY_SHAPE = z.object(REPLY_DEF.zodShape)

test('MCP 协议：服务端下发形状（followup/message/exchange）经 zodShape 解析原样保留', () => {
  const dispatchArgs = {
    followup: { resume_id: 42, name: INBOUND_NAME, job: INBOUND_JOB,
      account: 'a'.repeat(64), avatar: 'b'.repeat(64) },
    message: MSG,
    exchange: 'both',
  }
  const parsed = REPLY_SHAPE.parse(dispatchArgs)
  assert.deepEqual(parsed, dispatchArgs, '解析结果必须与下发参数深度相等')
})

test('MCP 协议：exchange 缺省时按 zod 可选处理，不拒收', () => {
  const withoutExchange = {
    followup: { resume_id: 7, name: INBOUND_NAME, job: INBOUND_JOB,
      account: 'a'.repeat(64), avatar: 'b'.repeat(64) },
    message: MSG,
  }
  const parsed = REPLY_SHAPE.parse(withoutExchange)
  assert.deepEqual(parsed, withoutExchange)
  assert.equal((REPLY_SHAPE.safeParse({ resume_id: 1, message: '正文' })).success, false, '旧形状必须被拒')
})

test('参数校验：followup/正文/占位符/渠道非法 → INVALID_ARGUMENT，不连 Chrome（零点击）', async () => {
  const st = freshState()
  const { factory, clicks } = replySession(st)
  const op = createOp(factory)
  const target = { ...followupOf(conversationPage, st) }
  const base = { followup: target, message: MSG }
  const cases: Array<[Record<string, unknown>, RegExp]> = [
    [{ message: MSG }, /followup（简历身份绑定）必传/],
    [{ followup: { ...target, resume_id: 0 }, message: MSG }, /followup（简历身份绑定）必传/],
    [{ followup: { ...target, account: '短' }, message: MSG }, /followup（简历身份绑定）必传/],
    [{ ...base, message: '  ' }, /message（话术正文）不能为空/],
    [{ ...base, message: 'x'.repeat(2001) }, /最多 2000 字/],
    [{ ...base, message: '你好{{name}}' }, /不能包含 \{\{ 占位符/],
    [{ ...base, exchange: 'email' }, /exchange 只支持 both \| wechat \| phone/],
  ]
  for (const [args, pattern] of cases) {
    const r = await op.execute(args, silentCtx())
    assert.equal(r.success, false, JSON.stringify(args))
    assert.equal(r.code, 'INVALID_ARGUMENT')
    assert.match(r.message, pattern)
  }
  assert.deepEqual(clicks, [], '参数校验失败绝不连接页面')
})

test('身份四元组找不到（回顶后仍无）或不止一条 → UI_CHANGED，零点击零输入', async () => {
  // 找不到：名单里的条目头像摘要与目标四元组不符
  const missing: Page = (s) => buildChatSnapshot([
    accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'),
    { tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, 760], children: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: 'https://img.example.com/geek/other.jpg' }),
    ] },
  ])
  const st = freshState()
  const account = membershipAccountKey(missing(st))!
  const s1 = replySession(st, { listPage: missing })
  const r1 = await createOp(s1.factory).execute({
    followup: { resume_id: 42, name: INBOUND_NAME, job: INBOUND_JOB, account, avatar: avatarDigest('https://img.example.com/geek/none.jpg') },
    message: MSG,
  }, silentCtx())
  assert.equal(r1.success, false)
  assert.equal(r1.code, 'UI_CHANGED')
  assert.equal(r1.effect, 'none')
  assert.match(r1.message, /不在当前「牛人发起」名单/)
  assert.deepEqual(s1.clicks, [], '找不到绝不点击')

  // 不止一条：两个全等四元组条目 → 无法唯一定位，不输入不发送
  const duplicated: Page = (s) => buildChatSnapshot([
    accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'),
    { tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, 760], children: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC }),
      inboundConversationItem({ y: 640, name: INBOUND_NAME, job: INBOUND_JOB, avatar: INBOUND_AVATAR_SRC }),
    ] },
  ])
  const st2 = freshState()
  const s2 = replySession(st2, { listPage: duplicated })
  const r2 = await createOp(s2.factory).execute({ followup: followupOf(duplicated, st2), message: MSG }, silentCtx())
  assert.equal(r2.success, false)
  assert.equal(r2.code, 'UI_CHANGED')
  assert.match(r2.message, /无法唯一定位/)
  assert.deepEqual(s2.clicks, [])
})

test('not_inbound / already_replied：不输入不发送，message=not_sent 渠道全 skipped，effect none', async () => {
  const st = freshState()
  st.notInbound = true
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'none')
  assert.equal(r.data.reason, 'not_inbound')
  assert.equal(r.data.message, 'not_sent')
  assert.equal(r.data.wechat, 'skipped')
  assert.equal(r.data.phone, 'skipped')
  assert.equal(r.data.replied, false)
  // 只点了列表条目：零输入、零发送、零交换
  assert.deepEqual(clickYs(s.clicks), [455])

  const st2 = freshState()
  st2.alreadyReplied = true
  const s2 = replySession(st2)
  const r2 = await createOp(s2.factory).execute({ followup: followupOf(conversationPage, st2), message: MSG }, silentCtx())
  assert.equal(r2.success, true)
  assert.equal(r2.effect, 'none')
  assert.equal(r2.data.reason, 'already_replied')
  assert.equal(r2.data.message, 'not_sent')
  assert.deepEqual(clickYs(s2.clicks), [455])
})

test('成功路径：消息 sent → 微信 requested → 电话 requested，effect applied 且事实自洽', async () => {
  const st = freshState()
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'applied')
  assert.equal(r.data.replied, true)
  assert.equal(r.data.message, 'sent')
  assert.equal(r.data.wechat, 'requested')
  assert.equal(r.data.phone, 'requested')
  assert.equal(r.data.issue, undefined)
  // 点击序列：条目 → 发送 → 换微信 → 微信确认 → 换电话 → 电话确认（真实鼠标，各一次）
  assert.deepEqual(clickYs(s.clicks), [455, 1233, 750, 680, 810, 740])
  assert.match(r.message, /已向「测试牛人」发送主动应答话术/)
  const facts = r.data.operation_recovery as Record<string, unknown>
  assert.equal(facts.operation_class, 'external_effect')
  assert.equal((facts.business_effect as Record<string, unknown>).status, 'confirmed')
  const confirmed = r.data.confirmed_items as Array<Record<string, unknown>>
  assert.deepEqual(confirmed, [{ contact: INBOUND_NAME, sent: true }, { exchange: 'wechat' }, { exchange: 'phone' }])
})

test('真机回执文案（2026-12-24）：reply 全链路按关键词识别两渠道 requested，数据不带消息文字', async () => {
  const st = freshState()
  st.receipts = { wechat: '请求交换微信已发送', phone: '请求交换联系方式已发送' }
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'applied')
  assert.equal(r.data.message, 'sent')
  assert.equal(r.data.wechat, 'requested')
  assert.equal(r.data.phone, 'requested')
  assert.deepEqual(clickYs(s.clicks), [455, 1233, 750, 680, 810, 740])
  assert.equal(JSON.stringify(r.data).includes('请求交换'), false)
})

test('exchange 只选一个渠道：wechat 时电话记 skipped，effect 仍 applied', async () => {
  const st = freshState()
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG, exchange: 'wechat' }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'applied')
  assert.equal(r.data.message, 'sent')
  assert.equal(r.data.wechat, 'requested')
  assert.equal(r.data.phone, 'skipped')
  assert.deepEqual(clickYs(s.clicks), [455, 1233, 750, 680])
})

test('渠道 disabled：按钮禁用时该渠道记 disabled，消息仍发出（effect applied）', async () => {
  const st = freshState()
  st.wechatDisabled = true
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG, exchange: 'wechat' }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'applied')
  assert.equal(r.data.message, 'sent')
  assert.equal(r.data.wechat, 'disabled')
  assert.equal(r.data.phone, 'skipped')
  assert.deepEqual(clickYs(s.clicks), [455, 1233], '禁用渠道不点击')
})

test('渠道结果未知即停止：微信 unknown 后电话 skipped，绝不盲发后续申请', async () => {
  const st = freshState()
  st.staleAfterWechatClick = true // 点换微信后对方消息头像不符 → 该渠道点击结果无法核实
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.effect, 'unknown')
  assert.equal(r.data.message, 'sent', '消息本身已确认发出')
  assert.equal(r.data.wechat, 'unknown')
  assert.equal(r.data.phone, 'skipped', '没轮到的渠道记 skipped')
  assert.equal(r.data.issue, 'unknown')
  // 点击序列止步于换微信：电话申请从未点击
  assert.deepEqual(clickYs(s.clicks), [455, 1233, 750])
})

test('dry_run：输入后清空编辑区，不点发送不点交换，effect none', async () => {
  const st = freshState()
  const s = replySession(st)
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG, dry_run: true }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'none')
  assert.equal(r.data.message, 'dry_run')
  assert.equal(r.data.wechat, 'skipped')
  assert.equal(r.data.phone, 'skipped')
  assert.equal(st.typed, false, '清空后编辑区为空')
  assert.equal(st.sent, false, '未点发送')
  assert.equal(st.wechatClicked, false, '未点换微信')
  assert.equal(st.phoneClicked, false, '未点换电话')
  assert.deepEqual(clickYs(s.clicks), [455], '只有列表条目一次点击')
})

test('消息发送歧义 → EXECUTION_UNKNOWN，发送按钮不重复点击', async () => {
  const st = freshState()
  let sendClicks = 0
  // 发送点击后页面保持原样（编辑区未清空、无新增同文消息）→ 发送结果无法核实
  const broken: Page = (s) => conversationPage({ ...s, sent: false })
  const s = replySession(st, { page: broken, onSendClick: () => { sendClicks++ } })
  const r = await createOp(s.factory).execute({ followup: followupOf(conversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'EXECUTION_UNKNOWN')
  assert.equal(r.effect, 'unknown')
  assert.equal(sendClicks, 1, '发送按钮只点击一次，绝不重试')
  assert.deepEqual(clickYs(s.clicks), [455, 1233])
})

test('恢复绑定不符：expectedContactRef 属于其他会话 → UI_CHANGED，发送前零输入', async () => {
  const st = freshState()
  const s = replySession(st)
  // 另一会话（李四）的 contact 绑定
  const other = buildChatSnapshot([
    accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'),
    listNode(true),
    chatHeader({ name: '李四', job: INBOUND_JOB }),
    conversationArea([systemMessage('牛人李四向您发起了沟通', 320), friendNode('您好', 420, INBOUND_AVATAR_SRC)]),
  ])
  const r = await createOp(s.factory).execute(
    { followup: followupOf(conversationPage, st), message: MSG },
    { ...silentCtx(), expectedContactRef: chatContactRef(other) },
  )
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(r.effect, 'none')
  assert.deepEqual(clickYs(s.clicks), [455], '只有条目点击，发送前身份核验拒绝')
  assert.equal(st.typed, false, '未输入任何文字')
})

// ---------- 同名不同头像（评审修复问题 4：reply 全链路身份核验按四元组收窄） ----------

const TWIN_SRC_A = 'https://img.example.com/geek/twin-a.jpg'
const TWIN_SRC_B = 'https://img.example.com/geek/twin-b.jpg'

/** 同名两条（目标 A y=400 / 另一同名 B y=640，头像摘要不同） */
const twinList = (selected: boolean, height = 760): FixtureNode => ({
  tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, height], children: [
    inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_A, time: '10:37', unread: 1, selected }),
    inboundConversationItem({ y: 640, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_B }),
  ],
})

/** 打开会话页（几何与 conversationPage 一致），列表换成同名两条、目标 A 选中。
 *  B 放 y=900（与李四同位）：既在列表尾部又不遮交换确认按钮的落点（exchangePoint 遮挡核验）。 */
const twinConversationPage = (st: ReplyState): DomSnapshot => {
  const messages: FixtureNode[] = [
    systemMessage(`牛人${INBOUND_NAME}向您发起了沟通`, 320),
    systemMessage(`12月18日 沟通的职位-${INBOUND_JOB}`, 370),
    friendNode('您好，我对这个职位很感兴趣，方便聊聊吗', 420, TWIN_SRC_A),
    ...(st.sent ? [myselfMessage(MSG, 520)] : []),
    ...(st.wechatConfirmed ? [systemMessage('已发送换微信申请', 560)] : []),
    ...(st.phoneConfirmed ? [systemMessage('已发送换电话申请', 610)] : []),
  ]
  const area = conversationArea(messages)
  area.bounds = [640, 180, 600, 440]
  const wrapper = area.children![0]!
  wrapper.bounds = [640, 180, 600, 440]
  return buildChatSnapshot([
    accountRegion(),
    jobDropdown(INBOUND_TARGET_JOB_LABEL),
    labelDropdown('牛人发起'),
    { tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, 200], children: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_A, time: '10:37', unread: 1, selected: true }),
      inboundConversationItem({ y: 900, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_B }),
    ] },
    chatHeader({ name: INBOUND_NAME, job: INBOUND_JOB }),
    area,
    { tag: 'DIV', attrs: { contenteditable: 'true' }, bounds: [548, 1120, 650, 80],
      children: st.typed && !st.sent ? [text(MSG, 600, 1140, 500, 20)] : [] },
    text('发送', 1086, 1215, 120, 36),
    node('operate-exchange-left', 700, [
      exchangeButton({ text: '换微信', y: 740, tip: st.wechatClicked && !st.wechatConfirmed }),
      exchangeButton({ text: '换电话', y: 800, tip: st.phoneClicked && !st.phoneConfirmed }),
    ]),
  ])
}

test('同名不同头像：reply 唯一定位目标并发送，发送后的交换核验按四元组通过', async () => {
  const st = freshState()
  const s = replySession(st, {
    page: twinConversationPage,
    listPage: (s) => buildChatSnapshot([
      accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'), twinList(false),
    ]),
  })
  const r = await createOp(s.factory).execute(
    { followup: followupOf(twinConversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, true, r.message)
  assert.equal(r.effect, 'applied')
  assert.equal(r.data.message, 'sent')
  assert.equal(r.data.wechat, 'requested')
  assert.equal(r.data.phone, 'requested')
  // 点击序列与单目标场景一致：条目 → 发送 → 换微信 → 微信确认 → 换电话 → 电话确认
  assert.deepEqual(clickYs(s.clicks), [455, 1233, 750, 680, 810, 740])
})

test('同名不同头像且点开后选中的是另一同名条目 → UI_CHANGED，未输入未发送', async () => {
  const st = freshState()
  // 打开的是另一同名条目 B（选中 B、头部姓名/职位同名同职位，仅头像可区分）
  const wrongOpen: Page = (s) => buildChatSnapshot([
    accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'),
    { tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, 760], children: [
      inboundConversationItem({ y: 400, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_A }),
      inboundConversationItem({ y: 900, name: INBOUND_NAME, job: INBOUND_JOB, avatar: TWIN_SRC_B, selected: true }),
    ] },
    chatHeader({ name: INBOUND_NAME, job: INBOUND_JOB }),
    conversationArea([
      systemMessage(`牛人${INBOUND_NAME}向您发起了沟通`, 320),
      systemMessage(`12月18日 沟通的职位-${INBOUND_JOB}`, 370),
      friendNode('您好，我对这个职位很感兴趣，方便聊聊吗', 420, TWIN_SRC_B),
    ]),
  ])
  const s = replySession(st, {
    page: wrongOpen,
    listPage: (s) => buildChatSnapshot([
      accountRegion(), jobDropdown(INBOUND_TARGET_JOB_LABEL), labelDropdown('牛人发起'), twinList(false),
    ]),
  })
  const r = await createOp(s.factory).execute(
    { followup: followupOf(twinConversationPage, st), message: MSG }, silentCtx())
  assert.equal(r.success, false)
  assert.equal(r.code, 'UI_CHANGED')
  assert.equal(r.effect, 'none')
  assert.deepEqual(clickYs(s.clicks), [455], '只有条目一次点击')
  assert.equal(st.typed, false, '未输入任何文字')
  assert.equal(st.sent, false, '未点发送')
})
