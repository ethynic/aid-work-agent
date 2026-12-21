/**
 * wecom_message_send：本地库准入/基线 → 企微双点坐标标定及无 OCR 导航/发送 → 本地库唯一出站记录核验。
 * 缺双点缓存时驱动从已验证的本人显示名搜索自会话，GLM 一次定位两个点，复制标题全等后缓存。
 * 目标由本地库唯一解析。驱动核对会话、清理已有草稿并确认输入区为空后才输入并发送。
 * Enter 后未知结果仅保留原凭据供 send-status 只读对账，不自动重发。
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { runWecomOperation } from './context.js'
import { CancelledError, CodedOperationError, type OperationResult, type OpContext, type WecomOperation } from './types.js'
import { DEFAULT_DRIVER_TIMEOUT_MS, runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { artifactDir } from '../platform/environment.js'
import {
  createTargetRef,
  verifyTargetRef,
  type CreateTargetRefFn,
  type TargetRefIdentity,
  type VerifyTargetRefFn,
} from '../platform/targetRef.js'
import {
  sanitizeTiming,
  validateTargetSelector,
  type ResolvedByNameTarget,
} from './navigate.js'
import { sessionProbeArgs, canUsePlainWechatTitle, sendSnapshotQuery, withSendSnapshot, verifySendReceipt, type SendBaseline, type SendReceipt,
  type SendCheck, type SendSnapshotQuery } from '../platform/localdb/sendVerification.js'
import { invalidateSendReceipt, saveSendReceipt, type ReceiptCrypto } from '../platform/sendReceipt.js'
import { createDpapiSession, protectText } from '../security/dpapi.js'
import { mapExecutorError } from './errorMapping.js'
import { probeCurrentAccount, checkCancelled } from '../platform/localdb/identity.js'
import { createSendLoginProbe } from '../platform/localdb/login.js'
import { resolveFocusConversation } from '../platform/localdb/unread.js'
import { hasExternalWechatHint } from '../platform/localdb/contactScope.js'
import { parseConversationRows } from '../platform/localdb/watch.js'
import type { LocaldbReadDeps } from '../platform/localdb/readSession.js'
import { decodeGroupCursor, groupCursorError } from '../platform/localdb/groupCursor.js'
import { queryLocaldbGroups } from '../platform/localdb/groups.js'
import { readBusinessSessions, sessionLocator } from '../platform/localdb/sessions.js'
import { normalizeMessages, type RawMessageRow } from '../platform/localdb/messages.js'
import { createSendReadProbe, resolveLocaldbPython } from '../platform/localdb/driver.js'
import { readWecomMentionIds } from '../platform/wecomMention.js'
import { hash, TransientSnapshotCaptureError } from '../platform/localdb/access.js'

/** dist/src/operations → 包根 drivers/ps1 */
const DRIVER_PATH = fileURLToPath(new URL('../../../drivers/ps1/message-send.ps1', import.meta.url))

/** observed_chat 片段字节预算（设计 §3.1.1：按结果预算装入，装不下省略并注明缺口） */
const OBSERVED_CHAT_BUDGET_BYTES = 6 * 1024
/** 片段包装（游标/字段名/confirmed 标注）计入预算的固定开销（评审 P2-20） */
const ENVELOPE_OVERHEAD_BYTES = 256

/**
 * 发送核验片段 observed_chat（设计 §3.1.1）：只复用同次核验已读快照的窗口记录，
 * 不为日志额外读库/操作UI/延长轮询。优先本次确认的出站记录与邻近记录；装不下
 * 的记录省略并标 truncated。片段是可选数据扩展：组装失败由调用方整体省略，
 * 不改变原发送结论（confirmed/unknown 均不含糊）。
 */
