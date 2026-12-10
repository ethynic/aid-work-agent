import { createHash, randomBytes, timingSafeEqual } from 'node:crypto'
import { createServer } from 'node:http'

const HOST = '127.0.0.1'
const PROBE_PATH = '/aid-runtime-screen-probe/'
const PROBE_LIFETIME_MS = 15_000

export interface ScreenLoopbackProbe {
  descriptor: { port: number; token: string; proof_sha256: string }
  acceptProof(proof: unknown): boolean
  close(): void
}

/** 只在一次已授权的画面会话期间，向配对服务器的网页提供本机证据。 */
export async function openScreenLoopbackProbe(serverUrl: string): Promise<ScreenLoopbackProbe | undefined> {
  const paired = URL.parse(serverUrl)
  if (!paired || !['http:', 'https:'].includes(paired.protocol)) return
  const origin = paired.origin
  const token = randomBytes(16).toString('hex')
  const proof = randomBytes(32).toString('hex')
  const expectedPath = PROBE_PATH + token
  let port = 0
  let provided = false
  let closed = false
  const server = createServer({ headersTimeout: 2_000, requestTimeout: 2_000, maxHeaderSize: 4096 }, (req, res) => {
    res.setHeader('Connection', 'close')
    res.setHeader('Cache-Control', 'no-store')
    if (closed || provided || req.method !== 'GET' || req.url !== expectedPath
      || req.headers.host !== `${HOST}:${port}` || req.headers.origin !== origin) {
      res.writeHead(404).end()
      return
    }
    provided = true
    res.writeHead(200, {
      'Access-Control-Allow-Origin': origin,
      'Content-Type': 'text/plain; charset=utf-8',
      'Content-Length': proof.length,
      'X-Content-Type-Options': 'nosniff',
    }).end(proof, () => server.close())
  })
  const listening = await new Promise<boolean>(resolve => {
    server.on('error', () => resolve(false))
    server.listen(0, HOST, () => {
      const address = server.address()
      if (address && typeof address === 'object') port = address.port
      resolve(port > 0)
    })
  })
  if (!listening) return
  server.unref()
  const close = () => {
    if (closed) return
    closed = true
    clearTimeout(expiration)
    server.close()
    server.closeAllConnections()
  }
  const expiration = setTimeout(close, PROBE_LIFETIME_MS)
  expiration.unref()
  return {
    descriptor: { port, token, proof_sha256: createHash('sha256').update(proof).digest('hex') },
    acceptProof: received => !closed && provided && typeof received === 'string' && /^[a-f0-9]{64}$/.test(received)
      && timingSafeEqual(Buffer.from(proof, 'hex'), Buffer.from(received, 'hex')),
    close,
  }
}
