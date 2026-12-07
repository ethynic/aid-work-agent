
import assert from 'node:assert/strict'
import test from 'node:test'
import { ProviderManager } from '../dist/legacy/providerManager.js'

test('a WeCom mention can never be stripped by an older or changed provider', async () => {
  const manager = new ProviderManager('/never-spawn')
  const shape = { session: { type: 'string' }, text: { type: 'string' } }
  const schema = { type: 'object', properties: shape }
  const calls = []
  manager.client = {
    listTools: async () => ({ tools: [{ name: 'wecom_message_send', inputSchema: schema }] }),
    callTool: async request => {
      calls.push(request.arguments)
      return { structuredContent: { run_id: 'synthetic', success: true, effect: 'applied', code: 'OK', message: 'sent', retryable: false, data: {} } }
    },
    close: async () => {},
  }
  const text = { session: 'ws1.session', text: 'ordinary@example.invalid' }
  const mention = { ...text, mentions: [{ user_id: '9007199254740999' }] }
  try {
    assert.equal((await manager.callTool('wecom_message_send', text)).success, true)
    const blocked = await manager.callTool('wecom_message_send', mention)
    assert.equal(blocked.code, 'WECOM_MENTION_CAPABILITY_REQUIRED')
    assert.equal(blocked.effect, 'none')
    assert.deepEqual(calls, [text])
    shape.mentions = { type: 'array', items: { properties: { user_id: { type: 'string' } } } }
    assert.equal((await manager.callTool('wecom_message_send', mention)).success, true)
    assert.deepEqual(calls, [text, mention])
    delete shape.mentions
    assert.equal((await manager.callTool('wecom_message_send', mention)).effect, 'none')
    assert.deepEqual(calls, [text, mention], 'changing capabilities never triggers a plain-text write')
  } finally {
    await manager.shutdown()
  }
})