export function buildObservedChat(
  windowRows: Record<string, unknown>[],
  account: string,
  conversationId: string,
  sourceGeneration: string,
  confirmedMessageId: number | null,
  windowTruncated: boolean,
): Record<string, unknown> | null {
  try {
    const normalized = normalizeMessages(windowRows as unknown as RawMessageRow[], account)
    if (normalized.length === 0) return null
    const size = (value: unknown) => Buffer.byteLength(JSON.stringify(value), 'utf8')
    // 选择顺序：确认命中优先，其后向两侧邻近扩展；未确认时取窗口尾部（最新邻近）。
    let order: typeof normalized
    if (confirmedMessageId !== null) {
      const hit = normalized.findIndex(message => message.msg_id === confirmedMessageId)
      if (hit >= 0) {
        order = [normalized[hit]!]
        for (let distance = 1; order.length < normalized.length; distance++) {
          if (hit - distance >= 0) order.push(normalized[hit - distance]!)
          if (hit + distance < normalized.length) order.push(normalized[hit + distance]!)
        }
      } else {
        order = normalized
      }
    } else {
      order = [...normalized].reverse()
    }
    const kept: typeof normalized = []
    let used = ENVELOPE_OVERHEAD_BYTES  // 片段包装（session/source_generation/字段名）计入预算
    for (const message of order) {
      const bytes = size(message)
      if (used + bytes > OBSERVED_CHAT_BUDGET_BYTES) break  // 首条同样受预算约束
      kept.push(message)
      used += bytes
    }
    if (kept.length === 0) {
      // 确认命中的正文也装不下：整体省略（logsink 仍可用回执精确归因），不伪装完整
      return windowTruncated ? { session: sessionLocator(account, conversationId),
        source_generation: sourceGeneration, messages: [], ...(confirmedMessageId !== null
          ? { confirmed_message_id: confirmedMessageId } : {}), truncated: true } : null
    }
    const truncated = windowTruncated || kept.length < normalized.length
    kept.sort((a, b) => a.msg_id - b.msg_id)
    return {
      session: sessionLocator(account, conversationId),
      source_generation: sourceGeneration,
      messages: kept,
      ...(confirmedMessageId !== null ? { confirmed_message_id: confirmedMessageId } : {}),
      ...(truncated ? { truncated: true } : {}),
    }
  } catch {
    return null  // 片段组装失败整体省略，不影响原结果
  }
}

export interface WecomMessageSendArgs {
  session?: string
  target_ref?: string
  /** 直达模式：按本地库唯一会话名定位（与 target_ref 二选一） */
  target_name?: string
  /** 直达模式可选消歧副标题（同名多候选时收紧匹配，如「微信联系人」） */
  subtitle?: string
  text: string
  mentions?: unknown
  /** Monitoring sends must carry the exact poll cursor, preventing a same-name group switch. */
  group_cursor?: string
}

const MAX_TEXT_LENGTH = 2000

interface TextSendPreparation {
  plan: SendBaseline
  sessionArgs: string[]
  selfName: string
  mentionMembers: { user_id: string; name: string }[]
  allowPlainWechatTitle: boolean
}

interface ResolvedSendSession {
  account: string
  conversationId: string
  cliStartedAt?: number
  baseline?: unknown
  prepared?: {
    target: TargetRefIdentity
    currentChatPid?: number
    text: TextSendPreparation
    assertFresh: (ctx: OpContext) => Promise<void>
  }
}

// A hint authorizes only a live title check. It never substitutes for a receipt or identifying the chat.
const currentChatKey = (plan: SendBaseline, id: number) =>
  hash([plan.account, plan.sourceId, plan.schema, plan.conversationId, id])

function validChatState(state: unknown, pid: number): state is string {
  return typeof state === 'string' && state.startsWith(`${pid}.`) &&
    /^\d{1,10}\.\d{1,20}(?:\.-?\d{1,10}){2}(?:\.\d{1,10}){5}$/.test(state)
}

function readCurrentChat(path: string, plan: SendBaseline, pid: number, now: number): string {
  try {
    const hint = JSON.parse(readFileSync(path, 'utf8'))
    if (hint.key === currentChatKey(plan, plan.baseline) && now >= hint.at && now - hint.at <= 60_000 &&
        validChatState(hint.state, pid)) return hint.state
  } catch { /* missing or unreadable hints use normal navigation */ }
  return '0'
}

