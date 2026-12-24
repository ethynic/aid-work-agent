/**
 * 沟通会话消息读取执行器（设计 §10.9 真机实验结论，2026-08-27，CLI read-chat / MCP boss_read_chat）。
 *
 * 已有 send-to/send-current 发消息能力，本执行器读「对方回了什么」：
 * 当前会话消息流（谁发的+正文+时间+已读）+ 左列表全部未读会话清单 + 左导航「沟通」总徽章。
 * **纯只读**：Deps 只有 snapshot，绝不引入 click/type/pressEscape——切换会话属写操作，
 * 走既有点击链路（本工具 contact 不匹配时报错请人工切换，不自动切）。
 *
 * DOM 模型（§10.9 真机验证，窗口 1249x1277）：
 * - 消息全部在主文档 doc[0]（非 iframe），一次 captureSnapshot 读全，无需输入/滚动。
 * - `.chat-conversation > .conversation-main > .conversation-message > .chat-message-list > .message-item`
 *   （消息组：时间行 + 气泡行）；气泡行 `.item-myself`（我方）/`.item-friend`（对方）/
 *   `.item-system`（职位卡片）；正文 `SPAN.text-content > #text` 整串连续；时间戳是
 *   `.message-item` 直接子行（全宽高≤24 文本，格式 " 10:56" 带前导空格）；
 *   「已读」是 `.item-myself` 行内 `I.status.status-read` 结构子节点。
 * - class 为实测稳定语义名（非混淆 hash）——class 定位仅限本执行器（其它页面铁律不变）。
 * - 多副本坑：同一消息文本同时存在于左列表预览与聊天气泡，必须限定 doc[0] +
 *   `.conversation-message` 子树；LIST_MAX_X=850 几何分界在聊天面板失效（面板起点 x=548）。
 * - 未读徽章：左列表 `SPAN.badge-count > #text` 纯数字，**含视口外全量可读**（列表未虚拟化）；
 *   徽章必须位于 user-list 下真实 geek-item 内，姓名读取 geek-name 字段；
 *   x≈497=时间、第二行 x≈264=最后一条预览（可能拆成 "[送达]" + 正文两个同排文本节点）。
 * - 左导航「沟通」总徽章（如 214）：x<188 区域 trim 后**全等**匹配 /^\d+$/ 的可见文本——
 *   禁用 includes（会命中几十个 SVG path 的 d 属性数据，同样进了 strings 表）。
 */
import {
  type DomDocument,
  type DomSnapshot,
  indexedValues,
  parentMapOf,
} from './domSnapshot.js'
import { attrsOf, membershipAccountKey } from './MembershipInspector.js'
import { avatarDigest, type GreetingTarget } from './LoadedCandidateNavigation.js'
import { boundsCenter } from './domSnapshot.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'

export interface ChatMessage {
  /** 发送方：me=我方（item-myself）/ them=对方（item-friend）/ system=系统卡片（item-system） */
  sender: 'me' | 'them' | 'system'
  text: string
  /** 消息时间（所属组的时间行，组无时间行则向后继承上一时间行；如 "08-25 18:13" / "10:56" / "昨天 09:11"；会话无任何时间行时缺省） */
  ts?: string
  /** 仅我方消息：行内 I.status 带「已读」（class 含 status-read）时为 true */
  read?: boolean
}

export interface UnreadItem {
  name: string
  count: number
  time?: string
  lastPreview?: string
}

export interface ChatReadResult {
  /** 当前打开会话的联系人姓名（头部 .base-info-single-container 左上角文本；结构漂移读不到时为 ''） */
  contact: string
  messages: ChatMessage[]
  unread: UnreadItem[]
  /** 左导航「沟通」总徽章（无未读时页面不显示该徽章 → undefined） */
  totalUnreadBadge?: number
}

export class ChatReadError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ChatReadError'
  }
}

export interface ChatReadDeps {
  /** 采集 fresh DOMSnapshot（每会话切换后 nodeIndex 全变，禁止缓存） */
  snapshot(): Promise<DomSnapshot>
}

/** 文本节点向上爬找特征祖先的最大层数（§10.9：#text→SPAN.text-content→DIV.text→item-* 约 3-6 层，留余量） */
const MAX_CLIMB = 8
/** 时间行归属 message-item 组的爬层上限（真机 system 卡片 #text→H3→4 层 DIV→item-system→item-resume→message-item 共 8 层，留余量） */
const MAX_GROUP_CLIMB = 16
/** 时间行几何判定：行高上限（真机 message-time 高 20） */
const TIME_ROW_MAX_HEIGHT = 24
/** 时间行几何判定：行宽 ≥ 消息区宽的比例（真机 620/680≈0.91） */
const TIME_ROW_MIN_WIDTH_RATIO = 0.8
/** 未读项时间列的 x 下限（真机时间在 x≈497 右列；姓名 x≈264 / 职位 x≈313） */
const ITEM_TIME_MIN_X = 450
/** 未读项预览列的 x 区间（真机 x≈264；[送达] 前缀可能拆成独立文本节点同排拼接） */
const ITEM_PREVIEW_X_RANGE: readonly [number, number] = [240, 320]
/** 左导航区右边界（总徽章 x<188；真机总徽章文本 x≈131） */
const NAV_MAX_X = 188
/** 首行内视为同一行的 y 容差（真机姓名 y=445 / 职位+时间 y=447 同排） */
const ROW_Y_TOLERANCE = 6

/**
 * 时间行文本判定：真机消息组的时间分隔行为「MM-DD HH:MM」（如 "08-25 18:13"）；
 * 兼容「HH:MM」（当日消息组）、「今天/昨天[ HH:MM]」「M月D日[ HH:MM]」（跨日/跨年会话）。
 * 空串与非时间文本一律不匹配（防把普通短文本误挂为时间）。
 */
