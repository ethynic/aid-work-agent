/** Three-tool DB read facade. Locators identify conversations; they grant no authority. */
import { basename, dirname } from 'node:path'
import { statSync, watch, type FSWatcher } from 'node:fs'
import { CodedOperationError, CancelledError, type ErrorCode, type OpContext } from '../../operations/types.js'
import type { OperationOutcome } from '../../operations/context.js'
import { admitLocaldbVersion, fileIdentity, hash, prepareDecryptedDbs, unavailable,
  type PreparedDecryptedDbs, type PrepareDecryptedParams } from './access.js'
import { readLocalState, writeLocalState } from './matrix.js'
import { checkCancelled, probeCurrentAccount, type CurrentAccount } from './identity.js'
import { probeMonitorLoginState } from './login.js'
import { createDpapiSession } from '../../security/dpapi.js'
import { runLocaldbPy } from './driver.js'
import { normalizeMessages, type RawMessageRow } from './messages.js'
import type { LocaldbReadDeps } from './readSession.js'

export const SESSION_READ_LIMIT = 50
export const SESSION_RESULT_BYTES = 16 * 1024
/** 日期模式每页默认条数（设计 §4.1：每页总数默认 100，预算不足可更少并续页）。 */
export const DAY_READ_LIMIT = 100
export interface AttachmentRead { message_id: number; offset?: number; max_bytes?: number }
interface MonitorBatch { version: 1; targets: { session: string; cursor: string }[]
  wait_for_change_ms?: number; change_token?: string; priority_candidates?: string[] }
export interface SessionReadArgs { sessions?: string[]; cursor?: string; limit?: number; single?: boolean; metadataOnly?: boolean; attachment?: AttachmentRead;
  date?: string; timezone?: string; include_context?: boolean; include_recent_context?: boolean; monitor_batch?: MonitorBatch }
interface Locator { account: string; conversation_id: string }
interface Cursor { account: string; generation: string; single: boolean; scope: string[] | null; state: Record<string, unknown>;
  targets?: ({ conversation_id: string } | { name: string })[] | null; requested?: string[] | null }
/** 日期模式游标（wd1）：绑定账号/代次/会话/UTC 日期范围/背景复合边界/源消息上界/首轮快照与页尾键。 */
interface DayCursor { account: string; generation: string; conversation_id: string; date: string; tz: string;
  include_context: boolean; start: number; end: number; context_start: number | null;
  context_msg_id: number | null; max_msg_id: number; snapshot_at: number;
  last_send_time: number; last_msg_id: number }

function decode(value: string, prefix: string): unknown {
  try { return JSON.parse(Buffer.from(value.slice(prefix.length), 'base64url').toString('utf8')) }
  catch { throw new CodedOperationError('INVALID_ARGUMENT', '会话标识或游标格式无效') }
}
export function sessionLocator(account: string, conversationId: string): string {
  return 'ws1.' + Buffer.from(JSON.stringify({ account, conversation_id: conversationId })).toString('base64url')
}
export function parseSession(value: string, account: string): { conversation_id: string } | { name: string } {
  if (!value.startsWith('ws1.')) return { name: value.trim() }
  const locator = decode(value, 'ws1.') as Locator
  if (!locator || locator.account !== account || typeof locator.conversation_id !== 'string' ||
      !/^[RS]:.+/.test(locator.conversation_id) || locator.conversation_id.length > 512) {
    throw new CodedOperationError('IDENTITY_UNCONFIRMED', '会话标识不属于当前账号或目标无效')
  }
  return { conversation_id: locator.conversation_id }
}
export function validateSessionRead(args: SessionReadArgs): string | null {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return '参数必须是对象'
  if (args.monitor_batch !== undefined) {
    const batch = args.monitor_batch
    if (!batch || batch.version !== 1 || !Array.isArray(batch.targets) || !batch.targets.length || batch.targets.length > 50 ||
        Object.keys(args).some(key => !['monitor_batch', 'limit'].includes(key)) ||
        Object.keys(batch).some(key => !['version', 'targets', 'wait_for_change_ms', 'change_token', 'priority_candidates'].includes(key)) ||
        batch.targets.some(target => !target || Object.keys(target).some(key => !['session', 'cursor'].includes(key)) ||
          typeof target.session !== 'string' || !target.session.startsWith('ws1.') || target.session.length > 2048 ||
          typeof target.cursor !== 'string' || !target.cursor.startsWith('wb1.') || target.cursor.length > 16384) ||
        new Set(batch.targets.map(target => target.session)).size !== batch.targets.length) return '批量监控须提供独立的稳定会话和各自原游标'
    if (batch.priority_candidates !== undefined && (
        batch.wait_for_change_ms !== undefined || !Array.isArray(batch.priority_candidates) ||
        !batch.priority_candidates.length || batch.priority_candidates.length > 500 ||
        batch.priority_candidates.some(value => typeof value !== 'string' || !/^[0-9a-f]{16}$/.test(value)))) return '批量优先提示仅接受1–500个会话指纹'
    if (batch.wait_for_change_ms !== undefined || batch.change_token !== undefined) {
      if (batch.targets.length !== 1 || !Number.isInteger(batch.wait_for_change_ms) ||
          batch.wait_for_change_ms! < 1 || batch.wait_for_change_ms! > 55000 ||
          typeof batch.change_token !== 'string' || !/^[0-9a-f]{64}$/.test(batch.change_token)) return '等待库变化须提供单个原游标、上次变化标记和1–55000毫秒等待时间'
    }
  }
  if (args.sessions !== undefined && (!Array.isArray(args.sessions) || !args.sessions.length || args.sessions.length > 50 ||
      args.sessions.some(value => typeof value !== 'string' || !value.trim() || value.length > (value.startsWith('ws1.') ? 2048 : 100)))) return 'sessions须为1–50个会话名称或读取返回的会话标识'
  if (args.single && args.sessions?.length !== 1) return '单会话读取须提供一个session'
  if (args.include_recent_context !== undefined && typeof args.include_recent_context !== 'boolean') return 'include_recent_context须为布尔值'
  if (args.include_recent_context && (args.single || args.sessions?.length !== 1 ||
      !args.sessions[0]?.startsWith('ws1.') || typeof args.cursor !== 'string' ||
      !args.cursor.startsWith('wb1.'))) return '近期前文需要单个稳定会话标识和原增量游标'
  // 日期模式（设计 §4.1，评审 P1-2）：显式 date 或 wd1 日期游标均按日期模式校验
  // （标准续页只传 cursor）；仅单会话；与附件/纯定位分开使用。
  const dayMode = args.date !== undefined
    || (typeof args.cursor === 'string' && args.cursor.startsWith('wd1.'))
  if (dayMode) {
    if (!args.single || !args.sessions?.[0]?.startsWith('ws1.')) return '日期模式只用于稳定会话标识的单会话读取'
    if (args.date !== undefined && !/^\d{4}-\d{2}-\d{2}$/.test(args.date)) return 'date须为YYYY-MM-DD'
    if (args.timezone !== undefined && (typeof args.timezone !== 'string' || !args.timezone.length || args.timezone.length > 64)) return 'timezone须为IANA时区名'
    if (args.include_context !== undefined && typeof args.include_context !== 'boolean') return 'include_context须为布尔值'
    if (args.attachment !== undefined || args.metadataOnly) return '日期模式与附件/纯定位分开使用'
    if (args.limit !== undefined && (!Number.isInteger(args.limit) || args.limit < 1 || args.limit > DAY_READ_LIMIT)) return `limit须为1–${DAY_READ_LIMIT}的整数`
    if (args.cursor !== undefined) {
      if (typeof args.cursor !== 'string' || !args.cursor.startsWith('wd1.') || args.cursor.length > 16384) return '日期模式只接受日期读取返回的游标（wd1.）'
    }
    return null
  }
  if (args.timezone !== undefined || args.include_context !== undefined) return 'timezone/include_context仅在日期模式可用'
  if (args.limit !== undefined && (!Number.isInteger(args.limit) || args.limit < 1 || args.limit > SESSION_READ_LIMIT)) return 'limit须为1–50的整数（整个响应批次）'
  if (args.cursor !== undefined && (typeof args.cursor !== 'string' || !args.cursor.startsWith('wb1.') || args.cursor.length > 16384)) return 'cursor须为原读取返回的游标'
  if (args.attachment !== undefined) {
    const a = args.attachment
    if (!args.single || args.cursor !== undefined || args.metadataOnly) return '附件读取只用于单会话，不接受cursor或纯定位参数'
    if (!a || typeof a !== 'object' || Array.isArray(a) || Object.keys(a).some(k => !['message_id', 'offset', 'max_bytes'].includes(k)) ||
      !Number.isSafeInteger(a.message_id) || a.message_id < 1 ||
      (a.offset !== undefined && (!Number.isSafeInteger(a.offset) || a.offset < 0)) ||
      (a.max_bytes !== undefined && (!Number.isInteger(a.max_bytes) || a.max_bytes < 1 || a.max_bytes > 8192))) return 'attachment须含正整数message_id，可选offset>=0与max_bytes=1..8192'
  }
  return null
}

