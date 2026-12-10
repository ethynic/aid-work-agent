/** Test MCP provider that consumes Runtime's private HTTP service without a WeChat desktop. */
import assert from 'node:assert/strict'
import { Server } from '@modelcontextprotocol/sdk/server/index.js'
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js'
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js'

const types = {
  weixin_group_range_summary: ['target_name', 'start_at', 'end_at'],
  weixin_group_daily_summary: ['target_name', 'business_date'],
  weixin_friend_add: ['identifier'],
} as const

const server = new Server({ name: 'fake-weixin-host-service', version: '1.0.0' }, { capabilities: { tools: {} } })
server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools: Object.entries(types).map(([name, fields]) => ({
  name, inputSchema: { type: 'object', required: [...fields],
    properties: Object.fromEntries(fields.map(field => [field, { type: 'string' }])) },
})) }))
server.setRequestHandler(CallToolRequestSchema, async ({ params }) => {
  assert.equal(process.env.AIDWORK_RUNTIME_DEVICE_TOKEN, undefined)
  assert.equal(process.env.AIDWORK_RUNTIME_SERVER, undefined)
  const name = params.name as keyof typeof types
  assert.deepEqual(Object.keys(params.arguments ?? {}).sort(), [...types[name]].sort())
  const meta = params._meta?.['aidwork/weixin_service'] as { url: string; token: string }
  assert(meta?.token)
  const friend = name === 'weixin_friend_add'
  const response = await fetch(meta.url, { method: 'POST', redirect: 'error',
    headers: { Authorization: 'Bearer ' + meta.token, 'Content-Type': 'application/json' },
    body: JSON.stringify(friend ? { step: 'plus', image_url: 'data:image/png;base64,iVBORw0KGgo=' }
      : { messages: ['synthetic local-only source'] }),
  })
  assert.equal(response.status, 200)
  const reply = await response.json() as Record<string, unknown>
  const data = friend ? { status: 'friend_added', content: reply.content } : { summary: reply.summary, message_count: 1 }
  const result = { success: true, effect: friend ? 'applied' : 'none', code: 'OK', data,
    message: 'fixture completed', retryable: false, run_id: 'fixture-run' }
  return { structuredContent: result, content: [{ type: 'text', text: JSON.stringify(result) }] }
})
await server.connect(new StdioServerTransport())