export function isTimeRowText(text: string): boolean {
  const t = text.trim()
  if (!t) return false
  return /^(?:\d{2}-\d{2}|\d{1,2}月\d{1,2}日|今天|昨天)?(?: ?\d{1,2}:\d{2})?$/.test(t)
}

/**
 * 交换申请系统提示的关键词识别（2026-12-24 真机：电话成功提示「请求交换联系方式已发送」、
 * 微信「请求交换微信已发送」都在 item-system 行，旧逐字白名单认不出电话文案，被误报为
 * 「结果未知」打断流程）。页面文案以后还可能变，识别以结构（system 行）为准、关键词为辅，
 * 导出供测试与 followup 点击后判定共用。
 */
/** 渠道词：提到「手机/电话/联系方式」算电话，「微信」算微信（一句话可同时属于两个渠道） */
const CHANNEL_WORDS: Record<'phone' | 'wechat', readonly string[]> = {
  phone: ['手机', '电话', '联系方式'],
  wechat: ['微信'],
}
/** 已发出词：成功回执的说法（「已向对方发起/发送」是 2026-12-15 白名单既有句式，缺「已发起」连写） */
const SENT_WORDS = ['已发送', '已提交', '已申请', '已发起', '已交换', '成功',
  '已向对方发起', '已向对方发送'] as const
/** 未发出词：失败/限流的说法；「未成功」等否定说法含「成功」子串，必须先于已发出词判定 */
const NOT_SENT_WORDS = ['失败', '频繁', '稍后再试', '稍后重试', '上限', '限制', '无法', '不支持', '未成功'] as const

/** 这条系统提示提到哪些渠道的交换/联系方式申请（含「交换」或「申请」且提到渠道词） */
export function exchangeChannelsOf(text: string): Array<'phone' | 'wechat'> {
  if (!text.includes('交换') && !text.includes('申请')) return []
  return (['phone', 'wechat'] as const).filter(channel =>
    CHANNEL_WORDS[channel].some(word => text.includes(word)))
}

/** 关键词分类：refused=含未发出词（优先判定——「未成功」含「成功」子串，含否定说法不能落到已发出词）；
 *  sent=含已发出词且不含未发出词；null=两类词都不匹配 */
export function exchangeNoticeKind(text: string): 'sent' | 'refused' | null {
  if (NOT_SENT_WORDS.some(word => text.includes(word))) return 'refused'
  return SENT_WORDS.some(word => text.includes(word)) ? 'sent' : null
}

/** 该渠道的已发出交换回执（count 判定：会话里已有该渠道回执就不再点） */
export function isChannelSentReceipt(text: string, channel: 'phone' | 'wechat'): boolean {
  return exchangeChannelsOf(text).includes(channel) && exchangeNoticeKind(text) === 'sent'
}

export interface TextNode {
  nodeIndex: number
  text: string
  bounds: [number, number, number, number]
}

/**
 * doc[0] 的一次性索引上下文（class/布局/父链/可见文本预计算，避免逐节点 O(n) 重扫）。
 * classOf 每次 O(n) 扫 attributes 列，消息解析要逐文本节点爬祖先——预计算成 Map。
 * export：牛人主动链路（ChatInboundExecutor / ChatFilterSelectors）复用同一套解析原语，不复制逻辑。
 */
export interface DocCtx {
  snapshot: DomSnapshot
  document: DomDocument
  parents: Map<number, number> | null
  /** nodeIndex → class 属性值（无 class 的节点不在表中） */
  classes: Map<number, string>
  /** nodeIndex → tagName（无 nodeName 字段时为空表，DIV 过滤自动失活） */
  tags: Map<number, string>
  /** nodeIndex → layout 下标（boundsOf O(1)；layout.nodeIndex.indexOf 每调用 O(n)，循环内用会 O(n²)） */
  layoutIndex: Map<number, number>
  /** 可见文本节点（trim 非空 + 非零 bounds），按 y 升序、x 升序 */
  texts: TextNode[]
}

/** 子树判定的爬层上限（与 domSnapshot.isDescendantOf 的 10000 对齐，深树安全） */
const MAX_DEPTH_CLIMB = 10000

export function buildCtx(snapshot: DomSnapshot, document: DomDocument): DocCtx {
  // class：attributes[nodeIdx]=[nameIdx,valIdx,...]，name='class' 的 val 即 class 值
  const classes = new Map<number, string>()
  const attrs = document.nodes.attributes
  if (attrs) {
    for (const [nodeIndex, pairs] of indexedValues(attrs, 'attributes')) {
      if (!Array.isArray(pairs)) continue
      for (let i = 0; i + 1 < pairs.length; i += 2) {
        if (snapshot.strings[pairs[i]!] === 'class') {
          classes.set(nodeIndex, snapshot.strings[pairs[i + 1]!] ?? '')
          break
        }
      }
    }
  }
  const tags = new Map<number, string>()
  const nameField = document.nodes.nodeName
  if (nameField) {
    for (const [nodeIndex, stringIdx] of indexedValues(nameField, 'nodeName')) {
      tags.set(nodeIndex, snapshot.strings[stringIdx] ?? '')
    }
  }
  const layoutIndex = new Map<number, number>()
  document.layout.nodeIndex.forEach((nodeIndex, i) => layoutIndex.set(nodeIndex, i))
  const texts: TextNode[] = []
  for (const [nodeIndex, stringIdx] of indexedValues(document.nodes.nodeValue, 'nodeValue')) {
    if (stringIdx < 0) continue
    const text = snapshot.strings[stringIdx]
    if (typeof text !== 'string' || text.trim() === '') continue
    const li = layoutIndex.get(nodeIndex)
    if (li === undefined) continue
    const b = document.layout.bounds[li]
    if (!b || b.length !== 4 || (b[2] ?? 0) <= 0 || (b[3] ?? 0) <= 0) continue
    texts.push({ nodeIndex, text, bounds: [b[0]!, b[1]!, b[2]!, b[3]!] })
  }
  texts.sort((a, b) => a.bounds[1] - b.bounds[1] || a.bounds[0] - b.bounds[0])
  return { snapshot, document, parents: parentMapOf(document), classes, tags, layoutIndex, texts }
}