/** 正文降级占位（评审三 P2-6）：仅替换超大正文/引用，保留已知身份与小型事实。 */
export function dayPlaceholderMessage(
  placeholder: ReturnType<typeof normalizeMessages>[number],
): Record<string, unknown> {
  // 合成占位正文不可信（评审四 P2-2）：parse_trusted=false 沿服务端 UPSERT
  // 规则保留已保存的可信原文，避免占位文案覆盖真实聊天记录。
  return { ...placeholder,
    parse_trusted: false,
    text: '[该条内容超出单页大小限制，本页返回占位记录并继续后续消息]',
    unreadable_reason: 'MESSAGE_OVER_RESULT_BUDGET' }
}

/**
 * 日期模式读取（设计 §4.1/§4.2）：单会话按 [start,end) 半开 UTC 日期范围
 * keyset 分页；include_context=true 首次带该日零点前最近 100 条背景，与当日
 * 消息按原时间共同分页。首轮固定源消息上界与 snapshot_at，续页/恢复不重取。
 * 日期历史不推进增量（wb1）游标，也不产生自动回复候选。
 */
export async function readSessionDay(
  args: { session: string; date?: string; timezone?: string; include_context?: boolean; limit?: number; cursor?: string },
  ctx: OpContext, deps: LocaldbReadDeps = {},
): Promise<OperationOutcome> {
  const current = await (deps.probeAccountFn ?? probeCurrentAccount)(ctx)
  const target = parseSession(args.session, current.account)
  if (!('conversation_id' in target)) throw new CodedOperationError('INVALID_ARGUMENT', '日期模式需要稳定会话标识（ws1.）')
  const conversationId = target.conversation_id
  const previous = args.cursor ? decode(args.cursor, 'wd1.') as DayCursor : undefined
  if (previous && (previous.account !== current.account || previous.conversation_id !== conversationId)) {
    throw new CodedOperationError('CURSOR_UNSUPPORTED', '日期游标与当前账号或会话不一致，请重新按日期读取')
  }
  if (previous && args.date !== undefined && args.date !== previous.date) {
    throw new CodedOperationError('CURSOR_UNSUPPORTED', '续页日期与原游标范围不一致；省略参数以继承原范围')
  }
  if (previous && args.timezone !== undefined && args.timezone !== previous.tz) {
    throw new CodedOperationError('CURSOR_UNSUPPORTED', '续页时区与原游标范围不一致；省略参数以继承原范围')
  }
  if (previous && args.include_context !== undefined && args.include_context !== previous.include_context) {
    throw new CodedOperationError('CURSOR_UNSUPPORTED', '续页不能改变背景范围；省略参数以继承原值')
  }
  const getState = deps.readStateFn ?? (() => readLocalState(deps.stateDir))
  const putState = deps.writeStateFn ?? (value => writeLocalState(value, deps.stateDir))
  const state = getState()
  const admission = await admitLocaldbVersion(ctx, current, state, { forced: true }, deps)
  const paths = current.dataDir.db_paths!
  if (!paths.message || !paths.user || !paths.session) throw unavailable('会话读取所需本地库不完整')
  const getFileId = deps.fileIdentityFn ?? fileIdentity
  const sourcePaths = [paths.message, paths.user, paths.session]
  const identities = sourcePaths.map(path => getFileId(path))
  const { work, sourceId } = await prepareDecryptedDbs(paths, {
    ctx, current, ...admission, state, getState, putState, workPrefix: 'read-session', tolerateSessionFailure: false, deps,
  })
  let outcome: OperationOutcome | undefined
  let failure: unknown
  try {
    const runPy = deps.runPyFn ?? runLocaldbPy
    const meta = await runPy(['query', '--workdir', work.dir, '--task', 'context', '--account', current.account], { signal: ctx.signal })
    if (!meta.ok || meta.data?.ok !== true || meta.data.self_user_id !== current.account || !Number.isSafeInteger(meta.data.schema_version)) {
      throw new CodedOperationError('IDENTITY_UNCONFIRMED', '当前账号与本地消息身份未确认')
    }
    const generation = hash([sourceId, meta.data.schema_version])
    if (previous && previous.generation !== generation) {
      throw new CodedOperationError('CURSOR_UNSUPPORTED', '原游标的账号、消息库或读取范围已变化；保留原进度后核对')
    }
    let limit = args.limit ?? DAY_READ_LIMIT
    for (;;) {
      const params = ['query', '--workdir', work.dir, '--account', current.account,
        '--task', 'day-messages', '--conv', conversationId, '--limit', String(limit)]
      if (previous) {
        params.push('--start', String(previous.start), '--end', String(previous.end),
          '--max-msg-id', String(previous.max_msg_id))
        // 复合背景边界成对传递；零点前无消息时驱动不返回背景下界（两者皆空），
        // 续页省略背景参数、include_context 仍继承（评审二 P1-1）。
        if (previous.context_start !== null && previous.context_msg_id !== null) {
          params.push('--context-start', String(previous.context_start))
          params.push('--context-msg-id', String(previous.context_msg_id))
        }
        if (previous.include_context) params.push('--include-context')
        params.push('--after-send-time', String(previous.last_send_time), '--after-msg-id', String(previous.last_msg_id))
      } else {
        params.push('--date', args.date!)
        if (args.timezone) params.push('--tz', args.timezone)
        if (args.include_context) params.push('--include-context')
      }
      const raw = await runPy(params, { signal: ctx.signal })
      checkCancelled(ctx.signal)
      const data = raw.data
      if (!raw.ok || !data || data.ok !== true) {
        const code = data?.error === 'CURSOR_STALE' ? 'CURSOR_UNSUPPORTED' : data?.error === 'IDENTITY_UNCONFIRMED' ? 'IDENTITY_UNCONFIRMED'
          : data?.error === 'SCHEMA_UNSUPPORTED' ? 'VERSION_UNSUPPORTED' : data?.error === 'BAD_ARGS' ? 'INVALID_ARGUMENT' : 'LOCALDB_UNAVAILABLE'
        throw new CodedOperationError(code, '日期读取未完成；请按原因恢复后重试', 'none',
          { stage: 'read', cause: data?.error ?? 'DRIVER_UNAVAILABLE', recovery_action: 'retry_original_read' })
      }
      const rows = (Array.isArray(data.messages) ? data.messages : []) as (RawMessageRow & {
        mentions?: unknown[]; mentions_complete?: boolean; sender_name_source?: string })[]
      const byId = new Map(rows.map(row => [row.message_id, row]))
      const base = previous ?? {
        account: current.account, generation, conversation_id: conversationId, date: args.date!,
        tz: args.timezone ?? 'Asia/Shanghai', include_context: args.include_context === true,
        start: data.start_utc as number, end: data.end_utc as number,
        context_start: (data.context_start ?? null) as number | null,
        context_msg_id: (data.context_msg_id ?? null) as number | null,
        max_msg_id: data.max_message_id as number, snapshot_at: data.snapshot_at as number,
        last_send_time: 0, last_msg_id: 0,
      }
      const encodedSize = (value: unknown) => Buffer.byteLength(JSON.stringify(value), 'utf8')
      const decorate = (message: ReturnType<typeof normalizeMessages>[number]) => ({ ...message,
        mentions: byId.get(message.msg_id)?.mentions ?? [], mentions_complete: byId.get(message.msg_id)?.mentions_complete ?? false,
        sender_name_source: byId.get(message.msg_id)?.sender_name_source ?? 'unresolved' })
      // 评审 P1-3：日期模式的取数、归一后顺序、预算裁剪和游标推进必须使用同一
      // 复合键 (send_time, msg_id)——normalizeMessages 的展示排序（同秒按
      // server_id）会破坏 keyset 一致性，这里按 SQL 键重排（仅日期模式）。
      const normalizedAll = normalizeMessages(rows, current.account).map(decorate)
        .sort((a, b) => (a.send_time ?? 0) - (b.send_time ?? 0) || a.msg_id - b.msg_id)
      // 预算内装多少条（设计 §4.3）：按实际编码后的整页大小减少本页消息数；
      // 因页预算未返回的正常消息不推进页尾键；单条超预算输出占位记录并推进该条。
      const pageBudget = SESSION_RESULT_BYTES - 4096
      let used = 0
      let keep = 0
      let placeholder: ReturnType<typeof normalizeMessages>[number] | null = null
      for (const message of normalizedAll) {
        const size = encodedSize(message)
        if (used + size > pageBudget) {
          if (keep === 0) placeholder = message
          break
        }
        used += size
        keep += 1
      }
      let messages: Record<string, unknown>[]
      let lastReturned: { msg_id: number; send_time?: number } | null = null
      if (placeholder !== null) {
        messages = [dayPlaceholderMessage(placeholder)]
        lastReturned = placeholder
      } else {
        messages = normalizedAll.slice(0, keep)
        lastReturned = keep > 0 ? normalizedAll[keep - 1]! : null
      }
      const truncatedByBudget = placeholder !== null || keep < normalizedAll.length
      const hasMore = truncatedByBudget || data.has_more === true
      const cursor: DayCursor = { ...base,
        last_send_time: lastReturned ? (lastReturned.send_time ?? base.start) : base.last_send_time,
        last_msg_id: lastReturned ? lastReturned.msg_id : base.last_msg_id }
      const readWindow = { start_utc: base.start, end_utc: base.end, snapshot_at: base.snapshot_at,
        ...(base.context_start !== null ? { context_start_utc: base.context_start,
          ...(base.context_msg_id !== null ? { context_start_msg_id: base.context_msg_id } : {}) } : {}) }
      const result: Record<string, unknown> = { channel: 'local-db', scope: 'current_account_local_synced', navigated: false,
        self_user_id: current.account, source_generation: generation,
        session: sessionLocator(current.account, conversationId), conversation_id: conversationId,
        date: base.date, timezone: base.tz, include_context: base.include_context,
        read_window: readWindow, messages, has_more: hasMore,
        cursor: 'wd1.' + Buffer.from(JSON.stringify(cursor)).toString('base64url'),
        ...(data.naming_incomplete === true ? { naming_incomplete: true } : {}),
        ...(data.invalid_time_count ? { invalid_time_count: data.invalid_time_count } : {}) }
      if (encodedSize(result) <= SESSION_RESULT_BYTES - 512 || limit === 1 || messages.length === 0) {
        outcome = { message: `已读取会话 ${base.date} 消息 ${messages.length} 条（背景范围见 read_window）`, data: result }
        break
      }
      limit = Math.max(1, Math.floor(limit / 2))
    }
    const after = await (deps.probeAccountFn ?? probeCurrentAccount)(ctx)
    if (after.account !== current.account || after.windowPid !== current.windowPid || after.dataDir.dir !== current.dataDir.dir) throw new CodedOperationError('IDENTITY_UNCONFIRMED', '读取期间当前账号发生变化，未返回结果')
    if (sourceId !== identities[0] || sourcePaths.some((path, index) => getFileId(path) !== identities[index])) throw new CodedOperationError('SNAPSHOT_UNSTABLE', '读取期间源库发生替换，原游标未推进')
    checkCancelled(ctx.signal)
  } catch (error) { failure = error }
  finally {
    if (!work.cleanup()) {
      const data = { cleanup_failed: [{ dir: basename(work.dir), reason: 'remove_failed' }] }
      if (failure) failure = new CodedOperationError(failure instanceof CodedOperationError ? failure.code : failure instanceof CancelledError ? 'CANCELLED' : 'LOCALDB_UNAVAILABLE',
        failure instanceof Error ? failure.message : '会话读取失败', 'none', { ...(failure instanceof CodedOperationError ? failure.data : {}), ...data })
      else Object.assign(outcome!.data!, data)
    }
  }
  if (failure) throw failure
  return outcome!
}

