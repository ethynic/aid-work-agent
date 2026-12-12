import { randomUUID } from 'node:crypto'
import type { Context, Greeting, Page } from './page.js'
import { day, digest } from './records.js'
import { scopeKey } from './recruiting.js'
import { evidenceStatus, reply } from './reply.js'
import { result, within } from './result.js'

type Report = ReturnType<typeof result>
type Receipt = {
  receipt_ref: string; thread: string; last: string; body: string
  kind: 'reply' | 'greet'; status: ReturnType<typeof evidenceStatus>
  settledAt?: number
}
type Preview = Pick<Greeting, 'candidate' | 'thread' | 'last' | 'units'> & {
  owner: string; expires: number; body: string
}

function conversation({ page }: Context, thread: string) {
  const { enterprise, account, job } = page.scope
  return digest(enterprise, account, job, thread)
}

function outcome(row: Receipt) {
  const data = { receipt_ref: row.receipt_ref, status: row.status }
  if (row.status === 'rejected') return result('REJECTED', '已确认平台拒绝本次提交', data)
  return row.status === 'confirmed'
    ? result('OK', '已核实本次消息', data, 'applied')
    : result('EXECUTION_UNKNOWN', '未能确认，请凭回执核对，勿重复提交', data, 'unknown')
}

async function saveOutcome(ctx: Context, key: string, rows: Receipt[], row: Receipt) {
  const report = outcome(row)
  if (row.status !== 'inconclusive') {
    row.settledAt ??= ctx.store.now()
    try { await ctx.store.put(key, rows) }
    catch { return result('STORAGE_ERROR', '已有明确结果，本机记录更新失败', report.data, report.effect) }
  }
  return report
}

// 同一会话内的回复与招呼共用锁。查证只依赖已保存的原会话与基线，不依赖当前列表。
async function reconcile(ctx: Context, key: string, rows: Receipt[], row: Receipt, signal: AbortSignal) {
  if (row.status !== 'inconclusive') return outcome(row)
  try {
    const seen = await within(signal, s => ctx.page.evidence(row.thread, row.last, s))
    row.status = evidenceStatus(seen, row.thread, row.last, text => digest(text) === row.body)
  } catch { /* 观察失败不证明未提交 */ }
  return saveOutcome(ctx, key, rows, row)
}

export async function verify(ctx: Context, ref: string, signal: AbortSignal) {
  const id = ref.split('.')[0]!
  const missing = () => result('RECEIPT_NOT_FOUND', '当前身份和职位下未找到回执')
  if (!/^[a-f0-9]{64}$/.test(id)) return missing()
  const key = 'send:' + id
  return ctx.store.exclusive(key, signal, async () => {
    const rows = await ctx.store.get<Receipt[]>(key) ?? []
    const row = rows.find(r => r.receipt_ref === ref)
    if (!row || conversation(ctx, row.thread) !== id) return missing()
    return reconcile(ctx, key, rows, row, signal)
  })
}

async function deliver(ctx: Context, intent: Omit<Receipt, 'status' | 'receipt_ref'>, signal: AbortSignal,
  execute: (record: () => Promise<void>, submit: Page['submit']) => Promise<Report | undefined>) {
  const id = conversation(ctx, intent.thread)
  const key = 'send:' + id
  return ctx.store.exclusive(key, signal, async () => {
    const rows = await ctx.store.get<Receipt[]>(key) ?? []
    const prior = rows.find(r => r.last === intent.last && r.kind === intent.kind && r.body === intent.body)
    if (prior) return reconcile(ctx, key, rows, prior, signal)
    const pending = rows.find(r => r.status === 'inconclusive')
    if (pending) return outcome(pending)
    if (rows.some(r => r.status === 'confirmed' && (r.last === intent.last || (r.kind === 'greet' && intent.kind === 'greet')))) {
      return result('STALE_THREAD', '已在此基线上触达，请重读会话')
    }
    const row: Receipt = { ...intent, receipt_ref: id + '.' + randomUUID(), status: 'inconclusive' }
    let recorded = false
    let entered = false
    let report: Report | undefined
    try {
      report = await execute(async () => {
        signal.throwIfAborted()
        await ctx.store.put(key, [...rows, row])
        recorded = true
      }, (target, s) => {
        s.throwIfAborted()
        entered = true
        return ctx.page.submit(target, s)
      })
    } finally {
      // 仍在同一会话锁内，只有当前进程能证明未调用提交时才恢复原记录。
      if (recorded && !entered) await ctx.store.put(key, rows)
    }
    if (!entered) {
      signal.throwIfAborted()
      return report!
    }
    rows.push(row)
    if (!report) return reconcile(ctx, key, rows, row, signal)
    if (report.effect === 'applied') row.status = 'confirmed'
    else if (report.code === 'REJECTED') row.status = 'rejected'
    return saveOutcome(ctx, key, rows, row)
  })
}