export function classContains(ctx: DocCtx, nodeIndex: number, token: string): boolean {
  const cls = ctx.classes.get(nodeIndex)
  return cls !== undefined && cls.includes(token)
}

function isDiv(ctx: DocCtx, nodeIndex: number): boolean {
  return ctx.tags.get(nodeIndex) === 'DIV'
}

export function boundsOf(ctx: DocCtx, nodeIndex: number): [number, number, number, number] | undefined {
  const li = ctx.layoutIndex.get(nodeIndex)
  if (li === undefined) return undefined
  const b = ctx.document.layout.bounds[li]
  return b && b.length === 4 ? [b[0]!, b[1]!, b[2]!, b[3]!] : undefined
}

/**
 * 子树判定（nodeIndex 是否为 ancestor 的子孙，含自身）——基于 ctx.parents 预计算映射逐层上爬。
 * 不能用公共 isDescendantOf：它每次调用都经 parentMapOf 重建全表 Map（5203 项），子树过滤
 * 场景（每徽章/会话项 × 全部文本节点）会退化成 O(n²)（真机快照实测 read() 10s）。
 * parents 缺失（快照无 parentIndex 字段）时返回 false，与 isDescendantOf 的 null→false 回退语义一致。
 */
export function isWithin(ctx: DocCtx, nodeIndex: number, ancestor: number): boolean {
  const parents = ctx.parents
  if (!parents) return false
  let cur: number | undefined = nodeIndex
  for (let i = 0; i < MAX_DEPTH_CLIMB && cur !== undefined; i++) {
    if (cur === ancestor) return true
    const next = parents.get(cur)
    if (next === cur) break // 根节点自指/环，防死循环
    cur = next
  }
  return false
}

/** 沿 parentIndex 向上爬 ≤max 层，找第一个 class 含 token 的祖先（含自身）；返回其 nodeIndex 或 null */
function climbToClass(ctx: DocCtx, nodeIndex: number, token: string, max: number): number | null {
  if (!ctx.parents) return null
  let cur: number | undefined = nodeIndex
  for (let i = 0; i < max && cur !== undefined; i++) {
    if (classContains(ctx, cur, token)) return cur
    const next = ctx.parents.get(cur)
    if (next === cur) break
    cur = next
  }
  return null
}

/** 沿 parentIndex 向上爬 ≤max 层，找 class 含 tokens 之一的祖先（含自身）；返回 [nodeIndex, token] 或 null */
function climbToAnyClass(ctx: DocCtx, nodeIndex: number, tokens: readonly string[], max: number): { nodeIndex: number; token: string } | null {
  if (!ctx.parents) return null
  let cur: number | undefined = nodeIndex
  for (let i = 0; i < max && cur !== undefined; i++) {
    for (const token of tokens) {
      if (classContains(ctx, cur, token)) return { nodeIndex: cur, token }
    }
    const next = ctx.parents.get(cur)
    if (next === cur) break
    cur = next
  }
  return null
}

/** 找 doc[0] 内 class 含 token 且有非零 bounds 的 DIV（消息区/头部带等容器定位） */
function findClassDiv(ctx: DocCtx, token: string): { nodeIndex: number; count: number } {
  let found = -1
  let count = 0
  for (const nodeIndex of ctx.classes.keys()) {
    if (!classContains(ctx, nodeIndex, token)) continue
    const b = boundsOf(ctx, nodeIndex)
    if (!b || b[2] <= 0 || b[3] <= 0) continue
    if (!isDiv(ctx, nodeIndex)) continue
    count++
    found = nodeIndex
  }
  return { nodeIndex: found, count }
}

/** 子树内的可见文本（按 ctx.texts 预排序保持 y 序） */
export function textsInSubtree(ctx: DocCtx, ancestor: number): TextNode[] {
  return ctx.texts.filter((tn) => isWithin(ctx, tn.nodeIndex, ancestor))
}

