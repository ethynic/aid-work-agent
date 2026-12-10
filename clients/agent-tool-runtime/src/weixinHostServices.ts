/** Runtime-only relay for one authenticated WeChat MCP call. */
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import type { ApiClient, ClaimedInvocation, WeixinHostReply } from './apiClient.js'
import type { PluginDeclaration } from './providers.js'

export const WEIXIN_HOST_SERVICES = 'weixin_host_services_v1'
const META_KEY = 'aidwork/weixin_service'
const RANGE_TOOL = 'weixin_group_range_summary'
const DAILY_TOOL = 'weixin_group_daily_summary'
const FRIEND_TOOL = 'weixin_friend_add'
const RANGE_REQUIRED = ['target_name', 'start_at', 'end_at']
const FRIEND_STEPS = ['plus', 'menu', 'search_input', 'search_result', 'verify_form']
const SUMMARY_MAX_BYTES = 160 * 1024
const VISION_MAX_BYTES = Math.ceil(5 * 1024 * 1024 / 3) * 4 + 1024

export function supportsWeixinHostServices(plugin?: PluginDeclaration): boolean {
  if (plugin?.plugin_id !== 'ai.aidwork.weixin' || !plugin.declaration.tools.some(tool => tool.name === RANGE_TOOL)) return false
  const range = plugin.manifest.tools.find(tool => (tool as { name?: unknown } | null)?.name === RANGE_TOOL) as {
    inputSchema?: { type?: unknown; additionalProperties?: unknown; required?: unknown;
      properties?: Record<string, { type?: unknown } | undefined> }
  } | undefined
  const schema = range?.inputSchema
  const required = schema?.required
  const properties = schema?.properties
  return Boolean(schema?.type === 'object' && (schema.additionalProperties === undefined || schema.additionalProperties === false)
    && Array.isArray(required) && required.length === RANGE_REQUIRED.length && RANGE_REQUIRED.every(name => required.includes(name))
    && properties && RANGE_REQUIRED.every(name => properties[name]?.type === 'string')
    && Object.keys(properties).every(name => RANGE_REQUIRED.includes(name) || name === 'allow_open_group'))
}

interface LocalToolService {
  arguments: Record<string, unknown>
  requestMeta: Record<string, unknown>
  close(): void
}

function reply(response: ServerResponse, result: WeixinHostReply): void {
  if (response.destroyed) return
  response.writeHead(result.status, { 'Content-Type': 'application/json', Connection: 'close', 'Cache-Control': 'no-store' })
  response.end(JSON.stringify(result.body))
}

class RequestBodyError extends Error {
  constructor(readonly status: 400 | 413) { super('Invalid local service request') }
}

async function requestObject(request: IncomingMessage, limit: number): Promise<Record<string, unknown>> {
  if (Number(request.headers['content-length'] ?? 0) > limit) throw new RequestBodyError(413)
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    size += chunk.length
    if (size > limit) throw new RequestBodyError(413)
    chunks.push(chunk)
  }
  const body = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)))
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new RequestBodyError(400)
  return body as Record<string, unknown>
}

type Backend = Pick<ApiClient, 'weixinSummarize' | 'weixinFriendLocate'>

export function prepareWeixinHostService(api: Backend) {
  return async (inv: ClaimedInvocation, args: Record<string, unknown>, signal: AbortSignal): Promise<LocalToolService | undefined> => {
    const tool = inv.tool_name
    if (inv.provider !== 'weixin' || ![DAILY_TOOL, RANGE_TOOL, FRIEND_TOOL].includes(tool)) return undefined
    const friend = tool === FRIEND_TOOL
    const { grant, tenant_id, ...desktopArgs } = args
    if (!friend && (typeof grant !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(grant) || typeof tenant_id !== 'string' || !tenant_id)) {
      throw new Error('Invalid frozen summary authorization')
    }
    const bounds = tool === DAILY_TOOL ? { business_date: args.business_date } : { start_at: args.start_at, end_at: args.end_at }
    const token = randomBytes(32).toString('base64url')
    const auth = Buffer.from('Bearer ' + token)
    const lifetime = new AbortController()
    const server = createServer({ headersTimeout: 15_000, requestTimeout: 30_000 }, (request, response) => {
      const address = server.address()
      if (request.method !== 'POST' || request.url !== '/' || !address || typeof address === 'string'
          || request.headers.host !== `127.0.0.1:${address.port}`) {
        reply(response, { status: 404, body: {} })
        return
      }
      const submitted = Buffer.from(request.headers.authorization ?? '')
      if (submitted.length !== auth.length || !timingSafeEqual(submitted, auth)) {
        reply(response, { status: 401, body: {} })
        return
      }
      if (!/^application\/json(?:\s*;|$)/i.test(request.headers['content-type'] ?? '')) {
        reply(response, { status: 415, body: {} })
        return
      }
      const disconnected = new AbortController()
      response.once('close', () => { if (!response.writableEnded) disconnected.abort() })
      const requestSignal = AbortSignal.any([lifetime.signal, disconnected.signal])
      void (async () => {
        let body: Record<string, unknown>
        try {
          body = await requestObject(request, friend ? VISION_MAX_BYTES : SUMMARY_MAX_BYTES)
        } catch (error) {
          reply(response, { status: error instanceof RequestBodyError ? error.status : 400, body: {} })
          return
        }
        if (requestSignal.aborted) return
        const fields = Object.keys(body)
        if (friend) {
          if (fields.length !== 2 || typeof body.step !== 'string' || !FRIEND_STEPS.includes(body.step)
              || typeof body.image_url !== 'string' || !body.image_url.startsWith('data:image/png;base64,')) {
            reply(response, { status: 400, body: {} })
            return
          }
          reply(response, await api.weixinFriendLocate({ step: body.step, image_url: body.image_url }, requestSignal))
        } else {
          if (fields.length !== 1 || !Array.isArray(body.messages) || !body.messages.length
              || body.messages.length > 500 || !body.messages.every(message => typeof message === 'string')) {
            reply(response, { status: 400, body: {} })
            return
          }
          reply(response, await api.weixinSummarize(grant as string, { tenant_id, ...bounds, messages: body.messages }, requestSignal))
        }
      })().catch(() => reply(response, { status: 502, body: {} }))
    })
    // Drop malformed HTTP frames and their raw parser buffers without logging them.
    server.on('clientError', (_error, socket) => socket.destroy())
    const close = () => {
      if (lifetime.signal.aborted) return
      lifetime.abort()
      signal.removeEventListener('abort', close)
      server.close()
      server.closeAllConnections()
    }
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject)
      server.listen(0, '127.0.0.1', () => {
        server.off('error', reject)
        resolve()
      })
    })
    const address = server.address()
    server.on('error', close)
    signal.addEventListener('abort', close, { once: true })
    if (signal.aborted || !address || typeof address === 'string') {
      close()
      throw new Error('Local service did not start')
    }

    return { arguments: friend ? args : desktopArgs, requestMeta: { [META_KEY]: { url: `http://127.0.0.1:${address.port}/`, token } }, close }
  }
}
