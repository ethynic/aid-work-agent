import { DetailGreetExecutor } from './DetailGreetExecutor.js'
import { mapExecutorError } from '../operations/errorMapping.js'
import type { PageExecution } from '../operations/pageOperation.js'
import {
  candidateButtonVisible,
  candidateReference,
  candidateScrollEvent,
  loadedCandidates,
  skippedByCardFilter,
  parseCandidateAge,
  resolveCandidateReference,
  type CardFilters,
} from './LoadedCandidateNavigation.js'
import { WinClickError, nativeWindowInputFailure } from '../input/WinMouseClicker.js'
import { isTransientCdpError } from '../cdp/errors.js'
/**
 * 推荐牛人页批量简历读取执行器（CLI resume-batch 命令 / boss_resume_batch tool，设计 §10.8 延伸）。
 *
 * 链路（模仿 GreetExecutor 的逐个模式）：逐个点击推荐列表的牛人卡片行 → 打开简历详情（canvas）
 * → 复用 ResumeReader 读取管线（Win32 滚轮回顶 → 分段截图 → 拼接）→ Escape 关闭 → 下一张。
 * 文本识别在云端（boss_resume_batch 工具层逐份调多模态模型，2026-09-17 去 OCR 化）。
 *
 * 真机实证（2026-08-17，视口 1249x1277）：
 * - 卡片行结构：每行右侧「打招呼」按钮（x≈1162）视口内 7 个、y 间隔 184px；行左上「姓名 + 活跃状态」
 *   同行（刘草威@342,138 / 刚刚活跃@400,138 / 按钮 y=146）——姓名配对规则抽到共享模块 cardName.ts
 *   （与 GreetExecutor 定向打招呼共用同一套锚定，保证读到的人和打招呼的人是同一个人）。
 * - 卡片点击走 Win32 真实鼠标点击（session.click）：2026-09-11 客户机实证 BOSS 反作弊 SDK
 *   会选择性拦截 CDP 合成点击（同账号 greet 的 Win32 点击一直正常），被拦时点击静默失效；
 *   Win32 为操作系统级真人输入，SDK 无法区分（与写动作同一通道，见 bossContext.ts 说明）。
 * - 详情 ~600ms 后大 CANVAS 出现（locateResumeCanvas 命中）；Escape（CDP dispatchKey）关闭后
 *   canvas 消失、可点下一张。
 *
 * 点击点策略（2026-09-10 客户机错位事故整改）：点击**配对姓名节点的中心点**——坐标跟 DOM 走，
 * 任何分辨率/缩放/窗口尺寸下恒在卡片行内。废除 2026-08-17 按开发机校准的绝对像素主体列点
 * （x=600/按钮 y+70）：客户笔记本布局不同，该点会落进行间空隙（点击无反应）或命中错误行
 * （开错人详情，0.2.9 实证把王亦菲的简历存到了任玮鹤名下）。姓名配对失败的卡片不点击直接
 * 记 failure 跳过——反正不入库，盲点白读还占 ~30 秒真实鼠标滚动。
 *
 * 为什么逐张 re-snapshot：打开/关闭详情会触发列表重排，卡片坐标不复用；且已处理的卡按姓名去重
 * （key = name ?? `row@${按钮y}`），同名牛人会被跳过（推荐流很少出现，出现时不重复读同一人）。
 *
 * 姓名策略（P0 防错名）：卡片 DOM 配对是唯一来源。配对失败 → 该份记 failures 跳过；
 * 姓名与识别文本的交叉校验在云端做（resume_name_matches），云端不命中同样不入库不扣费——
 * 绝不猜名入库（错名简历会导致打招呼打错人，宁跳过不错存）。
 *
 * 页面阻挡返回结构化recovery及已有成果：两次打开仍无完整详情或关闭失败即停止盲点；
 * 单人读取失败但已安全收尾可继续下一份，失败逐项保留。
 */
import path from 'node:path'
import {
  type DomSnapshot,
  type ClickPoint,
  findNodesByString,
  accumulateOwnerOffset,
  boundsCenter,
  indexedValues,
} from './domSnapshot.js'
import { GREET_TEXT, pairCardNameWithPoint, findButtonsByExactText } from './cardName.js'
import { excludedRecommendationName, inspectRecommendationResults } from './RecommendationResultBoundary.js'
import { viewportOf } from './FilterSetter.js'
import { CancelledError } from '../operations/types.js'
import {
  ResumeReader,
  ResumeObstructedError,
  locateResumeCanvas,
  canvasCandidates,
  canvasMinSize,
  type DeviceRect,
  type ResumeReadResult,
} from './ResumeReader.js'
import { jitter, type DelayRange } from './timing.js'

/**
 * 批量诊断日志（stderr）：经 providerManager 的 stderr 转发落 runtime.log。
 * [boss-mcp] 行只有 tool/code/effect/时长（脱敏约束），逐卡失败原因与画布/点击现场只有这里
 * 有——2026-09-10 客户现场「5 张卡片全部失败但日志无线索」事故的整改：不查云端 DB 原始
 * result_json 也能定位。简历正文绝不记；姓名/失败文案/画布尺寸/点击序列坐标为排障证据记录。
 */
function batchLog(msg: string): void {
  process.stderr.write(`[boss-batch] ${msg}\n`)
}

export class ResumeBatchError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ResumeBatchError'
  }
}

export interface BatchCard {
  /** DOM 配对出的候选人姓名（唯一来源）；配对失败为 null → 不点击直接记 failure（不入库，读了白读） */
  name: string | null
  /** 配对姓名节点的中心点（Snapshot bounds 口径，由 Win32 适配器映射屏幕）。坐标跟 DOM 走，任何分辨率/
   *  缩放/窗口尺寸下恒在卡片行内——2026-09-10 客户机错位事故的修复：废除 2026-08-17 按开发机
   *  校准的绝对像素主体列点（x=600/y+70），该点在非参考布局落进行间空隙（点击无反应）或
   *  命中错误行（开错人详情）。name=null 时为 null（该卡不点击）。 */
  namePoint: ClickPoint | null
  /** 该行「打招呼」按钮的 y（device px，卡片去重 key 与排序用） */
  greetButtonY: number
  cardKey?: string
}

