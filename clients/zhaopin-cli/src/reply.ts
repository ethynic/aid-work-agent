import { result, stopCode, within } from './result.js'
import { validText } from './input.js'

type Intent = { thread: string; last: string; message: string }
type Thread = { thread: string; last: string; draft: string }
type Evidence = { thread: string; id: string; after: string; fromMe: boolean; text: string; confirmed: boolean }

// 仅供已绑定且受权的会话适配使用。真实提交在回执持久化、归属与额度实测前不接线。
export async function reply(intent: Intent, commit: boolean, actions: {
  observe(signal: AbortSignal): Promise<Thread>
  fill(text: string, signal: AbortSignal): Promise<void>
  submit(signal: AbortSignal): Promise<void>
  verify(signal: AbortSignal): Promise<Evidence>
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
  } catch (error) {
    if (signal.aborted) return result(stopCode(signal), '操作已停止，未提交消息')
    throw error
  }
  try {
    await within(signal, s => actions.submit(s))
    const receipt = await within(signal, s => actions.verify(s))
    if (receipt.thread === intent.thread && receipt.id && receipt.id !== intent.last && receipt.after === intent.last
      && receipt.fromMe && receipt.text === intent.message && receipt.confirmed) {
      return result('OK', '本次消息已确认', {}, 'applied')
    }
  } catch { /* 提交后禁止重试 */ }
  return result('EXECUTION_UNKNOWN', '请核对此次发送记录，勿重复发送', {}, 'unknown')
}
