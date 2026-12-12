import { parseArgs } from 'node:util'
import { z } from 'zod'
import { commands, execute } from '../commands.js'
import type { Bindings } from '../page.js'
import { manifest, serve } from '../provider.js'
import { result } from '../result.js'
import { inspect, localPort } from '../status.js'

const usage = 'zhaopin version|doctor|status [--json] 或 zhaopin mcp --stdio（仅只读状态）'

function parameters(args: string[], properties: Record<string, boolean | z.core.JSONSchema.JSONSchema>) {
  const options = Object.fromEntries(Object.entries(properties).map(([key, field]) => [
    key.replaceAll('_', '-'), { type: typeof field === 'object' && field.type === 'boolean' ? 'boolean' as const : 'string' as const },
  ]))
  const { tokens } = parseArgs({ args, options, tokens: true })
  const input: Record<string, unknown> = {}
  for (const token of tokens) {
    if (token.kind !== 'option') throw Error()
    const key = token.name.replaceAll('-', '_')
    if (Object.hasOwn(input, key)) throw Error()
    const value = token.value ?? true
    if (key === 'filters') input[key] = JSON.parse(String(value))
    else if (key === 'candidate_refs') input[key] = String(value).split(',')
    else if (key === 'limit' || key === 'max_chat_units') input[key] = /^\d+$/.test(String(value)) ? Number(value) : NaN
    else input[key] = value
  }
  return input
}

export async function runCli([command, ...args]: string[], ctx?: Bindings) {
  if (command === 'mcp' && args.length === 1 && args[0] === '--stdio') return serve(ctx)
  const json = args.includes('--json')
  const known = command && ['version', 'doctor', 'status'].includes(command)
  const handler = command && ctx ? commands.get(command) : undefined
  if ((command === '--help' && !args.length) || (known && args.length === 1 && args[0] === '--help')) {
    console.log(ctx ? usage + '\n' + [...commands.keys()].join(' ') : usage)
    return
  }
  const invalid = () => {
    process.exitCode = 2
    console.log(json ? JSON.stringify(result('INVALID_ARGUMENT', usage)) : usage)
  }
  const print = (report: ReturnType<typeof result>) => {
    console.log(json ? JSON.stringify(report) : report.message + '\n' + JSON.stringify(report.data))
    process.exitCode = report.success ? 0 : report.code === 'INVALID_ARGUMENT' ? 2 : 1
  }
  if (command && handler && ctx) {
    const schema = z.toJSONSchema(handler.schema, { io: 'input', target: 'draft-7' })
    if (args.length === 1 && args[0] === '--help') return console.log(handler.description, JSON.stringify(schema))
    if (json) args.splice(args.indexOf('--json'), 1)
    let input
    try { input = parameters(args, schema.properties ?? {}) }
    catch { return invalid() }
    return print(await execute(ctx, command, input, new AbortController().signal))
  }
  if (!known || args.length > Number(json)) return invalid()
  if (command === 'version') {
    const info = manifest(ctx)
    console.log(json ? JSON.stringify(info) : info.provider_id + ' ' + info.provider_version)
    return
  }
  const doctor = command === 'doctor'
  const report = await inspect(localPort(), AbortSignal.timeout(doctor ? 3000 : 27000), doctor)
  if (doctor) Object.assign(report, { runtime_readiness: { ready: report.success, reason: report.message } })
  print(report)
}