type PrepareSessionSend = (metadata: Record<string, unknown>, snapshot: {
  workDir: string
  windowPid: number
  windowVersion: string
  sourceId: string
  context: Record<string, unknown>
  baseline?: unknown
  assertFresh: (ctx: OpContext) => Promise<void>
}) => Promise<void>

type BusinessMessage = RawMessageRow & {
  mentions?: unknown[]; mentions_complete?: boolean; sender_name_source?: string; baseline?: boolean
}
type RecentContext<T> = { before_msg_id: number; complete: true; messages: T[] }
type BusinessSession<T> = { conversation_id: string; name: string | null; kind: string; messages: T[];
  recent_context?: RecentContext<T> }

function normalizeBusinessMessages(rows: BusinessMessage[], account: string, baseline: boolean) {
  const byId = new Map(rows.map(row => [row.message_id, row]))
  return normalizeMessages(rows, account).map(message => ({ ...message,
    ...(message.content_type === 1011 && message.flag === 32
      ? { side: 'timeline' as const, kind: 'system' as const, system: true, text: '[消息已撤回]' } : {}),
    mentions: byId.get(message.msg_id)?.mentions ?? [],
    mentions_complete: byId.get(message.msg_id)?.mentions_complete ?? false,
    sender_name_source: byId.get(message.msg_id)?.sender_name_source ?? 'unresolved',
    baseline: byId.get(message.msg_id)?.baseline ?? baseline }))
}

