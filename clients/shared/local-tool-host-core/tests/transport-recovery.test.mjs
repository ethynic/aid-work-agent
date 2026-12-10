import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, readdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { ApiError, NetworkError, DeviceRevokedError, isRetryableTransportError } from '../dist/legacy/apiClient.js'
import { ResultOutbox, deliverOutboxEntry, replayPendingOutbox } from '../dist/legacy/resultOutbox.js'
import { runInvocation } from '../dist/legacy/invocationRunner.js'

function fixture(t) {
  const home = mkdtempSync(join(tmpdir(), 'aid-transport-recovery-'))
  t.after(() => rmSync(home, { recursive: true, force: true }))
  return { home, outbox: new ResultOutbox(join(home, 'result-outbox')) }
}

test('transient HTTP and transport errors retry, authoritative refusals never do', () => {
  for (const status of [408, 429, 500, 502, 503, 504]) assert.equal(isRetryableTransportError(new ApiError(status, 'test')), true)
  for (const status of [400, 401, 403, 404, 409, 422]) assert.equal(isRetryableTransportError(new ApiError(status, 'test')), false)
  assert.equal(isRetryableTransportError(new ApiError(503, '', '', 'LEASE_EXPIRED')), false)
  assert.equal(isRetryableTransportError(new NetworkError('test')), true)
  assert.equal(isRetryableTransportError(new DeviceRevokedError('test')), false)
})

test('a legacy final result survives shutdown/reopen and is retransmitted unchanged to its original endpoint', async t => {
  const { home, outbox } = fixture(t)
  const payload = { claim_token: 'synthetic-original-claim', success: true, effect: 'none', data: { completed: 14 } }
  const entry = outbox.saveLegacy('original', payload)
  assert.deepEqual(readdirSync(outbox.dir).filter(name => name.endsWith('.json')), [], 'old v2-only reader cannot misroute v1')
  const controller = new AbortController(); controller.abort()
  assert.equal(await deliverOutboxEntry({ result: async () => { throw new ApiError(503, 'test') } }, outbox, entry,
    { retryBaseMs: 1, shutdownSignal: controller.signal, emit() {} }), 'shutdown')
  const reopened = new ResultOutbox(join(home, 'result-outbox'))
  assert.deepEqual(reopened.load('original').payload, payload)
  let sends = 0
  const result = await replayPendingOutbox({ result: async (id, actual) => {
    sends++; assert.equal(id, 'original'); assert.deepEqual(actual, payload)
  }, operationResult() { throw Error('wrong endpoint') } }, reopened, { emit() {} })
  assert.equal(sends, 1); assert.equal(result.acked, 1); assert.equal(reopened.load('original'), null)
})

test('408/429 respect Retry-After and keep the same receipt while 409 preserves refusal evidence', async t => {
  const { outbox } = fixture(t)
  const entry = outbox.saveLegacy('receipt', { claim_token: 'fixture', success: false, effect: 'unknown' })
  let calls = 0
  const times = []
  const api = { result: async () => { times.push(Date.now()); if (++calls < 3) throw new ApiError(calls === 1 ? 408 : 429, 'test', undefined, undefined, 15) } }
  assert.equal(await deliverOutboxEntry(api, outbox, entry, { retryBaseMs: 1, emit() {} }), 'acked')
  assert.equal(calls, 3); assert.ok(times[2] - times[1] >= 10)
  const refused = outbox.saveLegacy('refused', { claim_token: 'fixture', success: false, effect: 'unknown' })
  assert.equal(await deliverOutboxEntry({ result: async () => { throw new ApiError(409, 'test') } }, outbox, refused), 'gave-up')
  assert.equal(outbox.load('refused').gave_up, true)
})

function runner(t, changes = {}) {
  const { home, outbox } = fixture(t)
  let executed = 0, started = 0, results = 0
  const inv = { invocation_id: randomUUID(), claim_token: 'synthetic-claim', provider: 'isolated', tool_name: 'read_fixture', arguments: {} }
  const deps = { api: { async started(id, claim) { started++; assert.equal(id, inv.invocation_id); assert.equal(claim, inv.claim_token) },
      async progress() { return { cancel: false } }, async result() { results++ } },
    providers: { has() { return true }, get() { return { async callTool() { executed++; return { structuredContent: { success: true, effect: 'none', data: {} } } } } } },
    manifests: { isolated: { provider_key: 'isolated', provider_id: 'fixture', tools: ['read_fixture'], write_tools: new Set(), protocol_version: 1, shared_lock_capable: false } },
    desktopResourceKey: 'transport-test-' + randomUUID(), desktopCheck: async () => true,
    runtimeDataDir: home, resultOutbox: outbox, retryBaseMs: 1, retryMaxMs: 2, onEvent() {}, ...changes }
  return { inv, deps, counts: () => ({ executed, started, results }) }
}

test('503 then 429 on started yields exactly one provider execution; lease loss yields none', async t => {
  const f = runner(t)
  let tries = 0
  f.deps.api.started = async () => { if (++tries < 3) throw new ApiError(tries === 1 ? 503 : 429, 'test') }
  await runInvocation(f.inv, f.deps)
  assert.equal(tries, 3); assert.equal(f.counts().executed, 1)
  const expired = runner(t)
  expired.deps.api.started = async () => { throw new ApiError(409, 'lease expired') }
  await runInvocation(expired.inv, expired.deps)
  assert.equal(expired.counts().executed, 0)
})

