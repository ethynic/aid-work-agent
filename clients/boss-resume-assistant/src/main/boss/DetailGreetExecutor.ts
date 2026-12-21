/**
 * 详情页打招呼执行器（boss_greet_detail / boss_open_detail / boss_close_detail 三件套共用，
 * 2026-09-28，docs/plans/desktop-automation/plan-boss-detail-greet.md）。
 *
 * 真机探查结论（2026-09-28 两轮实证，attach 9222 推荐牛人页）：
 * - 详情弹层：canvas（locateResumeCanvas 可命中），canvas 右侧操作列为纯 DOM：
 *   收藏 / 举报 / 不合适 一行，「打招呼」按钮在其正下方；与列表同 document。
 * - 列表页卡片「打招呼」与详情按钮横向区带交叉，纯几何（x/y）区分不可靠
 *   （第一行列表按钮与详情按钮 cy 仅差 13px）。**可靠区分 = DOM 结构**：
 *   用 LCA(收藏,举报,不合适) 得操作列容器，再 isDescendantOf 判定哪个「打招呼」在容器内；
 *   容器外的命中一律视为列表诱饵。
 * - 开详情后验使用右侧操作按钮与“经历概览”；姓名可能只在canvas内，不作打开成功的DOM靶点。
 * - 关闭优先使用详情自属×，缺少唯一可见控件时沿用业务Escape；招呼后按钮翻转为「继续沟通」。
 *
 * 安全设计（fail-loud，绝不盲点）：
 * - 打招呼前确认详情归属：实际画布文档顶部目标姓名唯一；姓名仅在canvas时，本调用清残留后
 *   唯一点原姓名卡片重开并核验完整详情；操作列容器内按钮状态二选一恰好 1 个。
 *  任一不满足立即抛 DetailGreetError，零点击。
 * - 点击后轮询按钮翻转「继续沟通」，仍可点 → EXECUTION_UNKNOWN 语义（不要重试），绝不重点。
 * - 已是「继续沟通」→ 幂等返回（不点击，正常关闭详情）。
 * - 坐标全部 DOM 锚定动态计算（bounds 中心 + owner 偏移 − 滚动偏移），无绝对像素。
 */
import {
  type DomSnapshot,
  type ClickPoint,
  accumulateOwnerOffset,
  boundsCenter,
  findNodesByString,
  indexedValues,
  isDescendantOf,
  lowestCommonAncestor,
  parentMapOf,
  classOf,
} from './domSnapshot.js'
import { GREET_TEXT, CONTINUE_TEXT, pairCardNameWithPoint, findButtonsByExactText } from './cardName.js'
import { viewportOf } from './FilterSetter.js'
import { locateResumeCanvas, resumeCanvasOf } from './ResumeReader.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'
import { ICON_CLOSE_HINT } from './OverlayInspector.js'
import { CancelledError } from '../operations/types.js'
import { PagePostconditionError } from '../operations/pageOperation.js'
import { excludedRecommendationName, inspectRecommendationResults, type RecommendationStopReason } from './RecommendationResultBoundary.js'
import { WinClickError } from '../input/WinMouseClicker.js'
import { BusinessOperationState } from './BusinessOperationState.js'
import { loadedCandidates, candidateButtonVisible, candidateScrollEvent, frameViewport, candidateReference, resolveCandidateReference, rootHtmlScale, skippedByCardFilter, type CardFilters } from './LoadedCandidateNavigation.js'

type OpenDetailOptions = CardFilters & { name: string; onSearchProgress?: (screens: number) => void }
type OpenDetailOutcome = { name: string; opened?: false; stopReason?: RecommendationStopReason; skippedBy?: 'age' | 'activity' }

export class DetailGreetError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'DetailGreetError'
  }
}

export class DetailOpenPostconditionError extends DetailGreetError {
  constructor(message: string) { super(message); this.name = 'DetailOpenPostconditionError' }
}

export interface DetailOpenVerification {
  status: 'met' | 'unmet' | 'inconclusive'
  evidence: string[]
}

export interface DetailOpenExecution {
  attemptsUsed: number
  ordinaryRetriesUsed: number
  inputStatus: 'not_started' | 'attempted' | 'unknown'
  stage: 'prepared' | 'input' | 'postcheck'
  verification: DetailOpenVerification
}

export interface DetailGreetCheckpoint { target?: import('./LoadedCandidateNavigation.js').GreetingTarget; attempted?: boolean; confirmed?: boolean; candidateRef?: string }

export interface DetailGreetDeps {
  checkpoint?: DetailGreetCheckpoint
  previousExecution?: DetailOpenExecution
  state?: BusinessOperationState
  /** 采集 fresh DOMSnapshot（每次定位/校验前重新采集，禁止复用旧坐标） */
  snapshot(): Promise<DomSnapshot>
  /** Win32 真实鼠标点击（viewport 为页面截图尺寸，device px）。写动作按钮/点卡片开详情专用 */
  click(point: ClickPoint, viewport: { width: number; height: number }): Promise<void>
  /** CDP dispatchKey Escape（关闭简历详情弹层） */
  pressEscape(): Promise<void>
  /** CDP mouseWheel（CSS px，支持双向）。open_detail 滚动找人用；缺省时当前屏找不到即 fail-loud */
  scroll?(x: number, y: number, deltaY: number): Promise<void>
  /** 协作式取消信号：各阶段入口/轮询中检查，触发即抛 CancelledError */
  signal?: AbortSignal
  /** 可注入 sleep（测试） */
  sleep?(ms: number): Promise<void>
  /** 性能埋点（可选，operation 层注入 perf.time 同款：step 名 detail:xxx） */
  step?<T>(name: string, fn: () => Promise<T>): Promise<T>
}

/** greet 结果 */
export interface DetailGreetOutcome {
  /** 是否真实点击了「打招呼」（already/dry-run 均为 false） */
  greeted: boolean
  /** 已打过招呼（详情按钮已是「继续沟通」）：未点击，幂等 */
  already?: boolean
  /** dry-run：未点击打招呼，必要时重开详情确认归属，详情保持打开 */
  dryRun?: boolean
  /** dry-run 定位到的「打招呼」按钮点击点（视口 device px） */
  point?: ClickPoint
  stopReason?: RecommendationStopReason
}

