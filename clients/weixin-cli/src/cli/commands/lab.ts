import { createWeixinChatExportOperation, type ChatExportArgs } from '../../operations/chatExport.js'
import { createWeixinDecodePrepOperation } from '../../operations/decodePrep.js'
import type { WeixinOperation } from '../../operations/types.js'
import { flagString, type ParsedArgs } from '../args.js'
import { runCliOperation } from '../render.js'

const DECODE_PREP_USAGE = '用法：lab --domain decode-prep'
const CHAT_EXPORT_USAGE = '用法：lab --domain chat-export --name <会话名> [--limit N]'

export interface LabCommandDeps {
  createChatExportOperation?: (args: ChatExportArgs) => WeixinOperation<ChatExportArgs>
}

function parseChatExportArgs(args: ParsedArgs): ChatExportArgs | null {
  for (const key of args.flags.keys()) {
    if (key !== 'domain' && key !== 'name' && key !== 'limit') return null
  }
  const name = flagString(args, 'name')
  if (name === undefined || name.length === 0) return null
  let limit = 100
  if (args.flags.has('limit')) {
    const raw = flagString(args, 'limit')
    if (raw === undefined || !/^[1-9]\d*$/.test(raw)) return null
    limit = Number(raw)
  }
  return { name, limit }
}

export async function labCommand(args: ParsedArgs, deps: LabCommandDeps = {}): Promise<number> {
  const domain = flagString(args, 'domain')
  const usage = domain === 'chat-export' ? CHAT_EXPORT_USAGE : DECODE_PREP_USAGE
  if (args.positional.length !== 1 || args.duplicateFlags.size > 0) {
    console.error(usage)
    return 2
  }
  if (domain === 'decode-prep') {
    if (args.flags.size !== 1) {
      console.error(DECODE_PREP_USAGE)
      return 2
    }
    return runCliOperation(createWeixinDecodePrepOperation(), {}, { json: true })
  }
  const parsed = parseChatExportArgs(args)
  if (!parsed) {
    console.error(CHAT_EXPORT_USAGE)
    return 2
  }
  const create = deps.createChatExportOperation ?? (() => createWeixinChatExportOperation())
  return runCliOperation(create(parsed), parsed, { json: true })
}
