#!/usr/bin/env node
import { manifest, serve } from '../provider.js'
import { result } from '../result.js'
import { inspect, localPort } from '../status.js'

const usage = 'zhaopin version|doctor|status [--json] 或 zhaopin mcp --stdio（仅只读状态）'

async function main([command, ...args]: string[]) {
  if (command === 'mcp' && args.length === 1 && args[0] === '--stdio') return serve()
  const json = args.includes('--json')
  const known = command && ['version', 'doctor', 'status'].includes(command)
  if ((command === '--help' && !args.length) || (known && args.length === 1 && args[0] === '--help')) {
    console.log(usage)
    return
  }
  if (!known || args.length > Number(json)) {
    process.exitCode = 2
    console.log(json ? JSON.stringify(result('INVALID_ARGUMENT', usage)) : usage)
    return
  }
  if (command === 'version') {
    const info = manifest()
    console.log(json ? JSON.stringify(info) : info.provider_id + ' ' + info.provider_version)
    return
  }
  const report = await inspect(localPort(), AbortSignal.timeout(27000), command === 'doctor')
  console.log(json ? JSON.stringify(report) : report.message + '\n' + JSON.stringify(report.data))
  process.exitCode = report.success ? 0 : 1
}

main(process.argv.slice(2)).catch(() => {
  console.error('智联 CLI 启动失败，请检查依赖和版本')
  process.exitCode = 1
})
