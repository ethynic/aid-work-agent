import { randomUUID } from 'node:crypto'
import { DesktopLockTimeoutError } from '@aid/local-tool-host-core/legacy/desktopLock'
import { z } from 'zod'
import { greet, send, verify } from './delivery.js'
import { selectJob, validText } from './input.js'
import type { Bindings, Context, Field, Filter, Snapshot } from './page.js'
import { day, digest, Records, StorageError } from './records.js'
import { batch, BatchReader, inbox, jobs, limit, listInbox, listJobs, ref, resumeDetail, scopeKey } from './recruiting.js'
import { result, stopCode, within } from './result.js'

type Cursor = { query: string; seen: string[]; expires: number }
const pagination = { limit, cursor: ref.optional() }
const source = { job_ref: ref, source: z.enum(['recommend', 'search']) }
const flag = z.boolean().default(false)

async function paginate<T>(ctx: Context, name: string, args: { limit: number; cursor?: string },
  snapshot: Snapshot<T>, key: (row: T) => string, data: Record<string, unknown> = {}) {
  const { store, page } = ctx
  const { limit, cursor, ...params } = args
  const query = digest(name, scopeKey(page.scope), params, data.filter_ref)
  const saved = cursor ? await store.get<Cursor>('page:' + cursor) : undefined
  const rows = new Map(snapshot.rows.map(row => [key(row), row]))
  if (cursor && (!saved || saved.query !== query || saved.expires <= store.now() || !rows.has(saved.seen.at(-1)!))) {
    return result('CURSOR_STALE', '条件、来源或锚点已变化，请重新列出', {
      previous: saved?.query === query ? saved.seen.length : null,
    })
  }
  for (const ref of saved?.seen ?? []) rows.delete(ref)
  const items = [...rows.values()].slice(0, limit)
  const more = rows.size > limit
  const next_cursor = more ? randomUUID() : null
  if (next_cursor) {
    const seen = [...(saved?.seen ?? []), ...items.map(key)]
    await store.put('page:' + next_cursor, { query, seen, expires: saved?.expires ?? store.now() + day })
  }
  const stop_reason = more ? 'page_limit' : snapshot.exhausted ? 'exhausted' : 'NO_PROGRESS'
  return result(stop_reason === 'NO_PROGRESS' ? items.length ? 'PARTIAL_RESULT' : 'NO_PROGRESS' : 'OK',
    '本页 ' + items.length + ' 条', { ...data, items, next_cursor, stop_reason })
}

function criteria(filters: Filter[]) {
  return filters.map(f => ({ label: f.label, options: [...f.options].sort() }))
    .sort((a, b) => a.label.localeCompare(b.label))
}

function active(fields: Field[]) {
  return criteria(fields.filter(f => f.selected.length).map(f => ({ label: f.label, options: f.selected })))
}

function validFilters(fields: Field[], filters: Filter[]) {
  return new Set(filters.map(f => f.label)).size === filters.length && filters.every(f => {
    const found = fields.filter(field => field.label === f.label)
    const field = found[0]
    return found.length === 1 && field?.enabled && (field.multiple || f.options.length === 1)
      && new Set(f.options).size === f.options.length && f.options.every(value => field.options.includes(value))
  })
}

function command<T extends z.ZodType>(description: string, schema: T,
  run: (ctx: Context, args: z.infer<T>, signal: AbortSignal) => Promise<ReturnType<typeof result>>) {
  return {
    description, schema,
    async execute(ctx: Context, name: string, input: Record<string, unknown>, signal: AbortSignal) {
      const parsed = schema.safeParse(input)
      if (!parsed.success) return result('INVALID_ARGUMENT', '请核对参数、取值范围和互斥选项')
      const { scope } = ctx.page
      if (!scope.enterprise || !scope.account || !scope.job || !scope.source) return result('SCOPE_CHANGED', '无法核实当前身份')
      if (name !== 'select-job' && name !== 'list-chats' && input.job_ref && input.job_ref !== scope.job) {
        return result('JOB_CHANGED', '当前职位已变化')
      }
      if (input.source && input.source !== scope.source) return result('SCOPE_CHANGED', '当前来源已变化')
      return run(ctx, parsed.data, signal)
    },
  }
}

