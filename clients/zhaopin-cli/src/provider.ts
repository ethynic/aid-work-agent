import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { Server } from '@modelcontextprotocol/sdk/server/index.js'
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js'
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js'
import { result } from './result.js'
import { inspect, localPort } from './status.js'
import { z } from 'zod'
import { commands, execute } from './commands.js'
import type { Bindings } from './page.js'

const version: string = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).version
const status = {
  name: 'zhaopin_status',
  title: '检查智联企业端标签',
  description: '只读检查本机 Chrome 中唯一的智联企业域或登录标签。无法据此确认登录成功、职位和权益。',
  inputSchema: { type: 'object' as const, properties: {}, additionalProperties: false },
  annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
}

function businessTools() {
  return [...commands].map(([name, command]) => ({
    name: 'zhaopin_' + name.replaceAll('-', '_'), description: command.description,
    inputSchema: z.toJSONSchema(command.schema, { io: 'input', target: 'draft-7' }),
  }))
}

export function manifest(ctx?: Bindings) {
  const tools = [status, ...(ctx ? businessTools() : [])]
  const canonical = JSON.stringify(tools, (_, value) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).sort().map(k => [k, value[k]]))
      : value)
  return {
    provider_id: 'ai.aidwork.zhaopin-recruiting', provider_version: version,
    protocol: 'mcp', transport: 'stdio', platforms: ['win32-x64'],
    entrypoint: ['dist/cli/index.js', 'mcp', '--stdio'], tools,
    schema_digest: 'sha256:' + createHash('sha256').update(canonical).digest('hex'),
    execution_target: 'local_required', min_mcp_protocol_version: '2024-11-05',
    tool_declaration: { version: 1, tools: tools.map(({ name }) => ({ name })) },
  }
}

export async function serve(ctx?: Bindings) {
  const server = new Server({ name: 'zhaopin-cli', version }, {
    capabilities: { tools: {} },
    instructions: ctx ? '串行调用。外发默认预览，未知结果只查证。'
      : '本机 Chrome 需打开唯一智联企业端标签。仅可查询页面状态，串行调用，不读取简历、不输入、不发送。',
  })
  let busy = false
  const shutdown = new AbortController()
  process.stdin.once('end', () => shutdown.abort())
  const tools = manifest(ctx).tools
  server.setRequestHandler(ListToolsRequestSchema, () => ({ tools }))
  server.setRequestHandler(CallToolRequestSchema, async ({ params }, extra) => {
    // 业务失败也是有效回执。Runtime 会优先按 MCP isError 丢弃业务数据。
    const respond = (value: ReturnType<typeof result>) => ({
      structuredContent: value, content: [{ type: 'text' as const, text: JSON.stringify(value) }],
    })
    if (!tools.some(t => t.name === params.name) || (params.name === status.name && Object.keys(params.arguments ?? {}).length)) {
      return respond(result('INVALID_ARGUMENT', '工具或参数不受支持'))
    }
    if (busy) return respond(result('BUSY', '已有检查在进行'))
    busy = true
    try {
      if (ctx && params.name !== status.name) {
        const name = params.name.slice('zhaopin_'.length).replaceAll('_', '-')
        return respond(await execute(ctx, name, params.arguments ?? {}, AbortSignal.any([shutdown.signal, extra.signal])))
      }
      const signal = AbortSignal.any([shutdown.signal, extra.signal, AbortSignal.timeout(27000)])
      return respond(await inspect(localPort(), signal))
    } finally {
      busy = false
    }
  })
  await server.connect(new StdioServerTransport())
}
