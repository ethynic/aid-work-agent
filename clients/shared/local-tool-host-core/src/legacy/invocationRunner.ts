/**
 * 单 invocation 执行器：Provider 路由/门禁 → started → desktopCheck → 桌面锁仲裁内
 * （v2 写动作：取消复验 → write-authorize 许可 → 许可防御检查 → journal 落盘 → 防御复验
 * → MCP call，R20：许可/journal 全部在锁内，锁等待期不得申请许可）（进度转发 + 取消轮询）
 * → result（v2 走 operation-result + result outbox）。
 *
 * 关键策略（实施规格 §3/§4/§5/§6 + R20/R21）：
 * - invocation 级 provider 路由：无 provider 字段 → boss（旧行为不变）；未安装 → PROVIDER_NOT_AVAILABLE
 * - v2 invocation 能力门禁：manifest 未协商 v2 → PROTOCOL_NOT_SUPPORTED，不降级旧 tool
 * - v2 写动作（manifest 判写）：provider 调用前申请短期许可（拿不到/过期禁止执行，
 *   effect none）；许可到手先 journal + fsync 再执行（fsync 失败禁止执行）
 * - v2 终态先落 result outbox 再发 operation-result；仅 2xx ACK 删条目，确定性 4xx
 *   保留并标记 gave_up（R21：停止主动重试、永不删除），断网退避重试
 * - 旧 invocation 完全走 /result：payload 逐键显式构造，与历史字节一致（含计费语义）
 * - 全部 Provider tool call 持桌面资源锁执行（含旧 boss 链路）；等待超时 → DESKTOP_RESOURCE_BUSY；
 *   例外：声明 parallel 的并行作业（契约 2.20）不取锁，与任何作业并发执行
 * - 执行中每 2s 或每个业务进度回传 progress；ack.cancel=true → 协作式中止（AbortController）
 * - 写动作断线：本地继续完成原子动作，恢复后回传终态；无法证明效果 → EXECUTION_UNKNOWN
 * - 两类原结果均持久于 result outbox；v1 独立子目录供旧消费者安全忽略
 */
import type { ApiClient, ClaimedInvocation, InvocationResultPayload, OperationResultPayload } from './apiClient.js'
import { ApiError, DeviceRevokedError, isRetryableTransportError } from './apiClient.js'
import { getProviderManifest, isToolAllowedFor, isWriteToolFor, type ProviderManifest } from './providers.js'
import type { ProviderSet, ProviderManager } from './providerManager.js'
import { ProviderCheckError, ProviderCrashError } from './providerManager.js'
import { DesktopLockTimeoutError, desktopLockName, withDesktopLock } from './desktopLock.js'
import { appendJournalEntry, JournalWriteError } from './journal.js'
import { backoffSleep, deliverOutboxEntry, type OutboxEntry, type OutboxOutcome, ResultOutbox, resultOutboxDir } from './resultOutbox.js'
import type { DesktopPhase, ExecutionStatus } from '../management.js'
import { runtimeHomeDir } from './config.js'
import { logError, logInfo } from './log.js'
import { acquireWritePermit, PermitAcquireError, type WritePermit } from './writeAuthorize.js'
import { RECEIPT_DATA_KEYS, receiptEffectContradiction, validateExecutionReceipt } from './executionReceipt.js'

/** 会话任务锁内复核未通过：不申请许可、不执行（effect none，决策作废走 supersede） */
export class SessionPrecheckError extends Error {
  readonly code: string
  constructor(code: string, message: string) {
    super(message)
    this.name = 'SessionPrecheckError'
    this.code = code
  }
}

export interface RunnerDeps {
  api: ApiClient
  providers: ProviderSet
  /** 桌面可交互检测（默认由调用方注入真实实现；测试注入 mock） */
  desktopCheck: () => Promise<boolean>
  /** 桌面资源锁 resource_key（必填，机器作用域派生（R24：hostname|username|session）；缺失/为空即接线错误，启动即抛） */
  desktopResourceKey: string
  /** 仲裁等待超时（默认 desktopLock DESKTOP_LOCK_DEFAULT_TIMEOUT_MS） */
  desktopLockTimeoutMs?: number
  /** 进度续租间隔（默认 2000ms，规格 §3） */
  progressIntervalMs?: number
  /** 无业务进展告警阈值 ms（默认 60000；心跳续租与语义进展分离后，「通路活跃」
   *  不再冒充「业务推进」，超过该时长无语义进展即本地告警+心跳标注——Phase 7） */
  noProgressWarnMs?: number
  /** 终态/started 网络重试基数（默认 1000ms） */
  retryBaseMs?: number
  retryMaxMs?: number
  /** shutdown 信号：触发协作式中止 + 终态回传限时 */
  shutdownSignal?: AbortSignal
  /** v2 数据根目录（journal/ 与 result-outbox/ 所在；默认 runtimeHomeDir()） */
  runtimeDataDir?: string
  /** v2 结果 outbox 实例（PollLoop 启动重投与 runner 共用；缺省按 runtimeDataDir 派生） */
  resultOutbox?: ResultOutbox
  /** 本地许可有效期上限 ms（默认 writeAuthorize LOCAL_PERMIT_CAP_MS=90s；测试注入短值） */
  permitLocalCapMs?: number
  /** 实际生效 Provider manifest：生产为 Runtime 启动装配的商店派生 manifest（契约 2.20），
   * 测试为 v2 契约样例覆盖；缺失 key 回退 getProviderManifest（override → TRUSTED） */
  manifests?: Record<string, ProviderManifest>
  /** 会话任务专用锁内复核（设计 §7 顺序 4）：写许可申请**之前**在桌面锁内重新
   * 观察目标会话并比对决策水位——有新消息/人工回复/身份漂移/观察失败时抛出
   * SessionPrecheckError，本 invocation 按 effect=none 收敛（不发送、不另建链）。
   * 仅会话任务引擎注入；缺失时行为不变。 */
  sessionPrecheck?: () => Promise<void>
  beforeProviderCall?: (invocation: ClaimedInvocation) => Promise<void>
  recoveryObservation?: Pick<ProviderManager, 'callTool'>
  /** Runtime-only bridge; called after lock/precheck/permit/journal, never by a model. */
  prepareProviderCall?: (inv: ClaimedInvocation, permit: WritePermit, signal: AbortSignal) => Promise<Record<string, unknown>>
  prepareLocalToolService?: (inv: ClaimedInvocation, callArgs: Record<string, unknown>, signal: AbortSignal) => Promise<{
    arguments: Record<string, unknown>
    requestMeta: Record<string, unknown>
    close(): void
  } | undefined>
  onEvent?: (message: string) => void
  onLocalResult?: (status: ExecutionStatus) => void
  onDesktopOccupancy?: (occupied: boolean) => void
  onDesktopPhase?: (invocationId: string, phase: DesktopPhase) => void
  /** 契约 2.20：并行作业执行——跳过桌面资源锁（声明 parallel 的工具可与任何作业并发），
   *  Provider 调用走并行 lane（同 Provider 可与串行调用并发）。v2 门禁、写许可、journal、
   *  beforeProviderCall、取消/进度/租约/回执/补传通路全部不变；缺省串行（现状）。 */
  parallel?: boolean
}

