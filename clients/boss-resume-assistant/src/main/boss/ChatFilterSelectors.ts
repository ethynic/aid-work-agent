/**
 * 沟通页顶部下拉选择执行器（牛人主动打招呼 Phase 1，设计 §5.1；真机探查 2026-12-18）：
 * - 左上职位下拉 chat-top-job：收起时标签文本在 dropmenu-label.chat-select-job（「职位名 _ 城市 薪资」
 *   或「全部职位」），展开后根节点带 ui-dropmenu-visible、ui-dropmenu-list 下 LI 项；
 * - 发起方标签下拉：外层 chat-label-more，收起时 ui-dropmenu-label 文本，展开为 UL.more-label 下 LI
 *   （不合适/牛人发起/我发起/道具来源/群聊）。
 *
 * 全部点击走注入的真实鼠标 click（筛选类控件必须 Win32）；定位只用实测稳定语义 class
 * （与 ChatReadExecutor 同例，BOSS 这两处 class 非混淆 hash），并按类名排除右上角账号区
 * top-profile-logout（点一下会跳转个人中心）；任何落点命中「y<110 且 x>视口宽 80%」直接拒绝。
 *
 * fail-loud：标签读不到 / 下拉点开后无面板或无项 / 目标项 0 或多个 / 读回不符都立即抛错，绝不盲点。
 * 已是目标选择时不做任何点击（幂等）。
 */
import type { ClickPoint, DomSnapshot } from './domSnapshot.js'
import { viewportOf } from './FilterSetter.js'
import { CancelledError, CodedOperationError } from '../operations/types.js'
import { PagePostconditionError } from '../operations/pageOperation.js'
import {
  buildCtx,
  boundsOf,
  classContains,
  hasClass,
  isWithin,
  textsInSubtree,
  type DocCtx,
} from './ChatReadExecutor.js'

/** 右上角账号区类名：任何定位按类名排除，任何情况下不得点击 */
export const ACCOUNT_REGION_CLASS = 'top-profile-logout'
/** 账号区落点防护：y < 110 且 x > 视口宽 80% 视为账号区，拒绝点击 */
const ACCOUNT_ZONE_MAX_Y = 110
const ACCOUNT_ZONE_MIN_X_RATIO = 0.8
/** 点击后等下拉/面板异步渲染（ms）：下拉项的 layout bounds 需要时间出现（AGENTS §6 已知坑） */
const DROPDOWN_DELAY = 1500
/** 展开等待不足的补偿：再等一次后重试解析（等不够会误判盲区） */
const DROPDOWN_RETRY_DELAY = 1200
/** 「职位名 _ 城市 薪资」里的分隔符：职位名取「 _ 」前文本 */
export const JOB_LABEL_SEPARATOR = ' _ '
export const INBOUND_LABEL_VALUE = '牛人发起'

/** 「 _ 」前文本即职位名；无分隔符（如「全部职位」）原样返回。 */
export function jobLabelOf(label: string): string {
  const trimmed = label.trim()
  const index = trimmed.indexOf(JOB_LABEL_SEPARATOR)
  return (index >= 0 ? trimmed.slice(0, index) : trimmed).trim()
}

/** 落点防护：绝不点击右上角账号区（y<110 且 x>视口宽 80%）。 */
export function assertSafeClickPoint(point: ClickPoint, viewport: { width: number; height: number }): void {
  if (point.y < ACCOUNT_ZONE_MAX_Y && point.x > viewport.width * ACCOUNT_ZONE_MIN_X_RATIO) {
    throw new CodedOperationError(
      'UI_CHANGED',
      `拒绝点击右上角账号区（落点 (${Math.round(point.x)},${Math.round(point.y)}) 位于 y<${ACCOUNT_ZONE_MAX_Y} 且 x>视口宽 80% 区域，点它会跳转个人中心）：请人工查看页面`,
    )
  }
}

/** 节点有非零 bounds（DocCtx 视角；可见性由调用方按需叠加 snapshotNodeVisible）。 */
function hasVisibleBounds(ctx: DocCtx, nodeIndex: number): boolean {
  const bounds = boundsOf(ctx, nodeIndex)
  return !!bounds && bounds[2] > 0 && bounds[3] > 0
}

/** 节点是否位于右上角账号区（top-profile-logout 子树）内。 */
export function withinAccountRegion(ctx: DocCtx, nodeIndex: number): boolean {
  const roots = [...ctx.classes.keys()].filter((n) => hasClass(ctx, n, ACCOUNT_REGION_CLASS))
  return roots.some((root) => isWithin(ctx, nodeIndex, root))
}