type MonitorBatchSource = { index: number; status: 'ok' | 'failed' | 'deferred'; code?: ErrorCode;
  rows: { message: BusinessMessage; anchor: string }[]; has_more?: boolean;
  empty_point?: { after_id: number; anchor: string }; recent_context?: BusinessMessage[] }
type MonitorBatchResult = { index: number; status: MonitorBatchSource['status']; code?: ErrorCode; next_cursor?: string;
  messages?: ReturnType<typeof normalizeBusinessMessages>; has_more?: boolean;
  recent_context?: RecentContext<ReturnType<typeof normalizeBusinessMessages>[number]> }

async function readMonitorBatch(batch: MonitorBatch, limit: number, current: CurrentAccount, generation: string,
  prepared: PreparedDecryptedDbs & { changeToken?: string }, ctx: OpContext, runPy: typeof runLocaldbPy): Promise<OperationOutcome> {
  const valid = new Map<number, { conversation_id: string; state: Cursor['state'] }>()
  const seen = new Set<string>()
  const results: MonitorBatchResult[] = batch.targets.map(({ session, cursor }, index) => {
    try {
      const locator = parseSession(session, current.account)
      const old = decode(cursor, 'wb1.') as Cursor
      if (!('conversation_id' in locator) || !old || old.account !== current.account || old.generation !== generation ||
          old.single !== false || !Array.isArray(old.scope) || old.scope.length !== 1 || old.scope[0] !== locator.conversation_id ||
          !old.state || typeof old.state !== 'object' || seen.has(locator.conversation_id)) {
        return { index, status: 'failed', code: 'CURSOR_UNSUPPORTED' }
      }
      seen.add(locator.conversation_id)
      valid.set(index, { ...locator, state: old.state })
      return { index, status: 'deferred' }
    } catch (error) {
      return { index, status: 'failed', code: error instanceof CodedOperationError ? error.code : 'CURSOR_UNSUPPORTED' }
    }
  })
  const payload = { channel: 'local-db', scope: 'current_account_local_synced', navigated: false,
    self_user_id: current.account, source_generation: generation, monitor_batch: { version: 1, targets: results } }
  if (!valid.size) return { message: '本轮批量监控没有可用的原游标', data: payload }
  const raw = await runPy(['sessions', '--workdir', prepared.work.dir, '--account', current.account], {
    signal: ctx.signal, stdin: JSON.stringify({ account_dir: current.dataDir.dir, limit,
      priority_candidates: batch.priority_candidates,
      monitor_batch: Array.from(valid, ([index, target]) => ({ index, ...target })) }),
  })
  checkCancelled(ctx.signal)
  if (!raw.ok || raw.data?.ok !== true || !Array.isArray(raw.data.monitor_batch)) {
    const error = raw.data?.error
    const code = error === 'IDENTITY_UNCONFIRMED' ? error : error === 'SCHEMA_UNSUPPORTED' ? 'VERSION_UNSUPPORTED' : 'LOCALDB_UNAVAILABLE'
    throw new CodedOperationError(code, '批量监控读取失败，保留原游标', 'none')
  }
  // 转写超时时源库可能没有新写入，本次读取不能作为等待库变化的依据。
  if (raw.data.voice_pending === true) delete prepared.changeToken
  const entries = raw.data.monitor_batch as MonitorBatchSource[]
  function nextCursor(index: number, point: { after_id: number; anchor: string }) {
    const target = valid.get(index)!
    const cursor: Cursor = { account: current.account, generation, single: false, scope: [target.conversation_id],
      requested: null, targets: null, state: { ...target.state, ...point,
        start_fence: target.state.start_fence ?? target.state.after_id } }
    return 'wb1.' + Buffer.from(JSON.stringify(cursor)).toString('base64url')
  }
  const resultBytes = () => Buffer.byteLength(JSON.stringify(payload), 'utf8')
  const fits = () => resultBytes() <= SESSION_RESULT_BYTES - 512
  const increments = entries.filter(entry => entry.rows.length).map(entry => {
    const messages = normalizeBusinessMessages(entry.rows.map(row => row.message), current.account, false)
    // Normalization sorts for display. The next cursor always follows insertion order.
    messages.sort((a, b) => a.msg_id - b.msg_id)
    return { entry, messages, stopped: messages.length !== entry.rows.length }
  })
  for (const entry of entries) {
    if (entry.status === 'failed') results[entry.index] = { index: entry.index, status: 'failed', code: entry.code }
    else if (entry.status === 'ok' && !entry.rows.length) results[entry.index] = { index: entry.index, status: 'ok' }
  }
  let retained = 0
  for (let depth = 0; depth < limit; depth += 1) {
    for (const increment of increments) {
      const { entry, messages } = increment
      if (increment.stopped || depth >= messages.length) continue
      const message = messages[depth]!
      const previous = results[entry.index]!
      results[entry.index] = { index: entry.index, status: 'ok', messages: [...(previous.messages ?? []), message],
        next_cursor: nextCursor(entry.index, { after_id: message.msg_id, anchor: entry.rows[depth]!.anchor }),
        has_more: depth + 1 < messages.length || entry.has_more === true }
      if (!fits()) {
        // A single row that cannot share even the empty batch envelope goes to
        // the original one-target reader so an all-deferred page cannot spin.
        results[entry.index] = retained === 0
          ? { index: entry.index, status: 'failed', code: 'CONTENT_UNAVAILABLE' } : previous
        increment.stopped = true
      } else retained += 1
    }
  }
  const prefixes = increments.flatMap(({ entry }) => {
    const result = results[entry.index]!
    if (!result.messages?.length || !entry.recent_context) return []
    const messages = normalizeBusinessMessages(entry.recent_context, current.account, false)
    if (messages.length !== entry.recent_context.length) return []
    const available = messages.sort((a, b) => b.msg_id - a.msg_id)
    const recent = { before_msg_id: result.messages[0]!.msg_id, complete: true as const, messages: [] as typeof messages }
    result.recent_context = recent
    if (!fits()) {
      delete result.recent_context
      return []
    }
    return [{ result, recent, available, stopped: false }]
  })
  // Give each responding conversation a chance at its nearest preceding message
  // before spending the remaining byte budget deeper in any one conversation.
  for (let depth = 0; depth < limit; depth += 1) {
    for (const prefix of prefixes) {
      if (prefix.stopped || depth >= prefix.available.length) continue
      prefix.recent.messages.unshift(prefix.available[depth]!)
      if (!fits()) {
        prefix.recent.messages.shift()
        prefix.stopped = true
      }
    }
  }
  for (const { result, recent, available } of prefixes) {
    if (available.length && !recent.messages.length) delete result.recent_context
  }
  for (const entry of entries) {
    if (!entry.empty_point) continue
    const result = results[entry.index]!
    result.next_cursor = nextCursor(entry.index, entry.empty_point)
    if (!fits()) delete result.next_cursor
  }
  // Hints only consume unused bytes after the messages, contexts and cursors.
  if (batch.priority_candidates && Array.isArray(raw.data.priority_matches)) {
    const wanted = new Set(batch.priority_candidates)
    const matches: string[] = []
    const remaining = SESSION_RESULT_BYTES - 512 - resultBytes() - Buffer.byteLength(',"priority_matches":[]')
    for (const key of raw.data.priority_matches) {
      if (matches.length >= 50 || (matches.length + 1) * 19 > remaining) break
      if (wanted.delete(key)) matches.push(key)
    }
    if (matches.length) Object.assign(payload.monitor_batch, { priority_matches: matches })
  }
  return { message: '已检查各会话的原游标及增量', data: payload }
}

