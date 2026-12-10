import { request } from 'node:http'
import { z } from 'zod'

export const WEIXIN_HOST_SERVICE_META = 'aidwork/weixin_service'
const metadataShape = z.object({
  url: z.string().regex(/^http:\/\/127\.0\.0\.1:[0-9]{1,5}\/[^\s\\?#]*$/),
  token: z.string().regex(/^[A-Za-z0-9_-]{1,256}$/),
}).strict()
export type WeixinHostService = z.infer<typeof metadataShape>

export function parseWeixinHostService(metadata: unknown): WeixinHostService | null {
  const parsed = metadataShape.safeParse(metadata)
  if (!parsed.success) return null
  try {
    const endpoint = new URL(parsed.data.url)
    return Number(endpoint.port) > 0 && endpoint.href === parsed.data.url ? parsed.data : null
  } catch {
    return null
  }
}

export type WeixinHostPost = (url: URL, options: {
  method: 'POST'
  headers: Record<string, string>
  body: string
  redirect: 'error'
  signal: AbortSignal
}) => Promise<Response>

export const postWeixinHostService: WeixinHostPost = (url, { method, headers, body, signal }) =>
  new Promise((resolve, reject) => {
    // Keep sensitive payloads on the numeric loopback endpoint, even with proxy settings present.
    const req = request(url, {
      method, headers: { ...headers, 'Content-Length': Buffer.byteLength(body) }, signal, agent: false,
    }, async (res) => {
      try {
        const chunks = []
        let bytes = 0
        for await (const chunk of res) {
          bytes += chunk.length
          if (bytes > 64 * 1024) throw new Error('本机服务回执过长')
          chunks.push(chunk)
        }
        resolve(new Response(bytes ? Buffer.concat(chunks).toString('utf8') : null, { status: res.statusCode ?? 500 }))
      } catch (error) {
        reject(error)
      }
    })
    req.once('error', reject)
    req.end(body)
  })
