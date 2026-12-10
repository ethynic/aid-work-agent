import assert from 'node:assert/strict'
import { createHmac, randomUUID } from 'node:crypto'
import test from 'node:test'
import { createWeixinMarketingMessageSendOperation } from '../src/operations/marketingMessageSend.js'
import { CancelledError, CodedOperationError } from '../src/operations/types.js'

const bridgeKey = 'a1'.repeat(32)
const account = 'f1'.repeat(32)
const ctx = { signal: new AbortController().signal, progress() {} }

function signed(changes: Record<string, unknown> = {}) {
  const input = {
    version: 1,
    kind: 'weixin.marketing.send.v2',
    request_id: randomUUID(),
    expires_at_ms: Date.now() + 30_000,
    target_name: '项目测试群',
    account_fingerprint: account,
    payload_kind: 'text',
    text: '测试正文🤝',
    ...changes,
  }
  const context = JSON.stringify(input)
  const signature = createHmac('sha256', Buffer.from(bridgeKey, 'hex')).update(context, 'utf8').digest('hex')
  return { input, packet: { context, signature } }
}

test('marketing send uses exact signed content and bound account, and exposes only verified outcome', async () => {
  for (const [payload_kind, text] of [['text', '测试正文🤝'], ['link', 'https://example.invalid/test?a=1']] as const) {
    const { input, packet } = signed({ payload_kind, text })
    const operation = createWeixinMarketingMessageSendOperation({
      bridgeKey: () => bridgeKey,
      runDriverFn: async ({ stdin, args, signal }) => {
        assert.equal(args, undefined)
        assert.equal(signal, ctx.signal)
        assert.deepEqual(JSON.parse(stdin!), {
          target_name: input.target_name,
          target_type: 'group',
          text,
          account_fingerprint: account,
          expires_at_ms: input.expires_at_ms,
        })
        return { title: input.target_name, verified: true }
      },
    })
    const result = await operation.execute(packet, ctx)
    assert.equal(result.effect, 'applied')
    assert.equal(result.phase, 'verified')
    assert.equal(result.evidence_ref, 'weixin-evidence:' + input.request_id + ':1')
    assert.equal(result.safe_to_retry, false)
    assert.deepEqual(result.data, {})
    assert.ok(!JSON.stringify(result).includes(text))
  }
})

test('marketing send rejects an expired or tampered permit and unsupported content before touching the desktop', async () => {
  const { packet } = signed()
  const operation = createWeixinMarketingMessageSendOperation({
    bridgeKey: () => bridgeKey,
    runDriverFn: async () => assert.fail('driver must not start'),
  })
  for (const forged of [
    { ...packet, context: packet.context.replace('测试正文', '篡改正文') },
    signed({ expires_at_ms: Date.now() - 1 }).packet,
    signed({ text: '第一行\n第二行' }).packet,
    signed({ payload_kind: 'link', text: 'file:///invalid' }).packet,
    signed({ payload_kind: 'image', text: 'image' }).packet,
  ]) {
    const result = await operation.execute(forged, ctx)
    assert.equal(result.code, 'INVALID_ARGUMENT')
    assert.equal(result.effect, 'none')
    assert.equal(result.phase, 'prepared')
    assert.equal(result.evidence_ref, undefined)
  }
})

test('identified account mismatch is a prepared refusal and uncertain submission cannot be retried', async () => {
  const { packet } = signed()
  const cases = [
    [new CodedOperationError('BLOCKED', '账号不一致'), 'none', 'prepared'],
    [new CodedOperationError('RESULT_TIMEOUT', '响应超时'), 'unknown', 'unknown'],
    [new CancelledError(), 'unknown', 'unknown'],
    [new CodedOperationError('EXECUTION_UNKNOWN', '回执不明'), 'unknown', 'unknown'],
  ] as const
  for (const [error, effect, phase] of cases) {
    const operation = createWeixinMarketingMessageSendOperation({
      bridgeKey: () => bridgeKey,
      runDriverFn: async () => { throw error },
    })
    const result = await operation.execute(packet, ctx)
    assert.equal(result.success, false)
    assert.equal(result.effect, effect)
    assert.equal(result.phase, phase)
    assert.equal(result.safe_to_retry, false)
    assert.equal(result.evidence_ref, undefined)
  }
})
