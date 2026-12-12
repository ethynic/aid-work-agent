import { randomUUID } from 'node:crypto'

export function result(code: string, message: string, data: Record<string, unknown> = {},
                       effect: 'none' | 'applied' | 'unknown' = 'none') {
  return {
    success: code === 'OK', code, message, effect, data,
    retryable: effect === 'none' && ['BUSY', 'CHROME_UNAVAILABLE'].includes(code),
    run_id: randomUUID(),
  }
}

export function stopCode(signal: AbortSignal) {
  return signal.reason?.name === 'TimeoutError' ? 'TIMEOUT' : 'CANCELLED'
}

// 取消等待不撤销已发生的动作。适配器还需在实际输入前检查同一 signal。
export async function within<T>(signal: AbortSignal, action: (signal: AbortSignal) => Promise<T>) {
  signal.throwIfAborted()
  let abort: () => void
  const stopped = new Promise<never>((_, reject) => {
    abort = () => reject(signal.reason)
    signal.addEventListener('abort', abort, { once: true })
  })
  try {
    return await Promise.race([action(signal), stopped])
  } finally {
    signal.removeEventListener('abort', abort!)
  }
}
