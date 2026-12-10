import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { ApiClient, type ClaimedInvocation } from '../src/apiClient.js'
import { prepareWeixinHostService, WEIXIN_HOST_SERVICES } from '../src/weixinHostServices.js'
import { LegacyExecution } from '../src/runtimeHost.js'
import { saveConfig } from '../src/config.js'
import { FakeCloud } from './helpers/fakeCloud.js'

const grant = 'a'.repeat(43)
const date = '2026-12-10'
function invocation(tool: string): ClaimedInvocation {
  return { invocation_id: 'synthetic-invocation', claim_token: 'synthetic-claim', provider: 'weixin', tool_name: tool, arguments: {} }
}

test('the call-scoped summary relay rejects unauthorized or oversized bodies, freezes bounds and closes on return', async () => {
  const captured: unknown[] = []
  const prepare = prepareWeixinHostService({
    async weixinSummarize(bearer, body) { captured.push({ bearer, body }); return { status: 403, body: { code: 'NO_CREDIT' } } },
    async weixinFriendLocate() { assert.fail('summary cannot use the friend backend operation') },
  })
  const service = await prepare(invocation('weixin_group_daily_summary'), {
    business_date: date, tenant_id: 'synthetic-tenant', grant, target_name: '样例群',
  }, new AbortController().signal)
  assert(service)
  assert.deepEqual(service.arguments, { business_date: date, target_name: '样例群' })
  const { url, token } = service.requestMeta['aidwork/weixin_service'] as { url: string; token: string }
  assert.equal(new URL(url).hostname, '127.0.0.1')
  assert(!url.includes(token))
  assert.notEqual(token, grant)
  const request = (body: string, key = token) => fetch(url, { method: 'POST', redirect: 'error',
    headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' }, body })
  try {
    assert.equal((await request('{"messages":["体量测试"]}', 'forged')).status, 401)
    assert.equal((await request('x'.repeat(161 * 1024))).status, 413)
    assert.equal((await request('{"messages":["空闲"],"business_date":"1999-01-01"}')).status, 400)
    assert.equal(captured.length, 0)
    const response = await request('{"messages":["合成摘要原文"]}')
    assert.equal(response.status, 403)
    assert.deepEqual(await response.json(), { code: 'NO_CREDIT' })
    assert.deepEqual(captured, [{ bearer: grant, body: {
      tenant_id: 'synthetic-tenant', business_date: date, messages: ['合成摘要原文'],
    } }])
  } finally {
    service.close()
  }
  await assert.rejects(request('{"messages":["本机凭证已过期"]}'))
})

test('cancelling the local friend tool aborts an in-flight backend image and invalidates the relay', async () => {
  const controller = new AbortController()
  let begin!: () => void
  let aborted!: () => void
  const backendStarted = new Promise<void>(resolve => { begin = resolve })
  const backendAborted = new Promise<void>(resolve => { aborted = resolve })
  const image = 'data:image/png;base64,iVBORw0KGgo='
  const prepare = prepareWeixinHostService({
    async weixinSummarize() { assert.fail('friend tool cannot use the summary backend operation') },
    async weixinFriendLocate(body, signal) {
      assert.deepEqual(body, { step: 'plus', image_url: image })
      begin()
      await once(signal, 'abort')
      aborted()
      throw new Error('cancelled fixture')
    },
  })
  const service = await prepare(invocation('weixin_friend_add'), { identifier: 'synthetic' }, controller.signal)
  assert(service)
  const { url, token } = service.requestMeta['aidwork/weixin_service'] as { url: string; token: string }
  const request = () => fetch(url, { method: 'POST', redirect: 'error',
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify({ step: 'plus', image_url: image }),
  })
  try {
    const inflight = request()
    const cancelled = assert.rejects(inflight)
    await backendStarted
    controller.abort()
    await backendAborted
    await cancelled
    await assert.rejects(request())
  } finally {
    service.close()
  }
})

test('existing backend routes use the correct bearer, reject redirects and strip sensitive response fields', async () => {
  const traffic: Array<{ path?: string; bearer?: string; body: unknown }> = []
  const server = createServer((request, response) => {
    void (async () => {
      const chunks: Buffer[] = []
      for await (const chunk of request) chunks.push(chunk)
      traffic.push({ path: request.url, bearer: request.headers.authorization,
        body: JSON.parse(Buffer.concat(chunks).toString('utf8')) })
      response.setHeader('Content-Type', 'application/json')
      if (request.url?.endsWith('/weixin-summary')) {
        response.writeHead(403).end(JSON.stringify({ code: 'NO_CREDIT', echo: 'must not return source' }))
      } else if (request.url?.endsWith('/visual-locate') && traffic.length === 2) {
        response.end(JSON.stringify({ content: '{"plus":null}', billing: { detail: 'private' } }))
      } else {
        response.writeHead(307, { Location: 'http://127.0.0.1:' + (server.address() as { port: number }).port + '/redirected' }).end()
      }
    })()
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const api = new ApiClient('http://127.0.0.1:' + (server.address() as { port: number }).port, 'synthetic-device-token')
  const signal = new AbortController().signal
  try {
    assert.deepEqual(await api.weixinSummarize(grant, { messages: ['合成原文'] }, signal), { status: 403, body: { code: 'NO_CREDIT' } })
    const vision = { step: 'plus', image_url: 'data:image/png;base64,iVBORw0KGgo=' }
    assert.deepEqual(await api.weixinFriendLocate(vision, signal), { status: 200, body: { content: '{"plus":null}' } })
    await assert.rejects(api.weixinFriendLocate(vision, signal))
    assert.deepEqual(traffic.map(item => [item.path, item.bearer]), [
      ['/api/local-tools/runtime/weixin-summary', 'Bearer ' + grant],
      ['/api/local-tools/runtime/weixin/visual-locate', 'Bearer synthetic-device-token'],
      ['/api/local-tools/runtime/weixin/visual-locate', 'Bearer synthetic-device-token'],
    ])
    assert.equal((await new ApiClient('http://example.invalid').weixinSummarize(grant, {}, signal)).status, 502)
  } finally {
    server.close()
    server.closeAllConnections()
    await once(server, 'close')
  }
})


test('the managed Runtime advertises and injects only per-call service metadata to a modern signed provider', {
  skip: process.platform !== 'win32', timeout: 35_000,
}, async t => {
  const home = mkdtempSync(join(tmpdir(), 'aid-weixin-host-services-'))
  const cloud = new FakeCloud()
  await cloud.start()
  const adapter = new LegacyExecution(process.execPath, home, undefined, true)
  const entry = fileURLToPath(new URL('./helpers/fakeWeixinHostServiceProvider.js', import.meta.url))
  const fields = { weixin_group_range_summary: ['target_name', 'start_at', 'end_at'],
    weixin_group_daily_summary: ['target_name', 'business_date'], weixin_friend_add: ['identifier'] }
  const tools = Object.entries(fields).map(([name, names]) => ({
    name, inputSchema: { type: 'object', required: names,
      properties: Object.fromEntries(names.map(field => [field, { type: 'string' }])) },
    annotations: { readOnlyHint: name !== 'weixin_friend_add' },
  }))
  const declaration = { version: 1, tools: tools.map(({ name }) => ({ name })) }
  const manifest = { provider_id: 'ai.aidwork.weixin', tools, tool_declaration: declaration }
  const summaries = t.mock.method(ApiClient.prototype, 'weixinSummarize', async (bearer: string, body: unknown) => {
    assert.equal(bearer, grant)
    assert.deepEqual(body, { tenant_id: 'synthetic-tenant', business_date: date, messages: ['synthetic local-only source'] })
    return { status: 200, body: { summary: 'generated fixture summary' } }
  })
  const locations = t.mock.method(ApiClient.prototype, 'weixinFriendLocate', async (body: unknown) => {
    assert.deepEqual(body, { step: 'plus', image_url: 'data:image/png;base64,iVBORw0KGgo=' })
    return { status: 200, body: { content: '{"plus":null}' } }
  })
  try {
    await adapter.initialize()
    saveConfig({ server: cloud.baseUrl, device_id: 'old', providers: { weixin: { entry } } })
    Object.assign(adapter, { pluginStore: {
      async verifyEnabledPlugins() {},
      async verifyForExecution() {},
      resetExecutionChecks() {},
      resolveEntries: () => ({ weixin: entry }),
      declaredPlugins: () => [{ plugin_id: manifest.provider_id, provider_key: 'weixin', manifest, declaration,
        envelope: { manifest_digest: `sha256:${'a'.repeat(64)}` } }],
    } })
    cloud.issueCode('WXHOST')
    await adapter.pair({ server: cloud.baseUrl, device_name: 'synthetic', pairing_code: 'WXHOST' })
    await adapter.executionMarker(randomUUID())
    await adapter.start(() => {}, () => {})
    const token = cloud.lastPairToken!
    await cloud.waitFor(() => Boolean(cloud.lastHeartbeatBody(token)), 8_000, 'host service heartbeat')
    const caps = cloud.lastHeartbeatBody(token)!.capabilities as { capabilities: string[] }
    assert(caps.capabilities.includes(WEIXIN_HOST_SERVICES))

    const run = cloud.enqueueInvocation('weixin_group_daily_summary',
      { business_date: date, target_name: '合成群聊', tenant_id: 'synthetic-tenant', grant }, { provider: 'weixin' })
    const friend = cloud.enqueueInvocation('weixin_friend_add', { identifier: 'synthetic' }, { provider: 'weixin' })
    await cloud.waitFor(() => cloud.callsFor(run).some(call => call.type === 'result')
      && cloud.callsFor(friend).some(call => call.type === 'result'), 12_000, 'signed provider results')
    const summary = cloud.callsFor(run).find(call => call.type === 'result')?.payload
    const location = cloud.callsFor(friend).find(call => call.type === 'result')?.payload
    assert.equal(summary?.code, 'OK', String(summary?.message ?? ''))
    assert.deepEqual(summary?.data, { summary: 'generated fixture summary', message_count: 1, run_id: 'fixture-run' })
    assert.equal(location?.code, 'OK', String(location?.message ?? ''))
    assert.deepEqual(location?.data, { status: 'friend_added', content: '{"plus":null}', run_id: 'fixture-run' })
    assert.equal(summaries.mock.callCount(), 1)
    assert.equal(locations.mock.callCount(), 1)
  } finally {
    await adapter.stop()
    adapter.onDisposed()
    await cloud.stop()
    rmSync(home, { recursive: true, force: true })
  }
})