/** 解析当前会话消息流：逐文本节点按祖先特征归类（消息/已读标记/时间行/噪声） */
function readMessages(ctx: DocCtx, areaNode: number): ChatMessage[] {
  const areaBounds = boundsOf(ctx, areaNode)
  const areaWidth = areaBounds ? areaBounds[2] : 0

  interface Draft {
    msg: ChatMessage
    y: number
    senderRow: number // item-myself/item-friend/item-system 祖先 nodeIndex（已读标记按行匹配）
    group: number | null // message-item 祖先 nodeIndex（时间行按组挂 ts）
  }
  const drafts: Draft[] = []
  const readRows = new Set<number>()
  const groupTs = new Map<number, string>()
  let noiseCount = 0

  for (const tn of textsInSubtree(ctx, areaNode)) {
    const trimmed = tn.text.trim()

    // 已读标记：I.status 下的文本（如「已读」）不作为消息；位于 item-myself 行内则给该行消息标 read。
    // status-read class 或「已读」文案任一命中即算已读（status-unread 变体真机待验证：不标 read、不报错）
    const statusAnc = climbToClass(ctx, tn.nodeIndex, 'status', MAX_CLIMB)
    if (statusAnc !== null) {
      const rowAnc = climbToAnyClass(ctx, tn.nodeIndex, ['item-myself', 'item-friend', 'item-system'], MAX_CLIMB)
      if (rowAnc && rowAnc.token === 'item-myself' && (ctx.classes.get(statusAnc)?.includes('status-read') || trimmed === '已读')) {
        readRows.add(rowAnc.nodeIndex)
      }
      continue
    }

    const senderAnc = climbToAnyClass(ctx, tn.nodeIndex, ['item-myself', 'item-friend', 'item-system'], MAX_CLIMB)
    if (senderAnc) {
      // 正文只在 SPAN.text-content 下生效；item-system（职位卡片 H3 标题）例外——真机其正文无 text-content 祖先
      if (senderAnc.token === 'item-system' || climbToClass(ctx, tn.nodeIndex, 'text-content', MAX_CLIMB) !== null) {
        const groupAnc = climbToClass(ctx, tn.nodeIndex, 'message-item', MAX_GROUP_CLIMB)
        drafts.push({
          msg: {
            sender: senderAnc.token === 'item-myself' ? 'me' : senderAnc.token === 'item-friend' ? 'them' : 'system',
            text: trimmed,
          },
          y: tn.bounds[1],
          senderRow: senderAnc.nodeIndex,
          group: groupAnc,
        })
        continue
      }
      noiseCount++ // item 行内但不在 text-content 下的文本（忽略防噪声，计数诊断用）
      continue
    }

    // 时间行：短文本匹配时间格式（真机「MM-DD HH:MM」，兼容「HH:MM」「今天/昨天 HH:MM」「M月D日[ HH:MM]」）
    // 且所在行（DIV 祖先）宽≈消息区宽、高≤24 → 挂到所属 message-item 组
    if (isTimeRowText(trimmed) && ctx.parents) {
      let rowOk = false
      let cur: number | undefined = tn.nodeIndex
      for (let i = 0; i < MAX_CLIMB && cur !== undefined; i++) {
        const b = boundsOf(ctx, cur)
        if (b && isDiv(ctx, cur) && b[3] <= TIME_ROW_MAX_HEIGHT && areaWidth > 0 && b[2] >= areaWidth * TIME_ROW_MIN_WIDTH_RATIO) {
          rowOk = true
          break
        }
        const next = ctx.parents.get(cur)
        if (next === cur) break
        cur = next
      }
      if (rowOk) {
        const groupAnc = climbToClass(ctx, tn.nodeIndex, 'message-item', MAX_GROUP_CLIMB)
        if (groupAnc !== null) groupTs.set(groupAnc, trimmed)
        continue
      }
    }
    noiseCount++ // 无任何归属特征的子树文本（防噪声忽略；计数供诊断，不进结果契约）
  }

  // 消息区存在但一条消息都解析不出 → 大概率结构漂移（class 失效），fail-loud 请人工查看
  if (drafts.length === 0) {
    throw new ChatReadError(
      `消息区存在（node=${areaNode}）但未解析出任何消息（忽略噪声文本 ${noiseCount} 个）：页面结构可能已变化，请人工查看`,
    )
  }

  // 合并：按 y 升序输出；时间行向后继承（BOSS 时间分隔行描述其后所有消息，直到下一时间行）、已读挂行
  drafts.sort((a, b) => a.y - b.y)
  let lastTs: string | undefined
  return drafts.map((d) => {
    const msg: ChatMessage = { ...d.msg }
    if (d.group !== null && groupTs.has(d.group)) lastTs = groupTs.get(d.group)
    if (lastTs !== undefined) msg.ts = lastTs
    if (msg.sender === 'me' && readRows.has(d.senderRow)) msg.read = true
    return msg
  })
}

/** 头部优先合并唯一 name-box 中的姓名；旧版无该字段时读取原最左上文本。 */
function readContactName(ctx: DocCtx): string {
  const { nodeIndex, count } = findClassDiv(ctx, 'base-info-single-container')
  if (count !== 1) return ''
  // 实测姓名高亮会拆为普通文本 + hightrare 子节点，不能只读最左文本。
  const nameBoxes = [...ctx.classes.keys()].filter((n) => hasClass(ctx, n, 'name-box') && isWithin(ctx, n, nodeIndex)
    && snapshotNodeVisible(ctx.snapshot, 0, n))
  if (nameBoxes.length > 1) return ''
  if (nameBoxes.length === 1) {
    return textsInSubtree(ctx, nameBoxes[0]!).sort((a, b) => a.nodeIndex - b.nodeIndex).map((t) => t.text).join('').trim()
  }
  const texts = textsInSubtree(ctx, nodeIndex)
  if (texts.length === 0) return ''
  const minY = texts.reduce((m, t) => Math.min(m, t.bounds[1]), Infinity)
  const topRow = texts.filter((t) => t.bounds[1] <= minY + ROW_Y_TOLERANCE)
  topRow.sort((a, b) => a.bounds[0] - b.bounds[0])
  return topRow[0]!.text.trim()
}

/** 沟通列表允许广告和置顶分组；只识别实测的业务条目，不按位置/高度推断。 */
export function hasClass(ctx: DocCtx, node: number, token: string): boolean {
  return ctx.classes.get(node)?.split(/\s+/).includes(token) ?? false
}

