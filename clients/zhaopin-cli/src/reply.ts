import { result, stopCode, within } from './result.js'
import { validText } from './input.js'

type Intent = { thread: string; last: string; message: string }
export type Thread = { thread: string; last: string; draft: string }
export type Evidence = {
  thread: string; id: string; after: string; fromMe: boolean; text: string
  confirmed: boolean; rejected?: boolean
}

export function evidenceStatus(value: Evidence | null, thread: string, last: string, sameBody: (text: string) => boolean) {
  if (value && value.thread === thread && value.id && value.id !== last && value.after === last
    && value.fromMe && sameBody(value.text)) {
    if (value.confirmed && !value.rejected) return 'confirmed'
    if (!value.confirmed && value.rejected) return 'rejected'
  }
  return 'inconclusive'
}

// 仅供已绑定且受权的会话适配使用。真实提交在回执持久化、归属与额度实测前不接线。
export async function reply(intent: Intent, commit: boolean, actions: {
  observe(signal: AbortSignal): Promise<Thread>
  fill(text: string, signal: AbortSignal): Promise<void>
  submit(signal: AbortSignal): Promise<void>
  verify(signal: AbortSignal): Promise<Evidence | null>
  record?(): Promise<void>
}, cancel: AbortSignal) {
  if (!intent.thread.trim() || !intent.last.trim() || !validText(intent.message)) {
    return result('INVALID_ARGUMENT', '需要会话、最新消息引用和 1–500 个字符的单行正文')
  }
  const matches = (current: Thread) => current.thread === intent.thread && current.last === intent.last
  const signal = AbortSignal.any([cancel, AbortSignal.timeout(57000)])
  const observe = () => within(signal, s => actions.observe(s))
  try {
    const before = await observe()
    if (!matches(before)) return result('STALE_THREAD', '会话已更新')
    if (before.draft) return result('DRAFT_PRESENT', '保留原有草稿')
    if (!commit) return result('OK', '仅预览，未输入或发送')
    await within(signal, s => actions.fill(intent.message, s))
    const prepared = await observe()
    if (!matches(prepared) || prepared.draft !== intent.message) return result('STALE_THREAD', '会话或草稿已变化')
    signal.throwIfAborted()
    if (actions.record) {
      await actions.record()
      const current = await observe()
      if (!matches(current) || current.draft !== intent.message) return result('STALE_THREAD', '提交前会话或草稿已变化')
    }
    signal.throwIfAborted()
  } catch (error) {
    if (signal.aborted) return result(stopCode(signal), '操作已停止，未提交消息')
    throw error
  }
  try {
    await within(signal, s => actions.submit(s))
    const receipt = await within(signal, s => actions.verify(s))
    const status = evidenceStatus(receipt, intent.thread, intent.last, text => text === intent.message)
    if (status === 'confirmed') return result('OK', '本次消息已确认', {}, 'applied')
    if (status === 'rejected') return result('REJECTED', '本次消息已被拒绝')
  } catch { /* 提交后禁止重试 */ }
  return result('EXECUTION_UNKNOWN', '请核对此次发送记录，勿重复发送', {}, 'unknown')
}
