import type { selectJob } from './input.js'
import type { Records } from './records.js'
import type { Read, Scope } from './recruiting.js'
import type { Evidence, Thread } from './reply.js'

export type Filter = { label: string; options: string[] }
export type Field = Filter & { selected: string[]; multiple: boolean; enabled: boolean }
export type Greeting = {
  candidate: string; thread: string; last: string; template: string | null
  units: number | null; contacted: boolean
}
export type Snapshot<T> = { rows: T[]; exhausted: boolean }

// 每次观察、翻页和输入均需在原企业、账号、职位与来源内重新确认引用。
// 快照应包含此前的锚点。未见明确底部时 exhausted=false，不推断为空。
// 只读解析 replyTarget 不得打开会话或改已读，不能无代价直接回复则返回 null。
export interface Page {
  scope: Scope
  jobs(s: AbortSignal): Promise<Snapshot<{ job_ref: string; name: string }>>
  selection(job: string, s: AbortSignal): {
    port: number; observe: Parameters<typeof selectJob>[3]; click?: Parameters<typeof selectJob>[5]
  }
  inbox(s: AbortSignal): Promise<Snapshot<{ inbox_ref: string; unread: boolean | null; kind: string }>>
  fields(s: AbortSignal): Promise<Field[]>
  setFilters(filters: Filter[], s: AbortSignal): Promise<void>
  candidates(keywords: string | undefined, s: AbortSignal): Promise<Snapshot<{ candidate_ref: string }>>
  read: Read
  marksRead: boolean
  chats(s: AbortSignal): Promise<Snapshot<{ chat_ref: string; job_ref: string | null; unread: boolean | null }>>
  history(chat: string, before: string | undefined, limit: number, s: AbortSignal): Promise<{
    chat_ref: string; messages: { message_ref: string }[]; latest: string | null; marksRead: boolean
  }>
  replyTarget(ref: { chat_ref?: string; inbox_ref?: string }, s: AbortSignal): Promise<string | null>
  observe(thread: string, s: AbortSignal): Promise<Thread>
  fill(thread: string, text: string, s: AbortSignal): Promise<void>
  greeting(candidate: string, s: AbortSignal): Promise<Greeting>
  // 提交前在同一目标原子核对基线、草稿或模板与权益，同时检查取消信号。
  submit(intent: Greeting | { thread: string; last: string; message: string }, s: AbortSignal): Promise<void>
  evidence(thread: string, after: string, s: AbortSignal): Promise<Evidence | null>
}

export type Context = { page: Page; store: Records }
export type Bindings = { page: Page; store?: Records }
