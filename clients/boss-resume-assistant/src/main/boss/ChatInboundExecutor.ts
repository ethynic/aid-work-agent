/**
 * 沟通页「牛人发起」会话执行器（牛人主动打招呼 Phase 1，设计 §5.2/§5.4；真机探查 2026-12-18）：
 * - inboundConversations：解析列表当前窗口的全部会话条目（姓名/职位/时间/未读数/身份四元组/坐标）；
 * - inboundReference / resolveInboundReference：boss-inbound-v1 候选人引用（与推荐页 boss-card-v1
 *   同构），摘要为 sha256(JSON [签发时间, 姓名, 职位, 头像摘要, 账号摘要])，有效期 30 分钟；
 * - scrollInboundItemIntoView：列表窗口化（40 条窗口，滚约 6 格整窗重排，下标不可靠），目标条目
 *   不在可视区时用真实滚轮逐格滚动（每格约 333 像素），每格后重新快照并按引用重新定位；
 * - resumeButtonPoint / closeResumeOverlay：在线简历入口唯一定位与浮层关闭（滚动后 Esc 关不掉，
 *   必须点浮层内 close-btn 并验证画布消失）。
 *
 * 会话身份核验（inspectInbound）复用 ChatReadExecutor 的 greetingIdentity 同一套逻辑，在本模块 re-export。
 * 所有定位按类名排除右上角账号区 top-profile-logout，真实鼠标点击前过 assertSafeClickPoint 防护。
 */
import { createHash } from 'node:crypto'
import type { ClickPoint, DomSnapshot } from './domSnapshot.js'
import { viewportOf } from './FilterSetter.js'
import { CodedOperationError, CancelledError } from '../operations/types.js'
import { attrsOf, membershipAccountKey } from './MembershipInspector.js'
import { avatarDigest, CANDIDATE_REF_TTL_MS } from './LoadedCandidateNavigation.js'
import { locateResumeCanvas } from './ResumeReader.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'
import { assertSafeClickPoint, withinAccountRegion } from './ChatFilterSelectors.js'
import {
  ChatReadError,
  buildCtx,
  boundsOf,
  hasClass,
  inspectInbound,
  isWithin,
  locateUnreadItems,
  readItemName,
  textsInSubtree,
  type DocCtx,
} from './ChatReadExecutor.js'

export { inspectInbound }

/** 身份四元组（不含 card）：服务端入库与已处理判定用，只含摘要，不含原始 URL/账号明文 */
export interface InboundBossTarget {
  name: string
  job: string
  account: string
  avatar: string
}

export interface InboundConversation {
  name: string
  job: string
  /** 列表项 time 字段文本（如「10:37」「昨天」；缺失时缺省） */
  time?: string
  /** 未读数（badge-count 数字，无徽章为 0） */
  unread: number
  boss_target: InboundBossTarget
  /** 屏幕点击坐标（device px，已扣滚动偏移） */
  point: ClickPoint
  /** 条目屏幕矩形（device px，已扣滚动偏移） */
  bounds: [number, number, number, number]
  /** 列表可视区屏幕矩形（device px，已扣滚动偏移） */
  listBounds: [number, number, number, number]
}