export function conversationItemNodes(ctx: DocCtx): number[] {
  const roots = [...ctx.classes.keys()].filter((n) => {
    const b = boundsOf(ctx, n)
    return hasClass(ctx, n, 'user-list') && b && b[2] > 0 && b[3] > 0 && snapshotNodeVisible(ctx.snapshot, 0, n)
  })
  if (roots.length !== 1) return []
  return [...ctx.classes.keys()].filter((n) => {
    const b = boundsOf(ctx, n)
    return hasClass(ctx, n, 'geek-item') && isWithin(ctx, n, roots[0]!)
      && b && b[2] > 0 && b[3] > 0 && snapshotNodeVisible(ctx.snapshot, 0, n)
  })
}

/** 未读徽章必须属于真实会话；广告内即使有数字徽章也不计入。 */
export function locateUnreadItems(ctx: DocCtx): Array<{ nodeIndex: number; count: number; bounds: [number, number, number, number] }> {
  return conversationItemNodes(ctx).flatMap((nodeIndex) => {
    const badges = [...ctx.classes.keys()].filter((n) => hasClass(ctx, n, 'badge-count') && isWithin(ctx, n, nodeIndex))
    const values = badges.flatMap((n) => {
      const text = textsInSubtree(ctx, n).map((t) => t.text.trim()).join('')
      return /^\d+$/.test(text) && snapshotNodeVisible(ctx.snapshot, 0, n) ? [Number(text)] : []
    })
    return values.length === 1 ? [{ nodeIndex, count: values[0]!, bounds: boundsOf(ctx, nodeIndex)! }] : []
  })
}

/** 会话项内可见文本（排除徽章子树——count 徽章文本不参与姓名/时间/预览解析） */
function itemTextsExcludingBadges(ctx: DocCtx, itemNode: number): TextNode[] {
  const badgeNodes = [...ctx.classes.keys()].filter(
    (n) => classContains(ctx, n, 'badge-count') && isWithin(ctx, n, itemNode),
  )
  return textsInSubtree(ctx, itemNode).filter(
    (tn) => !badgeNodes.some((badge) => isWithin(ctx, tn.nodeIndex, badge)),
  )
}

/** 姓名只取实测 geek-name 字段，置顶标签/职位/预览均不参与。 */
export function readItemName(ctx: DocCtx, itemNode: number): string | null {
  const fields = [...ctx.classes.keys()].filter((n) => hasClass(ctx, n, 'geek-name') && isWithin(ctx, n, itemNode)
    && snapshotNodeVisible(ctx.snapshot, 0, n))
  if (fields.length !== 1) return null
  const text = textsInSubtree(ctx, fields[0]!).map((t) => t.text.trim()).join('')
  return text || null
}

/** 项内时间：右列（x≥450，真机 x≈497）y 最小的文本（真机为含换行缩进的 " 10:42"，trim） */
function readItemTime(ctx: DocCtx, itemNode: number): string | undefined {
  const texts = itemTextsExcludingBadges(ctx, itemNode).filter((t) => t.bounds[0] >= ITEM_TIME_MIN_X)
  if (texts.length === 0) return undefined
  texts.sort((a, b) => a.bounds[1] - b.bounds[1] || a.bounds[0] - b.bounds[0])
  return texts[0]!.text.trim()
}

/**
 * 项内最后一条预览：姓名行之下的第二行、x≈264 列文本；同排多文本按 x 拼接
 * （真机 "[送达]" 与正文拆成两个同排 #text），拼接后去 "[送达]" 前缀再 trim。
 */
function readItemPreview(ctx: DocCtx, itemNode: number): string | undefined {
  const texts = itemTextsExcludingBadges(ctx, itemNode)
  if (texts.length === 0) return undefined
  const nameField = [...ctx.classes.keys()].find((n) => hasClass(ctx, n, 'geek-name') && isWithin(ctx, n, itemNode))
  const minY = nameField === undefined ? Infinity : Math.min(...textsInSubtree(ctx, nameField).map((t) => t.bounds[1]))
  const lowerRows = texts.filter(
    (t) => t.bounds[1] > minY + ROW_Y_TOLERANCE && t.bounds[0] >= ITEM_PREVIEW_X_RANGE[0] && t.bounds[0] < ITEM_PREVIEW_X_RANGE[1],
  )
  if (lowerRows.length === 0) return undefined
  const secondMinY = lowerRows.reduce((m, t) => Math.min(m, t.bounds[1]), Infinity)
  const row = lowerRows.filter((t) => t.bounds[1] <= secondMinY + ROW_Y_TOLERANCE)
  row.sort((a, b) => a.bounds[0] - b.bounds[0])
  const stripped = row.map((t) => t.text.trim()).join('').replace(/^\[送达\]/, '').trim()
  return stripped !== '' ? stripped : undefined
}

/** 未读清单：按会话项 y 升序输出（含视口外项——列表未虚拟化，bounds 全量可读） */
function readUnread(ctx: DocCtx): UnreadItem[] {
  return locateUnreadItems(ctx)
    .sort((a, b) => a.bounds[1] - b.bounds[1])
    .flatMap((item) => {
      const name = readItemName(ctx, item.nodeIndex)
      if (name === null) return [] // 姓名解析失败（结构漂移）→ 跳过该项（name 必填，宁缺毋错）
      const unread: UnreadItem = { name, count: item.count }
      const time = readItemTime(ctx, item.nodeIndex)
      if (time !== undefined) unread.time = time
      const preview = readItemPreview(ctx, item.nodeIndex)
      if (preview !== undefined) unread.lastPreview = preview
      return [unread]
    })
}

