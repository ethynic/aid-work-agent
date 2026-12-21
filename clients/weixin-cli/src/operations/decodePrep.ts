import { fileURLToPath } from 'node:url'
import { runWeixinOperation } from './context.js'
import type { OperationResult, OpContext, WeixinOperation } from './types.js'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'

export const DECODE_PREP_DRIVER_PATH = fileURLToPath(new URL('../../../drivers/ps1/decode-prep.ps1', import.meta.url))

export interface DecodePrepData {
  encrypted_key: string
  data_root: string
  database_count: number
}

export async function fetchDecodePrepData(runDriverFn: RunPowerShellDriverFn, signal: AbortSignal): Promise<DecodePrepData> {
  const data = await runDriverFn({ script: DECODE_PREP_DRIVER_PATH, signal, useVisionProxy: false })
  return {
    encrypted_key: String(data.encrypted_key),
    data_root: String(data.data_root),
    database_count: Number(data.database_count),
  }
}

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
          const prep = await fetchDecodePrepData(runDriverFn, ctx.signal)
          return {
            message: `解码就绪（${prep.database_count} 个数据库）`,
            data: { ready: true, encrypted_key: prep.encrypted_key, database_count: prep.database_count, data_root: prep.data_root },
          }
        },
      )
    },
  }
}