/** 解析沟通页列表当前窗口的全部会话条目；账号摘要或条目头像缺失 fail-loud（扫描结果驱动后续读取，宁可不产出）。 */
export function inboundConversations(snapshot: DomSnapshot): InboundConversation[] {
  const doc = snapshot.documents[0]
  if (!doc?.nodes.attributes) {
    throw new ChatReadError('DOMSnapshot 缺少主文档或 nodes.attributes，无法解析沟通页会话列表：请重新采集后再试')
  }
  const account = membershipAccountKey(snapshot)
  if (!account) {
    throw new ChatReadError('无法读取登录账号摘要（右上角账号区不可读）：无法为会话生成身份四元组，请人工查看页面')
  }
  const ctx = buildCtx(snapshot, doc)
  const itemNodes = listItemsOf(ctx)
  if (itemNodes.items.length === 0) return []
  const unreadCounts = new Map(locateUnreadItems(ctx).map((row) => [row.nodeIndex, row.count]))
  const scrollX = doc.scrollOffsetX ?? 0
  const scrollY = doc.scrollOffsetY ?? 0
  const listBoundsRaw = boundsOf(ctx, itemNodes.listRoot!)!
  const listBounds: [number, number, number, number] = [
    listBoundsRaw[0] - scrollX, listBoundsRaw[1] - scrollY, listBoundsRaw[2], listBoundsRaw[3],
  ]
  return itemNodes.items.flatMap((node) => {
    const name = readItemName(ctx, node)
    if (name === null) throw new ChatReadError(`会话列表条目（y=${boundsOf(ctx, node)?.[1]}）姓名不可读（geek-name 缺失或不唯一）：页面结构可能已变化，请人工查看`)
    const bounds = boundsOf(ctx, node)!
    const job = readItemJob(snapshot, ctx, node)
    const avatar = readItemAvatar(snapshot, ctx, node)
    const item: InboundConversation = {
      name,
      job,
      unread: unreadCounts.get(node) ?? 0,
      boss_target: { name, job, account, avatar },
      point: { x: bounds[0] + bounds[2] / 2 - scrollX, y: bounds[1] + bounds[3] / 2 - scrollY },
      bounds: [bounds[0] - scrollX, bounds[1] - scrollY, bounds[2], bounds[3]],
      listBounds,
    }
    const time = readItemTimeText(ctx, node)
    if (time !== undefined) item.time = time
    return [item]
  })
}

/** 会话列表（唯一可见 user-list）与其下全部可见 geek-item；结构漂移 fail-loud。 */
function listItemsOf(ctx: DocCtx): { items: number[]; listRoot: number } {
  const roots = [...ctx.classes.keys()].filter((n) =>
    hasClass(ctx, n, 'user-list') && !withinAccountRegion(ctx, n) && hasBounds(ctx, n)
    && isVisible(ctx, n))
  if (roots.length !== 1) {
    throw new ChatReadError(`会话列表容器（user-list）找到 ${roots.length} 个，期望唯一：页面结构可能已变化，请人工查看`)
  }
  return {
    listRoot: roots[0]!,
    items: [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'geek-item') && isWithin(ctx, n, roots[0]!) && hasBounds(ctx, n)
      && isVisible(ctx, n)),
  }
}

function isVisible(ctx: DocCtx, node: number): boolean {
  return snapshotNodeVisible(ctx.snapshot, 0, node)
}

function hasBounds(ctx: DocCtx, node: number): boolean {
  const bounds = boundsOf(ctx, node)
  return !!bounds && bounds[2] > 0 && bounds[3] > 0
}

/** 条目职位：source-job 的 title 属性（真机 title=职位名全文，文本可能被截断）。 */
function readItemJob(snapshot: DomSnapshot, ctx: DocCtx, itemNode: number): string {
  const fields = [...ctx.classes.keys()].filter((n) =>
    hasClass(ctx, n, 'source-job') && isWithin(ctx, n, itemNode) && isVisible(ctx, n))
  if (fields.length !== 1) {
    throw new ChatReadError('会话列表条目的职位字段（source-job）缺失或不唯一：页面结构可能已变化，请人工查看')
  }
  const title = attrsOf(snapshot, fields[0]!).get('title')?.trim()
  if (!title) {
    throw new ChatReadError('会话列表条目的职位字段（source-job）缺少 title 属性：无法核对职位身份，请人工查看')
  }
  return title
}

