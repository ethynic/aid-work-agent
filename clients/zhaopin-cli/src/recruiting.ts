import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { z } from 'zod'
import { Records, day, digest, StorageError } from './records.js'
import { result, stopCode, within } from './result.js'

export const ref = z.string().trim().min(1)
export const limit = z.number().int().min(1).max(50).default(20)
export const jobs = z.strictObject({ keyword: ref.optional() })
export const inbox = z.strictObject({
  kind: z.enum(['all', 'application', 'greeting']).default('all'),
  unread_only: z.boolean().default(false),
})

// 对同一已验证职位来源的可见快照过滤，分页和控件定位由页面适配负责。
export function listJobs<T extends { job_ref: string; name: string }>(rows: T[], input: unknown) {
  const args = jobs.parse(input)
  return rows.filter(row => !args.keyword || row.name.includes(args.keyword))
}

export function listInbox<T extends { inbox_ref: string; kind: string; unread: boolean | null }>(rows: T[], input: unknown) {
  const args = inbox.parse(input)
  return rows.filter(row => (args.kind === 'all' || row.kind === args.kind)
    && (!args.unread_only || row.unread === true))
}

const batchSize = z.number().int().min(1).max(10).default(3)
export const batch = z.strictObject({
  candidate_refs: z.array(ref).min(1).max(20).optional(), cursor: ref.optional(), limit: batchSize,
}).refine(args => !!args.candidate_refs !== !!args.cursor)

export type Scope = { enterprise: string; account: string; job: string; source: string }
type Detail = Scope & { ref: string } & (
  | { state: 'ready'; summary: string }
  | { state: 'closed' | 'loading' | 'limit' }
)
export type Read = (ref: string, signal: AbortSignal) => Promise<Detail>
type Item = { candidate_ref: string; status: 'completed' | 'skipped' | 'failed'; code?: string; summary?: string }

function sameScope(a: Scope, b: Scope) {
  return a.enterprise === b.enterprise && a.account === b.account && a.job === b.job && a.source === b.source
}

type Progress = {
  owner: string; expires: number; token: string; refs: string[]
  done: Array<Omit<Item, 'summary'>>
  opening?: string
}

export function scopeKey(scope: Scope) {
  return digest(scope.enterprise, scope.account, scope.job, scope.source)
}

async function readDetail(scope: Scope, ref: string, read: Read, signal: AbortSignal, marksRead: boolean) {
  const once = () => within(signal, s => read(ref, s))
  let detail = await once()
  if (!marksRead && detail.state === 'loading' && sameScope(scope, detail) && detail.ref === ref) {
    await delay(150, undefined, { signal })
    detail = await once()
  }
  if (!sameScope(scope, detail)) return result('SCOPE_CHANGED', '当前身份或职位已经变化')
  if (detail.ref !== ref) return result('TARGET_CHANGED', '详情归属不一致')
  if (detail.state === 'limit') return result('VIEW_LIMIT', '无法继续查看')
  if (detail.state === 'closed') return result('RESUME_UNAVAILABLE', '该简历不可用')
  if (detail.state !== 'ready' || !detail.summary.trim()) return result('DETAIL_NOT_READY', '详情尚不可读')
  return result('OK', '已读取简历', { candidate_ref: ref, summary: detail.summary }, marksRead ? 'applied' : 'none')
}

export async function resumeDetail(scope: Scope, ref: string, read: Read, signal: AbortSignal, marksRead: boolean) {
  const single = AbortSignal.any([signal, AbortSignal.timeout(15000)])
  try { return await readDetail(scope, ref, read, single, marksRead) }
  catch {
    return result(single.aborted ? stopCode(single) : 'READ_INTERRUPTED', '读取中断', {}, marksRead ? 'unknown' : 'none')
  }
}

export class BatchReader {
  constructor(private readonly store: Records) {}