const changed = () => result('FILTER_CHANGED', '实际筛选与预期不同，请重新核实')
const registry = {
  'list-jobs': command('按职位名列出可见职位', jobs.extend(pagination), async (ctx, args, signal) => {
    const page = await within(signal, s => ctx.page.jobs(s))
    return paginate(ctx, 'jobs', args, { ...page, rows: listJobs(page.rows, { keyword: args.keyword }) }, r => r.job_ref)
  }),
  'select-job': command('按唯一引用切换工作职位', z.strictObject({ job_ref: ref }), async ({ page }, args, signal) => {
    const { port, observe, click } = page.selection(args.job_ref, signal)
    await selectJob(port, page.scope.account, args.job_ref, () => within(signal, observe), signal, click)
    return result('OK', '已核实当前职位', args)
  }),
  'list-inbox': command('按职位、来源与已读状态列收件', inbox.extend({ job_ref: ref, ...pagination }), async (ctx, args, signal) => {
    const page = await within(signal, s => ctx.page.inbox(s))
    const rows = listInbox(page.rows, { kind: args.kind, unread_only: args.unread_only })
    return paginate(ctx, 'inbox', args, { ...page, rows }, r => r.inbox_ref, {
      unknown_unread: page.rows.filter(r => r.unread === null).length,
      unknown_kind: page.rows.filter(r => r.kind === 'unknown').length,
    })
  }),
  'filter-options': command('查看当前来源实际可用的筛选', z.strictObject(source), async ({ page }, _, signal) => {
    return result('OK', '已读取筛选项', { fields: await within(signal, s => page.fields(s)) })
  }),
  filter: command('替换全部筛选或清空，filters 和 clear 二选一', z.strictObject({
    ...source, filters: z.array(z.strictObject({ label: ref, options: z.array(ref).min(1) })).min(1).optional(),
    clear: flag,
  }).refine(args => args.clear !== !!args.filters), async ({ page }, args, signal) => {
    const fields = () => within(signal, s => page.fields(s))
    const before = await fields()
    const requested = criteria(args.filters ?? [])
    if (!validFilters(before, requested)) return result('FILTER_UNAVAILABLE', '筛选字段或选项不可用')
    if (digest(active(before)) !== digest(requested)) {
      await within(signal, s => page.setFilters(requested, s))
      if (digest(active(await fields())) !== digest(requested)) return changed()
    }
    return result('OK', '筛选已核实', { filter_ref: digest(scopeKey(page.scope), requested), filters: requested })
  }),
  'list-candidates': command('列出推荐或按原关键词搜索，搜索须有 keywords，推荐禁用', z.strictObject({
    ...source, keywords: ref.optional(), filter_ref: ref.optional(), ...pagination,
  }).refine(a => (a.source === 'search') === !!a.keywords), async (ctx, args, signal) => {
    const filters = active(await within(signal, s => ctx.page.fields(s)))
    const filter_ref = digest(scopeKey(ctx.page.scope), filters)
    if (args.filter_ref && args.filter_ref !== filter_ref) return changed()
    const page = await within(signal, s => ctx.page.candidates(args.keywords, s))
    if (digest(active(await within(signal, s => ctx.page.fields(s)))) !== digest(filters)) return changed()
    return paginate(ctx, 'candidates', args, page, r => r.candidate_ref, { filters, filter_ref, source: args.source })
  }),
  'resume-detail': command('显式读取一份简历', z.strictObject({ candidate_ref: ref }), async ({ page }, args, signal) => {
    return resumeDetail(page.scope, args.candidate_ref, page.read.bind(page), signal, page.marksRead)
  }),
  'resume-batch': command('按清单分批读取，candidate_refs 和 cursor 二选一', batch, async ({ page, store }, args, signal) => {
    return new BatchReader(store).read(page.scope, args, page.read.bind(page), signal, page.marksRead)
  }),
  'list-chats': command('按职位或未读状态列出已有会话', z.strictObject({
    job_ref: ref.optional(), unread_only: flag, ...pagination,
  }), async (ctx, args, signal) => {
    const page = await within(signal, s => ctx.page.chats(s))
    const scoped = page.rows.filter(r => !args.job_ref || r.job_ref === args.job_ref)
    const rows = scoped.filter(r => !args.unread_only || r.unread === true)
    return paginate(ctx, 'chats', args, { ...page, rows }, r => r.chat_ref, {
      unknown_unread: scoped.filter(r => r.unread === null).length,
    })
  }),
  'read-chat': command('按消息引用向前读，排除锚点，可能置已读', z.strictObject({
    chat_ref: ref, before: ref.optional(), limit,
  }), async ({ page }, args, signal) => {
    const view = await within(signal, s => page.history(args.chat_ref, args.before, args.limit, s))
    if (view.chat_ref !== args.chat_ref) return result('TARGET_CHANGED', '会话归属不符', {}, 'unknown')
    const end = args.before ? view.messages.findIndex(m => m.message_ref === args.before) : view.messages.length
    if (end < 0) return result('CURSOR_STALE', '消息锚点不可用')
    const items = view.messages.slice(Math.max(0, end - args.limit), end)
    return result('OK', '已读取会话', {
      items, oldest: items[0]?.message_ref ?? null, latest: view.latest,
    }, view.marksRead ? 'applied' : 'none')
  }),
  greet: command('仅预览默认话术。提交须用预览引用及允许沟通额度', z.strictObject({
    candidate_ref: ref, max_chat_units: z.number().int().min(0).max(1).default(0), commit: flag,
  }), greet),
  'send-to': command('按最近消息基线预览或提交，chat_ref 和 inbox_ref 二选一', z.strictObject({
    chat_ref: ref.optional(), inbox_ref: ref.optional(), message: z.string().refine(validText),
    expected_last: ref, commit: flag,
  }).refine(a => !!a.chat_ref !== !!a.inbox_ref), send),
  'verify-send': command('只读核对此次发送', z.strictObject({ receipt_ref: ref }), (ctx, args, s) => verify(ctx, args.receipt_ref, s)),
}

export const commands = new Map(Object.entries(registry))

export async function execute(ctx: Bindings, name: string, input: Record<string, unknown>, cancel: AbortSignal) {
  const handler = commands.get(name)
  if (!handler) return result('INVALID_ARGUMENT', '未知命令')
  const ms = name === 'resume-batch' ? 117000 : ['send-to', 'greet'].includes(name) ? 57000 : 27000
  const budget = new AbortController()
  const timer = setTimeout(() => budget.abort(new DOMException('timeout', 'TimeoutError')), ms)
  const signal = AbortSignal.any([cancel, budget.signal])
  try {
    signal.throwIfAborted()
    const store = ctx.store ?? new Records()
    const report = await handler.execute({ page: ctx.page, store }, name, input, signal)
    if (store instanceof Records && report.code !== 'BUSY') await store.cleanup(signal)
    return report
  } catch (error) {
    if (error instanceof StorageError) return result('STORAGE_ERROR', '无法安全读写本机记录')
    if (signal.aborted) return result(stopCode(signal), '操作已停止')
    if (error instanceof DesktopLockTimeoutError) return result('BUSY', '此清单或会话正在处理')
    return result('PAGE_UNAVAILABLE', '请检查当前页面与目标')
  } finally {
    clearTimeout(timer)
  }
}