/** 左导航「沟通」总徽章：x<188、trim 后全等 /^\d+$/ 的可见文本（禁 includes——SVG path 的 d 属性数据全是数字片段） */
function readTotalBadge(ctx: DocCtx): number | undefined {
  const hits = ctx.texts.filter((t) => t.bounds[0] < NAV_MAX_X && /^\d+$/.test(t.text.trim()))
  if (hits.length === 0) return undefined
  if (hits.length === 1) return Number(hits[0]!.text.trim())
  // 多命中（导航其它菜单也挂纯数字徽章 / 结构漂移）：无法确定哪个是「沟通」总未读，fail-loud 请人工查看
  throw new ChatReadError(
    `左导航区域（x<${NAV_MAX_X}）发现 ${hits.length} 个纯数字徽章（${hits.map((h) => h.text.trim()).join('、')}），无法确定「沟通」总未读数，请人工查看`,
  )
}

/** 列表读取和点击共享同一条目/姓名识别，保留真实同名条目以便调用方拒绝歧义。 */
export function conversationItemsOf(snapshot: DomSnapshot): Array<{ name: string; point: { x: number; y: number }; bounds: [number, number, number, number]; listBounds: [number, number, number, number] }> {
  const document = snapshot.documents[0]
  if (!document) return []
  const ctx = buildCtx(snapshot, document)
  const items = conversationItemNodes(ctx)
  if (items.length === 0) return []
  const root = [...ctx.classes.keys()].find((n) => hasClass(ctx, n, 'user-list') && isWithin(ctx, items[0]!, n))!
  const listBounds = boundsOf(ctx, root)!
  return items.flatMap((node) => {
    const name = readItemName(ctx, node), bounds = boundsOf(ctx, node)!
    return name === null ? [] : [{ name, bounds, listBounds: [listBounds[0] - (document.scrollOffsetX ?? 0), listBounds[1] - (document.scrollOffsetY ?? 0), listBounds[2], listBounds[3]] as [number, number, number, number], point: {
      x: bounds[0] + bounds[2] / 2 - (document.scrollOffsetX ?? 0),
      y: bounds[1] + bounds[3] / 2 - (document.scrollOffsetY ?? 0),
    } }]
  })
}

function listContactNames(ctx: DocCtx): string[] {
  return [...new Set(conversationItemNodes(ctx).flatMap((n) => {
    const name = readItemName(ctx, n)
    return name === null ? [] : [name]
  }))]
}

function greetingIdentity(snapshot: DomSnapshot, target: Omit<GreetingTarget, 'card'>, inbound = false) {
  const doc = snapshot.documents[0]
  if (!doc || membershipAccountKey(snapshot) !== target.account) throw new ChatReadError('原招呼账号无法核验')
  const ctx = buildCtx(snapshot, doc)
  const visible = (n: number) => snapshotNodeVisible(snapshot, 0, n)
  const nodes = (token: string, root?: number) => [...ctx.classes.keys()].filter(n =>
    hasClass(ctx,n,token) && (root === undefined || isWithin(ctx,n,root)) && visible(n))
  const text = (n: number) => textsInSubtree(ctx,n).filter(t => visible(t.nodeIndex)).map(t=>t.text).join('').trim()
  const field = (token: string, root?: number) => {
    const matches = nodes(token,root)
    return matches.length === 1 ? text(matches[0]!) : null
  }
  const sameAvatar = (root: number, selected: boolean) => {
    const images = [...ctx.tags].filter(([n,tag]) => tag === 'IMG' && isWithin(ctx,n,root) && visible(n)
      && (selected ? hasClass(ctx,n,'image-square') : climbToClass(ctx,n,'figure',MAX_CLIMB) !== null))
    return images.length === 1 && avatarDigest(attrsOf(snapshot,images[0]![0]).get('src') ?? '') === target.avatar
  }
  const items = conversationItemNodes(ctx)
  const selected = items.filter(n=>hasClass(ctx,n,'selected'))
  const matches = items.filter(n=>readItemName(ctx,n) === target.name)
  let item: number | undefined
  if (inbound) {
    // 牛人主动流程（评审修复问题 4）：同名条目按「职位 + 头像摘要」（身份四元组的列表侧
    // 两个可读分量）收窄，恰好一条才通过。同名同职位同头像完全重复（收窄后不止一条）或
    // 收窄后 0 条（职位/头像不符）都拒绝——不点击不输入不发送，安全退出。
    const same = matches.filter(n=>field('source-job', n) === target.job && sameAvatar(n, true))
    if (same.length !== 1) throw new ChatReadError('目标姓名重名或原职位、头像不符')
    item = same[0]
  } else {
    // 旧跟进（我发起）保持原口径：同名必须恰好一条，再核职位与头像。
    if (matches.length > 1 || matches.length && (field('source-job', matches[0]) !== target.job
        || !sameAvatar(matches[0]!,true))) throw new ChatReadError('目标姓名重名或原职位、头像不符')
    item = matches[0]
  }
  return { ctx, visible, nodes, text, field, sameAvatar, selected, item }
}

/** Capture the exact candidate's badge before opening the conversation clears it.
 *  inbound=true 时按身份四元组收窄（牛人主动回复的交换核验复用，见 greetingIdentity）。 */
export function greetingBadge(snapshot: DomSnapshot, target: Omit<GreetingTarget, 'card'>, inbound = false) {
  const {ctx, item} = greetingIdentity(snapshot,target,inbound)
  return item !== undefined && locateUnreadItems(ctx).some(row=>row.nodeIndex === item && row.count > 0)
}

/** Follow-up observations stay local. Never return message text, avatar URLs or contact details.
 *  inbound=true 时按身份四元组收窄同名条目（牛人主动流程），旧跟进仍按「同名必须唯一」。 */
