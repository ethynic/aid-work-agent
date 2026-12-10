import { fileURLToPath } from 'node:url'
import { z } from 'zod'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { runWeixinOperation } from './context.js'
import { CodedOperationError, type WeixinOperation } from './types.js'

const DRIVER = fileURLToPath(new URL('../../../drivers/ps1/marketing-verify-group.ps1', import.meta.url))
export const marketingVerifyGroupShape = { target_name: z.string().min(1).max(128) }
const schema = z.object(marketingVerifyGroupShape).strict()
type MarketingVerifyGroupArgs = z.infer<typeof schema>

export function createWeixinMarketingVerifyGroupOperation(
  deps: { runDriverFn?: RunPowerShellDriverFn } = {},
): WeixinOperation<MarketingVerifyGroupArgs> {
  return {
    name: 'weixin_marketing_verify_group',
    execute(args, ctx) {
      return runWeixinOperation('readonly', ctx, () =>
        !schema.safeParse(args).success || !args.target_name.trim() || /[\x00-\x1f\x7f]/.test(args.target_name)
          ? '微信群聊核验参数无效' : null,
      async () => {
        ctx.progress({ stage: 'execute', message: '正在核对目标微信群' })
        const result = await (deps.runDriverFn ?? runPowerShellDriver)({
          script: DRIVER,
          stdin: JSON.stringify(args),
          signal: ctx.signal,
          timeoutMs: 25_000,
          useVisionProxy: false,
        })
        if (result.target_name !== args.target_name || result.target_type !== 'group' ||
          typeof result.account_fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(result.account_fingerprint)) {
          throw new CodedOperationError('TARGET_AMBIGUOUS', '原生核验回执与目标微信群不一致')
        }
        return {
          message: '目标微信群已核验',
          data: { target_name: args.target_name, target_type: 'group', account_fingerprint: result.account_fingerprint },
        }
      })
    },
  }
}
