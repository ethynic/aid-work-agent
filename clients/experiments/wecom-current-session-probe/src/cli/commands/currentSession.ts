import { fileURLToPath } from 'node:url'
import { runCliOperation } from '../render.js'
import { runWecomOperation } from '../../operations/context.js'
import {
  CancelledError,
  CodedOperationError,
  type ErrorCode,
  type OpContext,
  type WecomOperation,
} from '../../operations/types.js'
import { runLocaldbPy, type LocaldbPyResult, type RunLocaldbPyDeps, type RunLocaldbPyOpts } from '../../platform/localdb/driver.js'

export const DRIVER_PATH = fileURLToPath(
  new URL('../../../../drivers/py/wecom_current_session.py', import.meta.url),
)

export interface CurrentSessionCommandOptions {
  pid?: string
  selfVid?: string
  json?: boolean
}

export type RunCurrentSessionDriverFn = (
  args: string[],
  opts?: RunLocaldbPyOpts,
  deps?: RunLocaldbPyDeps,
) => Promise<LocaldbPyResult>

export interface CurrentSessionDeps {
  platform?: NodeJS.Platform
  runDriverFn?: RunCurrentSessionDriverFn
  driverPath?: string
}

const POS_INT_RE = /^[1-9]\d*$/
const MAX_UINT32 = 0xffffffff
const MAX_INT64 = 0x7fffffffffffffffn

const DRIVER_ERROR_MAP: Readonly<Record<string, ErrorCode>> = {
  BAD_ARGS: 'INVALID_ARGUMENT',
  WINDOWS_REQUIRED: 'WINDOWS_REQUIRED',
  WECOM_NOT_FOUND: 'WECOM_NOT_FOUND',
  CONTENT_UNAVAILABLE: 'CONTENT_UNAVAILABLE',
  VERSION_UNSUPPORTED: 'VERSION_UNSUPPORTED',
  INTERNAL_ERROR: 'INTERNAL_ERROR',
}

const NAME_REASON_ZH: Readonly<Record<string, string>> = {
  model_not_loaded: '会话或联系人模型未加载',
  name_conflict: '匹配到多个不同名称，存在冲突',
  self_vid_unknown: '无法推断本人 vid，请指定 --self-vid',
  no_user_name: '联系人模型未携带名称',
}

function validateArgs(args: CurrentSessionCommandOptions): string | null {
  if (args.pid === undefined || args.pid.length === 0) {
    return '缺少必填参数 --pid（企微主进程 PID，正整数）'
  }
  if (!POS_INT_RE.test(args.pid) || Number(args.pid) > MAX_UINT32) {
    return `--pid 必须为正整数（收到：${args.pid}）`
  }
  if (args.selfVid !== undefined) {
    if (!POS_INT_RE.test(args.selfVid) || BigInt(args.selfVid) > MAX_INT64) {
      return `--self-vid 必须为正整数（收到：${args.selfVid}）`
    }
  }
  return null
}

function formatSuccessMessage(data: Record<string, unknown>): string {
  const status = data.status
  const conversationId = typeof data.conversation_id === 'string' ? data.conversation_id : ''
  if (status === 'found') {
    const name = typeof data.name === 'string' ? data.name : ''
    return `当前会话：${name}（${conversationId}）`
  }
  const reasonKey = typeof data.name_reason === 'string' ? data.name_reason : ''
  let reasonText = NAME_REASON_ZH[reasonKey] ?? (reasonKey || '原因未知')
  if (reasonKey === 'name_conflict' && Array.isArray(data.name_candidates)) {
    const candidates = data.name_candidates.filter((c): c is string => typeof c === 'string')
    if (candidates.length > 0) {
      reasonText += `（候选：${candidates.join('、')}）`
    }
  }
  return `已定位当前会话 ID ${conversationId}，名称未解析（${reasonText}）`
}

export function createCurrentSessionOperation(
  deps: CurrentSessionDeps = {},
): WecomOperation<CurrentSessionCommandOptions> {
  const platform = deps.platform ?? process.platform
  const runDriverFn = deps.runDriverFn ?? runLocaldbPy
  const driverPath = deps.driverPath ?? DRIVER_PATH

  return {
    name: 'wecom_current_session',
    execute: (args: CurrentSessionCommandOptions, ctx: OpContext) =>
      runWecomOperation(
        'readonly',
        ctx,
        () => validateArgs(args),
        async (opCtx) => {
          if (platform !== 'win32') {
            throw new CodedOperationError(
              'WINDOWS_REQUIRED',
              'current-session 仅支持 Windows 平台',
              'none',
            )
          }
          const pyArgs = ['--pid', args.pid!]
          if (args.selfVid !== undefined) {
            pyArgs.push('--self-vid', args.selfVid)
          }
          const res = await runDriverFn(pyArgs, { signal: opCtx.signal }, { driverPath })
          if (opCtx.signal.aborted) {
            throw new CancelledError()
          }
          if (!res.ok || res.data === null) {
            throw new CodedOperationError(
              'LOCALDB_UNAVAILABLE',
              `当前会话探测驱动未完成：${res.error ?? '未知错误'}`,
              'none',
            )
          }
          if (res.data.ok !== true) {
            const rawErr = typeof res.data.error === 'string' ? res.data.error : 'INTERNAL_ERROR'
            const code: ErrorCode = DRIVER_ERROR_MAP[rawErr] ?? 'INTERNAL_ERROR'
            const message =
              typeof res.data.message === 'string' && res.data.message.length > 0
                ? res.data.message
                : `当前会话探测失败（${rawErr}）`
            const failData: Record<string, unknown> = {}
            if (typeof res.data.stage === 'string') failData.stage = res.data.stage
            if (
              res.data.evidence !== null &&
              typeof res.data.evidence === 'object' &&
              !Array.isArray(res.data.evidence)
            ) {
              failData.evidence = res.data.evidence
            }
            throw new CodedOperationError(code, message, 'none', failData)
          }
          const { ok: _ok, ...data } = res.data
          return {
            message: formatSuccessMessage(data),
            data,
          }
        },
      ),
  }
}

export async function currentSessionCommand(
  opts: CurrentSessionCommandOptions,
  deps?: CurrentSessionDeps,
): Promise<number> {
  return runCliOperation(createCurrentSessionOperation(deps), opts, { json: opts.json })
}