/** 操作列容器定位结果（document + 容器节点 + 容器 bounds 供几何回退） */
export interface ActionBar {
  documentIndex: number
  containerIndex: number
  /** 容器节点的文档绝对 bounds；容器无 layout bounds 时为 null */
  containerBounds: [number, number, number, number] | null
}

/** 详情头部姓名校验区高度（device px）：canvas 顶区内精确匹配预期姓名
 *  （真机探查 2026-09-28：候选人姓名 DOM 文本在 canvas 顶部 y≈canvas.y+89） */
const DETAIL_NAME_REGION_HEIGHT = 300

/** 点击「打招呼」后按钮翻转轮询：间隔与轮数（真机：按钮原地翻转「继续沟通」，秒级内完成） */
const FLIP_POLL_INTERVAL = 800
const FLIP_POLL_ROUNDS = 3

/** 关闭输入后轮询 canvas 消失（与 ResumeBatchReader CLOSE_* 同源，总超时 5s） */
const CLOSE_POLL_INTERVAL = 500
const CLOSE_POLL_TIMEOUT = 5000

/** 点卡片后轮询 canvas 出现（与 ResumeBatchReader OPEN_* 同源，总超时 5s） */
const OPEN_POLL_INTERVAL = 500
const OPEN_POLL_TIMEOUT = 5000
/** 无画布时第 N 次等待后fresh重试一次（共享唯一普通重试预算）。 */
const OPEN_RECLICK_AT_INDEX = 5

/** open_detail 滚动找人：单屏滚动距离与滚动上限屏数（与 GreetExecutor 定向模式同源） */
const SCROLL_DELTA = 800
const MAX_SCROLL_ROUNDS = 30

/** 付费墙弹层特征文案（与 GreetExecutor 同源：点「打招呼」后弹「该职位无开聊权益」购买弹层） */
const PAYWALL_MARKERS = ['该职位无开聊权益', '商品价格', '扫码支付']

/** 可见文本命中：节点 + 所在文档 + 视口坐标中心（device px）+ 文档绝对 bounds */
interface TextHit {
  documentIndex: number
  nodeIndex: number
  point: ClickPoint
  bounds: [number, number, number, number]
}

/**
 * 全文档找 trim 后精确等于 exact 的可见文本节点（w/h>0 且视口内）。
 * 同文案在 strings 表可能有多个下标（坑修复 2026-08-27），全部遍历。
 */
function findVisibleTexts(snap: DomSnapshot, exact: string): TextHit[] {
  const viewport = viewportOf(snap)
  const hits: TextHit[] = []
  snap.strings.forEach((s, stringIndex) => {
    if (s.trim() !== exact) return
    snap.documents.forEach((document, documentIndex) => {
      let offset: { x: number; y: number }
      try {
        offset = accumulateOwnerOffset(snap, documentIndex)
      } catch {
        return // 隐藏 iframe owner 无可见 bounds（后台标签页），跳过
      }
      for (const { nodeIndex, bounds } of findNodesByString(document, stringIndex)) {
        if (bounds[2] <= 0 || bounds[3] <= 0) continue
        // bounds 是文档绝对坐标（滚动后不变），屏幕坐标 = owner 偏移 + bounds 中心 − 文档滚动偏移
        const c = boundsCenter(bounds)
        const x = offset.x + c.x - (document.scrollOffsetX ?? 0)
        const y = offset.y + c.y - (document.scrollOffsetY ?? 0)
        if (x < 0 || y < 0 || x > viewport.width || y > viewport.height) continue
        hits.push({ documentIndex, nodeIndex, point: { x, y }, bounds })
      }
    })
  })
  return hits
}

/** 列表滚动位置：打招呼按钮所在文档的 scrollOffsetY；无按钮时取各文档最大值（列表是唯一滚动文档）。
 *  复制自 GreetExecutor（模块私有函数，语义原样）：boss_open_detail 滚动找人共用同一到底判定，
 *  不改动 GreetExecutor 既有行为。 */
function scrollOffsetOf(snap: DomSnapshot): number {
  const greetIndex = snap.strings.findIndex((s) => s.trim() === GREET_TEXT)
  if (greetIndex >= 0) {
    for (const document of snap.documents) {
      if (findNodesByString(document, greetIndex).length > 0) return document.scrollOffsetY ?? 0
    }
  }
  return Math.max(0, ...snap.documents.map((d) => d.scrollOffsetY ?? 0))
}

/** 当前屏可见候选人姓名清单（open_detail 找不到人时 fail-loud 报错用，帮用户/云端定位现场） */
function visibleNamesOf(snap: DomSnapshot): string {
  const viewport = viewportOf(snap)
  const names = new Set<string>()
  for (const btn of findButtonsByExactText(snap, GREET_TEXT)) {
    const { name } = pairCardNameWithPoint(snap, btn, viewport)
    if (name) names.add(name)
  }
  return names.size > 0 ? [...names].join('、') : '（当前屏无可识别的候选人姓名）'
}

export class DetailGreetExecutor {
  readonly state: BusinessOperationState
  private readonly sleep: (ms: number) => Promise<void>
  private readonly step: <T>(name: string, fn: () => Promise<T>) => Promise<T>
  private openExecution: DetailOpenExecution = { attemptsUsed: 0, ordinaryRetriesUsed: 0, inputStatus: 'not_started', stage: 'prepared', verification: { status: 'inconclusive', evidence: ['尚未开始打开详情'] } }
  private clickedName?: string
  private residualCleared = false
  private rebuildingIdentity = false

  get openDetailExecution(): DetailOpenExecution { return structuredClone(this.openExecution) }

