import { once, on } from 'node:events'
import WebSocket from 'ws'

export function pageKind(url: URL) {
  if (url.protocol !== 'https:') return
  if (url.origin === 'https://passport.zhaopin.com' && url.pathname === '/org/login') return 'login'
  if (url.origin === 'https://rd5.zhaopin.com' || url.origin === 'https://rd6.zhaopin.com') return 'enterprise'
}

type Target = { type: string; url: string; id: string }
type Call = <T>(method: string, params?: object) => Promise<T>
export class TargetError extends Error {}

function classify(url: string, identify: typeof pageKind) {
  try { return identify(new URL(url)) } catch { return undefined }
}

// 只连本机既有目标，不信任发现响应里的任意 WebSocket 地址，不激活或关闭标签页。
export async function withPage<T>(port: number, signal: AbortSignal, identify: typeof pageKind,
  read: (call: Call, kind: NonNullable<ReturnType<typeof pageKind>>) => Promise<T>) {
  const endpoint = '127.0.0.1:' + port
  const response = await fetch('http://' + endpoint + '/json/list', { signal, redirect: 'error' })
  if (!response.ok) {
    await response.body?.cancel()
    throw new Error('CHROME_UNAVAILABLE')
  }
  const targets = (await response.json() as Target[])
    .filter(t => t.type === 'page' && classify(t.url, identify))
  if (!targets.length) throw new TargetError('TARGET_NOT_FOUND')
  if (targets.length !== 1) throw new TargetError('TARGET_AMBIGUOUS')
  const target = targets[0]!
  if (!/^[a-zA-Z0-9_-]+$/.test(target.id)) throw new TargetError('TARGET_CHANGED')
  signal.throwIfAborted()
  const socket = new WebSocket('ws://' + endpoint + '/devtools/page/' + target.id)
  const close = () => socket.terminate()
  const disconnected = new AbortController()
  socket.on('error', () => disconnected.abort())
  socket.on('close', () => disconnected.abort())
  signal.addEventListener('abort', close, { once: true })
  const active = AbortSignal.any([signal, disconnected.signal])
  let id = 0
  // 本次连接只有一个串行读取者，异步通知和其他 ID 均不作为本次响应。
  const call: Call = async (method, params = {}) => {
    active.throwIfAborted()
    const messages = on(socket, 'message', { signal: active })
    const requestId = ++id
    try {
      socket.send(JSON.stringify({ id: requestId, method, params }))
      for (;;) {
        const { value, done } = await messages.next()
        if (done) throw new Error('CDP_CLOSED')
        const frame = JSON.parse(value[0].toString())
        if (frame.id !== requestId) continue
        if (frame.error) throw new Error('CDP_ERROR')
        return frame.result
      }
    } finally {
      await messages.return?.()
    }
  }
  try {
    await once(socket, 'open', { signal: active })
    const { frameTree } = await call<{frameTree: {frame: {url:string}}}>('Page.getFrameTree')
    const kind = classify(frameTree.frame.url, identify)
    if (!kind || kind !== classify(target.url, identify)
        || new URL(frameTree.frame.url).origin !== new URL(target.url).origin) {
      throw new TargetError('TARGET_CHANGED')
    }
    return await read(call, kind)
  } finally {
    signal.removeEventListener('abort', close)
    close()
  }
}