/** 条目头像：item 内唯一 IMG.image-square 的 src 求本地摘要（原始 URL 不出本模块）。 */
function readItemAvatar(snapshot: DomSnapshot, ctx: DocCtx, itemNode: number): string {
  const images = [...ctx.tags].filter(([n, tag]) =>
    tag === 'IMG' && hasClass(ctx, n, 'image-square') && isWithin(ctx, n, itemNode) && isVisible(ctx, n))
  if (images.length !== 1) {
    throw new ChatReadError(`会话列表条目「${readItemName(ctx, itemNode) ?? '?'}」的头像图片（IMG.image-square）找到 ${images.length} 张，期望唯一：页面结构可能已变化，请人工查看`)
  }
  const digest = avatarDigest(attrsOf(snapshot, images[0]![0]).get('src') ?? '')
  if (!digest) {
    throw new ChatReadError(`会话列表条目「${readItemName(ctx, itemNode) ?? '?'}」的头像 src 不可解析：无法生成身份摘要，请人工查看`)
  }
  return digest
}

/** 条目时间：item 内唯一 class 含 time 的字段文本（真机 SPAN.time.time-shadow）。 */
function readItemTimeText(ctx: DocCtx, itemNode: number): string | undefined {
  const fields = [...ctx.classes.keys()].filter((n) =>
    hasClass(ctx, n, 'time') && isWithin(ctx, n, itemNode) && isVisible(ctx, n))
  if (fields.length !== 1) return undefined
  const text = textsInSubtree(ctx, fields[0]!).map((t) => t.text).join('').trim()
  return text !== '' ? text : undefined
}

/** boss-inbound-v1 引用格式：<13 位毫秒签发时间>:<64 位摘要> */
export const INBOUND_REFERENCE_PATTERN = /^boss-inbound-v1:(\d{13}):([a-f0-9]{64})$/
/** 引用有效期（30 分钟），与推荐页 candidate_ref 同口径 */
export const INBOUND_REFERENCE_TTL_MS = CANDIDATE_REF_TTL_MS

/** 签发候选人引用：sha256(JSON [签发时间, 姓名, 职位, 头像摘要, 账号摘要])。 */
export function inboundReference(target: InboundBossTarget, issuedAt = Date.now()): string {
  const digest = createHash('sha256')
    .update(JSON.stringify([issuedAt, target.name, target.job, target.avatar, target.account]))
    .digest('hex')
  return `boss-inbound-v1:${issuedAt}:${digest}`
}

/**
 * 按引用在当前列表里解析唯一条目：格式不对、签发时间在未来、超过 30 分钟、或按该姓名重算
 * 摘要后不是恰好一条，都返回 null（同名牛人靠引用区分）。
 */
export function resolveInboundReference(snapshot: DomSnapshot, name: string, ref: string, now = Date.now()): InboundConversation | null {
  const match = INBOUND_REFERENCE_PATTERN.exec(ref)
  if (!match) return null
  const issuedAt = Number(match[1])
  if (issuedAt > now || now - issuedAt > INBOUND_REFERENCE_TTL_MS) return null
  const items = inboundConversations(snapshot)
    .filter((item) => item.name === name && inboundReference(item.boss_target, issuedAt) === ref)
  return items.length === 1 ? items[0]! : null
}

/** 逐格滚动上限（格）：真机每格约 333 像素、约 2 个条目，40 条窗口最多 20 屏，超限视为页面异常 */
export const INBOUND_SCROLL_MAX_NOTCHES = 24
/** 每格滚动后等列表重排（ms） */
const SCROLL_SETTLE_DELAY = 400

export interface InboundScrollDeps {
  snapshot(): Promise<DomSnapshot>
  /** Win32 真实滚轮（BOSS 拦 CDP 合成滚轮，列表滚动必须真实鼠标滚轮）；缺失由调用方包装成显式报错 */
  physicalWheel(point: ClickPoint, viewport: { width: number; height: number }, deltaY: number, notches: number): Promise<void>
  signal?: AbortSignal
  sleep?(ms: number): Promise<void>
}