test('authoritative progress rejection aborts the provider signal before another input', async t => {
  const f = runner(t)
  f.deps.progressIntervalMs = 5
  f.deps.api.progress = async () => { throw new ApiError(404, 'lost invocation') }
  let laterInput = false
  f.deps.providers.get = () => ({ async callTool(_name, _args, options) {
    options.onProgress({ progress: 1, message: 'fixture' })
    await new Promise(resolve => setTimeout(resolve, 25))
    if (!options.signal.aborted) laterInput = true
    return { structuredContent: { success: false, code: 'CANCELLED', effect: 'none' } }
  } })
  await runInvocation(f.inv, f.deps)
  assert.equal(laterInput, false)
})

async function settledWrite(t, { v2 = false, receiptVersion, ack = true, result = {} } = {}) {
  const f = runner(t)
  const tool = v2 ? 'write_fixture_v2' : 'wecom_message_send'
  const provider = v2 ? 'isolated' : 'wecom'
  Object.assign(f.inv, { tool_name: tool, provider, receipt_version: receiptVersion })
  f.deps.manifests = {
    [provider]: {
      provider_key: provider, provider_id: 'fixture', tools: [tool], write_tools: new Set([tool]),
      protocol_version: v2 ? 2 : 1, shared_lock_capable: v2,
    },
  }
  if (v2) {
    f.inv.arguments = { protocol_version: 2, request_id: 'request-fixture' }
    f.deps.api.writeAuthorize = async () => ({
      permit_id: 'permit-fixture', permit_token: 'synthetic-permit', deadline_at: new Date(Date.now() + 10_000).toISOString(),
    })
  }
  let providerCalls = 0
  f.deps.providers.get = () => ({ async callTool() {
    providerCalls++
    return { success: true, code: 'OK', message: 'fixture succeeded', effect: 'applied', data: null,
      retryable: false, run_id: 'run-fixture', ...result }
  } })
  const receipts = [], statuses = []
  const receive = endpoint => async (id, payload) => {
    assert.equal(id, f.inv.invocation_id)
    assert.deepEqual(statuses, [], 'the summary cannot settle before delivery completes')
    receipts.push({ endpoint, payload })
    if (!ack) throw new ApiError(409, 'fixture refused the result')
  }
  f.deps.api.result = receive('result')
  f.deps.api.operationResult = receive('operation-result')
  f.deps.onLocalResult = status => statuses.push(status)
  await runInvocation(f.inv, f.deps)
  assert.equal(providerCalls, 1, 'the normal write result comes from one invocation')
  assert.equal(receipts.length, 1)
  return { ...receipts[0], statuses, retainedResult: f.deps.resultOutbox.load(f.inv.invocation_id) }
}

test('an acknowledged legacy write with no phase must show its actual success', async t => {
  const { endpoint, payload, statuses, retainedResult } = await settledWrite(t)
  assert.equal(endpoint, 'result')
  assert.deepEqual(JSON.parse(JSON.stringify(payload)), { claim_token: 'synthetic-claim', success: true, code: 'OK',
    message: 'fixture succeeded', effect: 'applied', data: { run_id: 'run-fixture' }, retryable: false })
  assert.equal(retainedResult, null)
  assert.deepEqual(statuses, ['succeeded'])
})

test('legacy write results with explicit unknown evidence remain unconfirmed after ACK', async t => {
  for (const [name, options] of [
    ['unknown effect', { result: { effect: 'unknown' } }],
    ['unknown phase', { result: { phase: 'unknown' } }],
    ['invalid phase', { result: { phase: 'unexpected' } }],
    ['non-string phase', { result: { phase: null } }],
    ['negotiated unknown effect', { receiptVersion: '1.1', result: { data: { receipt_version: '1.1', known_effect: 'unknown' } } }],
    ['negotiated contradictory effects', { receiptVersion: '1.1', result: { data: { receipt_version: '1.1', known_effect: 'none' } } }],
  ]) {
    await t.test(name, async subtest => {
      const { endpoint, payload, statuses, retainedResult } = await settledWrite(subtest, options)
      assert.equal(endpoint, 'result')
      assert.equal(payload.effect, options.result.effect ?? 'applied')
      assert.deepEqual(payload.data, { ...options.result.data, run_id: 'run-fixture' })
      assert.equal(Object.hasOwn(payload, 'phase'), false)
      assert.equal(retainedResult, null)
      assert.deepEqual(statuses, ['unconfirmed'])
    })
  }
})

test('an unnegotiated receipt cannot make an acknowledged legacy result unconfirmed', async t => {
  const result = { data: { receipt_version: '1.1', known_effect: 'unknown', business: 'preserved' } }
  const { payload, statuses } = await settledWrite(t, { result })
  assert.deepEqual(payload.data, { business: 'preserved', run_id: 'run-fixture' })
  assert.deepEqual(statuses, ['succeeded'])
})

test('an unacknowledged result remains unconfirmed and retains its original outbox evidence', async t => {
  const { endpoint, payload, statuses, retainedResult } = await settledWrite(t, { ack: false })
  assert.equal(endpoint, 'result')
  assert.equal(retainedResult.gave_up, true)
  assert.deepEqual(retainedResult.payload, JSON.parse(JSON.stringify(payload)))
  assert.deepEqual(statuses, ['unconfirmed'])
})

test('a v2 write still reports missing phase as unknown through operation-result', async t => {
  const { endpoint, payload, statuses, retainedResult } = await settledWrite(t, { v2: true })
  assert.equal(endpoint, 'operation-result')
  assert.equal(payload.permit_id, 'permit-fixture')
  assert.equal(payload.effect, 'applied')
  assert.equal(payload.phase, 'unknown')
  assert.equal(retainedResult, null)
  assert.deepEqual(statuses, ['unconfirmed'])
})
