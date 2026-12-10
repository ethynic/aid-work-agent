import { createWeixinDecodePrepOperation } from '../../operations/decodePrep.js'
import { flagString, type ParsedArgs } from '../args.js'
import { runCliOperation } from '../render.js'

export async function labCommand(args: ParsedArgs): Promise<number> {
  if (args.positional.length !== 1
    || args.flags.size !== 1
    || args.duplicateFlags.size
    || flagString(args, 'domain') !== 'decode-prep') {
    console.error('用法：lab --domain decode-prep')
    return 2
  }
  return runCliOperation(createWeixinDecodePrepOperation(), {}, { json: true })
}