// A revision is only a wake hint. A missing WAL is a valid revision, but an
// unreadable file cannot certify that the snapshot stayed unchanged.
function messageRevision(current: CurrentAccount): string | undefined {
  const path = current.dataDir.db_paths!.message!
  try {
    const files = [path, path + '-wal'].map(name => {
      const stat = statSync(name, { bigint: true, throwIfNoEntry: false })
      return stat && [stat.ino, stat.birthtimeNs, stat.mtimeNs, stat.ctimeNs, stat.size].map(String)
    })
    return files[0] && hash([current.account, current.windowPid, path, files])
  } catch { return undefined }
}

async function waitForMessageChange(current: CurrentAccount, batch: MonitorBatch, signal: AbortSignal) {
  const { session, cursor } = batch.targets[0]!
  const locator = parseSession(session, current.account)
  const old = decode(cursor, 'wb1.') as Cursor
  if (!('conversation_id' in locator) || old?.account !== current.account || old.single !== false ||
      !Array.isArray(old.scope) || old.scope.length !== 1 || old.scope[0] !== locator.conversation_id) {
    throw new CodedOperationError('CURSOR_UNSUPPORTED', '等待目标与原游标不一致')
  }
  checkCancelled(signal)
  const path = current.dataDir.db_paths!.message!
  const names = [basename(path).toLowerCase(), basename(path).toLowerCase() + '-wal']
  return new Promise<'timeout' | 'changed'>((resolve, reject) => {
    let watcher: FSWatcher | undefined
    const changed = () => messageRevision(current) !== batch.change_token
    const timeout = setTimeout(() => finish(changed() ? 'changed' : 'timeout'), batch.wait_for_change_ms)
    // Some filesystems do not deliver notifications reliably. Stat only the two
    // source files as a fallback; never open or decrypt them in a wait.
    const poll = setInterval(() => { if (changed()) finish('changed') }, 1000)
    const abort = () => finish('cancelled')
    function finish(status: 'changed' | 'timeout' | 'cancelled') {
      clearTimeout(timeout)
      clearInterval(poll)
      watcher?.close()
      signal.removeEventListener('abort', abort)
      if (status === 'cancelled') reject(new CancelledError())
      else resolve(status)
    }
    signal.addEventListener('abort', abort, { once: true })
    try {
      watcher = watch(dirname(path), (_, name) => {
        if (name ? names.includes(name.toLowerCase()) : changed()) finish('changed')
      })
      watcher.on('error', () => watcher?.close())
    } catch { /* Polling remains active when the directory cannot be watched. */ }
    // Check after subscribing to cover writes between capture and registration.
    if (changed()) finish('changed')
  })
}