  constructor(private readonly deps: DetailGreetDeps) {
    this.state = deps.state ?? new BusinessOperationState()
    this.sleep = deps.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)))
    this.step = deps.step ?? ((_name, fn) => fn())
  }

  /** 打开状态只读详情结构；canvas内姓名无法由DOM读取，不作为此步骤的后态。 */
  static detailReady(snap: DomSnapshot): boolean {
    const canvas = locateResumeCanvas(snap)
    if (!canvas) return false
    try {
      const bar = DetailGreetExecutor.locateActionBar(snap)
      DetailGreetExecutor.locateGreetState(snap, bar)
      return findVisibleTexts(snap, '经历概览').filter(
        (hit) => hit.documentIndex === bar.documentIndex && hit.point.x >= canvas.x + canvas.w,
      ).length === 1
    } catch (error) {
      if (error instanceof DetailGreetError) return false
      throw error
    }
  }

  /**
   * 定位详情操作列容器：「收藏/举报/不合适」三个文本的可见命中里，同 document ≥2 个 →
   * 该 document 内这些节点的 LCA 只是**图标行容器**；真机 DOM 链实证（2026-09-28）：
   * 「打招呼」按钮挂在图标行的**兄弟子树**（LCA(三图标)=4283，其父 4282 同时包含
   * 4283 与按钮 4306）——直接用 LCA 会把真按钮排除（容器内 0 命中）。故上爬一层到
   * LCA 的父节点作为操作列容器（同时包住图标行与按钮两个子树），并加宽度守卫
   * （操作列是 canvas 右侧窄列，爬过头说明结构异常）。
   * 0 个候选文档 / 多个候选文档 / LCA 计算失败 / 容器宽度越界 → DetailGreetError
   * （fail-loud，绝不盲点）。
   * 静态方法：boss_open_detail 打开校验与 greet 共用同一容器消歧规则。
   */
  static locateActionBar(snap: DomSnapshot): ActionBar {
    const barTexts = ['收藏', '举报', '不合适']
    const byDoc = new Map<number, number[]>()
    for (const text of barTexts) {
      for (const hit of findVisibleTexts(snap, text)) {
        const list = byDoc.get(hit.documentIndex) ?? []
        list.push(hit.nodeIndex)
        byDoc.set(hit.documentIndex, list)
      }
    }
    const candidates = [...byDoc.entries()].filter(([, nodes]) => nodes.length >= 2)
    if (candidates.length === 0) {
      throw new DetailGreetError(
        // 注意措辞：不得出现「未打开」等 POST_WRITE_VERIFY_MARKERS 子串——本错误在 greet 点击前
        // 抛出时必须是前置失败（errorMapping → UI_CHANGED），不能被误判 EXECUTION_UNKNOWN
        // （写动作已发出的假象）；点击后的翻转轮询定位失败由轮询兜底统一按 unknown 报
        '详情操作列未定位到：页面可见文本中「收藏/举报/不合适」同文档命中不足 2 个' +
          '（详情可能尚未渲染完成、已被关闭或页面结构已变化），请人工查看页面',
      )
    }
    if (candidates.length > 1) {
      throw new DetailGreetError(
        `详情操作列未定位到：「收藏/举报/不合适」在 ${candidates.length} 个文档中各有 ≥2 命中，无法唯一确定操作列，请人工查看页面`,
      )
    }
    const [documentIndex, nodes] = candidates[0]!
    const document = snap.documents[documentIndex]!
    const trioLca = lowestCommonAncestor(document, nodes)
    if (trioLca === null) {
      throw new DetailGreetError(
        '详情操作列未定位到：操作列节点最近公共祖先计算失败（快照缺 parentIndex 或节点不在树内），请人工查看页面',
      )
    }
    // 上爬一层：LCA(三图标)=图标行容器，按钮在其兄弟子树（见方法注释真机 DOM 链证据）；
    // 父节点不存在或已是根（0）时保持 LCA 不爬（极端结构，locateGreetState 自会 0 命中 fail-loud）
    let containerIndex = trioLca
    const parentOfLca = parentMapOf(document)?.get(trioLca)
    if (parentOfLca !== undefined && parentOfLca > 0) {
      containerIndex = parentOfLca
    }
    // 容器 bounds（locateGreetState 结构未知时的几何回退用；元素节点通常有 bounds，缺失为 null）
    let containerBounds: [number, number, number, number] | null = null
    const layoutIndex = document.layout.nodeIndex.indexOf(containerIndex)
    if (layoutIndex >= 0) {
      const b = document.layout.bounds[layoutIndex]
      if (b && b.length === 4) containerBounds = [b[0]!, b[1]!, b[2]!, b[3]!]
    }
    // 操作列上限按 CSS 尺寸判断；比例不可靠时沿用设备像素上限。定位与点击保留原始 bounds。
    const scale = rootHtmlScale(snap)
    if (containerBounds && (containerBounds[2] / (scale?.sx ?? 1) > 500 || containerBounds[3] / (scale?.sy ?? 1) > 600
      || (scale && containerBounds[2] >= scale.vp.width && containerBounds[3] >= scale.vp.height))) {
      throw new DetailGreetError(
        `详情操作列未定位到：容器几何异常（${Math.round(containerBounds[2])}x${Math.round(containerBounds[3])}，` +
          '操作列应为 canvas 右侧窄列），页面结构可能已变化，请人工查看页面',
      )
    }
    return { documentIndex, containerIndex, containerBounds }
  }

  /**
   * 定位操作列容器内的打招呼按钮状态（静态方法，open/greet 校验共用）：
   * 容器内（isDescendantOf===true；null 回退纯几何——中心点落在容器 bounds 内）找
   * 「打招呼」（GREET_TEXT 精确）与「继续沟通」（CONTINUE_TEXT 精确）。**容器外命中一律视为
   * 列表诱饵，不计入**（真机探查：列表按钮与详情按钮纯几何不可区分，必须结构级消歧）。
   * - 恰好 1 个 打招呼 且 0 个 继续沟通 → 可点，返回点击点；
   * - 0 个打招呼且恰好 1 个继续沟通 → {alreadyGreeted:true}；
   * - 其他（多命中/零命中）→ DetailGreetError，绝不盲点。
   */
  static locateGreetState(snap: DomSnapshot, bar: ActionBar): { alreadyGreeted: boolean; point?: ClickPoint } {
    const document = snap.documents[bar.documentIndex]!
    const inside = (hit: TextHit): boolean => {
      const structural = isDescendantOf(document, hit.nodeIndex, bar.containerIndex)
      if (structural !== null) return structural
      // 结构未知（缺 parentIndex 时 LCA 已失败，正常到不了这里；防御性几何回退）：
      // 文档绝对坐标下中心点落在容器 bounds 内视为容器内
      if (!bar.containerBounds) return false
      const c = boundsCenter(hit.bounds)
      const r = bar.containerBounds
      return c.x >= r[0] && c.x <= r[0] + r[2] && c.y >= r[1] && c.y <= r[1] + r[3]
    }
    const greets = findVisibleTexts(snap, GREET_TEXT).filter(
      (h) => h.documentIndex === bar.documentIndex && inside(h),
    )
    const continues = findVisibleTexts(snap, CONTINUE_TEXT).filter(
      (h) => h.documentIndex === bar.documentIndex && inside(h),
    )
    if (greets.length === 1 && continues.length === 0) {
      return { alreadyGreeted: false, point: greets[0]!.point }
    }
    if (greets.length === 0 && continues.length === 1) {
      return { alreadyGreeted: true }
    }
    throw new DetailGreetError(
      `详情操作列内打招呼按钮状态不明确：「打招呼」${greets.length} 个、「继续沟通」${continues.length} 个` +
        '（预期二选一恰好 1 个；操作列容器外的列表按钮不计入），已停止，请人工查看页面',
    )
  }

  /**
   * 详情发送沿用的姓名校验（打开状态不调用此方法）：locateResumeCanvas 必须命中
   * （否则 fail-loud「详情未打开」）；canvas 顶部区（y∈[canvas.y, canvas.y+300]，x∈canvas 列）
   * 内找与 name 精确相等的可见文本节点，必须恰好 1 个；找不到 → 防打错人 fail-loud。
   */
  private static detailNameHits(snap: DomSnapshot, name: string): TextHit[] {
    const canvas = locateResumeCanvas(snap)
    if (!canvas) {
      throw new DetailGreetError(
        '详情未打开：页面未找到简历详情画布（大尺寸 CANVAS），请先执行 boss_open_detail 打开候选人详情',
      )
    }
    // Reuse the existing canvas locator to identify its owning document. A background list in
    // another iframe may overlap the canvas on screen and is never a detail identity source.
    const owners = snap.documents.flatMap((document, documentIndex) => {
      if (!indexedValues(document.nodes.nodeName ?? [], 'nodeName').some(([, si]) => snap.strings[si] === 'CANVAS')) return []
      const isolated = { ...snap, documents: snap.documents.map((doc, di) => di === documentIndex ? doc : { ...doc, nodes: { ...doc.nodes, nodeName: [] } }) }
      const rect = locateResumeCanvas(isolated)
      return rect && rect.x === canvas.x && rect.y === canvas.y && rect.w === canvas.w && rect.h === canvas.h ? [documentIndex] : []
    })
    if (owners.length !== 1) throw new DetailGreetError('详情画布所属文档不唯一，无法确认详情身份，已停止')
    const documentIndex = owners[0]!
    return findVisibleTexts(snap, name.trim()).filter(
      (h) =>
        h.documentIndex === documentIndex &&
        h.point.x >= canvas.x &&
        h.point.x <= canvas.x + canvas.w &&
        h.point.y >= canvas.y &&
        h.point.y <= canvas.y + DETAIL_NAME_REGION_HEIGHT,
    )
  }

  static verifyDetailName(snap: DomSnapshot, name: string): void {
    const hits = DetailGreetExecutor.detailNameHits(snap, name)
    if (hits.length === 1) return
    if (hits.length === 0) {
      throw new DetailGreetError(
        `详情页候选人姓名与预期不符（预期 ${name.trim()}），拒绝打招呼——防打错人：` +
          '详情画布顶部区未找到该姓名文本，请人工确认当前打开的是预期候选人的简历',
      )
    }
    throw new DetailGreetError(
      `详情页候选人姓名校验歧义：画布顶部区命中 ${hits.length} 个「${name.trim()}」（预期恰好 1 个），已停止，请人工查看页面`,
    )
  }

  /**
   * 在当前打开的简历详情页点「打招呼」：
   * snapshot → 可信详情姓名或本调用原卡片重开因果 → locateActionBar + locateGreetState（容器消歧）→
   * Win32 click → 轮询按钮翻转「继续沟通」→ 关闭详情并确认。
   * - alreadyGreeted → {greeted:false, already:true}（不点击，正常关闭，幂等）；
   * - dryRun → {greeted:false, dryRun:true, point}（不点击打招呼，详情保持打开）；
   * - 点击后未翻转 → DetailGreetError（unknown，不要重试）；关不掉详情 → DetailGreetError。
   */
  async greet(opts: { name: string; dryRun?: boolean }): Promise<DetailGreetOutcome> {
    if (this.deps.signal?.aborted) throw new CancelledError('已取消：详情页打招呼尚未开始')
    if (this.state.businessEffect.status === 'unknown' && !this.deps.checkpoint) throw new DetailGreetError('上次详情打招呼结果未知，禁止重新打开或再次发送')
    const name = opts.name.trim()
    const checkpoint = this.deps.checkpoint ?? {}
    let snap = await this.deps.snapshot()
    if (checkpoint.attempted) {
      await this.sleep(1500)
      snap = await this.deps.snapshot()
      const card = checkpoint.candidateRef ? resolveCandidateReference(snap, name, checkpoint.candidateRef) : null
      if (!checkpoint.confirmed && checkpoint.candidateRef && (!card || card.excluded)) throw new DetailGreetError('恢复后原候选人身份、账号或职位不匹配，发送结果未知')
      let detailState: ReturnType<typeof DetailGreetExecutor.locateGreetState> | undefined
      if (!checkpoint.candidateRef && locateResumeCanvas(snap)) {
        DetailGreetExecutor.verifyDetailName(snap, name)
        detailState = DetailGreetExecutor.locateGreetState(snap, DetailGreetExecutor.locateActionBar(snap))
      }
      if (!checkpoint.confirmed && (card?.buttonText === CONTINUE_TEXT || detailState?.alreadyGreeted)) {
        this.state.confirmed({ name, greeted: true, ...(checkpoint.target ? { boss_target: checkpoint.target } : {}) }, '恢复后原候选人已明确翻转为继续沟通')
        checkpoint.confirmed = true
      }
      if (checkpoint.confirmed) {
        if (locateResumeCanvas(snap)) {
          if (!card) DetailGreetExecutor.verifyDetailName(snap, name)
          await this.step('detail:close', () => this.closeDetailAfterGreet())
        }
        return { greeted: true }
      }
      if (card?.buttonText !== GREET_TEXT && detailState?.alreadyGreeted !== false) throw new DetailGreetError('恢复后原详情状态无法确认，发送结果仍未知')
      this.state.notSubmitted('fresh原候选身份仍为可打招呼状态，当前目标尚未发送')
    }
    const excluded = excludedRecommendationName(snap, name)
    if (excluded) return { greeted: false, stopReason: excluded }
    const nameHits = DetailGreetExecutor.detailNameHits(snap, name)
    if (nameHits.length > 1) DetailGreetExecutor.verifyDetailName(snap, name)
    if (nameHits.length === 0) {
      // Canvas text is not a DOM identity. Establish this call's target by reopening the unique
      // original card instead of trusting a name in the background list or guessing other text.
      this.rebuildingIdentity = true
      try {
        const opened = await this.openDetail({ name })
        if (opened.stopReason) return { greeted: false, stopReason: opened.stopReason }
        const verified = await this.verifyOpenDetail()
        if (verified.status !== 'met') throw new PagePostconditionError('重新打开原候选人详情后无法确认完整后态，未打招呼', verified)
        snap = await this.deps.snapshot()
        if (!DetailGreetExecutor.detailReady(snap)) throw new PagePostconditionError('原候选人详情准备后已变化，未打招呼', {
          status: 'inconclusive', evidence: ['本次原目标打开成功后fresh完整详情不再可确认'] })
        if (DetailGreetExecutor.detailNameHits(snap, name).length > 1) DetailGreetExecutor.verifyDetailName(snap, name)
        this.state.execution.stage = 'postcheck'
        this.state.execution.verification = verified
      } catch (error) {
        if (error instanceof DetailOpenPostconditionError) throw new PagePostconditionError(error.message, this.openExecution.verification)
        throw error
      } finally { this.rebuildingIdentity = false }
    }
    const bar = DetailGreetExecutor.locateActionBar(snap)
    const state = DetailGreetExecutor.locateGreetState(snap, bar)
    if (state.alreadyGreeted) {
      // 幂等：按钮已是「继续沟通」，不点击，直接关闭详情
      await this.step('detail:close', () => this.closeDetailAfterGreet())
      if (checkpoint.attempted) {
        if (!checkpoint.confirmed) this.state.confirmed({ name, greeted: true, ...(checkpoint.target ? { boss_target: checkpoint.target } : {}) }, '恢复后原详情操作列明确翻转为继续沟通')
        checkpoint.confirmed = true
        return { greeted: true }
      }
      return { greeted: false, already: true }
    }
    if (opts.dryRun) {
      this.state.execution.verification = { status: 'met', evidence: ['原目标详情归属已确认，右侧唯一打招呼按钮已定位，未点击打招呼'] }
      return { greeted: false, dryRun: true, point: state.point }
    }
    const cards = loadedCandidates(snap).filter(c => c.name === name && !c.excluded)
    if (cards.length === 1) checkpoint.candidateRef ??= candidateReference(cards[0]!) ?? undefined
    if (cards.length === 1) checkpoint.target = cards[0]?.greetingTarget
    checkpoint.attempted = true
    await this.state.input(() => this.deps.click(state.point!, viewportOf(snap)), true)
    // 点击后校验：轮询按钮翻转为「继续沟通」（与列表按钮同状态机）
    let flipped = false
    for (let i = 0; i < FLIP_POLL_ROUNDS; i++) {
      if (this.deps.signal?.aborted) {
        throw new CancelledError('已取消：点击「打招呼」后翻转校验阶段中止（点击是否生效未知，请人工查看页面）')
      }
      await this.sleep(FLIP_POLL_INTERVAL)
      const after = await this.step('detail:flip-poll', () => this.deps.snapshot())
      if (PAYWALL_MARKERS.some((m) => after.strings.some((s) => s.includes(m)))) {
        throw new DetailGreetError(
          '打招呼触发付费墙：当前职位无开聊权益（BOSS 弹出购买弹层），已停止。请关闭弹层并切换到有开聊权益的职位后重试',
        )
      }
      try {
        // 点击已发出：单轮定位失败/状态歧义（弹层重绘、按钮过渡态、详情被人工关闭）不定论，
        // 继续轮询；全部轮询完仍无翻转证据 → 统一按 unknown 报（下方 throw），绝不据此重点
        const afterState = DetailGreetExecutor.locateGreetState(after, DetailGreetExecutor.locateActionBar(after))
        if (afterState.alreadyGreeted) {
          flipped = true
          break
        }
      } catch (err) {
        if (!(err instanceof DetailGreetError)) throw err
      }
    }
    if (!flipped) {
      this.state.unconfirmed('当前详情操作列尚无继续沟通肯定证据，发送结果未知')
      throw new DetailGreetError(
        `点击「打招呼」后按钮未翻转为「继续沟通」（轮询 ${FLIP_POLL_ROUNDS} 次未取得翻转证据）：` +
          '打招呼可能未生效（unknown，不要重试），请人工查看页面',
      )
    }
    this.state.confirmed({ name, greeted: true, ...(checkpoint.target ? { boss_target: checkpoint.target } : {}) }, '当前详情操作列明确翻转为继续沟通')
    checkpoint.confirmed = true
    await this.step('detail:close', () => this.closeDetailAfterGreet())
    return { greeted: true }
  }

  /**
   * 关闭当前打开的简历详情弹层（boss_close_detail 用，也供筛选流程清理）：
   * 详情本来就没开 → 幂等成功返回 {wasOpen:false}；优先自属×，缺少唯一控件时沿用Escape，轮询canvas消失。
   */
  async close(): Promise<{ wasOpen: boolean }> {
    if (this.deps.signal?.aborted) throw new CancelledError('已取消：关闭简历详情尚未开始')
    const snap = await this.deps.snapshot()
    if (!locateResumeCanvas(snap)) return { wasOpen: false }
    const closed = await this.step('detail:close', () => this.tryCloseDetail(snap))
    if (!closed) {
      throw new PagePostconditionError('关闭操作后当前简历详情画布仍存在', {
        status: 'unmet', evidence: ['关闭操作正常返回，轮询期间仍检出原简历画布'],
      })
    }
    return { wasOpen: true }
  }

  /** Only the resume component owning both the original canvas and its action bar may supply its close control. */
  static locateDetailClose(snap: DomSnapshot): ClickPoint | null {
    const canvas = resumeCanvasOf(snap)
    if (!canvas) return null
    let bar: ActionBar
    try { bar = DetailGreetExecutor.locateActionBar(snap) } catch { return null }
    let di = canvas.di, ni = canvas.ni
    const visited = new Set<number>()
    while (di !== bar.documentIndex) {
      if (visited.has(di)) return null
      visited.add(di)
      const owners = snap.documents.flatMap((document, documentIndex) => indexedValues(document.nodes.contentDocumentIndex, 'contentDocumentIndex')
        .filter(([, child]) => child === di).map(([node]) => ({ di: documentIndex, ni: node })))
      if (owners.length !== 1) return null
      di = owners[0]!.di; ni = owners[0]!.ni
    }
    const document = snap.documents[di]!, parents = parentMapOf(document)
    let container: number | undefined = lowestCommonAncestor(document, [ni, bar.containerIndex]) ?? undefined
    const ancestors = new Set<number>()
    while (container !== undefined && !ancestors.has(container)) {
      ancestors.add(container)
      if ((classOf(snap, di, container) ?? '').split(/\s+/).includes('lib-standard-resume')) break
      container = parents?.get(container)
    }
    if (container === undefined || !(classOf(snap, di, container) ?? '').split(/\s+/).includes('lib-standard-resume')) return null
    let offset: { x: number; y: number }, clip: ReturnType<typeof frameViewport>
    try { offset = accumulateOwnerOffset(snap, di); clip = frameViewport(snap, di) } catch { return null }
    const points: ClickPoint[] = []
    for (let i = 0; i < document.layout.nodeIndex.length; i++) {
      const node = document.layout.nodeIndex[i]!, bounds = document.layout.bounds[i]
      if (parents?.get(node) !== container || !ICON_CLOSE_HINT.test(classOf(snap, di, node) ?? '') || !snapshotNodeVisible(snap, di, node)) continue
      if (!bounds || bounds.length !== 4 || !bounds.every(Number.isFinite) || bounds[2]! <= 0 || bounds[3]! <= 0) continue
      const center = boundsCenter(bounds as [number, number, number, number])
      const point = { x: center.x + offset.x - (document.scrollOffsetX ?? 0), y: center.y + offset.y - (document.scrollOffsetY ?? 0) }
      if (point.x < clip.left || point.y < clip.top || point.x >= clip.right || point.y >= clip.bottom) continue
      points.push(point)
    }
    return points.length === 1 ? points[0]! : null
  }

  /**
   * 推荐牛人页按姓名打开候选人简历详情（boss_open_detail 用）：
   * fresh snapshot → findButtonsByExactText + pairCardNameWithPoint 找姓名精确匹配的卡片 →
   * Win32 点姓名节点中心（ResumeBatchReader 同源：BOSS SDK 拦截 CDP 合成点击）→
   * 每次输入后轮询画布与右侧详情锚点；共享一次普通重试，已存在画布时必须先关闭残留。
   * 当前屏没有目标时滚动加载继续找（GreetExecutor 定向模式同源：30 屏上限 + 到底判定）；
   * 找不到人 fail-loud 并列出当前屏可见姓名。入口先关闭残留详情弹层（ResumeBatchReader 同源防错配）。
   * 成功后详情保持打开（供 boss_resume_detail 读取），本方法不读取不关闭。
   */
  async openDetail(opts: OpenDetailOptions): Promise<OpenDetailOutcome> {
    this.openExecution = { attemptsUsed: this.deps.previousExecution?.attemptsUsed ?? 0, ordinaryRetriesUsed: this.deps.previousExecution?.ordinaryRetriesUsed ?? 0, inputStatus: 'not_started', stage: 'prepared', verification: { status: 'inconclusive', evidence: ['尚未点击目标卡片'] } }
    this.clickedName = undefined
    this.residualCleared = false
    try { return await this.openDetailImpl(opts) } catch (error) {
      if (!(error instanceof DetailOpenPostconditionError)) this.openExecution.verification = { status: 'inconclusive', evidence: ['打开详情流程未取得确定后验；直接错误保持原样，不自动重放输入'] }
      throw error
    }
  }

  private async openDetailImpl(opts: OpenDetailOptions): Promise<OpenDetailOutcome> {
    if (this.deps.signal?.aborted) throw new CancelledError('已取消：打开简历详情尚未开始')
    const target = opts.name.trim()
    // 起点防残留（ResumeBatchReader 同源）：带着已打开的详情弹层点卡片，弹层挡住列表且打开
    // 轮询会立刻命中残留 canvas——可能把别人的简历当成目标打开。先关闭残留，关不掉 fail-loud
    const initial = await this.deps.snapshot()
    const initialState = inspectRecommendationResults(initial)
    if (initialState.stopReason === 'no_matching_candidates' || excludedRecommendationName(initial, target)) return { name: target, opened: false, stopReason: initialState.stopReason ?? 'recommendations_boundary' }
    if (locateResumeCanvas(initial)) {
      const closed = await this.step('detail:close-residual', () => this.tryCloseDetail(initial))
      if (!closed) {
        throw new DetailGreetError('启动前检测到已打开的简历详情弹层，但关闭操作未能关闭原画布，需先恢复详情关闭状态')
      }
    }
    this.residualCleared = true
    let scrollRounds = 0
    let loadedSeekAttempts = 0
    let seekingIdentity: string | undefined
    for (;;) {
      if (this.deps.signal?.aborted) throw new CancelledError('已取消：打开简历详情阶段中止')
      const snap = await this.deps.snapshot()
      if (this.deps.signal?.aborted) throw new CancelledError('已取消：打开简历详情定位阶段中止')
      const resultState = inspectRecommendationResults(snap)
      if (resultState.stopReason === 'no_matching_candidates' || excludedRecommendationName(snap, target)) return { name: target, opened: false, stopReason: resultState.stopReason ?? 'recommendations_boundary' }
      if (locateResumeCanvas(snap)) throw new DetailGreetError('查找目标卡片前出现了新的详情弹层，未向背景卡片输入')
      // Reuse the full loaded-card index before scanning down: the original card may be above us.
      const loaded = loadedCandidates(snap).filter(card => card.name === target && !card.excluded)
      if (loaded.length > 1) throw new DetailGreetError('原候选人卡片姓名不唯一，未点击任何候选人')
      const indexed = loaded[0]
      const identity = indexed ? JSON.stringify([indexed.identityDigest, indexed.cardInfo]) : undefined
      if (seekingIdentity && identity !== seekingIdentity) throw new DetailGreetError('滚动后原候选人卡片已变化，未使用旧坐标打开详情')
      if (indexed?.point && !candidateButtonVisible(indexed)) {
        if (!this.deps.scroll) throw new DetailGreetError('已加载原候选人在视口外，当前没有列表滚动能力')
        if (loadedSeekAttempts >= 3 || indexed.bottom <= indexed.top || indexed.point.x <= indexed.left || indexed.point.x >= indexed.right) {
          throw new DetailGreetError('已加载原候选人无法进入可操作视窗，未使用旧坐标打开详情')
        }
        const delta = indexed.point.y - (indexed.top + indexed.bottom) / 2
        if (!Number.isFinite(delta) || Math.abs(delta) < 1) throw new DetailGreetError('原候选人滚动距离无效，未发送输入')
        const event = candidateScrollEvent(snap, delta)
        const prior = this.openExecution.inputStatus
        this.openExecution.stage = 'input'; this.openExecution.inputStatus = 'unknown'
        try {
          await this.preparationInput(() => this.deps.scroll!(event.x, event.y, event.deltaY))
          this.openExecution.inputStatus = 'attempted'
        } catch (error) {
          if (error instanceof WinClickError && error.exitCode === 2 && !error.message.includes('[BOSS_INPUT_UNKNOWN]')) this.openExecution.inputStatus = prior
          throw error
        }
        seekingIdentity = identity
        loadedSeekAttempts++; scrollRounds++
        opts.onSearchProgress?.(scrollRounds)
        await this.sleep(1200)
        continue // Re-index the original identity and obtain fresh name coordinates before clicking.
      }
      // 当前屏找姓名精确匹配的卡片（cardName 真机锚定配对；配对失败/不同名的按钮一律不点）
      const points = this.targetCardPoints(snap, target)
      if (points.length > 1) throw new DetailGreetError('原候选人卡片姓名不唯一，未点击任何候选人')
      const targetPoint = points[0]?.point
      if (targetPoint) {
        const stopReason = await this.openTargetDetail(target, targetPoint, snap, opts)
        if (stopReason === 'age' || stopReason === 'activity') return { name: target, opened: false, skippedBy: stopReason }
        return stopReason ? { name: target, opened: false, stopReason } : { name: target }
      }
      // 当前屏没有目标 → 滚动加载继续找（滚动/到底判定与 GreetExecutor 定向模式同源）
      if (resultState.stopReason) return { name: target, opened: false, stopReason: resultState.stopReason }
      if (!this.deps.scroll) {
        throw new DetailGreetError(
          `在推荐牛人列表当前屏未找到「${target}」（且未注入滚动能力）：当前屏可见姓名：${visibleNamesOf(snap)}`,
        )
      }
      if (scrollRounds >= MAX_SCROLL_ROUNDS) {
        throw new DetailGreetError(
          `滚动查找 ${MAX_SCROLL_ROUNDS} 屏后仍未找到「${target}」：目标可能不在当前筛选结果中，建议调整筛选或换职位后重试。` +
            `最后可见姓名：${visibleNamesOf(snap)}`,
        )
      }
      for (let attempt = 0; attempt < 2; attempt++) {
        const before = await this.deps.snapshot()
        // 滚动点取实际视口中心（不能硬编码：窗口矮时落点出视口，滚轮不生效会误判到底）
        const vp = viewportOf(before)
        const delta = Math.min(SCROLL_DELTA, Math.floor(vp.height / 2))
        await this.preparationInput(() => this.deps.scroll!(Math.floor(vp.width / 2), Math.floor(vp.height / 2), delta))
        await this.sleep(attempt === 0 ? 1200 : 1800)
        const after = await this.deps.snapshot()
        if (scrollOffsetOf(before) !== scrollOffsetOf(after)) break
        if (attempt === 1) {
          throw new DetailGreetError(
            `已滚动到列表底部仍未找到「${target}」：当前屏可见姓名：${visibleNamesOf(snap)}；目标可能不在当前筛选结果中，建议调整筛选条件后重试`,
          )
        }
      }
      scrollRounds++
      opts.onSearchProgress?.(scrollRounds)
    }
  }

  /** 只读核验须有本次「清除残留→同名卡片点击」因果，不能认领任意已开详情。 */
  async verifyOpenDetail(): Promise<DetailOpenVerification> {
    try { return this.observeOpenDetail(await this.deps.snapshot()) } catch (error) {
      this.openExecution.verification = { status: 'inconclusive', evidence: ['详情只读核验未取得有效快照'] }
      throw error
    }
  }

  private observeOpenDetail(snap: DomSnapshot): DetailOpenVerification {
    const verification: DetailOpenVerification = !this.residualCleared || !this.clickedName
      ? { status: 'inconclusive', evidence: ['没有本次清除残留后点击原目标卡片的证据'] }
      : DetailGreetExecutor.detailReady(snap)
        ? { status: 'met', evidence: [`本次已点击「${this.clickedName}」卡片，画布、右侧操作列与经历概览均已出现`] }
        : { status: 'unmet', evidence: ['本次点击后的完整详情后验未满足（画布、右侧操作列、经历概览）'] }
    this.openExecution.verification = verification
    return structuredClone(verification)
  }

  private async openTargetDetail(target: string, point: ClickPoint, initial: DomSnapshot, filters: CardFilters): Promise<RecommendationStopReason | 'age' | 'activity' | null> {
    let snap = initial
    for (;;) {
      if (this.deps.signal?.aborted) throw new CancelledError('已取消：打开简历详情输入尚未开始')
      if (filters.age || filters.activity) {
        // 首次点击和重试均按本次快照判断，不能沿用滚动前或上次点击前的状态。
        const cards = loadedCandidates(snap).filter(c => !c.excluded && c.name === target)
        const skippedBy = skippedByCardFilter(cards.length === 1 ? cards[0] : undefined, filters)
        if (skippedBy) return skippedBy
      }
      const viewport = viewportOf(snap)
      const priorInputStatus = this.openExecution.inputStatus
      this.openExecution.stage = 'input'
      this.openExecution.attemptsUsed++
      this.openExecution.inputStatus = 'unknown'
      this.clickedName = target
      try { await this.preparationInput(() => this.deps.click(point, viewport)) } catch (error) {
        if (error instanceof WinClickError && error.exitCode === 2 && !error.message.includes('[BOSS_INPUT_UNKNOWN]')) {
          this.openExecution.inputStatus = priorInputStatus
          this.clickedName = undefined
        }
        throw error
      }
      this.openExecution.inputStatus = 'attempted'
      this.openExecution.stage = 'postcheck'
      const rounds = Math.max(1, Math.ceil(OPEN_POLL_TIMEOUT / OPEN_POLL_INTERVAL))
      for (let i = 0; i < rounds; i++) {
        if (i === OPEN_RECLICK_AT_INDEX && this.openExecution.ordinaryRetriesUsed === 0) {
          snap = await this.deps.snapshot()
          if (inspectRecommendationResults(snap).stopReason === 'no_matching_candidates' || excludedRecommendationName(snap, target)) return 'recommendations_boundary'
          if (this.observeOpenDetail(snap).status === 'met') return null
          // 既有无画布2.5秒重击，占用同一普通重试；有画布时先等待右栏完整渲染。
          if (!locateResumeCanvas(snap)) break
        }
        await this.sleep(OPEN_POLL_INTERVAL)
        if (this.deps.signal?.aborted) throw new CancelledError('已取消：等待简历详情打开阶段中止（点击是否生效请人工查看页面）')
        snap = await this.step('detail:open-poll', () => this.deps.snapshot())
        const resultState = inspectRecommendationResults(snap)
        if (resultState.stopReason === 'no_matching_candidates' || excludedRecommendationName(snap, target)) return 'recommendations_boundary'
        if (this.observeOpenDetail(snap).status === 'met') return null
      }
      if (this.openExecution.ordinaryRetriesUsed >= 1 || this.rebuildingIdentity && this.state.execution.ordinaryRetriesUsed >= 1) {
        throw new DetailOpenPostconditionError(`点击「${target}」的卡片后 ${OPEN_POLL_TIMEOUT}ms 内未检出完整简历详情（画布、右侧打招呼/继续沟通及经历概览）；一次普通重试已用尽`)
      }
      // 不能向不完整详情背后的列表输入，先确认残留已消失，再fresh寻找同一目标。
      snap = await this.deps.snapshot()
      if (inspectRecommendationResults(snap).stopReason === 'no_matching_candidates' || excludedRecommendationName(snap, target)) return 'recommendations_boundary'
      if (this.observeOpenDetail(snap).status === 'met') return null
      this.openExecution.stage = 'prepared'
      this.clickedName = undefined
      this.residualCleared = false
      if (locateResumeCanvas(snap) && !await this.step('detail:close-residual', () => this.tryCloseDetail(snap))) {
        throw new DetailGreetError('未检出完整简历详情，且重试前残留简历详情未能关闭，未向背景卡片输入')
      }
      snap = await this.deps.snapshot()
      if (locateResumeCanvas(snap)) throw new DetailGreetError('重试前仍存在详情弹层，未向背景卡片输入')
      this.residualCleared = true
      const resultState = inspectRecommendationResults(snap)
      if (resultState.stopReason === 'no_matching_candidates' || excludedRecommendationName(snap, target)) return 'recommendations_boundary'
      const points = this.targetCardPoints(snap, target)
      if (points.length !== 1) throw new DetailGreetError('重击前原候选人卡片不唯一或不可确认，已停止，禁止使用缓存坐标')
      if (this.rebuildingIdentity && !this.state.retry()) throw new DetailOpenPostconditionError('原候选人详情准备的一次普通重试已用尽')
      this.openExecution.ordinaryRetriesUsed = 1
      point = points[0]!.point!
    }
  }

  private targetCardPoints(snap: DomSnapshot, target: string) {
    return [GREET_TEXT, CONTINUE_TEXT].flatMap((text) => findButtonsByExactText(snap, text))
      .map((button) => pairCardNameWithPoint(snap, button, viewportOf(snap)))
      .filter((candidate) => candidate.name === target && candidate.point)
  }

  private preparationInput<T>(action: () => Promise<T>): Promise<T> {
    return this.rebuildingIdentity ? this.state.input(action) : action()
  }

  /** 打招呼生效后的关闭：失败时报错必须注明打招呼已生效（按钮已翻转），避免被当成打招呼未生效 */
  private async closeDetailAfterGreet(): Promise<void> {
    const closed = await this.tryCloseDetail()
    if (!closed) {
      throw new DetailGreetError(
        '打招呼已生效（按钮已翻转为「继续沟通」），但关闭操作未能关闭简历详情；需恢复页面收尾，不重复打招呼',
      )
    }
  }

  /** One owned close click, or the established business Escape when no unique visible control exists. */
  private async tryCloseDetail(snapshot?: DomSnapshot): Promise<boolean> {
    if (this.deps.signal?.aborted) throw new CancelledError('已取消：关闭简历详情尚未开始')
    const snap = snapshot ?? await this.deps.snapshot()
    if (!locateResumeCanvas(snap)) return true
    const point = DetailGreetExecutor.locateDetailClose(snap)
    await this.preparationInput(() => point ? this.deps.click(point, viewportOf(snap)) : this.deps.pressEscape())
    return this.waitUntilDetailClosed()
  }

  private async waitUntilDetailClosed(): Promise<boolean> {
    const attempts = Math.max(1, Math.ceil(CLOSE_POLL_TIMEOUT / CLOSE_POLL_INTERVAL))
    for (let i = 0; i < attempts; i++) {
      await this.sleep(CLOSE_POLL_INTERVAL)
      if (this.deps.signal?.aborted) throw new CancelledError('已取消：关闭简历详情阶段中止')
      const s = await this.deps.snapshot()
      if (!locateResumeCanvas(s)) return true
    }
    return false
  }
}
