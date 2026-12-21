/** Send-only projection and bounded read-only reconciliation; never invokes a UI driver. */
import { createHash } from 'node:crypto'
import { CodedOperationError, type OpContext } from '../../operations/types.js'
import { admitLocaldbVersion, hash, prepareDecryptedDbs, TransientSnapshotCaptureError, unavailable } from './access.js'
import { readLocalState, writeLocalState } from './matrix.js'
import { resolveLocaldbPython, runLocaldbPy } from './driver.js'
import { logLocaldbEvent } from './log.js'
import { checkCancelled, probeCurrentAccount, type CurrentAccount } from './identity.js'
import { wechatTitleBase } from './contactScope.js'
import { resolveFocusConversation } from './unread.js'
import type { LocaldbReadDeps } from './readSession.js'

export interface SendBaseline {
  account: string
  conversationId: string
  baseline: number
  anchor: string
  sourceId: string
  schema: number
}

/** Internal comparison only. Do not pass account or conversation IDs on process command lines. */
export function sessionProbeArgs(plan: Pick<SendBaseline, 'account' | 'conversationId'>, pid: number, version?: string): string[] {
  if (version !== '5.0.13.8035') return []
  const python = resolveLocaldbPython()
  if (!python) return []
  const digest = (value: string) => createHash('sha256').update(value).digest('hex')
  return ['-SessionPython', python, '-SessionPid', String(pid),
    '-SessionScope', digest(plan.account), '-SessionDigest', digest(plan.conversationId)]
}

export interface TextSendReceipt extends SendBaseline {
  version: 1
  text: string
  mentionIds?: string[]
  since: number
  until: number
}
export interface MediaSendReceipt extends SendBaseline {
  version: 1
  kind: 'image' | 'file'
  /** 文件只比较完整文件名；图片没有可证明原字节身份的库字段。 */
  fileName?: string
  since: number
  until: number
}
export type SendReceipt = TextSendReceipt | MediaSendReceipt

export type SendSnapshotQuery = (params: string[]) => Promise<Record<string, unknown>>

/** A bare title needs an unfiltered, unique conversation match with positive WeChat platform evidence. */
export async function canUsePlainWechatTitle(query: SendSnapshotQuery, name: string, account: string, conversationId: string): Promise<boolean> {
  try {
    return await resolveFocusConversation(query, wechatTitleBase(name), account, undefined, undefined, 'wechat-title') === conversationId
  } catch (error) {
    // An incomplete or ambiguous lookup leaves the original marked-title route available.
    if (error instanceof CodedOperationError &&
        ['TARGET_AMBIGUOUS', 'TARGET_NOT_FOUND', 'LOCALDB_UNAVAILABLE', 'VERSION_UNSUPPORTED'].includes(error.code)) return false
    throw error
  }
}

/** Run the sender's exact query contract on an already prepared workdir. */
export function sendSnapshotQuery(workDir: string, ctx: OpContext, local: LocaldbReadDeps): SendSnapshotQuery {
  return async params => {
    checkCancelled(ctx.signal)
    const result = await (local.runPyFn ?? runLocaldbPy)(['query', '--workdir', workDir, ...params], { signal: ctx.signal })
    checkCancelled(ctx.signal)
    if (!result.ok || !result.data) throw unavailable('本地库子进程未完成')
    const value = result.data
    if (value.ok === true) return value
    if (value.error === 'IDENTITY_UNCONFIRMED') throw new CodedOperationError('IDENTITY_UNCONFIRMED', '本人身份映射未确认')
    if (value.error === 'SCHEMA_UNSUPPORTED') throw new CodedOperationError('VERSION_UNSUPPORTED', '本地库 schema 不支持当前读取')
    // Do not expose Python payloads: they can contain message text and account identifiers.
    if (value.error === 'CURSOR_STALE') throw unavailable('发送基线失效，不能确认原发送结果')
    throw unavailable('本地库查询未完成')
  }
}