interface FinalResult {
  success: boolean
  code?: string
  message?: string
  effect?: string
  data?: Record<string, unknown>
  retryable?: boolean
  /** 以下为 v2 operation-result 专用字段（旧 /result 路径不携带——payload 显式构造） */
  phase?: string
  safe_to_retry?: boolean
  evidence_ref?: string
  permit_id?: string
  permit_token?: string
}

/** 无业务进展告警默认阈值（Phase 7）：心跳只证明上报通路活跃，超过该时长无语义进展即告警 */
const NO_PROGRESS_WARN_DEFAULT_MS = 60_000

/** R10 停止前复判尝试上限（1 次首发 + 3 次重试）：/started 以 claim_token 幂等，
 * 传输中断可安全重发；耗尽仍无明确响应即按 stop-unproven 如实回传，不执行受管停止 */
const STOP_PRECHECK_ATTEMPTS = 4

/** 进度转发器：业务语义进展与心跳续租分离（Phase 7，2026-10-20 复盘：68 条相同
 * 「设置筛选面板」心跳掩盖卡死）。语义进展（内容有变化）立即发原文；定时续租发
 * 带标注的心跳——报告当前步骤、最近语义进展、实际无进展时长，不冒充业务推进；
 * 重复同一句语义内容不重置无进展时钟、不重复上报；无进展超阈值本地告警（只诊断，
 * 不自动重放）。串行化发送，cancel 透传。 */
class ProgressForwarder {
  /** 最近一次语义进展内容（业务事实）；心跳续租不改变它 */
  private semantic: { stage?: string; current?: number; total?: number; message?: string } = { stage: 'running' }
  /** 最近一次语义进展时刻（Date.now()）——「实际无进展时长」的基准 */
  private semanticAt = Date.now()
  private lastSentAt = 0
  private chain: Promise<void> = Promise.resolve()
  private timer: ReturnType<typeof setInterval> | null = null
  private cloudOffline = false
  /** 无进展告警是否已发出（语义进展后重置；每个停滞周期告警一次，避免刷屏） */
  private stalledWarned = false
  cancelled = false
  authorityLost = false

  constructor(
    private readonly api: ApiClient,
    private readonly invocationId: string,
    private readonly claimToken: string,
    private readonly intervalMs: number,
    private readonly onCancel: () => void,
    private readonly emit: (msg: string) => void,
    private readonly noProgressWarnMs: number = NO_PROGRESS_WARN_DEFAULT_MS,
  ) {}

  start(): void {
    this.timer = setInterval(() => {
      if (Date.now() - this.lastSentAt >= this.intervalMs) {
        this.renew()
      }
    }, this.intervalMs)
  }

  stop(): void {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  }

  /** 业务语义进展：内容有变化才推进语义时钟并入队一次发送；重复同一句不重报、不重置时钟。
   *  快照在 push 时固定（CodeReview 2026-10-21：此前闭包在队列执行时才读 this.semantic，
   *  连续 push A、B 实际发送 B、B——队列积压时中间步骤被合并覆盖）；去重判断同样基于
   *  push 时刻的 this.semantic 与本次 update 原文，字段全为基元，无共享可变对象。 */
  push(update: { stage?: string; current?: number; total?: number; message?: string }): void {
    if (!this.isSemanticAdvance(update)) return
    this.semantic = { ...this.semantic, ...update }
    this.semanticAt = Date.now()
    this.stalledWarned = false
    const snapshot = { ...this.semantic }
    this.chain = this.chain.then(() => this.doSend(snapshot))
  }

  /** 等待所有已入队进度发送完成（终态前 flush） */
  async flush(): Promise<void> {
    await this.chain
  }

  /** update 是否携带新语义：任一定义字段与最近语义快照不同才算；全等/空更新不算推进 */
  private isSemanticAdvance(update: { stage?: string; current?: number; total?: number; message?: string }): boolean {
    for (const key of ['stage', 'current', 'total', 'message'] as const) {
      const value = update[key]
      if (value !== undefined && this.semantic[key] !== value) return true
    }
    return false
  }

  /** 心跳续租：无新语义的租约续期，消息显式标注（心跳续租 + 无新进展时长）；停滞超阈值时本地告警一次 */
  private renew(): void {
    const now = Date.now()
    const noProgressMs = now - this.semanticAt
    if (noProgressMs >= this.noProgressWarnMs && !this.stalledWarned) {
      this.stalledWarned = true
      this.emit(
        `[无进展告警] invocation ${this.invocationId} 已 ${Math.floor(noProgressMs / 1000)}s 无业务语义进展` +
          `（当前步骤 ${this.semantic.stage ?? '-'}，最近进展：${this.semantic.message ?? '尚未收到'}）` +
          `——心跳续租仅证明上报通路活跃，不代表业务推进；不自动重放，等待执行终态或人工诊断`,
      )
    }
    this.chain = this.chain.then(() => this.doSend(this.heartbeatPayload(now)))
  }