/** 回顶每步向上滚 3 格（真机每格约 333 像素 ≈ 2 个条目，3 格覆盖 6 条以上） */
const TOP_STEP_NOTCHES = 3
/** 回顶步数上限：40 条窗口高约 5920px，每步 3 格 ≈ 1000px，20 步余量充足 */
export const INBOUND_TOP_MAX_STEPS = 20
/** 回顶每步后等列表重排（ms） */
const TOP_STEP_DELAY = 400

/** 列表首条目（bounds y 最小者）；空列表返回 null。 */
function firstListOf(snap: DomSnapshot): InboundConversation | null {
  const items = inboundConversations(snap)
  if (items.length === 0) return null
  return items.reduce((top, item) => (item.bounds[1] < top.bounds[1] ? item : top), items[0]!)
}

/**
 * 列表回顶（真机 2026-12-18 P1）：窗口化列表被滚到靠后时，靠上的条目已被挤出 DOM 窗口，
 * 任何「读靠上条目」都必须先回顶。在列表可视区中部用真实滚轮向上滚（+120、每步 3 格），
 * 每步后等待并快照，比较「首条目姓名 + 首条目 bounds y」；连续两步相同且至少滚了 2 步即
 * 认为到顶（已在顶部时滚轮无效，签名两次相同；首步不算防误判）。步数上限 20，超限抛
 * UI_CHANGED。空列表（无条目）无可滚动，原样返回。返回到顶后的快照（目标条目解析用它）。
 */
export async function scrollInboundListToTop(deps: InboundScrollDeps): Promise<DomSnapshot> {
  const sleep = deps.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)))
  let snap = await deps.snapshot()
  let first = firstListOf(snap)
  if (!first) return snap // 空列表无可滚动（空名单本身即权威）
  let previous = `${first.name}@${first.bounds[1]}`
  for (let steps = 1; ; steps++) {
    if (deps.signal?.aborted) throw new CancelledError()
    const list = first.listBounds
    const viewport = viewportOf(snap)
    const point = { x: list[0] + list[2] / 2, y: list[1] + list[3] / 2 }
    assertSafeClickPoint(point, viewport)
    await deps.physicalWheel(point, viewport, 120, TOP_STEP_NOTCHES)
    await sleep(TOP_STEP_DELAY)
    snap = await deps.snapshot()
    first = firstListOf(snap)
    if (!first) return snap // 滚动后列表清空，无更多内容可回
    const current = `${first.name}@${first.bounds[1]}`
    if (current === previous && steps >= 2) return snap
    previous = current
    if (steps >= INBOUND_TOP_MAX_STEPS) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `会话列表回顶 ${INBOUND_TOP_MAX_STEPS} 步仍未到顶（首条目持续变化，列表可能在刷新）：请人工查看页面`,
      )
    }
  }
}

/**
 * 定位目标条目并保证完整进入列表可视区（定位方式由 resolver 决定，引用/四元组共用滚动骨架）：
 * 第一次解析就要求目标在当前 DOM 窗口内；找不到（窗口化列表被滚到靠后时靠上条目被挤出窗口，
 * 真机常态）先回顶再解析一次，仍找不到才抛 missingError(snap)。目标已在窗口里时不回顶：
 * 按方向逐格滚动（向下 -120 / 向上 +120，落点取列表可视区中部），每格后重新快照并重新定位
 * （窗口化列表下标不可靠）。超过 24 格仍见不到抛 UI_CHANGED；中途解析失败（条目被重排丢出）
 * 同样抛 UI_CHANGED。
 */