export async function withSendSnapshot<T>(
  current: CurrentAccount, ctx: OpContext, local: LocaldbReadDeps,
  workPrefix: 'send-baseline' | 'send-verify', fn: (query: SendSnapshotQuery, sourceId: string, version: string) => Promise<T>,
  forcedVersion = false, textVerification = false,
): Promise<T> {
  checkCancelled(ctx.signal)
  const getState = local.readStateFn ?? (() => readLocalState(local.stateDir))
  const putState = local.writeStateFn ?? (state => writeLocalState(state, local.stateDir))
  const state = getState()
  const admission = await admitLocaldbVersion(ctx, current, state, { forced: forcedVersion }, local)
  const paths = current.dataDir.db_paths!
  const prepared = await prepareDecryptedDbs(
    { message: paths.message, user: paths.user, session: textVerification ? null : paths.session },
    { ctx, current, ...admission,
      state, getState, putState, workPrefix, tolerateSessionFailure: true, combineRequiredDecrypts: textVerification, deps: local },
  )
  try {
    return await fn(sendSnapshotQuery(prepared.work.dir, ctx, local), prepared.sourceId, admission.version)
  } finally {
    if (!prepared.work.cleanup()) (local.logFn ?? logLocaldbEvent)({ type: 'db_fallback', stage: 'send-verify', reason: 'remove_failed' })
  }
}

export interface SendCheck {
  status: 'confirmed' | 'unknown'
  reason: 'matched' | 'not_observed' | 'ambiguous' | 'scan_limit'
  pages: number
  rows: number
  untrusted: number
  message_id?: number
  /** 原发送源库代次（hash([sourceId, schema])，凭据事实派生；核对前已验证与当前一致） */
  source_generation: string
  /**
   * 同次核验快照已读到的窗口记录（含各方消息；observed_chat 片段的唯一输入，
   * 不为片段额外读库/轮询）。装不下时截断并置 observed_truncated——片段始终
   * 仅为局部观察（设计 §3.1.1）。
   */
  observed?: Record<string, unknown>[]
  observed_truncated?: boolean
}

/** Bound work per snapshot; a cap is unknown, never evidence that nothing was sent. */
export const SEND_VERIFY_PAGE_SIZE = 50
export const SEND_VERIFY_MAX_PAGES = 20
/** observed 片段窗口行上限（超出部分截断；结果预算在组装侧收敛）。 */
export const OBSERVED_WINDOW_ROW_CAP = 120

function normalizeSendText(text: string): string {
  return text.replace(/\r\n?/g, '\n')
}

