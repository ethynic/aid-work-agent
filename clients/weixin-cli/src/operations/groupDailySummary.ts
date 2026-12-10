import { fileURLToPath } from 'node:url'
import { z } from 'zod'
import { parseWeixinHostService, postWeixinHostService, type WeixinHostPost, type WeixinHostService } from '../platform/hostService.js'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { runWeixinOperation } from './context.js'
import { CancelledError, CodedOperationError, type WeixinOperation } from './types.js'

const HISTORY_DRIVER = fileURLToPath(new URL('../../../drivers/ps1/history-read.ps1', import.meta.url))
export const dailySummaryShape = {
  target_name: z.string().min(1).max(128),
  business_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
}
const requestSchema = z.object(dailySummaryShape).strict()
type DailySummaryArgs = z.infer<typeof requestSchema>
const historySchema = z.object({ messages: z.array(z.string().min(1)).max(500), partial: z.boolean() })
const summarySchema = z.object({ summary: z.string().min(1).max(4000) })

export interface SummaryDependencies {
  runDriverFn?: RunPowerShellDriverFn
  fetchFn?: WeixinHostPost
}

export async function requestWeixinSummary(
  deps: SummaryDependencies, service: WeixinHostService, messages: string[], signal: AbortSignal,
): Promise<string> {
  const fetchSummary = deps.fetchFn ?? postWeixinHostService
  try {
    const response = await fetchSummary(new URL(service.url), {
      method: 'POST', redirect: 'error',
      headers: { Authorization: 'Bearer ' + service.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages }),
      signal: AbortSignal.any([signal, AbortSignal.timeout(65_000)]),
    })
    if (response.status === 403 && (await response.json())?.code === 'NO_CREDIT') {
      throw new CodedOperationError('NO_CREDIT', '积分余额已耗尽')
    }
    if (!response.ok) throw new Error('Summary service refused the request')
    return summarySchema.parse(await response.json()).summary
  } catch (error) {
    if (signal.aborted) throw new CancelledError()
    if (error instanceof CodedOperationError && error.code === 'NO_CREDIT') throw error
    throw new CodedOperationError('SUMMARY_FAILED', '微信群聊总结生成失败')
  }
}

export function createWeixinGroupDailySummaryOperation(deps: SummaryDependencies = {}): WeixinOperation<DailySummaryArgs> {
  const runDriver = deps.runDriverFn ?? runPowerShellDriver
  return {
    name: 'weixin_group_daily_summary',
    async execute(args, ctx) {
      const service = parseWeixinHostService(ctx.weixinHostService)
      const result = await runWeixinOperation('readonly', ctx, () => {
        if (!requestSchema.safeParse(args).success || !args.target_name.trim() || /[\x00-\x1f\x7f]/.test(args.target_name)) {
          return '微信总结参数无效'
        }
        return null
      }, async () => {
        if (!service) throw new CodedOperationError('SUMMARY_FAILED', '微信总结需要本次调用的本机服务')
        ctx.progress({ stage: 'execute', message: '在本机读取已核对群聊的当天文字' })
        const raw = await runDriver({
          script: HISTORY_DRIVER,
          stdin: JSON.stringify({ mode: 'daily', group_only: true, target_name: args.target_name, business_date: args.business_date }),
          signal: ctx.signal, timeoutMs: 120_000, useVisionProxy: false,
        })
        const history = historySchema.safeParse(raw)
        if (!history.success) throw new CodedOperationError('CONTENT_UNAVAILABLE', '微信历史回执无效')
        const { messages, partial } = history.data
        if (!messages.length) {
          if (partial) throw new CodedOperationError('SUMMARY_COVERAGE_UNAVAILABLE', '无法确认当天文字的覆盖范围')
          return { message: '当天未读到文字消息', data: { summary: null, message_count: 0, partial } }
        }

        if (ctx.signal.aborted) throw new CancelledError()
        ctx.progress({ stage: 'execute', message: '正在生成今日总结' })
        const summary = await requestWeixinSummary(deps, service, messages, ctx.signal)
        return { message: '微信今日总结已生成', data: { summary, message_count: messages.length, partial } }
      })
      // Native errors can contain UI diagnostics and validation errors can contain inputs.
      const serviceMissing = !service && result.code === 'SUMMARY_FAILED'
      return result.success || serviceMissing ? result : { ...result, message: '微信今日总结未完成', data: {} }
    },
  }
}
