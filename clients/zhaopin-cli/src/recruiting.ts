import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { z } from 'zod'
import { result, stopCode, within } from './result.js'

const ref = z.string().trim().min(1)
const limit = z.number().int().min(1).max(50).default(20)
const jobs = z.strictObject({ keyword: ref.optional(), limit })
const inbox = z.strictObject({
  kind: z.enum(['all', 'application', 'greeting']).default('all'),
  unread_only: z.boolean().default(false), limit,
})

// 对同一已验证职位来源的可见快照过滤，分页和控件定位由页面适配负责。
export function listJobs<T extends { job_ref: string; name: string }>(rows: T[], input: unknown) {
  const args = jobs.parse(input)
  return rows.filter(row => !args.keyword || row.name.includes(args.keyword)).slice(0, args.limit)
}

export function listInbox<T extends { inbox_ref: string; kind: string; unread: boolean | null }>(rows: T[], input: unknown) {
  const args = inbox.parse(input)
  return rows.filter(row => (args.kind === 'all' || row.kind === args.kind)
    && (!args.unread_only || row.unread === true)).slice(0, args.limit)
}

const batchSize = z.number().int().min(1).max(10).default(3)
const batch = z.union([
  z.strictObject({ candidate_refs: z.array(ref).min(1).max(20), limit: batchSize }),
  z.strictObject({ cursor: ref, limit: batchSize }),
])

type Scope = { account: string; job: string; source: string }
type Detail = Scope & { ref: string } & (
  | { state: 'ready'; summary: string }
  | { state: 'closed' | 'loading' | 'limit' }
)
type Read = (ref: string, signal: AbortSignal) => Promise<Detail>
type Item = { candidate_ref: string; status: 'completed' | 'skipped' | 'failed'; code?: string; summary?: string }

function sameScope(a: Scope, b: Scope) {
  return a.account === b.account && a.job === b.job && a.source === b.source
}

// 只读已授权快照，无点击、已读或扣量动作。游标限当前会话的一轮选中清单。
export class BatchReader {
  private pending?: { cursor: string; scope: Scope; refs: string[] }

  async read(scope: Scope, input: unknown, read: Read, cancel: AbortSignal) {
    const args = batch.safeParse(input)
    if (!args.success) return result('INVALID_ARGUMENT', '指定 1–20 个候选人引用或续读游标，每批最多 10 份')
    let refs: string[]
    if ('cursor' in args.data) {
      if (this.pending?.cursor !== args.data.cursor || !sameScope(this.pending.scope, scope)) {
        return result('CURSOR_STALE', '原清单或职位已变化，请重新选择')
      }
      refs = this.pending.refs
    } else {
      refs = [...new Set(args.data.candidate_refs)]
    }
    this.pending = undefined
    const signal = AbortSignal.any([cancel, AbortSignal.timeout(117000)])
    const items: Item[] = []
    let stop: string | undefined
    for (const candidate_ref of refs.slice(0, args.data.limit)) {
      if (signal.aborted) { stop = stopCode(signal); break }
      const single = AbortSignal.any([signal, AbortSignal.timeout(15000)])
      try {
        const readOne = () => within(single, s => read(candidate_ref, s))
        let detail = await readOne()
        if (detail.state === 'loading' && sameScope(scope, detail) && detail.ref === candidate_ref) {
          await delay(150, undefined, { signal: single })
          detail = await readOne()
        }
        if (!sameScope(scope, detail)) { stop = 'SCOPE_CHANGED'; break }
        if (detail.ref !== candidate_ref) {
          items.push({ candidate_ref, status: 'failed', code: 'TARGET_CHANGED' })
        } else if (detail.state === 'limit') {
          stop = 'VIEW_LIMIT'
          break
        } else if (detail.state === 'ready' && detail.summary.trim()) {
          items.push({ candidate_ref, status: 'completed', summary: detail.summary })
        } else if (detail.state === 'closed') {
          items.push({ candidate_ref, status: 'skipped', code: 'RESUME_UNAVAILABLE' })
        } else {
          items.push({ candidate_ref, status: 'failed', code: 'DETAIL_NOT_READY' })
        }
      } catch {
        if (signal.aborted) { stop = stopCode(signal); break }
        if (!single.aborted) { stop = 'READ_INTERRUPTED'; break }
        items.push({ candidate_ref, status: 'failed', code: 'TIMEOUT' })
      }
    }
    const remaining = refs.slice(items.length)
    if (remaining.length) this.pending = { cursor: randomUUID(), scope: { ...scope }, refs: remaining }
    const completed = items.filter(i => i.status === 'completed').length
    const code = stop || completed !== items.length
      ? completed ? 'PARTIAL_RESULT' : stop ?? items[0]!.code!
      : 'OK'
    return result(code, '本批已读取 ' + completed + ' 份，剩余 ' + remaining.length + ' 份', {
      items, remaining: remaining.length, next_cursor: this.pending?.cursor ?? null,
      stop_reason: stop ?? (remaining.length ? 'batch_limit' : 'exhausted'),
    })
  }
}