async function prepareTextSend(
  query: SendSnapshotQuery, sourceId: string, context: Record<string, unknown>, account: string, target: TargetRefIdentity,
  pid: number, mentionIds: string[], resolvedSession?: ResolvedSendSession, bound?: ReturnType<typeof decodeGroupCursor>,
): Promise<TextSendPreparation> {
  const { self_user_id: sender, self_name: selfName, schema_version: schema } = context
  if (typeof sender !== 'string' || sender !== account || !Number.isSafeInteger(schema) || typeof selfName !== 'string' || !selfName.trim()) {
    throw new CodedOperationError('IDENTITY_UNCONFIRMED', '本人 sender_id 域身份未确认')
  }
  const conversationId = resolvedSession?.conversationId ?? await resolveFocusConversation(query, target.name, account,
    bound ? 'group' : target.type === 'contact' ? 'contact' : undefined, target.subtitle)
  if (resolvedSession && account !== resolvedSession.account) {
    throw new CodedOperationError('IDENTITY_UNCONFIRMED', '当前会话定位与原读取目标不一致，未发送消息')
  }
  if (bound && (bound.account !== account || bound.conversationId !== conversationId ||
      bound.generation !== hash([sourceId, schema]))) throw groupCursorError()
  const allowPlainWechatTitle = hasExternalWechatHint(target.name, target.type, target.subtitle) &&
    await canUsePlainWechatTitle(query, target.name, account, conversationId)
  const row = parseConversationRows(resolvedSession?.baseline ? [resolvedSession.baseline] :
    (await query(['--task', 'conversations'])).conversations)
    .find(c => c.conversation_id === conversationId)
  if (resolvedSession?.baseline && !row) throw new Error('invalid resolved baseline')
  let mentionMembers: TextSendPreparation['mentionMembers'] = []
  if (mentionIds.length) {
    // Legacy name-based sessions have no stable snapshot proof for title fallback.
    if (!resolvedSession?.baseline &&
        await resolveFocusConversation(query, target.name, account, undefined, undefined, 'literal') !== conversationId) {
      throw new CodedOperationError('TARGET_NOT_FOUND', '会话名称未唯一指向原群，未发送成员提及', 'none')
    }
    const members = await query(['--task', 'mention-members', '--conv', conversationId, '--name', mentionIds.join(',')])
    if (members.conversation_id !== conversationId || !Array.isArray(members.members) ||
        members.members.length !== mentionIds.length || !members.members.every((member, i) => member?.user_id === mentionIds[i] &&
          typeof member.name === 'string' && member.name.trim())) {
      throw new CodedOperationError('TARGET_NOT_FOUND', '未能在当前群确认所有提及对象，未发送', 'none')
    }
    mentionMembers = members.members
  }
  const baseline = row?.last_message_id ?? 0
  const anchor = row?.last_anchor ?? ''
  if (baseline > 0 && !/^[a-f0-9]{64}$/.test(anchor)) throw new Error('missing baseline anchor')
  const plan = { account, conversationId, baseline, anchor, sourceId, schema: schema as number }
  return { plan, sessionArgs: sessionProbeArgs(plan, pid), selfName, mentionMembers, allowPlainWechatTitle }
}

/** 本地库核验轮询参数（P0：发送后落库延迟未实测，缺省 3 次 × 1s；测试可注入 0 延迟） */
export interface LocaldbVerifyPoll {
  attempts?: number
  delayMs?: number
}

/** 可中断睡眠：abort 时立即抛 CancelledError（发送已完成，取消按既有 partial 语义归并） */
async function sleepAbortable(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) throw new CancelledError()
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(new CancelledError())
    }
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

