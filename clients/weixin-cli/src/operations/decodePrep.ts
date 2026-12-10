import { fileURLToPath } from 'node:url'
import { runWeixinOperation } from './context.js'
import type { OperationResult, OpContext, WeixinOperation } from './types.js'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'

const DRIVER_PATH = fileURLToPath(new URL('../../../drivers/ps1/decode-prep.ps1', import.meta.url))

export function createWeixinDecodePrepOperation(
  deps: { runDriverFn?: RunPowerShellDriverFn } = {},
): WeixinOperation<Record<string, never>> {
  const runDriverFn = deps.runDriverFn ?? runPowerShellDriver
  return {
    name: 'weixin_decode_prep',
    execute(_args: Record<string, never>, ctx: OpContext): Promise<OperationResult> {
      return runWeixinOperation(
        'readonly',
        ctx,
        () => null,
        async () => {
          ctx.progress({ stage: 'execute', message: '解码准备' })
          const data = await runDriverFn({ script: DRIVER_PATH, signal: ctx.signal, useVisionProxy: false })
          const blob = String(data.encrypted_key)
          const count = Number(data.database_count)
          return {
            message: `解码就绪（${count} 个数据库）`,
            data: { ready: true, encrypted_key: blob, database_count: count },
          }
        },
      )
    },
  }
}
