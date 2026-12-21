import test from 'node:test'
import assert from 'node:assert/strict'
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { randomUUID } from 'node:crypto'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { createMcpSendDriver } from '../src/platform/sendDriver.js'
import { runPowerShellDriver } from '../src/platform/powershell.js'

const windows = { skip: process.platform !== 'win32' }
const drivers = fileURLToPath(new URL('../../drivers/ps1/', import.meta.url))

function fixture(t: test.TestContext) {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-send-worker-'))
  const script = join(dir, 'message-send.ps1')
  const log = join(dir, 'attempts')
  const loop = 'message-send-loop.ps1'
  const driver = createMcpSendDriver()
  t.after(async () => { await driver.close(); rmSync(dir, { recursive: true, force: true }) })
  copyFileSync(join(drivers, loop), join(dir, loop))
  // Use the production mutex and DPI initialization, but replace the native class entirely.
  const common = readFileSync(join(drivers, '_common.ps1'), 'utf8')
  const start = common.indexOf('public class WeComWin32 {')
  const end = common.indexOf("'@", start)
  assert.ok(start > 0 && end > start)
  const mock = `public class WeComWin32 {
    public static bool DpiReady;
    public static int Attempts;
    public static bool SetProcessDpiAwarenessContext(IntPtr dpi) { return ++Attempts == 1; }
  }
`
  writeFileSync(join(dir, '_common.ps1'), common.slice(0, start) + mock + common.slice(end))
  writeFileSync(join(dir, '_window-restore.ps1'), '')
  writeFileSync(script, `param([string]$Text, [string]$TargetName, [string]$Subtitle, [string]$ArtifactDir,
    [switch]$SelfConversation, [switch]$RequireSessionId, [switch]$StableGroup, [string]$MentionMembersBase64)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot '_common.ps1')
$attempts = Join-Path $PSScriptRoot 'attempts'
Add-Content $attempts "start $PID"
if ($Text -eq 'crash') { [Environment]::Exit(1) }
if ($Text -eq 'hang') { Start-Sleep -Seconds 12 }
if ($Text -eq 'stale') { [Console]::Out.WriteLine('1 DRIVER_JSON: {"ok":true,"data":{"sent":true}}'); Start-Sleep -Seconds 12 }
if ($Text -eq 'broken') { [Console]::Out.WriteLine('2 DRIVER_JSON: {private-payload'); Start-Sleep -Seconds 12 }
Invoke-DriverMain -MutexName 'Local\\WecomTest.${randomUUID()}' -Body {
    if ($Text -eq 'reject') { Throw-DriverError 'UI_CHANGED' 'simulated' }
    if ($script:Leaked) { throw 'request scope was reused' }
    $script:Leaked=$true
    return @{ sent=$true; pid=$PID; text=$Text; target=$TargetName; subtitle=$Subtitle; dir=$ArtifactDir;
        stable=$StableGroup.IsPresent; self=$SelfConversation.IsPresent; requireId=$RequireSessionId.IsPresent; mention=$MentionMembersBase64; dpi=[WeComWin32]::Attempts }
}
Start-Sleep -Milliseconds 60
Add-Content $attempts 'released'
`)
  const run = (text: string, extra: string[] = [], signal?: AbortSignal, timeoutMs = 4000) =>
    driver.runDriverFn({ script, args: ['-TargetName', '目标', '-Text', text, '-Subtitle', '', ...extra], signal, timeoutMs })
  return { driver, run, script, log, attempts: () => readFileSync(log, 'utf8').match(/^start /gm)?.length }
}

test('MCP reuses one process while keeping argument values, script scope and mutex lifetime per call', windows, async t => {
  const f = fixture(t)
  assert.equal(existsSync(f.log), false)
  const text = '-Text 中文 🐳\r\n"$(throw 1)" \' -SelfConversation'
  const first = await f.run(text, ['-SelfConversation', '-RequireSessionId', '-StableGroup', '-MentionMembersBase64', 'stub', '-ArtifactDir', 'one'])
  assert.equal(first.text, text)
  assert.equal(first.self, true)
  assert.equal(first.requireId, true)
  assert.equal(first.stable, true)
  assert.equal(first.target, '目标')
  assert.equal(first.mention, 'stub')
  assert.equal(first.dir, 'one')
  assert.match(readFileSync(f.log, 'utf8').trim(), /released$/, 'reply must wait for script return after mutex release')
  await assert.rejects(f.run('reject'), { code: 'UI_CHANGED' })
  const second = await f.run('2026-12-13T00:00:00.000Z', ['-ArtifactDir', 'two'])
  assert.equal(second.pid, first.pid)
  assert.equal(second.text, '2026-12-13T00:00:00.000Z')
  assert.equal(second.self, false)
  assert.equal(second.requireId, false)
  assert.equal(second.stable, false)
  assert.ok(!second.mention)
  assert.equal(second.dir, 'two')
  assert.equal(second.dpi, 1)
  await f.driver.close()
  await assert.rejects(f.run('closed'))
  assert.equal(f.attempts(), 3)
  const single = await runPowerShellDriver({ script: f.script, args: ['-Text', 'single'] })
  assert.equal(single.text, 'single')
  assert.notEqual(single.pid, first.pid)
})

test('provider stdin EOF releases its live sender before exit', { ...windows, timeout: 10000 }, async t => {
  const f = fixture(t)
  const server = new URL('../src/mcp/server.js', import.meta.url)
  const driver = new URL('../src/platform/sendDriver.js', import.meta.url)
  const child = spawn(process.execPath, ['--input-type=module', '-e', `
    import { startMcpServer } from '${server}'
    import { createMcpSendDriver } from '${driver}'
    const sender = createMcpSendDriver()
    const data = await sender.runDriverFn({script:process.argv[1],args:['-Text','ready']})
    await startMcpServer(sender)
    console.log(data.pid)
  `, f.script], { windowsHide: true })
  t.after(() => { child.kill() })
  const exited = once(child, 'exit')
  const lines = createInterface({ input: child.stdout })
  const [pid] = await once(lines, 'line')
  child.stdin.end()
  assert.equal((await exited)[0], 0)
  assert.throws(() => process.kill(Number(pid), 0), 'the stub must already have exited')
})

for (const fault of ['crash', 'timeout', 'cancel', 'close', 'stale', 'broken']) {
  test('a failed MCP send is never replayed and cannot satisfy the next request: ' + fault, windows, async t => {
    const f = fixture(t)
    const first = await f.run('ready')
    const ac = new AbortController()
    const pending = f.run(['close', 'timeout', 'cancel'].includes(fault) ? 'hang' : fault, [], ac.signal,
      fault === 'timeout' ? 500 : 4000)
    const check = assert.rejects(pending, (err: Error & { code?: string }) => {
      assert.doesNotMatch(err.message, /private-payload/)
      if (fault === 'cancel') return err.name === 'CancelledError'
      return err.code === (fault === 'timeout' ? 'RESULT_TIMEOUT' : 'EXECUTION_UNKNOWN')
    })
    if (fault === 'cancel' || fault === 'close') {
      for (let i = 0; i < 100 && f.attempts() !== 2; i++) await delay(10)
      await assert.rejects(f.run('busy'), { code: 'BUSY' })
      if (fault === 'cancel') ac.abort()
      else await f.driver.close()
    }
    await check
    assert.equal(f.attempts(), 2)
    if (fault !== 'close') {
      const fresh = await f.run('fresh')
      assert.notEqual(fresh.pid, first.pid)
      assert.equal(fresh.text, 'fresh')
      assert.equal(f.attempts(), 3)
    }
  })
}