  /** 心跳 payload：报告当前步骤、最近语义进展、实际无进展时长；超阈值附加告警标注 */
  private heartbeatPayload(now: number): { stage?: string; current?: number; total?: number; message?: string } {
    const noProgressSec = Math.max(0, Math.floor((now - this.semanticAt) / 1000))
    const base = this.semantic.message
      ?? (this.semantic.stage && this.semantic.stage !== 'running' ? `当前步骤 ${this.semantic.stage}` : '尚未收到业务进展')
    const message =
      now - this.semanticAt >= this.noProgressWarnMs
        ? `${base}（心跳续租，无新进展 ${noProgressSec}s，已超过告警阈值 ${Math.round(this.noProgressWarnMs / 1000)}s）`
        : `${base}（心跳续租，无新进展 ${noProgressSec}s）`
    return { stage: this.semantic.stage, current: this.semantic.current, total: this.semantic.total, message }
  }

  private async doSend(payload: { stage?: string; current?: number; total?: number; message?: string }): Promise<void> {
    if (this.cancelled || this.authorityLost) return
    try {
      const ack = await this.api.progress(this.invocationId, {
        claim_token: this.claimToken,
        stage: payload.stage,
        current: payload.current,
        total: payload.total,
        message: payload.message,
      })
      this.lastSentAt = Date.now()
      if (this.cloudOffline) {
        this.cloudOffline = false
        this.emit('云端连接已恢复（进度回传）')
      }
      if (ack.cancel && !this.cancelled) {
        this.cancelled = true
        this.emit('收到云端取消请求，协作式中止')
        this.onCancel()
      }
    } catch (err) {
      if (err instanceof DeviceRevokedError || (err instanceof ApiError && [401, 403, 404, 409].includes(err.status))) {
        this.authorityLost = true
        this.emit('云端已拒绝当前执行权，停止续租并协作式中止；已发生的效果仍需回报')
        this.stop()
        this.onCancel()
        return
      }
      if (isRetryableTransportError(err)) {
        // 断线策略：进度丢失可容忍，继续本地执行，终态会重试回传
        if (!this.cloudOffline) {
          this.cloudOffline = true
          this.emit('云端连接中断（进度暂无法回传，本地继续执行）')
        }
        return
      }
      logError(`进度回传失败: ${err instanceof Error ? err.message : String(err)}`)
    }
  }
}