export interface BatchResumeResult {
  /** 候选人姓名（卡片 DOM 配对唯一来源；与识别文本的交叉校验在云端做） */
  name: string
  readResult: ResumeReadResult
  greetingTarget?: import('./LoadedCandidateNavigation.js').GreetingTarget
  cardKey?: string
  itemRef?: string
}

interface BatchResumeFailure {
  name: string | null
  error: string
  execution?: PageExecution
  itemRef?: string
}

export interface ResumeBatchDeps {
  /** 等残留详情关闭，且仍未打开任何候选人时，一批只核对一次。 */
  ensureCity?(initial: DomSnapshot, click: ResumeBatchDeps['click']): Promise<DomSnapshot>
  /** Invocation-local progress only; no session or snapshot is retained. */
  checkpoint?: ResumeBatchCheckpoint
  /** 采集 fresh DOMSnapshot（每次点击前重新采集，禁止复用旧坐标） */
  snapshot(): Promise<DomSnapshot>
  /** Win32 真实鼠标点击（打开卡片详情）。2026-09-11 从 CDP 合成点击（clickBrowse）切换：
   *  客户机实证 BOSS 反作弊 SDK 会选择性拦截 CDP 合成点击（同账号 greet 的 Win32 点击一直
   *  正常），被拦时点击静默失效「页面无反应」；Win32 为操作系统级真人输入，SDK 无法区分。 */
  click(point: ClickPoint, viewport: { width: number; height: number }): Promise<void>
  /** Existing read-only card browsing channel, used only after repeated native lifecycle refusals. CSS px. */
  clickBrowse?(point: ClickPoint): Promise<void>
  /** CDP dispatchKey Escape（关闭简历详情弹层） */
  pressEscape(): Promise<void>
  /** 无 clip 整页截图（device px，与 DOMSnapshot bounds 同坐标系） */
  captureFullpage(): Promise<Buffer>
  /** Win32 滚轮（真实实现经 WinMouseClicker.wheel 走 native FFI；deltaY<0 向下） */
  wheel(
    rect: DeviceRect,
    viewport: { width: number; height: number },
    deltaY: number,
    notches: number,
  ): Promise<void>
  /** 像素级同画面确认（真实实现调 scripts/cv-segdiff.ps1）：P1 到底判定加固，透传给内部 ResumeReader */
  sameView(a: string, b: string, rect: DeviceRect): Promise<boolean>
  /** 裁剪 + 重叠对齐 + 垂直拼接（真实实现调 scripts/cv-stitch.ps1）；透传给内部 ResumeReader */
  stitch(
    parts: string[],
    rect: DeviceRect,
    outFile: string,
  ): Promise<{ width: number; height: number; overlaps: number[]; seamMis: number[] }>
  /** 协作式取消信号：每张卡循环顶部检查，触发即抛 CancelledError */
  signal?: AbortSignal
  /** 每成功读完 1 份简历回调一次（done 为累计成功数） */
  onProgress?(done: number, total: number): void
  /** 可注入 sleep（测试） */
  sleep?(ms: number): Promise<void>
  /** 推荐列表 CDP 滚动，参数为 CSS px；详情读取仍使用独立的 wheel 管线。 */
  scroll?(x: number, y: number, deltaY: number): Promise<void>
}

export interface ResumeBatchCheckpoint {
  resumes?: BatchResumeResult[]
  failures?: BatchResumeFailure[]
  processedNames?: Set<string>
  processedCards?: Set<string>
  anonymousRows?: Set<number>
  attempted?: number
  /** 本批次累计的点击前年龄过滤跳过数（恢复续跑时沿用，与 attempted 同口径） */
  skippedByAge?: number
  skippedByActivity?: number
  scrollRounds?: number
  execution?: PageExecution
  current?: { name: string; cardKey?: string; reference: string | null; itemRef?: string; sourceIdentity?: string; phase: 'open' | 'read' | 'close'; failureStart: number; nativeWindowRefusals?: number }
}

/** 点卡片后轮询等详情 canvas 出现的总超时（ms）。真机 ~600ms 出现，轮询容错 */
export const OPEN_POLL_TIMEOUT = 8000
/** 点卡片后轮询间隔（ms）。2026-11-10 提速 Phase 1：600 → 400（首查即 400ms；总超时 8000 不变，
 *  openAttempts = ceil(8000/400) = 20 自动收紧，重点逻辑 OPEN_RECLICK_AFTER/OPEN_CLICK_ATTEMPTS 不动） */
export const OPEN_POLL_INTERVAL = 400
/** 打开轮询中每隔多少次重点一次卡片（真机 2026-08-17 实证：首击偶发被吞，重击即开） */
export const OPEN_RECLICK_AFTER = 3
/** 打开轮询中最多点击次数（防风控：不无限重点） */
export const OPEN_CLICK_ATTEMPTS = 2
/** 相邻卡片之间的节奏间隔（ms）：拟人降速，降低风控事件节流风险。2026-11-10 提速 Phase 1：
 *  定值 2000 → 区间 {500,600} 随机抖动（固定间隔是机器人特征，区间随机化拟人）。
 *  ⚠️ 风控权衡项：独立常量，真机若见风控异常（事件节流/滑块）一键调回 2000 */
export const CARD_PACE_DELAY: DelayRange = { min: 500, max: 600 }
/** Escape 后轮询等详情 canvas 消失的总超时（ms） */
export const CLOSE_POLL_TIMEOUT = 5000
/** Escape 后轮询间隔（ms）。2026-11-10 提速 Phase 1：500 → 250（关闭轮询翻倍次数、总超时 5000 不变） */
export const CLOSE_POLL_INTERVAL = 250

