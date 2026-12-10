import assert from 'node:assert/strict'
import { createHash, createHmac, randomBytes, randomUUID } from 'node:crypto'
import { test } from 'node:test'
import type { ClaimedInvocation } from '../src/apiClient.js'
import { deriveProviderManifest } from '../src/providers.js'
import { weixinMarketingProviderCall } from '../src/weixinMarketingBridge.js'

const operation = 'weixin_message_send_v2'
const bridgeSchema = { type: 'object', properties: { context: { type: 'string' }, signature: { type: 'string' } },
  required: ['context', 'signature'], additionalProperties: false }

test('only the declared serial WeChat bridge schema enables V2 with the desktop lock', () => {
  const derive = (schema: object, provider = 'weixin', flag?: 'readonly' | 'parallel') => deriveProviderManifest({
    provider_id: 'ai.aidwork.' + provider,
    tools: [{ name: operation, inputSchema: schema, annotations: { readOnlyHint: flag === 'readonly' } }],
    tool_declaration: { version: 1, tools: [{ name: operation, ...(flag === 'parallel' ? { parallel: true } : {}) }] },
  } as unknown as Parameters<typeof deriveProviderManifest>[0])

  assert.equal(derive(bridgeSchema).protocol_version, 2)
  assert.equal(derive(bridgeSchema).shared_lock_capable, true)
  for (const other of [derive({}), derive(bridgeSchema, 'wecom'), derive(bridgeSchema, 'weixin', 'readonly'),
                       derive(bridgeSchema, 'weixin', 'parallel')]) {
    assert.equal(other.protocol_version, 1)
    assert.equal(other.shared_lock_capable, false)
  }
})

const permit = { permitId: 'fake-permit', permitToken: 'fake-token', isValid: () => true, msRemaining: () => 8_000 }
const signal = new AbortController().signal
const key = randomBytes(32).toString('hex')
const fingerprint = 'a'.repeat(64)
function invocation(text: string, kind = 'text'): ClaimedInvocation {
  return { invocation_id: randomUUID(), tool_name: operation, provider: 'weixin', claim_token: 'fake-claim',
    arguments: { protocol_version: 2, request_id: randomUUID(), payload_hash: createHash('sha256').update(text).digest('hex'),
      marketing_target: { target_name: '合成验证群', account_fingerprint: fingerprint, kind } } }
}

for (const [kind, text] of [['text', '冻结正文 🌕'], ['link', 'https://example.test/promo?unit=1']] as const) {
  test('only the signed local context carries frozen ' + kind + ' bytes to the provider', async () => {
    const inv = invocation(text, kind)
    const bridge = weixinMarketingProviderCall({ async invocationPayload(id, receivedSignal) {
      assert.equal(id, inv.invocation_id)
      assert.equal(receivedSignal, signal)
      return Buffer.from(text)
    } }, key)
    const before = Date.now()
    const prepared = await bridge(inv, permit, signal)
    assert.deepEqual(Object.keys(prepared), ['context', 'signature'])
    assert.equal(prepared.signature, createHmac('sha256', Buffer.from(key, 'hex')).update(String(prepared.context)).digest('hex'))
    const context = JSON.parse(String(prepared.context))
    assert(context.expires_at_ms >= before && context.expires_at_ms <= Date.now() + permit.msRemaining())
    assert.deepEqual({ ...context, expires_at_ms: 0 }, {
      version: 1, kind: 'weixin.marketing.send.v2', request_id: inv.arguments.request_id, expires_at_ms: 0,
      target_name: '合成验证群', account_fingerprint: fingerprint, payload_kind: kind, text,
    })
    assert(!JSON.stringify(inv.arguments).includes(text))
  })
}

test('a missing bridge, mismatched hash, expired permit or unsupported payload never reaches the provider', async () => {
  const inv = invocation('原文')
  const api = { async invocationPayload() { return Buffer.from('变动') } }
  await assert.rejects(weixinMarketingProviderCall(api)(inv, permit, signal), /桥/)
  await assert.rejects(weixinMarketingProviderCall(api, key)(inv, permit, signal), /摘要/)
  await assert.rejects(weixinMarketingProviderCall(api, key)(inv, { ...permit, isValid: () => false }, signal), /许可/)
  for (const text of ['🌕'.repeat(251), '内容\t变动', '字符\u2029变动']) {
    const bridge = weixinMarketingProviderCall({ async invocationPayload() { return Buffer.from(text) } }, key)
    await assert.rejects(bridge(invocation(text), permit, signal), /格式/)
  }
})

test('legacy operations retain original V2 fields and do not download local bridge content', async () => {
  const args = { protocol_version: 2, request_id: 'legacy-request' }
  const bridge = weixinMarketingProviderCall({ async invocationPayload() { assert.fail('unexpected payload download') } }, key)
  const inv = { ...invocation('legacy'), arguments: args }
  assert.deepEqual(await bridge(inv, permit, signal), { ...args, permit_id: permit.permitId, permit_token: permit.permitToken })
})
