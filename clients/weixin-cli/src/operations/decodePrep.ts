import { fileURLToPath } from 'node:url'
import { runWeixinOperation } from './context.js'
import type { OperationResult, OpContext, WeixinOperation } from './types.js'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { recoverLinuxDatabaseKeys, type LinuxDbKey, type LinuxMemDeps } from '../platform/linuxmem.js'

export const DECODE_PREP_DRIVER_PATH = fileURLToPath(new URL('../../../drivers/ps1/decode-prep.ps1', import.meta.url))

export interface DecodePrepData {
  encrypted_key: string
  data_root: string
  database_count: number
}

export interface DecodePrepArgs {
  data_root?: string
}

export interface LinuxKeysPayload {
  dataRoot: string
  entries: LinuxDbKey[]
}

export type RunLinuxDecodeFn = (dataRoot: string, signal: AbortSignal) => Promise<LinuxKeysPayload>

export function runLinuxDecode(dataRoot: string, signal: AbortSignal, deps: LinuxMemDeps = {}): Promise<LinuxKeysPayload> {
  return recoverLinuxDatabaseKeys(dataRoot, deps, signal).then((entries) => ({ dataRoot, entries }))
}

export async function fetchDecodePrepData(runDriverFn: RunPowerShellDriverFn, signal: AbortSignal): Promise<DecodePrepData> {
  const data = await runDriverFn({ script: DECODE_PREP_DRIVER_PATH, signal, useVisionProxy: false })
  return {
    encrypted_key: String(data.encrypted_key),
    data_root: String(data.data_root),
    database_count: Number(data.database_count),
  }
}

export interface DecodePrepDeps {
  runDriverFn?: RunPowerShellDriverFn
  runLinuxFn?: RunLinuxDecodeFn
  platform?: () => NodeJS.Platform
}

export function createWeixinDecodePrepOperation(deps: DecodePrepDeps = {}): WeixinOperation<DecodePrepArgs> {
  const runDriverFn = deps.runDriverFn ?? runPowerShellDriver
  const runLinuxFn = deps.runLinuxFn ?? runLinuxDecode
  const platform = deps.platform ?? (() => process.platform)
  return {
    name: 'weixin_decode_prep',
    execute(args: DecodePrepArgs, ctx: OpContext): Promise<OperationResult> {
      return runWeixinOperation(
        'readonly',
        ctx,
        () => null,
        async () => {
          ctx.progress({ stage: 'execute', message: '解码准备' })
          if (platform() === 'linux') {
            const payload = await runLinuxFn(args.data_root as string, ctx.signal)
            return {
              message: `解码就绪（${payload.entries.length} 个数据库）`,
              data: { ready: true, platform: 'linux', database_count: payload.entries.length, data_root: payload.dataRoot },
            }
          }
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