export function inspectGreeting(snapshot: DomSnapshot, target: Omit<GreetingTarget, 'card'>, exchange?: 'phone' | 'wechat',
  knownReply = false, inbound = false) {
  const {ctx, visible, nodes, text, field, sameAvatar, selected, item} = greetingIdentity(snapshot,target,inbound)
  const area = findClassDiv(ctx,'conversation-message')
  if (item === undefined || selected.length !== 1 || selected[0] !== item
      || readContactName(ctx) !== target.name || field('position-name') !== target.job
      || area.count !== 1 || !visible(area.nodeIndex)) throw new ChatReadError('候选人、职位或选中会话无法唯一核验')

  const messages = readMessages(ctx,area.nodeIndex)
  const first = messages.findIndex(m=>m.sender === 'me')
  const replied = knownReply || first >= 0 && messages.slice(first+1).some(m=>m.sender === 'them')
  const friends = nodes('item-friend',area.nodeIndex).filter(n=>nodes('text-content',n).length)
  if (replied && ((!knownReply && !friends.length) || !friends.every(n=>sameAvatar(n,false)))) {
    throw new ChatReadError('对方消息与原候选人身份不一致')
  }
  const count = (channel: 'phone' | 'wechat') =>
    messages.filter(m=>m.sender === 'system' && isChannelSentReceipt(m.text,channel)).length
  const counts = { phone:count('phone'), wechat:count('wechat') }
  const confirmed = (['phone','wechat'] as const).filter(key=>counts[key]>0)
  const confirmations = exchange ? counts[exchange] : 0
  // 系统提示原文留在本机（点击后的新增提示判定用）；返回服务端的数据绝不带消息文字/头像/联系方式
  const systemNotices = messages.filter(m=>m.sender === 'system').map(m=>m.text)
  const observation = { replied, confirmations, confirmed, systemNotices }
  if (!exchange || !replied || confirmations) return observation
  const groups = nodes('operate-exchange-left')
  if (groups.length !== 1) return observation
  const channel = exchange === 'phone' ? '电话' : '微信'
  const buttons = nodes('operate-btn',groups[0]).filter(n=>text(n) === '换'+channel
    && nodes('operate-icon-item',groups[0]).some(item=>isWithin(ctx,n,item)))
  if (buttons.length !== 1) return observation
  const button = buttons[0]!
  // A visible prompt precludes starting an exchange. Only the post-click observer may use its primary button.
  const prompts = nodes('exchange-tooltip',groups[0]).filter(n=>ctx.layoutIndex.has(n))
  if (!prompts.length) return { ...observation, point:exchangePoint(ctx,button) }
  const owner = ctx.parents?.get(button)
  const prompt = prompts[0]!
  if (prompts.length !== 1 || owner === undefined || !hasClass(ctx,owner,'operate-icon-item')
      || ctx.parents?.get(prompt) !== owner) return observation
  const questions = nodes('text',prompt)
  if (questions.length !== 1 || ctx.parents?.get(questions[0]!) !== prompt) return observation
  const question = text(questions[0]!)
  // 题干按关键词识别（2026-12-24）：电话「确定与对方交换手机吗？」嵌在 span.phone-tip（text 取
  // 子树文本，层级不影响），真机还见到「联系方式」写法；文案可能再变，含「交换」+本渠道词即认。
  if (!question.includes('交换') || !CHANNEL_WORDS[exchange].some(word=>question.includes(word))) return observation
  const boxes = nodes('btn-box',prompt)
  const primary = nodes('boss-btn-primary',prompt)
  if (boxes.length !== 1 || primary.length !== 1 || ctx.parents?.get(boxes[0]!) !== prompt
      || ctx.parents?.get(primary[0]!) !== boxes[0] || !hasClass(ctx,primary[0]!,'boss-btn')
      || text(primary[0]!) !== '确定') return observation
  return { ...observation, confirmPoint:exchangePoint(ctx,primary[0]!) }
}

/**
 * 牛人主动会话核验（设计 §5.2，boss_inbound_read / boss_inbound_reply 用）：复用
 * greetingIdentity 的身份核验（inbound 模式：同名条目按职位 + 头像摘要收窄，恰好一条；
 * 账号摘要相符、选中项即目标、头部姓名与职位一致、消息区唯一可见），不通过抛
 * ChatReadError（调用方转 UI_CHANGED，安全退出不点击不输入）。通过后判定：
 * - initiated：消息里存在「牛人{姓名}向您发起了沟通」的 system 行（行内姓名与目标全等）；
 *   没有该行时看首条非 system 消息是否对方（them）发的。
 * - replied：存在 sender 为 me 的消息。
 */
export function inspectInbound(snapshot: DomSnapshot, target: Omit<GreetingTarget, 'card'>): { initiated: boolean; replied: boolean } {
  const { ctx, visible, field, selected, item } = greetingIdentity(snapshot, target, true)
  const area = findClassDiv(ctx, 'conversation-message')
  if (item === undefined || selected.length !== 1 || selected[0] !== item
      || readContactName(ctx) !== target.name || field('position-name') !== target.job
      || area.count !== 1 || !visible(area.nodeIndex)) throw new ChatReadError('候选人、职位或选中会话无法唯一核验')
  const messages = readMessages(ctx, area.nodeIndex)
  const inboundLine = messages.some((m) => {
    if (m.sender !== 'system') return false
    const match = /^牛人(.+)向您发起了沟通$/.exec(m.text)
    return match !== null && match[1] === target.name
  })
  const firstNonSystem = messages.find((m) => m.sender !== 'system')
  const initiated = inboundLine || firstNonSystem?.sender === 'them'
  const replied = messages.some((m) => m.sender === 'me')
  return { initiated, replied }
}