export class ResumeBatchReader {
  private readonly sleep: (ms: number) => Promise<void>
  private execution: PageExecution = { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'prepared',
    inputStatus: 'not_started', verification: { status: 'inconclusive', evidence: [] } }

  /** Terminal current-item facts; prior failed items retain their own execution records. */
  get batchExecution(): PageExecution { return structuredClone(this.execution) }

  private async input<T>(fn: () => Promise<T>): Promise<T> {
    const previous = this.execution.inputStatus
    this.execution.stage = 'input'; this.execution.inputStatus = 'unknown'
    try {
      const value = await fn()
      this.execution.inputStatus = 'attempted'
      return value
    } catch (error) {
      if (error instanceof WinClickError && error.exitCode === 2 && !error.message.includes('[BOSS_INPUT_UNKNOWN]')) this.execution.inputStatus = previous
      throw error
    }
  }

  constructor(private readonly deps: ResumeBatchDeps) {
    this.sleep = deps.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)))
  }

  /** 只桥接续筛列表输入；点击与截图保持原 bounds 口径。不能根据系统 DPI 猜倍率。 */
  private rootCssScale(snap: DomSnapshot): { viewport: { width: number; height: number }; sx: number; sy: number } {
    const root = snap.documents[0]
    const invalid = (): never => { throw new ResumeBatchError('续筛列表缺少有效的根 HTML CSS 几何：未发送滚动') }
    const validRect = (rect: number[] | undefined): rect is number[] => !!rect && rect.length === 4
      && rect.every(Number.isFinite) && rect[2]! > 0 && rect[3]! > 0
    // viewportOf 已拒绝缺失/非正尺寸；输入前补齐有限性与四元矩形校验。
    if (!validRect(root?.layout.bounds[0])) return invalid()
    const viewport = viewportOf(snap)
    if (!Number.isFinite(viewport.width) || !Number.isFinite(viewport.height)
      || viewport.width <= 0 || viewport.height <= 0) return invalid()
    if (!root?.nodes.nodeName || !root.layout.clientRects) return invalid()
    let htmlNodes: Array<[number, number]>
    try {
      htmlNodes = indexedValues(root.nodes.nodeName, 'nodeName')
        .filter(([, value]) => snap.strings[value] === 'HTML')
    } catch { return invalid() }
    if (htmlNodes.length !== 1) return invalid()
    const index = root.layout.nodeIndex.indexOf(htmlNodes[0]![0])
    const bounds = root.layout.bounds[index]
    const css = root.layout.clientRects[index]
    if (!validRect(bounds) || !validRect(css)
      || Math.abs(bounds[0]!) > 0.01 || Math.abs(bounds[1]!) > 0.01
      || Math.abs(css[0]!) > 0.01 || Math.abs(css[1]!) > 0.01
      || Math.abs(bounds[2]! - viewport.width) > 0.01 || Math.abs(bounds[3]! - viewport.height) > 0.01
      || (root.scrollOffsetX ?? 0) !== 0 || (root.scrollOffsetY ?? 0) !== 0) return invalid()
    const sx = bounds[2]! / css[2]!
    const sy = bounds[3]! / css[3]!
    if (!Number.isFinite(sx) || !Number.isFinite(sy) || sx <= 0 || sy <= 0
      || Math.abs(sx - sy) > Math.max(sx, sy) * 0.001) return invalid()
    return { viewport, sx, sy }
  }

  private listScrollEvent(snap: DomSnapshot): { x: number; y: number; deltaY: number } {
    const { viewport, sx, sy } = this.rootCssScale(snap)
    return {
      x: (viewport.width / 2) / sx,
      y: (viewport.height / 2) / sy,
      deltaY: Math.min(800, viewport.height / 2) / sy,
    }
  }

  /**
   * 定位视口内的牛人卡片行：GreetExecutor.findGreetButtons 同款范式找「打招呼」按钮（按 y 排序），
   * 每个按钮配对候选人姓名与其节点中心点（姓名点=点击点，坐标跟 DOM 走布局自适应）。
   * 配对失败的按钮也在列（name/namePoint 为 null）：readBatch 会记 failure 跳过，绝不盲点。
   */
  locateCards(snap: DomSnapshot): BatchCard[] {
    const viewport = viewportOf(snap)
    const buttons = findButtonsByExactText(snap, GREET_TEXT)
    return buttons.flatMap((btn) => {
      const paired = pairCardNameWithPoint(snap, btn, viewport)
      if (!paired.name && loadedCandidates(snap).some(c => c.documentIndex === btn.documentIndex
        && c.point?.x === btn.point.x && c.point.y === btn.point.y)) return []
      return [{
        name: paired.name,
        namePoint: paired.point,
        greetButtonY: btn.point.y,
      }]
    })
  }

  /**
   * 批量读取：逐个点开当前视口牛人卡片 → 复用 ResumeReader 读取拼接图 → Escape 关闭 → 下一张。
   * 入口先关闭残留的简历详情弹层（boss_resume_detail 读完不关，详见方法体注释），关不掉 fail-loud。
   * 已安全收尾的单人读取失败可继续；打开重试耗尽、直接输入异常或无法收尾则保留成果并返回recovery
   * （弹层挡住列表没法点下一张）。signal 取消抛 CancelledError（已读的份数不返回，由调用方按 CANCELLED 处理）。
   */
  async readBatch(opts: { limit: number; saveDir?: string; excludeNames?: string[]; rankedScope?: string; excludeCards?: string[]; scanMore?: boolean } & CardFilters): Promise<{
    resumes: BatchResumeResult[]
    failures: BatchResumeFailure[]
    attempted: number
    processed_names: string[]
    skipped_by_age?: number
    skipped_by_activity?: number
    stop_reason: string
    recovery?: { code: string; summary: string; execution: PageExecution; nativeInputFailure?: string }
  }> {
    const limit = opts.limit
    const checkpoint = this.deps.checkpoint ?? {}
    const resumes = checkpoint.resumes ??= []
    const failures = checkpoint.failures ??= []
    const processedNames = checkpoint.processedNames ??= new Set<string>()
    const ranked = !!opts.rankedScope
    const excluded = new Set(ranked ? opts.excludeCards : opts.excludeNames)
    const usedCards = checkpoint.processedCards ??= new Set<string>()
    type Source = ReturnType<typeof loadedCandidates>[number]
    // Bind a ranked read directly to the loaded structural card (including namesakes).
    const rankedCards = (loaded: Source[]): BatchCard[] => loaded
      .filter(c => !c.excluded && c.cardKey && c.buttonText === GREET_TEXT && candidateButtonVisible(c)
        && c.namePoint && c.namePoint.y >= c.top + 8 && c.namePoint.y <= c.bottom - 8)
      .map(c => ({name:c.name, namePoint:c.namePoint!, cardKey:c.cardKey!, greetButtonY:c.point!.y}))
      .sort((a,b) => a.greetButtonY - b.greetButtonY)
    const anonymousRows = checkpoint.anonymousRows ??= new Set<number>()
    const seekAttempts = new Map<string, number>(), unavailableThisRun = new Set<string>()
    const seekIdentities = new Map<string,string>()
    const sourceIdentity = (c: ReturnType<typeof loadedCandidates>[number]) => JSON.stringify([c.name,c.identityDigest,c.scopeDigest,c.cardInfo,ranked ? c.cardKey : null])
    let scrollRounds = checkpoint.scrollRounds ?? 0
    let stopReason = 'viewport_complete'
    let attempted = checkpoint.attempted ?? 0
    let skippedByAge = checkpoint.skippedByAge ?? 0
    let skippedByActivity = checkpoint.skippedByActivity ?? 0
    const skipCard = (source?: Source) => {
      const reason = skippedByCardFilter(source, opts)
      if (reason === 'age') {
        skippedByAge++
        const age = parseCandidateAge(source?.cardInfo)
        batchLog(`卡片[${source?.name}] 年龄不符（${age === null ? '未解析到年龄' : `${age}岁`}），跳过不点击`)
      } else if (reason === 'activity') skippedByActivity++
      return !!reason
    }
    let firstRound = true
    let currentName: string | null = null
    let recovery: { code: string; summary: string; execution: PageExecution; nativeInputFailure?: string } | undefined
    const pending = checkpoint.current
    let resumeName = pending && pending.phase !== 'close' ? pending.name : null
    this.execution = checkpoint.execution ? structuredClone(checkpoint.execution)
      : { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'prepared', inputStatus: 'not_started', verification: { status: 'inconclusive', evidence: [] } }
    const needsRecovery = (summary: string, status: 'unmet' | 'inconclusive', code = 'UI_CHANGED'): void => {
      this.execution.stage = 'postcheck'
      this.execution.verification = { status, evidence: [summary] }
      recovery = { code, summary, execution: structuredClone(this.execution) }
    }
    /** failures.push + 同步落一条诊断日志（logDetail 只进日志不进 error，云端契约文本不变） */
    const pushFailure = (name: string | null, error: string, logDetail?: string): void => {
      const itemRef = name && checkpoint.current?.name === name ? checkpoint.current.itemRef : undefined
      failures.push({ name, error, ...(itemRef ? { itemRef } : {}),
        ...(name && this.execution.stage !== 'prepared' ? { execution: structuredClone(this.execution) } : {}) })
      batchLog(`卡片[${name ?? '无名卡'}] 失败：${error}${logDetail ? `（${logDetail}）` : ''}`)
    }

    // 起点防残留：boss_resume_detail 等操作读完不关详情，若带着已打开的简历详情弹层直接点卡片，
    // 弹层挡住列表且打开轮询会立刻命中「残留 canvas」——把上一个人的简历误记到首张卡片的姓名下（错配入库）。
    // 先 Escape 关闭残留弹层；关不掉 fail-loud，绝不带弹层盲点。
    if (this.deps.signal?.aborted) throw new CancelledError('已取消：批量读取尚未开始')
    batchLog(`批量开始 limit=${limit}`)
    try {
    let initial = await this.deps.snapshot()
    const initialState = inspectRecommendationResults(initial)
    if (initialState.stopReason === 'no_matching_candidates' && !pending) return {
      resumes: [...resumes], failures: [...failures], attempted, processed_names: [...processedNames],
      ...(skippedByAge > 0 ? { skipped_by_age: skippedByAge } : {}),
      ...(skippedByActivity > 0 ? { skipped_by_activity: skippedByActivity } : {}),
      stop_reason: resumes.length ? 'recommendations_boundary' : initialState.stopReason,
    }
    if (locateResumeCanvas(initial)) {
      const closed = await this.tryCloseDetail()
      if (!closed) {
        throw new ResumeBatchError(
          '启动前检测到已打开的简历详情弹层，且 Escape 后未能关闭：请人工按 Escape 关闭详情后重试',
        )
      }
      // Closing a resumed read changes the visible document. The old detail
      // snapshot cannot establish that its unfinished list card disappeared.
      initial = await this.deps.snapshot()
    }
    if (this.deps.ensureCity) {
      initial = await this.deps.ensureCity(initial, (point, viewport) => this.input(() => this.deps.click(point, viewport)))
    }
    if (pending) {
      // The last failure described the interrupted stage, not a permanently skipped candidate.
      failures.splice(pending.failureStart)
      if (pending.phase === 'close') checkpoint.current = undefined
      else {
        processedNames.delete(pending.name)
        if (pending.cardKey) usedCards.delete(pending.cardKey)
        // A clipped name is still a loaded card. Preserve its original binding
        // across window resize/scroll instead of rebinding a same-name replacement.
        currentName = pending.name
        const sources = loadedCandidates(initial).filter(c => c.name === pending.name && !c.excluded && (!ranked || c.cardKey === pending.cardKey))
        if (sources.length !== 1 || pending.reference && !resolveCandidateReference(initial,pending.name,pending.reference)
          || pending.sourceIdentity && sourceIdentity(sources[0]!) !== pending.sourceIdentity) {
          throw new ResumeBatchError('恢复后原未完成候选来源缺失或已变化，保留原绑定，未点击同名替代卡片')
        }
      }
    }

    batchLoop: for (;;) {
      if (this.deps.signal?.aborted) throw new CancelledError(`已取消：已读取 ${resumes.length} 份简历后中止`)
      if (resumes.length >= limit) { stopReason = 'limit_reached'; break }
      if (excluded.size + (ranked ? usedCards : processedNames).size >= 1000) { stopReason = 'history_limit'; break }
      // 拟人节奏：相邻卡片间留间隔（含失败重试路径），降低风控事件节流风险
      if (attempted > 0) await this.sleep(jitter(CARD_PACE_DELAY.min, CARD_PACE_DELAY.max))
      const snap = await this.deps.snapshot()
      const viewport = viewportOf(snap)
      const loaded = loadedCandidates(snap)
      if (ranked && loaded.some(c => c.rankedScope !== opts.rankedScope)) {
        throw new ResumeBatchError('原账号、职位或筛选范围变化，未继续读取')
      }
      if (ranked && loaded.some(c => !c.excluded && c.buttonText === GREET_TEXT && !c.cardKey)) {
        throw new ResumeBatchError('未能确认原卡片标识，已停止按评分筛选')
      }
      const cards = ranked ? rankedCards(loaded) : this.locateCards(snap)
      const done = (name: string, cardKey?: string | null) => ranked
        ? !cardKey || usedCards.has(cardKey) || excluded.has(cardKey)
        : processedNames.has(name) || excluded.has(name)
      for (const [name,identity] of seekIdentities) {
        const matches = loaded.filter(c => c.name === name && !c.excluded
          && (!ranked || sourceIdentity(c) === identity))
        if (matches.length !== 1 || sourceIdentity(matches[0]!) !== identity) {
          if (resumeName === name) throw new ResumeBatchError('恢复定位期间原候选卡片已变化，未使用同名替代卡片')
          unavailableThisRun.add(name)
          this.execution = { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'postcheck', inputStatus: 'not_started',
            verification: { status: 'unmet', evidence: ['定位期间原候选来源已变化；未使用旧坐标或同名替代卡片'] } }
          pushFailure(name,'定位期间原候选卡片已变化，已保留为未处理')
          seekIdentities.delete(name)
        }
      }
      const resultState = inspectRecommendationResults(snap)
      if (resultState.stopReason === 'no_matching_candidates') { stopReason = attempted === 0 ? resultState.stopReason : 'recommendations_boundary'; break }
      if (firstRound) {
        // 布局现场（2026-09-10 客户机错位排查）：视口尺寸 + 按钮行距与参考机（184px）的漂移
        // 一眼可见——行距变了，绝对像素兜底点（y+70）就可能出行。
        const ys = cards.map((c) => c.greetButtonY)
        batchLog(
          `视口 ${viewport.width}x${viewport.height}，卡片 ${cards.length} 行，按钮 y=[${ys.join(',')}]` +
            (ys.length > 1 ? `，行距≈${ys[1]! - ys[0]!}px（参考机 184px）` : ''),
        )
      }
      if (firstRound && cards.length === 0 && loaded.length === 0 && !opts.scanMore && !resultState.stopReason) {
        throw new ResumeBatchError(
          '当前视口未找到任何牛人卡片（无「打招呼」按钮）：请确认已打开推荐牛人列表页且列表已加载，必要时先滚动让卡片进入视口',
        )
      }
      firstRound = false
      // 同一张卡片必须同时满足年龄和活跃度，跳过不占读取名额。
      if (opts.age || opts.activity) {
        for (const c of loaded) {
          if (c.excluded || (resumeName && c.name === resumeName)) continue
          if (done(c.name,c.cardKey) || unavailableThisRun.has(c.name)) continue
          if (skipCard(c)) {
            processedNames.add(c.name)
            if (ranked) usedCards.add(c.cardKey!)
          }
        }
      }
      // key = name ?? `row@${按钮y}`：无名卡按行去重；同名牛人跳过（推荐流极少重复，重复时不重读同一人）。
      // 取卡即标记 key 已处理（含失败路径）——否则失败的卡会被下一轮重复选中，死循环
      const card = resumeName ? cards.find(c => c.name === resumeName && (!ranked || c.cardKey === pending?.cardKey)) : cards.find((c) => c.name
        ? !done(c.name,c.cardKey) && !unavailableThisRun.has(c.name)
        : !anonymousRows.has(c.greetButtonY))
      const hiddenTarget = loaded.find(c => !c.excluded && c.buttonText === GREET_TEXT && c.point
        && (resumeName ? c.name === resumeName && (!ranked || c.cardKey === pending?.cardKey) : !done(c.name,c.cardKey) && !unavailableThisRun.has(c.name))
        && (!candidateButtonVisible(c) || !c.namePoint || c.namePoint.y < c.top + 8 || c.namePoint.y > c.bottom - 8))
      if (!card && hiddenTarget) {
        const seekKey = ranked ? hiddenTarget.cardKey! : hiddenTarget.name
        const tries = seekAttempts.get(seekKey) ?? 0
        if (this.deps.scroll && tries < 3 && hiddenTarget.bottom > hiddenTarget.top
          && hiddenTarget.point!.x > hiddenTarget.left && hiddenTarget.point!.x < hiddenTarget.right) {
          const event = candidateScrollEvent(snap, hiddenTarget.point!.y - (hiddenTarget.top + hiddenTarget.bottom) / 2)
          if (this.deps.signal?.aborted) throw new CancelledError('已取消：候选卡片定位中止')
          await this.input(() => this.deps.scroll!(event.x,event.y,event.deltaY))
          seekIdentities.set(hiddenTarget.name,sourceIdentity(hiddenTarget))
          seekAttempts.set(seekKey,tries+1)
          await this.sleep(1200)
          continue // A fresh snapshot must prove both the name anchor and action are visible.
        }
        if (resumeName) throw new ResumeBatchError('恢复后原未完成候选人无法进入可操作视窗，未使用旧坐标')
        unavailableThisRun.add(hiddenTarget.name)
        this.execution = { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'postcheck', inputStatus: 'not_started',
          verification: { status: 'unmet', evidence: ['同卡片已识别但未能进入可操作视窗；未点击、未标记已处理'] } }
        pushFailure(hiddenTarget.name,'候选卡片暂不可操作，已保留为未处理')
        continue
      }
      if (resumeName && !card) throw new ResumeBatchError('恢复后原未完成候选人尚不可定位，未跳过该人或改读其他人')
      if (resumeName && !ranked && cards.filter(c => c.name === resumeName).length !== 1) throw new ResumeBatchError('恢复后原未完成候选人姓名有歧义，未改读其他人')
      if (!card) {
        if (resultState.stopReason) { stopReason = resultState.stopReason; break }
        if (!opts.scanMore) break
        if (!this.deps.scroll) throw new ResumeBatchError('续筛缺少列表滚动能力')
        if (scrollRounds >= 30) { stopReason = 'search_limit'; break }
        // 两次延迟确认没有推进才停止；不能把加载迟缓或滚动失败宣称为读完全部。
        const signature = (s: DomSnapshot): string => JSON.stringify([
          this.locateCards(s).map((c) => [c.name, c.greetButtonY]),
          s.documents.map((d) => [d.scrollOffsetX ?? 0, d.scrollOffsetY ?? 0]),
        ])
        let moved = false
        let scrollSnap = snap
        for (let retry = 0; retry < 2; retry++) {
          if (retry > 0 && this.execution.ordinaryRetriesUsed > 0) break
          if (this.deps.signal?.aborted) throw new CancelledError('已取消：列表推进中止')
          const event = this.listScrollEvent(scrollSnap)
          if (retry > 0) { this.execution.ordinaryRetriesUsed = 1; this.execution.attemptsUsed = 2 }
          await this.input(() => this.deps.scroll!(event.x, event.y, event.deltaY))
          await this.sleep(retry === 0 ? 1200 : 1800)
          if (this.deps.signal?.aborted) throw new CancelledError('已取消：列表推进中止')
          scrollSnap = await this.deps.snapshot()
          if (signature(scrollSnap) !== signature(snap)) { moved = true; break }
        }
        if (!moved) { stopReason = 'no_progress'; needsRecovery('列表两次正常滚动后仍未推进，未确认已到末尾', 'unmet'); break }
        scrollRounds++
        anonymousRows.clear()
        continue
      }
      if (card.name && loaded.filter(c => !c.excluded && (ranked ? c.cardKey === card.cardKey : c.name === card.name)).length > 1) {
        unavailableThisRun.add(card.name)
        this.execution = { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'postcheck', inputStatus: 'not_started',
          verification: { status: 'unmet', evidence: ['同名卡片来源不唯一；未点击、未标记已处理'] } }
        pushFailure(card.name,'同名候选卡片无法唯一绑定，已保留为未处理')
        continue
      }
      if (card.cardKey) {
        usedCards.add(card.cardKey)
        seekIdentities.delete(card.name!)
      }
      if (card.name) processedNames.add(card.name)
      else anonymousRows.add(card.greetButtonY)

      // 0. 姓名配对前置闸（2026-09-10）：点击点=姓名节点中心，配不出姓名=没有可点点位——
      //    直接记 failure 跳过，绝不盲点（反正不入库，盲点白读还占 ~30 秒真实鼠标滚动）。
      if (!card.name || !card.namePoint) {
        pushFailure(
          card.name,
          '未能确定候选人姓名（卡片 DOM 配对失败）：已跳过不入库；可人工确认姓名后用 boss_resume_detail 显式传名读取',
        )
        continue
      }
      // 恢复时重新核对原卡片；仅靠按钮几何配对出的姓名不能证明活跃度。
      const bound = loaded.filter(candidate => candidate.name === card.name && !candidate.excluded && (!ranked || candidate.cardKey === card.cardKey))
      if (skipCard(bound.length === 1 ? bound[0] : undefined)) {
        checkpoint.current = undefined
        resumeName = null
        currentName = null
        continue
      }
      const continuingItem = resumeName === card.name
      if (!continuingItem) attempted++
      currentName = card.name
      if (!continuingItem) {
        this.execution = { attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'prepared', inputStatus: 'not_started', verification: { status: 'inconclusive', evidence: [] } }
        const reference = !ranked && bound.length === 1 ? candidateReference(bound[0]!) : null
        checkpoint.current = { name: card.name, cardKey: card.cardKey, reference, itemRef: reference ?? 'attempt:' + attempted,
          ...(bound.length === 1 ? { sourceIdentity: sourceIdentity(bound[0]!) } : {}),
          phase: 'open', failureStart: failures.length }
      }
      resumeName = null
      if (checkpoint.current?.reference && !resolveCandidateReference(snap, card.name, checkpoint.current.reference)) {
        throw new ResumeBatchError('原候选卡片在继续读取前已变化，未点击替代卡片')
      }
      if (checkpoint.current?.sourceIdentity && loaded.filter(c => c.name === card.name && sourceIdentity(c) === checkpoint.current!.sourceIdentity).length !== 1) {
        throw new ResumeBatchError('原候选来源在继续读取前已变化，未点击替代卡片')
      }

      // 1. 画布可能先于操作列和经历概览出现；已有画布时保留本轮等待，不关闭或重击。
      let rect: DeviceRect | null = null
      let lastSnap: DomSnapshot | null = null
      const clickSequence: string[] = []
      const openAttempts = Math.max(1, Math.ceil(OPEN_POLL_TIMEOUT / OPEN_POLL_INTERVAL))
      for (let i = 0; i < openAttempts && !rect; i++) {
        const clickDue = i % OPEN_RECLICK_AFTER === 0 && i / OPEN_RECLICK_AFTER < OPEN_CLICK_ATTEMPTS
          && (i === 0 || this.execution.ordinaryRetriesUsed === 0)
        const browse = (checkpoint.current?.nativeWindowRefusals ?? 0) >= 2
          && !!checkpoint.current?.reference && !!this.deps.clickBrowse
        const retrySnap = clickDue && (i > 0 || browse) ? await this.deps.snapshot() : null
        if (retrySnap) {
          if (inspectRecommendationResults(retrySnap).stopReason === 'no_matching_candidates' || excludedRecommendationName(retrySnap, card.name)) {
            stopReason = 'recommendations_boundary'; break batchLoop
          }
          lastSnap = retrySnap
          if (DetailGreetExecutor.detailReady(retrySnap)) {
            rect = locateResumeCanvas(retrySnap)
            break
          }
        }
        if (clickDue && (!retrySnap || !locateResumeCanvas(retrySnap))) {
          let pt = card.namePoint
          let clickViewport = viewport
          if (retrySnap) {
            const cardsNow = ranked ? rankedCards(loadedCandidates(retrySnap)) : this.locateCards(retrySnap)
            if (checkpoint.current?.reference && !resolveCandidateReference(retrySnap, card.name, checkpoint.current.reference)) {
              throw new ResumeBatchError('重试前原候选卡片已变化，未点击同名替代卡片')
            }
            const freshCard = cardsNow.find((candidate) => candidate.name === card.name && (!ranked || candidate.cardKey === card.cardKey))
            const freshSources = loadedCandidates(retrySnap).filter(c => c.name === card.name && !c.excluded && (!ranked || c.cardKey === card.cardKey))
            if (freshCard && (freshSources.length !== 1 || checkpoint.current?.sourceIdentity
              && sourceIdentity(freshSources[0]!) !== checkpoint.current.sourceIdentity)) {
              throw new ResumeBatchError('重试前原候选来源不唯一或已变化，未点击同名替代卡片')
            }
            if (!freshCard?.namePoint) {
              // 全列表仍有原姓名与卡片已经消失的原因不同，均不复用旧坐标。
              pushFailure(
                card.name,
                freshSources.length > 0
                  ? '点击后详情未打开，重试时列表中仍有该候选人，但姓名不在可操作区'
                  : '点击后详情未打开，重试前原候选人卡片已从列表消失（列表已更新）',
                `重试快照剩余 ${cardsNow.length} 张卡片，回到主循环继续`,
              )
              checkpoint.current = undefined
              continue batchLoop
            }
            if (skipCard(freshSources[0])) {
              checkpoint.current = undefined
              currentName = null
              continue batchLoop
            }
            pt = freshCard.namePoint
            clickViewport = viewportOf(retrySnap)
          }
          if (i > 0) { this.execution.ordinaryRetriesUsed = 1; this.execution.attemptsUsed = 2 }
          clickSequence.push(`(${pt.x},${pt.y})姓名点`)
          if (browse && retrySnap) {
            // Fresh snapshot above proved the same candidate. CDP consumes CSS
            // px, not DOMSnapshot device bounds; use actual root geometry.
            const { sx, sy } = this.rootCssScale(retrySnap)
            const cssPoint = { x: pt.x / sx, y: pt.y / sy }
            await this.input(() => this.deps.clickBrowse!(cssPoint))
          } else await this.input(() => this.deps.click(pt, clickViewport))
        }
        await this.sleep(OPEN_POLL_INTERVAL)
        if (this.deps.signal?.aborted) throw new CancelledError(`已取消：已读取 ${resumes.length} 份简历后中止`)
        const s = await this.deps.snapshot()
        lastSnap = s
        rect = DetailGreetExecutor.detailReady(s) ? locateResumeCanvas(s) : null
      }
      if (!rect) {
        // 画布诊断（只记尺寸不记坐标性内容）：接近阈值的大画布=弹层实际已开只是判定没过；
        // 只有几十像素的图标 canvas=详情真没开（附件简历型候选人常见）。点击序列落日志：
        // 点错位/落空从「点了哪里+页面有什么」直接可判。
        const canvases = lastSnap ? canvasCandidates(lastSnap) : []
        const canvasNote = canvases.length > 0
          ? `页面 CANVAS 尺寸：${canvases.map((c) => `${c.w}x${c.h}`).join('、')}`
          : '页面无 CANVAS 节点'
        const hasCanvas = lastSnap && locateResumeCanvas(lastSnap)
        const nearMiss = !hasCanvas && canvases.some((c) => c.w >= 250 && c.h >= 250)
        const { minW, minH } = canvasMinSize(viewport)
        pushFailure(
          card.name,
          hasCanvas ? '简历画布已出现，但详情操作列或经历概览超时未就绪' : '点击卡片后简历详情未打开（未出现简历画布）',
          `点击序列 ${clickSequence.join('→')}；${OPEN_POLL_TIMEOUT}ms 内未检出${hasCanvas ? '完整详情' : ` >${minW}x${minH} 画布`}；` +
            `${canvasNote}${nearMiss ? '；存在接近阈值的大画布，疑似详情实际已打开' : ''}`,
        )
        // 详情可能实际已打开但画布判定未命中（真机 2026-08-18：572 高画布被阈值卡掉）——
        // 失败路径也必须尝试关闭，否则弹层挡住列表导致后续卡片连环点空。
        // 关闭成功=列表仍可操作：本份已按失败收敛（pushFailure），继续处理下一人；
        // 关不掉=页面无法继续操作：才停止批次进入恢复流程
        const closed = await this.tryCloseDetail()
        if (!closed) {
          stopReason = 'detail_not_closed'
          needsRecovery('打开失败且详情收尾未完成', 'unmet')
          break
        }
        checkpoint.current = undefined
        continue
      }

      if (lastSnap && (inspectRecommendationResults(lastSnap).stopReason === 'no_matching_candidates' || excludedRecommendationName(lastSnap, card.name))) {
        stopReason = 'recommendations_boundary'; break
      }

      // 2. 复用单份读取管线（滚动点 = canvas 中心，viewport 固定取点卡片前那份）
      const readViewport = lastSnap ? viewportOf(lastSnap) : viewport
      checkpoint.current!.phase = 'read'
      const reader = new ResumeReader({
        snapshot: this.deps.snapshot,
        captureFullpage: this.deps.captureFullpage,
        wheel: (deltaY, notches) => this.input(() => this.deps.wheel(rect!, readViewport, deltaY, notches)),
        sameView: (a, b) => this.deps.sameView(a, b, rect!),
        stitch: this.deps.stitch,
        signal: this.deps.signal,
        sleep: this.sleep,
      })
      let result: ResumeReadResult
      try {
        result = await reader.readResume({
          saveImageTo: opts.saveDir ? path.join(opts.saveDir, `${card.name ?? '无名'}.png`) : undefined,
        })
      } catch (err) {
        if (err instanceof CancelledError || err instanceof ResumeObstructedError) throw err
        if (isTransientCdpError(err) || nativeWindowInputFailure(err)) throw err
        // 读取失败也必须先尝试关闭详情，否则弹层挡住列表没法点下一张
        const closed = await this.tryCloseDetail()
        const readErrMsg = err instanceof Error ? err.message : String(err)
        if (!closed) {
          stopReason = 'detail_not_closed'
          needsRecovery('读取失败后详情仍未关闭，不能向背景卡片输入', 'unmet')
          pushFailure(
            card.name,
            `读取简历失败：${readErrMsg}；且 Escape 后简历详情未关闭，无法继续处理后续卡片`,
          )
          break
        }
        pushFailure(card.name, `读取简历失败：${readErrMsg}`, `读取管线异常，Escape 关闭成功`)
        checkpoint.current = undefined
        continue
      }

      // 3. 关闭详情；关不掉时当前份仍收进 resumes（内容有效）但必须停止。
      //    姓名与识别文本的交叉校验在云端做（resume_name_matches，不入库不扣费）
      const name = card.name
      batchLog(
        `卡片[${name}] 已读取拼接图（${result.segments} 段` +
          `${result.bottomReached ? '，已到底' : '，未到底'}；${result.width}x${result.height}）`,
      )
      resumes.push({ name, ...(bound.length === 1 && bound[0]?.greetingTarget ? { greetingTarget: bound[0].greetingTarget } : {}), ...(card.cardKey ? { cardKey: card.cardKey } : {}), readResult: result, itemRef: checkpoint.current?.itemRef })
      checkpoint.current!.phase = 'close'
      const closed = await this.tryCloseDetail()
      processedNames.add(name)
      if (!closed) {
        stopReason = 'detail_not_closed'
        needsRecovery('资料已读取，但详情收尾后画布仍存在', 'unmet')
        pushFailure(name, 'Escape 后简历详情未关闭，无法继续处理后续卡片')
        break
      }
      checkpoint.current = undefined
      this.deps.onProgress?.(resumes.length, limit)
      if (resumes.length >= limit) { stopReason = 'limit_reached'; break }
    }
    } catch (error) {
      if (error instanceof CancelledError && resumes.length === 0) throw error
      const mapped = mapExecutorError(error)
      const nativeFailure = nativeWindowInputFailure(error)
      if ((isTransientCdpError(error) || nativeFailure) && checkpoint.current?.phase !== 'close' && currentName) processedNames.delete(currentName)
      if (nativeFailure && checkpoint.current) checkpoint.current.nativeWindowRefusals = (checkpoint.current.nativeWindowRefusals ?? 0) + 1
      pushFailure(currentName, mapped.message)
      stopReason = mapped.code === 'CANCELLED' ? 'cancelled' : 'page_operation_failed'
      recovery = { code: mapped.code, summary: mapped.message, execution: structuredClone(this.execution),
        ...(nativeFailure ? { nativeInputFailure: nativeFailure } : {}) }
    }
    batchLog(`批量结束：尝试 ${attempted} 张，成功 ${resumes.length} 份，失败 ${failures.length} 个${skippedByAge > 0 ? `，年龄过滤跳过 ${skippedByAge} 人` : ''}${skippedByActivity > 0 ? `，活跃度过滤跳过 ${skippedByActivity} 人` : ''}`)
    checkpoint.attempted = attempted
    checkpoint.skippedByAge = skippedByAge
    checkpoint.skippedByActivity = skippedByActivity
    checkpoint.scrollRounds = scrollRounds
    checkpoint.execution = structuredClone(this.execution)
    return {
      resumes: [...resumes],
      failures: [...failures],
      attempted,
      processed_names: [...processedNames],
      ...(skippedByAge > 0 ? { skipped_by_age: skippedByAge } : {}),
      ...(skippedByActivity > 0 ? { skipped_by_activity: skippedByActivity } : {}),
      stop_reason: stopReason,
      ...(recovery ? { recovery } : {}),
    }
  }

  /** Escape 关闭详情并轮询 canvas 消失；超时未消失返回 false（弹层挡住列表，调用方必须停止） */
  private async tryCloseDetail(): Promise<boolean> {
    for (let retry = 0; retry < 2; retry++) {
      const before = await this.deps.snapshot()
      if (!locateResumeCanvas(before)) return true
      if (retry > 0) {
        if (this.execution.ordinaryRetriesUsed > 0) return false
        this.execution.ordinaryRetriesUsed = 1; this.execution.attemptsUsed = 2
      }
      await this.input(() => this.deps.pressEscape())
      const attempts = Math.max(1, Math.ceil(CLOSE_POLL_TIMEOUT / CLOSE_POLL_INTERVAL))
      for (let i = 0; i < attempts; i++) {
        await this.sleep(CLOSE_POLL_INTERVAL)
        if (this.deps.signal?.aborted) throw new CancelledError('已取消：关闭简历详情阶段中止')
        const s = await this.deps.snapshot()
        if (!locateResumeCanvas(s)) return true
      }
    }
    return false
  }
}