async function scrollInboundIntoView(
  deps: InboundScrollDeps,
  name: string,
  resolve: (snap: DomSnapshot) => InboundConversation | null,
  missingError: (snap: DomSnapshot) => CodedOperationError,
): Promise<{ item: InboundConversation; viewport: { width: number; height: number } }> {
  const sleep = deps.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)))
  // 逐格滚动中途的严格重定位（初始解析与回顶后解析不走这里）：中途丢失多为窗口化重排把
  // 条目挤出 DOM 窗口的暂时性异常（条目大概率仍在名单里），按 UI_CHANGED 报页面异常，
  // 重试同引用会先回顶再解析；引用缺席码（NO_MATCHING_CANDIDATES）保留给回顶后仍找不到的真缺席（设计 §5.2）
  const resolveStrict = async () => {
    const snap = await deps.snapshot()
    const item = resolve(snap)
    if (!item) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `会话「${name}」在逐格滚动中从列表窗口丢失（列表窗口化重排，条目被挤出 DOM 窗口）：请重试或人工查看页面`,
      )
    }
    return { snap, item }
  }
  // 第一次解析宽松：找不到先回顶（目标被挤出窗口是常态），回顶后仍找不到才算不在名单
  const firstSnap = await deps.snapshot()
  let item = resolve(firstSnap)
  let snap = firstSnap
  if (!item) {
    snap = await scrollInboundListToTop(deps)
    item = resolve(snap)
    if (!item) throw missingError(snap)
  }
  for (let notches = 0; ; notches++) {
    if (deps.signal?.aborted) throw new CancelledError()
    if (fullyInside(item.bounds, item.listBounds)) {
      return { item, viewport: viewportOf(snap) }
    }
    if (notches >= INBOUND_SCROLL_MAX_NOTCHES) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `会话「${name}」逐格滚动 ${INBOUND_SCROLL_MAX_NOTCHES} 格仍未完整进入列表可视区（列表可能已重排或页面异常）：请人工查看页面`,
      )
    }
    // 方向：条目整体在列表下方或底部超出 → 向下滚（-120/格）；在上方或顶部超出 → 向上滚（+120/格）
    const list = item.listBounds
    const down = item.bounds[1] >= list[1] ? -120 : 120
    const point = { x: list[0] + list[2] / 2, y: list[1] + list[3] / 2 }
    assertSafeClickPoint(point, viewportOf(snap))
    await deps.physicalWheel(point, viewportOf(snap), down, 1)
    await sleep(SCROLL_SETTLE_DELAY)
    const next = await resolveStrict()
    snap = next.snap
    item = next.item
  }
}

/**
 * 按引用定位并滚动条目入可视区（boss_inbound_read，设计 §5.2）：见 scrollInboundIntoView；
 * 回顶后仍找不到抛 NO_MATCHING_CANDIDATES（真缺席）。
 */
export async function scrollInboundItemIntoView(
  deps: InboundScrollDeps,
  name: string,
  ref: string,
): Promise<{ item: InboundConversation; viewport: { width: number; height: number } }> {
  return scrollInboundIntoView(deps, name,
    (snap) => resolveInboundReference(snap, name, ref),
    () => new CodedOperationError(
      'NO_MATCHING_CANDIDATES',
      `会话「${name}」已不在当前「牛人发起」名单（回顶后仍未找到，可能已被处理、列表已刷新或引用过期）：请重新执行 boss_inbound_scan 获取新名单`,
    ))
}

/**
 * 按身份四元组解析当前窗口内唯一会话（boss_inbound_reply，设计 §5.3）：姓名、职位、账号摘要、
 * 头像摘要全等的条目恰好一条才返回；0 条或不止一条返回 null（同名或同摘要撞车时无法区分，
 * 交由调用方报 UI_CHANGED，绝不盲点）。
 */
export function matchInboundTarget(snap: DomSnapshot, target: InboundBossTarget): InboundConversation[] {
  return inboundConversations(snap).filter((item) =>
    item.boss_target.name === target.name && item.boss_target.job === target.job
    && item.boss_target.account === target.account && item.boss_target.avatar === target.avatar)
}

