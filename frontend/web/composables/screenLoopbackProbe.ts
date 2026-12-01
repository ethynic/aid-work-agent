const LOOPBACK_WAIT_MS = 1_200

/** 失败只能代表没取得同机证明。浏览器的本地/回环网络权限照常生效。 */
export async function readScreenLoopbackProof(input: unknown): Promise<string | undefined> {
  if (!input || typeof input !== 'object') return
  const descriptor = input as Record<string, unknown>
  const { port, token, proof_sha256: expected } = descriptor
  if (typeof port !== 'number' || !Number.isSafeInteger(port) || port < 1 || port > 65_535
    || typeof token !== 'string' || !/^[a-f0-9]{32}$/.test(token)
    || typeof expected !== 'string' || !/^[a-f0-9]{64}$/.test(expected)
    || !globalThis.crypto?.subtle) return
  try {
    const response = await fetch(`http://127.0.0.1:${port}/aid-runtime-screen-probe/${token}`, {
      method: 'GET', mode: 'cors', credentials: 'omit', cache: 'no-store', redirect: 'error',
      referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(LOOPBACK_WAIT_MS),
    })
    if (response.status !== 200 || response.headers.get('content-length') !== '64') {
      void response.body?.cancel().catch(() => {})
      return
    }
    const proof = await response.text()
    if (!/^[a-f0-9]{64}$/.test(proof)) return
    const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(proof))
    const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
    if (actual === expected) return proof
  } catch {
    // 权限拒绝、超时或端口没有目标 Runtime。继续现有 WebRTC 与非同机验证。
  }
}