interface OptionNode {
  node: number
  /** 项内可见文本拼接（trim） */
  text: string
  /** 「 _ 」前文本（职位项用；标签项与 text 相同） */
  job: string
}

export interface ChatSelectorDeps {
  /** 采集 fresh DOMSnapshot（点击后重新采集，禁止复用旧坐标） */
  snapshot(): Promise<DomSnapshot>
  /** Win32 真实鼠标点击（viewport 为页面截图尺寸，device px） */
  click(point: ClickPoint, viewport: { width: number; height: number }): Promise<void>
  /** 协作式取消信号：入口检查一次 */
  signal?: AbortSignal
  /** 可注入 sleep（测试） */
  sleep?(ms: number): Promise<void>
}

export class ChatFilterSelectors {
  private readonly sleep: (ms: number) => Promise<void>

  constructor(private readonly deps: ChatSelectorDeps) {
    this.sleep = deps.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)))
  }

  private checkCancelled(): void {
    if (this.deps.signal?.aborted) throw new CancelledError()
  }

  private ctxOf(snap: DomSnapshot): DocCtx {
    const doc = snap.documents[0]
    if (!doc?.nodes.attributes) {
      throw new CodedOperationError('UI_CHANGED', 'DOMSnapshot 缺少主文档或 nodes.attributes，无法解析沟通页结构：请重新采集后再试')
    }
    return buildCtx(snap, doc)
  }

  private clickPoint(snap: DomSnapshot, ctx: DocCtx, nodeIndex: number): ClickPoint {
    const bounds = boundsOf(ctx, nodeIndex)
    if (!bounds || bounds[2] <= 0 || bounds[3] <= 0) {
      throw new CodedOperationError('UI_CHANGED', '目标控件没有可用坐标（无 layout bounds，可能尚未渲染完）：请人工查看页面')
    }
    const doc = snap.documents[0]!
    const point = {
      x: bounds[0] + bounds[2] / 2 - (doc.scrollOffsetX ?? 0),
      y: bounds[1] + bounds[3] / 2 - (doc.scrollOffsetY ?? 0),
    }
    assertSafeClickPoint(point, viewportOf(snap))
    return point
  }

  private async clickNode(snap: DomSnapshot, ctx: DocCtx, nodeIndex: number, what: string): Promise<void> {
    await this.deps.click(this.clickPoint(snap, ctx, nodeIndex), viewportOf(snap))
  }

  /** 唯一性判定：命中 0/多个直接 fail-loud（what 说明找什么，candidates 给出诊断现场）。 */
  private uniqueNode<T>(matches: T[], what: string, describe: (item: T) => string): T {
    if (matches.length === 0) {
      throw new CodedOperationError('UI_CHANGED', `未找到${what}：请人工查看页面`)
    }
    if (matches.length > 1) {
      throw new CodedOperationError('UI_CHANGED', `找到 ${matches.length} 个${what}（${matches.map(describe).join('、')}），无法唯一定位：请人工查看页面`)
    }
    return matches[0]!
  }

  /** 定位下拉框触发器（rootToken 根节点内唯一 ui-dropmenu-label），排除账号区。 */
  private locateTrigger(ctx: DocCtx, rootToken: string, what: string): number {
    const roots = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, rootToken) && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (roots.length !== 1) {
      throw new CodedOperationError('UI_CHANGED', `无法唯一定位「${what}」（找到 ${roots.length} 个 class 含 ${rootToken} 的根节点）：页面可能不在沟通页或结构已变化，请人工查看`)
    }
    return this.uniqueNode(
      [...ctx.classes.keys()].filter((n) =>
        hasClass(ctx, n, 'ui-dropmenu-label') && isWithin(ctx, n, roots[0]!)
        && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n)),
      `「${what}」内的标签节点`,
      () => '',
    )
  }

  /** 读指定根节点内唯一 ui-dropmenu-label 的可见文本（收起状态的当前选择）。 */
  private readLabelUnder(ctx: DocCtx, rootToken: string): string | null {
    const roots = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, rootToken) && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (roots.length !== 1) return null
    const labels = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'ui-dropmenu-label') && isWithin(ctx, n, roots[0]!)
      && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (labels.length !== 1) return null
    const text = textsInSubtree(ctx, labels[0]!).map((t) => t.text).join('').trim()
    return text !== '' ? text : null
  }

  /**
   * 读职位下拉标签（dropmenu-label.chat-select-job 文本，如「职位名 _ 城市 薪资」或「全部职位」）。
   * 结构漂移读不到时返回 null，由调用方决定报错。
   */
  readJobSelection(snap: DomSnapshot): string | null {
    const ctx = this.ctxOf(snap)
    const roots = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'chat-top-job') && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (roots.length !== 1) return null
    const labels = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'chat-select-job') && isWithin(ctx, n, roots[0]!)
      && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (labels.length !== 1) return null
    const text = textsInSubtree(ctx, labels[0]!).map((t) => t.text).join('').trim()
    return text !== '' ? text : null
  }

  /** 读发起方标签下拉当前选择（chat-label-more 内 ui-dropmenu-label 文本，如「牛人发起」）。 */
  readLabelSelection(snap: DomSnapshot): string | null {
    return this.readLabelUnder(this.ctxOf(snap), 'chat-label-more')
  }

  /** 展开职位下拉后的选项（ui-dropmenu-list 下的 LI；未展开或未渲染完返回空数组）。 */
  private jobOptions(snap: DomSnapshot): OptionNode[] {
    const ctx = this.ctxOf(snap)
    const roots = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'chat-top-job') && classContains(ctx, n, 'ui-dropmenu-visible')
      && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (roots.length !== 1) return []
    const lists = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'ui-dropmenu-list') && isWithin(ctx, n, roots[0]!)
      && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (lists.length !== 1) return []
    return [...ctx.classes.keys()]
      .filter((n) => ctx.tags.get(n) === 'LI' && isWithin(ctx, n, lists[0]!) && hasVisibleBounds(ctx, n))
      .map((node) => {
        const text = textsInSubtree(ctx, node).map((t) => t.text).join('').trim()
        return { node, text, job: jobLabelOf(text) }
      })
      .filter((option) => option.text !== '')
  }

  /** 展开标签面板后的选项（UL.more-label 下的 LI；未展开或未渲染完返回空数组）。 */
  private labelOptions(snap: DomSnapshot): OptionNode[] {
    const ctx = this.ctxOf(snap)
    const panels = [...ctx.classes.keys()].filter((n) =>
      hasClass(ctx, n, 'more-label') && !withinAccountRegion(ctx, n) && hasVisibleBounds(ctx, n))
    if (panels.length !== 1) return []
    return [...ctx.classes.keys()]
      .filter((n) => ctx.tags.get(n) === 'LI' && isWithin(ctx, n, panels[0]!) && hasVisibleBounds(ctx, n))
      .map((node) => {
        const text = textsInSubtree(ctx, node).map((t) => t.text).join('').trim()
        return { node, text, job: text }
      })
      .filter((option) => option.text !== '')
  }

  /** 点开下拉后等渲染再解析选项；解析为空再补等一次（等不够会误判盲区），仍为空按失败返回。 */
  private async openAndResolve(
    snap: DomSnapshot,
    ctx: DocCtx,
    trigger: number,
    triggerWhat: string,
    resolve: (opened: DomSnapshot) => OptionNode[],
    failSummary: string,
  ): Promise<{ snap: DomSnapshot; options: OptionNode[] }> {
    await this.clickNode(snap, ctx, trigger, triggerWhat)
    await this.sleep(DROPDOWN_DELAY)
    let opened = await this.deps.snapshot()
    let options = resolve(opened)
    if (options.length === 0) {
      await this.sleep(DROPDOWN_RETRY_DELAY)
      opened = await this.deps.snapshot()
      options = resolve(opened)
    }
    if (options.length === 0) {
      throw new CodedOperationError('UI_CHANGED', `点击「${triggerWhat}」后${failSummary}（等待约 ${DROPDOWN_DELAY + DROPDOWN_RETRY_DELAY}ms 仍未渲染出可点击项）：请人工查看页面`)
    }
    return { snap: opened, options }
  }

  /**
   * 点击后读回并确认目标选择已生效（normalize 把读回文本折算成期望值口径：职位取「 _ 」前文本，
   * 标签原样）；不符抛 PagePostconditionError（unmet，允许一次重试）。
   */
  private async verifySelected(readBack: () => Promise<string | null>, expected: string, what: string,
    normalize: (value: string) => string = (value) => value): Promise<void> {
    const after = await readBack()
    if (after !== null && normalize(after) === expected) return
    throw new PagePostconditionError(
      `点击${what}后选择未生效（读回「${after ?? '不可读'}」，期望「${expected}」），请人工查看页面`,
      { status: after !== null ? 'unmet' : 'inconclusive', evidence: [`读回标签为「${after ?? '不可读'}」，期望「${expected}」`] },
    )
  }

  /**
   * 选定职位（精确匹配「 _ 」前文本）：已是目标职位且下拉收起时不做任何点击；下拉已展开
   * （上次运行中断残留，根节点带 ui-dropmenu-visible、真机此时 dropmenu-label 隐藏）时不点
   * 触发器、直接读选项；否则点开下拉，在 ui-dropmenu-list 的 LI 里找目标职位唯一项点击，
   * 读回标签确认。找不到或不唯一抛 UI_CHANGED（文案列出可选项完整文字）。
   * 返回是否发生过真实点击（供调用方决定是否等待列表稳定）。
   */
  async selectJob(jobName: string): Promise<boolean> {
    this.checkCancelled()
    const snap = await this.deps.snapshot()
    let clickSnap = snap
    let options = this.jobOptions(snap)
    if (options.length === 0) {
      // 收起态：读标签判断是否已是目标职位
      const current = this.readJobSelection(snap)
      if (current !== null && jobLabelOf(current) === jobName) return false
      if (current === null) {
        throw new CodedOperationError('UI_CHANGED', '无法读取沟通页职位下拉当前职位（chat-top-job 不唯一或标签不可读）：页面可能不在沟通页或结构已变化，请人工查看')
      }
      const ctx = this.ctxOf(snap)
      const trigger = this.locateTrigger(ctx, 'chat-top-job', '职位下拉')
      const opened = await this.openAndResolve(
        snap, ctx, trigger, '职位下拉', (s) => this.jobOptions(s),
        '未解析到任何职位项（ui-dropmenu-list 下无 LI）',
      )
      clickSnap = opened.snap
      options = opened.options
    }
    const matches = options.filter((option) => option.job === jobName)
    if (matches.length === 0) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `职位「${jobName}」不在当前职位下拉中（可选项：${options.map((option) => option.text).join('、') || '无'}）：请核对职位名与沟通页职位下拉一致（「 _ 」前文本精确匹配）`,
      )
    }
    if (matches.length > 1) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `职位「${jobName}」在职位下拉中匹配到 ${matches.length} 个项（${matches.map((option) => option.text).join('、')}），无法唯一定位：请人工查看页面`,
      )
    }
    await this.clickNode(clickSnap, this.ctxOf(clickSnap), matches[0]!.node, `职位项「${matches[0]!.text}」`)
    await this.sleep(DROPDOWN_DELAY)
    await this.verifySelected(async () => this.readJobSelection(await this.deps.snapshot()), jobName, '职位项', jobLabelOf)
    return true
  }

  /**
   * 选定发起方标签「牛人发起」：已是该标签且面板收起时不做任何点击；面板已展开（上次运行
   * 中断残留，more-label 可见）时不点触发器、直接读选项；否则点开下拉框，在 UL.more-label 的
   * LI 里找文本等于「牛人发起」的唯一项点击，读回确认。
   * 返回是否发生过真实点击（供调用方决定是否等待列表稳定）。
   */
  async selectInboundLabel(): Promise<boolean> {
    this.checkCancelled()
    const snap = await this.deps.snapshot()
    let clickSnap = snap
    let options = this.labelOptions(snap)
    if (options.length === 0) {
      // 面板收起态：读标签判断是否已是「牛人发起」
      const current = this.readLabelSelection(snap)
      if (current === INBOUND_LABEL_VALUE) return false
      if (current === null) {
        throw new CodedOperationError('UI_CHANGED', '无法读取发起方标签下拉当前选择（chat-label-more 不唯一或标签不可读）：页面可能不在沟通页或结构已变化，请人工查看')
      }
      const ctx = this.ctxOf(snap)
      const trigger = this.locateTrigger(ctx, 'chat-label-more', '发起方标签下拉')
      const opened = await this.openAndResolve(
        snap, ctx, trigger, '发起方标签下拉', (s) => this.labelOptions(s),
        '未解析到任何标签项（无法选择「牛人发起」，UL.more-label 下无 LI）',
      )
      clickSnap = opened.snap
      options = opened.options
    }
    const matches = options.filter((option) => option.text === INBOUND_LABEL_VALUE)
    if (matches.length === 0) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `标签面板中没有「${INBOUND_LABEL_VALUE}」项（可选项：${options.map((option) => option.text).join('、') || '无'}）：请人工查看页面`,
      )
    }
    if (matches.length > 1) {
      throw new CodedOperationError(
        'UI_CHANGED',
        `标签面板中匹配到 ${matches.length} 个「${INBOUND_LABEL_VALUE}」项，无法唯一定位：请人工查看页面`,
      )
    }
    await this.clickNode(clickSnap, this.ctxOf(clickSnap), matches[0]!.node, `「${INBOUND_LABEL_VALUE}」标签项`)
    await this.sleep(DROPDOWN_DELAY)
    await this.verifySelected(async () => this.readLabelSelection(await this.deps.snapshot()), INBOUND_LABEL_VALUE, `「${INBOUND_LABEL_VALUE}」标签项`)
    return true
  }
}
