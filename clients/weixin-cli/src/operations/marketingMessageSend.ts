import { createHmac, timingSafeEqual } from 'node:crypto'
import { z } from 'zod'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { runWeixinOperation } from './context.js'
import { MAX_TEXT_LENGTH, runWeixinNativeTextSend } from './messageSend.js'
import type { OpContext, OperationResult } from './types.js'

const hex = /^[a-f0-9]{64}$/
export const marketingMessageSendShape = {
  context: z.string().min(1).max(8192),
  signature: z.string().regex(hex),
}
const schema = z.object(marketingMessageSendShape).strict()
type MarketingMessageSendArgs = z.infer<typeof schema>
const noControl = /^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$/
const contextSchema = z.object({
  version: z.literal(1),
  kind: z.literal('weixin.marketing.send.v2'),
  request_id: z.uuid(),
  expires_at_ms: z.number().int().positive(),
  target_name: z.string().min(1).max(128).regex(noControl),
  account_fingerprint: z.string().regex(hex),
  payload_kind: z.enum(['text', 'link']),
  text: z.string().min(1).max(MAX_TEXT_LENGTH).regex(noControl),
}).strict()
type MarketingContext = z.infer<typeof contextSchema>

type MarketingReceipt = OperationResult & {
  phase: 'prepared' | 'verified' | 'unknown'
  safe_to_retry: boolean
  evidence_ref?: string
}

function verifyContext(args: MarketingMessageSendArgs, key: string | undefined): MarketingContext | null {
  if (!schema.safeParse(args).success || !key || !hex.test(key)) return null
  const actual = createHmac('sha256', Buffer.from(key, 'hex')).update(args.context, 'utf8').digest()
  if (!timingSafeEqual(actual, Buffer.from(args.signature, 'hex'))) return null
  try {
    const value = contextSchema.parse(JSON.parse(args.context))
    if (value.expires_at_ms <= Date.now() || !value.target_name.trim() || !value.text.trim()) return null
    if (value.payload_kind === 'link' && !/^https?:\/\//.test(value.text)) return null
    return value
  } catch {
    return null
  }
}

export function createWeixinMarketingMessageSendOperation(
  deps: { runDriverFn?: RunPowerShellDriverFn; bridgeKey?: () => string | undefined } = {},
) {
  const runDriverFn = deps.runDriverFn ?? runPowerShellDriver
  const bridgeKey = deps.bridgeKey ?? (() => process.env.AID_WEIXIN_MARKETING_BRIDGE_KEY)
  return {
    name: 'weixin_message_send_v2',
    async execute(args: MarketingMessageSendArgs, ctx: OpContext): Promise<MarketingReceipt> {
      const context = verifyContext(args, bridgeKey())
      const result = await runWeixinOperation('write', ctx, () =>
        context === null ? '微信定时推送执行凭证不成立或已过期' : null,
      async (opCtx, tracker) => {
        const { target_name, text, account_fingerprint, expires_at_ms } = context!
        await runWeixinNativeTextSend({ target_name, target_type: 'group', text,
          account_fingerprint, expires_at_ms }, opCtx, runDriverFn)
        tracker.completed = 1
        return { message: '微信界面已确认定时推送消息' }
      })
      const safeToRetry = !result.success && result.effect === 'none' && result.retryable
      return {
        ...result,
        retryable: safeToRetry,
        phase: result.success ? 'verified' : result.effect === 'none' ? 'prepared' : 'unknown',
        safe_to_retry: safeToRetry,
        ...(result.success && context ? { evidence_ref: 'weixin-evidence:' + context.request_id + ':1' } : {}),
      }
    },
  }
}
