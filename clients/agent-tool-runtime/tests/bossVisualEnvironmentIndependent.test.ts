import assert from 'node:assert/strict'
import test from 'node:test'
import type { RuntimeManifest } from '@aid/local-tool-host-core'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { randomUUID } from 'node:crypto'
import { LegacyExecution } from '../src/runtimeHost.js'
import { configureRuntimeHome } from '../src/config.js'
import { saveDeviceToken } from '../src/credentials.js'
import type { ProviderSet } from '../src/providerManager.js'
import { FakeCloud } from './helpers/fakeCloud.js'
import { fakeProviderEntry } from './helpers/runtimeStack.js'
import { effectiveManifestFor, isToolAllowedFor, isWriteToolFor } from '../src/providers.js'

test('independent: the effective BOSS catalog admits open_detail as a page-state read operation', () => {
  const manifest = effectiveManifestFor('boss-recruiting')!
  assert.equal(isToolAllowedFor(manifest, 'boss_open_detail'), true)
  assert.equal(isWriteToolFor(manifest, 'boss_open_detail'), false)
  assert.equal(isToolAllowedFor(manifest, 'boss_unknown_detail'), false)
})

for (const polluted of [false, true]) test(`independent: paired Host supplies identity to BOSS and WeCom without manual configuration (ambient pollution=${polluted})`, { skip: process.platform !== 'win32', timeout: 30_000 }, async () => {
  const home = mkdtempSync(join(tmpdir(), 'boss-visual-env-'))
  const cloud = new FakeCloud(); await cloud.start()
  const device = cloud.createDeviceDirectly()
  const entry = join(home, 'provider.mjs')
  const envKeys = ['AID_BOSS_SERVER_URL', 'AID_BOSS_SERVER_TOKEN', 'AID_WECOM_SERVER_URL', 'AID_WECOM_SERVER_TOKEN', 'AIDWORK_RUNTIME_SERVER', 'AIDWORK_RUNTIME_DEVICE_TOKEN', 'ZHIPU_API_KEY'] as const
  const before = Object.fromEntries(envKeys.map(key => [key, process.env[key]]))
  let adapter: LegacyExecution | undefined
  try {
    for (const key of envKeys) delete process.env[key]
    if (polluted) {
    process.env.AID_BOSS_SERVER_URL = 'http://127.0.0.1:7999'
    process.env.AID_BOSS_SERVER_TOKEN = 'fictional-boss-binding'
    process.env.AID_WECOM_SERVER_URL = 'https://ambient-wecom.invalid'
    process.env.AID_WECOM_SERVER_TOKEN = 'fictional-wecom-binding'
    process.env.AIDWORK_RUNTIME_SERVER = 'https://ambient-wrong.invalid'
    process.env.AIDWORK_RUNTIME_DEVICE_TOKEN = 'fictional-ambient-device'
    process.env.ZHIPU_API_KEY = 'fictional-vendor-must-not-inherit'
    }
    writeFileSync(entry, `import { writeFileSync } from 'node:fs';
writeFileSync(${JSON.stringify(join(home, 'observed.json'))}, JSON.stringify({
  bossUrl: process.env.AIDWORK_RUNTIME_SERVER === ${JSON.stringify(cloud.baseUrl)},
  bossBinding: process.env.AIDWORK_RUNTIME_DEVICE_TOKEN === ${JSON.stringify(device.token)},
  legacyUrl: 'AID_BOSS_SERVER_URL' in process.env,
  legacyToken: 'AID_BOSS_SERVER_TOKEN' in process.env,
  vendorPresent: 'ZHIPU_API_KEY' in process.env
}));
const {startFakeProvider}=await import(${JSON.stringify(pathToFileURL(fakeProviderEntry()).href)}); await startFakeProvider();`)
    writeFileSync(join(home, 'config.json'), JSON.stringify({ server: cloud.baseUrl, device_id: device.device_id,
      providers: { 'boss-recruiting': { entry }, wecom: { entry }, weixin: { entry } } }))
    configureRuntimeHome(home); await saveDeviceToken(device.token)
    adapter = new LegacyExecution(process.execPath, home, undefined, true)
    await adapter.initialize()
    const tools = [{ name: 'fixture_read', annotations: { readOnlyHint: true } }]
    const declaration = { version: 1 as const, tools: tools.map(({ name }) => ({ name })) }
    const manifest = { provider_id: 'ai.aidwork.wecom', provider_version: '1.0.0', tools,
      tool_declaration: declaration } as unknown as RuntimeManifest
    // Stub only the verified store boundary. Real Host/credentials/stdio compose the process environment.
    Object.assign(adapter, { pluginStore: {
      async verifyEnabledPlugins() {},
      async verifyForExecution() {},
      resetExecutionChecks() {},
      resolveEntries: () => ({ 'boss-recruiting': entry, wecom: entry, weixin: entry }),
      declaredPlugins: () => [{ plugin_id: manifest.provider_id, provider_key: 'wecom', manifest, declaration,
        envelope: { manifest_digest: `sha256:${'e'.repeat(64)}` } }],
    } })
    await adapter.executionMarker(randomUUID()); await adapter.start(() => {}, () => {})
    const providers = (adapter as unknown as { providers: ProviderSet }).providers
    await providers.get('boss-recruiting').ensureStarted()
    assert.deepEqual(JSON.parse(readFileSync(join(home, 'observed.json'), 'utf8')), { bossUrl: true, bossBinding: true, legacyUrl: false, legacyToken: false, vendorPresent: false })
    const wecomManager = providers.get('wecom')
    assert.equal('AID_WECOM_SERVER_URL' in (wecomManager as unknown as { providerEnv: Record<string, string> }).providerEnv, polluted)
    assert.equal('AID_WECOM_SERVER_TOKEN' in (wecomManager as unknown as { providerEnv: Record<string, string> }).providerEnv, polluted)
    await wecomManager.ensureStarted()
    assert.deepEqual(JSON.parse(readFileSync(join(home, 'observed.json'), 'utf8')), { bossUrl: true, bossBinding: true, legacyUrl: false, legacyToken: false, vendorPresent: false })
    await providers.get('weixin').ensureStarted()
    assert.deepEqual(JSON.parse(readFileSync(join(home, 'observed.json'), 'utf8')), { bossUrl: false, bossBinding: false, legacyUrl: false, legacyToken: false, vendorPresent: false })
  } finally {
    await adapter?.stop(); await cloud.stop(); configureRuntimeHome(undefined)
    for (const key of envKeys) { if (before[key] === undefined) delete process.env[key]; else process.env[key] = before[key] }
    rmSync(home, { recursive: true, force: true })
  }
})