/**
 * 按身份四元组定位并滚动条目入可视区（引用 30 分钟就过期，回复可能发生在读取之后很久，
 * 所以定位不靠 candidate_ref）：见 scrollInboundIntoView。找不到或不止一条都报 UI_CHANGED
 * （不输入、不发送），与引用定位的 NO_MATCHING_CANDIDATES 语义区分。
 */
export async function scrollInboundTargetIntoView(
  deps: InboundScrollDeps,
  target: InboundBossTarget,
): Promise<{ item: InboundConversation; viewport: { width: number; height: number } }> {
  return scrollInboundIntoView(deps, target.name,
    (snap) => {
      const matches = matchInboundTarget(snap, target)
      return matches.length === 1 ? matches[0]! : null
    },
    (snap) => {
      const matches = matchInboundTarget(snap, target).length
      return new CodedOperationError(
        'UI_CHANGED',
        matches > 1
          ? `会话「${target.name}」（${target.job}）在当前列表匹配到 ${matches} 个身份四元组全等条目，无法唯一定位：不输入不发送，请人工查看页面`
          : `会话「${target.name}」（${target.job}）不在当前「牛人发起」名单（回顶后仍未找到，可能已被处理或列表已刷新）：不输入不发送，请人工查看页面`,
      )
    })
}

/** 条目完整落在列表可视区内（四边都在列表矩形内；列表本身在视口内时即完整可见）。 */
function fullyInside(bounds: [number, number, number, number], listBounds: [number, number, number, number]): boolean {
  return bounds[0] >= listBounds[0] && bounds[1] >= listBounds[1]
    && bounds[0] + bounds[2] <= listBounds[0] + listBounds[2]
    && bounds[1] + bounds[3] <= listBounds[1] + listBounds[3]
}

/** 在线简历入口（头部 A.btn.resume-btn-online）唯一屏幕坐标；缺失/多个 fail-loud。 */
export function resumeButtonPoint(snapshot: DomSnapshot): ClickPoint {
  const doc = snapshot.documents[0]
  if (!doc?.nodes.attributes) throw new ChatReadError('DOMSnapshot 缺少主文档或 nodes.attributes，无法定位在线简历按钮')
  const ctx = buildCtx(snapshot, doc)
  const buttons = [...ctx.classes.keys()].filter((n) =>
    hasClass(ctx, n, 'resume-btn-online') && !withinAccountRegion(ctx, n) && hasBounds(ctx, n)
    && isVisible(ctx, n))
  if (buttons.length !== 1) {
    throw new ChatReadError(`在线简历按钮（resume-btn-online）找到 ${buttons.length} 个，期望唯一：页面结构可能已变化，请人工查看`)
  }
  const bounds = boundsOf(ctx, buttons[0]!)!
  const point = {
    x: bounds[0] + bounds[2] / 2 - (doc.scrollOffsetX ?? 0),
    y: bounds[1] + bounds[3] / 2 - (doc.scrollOffsetY ?? 0),
  }
  assertSafeClickPoint(point, viewportOf(snapshot))
  return point
}

export interface InboundOverlayDeps {
  snapshot(): Promise<DomSnapshot>
  click(point: ClickPoint, viewport: { width: number; height: number }): Promise<void>
  pressEscape(): Promise<void>
  signal?: AbortSignal
  sleep?(ms: number): Promise<void>
}

/** 点击后等浮层关闭（ms） */
const OVERLAY_CLOSE_DELAY = 600

/** dialog-wrap.active 是否可见（简历浮层壳存在；真机关闭后该壳与画布一起消失）。 */
export function resumeDialogVisible(snap: DomSnapshot): boolean {
  const doc = snap.documents[0]
  if (!doc?.nodes.attributes) return false
  const ctx = buildCtx(snap, doc)
  return [...ctx.classes.keys()].some((n) =>
    hasClass(ctx, n, 'dialog-wrap') && (ctx.classes.get(n) ?? '').split(/\s+/).includes('active')
    && hasBounds(ctx, n) && isVisible(ctx, n))
}

