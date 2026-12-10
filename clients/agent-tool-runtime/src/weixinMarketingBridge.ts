/** Transient local bridge for signed WeChat scheduled sends. */
import { createHash, createHmac } from 'node:crypto'
import type { ApiClient, ClaimedInvocation } from './apiClient.js'
import type { WritePermit } from './writeAuthorize.js'

export function weixinMarketingProviderCall(api: Pick<ApiClient, 'invocationPayload'>, key?: string) {
  return async (inv: ClaimedInvocation, permit: WritePermit, signal: AbortSignal): Promise<Record<string, unknown>> => {
    const args = inv.arguments
    if (inv.provider !== 'weixin' || inv.tool_name !== 'weixin_message_send_v2' || !('marketing_target' in args)) {
      return { ...args, permit_id: permit.permitId, permit_token: permit.permitToken }
    }
    if (!key || args.protocol_version !== 2 || !permit.isValid() || signal.aborted) {
      throw new Error('微信定时推送桥或写入许可不可用')
    }
    const target = args.marketing_target as Record<string, unknown> | undefined
    if (!target || typeof target.target_name !== 'string' || !target.target_name.trim()
        || typeof target.account_fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(target.account_fingerprint)
        || (target.kind !== 'text' && target.kind !== 'link')
        || typeof args.request_id !== 'string' || !args.request_id) {
      throw new Error('微信定时推送缺少有效的冻结目标')
    }
    const bytes = await api.invocationPayload(inv.invocation_id, signal)
    if (createHash('sha256').update(bytes).digest('hex') !== args.payload_hash) {
      throw new Error('微信定时推送载荷摘要不符')
    }
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)
    if (!text.trim() || text.length > 500 || /[\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(text)
        || (target.kind === 'link' && !/^https?:\/\//.test(text))) {
      throw new Error('微信定时推送载荷格式不可用')
    }
    const remaining = Math.floor(permit.msRemaining())
    if (remaining <= 0 || !permit.isValid() || signal.aborted) throw new Error('微信定时推送写入许可已失效')
    const context = JSON.stringify({
      version: 1,
      kind: 'weixin.marketing.send.v2',
      request_id: args.request_id,
      expires_at_ms: Date.now() + remaining,
      target_name: target.target_name,
      account_fingerprint: target.account_fingerprint,
      payload_kind: target.kind,
      text,
    })
    return { context, signature: createHmac('sha256', Buffer.from(key, 'hex')).update(context).digest('hex') }
  }
}
