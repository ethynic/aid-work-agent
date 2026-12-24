import assert from 'node:assert/strict'
import { createHash, generateKeyPairSync, randomUUID, sign } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { releasePublicKey, verifyReleaseIndex, type RuntimeReleaseEntry } from '../electron/runtimeReleaseIndex.js'
import { downloadRuntimeRelease } from '../electron/runtimeReleaseFiles.js'
import { installApprovedPlugin, readRuntimeReleaseBinding, type OnlineHost } from '../electron/runtimeReleaseIntegration.js'
import { RuntimeReleases, type RuntimeReleaseView } from '../electron/runtimeReleases.js'

const now = 1_777_000_000_000
const deviceId = randomUUID()
const releaseToken = 'fixture-device-token'
const origin = 'https://paired.example'
const key = generateKeyPairSync('ed25519')
const publicKey = key.publicKey.export({ type: 'spki', format: 'der' }).subarray(-32).toString('base64')
const installer = Buffer.from('test-only-validated-runtime-executable')
const plugin = Buffer.from('test-only-validated-plugin-package')
const sha = (value: Buffer) => createHash('sha256').update(value).digest('hex')

function entry(body: Buffer, kind: 'runtime' | 'plugin' = 'runtime'): RuntimeReleaseEntry {
  const digest = sha(body)
  return {
    kind, id: kind === 'runtime' ? 'runtime' : 'ai.aidwork.wecom', version: '1.2.0',
    artifact_id: digest, filename: kind === 'runtime' ? 'Runtime-win-x64.exe' : 'wecom-1.2.0.aidplugin.zip',
    platform: 'win-x64', bytes: body.length, sha256: digest, install_mode: kind === 'runtime' ? 'manual' : 'plugin',
  }
}
const runtime = entry(installer)
const wecom = entry(plugin, 'plugin')
function signedBytes(payload: Buffer): Buffer {
  return Buffer.from(JSON.stringify({ payload: payload.toString('base64'), signature: sign(null, payload, key.privateKey).toString('base64') }))
}
function envelope(overrides = {}): Buffer {
  const payload = Buffer.from(JSON.stringify({
    schema_version: 1, product: 'aid-runtime', channel: 'acceptance', tenant_id: 'team-a', sequence: 1,
    expires_at: now + 60_000, device_ids: [deviceId], entries: [runtime, wecom], ...overrides,
  }))
  return signedBytes(payload)
}
function fixtureResponse(body: Buffer, options?: ResponseInit): Response {
  return new Response(new Uint8Array(body), options)
}
async function ownedTemp(t: { after: (cleanup: () => Promise<void>) => void }): Promise<string> {
  const root = await mkdtemp(path.join(os.tmpdir(), 'aid-runtime-release-test-'))
  t.after(async () => { await rm(root, { recursive: true, force: true }) })
  return root
}

test('valid signature is required for exact bytes, the current profile, expiry and the paired device', () => {
  const publicObject = releasePublicKey(publicKey)
  const input = { channel: 'acceptance' as const, deviceId, now }
  assert.equal(verifyReleaseIndex(envelope(), publicObject, input).entries[0]!.artifact_id, sha(installer))
  assert.throws(() => verifyReleaseIndex(envelope(), publicObject, { ...input, channel: 'production' }))
  assert.throws(() => verifyReleaseIndex(envelope({ expires_at: now }), publicObject, input))
  assert.throws(() => verifyReleaseIndex(envelope({ device_ids: [randomUUID()] }), publicObject, input))
  assert.throws(() => verifyReleaseIndex(envelope({ entries: [{ ...runtime, filename: '../install.exe' }] }), publicObject, input))
  assert.throws(() => verifyReleaseIndex(envelope({ entries: [{ ...runtime, version: '1.01.0' }] }), publicObject, input))
  const tampered = JSON.parse(envelope().toString('utf8'))
  tampered.payload = Buffer.from('{}').toString('base64')
  assert.throws(() => verifyReleaseIndex(Buffer.from(JSON.stringify(tampered)), publicObject, input), /验签/)
})