// Only in-flight monitor captures are shared. A later read, including a send
// confirmation, must never reuse a snapshot whose capture has completed.
type MonitorCapture = {
  changeToken?: string
  result: Promise<PreparedDecryptedDbs>
  controller: AbortController
  readers: number
  waiting: number
}
const monitorCaptures = new WeakMap<LocaldbReadDeps, Map<string, MonitorCapture>>()

async function monitorSnapshot(paths: Parameters<typeof prepareDecryptedDbs>[0], identities: string[],
  params: PrepareDecryptedParams): Promise<PreparedDecryptedDbs & { changeToken?: string }> {
  const { ctx, current, deps } = params
  checkCancelled(ctx.signal)
  const key = JSON.stringify([current.account, current.windowPid, current.dataDir.dir, paths, identities,
    params.version, params.algorithm, params.expected])
  const captures = monitorCaptures.get(deps) ?? new Map<string, MonitorCapture>()
  monitorCaptures.set(deps, captures)
  let capture = captures.get(key)
  if (!capture || capture.controller.signal.aborted) {
    const controller = new AbortController()
    const changeToken = messageRevision(current)
    const crypto = deps.dpapiRunFn ? undefined : createDpapiSession(controller.signal)
    const result = prepareDecryptedDbs(paths, { ...params, ctx: { ...ctx, signal: controller.signal },
      deps: crypto ? { ...deps, dpapiRunFn: crypto.runFn } : deps })
      .finally(() => { if (captures.get(key)?.controller === controller) captures.delete(key) })
      .finally(() => crypto?.close())
    capture = { result, changeToken, controller, readers: 0, waiting: 0 }
    captures.set(key, capture)
  }
  const shared = capture
  shared.readers++
  shared.waiting++
  const cancel = () => { if (--shared.waiting === 0) shared.controller.abort() }
  ctx.signal.addEventListener('abort', cancel, { once: true })
  try {
    const { work, sourceId } = await shared.result
    return { sourceId, changeToken: shared.changeToken, work: { ...work, cleanup: () => --shared.readers > 0 || work.cleanup() } }
  } finally {
    ctx.signal.removeEventListener('abort', cancel)
  }
}