export async function send(ctx: Context, args: {
  chat_ref?: string; inbox_ref?: string; message: string; expected_last: string; commit: boolean
}, signal: AbortSignal) {
  const { page } = ctx
  const thread = await within(signal, s => page.replyTarget({ chat_ref: args.chat_ref, inbox_ref: args.inbox_ref }, s))
  if (!thread) return result('REPLY_UNAVAILABLE', '无法确认可直接免费回复的会话')
  const { message, expected_last: last } = args
  const intent = { thread, last, message }
  const execute = (record?: () => Promise<void>, submit?: Page['submit']) => reply(intent, args.commit, {
    observe: s => page.observe(thread, s), fill: (text, s) => page.fill(thread, text, s),
    submit: s => submit!(intent, s), verify: s => page.evidence(thread, last, s), record,
  }, signal)
  if (!args.commit) return execute()
  return deliver(ctx, { kind: 'reply', thread, last, body: digest(message) }, signal, execute)
}

export async function greet(ctx: Context, args: {
  candidate_ref: string; commit: boolean; max_chat_units: number
}, signal: AbortSignal) {
  const { page, store } = ctx
  const owner = scopeKey(page.scope)
  const stale = () => result('PREVIEW_STALE', '请重新预览并核实对象、模板和额度')
  if (!['recommend', 'search'].includes(page.scope.source)) return stale()
  if (!args.commit) {
    const view = await within(signal, s => page.greeting(args.candidate_ref, s))
    const { candidate, thread, last, template, units } = view
    if (candidate !== args.candidate_ref || !thread || !last) return stale()
    if (view.contacted) return result('ALREADY_CONTACTED', '已沟通，不重复招呼')
    if (!template?.trim()) return result('SETUP_REQUIRED', '请先核实默认话术')
    if (units !== 0 && units !== 1) return result('CHAT_LIMIT', '无法确认沟通权益')
    const ref = randomUUID()
    await store.put('preview:' + ref, { candidate, thread, last, body: digest(template), units, owner, expires: store.now() + day })
    return result('OK', '仅预览，未发送', { candidate_ref: ref, candidate, template, units })
  }
  const preview = await store.get<Preview>('preview:' + args.candidate_ref)
  if (!preview || preview.owner !== owner) return stale()
  const { candidate, thread, last, body, units } = preview
  return deliver(ctx, { kind: 'greet', thread, last, body }, signal, async (record, submit) => {
    if (preview.expires <= store.now()) return stale()
    const observe = () => within(signal, s => page.greeting(candidate, s))
    const matches = (view: Greeting) => view.candidate === candidate && view.thread === thread
      && view.last === last && digest(view.template) === body && view.units === units && !view.contacted
    const view = await observe()
    if (view.contacted) return result('ALREADY_CONTACTED', '已沟通，不重复招呼')
    if (!matches(view)) return stale()
    if (units === null || units > args.max_chat_units) return result('CHAT_LIMIT', '沟通额度超出授权')
    await record()
    if (!matches(await observe())) return stale()
    try { await within(signal, s => submit(view, s)) }
    catch { /* 提交后仅查证 */ }
    return undefined
  })
}