export async function verifySendReceipt(receipt: SendReceipt, ctx: OpContext, local: LocaldbReadDeps): Promise<SendCheck> {
  const current = await (local.probeAccountFn ?? probeCurrentAccount)(ctx)
  checkCancelled(ctx.signal)
  if (current.account !== receipt.account) throw new CodedOperationError('IDENTITY_UNCONFIRMED', '发送凭据与当前账号不匹配')
  return withSendSnapshot<SendCheck>(current, ctx, local, 'send-verify', async (query, sourceId) => {
    const meta = await query(['--task', 'context', '--account', current.account])
    if (meta.self_user_id !== receipt.account) throw new CodedOperationError('IDENTITY_UNCONFIRMED', '本人身份映射未确认')
    if (sourceId !== receipt.sourceId || meta.schema_version !== receipt.schema) throw unavailable('源库代际已变化，不能确认原发送结果')
    const sourceGeneration = hash([receipt.sourceId, receipt.schema])
    let after = receipt.baseline
    let anchor = receipt.anchor
    const matches: number[] = []
    const expectedText = 'text' in receipt ? normalizeSendText(receipt.text) : null
    // The stored outbound record can omit one trailing newline from the original send.
    const textWithoutFinalNewline = expectedText?.endsWith('\n') ? expectedText.slice(0, -1) : null
    const newlineMatches: number[] = []
    const diagnostic = { pages: 0, rows: 0, untrusted: 0 }
    const observed: Record<string, unknown>[] = []
    let observedTruncated = false
    for (let page = 0; page < SEND_VERIFY_MAX_PAGES; page++) {
      const res = await query(['--task', 'send-messages', '--conv', receipt.conversationId,
        '--after-id', String(after), ...(after > 0 ? ['--anchor', anchor] : []),
        '--since', String(receipt.since), '--until', String(receipt.until), '--limit', String(SEND_VERIFY_PAGE_SIZE)])
      if (res.conversation_id !== receipt.conversationId || !Array.isArray(res.messages) || res.messages.length > SEND_VERIFY_PAGE_SIZE) throw unavailable('发送核验结果结构无效')
      diagnostic.pages++
      for (const raw of res.messages) {
        if (!raw || typeof raw !== 'object') throw unavailable('发送核验消息结构无效')
        const row = raw as Record<string, unknown>
        if (!Number.isSafeInteger(row.message_id) || (row.message_id as number) <= after || row.conversation_id !== receipt.conversationId) throw unavailable('发送核验水位无效')
        after = row.message_id as number
        diagnostic.rows++
        if (row.trusted !== true) diagnostic.untrusted++
        if (observed.length < OBSERVED_WINDOW_ROW_CAP) observed.push(row)
        else observedTruncated = true
        if (row.sender_id === receipt.account && typeof row.send_time === 'number' &&
            row.send_time >= receipt.since && row.send_time <= receipt.until) {
          if ('text' in receipt) {
            if (!receipt.mentionIds && (row.content_type === 0 || row.content_type === 2) && row.trusted === true &&
                typeof row.text === 'string') {
              const text = normalizeSendText(row.text)
              if (text === expectedText) matches.push(after)
              else if (text === textWithoutFinalNewline) newlineMatches.push(after)
            } else if (receipt.mentionIds && row.content_type === 2 && Array.isArray(row.mention_ids) &&
                row.mention_ids.length === receipt.mentionIds.length &&
                receipt.mentionIds.every((id, index) => id === (row.mention_ids as unknown[])[index]) &&
                typeof row.mention_text === 'string') {
              const text = normalizeSendText(row.mention_text)
              // Native send can store one generated separator after the last mention.
              if (text === expectedText || text === ' ' + expectedText) matches.push(after)
            }
          } else if (receipt.kind === 'image') {
            if (row.content_type === 101 && (row.attachment as Record<string, unknown> | undefined)?.kind === 'image') matches.push(after)
          } else if (row.content_type === 102 &&
              (row.attachment as Record<string, unknown> | undefined)?.kind === 'file' &&
              (row.attachment as Record<string, unknown>).name === receipt.fileName) matches.push(after)
        }
      }
      if (res.messages.length < SEND_VERIFY_PAGE_SIZE) {
        const candidates = matches.length ? matches : newlineMatches
        return candidates.length === 1
          ? { status: 'confirmed', reason: 'matched', ...diagnostic, message_id: candidates[0]!, source_generation: sourceGeneration,
              observed, ...(observedTruncated ? { observed_truncated: true } : {}) }
          : { status: 'unknown', reason: candidates.length > 1 ? 'ambiguous' : 'not_observed', ...diagnostic, source_generation: sourceGeneration,
              observed, ...(observedTruncated ? { observed_truncated: true } : {}) }
      }
      if (res.next_cursor_id !== after || typeof res.next_anchor !== 'string' || !/^[a-f0-9]{64}$/.test(res.next_anchor)) throw unavailable('发送核验分页锚点无效')
      anchor = res.next_anchor
    }
    return { status: 'unknown', reason: 'scan_limit', ...diagnostic, source_generation: sourceGeneration,
      observed, ...(observedTruncated ? { observed_truncated: true } : {}) }
  }, true, 'text' in receipt).catch(err => {
    if (err instanceof TransientSnapshotCaptureError && err.sourceId !== receipt.sourceId) {
      throw unavailable('源库代际已变化，不能确认原发送结果')
    }
    throw err
  })
}
