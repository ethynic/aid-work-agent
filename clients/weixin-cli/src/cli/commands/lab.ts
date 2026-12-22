import { createWeixinChatExportOperation, type ChatExportArgs } from '../../operations/chatExport.js'
import { createWeixinDecodePrepOperation } from '../../operations/decodePrep.js'
import type { WeixinOperation } from '../../operations/types.js'
import { flagString, type ParsedArgs } from '../args.js'
import { runCliOperation } from '../render.js'

const DECODE_PREP_USAGE = '用法：lab --domain decode-prep'
const CHAT_EXPORT_USAGE = '用法：lab --domain chat-export --name <会话名> [--limit N]'
const DECODE_PREP_USAGE_LINUX = '用法：lab --domain decode-prep --data-root <数据根目录>'
const CHAT_EXPORT_USAGE_LINUX = '用法：lab --domain chat-export --name <会话名> [--limit N] --data-root <数据根目录>'

export interface LabCommandDeps {
  createChatExportOperation?: (args: ChatExportArgs) => WeixinOperation<ChatExportArgs>
  platform?: () => NodeJS.Platform
}

function parseChatExportArgs(args: ParsedArgs, linux: boolean): ChatExportArgs | null {
  for (const key of args.flags.keys()) {
    if (key !== 'domain' && key !== 'name' && key !== 'limit' && !(linux && key === 'data-root')) return null
  }
  const name = flagString(args, 'name')
  if (name === undefined || name.length === 0) return null
  let limit = 100
  if (args.flags.has('limit')) {
    const raw = flagString(args, 'limit')
    if (raw === undefined || !/^[1-9]\d*$/.test(raw)) return null
    limit = Number(raw)
  }
  if (!linux) return { name, limit }
  const dataRoot = flagString(args, 'data-root')
  if (dataRoot === undefined || dataRoot.length === 0) return null
  return { name, limit, data_root: dataRoot }
}

export async function labCommand(args: ParsedArgs, deps: LabCommandDeps = {}): Promise<number> {
  const platform = deps.platform
  const linux = (platform ?? (() => process.platform))() === 'linux'
  const decodeUsage = linux ? DECODE_PREP_USAGE_LINUX : DECODE_PREP_USAGE
  const chatUsage = linux ? CHAT_EXPORT_USAGE_LINUX : CHAT_EXPORT_USAGE
  const domain = flagString(args, 'domain')
  const usage = domain === 'chat-export' ? chatUsage : decodeUsage
  if (args.positional.length !== 1 || args.duplicateFlags.size > 0) {
    console.error(usage)
    return 2
  }
  if (domain === 'decode-prep') {
    if (linux) {
      const dataRoot = flagString(args, 'data-root')
      if (args.flags.size !== 2 || !args.flags.has('data-root') || dataRoot === undefined || dataRoot.length === 0) {
        console.error(decodeUsage)
        return 2
      }
      return runCliOperation(createWeixinDecodePrepOperation(platform ? { platform } : {}), { data_root: dataRoot }, { json: true })
    }
    if (args.flags.size !== 1) {
      console.error(DECODE_PREP_USAGE)
      return 2
    }
    return runCliOperation(createWeixinDecodePrepOperation(), {}, { json: true })
  }
  const parsed = parseChatExportArgs(args, linux)
  if (!parsed) {
    console.error(chatUsage)
    return 2
  }
  const create = deps.createChatExportOperation
    ?? (() => createWeixinChatExportOperation(platform ? { platform } : {}))
  return runCliOperation(create(parsed), parsed, { json: true })
}