export async function runInvocation(inv: ClaimedInvocation, deps: RunnerDeps): Promise<void> {
  const emit = deps.onEvent ?? logInfo
  const retryBase = deps.retryBaseMs ?? 1_000
  const retryMax = deps.retryMaxMs ?? 30_000

  // 桌面锁 resource_key 必填（缺失即接线错误，启动即抛——不静默落到共享默认值）
  if (!deps.desktopResourceKey) {
    throw new Error('RunnerDeps.desktopResourceKey 缺失：桌面资源锁 resource_key 必须由调用方（机器作用域派生）显式传入')
  }

  const protocolVersion = inv.arguments['protocol_version']
  const isV2Invocation = (typeof protocolVersion === 'number' && protocolVersion === 2) || inv.tool_name.endsWith('_v2')
  const requestId = typeof inv.arguments['request_id'] === 'string' ? (inv.arguments['request_id'] as string) : ''
  const v2StrArg = (key: string): string | undefined => {
    const v = inv.arguments[key]
    return typeof v === 'string' ? v : undefined
  }

  // v2 结果 outbox：与 PollLoop 启动重投共用实例（deps 注入），缺省按数据目录派生
  const dataDir = deps.runtimeDataDir ?? runtimeHomeDir()
  const outbox = deps.resultOutbox ?? new ResultOutbox(resultOutboxDir(dataDir))

  /** 旧链路终态回传（/result）：payload 逐键显式构造——键集与顺序和改造前一致，
   *  FinalResult 的 v2 专用字段绝不进入旧路径（逐字节兼容，含计费语义） */
  const sendFinalResultLegacy = async (final: FinalResult): Promise<OutboxOutcome> => {
    const payload: InvocationResultPayload = {
      claim_token: inv.claim_token,
      success: final.success,
      code: final.code,
      message: final.message,
      effect: final.effect,
      data: final.data,
      retryable: final.retryable,
    }
    let entry: OutboxEntry
    try {
      entry = outbox.saveLegacy(inv.invocation_id, payload)
    } catch {
      logError(`invocation ${inv.invocation_id} v1 outbox 落盘失败，直接发送原结果一次（无重启保障）`)
      try { await deps.api.result(inv.invocation_id, payload); return 'acked' } catch {
        logError(`invocation ${inv.invocation_id} v1 原结果未获 ACK 且无法持久化，需核对原调用`)
        return 'retry-exhausted'
      }
    }
    return deliverOutboxEntry(deps.api, outbox, entry, {
      retryBaseMs: retryBase,
      retryMaxMs: retryMax,
      shutdownSignal: deps.shutdownSignal,
      emit,
    })
  }

  /** v2 终态回传（operation-result）：先原子落 result outbox 再发送；仅 2xx ACK 删条目（R21），
   *  确定性 4xx 保留条目并标记 gave_up（停止主动重试、永不删除），5xx/断网退避重试
   *  （详见 resultOutbox.deliverOutboxEntry） */
  const sendFinalResultV2 = async (final: FinalResult): Promise<OutboxOutcome> => {
    const payload: OperationResultPayload = {
      claim_token: inv.claim_token,
      request_id: requestId,
      permit_id: final.permit_id,
      permit_token: final.permit_token,
      effect: final.effect ?? 'none',
      phase: final.phase ?? 'prepared',
      safe_to_retry: final.safe_to_retry ?? final.retryable ?? false,
      evidence_ref: final.evidence_ref,
      success: final.success,
      code: final.code,
      message: final.message,
      data: final.data,
      retryable: final.safe_to_retry ?? final.retryable ?? false,
    }
    let entry: OutboxEntry | null = null
    try {
      outbox!.save(inv.invocation_id, payload)
      entry = outbox!.load(inv.invocation_id)
    } catch (err) {
      logError(`invocation ${inv.invocation_id} v2 outbox 落盘失败: ${err instanceof Error ? err.message : String(err)}`)
    }
    if (!entry) {
      // outbox 不可写（磁盘/目录异常）：fail-loud 直发一次，结果可能丢失，但不静默吞终态
      logError(`invocation ${inv.invocation_id} v2 终态无本地 outbox 保障，直接发送`)
      try {
        await deps.api.operationResult(inv.invocation_id, payload)
        emit(`invocation ${inv.invocation_id} v2 终态已直发成功（无 outbox 保障）`)
        return 'acked'
      } catch (err) {
        logError(`invocation ${inv.invocation_id} v2 终态直发失败: ${err instanceof Error ? err.message : String(err)}`)
        return 'retry-exhausted'
      }
    }
    return deliverOutboxEntry(deps.api, outbox!, entry, {
      retryBaseMs: retryBase,
      retryMaxMs: retryMax,
      shutdownSignal: deps.shutdownSignal,
      emit,
    })
  }

  const sendFinalResult = async (result: FinalResult, uncertainReceipt = false): Promise<void> => {
    const outcome = await (isV2Invocation ? sendFinalResultV2(result) : sendFinalResultLegacy(result))
    deps.onLocalResult?.(outcome !== 'acked' || result.effect === 'unknown' || result.phase === 'unknown' || uncertainReceipt ? 'unconfirmed'
      : result.code === 'CANCELLED' ? 'cancelled' : result.success ? 'succeeded' : 'failed')
  }

  // 0. Provider 路由：invocation 级 provider_key（服务端旧数据无该字段 → 设备默认 boss，现状不变）。
  const providerKey = inv.provider ?? 'boss-recruiting'
  const isRecoveryObservation = providerKey === 'runtime-recovery'
  const manifest = deps.manifests?.[providerKey] ?? getProviderManifest(providerKey)
  if (!manifest || (isRecoveryObservation ? !deps.recoveryObservation : !deps.providers.has(providerKey))) {
    emit(`invocation ${inv.invocation_id} provider=${providerKey} 未安装或未配置入口，拒绝执行`)
    await sendFinalResult({
      success: false,
      code: 'PROVIDER_NOT_AVAILABLE',
      message: `Provider ${providerKey} 未安装或未配置入口`,
      effect: 'none',
      retryable: true,
      phase: 'prepared',
      safe_to_retry: true,
    })
    return
  }
  const writeTool = isWriteToolFor(manifest, inv.tool_name)

  // 0.5 v2 能力门禁：v2 invocation 只派给协商通过的 Provider；能力缺失直接拒绝，不降级旧 tool
  if (isV2Invocation && !(manifest.protocol_version >= 2 && manifest.shared_lock_capable)) {
    emit(
      `invocation ${inv.invocation_id} provider=${providerKey} 不支持 v2 操作协议` +
        `（protocol_version=${manifest.protocol_version} shared_lock_capable=${manifest.shared_lock_capable}），拒绝执行`,
    )
    await sendFinalResult({
      success: false,
      code: 'PROTOCOL_NOT_SUPPORTED',
      message: `Provider ${providerKey} 不支持 v2 操作协议（manifest protocol_version=${manifest.protocol_version}, shared_lock_capable=${manifest.shared_lock_capable}）`,
      effect: 'none',
      retryable: false,
      phase: 'prepared',
      safe_to_retry: false,
    })
    return
  }

  // 1. manifest 校验：tool_name 不在该 Provider 受信清单 → 直接回 TOOL_NOT_ALLOWED（规格 §4 决策）
  if (!isToolAllowedFor(manifest, inv.tool_name)) {
    emit(`invocation ${inv.invocation_id} tool=${inv.tool_name} 不在受信 manifest，拒绝执行`)
    await sendFinalResult({
      success: false,
      code: 'TOOL_NOT_ALLOWED',
      message: `工具 ${inv.tool_name} 不在本地受信 manifest 清单内`,
      effect: 'none',
      retryable: false,
      phase: 'prepared',
      safe_to_retry: false,
    })
    return
  }

  // 2. started（幂等，网络重试；失败则放弃执行——写动作未开始无副作用，租约过期云端回收）
  // Phase 5 调用层分段计时（2026-10-20）：started 回传 / 桌面锁等待 / 锁内前置（Provider
  // 就绪：取消复验、会话复核、写许可、journal）/ Provider 调用本体，结束输出 [runtime-perf] 单行；
  // desktopCheck 本体不计时（Phase 1 进程内化消除，其耗时经 Phase 6 真机观察核对）。
  // 只记毫秒数与工具名，不记参数/页面内容（与 [boss-perf] 同口径）。-1 = 该段未发生。
  const phase = { startedMs: -1, lockWaitMs: -1, lockPrepMs: -1, providerCallMs: -1 }
  {
    const startedT0 = Date.now()
    let backoff = retryBase
    for (;;) {
      if (deps.shutdownSignal?.aborted) return
      try {
        await deps.api.started(inv.invocation_id, inv.claim_token, deps.shutdownSignal)
        break
      } catch (err) {
        if (!isRetryableTransportError(err)) {
          logError(`invocation ${inv.invocation_id} started 未获接纳，未执行 Provider${err instanceof ApiError ? ` HTTP ${err.status}` : err instanceof DeviceRevokedError ? '（设备已撤销）' : ''}`)
          return
        }
        const delay = Math.max(backoff, err instanceof ApiError ? err.retryAfterMs ?? 0 : 0)
        emit(`started 暂不可用，${delay}ms 后重传原请求`)
        const proceed = await backoffSleep(delay, deps.shutdownSignal)
        if (!proceed) return
        backoff = Math.min(backoff * 2, retryMax)
      }
    }
    phase.startedMs = Date.now() - startedT0
  }
  emit(`invocation ${inv.invocation_id} 已开始执行 tool=${inv.tool_name}`)

  // 3. 锁屏检测（写动作前置；规格 §6）
  if (writeTool) {
    const interactive = await deps.desktopCheck()
    if (!interactive) {
      await sendFinalResult({
        success: false,
        code: 'DESKTOP_NOT_INTERACTIVE',
        message: 'Windows 桌面锁屏或不可交互，请解锁后重试',
        effect: 'none',
        retryable: true,
        phase: 'prepared',
        safe_to_retry: true,
      })
      return
    }
  }

  // 4. Provider 调用（进度转发 + 取消 + shutdown 中止 + 桌面资源仲裁）
  const provider: Pick<ProviderManager, 'callTool'> & Partial<Pick<ProviderManager, 'prepareExecution'>> = isRecoveryObservation ? deps.recoveryObservation! : deps.providers.get(providerKey)
  const lockName = desktopLockName(deps.desktopResourceKey)
  const abortController = new AbortController()
  if (deps.shutdownSignal?.aborted) abortController.abort()
  const onShutdownAbort = () => abortController.abort()
  deps.shutdownSignal?.addEventListener('abort', onShutdownAbort, { once: true })

  const forwarder = new ProgressForwarder(
    deps.api,
    inv.invocation_id,
    inv.claim_token,
    deps.progressIntervalMs ?? 2_000,
    () => abortController.abort(),
    emit,
    deps.noProgressWarnMs ?? NO_PROGRESS_WARN_DEFAULT_MS,
  )
  // forwarder 先于锁启动：锁等待期间持续续租租约并感知取消（R20 取消状态复验的数据来源）
  forwarder.start()

  let permit: WritePermit | null = null
  /** v2 写动作锁内前置失败终态（未开始输入，effect none）；终态回传在锁释放后进行 */
  let lockPreabort: FinalResult | null = null
  /** 前置失败终态构造：未执行到输入一律 none/prepared；已签发许可附身份（服务端按
   *  R22 ①「effect=none 且 phase=prepared → release」释放额度，避免只剩清扫一条路） */
  const preabortFinal = (final: FinalResult): FinalResult => ({
    effect: 'none',
    phase: 'prepared',
    ...final,
    ...(permit ? { permit_id: permit.permitId, permit_token: permit.permitToken } : {}),
  })

  let settled: Record<string, unknown> | null = null
  let callError: Error | null = null
  let lockBusy = false
  let providerStarted = false
  let lockEnterMs = Date.now()
  const notifyDesktopPhase = (desktopPhase: DesktopPhase) => {
    try { deps.onDesktopPhase?.(inv.invocation_id, desktopPhase) } catch { /* Advisory execution summary. */ }
  }
  try {
    // started has been accepted and the forwarder renews the lease during slow disk reads.
    // Plugin integrity is established before acquiring the desktop or requesting a write permit.
    await provider.prepareExecution?.()
    lockEnterMs = Date.now()
    // 桌面资源仲裁入口：全部 Provider（含旧 boss 链路）的 tool call 都持锁执行，不改 MCP 契约；
    // 等待超时按未提交处理回 DESKTOP_RESOURCE_BUSY（绝不复用旧 'BUSY' 码，避免误触发云端旧弹层自愈）。
    // v2 写动作的许可/journal 全部移入锁内（R20）：锁等待最长 120s 会耗尽 90s 本地许可有效期，
    // 等待期间不得发起 writeAuthorize；锁内顺序固定为 取消复验 → writeAuthorize → 许可防御检查
    //（单调时钟）→ journal fsync → 防御复验 → provider 调用，任一失败禁止执行（effect none）。
    // 并行作业（契约 2.20）：声明 parallel 的工具不取桌面锁，锁内前置与 Provider 调用同序直接执行。
    const enterLock = deps.parallel === true
      ? (body: () => Promise<Record<string, unknown> | null>) => body()
      : async (body: () => Promise<Record<string, unknown> | null>) => {
        notifyDesktopPhase('waiting')
        try {
          return await withDesktopLock(lockName, () => {
            notifyDesktopPhase('holding')
            return body()
          }, { timeoutMs: deps.desktopLockTimeoutMs, signal: abortController.signal,
            onOccupancy: deps.onDesktopOccupancy })
        } finally {
          notifyDesktopPhase('reporting')
        }
      }
    if (abortController.signal.aborted) {
      lockPreabort = preabortFinal({ success: false, code: forwarder.authorityLost ? 'EXECUTION_AUTHORITY_LOST' : 'CANCELLED',
        message: '执行已停止，未开始 Provider 调用', retryable: false, safe_to_retry: false })
    } else settled = await enterLock(
      async () => {
        const lockAcquiredMs = Date.now()
        phase.lockWaitMs = lockAcquiredMs - lockEnterMs
        await forwarder.flush()
        if (abortController.signal.aborted) {
          lockPreabort = preabortFinal({
            success: false,
            code: forwarder.authorityLost ? 'EXECUTION_AUTHORITY_LOST' : 'CANCELLED',
            message: '执行已停止，未开始 Provider 调用',
            retryable: false,
            safe_to_retry: false,
          })
          return null
        }
        if (isV2Invocation && writeTool) {
          // 取消状态复验（R20）：flush 让等待期最后一批进度 ACK 先落地，再读取消标志；
          // 已被取消/关闭则不申请许可、不执行（effect none，可重试语义与取消分支一致收敛）
          await forwarder.flush()
          if (forwarder.cancelled || deps.shutdownSignal?.aborted) {
            lockPreabort = preabortFinal({
              success: false,
              code: 'CANCELLED',
              message: '云端请求取消（许可申请前复验），未开始执行',
              retryable: true,
              safe_to_retry: true,
            })
            return null
          }
          // 会话任务锁内复核（§7 顺序 4）：重新观察会话/比对决策水位在许可申请
          // 之前完成——复核不通过或观察失败均不得发送（旧决策由 supersede 作废）
          if (deps.sessionPrecheck) {
            try {
              await deps.sessionPrecheck()
            } catch (err) {
              const code = err instanceof SessionPrecheckError ? err.code : 'SESSION_PRERECHECK_FAILED'
              emit(`invocation ${inv.invocation_id} 会话任务锁内复核未通过（${code}），不执行`)
              lockPreabort = preabortFinal({
                success: false,
                code: 'SESSION_PRERECHECK_BLOCKED',
                message: `发送前会话复核未通过: ${err instanceof Error ? err.message : String(err)}`,
                retryable: false,
                safe_to_retry: false,
              })
              return null
            }
          }
          try {
            permit = await acquireWritePermit(
              deps.api,
              inv.invocation_id,
              {
                claim_token: inv.claim_token,
                request_id: requestId,
                target_version: v2StrArg('target_version'),
                payload_hash: v2StrArg('payload_hash'),
              },
              { localCapMs: deps.permitLocalCapMs },
            )
          } catch (err) {
            if (err instanceof PermitAcquireError) {
              emit(
                `invocation ${inv.invocation_id} 写动作许可未获得（${err.code}${err.serverCode ? `/${err.serverCode}` : ''}），不执行`,
              )
              lockPreabort = preabortFinal({
                success: false,
                code: err.code,
                message: err.message,
                retryable: err.retryable,
                safe_to_retry: err.retryable,
              })
              return null
            }
            throw err
          }
          emit(`invocation ${inv.invocation_id} 已获得写动作许可 permit_id=${permit.permitId}（本地有效期 ${Math.round(permit.msRemaining())}ms）`)
          // 许可到手：先做单调时钟防御检查，再把 permit_id + payload_hash 持久进 journal
          // （含 fsync）再执行；fsync 失败 → 禁止执行（无证据链宁可不发送）
          if (!permit.isValid()) {
            emit(`invocation ${inv.invocation_id} 写动作许可在输入开始前已过期（本地单调时钟），不执行`)
            lockPreabort = preabortFinal({
              success: false,
              code: 'PERMIT_UNAVAILABLE',
              message: '写动作许可在输入开始前已过期（本地单调时钟上限），不执行',
              retryable: true,
              safe_to_retry: true,
            })
            return null
          }
          try {
            appendJournalEntry(dataDir, {
              ts: new Date().toISOString(),
              invocation_id: inv.invocation_id,
              request_id: requestId,
              permit_id: permit.permitId,
              payload_hash: v2StrArg('payload_hash'),
              operation: v2StrArg('operation'),
              phase: 'may_have_started',
            })
          } catch (err) {
            if (err instanceof JournalWriteError) {
              logError(`invocation ${inv.invocation_id} ${err.message}`)
              lockPreabort = preabortFinal({
                success: false,
                code: 'JOURNAL_WRITE_FAILED',
                message: err.message,
                retryable: false,
                safe_to_retry: false,
              })
              return null
            }
            throw err
          }
          // journal fsync 后、provider 调用前的最后一次防御复验（单调时钟；过期即中止，
          // provider 零调用）
          if (!permit.isValid()) {
            emit(`invocation ${inv.invocation_id} 写动作许可在 journal 落盘后已过期（本地单调时钟），不执行`)
            lockPreabort = preabortFinal({
              success: false,
              code: 'PERMIT_UNAVAILABLE',
              message: '写动作许可在 journal 落盘后已过期（本地单调时钟上限），不执行',
              retryable: true,
              safe_to_retry: true,
            })
            return null
          }
        }
        // v2 写动作把 permit handle 注入 Provider 调用参数（v2 契约：受控操作接收本地已校验许可）
        let callArgs: Record<string, unknown> = permit
          ? { ...inv.arguments, permit_id: permit.permitId, permit_token: permit.permitToken }
          : inv.arguments
        // 只向标准结果通道的已协商调用发送 MCP 元数据。
        let requestMeta: Record<string, unknown> | undefined = !isV2Invocation && inv.receipt_version === '1.1'
          ? { 'aidwork/receipt_version': inv.receipt_version }
          : undefined
        if (permit && deps.prepareProviderCall) {
          try {
            callArgs = await deps.prepareProviderCall(inv, permit, abortController.signal)
            if (!permit.isValid() || abortController.signal.aborted) throw new Error('发送许可或执行已失效')
          } catch {
            lockPreabort = preabortFinal({
              success: false,
              code: 'PROVIDER_PREPARATION_FAILED',
              message: '发送载荷或写入许可未通过执行前核验，未执行发送',
              retryable: false,
              safe_to_retry: true,
            })
            return null
          }
        }
        // R9/R10 停止动作前最后复判（契约「停止与接续」）：started 幂等重发会让服务端
        // 再次执行「scope 原调用已全部可信终态 → 停止无需派发」复判。明确响应分派：
        // 404/409（服务端判定已可信终态）或 401/403/撤销（执行权失效）→ 不执行受管
        // 停止（服务端按既有 superseded 路径落终态并接续）；明确放行（2xx）→ 照常
        // 受管停止。R10：传输失败（响应未送达，执行状态未知）不得当作「继续停止」——
        // 歧义态下关闭受管资源有真实损害。/started 以 claim_token 幂等可安全重发，
        // 沿既有传输重试机制（isRetryableTransportError + 退避）有界重试；重试耗尽
        // 仍无明确响应 → 不执行受管停止（宁可少关不误关），按既有 stop-unproven
        // 形态如实回传（服务端按现状走核对，不产生假完成）。
        if (isRecoveryObservation && Number(inv.arguments['version']) === 3) {
          await forwarder.flush()
          let precheckSettled: 'skip-stop' | 'confirmed-running' | null = null
          let backoff = retryBase
          for (let attempt = 0; attempt < STOP_PRECHECK_ATTEMPTS; attempt++) {
            try {
              await deps.api.started(inv.invocation_id, inv.claim_token, deps.shutdownSignal)
              precheckSettled = 'confirmed-running'
              break
            } catch (err) {
              if (
                err instanceof DeviceRevokedError ||
                (err instanceof ApiError && [401, 403, 404, 409].includes(err.status))
              ) {
                precheckSettled = 'skip-stop'
                break
              }
              if (!isRetryableTransportError(err) || attempt === STOP_PRECHECK_ATTEMPTS - 1) break
              const delay = Math.max(backoff, err instanceof ApiError ? err.retryAfterMs ?? 0 : 0)
              emit(`invocation ${inv.invocation_id} 停止前复判传输未确认，${delay}ms 后重发原请求`)
              if (!(await backoffSleep(delay, deps.shutdownSignal))) break
              backoff = Math.min(backoff * 2, retryMax)
            }
          }
          if (precheckSettled === 'skip-stop') {
            emit(`invocation ${inv.invocation_id} 停止前复判未获接纳：停止已被原调用可信回执取代，不执行受管停止`)
            lockPreabort = preabortFinal({
              success: false,
              code: 'CANCELLED',
              message: '停止已被原调用可信回执取代（执行已停稳），未执行受管停止',
              retryable: false,
              safe_to_retry: false,
            })
            return null
          }
          if (precheckSettled === null) {
            emit(`invocation ${inv.invocation_id} 停止前复判传输中断且重试耗尽：执行状态未知，不执行受管停止`)
            lockPreabort = preabortFinal({
              success: false,
              code: 'LOCAL_RECOVERY_STOP_UNPROVED',
              message: '停止前复判无法确认（传输中断重试耗尽），未执行受管停止；请稍后重新核对',
              retryable: true,
              safe_to_retry: true,
            })
            return null
          }
        }
        await deps.beforeProviderCall?.(inv)
        phase.lockPrepMs = Date.now() - lockAcquiredMs
        const providerCallT0 = Date.now()
        let localService: Awaited<ReturnType<NonNullable<RunnerDeps['prepareLocalToolService']>>>
        try {
          if (abortController.signal.aborted) throw new Error('EXECUTION_AUTHORITY_LOST')
          if (deps.prepareLocalToolService) {
            try {
              localService = await deps.prepareLocalToolService(inv, callArgs, abortController.signal)
            } catch {
              if (abortController.signal.aborted) throw new Error('EXECUTION_AUTHORITY_LOST')
              lockPreabort = preabortFinal({ success: false, code: 'WEIXIN_HOST_SERVICES_UNAVAILABLE',
                message: '微信本机服务未能启动，本次操作未执行', retryable: false, safe_to_retry: true })
              return null
            }
            if (localService) {
              callArgs = localService.arguments
              requestMeta = { ...requestMeta, ...localService.requestMeta }
            }
          }
          if (abortController.signal.aborted) throw new Error('EXECUTION_AUTHORITY_LOST')
          providerStarted = true
          return await provider.callTool(inv.tool_name, callArgs, {
            // 并行 lane（契约 2.20）：同 Provider 可与串行调用并发；串行 lane 单飞门不变
            parallel: deps.parallel === true,
            signal: permit ? AbortSignal.any([abortController.signal, AbortSignal.timeout(Math.max(0, Math.floor(permit.msRemaining())))]) : abortController.signal,
            ...(requestMeta ? { requestMeta } : {}),
            onProgress: (p) => {
              const stage = extractStage(p.message)
              forwarder.push({
                stage,
                current: typeof p.progress === 'number' ? Math.round(p.progress) : undefined,
                total: typeof p.total === 'number' ? Math.round(p.total) : undefined,
                message: p.message,
              })
            },
          })
        } finally {
          localService?.close()
          phase.providerCallMs = Date.now() - providerCallT0
        }
      },
    )
  } catch (err) {
    if (err instanceof DesktopLockTimeoutError) {
      lockBusy = true
      phase.lockWaitMs = Date.now() - lockEnterMs
      logError(`invocation ${inv.invocation_id} 桌面资源锁等待超时: ${err.message}`)
    } else {
      callError = err instanceof Error ? err : new Error(String(err))
    }
  } finally {
    forwarder.stop()
    deps.shutdownSignal?.removeEventListener('abort', onShutdownAbort)
    emit(
      `[runtime-perf] invocation=${inv.invocation_id} tool=${inv.tool_name} provider=${providerKey}` +
        ` started_ms=${phase.startedMs} lock_wait_ms=${phase.lockWaitMs} lock_prep_ms=${phase.lockPrepMs} provider_call_ms=${phase.providerCallMs}`,
    )
  }
  await forwarder.flush()

  // 锁内前置失败（取消复验/许可/防御检查/journal）优先于执行结果映射：未开始输入，effect none
  if (lockPreabort) {
    await sendFinalResult(lockPreabort)
    return
  }

  if (callError instanceof ProviderCheckError) {
    await sendFinalResult(preabortFinal({ success: false, code: 'PROVIDER_NOT_AVAILABLE', message: callError.message,
      retryable: false, safe_to_retry: false }))
    return
  }

  // 5. 终态映射（v2 写动作：拿不到可信结果一律 unknown，不可漏为 retryable——§5.3）
  // 执行后 v2 失败回执附 permit 身份（服务端 consume 结算额度）；未执行到输入的失败不附。
  // （permit 在锁内闭包赋值，重读一次恢复联合类型——闭包赋值不参与流分析）
  const finalPermit = permit as WritePermit | null
  const permitFields = finalPermit
    ? { permit_id: finalPermit.permitId, permit_token: finalPermit.permitToken }
    : {}
  const strField = (v: unknown): string | undefined => (typeof v === 'string' ? v : undefined)

  if (forwarder.authorityLost) {
    await sendFinalResult({
      success: false,
      code: 'EXECUTION_AUTHORITY_LOST',
      message: '云端已拒绝当前执行权，已停止；已发动作按原回执核对',
      effect: strField(settled?.['effect']) ?? (providerStarted && writeTool ? 'unknown' : 'none'),
      phase: strField(settled?.['phase']) ?? (providerStarted && writeTool ? 'unknown' : 'prepared'),
      data: settled?.['data'] as Record<string, unknown> | undefined,
      retryable: false,
      safe_to_retry: false,
      ...permitFields,
    })
    return
  }

  if (forwarder.cancelled) {
    // 云端取消优先：协作式中止后回 cancelled 终态（保留已产生的局部 effect）
    await sendFinalResult({
      success: false,
      code: 'CANCELLED',
      message: '云端请求取消，已协作式中止',
      effect: strField(settled?.['effect']) ?? (isV2Invocation && writeTool ? 'unknown' : 'none'),
      retryable: false,
      phase: strField(settled?.['phase']) ?? (isV2Invocation && writeTool ? 'unknown' : 'prepared'),
      safe_to_retry: false,
      ...permitFields,
    })
    return
  }
  if (deps.shutdownSignal?.aborted) {
    // v1 保持 retryable:true（与 HEAD 一致）；v2 写动作未拿到可信结果一律 unknown 且
    // 不可自动重试（§5.3「取消/shutdown 分支未拿到可信结果时写工具一律 unknown」）
    const shutdownRetryable = !(isV2Invocation && writeTool)
    await sendFinalResult({
      success: false,
      code: 'CANCELLED',
      message: 'Runtime 关闭，任务已中止',
      effect: strField(settled?.['effect']) ?? (isV2Invocation && writeTool ? 'unknown' : 'none'),
      retryable: shutdownRetryable,
      phase: strField(settled?.['phase']) ?? (isV2Invocation && writeTool ? 'unknown' : 'prepared'),
      safe_to_retry: shutdownRetryable,
      ...permitFields,
    })
    return
  }
  if (lockBusy) {
    // 仲裁等待超时：动作未开始、无副作用 → effect=none，可重试（R20：许可申请在锁内，
    // 等待超时意味着 writeAuthorize 从未发起，无许可需要收敛）
    await sendFinalResult({
      success: false,
      code: 'DESKTOP_RESOURCE_BUSY',
      message: '等待桌面资源锁超时（其它任务正在使用本机桌面），稍后重试',
      effect: 'none',
      retryable: true,
      phase: 'prepared',
      safe_to_retry: true,
    })
    return
  }
  if (callError) {
    if (callError instanceof ProviderCrashError) {
      // Provider 崩溃：写动作无法证明效果 → EXECUTION_UNKNOWN；只读 → INTERNAL_ERROR（规格 §4）
      if (writeTool) {
        await sendFinalResult({
          success: false,
          code: 'EXECUTION_UNKNOWN',
          message: `Provider 执行中崩溃，无法确认动作效果: ${callError.message}`,
          effect: 'unknown',
          retryable: false,
          phase: 'unknown',
          safe_to_retry: false,
          ...permitFields,
        })
      } else {
        await sendFinalResult({
          success: false,
          code: 'INTERNAL_ERROR',
          message: `Provider 执行中崩溃: ${callError.message}`,
          effect: 'none',
          retryable: true,
          phase: 'prepared',
          safe_to_retry: true,
        })
      }
      return
    }
    await sendFinalResult({
      success: false,
      code: 'INTERNAL_ERROR',
      message: `Provider 调用失败: ${callError.message}`,
      effect: writeTool ? 'unknown' : 'none',
      retryable: !writeTool,
      phase: writeTool ? 'unknown' : 'prepared',
      safe_to_retry: !writeTool,
      ...permitFields,
    })
    return
  }

  const r = settled ?? {}
  const data: Record<string, unknown> = { ...(r['data'] as Record<string, unknown> | undefined) }
  if (typeof r['run_id'] === 'string') data['run_id'] = r['run_id']
  // 契约 2.20 候选「正常结束的事实」：_runtime_completion 是 Runtime Host 保留键——插件
  // 回执同名字段先剥离（Host 唯一附加，防伪造残留），仅 boss Provider 的纯成功路径重加。
  // 写入判据 = 原可信 Provider 结构化终态已到达（settled 非空）+ 执行已退出 + 桌面锁已释放
  //（enterLock 返回的控制流保证）；声明 parallel 的作业不取锁，无法证明锁释放，不写入。
  // 其余全部路径（lockPreabort / 授权丢失 / 取消 / shutdown / 锁超时 / 调用错误）不得写入。
  delete data['_runtime_completion']
  if (providerKey === 'boss-recruiting' && deps.parallel !== true && settled !== null) {
    data['_runtime_completion'] = { version: 1 }
  }
  // 执行回执标准 1.1（2026-11-18）：仅协商调用（领取响应附加 receipt_version）接受扩展。
  // 验证失败（未知版本/形状坏）→ 整块扩展按旧回执语义剥离 + 脱敏诊断；未协商携带 →
  // 剥离（防伪造，同 _runtime_completion 保留键先例）。已协商且两个合法效果值矛盾 →
  // 保留原结果原扩展 + 脱敏诊断（自动恢复按 unknown 判断是 Runner/服务端职责，Runtime
  // 不改写不据此重试）。1.1 回执与 _runtime_completion 共存同一 data，用途不同互不冲突；
  // 1.1 回执、图片与 known_effect 都不替代停稳证明。
  const receiptValidation = validateExecutionReceipt(data, !isV2Invocation && inv.receipt_version === '1.1')
  for (const diagnostic of receiptValidation.diagnostics) {
    logError(`invocation ${inv.invocation_id} 执行回执扩展验证: ${diagnostic}`)
  }
  const contradictoryReceipt = !receiptValidation.strip && data['receipt_version'] === '1.1'
    && receiptEffectContradiction(r['effect'], data['known_effect'])
  if (receiptValidation.strip) {
    for (const key of RECEIPT_DATA_KEYS) delete data[key]
  } else if (contradictoryReceipt) {
    logError(`invocation ${inv.invocation_id} 执行回执效果矛盾: known_effect 与外层 effect 不一致，保留原结果原扩展（自动恢复按 unknown 判断，禁止据此重试写动作）`)
  }
  // v1（旧 /result）：Provider 结果缺 effect 时键缺省——与 HEAD 逐字节一致，不注入默认值
  const rawEffect = strField(r['effect'])
  const rawPhase = r['phase']
  await sendFinalResult({
    success: Boolean(r['success']),
    code: strField(r['code']),
    message: strField(r['message']),
    effect: isV2Invocation ? sanitizeEffect(rawEffect, writeTool) : rawEffect,
    data: Object.keys(data).length > 0 ? data : undefined,
    retryable: typeof r['retryable'] === 'boolean' ? r['retryable'] : undefined,
    // v1 的旧回执允许无 phase；只有 v2 缺失或显式提供非法 phase 才走归一化。
    phase: isV2Invocation || rawPhase !== undefined ? sanitizePhase(strField(rawPhase), writeTool) : undefined,
    safe_to_retry: typeof r['safe_to_retry'] === 'boolean' ? r['safe_to_retry'] : undefined,
    evidence_ref: strField(r['evidence_ref']),
    ...permitFields,
  }, contradictoryReceipt)
}

/** 服务端 effect 枚举（R10）；v2 回执非法/缺失 effect 一律收敛 unknown（防 422 永久拒绝） */
const DELIVERY_EFFECTS = new Set(['none', 'applied', 'unknown'])
/** 服务端 phase 枚举（R10）；v2 回执非法/缺失 phase 按写动作保守收敛 */
const OPERATION_PHASES = new Set(['prepared', 'may_have_started', 'submitted', 'verified', 'unknown'])

function sanitizeEffect(effect: string | undefined, writeTool: boolean): string {
  if (effect !== undefined && DELIVERY_EFFECTS.has(effect)) return effect
  // 缺失按写动作未知处理；非法值（如 v1 残留 'partial'）一律 unknown——不可判 none
  return writeTool || effect !== undefined ? 'unknown' : 'none'
}

function sanitizePhase(phase: string | undefined, writeTool: boolean): string {
  if (phase !== undefined && OPERATION_PHASES.has(phase)) return phase
  return writeTool ? 'unknown' : 'prepared'
}

/** 从 Provider 进度文案提取 stage（boss 约定 "stage message" 首词为 stage） */
function extractStage(message?: string): string | undefined {
  if (!message) return undefined
  const first = message.trim().split(/\s+/)[0]
  return first || undefined
}