test('the Electron consumer reads the shared release fixture and rejects ambiguous signed JSON', async () => {
  const fixture = new URL('../../../../contracts/runtime-host/v1/fixtures/release-index.json', import.meta.url)
  const scenarios = JSON.parse(await readFile(fixture, 'utf8'))
  const sample = scenarios.find((item: { name: string }) => item.name === 'runtime_release_index_scoped_acceptance').value
  const raw = JSON.stringify(sample)
  const publicObject = releasePublicKey(publicKey)
  const input = { channel: 'acceptance' as const, deviceId: sample.device_ids[0], now }
  assert.ok(verifyReleaseIndex(signedBytes(Buffer.from(raw)), publicObject, input).entries.some(item => item.kind === 'plugin'))
  assert.throws(() => verifyReleaseIndex(signedBytes(Buffer.from(raw.replace('"sequence":1', '"sequence":2,"sequence":1'))), publicObject, input), /格式/)
  assert.throws(() => verifyReleaseIndex(signedBytes(Buffer.from(raw.replace('"sequence":1', '"sequence":1.0'))), publicObject, input), /格式/)
  assert.throws(() => verifyReleaseIndex(signedBytes(Buffer.from('\ufeff' + raw)), publicObject, input), /格式/)
})

test('the paired HTTPS base path serves index and artifacts and the installer is rechecked before explicit open', async t => {
  const directory = await ownedTemp(t)
  let calls = 0
  let opened = 0
  let safeToStop = false
  let visible: RuntimeReleaseView | undefined
  const transport: typeof fetch = async (url, init) => {
    calls++
    assert.match(String(url), /^https:\/\/paired\.example\/authorized-config\/api\/local-tools\/runtime\/releases\/acceptance\//)
    assert.equal(init?.redirect, 'error')
    assert.equal(new Headers(init?.headers).get('authorization'), 'Bearer ' + releaseToken)
    return fixtureResponse(String(url).endsWith('/index') ? envelope() : installer)
  }
  const options = {
    channel: 'acceptance' as const, currentVersion: '1.0.0', directory, publicKey, now: () => now, transport,
    binding: async () => ({ server: 'https://PAIRED.example:443/authorized-config///', deviceId, token: releaseToken }),
    inventory: async () => ({ hostVersion: '1.0.0', plugins: [] }),
    installPlugin: async () => 'installed' as const,
    openInstaller: async (approved: RuntimeReleaseEntry, file: string, markPending: () => void) => {
      assert.equal(approved.sha256, sha(await readFile(file)))
      if (!safeToStop) throw new Error('Host was busy')
      markPending()
      opened++
    },
    onChange: (state: RuntimeReleaseView) => { visible = state },
  }
  const manager = new RuntimeReleases(options)
  await manager.downloadRuntime()
  assert.equal(opened, 0)
  assert.equal(manager.snapshot().runtime?.status, 'downloaded')
  assert.equal(manager.snapshot().catalog[0]?.action, 'install')
  await manager.openRuntimeInstaller('1.3.0')
  assert.equal(opened, 0)
  await manager.openRuntimeInstaller('1.2.0')
  assert.equal(opened, 0)
  assert.equal(manager.snapshot().install, undefined)
  safeToStop = true
  await manager.openRuntimeInstaller('1.2.0')
  assert.equal(opened, 1)
  assert.equal(visible?.install?.status, 'awaiting')
  assert.equal(JSON.stringify(visible).includes(releaseToken), false)
  const older = new RuntimeReleases(options)
  await older.check()
  assert.equal(older.snapshot().install?.status, 'awaiting')
  const beforeStartup = calls
  const installed = new RuntimeReleases({ ...options, currentVersion: '1.2.0' })
  t.after(() => installed.dispose())
  installed.start()
  await delay(0)
  assert.equal(installed.snapshot().install?.status, 'completed')
  assert.equal(installed.snapshot().runtime, undefined)
  assert.equal(calls, beforeStartup)
  const beforeHttp = calls
  const http = new RuntimeReleases({ ...options, binding: async () => ({ server: 'http://paired.example', deviceId, token: releaseToken }) })
  await http.check()
  assert.equal(calls, beforeHttp)
  assert.match(http.snapshot().message!, /HTTPS/)
})

test('persisted root watermark stays compatible and each paired service path has an independent watermark', async t => {
  const directory = await ownedTemp(t)
  let current = envelope({ sequence: 3 })
  let server = origin
  const options = {
    channel: 'acceptance' as const, currentVersion: '1.0.0', directory, publicKey, now: () => now,
    transport: async () => fixtureResponse(current),
    binding: async () => ({ server, deviceId, token: releaseToken }),
    inventory: async () => ({ plugins: [] }), installPlugin: async () => 'installed' as const, openInstaller: async () => {},
  }
  await new RuntimeReleases(options).check()
  const oldRootScope = sha(Buffer.from(JSON.stringify([origin, deviceId, 'acceptance'])))
  assert.equal(JSON.parse(await readFile(path.join(directory, 'connections', oldRootScope, 'index.json'), 'utf8')).sequence, 3)
  const second = new RuntimeReleases(options)
  current = envelope({ sequence: 2 })
  server = origin + '/'
  await second.check()
  assert.match(second.snapshot().message!, /回退/)
  current = envelope({ sequence: 3, entries: [wecom] })
  await second.check()
  assert.match(second.snapshot().message!, /冲突/)
  current = envelope({ sequence: 4, entries: [wecom] })
  await second.check()
  assert.equal(second.snapshot().available, true)
  assert.equal(second.snapshot().runtime, undefined)
  current = envelope({ sequence: 1, tenant_id: 'another-enterprise' })
  server = origin + '/enterprise-b/'
  await second.check()
  assert.equal(second.snapshot().available, true)
  server = origin
  await second.check()
  assert.match(second.snapshot().message!, /范围/)
})

test('resumed downloads require an exact Range response, validate entire bytes and reject changed content', async t => {
  const directory = await ownedTemp(t)
  const target = path.join(directory, runtime.artifact_id)
  await mkdir(target)
  const part = path.join(target, 'artifact.part')
  await writeFile(part, installer.subarray(0, 7))
  let content = installer
  let responseRange = 'bytes 7-' + (installer.length - 1) + '/' + installer.length
  const baseUrl = origin + '/tenant-proxy'
  const transport: typeof fetch = async (url, init) => {
    assert.equal(String(url), baseUrl + '/api/local-tools/runtime/releases/acceptance/artifacts/' + runtime.artifact_id)
    assert.equal(new Headers(init?.headers).get('range'), 'bytes=7-')
    assert.equal(new Headers(init?.headers).get('authorization'), 'Bearer ' + releaseToken)
    return fixtureResponse(content.subarray(7), { status: 206, headers: { 'content-range': responseRange } })
  }
  const options = { directory, entry: runtime, baseUrl, channel: 'acceptance' as const, token: releaseToken, transport,
    signal: new AbortController().signal, progress: () => {} }
  responseRange = 'bytes 5-' + (installer.length - 1) + '/' + installer.length
  await assert.rejects(downloadRuntimeRelease(options), /续传/)
  responseRange = 'bytes 7-' + (installer.length - 1) + '/' + installer.length
  content = Buffer.from(installer); content[content.length - 1] = 0
  await assert.rejects(downloadRuntimeRelease(options), /摘要/)
  await assert.rejects(readFile(part), { code: 'ENOENT' })
  await writeFile(part, installer.subarray(0, 7))
  content = installer
  const file = await downloadRuntimeRelease(options)
  assert.equal(sha(await readFile(file)), runtime.sha256)
})

test('a release redirect cannot send the device bearer from the paired service path to another application on the same host', async t => {
  const directory = await ownedTemp(t)
  const releasePath = '/tenant-proxy/api/local-tools/runtime/releases/acceptance/'
  const indexPath = releasePath + 'index'
  const artifactPath = releasePath + 'artifacts/' + runtime.artifact_id
  const observed: string[] = []
  let redirectIndex = true
  const server = createServer((request, response) => {
    observed.push(request.url ?? '')
    if (request.url === indexPath && !redirectIndex) {
      response.end(envelope())
    } else if (request.url === indexPath || request.url === artifactPath) {
      response.writeHead(302, { Location: '/another-app' })
      response.end()
    } else {
      response.end()
    }
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise<void>(resolve => server.close(() => resolve())))
  const address = server.address()
  assert.ok(address && typeof address !== 'string')
  const transport: typeof fetch = async (requestedUrl, init) => {
    const url = new URL(String(requestedUrl))
    assert.equal(url.origin, origin)
    assert.equal(new Headers(init?.headers).get('authorization'), 'Bearer ' + releaseToken)
    // Exercise real Fetch redirect behavior through a local test transport, without weakening production TLS.
    const response = await fetch('http://127.0.0.1:' + address.port + url.pathname, init)
    Object.defineProperty(response, 'url', { value: url.href })
    return response
  }
  const service = new RuntimeReleases({
    channel: 'acceptance', currentVersion: '1.0.0', directory, publicKey, now: () => now, transport,
    binding: async () => ({ server: origin + '/tenant-proxy', deviceId, token: releaseToken }),
    inventory: async () => ({ plugins: [] }), installPlugin: async () => 'installed', openInstaller: async () => {},
  })
  await service.check()
  assert.deepEqual(observed.splice(0), [indexPath])
  assert.equal(service.snapshot().available, false)
  redirectIndex = false
  await service.downloadRuntime()
  assert.deepEqual(observed, [indexPath, artifactPath])
  assert.equal(service.snapshot().runtime?.status, 'available')
})

test('auto-upgrade limits plugin work to installed older releases and never launches Runtime installer', async t => {
  const directory = await ownedTemp(t)
  let version = '1.0.0'
  const requested: string[] = []
  const callbacks: string[] = []
  const remote = { ...wecom, id: 'ai.aidwork.fixture', artifact_id: 'b'.repeat(64), sha256: 'b'.repeat(64) }
  const service = new RuntimeReleases({
    channel: 'acceptance', currentVersion: '1.0.0', directory, publicKey, now: () => now,
    transport: async url => {
      requested.push(String(url))
      if (String(url).endsWith('/index')) return fixtureResponse(envelope({ entries: [runtime, wecom, remote] }))
      if (String(url).endsWith(runtime.artifact_id)) return new Response(null, { status: 503 })
      return fixtureResponse(plugin)
    },
    binding: async () => ({ server: origin, deviceId, token: releaseToken }),
    inventory: async () => ({ plugins: [{ plugin_id: wecom.id, version }] }),
    installPlugin: async (approved, _file, _operation, requireInstalled) => {
      assert.equal(requireInstalled, true)
      callbacks.push(approved.id)
      version = approved.version
      return 'installed'
    },
    openInstaller: async () => { assert.fail('background does not launch the Windows installer') },
  })
  t.after(() => service.dispose())
  assert.deepEqual(service.snapshot().preferences, { plugins: false, runtime: false })
  service.setPreferences({ runtime: true, plugins: true })
  for (let attempt = 0; attempt < 100 && service.snapshot().busy; attempt++) await delay(10)
  assert.deepEqual(callbacks, [wecom.id])
  assert.equal(requested.filter(url => url.includes('/artifacts/')).length, 2)
  assert.match(service.snapshot().message ?? '', /发行服务器暂时不可用/, 'A failing Runtime download must not block an approved plugin upgrade')
  assert.equal(service.snapshot().catalog.find(item => item.id === remote.id)?.action, 'install')
})

test('online install uses the Host operation and refuses downgrade or admission during real work', async t => {
  const directory = await ownedTemp(t)
  const instanceId = randomUUID()
  const operationId = randomUUID()
  let active = ['task']
  let version = '1.0.0'
  let selections = 0
  const methods: string[] = []
  const host: OnlineHost = { instanceId, async request(input) {
    methods.push(input.method)
    if (input.method === 'describe') return { code: 0, result: { host_version: '1.0.0' } }
    if (input.method === 'plugins.list') return { code: 0, result: { instance_id: instanceId, plugins: [{ plugin_id: wecom.id, version }] } }
    if (input.method === 'getState') return { code: 0, result: { instance_id: instanceId, state: 'running' } }
    if (input.method === 'execution.summary') return { code: 0, result: { instance_id: instanceId, active } }
    if (input.method === 'plugins.import') return { code: 0, result: { operation_id: operationId } }
    version = wecom.version
    return { code: 0, result: { operation_id: operationId, operation: 'import', status: 'succeeded' } }
  } }
  const options = { host, selections: { async choose(_file: string, owner: number, instance: string, _key: string, expected?: unknown) {
    selections++; assert.equal(owner, 10); assert.equal(instance, instanceId)
    assert.deepEqual(expected, { size: wecom.bytes, sha256: wecom.sha256,
      onlineRelease: { plugin_id: wecom.id, version: wecom.version, require_installed: true } })
    return { selection_ref: randomUUID(), label: 'verified' }
  } }, current: () => true, owner: 10, entry: wecom, file: 'approved', requireInstalled: true, operationFile: path.join(directory, 'plugin.json') }
  assert.equal(await installApprovedPlugin(options), 'waiting')
  assert.equal(selections, 0)
  active = []
  assert.equal(await installApprovedPlugin(options), 'installed')
  version = '10.0.0'
  assert.equal(await installApprovedPlugin(options), 'installed')
  assert.equal(methods.filter(method => method === 'plugins.import').length, 1)
})

test('release feature reads only the active Runtime connection and never decrypts credentials for HTTP', async t => {
  const directory = await ownedTemp(t)
  const configuration = path.join(directory, 'config.json')
  let unprotected = 0
  const decrypt = async () => { unprotected++; return releaseToken }
  await writeFile(configuration, JSON.stringify({ server: 'http://legacy.example', device_id: deviceId }))
  await writeFile(path.join(directory, 'credentials.bin'), 'test-encrypted-token')
  await assert.rejects(readRuntimeReleaseBinding(directory, decrypt), /HTTPS/)
  assert.equal(unprotected, 0)
  await writeFile(configuration, JSON.stringify({ server: origin, device_id: deviceId }))
  assert.deepEqual(await readRuntimeReleaseBinding(directory, decrypt), { server: origin, deviceId, token: releaseToken })
})