function exchangePoint(ctx: DocCtx, button: number) {
  const {snapshot, document:doc} = ctx
  const bounds = boundsOf(ctx,button)
  if (!bounds || bounds[2] <= 0 || bounds[3] <= 0) return
  const point = boundsCenter(bounds)
  const order = doc.layout.paintOrders?.[ctx.layoutIndex.get(button)!]
  const pointerNone = (i: number) => snapshot.strings[doc.layout.styles?.[i]?.[8] ?? -1] === 'none'
  // The tooltip floats outside its item. Ancestor restrictions apply even when their boxes miss the point.
  for (let n: number | undefined = button; n !== undefined && n >= 0; n = ctx.parents?.get(n)) {
    const attrs = attrsOf(snapshot,n)
    if (hasClass(ctx,n,'disabled') || attrs.has('disabled') || attrs.get('aria-disabled') === 'true'
        || pointerNone(ctx.layoutIndex.get(n) ?? -1)) return
    if (ctx.parents?.get(n) === n) break
  }
  for (const [n,i] of ctx.layoutIndex) {
    const b = boundsOf(ctx,n)
    if (!b || point.x < b[0] || point.x >= b[0]+b[2] || point.y < b[1] || point.y >= b[1]+b[3]) continue
    if (pointerNone(i) || !snapshotNodeVisible(snapshot,0,n) || isWithin(ctx,button,n) || isWithin(ctx,n,button)) continue
    if (order === undefined || (doc.layout.paintOrders?.[i] ?? order) >= order) return
  }
  point.x -= doc.scrollOffsetX ?? 0
  point.y -= doc.scrollOffsetY ?? 0
  return point
}

export class ChatReadExecutor {
  constructor(private readonly deps: ChatReadDeps) {}

  /**
   * 读取当前会话消息 + 全部未读会话清单 + 总未读徽章（单次 snapshot，纯只读）。
   * contact 给定时校验当前打开的会话就是该联系人（trim 全等）；不匹配/未打开会话 →
   * 在会话列表里找该姓名：找到报「存在但未打开」（本工具不自动切换），找不到报错并列出可用姓名。
   */
  async read(opts: { contact?: string } = {}): Promise<ChatReadResult> {
    const snapshot = await this.deps.snapshot()
    return readChatWithSnapshot(snapshot, opts)
  }
}

/**
 * 共享读取入口（2026-08-27 抽取）：headerContactOf / conversationListNamesOf 与 read() 用同一套
 * 解析函数（buildCtx + readContactName + listContactNames），禁止复制粘贴两份几何/爬树逻辑。
 */
function readChatWithSnapshot(snapshot: DomSnapshot, opts: { contact?: string }): ChatReadResult {
  const document = snapshot.documents[0]
  if (!document) throw new ChatReadError('DOMSnapshot 缺少主文档 doc[0]，无法读取沟通会话')
  // attributes 缺失时所有 class 定位都不可用——与其误报「未打开会话」不如明说形状缺失（fail-loud 带诊断方向）
  if (!document.nodes.attributes) {
    throw new ChatReadError('DOMSnapshot 缺少 nodes.attributes 字段：无法按 class 解析沟通页结构，请检查快照采集配置')
  }
  const ctx = buildCtx(snapshot, document)

  // 消息区：class 含 conversation-message 且有 bounds 的 DIV（真机唯一；缺 → 未打开会话，fail-loud）
  const area = findClassDiv(ctx, 'conversation-message')
  if (area.count > 1) {
    throw new ChatReadError(
      `找到 ${area.count} 个 conversation-message 消息区容器（期望唯一）：页面结构可能已变化，请人工查看`,
    )
  }
  const areaOpen = area.count === 1
  const currentContact = areaOpen ? readContactName(ctx) : ''

  // contact 前置校验：当前未打开会话 / 头部姓名 ≠ contact → 在会话列表里找该姓名（fail-loud 给可操作指引）
  const wanted = opts.contact?.trim() ?? ''
  if (wanted !== '' && (!areaOpen || currentContact !== wanted)) {
    const available = listContactNames(ctx)
    if (available.includes(wanted)) {
      throw new ChatReadError(`会话「${wanted}」存在但未打开，请先切换（本工具不自动切换会话）`)
    }
    const list = available.length > 0 ? available.join('、') : '（列表为空或不可读）'
    throw new ChatReadError(`会话列表中不存在「${wanted}」，可用联系人：${list}`)
  }

  if (!areaOpen) {
    throw new ChatReadError('当前沟通页未打开会话（未找到 conversation-message 消息区）：请在左侧列表点开一个会话后重试')
  }

  const messages = readMessages(ctx, area.nodeIndex)
  const unread = readUnread(ctx)
  const totalUnreadBadge = readTotalBadge(ctx)
  return { contact: currentContact, messages, unread, ...(totalUnreadBadge !== undefined ? { totalUnreadBadge } : {}) }
}

/**
 * 头部当前会话联系人姓名（共享函数，ChatOpenExecutor 的 already-判定用）。
 * 读不到（无 doc[0] / 无 attributes / 头部结构漂移 / 未打开会话）返回 ''——调用方按
 * 「未在目标会话」处理，继续走搜索/列表路径，不在共享层 fail-loud（打开会话本身有兜底链路）。
 */
export function headerContactOf(snapshot: DomSnapshot): string {
  const document = snapshot.documents[0]
  if (!document?.nodes?.attributes) return ''
  return readContactName(buildCtx(snapshot, document))
}

/**
 * 会话列表全部联系人姓名（共享函数，ChatOpenExecutor 列表兜底/报错名单用）。
 * 读不到（形状缺失）返回空数组——调用方在报错文案里提示「列表为空或不可读」。
 */
export function conversationListNamesOf(snapshot: DomSnapshot): string[] {
  const document = snapshot.documents[0]
  if (!document?.nodes?.attributes) return []
  return listContactNames(buildCtx(snapshot, document))
}