/**
 * 关闭在线简历浮层：dialog-wrap.active 下 new-resume-online-main-ui 内唯一 close-btn 真实鼠标
 * 点击，快照确认简历画布消失；仍存在再按一次 Esc 并再确认；还在就抛 UI_CHANGED（真机滚动后
 * Esc 关不掉，close-btn 是主路径）。画布与浮层壳都已不存在时幂等返回（浮层已被用户关掉）。
 *
 * close-btn 的落点豁免账号区位置防护（P1-1）：真机 close-btn 位于视口右上（如 [2521,24,60,60]，
 * 中心在「y<110 且 x>80% 宽」区域内），但它已按类名校验在 dialog-wrap.active 与
 * new-resume-online-main-ui 内——浮层盖住整个视口、位于账号区之上，点它不会触达账号区；
 * 节点定位仍排除 withinAccountRegion，其余点击照常过位置防护。
 */
export async function closeResumeOverlay(deps: InboundOverlayDeps): Promise<void> {
  const sleep = deps.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)))
  // 浮层已关的判据：简历画布消失且 dialog-wrap.active 不在（画布中途消失但弹层壳还在时仍要关）
  const overlayGone = async () => {
    const snap = await deps.snapshot()
    return locateResumeCanvas(snap) === null && !resumeDialogVisible(snap)
  }
  if (await overlayGone()) return
  const close = async (): Promise<'closed' | 'open' | 'no-button'> => {
    const snap = await deps.snapshot()
    if (locateResumeCanvas(snap) === null && !resumeDialogVisible(snap)) return 'closed'
    const doc = snap.documents[0]
    if (!doc?.nodes.attributes) throw new ChatReadError('DOMSnapshot 缺少主文档，无法定位简历浮层关闭按钮')
    const ctx = buildCtx(snap, doc)
    const buttons = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'close-btn')
      && subtreeHasClass(ctx, n, 'new-resume-online-main-ui')
      && subtreeHasClass(ctx, n, 'dialog-wrap active')
      && !withinAccountRegion(ctx, n) && hasBounds(ctx, n) && isVisible(ctx, n))
    if (buttons.length !== 1) return 'no-button'
    const bounds = boundsOf(ctx, buttons[0]!)!
    const point = {
      x: bounds[0] + bounds[2] / 2 - (doc.scrollOffsetX ?? 0),
      y: bounds[1] + bounds[3] / 2 - (doc.scrollOffsetY ?? 0),
    }
    // 豁免 assertSafeClickPoint：归属已按浮层类名校验（见函数头注释 P1-1）
    await deps.click(point, viewportOf(snap))
    await sleep(OVERLAY_CLOSE_DELAY)
    return locateResumeCanvas(await deps.snapshot()) === null ? 'closed' : 'open'
  }
  if (await close() === 'closed') return
  // close-btn 缺失或点击后浮层仍在：按一次 Esc 兜底再确认
  await deps.pressEscape()
  await sleep(OVERLAY_CLOSE_DELAY)
  if (await overlayGone()) return
  throw new CodedOperationError('UI_CHANGED', '在线简历浮层关闭失败（点击 close-btn 与 Esc 后画布仍存在）：请人工关闭浮层后重试')
}

/** 节点自身或祖先链上有 class 含 token 的节点（close-btn 的归属校验用）。 */
function subtreeHasClass(ctx: DocCtx, nodeIndex: number, token: string): boolean {
  const parts = token.split(/\s+/)
  let current: number | undefined = nodeIndex
  for (let i = 0; current !== undefined && i < 10000; i++) {
    const cls = ctx.classes.get(current) ?? ''
    if (parts.every((part) => cls.split(/\s+/).includes(part))) return true
    const next: number | undefined = ctx.parents?.get(current)
    if (next === current) break
    current = next
  }
  return false
}
