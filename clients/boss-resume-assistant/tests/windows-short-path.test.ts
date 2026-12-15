import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { mkdirSync, mkdtempSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { realpath } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test, { type TestContext } from 'node:test'
import { execPowerShellScript } from '../src/main/input/powerShell.js'
import type { BossSession } from '../src/main/operations/bossContext.js'

const windows = { skip: process.platform !== 'win32' }
function fixture(t: TestContext) {
  const root = mkdtempSync(join(tmpdir(), 'BOSS 中文 临时目录-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const long = realpathSync.native(root)
  const short = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    '[Console]::OutputEncoding=[Text.Encoding]::UTF8; (New-Object -ComObject Scripting.FileSystemObject).GetFolder($env:FIXTURE).ShortPath'],
    { env: { ...process.env, FIXTURE: long }, encoding: 'utf8', windowsHide: true }).trim()
  if (short.toLowerCase() === long.toLowerCase()) return t.skip('volume does not provide 8.3 names')
  assert.equal(realpathSync.native(short), long)
  const previous = process.env.TEMP
  t.after(() => { if (previous === undefined) delete process.env.TEMP; else process.env.TEMP = previous })
  return { long, short }
}

async function bindings(temp: string): Promise<typeof import('../src/main/boss/browserTargetBinding.js')> {
  process.env.TEMP = temp
  return import('../src/main/boss/browserTargetBinding.js?' + randomUUID())
}

test('short and long TEMP share one target, update lock and replacement index', windows, async t => {
  const f = fixture(t); if (!f) return
  assert.equal(await realpath(f.short), f.long)
  const short = await bindings(f.short), long = await bindings(f.long)
  const ref = await short.rememberBrowserTarget('first', 9333)
  assert.equal(await long.rememberBrowserTarget('first', 9333), ref)
  // Hold the existing long-path lock, without depending on a scheduling race.
  const key = join(f.long, 'aid-boss-targets').toLowerCase() + ':' + ref
  const digest = createHash('sha256').update(key).digest('hex')
  const owner = createServer().listen('\\\\.\\pipe\\AidWorkAgent.BossTarget.' + digest)
  await once(owner, 'listening')
  try { await assert.rejects(short.updateBrowserTarget(ref, 9333, 'first', b => b), { code: 'BUSY' }) }
  finally { owner.close(); await once(owner, 'close') }
  await short.updateBrowserTarget(ref, 9333, 'first', b => ({ ...b, target_id: 'second' }))
  assert.equal((await short.resolveBrowserTarget(ref, 9333)).target_id, 'second')
  assert.equal(await long.rememberBrowserTarget('second', 9333), ref)
})

test('corrupt local storage and a redirected TEMP ancestor cannot be reported as a stale tab', windows, async t => {
  const f = fixture(t); if (!f) return
  const api = await bindings(f.long)
  const ref = await api.rememberBrowserTarget('first', 9333)
  const file = join(f.long, 'aid-boss-targets', ref + '.json')
  writeFileSync(file, '{private-content')
  const { createBossRecoveryProbeOperation } = await import('../src/main/operations/bossRecoveryProbe.js')
  const result = await createBossRecoveryProbeOperation().execute({}, {
    cdpPort: 9333, browserTargetRef: ref, signal: new AbortController().signal, progress: () => {},
  })
  assert.equal(result.code, 'INTERNAL_ERROR')
  assert.match(result.message, /损坏/)
  assert.doesNotMatch(result.message, /private-content|临时目录-/)
  const { runBossOperation } = await import('../src/main/operations/bossContext.js')
  const ctx = { signal: new AbortController().signal, progress: () => {}, browserTargetRef: ref, cdpPort: 9333 }
  const session = { getTargetId: async () => 'first', close: async () => {} } as BossSession
  const run = () => runBossOperation({ kind: 'write', name: 'test_write' }, ctx, async () => session,
    () => null, async () => {
      writeFileSync(file, '{private-content')
      await api.resolveBrowserTarget(ref, 9333)
      return { message: 'unexpected' }
    })
  const before = await run()
  assert.equal(before.effect, 'none')
  assert.equal(before.data.input_status, 'not_started')
  writeFileSync(file, JSON.stringify({ target_id: 'first', cdp_port: 9333 }))
  const after = await run()
  assert.equal(after.effect, 'unknown')
  assert.equal(after.data.input_status, undefined)
  // A caller's stale ref and our own broken target index have different remedies.
  writeFileSync(file, JSON.stringify({ target_id: 'first', cdp_port: 9222 }))
  for (const missing of [false, true]) {
    if (missing) rmSync(file)
    await assert.rejects(api.resolveBrowserTarget(ref, 9333), { code: 'UI_CHANGED' })
    await assert.rejects(api.rememberBrowserTarget('first', 9333), { code: 'INTERNAL_ERROR', message: /损坏/ })
  }
  const other = join(f.long, 'other')
  mkdirSync(join(other, 'Temp'), { recursive: true })
  symlinkSync(other, join(f.long, 'link'), 'junction')
  const redirected = await bindings(join(f.short, 'link', 'Temp'))
  await assert.rejects(redirected.rememberBrowserTarget('first', 9333), { code: 'INTERNAL_ERROR', message: /目录/ })
  assert.deepEqual(readdirSync(join(other, 'Temp')), [])
})

test('short TEMP executes the private PowerShell copy and removes only its own stage', windows, async t => {
  const f = fixture(t); if (!f) return
  const script = join(f.long, 'window-experiment.ps1')
  writeFileSync(script, '[Console]::Write([IO.Directory]::GetAccessControl($PSScriptRoot).AreAccessRulesProtected)')
  for (const name of ['BossPhysicalInput.cs', 'BossWindowExperiment.cs']) writeFileSync(join(f.long, name), '')
  const before = readdirSync(f.long)
  process.env.TEMP = f.short
  const output = await execPowerShellScript(script, [], { timeout: 10000 })
  assert.equal(output.stdout, 'True')
  assert.deepEqual(readdirSync(f.long), before)
  const linked = join(f.long, 'linked')
  const fake = join(f.long, 'fake')
  mkdirSync(fake)
  writeFileSync(join(fake, 'powershell.exe'), '')
  symlinkSync(fake, linked, 'junction')
  await assert.rejects(execPowerShellScript(script, [], { timeout: 10000, executable: join(linked, 'powershell.exe') }), /POWERSHELL_UNSAFE_PATH/)
})

test('a short visual cache shares receipts with the long path and cleans expired screenshots', windows, async t => {
  const { VisualRecovery } = await import('../src/main/boss/visualRecovery.js')
  const f = fixture(t); if (!f) return
  const request_id = randomUUID(), signal = new AbortController().signal
  const visual_context = { purpose: 'diagnose', operation: { name: 'boss_goto', result_kind: 'page_state' },
    execution: { attempts_used: 1 }, available_actions: ['dismiss_click'] }
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9gAAAABJRU5ErkJggg==', 'base64')
  const session = { getUrl: async () => 'https://www.zhipin.com/web/chat/recommend', captureFullpage: async () => png } as BossSession
  let now = Date.now()
  const diagnose = async () => ({ status: 200, body: { state: 'completed', api_version: 2, request_id,
    diagnosis: { proposed_action: { kind: 'dismiss', space: 'page_image_px', point: { x: 0, y: 0 },
      target_box: { x: 0, y: 0, width: 1, height: 1 }, target_label: '关闭' } } } })
  process.env.TEMP = f.short
  const recovery = new VisualRecovery({ now: () => now, diagnose })
  const result = await recovery.inspect({ request_id, visual_context }, session, signal)
  assert.equal(typeof result.recovery_ref, 'string')
  const root = join(f.long, 'aid-boss-visual')
  const cached = await new VisualRecovery({ root }).inspect({ request_id, retrieve_only: true }, session, signal)
  assert.equal(cached.recovery_ref, result.recovery_ref)
  const redirected = join(root, request_id, 'fresh.png')
  const other = join(f.long, 'other')
  mkdirSync(other)
  symlinkSync(other, redirected, 'junction')
  await assert.rejects(recovery.dismiss(String(result.recovery_ref), session, signal), /普通本机文件/)
  assert.deepEqual(readdirSync(other), [])
  now += 120_001
  await recovery.inspect({ request_id: randomUUID(), retrieve_only: true }, session, signal)
  assert.deepEqual(readdirSync(join(root, request_id)), ['dispatched', 'record.json'])
})

test('new PNG and snapshot outputs cannot refer to the same file via different directory aliases', windows, async t => {
  const { createBossScreenshotOperation } = await import('../src/main/operations/bossScreenshot.js')
  const f = fixture(t); if (!f) return
  let opened = false
  const operation = createBossScreenshotOperation(async () => { opened = true; throw new Error('unexpected session') })
  const result = await operation.execute({ output: join(f.long, 'image.png'), snapshot_output: join(f.short, 'image.png') },
    { progress: () => {}, signal: new AbortController().signal })
  assert.equal(result.code, 'INVALID_ARGUMENT')
  assert.equal(opened, false)
})