export async function readBusinessSessions(args: SessionReadArgs, ctx: OpContext, deps: LocaldbReadDeps = {},
  prepareSend?: PrepareSessionSend): Promise<OperationOutcome> {
  const attachmentRead = args.single === true && !!args.attachment && !args.cursor
  const probeAccount = deps.probeAccountFn ?? (args.monitor_batch || attachmentRead
    ? (op: OpContext) => probeCurrentAccount(op, { probeLoginStateFn: probeMonitorLoginState })
    : probeCurrentAccount)
  const current = await probeAccount(ctx)
  const previous = args.cursor ? decode(args.cursor, 'wb1.') as Cursor : undefined
  let targets = args.sessions?.map(value => parseSession(value, current.account))
  if (previous) {
    const equal = (a: string[], b: string[]) => a.length === b.length && [...a].sort().every((value, i) => value === [...b].sort()[i])
    if (args.sessions && previous.scope === null || args.sessions && previous.scope &&
        !equal(args.sessions, previous.requested ?? []) &&
        !(targets!.every(target => 'conversation_id' in target) &&
          equal(targets!.map(target => (target as { conversation_id: string }).conversation_id), previous.scope))) {
      throw new CodedOperationError('CURSOR_UNSUPPORTED', '原游标目标与当前会话不一致，未重建基线')
    }
    // A cursor keeps its original stable targets even when names are reused or one DB row is temporarily absent.
    targets = previous.targets ?? previous.scope?.map(conversation_id => ({ conversation_id })) ?? undefined
  }
  const getState = deps.readStateFn ?? (() => readLocalState(deps.stateDir))
  const putState = deps.writeStateFn ?? (value => writeLocalState(value, deps.stateDir))
  const state = getState()
  const admission = await admitLocaldbVersion(ctx, current, state, { forced: true }, deps)
  const paths = current.dataDir.db_paths!
  if (!paths.message || !paths.user || !paths.session) throw unavailable('会话读取所需本地库不完整')
  const getFileId = deps.fileIdentityFn ?? fileIdentity
  const sourcePaths = [paths.message, paths.user, paths.session]
  const identities = sourcePaths.map(path => getFileId(path))
  const params: PrepareDecryptedParams = {
    ctx, current, ...admission, state, getState, putState, workPrefix: 'read-session', tolerateSessionFailure: false, deps,
    combineRequiredDecrypts: !!prepareSend || !!args.monitor_batch || attachmentRead,
  }
  const verifyAccount = async (verificationCtx: OpContext) => {
    const after = await probeAccount(verificationCtx)
    if (after.account !== current.account || after.windowPid !== current.windowPid || after.dataDir.dir !== current.dataDir.dir) throw new CodedOperationError('IDENTITY_UNCONFIRMED', '读取期间当前账号发生变化，未返回结果')
    checkCancelled(verificationCtx.signal)
  }
  if (args.monitor_batch?.wait_for_change_ms) {
    const change_status = await waitForMessageChange(current, args.monitor_batch, ctx.signal)
    await verifyAccount(ctx)
    return { message: '已结束等待本地消息库变化', data: { channel: 'local-db', scope: 'current_account_local_synced',
      navigated: false, self_user_id: current.account, monitor_batch: { version: 1, targets: [], change_status } } }
  }
  const crypto = attachmentRead && !deps.dpapiRunFn ? createDpapiSession(ctx.signal) : undefined
  const prepared: PreparedDecryptedDbs & { changeToken?: string } = args.monitor_batch
    ? await monitorSnapshot(paths, identities, params)
    : crypto
      ? await prepareDecryptedDbs(paths, { ...params, deps: { ...deps, dpapiRunFn: crypto.runFn } }).finally(crypto.close)
      : await prepareDecryptedDbs(paths, params)
  const { work, sourceId } = prepared
  const assertFresh = async (verificationCtx: OpContext) => {
    await verifyAccount(verificationCtx)
    if (sourceId !== identities[0] || sourcePaths.some((path, index) => getFileId(path) !== identities[index])) throw new CodedOperationError('SNAPSHOT_UNSTABLE', '读取期间源库发生替换，原游标未推进')
    checkCancelled(verificationCtx.signal)
  }
  let outcome: OperationOutcome | undefined
  let failure: unknown
  try {
    checkCancelled(ctx.signal)
    const runPy = deps.runPyFn ?? runLocaldbPy
    let limit = args.limit ?? SESSION_READ_LIMIT
    const readPage = async () => {
      const raw = await runPy(['sessions', '--workdir', work.dir, '--account', current.account], {
        signal: ctx.signal, stdin: JSON.stringify({ targets, state: previous?.state, limit: args.attachment ? 1 : limit,
          metadata_only: args.metadataOnly, prepare_send: preparedSend || undefined,
          attachment: args.attachment, account_dir: current.dataDir.dir,
          include_recent_context: args.include_recent_context }),
      })
      checkCancelled(ctx.signal)
      const data = raw.data
      if (!raw.ok || !data || data.ok !== true) {
        const code = data?.error === 'CURSOR_STALE' ? 'CURSOR_UNSUPPORTED' : data?.error === 'IDENTITY_UNCONFIRMED' ? 'IDENTITY_UNCONFIRMED'
          : data?.error === 'SCHEMA_UNSUPPORTED' ? 'VERSION_UNSUPPORTED' : data?.error === 'TARGET_AMBIGUOUS' ? 'TARGET_AMBIGUOUS'
            : data?.error === 'TARGET_NOT_FOUND' ? 'TARGET_NOT_FOUND' : data?.error === 'BAD_ARGS' ? 'INVALID_ARGUMENT' : 'LOCALDB_UNAVAILABLE'
        throw new CodedOperationError(code, '本地库会话读取未完成，原游标未推进；请按原因恢复后继续', 'none',
          { stage: 'read', cause: data?.error ?? 'DRIVER_UNAVAILABLE', recovery_action: 'retry_original_read' })
      }
      return data
    }
    // Attachments and stable send preparation can use the identity already checked by sessions.
    // All cursor reads must verify the source generation before reading a page.
    const preparedSend = prepareSend && args.metadataOnly && args.single && !args.cursor &&
      targets?.length === 1 && 'conversation_id' in targets[0]!
    let preparedPage = attachmentRead || preparedSend ? await readPage() : undefined
    let context: Record<string, unknown> | null
    if (preparedPage) {
      context = attachmentRead ? preparedPage : preparedPage.send_context as Record<string, unknown>
    } else {
      const meta = await runPy(['query', '--workdir', work.dir, '--task', 'context', '--account', current.account], { signal: ctx.signal })
      context = meta.ok ? meta.data : null
    }
    if (context?.ok !== true || context.self_user_id !== current.account || !Number.isSafeInteger(context.schema_version)) {
      throw new CodedOperationError('IDENTITY_UNCONFIRMED', '当前账号与本地消息身份未确认')
    }
    const generation = hash([sourceId, context.schema_version])
    if (previous && (previous.account !== current.account || previous.generation !== generation || previous.single !== !!args.single ||
        !previous.state || typeof previous.state !== 'object')) throw new CodedOperationError('CURSOR_UNSUPPORTED', '原游标的账号、消息库或读取范围已变化；保留原进度后核对')
    let baseline
    if (args.monitor_batch) outcome = await readMonitorBatch(args.monitor_batch, limit, current, generation, prepared, ctx, runPy)
    while (!outcome) {
      const data = preparedPage ?? await readPage()
      preparedPage = undefined
      const selected = data.selected_sessions as string[] | undefined
      if (args.attachment) {
        const id = selected?.[0]
        if (!id) {
          const failed = data.failed as { code: ErrorCode }[] | undefined
          throw new CodedOperationError(failed?.[0]?.code ?? 'TARGET_NOT_FOUND', '附件目标会话尚未定位', 'none',
            { stage: 'resolve', recovery_action: 'resolve_original_session' })
        }
        if (!data.attachment || typeof data.attachment !== 'object') throw unavailable('附件读取未返回原消息结果')
        outcome = { message: '已读取目标消息附件状态', data: { channel: 'local-db', navigated: false,
          source_generation: generation,
          session: sessionLocator(current.account, id), attachment: data.attachment } }
        break
      }
      const rawSessions = data.sessions as BusinessSession<BusinessMessage>[]
      const sessions: (BusinessSession<ReturnType<typeof normalizeBusinessMessages>[number]> & { session: string })[] =
        rawSessions.map(({ recent_context: _recent, ...row }) => ({
        ...row, session: sessionLocator(current.account, row.conversation_id),
        messages: normalizeBusinessMessages(row.messages, current.account, data.baseline === true),
        }))
      const encodeCursor = (cursor: Cursor) => 'wb1.' + Buffer.from(JSON.stringify(cursor)).toString('base64url')
      const failed = data.failed as { target?: { conversation_id: string } | { name: string }; code: ErrorCode; stage?: string }[]
      const scope = targets ? [...new Set([...(previous?.scope ?? []), ...(selected ?? sessions.map(row => row.conversation_id))])] : null
      // Stable locators are recoverable from scope. Repeating all 50 originals in
      // cursor.targets/requested can exceed the result budget even with no messages.
      const stableScope = scope !== null && failed.every(row => row.stage !== 'resolve') &&
        (previous ? previous.requested === null : args.sessions?.every(value => value.startsWith('ws1.')) === true)
      const cursor = encodeCursor({ account: current.account, generation, single: !!args.single, scope,
        targets: stableScope ? null : targets ? [...(selected ?? []).map(conversation_id => ({ conversation_id })),
          ...failed.filter(row => row.stage === 'resolve' && row.target).map(row => row.target!)] : null,
        requested: stableScope ? null : previous?.requested ?? args.sessions ?? null, state: data.state as Record<string, unknown> })
      const pending = (data.pending_sessions as { conversation_id: string; unknown_messages?: {
        msg_id: number; sender_id: string; recovery_point: { after_id: number; anchor: string } }[] }[]).map(row => ({ ...row,
        session: sessionLocator(current.account, row.conversation_id),
        unknown_messages: (row.unknown_messages ?? []).map(({ recovery_point, ...message }) => ({ ...message,
          recovery_cursor: encodeCursor({ account: current.account, generation, single: true, scope: [row.conversation_id],
            targets: [{ conversation_id: row.conversation_id }], state: { ...recovery_point,
              start_fence: (data.state as Record<string, unknown>).start_fence, retry: {}, unresolved: {}, context_after: null } }) })) }))
      const result: Record<string, unknown> = { channel: 'local-db', scope: 'current_account_local_synced', navigated: false,
        self_user_id: current.account, source_generation: generation,
        baseline: data.baseline, history_truncated: data.history_truncated,
        sessions, pending_sessions: pending, failed: data.failed, cursor, has_more: data.has_more }
      if (!args.single && targets) {
        const details = data.session_details as { conversation_id: string; name: string | null; kind: string; peer_platform: string }[] | undefined
        result.resolved_targets = (details ?? []).map(row => ({ session: sessionLocator(current.account, row.conversation_id),
          name: row.name, kind: row.kind, peer_platform: row.peer_platform }))
        if (Buffer.byteLength(JSON.stringify(result), 'utf8') > SESSION_RESULT_BYTES - 512) {
          result.resolved_targets = (details ?? []).map(row => ({ session: sessionLocator(current.account, row.conversation_id) }))
        }
      }
      if (args.single) {
        delete result.sessions
        const row = sessions[0]
        const details = (data.session_details as { conversation_id: string; name: string | null; kind: string; peer_platform: string }[] | undefined)?.[0]
        if (!row && failed.length && (!args.metadataOnly || failed[0]?.stage === 'resolve')) throw new CodedOperationError(failed[0]!.code, '目标会话读取未完成；请核对目标或原消息', 'none', { ...failed[0], recovery_action: 'resolve_original_session' })
        if (!row && !selected?.length) throw new CodedOperationError('TARGET_NOT_FOUND', '本机已同步会话中没有唯一目标')
        const id = row?.conversation_id ?? selected![0]!
        Object.assign(result, { session: sessionLocator(current.account, id), conversation_id: id,
          title: details?.name ?? row?.name ?? null, kind: details?.kind ?? row?.kind, peer_platform: details?.peer_platform ?? 'unknown',
          messages: row?.messages ?? [], new_messages: row?.messages.filter(message => !message.baseline) ?? [] })
      }
      if (args.metadataOnly) {
        baseline = data.send_baseline
        for (const key of ['cursor', 'messages', 'new_messages', 'pending_sessions', 'sessions', 'has_more', 'baseline', 'history_truncated', 'source_generation']) delete result[key]
        result.resolve_only = true
      }
      const baseBytes = Buffer.byteLength(JSON.stringify(result), 'utf8')
      if (baseBytes <= SESSION_RESULT_BYTES - 512) {
        const row = sessions[0]
        const recent = rawSessions[0]?.recent_context
        if (args.include_recent_context && row && recent?.complete === true && Array.isArray(recent.messages)) {
          const messages = normalizeBusinessMessages(recent.messages, current.account, false)
          if (messages.length === recent.messages.length) {
            row.recent_context = { before_msg_id: recent.before_msg_id, complete: true, messages: [] }
            let available = SESSION_RESULT_BYTES - 512 - Buffer.byteLength(JSON.stringify(result), 'utf8')
            const kept = new Set<number>()
            for (const message of [...messages].sort((left, right) => right.msg_id - left.msg_id)) {
              const cost = Buffer.byteLength(JSON.stringify(message), 'utf8') + (kept.size ? 1 : 0)
              if (cost > available) break
              kept.add(message.msg_id)
              available -= cost
            }
            if (available < 0 || (messages.length && !kept.size)) delete row.recent_context
            else row.recent_context.messages = messages.filter(message => kept.has(message.msg_id))
          }
        }
        outcome = { message: args.metadataOnly ? '已定位目标会话' : args.single ? '已读取目标会话' : `已读取${sessions.length}个会话，失败项单列`, data: result }
        break
      }
      if (limit === 1) throw new CodedOperationError('CONTENT_UNAVAILABLE', '单个会话结果或恢复进度超出响应大小；原游标未推进', 'none', { stage: 'read', recovery_action: 'inspect_original_message' })
      limit = Math.max(1, Math.floor(limit / 2))
    }
    if (prepareSend) await prepareSend(outcome.data!, { workDir: work.dir, windowPid: current.windowPid,
      windowVersion: admission.version, sourceId, context, baseline, assertFresh })
    await assertFresh(ctx)
    if (prepared.changeToken && prepared.changeToken === messageRevision(current)) {
      Object.assign(outcome.data!.monitor_batch as object, { change_token: prepared.changeToken })
    }
  } catch (error) { failure = error }
  finally {
    if (!work.cleanup()) {
      const data = { cleanup_failed: [{ dir: basename(work.dir), reason: 'remove_failed' }] }
      if (failure) failure = new CodedOperationError(failure instanceof CodedOperationError ? failure.code : failure instanceof CancelledError ? 'CANCELLED' : 'LOCALDB_UNAVAILABLE',
        failure instanceof Error ? failure.message : '会话读取失败', 'none', { ...(failure instanceof CodedOperationError ? failure.data : {}), ...data })
      else Object.assign(outcome!.data!, data)
    }
  }
  if (failure) throw failure
  return outcome!
}