  async read(scope: Scope, input: unknown, read: Read, cancel: AbortSignal, marksRead = false) {
    const args = batch.safeParse(input)
    if (!args.success) return result('INVALID_ARGUMENT', '指定 1–20 个候选人引用或续读游标，每批最多 10 份')
    const owner = scopeKey(scope)
    const refs = args.data.candidate_refs ? [...new Set(args.data.candidate_refs)] : undefined
    const cursor = args.data.cursor
    const id = cursor ? cursor.split('.')[0]! : digest(owner, refs)
    const stale = () => result('CURSOR_STALE', '原清单、职位或游标已变化，请重新选择')
    if (!/^[0-9a-f]{64}$/.test(id)) return stale()
    const key = 'batch:' + id
    const signal = AbortSignal.any([cancel, AbortSignal.timeout(117000)])
    return this.store.exclusive(key, signal, async () => {
      let progress = await this.store.get<Progress>(key)
      if (progress && progress.expires <= this.store.now()) progress = undefined
      if (!progress) {
        if (!refs) return stale()
        progress = { owner, refs, done: [], expires: this.store.now() + day, token: randomUUID() }
        await this.store.put(key, progress)
      }
      if (progress.owner !== owner || (cursor && cursor !== id + '.' + progress.token)) return stale()
      return this.run(key, id, progress, args.data.limit, scope, read, signal, marksRead)
    })
  }

  private async run(key: string, id: string, progress: Progress, limit: number,
    scope: Scope, read: Read, signal: AbortSignal, marksRead: boolean) {
    // 打开详情可能改已读。若上次在开关详情之间退出，只保留未决项，禁止自动再打开。
    if (progress.opening) {
      progress.done.push({ candidate_ref: progress.opening, status: 'failed', code: 'READ_UNKNOWN' })
      delete progress.opening
      await this.store.put(key, progress)
    }
    const previous = progress.done.slice()
    const items: Item[] = []
    let stop: string | undefined
    for (const candidate_ref of progress.refs.slice(previous.length, previous.length + limit)) {
      if (signal.aborted) { stop = stopCode(signal); break }
      const single = AbortSignal.any([signal, AbortSignal.timeout(15000)])
      try {
        if (marksRead) {
          progress.opening = candidate_ref
          await this.store.put(key, progress)
        }
        const detail = await readDetail(scope, candidate_ref, read, single, marksRead)
        const { code } = detail
        if (code === 'SCOPE_CHANGED') { stop = code; break }
        if (code === 'VIEW_LIMIT') {
          delete progress.opening
          stop = code
          break
        }
        if (detail.success) items.push({ candidate_ref, status: 'completed', summary: detail.data.summary as string })
        else items.push({ candidate_ref, status: code === 'RESUME_UNAVAILABLE' ? 'skipped' : 'failed', code })
      } catch (error) {
        if (error instanceof StorageError) { stop = 'STORAGE_ERROR'; break }
        if (signal.aborted) { stop = stopCode(signal); break }
        if (!single.aborted || marksRead) { stop = 'READ_INTERRUPTED'; break }
        items.push({ candidate_ref, status: 'failed', code: 'TIMEOUT' })
      }
      delete progress.opening
      const { status, code } = items.at(-1)!
      progress.done.push({ candidate_ref, status, code })
      try { await this.store.put(key, progress) }
      catch { stop = 'STORAGE_ERROR'; break }
    }
    // 游标仅在本次领取结束时换代。回执丢失可用同一初始清单找回已保存的位置。
    if (stop !== 'STORAGE_ERROR') {
      progress.token = randomUUID()
      try { await this.store.put(key, progress) }
      catch { stop = 'STORAGE_ERROR' }
    }
    const remaining = progress.refs.length - progress.done.length - Number(!!progress.opening)
    const replay = !items.length && !remaining && !stop
    const reported = replay ? previous : items
    const completed = reported.filter(i => i.status === 'completed').length
    const unresolved = progress.opening || previous.some(item => item.code === 'READ_UNKNOWN')
    const failure = stop ?? reported.find(item => item.code)?.code ?? (unresolved ? 'READ_UNKNOWN' : undefined)
    const code = !failure ? 'OK' : completed ? 'PARTIAL_RESULT' : failure
    const effect = unresolved ? 'unknown' : !replay && marksRead && completed ? 'applied' : 'none'
    const message = replay ? '历史记录已读取 ' + completed + ' 份，本次未重读'
      : '本批已读取 ' + completed + ' 份，剩余 ' + remaining + ' 份'
    return result(code, message, {
      items, previous, remaining, opening: progress.opening,
      next_cursor: remaining && stop !== 'STORAGE_ERROR' ? id + '.' + progress.token : null,
      stop_reason: stop ?? (remaining ? 'batch_limit' : 'exhausted'),
    }, effect)
  }
}