export function createWecomMessageSendOperation(
  deps: {
    runDriverFn?: RunPowerShellDriverFn
    verifyRefFn?: VerifyTargetRefFn
    /** 内部 chatSearch 签发 target_ref 用（与 verifyRefFn 配套注入，测试可替换） */
    createRefFn?: CreateTargetRefFn
    artifactDirFn?: () => string | null
    /** P2 任务 3.4 本地库依赖（LocaldbReadDeps，测试注入 mock；缺省读真实状态/驱动） */
    localdb?: LocaldbReadDeps
    createLoginProbeFn?: typeof createSendLoginProbe
    /** Internal DB-resolved locator; never accepted from MCP tool arguments. */
    resolvedSession?: ResolvedSendSession
    /** 本地库核验轮询参数（缺省 3 次 × 1s；测试注入 0 延迟） */
    localdbVerifyPoll?: LocaldbVerifyPoll
    receiptCrypto?: ReceiptCrypto
    mentionPythonFn?: () => string | null
  } = {},
): WecomOperation<WecomMessageSendArgs> {
  const runDriverFn = deps.runDriverFn ?? runPowerShellDriver
  const verifyRefFn = deps.verifyRefFn ?? verifyTargetRef
  // 与 chatSearch 的默认签发适配保持一致（坐标随条目写入 payload，select 消费）
  const createRefFn: CreateTargetRefFn =
    deps.createRefFn ?? ((name, type, subtitle, coords) => createTargetRef(name, type, subtitle, { coords }))
  const artifactDirFn = deps.artifactDirFn ?? (() => artifactDir())
  const local = deps.localdb ?? {}
  const poll = { attempts: deps.localdbVerifyPoll?.attempts ?? 3, delayMs: deps.localdbVerifyPoll?.delayMs ?? 1000 }
  return {
    name: 'wecom_message_send',
    execute(args: WecomMessageSendArgs, ctx: OpContext): Promise<OperationResult> {
      const cliStartedAt = deps.resolvedSession?.cliStartedAt ?? Math.round(performance.now())
      if (args && args.session !== undefined) {
        const stable = typeof args.session === 'string' && args.session.startsWith('ws1.')
        const login = stable && !local.probeAccountFn ? (deps.createLoginProbeFn ?? createSendLoginProbe)() : undefined
        const reads = stable && !local.runPyFn ? createSendReadProbe() : undefined
        const crypto = stable && !local.dpapiRunFn ? createDpapiSession(ctx.signal) : undefined
        const sessionLocal = { ...local, runPyFn: local.runPyFn ?? reads?.runPyFn,
          dpapiRunFn: local.dpapiRunFn ?? crypto?.runFn,
          probeAccountFn: login
            ? (probeCtx: OpContext) => probeCurrentAccount(probeCtx, { ...reads, ...login })
            : local.probeAccountFn }
        return (async (): Promise<OperationResult> => {
          const readArgs = { sessions: [args.session!], single: true, limit: 1, metadataOnly: true }
          const preparation: { stable?: { ref: string; session: ResolvedSendSession } } = {}
          const createSessionRef = (data: Record<string, unknown>, title: string) => createRefFn(
            title, data.kind === 'group' ? 'group' : 'contact', data.peer_platform === 'wechat' ? '微信联系人' : '',
            undefined, data.self_user_id as string)
          const prepared = await runWecomOperation('readonly', ctx, () => {
            if (typeof args.session !== 'string' || !args.session.trim() || args.session.length > 2048) return 'session须为会话名称或读取返回的会话标识'
            if (args.target_ref !== undefined || args.target_name !== undefined || args.group_cursor !== undefined || args.subtitle !== undefined) return 'session不能与旧目标参数同时传入'
            if (typeof args.text !== 'string' || !args.text.trim() || args.text.length > MAX_TEXT_LENGTH) return 'text须为1–2000字非空消息'
            if (readWecomMentionIds(args.mentions) === null) return 'mentions须为包含有效成员ID的JSON数组'
            return null
          }, opCtx => readBusinessSessions(readArgs, opCtx, sessionLocal, stable ? async (data, snapshot) => {
            const mentionIds = readWecomMentionIds(args.mentions)!
            if (typeof data.title !== 'string' || !data.title.trim() || (mentionIds.length && data.kind !== 'group') ||
                /^[\s\u0085]*$/.test(args.text)) return
            const session: ResolvedSendSession = { account: data.self_user_id as string,
              conversationId: data.conversation_id as string, baseline: snapshot.baseline }
            try {
              const ref = createSessionRef(data, data.title)
              const target = verifyRefFn(ref)
              if (target.account !== undefined && target.account !== session.account) {
                throw new CodedOperationError('TARGET_REF_STALE', '目标句柄属于另一个账号，请重新搜索')
              }
              const text = await prepareTextSend(sendSnapshotQuery(snapshot.workDir, opCtx, sessionLocal), snapshot.sourceId,
                snapshot.context, session.account, target, snapshot.windowPid, mentionIds, session)
              if (snapshot.context.unique_title !== true) {
                if (!text.sessionArgs.length) {
                  throw new CodedOperationError('TARGET_AMBIGUOUS', '无法读取窗口会话 ID 且标题不能唯一确定目标，未发送', 'none')
                }
                text.sessionArgs.push('-RequireSessionId')
              }
              const currentChatPid = snapshot.context.unique_title === true && !mentionIds.length &&
                !hasExternalWechatHint(target.name, target.type, target.subtitle) ? snapshot.windowPid : undefined
              session.prepared = { target, text, currentChatPid, assertFresh: snapshot.assertFresh }
              preparation.stable = { ref, session }
            } catch (error) {
              const mapped = mapExecutorError(error)
              throw new CodedOperationError(mapped.code, mapped.message, 'none', {
                ...(error instanceof CodedOperationError ? error.data : {}), session: data.session,
              })
            }
          } : undefined))
          if (!prepared.success) return prepared
          const data = prepared.data
          if (typeof data.title !== 'string' || !data.title.trim()) return {
            ...prepared, success: false, code: 'TARGET_NOT_FOUND', message: '原会话存在但当前名称未取得，未发送消息',
            data: { session: data.session, stage: 'resolve', recovery_action: 'refresh_original_session' },
          }
          const mentionIds = readWecomMentionIds(args.mentions)!
          if (mentionIds.length && data.kind !== 'group') return {
            ...prepared, success: false, code: 'INVALID_ARGUMENT', message: '只有群聊支持成员提及，未发送',
          }
          const account = data.self_user_id as string
          const conversationId = data.conversation_id as string
          const ref = preparation.stable?.ref ?? createSessionRef(data, data.title)
          const resolvedSession = preparation.stable?.session ?? { account, conversationId }
          const result = await createWecomMessageSendOperation({ ...deps, localdb: sessionLocal,
            receiptCrypto: deps.receiptCrypto ?? (stable ? { protect: text => protectText(text, sessionLocal.dpapiRunFn) } : undefined),
            resolvedSession: { ...resolvedSession, cliStartedAt } })
            .execute({ target_ref: ref, text: args.text, mentions: args.mentions }, ctx)
          result.data.session = sessionLocator(account, conversationId)
          return result
        })().finally(async () => { await Promise.all([login?.close(), reads?.close(), crypto?.close()]) })
      }
      return runWecomOperation(
        'write',
        ctx,
        () => {
          if (args === null || typeof args !== 'object' || Array.isArray(args)) {
            return '参数必须是对象（target_ref/target_name 二选一；text 必填）'
          }
          const mentionIds = readWecomMentionIds(args.mentions)
          if (mentionIds === null || (mentionIds.length > 0 && !deps.resolvedSession)) return '成员提及需要群聊session及有效成员ID'
          const selectorErr = validateTargetSelector(args)
          if (selectorErr !== null) return selectorErr
          if (args.group_cursor !== undefined && (typeof args.group_cursor !== 'string' || !args.group_cursor ||
              args.group_cursor.length > 2048 || !args.target_name || args.target_ref)) return 'group_cursor仅支持完整群名target_name'
          if (args.subtitle !== undefined && typeof args.subtitle !== 'string') {
            return 'subtitle 必须是字符串（直达模式消歧用，可选）'
          }
          if (typeof args.text !== 'string' || args.text.length === 0) {
            return 'text 必填且必须是非空字符串'
          }
          // 纯空白不是有效消息；保留既有输入约束。
          if (/^[\s\u0085]*$/.test(args.text)) {
            return 'text 去除空白后不能为空'
          }
          if (args.text.length > MAX_TEXT_LENGTH) {
            return `text 长度不能超过 ${MAX_TEXT_LENGTH} 字（请调用方分段发送）`
          }
          // 发送驱动统一用剪贴板粘贴单行和多行文本，并在 Enter 前核对输入框正文。
          return null
        },
        async (opCtx, tracker) => {
          const root = artifactDirFn()
          if (!root) {
            throw new CodedOperationError('INTERNAL_ERROR', '%LOCALAPPDATA% 未设置，无法定位 artifact 目录')
          }
          // 任何 UI 写入前核对监控游标与本地库目标身份。
          const bound = args.group_cursor === undefined ? undefined : decodeGroupCursor(args.group_cursor, args.target_name!.trim())
          if (bound) {
            const current = await (local.probeAccountFn ?? probeCurrentAccount)(opCtx)
            await queryLocaldbGroups({ targetName: args.target_name!.trim(), cursor: args.group_cursor, poll: true, limit: 50 }, opCtx, current, local)
          }

          // 直达模式先以本地库唯一解析目标，失败时不写入 UI。
          let resolved: ResolvedByNameTarget | null = null
          if (args.target_name !== undefined) {
            // Explicit external targets can be resolved from trusted DB evidence without opening search.
            // The driver only accepts a copied plain name with an unfiltered identity check.
            const current = await (local.probeAccountFn ?? probeCurrentAccount)(opCtx)
            let conversationId = ''
            await withSendSnapshot(current, opCtx, local, 'send-baseline', async query => {
              const meta = await query(['--task', 'context', '--account', current.account])
              if (meta.self_user_id !== current.account) throw new CodedOperationError('IDENTITY_UNCONFIRMED', '本人身份映射未确认')
              conversationId = await resolveFocusConversation(query, args.target_name!, current.account,
                bound ? 'group' : hasExternalWechatHint(args.target_name!, 'contact', args.subtitle) ? 'contact' : undefined,
                hasExternalWechatHint(args.target_name!, 'contact', args.subtitle) ? '微信联系人' : args.subtitle)
            })
            resolved = {
              name: args.target_name.trim(), subtitle: hasExternalWechatHint(args.target_name, 'contact', args.subtitle) ? '微信联系人' : '',
              section: conversationId.startsWith('R:') ? '群聊' : '联系人',
              target_ref: createRefFn(args.target_name.trim(), conversationId.startsWith('R:') ? 'group' : 'contact',
                hasExternalWechatHint(args.target_name, 'contact', args.subtitle) ? '微信联系人' : '', undefined, current.account),
            }
          }
          const preparedSession = deps.resolvedSession?.prepared
          const currentChatPid = preparedSession?.currentChatPid
          const currentChatPath = join(root, 'current-chat.json')
          const target = preparedSession?.target ?? verifyRefFn(resolved !== null ? resolved.target_ref : args.target_ref!)
          if (bound && (target.type !== 'group' || target.name !== args.target_name!.trim())) throw groupCursorError()
          // target_ref 账号绑定校验必须在任何 UI 写入前完成。
          if (!preparedSession && target.account !== undefined) {
            const refAccount = await (local.probeAccountFn ?? probeCurrentAccount)(opCtx)
            checkCancelled(opCtx.signal)
            if (target.account !== refAccount.account) {
              throw new CodedOperationError('TARGET_REF_STALE', '目标句柄属于另一个账号，请重新搜索')
            }
          }
          opCtx.progress({ stage: 'execute', message: `解析目标「${target.name}」，发送前检查当前会话` })

          /**
           * 本地库发送前准备：版本/身份准入、唯一目标 conversation_id、消息基线和本人显示名。
           * 任一失败都在 UI 写入前拒发。
           */
          const mentionIds = readWecomMentionIds(args.mentions)!
          const planLocaldb = async (): Promise<TextSendPreparation> => {
            const current = await (local.probeAccountFn ?? probeCurrentAccount)(opCtx)
            checkCancelled(opCtx.signal)
            return withSendSnapshot(current, opCtx, local, 'send-baseline', async (query, sourceId) => {
              const context = await query(['--task', 'context', '--account', current.account])
              return prepareTextSend(query, sourceId, context, current.account, target, current.windowPid, mentionIds, deps.resolvedSession, bound)
            }, deps.resolvedSession !== undefined)
          }

          // —— 本地库方案：基线 → 发送 → 本地库核验 —— //
          const { plan, sessionArgs, selfName, mentionMembers, allowPlainWechatTitle } = preparedSession?.text ?? await planLocaldb()
          checkCancelled(opCtx.signal)
          opCtx.progress({ stage: 'execute', message: `本地库发送基线已记录（「${target.name}」max message_id=${plan.baseline}）` })
          const mentionPython = mentionIds.length ? (deps.mentionPythonFn ?? resolveLocaldbPython)() : null
          if (mentionIds.length && !mentionPython) {
            throw new CodedOperationError('CONFIG_MISSING', '富文本提及组件不可用，未发送', 'none')
          }
          {
            let receipt: SendReceipt | undefined
            let receiptId: string | undefined
            const diagnostics: SendCheck[] = []
            const timing: Record<string, number> = {}
            let previous = cliStartedAt
            const finishPhase = (name: string) => {
              const end = Math.round(performance.now())
              timing[name] = end - previous
              previous = end
            }
            try {
              const spawnSendDriver = async (dir: string): Promise<Record<string, unknown>> => {
                // A navigation-only stage is retired before the next stage gets its own checkpoint.
                receipt = undefined
                receiptId = undefined
                let driverInvoked = false
                const retire = () => {
                  try { invalidateSendReceipt(dir) } catch {
                    throw new CodedOperationError('INTERNAL_ERROR',
                      '已知无发送动作，但恢复凭据失效失败；已停止本次调用，勿用该凭据自动确认或重发', 'unknown',
                      { receipt_invalidation_failed: true })
                  }
                  receipt = undefined
                  receiptId = undefined
                }
                try {
                  finishPhase('prepare')
                  const now = (local.now ?? Date.now)()
                  const checkpoint: SendReceipt = { ...plan, version: 1, text: args.text,
                    ...(mentionIds.length ? { mentionIds } : {}),
                    since: Math.floor(now / 1000) - 2, until: Math.ceil((now + DEFAULT_DRIVER_TIMEOUT_MS) / 1000) + 2 }
                  try {
                    receiptId = await saveSendReceipt(dir, checkpoint, deps.receiptCrypto)
                    receipt = checkpoint
                  } catch (err) {
                    if (err instanceof CodedOperationError && err.effectOverride === 'unknown') throw err
                    if (preparedSession) checkCancelled(opCtx.signal)
                    throw new CodedOperationError('INTERNAL_ERROR', '发送前加密凭据未落盘，未调用发送驱动', 'none')
                  }
                  finishPhase('receipt')
                  opCtx.progress({ stage: 'checkpoint', message: `发送恢复凭据：${receiptId}（结果未知时仅用 send-status 对账，勿重发）` })
                  if (preparedSession) await preparedSession.assertFresh(opCtx)
                  if (opCtx.signal.aborted) throw new CodedOperationError('CANCELLED', '发送前已取消，未调用发送驱动', 'none')
                  finishPhase('precheck')
                  driverInvoked = true
                  const result = await runDriverFn({
                    script: DRIVER_PATH,
                    args: [
                      '-TargetName', target.name,
                      '-Subtitle', target.subtitle,
                      '-Section', target.type,
                      '-Text', args.text,
                      '-SelfName', selfName,
                      '-ArtifactDir', dir,
                      ...sessionArgs,
                      ...(preparedSession && target.type === 'group' ? ['-StableGroup'] : []),
                      ...(currentChatPid ? ['-CurrentChatState', readCurrentChat(currentChatPath, plan, currentChatPid, now)] : []),
                      ...(mentionPython ? ['-MentionPython', mentionPython, '-MentionMembersBase64',
                        Buffer.from(JSON.stringify(mentionMembers), 'utf8').toString('base64')] : []),
                      ...(target.type === 'contact' && plan.conversationId === `S:${plan.account}_${plan.account}` ? ['-SelfConversation'] : []),
                      ...(allowPlainWechatTitle ? ['-AllowPlainWechatTitle'] : []),
                    ],
                    signal: opCtx.signal,
                  })
                  finishPhase('driver_wall')
                  if (result.navigate_required === true) {
                    retire()
                    throw new CodedOperationError('TARGET_NOT_FOUND', '目标会话未确认，未发送消息', 'none')
                  }
                  return result
                } catch (err) {
                  // These codes are the existing driver's pre-Enter rejection contract. A timeout,
                  // in-driver cancellation, crash or unknown is never proof of no write.
                  const knownNone = err instanceof CodedOperationError &&
                    (err.effectOverride === 'none' || (err.effectOverride === undefined &&
                      !['RESULT_TIMEOUT', 'EXECUTION_UNKNOWN', 'CANCELLED', 'INTERNAL_ERROR'].includes(err.code)))
                  if (receiptId && (!driverInvoked || knownNone)) retire()
                  if (!driverInvoked && !(err instanceof CodedOperationError && err.effectOverride === 'unknown')) {
                    const mapped = mapExecutorError(err)
                    throw new CodedOperationError(mapped.code, mapped.message, 'none',
                      err instanceof CodedOperationError ? err.data : undefined)
                  }
                  if (err instanceof CodedOperationError && err.code === 'RESULT_TIMEOUT') {
                    throw new CodedOperationError('EXECUTION_UNKNOWN', '发送驱动超时，结果未知；仅用 send-status 对账，勿重发', 'unknown')
                  }
                  if (err instanceof CancelledError) {
                    throw new CodedOperationError('CANCELLED', '发送驱动取消，结果未知；仅用 send-status 对账，勿重发', 'unknown')
                  }
                  throw err
                }
              }
              const dir = join(root, `send-${new Date().toISOString().replace(/[:.]/g, '-')}`)
              mkdirSync(dir, { recursive: true })
              const data = await spawnSendDriver(dir)
              const navigated = data.navigated !== false
              // 发送动作已完成（driver ok = Enter 已按、无 EXECUTION_UNKNOWN）：此后任何失败
              // 都不能重入发送阶段；本地库未确认保持 EXECUTION_UNKNOWN。
              tracker.completed = 1

              // 本地库核验（短轮询等待落库；轮询参数可注入）
              let localHit: number | null = null
              let dbVerifyFailed: string | null = null
              let observedWindow: { rows: Record<string, unknown>[]; truncated: boolean; generation: string } | null = null
              for (let attempt = 1; attempt <= Math.max(1, poll.attempts); attempt++) {
                if (attempt > 1) await sleepAbortable(poll.delayMs, opCtx.signal)
                try {
                  const check = await verifySendReceipt(receipt!, opCtx, local)
                  dbVerifyFailed = null
                  const { observed, observed_truncated: observedTruncated, ...lean } = check
                  diagnostics.push(lean)
                  localHit = check.message_id ?? null
                  if (observed && observed.length > 0) {
                    observedWindow = { rows: observed, truncated: observedTruncated === true, generation: check.source_generation }
                  }
                  if (check.status === 'confirmed') break
                } catch (err) {
                  if (err instanceof CancelledError || (err instanceof CodedOperationError && err.code === 'CANCELLED')) throw err
                  checkCancelled(opCtx.signal)
                  dbVerifyFailed = err instanceof CodedOperationError ? err.code : 'LOCALDB_UNAVAILABLE'
                  if (!(err instanceof TransientSnapshotCaptureError)) break
                }
              }

              const sentVerification = { method: 'skipped', result: 'unverified' }
              const ipRaw = (data.input_point ?? null) as Record<string, unknown> | null
              const inputPoint =
                ipRaw !== null && typeof ipRaw === 'object'
                  ? {
                      x: typeof ipRaw.x === 'number' && Number.isFinite(ipRaw.x) ? Math.round(ipRaw.x) : null,
                      y: typeof ipRaw.y === 'number' && Number.isFinite(ipRaw.y) ? Math.round(ipRaw.y) : null,
                    }
                  : null
              const baseData = {
                receipt_id: receiptId,
                localdb_verification: diagnostics,
                target: target.name,
                ...(resolved !== null
                  ? { resolved_target: { name: resolved.name, subtitle: resolved.subtitle, section: resolved.section } }
                  : {}),
                title: typeof data.title === 'string' && data.title.length > 0 ? data.title : target.name,
                navigated,
                sent_verification: sentVerification,
                input_point: inputPoint,
                timing_ms: sanitizeTiming(data.timing_ms),
                screenshot_paths: Array.isArray(data.screenshot_paths)
                  ? data.screenshot_paths.filter((p): p is string => typeof p === 'string')
                  : [],
                // 可选 observed_chat（设计 §3.1.1）：复用同次核验已读快照；缺失/组装失败
                // 整体省略，不改变原发送结论。confirmed 时带精确命中ID供 Agent 代发标注。
                ...(observedWindow !== null
                  ? (() => {
                      const fragment = buildObservedChat(observedWindow.rows, plan.account, plan.conversationId,
                        observedWindow.generation, localHit, observedWindow.truncated)
                      return fragment !== null ? { observed_chat: fragment } : {}
                    })()
                  : {}),
              }

              if (localHit !== null) {
                if (currentChatPid && validChatState(data.current_chat_state, currentChatPid)) {
                  try {
                    writeFileSync(currentChatPath, JSON.stringify({ key: currentChatKey(plan, localHit),
                      at: (local.now ?? Date.now)(), state: data.current_chat_state }), { mode: 0o600 })
                  } catch { /* the independent send confirmation is final */ }
                }
                finishPhase('verify')
                // db 核验命中：客户端已记录该出站消息（本地核验），非服务端回执（决策 #47）
                return {
                  message: `已向「${target.name}」发送消息，本地库核验命中（客户端记录已落库匹配 message_id=${localHit}；仅代表客户端动作已记录，不代表对方已收到）`,
                  data: {
                    ...baseData,
                    timing_ms: { ...baseData.timing_ms, ...timing, cli_total: previous - cliStartedAt },
                    verification: 'local-record' as const,
                    verification_detail: { method: 'local-record' as const, message_id: localHit,
                      source_generation: hash([plan.sourceId, plan.schema]) },
                  },
                }
              }

              throw new CodedOperationError('EXECUTION_UNKNOWN',
                dbVerifyFailed !== null
                  ? `本地库发送核验失败（${dbVerifyFailed}），结果未知；不会自动重试，请用 send-status 只读对账`
                  : '本地库未找到唯一匹配的出站记录，结果未知；不会自动重试，请用 send-status 只读对账',
                undefined, baseData)
            } catch (err) {
              const mapped = mapExecutorError(err)
              throw new CodedOperationError(mapped.code, mapped.message,
                err instanceof CodedOperationError ? err.effectOverride : undefined,
                { ...(err instanceof CodedOperationError ? err.data : {}),
                  ...(receiptId ? { receipt_id: receiptId, send_status: 'unknown' } : {}),
                  localdb_verification: diagnostics })
            }
          }

        },
      )
    },
  }
}
